"""
Chốt phía máy chủ cho quy tắc «nhập phí ship tay» của báo giá đơn hàng.

Lỗ được vá: quy tắc chỉ nằm ở hai cờ gửi giao diện, còn `POST /bao-gia` nhận nguyên
`shipping_fee_vnd` / `shipping_discount_vnd`. Nhân viên chỉ có `don.tao` gửi thẳng yêu cầu
là đặt được phí ship 0đ dù hãng đã sẵn sàng tính phí.

Chạy KHÔNG cần ERPNext: Postgres tạm + cổng ERP giả + hãng vận chuyển giả. Mỗi ca kiểm cả
chiều ngược (bản vá không thành «chặn hết» / «cho qua hết»).
"""
from __future__ import annotations

import asyncio
import functools
import json
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from agent import db
from agent.api.commerce import don_hang_thuong_mai as api_dh
from agent.api.phu_thuoc import nguoi_da_dang_nhap
from agent.commerce import chot_phi_van_chuyen as chot
from agent.commerce import dong_bo_voucher_khach
from agent.commerce.don_hang_nghiep_vu import bao_gia_don_hang_dashboard
from agent.commerce.service import LoiNghiepVuThuongMai
from agent.config import settings
from agent.erp import nha_may
from agent.shipping import nha_cung_cap, service as shipping_service
from agent.shipping.mock import MockShippingProvider
from tests.conftest import nguoi_thu

DIA_CHI = "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"
PHI_HANG = 31_000
GIA_SP = 120_000
_QUYEN_NEN = ("don.doc", "don.tao", "don.sua", "khach.xem_tat_ca")


def _dong_bo(ham):
    """Kho không dùng pytest-asyncio: mỗi test tự chạy vòng lặp của mình."""

    @functools.wraps(ham)
    def chay(*a: Any, **kw: Any) -> Any:
        return asyncio.run(ham(*a, **kw))

    return chay


def _nguoi(*them: str) -> dict[str, Any]:
    return nguoi_thu(*_QUYEN_NEN, *them, id=str(uuid4()), ten=f"nv_{uuid4().hex[:6]}")


class _ErpGia:
    """Cổng ERP giả: báo giá theo đúng phí ship được chuyển xuống, ghi lại từng lượt gọi."""

    _ma_kho = "WH-MAIN"
    _pricelist = "Standard Selling"
    _company = "Cong ty Kiem thu"

    def __init__(self) -> None:
        self.yeu_cau: list[dict[str, Any]] = []

    async def quote_order(self, req: dict[str, Any]) -> dict[str, Any]:
        self.yeu_cau.append(dict(req))
        items = [
            {
                "item_code": it["item_code"],
                "item_name": it["item_code"],
                "warehouse": it.get("warehouse") or self._ma_kho,
                "qty": it["qty"],
                "price_list_rate_vnd": GIA_SP,
                "net_line_total_vnd": GIA_SP * it["qty"],
            }
            for it in req["items"]
        ]
        tam_tinh = sum(GIA_SP * it["qty"] for it in req["items"])
        phi, giam = int(req["shipping_fee_vnd"]), int(req["shipping_discount_vnd"])
        return {
            "ok": True,
            "quote": {
                "quote_hash": uuid4().hex + uuid4().hex,
                "items": items,
                "price_list": self._pricelist,
                "subtotal_vnd": tam_tinh,
                "promo_discount_vnd": 0,
                "goods_net_total_vnd": tam_tinh,
                "shipping_fee_vnd": phi,
                "shipping_discount_vnd": giam,
                "shipping_fee_final_vnd": phi - giam,
                "prepaid_vnd": 0,
                "grand_total_vnd": tam_tinh + phi - giam,
                "cod_amount_vnd": tam_tinh + phi - giam,
            },
        }

    async def confirm_sales_order_atomic(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
        raise AssertionError("Báo giá không được chạm tới xác nhận đơn")


class _HangGia:
    """Hãng vận chuyển giả cắm vào đúng điểm đăng ký của `chot_phi_van_chuyen`."""

    def __init__(self, *, san_sang: bool = True, phi: int = PHI_HANG, no: Exception | None = None) -> None:
        self.san_sang = san_sang
        self.phi = phi
        self.no = no
        self.luot_tinh: list[dict[str, Any]] = []

    async def doc_cau_hinh(self) -> dict[str, Any]:
        return {"ok": True, "hang": "ghn" if self.san_sang else "none", "san_sang_tinh_phi": self.san_sang}

    async def tinh_phi(self, **tham_so: Any) -> dict[str, Any]:
        self.luot_tinh.append(dict(tham_so))
        if self.no is not None:
            raise self.no
        return {"ok": True, "don_vi": "ghn", "phi_van_chuyen_vnd": self.phi}


def _cam_hang(monkeypatch: pytest.MonkeyPatch, hang: _HangGia) -> _HangGia:
    monkeypatch.setattr(chot, "_HAM_DOC_CAU_HINH", hang.doc_cau_hinh)
    monkeypatch.setattr(chot, "_HAM_TINH_PHI", hang.tinh_phi)
    return hang


@asynccontextmanager
async def _phien(csdl_url: str, monkeypatch: pytest.MonkeyPatch):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(csdl_url)

    async def codec(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    async def _khong_dong_bo_voucher(*_a: Any, **_kw: Any) -> None:
        return None

    # Đồng bộ voucher gộp/tách là việc của ERPNext thật, không thuộc điều đang kiểm.
    monkeypatch.setattr(
        dong_bo_voucher_khach, "bao_dam_dong_bo_voucher_lien_quan_ngoai_tx", _khong_dong_bo_voucher
    )
    pool = await asyncpg.create_pool(csdl_url, min_size=1, max_size=4, init=codec)
    cu = db._pool
    db._pool = pool
    try:
        contact_id = await pool.fetchval(
            "INSERT INTO contacts (display_name, phone, profile) VALUES ('Chị Lan', '0909123456', '{}'::jsonb) RETURNING id"
        )
        yield pool, contact_id
    finally:
        await pool.close()
        db._pool = cu


async def _so_bao_gia(pool: asyncpg.Pool) -> int:
    return int(await pool.fetchval("SELECT count(*) FROM quote_snapshots"))


async def _bao_gia(nguoi: dict[str, Any], erp: _ErpGia, contact_id: Any, **them: Any) -> dict[str, Any]:
    tham_so: dict[str, Any] = {
        "items": [{"item_code": "SRM-01", "qty": 2}],
        "contact_id": contact_id,
        "khach_dia_chi": DIA_CHI,
        "nguoi_thuc_hien": nguoi,
        "adapter": erp,
    }
    tham_so.update(them)
    return await bao_gia_don_hang_dashboard(**tham_so)


async def _tao_don_dang_sua(pool: asyncpg.Pool, contact_id: Any, *, phi: int, giam: int) -> Any:
    items = [{"ma": "SRM-01", "item_code": "SRM-01", "so_luong": 2, "qty": 2, "warehouse": "WH-MAIN"}]
    return await pool.fetchval(
        """
        INSERT INTO orders (
            ma_don, che_do_giao_dich, contact_id, khach_ten, khach_sdt, khach_dia_chi,
            items, tong_tien, phi_van_chuyen, shipping_fee_discount_vnd,
            goods_subtotal_vnd, goods_net_total_vnd, payable_total_vnd,
            trang_thai, trang_thai_thuong_mai, erp_ma_don, erp_order_revision
        ) VALUES (
            $1, 'b1_lean', $2, 'Chị Lan', '0909123456', $3,
            $4::jsonb, 240000, $5, $6,
            240000, 240000, $7,
            'da_chot', 'da_xac_nhan', $8, 1
        )
        RETURNING id
        """,
        f"DH-CHOT-{uuid4().hex[:6].upper()}",
        contact_id,
        DIA_CHI,
        items,
        phi,
        giam,
        240_000 + phi - giam,
        f"SAL-{uuid4().hex[:6]}",
    )


# ==============================================================================
# 1. Người không có ngoại lệ, hãng đã sẵn sàng tính phí
#    (mỗi test dựng một CSDL riêng nên các ca cùng bối cảnh đi chung một test)
# ==============================================================================


@_dong_bo
async def test_nguoi_thuong_khi_hang_san_sang_chi_qua_voi_dung_phi_hang_tinh(csdl_kiem_thu, monkeypatch):
    hang = _cam_hang(monkeypatch, _HangGia())
    async with _phien(csdl_kiem_thu, monkeypatch) as (pool, contact_id):
        erp = _ErpGia()

        # Phí tự khai lệch phí hãng (kể cả 0đ, kể cả cao hơn) -> từ chối, nêu cả hai số.
        for phi_tu_khai in (0, PHI_HANG - 1_000, PHI_HANG + 1):
            with pytest.raises(LoiNghiepVuThuongMai) as loi:
                await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=phi_tu_khai)
            assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG
            assert loi.value.ma_http == 409
            assert loi.value.chi_tiet["phi_gui_len_vnd"] == phi_tu_khai
            assert loi.value.chi_tiet["phi_hang_tinh_vnd"] == PHI_HANG
        # Không gửi phí cũng là khai phí 0đ.
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(_nguoi(), erp, contact_id)
        assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG
        assert len(hang.luot_tinh) == 4
        assert await _so_bao_gia(pool) == 0, "báo giá bị từ chối không được để lại Quote Snapshot"

        # Giảm phí tự khai -> từ chối TRƯỚC khi gọi ERPNext và trước khi hỏi hãng.
        so_luot_erp, so_luot_hang = len(erp.yeu_cau), len(hang.luot_tinh)
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=PHI_HANG, shipping_discount_vnd=1)
        assert (loi.value.ma_loi, loi.value.ma_http) == (chot.MA_GIAM_PHI_CAN_QUYEN, 403)
        assert (len(erp.yeu_cau), len(hang.luot_tinh)) == (so_luot_erp, so_luot_hang)

        # Thiếu địa chỉ -> không có gì để đối chiếu -> từ chối, cũng trước ERPNext.
        for dia_chi in (None, "", "   "):
            with pytest.raises(LoiNghiepVuThuongMai) as loi:
                await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=PHI_HANG, khach_dia_chi=dia_chi)
            assert (loi.value.ma_loi, loi.value.ma_http) == (chot.MA_THIEU_DIA_CHI_DOI_CHIEU, 422)
        assert (len(erp.yeu_cau), len(hang.luot_tinh)) == (so_luot_erp, so_luot_hang)
        assert await _so_bao_gia(pool) == 0

        # Chiều ngược: gửi đúng phí hãng tính thì qua, và máy chủ TỰ hỏi lại hãng.
        kq = await _bao_gia(
            _nguoi(),
            erp,
            contact_id,
            shipping_fee_vnd=PHI_HANG,
            # Người gọi cài khối lượng vào dòng hàng để ép phí thấp: máy chủ không được chuyển nó cho hãng.
            items=[{"item_code": "SRM-01", "qty": 2, "weight_gram": 1}],
        )
        assert kq["ok"] is True
        assert kq["quote"]["shipping_fee_vnd"] == PHI_HANG
        assert await _so_bao_gia(pool) == 1
        luot = hang.luot_tinh[-1]
        assert luot["khach_dia_chi"] == DIA_CHI
        assert luot["items"] == [{"item_code": "SRM-01", "qty": 2}]
        # Cùng tham số giao diện dùng khi bấm «Tính phí vận chuyển»: tạm tính hàng trước ưu đãi.
        assert luot["gia_tri_don_vnd"] == luot["thu_ho_cod_vnd"] == GIA_SP * 2
        assert luot["caller_type"] == "system"


@_dong_bo
async def test_khong_hoi_duoc_hang_thi_nguoi_thuong_bi_tu_choi_ro_rang(csdl_kiem_thu, monkeypatch):
    hang = _cam_hang(monkeypatch, _HangGia())
    async with _phien(csdl_kiem_thu, monkeypatch) as (pool, contact_id):
        erp = _ErpGia()
        cac_kieu_no = [
            (RuntimeError("hãng sập"), 503),
            (LoiNghiepVuThuongMai(504, "CARRIER_FEE_INDETERMINATE", "Hãng GHN tạm gián đoạn."), 503),
            (LoiNghiepVuThuongMai(422, "SHIPPING_ADDRESS_OR_CONFIG_INVALID", "Địa chỉ chưa đủ điều kiện."), 422),
        ]
        for no, ma_http_mong in cac_kieu_no:
            hang.no = no
            with pytest.raises(LoiNghiepVuThuongMai) as loi:
                await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=PHI_HANG)
            assert loi.value.ma_loi == chot.MA_KHONG_DOI_CHIEU_DUOC
            assert loi.value.ma_http == ma_http_mong
            assert "phí vận chuyển" in loi.value.thong_diep
        assert len(hang.luot_tinh) == len(cac_kieu_no)
        assert await _so_bao_gia(pool) == 0

        # Chiều ngược: hãng sập không được khoá luôn người có ngoại lệ.
        kq = await _bao_gia(_nguoi("don.duyet"), erp, contact_id, shipping_fee_vnd=0)
        assert kq["ok"] is True
        assert len(hang.luot_tinh) == len(cac_kieu_no)
        assert await _so_bao_gia(pool) == 1

        # Không đọc được cấu hình hãng: không được coi như «hãng chưa sẵn sàng» rồi cho nhập tay.
        async def _no() -> dict[str, Any]:
            raise RuntimeError("CSDL cấu hình lỗi")

        so_luot_erp = len(erp.yeu_cau)
        monkeypatch.setattr(chot, "_HAM_DOC_CAU_HINH", _no)
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=PHI_HANG)
        assert (loi.value.ma_loi, loi.value.ma_http) == (chot.MA_KHONG_DOI_CHIEU_DUOC, 503)
        assert len(erp.yeu_cau) == so_luot_erp

        # Chưa nạp phân hệ vận chuyển: nổ, không lặng lẽ bỏ qua chốt.
        monkeypatch.setattr(chot, "_HAM_DOC_CAU_HINH", None)
        with pytest.raises(RuntimeError, match="THIEU_DANG_KY_CONG_PHI_VAN_CHUYEN"):
            await _bao_gia(_nguoi(), erp, contact_id, shipping_fee_vnd=0)
        assert await _so_bao_gia(pool) == 1


# ==============================================================================
# 2. Giữ nguyên hành vi cũ: người có ngoại lệ, hoặc hãng chưa sẵn sàng
# ==============================================================================


@_dong_bo
async def test_nguoi_co_ngoai_le_hoac_hang_chua_san_sang_thi_nhap_tay_nhu_cu(csdl_kiem_thu, monkeypatch):
    hang = _cam_hang(monkeypatch, _HangGia())
    async with _phien(csdl_kiem_thu, monkeypatch) as (pool, contact_id):
        erp = _ErpGia()
        for quyen_ngoai_le in ("don.duyet", "cau_hinh.sua"):
            kq = await _bao_gia(
                _nguoi(quyen_ngoai_le),
                erp,
                contact_id,
                shipping_fee_vnd=20_000,
                shipping_discount_vnd=20_000,
                khach_dia_chi=None,
            )
            assert kq["quote"]["shipping_fee_vnd"] == 20_000
            assert kq["quote"]["shipping_discount_vnd"] == 20_000
        assert hang.luot_tinh == [], "người có ngoại lệ không bị đối chiếu với hãng"
        assert await _so_bao_gia(pool) == 2

        hang.san_sang = False
        kq = await _bao_gia(
            _nguoi(), erp, contact_id, shipping_fee_vnd=18_000, shipping_discount_vnd=5_000, khach_dia_chi=None
        )
        assert kq["quote"]["shipping_fee_vnd"] == 18_000
        assert kq["quote"]["shipping_discount_vnd"] == 5_000
        assert hang.luot_tinh == []
        assert await _so_bao_gia(pool) == 3


# ==============================================================================
# 3. Sửa đơn: phí / giảm phí KẾ THỪA của đơn không phải phí tự khai
# ==============================================================================


@_dong_bo
async def test_sua_don_phi_ke_thua_duoc_giu_con_doi_gio_hay_dia_chi_thi_phai_khop_phi_hang(csdl_kiem_thu, monkeypatch):
    hang = _cam_hang(monkeypatch, _HangGia())
    async with _phien(csdl_kiem_thu, monkeypatch) as (pool, contact_id):
        # Đơn có phí và giảm phí do người có quyền gõ tay từ trước; người thường chỉ đổi voucher.
        oid = await _tao_don_dang_sua(pool, contact_id, phi=20_000, giam=5_000)
        erp = _ErpGia()
        # Đúng thứ giao diện gửi khi sửa: phí và giảm phí hiện có của đơn.
        kq = await _bao_gia(
            _nguoi(), erp, None, target_order_id=oid, shipping_fee_vnd=20_000, shipping_discount_vnd=5_000
        )
        assert kq["quote"]["shipping_fee_vnd"] == 20_000
        assert kq["quote"]["shipping_discount_vnd"] == 5_000
        # Không gửi phí: báo giá tự kế thừa của đơn, cũng không phải tự khai.
        kq2 = await _bao_gia(_nguoi(), erp, None, target_order_id=oid, khach_dia_chi=None)
        assert kq2["quote"]["shipping_fee_vnd"] == 20_000
        assert kq2["quote"]["shipping_discount_vnd"] == 5_000
        assert hang.luot_tinh == []

        # Tăng giảm phí vượt mức đơn đang có -> tự khai.
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(
                _nguoi(), erp, None, target_order_id=oid, shipping_fee_vnd=20_000, shipping_discount_vnd=5_001
            )
        assert loi.value.ma_loi == chot.MA_GIAM_PHI_CAN_QUYEN

        # Thêm hàng hoặc đổi địa chỉ mà giữ phí cũ -> phí cũ không còn là «kế thừa», phải khớp hãng.
        them_hang = [{"item_code": "SRM-01", "qty": 40}]
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(_nguoi(), erp, None, target_order_id=oid, items=them_hang, shipping_fee_vnd=20_000)
        assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(
                _nguoi(), erp, None, target_order_id=oid, shipping_fee_vnd=20_000,
                khach_dia_chi="5 Trần Phú, Thị trấn Đồng Văn, Huyện Đồng Văn, Hà Giang",
            )
        assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG
        assert hang.luot_tinh[-1]["khach_dia_chi"].startswith("5 Trần Phú")

        # Chiều ngược: tính lại qua hãng rồi gửi đúng phí hãng thì sửa được; thiếu địa chỉ thì lấy địa chỉ của đơn.
        kq3 = await _bao_gia(
            _nguoi(), erp, None, target_order_id=oid, items=them_hang, shipping_fee_vnd=PHI_HANG, khach_dia_chi=None
        )
        assert kq3["quote"]["shipping_fee_vnd"] == PHI_HANG
        assert hang.luot_tinh[-1]["khach_dia_chi"] == DIA_CHI


# ==============================================================================
# 4. Đi dây thật: điểm đăng ký của `agent.shipping.service` + route HTTP
# ==============================================================================


def _bat_hang_mock_that(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bật hãng mô phỏng theo đúng cách bài e2e trình duyệt của WP-CM-08 đang làm."""
    monkeypatch.setitem(nha_cung_cap._PROVIDERS, "mock", MockShippingProvider(code="mock", name="Hãng mô phỏng"))
    monkeypatch.setattr(shipping_service, "hang_van_chuyen_dang_su_dung", lambda: "mock")


@_dong_bo
async def test_di_day_that_phi_tu_nut_tinh_phi_khop_luot_may_chu_hoi_lai_va_route_khop_co(csdl_kiem_thu, monkeypatch):
    """Không giả điểm đăng ký: hai đường tính lệch tham số thì người dùng thật bị từ chối oan."""
    _bat_hang_mock_that(monkeypatch)
    async with _phien(csdl_kiem_thu, monkeypatch) as (pool, contact_id):
        nv = _nguoi()
        erp = _ErpGia()
        items = [{"item_code": "SRM-01", "qty": 4}, {"item_code": "KEM-02", "qty": 3}]
        # Đúng thân yêu cầu `_donTinhPhiVanChuyen` của giao diện gửi lên `/van-chuyen/tinh-phi`.
        phi_ui = await shipping_service.tinh_phi_van_chuyen(
            khach_dia_chi=DIA_CHI,
            items=items,
            gia_tri_don_vnd=GIA_SP * 7,
            thu_ho_cod_vnd=GIA_SP * 7,
            nguoi_thuc_hien=nv,
            caller_type="staff",
        )
        phi = int(phi_ui["phi_van_chuyen_vnd"])
        assert phi > 25_000, "giỏ phải đủ nặng để phí phụ thuộc khối lượng, không thì ca này không phân biệt được gì"
        kq = await _bao_gia(nv, erp, contact_id, items=items, shipping_fee_vnd=phi)
        assert kq["quote"]["shipping_fee_vnd"] == phi
        with pytest.raises(LoiNghiepVuThuongMai) as loi:
            await _bao_gia(nv, erp, contact_id, items=items, shipping_fee_vnd=25_000)
        assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG
        assert loi.value.chi_tiet["phi_hang_tinh_vnd"] == phi
        assert await _so_bao_gia(pool) == 1

        # ---- Qua route HTTP: thân yêu cầu có `khach_dia_chi`, và cờ gửi giao diện khớp với chốt ----
        async def _khong_dong_bo() -> None:
            return None

        monkeypatch.setattr(settings, "erp_loai", "erpnext")
        monkeypatch.setattr(nha_may, "dong_bo_neu_can", _khong_dong_bo)
        monkeypatch.setattr(nha_may, "tao_nguon", lambda: erp)

        nguoi_hien: dict[str, Any] = nv
        app_thu = FastAPI()
        app_thu.include_router(api_dh.router)
        app_thu.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_hien
        than = {"contact_id": str(contact_id), "items": [{"item_code": "SRM-01", "qty": 1}]}
        duong = "/api/don-hang-thuong-mai"

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_thu), base_url="http://thu") as client:
            co = (await client.get(f"{duong}/van-chuyen/cau-hinh-hien-tai")).json()
            assert co["san_sang_tinh_phi"] is True
            assert co["co_ngoai_le_phi_thu_cong"] is False
            assert co["cho_phep_nhap_phi_thu_cong"] is False

            # Cờ nói «không được nhập tay» thì máy chủ cũng phải từ chối phí nhập tay.
            r_0d = await client.post(f"{duong}/bao-gia", json={**than, "khach_dia_chi": DIA_CHI, "shipping_fee_vnd": 0})
            assert r_0d.status_code == 409, r_0d.text
            loi_http = r_0d.json()["detail"]
            assert loi_http["ma_loi"] == chot.MA_PHI_KHONG_KHOP_HANG
            # Giao diện đọc đúng trường này để hiện phí hãng tính.
            assert loi_http["chi_tiet"]["phi_hang_tinh_vnd"] == 25_000
            r_giam = await client.post(
                f"{duong}/bao-gia",
                json={**than, "khach_dia_chi": DIA_CHI, "shipping_fee_vnd": 25_000, "shipping_discount_vnd": 25_000},
            )
            assert r_giam.status_code == 403, r_giam.text
            assert r_giam.json()["detail"]["ma_loi"] == chot.MA_GIAM_PHI_CAN_QUYEN
            r_thieu = await client.post(f"{duong}/bao-gia", json={**than, "shipping_fee_vnd": 25_000})
            assert r_thieu.status_code == 422, r_thieu.text
            assert r_thieu.json()["detail"]["ma_loi"] == chot.MA_THIEU_DIA_CHI_DOI_CHIEU
            assert await _so_bao_gia(pool) == 1

            r_ok = await client.post(
                f"{duong}/bao-gia", json={**than, "khach_dia_chi": DIA_CHI, "shipping_fee_vnd": 25_000}
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["quote"]["shipping_fee_vnd"] == 25_000

            nguoi_hien = _nguoi("don.duyet")
            co_ql = (await client.get(f"{duong}/van-chuyen/cau-hinh-hien-tai")).json()
            assert co_ql["co_ngoai_le_phi_thu_cong"] is True
            assert co_ql["cho_phep_nhap_phi_thu_cong"] is True
            r_ql = await client.post(f"{duong}/bao-gia", json={**than, "shipping_fee_vnd": 0})
            assert r_ql.status_code == 200, r_ql.text
            assert await _so_bao_gia(pool) == 3

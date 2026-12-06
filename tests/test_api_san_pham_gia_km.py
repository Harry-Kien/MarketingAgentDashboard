"""
Kiểm thử tích hợp API FastAPI & tiêm lỗi có kiểm soát cho WP-CM-07:
Quản lý Sản phẩm, Danh mục, Ảnh, Giá bán và Khuyến mãi/Voucher.

Phân loại bằng chứng kiểm thử tường minh (Mục 12):
- `[API_INTEGRATION]`: Đi qua `httpx.AsyncClient(transport=ASGITransport(app=app))` gọi thật tới
  `erpnext-kiemthu:8081` (`poc.kiemthu.local`, vai trò quyền tối thiểu `CSKH Commerce API`) và ghi
  nhật ký kiểm toán vào PostgreSQL `kiemthu:5433` (0 chạm `nexterp:8080`, 0 chạm `marketing_agent`).
- `[CONTROLLED_FAULT_INJECTION]`: Kiểm chứng tất định lỗi lưu từng phần (`207` `partial_success=True`
  khi `Item` lưu thành công nhưng `Item Price` lỗi), timeout chưa xác định kết quả (`504`), mất kết
  nối ERPNext (`503` không bịa `0đ` / `0` tồn) và chặn tuyệt đối fallback `data/catalog.json`.
"""
from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import time
import uuid
import zlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import asyncpg
import httpx
import pytest

from agent import db
from agent.api import phu_thuoc
from agent.config import settings
from agent.erp import nha_may
from agent.erp.cong import Cong
from agent.erp.erpnext import NguonErpNext
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiTuChoiNghiepVuERP,
    PhanLoaiLoiERP,
)
from agent.erp.tep import NguonTep
from agent.erp.thuong_mai_v2 import CHUA_GAN_THUONG_HIEU, MUI_GIO_VN, TRUONG_TU_VAN_SP10
from agent.main import app

ROOT = Path(__file__).resolve().parents[1]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, PL_RETAIL  # noqa: E402
from poc_safety import EXPECTED_SITE, EXPECTED_URL, PocIsolationBlocked, assert_poc_isolation  # noqa: E402

SCRATCH_DIR = Path(
    os.environ.get(
        "CSKH_COMMERCE_TOKEN_DIR",
        "/Users/huynhlehoaibao/.gemini/antigravity/brain/90b070c9-d0eb-477d-930c-e4919b000e01/scratch",
    )
)
CSKH_TOKEN_FILE = Path(
    os.environ.get("CSKH_COMMERCE_TOKEN_FILE", str(SCRATCH_DIR / "cskh_commerce_tokens.json"))
)
API_EMAIL = "cskh-api@poc.kiemthu.local"
KIEMTHU_DB_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://agent:agent@127.0.0.1:5433/kiemthu")
RUN_TAG = f"WPCM07-{int(time.time()) % 100000}"


def _chay(coro: Any) -> Any:
    return asyncio.run(coro)


def _kiem_co_lap_moi_truong() -> None:
    parsed = urlparse(KIEMTHU_DB_URL)
    assert parsed.path.lstrip("/") != "marketing_agent", "CẤM chạy kiểm thử trên CSDL chính marketing_agent!"
    try:
        assert_poc_isolation(
            url=EXPECTED_URL,
            site=EXPECTED_SITE,
            docker_project="erpnext-kiemthu",
            require_site_ready=True,
            expected_company=COMPANY,
        )
    except PocIsolationBlocked as exc:
        pytest.fail(f"Chốt cô lập erpnext-kiemthu không đạt: {exc}")


def _doc_token_api() -> tuple[str, str]:
    if not CSKH_TOKEN_FILE.is_file():
        pytest.fail(f"Thiếu tệp token kiểm thử ngoài repo: {CSKH_TOKEN_FILE}")
    du_lieu = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    cap = du_lieu[API_EMAIL]
    return str(cap["api_key"]), str(cap["api_secret"])


def _tao_png_hop_le() -> bytes:
    def _chunk(loai: bytes, dl: bytes) -> bytes:
        crc = zlib.crc32(loai + dl) & 0xFFFFFFFF
        return struct.pack(">I", len(dl)) + loai + dl + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x22\x55\x88\x22\x55\x88\x00\x33\x66\x99\x33\x66\x99")
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _nguoi_gia_lap(ten: str, quyen: set[str]) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "ten_dang_nhap": ten,
        "ho_ten": f"Nhân viên {ten}",
        "quyen": set(quyen),
        "phai_doi_mat_khau": False,
    }


@asynccontextmanager
async def _moi_truong_api_kiemthu(
    monkeypatch: pytest.MonkeyPatch,
    *,
    nguoi: dict[str, Any] | None,
) -> AsyncIterator[tuple[httpx.AsyncClient, NguonErpNext, asyncpg.Pool]]:
    _kiem_co_lap_moi_truong()
    api_key, api_secret = _doc_token_api()

    async def _setup_jsonb(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb",
            encoder=json.dumps,
            decoder=json.loads,
            schema="pg_catalog",
        )

    pool = await asyncpg.create_pool(KIEMTHU_DB_URL, min_size=1, max_size=4, init=_setup_jsonb)
    monkeypatch.setattr(db, "_pool", pool)
    # Tắt đồng bộ cấu hình động từ bảng cau_hinh để cố định Adapter trỏ chặt vào erpnext-kiemthu:8081
    async def _khong_dong_bo() -> None:
        return None

    monkeypatch.setattr(nha_may, "dong_bo_neu_can", _khong_dong_bo)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")

    nguon = NguonErpNext(
        goc=EXPECTED_URL,
        api_key=api_key,
        api_secret=api_secret,
        ma_kho="WH_MAIN - POC",
        pricelist=PL_RETAIL,
        company=COMPANY,
    )
    cong = Cong(nguon)
    monkeypatch.setattr(nha_may, "_cong", cong)

    # Để đi qua middleware `chan_neu_chua_dang_nhap` của `agent.main:app` khi giả lập người đăng nhập,
    # vá `xac_thuc.doc_phien` theo cookie kiểm thử nếu `nguoi` khác None.
    from agent.core import xac_thuc

    cookie_val = f"kt-{uuid.uuid4().hex}"

    async def _doc_phien_gia(tok: str) -> dict[str, Any] | None:
        if nguoi is not None and tok == cookie_val:
            return nguoi
        return None

    monkeypatch.setattr(xac_thuc, "doc_phien", _doc_phien_gia)
    if nguoi is not None:
        app.dependency_overrides[phu_thuoc.nguoi_da_dang_nhap] = lambda: nguoi
    else:
        app.dependency_overrides.pop(phu_thuoc.nguoi_da_dang_nhap, None)

    cookies = {phu_thuoc.TEN_COOKIE: cookie_val} if nguoi is not None else {}
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies=cookies) as client:
            yield client, nguon, pool
    finally:
        app.dependency_overrides.pop(phu_thuoc.nguoi_da_dang_nhap, None)
        await nguon.aclose()
        nha_may.dat_lai()
        monkeypatch.setattr(db, "_pool", None)
        await pool.close()


# ==============================================================================
#  NHÓM D — Xác thực, RBAC Fail-Closed, Chống lộ Secret & Cấm Fallback Legacy (AC #13, #22..27)
# ==============================================================================


def test_ac22_23_24_13_xac_thuc_va_rbac_doc_lap_san_pham_gia_khuyen_mai(monkeypatch: pytest.MonkeyPatch) -> None:
    """[API_INTEGRATION] AC #13, #22, #23, #24: Chặn 401 khi chưa đăng nhập và 403 khi thiếu quyền đọc/ghi độc lập."""

    async def _run() -> None:
        # 1. AC #22: Chưa đăng nhập -> 401 trên mọi API mới
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=None) as (anon, _, _):
            for method, path in [
                ("GET", "/api/san-pham-quan-tri"),
                ("POST", "/api/san-pham-quan-tri"),
                ("GET", "/api/khuyen-mai-quan-tri"),
                ("POST", "/api/khuyen-mai-quan-tri"),
            ]:
                r = await anon.request(method, path, json={})
                assert r.status_code == 401, f"{method} {path} phải trả 401 khi chưa đăng nhập: {r.text}"

        # 2. AC #23 & #24: Tài khoản chỉ có `hoi_thoai.doc` gọi thẳng API bị chặn 403
        nv_ht = _nguoi_gia_lap("kt_chi_hoi_thoai", {"hoi_thoai.doc"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_ht) as (cli, _, _):
            assert (await cli.get("/api/san-pham-quan-tri")).status_code == 403
            assert (await cli.get("/api/san-pham-quan-tri/bo-chon")).status_code == 403
            assert (await cli.post("/api/san-pham-quan-tri", json={})).status_code == 403
            assert (await cli.put("/api/san-pham-quan-tri/SKU-X/gia", json={"gia_ban_vnd": 100000})).status_code == 403
            assert (await cli.get("/api/khuyen-mai-quan-tri")).status_code == 403
            assert (await cli.post("/api/khuyen-mai-quan-tri", json={})).status_code == 403

        # 3. AC #13 & #24: Nhân viên có `kho.doc` + `san_pham.sua` NHƯNG KHÔNG CÓ `gia_ban.sua`
        sku_no_price_perm = f"{RUN_TAG}-NOPERM-PRICE"
        nv_sp_only = _nguoi_gia_lap("kt_sp_khong_gia", {"kho.doc", "san_pham.sua"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_sp_only) as (cli, nguon, _):
            bo_chon = (await cli.get("/api/san-pham-quan-tri/bo-chon")).json()
            nhom_la = next(g["name"] for g in bo_chon["item_groups"] if int(g.get("is_group") or 0) == 0)
            uom_hop_le = bo_chon["uoms"][0]["name"]

            # Cố tình gửi kèm gia_ban_vnd trong payload tạo sản phẩm -> BỊ CHẶN 403 TRƯỚC KHI TẠO ITEM!
            r_cam = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_no_price_perm,
                    "item_name": "Kem dưỡng thử quyền giá",
                    "item_group": nhom_la,
                    "stock_uom": uom_hop_le,
                    "gia_ban_vnd": 250000,
                },
            )
            assert r_cam.status_code == 403, r_cam.text
            assert "gia_ban.sua" in json.dumps(r_cam.json(), ensure_ascii=False)
            # Xác minh Item KHÔNG bị tạo lén trên ERPNext khi bước kiểm quyền giá từ chối
            with pytest.raises(LoiTuChoiNghiepVuERP):
                await nguon.chi_tiet_san_pham_v2(sku_no_price_perm)

            # Tạo sản phẩm không kèm giá -> 201 thành công
            r_ok = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_no_price_perm,
                    "item_name": "Kem dưỡng không kèm giá",
                    "item_group": nhom_la,
                    "stock_uom": uom_hop_le,
                },
            )
            assert r_ok.status_code == 201, r_ok.text
            assert r_ok.json()["san_pham"]["co_gia"] is False
            assert r_ok.json()["san_pham"]["gia_ban_vnd"] is None

            # Cố gọi PUT cập nhật sản phẩm kèm giá hoặc PUT /gia trực tiếp -> đều 403
            r_put_cam = await cli.put(
                f"/api/san-pham-quan-tri/{sku_no_price_perm}",
                json={
                    "item_name": "Tên mới",
                    "item_group": nhom_la,
                    "stock_uom": uom_hop_le,
                    "cap_nhat_gia": True,
                    "gia_ban_vnd": 199000,
                },
            )
            assert r_put_cam.status_code == 403
            assert (
                await cli.put(f"/api/san-pham-quan-tri/{sku_no_price_perm}/gia", json={"gia_ban_vnd": 199000})
            ).status_code == 403

        # 4. Nhân viên chỉ có `kho.doc` + `gia_ban.sua` (không có `san_pham.sua`): sửa được giá, bị chặn sửa Item
        nv_gia_only = _nguoi_gia_lap("kt_gia_khong_sp", {"kho.doc", "gia_ban.sua"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_gia_only) as (cli, _, _):
            r_gia = await cli.put(
                f"/api/san-pham-quan-tri/{sku_no_price_perm}/gia",
                json={"gia_ban_vnd": 189000},
            )
            assert r_gia.status_code == 200, r_gia.text
            assert r_gia.json()["gia_ban_vnd"] == 189000
            assert (
                await cli.post(f"/api/san-pham-quan-tri/{sku_no_price_perm}/trang-thai-ban", json={"ngung_ban": True})
            ).status_code == 403

        # 5. Nhân viên chỉ có `khuyen_mai.doc` (không có `khuyen_mai.sua`): xem được nhưng tạo/sửa KM bị chặn 403
        nv_km_doc = _nguoi_gia_lap("kt_km_chi_doc", {"khuyen_mai.doc"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_km_doc) as (cli, _, _):
            assert (await cli.get("/api/khuyen-mai-quan-tri")).status_code == 200
            assert (await cli.post("/api/khuyen-mai-quan-tri", json={})).status_code == 403

    _chay(_run())


def test_ac25_26_27_khong_lo_secret_cam_fallback_catalog_va_khong_bia_0_khi_mat_ket_noi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] AC #25, #26, #27: Cấm fallback catalog.json, cấm lộ secret, cấm trả 0 giả."""

    async def _run() -> None:
        nv_full = _nguoi_gia_lap(
            "kt_fault_guard",
            {"kho.doc", "san_pham.sua", "gia_ban.sua", "khuyen_mai.doc", "khuyen_mai.sua"},
        )
        api_key, api_secret = _doc_token_api()

        # 1. AC #26: Khi cổng đang cấu hình `NguonTep` (`catalog.json`), API thương mại mới chặn cứng 503
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_full) as (cli, _, _):
            monkeypatch.setattr(nha_may, "_cong", Cong(NguonTep()))
            r_sp = await cli.get("/api/san-pham-quan-tri")
            assert r_sp.status_code == 503
            assert r_sp.json()["detail"]["ma_loi"] == "LEGACY_CATALOG_FALLBACK_FORBIDDEN"

            r_km = await cli.get("/api/khuyen-mai-quan-tri")
            assert r_km.status_code == 503
            assert r_km.json()["detail"]["ma_loi"] == "LEGACY_CATALOG_FALLBACK_FORBIDDEN"

        # 2. AC #25 & #27: Mất kết nối ERPNext trả 503 tường minh, 0 lộ khóa bí mật và 0 trả danh sách 0đ giả
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv_full) as (cli, nguon, _):
            async def _gia_lap_mat_mang(**_kw: Any) -> dict[str, Any]:
                raise LoiKetNoiHoacHeThongERP(
                    f"ConnectError tới {EXPECTED_URL} với token {api_key}:{api_secret}",
                    phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
                    ma_loi="ERPNEXT_CONNECTION_FAILED",
                    http_status=503,
                )

            monkeypatch.setattr(nguon, "danh_sach_san_pham_phan_trang", _gia_lap_mat_mang)
            from agent.nhat_ky import LocBiMat

            monkeypatch.setattr(LocBiMat, "bi_mat", property(lambda _self: (api_key, api_secret)))
            r_err = await cli.get("/api/san-pham-quan-tri")
            assert r_err.status_code == 503
            van_ban = r_err.text
            assert api_key not in van_ban
            assert api_secret not in van_ban
            assert "gia_ban_vnd" not in van_ban

    _chay(_run())


# ==============================================================================
#  NHÓM A & B — Sản phẩm, Danh mục, Ảnh, Giá bán, Lỗi từng phần & Audit (AC #1..12, #14, #15, #28)
# ==============================================================================


def test_ac01_to_12_14_15_28_vong_doi_san_pham_danh_muc_anh_va_gia_ban_tren_kiemthu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[API_INTEGRATION + CONTROLLED_FAULT_INJECTION] Kiểm chứng toàn diện Nhóm A & B trên erpnext-kiemthu + kiemthu."""

    async def _run() -> None:
        nv = _nguoi_gia_lap(
            f"nv_sp_{RUN_TAG.lower()}",
            {"kho.doc", "san_pham.sua", "gia_ban.sua"},
        )
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, pool):
            # --- AC #6: Tạo danh mục cha (is_group=True) & danh mục con (is_group=False), chặn vòng lặp/sai cấu trúc ---
            cay_ban_dau = (await cli.get("/api/san-pham-quan-tri/danh-muc/cay")).json()
            assert cay_ban_dau["ok"] is True
            goc_name = cay_ban_dau["tree"][0]["name"]

            ten_nhom_cha = f"NhomCha-{RUN_TAG}"
            ten_nhom_con = f"NhomCon-{RUN_TAG}"

            r_dm_cha = await cli.post(
                "/api/san-pham-quan-tri/danh-muc",
                json={"item_group_name": ten_nhom_cha, "parent_item_group": goc_name, "is_group": True},
            )
            assert r_dm_cha.status_code == 201, r_dm_cha.text

            r_dm_con = await cli.post(
                "/api/san-pham-quan-tri/danh-muc",
                json={"item_group_name": ten_nhom_con, "parent_item_group": ten_nhom_cha, "is_group": False},
            )
            assert r_dm_con.status_code == 201, r_dm_con.text

            # Chặn tạo con dưới danh mục lá (is_group=0)
            r_dm_sai_la = await cli.post(
                "/api/san-pham-quan-tri/danh-muc",
                json={"item_group_name": f"SaiLa-{RUN_TAG}", "parent_item_group": ten_nhom_con, "is_group": False},
            )
            assert r_dm_sai_la.status_code == 422
            assert r_dm_sai_la.json()["detail"]["ma_loi"] == "INVALID_PARENT_NOT_GROUP"

            # Chặn vòng lặp cha == chính nó hoặc con cháu, chặn tắt is_group khi đang có con, chặn rename
            r_vong_lap = await cli.put(
                f"/api/san-pham-quan-tri/danh-muc/{ten_nhom_cha}",
                json={"parent_item_group": ten_nhom_cha},
            )
            assert r_vong_lap.status_code == 422
            assert r_vong_lap.json()["detail"]["ma_loi"] == "CATEGORY_CYCLE_DETECTED"

            r_co_con = await cli.put(
                f"/api/san-pham-quan-tri/danh-muc/{ten_nhom_cha}",
                json={"is_group": False},
            )
            assert r_co_con.status_code == 409
            assert r_co_con.json()["detail"]["ma_loi"] == "CATEGORY_HAS_CHILDREN"

            r_rename = await cli.put(
                f"/api/san-pham-quan-tri/danh-muc/{ten_nhom_con}",
                json={"item_group_name": "TenKhac"},
            )
            assert r_rename.status_code == 403

            # Bo-chon phải lập tức có danh mục mới
            bo_chon = (await cli.get("/api/san-pham-quan-tri/bo-chon")).json()
            ten_cac_nhom = {g["name"] for g in bo_chon["item_groups"]}
            assert ten_nhom_cha in ten_cac_nhom and ten_nhom_con in ten_cac_nhom
            uom_chuan = bo_chon["uoms"][0]["name"]

            # --- AC #9 & #3: Tạo sản phẩm kèm giá trong một form, xác minh Item & Item Price thật trên ERPNext ---
            sku_co_gia = f"{RUN_TAG}-SP-PRICED"
            r_tao_1 = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_co_gia,
                    "item_name": f"Serum B5 Cấp Ẩm {RUN_TAG}",
                    "item_group": ten_nhom_con,
                    "stock_uom": uom_chuan,
                    "brand": "",
                    "description": "Serum phục hồi màng ẩm",
                    "gia_ban_vnd": 345000,
                },
            )
            assert r_tao_1.status_code == 201, r_tao_1.text
            sp1 = r_tao_1.json()["san_pham"]
            assert sp1["co_gia"] is True and sp1["gia_ban_vnd"] == 345000
            assert sp1["co_bin"] is False and sp1["ton_kha_dung"] is None
            assert sp1["trang_thai_kinh_doanh"] == "dang_ban"
            assert sp1["san_sang_ban"] is False  # Đang bán nhưng chưa có Bin nên KHÔNG đánh đồng đủ điều kiện bán!
            for fn in TRUONG_TU_VAN_SP10:
                assert fn not in sp1

            # Đối chiếu trực tiếp trên ERPNext sandbox
            erp_sp1 = await nguon.chi_tiet_san_pham_v2(sku_co_gia)
            assert erp_sp1["gia_ban_vnd"] == 345000

            # --- AC #10 & #11: Tạo sản phẩm chưa có giá -> sau đó thiết lập giá -> cập nhật giá không dính cache cũ ---
            sku_chua_gia = f"{RUN_TAG}-SP-NOPRICE"
            r_tao_2 = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_chua_gia,
                    "item_name": f"Sữa Rửa Mặt Dịu Nhẹ {RUN_TAG}",
                    "item_group": ten_nhom_con,
                    "stock_uom": uom_chuan,
                },
            )
            assert r_tao_2.status_code == 201
            assert r_tao_2.json()["san_pham"]["co_gia"] is False
            assert r_tao_2.json()["san_pham"]["gia_ban_vnd"] is None

            r_set_gia = await cli.put(
                f"/api/san-pham-quan-tri/{sku_chua_gia}/gia",
                json={"gia_ban_vnd": 165000},
            )
            assert r_set_gia.status_code == 200
            assert r_set_gia.json()["gia_ban_vnd"] == 165000

            # Bơm giá vào cache của Cổng rồi cập nhật lên 185000 -> phải đọc lại 185000 trực tiếp từ ERPNext
            await nha_may.cong().gia(sku_chua_gia)
            r_up_gia = await cli.put(
                f"/api/san-pham-quan-tri/{sku_chua_gia}/gia",
                json={"gia_ban_vnd": 185000},
            )
            assert r_up_gia.status_code == 200
            assert r_up_gia.json()["gia_ban_vnd"] == 185000
            assert r_up_gia.json()["san_pham"]["gia_ban_vnd"] == 185000

            # --- AC #12: Từ chối giá không hợp lệ (âm, thập phân lẻ) và không tạo Item mồ côi ---
            for gia_sai in (-5000, 120000.5, "khong_phai_so", True):
                r_sai = await cli.put(
                    f"/api/san-pham-quan-tri/{sku_chua_gia}/gia",
                    json={"gia_ban_vnd": gia_sai},
                )
                assert r_sai.status_code == 422, f"Giá sai {gia_sai!r} phải bị chặn 422"

            # --- AC #4 & #8: Sửa sản phẩm từ Dashboard bảo toàn nguyên vẹn dữ liệu tư vấn SP-10 sẵn có trên ERPNext ---
            await nguon.cap_nhat_san_pham_v2(
                sku_co_gia,
                {
                    "custom_skin_type": "Da nhạy cảm",
                    "custom_ingredients": "Panthenol 5%, Hyaluronic Acid",
                },
            )
            ct_truoc = (await cli.get(f"/api/san-pham-quan-tri/{sku_co_gia}")).json()["san_pham"]
            r_sua = await cli.put(
                f"/api/san-pham-quan-tri/{sku_co_gia}",
                json={
                    "item_name": f"Serum B5 Cấp Ẩm Pro {RUN_TAG}",
                    "item_group": ten_nhom_con,
                    "stock_uom": uom_chuan,
                    "brand": "",
                    "description": "Mô tả thương mại đã cập nhật",
                    "expected_modified": ct_truoc["modified"],
                },
            )
            assert r_sua.status_code == 200, r_sua.text
            erp_sau_sua = await nguon.chi_tiet_san_pham_v2(sku_co_gia)
            assert erp_sau_sua["item_name"] == f"Serum B5 Cấp Ẩm Pro {RUN_TAG}"
            assert erp_sau_sua["custom_skin_type"] == "Da nhạy cảm"
            assert erp_sau_sua["custom_ingredients"] == "Panthenol 5%, Hyaluronic Acid"

            # --- AC #15: Xung đột cập nhật đồng thời (stale expected_modified -> 409) & timeout chưa xác định (504) ---
            r_conflict = await cli.put(
                f"/api/san-pham-quan-tri/{sku_co_gia}",
                json={
                    "item_name": "Ghi đè bản cũ",
                    "item_group": ten_nhom_con,
                    "stock_uom": uom_chuan,
                    "expected_modified": "2020-01-01 00:00:00.000000",
                },
            )
            assert r_conflict.status_code == 409
            assert r_conflict.json()["detail"]["ma_loi"] == "CONCURRENT_MODIFICATION_CONFLICT"

            # --- AC #5 & #25: Tải ảnh hợp lệ + proxy an toàn; từ chối file SVG/giả chữ ký ---
            png_bytes = _tao_png_hop_le()
            r_anh_ok = await cli.post(
                f"/api/san-pham-quan-tri/{sku_co_gia}/anh",
                files={"file": ("serum_b5.png", png_bytes, "image/png")},
            )
            assert r_anh_ok.status_code == 200, r_anh_ok.text
            anh_url = r_anh_ok.json()["san_pham"]["anh_url"]
            assert anh_url.startswith("/api/san-pham-quan-tri/anh-tep?duong_dan=")
            assert "8081" not in anh_url

            r_proxy = await cli.get(anh_url)
            assert r_proxy.status_code == 200
            assert r_proxy.headers["content-type"].startswith("image/png")
            assert r_proxy.content[:8] == b"\x89PNG\r\n\x1a\n"

            r_anh_svg = await cli.post(
                f"/api/san-pham-quan-tri/{sku_co_gia}/anh",
                files={"file": ("xss.svg", b"<svg><script>alert(1)</script></svg>", "image/svg+xml")},
            )
            assert r_anh_svg.status_code == 422

            r_anh_spoof = await cli.post(
                f"/api/san-pham-quan-tri/{sku_co_gia}/anh",
                files={"file": ("gia_mao.png", b"NOT_A_REAL_PNG_FILE", "image/png")},
            )
            assert r_anh_spoof.status_code == 422

            # --- AC #7 & #8: Ngừng bán và mở bán lại qua RPC `set_item_status_atomic` (độc lập với embedding) ---
            r_ngung = await cli.post(
                f"/api/san-pham-quan-tri/{sku_chua_gia}/trang-thai-ban",
                json={"ngung_ban": True},
            )
            assert r_ngung.status_code == 200
            assert r_ngung.json()["san_pham"]["trang_thai_kinh_doanh"] == "ngung_ban"
            assert (await nguon.chi_tiet_san_pham_v2(sku_chua_gia))["disabled"] == 1

            r_mo_lai = await cli.post(
                f"/api/san-pham-quan-tri/{sku_chua_gia}/trang-thai-ban",
                json={"ngung_ban": False},
            )
            assert r_mo_lai.status_code == 200
            assert r_mo_lai.json()["san_pham"]["trang_thai_kinh_doanh"] == "dang_ban"

            # --- AC #1 & #2: Danh sách, tìm kiếm, phân trang, lọc đa trạng thái & sentinel thương hiệu rỗng ---
            r_ds = await cli.get(
                "/api/san-pham-quan-tri",
                params={
                    "q": RUN_TAG,
                    "danh_muc": [ten_nhom_con],
                    "thuong_hieu": [CHUA_GAN_THUONG_HIEU],
                    "tinh_trang_ton": ["chua_co_bin"],
                    "page": 1,
                    "page_size": 1,
                },
            )
            assert r_ds.status_code == 200
            dl_ds = r_ds.json()
            assert dl_ds["total"] == 2
            assert dl_ds["total_pages"] == 2
            assert len(dl_ds["items"]) == 1

            # --- AC #14: Lỗi một phần khi Item đã lưu nhưng Item Price lỗi -> trả 207, cho phép lưu lại riêng giá ---
            sku_partial = f"{RUN_TAG}-SP-PARTIAL"
            luu_gia_goc = nguon.luu_gia_ban_nguyen_tu

            async def _gia_loi_tam_thoi(*_a: Any, **_kw: Any) -> dict[str, Any]:
                raise LoiKetNoiHoacHeThongERP(
                    "Giả lập gián đoạn khi ghi Item Price",
                    phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
                    ma_loi="SIMULATED_PRICE_WRITE_FAILURE",
                    http_status=503,
                )

            monkeypatch.setattr(nguon, "luu_gia_ban_nguyen_tu", _gia_loi_tam_thoi)
            r_partial = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_partial,
                    "item_name": f"Kem Chống Nắng Partial {RUN_TAG}",
                    "item_group": ten_nhom_con,
                    "stock_uom": uom_chuan,
                    "gia_ban_vnd": 290000,
                },
            )
            assert r_partial.status_code == 207, r_partial.text
            body_partial = r_partial.json()
            assert body_partial["ok"] is False
            assert body_partial["partial_success"] is True
            assert body_partial["item_saved"] is True
            assert body_partial["price_saved"] is False

            # Khôi phục hàm lưu giá và thử lại riêng bước thiết lập giá -> thành công, 0 tạo trùng Item
            monkeypatch.setattr(nguon, "luu_gia_ban_nguyen_tu", luu_gia_goc)
            r_retry_gia = await cli.put(
                f"/api/san-pham-quan-tri/{sku_partial}/gia",
                json={"gia_ban_vnd": 290000},
            )
            assert r_retry_gia.status_code == 200
            assert r_retry_gia.json()["gia_ban_vnd"] == 290000

            # --- AC #15 (nhánh timeout ghi chưa xác định kết quả -> 504) ---
            async def _gia_timeout(*_a: Any, **_kw: Any) -> dict[str, Any]:
                raise LoiChuaXacDinhKetQuaERP(
                    "ReadTimeout khi ghi giá bán",
                    ma_loi="WRITE_TIMEOUT_OUTCOME_UNCERTAIN",
                    http_status=504,
                )

            monkeypatch.setattr(nguon, "luu_gia_ban_nguyen_tu", _gia_timeout)
            r_to = await cli.put(
                f"/api/san-pham-quan-tri/{sku_partial}/gia",
                json={"gia_ban_vnd": 310000},
            )
            assert r_to.status_code == 504
            assert r_to.json()["detail"]["ket_qua_chua_xac_dinh"] is True
            assert r_to.json()["detail"]["duoc_phep_retry_key_moi"] is False
            monkeypatch.setattr(nguon, "luu_gia_ban_nguyen_tu", luu_gia_goc)

            # --- AC #28: Đối chiếu sự kiện audit đã ghi thật vào bảng `events` trên PostgreSQL `kiemthu` ---
            kinds_da_ghi = await pool.fetch(
                "SELECT kind FROM events WHERE actor = $1",
                nv["ten_dang_nhap"],
            )
            tap_kind = {str(r["kind"]) for r in kinds_da_ghi}
            assert {
                "san_pham.danh_muc_tao",
                "san_pham.tao",
                "san_pham.cap_nhat",
                "san_pham.tai_anh",
                "san_pham.doi_trang_thai",
                "gia_ban.cap_nhat",
                "gia_ban.cap_nhat_loi",
            } <= tap_kind

            # Dọn các dòng `events` của actor kiểm thử bằng biến phiên hợp lệ để giữ sạch `kiemthu`
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL cskh.cho_xoa_nhat_ky = 'on'")
                    await conn.execute("DELETE FROM events WHERE actor = $1", nv["ten_dang_nhap"])

    _chay(_run())


# ==============================================================================
#  NHÓM E — Hồi quy tinh chỉnh WP-CM-07 (Mục 4.3, 6.2, 6.3)
# ==============================================================================


def test_truy_van_san_pham_dashboard_khong_phu_thuoc_sp10_nhung_adapter_van_giu_sp10(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.2: API Dashboard không truy vấn `custom_skin_type`, còn Adapter v2 mặc định vẫn bảo toàn SP-10."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_sp10_decouple", {"kho.doc"})
        cac_fields_item_da_goi: list[list[str]] = []

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/api/resource/Item":
                raw_fields = req.url.params.get("fields") or "[]"
                ds_f = json.loads(raw_fields)
                cac_fields_item_da_goi.append(ds_f)
                # Mô phỏng đúng hành vi ERPNext chưa cài Custom Fields SP-10 (cổng 8080):
                # nếu truy vấn chứa custom_skin_type -> ném ngay 417 DataError!
                if "custom_skin_type" in ds_f:
                    return httpx.Response(
                        417,
                        json={
                            "exc_type": "DataError",
                            "_server_messages": json.dumps(
                                [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                            ),
                        },
                    )
                if ds_f == ["name"]:
                    return httpx.Response(200, json={"data": [{"name": "SKU-CLEAN-01"}]})
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "SKU-CLEAN-01",
                                "item_code": "SKU-CLEAN-01",
                                "item_name": "Sữa rửa mặt dịu nhẹ",
                                "item_group": "Products",
                                "brand": "BLANICA",
                                "stock_uom": "Nos",
                                "description": "Dịu nhẹ",
                                "image": "",
                                "disabled": 0,
                                "is_sales_item": 1,
                                "is_stock_item": 1,
                                "modified": "2026-12-06 10:00:00",
                            }
                        ]
                    },
                )
            if path == "/api/resource/Item Price":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "IP-01",
                                "item_code": "SKU-CLEAN-01",
                                "price_list": PL_RETAIL,
                                "price_list_rate": 290000,
                                "currency": "VND",
                                "selling": 1,
                            }
                        ]
                    },
                )
            if path == "/api/resource/Bin":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "BIN-01",
                                "item_code": "SKU-CLEAN-01",
                                "warehouse": "WH_MAIN - POC",
                                "actual_qty": 12,
                                "reserved_qty": 0,
                                "reserved_stock": 2,
                            }
                        ]
                    },
                )
            if path == "/api/method/cskh_commerce.inventory_rpc.get_sellable_stock":
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "ok": True,
                            "actual_qty": 12,
                            "reserved_stock": 2,
                            "available_for_sale": 10,
                            "hold_active": False,
                            "stock_state": "IN_STOCK",
                        }
                    },
                )
            return httpx.Response(404, json={"message": "Not found"})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. API Dashboard truyền bao_gom_tu_van_sp10=False -> chạy 200 mượt mà, 0 chạm custom_skin_type
            r_list = await cli.get("/api/san-pham-quan-tri")
            assert r_list.status_code == 200, r_list.text
            items = r_list.json()["items"]
            assert len(items) == 1
            assert items[0]["item_code"] == "SKU-CLEAN-01"
            assert items[0]["gia_ban_vnd"] == 290000
            assert items[0]["ton_kha_dung"] == 10
            for ds_f in cac_fields_item_da_goi:
                for fn in TRUONG_TU_VAN_SP10:
                    assert fn not in ds_f

            # 2. Adapter v2 gọi mặc định (bao_gom_tu_van_sp10=True) vẫn yêu cầu đủ 6 trường SP-10
            #    và nhận phân loại chuẩn ERPNEXT_SCHEMA_NOT_READY khi môi trường thiếu trường
            with pytest.raises(LoiKetNoiHoacHeThongERP) as exc_info:
                await nguon.danh_sach_san_pham_phan_trang()
            assert exc_info.value.ma_loi == "ERPNEXT_SCHEMA_NOT_READY"

    _chay(_run())


def test_phan_loai_chinh_xac_6_nhom_loi_tich_hop_erpnext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.3: Phân biệt chính xác 6 nhóm lỗi tích hợp, không gán nhầm 'mất kết nối'."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_err_classify", {"kho.doc", "khuyen_mai.doc"})
        kich_ban = {"che_do": "thieu_app_vi"}

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            mode = kich_ban["che_do"]
            if mode == "thieu_app_vi":
                return httpx.Response(
                    500,
                    json={
                        "exc_type": "AppNotInstalledError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Chưa cài đặt ứng dụng cskh_commerce"})]
                        ),
                    },
                )
            if mode == "thieu_schema_vi":
                return httpx.Response(
                    417,
                    json={
                        "exc_type": "DataError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                        ),
                    },
                )
            if mode == "thieu_quyen":
                return httpx.Response(
                    403,
                    json={
                        "exc_type": "PermissionError",
                        "message": {"ok": False, "error_code": "RPC_ACCESS_DENIED", "message": "Không có quyền RPC"},
                    },
                )
            if mode == "mat_ket_noi":
                raise httpx.ConnectError("Connection refused", request=req)
            if mode == "loi_he_thong_500":
                return httpx.Response(
                    500,
                    json={"exc_type": "TypeError", "exception": "TypeError: unexpected internal failure"},
                )
            return httpx.Response(422, json={"message": {"ok": False, "error_code": "INVALID_PROMO_INPUT", "message": "Sai dữ liệu"}})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. Thiếu Custom App cskh_commerce -> thieu_custom_app (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_app_vi"
            r1 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r1.status_code == 503
            d1 = r1.json()["detail"]
            assert d1["ma_loi"] == "ERPNEXT_MISSING_CSKH_COMMERCE_APP"
            assert d1["nhom_loi_ui"] == "thieu_custom_app"
            assert d1["cho_phep_ghi"] is False
            assert "mất kết nối" not in d1["tieu_de_loi"].lower()
            assert "mất kết nối" not in d1["thong_diep"].lower()

            # 2. Thiếu Schema / Custom Field -> schema_chua_san_sang (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_schema_vi"
            r2 = await cli.get("/api/san-pham-quan-tri")
            assert r2.status_code == 503
            d2 = r2.json()["detail"]
            assert d2["ma_loi"] == "ERPNEXT_SCHEMA_NOT_READY"
            assert d2["nhom_loi_ui"] == "schema_chua_san_sang"
            assert d2["cho_phep_ghi"] is False
            assert "mất kết nối" not in d2["tieu_de_loi"].lower()

            # 3. Thiếu quyền truy cập -> 403 thieu_quyen_truy_cap
            kich_ban["che_do"] = "thieu_quyen"
            r3 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r3.status_code == 403
            d3 = r3.json()["detail"]
            assert d3["nhom_loi_ui"] == "thieu_quyen_truy_cap"
            assert d3["cho_phep_ghi"] is False

            # 4. Đứt kết nối mạng thật -> 503 mat_ket_noi
            kich_ban["che_do"] = "mat_ket_noi"
            r4 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r4.status_code == 503
            d4 = r4.json()["detail"]
            assert d4["nhom_loi_ui"] == "mat_ket_noi"
            assert d4["cho_phep_ghi"] is False

            # 5. Lỗi 500 nội bộ máy chủ -> 502 loi_he_thong (phân biệt với mất kết nối)
            kich_ban["che_do"] = "loi_he_thong_500"
            r5 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r5.status_code == 502
            d5 = r5.json()["detail"]
            assert d5["nhom_loi_ui"] == "loi_he_thong"
            assert "mất kết nối" not in d5["tieu_de_loi"].lower()

            # 6. Dữ liệu không hợp lệ -> 422 du_lieu_khong_hop_le
            kich_ban["che_do"] = "du_lieu_sai"
            r6 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r6.status_code == 422
            d6 = r6.json()["detail"]
            assert d6["nhom_loi_ui"] == "du_lieu_khong_hop_le"
            assert d6["cho_phep_ghi"] is True

    _chay(_run())


def test_sandbox_tu_sinh_policy_code_idempotent_va_bao_toan_priority_status_khi_sua(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[API_INTEGRATION] Mục 4.2 & 4.3 trên `erpnext-kiemthu:8081`:
    - Không gửi `policy_code` khi tạo mới -> Backend tự sinh mã duy nhất tất định và replay cùng `idempotency_key` trả đúng 1 mã.
    - Chỉnh sửa chương trình đang `paused` hoặc `draft` với `priority` riêng mà không gửi `status`/`priority` -> bảo toàn nguyên vẹn.
    """

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_km_auto_code", {"khuyen_mai.doc", "khuyen_mai.sua"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, _, pool):
            idem_tao = f"idem-autocode-{RUN_TAG}-{uuid.uuid4().hex[:6]}"
            ma_voucher = f"AUTO{int(time.time()) % 1000000}"
            body_tao = {
                "idempotency_key": idem_tao,
                "title": f"Ưu đãi tự sinh mã {RUN_TAG}",
                "policy_type": "voucher",
                "voucher_code": ma_voucher,
                "discount_scope": "order",
                "discount_type": "percent",
                "discount_value": 12,
                "max_discount_vnd": 45000,
                "min_order_amount_vnd": 250000,
                "priority": 37,
                "status": "active",
            }
            r1 = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r1.status_code == 201, r1.text
            pol1 = r1.json()["policy"]
            ma_sinh = pol1["policy_code"]
            assert ma_sinh.startswith("KMVC-")
            assert pol1["priority"] == 37
            assert pol1["dang_bat"] is True

            # Phát lại cùng idempotency_key -> trả 200 idempotent_replay=True với ĐÚNG CÙNG policy_code
            r_replay = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r_replay.status_code == 200, r_replay.text
            assert r_replay.json()["idempotent_replay"] is True
            assert r_replay.json()["policy"]["policy_code"] == ma_sinh

            # Tạm dừng chương trình (status="paused", enabled=0)
            r_pause = await cli.post(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}/trang-thai",
                json={
                    "idempotency_key": f"idem-pause-auto-{RUN_TAG}",
                    "status": "paused",
                    "expected_version": pol1["version"],
                },
            )
            assert r_pause.status_code == 200, r_pause.text
            pol_paused = r_pause.json()["policy"]
            assert pol_paused["trang_thai_quan_tri"] == "paused"
            assert pol_paused["dang_bat"] is False

            # Cập nhật nội dung mà KHÔNG gửi `status` và KHÔNG gửi `priority`:
            # phải giữ nguyên `paused` (không tự kích hoạt!) và giữ nguyên `priority == 37`!
            r_edit = await cli.put(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}",
                json={
                    "idempotency_key": f"idem-edit-paused-{RUN_TAG}",
                    "title": f"Ưu đãi đã sửa khi tạm dừng {RUN_TAG}",
                    "policy_type": "voucher",
                    "voucher_code": ma_voucher,
                    "discount_scope": "order",
                    "discount_type": "percent",
                    "discount_value": 15,
                    "max_discount_vnd": 0,
                    "min_order_amount_vnd": 0,
                    "expected_version": pol_paused["version"],
                },
            )
            assert r_edit.status_code == 200, r_edit.text
            pol_after = r_edit.json()["policy"]
            assert pol_after["policy_code"] == ma_sinh
            assert pol_after["trang_thai_quan_tri"] == "paused"
            assert pol_after["dang_bat"] is False
            assert pol_after["trang_thai_hieu_luc"] == "ngung_ap_dung"
            assert pol_after["priority"] == 37
            assert pol_after["discount_value"] == 15
            assert pol_after["max_discount_vnd"] == 0
            assert pol_after["min_order_amount_vnd"] == 0

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL cskh.cho_xoa_nhat_ky = 'on'")
                    await conn.execute("DELETE FROM events WHERE actor = $1", nv["ten_dang_nhap"])

    _chay(_run())


# ==============================================================================
#  NHÓM E — Hồi quy tinh chỉnh WP-CM-07 (Mục 4.3, 6.2, 6.3)
# ==============================================================================


def test_truy_van_san_pham_dashboard_khong_phu_thuoc_sp10_nhung_adapter_van_giu_sp10(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.2: API Dashboard không truy vấn `custom_skin_type`, còn Adapter v2 mặc định vẫn bảo toàn SP-10."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_sp10_decouple", {"kho.doc"})
        cac_fields_item_da_goi: list[list[str]] = []

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/api/resource/Item":
                raw_fields = req.url.params.get("fields") or "[]"
                ds_f = json.loads(raw_fields)
                cac_fields_item_da_goi.append(ds_f)
                # Mô phỏng đúng hành vi ERPNext chưa cài Custom Fields SP-10 (cổng 8080):
                # nếu truy vấn chứa custom_skin_type -> ném ngay 417 DataError!
                if "custom_skin_type" in ds_f:
                    return httpx.Response(
                        417,
                        json={
                            "exc_type": "DataError",
                            "_server_messages": json.dumps(
                                [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                            ),
                        },
                    )
                if ds_f == ["name"]:
                    return httpx.Response(200, json={"data": [{"name": "SKU-CLEAN-01"}]})
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "SKU-CLEAN-01",
                                "item_code": "SKU-CLEAN-01",
                                "item_name": "Sữa rửa mặt dịu nhẹ",
                                "item_group": "Products",
                                "brand": "BLANICA",
                                "stock_uom": "Nos",
                                "description": "Dịu nhẹ",
                                "image": "",
                                "disabled": 0,
                                "is_sales_item": 1,
                                "is_stock_item": 1,
                                "modified": "2026-12-06 10:00:00",
                            }
                        ]
                    },
                )
            if path == "/api/resource/Item Price":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "IP-01",
                                "item_code": "SKU-CLEAN-01",
                                "price_list": PL_RETAIL,
                                "price_list_rate": 290000,
                                "currency": "VND",
                                "selling": 1,
                            }
                        ]
                    },
                )
            if path == "/api/resource/Bin":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "BIN-01",
                                "item_code": "SKU-CLEAN-01",
                                "warehouse": "WH_MAIN - POC",
                                "actual_qty": 12,
                                "reserved_qty": 0,
                                "reserved_stock": 2,
                            }
                        ]
                    },
                )
            if path == "/api/method/cskh_commerce.inventory_rpc.get_sellable_stock":
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "ok": True,
                            "actual_qty": 12,
                            "reserved_stock": 2,
                            "available_for_sale": 10,
                            "hold_active": False,
                            "stock_state": "IN_STOCK",
                        }
                    },
                )
            return httpx.Response(404, json={"message": "Not found"})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. API Dashboard truyền bao_gom_tu_van_sp10=False -> chạy 200 mượt mà, 0 chạm custom_skin_type
            r_list = await cli.get("/api/san-pham-quan-tri")
            assert r_list.status_code == 200, r_list.text
            items = r_list.json()["items"]
            assert len(items) == 1
            assert items[0]["item_code"] == "SKU-CLEAN-01"
            assert items[0]["gia_ban_vnd"] == 290000
            assert items[0]["ton_kha_dung"] == 10
            for ds_f in cac_fields_item_da_goi:
                for fn in TRUONG_TU_VAN_SP10:
                    assert fn not in ds_f

            # 2. Adapter v2 gọi mặc định (bao_gom_tu_van_sp10=True) vẫn yêu cầu đủ 6 trường SP-10
            #    và nhận phân loại chuẩn ERPNEXT_SCHEMA_NOT_READY khi môi trường thiếu trường
            with pytest.raises(LoiKetNoiHoacHeThongERP) as exc_info:
                await nguon.danh_sach_san_pham_phan_trang()
            assert exc_info.value.ma_loi == "ERPNEXT_SCHEMA_NOT_READY"

    _chay(_run())


def test_phan_loai_chinh_xac_6_nhom_loi_tich_hop_erpnext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.3: Phân biệt chính xác 6 nhóm lỗi tích hợp, không gán nhầm 'mất kết nối'."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_err_classify", {"kho.doc", "khuyen_mai.doc"})
        kich_ban = {"che_do": "thieu_app_vi"}

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            mode = kich_ban["che_do"]
            if mode == "thieu_app_vi":
                return httpx.Response(
                    500,
                    json={
                        "exc_type": "AppNotInstalledError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Chưa cài đặt ứng dụng cskh_commerce"})]
                        ),
                    },
                )
            if mode == "thieu_schema_vi":
                return httpx.Response(
                    417,
                    json={
                        "exc_type": "DataError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                        ),
                    },
                )
            if mode == "thieu_quyen":
                return httpx.Response(
                    403,
                    json={
                        "exc_type": "PermissionError",
                        "message": {"ok": False, "error_code": "RPC_ACCESS_DENIED", "message": "Không có quyền RPC"},
                    },
                )
            if mode == "mat_ket_noi":
                raise httpx.ConnectError("Connection refused", request=req)
            if mode == "loi_he_thong_500":
                return httpx.Response(
                    500,
                    json={"exc_type": "TypeError", "exception": "TypeError: unexpected internal failure"},
                )
            return httpx.Response(422, json={"message": {"ok": False, "error_code": "INVALID_PROMO_INPUT", "message": "Sai dữ liệu"}})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. Thiếu Custom App cskh_commerce -> thieu_custom_app (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_app_vi"
            r1 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r1.status_code == 503
            d1 = r1.json()["detail"]
            assert d1["ma_loi"] == "ERPNEXT_MISSING_CSKH_COMMERCE_APP"
            assert d1["nhom_loi_ui"] == "thieu_custom_app"
            assert d1["cho_phep_ghi"] is False
            assert "mất kết nối" not in d1["tieu_de_loi"].lower()
            assert "mất kết nối" not in d1["thong_diep"].lower()

            # 2. Thiếu Schema / Custom Field -> schema_chua_san_sang (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_schema_vi"
            r2 = await cli.get("/api/san-pham-quan-tri")
            assert r2.status_code == 503
            d2 = r2.json()["detail"]
            assert d2["ma_loi"] == "ERPNEXT_SCHEMA_NOT_READY"
            assert d2["nhom_loi_ui"] == "schema_chua_san_sang"
            assert d2["cho_phep_ghi"] is False
            assert "mất kết nối" not in d2["tieu_de_loi"].lower()

            # 3. Thiếu quyền truy cập -> 403 thieu_quyen_truy_cap
            kich_ban["che_do"] = "thieu_quyen"
            r3 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r3.status_code == 403
            d3 = r3.json()["detail"]
            assert d3["nhom_loi_ui"] == "thieu_quyen_truy_cap"
            assert d3["cho_phep_ghi"] is False

            # 4. Đứt kết nối mạng thật -> 503 mat_ket_noi
            kich_ban["che_do"] = "mat_ket_noi"
            r4 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r4.status_code == 503
            d4 = r4.json()["detail"]
            assert d4["nhom_loi_ui"] == "mat_ket_noi"
            assert d4["cho_phep_ghi"] is False

            # 5. Lỗi 500 nội bộ máy chủ -> 502 loi_he_thong (phân biệt với mất kết nối)
            kich_ban["che_do"] = "loi_he_thong_500"
            r5 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r5.status_code == 502
            d5 = r5.json()["detail"]
            assert d5["nhom_loi_ui"] == "loi_he_thong"
            assert "mất kết nối" not in d5["tieu_de_loi"].lower()

            # 6. Dữ liệu không hợp lệ -> 422 du_lieu_khong_hop_le
            kich_ban["che_do"] = "du_lieu_sai"
            r6 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r6.status_code == 422
            d6 = r6.json()["detail"]
            assert d6["nhom_loi_ui"] == "du_lieu_khong_hop_le"
            assert d6["cho_phep_ghi"] is True

    _chay(_run())


def test_sandbox_tu_sinh_policy_code_idempotent_va_bao_toan_priority_status_khi_sua(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[API_INTEGRATION] Mục 4.2 & 4.3 trên `erpnext-kiemthu:8081`:
    - Không gửi `policy_code` khi tạo mới -> Backend tự sinh mã duy nhất tất định và replay cùng `idempotency_key` trả đúng 1 mã.
    - Chỉnh sửa chương trình đang `paused` hoặc `draft` với `priority` riêng mà không gửi `status`/`priority` -> bảo toàn nguyên vẹn.
    """

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_km_auto_code", {"khuyen_mai.doc", "khuyen_mai.sua"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, _, pool):
            idem_tao = f"idem-autocode-{RUN_TAG}-{uuid.uuid4().hex[:6]}"
            ma_voucher = f"AUTO{int(time.time()) % 1000000}"
            body_tao = {
                "idempotency_key": idem_tao,
                "title": f"Ưu đãi tự sinh mã {RUN_TAG}",
                "policy_type": "voucher",
                "voucher_code": ma_voucher,
                "discount_scope": "order",
                "discount_type": "percent",
                "discount_value": 12,
                "max_discount_vnd": 45000,
                "min_order_amount_vnd": 250000,
                "priority": 37,
                "status": "active",
            }
            r1 = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r1.status_code == 201, r1.text
            pol1 = r1.json()["policy"]
            ma_sinh = pol1["policy_code"]
            assert ma_sinh.startswith("KMVC-")
            assert pol1["priority"] == 37
            assert pol1["dang_bat"] is True

            # Phát lại cùng idempotency_key -> trả 200 idempotent_replay=True với ĐÚNG CÙNG policy_code
            r_replay = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r_replay.status_code == 200, r_replay.text
            assert r_replay.json()["idempotent_replay"] is True
            assert r_replay.json()["policy"]["policy_code"] == ma_sinh

            # Tạm dừng chương trình (status="paused", enabled=0)
            r_pause = await cli.post(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}/trang-thai",
                json={
                    "idempotency_key": f"idem-pause-auto-{RUN_TAG}",
                    "status": "paused",
                    "expected_version": pol1["version"],
                },
            )
            assert r_pause.status_code == 200, r_pause.text
            pol_paused = r_pause.json()["policy"]
            assert pol_paused["trang_thai_quan_tri"] == "paused"
            assert pol_paused["dang_bat"] is False

            # Cập nhật nội dung mà KHÔNG gửi `status` và KHÔNG gửi `priority`:
            # phải giữ nguyên `paused` (không tự kích hoạt!) và giữ nguyên `priority == 37`!
            r_edit = await cli.put(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}",
                json={
                    "idempotency_key": f"idem-edit-paused-{RUN_TAG}",
                    "title": f"Ưu đãi đã sửa khi tạm dừng {RUN_TAG}",
                    "policy_type": "voucher",
                    "voucher_code": ma_voucher,
                    "discount_scope": "order",
                    "discount_type": "percent",
                    "discount_value": 15,
                    "max_discount_vnd": 0,
                    "min_order_amount_vnd": 0,
                    "expected_version": pol_paused["version"],
                },
            )
            assert r_edit.status_code == 200, r_edit.text
            pol_after = r_edit.json()["policy"]
            assert pol_after["policy_code"] == ma_sinh
            assert pol_after["trang_thai_quan_tri"] == "paused"
            assert pol_after["dang_bat"] is False
            assert pol_after["trang_thai_hieu_luc"] == "ngung_ap_dung"
            assert pol_after["priority"] == 37
            assert pol_after["discount_value"] == 15
            assert pol_after["max_discount_vnd"] == 0
            assert pol_after["min_order_amount_vnd"] == 0

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL cskh.cho_xoa_nhat_ky = 'on'")
                    await conn.execute("DELETE FROM events WHERE actor = $1", nv["ten_dang_nhap"])

    _chay(_run())


# ==============================================================================
#  NHÓM C — Khuyến mãi Tự động, Voucher, KM-01..04, Version Conflict & quote_order (AC #16..21)
# ==============================================================================


def test_ac16_to_21_khuyen_mai_auto_voucher_version_conflict_va_quote_order_that(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[API_INTEGRATION] AC #16..21: Quản trị khuyến mãi auto & voucher, hiệu lực VN, xung đột version & quote_order."""

    async def _run() -> None:
        nv = _nguoi_gia_lap(
            f"nv_km_{RUN_TAG.lower()}",
            {"kho.doc", "san_pham.sua", "gia_ban.sua", "khuyen_mai.doc", "khuyen_mai.sua"},
        )
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, pool):
            # Chuẩn bị 1 SKU đủ điều kiện bán (có giá + nhập tồn qua post_stock_entry_atomic) để kiểm chứng quote_order
            bo_chon = (await cli.get("/api/san-pham-quan-tri/bo-chon")).json()
            nhom_la = next(g["name"] for g in bo_chon["item_groups"] if int(g.get("is_group") or 0) == 0)
            uom_chuan = bo_chon["uoms"][0]["name"]
            sku_km = f"{RUN_TAG}-SKU-QUOTE"

            r_sp = await cli.post(
                "/api/san-pham-quan-tri",
                json={
                    "item_code": sku_km,
                    "item_name": f"Tinh Chất Kiểm Thử KM {RUN_TAG}",
                    "item_group": nhom_la,
                    "stock_uom": uom_chuan,
                    "gia_ban_vnd": 400000,
                },
            )
            assert r_sp.status_code == 201, r_sp.text
            await nguon.post_stock_entry_atomic(
                {
                    "idempotency_key": f"idem-se-{RUN_TAG}",
                    "stock_entry_type": "Material Receipt",
                    "items": [{"item_code": sku_km, "qty": 10, "t_warehouse": "WH_MAIN - POC", "basic_rate": 150000}],
                }
            )

            now_vn = datetime.now(MUI_GIO_VN)
            tu_qua_khu = (now_vn - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            den_tuong_lai = (now_vn + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
            tu_ngay_mai = (now_vn + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
            den_tuan_sau = (now_vn + timedelta(days=9)).strftime("%Y-%m-%d %H:%M:%S")

            # --- AC #16 & #18: Tạo, xem và cập nhật chương trình TỰ ĐỘNG theo SKU cụ thể ---
            ma_auto = f"AUTO-{RUN_TAG}"
            r_auto = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-auto-create-{RUN_TAG}",
                    "policy_code": ma_auto,
                    "title": f"Giảm tự động 10% SKU {RUN_TAG}",
                    "policy_type": "auto",
                    "discount_scope": "item",
                    "discount_type": "percent",
                    "discount_value": 10,
                    "max_discount_vnd": 50000,
                    "min_order_amount_vnd": 200000,
                    "min_item_qty": 1,
                    "applicable_items": [sku_km],
                    "valid_from": tu_qua_khu,
                    "valid_upto": den_tuong_lai,
                    "priority": 5,
                    "status": "active",
                },
            )
            assert r_auto.status_code == 201, r_auto.text
            pol_auto = r_auto.json()["policy"]
            assert pol_auto["trang_thai_hieu_luc"] == "dang_ap_dung"
            assert pol_auto["version"] == 1

            # Cập nhật mức giảm tối đa lên 60000 -> version tăng lên 2
            r_auto_up = await cli.put(
                f"/api/khuyen-mai-quan-tri/{ma_auto}",
                json={
                    "idempotency_key": f"idem-auto-up-{RUN_TAG}",
                    "title": f"Giảm tự động 10% SKU {RUN_TAG} (Nâng trần)",
                    "policy_type": "auto",
                    "discount_scope": "item",
                    "discount_type": "percent",
                    "discount_value": 10,
                    "max_discount_vnd": 60000,
                    "min_order_amount_vnd": 200000,
                    "min_item_qty": 1,
                    "applicable_items": [sku_km],
                    "valid_from": tu_qua_khu,
                    "valid_upto": den_tuong_lai,
                    "priority": 5,
                    "status": "active",
                    "expected_version": 1,
                },
            )
            assert r_auto_up.status_code == 200, r_auto_up.text
            assert r_auto_up.json()["policy"]["version"] == 2
            assert r_auto_up.json()["policy"]["max_discount_vnd"] == 60000

            # --- AC #20: Revision conflict khi gửi expected_version cũ (=1) ---
            r_ver_conflict = await cli.put(
                f"/api/khuyen-mai-quan-tri/{ma_auto}",
                json={
                    "idempotency_key": f"idem-auto-stale-{RUN_TAG}",
                    "title": "Bản ghi đè lỗi thời",
                    "policy_type": "auto",
                    "discount_scope": "item",
                    "discount_type": "percent",
                    "discount_value": 15,
                    "applicable_items": [sku_km],
                    "expected_version": 1,
                },
            )
            assert r_ver_conflict.status_code == 409, r_ver_conflict.text
            assert r_ver_conflict.json()["detail"]["ma_loi"] == "POLICY_VERSION_CONFLICT"

            # --- AC #17, #19, #20: Tạo VOUCHER, kiểm tra mã trùng, phạm vi ngoài Must, bật/tắt & chưa bắt đầu ---
            ma_vc_policy = f"VC-{RUN_TAG}"
            ma_voucher = f"BLANICA{int(time.time()) % 100000}"
            r_vc = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-vc-create-{RUN_TAG}",
                    "policy_code": ma_vc_policy,
                    "title": f"Voucher giảm 70K {RUN_TAG}",
                    "policy_type": "voucher",
                    "voucher_code": ma_voucher,
                    "discount_scope": "order",
                    "discount_type": "fixed",
                    "discount_value": 70000,
                    "min_order_amount_vnd": 300000,
                    "max_total_uses": 5,
                    "max_per_customer": 1,
                    "valid_from": tu_qua_khu,
                    "valid_upto": den_tuong_lai,
                    "priority": 10,
                    "status": "active",
                },
            )
            assert r_vc.status_code == 201, r_vc.text
            assert r_vc.json()["policy"]["voucher_code"] == ma_voucher

            # Trùng mã voucher -> 409 DUPLICATE_VOUCHER_CODE
            r_dup_vc = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-vc-dup-{RUN_TAG}",
                    "policy_code": f"VC-DUP-{RUN_TAG}",
                    "title": "Voucher trùng mã",
                    "policy_type": "voucher",
                    "voucher_code": ma_voucher,
                    "discount_scope": "order",
                    "discount_type": "fixed",
                    "discount_value": 50000,
                },
            )
            assert r_dup_vc.status_code == 409
            assert r_dup_vc.json()["detail"]["ma_loi"] == "DUPLICATE_VOUCHER_CODE"

            # Phạm vi ngoài Must (`shipping`) hoặc sửa trực tiếp `used_count` -> 422
            r_ngoai_must = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-ship-{RUN_TAG}",
                    "policy_code": f"SHIP-{RUN_TAG}",
                    "title": "Freeship ngoài Must",
                    "policy_type": "auto",
                    "discount_scope": "shipping",
                    "discount_type": "fixed",
                    "discount_value": 30000,
                },
            )
            assert r_ngoai_must.status_code == 422
            assert "UNSUPPORTED_PROMO_SCOPE_MUST_ONLY" in json.dumps(r_ngoai_must.json())

            r_sua_used = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-used-{RUN_TAG}",
                    "policy_code": f"USED-{RUN_TAG}",
                    "title": "Cố sửa used_count",
                    "policy_type": "auto",
                    "discount_scope": "order",
                    "discount_type": "fixed",
                    "discount_value": 10000,
                    "used_count": 99,
                },
            )
            assert r_sua_used.status_code == 422

            # Chính sách bật nhưng ngày bắt đầu ở tương lai -> `chua_bat_dau` (không báo nhầm `dang_ap_dung`!)
            ma_tuong_lai = f"FUT-{RUN_TAG}"
            r_fut = await cli.post(
                "/api/khuyen-mai-quan-tri",
                json={
                    "idempotency_key": f"idem-fut-{RUN_TAG}",
                    "policy_code": ma_tuong_lai,
                    "title": f"Khuyến mãi sắp mở {RUN_TAG}",
                    "policy_type": "auto",
                    "discount_scope": "category",
                    "applicable_categories": [nhom_la],
                    "discount_type": "percent",
                    "discount_value": 5,
                    "valid_from": tu_ngay_mai,
                    "valid_upto": den_tuan_sau,
                    "status": "active",
                },
            )
            assert r_fut.status_code == 201, r_fut.text
            assert r_fut.json()["policy"]["dang_bat"] is True
            assert r_fut.json()["policy"]["trang_thai_hieu_luc"] == "chua_bat_dau"

            # --- AC #21: Chính sách tạo qua Dashboard được `quote_order` thực tế áp dụng chính xác ---
            r_quote_vc = await cli.post(
                "/api/khuyen-mai-quan-tri/kiem-thu-bao-gia",
                json={"items": [{"item_code": sku_km, "qty": 1}], "voucher_code": ma_voucher},
            )
            assert r_quote_vc.status_code == 200, r_quote_vc.text
            quote_vc = r_quote_vc.json()["quote_result"]["quote"]
            assert quote_vc["grand_total_vnd"] == 330000

            # Tạm dừng voucher qua API đổi trạng thái -> trạng thái thành `ngung_ap_dung`
            r_pause = await cli.post(
                f"/api/khuyen-mai-quan-tri/{ma_vc_policy}/trang-thai",
                json={
                    "idempotency_key": f"idem-pause-{RUN_TAG}",
                    "status": "paused",
                    "expected_version": 1,
                },
            )
            assert r_pause.status_code == 200
            assert r_pause.json()["policy"]["trang_thai_hieu_luc"] == "ngung_ap_dung"

            # Lọc danh sách theo nhiều trạng thái trên API
            r_loc = await cli.get(
                "/api/khuyen-mai-quan-tri",
                params={
                    "q": RUN_TAG,
                    "trang_thai_hieu_luc": ["chua_bat_dau", "ngung_ap_dung"],
                },
            )
            assert r_loc.status_code == 200
            ma_khop = {p["policy_code"] for p in r_loc.json()["policies"]}
            assert ma_khop == {ma_tuong_lai, ma_vc_policy}

            # AC #28: Kiểm tra audit log khuyến mãi và dọn sạch dòng tạm
            kinds_km = await pool.fetch("SELECT kind FROM events WHERE actor = $1", nv["ten_dang_nhap"])
            tap_kind_km = {str(r["kind"]) for r in kinds_km}
            assert {"khuyen_mai.tao", "khuyen_mai.cap_nhat", "khuyen_mai.doi_trang_thai"} <= tap_kind_km

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL cskh.cho_xoa_nhat_ky = 'on'")
                    await conn.execute("DELETE FROM events WHERE actor = $1", nv["ten_dang_nhap"])

    _chay(_run())


# ==============================================================================
#  NHÓM E — Hồi quy tinh chỉnh WP-CM-07 (Mục 4.3, 6.2, 6.3)
# ==============================================================================


def test_truy_van_san_pham_dashboard_khong_phu_thuoc_sp10_nhung_adapter_van_giu_sp10(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.2: API Dashboard không truy vấn `custom_skin_type`, còn Adapter v2 mặc định vẫn bảo toàn SP-10."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_sp10_decouple", {"kho.doc"})
        cac_fields_item_da_goi: list[list[str]] = []

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/api/resource/Item":
                raw_fields = req.url.params.get("fields") or "[]"
                ds_f = json.loads(raw_fields)
                cac_fields_item_da_goi.append(ds_f)
                # Mô phỏng đúng hành vi ERPNext chưa cài Custom Fields SP-10 (cổng 8080):
                # nếu truy vấn chứa custom_skin_type -> ném ngay 417 DataError!
                if "custom_skin_type" in ds_f:
                    return httpx.Response(
                        417,
                        json={
                            "exc_type": "DataError",
                            "_server_messages": json.dumps(
                                [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                            ),
                        },
                    )
                if ds_f == ["name"]:
                    return httpx.Response(200, json={"data": [{"name": "SKU-CLEAN-01"}]})
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "SKU-CLEAN-01",
                                "item_code": "SKU-CLEAN-01",
                                "item_name": "Sữa rửa mặt dịu nhẹ",
                                "item_group": "Products",
                                "brand": "BLANICA",
                                "stock_uom": "Nos",
                                "description": "Dịu nhẹ",
                                "image": "",
                                "disabled": 0,
                                "is_sales_item": 1,
                                "is_stock_item": 1,
                                "modified": "2026-12-06 10:00:00",
                            }
                        ]
                    },
                )
            if path == "/api/resource/Item Price":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "IP-01",
                                "item_code": "SKU-CLEAN-01",
                                "price_list": PL_RETAIL,
                                "price_list_rate": 290000,
                                "currency": "VND",
                                "selling": 1,
                            }
                        ]
                    },
                )
            if path == "/api/resource/Bin":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "name": "BIN-01",
                                "item_code": "SKU-CLEAN-01",
                                "warehouse": "WH_MAIN - POC",
                                "actual_qty": 12,
                                "reserved_qty": 0,
                                "reserved_stock": 2,
                            }
                        ]
                    },
                )
            if path == "/api/method/cskh_commerce.inventory_rpc.get_sellable_stock":
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "ok": True,
                            "actual_qty": 12,
                            "reserved_stock": 2,
                            "available_for_sale": 10,
                            "hold_active": False,
                            "stock_state": "IN_STOCK",
                        }
                    },
                )
            return httpx.Response(404, json={"message": "Not found"})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. API Dashboard truyền bao_gom_tu_van_sp10=False -> chạy 200 mượt mà, 0 chạm custom_skin_type
            r_list = await cli.get("/api/san-pham-quan-tri")
            assert r_list.status_code == 200, r_list.text
            items = r_list.json()["items"]
            assert len(items) == 1
            assert items[0]["item_code"] == "SKU-CLEAN-01"
            assert items[0]["gia_ban_vnd"] == 290000
            assert items[0]["ton_kha_dung"] == 10
            for ds_f in cac_fields_item_da_goi:
                for fn in TRUONG_TU_VAN_SP10:
                    assert fn not in ds_f

            # 2. Adapter v2 gọi mặc định (bao_gom_tu_van_sp10=True) vẫn yêu cầu đủ 6 trường SP-10
            #    và nhận phân loại chuẩn ERPNEXT_SCHEMA_NOT_READY khi môi trường thiếu trường
            with pytest.raises(LoiKetNoiHoacHeThongERP) as exc_info:
                await nguon.danh_sach_san_pham_phan_trang()
            assert exc_info.value.ma_loi == "ERPNEXT_SCHEMA_NOT_READY"

    _chay(_run())


def test_phan_loai_chinh_xac_6_nhom_loi_tich_hop_erpnext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[CONTROLLED_FAULT_INJECTION] Mục 6.3: Phân biệt chính xác 6 nhóm lỗi tích hợp, không gán nhầm 'mất kết nối'."""

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_err_classify", {"kho.doc", "khuyen_mai.doc"})
        kich_ban = {"che_do": "thieu_app_vi"}

        def _transport_handler(req: httpx.Request) -> httpx.Response:
            mode = kich_ban["che_do"]
            if mode == "thieu_app_vi":
                return httpx.Response(
                    500,
                    json={
                        "exc_type": "AppNotInstalledError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Chưa cài đặt ứng dụng cskh_commerce"})]
                        ),
                    },
                )
            if mode == "thieu_schema_vi":
                return httpx.Response(
                    417,
                    json={
                        "exc_type": "DataError",
                        "_server_messages": json.dumps(
                            [json.dumps({"message": "Trường không được phép trong truy vấn: custom_skin_type"})]
                        ),
                    },
                )
            if mode == "thieu_quyen":
                return httpx.Response(
                    403,
                    json={
                        "exc_type": "PermissionError",
                        "message": {"ok": False, "error_code": "RPC_ACCESS_DENIED", "message": "Không có quyền RPC"},
                    },
                )
            if mode == "mat_ket_noi":
                raise httpx.ConnectError("Connection refused", request=req)
            if mode == "loi_he_thong_500":
                return httpx.Response(
                    500,
                    json={"exc_type": "TypeError", "exception": "TypeError: unexpected internal failure"},
                )
            return httpx.Response(422, json={"message": {"ok": False, "error_code": "INVALID_PROMO_INPUT", "message": "Sai dữ liệu"}})

        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, nguon, _):
            await nguon._client.aclose()
            nguon._client = httpx.AsyncClient(
                base_url=EXPECTED_URL,
                transport=httpx.MockTransport(_transport_handler),
            )

            # 1. Thiếu Custom App cskh_commerce -> thieu_custom_app (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_app_vi"
            r1 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r1.status_code == 503
            d1 = r1.json()["detail"]
            assert d1["ma_loi"] == "ERPNEXT_MISSING_CSKH_COMMERCE_APP"
            assert d1["nhom_loi_ui"] == "thieu_custom_app"
            assert d1["cho_phep_ghi"] is False
            assert "mất kết nối" not in d1["tieu_de_loi"].lower()
            assert "mất kết nối" not in d1["thong_diep"].lower()

            # 2. Thiếu Schema / Custom Field -> schema_chua_san_sang (cho_phep_ghi=False, KHÔNG nói mất kết nối)
            kich_ban["che_do"] = "thieu_schema_vi"
            r2 = await cli.get("/api/san-pham-quan-tri")
            assert r2.status_code == 503
            d2 = r2.json()["detail"]
            assert d2["ma_loi"] == "ERPNEXT_SCHEMA_NOT_READY"
            assert d2["nhom_loi_ui"] == "schema_chua_san_sang"
            assert d2["cho_phep_ghi"] is False
            assert "mất kết nối" not in d2["tieu_de_loi"].lower()

            # 3. Thiếu quyền truy cập -> 403 thieu_quyen_truy_cap
            kich_ban["che_do"] = "thieu_quyen"
            r3 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r3.status_code == 403
            d3 = r3.json()["detail"]
            assert d3["nhom_loi_ui"] == "thieu_quyen_truy_cap"
            assert d3["cho_phep_ghi"] is False

            # 4. Đứt kết nối mạng thật -> 503 mat_ket_noi
            kich_ban["che_do"] = "mat_ket_noi"
            r4 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r4.status_code == 503
            d4 = r4.json()["detail"]
            assert d4["nhom_loi_ui"] == "mat_ket_noi"
            assert d4["cho_phep_ghi"] is False

            # 5. Lỗi 500 nội bộ máy chủ -> 502 loi_he_thong (phân biệt với mất kết nối)
            kich_ban["che_do"] = "loi_he_thong_500"
            r5 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r5.status_code == 502
            d5 = r5.json()["detail"]
            assert d5["nhom_loi_ui"] == "loi_he_thong"
            assert "mất kết nối" not in d5["tieu_de_loi"].lower()

            # 6. Dữ liệu không hợp lệ -> 422 du_lieu_khong_hop_le
            kich_ban["che_do"] = "du_lieu_sai"
            r6 = await cli.get("/api/khuyen-mai-quan-tri")
            assert r6.status_code == 422
            d6 = r6.json()["detail"]
            assert d6["nhom_loi_ui"] == "du_lieu_khong_hop_le"
            assert d6["cho_phep_ghi"] is True

    _chay(_run())


def test_sandbox_tu_sinh_policy_code_idempotent_va_bao_toan_priority_status_khi_sua(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[API_INTEGRATION] Mục 4.2 & 4.3 trên `erpnext-kiemthu:8081`:
    - Không gửi `policy_code` khi tạo mới -> Backend tự sinh mã duy nhất tất định và replay cùng `idempotency_key` trả đúng 1 mã.
    - Chỉnh sửa chương trình đang `paused` hoặc `draft` với `priority` riêng mà không gửi `status`/`priority` -> bảo toàn nguyên vẹn.
    """

    async def _run() -> None:
        nv = _nguoi_gia_lap("kt_km_auto_code", {"khuyen_mai.doc", "khuyen_mai.sua"})
        async with _moi_truong_api_kiemthu(monkeypatch, nguoi=nv) as (cli, _, pool):
            idem_tao = f"idem-autocode-{RUN_TAG}-{uuid.uuid4().hex[:6]}"
            ma_voucher = f"AUTO{int(time.time()) % 1000000}"
            body_tao = {
                "idempotency_key": idem_tao,
                "title": f"Ưu đãi tự sinh mã {RUN_TAG}",
                "policy_type": "voucher",
                "voucher_code": ma_voucher,
                "discount_scope": "order",
                "discount_type": "percent",
                "discount_value": 12,
                "max_discount_vnd": 45000,
                "min_order_amount_vnd": 250000,
                "priority": 37,
                "status": "active",
            }
            r1 = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r1.status_code == 201, r1.text
            pol1 = r1.json()["policy"]
            ma_sinh = pol1["policy_code"]
            assert ma_sinh.startswith("KMVC-")
            assert pol1["priority"] == 37
            assert pol1["dang_bat"] is True

            # Phát lại cùng idempotency_key -> trả 200 idempotent_replay=True với ĐÚNG CÙNG policy_code
            r_replay = await cli.post("/api/khuyen-mai-quan-tri", json=body_tao)
            assert r_replay.status_code == 200, r_replay.text
            assert r_replay.json()["idempotent_replay"] is True
            assert r_replay.json()["policy"]["policy_code"] == ma_sinh

            # Tạm dừng chương trình (status="paused", enabled=0)
            r_pause = await cli.post(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}/trang-thai",
                json={
                    "idempotency_key": f"idem-pause-auto-{RUN_TAG}",
                    "status": "paused",
                    "expected_version": pol1["version"],
                },
            )
            assert r_pause.status_code == 200, r_pause.text
            pol_paused = r_pause.json()["policy"]
            assert pol_paused["trang_thai_quan_tri"] == "paused"
            assert pol_paused["dang_bat"] is False

            # Cập nhật nội dung mà KHÔNG gửi `status` và KHÔNG gửi `priority`:
            # phải giữ nguyên `paused` (không tự kích hoạt!) và giữ nguyên `priority == 37`!
            r_edit = await cli.put(
                f"/api/khuyen-mai-quan-tri/{ma_sinh}",
                json={
                    "idempotency_key": f"idem-edit-paused-{RUN_TAG}",
                    "title": f"Ưu đãi đã sửa khi tạm dừng {RUN_TAG}",
                    "policy_type": "voucher",
                    "voucher_code": ma_voucher,
                    "discount_scope": "order",
                    "discount_type": "percent",
                    "discount_value": 15,
                    "max_discount_vnd": 0,
                    "min_order_amount_vnd": 0,
                    "expected_version": pol_paused["version"],
                },
            )
            assert r_edit.status_code == 200, r_edit.text
            pol_after = r_edit.json()["policy"]
            assert pol_after["policy_code"] == ma_sinh
            assert pol_after["trang_thai_quan_tri"] == "paused"
            assert pol_after["dang_bat"] is False
            assert pol_after["trang_thai_hieu_luc"] == "ngung_ap_dung"
            assert pol_after["priority"] == 37
            assert pol_after["discount_value"] == 15
            assert pol_after["max_discount_vnd"] == 0
            assert pol_after["min_order_amount_vnd"] == 0

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL cskh.cho_xoa_nhat_ky = 'on'")
                    await conn.execute("DELETE FROM events WHERE actor = $1", nv["ten_dang_nhap"])

    _chay(_run())

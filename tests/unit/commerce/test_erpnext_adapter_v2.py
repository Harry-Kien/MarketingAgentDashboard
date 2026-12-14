"""
Bộ kiểm thử tích hợp thực tế & tiêm lỗi mạng có kiểm soát cho ERPNext Adapter v2 (WP-PE-06).

Phân loại bằng chứng kiểm thử tường minh (Mục 4):
- `[SANDBOX_INTEGRATION]`: Gọi trực tiếp qua `NguonErpNext` / `Cong` tới `erpnext-kiemthu:8081`
  (`poc.kiemthu.local`, vai trò quyền tối thiểu `CSKH Commerce API`), bảo vệ bởi chốt cô lập 5 lớp
  `assert_poc_isolation` (`0` chạm `nexterp:8080`, `0` chạm `marketing_agent`).
- `[CONTROLLED_FAULT_INJECTION]`: Dùng `httpx.MockTransport` để kiểm chứng tất định các tình huống
  `ReadTimeout`, `ConnectError`, HTTP `504` phi JSON, không tự retry thao tác ghi bằng key mới,
  và chặn tuyệt đối fallback sang `data/catalog.json`.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import zlib
import struct
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu

from agent.erp.cong import Cong
from agent.erp.erpnext import NguonErpNext
from agent.erp.hop_dong import TuChoiERP
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiStockHoldDaCommitERP,
    LoiTuChoiNghiepVuERP,
    PhanLoaiLoiERP,
    tinh_request_hash_chuan,
)
from agent.erp.tep import NguonTep

ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, PL_RETAIL  # noqa: E402
from poc_safety import (  # noqa: E402
    EXPECTED_SITE,
    EXPECTED_URL,
    PocIsolationBlocked,
    assert_poc_isolation,
)

SCRATCH_DIR = Path(
    os.environ.get(
        "CSKH_COMMERCE_TOKEN_DIR",
        str(Path.home() / ".config" / "cskh_commerce"),
    )
)
CSKH_TOKEN_FILE = Path(
    os.environ.get("CSKH_COMMERCE_TOKEN_FILE", str(SCRATCH_DIR / "cskh_commerce_tokens.json"))
)
ADMIN_TOKEN_FILE = Path(
    os.environ.get("POC_ADMIN_TOKEN_FILE", str(SCRATCH_DIR / "poc_tokens.json"))
)
API_EMAIL = "cskh-api@poc.kiemthu.local"
RUN_TAG = f"WPPE06-{int(time.time()) % 100000}"


def _chay(coro: Any) -> Any:
    return asyncio.run(coro)


def _kiem_co_lap_kiemthu() -> Any:
    bo_qua_neu_khong_co_erpnext_kiemthu()
    try:
        return assert_poc_isolation(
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
        pytest.fail(f"Không tìm thấy tệp token kiểm thử ngoài repo: {CSKH_TOKEN_FILE}")
    du_lieu = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    cap = du_lieu[API_EMAIL]
    return str(cap["api_key"]), str(cap["api_secret"])


def _tao_png_1x1_hop_le() -> bytes:
    """Sinh ảnh PNG 1x1 hợp lệ chuẩn chữ ký nhị phân để kiểm thử upload_file."""

    def _chunk(loai: bytes, du_lieu: bytes) -> bytes:
        crc = zlib.crc32(loai + du_lieu) & 0xFFFFFFFF
        return struct.pack(">I", len(du_lieu)) + loai + du_lieu + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x33\x66\x99")
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _dung_adapter_kiemthu(**ghi_de: Any) -> NguonErpNext:
    _kiem_co_lap_kiemthu()
    api_key, api_secret = _doc_token_api()
    # Lấy tên kho chuẩn từ tệp cấu hình môi trường kiểm thử / truyền qua tham số (0 hardcode bí mật)
    ma_kho = ghi_de.pop("ma_kho", "WH_MAIN - POC")
    pricelist = ghi_de.pop("pricelist", PL_RETAIL)
    return NguonErpNext(
        goc=EXPECTED_URL,
        api_key=api_key,
        api_secret=api_secret,
        ma_kho=ma_kho,
        pricelist=pricelist,
        **ghi_de,
    )


# ==============================================================================
#  1. [SANDBOX_INTEGRATION] Xác thực quyền tối thiểu, vòng đời HTTP & chặn Admin
# ==============================================================================


def test_01_ket_noi_va_xac_thuc_api_role_quyen_toi_thieu() -> None:
    """[SANDBOX_INTEGRATION] AC #1, #13: Xác thực `CSKH Commerce API`, đóng client sạch, chặn Administrator & sai khóa."""

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            assert await adapter.suc_khoe() is True
            hc = await adapter.kiem_tra_suc_khoe_thuong_mai()
            assert hc["ok"] is True
            assert hc["api_role"] == "CSKH Commerce API"
            assert hc["caller"] == API_EMAIL
            assert hc["schema_ready"] is True
            assert await adapter.lay_company_mac_dinh() == COMPANY
            kho_hong = await adapter.lay_kho_hang_hong()
            assert "WH_DAMAGED" in kho_hong
        # Ra khỏi async with thì client nội bộ phải được đóng sạch
        assert adapter._client.is_closed is True

        # Khóa API sai -> phân loại đúng KHONG_CO_QUYEN
        async with NguonErpNext(
            goc=EXPECTED_URL,
            api_key="khoa_khong_ton_tai",
            api_secret="bi_mat_sai",
            ma_kho="WH_MAIN - POC",
            pricelist=PL_RETAIL,
        ) as sai_khoa:
            assert await sai_khoa.suc_khoe() is False
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_sai:
                await sai_khoa.kiem_tra_suc_khoe_thuong_mai()
            assert exc_sai.value.phan_loai == PhanLoaiLoiERP.KHONG_CO_QUYEN

        # Tài khoản Administrator -> bị từ chối làm tài khoản tích hợp mặc định (OPS-01)
        if ADMIN_TOKEN_FILE.is_file():
            adm_raw = json.loads(ADMIN_TOKEN_FILE.read_text(encoding="utf-8")).get("Administrator")
            if adm_raw:
                async with NguonErpNext(
                    goc=EXPECTED_URL,
                    api_key=str(adm_raw["api_key"]),
                    api_secret=str(adm_raw["api_secret"]),
                    ma_kho="WH_MAIN - POC",
                    pricelist=PL_RETAIL,
                ) as adm_adapter:
                    assert await adm_adapter.suc_khoe() is False
                    with pytest.raises(LoiTuChoiNghiepVuERP) as exc_adm:
                        await adm_adapter.kiem_tra_suc_khoe_thuong_mai()
                    assert exc_adm.value.phan_loai == PhanLoaiLoiERP.KHONG_CO_QUYEN
                    assert exc_adm.value.ma_loi == "ADMINISTRATOR_INTEGRATION_FORBIDDEN"

    _chay(_kich_ban())


# ==============================================================================
#  2. [SANDBOX_INTEGRATION] Sản phẩm, SP-10, phân trang & không rơi rớt SKU (DS-02)
# ==============================================================================


def test_02_danh_sach_san_pham_phan_trang_sp10_va_trang_thai_thuong_mai() -> None:
    """[SANDBOX_INTEGRATION] AC #2, #3, #4, #14: Không rơi rớt SKU thiếu giá/Bin, cập nhật SP-10 và tắt/mở bán."""

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            tien_to = f"{RUN_TAG}-SP"
            ma_khong_gia_khong_bin = f"{tien_to}-01-NPNB"
            ma_co_gia_khong_bin = f"{tien_to}-02-PNB"
            ma_het_hang = f"{tien_to}-03-OOS"
            ma_con_hang = f"{tien_to}-04-OK"

            # Chặn truyền opening_stock khác 0 qua REST
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_open:
                await adapter.tao_san_pham_v2(
                    {
                        "item_code": f"{tien_to}-BAD",
                        "item_name": "SKU bơm tồn trái phép",
                        "item_group": "All Item Groups",
                        "stock_uom": "Nos",
                        "opening_stock": 5,
                    }
                )
            assert exc_open.value.ma_loi == "OPENING_STOCK_VIA_REST_BLOCKED"

            # Tạo 4 SKU đại diện đủ các trạng thái thương mại
            for ma, ten in [
                (ma_khong_gia_khong_bin, f"Sữa rửa mặt {tien_to} chưa giá chưa Bin"),
                (ma_co_gia_khong_bin, f"Toner {tien_to} có giá chưa Bin"),
                (ma_het_hang, f"Kem dưỡng {tien_to} đã hết hàng"),
                (ma_con_hang, f"Serum B5 {tien_to} sẵn sàng bán"),
            ]:
                await adapter.tao_san_pham_v2(
                    {
                        "item_code": ma,
                        "item_name": ten,
                        "item_group": "All Item Groups",
                        "stock_uom": "Nos",
                        "description": f"Mô tả gốc {ma}",
                        "custom_skin_type": "Da dầu, da hỗn hợp",
                        "custom_ingredients": "Panthenol 5%, Hyaluronic Acid",
                        "custom_benefits": "Cấp ẩm và làm dịu bề mặt da",
                        "custom_usage_guide": "Thoa 2-3 giọt sáng và tối sau bước làm sạch",
                        "custom_contraindications": "Ngưng dùng nếu mẩn đỏ kéo dài",
                        "custom_advisory_faq": "Dùng được dưới kem chống nắng ban ngày",
                    }
                )

            # Gán giá cho 3 SKU (cố tình để ma_khong_gia_khong_bin chưa có Item Price)
            await adapter.luu_gia_ban_nguyen_tu(ma_co_gia_khong_bin, 185_000)
            await adapter.luu_gia_ban_nguyen_tu(ma_het_hang, 210_000)
            await adapter.luu_gia_ban_nguyen_tu(ma_con_hang, 320_000)

            # Tạo Bin = 0 cho ma_het_hang (nhập 2 rồi xuất 2) và Bin = 8 cho ma_con_hang
            await adapter.post_stock_entry_atomic(
                {
                    "idempotency_key": f"IDEM-{tien_to}-IN",
                    "stock_entry_type": "Material Receipt",
                    "items": [
                        {"item_code": ma_het_hang, "t_warehouse": "WH_MAIN - POC", "qty": 2, "basic_rate": 80_000},
                        {"item_code": ma_con_hang, "t_warehouse": "WH_MAIN - POC", "qty": 8, "basic_rate": 110_000},
                    ],
                }
            )
            await adapter.post_stock_entry_atomic(
                {
                    "idempotency_key": f"IDEM-{tien_to}-OUT-OOS",
                    "stock_entry_type": "Material Issue",
                    "items": [
                        {"item_code": ma_het_hang, "s_warehouse": "WH_MAIN - POC", "qty": 2},
                    ],
                }
            )

            # Kiểm chứng phân trang (limit=2, offset=0 & offset=2) và tìm kiếm theo từ khóa
            trang_1 = await adapter.danh_sach_san_pham_phan_trang(tu_khoa=tien_to, limit=2, offset=0)
            trang_2 = await adapter.danh_sach_san_pham_phan_trang(tu_khoa=tien_to, limit=2, offset=2)
            assert trang_1["total"] == 4
            assert len(trang_1["items"]) == 2
            assert len(trang_2["items"]) == 2

            gop = {sp["item_code"]: sp for sp in [*trang_1["items"], *trang_2["items"]]}
            assert set(gop) == {
                ma_khong_gia_khong_bin,
                ma_co_gia_khong_bin,
                ma_het_hang,
                ma_con_hang,
            }

            # 1) SKU chưa có giá + chưa có Bin: KHÔNG bị loại khỏi danh sách, KHÔNG trả giá 0đ giả
            sp_npnb = gop[ma_khong_gia_khong_bin]
            assert sp_npnb["co_gia"] is False
            assert sp_npnb["gia_ban_vnd"] is None
            assert sp_npnb["co_bin"] is False
            assert sp_npnb["actual_qty_bin"] is None
            assert sp_npnb["trang_thai_thuong_mai"] == "chua_co_gia"
            assert "chua_co_gia" in sp_npnb["canh_bao_thuong_mai"]
            assert "chua_co_bin" in sp_npnb["canh_bao_thuong_mai"]
            assert sp_npnb["san_sang_ban"] is False

            # 2) SKU có giá nhưng chưa có Bin: tách biệt rõ `chua_co_bin` khỏi `het_hang`
            sp_pnb = gop[ma_co_gia_khong_bin]
            assert sp_pnb["co_gia"] is True
            assert sp_pnb["gia_ban_vnd"] == 185_000
            assert sp_pnb["co_bin"] is False
            assert sp_pnb["trang_thai_thuong_mai"] == "chua_co_bin"
            assert sp_pnb["san_sang_ban"] is False

            # 3) SKU có Bin nhưng tồn = 0: phân loại đúng `het_hang`
            sp_oos = gop[ma_het_hang]
            assert sp_oos["co_gia"] is True
            assert sp_oos["co_bin"] is True
            assert sp_oos["actual_qty_bin"] == 0.0
            assert sp_oos["available_for_sale"] == 0.0
            assert sp_oos["trang_thai_thuong_mai"] == "het_hang"
            assert sp_oos["san_sang_ban"] is False

            # 4) SKU đủ giá + tồn dương: `con_hang`
            sp_ok = gop[ma_con_hang]
            assert sp_ok["trang_thai_thuong_mai"] == "con_hang"
            assert sp_ok["gia_ban_vnd"] == 320_000
            assert sp_ok["available_for_sale"] == 8.0
            assert sp_ok["san_sang_ban"] is True

            # Lọc trực tiếp theo trạng thái `chua_co_bin`
            loc_chua_bin = await adapter.danh_sach_san_pham_phan_trang(
                tu_khoa=tien_to,
                trang_thai_thuong_mai="chua_co_bin",
                limit=10,
                offset=0,
            )
            assert {x["item_code"] for x in loc_chua_bin["items"]} == {
                ma_khong_gia_khong_bin,
                ma_co_gia_khong_bin,
            }

            # Cập nhật 6 trường tư vấn SP-10 và đọc lại chi tiết
            await adapter.cap_nhat_san_pham_v2(
                ma_con_hang,
                {
                    "item_name": f"Serum B5 Phục Hồi {tien_to}",
                    "custom_skin_type": "Mọi loại da kể cả da nhạy cảm",
                    "custom_usage_guide": "Dùng 3 giọt lên nền da ẩm sáng/tối",
                    "custom_advisory_faq": "Không chứa cồn khô và hương liệu nhân tạo",
                },
            )
            ct = await adapter.chi_tiet_san_pham_v2(ma_con_hang)
            assert ct["item_name"] == f"Serum B5 Phục Hồi {tien_to}"
            assert ct["custom_skin_type"] == "Mọi loại da kể cả da nhạy cảm"
            assert ct["custom_usage_guide"] == "Dùng 3 giọt lên nền da ẩm sáng/tối"
            assert ct["custom_advisory_faq"] == "Không chứa cồn khô và hương liệu nhân tạo"
            assert ct["custom_ingredients"] == "Panthenol 5%, Hyaluronic Acid"

            # Ngừng bán -> trạng thái `ngung_ban`; mở bán lại -> `con_hang`
            kq_tat = await adapter.dat_trang_thai_ban_san_pham(ma_con_hang, ngung_ban=True)
            assert kq_tat["disabled"] == 1
            ct_tat = await adapter.chi_tiet_san_pham_v2(ma_con_hang)
            assert ct_tat["trang_thai_thuong_mai"] == "ngung_ban"
            assert ct_tat["san_sang_ban"] is False

            kq_mo = await adapter.dat_trang_thai_ban_san_pham(ma_con_hang, ngung_ban=False)
            assert kq_mo["disabled"] == 0
            ct_mo = await adapter.chi_tiet_san_pham_v2(ma_con_hang)
            assert ct_mo["trang_thai_thuong_mai"] == "con_hang"
            assert ct_mo["san_sang_ban"] is True

    _chay(_kich_ban())


# ==============================================================================
#  3. [SANDBOX_INTEGRATION] Cây danh mục Item Group, Brand chỉ đọc & tải ảnh File
# ==============================================================================


def test_03_quan_ly_danh_muc_thuong_hieu_va_tai_anh_an_toan() -> None:
    """[SANDBOX_INTEGRATION] AC #5: Cây Item Group, đọc Brand lọc và kiểm soát an toàn upload ảnh sản phẩm."""

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            ten_nhom_cha = f"Nhóm Cha {RUN_TAG}"
            ten_nhom_con = f"Nhóm Con {RUN_TAG}"
            await adapter.tao_nhom_san_pham(
                item_group_name=ten_nhom_cha,
                parent_item_group="All Item Groups",
                is_group=True,
            )
            await adapter.tao_nhom_san_pham(
                item_group_name=ten_nhom_con,
                parent_item_group=ten_nhom_cha,
                is_group=False,
            )
            ds_con = await adapter.danh_sach_nhom_san_pham(parent_item_group=ten_nhom_cha)
            assert any(r["name"] == ten_nhom_con for r in ds_con)

            cay = await adapter.cay_nhom_san_pham()
            assert len(cay) >= 1

            await adapter.cap_nhat_nhom_san_pham(ten_nhom_con, {"is_group": False})

            # Brand: chỉ đọc phục vụ tìm kiếm/lọc, không mở CRUD quản trị thương hiệu
            ds_brand = await adapter.danh_sach_thuong_hieu(limit=10)
            assert isinstance(ds_brand, list)
            assert not hasattr(adapter, "tao_thuong_hieu")

            # Tạo SKU để kiểm thử tải ảnh File native ERPNext
            ma_sp_anh = f"{RUN_TAG}-IMG-01"
            await adapter.tao_san_pham_v2(
                {
                    "item_code": ma_sp_anh,
                    "item_name": f"Kem chống nắng {ma_sp_anh}",
                    "item_group": ten_nhom_con,
                    "stock_uom": "Nos",
                }
            )

            # Chặn path traversal, đuôi nguy hiểm (.svg/.exe), chữ ký giả mạo và vượt dung lượng TRƯỚC khi gửi mạng
            png_hop_le = _tao_png_1x1_hop_le()
            for ten_xau, noi_dung_xau, ma_loi_ky_vong in [
                ("../etc/passwd.png", png_hop_le, "INVALID_IMAGE_FILENAME"),
                ("xss_payload.svg", b"<svg onload=alert(1)></svg>", "UNSUPPORTED_IMAGE_EXTENSION"),
                ("malware.exe", b"MZ\x90\x00", "UNSUPPORTED_IMAGE_EXTENSION"),
                ("gia_mao.png", b"khong_phai_png_that", "INVALID_IMAGE_MAGIC_BYTES"),
            ]:
                with pytest.raises(LoiTuChoiNghiepVuERP) as exc_anh:
                    await adapter.tai_anh_san_pham(
                        ma_sp_anh,
                        ten_tep=ten_xau,
                        noi_dung=noi_dung_xau,
                    )
                assert exc_anh.value.ma_loi == ma_loi_ky_vong

            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_co:
                await adapter.tai_anh_san_pham(
                    ma_sp_anh,
                    ten_tep="qua_lon.png",
                    noi_dung=png_hop_le,
                    dung_luong_toi_da_bytes=10,
                )
            assert exc_co.value.ma_loi == "IMAGE_FILE_TOO_LARGE"

            # Tải ảnh PNG hợp lệ -> gắn vào Item.image thành công
            kq_anh = await adapter.tai_anh_san_pham(
                ma_sp_anh,
                ten_tep=f"anh_{RUN_TAG.lower()}.png",
                noi_dung=png_hop_le,
                la_rieng_tu=False,
                gan_anh_dai_dien=True,
            )
            assert kq_anh["ok"] is True
            assert kq_anh["file_url"].startswith("/files/")
            ct = await adapter.chi_tiet_san_pham_v2(ma_sp_anh)
            assert ct["image"] == kq_anh["file_url"]

    _chay(_kich_ban())


# ==============================================================================
#  4. [SANDBOX_INTEGRATION] Giá bán nguyên VND, ngày hiệu lực VN & bỏ cache 900s
# ==============================================================================


def test_04_gia_ban_nguyen_vnd_va_bo_cache_gia_tren_duong_song() -> None:
    """[SANDBOX_INTEGRATION] AC #6, #14: Giá nguyên VND, lọc hiệu lực ngày VN và `Cong.gia_song` không kẹt cache."""
    from agent.erp.thuong_mai_v2 import chon_ban_ghi_gia_hieu_luc

    # Kiểm chứng chọn đúng giá hiệu lực theo ngày Asia/Ho_Chi_Minh (loại bỏ lỗi rows[0] cũ)
    gia_chon = chon_ban_ghi_gia_hieu_luc(
        [
            {"price_list_rate": 999_000, "currency": "VND", "selling": 1, "valid_upto": "2024-12-31"},
            {"price_list_rate": 888_000, "currency": "VND", "selling": 1, "valid_from": "2099-01-01"},
            {"price_list_rate": 777_000, "currency": "VND", "selling": 1, "batch_no": "LO-RIENG"},
            {"price_list_rate": 265_000, "currency": "VND", "selling": 1, "valid_from": "2026-01-01", "price_list": PL_RETAIL},
        ],
        ngay_vn="2026-12-06",
    )
    assert gia_chon is not None and gia_chon.gia_ban == 265_000

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            ma_sp = f"{RUN_TAG}-PRC-01"
            await adapter.tao_san_pham_v2(
                {
                    "item_code": ma_sp,
                    "item_name": f"Nước tẩy trang {ma_sp}",
                    "item_group": "All Item Groups",
                    "stock_uom": "Nos",
                }
            )
            assert await adapter.doc_gia_hieu_luc(ma_sp) is None

            # Chặn số âm và số thập phân lẻ đối với VND
            for gia_sai in (-10_000, 199_000.5, "150000.25", True):
                with pytest.raises(LoiTuChoiNghiepVuERP) as exc_gia:
                    await adapter.luu_gia_ban_nguyen_tu(ma_sp, gia_sai)  # type: ignore[arg-type]
                assert exc_gia.value.ma_loi == "INVALID_VND_PRICE"

            # Tạo giá lần đầu -> cập nhật giá lần hai -> Cong.gia_song thấy ngay lập tức dù ttl_gia=900s
            cong = Cong(adapter, ttl_gia=900.0, ttl_ton=60.0)
            kq_tao = await adapter.luu_gia_ban_nguyen_tu(ma_sp, 225_000)
            assert kq_tao["action"] == "created"
            # Nạp vào cache 900s của Cong.gia()
            assert (await cong.gia(ma_sp)).gia_ban == 225_000  # type: ignore[union-attr]

            # Đổi giá trên ERPNext
            kq_sua = await adapter.luu_gia_ban_nguyen_tu(ma_sp, 249_000)
            assert kq_sua["action"] == "updated"
            # Đường báo giá/chốt đơn dùng `gia_song()` PHẢI đọc ngay 249_000 (không dính cache 900s)
            gia_moi = await cong.gia_song(ma_sp)
            assert gia_moi is not None and gia_moi.gia_ban == 249_000

    _chay(_kich_ban())


# ==============================================================================
#  5. [SANDBOX_INTEGRATION] 3 chỉ số tồn kho, kho hỏng, SLE & HTTP 409 COMMIT Stock Hold
# ==============================================================================


def test_05_ba_chi_so_ton_kho_kho_hong_sle_va_409_da_commit_stock_hold() -> None:
    """[SANDBOX_INTEGRATION] AC #7, #10, #12: 3 chỉ số tồn, WH_DAMAGED, SLE và phân biệt 409 ĐÃ COMMIT Stock Hold."""

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            ma_sp = f"{RUN_TAG}-INV-01"
            kho_hong = await adapter.lay_kho_hang_hong()
            await adapter.tao_san_pham_v2(
                {
                    "item_code": ma_sp,
                    "item_name": f"Mặt nạ đất sét {ma_sp}",
                    "item_group": "All Item Groups",
                    "stock_uom": "Nos",
                }
            )
            await adapter.luu_gia_ban_nguyen_tu(ma_sp, 300_000)

            # Chặn nhập mới trực tiếp vào WH_DAMAGED (INV-11); chỉ cho phép chuyển kho nội bộ hoặc nhập hoàn
            with pytest.raises(LoiTuChoiNghiepVuERP):
                await adapter.post_stock_entry_atomic(
                    {
                        "idempotency_key": f"IDEM-{ma_sp}-BAD-DMG",
                        "stock_entry_type": "Material Receipt",
                        "items": [
                            {"item_code": ma_sp, "t_warehouse": kho_hong, "qty": 1, "basic_rate": 90_000},
                        ],
                    }
                )

            # Nhập 9 vào WH_MAIN rồi chuyển nội bộ 3 sang WH_DAMAGED -> còn 6 tại WH_MAIN, 3 tại WH_DAMAGED
            await adapter.post_stock_entry_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_sp}-RCPT",
                    "stock_entry_type": "Material Receipt",
                    "items": [
                        {"item_code": ma_sp, "t_warehouse": "WH_MAIN - POC", "qty": 9, "basic_rate": 90_000},
                    ],
                }
            )
            await adapter.post_stock_entry_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_sp}-XFER-DMG",
                    "stock_entry_type": "Material Transfer",
                    "items": [
                        {
                            "item_code": ma_sp,
                            "s_warehouse": "WH_MAIN - POC",
                            "t_warehouse": kho_hong,
                            "qty": 3,
                        },
                    ],
                }
            )

            # Kho hàng hỏng tuyệt đối không tính vào tồn bán được (INV-11)
            ton_hong = await adapter.get_sellable_stock(ma_sp, warehouse=kho_hong)
            assert ton_hong["actual_qty"] == 3.0
            assert ton_hong["available_for_sale"] == 0.0
            assert ton_hong["sellable"] is False
            assert ton_hong["stock_state"] == "DAMAGED_WAREHOUSE_NOT_SELLABLE"

            # Chốt 1 đơn giữ 2 sản phẩm tại WH_MAIN (tận dụng bao_dam_khach hiện có để đồng bộ Customer)
            khach_erp = await adapter.bao_dam_khach(
                "Khách Giữ Hàng WP06", f"0901{int(time.time()) % 1000000:06d}", "12 Nguyễn Huệ, Q1, TP.HCM"
            )
            contact_giu = f"CTC-{RUN_TAG}-01"
            bg = await adapter.quote_order(
                {
                    "cskh_contact_id": contact_giu,
                    "customer": khach_erp,
                    "items": [{"item_code": ma_sp, "qty": 2}],
                }
            )
            ma_don_giu = f"ORD-{ma_sp}-HOLD"
            await adapter.confirm_sales_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_giu}-CFM",
                    "cskh_order_id": ma_don_giu,
                    "cskh_contact_id": contact_giu,
                    "customer": khach_erp,
                    "receiver_info": {
                        "receiver_name": "Khách Giữ Hàng",
                        "receiver_phone": "0901112233",
                        "shipping_address": "12 Nguyễn Huệ, Q1, TP.HCM",
                    },
                    "items": [{"item_code": ma_sp, "qty": 2}],
                    "expected_quote_hash": bg["quote_hash"],
                }
            )

            ton_chinh = await adapter.get_sellable_stock(ma_sp)
            assert ton_chinh["actual_qty"] == 6.0
            assert ton_chinh["reserved_stock"] == 2.0
            assert ton_chinh["available_for_sale"] == 4.0
            assert ton_chinh["stock_state"] == "IN_STOCK"

            # Nhánh C kiểm kê: counted_qty=1 < reserved_stock=2 -> HTTP 409 NHƯNG tx_committed=True!
            idem_hold = f"IDEM-{ma_sp}-RECON-HOLD"
            with pytest.raises(LoiStockHoldDaCommitERP) as exc_hold:
                await adapter.reconcile_stock_controlled(
                    {
                        "idempotency_key": idem_hold,
                        "item_code": ma_sp,
                        "warehouse": "WH_MAIN - POC",
                        "counted_qty": 1,
                        "cskh_actor": "kho_kiemthu",
                    }
                )
            err_hold = exc_hold.value
            # Bất biến AC #12: KHÔNG phải TuChoiERP rollback; tx_committed=True, hold_active=True
            assert not isinstance(err_hold, TuChoiERP)
            assert err_hold.http_status == 409
            assert err_hold.phan_loai == PhanLoaiLoiERP.STOCK_HOLD_DA_COMMIT
            assert err_hold.tx_committed is True
            assert err_hold.tx_rolled_back is False
            assert err_hold.hold_active is True
            assert err_hold.shortage == 1.0
            assert err_hold.event_name != ""

            # Tái kiểm trên ERPNext: Stock Hold thực sự ĐÃ ĐƯỢC COMMIT bền vững!
            ton_sau_hold = await adapter.get_sellable_stock(ma_sp)
            assert ton_sau_hold["hold_active"] is True
            assert ton_sau_hold["available_for_sale"] == 0.0
            assert ton_sau_hold["stock_state"] == "ON_STOCK_HOLD"

            # Replay cùng idempotency_key kiểm kê -> nhận lại đúng kết quả đã commit (idempotent_replay=True)
            with pytest.raises(LoiStockHoldDaCommitERP) as exc_replay:
                await adapter.reconcile_stock_controlled(
                    {
                        "idempotency_key": idem_hold,
                        "item_code": ma_sp,
                        "warehouse": "WH_MAIN - POC",
                        "counted_qty": 1,
                        "cskh_actor": "kho_kiemthu",
                    }
                )
            assert exc_replay.value.du_lieu.get("idempotent_replay") is True
            assert exc_replay.value.event_name == err_hold.event_name

            # Gỡ khóa khi chưa xác nhận lại số đếm thực tế (counted=1 < active_sre=2) -> 409 ROLLBACK
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_chua_du:
                await adapter.release_stock_hold_controlled(
                    {
                        "idempotency_key": f"IDEM-{ma_sp}-REL-EARLY",
                        "item_code": ma_sp,
                        "warehouse": "WH_MAIN - POC",
                        "release_note": "Thử gỡ sớm khi chưa đếm lại",
                        "cskh_actor": "quan_ly_kho",
                    }
                )
            assert exc_chua_du.value.http_status == 409
            assert exc_chua_du.value.tx_committed is False
            assert exc_chua_du.value.tx_rolled_back is True

            # Gỡ khóa bán có kiểm soát sau khi xác nhận lại số đếm thực tế verified_counted_qty=6 == actual_qty >= active_sre
            kq_go = await adapter.release_stock_hold_controlled(
                {
                    "idempotency_key": f"IDEM-{ma_sp}-REL",
                    "item_code": ma_sp,
                    "warehouse": "WH_MAIN - POC",
                    "verified_counted_qty": 6,
                    "release_note": "Đã tìm thấy đủ 6 sản phẩm trên kệ phụ và xác minh khớp tồn sổ sách",
                    "cskh_actor": "quan_ly_kho",
                }
            )
            assert kq_go["ok"] is True
            assert kq_go["hold_status"] == "RELEASED"

            # Đọc Warehouse, Bin, SLE và SRE
            ds_kho = await adapter.danh_sach_kho(company=COMPANY)
            assert any(k["name"] == "WH_MAIN - POC" for k in ds_kho)
            bin_doc = await adapter.doc_bin_chi_tiet(ma_sp)
            assert bin_doc is not None and float(bin_doc["actual_qty"]) == 6.0
            sle = await adapter.lich_su_bien_dong_kho_sle(item_code=ma_sp, warehouse="WH_MAIN - POC", limit=10)
            assert len(sle["entries"]) >= 1
            sre = await adapter.danh_sach_giu_hang_sre(item_code=ma_sp, warehouse="WH_MAIN - POC")
            assert len(sre) == 1 and float(sre[0]["reserved_qty"]) == 2.0

            # Dọn sạch SRE của đơn thử nghiệm bằng hủy đơn chuẩn
            await adapter.cancel_sales_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_giu}-CXL",
                    "cskh_order_id": ma_don_giu,
                    "expected_revision": 1,
                    "cancel_reason": "Hoàn tất kịch bản kiểm thử Stock Hold WP-PE-06",
                }
            )

    _chay(_kich_ban())


# ==============================================================================
#  6. [SANDBOX_INTEGRATION] Trọn vòng đời Khuyến mãi, Đơn hàng, Bàn giao, Nhập hoàn & 409 Rollback
# ==============================================================================


def test_06_rpc_khuyen_mai_don_hang_ban_giao_nhap_hoan_va_idempotency() -> None:
    """[SANDBOX_INTEGRATION] AC #8, #9, #10, #11, #12: 7 Promo RPC, 4 Order RPC, Bàn giao/Nhập hoàn & 409 Rollback."""

    async def _kich_ban() -> None:
        async with _dung_adapter_kiemthu() as adapter:
            ma_sp = f"{RUN_TAG}-ORD-01"
            kho_hong = await adapter.lay_kho_hang_hong()
            await adapter.tao_san_pham_v2(
                {
                    "item_code": ma_sp,
                    "item_name": f"Tinh chất rau má {ma_sp}",
                    "item_group": "All Item Groups",
                    "stock_uom": "Nos",
                }
            )
            await adapter.luu_gia_ban_nguyen_tu(ma_sp, 200_000)
            await adapter.post_stock_entry_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_sp}-IN",
                    "stock_entry_type": "Material Receipt",
                    "items": [
                        {"item_code": ma_sp, "t_warehouse": "WH_MAIN - POC", "qty": 12, "basic_rate": 70_000}
                    ],
                }
            )

            # --- A. 7 Promotion RPCs ---
            pol_code = f"POL_{RUN_TAG.replace('-', '_')}"
            vc_code = f"VC{RUN_TAG.replace('-', '')}"
            kq_pol = await adapter.create_promotion_policy(
                {
                    "idempotency_key": f"IDEM-{pol_code}-CRT",
                    "policy_code": pol_code,
                    "title": f"Ưu đãi WP-PE-06 {RUN_TAG}",
                    "policy_type": "voucher",
                    "voucher_code": vc_code,
                    "status": "active",
                    "enabled": 1,
                    "discount_scope": "order",
                    "discount_type": "percent",
                    "discount_value": 10,
                    "max_discount_vnd": 50_000,
                    "min_order_amount_vnd": 150_000,
                    "max_total_uses": 5,
                    "max_per_customer": 2,
                }
            )
            assert kq_pol["ok"] is True

            kq_upd_pol = await adapter.update_promotion_policy(
                {
                    "idempotency_key": f"IDEM-{pol_code}-UPD",
                    "policy_code": pol_code,
                    "max_discount_vnd": 60_000,
                }
            )
            assert kq_upd_pol["ok"] is True

            chi_tiet_pol = await adapter.get_promotion_policy(pol_code)
            assert chi_tiet_pol["policy"]["max_discount_vnd"] == 60_000

            ds_pol = await adapter.list_promotion_policies({"policy_type": "voucher"})
            assert any(p["policy_code"] == pol_code for p in ds_pol["policies"])

            await adapter.set_promotion_policy_status(
                {"idempotency_key": f"IDEM-{pol_code}-PAUSE", "policy_code": pol_code, "status": "paused"}
            )
            await adapter.set_promotion_policy_status(
                {"idempotency_key": f"IDEM-{pol_code}-ACT", "policy_code": pol_code, "status": "active"}
            )

            # --- B. Chặn giá/chiết khấu/cờ xác nhận giả từ client/AI (BR-GC-06) ---
            for payload_ban in (
                {"items": [{"item_code": ma_sp, "qty": 1, "rate": 10_000}]},
                {"items": [{"item_code": ma_sp, "qty": 1}], "discount_amount": 50_000},
                {"items": [{"item_code": ma_sp, "qty": 1}], "customer_confirmed": True},
            ):
                with pytest.raises(LoiTuChoiNghiepVuERP) as exc_ban:
                    await adapter.quote_order(payload_ban)
                assert exc_ban.value.ma_loi == "UNTRUSTED_CLIENT_PRICING_OR_CONFIRMATION_FIELD"

            # --- C. Báo giá -> Xác nhận đơn -> Replay & 409 Rollback ---
            khach_erp_1 = await adapter.bao_dam_khach(
                "Nguyễn Thị Lan WP06", f"0912{int(time.time()) % 1000000:06d}", "45 Lê Lợi, Q1, TP.HCM"
            )
            contact_goc = f"CTC-{RUN_TAG}-MAIN"
            bg_2 = await adapter.quote_order(
                {
                    "cskh_contact_id": contact_goc,
                    "customer": khach_erp_1,
                    "voucher_code": vc_code,
                    "items": [{"item_code": ma_sp, "qty": 2}],
                }
            )
            assert bg_2["ok"] is True
            assert bg_2["quote"]["subtotal_vnd"] == 400_000
            assert bg_2["quote"]["promo_discount_vnd"] == 40_000
            assert bg_2["quote"]["goods_net_total_vnd"] == 360_000

            ma_don_1 = f"ORD-{RUN_TAG}-01"
            idem_cfm_1 = f"IDEM-{ma_don_1}-CFM"
            payload_cfm_1 = {
                "idempotency_key": idem_cfm_1,
                "cskh_order_id": ma_don_1,
                "cskh_contact_id": contact_goc,
                "customer": khach_erp_1,
                "voucher_code": vc_code,
                "receiver_info": {
                    "receiver_name": "Nguyễn Thị Lan",
                    "receiver_phone": "0912345678",
                    "shipping_address": "45 Lê Lợi, Quận 1, TP.HCM",
                },
                "items": [{"item_code": ma_sp, "qty": 2}],
                "expected_quote_hash": bg_2["quote_hash"],
            }
            # Kiểm chứng hàm băm canonical phía Adapter tạo hash 64 hex tất định
            assert len(tinh_request_hash_chuan(payload_cfm_1)) == 64

            kq_cfm = await adapter.confirm_sales_order_atomic(payload_cfm_1)
            assert kq_cfm["ok"] is True
            assert kq_cfm["idempotent_replay"] is False
            so_name_1 = kq_cfm["sales_order"]

            # Replay cùng idempotency_key + cùng payload -> idempotent_replay=True, không nhân đôi đơn
            kq_replay = await adapter.confirm_sales_order_atomic(payload_cfm_1)
            assert kq_replay["ok"] is True
            assert kq_replay["idempotent_replay"] is True
            assert kq_replay["sales_order"] == so_name_1

            # Cùng idempotency_key nhưng KHÁC payload -> HTTP 409 ROLLBACK (LoiTuChoiNghiepVuERP, tx_committed=False)
            payload_lech = {**payload_cfm_1, "items": [{"item_code": ma_sp, "qty": 3}]}
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_mismatch:
                await adapter.confirm_sales_order_atomic(payload_lech)
            assert exc_mismatch.value.http_status == 409
            assert exc_mismatch.value.phan_loai == PhanLoaiLoiERP.IDEMPOTENCY_XUNG_DOT
            assert exc_mismatch.value.tx_committed is False
            assert exc_mismatch.value.tx_rolled_back is True

            # Stale expected_quote_hash -> HTTP 409 GIA_HOAC_KM_THAY_DOI (tx_committed=False)
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_quote_cu:
                await adapter.confirm_sales_order_atomic(
                    {
                        **payload_cfm_1,
                        "idempotency_key": f"IDEM-{ma_don_1}-QUOTE-CU",
                        "cskh_order_id": f"ORD-{RUN_TAG}-QUOTE-CU",
                        "expected_quote_hash": "0" * 64,
                    }
                )
            assert exc_quote_cu.value.http_status == 409
            assert exc_quote_cu.value.phan_loai == PhanLoaiLoiERP.GIA_HOAC_KM_THAY_DOI
            assert exc_quote_cu.value.tx_committed is False

            # --- D. Sửa đơn nguyên tử (tăng SL lên 3) & kiểm tra stale revision ---
            bg_3 = await adapter.quote_order(
                {
                    "cskh_contact_id": contact_goc,
                    "customer": khach_erp_1,
                    "voucher_code": vc_code,
                    "exclude_cskh_order_id": ma_don_1,
                    "items": [{"item_code": ma_sp, "qty": 3}],
                }
            )
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_rev_cu:
                await adapter.amend_sales_order_atomic(
                    {
                        "idempotency_key": f"IDEM-{ma_don_1}-AMD-BADREV",
                        "cskh_order_id": ma_don_1,
                        "expected_revision": 99,
                        "cskh_contact_id": contact_goc,
                        "voucher_code": vc_code,
                        "items": [{"item_code": ma_sp, "qty": 3}],
                        "expected_quote_hash": bg_3["quote_hash"],
                    }
                )
            assert exc_rev_cu.value.phan_loai == PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT
            assert exc_rev_cu.value.tx_committed is False

            kq_amd = await adapter.amend_sales_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_1}-AMD-OK",
                    "cskh_order_id": ma_don_1,
                    "expected_revision": kq_cfm["revision"],
                    "cskh_contact_id": contact_goc,
                    "voucher_code": vc_code,
                    "items": [{"item_code": ma_sp, "qty": 3}],
                    "expected_quote_hash": bg_3["quote_hash"],
                }
            )
            assert kq_amd["ok"] is True
            assert kq_amd["revision"] == kq_cfm["revision"] + 1

            # Đồng bộ sổ cái voucher khi merge C360 (giữ nguyên original_cskh_contact_id bất biến)
            contact_gop = f"CTC-{RUN_TAG}-MERGED"
            kq_merge_vc = await adapter.sync_coupon_usage_contact_merge(
                {
                    "idempotency_key": f"IDEM-{pol_code}-MRG",
                    "source_contact_id": contact_goc,
                    "target_contact_id": contact_gop,
                    "action": "merge",
                }
            )
            assert kq_merge_vc["ok"] is True
            assert kq_merge_vc["updated_usage_rows"] >= 1

            # --- E. Bàn giao xuất kho & Nhập hàng hoàn (chặn thiếu xác nhận ở Adapter) ---
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_no_handoff:
                await adapter.deliver_order_atomic(
                    {
                        "idempotency_key": f"IDEM-{ma_don_1}-DLV-NO",
                        "cskh_order_id": ma_don_1,
                    }
                )
            assert exc_no_handoff.value.ma_loi == "HANDOFF_VERIFICATION_REQUIRED"

            kq_dlv = await adapter.deliver_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_1}-DLV-OK",
                    "cskh_order_id": ma_don_1,
                    "handoff_verified": True,
                    "handoff_proof": {
                        "carrier": "GHN",
                        "tracking_number": f"GHN-{RUN_TAG}",
                        "verified_by": "nv_van_don_01",
                    },
                }
            )
            assert kq_dlv["ok"] is True
            dn_name = kq_dlv["delivery_note"]

            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_no_insp:
                await adapter.return_goods_atomic(
                    {
                        "idempotency_key": f"IDEM-{ma_don_1}-RTN-NO",
                        "cskh_order_id": ma_don_1,
                        "original_delivery_note": dn_name,
                        "return_lines": [{"item_code": ma_sp, "qty": 1, "quality_status": "good"}],
                    }
                )
            assert exc_no_insp.value.ma_loi == "RETURN_INSPECTION_REQUIRED"

            # Nhập hoàn 1 sản phẩm đạt vào WH_MAIN, 1 sản phẩm móp hộp vào WH_DAMAGED
            kq_rtn = await adapter.return_goods_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_1}-RTN-OK",
                    "cskh_order_id": ma_don_1,
                    "original_delivery_note": dn_name,
                    "return_request_id": f"RMA-{RUN_TAG}-01",
                    "inspection_verified": True,
                    "inspected_by": "nv_kho_kiem_hang",
                    "return_lines": [
                        {"item_code": ma_sp, "qty": 1, "quality_status": "good", "target_warehouse": "WH_MAIN - POC"},
                        {"item_code": ma_sp, "qty": 1, "quality_status": "damaged", "target_warehouse": kho_hong},
                    ],
                }
            )
            assert kq_rtn["ok"] is True
            assert kq_rtn["refund_status"] == "NOT_REFUNDED_YET"
            assert kq_rtn["refund_auto_marked"] is False

            # Đọc chi tiết Sales Order v2: thấy đủ Delivery Note xuất & Return Delivery Note nhập hoàn
            ct_don = await adapter.chi_tiet_don_hang_erp_v2(ma_don_1)
            assert ct_don["sales_order"]["custom_cskh_order_id"] == ma_don_1
            assert any(d["name"] == dn_name for d in ct_don["delivery_notes"])
            assert any(d["name"] == kq_rtn["return_delivery_note"] for d in ct_don["return_delivery_notes"])

            # --- F. Tạo đơn thứ 2 rồi hủy trước bàn giao (giải phóng SRE + hoàn lượt voucher) ---
            ma_don_2 = f"ORD-{RUN_TAG}-02"
            bg_don_2 = await adapter.quote_order(
                {
                    "cskh_contact_id": contact_gop,
                    "customer": khach_erp_1,
                    "voucher_code": vc_code,
                    "items": [{"item_code": ma_sp, "qty": 1}],
                }
            )
            kq_cfm_2 = await adapter.confirm_sales_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_2}-CFM",
                    "cskh_order_id": ma_don_2,
                    "cskh_contact_id": contact_gop,
                    "customer": khach_erp_1,
                    "voucher_code": vc_code,
                    "receiver_info": {
                        "receiver_name": "Trần Minh Anh",
                        "receiver_phone": "0987654321",
                        "shipping_address": "88 Hai Bà Trưng, Q3, TP.HCM",
                    },
                    "items": [{"item_code": ma_sp, "qty": 1}],
                    "expected_quote_hash": bg_don_2["quote_hash"],
                }
            )
            kq_huy_2 = await adapter.cancel_sales_order_atomic(
                {
                    "idempotency_key": f"IDEM-{ma_don_2}-CXL",
                    "cskh_order_id": ma_don_2,
                    "expected_revision": kq_cfm_2["revision"],
                    "cancel_reason": "Khách đổi ý trước khi tạo vận đơn",
                }
            )
            assert kq_huy_2["ok"] is True

            # --- G. lookup_idempotency & đối soát toàn cục ---
            tra_co = await adapter.lookup_idempotency(idem_cfm_1)
            assert tra_co["found"] is True
            assert tra_co["status"] == "COMMITTED"
            assert tra_co["outcome_certain"] is True
            assert tra_co["safe_to_generate_new_key"] is False

            tra_khong = await adapter.lookup_idempotency(f"IDEM-CHUA-TUNG-GUI-{RUN_TAG}")
            assert tra_khong["found"] is False
            assert tra_khong["status"] == "NOT_FOUND"
            # Bất biến Mục 3.6: NOT_FOUND KHÔNG khẳng định đã rollback và KHÔNG cho phép sinh key mới
            assert tra_khong["outcome_certain"] is False
            assert tra_khong["rollback_confirmed"] is False
            assert tra_khong["safe_to_generate_new_key"] is False

            doi_soat_kho = await adapter.reconcile_bin_vs_sle_sre(item_prefix=RUN_TAG)
            assert doi_soat_kho["bin_drifts"] == []
            assert doi_soat_kho["negative_stock_bins"] == []
            assert doi_soat_kho["oversold_bins"] == []

            doi_soat_vc = await adapter.reconcile_coupon_usage(policy_prefix=pol_code)
            assert doi_soat_vc["clean"] is True

    _chay(_kich_ban())


# ==============================================================================
#  7. [CONTROLLED_FAULT_INJECTION] Timeout ghi, mất kết nối & cấm fallback catalog.json
# ==============================================================================


def test_07_fault_injection_timeout_mat_ket_noi_va_khong_fallback_catalog() -> None:
    """[CONTROLLED_FAULT_INJECTION] AC #13, #14: Timeout ghi -> chua_ro_ket_qua (0 retry key mới), 0 fallback catalog.json."""

    async def _kich_ban() -> None:
        # 1) ReadTimeout trên RPC ghi: chỉ gửi ĐÚNG 1 request, ném LoiChuaXacDinhKetQuaERP, cấm retry key mới
        requests_ghi: list[httpx.Request] = []

        def _timeout_khi_ghi(req: httpx.Request) -> httpx.Response:
            requests_ghi.append(req)
            raise httpx.ReadTimeout("Hết thời gian chờ phản hồi sau khi gửi body", request=req)

        client_timeout = httpx.AsyncClient(
            transport=httpx.MockTransport(_timeout_khi_ghi),
            base_url="https://erp-fault.local",
        )
        adapter_timeout = NguonErpNext(
            goc="https://erp-fault.local",
            api_key="k",
            api_secret="s",
            ma_kho="WH_MAIN - POC",
            pricelist=PL_RETAIL,
            client=client_timeout,
        )
        with pytest.raises(LoiChuaXacDinhKetQuaERP) as exc_to:
            await adapter_timeout.confirm_sales_order_atomic(
                {
                    "idempotency_key": "IDEM-TIMEOUT-001",
                    "cskh_order_id": "ORD-TIMEOUT-001",
                    "cskh_contact_id": "CTC-TIMEOUT-001",
                    "customer": "CUST-TIMEOUT-001",
                    "expected_quote_hash": "a" * 64,
                    "items": [{"item_code": "SKU-01", "qty": 1}],
                }
            )
        err_to = exc_to.value
        assert len(requests_ghi) == 1, "Adapter tuyệt đối không được tự động retry thao tác ghi khi timeout"
        assert err_to.phan_loai == PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT
        assert err_to.ket_qua_chua_xac_dinh is True
        assert err_to.tx_committed is False
        assert err_to.tx_rolled_back is False
        assert err_to.duoc_phep_retry_key_moi is False
        assert err_to.idempotency_key == "IDEM-TIMEOUT-001"
        assert err_to.sang_trang_thai_giao_dich() == "chua_ro_ket_qua"
        await client_timeout.aclose()

        # 2) Gateway HTTP 504 trả HTML phi JSON trên thao tác ghi -> vẫn là CHUA_XAC_DINH_TIMEOUT
        client_504 = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(504, text="<html>504 Gateway Time-out</html>")
            ),
            base_url="https://erp-fault.local",
        )
        adapter_504 = NguonErpNext(
            goc="https://erp-fault.local",
            api_key="k",
            api_secret="s",
            ma_kho="WH_MAIN - POC",
            pricelist=PL_RETAIL,
            client=client_504,
        )
        with pytest.raises(LoiChuaXacDinhKetQuaERP) as exc_504:
            await adapter_504.post_stock_entry_atomic(
                {
                    "idempotency_key": "IDEM-504-001",
                    "stock_entry_type": "Material Receipt",
                    "items": [{"item_code": "SKU-01", "t_warehouse": "WH_MAIN - POC", "qty": 1}],
                }
            )
        assert exc_504.value.ket_qua_chua_xac_dinh is True
        assert exc_504.value.duoc_phep_retry_key_moi is False
        await client_504.aclose()

        # 3) Mất kết nối (ConnectError) trên đường đọc sống `Cong.gia_song` / `Cong.ton_kho_song`:
        #    Ném LoiKetNoiHoacHeThongERP rõ ràng — KHÔNG trả 0đ giả, KHÔNG trả tồn 0 giả, KHÔNG fallback catalog.json!
        def _mat_mang(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused", request=req)

        client_dut = httpx.AsyncClient(
            transport=httpx.MockTransport(_mat_mang),
            base_url="https://erp-down.local",
        )
        adapter_dut = NguonErpNext(
            goc="https://erp-down.local",
            api_key="k",
            api_secret="s",
            ma_kho="WH_MAIN - POC",
            pricelist=PL_RETAIL,
            client=client_dut,
        )
        cong_v2 = Cong(adapter_dut)
        with pytest.raises(LoiKetNoiHoacHeThongERP) as exc_gia_dut:
            await cong_v2.gia_song("AS-CL01")
        assert exc_gia_dut.value.phan_loai == PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG

        with pytest.raises(LoiKetNoiHoacHeThongERP) as exc_ton_dut:
            await cong_v2.ton_kho_song("AS-CL01")
        assert exc_ton_dut.value.phan_loai == PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG
        await client_dut.aclose()

        # 4) Cổng đang gắn `NguonTep` (`data/catalog.json`): chặn cứng trên mọi phương thức thương mại v2
        cong_tep = Cong(NguonTep())
        for goi_cam in (
            lambda: cong_tep.gia_song("AS-CL01"),
            lambda: cong_tep.ton_kho_song("AS-CL01"),
            lambda: cong_tep.bao_gia_song({"items": [{"item_code": "AS-CL01", "qty": 1}]}),
        ):
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_tep:
                await goi_cam()
            assert exc_tep.value.ma_loi == "LEGACY_CATALOG_FALLBACK_FORBIDDEN"

    _chay(_kich_ban())


# ==============================================================================
#  8. [SANDBOX_INTEGRATION] Cô lập tuyệt đối — không tác động ERPNext chính (8080)
# ==============================================================================


def test_08_co_lap_moi_truong_khong_cham_nexterp_chinh() -> None:
    """[SANDBOX_INTEGRATION] AC #15: Đích kết nối là `erpnext-kiemthu:8081` (`poc.kiemthu.local`), tách biệt `8080`."""
    iso = _kiem_co_lap_kiemthu()
    assert iso.site == "poc.kiemthu.local"
    assert iso.url == "http://127.0.0.1:8081"
    assert "8080" not in iso.url
    assert iso.docker_project == "erpnext-kiemthu"

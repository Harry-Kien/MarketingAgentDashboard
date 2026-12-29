"""
Bộ kiểm thử chấp nhận cho WP-B-01 — Loại bỏ đường ghi kho PostgreSQL legacy & Kiểm chứng Single SoR (`INV-20`).

Kiểm chứng đủ hai tầng theo định nghĩa chính thức của `WP-B-01`:
1. Tầng Tĩnh (`test_s01..s04`):
   - Không còn câu lệnh SQL ghi vào `ton_kho` / `kho_bien_dong` ngoài `agent/commerce/kho.py`, và mọi hàm ghi
     trong `agent/commerce/kho.py` đều bị khóa bởi `chan_ghi_kho_legacy_single_sor` khi `ERP_LOAI=erpnext`.
   - Phân loại đầy đủ mọi tham chiếu `catalog.json` / `catalog.example.json` / `_catalog()` / `ho_so.doc()` còn lại;
     chứng minh `0` đường fallback `catalog.json` trên runtime thương mại B1-Lean (`DS-08`, `INV-18`).
   - Bảo toàn bảng lịch sử `ton_kho`, `kho_bien_dong`, tệp mẫu `data/catalog.example.json` và toàn bộ migration `0001..0080` (sau tích hợp BA-AI: 0074→0079, 0075→0080).
   - `NguonErpNext` ngừng ánh xạ `Delivery Note` sang trạng thái giao vận hãng vận chuyển (`TB-M02`, `BR-VC-11`).
2. Tầng Runtime Thực Tế (`test_r01..r05` — PostgreSQL test `:5433` + ERPNext sandbox thật `:8081`, `0` mock giao dịch ERPNext):
   - Kích hoạt PostgreSQL `BEFORE INSERT/UPDATE/DELETE` + `BEFORE TRUNCATE` trigger trên `ton_kho` và `kho_bien_dong`
     để bắt tức thì cả trường hợp ghi tạm rồi khôi phục trong cùng giao dịch; xác minh cửa sổ bảo trì `WP-PE-08`.
   - Thực thi trọn chuỗi 10 giao dịch thật trên ERPNext `:8081`:
     (1) Báo giá -> (2) Tạo đơn chờ duyệt -> (3) Duyệt & xác nhận (`Sales Order` + `SRE`) -> (4) Sửa đơn ->
     (5) Hủy đơn (giải phóng `SRE`) -> (6) Bàn giao xuất kho (`Delivery Note` + `SLE`) -> (7) Nhập kho ->
     (8) Kiểm kê -> (9) Khóa tồn `409 Stock Hold` & mở khóa có kiểm soát -> (10) Hoàn hàng qua `return_goods_atomic`
     (tách kho `WH_MAIN` đạt & `WH_DAMAGED` hỏng) — ghi nhận `0` tác động lên `ton_kho` và `kho_bien_dong`.
   - Kiểm chứng toàn bộ caller legacy bị khóa fail-closed ở tầng ứng dụng trước khi chạm SQL.
   - Kiểm chứng ERPNext mất kết nối fail-closed (`503` / `ERP_UNAVAILABLE_FAIL_CLOSED`), `0` fallback dữ liệu cũ.
   - Kiểm chứng `Delivery Note` (`status = "To Bill"`) không ghi đè trạng thái vận chuyển hãng giao nhận, tách rõ 4 trục
     (`giu_hang`, `van_chuyen`, `thanh_toan`, `dong_bo`), và bảo toàn đối soát giao dịch đã commit khi mất phản hồi mạng.
"""
from __future__ import annotations

import ast
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import tokenize
from typing import Any
from uuid import uuid4

import asyncpg
from fastapi import FastAPI
import httpx
import pytest

# Tệp nằm ở tests/integration/commerce/ nên gốc repo cách ba tầng. Thư mục
# test KHÔNG còn được đưa vào sys.path: helper dùng chung nhập qua tên gói đầy
# đủ `tests.integration.commerce...`, nếu không cùng một tệp bị nạp hai lần
# dưới hai tên và fixture `moi_truong_module` dựng hai CSDL.
ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
for _p in (POC_DIR / "tests_poc", POC_DIR, ROOT):
    _ps = str(_p)
    if _ps in sys.path:
        sys.path.remove(_ps)
    sys.path.insert(0, _ps)

# Nếu pytest được gọi từ worktree khác khiến `agent` đã nạp lệch đường dẫn, dọn sạch để nạp đúng từ ROOT.
if "agent" in sys.modules:
    _loaded_agent_file = str(getattr(sys.modules["agent"], "__file__", "") or "")
    if not _loaded_agent_file.startswith(str(ROOT)):
        for _mod_name in [m for m in list(sys.modules) if m == "agent" or m.startswith("agent.")]:
            sys.modules.pop(_mod_name, None)

os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import nguoi_thu, toan_quyen  # noqa: E402
from poc_safety import EXPECTED_URL  # noqa: E402
from tests.integration.commerce.test_commerce_durable_command_va_quote import (  # noqa: E402
    WH_MAIN,
    _chay,
    _dung_adapter,
    _dung_boi_canh_hoi_thoai,
    _FaultInjectionHttpProxy,
    _phien_kiem_thu,
    _tao_sku_kiemthu,
    _them_tin_khach,
    moi_truong_module,
)

from agent import cau_hinh_dong, mcp_server  # noqa: E402
from agent.ai_agent import tools  # noqa: E402
from agent.api.ai import uy_quyen_ai  # noqa: E402
from agent.api.commerce import don_kho as api_don_kho  # noqa: E402
from agent.api.integrations import erp as api_erp  # noqa: E402
from agent.commerce import danh_muc as danh_muc_chung  # noqa: E402
from agent.commerce import kho, thao_tac_don  # noqa: E402
# Gói `agent.commerce` không còn là barrel (cấu trúc v21): mỗi tên nhập từ
# đúng module định nghĩa nó.
from agent.commerce.don_hang_truy_van import (  # noqa: E402
    chi_tiet_don_hang_thuong_mai,
    danh_sach_don_hang_thuong_mai,
)
from agent.commerce.kho_bien_dong import truy_van_so_bien_dong_kho  # noqa: E402
from agent.commerce.kho_kiem_ke import (  # noqa: E402
    kiem_ke_kho_co_bang_chung,
    mo_khoa_ton_kho_co_kiem_soat,
)
from agent.commerce.kho_nhap import (  # noqa: E402
    doi_soat_lenh_kho,
    nhap_kho_nguyen_tu,
)
from agent.commerce.kho_ton import (  # noqa: E402
    lay_chi_tiet_ton_kho_sku,
    lay_danh_sach_ton_kho,
)
from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai  # noqa: E402
from agent.commerce.reconcile_worker import chay_mot_luot_doi_soat  # noqa: E402
from agent.commerce.service import (  # noqa: E402
    ban_giao_xuat_kho,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    huy_don_truoc_ban_giao,
    sua_don_truoc_ban_giao,
    tao_bao_gia_song,
    tao_order_request_cho_duyet,
)
from agent.config import settings  # noqa: E402
from agent.api.phu_thuoc import nguoi_da_dang_nhap  # noqa: E402
from agent.erp import cong as erp_cong  # noqa: E402
from agent.erp import day_don, dong_bo_van_don, erpnext, nha_may, vong_dong_bo  # noqa: E402
from agent.erp.hop_dong import LoiERP  # noqa: E402
from agent.shipping import service as shipping_service  # noqa: E402

_TAO_NGUON_GOC = nha_may.tao_nguon

WH_DAMAGED = "WH_DAMAGED - POC"
WPB01_TAG = f"WPB01-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"

__all__ = ["moi_truong_module"]

_RE_SQL_GHI_KHO_LEGACY = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+(?:ONLY\s+)?(?:public\.)?(?:ton_kho|kho_bien_dong)\b",
    re.IGNORECASE,
)

# Bảng phân loại tường minh mọi tệp trong `agent/` còn tham chiếu chuỗi thực thi tới
# `catalog.json`, `catalog.example.json`, `_catalog(` hoặc `ho_so_tu_van.doc(`.
PHAN_LOAI_THAM_CHIEU_CATALOG_HOP_LE: dict[str, str] = {
    "agent/commerce/san_pham_nha.py": "Shop không dùng ERP tự thêm, sửa sản phẩm; khoá khi ERP_LOAI khác tep",
    "agent/commerce/bang_san_pham.py": "kho_danh_muc_che_do_mac_dinh_tep_cu_chi_doc_de_chuyen_mot_lan",
    "agent/erp/tep.py": "adapter_tep_pre_cutover",
    "agent/erp/ho_so.py": "adapter_tep_pre_cutover",
    "agent/erp/kiem_ket_noi.py": "cong_cu_chan_doan_truoc_cutover",
    "agent/he_thong.py": "nhan_canh_bao_trang_thai_cau_hinh",
    "agent/suc_khoe.py": "kiem_tra_suc_khoe_nhanh_tep_va_canh_bao",
    "agent/erp/loi_v2.py": "thong_diep_chan_loi_cam_catalog_json",
    "agent/erp/cong.py": "chan_loi_va_nhanh_nguon_khong_phai_erpnext_v2",
    "agent/commerce/service.py": "thong_diep_chan_loi_cam_catalog_json",
    # `lay_nguon_erpnext_v2` (kèm thông điệp 503 cấm fallback) được tách từ
    # `service.py` sang mô-đun lá này ở lượt gộp.
    "agent/commerce/nen_giao_dich.py": "thong_diep_chan_loi_cam_catalog_json",
    "agent/ai_agent/tools.py": "nhanh_tep_pre_cutover_va_thong_diep_fail_closed",
    # main tách `tools._catalog_song` thành `danh_muc.lay_song`: nơi DUY NHẤT đọc
    # tệp danh mục cho chế độ mặc định; nhánh Single SoR của nó được soi ở dưới.
    "agent/commerce/danh_muc.py": "noi_doc_tep_che_do_mac_dinh_nhanh_single_sor_khong_lui_tep",
    "agent/customers/ho_so_khach.py": "nhanh_tep_pre_cutover_da_co_tu_khoa_chuan_cho_b1_lean",
    "agent/api/commerce/don_kho.py": "endpoint_kho_legacy_da_khoa_409_tren_b1_lean",
    # Số liệu màn Kho luồng cũ, main tách khỏi `don_kho.py`; chỉ `GET /api/kho`
    # gọi tới và route ấy đã qua chốt 409 trước (test_r03 kiểm lúc chạy).
    "agent/commerce/tong_quan_kho.py": "so_lieu_man_kho_legacy_sau_chot_409_cua_get_api_kho",
    "agent/main.py": "khoi_dong_dong_bo_kho_chi_chay_khi_khong_phai_single_sor",
}


def _trich_chuoi_va_ma_khong_comment(py_path: Path) -> str:
    """Trích xuất mã thực thi & literal (loại bỏ comment `#` và docstring module/class/function)."""
    src = py_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(py_path))
    docstring_lines: set[tuple[int, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                expr = node.body[0]
                docstring_lines.add((expr.lineno, expr.end_lineno or expr.lineno))

    kept_tokens: list[str] = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            continue
        if tok.type == tokenize.STRING:
            s_line, e_line = tok.start[0], tok.end[0]
            if any(ds_s <= s_line and e_line <= ds_e for ds_s, ds_e in docstring_lines):
                continue
        kept_tokens.append(tok.string)
    return " ".join(kept_tokens)


async def _chup_van_tay_bang_kho_legacy(conn: asyncpg.Connection) -> dict[str, Any]:
    rows_tk = await conn.fetch(
        "SELECT ma, so_luong, cap_nhat_luc::text AS cap_nhat_luc FROM ton_kho ORDER BY ma ASC"
    )
    rows_bd = await conn.fetch(
        "SELECT id, ma, thay_doi, ly_do, COALESCE(ma_don, '') AS ma_don, "
        "COALESCE(ghi_chu, '') AS ghi_chu, COALESCE(khoa_chong_trung, '') AS khoa_chong_trung, "
        "luc::text AS luc "
        "FROM kho_bien_dong ORDER BY id ASC"
    )
    payload = {
        "ton_kho": [dict(r) for r in rows_tk],
        "kho_bien_dong": [dict(r) for r in rows_bd],
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {
        "ton_kho_count": len(rows_tk),
        "kho_bien_dong_count": len(rows_bd),
        "sha256": digest,
        "rows": payload,
    }


async def _tao_va_xac_nhan_bao_gia(
    pool: Any,
    ctx: dict[str, Any],
    adapter: Any,
    *,
    items: list[dict[str, Any]],
    voucher_code: str | None = None,
    shipping_fee_vnd: int = 25_000,
    target_order_id: Any = None,
) -> dict[str, Any]:
    bg = await tao_bao_gia_song(
        items=items,
        conversation_id=ctx["conv_a"],
        target_order_id=target_order_id,
        voucher_code=voucher_code,
        shipping_fee_vnd=shipping_fee_vnd,
        caller_type="staff",
        nguoi_thuc_hien=ctx["nv_a"],
        adapter=adapter,
    )
    async with pool.acquire() as conn:
        msg_id = await _them_tin_khach(
            conn,
            ctx["conv_a"],
            f"Dạ chị chốt đơn theo báo giá {bg['quote_token']} nhé",
        )
    await gan_bang_chung_xac_nhan_khach(
        quote_token=bg["quote_token"],
        confirmation_message_id=msg_id,
        conversation_id=ctx["conv_a"],
        caller_type="staff",
        nguoi_thuc_hien=ctx["nv_a"],
    )
    return bg


# ==============================================================================
# TẦNG 1: KIỂM THỬ TĨNH (STATIC VERIFICATION — INV-20, DS-08, TB-M02, PG0-08)
# ==============================================================================


def test_s01_khong_con_sql_ghi_kho_pg_ngoai_kho_py_va_moi_ham_ghi_deu_co_chot_single_sor() -> None:
    """Mọi câu SQL ghi vào `ton_kho` / `kho_bien_dong` chỉ nằm trong `agent/commerce/kho.py`
    và tất cả các hàm ghi đều có chốt `chan_ghi_kho_legacy_single_sor` ở đầu hàm."""
    vi_pham_ngoai_kho: list[str] = []
    agent_dir = ROOT / "agent"
    kho_path = agent_dir / "commerce" / "kho.py"

    for py_file in sorted(agent_dir.rglob("*.py")):
        if "migrations" in py_file.parts:
            continue
        src = py_file.read_text(encoding="utf-8")
        if py_file == kho_path:
            continue
        if _RE_SQL_GHI_KHO_LEGACY.search(src):
            vi_pham_ngoai_kho.append(str(py_file.relative_to(ROOT)))

    assert vi_pham_ngoai_kho == [], (
        f"Phát hiện SQL ghi vào ton_kho/kho_bien_dong ngoài agent/commerce/kho.py: {vi_pham_ngoai_kho}"
    )

    kho_src = kho_path.read_text(encoding="utf-8")
    tree = ast.parse(kho_src, filename=str(kho_path))
    ham_ghi_tim_thay: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in {"cai_dat_trigger_khoa_ghi_kho_legacy", "go_trigger_khoa_ghi_kho_legacy"}:
            continue
        doan = ast.get_source_segment(kho_src, node) or ""
        if _RE_SQL_GHI_KHO_LEGACY.search(doan):
            ham_ghi_tim_thay.add(node.name)
            assert "chan_ghi_kho_legacy_single_sor(" in doan, (
                f"Hàm ghi kho legacy '{node.name}' thiếu chốt chan_ghi_kho_legacy_single_sor()"
            )

    assert ham_ghi_tim_thay == {
        "dong_bo_tu_danh_muc",
        # Dọn tồn của hàng mẫu khi shop tự nhập món thật đầu tiên.
        "don_hang_mau",
        "giu_hang",
        "tra_hang",
        "nhap_hang",
        "nhap_hang_hoan",
        "dieu_chinh",
        # Sửa đơn GAP-17-01 (nhánh main) giữ thêm/trả bớt hàng — cũng phải qua chốt.
        "dieu_chinh_theo_sua_don",
    }


def test_s02_phan_loai_day_du_tham_chieu_catalog_json_va_cam_fallback_b1_lean() -> None:
    """Phân loại 100% tham chiếu `catalog.json` còn lại trong `agent/` và xác minh không còn fallback B1-Lean."""
    agent_dir = ROOT / "agent"
    re_catalog_exec = re.compile(
        r"(?:catalog(?:\.example)?\.json|\b_catalog\s*\(|\bho_so_tu_van\.doc\s*\()"
    )
    chua_phan_loai: list[str] = []

    for py_file in sorted(agent_dir.rglob("*.py")):
        rel = py_file.relative_to(ROOT).as_posix()
        code_only = _trich_chuoi_va_ma_khong_comment(py_file)
        if re_catalog_exec.search(code_only):
            if rel not in PHAN_LOAI_THAM_CHIEU_CATALOG_HOP_LE:
                chua_phan_loai.append(rel)

    assert chua_phan_loai == [], (
        f"Phát hiện tham chiếu catalog.json/_catalog() chưa được kiểm toán & phân loại: {chua_phan_loai}"
    )

    # 1. Danh mục sống: `tools._catalog_song` nay chỉ uỷ cho `danh_muc.lay_song` (main tách module).
    # Nhánh Single SoR của `lay_song` trả thẳng `nha_may.cong().danh_muc()` mà không có
    # `try/except LoiERP` lui về tệp (`doc_du_phong` / `_catalog()`) hay chồng `kho.lay_tat_ca()`.
    # Chốt là `kho.la_che_do_single_sor_erpnext()` chứ không còn `loai_erp != "tep"`: theo quyết
    # định của chủ dự án khi gộp, Single SoR CHỈ có hiệu lực khi cửa hàng dùng ERPNext; các chế độ
    # còn lại giữ nguyên đường mặc định của main (kho Postgres + `catalog.json`).
    assert "danh_muc.lay_song(" in inspect.getsource(tools._catalog_song)
    src_catalog_song = inspect.getsource(danh_muc_chung.lay_song)
    tree_cs = ast.parse(src_catalog_song)
    fn_cs = next(n for n in tree_cs.body if isinstance(n, ast.AsyncFunctionDef))
    nhanh_erp = next(
        n for n in fn_cs.body
        if isinstance(n, ast.If)
        and "la_che_do_single_sor_erpnext()" in (ast.get_source_segment(src_catalog_song, n.test) or "")
    )
    # Phải là nhánh ĐẦU TIÊN chạm cổng ERP: đứng sau `try/except LoiERP` thì đã lui về tệp mất rồi.
    truoc_nhanh_erp = "\n".join(
        ast.get_source_segment(src_catalog_song, st) or ""
        for st in fn_cs.body[: fn_cs.body.index(nhanh_erp)]
    )
    assert "danh_muc()" not in truoc_nhanh_erp
    assert "doc_du_phong(" not in truoc_nhanh_erp
    doan_nhanh_erp = "\n".join(ast.get_source_segment(src_catalog_song, st) or "" for st in nhanh_erp.body)
    assert "return await nha_may.cong().danh_muc()" in doan_nhanh_erp
    assert "_catalog(" not in doan_nhanh_erp
    assert "doc_du_phong(" not in doan_nhanh_erp
    assert "bang_san_pham" not in doan_nhanh_erp
    assert "except" not in doan_nhanh_erp
    assert "lay_tat_ca" not in doan_nhanh_erp

    # 2. `Cong.danh_muc` tách nhánh `TapPhuongThucErpNextV2` sang `_danh_muc_erpnext_v2` (0 `ho_so_tu_van.doc`,
    # và bảo toàn quyết định kiến trúc SP-10 / CM-09: giữ 6 custom field SP-10 ở trạng thái thụ động trên ERPNext)
    src_cong_dm = inspect.getsource(erp_cong.Cong.danh_muc)
    src_cong_v2 = inspect.getsource(erp_cong.Cong._danh_muc_erpnext_v2)
    assert "isinstance(self._nguon, TapPhuongThucErpNextV2)" in src_cong_dm
    assert "ho_so_tu_van.doc" not in src_cong_v2
    assert "TRUONG_TU_VAN_SP10" not in src_cong_v2
    for truong_tu_van_cam in (
        "custom_skin_type",
        "custom_ingredients",
        "custom_benefits",
        "custom_usage_guide",
        "custom_contraindications",
        "custom_advisory_faq",
        "da_phu_hop",
        "thanh_phan_chinh",
        "van_de_ho_tro",
        "cach_dung",
        "luu_y",
        "cau_hoi_thuong_gap",
    ):
        assert truong_tu_van_cam not in src_cong_v2, f"Rò rỉ trường tư vấn thụ động SP-10 ({truong_tu_van_cam}) vào Cổng ERP v2!"

    # 3. `mcp_server.danh_muc`: ở chế độ Single SoR đọc sống từ ERPNext và trả về TRƯỚC khi
    # chạm danh mục của hệ thống (`bang_san_pham`).
    src_mcp_dm = inspect.getsource(mcp_server.danh_muc)
    assert "CATALOG_PATH" not in src_mcp_dm
    tree_mcp = ast.parse(src_mcp_dm)
    fn_mcp = next(n for n in tree_mcp.body if isinstance(n, ast.AsyncFunctionDef))
    nhanh_mcp = next(
        n for n in fn_mcp.body
        if isinstance(n, ast.If)
        and "la_che_do_single_sor_erpnext()" in (ast.get_source_segment(src_mcp_dm, n.test) or "")
    )
    doan_nhanh_mcp = "\n".join(ast.get_source_segment(src_mcp_dm, st) or "" for st in nhanh_mcp.body)
    assert "nha_may.cong().danh_muc()" in doan_nhanh_mcp
    assert isinstance(nhanh_mcp.body[-1], ast.Return)
    assert "bang_san_pham" not in doan_nhanh_mcp
    assert "except" not in doan_nhanh_mcp


def test_s03_bao_toan_schema_migrations_va_du_lieu_nguon_doi_chieu() -> None:
    """Bảo toàn `ton_kho`, `kho_bien_dong`, tệp mẫu `data/catalog.example.json` và bất biến migrations `0001..0080`."""
    schema_sql = (ROOT / "agent" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS ton_kho" in schema_sql
    assert "CREATE TABLE IF NOT EXISTS kho_bien_dong" in schema_sql

    mig_dir = ROOT / "agent" / "migrations" / "versions"
    mig_files = sorted(mig_dir.glob("*.sql"))
    mig_files_0080 = [mf for mf in mig_files if mf.name.split("_", 1)[0] <= "0080"]
    assert len(mig_files_0080) == 76
    assert len(mig_files) >= 76
    seen_prefixes: set[str] = set()
    re_destructive = re.compile(
        r"\b(?:DROP\s+TABLE|TRUNCATE(?:\s+TABLE)?)\b[^;]*\b(?:ton_kho|kho_bien_dong)\b",
        re.IGNORECASE,
    )
    for mf in mig_files:
        raw = mf.read_bytes()
        assert b"\r\n" not in raw, f"Migration {mf.name} chứa CRLF!"
        prefix = mf.name.split("_", 1)[0]
        assert prefix not in seen_prefixes, f"Trùng số thứ tự migration: {prefix}"
        seen_prefixes.add(prefix)
        txt = raw.decode("utf-8")
        assert not re_destructive.search(txt), f"Migration {mf.name} xóa/truncate bảng kho lịch sử!"

    assert (mig_dir / "0079_don_hang_quote_va_commerce_commands.sql").is_file()
    assert (mig_dir / "0080_kho_bang_chung_kiem_ke_va_so_thanh_toan.sql").is_file()

    # Giữ nguyên tệp danh mục mẫu / đối chiếu cho migration WP-PE-08
    cat_example = ROOT / "data" / "catalog.example.json"
    assert cat_example.is_file()
    parsed_ex = json.loads(cat_example.read_text(encoding="utf-8"))
    assert isinstance(parsed_ex.get("san_pham"), list) and len(parsed_ex["san_pham"]) > 0


def test_s04_erpnext_delivery_note_khong_con_anh_xa_trang_thai_giao_van() -> None:
    """`NguonErpNext` không còn bảng `_TRANG_THAI_GIAO` suy diễn `Delivery Note` thành `delivered`/`delivering`."""
    assert not hasattr(erpnext, "_TRANG_THAI_GIAO")
    assert hasattr(erpnext.NguonErpNext, "doc_trang_thai_xuat_kho_dn")

    src_don_da_day = inspect.getsource(vong_dong_bo.PostgresKhoDon.don_da_day)
    src_ghi_tt = inspect.getsource(vong_dong_bo.PostgresKhoDon.ghi_trang_thai_giao)
    assert "ma_van_don" in src_don_da_day and "don_vi_van_chuyen" in src_don_da_day
    assert "ma_van_don" in src_ghi_tt and "don_vi_van_chuyen" in src_ghi_tt


# ==============================================================================
# TẦNG 2: KIỂM THỬ RUNTIME THỰC TẾ (POSTGRESQL :5433 + ERPNEXT SANDBOX :8081)
# ==============================================================================


def test_r01_db_trigger_chan_moi_insert_update_delete_truncate_va_ho_tro_cua_so_pe08(
    moi_truong_module: dict[str, Any],
) -> None:
    """Chứng minh trigger PostgreSQL `INV-20` bắt tức thì mọi thao tác `INSERT/UPDATE/DELETE/TRUNCATE`
    trên `ton_kho` và `kho_bien_dong` (kể cả ghi tạm rồi hoàn tác), đồng thời hỗ trợ cờ bảo trì `WP-PE-08`."""

    async def _kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, _adapter):
            async with pool.acquire() as conn:
                await kho.go_trigger_khoa_ghi_kho_legacy(conn)
                await conn.execute(
                    "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 17) "
                    "ON CONFLICT (ma) DO UPDATE SET so_luong = EXCLUDED.so_luong",
                    f"{WPB01_TAG}-HIST-01",
                )
                bd_id = await conn.fetchval(
                    "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ghi_chu) "
                    "VALUES ($1, 17, 'nhap', 'Dữ liệu lịch sử trước cutover') RETURNING id",
                    f"{WPB01_TAG}-HIST-01",
                )
                snap_truoc = await _chup_van_tay_bang_kho_legacy(conn)

                role_rt = f"kt_rt_nosup_{uuid4().hex[:8]}"
                pw_rt = f"pw_{uuid4().hex}"
                db_hien_tai = str(await conn.fetchval("SELECT current_database()"))
                await conn.execute(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{kho.ROLE_BAO_TRI_KHO_PE08}') THEN
                            CREATE ROLE {kho.ROLE_BAO_TRI_KHO_PE08} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
                        END IF;
                    END
                    $$;
                    """
                )
                await conn.execute(f"GRANT SELECT, UPDATE ON ton_kho, kho_bien_dong TO {kho.ROLE_BAO_TRI_KHO_PE08}")
                await conn.execute(
                    f"CREATE ROLE {role_rt} LOGIN PASSWORD '{pw_rt}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
                )
                await conn.execute(f'GRANT CONNECT ON DATABASE "{db_hien_tai}" TO {role_rt}')
                await conn.execute(f"GRANT USAGE ON SCHEMA public TO {role_rt}")
                await conn.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ton_kho, kho_bien_dong TO {role_rt}")

                await kho.cai_dat_trigger_khoa_ghi_kho_legacy(conn)
                try:
                    # Mọi thao tác INSERT / UPDATE / DELETE / TRUNCATE trực tiếp đều nổ 55000 ngay tức khắc
                    for sql_thu in (
                        f"INSERT INTO ton_kho (ma, so_luong) VALUES ('{WPB01_TAG}-ILLEGAL', 5)",
                        f"UPDATE ton_kho SET so_luong = 99 WHERE ma = '{WPB01_TAG}-HIST-01'",
                        f"DELETE FROM ton_kho WHERE ma = '{WPB01_TAG}-HIST-01'",
                        "TRUNCATE TABLE ton_kho",
                        f"INSERT INTO kho_bien_dong (ma, thay_doi, ly_do) VALUES ('{WPB01_TAG}-HIST-01', -1, 'ban')",
                        f"UPDATE kho_bien_dong SET ghi_chu = 'sửa trộm' WHERE id = {int(bd_id)}",
                        f"DELETE FROM kho_bien_dong WHERE id = {int(bd_id)}",
                        "TRUNCATE TABLE kho_bien_dong",
                    ):
                        with pytest.raises(asyncpg.PostgresError) as exc_info:
                            async with conn.transaction():
                                await conn.execute(sql_thu)
                        assert exc_info.value.sqlstate == "55000"
                        assert "SINGLE_SOR_INV20_VIOLATION" in str(exc_info.value)

                    # Mở kết nối TCP độc lập đăng nhập bằng đúng tài khoản DB runtime thường (NOSUPERUSER, không thuộc migrator)
                    conn_rt = await asyncpg.connect(
                        host="127.0.0.1",
                        port=5433,
                        user=role_rt,
                        password=pw_rt,
                        database=db_hien_tai,
                    )
                    try:
                        assert await conn_rt.fetchval("SELECT session_user") == role_rt
                        assert await conn_rt.fetchval("SELECT current_user") == role_rt

                        # V01a: Tài khoản DB runtime thường tự đặt `SET LOCAL cskh.allow_legacy_stock_migration = 'pe08_maintenance'` VẪN BỊ CHẶN 55000!
                        with pytest.raises(asyncpg.PostgresError) as exc_bypass_guc:
                            async with conn_rt.transaction():
                                await conn_rt.execute(
                                    "SET LOCAL cskh.allow_legacy_stock_migration = 'pe08_maintenance'"
                                )
                                await conn_rt.execute(
                                    "UPDATE ton_kho SET so_luong = 55 WHERE ma = $1",
                                    f"{WPB01_TAG}-HIST-01",
                                )
                        assert exc_bypass_guc.value.sqlstate == "55000"

                        # V01b: Tài khoản DB runtime thường KHÔNG THỂ tự mạo danh `SET LOCAL ROLE cskh_pe08_migrator`
                        # và KHÔNG THỂ `DROP TRIGGER` (42501 insufficient_privilege)!
                        with pytest.raises(asyncpg.PostgresError) as exc_set_role:
                            async with conn_rt.transaction():
                                await conn_rt.execute(f"SET LOCAL ROLE {kho.ROLE_BAO_TRI_KHO_PE08}")
                        assert exc_set_role.value.sqlstate == "42501"

                        with pytest.raises(asyncpg.PostgresError) as exc_drop_trg:
                            async with conn_rt.transaction():
                                await conn_rt.execute("DROP TRIGGER trg_chan_ghi_ton_kho_inv20 ON ton_kho")
                        assert exc_drop_trg.value.sqlstate == "42501"
                    finally:
                        await conn_rt.close()

                    # V01c: Ngay cả kết nối chủ bảng đặt GUC mà KHÔNG chuyển sang role `cskh_pe08_migrator` cũng bị chặn 55000
                    with pytest.raises(asyncpg.PostgresError) as exc_no_role:
                        async with conn.transaction():
                            await conn.execute(
                                "SET LOCAL cskh.allow_legacy_stock_migration = 'pe08_maintenance'"
                            )
                            await conn.execute(
                                "UPDATE ton_kho SET so_luong = 17 WHERE ma = $1",
                                f"{WPB01_TAG}-HIST-01",
                            )
                    assert exc_no_role.value.sqlstate == "55000"

                    # V01d: Cửa sổ bảo trì hợp lệ của WP-PE-08 đòi hỏi ĐỒNG THỜI `SET LOCAL ROLE cskh_pe08_migrator` + GUC cục bộ
                    async with conn.transaction():
                        await conn.execute(f"SET LOCAL ROLE {kho.ROLE_BAO_TRI_KHO_PE08}")
                        await conn.execute(
                            "SET LOCAL cskh.allow_legacy_stock_migration = 'pe08_maintenance'"
                        )
                        await conn.execute(
                            "UPDATE ton_kho SET so_luong = 17 WHERE ma = $1",
                            f"{WPB01_TAG}-HIST-01",
                        )
                        raise RuntimeError("rollback_pe08_drill")
                except RuntimeError as drill_exc:
                    assert str(drill_exc) == "rollback_pe08_drill"
                finally:
                    # Ngoài giao dịch SET LOCAL, chốt chặn vẫn đang khóa chặt
                    with pytest.raises(asyncpg.PostgresError) as exc_after:
                        async with conn.transaction():
                            await conn.execute(
                                "UPDATE ton_kho SET so_luong = 18 WHERE ma = $1",
                                f"{WPB01_TAG}-HIST-01",
                            )
                    assert exc_after.value.sqlstate == "55000"
                    snap_sau = await _chup_van_tay_bang_kho_legacy(conn)
                    assert snap_sau == snap_truoc
                    await kho.go_trigger_khoa_ghi_kho_legacy(conn)
                    await conn.execute(f"REVOKE ALL PRIVILEGES ON ton_kho, kho_bien_dong FROM {role_rt}")
                    await conn.execute(f"REVOKE USAGE ON SCHEMA public FROM {role_rt}")
                    await conn.execute(f'REVOKE CONNECT ON DATABASE "{db_hien_tai}" FROM {role_rt}')
                    await conn.execute(f"DROP ROLE IF EXISTS {role_rt}")

    _chay(_kich_ban())


def test_r02_chuoi_10_giao_dich_b1_lean_thuc_te_0_ghi_kho_pg_duoi_trigger_chan(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chạy trọn 10 bước giao dịch thật trên ERPNext `:8081` trong khi trigger khóa ghi `ton_kho` & `kho_bien_dong`
    đang BẬT: chứng minh tuyệt đối `0` thao tác ghi kho PostgreSQL và thỏa mãn `TK-01/04/06/07/08/09/10`, `INV-20`."""
    poc = moi_truong_module["api"]
    sku_main = _tao_sku_kiemthu(poc, f"{WPB01_TAG}-MAIN", price_vnd=160_000, initial_qty=20)
    sku_hold = _tao_sku_kiemthu(poc, f"{WPB01_TAG}-HOLD", price_vnd=120_000, initial_qty=6)
    vc_std = moi_truong_module["vc_std"]

    async def _kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            ctx = await _dung_boi_canh_pg(pool)
            nv_kho_full = nguoi_thu("kho.doc", "kho.sua", "kho.mo_khoa", ten="quan_ly_kho_b01")

            async with pool.acquire() as conn:
                await kho.go_trigger_khoa_ghi_kho_legacy(conn)
                # Nạp dữ liệu lịch sử cùng mã SKU vào bảng kho legacy để chứng minh B1-Lean không đụng tới dòng cũ
                await conn.execute(
                    "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 99), ($2, 88) "
                    "ON CONFLICT (ma) DO UPDATE SET so_luong = EXCLUDED.so_luong",
                    sku_main,
                    sku_hold,
                )
                await conn.execute(
                    "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ghi_chu) "
                    "VALUES ($1, 99, 'nhap', 'Tồn lịch sử trước cutover B1-Lean')",
                    sku_main,
                )
                snap_truoc = await _chup_van_tay_bang_kho_legacy(conn)
                await kho.cai_dat_trigger_khoa_ghi_kho_legacy(conn)

            try:
                # --- (1) Báo giá sống (`tao_bao_gia_song` — 0 giữ hàng, 0 tiêu voucher) ---
                bg_1 = await _tao_va_xac_nhan_bao_gia(
                    pool,
                    ctx,
                    adapter,
                    items=[{"item_code": sku_main, "qty": 2}],
                    voucher_code=vc_std,
                )
                assert bg_1["stock_reserved"] is False and bg_1["voucher_consumed"] is False
                ton_1 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_1["actual_qty"] == 20 and ton_1["reserved_stock"] == 0 and ton_1["available_for_sale"] == 20

                # --- (2) Tạo đơn chờ duyệt (`tao_order_request_cho_duyet` — TK-07: chưa tạo SRE) ---
                don_cho = await tao_order_request_cho_duyet(
                    quote_token=bg_1["quote_token"],
                    khach_ten="Trần Minh Ánh",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                assert don_cho["erp_ma_don"] is None
                assert don_cho["axes"]["giu_hang"] == "chua_giu"
                ton_2 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_2["reserved_stock"] == 0 and ton_2["available_for_sale"] == 20

                # --- (3) Duyệt và xác nhận đơn (`duyet_va_xac_nhan_don` — TK-07, E2E-02: giữ 100% SRE) ---
                don_xn = await duyet_va_xac_nhan_don(
                    order_id=don_cho["order_id"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert don_xn["erp_ma_don"]
                assert don_xn["erp_order_revision"] == 1
                ton_3 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_3["actual_qty"] == 20 and ton_3["reserved_stock"] == 2 and ton_3["available_for_sale"] == 18

                # --- (4) Sửa đơn trước bàn giao (`sua_don_truoc_ban_giao`: địa chỉ + tăng số lượng lên 3) ---
                sua_dc = await sua_don_truoc_ban_giao(
                    order_id=don_cho["order_id"],
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Trần Minh Ánh",
                        "receiver_phone": "0901234567",
                        "shipping_address": "88 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                        "shipping_note": "Giao giờ hành chính",
                    },
                    amend_reason="Khách đổi địa chỉ văn phòng",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                rev_sau_dc = int(sua_dc["erp_order_revision"])
                assert rev_sau_dc == 2

                bg_sua = await _tao_va_xac_nhan_bao_gia(
                    pool,
                    ctx,
                    adapter,
                    items=[{"item_code": sku_main, "qty": 3}],
                    voucher_code=vc_std,
                    target_order_id=don_cho["order_id"],
                )
                sua_sl = await sua_don_truoc_ban_giao(
                    order_id=don_cho["order_id"],
                    expected_revision=rev_sau_dc,
                    mode="items_or_promo",
                    quote_token=bg_sua["quote_token"],
                    amend_reason="Khách tăng số lượng từ 2 lên 3",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                rev_sau_sl = int(sua_sl["erp_order_revision"])
                assert rev_sau_sl == 3
                ton_4 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_4["actual_qty"] == 20 and ton_4["reserved_stock"] == 3 and ton_4["available_for_sale"] == 17

                # --- (5) Hủy đơn trước bàn giao (`huy_don_truoc_ban_giao` — TK-08: giải phóng 100% SRE) ---
                huy_1 = await huy_don_truoc_ban_giao(
                    order_id=don_cho["order_id"],
                    expected_revision=rev_sau_sl,
                    cancel_reason="Khách đổi ý trước khi bàn giao vận chuyển",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert huy_1["axes"]["thuong_mai"] == "da_huy"
                assert huy_1["axes"]["giu_hang"] == "da_giai_phong"
                ton_5 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_5["actual_qty"] == 20 and ton_5["reserved_stock"] == 0 and ton_5["available_for_sale"] == 20

                # --- (6) Tạo đơn thứ 2 (qty=4) & Bàn giao xuất kho (`ban_giao_xuat_kho` — TK-09: Delivery Note + SLE) ---
                bg_2 = await _tao_va_xac_nhan_bao_gia(
                    pool,
                    ctx,
                    adapter,
                    items=[{"item_code": sku_main, "qty": 4}],
                )
                don_2 = await duyet_va_xac_nhan_don(
                    quote_token=bg_2["quote_token"],
                    khach_ten="Lê Hoàng Nam",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                dlv_2 = await ban_giao_xuat_kho(
                    order_id=don_2["order_id"],
                    expected_revision=1,
                    bang_chung_ban_giao={
                        "handoff_source": "staff_handover_scan",
                        "handoff_ref": f"SCAN-{WPB01_TAG}",
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert dlv_2["erp_delivery_note"]
                assert dlv_2["axes"]["giu_hang"] == "da_xuat_kho"
                ton_6 = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                assert ton_6["actual_qty"] == 16 and ton_6["reserved_stock"] == 0 and ton_6["available_for_sale"] == 16

                # --- (7) Nhập kho nguyên tử (`nhap_kho_nguyen_tu` — TK-04 & TK-01 3 chỉ số) ---
                kq_nhap = await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_main, "qty": 5}],
                    ly_do="Nhập bổ sung lô hàng chính hãng BLANICA",
                    idempotency_key=f"{WPB01_TAG}-nhap-01",
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                assert kq_nhap["ok"] is True and kq_nhap["stock_entry"]
                ds_ton = await lay_danh_sach_ton_kho(
                    tu_khoa=sku_main,
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                dong_sku_main = next(r for r in ds_ton["items"] if r["item_code"] == sku_main)
                assert (
                    dong_sku_main["actual_qty"] == 21
                    and dong_sku_main["reserved_stock"] == 0
                    and dong_sku_main["available_for_sale"] == 21
                )

                # --- (8) Kiểm kê điều chỉnh thông thường (`kiem_ke_kho_co_bang_chung`: 21 -> 19) ---
                kq_kk = await kiem_ke_kho_co_bang_chung(
                    item_code=sku_main,
                    counted_qty=19,
                    ly_do="Kiểm kê định kỳ cuối ca kho chính",
                    idempotency_key=f"{WPB01_TAG}-kk-01",
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                assert kq_kk["ok"] is True and kq_kk["new_actual_qty"] == 19

                # --- (9) Khóa tồn `409 Stock Hold` (`counted < reserved`) & Mở khóa có kiểm soát (`TK-06`, `E2E-11`) ---
                bg_hold = await _tao_va_xac_nhan_bao_gia(
                    pool,
                    ctx,
                    adapter,
                    items=[{"item_code": sku_hold, "qty": 4}],
                )
                don_hold = await duyet_va_xac_nhan_don(
                    quote_token=bg_hold["quote_token"],
                    khach_ten="Phạm Thu Hà",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                kq_hold = await kiem_ke_kho_co_bang_chung(
                    item_code=sku_hold,
                    counted_qty=2,
                    ly_do="Phát hiện thiếu hụt dưới lượng đang giữ SRE",
                    idempotency_key=f"{WPB01_TAG}-kk-hold",
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                assert kq_hold["ok"] is False
                assert kq_hold["ma_loi"] == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
                assert kq_hold["tx_committed"] is True
                assert kq_hold["hold_active"] is True

                # Danh mục thương mại & báo giá đều tôn trọng Stock Hold (tồn bán được = 0, chặn báo giá mới)
                ct_hold = await lay_chi_tiet_ton_kho_sku(
                    item_code=sku_hold,
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                assert (
                    ct_hold["main_warehouse_stock"]["hold_active"] is True
                    and ct_hold["main_warehouse_stock"]["available_for_sale"] == 0
                )
                cong_v2 = erp_cong.Cong(adapter)
                dm_live = await cong_v2.danh_muc()
                sp_hold_dm = next(p for p in dm_live["san_pham"] if p["ma"] == sku_hold)
                assert sp_hold_dm["ton_kho"] == 0 and sp_hold_dm["hold_active"] is True

                with pytest.raises(LoiNghiepVuThuongMai) as exc_quote_hold:
                    await tao_bao_gia_song(
                        items=[{"item_code": sku_hold, "qty": 1}],
                        conversation_id=ctx["conv_a"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_quote_hold.value.ma_http == 409

                # Hủy đơn đang giữ để giải phóng SRE -> kiểm kê lại -> mở khóa có kiểm soát (`kho.mo_khoa`)
                await huy_don_truoc_ban_giao(
                    order_id=don_hold["order_id"],
                    expected_revision=1,
                    cancel_reason="Giải phóng giữ hàng để xử lý lệch kiểm kê",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                kk_xac_nhan = await kiem_ke_kho_co_bang_chung(
                    item_code=sku_hold,
                    counted_qty=3,
                    ly_do="Đếm xác nhận lại tồn thực tế sau khi hủy đơn giữ",
                    idempotency_key=f"{WPB01_TAG}-kk-recount",
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                ev_ref = kk_xac_nhan["stocktake_evidence_ref"]
                assert ev_ref
                mo_khoa = await mo_khoa_ton_kho_co_kiem_soat(
                    item_code=sku_hold,
                    stocktake_evidence_ref=ev_ref,
                    ly_do="Đã đối chiếu biên bản kiểm kê và giải phóng đơn giữ",
                    idempotency_key=f"{WPB01_TAG}-unlock-01",
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                assert mo_khoa["ok"] is True and mo_khoa["hold_status"] == "RELEASED"
                assert mo_khoa["available_for_sale"] == 3

                # --- (10) Hoàn hàng qua RPC core hiện có (`return_goods_atomic` — TK-10, INV-10, INV-11) ---
                kq_hoan = await adapter.return_goods_atomic(
                    {
                        "idempotency_key": f"{WPB01_TAG}-ret-split",
                        "cskh_order_id": don_2["ma_don"],
                        "original_delivery_note": dlv_2["erp_delivery_note"],
                        "inspection_verified": True,
                        "inspected_by": "quan_ly_kho_b01",
                        "return_lines": [
                            {
                                "item_code": sku_main,
                                "qty": 1,
                                "quality_status": "good",
                                "target_warehouse": WH_MAIN,
                            },
                            {
                                "item_code": sku_main,
                                "qty": 1,
                                "quality_status": "damaged",
                                "target_warehouse": WH_DAMAGED,
                            },
                        ],
                    }
                )
                assert kq_hoan["ok"] is True

                # Tồn bán được tại WH_MAIN chỉ tăng +1 (19 -> 20); kho hỏng WH_DAMAGED có actual=1 nhưng available_for_sale=0!
                ton_main_cuoi = await adapter.get_sellable_stock(sku_main, warehouse=WH_MAIN)
                ton_dmg_cuoi = await adapter.get_sellable_stock(sku_main, warehouse=WH_DAMAGED)
                assert (
                    ton_main_cuoi["actual_qty"] == 20
                    and ton_main_cuoi["reserved_stock"] == 0
                    and ton_main_cuoi["available_for_sale"] == 20
                )
                assert (
                    ton_dmg_cuoi["actual_qty"] >= 1
                    and ton_dmg_cuoi["available_for_sale"] == 0
                    and ton_dmg_cuoi["sellable"] is False
                )

                so_sle = await truy_van_so_bien_dong_kho(
                    item_code=sku_main,
                    limit=20,
                    offset=0,
                    nguoi_thuc_hien=nv_kho_full,
                    adapter=adapter,
                )
                loai_sle = {r["loai_bien_dong"] for r in so_sle["entries"]}
                assert {"nhap_kho", "kiem_ke", "xuat_ban_giao", "nhap_hang_hoan"}.issubset(loai_sle)

                # Xác nhận 0 thay đổi trên bảng kho PostgreSQL legacy sau toàn bộ 10 giao dịch!
                async with pool.acquire() as conn:
                    snap_sau = await _chup_van_tay_bang_kho_legacy(conn)
                    assert snap_sau == snap_truoc
            finally:
                async with pool.acquire() as conn:
                    await kho.go_trigger_khoa_ghi_kho_legacy(conn)

    _chay(_kich_ban())


async def _dung_boi_canh_pg(pool: Any) -> dict[str, Any]:
    async with pool.acquire() as conn:
        return await _dung_boi_canh_hoi_thoai(conn)


def test_r03_khoa_fail_closed_toan_bo_caller_ghi_kho_legacy_tren_che_do_b1_lean(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mọi caller ghi kho legacy (hàm `kho.*`, API `/api/orders` & `/api/kho`, AI tool `tao_don_hang`,
    `uy_quyen_ai`, `shipping.service`, `day_don`, `dong_bo_van_don`) đều bị chặn fail-closed ở tầng ứng dụng."""

    async def _kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            ctx = await _dung_boi_canh_pg(pool)
            admin = toan_quyen()

            async with pool.acquire() as conn:
                await kho.go_trigger_khoa_ghi_kho_legacy(conn)
                snap_truoc = await _chup_van_tay_bang_kho_legacy(conn)
                await kho.cai_dat_trigger_khoa_ghi_kho_legacy(conn)

            try:
                # 1. Toàn bộ 6 hàm ghi trong `agent/commerce/kho.py` ném `LoiViPhamSingleSoRKhoLegacy` (409) trước khi chạm SQL
                for coro in (
                    kho.dong_bo_tu_danh_muc([{"ma": "SP-X", "ton_kho": 10}]),
                    kho.giu_hang("ORD-LEG-1", [{"ma": "SP-X", "so_luong": 1}]),
                    kho.tra_hang("ORD-LEG-1"),
                    kho.nhap_hang("SP-X", 5),
                    kho.nhap_hang_hoan("SP-X", 1, "ORD-LEG-1"),
                    kho.dieu_chinh("SP-X", 10, "kiểm kê cũ"),
                ):
                    with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as exc_kho:
                        await coro
                    assert exc_kho.value.ma == 409
                    assert exc_kho.value.ma_loi == "SINGLE_SOR_LEGACY_PG_STOCK_WRITE_FORBIDDEN"

                tt_hoan = await kho.thong_tin_nhap_hoan("SP-X", "ORD-LEG-1")
                assert tt_hoan["du_dieu_kien"] is False
                assert tt_hoan["ma_loi"] == "SINGLE_SOR_LEGACY_RETURN_BLOCKED"

                # 2. `thao_tac_don.tao_don_thu_cong` và `thao_tac_don.huy_don` bị khóa 409
                with pytest.raises(thao_tac_don.LoiThaoTacDon) as exc_td:
                    await thao_tac_don.tao_don_thu_cong(
                        conversation_id=ctx["conv_a"],
                        items=[{"ma": "SP-X", "so_luong": 1}],
                        khach_ten="Khách Cũ",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        khach_da_xac_nhan=True,
                        actor="admin",
                    )
                assert exc_td.value.ma == 409

                with pytest.raises(thao_tac_don.LoiThaoTacDon) as exc_hd:
                    await thao_tac_don.huy_don(uuid4(), actor="admin")
                assert exc_hd.value.ma == 409

                # 3. Các HTTP endpoints legacy `/api/orders*` và `/api/kho*` đều trả 409 fail-closed
                app_leg = FastAPI()
                app_leg.include_router(api_don_kho.router)
                app_leg.dependency_overrides[nguoi_da_dang_nhap] = lambda: admin
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app_leg),
                    base_url="http://testserver",
                ) as cl:
                    r_co = await cl.post(
                        "/api/orders",
                        json={
                            "conversation_id": str(ctx["conv_a"]),
                            "khach_ten": "Khách Cũ",
                            "khach_sdt": "0901234567",
                            "khach_dia_chi": ctx["dia_chi_chuan"],
                            "khach_da_xac_nhan": True,
                            "items": [{"ma": "SP-X", "so_luong": 1}],
                        },
                    )
                    assert r_co.status_code == 409

                    fake_oid = str(uuid4())
                    assert (await cl.post(f"/api/orders/{fake_oid}/approve")).status_code == 409
                    assert (await cl.post(f"/api/orders/{fake_oid}/cancel")).status_code == 409
                    assert (await cl.post(f"/api/orders/{fake_oid}/van-don", json={})).status_code == 409
                    assert (await cl.get("/api/kho")).status_code == 409
                    assert (await cl.post("/api/kho/SP-X/nhap", json={"so_luong": 2})).status_code == 409
                    assert (
                        await cl.post("/api/kho/SP-X/kiem-ke", json={"so_luong_moi": 5, "ly_do": "kiểm kê cũ"})
                    ).status_code == 409

                # 4. AI tool `tao_don_hang` và `uy_quyen_ai` chưa chuyển đổi sang CM-10 phải fail-closed & chuyển người
                kq_tool_tao = await tools.run_tool(
                    "tao_don_hang",
                    {
                        "khach_ten": "Khách AI",
                        "khach_sdt": "0901234567",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "khach_da_xac_nhan": True,
                        "items": [{"ma": "SP-X", "so_luong": 1}],
                    },
                    conversation_id=ctx["conv_a"],
                )
                assert kq_tool_tao["tao_duoc"] is False
                assert kq_tool_tao["bi_chan"] is True
                assert kq_tool_tao["ma_loi"] == "AI_ORDER_TOOL_AWAITING_WP_CM_10"
                assert kq_tool_tao["can_chuyen_nhan_vien"] is True

                ok_uq, kq_uq, ly_do_uq, oid_uq = await uy_quyen_ai._thi_hanh(
                    {"id": uuid4(), "hanh_dong": "tao_don", "order_id": None, "tham_so": {}},
                    admin,
                )
                assert ok_uq is False
                assert kq_uq["ma_loi"] == "B1_LEAN_LEGACY_AI_PROPOSAL_BLOCKED"
                assert "WP-CM-10" in str(ly_do_uq)
                assert oid_uq is None

                # 5. `shipping.service.tao_van_don_cho_don`, `day_don`, `dong_bo_van_don` đều bị khóa/cô lập
                kq_ship = await shipping_service.tao_van_don_cho_don("ORD-LEG-1", "ghn")
                assert kq_ship.ok is False
                assert kq_ship.thong_tin_them["ma_loi"] == "B1_LEAN_LEGACY_SHIPPING_BLOCKED"

                kq_dd = await day_don.day_don(
                    ma_don="ORD-LEG-1",
                    khach_ten="A",
                    khach_sdt="0901234567",
                    khach_dia_chi="Hà Nội",
                    items=[{"ma": "SP-X", "so_luong": 1, "don_gia": 100_000}],
                )
                assert kq_dd.ket_cuc == "tu_choi"

                kq_dd_luu = await day_don.day_don_da_luu(
                    uuid4(),
                    "ORD-LEG-1",
                    "A",
                    "0901234567",
                    "Hà Nội",
                    [{"ma": "SP-X", "so_luong": 1, "don_gia": 100_000}],
                )
                assert kq_dd_luu.ket_cuc == "tu_choi"

                assert await dong_bo_van_don._nhan_viec("ORD-LEG-1") is None
                assert await dong_bo_van_don.cho_thu_lai("ORD-LEG-1") is False

                # 6. V01: Khi `SINGLE_SOR_CUTOVER_LOCKED=True`, cố tình hạ cấp `ERP_LOAI="tep"` bị chặn cứng ở cả `kho` và `nha_may`
                with monkeypatch.context() as mp_cutover:
                    mp_cutover.setattr(settings, "single_sor_cutover_locked", True)
                    mp_cutover.setattr(settings, "erp_loai", "tep")
                    mp_cutover.setattr(nha_may, "tao_nguon", _TAO_NGUON_GOC)
                    assert kho.la_che_do_single_sor_erpnext() is True
                    with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as exc_down_kho:
                        await kho.giu_hang("ORD-CUTOVER", [{"ma": "SP-X", "so_luong": 1}])
                    assert exc_down_kho.value.ma == 409
                    with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as exc_down_nm:
                        nha_may.tao_nguon()
                    assert exc_down_nm.value.ma == 409
                    assert exc_down_nm.value.ma_loi == "SINGLE_SOR_CUTOVER_DOWNGRADE_FORBIDDEN"

                # 7. V02: 6 custom field tư vấn SP-10 trên ERPNext giữ thụ động, KHÔNG rò rỉ vào Cổng ERP, AI tools hay MCP
                sku_sp10 = moi_truong_module["sku_a"]
                await adapter.cap_nhat_san_pham_v2(
                    sku_sp10,
                    {
                        "custom_skin_type": "Da dầu SP10_PASSIVE_MARKER",
                        "custom_ingredients": "Niacinamide SP10_PASSIVE_MARKER",
                        "custom_benefits": "Kiềm dầu SP10_PASSIVE_MARKER",
                        "custom_usage_guide": "Thoa tối SP10_PASSIVE_MARKER",
                        "custom_contraindications": "Tránh mắt SP10_PASSIVE_MARKER",
                        "custom_advisory_faq": "FAQ SP10_PASSIVE_MARKER",
                    },
                )

                async def _noop_db_sync() -> None:
                    return None

                cong_live = erp_cong.Cong(adapter)
                monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_db_sync)
                monkeypatch.setattr(nha_may, "cong", lambda: cong_live)

                dm_sp10 = await cong_live.danh_muc()
                kq_tra_sp10 = await tools.run_tool(
                    "tra_cuu_san_pham",
                    {"ten_san_pham": sku_sp10},
                    conversation_id=ctx["conv_a"],
                )
                kq_goi_y_sp10 = await tools.run_tool(
                    "goi_y_san_pham",
                    {"loai_da": "da dầu", "nhu_cau": "kiềm dầu"},
                    conversation_id=ctx["conv_a"],
                )
                mcp_json_sp10 = await mcp_server.danh_muc()

                assert kq_tra_sp10["tim_thay"] is True
                assert kq_tra_sp10["nguon_thuong_mai"] == "erpnext"
                assert kq_tra_sp10["nguon_tri_thuc_tu_van"] == "knowledge_base"
                assert "tim_kien_thuc" in kq_tra_sp10["ghi_chu_tri_thuc"]
                assert kq_goi_y_sp10["can_tra_cuu_tri_thuc"] is True
                for payload_txt in (
                    json.dumps(dm_sp10, ensure_ascii=False),
                    json.dumps(kq_tra_sp10, ensure_ascii=False),
                    json.dumps(kq_goi_y_sp10, ensure_ascii=False),
                    mcp_json_sp10,
                ):
                    assert "SP10_PASSIVE_MARKER" not in payload_txt
                    assert '"da_phu_hop"' not in payload_txt
                    assert '"thanh_phan_chinh"' not in payload_txt
                    assert '"van_de_ho_tro"' not in payload_txt

                # 8. V03: Yêu cầu khách xin huỷ đơn (`xin_huy_don`) được trả đầy đủ ở danh sách & chi tiết đơn hàng B1-Lean
                bg_xh = await _tao_va_xac_nhan_bao_gia(
                    pool,
                    ctx,
                    adapter,
                    items=[{"item_code": sku_sp10, "qty": 1}],
                )
                don_xh = await tao_order_request_cho_duyet(
                    quote_token=bg_xh["quote_token"],
                    khach_ten="Ngô Thanh Trúc",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                kq_xh = await tools.run_tool(
                    "xin_huy_don",
                    {"ma_don": don_xh["ma_don"], "ly_do": "Khách đổi ý đặt nhầm dung tích"},
                    conversation_id=ctx["conv_a"],
                )
                assert kq_xh["da_ghi_nhan"] is True

                ds_cxl = await danh_sach_don_hang_thuong_mai(
                    tu_khoa=don_xh["ma_don"],
                    chi_can_xu_ly=True,
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                dong_xh = next(x for x in ds_cxl["items"] if x["ma_don"] == don_xh["ma_don"])
                assert dong_xh["yeu_cau_huy_luc"]
                assert dong_xh["yeu_cau_huy_ly_do"] == "Khách đổi ý đặt nhầm dung tích"

                ct_xh = await chi_tiet_don_hang_thuong_mai(
                    don_xh["order_id"],
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                assert ct_xh["order"]["yeu_cau_huy_luc"]
                assert ct_xh["order"]["yeu_cau_huy_ly_do"] == "Khách đổi ý đặt nhầm dung tích"

                async with pool.acquire() as conn:
                    snap_sau = await _chup_van_tay_bang_kho_legacy(conn)
                    assert snap_sau == snap_truoc
            finally:
                async with pool.acquire() as conn:
                    await kho.go_trigger_khoa_ghi_kho_legacy(conn)

    _chay(_kich_ban())


def test_r04_mat_ket_noi_erpnext_fail_closed_khong_fallback_catalog_json_hay_ton_kho_pg(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi ERPNext mất kết nối hoặc trả `503`, toàn bộ Business Service, Cổng ERP, `/api/erp/*`, AI Tools và MCP
    đều fail-closed tường minh, tuyệt đối KHÔNG trả dữ liệu từ `data/catalog.json` hay bảng `ton_kho` cũ (`DS-08`)."""

    async def _kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, _adapter_ok):
            ctx = await _dung_boi_canh_pg(pool)
            nv_kho = nguoi_thu("kho.doc", ten="nv_doc_fail_closed")

            async with _FaultInjectionHttpProxy(return_503_paths=("/api/",)) as proxy_503:
                async with _dung_adapter(goc=proxy_503.base_url) as adapter_503:
                    async def _noop_dong_bo() -> None:
                        return None

                    cong_503 = erp_cong.Cong(adapter_503)
                    monkeypatch.setattr(settings, "erp_loai", "erpnext")
                    monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
                    monkeypatch.setattr(nha_may, "kiem_loi_neu_can", lambda: None)
                    monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter_503)
                    monkeypatch.setattr(nha_may, "cong", lambda: cong_503)
                    monkeypatch.setattr(cau_hinh_dong, "lay", lambda k: "erpnext" if k == "ERP_LOAI" else "")

                    # 1. Business Services Kho & Báo giá fail-closed
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_tk:
                        await lay_danh_sach_ton_kho(nguoi_thuc_hien=nv_kho, adapter=adapter_503)
                    assert exc_tk.value.ma_http in (502, 503, 504)

                    with pytest.raises(LoiNghiepVuThuongMai) as exc_bg:
                        await tao_bao_gia_song(
                            items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                            conversation_id=ctx["conv_a"],
                            caller_type="staff",
                            nguoi_thuc_hien=ctx["nv_a"],
                            adapter=adapter_503,
                        )
                    assert exc_bg.value.ma_http in (502, 503, 504)

                    # 2. Cổng ERP & MCP Resource fail-closed (`LoiERP`), không lùi về `data/catalog.json`
                    with pytest.raises(LoiERP):
                        await cong_503.danh_muc()

                    with pytest.raises(LoiERP):
                        await mcp_server.danh_muc()

                    # 3. AI Tools `tra_cuu_san_pham` & `goi_y_san_pham` fail-closed và yêu cầu chuyển nhân viên
                    for tool_name, tool_args in (
                        ("tra_cuu_san_pham", {"tu_khoa": "sữa rửa mặt"}),
                        ("goi_y_san_pham", {"van_de": "mụn"}),
                    ):
                        kq_tool = await tools.run_tool(tool_name, tool_args, conversation_id=ctx["conv_a"])
                        assert kq_tool["bi_chan"] is True
                        assert kq_tool["tim_thay"] is False
                        assert kq_tool["ma_loi"] == "ERP_UNAVAILABLE_FAIL_CLOSED"
                        assert kq_tool["can_chuyen_nhan_vien"] is True
                        assert "san_pham" not in kq_tool

                    # 4. API `/api/erp/san-pham` & `/api/erp/ton-kho/{ma}` trả HTTP 503 fail-closed
                    app_erp = FastAPI()
                    app_erp.include_router(api_erp.router)
                    app_erp.dependency_overrides[nguoi_da_dang_nhap] = lambda: toan_quyen()
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app_erp),
                        base_url="http://testserver",
                    ) as cl:
                        r_sp = await cl.get("/api/erp/san-pham")
                        r_tk = await cl.get(f"/api/erp/ton-kho/{moi_truong_module['sku_a']}")
                        assert r_sp.status_code == 503
                        assert r_tk.status_code == 503

    _chay(_kich_ban())


def test_r05_delivery_note_khong_ghi_de_trang_thai_van_chuyen_va_bao_toan_doi_soat(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chứng minh trên chứng từ `Delivery Note` thật (`status = 'To Bill'` ngay khi vừa xuất kho bàn giao):
    1. `Delivery Note` KHÔNG ghi đè trạng thái giao nhận của hãng vận chuyển (`trang_thai_van_chuyen` / `trang_thai_giao_hang`).
    2. Bốn trục trạng thái (`giu_hang`, `van_chuyen`, `thanh_toan`, `dong_bo`) tách biệt độc lập.
    3. Không làm mất khả năng đối soát giao dịch đã commit trên ERPNext khi đứt kết nối trước bước cập nhật projection."""
    poc = moi_truong_module["api"]
    sku_dn = _tao_sku_kiemthu(poc, f"{WPB01_TAG}-DNSYNC", price_vnd=140_000, initial_qty=12)

    async def _kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            ctx = await _dung_boi_canh_pg(pool)
            nv_kho = nguoi_thu("kho.doc", "kho.sua", ten="nv_kho_reconcile")

            # 1. Tạo, xác nhận và xuất kho bàn giao đơn thật -> ERPNext sinh Delivery Note có status = "To Bill"
            bg = await _tao_va_xac_nhan_bao_gia(
                pool,
                ctx,
                adapter,
                items=[{"item_code": sku_dn, "qty": 2}],
            )
            don = await duyet_va_xac_nhan_don(
                quote_token=bg["quote_token"],
                khach_ten="Đỗ Quốc Bảo",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                conversation_id=ctx["conv_a"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            dlv = await ban_giao_xuat_kho(
                order_id=don["order_id"],
                expected_revision=1,
                bang_chung_ban_giao={
                    "handoff_source": "staff_handover_scan",
                    "handoff_ref": f"DN-{WPB01_TAG}",
                },
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            erp_so = str(don["erp_ma_don"])
            erp_dn = str(dlv["erp_delivery_note"])

            # Trên ERPNext thật, Delivery Note vừa submit mang `status = "To Bill"`,
            # nhưng `trang_thai_giao()` trả `None` và chỉ `doc_trang_thai_xuat_kho_dn()` phản ánh trục `da_xuat_kho`!
            tt_xuat_kho = await adapter.doc_trang_thai_xuat_kho_dn(erp_so)
            assert tt_xuat_kho is not None
            assert tt_xuat_kho["da_xuat_kho"] is True
            assert tt_xuat_kho["delivery_note"] == erp_dn
            assert tt_xuat_kho["erp_dn_status"] == "To Bill"
            assert tt_xuat_kho["trang_thai_giu_hang"] == "da_xuat_kho"
            assert await adapter.trang_thai_giao(erp_so) is None

            # Đặt trạng thái vận chuyển hãng giao nhận = đang giao, thanh toán = một phần
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE orders
                    SET ma_van_don = $2,
                        don_vi_van_chuyen = 'ghn',
                        trang_thai_van_chuyen = 'dang_giao',
                        trang_thai_giao_hang = 'delivering',
                        trang_thai_thanh_toan = 'thanh_toan_mot_phan'
                    WHERE id = $1
                    """,
                    don["order_id"],
                    f"GHN-{WPB01_TAG}",
                )

            # Chạy cả `keo_trang_thai_giao`, `PostgresKhoDon.ghi_trang_thai_giao` lẫn `chay_mot_luot_doi_soat`
            kho_don_pg = vong_dong_bo.PostgresKhoDon()
            ds_legacy = await kho_don_pg.don_da_day()
            assert all(str(r["id"]) != str(don["order_id"]) for r in ds_legacy)

            tk_keo = await vong_dong_bo.keo_trang_thai_giao(
                [{"id": don["order_id"], "ma_don": don["ma_don"], "erp_ma_don": erp_so, "trang_thai_giao": "delivering"}],
                adapter.trang_thai_giao,
                kho_don_pg.ghi_trang_thai_giao,
            )
            assert tk_keo["cap_nhat"] == 0
            await kho_don_pg.ghi_trang_thai_giao(don["order_id"], "delivered")
            await chay_mot_luot_doi_soat(adapter=adapter)

            async with pool.acquire() as conn:
                row_don = await conn.fetchrow(
                    """
                    SELECT trang_thai_giu_hang, trang_thai_van_chuyen, trang_thai_giao_hang,
                           trang_thai_thanh_toan, trang_thai_dong_bo
                    FROM orders
                    WHERE id = $1
                    """,
                    don["order_id"],
                )
            assert row_don["trang_thai_giu_hang"] == "da_xuat_kho"
            assert row_don["trang_thai_van_chuyen"] == "dang_giao"
            assert row_don["trang_thai_giao_hang"] == "delivering"
            assert row_don["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
            assert row_don["trang_thai_dong_bo"] == "da_dong_bo"

            # 2. Bảo toàn đối soát giao dịch đã commit trên ERPNext nhưng rớt kết nối trước khi cập nhật projection PG
            idem_reconcile = f"{WPB01_TAG}-reconcile-nhap"
            async with _FaultInjectionHttpProxy(
                drop_after_upstream_paths=("post_stock_entry_atomic",)
            ) as proxy_drop:
                async with _dung_adapter(goc=proxy_drop.base_url) as adapter_drop:
                    kq_timeout = await nhap_kho_nguyen_tu(
                        items=[{"item_code": sku_dn, "qty": 3}],
                        ly_do="Kiểm chứng đối soát sau mất phản hồi mạng",
                        idempotency_key=idem_reconcile,
                        nguoi_thuc_hien=nv_kho,
                        adapter=adapter_drop,
                    )
                    assert kq_timeout["ok"] is False
                    assert kq_timeout["trang_thai_giao_dich"] == "chua_ro_ket_qua"

            kq_doi_soat = await doi_soat_lenh_kho(
                idempotency_key=idem_reconcile,
                nguoi_thuc_hien=nv_kho,
                adapter=adapter,
            )
            assert kq_doi_soat["ok"] is True
            assert kq_doi_soat["trang_thai_giao_dich"] == "thanh_cong_xac_thuc"
            assert kq_doi_soat["stock_entry"]

    _chay(_kich_ban())

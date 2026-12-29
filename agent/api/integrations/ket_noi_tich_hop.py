"""
API màn "Kết nối & Tích hợp" và "Cấu hình AI cơ bản".

LUẬT CỦA CẢ TỆP
---------------
1. Không đường nào trả bí mật rõ. Trường bí mật chỉ ra bốn ký tự cuối (qua
   `cau_hinh_dong.liet_ke`), URL webhook vận chuyển chỉ ra `?token=···abcd`.
   Verify token Meta vẫn đi đường riêng sẵn có (`/api/channel-accounts/{id}/
   verify-token`, quyền `kenh.sua`) — không nhân bản ở đây.
   Bí mật ĐÃ LƯU thì không đường nào đọc lại được, kể cả "sao chép URL
   webhook": phiên quản trị bị chiếm mà đọc được token là kẻ ấy giả được
   webhook của hãng (đánh dấu đơn "hoàn về", cộng hàng vào kho) mà không để
   lại dấu — còn buộc phải ĐẶT LẠI thì webhook thật của hãng hỏng ngay và
   nhật ký có dòng `van_chuyen.cap_nhat_webhook`. Chỗ DUY NHẤT một token đi
   ra là đúng lượt `PUT /van-chuyen/webhook` với `sinh_moi`: token do máy chủ
   vừa sinh, chưa ai từng thấy, không trả thì không ai khai được cho hãng —
   cùng cách với mã dự phòng 2FA (`tai_khoan.py`): hiện MỘT lần, lúc sinh.
2. Xem cũng cần `cau_hinh.sua`, không chỉ sửa: chủ dự án chốt "chỉ quản trị
   viên mới xem hoặc đổi" cấu hình kết nối. Màn Cài đặt API cũ vẫn cho
   `cau_hinh.doc` xem trạng thái — hai màn hai mục đích.
3. "Kiểm tra kết nối" chạy bằng giá trị người vừa gõ đè lên giá trị đang
   lưu, KHÔNG lưu gì; chỉ khi lần kiểm chạy đúng bộ giá trị đang lưu thì
   kết quả mới được ghi làm trạng thái của dịch vụ.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from agent.core.tls import ngu_canh_tls
from agent import cau_hinh_dong, db
from agent import ket_noi_tich_hop as kn
from agent.api.administration.cai_dat_api import _che
from agent.api.integrations.channel_accounts import get_account_repository
from agent.channels import factory
from agent.channels.base import KHA_NANG, ChannelAdapter
from agent.config import Settings, settings
from agent.erp import nha_may as nha_may_erp
from agent.ai_agent import llm
from agent.security.xac_thuc import duoc_phep
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
from agent.omnichannel.accounts.accounts import Channel
from agent.shipping import ghn, ghtk

from agent.api.phu_thuoc import can_quyen

router = APIRouter(prefix="/api/ket-noi", tags=["ket-noi-tich-hop"])

DICH_VU_TICH_HOP = ("erpnext", "ghn", "ghtk")
DICH_VU_NEN_TANG = ("dia_chi_cong_khai", "ung_dung_meta", "ung_dung_zalo_oa")
_KENH_THEO_NEN_TANG: dict[str, tuple[str, ...]] = {
    "dia_chi_cong_khai": ("facebook", "instagram", "whatsapp", "zalo_oa", "webchat"),
    "ung_dung_meta": ("facebook", "instagram", "whatsapp"),
    "ung_dung_zalo_oa": ("zalo_oa",),
}


def _actor(user: dict) -> str:
    return str(user.get("ten_dang_nhap") or user.get("id") or "quan_tri")


# ------------------------------------------------------------------ kiểm

def _hh(khoa: str, ghi_de: dict[str, str]) -> str:
    v = (ghi_de.get(khoa) or "").strip()
    if v:
        if cau_hinh_dong.DANH_MUC[khoa].bi_mat and cau_hinh_dong.la_chuoi_che(v):
            raise HTTPException(422, f"{cau_hinh_dong.DANH_MUC[khoa].nhan}: không dùng chuỗi che bí mật")
        return v
    return cau_hinh_dong.lay(khoa)


def _kiem_url_ghi_de(khoa: str, gia_tri: str) -> str | None:
    """Kiểm URL trước khi gửi credential đi kiểm tra — chặn SSRF / rò khóa."""
    if not gia_tri:
        return None
    try:
        cau_hinh_dong.kiem_gia_tri(khoa, gia_tri)
    except cau_hinh_dong.KhoaKhongHopLe as exc:
        return str(exc)
    return None


def _loi_csdl_chua_ghi_de(cac_khoa: tuple[str, ...], ghi_de: dict[str, str]) -> str | None:
    """Nếu trường cần dùng không được người dùng nhập ghi đè mà lỗi đọc/giải mã CSDL, báo lỗi thay vì fallback .env."""
    for k in cac_khoa:
        if not k or (ghi_de.get(k) or "").strip():
            continue
        loi = cau_hinh_dong.loi_doc(k)
        if loi:
            return f"{cau_hinh_dong.DANH_MUC[k].nhan}: {loi}"
    return None


async def _kiem_erpnext(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    loi_csdl = _loi_csdl_chua_ghi_de(
        ("ERPNEXT_URL", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET"), ghi_de
    )
    if loi_csdl:
        return False, loi_csdl, 0
    goc = _hh("ERPNEXT_URL", ghi_de).rstrip("/")
    khoa, bi_mat = _hh("ERPNEXT_API_KEY", ghi_de), _hh("ERPNEXT_API_SECRET", ghi_de)
    if not (goc and khoa and bi_mat):
        return False, "Thiếu URL, API Key hoặc API Secret", 0
    loi_url = _kiem_url_ghi_de("ERPNEXT_URL", goc)
    if loi_url:
        return False, loi_url, 0
    t0 = time.perf_counter()
    try:
        # Lời gọi CHỈ ĐỌC rẻ nhất cần xác thực. Tự gọi thay vì
        # `NguonErpNext.suc_khoe()` vì hàm ấy nuốt mã HTTP thành True/False —
        # người vận hành cần biết 401 (sai khoá) khác 404 (sai URL).
        async with httpx.AsyncClient(verify=ngu_canh_tls(), base_url=goc, timeout=10.0) as c:
            r = await c.get("/api/method/frappe.auth.get_logged_user",
                            headers={"Authorization": f"token {khoa}:{bi_mat}"})
    except httpx.HTTPError as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return False, _che(f"Không tới được ERPNext: {type(exc).__name__}: {exc}"[:200],
                           khoa, bi_mat), ms
    ms = int((time.perf_counter() - t0) * 1000)
    if r.status_code == 200:
        return True, f"ERPNext xác thực được · {ms}ms", ms
    if r.status_code in (401, 403):
        return False, f"ERPNext từ chối khoá (HTTP {r.status_code}) — kiểm API Key/Secret", ms
    return False, f"ERPNext trả HTTP {r.status_code} — kiểm lại URL", ms


async def _kiem_mo_hinh_ai(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Khoá và MODEL_CHAT của nhà cung cấp mô hình đang chọn."""
    loi_p = _loi_csdl_chua_ghi_de(("LLM_PROVIDER",), ghi_de)
    if loi_p:
        return False, loi_p, 0
    p = (_hh("LLM_PROVIDER", ghi_de) or "gemini").strip().lower()
    khoa_ten = kn.KHOA_THEO_NHA_CUNG_CAP.get(p)
    khoa_kiem = tuple(
        k for k in ("MODEL_CHAT", khoa_ten, "OPENAI_BASE_URL" if p == "openai" else None)
        if k
    )
    loi_csdl = _loi_csdl_chua_ghi_de(khoa_kiem, ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    khoa = _hh(khoa_ten, ghi_de) if khoa_ten else ""
    them: dict[str, Any] = {}
    if p == "openai":
        base_url = _hh("OPENAI_BASE_URL", ghi_de)
        loi_url = _kiem_url_ghi_de("OPENAI_BASE_URL", base_url)
        if loi_url:
            return False, loi_url, 0
        them["base_url"] = base_url
    # Kiểm bằng MODEL_CHAT — model khách thật sự gặp. Kiểm bằng model rẻ
    # thì xanh cả khi MODEL_CHAT là model của nhà cung cấp khác.
    ok, ct, ms = await llm.kiem_khoa(provider_name=p, api_key=khoa,
                                     model=_hh("MODEL_CHAT", ghi_de), **them)
    return ok, _che(ct, khoa), ms


async def _kiem_ghn(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Token và ShopId của GHN."""
    loi_csdl = _loi_csdl_chua_ghi_de(("GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"), ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    token = _hh("GHN_TOKEN", ghi_de)
    api_url = _hh("GHN_API_URL", ghi_de)
    if ghi_de.get("GHN_API_URL"):
        loi_url = _kiem_url_ghi_de("GHN_API_URL", api_url)
        if loi_url:
            return False, loi_url, 0
    ok, ct, ms = await ghn.kiem_ket_noi(
        token=token, shop_id=_hh("GHN_SHOP_ID", ghi_de), api_url=api_url or None,
    )
    return ok, _che(ct, token), ms


async def _kiem_ghtk(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Token và mã đối tác của GHTK."""
    loi_csdl = _loi_csdl_chua_ghi_de(("GHTK_API_URL", "GHTK_TOKEN", "GHTK_MA_DOI_TAC"), ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    token = _hh("GHTK_TOKEN", ghi_de)
    api_url = _hh("GHTK_API_URL", ghi_de)
    if ghi_de.get("GHTK_API_URL"):
        loi_url = _kiem_url_ghi_de("GHTK_API_URL", api_url)
        if loi_url:
            return False, loi_url, 0
    ok, ct, ms = await ghtk.kiem_ket_noi(
        token=token, ma_doi_tac=_hh("GHTK_MA_DOI_TAC", ghi_de), api_url=api_url or None,
    )
    return ok, _che(ct, token), ms


def _kiem_dia_chi_cong_khai(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Chỉ kiểm ĐỊNH DẠNG, và nói rõ là chưa kiểm truy cập được từ Internet."""
    loi_csdl = _loi_csdl_chua_ghi_de(("PUBLIC_BASE_URL",), ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    url = _hh("PUBLIC_BASE_URL", ghi_de)
    if not url:
        return False, "Chưa nhập Địa chỉ HTTPS công khai (PUBLIC_BASE_URL)", 0
    loi_url = _kiem_url_ghi_de("PUBLIC_BASE_URL", url)
    if loi_url:
        return False, loi_url, 0
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    dg = skk.danh_gia_dia_chi_cong_khai(url)
    if dg.muc == skk.VANG:
        return (
            True,
            "Định dạng HTTPS hợp lệ (tên miền tunnel tạm — đổi khi khởi động lại). "
                "Lưu ý: đây chỉ là kiểm tra định dạng, chưa xác minh máy chủ truy cập được từ Internet.",
            0,
        )
    return (
        True,
        "Định dạng HTTPS và ràng buộc an toàn hợp lệ. "
            "Lưu ý: đây chỉ là kiểm tra định dạng, chưa phải bằng chứng máy chủ đã truy cập được từ Internet.",
        0,
    )


# App ID của Meta và của Zalo đều là một dãy CHỮ SỐ (Meta 15–16 số, Zalo tới 19
# số). `cau_hinh_dong.kiem_gia_tri` nhận mọi chuỗi chữ-số-gạch, nên gõ bừa rồi
# bấm Lưu là màn hình báo đã lưu và mở nút đăng nhập — tới lúc đăng nhập mới vỡ,
# ở một trang của Facebook/Zalo không nói gì về App ID (bấm thật 25.12.2026).
# Khoảng 5–25 số: đủ rộng để không chặn nhầm ứng dụng thật, đủ hẹp để chặn rác.
_KHOA_APP_ID = frozenset({"META_APP_ID", "ZALO_OA_APP_ID"})
_HINH_DANG_APP_ID = re.compile(r"^[0-9]{5,25}$")
# Dịch vụ mà phép "kiểm tra" KHÔNG hỏi nền tảng câu nào — chỉ xem hình dạng.
# Giao diện đọc cờ này để khỏi vẽ dấu ✓ cho một thứ chưa ai xác nhận.
_CHI_KIEM_HINH_DANG = frozenset({"dia_chi_cong_khai", "ung_dung_zalo_oa"})


def _loi_app_id(khoa: str, gia_tri: str) -> str | None:
    """Vì sao `gia_tri` không thể là App ID; None khi dùng được hoặc khoá khác."""
    if khoa not in _KHOA_APP_ID or _HINH_DANG_APP_ID.match((gia_tri or "").strip()):
        return None
    # KHÔNG chép giá trị vào câu lỗi: người ta hay dán nhầm Secret vào ô App ID,
    # và câu lỗi đi vào toast, ảnh chụp màn hình, nhật ký.
    ten = "Meta App ID" if khoa == "META_APP_ID" else "Zalo OA App ID"
    noi = ("Meta App Dashboard → App settings → Basic" if khoa == "META_APP_ID"
           else "developers.zalo.me → ứng dụng → Thông tin ứng dụng")
    return (f"{ten} phải là một dãy chữ số (5–25 số), không có chữ hay dấu cách. "
            f"Chép lại ở {noi}.")


async def _kiem_ung_dung_meta(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """App ID và App Secret, hỏi thẳng Graph API bằng một lời gọi chỉ đọc."""
    loi_csdl = _loi_csdl_chua_ghi_de(("META_APP_ID", "META_APP_SECRET"), ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    app_id = _hh("META_APP_ID", ghi_de) or settings.messenger_app_id
    app_secret = _hh("META_APP_SECRET", ghi_de) or settings.messenger_app_secret
    if not app_id or not app_secret:
        return False, "Thiếu Meta App ID hoặc Meta App Secret", 0
    for khoa_k, gt_k in (("META_APP_ID", app_id), ("META_APP_SECRET", app_secret)):
        loi_k = _kiem_url_ghi_de(khoa_k, gt_k) or _loi_app_id(khoa_k, gt_k)
        if loi_k:
            return False, loi_k, 0
    t0 = time.perf_counter()
    try:
        # Gọi CHỈ ĐỌC tới đúng Graph API chính thức của Meta (không gửi tới
        # URL tuỳ ý, không đăng ký webhook hay sửa cấu hình phía Meta).
        async with httpx.AsyncClient(verify=ngu_canh_tls(), base_url=settings.graph_base, timeout=10.0) as c:
            r = await c.get(
                f"/{app_id}",
                params={"fields": "id,name"},
                headers={"Authorization": f"Bearer {app_id}|{app_secret}"},
            )
    except httpx.HTTPError as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return False, _che(f"Không kết nối được tới Meta Graph API: {type(exc).__name__}", app_secret), ms
    ms = int((time.perf_counter() - t0) * 1000)
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {}
    if r.status_code == 200 and isinstance(data, dict) and str(data.get("id") or "") == app_id:
        ten_app = str(data.get("name") or app_id)[:80]
        return (
            True,
            f"Meta xác nhận ứng dụng «{ten_app}» (chỉ đọc · {ms}ms). "
                "Cần kết nối Trang thực tế qua OAuth để nhận/gửi tin.",
            ms,
        )
    loi_meta = ""
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        loi_meta = str(data["error"].get("message") or "")[:160]
    chi_tiet = f"Meta từ chối thông tin ứng dụng (HTTP {r.status_code})" + (
        f": {loi_meta}" if loi_meta else ""
    )
    return False, _che(chi_tiet, app_secret), ms


def _kiem_ung_dung_zalo_oa(ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Zalo không có phép kiểm Secret Key trước OAuth, nên chỉ kiểm đủ và đúng dạng."""
    loi_csdl = _loi_csdl_chua_ghi_de(("ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY"), ghi_de)
    if loi_csdl:
        return False, loi_csdl, 0
    app_id = _hh("ZALO_OA_APP_ID", ghi_de)
    secret = _hh("ZALO_OA_SECRET_KEY", ghi_de)
    if not app_id or not secret:
        return False, "Thiếu Zalo OA App ID hoặc Zalo OA Secret Key", 0
    for khoa_k, gt_k in (("ZALO_OA_APP_ID", app_id), ("ZALO_OA_SECRET_KEY", secret)):
        loi_k = _kiem_url_ghi_de(khoa_k, gt_k) or _loi_app_id(khoa_k, gt_k)
        if loi_k:
            return False, loi_k, 0
    # KHÔNG có chữ "hợp lệ": chưa hỏi Zalo câu nào. Bản trước in "✓ … hợp lệ"
    # cho cả hai ô gõ bừa — xanh giả đúng nghĩa (bấm thật 25.12.2026).
    return (
        True,
        "Đã nhập đủ App ID và Secret Key — nhưng CHƯA xác minh với Zalo. "
            "Zalo OA chưa hỗ trợ xác minh Secret Key trước khi OAuth: sai hay đúng chỉ biết "
            "khi bấm + Thêm tài khoản → Zalo OA và cấp quyền.",
        0,
    )


async def kiem_dich_vu(ma: str, ghi_de: dict[str, str]) -> tuple[bool, str, int]:
    """Một lần kiểm THẬT (chỉ đọc) tới dịch vụ. Test vá hàm này, không gọi mạng."""
    if ma == "ai":
        return await _kiem_mo_hinh_ai(ghi_de)
    if ma == "erpnext":
        return await _kiem_erpnext(ghi_de)
    if ma == "ghn":
        return await _kiem_ghn(ghi_de)
    if ma == "ghtk":
        return await _kiem_ghtk(ghi_de)
    if ma == "dia_chi_cong_khai":
        return _kiem_dia_chi_cong_khai(ghi_de)
    if ma == "ung_dung_meta":
        return await _kiem_ung_dung_meta(ghi_de)
    if ma == "ung_dung_zalo_oa":
        return _kiem_ung_dung_zalo_oa(ghi_de)
    raise HTTPException(422, f"dịch vụ {ma!r} không có phép kiểm kết nối")


# ------------------------------------------------------------------ thẻ dịch vụ

_NHAN_ERP = {
    "tep": "Dữ liệu nội bộ",
    "erpnext": "ERPNext",
    "odoo": "Odoo",
}
_NHAN_VAN_CHUYEN = {
    "none": "Không sử dụng dịch vụ vận chuyển",
    "mock": "Không sử dụng dịch vụ vận chuyển",
    "ghn": "Giao Hàng Nhanh (GHN)",
    "ghtk": "Giao Hàng Tiết Kiệm (GHTK)",
}
_URL_PRODUCTION_VAN_CHUYEN: dict[str, str] = {
    "ghn": cau_hinh_dong.GHN_API_URL_PRODUCTION,
    "ghtk": cau_hinh_dong.GHTK_API_URL_PRODUCTION,
}
_KHOA_URL_VAN_CHUYEN: dict[str, str] = {
    "ghn": "GHN_API_URL",
    "ghtk": "GHTK_API_URL",
}
_KHOA_AN_VAN_HANH: dict[str, frozenset[str]] = {
    "ghn": frozenset({"GHN_API_URL"}),
    "ghtk": frozenset({"GHTK_API_URL"}),
}
_KHOA_DINH_DANH_VAN_CHUYEN: dict[str, frozenset[str]] = {
    "ghn": frozenset({"GHN_API_URL", "GHN_SHOP_ID"}),
    "ghtk": frozenset({"GHTK_API_URL", "GHTK_MA_DOI_TAC"}),
}
_KHOA_TOKEN_VAN_CHUYEN: dict[str, str] = {
    "ghn": "GHN_TOKEN",
    "ghtk": "GHTK_TOKEN",
}
_KHOA_BAT_BUOC_VAN_CHUYEN: dict[str, frozenset[str]] = {
    "ghn": frozenset({"GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"}),
    "ghtk": frozenset({"GHTK_API_URL", "GHTK_TOKEN"}),
}


def _moi_truong_dich_vu(ma: str) -> dict[str, str] | None:
    """Xác định môi trường sandbox/production CHỈ khi có căn cứ từ URL chính thức của hãng.

    Không suy diễn môi trường cho ERPNext (máy chủ tự host) hoặc URL proxy lạ.
    """
    from agent.shipping import service as shipping_service

    mt = shipping_service.moi_truong_hang(ma)
    if mt == "sandbox":
        return {"ma": "sandbox", "nhan": "Thử nghiệm (Sandbox)"}
    if mt == "production":
        return {"ma": "production", "nhan": "Thực tế (Production)"}
    return None


def _la_adapter_erpnext() -> bool:
    """Chế độ adapter (`ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`)? Cấu hình vô nghĩa coi là không.

    Màn Kết nối không phải nơi báo lỗi cấu hình đích đẩy — chốt khởi động và
    mục «Kho / ERP» của Sức khoẻ làm việc đó; ở đây ném là cả màn trả 500.
    """
    try:
        return nha_may_erp.la_adapter_erpnext()
    except ValueError:
        return False


def _che_do_van_hanh() -> dict[str, Any]:
    """Chế độ vận hành hiện hành: ERP từ `.env` (KN-05.2), vận chuyển động từ CSDL/`.env` (KN-05.1)."""
    from agent.shipping import service as shipping_service

    erp_ma = (settings.erp_loai or "tep").strip().lower()
    vc_goc = shipping_service.hang_van_chuyen_hien_hanh()
    vc_dung = shipping_service.hang_van_chuyen_dang_su_dung()
    vc_ma = vc_dung or "none"
    la_adapter = _la_adapter_erpnext()
    return {
        "erp": {
            # `ma` vẫn là NGUỒN ĐỌC (ERP_LOAI): giá/tồn đọc từ đâu. Đích đẩy
            # là câu hỏi khác, nằm ở `dich_day_don`.
            "ma": erp_ma,
            "nhan": (
                nha_may_erp.NHAN_CHE_DO["adapter_erpnext"] if la_adapter
                else _NHAN_ERP.get(erp_ma, f"Khác ({erp_ma})")
            ),
            "ghi_don": settings.erp_ghi_don,
            "dich_day_don": "erpnext" if la_adapter else "",
        },
        "van_chuyen": {
            "ma": vc_ma,
            "ma_goc": vc_goc,
            "nhan": _NHAN_VAN_CHUYEN.get(vc_ma, f"Khác ({vc_ma})"),
            "dang_dung": vc_dung is not None,
            "nguon": cau_hinh_dong.nguon("SHIPPING_PROVIDER"),
            "loi_csdl": cau_hinh_dong.loi_doc("SHIPPING_PROVIDER"),
            "la_mo_phong": vc_goc == "mock",
            "cho_chon_hang_theo_don": False,
            "moi_truong": _moi_truong_dich_vu(vc_dung) if vc_dung else None,
        },
    }


def _trang_thai_ket_noi(
    tt: str,
    kiem_ck: dict[str, Any] | None,
    *,
    co_loi_csdl: bool = False,
    ma: str = "",
) -> dict[str, Any]:
    """Phân tách lỗi đọc/giải mã CSDL, mức cấu hình/kiểm tra và kết nối tài khoản thực tế."""
    if co_loi_csdl:
        return {"ma": "loi", "nhan": "Lỗi đọc/giải mã CSDL", "can_kiem_tra_lai": False}
    if ma == "dia_chi_cong_khai":
        if tt == kn.CHUA_CAU_HINH:
            return {"ma": tt, "nhan": "Chưa cấu hình HTTPS", "can_kiem_tra_lai": False}
        if tt == kn.THANH_CONG:
            return {"ma": tt, "nhan": "Định dạng hợp lệ", "can_kiem_tra_lai": False}
        if tt == kn.LOI:
            return {"ma": tt, "nhan": "Định dạng không hợp lệ", "can_kiem_tra_lai": False}
        if kiem_ck is not None and not kiem_ck.get("con_hieu_luc"):
            return {"ma": "can_kiem_tra_lai", "nhan": "Cần kiểm tra lại", "can_kiem_tra_lai": True}
        return {"ma": tt, "nhan": "Đã nhập — chưa kiểm tra", "can_kiem_tra_lai": False}
    if ma == "ung_dung_meta":
        if tt == kn.CHUA_CAU_HINH:
            return {"ma": tt, "nhan": "Chưa cấu hình", "can_kiem_tra_lai": False}
        if tt == kn.THANH_CONG:
            return {"ma": tt, "nhan": "Ứng dụng hợp lệ", "can_kiem_tra_lai": False}
        if tt == kn.LOI:
            return {"ma": tt, "nhan": "Kiểm tra thất bại", "can_kiem_tra_lai": False}
        if kiem_ck is not None and not kiem_ck.get("con_hieu_luc"):
            return {"ma": "can_kiem_tra_lai", "nhan": "Cần kiểm tra lại", "can_kiem_tra_lai": True}
        return {"ma": tt, "nhan": "Đã cấu hình — chưa kiểm tra", "can_kiem_tra_lai": False}
    if ma == "ung_dung_zalo_oa":
        if tt == kn.CHUA_CAU_HINH:
            return {"ma": tt, "nhan": "Chưa cấu hình", "can_kiem_tra_lai": False}
        if tt == kn.LOI:
            return {"ma": tt, "nhan": "Cấu hình không hợp lệ", "can_kiem_tra_lai": False}
        # Zalo OA chưa hỗ trợ xác minh Secret Key trước khi OAuth — KHÔNG bao giờ báo "Kết nối thành công".
        return {
            "ma": kn.CHUA_KIEM_TRA,
            "nhan": "Đã cấu hình — chờ kết nối OAuth",
            "can_kiem_tra_lai": False,
        }
    if tt == kn.CHUA_KIEM_TRA and kiem_ck is not None and not kiem_ck.get("con_hieu_luc"):
        return {
            "ma": "can_kiem_tra_lai",
            "nhan": "Cần kiểm tra lại",
            "can_kiem_tra_lai": True,
        }
    nhan = "Kết nối thất bại" if tt == kn.LOI else kn.NHAN_TRANG_THAI.get(tt, "")
    return {"ma": tt, "nhan": nhan, "can_kiem_tra_lai": False}


def _trang_thai_su_dung(
    ma: str,
    *,
    tt: str = "",
    loi_csdl: list[str] | None = None,
    thieu_ds: list[str] | None = None,
) -> dict[str, Any] | None:
    """Trạng thái được chọn sử dụng trong nghiệp vụ — ĐỘC LẬP với kết quả kiểm tra kết nối."""
    if ma == "erpnext":
        erp_ma = (settings.erp_loai or "tep").strip().lower()
        if erp_ma == "erpnext":
            ghi_don = (
                "đẩy đơn sang ERPNext đang BẬT"
                if settings.erp_ghi_don
                else "đẩy đơn sang ERPNext đang tắt trong .env"
            )
            return {
                "ma": "dang_su_dung",
                "nhan": "Được chọn sử dụng",
                "dang_dung": True,
                "giai_thich": f"ERP_LOAI đang là 'erpnext' — dùng làm nguồn giá, tồn kho và danh mục ({ghi_don}).",
            }
        if _la_adapter_erpnext():
            ghi_don = (
                "đẩy đơn đang BẬT" if settings.erp_ghi_don
                else "đẩy đơn đang TẠM DỪNG (ERP_GHI_DON tắt)"
            )
            return {
                "ma": "dang_su_dung",
                "nhan": "Được chọn sử dụng",
                "dang_dung": True,
                "giai_thich": (
                    "ERP_DICH_DAY_DON đang là 'erpnext' — ERPNext nhận đơn đã chốt, mã vận đơn "
                    f"và lệnh ẩn danh khách ({ghi_don}). Giá, tồn kho và danh mục vẫn đọc từ "
                    "kho của hệ thống."
                ),
            }
        return {
            "ma": "khong_su_dung",
            "nhan": "Không được chọn",
            "dang_dung": False,
            "giai_thich": (
                f"ERP_LOAI đang là '{erp_ma}' ({_NHAN_ERP.get(erp_ma, erp_ma)}). "
                "ERPNext chưa được chọn làm nguồn dữ liệu ERP."
            ),
        }
    if ma in ("ghn", "ghtk"):
        from agent.shipping import service as shipping_service

        vc_dung = shipping_service.hang_van_chuyen_dang_su_dung()
        dang_dung = vc_dung == ma
        mt = _moi_truong_dich_vu(ma)
        la_prod = mt is not None and mt["ma"] == "production"
        ly_do_chua: str | None = None
        if loi_csdl:
            ly_do_chua = loi_csdl[0]
        elif thieu_ds:
            ly_do_chua = f"Còn thiếu thông tin kết nối: {', '.join(thieu_ds)}."
        elif not la_prod:
            ly_do_chua = (
                "Cấu hình hiện đang trỏ môi trường thử nghiệm (Sandbox/Staging). "
                "Cần lưu cấu hình Production và kiểm tra kết nối thành công trước khi kích hoạt."
            )
        elif tt != kn.THANH_CONG:
            ly_do_chua = (
                "Cần bấm Kiểm tra kết nối thành công với cấu hình Production hiện hành trước khi sử dụng."
            )
        co_the_su_dung = ly_do_chua is None
        return {
            "ma": "dang_su_dung" if dang_dung else "khong_su_dung",
            "nhan": "Đang sử dụng" if dang_dung else "Không sử dụng",
            "dang_dung": dang_dung,
            "cho_chon_theo_don": False,
            "co_the_su_dung": co_the_su_dung,
            "ly_do_chua_duoc_su_dung": ly_do_chua,
            "can_chuyen_production": not la_prod,
            "endpoint_production": _URL_PRODUCTION_VAN_CHUYEN[ma],
            "giai_thich": (
                f"Đang sử dụng {ma.upper()} để tạo vận đơn mới (môi trường Production)."
                if dang_dung
                else (
                    f"{ma.upper()} hiện không được sử dụng để tạo vận đơn mới "
                    f"(hệ thống đang chọn: {_NHAN_VAN_CHUYEN.get(vc_dung or 'none', 'Không sử dụng')})."
                )
            ),
        }
    return None


def _ghi_chu(ma: str, *, tt: str = "", loi_csdl: list[str] | None = None) -> list[str]:
    """Điều người vận hành phải biết mà ô nhập không nói ra."""
    ra: list[str] = list(loi_csdl or [])
    if ma == "erpnext":
        erp_ma = (settings.erp_loai or "tep").strip().lower()
        if _la_adapter_erpnext():
            ra.append("Chế độ «ERPNext nhận đơn — kho của hệ thống là chính»: mỗi mã hàng phải có "
                      "sẵn một Item bên ERPNext với item_code TRÙNG mã hàng (hệ thống không tự đẩy "
                      "sản phẩm, giá hay tồn kho sang). Thiếu Item thì ERPNext từ chối đơn — đơn bên "
                      "này vẫn nguyên và chờ «Đẩy lại».")
            if tt in (kn.LOI, kn.CHUA_CAU_HINH):
                ra.append("ERPNext đang được chọn để nhận đơn nhưng kết nối hiện chưa sẵn sàng — đơn "
                          "vẫn chốt bình thường và nằm trong hàng chờ đẩy cho tới khi nối được.")
        elif erp_ma != "erpnext":
            ra.append(f"ERP_LOAI trong .env đang là '{settings.erp_loai}': kết nối lưu và kiểm "
                      "được, nhưng hệ thống CHƯA dùng ERPNext làm nguồn dữ liệu ERP. Bật ERPNext "
                      "theo docs/deployment/van-hanh.md rồi khởi động lại.")
        elif tt in (kn.LOI, kn.CHUA_CAU_HINH):
            ra.append("ERPNext đang được chọn làm nguồn dữ liệu ERP nhưng kết nối hiện chưa sẵn sàng "
                      "— cần kiểm tra lại thông tin kết nối để tránh gián đoạn tra giá/tồn kho.")
    if ma in ("ghn", "ghtk"):
        from agent.shipping import service as shipping_service

        vc_dung = shipping_service.hang_van_chuyen_dang_su_dung()
        mt = _moi_truong_dich_vu(ma)
        if vc_dung == ma and tt in (kn.LOI, kn.CHUA_CAU_HINH):
            ra.append(f"{ma.upper()} đang được sử dụng nhưng kết nối hiện chưa sẵn sàng "
                      "— cần kiểm tra lại thông tin kết nối (hệ thống không tự chuyển sang hãng khác).")
        if mt and mt["ma"] == "sandbox":
            ra.append(
                f"Cấu hình cũ đang trỏ môi trường thử nghiệm (Sandbox/Staging) nên chưa thể kích hoạt vận hành. "
                f"Nhập thông tin Production, bấm Lưu cấu hình Production và Kiểm tra kết nối thành công "
                f"với máy chủ chính thức ({urlsplit(_URL_PRODUCTION_VAN_CHUYEN[ma]).hostname}) trước khi bấm Sử dụng."
            )
        elif mt is None:
            ra.append(
                f"Máy chủ API hiện tại không khớp endpoint Production chính thức "
                f"({urlsplit(_URL_PRODUCTION_VAN_CHUYEN[ma]).hostname}) — hãy lưu cấu hình Production và kiểm tra lại."
            )
    if ma == "dia_chi_cong_khai":
        u = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip()
        if u and not u.lower().startswith("https://"):
            ra.append("Địa chỉ hiện hành chưa dùng HTTPS — Meta và Zalo OA chỉ chấp nhận callback và webhook HTTPS.")
        elif u and (urlsplit(u).hostname or "").lower().endswith("trycloudflare.com"):
            ra.append("Đang dùng tên miền tunnel tạm (trycloudflare.com) — mỗi lần khởi động lại tunnel sẽ đổi tên miền và cần cập nhật lại trên Meta/Zalo.")
    if ma == "ung_dung_meta":
        if not cau_hinh_dong.lay("META_APP_ID") and settings.messenger_app_id:
            ra.append("Đang dùng dự phòng MESSENGER_APP_ID trong .env. Nên nhập trực tiếp Meta App ID tại đây.")
    if ma in kn.DICH_VU and ma not in ("thong_bao_ai", *DICH_VU_NEN_TANG):
        ra.append("Đổi khoá/URL có hiệu lực ngay, không cần khởi động lại.")
    return ra


def _url_nen_tang(ma: str) -> list[dict[str, Any]]:
    """Địa chỉ OAuth Callback & Webhook sinh động từ PUBLIC_BASE_URL hiện hành."""
    goc = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    co_https = goc.lower().startswith("https://")
    goc_hien = goc if co_https else "<chưa có Địa chỉ HTTPS công khai>"
    from agent.omnichannel.accounts import cong_nen_tang

    nhom = {"ung_dung_meta": "meta", "ung_dung_zalo_oa": "zalo-oa"}.get(ma)
    if nhom and cong_nen_tang.dung_cho(nhom):
        # Ứng dụng dùng chung: callback và webhook là của cổng nền tảng, đã khai
        # sẵn. Không có địa chỉ nào để chủ cửa hàng chép đi đâu cả.
        return [{
            "nhan": "Callback & Webhook",
            "url": "Do nhà cung cấp dịch vụ quản lý",
            "chep_duoc": False,
            "ghi_chu": "Cửa hàng đang dùng ứng dụng của nhà cung cấp dịch vụ — không cần khai địa chỉ "
                       "nào. Nhập App ID riêng ở đây nếu muốn chuyển sang ứng dụng của chính cửa hàng.",
        }]
    if ma == "ung_dung_meta":
        return [
            {
                "nhan": "OAuth Callback URL",
                "url": f"{goc_hien}/api/connect/meta/callback",
                "chep_duoc": co_https,
                "ghi_chu": "Dán vào Meta App Dashboard → Facebook Login → Valid OAuth Redirect URIs.",
            },
            {
                "nhan": "Webhook URL",
                "url": f"{goc_hien}/webhook/native/meta",
                "chep_duoc": co_https,
                "ghi_chu": "Meta dùng một URL chung cho mọi Trang của ứng dụng; Verify Token xem ở chi tiết từng Trang sau khi kết nối.",
            },
        ]
    if ma == "ung_dung_zalo_oa":
        return [
            {
                "nhan": "OAuth Callback URL",
                "url": f"{goc_hien}/api/connect/zalo-oa/callback",
                "chep_duoc": co_https,
                "ghi_chu": "Dán vào Zalo Developers → Ứng dụng → Official Account → Đường dẫn Callback.",
            },
            {
                "nhan": "Mẫu Webhook URL (theo từng OA)",
                "url": f"{goc_hien}/webhook/native/zalo-oa/{{account_id}}",
                "chep_duoc": False,
                "ghi_chu": "Mỗi OA có một URL webhook riêng theo account_id — xem địa chỉ đầy đủ sau khi kết nối OA hoặc trong Chi tiết tài khoản.",
            },
        ]
    return []


def _dem_tai_khoan_tu_plugin(kenh_ds: list[dict[str, Any]], ma: str) -> dict[str, int]:
    """Đếm tài khoản kênh thực tế gắn với nhóm cấu hình nền tảng (0 truy vấn thêm)."""
    ds_kenh = set(_KENH_THEO_NEN_TANG.get(ma, ()))
    tong = 0
    dang_bat = 0
    hoat_dong = 0
    for p in kenh_ds:
        if p.get("ma") not in ds_kenh or p.get("ke_thua"):
            continue
        for tk in p.get("tai_khoan") or []:
            tong += 1
            if tk.get("status") != "disabled":
                dang_bat += 1
            if tk.get("status") == "active":
                hoat_dong += 1
    return {"tong": tong, "dang_bat": dang_bat, "hoat_dong": hoat_dong}


async def _dem_tai_khoan_nen_tang_csdl(ma: str) -> tuple[int, int]:
    """Đếm `(dang_bat, tong)` tài khoản native liên quan trong PostgreSQL để kiểm soát tác động."""
    ds_kenh = list(_KENH_THEO_NEN_TANG.get(ma, ()))
    if not ds_kenh or getattr(db, "_pool", None) is None:
        return 0, 0
    row = await db.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE status <> 'disabled') AS dang_bat,
            COUNT(*) AS tong
        FROM channel_accounts
        WHERE channel = ANY($1) AND COALESCE(is_legacy, FALSE) = FALSE
        """,
        ds_kenh,
    )
    if not row:
        return 0, 0
    return int(row.get("dang_bat") or 0), int(row.get("tong") or 0)


async def _kiem_tac_dong_nen_tang(
    ma: str,
    thay_doi: dict[str, str],
    *,
    la_xoa: bool = False,
    xac_nhan: bool = False,
) -> str:
    """
    Kiểm soát thay đổi cấu hình nền tảng (KN-02.2 mục 5):
    - Thiết lập lần đầu: cho lưu ngay.
    - Đổi App ID sang ứng dụng khác khi còn tài khoản đang bật: CHẶN (409) vì
      không thể bảo toàn xác thực/định danh của tài khoản thuộc ứng dụng cũ.
    - Đổi App Secret / Secret Key hoặc PUBLIC_BASE_URL khi có tài khoản đang bật:
      yêu cầu xác nhận tường minh (`xac_nhan_anh_huong=True`).
    """
    if ma not in DICH_VU_NEN_TANG or not thay_doi:
        return "khong_ap_dung"

    dang_bat, tong = await _dem_tai_khoan_nen_tang_csdl(ma)

    if ma in ("ung_dung_meta", "ung_dung_zalo_oa"):
        khoa_id = "META_APP_ID" if ma == "ung_dung_meta" else "ZALO_OA_APP_ID"
        khoa_sec = "META_APP_SECRET" if ma == "ung_dung_meta" else "ZALO_OA_SECRET_KEY"
        ten_nt = "Meta (Facebook/Instagram/WhatsApp)" if ma == "ung_dung_meta" else "Zalo OA"

        if khoa_id in thay_doi:
            cu_id = cau_hinh_dong.lay(khoa_id) or (
                settings.messenger_app_id if ma == "ung_dung_meta" else ""
            )
            moi_id = (
                (cau_hinh_dong._tu_env(khoa_id) or (
                    settings.messenger_app_id if ma == "ung_dung_meta" else ""
                ))
                if la_xoa
                else thay_doi[khoa_id]
            )
            if cu_id and moi_id != cu_id:
                if dang_bat > 0:
                    raise HTTPException(
                        409,
                        {
                            "ma_loi": "chan_doi_app_id",
                            "loai_thay_doi": "doi_app_id",
                            "so_tai_khoan_anh_huong": dang_bat,
                            "thong_diep": (
                                f"Không thể thay đổi {khoa_id} khi còn {dang_bat} tài khoản {ten_nt} "
                                "đang bật thuộc ứng dụng hiện tại. Token, đăng ký webhook ứng dụng và "
                                "định danh khách hàng gắn chặt với App ID cũ; hệ thống chưa hỗ trợ nhiều "
                                "ứng dụng song song và không tự xóa tài khoản hay chuyển dữ liệu. Hãy tạm "
                                "ngắt các tài khoản hiện có trước khi đổi App ID, sau đó kết nối lại "
                                "(lịch sử hội thoại vẫn được giữ nguyên)."
                            ),
                        },
                    )
                if tong > 0 and not xac_nhan:
                    raise HTTPException(
                        409,
                        {
                            "ma_loi": "can_xac_nhan_anh_huong",
                            "loai_thay_doi": "doi_app_id",
                            "so_tai_khoan_anh_huong": tong,
                            "thong_diep": (
                                f"Đang đổi {khoa_id} sang ứng dụng khác. Hệ thống còn {tong} tài khoản "
                                f"{ten_nt} đang tạm ngắt thuộc ứng dụng cũ — các tài khoản này sẽ không "
                                "tự chuyển sang ứng dụng mới và cần kết nối lại nếu bật lại. Lịch sử hội "
                                "thoại được giữ nguyên. Xác nhận tiếp tục?"
                            ),
                        },
                    )
                return "doi_app_id"

        if khoa_sec in thay_doi:
            cu_sec = cau_hinh_dong.lay(khoa_sec) or (
                settings.messenger_app_secret if ma == "ung_dung_meta" else ""
            )
            if cu_sec and dang_bat > 0 and not xac_nhan:
                raise HTTPException(
                    409,
                    {
                        "ma_loi": "can_xac_nhan_anh_huong",
                        "loai_thay_doi": "doi_bi_mat_ung_dung",
                        "so_tai_khoan_anh_huong": dang_bat,
                        "thong_diep": (
                            f"Đang thay đổi {khoa_sec} khi có {dang_bat} tài khoản {ten_nt} đang bật. "
                            "Credential riêng của từng tài khoản hiện có KHÔNG bị tự động ghi đè; nếu bạn "
                            "vừa xoay vòng bí mật trên nền tảng, các tài khoản hiện có cần kết nối lại "
                            "qua OAuth để tiếp tục nhận webhook và làm mới token. Xác nhận tiếp tục?"
                        ),
                    },
                )
            return "doi_bi_mat_ung_dung" if cu_sec else "thiet_lap_lan_dau"

    if ma == "dia_chi_cong_khai" and "PUBLIC_BASE_URL" in thay_doi:
        cu_url = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        moi_url = (
            (cau_hinh_dong._tu_env("PUBLIC_BASE_URL") or "").strip().rstrip("/")
            if la_xoa
            else thay_doi["PUBLIC_BASE_URL"].strip().rstrip("/")
        )
        if cu_url.lower().startswith("https://") and moi_url != cu_url:
            if dang_bat > 0 and not xac_nhan:
                raise HTTPException(
                    409,
                    {
                        "ma_loi": "can_xac_nhan_anh_huong",
                        "loai_thay_doi": "doi_dia_chi_cong_khai",
                        "so_tai_khoan_anh_huong": dang_bat,
                        "thong_diep": (
                            f"Đang thay đổi Địa chỉ HTTPS công khai khi có {dang_bat} tài khoản kênh "
                            "đang bật. Sau khi lưu, bạn cần cập nhật lại OAuth Callback URL và Webhook URL "
                            "trên Meta/Zalo Developers (và mã nhúng Webchat nếu có). Tài khoản và dữ liệu "
                            "lịch sử không bị xóa. Xác nhận tiếp tục?"
                        ),
                    },
                )
            return "doi_dia_chi_cong_khai"

    return "thiet_lap_lan_dau"


async def _dem_don_van_chuyen_csdl(ma: str) -> tuple[int, int]:
    """Đếm `(dang_doi_soat, dang_giao)` cho hãng vận chuyển trong PostgreSQL (KN-05.1 mục 7)."""
    if ma not in ("ghn", "ghtk") or getattr(db, "_pool", None) is None:
        return 0, 0
    row_ds = await db.fetchrow(
        """
        SELECT COUNT(*) AS dem
        FROM shipping_waybill_requests
        WHERE provider = $1
          AND trang_thai IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required')
        """,
        ma,
    )
    row_dg = await db.fetchrow(
        """
        SELECT COUNT(*) AS dem
        FROM orders
        WHERE LOWER(COALESCE(don_vi_van_chuyen, '')) = $1
          AND NULLIF(TRIM(ma_van_don), '') IS NOT NULL
          AND trang_thai NOT IN ('da_giao', 'da_huy')
          AND LOWER(COALESCE(trang_thai_giao_hang, '')) NOT IN ('delivered', 'returned', 'cancelled')
        """,
        ma,
    )
    return int((row_ds or {}).get("dem") or 0), int((row_dg or {}).get("dem") or 0)


async def _kiem_tac_dong_van_chuyen(
    ma: str,
    thay_doi: dict[str, str],
    *,
    la_xoa: bool = False,
    xac_nhan: bool = False,
) -> str:
    """Kiểm soát thay đổi cấu hình GHN/GHTK để bảo toàn vận đơn lịch sử & yêu cầu đối soát (KN-05.1 mục 7)."""
    if ma not in ("ghn", "ghtk") or not thay_doi:
        return "khong_ap_dung"

    from agent.shipping import service as shipping_service

    ten_hang = _NHAN_VAN_CHUYEN.get(ma, ma.upper())
    dang_dung = shipping_service.hang_van_chuyen_dang_su_dung() == ma
    dang_doi_soat, dang_giao = await _dem_don_van_chuyen_csdl(ma)

    # Xác định các khoá thật sự thay đổi giá trị hiện hành.
    thuc_su_doi: dict[str, tuple[str, str]] = {}
    for k, v_moi in thay_doi.items():
        cu = (cau_hinh_dong.lay(k) or "").strip()
        moi = (cau_hinh_dong._tu_env(k) or "").strip() if la_xoa else (v_moi or "").strip()
        if moi != cu:
            thuc_su_doi[k] = (cu, moi)
    if not thuc_su_doi:
        return "khong_doi"

    # 1. Xoá trường bắt buộc (hoặc làm rơi URL khỏi Production) khi hãng ĐANG sử dụng -> CHẶN CỨNG.
    if la_xoa and dang_dung:
        for k, (_, moi) in thuc_su_doi.items():
            if k in _KHOA_BAT_BUOC_VAN_CHUYEN[ma]:
                bi_thieu = not moi
                bi_roi_sandbox = (
                    k == _KHOA_URL_VAN_CHUYEN[ma]
                    and moi != _URL_PRODUCTION_VAN_CHUYEN[ma]
                )
                if bi_thieu or bi_roi_sandbox:
                    raise HTTPException(
                        409,
                        {
                            "ma_loi": "chan_xoa_khi_dang_su_dung",
                            "thong_diep": (
                                f"Không thể khôi phục/xóa {k} khi {ten_hang} đang được sử dụng "
                                "vì sẽ làm thiếu thông tin kết nối hoặc rơi khỏi môi trường Production. "
                                "Hãy bấm Ngừng sử dụng trước rồi mới thay đổi cấu hình này."
                            ),
                        },
                    )

    # 2. Đang có yêu cầu tạo vận đơn đang gửi hoặc chờ đối soát -> CHẶN CỨNG mọi thay đổi URL/tài khoản/token.
    khoa_nhay_cam = _KHOA_DINH_DANH_VAN_CHUYEN[ma] | {_KHOA_TOKEN_VAN_CHUYEN[ma]}
    doi_nhay_cam = [k for k in thuc_su_doi if k in khoa_nhay_cam]
    if dang_doi_soat > 0 and doi_nhay_cam:
        raise HTTPException(
            409,
            {
                "ma_loi": "chan_doi_cau_hinh_van_chuyen",
                "so_yeu_cau_doi_soat": dang_doi_soat,
                "thong_diep": (
                    f"Không thể thay đổi {', '.join(doi_nhay_cam)} của {ten_hang} khi đang có "
                    f"{dang_doi_soat} yêu cầu tạo vận đơn đang gửi hoặc chờ đối soát. "
                    "Hãy hoàn tất đối soát (hoặc xác nhận thủ công) trước để tránh lệch môi trường/tài khoản."
                ),
            },
        )

    # 3. Đổi môi trường (API URL) hoặc định danh tài khoản/Shop ID khi còn vận đơn đang giao -> CHẶN CỨNG.
    doi_dinh_danh = [
        k for k, (cu, _) in thuc_su_doi.items()
        if k in _KHOA_DINH_DANH_VAN_CHUYEN[ma] and cu
    ]
    if dang_giao > 0 and doi_dinh_danh:
        raise HTTPException(
            409,
            {
                "ma_loi": "chan_doi_cau_hinh_van_chuyen",
                "so_don_dang_giao": dang_giao,
                "thong_diep": (
                    f"Không thể thay đổi {', '.join(doi_dinh_danh)} của {ten_hang} khi còn "
                    f"{dang_giao} vận đơn đang giao chưa kết thúc. Hệ thống không lưu token/môi trường "
                    "riêng theo từng đơn và chưa hỗ trợ nhiều tài khoản song song trên cùng một hãng; "
                    "hãy hoàn tất các vận đơn đang giao trước để không làm hỏng tra cứu và đối soát."
                ),
            },
        )

    # 4. Xoay/xóa token khi còn vận đơn đang giao (cùng Shop ID & môi trường) -> yêu cầu xác nhận tường minh.
    khoa_tok = _KHOA_TOKEN_VAN_CHUYEN[ma]
    if dang_giao > 0 and khoa_tok in thuc_su_doi and thuc_su_doi[khoa_tok][0] and not xac_nhan:
        raise HTTPException(
            409,
            {
                "ma_loi": "can_xac_nhan_anh_huong",
                "so_tai_khoan_anh_huong": dang_giao,
                "thong_diep": (
                    f"Đang thay đổi {khoa_tok} khi còn {dang_giao} vận đơn {ten_hang} đang giao. "
                    "Chỉ tiếp tục nếu đây là token mới của CÙNG tài khoản/cửa hàng để không gián đoạn "
                    "tra cứu vận đơn cũ. Xác nhận tiếp tục?"
                ),
            },
        )

    return "doi_cau_hinh_van_chuyen"


def _kiem_cong_khai(ma: str, kiem: dict | None) -> dict | None:
    if not kiem:
        return None
    return {
        "ok": kiem["ok"], "chi_tiet": kiem["chi_tiet"], "ms": kiem["ms"],
        "luc": kiem["kiem_luc"].isoformat() if kiem.get("kiem_luc") else None,
        "boi": kiem.get("kiem_boi"),
        # Lần kiểm đã cũ (giá trị đổi sau đó) vẫn hiện, nhưng có cờ để giao
        # diện nói rõ "kết quả này cho bộ khoá TRƯỚC".
        "con_hieu_luc": kiem.get("dau_van_tay") == kn.dau_van_tay(ma),
    }


def the_dich_vu(
    ma: str,
    kiem: dict[str, dict],
    tk_webhook: dict[str, dict],
    *,
    kenh_ds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d = kn.lay_dich_vu(ma)
    loi_csdl = kn.loi_csdl_dich_vu(ma)
    thieu_ds = [] if loi_csdl else kn.thieu(ma)
    tt = kn.trang_thai(ma, kiem.get(ma)) if d.kiem_duoc else ""
    kiem_ck = _kiem_cong_khai(ma, kiem.get(ma))
    an_truong = _KHOA_AN_VAN_HANH.get(ma, frozenset())
    truong_hien = [t for t in kn.mo_ta_truong(ma) if t["khoa"] not in an_truong]
    the: dict[str, Any] = {
        "ma": d.ma, "ten": d.ten, "mo_ta": d.mo_ta, "kiem_duoc": d.kiem_duoc,
        "truong": truong_hien, "thieu": thieu_ds,
        "trang_thai": tt, "nhan_trang_thai": kn.NHAN_TRANG_THAI.get(tt, ""),
        "ket_noi": _trang_thai_ket_noi(tt, kiem_ck, co_loi_csdl=bool(loi_csdl), ma=ma) if d.kiem_duoc else None,
        "su_dung": _trang_thai_su_dung(ma, tt=tt, loi_csdl=loi_csdl, thieu_ds=thieu_ds),
        "moi_truong": _moi_truong_dich_vu(ma),
        "kiem": kiem_ck, "ghi_chu": _ghi_chu(ma, tt=tt, loi_csdl=loi_csdl), "webhook": None,
    }
    if ma in DICH_VU_NEN_TANG:
        the["url_lien_quan"] = _url_nen_tang(ma)
        the["tai_khoan_lien_quan"] = _dem_tai_khoan_tu_plugin(kenh_ds or [], ma)
        the["ho_tro_xac_minh_truoc_oauth"] = ma != "ung_dung_zalo_oa"
    if d.webhook:
        bm = kn.bi_mat_webhook_van_chuyen() if d.webhook.bi_mat_url else None
        base_url = (
            "" if cau_hinh_dong.loi_doc("PUBLIC_BASE_URL")
            else (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        )
        url = kn.url_cong_khai(d.webhook.duong)
        if bm is not None:
            url += "?token=" + (bm["hien"] or "<chưa đặt SHIPPING_WEBHOOK_SECRET>")
        canh_bao = kn.canh_bao_webhook_van_chuyen() if d.webhook.bi_mat_url else []
        the["webhook"] = {
            "url": url,
            "duong_dan": d.webhook.duong,
            "dia_chi_cong_khai": base_url,
            "xac_minh": d.webhook.xac_minh,
            "su_kien": list(d.webhook.su_kien),
            "bi_mat": bm,
            "canh_bao": canh_bao,
            "thong_ke": tk_webhook.get(ma, {}),
            "lay_bi_mat": (
                "Bí mật được mã hóa trong CSDL (hoặc .env) và không hiển thị lại đầy đủ trên màn hình. "
                "URL webhook đầy đủ chỉ hiện MỘT lần, ngay lúc sinh token mới; đã lỡ thì sinh lại "
                "token rồi khai lại URL với hãng."
            ),
        }
    return the


# ------------------------------------------------------------------ plugin kênh

def _meta_webhook() -> dict[str, Any]:
    from agent.channels.webhook_app_meta import TRUONG_CAN

    return {"duong": "/webhook/native/meta", "so": "meta", "theo_tai_khoan": False,
            "xac_minh": ("Chữ ký X-Hub-Signature-256 bằng App Secret. Lúc khai trên Meta "
                         "cần verify token — nút 'Verify token' ở từng Trang (quyền kenh.sua)."),
            "su_kien": list(TRUONG_CAN)}


def _zalo_oa_webhook() -> dict[str, Any]:
    from agent.channels.zalo_oa import SU_KIEN_KHACH

    return {"duong": "/webhook/native/zalo-oa/{id}", "so": "zalo_oa", "theo_tai_khoan": True,
            "xac_minh": "Chữ ký X-ZEvent-Signature bằng OA Secret Key riêng của từng OA.",
            "su_kien": sorted(SU_KIEN_KHACH)}


# Mô tả hiển thị cho từng kênh. Danh sách KÊNH lấy từ `factory` (nơi adapter
# thật được chọn); bảng này chỉ thêm chữ — test bắt kênh mới quên mô tả.
PLUGIN_MO_TA: dict[str, dict[str, Any]] = {
    "facebook": {"ten": "Facebook Messenger", "cach_noi": "Đăng nhập Facebook, chọn Trang",
                 "webhook": _meta_webhook},
    "instagram": {"ten": "Instagram", "cach_noi": "Nối cùng Trang Facebook đã liên kết",
                  "webhook": _meta_webhook},
    "whatsapp": {"ten": "WhatsApp", "cach_noi": "Nhập Phone number ID và token từ Meta",
                 "webhook": _meta_webhook},
    "zalo_oa": {"ten": "Zalo OA", "cach_noi": "Đăng nhập Zalo, chọn OA",
                "webhook": _zalo_oa_webhook},
    "zalo_personal": {"ten": "Zalo cá nhân", "cach_noi": "Quét QR bằng app Zalo",
                      "webhook": lambda: {
                          "duong": "/webhook/native/zalo-personal/{id}", "so": "zalo_personal",
                          "theo_tai_khoan": True, "noi_bo": True,
                          "xac_minh": ("Sidecar gọi NỘI BỘ (127.0.0.1), không dán ở đâu. Chữ ký "
                                       "HMAC bằng ZALO_SIDECAR_SECRET — bí mật của máy chủ trong "
                                       ".env; lệch thì khởi động lại sidecar."),
                          "su_kien": ["Tin nhắn mới (riêng và nhóm)"]}},
    "webchat": {"ten": "Chat trên website", "cach_noi": "Dán đoạn mã vào website",
                "webhook": lambda: None},
    # Kéo tin (getUpdates), không có địa chỉ webhook nào để dán ở đâu cả.
    "telegram": {"ten": "Telegram", "cach_noi": "Tạo bot ở @BotFather, dán bot token",
                 "webhook": lambda: None},
    "messenger": {"ten": "Messenger (kênh cũ, token trong .env)",
                  "cach_noi": "Token Trang trong .env",
                  "webhook": lambda: {"duong": "/webhook/messenger", "so": "messenger",
                                      "theo_tai_khoan": False,
                                      "xac_minh": "Chữ ký X-Hub-Signature-256 bằng App Secret.",
                                      "su_kien": ["messages"]}},
}


def _adapter_theo_kenh() -> dict[str, tuple[type[ChannelAdapter], bool]]:
    ra: dict[str, tuple[type[ChannelAdapter], bool]] = {}
    for kenh, lop in factory._NATIVE_ADAPTERS.items():
        ra[kenh.value] = (lop, False)
    for kenh, lop in factory._LEGACY_ADAPTERS.items():
        ra[kenh.value] = (lop, True)
    return ra


def _doi_tuong_json(v: Any) -> dict:
    """JSONB đọc ra: dict như thường, nhưng dòng cũ từng bị mã hoá JSON hai lần
    vẫn còn trong CSDL đang chạy dưới dạng CHUỖI."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}


def _trang_thai_tai_khoan(status: str, co_khoa: bool, la_cu: bool) -> str:
    if status == "disabled":
        return "tat"
    if not co_khoa and not la_cu:
        return kn.CHUA_CAU_HINH
    if status == "active":
        return kn.THANH_CONG
    if status in ("degraded", "reauth_required"):
        return kn.LOI
    return kn.CHUA_KIEM_TRA


async def plugin_kenh() -> list[dict[str, Any]]:
    rows = await db.fetch(
        """
        SELECT a.id, a.channel, a.display_name, a.status, a.is_legacy, a.metadata,
               EXISTS (SELECT 1 FROM credential_secrets c WHERE c.account_id = a.id) AS co_khoa,
               h.code AS h_code, h.detail AS h_detail, h.observed_at AS h_luc
        FROM channel_accounts a
        LEFT JOIN LATERAL (
            SELECT code, detail, observed_at FROM account_health_events
            WHERE account_id = a.id ORDER BY observed_at DESC LIMIT 1
        ) h ON true
        ORDER BY a.channel, a.display_name
        """)
    try:
        tk = await kn.thong_ke_webhook_tai_khoan([r["id"] for r in rows])
    except Exception:  # noqa: BLE001 — bảng chưa migrate: mất phần số liệu, còn danh sách
        tk = {}
    an_chung = cau_hinh_dong.lay("AN_BINH_LUAN_CO_SDT")
    theo_kenh: dict[str, list[dict]] = {}
    for r in rows:
        meta, ct = _doi_tuong_json(r["metadata"]), _doi_tuong_json(r["h_detail"])
        tt = _trang_thai_tai_khoan(r["status"], r["co_khoa"], r["is_legacy"])
        tai_khoan: dict[str, Any] = {
            "id": str(r["id"]), "display_name": r["display_name"], "status": r["status"],
            "bat": r["status"] != "disabled", "co_credential": r["co_khoa"],
            "trang_thai": tt, "nhan_trang_thai": kn.NHAN_TRANG_THAI.get(tt, "Đang tắt"),
            "kiem": ({"code": r["h_code"], "ly_do": str(ct.get("ly_do") or "")[:200] or None,
                      "luc": r["h_luc"].isoformat()} if r["h_luc"] else None),
            "webhook": tk.get(str(r["id"]), {}),
        }
        if r["channel"] in ("facebook", "messenger"):
            from agent.omnichannel.inbox.xu_ly_tin_vao import TUY_CHON_AN_BINH_LUAN

            rieng = str(meta.get(TUY_CHON_AN_BINH_LUAN) or "")
            tai_khoan["an_binh_luan_co_sdt"] = {
                "rieng": rieng if rieng in ("bat", "tat") else None, "chung": an_chung}
        theo_kenh.setdefault(r["channel"], []).append(tai_khoan)

    so_webhook = [m["webhook"]()["so"] for m in PLUGIN_MO_TA.values() if m["webhook"]()]
    try:
        tk_dv = await kn.thong_ke_webhook(sorted(set(so_webhook)))
    except Exception:  # noqa: BLE001
        tk_dv = {}
    ra = []
    for kenh, (lop, la_cu) in _adapter_theo_kenh().items():
        if la_cu and not theo_kenh.get(kenh):
            continue          # kênh cũ không còn tài khoản nào: không làm rối màn hình
        mo_ta = PLUGIN_MO_TA[kenh]
        wh = mo_ta["webhook"]()
        if wh:
            # Đường nội bộ (sidecar) chỉ hiện ĐƯỜNG DẪN: ghép với tên miền công
            # khai là mời người ta đi dán nó vào một chỗ không cần.
            url_wh = str(wh["duong"]) if wh.get("noi_bo") else kn.url_cong_khai(wh["duong"])
            wh = {**wh, "url": url_wh, "thong_ke": tk_dv.get(wh["so"], {})}
            if wh["theo_tai_khoan"]:
                for t in theo_kenh.get(kenh, []):
                    t["url_webhook"] = url_wh.replace("{id}", t["id"])
        ra.append({
            "ma": kenh, "ten": mo_ta["ten"], "cach_noi": mo_ta["cach_noi"], "ke_thua": la_cu,
            "kha_nang": [{"ma": k, "nhan": KHA_NANG[k], "co": bool(lop.KHA_NANG_KENH.get(k))}
                         for k in KHA_NANG],
            "webhook": wh, "tai_khoan": theo_kenh.get(kenh, []),
        })
    return ra


# ------------------------------------------------------------------ endpoint

@router.get("")
async def tong_quan(_: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    await cau_hinh_dong.dong_bo(nem_loi=False)
    kiem = await kn.doc_ket_qua_kiem()
    try:
        tk = await kn.thong_ke_webhook([m for m in DICH_VU_TICH_HOP
                                        if kn.DICH_VU[m].webhook])
    except Exception:  # noqa: BLE001
        tk = {}
    kenh_ds = await plugin_kenh()
    return {
        "van_hanh": _che_do_van_hanh(),
        "dich_vu": [the_dich_vu(m, kiem, tk) for m in DICH_VU_TICH_HOP],
        "nen_tang": [the_dich_vu(m, kiem, {}, kenh_ds=kenh_ds) for m in DICH_VU_NEN_TANG],
        "kenh": kenh_ds,
        "vault_san_sang": cau_hinh_dong.vault_san_sang(),
        "dia_chi_cong_khai": (
            "" if cau_hinh_dong.loi_doc("PUBLIC_BASE_URL")
            else (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        ),
    }


# Nhà cung cấp AI mà `llm.complete` THẬT SỰ có nhánh gọi. `ho` là họ model
# chạy được trên nó; `endpoint` = có cho đổi địa chỉ máy chủ hay không. Test
# bắt bảng này lệch với `cau_hinh_dong.PROVIDER_HOP_LE`.
NHA_CUNG_CAP_AI: tuple[dict[str, Any], ...] = (
    {"ma": "gemini_api", "ten": "Google Gemini — API key", "ho": "gemini",
     "khoa": "GEMINI_API_KEY", "ho_tro": True, "endpoint": False,
     "ghi_chu": "Khoá lấy ở Google AI Studio. Endpoint cố định của Google, không đổi được."},
    {"ma": "gemini", "ten": "Google Gemini — Vertex AI (gcloud)", "ho": "gemini",
     "khoa": None, "ho_tro": True, "endpoint": False,
     "ghi_chu": "Xác thực bằng gcloud trên máy chủ + GCP_PROJECT_ID trong .env — không có "
                "khoá nào để nhập ở đây."},
    {"ma": "anthropic", "ten": "Anthropic Claude — API key", "ho": "claude",
     "khoa": "ANTHROPIC_API_KEY", "ho_tro": True, "endpoint": False,
     "ghi_chu": "Endpoint cố định của Anthropic — hệ thống chưa hỗ trợ đổi endpoint."},
    {"ma": "vertex", "ten": "Anthropic Claude — Vertex AI (gcloud)", "ho": "claude",
     "khoa": None, "ho_tro": True, "endpoint": False,
     "ghi_chu": "Xác thực bằng gcloud + GCP_PROJECT_ID, GCP_REGION trong .env."},
    {"ma": "openai", "ten": "OpenAI — API key", "ho": "gpt",
     "khoa": "OPENAI_API_KEY", "ho_tro": True, "endpoint": True,
     "ghi_chu": "Đổi endpoint (OPENAI_BASE_URL) để dùng dịch vụ tương thích OpenAI."},
)

MODEL_DUNG_CHO = {
    "MODEL_CHAT": "Trả lời khách — mọi lượt agent. Nút Kiểm tra kết nối gọi đúng model này.",
    "MODEL_HARD": "Dành cho việc khó. HIỆN CHƯA có tác vụ nào dùng — lưu được nhưng "
                  "chưa đổi hành vi nào.",
    "MODEL_CHEAP": "Phép kiểm sức khoẻ hệ thống định kỳ (một câu 8 token).",
}


def ho_model(model: str) -> str:
    m = (model or "").lower()
    for tien_to, ho in (("claude", "claude"), ("gemini", "gemini"), ("gpt", "gpt")):
        if m.startswith(tien_to):
            return ho
    return ""


def canh_bao_ai() -> list[str]:
    p = (cau_hinh_dong.lay("LLM_PROVIDER") or "gemini").strip().lower()
    ncc = next((n for n in NHA_CUNG_CAP_AI if n["ma"] == p), None)
    if ncc is None:
        return [f"LLM_PROVIDER = {p!r} không có trong danh sách hỗ trợ — agent sẽ không trả lời."]
    ra = []
    for khoa in ("MODEL_CHAT", "MODEL_CHEAP"):
        m = cau_hinh_dong.lay(khoa)
        if m and ho_model(m) != ncc["ho"]:
            ra.append(f"{khoa} = {m} không chạy được trên {ncc['ten']} — chọn một model "
                      f"họ {ncc['ho']}.")
    return ra


@router.get("/ai")
async def cau_hinh_ai(_: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    from agent.ai_agent import tools as cong_cu_ai
    from agent.omnichannel.automation import thong_bao_ai

    await cau_hinh_dong.dong_bo(nem_loi=False)
    kiem = await kn.doc_ket_qua_kiem()
    model_theo_ho: dict[str, list[str]] = {}
    for m in sorted(llm.PRICING):
        model_theo_ho.setdefault(ho_model(m), []).append(m)
    try:
        await cong_cu_ai.ten_thuong_hieu_moi()
        xem_truoc = thong_bao_ai.cau_thong_bao()
    except Exception as exc:  # noqa: BLE001 — danh mục hỏng không được làm sập màn
        xem_truoc = f"(không dựng được xem trước: {type(exc).__name__})"
    return {
        "nha_cung_cap": list(NHA_CUNG_CAP_AI),
        "dang_chon": (cau_hinh_dong.lay("LLM_PROVIDER") or "gemini").strip().lower(),
        "the": the_dich_vu("ai", kiem, {}),
        "model_theo_ho": model_theo_ho,
        "model_dung_cho": MODEL_DUNG_CHO,
        "canh_bao": canh_bao_ai(),
        "gcp_san_sang": kn._gcp_san_sang(),
        "thong_bao_ai": {
            "the": the_dich_vu("thong_bao_ai", kiem, {}),
            "mac_dinh": str(Settings.model_fields["tin_thong_bao_ai"].default),
            "xem_truoc": xem_truoc,
            "chong_lap": ("Mỗi hội thoại nhận câu này ĐÚNG MỘT LẦN, ở tin đầu agent trả lời. "
                          "Sửa nội dung không gửi lại cho hội thoại đã được báo; hội thoại "
                          "mới nhận câu mới."),
        },
        "vault_san_sang": cau_hinh_dong.vault_san_sang(),
    }


class LuuIn(BaseModel):
    gia_tri: dict[str, str] = Field(default_factory=dict)
    xac_nhan_anh_huong: bool = False
    # Dashboard vận hành GHN/GHTK gửi cờ này để lưu kèm endpoint Production chính thức
    # mà không tự động sửa cấu hình Sandbox cũ lúc nâng cấp (KN-05.1 mục 5).
    ap_dung_production: bool = False


class SuDungVanChuyenIn(BaseModel):
    hang: Literal["ghn", "ghtk", "none"]
    xac_nhan: bool = False


@router.put("/van-chuyen/su-dung")
async def dat_su_dung_van_chuyen(
    body: SuDungVanChuyenIn,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    """Sử dụng, chuyển đổi hoặc ngừng sử dụng đơn vị vận chuyển từ Dashboard (KN-05.1)."""
    from agent.shipping import service as shipping_service

    try:
        await cau_hinh_dong.dong_bo(nhom="van_chuyen")
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc

    if not cau_hinh_dong.vault_san_sang():
        raise HTTPException(503, "Vault chưa cấu hình (thiếu CREDENTIAL_MASTER_KEYS) nên không thể lưu cấu hình.")

    hien_dung = shipping_service.hang_van_chuyen_dang_su_dung()
    muc_tieu = body.hang
    actor = _actor(user)

    if muc_tieu == "none":
        if hien_dung is not None and not body.xac_nhan:
            dang_doi_soat, dang_giao = await _dem_don_van_chuyen_csdl(hien_dung)
            ghi_cu = (
                f" Hiện có {dang_giao} vận đơn đang giao và {dang_doi_soat} yêu cầu chờ đối soát của "
                f"{_NHAN_VAN_CHUYEN[hien_dung]} — các vận đơn này vẫn giữ nguyên để tra cứu, nhận webhook và đối soát."
                if (dang_giao or dang_doi_soat)
                else ""
            )
            raise HTTPException(
                409,
                {
                    "ma_loi": "can_xac_nhan_van_chuyen",
                    "loai": "ngung_su_dung",
                    "hang_hien_tai": hien_dung,
                    "hang_muc_tieu": "none",
                    "thong_diep": (
                        f"Ngừng sử dụng {_NHAN_VAN_CHUYEN[hien_dung]}? Hệ thống sẽ không cho phép tạo vận đơn mới "
                        "(và không tự fallback về .env), nhưng giữ nguyên toàn bộ thông tin kết nối và vận đơn đã tạo."
                        + ghi_cu
                    ),
                },
            )
        await cau_hinh_dong.dat("SHIPPING_PROVIDER", "none", sua_boi=actor)
        await db.log_event(
            "van_chuyen.doi_su_dung", actor=actor, truoc=hien_dung or "none", sau="none"
        )
        return {
            "ok": True,
            "hang": "none",
            "nhan": _NHAN_VAN_CHUYEN["none"],
            "truoc": hien_dung or "none",
            "nguon": cau_hinh_dong.nguon("SHIPPING_PROVIDER"),
        }

    # Kích hoạt hoặc chuyển đổi sang GHN / GHTK — mọi điều kiện kiểm bắt buộc ở Backend.
    loi_csdl = kn.loi_csdl_dich_vu(muc_tieu)
    if loi_csdl:
        raise HTTPException(422, f"Không thể kích hoạt {_NHAN_VAN_CHUYEN[muc_tieu]}: {loi_csdl[0]}")
    thieu = kn.thieu(muc_tieu)
    if thieu:
        raise HTTPException(
            422,
            f"Không thể kích hoạt {_NHAN_VAN_CHUYEN[muc_tieu]} vì còn thiếu cấu hình: {', '.join(thieu)}.",
        )
    mt = _moi_truong_dich_vu(muc_tieu)
    if not mt or mt["ma"] != "production":
        raise HTTPException(
            422,
            f"Không thể kích hoạt {_NHAN_VAN_CHUYEN[muc_tieu]} khi đang dùng cấu hình thử nghiệm (Sandbox/Staging). "
            "Hãy lưu thông tin kết nối Production và bấm Kiểm tra kết nối thành công trước khi kích hoạt.",
        )
    kiem = (await kn.doc_ket_qua_kiem()).get(muc_tieu)
    if kn.trang_thai(muc_tieu, kiem) != kn.THANH_CONG:
        raise HTTPException(
            422,
            f"Chưa thể kích hoạt {_NHAN_VAN_CHUYEN[muc_tieu]}: cần bấm Kiểm tra kết nối thành công "
            "với cấu hình Production hiện hành trước khi sử dụng.",
        )

    if hien_dung != muc_tieu and not body.xac_nhan:
        if hien_dung is not None:
            dang_doi_soat, dang_giao = await _dem_don_van_chuyen_csdl(hien_dung)
            chi_tiet_cu = (
                f" Các vận đơn cũ của {_NHAN_VAN_CHUYEN[hien_dung]} "
                f"({dang_giao} đang giao, {dang_doi_soat} chờ đối soát) vẫn giữ nguyên và quản lý theo {hien_dung.upper()}."
                if (dang_giao or dang_doi_soat)
                else f" Các vận đơn lịch sử của {_NHAN_VAN_CHUYEN[hien_dung]} vẫn được bảo toàn theo {hien_dung.upper()}."
            )
            raise HTTPException(
                409,
                {
                    "ma_loi": "can_xac_nhan_van_chuyen",
                    "loai": "chuyen_hang",
                    "hang_hien_tai": hien_dung,
                    "hang_muc_tieu": muc_tieu,
                    "thong_diep": (
                        f"Chuyển đơn vị vận chuyển từ {_NHAN_VAN_CHUYEN[hien_dung]} sang "
                        f"{_NHAN_VAN_CHUYEN[muc_tieu]} (môi trường Production)? Mọi vận đơn tạo mới sẽ dùng "
                        f"{muc_tieu.upper()} và có thể phát sinh giao dịch, cước vận chuyển thật."
                        + chi_tiet_cu
                    ),
                },
            )
        raise HTTPException(
            409,
            {
                "ma_loi": "can_xac_nhan_van_chuyen",
                "loai": "kich_hoat",
                "hang_hien_tai": "none",
                "hang_muc_tieu": muc_tieu,
                "thong_diep": (
                    f"Kích hoạt sử dụng {_NHAN_VAN_CHUYEN[muc_tieu]} trên môi trường Production? "
                    f"Các vận đơn tạo mới từ hệ thống sẽ đẩy thẳng sang {muc_tieu.upper()} và có thể "
                    "phát sinh đơn giao hàng, cước vận chuyển thật."
                ),
            },
        )

    await cau_hinh_dong.dat("SHIPPING_PROVIDER", muc_tieu, sua_boi=actor)
    await db.log_event(
        "van_chuyen.doi_su_dung", actor=actor, truoc=hien_dung or "none", sau=muc_tieu
    )
    return {
        "ok": True,
        "hang": muc_tieu,
        "nhan": _NHAN_VAN_CHUYEN[muc_tieu],
        "truoc": hien_dung or "none",
        "nguon": cau_hinh_dong.nguon("SHIPPING_PROVIDER"),
    }


class CapNhatWebhookVanChuyenIn(BaseModel):
    public_base_url: str | None = None
    webhook_secret: str | None = None
    sinh_moi: bool = False


@router.put("/van-chuyen/webhook")
async def cap_nhat_webhook_van_chuyen(
    body: CapNhatWebhookVanChuyenIn,
    response: Response,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    """
    Cấu hình địa chỉ công khai và/hoặc đặt/sinh token bảo mật webhook vận chuyển qua vault hiện có.

    `sinh_moi` là chỗ DUY NHẤT trả URL webhook kèm token rõ (`url_day_du_mot_lan`),
    đúng một lần, lấy từ giá trị VỪA sinh chứ không đọc lại kho — xem luật 1 đầu
    tệp. Token người dùng tự gõ (`webhook_secret`) thì họ đã có trong tay, không
    trả lại.
    """
    await cau_hinh_dong.dong_bo(khoa=("PUBLIC_BASE_URL", "SHIPPING_WEBHOOK_SECRET"), nem_loi=False)
    if not cau_hinh_dong.vault_san_sang():
        raise HTTPException(
            503,
            "Máy chủ chưa bật mã hóa bí mật (thiếu CREDENTIAL_MASTER_KEYS) nên chưa thể lưu qua Dashboard.",
        )

    hop_le: dict[str, str] = {}
    if body.public_base_url is not None and body.public_base_url.strip():
        try:
            hop_le["PUBLIC_BASE_URL"] = cau_hinh_dong.kiem_gia_tri("PUBLIC_BASE_URL", body.public_base_url)
        except cau_hinh_dong.KhoaKhongHopLe as exc:
            raise HTTPException(422, str(exc)) from exc

    if body.sinh_moi:
        # Token sinh ra mà không ghép được URL để trả thì không ai từng thấy nó:
        # webhook của hãng bị 401 mãi, và cách duy nhất gỡ là sinh lại. Chặn từ đầu.
        dia_chi = hop_le.get("PUBLIC_BASE_URL") or (
            "" if cau_hinh_dong.loi_doc("PUBLIC_BASE_URL")
            else (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip()
        )
        if not dia_chi.strip():
            raise HTTPException(
                422,
                "Chưa có địa chỉ máy chủ công khai (PUBLIC_BASE_URL) nên chưa ghép được URL webhook. "
                "Nhập địa chỉ công khai cùng lúc với sinh token — URL đầy đủ chỉ hiện một lần.",
            )
        hop_le["SHIPPING_WEBHOOK_SECRET"] = secrets.token_urlsafe(32)
    elif body.webhook_secret is not None and body.webhook_secret.strip():
        try:
            hop_le["SHIPPING_WEBHOOK_SECRET"] = cau_hinh_dong.kiem_gia_tri(
                "SHIPPING_WEBHOOK_SECRET", body.webhook_secret
            )
        except cau_hinh_dong.KhoaKhongHopLe as exc:
            raise HTTPException(422, str(exc)) from exc

    if not hop_le:
        raise HTTPException(422, "Vui lòng nhập địa chỉ công khai, token bảo mật mới hoặc chọn sinh token mới.")

    actor = _actor(user)
    try:
        da_luu = await cau_hinh_dong.dat_nhom(hop_le, sua_boi=actor)
    except cau_hinh_dong.VaultChuaSanSang as exc:
        raise HTTPException(503, str(exc)) from exc

    # Chỉ ghi tên trường đã đổi, tuyệt đối không ghi giá trị bí mật vào log/events.
    await db.log_event(
        "van_chuyen.cap_nhat_webhook",
        actor=actor,
        truong=sorted(da_luu),
        sinh_moi=bool(body.sinh_moi),
    )
    bm = kn.bi_mat_webhook_van_chuyen()
    dia_chi_cong_khai = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    ket_qua: dict[str, Any] = {
        "ok": True,
        "da_luu": da_luu,
        "dia_chi_cong_khai": dia_chi_cong_khai,
        "bi_mat": bm,
        "canh_bao": kn.canh_bao_webhook_van_chuyen(),
    }
    if body.sinh_moi:
        token_vua_sinh = hop_le["SHIPPING_WEBHOOK_SECRET"]
        ket_qua["url_day_du_mot_lan"] = {
            ma: f"{dia_chi_cong_khai}{dv.webhook.duong}?token={token_vua_sinh}"
            for ma, dv in kn.DICH_VU.items()
            if dv.webhook is not None and dv.webhook.bi_mat_url
        }
        # Trình duyệt và proxy không được giữ bản sao của câu trả lời có token.
        response.headers["Cache-Control"] = "no-store"
    return ket_qua


@router.put("/dich-vu/{ma}")
async def luu_dich_vu(ma: str, body: LuuIn,
                      user: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    d = kn.DICH_VU.get(ma)
    if d is None:
        raise HTTPException(404, f"không có dịch vụ {ma!r}")
    la = sorted(set(body.gia_tri) - set(d.khoa))
    if la:
        # Từ chối CẢ yêu cầu: lưu một nửa rồi báo lỗi nửa kia là để người ta
        # tưởng chưa lưu gì.
        raise HTTPException(422, f"trường không thuộc {d.ten}: {', '.join(la)}")
    await cau_hinh_dong.dong_bo(nem_loi=False)
    hop_le: dict[str, str] = {}
    hong: list[dict[str, str]] = []
    for khoa, v in body.gia_tri.items():
        if not (v or "").strip():
            continue          # ô trống = giữ giá trị đang lưu
        try:
            gia_tri = cau_hinh_dong.kiem_gia_tri(khoa, v)
        except cau_hinh_dong.KhoaKhongHopLe as exc:
            hong.append({"khoa": khoa, "loi": str(exc)})
            continue
        loi_id = _loi_app_id(khoa, gia_tri)
        if loi_id:
            hong.append({"khoa": khoa, "loi": loi_id})
            continue
        hop_le[khoa] = gia_tri
    # Khi Dashboard lưu cấu hình vận hành GHN/GHTK (không còn ô chọn Sandbox/Staging),
    # tự động áp dụng endpoint Production chính thức nếu cấu hình hiện tại chưa ở Production.
    if body.ap_dung_production and ma in _URL_PRODUCTION_VAN_CHUYEN and not hong:
        khoa_url = _KHOA_URL_VAN_CHUYEN[ma]
        url_prod = _URL_PRODUCTION_VAN_CHUYEN[ma]
        if khoa_url not in hop_le and (cau_hinh_dong.lay(khoa_url) or "").strip() != url_prod:
            hop_le[khoa_url] = url_prod
    da_luu: list[str] = []
    loai_thay_doi = "khong_ap_dung"
    if hop_le:
        if ma in DICH_VU_NEN_TANG:
            loai_thay_doi = await _kiem_tac_dong_nen_tang(
                ma, hop_le, la_xoa=False, xac_nhan=body.xac_nhan_anh_huong,
            )
        elif ma in ("ghn", "ghtk"):
            loai_thay_doi = await _kiem_tac_dong_van_chuyen(
                ma, hop_le, la_xoa=False, xac_nhan=body.xac_nhan_anh_huong,
            )
        try:
            da_luu = await cau_hinh_dong.dat_nhom(hop_le, sua_boi=_actor(user))
        except cau_hinh_dong.VaultChuaSanSang as exc:
            raise HTTPException(503, str(exc)) from exc
    return {"da_luu": da_luu, "hong": hong, "loai_thay_doi": loai_thay_doi}


@router.delete("/dich-vu/{ma}/{khoa}")
async def xoa_truong(ma: str, khoa: str,
                     xac_nhan_anh_huong: bool = False,
                     user: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    d = kn.DICH_VU.get(ma)
    if d is None or khoa not in d.khoa:
        raise HTTPException(404, "không có trường này")
    await cau_hinh_dong.dong_bo(nem_loi=False)
    if ma in DICH_VU_NEN_TANG:
        await _kiem_tac_dong_nen_tang(
            ma, {khoa: ""}, la_xoa=True, xac_nhan=xac_nhan_anh_huong,
        )
    elif ma in ("ghn", "ghtk"):
        await _kiem_tac_dong_van_chuyen(
            ma, {khoa: ""}, la_xoa=True, xac_nhan=xac_nhan_anh_huong,
        )
    await cau_hinh_dong.xoa(khoa, sua_boi=_actor(user))
    return {"da_xoa": khoa, "nguon_moi": cau_hinh_dong.nguon(khoa)}


class KiemIn(BaseModel):
    gia_tri: dict[str, str] = Field(default_factory=dict)
    ap_dung_production: bool = False


@router.post("/dich-vu/{ma}/kiem-tra")
async def kiem_tra(ma: str, body: KiemIn,
                   user: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    d = kn.DICH_VU.get(ma)
    if d is None or not d.kiem_duoc:
        raise HTTPException(404, f"dịch vụ {ma!r} không có phép kiểm kết nối")
    la = sorted(set(body.gia_tri) - set(d.khoa))
    if la:
        raise HTTPException(422, f"trường không thuộc {d.ten}: {', '.join(la)}")
    await cau_hinh_dong.dong_bo(nem_loi=False)
    ghi_de_kiem = dict(body.gia_tri)
    if body.ap_dung_production and ma in _URL_PRODUCTION_VAN_CHUYEN:
        khoa_url = _KHOA_URL_VAN_CHUYEN[ma]
        if not (ghi_de_kiem.get(khoa_url) or "").strip():
            ghi_de_kiem[khoa_url] = _URL_PRODUCTION_VAN_CHUYEN[ma]
    ok, chi_tiet, ms = await kiem_dich_vu(ma, ghi_de_kiem)
    # Chỉ đóng dấu trạng thái khi lần kiểm chạy ĐÚNG bộ giá trị đang lưu.
    # Dán một khoá khác vào ô rồi thấy xanh, mà màn hình ghi xanh cho khoá
    # đang lưu, là nói dối (kể cả khi thử Production lúc CSDL vẫn đang Sandbox).
    dung_gia_tri_luu = all(not (v or "").strip() or v.strip() == cau_hinh_dong.lay(k)
                           for k, v in ghi_de_kiem.items())
    da_ghi = False
    if dung_gia_tri_luu:
        try:
            await kn.ghi_ket_qua_kiem(ma, ok=ok, chi_tiet=chi_tiet, ms=ms,
                                      van_tay=kn.dau_van_tay(ma), boi=_actor(user))
            da_ghi = True
        except Exception as exc:  # noqa: BLE001 — kết quả vẫn trả về cho người bấm
            await db.log_event("ket_noi.ghi_kiem_loi", dich_vu=ma,
                               loi=f"{type(exc).__name__}: {exc}"[:200])
    tt = (kn.THANH_CONG if ok else kn.LOI) if dung_gia_tri_luu else kn.trang_thai(
        ma, (await kn.doc_ket_qua_kiem()).get(ma))
    return {"ok": ok, "chi_tiet": chi_tiet, "ms": ms, "da_ghi": da_ghi,
            "dung_gia_tri_luu": dung_gia_tri_luu, "trang_thai": tt,
            "nhan_trang_thai": kn.NHAN_TRANG_THAI.get(tt, ""),
            "chi_kiem_hinh_dang": ma in _CHI_KIEM_HINH_DANG}


@router.get("/webhook")
async def lich_su_webhook(
    dich_vu: str | None = None, account_id: UUID | None = None, gioi_han: int = 50,
    _: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    if not dich_vu and account_id is None:
        raise HTTPException(422, "cần dich_vu hoặc account_id")
    return await kn.lich_su_webhook(dich_vu=dich_vu, account_id=account_id, gioi_han=gioi_han)


def _co_mui_gio(t: datetime | None) -> datetime | None:
    # Ô ngày của trình duyệt có thể gửi giờ không múi; coi là UTC thay vì để
    # asyncpg đoán — hai cách đoán khác nhau là lệch bảy tiếng ở mép lọc.
    return t.replace(tzinfo=timezone.utc) if t is not None and t.tzinfo is None else t


@router.get("/lich-su/dich-vu")
async def danh_muc_dich_vu_lich_su(
    _: dict = Depends(can_quyen("cau_hinh.sua")),
) -> list[dict[str, str]]:
    """Cùng danh mục dịch vụ đang ghi lịch sử, không có kênh chat hay bí mật."""
    return [{"ma": ma, "ten": d.ten} for ma, d in kn.DICH_VU.items()]


@router.get("/lich-su")
async def lich_su(dich_vu: str | None = None, gioi_han: int = 50,
                  tu: datetime | None = None, den: datetime | None = None,
                  bo_qua: int = Query(0, ge=0, le=10000), chi_dich_vu: bool = False,
                  _: dict = Depends(can_quyen("cau_hinh.sua"))) -> list[dict[str, Any]]:
    return await kn.doc_lich_su(dich_vu=dich_vu, gioi_han=gioi_han,
                                tu=_co_mui_gio(tu), den=_co_mui_gio(den),
                                bo_qua=bo_qua, chi_dich_vu=chi_dich_vu)


@router.get("/kenh/{account_id}/dong-thoi-gian")
async def dong_thoi_gian(
    account_id: UUID, loai: str | None = None,
    tu: datetime | None = None, den: datetime | None = None, gioi_han: int = 100,
    bo_qua: int = Query(0, ge=0, le=10000),
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """Dòng thời gian MỘT tài khoản kênh: sức khoẻ + sự kiện + đổi cấu hình (UX-08-09).

    Quyền `kenh.doc` VÀ phạm vi kênh: người chỉ được giao vài kênh không đọc
    được lịch sử kênh khác bằng cách đoán UUID — cùng luật với
    GET /api/channel-accounts/{id}. Sổ cấu hình chỉ trả cho người có
    `cau_hinh.sua` (luật số 2 đầu tệp).
    """
    thay = await repository.list_for_user(
        UUID(str(user["id"])), is_admin=duoc_phep(user, "kenh.sua"))
    tk = next((a for a in thay if a.id == account_id), None)
    if tk is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")
    chon = {x.strip() for x in (loai or "").split(",") if x.strip()} or None
    la = sorted((chon or set()) - set(kn.LOAI_DONG_THOI_GIAN))
    if la:
        raise HTTPException(422, f"loại không có: {', '.join(la)}")
    xem_cau_hinh = duoc_phep(user, "cau_hinh.sua")
    return {
        "account_id": str(account_id), "display_name": tk.display_name,
        "channel": tk.channel.value,
        "loai": {k: v for k, v in kn.LOAI_DONG_THOI_GIAN.items()
                 if xem_cau_hinh or k != "cau_hinh"},
        "su_kien": await kn.dong_thoi_gian(
            account_id, loai=chon, tu=_co_mui_gio(tu), den=_co_mui_gio(den),
            gioi_han=gioi_han, xem_cau_hinh=xem_cau_hinh, bo_qua=bo_qua),
    }


class TuyChonKenhIn(BaseModel):
    # "chung" = bỏ tuỳ chọn riêng, Trang theo cấu hình chung AN_BINH_LUAN_CO_SDT.
    an_binh_luan_co_sdt: Literal["bat", "tat", "chung"]


@router.put("/kenh/{account_id}/tuy-chon")
async def tuy_chon_kenh(account_id: UUID, body: TuyChonKenhIn,
                        user: dict = Depends(can_quyen("kenh.sua"))) -> dict[str, Any]:
    from agent.omnichannel.inbox.xu_ly_tin_vao import TUY_CHON_AN_BINH_LUAN

    r = await db.fetchrow("SELECT channel, display_name FROM channel_accounts WHERE id = $1",
                          account_id)
    if r is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")
    if r["channel"] not in (Channel.FACEBOOK.value, Channel.LEGACY_MESSENGER.value):
        # Chỉ Trang Facebook có bình luận dưới bài đăng đi vào hộp thư.
        raise HTTPException(422, "Chỉ Trang Facebook có tuỳ chọn ẩn bình luận")
    if body.an_binh_luan_co_sdt == "chung":
        await db.execute("UPDATE channel_accounts SET metadata = metadata - $2, "
                         "updated_at = now() WHERE id = $1", account_id, TUY_CHON_AN_BINH_LUAN)
    else:
        await db.execute(
            "UPDATE channel_accounts SET metadata = metadata || jsonb_build_object($2::text, "
            "$3::text), updated_at = now() WHERE id = $1",
            account_id, TUY_CHON_AN_BINH_LUAN, body.an_binh_luan_co_sdt)
    await kn.ghi_lich_su(dich_vu=r["channel"], truong=TUY_CHON_AN_BINH_LUAN,
                         hanh_dong="doi_tuy_chon", sua_boi=_actor(user),
                         account_id=account_id, doi_tuong=r["display_name"])
    await db.log_event("kenh.tuy_chon", actor=_actor(user), ref_id=account_id,
                       truong=TUY_CHON_AN_BINH_LUAN, gia_tri=body.an_binh_luan_co_sdt)
    return {"account_id": str(account_id), "an_binh_luan_co_sdt": body.an_binh_luan_co_sdt}

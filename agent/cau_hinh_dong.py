"""
Cấu hình động: giá trị khoá API lấy từ CSDL trước, `.env` sau.

VÌ SAO CÓ LỚP NÀY
-----------------
Khoá model, ERP, GHN từng chỉ đọc từ `.env` một lần lúc khởi động. Đổi khoá
là mở file, sửa tay, khởi động lại; gõ sai một ký tự thì agent im lặng
ngừng trả lời. Dashboard giờ là chỗ nhập khoá, và mọi chỗ cần khoá hỏi
đúng một hàm: `lay("GEMINI_API_KEY")`.

VÌ SAO `lay()` ĐỒNG BỘ
----------------------
Chỗ gọi nằm sâu trong `llm.py`, `erpnext.py`, `ghn.py` — nơi không có
`await` tiện tay. Nên bộ nhớ tiến trình được nạp một lần lúc khởi động
(`nap()`) và cập nhật ngay khi `dat()`/`xoa()`.

KHÔNG BAO GIỜ LỘ GIÁ TRỊ
------------------------
Nhật ký chỉ ghi TÊN khoá. `liet_ke()` trả bốn ký tự cuối cho khoá bí mật.
Giá trị đầy đủ không có đường nào ra khỏi tiến trình.
"""
from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from agent import danh_muc_dich_vu, db, lich_su_ket_noi, nhat_ky
from agent.ai_agent.bang_gia import PRICING
from agent.config import settings
from agent.omnichannel.automation import noi_dung_thong_bao_ai
from agent.security.credential_vault import (
    CredentialVault,
    InvalidCredentialCiphertext,
    InvalidMasterKeyConfiguration,
    SealedCredential,
    parse_master_keys,
)
from agent.tri_thuc import khoa_google

PHAM_VI = "cau-hinh"
PROVIDER_HOP_LE = ("gemini_api", "gemini", "anthropic", "vertex", "openai")
SHIPPING_PROVIDERS_VAN_HANH = ("ghn", "ghtk", "none")
GHN_API_URLS = (
    "https://dev-online-gateway.ghn.vn/shiip/public-api/v2",
    "https://online-gateway.ghn.vn/shiip/public-api/v2",
)
GHN_API_URL_PRODUCTION = GHN_API_URLS[1]
GHTK_API_URLS = (
    "https://services-staging.ghtklab.com",
    "https://services.giaohangtietkiem.vn",
)
GHTK_API_URL_PRODUCTION = GHTK_API_URLS[1]
_HOST_METADATA = frozenset({"169.254.169.254", "metadata.google.internal", "metadata.goog"})


@dataclass(frozen=True, slots=True)
class MoTa:
    khoa: str
    nhom: str
    nhan: str
    bi_mat: bool
    chon: tuple[str, ...] = ()
    y_nghia: str = ""


# ERP_LOAI cố ý VẮNG MẶT ở giai đoạn này (thuộc KN-05.2): bật ERP thật có thứ tự
# năm bước trong docs/deployment/van-hanh.md. SHIPPING_PROVIDER đã đưa vào quản lý động ở
# KN-05.1 nhưng CHỈ được thay đổi qua đường vòng đời có kiểm tra Production,
# kiểm tra kết nối thành công và xác nhận (PUT /api/ket-noi/van-chuyen/su-dung).
DANH_MUC: dict[str, MoTa] = {m.khoa: m for m in (
    MoTa("LLM_PROVIDER", "model", "Nhà cung cấp model", False, PROVIDER_HOP_LE,
         "gemini_api: chỉ cần API key từ Google AI Studio. gemini / vertex: cần "
         "dự án GCP và gcloud trên máy. anthropic: Claude trực tiếp. openai: OpenAI API."),
    MoTa("GEMINI_API_KEY", "model", "Gemini API key", True,
         y_nghia="Google AI Studio → Get API key. Dùng khi provider là gemini_api."),
    MoTa("ANTHROPIC_API_KEY", "model", "Anthropic API key", True,
         y_nghia="Dùng khi provider là anthropic."),
    MoTa("OPENAI_API_KEY", "model", "OpenAI API key", True,
         y_nghia="Dùng khi provider là openai."),
    MoTa("OPENAI_BASE_URL", "model", "OpenAI base URL", False,
         y_nghia="Mặc định https://api.openai.com/v1."),
    MoTa("MODEL_CHAT", "model", "Model trả lời khách", False),
    MoTa("MODEL_HARD", "model", "Model việc khó", False),
    MoTa("MODEL_CHEAP", "model", "Model việc rẻ", False),
    MoTa("ERPNEXT_URL", "erp", "ERPNext URL", False),
    MoTa("ERPNEXT_API_KEY", "erp", "ERPNext API key", True),
    MoTa("ERPNEXT_API_SECRET", "erp", "ERPNext API secret", True),
    MoTa("ERP_MA_KHO", "erp", "Mã kho ERP (Warehouse)", False,
         y_nghia="Tên kho trong ERPNext dùng để đọc tồn kho khả dụng (actual_qty - reserved_qty)."),
    MoTa("ERP_PRICELIST", "erp", "Bảng giá ERP (Price List)", False,
         y_nghia="Tên bảng giá bán lẻ trong ERPNext dùng để tra giá sản phẩm."),
    MoTa("SHIPPING_PROVIDER", "van_chuyen", "Đơn vị vận chuyển đang sử dụng", False,
         SHIPPING_PROVIDERS_VAN_HANH,
         "Đơn vị vận chuyển dùng để tạo vận đơn mới (ghn, ghtk hoặc none để ngừng sử dụng). "
         "Chỉ thay đổi qua nút Sử dụng / Ngừng sử dụng trên Dashboard sau khi kiểm tra kết nối Production."),
    MoTa("SHIPPING_WEBHOOK_SECRET", "van_chuyen", "Token bảo mật webhook vận chuyển", True,
         y_nghia="Bí mật xác thực ?token= cho webhook GHN/GHTK; lưu mã hóa trong CSDL và không hiển thị lại đầy đủ."),
    MoTa("GHN_API_URL", "van_chuyen", "Máy chủ API GHN", False, GHN_API_URLS,
         "Chọn đúng môi trường Sandbox (thử nghiệm) hoặc Production (thực tế) chính thức của GHN."),
    MoTa("GHN_TOKEN", "van_chuyen", "GHN token", True),
    MoTa("GHN_SHOP_ID", "van_chuyen", "GHN shop id", False),
    MoTa("GHTK_API_URL", "van_chuyen", "Máy chủ API GHTK", False, GHTK_API_URLS,
         "Chọn đúng môi trường Staging (thử nghiệm) hoặc Production (thực tế) chính thức của GHTK."),
    MoTa("GHTK_TOKEN", "van_chuyen", "GHTK token", True,
         y_nghia="Trang khách hàng GHTK → Thông tin cửa hàng → API Token."),
    MoTa("GHTK_MA_DOI_TAC", "van_chuyen", "GHTK mã đối tác (X-Client-Source)", False),
    MoTa("GHTK_KHO_ID", "van_chuyen", "GHTK mã kho lấy hàng", False,
         y_nghia="Trang GHTK → Sửa thông tin cửa hàng. Có mã kho thì không cần "
                 "điền địa chỉ lấy hàng bên dưới."),
    MoTa("GHTK_LAY_TEN", "van_chuyen", "GHTK lấy hàng: tên người giao", False),
    MoTa("GHTK_LAY_SDT", "van_chuyen", "GHTK lấy hàng: số điện thoại", False),
    MoTa("GHTK_LAY_DIA_CHI", "van_chuyen", "GHTK lấy hàng: số nhà, đường", False),
    MoTa("GHTK_LAY_TINH", "van_chuyen", "GHTK lấy hàng: tỉnh/thành", False),
    MoTa("GHTK_LAY_HUYEN", "van_chuyen", "GHTK lấy hàng: quận/huyện", False),
    MoTa("GHTK_LAY_PHUONG", "van_chuyen", "GHTK lấy hàng: phường/xã", False),
    MoTa("AN_BINH_LUAN_CO_SDT", "binh_luan", "Tự ẩn bình luận có số điện thoại", False,
         ("bat", "tat"),
         "Khách để lại SĐT dưới bài đăng thì ẩn bình luận ấy — người viết vẫn "
         "thấy, đối thủ không chép được số. Cần nối lại Trang để cấp quyền "
         "pages_manage_engagement."),
    MoTa("CSAT_BAT", "csat", "Hỏi khách chấm điểm sau khi giải quyết", False,
         ("bat", "tat"),
         "Bấm Đã giải quyết thì gửi khách một câu hỏi chấm 1–5. Ngoài cửa sổ "
         "nhắn tin thì không hỏi được — ghi lại trong nhật ký."),
    MoTa("THONG_BAO_AI", "bvdlcn", "Báo khách đang nói với trợ lý AI", False,
         ("bat", "tat"),
         "Tin đầu mỗi hội thoại agent trả lời kèm một câu: trợ lý AI, nhắn "
         "\"gặp nhân viên\" để gặp người, ảnh da là dữ liệu nhạy cảm. Nghĩa vụ "
         "theo Nghị định 356/2025 Điều 10 khoản 3 và Điều 6 khoản 4 — tắt thì "
         "bảng kiểm sẵn sàng sẽ cảnh báo."),
    MoTa("TIN_THONG_BAO_AI", "bvdlcn", "Nội dung thông báo minh bạch AI", False,
         y_nghia="Gửi kèm tin đầu MỖI hội thoại agent trả lời, không lặp lại trong "
                 "cùng hội thoại. {ten} = tên thương hiệu. Phải nói rõ là trợ lý AI, "
                 "đặt trong ngoặc kép một cụm gọi người mà hệ thống nhận ra (vd "
                 "\"gặp nhân viên\"), và nhắc dữ liệu da là nhạy cảm."),
    MoTa("SLA_NGUONG_CANH_BAO", "sla", "Cảnh báo sớm SLA khi đã dùng (%) thời gian", False,
         y_nghia="Số nguyên 10–95, mặc định 80: cảnh báo khi hội thoại đã dùng hết "
                 "80% thời gian cho phép — áp cho cả hạn phản hồi đầu lẫn hạn giải quyết."),
    MoTa("SLA_KHI_TRE", "sla", "Khi hội thoại trễ hạn SLA", False,
         ("bao", "bao_va_nang_uu_tien"),
         "bao: chỉ ghi sự kiện vi phạm cho chuông thông báo (mặc định). "
         "bao_va_nang_uu_tien: thêm nâng ưu tiên hội thoại một bậc để nó lên "
         "đầu hàng chờ — hạn SLA không bị rút thêm."),
    MoTa("VIETQR_BIN", "thanh_toan", "Mã BIN ngân hàng nhận tiền", False,
         y_nghia="6 chữ số theo NAPAS, ví dụ Vietcombank 970436, Techcombank "
                 "970407, MB 970422, ACB 970416, VPBank 970432."),
    MoTa("VIETQR_SO_TK", "thanh_toan", "Số tài khoản nhận tiền", False,
         y_nghia="Kiểm kỹ từng số: tiền khách quét QR chuyển thẳng vào tài khoản này."),
    MoTa("VIETQR_TEN_TK", "thanh_toan", "Tên chủ tài khoản", False,
         y_nghia="Chỉ để hiện cho khách đối chiếu — không nằm trong mã QR."),
    MoTa("MEDIA_LUU_NGAY", "media", "Giữ media khách gửi (ngày)", False,
         y_nghia="Số nguyên 1–3650, mặc định 180. Ảnh, video, tệp khách gửi đã tải "
                 "về máy chủ bị xoá khi lần gửi GẦN NHẤT của cùng nội dung đã quá "
                 "số ngày này. Hội thoại bị xoá thì media của nó đi theo ngay."),
    MoTa("MEDIA_TOI_DA_MB", "media", "Trần dung lượng một tệp media (MB)", False,
         y_nghia="Số nguyên 1–200, mặc định 25. Tệp lớn hơn không tải về — đánh dấu "
                 "'quá lớn', link gốc của hãng vẫn còn tới khi hết hạn."),
    # Ba tuỳ chọn thẻ phân loại — sửa ở khối riêng trong tab Thẻ phân loại
    # (21b-nhan-quan-ly.js), không ở ô chung `data-api-cac-nhom`: chúng là
    # công tắc vận hành, không phải khoá API cần nút "Kiểm tra".
    MoTa("NHAN_HIEN_THE_KHACH", "nhan", "Hiện thẻ khách hàng trên danh sách hội thoại",
         False, ("bat", "tat"),
         "Bật (mặc định): mỗi dòng hội thoại kèm thẻ khách hàng (VIP, Khách sỉ…) chỉ để xem."),
    MoTa("NHAN_TOI_DA_HOI_THOAI", "nhan", "Số thẻ tối đa trên một hội thoại", False,
         y_nghia="Số nguyên 1–10, mặc định 5. Gắn thẻ vượt số này bị từ chối kèm lý do."),
    MoTa("NHAN_NV_TAO_THE", "nhan", "Cho nhân viên tạo thẻ hội thoại mới khi gắn", False,
         ("bat", "tat"),
         "Tắt (mặc định): chỉ người có quyền sửa cấu hình tạo thẻ mới. Bật: ai gắn được "
         "thẻ hội thoại cũng tạo được thẻ hội thoại mới. Thẻ khách hàng luôn cần quyền cấu hình."),
    MoTa("PUBLIC_BASE_URL", "nen_tang", "Địa chỉ HTTPS công khai", False,
         y_nghia="Tên miền HTTPS công khai mà Meta, Zalo OA gọi webhook / OAuth callback "
                 "và website tải mã nhúng khung chat (ví dụ https://cskh.tenmien.vn)."),
    MoTa("META_APP_ID", "nen_tang", "Meta App ID", False,
         y_nghia="App ID trong Meta for Developers dùng chung để kết nối Facebook và Instagram qua OAuth."),
    MoTa("META_APP_SECRET", "nen_tang", "Meta App Secret", True,
         y_nghia="App Secret của ứng dụng Meta — chỉ dùng phía máy chủ, được mã hóa trong CSDL."),
    MoTa("ZALO_OA_APP_ID", "nen_tang", "Zalo OA App ID", False,
         y_nghia="App ID trong Zalo for Developers dùng chung để cấp quyền và kết nối Zalo OA qua OAuth."),
    MoTa("ZALO_OA_SECRET_KEY", "nen_tang", "Zalo OA Secret Key", True,
         y_nghia="Secret Key của ứng dụng Zalo — chỉ dùng phía máy chủ, được mã hóa trong CSDL."),
    MoTa("GOOGLE_SERVICE_ACCOUNT_JSON", "google", "Khoá service account Google (JSON)", True,
         y_nghia="Google Cloud Console → IAM → Service accounts → Keys → Add key → JSON. "
                 "Dán NGUYÊN tệp JSON. Bật Google Drive API và Google Sheets API cho dự án, "
                 "rồi chia sẻ tài liệu/thư mục cho email của service account (quyền Xem)."),
)}


class KhoaKhongHopLe(ValueError):
    """Khoá ngoài danh mục, hoặc giá trị không hợp lệ cho khoá đó."""


class VaultChuaSanSang(RuntimeError):
    """Máy chủ chưa có CREDENTIAL_MASTER_KEYS nên không mã hoá được."""


class LoiDocCauHinhCSDL(RuntimeError):
    """Không đọc hoặc không giải mã được cấu hình trong CSDL — không fallback im lặng về .env."""


class KhoBiMat:
    """Bảng `cau_hinh_bi_mat`. Tách lớp để test thay bằng kho giả."""

    async def doc_tat_ca(self) -> list[dict]:
        return await db.fetch(
            "SELECT khoa, key_version, nonce, ciphertext, sua_boi, sua_luc, "
            "kiem_luc, kiem_ket_qua FROM cau_hinh_bi_mat"
        )

    async def ghi(self, khoa: str, sealed: SealedCredential, sua_boi: str) -> None:
        await db.execute(
            """
            INSERT INTO cau_hinh_bi_mat
                (khoa, key_version, nonce, ciphertext, sua_boi, sua_luc)
            VALUES ($1, $2, $3, $4, $5, now())
            ON CONFLICT (khoa) DO UPDATE SET
                key_version = EXCLUDED.key_version, nonce = EXCLUDED.nonce,
                ciphertext = EXCLUDED.ciphertext, sua_boi = EXCLUDED.sua_boi,
                sua_luc = now(), kiem_luc = NULL, kiem_ket_qua = NULL
            """,
            khoa, sealed.key_version, sealed.nonce, sealed.ciphertext, sua_boi,
        )

    async def xoa(self, khoa: str) -> None:
        await db.execute("DELETE FROM cau_hinh_bi_mat WHERE khoa = $1", khoa)

    async def ghi_kiem(self, khoa: str, ket_qua: str) -> None:
        await db.execute(
            "UPDATE cau_hinh_bi_mat SET kiem_luc = now(), kiem_ket_qua = $2 "
            "WHERE khoa = $1",
            khoa, ket_qua,
        )


_kho: KhoBiMat = KhoBiMat()
_KHO_MAC_DINH = _kho
_gia_tri: dict[str, str] = {}
_meta: dict[str, dict[str, Any]] = {}
# Theo dõi lỗi đọc/giải mã CSDL để không bao giờ đánh đồng với "Chưa cấu hình" (KN-02.1).
_loi_doc: dict[str, str] = {}
_loi_nap_csdl: str | None = None
# Bản ghi thô (key_version, nonce, ciphertext) đã nạp từ CSDL theo từng pool/kho
# để phát hiện thay đổi hoặc xoá ghi đè giữa các tiến trình mà không huỷ cache vô ích (KN-08).
_raw_da_nap: dict[str, tuple[int, bytes, bytes]] = {}
# Giữ CHÍNH ĐỐI TƯỢNG, không giữ `id()` của nó: pool cũ bị dọn thì pool mới có
# thể nhận đúng địa chỉ ô nhớ ấy, và cấu hình của CSDL cũ ở lại, lúc có lúc không.
_CHUA_THAY_KHO = object()
_kho_da_thay: Any = _CHUA_THAY_KHO
_van_tay_vault: tuple[Any, ...] | None = None
_da_ghi_loi_giai_ma: dict[str, tuple[int, bytes, bytes]] = {}
_log = logging.getLogger("agent.cau_hinh_dong")


# Đường lui .env cho từng khoá, viết TƯỜNG MINH thay vì getattr(settings,
# khoa.lower()): tên trường gõ nhầm thì nổ lúc import chứ không lặng lẽ trả
# rỗng, và tests/unit/platform/test_ra_soat_ma_chet.py soi được rằng mỗi trường cấu hình
# có người đọc.
_DOC_ENV: dict[str, Callable[[], str]] = {
    "LLM_PROVIDER": lambda: settings.llm_provider,
    "GEMINI_API_KEY": lambda: settings.gemini_api_key,
    "ANTHROPIC_API_KEY": lambda: settings.anthropic_api_key,
    "OPENAI_API_KEY": lambda: settings.openai_api_key,
    "OPENAI_BASE_URL": lambda: settings.openai_base_url,
    "MODEL_CHAT": lambda: settings.model_chat,
    "MODEL_HARD": lambda: settings.model_hard,
    "MODEL_CHEAP": lambda: settings.model_cheap,
    "ERPNEXT_URL": lambda: settings.erpnext_url,
    "ERPNEXT_API_KEY": lambda: settings.erpnext_api_key,
    "ERPNEXT_API_SECRET": lambda: settings.erpnext_api_secret,
    "ERP_MA_KHO": lambda: settings.erp_ma_kho,
    "ERP_PRICELIST": lambda: settings.erp_pricelist,
    "SHIPPING_PROVIDER": lambda: settings.shipping_provider,
    "SHIPPING_WEBHOOK_SECRET": lambda: settings.shipping_webhook_secret,
    "GHN_API_URL": lambda: settings.ghn_api_url,
    "GHN_TOKEN": lambda: settings.ghn_token,
    "GHN_SHOP_ID": lambda: settings.ghn_shop_id,
    "GHTK_API_URL": lambda: settings.ghtk_api_url,
    "GHTK_TOKEN": lambda: settings.ghtk_token,
    "GHTK_MA_DOI_TAC": lambda: settings.ghtk_ma_doi_tac,
    "GHTK_KHO_ID": lambda: settings.ghtk_kho_id,
    "GHTK_LAY_TEN": lambda: settings.ghtk_lay_ten,
    "GHTK_LAY_SDT": lambda: settings.ghtk_lay_sdt,
    "GHTK_LAY_DIA_CHI": lambda: settings.ghtk_lay_dia_chi,
    "GHTK_LAY_TINH": lambda: settings.ghtk_lay_tinh,
    "GHTK_LAY_HUYEN": lambda: settings.ghtk_lay_huyen,
    "GHTK_LAY_PHUONG": lambda: settings.ghtk_lay_phuong,
    "AN_BINH_LUAN_CO_SDT": lambda: settings.an_binh_luan_co_sdt,
    "CSAT_BAT": lambda: settings.csat_bat,
    "THONG_BAO_AI": lambda: settings.thong_bao_ai,
    "TIN_THONG_BAO_AI": lambda: settings.tin_thong_bao_ai,
    "SLA_NGUONG_CANH_BAO": lambda: str(settings.sla_nguong_canh_bao),
    "SLA_KHI_TRE": lambda: settings.sla_khi_tre,
    "VIETQR_BIN": lambda: settings.vietqr_bin,
    "VIETQR_SO_TK": lambda: settings.vietqr_so_tk,
    "VIETQR_TEN_TK": lambda: settings.vietqr_ten_tk,
    "MEDIA_LUU_NGAY": lambda: str(settings.media_luu_ngay),
    "MEDIA_TOI_DA_MB": lambda: str(settings.media_toi_da_mb),
    "NHAN_HIEN_THE_KHACH": lambda: settings.nhan_hien_the_khach,
    "NHAN_TOI_DA_HOI_THOAI": lambda: str(settings.nhan_toi_da_hoi_thoai),
    "NHAN_NV_TAO_THE": lambda: settings.nhan_nv_tao_the,
    "PUBLIC_BASE_URL": lambda: settings.public_base_url,
    "META_APP_ID": lambda: settings.meta_app_id,
    "META_APP_SECRET": lambda: settings.meta_app_secret,
    "ZALO_OA_APP_ID": lambda: settings.zalo_oa_app_id,
    "ZALO_OA_SECRET_KEY": lambda: settings.zalo_oa_secret_key,
    "GOOGLE_SERVICE_ACCOUNT_JSON": lambda: settings.google_service_account_json,
}


def _tu_env(khoa: str) -> str:
    return str(_DOC_ENV[khoa]() or "")


def _vault() -> CredentialVault:
    try:
        return CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration as exc:
        raise VaultChuaSanSang(
            "Máy chủ chưa cấu hình CREDENTIAL_MASTER_KEYS nên không lưu được "
            "khoá. Xem hướng dẫn trong .env.example"
        ) from exc


def vault_san_sang() -> bool:
    try:
        _vault()
        return True
    except VaultChuaSanSang:
        return False


def _pham_vi(khoa: str) -> str:
    return f"{PHAM_VI}:{khoa}"


def co_nguon_csdl() -> bool:
    """Có pool Postgres thật hoặc kho cấu hình đang được tiêm (test)."""
    return _kho is not _KHO_MAC_DINH or getattr(db, "_pool", None) is not None


def _kho_hien_tai() -> Any:
    if _kho is not _KHO_MAC_DINH:
        return _kho
    return getattr(db, "_pool", None)


def _dong_bo_kho() -> None:
    """Nếu đổi pool CSDL hoặc kho giả giữa các test, gỡ dấu vết của kho cũ."""
    global _kho_da_thay, _van_tay_vault, _loi_nap_csdl
    hien_tai = _kho_hien_tai()
    if _kho_da_thay is not _CHUA_THAY_KHO and _kho_da_thay is not hien_tai:
        for k_cu in list(_raw_da_nap):
            _gia_tri.pop(k_cu, None)
            _meta.pop(k_cu, None)
            _loi_doc.pop(k_cu, None)
        _raw_da_nap.clear()
        _da_ghi_loi_giai_ma.clear()
        _van_tay_vault = None
        _loi_nap_csdl = None
    _kho_da_thay = hien_tai


def _dang_ky_bi_mat_truoc_khi_dung(bi_mat_moi: Iterable[str]) -> None:
    """Đăng ký cả bí mật cũ (còn in-flight) lẫn bí mật mới trước khi thay đổi RAM."""
    from agent import nhat_ky

    ds: list[str] = []
    for k, gt in _gia_tri.items():
        mo_ta = DANH_MUC.get(k)
        if mo_ta is not None and mo_ta.bi_mat and gt:
            ds.append(gt)
    for gt in bi_mat_moi:
        if gt:
            ds.append(gt)
    if ds:
        nhat_ky.dang_ky_bi_mat(ds)


def _khoa_trong_pham_vi(
    *, nhom: str | tuple[str, ...] | None = None, khoa: Iterable[str] | None = None
) -> set[str]:
    if khoa is not None:
        return {k for k in khoa if k in DANH_MUC}
    if nhom is not None:
        ds_nhom = {nhom} if isinstance(nhom, str) else set(nhom)
        return {k for k, m in DANH_MUC.items() if m.nhom in ds_nhom}
    return set(DANH_MUC)


def kiem_loi(
    *, nhom: str | tuple[str, ...] | None = None, khoa: Iterable[str] | None = None
) -> None:
    """Kiểm tra lỗi đọc/giải mã CSDL trong RAM (0 truy vấn) — ném lỗi thay vì fallback .env."""
    if _loi_nap_csdl:
        raise LoiDocCauHinhCSDL(_loi_nap_csdl)
    pham_vi = _khoa_trong_pham_vi(nhom=nhom, khoa=khoa)
    bi_loi = sorted(k for k in pham_vi if k in _loi_doc)
    if bi_loi:
        chi_tiet = _loi_doc[bi_loi[0]]
        raise LoiDocCauHinhCSDL(
            f"Không giải mã được cấu hình CSDL ({', '.join(bi_loi)}): {chi_tiet}"
        )


def loi_nhom(nhom: str) -> str | None:
    """Thông điệp lỗi đọc/giải mã CSDL đầu tiên của một nhóm cấu hình (nếu có)."""
    if _loi_nap_csdl:
        return _loi_nap_csdl
    for k in _khoa_trong_pham_vi(nhom=nhom):
        if k in _loi_doc:
            return f"{k}: {_loi_doc[k]}"
    return None


async def _nap_tu_kho(*, ep_giai_ma: bool, nem_loi_doc_bang: bool) -> set[str]:
    """Đọc toàn bộ `cau_hinh_bi_mat` trong 1 truy vấn và cập nhật RAM nhất quán."""
    global _loi_nap_csdl, _van_tay_vault
    if ep_giai_ma:
        _dong_bo_kho()
        # Khởi động / nạp ép: giữ hành vi cũ của nap() — xoá bộ đệm rồi nạp mới.
        _dang_ky_bi_mat_truoc_khi_dung(())
        _gia_tri.clear()
        _meta.clear()
        _loi_doc.clear()
        _raw_da_nap.clear()
        _da_ghi_loi_giai_ma.clear()
        _loi_nap_csdl = None
        _van_tay_vault = None

    try:
        rows = await _kho.doc_tat_ca()
    except Exception as exc:  # noqa: BLE001 — nap() không chặn khởi động; dong_bo() hỏng-đóng
        # Kèm cả thông điệp, không chỉ tên lớp: "OSError" một mình không nói
        # được là Postgres chưa lên hay bảng chưa migrate, và người đọc log
        # phải đoán. Bí mật không lọt: bộ lọc nhat_ky quét mọi dòng log.
        _loi_nap_csdl = f"Không đọc được bảng cấu hình CSDL ({type(exc).__name__})."
        _log.warning(
            "cau_hinh_dong: không đọc được bảng (%s: %s)",
            type(exc).__name__, exc,
        )
        if nem_loi_doc_bang:
            raise LoiDocCauHinhCSDL(_loi_nap_csdl) from exc
        return set()

    if not ep_giai_ma:
        # Chỉ chuyển dấu vết pool sau khi đọc CSDL thành công để lỗi đọc thoáng qua
        # không xoá nhầm trạng thái đang chạy trong RAM.
        _dong_bo_kho()

    raw_tu_db: dict[str, tuple[int, bytes, bytes]] = {}
    meta_tu_db: dict[str, dict[str, Any]] = {}
    for r in rows:
        khoa = str(r["khoa"])
        if khoa not in DANH_MUC:
            continue
        raw_tu_db[khoa] = (int(r["key_version"]), bytes(r["nonce"]), bytes(r["ciphertext"]))
        meta_tu_db[khoa] = {
            "sua_boi": r.get("sua_boi"), "sua_luc": r.get("sua_luc"),
            "kiem_luc": r.get("kiem_luc"), "kiem_ket_qua": r.get("kiem_ket_qua"),
        }

    vault_sig = (settings.credential_master_keys, settings.credential_active_key_version, id(_vault))
    if (
        not ep_giai_ma
        and _loi_nap_csdl is None
        and _van_tay_vault == vault_sig
        and raw_tu_db == _raw_da_nap
        and all((k in _gia_tri or k in _loi_doc) for k in raw_tu_db)
    ):
        # Không có khoá nào thêm/sửa/xoá: chỉ cập nhật metadata kiểm kết nối,
        # không giải mã lại và không huỷ cache client.
        _meta.update(meta_tu_db)
        return set()

    gia_tri_moi: dict[str, str] = {}
    loi_doc_moi: dict[str, str] = {}
    bi_mat_moi: list[str] = []
    giai_ma_hong_moi: list[tuple[str, tuple[int, bytes, bytes]]] = []

    if raw_tu_db:
        vault: CredentialVault | None
        try:
            vault = _vault()
        except VaultChuaSanSang:
            vault = None
            for k in raw_tu_db:
                loi_doc_moi[k] = (
                    "Thiếu khóa mã hóa chủ (CREDENTIAL_MASTER_KEYS) nên không giải mã được cấu hình trong CSDL."
                )
            _log.warning("cau_hinh_dong: có %d khoá trong CSDL nhưng vault chưa cấu hình", len(raw_tu_db))

        if vault is not None:
            for k, raw in raw_tu_db.items():
                if (
                    not ep_giai_ma
                    and _van_tay_vault == vault_sig
                    and _raw_da_nap.get(k) == raw
                    and k in _gia_tri
                    and k not in _loi_doc
                ):
                    gia_tri_moi[k] = _gia_tri[k]
                    continue
                try:
                    d = vault.decrypt_pham_vi(
                        SealedCredential(raw[0], raw[1], raw[2]),
                        pham_vi=_pham_vi(k),
                    )
                except InvalidCredentialCiphertext:
                    # Khoá chủ đổi hoặc bản mã hỏng. Không nuốt: san_sang đọc sự kiện
                    # này và trạng thái dịch vụ đánh dấu lỗi thay vì "Chưa cấu hình".
                    loi_doc_moi[k] = (
                        "Không giải mã được cấu hình đã lưu trong CSDL (khóa chủ đã đổi hoặc bản mã hỏng)."
                    )
                    if ep_giai_ma or _da_ghi_loi_giai_ma.get(k) != raw:
                        giai_ma_hong_moi.append((k, raw))
                    continue
                val = str(d.get("gia_tri") or "")
                gia_tri_moi[k] = val
                if DANH_MUC[k].bi_mat and val:
                    bi_mat_moi.append(val)

    cac_khoa_xoa = set(_raw_da_nap) - set(raw_tu_db)
    cac_khoa_xet = set(_raw_da_nap) | set(raw_tu_db)
    cac_khoa_doi: set[str] = set()
    for k in cac_khoa_xet:
        if k in cac_khoa_xoa:
            cac_khoa_doi.add(k)
        elif gia_tri_moi.get(k) != _gia_tri.get(k):
            cac_khoa_doi.add(k)
        elif (k in loi_doc_moi) != (k in _loi_doc):
            cac_khoa_doi.add(k)

    # Đăng ký bí mật mới VÀ giữ bí mật cũ trong bộ lọc log TRƯỚC khi đổi RAM.
    _dang_ky_bi_mat_truoc_khi_dung(bi_mat_moi)

    # Cập nhật nguyên tử toàn bộ bản chụp trong một bước đồng bộ (không await
    # giữa chừng) để coroutine song song không thấy provider mới trộn model/khoá cũ.
    for k_xoa in cac_khoa_xoa:
        _gia_tri.pop(k_xoa, None)
        _meta.pop(k_xoa, None)
        _loi_doc.pop(k_xoa, None)
        _da_ghi_loi_giai_ma.pop(k_xoa, None)
    for k_loi in loi_doc_moi:
        _gia_tri.pop(k_loi, None)
    _gia_tri.update(gia_tri_moi)
    _meta.update(meta_tu_db)
    for k_ok in gia_tri_moi:
        _loi_doc.pop(k_ok, None)
        _da_ghi_loi_giai_ma.pop(k_ok, None)
    _loi_doc.update(loi_doc_moi)
    _raw_da_nap.clear()
    _raw_da_nap.update(raw_tu_db)
    _loi_nap_csdl = None
    _van_tay_vault = vault_sig

    if cac_khoa_doi and not ep_giai_ma:
        _huy_cache_theo_khoa(cac_khoa_doi)

    for k_hong, raw_hong in giai_ma_hong_moi:
        await db.log_event("cau_hinh_api.giai_ma_hong", khoa=k_hong)
        _da_ghi_loi_giai_ma[k_hong] = raw_hong

    return cac_khoa_doi


async def nap() -> None:
    """Nạp toàn bộ bảng vào bộ nhớ. Không bao giờ chặn khởi động."""
    await _nap_tu_kho(ep_giai_ma=True, nem_loi_doc_bang=False)


async def dong_bo(
    *,
    nhom: str | tuple[str, ...] | None = None,
    khoa: Iterable[str] | None = None,
    nem_loi: bool = True,
) -> set[str]:
    """
    Đồng bộ cấu hình từ PostgreSQL vào RAM tiến trình trước đầu nghiệp vụ (KN-08).

    - Trả về tập khoá thực sự thay đổi (thêm/sửa/xoá/đổi trạng thái lỗi).
    - Không huỷ cache nếu dữ liệu CSDL không đổi.
    - Khi `nem_loi=True`, ném `LoiDocCauHinhCSDL` nếu đọc bảng thất bại hoặc có
      khoá trong phạm vi không giải mã được, tránh fallback im lặng về `.env`.
    """
    if not co_nguon_csdl():
        if nem_loi:
            kiem_loi(nhom=nhom, khoa=khoa)
        return set()
    da_doi = await _nap_tu_kho(ep_giai_ma=False, nem_loi_doc_bang=nem_loi)
    if nem_loi:
        kiem_loi(nhom=nhom, khoa=khoa)
    return da_doi


def loi_doc(khoa: str) -> str | None:
    """Thông điệp lỗi đọc/giải mã CSDL của một khoá (nếu có)."""
    _mo_ta(khoa)
    return _loi_doc.get(khoa) or _loi_nap_csdl


def loi_nap_csdl() -> str | None:
    """Lỗi ở mức đọc bảng cau_hinh_bi_mat trong lần nap() gần nhất."""
    return _loi_nap_csdl


def _mo_ta(khoa: str) -> MoTa:
    mo_ta = DANH_MUC.get(khoa)
    if mo_ta is None:
        raise KhoaKhongHopLe(f"khoá {khoa!r} không có trong danh mục")
    return mo_ta


def lay(khoa: str) -> str:
    """Giá trị hiện hành: CSDL trước, `.env` sau, rỗng nếu không đâu có.

    Với nhóm `nen_tang` và `SHIPPING_PROVIDER`, nếu bản ghi trong CSDL tồn tại
    nhưng lỗi giải mã (`khoa in _loi_doc`), trả rỗng (hỏng-đóng) để tuyệt đối
    không âm thầm fallback sang `.env` gây trộn app/bí mật hoặc bật nhầm hãng vận chuyển.
    """
    mo_ta = _mo_ta(khoa)
    if (mo_ta.nhom == "nen_tang" or khoa == "SHIPPING_PROVIDER") and khoa in _loi_doc:
        return ""
    v = _gia_tri.get(khoa, "")
    if v:
        return v
    return _tu_env(khoa)


def nguon(khoa: str) -> str:
    _mo_ta(khoa)
    if _gia_tri.get(khoa):
        return "csdl"
    if _tu_env(khoa):
        return "env"
    return "trong"


def _kiem_url_ket_noi(mo_ta: MoTa, url: str, *, chi_https: bool, chan_noi_bo: bool) -> str:
    """Kiểm định dạng URL và chặn đích metadata/SSRF trước khi gửi credential (KN-02.1)."""
    try:
        u = urlsplit(url)
    except ValueError as exc:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: URL không hợp lệ") from exc
    schemes = ("https",) if chi_https else ("http", "https")
    if u.scheme.lower() not in schemes:
        raise KhoaKhongHopLe(
            f"{mo_ta.nhan}: chỉ chấp nhận {'https://' if chi_https else 'http:// hoặc https://'}"
        )
    if u.username or u.password:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: không nhúng thông tin đăng nhập vào URL")
    host = (u.hostname or "").strip().lower()
    if not host:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: URL thiếu tên miền hoặc địa chỉ máy chủ")
    if host in _HOST_METADATA or host in ("0.0.0.0", "::"):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: địa chỉ đích không được phép")
    if chan_noi_bo and (
        host == "localhost" or host.endswith(".localhost") or host.endswith(".local")
        or host.endswith(".internal")
    ):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: không cho phép gửi khóa API tới địa chỉ nội bộ")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: địa chỉ IP đích không được phép")
    if chan_noi_bo and (ip.is_private or ip.is_loopback or ip.is_reserved):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: không cho phép gửi khóa API tới IP nội bộ")
    return url


def la_chuoi_che(gia_tri: str) -> bool:
    """Nhận diện chuỗi dấu chấm che bí mật (•••••••• hoặc ···abcd) để không lưu nhầm."""
    s = str(gia_tri or "").strip()
    if not s:
        return False
    return s.startswith("···") or all(ch in "•·*" for ch in s)


def kiem_gia_tri(khoa: str, gia_tri: str) -> str:
    mo_ta = _mo_ta(khoa)
    gia_tri = str(gia_tri or "").strip()
    if not gia_tri:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: giá trị trống")
    if mo_ta.bi_mat and la_chuoi_che(gia_tri):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: không được lưu chuỗi che bí mật làm khóa mới")
    if mo_ta.chon and gia_tri not in mo_ta.chon:
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: chỉ nhận {' | '.join(mo_ta.chon)}")
    if khoa == "OPENAI_BASE_URL":
        return _kiem_url_ket_noi(mo_ta, gia_tri, chi_https=True, chan_noi_bo=True)
    if khoa == "PUBLIC_BASE_URL":
        sach = _kiem_url_ket_noi(mo_ta, gia_tri, chi_https=True, chan_noi_bo=True)
        u = urlsplit(sach)
        if u.query or u.fragment:
            raise KhoaKhongHopLe(f"{mo_ta.nhan}: không chứa tham số query (?) hoặc dấu #")
        return sach.rstrip("/")
    if khoa in ("META_APP_ID", "ZALO_OA_APP_ID"):
        if (
            len(gia_tri) > 128
            or not gia_tri.isascii()
            or not all(ch.isalnum() or ch in "-_" for ch in gia_tri)
        ):
            raise KhoaKhongHopLe(f"{mo_ta.nhan}: chỉ chứa chữ, số, dấu gạch (-/_), không có khoảng trắng")
        return gia_tri
    if khoa in ("META_APP_SECRET", "ZALO_OA_SECRET_KEY"):
        if any(ch.isspace() for ch in gia_tri):
            raise KhoaKhongHopLe(f"{mo_ta.nhan}: không được chứa khoảng trắng hoặc ký tự xuống dòng")
        return gia_tri
    if khoa == "SHIPPING_WEBHOOK_SECRET":
        if (
            len(gia_tri) < 16
            or len(gia_tri) > 256
            or not gia_tri.isascii()
            or not all(ch.isalnum() or ch in "-_." for ch in gia_tri)
        ):
            raise KhoaKhongHopLe(
                f"{mo_ta.nhan}: tối thiểu 16 ký tự ASCII (chữ, số, -, _, .), không chứa khoảng trắng"
            )
        return gia_tri
    if khoa == "GOOGLE_SERVICE_ACCOUNT_JSON":
        # Kiểm hình dạng NGAY lúc lưu: dán nhầm khoá API (một chuỗi) thì lưu
        # vẫn "thành công", và đồng bộ chỉ hỏng ở lượt sau — cách xa chỗ gõ.
        try:
            khoa_google.kiem_khoa(gia_tri)
        except khoa_google.GoogleChuaCauHinh as exc:
            raise KhoaKhongHopLe(f"{mo_ta.nhan}: {exc}") from exc
        return gia_tri
    if khoa == "ERPNEXT_URL":
        return _kiem_url_ket_noi(mo_ta, gia_tri, chi_https=False, chan_noi_bo=False)
    if khoa == "SLA_NGUONG_CANH_BAO" and not (gia_tri.isdigit() and 10 <= int(gia_tri) <= 95):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: số nguyên từ 10 tới 95")
    if khoa == "MEDIA_LUU_NGAY" and not (gia_tri.isdigit() and 1 <= int(gia_tri) <= 3650):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: số nguyên từ 1 tới 3650")
    if khoa == "MEDIA_TOI_DA_MB" and not (gia_tri.isdigit() and 1 <= int(gia_tri) <= 200):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: số nguyên từ 1 tới 200")
    if khoa == "NHAN_TOI_DA_HOI_THOAI" and not (gia_tri.isdigit() and 1 <= int(gia_tri) <= 10):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: số nguyên từ 1 tới 10")
    if khoa == "VIETQR_BIN" and not (gia_tri.isdigit() and len(gia_tri) == 6):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: phải gồm đúng 6 chữ số")
    if khoa == "VIETQR_SO_TK" and not (gia_tri.isalnum() and gia_tri.isascii()
                                       and 6 <= len(gia_tri) <= 19):
        raise KhoaKhongHopLe(f"{mo_ta.nhan}: chỉ chữ và số, 6–19 ký tự, không khoảng trắng")
    if khoa == "TIN_THONG_BAO_AI":
        # Câu này HỨA với khách một lối thoát; lời hứa được giữ bằng mã
        # (`thong_bao_ai.khach_doi_gap_nguoi`). Để người sửa viết một cụm mã
        # không nhận ra là khách làm đúng hướng dẫn mà vẫn nói với máy.
        loi = noi_dung_thong_bao_ai.kiem_noi_dung(gia_tri)
        if loi:
            raise KhoaKhongHopLe(f"{mo_ta.nhan}: {loi}")
    if khoa.startswith("MODEL_"):
        if gia_tri not in PRICING:
            raise KhoaKhongHopLe(
                f"{mo_ta.nhan}: model {gia_tri!r} không có trong bảng giá; "
                f"nhận {', '.join(sorted(PRICING))}"
            )
    return gia_tri


@dataclass(frozen=True, slots=True)
class _CacheDiTheo:
    """Một bộ đệm phụ thuộc cấu hình, và khoá nào đổi thì nó hết giá trị."""

    huy: Callable[[], None]
    nhom: str = ""
    khoa: frozenset[str] = frozenset()
    tien_to: tuple[str, ...] = ()

    def chiu_anh_huong(self, khoa: str) -> bool:
        return (
            khoa in self.khoa
            or (bool(self.nhom) and DANH_MUC[khoa].nhom == self.nhom)
            or (bool(self.tien_to) and khoa.startswith(self.tien_to))
        )


_CACHE_DI_THEO: dict[str, _CacheDiTheo] = {}


def dang_ky_huy_cache(
    ten: str, huy: Callable[[], None], *,
    nhom: str = "", khoa: Iterable[str] = (), tien_to: tuple[str, ...] = (),
) -> None:
    """
    Module GIỮ bộ đệm tự khai "khoá nào đổi thì gọi tôi", ngay lúc được nạp.

    VÌ SAO ĐẢO CHIỀU
    ----------------
    Trước đây tệp này nhập ngược `llm`, `nha_may`, `google_api`, `ghn`,
    `registry` để xoá bộ đệm của chúng — mà cả năm đều đọc khoá từ đây, nên
    gần một phần tư hệ thống dính vào một vòng phụ thuộc.

    Không hỏng im lặng được: module CHƯA nạp thì chưa có bộ đệm nào để xoá;
    đã nạp thì đã đăng ký. Khai nhầm tên khoá, hay không khai khoá nào, thì
    nổ ngay lúc import chứ không âm thầm bỏ sót.
    """
    ds = frozenset(khoa)
    la = ds - set(DANH_MUC)
    if la:
        raise KeyError(f"dang_ky_huy_cache({ten!r}): khoá không có trong DANH_MUC: {sorted(la)}")
    muc = _CacheDiTheo(huy=huy, nhom=nhom, khoa=ds, tien_to=tien_to)
    if not any(muc.chiu_anh_huong(k) for k in DANH_MUC):
        raise ValueError(f"dang_ky_huy_cache({ten!r}): không khoá nào kích hoạt được")
    _CACHE_DI_THEO[ten] = muc


def _huy_cache_theo_khoa(cac_khoa: Iterable[str]) -> None:
    """Chỉ huỷ đúng những cache chịu ảnh hưởng của các khoá thực sự thay đổi (KN-08)."""
    ds = [k for k in cac_khoa if k in DANH_MUC]
    for muc in tuple(_CACHE_DI_THEO.values()):
        if any(muc.chiu_anh_huong(k) for k in ds):
            muc.huy()
    if any(DANH_MUC[k].bi_mat for k in ds):
        # Bộ lọc nhật ký nhớ danh sách bí mật một lần rồi dùng mãi. Không quên
        # ở đây thì khoá vừa dán không được che cho tới lần khởi động lại — và
        # đó đúng là lúc nó bị gọi nhiều nhất.
        nhat_ky.quen_bi_mat()


def _bi_mat_dang_nap() -> list[str]:
    """Giá trị các khoá bí mật đang giữ trong tiến trình — cho bộ che nhật ký."""
    return [gt for khoa, gt in _gia_tri.items()
            if (mo_ta := DANH_MUC.get(khoa)) is not None and mo_ta.bi_mat]


# Đăng ký ngay lúc nạp: tệp này là nơi DUY NHẤT bí mật vào tiến trình từ CSDL,
# nên chưa nạp nó thì cũng chưa có bí mật nào của nó để lộ.
nhat_ky.dang_ky_nguon_bi_mat("cau_hinh_dong", _bi_mat_dang_nap)


def _sau_khi_doi(khoa: str) -> None:
    _huy_cache_theo_khoa((khoa,))


async def dat(khoa: str, gia_tri: str, *, sua_boi: str) -> None:
    _dong_bo_kho()
    gia_tri = kiem_gia_tri(khoa, gia_tri)
    vault = _vault()
    sealed = vault.encrypt_pham_vi({"gia_tri": gia_tri}, pham_vi=_pham_vi(khoa))
    if _mo_ta(khoa).bi_mat:
        _dang_ky_bi_mat_truoc_khi_dung((gia_tri,))
    await _kho.ghi(khoa, sealed, sua_boi)
    _gia_tri[khoa] = gia_tri
    _loi_doc.pop(khoa, None)
    _da_ghi_loi_giai_ma.pop(khoa, None)
    _raw_da_nap[khoa] = (sealed.key_version, bytes(sealed.nonce), bytes(sealed.ciphertext))
    _meta[khoa] = {
        "sua_boi": sua_boi, "sua_luc": datetime.now(timezone.utc),
        "kiem_luc": None, "kiem_ket_qua": None,
    }
    # KHÔNG ghi giá trị vào nhật ký, kể cả khoá không bí mật — một danh sách
    # trắng "khoá nào in được" là một chỗ để lần sau thêm nhầm.
    await db.log_event("cau_hinh_api.doi", actor=sua_boi, khoa=khoa, nhom=_mo_ta(khoa).nhom)
    await _ghi_lich_su(khoa, "dat", sua_boi)
    _sau_khi_doi(khoa)


async def dat_nhom(cap: dict[str, str], *, sua_boi: str) -> list[str]:
    """
    Lưu nguyên tử nhiều khoá liên quan trong MỘT transaction PostgreSQL (KN-08).

    Tránh cửa sổ tiến trình khác đọc thấy provider mới trộn model hoặc API key cũ
    khi quản trị viên đổi đồng thời nhiều trường của một dịch vụ.
    """
    if not cap:
        return []
    _dong_bo_kho()
    chuan: list[tuple[str, str, SealedCredential]] = []
    vault = _vault()
    bi_mat_moi: list[str] = []
    for khoa, gt_tho in cap.items():
        gia_tri = kiem_gia_tri(khoa, gt_tho)
        sealed = vault.encrypt_pham_vi({"gia_tri": gia_tri}, pham_vi=_pham_vi(khoa))
        chuan.append((khoa, gia_tri, sealed))
        if _mo_ta(khoa).bi_mat:
            bi_mat_moi.append(gia_tri)

    _dang_ky_bi_mat_truoc_khi_dung(bi_mat_moi)

    if _kho is _KHO_MAC_DINH and getattr(db, "_pool", None) is not None:
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                for khoa, _gt, sealed in chuan:
                    await conn.execute(
                        """
                        INSERT INTO cau_hinh_bi_mat
                            (khoa, key_version, nonce, ciphertext, sua_boi, sua_luc)
                        VALUES ($1, $2, $3, $4, $5, now())
                        ON CONFLICT (khoa) DO UPDATE SET
                            key_version = EXCLUDED.key_version, nonce = EXCLUDED.nonce,
                            ciphertext = EXCLUDED.ciphertext, sua_boi = EXCLUDED.sua_boi,
                            sua_luc = now(), kiem_luc = NULL, kiem_ket_qua = NULL
                        """,
                        khoa, sealed.key_version, sealed.nonce, sealed.ciphertext, sua_boi,
                    )
    else:
        for khoa, _gt, sealed in chuan:
            await _kho.ghi(khoa, sealed, sua_boi)

    luc = datetime.now(timezone.utc)
    # Cập nhật toàn bộ nhóm trong RAM nguyên tử trước khi ghi sự kiện.
    for khoa, gia_tri, sealed in chuan:
        _gia_tri[khoa] = gia_tri
        _loi_doc.pop(khoa, None)
        _da_ghi_loi_giai_ma.pop(khoa, None)
        _raw_da_nap[khoa] = (sealed.key_version, bytes(sealed.nonce), bytes(sealed.ciphertext))
        _meta[khoa] = {
            "sua_boi": sua_boi, "sua_luc": luc,
            "kiem_luc": None, "kiem_ket_qua": None,
        }

    da_luu = [khoa for khoa, _, _ in chuan]
    for khoa in da_luu:
        await db.log_event("cau_hinh_api.doi", actor=sua_boi, khoa=khoa, nhom=_mo_ta(khoa).nhom)
        await _ghi_lich_su(khoa, "dat", sua_boi)
    _huy_cache_theo_khoa(da_luu)
    return da_luu


async def xoa(khoa: str, *, sua_boi: str) -> None:
    _dong_bo_kho()
    mo_ta = _mo_ta(khoa)
    if mo_ta.bi_mat and _gia_tri.get(khoa):
        _dang_ky_bi_mat_truoc_khi_dung(())
    await _kho.xoa(khoa)
    _gia_tri.pop(khoa, None)
    _loi_doc.pop(khoa, None)
    _da_ghi_loi_giai_ma.pop(khoa, None)
    _raw_da_nap.pop(khoa, None)
    _meta.pop(khoa, None)
    await db.log_event("cau_hinh_api.xoa", actor=sua_boi, khoa=khoa, nhom=mo_ta.nhom)
    await _ghi_lich_su(khoa, "xoa", sua_boi)
    _sau_khi_doi(khoa)


async def _ghi_lich_su(khoa: str, hanh_dong: str, sua_boi: str) -> None:
    """Lịch sử đổi cấu hình cho màn Kết nối & Tích hợp: chỉ các khoá kết nối, không giá trị."""
    dv = danh_muc_dich_vu.dich_vu_ket_noi_cua_khoa(khoa)
    if dv is None:
        return
    await lich_su_ket_noi.ghi_lich_su(
        dich_vu=dv, truong=khoa,
        hanh_dong=hanh_dong, sua_boi=sua_boi, bi_mat=_mo_ta(khoa).bi_mat)


async def ghi_ket_qua_kiem(khoa: str, ok: bool, chi_tiet: str) -> None:
    _mo_ta(khoa)
    if khoa not in _gia_tri:
        return  # chỉ ghi cho khoá đang lưu trong CSDL
    ket_qua = ("đạt: " if ok else "hỏng: ") + chi_tiet[:200]
    await _kho.ghi_kiem(khoa, ket_qua)
    _meta.setdefault(khoa, {})
    _meta[khoa]["kiem_luc"] = datetime.now(timezone.utc)
    _meta[khoa]["kiem_ket_qua"] = ket_qua


def duoi(gia_tri: str) -> str:
    return "···" + gia_tri[-4:] if len(gia_tri) >= 8 else "···"


def liet_ke() -> list[dict]:
    ra = []
    for mo_ta in DANH_MUC.values():
        v = lay(mo_ta.khoa)
        meta = _meta.get(mo_ta.khoa, {})
        ra.append({
            "khoa": mo_ta.khoa, "nhom": mo_ta.nhom, "nhan": mo_ta.nhan,
            "bi_mat": mo_ta.bi_mat, "chon": list(mo_ta.chon), "y_nghia": mo_ta.y_nghia,
            "da_dat": bool(v), "nguon": nguon(mo_ta.khoa), "loi_csdl": loi_doc(mo_ta.khoa),
            "hien": (duoi(v) if mo_ta.bi_mat else v) if v else "",
            "sua_boi": meta.get("sua_boi"),
            "sua_luc": meta["sua_luc"].isoformat() if meta.get("sua_luc") else None,
            "kiem_luc": meta["kiem_luc"].isoformat() if meta.get("kiem_luc") else None,
            "kiem_ket_qua": meta.get("kiem_ket_qua"),
        })
    return ra

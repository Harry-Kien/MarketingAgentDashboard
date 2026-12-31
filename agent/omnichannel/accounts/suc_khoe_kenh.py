"""
Sức khoẻ kênh: MỘT dòng xanh / vàng / đỏ cho mỗi kênh, kèm ĐÚNG MỘT việc cần làm.

VÌ SAO CẦN MÀN NÀY KHI ĐÃ CÓ "XÁC MINH PROVIDER" VÀ BÁO ĐỘNG
------------------------------------------------------------
Đo được 19.11.2026: quyền dữ liệu của Trang Facebook duy nhất còn 5 ngày.
Vòng canh token đã phát hiện từ ngày 18 và báo đúng — nhưng báo vào webhook
báo động và bảng `events`, hai chỗ chủ cửa hàng không mở. Màn Kết nối vẫn
hiện Trang ấy "Đang chạy" màu xanh. Tới hạn, tin Facebook sẽ ngừng về mà
màn hình vẫn xanh.

Tương tự: Zalo OA "active" mà chưa từng có webhook nào tới — trạng thái
`active` chỉ nói "token gọi được API", không nói "khách nhắn thì tin về".

Nên mỗi dòng ở đây trả lời ba câu người vận hành thật sự hỏi: tin khách có
đang về không, sắp hỏng gì không, và nếu có thì bấm nút nào.

VÌ SAO HÀM ĐÁNH GIÁ LÀ HÀM THUẦN
--------------------------------
Mọi luật xanh/vàng/đỏ nằm trong `danh_gia()`, không chạm CSDL hay mạng, để
test được từng trường hợp — và để không có lời gọi Graph nào trên đường mở
màn hình (29 Trang × debug_token = màn hình treo vài giây mỗi lần làm mới).
Số ngày còn lại của token lấy từ sự kiện mà vòng canh token đã ghi.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from agent.omnichannel.accounts import giai_thich_loi_kenh as gtl

# Kênh mà tin khách đi vào qua WEBHOOK do hãng gọi tới. Với các kênh này,
# "active" mà chưa từng nhận tin nào là chưa chứng minh được địa chỉ webhook
# khai bên hãng là đúng.
KENH_WEBHOOK = frozenset({"facebook", "instagram", "whatsapp", "zalo_oa"})
KENH_META = frozenset({"facebook", "instagram", "whatsapp"})
# Kênh Meta nối bằng ĐĂNG NHẬP Facebook — chỉ với chúng thì "đăng nhập lại" mới
# cấp được token mới. WhatsApp cũng của Meta nhưng token do người DÁN TAY: đưa
# nó tới nút đăng nhập Facebook là ngõ cụt (bấm thật trên trình duyệt 25.12.2026).
KENH_DANG_NHAP_META = frozenset({"facebook", "instagram"})

# Mã lỗi mà việc sửa DUY NHẤT là dán khoá khác. Xác minh lại bằng đúng cái khoá
# hỏng ấy thì vẫn hỏng — nút chính phải dẫn tới chỗ dán.
_MA_CAN_KHOA_MOI: dict[str, frozenset[str]] = {
    "telegram": frozenset({"telegram.token_sai_dang", "telegram.vong_keo_vo",
                           "provider.unauthorized", "provider.token_expired"}),
    "whatsapp": frozenset({"provider.unauthorized", "provider.token_expired"}),
}

# Cùng mốc với vòng canh token (agent/channels/suc_khoe_token_meta.py).
NGAY_BAO_TRUOC = 14

# Sự kiện token cũ hơn mốc này không còn phản ánh hiện tại: vòng canh chạy
# mỗi ngày, nên quá hai ngày không có sự kiện mới = token đã được cấp lại
# (hoặc vòng canh đã chết — chuyện đó có bảng sẵn sàng canh riêng).
SU_KIEN_TOKEN_SONG = timedelta(days=2)

XANH, VANG, DO, TAT = "xanh", "vang", "do", "tat"


@dataclass(frozen=True, slots=True)
class DongKenh:
    muc: str            # xanh | vang | do | tat
    viec: str           # một câu, người đọc hiểu không cần biết kỹ thuật
    # mã nút: dang_nhap_meta, quet_qr, doi_token, doi_token_whatsapp, xac_minh,
    # nhan_tin, nhan_thu, bat_lai, ""
    hanh_dong: str
    nhan_trang_thai: str = ""  # nhãn cụ thể theo tình trạng (rỗng -> dùng NHAN_TRANG_THAI_KET_NOI)


def _ngay(con_lai: float) -> str:
    n = max(0, int(con_lai))
    return "hôm nay" if n == 0 else f"{n} ngày"


def _danh_gia_zalo_degraded(ly_do: str, ma: str) -> DongKenh:
    """Phân biệt rõ lỗi Sidecar, mất mạng đang nối lại và lỗi chưa xác định cho Zalo cá nhân.

    Không bao giờ gắn `hanh_dong="quet_qr"` ở trạng thái `degraded`: phiên trong vault
    vẫn còn, quét QR chỉ dành cho `reauth_required` (hết phiên thật) hoặc `pending` (chưa đăng nhập).
    """
    from agent.omnichannel.accounts.zalo_session_keeper import la_loi_mang_zalo, la_loi_sidecar

    ma_sach = (ma or "").strip()
    if (
        ma_sach in {"zalo_personal.sidecar_khong_toi", "zalo_personal.lech_bi_mat_sidecar"}
        or (ma_sach == "provider.unreachable" and not la_loi_mang_zalo(ly_do))
        or la_loi_sidecar(ly_do)
        or "chữ ký sidecar" in ly_do.lower()
    ):
        viec = (
            "Sidecar Zalo chạy lệch bí mật cấu hình — khởi động lại sidecar, không cần quét QR."
            if ma_sach == "zalo_personal.lech_bi_mat_sidecar" or "chữ ký" in ly_do.lower()
            else "Mất kết nối dịch vụ Sidecar Zalo — phiên đăng nhập vẫn được giữ, không cần quét QR."
        )
        return DongKenh(DO, viec, "xac_minh", "Mất kết nối dịch vụ Sidecar")

    if (
        ma_sach in {
            "zalo_personal.mat_ket_noi_mang",
            "zalo_personal.disconnected",
            "zalo_personal.connecting",
            "provider.not_connected",
        }
        or la_loi_mang_zalo(ly_do)
    ):
        return DongKenh(
            VANG,
            "Mất kết nối mạng tới Zalo — hệ thống đang tự kết nối lại bằng phiên hiện có, không cần quét QR.",
            "xac_minh",
            "Mất kết nối mạng, đang kết nối lại",
        )

    return DongKenh(
        DO,
        ly_do or "Kết nối Zalo gián đoạn chưa rõ nguyên nhân — hệ thống vẫn giữ phiên và tiếp tục thử lại, không cần quét QR.",
        "xac_minh",
        "Lỗi kết nối",
    )


def danh_gia(
    *,
    channel: str,
    status: str,
    ly_do_hong: str | None = None,
    tin_vao_gan_nhat: datetime | None = None,
    token: dict[str, Any] | None = None,
    bay_gio: datetime | None = None,
    ma_loi: str | None = None,
) -> DongKenh:
    """
    `token`: sự kiện mới nhất của vòng canh token Meta cho tài khoản này —
    `{"kind": "meta.token_sap_het" | "meta.token_chet", "ngay_con_lai": float,
    "luc": datetime}` — hoặc None khi không có (token ổn, hoặc không phải Meta).

    `ma_loi`: mã của lần kiểm hỏng gần nhất. Cần nó để chọn ĐÚNG nút: cùng là
    `degraded` nhưng token sai hình dạng thì phải dán token khác, còn mạng rớt
    thì chỉ cần kiểm lại.
    """
    bay_gio = bay_gio or datetime.now(timezone.utc)
    st = str(status or "")
    meta = channel in KENH_DANG_NHAP_META
    ma = str(ma_loi or "").strip()

    if st == "disabled":
        if channel == "zalo_personal":
            return DongKenh(
                TAT,
                "Tạm ngắt do người dùng chủ động — không tự kết nối lại, phiên đăng nhập vẫn được giữ.",
                "bat_lai",
                "Tạm ngắt do người dùng chủ động",
            )
        return DongKenh(TAT, "Đang tạm ngắt — không nhận, không gửi tin.", "bat_lai")

    if st == "reauth_required":
        if channel == "zalo_personal":
            return DongKenh(
                DO,
                "Phiên đăng nhập Zalo đã hết hiệu lực — khách nhắn không vào. Quét lại mã QR.",
                "quet_qr",
                "Cần xác thực lại phiên đăng nhập",
            )
        if meta:
            return DongKenh(DO, "Mất quyền với Meta — đăng nhập Facebook lại để nối lại.",
                            "dang_nhap_meta")
        if channel == "whatsapp":
            return DongKenh(DO, "Meta không còn nhận access token của số WhatsApp này — khách "
                                "nhắn không vào. Lấy access token mới rồi dán vào.",
                            "doi_token_whatsapp")
        if channel == "telegram":
            # Không phải "xác minh lại": xác minh bằng token đã chết thì vẫn chết.
            return DongKenh(DO, "Bot token không còn dùng được — khách nhắn không vào. "
                                "Lấy token mới ở @BotFather rồi dán vào.", "doi_token")
        return DongKenh(DO, "Mất quyền với nhà cung cấp — kết nối lại tài khoản này.",
                        "xac_minh")

    if st in ("pending", "degraded"):
        # Adapter không kèm lời nào thì sổ sức khoẻ ghi chính cái mã vào chỗ lý
        # do. Mã không phải lời cho người vận hành — thay bằng câu đã dịch.
        ly_do = gtl.ly_do_that(ma, ly_do_hong)
        dich = gtl.tra(ma, kenh=channel)
        if channel == "zalo_personal":
            if st == "pending":
                return DongKenh(DO, ly_do or "Chưa đăng nhập Zalo — quét mã QR để kết nối.", "quet_qr")
            return _danh_gia_zalo_degraded(ly_do, ma)
        if st == "pending" and channel in ("facebook", "instagram"):
            return DongKenh(VANG, "Đã nối nhưng chưa bật nhận tin — bấm Nhận tin.",
                            "nhan_tin")
        muc = VANG if st == "pending" else DO
        if ma in _MA_CAN_KHOA_MOI.get(channel, ()):
            return DongKenh(muc, (dich.tieu_de if dich else "Khoá đã lưu không dùng được")
                            + " — dán khoá mới cho tài khoản này.",
                            "doi_token" if channel == "telegram" else "doi_token_whatsapp")
        return DongKenh(muc, ly_do or (dich.tieu_de + "." if dich else
                                       "Chưa xác minh được với nhà cung cấp."), "xac_minh")

    # --- active
    if meta and token and bay_gio - token["luc"] <= SU_KIEN_TOKEN_SONG:
        con = token.get("ngay_con_lai")
        if token.get("kind") == "meta.token_chet" or (con is not None and con <= 0):
            return DongKenh(DO, "Quyền Facebook ĐÃ HẾT — tin không về nữa. Đăng nhập Facebook lại.",
                            "dang_nhap_meta")
        if con is not None and con <= NGAY_BAO_TRUOC:
            return DongKenh(
                VANG if con > 3 else DO,
                f"Quyền Facebook còn {_ngay(con)} — đăng nhập Facebook lại để gia hạn 90 ngày.",
                "dang_nhap_meta")

    if channel in KENH_WEBHOOK and tin_vao_gan_nhat is None:
        return DongKenh(
            VANG,
            "Chưa nhận được tin khách nào — nhắn thử một tin vào kênh để chứng minh webhook đúng.",
            "nhan_thu")

    return DongKenh(XANH, "Đang nhận tin bình thường.", "")


def danh_gia_dia_chi_cong_khai(url: str | None) -> DongKenh:
    """Địa chỉ mà Meta/Zalo gọi webhook và OAuth quay về."""
    u = (url or "").strip()
    if not u.startswith("https://"):
        return DongKenh(DO, "Chưa có địa chỉ HTTPS công khai — Facebook, Instagram, WhatsApp, "
                            "Zalo OA không gọi tin vào được (Zalo cá nhân và web vẫn chạy).",
                        "")
    host = urlparse(u).hostname or ""
    if host.endswith("trycloudflare.com"):
        return DongKenh(VANG, "Địa chỉ TẠM (trycloudflare) — đổi mỗi lần tunnel chạy lại, mỗi "
                              "lần đổi phải khai lại webhook ở Meta/Zalo. Dùng tên miền cố định.",
                        "")
    return DongKenh(XANH, "Địa chỉ cố định — khai webhook một lần là xong.", "")


# ------------------------------------------------------------------ một trạng thái
#
# VÌ SAO CẦN MỘT TRẠNG THÁI HỢP NHẤT
# --------------------------------
# Màn Kết nối từng hiện BA nhãn cho cùng một tài khoản: pill "Sẵn sàng" lấy từ
# `status`, chấm đỏ ở Sức khoẻ kênh lấy từ `danh_gia()`, và "Kết nối thành
# công" ở thẻ plugin. Zalo cá nhân hiện "Sẵn sàng" trong khi Sức khoẻ ghi lỗi
# kết nối — người vận hành tin dòng xanh, vì nó to hơn (UX-20-01).
#
# Nay chỉ còn MỘT nhãn, suy ra từ đúng thứ `danh_gia()` đã kết luận, nên hai
# chỗ không thể nói ngược nhau. "Nền tảng hỗ trợ" (khả năng của adapter) và
# "đã cấu hình" KHÔNG phải trạng thái — chúng nằm ở phần chi tiết.

CHUA_KET_NOI, HOAT_DONG, TAM_NGAT, CAN_XAC_THUC, LOI = (
    "chua_ket_noi", "hoat_dong", "tam_ngat", "can_xac_thuc", "loi")
NHAN_TRANG_THAI_KET_NOI = {
    CHUA_KET_NOI: "Chưa kết nối",
    HOAT_DONG: "Hoạt động",
    TAM_NGAT: "Tạm ngắt",
    CAN_XAC_THUC: "Cần xác thực lại",
    LOI: "Lỗi",
}
# Nút đưa người dùng đi ĐĂNG NHẬP / QUÉT LẠI / DÁN KHOÁ MỚI — tức là mất quyền,
# không phải hỏng.
_HANH_DONG_XAC_THUC = frozenset({"dang_nhap_meta", "quet_qr", "doi_token", "doi_token_whatsapp"})


def trang_thai_ket_noi(*, status: str, muc: str, hanh_dong: str) -> str:
    """Trạng thái DUY NHẤT hiện cho người vận hành, suy từ kết luận của `danh_gia()`.

    Trạng thái lạ rơi về LỖI chứ không về "Chưa kết nối": xanh giả nguy hiểm
    hơn đỏ giả — đỏ thì người ta đi kiểm.
    """
    st = str(status or "")
    if st == "disabled":
        return TAM_NGAT
    if st == "reauth_required":
        return CAN_XAC_THUC
    if st == "pending":
        return CHUA_KET_NOI
    if st == "degraded":
        return LOI
    if st == "active":
        if muc == DO:
            # active mà đỏ: quyền Meta đã/sắp hết -> phải đăng nhập lại; còn
            # lại là hỏng thật.
            return CAN_XAC_THUC if hanh_dong in _HANH_DONG_XAC_THUC else LOI
        return HOAT_DONG
    return LOI

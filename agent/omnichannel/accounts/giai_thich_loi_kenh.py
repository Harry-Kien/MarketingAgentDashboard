"""
Dịch mã kỹ thuật của kênh sang lời người vận hành đọc được: chuyện gì, vì
sao, làm gì.

VÌ SAO CẦN
----------
Màn Kết nối từng hiện thẳng `reauth_required`, `degraded`, `provider.
unreachable`, `AccountAlreadyExists` (UX-20-05). Mã ấy đúng — nhưng một mã
không hành động được: `provider.unreachable` đúng cho cả "sidecar chưa bật",
"mạng chết" lẫn "token hết hạn", ba việc phải làm khác hẳn nhau. Người trực
thấy mã, không biết làm gì, đi hỏi — trong khi câu trả lời có thể viết sẵn.

VÌ SAO Ở MÁY CHỦ, KHÔNG Ở GIAO DIỆN
---------------------------------
Cùng lý do với `suc_khoe_kenh.py`: luật nằm ở một chỗ. Bảng ở giao diện thì
API (và nhật ký, và báo động) vẫn nói mã thô, hai nơi lệch nhau dần.

MÃ GỐC VẪN ĐI KÈM
-----------------
`ma` và `ly_do_goc` luôn trả lại, để giao diện đặt trong "Chi tiết nâng
cao": mã là thứ tra được trong tài liệu và nhắn cho người khác. Bỏ mã là
mất đường tra cứu.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class GiaiThich:
    tieu_de: str       # chuyện gì đang xảy ra — một câu ngắn
    nguyen_nhan: str   # vì sao thường xảy ra
    cach_sua: str      # bấm gì / làm gì


_META = frozenset({"facebook", "instagram", "whatsapp", "messenger"})

BANG: dict[str, GiaiThich] = {
    # --- trạng thái tài khoản (khi không có mã sự kiện nào rõ hơn)
    "pending": GiaiThich(
        "Tài khoản chưa hoàn tất kết nối",
        "Đã tạo tài khoản nhưng chưa xác minh thành công với nền tảng.",
        "Bấm nút hành động trên dòng tài khoản (Quét QR / Nhận tin / Xác minh lại)."),
    "degraded": GiaiThich(
        "Kết nối đang gián đoạn",
        "Lần kiểm gần nhất với nền tảng không thành công — tin có thể không vào hoặc không gửi ra.",
        "Bấm Kiểm tra kết nối. Vẫn lỗi thì xem lý do gốc trong Chi tiết nâng cao."),
    "reauth_required": GiaiThich(
        "Cần đăng nhập / cấp quyền lại",
        "Phiên đăng nhập hoặc quyền truy cập do nền tảng cấp đã hết hạn hay bị thu hồi.",
        "Bấm nút xác thực lại trên dòng tài khoản (Quét QR với Zalo cá nhân, "
        "Đăng nhập Facebook với Trang Meta)."),
    "disabled": GiaiThich(
        "Tài khoản đang tạm ngắt",
        "Có người đã chủ động tạm ngắt tài khoản này.",
        "Bấm Bật lại khi muốn nhận và gửi tin trở lại."),
    "disconnected": GiaiThich(
        "Mất kết nối với nền tảng",
        "Phiên làm việc bị ngắt — thường do mạng, do máy chủ khởi động lại hoặc phiên hết hạn.",
        "Bấm Kiểm tra kết nối; với Zalo cá nhân, quét lại mã QR nếu vẫn ngắt."),
    # --- kết quả xác minh với nền tảng
    # Lời CHUNG không được nhắc tới sidecar: chỉ Zalo cá nhân đi qua sidecar, và
    # câu này từng hiện cho cả Telegram — người ta đi tìm một tiến trình không có.
    # Phần riêng của Zalo cá nhân nằm ở hai bảng theo kênh bên dưới.
    "provider.unreachable": GiaiThich(
        "Không liên lạc được với nền tảng",
        "Máy chủ không ra được Internet tới nền tảng, nền tảng đang gián đoạn, "
        "hoặc khoá đã lưu của tài khoản không đọc được.",
        "Đợi ít phút rồi bấm Kiểm tra kết nối lại. Vẫn lỗi thì kiểm tra máy chủ có ra "
        "được Internet không."),
    "provider.unauthorized": GiaiThich(
        "Nền tảng từ chối thông tin đăng nhập",
        "Token / khoá bí mật sai, đã hết hạn hoặc đã bị thu hồi.",
        "Kết nối lại tài khoản để lấy token mới (đăng nhập lại hoặc nhập lại khoá)."),
    "telegram.ready": GiaiThich(
        "Bot Telegram đang nhận tin",
        "Hệ thống giữ một kết nối tới Telegram và nhận tin ngay khi khách nhắn cho bot.",
        "Không cần làm gì."),
    "telegram.token_sai_dang": GiaiThich(
        "Bot token không đúng hình dạng",
        "Chuỗi vừa dán không phải bot token — thường là dán nhầm tên bot hoặc đường link.",
        "Mở Telegram, nhắn @BotFather lệnh /mybots → chọn bot → API Token, rồi dán nguyên "
        "chuỗi dạng 123456789:AA… vào ô Bot token."),
    "telegram.trung_nguoi_nhan": GiaiThich(
        "Bot đang được một nơi khác nhận tin",
        "Mỗi bot Telegram chỉ một nơi nhận tin được. Một bản khác của hệ thống, hoặc một "
        "phần mềm khác dùng chung token, đang giành tin với hệ thống này.",
        "Tắt nơi kia, hoặc tạo một bot riêng ở @BotFather cho hệ thống này rồi dán token mới."),
    "telegram.vong_keo_vo": GiaiThich(
        "Vòng nhận tin của bot dừng liên tục",
        "Hệ thống dựng vòng nhận tin cho bot này nhưng nó dừng ngay, nhiều lần liền — "
        "thường do khoá của tài khoản không đọc được. Trong lúc này tin khách chưa vào.",
        "Vào Kết nối, dán lại bot token cho tài khoản này. Vẫn lỗi thì xem Nhật ký hệ thống, "
        "mục “Telegram”, để biết lỗi cụ thể."),
    "provider.token_expired": GiaiThich(
        "Token đã hết hạn",
        "Quyền truy cập do nền tảng cấp có thời hạn và đã quá hạn.",
        "Đăng nhập lại để gia hạn quyền."),
    "provider.rejected": GiaiThich(
        "Nền tảng từ chối yêu cầu",
        "Nền tảng trả lời nhưng không chấp nhận — thường do thiếu quyền hoặc cấu hình bên nền tảng.",
        "Đọc lý do gốc trong Chi tiết nâng cao, sửa cấu hình bên nền tảng rồi kiểm tra lại."),
    "provider.invalid_response": GiaiThich(
        "Nền tảng trả về dữ liệu không đọc được",
        "Nền tảng đổi định dạng hoặc đang lỗi tạm thời.",
        "Thử Kiểm tra kết nối sau ít phút; còn lỗi thì báo người quản trị kỹ thuật."),
    "provider.identity_missing": GiaiThich(
        "Chưa xác định được tài khoản trên nền tảng",
        "Nền tảng không trả về mã định danh (Page ID / OA ID / số điện thoại).",
        "Kiểm tra lại ID tài khoản đã nhập, rồi bấm Kiểm tra kết nối."),
    "provider.not_connected": GiaiThich(
        "Tài khoản chưa đăng nhập",
        "Chưa có phiên làm việc nào với nền tảng.",
        "Hoàn tất bước đăng nhập (Quét QR / Đăng nhập) cho tài khoản này."),
    "provider.verification_not_supported": GiaiThich(
        "Kênh này không có phép kiểm tự động",
        "Nền tảng không cho kiểm tra kết nối bằng một lời gọi chỉ đọc.",
        "Nhắn thử một tin vào kênh để chứng minh kết nối."),
    # --- Zalo cá nhân (sidecar)
    "zalo_personal.disconnected": GiaiThich(
        "Mất kết nối mạng, đang kết nối lại",
        "Phiên Zalo tạm ngắt kết nối hoặc Sidecar vừa khởi động lại; phiên trong kho vẫn còn.",
        "Đợi tối đa 1 phút để hệ thống tự khôi phục bằng phiên hiện có — KHÔNG cần quét QR."),
    "zalo_personal.mat_ket_noi_mang": GiaiThich(
        "Mất kết nối mạng, đang kết nối lại",
        "Dịch vụ Sidecar vẫn chạy nhưng kết nối mạng tới Zalo đang gián đoạn tạm thời.",
        "Đợi hệ thống tự kết nối lại trong vòng 1 phút (KHÔNG cần quét QR), hoặc bấm Kiểm tra kết nối."),
    "zalo_personal.loi_chua_xac_dinh": GiaiThich(
        "Kết nối Zalo gián đoạn chưa rõ nguyên nhân",
        "Sidecar trả về lỗi chưa phân loại — hệ thống không coi đây là hết hạn phiên và vẫn giữ phiên đăng nhập.",
        "Đợi nhịp tự khôi phục kế tiếp hoặc bấm Kiểm tra kết nối; xem lý do gốc trong Chi tiết nâng cao. KHÔNG cần quét QR."),
    "zalo_personal.can_quet_lai": GiaiThich(
        "Cần xác thực lại phiên đăng nhập",
        "Zalo đã đăng xuất hoặc thu hồi phiên này (đổi mật khẩu, đăng nhập nơi khác, hoặc hết hạn).",
        "Bấm Quét QR và quét bằng ứng dụng Zalo trên điện thoại."),
    "zalo_personal.qr_pending": GiaiThich(
        "Đang chờ quét mã QR",
        "Mã QR đã tạo nhưng chưa ai quét.",
        "Bấm Quét QR và quét bằng app Zalo trong khoảng hai phút."),
    "zalo_personal.qr_expired": GiaiThich(
        "Mã QR đã hết hạn",
        "Mã QR chỉ sống khoảng hai phút.",
        "Bấm Quét QR để lấy mã mới."),
    "zalo_personal.connecting": GiaiThich(
        "Đang kết nối lại Zalo cá nhân",
        "Sidecar đang khôi phục phiên đăng nhập hiện có.",
        "Đợi một phút rồi tải lại màn hình — không cần quét QR."),
    "zalo_personal.lech_bi_mat_sidecar": GiaiThich(
        "Mất kết nối dịch vụ Sidecar (lệch bí mật)",
        "Sidecar khởi động trước khi máy chủ đổi bí mật (ZALO_SIDECAR_SECRET).",
        "Khởi động lại sidecar Zalo — KHÔNG cần quét QR."),
    "zalo_personal.sidecar_khong_toi": GiaiThich(
        "Mất kết nối dịch vụ Sidecar",
        "Tiến trình Sidecar Zalo chưa chạy hoặc không phản hồi; phiên đăng nhập vẫn được giữ.",
        "Chờ watchdog tự bật lại hoặc chạy python -m scripts.integrations.chay_sidecar_zalo — KHÔNG cần quét QR."),
    # --- quyền Meta (vòng canh token)
    "meta.token_sap_het": GiaiThich(
        "Quyền Facebook sắp hết hạn",
        "Quyền dữ liệu Meta cấp cho Trang có thời hạn 90 ngày.",
        "Bấm Đăng nhập Facebook lại để gia hạn thêm 90 ngày."),
    "meta.token_chet": GiaiThich(
        "Quyền Facebook đã hết",
        "Quyền dữ liệu Meta đã hết hạn hoặc bị thu hồi — tin không còn về.",
        "Bấm Đăng nhập Facebook lại để nối lại Trang."),
    # --- lỗi nghiệp vụ khi thao tác
    "AccountAlreadyExists": GiaiThich(
        "Tài khoản này đã được kết nối trước đó",
        "Cùng một tài khoản trên nền tảng (cùng Page ID / OA ID / số) chỉ gắn được một lần.",
        "Tìm tài khoản ấy trong danh sách và bấm Kiểm tra kết nối thay vì tạo mới."),
    "AccountDisabled": GiaiThich(
        "Tài khoản đang tạm ngắt hoặc thiếu thông tin xác thực",
        "Tài khoản bị tạm ngắt, hoặc chưa có thông tin xác thực để hoạt động.",
        "Bật lại tài khoản, hoặc hoàn tất bước đăng nhập / nhập khoá."),
    "AccountNotFound": GiaiThich(
        "Không tìm thấy tài khoản kênh",
        "Tài khoản đã bị xoá hoặc bạn không có quyền xem nó.",
        "Tải lại màn hình Kết nối."),
}

# Mã chưa có trong bảng vẫn phải nói ĐƯỢC điều gì đó, theo họ của mã — không
# thì người dùng lại thấy đúng cái mã thô mà bảng này dựng ra để thay.
_THEO_TIEN_TO: tuple[tuple[str, GiaiThich], ...] = (
    ("provider.", GiaiThich(
        "Kiểm tra với nền tảng chưa thành công",
        "Nền tảng trả về một lỗi hệ thống chưa phân loại.",
        "Bấm Kiểm tra kết nối lại; còn lỗi thì gửi mã lỗi trong Chi tiết nâng cao cho "
        "người quản trị kỹ thuật.")),
    ("zalo_personal.", GiaiThich(
        "Zalo cá nhân báo trạng thái bất thường",
        "Sidecar Zalo gửi về một trạng thái chưa phân loại — phiên đăng nhập vẫn được giữ.",
        "Bấm Kiểm tra kết nối và xem lý do gốc trong Chi tiết nâng cao. Chỉ quét QR khi hệ thống báo cần xác thực lại.")),
)

# WhatsApp nối bằng token DÁN TAY, không qua đăng nhập Facebook. Gộp nó vào nhóm
# "meta" là chỉ người dùng tới một nút không cấp được token cho nó (ngõ cụt đo
# được 25.12.2026) — nên nó có dòng riêng, tra TRƯỚC dòng của nhóm.
_DAN_LAI_TOKEN_WHATSAPP = (
    "Lấy Access token mới ở Meta App Dashboard → WhatsApp → API Setup (dùng token của "
    "System User để khỏi hết hạn), rồi bấm Dán lại access token trên tài khoản này.")

# Nguyên nhân riêng theo KÊNH, khi lời chung nói sai chỗ cho kênh ấy.
_NGUYEN_NHAN_THEO_KENH: dict[tuple[str, str], str] = {
    ("provider.unreachable", "zalo_personal"): (
        "Sidecar Zalo cá nhân chưa chạy hoặc đã dừng — nó là tiến trình riêng, không tự "
        "lên sau khi khởi động máy."),
    ("provider.unreachable", "telegram"): (
        "Máy chủ không ra được Internet tới api.telegram.org, hoặc Telegram đang gián đoạn."),
    ("provider.unauthorized", "whatsapp"): (
        "Access token đã dán bị sai, đã hết hạn (token tạm thời chỉ sống khoảng một ngày) "
        "hoặc đã bị thu hồi."),
    ("provider.unauthorized", "telegram"): "Bot token sai hoặc đã bị thu hồi ở @BotFather.",
}

# Cách sửa riêng theo KÊNH cho những mã mà việc phải làm khác nhau giữa nền tảng.
_CACH_SUA_THEO_KENH: dict[tuple[str, str], str] = {
    ("provider.unauthorized", "whatsapp"): _DAN_LAI_TOKEN_WHATSAPP,
    ("provider.token_expired", "whatsapp"): _DAN_LAI_TOKEN_WHATSAPP,
    ("reauth_required", "whatsapp"): _DAN_LAI_TOKEN_WHATSAPP,
    ("provider.token_expired", "meta"): "Bấm Đăng nhập Facebook lại để gia hạn quyền.",
    ("provider.unauthorized", "meta"): "Bấm Đăng nhập Facebook lại để Meta cấp token mới.",
    ("provider.unauthorized", "zalo_oa"): "Kết nối lại Zalo OA bằng nút cấp quyền để lấy khoá mới.",
    ("provider.unreachable", "zalo_personal"): (
        "Bật sidecar Zalo cá nhân (python -m scripts.integrations.chay_sidecar_zalo) rồi bấm Kiểm tra kết nối — KHÔNG cần quét QR."),
    ("provider.not_connected", "zalo_personal"): (
        "Đợi hệ thống tự khôi phục phiên trong vòng 1 phút rồi bấm Kiểm tra kết nối — KHÔNG cần quét QR nếu phiên còn hiệu lực."),
    ("provider.unauthorized", "telegram"): (
        "Nhắn @BotFather lệnh /mybots → chọn bot → API Token để lấy token mới, rồi dán vào "
        "ô Bot token của tài khoản này."),
    ("reauth_required", "telegram"): (
        "Lấy bot token mới ở @BotFather (/mybots → API Token) rồi dán vào tài khoản này."),
    ("provider.unreachable", "telegram"): (
        "Kiểm tra máy chủ có ra được Internet tới api.telegram.org không rồi bấm Kiểm tra kết nối."),
    ("reauth_required", "meta"): "Bấm Đăng nhập Facebook lại để nối lại Trang.",
    ("reauth_required", "zalo_personal"): "Bấm Quét QR và quét bằng app Zalo trên điện thoại.",
}


def _nhom_kenh(kenh: str) -> str:
    return "meta" if kenh in _META else kenh


def tra(ma: str | None, *, kenh: str = "") -> GiaiThich | None:
    """Giải thích cho một mã; None khi mã rỗng. Mã lạ vẫn có câu theo họ của mã."""
    m = str(ma or "").strip()
    if not m:
        return None
    goc = BANG.get(m) or next((g for tien_to, g in _THEO_TIEN_TO if m.startswith(tien_to)), None)
    if goc is None:
        return None
    # Kênh cụ thể trước, nhóm sau: WhatsApp thuộc nhóm "meta" nhưng sửa khác hẳn.
    nhom = _nhom_kenh(kenh)
    nguyen_nhan = (_NGUYEN_NHAN_THEO_KENH.get((m, kenh))
                   or _NGUYEN_NHAN_THEO_KENH.get((m, nhom)) or goc.nguyen_nhan)
    cach_sua = (_CACH_SUA_THEO_KENH.get((m, kenh))
                or _CACH_SUA_THEO_KENH.get((m, nhom)) or goc.cach_sua)
    return GiaiThich(goc.tieu_de, nguyen_nhan, cach_sua)


def ly_do_that(ma: str | None, ly_do: str | None) -> str:
    """
    Lý do NỀN TẢNG nói, hoặc "" khi thứ được ghi làm lý do chỉ là chính cái mã.

    Adapter trả `provider.unauthorized` không kèm lời nào thì sổ sức khoẻ ghi
    mã vào chỗ lý do. In nó ra dưới nhãn "Lý do gốc từ nền tảng" là gán cho
    nền tảng một câu nó chưa từng nói.
    """
    goc = (ly_do or "").strip()
    return "" if goc == str(ma or "").strip() else goc


def giai_thich(ma: str | None, *, kenh: str = "", ly_do: str | None = None) -> dict[str, Any] | None:
    """Gói cho API: lời giải thích + mã gốc + lý do gốc (để ở Chi tiết nâng cao)."""
    g = tra(ma, kenh=kenh)
    if g is None:
        return None
    return {"ma": str(ma), "tieu_de": g.tieu_de, "nguyen_nhan": g.nguyen_nhan,
            "cach_sua": g.cach_sua, "ly_do_goc": ly_do_that(ma, ly_do)[:300] or None}


def cau_cho_nguoi(ma: str | None, *, kenh: str = "", ly_do: str | None = None) -> str:
    """
    MỘT câu cho chỗ chỉ có một dòng (chuông thông báo, toast): chuyện gì, làm
    gì, rồi mới tới mã.

    Mã đứng CUỐI chứ không bỏ: người vận hành đọc lời, người hỗ trợ cần mã để
    tra. Mã lạ thì giữ lời gốc — bịa một lời giải thích còn tệ hơn in mã.
    """
    m = str(ma or "").strip()
    goc = ly_do_that(m, ly_do)[:300]
    g = tra(m, kenh=kenh)
    if g is None:
        than = goc
    elif goc.casefold().startswith(g.tieu_de.casefold()):
        # Lý do do CHÍNH hệ thống viết (không phải nền tảng) đã mở đầu bằng tiêu
        # đề và tự nói cách sửa — ghép thêm là một câu nói hai lần (bấm thật
        # 25.12.2026: "Bot token không đúng hình dạng (Bot token không đúng…)").
        than = goc
    else:
        than = f"{g.tieu_de} ({goc}) — {g.cach_sua}" if goc else f"{g.tieu_de} — {g.cach_sua}"
    if not m:
        return than
    return f"{than} (mã: {m})" if than else f"mã: {m}"


# Bước xác thực lại của TỪNG kênh. Câu dùng chung "xác thực lại hoặc quét QR"
# đúng cho mỗi Zalo cá nhân: Telegram và WhatsApp không có mã QR nào để quét.
_XAC_THUC_LAI: dict[str, str] = {
    "zalo_personal": "Mở Kết nối, bấm Quét QR trên tài khoản này rồi quét bằng app Zalo.",
    "telegram": "Mở Kết nối, bấm Dán bot token mới (lấy ở @BotFather → /mybots → API Token).",
    "whatsapp": "Mở Kết nối, bấm Dán lại access token (lấy ở Meta App Dashboard → WhatsApp → API Setup).",
    "meta": "Mở Kết nối, bấm Đăng nhập Facebook rồi chọn lại Trang này.",
    "zalo_oa": "Mở Kết nối, bấm Kết nối lại Zalo OA rồi cấp quyền lại.",
}


def huong_dan_xac_thuc(kenh: str) -> str:
    """Gợi ý "bấm gì" cho thông báo kênh cần xác thực lại, đúng theo kênh."""
    return (_XAC_THUC_LAI.get(kenh) or _XAC_THUC_LAI.get(_nhom_kenh(kenh))
            or "Mở Kết nối, bấm Kiểm tra kết nối trên tài khoản này và làm theo hướng dẫn hiện ra.")


def cau_loi(ma: str, mac_dinh: str) -> str:
    """Một câu cho thông báo lỗi của API: lời gốc + cách sửa. Mã lạ: giữ lời gốc."""
    g = tra(ma)
    return f"{mac_dinh} — {g.cach_sua}" if g else mac_dinh

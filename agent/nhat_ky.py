"""
Che bí mật trong MỌI dòng nhật ký, bất kể ai ghi ra nó.

LỖI THẬT ĐÃ GẶP (03.09.2026)
----------------------------
`httpx` ghi URL ĐẦY ĐỦ kèm query string ở mức INFO, và không ai tắt nó.
Bộ kiểm sức khoẻ token Meta gọi:

    GET https://graph.facebook.com/v23.0/debug_token
        ?input_token=EAAxxxxxxxx…        ← token trang của khách
        &access_token=<app_id>|…         ← token ứng dụng

Cả hai đi thẳng vào log. Mỗi lần canh gác chạy là một lần nữa. Không lỗi,
không cảnh báo — đúng kiểu hỏng im lặng repo này ghét nhất, và lần này thứ
rò ra là bí mật.

Log không nằm yên một chỗ: nó được chụp màn hình, dán vào issue, gửi kèm
khi nhờ người khác xem giúp, và gom về máy chủ log tập trung. Một token
trong log phải coi như đã lộ.

HAI LỚP, VÌ MỘT LỚP SẼ HỎNG
---------------------------
1. `httpx` hạ xuống WARNING — bịt đúng đường đang rò. Lời gọi ERP đã có
   nhật ký riêng của `Cong`, nên không mất gì.

2. Bộ lọc che, gắn vào mọi handler — bắt cả những đường CHƯA BIẾT. Thư
   viện mới thêm vào ngày mai cũng ghi URL, và lúc đó không ai nhớ tệp này
   tồn tại. Lớp 2 làm việc mà không cần ai nhớ.

VÌ SAO CHE CẢ GIÁ TRỊ, KHÔNG CHỈ CHE THEO TÊN THAM SỐ
-----------------------------------------------------
Che theo tên (`access_token=…`) chỉ bắt được bí mật nằm trong query string.
Bí mật còn lọt ra qua thân JSON, qua header in trong traceback, qua một
`print(cfg)` nào đó. Nên lớp thứ hai quét CHÍNH GIÁ TRỊ bí mật đang cấu
hình: chuỗi ấy xuất hiện ở đâu trong dòng log cũng bị thay.

HAI NGUỒN BÍ MẬT
----------------
Danh sách giá trị cần che lấy từ `settings` (thêm khoá vào settings với tên
mang "token"/"key"/"secret"… là nó tự vào danh sách) VÀ từ `cau_hinh_dong`
(khoá người nhập trên dashboard, nằm trong CSDL chứ không có trong
`settings`). Bỏ nguồn thứ hai là khoá mới dán không được che dòng nào.
Danh sách được nhớ lại, nên `cau_hinh_dong` gọi `quen_bi_mat()` mỗi lần đổi.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
import logging
import re

# Tham số query mang bí mật. Danh sách CÓ CHỌN LỌC, không quét mọi thứ có
# chữ "key": `?fields=["item_code"]` của ERPNext chứa "code", và che nhầm
# nó thì nhật ký gỡ lỗi mất hết giá trị.
_THAM_SO_BI_MAT = (
    "access_token", "input_token", "refresh_token", "id_token",
    "api_key", "api_secret", "client_secret", "app_secret",
    "password", "passwd", "pwd", "secret", "token",
    "signature", "sig", "auth", "credential",
)

_QUERY_RE = re.compile(
    r"(?i)\b(" + "|".join(_THAM_SO_BI_MAT) + r")=([^&\s\"'|]+)"
)

# Bí mật nhét trong URL kiểu `https://user:matkhau@host`. Chỉ che phần mật
# khẩu — giữ tên người dùng lại thì dòng log còn nói được nó đi đâu.
_URL_AUTH_RE = re.compile(r"(?i)(://[^:/\s]+):([^@/\s]+)@")

# `Authorization: Bearer …` và họ hàng.
_HEADER_RE = re.compile(
    r"(?i)\b(bearer|basic|token)\s+([A-Za-z0-9._\-+/=]{8,})"
)

# Telegram đặt bot token NGAY TRONG ĐƯỜNG DẪN (`/bot<id>:<bí mật>/<method>`),
# nên bộ che theo tên tham số ở trên không thấy nó. Giữ lại id bot — không
# phải bí mật, và là thứ duy nhất nói được dòng log thuộc về bot nào.
_BOT_TELEGRAM_RE = re.compile(r"\bbot(\d{3,}):[A-Za-z0-9_-]{20,}")

CHE = "<đã che>"

# Giá trị bí mật ngắn hơn ngần này thì không quét: chuỗi 6 ký tự dễ trùng
# với một từ bình thường trong dòng log, và che nhầm còn tệ hơn không che.
_DAI_TOI_THIEU = 8

# Dòng log dài hơn ngần này thì bỏ qua bước quét theo giá trị. Traceback
# nhiều nghìn ký tự nhân với chục bí mật là công vô ích trên đường nóng;
# bước che theo TÊN THAM SỐ ở trên vẫn chạy cho mọi độ dài.
_DAI_TOI_DA_QUET_GIA_TRI = 20_000

# Giữ các bí mật động từng nạp trong tiến trình để nghiệp vụ đang chạy dở
# (in-flight) ghi log sau khi đổi cấu hình vẫn không làm lộ khoá cũ (KN-08).
# Giới hạn FIFO để tiến trình chạy dài không tích lũy bộ nhớ vô hạn.
_TOI_DA_BI_MAT_LICH_SU = 256
_BI_MAT_DA_THAY: dict[str, None] = {}


def che(van_ban: str, gia_tri_bi_mat: tuple[str, ...] = ()) -> str:
    """Che bí mật trong một chuỗi. Tách riêng để test được mà không cần log."""
    if not van_ban:
        return van_ban
    ra = _QUERY_RE.sub(lambda m: f"{m.group(1)}={CHE}", van_ban)
    ra = _URL_AUTH_RE.sub(lambda m: f"{m.group(1)}:{CHE}@", ra)
    ra = _HEADER_RE.sub(lambda m: f"{m.group(1)} {CHE}", ra)
    ra = _BOT_TELEGRAM_RE.sub(lambda m: f"bot{m.group(1)}:{CHE}", ra)
    if gia_tri_bi_mat and len(ra) <= _DAI_TOI_DA_QUET_GIA_TRI:
        for bm in gia_tri_bi_mat:
            if bm in ra:
                ra = ra.replace(bm, CHE)
    return ra


# Nơi khác giữ bí mật thì tự khai ở đây, thay vì tệp này nhập ngược từng nơi:
# bộ che phải nằm DƯỚI mọi module, vì module nào cũng ghi log.
_NGUON_BI_MAT: dict[str, Callable[[], Iterable[str]]] = {}


def dang_ky_nguon_bi_mat(ten: str, doc: Callable[[], Iterable[str]]) -> None:
    """Khai một nguồn bí mật (hàm trả các giá trị đang giữ) cho bộ che."""
    _NGUON_BI_MAT[ten] = doc
    LocBiMat._bi_mat = None


def _gia_tri_bi_mat() -> tuple[str, ...]:
    """
    Các giá trị bí mật đang cấu hình, đủ dài để quét an toàn.

    HAI NGUỒN, vì bí mật giờ vào hệ thống bằng hai đường.

    1. `settings` — đọc qua `getattr` chứ không liệt kê cứng: thêm một khoá
       vào `settings` mà quên thêm vào đây là bí mật đó không được che, và
       không ai biết. Duyệt theo TÊN TRƯỜNG thì khoá mới tự vào danh sách
       nếu tên nó mang một trong các từ khoá.

    2. `cau_hinh_dong` — khoá người nhập trên dashboard KHÔNG có trong
       `settings` (nó nằm trong CSDL, `.env` chỉ là đường lui). Bỏ nguồn này
       là đúng những khoá mới nhất — thứ vừa được dán vào và đang được gọi
       nhiều nhất — không được che dòng nào. `bi_mat` lấy từ `DANH_MUC` chứ
       không đoán theo tên: URL ERPNext cũng có chữ "key" trong khoá kề bên,
       và che nhầm một URL là mất khả năng gỡ lỗi.

    Nhập trễ và nuốt mọi lỗi: hàm này chạy trên đường ghi log, nên nó không
    bao giờ được phép làm hỏng chính việc ghi log.
    """
    ra: set[str] = set()

    try:
        from agent.config import settings

        for ten in dir(settings):
            if ten.startswith("_"):
                continue
            if not any(t in ten.lower() for t in
                       ("secret", "token", "key", "password", "mat_khau")):
                continue
            try:
                gt = getattr(settings, ten)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(gt, str) and len(gt) >= _DAI_TOI_THIEU:
                ra.add(gt)
    except Exception:  # noqa: BLE001
        pass

    try:
        for nguon in tuple(_NGUON_BI_MAT.values()):
            for gt in nguon():
                if isinstance(gt, str) and len(gt) >= _DAI_TOI_THIEU:
                    ra.add(gt)
    except Exception:  # noqa: BLE001
        pass

    for gt in _BI_MAT_DA_THAY:
        if len(gt) >= _DAI_TOI_THIEU:
            ra.add(gt)

    return tuple(ra)


def dang_ky_bi_mat(gia_tri: Iterable[str]) -> None:
    """Đăng ký bí mật mới vào danh sách che TRƯỚC khi dùng, giữ bí mật cũ còn in-flight."""
    doi = False
    for gt in gia_tri:
        if not isinstance(gt, str) or len(gt) < _DAI_TOI_THIEU:
            continue
        if gt in _BI_MAT_DA_THAY:
            _BI_MAT_DA_THAY.pop(gt, None)
        else:
            doi = True
        _BI_MAT_DA_THAY[gt] = None
        while len(_BI_MAT_DA_THAY) > _TOI_DA_BI_MAT_LICH_SU:
            _BI_MAT_DA_THAY.pop(next(iter(_BI_MAT_DA_THAY)))
    if doi:
        LocBiMat._bi_mat = None


class LocBiMat(logging.Filter):
    """
    Bộ lọc che bí mật, gắn vào HANDLER chứ không gắn vào logger.

    Bộ lọc gắn trên một logger CHỈ thấy bản ghi log thẳng vào logger đó —
    bản ghi từ logger con đi lên handler mà không qua nó. Gắn vào handler
    thì mọi bản ghi chạm tới handler ấy đều bị soi, kể cả của thư viện
    chưa ai nghĩ tới.
    """

    # Bộ nhớ đệm nằm ở LỚP chứ không ở thể hiện: `dung_nhat_ky()` dựng một
    # `LocBiMat` mới mỗi lần gọi và gắn nó vào nhiều handler, nên xoá theo
    # thể hiện thì `quen_bi_mat()` phải đi tìm lại từng bộ lọc đã gắn ở đâu.
    # Một chỗ để đặt lại là một chỗ không quên được.
    _bi_mat: tuple[str, ...] | None = None

    @property
    def bi_mat(self) -> tuple[str, ...]:
        # Đọc trễ: bộ lọc được dựng lúc khởi động, có thể TRƯỚC khi .env
        # nạp xong. Đọc ngay lúc dựng thì danh sách rỗng vĩnh viễn.
        if LocBiMat._bi_mat is None:
            LocBiMat._bi_mat = _gia_tri_bi_mat()
        return LocBiMat._bi_mat

    def filter(self, record: logging.LogRecord) -> bool:
        bm = self.bi_mat
        try:
            # Dựng chuỗi cuối rồi che MỘT LẦN, thay vì che riêng `msg` và
            # từng phần tử `args`. Bí mật có thể bị cắt đôi giữa mẫu định
            # dạng và tham số — che từng mảnh thì không mảnh nào khớp.
            noi_dung = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        sach = che(noi_dung, bm)
        if sach != noi_dung:
            record.msg = sach
            record.args = ()
        # Traceback cũng chứa URL đầy đủ khi httpx ném lỗi.
        if record.exc_text:
            record.exc_text = che(record.exc_text, bm)
        return True


def quen_bi_mat() -> None:
    """
    Quên danh sách bí mật đã ghi nhớ; lần ghi log kế tiếp đọc lại.

    Gọi khi cấu hình động đổi. Danh sách được nhớ một lần rồi dùng mãi (đọc
    lại mỗi dòng log là quá đắt trên đường nóng), nên khoá vừa dán trên
    dashboard sẽ KHÔNG được che cho tới lần khởi động lại — đúng lúc nó bị
    gọi nhiều nhất, và không có gì báo cho ai biết.
    """
    LocBiMat._bi_mat = None


def dung_nhat_ky() -> None:
    """
    Cài bộ lọc và hạ mức ồn. Gọi MỘT LẦN lúc khởi động ứng dụng.

    An toàn khi gọi lại: uvicorn dựng handler của nó sau khi ứng dụng khởi
    động, nên hàm này còn được gọi lại từ `main.py` để quét lượt nữa.
    """
    # `httpx` ghi URL đầy đủ ở INFO — đúng đường đã rò token Meta. Lời gọi
    # ERP đã có nhật ký riêng trong `Cong`, nên hạ xuống WARNING không mất
    # thông tin nào đang được dùng.
    # `httpx2`/`httpcore2` là gói KHÁC (mcp 2.0 dùng nó, không dùng httpx), có
    # cây logger riêng — hạ `httpx` không hạ nó. Bỏ sót là URL máy chủ MCP vào
    # log ở INFO, mà URL ấy hoàn toàn có thể mang `?key=…` do người vận hành dán.
    for ten in ("httpx", "httpcore", "httpx2", "httpcore2"):
        logging.getLogger(ten).setLevel(logging.WARNING)

    loc = LocBiMat()
    for logger in [logging.getLogger()] + [
        logging.getLogger(t) for t in list(logging.root.manager.loggerDict)
    ]:
        for h in getattr(logger, "handlers", []):
            if not any(isinstance(f, LocBiMat) for f in h.filters):
                h.addFilter(loc)

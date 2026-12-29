"""
Kết nối Facebook / Instagram bằng ĐĂNG NHẬP, không phải dán token.

VÌ SAO LỚP NÀY TỒN TẠI
----------------------
Cách cũ: người vận hành mở Meta Dashboard, tìm App Secret, tìm đúng Trang,
bấm Generate Token, copy chuỗi 200 ký tự, quay lại dashboard dán vào đúng ô
— rồi lặp lại cho từng Trang.

Sáu thao tác và bốn chỗ có thể sai cho MỖI Trang. Và sai không nổ:
credential vẫn được mã hoá và lưu, tài khoản vẫn hiện trên dashboard, chỉ
có tin khách là không bao giờ tới. Có thể nhiều ngày sau mới ai đó nhận ra.

OAuth đổi chuyện đó thành: bấm một nút, chọn Trang, xong. Token đi thẳng từ
Meta vào vault và KHÔNG BAO GIỜ hiện trên màn hình.

RANH GIỚI BÍ MẬT
----------------
`app_secret` chỉ dùng ở bước đổi code lấy token, chạy phía máy chủ. Nó
KHÔNG BAO GIỜ được đưa vào URL trình duyệt — URL nằm trong lịch sử duyệt
web, trong log proxy, và trong ảnh chụp màn hình.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import time
import urllib.parse
from typing import TYPE_CHECKING, Any

from agent.core.tls import ngu_canh_tls
from agent import cau_hinh_dong, nhat_ky
from agent.config import settings

logger = logging.getLogger(__name__)

# Quyền tối thiểu để nhận và trả lời tin nhắn Trang.
#
# Thiếu `pages_messaging` là nối xong nhưng không nhắn được — và lỗi ấy chỉ
# lộ ra đúng lúc khách nhắn tới. Xin dư quyền cũng không tốt: App Review khó
# qua hơn, và người dùng thấy màn hình cấp quyền dài thì ngần ngại.
QUYEN = (
    "pages_show_list",        # liệt kê Trang người dùng quản lý
    "pages_messaging",        # nhận và gửi tin nhắn
    "pages_manage_metadata",  # đăng ký webhook cho Trang
    # Bình luận dưới bài đăng vào inbox (webhook `feed`), và ẩn bình luận
    # có số điện thoại. Trang nối TRƯỚC khi thêm hai quyền này phải nối lại
    # để Meta hỏi cấp thêm — Meta không tự mở rộng quyền đã cấp.
    "pages_read_engagement",
    "pages_manage_engagement",
    "instagram_basic",        # đọc tài khoản Instagram liên kết Trang
    "instagram_manage_messages",
)

# Phiên bản Graph API dùng cho luồng OAuth. Ghim tường minh: Meta ngừng hỗ
# trợ phiên bản cũ theo lịch, và một URL không ghi phiên bản sẽ lặng lẽ
# nhảy sang bản mới nhất — đổi hành vi mà không ai đổi mã.
# Lấy từ cấu hình chung: bốn chỗ tự khai và lệch nhau là cách một nửa hệ
# thống nói chuyện với Meta bằng hợp đồng khác nửa kia.
GRAPH_VERSION = settings.graph_version

# Đủ lâu để người dùng đọc màn hình cấp quyền của Meta, đủ ngắn để một
# `state` bị lộ không dùng lại được sau đó.
STATE_SONG_GIAY = 600

# Phiếu chọn Trang sống lâu hơn `state`: người dùng phải ĐỌC danh sách 26
# Trang rồi mới tick, và đọc thì lâu hơn bấm một nút cấp quyền.
PHIEU_SONG_GIAY = 1800


def dung_url_dang_nhap(*, app_id: str, redirect_uri: str, state: str) -> str:
    """
    URL màn hình cấp quyền của Meta.

    Người dùng NHÌN THẤY url này, nên nó chỉ được chứa thứ công khai: app id,
    địa chỉ quay về, quyền xin, và `state`. Không có app secret.
    """
    tham_so = urllib.parse.urlencode({
        "client_id": app_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "response_type": "code",
        "scope": ",".join(QUYEN),
    })
    return f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth?{tham_so}"


class KhoState:
    """
    Giữ `state` của các lượt đăng nhập đang dở.

    VÌ SAO CẦN `state`
    ------------------
    Không có nó, kẻ khác dụ được quản trị viên mở một link callback đã dựng
    sẵn, và hệ thống sẽ nối MỘT TRANG CỦA CHÚNG vào — rồi tin nhắn khách của
    bạn đi qua tài khoản của người lạ. Đó là CSRF, và OAuth sinh ra `state`
    đúng để chặn nó.

    DÙNG MỘT LẦN RỒI BỎ
    -------------------
    Callback phát lại lần hai không được nối thêm tài khoản nữa.

    Giữ trong bộ nhớ tiến trình là ĐỦ cho luồng này: một lượt đăng nhập kéo
    dài chưa tới một phút, và khởi động lại giữa chừng thì người dùng chỉ
    cần bấm lại nút. Khác với nonce chống replay của sidecar — cái đó phải
    bền, vì nó canh cả những request tự động chạy 24/7.
    """

    def __init__(self) -> None:
        # state -> (hạn dùng, id người đã bấm nút, vân tay cấu hình lúc bắt đầu,
        #           gốc dashboard người ấy đang mở)
        self._cho: dict[str, tuple[float, Any, str, str]] = {}

    def tao(self, user_id: Any, *, van_tay: str = "", goc: str = "") -> str:
        """
        Sinh state và NHỚ ai đã bấm nút cùng dấu vân tay cấu hình lúc khởi tạo.

        Callback không có phiên đăng nhập — Meta gọi vào và không mang cookie
        của ta. Nhưng tài khoản tạo ra vẫn phải ghi đúng người thao tác:
        `account_memberships.user_id` có khoá ngoại tới `nguoi_dung`, nên một
        id bịa làm cả lượt tạo thất bại.

        Và kể cả nếu không có khoá ngoại, ghi sai người vẫn làm nhật ký kiểm
        toán mất nghĩa — không ai truy được ai đã nối Trang nào.
        """
        self._don()
        s = secrets.token_urlsafe(32)
        self._cho[s] = (time.time() + STATE_SONG_GIAY, user_id, van_tay, goc)
        return s

    def van_tay(self, state: str) -> str:
        """Đọc dấu vân tay cấu hình gắn với `state` trước khi `dung(state)` tiêu thụ."""
        muc = self._cho.get(str(state or ""))
        return muc[2] if muc is not None else ""

    def goc(self, state: str) -> str:
        """Gốc dashboard nơi bấm nút; đọc trước khi `dung(state)` tiêu thụ."""
        muc = self._cho.get(str(state or ""))
        return muc[3] if muc is not None else ""

    def dung(self, state: str):
        """
        Trả id người đã bấm nút nếu state hợp lệ, None nếu không.

        Gọi lần thứ hai với cùng state luôn trả None.
        """
        self._don()
        muc = self._cho.pop(str(state or ""), None)
        if muc is None:
            return None
        han, user_id, _vt, _goc = muc
        return user_id if han >= time.time() else None

    def _don(self) -> None:
        bay_gio = time.time()
        for s, (han, _ai, _vt, _goc) in list(self._cho.items()):
            if han < bay_gio:
                self._cho.pop(s, None)


class KhoChonTrang:
    """
    Giữ danh sách Trang giữa lúc hiện ra cho chọn và lúc người dùng bấm Lưu.

    VÌ SAO PHẢI GIỮ PHÍA MÁY CHỦ
    ----------------------------
    Danh sách kèm Page access token của TỪNG Trang. Muốn cho chọn thì phải
    hiện danh sách ra — nhưng chỉ hiện TÊN. Token nằm lại đây; trình duyệt
    chỉ gửi về những id đã tick.

    Đưa token vào HTML là đưa nó vào lịch sử trình duyệt, vào ảnh chụp màn
    hình người ta gửi cho nhau khi hỏi han, và vào mọi tiện ích mở rộng đang
    chạy trên tab đó.

    DÙNG MỘT LẦN, CÓ HẠN
    --------------------
    Cùng lý do với `KhoState`: phát lại không được nối thêm lần nữa. Giữ
    trong bộ nhớ tiến trình là đủ — khởi động lại giữa chừng thì người dùng
    bấm lại nút Kết nối, mất vài giây chứ không mất gì.
    """

    def __init__(self) -> None:
        # phiếu -> (hạn dùng, id người bấm, danh sách Trang kèm token, vân tay cấu hình)
        self._cho: dict[str, tuple[float, Any, list[dict], str]] = {}

    def tao(self, user_id: Any, danh_sach: list[dict], *, van_tay: str = "") -> str:
        self._don()
        phieu = secrets.token_urlsafe(32)
        self._cho[phieu] = (time.time() + PHIEU_SONG_GIAY, user_id, danh_sach, van_tay)
        return phieu

    def xem(self, phieu: str) -> tuple[Any, list[dict]] | None:
        """Đọc mà KHÔNG tiêu thụ: để hiện danh sách, và để kiểm đúng người
        trước khi dùng — người khác bấm nhầm không được đốt mất phiếu."""
        self._don()
        muc = self._cho.get(str(phieu or ""))
        return (muc[1], muc[2]) if muc is not None else None

    def dung_kem_van_tay(self, phieu: str) -> tuple[Any, list[dict], str] | None:
        """Trả `(người bấm, danh sách Trang, vân tay cấu hình)` nếu phiếu còn hiệu lực."""
        self._don()
        muc = self._cho.pop(str(phieu or ""), None)
        if muc is None:
            return None
        han, user_id, danh_sach, van_tay = muc
        return (user_id, danh_sach, van_tay) if han >= time.time() else None

    def dung(self, phieu: str):
        """Trả `(người bấm, danh sách Trang)` nếu phiếu còn hiệu lực."""
        muc = self.dung_kem_van_tay(phieu)
        return (muc[0], muc[1]) if muc is not None else None

    def _don(self) -> None:
        bay_gio = time.time()
        for k, (han, _ai, _ds, _vt) in list(self._cho.items()):
            if han < bay_gio:
                self._cho.pop(k, None)


_kho_chon = KhoChonTrang()


def _mo_ta_loi(exc: BaseException) -> str:
    """
    Mô tả một lỗi để ghi vào bảng `events`, không kèm bí mật.

    KHÔNG ghi `str(exc)` của lỗi HTTP: httpx nhét URL ĐẦY ĐỦ vào đó, mà URL
    đổi mã của Meta mang `client_secret`, URL đọc Trang mang token người dùng.
    Bảng `events` sống lâu hơn một dòng log và theo cả vào bản sao lưu, nên
    che lúc HIỆN như màn nhật ký đang làm là đã muộn.

    Giữ lại mã HTTP và mã lỗi Graph — đủ để tra ra sai khoá hay hết hạn. Câu
    `message` của Meta thì bỏ: nó có lúc dội lại chính giá trị ta gửi lên.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        ma_graph = ""
        try:
            loi = exc.response.json().get("error") or {}
            ma_graph = f", mã Graph {int(loi['code'])}"
        except (ValueError, KeyError, TypeError, AttributeError):
            pass  # thân không phải JSON lỗi của Graph: mã HTTP là đủ
        return f"{type(exc).__name__}: HTTP {exc.response.status_code}{ma_graph}"
    chu = nhat_ky.che(str(exc), nhat_ky.LocBiMat().bi_mat)
    return f"{type(exc).__name__}: {chu}"[:200]


def _thoat(chu: Any) -> str:
    """
    Thoát ký tự HTML.

    Tên Trang do người ngoài đặt. Không thoát thì một Trang tên
    `<script>...</script>` chạy được mã trong trình duyệt của quản trị viên
    đang đăng nhập — và phiên đó có quyền đọc PII khách hàng.
    """
    return (str(chu)
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def dung_trang_chon(phieu: str, danh_sach: list[dict]) -> str:
    """
    Màn hình chọn Trang. CHỈ hiện tên — không hiện token nào.

    Mặc định KHÔNG tick sẵn ô nào: nối một Trang là nhận trách nhiệm trả lời
    khách trên Trang đó, nên nó phải là một lựa chọn có ý thức. Tick sẵn tất
    cả rồi để người dùng bỏ bớt là cách chắc chắn nhất để họ bấm Lưu ngay và
    nối nhầm 26 Trang.
    """
    dong = []
    for trang in danh_sach:
        ig = ""
        if trang.get("instagram_id"):
            ten_ig = trang.get("instagram_username") or "tài khoản Instagram"
            ig = f'<span class="ig">+ Instagram @{_thoat(ten_ig)}</span>'
        dong.append(
            '<label class="muc">'
            f'<input type="checkbox" name="trang" value="{_thoat(trang["id"])}">'
            f'<span class="ten">{_thoat(trang.get("name") or trang["id"])}</span>'
            f'<span class="ma">{_thoat(trang["id"])}</span>{ig}</label>'
        )

    return (
        f'<p>Tài khoản Facebook của bạn quản lý <b>{len(danh_sach)} Trang</b>. '
        "Chọn những Trang bạn muốn agent chăm sóc khách hàng.</p>"
        "<p class=\"luu-y\">Chỉ chọn Trang đúng ngành hàng agent đang được "
        "nạp kiến thức. Nối một Trang lạ nghĩa là khách nhắn vào đó sẽ nhận "
        "câu trả lời sai lĩnh vực.</p>"
        '<form method="post" action="/api/connect/meta/chon">'
        f'<input type="hidden" name="phieu" value="{_thoat(phieu)}">'
        '<div class="thanh-cong-cu">'
        '<button type="button" id="tat-ca">Chọn tất cả</button>'
        '<button type="button" id="bo-het">Bỏ chọn hết</button></div>'
        f'<div class="ds">{"".join(dong)}</div>'
        '<button type="submit" class="chinh">Kết nối những Trang đã chọn</button>'
        "</form>"
        "<script>"
        "document.getElementById('tat-ca').onclick=function(){"
        "document.querySelectorAll('input[name=trang]').forEach(function(o){o.checked=true})};"
        "document.getElementById('bo-het').onclick=function(){"
        "document.querySelectorAll('input[name=trang]').forEach(function(o){o.checked=false})};"
        "</script>"
    )


def doc_trang_tu_me_accounts(phan_hoi: dict[str, Any]) -> list[dict]:
    """
    Danh sách Trang nhắn tin được, đọc từ phản hồi `/me/accounts`.

    BỎ TRANG KHÔNG CÓ QUYỀN NHẮN TIN
    --------------------------------
    Trang thiếu `MESSAGING` thì nối vào cũng không nhận được tin. Hiện nó
    trong danh sách chọn là mời người dùng phạm sai lầm, rồi phải tự hỏi vì
    sao Trang đó im lặng — mà không có gì trong hệ thống nói ra lý do.

    Thà danh sách ngắn hơn và mọi dòng trong đó đều dùng được.
    """
    ra: list[dict] = []
    for muc in (phan_hoi or {}).get("data") or []:
        if not isinstance(muc, dict):
            continue
        token = str(muc.get("access_token") or "")
        ma = str(muc.get("id") or "")
        if not token or not ma:
            continue
        viec = {str(t).upper() for t in (muc.get("tasks") or [])}
        if viec and "MESSAGING" not in viec:
            continue
        # Instagram Business luôn gắn với một Trang. Graph có khi trả `null`,
        # có khi trả kiểu khác — một Trang dữ liệu lạ không được làm hỏng 25
        # Trang còn lại.
        ig = muc.get("instagram_business_account")
        ig = ig if isinstance(ig, dict) else {}

        ra.append({
            "id": ma,
            "name": str(muc.get("name") or f"Trang {ma}"),
            "access_token": token,
            "instagram_id": str(ig.get("id") or ""),
            "instagram_username": str(ig.get("username") or ""),
        })
    return ra


# ---------------------------------------------------------------
#  Nối vào HTTP
# ---------------------------------------------------------------
import httpx  # noqa: E402
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response  # noqa: E402
from fastapi.responses import HTMLResponse, RedirectResponse  # noqa: E402

from agent import db  # noqa: E402
from agent.config import settings  # noqa: E402

from agent.api.phu_thuoc import can_quyen  # noqa: E402
from agent.omnichannel.accounts import cong_nen_tang  # noqa: E402

if TYPE_CHECKING:
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.account_service import AccountActor, ChannelAccountService
    from agent.omnichannel.accounts.accounts import Channel

router = APIRouter(prefix="/api/connect/meta", tags=["oauth-meta"])

_KHO_STATE = KhoState()


_KHOA_OAUTH_META = ("PUBLIC_BASE_URL", "META_APP_ID", "META_APP_SECRET")


def _van_tay_cau_hinh(app_id: str, app_secret: str, redirect_uri: str) -> str:
    """Dấu vân tay ngắn để nhận biết cấu hình Meta/URL đổi giữa chừng một phiên OAuth."""
    return hashlib.sha256(f"{app_id}\n{app_secret}\n{redirect_uri}".encode()).hexdigest()[:16]


def _app_id_va_secret() -> tuple[str, str]:
    try:
        cau_hinh_dong.kiem_loi(khoa=("META_APP_ID", "META_APP_SECRET"))
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    app_id = cau_hinh_dong.lay("META_APP_ID") or settings.messenger_app_id
    app_secret = cau_hinh_dong.lay("META_APP_SECRET") or settings.messenger_app_secret
    if not app_id or not app_secret:
        raise HTTPException(
            503,
            "Chưa cấu hình META_APP_ID và META_APP_SECRET (trong Thiết lập nền tảng "
            "hoặc .env). Đây là thông tin của ỨNG DỤNG Meta, khác token của từng Trang.",
        )
    return app_id, app_secret


def _goc_cong_khai() -> str:
    """Tên miền công khai của CHÍNH cửa hàng — nơi trình duyệt phải tới được."""
    try:
        cau_hinh_dong.kiem_loi(khoa=("PUBLIC_BASE_URL",))
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    goc = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not goc.startswith("https://"):
        raise HTTPException(
            503,
            "Meta chỉ chấp nhận địa chỉ quay về dùng HTTPS. Cấu hình Địa chỉ công khai "
            "(PUBLIC_BASE_URL) trong Thiết lập nền tảng hoặc .env trước.",
        )
    return goc


def _dia_chi_quay_ve() -> str:
    """
    Địa chỉ khai với Meta làm `redirect_uri`.

    Qua cổng nền tảng thì đó là địa chỉ của CỔNG: Meta chỉ nhận địa chỉ đã
    khai sẵn trong ứng dụng, và ứng dụng dùng chung không thể khai tên miền
    của từng cửa hàng. Cổng chuyển trình duyệt về `_goc_cong_khai()`.
    """
    goc = _goc_cong_khai()
    if cong_nen_tang.dung_cho("meta"):
        return cong_nen_tang.dia_chi_quay_ve("meta")
    return goc + "/api/connect/meta/callback"


_MAY_NOI_BO = frozenset({"localhost", "127.0.0.1", "::1"})


def _goc_dashboard(request: Request) -> str:
    """
    Gốc (scheme + host + cổng) của dashboard người dùng đang mở, hoặc "".

    Meta luôn quay về tên miền CÔNG KHAI, còn cookie phiên thuộc địa chỉ đang
    mở dashboard. Mở ở 127.0.0.1 thì tới tên miền công khai là không có phiên,
    và nút "Kết nối những Trang đã chọn" nhận 401 (đo 21.12.2026).

    Chỉ nhớ máy nội bộ và chính tên miền công khai: nhớ Host tuỳ ý là biến
    callback — đường không đòi đăng nhập — thành chuyển hướng mở.
    """
    may = (request.url.hostname or "").lower()
    cong_khai = urllib.parse.urlsplit(cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").hostname
    if may not in _MAY_NOI_BO and may != cong_khai:
        return ""
    return f"{request.url.scheme}://{request.url.netloc}"


async def _cong_khai_tra_loi(goc: str) -> bool:
    """
    Địa chỉ công khai có đưa về tới app này không.

    Hỏi TRƯỚC khi mở Facebook: đường công khai chết thì người dùng đăng nhập
    xong rơi vào trang lỗi của trình duyệt, không có câu nào nói vì sao. Thử
    hai lượt vì tunnel tạm thỉnh thoảng chậm một nhịp.
    """
    for _ in range(2):
        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=6.0) as http:
                if (await http.get(goc + "/healthz")).status_code == 200:
                    return True
        except httpx.HTTPError:
            continue
    return False


@router.get("/start")
async def meta_start(request: Request, user: dict = Depends(can_quyen("kenh.noi"))) -> dict:
    """
    Trả về địa chỉ màn hình cấp quyền của Meta để dashboard mở ra.

    Không tự chuyển hướng: dashboard mở nó trong cửa sổ mới và giữ nguyên
    trang hiện tại, để lúc quay về người dùng không mất ngữ cảnh.
    """
    try:
        await cau_hinh_dong.dong_bo(khoa=_KHOA_OAUTH_META)
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    app_id, app_secret = _app_id_va_secret()
    redirect_uri = _dia_chi_quay_ve()
    if not await _cong_khai_tra_loi(_goc_cong_khai()):
        raise HTTPException(
            503,
            "Địa chỉ công khai đang không trả lời, nên Facebook không quay về được. "
            "Chạy lệnh `python -m scripts.integrations.noi_lai_facebook` trên máy chủ "
            "rồi bấm lại.",
        )
    vt = _van_tay_cau_hinh(app_id, app_secret, redirect_uri)
    state = _KHO_STATE.tao(user["id"], van_tay=vt, goc=_goc_dashboard(request))
    if cong_nen_tang.dung_cho("meta"):
        state = cong_nen_tang.boc_state(state)
    return {"url": dung_url_dang_nhap(app_id=app_id, redirect_uri=redirect_uri, state=state)}


_CSS_TRANG = (
    "body{font:15px system-ui;padding:32px;max-width:46rem;margin:auto;"
    "line-height:1.6;color:#111}"
    ".luu-y{background:#fff7ed;border-left:3px solid #f59e0b;padding:10px 14px;"
    "border-radius:4px;font-size:14px}"
    ".thanh-cong-cu{display:flex;gap:8px;margin:14px 0 10px}"
    ".thanh-cong-cu button{padding:5px 12px;border:1px solid #d4d4d8;"
    "background:#fff;border-radius:6px;cursor:pointer;font-size:13px}"
    ".ds{border:1px solid #e4e4e7;border-radius:8px;max-height:52vh;"
    "overflow:auto}"
    ".muc{display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 12px;"
    "align-items:center;padding:11px 14px;border-bottom:1px solid #f1f1f4;"
    "cursor:pointer}"
    ".muc:last-child{border-bottom:0}"
    ".muc:hover{background:#fafafa}"
    ".muc input{width:17px;height:17px;grid-row:span 2}"
    ".ten{font-weight:600}"
    ".ma{font:12px ui-monospace,monospace;color:#71717a}"
    ".ig{grid-column:2;font-size:12.5px;color:#c026d3}"
    "button.chinh{margin-top:16px;padding:11px 20px;border:0;border-radius:8px;"
    "background:#111;color:#fff;font-size:15px;cursor:pointer}"
)


def _trang_ket_qua(tieu_de: str, than: str, *, tu_dong_lam_moi: bool = True
                   ) -> HTMLResponse:
    """
    Trang Meta quay về. Mở trong cửa sổ mới nên phải tự đóng lại được.

    KHÔNG in token, mã lỗi thô hay giá trị nhạy cảm nào ra đây — người dùng
    hay chụp màn hình trang này để hỏi.

    `tu_dong_lam_moi=False` cho màn hình CHỌN Trang: ở đó việc chưa xong, và
    làm mới dashboard phía sau lúc người ta đang tick là vừa vô nghĩa vừa gây
    hiểu nhầm rằng đã lưu.
    """
    duoi = (
        "<p><button onclick='window.close()'>Đóng cửa sổ này</button></p>"
        "<script>setTimeout(function(){try{"
        "window.opener&&window.opener.location.reload()}catch(e){}},500)</script>"
    ) if tu_dong_lam_moi else ""

    khung = (
        "<!doctype html><meta charset='utf-8'>"
        "<style>" + _CSS_TRANG + "</style>"
        "<h2>" + tieu_de + "</h2>" + than + duoi
    )
    return HTMLResponse(khung)


@router.get("/callback")
async def meta_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
) -> Response:
    """
    Meta quay về đây sau khi người dùng cấp quyền.

    KHÔNG đòi đăng nhập dashboard: Meta gọi vào và Meta không mang cookie
    phiên của bạn. Chốt an toàn ở bước này là `state` — nó chứng minh lượt
    quay về khớp với lượt bắt đầu do chính quản trị viên khởi động.
    """
    if error:
        return _trang_ket_qua(
            "Bạn đã huỷ cấp quyền",
            "<p>Không có tài khoản nào được nối. Đóng cửa sổ và thử lại nếu cần.</p>",
        )
    state = cong_nen_tang.mo_state(state)
    vt_bat_dau = _KHO_STATE.van_tay(state)
    goc = _KHO_STATE.goc(state)
    nguoi_bam = _KHO_STATE.dung(state)
    if nguoi_bam is None:
        # Không nói rõ vì sao: state sai có thể là hết hạn, có thể là tấn công.
        await db.log_event("oauth.meta.state_khong_hop_le", actor="system")
        return _trang_ket_qua(
            "Phiên kết nối không còn hiệu lực",
            "<p>Hãy đóng cửa sổ, quay lại dashboard và bấm "
            "<b>Kết nối Facebook</b> một lần nữa.</p>",
        )
    if not code:
        return _trang_ket_qua("Thiếu mã cấp quyền", "<p>Hãy thử lại.</p>")

    try:
        await cau_hinh_dong.dong_bo(khoa=_KHOA_OAUTH_META)
        app_id, app_secret = _app_id_va_secret()
        redirect_uri = _dia_chi_quay_ve()
    except (cau_hinh_dong.LoiDocCauHinhCSDL, HTTPException) as exc:
        await db.log_event(
            "oauth.meta.loi_cau_hinh", actor="system",
            error=f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}"[:200],
        )
        return _trang_ket_qua(
            "Cấu hình ứng dụng Meta chưa sẵn sàng",
            "<p>Không đọc được cấu hình ứng dụng Meta hiện hành. Hãy kiểm tra lại "
            "mục <b>Thiết lập nền tảng</b> trên dashboard rồi thử lại.</p>",
        )

    vt_hien = _van_tay_cau_hinh(app_id, app_secret, redirect_uri)
    if vt_bat_dau and vt_bat_dau != vt_hien:
        await db.log_event("oauth.meta.cau_hinh_doi_giua_phien", actor=str(nguoi_bam))
        return _trang_ket_qua(
            "Cấu hình ứng dụng Meta đã thay đổi",
            "<p>Cấu hình ứng dụng Meta hoặc địa chỉ công khai vừa thay đổi trong lúc "
            "bạn đăng nhập. Để không trộn thông tin cũ và mới, hãy đóng cửa sổ này "
            "và bắt đầu lại phiên kết nối từ Dashboard.</p>",
        )

    base = "https://graph.facebook.com/" + GRAPH_VERSION
    try:
        async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=25.0) as http:
            # Đổi code lấy token NGƯỜI DÙNG. Bước này chạy phía máy chủ vì nó
            # cần app_secret — thứ không bao giờ được ra trình duyệt.
            r = await http.get(base + "/oauth/access_token", params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            })
            r.raise_for_status()
            token_nguoi_dung = r.json().get("access_token", "")
            if not token_nguoi_dung:
                raise ValueError("Meta không trả access_token")

            # Danh sách Trang kèm token RIÊNG của từng Trang.
            r2 = await http.get(base + "/me/accounts", params={
                "access_token": token_nguoi_dung,
                # Xin Instagram NGAY trong lời gọi này. Hỏi riêng cho từng Trang là
                # thêm 26 chặng mạng nữa, và người dùng ngồi nhìn màn hình
                # trắng lâu gấp đôi.
                "fields": "id,name,access_token,tasks,instagram_business_account{id,username}",
                "limit": 100,
            })
            r2.raise_for_status()
            danh_sach = doc_trang_tu_me_accounts(r2.json())
    except Exception as exc:  # noqa: BLE001
        await db.log_event(
            "oauth.meta.loi", actor="system",
            error=_mo_ta_loi(exc),
        )
        return _trang_ket_qua(
            "Không lấy được danh sách Trang",
            "<p>Meta từ chối yêu cầu. Kiểm lại META_APP_ID / META_APP_SECRET "
            "và xem mục Nhật ký trên dashboard.</p>",
        )

    if not danh_sach:
        return _trang_ket_qua(
            "Không thấy Trang nào nhắn tin được",
            "<p>Tài khoản Facebook vừa đăng nhập không quản lý Trang nào có "
            "quyền nhắn tin. Kiểm lại bạn có phải quản trị viên của Trang "
            "không.</p>",
        )

    # KHÔNG tạo tài khoản ở đây nữa — hiện danh sách để NGƯỜI DÙNG CHỌN.
    #
    # Bản trước nối thẳng mọi Trang Meta trả về. Một tài khoản quản lý 26
    # Trang thì cả 26 vào hệ thống, phần lớn sai ngành với kho tri thức đang
    # nạp — khách nhắn vào sẽ được tư vấn sai lĩnh vực, và không gì trong hệ
    # thống biết là đang sai.
    #
    # Nối một Trang là NHẬN TRÁCH NHIỆM trả lời khách trên Trang đó. Nó phải
    # là một lựa chọn có ý thức.
    phieu = _kho_chon.tao(nguoi_bam, danh_sach, van_tay=vt_hien)
    await db.log_event(
        "oauth.meta.hien_chon_trang", actor=str(nguoi_bam), so_trang=len(danh_sach),
    )
    if goc and goc != _goc_cong_khai():
        # Về đúng nơi có cookie phiên. Phiếu trên URL không phải bí mật đủ để
        # nối Trang: /chon vẫn đòi đăng nhập VÀ đúng người đã bắt đầu.
        return RedirectResponse(f"{goc}/api/connect/meta/chon?phieu={phieu}", status_code=303)
    return _trang_ket_qua("Chọn Trang muốn kết nối",
                          dung_trang_chon(phieu, danh_sach),
                          tu_dong_lam_moi=False)


def _phieu_het_han() -> HTMLResponse:
    return _trang_ket_qua(
        "Phiên chọn Trang đã hết hạn",
        "<p>Quay lại dashboard và bấm <b>Kết nối Facebook</b> lần nữa. "
        "Không có Trang nào bị nối trong lần này.</p>",
    )


def _khong_dung_nguoi() -> HTMLResponse:
    return _trang_ket_qua(
        "Lượt kết nối này do người khác bắt đầu",
        "<p>Không có Trang nào bị nối. Bấm <b>Kết nối Facebook</b> bằng tài khoản "
        "dashboard của bạn để bắt đầu lượt mới.</p>",
    )


@router.get("/chon", response_class=HTMLResponse)
async def meta_xem_chon(
    phieu: str = Query(default=""),
    nguoi: dict = Depends(can_quyen("kenh.noi")),
) -> HTMLResponse:
    """Danh sách Trang, hiện trên chính địa chỉ người dùng đang mở dashboard."""
    muc = _kho_chon.xem(phieu)
    if muc is None:
        return _phieu_het_han()
    if str(muc[0]) != str(nguoi["id"]):
        return _khong_dung_nguoi()
    return _trang_ket_qua("Chọn Trang muốn kết nối", dung_trang_chon(phieu, muc[1]),
                          tu_dong_lam_moi=False)


async def _khai_dia_chi_nhan_tin() -> tuple[bool, str]:
    """
    Khai địa chỉ webhook của APP với Meta, ngay sau khi nối Trang.

    Trang đăng ký rồi mà app còn trỏ tên miền cũ thì tin vẫn không về, và
    trước đây bước này nằm ở một lệnh riêng mà không ai nhớ chạy.
    """
    from agent.channels import webhook_app_meta

    if cong_nen_tang.dung_cho("meta"):
        # Webhook của ứng dụng dùng chung trỏ về cổng và KHÔNG được đổi từ đây.
        # Việc của cửa hàng là khai Trang vừa nối để cổng dẫn tin về.
        kq = await cong_nen_tang.khai_tuyen()
        if not kq.ok:
            return False, f"chưa khai được tuyến nhận tin với cổng nền tảng — {kq.loi}"
        if kq.xung_dot:
            return False, ("đang được một cửa hàng khác nhận tin: " + ", ".join(kq.xung_dot)
                           + " — báo cho nhà cung cấp dịch vụ")
        if kq.chua_chung_minh:
            return False, ("cổng nền tảng chưa xác nhận được quyền quản trị với: "
                           + ", ".join(kq.chua_chung_minh))
        return True, "tin được dẫn về qua cổng nền tảng"
    try:
        return await webhook_app_meta.dang_ky_cho_he_thong()
    except Exception as exc:  # noqa: BLE001 — Trang đã nối xong, không được mất kết quả ấy
        return False, _mo_ta_loi(exc)


async def _chon_verify_token() -> str:
    """
    Verify token cho Trang sắp nối: dùng lại cái đang chạy nếu có.

    Meta chỉ có MỘT ô verify token cho cả app. Sinh mới ở mỗi lượt nối thì
    Trang nối hôm nay và Trang nối tháng trước lệch nhau, và từ đó không khai
    được webhook cho Trang nào nữa.
    """
    from agent.channels.webhook_meta import _dispatcher

    if settings.messenger_verify_token:
        return settings.messenger_verify_token
    try:
        dang_dung = await _dispatcher().verify_tokens_dang_dung()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Không đọc được verify token đang dùng (%s) — sinh cái mới",
                       type(exc).__name__)
        dang_dung = set()
    return min(dang_dung) if dang_dung else secrets.token_urlsafe(24)


@router.post("/chon", response_class=HTMLResponse)
async def meta_chon(
    request: Request,
    _nguoi: dict = Depends(can_quyen("kenh.noi")),
) -> HTMLResponse:
    """
    Nhận lựa chọn của người dùng rồi mới tạo tài khoản.

    ĐÒI QUYỀN QUẢN TRỊ — KHÁC VỚI CALLBACK
    ---------------------------------------
    Callback được miễn đăng nhập vì Meta gọi vào và không mang cookie của ta.
    Đường này thì ngược lại: chính trình duyệt người dùng gọi, trên origin
    của ta, nên cookie phiên có mặt và phải kiểm.

    Phiếu vẫn là chốt thứ hai: hết hạn hoặc đã dùng thì từ chối.
    """
    form = await request.form()
    phieu = str(form.get("phieu") or "")
    da_chon = {str(x) for x in form.getlist("trang")}

    dang_giu = _kho_chon.xem(phieu)
    if dang_giu is not None and str(dang_giu[0]) != str(_nguoi["id"]):
        return _khong_dung_nguoi()
    muc = _kho_chon.dung_kem_van_tay(phieu)
    if muc is None:
        return _phieu_het_han()

    nguoi_bam, danh_sach, vt_chon = muc
    try:
        await cau_hinh_dong.dong_bo(khoa=_KHOA_OAUTH_META)
        app_id, app_secret = _app_id_va_secret()
        redirect_uri = _dia_chi_quay_ve()
    except (cau_hinh_dong.LoiDocCauHinhCSDL, HTTPException):
        return _trang_ket_qua(
            "Cấu hình ứng dụng Meta chưa sẵn sàng",
            "<p>Không đọc được cấu hình ứng dụng Meta hiện hành. Không có Trang nào "
            "bị nối — hãy kiểm tra mục <b>Thiết lập nền tảng</b> rồi thử lại.</p>",
        )
    if vt_chon and vt_chon != _van_tay_cau_hinh(app_id, app_secret, redirect_uri):
        await db.log_event("oauth.meta.cau_hinh_doi_giua_phien", actor=str(nguoi_bam))
        return _trang_ket_qua(
            "Cấu hình ứng dụng Meta đã thay đổi",
            "<p>Cấu hình ứng dụng Meta vừa thay đổi trong lúc bạn chọn Trang. Không có "
            "Trang nào bị nối — hãy quay lại dashboard và bắt đầu lại phiên kết nối.</p>",
        )

    chon = [t for t in danh_sach if str(t.get("id")) in da_chon]
    if not chon:
        return _trang_ket_qua(
            "Bạn chưa chọn Trang nào",
            "<p>Không có Trang nào được nối. Bấm <b>Kết nối Facebook</b> lại "
            "nếu muốn chọn.</p>",
        )

    vuot: list[tuple[str, str]] = []
    da_noi, chua_dang_ky, da_noi_ig = await _tao_tai_khoan_tu_danh_sach(
        chon, nguoi_bam, app_id=app_id, app_secret=app_secret, vuot_han_muc=vuot)
    dong = "".join("<li>" + _thoat(t) + "</li>" for t in da_noi)

    # Nói riêng số Instagram. Gộp vào "đã nối N Trang" thì người dùng không
    # biết Instagram của mình đã vào hay chưa, và sẽ đi khai lại bằng tay.
    khoi_ig = (
        "<p><b>Kèm " + str(len(da_noi_ig)) + " tài khoản Instagram:</b> "
        + _thoat(", ".join(da_noi_ig)) + "</p>"
    ) if da_noi_ig else ""

    # NÓI RA phần chưa xong, không gộp vào con số đẹp.
    #
    # "Đã nối 5 Trang" trong khi 2 Trang chưa đăng ký được webhook là một câu
    # xanh giả: người vận hành đóng tab, yên tâm, rồi vài ngày sau mới phát
    # hiện hai Trang đó chưa từng nhận tin nào.
    canh_bao = (
        "<p><b>" + str(len(chua_dang_ky)) + " Trang chưa nhận được tin:</b> "
        + _thoat(", ".join(chua_dang_ky))
        + "</p><p>Trang đã nối và gửi tin đi được, nhưng chưa đăng ký vào "
        "webhook nên tin khách nhắn vào sẽ không tới. Thường là do quyền "
        "<code>pages_manage_metadata</code> chưa được cấp. Vào mục "
        "<b>Kết nối</b> bấm <b>Nhận tin</b> để thử lại.</p>"
    ) if chua_dang_ky else ""

    if da_noi:
        khai_ok, ly_do_khai = await _khai_dia_chi_nhan_tin()
        if not khai_ok:
            await db.log_event("oauth.meta.khai_webhook_loi", actor=str(nguoi_bam),
                               error=ly_do_khai[:200])
            canh_bao += (
                "<p><b>Meta chưa nhận địa chỉ nhận tin mới</b> — tin khách chưa về: "
                + _thoat(ly_do_khai) + "</p>"
            )

    return _trang_ket_qua(
        "Đã nối " + str(len(da_noi)) + " Trang",
        "<ul>" + dong + "</ul>" + khoi_ig + canh_bao + _khoi_vuot_han_muc(vuot)
        + "<p>Quay lại dashboard, mục <b>Kết nối</b> để xem.</p>",
    )


def _khoi_vuot_han_muc(vuot: list[tuple[str, str]]) -> str:
    """
    Khối HTML cho những tài khoản KHÔNG nối được vì gói đã đầy kênh.

    Lý do nằm trong nhật ký sự kiện là chưa đủ: người bấm nút không đọc nhật
    ký. "Đã nối 0 Trang" trơ trọi thì họ bấm lại mãi, trong khi việc phải làm
    (tắt một kênh cũ, nâng gói) nằm sẵn trong câu báo của gói.
    """
    if not vuot:
        return ""
    ly_do = list(dict.fromkeys(cau for _, cau in vuot))     # cùng một lý do thì nói một lần
    return ("<p><b>" + str(len(vuot)) + " tài khoản CHƯA nối vì gói đã đầy kênh:</b> "
            + _thoat(", ".join(ten for ten, _ in vuot)) + "</p>"
            + "".join("<p>" + _thoat(cau) + "</p>" for cau in ly_do))


async def _noi_lai_tai_khoan_cu(
    kenh: Channel,
    ma_ngoai: str,
    credentials: dict[str, str],
    *,
    repository: PostgresAccountRepository,
    service: ChannelAccountService,
    actor: AccountActor,
    ten_nguoi: str,
) -> bool:
    """
    Trang/Instagram đã nối từ trước: thay credential và mở lại tài khoản đang lỗi.

    Trả False khi không tìm thấy tài khoản cũ — nơi gọi phải NÉM LẠI lỗi trùng,
    vì khi ấy "đã tồn tại" mà không chỉ ra được cái nào là một mâu thuẫn thật.
    """
    from agent import ket_noi_tich_hop
    from agent.omnichannel.accounts.accounts import AccountStatus, Channel
    from agent.operations import thong_bao_noi_bo

    cu = await repository.find_by_external(kenh, ma_ngoai)
    if cu is None:
        return False
    mo_lai = {
        AccountStatus.REAUTH_REQUIRED,
        AccountStatus.DEGRADED,
        AccountStatus.PENDING,
    }
    # Trang ĐÃ TẮT mà người dùng tick lại là họ muốn bật: giữ tắt thì màn hình
    # báo "Đã nối" trong khi tin không bao giờ vào. Instagram đi kèm Trang,
    # không ai tick riêng, nên quyết định tắt nó được giữ.
    if kenh is Channel.FACEBOOK:
        mo_lai.add(AccountStatus.DISABLED)
    if cu.status == AccountStatus.DISABLED and cu.status in mo_lai:
        # Tài khoản ĐÃ TẮT không tính vào hạn mức kênh (`goi_cuoc.dang_dung`),
        # nên bật nó lại là thêm một kênh đang dùng — hỏi hạn mức như lúc tạo
        # mới. Thiếu chốt này thì tắt Trang → nối Trang khác cho đầy gói →
        # tick lại Trang đã tắt là vượt gói. Hỏi TRƯỚC khi đổi credential: bị
        # chặn thì không được để lại token mới trên một tài khoản vẫn tắt.
        # Các trạng thái còn lại vốn đã nằm trong số đang dùng: nối lại chúng
        # không thêm kênh nào, không hỏi.
        from agent import goi_cuoc

        await goi_cuoc.kiem_them_kenh()
    # Lượt hỏi trên chỉ là hỏi trước: chỗ cuối có thể mất ngay sau đó. Đổi khoá
    # và bật lại nằm trong một giao dịch nên bị chặn lúc ghi cũng không nửa vời.
    await service.rotate_credentials(
        cu.id, credentials, actor=actor,
        trang_thai_moi=AccountStatus.ACTIVE if cu.status in mo_lai else None)
    await ket_noi_tich_hop.ghi_lich_su(
        dich_vu=kenh.value, truong="credentials", hanh_dong="doi_credential",
        bi_mat=True, sua_boi=ten_nguoi, account_id=cu.id, doi_tuong=cu.display_name,
    )
    await db.log_event(
        "channel_account.reconnected",
        actor=ten_nguoi,
        ref_id=cu.id,
        trigger="oauth_meta",
        trang_thai="active",
        ket_qua="thanh_cong",
    )
    if kenh is Channel.FACEBOOK:
        await db.log_event(
            "oauth.meta.ket_noi_lai",
            actor=ten_nguoi,
            ref_id=cu.id,
            channel="facebook",
            display_name=cu.display_name,
        )
    await thong_bao_noi_bo.ket_thuc_kenh_xac_thuc(None, cu.id)
    return True


async def _noi_instagram_cua_trang(
    *, trang: dict, service: ChannelAccountService, app_id: str | None,
    fb_creds: dict[str, str], actor: AccountActor, ten_nguoi: str,
    repository: PostgresAccountRepository, da_noi_ig: list[str],
    vuot_han_muc: list[tuple[str, str]] | None = None,
) -> None:
    """
    Instagram Business của Trang; lỗi ở đây chỉ ghi nhật ký, không chặn Trang kế tiếp.

    Trừ MỘT lỗi: gói đã đầy kênh. Lỗi ấy người dùng tự sửa được (tắt kênh cũ,
    nâng gói) nên còn được đưa vào `vuot_han_muc` để trang kết quả nói ra.
    """
    from agent.goi_cuoc import VuotHanMuc
    from agent.omnichannel.accounts.account_service import CreateAccountCommand
    from agent.omnichannel.accounts.accounts import Channel
    from agent.omnichannel.accounts.account_service import AccountAlreadyExists
    from agent import ket_noi_tich_hop

    # Ngoài `try`: nhánh lỗi bên dưới cần tên này. `trang["name"]` đã được nơi
    # gọi đọc khi tạo Trang, nên ở đây không còn gì để ném.
    ten_ig = (trang.get("instagram_username")
              or trang["name"]) + " (Instagram)"
    try:
        try:
            moi_ig = await service.create_account(
                CreateAccountCommand(
                    channel=Channel.INSTAGRAM,
                    display_name=ten_ig,
                    external_account_id=trang["instagram_id"],
                    capabilities={"send_text": True,
                                  "receive_message": True},
                    metadata={
                        "nguon": "oauth",
                        "trang_lien_ket": trang["id"],
                        "meta_app_id": app_id,
                    },
                    credentials=fb_creds,
                ),
                actor=actor,
            )
            await ket_noi_tich_hop.ghi_lich_su(
                dich_vu="instagram", truong="tai_khoan", hanh_dong="tao",
                sua_boi=ten_nguoi, account_id=moi_ig.id, doi_tuong=moi_ig.display_name,
            )
        except AccountAlreadyExists:
            if not await _noi_lai_tai_khoan_cu(
                Channel.INSTAGRAM, trang["instagram_id"], fb_creds,
                repository=repository, service=service, actor=actor,
                ten_nguoi=ten_nguoi,
            ):
                raise
        da_noi_ig.append(ten_ig)
    except Exception as exc:  # noqa: BLE001
        await db.log_event(
            "oauth.meta.tao_instagram_loi", actor=ten_nguoi,
            trang=str(trang.get("name", ""))[:80],
            error=_mo_ta_loi(exc),
        )
        if isinstance(exc, VuotHanMuc) and vuot_han_muc is not None:
            vuot_han_muc.append((ten_ig, str(exc)))


async def _bat_nhan_tin(trang: dict, *, repository: PostgresAccountRepository,
                        service: ChannelAccountService, actor: AccountActor) -> None:
    """
    Bật Trang (và Instagram của nó) vừa nối: người dùng đã tự tick chọn rồi.

    Tài khoản mới sinh ra ở `pending`, mà webhook chỉ nhận tin cho tài khoản
    đang bật. Bắt bấm thêm "Nhận tin" là một bước dễ quên và quên thì im lặng.
    CHỈ bật từ `pending`: Trang cũ đã được `_noi_lai_tai_khoan_cu` xét rồi.
    """
    from agent.omnichannel.accounts.accounts import AccountStatus, Channel

    for kenh, ma in ((Channel.FACEBOOK, trang["id"]),
                     (Channel.INSTAGRAM, trang.get("instagram_id"))):
        tk = await repository.find_by_external(kenh, str(ma)) if ma else None
        if tk is not None and tk.status == AccountStatus.PENDING:
            await service.enable_account(tk.id, actor=actor)


async def _tao_tai_khoan_tu_danh_sach(
    danh_sach: list[dict],
    nguoi_bam: Any,
    *,
    app_id: str | None = None,
    app_secret: str | None = None,
    vuot_han_muc: list[tuple[str, str]] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """
    Tạo channel_account cho từng Trang, credential đi thẳng vào vault.

    Token KHÔNG bao giờ hiện trên màn hình và không đi qua tay người dùng —
    đó là toàn bộ điểm của luồng này.

    Trả `(Trang đã nối, chưa đăng ký webhook, Instagram đã nối)`. Hai con số PHẢI tách rời: có token
    là gửi được tin đi, nhưng NHẬN tin còn cần đăng ký Trang vào webhook —
    một bước hoàn toàn khác, và hỏng thì không có dấu hiệu nào.

    `vuot_han_muc`: nơi gọi đưa một danh sách rỗng vào để nhận `(tên, lý do)`
    của từng tài khoản bị HẠN MỨC GÓI chặn. Là tham số chứ không phải phần tử
    thứ tư của kết quả để mọi nơi đang nhận bộ ba không phải đổi theo.
    """
    from uuid import UUID

    from agent import ket_noi_tich_hop
    from agent.goi_cuoc import VuotHanMuc
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.account_service import AccountActor, AccountAlreadyExists, ChannelAccountService, CreateAccountCommand
    from agent.omnichannel.accounts.accounts import Channel
    from agent.channels.dang_ky_webhook_meta import dang_ky_webhook_trang
    from agent.security.credential_vault import CredentialVault, parse_master_keys

    if app_id is None or app_secret is None:
        app_id, app_secret = _app_id_va_secret()
    repository = PostgresAccountRepository()
    vault = CredentialVault(
        parse_master_keys(settings.credential_master_keys),
        active_version=settings.credential_active_key_version,
    )
    service = ChannelAccountService(repository, vault)

    # Verify token dùng CHUNG cho mọi Trang của cùng một app: Meta chỉ cho
    # khai một callback URL cho mỗi app, nên nhiều verify token là vô nghĩa.
    verify_token = await _chon_verify_token()

    actor = AccountActor(
        user_id=nguoi_bam if isinstance(nguoi_bam, UUID) else UUID(str(nguoi_bam)),
        quyen=frozenset({"kenh.sua"}),
    )
    ten_nguoi = str(actor.user_id)
    if getattr(db, "_pool", None) is not None:
        ten_row = await db.fetchrow(
            "SELECT ten_dang_nhap FROM nguoi_dung WHERE id = $1", actor.user_id
        )
        if ten_row and ten_row.get("ten_dang_nhap"):
            ten_nguoi = str(ten_row["ten_dang_nhap"])

    ra: list[str] = []
    chua_dang_ky: list[str] = []
    da_noi_ig: list[str] = []
    for trang in danh_sach:
        fb_creds = {
            "access_token": trang["access_token"],
            "app_secret": app_secret,
            "verify_token": verify_token,
        }
        try:
            try:
                moi_fb = await service.create_account(
                    CreateAccountCommand(
                        channel=Channel.FACEBOOK,
                        display_name=trang["name"],
                        external_account_id=trang["id"],
                        capabilities={"send_text": True, "receive_message": True},
                        metadata={"nguon": "oauth", "meta_app_id": app_id},
                        credentials=fb_creds,
                    ),
                    actor=actor,
                )
                await ket_noi_tich_hop.ghi_lich_su(
                    dich_vu="facebook", truong="tai_khoan", hanh_dong="tao",
                    sua_boi=ten_nguoi, account_id=moi_fb.id, doi_tuong=moi_fb.display_name,
                )
            except AccountAlreadyExists:
                if not await _noi_lai_tai_khoan_cu(
                    Channel.FACEBOOK, trang["id"], fb_creds,
                    repository=repository, service=service, actor=actor, ten_nguoi=ten_nguoi,
                ):
                    raise
            ra.append(trang["name"])

            # Instagram Business của chính Trang này — nối luôn, không bắt
            # người dùng làm lại từ đầu.
            #
            # Trên Meta, một tài khoản Instagram Business luôn gắn với một
            # Trang, và nhận tin qua CHÍNH Page access token đó. Bắt người
            # dùng đi tìm "token riêng của Instagram" là bắt họ tìm thứ không
            # tồn tại.
            #
            # Một Instagram lỗi không được chặn Trang tiếp theo: nó nằm trong
            # `try` riêng, không dùng chung với Trang.
            if trang.get("instagram_id"):
                await _noi_instagram_cua_trang(
                    trang=trang, service=service, app_id=app_id, fb_creds=fb_creds, actor=actor,
                    ten_nguoi=ten_nguoi, repository=repository, da_noi_ig=da_noi_ig,
                    vuot_han_muc=vuot_han_muc,
                )

            # Có tài khoản CHƯA phải là nhận được tin. Trang còn phải được
            # đăng ký vào webhook của app. Thiếu bước này thì mọi dấu hiệu
            # đều nói đã xong, chỉ tin khách là không tới.
            ok, ly_do = await dang_ky_webhook_trang(
                page_id=str(trang["id"]),
                page_token=str(trang["access_token"]),
            )
            if not ok:
                chua_dang_ky.append(trang["name"])
                await db.log_event(
                    "oauth.meta.dang_ky_webhook_loi", actor=ten_nguoi,
                    trang=str(trang.get("name", ""))[:80], error=ly_do,
                )
            else:
                await _bat_nhan_tin(trang, repository=repository, service=service, actor=actor)
        except Exception as exc:  # noqa: BLE001 — một Trang lỗi không chặn Trang khác
            await db.log_event(
                "oauth.meta.tao_tai_khoan_loi", actor=ten_nguoi,
                trang=str(trang.get("name", ""))[:80],
                error=_mo_ta_loi(exc),
            )
            # Gói đã đầy kênh là lỗi người dùng TỰ SỬA được, nên phải tới
            # được trang kết quả — không chỉ nằm trong nhật ký sự kiện.
            if isinstance(exc, VuotHanMuc) and vuot_han_muc is not None:
                vuot_han_muc.append((str(trang.get("name", "")), str(exc)))
    return ra, chua_dang_ky, da_noi_ig

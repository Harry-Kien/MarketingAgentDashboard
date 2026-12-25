"""
Nối Zalo OA bằng OAuth — bù mảnh thiếu cuối cùng của luồng nối kênh.

TRẠNG THÁI TRƯỚC BẢN NÀY
-------------------------
Đo trên mã: Facebook / Instagram / WhatsApp đã có OAuth đủ đường
(`/start` -> `/callback` -> chọn Trang -> tạo tài khoản kênh), Zalo cá nhân
đã có quét QR. Riêng Zalo OA chỉ có `zalo_oa_oauth_url` dùng để LÀM MỚI
token — không có đường cấp quyền lần đầu.

Nghĩa là nối một OA mới phải: vào Zalo Developers, tự bấm cấp quyền, copy
`refresh_token`, dán vào `.env`, khởi động lại máy chủ. Và `.env` chỉ có
MỘT chỗ cho `ZALO_OA_REFRESH_TOKEN`, nên cửa hàng có hai OA thì OA thứ hai
không nối được — một giới hạn không nằm ở Zalo mà nằm ở chỗ ta cất khoá.

ZALO V4 BẮT BUỘC PKCE
----------------------
Khác Meta. Phải sinh `code_verifier` ngẫu nhiên, gửi `code_challenge` =
base64url(sha256(verifier)) ở bước xin quyền, rồi gửi lại chính
`code_verifier` ở bước đổi token.

Verifier phải sống qua hai request và là BÍ MẬT dùng một lần — nên nó nằm
cùng `state` trong một kho trong bộ nhớ, và biến mất cùng lúc.

KHOÁ ĐI VÀO VAULT THEO TỪNG OA, KHÔNG VÀO BẢNG `zalo_oa_token`
---------------------------------------------------------------
Bảng ấy là chỗ cất của OA cấu hình bằng `.env` — một app, một token, toàn
cục. Tài khoản tạo từ đây có credential riêng trong vault, và
`agent/channels/factory.py` đã nối sẵn `on_credentials_rotated` để token
xoay vòng ghi ngược vào đúng chỗ đó.

Ghi cả hai nơi là tạo HAI nguồn sự thật cho một khoá tự đổi mỗi giờ: bản
trong vault xoay, bản trong bảng đứng yên, và thứ đọc nhầm bản đứng yên sẽ
cầm một token đã chết — ngừng gửi được trong im lặng, đúng kiểu hỏng mà
CLAUDE.md xếp đầu bảng.
"""
from __future__ import annotations

from contextvars import ContextVar
import base64
import hashlib
import html
import secrets
import time
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse

from agent.core.tls import ngu_canh_tls
from agent import cau_hinh_dong, db
from agent.config import settings

from agent.api.phu_thuoc import can_quyen
from agent.omnichannel.accounts import cong_nen_tang

router = APIRouter(prefix="/api/connect/zalo-oa", tags=["oauth-zalo-oa"])

# Một lượt cấp quyền kéo dài chưa tới một phút. Để dài hơn là giữ một bí
# mật dùng một lần sống lâu hơn mức cần thiết.
STATE_SONG_GIAY = 600.0

URL_CAP_QUYEN = "https://oauth.zaloapp.com/v4/oa/permission"
URL_HO_SO_OA = "https://openapi.zalo.me/v2.0/oa/getoa"


class KhoPKCE:
    """
    Giữ `state` và `code_verifier` của các lượt đang dở. Dùng một lần rồi bỏ.

    Không có `state`, kẻ khác dụ được quản trị mở một link callback dựng
    sẵn và hệ thống nối MỘT OA CỦA CHÚNG vào — rồi tin khách đi qua tài
    khoản người lạ. Đó là CSRF, và OAuth sinh ra `state` đúng để chặn.
    """

    def __init__(self) -> None:
        # state -> (hạn, user_id, code_verifier, vân tay cấu hình lúc bắt đầu)
        self._cho: dict[str, tuple[float, Any, str, str]] = {}

    def _don(self) -> None:
        bay_gio = time.time()
        for s in [s for s, (han, _, _, _) in self._cho.items() if han < bay_gio]:
            self._cho.pop(s, None)

    def tao(self, user_id: Any, *, van_tay: str = "") -> tuple[str, str]:
        """Trả `(state, code_challenge)` và nhớ verifier, actor, dấu vân tay cấu hình."""
        self._don()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        self._cho[state] = (time.time() + STATE_SONG_GIAY, user_id, verifier, van_tay)
        return state, thach_thuc_tu(verifier)

    def nhan_kem_van_tay(self, state: str) -> tuple[Any, str, str]:
        """Lấy `(user_id, verifier, van_tay)` và XOÁ."""
        muc = self._cho.pop(state or "", None)
        if muc is None or muc[0] < time.time():
            raise HTTPException(400, (
                "Lượt cấp quyền đã hết hạn hoặc không hợp lệ. "
                "Quay lại dashboard và bấm “Nối Zalo OA” lần nữa."))
        return muc[1], muc[2], muc[3]

    def nhan(self, state: str) -> tuple[Any, str]:
        """Lấy ra và XOÁ. Callback phát lại lần hai không nối thêm gì nữa."""
        user_id, verifier, _vt = self.nhan_kem_van_tay(state)
        return user_id, verifier


def thach_thuc_tu(verifier: str) -> str:
    """
    code_challenge = base64url(sha256(verifier)), KHÔNG có dấu `=` đệm.

    Tách ra thành hàm để test kiểm được bằng vector tự tính — sai một bước
    ở đây thì Zalo từ chối ở bước đổi token, cách chỗ sai hai request.
    """
    return base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).decode().rstrip("=")


_KHO = KhoPKCE()


_KHOA_OAUTH_ZALO = ("PUBLIC_BASE_URL", "ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY")
_ZALO_PHIEN_CHUP: ContextVar[tuple[str, str] | None] = ContextVar(
    "zalo_oa_phien_chup", default=None
)


def _van_tay_cau_hinh(app_id: str, secret: str, redirect_uri: str) -> str:
    return hashlib.sha256(f"{app_id}\n{secret}\n{redirect_uri}".encode()).hexdigest()[:16]


def _app_id_va_secret() -> tuple[str, str]:
    chup = _ZALO_PHIEN_CHUP.get()
    if chup is not None:
        return chup
    try:
        cau_hinh_dong.kiem_loi(khoa=("ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY"))
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    app_id = cau_hinh_dong.lay("ZALO_OA_APP_ID")
    secret = cau_hinh_dong.lay("ZALO_OA_SECRET_KEY")
    if not app_id or not secret:
        raise HTTPException(503, (
            "Chưa cấu hình ZALO_OA_APP_ID và ZALO_OA_SECRET_KEY (trong Thiết lập nền tảng "
            "hoặc .env). Đây là thông tin của ỨNG DỤNG Zalo, khác token của từng OA — "
            "khai một lần, rồi nối được nhiều OA bằng nút này."))
    return app_id, secret


def _goc_cong_khai() -> str:
    try:
        cau_hinh_dong.kiem_loi(khoa=("PUBLIC_BASE_URL",))
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    goc = (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not goc.startswith("https://"):
        raise HTTPException(503, (
            "Zalo chỉ chấp nhận địa chỉ quay về dùng HTTPS. Cấu hình Địa chỉ công khai "
            "(PUBLIC_BASE_URL) trong Thiết lập nền tảng hoặc .env trước."))
    return goc


def _dia_chi_quay_ve() -> str:
    """Qua cổng nền tảng thì Zalo quay về CỔNG — xem `oauth_meta._dia_chi_quay_ve`."""
    goc = _goc_cong_khai()
    if cong_nen_tang.dung_cho("zalo-oa"):
        return cong_nen_tang.dia_chi_quay_ve("zalo-oa")
    return goc + "/api/connect/zalo-oa/callback"


def dung_url_cap_quyen(*, app_id: str, redirect_uri: str, state: str,
                       code_challenge: str) -> str:
    return URL_CAP_QUYEN + "?" + urlencode({
        "app_id": app_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
    })


_CSS = (
    "body{font:15px/1.65 system-ui,-apple-system,sans-serif;margin:40px auto;"
    "max-width:60ch;padding:0 16px;color:#18181b}"
    "h2{margin:0 0 14px}"
    "code{background:#f4f4f5;padding:2px 6px;border-radius:4px;"
    "font:13px ui-monospace,monospace;word-break:break-all}"
    ".canh{border-left:3px solid #f59e0b;padding:2px 0 2px 14px;margin:18px 0}"
)


def _trang(tieu_de: str, than: str) -> HTMLResponse:
    """
    Trang kết quả hiện trong cửa sổ OAuth vừa mở.

    KHÔNG in token hay mã lỗi thô ra đây — người dùng hay chụp màn hình
    trang này để hỏi, và ảnh chụp thì đi khắp nơi.

    Tự làm mới cửa sổ cha nhưng KHÔNG tự đóng: trang này còn một địa chỉ
    webhook người dùng phải copy. Đóng hộ họ là làm mất thứ duy nhất khiến
    chiều nhận tin chạy được.

    `tieu_de` là CHỮ, luôn được thoát: nó chứa tên OA, do người ngoài đặt.
    Trang này nằm trên origin của dashboard, nên một cái tên mang thẻ HTML
    sẽ chạy được mã bằng chính phiên đăng nhập của người đang nối kênh.
    `than` là HTML — nơi gọi tự thoát phần không phải hằng số.
    """
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'>"
        f"<style>{_CSS}</style><h2>{html.escape(tieu_de)}</h2>{than}"
        "<p><button onclick='window.close()'>Đóng cửa sổ này</button></p>"
        "<script>setTimeout(function(){try{window.opener&&"
        "window.opener.location.reload()}catch(e){}},500)</script>")


@router.get("/start")
async def zalo_oa_start(
    user: dict = Depends(can_quyen("kenh.noi")),
) -> dict[str, Any]:
    """
    Địa chỉ màn hình cấp quyền của Zalo để dashboard mở ra.

    Không tự chuyển hướng: dashboard mở nó trong cửa sổ mới và giữ nguyên
    trang hiện tại, để lúc quay về người dùng không mất ngữ cảnh.
    """
    try:
        await cau_hinh_dong.dong_bo(khoa=_KHOA_OAUTH_ZALO)
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc
    app_id, secret = _app_id_va_secret()
    redirect_uri = _dia_chi_quay_ve()
    vt = _van_tay_cau_hinh(app_id, secret, redirect_uri)
    state, thach_thuc = _KHO.tao(user["id"], van_tay=vt)
    if cong_nen_tang.dung_cho("zalo-oa"):
        state = cong_nen_tang.boc_state(state)
    return {"url": dung_url_cap_quyen(
        app_id=app_id, redirect_uri=redirect_uri,
        state=state, code_challenge=thach_thuc)}


async def _doi_token(code: str, verifier: str) -> dict[str, Any]:
    app_id, secret = _app_id_va_secret()
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20) as khach:
        tra = await khach.post(
            settings.zalo_oa_oauth_url,
            headers={"secret_key": secret},
            data={"code": code, "app_id": app_id,
                  "grant_type": "authorization_code",
                  "code_verifier": verifier},
        )
    d: dict[str, Any] = {}
    try:
        d = tra.json() or {}
    except ValueError:
        pass
    # Zalo trả HTTP 200 kèm thân lỗi — đây là cách lỗi Zalo OA sống lâu
    # trong repo này. Coi 200 là thành công là nối một tài khoản không có
    # khoá, và nó chỉ lộ ra ở tin khách đầu tiên không gửi được.
    if not d.get("refresh_token"):
        await db.log_event("zalo_oa.oauth_loi", actor="system",
                           ma=str(d.get("error") or "")[:40])
        raise HTTPException(502, (
            "Zalo không đổi được mã lấy token. Kiểm lại địa chỉ callback đã "
            "khai trong Zalo Developers có khớp PUBLIC_BASE_URL không."))
    return d


async def _ho_so_oa(access_token: str) -> dict[str, Any]:
    """
    Tên và id của OA vừa cấp quyền.

    `oa_id` KHÔNG phải đồ trang trí: nó là `external_account_id`, thứ giữ
    cho nối lại lần hai là cập nhật khoá chứ không phải đẻ thêm một tài
    khoản trùng. Nên hỏng ở đây thì dừng, không nối bừa.
    """
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=15) as khach:
        tra = await khach.get(URL_HO_SO_OA,
                              headers={"access_token": access_token})
    try:
        data = (tra.json() or {}).get("data") or {}
    except ValueError:
        data = {}
    if not data.get("oa_id"):
        raise HTTPException(502, (
            "Zalo cấp quyền xong nhưng không trả về thông tin OA. "
            "Kiểm quyền của ứng dụng trong Zalo Developers rồi thử lại."))
    return data


def _kho_tai_khoan():
    """Service tài khoản kênh + vault. Dựng muộn để lỗi cấu hình khoá nổ ở đây."""
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.account_service import ChannelAccountService
    from agent.security.credential_vault import CredentialVault, parse_master_keys

    try:
        vault = CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except ValueError as exc:
        raise HTTPException(503, (
            "Kho credential chưa sẵn sàng: thiếu CREDENTIAL_MASTER_KEYS. "
            "Khoá của OA không có chỗ cất an toàn nên không nối."
        )) from exc
    repo = PostgresAccountRepository()
    return repo, ChannelAccountService(repo, vault)


async def _luu_tai_khoan(*, oa_id: str, ten: str, refresh_token: str,
                         nguoi_bam: Any) -> tuple[UUID, bool]:
    """
    Tạo tài khoản kênh cho OA, hoặc thay khoá nếu OA đã nối trước đó.

    Trả `(account_id, là_tài_khoản_mới)`.

    Nối lại một OA đã có PHẢI là thay khoá, không phải tạo bản sao: mỗi OA
    có một đường webhook riêng theo `account_id`, nên tài khoản thứ hai
    nghĩa là địa chỉ webhook đang khai ở Zalo trỏ vào bản cũ — bản có khoá
    đã hết hạn. Gửi được, nhận không được, và không có gì báo.
    """
    from agent import ket_noi_tich_hop
    from agent.omnichannel.accounts.account_service import AccountActor, CreateAccountCommand
    from agent.omnichannel.accounts.accounts import AccountStatus, Channel

    app_id, secret = _app_id_va_secret()
    repo, service = _kho_tai_khoan()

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
    khoa = {"app_id": app_id, "secret_key": secret,
            "refresh_token": refresh_token}

    cu = await repo.find_by_external(Channel.ZALO_OA, oa_id)
    if cu is not None:
        await service.rotate_credentials(cu.id, khoa, actor=actor)
        if cu.status in {
            AccountStatus.REAUTH_REQUIRED,
            AccountStatus.DEGRADED,
            AccountStatus.PENDING,
        }:
            await repo.update_status(cu.id, AccountStatus.ACTIVE, actor_id=actor.user_id)
        await ket_noi_tich_hop.ghi_lich_su(
            dich_vu="zalo_oa", truong="credentials", hanh_dong="doi_credential",
            bi_mat=True, sua_boi=ten_nguoi, account_id=cu.id, doi_tuong=ten,
        )
        await db.log_event(
            "channel_account.reconnected",
            actor=ten_nguoi,
            ref_id=cu.id,
            trigger="oauth_zalo_oa",
            trang_thai="active",
            ket_qua="thanh_cong",
        )
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.ket_thuc_kenh_xac_thuc(None, cu.id)
        return cu.id, False

    moi = await service.create_account(
        CreateAccountCommand(
            channel=Channel.ZALO_OA,
            display_name=ten,
            external_account_id=oa_id,
            capabilities={"send_text": True, "receive_message": True},
            metadata={"nguon": "oauth", "zalo_oa_app_id": app_id},
            credentials=khoa,
        ),
        actor=actor,
    )
    await ket_noi_tich_hop.ghi_lich_su(
        dich_vu="zalo_oa", truong="tai_khoan", hanh_dong="tao",
        sua_boi=ten_nguoi, account_id=moi.id, doi_tuong=ten,
    )
    return moi.id, True


@router.get("/callback")
async def zalo_oa_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
) -> HTMLResponse:
    """
    Zalo gọi vào đây sau khi người dùng cấp quyền.

    KHÔNG đòi đăng nhập dashboard: Zalo gọi tới và không mang cookie phiên
    của ta. Chốt thay thế là `state` dùng một lần, sinh ra ở `/start` — nơi
    VẪN đòi quyền `kenh.noi`. Không có state hợp lệ thì callback từ chối,
    nên mở đường này không mở thêm quyền gì.
    """
    if error:
        return _trang("Chưa nối được",
                      "<p>Zalo báo lỗi cấp quyền. Thử lại từ dashboard.</p>")
    if not code:
        return _trang("Chưa nối được",
                      "<p>Zalo không trả về mã cấp quyền.</p>")

    nguoi_bam, verifier, vt_bat_dau = _KHO.nhan_kem_van_tay(cong_nen_tang.mo_state(state))
    try:
        await cau_hinh_dong.dong_bo(khoa=_KHOA_OAUTH_ZALO)
        app_id, secret = _app_id_va_secret()
        goc = _goc_cong_khai()
    except (cau_hinh_dong.LoiDocCauHinhCSDL, HTTPException) as exc:
        await db.log_event(
            "zalo_oa.oauth_loi_cau_hinh", actor="system",
            error=f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}"[:200],
        )
        return _trang(
            "Cấu hình ứng dụng Zalo OA chưa sẵn sàng",
            "<p>Không đọc được cấu hình ứng dụng Zalo OA hiện hành. Kiểm tra mục "
            "<b>Thiết lập nền tảng</b> trên dashboard rồi thử lại.</p>",
        )
    redirect_uri = _dia_chi_quay_ve()
    if vt_bat_dau and vt_bat_dau != _van_tay_cau_hinh(app_id, secret, redirect_uri):
        await db.log_event("zalo_oa.oauth_cau_hinh_doi_giua_phien", actor=str(nguoi_bam))
        return _trang(
            "Cấu hình ứng dụng Zalo OA đã thay đổi",
            "<p>Cấu hình ứng dụng Zalo OA hoặc địa chỉ công khai vừa thay đổi trong lúc "
            "cấp quyền. Để không trộn thông tin cũ và mới, hãy đóng cửa sổ này và bắt "
            "đầu lại từ Dashboard.</p>",
        )

    # Giữ nguyên bộ (app_id, secret) đã kiểm khớp xuyên suốt _doi_token và
    # _luu_tai_khoan để không trộn cấu hình nếu tiến trình đồng bộ giữa chừng.
    tok_ctx = _ZALO_PHIEN_CHUP.set((app_id, secret))
    try:
        token = await _doi_token(code, verifier)
        ho_so = await _ho_so_oa(str(token.get("access_token") or ""))

        oa_id = str(ho_so["oa_id"])
        ten = str(ho_so.get("name") or "").strip() or f"Zalo OA {oa_id}"

        account_id, moi = await _luu_tai_khoan(
            oa_id=oa_id, ten=ten,
            refresh_token=str(token["refresh_token"]),
            nguoi_bam=nguoi_bam,
        )
    finally:
        _ZALO_PHIEN_CHUP.reset(tok_ctx)
    await db.log_event("zalo_oa.oauth", actor=str(nguoi_bam),
                       oa_id=oa_id, account_id=str(account_id), moi=moi)

    tieu_de = ("Đã nối “%s”" % ten) if moi else ("Đã cấp lại khoá cho “%s”" % ten)
    if cong_nen_tang.dung_cho("zalo-oa"):
        # Webhook của ứng dụng dùng chung đã trỏ về cổng: không còn bước làm
        # tay nào, nhưng tuyến phải khai được thì tin mới về — nói rõ khi chưa.
        kq = await cong_nen_tang.khai_tuyen()
        if kq.ok and not kq.xung_dot and not kq.chua_chung_minh:
            return _trang(tieu_de, "<p>Tin khách nhắn OA sẽ về mục <b>Hội thoại</b>. "
                                   "Không cần khai webhook.</p>")
        ly_do = kq.loi or ("OA này đang được một cửa hàng khác nhận tin" if kq.xung_dot
                           else "cổng nền tảng chưa xác nhận được quyền quản trị OA này")
        await db.log_event("zalo_oa.khai_tuyen_loi", actor=str(nguoi_bam), error=ly_do[:200])
        return _trang(tieu_de, "<div class='canh'><p><b>Tin khách chưa về được.</b> "
                               f"{html.escape(ly_do)}. Báo cho nhà cung cấp dịch vụ.</p></div>")
    webhook = f"{goc}/webhook/native/zalo-oa/{account_id}"
    return _trang(
        ("Đã nối “%s”" % ten) if moi else ("Đã cấp lại khoá cho “%s”" % ten),
        # Zalo KHÔNG có API đăng ký webhook — chỗ này buộc phải làm tay, và
        # thiếu nó thì gửi đi được mà tin khách không vào. Nói thẳng ra đây
        # thay vì để người dùng phát hiện bằng một khách không được trả lời.
        "<p>Khoá đã cất vào kho mã hoá, không nằm trong <code>.env</code> — "
        "Zalo xoay vòng nó mỗi giờ nên máy phải tự ghi lấy.</p>"
        "<div class='canh'><p><b>Còn một bước làm tay.</b> Zalo không cho "
        "đăng ký webhook bằng API. Vào Zalo Developers → OA của bạn → "
        "<i>Webhook</i>, dán đúng địa chỉ này:</p>"
        f"<p><code>{html.escape(webhook)}</code></p>"
        "<p>Bỏ bước này thì OA gửi đi được nhưng <b>tin khách không vào</b>, "
        "và không có dấu hiệu nào báo.</p></div>"
        "<p>Xong thì vào <b>Kết nối</b> → <b>Kiểm tra kết nối</b> để kiểm.</p>")

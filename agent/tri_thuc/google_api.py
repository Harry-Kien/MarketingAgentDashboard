"""
Đọc tài liệu GỐC từ Google Docs / Sheets / Drive bằng service account.

VÌ SAO TỰ KÝ JWT, KHÔNG DÙNG `google-auth`
-----------------------------------------
Luồng service account chỉ là: ký một JWT RS256 bằng khoá riêng, đổi lấy
access token ở `oauth2.googleapis.com/token`, rồi gọi REST với header
`Authorization: Bearer`. `pyjwt` + `cryptography` đã có trong
requirements.txt; `httpx` cũng vậy. Thêm `google-auth` + `google-api-python-
client` là kéo một cây phụ thuộc để làm đúng ba lời gọi HTTP — và mỗi lời
gọi qua `httpx` thì test giả lập được bằng `MockTransport`, không ra mạng.

KHÔNG ĐỂ BÍ MẬT VÀO LOG
-----------------------
Token chỉ đi trong header, không bao giờ trong URL (`httpx` ghi URL đầy đủ ở
INFO — lỗi đã gặp với token Meta). Khoá riêng và access token được đăng ký
với bộ che của `nhat_ky` TRƯỚC khi dùng, nên traceback có in ra cũng bị che.
`token_uri` trong tệp khoá bị BỎ QUA: một tệp JSON sửa tay trỏ nó sang máy
chủ lạ là gửi assertion đã ký cho máy chủ ấy.

CHỈ ĐỌC
-------
Phạm vi xin cấp là `drive.readonly` + `spreadsheets.readonly`. Hệ thống
không có lý do gì để ghi vào tài liệu gốc của chủ cửa hàng.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

KHOA_CAU_HINH = "GOOGLE_SERVICE_ACCOUNT_JSON"
TOKEN_URI = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3"
SHEETS = "https://sheets.googleapis.com/v4"
PHAM_VI = (
    "https://www.googleapis.com/auth/drive.readonly "
    "https://www.googleapis.com/auth/spreadsheets.readonly"
)
MIME_DOC = "application/vnd.google-apps.document"
MIME_SHEET = "application/vnd.google-apps.spreadsheet"
MIME_THU_MUC = "application/vnd.google-apps.folder"
# Tệp thường đọc thẳng được dưới dạng văn bản. PDF/Word cần bộ trích riêng —
# chưa hỗ trợ, và được BÁO là bỏ qua chứ không lặng lẽ biến mất.
MIME_VAN_BAN = ("text/plain", "text/markdown", "text/csv")
TOI_DA_TEP_THU_MUC = 200
TOI_DA_KY_TU = 400_000

# Thay được trong test: trả về httpx.AsyncClient dùng MockTransport.
tao_client: Callable[[], httpx.AsyncClient] = lambda: httpx.AsyncClient(timeout=30.0)  # noqa: E731


class GoogleChuaCauHinh(RuntimeError):
    """Chưa có khoá service account — tính năng tắt, không phải lỗi mạng."""


class LoiGoogle(RuntimeError):
    """Lỗi gọi Google. `vinh_vien` = tệp đã bị xoá hoặc mất quyền."""

    def __init__(self, thong_diep: str, *, ma_http: int = 0, vinh_vien: bool = False):
        super().__init__(thong_diep)
        self.ma_http = ma_http
        self.vinh_vien = vinh_vien


@dataclass(slots=True)
class TepNgoai:
    ma: str
    ten: str
    mime: str
    phien_ban: str
    url: str


@dataclass(slots=True)
class KhoaDichVu:
    client_email: str
    private_key: str


def doc_khoa(tho: str | None = None) -> KhoaDichVu:
    """Đọc và kiểm tệp khoá service account. Thiếu/hỏng thì nói rõ thiếu gì."""
    if tho is None:
        from agent import cau_hinh_dong

        tho = cau_hinh_dong.lay(KHOA_CAU_HINH)
        loi = cau_hinh_dong.loi_doc(KHOA_CAU_HINH)
        if loi and not tho:
            # Có khoá trong CSDL nhưng không giải mã được: KHÁC "chưa cấu
            # hình" — báo nhầm thành chưa cấu hình là người ta dán lại khoá
            # mà không ai sửa khoá chủ.
            raise GoogleChuaCauHinh(f"Không đọc được khoá service account đã lưu: {loi}")
    tho = (tho or "").strip()
    if not tho:
        raise GoogleChuaCauHinh(
            "Chưa cấu hình service account Google (GOOGLE_SERVICE_ACCOUNT_JSON). "
            "Dán tệp khoá JSON ở Trợ lý AI → Tri thức → Nguồn Google"
        )
    try:
        d = json.loads(tho)
    except ValueError as exc:
        raise GoogleChuaCauHinh("Khoá service account không phải JSON hợp lệ") from exc
    if not isinstance(d, dict) or d.get("type") != "service_account":
        raise GoogleChuaCauHinh("Tệp JSON không phải khoá service account (type khác 'service_account')")
    email = str(d.get("client_email") or "").strip()
    khoa = str(d.get("private_key") or "")
    if "@" not in email or "PRIVATE KEY" not in khoa:
        raise GoogleChuaCauHinh("Khoá service account thiếu client_email hoặc private_key")
    return KhoaDichVu(client_email=email, private_key=khoa)


def email_dich_vu() -> str | None:
    """Email service account để chủ cửa hàng chia sẻ tài liệu cho. Không phải bí mật."""
    try:
        return doc_khoa().client_email
    except GoogleChuaCauHinh:
        return None


def trang_thai_cau_hinh() -> dict[str, Any]:
    """Cho dashboard và san_sang: đã cấu hình chưa, nếu chưa thì vì sao."""
    try:
        khoa = doc_khoa()
    except GoogleChuaCauHinh as exc:
        return {"san_sang": False, "ly_do": str(exc), "email": None}
    return {"san_sang": True, "ly_do": None, "email": khoa.client_email}


_token: dict[str, Any] = {"gia_tri": None, "het": 0.0, "email": None}


def xoa_cache_token() -> None:
    _token.update(gia_tri=None, het=0.0, email=None)


def _ky_assertion(khoa: KhoaDichVu, bay_gio: int) -> str:
    import jwt

    return jwt.encode(
        {
            "iss": khoa.client_email,
            "scope": PHAM_VI,
            "aud": TOKEN_URI,
            "iat": bay_gio,
            "exp": bay_gio + 3600,
        },
        khoa.private_key,
        algorithm="RS256",
    )


async def lay_token(client: httpx.AsyncClient, khoa: KhoaDichVu | None = None) -> str:
    from agent import nhat_ky

    khoa = khoa or doc_khoa()
    bay_gio = int(time.time())
    if _token["gia_tri"] and _token["email"] == khoa.client_email and _token["het"] - 60 > bay_gio:
        return str(_token["gia_tri"])
    nhat_ky.dang_ky_bi_mat([khoa.private_key])
    try:
        assertion = _ky_assertion(khoa, bay_gio)
    except Exception as exc:  # noqa: BLE001 — khoá PEM hỏng: nói rõ, đừng in khoá
        raise GoogleChuaCauHinh(
            f"Không ký được JWT bằng private_key ({type(exc).__name__})"
        ) from exc
    nhat_ky.dang_ky_bi_mat([assertion])
    r = await client.post(
        TOKEN_URI,
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
    )
    if r.status_code >= 400:
        raise LoiGoogle(
            f"Google từ chối service account (HTTP {r.status_code}): {_ly_do(r)}",
            ma_http=r.status_code,
        )
    d = r.json()
    token = str(d.get("access_token") or "")
    if not token:
        raise LoiGoogle("Google không trả access_token")
    nhat_ky.dang_ky_bi_mat([token])
    _token.update(gia_tri=token, het=bay_gio + int(d.get("expires_in") or 3600), email=khoa.client_email)
    return token


def _ly_do(r: httpx.Response) -> str:
    """Lý do lỗi từ thân JSON của Google, cắt ngắn — không bao giờ echo header."""
    try:
        d = r.json()
    except ValueError:
        return r.text[:160]
    loi = d.get("error") if isinstance(d, dict) else None
    if isinstance(loi, dict):
        ly_do = ",".join(
            str(e.get("reason")) for e in loi.get("errors") or [] if isinstance(e, dict)
        )
        return f"{loi.get('message', '')} {ly_do}".strip()[:200]
    if isinstance(d, dict):
        return str(d.get("error_description") or loi or "")[:200]
    return ""


def _loi_tu_phan_hoi(r: httpx.Response, ma_tep: str) -> LoiGoogle:
    ly_do = _ly_do(r)
    # 403 do HẠN MỨC là tạm thời. Coi nó là "mất quyền" thì một lần chạm
    # hạn mức là cả kho tài liệu bị lưu trữ.
    # So chữ thường: Google viết cả "rateLimitExceeded" lẫn "userRateLimitExceeded".
    thuong = ly_do.lower()
    tam_thoi = "ratelimit" in thuong or "quota" in thuong or r.status_code == 429
    if r.status_code == 404 and not tam_thoi:
        return LoiGoogle(
            f"Tệp {ma_tep} không còn trên Google hoặc chưa chia sẻ cho service account",
            ma_http=404, vinh_vien=True,
        )
    if r.status_code == 403 and not tam_thoi:
        return LoiGoogle(
            f"Service account không có quyền đọc tệp {ma_tep}: {ly_do}",
            ma_http=403, vinh_vien=True,
        )
    return LoiGoogle(f"Google trả HTTP {r.status_code} cho tệp {ma_tep}: {ly_do}", ma_http=r.status_code)


class PhienGoogle:
    """Một phiên đọc: một client, một token, dùng cho cả lượt đồng bộ."""

    def __init__(self, client: httpx.AsyncClient, token: str):
        self._c = client
        self._h = {"Authorization": f"Bearer {token}"}

    async def _get(self, url: str, ma_tep: str, params: dict | None = None) -> httpx.Response:
        try:
            r = await self._c.get(url, headers=self._h, params=params)
        except httpx.HTTPError as exc:
            raise LoiGoogle(f"Không gọi được Google ({type(exc).__name__})") from exc
        if r.status_code >= 400:
            raise _loi_tu_phan_hoi(r, ma_tep)
        return r

    async def thong_tin(self, ma: str) -> TepNgoai:
        r = await self._get(
            f"{DRIVE}/files/{quote(ma, safe='')}", ma,
            {"fields": "id,name,mimeType,modifiedTime,version,webViewLink,trashed",
             "supportsAllDrives": "true"},
        )
        d = r.json()
        if d.get("trashed"):
            raise LoiGoogle(f"Tệp {ma} đã vào thùng rác trên Google", ma_http=404, vinh_vien=True)
        return _tep(d)

    async def liet_ke_thu_muc(self, ma: str) -> list[TepNgoai]:
        await self.thong_tin(ma)    # thư mục mất quyền -> lỗi vĩnh viễn rõ ràng
        ds: list[TepNgoai] = []
        trang: str | None = None
        while True:
            params = {
                "q": f"'{ma}' in parents and trashed=false",
                "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,version,webViewLink)",
                "pageSize": "100",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if trang:
                params["pageToken"] = trang
            r = await self._get(f"{DRIVE}/files", ma, params)
            d = r.json()
            ds.extend(_tep(f) for f in d.get("files") or [])
            trang = d.get("nextPageToken")
            if not trang or len(ds) >= TOI_DA_TEP_THU_MUC:
                break
        return ds[:TOI_DA_TEP_THU_MUC]

    async def van_ban_doc(self, ma: str) -> str:
        r = await self._get(
            f"{DRIVE}/files/{quote(ma, safe='')}/export", ma, {"mimeType": "text/plain"}
        )
        return r.text[:TOI_DA_KY_TU]

    async def van_ban_tep(self, ma: str) -> str:
        r = await self._get(
            f"{DRIVE}/files/{quote(ma, safe='')}", ma, {"alt": "media", "supportsAllDrives": "true"}
        )
        return r.text[:TOI_DA_KY_TU]

    async def bang(self, ma: str, pham_vi: str | None) -> list[tuple[str, list[list[str]]]]:
        """[(tên trang tính, các hàng)]. Không chỉ vùng thì đọc mọi trang tính."""
        if pham_vi:
            cac_vung = [pham_vi]
        else:
            r = await self._get(
                f"{SHEETS}/spreadsheets/{quote(ma, safe='')}", ma,
                {"fields": "sheets.properties.title"},
            )
            cac_vung = [
                str(s.get("properties", {}).get("title") or "")
                for s in r.json().get("sheets") or []
            ]
            cac_vung = [v for v in cac_vung if v]
        if not cac_vung:
            return []
        r = await self._get(
            f"{SHEETS}/spreadsheets/{quote(ma, safe='')}/values:batchGet", ma,
            {"ranges": cac_vung, "majorDimension": "ROWS"},
        )
        ra: list[tuple[str, list[list[str]]]] = []
        for vr in r.json().get("valueRanges") or []:
            ten = str(vr.get("range") or "").split("!")[0].strip("'")
            ra.append((ten, [[str(o) for o in h] for h in vr.get("values") or []]))
        return ra


_MA = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
_MAU_URL = (
    (re.compile(r"docs\.google\.com/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)"), "google_docs"),
    (re.compile(r"docs\.google\.com/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)"), "google_sheets"),
    (re.compile(r"drive\.google\.com/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]+)"), "google_drive"),
)


def phan_tich_lien_ket(lien_ket: str, loai: str | None = None) -> tuple[str, str]:
    """
    Liên kết Google (hoặc id trần) -> (loại nguồn, id). Sai thì ValueError.

    Người dùng dán thẳng thanh địa chỉ trình duyệt; bắt họ tự tách id là
    mời họ dán nhầm phần `/edit#gid=0` vào ô id.
    """
    s = (lien_ket or "").strip()
    for mau, loai_url in _MAU_URL:
        m = mau.search(s)
        if m:
            if loai and loai != loai_url:
                raise ValueError(f"Liên kết là {loai_url}, không khớp loại đã chọn {loai}")
            return loai_url, m.group(1)
    if _MA.match(s):
        if not loai:
            raise ValueError("Dán id trần thì phải chọn loại nguồn (Docs / Sheets / thư mục Drive)")
        return loai, s
    raise ValueError(
        "Không nhận ra liên kết Google. Dán liên kết Google Docs, Google Sheets "
        "hoặc thư mục Google Drive"
    )


def _tep(d: dict) -> TepNgoai:
    ma = str(d.get("id") or "")
    return TepNgoai(
        ma=ma,
        ten=str(d.get("name") or ma),
        mime=str(d.get("mimeType") or ""),
        # `version` của Drive tăng đơn điệu theo mỗi lần sửa; thiếu thì lùi
        # về modifiedTime. Đây là `source_version` — để TRUY VẾT, còn quyết
        # định có băm lại hay không dựa vào hash nội dung.
        phien_ban=str(d.get("version") or d.get("modifiedTime") or ""),
        url=str(d.get("webViewLink") or ""),
    )

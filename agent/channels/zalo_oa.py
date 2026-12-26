"""
Adapter Zalo OA — cổng chính thức, dựng sẵn và TẮT cho tới khi có khoá.

VÌ SAO CÓ FILE NÀY KHI CHƯA NỐI OA
----------------------------------
`ZaloCRMAdapter` điều khiển một nick Zalo CÁ NHÂN. Điều khoản của Zalo không
cho phép việc đó, và cái giá khi bị bắt là khoá nick — mất luôn toàn bộ lịch
sử hội thoại với khách, tức là mất chính tài sản mà hồ sơ khách đang gây
dựng. Đường đúng cho production là Official Account.

Dựng lớp này TRƯỚC khi có khoá, thay vì đợi đến lúc cần, vì hai thứ dưới đây
không bổ sung được về sau mà không viết lại phần trên:

  CỬA SỔ GỬI   OA không cho nhắn tự do bất cứ lúc nào. Ngoài cửa sổ kể từ
               tin cuối của khách thì tin bị từ chối. Toàn bộ luồng
               `handle_inbound` đã hỏi `can_send_now()` trước khi gửi —
               nhưng chỉ vì hàm đó có sẵn trong hợp đồng từ đầu. Kênh nào
               không trả lời được câu hỏi ấy sẽ đẩy `if` vào khắp nơi.

  LÀM MỚI TOKEN  `access_token` của OA sống khoảng một giờ. Một adapter chỉ
               đọc token từ `.env` sẽ chạy đúng trong buổi cài đặt rồi chết
               âm thầm sau bữa trưa — và chết theo kiểu tệ nhất: tin khách
               vẫn vào, agent vẫn soạn, chỉ có câu trả lời là không bao giờ
               tới nơi.

TRẠNG THÁI: CHƯA CHẠY VỚI API THẬT
----------------------------------
Không có khoá OA nên chưa gọi được lần nào. Những chỗ dưới đây viết theo tài
liệu Zalo và **phải đối chiếu lại** khi có tài khoản thật — đừng tin là đúng
chỉ vì test xanh, test ở đây dùng máy chủ giả:

  * tên trường trong payload webhook (`event_name`, `sender.id`, `message`)
  * đường dẫn gửi tin và hình dạng body
  * độ dài cửa sổ gửi — Zalo đã đổi con số này ít nhất một lần, nên nó nằm
    trong cấu hình (`ZALO_OA_CUA_SO_GIO`) chứ không nằm trong mã
  * cách ký webhook

`cau_hinh_du()` trả False khi thiếu khoá, nên registry không bật kênh này và
không có gì chạy nhầm. Muốn bật: điền khoá vào `.env` rồi chạy
`python -m scripts.maintenance.san_sang`.
"""
from __future__ import annotations

from agent.core.tls import ngu_canh_tls
from agent.channels.base import kha_nang

import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx

from agent import db
from agent.channels.base import (ChannelAdapter, ConnectionCheck, Delivery,
                                 InboundMessage, con_trong_cua_so)
from agent.config import settings
from agent.channels.ly_do_loi import chi_tiet_loi

# Sự kiện webhook mang tin của KHÁCH. Zalo còn đẩy nhiều loại khác (khách
# theo dõi OA, bỏ theo dõi, đã xem tin...) — không phải tin nhắn, bỏ qua.
SU_KIEN_KHACH = {
    "user_send_text",
    "user_send_image",
    "user_send_file",
    "user_send_sticker",
    "user_send_gif",
    "user_send_link",
    "user_send_audio",
    "user_send_video",
    "user_send_location",
}

# Sự kiện chỉ có tệp đính kèm, không có chữ. TÁCH RIÊNG CÓ CHỦ Ý: lỗi nghiêm
# trọng nhất từng tìm ra trong repo này là bộ đọc webhook lặng lẽ bỏ tin chỉ
# có ảnh — khách gửi ảnh vùng da rồi không ai trả lời, và không có gì báo.
#
# Hằng này từng được khai ra rồi KHÔNG AI DÙNG: `parse()` vẫn trả None khi
# không có chữ lẫn đính kèm có `url`, nên "Gửi vị trí" (chỉ có toạ độ) và
# nhãn dán chỉ có `id` rơi trong im lặng. Lời hứa nay nằm ở `CHU_THAY_THE`
# bên dưới, và test canh mọi sự kiện ở đây đều có dòng chữ gọi tên nó.
SU_KIEN_DINH_KEM = SU_KIEN_KHACH - {"user_send_text", "user_send_link"}

# Dòng chữ đứng thay cho nội dung KHÔNG ĐỌC ĐƯỢC, cùng khuôn ngoặc vuông với
# `agent/channels/telegram.py`. Bỏ lặng lẽ là khách chờ câu trả lời cho thứ
# không ai nhìn thấy; có một dòng chữ thì người trực còn biết mà hỏi lại.
# Gọi tên theo loại sự kiện để người trực biết phải hỏi lại cái gì.
CHU_THAY_THE = {
    "user_send_image": "[Khách gửi ảnh chưa đọc được]",
    "user_send_gif": "[Khách gửi ảnh động chưa đọc được]",
    "user_send_file": "[Khách gửi tệp chưa đọc được]",
    "user_send_audio": "[Khách gửi tin thoại chưa đọc được]",
    "user_send_video": "[Khách gửi video chưa đọc được]",
    "user_send_sticker": "[Khách gửi nhãn dán]",
    "user_send_location": "[Khách gửi vị trí — chưa đọc được toạ độ]",
}
CHU_THAY_THE_CHUNG = "[Khách gửi một loại tin chưa đọc được]"

# Đổi token sớm hơn hạn một quãng. Làm mới đúng lúc hết hạn là canh một cuộc
# đua mà mình chắc chắn thua: token chết giữa đường bay của request.
_DEM_TRUOC_GIAY = 300


def _doc_dinh_kem(payload: dict) -> list[dict]:
    """
    Ảnh và tệp khách gửi, chuẩn hoá về đúng hình dạng dashboard đang vẽ.

    Giữ nguyên khoá `loai`/`url`/`goc` như adapter Chatwoot. Đây không phải
    trùng lặp tình cờ — dashboard đọc đúng ba khoá đó (`dashboard/app.js`),
    nên kênh nào trả khác là ảnh vỡ trên màn hình người trực.
    """
    ra = []
    for a in _ds_dinh_kem(payload):
        tep = _tu_dien(a.get("payload"))
        url = str(tep.get("url") or tep.get("thumbnail") or "")
        if not url:
            continue
        ra.append({
            "loai": str(a.get("type") or "file"),
            # Ảnh của Zalo nằm trên CDN công khai, không đòi phiên đăng nhập
            # như Chatwoot — nên không cần proxy, dùng thẳng được.
            "url": url,
            "goc": url,
        })
    return ra


def _tu_dien(gia_tri: Any) -> dict:
    """
    Giá trị nếu nó là dict, không thì dict rỗng.

    Payload đến từ bên ngoài và tên trường của kênh này chưa đối chiếu với
    webhook thật: một trường lẽ ra là object mà lại là chuỗi sẽ làm `.get`
    ném, webhook trả 500, và Zalo gửi lại mãi một tin không bao giờ vào.
    """
    return gia_tri if isinstance(gia_tri, dict) else {}


def _ds_dinh_kem(payload: dict) -> list[dict]:
    """Các đính kèm có hình dạng đọc được; hình dạng lạ thì coi như không có."""
    ds = _tu_dien(payload.get("message")).get("attachments")
    if not isinstance(ds, list):
        return []
    return [a for a in ds if isinstance(a, dict)]


def _la_toa_do(gia_tri: Any) -> bool:
    if isinstance(gia_tri, bool):
        return False
    return isinstance(gia_tri, (int, float)) or (
        isinstance(gia_tri, str) and bool(gia_tri.strip()))


def _chu_thay_the(su_kien: str, payload: dict) -> str:
    """
    Dòng chữ cho một tin của khách mà không có chữ lẫn tệp đọc được.

    TOẠ ĐỘ: HÌNH DẠNG ĐANG GIẢ ĐỊNH, CHƯA ĐỐI CHIẾU VỚI WEBHOOK THẬT. Mã
    này coi sự kiện `user_send_location` mang
    `message.attachments[].payload.coordinates` với `latitude`/`longitude`;
    chưa có tin vị trí thật nào đi qua kênh này để xác nhận, và phải kiểm
    lại khi có OA thật. Vì thế đọc theo kiểu chịu được thiếu trường: đoán
    sai tên trường thì mất TOẠ ĐỘ (người trực hỏi lại được), không mất TIN.
    """
    if su_kien == "user_send_location":
        for a in _ds_dinh_kem(payload):
            tep = _tu_dien(a.get("payload"))
            # Lui về chính `payload` khi không có `coordinates`: rẻ, và đỡ
            # một cách đoán sai độ lồng của trường.
            toa_do = _tu_dien(tep.get("coordinates")) or tep
            vi_do, kinh_do = toa_do.get("latitude"), toa_do.get("longitude")
            # Đủ CẢ HAI, và đều là số hoặc chuỗi, mới in: "10.7, None" hay
            # một object lồng in thẳng ra trông như một toạ độ thật, và
            # người trực sẽ chép nó cho bên giao hàng.
            if _la_toa_do(vi_do) and _la_toa_do(kinh_do):
                return f"[Khách gửi vị trí: {vi_do}, {kinh_do}]"
    return CHU_THAY_THE.get(su_kien, CHU_THAY_THE_CHUNG)


class ZaloOAAdapter(ChannelAdapter):
    name = "zalo_oa"
    KHA_NANG_KENH = kha_nang(van_ban=True, nhan_anh=True, nhan_tep=True, gui_anh=True,
                             da_gui=True)

    def __init__(
        self,
        *,
        account_id: UUID | None = None,
        credentials: Mapping[str, Any] | None = None,
        on_credentials_rotated: (
            Callable[[Mapping[str, Any]], Awaitable[None]] | None
        ) = None,
        on_credentials_reload: (
            Callable[[], Awaitable[Mapping[str, Any] | None]] | None
        ) = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(account_id=account_id)
        from agent import cau_hinh_dong

        self._credentials_supplied = credentials is not None
        self._credentials = dict(credentials or {})
        self._app_id = str(
            self._credentials.get("app_id") or cau_hinh_dong.lay("ZALO_OA_APP_ID")
        )
        self._secret_key = str(
            self._credentials.get("secret_key") or cau_hinh_dong.lay("ZALO_OA_SECRET_KEY")
        )
        self._refresh_token = str(
            self._credentials.get("refresh_token")
            or settings.zalo_oa_refresh_token
        )
        self._oauth_url = str(
            self._credentials.get("oauth_url") or settings.zalo_oa_oauth_url
        )
        self._window_hours = float(
            self._credentials.get("window_hours")
            or settings.zalo_oa_cua_so_gio
            or 0
        )
        self._on_credentials_rotated = on_credentials_rotated
        self._on_credentials_reload = on_credentials_reload
        api_base = str(
            self._credentials.get("api_base") or settings.zalo_oa_api_base
        )
        self._api_base = api_base.rstrip("/")
        self._client = client or httpx.AsyncClient(
            verify=ngu_canh_tls(),
            base_url=self._api_base, timeout=20.0
        )
        # Token nằm trong bộ nhớ tiến trình; bản bền nằm trong CSDL. Giữ
        # cả hai vì mỗi lượt gửi mà hỏi CSDL một lần là công vô ích.
        self._token: str = ""
        self._het_han: float = 0.0

    def cau_hinh_du(self) -> bool:
        return bool(
            self._app_id
            and self._secret_key
            and (self._refresh_token or self._token)
        )

    # HAI PHIÊN BẢN API CÙNG TỒN TẠI, VÀ ZALO KHÔNG GỘP CHÚNG.
    #
    # Đo được trên OA thật (03.09.2026), cùng một access token:
    #
    #     v3.0/oa/message/cs    hoạt động   <- gửi tin
    #     v3.0/oa/getoa         error 404 "empty or invalid API"
    #     v2.0/oa/getoa         hoạt động   <- thông tin OA
    #     v3.0/oa/upload/image  error 404 "empty or invalid API"
    #     v2.0/oa/upload/image  hoạt động   <- error -201 "File not exist"
    #                                          nghĩa là ĐƯỜNG CÓ, chỉ thiếu file
    #
    # Nên KHÔNG hạ cả `api_base` xuống v2.0: làm vậy là chữa hai đường và
    # phá đường gửi tin, tức là đổi một lỗi chưa ai gặp lấy một lỗi ai cũng
    # gặp.
    #
    # `error` nằm trong THÂN JSON chứ không nằm ở mã HTTP: cả hai lượt gọi
    # đều trả HTTP 200. Đó là lý do lỗi này sống được lâu — mọi phép kiểm
    # nhìn `status_code` đều thấy xanh.
    def _url_v2(self, duong: str) -> str:
        """Đường dẫn trên v2.0, dựng từ `api_base` để vẫn ghim được lúc test."""
        goc = self._api_base
        if "/v3.0/" in goc:
            goc = goc.replace("/v3.0/", "/v2.0/")
        elif goc.endswith("/v3.0"):
            goc = goc[: -len("/v3.0")] + "/v2.0"
        return f"{goc}/{duong.lstrip('/')}"

    # ---------------- token ----------------

    async def access_token_con_han(self) -> str:
        """Cho nơi cần CHỨNG MINH quyền với OA (cổng nền tảng), không phải để gửi tin."""
        return await self._lay_token()

    async def _lay_token(self) -> str:
        """
        Access token còn sống, làm mới nếu cần.

        REFRESH TOKEN CỦA ZALO XOAY VÒNG: mỗi lần đổi, Zalo trả về một
        refresh token MỚI và vô hiệu cái cũ. Ghi đè lại là bắt buộc — quên
        ghi thì lần làm mới sau dùng token đã chết, và kênh im lặng ngừng
        gửi được. Cái cũ không dùng lại được, kể cả khi khởi động lại app.

        Nên bản bền phải nằm trong CSDL, không nằm trong `.env`: `.env` là
        file người sửa tay, còn thứ này máy phải tự ghi mỗi giờ.
        """
        if self._token and time.time() < self._het_han - _DEM_TRUOC_GIAY:
            return self._token

        refresh = await self._doc_refresh_da_luu() or self._refresh_token
        if not refresh:
            return ""

        try:
            return await self._doi_refresh(refresh)
        except RuntimeError:
            # KHOÁ TRONG TAY BỊ TỪ CHỐI — ĐỌC LẠI KHO ĐÚNG MỘT LẦN.
            #
            # Zalo giết refresh token cũ ngay khi nó được dùng (đo được
            # 14.09.2026: lượt thứ hai trả `error=-14014 Invalid refresh
            # token`). Mà hai đường cùng cầm khoá của một OA: adapter dài
            # hạn mà `get_for_account()` cache cho outbox worker, và adapter
            # riêng mà nút “Xác minh provider” dựng ra. Bên nào làm mới
            # trước là bên kia cầm khoá đã chết.
            #
            # Không có nhánh này thì adapter đang cache chết tới lúc khởi
            # động lại tiến trình: `_doc_refresh_da_luu()` trả lại chính bản
            # trong bộ nhớ khi credential đến từ vault, nên nó không bao giờ
            # thấy khoá mới. Dashboard vẫn xanh, tin chết trong outbox.
            moi = await self._doc_lai_khoa()
            if not moi or moi == refresh:
                raise
            return await self._doi_refresh(moi)

    async def _doi_refresh(self, refresh: str) -> str:
        """Một lượt đổi refresh token lấy access token. Hỏng thì NỔ."""
        app_id = self._app_id
        secret_key = self._secret_key
        if not self._credentials.get("app_id") or not self._credentials.get("secret_key"):
            from agent import cau_hinh_dong

            await cau_hinh_dong.dong_bo(khoa=("ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY"))
            if not self._credentials.get("app_id"):
                app_id = cau_hinh_dong.lay("ZALO_OA_APP_ID")
                self._app_id = app_id
            if not self._credentials.get("secret_key"):
                secret_key = cau_hinh_dong.lay("ZALO_OA_SECRET_KEY")
                self._secret_key = secret_key
        r = await self._client.post(
            self._oauth_url,
            data={
                "app_id": app_id,
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            },
            headers={"secret_key": secret_key},
        )
        r.raise_for_status()
        d = r.json()
        token = str(d.get("access_token") or "")
        if not token:
            # Zalo trả 200 kèm thân lỗi. Coi 200 là thành công ở đây nghĩa
            # là ghi một token rỗng đè lên token đang chạy.
            raise RuntimeError(f"Zalo OA không trả access_token: {str(d)[:200]}")

        self._token = token
        self._het_han = time.time() + float(d.get("expires_in") or 3600)
        if (moi := str(d.get("refresh_token") or "")):
            await self._luu_refresh(moi)
        return token

    async def _doc_lai_khoa(self) -> str:
        """
        Refresh token mới nhất trong kho, nếu có đường đọc lại.

        Trả chuỗi rỗng khi không có đường — và người gọi phải NỔ tiếp chứ
        không được nuốt. Thiếu lưới không được biến thành im lặng.
        """
        if self._on_credentials_reload is None:
            return ""
        try:
            lam_moi = await self._on_credentials_reload()
        except Exception:      # noqa: BLE001 - kho hỏng không được che lỗi gốc
            return ""
        if not lam_moi:
            return ""
        token = str(lam_moi.get("refresh_token") or "")
        if token:
            self._refresh_token = token
            self._credentials["refresh_token"] = token
        return token

    async def _doc_refresh_da_luu(self) -> str:
        if self._credentials_supplied:
            return self._refresh_token
        r = await db.fetchrow(
            "SELECT refresh_token FROM zalo_oa_token WHERE app_id = $1",
            self._app_id,
        )
        return str(r["refresh_token"]) if r else ""

    async def _luu_refresh(self, token: str) -> None:
        self._refresh_token = token
        self._credentials["refresh_token"] = token
        if self._credentials_supplied:
            if self._on_credentials_rotated is not None:
                await self._on_credentials_rotated(self._credentials)
            return
        await db.execute(
            """
            INSERT INTO zalo_oa_token (app_id, refresh_token, updated_at)
            VALUES ($1, $2, now())
            ON CONFLICT (app_id) DO UPDATE
                SET refresh_token = EXCLUDED.refresh_token, updated_at = now()
            """,
            self._app_id, token,
        )

    # ---------------- vào ----------------

    def parse(self, payload: dict) -> InboundMessage | None:
        """
        Webhook Zalo OA -> InboundMessage.

        KHÔNG lọc theo `text` rỗng. Tin chỉ có ảnh vẫn là tin — xem
        `SU_KIEN_DINH_KEM` ở đầu file để biết vì sao câu này quan trọng.

        Chỉ còn HAI đường trả None: sự kiện không phải tin của khách (đã
        xem, theo dõi, tin do chính OA gửi…) và thiếu `sender.id` — không
        biết của ai thì không có hội thoại nào để đặt tin vào. Đường thứ
        hai được webhook ghi nhật ký WARNING, vì nó là tin khách bị bỏ.
        """
        su_kien = str(payload.get("event_name") or "")
        if su_kien not in SU_KIEN_KHACH:
            return None

        nguoi = _tu_dien(payload.get("sender"))
        khach = str(nguoi.get("id") or "")
        if not khach:
            return None

        tin = _tu_dien(payload.get("message"))
        text = str(tin.get("text") or "").strip()
        dinh_kem = _doc_dinh_kem(payload)
        if not text and not dinh_kem:
            # Trước đây chỗ này `return None` với chú thích "sự kiện rỗng
            # thật". Không có rỗng thật ở đây: sự kiện đã thuộc nhóm tin
            # của khách và có người gửi, tức là có một người đang chờ. Vị
            # trí (chỉ có toạ độ) và nhãn dán chỉ có `id` rơi đúng vào nhánh
            # này và biến mất không một dòng nhật ký.
            text = _chu_thay_the(su_kien, payload)

        # OA không có khái niệm "hội thoại" tách khỏi người gửi: mỗi khách là
        # một luồng. Dùng luôn id khách làm conversation_ref.
        return InboundMessage(
            account_id=self.account_id,
            channel=self.name,
            conversation_ref=khach,
            customer_ref=khach,
            customer_name=str(nguoi.get("name") or "") or "Khách",
            text=text,
            dedupe_key=f"{self.name}:{tin.get('msg_id') or payload.get('timestamp')}",
            received_at=_thoi_diem(payload.get("timestamp")),
            attachments=dinh_kem,
            meta={"nen_tang": "zalo", "su_kien": su_kien},
        )

    # ---------------- ra ----------------

    async def send_text(self, conversation_ref: str, text: str) -> Delivery:
        if not self.cau_hinh_du():
            return Delivery(False, "Zalo OA chưa cấu hình")
        try:
            token = await self._lay_token()
            if not token:
                return Delivery(False, "không lấy được access_token")
            r = await self._client.post(
                "/message/cs",
                headers={"access_token": token},
                json={
                    "recipient": {"user_id": conversation_ref},
                    "message": {"text": text},
                },
            )
        except (httpx.HTTPError, RuntimeError) as exc:
            return Delivery(False, str(exc)[:200])
        return _doc_ket_qua(r)

    async def send_file(
        self, conversation_ref: str, path: str, caption: str = ""
    ) -> Delivery:
        """
        Gửi ảnh. Zalo OA đòi TẢI LÊN TRƯỚC rồi mới gửi bằng `attachment_id`,
        không nhận đường dẫn cục bộ như Chatwoot.

        Hai bước, và bước một hỏng thì dừng — gửi tiếp bằng một id rỗng chỉ
        tạo thêm một lỗi khó đọc hơn.
        """
        if not self.cau_hinh_du():
            return Delivery(False, "Zalo OA chưa cấu hình")
        if not os.path.exists(path):
            return Delivery(False, f"không thấy file: {path}")
        try:
            token = await self._lay_token()
            if not token:
                return Delivery(False, "không lấy được access_token")

            with open(path, "rb") as fh:
                up = await self._client.post(
                    self._url_v2("upload/image"),
                    headers={"access_token": token},
                    files={"file": (os.path.basename(path), fh)},
                )
            kq_up = _doc_ket_qua(up)
            if not kq_up.ok:
                return Delivery(False, f"tải ảnh lên hỏng: {kq_up.detail}")
            anh_id = ((up.json().get("data") or {}).get("attachment_id") or "")
            if not anh_id:
                return Delivery(False, "Zalo không trả attachment_id")

            r = await self._client.post(
                "/message/cs",
                headers={"access_token": token},
                json={
                    "recipient": {"user_id": conversation_ref},
                    "message": {
                        "text": caption or "",
                        "attachment": {
                            "type": "template",
                            "payload": {
                                "template_type": "media",
                                "elements": [
                                    {"media_type": "image", "attachment_id": anh_id}
                                ],
                            },
                        },
                    },
                },
            )
        except (httpx.HTTPError, RuntimeError, OSError) as exc:
            return Delivery(False, str(exc)[:200])
        return _doc_ket_qua(r)

    async def lay_ten_khach(self, user_id: str) -> str:
        """
        Tên thật của khách, hỏi Zalo bằng `v3.0/oa/user/detail`.

        Webhook Zalo OA chỉ mang `sender.id`, không mang tên — nên không hỏi
        thì người trực nhìn danh sách hội thoại thấy toàn “Khách” và phải mở
        từng cái ra mới biết ai là ai. Đây đúng khuôn Facebook đang dùng
        (`agent/channels/ten_khach.py`); OA là kênh chạy thật nên không được
        kém hơn.

        THAM SỐ ĐI TRONG MỘT CHUỖI JSON TÊN `data`
        ------------------------------------------
        Zalo không nhận query rời `?user_id=...`; phải bọc trong `data`. Gửi
        rời thì Zalo trả `error != 0` kèm HTTP 200 — im lặng và khó đọc.

        HỎNG THÌ TRẢ RỖNG, KHÔNG NÉM
        ----------------------------
        Tên chỉ để hiển thị; tin nhắn của khách mới là việc chính. Để việc
        lấy tên làm hỏng việc nhận tin là đánh đổi sai hoàn toàn.

        CHƯA ĐỐI CHIẾU ĐƯỢC VỚI KHÁCH THẬT: OA của cửa hàng chưa có hội
        thoại nào (đo 14.09.2026), nên tên trường trả về mới theo tài liệu.
        Vì thế đọc `display_name` trước rồi lui về `name`/`user_alias` —
        đoán sai một trường không được làm mất cả tên.
        """
        if not user_id:
            return ""
        try:
            token = await self._lay_token()
            if not token:
                return ""
            r = await self._client.get(
                "/user/detail",
                headers={"access_token": token},
                params={"data": json.dumps({"user_id": user_id})},
            )
            if r.status_code >= 400:
                return ""
            d = r.json() or {}
            # Zalo báo lỗi nghiệp vụ trong THÂN kèm HTTP 200. Bỏ qua `error`
            # là đọc một thân lỗi thành tên khách.
            if d.get("error") not in (0, None):
                return ""
            ho_so = d.get("data") or {}
            if not isinstance(ho_so, dict):
                return ""
            for khoa in ("display_name", "name", "user_alias"):
                if (ten := str(ho_so.get(khoa) or "").strip()):
                    return ten
            return ""
        except Exception:      # noqa: BLE001 — xem docstring
            return ""

    # ---------------- luật riêng của kênh ----------------

    async def can_send_now(self, conversation_ref: str) -> bool:
        """
        Còn trong cửa sổ được nhắn tự do không?

        ĐÂY LÀ KHÁC BIỆT LỚN NHẤT so với Zalo cá nhân, và là lý do
        `can_send_now()` có mặt trong hợp đồng ngay từ đầu. Ngoài cửa sổ,
        tin tự do bị Zalo từ chối; muốn liên hệ phải dùng ZNS với mẫu đã
        duyệt — một cơ chế khác hẳn, không phải việc của adapter này.

        Đo từ tin CUỐI CỦA KHÁCH, không phải tin cuối của hội thoại: agent
        tự nhắn thêm không mở lại cửa sổ, nếu không thì chỉ cần agent nói
        chuyện một mình là cửa sổ không bao giờ đóng.

        Không tra được CSDL thì trả False. Chặn nhầm một tin gửi được thì
        người trực thấy nhật ký `escalate.khong_gui_duoc` và nhắn tay; đoán
        bừa là True thì tin bay vào hư không và không ai biết.
        """
        return await con_trong_cua_so(
            self.name,
            conversation_ref,
            self._window_hours,
            account_id=self.account_id,
        )

    async def verify_connection(self) -> ConnectionCheck:
        if not self.cau_hinh_du():
            return ConnectionCheck(False, "provider.unauthorized")
        try:
            token = await self._lay_token()
            response = await self._client.get(
                self._url_v2("getoa"),
                headers={"access_token": token},
            )
        except (httpx.HTTPError, RuntimeError) as exc:
            return ConnectionCheck(False, "provider.unreachable", detail=chi_tiet_loi(exc))
        if response.status_code in {401, 403}:
            return ConnectionCheck(False, "provider.unauthorized")
        try:
            payload = response.json()
        except ValueError:
            return ConnectionCheck(False, "provider.invalid_response")
        if response.is_error or payload.get("error") not in {0, None}:
            return ConnectionCheck(False, "provider.rejected", detail={"provider_code": payload.get("error")})
        data = payload.get("data") or {}
        provider_id = str(data.get("oa_id") or data.get("id") or "").strip()
        if not provider_id:
            return ConnectionCheck(False, "provider.identity_missing")
        return ConnectionCheck(True, "provider.ok", provider_id, {"name": str(data.get("name") or "")[:120]})

    async def aclose(self) -> None:
        await self._client.aclose()


def _doc_ket_qua(r: httpx.Response) -> Delivery:
    """
    Zalo trả HTTP 200 kèm `error != 0` khi hỏng. Chỉ nhìn mã HTTP là coi
    mọi lỗi nghiệp vụ — hết hạn mức, ngoài cửa sổ, sai user_id — thành
    thành công.
    """
    if r.status_code >= 400:
        return Delivery(False, f"{r.status_code} {r.text[:200]}")
    try:
        d = r.json()
    except ValueError:
        return Delivery(False, f"phản hồi không phải JSON: {r.text[:200]}")
    ma = d.get("error")
    if ma in (0, None):
        data = d.get("data") or {}
        provider_id = ""
        if isinstance(data, dict):
            provider_id = str(
                data.get("message_id") or data.get("msg_id") or ""
            )
        return Delivery(True, provider_message_id=provider_id)
    return Delivery(False, f"error={ma} {str(d.get('message') or '')[:180]}")


def _thoi_diem(value) -> datetime:
    """Zalo gửi timestamp bằng MILI giây, dạng chuỗi."""
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)

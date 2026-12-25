"""
Kênh Telegram qua Bot API chính thức.

VÌ SAO KÊNH NÀY NỐI ĐƯỢC NGAY, KHÔNG CHỜ AI DUYỆT
--------------------------------------------------
Bot Telegram do chính chủ cửa hàng tạo ở @BotFather trong một phút và dùng
được liền: không có bước xét duyệt ứng dụng như Meta hay Zalo OA. Thứ duy
nhất cần là bot token.

VÌ SAO KÉO TIN (getUpdates) CHỨ KHÔNG DÙNG WEBHOOK
--------------------------------------------------
Webhook đòi một địa chỉ HTTPS công khai. Mặc định xuất xưởng của hệ thống là
KHÔNG có địa chỉ ấy (`PUBLIC_BASE_URL` nội bộ), và tên miền tunnel đổi mỗi
lần chạy — đúng kiểu "kênh chết im lặng vì quên dán lại URL". Kéo tin bằng
long-polling thì chạy ở mọi nơi, tin vẫn về tức thì (Telegram giữ kết nối mở
tới khi có tin), và không mở thêm cửa vào nào để phải canh chữ ký. Vòng kéo
nằm ở `agent/omnichannel/accounts/telegram_nhan_tin.py`.

TOKEN NẰM TRONG ĐƯỜNG DẪN
-------------------------
`https://api.telegram.org/bot<token>/<method>` — khác mọi kênh còn lại, bí
mật không nằm ở header. Nên tệp này KHÔNG BAO GIỜ đưa thông điệp của thư viện
HTTP ra ngoài (nó hay kèm URL), và mọi lời Telegram trả về đều đi qua `che`
trước khi thành lý do lỗi. Test: tests/unit/omnichannel/test_kenh_telegram.py.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx

from agent.channels.base import (
    THREAD_NHOM,
    THREAD_RIENG,
    ChannelAdapter,
    ConnectionCheck,
    Delivery,
    InboundMessage,
    kha_nang,
    ref_nhom,
)
from agent.channels.ten_khach import ten_nhom_du_phong
from agent.core.tls import ngu_canh_tls

GOC_API = "https://api.telegram.org"

# Giới hạn của Bot API. Vượt là Telegram từ chối cả tin.
DAI_TOI_DA_TIN = 4096
DAI_TOI_DA_CHU_THICH = 1024
ANH_TOI_DA_BYTE = 10 * 1024 * 1024
_ANH_GUI_DUOC = frozenset({"image/jpeg", "image/png", "image/webp"})

# Hình dạng bot token: <id bot>:<chuỗi bí mật>. Không phải để xác thực (chỉ
# Telegram xác thực được) mà vì token được GHÉP VÀO ĐƯỜNG DẪN: một chuỗi dán
# nhầm có dấu "/" hay "?" sẽ đổi luôn địa chỉ được gọi. Đặt lỏng (độ dài tối
# thiểu thấp hơn thực tế nhiều) để ngày Telegram đổi định dạng không chặn oan.
_DANG_TOKEN = re.compile(r"^\d{3,}:[A-Za-z0-9_-]{20,}$")
_TOKEN_TRONG_CHU = re.compile(r"bot\d{3,}:[A-Za-z0-9_-]{20,}")

# Tin HỆ THỐNG của nhóm: không ai gõ, không phải lời khách.
_TIN_HE_THONG = frozenset({
    "new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo",
    "delete_chat_photo", "group_chat_created", "supergroup_chat_created",
    "channel_chat_created", "migrate_to_chat_id", "migrate_from_chat_id",
    "pinned_message", "message_auto_delete_timer_changed", "video_chat_scheduled",
    "video_chat_started", "video_chat_ended", "video_chat_participants_invited",
    "forum_topic_created", "forum_topic_edited", "forum_topic_closed",
    "forum_topic_reopened", "boost_added", "chat_background_set",
    "write_access_allowed", "users_shared", "chat_shared",
})


# Trần của sổ "tin dài gửi dở": đủ cho mọi lượt thử lại đang treo, không lớn mãi.
_GUI_DO_TOI_DA = 256


class LoiTelegram(RuntimeError):
    """Telegram từ chối, hoặc không tới được Telegram. Thông điệp ĐÃ che token."""

    def __init__(self, ma: int, mo_ta: str, thu_lai_sau: int = 0) -> None:
        super().__init__(f"Telegram {ma}: {mo_ta}" if ma else f"Không tới được Telegram: {mo_ta}")
        self.ma = ma                    # mã lỗi Telegram; 0 = lỗi mạng
        self.mo_ta = mo_ta
        self.thu_lai_sau = thu_lai_sau  # giây, khi bị giới hạn tần suất

    @property
    def token_hong(self) -> bool:
        # 401: token bị thu hồi. 404: Telegram không nhận ra token này.
        return self.ma in (401, 404)

    @property
    def webhook_dang_bat(self) -> bool:
        return self.ma == 409 and "webhook" in self.mo_ta.lower()


def cat_tin(text: str, toi_da: int = DAI_TOI_DA_TIN) -> list[str]:
    """
    Cắt một tin dài thành nhiều tin vừa giới hạn, ưu tiên cắt ở chỗ xuống dòng.

    Không cắt là Telegram từ chối CẢ tin — khách không nhận được chữ nào, còn
    outbox thử lại tám lần với đúng nội dung ấy rồi bỏ cuộc.
    """
    ra: list[str] = []
    dang: str | None = None
    for dong in text.split("\n"):
        while len(dong) > toi_da:          # một dòng dài hơn cả giới hạn: cắt cứng
            if dang is not None:
                ra.append(dang)
                dang = None
            ra.append(dong[:toi_da])
            dong = dong[toi_da:]
        if dang is None:
            dang = dong
        elif len(dang) + 1 + len(dong) <= toi_da:
            dang = f"{dang}\n{dong}"
        else:
            ra.append(dang)
            dang = dong
    if dang is not None:
        ra.append(dang)
    # Phần toàn khoảng trắng bị Telegram từ chối (400) — và một phần hỏng là
    # outbox gửi lại cả tin.
    return [p for p in ra if p.strip()]


def _doi_tuong(v: Any) -> Mapping[str, Any]:
    """Trường lẽ ra là object; thứ khác (thiếu, sai kiểu) thì coi như rỗng."""
    return v if isinstance(v, Mapping) else {}


def _ten_nguoi(nguoi: Mapping[str, Any]) -> str:
    ho_ten = " ".join(str(nguoi.get(k) or "").strip() for k in ("first_name", "last_name")).strip()
    if ho_ten:
        return ho_ten[:120]
    ten_dn = str(nguoi.get("username") or "").strip()
    return f"@{ten_dn}"[:120] if ten_dn else "Khách Telegram"


def _luc(giay: Any) -> datetime:
    try:
        return datetime.fromtimestamp(float(giay), timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return datetime.now(timezone.utc)


def _tep(loai: str, nguon: Mapping[str, Any], mime_mac_dinh: str = "") -> dict[str, Any]:
    tep: dict[str, Any] = {
        "loai": loai,
        "provider_media_id": str(nguon.get("file_id") or ""),
        "mime_type": str(nguon.get("mime_type") or mime_mac_dinh),
    }
    if nguon.get("file_size"):
        tep["size"] = nguon["file_size"]
    if nguon.get("file_name"):
        tep["ten"] = str(nguon["file_name"])[:255]
    return tep


def _loai_theo_mime(mime: str) -> str:
    for dau, loai in (("image/", "image"), ("video/", "video"), ("audio/", "audio")):
        if mime.startswith(dau):
            return loai
    return "file"


def _doc_noi_dung(msg: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """(chữ, đính kèm) của một tin. Loại chưa đọc được vẫn ra MỘT dòng chữ."""
    text = str(msg.get("text") or msg.get("caption") or "").strip()
    tep: list[dict[str, Any]] = []

    anh = [a for a in (msg.get("photo") or []) if isinstance(a, Mapping) and a.get("file_id")]
    if anh:
        # Telegram gửi cùng một ảnh ở nhiều cỡ; chỉ giữ bản lớn nhất.
        lon = max(anh, key=lambda a: (int(a.get("file_size") or 0),
                                      int(a.get("width") or 0) * int(a.get("height") or 0)))
        tep.append(_tep("image", lon, "image/jpeg"))
    tai_lieu = msg.get("document")
    if isinstance(tai_lieu, Mapping) and tai_lieu.get("file_id"):
        tep.append(_tep(_loai_theo_mime(str(tai_lieu.get("mime_type") or "")), tai_lieu))
    for khoa, loai, mime in (("video", "video", "video/mp4"), ("video_note", "video", "video/mp4"),
                             ("animation", "video", "video/mp4"), ("audio", "audio", "audio/mpeg"),
                             ("voice", "audio", "audio/ogg")):
        # `animation` luôn đi kèm một bản `document` giống hệt — đã lấy ở trên.
        if khoa == "animation" and tep:
            continue
        nguon = msg.get(khoa)
        if isinstance(nguon, Mapping) and nguon.get("file_id"):
            tep.append(_tep(loai, nguon, mime))
    nhan_dan = msg.get("sticker")
    if isinstance(nhan_dan, Mapping):
        if nhan_dan.get("file_id") and not (nhan_dan.get("is_animated") or nhan_dan.get("is_video")):
            tep.append(_tep("image", nhan_dan, "image/webp"))
        elif not text:
            text = str(nhan_dan.get("emoji") or "[Khách gửi nhãn dán]")

    if text or tep:
        return text, tep
    vi_tri = msg.get("location") or (msg.get("venue") or {}).get("location")
    if isinstance(vi_tri, Mapping):
        return f"[Khách gửi vị trí: {vi_tri.get('latitude')}, {vi_tri.get('longitude')}]", []
    danh_ba = msg.get("contact")
    if isinstance(danh_ba, Mapping):
        ten = " ".join(str(danh_ba.get(k) or "") for k in ("first_name", "last_name")).strip()
        return f"[Khách gửi danh bạ: {ten} {danh_ba.get('phone_number') or ''}]".replace("  ", " "), []
    # Bình chọn, xúc xắc, trò chơi…: bỏ lặng lẽ là khách chờ một câu trả lời
    # cho thứ không ai nhìn thấy. Một dòng chữ thì người trực còn biết mà hỏi lại.
    return "[Khách gửi một loại tin hệ thống chưa đọc được]", []


class TelegramAdapter(ChannelAdapter):
    name = "telegram"
    KHA_NANG_KENH = kha_nang(van_ban=True, nhan_anh=True, nhan_tep=True, gui_anh=True,
                             gui_tep=True, da_gui=True, dang_go=True)
    DUNG_LAI_KHI_DOI_KHOA = True

    def __init__(
        self,
        *,
        account_id: UUID,
        credentials: Mapping[str, Any],
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(account_id=account_id)
        self._token = str(credentials.get("bot_token") or "").strip()
        self._owns_client = client is None
        # Đích cố định, KHÔNG đọc từ credential: một `api_base` tuỳ ý là gửi
        # token của bot tới máy chủ của người khác.
        self._client = client or httpx.AsyncClient(
            verify=ngu_canh_tls(), base_url=GOC_API, timeout=20)
        # (chat, băm nội dung) -> số phần của một tin dài đã tới tay khách.
        self._gui_do: dict[tuple[str, str], int] = {}

    # ------------------------------------------------------------ nội bộ

    def che(self, chu: Any) -> str:
        s = str(chu or "")
        if self._token:
            s = s.replace(self._token, "***")
        return _TOKEN_TRONG_CHU.sub("bot***", s)

    def _token_dung_dang(self) -> bool:
        return bool(_DANG_TOKEN.match(self._token))

    async def _goi(self, phuong_thuc: str, *, han_giay: float | None = None,
                   **kw: Any) -> Any:
        """Gọi một phương thức Bot API. Trả `result`, hoặc ném `LoiTelegram`."""
        if not self._token_dung_dang():
            raise LoiTelegram(401, "bot token trống hoặc sai hình dạng")
        if han_giay is not None:
            kw["timeout"] = han_giay
        try:
            r = await self._client.post(f"/bot{self._token}/{phuong_thuc}", **kw)
        except httpx.HTTPError as exc:
            # CHỈ tên lớp: thông điệp của httpx hay kèm URL, mà URL chứa token.
            raise LoiTelegram(0, type(exc).__name__) from None
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, Mapping):
            # Telegram LUÔN trả JSON, kể cả khi từ chối. Thứ khác là lời của
            # một proxy đứng giữa — giữ mã 401/404 của nó là tự kết luận "token
            # hỏng", ngắt kênh và bắt người dùng đi đổi một token vẫn tốt.
            raise LoiTelegram(502, f"phản hồi không phải của Telegram (HTTP {r.status_code})")
        if not data.get("ok"):
            tham_so = data.get("parameters")
            cho = int(tham_so.get("retry_after") or 0) if isinstance(tham_so, Mapping) else 0
            raise LoiTelegram(int(data.get("error_code") or r.status_code or 0) or 502,
                              self.che(data.get("description") or f"HTTP {r.status_code}")[:200],
                              cho)
        return data.get("result")

    @staticmethod
    def _loi_gui(exc: LoiTelegram) -> str:
        """Lý do gửi hỏng, bằng lời người trực đọc được."""
        if exc.ma == 0:
            return f"Không tới được Telegram ({exc.mo_ta}) — sẽ thử lại."
        if exc.ma == 403:
            return ("Khách đã chặn bot hoặc chưa bấm Bắt đầu nên Telegram không cho gửi. "
                    "Chỉ gửi lại được khi khách nhắn cho bot trước.")
        if exc.ma == 429:
            return f"Telegram đang giới hạn tần suất — thử lại sau {exc.thu_lai_sau or 1} giây."
        if exc.token_hong:
            return "Bot token không còn hợp lệ — vào Kết nối, dán token mới cho tài khoản này."
        return f"Telegram từ chối ({exc.ma}): {exc.mo_ta}"[:300]

    # ------------------------------------------------------------ tin vào

    def parse(self, payload: dict) -> InboundMessage | None:
        """Một `Update` của Telegram -> một tin. None = không phải lời khách."""
        # Chỉ `message`: sửa tin, bài đăng kênh, bấm nút… không phải tin mới.
        msg = payload.get("message")
        if not isinstance(msg, Mapping):
            return None
        chat, nguoi = _doi_tuong(msg.get("chat")), _doi_tuong(msg.get("from"))
        chat_id = str(chat.get("id") or "")
        ma_tin = str(msg.get("message_id") or "")
        loai_chat = str(chat.get("type") or "")
        if not chat_id or not ma_tin or loai_chat not in ("private", "group", "supergroup"):
            return None
        if nguoi.get("is_bot") or any(k in msg for k in _TIN_HE_THONG):
            return None

        text, tep = _doc_noi_dung(msg)
        ten_nguoi_gui = _ten_nguoi(nguoi) if nguoi else ""
        nguoi_gui = str(nguoi.get("id") or "")
        la_nhom = loai_chat != "private"
        if la_nhom:
            # Danh tính của hội thoại nhóm là NHÓM, không phải người vừa gõ —
            # cùng lý do với Zalo cá nhân (agent/channels/zalo_personal.py).
            khach = ref_nhom(chat_id)
            ten_khach = str(chat.get("title") or "").strip()[:120] or ten_nhom_du_phong(chat_id, "Telegram")
        else:
            khach, ten_khach = chat_id, ten_nguoi_gui or "Khách Telegram"
        meta: dict[str, Any] = {"nen_tang_goc": "telegram",
                                "thread_type": THREAD_NHOM if la_nhom else THREAD_RIENG}
        if nguoi.get("username"):
            meta["username"] = str(nguoi["username"])[:64]
        return InboundMessage(
            account_id=self.account_id,
            channel=self.name,
            conversation_ref=chat_id,
            customer_ref=khach,
            customer_name=ten_khach,
            text=text,
            # Mã tin của Telegram chỉ duy nhất TRONG một chat.
            dedupe_key=f"{self.name}:{chat_id}:{ma_tin}",
            received_at=_luc(msg.get("date")),
            attachments=tep,
            meta=meta,
            la_nhom=la_nhom,
            sender_ref=nguoi_gui,
            sender_name=ten_nguoi_gui,
        )

    async def lay_cap_nhat(self, offset: int | None, cho_giay: int = 25) -> list[dict]:
        """
        Một lượt long-poll. `offset` = update_id cuối đã xử lý + 1; gửi nó đi
        cũng là báo Telegram quên mọi cập nhật cũ hơn.
        """
        than: dict[str, Any] = {"timeout": int(cho_giay), "allowed_updates": ["message"]}
        if offset is not None:
            than["offset"] = int(offset)
        # Hạn đọc phải DÀI hơn thời gian Telegram giữ kết nối, không thì lượt
        # nào không có tin cũng kết thúc bằng một lỗi hết giờ giả.
        ket_qua = await self._goi("getUpdates", json=than, han_giay=cho_giay + 15)
        return [u for u in ket_qua or [] if isinstance(u, dict)]

    async def go_webhook(self) -> None:
        """Bỏ webhook đang đặt trên bot, để kéo tin được. Không xoá tin đang chờ."""
        await self._goi("deleteWebhook", json={"drop_pending_updates": False})

    async def nguon_tai_media(self, tep: dict) -> tuple[str, dict[str, str]] | None:
        """
        Telegram chỉ gửi `file_id`: hỏi `getFile` lấy đường dẫn rồi mới tải.

        URL trả về CHỨA bot token. Worker media không lưu URL này, và
        `media.an_url` che đoạn token trước khi ghi nhật ký (có test canh).
        """
        ma_tep = str(tep.get("provider_media_id") or "").strip()
        if not ma_tep:
            return None
        try:
            ket_qua = await self._goi("getFile", json={"file_id": ma_tep})
        except LoiTelegram:
            # Tệp trên 20 MB Bot API không cho tải; worker ghi lại "kênh không
            # trả link tải" nên tệp không biến mất khỏi con số.
            return None
        duong = str((ket_qua or {}).get("file_path") or "") if isinstance(ket_qua, Mapping) else ""
        if not duong:
            return None
        goc = str(self._client.base_url).rstrip("/")
        return f"{goc}/file/bot{self._token}/{duong}", {}

    # ------------------------------------------------------------ tin ra

    async def send_text(self, conversation_ref: str, text: str) -> Delivery:
        cac_phan = cat_tin(text)
        if not cac_phan:
            return Delivery(False, "tin trống — không có chữ nào để gửi")
        # Tin dài đi thành nhiều phần. Phần sau hỏng thì outbox gửi lại CẢ tin;
        # không nhớ đã tới đâu là khách nhận phần đầu thêm một lần mỗi lượt thử.
        khoa = (str(conversation_ref), hashlib.sha256(text.encode("utf-8")).hexdigest())
        da_xong = self._gui_do.pop(khoa, 0) if len(cac_phan) > 1 else 0
        ma_cuoi = ""
        try:
            for doan in cac_phan[da_xong:]:
                ket_qua = await self._goi(
                    "sendMessage", json={"chat_id": conversation_ref, "text": doan})
                ma_cuoi = str((ket_qua or {}).get("message_id") or "")
                da_xong += 1
        except LoiTelegram as exc:
            if 0 < da_xong < len(cac_phan):
                self._gui_do[khoa] = da_xong
                while len(self._gui_do) > _GUI_DO_TOI_DA:      # cũ nhất ra trước
                    self._gui_do.pop(next(iter(self._gui_do)))
            return Delivery(False, self._loi_gui(exc))
        return Delivery(True, provider_message_id=ma_cuoi)

    async def send_file(self, conversation_ref: str, path: str, caption: str = "") -> Delivery:
        if not os.path.isfile(path):
            return Delivery(False, "không tìm thấy tệp outbound")
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        la_anh = mime in _ANH_GUI_DUOC and os.path.getsize(path) <= ANH_TOI_DA_BYTE
        phuong_thuc, o = ("sendPhoto", "photo") if la_anh else ("sendDocument", "document")
        du_lieu = {"chat_id": conversation_ref}
        if caption:
            du_lieu["caption"] = caption[:DAI_TOI_DA_CHU_THICH]
        try:
            try:
                ket_qua = await self._gui_tep(phuong_thuc, o, path, mime, du_lieu)
            except LoiTelegram as exc:
                # Ảnh quá dài/quá rộng (tổng hai cạnh > 10000, tỉ lệ > 20) bị
                # sendPhoto từ chối dù nhẹ hơn 10 MB. Gửi như tệp thì khách vẫn
                # nhận được — hơn là báo "gửi hỏng" cho một ảnh hoàn toàn bình thường.
                if not (la_anh and exc.ma == 400):
                    raise
                ket_qua = await self._gui_tep("sendDocument", "document", path, mime, du_lieu)
        except OSError as exc:
            return Delivery(False, f"{type(exc).__name__}: không đọc được tệp để gửi")
        except LoiTelegram as exc:
            return Delivery(False, self._loi_gui(exc))
        return Delivery(True, provider_message_id=str((ket_qua or {}).get("message_id") or ""))

    async def _gui_tep(self, phuong_thuc: str, o: str, path: str, mime: str,
                       du_lieu: dict[str, str]) -> Any:
        with open(path, "rb") as tep:
            return await self._goi(phuong_thuc, data=du_lieu, han_giay=120,
                                   files={o: (os.path.basename(path), tep, mime)})

    async def bao_dang_go(self, conversation_ref: str, bat: bool) -> None:
        # Telegram tự tắt dấu "đang gõ" sau vài giây — không có lệnh tắt.
        if not bat:
            return
        try:
            await self._goi("sendChatAction",
                            json={"chat_id": conversation_ref, "action": "typing"})
        except LoiTelegram:
            pass   # chỉ là hiệu ứng; hỏng thì câu trả lời vẫn đi

    # ------------------------------------------------------------ xác minh

    async def verify_connection(self) -> ConnectionCheck:
        if not self._token_dung_dang():
            ly_do = ("Bot token không đúng hình dạng. Token do @BotFather cấp có dạng "
                     "123456789:AA… — dán nguyên chuỗi ấy, không phải tên bot.")
            return ConnectionCheck(False, "telegram.token_sai_dang",
                                   detail={"ly_do": ly_do, "message": ly_do})
        try:
            bot = await self._goi("getMe")
        except LoiTelegram as exc:
            if exc.token_hong:
                ly_do = "Telegram không nhận bot token này — lấy token mới ở @BotFather."
                return ConnectionCheck(False, "provider.unauthorized",
                                       detail={"ly_do": ly_do, "message": ly_do})
            if exc.ma == 0:
                return ConnectionCheck(False, "provider.unreachable",
                                       detail={"error_type": exc.mo_ta,
                                               "ly_do": "Không tới được api.telegram.org."})
            return ConnectionCheck(False, "provider.error",
                                   detail={"ly_do": f"Telegram {exc.ma}: {exc.mo_ta}"})
        bot = bot if isinstance(bot, Mapping) else {}
        ma_bot = str(bot.get("id") or "")
        if not ma_bot:
            return ConnectionCheck(False, "provider.error",
                                   detail={"ly_do": "Telegram không trả mã bot."})
        return ConnectionCheck(True, "telegram.ready", ma_bot, detail={
            "username": str(bot.get("username") or ""),
            "ten": str(bot.get("first_name") or ""),
        })

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

"""
Kênh Telegram: đọc đúng tin, gửi đúng chỗ, và KHÔNG để lộ bot token.

VÌ SAO TOKEN LÀ MỐI LO RIÊNG CỦA KÊNH NÀY
-----------------------------------------
Mọi kênh khác gửi bí mật trong header. Telegram đặt nó ngay trong ĐƯỜNG DẪN:
`https://api.telegram.org/bot<token>/sendMessage`, và link tải tệp cũng vậy.
Nghĩa là bất kỳ chỗ nào ghi lại một URL — nhật ký, lý do lỗi, cột `media_loi`
— đều là chỗ token có thể nằm lại vĩnh viễn. Ai có token là điều khiển được
bot: đọc tin khách, nhắn thay cửa hàng.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from agent.channels.base import la_ref_nhom
from agent.channels.telegram import LoiTelegram, TelegramAdapter

TOKEN = "123456789:AAExampleTokenKhongCoThat_abcdefghijklmno"
ACC = uuid.UUID("11111111-1111-1111-1111-111111111111")


def _adapter(handler=None, token: str = TOKEN) -> TelegramAdapter:
    client = None
    if handler is not None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                   base_url="https://api.telegram.org")
    return TelegramAdapter(account_id=ACC, credentials={"bot_token": token}, client=client)


def _tin(text: str | None = "Shop ơi còn serum không?", **doi) -> dict:
    msg = {
        "message_id": 42, "date": 1787760000,
        "from": {"id": 555, "is_bot": False, "first_name": "Lan", "last_name": "Nguyễn",
                 "username": "lan_ng"},
        "chat": {"id": 555, "type": "private"},
    }
    if text is not None:
        msg["text"] = text
    msg.update(doi)
    return {"update_id": 9001, "message": msg}


def _ok(result) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


# ------------------------------------------------------------------ đọc tin

def test_tin_rieng_doc_ra_dung_khach_va_noi_dung():
    m = _adapter().parse(_tin())
    assert m is not None
    assert (m.channel, m.account_id) == ("telegram", ACC)
    assert m.conversation_ref == "555" and m.customer_ref == "555"
    assert m.customer_name == "Lan Nguyễn"
    assert m.text == "Shop ơi còn serum không?"
    assert m.dedupe_key == "telegram:555:42"
    assert m.la_nhom is False
    assert m.received_at.year == 2026


def test_ten_khach_lui_ve_username_roi_moi_toi_ten_chung():
    a = _adapter()
    chi_username = _tin()
    chi_username["message"]["from"] = {"id": 555, "username": "lan_ng"}
    assert a.parse(chi_username).customer_name == "@lan_ng"
    khong_ten = _tin()
    khong_ten["message"]["from"] = {"id": 555}
    assert a.parse(khong_ten).customer_name == "Khách Telegram"


def test_anh_lay_ban_lon_nhat_va_chu_thich_thanh_noi_dung():
    u = _tin(None, caption="da em bị thế này", photo=[
        {"file_id": "nho", "width": 90, "height": 90, "file_size": 1000},
        {"file_id": "lon", "width": 1280, "height": 960, "file_size": 90000},
    ])
    m = _adapter().parse(u)
    assert m.text == "da em bị thế này"
    assert m.attachments == [{"loai": "image", "provider_media_id": "lon",
                              "mime_type": "image/jpeg", "size": 90000}]


def test_tin_chi_co_anh_khong_bien_mat():
    """Đúng lỗi đầu tiên trong bảng "hỏng im lặng": tin chỉ có ảnh bị bỏ."""
    m = _adapter().parse(_tin(None, photo=[{"file_id": "a", "width": 10, "height": 10}]))
    assert m is not None and m.text == "" and len(m.attachments) == 1


def test_tep_va_ghi_am_giu_ten_va_kieu():
    m = _adapter().parse(_tin(None, document={
        "file_id": "d1", "file_name": "don-hang.pdf", "mime_type": "application/pdf",
        "file_size": 2048}))
    assert m.attachments == [{"loai": "file", "provider_media_id": "d1",
                              "mime_type": "application/pdf", "size": 2048,
                              "ten": "don-hang.pdf"}]
    m = _adapter().parse(_tin(None, voice={"file_id": "v1", "mime_type": "audio/ogg"}))
    assert m.attachments[0]["loai"] == "audio"


def test_loai_tin_chua_doc_duoc_van_hien_cho_nguoi_truc():
    """Vị trí, danh bạ, bình chọn… không được rơi mất mà không ai biết."""
    m = _adapter().parse(_tin(None, location={"latitude": 10.77, "longitude": 106.69}))
    assert m is not None and "vị trí" in m.text and "10.77" in m.text
    m = _adapter().parse(_tin(None, poll={"question": "?"}))
    assert m is not None and "chưa đọc được" in m.text


def test_tin_he_thong_cua_nhom_khong_phai_tin_khach():
    for khoa in ("new_chat_members", "left_chat_member", "pinned_message", "new_chat_title"):
        assert _adapter().parse(_tin(None, **{khoa: [{"id": 1}]})) is None, khoa


def test_khong_doc_tin_cua_bot_va_cap_nhat_khong_phai_tin_moi():
    a = _adapter()
    cua_bot = _tin()
    cua_bot["message"]["from"]["is_bot"] = True
    assert a.parse(cua_bot) is None
    assert a.parse({"update_id": 1, "edited_message": _tin()["message"]}) is None
    assert a.parse({"update_id": 1}) is None
    kenh = _tin()
    kenh["message"]["chat"] = {"id": -100, "type": "channel", "title": "Kênh"}
    assert a.parse(kenh) is None


def test_tin_nhom_mang_danh_tinh_cua_nhom_khong_phai_nguoi_go():
    """Lấy người gõ làm khách là đọc hồ sơ riêng của một người vào cả nhóm."""
    u = _tin()
    u["message"]["chat"] = {"id": -4001, "type": "supergroup", "title": "Hội da dầu"}
    m = _adapter().parse(u)
    assert m.la_nhom is True
    assert la_ref_nhom(m.customer_ref) and m.customer_ref.endswith("-4001")
    assert m.conversation_ref == "-4001"
    assert m.customer_name == "Hội da dầu"
    assert (m.sender_ref, m.sender_name) == ("555", "Lan Nguyễn")


# ------------------------------------------------------------------ gửi tin

def test_gui_chu_goi_dung_duong_va_tra_ma_tin():
    da_goi = []

    def handler(req: httpx.Request) -> httpx.Response:
        da_goi.append((req.url.path, json.loads(req.content)))
        return _ok({"message_id": 77})

    d = asyncio.run(_adapter(handler).send_text("555", "Dạ còn ạ"))
    assert d.ok and d.provider_message_id == "77"
    assert da_goi == [(f"/bot{TOKEN}/sendMessage", {"chat_id": "555", "text": "Dạ còn ạ"})]


def test_tin_dai_hon_gioi_han_duoc_cat_thanh_nhieu_tin_khong_mat_chu():
    da_gui = []

    def handler(req: httpx.Request) -> httpx.Response:
        da_gui.append(json.loads(req.content)["text"])
        return _ok({"message_id": len(da_gui)})

    dai = "\n".join(f"Dòng số {i} " + "x" * 80 for i in range(120))
    d = asyncio.run(_adapter(handler).send_text("555", dai))
    assert d.ok and len(da_gui) > 1
    assert all(len(p) <= 4096 for p in da_gui)
    assert "\n".join(da_gui) == dai


def test_khach_chan_bot_thi_noi_ro_ly_do_khong_noi_ma_ky_thuat():
    def handler(req):
        return httpx.Response(403, json={"ok": False, "error_code": 403,
                                         "description": "Forbidden: bot was blocked by the user"})

    d = asyncio.run(_adapter(handler).send_text("555", "x"))
    assert not d.ok and "chặn bot" in d.detail


def test_ly_do_loi_khong_bao_gio_chua_token():
    def handler(req):
        return httpx.Response(400, json={"ok": False, "error_code": 400,
                                         "description": f"Bad Request: sai url /bot{TOKEN}/x"})

    d = asyncio.run(_adapter(handler).send_text("555", "x"))
    assert not d.ok and TOKEN not in d.detail

    def no(req):
        raise httpx.ConnectError(f"không tới được https://api.telegram.org/bot{TOKEN}/sendMessage")

    d = asyncio.run(_adapter(no).send_text("555", "x"))
    assert not d.ok and TOKEN not in d.detail


def test_gui_anh_dung_sendPhoto_gui_tep_dung_sendDocument(tmp_path):
    duong = []

    def handler(req):
        duong.append(req.url.path.rsplit("/", 1)[-1])
        assert b'name="chat_id"' in req.content
        return _ok({"message_id": 5})

    anh = tmp_path / "a.png"
    anh.write_bytes(b"\x89PNG\r\n\x1a\n")
    pdf = tmp_path / "b.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    a = _adapter(handler)
    assert asyncio.run(a.send_file("555", str(anh), "ảnh")).ok
    assert asyncio.run(a.send_file("555", str(pdf))).ok
    assert duong == ["sendPhoto", "sendDocument"]
    assert not asyncio.run(a.send_file("555", str(tmp_path / "khong-co.png"))).ok


# ------------------------------------------------------------ tải tệp khách

def test_link_tai_tep_hoi_getFile_va_khong_kem_header_bi_mat():
    def handler(req):
        assert req.url.path == f"/bot{TOKEN}/getFile"
        return _ok({"file_id": "lon", "file_path": "photos/file_1.jpg"})

    nguon = asyncio.run(_adapter(handler).nguon_tai_media({"provider_media_id": "lon"}))
    assert nguon == (f"https://api.telegram.org/file/bot{TOKEN}/photos/file_1.jpg", {})


def test_tep_qua_lon_telegram_khong_cho_tai_thi_tra_none():
    def handler(req):
        return httpx.Response(400, json={"ok": False, "error_code": 400,
                                         "description": "Bad Request: file is too big"})

    assert asyncio.run(_adapter(handler).nguon_tai_media({"provider_media_id": "to"})) is None
    assert asyncio.run(_adapter(handler).nguon_tai_media({})) is None


# ------------------------------------------------------------------ xác minh

def test_xac_minh_tra_dinh_danh_bot():
    def handler(req):
        assert req.url.path.endswith("/getMe")
        return _ok({"id": 123456789, "is_bot": True, "first_name": "Blanica",
                    "username": "blanica_bot"})

    c = asyncio.run(_adapter(handler).verify_connection())
    assert c.ok and c.code == "telegram.ready"
    assert c.external_account_id == "123456789"
    assert c.detail["username"] == "blanica_bot"


def test_token_sai_la_can_xac_thuc_lai_khong_phai_mang_hong():
    def handler(req):
        return httpx.Response(401, json={"ok": False, "error_code": 401,
                                         "description": "Unauthorized"})

    c = asyncio.run(_adapter(handler).verify_connection())
    assert not c.ok and c.code == "provider.unauthorized"


def test_token_khong_dung_hinh_dang_thi_khong_goi_ra_ngoai():
    """Dán nhầm thứ khác vào ô token: nói ngay, đừng gửi nó cho Telegram."""
    def handler(req):
        raise AssertionError("không được gọi Telegram với token sai hình dạng")

    c = asyncio.run(_adapter(handler, token="khong-phai-token").verify_connection())
    assert not c.ok and c.code == "telegram.token_sai_dang"
    d = asyncio.run(_adapter(handler, token="").send_text("555", "x"))
    assert not d.ok


def test_mang_hong_khi_xac_minh_la_khong_toi_duoc():
    def handler(req):
        raise httpx.ConnectTimeout("hết giờ")

    c = asyncio.run(_adapter(handler).verify_connection())
    assert not c.ok and c.code == "provider.unreachable"
    assert TOKEN not in json.dumps(c.detail, ensure_ascii=False)


# ------------------------------------------------------------------ kéo tin

def test_keo_tin_gui_offset_va_chi_xin_tin_moi():
    than = {}

    def handler(req):
        than.update(json.loads(req.content))
        return _ok([_tin()])

    cap_nhat = asyncio.run(_adapter(handler).lay_cap_nhat(9001, cho_giay=25))
    assert [u["update_id"] for u in cap_nhat] == [9001]
    assert than == {"offset": 9001, "timeout": 25, "allowed_updates": ["message"]}


def test_keo_tin_loi_thi_nem_kem_ma_de_vong_nhan_phan_biet():
    def handler(req):
        return httpx.Response(409, json={
            "ok": False, "error_code": 409,
            "description": "Conflict: can't use getUpdates method while webhook is active"})

    with pytest.raises(LoiTelegram) as e:
        asyncio.run(_adapter(handler).lay_cap_nhat(None))
    assert e.value.ma == 409 and e.value.webhook_dang_bat
    assert TOKEN not in str(e.value)


def test_dang_go_khong_bao_gio_nem():
    def handler(req):
        raise httpx.ConnectError("mạng")

    asyncio.run(_adapter(handler).bao_dang_go("555", True))


# ------------------------------------------------------------------ từ lượt soát mã 24.12.2026

def test_cat_tin_khong_sinh_phan_rong():
    """Phần rỗng bị Telegram từ chối (400), và outbox sẽ gửi lại CẢ tin."""
    from agent.channels.telegram import cat_tin

    assert cat_tin("x" * 4096 + "\n") == ["x" * 4096]
    assert all(p.strip() for p in cat_tin("a\n" + "\n" * 5000 + "b"))


def test_gui_lai_tin_dai_khong_lap_phan_da_toi_tay_khach():
    """Phần 2 hỏng thì outbox thử lại cả tin; khách không được nhận phần 1 lần nữa."""
    da_gui: list[str] = []
    hong = {"con": 1}

    def handler(req: httpx.Request) -> httpx.Response:
        text = json.loads(req.content)["text"]
        if text.startswith("PHAN2") and hong["con"]:
            hong["con"] -= 1
            return httpx.Response(500, json={"ok": False, "error_code": 500,
                                             "description": "Internal Server Error"})
        da_gui.append(text[:5])
        return _ok({"message_id": len(da_gui)})

    dai = "PHAN1" + "a" * 4000 + "\n" + "PHAN2" + "b" * 4000
    a = _adapter(handler)

    async def chay():
        lan1 = await a.send_text("555", dai)
        lan2 = await a.send_text("555", dai)
        return lan1, lan2

    lan1, lan2 = asyncio.run(chay())
    assert not lan1.ok and lan2.ok
    assert da_gui == ["PHAN1", "PHAN2"]


def test_anh_telegram_khong_nhan_lam_anh_thi_gui_nhu_tep(tmp_path):
    """Ảnh quá dài/quá rộng: sendPhoto từ chối dù dưới 10 MB. Khách vẫn phải nhận được."""
    duong: list[str] = []

    def handler(req):
        ten = req.url.path.rsplit("/", 1)[-1]
        duong.append(ten)
        if ten == "sendPhoto":
            return httpx.Response(400, json={"ok": False, "error_code": 400,
                                             "description": "Bad Request: PHOTO_INVALID_DIMENSIONS"})
        return _ok({"message_id": 8})

    anh = tmp_path / "dai.png"
    anh.write_bytes(b"\x89PNG\r\n\x1a\n")
    d = asyncio.run(_adapter(handler).send_file("555", str(anh)))
    assert d.ok and duong == ["sendPhoto", "sendDocument"]


def test_tra_loi_khong_phai_cua_telegram_khong_bi_coi_la_token_hong():
    """
    Trang 401/404 bằng HTML của một proxy đứng giữa không phải lời Telegram.
    Coi nó là "token hỏng" là tự ngắt kênh và bắt người dùng đi đổi một token
    vẫn đang tốt.
    """
    def handler(req):
        return httpx.Response(404, text="<html>proxy: not found</html>")

    with pytest.raises(LoiTelegram) as e:
        asyncio.run(_adapter(handler).lay_cap_nhat(None))
    assert not e.value.token_hong
    c = asyncio.run(_adapter(handler).verify_connection())
    assert c.code != "provider.unauthorized"


def test_nhom_khong_co_tieu_de_dung_ten_giu_cho_nhan_ra_duoc():
    """Tên giữ chỗ phải được `la_ten_mac_dinh` nhận ra, không thì nó đè tên thật đã biết."""
    from agent.channels.ten_khach import la_ten_mac_dinh

    tin = _adapter(lambda r: _ok(True)).parse({"update_id": 1, "message": {
        "message_id": 3, "date": 1787760000, "text": "chào",
        "from": {"id": 7, "first_name": "An"},
        "chat": {"id": -1001234567890, "type": "supergroup"}}})
    assert tin is not None and tin.customer_name == "Nhóm Telegram …567890"
    assert la_ten_mac_dinh(tin.customer_name) and la_ten_mac_dinh("Khách Telegram")

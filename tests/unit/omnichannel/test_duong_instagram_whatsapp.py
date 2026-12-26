"""
Đường Instagram và WhatsApp: đọc được tin, và KHÔNG đọc nhầm tin người khác.

VÌ SAO PHẢI CANH RIÊNG HAI KÊNH NÀY
------------------------------------
Meta gửi webhook của NHIỀU tài khoản vào CÙNG một địa chỉ, và bộ điều phối
đưa nguyên payload cho từng adapter tự lọc. Nghĩa là phép lọc trong adapter
là thứ DUY NHẤT ngăn tài khoản A đọc tin của tài khoản B.

Lọc sai kiểu "fail open" — thiếu định danh thì đọc tất — nghĩa là agent trả
lời khách của shop khác, từ tài khoản khác, và không có gì lệch để ai nhận
ra. Đó là rò rỉ dữ liệu, không phải lỗi hiển thị.

Ba đường phòng thủ dưới đây đều đã có trong mã. File này giữ chúng ở đó.
"""
from __future__ import annotations

import uuid

import pytest

IG_ID = "17841400000000000"
WA_PHONE_ID = "1088888888"


def _ig(text: str = "Serum nay con hang khong a?", **doi) -> dict:
    tin = {"mid": "mid-1", "text": text}
    tin.update(doi.pop("message", {}))
    return {
        "object": doi.pop("object", "instagram"),
        "entry": [{
            "id": doi.pop("entry_id", IG_ID),
            "messaging": [{
                "sender": {"id": "ig-user-1"},
                "recipient": {"id": IG_ID},
                "timestamp": 1787760000,
                "message": tin,
            }],
        }],
    }


def _wa(text: str = "Cho minh hoi gia", phone_id: str = WA_PHONE_ID,
        **doi) -> dict:
    return {
        "object": doi.pop("object", "whatsapp_business_account"),
        "entry": [{
            "id": "waba-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "metadata": {"phone_number_id": phone_id},
                    "contacts": [{"wa_id": "84900000001",
                                  "profile": {"name": "Chị Lan"}}],
                    "messages": [{
                        "from": "84900000001", "id": "wamid-1",
                        "type": "text", "text": {"body": text},
                    }],
                },
            }],
        }],
    }


def _ig_adapter(dinh_danh: str | None = IG_ID):
    from agent.channels.meta_channels import InstagramAdapter

    creds = {"access_token": "T", "app_secret": "S"}
    if dinh_danh:
        creds["external_account_id"] = dinh_danh
    return InstagramAdapter(account_id=uuid.uuid4(), credentials=creds)


def _wa_adapter(dinh_danh: str | None = WA_PHONE_ID):
    from agent.channels.meta_channels import WhatsAppAdapter

    creds = {"access_token": "T", "app_secret": "S"}
    if dinh_danh:
        creds["phone_number_id"] = dinh_danh
    return WhatsAppAdapter(account_id=uuid.uuid4(), credentials=creds)


# --- Cả hai kênh phải nằm trong bộ dựng adapter ---

@pytest.mark.parametrize("kenh,lop", [
    ("INSTAGRAM", "InstagramAdapter"),
    ("WHATSAPP", "WhatsAppAdapter"),
    ("FACEBOOK", "FacebookAdapter"),
])
def test_kenh_duoc_dang_ky_trong_factory(kenh, lop):
    """
    Tạo được tài khoản mà factory không biết dựng adapter thì tin về tới nơi
    rồi rơi vào hư không — đúng kiểu "có khả năng nhưng không nối vào đường
    chạy" đã gặp nhiều lần trong dự án này.
    """
    from agent.channels.factory import _NATIVE_ADAPTERS
    from agent.omnichannel.accounts.accounts import Channel

    assert _NATIVE_ADAPTERS[getattr(Channel, kenh)].__name__ == lop


# --- Đọc được tin thật ---

def test_instagram_doc_duoc_tin():
    tin = _ig_adapter().parse_nhieu(_ig())
    assert len(tin) == 1
    assert tin[0].channel == "instagram"
    assert "Serum" in tin[0].text


def test_whatsapp_doc_duoc_tin_va_ten_khach():
    tin = _wa_adapter().parse_nhieu(_wa())
    assert len(tin) == 1
    assert tin[0].channel == "whatsapp"
    assert tin[0].customer_name == "Chị Lan", "WhatsApp CÓ tên khách sẵn trong webhook"


# --- Ba đường phòng thủ ---

def test_instagram_bo_qua_entry_cua_tai_khoan_khac():
    tin = _ig_adapter().parse_nhieu(_ig(entry_id="17841499999999999"))
    assert tin == [], "adapter đang nuốt tin của tài khoản Instagram khác"


def test_whatsapp_bo_qua_so_dien_thoai_khac():
    tin = _wa_adapter().parse_nhieu(_wa(phone_id="1099999999"))
    assert tin == [], "adapter đang nuốt tin của số WhatsApp khác"


@pytest.mark.parametrize("tao,goi", [
    (_ig_adapter, _ig),
    (_wa_adapter, _wa),
])
def test_thieu_dinh_danh_thi_KHONG_doc_gi(tao, goi):
    """
    FAIL CLOSED, không fail open.

    Thiếu định danh mà vẫn đọc nghĩa là đọc tin của MỌI tài khoản trong cùng
    webhook — rồi trả lời khách từ đúng tài khoản sai.
    """
    assert tao(None).parse_nhieu(goi()) == []


def test_instagram_bo_qua_tin_vong():
    """
    Meta đẩy lại chính tin tài khoản vừa gửi, kèm cờ `is_echo`.

    Không lọc thì agent đọc câu trả lời của mình rồi trả lời tiếp. Vòng lặp
    vọng này đã xảy ra thật ở kênh Zalo trong dự án này.
    """
    tin = _ig_adapter().parse_nhieu(_ig(message={"is_echo": True}))
    assert tin == []


@pytest.mark.parametrize("tao,goi,object_sai", [
    (_ig_adapter, _ig, "page"),
    (_wa_adapter, _wa, "instagram"),
])
def test_khong_doc_payload_cua_kenh_khac(tao, goi, object_sai):
    """Một địa chỉ webhook nhận cả ba kênh — đọc nhầm loại là đọc nhầm tin."""
    assert tao().parse_nhieu(goi(object=object_sai)) == []


# --- Bộ đọc webhook phải biết cả ba loại ---

@pytest.mark.parametrize("loai", [
    "page", "instagram", "whatsapp_business_account",
])
def test_webhook_nhan_du_ba_loai_object(loai):
    from pathlib import Path

    nguon = (Path(__file__).resolve().parents[3] / 'agent/channels/webhook_meta.py').read_text(encoding="utf-8")
    assert f'"{loai}"' in nguon, f"bộ đọc webhook chưa biết object {loai}"


# --- WhatsApp: tin của khách không đọc được nội dung vẫn phải vào hộp thư ---
#
# Bộ đọc cũ chỉ nhận text/image/video/audio/document/sticker; mọi loại khác
# rơi vào `else: continue` không một dòng nhật ký. Khách bấm nút "Đặt hàng"
# trên tin mẫu, gửi vị trí giao hàng, chọn một mục trong danh sách — shop
# không thấy gì, khách tưởng shop đã nhận.

def _wa_loai(tin: dict) -> dict:
    """Payload WhatsApp mang đúng MỘT tin thuộc loại bất kỳ."""
    p = _wa()
    goc = {"from": "84900000001", "id": "wamid-la", "timestamp": "1787600000"}
    p["entry"][0]["changes"][0]["value"]["messages"] = [{**goc, **tin}]
    return p


@pytest.mark.parametrize("tin,mong_doi", [
    ({"type": "location",
      "location": {"latitude": 10.7769, "longitude": 106.7009}},
     "[Khách gửi vị trí: 10.7769, 106.7009]"),
    ({"type": "location",
      "location": {"latitude": 10.7769, "longitude": 106.7009,
                   "name": "Chung cư A", "address": "12 Lê Lợi, Q1"}},
     "[Khách gửi vị trí: 10.7769, 106.7009 — Chung cư A, 12 Lê Lợi, Q1]"),
    ({"type": "interactive",
      "interactive": {"type": "button_reply",
                      "button_reply": {"id": "b1", "title": "Đặt hàng"}}},
     "[Khách bấm nút: Đặt hàng]"),
    ({"type": "interactive",
      "interactive": {"type": "list_reply",
                      "list_reply": {"id": "r1", "title": "Serum B5",
                                     "description": "30ml"}}},
     "[Khách chọn mục: Serum B5]"),
    ({"type": "button", "button": {"text": "Xác nhận", "payload": "ok"}},
     "[Khách bấm nút: Xác nhận]"),
    ({"type": "contacts",
      "contacts": [{"name": {"formatted_name": "Anh Tú"},
                    "phones": [{"phone": "+84 901 234 567"}]}]},
     "[Khách gửi danh bạ: Anh Tú +84 901 234 567]"),
    ({"type": "order",
      "order": {"catalog_id": "c1", "text": "giao giờ hành chính",
                "product_items": [{"product_retailer_id": "sp1", "quantity": 2},
                                  {"product_retailer_id": "sp2", "quantity": 1}]}},
     "[Khách gửi đơn đặt hàng từ danh mục WhatsApp: 2 mặt hàng — giao giờ hành chính]"),
    ({"type": "unsupported",
      "errors": [{"code": 131051, "title": "Message type unknown"}]},
     "[Khách gửi một loại tin chưa đọc được]"),
    ({"type": "loai_meta_them_sau_nay"},
     "[Khách gửi một loại tin chưa đọc được]"),
])
def test_whatsapp_tin_khong_phai_chu_hay_tep_van_vao_hop_thu(tin, mong_doi):
    ra = _wa_adapter().parse_nhieu(_wa_loai(tin))
    assert len(ra) == 1, f"tin loại {tin['type']} bị đánh rơi trong im lặng"
    assert ra[0].text == mong_doi
    assert ra[0].attachments == []
    assert ra[0].dedupe_key == "whatsapp:wamid-la"
    assert ra[0].customer_name == "Chị Lan"


@pytest.mark.parametrize("tin", [
    {"type": "location"},
    {"type": "location", "location": None},
    {"type": "location", "location": "10,106"},
    {"type": "location", "location": {"latitude": 10.7}},
    {"type": "location", "location": {"latitude": {"x": 1}, "longitude": [106.7]}},
    {"type": "interactive"},
    {"type": "interactive", "interactive": {"type": "button_reply"}},
    {"type": "interactive", "interactive": {"type": "nfm_reply",
                                            "nfm_reply": {"response_json": "{}"}}},
    {"type": "interactive", "interactive": "x"},
    {"type": "button", "button": None},
    {"type": "button", "button": {"text": "   "}},
    {"type": "contacts", "contacts": None},
    {"type": "contacts", "contacts": ["x", {"name": None, "phones": "y"}]},
    {"type": "order", "order": {"product_items": "x"}},
    {"type": "text", "text": {"body": ""}},
    {"type": "text"},
])
def test_whatsapp_thieu_truong_van_ra_tin_chu_khong_nem(tin):
    """
    Thiếu trường thì mất CHI TIẾT, không mất TIN — và không ném: ném ở đây
    là hỏng luôn cả những tin lành khác nằm chung một webhook.
    """
    ra = _wa_adapter().parse_nhieu(_wa_loai(tin))
    assert len(ra) == 1, f"{tin} bị đánh rơi"
    assert ra[0].text.startswith("[Khách ") and ra[0].text.endswith("]")
    assert "None" not in ra[0].text, "in chữ None ra cho người trực đọc"
    assert "{" not in ra[0].text, "in cả cấu trúc lạ ra thành nội dung tin"


@pytest.mark.parametrize("tin", [
    {"type": "reaction", "reaction": {"message_id": "wamid-cu", "emoji": "👍"}},
    {"type": "system", "system": {"type": "user_changed_number",
                                  "body": "Khách đổi số"}},
])
def test_whatsapp_su_kien_khong_phai_tin_khach_van_bo_qua(tin):
    """
    Thả cảm xúc và thông báo hệ thống đi chung mảng `messages[]` nhưng không
    phải lời khách nói: đưa vào hộp thư là mở lại hội thoại đã giải quyết và
    gọi agent trả lời một cái 👍.
    """
    assert _wa_adapter().parse_nhieu(_wa_loai(tin)) == []


def test_whatsapp_tin_la_khong_keo_roi_tin_lanh_cung_webhook():
    p = _wa_loai({"type": "location",
                  "location": {"latitude": 1, "longitude": 2}})
    p["entry"][0]["changes"][0]["value"]["messages"].append(
        {"from": "84900000001", "id": "wamid-2", "type": "text",
         "text": {"body": "giao tới đây nha shop"}})
    ra = _wa_adapter().parse_nhieu(p)
    assert [m.text for m in ra] == ["[Khách gửi vị trí: 1, 2]",
                                    "giao tới đây nha shop"]


# ------------------------------------------- Instagram: tin không đọc được

@pytest.mark.parametrize("tin", [
    {"mid": "m-1", "attachments": [{"type": "story_mention", "payload": {}}]},
    {"mid": "m-2", "attachments": [{"type": "share"}]},
    {"mid": "m-3", "is_unsupported": True},
    {"mid": "m-4", "text": "   "},
])
def test_instagram_tin_khach_khong_doc_duoc_van_vao_hop_thu(tin):
    """
    Khách nhắc shop trong story, chia sẻ bài, hay gửi loại tin Meta chưa mở
    cho API: có người gửi, có mã tin, nhưng không chữ và không URL. Bỏ là
    khách chờ câu trả lời cho thứ không ai trong shop nhìn thấy.
    """
    payload = _ig()
    payload["entry"][0]["messaging"][0]["message"] = tin
    ds = _ig_adapter().parse_nhieu(payload)
    assert len(ds) == 1
    assert ds[0].text.startswith("[Khách gửi") and ds[0].customer_ref == "ig-user-1"


@pytest.mark.parametrize("su_kien", [
    {"read": {"mid": "m-9"}},                                    # khách đã xem
    {"reaction": {"mid": "m-9", "action": "react", "emoji": "❤"}},
    {"message": {"mid": "m-9", "is_deleted": True}},             # khách thu hồi tin
    {"message": {}},
])
def test_instagram_su_kien_khong_phai_loi_khach_van_bo_qua(su_kien):
    """Chiều ngược lại: đã xem, thả tim, thu hồi tin không được thành tin mới."""
    payload = _ig()
    goc = payload["entry"][0]["messaging"][0]
    goc.pop("message")
    goc.update(su_kien)
    assert _ig_adapter().parse_nhieu(payload) == []

"""
Kiểm thử adapter Zalo OA. Không gọi API, không cần CSDL.

Kênh này CHƯA chạy với API thật — chưa có Official Account. Nên bộ test ở
đây canh đúng những thứ canh được mà không cần khoá:

  * hợp đồng `ChannelAdapter` được tuân thủ đủ
  * kênh TẮT khi thiếu khoá, và tắt một cách im lặng có chủ ý
  * bộ đọc webhook không đánh rơi tin chỉ có ảnh
  * lỗi nghiệp vụ của Zalo (HTTP 200 kèm `error != 0`) không bị đọc thành
    thành công
  * cửa sổ gửi đo từ tin của KHÁCH

Cái nó KHÔNG canh được, và phải kiểm tay khi có tài khoản thật: tên trường
trong payload thật, đường dẫn API, độ dài cửa sổ. Test xanh ở đây KHÔNG có
nghĩa là kênh chạy được — nó chỉ có nghĩa là phần logic của ta không sai.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pytest  # noqa: E402

from agent.channels import registry  # noqa: E402
from agent.channels.base import ChannelAdapter  # noqa: E402
from agent.channels.zalo_oa import ZaloOAAdapter, _doc_ket_qua, _thoi_diem  # noqa: E402


def _ad() -> ZaloOAAdapter:
    return ZaloOAAdapter()


def _tin(su_kien="user_send_text", text="cho em hỏi giá", dinh_kem=None):
    tin = {"msg_id": "m1"}
    if text:
        tin["text"] = text
    if dinh_kem:
        tin["attachments"] = dinh_kem
    return {
        "event_name": su_kien,
        "sender": {"id": "u123"},
        "recipient": {"id": "oa1"},
        "message": tin,
        "timestamp": "1735689600000",
    }


# =====================================================================
#  Hợp đồng kênh
# =====================================================================

def test_tuan_thu_du_hop_dong_channeladapter():
    assert issubclass(ZaloOAAdapter, ChannelAdapter)
    # Khởi tạo được nghĩa là không còn @abstractmethod nào chưa hiện thực.
    assert _ad().name == "zalo_oa"


def test_da_dang_ky_de_webhook_ton_tai_san():
    """
    `/webhook/{kenh}` tra adapter qua registry. Không đăng ký thì đường
    `/webhook/zalo_oa` rơi về ZaloCRM và tin OA bị hiểu sai hoàn toàn.
    """
    assert "zalo_oa" in registry.tat_ca()
    assert registry.get("zalo_oa").name == "zalo_oa"


def test_thieu_khoa_thi_KHONG_bat():
    """Dựng sẵn mà tự bật là kênh chết chạy trong bóng tối."""
    assert _ad().cau_hinh_du() is False
    assert "zalo_oa" not in registry.dang_bat()


def test_thieu_khoa_thi_gui_tra_ve_ly_do_chu_khong_no():
    kq = asyncio.run(_ad().send_text("u123", "xin chào"))
    assert kq.ok is False
    assert "chưa cấu hình" in kq.detail


# =====================================================================
#  Bộ đọc webhook — chỗ đã từng đánh rơi tin trong im lặng
# =====================================================================

def test_doc_duoc_tin_van_ban():
    m = _ad().parse(_tin())
    assert m is not None
    assert m.channel == "zalo_oa"
    assert m.text == "cho em hỏi giá"
    assert m.customer_ref == "u123"
    assert m.dedupe_key == "zalo_oa:m1"


def test_TIN_CHI_CO_ANH_KHONG_BI_DANH_ROI():
    """
    Ca quan trọng nhất file này.

    Lỗi nghiêm trọng nhất từng tìm ra trong repo là bộ đọc webhook lặng lẽ
    bỏ tin chỉ có ảnh: khách gửi ảnh vùng da, tin biến mất hoàn toàn, không
    ai trả lời và không có gì báo. Adapter mới không được lặp lại.
    """
    p = _tin(su_kien="user_send_image", text="",
             dinh_kem=[{"type": "image",
                        "payload": {"url": "https://cdn.zalo/anh.jpg"}}])
    m = _ad().parse(p)
    assert m is not None, "tin chỉ có ảnh bị đánh rơi"
    assert m.text == ""
    assert len(m.attachments) == 1
    assert m.attachments[0]["url"] == "https://cdn.zalo/anh.jpg"


def test_dinh_kem_dung_hinh_dang_dashboard_dang_ve():
    """`dashboard/app.js` đọc `loai` và `url`. Kênh trả khác là ảnh vỡ."""
    p = _tin(su_kien="user_send_image", text="",
             dinh_kem=[{"type": "image", "payload": {"url": "https://x/a.jpg"}}])
    a = _ad().parse(p).attachments[0]
    assert set(a) >= {"loai", "url"}
    assert a["loai"] == "image"


def test_su_kien_khong_phai_tin_thi_bo_qua():
    """OA đẩy cả sự kiện theo dõi, bỏ theo dõi, đã xem — không phải tin."""
    for su_kien in ("follow", "unfollow", "user_seen_message", ""):
        assert _ad().parse(_tin(su_kien=su_kien)) is None


def test_thieu_id_nguoi_gui_thi_bo_qua():
    p = _tin()
    p["sender"] = {}
    assert _ad().parse(p) is None


def test_su_kien_rong_that_thi_bo_qua():
    """
    "Rỗng thật" là payload không nói nó là sự kiện gì và của ai — không có
    hội thoại nào để đặt nó vào.

    PHẠM VI CA NÀY ĐÃ THU HẸP CÓ CHỦ Ý. Trước đây nó ghim `parse()` trả None
    cho `user_send_text` có người gửi mà không chữ, không đính kèm — và chính
    nhánh ấy nuốt tin "Gửi vị trí" và nhãn dán chỉ có `id`. Phần đó nay do
    `test_tin_khach_khong_doc_duoc_noi_dung_van_ra_mot_dong_chu` ngay dưới
    canh, theo chiều NGƯỢC LẠI.
    """
    assert _ad().parse({}) is None
    assert _ad().parse({"timestamp": "1735689600000", "message": {}}) is None


def test_tin_khach_khong_doc_duoc_noi_dung_van_ra_mot_dong_chu():
    """
    Sự kiện đã thuộc nhóm tin của khách và có người gửi thì không có "rỗng
    thật": hoặc khách gửi thứ ta chưa đọc được, hoặc tên trường trong payload
    thật khác tên ta đoán (kênh này chưa đối chiếu với webhook thật). Cả hai
    đều là tin CÓ khách đang chờ — bỏ là mất tin trong im lặng.
    """
    m = _ad().parse(_tin(text=""))
    assert m is not None, "tin khách không đọc được nội dung bị đánh rơi"
    assert m.text == "[Khách gửi một loại tin chưa đọc được]"
    assert m.attachments == []


def test_GUI_VI_TRI_khong_bi_danh_roi():
    """
    Khách bấm "Gửi vị trí": đính kèm chỉ có toạ độ, không có `url`. Bộ đọc
    cũ chỉ giữ đính kèm có `url` nên tin này rơi — khách tưởng shop đã biết
    địa chỉ giao hàng, shop không thấy gì.
    """
    p = _tin(su_kien="user_send_location", text="",
             dinh_kem=[{"type": "location",
                        "payload": {"coordinates": {"latitude": "10.7769",
                                                    "longitude": "106.7009"}}}])
    m = _ad().parse(p)
    assert m is not None, "tin gửi vị trí bị đánh rơi"
    assert m.text == "[Khách gửi vị trí: 10.7769, 106.7009]"
    assert m.customer_ref == "u123"
    assert m.meta["su_kien"] == "user_send_location"


@pytest.mark.parametrize("tin_la", [
    {},                                                    # không có gì
    {"attachments": []},
    {"attachments": [{"type": "location"}]},               # thiếu payload
    {"attachments": [{"type": "location", "payload": None}]},
    {"attachments": [{"type": "location", "payload": {"coordinates": None}}]},
    {"attachments": [{"type": "location", "payload": {"coordinates": "10,106"}}]},
    {"attachments": [{"type": "location",
                      "payload": {"coordinates": {"latitude": "10.7"}}}]},
    {"attachments": [{"type": "location",
                      "payload": {"coordinates": {"latitude": {"x": 1},
                                                  "longitude": [106.7]}}}]},
    {"attachments": "khong-phai-danh-sach"},
    {"attachments": ["khong-phai-dict", 7, None]},
    {"attachments": {"type": "location"}},
    "khong-phai-dict",
    None,
])
def test_vi_tri_thieu_truong_van_ra_tin_chu_khong_nem(tin_la):
    """
    Hình dạng payload vị trí CHƯA đối chiếu với webhook thật của Zalo. Đoán
    sai thì phải mất TOẠ ĐỘ chứ không được mất TIN, và không được ném: ném
    ở đây là webhook trả 500, Zalo gửi lại mãi một tin không bao giờ vào.
    """
    p = _tin(su_kien="user_send_location", text="")
    p["message"] = tin_la
    m = _ad().parse(p)
    assert m is not None, "thiếu trường mà đánh rơi luôn cả tin"
    assert m.text.startswith("[Khách gửi vị trí") and m.text.endswith("]")
    assert "None" not in m.text, "in chữ None ra cho người trực đọc"
    assert "{" not in m.text and "[106" not in m.text, "in cả cấu trúc lạ ra thành toạ độ"


def test_nhan_dan_chi_co_id_khong_bi_danh_roi():
    p = _tin(su_kien="user_send_sticker", text="",
             dinh_kem=[{"type": "sticker", "payload": {"id": "stk-1"}}])
    m = _ad().parse(p)
    assert m is not None, "nhãn dán chỉ có id bị đánh rơi"
    assert m.text == "[Khách gửi nhãn dán]"
    assert m.attachments == []


def test_moi_su_kien_tin_khach_deu_ra_tin_du_khong_co_gi_doc_duoc():
    """
    Thêm một loại sự kiện vào `SU_KIEN_KHACH` mà quên chỗ đọc nội dung thì
    ít nhất nó vẫn hiện trong hộp thư, và dòng chữ nói được đó là loại gì.
    """
    from agent.channels.zalo_oa import (CHU_THAY_THE, SU_KIEN_DINH_KEM,
                                        SU_KIEN_KHACH)

    for su_kien in sorted(SU_KIEN_KHACH):
        m = _ad().parse(_tin(su_kien=su_kien, text=""))
        assert m is not None, f"{su_kien}: tin khách bị đánh rơi"
        assert m.text.startswith("[Khách gửi") and m.text.endswith("]"), su_kien
    assert set(CHU_THAY_THE) >= SU_KIEN_DINH_KEM, (
        "sự kiện đính kèm chưa có dòng chữ gọi tên loại tin: "
        f"{sorted(SU_KIEN_DINH_KEM - set(CHU_THAY_THE))}")


def test_co_chu_hay_co_dinh_kem_thi_KHONG_chen_chu_thay_the():
    """Dòng thay thế chỉ dành cho tin không đọc được gì — không đè chữ thật."""
    assert _ad().parse(_tin()).text == "cho em hỏi giá"
    p = _tin(su_kien="user_send_sticker", text="",
             dinh_kem=[{"type": "sticker",
                        "payload": {"id": "s", "url": "https://cdn.zalo/s.png"}}])
    m = _ad().parse(p)
    assert m.text == "" and len(m.attachments) == 1


def test_thoi_diem_doc_dung_mili_giay():
    t = _thoi_diem("1735689600000")
    assert t.year == 2025 and t.tzinfo is not None
    # Rác thì lùi về 'bây giờ', không nổ giữa luồng webhook.
    assert _thoi_diem("rác").tzinfo is not None
    assert _thoi_diem(None).tzinfo is not None


# =====================================================================
#  Zalo trả HTTP 200 kèm lỗi — xanh giả kinh điển của API này
# =====================================================================

def _rep(status=200, body=None):
    return httpx.Response(status, json=body if body is not None else {},
                          request=httpx.Request("POST", "https://x"))


def test_error_khac_khong_la_THAT_BAI_du_http_200():
    """
    Chỉ nhìn mã HTTP là coi mọi lỗi nghiệp vụ — hết hạn mức, ngoài cửa sổ,
    sai user_id — thành thành công. Tin không tới, dashboard vẫn xanh.
    """
    kq = _doc_ket_qua(_rep(200, {"error": -216, "message": "User is out of window"}))
    assert kq.ok is False
    assert "-216" in kq.detail
    assert "window" in kq.detail


def test_error_bang_khong_la_thanh_cong():
    delivery = _doc_ket_qua(
        _rep(200, {"error": 0, "message": "Success", "data": {"message_id": "z1"}})
    )
    assert delivery.ok is True
    assert delivery.provider_message_id == "z1"


def test_khong_co_truong_error_van_coi_la_thanh_cong():
    """Một số endpoint trả 200 rỗng. Coi đó là hỏng thì ghi nhật ký giả."""
    assert _doc_ket_qua(_rep(200, {})).ok is True


def test_verify_oa_lay_token_va_doc_oa_id():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "oa-token", "refresh_token": "new-refresh", "expires_in": 3600})
        assert request.url.path.endswith("/getoa")
        assert request.headers["access_token"] == "oa-token"
        return httpx.Response(200, json={"error": 0, "data": {"oa_id": "oa-42", "name": "OA CSKH"}})

    client = httpx.AsyncClient(
        base_url="https://openapi.example/v3/oa",
        transport=httpx.MockTransport(handler),
    )
    adapter = ZaloOAAdapter(
        account_id=__import__("uuid").uuid4(),
        credentials={"app_id": "app", "secret_key": "secret", "refresh_token": "refresh"},
        client=client,
    )

    check = asyncio.run(adapter.verify_connection())

    assert check.ok is True
    assert check.external_account_id == "oa-42"
    asyncio.run(adapter.aclose())


def test_http_loi_van_la_that_bai():
    assert _doc_ket_qua(_rep(500, {"error": 0})).ok is False


def test_than_khong_phai_json_thi_that_bai():
    r = httpx.Response(200, text="<html>gateway</html>",
                       request=httpx.Request("POST", "https://x"))
    assert _doc_ket_qua(r).ok is False


# =====================================================================
#  Cửa sổ gửi
# =====================================================================

def _gia_lap_tin_cuoi(monkeypatch, luc):
    async def fetchrow(_sql, *_a):
        return {"lan_cuoi": luc}
    from agent import db
    monkeypatch.setattr(db, "fetchrow", fetchrow)


def test_trong_cua_so_thi_gui_duoc(monkeypatch):
    _gia_lap_tin_cuoi(monkeypatch, datetime.now(timezone.utc) - timedelta(hours=2))
    assert asyncio.run(_ad().can_send_now("u123")) is True


def test_ngoai_cua_so_thi_khong_gui(monkeypatch):
    _gia_lap_tin_cuoi(monkeypatch, datetime.now(timezone.utc) - timedelta(days=30))
    assert asyncio.run(_ad().can_send_now("u123")) is False


def test_khach_chua_tung_nhan_thi_khong_gui(monkeypatch):
    """Chưa có tin nào của khách nghĩa là chưa có cửa sổ nào mở."""
    _gia_lap_tin_cuoi(monkeypatch, None)
    assert asyncio.run(_ad().can_send_now("u123")) is False


def test_csdl_hong_thi_KHONG_doan_bua_la_gui_duoc(monkeypatch):
    """
    Chặn nhầm một tin gửi được thì người trực thấy `escalate.khong_gui_duoc`
    trong nhật ký và nhắn tay. Đoán bừa True thì tin bay vào hư không và
    không ai biết — im lặng luôn là hướng sai.
    """
    async def no(*_a, **_k):
        raise RuntimeError("mất kết nối CSDL")
    from agent import db
    monkeypatch.setattr(db, "fetchrow", no)
    assert asyncio.run(_ad().can_send_now("u123")) is False


def test_dat_cua_so_bang_khong_thi_tat_phep_kiem(monkeypatch):
    from agent.config import settings
    monkeypatch.setattr(settings, "zalo_oa_cua_so_gio", 0)
    assert asyncio.run(_ad().can_send_now("u123")) is True


# =====================================================================
#  Token xoay vòng — thứ không bổ sung được về sau
# =====================================================================

def test_co_bang_luu_refresh_token_trong_schema():
    """
    Refresh token của Zalo xoay vòng mỗi lần đổi. Không có chỗ bền để ghi
    thì sau lần khởi động lại đầu tiên, adapter cầm một token đã chết và
    kênh ngừng gửi trong im lặng.
    """
    sql = (ROOT / "agent" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS zalo_oa_token" in sql
    assert "refresh_token" in sql


# Hai ca dưới đây trước kia đọc MÃ NGUỒN của `_lay_token` và tìm chuỗi
# `_luu_refresh` / `raise RuntimeError`. Ràng buộc thì đúng, cách canh thì
# giòn: tách `_lay_token` làm hai hàm là chúng đỏ, dù hành vi không đổi một
# ly. Tệ hơn, chúng vẫn xanh nếu ai đó giữ nguyên chữ mà đổi nghĩa.
#
# Nay canh bằng HÀNH VI — chặt hơn, và không cản người dọn mã.

def _khach_gia(dap_an: dict) -> httpx.AsyncClient:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=dap_an)

    return httpx.AsyncClient(base_url="https://openapi.example/v3.0/oa",
                             transport=httpx.MockTransport(handler))


def test_ghi_de_refresh_token_moi_khi_zalo_tra_ve():
    """
    Refresh token của Zalo xoay vòng: bản cũ chết ngay sau một lần dùng.
    Không ghi lại bản mới là kênh chết sau khoảng một giờ, trong im lặng.
    """
    da_ghi: list[dict] = []

    async def ghi(payload):
        da_ghi.append(dict(payload))

    adapter = ZaloOAAdapter(
        account_id=__import__("uuid").uuid4(),
        credentials={"app_id": "a", "secret_key": "s", "refresh_token": "cu"},
        client=_khach_gia({"access_token": "at", "refresh_token": "moi",
                           "expires_in": 3600}),
        on_credentials_rotated=ghi,
    )

    assert asyncio.run(adapter._lay_token()) == "at"
    assert da_ghi and da_ghi[-1]["refresh_token"] == "moi"
    asyncio.run(adapter.aclose())


def test_token_rong_thi_no_chu_khong_ghi_de():
    """
    Zalo trả HTTP 200 kèm thân lỗi. Coi 200 là thành công ở đây nghĩa là ghi
    một token rỗng đè lên token đang chạy — và không ai biết.
    """
    da_ghi: list[dict] = []

    async def ghi(payload):
        da_ghi.append(dict(payload))

    adapter = ZaloOAAdapter(
        account_id=__import__("uuid").uuid4(),
        credentials={"app_id": "a", "secret_key": "s", "refresh_token": "cu"},
        client=_khach_gia({"error": -14014,
                           "error_name": "Invalid refresh token."}),
        on_credentials_rotated=ghi,
    )

    with pytest.raises(RuntimeError):
        asyncio.run(adapter._lay_token())
    assert da_ghi == [], "đã ghi đè khoá dù Zalo không trả token"
    assert adapter._token == ""
    asyncio.run(adapter.aclose())

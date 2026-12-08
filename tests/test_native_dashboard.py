"""Dashboard chính chỉ dùng surface native của repo và không lộ branding demo."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_index_co_unified_inbox_customer360_va_multi_account_native():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert 'data-view="hoithoai"' in html
    assert 'data-view="khachhang"' in html
    # Kết nối kênh: tab "Kết nối & Tích hợp" của Cấu hình chung.
    assert '<section class="tabpanel" id="cc-ket-noi"' in html
    assert 'id="connectiongrid"' in html
    assert 'id="contactlist"' in html
    assert "<iframe" not in html.lower()
    for foreign_brand in ("ZaloCRM", "Chatwoot", "Aurora Skin"):
        assert foreign_brand not in html
    assert "Nick Zalo trả lời" not in html
    assert "Tài khoản trả lời" in html


def test_javascript_goi_api_native_thay_vi_iframe_he_thong_tham_khao():
    js = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    for endpoint in (
        "/inbox/conversations",
        "/contacts",
        "/channel-accounts",
        "/verify",
    ):
        assert endpoint in js
    # Cấm NHÚNG, không cấm nhắc tới đường dẫn.
    #
    # Bản trước cấm mọi chuỗi "/tich-hop/". Ý định thì đúng — luồng chăm
    # sóc khách hàng phải là màn native, không phải một iframe ZaloCRM —
    # nhưng cách viết bắt luôn cả màn QUẢN TRỊ danh sách ứng dụng nhúng,
    # vốn chỉ gọi `/api/tich-hop/ung-dung` và mở link ra tab mới.
    #
    # Ràng buộc thật là: không được dựng iframe trỏ vào proxy. Kiểm đúng
    # điều đó thì chốt vừa còn tác dụng vừa không chặn nhầm.
    import re

    assert not re.search(r"iframe[^\n]{0,200}/tich-hop/", js), (
        "app.js dựng iframe trỏ vào /tich-hop/ — luồng CSKH phải là màn "
        "native, không phải hệ thống tham khảo nhúng vào"
    )
    assert not re.search(r"/tich-hop/[^\n]{0,120}iframe", js), (
        "app.js dựng iframe trỏ vào /tich-hop/"
    )
    assert "knFrames" not in js
    for foreign_brand in ("ZaloCRM", "Chatwoot", "Aurora Skin"):
        assert foreign_brand not in js


def test_customer360_co_thao_tac_tag_ghi_chu_va_consent():
    js = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    # Nhãn khách: chọn từ danh mục (0056) qua `/contacts/{id}/nhan`.
    for endpoint_fragment in ("/contacts/${dich}/nhan", "/notes", "/consents/"):
        assert endpoint_fragment in js
    # WP-CM-04 Phase 3: ghi chú và consent nhập qua hộp hoiHop dùng chung thay
    # cho form nhúng; vẫn phải còn đủ ba lối thao tác trong modal hồ sơ.
    for moc in ("contact-nhan", 'data-kh-note="them"', "data-kh-consent"):
        assert moc in js


def test_inbox_dung_sse_va_van_giu_polling_fallback():
    js = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert 'new EventSource("/api/inbox/events")' in js
    assert "setInterval(refresh, 6000)" in js


def test_quet_qr_zalo_ca_nhan_hien_duoc_anh_va_hoi_lai_trang_thai():
    """
    Bấm "Quét QR" mà không có gì để quét thì nút đó vô dụng.

    Sidecar trả `qr_image` KHÔNG kèm phản hồi của `login-qr`: lúc endpoint ấy
    trả về, sự kiện QR từ Zalo còn chưa tới, nên `qr_image` vẫn null. Ảnh chỉ
    xuất hiện ở lần hỏi `/status` sau đó.

    Trước lớp này, dashboard gọi `/qr` đúng một lần rồi hiện toast "chờ
    sidecar cập nhật trạng thái" — và không bao giờ hỏi lại. Người dùng nhìn
    một dòng chữ đen rồi không biết làm gì tiếp.

    Ba thứ phải có: gọi /status, đọc qr_image, và dựng thẻ ảnh để quét.
    """
    js = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert "zalo-personal/status" in js, "phải hỏi lại trạng thái để lấy QR"
    assert "qr_image" in js, "phải đọc ảnh QR sidecar trả về"
    assert "<img" in js, "phải dựng thẻ ảnh để quét được bằng điện thoại"


def test_inbox_hien_canh_bao_sla_va_lang_nghe_sse_warning():
    js = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert "slaBadge" in js
    assert "c.sla_warning" in js
    assert "Sắp hết SLA" in js
    assert "tag--assist" in js
    assert "sla.first_response_warning" in js
    assert "sla.first_response_breached" in js

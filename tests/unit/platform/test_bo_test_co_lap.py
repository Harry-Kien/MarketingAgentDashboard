"""
Bộ test không được dùng `.env` của máy đang chạy nó.

Đo được 14.12.2026: chạy `pytest` trên máy có `.env` thật thì test gọi ra
`oauth2.googleapis.com` bằng dự án Google của cửa hàng — tốn tiền, chậm, và đỏ
bốn chỗ không liên quan tới thay đổi đang thử. CI không bao giờ thấy vì CI
không có `.env`.
"""
from agent.config import Settings, settings


def test_cau_hinh_trong_test_khong_den_tu_env_cua_may():
    sach, theo_may = Settings(_env_file=None), Settings()
    # Chỉ kết tội giá trị ĐÚNG là của `.env`: vài tệp test tự đặt biến môi
    # trường giả lúc nạp, lệch vì chuyện ấy không phải rò rỉ.
    # So tên khoá, KHÔNG in giá trị: thông báo lỗi của pytest vào thẳng log CI.
    ro_ri = [k for k in Settings.model_fields
             if getattr(settings, k) == getattr(theo_may, k) != getattr(sach, k)]
    assert ro_ri == [], "bộ test đang dùng giá trị từ .env cho các khoá này"

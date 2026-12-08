-- BA-KENH-01.3: Đồng nhất giá trị mặc định của `orders.channel` thành 'khong_ro'.
--
-- Trước đây `orders.channel` mặc định 'zalocrm', khiến mọi INSERT thiếu `channel`
-- rơi về tên adapter cũ dù không có căn cứ nguồn kênh. Đổi DEFAULT sang
-- 'khong_ro' để khớp tầng ứng dụng (`agent/core/tools.py`); giữ nguyên NOT NULL,
-- kiểu TEXT và KHÔNG sửa hay backfill dữ liệu đơn hàng lịch sử.

ALTER TABLE orders
    ALTER COLUMN channel SET DEFAULT 'khong_ro';

-- BA-CV-01: Tinh giản chức năng Công việc theo phạm vi CSKH và Đơn hàng.
--
-- Bổ sung trường phân loại nghiệp vụ tối thiểu `nhom_viec` ('cskh' | 'don_hang').
-- Giá trị NULL được GIỮ NGUYÊN cho dữ liệu lịch sử trước đợt tinh giản để
-- hệ thống nhận diện rõ dữ liệu cũ mà không chỉnh sửa hay đóng hàng loạt
-- các bản ghi lịch sử đang tồn tại.

ALTER TABLE cong_viec
    ADD COLUMN IF NOT EXISTS nhom_viec TEXT;

ALTER TABLE cong_viec DROP CONSTRAINT IF EXISTS cong_viec_nhom_viec_check;
ALTER TABLE cong_viec ADD CONSTRAINT cong_viec_nhom_viec_check
    CHECK (nhom_viec IS NULL OR nhom_viec IN ('cskh', 'don_hang'));

CREATE INDEX IF NOT EXISTS idx_cong_viec_nhom_viec
    ON cong_viec (nhom_viec, trang_thai);

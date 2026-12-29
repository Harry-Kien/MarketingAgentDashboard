-- Chế độ ADAPTER (ERP_LOAI=tep + ERP_DICH_DAY_DON=erpnext): kho của hệ thống
-- là chính, ERPNext chỉ NHẬN Sales Order của đơn đã chốt.
--
-- VÌ SAO MỘT CỘT RIÊNG, KHÔNG DÙNG `trang_thai`
-- ---------------------------------------------
-- Máy trạng thái cũ (`da_chot → cho_dong_bo → da_huy / cho_duyet`) là của chế
-- độ ERP-là-sổ-cái: ERP không nhận thì đơn không được coi là có. Ở adapter
-- thì ngược lại — đơn đã chốt ở kho của hệ thống, ERPNext ốm hay từ chối
-- KHÔNG được đổi trạng thái đơn, huỷ đơn hay trả hàng. Nên việc «đã sang
-- ERPNext chưa» phải nằm ở một cột tách khỏi vòng đời của đơn.
--
--   NULL        không thuộc hàng chờ (mọi đơn cũ, đơn ngoài chế độ adapter)
--   cho_day     đang chờ bộ đẩy nền
--   da_day      ERPNext đã nhận (`erp_ma_don` có giá trị)
--   khong_nhan  ERPNext từ chối, hoặc thử quá số lần — NGƯỜI xem và đẩy lại
--
-- CỐ Ý KHÔNG BACKFILL: bật adapter mà migration tự xếp hàng mọi đơn lịch sử
-- là tự tạo hàng loạt Sales Order bên ERPNext — việc không đảo lại được và
-- không ai yêu cầu. Chỉ đơn chốt SAU khi bật mới vào hàng chờ.

ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_trang_thai TEXT;
-- Lúc vào hàng chờ: mốc để đo «đơn chờ đẩy quá lâu». `created_at` không dùng
-- được — đơn chờ duyệt ba ngày rồi mới chốt thì vừa xếp hàng đã «quá lâu».
ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_xep_luc TIMESTAMPTZ;
-- Lịch thử lại (lùi dần). Cột riêng chứ không suy từ `updated_at`: bộ đẩy
-- không được đụng `updated_at` — đó là «phiên bản» của đơn mà bằng chứng sửa
-- đơn dựa vào, thử lại ERPNext không phải là đơn thay đổi.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_thu_lai_luc TIMESTAMPTZ;
-- Khoá thuê (lease) của bộ đẩy: nhận việc bằng FOR UPDATE SKIP LOCKED rồi
-- nhả khoá dòng NGAY, không giữ giao dịch qua lời gọi mạng. Tiến trình chết
-- giữa chừng thì khoá tự hết hạn, đơn không kẹt vĩnh viễn.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_khoa_luc TIMESTAMPTZ;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_khoa_boi TEXT;
-- Số lần NGƯỜI bấm «Đẩy lại». Nằm trong khoá chống trùng của việc «ERPNext
-- không nhận đơn»: khoá ấy là duy nhất kể cả với việc đã đóng, nên lần hỏng
-- thứ hai (sau khi người đã đẩy lại) phải ra một việc MỚI chứ không im lặng.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS erp_day_lan_tay INT NOT NULL DEFAULT 0;

-- DROP trực tiếp trên bảng đích rồi ADD lại: chạy lại được, không quét
-- pg_constraint (bài học 0069).
ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_erp_day_trang_thai_check;
ALTER TABLE orders
    ADD CONSTRAINT orders_erp_day_trang_thai_check CHECK (
        erp_day_trang_thai IS NULL
        OR erp_day_trang_thai IN ('cho_day', 'da_day', 'khong_nhan')
    );

-- Chỉ mục BỘ PHẬN: hàng chờ là vài dòng trong một bảng đơn lớn dần mãi.
CREATE INDEX IF NOT EXISTS idx_orders_erp_cho_day
    ON orders (erp_day_thu_lai_luc, created_at)
    WHERE erp_day_trang_thai = 'cho_day';

CREATE INDEX IF NOT EXISTS idx_orders_erp_khong_nhan
    ON orders (created_at)
    WHERE erp_day_trang_thai = 'khong_nhan';

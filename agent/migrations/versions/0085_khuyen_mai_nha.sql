-- KHUYẾN MÃI THEO SỐ LƯỢNG cho cửa hàng không dùng ERPNext.
--
-- `ket_thuc` bắt buộc: chương trình không hạn là chương trình bị quên, AI vẫn
-- báo giảm giá nhiều tháng sau khi shop đã thôi. Không có cột "đã hết hạn":
-- trạng thái tính từ giờ lúc đọc, nên không cần vòng nền nào chạy đúng giờ.
CREATE TABLE IF NOT EXISTS khuyen_mai_nha (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    ten         TEXT        NOT NULL CHECK (char_length(btrim(ten)) BETWEEN 1 AND 80),
    bat_dau     TIMESTAMPTZ NOT NULL,
    ket_thuc    TIMESTAMPTZ NOT NULL,
    -- [{"mua_tu": 1, "giam": 5}, {"mua_tu": 2, "giam": 10}], giảm tính theo %.
    bac         JSONB       NOT NULL,
    -- Mã sản phẩm được giảm. Rỗng = mọi sản phẩm.
    san_pham    TEXT[]      NOT NULL DEFAULT '{}',
    bat         BOOLEAN     NOT NULL DEFAULT true,
    tao_luc     TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (ket_thuc > bat_dau)
);

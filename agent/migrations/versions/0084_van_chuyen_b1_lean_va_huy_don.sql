-- WP-CM-05 (Giai đoạn 1 — Backend vận chuyển B1-Lean):
-- 1. Giữ nguyên mô hình 1:1 trên `shipping_waybill_requests` (tối đa 1 vận đơn / đơn hàng theo D-2)
--    và mở rộng vòng đời trạng thái thêm `cancel_pending`, `cancelled` để đồng bộ với
--    luồng hủy đơn trước bàn giao (`agent/commerce/service.py`) và phục hồi an toàn khi
--    hãng đã hủy vận đơn nhưng bước hủy đơn trên ERPNext thất bại hoặc gián đoạn.
-- 2. Bổ sung bảng lịch sử sự kiện vận chuyển `shipping_events` để lưu chi tiết tạo vận đơn,
--    tra cứu hành trình và lịch sử hủy vận đơn ở phía CSKH.

-- ============================================================================
-- 1. Mở rộng `shipping_waybill_requests` (giữ nguyên UNIQUE order_id & client_order_code)
-- ============================================================================

ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS huy_luc TIMESTAMPTZ;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS huy_boi TEXT;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS huy_ly_do TEXT;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS huy_loi_cuoi TEXT;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS trang_thai_truoc_huy TEXT;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS ngay_du_kien_giao TIMESTAMPTZ;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS tien_thu_ho_vnd BIGINT NOT NULL DEFAULT 0;
ALTER TABLE shipping_waybill_requests ADD COLUMN IF NOT EXISTS khoi_luong_gram INT NOT NULL DEFAULT 0;

-- DROP trực tiếp trên bảng đích (không quét pg_constraint thiếu schema, theo bài học 0069).
ALTER TABLE shipping_waybill_requests DROP CONSTRAINT IF EXISTS shipping_waybill_requests_trang_thai_check;
ALTER TABLE shipping_waybill_requests
    ADD CONSTRAINT shipping_waybill_requests_trang_thai_check CHECK (
        trang_thai IN (
            'not_sent',
            'sending',
            'confirmed',
            'rejected',
            'unknown_timeout',
            'reconciling',
            'reconciled',
            'manual_required',
            'cancel_pending',
            'cancelled'
        )
    );

ALTER TABLE shipping_waybill_requests DROP CONSTRAINT IF EXISTS shipping_waybill_requests_tien_khoi_luong_check;
ALTER TABLE shipping_waybill_requests
    ADD CONSTRAINT shipping_waybill_requests_tien_khoi_luong_check CHECK (
        tien_thu_ho_vnd >= 0 AND khoi_luong_gram >= 0
    );

CREATE INDEX IF NOT EXISTS idx_shipping_waybill_req_cancel_pending
    ON shipping_waybill_requests (updated_at)
    WHERE trang_thai = 'cancel_pending';

-- ============================================================================
-- 2. Bảng lịch sử vận chuyển & đối soát hủy (`shipping_events`) theo D-2
-- ============================================================================

CREATE TABLE IF NOT EXISTS shipping_events (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    order_id            UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    waybill_request_id  UUID REFERENCES shipping_waybill_requests(id) ON DELETE SET NULL,
    ma_don              TEXT NOT NULL,
    provider            TEXT NOT NULL,
    ma_van_don          TEXT,
    client_order_code   TEXT,
    event_type          TEXT NOT NULL CHECK (
                            event_type IN (
                                'waybill_creating',
                                'waybill_created',
                                'waybill_create_rejected',
                                'waybill_unknown_timeout',
                                'waybill_reconciled',
                                'tracking_checked',
                                'waybill_cancel_requested',
                                'waybill_cancelled',
                                'waybill_cancel_rejected',
                                'waybill_cancel_indeterminate'
                            )
                        ),
    carrier_status      TEXT,
    internal_status     TEXT,
    description         TEXT,
    actor               TEXT,
    payload_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_shipping_events_order_occurred
    ON shipping_events (order_id, occurred_at DESC, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_shipping_events_ma_van_don
    ON shipping_events (ma_van_don)
    WHERE ma_van_don IS NOT NULL;

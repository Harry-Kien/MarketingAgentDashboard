-- WP-CM-08 (Giai đoạn 1 Backend & API):
-- 1. `inventory_commands`: Sổ lệnh giao dịch kho bền vững (nhập kho, kiểm kê, mở khóa tồn),
--    bảo đảm không giữ giao dịch PostgreSQL qua HTTP và không mất kiểm toán khi rớt phản hồi.
-- 2. `stocktake_evidences`: Bằng chứng kiểm kê kho bất biến gắn ngữ cảnh Stock Hold & đầu sổ SLE
--    (lưu cả khi kiểm kê không chênh lệch delta = 0) phục vụ mở khóa tồn kho có kiểm soát (4.3, 4.4).
-- 3. Hoàn thiện sổ thanh toán vận hành `payment_transactions` chỉ-thêm (append-only) và tách bạch
--    4 chỉ số COD / thực nhận / nghĩa vụ hoàn tiền trên `orders` (5.4, 5.5, DH-12).

-- ============================================================================
-- 1. `inventory_commands`: Sổ lệnh kho bền vững & truy vết kiểm toán (TK-04, TK-06, TK-11)
-- ============================================================================

CREATE TABLE IF NOT EXISTS inventory_commands (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    command_type        TEXT NOT NULL CHECK (command_type IN (
                            'stock_receipt',
                            'stocktake',
                            'release_stock_hold'
                        )),
    idempotency_key     TEXT NOT NULL UNIQUE CHECK (length(btrim(idempotency_key)) > 0),
    warehouse           TEXT NOT NULL CHECK (length(btrim(warehouse)) > 0),
    item_code           TEXT,
    items_payload       JSONB NOT NULL DEFAULT '[]'::jsonb,
    canonical_payload   JSONB NOT NULL,
    request_hash        TEXT NOT NULL CHECK (length(request_hash) = 64),
    reason              TEXT NOT NULL CHECK (length(btrim(reason)) >= 3),
    evidence_ref        TEXT,
    status              TEXT NOT NULL DEFAULT 'dispatched' CHECK (status IN (
                            'dispatched',
                            'in_flight',
                            'unknown_timeout',
                            'pending_reconcile',
                            'succeeded',
                            'committed_hold',
                            'rejected',
                            'manual_required'
                        )),
    fencing_token       BIGINT NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    attempt_count       INT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    erp_doc_type        TEXT,
    erp_doc_name        TEXT,
    response_json       JSONB,
    error_code          TEXT,
    error_message       TEXT,
    tx_committed        BOOLEAN,
    tx_rolled_back      BOOLEAN,
    actor               TEXT NOT NULL CHECK (length(btrim(actor)) > 0),
    actor_user_id       UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    -- Chặn cứng ở tầng CSDL: actor_type tuyệt đối không có 'ai_tool' (TK-23).
    actor_type          TEXT NOT NULL DEFAULT 'staff' CHECK (actor_type IN (
                            'staff',
                            'worker',
                            'system'
                        )),
    completed_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_inventory_commands_erp_doc
    ON inventory_commands (erp_doc_name)
    WHERE erp_doc_name IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_inventory_commands_status_created
    ON inventory_commands (status, created_at DESC);

-- ============================================================================
-- 2. `stocktake_evidences`: Bằng chứng kiểm kê đã xác minh phục vụ mở khóa tồn (TK-06, OPEN-04)
-- ============================================================================

CREATE TABLE IF NOT EXISTS stocktake_evidences (
    evidence_ref             TEXT PRIMARY KEY CHECK (length(btrim(evidence_ref)) >= 8),
    inventory_command_id     UUID REFERENCES inventory_commands(id) ON DELETE RESTRICT,
    idempotency_key          TEXT NOT NULL UNIQUE CHECK (length(btrim(idempotency_key)) > 0),
    item_code                TEXT NOT NULL CHECK (length(btrim(item_code)) > 0),
    warehouse                TEXT NOT NULL CHECK (length(btrim(warehouse)) > 0),
    verified_counted_qty     BIGINT NOT NULL CHECK (verified_counted_qty >= 0),
    system_actual_before     BIGINT NOT NULL CHECK (system_actual_before >= 0),
    system_actual_after      BIGINT NOT NULL CHECK (system_actual_after >= 0),
    reserved_stock_at_check  BIGINT NOT NULL CHECK (reserved_stock_at_check >= 0),
    delta_qty                BIGINT NOT NULL,
    erp_branch               TEXT NOT NULL,
    movement_voucher_created BOOLEAN NOT NULL DEFAULT FALSE,
    erp_doc_type             TEXT,
    erp_doc_name             TEXT,
    hold_active_context      BOOLEAN NOT NULL DEFAULT FALSE,
    hold_event_name_context  TEXT,
    latest_sle_name          TEXT,
    erp_state_fingerprint    TEXT NOT NULL CHECK (length(erp_state_fingerprint) = 64),
    reason                   TEXT NOT NULL CHECK (length(btrim(reason)) >= 3),
    actor                    TEXT NOT NULL CHECK (length(btrim(actor)) > 0),
    actor_user_id            UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    status                   TEXT NOT NULL DEFAULT 'valid' CHECK (status IN (
                                 'valid',
                                 'consumed',
                                 'superseded',
                                 'invalidated'
                             )),
    verified_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_at            TIMESTAMPTZ,
    superseded_reason        TEXT,
    consumed_by_command_id   UUID REFERENCES inventory_commands(id) ON DELETE SET NULL,
    consumed_at              TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT stocktake_evidences_counted_ge_reserved_check
        CHECK (verified_counted_qty >= reserved_stock_at_check)
);

-- Tại mọi thời điểm chỉ giữ tối đa 1 bằng chứng kiểm kê đang còn hiệu lực ('valid') cho mỗi (item_code, warehouse).
CREATE UNIQUE INDEX IF NOT EXISTS idx_stocktake_evidences_one_valid_per_bin
    ON stocktake_evidences (item_code, warehouse)
    WHERE status = 'valid';

CREATE INDEX IF NOT EXISTS idx_stocktake_evidences_item_wh_verified
    ON stocktake_evidences (item_code, warehouse, verified_at DESC);

-- ============================================================================
-- 3. Tách bạch COD / thực nhận / nghĩa vụ hoàn tiền & khóa chỉ-thêm `payment_transactions` (DH-12)
-- ============================================================================

ALTER TABLE orders
    ADD COLUMN IF NOT EXISTS so_tien_can_hoan_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS cod_yeu_cau_thu_ho_vnd BIGINT,
    ADD COLUMN IF NOT EXISTS cod_hang_bao_da_thu_vnd BIGINT,
    ADD COLUMN IF NOT EXISTS trang_thai_doi_soat_cod TEXT NOT NULL DEFAULT 'khong_ap_dung';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_cod_va_hoan_tien_nonneg_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_cod_va_hoan_tien_nonneg_check
            CHECK (
                so_tien_can_hoan_vnd >= 0
                AND (cod_yeu_cau_thu_ho_vnd IS NULL OR cod_yeu_cau_thu_ho_vnd >= 0)
                AND (cod_hang_bao_da_thu_vnd IS NULL OR cod_hang_bao_da_thu_vnd >= 0)
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_doi_soat_cod_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_doi_soat_cod_check
            CHECK (trang_thai_doi_soat_cod IN (
                'khong_ap_dung',
                'chua_thu_ho',
                'cho_thu_ho',
                'hang_bao_da_thu_cho_doi_soat',
                'da_doi_soat',
                'lech_doi_soat'
            ));
    END IF;
END $$;

ALTER TABLE payment_transactions
    ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'manual_staff',
    ADD COLUMN IF NOT EXISTS carrier_waybill_ref TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'payment_transactions_source_type_check'
    ) THEN
        ALTER TABLE payment_transactions ADD CONSTRAINT payment_transactions_source_type_check
            CHECK (source_type IN ('manual_staff', 'carrier_cod_reconciled'));
    END IF;
END $$;

-- Chống ghi trùng quyết toán COD của cùng một vận đơn giữa webhook, polling và thao tác thủ công (handoff WP-CM-05).
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_tx_unique_carrier_waybill_settlement
    ON payment_transactions (order_id, carrier_waybill_ref)
    WHERE carrier_waybill_ref IS NOT NULL;

-- Khóa sổ cái thanh toán vận hành CHỈ THÊM (append-only): cấm tuyệt đối UPDATE/TRUNCATE;
-- DELETE chỉ mở qua cờ giao dịch cục bộ phục vụ dọn dữ liệu kiểm thử cô lập.
CREATE OR REPLACE FUNCTION payment_transactions_chi_them() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND coalesce(current_setting('cskh.cho_xoa_thanh_toan_kiem_thu', true), '') = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'sổ giao dịch thanh toán (payment_transactions) chỉ được thêm mới, không được %', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;

DROP TRIGGER IF EXISTS payment_transactions_chi_them_dong ON payment_transactions;
CREATE TRIGGER payment_transactions_chi_them_dong
    BEFORE UPDATE OR DELETE ON payment_transactions
    FOR EACH ROW EXECUTE FUNCTION payment_transactions_chi_them();

DROP TRIGGER IF EXISTS payment_transactions_chi_them_truncate ON payment_transactions;
CREATE TRIGGER payment_transactions_chi_them_truncate
    BEFORE TRUNCATE ON payment_transactions
    FOR EACH STATEMENT EXECUTE FUNCTION payment_transactions_chi_them();

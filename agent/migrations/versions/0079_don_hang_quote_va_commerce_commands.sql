-- WP-PE-07a: Business Services đơn hàng, Quote Snapshot (TI-F04 / DA-03 / PG0-04),
-- Durable Command & Reconciliation (TI-F01 / DA-04 / D-07 / INV-12 / INV-13),
-- lịch sử phiên bản chứng từ ERPNext (order_erp_revisions), sổ giao dịch thanh toán
-- thủ công (DH-12), cảnh báo đối soát voucher (PG0-07) và 8 trục trạng thái độc lập (TB-02).
--
-- NGUYÊN TẮC AN TOÀN SCHEMA:
-- 1. Bảo toàn 100% định danh, dữ liệu và cột hiện có trên `orders` (`id`, `ma_don`,
--    `trang_thai`, `items`, `tong_tien`, `channel`...); tách `che_do_giao_dich` ('legacy' | 'b1_lean')
--    để cô lập worker cũ (`vong_dong_bo.py`) khỏi đơn giao dịch B1-Lean trước cutover WP-B-01.
-- 2. Không nhân bản vào `agent/schema.sql` vì các bảng này tham chiếu `contacts` (tạo ở 0004)
--    và `outbox_jobs` (tạo ở 0002).

-- ============================================================================
-- 1. Mở rộng `orders` với 8 trục trạng thái độc lập (TB-02) và trường projection
-- ============================================================================

ALTER TABLE orders
    ADD COLUMN IF NOT EXISTS che_do_giao_dich TEXT NOT NULL DEFAULT 'legacy',
    ADD COLUMN IF NOT EXISTS contact_id UUID REFERENCES contacts(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS erp_customer_id TEXT,
    ADD COLUMN IF NOT EXISTS erp_order_revision INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS erp_delivery_note TEXT,
    ADD COLUMN IF NOT EXISTS quote_token_goc TEXT,
    ADD COLUMN IF NOT EXISTS applied_policy_code TEXT,
    ADD COLUMN IF NOT EXISTS applied_voucher_code TEXT,
    ADD COLUMN IF NOT EXISTS goods_subtotal_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS promo_discount_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS goods_net_total_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS shipping_fee_discount_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS payable_total_vnd BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS handoff_evidence_ref TEXT,
    ADD COLUMN IF NOT EXISTS handoff_verified_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS handoff_verified_by TEXT,
    ADD COLUMN IF NOT EXISTS duyet_boi TEXT,
    ADD COLUMN IF NOT EXISTS duyet_luc TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS ly_do_huy TEXT,
    ADD COLUMN IF NOT EXISTS huy_boi TEXT,
    ADD COLUMN IF NOT EXISTS huy_luc TIMESTAMPTZ,
    -- Trục 1: Phê duyệt
    ADD COLUMN IF NOT EXISTS trang_thai_phe_duyet TEXT NOT NULL DEFAULT 'khong_can',
    -- Trục 2: Đơn hàng thương mại
    ADD COLUMN IF NOT EXISTS trang_thai_thuong_mai TEXT NOT NULL DEFAULT 'nhap',
    -- Trục 3: Giữ hàng
    ADD COLUMN IF NOT EXISTS trang_thai_giu_hang TEXT NOT NULL DEFAULT 'chua_giu',
    -- Trục 4: Vận chuyển
    ADD COLUMN IF NOT EXISTS trang_thai_van_chuyen TEXT NOT NULL DEFAULT 'chua_tao_van_don',
    -- Trục 5: Thanh toán
    ADD COLUMN IF NOT EXISTS trang_thai_thanh_toan TEXT NOT NULL DEFAULT 'chua_thanh_toan',
    -- Trục 6: Đổi trả
    ADD COLUMN IF NOT EXISTS trang_thai_doi_tra TEXT NOT NULL DEFAULT 'khong_co',
    -- Trục 7: Hoàn tiền
    ADD COLUMN IF NOT EXISTS trang_thai_hoan_tien TEXT NOT NULL DEFAULT 'khong_can',
    -- Trục 8: Đồng bộ và đối soát
    ADD COLUMN IF NOT EXISTS trang_thai_dong_bo TEXT NOT NULL DEFAULT 'chua_dong_bo';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_che_do_giao_dich_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_che_do_giao_dich_check
            CHECK (che_do_giao_dich IN ('legacy', 'b1_lean'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_erp_order_revision_nonneg_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_erp_order_revision_nonneg_check
            CHECK (erp_order_revision >= 0);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_b1_tien_khong_am_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_b1_tien_khong_am_check
            CHECK (
                goods_subtotal_vnd >= 0
                AND promo_discount_vnd >= 0
                AND goods_net_total_vnd >= 0
                AND shipping_fee_discount_vnd >= 0
                AND payable_total_vnd >= 0
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_phe_duyet_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_phe_duyet_check
            CHECK (trang_thai_phe_duyet IN ('khong_can', 'cho_duyet', 'da_duyet', 'tu_choi'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_thuong_mai_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_thuong_mai_check
            CHECK (trang_thai_thuong_mai IN (
                'nhap',
                'yeu_cau_dat_hang',
                'dang_xac_nhan',
                'da_xac_nhan',
                'dang_sua',
                'dang_huy',
                'da_ban_giao',
                'hoan_tat',
                'da_huy',
                'tu_choi_nghiep_vu'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_giu_hang_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_giu_hang_check
            CHECK (trang_thai_giu_hang IN (
                'chua_giu',
                'da_giu_du',
                'cho_xuat_kho_ban_giao',
                'da_xuat_kho',
                'da_giai_phong'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_van_chuyen_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_van_chuyen_check
            CHECK (trang_thai_van_chuyen IN (
                'chua_tao_van_don',
                'cho_doi_soat_van_don',
                'cho_lay_hang',
                'da_ban_giao_hang',
                'dang_giao',
                'giao_thanh_cong',
                'giao_that_bai',
                'dang_hoan',
                'da_hoan',
                'da_huy_van_don'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_thanh_toan_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_thanh_toan_check
            CHECK (trang_thai_thanh_toan IN (
                'chua_thanh_toan',
                'thanh_toan_mot_phan',
                'da_thanh_toan'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_doi_tra_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_doi_tra_check
            CHECK (trang_thai_doi_tra IN (
                'khong_co',
                'yeu_cau_doi_tra',
                'da_duyet_doi_tra',
                'da_kiem_hang_hoan',
                'da_nhap_kho_hoan',
                'tu_choi_doi_tra'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_hoan_tien_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_hoan_tien_check
            CHECK (trang_thai_hoan_tien IN (
                'khong_can',
                'can_hoan_tien',
                'hoan_mot_phan',
                'da_hoan_tien'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'orders_trang_thai_dong_bo_check'
    ) THEN
        ALTER TABLE orders ADD CONSTRAINT orders_trang_thai_dong_bo_check
            CHECK (trang_thai_dong_bo IN (
                'chua_dong_bo',
                'dang_xu_ly',
                'da_dong_bo',
                'chua_ro_ket_qua',
                'cho_doi_soat',
                'loi_nghiep_vu',
                'can_xu_ly_thu_cong'
            ));
    END IF;
END $$;

-- Đồng bộ giá trị khởi tạo 8 trục cho dữ liệu đơn lịch sử mà KHÔNG đổi `trang_thai` hay `ma_don`.
UPDATE orders
SET goods_subtotal_vnd = GREATEST(0, COALESCE(tong_tien, 0)),
    goods_net_total_vnd = GREATEST(0, COALESCE(tong_tien, 0)),
    payable_total_vnd = GREATEST(0, COALESCE(tong_tien, 0) + COALESCE(phi_van_chuyen, 0)),
    trang_thai_phe_duyet = CASE
        WHEN trang_thai = 'cho_duyet' THEN 'cho_duyet'
        ELSE 'khong_can'
    END,
    trang_thai_thuong_mai = CASE
        WHEN trang_thai = 'cho_duyet' THEN 'yeu_cau_dat_hang'
        WHEN trang_thai = 'da_huy' THEN 'da_huy'
        WHEN trang_thai = 'da_giao' THEN 'hoan_tat'
        ELSE 'da_xac_nhan'
    END,
    trang_thai_giu_hang = CASE
        WHEN trang_thai = 'da_huy' THEN 'da_giai_phong'
        WHEN trang_thai = 'da_giao' THEN 'da_xuat_kho'
        WHEN trang_thai IN ('da_chot', 'cho_dong_bo', 'cho_duyet') THEN 'da_giu_du'
        ELSE 'chua_giu'
    END,
    trang_thai_van_chuyen = CASE
        WHEN trang_thai_giao_hang = 'delivered' OR trang_thai = 'da_giao' THEN 'giao_thanh_cong'
        WHEN trang_thai_giao_hang = 'delivering' THEN 'dang_giao'
        WHEN trang_thai_giao_hang = 'delivery_failed' THEN 'giao_that_bai'
        WHEN trang_thai_giao_hang = 'returning' THEN 'dang_hoan'
        WHEN trang_thai_giao_hang = 'returned' THEN 'da_hoan'
        WHEN trang_thai_giao_hang = 'cancelled' THEN 'da_huy_van_don'
        WHEN COALESCE(btrim(ma_van_don), '') <> '' THEN 'cho_lay_hang'
        ELSE 'chua_tao_van_don'
    END,
    trang_thai_thanh_toan = CASE
        WHEN COALESCE(so_tien_da_thu, 0) <= 0 THEN 'chua_thanh_toan'
        WHEN COALESCE(so_tien_da_thu, 0) >= GREATEST(1, COALESCE(tong_tien, 0) + COALESCE(phi_van_chuyen, 0))
            THEN 'da_thanh_toan'
        ELSE 'thanh_toan_mot_phan'
    END,
    trang_thai_doi_tra = CASE
        WHEN yeu_cau_doi_tra_luc IS NOT NULL THEN 'yeu_cau_doi_tra'
        ELSE 'khong_co'
    END,
    trang_thai_hoan_tien = CASE
        WHEN trang_thai = 'da_huy' AND COALESCE(so_tien_da_thu, 0) > 0 THEN 'can_hoan_tien'
        ELSE 'khong_can'
    END,
    trang_thai_dong_bo = CASE
        WHEN COALESCE(btrim(erp_ma_don), '') <> '' THEN 'da_dong_bo'
        WHEN trang_thai = 'cho_dong_bo' THEN 'cho_doi_soat'
        ELSE 'chua_dong_bo'
    END
WHERE che_do_giao_dich = 'legacy';

CREATE INDEX IF NOT EXISTS idx_orders_contact_id
    ON orders (contact_id, created_at DESC)
    WHERE contact_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_orders_che_do_trang_thai
    ON orders (che_do_giao_dich, trang_thai_thuong_mai, trang_thai_dong_bo);

-- ============================================================================
-- 2. `quote_snapshots`: Ảnh chụp báo giá bất biến & bằng chứng xác nhận (TI-F04, DA-03, PG0-04)
-- ============================================================================

CREATE TABLE IF NOT EXISTS quote_snapshots (
    quote_token                     TEXT PRIMARY KEY CHECK (length(btrim(quote_token)) >= 8),
    conversation_id                 UUID REFERENCES conversations(id) ON DELETE SET NULL,
    contact_id                      UUID REFERENCES contacts(id) ON DELETE SET NULL,
    account_id                      UUID REFERENCES channel_accounts(id) ON DELETE SET NULL,
    channel                         TEXT NOT NULL DEFAULT 'khong_ro',
    target_order_id                 UUID REFERENCES orders(id) ON DELETE SET NULL,
    price_list                      TEXT NOT NULL,
    company                         TEXT NOT NULL,
    warehouse                       TEXT NOT NULL,
    cart_fingerprint                TEXT NOT NULL,
    items_json                      JSONB NOT NULL,
    applied_policy_code             TEXT,
    applied_voucher_code            TEXT,
    goods_subtotal_vnd              BIGINT NOT NULL CHECK (goods_subtotal_vnd >= 0),
    promo_discount_vnd              BIGINT NOT NULL DEFAULT 0 CHECK (promo_discount_vnd >= 0),
    goods_net_total_vnd             BIGINT NOT NULL CHECK (goods_net_total_vnd >= 0),
    shipping_fee_vnd                BIGINT NOT NULL DEFAULT 0 CHECK (shipping_fee_vnd >= 0),
    shipping_discount_vnd           BIGINT NOT NULL DEFAULT 0 CHECK (shipping_discount_vnd >= 0),
    shipping_fee_final_vnd          BIGINT NOT NULL DEFAULT 0 CHECK (shipping_fee_final_vnd >= 0),
    prepaid_vnd                     BIGINT NOT NULL DEFAULT 0 CHECK (prepaid_vnd >= 0),
    payable_total_vnd               BIGINT NOT NULL CHECK (payable_total_vnd >= 0),
    cod_amount_vnd                  BIGINT NOT NULL DEFAULT 0 CHECK (cod_amount_vnd >= 0),
    quote_hash                      TEXT NOT NULL CHECK (length(quote_hash) = 64),
    quote_payload_json              JSONB NOT NULL,
    ttl_seconds                     INT NOT NULL DEFAULT 1800 CHECK (ttl_seconds > 0),
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at                      TIMESTAMPTZ NOT NULL,
    status                          TEXT NOT NULL DEFAULT 'quoted' CHECK (status IN (
                                        'quoted',
                                        'confirmed',
                                        'order_request_pending',
                                        'in_flight',
                                        'consumed',
                                        'expired',
                                        'superseded',
                                        'released'
                                    )),
    confirmation_source             TEXT CHECK (
                                        confirmation_source IS NULL
                                        OR confirmation_source IN ('customer_message', 'staff_manual')
                                    ),
    confirmation_message_id         UUID REFERENCES messages(id) ON DELETE RESTRICT,
    confirmation_message_created_at TIMESTAMPTZ,
    confirmed_at                    TIMESTAMPTZ,
    confirmed_by                    TEXT,
    staff_confirmation_note         TEXT,
    claimed_by_command_id           UUID,
    claimed_at                      TIMESTAMPTZ,
    consumed_at                     TIMESTAMPTZ,
    consumed_order_id               UUID REFERENCES orders(id) ON DELETE SET NULL,
    created_by                      TEXT NOT NULL DEFAULT 'system',
    updated_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT quote_snapshots_expires_after_created_check
        CHECK (expires_at > created_at),
    -- PG0-04: Tin nhắn xác nhận của khách phải thật và có thời điểm không sớm hơn lúc tạo báo giá.
    CONSTRAINT quote_snapshots_customer_msg_evidence_check
        CHECK (
            confirmation_source IS DISTINCT FROM 'customer_message'
            OR (
                confirmation_message_id IS NOT NULL
                AND confirmation_message_created_at IS NOT NULL
                AND confirmation_message_created_at >= created_at
            )
        ),
    -- Thao tác xác nhận thủ công của nhân viên bắt buộc có danh tính và lý do/ghi chú kiểm toán,
    -- tuyệt đối không chèn tin nhắn khách hàng giả.
    CONSTRAINT quote_snapshots_staff_manual_evidence_check
        CHECK (
            confirmation_source IS DISTINCT FROM 'staff_manual'
            OR (
                confirmation_message_id IS NULL
                AND confirmed_by IS NOT NULL
                AND length(btrim(confirmed_by)) > 0
                AND staff_confirmation_note IS NOT NULL
                AND length(btrim(staff_confirmation_note)) >= 3
            )
        ),
    -- Không cho phép chuyển sang trạng thái đã xác nhận / đang thực thi / đã tiêu thụ nếu thiếu bằng chứng.
    CONSTRAINT quote_snapshots_confirmed_status_requires_evidence_check
        CHECK (
            status NOT IN ('confirmed', 'order_request_pending', 'in_flight', 'consumed')
            OR (confirmation_source IS NOT NULL AND confirmed_at IS NOT NULL)
        )
);

-- PG0-04: Mỗi tin nhắn xác nhận của khách chỉ được gắn cho tối đa 1 Quote Snapshot (cấm replay chéo báo giá).
CREATE UNIQUE INDEX IF NOT EXISTS idx_quote_snapshots_unique_confirm_msg
    ON quote_snapshots (confirmation_message_id)
    WHERE confirmation_message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_quote_snapshots_conv_status
    ON quote_snapshots (conversation_id, status, created_at DESC)
    WHERE conversation_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_quote_snapshots_contact_status
    ON quote_snapshots (contact_id, status, created_at DESC)
    WHERE contact_id IS NOT NULL;

-- ============================================================================
-- 3. `commerce_commands`: Sổ lệnh giao dịch bền vững & đối soát (TI-F01, DA-04, D-07)
-- ============================================================================

CREATE TABLE IF NOT EXISTS commerce_commands (
    id                           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    command_type                 TEXT NOT NULL CHECK (command_type IN (
                                     'confirm_order',
                                     'amend_order',
                                     'cancel_order',
                                     'deliver_order'
                                 )),
    order_id                     UUID NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    cskh_order_id                TEXT NOT NULL,
    contact_id                   UUID REFERENCES contacts(id) ON DELETE SET NULL,
    conversation_id              UUID REFERENCES conversations(id) ON DELETE SET NULL,
    quote_token                  TEXT REFERENCES quote_snapshots(quote_token) ON DELETE RESTRICT,
    idempotency_key              TEXT NOT NULL UNIQUE CHECK (length(btrim(idempotency_key)) > 0),
    canonical_payload            JSONB NOT NULL,
    request_hash                 TEXT NOT NULL CHECK (length(request_hash) = 64),
    expected_revision            INT CHECK (expected_revision IS NULL OR expected_revision >= 0),
    order_snapshot_before        JSONB NOT NULL DEFAULT '{}'::jsonb,
    proposal_fingerprint         TEXT,
    status                       TEXT NOT NULL DEFAULT 'dispatched' CHECK (status IN (
                                     'dispatched',
                                     'in_flight',
                                     'unknown_timeout',
                                     'pending_reconcile',
                                     'succeeded',
                                     'rejected',
                                     'manual_required'
                                 )),
    fencing_token                BIGINT NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    lease_owner                  TEXT,
    leased_at                    TIMESTAMPTZ,
    lease_expires_at             TIMESTAMPTZ,
    attempt_count                INT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts                 INT NOT NULL DEFAULT 5 CHECK (max_attempts >= 1),
    next_retry_at                TIMESTAMPTZ,
    last_lookup_status           TEXT,
    last_lookup_at               TIMESTAMPTZ,
    erp_doc_type                 TEXT,
    erp_doc_name                 TEXT,
    erp_revision                 INT,
    erp_branch                   TEXT,
    response_json                JSONB,
    error_code                   TEXT,
    error_classification         TEXT,
    error_message                TEXT,
    tx_rolled_back               BOOLEAN,
    manual_reason                TEXT,
    actor                        TEXT NOT NULL,
    actor_type                   TEXT NOT NULL DEFAULT 'staff' CHECK (actor_type IN (
                                     'staff',
                                     'ai_tool',
                                     'worker',
                                     'system'
                                 )),
    send_notification            BOOLEAN NOT NULL DEFAULT TRUE,
    notification_idempotency_key TEXT,
    notification_outbox_job_id   UUID REFERENCES outbox_jobs(id) ON DELETE SET NULL,
    notification_enqueued_at     TIMESTAMPTZ,
    completed_at                 TIMESTAMPTZ,
    created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                   TIMESTAMPTZ NOT NULL DEFAULT now()
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'quote_snapshots_claimed_by_command_fk'
    ) THEN
        ALTER TABLE quote_snapshots
            ADD CONSTRAINT quote_snapshots_claimed_by_command_fk
            FOREIGN KEY (claimed_by_command_id)
            REFERENCES commerce_commands(id)
            ON DELETE SET NULL;
    END IF;
END $$;

-- D-07: Tại mọi thời điểm chỉ cho phép tối đa 1 lệnh giao dịch chưa ngã ngũ trên mỗi đơn hàng,
-- chặn cứng sửa/hủy/bàn giao chồng lấn khi lệnh trước đang in_flight / unknown_timeout / pending_reconcile / manual_required.
CREATE UNIQUE INDEX IF NOT EXISTS idx_commerce_commands_one_unresolved_per_order
    ON commerce_commands (order_id)
    WHERE status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile', 'manual_required');

CREATE INDEX IF NOT EXISTS idx_commerce_commands_reconcile_queue
    ON commerce_commands (status, next_retry_at, lease_expires_at, created_at)
    WHERE status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile');

CREATE INDEX IF NOT EXISTS idx_commerce_commands_order_history
    ON commerce_commands (order_id, created_at DESC);

-- ============================================================================
-- 4. `order_items`: Chi tiết dòng hàng chuẩn hóa của Order Projection
-- ============================================================================

CREATE TABLE IF NOT EXISTS order_items (
    id                           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    order_id                     UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    line_no                      INT NOT NULL CHECK (line_no >= 1),
    item_code                    TEXT NOT NULL,
    item_name                    TEXT,
    warehouse                    TEXT NOT NULL,
    qty                          NUMERIC(18, 3) NOT NULL CHECK (qty > 0),
    price_list_rate_vnd          BIGINT NOT NULL CHECK (price_list_rate_vnd >= 0),
    line_promo_discount_vnd      BIGINT NOT NULL DEFAULT 0 CHECK (line_promo_discount_vnd >= 0),
    allocated_order_discount_vnd BIGINT NOT NULL DEFAULT 0 CHECK (allocated_order_discount_vnd >= 0),
    net_line_total_vnd           BIGINT NOT NULL CHECK (net_line_total_vnd >= 0),
    erp_rate_6dp                 NUMERIC(18, 6),
    erp_discount_amount_6dp      NUMERIC(18, 6),
    revision_no                  INT NOT NULL DEFAULT 0 CHECK (revision_no >= 0),
    updated_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (order_id, line_no)
);

CREATE INDEX IF NOT EXISTS idx_order_items_item_code
    ON order_items (item_code);

-- ============================================================================
-- 5. `order_erp_revisions`: Chuỗi liên kết phiên bản chứng từ ERPNext (DH-03, DH-11, INV-06)
-- ============================================================================

CREATE TABLE IF NOT EXISTS order_erp_revisions (
    id                        UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    order_id                  UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    cskh_order_id             TEXT NOT NULL,
    revision_no               INT NOT NULL CHECK (revision_no >= 1),
    sales_order_name          TEXT NOT NULL,
    previous_sales_order_name TEXT,
    delivery_note_name        TEXT,
    action_type               TEXT NOT NULL CHECK (action_type IN (
                                  'confirm',
                                  'amend_shipping_info',
                                  'amend_in_place',
                                  'cancel_and_amend',
                                  'cancel',
                                  'deliver'
                              )),
    erp_branch                TEXT,
    is_active                 BOOLEAN NOT NULL DEFAULT TRUE,
    quote_token               TEXT REFERENCES quote_snapshots(quote_token) ON DELETE SET NULL,
    quote_hash                TEXT,
    applied_policy_code       TEXT,
    applied_voucher_code      TEXT,
    coupon_usage_name         TEXT,
    erp_grand_total_vnd       BIGINT NOT NULL DEFAULT 0 CHECK (erp_grand_total_vnd >= 0),
    payable_total_vnd         BIGINT NOT NULL DEFAULT 0 CHECK (payable_total_vnd >= 0),
    sre_names                 JSONB NOT NULL DEFAULT '[]'::jsonb,
    items_snapshot            JSONB NOT NULL DEFAULT '[]'::jsonb,
    receiver_snapshot         JSONB NOT NULL DEFAULT '{}'::jsonb,
    command_id                UUID REFERENCES commerce_commands(id) ON DELETE SET NULL,
    actor                     TEXT NOT NULL,
    reason                    TEXT,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (order_id, revision_no)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_order_erp_revisions_one_active
    ON order_erp_revisions (order_id)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_order_erp_revisions_sales_order
    ON order_erp_revisions (sales_order_name);

-- ============================================================================
-- 6. `payment_transactions`: Sổ giao dịch thanh toán vận hành thủ công (DH-12)
-- ============================================================================

CREATE TABLE IF NOT EXISTS payment_transactions (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    order_id            UUID NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    idempotency_key     TEXT NOT NULL UNIQUE CHECK (length(btrim(idempotency_key)) > 0),
    amount_vnd          BIGINT NOT NULL CHECK (amount_vnd > 0),
    payment_method      TEXT NOT NULL CHECK (payment_method IN (
                            'bank_transfer',
                            'vietqr',
                            'cash',
                            'cod_manual',
                            'other'
                        )),
    reference_code      TEXT,
    note                TEXT,
    recorded_by         TEXT NOT NULL,
    recorded_by_user_id UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    paid_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_payment_transactions_order_paid_at
    ON payment_transactions (order_id, paid_at DESC);

-- ============================================================================
-- 7. `voucher_reconciliation_alerts`: Sổ cảnh báo đối soát voucher (PG0-07, INV-05)
-- ============================================================================

CREATE TABLE IF NOT EXISTS voucher_reconciliation_alerts (
    id                   UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    alert_key            TEXT NOT NULL UNIQUE CHECK (length(btrim(alert_key)) > 0),
    anomaly_type         TEXT NOT NULL CHECK (anomaly_type IN (
                             'counter_drift',
                             'duplicate_so_usage',
                             'orphan_cancelled_so_usage',
                             'missing_orig_contact',
                             'cskh_projection_mismatch'
                         )),
    scope_classification TEXT NOT NULL CHECK (scope_classification IN (
                             'b1_lean_operational',
                             'historical_poc_or_test'
                         )),
    policy_code          TEXT,
    sales_order          TEXT,
    order_id             UUID REFERENCES orders(id) ON DELETE SET NULL,
    evidence_json        JSONB NOT NULL,
    status               TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
                             'open',
                             'acknowledged',
                             'resolved'
                         )),
    resolution_note      TEXT,
    resolved_by          TEXT,
    resolved_at          TIMESTAMPTZ,
    first_detected_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_detected_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_voucher_reconcile_alerts_open
    ON voucher_reconciliation_alerts (scope_classification, status, last_detected_at DESC)
    WHERE status = 'open';

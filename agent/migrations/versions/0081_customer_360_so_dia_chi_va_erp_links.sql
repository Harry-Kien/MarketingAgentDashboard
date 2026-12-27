-- WP-CM-04 Phase 1: Nền tảng dữ liệu Customer 360 (Hồ sơ cơ bản KH-06 / QD-01 / QD-02,
-- Sổ địa chỉ KH-07, Ghi chú tác giả KH-09 / QD-04, Trường tùy chỉnh PII KH-08,
-- Liên kết ERPNext Customer 1:N DO-02).
--
-- NGUYÊN TẮC AN TOÀN SCHEMA:
-- 1. Không nhân bản vào `agent/schema.sql` vì các bảng này tham chiếu `contacts` và
--    `contact_merges` (tạo ở `0004_customer_360.sql`, chạy sau `schema.sql`).
-- 2. Không chỉnh sửa dữ liệu bảng `orders`, `ton_kho`, `kho_bien_dong`; hoàn toàn idempotent.
-- 3. Backfill `contact_erp_links` CHỈ thực hiện cho các liên kết lịch sử xác định đơn trị
--    100% (1 `erp_customer_id` chỉ khớp đúng 1 `contact_id` hợp lệ); mọi trường hợp mơ hồ
--    được giữ nguyên để truy vấn đối soát báo cáo rõ, tuyệt đối không tự suy đoán.

-- ============================================================================
-- 1. Mở rộng `contacts` cho chỉnh sửa hồ sơ cơ bản (KH-06, QD-01, QD-02)
-- ============================================================================

ALTER TABLE contacts
    ADD COLUMN IF NOT EXISTS display_name_manual BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS phone_normalized TEXT;

-- Chuẩn hóa SĐT hiện có không chứa ký tự che '*' (+84xxxxxxxxx / 84xxxxxxxxx -> 0xxxxxxxxx)
CREATE OR REPLACE FUNCTION cskh_sync_contacts_phone_normalized()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_digits TEXT;
BEGIN
    IF NEW.phone IS NULL OR btrim(NEW.phone) = '' OR position('*' IN NEW.phone) > 0 THEN
        NEW.phone_normalized := NULL;
    ELSE
        v_digits := regexp_replace(NEW.phone, '\D', '', 'g');
        IF length(v_digits) = 11 AND v_digits ~ '^84[0-9]{9}$' THEN
            NEW.phone_normalized := '0' || substring(v_digits FROM 3);
        ELSIF length(v_digits) BETWEEN 9 AND 15 THEN
            NEW.phone_normalized := v_digits;
        ELSE
            NEW.phone_normalized := NULL;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_cskh_contacts_phone_normalized ON contacts;
CREATE TRIGGER trg_cskh_contacts_phone_normalized
    BEFORE INSERT OR UPDATE OF phone ON contacts
    FOR EACH ROW
    EXECUTE FUNCTION cskh_sync_contacts_phone_normalized();

UPDATE contacts
SET phone_normalized = CASE
    WHEN regexp_replace(phone, '\D', '', 'g') ~ '^84[0-9]{9}$'
        THEN '0' || substring(regexp_replace(phone, '\D', '', 'g') FROM 3)
    ELSE regexp_replace(phone, '\D', '', 'g')
END
WHERE phone IS NOT NULL
  AND btrim(phone) <> ''
  AND position('*' IN phone) = 0
  AND phone_normalized IS NULL
  AND length(regexp_replace(phone, '\D', '', 'g')) BETWEEN 9 AND 15;

-- Không đánh UNIQUE trên phone_normalized: hệ thống chỉ cảnh báo trùng không chặn lưu
-- và không tự động gộp khách hàng theo SĐT (BR-KH-03, QD-02).
CREATE INDEX IF NOT EXISTS idx_contacts_phone_normalized
    ON contacts (phone_normalized)
    WHERE phone_normalized IS NOT NULL AND status = 'active';

CREATE INDEX IF NOT EXISTS idx_contacts_owner_active_last_seen
    ON contacts (owner_user_id, last_seen DESC, id DESC)
    WHERE status = 'active';

-- ============================================================================
-- 2. Mở rộng `contact_notes` (KH-09, QD-04) & `truong_khach` (KH-08 PII)
-- ============================================================================

-- Bảo toàn `created_by` là tác giả ban đầu bất biến khi chỉnh sửa ghi chú;
-- `updated_by` ghi nhận người sửa gần nhất.
ALTER TABLE contact_notes
    ADD COLUMN IF NOT EXISTS updated_by UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL;

-- Cho phép đánh dấu trường tùy chỉnh chứa dữ liệu cá nhân (PII) để áp dụng che & kiểm quyền.
ALTER TABLE truong_khach
    ADD COLUMN IF NOT EXISTS la_du_lieu_ca_nhan BOOLEAN NOT NULL DEFAULT FALSE;

-- ============================================================================
-- 3. Bảng `contact_addresses` — Sổ địa chỉ giao hàng nhiều địa chỉ (KH-07)
-- ============================================================================

CREATE TABLE IF NOT EXISTS contact_addresses (
    id                        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id                UUID        NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    label                     TEXT        NOT NULL DEFAULT 'Nhà riêng'
        CHECK (length(btrim(label)) BETWEEN 1 AND 80),
    receiver_name             TEXT        NOT NULL
        CHECK (length(btrim(receiver_name)) BETWEEN 1 AND 160),
    receiver_phone            TEXT        NOT NULL
        CHECK (length(btrim(receiver_phone)) BETWEEN 3 AND 32),
    receiver_phone_normalized TEXT,
    province_name             TEXT        NOT NULL
        CHECK (length(btrim(province_name)) BETWEEN 1 AND 120),
    ward_name                 TEXT        NOT NULL
        CHECK (length(btrim(ward_name)) BETWEEN 1 AND 120),
    district_name             TEXT
        CHECK (district_name IS NULL OR length(btrim(district_name)) <= 120),
    street_address            TEXT        NOT NULL
        CHECK (length(btrim(street_address)) BETWEEN 1 AND 300),
    is_default                BOOLEAN     NOT NULL DEFAULT FALSE,
    version                   INT         NOT NULL DEFAULT 1 CHECK (version > 0),
    metadata                  JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_by                UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    updated_by                UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Bất biến cấp CSDL: mỗi khách hàng có tối đa MỘT địa chỉ mặc định tại mọi thời điểm.
CREATE UNIQUE INDEX IF NOT EXISTS idx_contact_addresses_one_default
    ON contact_addresses (contact_id)
    WHERE is_default = TRUE;

CREATE INDEX IF NOT EXISTS idx_contact_addresses_contact_order
    ON contact_addresses (contact_id, is_default DESC, updated_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_contact_addresses_receiver_phone_norm
    ON contact_addresses (receiver_phone_normalized)
    WHERE receiver_phone_normalized IS NOT NULL;

-- ============================================================================
-- 4. Bảng `contact_erp_links` — Liên kết Customer 360 <-> ERPNext Customer 1:N (DO-02)
-- ============================================================================

CREATE TABLE IF NOT EXISTS contact_erp_links (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id        UUID        NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
    erp_customer_id   TEXT        NOT NULL CHECK (length(btrim(erp_customer_id)) > 0),
    is_primary        BOOLEAN     NOT NULL DEFAULT FALSE,
    status            TEXT        NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive')),
    origin_contact_id UUID        NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
    link_source       TEXT        NOT NULL DEFAULT 'jit_order_confirm'
        CHECK (link_source IN (
            'jit_order_confirm',
            'customer_override',
            'historical_backfill',
            'contact_merge',
            'manual_reconcile'
        )),
    source_merge_id   UUID REFERENCES contact_merges(id) ON DELETE SET NULL,
    first_order_id    UUID REFERENCES orders(id) ON DELETE SET NULL,
    metadata          JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Ngăn một ERP Customer đang active bị liên kết mâu thuẫn với nhiều contact cùng lúc.
CREATE UNIQUE INDEX IF NOT EXISTS idx_contact_erp_links_active_erp_unique
    ON contact_erp_links (erp_customer_id)
    WHERE status = 'active';

-- Mỗi contact có tối đa MỘT ERP Customer chính đang active.
CREATE UNIQUE INDEX IF NOT EXISTS idx_contact_erp_links_one_primary
    ON contact_erp_links (contact_id)
    WHERE is_primary = TRUE AND status = 'active';

CREATE UNIQUE INDEX IF NOT EXISTS idx_contact_erp_links_pair_unique
    ON contact_erp_links (contact_id, erp_customer_id);

CREATE INDEX IF NOT EXISTS idx_contact_erp_links_contact_active
    ON contact_erp_links (contact_id, is_primary DESC, created_at ASC);

-- ============================================================================
-- 5. Backfill bảo thủ các liên kết ERP Customer lịch sử xác định đơn trị 100%
-- ============================================================================

WITH raw_candidates AS (
    -- Nguồn 1: Đơn hàng đã xác thực có erp_customer_id và xác định được chủ sở hữu C360
    SELECT
        COALESCE(o.contact_id, cv.contact_id) AS cid,
        btrim(o.erp_customer_id) AS erp_cid,
        o.id AS order_id,
        o.created_at AS seen_at
    FROM orders o
    LEFT JOIN conversations cv ON cv.id = o.conversation_id
    WHERE o.erp_customer_id IS NOT NULL
      AND btrim(o.erp_customer_id) <> ''
      AND COALESCE(o.contact_id, cv.contact_id) IS NOT NULL

    UNION ALL

    -- Nguồn 2: Bộ nhớ đệm erp_customer_id đã xác thực trên contacts.profile (WP-PE-07a)
    SELECT
        c.id AS cid,
        btrim(c.profile->>'erp_customer_id') AS erp_cid,
        NULL::uuid AS order_id,
        c.updated_at AS seen_at
    FROM contacts c
    WHERE c.profile ? 'erp_customer_id'
      AND btrim(COALESCE(c.profile->>'erp_customer_id', '')) <> ''
),
valid_candidates AS (
    SELECT
        rc.cid,
        rc.erp_cid,
        (ARRAY_AGG(rc.order_id ORDER BY rc.seen_at ASC) FILTER (WHERE rc.order_id IS NOT NULL))[1] AS first_order_id,
        MIN(rc.seen_at) AS first_seen_at
    FROM raw_candidates rc
    JOIN contacts c ON c.id = rc.cid
    WHERE c.status <> 'deleted'
    GROUP BY rc.cid, rc.erp_cid
),
unambiguous_erp AS (
    -- Chỉ giữ erp_customer_id ánh xạ tới ĐÚNG 1 contact_id duy nhất trên toàn CSDL
    SELECT erp_cid
    FROM valid_candidates
    GROUP BY erp_cid
    HAVING COUNT(DISTINCT cid) = 1
),
ranked_for_insert AS (
    SELECT
        vc.cid,
        vc.erp_cid,
        vc.first_order_id,
        vc.first_seen_at,
        ROW_NUMBER() OVER (
            PARTITION BY vc.cid
            ORDER BY vc.first_seen_at ASC NULLS LAST, vc.erp_cid ASC
        ) AS rn,
        EXISTS (
            SELECT 1 FROM contact_erp_links existing_primary
            WHERE existing_primary.contact_id = vc.cid
              AND existing_primary.status = 'active'
              AND existing_primary.is_primary = TRUE
        ) AS already_has_primary
    FROM valid_candidates vc
    JOIN unambiguous_erp ue ON ue.erp_cid = vc.erp_cid
    WHERE NOT EXISTS (
        SELECT 1 FROM contact_erp_links existing_erp
        WHERE existing_erp.erp_customer_id = vc.erp_cid
          AND existing_erp.status = 'active'
    )
)
INSERT INTO contact_erp_links (
    contact_id,
    erp_customer_id,
    is_primary,
    status,
    origin_contact_id,
    link_source,
    first_order_id,
    metadata,
    created_at,
    updated_at
)
SELECT
    r.cid,
    r.erp_cid,
    (r.rn = 1 AND NOT r.already_has_primary) AS is_primary,
    'active',
    r.cid,
    'historical_backfill',
    r.first_order_id,
    jsonb_build_object('backfilled_by', '0076_customer_360_so_dia_chi_va_erp_links'),
    COALESCE(r.first_seen_at, now()),
    now()
FROM ranked_for_insert r
ON CONFLICT (contact_id, erp_customer_id) DO NOTHING;

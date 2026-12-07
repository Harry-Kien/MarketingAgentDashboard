-- WP-CM-04 Phase 1 Hardening (F-01, F-03, F-07, F-09):
-- Migration hiệu chỉnh nối tiếp `0077` (giữ nguyên bất biến checksum `0001..0076` đã áp dụng trên `kiemthu`).
--
-- NỘI DUNG HIỆU CHỈNH:
-- 1. Đồng bộ hàm chuẩn hóa SĐT SQL `cskh_chuan_hoa_sdt_vn` với Python `du_lieu_ca_nhan.chuan_hoa_sdt`
--    (hỗ trợ cả di động và điện thoại cố định Việt Nam `+84`/`84` độ dài 10..12 chữ số -> `0...`),
--    gắn trigger cho CẢ `contacts.phone_normalized` LẪN `contact_addresses.receiver_phone_normalized`.
-- 2. Bổ sung `contacts.profile_field_versions` (theo dõi phiên bản từng trường tùy chỉnh để chống ghi đè
--    chỉnh sửa phát sinh sau merge ở `F-01` mà không làm bẩn `contacts.profile`) và
--    `truong_khach.da_phan_loai_pii` (cơ chế bảo vệ bảo thủ cho trường tùy chỉnh cũ chưa phân loại ở `F-09`).
-- 3. Làm sạch và tính lại các liên kết `contact_erp_links` có `link_source = 'historical_backfill'`:
--    - Tuyệt đối không gắn liên kết `active` vào contact `merged` hoặc `deleted`.
--    - Chỉ giải tham chiếu về contact `active` khi có chuỗi `contact_merges` đang `active` rõ ràng, không vòng lặp.
--    - Kiểm tra xung đột chéo giữa CẢ BA nguồn (`orders`, `contacts.profile`, `contact_erp_links` hiện có);
--      mọi trường hợp mơ hồ hoặc mồ côi giữ lại cho đối soát, không tự suy đoán.
--    - Đồng bộ `contacts.profile->>'erp_customer_id'` theo đúng dòng `is_primary = TRUE` đang `active`.

-- ============================================================================
-- 1. Đồng bộ chuẩn hóa SĐT giữa Python và SQL trên `contacts` & `contact_addresses`
-- ============================================================================

CREATE OR REPLACE FUNCTION cskh_chuan_hoa_sdt_vn(p_raw TEXT)
RETURNS TEXT
LANGUAGE plpgsql
IMMUTABLE
AS $$
DECLARE
    v_digits TEXT;
BEGIN
    IF p_raw IS NULL
       OR btrim(p_raw) = ''
       OR position('*' IN p_raw) > 0
       OR position('[đã ẩn danh' IN lower(p_raw)) > 0 THEN
        RETURN NULL;
    END IF;

    v_digits := regexp_replace(p_raw, '\D', '', 'g');
    IF v_digits ~ '^84[0-9]{8,10}$' THEN
        RETURN '0' || substring(v_digits FROM 3);
    ELSIF length(v_digits) BETWEEN 9 AND 15 THEN
        RETURN v_digits;
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION cskh_sync_contacts_phone_normalized()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.phone_normalized := cskh_chuan_hoa_sdt_vn(NEW.phone);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_cskh_contacts_phone_normalized ON contacts;
CREATE TRIGGER trg_cskh_contacts_phone_normalized
    BEFORE INSERT OR UPDATE OF phone ON contacts
    FOR EACH ROW
    EXECUTE FUNCTION cskh_sync_contacts_phone_normalized();

CREATE OR REPLACE FUNCTION cskh_sync_contact_addresses_phone_normalized()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.receiver_phone_normalized := cskh_chuan_hoa_sdt_vn(NEW.receiver_phone);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_cskh_contact_addresses_phone_normalized ON contact_addresses;
CREATE TRIGGER trg_cskh_contact_addresses_phone_normalized
    BEFORE INSERT OR UPDATE OF receiver_phone ON contact_addresses
    FOR EACH ROW
    EXECUTE FUNCTION cskh_sync_contact_addresses_phone_normalized();

UPDATE contacts
SET phone_normalized = cskh_chuan_hoa_sdt_vn(phone)
WHERE phone_normalized IS DISTINCT FROM cskh_chuan_hoa_sdt_vn(phone);

UPDATE contact_addresses
SET receiver_phone_normalized = cskh_chuan_hoa_sdt_vn(receiver_phone)
WHERE receiver_phone_normalized IS DISTINCT FROM cskh_chuan_hoa_sdt_vn(receiver_phone);

-- ============================================================================
-- 2. Theo dõi phiên bản trường tùy chỉnh (F-01) & Phân loại bảo thủ PII (F-09)
-- ============================================================================

ALTER TABLE contacts
    ADD COLUMN IF NOT EXISTS profile_field_versions JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE truong_khach
    ADD COLUMN IF NOT EXISTS da_phan_loai_pii BOOLEAN NOT NULL DEFAULT FALSE;

-- Tự động khóa cờ PII cho các trường tùy chỉnh cũ có mã hoặc nhãn mang dấu hiệu dữ liệu cá nhân / nhạy cảm;
-- các trường cũ còn lại giữ `da_phan_loai_pii = FALSE` để tầng đọc che bảo thủ cho tới khi quản trị phân loại rõ.
UPDATE truong_khach
SET la_du_lieu_ca_nhan = TRUE,
    da_phan_loai_pii = TRUE
WHERE la_du_lieu_ca_nhan = TRUE
   OR ma ~* '(^|_)(sdt|so_dien_thoai|dien_thoai|phone|mobile|tel|zalo|email|mail|dia_chi|address|so_nha|cccd|cmnd|ho_chieu|passport|ngay_sinh|nam_sinh|sinh_nhat|dob|birthday|stk|tai_khoan|ngan_hang|mst|ma_so_thue|benh|di_ung|suc_khoe|nguoi_nhan|nguoi_than)($|_)'
   OR lower(nhan) ~ '(số điện thoại|điện thoại|sđt|email|địa chỉ|số nhà|cccd|cmnd|căn cước|hộ chiếu|ngày sinh|sinh nhật|tài khoản ngân hàng|mã số thuế|bệnh lý|dị ứng|sức khỏe|sức khoẻ|người thân|người nhận)';

-- ============================================================================
-- 3. Chuẩn hóa các dòng `contacts.profile` bị mã hóa kép JSON string/array cũ &
--    Hiệu chỉnh backfill `contact_erp_links` với xác thực lineage & xung đột chéo (F-03)
-- ============================================================================

CREATE OR REPLACE FUNCTION cskh_chuan_hoa_jsonb_object(p_val JSONB)
RETURNS JSONB
LANGUAGE plpgsql
IMMUTABLE
AS $$
DECLARE
    v_out JSONB := '{}'::jsonb;
    v_elem JSONB;
    v_parsed JSONB;
BEGIN
    IF p_val IS NULL THEN
        RETURN '{}'::jsonb;
    ELSIF jsonb_typeof(p_val) = 'object' THEN
        RETURN p_val;
    ELSIF jsonb_typeof(p_val) = 'string' THEN
        BEGIN
            v_parsed := (p_val #>> '{}')::jsonb;
            IF jsonb_typeof(v_parsed) = 'object' THEN
                RETURN v_parsed;
            END IF;
        EXCEPTION WHEN OTHERS THEN
            RETURN '{}'::jsonb;
        END;
        RETURN '{}'::jsonb;
    ELSIF jsonb_typeof(p_val) = 'array' THEN
        FOR v_elem IN SELECT value FROM jsonb_array_elements(p_val) LOOP
            IF jsonb_typeof(v_elem) = 'object' THEN
                v_out := v_out || v_elem;
            ELSIF jsonb_typeof(v_elem) = 'string' THEN
                BEGIN
                    v_parsed := (v_elem #>> '{}')::jsonb;
                    IF jsonb_typeof(v_parsed) = 'object' THEN
                        v_out := v_out || v_parsed;
                    END IF;
                EXCEPTION WHEN OTHERS THEN
                    NULL;
                END;
            END IF;
        END LOOP;
        RETURN v_out;
    END IF;
    RETURN '{}'::jsonb;
END;
$$;

UPDATE contacts
SET profile = cskh_chuan_hoa_jsonb_object(profile)
WHERE profile IS NULL OR jsonb_typeof(profile) <> 'object';

-- Xóa riêng các dòng dẫn xuất tự động `historical_backfill` của 0076 để tính lại theo quy tắc chặt
-- (bảo toàn 100% các liên kết runtime `jit_order_confirm`, `customer_override`, `contact_merge`, `manual_reconcile`).
DELETE FROM contact_erp_links
WHERE link_source = 'historical_backfill';

WITH RECURSIVE merge_lineage AS (
    -- Hồ sơ đang active tự ánh xạ về chính mình
    SELECT
        c.id AS raw_cid,
        c.id AS active_cid,
        NULL::uuid AS first_merge_id,
        0 AS depth
    FROM contacts c
    WHERE c.status = 'active'

    UNION ALL

    -- Chỉ lần ngược một bước gộp khi `c_src.status = 'merged'`, `c_src.merged_into = ml.raw_cid`
    -- VÀ có bản ghi `contact_merges` đang `active` chứng thực mối gộp đó (chống gộp mồ côi / đứt gãy).
    SELECT
        c_src.id AS raw_cid,
        ml.active_cid,
        cm.id AS first_merge_id,
        ml.depth + 1 AS depth
    FROM contacts c_src
    JOIN merge_lineage ml ON c_src.merged_into = ml.raw_cid
    JOIN LATERAL (
        SELECT m.id
        FROM contact_merges m
        WHERE m.source_contact_id = c_src.id
          AND m.target_contact_id = c_src.merged_into
          AND m.status = 'active'
        ORDER BY m.created_at DESC
        LIMIT 1
    ) cm ON TRUE
    WHERE c_src.status = 'merged'
      AND ml.depth < 10
),
resolved_lineage AS (
    SELECT
        raw_cid,
        (ARRAY_AGG(active_cid ORDER BY depth ASC))[1] AS resolved_cid,
        (ARRAY_AGG(first_merge_id ORDER BY depth ASC))[1] AS direct_merge_id,
        COUNT(DISTINCT active_cid) = 1 AS is_unique_lineage
    FROM merge_lineage
    GROUP BY raw_cid
),
raw_erp_refs AS (
    -- Nguồn 1: Bảng `orders` (kể cả đơn mồ côi `cid IS NULL` để phát hiện xung đột, không tự đoán)
    SELECT
        COALESCE(o.contact_id, cv.contact_id) AS raw_cid,
        btrim(o.erp_customer_id) AS erp_cid,
        o.id AS order_id,
        o.created_at AS seen_at,
        1 AS source_priority
    FROM orders o
    LEFT JOIN conversations cv ON cv.id = o.conversation_id
    WHERE o.erp_customer_id IS NOT NULL
      AND btrim(o.erp_customer_id) <> ''

    UNION ALL

    -- Nguồn 2: `contacts.profile->>'erp_customer_id'` trên mọi contact (kể cả merged/deleted để bắt xung đột!)
    SELECT
        c.id AS raw_cid,
        btrim(c.profile->>'erp_customer_id') AS erp_cid,
        NULL::uuid AS order_id,
        c.updated_at AS seen_at,
        2 AS source_priority
    FROM contacts c
    WHERE c.profile ? 'erp_customer_id'
      AND btrim(COALESCE(c.profile->>'erp_customer_id', '')) <> ''

    UNION ALL

    -- Nguồn 3: Các liên kết runtime đã có trong `contact_erp_links`
    SELECT
        el.contact_id AS raw_cid,
        btrim(el.erp_customer_id) AS erp_cid,
        el.first_order_id AS order_id,
        el.created_at AS seen_at,
        0 AS source_priority
    FROM contact_erp_links el
    WHERE el.status = 'active'
),
evaluated_refs AS (
    SELECT
        rr.raw_cid,
        rr.erp_cid,
        rr.order_id,
        rr.seen_at,
        rr.source_priority,
        CASE
            WHEN rr.raw_cid IS NOT NULL AND rl.is_unique_lineage THEN rl.resolved_cid
            ELSE NULL
        END AS resolved_cid,
        rl.direct_merge_id,
        (rr.raw_cid IS NULL OR rl.resolved_cid IS NULL OR NOT COALESCE(rl.is_unique_lineage, FALSE)) AS has_invalid_owner
    FROM raw_erp_refs rr
    LEFT JOIN resolved_lineage rl ON rl.raw_cid = rr.raw_cid
),
unambiguous_erp AS (
    -- Chỉ backfill khi TOÀN BỘ tham chiếu của `erp_cid` đều giải về ĐÚNG 1 hồ sơ `active` duy nhất và 0 tham chiếu mồ côi/deleted/đứt lineage
    SELECT erp_cid
    FROM evaluated_refs
    GROUP BY erp_cid
    HAVING NOT BOOL_OR(has_invalid_owner)
       AND COUNT(DISTINCT resolved_cid) = 1
),
grouped_valid AS (
    SELECT
        er.resolved_cid AS cid,
        er.erp_cid,
        (ARRAY_AGG(er.raw_cid ORDER BY er.source_priority ASC, er.seen_at ASC NULLS LAST))[1] AS origin_cid,
        (ARRAY_AGG(er.direct_merge_id ORDER BY er.source_priority ASC, er.seen_at ASC NULLS LAST) FILTER (WHERE er.direct_merge_id IS NOT NULL))[1] AS merge_id,
        (ARRAY_AGG(er.order_id ORDER BY er.seen_at ASC NULLS LAST) FILTER (WHERE er.order_id IS NOT NULL))[1] AS first_order_id,
        MIN(er.seen_at) AS first_seen_at,
        MIN(er.source_priority) AS best_priority
    FROM evaluated_refs er
    JOIN unambiguous_erp ue ON ue.erp_cid = er.erp_cid
    GROUP BY er.resolved_cid, er.erp_cid
),
ranked_for_insert AS (
    SELECT
        gv.cid,
        gv.erp_cid,
        gv.origin_cid,
        gv.merge_id,
        gv.first_order_id,
        gv.first_seen_at,
        ROW_NUMBER() OVER (
            PARTITION BY gv.cid
            ORDER BY
                -- Ưu tiên mã ERP có đơn hàng xác thực và khớp cache hiện tại trên hồ sơ active, sau đó theo đơn sớm nhất
                (CASE WHEN gv.best_priority <= 1 AND btrim(COALESCE(c_act.profile->>'erp_customer_id', '')) = gv.erp_cid THEN 0 ELSE 1 END) ASC,
                gv.best_priority ASC,
                gv.first_seen_at ASC NULLS LAST,
                gv.erp_cid ASC
        ) AS rn,
        EXISTS (
            SELECT 1 FROM contact_erp_links existing_primary
            WHERE existing_primary.contact_id = gv.cid
              AND existing_primary.status = 'active'
              AND existing_primary.is_primary = TRUE
        ) AS already_has_primary
    FROM grouped_valid gv
    JOIN contacts c_act ON c_act.id = gv.cid AND c_act.status = 'active'
    WHERE NOT EXISTS (
        SELECT 1 FROM contact_erp_links existing_erp
        WHERE existing_erp.erp_customer_id = gv.erp_cid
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
    source_merge_id,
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
    r.origin_cid,
    'historical_backfill',
    CASE WHEN r.origin_cid <> r.cid THEN r.merge_id ELSE NULL END,
    r.first_order_id,
    jsonb_build_object(
        'backfilled_by', '0077_customer_360_hardening_erp_links_va_dia_chi',
        'resolved_from_merged', (r.origin_cid <> r.cid)
    ),
    COALESCE(r.first_seen_at, now()),
    now()
FROM ranked_for_insert r
ON CONFLICT (contact_id, erp_customer_id) DO NOTHING;

-- Đồng bộ projection `contacts.profile->>'erp_customer_id'` trên các hồ sơ active theo đúng liên kết `is_primary = TRUE`
UPDATE contacts c
SET profile = cskh_chuan_hoa_jsonb_object(c.profile) || jsonb_build_object('erp_customer_id', el.erp_customer_id)
FROM contact_erp_links el
WHERE el.contact_id = c.id
  AND c.status = 'active'
  AND el.status = 'active'
  AND el.is_primary = TRUE
  AND COALESCE(cskh_chuan_hoa_jsonb_object(c.profile)->>'erp_customer_id', '') IS DISTINCT FROM el.erp_customer_id;

-- 0078_customer_360_ai_memory_va_merge_sync.sql
-- WP-CM-04 Phase 2: Trí nhớ AI xuyên kênh theo `contact_id` (`KH-26`, `CR-KN05.2-12c`),
-- danh sách chặn khôi phục mẩu đã xóa (`ghi_nho_da_xoa`) và trạng thái đồng bộ hạn mức voucher
-- ngoài giao dịch PostgreSQL cho `contact_merges` (`PG0-03`, `INV-05`).
-- Hoàn toàn idempotent, không phá hủy dữ liệu cũ, không tự gán `contact_id` cho bản ghi mơ hồ.

-- 1. Mở rộng `ho_so_khach` neo theo `contacts(id)` và lưu tombstone mẩu bị nhân viên xóa
ALTER TABLE ho_so_khach
    ADD COLUMN IF NOT EXISTS contact_id UUID REFERENCES contacts(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS ghi_nho_da_xoa JSONB NOT NULL DEFAULT '[]'::jsonb;

UPDATE ho_so_khach
SET ghi_nho = '[]'::jsonb
WHERE ghi_nho IS NULL OR jsonb_typeof(ghi_nho) <> 'array';

UPDATE ho_so_khach
SET ghi_nho_da_xoa = '[]'::jsonb
WHERE ghi_nho_da_xoa IS NULL OR jsonb_typeof(ghi_nho_da_xoa) <> 'array';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_ho_so_khach_ghi_nho_da_xoa_array'
          AND conrelid = 'ho_so_khach'::regclass
    ) THEN
        ALTER TABLE ho_so_khach
            ADD CONSTRAINT chk_ho_so_khach_ghi_nho_da_xoa_array
            CHECK (jsonb_typeof(ghi_nho_da_xoa) = 'array');
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_ho_so_khach_contact_id
    ON ho_so_khach (contact_id)
    WHERE contact_id IS NOT NULL;

-- 2. Backfill bảo thủ `ho_so_khach.contact_id`:
--    - Loại trừ hoàn toàn `phong_thu`, hội thoại nhóm (`nhom:...`, `thread_type = 1`) và danh tính đã ẩn danh (`an-danh:...`).
--    - Lần theo chuỗi `contacts.merged_into` tối đa 16 bước có chống chu trình tới đúng 1 hồ sơ `active`.
--    - Chỉ gán `contact_id` khi `(customer_ref, channel)` ánh xạ ĐƠN TRỊ (`COUNT(DISTINCT resolved_cid) = 1`);
--      mọi trường hợp mơ hồ (`0` hoặc `>= 2` hồ sơ active) giữ nguyên `contact_id IS NULL`.
WITH RECURSIVE contact_lineage AS (
    SELECT
        c.id AS start_cid,
        c.id AS cur_cid,
        c.merged_into AS next_cid,
        c.status AS cur_status,
        ARRAY[c.id] AS path,
        0 AS depth
    FROM contacts c
    WHERE c.status <> 'deleted'

    UNION ALL

    SELECT
        cl.start_cid,
        parent.id AS cur_cid,
        parent.merged_into AS next_cid,
        parent.status AS cur_status,
        cl.path || parent.id,
        cl.depth + 1
    FROM contact_lineage cl
    JOIN contacts parent ON parent.id = cl.next_cid
    WHERE cl.cur_status = 'merged'
      AND cl.next_cid IS NOT NULL
      AND NOT (parent.id = ANY(cl.path))
      AND cl.depth < 16
      AND parent.status <> 'deleted'
),
resolved_contacts AS (
    SELECT
        start_cid,
        (ARRAY_AGG(cur_cid) FILTER (WHERE cur_status = 'active'))[1] AS resolved_cid
    FROM contact_lineage
    GROUP BY start_cid
    HAVING COUNT(DISTINCT cur_cid) FILTER (WHERE cur_status = 'active') = 1
),
active_clean_contacts AS (
    SELECT rc.start_cid, rc.resolved_cid
    FROM resolved_contacts rc
    JOIN contacts c_act ON c_act.id = rc.resolved_cid
    WHERE c_act.status = 'active'
      AND COALESCE(c_act.display_name, '') NOT LIKE 'Nhóm %'
      AND NOT EXISTS (
          SELECT 1
          FROM contact_points cp_g
          WHERE cp_g.contact_id = c_act.id
            AND cp_g.external_user_id LIKE 'nhom:%'
      )
      AND (
          EXISTS (
              SELECT 1
              FROM contact_points cp_real
              JOIN channel_accounts ca_real ON ca_real.id = cp_real.channel_account_id
              WHERE cp_real.contact_id = c_act.id
                AND lower(btrim(COALESCE(ca_real.channel, ''))) <> 'phong_thu'
          )
          OR EXISTS (
              SELECT 1
              FROM conversations cv_real
              LEFT JOIN channel_accounts ca_cv ON ca_cv.id = cv_real.account_id
              WHERE cv_real.contact_id = c_act.id
                AND lower(btrim(COALESCE(cv_real.channel, ''))) <> 'phong_thu'
                AND lower(btrim(COALESCE(cv_real.nen_tang, ''))) <> 'phong_thu'
                AND lower(btrim(COALESCE(ca_cv.channel, ''))) <> 'phong_thu'
          )
      )
),
memory_candidates AS (
    -- Nguồn 1: Hội thoại 1-1 gắn `contact_id`
    SELECT
        h.id AS ho_so_id,
        acc.resolved_cid,
        acc.start_cid AS origin_cid
    FROM ho_so_khach h
    JOIN conversations cv
      ON cv.customer_ref = h.customer_ref
     AND COALESCE(cv.thread_type, 0) <> 1
     AND COALESCE(cv.customer_ref, '') NOT LIKE 'nhom:%'
     AND COALESCE(cv.external_id, '') NOT LIKE 'nhom:%'
    LEFT JOIN channel_accounts ca ON ca.id = cv.account_id
    JOIN active_clean_contacts acc ON acc.start_cid = cv.contact_id
    WHERE h.contact_id IS NULL
      AND lower(btrim(COALESCE(h.channel, ''))) <> 'phong_thu'
      AND COALESCE(h.customer_ref, '') NOT LIKE 'nhom:%'
      AND COALESCE(h.customer_ref, '') NOT LIKE 'an-danh:%'
      AND lower(btrim(COALESCE(cv.channel, ''))) <> 'phong_thu'
      AND lower(btrim(COALESCE(cv.nen_tang, ''))) <> 'phong_thu'
      AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
      AND (
          lower(btrim(COALESCE(cv.channel, ''))) = lower(btrim(h.channel))
          OR lower(btrim(COALESCE(ca.channel, ''))) = lower(btrim(h.channel))
          OR lower(btrim(COALESCE(cv.nen_tang, ''))) = lower(btrim(h.channel))
      )

    UNION

    -- Nguồn 2: Điểm tiếp xúc `contact_points` không phải nhóm / phòng thử
    SELECT
        h.id AS ho_so_id,
        acc.resolved_cid,
        acc.start_cid AS origin_cid
    FROM ho_so_khach h
    JOIN contact_points cp
      ON cp.external_user_id = h.customer_ref
     AND COALESCE(cp.external_user_id, '') NOT LIKE 'nhom:%'
     AND COALESCE(cp.external_user_id, '') NOT LIKE 'an-danh:%'
    JOIN channel_accounts ca ON ca.id = cp.channel_account_id
    JOIN active_clean_contacts acc ON acc.start_cid = cp.contact_id
    WHERE h.contact_id IS NULL
      AND lower(btrim(COALESCE(h.channel, ''))) <> 'phong_thu'
      AND COALESCE(h.customer_ref, '') NOT LIKE 'nhom:%'
      AND COALESCE(h.customer_ref, '') NOT LIKE 'an-danh:%'
      AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
      AND (
          lower(btrim(COALESCE(ca.channel, ''))) = lower(btrim(h.channel))
          OR lower(btrim(COALESCE(cp.metadata->>'channel', ''))) = lower(btrim(h.channel))
      )
),
unambiguous_matches AS (
    SELECT
        mc.ho_so_id,
        (ARRAY_AGG(DISTINCT mc.resolved_cid))[1] AS resolved_cid
    FROM memory_candidates mc
    GROUP BY mc.ho_so_id
    HAVING COUNT(DISTINCT mc.resolved_cid) = 1
)
UPDATE ho_so_khach h
SET contact_id = um.resolved_cid
FROM unambiguous_matches um
WHERE h.id = um.ho_so_id
  AND h.contact_id IS NULL;

-- 3. Chuẩn hóa metadata định danh từng mẩu `ghi_nho` hiện có (`id`, `origin_channel`, `origin_customer_ref`, `origin_contact_id`)
--    Giữ nguyên 100% các trường đã tồn tại trên từng phần tử nhờ phép nối `defaults || elem`.
UPDATE ho_so_khach h
SET ghi_nho = COALESCE(
    (
        SELECT jsonb_agg(
            CASE
                WHEN jsonb_typeof(elem) = 'object' THEN
                    (
                        jsonb_build_object(
                            'id',
                            'mem_' || substr(
                                md5(
                                    h.id::text
                                    || '|'
                                    || lower(btrim(COALESCE(elem->>'noi_dung', '')))
                                    || '|'
                                    || ord::text
                                ),
                                1,
                                16
                            ),
                            'nhan_vien_xac_nhan',
                            COALESCE((elem->>'nguon') = 'nhan_vien', FALSE),
                            'origin_channel',
                            h.channel,
                            'origin_customer_ref',
                            h.customer_ref
                        )
                        || CASE
                            WHEN h.contact_id IS NOT NULL
                                THEN jsonb_build_object('origin_contact_id', h.contact_id::text)
                            ELSE '{}'::jsonb
                        END
                    ) || elem
                ELSE elem
            END
            ORDER BY ord
        )
        FROM jsonb_array_elements(h.ghi_nho) WITH ORDINALITY AS arr(elem, ord)
    ),
    '[]'::jsonb
)
WHERE jsonb_typeof(h.ghi_nho) = 'array'
  AND jsonb_array_length(h.ghi_nho) > 0
  AND EXISTS (
      SELECT 1
      FROM jsonb_array_elements(h.ghi_nho) AS e(elem)
      WHERE jsonb_typeof(e.elem) = 'object'
        AND (
            NOT (e.elem ? 'id')
            OR NOT (e.elem ? 'origin_channel')
            OR (h.contact_id IS NOT NULL AND NOT (e.elem ? 'origin_contact_id'))
        )
  );

-- 4. Trạng thái đồng bộ sổ cái voucher ERPNext ngoài giao dịch PostgreSQL trên `contact_merges` (`PG0-03`)
ALTER TABLE contact_merges
    ADD COLUMN IF NOT EXISTS voucher_sync_status TEXT NOT NULL DEFAULT 'not_required',
    ADD COLUMN IF NOT EXISTS voucher_sync_error TEXT,
    ADD COLUMN IF NOT EXISTS voucher_synced_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_contact_merges_voucher_sync_status'
          AND conrelid = 'contact_merges'::regclass
    ) THEN
        ALTER TABLE contact_merges
            ADD CONSTRAINT chk_contact_merges_voucher_sync_status
            CHECK (voucher_sync_status IN ('not_required', 'pending', 'synced', 'failed'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_contact_merges_voucher_sync_pending
    ON contact_merges (target_contact_id, source_contact_id)
    WHERE voucher_sync_status IN ('pending', 'failed');

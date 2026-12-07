-- BA-AI-01 / BA-AI-02: nguồn tri thức Google và metadata INT-01.
--
-- TÁCH NGUỒN GỐC KHỎI DỮ LIỆU RAG (BA-AI-02)
-- Tài liệu GỐC nằm ở Google (Docs / Sheets / thư mục Drive). Postgres chỉ
-- giữ con trỏ (`external_source_uri`, `source_ref`, `source_version`) cùng
-- phần ĐÃ XỬ LÝ cho RAG (phiên bản, đoạn, vector). Muốn sửa nội dung thì
-- sửa ở Google; API từ chối sửa Draft của tài liệu đồng bộ.
--
-- METADATA INT-01 ĐẶT Ở CẤP TÀI LIỆU, không phải cấp đoạn: bộ truy xuất
-- vốn JOIN `documents` cho mọi đoạn, nên lọc ở đó là đủ — chép xuống từng
-- đoạn là thêm một chỗ để hai bản lệch nhau.
--
-- `indexing_status` của hợp đồng KHÔNG là cột riêng: nó suy ra từ
-- `document_versions.status` + `index_status` (xem `rag.trang_thai_lap_chi_muc`).
-- Thêm cột thứ ba nói cùng một điều là mời hai cột cãi nhau.

CREATE TABLE IF NOT EXISTS nguon_tri_thuc (
    id               UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    -- NULL = kho dùng chung, cùng quy ước với documents.account_id.
    account_id       UUID REFERENCES channel_accounts(id) ON DELETE RESTRICT,
    ten              TEXT        NOT NULL CHECK (length(btrim(ten)) > 0),
    loai             TEXT        NOT NULL
        CHECK (loai IN ('google_docs', 'google_sheets', 'google_drive')),
    -- id tệp (Docs/Sheets) hoặc id thư mục (Drive) phía Google.
    ma_ngoai         TEXT        NOT NULL CHECK (ma_ngoai ~ '^[A-Za-z0-9_-]{10,200}$'),
    url_goc          TEXT,
    -- Vùng ô cho Sheets (vd 'Tư vấn!A1:H500'); trống = mọi trang tính.
    pham_vi_sheet    TEXT,
    che_do_xuat_ban  TEXT        NOT NULL DEFAULT 'can_duyet'
        CHECK (che_do_xuat_ban IN ('tu_dong', 'can_duyet')),
    audience_scope   TEXT        NOT NULL DEFAULT 'customer_public'
        CHECK (audience_scope IN ('customer_public', 'internal_only')),
    item_codes       TEXT[]      NOT NULL DEFAULT '{}',
    effective_from   TIMESTAMPTZ,
    effective_to     TIMESTAMPTZ,
    bat              BOOLEAN     NOT NULL DEFAULT true,
    chu_ky_phut      INT         NOT NULL DEFAULT 60
        CHECK (chu_ky_phut BETWEEN 5 AND 10080),
    trang_thai       TEXT        NOT NULL DEFAULT 'chua_dong_bo'
        CHECK (trang_thai IN ('chua_dong_bo', 'dang_dong_bo', 'ok', 'canh_bao', 'loi')),
    loi_cuoi         TEXT,
    ket_qua_cuoi     JSONB       NOT NULL DEFAULT '{}',
    dong_bo_luc      TIMESTAMPTZ,
    dong_bo_xong_luc TIMESTAMPTZ,
    tao_boi          TEXT,
    tao_luc          TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to > effective_from)
);

-- Một tệp Google chỉ là MỘT nguồn trong một kho: hai nguồn trỏ cùng tệp sẽ
-- đua nhau tạo phiên bản cho cùng tài liệu.
CREATE UNIQUE INDEX IF NOT EXISTS idx_nguon_tri_thuc_duy_nhat
    ON nguon_tri_thuc (
        coalesce(account_id, '00000000-0000-0000-0000-000000000000'::uuid),
        loai, ma_ngoai
    );
CREATE INDEX IF NOT EXISTS idx_nguon_tri_thuc_den_han
    ON nguon_tri_thuc (bat, dong_bo_luc);

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'nhap_tay',
    ADD COLUMN IF NOT EXISTS source_ref TEXT,
    ADD COLUMN IF NOT EXISTS external_source_uri TEXT,
    ADD COLUMN IF NOT EXISTS nguon_tri_thuc_id UUID
        REFERENCES nguon_tri_thuc(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS audience_scope TEXT NOT NULL DEFAULT 'customer_public',
    ADD COLUMN IF NOT EXISTS item_codes TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS effective_from TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS effective_to TIMESTAMPTZ,
    -- Vì sao bị lưu trữ. 'nguon_mat' = tệp gốc bị xoá/thu hồi quyền: đồng bộ
    -- được phép đưa nó trở lại khi tệp quay về. NULL = người lưu trữ tay:
    -- đồng bộ KHÔNG được tự hồi sinh.
    ADD COLUMN IF NOT EXISTS luu_tru_ly_do TEXT;

ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_source_type_check;
ALTER TABLE documents ADD CONSTRAINT documents_source_type_check
    CHECK (source_type IN (
        'nhap_tay', 'goi_ky_nang', 'google_docs', 'google_sheets',
        'google_drive', 'erpnext'
    ));
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_audience_scope_check;
ALTER TABLE documents ADD CONSTRAINT documents_audience_scope_check
    CHECK (audience_scope IN ('customer_public', 'internal_only'));
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_hieu_luc_check;
ALTER TABLE documents ADD CONSTRAINT documents_hieu_luc_check
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to > effective_from);

-- Tài liệu của gói kỹ năng mang nguồn 'goi:<ten>:<slug>' từ trước.
UPDATE documents SET source_type = 'goi_ky_nang'
WHERE source LIKE 'goi:%' AND source_type = 'nhap_tay';

ALTER TABLE document_versions
    ADD COLUMN IF NOT EXISTS content_hash TEXT,
    ADD COLUMN IF NOT EXISTS source_version TEXT,
    ADD COLUMN IF NOT EXISTS superseded_at TIMESTAMPTZ;

UPDATE document_versions SET superseded_at = updated_at
WHERE status = 'superseded' AND superseded_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_documents_nguon_tri_thuc
    ON documents (nguon_tri_thuc_id, source_ref)
    WHERE nguon_tri_thuc_id IS NOT NULL;

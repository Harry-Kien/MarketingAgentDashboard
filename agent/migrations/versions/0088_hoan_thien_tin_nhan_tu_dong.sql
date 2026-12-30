-- HOÀN THIỆN TIN NHẮN TỰ ĐỘNG (BA-AI-06)
--
-- Bổ sung đối tượng nhận, tần suất gửi và khung thời gian tùy chỉnh (hỗ trợ
-- khung giờ qua nửa đêm) cho `tin_tu_dong`.
--
-- Bảo toàn toàn bộ dữ liệu `tin_tu_dong` hiện có, giữ tương thích khi chạy lại
-- migration lịch sử `0078`, giữ cột `tra_loi_thay_ai` (đặt về false do đã bỏ
-- tùy chọn Trả lời thay AI) và KHÔNG xóa hay chỉnh sửa bảng lịch sử
-- `quy_tac_tu_dong`, `quy_tac_lan_chay`.

ALTER TABLE tin_tu_dong
    ADD COLUMN IF NOT EXISTS doi_tuong TEXT NOT NULL DEFAULT 'tat_ca',
    ADD COLUMN IF NOT EXISTS tan_suat TEXT,
    ADD COLUMN IF NOT EXISTS gio_bat_dau TEXT,
    ADD COLUMN IF NOT EXISTS gio_ket_thuc TEXT,
    ADD COLUMN IF NOT EXISTS ngay_trong_tuan SMALLINT[] NOT NULL DEFAULT '{}';

-- Điền tần suất mặc định theo đúng nghiệp vụ hiện hành cho các dòng đã tồn tại.
UPDATE tin_tu_dong
SET tan_suat = CASE loai
    WHEN 'chao_mung' THEN 'mot_lan_khach'
    WHEN 'ngoai_gio' THEN 'moi_dot_nghi'
    WHEN 'vang_mat'  THEN 'moi_luot_cho'
    ELSE 'mot_lan_24h'
END
WHERE tan_suat IS NULL;

-- Chuẩn hóa `khung_gio` của dòng cũ khớp với quy tắc theo loại mới:
-- migration 0078 từng lưu 'moi_luc' cho ngoai_gio / vang_mat dù mã chạy khóa cứng.
UPDATE tin_tu_dong
SET khung_gio = 'ngoai_gio'
WHERE loai = 'ngoai_gio' AND khung_gio NOT IN ('ngoai_gio', 'tuy_chinh');

UPDATE tin_tu_dong
SET khung_gio = 'trong_gio'
WHERE loai = 'vang_mat' AND khung_gio NOT IN ('trong_gio', 'tuy_chinh');

-- Loại bỏ tùy chọn Trả lời thay AI trên các dòng cũ (giữ cột để tương thích lược đồ).
UPDATE tin_tu_dong
SET tra_loi_thay_ai = false
WHERE tra_loi_thay_ai IS TRUE;

ALTER TABLE tin_tu_dong
    ALTER COLUMN tan_suat SET DEFAULT 'mot_lan_24h',
    ALTER COLUMN tan_suat SET NOT NULL;

-- Thay CHECK cũ của `khung_gio` (chưa có 'tuy_chinh') và gắn CHECK miền giá trị.
-- Các ràng buộc chéo giữa `loai` với `doi_tuong` / `khung_gio` / `tan_suat` được
-- chặn chặt ở `tin_tu_dong.chuan_hoa` (HTTP 422) để không làm vỡ khối tái chạy
-- idempotent của migration lịch sử 0078.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'tin_tu_dong'::regclass
          AND contype = 'c'
          AND (
              conname IN (
                  'ck_tin_tu_dong_khung_gio',
                  'ck_tin_tu_dong_doi_tuong',
                  'ck_tin_tu_dong_tan_suat',
                  'ck_tin_tu_dong_loai_khung',
                  'ck_tin_tu_dong_tuy_chinh'
              )
              OR pg_get_constraintdef(oid) LIKE '%khung_gio%'
          )
    LOOP
        EXECUTE format('ALTER TABLE tin_tu_dong DROP CONSTRAINT %I', r.conname);
    END LOOP;

    ALTER TABLE tin_tu_dong
        ADD CONSTRAINT ck_tin_tu_dong_khung_gio
            CHECK (khung_gio IN ('moi_luc', 'trong_gio', 'ngoai_gio', 'tuy_chinh')),
        ADD CONSTRAINT ck_tin_tu_dong_doi_tuong
            CHECK (doi_tuong IN ('tat_ca', 'khach_moi', 'khach_cu')),
        ADD CONSTRAINT ck_tin_tu_dong_tan_suat
            CHECK (
                tan_suat IN (
                    'mot_lan_khach',
                    'mot_lan_hoi_thoai',
                    'mot_lan_24h',
                    'moi_dot_nghi',
                    'moi_luot_cho'
                )
            ),
        ADD CONSTRAINT ck_tin_tu_dong_tuy_chinh
            CHECK (
                khung_gio <> 'tuy_chinh'
                OR (
                    gio_bat_dau ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
                    AND gio_ket_thuc ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
                    AND gio_bat_dau <> gio_ket_thuc
                    AND cardinality(ngay_trong_tuan) > 0
                    AND ngay_trong_tuan <@ ARRAY[0, 1, 2, 3, 4, 5, 6]::smallint[]
                )
            );
END $$;

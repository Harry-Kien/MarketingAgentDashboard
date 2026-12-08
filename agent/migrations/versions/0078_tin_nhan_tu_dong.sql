-- TIN NHẮN TỰ ĐỘNG (BA-AI-06) — tách việc NÓI VỚI KHÁCH khỏi quy tắc KHI–NẾU–THÌ.
--
-- VÌ SAO TÁCH
-- -----------
-- Quy tắc tự động (0033, 0060) vừa gắn nhãn / tạo việc / chuyển người, vừa
-- GỬI MẪU cho khách — chạy trước AI, nên một tin khách có thể nhận câu mẫu
-- của quy tắc VÀ câu trả lời của AI (bật «cho AI trả lời thêm»), và người
-- vận hành phải tự ghép điều kiện để ra "chào khách mới", "báo ngoài giờ".
-- Quyết định của chủ dự án ("Tin tự động mới, giữ quy tắc"):
--   * màn "Tin nhắn tự động" với bốn loại cố định: chào mừng, ngoài giờ,
--     vắng mặt (nhân viên chưa phản hồi sau X phút), từ khoá → câu trả lời;
--     thứ tự ưu tiên và luật nhường AI / nhân viên nằm trong MÃ
--     (agent/omnichannel/tin_tu_dong.py), không phải trong cấu hình;
--   * quy tắc cũ KHÔNG còn gửi tin — chỉ gắn nhãn, tạo việc, chuyển người.
--
-- Nội dung được CHÉP vào `tin_tu_dong.noi_dung`, không trỏ tới mã tắt của
-- mẫu trả lời nhanh: đổi mã hay xoá mẫu "/" (việc thường ngày của nhân viên)
-- không được lặng lẽ làm hỏng một tin máy đang gửi cho khách.

CREATE TABLE IF NOT EXISTS tin_tu_dong (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    loai            TEXT        NOT NULL CHECK (loai IN ('chao_mung', 'ngoai_gio', 'vang_mat', 'tu_khoa')),
    ten             TEXT        NOT NULL CHECK (char_length(btrim(ten)) BETWEEN 1 AND 80),
    noi_dung        TEXT        NOT NULL CHECK (char_length(btrim(noi_dung)) BETWEEN 1 AND 2000),
    bat             BOOLEAN     NOT NULL DEFAULT true,
    -- Thứ tự TRONG CÙNG MỘT LOẠI (nhỏ trước). Thứ tự GIỮA các loại cố định trong mã.
    thu_tu          INT         NOT NULL DEFAULT 100,
    -- Chỉ loại `tu_khoa`: khớp không phân biệt dấu, một trong các từ là đủ.
    tu_khoa         TEXT[]      NOT NULL DEFAULT '{}',
    -- Rỗng = mọi kênh.
    kenh            TEXT[]      NOT NULL DEFAULT '{}',
    -- Chào mừng / từ khoá: lúc nào được gửi theo lịch làm việc chung.
    khung_gio       TEXT        NOT NULL DEFAULT 'moi_luc' CHECK (khung_gio IN ('moi_luc', 'trong_gio', 'ngoai_gio')),
    -- Chỉ loại `vang_mat`: khách chờ bao nhiêu phút chưa ai trả lời thì gửi.
    so_phut         INT         NOT NULL DEFAULT 10 CHECK (so_phut BETWEEN 1 AND 1440),
    -- Chỉ loại `tu_khoa`: AI đang trả lời hội thoại thì vẫn gửi câu này và AI
    -- bỏ qua CHÍNH tin ấy. Mặc định nhường AI.
    tra_loi_thay_ai BOOLEAN     NOT NULL DEFAULT false,
    ghi_chu         TEXT,
    -- Quy tắc cũ đã sinh ra dòng này (không khoá ngoại: xoá quy tắc không xoá dấu vết).
    nguon_quy_tac_id UUID,
    tao_boi         UUID        REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    tao_luc         TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc         TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Từ khoá đang bật mà không có từ nào là câu trả lời cho MỌI tin — đúng
    -- thứ chồng chéo với AI mà màn này sinh ra để bỏ.
    CHECK (NOT bat OR loai <> 'tu_khoa' OR cardinality(tu_khoa) > 0)
);
CREATE INDEX IF NOT EXISTS idx_tin_tu_dong_bat ON tin_tu_dong (loai, thu_tu, tao_luc, id) WHERE bat;
CREATE UNIQUE INDEX IF NOT EXISTS idx_tin_tu_dong_nguon_quy_tac
    ON tin_tu_dong (nguon_quy_tac_id) WHERE nguon_quy_tac_id IS NOT NULL;

-- Mỗi lần một tin tự động ĐÁNG LẼ được gửi: đã gửi, bỏ qua (vì sao), hay hỏng.
-- Ghi cả lúc bỏ qua — "đang bật mà không bao giờ gửi" phải đọc ra được lý do.
-- `khoa` là khoá idempotency đưa xuống outbox; chỉ mục một-phần bên dưới là
-- chốt THỨ HAI chống gửi lặp (chào mừng một lần mỗi khách, ngoài giờ một lần
-- mỗi đợt nghỉ, từ khoá một lần mỗi tin khách, vắng mặt một lần mỗi lượt chờ).
CREATE TABLE IF NOT EXISTS tin_tu_dong_lan_gui (
    id              BIGSERIAL   PRIMARY KEY,
    tin_tu_dong_id  UUID        REFERENCES tin_tu_dong(id) ON DELETE SET NULL,
    loai            TEXT        NOT NULL,
    conversation_id UUID        REFERENCES conversations(id) ON DELETE CASCADE,
    tin_khach_id    UUID,
    ket_qua         TEXT        NOT NULL CHECK (ket_qua IN ('da_gui', 'bo_qua', 'hong')),
    ly_do           TEXT,
    khoa            TEXT,
    message_id      UUID,
    luc             TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tin_tu_dong_lan_gui_khoa
    ON tin_tu_dong_lan_gui (khoa) WHERE ket_qua = 'da_gui';
CREATE INDEX IF NOT EXISTS idx_tin_tu_dong_lan_gui_luc ON tin_tu_dong_lan_gui (luc DESC);
CREATE INDEX IF NOT EXISTS idx_tin_tu_dong_lan_gui_hoi_thoai
    ON tin_tu_dong_lan_gui (conversation_id, loai, luc DESC);

-- ---------------------------------------------------------------------
-- CHUYỂN QUY TẮC ĐANG GỬI MẪU SANG TIN TỰ ĐỘNG
-- ---------------------------------------------------------------------
-- Với mỗi quy tắc có hành động `gui_mau`:
--   1. chép NỘI DUNG mẫu sang một dòng `tin_tu_dong` (giữ nguyên chữ):
--        có điều kiện từ khoá         -> loại từ khoá (cùng từ khoá)
--        chỉ tin đầu tiên             -> chào mừng
--        chỉ ngoài giờ                -> ngoài giờ
--        còn lại (gửi cho MỌI tin)    -> từ khoá, chưa có từ nào, TẮT
--      điều kiện "trong/ngoài giờ" của từ khoá / chào mừng thành `khung_gio`,
--      điều kiện kênh thành `kenh`;
--   2. dòng mới ĐANG BẬT chỉ khi quy tắc đang bật VÀ không mất điều kiện nào
--      (thẻ phân loại, "không phải tin đầu"…). Mất điều kiện mà vẫn bật là
--      gửi cho những khách quy tắc cũ không gửi — nên TẮT và ghi rõ lý do
--      trong `ghi_chu` để người vận hành xem lại rồi tự bật;
--   3. bỏ hành động `gui_mau` khỏi quy tắc, GIỮ các hành động khác. Quy tắc
--      không còn hành động nào thì tắt (không xoá — người vận hành thấy nó
--      và tự quyết định);
--   4. ghi một sự kiện `tin_tu_dong.chuyen_quy_tac` mỗi quy tắc, và
--      `tin_tu_dong.chuyen_loi` khi không chuyển được (mẫu đã bị xoá, dữ
--      liệu hỏng) — mã tắt nằm trong sự kiện, không mất im lặng.
--
-- Chạy lại vô hại: quy tắc đã chuyển không còn `gui_mau`, và chỉ mục duy
-- nhất trên `nguon_quy_tac_id` chặn nhân bản. Mỗi quy tắc nằm trong khối
-- BEGIN…EXCEPTION riêng: MỘT dòng dữ liệu lạ không được làm hỏng cả
-- migration — migration hỏng là ứng dụng không khởi động.
DO $$
DECLARE
    qt        RECORD;
    dk        JSONB;
    hd        JSONB;
    hd_moi    JSONB;
    pt        JSONB;
    ma        TEXT;
    nd        TEXT;
    loai_moi  TEXT;
    khung     TEXT;
    tk        TEXT[];
    kn        TEXT[];
    mat       TEXT[];
    bat_moi   BOOLEAN;
    ghi       TEXT;
    moi_id    UUID;
BEGIN
    FOR qt IN SELECT id, ten, bat, thu_tu, cho_ai_tra_loi, tao_boi, dieu_kien, hanh_dong
              FROM quy_tac_tu_dong ORDER BY thu_tu, tao_luc, id LOOP
        BEGIN
            dk := CASE WHEN jsonb_typeof(qt.dieu_kien) = 'string'
                       THEN (qt.dieu_kien #>> '{}')::jsonb ELSE qt.dieu_kien END;
            hd := CASE WHEN jsonb_typeof(qt.hanh_dong) = 'string'
                       THEN (qt.hanh_dong #>> '{}')::jsonb ELSE qt.hanh_dong END;
            IF jsonb_typeof(hd) IS DISTINCT FROM 'array' THEN
                CONTINUE;
            END IF;
            IF jsonb_typeof(dk) IS DISTINCT FROM 'object' THEN
                dk := '{}'::jsonb;
            END IF;
            ma := NULL;
            hd_moi := '[]'::jsonb;
            FOR pt IN SELECT * FROM jsonb_array_elements(hd) LOOP
                IF pt ->> 'loai' = 'gui_mau' THEN
                    IF ma IS NULL THEN
                        ma := lower(btrim(coalesce(pt ->> 'ma_tat', '')));
                    END IF;
                ELSE
                    hd_moi := hd_moi || jsonb_build_array(pt);
                END IF;
            END LOOP;
            IF ma IS NULL THEN
                CONTINUE;
            END IF;

            SELECT noi_dung INTO nd FROM tra_loi_nhanh WHERE ma_tat = ma;
            moi_id := NULL;
            IF nd IS NULL OR char_length(btrim(nd)) = 0 THEN
                INSERT INTO events (kind, actor, ref_id, detail)
                VALUES ('tin_tu_dong.chuyen_loi', 'migration_0078', qt.id,
                        jsonb_build_object('quy_tac', qt.ten, 'ma_tat', ma,
                                           'ly_do', 'mẫu trả lời nhanh không còn — không có nội dung để chép'));
            ELSE
                tk := '{}';
                IF jsonb_typeof(dk -> 'chua_tu') = 'array' THEN
                    SELECT coalesce(array_agg(btrim(x)) FILTER (WHERE btrim(x) <> ''), '{}')
                    INTO tk FROM jsonb_array_elements_text(dk -> 'chua_tu') x;
                END IF;
                kn := '{}';
                IF jsonb_typeof(dk -> 'kenh') = 'array' THEN
                    SELECT coalesce(array_agg(x), '{}') INTO kn
                    FROM jsonb_array_elements_text(dk -> 'kenh') x;
                END IF;
                mat := '{}';
                IF cardinality(tk) > 0 THEN
                    loai_moi := 'tu_khoa';
                    IF dk -> 'lan_dau' = 'true'::jsonb THEN
                        mat := mat || 'chỉ tin đầu tiên của khách'::text;
                    END IF;
                ELSIF dk -> 'lan_dau' = 'true'::jsonb THEN
                    loai_moi := 'chao_mung';
                ELSIF dk -> 'ngoai_gio' = 'true'::jsonb THEN
                    loai_moi := 'ngoai_gio';
                ELSE
                    loai_moi := 'tu_khoa';
                    mat := mat || 'quy tắc cũ gửi cho MỌI tin khách — thêm từ khoá rồi mới bật được'::text;
                END IF;
                IF dk -> 'lan_dau' = 'false'::jsonb THEN
                    mat := mat || 'chỉ tin KHÔNG phải tin đầu'::text;
                END IF;
                IF dk ?| ARRAY['nhan_co', 'nhan_khong', 'nhan_hoi_thoai_co', 'nhan_hoi_thoai_khong',
                               'nhan_khach_co', 'nhan_khach_khong'] THEN
                    mat := mat || 'điều kiện thẻ phân loại'::text;
                END IF;
                khung := CASE
                    WHEN loai_moi IN ('ngoai_gio', 'vang_mat') THEN 'moi_luc'
                    WHEN dk -> 'ngoai_gio' = 'true'::jsonb THEN 'ngoai_gio'
                    WHEN dk -> 'ngoai_gio' = 'false'::jsonb THEN 'trong_gio'
                    ELSE 'moi_luc' END;
                IF loai_moi = 'ngoai_gio' AND dk -> 'ngoai_gio' = 'false'::jsonb THEN
                    mat := mat || 'chỉ TRONG giờ'::text;
                END IF;
                bat_moi := qt.bat AND cardinality(mat) = 0;
                ghi := format('Chuyển từ quy tắc «%s» (mẫu /%s) — migration 0078.', qt.ten, ma);
                IF cardinality(mat) > 0 THEN
                    ghi := ghi || ' Đã TẮT vì Tin tự động không giữ được: '
                           || array_to_string(mat, '; ') || '.';
                END IF;
                IF loai_moi <> 'tu_khoa' AND NOT qt.cho_ai_tra_loi THEN
                    ghi := ghi || ' Khi AI đang trả lời hội thoại, loại này nhường AI.';
                ELSIF loai_moi <> 'tu_khoa' AND qt.cho_ai_tra_loi THEN
                    ghi := ghi || ' Khi AI đang trả lời hội thoại, loại này nhường AI (trước đây khách nhận cả mẫu lẫn câu AI).';
                ELSIF qt.cho_ai_tra_loi THEN
                    ghi := ghi || ' Trước đây khách nhận cả mẫu lẫn câu AI; giờ AI đang bật thì câu này nhường AI.';
                ELSE
                    ghi := ghi || ' Giữ như quy tắc cũ: AI đang bật thì câu này vẫn gửi và AI bỏ qua chính tin đó.';
                END IF;

                INSERT INTO tin_tu_dong (loai, ten, noi_dung, bat, thu_tu, tu_khoa, kenh, khung_gio,
                                         tra_loi_thay_ai, ghi_chu, nguon_quy_tac_id, tao_boi)
                VALUES (loai_moi, left(qt.ten, 80), left(btrim(nd), 2000), bat_moi, qt.thu_tu, tk, kn,
                        khung, loai_moi = 'tu_khoa' AND NOT qt.cho_ai_tra_loi, ghi, qt.id, qt.tao_boi)
                ON CONFLICT (nguon_quy_tac_id) WHERE nguon_quy_tac_id IS NOT NULL DO NOTHING
                RETURNING id INTO moi_id;

                INSERT INTO events (kind, actor, ref_id, detail)
                VALUES ('tin_tu_dong.chuyen_quy_tac', 'migration_0078', qt.id,
                        jsonb_build_object('quy_tac', qt.ten, 'ma_tat', ma, 'loai', loai_moi,
                                           'bat', bat_moi, 'tin_tu_dong_id', moi_id,
                                           'mat_dieu_kien', to_jsonb(mat),
                                           'hanh_dong_con_lai', hd_moi));
            END IF;

            UPDATE quy_tac_tu_dong
            SET hanh_dong = hd_moi,
                cho_ai_tra_loi = false,
                bat = bat AND jsonb_array_length(hd_moi) > 0
            WHERE id = qt.id;
        EXCEPTION WHEN OTHERS THEN
            -- Không nuốt: lỗi nằm trong events, quy tắc giữ nguyên để làm tay.
            -- `tu_dong.py` không gửi `gui_mau` còn sót, nên giữ nguyên vẫn an toàn.
            INSERT INTO events (kind, actor, ref_id, detail)
            VALUES ('tin_tu_dong.chuyen_loi', 'migration_0078', qt.id,
                    jsonb_build_object('quy_tac', qt.ten, 'ly_do', SQLERRM));
        END;
    END LOOP;
END $$;

-- ============================================================
--  Lược đồ dữ liệu — Marketing Agent
--  Chạy tự động khi khởi động app (idempotent).
-- ============================================================
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- --- Hội thoại ----------------------------------------------
CREATE TABLE IF NOT EXISTS conversations (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    channel         TEXT        NOT NULL,          -- zalocrm | chatwoot | ...
    -- Nền tảng GỐC nơi khách thật sự nhắn tới. Chatwoot là hộp thư gộp:
    -- Facebook Messenger, Instagram DM, WhatsApp, chat website, email đều
    -- đổ về cùng một kênh `chatwoot`. Không tách ra thì dashboard chỉ ghi
    -- "Chatwoot" và mất đúng thông tin người vận hành cần — khách này đến
    -- từ đâu. Agent trả lời y hệt nhau; chỉ hiển thị và thống kê khác.
    nen_tang        TEXT,
    external_id     TEXT        NOT NULL,          -- id hội thoại phía kênh
    customer_name   TEXT,
    customer_ref    TEXT,
    -- auto: agent tự xử lý xong | assist: chờ người duyệt
    -- escalated: đã chuyển người | closed
    status          TEXT        NOT NULL DEFAULT 'auto',
    outcome         TEXT,                          -- resolved | escalated | abandoned
    cost_usd        NUMERIC(10,6) NOT NULL DEFAULT 0,
    msg_count       INT         NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (channel, external_id)
);
CREATE INDEX IF NOT EXISTS idx_conv_updated ON conversations (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conv_status  ON conversations (status);

-- --- Tin nhắn -----------------------------------------------
CREATE TABLE IF NOT EXISTS messages (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id UUID        NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT        NOT NULL,          -- customer | agent | staff | system
    content         TEXT        NOT NULL,
    -- Chế độ assist: agent soạn nhưng chưa gửi cho tới khi người duyệt.
    delivered       BOOLEAN     NOT NULL DEFAULT TRUE,
    grounded        BOOLEAN,                       -- có nguồn RAG hay không
    confidence      REAL,
    sources         JSONB       NOT NULL DEFAULT '[]',
    model           TEXT,
    tokens_in       INT         NOT NULL DEFAULT 0,
    tokens_out      INT         NOT NULL DEFAULT 0,
    cache_read      INT         NOT NULL DEFAULT 0,
    cost_usd        NUMERIC(10,6) NOT NULL DEFAULT 0,
    latency_ms      INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages (conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_msg_time ON messages (created_at DESC);

-- --- Cơ sở tri thức (RAG) -----------------------------------
CREATE TABLE IF NOT EXISTS documents (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    title       TEXT NOT NULL,
    source      TEXT NOT NULL,
    chunk_count INT  NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord         INT  NOT NULL,
    content     TEXT NOT NULL,
    embedding   vector(768),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_chunk_doc ON chunks (document_id);

-- Tìm kiếm TỪ KHOÁ, đi kèm tìm kiếm vector chứ không thay thế.
--
-- Vector bắt được Ý GẦN GIỐNG nhưng bỏ lỡ TỪ CHÍNH XÁC. Đo trên kho thật:
-- "chính sách đổi trả bao nhiêu ngày" trả về đoạn nói chuyện phiếm, "đơn
-- bao nhiêu tiền miễn phí ship" trả về đoạn quà tặng kèm. Từ "đổi trả" và
-- "miễn phí ship" có mặt nguyên văn trong tài liệu, chỉ là vector không ưu
-- tiên chúng.
--
-- Dùng cấu hình `simple`: nó tách theo khoảng trắng và KHÔNG chuẩn hoá gốc
-- từ. Đúng cho tiếng Việt — tiếng Việt không biến hình, mà bộ chuẩn hoá của
-- tiếng Anh sẽ cắt sai âm tiết.
-- Khách Việt nhắn KHÔNG DẤU là chuyện thường ngày. Đo trên kho thật:
-- "đổi | trả" khớp 28 đoạn, "doi | tra" chỉ khớp 8 — tức là bộ tìm từ khoá
-- gần như vô dụng với cách gõ phổ biến nhất. Bỏ dấu cả hai phía thì cả hai
-- cách gõ khớp y hệt nhau (35 đoạn).
--
-- `unaccent()` là STABLE nên không dùng thẳng trong cột sinh tự động được;
-- phải bọc vào một hàm IMMUTABLE. `translate` xử lý riêng chữ đ/Đ vì đó là
-- CHỮ CÁI riêng trong bảng chữ cái tiếng Việt, không phải chữ d có dấu, nên
-- unaccent không đụng tới.
CREATE EXTENSION IF NOT EXISTS unaccent;

-- GHI ĐỦ SCHEMA CHO MỌI HÀM TRONG THÂN — không phải chuyện phong cách.
--
-- `pg_dump` khi phục hồi đặt `search_path` về RỖNG cho an toàn. Tên hàm
-- không kèm schema lúc đó không phân giải được, `bo_dau` hỏng, kéo theo cột
-- sinh `chunks.tim_kiem` hỏng, kéo theo cả bảng `chunks` không dựng lại
-- được — tức mất TOÀN BỘ kho tri thức RAG.
--
-- Hội thoại, đơn hàng và contact vẫn phục hồi bình thường, nên mất mát
-- không lộ ra ngay. Lần thử phục hồi đầu tiên trong dự án này cho 41/42
-- bảng, và chỉ đếm bảng mới thấy.
--
-- Canh bằng tests/test_phuc_hoi_duoc.py — nó ép search_path rỗng đúng như
-- lúc phục hồi.
CREATE OR REPLACE FUNCTION bo_dau(text) RETURNS text AS
$$ SELECT pg_catalog.translate(
       public.unaccent('public.unaccent'::pg_catalog.regdictionary, $1),
       'đĐ', 'dD'
   ) $$
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE;

ALTER TABLE chunks
    ADD COLUMN IF NOT EXISTS tim_kiem tsvector
    GENERATED ALWAYS AS (to_tsvector('simple', bo_dau(content))) STORED;
CREATE INDEX IF NOT EXISTS idx_chunk_tim_kiem ON chunks USING GIN (tim_kiem);
-- ivfflat cần dữ liệu trước khi build; tạo sau khi nạp corpus:
--   CREATE INDEX ON chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists=100);

-- --- Video (KHÔNG CÒN DÙNG) ---------------------------------
-- KHÔNG CÒN DÙNG: tính năng video và đăng bài đã gỡ khỏi mã ngày 19.11.2026
-- (hệ thống chỉ làm chăm sóc khách). Bảng vẫn dựng ở đây vì CSDL đang chạy
-- còn dữ liệu cũ, và migration cũ (0025...) ALTER bảng này — thiếu nó thì
-- CSDL mới dựng không qua được migration. ĐỪNG xoá; mã chỉ ngừng đọc/ghi.
CREATE TABLE IF NOT EXISTS videos (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
    title           TEXT NOT NULL,
    brief           TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'explainer',   -- explainer | product
    -- Vòng đời: queued -> claimed -> looking -> scripting -> voicing
    --           -> rendering -> pending_review -> ready
    -- Nhánh chết: failed. Thợ nền (agent/video/worker.py, đã gỡ) nhận việc bằng
    -- `claimed`, và mọi trạng thái giữa chừng đều được nhặt lại khi app
    -- khởi động lại — không có video nào kẹt vĩnh viễn.
    status          TEXT NOT NULL DEFAULT 'queued',
    renderer        TEXT,                                -- hyperframes | veo | hybrid
    duration_s      REAL,
    scenes          JSONB NOT NULL DEFAULT '[]',
    file_path       TEXT,
    error           TEXT,
    cost_usd        NUMERIC(10,6) NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_video_created ON videos (created_at DESC);

-- --- Ảnh sản phẩm của video --------------------------------
-- `analysis` là kết quả bước NHÌN ẢNH (agent/video/vision.py, đã gỡ): mô tả, màu
-- chủ đạo, độ sáng, và vùng trống để đặt chữ. Đây là tầng dữ liệu kiểm
-- chứng được nằm giữa ảnh và khâu dựng — mở ra xem được khi video xấu.
CREATE TABLE IF NOT EXISTS video_assets (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    video_id   UUID NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    ord        INT  NOT NULL,
    file_path  TEXT NOT NULL,
    width      INT,
    height     INT,
    analysis   JSONB NOT NULL DEFAULT '{}',
    usable     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (video_id, ord)
);
CREATE INDEX IF NOT EXISTS idx_asset_video ON video_assets (video_id, ord);

-- --- Nhật ký kiểm toán --------------------------------------
CREATE TABLE IF NOT EXISTS events (
    id         BIGSERIAL PRIMARY KEY,
    kind       TEXT NOT NULL,
    actor      TEXT NOT NULL DEFAULT 'system',
    ref_id     UUID,
    detail     JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_event_time ON events (created_at DESC);

-- --- Chống xử lý trùng webhook ------------------------------
CREATE TABLE IF NOT EXISTS processed_webhooks (
    message_key TEXT PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- --- Đơn hàng ------------------------------------------------
-- Tool đầu tiên có hậu quả KHÔNG ĐẢO NGƯỢC. Mọi chốt chặn nằm ở
-- agent/core/tools.py; bảng này chỉ lưu kết quả và trạng thái duyệt.
CREATE TABLE IF NOT EXISTS orders (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    ma_don          TEXT UNIQUE NOT NULL,
    conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
    channel         TEXT NOT NULL DEFAULT 'khong_ro',
    khach_ten       TEXT NOT NULL,
    khach_sdt       TEXT NOT NULL,
    khach_dia_chi   TEXT NOT NULL,
    items           JSONB NOT NULL DEFAULT '[]',
    tong_tien       BIGINT NOT NULL DEFAULT 0,
    -- cho_duyet : vượt ngưỡng giá trị, cần người xác nhận
    -- da_chot   : agent tự chốt trong hạn mức
    -- da_huy    : người huỷ
    trang_thai      TEXT NOT NULL DEFAULT 'cho_duyet',
    tao_boi         TEXT NOT NULL DEFAULT 'agent',
    ghi_chu         TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Khách xin huỷ: GHI NHẬN lên chính đơn, người mới là bên quyết định huỷ.
--
-- Vì sao không để yêu cầu nằm trong đoạn chat: người đóng gói sáng hôm sau
-- nhìn màn hình Đơn hàng, không thấy gì bất thường, và gói hàng gửi đi. Đơn
-- khách đã xin huỷ vẫn lên đường — shop chịu phí hoàn COD và mất khách, mà
-- không có lỗi nào bị ném ở đâu cả. Hai người nhìn hai màn hình khác nhau.
--
-- Vì sao là CỜ chứ không phải một giá trị `trang_thai` mới: đơn đang ở
-- `cho_duyet` hay `da_chot` đều xin huỷ được, và trạng thái là vòng đời của
-- đơn — nhét yêu cầu của khách vào đó là trộn hai thứ khác nhau.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS yeu_cau_huy_luc   TIMESTAMPTZ;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS yeu_cau_huy_ly_do TEXT;

-- Chỉ đánh chỉ mục phần đang chờ xử lý: đây là hàng đợi việc của người,
-- luôn ngắn, và là truy vấn màn hình Đơn hàng chạy mỗi lần mở.
CREATE INDEX IF NOT EXISTS idx_order_xin_huy ON orders (yeu_cau_huy_luc DESC)
    WHERE yeu_cau_huy_luc IS NOT NULL AND trang_thai <> 'da_huy';

-- Cột vận chuyển nằm ở agent/migrations/versions/0007_van_chuyen_ghn.sql.
-- File này là BASELINE; thay đổi về sau đi bằng migration, để máy đã chạy
-- và máy vừa clone luôn kết thúc ở cùng một trạng thái.

CREATE INDEX IF NOT EXISTS idx_order_created ON orders (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_order_status  ON orders (trang_thai);

-- Chống tạo trùng (khách nhắn "ok" hai lần) nằm trong MÃ, không ở đây:
-- xem `tools._tao_don_hang` và migration 0041. Chỉ mục UNIQUE cũ không có
-- giới hạn thời gian, nên chặn VĨNH VIỄN khách mua lại đúng món cũ. ĐỪNG
-- thêm lại nó vào file này — schema.sql chạy mỗi lần khởi động, trước mọi
-- migration, nên nó sẽ được dựng lại ngay sau khi 0041 xoá.

-- --- Bài đăng mạng xã hội (KHÔNG CÒN DÙNG) ---------------------
-- KHÔNG CÒN DÙNG: tính năng video và đăng bài đã gỡ khỏi mã ngày 19.11.2026
-- (hệ thống chỉ làm chăm sóc khách). Bảng vẫn dựng ở đây vì CSDL đang chạy
-- còn dữ liệu cũ, và migration cũ (0025...) ALTER bảng này — thiếu nó thì
-- CSDL mới dựng không qua được migration. ĐỪNG xoá; mã chỉ ngừng đọc/ghi.
CREATE TABLE IF NOT EXISTS posts (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    video_id    UUID REFERENCES videos(id) ON DELETE SET NULL,
    tieu_de     TEXT NOT NULL,
    noi_dung    TEXT NOT NULL,
    hashtags    JSONB NOT NULL DEFAULT '[]',
    kenh        JSONB NOT NULL DEFAULT '[]',   -- ["facebook","tiktok"]
    -- nhap | cho_duyet | da_len_lich | dang_dang | da_dang | loi | da_huy
    trang_thai  TEXT NOT NULL DEFAULT 'cho_duyet',
    lich_dang   TIMESTAMPTZ,
    ket_qua     JSONB NOT NULL DEFAULT '{}',   -- {facebook:{ok,url,error}}
    tao_boi     TEXT NOT NULL DEFAULT 'agent',
    -- Vé MỘT LẦN cho n8n gọi báo kết quả về. Xem 0025 để biết vì sao là vé
    -- lưu trong bảng chứ không phải chữ ký HMAC.
    callback_token TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_post_created ON posts (created_at DESC);
-- Chỉ mục cho `callback_token` nằm TRONG migration 0025, cố ý không nằm ở đây.
--
-- File này chạy MỖI LẦN KHỞI ĐỘNG và chạy TRƯỚC migration (agent/db.py).
-- Trên một CSDL đã có bảng `posts`, `CREATE TABLE IF NOT EXISTS` không thêm
-- cột nào — nên một `CREATE INDEX` trên cột mới sẽ nổ ngay tại đây, trước
-- khi migration kịp thêm cột. Ứng dụng không khởi động được.
--
-- Đã xảy ra thật trong lúc dựng chính tính năng này.
CREATE INDEX IF NOT EXISTS idx_post_status  ON posts (trang_thai);
CREATE INDEX IF NOT EXISTS idx_post_lich    ON posts (lich_dang)
    WHERE trang_thai = 'da_len_lich';

-- --- Số liệu bài đăng ----------------------------------------
-- Vòng phản hồi: nội dung nào chạy tốt thì agent biết mà làm tiếp.
CREATE TABLE IF NOT EXISTS post_metrics (
    id          BIGSERIAL PRIMARY KEY,
    post_id     UUID NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    kenh        TEXT NOT NULL,
    url         TEXT,
    luot_xem    BIGINT NOT NULL DEFAULT 0,
    luot_thich  BIGINT NOT NULL DEFAULT 0,
    binh_luan   BIGINT NOT NULL DEFAULT 0,
    chia_se     BIGINT NOT NULL DEFAULT 0,
    luot_click  BIGINT NOT NULL DEFAULT 0,
    thu_thap_luc TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_metric_post ON post_metrics (post_id, thu_thap_luc DESC);

-- --- Nick Zalo dùng để trả lời từng hội thoại -----------------
-- Doanh nghiệp chạy nhiều nick (mỗi nhân viên một nick, hoặc tách theo
-- ngành hàng). Trả lời phải đi ra đúng nick khách đã nhắn vào, không thì
-- khách thấy một người lạ trả lời.
-- NULL = dùng nick mặc định đang chọn trên dashboard.
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS zalo_account_id TEXT;

-- Ảnh và file khách gửi kèm. Trước cột này, tin nhắn chỉ có ảnh bị BỎ HẲN
-- ngay ở bộ đọc webhook: không hội thoại, không bản ghi, không ai biết —
-- khách gửi ảnh vùng da đang có vấn đề rồi ngồi chờ mãi.
--
-- JSONB chứ không phải TEXT[]: mỗi ảnh mang theo loại file và cả hai đường
-- dẫn (ảnh gốc + ảnh thu nhỏ), và mảng chuỗi thì không giữ nổi.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS attachments JSONB NOT NULL DEFAULT '[]';

-- --- Trí nhớ về khách hàng ------------------------------------
-- Ranh giới giữa chatbot và agent: một chatbot trả lời rồi quên, agent giữ
-- lại hiểu biết về từng người và dùng ở lần sau.
--
-- `ghi_nho` là danh sách mẩu, mỗi mẩu có nguồn gốc:
--   hanh_dong  suy ra từ lời gọi công cụ  -> kiểm chứng được, không bịa nổi
--   don_hang   suy ra từ đơn đã lên
--   agent_ghi  điều agent nghe khách nói  -> kém chắc hơn
--
-- ĐÂY LÀ DỮ LIỆU CÁ NHÂN theo Nghị định 13/2023/NĐ-CP. Nó phải biến mất
-- khi khách yêu cầu xoá — xem agent/core/du_lieu_ca_nhan.py.
CREATE TABLE IF NOT EXISTS ho_so_khach (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    customer_ref  TEXT NOT NULL,
    channel       TEXT NOT NULL,
    ten           TEXT NOT NULL DEFAULT '',
    sdt           TEXT,
    ghi_nho       JSONB NOT NULL DEFAULT '[]',
    lan_dau       TIMESTAMPTZ NOT NULL DEFAULT now(),
    lan_cuoi      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (customer_ref, channel)
);
CREATE INDEX IF NOT EXISTS idx_ho_so_cuoi ON ho_so_khach (lan_cuoi DESC);
CREATE INDEX IF NOT EXISTS idx_ho_so_sdt ON ho_so_khach (sdt) WHERE sdt IS NOT NULL;

-- --- Kho hàng ------------------------------------------------
-- Tồn kho là dữ liệu GIAO DỊCH: đổi mỗi lần bán, cần khoá hàng khi hai
-- khách cùng chốt món cuối. Nên nó nằm ở đây chứ không nằm trong
-- data/catalog.json — file đó giữ dữ liệu THAM CHIẾU (tên, giá, thành
-- phần) vốn ít đổi và nên vào được git.
CREATE TABLE IF NOT EXISTS ton_kho (
    ma           TEXT PRIMARY KEY,
    so_luong     INT NOT NULL DEFAULT 0 CHECK (so_luong >= 0),
    cap_nhat_luc TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Sổ biến động. Không có nó thì khi tồn kho lệch với thực tế, không ai
-- truy được lệch từ đâu — và tồn kho LUÔN lệch, đó là chuyện thường ngày
-- của mọi kho hàng.
CREATE TABLE IF NOT EXISTS kho_bien_dong (
    id        BIGSERIAL PRIMARY KEY,
    ma        TEXT NOT NULL,
    thay_doi  INT  NOT NULL,          -- âm là xuất, dương là nhập
    ly_do     TEXT NOT NULL,          -- ban | huy_don | nhap | kiem_ke
    ma_don    TEXT,
    ghi_chu   TEXT,
    luc       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_kho_bd_ma  ON kho_bien_dong (ma, luc DESC);
CREATE INDEX IF NOT EXISTS idx_kho_bd_don ON kho_bien_dong (ma_don) WHERE ma_don IS NOT NULL;

-- --- Tài khoản và phiên đăng nhập -----------------------------
-- Dashboard cho phép đọc PII khách hàng, gửi tin nhân danh doanh nghiệp,
-- và xoá vĩnh viễn dữ liệu. Không có bảng này thì ai chạm được cổng 8000
-- đều làm được tất cả.
CREATE TABLE IF NOT EXISTS nguoi_dung (
    id             UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    ten_dang_nhap  TEXT UNIQUE NOT NULL,
    mat_khau_bam   TEXT NOT NULL,          -- scrypt, có muối riêng từng người
    ho_ten         TEXT NOT NULL DEFAULT '',
    vai_tro        TEXT NOT NULL DEFAULT 'nhan_vien',   -- quan_tri | nhan_vien
    khoa           BOOLEAN NOT NULL DEFAULT false,
    tao_luc        TIMESTAMPTZ NOT NULL DEFAULT now(),
    dang_nhap_cuoi TIMESTAMPTZ
);

-- --- Vai trò và quyền ----------------------------------------
-- Cột `nguoi_dung.vai_tro` ở trên giữ lại làm NHÃN HIỂN THỊ, không còn là
-- nguồn sự thật về quyền. Nguồn sự thật là ba bảng dưới đây.
--
-- `vai_tro_quyen.quyen` cố ý không có khoá ngoại: danh mục quyền sống trong
-- `agent/core/quyen.py`. Xem đầu file migration 0019 để biết vì sao.
CREATE TABLE IF NOT EXISTS vai_tro (
    id       UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    ten      TEXT UNIQUE NOT NULL CHECK (length(ten) BETWEEN 1 AND 80),
    mo_ta    TEXT NOT NULL DEFAULT '',
    he_thong BOOLEAN NOT NULL DEFAULT false,
    tao_luc  TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS vai_tro_quyen (
    vai_tro_id UUID NOT NULL REFERENCES vai_tro(id) ON DELETE CASCADE,
    quyen      TEXT NOT NULL,
    PRIMARY KEY (vai_tro_id, quyen)
);

CREATE TABLE IF NOT EXISTS nguoi_dung_vai_tro (
    nguoi_dung_id UUID NOT NULL REFERENCES nguoi_dung(id) ON DELETE CASCADE,
    vai_tro_id    UUID NOT NULL REFERENCES vai_tro(id)    ON DELETE CASCADE,
    gan_boi       UUID REFERENCES nguoi_dung(id) ON DELETE SET NULL,
    gan_luc       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (nguoi_dung_id, vai_tro_id)
);
CREATE INDEX IF NOT EXISTS idx_ndvt_vai_tro
    ON nguoi_dung_vai_tro (vai_tro_id);

-- Phiên nằm trong CSDL chứ không phải JWT: JWT không thu hồi được. Nhân
-- viên nghỉ việc lúc 9 giờ sáng thì token của họ vẫn dùng được tới lúc hết
-- hạn. Ở đây xoá một dòng là xong.
CREATE TABLE IF NOT EXISTS phien (
    token         TEXT PRIMARY KEY,
    nguoi_dung_id UUID NOT NULL REFERENCES nguoi_dung(id) ON DELETE CASCADE,
    tao_luc       TIMESTAMPTZ NOT NULL DEFAULT now(),
    het_han       TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_phien_nd ON phien (nguoi_dung_id);
CREATE INDEX IF NOT EXISTS idx_phien_han ON phien (het_han);

-- --- Token Zalo OA -------------------------------------------
-- MỘT dòng cho mỗi OA, và nó là thứ MÁY ghi chứ không phải người.
--
-- Vì sao không để trong .env như mọi khoá khác: refresh token của Zalo
-- XOAY VÒNG. Mỗi lần đổi lấy access token mới, Zalo trả về một refresh
-- token mới và vô hiệu cái cũ. Access token sống khoảng một giờ, nên việc
-- này xảy ra mỗi giờ, cả đêm. Không có chỗ bền để ghi thì sau lần khởi
-- động lại đầu tiên, adapter cầm một refresh token đã chết — và kênh ngừng
-- gửi được trong im lặng: tin khách vẫn vào, agent vẫn soạn, chỉ có câu
-- trả lời là không tới nơi.
CREATE TABLE IF NOT EXISTS zalo_oa_token (
    app_id        TEXT PRIMARY KEY,
    refresh_token TEXT NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

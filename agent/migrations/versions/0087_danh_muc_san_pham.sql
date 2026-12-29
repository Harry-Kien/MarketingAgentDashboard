-- DANH MỤC SẢN PHẨM của cửa hàng, trước đây nằm trong tệp data/catalog.json.
--
-- Dữ liệu cũ KHÔNG chuyển ở đây: SQL không đọc được tệp của máy chủ. Lần đọc
-- danh mục đầu tiên sau khi lên bản này tự chuyển (agent/commerce/bang_san_pham.py).

-- Đúng MỘT dòng, và chỉ có khi cửa hàng đã có hàng thật. Chưa có dòng này thì hệ
-- thống dùng hàng mẫu đi kèm phần mềm: phân biệt được "chưa nhập món nào" với
-- "đã nhập rồi ngừng bán hết", hai việc mà đếm số sản phẩm không phân biệt nổi.
CREATE TABLE IF NOT EXISTS danh_muc_nha (
    mot_dong    BOOLEAN     PRIMARY KEY DEFAULT true CHECK (mot_dong),
    thuong_hieu TEXT        NOT NULL DEFAULT '',
    nguon       TEXT        NOT NULL,
    tao_luc     TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS san_pham_nha (
    ma          TEXT        PRIMARY KEY CHECK (btrim(ma) <> ''),
    -- Thứ tự người nhập thêm vào; màn Sản phẩm và AI liệt kê theo thứ tự này.
    thu_tu      BIGINT      GENERATED ALWAYS AS IDENTITY,
    ten         TEXT        NOT NULL,
    -- NULL = chưa có giá: AI không đưa ra món chưa biết giá.
    gia         BIGINT      CHECK (gia >= 0),
    ngung_ban   BOOLEAN     NOT NULL DEFAULT false,
    -- Phần tư vấn (loại da, thành phần, cách dùng, số công bố…). Để JSONB vì mỗi
    -- ngành hàng một bộ trường khác nhau, và không câu truy vấn nào lọc theo chúng.
    thong_tin   JSONB       NOT NULL DEFAULT '{}'::jsonb,
    tao_luc     TIMESTAMPTZ NOT NULL DEFAULT now(),
    sua_luc     TIMESTAMPTZ NOT NULL DEFAULT now()
);

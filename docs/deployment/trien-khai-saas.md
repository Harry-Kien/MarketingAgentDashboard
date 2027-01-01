# Triển khai SaaS — nhiều cửa hàng trên một máy chủ

Tài liệu này dành cho người VẬN HÀNH dịch vụ (bạn), không dành cho chủ cửa
hàng. Mô hình và lý do chọn nó: `docs/superpowers/plans/2026-10-15-giai-doan-2-nen-saas-silo.md`.

```
Internet ──► Caddy (TLS tự động, *.ten-mien-cua-ban.vn)
               ├─► cskh-shopa-app ──► Postgres: CSDL ch_shopa (role ch_shopa)
               │      └─ cskh-shopa-sidecar (Zalo cá nhân)
               └─► cskh-shopb-app ──► Postgres: CSDL ch_shopb (role ch_shopb)
                      └─ cskh-shopb-sidecar
```

Mỗi cửa hàng: CSDL + role riêng (không phải superuser), container riêng,
volume dữ liệu riêng, bí mật riêng. Một cửa hàng hỏng không kéo cửa hàng
khác; xoá một cửa hàng là xoá một CSDL và một volume.

> **Chuyển cửa hàng đang chạy trên máy cá nhân lên VPS?** Đọc
> `docs/deployment/len-vps.md` — đường ngắn nhất, đã diễn tập thật, có một lệnh cài máy
> chủ (`trien_khai/cai_vps.sh`) và một lệnh chuyển nhà (`chuyen_nha` → `cua_hang nhap`).

## 1. Máy chủ

- Ubuntu 24.04, **4 vCPU / 16 GB RAM** chở được khoảng 20–30 cửa hàng
  (app ~400 MB + sidecar ~150 MB mỗi cửa hàng, Postgres dùng chung).
- Mở cổng 80 và 443. Không mở 5432 — Postgres chỉ nghe trong mạng Docker.
- Cài Docker Engine + Compose plugin theo tài liệu chính thức của Docker.
- Trỏ DNS **wildcard** `*.ten-mien-cua-ban.vn` về IP máy chủ (bản ghi A).

## 2. Dựng lớp nền (một lần)

```bash
git clone <repo> /srv/cskh && cd /srv/cskh
python3 -m scripts.deployment.cua_hang khoi_tao --email-tls ban@ten-mien-cua-ban.vn
docker build -t cskh-app:latest .
docker build -t cskh-sidecar:latest connectors/zalo-personal-sidecar
docker compose -f trien_khai/docker-compose.nen.yml --env-file trien_khai/.env.nen up -d
```

`khoi_tao` sinh `trien_khai/.env.nen` (mật khẩu superuser Postgres) và
Caddyfile rỗng. Tệp này KHÔNG lên git và KHÔNG có app cửa hàng nào đọc nó.

## 3. Thêm một cửa hàng

```bash
python3 -m scripts.deployment.cua_hang tao shopa --ten "Shop A" --ten-mien shopa.ten-mien-cua-ban.vn
```

Lệnh này: tạo CSDL `ch_shopa` + role riêng → sinh `.env` với bí mật riêng →
chạy app + sidecar → chờ app khoẻ → tạo quản trị viên đầu tiên → thêm tên
miền vào Caddy (TLS tự cấp trong vài giây).

Mật khẩu quản trị viên đầu tiên **không in ra màn hình**: nằm ở
`trien_khai/cua_hang/shopa/quan_tri_lan_dau.txt`. Gửi cho chủ cửa hàng qua
kênh an toàn, dặn đổi mật khẩu và bật **bảo mật 2 bước** ngay lần đầu.

Sau đó trong dashboard của cửa hàng:
1. **Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản** (mục *Nhà cung cấp và model*): dán khoá Gemini/Anthropic của cửa hàng.
2. **Kết nối**: nối Trang Facebook (đăng nhập Meta), Zalo OA, Zalo cá nhân (quét QR).
3. Khai URL webhook ở Meta/Zalo bằng tên miền của cửa hàng.

Bước 3 và việc mỗi cửa hàng tự tạo ứng dụng nhà phát triển biến mất khi bật
**cổng nền tảng**: bạn khai ứng dụng Meta / Zalo OA một lần, chủ cửa hàng chỉ
bấm đăng nhập. Xem `docs/deployment/cong-nen-tang.md`.

## 4. Vận hành hằng ngày

| Việc | Lệnh |
|---|---|
| Danh sách cửa hàng | `python3 -m scripts.deployment.cua_hang liet_ke` |
| Kiểm sức khoẻ (mã thoát ≠ 0 nếu hỏng) | `python3 -m scripts.deployment.cua_hang kiem` |
| Người canh: bật lại container chết/treo (cron 5 phút) | `python3 -m scripts.deployment.cua_hang kiem --sua` |
| Thử phục hồi bản sao lưu mới nhất vào CSDL tạm | `python3 -m scripts.deployment.cua_hang thu_phuc_hoi shopa` · `--tat-ca` |
| Nhập cửa hàng từ gói chuyển nhà | `python3 -m scripts.deployment.cua_hang nhap shopa --ten … --ten-mien … --goi … --mat-khau-tep …` |
| Vertex AI bằng service account | thêm `--gcp-khoa khoa.json` vào `tao` / `nhap` |
| ERPNext dùng chung | `python3 -m scripts.deployment.cua_hang erp khoi_tao --ten-mien erp.…` · `erp chay` · `erp sao_luu` · `erp ping` |
| Cổng nền tảng: bật · nối cửa hàng cũ · xem số liệu | `python3 -m scripts.deployment.cua_hang cong bat --ten-mien noi.…` · `cong noi shopa` · `cong trang_thai` |
| Tạm dừng / chạy lại | `python3 -m scripts.deployment.cua_hang tam_dung shopa` · `chay shopa` |
| Khởi động lại sau khi sửa `.env` | `python3 -m scripts.deployment.cua_hang khoi_dong_lai shopa` |
| Đổi gói (dung_thu, co_ban, chuyen_nghiep, khong_gioi_han) | `python3 -m scripts.deployment.cua_hang goi shopa co_ban` |
| Gia hạn sau khi khách đóng tiền | `python3 -m scripts.deployment.cua_hang gia_han shopa --thang 1` · `--den 2027-03-31` · `--khong-han` |
| Nhắc hạn, tạm dừng cửa hàng quá ân hạn (cron 3 giờ sáng) | `python3 -m scripts.deployment.cua_hang quet_han` |
| Sao lưu một / tất cả | `python3 -m scripts.deployment.cua_hang sao_luu shopa` · `sao_luu --tat-ca` |
| Xoá hẳn (sao lưu trước) | `python3 -m scripts.deployment.cua_hang xoa shopa --xac-nhan shopa` |

Ba điều các lệnh trên cố ý làm khác đi so với cách hiển nhiên:

- **`goi` trên cửa hàng đang tạm dừng không bật lại container.** Gói được ghi
  vào `.env` và sổ, có hiệu lực khi cửa hàng chạy lại bằng `gia_han` hoặc
  `chay`. Bật lại ở đây là cửa hàng hết hạn chạy ngầm trong khi sổ vẫn ghi
  tạm dừng.
- **`xoa` từ chối khi sao lưu volume dữ liệu không trọn.** Ảnh khách gửi, tri
  thức, danh mục và phiên Zalo chỉ nằm trong volume; có bản CSDL thôi thì
  chưa đủ để xoá. Sửa nguyên nhân rồi chạy lại — không có cờ vượt qua.
- **`sao_luu --tat-ca` không dừng ở cửa hàng hỏng đầu tiên.** Nó sao lưu nốt
  các cửa hàng còn lại, báo người vận hành, rồi thoát mã khác 0.

**Lịch sao lưu** (crontab, 2 giờ sáng): `0 2 * * * cd /srv/cskh && python3 -m scripts.deployment.cua_hang sao_luu --tat-ca`.
Chép thư mục `trien_khai/sao_luu/` ra NGOÀI máy chủ (ổ khác, dịch vụ lưu trữ) —
bản sao lưu nằm cùng máy với CSDL không cứu được khi máy hỏng.

### Khôi phục một cửa hàng từ bản sao lưu

Bản sao lưu trong `trien_khai/sao_luu/<mã>/` đã **mã hoá** (`*.dump.cskh`,
`*-du-lieu.tar.cskh`) — `pg_restore` không đọc thẳng được. Mở nó bằng lệnh
`giai_ma`, mật khẩu lấy từ `SAO_LUU_MAT_KHAU` trong `trien_khai/.env.nen`:

```bash
cd /srv/cskh
# 1. Dừng app để không ai ghi vào CSDL (bước 4 cũng cần: đổi tên CSDL không
#    chạy khi còn kết nối)
python3 -m scripts.deployment.cua_hang tam_dung shopa
# 2. CSDL còn đọc được thì sao lưu hiện trạng trước
python3 -m scripts.deployment.cua_hang sao_luu shopa
# 3. Giải mã bản cần khôi phục
mkdir -p /root/khoi-phuc
python3 -m scripts.deployment.cua_hang giai_ma \
    trien_khai/sao_luu/shopa/ch_shopa-<ngày-giờ>.dump.cskh --ra /root/khoi-phuc/ch_shopa.dump
# 4. Giữ CSDL hỏng dưới tên khác, tạo CSDL trống
docker exec -i cskh-postgres psql -U quan_tri -d postgres -v ON_ERROR_STOP=1 <<'SQL'
ALTER DATABASE ch_shopa RENAME TO ch_shopa_hong;
CREATE DATABASE ch_shopa OWNER ch_shopa;
REVOKE ALL ON DATABASE ch_shopa FROM PUBLIC;
SQL
docker exec -i cskh-postgres psql -U quan_tri -d ch_shopa -v ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS pgcrypto; ALTER SCHEMA public OWNER TO ch_shopa;
SQL
# 5. Nạp
docker exec -i cskh-postgres pg_restore -U quan_tri -d ch_shopa --no-owner \
    --role=ch_shopa --no-comments --exit-on-error < /root/khoi-phuc/ch_shopa.dump
# 6. CHỈ khi mất volume dữ liệu (ảnh khách gửi, tri thức, danh mục)
python3 -m scripts.deployment.cua_hang giai_ma \
    trien_khai/sao_luu/shopa/ch_shopa-<ngày-giờ>-du-lieu.tar.cskh --ra /root/khoi-phuc/du-lieu.tar
docker run --rm -i --user 10001 -v cskh-shopa-du-lieu:/app/data --entrypoint tar \
    cskh-app:latest -xf - -C /app/data < /root/khoi-phuc/du-lieu.tar
# 7. Bật lại và kiểm
python3 -m scripts.deployment.cua_hang chay shopa
python3 -m scripts.deployment.cua_hang kiem
docker exec cskh-shopa-app python -m scripts.maintenance.san_sang
# 8. Xoá bản RÕ ngay; khi đã chắc chắn thì bỏ CSDL hỏng
rm -f /root/khoi-phuc/*
docker exec -i cskh-postgres psql -U quan_tri -d postgres -c "DROP DATABASE ch_shopa_hong;"
```

- Khôi phục trên **máy chủ khác**: mật khẩu sao lưu của máy cũ phải được cất
  ngoài máy từ trước. Dùng `giai_ma … --mat-khau-tep <tệp chứa mật khẩu cũ>`.
  Mất mật khẩu ấy là mất bản sao lưu — không có đường mở nào khác.
- Token của các kênh chỉ giải mã được khi `.env` của cửa hàng còn đúng
  `CREDENTIAL_MASTER_KEYS`. Mất `.env` thì CSDL về nhưng phải nối lại từng kênh.
- Đã diễn tập thật (25.12.2026) các bước 1, 3, 4, 5 trên một Postgres riêng:
  sao lưu → phá dữ liệu → giải mã → nạp, đủ tin và khách, app ghi được. Bước 6
  dùng đúng lệnh mà `nhap` chạy nhưng **chưa** diễn tập riêng.

### Hạn dùng của gói

Cửa hàng tạo mới được dùng thử có hạn; số ngày ở `NGAY_DUNG_THU` trong
`scripts/deployment/han_goi.py`. Cửa hàng có từ trước, và cửa hàng nhập từ
máy cũ, **không có hạn** cho tới khi chạy `gia_han`. Đổi gói không đổi hạn.

1. **Sắp hết**: người vận hành được báo; chủ shop thấy dải nhắc trên dashboard.
2. **Hết hạn**: AI ngừng nhận, ghi lý do; nhân viên vẫn trả lời khách.
3. **Hết ân hạn** (`NGAY_AN_HAN`): tạm dừng container. Dữ liệu còn nguyên, nhưng
   tin khách gửi trong lúc dừng không ai nhận. `gia_han` tự bật lại.

Lời nhắc đi qua `CANH_GAC_WEBHOOK` trong `trien_khai/.env.nen`. Chưa điền thì
lệnh báo lỗi và nhắc lại mỗi ngày trong `/var/log/cskh-canh.log`. Máy chủ cài
trước 26.12.2026 phải thêm dòng cron `quet_han` (xem `trien_khai/cai_vps.sh`).

Hệ thống **không thu tiền**: nhận chuyển khoản rồi người vận hành gõ `gia_han`.

Đã diễn tập trong Docker (26.12.2026) với hai cửa hàng trên một Postgres: tạo,
hết hạn, quá ân hạn, gia hạn, đổi gói, sao lưu và thử phục hồi. Caddy và sidecar
khi ấy là container giả, nên lượt này **không** kiểm TLS và Zalo cá nhân.

Từ đó, CI diễn tập lại ở **mỗi lần đẩy mã** (job `saas`) bằng image dựng từ
Dockerfile, Caddy và sidecar thật: HTTPS, cô lập giữa hai cửa hàng, một tin khách
web đi trọn vòng, sao lưu và thử phục hồi, hết hạn và gia hạn, tự bật lại app chết.
Chạy tay trên một máy Linux **chưa có cửa hàng nào**:

```bash
python3 -m scripts.development.dien_tap_saas
```

Bản diễn tập còn cho tin khách Facebook, Instagram, Zalo OA (qua cổng nền tảng),
WhatsApp và Telegram đi trọn vòng: vào đúng cửa hàng, nhân viên trả lời, nền tảng
nhận đúng một lần. Nền tảng ở đây là máy **giả** mang đúng tên miền thật
(`scripts/development/nen_tang_gia.py`), nên app chạy đúng mã và đúng địa chỉ như
trên máy chủ. Job `vps` chạy thật `cai_vps.sh` trên Ubuntu 24.04 đã gỡ Docker, cài
lần hai, chạy từng dòng cron và khởi động lại Docker.

Những việc CI **không** chứng minh được: Meta/Zalo duyệt ứng dụng và cấp quyền,
tên miền và chứng chỉ công khai, phiên Zalo cá nhân (cần quét QR), câu trả lời của
model, sức chịu tải, ERPNext trên VPS.

## 5. Cập nhật phiên bản

```bash
git pull
docker build -t cskh-app:latest .
docker build -t cskh-sidecar:latest connectors/zalo-personal-sidecar
python3 -m scripts.deployment.cua_hang khoi_dong_lai shopa      # thử MỘT cửa hàng trước
python3 -m scripts.deployment.cua_hang kiem
python3 -m scripts.deployment.cua_hang cong bat                 # chỉ khi dùng cổng nền tảng
```

`khoi_dong_lai` **dựng lại** container app và sidecar của cửa hàng (không
phải `restart`, vốn giữ nguyên image và `.env` cũ), rồi chờ app khoẻ; mã thoát
khác 0 nếu nó không lên. Lệnh từ chối cửa hàng đang tạm dừng — cửa hàng ấy
nhận bản mới khi `chay`. Cổng nền tảng dùng chung image `cskh-app` nhưng là
container riêng: không chạy lại `cong bat` thì cổng vẫn chạy mã cũ. Dựng lại
cổng đưa bộ đếm về 0; bảng tuyến nằm trong volume nên còn nguyên.

Migration chạy tự động khi app khởi động, trên CSDL của từng cửa hàng, bằng
role của chính cửa hàng ấy (không cần superuser). Cửa hàng đầu lên khoẻ rồi
mới khởi động lại các cửa hàng còn lại.

## 6. Quan sát

- `SENTRY_DSN` trong `.env` của cửa hàng → lỗi về Sentry hoặc GlitchTip tự host.
- `METRICS_TOKEN` → `/metrics` cho Prometheus: outbox theo trạng thái (cảnh
  báo khi `dead` > 0), tin vào/ra, hội thoại chờ người, tuổi nhịp đập từng
  vòng nền, chi phí model. Xem `agent/quan_sat.py`.

## 7. Giới hạn đã biết

- **Một bản app mỗi cửa hàng.** Vòng nền (outbox, hộp thư bền, giữ phiên
  Zalo) không chịu được hai bản cùng chạy. Muốn chịu tải hơn: tăng CPU/RAM
  cho container, không tăng số bản.
- **Zalo cá nhân** dùng API không chính thức (zca-js) — có thể bị Zalo khoá
  tài khoản. Nói rõ với chủ cửa hàng; ưu tiên Zalo OA.
- **Meta App Review**: cửa hàng ngoài chủ app chỉ nối được Trang sau khi Meta
  duyệt `pages_messaging`, `pages_manage_engagement`, Human Agent. Kênh nào
  dùng được ngay trong lúc chờ, và cách tự kiểm Trang của mình có cần duyệt
  không: [noi-kenh-nhanh.md](noi-kenh-nhanh.md).
- Trên vài trăm cửa hàng, chi phí bộ nhớ của mô hình silo lớn dần — lúc đó
  cân nhắc mô hình pool (một CSDL + RLS), đã có bản khảo sát làm đầu vào.

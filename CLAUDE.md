# Hướng dẫn cho Claude Code

File này được đọc tự động ở đầu mỗi phiên, trên **mọi máy**. Nhờ nó bạn
không phải nhớ gõ prompt mở đầu — chỉ cần nói việc cần làm.

---

## Dự án này là gì

Hệ thống **chăm sóc khách hàng (CSKH)** cho cửa hàng mỹ phẩm BLANICA: nhận
tin đa kênh (Zalo, Facebook, Instagram, WhatsApp, Telegram, webchat), tra tài
liệu công ty để trả lời **có căn cứ**, gọi công cụ khi cần số liệu thật, tự
lên đơn, **chuyển cho người khi vượt thẩm quyền**.

Chỉ CSKH. Dựng video và soạn/đăng bài lên mạng xã hội đã **gỡ khỏi mã** ngày
19.11.2026 theo quyết định của chủ dự án. Bảng cũ (`videos`, `posts`,
`post_metrics`...) vẫn nằm trong CSDL vì có dữ liệu thật và migration đã
chốt checksum — mã chỉ ngừng dùng chúng, không xoá. Đừng dựng lại hai tính
năng ấy mà không hỏi chủ dự án.

Toàn bộ mã, chú thích và tài liệu viết bằng **tiếng Việt**. Giữ nguyên như
vậy.

---

## Nguyên tắc quan trọng nhất

> **Ràng buộc nằm trong MÃ, không nằm trong prompt.**

Prompt là *yêu cầu*; mô hình sinh xác suất nên vẫn trượt. Với những việc
không được phép sai — luật quảng cáo mỹ phẩm, ranh giới tư vấn y tế, đăng
nội dung công khai — mỗi ràng buộc phải được hiện thực **hai lần**: một lần
trong prompt, một lần trong mã để chặn khi mô hình trượt.

`agent/ai_agent/agent.py` có **sáu lớp lưới**, mỗi lớp canh một cách trượt khác
nhau. Đừng gỡ lớp nào mà không đọc `docs/architecture/co-so-ly-thuyet.md` mục 6 — có
bằng chứng thực nghiệm giải thích vì sao cần cả sáu.

Cùng lý do đó, **kỹ năng cắm thêm (plugin) là DỮ LIỆU, không phải mã**. Mã
tuỳ ý chạy trong tiến trình agent thì nằm *cùng phía* với sáu lớp lưới —
đọc được biến môi trường, gọi được CSDL, sửa được chính hàm canh nó. Bốn
loại plugin đều chỉ đọc; xem `docs/architecture/ky-nang.md` và `agent/ky_nang/`.

---

## Lỗi hay gặp nhất trong repo này: hỏng IM LẶNG

Bốn lỗi nghiêm trọng nhất từng tìm ra đều **không nổ, không ghi nhật ký,
không ai biết**:

| Lỗi | Hậu quả |
|---|---|
| Bộ đọc webhook bỏ tin chỉ có ảnh | khách gửi ảnh vùng da → **tin biến mất hoàn toàn** |
| `_tu_khoa_loai_da()` đọc file không đi theo repo | trí nhớ loại da **chết câm** trên mọi máy mới |
| `zip()` cắt ngầm về danh sách ngắn hơn | đoạn tri thức lặng lẽ không vào kho |
| Bộ đo chỉ tìm dấu hỏi | **xanh giả** — thưởng cho cả câu prompt đã cấm |
| `httpx` ghi URL đầy đủ ở mức INFO | **token Meta vào log** mỗi lần canh gác chạy |
| Git đổi LF→CRLF khi checkout | checksum migration lệch, **ứng dụng không khởi động được** |
| Outbox bỏ cuộc sau 8 lần thử mà không báo ai | **tin nhân viên chết**, khách chờ mãi không có trả lời |

Khi sửa hay thêm gì, luôn hỏi: **hỏng thì có ai biết không?** Nếu không —
thêm phép kiểm, thêm nhật ký, hoặc để nó nổ to.

Xanh giả nguy hiểm hơn đỏ giả: đỏ giả thì người ta đi kiểm, xanh giả thì
không ai kiểm.

---

## Lệnh cần biết

```bash
python -m scripts.maintenance.san_sang        # sẵn sàng chạy với khách thật chưa
python -m pytest -q               # ~6360 test, 40–70 phút tuỳ máy, không gọi API model
ruff check .                      # chỉ bắt lỗi, không bắt phong cách
mypy                              # kiểm kiểu agent/ — phải 0 lỗi (pyproject.toml)
```

**Bật Postgres TRƯỚC khi chạy test**, nếu không lượt chạy sẽ bỏ qua hơn
một trăm test — đúng nhóm canh quyền, phiên, phạm vi tầm nhìn và khôi phục
sao lưu:

```bash
docker compose up -d db
```

`pytest` tự dò Postgres ở `127.0.0.1:5433` và dùng nó khi không có
`TEST_DATABASE_URL`; nó tạo CSDL `kt_<ngẫu nhiên>` riêng rồi xoá, không
đụng `marketing_agent`. Không dò được thì cuối lượt có **một khối cảnh báo
đỏ** nói rõ nhóm nào không chạy — trước đây chuyện này chỉ hiện ra dưới
dạng `124 skipped` lẫn giữa mấy nghìn dấu chấm, và "xanh hết" ở mục *Trước
khi báo là xong* trở thành xanh giả. Đặt `KHONG_DUNG_POSTGRES_LOCAL=1` để
tắt phép dò.

Sau khi khởi động máy, dựng cả hệ thống bằng **một lệnh**:

```bash
python -m scripts.deployment.khoi_dong                  # có cổng công khai
python -m scripts.deployment.khoi_dong --khong-tunnel   # chạy nội bộ, không tunnel
```

**Không tunnel vẫn chạy được, và đó là mặc định xuất xưởng**
(`PUBLIC_BASE_URL=http://host.docker.internal:8000` trong `.env.example`).
Zalo cá nhân KHÔNG đi qua tunnel — sidecar gọi thẳng
`127.0.0.1:8000/webhook/native/zalo-personal`; đo được 34/39 tin khách vào
bằng đúng đường ấy. Mất là mất **chiều nhận** của Zalo OA và Facebook, vì
máy chủ của họ cần một địa chỉ công khai để gọi vào. Chiều **gửi** vẫn chạy.

Cờ `--khong-tunnel` trả `.env` về địa chỉ nội bộ, và đó mới là điểm chính:
để nguyên tên miền `trycloudflare` đã chết thì mục "Cổng công khai" đỏ vĩnh
viễn — đỏ thật về kỹ thuật, vô nghĩa về vận hành, và một bảng luôn đỏ là
bảng người ta thôi đọc.

Nó in một dòng cho mỗi tầng và **trả mã thoát khác 0 nếu còn tầng nào
hỏng**. Tên miền tunnel đổi mỗi lần chạy, nên lệnh nhắc dán lại URL webhook
— bỏ bước đó là kênh chết im lặng.

Vì sao cần: hệ thống là **năm tiến trình rời nhau**. Đo được 03.09.2026 —
máy tắt lúc 19:52, bật lại lúc 22:41, **không cổng nào trong
8000/5433/3210/5678 còn nghe**. Ba tiếng đó khách nhắn vào rơi vào hư
không: không lỗi, không nhật ký, và dashboard cũng không chạy để mà hiện
đỏ. `restart: unless-stopped` trong `docker-compose.yml` lo nửa Docker; ba
tiến trình ngoài Docker cần lệnh trên.

Máy tắt là cả hệ thống tắt — không lệnh nào cứu được lúc đó (đo lại
14.09.2026: tắt máy 09:50, gần ba tiếng không nhận tin). Sau khi đăng nhập
lại, task Windows `CanhGacMarketingAgent` (`scripts/maintenance/canh_gac_ngoai.py`, 5
phút một lần) tự dựng lại app và sidecar trong ≤10 phút, **trừ tunnel** —
vẫn phải chạy `khoi_dong` rồi dán lại URL webhook. Nó ghi nhật ký mỗi lần
chạy vào data/canh_gac_ngoai.log; `san_sang` báo khi nó ngừng chạy.

Bật riêng từng tầng khi cần gỡ lỗi:

```bash
docker compose up -d              # Postgres+pgvector (5433) + n8n (5678)
python -m uvicorn agent.main:app --reload --port 8000
python -m scripts.deployment.chay_tunnel                # tunnel công khai + ghi .env
```

Zalo cá nhân cần **sidecar Node chạy riêng** (`connectors/zalo-personal-
sidecar`). Nó KHÔNG nằm trong `docker-compose`, nên không tự lên sau khi
khởi động máy — và tắt nó là một kiểu hỏng im lặng: dashboard hiện "Gián
đoạn", tin nhân viên vào outbox rồi **chết sau tám lần thử**, khách chờ mãi
không có trả lời.

```bash
python -m scripts.integrations.chay_sidecar_zalo          # chạy nền
python -m scripts.integrations.chay_sidecar_zalo --hien   # xem log ngay trên terminal
```

Bật xong vào dashboard → **Kết nối** → **Kiểm tra kết nối**. Phiên cũ tự
khôi phục nếu còn hạn; hết hạn mới phải quét QR lại.

Sau khi cài một **gói kỹ năng** từ dashboard, kiểm ba mảnh của nó đã tới nơi
chưa — **không tốn tiền model**:

```bash
python -m scripts.maintenance.kiem_goi <ten-goi>            # từ khoá, công cụ, tài liệu
python -m scripts.maintenance.kiem_goi <ten-goi> --nhanh    # bỏ lớp tài liệu, không ra mạng
```

Cần vì hướng dẫn, công cụ và tài liệu nằm ở ba chỗ khác nhau, và mảnh nào
hỏng cũng im lặng: agent trả lời như chưa từng có gói, dashboard vẫn hiện
"đang bật". Mã thoát khác 0 khi có mảnh HỎNG.

Sau khi nối một **máy chủ MCP**, kiểm nó đã sống chưa — cũng **không tốn
tiền model**:

```bash
python -m scripts.maintenance.kiem_mcp <ten-may-chu>
```

Nối máy chủ xong rồi gọi tới, hoặc gọi thử một công cụ ĐỌC không tham số
bắt buộc, so công cụ đã lưu với công cụ máy chủ đang khai — mảnh nào lệch
cũng im lặng y hệt gói kỹ năng: dashboard vẫn hiện máy chủ "đang bật" dù
công cụ đã đổi ở phía máy chủ mà chưa Đồng bộ lại. Mã thoát khác 0 khi có
mục HỎNG.

**Lên VPS**: `docs/deployment/len-vps.md` — `trien_khai/cai_vps.sh` cài máy chủ,
`python -m scripts.deployment.chuyen_nha dong_goi` đóng gói cửa hàng máy này (mã hoá),
`python3 -m scripts.deployment.cua_hang nhap` dựng lại trên VPS. Đã diễn tập thật.

**Nhiều cửa hàng chung một ứng dụng Meta / Zalo OA**: `docs/deployment/cong-nen-tang.md`.
Cổng nền tảng (`agent/api/cong_nen_tang.py`) là tiến trình RIÊNG nhận webhook
và lượt quay về sau đăng nhập rồi chia về đúng cửa hàng. Cửa hàng đang qua
cổng thì **không bao giờ** tự khai địa chỉ webhook của ứng dụng về tên miền
mình (có test canh) — làm vậy là cắt tin của mọi cửa hàng khác. Phần này có
test tự động và đã chạy trong Docker sau Caddy trên máy phát triển (25–26.12.2026),
nhưng CHƯA nhận webhook thật của Meta / Zalo và CHƯA chạy với TLS thật.

JavaScript của dashboard viết ở `dashboard/src/`, chia nhóm chức năng theo
`docs/cau-truc-thu-muc.md`, và đóng thành **hai gói** — mỗi gói một danh sách
thứ tự nối, một trang gốc riêng:

| Gói (tệp **sinh ra**) | Thứ tự nối | Trang gốc nạp nó | Dùng khi |
|---|---|---|---|
| `dashboard/app.js` | `dashboard/nguon.json` | `index.html` | mặc định — kho Postgres |
| `dashboard/app-erpnext.js` | `dashboard/nguon-erpnext.json` | `index-erpnext.html` | cửa hàng dùng ERPNext |

Hai gói chỉ khác bộ mã Đơn / Kho: `src/thuong-mai/05*.js` cho gói mặc định,
`src/thuong-mai-erpnext/` (thêm màn Vận chuyển) cho gói ERPNext. Hai bộ khai
trùng tên hàm toàn cục nên không nối chung được; mọi tệp còn lại phải có mặt
ở CẢ HAI danh sách, cùng thứ tự — lệch là bộ đóng gói từ chối. Hai trang gốc
cũng vậy: ngoài các cặp mốc `@thuong-mai:mo` … `@thuong-mai:dong` chúng phải
giống nhau từng byte, sửa phần chung ở trang này thì sửa y hệt ở trang kia.

Máy chủ chọn trang gốc ở **từng yêu cầu** theo chế độ kho (`ERP_LOAI=erpnext`
— `agent/giao_dien.py`, cùng cái chốt mở/khoá bộ route ERPNext); mỗi trang tự
nạp đúng gói của nó. Tab mở sẵn từ trước khi chế độ đổi thì không ai chọn lại
hộ: `/api/toi` báo gói đúng, tab so rồi hiện dải «Tải lại»
(`dashboard/src/nen/01a-goi-lech.js`).

Cả hai gói đều nối nguyên văn, trình duyệt nhận đúng byte đó. Sửa ở `src/` rồi
đóng gói — một lệnh ghi lại cả hai; sửa thẳng `app.js` hay `app-erpnext.js` là
lần đóng gói sau xoá mất (có test canh cả hai chiều, cho cả hai gói):

```bash
python -m scripts.development.dong_goi_dashboard
```

Sinh lại tài liệu **sau khi đổi schema, thêm kỹ năng, hoặc chạy eval** (có
test canh việc này):

```bash
python -m scripts.reporting.sinh_so_do --ghi
python -m scripts.reporting.sinh_thuc_nghiem --ghi
python -m scripts.reporting.sinh_ky_nang --ghi
```

Nghiệm thu **từng chức năng, từng bước** trên app đầy đủ và Postgres thật —
không gọi model, không tốn tiền — rồi sinh `docs/nghiem-thu.md` từ kết quả
chạy (bảng viết tay là bảng người ta điền "đạt" rồi tin là đã đạt):

```bash
TEST_DATABASE_URL=postgresql://... python -m scripts.reporting.sinh_nghiem_thu --ghi
```

Bảng đối chiếu yêu cầu của chủ dự án (`docs/yeu-cau-chuc-nang.md`, phụ lục
khoá luận) nêu tên từng test, route, tab và kịch bản nghiệm thu — bộ sinh
kiểm từng cái có thật. Đổi tên test hay route mà bảng nêu, thêm test vào
tệp bảng trỏ tới, hoặc sinh lại nghiệm thu thì sinh lại bảng (có test canh):

```bash
python -m scripts.reporting.sinh_bang_yeu_cau --ghi
```

Đo chất lượng — **gọi API thật, tốn tiền**, hỏi chủ dự án trước khi chạy:

```bash
python -m scripts.evaluation.sinh_bo_cau_vang     # dựng bộ 56 câu, KHÔNG tốn tiền
python -m scripts.evaluation.eval                 # 56 câu vàng, một lượt
python -m scripts.evaluation.eval tuan_thu        # chỉ nhóm tuân thủ — rẻ hơn nhiều
python -m scripts.evaluation.eval_nhieu_luot      # 12 kịch bản nhiều lượt
python -m scripts.evaluation.eval_nhieu_luot --kho  # kiểm bộ khung, KHÔNG tốn tiền
```

**Chạy `sinh_bo_cau_vang` TRƯỚC.** `data/eval/golden.jsonl` bị `.gitignore`
chặn — đúng, vì khi thay danh mục mẫu bằng hàng thật thì nó chứa giá thật.
Thiếu nó, `scripts.evaluation.eval` lui về `data/eval/golden.example.jsonl` (sinh từ
catalog mẫu bằng cờ `--mau`) và in cảnh báo: số đo khi ấy là trên hàng
mẫu, không phải hàng của shop.

Sửa xong `_BUOC_CHUYEN` hay prompt thì **chạy lại nhóm tuân thủ** rồi sinh
lại `docs/thuc-nghiem.md` — có test canh việc tài liệu đã cũ.

Bảng hàng của cửa hàng không có sáu trường tư vấn (`so_cong_bo`,
`khong_chua`, `hsd_thang`, `cach_dung`, `thoi_diem`, `do_pH`). Thiếu chúng
agent KHÔNG nói sai — nó chuyển người, ở đúng những câu lẽ ra tự trả lời
được, mỗi ngày. Hai script này để người điền nốt:

```bash
python -m scripts.data.sinh_mau_bo_sung           # sinh Excel để người điền
python -m scripts.data.nap_bo_sung_tu_van         # xem trước, KHÔNG ghi
python -m scripts.data.nap_bo_sung_tu_van --ghi   # gộp vào danh mục trong CSDL
```

Tách khỏi `nap_catalog_tu_excel` có chủ ý: bảng giá được xuất lại mỗi lần
đổi giá, phần tư vấn thì viết một lần. Chung một tệp là mỗi lần xuất lại
bảng giá mất sạch phần tư vấn.

---

## Quy ước bắt buộc

**Mỗi ràng buộc phải có test canh.** Không có test thì nó sẽ bị gỡ trong
một lần dọn dẹp nào đó.

**Chú thích giải thích VÌ SAO, không giải thích LÀM GÌ.** Mã đã nói nó làm
gì. Phần đáng ghi lại là lý do — nhất là lý do KHÔNG làm theo cách hiển
nhiên hơn.

**Đừng gõ số vào tài liệu.** `docs/kien-truc.md` và `docs/thuc-nghiem.md`
được **sinh ra** từ mã và dữ liệu. Sửa tay là lần sau bị ghi đè, và có test
bắt việc file đã cũ.

**Bí mật không bao giờ in ra màn hình:**

```bash
python -m scripts.setup.sinh_token MCP_TOKEN
```

Không dùng `python -c "...print(token)"` — nó để lại bí mật trong lịch sử
terminal và trong ảnh chụp màn hình.

**Route mới PHẢI khai quyền.** `agent/security/quyen.py` giữ danh mục 60 quyền,
và `kiem_moi_route_co_quyen(app)` chạy lúc khởi động: route nào dưới `/api`
hay `/tich-hop` chưa có `Depends(can_quyen("..."))` và cũng không nằm trong
`MIEN_TRU` thì **máy chủ không lên**.

```python
@router.get("/bao-cao-moi")
async def bao_cao_moi(_q: dict = Depends(can_quyen("bao_cao.doc"))) -> dict:
```

Cố ý hỏng-đóng. Gắn `Depends` từng endpoint là cơ chế hỏng-MỞ — quên một
cái là cái đó phơi ra, không ai báo. Dời chốt sang lúc khởi động giữ được
tính hỏng-đóng mà vẫn để quyền nằm ngay cạnh endpoint.

Tên quyền lạ thì `KeyError` ngay lúc import, cũng không khởi động được.
Thêm quyền mới vào `QUYEN` rồi mới dùng được.

Gỡ quyền thì chuyển tên sang `QUYEN_DA_GO`, đừng chỉ xoá: dòng cũ trong
`vai_tro_quyen` không cần xoá (mọi chỗ đọc đều lọc theo `QUYEN`), nhưng tên
ấy **không bao giờ được dùng lại** — có test canh cả hai.

**Lỡ tự khoá mình ra ngoài thì vào lại thế nào.** API chặn ba ngả dẫn tới
chỗ "không còn ai có `nguoi_dung.sua`", nhưng nếu bằng cách nào đó vẫn xảy
ra — sửa tay trong CSDL, hoặc khoá đúng tài khoản quản trị cuối cùng:

```bash
docker compose exec db psql -U agent -d marketing_agent -c \
  "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) \
   SELECT nd.id, vt.id FROM nguoi_dung nd, vai_tro vt \
   WHERE nd.ten_dang_nhap = 'TEN_CUA_BAN' AND vt.ten = 'Quản trị' \
   ON CONFLICT DO NOTHING;"
```

Ghi ở đây vì không có mục này thì sự cố ấy là sự cố không lối thoát, và nó
xảy ra đúng vào lúc không ai còn vào được dashboard để đọc hướng dẫn.

**Không chép mã nguồn AGPL (như ZaloCRM) vào repo.** Giấy phép AGPL-3.0 buộc
công bố toàn bộ mã nguồn nếu gộp chung; tích hợp ZaloCRM cũ (cùng submodule)
đã gỡ bỏ hoàn toàn, hệ thống chạy độc lập bằng các kênh native. Xem
`docs/architecture/co-so-ly-thuyet.md` mục 10.

---

## Thứ KHÔNG đi theo repo

Chạy `python -m scripts.maintenance.san_sang` để biết còn thiếu gì. Ba thứ này cố ý
không lên GitHub:

| | Lấy lại thế nào |
|---|---|
| `.env` | `cp .env.example .env` rồi điền `GCP_PROJECT_ID` |
| `data/knowledge/` | có bản `.example`, dùng ngay được |
| Dữ liệu Postgres (gồm danh mục sản phẩm) | `scripts/maintenance/sao_luu.py` |

**Khi viết mã đọc các file này, LUÔN có đường lui sang bản `.example`.**
Đã có hai lỗi vì quên điều đó — xem bảng "hỏng im lặng" ở trên.

---

## Trước khi báo là xong

1. `python -m pytest -q` — phải xanh hết
2. `ruff check .` và `mypy` — phải sạch
3. Đổi schema hoặc chạy eval thì **sinh lại tài liệu**
4. Sửa thứ đọc dữ liệu không-đi-theo-repo thì **thử trên bản clone sạch**
   (CI có job `clone-sach` làm việc này, nhưng biết sớm thì tốt hơn)

Đừng nói "đã xong" khi chưa chạy lệnh và nhìn kết quả.

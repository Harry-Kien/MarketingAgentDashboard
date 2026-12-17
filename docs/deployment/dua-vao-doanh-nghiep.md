# Đưa hệ thống vào doanh nghiệp

Tài liệu này trả lời đúng một câu: **còn thiếu gì trước khi một doanh
nghiệp thật dùng được.** Nó cố ý nói cả phần chưa xong, vì phần chưa xong
mới là thứ gây tai nạn.

---

## Đã đủ

> **Đừng gõ số vào bảng này.** Con số thật nằm ở
> [`thuc-nghiem.md`](../thuc-nghiem.md), được **sinh ra** từ `data/eval/`. Bảng
> dưới chỉ trỏ sang đó.
>
> Repo này đã có bằng chứng vì sao: đã từng có ba con số khác nhau cho cùng
> một phép đo, nằm ở ba file khác nhau, và không con nào khớp với lịch sử
> các lần chạy mà chính file đó kể lại. Có `tests/unit/platform/test_dua_vao_doanh_nghiep.py`
> canh việc này — gõ điểm bộ vàng vào đây là test đỏ.

| | Bằng chứng |
|---|---|
| Chất lượng tư vấn | xem [`thuc-nghiem.md` mục 2](../thuc-nghiem.md) — số lần chạy, tỉ lệ bỏ sót chuyển người và từ cấm kèm khoảng tin cậy, sinh từ dữ liệu |
| Giọng văn | 0,05 dấu hiệu lộ bot mỗi câu · 95% câu sạch |
| Độ phủ tri thức | 29/31 khớp tốt · 0 câu không có căn cứ |
| Kiểm thử | `pytest -q` — chạy tự động mỗi push, có cả job trên bản clone sạch |
| Bảo vệ truy cập | 17/17 endpoint chặn khi chưa đăng nhập |
| Dữ liệu cá nhân | Nghị định 13/2023 — quyền biết, quyền xoá, thời hạn lưu |
| Kho hàng | tồn kho sống, khoá hàng khi trừ, sổ biến động |
| Đa kênh | Zalo cá nhân, Zalo OA, Messenger, Instagram, WhatsApp, web chat — kết nối gốc, cùng một agent |
| Sao lưu | `scripts/maintenance/sao_luu.py` |
| Giám sát | canh gác trong tiến trình + `scripts/maintenance/canh_gac_ngoai.py`, báo qua webhook |
| Chống dò mật khẩu | khoá tạm sau 8 lần sai trong 15 phút |
| Hàng đợi trực | xếp chờ-lâu-nhất-trước, báo động khi có người chờ quá 30 phút |
| Giờ làm việc | ngoài giờ không hứa suông với khách, không báo động vô ích |

---

## Kiểm bằng máy, đừng kiểm bằng trí nhớ

```bash
python -m scripts.maintenance.san_sang
```

Bảy việc dưới đây là văn xuôi, và văn xuôi thì người ta đọc một lần rồi tin
là mình đã làm. Đúng chuyện đó đã xảy ra ngay trong dự án này: bảng "Đã đủ"
ghi *sao lưu: `scripts/maintenance/sao_luu.py`* trong khi **không có lịch nào gọi nó**,
và `CANH_GAC_WEBHOOK` để trống nhiều ngày — tức là toàn bộ hệ thống báo
động ghi vào hư không.

Lệnh trên kiểm từng việc và trả về ba mức: **CHẶN** (chạy thật là gây hại)
· **cảnh báo** (chạy được nhưng sẽ đau) · **đủ**. Nó không bao giờ báo xanh
vì "không kiểm được" — dịch vụ đang tắt thì nó nói rõ là chưa kiểm.

---

## Bắt buộc làm trước khi chạy thật

### 1. Đổi mọi bí mật mặc định

```bash
python -m scripts.setup.sinh_token MCP_TOKEN
python -m scripts.setup.sinh_token WEBHOOK_SECRET
```

Hai lệnh trên sinh bí mật và ghi **thẳng vào `.env`, không in ra màn hình
lần nào**. Cách quen thuộc `python -c "...print(token)"` để lại bí mật
trong lịch sử cuộn terminal, lịch sử lệnh ghi ra đĩa, và — đã xảy ra hai
lần trong chính dự án này — trong ảnh chụp màn hình rồi gửi đi.

Kiểm còn giá trị mặc định nào không:

```bash
python -m scripts.maintenance.san_sang
```

Bắt buộc đổi: `WEBHOOK_SECRET`, mật khẩu Postgres, `CREDENTIAL_MASTER_KEYS`,
và mật khẩu tài khoản quản trị. Bí mật mặc định trong tài liệu công khai không
phải bí mật.

### 2. Bật HTTPS và cookie an toàn

```
COOKIE_BAO_MAT=true
```

Không bật thì cookie phiên đi qua mạng ở dạng thường — ai bắt được gói tin
là vào được dashboard. Đặt hệ thống sau Caddy hoặc Nginx có chứng chỉ.

**Chỉ bật sau khi đã có HTTPS thật.** Bật khi còn chạy `http://localhost`
thì trình duyệt không gửi cookie và không ai đăng nhập được.

### 3. Đóng cổng không cần mở ra ngoài

Mọi dịch vụ nội bộ (Postgres `5433`, n8n `5678`, sidecar Zalo cá nhân `3210`)
chỉ được nghe trên `127.0.0.1`, không mở ra mạng LAN. Kiểm:

```bash
netstat -ano | findstr LISTENING | findstr "3210 5433 5678 8000"
```

Chỉ cổng của lớp proxy được ra ngoài. Mọi thứ khác chỉ `127.0.0.1`.

### 4. Tạo tài khoản cho từng người, không dùng chung

```bash
python -m scripts.setup.tao_tai_khoan admin "mật khẩu mạnh" --quan-tri
python -m scripts.setup.tao_tai_khoan lan "mật khẩu khác"
```

Dùng chung một tài khoản thì nhật ký ghi "ai xoá dữ liệu khách" thành vô
nghĩa. Vai `nhan_vien` cho người trực; `quan_tri` chỉ cho người thật sự cần
xoá dữ liệu và đổi cấu hình.

### 5. Đặt sao lưu tự động

`scripts/maintenance/sao_luu.py` đã có nhưng **chưa ai gọi nó theo lịch**. Đặt Task
Scheduler (Windows) hoặc cron chạy hằng ngày, và **thử phục hồi một lần** —
bản sao lưu chưa từng phục hồi thử thì chưa phải bản sao lưu.

### 6. Thay ảnh sản phẩm

44 ảnh hiện tại do model sinh. `manifest.json` ghi rõ *"KHÔNG phải ảnh chụp
sản phẩm thật"*. Bán hàng bằng ảnh không phải sản phẩm mình bán là quảng
cáo sai sự thật.

### 7. Sửa nội dung cho đúng doanh nghiệp mình

`data/knowledge/chinh-sach-thuong-mai.md` và `van-chuyen-doi-tra.md` là
chính sách tôi **đặt ra cho thương hiệu hư cấu**. Phí ship, thời hạn đổi
trả, quy trình xuất hoá đơn của bạn gần như chắc chắn khác.

Sửa xong chạy `python -m scripts.data.ingest`.

---

## Còn hở, chưa làm

### Zalo cá nhân là vùng xám điều khoản

Sidecar Zalo cá nhân điều khiển một nick Zalo cá nhân. Điều khoản của Zalo không cho
phép điều này. Rủi ro thật là **khoá nick**, và nick khoá thì mất luôn lịch
sử hội thoại với khách.

Đường đúng cho production: **Zalo OA**. Nhờ lớp `ChannelAdapter`, đổi sang
OA không đụng agent, RAG hay dashboard — chỉ thêm một lớp con.

### Chưa có chăm sóc chủ động

Agent chỉ trả lời khi được hỏi. Không theo khách im lặng, không hỏi thăm
sau khi giao hàng, không nhắc hết hạn dùng.

**Không được làm mảng này trước khi chuyển sang Zalo OA.** Trả lời khi
khách nhắn trước thì còn giống người dùng thật; chủ động gửi đi hàng trăm
tin từ một nick cá nhân thì đúng định nghĩa hành vi mà Zalo dò tìm. Và nick
khoá thì mất luôn toàn bộ lịch sử hội thoại — mất chính tài sản mà hồ sơ
khách đang gây dựng.

### Chất lượng tư vấn chỉ đo được "không sai", chưa đo được "khuyên hay"

Bộ nhiều lượt **đã chạy** — kết quả ở [`thuc-nghiem.md` mục 3](../thuc-nghiem.md).
Nhưng cả hai tầng đo đều chấm bằng **khớp từ khoá**, trên **dữ liệu hư cấu**,
và trên **một model tại một thời điểm**. Chúng chứng minh agent không gây tai
nạn; chúng không chứng minh agent tư vấn giỏi. Lời khuyên có hợp với da khách
hay không thì phải người trong nghề đọc mới biết — và chưa có số liệu nào từ
khách hàng thật.

```bash
python -m scripts.evaluation.eval_nhieu_luot --kho   # kiểm bộ khung, không tốn tiền
python -m scripts.evaluation.eval_nhieu_luot         # chạy thật, tốn tiền
```

### Một máy, không có phương án khi máy hỏng

Toàn bộ chạy trên một máy: Postgres, agent, n8n, sidecar Zalo cá nhân. Ổ cứng hỏng
là dừng toàn bộ. Với tiệm nhỏ thì chấp nhận được nếu có sao lưu; với doanh
nghiệp lớn hơn thì cần tách CSDL ra dịch vụ có sao lưu sẵn.

---

## Kết luận thẳng

**Dùng được cho một doanh nghiệp nhỏ** — tiệm mỹ phẩm, 2–5 nhân viên trực,
vài chục tới vài trăm khách mỗi ngày — **sau khi làm xong 7 việc ở trên.**

Chưa dùng được cho quy mô lớn hơn, và chưa nên chạy trên Zalo cá nhân dài
hạn.

Điều quan trọng nhất không phải danh sách trên, mà là: hệ thống này **nói
thật về giới hạn của chính nó**. Agent chuyển người khi vượt thẩm quyền,
chặn nội dung sai luật quảng cáo, không cho bán quá tồn kho, và không đăng
gì lên trang công khai khi chưa có người duyệt.

Một hệ thống biết dừng đúng lúc đáng tin hơn một hệ thống làm được nhiều
việc hơn.
# Vận hành tài khoản kênh và kho bí mật

Trước khi nối tài khoản Zalo/Meta/WhatsApp thật, phải cấu hình
`CREDENTIAL_MASTER_KEYS` và `CREDENTIAL_ACTIVE_KEY_VERSION`. Master key không
được lưu trong PostgreSQL, log, ảnh chụp màn hình hoặc git. Sao lưu key vào kho
bí mật của doanh nghiệp và kiểm phục hồi trên môi trường thử.

Quy trình xoay key:

1. thêm version mới vào `CREDENTIAL_MASTER_KEYS`, vẫn giữ mọi version cũ;
2. đổi `CREDENTIAL_ACTIVE_KEY_VERSION` sang version mới và khởi động lại;
3. rotate/reencrypt credential từng account, kiểm `python -m scripts.maintenance.san_sang`;
4. chỉ bỏ key cũ khi truy vấn `credential_secrets.key_version` không còn dòng
   nào dùng version đó và backup/restore drill đã qua.

Nếu account chuyển `reauth_required`, dừng tự động gửi, yêu cầu quản trị đăng
nhập lại và chỉ bật sau health check. Disable account không xóa lịch sử; nó chỉ
chặn adapter gửi/nhận để audit và Customer 360 còn nguyên.

---

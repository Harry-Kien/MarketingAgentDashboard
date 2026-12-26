# Cổng nền tảng — một ứng dụng Meta / Zalo OA cho mọi cửa hàng

Dành cho người VẬN HÀNH dịch vụ nhiều cửa hàng (`docs/deployment/trien-khai-saas.md`).
Chạy một cửa hàng thì không cần tài liệu này.

## Nó giải quyết việc gì

Không có cổng, mỗi cửa hàng phải tự tạo ứng dụng nhà phát triển ở Meta và
Zalo, tự khai địa chỉ callback và webhook theo tên miền của mình. Chủ cửa
hàng không làm được việc ấy, và đó là chỗ họ bỏ cuộc.

Có cổng, bạn tạo ứng dụng **một lần**. Chủ cửa hàng mở **Kết nối** → chọn
Facebook → bấm **Đăng nhập Facebook** → chọn Trang. Xong.

```
Meta / Zalo ──webhook──► cổng (noi.ten-mien.vn) ──► cskh-<mã>-app
Trình duyệt sau đăng nhập ──► cổng ──302──► https://<tên miền cửa hàng>
```

Vì sao phải có một tiến trình đứng giữa: Meta và Zalo cho mỗi ứng dụng đúng
**một** địa chỉ webhook và chỉ nhận địa chỉ quay về đã khai sẵn, còn mỗi cửa
hàng là một container với tên miền riêng.

| Kênh | Qua cổng |
|---|---|
| Facebook, Instagram (qua Trang), Zalo OA | có |
| WhatsApp | chưa — dùng chung ứng dụng cho WhatsApp cần Embedded Signup; cửa hàng vẫn tự khai trong màn Kết nối |
| Telegram, Web chat, Zalo cá nhân | không cần — vốn đã nối ngay trong một màn hình |

## Điều kiện phía Meta — đọc trước khi làm

Ứng dụng dùng chung phục vụ Trang **không thuộc** chủ ứng dụng. Với Meta
điều đó nghĩa là ứng dụng phải qua **xét duyệt ứng dụng** cho các quyền đang
xin và **xác minh doanh nghiệp**. Mã không thay được bước này. Cách nộp cho
ít bị trả về: `docs/deployment/noi-kenh-nhanh.md`, mục "Nếu phải nộp xét duyệt".

Trong lúc chờ duyệt, mọi thứ ở dưới vẫn dựng và thử được với tài khoản có
vai trò trong ứng dụng (quản trị viên, nhà phát triển, người thử).

## Dựng — sáu bước

**1. DNS.** Trỏ một tên miền riêng cho cổng (ví dụ `noi.ten-mien.vn`) về máy chủ.

**2. Bật cổng.**

```bash
python3 -m scripts.deployment.cua_hang cong bat --ten-mien noi.ten-mien.vn
```

Lệnh thêm cấu hình cổng vào `trien_khai/.env.nen`, sinh sẵn verify token, thêm
tên miền vào Caddy và dựng container `cskh-cong`.

**3. Điền ứng dụng.** Mở `trien_khai/.env.nen`, điền bốn dòng:

```
CONG_META_APP_ID=
CONG_META_APP_SECRET=
CONG_ZALO_OA_APP_ID=
CONG_ZALO_OA_SECRET_KEY=
```

Bí mật ứng dụng **không** nhận qua dòng lệnh — nó sẽ nằm lại trong lịch sử
shell. Chỉ dùng Meta thì để trống hai dòng Zalo, và ngược lại. Điền xong chạy
lại đúng lệnh ở bước 2 để cổng nhận bí mật.

**4. Khai địa chỉ của cổng trong ứng dụng Meta.**

| Ở đâu trong Meta App Dashboard | Giá trị |
|---|---|
| Facebook Login → Valid OAuth Redirect URIs | `https://noi.ten-mien.vn/noi/meta/callback` |
| Webhooks → Callback URL (đối tượng Page và Instagram) | `https://noi.ten-mien.vn/webhook/native/meta` |
| Webhooks → Verify Token | giá trị `CONG_META_VERIFY_TOKEN` trong `.env.nen` |
| Webhooks → trường đăng ký | `messages`, `messaging_postbacks`, `messaging_handovers`, `feed` |

**5. Khai địa chỉ của cổng trong ứng dụng Zalo.** Zalo từ chối địa chỉ
webhook cho tới khi tên miền được **xác thực**, nên làm việc ấy trước:

1. Zalo Developers → ứng dụng → *Xác thực domain*, nhập tên miền của cổng,
   chọn xác thực bằng tệp và tải `zalo_verifier….html` về.
2. Trên máy chủ, đặt tệp vào thư mục cổng phục vụ (`cong bat` đã tạo sẵn nó
   với quyền đọc đúng) — giữ nguyên tên tệp, không cần khởi động lại cổng:

   ```bash
   cp zalo_verifierXXXX.html trien_khai/cong/xac_thuc/ && chmod 644 trien_khai/cong/xac_thuc/*.html
   curl -fsS https://noi.ten-mien.vn/zalo_verifierXXXX.html    # phải ra nội dung tệp
   ```

   Ra 404 thì xem `docker logs cskh-cong`: cổng nói rõ khi tệp có đó mà không
   trả được (sai quyền đọc, lớn hơn 64 KiB, là liên kết).
3. Quay lại Zalo bấm *Xác thực*, rồi mới khai hai địa chỉ dưới.

| Ở đâu trong Zalo Developers | Giá trị |
|---|---|
| Official Account → Đường dẫn Callback | `https://noi.ten-mien.vn/noi/zalo-oa/callback` |
| Webhook → Webhook URL | `https://noi.ten-mien.vn/webhook/native/zalo-oa` |

**6. Cửa hàng.** Cửa hàng tạo SAU khi bật cổng được nối sẵn:

```bash
python3 -m scripts.deployment.cua_hang tao shopa --ten "Shop A" --ten-mien shopa.ten-mien.vn
```

Cửa hàng đã có từ trước thì nối có chủ ý:

```bash
python3 -m scripts.deployment.cua_hang cong noi shopa
```

`cong noi` ghi ứng dụng dùng chung vào `.env` của cửa hàng. Cặp App ID / bí mật
ở bước 3 còn thiếu thì lệnh in `CẢNH BÁO`, nói rõ khoá nào trống và thoát mã 1
— cửa hàng khi ấy mới có khoá cổng, chưa dùng chung ứng dụng nào. Trang mà cửa hàng
ấy đã nối bằng ứng dụng **riêng** phải đăng nhập lại để chuyển sang ứng dụng
dùng chung. Vì lý do đó cửa hàng `nhap` từ máy cũ không tự được nối. Lệnh từ
chối cửa hàng đang tạm dừng — nối là dựng lại app, tức là cho nó chạy lại.

Đổi App ID hay bí mật ứng dụng trong `.env.nen` về sau thì chạy lại `cong bat`
**và** `cong noi` cho từng cửa hàng. Sót một cửa hàng thì chữ ký cổng ký không
còn khớp ở cửa hàng ấy: `cua_hang_hong` tăng và nền tảng được báo gửi lại cho
tới khi bạn nối lại.

Cửa hàng nhận ra ứng dụng dùng chung bằng cách so App ID đang dùng với
`CONG_META_APP_ID` / `CONG_ZALO_OA_APP_ID` trong `.env` của nó (lệnh trên ghi
sẵn). Chủ cửa hàng nhập một App ID **khác** ở *Thiết lập nền tảng* thì kênh ấy
quay lại đường "ứng dụng riêng": đăng nhập và webhook về thẳng tên miền cửa hàng.

## Theo dõi

```bash
python3 -m scripts.deployment.cua_hang cong trang_thai
```

In số cửa hàng, số tuyến, các bộ đếm và cổng đã sẵn sàng chưa; mã thoát khác
0 khi có điều cần người xem (tin không ai nhận, cửa hàng không lên, chữ ký
hay khoá bị từ chối, cổng thiếu bí mật hoặc không đọc được sổ). Bộ đếm tính từ
lần cổng khởi động gần nhất.

| Bộ đếm | Nghĩa |
|---|---|
| `da_chuyen` | đã giao cho cửa hàng |
| `khong_tuyen` | webhook của Trang/OA chưa cửa hàng nào khai, hoặc cửa hàng giữ nó đang tạm dừng — **tin không được giao** |
| `cua_hang_hong` | cửa hàng không trả lời, trả 5xx, quá tải, hoặc **không nhận chữ ký của cổng** (bí mật ứng dụng hai bên lệch nhau) — cổng đã báo nền tảng gửi lại |
| `cua_hang_ngat` | một cửa hàng hỏng **liên tục quá 10 phút** trên cùng một đường nhận (Meta và Zalo OA tính riêng): cổng vẫn thử giao nhưng THÔI báo nền tảng gửi lại thay cho nó, để lô chung không kéo webhook của các cửa hàng khác vào vòng gửi lại. Tin của cửa hàng ấy trong lúc này **mất** — `docker logs cskh-cong` nói cửa hàng nào; chạy `cua_hang kiem`, và `cong noi <mã>` nếu vừa đổi bí mật ứng dụng |
| `cua_hang_tu_choi` | cửa hàng trả 4xx khác (tài khoản vừa tắt, sự kiện không hợp lệ) |
| `khong_ho_tro` | loại sự kiện cổng không chia (ví dụ WhatsApp) |
| `chu_ky_sai` | webhook Meta mang chữ ký không khớp — cổng trả 401. Tăng đều là `CONG_META_APP_SECRET` gõ sai hoặc đã đổi phía Meta: **mọi** tin Meta đang bị từ chối |
| `khong_chu_ky` | yêu cầu tới đường webhook Meta mà không mang chữ ký — không phải Meta gửi (máy quét Internet). Chỉ để biết, **không** làm đỏ lệnh |
| `zalo_chu_ky_sai` | cửa hàng trả 401 cho một sự kiện Zalo OA. Cổng không kiểm chữ ký Zalo (cửa hàng kiểm), nên mã này nói về người gửi chứ không nói về cửa hàng: cổng **không** báo gửi lại và **không** tính vào chuỗi hỏng của bộ ngắt. Tăng đều là OA Secret Key lưu ở cửa hàng lệch với Zalo — tin của OA ấy đang mất; lẻ tẻ là người lạ gõ vào cổng. `docker logs cskh-cong` nói cửa hàng nào |
| `khoa_sai` | một cửa hàng khai tuyến bằng khoá cổng không khớp sổ — nối lại nó bằng `cong noi` |
| `mat_so` | webhook hoặc lời khai tới lúc cổng không đọc được sổ cửa hàng — cổng trả 503 |

Dòng "sẵn sàng" có hai mục: `meta` (cổng đã có bí mật ứng dụng và verify
token) và `so` (đọc được sổ cửa hàng). Một trong hai là "chưa" thì cổng đang
từ chối tin dù container vẫn `healthy`.

Nhật ký cổng (`docker logs cskh-cong`) có giờ và mức. Các dòng từ chối được
ghi **thưa** — mỗi loại một dòng một phút, kèm số lần đã gộp — để một lượt
quét từ ngoài không làm đầy đĩa. Muốn con số thì đọc bộ đếm, không đếm dòng.

Phía cửa hàng, màn **Kết nối** có thêm dòng điều kiện **Cổng nền tảng**: đỏ
khi cửa hàng không khai được tuyến, khi cổng chưa xác nhận được quyền của nó
với một Trang, hoặc khi một Trang của nó đang được cửa hàng khác nhận tin.

Cổng không đọc được sổ cửa hàng (`trien_khai/cong/cua_hang.json` mất, hỏng
lúc khởi động, hoặc sai quyền đọc) thì trả 503 cho mọi webhook — nền tảng gửi lại sau — chứ
không coi mọi Trang là vô chủ.

## Cách nó giữ tin không lọt nhầm cửa hàng

- **Muốn có tuyến phải chứng minh quản trị Trang.** Cửa hàng tự khai mã Trang,
  nên lời khai suông không đủ: với Trang/OA chưa có tuyến, cửa hàng nộp token
  của chính Trang/OA ấy và cổng hỏi thẳng Meta / Zalo token đó thuộc về ai.
  Không khớp mã thì không có tuyến. Một quản trị viên cửa hàng tạo tay tài
  khoản mang mã Trang của người khác sẽ dừng ở đây.
- **Tuyến do cửa hàng khai, bằng khoá riêng.** Mỗi cửa hàng có một khoá cổng
  riêng; cổng chỉ giữ dấu SHA-256 của nó. Cửa hàng khai TOÀN BỘ tuyến của mình
  hai phút một lần và ngay sau khi nối, bật, tắt, xoá tài khoản. Tuyến đã giữ
  thì khai lại không cần token — bình thường không token nào rời kho bí mật.
- **Đã có chủ thì không đổi chủ.** Một Trang đang thuộc cửa hàng A thì lời khai
  của cửa hàng B bị từ chối và B thấy dòng đỏ. Cửa hàng **tạm dừng** vẫn giữ
  tuyến (cổng chỉ không gửi vào nó); cửa hàng **đã xoá** thì nhả — Trang của nó
  nối được sang cửa hàng khác, vẫn phải qua bước chứng minh ở trên.
- **Cửa hàng vẫn tự kiểm chữ ký.** Cổng kiểm chữ ký Meta lúc vào, tách lô theo
  cửa hàng rồi ký lại; sự kiện Zalo được chuyển nguyên byte. Cửa hàng không
  phải tin lời cổng.
- **Đường khai tuyến không ra Internet.** Caddy trả 404 cho `/tuyen` và
  `/trang-thai`; cửa hàng gọi chúng qua mạng Docker.
- **Đích sau đăng nhập lấy từ sổ.** Cổng chỉ chuyển trình duyệt về tên miền
  có trong `trien_khai/cong/cua_hang.json` do mặt phẳng điều khiển sinh.
- **Cổng không ghi nhật ký truy cập.** Dòng truy cập mang cả query — tức là mã
  cấp quyền OAuth và verify token.

## Giới hạn đã biết

- **Token dùng làm bằng chứng đi qua mạng Docker nội bộ không mã hoá**, từ
  cửa hàng tới cổng, đúng một lần cho mỗi Trang mới. Cổng không lưu và không
  ghi nó. Cùng mức tin cậy với kết nối CSDL giữa các container trên máy ấy.
- **Bí mật ứng dụng nằm trong `.env` của từng cửa hàng.** Cửa hàng cần nó để
  đổi mã cấp quyền và kiểm chữ ký. Mọi container đều do bạn vận hành; đừng cấp
  quyền shell vào máy chủ cho chủ cửa hàng.
- **Bảng tuyến là bản chép.** Mất volume `cong_du_lieu` thì trong tối đa hai
  phút các cửa hàng khai lại (kèm bằng chứng, vì tuyến không còn). Trong
  khoảng đó webhook tới bị đếm vào `khong_tuyen`; Facebook được vòng lấy bù
  của cửa hàng kéo về sau, Zalo OA và Instagram thì không. Zalo OA đang cần
  đăng nhập lại thì không tự lấy lại được tuyến cho tới khi đăng nhập lại.
- **Một bản cổng.** Bộ đếm nằm trong bộ nhớ và bảng tuyến là SQLite; đừng chạy
  hai bản cổng song song.

## Đã kiểm tới đâu

Đã kiểm: test tự động cho cổng, phía cửa hàng và lệnh triển khai; cổng chạy
như một tiến trình thật, gõ bằng HTTP thật; và hai lượt (25 và 26.12.2026)
cổng chạy **trong Docker sau Caddy** trên máy phát triển, dựng bằng đúng các
lệnh `cua_hang khoi_tao`, `cong bat`, `tao`, `cong noi`, `khoi_dong_lai` dưới
umask 077 — xác minh webhook, kiểm và ký lại chữ ký Meta, tách lô theo cửa
hàng, chuyển nguyên byte sự kiện Zalo, chuyển hướng sau đăng nhập, bảng tuyến
còn nguyên sau khi dựng lại container, sổ mất hoặc sai quyền thì trả 503 rồi
tự chạy lại khi sổ về, Caddy chặn `/tuyen` và `/trang-thai` với mọi biến thể
đường dẫn, nhật ký Caddy không còn query hay header khi cửa hàng/cổng chết,
tệp xác thực Zalo tải được qua Caddy, và cửa hàng vừa `tao` khai được tuyến
ngay lượt đầu. Lượt đầu cổng gọi **thật** tới Meta và Zalo với một token bịa
và từ chối cấp tuyến đúng như thiết kế.

**Chưa kiểm:** webhook thật do Meta / Zalo gửi; chứng chỉ TLS thật (hai lượt
Docker dùng CA nội bộ của Caddy); Zalo thật tải tệp xác thực tên miền; app
cửa hàng **thật** nhận chữ ký cổng ký lại (cần một Trang đã nối — mới kiểm
bằng cửa hàng giả tự tính HMAC); và chiều ngược lại của bước chứng minh — một
token **thật** của Trang được chấp nhận (mới kiểm với Graph giả). Lần dựng
đầu tiên nên làm trên một cửa hàng thử, và
kiểm từng dòng: đăng nhập quay về đúng cửa hàng, dòng **Cổng nền tảng** ở
cửa hàng xanh (đỏ kèm "chưa chứng minh được quyền" là bước hỏi nền tảng không
qua), `cong trang_thai` có tuyến,
nhắn một tin vào Trang thấy `da_chuyen` tăng và tin hiện ở mục Hội thoại.

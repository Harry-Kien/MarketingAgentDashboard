# Nối kênh nhanh: kênh nào dùng được ngay, kênh nào phải chờ

Tài liệu này trả lời một câu hỏi vận hành: **muốn nhận tin khách càng sớm
càng tốt thì nối kênh nào trước, và kênh nào đang chờ người khác duyệt.**

Phần về Meta dựa trên tài liệu chính thức của Meta đọc ngày 23–24.12.2026
(đường dẫn ở cuối). Chỗ nào tài liệu không nói thẳng, hoặc hai trang nói
khác nhau, tài liệu này **ghi rõ là chưa chắc** và đưa cách tự kiểm — không
đoán thay bạn.

## Tóm tắt

| Kênh | Chờ ai duyệt? | Cần địa chỉ HTTPS công khai? | Ghi chú |
|---|---|---|---|
| **Telegram** | Không | Không | Tạo bot là dùng được. Hệ thống tự kéo tin về. |
| **Web chat** | Không | Khi chạy thật thì có (website của bạn phải gọi tới được máy chủ) | Dán một đoạn mã vào website. |
| **Zalo cá nhân** | Không | Không | Không chính thức — Zalo có thể hạn chế tài khoản. |
| **Instagram** | Theo Meta: không, nếu ứng dụng chỉ phục vụ doanh nghiệp của chính bạn | Có | Xem mục Meta. |
| **Facebook Messenger** | Thử với người có vai trò trong ứng dụng: không. Nhận tin từ **mọi khách**: tài liệu Meta **mâu thuẫn**, có thể phải xét duyệt | Có | Xem mục Meta — phải tự thử. |
| **WhatsApp** | Tài liệu không nói thẳng cho trường hợp tự dùng | Có | Có giới hạn số người nhận khi mới mở. |
| **Zalo OA** | Theo quy trình của Zalo | Có | Ngoài phạm vi tài liệu này. |

Muốn có kênh chạy **trong hôm nay** mà không phụ thuộc ai: Telegram và Web
chat. Hai kênh ấy nối xong thì cả hệ thống (AI trả lời, chuyển người, lên
đơn, SLA) chạy đủ như mọi kênh khác.

## 1. Telegram — khoảng hai phút

1. Mở Telegram, nhắn **@BotFather** lệnh `/newbot`, đặt tên và tên đăng
   nhập cho bot. BotFather trả về một **bot token** dạng `123456789:AA…`.
2. Dashboard → **Kết nối** → **+ Thêm tài khoản** → **Telegram** → dán token
   → **Nối bot**. Hệ thống hỏi Telegram ngay và báo tên bot nếu token đúng.
3. Nhắn thử cho bot từ một tài khoản Telegram khác. Tin vào hộp thư chung.

Điều cần biết:

- **Khách phải nhắn trước.** Bot Telegram không tự mở được cuộc trò chuyện
  với người chưa từng nhắn cho nó. Khách chặn bot thì lệnh gửi báo rõ lý do.
- **Mỗi bot chỉ một nơi nhận tin.** Dùng chung token với phần mềm khác, hoặc
  chạy hai bản hệ thống cùng một bot, là hai nơi giành tin của nhau. Hệ
  thống phát hiện và chuyển tài khoản sang *Gián đoạn* kèm lý do. Nếu bot còn
  webhook đặt từ hệ khác, hệ thống gỡ **một lần** và ghi nhật ký.
- **Token bị lộ hoặc thu hồi:** ở @BotFather dùng `/mybots` → chọn bot → *API
  Token* → *Revoke*, rồi vào tài khoản trên dashboard bấm **Dán bot token
  mới**. Hội thoại và lịch sử giữ nguyên.
- **Nhóm:** thêm bot vào nhóm thì mặc định bot chỉ thấy lệnh và tin trả lời
  nó (chế độ riêng tư của Telegram). Muốn bot đọc mọi tin trong nhóm: ở
  @BotFather dùng `/setprivacy` → *Disable*.
- Tệp khách gửi lớn hơn 20 MB thì Telegram không cho bot tải về; tin vẫn
  vào, tệp hiện là không tải được.

Không cần tunnel, không cần dán URL webhook ở đâu. Đó là lý do kênh này
không chết im lặng khi tên miền tunnel đổi.

## 2. Meta (Facebook, Instagram, WhatsApp)

### Điều chắc chắn

- **Không có đường tắt kỹ thuật qua mặt xét duyệt của Meta, và hệ thống này
  không dựng đường như vậy.** Công cụ không chính thức (đăng nhập giả lập,
  đọc tin bằng phiên trình duyệt) vi phạm điều khoản của Meta và kết cục
  thường là mất Trang — thứ đắt hơn nhiều so với vài tuần chờ.
- **Hai cách dùng ứng dụng Meta, đổi lấy hai thứ khác nhau.**
  - *Mỗi cửa hàng một ứng dụng riêng* (tự khai `META_APP_ID` /
    `META_APP_SECRET` ở *Kết nối → Thiết lập nền tảng*): chủ cửa hàng là quản
    trị viên của ứng dụng ấy nên **nối Trang của mình và thử được ngay**,
    không chờ ai — nhưng phải tự tạo ứng dụng nhà phát triển.
  - *Một ứng dụng dùng chung qua cổng nền tảng*
    (`docs/deployment/cong-nen-tang.md`): chủ cửa hàng chỉ bấm đăng nhập —
    nhưng Meta coi nhà cung cấp là bên công nghệ, **bắt buộc xét duyệt ứng
    dụng và xác minh doanh nghiệp** một lần cho cả dịch vụ.
- Meta cần gọi được vào máy chủ, nên **phải có địa chỉ HTTPS công khai**
  (`PUBLIC_BASE_URL`). Không có thì chiều gửi vẫn chạy, chiều nhận không.
- Ngoài 24 giờ kể từ tin cuối của khách, Meta không cho gửi tin tự do.

### Điều tài liệu Meta nói, và chỗ chúng không khớp nhau

- **Instagram:** trang xét duyệt của Instagram có một bảng riêng cho trường
  hợp "ứng dụng chỉ dành cho doanh nghiệp tôi sở hữu hoặc quản lý": mức truy
  cập Chuẩn, **không cần xét duyệt**. Đây là chỗ rõ nhất.
- **Messenger:** hai trang nói khác nhau.
  - Trang tổng quan nền tảng Messenger ghi xét duyệt là không bắt buộc nếu
    chỉ gửi/nhận tin cho Trang của chính mình.
  - Trang webhook của Messenger lại ghi: mức truy cập Chuẩn chỉ nhận thông báo
    từ người **có vai trò** trong ứng dụng; muốn nhận từ khách (người không
    có vai trò) thì cần mức Nâng cao, tức là **phải xét duyệt**.
  - Trang chế độ ứng dụng ghi: ở chế độ Phát triển, chỉ người có vai trò mới
    cấp quyền và thấy dữ liệu được.
- **WhatsApp:** tài liệu không nói thẳng việc tự dùng tài khoản WhatsApp
  Business của mình có cần xét duyệt hay không. Có nêu giới hạn: tài khoản
  mới chỉ chủ động nhắn được tới một số lượng người nhận nhất định mỗi 24
  giờ (tăng lên sau khi xác minh doanh nghiệp); trả lời khách trong 24 giờ
  kể từ tin của họ thì không tính vào giới hạn ấy.

**Kết luận trung thực:** với Messenger, không ai nên hứa "không cần chờ
duyệt" cho tin từ khách bất kỳ khi chính tài liệu của Meta nói hai kiểu. Cách
duy nhất để biết là thử — mất khoảng năm phút.

### Thử trong năm phút (làm trước khi quyết định có nộp xét duyệt không)

1. Tạo ứng dụng ở developers.facebook.com bằng tài khoản quản trị Trang, thêm
   sản phẩm Messenger (và Instagram nếu dùng).
2. Khai *App ID* và *App Secret* ở dashboard → **Kết nối → Thiết lập nền
   tảng**. Cũng ở đó có sẵn địa chỉ *Valid OAuth Redirect URI* — chép nó sang
   ứng dụng Meta (Facebook Login → Settings); thiếu bước này Facebook báo lỗi
   redirect ngay khi đăng nhập. Rồi **+ Thêm tài khoản → Facebook** → đăng
   nhập, chọn Trang.
3. Nhắn cho Trang từ **chính tài khoản quản trị**: tin phải vào hộp thư. Bước
   này xác nhận phần kỹ thuật (địa chỉ công khai, webhook, chữ ký) đã đúng.
4. Nhắn cho Trang từ **một tài khoản Facebook không có vai trò gì** trong
   ứng dụng và trong Trang.
   - Tin vào hộp thư → với ứng dụng và Trang của bạn, kênh dùng được với
     khách thật ngay.
   - Tin không vào (trong khi bước 3 vào) → Meta đang áp quy tắc ở trang
     webhook: cần chuyển ứng dụng sang chế độ Trực tiếp và nộp xét duyệt quyền
     `pages_messaging`.

Ghi lại kết quả bước 4 kèm ngày — quy tắc của Meta đổi theo thời gian, và
kết quả đo được có giá trị hơn mọi tài liệu, kể cả tài liệu này.

### Nếu phải nộp xét duyệt: làm cho nhanh

Thời gian chờ là của Meta, nhưng số lần bị trả về là của mình. Chuẩn bị đủ
trong một lần nộp:

- Trang chính sách quyền riêng tư công khai của cửa hàng (URL thật). Hệ thống
  có sẵn `https://<tên miền>/quyen-rieng-tu`; hướng dẫn xoá dữ liệu là
  `https://<tên miền>/quyen-rieng-tu#xoa-du-lieu`. Đọc lại và đặt
  `LIEN_HE_RIENG_TU` (email hoặc số điện thoại) trong `.env` trước khi nộp.
- Video quay màn hình: khách nhắn Trang → tin hiện trong dashboard → nhân
  viên trả lời → khách nhận được. Mỗi quyền xin phải thấy được trong video.
- Chỉ xin quyền đang dùng. Hệ thống xin đúng tập quyền cần cho nhắn tin;
  xin thừa là lý do bị hỏi lại phổ biến nhất.
- Tài khoản thử và hướng dẫn từng bước cho người duyệt của Meta.
- Xác minh doanh nghiệp (giấy phép kinh doanh) nếu Meta yêu cầu cho mức Nâng
  cao — nộp song song, đừng đợi xong bước kia.

Trong lúc chờ, Telegram, Web chat và các tài khoản có vai trò trên ứng dụng
Meta vẫn chạy đủ — đội CSKH tập quy trình trên đó.

## 3. Hỏng thì ai biết

| Chuyện xảy ra | Hệ thống làm gì |
|---|---|
| Bot token Telegram bị thu hồi | Tài khoản → *Cần xác thực lại*, chuông báo người quản lý, nút **Dán bot token mới**. |
| Mạng tới Telegram hỏng ba lượt liền | Tài khoản → *Gián đoạn* kèm lý do; sống lại thì tự xanh. |
| Hai nơi cùng nhận tin một bot | *Gián đoạn* ngay, lời giải thích nói phải tắt nơi nào. Bấm *Kiểm tra kết nối* lúc này vẫn thành công (token vẫn đúng) — vòng nhận tin hạ lại trạng thái ở lượt kế, không để xanh giả. |
| Vòng nhận tin của một bot dừng ba lần liền (khoá không đọc được…) | Tài khoản → *Gián đoạn* với mã `telegram.vong_keo_vo`; hệ thống thử lại thưa dần (trần 10 phút) thay vì ghi một dòng lỗi mỗi 20 giây. |
| Ứng dụng khởi động lại giữa lúc kênh đang *Gián đoạn* | Lượt nhận tin đầu tiên thành công trả kênh về xanh. |
| Tin trả lời dài hơn 4096 ký tự, phần sau gửi hỏng | Lượt thử lại gửi tiếp từ phần hỏng; khách không nhận lại phần đầu. |
| Ảnh quá dài hoặc quá rộng, Telegram không nhận làm ảnh | Tự gửi lại như một tệp đính kèm. |
| Một tin mà CSDL không bao giờ ghi được | Bỏ sau năm lần thử, **chỉ khi** đã ghi lại việc bỏ vào nhật ký; CSDL chết thì giữ tin, thử tiếp. |
| Dán token mới cho Facebook / Instagram / WhatsApp / Telegram | Chậm nhất 15 giây sau, lệnh gửi dùng token mới — không cần khởi động lại. |
| Token Meta sắp hết hạn | Vòng canh hạn token báo trước (có từ trước). |

Token của bot Telegram nằm ngay trong đường dẫn gọi API, nên bộ che nhật ký
che riêng mẫu ấy; lý do lỗi hiện lên dashboard không bao giờ mang token.

## Nguồn (đọc 23–24.12.2026)

- Tổng quan nền tảng Messenger: <https://developers.facebook.com/documentation/business-messaging/messenger-platform/overview>
- Webhook của Messenger: <https://developers.facebook.com/docs/messenger-platform/webhooks>
- Chế độ ứng dụng: <https://developers.facebook.com/docs/development/build-and-test/app-modes>
- Xét duyệt ứng dụng Instagram: <https://developers.facebook.com/docs/instagram-platform/app-review>
- Mức truy cập: <https://developers.facebook.com/docs/graph-api/overview/access-levels>
- Giới hạn nhắn tin WhatsApp: <https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits>
- Telegram Bot API: <https://core.telegram.org/bots/api>

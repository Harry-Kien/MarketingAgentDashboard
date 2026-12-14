---
trigger: always_on
---

# Kiến trúc lõi, Phạm vi nghiệp vụ & Ràng buộc hệ thống

## 1. Phạm vi nghiệp vụ

- Dự án là hệ thống **chăm sóc khách hàng (CSKH)** đa kênh cho cửa hàng mỹ phẩm BLANICA (Zalo, Facebook, Instagram, WhatsApp, Webchat): tra cứu tri thức nội bộ có căn cứ, gọi công cụ đọc số liệu thật, hỗ trợ lên đơn và chuyển nhân viên khi vượt thẩm quyền.
- **Chỉ tập trung CSKH.** Hai mảng dựng video và soạn/đăng bài mạng xã hội đã gỡ khỏi mã nguồn từ 19/11/2026. Không tự ý dựng lại khi chưa có phê duyệt của chủ dự án; không xóa các bảng CSDL cũ (`videos`, `posts`, `post_metrics`...) vì gắn dữ liệu thật và checksum migration.
- Không tự ý mở rộng phạm vi sang các hạng mục chưa được giao (như `BA-AI`, `TECH-01`) hoặc thay đổi schema/migration khi chưa được yêu cầu rõ ràng.

## 2. Quy ước ngôn ngữ & mã nguồn

- Toàn bộ mã nghiệp vụ, tên hàm/biến tiếng Việt theo quy ước hiện có, chú thích và tài liệu viết bằng **tiếng Việt**.
- **Chú thích giải thích VÌ SAO**, không nhắc lại code đang làm gì — đặc biệt ghi rõ lý do chọn hướng xử lý hiện tại hoặc rủi ro từng gặp.
- Mọi tính toán ngày/kỳ báo cáo dùng thống nhất múi giờ `Asia/Ho_Chi_Minh`, tránh lệch ngày UTC.

## 3. Ràng buộc nằm trong mã & Chống hỏng im lặng (Silent Failure)

- **Ràng buộc an toàn phải nằm trong MÃ, không chỉ dựa vào prompt** (luật quảng cáo mỹ phẩm, ranh giới tư vấn y tế, hành động công khai).
- Không tự ý gỡ hoặc nới lỏng bất kỳ lớp nào trong **6 lớp lưới bảo vệ** tại `agent/ai_agent/agent.py` khi chưa đối chiếu `docs/architecture/co-so-ly-thuyet.md` (mục 6).
- **Kỹ năng cắm thêm (`agent/ky_nang/`) là DỮ LIỆU chỉ đọc**, không cho phép chạy mã tùy ý trong tiến trình agent.
- **Chống hỏng im lặng:** Khi thêm hoặc sửa luồng xử lý, luôn đảm bảo lỗi được kiểm tra, ghi nhật ký hoặc báo rõ trạng thái — không bỏ qua âm thầm, không mặc định dữ liệu thiếu từ Backend thành `0` hay `"xanh giả"`.
- Khi đọc các tệp không đi theo repo (`.env`, `data/catalog.json`, `data/knowledge/`), luôn có đường lui an toàn sang bản `.example`.

## 4. Phân quyền (RBAC) & Bảo mật

- Cơ chế phân quyền là **hỏng-đóng (fail-closed)**: mọi route mới dưới `/api` hoặc `/tich-hop` BẮT BUỘC khai báo `Depends(can_quyen("..."))` với tên quyền hợp lệ trong `QUYEN` (`agent/security/quyen.py`), trừ trường hợp thuộc `MIEN_TRU` có chủ đích.
- Khi gỡ một quyền cũ, chuyển sang `QUYEN_DA_GO` và không tái sử dụng tên quyền đó.
- Mọi truy vấn dữ liệu hội thoại, khách hàng, đơn hàng, báo cáo và chi phí phải tôn trọng phạm vi `account_memberships` (không mở cửa sau cho tài khoản không có `hoi_thoai.xem_tat_ca`), loại trừ kênh `phong_thu`, và giữ đúng quy tắc nhận diện hội thoại nhóm (`agent/omnichannel/inbox/lien_he_nhom.py`).
- **Không in bí mật/token ra terminal, log hoặc ảnh chụp màn hình**; dùng `python -m scripts.setup.sinh_token <TEN_BIEN>` khi cần tạo token.

## 5. Ràng buộc hệ thống & Giấy phép

- **Không chép mã nguồn ZaloCRM (AGPL-3.0) vào repo**; chỉ giao tiếp qua HTTP API.
- Không sửa nội dung các tệp migration đã chốt checksum và luôn giữ định dạng xuống dòng `LF` (không đổi sang `CRLF`).
- Lưu ý quy tắc giao diện Dashboard tuân theo riêng `.agents/rules/dashboard-ui-ux.md`.

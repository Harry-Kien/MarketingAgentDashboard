---
trigger: always_on
---

# An toàn CSDL, Kiểm thử & Quy trình nghiệm thu

## 1. An toàn cơ sở dữ liệu (BẮT BUỘC)

- **Tuyệt đối không truy cập, truy vấn chỉnh sửa, seed dữ liệu giả hoặc reset CSDL production `marketing_agent`** cho mục đích kiểm thử.
- Mọi kiểm thử tự động, kiểm thử API có CSDL và kiểm thử giao diện Playwright phải chạy hoàn toàn trên **`kiemthu`** (`TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu` hoặc CSDL tạm `kt_<ngẫu nhiên>` do `pytest` tự tạo/xóa).
- Khi chạy script kiểm thử tạo dữ liệu tạm trên `kiemthu`, luôn dọn sạch dữ liệu seed sau khi kết thúc (không xóa bảng append-only `events` khi không có quyền).

## 2. Xác minh môi trường & Tính trung thực của kiểm thử

- Đảm bảo Postgres kiểm thử đang chạy (`docker compose up -d db`) trước khi chạy `pytest`, tránh bỏ qua âm thầm nhóm test canh quyền, phiên và phạm vi dữ liệu.
- **Không bao giờ làm yếu, bỏ qua (`skip`), xóa assertion hoặc nới điều kiện test để đạt PASS**; khi test đỏ, phải tìm và sửa đúng nguyên nhân gốc.
- Mỗi ràng buộc nghiệp vụ, phân quyền hoặc lỗi hồi quy đã sửa phải đi kèm test canh tương ứng.
- Luôn chạy bằng trình thông dịch của môi trường ảo dự án (`.venv/bin/python -m pytest -q`) để khớp `sys.path` và phụ thuộc.

## 3. Đóng gói Dashboard, Kiểm tra tĩnh & Tài liệu sinh tự động

- Sau mỗi lần chỉnh sửa `dashboard/src/**/*.js` hoặc `dashboard/nguon.json`, **bắt buộc đóng gói lại bundle** và kiểm tra khớp nguồn:
  - `python -m scripts.development.dong_goi_dashboard`
  - `python -m scripts.development.dong_goi_dashboard --kiem`
  - Chạy kèm `tests/unit/dashboard/test_dong_goi_dashboard.py` và `tests/unit/dashboard/test_nut_chet.py`.
- Chạy kiểm tra chất lượng mã phù hợp phạm vi sửa:
  - `ruff check` trên các tệp Python đã sửa (hoặc toàn repo khi cần).
  - `mypy` khi chỉnh sửa mã trong `agent/`.
  - Kiểm chứng Playwright trên `kiemthu` (desktop/mobile, light/dark, không lỗi console) khi có thay đổi UI đáng kể.
- **Không sửa tay các tài liệu được sinh tự động** (`docs/kien-truc.md`, `docs/thuc-nghiem.md`, `docs/nghiem-thu.md`, `docs/yeu-cau-chuc-nang.md`); khi đổi schema, kỹ năng, route hoặc chạy eval, sinh lại bằng bộ `scripts.sinh_* --ghi`.
- **Hỏi chủ dự án trước khi chạy các lệnh eval có gọi API model tốn tiền** (`scripts.evaluation.eval`, `scripts.evaluation.eval_nhieu_luot` khi không có `--kho`).

## 4. Quy trình nghiệm thu & Ranh giới Git

- Không báo "đã xong" khi chưa tự chạy lệnh kiểm chứng và đọc trực tiếp kết quả.
- **Không tự ý `git commit`, `git push` hoặc cập nhật checklist / UX Backlog** khi chưa được chủ dự án nghiệm thu và cho phép.
- Báo cáo nghiệm thu phải nêu rõ: tệp thay đổi, nguyên nhân/giải pháp chính, kết quả chạy kiểm thử thực tế, số dòng thay đổi và các giới hạn dữ liệu/phạm vi còn tồn tại (nếu có).

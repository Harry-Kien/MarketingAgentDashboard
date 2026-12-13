---
trigger: always_on
---

# Chất lượng mã nguồn, Tái sử dụng & Kiểm soát Git Diff

## 1. Ưu tiên tái sử dụng mã nguồn hiện có

- Trước khi viết hàm, truy vấn SQL, helper JavaScript hoặc class CSS mới, **phải kiểm tra mã nguồn hiện có** trong cùng module và các module dùng chung để tận dụng lại.
- Tái sử dụng các định nghĩa và helper chuẩn của dự án thay vì viết bản sao:
  - **Backend:** các CTE/hàm phạm vi và công thức dùng chung (như `HP_BAO_CAO`, `co_nguoi_can_thiep`, `sql_khong_phai_nhom`, `sql_la_nhom`, `_ti_le`, `can_quyen`).
  - **Frontend JS:** các helper chung (`$`, `$$`, `api`, `esc`, `toast`, `cell`, `hoiHop`, `num`, `vnd0`, `pct`, `usd`, `ganLuaChon`, các bảng nhãn kênh/trạng thái).
  - **Frontend CSS:** các component sẵn có (`.panel`, `.split`, `.readout`, `.bang`, `.bang-cuon`, `.tabbar`, `.nhan-loc__khung`, `.sla-tip-boc`...), đồng thời tuân thủ `.agents/rules/dashboard-ui-ux.md`.
- Khi thay thế một chức năng hoặc giao diện cũ, phải dọn bỏ hàm, hằng, selector CSS và DOM dư thừa; không để hai bản cũ và mới tồn tại song song gây lệch hành vi.

## 2. Tối giản & Tránh Over-Engineering

- Thực hiện **thay đổi nhỏ nhất cần thiết** để giải quyết đúng yêu cầu hiện tại.
- Không tạo lớp trừu tượng giả định, tham số dự phòng không ai gọi, CSS riêng rẽ cho từng tab khi có thể dùng chung một lưới responsive, hoặc cài thêm thư viện/framework/CDN ngoài.
- Giữ rõ ranh giới trách nhiệm giữa các lớp; không gộp nhiều thay đổi không liên quan vào cùng một lần chỉnh sửa.

## 3. Không format hoặc refactor ngoài phạm vi

- **Tuyệt đối không tự động format lại toàn bộ tệp**, đặc biệt là `dashboard/app.css` và các tệp lớn đang có thay đổi chưa commit khác.
- Không sửa lại cấu trúc, đổi tên hàng loạt hoặc refactor các module không nằm trong phạm vi yêu cầu nếu chưa được phê duyệt.
- Với JavaScript của Dashboard: **chỉ chỉnh sửa trong `dashboard/src/**/*.js`**, khai đường dẫn và thứ tự nối trong `dashboard/nguon.json`, không sửa tay trực tiếp vào tệp sinh tự động `dashboard/app.js`.

## 4. Kiểm soát Git Diff trước khi báo cáo

- Trước khi hoàn tất, kiểm tra `git status --short`, `git diff --check` (không để lỗi khoảng trắng/dòng trống cuối tệp) và `git diff --numstat`.
- Bảo đảm mọi hunk trong diff đều phục vụ trực tiếp yêu cầu đang làm, không lẫn nhiễu định dạng hay chỉnh sửa ngoài phạm vi.
- Khi báo cáo khối lượng thay đổi, tách rõ số dòng của **mã nguồn**, **tệp bundle sinh tự động** (`dashboard/app.js`) và **tệp kiểm thử**.

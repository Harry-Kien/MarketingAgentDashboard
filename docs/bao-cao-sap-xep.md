# Kết quả sắp xếp mã nguồn — 13/12/2026

## Bản gốc

- Repository: `https://github.com/Harry-Kien/MarketingAgentDashboard`.
- Clone nhánh mặc định `main`, commit `f3f104d`.
- Thư mục làm việc: `D:\KLTN\MarketingAgentDashboard`.
- Bản vá bảo mật sidecar được tách khỏi commit sắp xếp để dễ rà soát.

## Thay đổi

- Di chuyển 55 tệp JavaScript vào 9 nhóm chức năng trong `dashboard/src/`.
  Xem [bản đồ thư mục](cau-truc-thu-muc.md).
- Thứ tự nối nằm trong `dashboard/nguon.json`; bộ đóng gói kiểm tệp thiếu,
  trùng, ngoài thư mục nguồn và tệp mới chưa khai báo.
- Cập nhật đường dẫn trong test, bộ sinh bảng yêu cầu, hướng dẫn trợ lý và
  các chú thích đang dẫn đến vị trí cũ. Sinh lại bảng yêu cầu bằng công cụ.
- Thêm skill `.agents/skills/cau-truc-du-an/SKILL.md`, `AGENTS.md` và
  `.editorconfig`; bổ sung README cho môi trường ảo và công cụ phát triển.
- Gỡ báo cáo `.coverage` có sẵn khỏi mã nguồn; ignore coverage và cache.
- Cập nhật riêng phụ thuộc gián tiếp `ws` từ 8.21.3 lên 8.23.2 để khắc phục
  cảnh báo bảo mật khiến job sidecar của commit gốc thất bại.

Phạm vi dòng của các tệp đã được Git theo dõi, không tính các lần di chuyển:

| Nhóm | Thêm | Bớt | Ý nghĩa |
|---|---:|---:|---|
| Python trong `scripts/` | 51 | 29 | Bộ đóng gói và tham chiếu của bộ sinh tài liệu |
| Bundle `dashboard/app.js` | 1 | 1 | Chỉ đổi dòng hướng dẫn ở đầu tệp |
| Kiểm thử và helper | 235 | 174 | Đường dẫn mới và kiểm thử ràng buộc đóng gói |
| Lockfile sidecar | 3 | 3 | Bản vá `ws`, giữ nguyên `zca-js` 2.1.2 |

Skill, bản đồ thư mục, báo cáo này, danh sách nguồn, `AGENTS.md` và
`.editorconfig` là tệp mới, không tính vào bảng diff trên.

## Bằng chứng bảo toàn nội dung

Đã so SHA-256 trước/sau cho từng tệp: cả 55 tệp giữ nguyên từng byte.
Phần mã JavaScript của bundle, bỏ qua chú thích hướng dẫn sinh tệp, giữ
nguyên nội dung và thứ tự, với SHA-256:

```text
cb990f3e70da061eafaac2ea737260ba2cae7089f8c5fac4d044d0cf28db9462
```

`agent/`, migration, mã sidecar, ứng dụng ERPNext, dữ liệu mẫu và cấu hình
triển khai không có thay đổi so với commit gốc. HTML/CSS chỉ cập nhật
chú thích đường dẫn. Việc sắp xếp này cải thiện khả năng tìm và bảo trì mã;
chưa thực hiện phép đo hiệu năng runtime.

## Kiểm chứng đã chạy

- Tạo `.venv`, cài `requirements.txt` và `requirements-dev.txt`.
- `pip check`: không có xung đột phụ thuộc.
- Đóng gói và `scripts.dong_goi_dashboard --kiem`: khớp 55 tệp nguồn.
- Nhóm đóng gói, cú pháp JavaScript, nút bấm và cây menu: 130 đạt,
  1 bỏ qua vì ca đó chỉ chạy trong CI.
- Lượt kiểm trên các module test đã đổi và các test tài liệu liên quan,
  với PostgreSQL thật: **1.057 đạt, 6 bỏ qua, không lỗi** (286,80 giây).
  Báo cáo JUnit local: `.venv/kiem-thu-cau-truc-postgres.xml`.
- Trong 6 ca bỏ qua, một ca đọc `KIEMTHU_URL` thay vì `TEST_DATABASE_URL`.
  Đã chạy lại riêng ca đó với đúng CSDL tạm: **1 đạt**, ghi nhận trong
  `.venv/kiem-thu-dot5c.xml`. Tổng cộng 1.058 ca khác nhau đã đạt.
- 5 ca chưa chạy local còn lại gồm 4 ca trình duyệt opt-in và 1 ca chỉ dành
  cho CI. Không sửa assertion hoặc thêm skip để làm xanh kết quả.
- Các lỗi kết nối CSDL của lượt trước đã được kiểm tra lại thành công;
  PostgreSQL tạm chạy ở `127.0.0.1:55433/kiemthu`, không gắn volume dữ liệu
  cửa hàng. Không dùng CSDL production.
- Sidecar Node: 42/42 đạt sau khi cập nhật lockfile; `npm audit` không còn
  lỗ hổng. `pip-audit -r requirements.txt --strict` không tìm thấy lỗ hổng
  đã biết trong phụ thuộc Python.
- Ruff toàn repository: đạt. Mypy: không lỗi trong 218 tệp Python.
- `git diff --check`: đạt. Skill đã qua `quick_validate.py`.

Sandbox Windows chặn socket loopback mà `asyncio` dùng để tạo event loop;
lượt kiểm thử có CSDL đã chạy ngoài sandbox sau khi được cấp quyền.

Workflow `Kiểm thử` chạy lại bộ test đầy đủ trên Linux khi push, gồm cả job
clone sạch và sàn độ phủ. Báo cáo này ghi nhận kiểm chứng local trước khi
push; kết quả CI xem tại GitHub Actions của commit tương ứng.

Repository chưa có workflow triển khai, địa chỉ ứng dụng hoặc deployment
GitHub được cấu hình. Push mã không thay cho nghiệm thu provider thật hoặc
triển khai cửa hàng lên VPS. Quy tắc cô lập dữ liệu nằm trong
`.agents/rules/testing-safety.md`.

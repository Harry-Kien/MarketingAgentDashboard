# Hướng dẫn làm việc trong repository

Đọc `CLAUDE.md` và các quy tắc trong `.agents/rules/` trước khi chỉnh sửa;
chúng mô tả nghiệp vụ, an toàn CSDL và cách kiểm chứng của dự án.

Khi sắp xếp thư mục hoặc chọn nơi đặt tệp mới, dùng skill
`.agents/skills/cau-truc-du-an/SKILL.md` và bản đồ
`docs/cau-truc-thu-muc.md`.

V2.1: import từ miền sở hữu (`ai_agent`, `commerce`, `customers`, `operations`,
`security`, `audit`, `omnichannel`). `core` chỉ giữ nền tảng dùng chung.
Tra `docs/architecture/v21/file-map.json` cho đường dẫn cũ và đọc
`docs/architecture/v21/decisions.md` trước khi thay đổi ranh giới.

Dashboard viết trong các nhóm chức năng của `dashboard/src/`. Khai thứ tự
đóng gói ở `dashboard/nguon.json`; sinh `dashboard/app.js` bằng
`python -m scripts.development.dong_goi_dashboard`, không sửa trực tiếp bundle.

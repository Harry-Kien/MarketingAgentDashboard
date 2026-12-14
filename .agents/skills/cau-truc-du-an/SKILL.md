---
name: cau-truc-du-an
description: Sắp xếp thư mục và đặt mã mới đúng ranh giới trong MarketingAgentDashboard (Python/FastAPI, dashboard JavaScript thuần, sidecar Node.js). Dùng khi thay đổi cấu trúc hoặc xác định nơi đặt tệp trong repository này.
---

# Cấu trúc MarketingAgentDashboard

Các đường dẫn trong skill này tính từ gốc repository.

Đọc `docs/cau-truc-thu-muc.md` để chọn nơi đặt tệp; đọc các quy tắc trong
`.agents/rules/` trước khi sửa. Tra `docs/architecture/v21/file-map.json` khi
gặp đường dẫn trước V2.1. Import từ miền sở hữu, giữ `agent.main:app`, URL,
RBAC và checksum migration. Script mới đặt trong nhóm nhiệm vụ; CLI cũ có
điểm vào chuyển tiếp, không chép logic nghiệp vụ vào chúng.

Backend tổ chức theo miền trong cùng ứng dụng. API gọi nghiệp vụ của miền;
AI tools cũng gọi nghiệp vụ chung. Không để danh mục/mã đơn phụ thuộc AI hay
HTTP. `core` chỉ chứa nền tảng dùng chung; không ép mọi module có đủ ba lớp.
Test thuần nằm ở `tests/unit/<mien>/`, test tích hợp ở `tests/integration/<mien>/`;
giữ scope fixture khi di chuyển, không chia tệp test trộn chỉ để có nhãn đẹp.

Dashboard dùng chung phạm vi toàn cục với các handler trong HTML. Khi sắp xếp:

1. Đặt mã vào nhóm chức năng trong `dashboard/src/`; giữ helper dùng chung
   ở `nen/`, không nhân bản helper sang từng màn hình.
2. Khai đường dẫn tương đối và thứ tự nối trong `dashboard/nguon.json`.
   Thứ tự trong danh sách quyết định bundle; tên thư mục không quyết định nó.
3. Tìm nơi đọc đường dẫn cũ bằng `rg`, gồm test, bộ sinh tài liệu và công cụ
   đóng gói. Cập nhật tham chiếu đang dùng; hồ sơ audit lịch sử giữ nguyên
   và đối chiếu bằng tên tệp trong danh sách nguồn.
4. Khi chỉ di chuyển tệp, so sánh nội dung nguồn và phần mã thực thi của bundle
   trước/sau. Không chuyển sang ES module: việc ấy đổi phạm vi handler HTML.
5. Chạy đóng gói, `--kiem`, test đóng gói, test JavaScript và test liên quan;
   chạy Ruff trên mã Python đã sửa. Sinh lại tài liệu bằng bộ sinh tương ứng.

Không di chuyển `data/`, sửa SQL đã chốt checksum hoặc đổi đường dẫn triển
khai chỉ để làm cây thư mục đẹp hơn. Tách nhóm khi có trách nhiệm rõ ràng,
không tạo thư mục trống dự phòng. Báo rõ phần kiểm chứng cần CSDL chưa chạy.

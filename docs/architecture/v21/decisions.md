# Quyết định kiến trúc V2.1

Baseline là `main` tại `51916e11e52f420a8dc4af043e51554e3c1702e1`.
Nhánh `feat/kn052-commerce` không được gộp vào đợt này: nó có thay đổi nghiệp
vụ riêng. Miền `commerce` của V2.1 chứa mã đang chạy của baseline, không
thay đổi nguồn dữ liệu ERPNext, schema hay quy tắc tồn kho.

## Ranh giới trách nhiệm

Backend tiếp tục là một ứng dụng FastAPI. API chia theo miền; module nghiệp
vụ ở `ai_agent`, `commerce`, `customers`, `operations`, `security`, `audit`,
`omnichannel`. Adapter kênh, ERP, vận chuyển, Frappe và sidecar giữ ranh giới
hiện có. `core` chỉ còn tiện ích nền tảng và địa giới dùng chung.

AI và API cùng gọi nghiệp vụ đơn hàng. Danh mục và quy ước mã đơn được tách
khỏi AI tools vào `commerce/danh_muc.py` và `commerce/don_hang.py`. Các chốt
ủy quyền AI có sẵn được giữ nguyên; không tuyên bố toàn bộ đồ thị đã hết
chu trình chỉ dựa trên việc đổi tên package.

Không ép mỗi miền có router/service/repository. Tệp chỉ tách thêm khi có
trách nhiệm dùng chung thực sự. Tên nghiệp vụ tiếng Việt được giữ để tránh
trộn đổi ngôn ngữ, đổi thuật toán và đổi vị trí trong cùng diff.

## Đợt sau: gỡ vòng phụ thuộc và tách tầng (12.2026)

Đoạn trên ghi đúng tại thời điểm di chuyển tệp: khi ấy đồ thị vẫn còn chu
trình, giấu bằng import trong thân hàm. Đợt này gỡ hết, không đổi hành vi:

- Phần hai bên cùng cần được hạ xuống mô-đun lá (vd. `shipping/nha_cung_cap.py`,
  `ai_agent/lop_luoi.py`). Bộ đệm và bí mật đảo chiều bằng **sổ đăng ký**:
  nơi giữ tự khai với nơi báo, thay vì nơi báo nhập ngược từng nơi giữ.
- Truy vấn và định nghĩa số liệu rời tầng API về miền của nó. Phần còn lại
  trong route là những câu gắn liền với mã lỗi HTTP; kéo ra ngay thì nghiệp
  vụ phải ném `HTTPException`, tức là đổi một lỗi tầng lấy một lỗi tầng khác.
- Hàm dài được tách theo bước, **giữ nguyên văn** mã và chú thích của từng
  bước. Riêng vòng lặp mô hình trong `ai_agent/agent.py` được để nguyên có lý
  do; sáu lớp lưới không bị gỡ hay nới.

Ranh giới được giữ bằng `tests/unit/architecture/test_ranh_gioi_phu_thuoc.py`,
không bằng lời nhắc trong tài liệu này.

## Các hợp đồng được giữ

- `agent.main:app`, URL/method, request/response và RBAC giữ nguyên.
- Tên OpenAPI trùng tên lớp được giữ bằng ánh xạ tường minh trong
  `agent/api/openapi.py`. Chú thích đường dẫn tài liệu được cập nhật.
- `python -m scripts.<ten>` và chạy tệp script trực tiếp vẫn được hỗ trợ
  qua điểm vào mỏng; nội dung nằm trong nhóm nhiệm vụ tương ứng.
- Test dùng namespace `tests`, fixture vẫn ở `tests/conftest.py`; các tệp
  trộn unit/integration không bị chia nhỏ làm thay đổi scope fixture.
- Dashboard đã có 9 nhóm chức năng và manifest. Không di chuyển lại chỉ để
  đổi tên sang tiếng Anh; JS, CSS, HTML và widget giữ nguyên byte.
- Migration, dữ liệu, đường dẫn static, volume, compose và điểm vào VPS
  được giữ nguyên. Cấu hình môi trường khác nhau không bị gộp tùy tiện.

## Tài liệu và hồ sơ

Tài liệu hiện hành được phân loại theo kiến trúc, triển khai, yêu cầu,
nghiên cứu và khóa luận. Các tài liệu sinh ở root `docs/` giữ điểm vào cho
bộ sinh. `requirements-audit/` và `superpowers/` giữ nguyên vì là bằng chứng
lịch sử. Không chuyển PoC lịch sử thành package sản phẩm hoặc tạo
`experiments/` trống khi chưa có nhu cầu chạy lại.

## Kiểm soát thay đổi

`file-map.json` có quyết định cho mọi tệp baseline. `contracts.json` giữ
checksum SQL/giao diện, hợp đồng API/quyền và danh sách hàm test cũ. Test
kiến trúc xác minh chúng trong CI. Số lượng collection trước/sau được đối
chiếu bằng nodeid sau ánh xạ đường dẫn, gồm cả tham số chứa tên tệp.

Rollback dùng commit hoặc nhánh baseline; không force-push và không phục
hồi CSDL production để hoàn tác một lần di chuyển mã nguồn.

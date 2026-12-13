# Cấu trúc thư mục

Dự án có backend Python/FastAPI, dashboard JavaScript thuần và sidecar
Node.js. Cấu trúc dựa trên các ranh giới đang chạy của hệ thống, giữ đường
import Python, CLI, migration và cấu hình triển khai hiện có.

```text
MarketingAgentDashboard/
├── .agents/
│   ├── rules/                  # Quy tắc kiến trúc, giao diện, kiểm thử
│   └── skills/cau-truc-du-an/   # Skill sắp xếp và đặt tệp cho dự án
├── .github/workflows/          # CI Python, sidecar, bảo mật, clone sạch
├── agent/                      # Package backend, điểm vào agent.main:app
│   ├── api/                    # HTTP, validation, RBAC và điều phối request
│   ├── core/                   # Nghiệp vụ CSKH và các lớp bảo vệ AI
│   ├── channels/               # Hợp đồng và adapter từng kênh
│   ├── omnichannel/            # Account, identity, inbox/outbox, routing, SLA
│   ├── erp/                    # Cổng và adapter ERP
│   ├── shipping/               # Nghiệp vụ và adapter vận chuyển
│   ├── ky_nang/                # Kỹ năng và công cụ MCP
│   ├── tri_thuc/               # Xử lý tri thức
│   ├── workers/                # Worker outbox
│   ├── migrations/versions/    # SQL đã chốt checksum, giữ nguyên nội dung
│   └── du_lieu/                # Dữ liệu tham chiếu đóng gói cùng backend
├── dashboard/
│   ├── src/
│   │   ├── nen/                # Helper chung, điều hướng, polling, hộp thoại
│   │   ├── hoi-thoai/          # Inbox, trả lời nhanh, trách nhiệm, căn cứ AI
│   │   ├── khach-hang/         # Customer 360 và quyền dữ liệu cá nhân
│   │   ├── thuong-mai/         # Đơn, kho, sản phẩm, giá, khuyến mãi
│   │   ├── ai/                 # Cấu hình AI, tri thức, kỹ năng, ủy quyền
│   │   ├── ket-noi/            # Tài khoản kênh và tích hợp ngoài
│   │   ├── van-hanh/           # Ca trực, công việc, phân tích, thông báo
│   │   ├── quan-tri/           # Nhân sự, quyền, lịch ca, media, nhật ký
│   │   └── cai-dat/            # Thẻ phân loại, tự động hóa, SLA
│   ├── nguon.json              # Danh sách nguồn theo đúng thứ tự nối
│   ├── app.js                  # Bundle sinh tự động
│   ├── app.css                 # Design system và kiểu giao diện hiện có
│   └── index.html              # Khung dashboard, gọi handler toàn cục
├── connectors/zalo-personal-sidecar/
│   ├── src/                    # Tiến trình Node, phiên Zalo và callback
│   └── test/                   # Kiểm thử Node độc lập
├── erpnext_app/cskh_commerce/   # Ứng dụng cài vào ERPNext
├── plugins/                    # Khai báo tích hợp dạng dữ liệu
├── scripts/                    # CLI: python -m scripts.<ten>
├── tests/                      # Pytest, fixture và helper Node dùng chung
├── data/                       # Mẫu đi theo Git; dữ liệu thật bị ignore
├── docs/                       # Kiến trúc, vận hành, khóa luận, bằng chứng
├── trien_khai/                 # Hạ tầng VPS, SaaS và mẫu cấu hình
├── Dockerfile                  # Image ứng dụng
├── docker-compose.yml          # Dịch vụ phát triển local
├── requirements.txt            # Phụ thuộc runtime đang ghim phiên bản
└── requirements-dev.txt        # Công cụ kiểm thử và phân tích tĩnh
```

## Chọn nơi đặt mã

| Công việc | Nơi sửa |
|---|---|
| HTTP endpoint, kiểm quyền request | `agent/api/` |
| Quy tắc nghiệp vụ CSKH, AI | `agent/core/` hoặc miền đã có trong `agent/` |
| Provider kênh mới | `agent/channels/`, tuân theo `base.py` |
| Tích hợp ERP hoặc vận chuyển | `agent/erp/` hoặc `agent/shipping/` |
| Màn hình dashboard | Nhóm chức năng tương ứng trong `dashboard/src/` |
| Helper giao diện dùng ở nhiều màn | `dashboard/src/nen/`, ưu tiên helper sẵn có |
| Lệnh quản trị/chuyển đổi dữ liệu | `scripts/`, giữ giao diện CLI hiện có |
| Kiểm thử Python | `tests/test_<chuc_nang>.py`, dùng fixture chung |
| Tài liệu vận hành hoặc quyết định kiến trúc | `docs/` |

Giữ các tên tệp nguồn cũ khi di chuyển để tra lịch sử Git và đối chiếu hồ sơ
audit dễ hơn. Các số đầu tên tệp là dấu vết thứ tự cũ; **thứ tự hiện tại lấy
từ `dashboard/nguon.json`**, không lấy từ tên thư mục.

## Thêm hoặc di chuyển mã dashboard

1. Chọn nhóm chức năng, đặt tệp trong nhóm đó.
2. Thêm hoặc đổi đường dẫn tương đối với `dashboard/src/` trong `nguon.json`;
   đặt đúng vị trí phụ thuộc. Sổ `GAN_TAB` phải được nối đầu tiên.
3. Dùng `rg` tìm tham chiếu đang dùng trong test và bộ sinh tài liệu.
4. Chạy bằng Python của môi trường ảo:

```powershell
.\.venv\Scripts\python.exe -m scripts.dong_goi_dashboard
.\.venv\Scripts\python.exe -m scripts.dong_goi_dashboard --kiem
.\.venv\Scripts\python.exe -m pytest tests/test_dong_goi_dashboard.py tests/test_javascript_chay_duoc.py tests/test_nut_chet.py -q
```

Bộ đóng gói báo lỗi khi tệp thiếu, bị khai trùng, nằm ngoài thư mục nguồn
hoặc chưa có trong danh sách. Tệp `.js` mới không được âm thầm bỏ khỏi bundle.
Dashboard tiếp tục dùng handler toàn cục: chuyển sang ES module cần một
thay đổi riêng vì HTML đang gọi hàm qua `onclick`.

Các tài liệu `kien-truc.md`, `thuc-nghiem.md`, `nghiem-thu.md` và
`yeu-cau-chuc-nang.md` được sinh tự động; sửa bộ sinh rồi sinh lại. Hồ sơ
trong `docs/requirements-audit/` và `docs/superpowers/` phản ánh đường dẫn tại
thời điểm khảo sát. Khi gặp đường dẫn phẳng cũ `dashboard/src/<ten>.js`, tra
`<ten>.js` trong `dashboard/nguon.json` để tìm vị trí hiện hành.

## Môi trường và kiểm chứng

Tạo `.venv`, cài phụ thuộc và chạy local theo [README](../README.md).
`.env`, credential, CSDL và dữ liệu doanh nghiệp cần cấp riêng; clone mã
nguồn không khôi phục chúng. Cache kiểm thử, báo cáo coverage và môi trường
ảo không thuộc mã nguồn.

Kiểm thử có CSDL dùng `kiemthu` hoặc CSDL tạm `kt_*`; xem
`.agents/rules/testing-safety.md`. Khi thay đổi chỉ là di chuyển tệp,
so sánh nội dung nguồn và phần mã của bundle trước/sau để chứng minh luồng
JavaScript được giữ nguyên. Đây là cải thiện khả năng bảo trì; không có phép
đo nào trong việc sắp xếp thư mục tự chứng minh ứng dụng chạy nhanh hơn.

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
│   ├── api/                    # Router theo miền; routes/phu_thuoc dùng chung
│   │   ├── ai/                 # Agent, kỹ năng, ủy quyền, phòng thử
│   │   ├── administration/     # Tài khoản, quyền, privacy, nhật ký
│   │   ├── commerce/           # Đơn hàng, sản phẩm, thanh toán
│   │   ├── customers/          # Customer 360
│   │   ├── integrations/       # Webhook, OAuth, kênh, ERP và MCP
│   │   ├── knowledge/          # Vòng đời và nguồn tri thức
│   │   ├── omnichannel/        # Inbox/outbox, routing, SLA
│   │   └── operations/         # Nhân sự, công việc, phân tích, tự động hóa
│   ├── ai_agent/               # Orchestration và adapter AI tools
│   │   ├── observability/      # Dấu vết và lượt AI
│   │   └── playground/         # Phiên phòng thử
│   ├── commerce/               # Nghiệp vụ đơn/kho, danh mục, chốt giao dịch
│   ├── customers/              # Hồ sơ, trường khách và identity
│   ├── operations/             # Công việc, lịch, nhãn, thông báo
│   ├── audit/                  # Nhật ký kiểm toán
│   ├── evaluation/             # Đo và chấm chất lượng AI
│   ├── core/                   # Nền tảng và địa giới dùng chung
│   ├── channels/               # Hợp đồng và adapter từng kênh
│   ├── omnichannel/            # accounts, inbox, outbox, routing, sla,
│   │                           # handover, media, automation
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
│   │   ├── thuong-mai-erpnext/ # Đơn, kho, vận chuyển — chỉ vào gói ERPNext
│   │   ├── ai/                 # Cấu hình AI, tri thức, kỹ năng, ủy quyền
│   │   ├── ket-noi/            # Tài khoản kênh và tích hợp ngoài
│   │   ├── van-hanh/           # Ca trực, công việc, phân tích, thông báo
│   │   ├── quan-tri/           # Nhân sự, quyền, lịch ca, media, nhật ký
│   │   └── cai-dat/            # Thẻ phân loại, tự động hóa, SLA
│   ├── nguon.json              # Thứ tự nối của gói mặc định (kho Postgres)
│   ├── nguon-erpnext.json      # Thứ tự nối của gói ERPNext
│   ├── app.js                  # Bundle sinh tự động từ nguon.json
│   ├── app-erpnext.js          # Bundle sinh tự động từ nguon-erpnext.json
│   ├── app.css                 # Design system và kiểu giao diện, chung hai gói
│   ├── index.html              # Khung dashboard mặc định, nạp app.js
│   └── index-erpnext.html      # Khung dashboard ERPNext, nạp app-erpnext.js
├── connectors/zalo-personal-sidecar/
│   ├── src/                    # Tiến trình Node, phiên Zalo và callback
│   └── test/                   # Kiểm thử Node độc lập
├── erpnext_app/cskh_commerce/   # Ứng dụng cài vào ERPNext
├── plugins/                    # Khai báo tích hợp dạng dữ liệu
├── scripts/                    # Điểm vào CLI cũ còn tương thích
│   ├── setup/                  # Cài đặt, CSDL kiểm thử, tài khoản
│   ├── development/            # Đóng gói dashboard, xem trước
│   ├── integrations/           # Kết nối và kiểm tra dịch vụ ngoài
│   ├── data/                   # Nạp và sinh dữ liệu
│   ├── deployment/             # Khởi động, tunnel, cửa hàng và chuyển máy
│   ├── maintenance/            # Sao lưu, sức khỏe, canh gác
│   ├── evaluation/             # Bộ đo chất lượng và kịch bản
│   └── reporting/              # Sinh tài liệu và bảng đối chiếu
├── tests/                      # conftest và helper chung ở gốc
│   ├── unit/<mien>/            # Test thuần, mock hoặc kiểm tra nguồn
│   ├── integration/<mien>/     # API/CSDL, nhóm có cả test thuần được giữ cùng
│   └── evaluation/             # Bộ chấm và dữ liệu mẫu, không tự gọi model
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
| HTTP endpoint, kiểm quyền request | Nhóm miền tương ứng trong `agent/api/` |
| Orchestration và adapter AI | `agent/ai_agent/` |
| Đơn, kho và danh mục dùng chung | `agent/commerce/` |
| Công việc, lịch, thông báo | `agent/operations/` |
| Xác thực, phạm vi, privacy | `agent/security/` |
| Dùng chung một ứng dụng Meta / Zalo OA cho nhiều cửa hàng | `agent/cong_nen_tang/` (sổ cửa hàng, bảng tuyến, chữ ký — không nói HTTP), app riêng ở `agent/api/cong_nen_tang.py`; phía cửa hàng ở `agent/omnichannel/accounts/cong_nen_tang.py`. Vận hành: `docs/deployment/cong-nen-tang.md` |
| Provider kênh mới | `agent/channels/`, tuân theo `base.py`; khai vào `_NATIVE_ADAPTERS` (`factory.py`) là cả đường gửi/nhận lẫn nút xác minh cùng dùng được. Kênh kéo tin thì thêm vòng nền như `agent/omnichannel/accounts/telegram_nhan_tin.py` |
| Tích hợp ERP hoặc vận chuyển | `agent/erp/` hoặc `agent/shipping/` |
| Màn hình dashboard | Nhóm chức năng tương ứng trong `dashboard/src/` |
| Helper giao diện dùng ở nhiều màn | `dashboard/src/nen/`, ưu tiên helper sẵn có |
| Lệnh quản trị/chuyển đổi dữ liệu | Nhóm nhiệm vụ trong `scripts/`, giữ giao diện CLI cũ |
| Kiểm thử Python | `tests/unit/<mien>/` hoặc `tests/integration/<mien>/`, dùng fixture chung |
| Tài liệu vận hành hoặc quyết định kiến trúc | `docs/` |

Giữ các tên tệp nguồn cũ khi di chuyển để tra lịch sử Git và đối chiếu hồ sơ
audit dễ hơn. Các số đầu tên tệp là dấu vết thứ tự cũ; **thứ tự hiện tại lấy
từ `dashboard/nguon.json` và `dashboard/nguon-erpnext.json`**, không lấy từ
tên thư mục.

## Hai gói giao diện

Dashboard đóng thành hai gói, mỗi gói đi với một trang gốc:

| Gói | Thứ tự nối | Trang gốc | Dùng khi |
|---|---|---|---|
| `dashboard/app.js` | `dashboard/nguon.json` | `dashboard/index.html` | mặc định, kho Postgres |
| `dashboard/app-erpnext.js` | `dashboard/nguon-erpnext.json` | `dashboard/index-erpnext.html` | cửa hàng dùng ERPNext |

- Tệp riêng của gói mặc định: `dashboard/src/thuong-mai/05*.js`. Tệp riêng của
  gói ERPNext: mọi tệp trong `dashboard/src/thuong-mai-erpnext/`. Hai bộ khai
  trùng tên hàm toàn cục nên không bao giờ nằm chung một danh sách.
- Mọi tệp khác thuộc cả hai gói và phải đứng cùng thứ tự ở hai danh sách.
- Hai trang gốc giống nhau từng byte ngoài các cặp mốc
  `<!-- @thuong-mai:mo <tên> -->` … `<!-- @thuong-mai:dong <tên> -->`; sửa phần
  chung ở trang này thì sửa y hệt ở trang kia
  (`tests/unit/dashboard/test_hai_bien_the_giao_dien.py`).
- Máy chủ chọn trang gốc theo chế độ kho ở từng yêu cầu (`agent/giao_dien.py`,
  gọi từ `_GiaoDienLuonHoiLai` trong `agent/main.py`); mỗi trang tự nạp gói của
  nó bằng tên riêng. `/api/toi` trả `goi_giao_dien` để tab mở từ trước khi chế
  độ đổi tự nhắc tải lại (`dashboard/src/nen/01a-goi-lech.js`).
- Mã dùng chung cần biết mình ở gói nào thì hỏi theo năng lực
  (`typeof hamCanGoi === "function"`) hoặc `dangChayGoiErpnext()`.

## Ranh giới giữa các tầng

Chiều phụ thuộc chỉ đi một hướng, và `tests/unit/architecture/test_ranh_gioi_phu_thuoc.py`
canh từng điều dưới đây:

- **Không có vòng phụ thuộc** trong `agent/`, tính cả import đặt trong thân
  hàm. Hai mô-đun cần nhau thì tách phần chung xuống một mô-đun lá; đừng
  giấu vòng bằng import muộn.
- **Nghiệp vụ không biết tới `agent/api` và `agent/main.py`.** Route nhận yêu
  cầu, kiểm quyền, dịch lỗi sang mã HTTP; phần còn lại thuộc mô-đun của miền.
- **Truy vấn mới đặt ở miền**, không đặt trong route. Phần SQL còn nằm ở tầng
  API có trần chỉ được giảm.
- **Hàm dài có trần.** Vượt trần thì tách theo bước nghiệp vụ, mỗi bước một tên.
- Mô-đun giữ bộ đệm tự đăng ký với `cau_hinh_dong.dang_ky_huy_cache`; mô-đun
  giữ bí mật tự đăng ký với `nhat_ky.dang_ky_nguon_bi_mat`.

| Cần tìm | Nơi đặt |
|---|---|
| Truy vấn hộp thư, hội thoại | `agent/omnichannel/inbox/truy_van_hop_thu.py` |
| Hồ sơ và lịch sử khách | `agent/customers/kho_khach.py`, `lich_su_khach.py` |
| Đọc đơn, tổng quan kho | `agent/commerce/doc_don.py`, `tong_quan_kho.py` |
| Định nghĩa từng chỉ số phân tích | `agent/operations/phan_tich.py` |
| Báo cáo nhân viên, tổng quan, ca trực | `agent/operations/bao_cao_nhan_vien.py`, `tong_quan.py`, `lich_ca.py` |
| Việc chạy sau khi có vận đơn | `agent/shipping/hau_ky.py` |

## Thêm hoặc di chuyển mã dashboard

1. Chọn nhóm chức năng, đặt tệp trong nhóm đó.
2. Thêm hoặc đổi đường dẫn tương đối với `dashboard/src/` trong `nguon.json`
   **và** `nguon-erpnext.json` (tệp riêng của một gói thì chỉ danh sách của gói
   ấy); đặt đúng vị trí phụ thuộc. Sổ `GAN_TAB` phải được nối đầu tiên.
3. Dùng `rg` tìm tham chiếu đang dùng trong test và bộ sinh tài liệu.
4. Chạy bằng Python của môi trường ảo:

```powershell
.\.venv\Scripts\python.exe -m scripts.development.dong_goi_dashboard
.\.venv\Scripts\python.exe -m scripts.development.dong_goi_dashboard --kiem
.\.venv\Scripts\python.exe -m pytest tests/unit/dashboard/test_dong_goi_dashboard.py tests/unit/dashboard/test_javascript_chay_duoc.py tests/unit/dashboard/test_nut_chet.py -q
```

Một lệnh ghi lại cả `app.js` lẫn `app-erpnext.js`; sửa tay tệp nào cũng bị lần
đóng gói sau ghi đè. Bộ đóng gói báo lỗi khi tệp thiếu, bị khai trùng, nằm
ngoài thư mục nguồn, chưa có trong danh sách, nằm nhầm gói, hoặc khi phần dùng
chung của hai danh sách lệch nhau. Tệp `.js` mới không được âm thầm bỏ khỏi
bundle.
Dashboard tiếp tục dùng handler toàn cục: chuyển sang ES module cần một
thay đổi riêng vì HTML đang gọi hàm qua `onclick`.

Các tài liệu `kien-truc.md`, `thuc-nghiem.md`, `nghiem-thu.md` và
`yeu-cau-chuc-nang.md` được sinh tự động; sửa bộ sinh rồi sinh lại. Hồ sơ
trong `docs/requirements-audit/` và `docs/superpowers/` phản ánh đường dẫn tại
thời điểm khảo sát. Khi gặp đường dẫn phẳng cũ `dashboard/src/<ten>.js`, tra
`<ten>.js` trong `dashboard/nguon.json` (hoặc `dashboard/nguon-erpnext.json`
với màn Đơn / Kho / Vận chuyển của ERPNext) để tìm vị trí hiện hành.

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

Quyết định cho mọi tệp baseline: [file-map.json](architecture/v21/file-map.json).
Lý do giữ nguyên một số package, tài liệu lịch sử, Docker và dữ liệu:
[quyết định V2.1](architecture/v21/decisions.md).

Một lệnh cũ như `python -m scripts.san_sang` vẫn chạy; vị trí mới là
`python -m scripts.maintenance.san_sang`. Điểm vào cũ chỉ chuyển tiếp tới
cùng module, không chứa bản sao logic. Trong mã mới, import trực tiếp vị trí
mới. Không dùng `agent/core/` làm chỗ chứa nghiệp vụ chưa phân loại.

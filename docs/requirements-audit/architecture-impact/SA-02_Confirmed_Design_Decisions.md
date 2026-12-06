# SA-02 – Các quyết định thiết kế đã xác nhận (Confirmed Design Decisions — Tài liệu truy vết tham chiếu)

- **Ngày ghi nhận:** 05/12/2026
- **Phạm vi sử dụng:** Lưu vết đầy đủ các quyết định thiết kế đã được chủ dự án xác nhận trong quá trình chuẩn bị phân tích tác động kỹ thuật **SA-03** (`DEC-KN05.2-UI-01`, `DO-01..05`, `KD-01..08`, `DS-01..08`, định nghĩa ba phương án tham chiếu **A / B / C** và danh mục 17 năng lực Knowledge Base cần rà soát `KB-01..17`).
- **Tuyên bố phạm vi (QUAN TRỌNG):**
  - Tài liệu này dùng để **định nghĩa ranh giới kỹ thuật thống nhất cho ba phương án tham chiếu A, B, C** trong SA-03 và các bước tiếp theo (`SA-03.5`, `SA-04`).
  - Tài liệu này **KHÔNG phải là quyết định lựa chọn kiến trúc TO-BE cuối cùng** (chưa chọn A, B hay C).
  - Tài liệu này **KHÔNG ghi đè** [RB-KN05.2-001_Business_Requirements_Baseline_v1.0.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/RB-KN05.2-001_Business_Requirements_Baseline_v1.0.md) (`161` yêu cầu + `10` mã KM) hay các checklist chính thức của dự án.
- **Mức bằng chứng:** `DOCUMENT_EVIDENCE` (chỉ đạo đã xác nhận của chủ dự án tại đầu vào SA-03).

---

## 1. Quyết định về bề mặt quản trị nghiệp vụ

| Mã quyết định | Nội dung đã xác nhận | Hệ quả trực tiếp đối với SA-03 (A / B / C) |
|---|---|---|
| **DEC-KN05.2-UI-01** | Toàn bộ hoạt động quản trị nghiệp vụ trong phạm vi khóa luận phải thực hiện được trên **Dashboard CSKH**, bất kể lựa chọn kiến trúc nào (A, B hay C). **Không xem giao diện ERPNext Desk là chức năng Dashboard đã hoàn thành.** | Phương án **B** và **C** không được trừ bớt công việc Frontend Dashboard (`dashboard/src/*.js`) hay API quản trị bằng cách đẩy người dùng sang ERPNext Desk; mọi thao tác CRUD sản phẩm, giá, khuyến mãi, tồn kho, đơn hàng, đổi trả và vận chuyển đều phải đi qua Dashboard CSKH. |

---

## 2. Quyết định về quyền sở hữu dữ liệu nghiệp vụ (Business Data Ownership — SA-02.1)

| Mã | Nguyên tắc đã xác nhận | Ý nghĩa ràng buộc thiết kế |
|---|---|---|
| **DO-01** | **Một nguồn có thẩm quyền (Single Source of Truth)** cho mỗi dữ liệu nghiệp vụ trong một cấu hình triển khai. | Chấm dứt hoàn toàn hiện trạng AS-IS song song (vừa đọc ERPNext `Bin`, vừa trừ PG `ton_kho`; vừa lưu `catalog.json`, vừa đọc ERPNext `Item`). |
| **DO-02** | **Customer 360 và sổ địa chỉ** được quản lý nội bộ trên PostgreSQL trong cả ba phương án A, B và C. | Trong B/C-ERP, `Customer` bên ERPNext chỉ phục vụ giao dịch thương mại và gắn ánh xạ ổn định (`erp_customer_id`) với Customer 360; **không** dùng tên hoặc số điện thoại chưa xác minh làm định danh duy nhất (phù hợp `BR-KH-03`). |
| **DO-03** | Trong phương án B, **PostgreSQL** quản lý yêu cầu đặt hàng (`Order Request`) và luồng phê duyệt; **ERPNext/MariaDB** sở hữu đơn thương mại đã xác nhận (`Commercial Order`), tồn kho và voucher. | Tách rõ giai đoạn trước xác nhận (`cho_duyet` / `ai_de_xuat` trên PG, chưa giữ hàng) và giai đoạn xác nhận thương mại (giao dịch nguyên tử tạo/submit `Sales Order` + giữ 100% `SRE` + ghi lượt `Coupon` trong cùng MariaDB transaction). |
| **DO-04** | **Thanh toán chỉ ở mức vận hành trên PostgreSQL**, không bắt buộc tích hợp đầy đủ phân hệ kế toán ERPNext (`Sales Invoice` / `Payment Entry` / `Chart of Accounts`). | Loại bỏ điều kiện tiên quyết thiết lập hệ thống kế toán đầy đủ bên ERPNext cho `DH-12` và `DH-20`; COD và ghi nhận chuyển khoản/hoàn tiền thủ công tiếp tục quản lý vận hành trên PostgreSQL. |
| **DO-05** | Phương án **C** chọn provider tại thời điểm triển khai (`deployment-time`); **không** chuyển đổi nóng (hot-switch) và **không** tự fallback khi ERPNext mất kết nối. | Một cấu hình triển khai của C chỉ kích hoạt đúng 1 provider thương mại (`Internal` hoặc `ERPNext`); không phải xây đồng bộ 2 bộ dữ liệu thương mại song song hay migration tự động giữa 2 provider trong phạm vi đánh giá hiện tại. |

### Cấu hình tham chiếu phân chia sở hữu dữ liệu cho Phương án B

- **ERPNext / MariaDB sở hữu (Authoritative Commerce Core):**
  - Sản phẩm (`Item`) và hồ sơ tư vấn có cấu trúc (`Custom Field` trên `Item`).
  - Giá bán (`Price List`, `Item Price`).
  - Chương trình khuyến mãi & mã giảm giá (`Pricing Rule`, `Coupon Code`) kèm quy tắc còn thiếu (trần giảm tối đa, không cộng dồn, giới hạn lượt mỗi khách, kiểm tra lại giá trước chốt) bổ sung qua `Custom Field`, `Custom DocType` và `Custom Frappe App`.
  - Tồn kho (`Bin`, `Stock Ledger Entry`, `Stock Reservation Entry`, `Batch` nếu bật phạm vi `Should`).
  - Đơn thương mại đã xác nhận (`Sales Order`, `Delivery Note`, `Return Delivery Note`).
  - **Ưu tiên giao dịch:** Giữ xác nhận đơn thương mại, giữ hàng 100% và trừ lượt voucher trong **cùng một MariaDB transaction** (có khóa tài nguyên nhất quán trên mọi đường ghi kho).
- **PostgreSQL sở hữu (CSKH, AI & Orchestration Core):**
  - Customer 360 (`contacts`, `contact_points`, `contact_merges`, `contact_consents`, `yeu_cau_chu_the`...), sổ địa chỉ giao hàng, mapping ổn định `erp_customer_id`.
  - Yêu cầu đặt hàng (`Order Request`), đề xuất AI và hàng đợi phê duyệt (`ai_de_xuat`, `cho_duyet`).
  - `Order Projection` phục vụ hiển thị nhanh trên Dashboard CSKH, gắn hội thoại, phân quyền `account_memberships`.
  - Thanh toán vận hành (chuyển khoản thủ công, đối chiếu COD, ghi nhận hoàn tiền thủ công theo `DO-04`).
  - Yêu cầu đổi trả & phê duyệt RMA.
  - Vận chuyển GHN/GHTK (`Shipping Service`, vận đơn, webhook, đối soát timeout).
  - Hội thoại đa kênh, Enterprise RAG (`pgvector`), AI Memory (`ho_so_khach`), phân quyền/ủy quyền AI (`quyen`, `uy_quyen`), và tác vụ điều phối/Outbox/Workers.

---

## 3. Quyết định về tri thức AI & nguồn dữ liệu (AI Knowledge & Data Source — SA-02.2)

| Mã | Nguyên tắc đã xác nhận | Hệ quả trực tiếp đối với SA-03 |
|---|---|---|
| **KD-01** | **RAG phục vụ tri thức**; **Tool Calling phục vụ dữ liệu nghiệp vụ và giao dịch.** | Tuyệt đối không dùng nội dung RAG để xác nhận giá bán, tồn kho, voucher, đơn hàng hay trạng thái vận đơn (`BR-SP-08`). Loại bỏ tình trạng nhúng cứng giá/tồn tĩnh như `data/knowledge/san-pham-blanica.md` hiện tại. |
| **KD-02** | **Tự động lập chỉ mục thông tin tư vấn từ hồ sơ sản phẩm**; không nhập liệu hai lần. | Thay thế quy trình CLI thủ công `scripts/sinh_tai_lieu_san_pham.py` + `scripts/ingest.py` bằng pipeline lập chỉ mục tự động có kiểm soát phiên bản khi hồ sơ tư vấn sản phẩm thay đổi; tách riêng thay đổi giá/tồn (không re-embed) với thay đổi nội dung tư vấn (có re-embed). |
| **KD-03** | **Knowledge Base** quản lý tài liệu chuyên sâu, FAQ, chính sách và hướng dẫn doanh nghiệp độc lập với commerce provider. | `pgvector` + FTS `bo_dau` + `documents`/`document_versions`/`chunks` duy trì thống nhất trên PostgreSQL CSKH ở cả ba phương án A, B, C. |
| **KD-04** | AI kết hợp đồng thời **RAG + Business Tools + Customer 360 + AI Memory**. | Refactor tầng công cụ AI (`agent/core/tools.py`) gọi dịch vụ nghiệp vụ chuẩn thay vì đọc ghép `data/catalog.json` và PG/ERP rời rạc. |
| **KD-05** | Chỉ sử dụng tri thức **đã duyệt, còn hiệu lực, đúng phiên bản và phạm vi quyền**. | Duy trì ràng buộc `published` + `index_status='ready'` + `account_id`, đồng thời bổ sung kiểm soát phạm vi hiển thị (`customer_facing` vs `internal_only`), hiệu lực và vô hiệu hóa tức thì sản phẩm ngừng bán/tài liệu hết hạn. |
| **KD-06** | RAG **không thay thế** Business Rules, Authorization và Guardrails. | Bảo toàn nguyên vẹn 6 lớp lưới bảo vệ tại `agent/core/agent.py` và bổ sung chặn mã cho các quy tắc nghiệp vụ chưa có chốt cứng (ví dụ: không tự hứa giảm giá ngoài chính sách). |
| **KD-07** | **Không đưa dữ liệu cá nhân (PII) và AI Memory của từng khách vào RAG doanh nghiệp dùng chung.** | Giữ tách biệt vật lý tuyệt đối giữa `ho_so_khach`/`contacts` và `documents`/`chunks`; đảm bảo kiểm thử không rò rỉ memory giữa khách hàng. |
| **KD-08** | Đánh giá giá trị RAG bằng **thực nghiệm đối chứng**, chất lượng truy xuất, chất lượng tư vấn và an toàn. | Bổ sung phạm vi kiểm thử đối chứng 3 cấu hình (`LLM+Tools`, `LLM+RAG+Tools`, `LLM+RAG+Tools+Memory`) và prompt injection trong tài liệu vào `SA-03.4`. |

### Danh mục 17 năng lực Knowledge Base cần rà soát riêng (`KB-01..KB-17`)

> **Lưu ý phạm vi:** `KB-01..KB-17` là danh mục năng lực cần rà soát và đối chiếu với chức năng RAG hiện có + checklist hiện tại, **chưa phải yêu cầu mới đã thêm vào baseline `161` mã (`RB-KN05.2-001`)**. Phần công việc bổ sung nằm ngoài `161` mã baseline được báo cáo tách riêng tại `SA-03.3` để không âm thầm mở rộng phạm vi.

| Mã KB | Tên năng lực | Ưu tiên đề xuất | Đối chiếu ngắn với hiện trạng mã nguồn & Baseline 161 |
|---|---|---|---:|
| `KB-01` | Danh sách tài liệu | Must đề xuất | Đã có 1 phần (`GET /api/knowledge`); thiếu tìm kiếm/lọc/phân trang/xem lưu trữ |
| `KB-02` | Thêm, tải tài liệu | Must đề xuất | Đã có nhập text (`POST /api/knowledge`); thiếu upload tệp `.md/.pdf/.docx` & chạy nền |
| `KB-03` | Chỉnh sửa tài liệu | Must đề xuất | **Đã có** (`PUT /api/knowledge/{id}/draft` bảo toàn bản published) |
| `KB-04` | Xóa, ngừng sử dụng tài liệu | Must đề xuất | Đã có soft-archive (`DELETE`); thiếu khôi phục/hủy bản nháp |
| `KB-05` | Phân loại tri thức | Must đề xuất | **Chưa có** (chưa có cột taxonomy/danh mục trên `documents`) |
| `KB-06` | Liên kết SKU/danh mục | Must đề xuất | **Chưa có** (chưa có bảng liên kết tài liệu ↔ SKU/danh mục) |
| `KB-07` | Tự lập chỉ mục hồ sơ sản phẩm | Must đề xuất | **Trùng phạm vi với `SP-10`/`SP-15` (Must baseline)** — tính trong baseline, không cộng trùng |
| `KB-08` | Tự cập nhật chỉ mục | Must đề xuất | **Trùng phạm vi với `SP-15`/`SP-18` (Must baseline) & `DS-06`** — tính trong baseline, không cộng trùng |
| `KB-09` | Theo dõi trạng thái lập chỉ mục | Must đề xuất | **Đã có** (`document_versions.index_status`/`index_error`), cần nâng cấp khi chạy bất đồng bộ |
| `KB-10` | Xử lý lại tác vụ lỗi | Must đề xuất | Đã có retry 429 nội bộ; thiếu API/UI re-index và worker xử lý lỗi |
| `KB-11` | Kiểm soát tài liệu được phép sử dụng | Must đề xuất | **Đã có** (`published` + `ready` + `chot.py`); thiếu khoảng hiệu lực ngày |
| `KB-12` | Kiểm soát phạm vi truy cập | Must đề xuất | Đã có `account_id` + RBAC; thiếu `customer_facing` vs `internal_only` |
| `KB-13` | Phiên bản tài liệu | Should đề xuất | **Đã có** (`document_versions`, rollback); thiếu so sánh diff/ghi chú phiên bản |
| `KB-14` | Kiểm thử truy xuất | Should đề xuất | **Đã có** (`POST /api/knowledge/probe`); thiếu probe bản nháp & chi tiết điểm vector/FTS/RRF |
| `KB-15` | Truy vết nguồn | Should đề xuất | **Đã có đầy đủ** (`messages.dau_vet_ai`, `19b-can-cu-luot.js`) |
| `KB-16` | Thống kê câu hỏi thiếu tri thức | Could đề xuất | **Chưa có** (chỉ có tỷ lệ tổng hợp `ty_le_khong_can_cu`, chưa gom danh sách câu hỏi) |
| `KB-17` | AI tự sửa tri thức | Won't | **Đã tuân thủ** (0 tool ghi KB, chỉ người có `cau_hinh.sua` thao tác) |

---

## 4. Quyết định về đồng bộ dữ liệu & giao dịch (Data Synchronization — SA-02.3)

| Mã | Nguyên tắc đã xác nhận | Hệ quả trực tiếp đối với SA-03 |
|---|---|---|
| **DS-01** | Đồng bộ theo quyền sở hữu, **không tạo dual master**. | Không duy trì hai sổ tồn kho hoặc hai sổ sản phẩm có quyền ghi song song. |
| **DS-02** | Kiểm tra dữ liệu trọng yếu (giá, tồn, khuyến mãi, trạng thái đơn) tại **nguồn có thẩm quyền** trước khi thực thi. | Khắc phục lỗi AS-IS: AI dùng cache giá 900s (`tools.py:1445`), AI Chốt 4 đọc JSON tĩnh khi `ERP_LOAI=tep` (`tools.py:1420`), và `approve_order` không kiểm tra lại giá/tồn (`don_kho.py:809-838`). |
| **DS-03** | Đơn hàng, giữ hàng, voucher nhất quán trong **transaction của provider**; giao dịch liên hệ thống có điều phối và đối soát. | Phương án A dùng 1 PG transaction; Phương án B/C-ERP dùng 1 MariaDB transaction qua Custom Frappe App có khóa toàn bộ đường ghi + điều phối/đối soát PG↔MariaDB. |
| **DS-04** | **Ưu tiên tái sử dụng Outbox và worker hiện tại** trên PostgreSQL, **chưa bổ sung Message Broker riêng** (Kafka/RabbitMQ) nếu chưa chứng minh nhu cầu. | Refactor cơ chế Outbox PostgreSQL hiện có (tách HTTP khỏi transaction DB, bổ sung fencing token, `correlation_id`, `worker_heartbeats`, mở rộng bảng `domain_outbox` dùng chung) thay vì thêm hạ tầng broker mới. |
| **DS-05** | **Idempotency, retry và reconciliation**; timeout **không mặc định là thất bại**. | Áp dụng thống nhất khóa idempotency mức DB (`UNIQUE`), trạng thái `unknown_timeout`/`pending_reconcile` và worker đối soát cho cả tạo đơn ERP (`POC-IT-02`, `RETEST-05 5C1`), tạo vận đơn GHN & GHTK (sửa lỗi `ghtk.py` hiện đang gán `rejected` khi timeout!). |
| **DS-06** | Đồng bộ RAG theo phiên bản, **xử lý sự kiện sai thứ tự**, vô hiệu hóa nội dung lỗi thời. | Gắn monotonic `source_version` / `source_updated_at` trên tài liệu sinh từ SKU để bỏ qua sự kiện cũ đến muộn và tự archive/vô hiệu hóa khi SKU ngừng bán. |
| **DS-07** | **GHN/GHTK có thẩm quyền về trạng thái vận chuyển**; xuất và hoàn kho theo điều kiện nghiệp vụ. | Loại bỏ xung đột `vong_dong_bo.keo_trang_thai_giao` ghi đè trạng thái từ ERPNext `Delivery Note`; tách hủy vận đơn khỏi hủy đơn (`BR-VC-09`, `BR-CROSS-03`); chỉ xuất kho khi có bằng chứng bàn giao tin cậy và chỉ nhập hoàn sau kiểm hàng. |
| **DS-08** | **Không tự fallback**; **không báo giao dịch thành công khi kết quả chưa xác định** (`BR-CROSS-06`). | Khi ERPNext hoặc hãng vận chuyển mất kết nối/timeout, giữ nguyên trạng thái chờ đối soát và trả phản hồi trung thực; không tự hạ cấp sang kho PG cục bộ. |

---

## 5. Định nghĩa chuẩn ba phương án tham chiếu dùng trong SA-03

| Chiều so sánh | Phương án A — Internal Business Architecture | Phương án B — ERPNext Business Architecture | Phương án C — Dual Provider Architecture |
|---|---|---|---|
| **Nguồn có thẩm quyền thương mại** | 100% PostgreSQL nội bộ (sản phẩm, tư vấn, giá, KM/voucher, tồn kho, đơn hàng, đổi trả, thanh toán vận hành). | ERPNext/MariaDB (sản phẩm, tư vấn cấu trúc, giá, KM/voucher, tồn kho, đơn thương mại đã xác nhận) + Custom Frappe App. | Chọn 1 trong 2 provider lúc triển khai (`Internal` hoặc `ERPNext`) qua giao diện nghiệp vụ chung (`DO-05`). |
| **Nguồn có thẩm quyền CSKH & AI** | PostgreSQL CSKH (Customer 360, địa chỉ, hội thoại, RAG `pgvector`, AI Memory, quyền AI, Shipping GHN/GHTK, Outbox). | PostgreSQL CSKH (Customer 360, địa chỉ, Order Request/Approval, Order Projection, thanh toán vận hành, RMA, Shipping GHN/GHTK, hội thoại, RAG `pgvector`, AI Memory, Outbox). | PostgreSQL CSKH dùng chung 100% cho cả 2 provider. |
| **Bề mặt quản trị (`DEC-KN05.2-UI-01`)** | 100% trên Dashboard CSKH. | 100% trên Dashboard CSKH (không tính ERPNext Desk). | 100% trên Dashboard CSKH. |
| **Phạm vi loại trừ tường minh** | Không phụ thuộc ERPNext. | Không bắt buộc kế toán đầy đủ ERPNext (`DO-04`); không tạo dual master tồn kho/đơn tại PG (`DO-01`). | Không chuyển nóng, không auto-fallback (`DO-05`, `DS-08`), không đồng bộ 2 bộ dữ liệu thương mại song song, không migration tự động giữa 2 provider. |

# TO-BE Design KN-05.2 — Tài liệu Hợp nhất Thiết kế Mục tiêu Đã Phê duyệt (`TB-01..04`)

- **Mã tài liệu:** `TO-BE-KN05.2-001`
- **Trạng thái:** `APPROVED`
- **Người phê duyệt:** Project Owner (Chủ dự án)
- **Kiến trúc nền tảng:** `ADR-KN05.2-001 (B1 refined)`
- **Nguồn hợp nhất:** 22 quyết định thiết kế TO-BE (`TB-F01..05`, `TB-P01..05`, `TB-T01..06`, `TB-M01..06`) đã phê duyệt qua các giai đoạn `TB-01..04`, đầu vào phê duyệt tại `RB-01..05`, `SA-02`, `TI-00/01/02`, `Gate 0` và lượt hiệu chỉnh phê duyệt `2026-12-05`. *(Lưu ý: đây là bản ghi hợp nhất các quyết định thiết kế đã duyệt theo `OI-05`, không tự bổ sung quyết định chưa được phê duyệt; các tên bảng, trường, API và thư mục là hợp đồng logic cần đối chiếu schema/mã nguồn hiện có trước triển khai theo `TB-T06`.)*

---

## 1. TB-01 — Functional Architecture (`TB-F01..05`)

### 1.1. 5 Quyết định Kiến trúc Chức năng đã phê duyệt
- **`TB-F01`:** Tổ chức toàn bộ năng lực hệ thống thành **4 nhóm chức năng, 16 module (`FM-01..FM-16`)** phủ cả lõi CSKH Release 1 và mở rộng thương mại KN-05.2.
- **`TB-F02`:** Giữ nguyên nền tảng Dashboard CSKH, hệ thống CSS (`dashboard/app.css`) và layout hiện tại; bổ sung hoặc refactor có kiểm soát theo nhu cầu, không thay đổi design system toàn cục.
- **`TB-F03`:** Nhóm menu điều hướng theo nghiệp vụ người dùng (không bắt buộc mỗi năng lực kỹ thuật có một màn hình/menu riêng): **Voucher ∈ `FM-07`**, **Thanh toán vận hành ∈ `FM-09`**, **Hoàn tiền vận hành ∈ `FM-10`**, **AI Memory ∈ `FM-03` (hồ sơ từng khách) và `FM-12` (quản trị AI)**.
- **`TB-F04`:** Mọi giao diện Dashboard CSKH và mọi AI Business Tool đều sử dụng chung một tầng **Business Services** để bảo đảm đồng nhất quy tắc nghiệp vụ, phân quyền và bất biến dữ liệu.
- **`TB-F05`:** Giữ nguyên phân loại ưu tiên **MoSCoW** (`113 Must, 29 Should, 10 Could, 9 Won't`) và phạm vi tối thiểu `AD-03`; việc xếp vị trí một chức năng vào module không làm thay đổi mức ưu tiên của chức năng đó.

### 1.2. Danh mục 16 Module chức năng (`FM-01..FM-16`)
| Mã | Tên Module | Nhóm chức năng | Phạm vi trách nhiệm chính |
|---|---|---|---|
| `FM-01` | Tổng quan vận hành | Vận hành & Tương tác CSKH | Dashboard tổng quan, chỉ số SLA theo lịch linh hoạt (`0062`), cảnh báo vận hành. |
| `FM-02` | Hội thoại đa kênh | Vận hành & Tương tác CSKH | Native Inbox (Zalo, FB, IG, WA, Webchat), Claim/phản hồi/Resolve, Outbox bền vững, thông báo tự động kết quả đơn/vận đơn. |
| `FM-03` | Quản lý khách hàng | Vận hành & Tương tác CSKH | Customer 360, định danh đa kênh, sổ nhiều địa chỉ, gộp/hoàn tác C360, PDPL/đồng thuận, **AI Memory từng khách** (`ho_so_khach`). |
| `FM-04` | Phê duyệt và chuyển giao | Vận hành & Tương tác CSKH | Handover thông thường (chuyển hàng đợi + thông báo, không tạo trùng `cong_viec` theo `OI-03`), Pending Actions/công việc xử lý nghiệp vụ cụ thể, duyệt đơn/RMA/đề xuất AI 3 cấp. |
| `FM-05` | Quản lý sản phẩm | Quản trị Thương mại | CRUD sản phẩm, danh mục, ảnh, trạng thái kinh doanh (`Business Status`) và hồ sơ tư vấn có cấu trúc trên ERPNext qua RPC. |
| `FM-06` | Quản lý giá bán | Quản trị Thương mại | Tra cứu, thiết lập, thay đổi giá bán nguyên VND (`Item Price` ERPNext qua RPC), lịch sử giá (`Should`). |
| `FM-07` | Quản lý khuyến mãi | Quản trị Thương mại | `CSKH Promotion Policy`, **Voucher** (`CSKH Coupon Usage`), điều kiện/thời gian/giới hạn lượt, động cơ tính ưu đãi 1 CT/đơn (`KM-01..04` Must). |
| `FM-08` | Quản lý tồn kho | Quản trị Thương mại | 3 chỉ số tồn (`actual / reserved / available`), nhập kho, kiểm kê & `CSKH Stock Hold`, giữ/giải phóng/xuất bàn giao/nhập hoàn, sổ biến động `SLE`. |
| `FM-09` | Quản lý đơn hàng | Đơn hàng, Hậu mãi & Vận chuyển | `Order Request` vs `Commercial Order`, báo giá sống & `quote_token`, xác nhận/sửa/hủy pre-handoff, 8 trục trạng thái độc lập, **Thanh toán vận hành** (`DO-04`). |
| `FM-10` | Quản lý đổi trả | Đơn hàng, Hậu mãi & Vận chuyển | Vòng đời RMA độc lập (`return_requests`/`return_items`), phê duyệt, kiểm hàng hoàn tách kho tốt/hỏng, **Hoàn tiền vận hành thủ công** (`Should`, `DO-04`). |
| `FM-11` | Quản lý vận chuyển | Đơn hàng, Hậu mãi & Vận chuyển | `shipments 1:N`, tính phí, tạo/hủy vận đơn pre-handoff, webhook & tra cứu chủ động GHN/GHTK (`DS-07`), bàn giao toàn bộ (`OPEN-06`), giao thất bại/hoàn hàng, COD. |
| `FM-12` | Quản lý AI Agent | AI, Tri thức & Quản trị hệ thống | AI Orchestration, 6 lớp Guardrails + chặn hứa giảm giá/báo thành công giả, khung 3 cấp ủy quyền, AI Business Tools dùng chung, **quản trị AI Memory**, đánh giá `E1/E2/E3`. |
| `FM-13` | Quản lý tri thức | AI, Tri thức & Quản trị hệ thống | Enterprise RAG (`pgvector`), Draft/Publish/Version/Rollback (`FR-13..15`), tự động lập/cập nhật chỉ mục sản phẩm kèm theo dõi & retry tối thiểu (`RB-F04`), kiểm soát hiệu lực & `audience_scope` (`WP-CD-01`). |
| `FM-14` | Nhân viên và phân quyền | AI, Tri thức & Quản trị hệ thống | RBAC fail-closed (`can_quyen`), phạm vi `account_memberships`, chặn tuyệt đối 6 hành vi AI `CODE_ENFORCED_BLOCK` + `KB-17`. |
| `FM-15` | Kết nối và tích hợp | AI, Tri thức & Quản trị hệ thống | Cấu hình kênh chat, ERPNext/RPC, GHN/GHTK (`CredentialVault` mã hóa), health-check trung thực không xanh giả. |
| `FM-16` | Giám sát và quản trị vận hành | AI, Tri thức & Quản trị hệ thống | Durable Command (`commerce_commands`), đối soát giao dịch timeout/stale revision, cảnh báo Stock Hold/chênh lệch, Audit Log append-only, chi phí AI và break-glass `DA-06`. |

---

## 2. TB-02 — Business Process Design (`TB-P01..05`)

### 2.1. 5 Quyết định Quy trình Nghiệp vụ đã phê duyệt
- **`TB-P01`:** Chuẩn hóa toàn bộ luồng vận hành thành **12 quy trình nghiệp vụ (`BP-01..BP-12`)** xuyên suốt từ tiếp nhận hội thoại đến hậu mãi và đối soát.
- **`TB-P02`:** Phân biệt tường minh 5 đối tượng giao dịch (**Báo giá**, **Order Request chờ duyệt**, **Đơn thương mại đã xác nhận**, **Vận đơn**, **Bàn giao thực tế**) và quản lý độc lập **8 trục trạng thái**: (1) Phê duyệt, (2) Thương mại, (3) Giữ hàng, (4) Vận chuyển, (5) Thanh toán, (6) Đổi trả, (7) Hoàn tiền, (8) Đồng bộ/Đối soát.
- **`TB-P03`:** Ranh giới tác động kho & voucher bất biến: **Báo giá và Order Request chờ duyệt** không giữ hàng, không tiêu thụ voucher; **Xác nhận đơn** giữ đủ 100% hàng (`SRE`) và ghi lượt voucher nguyên tử; **Tạo/hủy vận đơn** không làm thay đổi tồn kho, reservation hay voucher; **Bàn giao thực tế toàn bộ (`OPEN-06`)** mới lập `Delivery Note` xuất kho và giải phóng lượng giữ.
- **`TB-P04`:** Ranh giới hậu mãi & tài chính bất biến: Hàng hoàn chỉ được cộng vào tồn bán được sau kiểm tra đạt chất lượng (hàng hỏng vào kho hư hỏng riêng); **Giao hàng thành công ≠ Đã thực nhận tiền**; **Return DN / Credit Note ≠ Đã hoàn tiền**.
- **`TB-P05`:** Mọi ngoại lệ vượt quyền, timeout, chênh lệch kho hoặc lỗi đồng bộ bắt buộc đi qua cơ chế phê duyệt (HITL), đối soát bền vững (`commerce_commands`) hoặc xử lý thủ công có trách nhiệm rõ ràng (`manual_required`), tuyệt đối không báo thành công giả.

### 2.2. Danh mục 12 Quy trình Nghiệp vụ (`BP-01..BP-12`)
| Mã | Tên quy trình | Module tham gia chính |
|---|---|---|
| `BP-01` | Tiếp nhận và xử lý hội thoại đa kênh | `FM-02`, `FM-12`, `FM-04`, `FM-03`, `FM-01` |
| `BP-02` | Quản lý sản phẩm và cập nhật tri thức | `FM-05`, `FM-13`, `FM-12` |
| `BP-03` | Quản lý giá bán và khuyến mãi | `FM-06`, `FM-07`, `FM-12` |
| `BP-04` | Nhập kho, kiểm kê và xử lý chênh lệch | `FM-08`, `FM-09`, `FM-16` |
| `BP-05` | Tư vấn và báo giá | `FM-12`, `FM-13`, `FM-05`, `FM-06`, `FM-07`, `FM-08`, `FM-03`, `FM-11` |
| `BP-06` | Tạo và xác nhận đơn hàng | `FM-09`, `FM-04`, `FM-08`, `FM-07`, `FM-12`, `FM-16` |
| `BP-07` | Sửa và hủy đơn hàng | `FM-09`, `FM-08`, `FM-07`, `FM-11`, `FM-12`, `FM-04` |
| `BP-08` | Tạo vận đơn và bàn giao hàng | `FM-11`, `FM-09`, `FM-08`, `FM-12`, `FM-15` |
| `BP-09` | Theo dõi giao hàng và thanh toán | `FM-11`, `FM-09`, `FM-02`, `FM-12` |
| `BP-10` | Xử lý đổi trả và hoàn tiền | `FM-10`, `FM-04`, `FM-08`, `FM-11`, `FM-09`, `FM-12` |
| `BP-11` | Quản lý hồ sơ và chăm sóc khách hàng | `FM-03`, `FM-02`, `FM-12`, `FM-14` |
| `BP-12` | Phê duyệt, xử lý sự cố và đối soát | `FM-04`, `FM-16`, `FM-14`, `FM-15`, `FM-08`, `FM-09`, `FM-10`, `FM-11` |

### 2.3. 13 Kịch bản Kiểm thử E2E Mục tiêu (`E2E-01..E2E-13`)
1. `E2E-01`: Sản phẩm mới -> cập nhật tri thức -> AI tư vấn (`BP-02`, `BP-05`).
2. `E2E-02`: Tư vấn -> báo giá -> xác nhận -> tạo đơn và giữ hàng (`BP-05`, `BP-06`).
3. `E2E-03`: Voucher -> sửa đơn -> tái kiểm tra giá/KM (`BP-03`, `BP-07`).
4. `E2E-04`: Xác nhận đồng thời khi tồn/voucher giới hạn (`BP-06`, `BP-12`).
5. `E2E-05`: Tạo vận đơn -> hủy -> tạo vận đơn thay thế (`BP-08`).
6. `E2E-06`: Xác nhận -> bàn giao -> xuất kho -> giao hàng -> thanh toán (`BP-06`, `BP-08`, `BP-09`).
7. `E2E-07`: Hủy đơn trước bàn giao -> giải phóng hàng và voucher (`BP-07`).
8. `E2E-08`: Giao thất bại -> nhận hàng hoàn -> kiểm tra -> nhập kho (`BP-09`, `BP-10`).
9. `E2E-09`: Yêu cầu trả hàng -> phê duyệt -> kiểm hàng -> xử lý (`BP-10`, `BP-12`).
10. `E2E-10`: Timeout ERPNext -> đối soát -> khôi phục đúng một giao dịch (`BP-12`, `BP-06`, `BP-08`).
11. `E2E-11`: Kiểm kê thiếu tồn -> khóa bán -> xử lý đơn liên quan (`BP-04`, `BP-12`).
12. `E2E-12`: Định danh đa kênh -> Customer 360 -> cá nhân hóa (`BP-01`, `BP-11`, `BP-05`).
13. `E2E-13`: AI vượt quyền -> HITL -> nhân viên xử lý (`BP-01`, `BP-12`).

---

## 3. TB-03 — Data & Technical Architecture (`TB-T01..06`)

### 3.1. 6 Quyết định Kiến trúc Dữ liệu & Kỹ thuật đã phê duyệt
- **`TB-T01` (Kiến trúc ứng dụng):** Giữ **Modular Monolith FastAPI** kết hợp **ERPNext `15.120.0` + Custom Frappe App `cskh_commerce`**; không tách sang Microservices; giữ nguyên API và AI Tool hiện tại khi còn phù hợp.
- **`TB-T02` (Lưu trữ & Hàng đợi sự kiện):** Sử dụng **PostgreSQL + pgvector** cho toàn bộ miền CSKH/RAG/Memory/Order Request/RMA/Payment/Shipping/Durable Command và **MariaDB** cho ERPNext + `cskh_commerce`. Tận dụng cơ chế **Outbox hiện tại (`outbox_jobs`)**, không bắt buộc bổ sung message broker ngoài (Kafka/RabbitMQ) hay tách bảng `domain_outbox` riêng nếu bảng hiện có đáp ứng.
- **`TB-T03` (Kiểm soát AI Tools & Quote Token):** Mọi thao tác ghi thương mại đi qua Business Services dùng chung và Controlled RPC. **AI tuyệt đối không tự cung cấp quyền, boolean xác nhận khách, giá giảm thủ công, `contact_id` tùy ý hay kết quả commit.** `quote_token` do server phát hành gắn với giỏ hàng, khách hàng, hội thoại và bằng chứng xác nhận khách từ server (`customer_confirmation_event_ref`), được claim nguyên tử chống tái sử dụng bởi command khác khi đang pending (`TI-F04`, `DA-03`).
- **`TB-T04` (Ranh giới Giao dịch & Đối soát):** Durable Command lưu `canonical_payload`, `idempotency_key`, `request_hash`, `revision` và kết quả thực thi; `NOT_FOUND` sau timeout không chứng minh rollback; retry cùng key & cùng payload (khác payload trả 409); chống stale worker (lease/fencing, vá `D-02`) và stale revision (409); **không giữ PostgreSQL transaction mở trong lúc gọi HTTP**; **không sử dụng 2PC**.
- **`TB-T05` (Kiến trúc RAG, Tri thức & Tách trạng thái):** RAG quản lý metadata phiên bản, hiệu lực (`effective_from/to`, `superseded_at`), phê duyệt (`published`) và phạm vi truy cập (`audience_scope`, `account_id`), cô lập tuyệt đối PII và AI Memory (`ho_so_khach`) khỏi kho tri thức dùng chung (`KD-05..07`). Đồng bộ sản phẩm sang RAG tuân thủ tách biệt 4 trạng thái độc lập (**Business Status**, **Commercial Readiness**, **Advisory Readiness**, **Index Readiness** — `RB-F03`), không đòi 1 transaction nguyên tử MariaDB–PostgreSQL mà dùng `source_version`, `content_hash`, durable event, version watermark, reconciliation và fail-closed.
- **`TB-T06` (Triển khai, Bảo mật & Hợp đồng Logic):** Duy trì Docker Compose, phân tách môi trường dev/kiemthu/prod và bảo mật nhiều lớp (RBAC fail-closed, 6 lớp Guardrails + chặn hứa giảm giá, `CredentialVault`, khóa ERPNext Desk `OPS-01`). **Các tên bảng, trường, quyền RBAC, endpoint và cấu trúc thư mục đề xuất trong tài liệu thiết kế chỉ là hợp đồng logic, bắt buộc đối chiếu với schema và mã nguồn hiện có trước khi triển khai, không tự biến thành ràng buộc vật lý bất biến.**

---

## 4. TB-04 — Migration & Cutover Design (`TB-M01..06`)

### 4.1. 6 Quyết định Chuyển đổi Dữ liệu & Cutover đã phê duyệt
- **`TB-M01` (Chiến lược triển khai):** Phát triển từng phần trong môi trường riêng (`kiemthu` / staging); thực hiện **cutover tập trung cho cụm đơn hàng, tồn kho và khuyến mãi** để không xảy ra trạng thái lai hai nguồn kho.
- **`TB-M02` (Bảo toàn dữ liệu & chống xung đột):** Tuyệt đối **không cộng tồn kho từ hai nguồn** (PG `ton_kho` và ERPNext `Bin`) và **không ghi đè dữ liệu xung đột tùy ý**. Bảo toàn nguyên vẹn mã đơn hàng, `Customer 360 ID`, lịch sử giá, vận đơn cũ và toàn bộ bảng CSDL cũ (không xóa dữ liệu hoặc drop bảng cũ tùy ý để giữ lịch sử và checksum migration); sau cutover bảo đảm **0 đường ghi vào bảng PG `ton_kho`/`kho_bien_dong`**.
- **`TB-M03` (Công cụ Migration idempotent):** Bộ script migration bắt buộc hỗ trợ đủ 5 chế độ: **`inspect`**, **`dry-run`**, **`apply`**, **`resume`** và **`verify`**; chạy lại nhiều lần không tạo bản ghi trùng lặp.
- **`TB-M04` (Sao lưu & Diễn tập khôi phục):** Thực hiện backup đầy đủ cả PostgreSQL và MariaDB và **diễn tập kiểm chứng restore** trên bản sao kiểm thử trước cutover.
- **`TB-M05` (Kiểm soát cửa sổ Cutover & Phục hồi):** Tạm dừng toàn bộ quyền ghi thương mại trong cửa sổ cutover; kiểm soát sạch các Durable Command đang thực thi, worker nền cũ và webhook đang chờ trước khi mở lại. Sau khi hệ thống đã phát sinh giao dịch mới sau cutover, **ưu tiên forward recovery** (khắc phục tiến tới kèm đối soát) thay vì restore mù gây mất giao dịch.
- **`TB-M06` (Ưu tiên môi trường khóa luận):** Ưu tiên môi trường nghiên cứu/demo sạch có dữ liệu chuẩn hóa và kiểm chứng quy trình migration trên bản sao CSDL kiểm thử (`kiemthu`); không bắt buộc migrate dữ liệu giao dịch thật khi chưa có nhu cầu vận hành thực tế.

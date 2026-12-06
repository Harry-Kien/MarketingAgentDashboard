# ADR-KN05.2-001 — Kiến trúc Chính thức Hệ thống CSKH Tích hợp ERPNext (`B1 refined`)

- **Mã tài liệu:** `ADR-KN05.2-001`
- **Trạng thái:** `APPROVED`
- **Người phê duyệt:** Project Owner (Chủ dự án)
- **Nguồn phê duyệt:** Phê duyệt trực tiếp của chủ dự án trong quá trình SA-04 / SA-04.5 / RB-01..05 và lượt hoàn thiện Baseline `2026-12-05`
- **Nguồn hợp nhất:** `SA-02_Confirmed_Design_Decisions.md`, `SA-03.5_Technical_Impact_Review.md`, `TI-00/01/02` (bản hiệu chỉnh sau Gate 0), `GATE0_Summary.md`, `GATE0_Test_Results.json` và các quyết định đã phê duyệt tại phiên RB-01..05 / `2026-12-05`. *(Lưu ý: đây là bản ghi hợp nhất chính thức các quyết định đã duyệt để lưu trữ truy vết trong repository theo `OI-05`; không tự bổ sung quyết định kiến trúc mới ngoài phạm vi đã phê duyệt.)*

---

## 1. Bối cảnh và các phương án đã xem xét

Hệ thống CSKH đa kênh BLANICA (FastAPI + PostgreSQL/pgvector + Dashboard thuần HTML/JS/CSS) cần mở rộng sang phạm vi thương mại KN-05.2 (161 yêu cầu thuộc 6 miền Sản phẩm, Giá bán, Khuyến mãi, Tồn kho, Đơn hàng/Đổi trả, Vận chuyển) trong khi vẫn bảo toàn toàn bộ lõi CSKH Release 1, bảo mật 6 lớp AI Guardrails và mục tiêu khóa luận.

Trong giai đoạn SA-01..SA-04, nhóm đã đánh giá ba phương án kiến trúc trên cơ sở kiểm chứng thực tế `ERPNext 15.120.0 / Frappe 15.118.0` (`SA-01.8`) và phân tích tác động kỹ thuật (`SA-03.5`):

| Phương án | Mô tả tóm tắt | Kết quả đánh giá |
|---|---|---|
| **Phương án A** | Quản lý nghiệp vụ thương mại hoàn toàn nội bộ trên PostgreSQL. | Không chọn — phải tự xây lại toàn bộ lõi tồn kho, sổ cái kho (SLE), giữ hàng (SRE), chứng từ giao/trả hàng. |
| **Phương án B (gốc)** | ERPNext làm lõi thương mại chuẩn cho mọi mảng kể cả `Pricing Rule` / `Coupon Code`. | Tinh chỉnh thành **B1 refined** — PoC `SA-01.8` chứng minh `Pricing Rule`/`Coupon Code` gốc có hạn chế về trần giảm/cộng dồn/đồng thời và không thể để ghi mở từ ERPNext Desk. |
| **Phương án C** | Hỗ trợ đồng thời Dual Provider (`Internal` + `ERPNext`) qua lớp trừu tượng chung (`DO-05`). | Không chọn — tăng mạnh độ phức tạp, rủi ro lệch hành vi và chi phí bảo trì không cần thiết cho phạm vi khóa luận. |
| **`B1 refined` (ĐƯỢC CHỌN)** | Tận dụng có chọn lọc ERPNext `15.120.0` cho lõi sản phẩm/giá/kho/SRE/đơn/chứng từ hàng hóa; tự phát triển Custom Frappe App `cskh_commerce` (0 sửa core) cho Promotion Engine, Voucher Usage, Transaction Control, Lock/Hold/Idempotency và Controlled RPC; CSKH PostgreSQL làm chủ CSKH, AI Agent, C360, RAG, Memory, Order Request, RMA, thanh toán vận hành và vận chuyển. | **PHÊ DUYỆT CHÍNH THỨC (`ADR-KN05.2-001`)**. |

---

## 2. Quyết định chính thức (`B1 refined`) và Lý do lựa chọn

1. **CSKH là sản phẩm chính của khóa luận:** Toàn bộ nghiệp vụ quản trị trong phạm vi baseline thực hiện thống nhất trên **Dashboard CSKH** (`DEC-KN05.2-UI-01`); không xem ERPNext Desk là giao diện hoàn thành.
2. **Tận dụng có chọn lọc, không sửa core ERPNext/Frappe:** Mọi mở rộng phía ERPNext nằm hoàn toàn trong Custom Frappe App `cskh_commerce` và metadata có kiểm soát (`Custom Field`, `Property Setter` cục bộ, `Custom DocPerm`, `hooks.py`).
3. **Loại bỏ Dual Provider, dual-write và auto-fallback:** Loại `DO-05` khỏi phạm vi triển khai (bảo toàn trong lịch sử nghiên cứu SA-02/SA-03.5); tuyệt đối không duy trì ghi song song bảng PG `ton_kho` với ERPNext `Bin` và không tự động fallback sang nguồn thương mại nội bộ khi ERPNext lỗi (`DS-08`).
4. **Dùng chung Business Services:** Mọi màn hình Dashboard và mọi AI Business Tool đều gọi chung tầng Business Services phía FastAPI; giá bán, tồn kho và khuyến mãi giao dịch lấy từ Business Tools sống, còn RAG chỉ phục vụ tri thức tư vấn (`KD-01`).

---

## 3. Phân định Quyền sở hữu Dữ liệu (Single Source of Truth — `DO-01..04`, `KD-01..08`)

| Thành phần / Hệ thống | Dữ liệu làm chủ (Source of Truth) | Không làm chủ / Ghi chú |
|---|---|---|
| **ERPNext `15.120.0` (MariaDB)** | `Item` + Custom Fields hồ sơ tư vấn sản phẩm có cấu trúc; `Item Group`, `Brand`, hình ảnh; `Price List` & `Item Price`; `Warehouse`, `Bin`, `Stock Ledger Entry (SLE)`, `Stock Reservation Entry (SRE)`; `Sales Order`; `Delivery Note` & `Return Delivery Note`. | Tắt `Pricing Rule`/`Coupon Code` native trên đơn (`ignore_pricing_rule = 1`); không dùng phân hệ kế toán `Sales Invoice`/`Payment Entry` (`DO-04`). |
| **Custom App `cskh_commerce` (MariaDB)** | `CSKH Promotion Policy`, `CSKH Coupon Usage`, `CSKH Idempotency Key`, `CSKH Order Lock`, `CSKH Stock Discrepancy Event`, `CSKH Stock Hold`, thư viện khóa toàn cục (`stock_locks.py`) và toàn bộ **Controlled RPC**. | Không sửa core ERPNext/Frappe; chặn mọi đường ghi trực tiếp ngoài RPC (`OPS-01`). |
| **Hệ thống CSKH (PostgreSQL + pgvector)** | Customer 360 (`contacts`, `contact_points`, `contact_addresses`, `contact_erp_links` 1:N — `DO-02`); Hội thoại đa kênh & Native Inbox; `Order Request`/Phê duyệt & `Order Projection` (`DO-03`); `quote_snapshots`; RMA (`return_requests`/`return_items`); Thanh toán & hoàn tiền vận hành thủ công (`DO-04`); Vận chuyển (`shipments 1:N`); `commerce_commands` (Durable Command) & Outbox (`outbox_jobs`); Enterprise RAG (`pgvector`, `KD-03`) và AI Memory (`ho_so_khach` tách biệt khỏi shared RAG, `KD-07`); RBAC fail-closed & Audit Log. | Ngừng ghi hoàn toàn bảng PG `ton_kho`/`kho_bien_dong` và ngừng dùng `data/catalog.json` làm master runtime sau cutover (giữ bảng cũ chỉ đọc bảo toàn lịch sử & checksum). |
| **GHN / GHTK (Bên ngoài)** | Nguồn thẩm quyền duy nhất cho trạng thái hành trình vận chuyển và webhook vận đơn (`DS-07`). | Không để `Delivery Note` ERPNext ghi đè trạng thái giao hàng của hãng. |

---

## 4. Controlled RPC và Ranh giới Giao dịch (`DS-01..08`, `TI-F01..06`)

- **Nguyên tử trong MariaDB (`cskh_commerce`):** Xác nhận đơn (`Sales Order` + giữ đủ `100% SRE` + ghi lượt `CSKH Coupon Usage`), sửa đơn pre-handoff (nhánh giữ SO, nhánh `update_child_qty_rate` bọc khóa, nhánh `Cancel & Amend` đổi voucher), hủy đơn (hủy SO + giải phóng `SRE` + hoàn đúng 1 lượt voucher), bàn giao xuất kho (duy nhất 1 `Delivery Note` toàn bộ đơn), kiểm kê thiếu tồn (ghi bền vững `CSKH Stock Discrepancy Event` + `CSKH Stock Hold` kể cả khi API trả HTTP 409) và nhập hàng hoàn tách kho tốt/hỏng (`Return DN` giữ `orig_rate`) phải chạy trong ranh giới giao dịch và khóa hàng (`stock_locks.py`) dùng chung.
- **Nhất quán liên hệ thống PG <-> MariaDB:**
  - Tuyệt đối **không mở PostgreSQL transaction trong lúc gọi HTTP** sang ERPNext và **không sử dụng 2PC**.
  - Mọi giao dịch thương mại đi qua **Durable Command** trên PostgreSQL lưu `canonical_payload`, `idempotency_key`, `request_hash`, `order_revision` và trạng thái thực thi, đối chiếu với `CSKH Idempotency Key` trên MariaDB.
  - **`NOT_FOUND` sau timeout không chứng minh rollback:** Phải đối soát và retry cùng `idempotency_key` + cùng `canonical_payload` (khác payload trả 409); chống stale worker và stale revision; khi không tự phục hồi chuyển `manual_required` bảo toàn dữ liệu.
- **Khóa quyền ghi ngoài RPC (`OPS-01` & `DA-06`):** Khóa quyền ghi vận hành trên ERPNext Desk qua `Custom DocPerm` + multi-event hooks; bảo trì khẩn cấp (break-glass) bắt buộc kiểm soát/tạm dừng giao dịch liên quan, ghi audit đầy đủ và chạy đối soát trước khi mở lại.

---

## 5. Tổng hợp Quyết định Nghiệp vụ và Kỹ thuật Đã Phê duyệt

### 5.1. Quyết định `OPEN-01..09` và `OPS-01`
- **`OPEN-01`:** Mỗi đơn tối đa 1 chương trình khuyến mãi; khi nhiều chương trình tự động hợp lệ, chọn lợi ích tiền giảm cao nhất cho khách.
- **`OPEN-02`:** Tiền tệ vận hành làm tròn nguyên VND theo `ROUND_HALF_UP`.
- **`OPEN-03`:** Cho phép đổi voucher trước bàn giao; bắt buộc tái kiểm tra điều kiện, xử lý vận đơn hoạt động (nếu có) và xác nhận lại với khách.
- **`OPEN-04`:** Kiểm kê thiếu so với lượng đang giữ (`counted_qty < reserved_stock`) phải ghi sự kiện chênh lệch bền vững, khóa bán SKU (`CSKH Stock Hold`), cảnh báo và xử lý đơn liên quan (không tự hủy đơn cũ).
- **`OPEN-05`:** Chưa giữ hàng theo lô lúc xác nhận đơn; FEFO khi xuất kho thuộc phạm vi `Should`.
- **`OPEN-06`:** Chỉ hỗ trợ bàn giao toàn bộ đơn (không giao hàng một phần).
- **`OPEN-07`:** Trả một phần (`Should`) tính hoàn theo giá thực tế sau phân bổ khuyến mãi; không tự động thu hồi ưu đãi phần khách giữ lại.
- **`OPEN-08`:** AI chỉ được tạo vận đơn sau khi đơn đã xác nhận, giữ đủ 100% tồn kho và qua kiểm tra quyền tại Backend.
- **`OPEN-09`:** Sau bàn giao không sửa mặt hàng/số lượng hoặc hủy trực tiếp đơn; chuyển sang đổi trả hoặc hỗ trợ vận chuyển.
- **`OPS-01`:** Khóa quyền ghi nghiệp vụ vận hành qua ERPNext Desk; toàn bộ quản trị qua Dashboard CSKH.

### 5.2. Quyết định `DA-01..06` và `TD-01`
- **`DA-01`:** Giảm giá ngoài chính sách (`Should`) thay thế chương trình thường, không cộng dồn.
- **`DA-02`:** Nếu nhiều khuyến mãi tự động có lợi ích bằng nhau, xét `priority` tăng dần rồi `policy_code` tăng dần.
- **`DA-03`:** Báo giá (`quote_token`) có hiệu lực mặc định `30 phút`, cấu hình được.
- **`DA-04`:** Tham số retry/lease/reconciliation sử dụng mặc định tại tài liệu TI đã hiệu chỉnh và cấu hình được (thông số kỹ thuật, không phải quy tắc nghiệp vụ bất biến).
- **`DA-05`:** Không tự động hoàn phí vận chuyển chiều đi khi đơn đã giao thành công; ngoại lệ xử lý theo chính sách và thẩm quyền.
- **`DA-06`:** Bảo trì ERPNext khẩn cấp (break-glass) phải kiểm soát giao dịch liên quan, audit và đối soát trước khi mở lại.
- **`TD-01`:** Sử dụng `Property Setter precision=6` cục bộ cho các trường đơn giá liên quan trên `Sales Order Item`/`Delivery Note Item`; giữ `orig_rate` tham chiếu trên `Return DN` (tránh chặn FIFO `417`) và quản lý tiền hoàn thực tế nguyên VND tại CSKH bằng Largest Remainder kèm kiểm chứng tổng tiền thực tế.

---

## 6. Trạng thái Gate 0 và Điều kiện Nghiệm thu Còn lại

- **Kết quả Gate 0:** **`CONDITIONAL GO`** (`10/10` kịch bản `GATE0-01..09` PASS trên môi trường sandbox PoC `erpnext-kiemthu`). Gate 0 chỉ mang giá trị bằng chứng **`PROTOTYPE_VERIFIED_SCOPED` / `PROTOTYPE_PARTIAL_SUPPORT` / `MOCK_INTEGRATION_VERIFIED`**, **không đồng nghĩa nghiệm thu production**.
- **9 nhóm điều kiện nghiệm thu hậu Gate 0 (`PG0-01..09`) bắt buộc hoàn tất ở pha triển khai:**
  1. `PG0-01`: ERPNext Desk UI & Data Import lockdown hoàn chỉnh + quy trình break-glass `DA-06`.
  2. `PG0-02`: Multi-worker background jobs, lease/fencing thực tế và vá `D-02`.
  3. `PG0-03`: Customer 360 merge/undo merge đối với sổ cái lượt dùng voucher.
  4. `PG0-04`: Trích xuất bằng chứng xác nhận `customer_confirmation_event_ref` từ hội thoại đa kênh thật.
  5. `PG0-05`: GHN/GHTK live API, hủy vận đơn live, webhook thật và vá `D-04`.
  6. `PG0-06`: Fuzz/property test >= 100 tổ hợp `TD-01` precision=6 + Largest Remainder nguyên VND.
  7. `PG0-07`: Job đối soát định kỳ voucher (phát hiện lệch bộ đếm không dùng phép clamp).
  8. `PG0-08`: Diễn tập migration/cutover (`TB-04`), restore drill, kiểm chứng 0 đường ghi PG `ton_kho` và vá `D-07`.
  9. `PG0-09`: Hoàn thiện Product-to-RAG auto-indexing (`RB-F03`/`RB-F04`), `WP-CD-01`/`WP-CD-02`, vá `D-03` (PDPL xóa `ho_so_khach`), kiểm thử 6 kịch bản `KH-25` (`OI-04b`) và UAT `BUG-16-01`.

---

## 7. Hệ quả, Đánh đổi và Điều kiện Xem xét lại ADR

### Hệ quả và đánh đổi (Trade-offs)
- **Tích cực:** Giảm mạnh rủi ro viết lại lõi sổ cái kho/đơn; tránh hoàn toàn lỗi đồng thời & giới hạn của `Pricing Rule`/`Coupon Code` native; bảo toàn 1 bề mặt vận hành Dashboard CSKH duy nhất; giữ nguyên kiến trúc Modular Monolith gọn nhẹ phù hợp khóa luận.
- **Đánh đổi:** Cần vận hành 2 CSDL (`PostgreSQL` + `MariaDB`) với kỷ luật Durable Command + Reconciliation thay vì 1 transaction cục bộ; cần duy trì gói Custom Frappe App `cskh_commerce` tương thích khi nâng cấp phiên bản ERPNext; yêu cầu kỷ luật vận hành khóa Desk (`OPS-01`) và quy trình break-glass (`DA-06`).

### Điều kiện xem xét lại ADR
Chỉ mở lại xem xét ADR này khi xảy ra một trong các biến cố sau (bắt buộc lập ADR mới thay thế, không sửa ngầm):
1. Yêu cầu nghiệp vụ mở rộng sang phân hệ kế toán chính thức (`Sales Invoice`, `Payment Entry`, công nợ, hóa đơn điện tử) vượt phạm vi `DO-04`.
2. Yêu cầu bắt buộc triển khai đa nền tảng thương mại (Dual Provider / thay ERPNext bằng nền tảng khác).
3. Bản nâng cấp ERPNext phá vỡ hợp đồng Controlled RPC, `Stock Reservation Entry` hoặc `Property Setter precision=6` mà không có đường vá trong `cskh_commerce`.
4. Yêu cầu mở rộng quy mô đa cửa hàng/multi-tenant vượt giới hạn vận hành của Modular Monolith + 1 site ERPNext.

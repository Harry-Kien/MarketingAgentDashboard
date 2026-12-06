# TI-00 – Tóm tắt Giải pháp Kỹ thuật (TI-01, TI-02, TI-03)

- **Ngày lập:** 05/12/2026 *(hiệu chỉnh `TI-F01..TI-F06`, ghi nhận 10 quyết định nghiệp vụ `OPEN-01..09`, `OPS-01` và cập nhật kết quả thực nghiệm Gate 0 — Đề xuất: **`CONDITIONAL GO`**)*
- **Kiến trúc sơ bộ làm cơ sở thiết kế:** Tận dụng có chọn lọc ERPNext `15.120.0` (Master sản phẩm/giá/tồn/giữ hàng/đơn thương mại/chứng từ xuất–trả) kết hợp Custom Frappe App (`cskh_commerce`, 0 sửa core) và hệ thống CSKH hiện tại (Dashboard quản trị, AI/RAG/Memory, Customer 360, Approvals, RMA, Thanh toán vận hành, GHN/GHTK, Outbox/Reconciliation). Không triển khai Dual Provider.
- **Tài liệu chi tiết & bằng chứng Gate 0 đi kèm:**
  - [TI-01_Pricing_Promotion_Solution.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/TI-01_Pricing_Promotion_Solution.md)
  - [TI-02_Inventory_Order_Return_Solution.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/TI-02_Inventory_Order_Return_Solution.md)
  - [GATE0_Summary.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Summary.md) & [GATE0_Test_Results.json](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Test_Results.json)

---

## 1. Bảng Tổng hợp Giải pháp & Kết luận Khả thi (Sau hiệu chỉnh `TI-F01..TI-F06` & Gate 0)

| Nghiệp vụ | Tận dụng ERPNext | Tự phát triển | Vấn đề còn lại / Trạng thái Gate 0 | Kết luận khả thi |
|---|---|---|---|---|
| **TI-01a. Giá bán gốc & Bảng giá** | `Price List`, `Item Price`, `get_item_details()` lọc theo ngày hiệu lực (`POC-GC-02/12`). | Hook `validate` chặn `price_list_rate < 0`; sửa `agent/erp/erpnext.py::gia()` lọc ngày hiệu lực `Asia/Ho_Chi_Minh`; đóng `valid_upto` 26 dòng `Item Price` lịch sử; re-read/re-hash giá sống trong `confirm_order`. | **`GATE0-06A` & `GATE0-08` PASS** (hook chặn giá âm, đua đổi giá/SKU `12/12` an toàn). Còn đóng `valid_upto` dữ liệu thật. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-01b. Khuyến mãi, Báo giá & Làm tròn VND (`TI-F02`, `TI-F04`)** | Bộ tính toán `Sales Order` (`ignore_pricing_rule = 1`), `Price List` gốc bảo toàn, `Property Setter precision=6` cục bộ cho trường đơn giá `SOI`/`DNI`. | 1 bộ máy duy nhất `CSKH Promotion Policy` (`OPEN-01`: lợi nhất → `priority` → `policy_code ASC`, 1 KM/đơn); VND `Decimal` + `ROUND_HALF_UP` + `Largest Remainder` (`TI-F02`); `quote_snapshots` gắn `quote_message_ref` + `customer_confirmation_event_ref` + khóa `in_flight` (`TI-F04`); 1 công thức COD. | **`GATE0-01`, `02`, `05`, `08` PASS** (`290,000.0` khớp `0đ` SO/SOI/DN, `0` rò rỉ SKU). Cần chốt chấp thuận `Property Setter precision=6` cục bộ & quy tắc trả 1 phần FIFO tại ADR; chưa test webhook Zalo/Meta thật. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-01c. Voucher đồng thời & Giới hạn theo khách** | Transaction ACID MariaDB trong 1 RPC Frappe (`RETEST-04 4.4`). Không dùng `Coupon Code` native làm bộ đếm chính. | `CSKH Coupon Usage` (`cskh_contact_id`), giới hạn `0 = không giới hạn`, khóa cả policy cũ & mới khi đổi voucher, loại trừ chính đơn khi sửa giữ voucher, hoàn lượt bất thường thì rollback/cảnh báo (không dùng `GREATEST`), khóa read-only `used_count` khỏi API sửa policy (`REM-03`). | **`GATE0-01`, `02`, `03`, `08` PASS** (`20/20` tổng lượt, `20/20` mỗi khách, `0` overcommit). Còn kiểm thử merge/unmerge Customer 360 ở pha triển khai. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-02a. Giữ hàng đồng thời & Chống bán vượt tồn** | `Warehouse`, `Bin`, `SLE`, `SRE` (`enable_stock_reservation=1`, `allow_partial_reservation=0`, `allow_negative_stock=0`), `so.submit()` chuẩn. | Thư viện khóa tập trung `stock_locks.py` (`Idempotency` → `Order Lock` → `DN` → `Item/Bin` → `Stock Hold` → `Policy`; MariaDB 10.6 `LOCK IN SHARE MODE`; fresh reload; rollback trước retry `1213/1205`), cắt bỏ đường ghi PG `ton_kho` cũ (`DO-01`). | **`GATE0-06B` & `GATE0-01` PASS** (`0/153` Bin drift; đa SKU ngược `10/10`, tạo Bin `5/5`, deadlock-retry `OK`). Còn kiểm thử tải nhiều worker/pod production. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-02b. Kiểm soát mọi đường ghi kho & thương mại (`TI-F03`, `OPS-01`)** | `Custom DocPerm` của Frappe (`POC-IT-01`) khóa ERPNext Desk với nhân viên vận hành (`OPS-01`), `override_whitelisted_methods`. | **100% đường ghi thương mại/kho đi qua RPC `cskh_commerce`.** Kết hợp kiểm quyền RPC + service identity + `ContextVar` + `Custom DocPerm` + hook phòng thủ đa sự kiện + `override_whitelisted_methods` + job phát hiện lệch `reconcile_bin_vs_sle_sre`. | **`GATE0-06A` & `GATE0-06B` PASS** (`47/47` vector trực tiếp bị chặn trên 3 mức tài khoản; `20/20` đua `Material Issue` `0` dual-commit & `0` `SRE=1/SLE=0`). Chưa test UI trình duyệt Desk & CSV Data Import trực tiếp. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-02c. Kiểm kê thiếu hàng & Khóa bán bền vững (`TI-F06`, `OPEN-04`)** | `Stock Reconciliation` (`SRE=0`), `Stock Entry` bù chênh lệch (`counted >= reserved_stock`), `Batch/SBB` FEFO khi xuất kho nếu làm Should (`OPEN-05`). | `reconcile_stock_controlled` commit bền vững `CSKH Stock Discrepancy Event` + `CSKH Stock Hold` trước khi trả `409`; kiểm tra hold trong cùng khóa `confirm_order`; không tự hủy đơn cũ; chỉ gỡ hold khi khôi phục bất biến. | **`GATE0-09` PASS** (`6/6` ca + `10/10` đua kiểm kê vs chốt đơn). Còn dựng cảnh báo UI Dashboard. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-03a. Xác nhận, Sửa & Hủy đơn (`OPEN-03`, `OPEN-09`)** | `Sales Order` Draft/Submit/Cancel, `update_child_qty_rate` bọc khóa khi đủ tồn, `Cancel & Amend`, `allow_on_submit` Custom Fields giao hàng. | `confirm/amend/cancel_sales_order_atomic`, `CSKH Order Lock` (`active_sales_order` + `current_revision`), `order_erp_revisions` (PG), tách hủy vận đơn khỏi hủy đơn trong `agent/shipping/service.py`. | **`GATE0-02` & `GATE0-03` PASS** (`11/11` & `5/5`; fault injection sau cancel bảo toàn `old_so`; đua hủy vs bàn giao `10/10`). Hủy vận đơn mới test bằng mock. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-03b. Bàn giao toàn bộ & Vận chuyển GHN/GHTK (`OPEN-06`, `OPEN-08`)** | `Delivery Note` (`over_delivery_receipt_allowance=0`, bàn giao 100%, chuyển `SRE -> Delivered`) + 5 Custom Field `custom_shipping_*`. | `deliver_order_atomic`, bảo toàn bằng chứng `handoff_pending_stock_out` khi ERPNext lỗi (chặn hủy/sửa mâu thuẫn), `shipments` 1:N, vá `D-04` GHTK timeout, chốt `OPEN-08` cho AI tạo vận đơn. | **`GATE0-04` PASS** (`6/6` ca). `0` bài test live API/webhook GHN/GHTK thật (thực hiện ở UAT). | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **TI-03c. Đổi trả (RMA) & Hoàn tiền vận hành (`TI-F05`, `OPEN-07`)** | `Delivery Note (is_return=1)` qua `make_sales_return` tách `WH_MAIN`/`WH_DAMAGED`, không mở rộng kế toán (`DO-04`). | Tách 4 trạng thái; `return_goods_atomic` khóa **`Delivery Note` gốc + dòng DN + `tabBin`**; giữ `orig_rate` trên Return DN (FIFO) + hoàn tiền nguyên VND theo phân bổ Largest Remainder (`OPEN-07`) khóa dòng đơn PG chống hoàn trùng/vượt. | **`GATE0-05` PASS** (`4/4` ca sau xử lý `REM-02` FIFO rate cap). Hoàn tiền ngân hàng vẫn xác nhận thủ công theo `DO-04`. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |
| **Giao dịch liên hệ thống PG ↔ MariaDB (`TI-F01`)** | `CSKH Idempotency Key` + `CSKH Order Lock` tại MariaDB (xử lý 2 request đồng thời trước khi dòng tồn tại + server `SHA-256`). | `commerce_commands` (PG) lưu đầy đủ `canonical_payload`, trạng thái `dispatched/in_flight/unknown_timeout/pending_reconcile/succeeded/rejected/manual_required`, claim/lease worker, **`NOT_FOUND` không suy thành rollback**, retry giữ nguyên key + payload. | **`GATE0-07` PASS** (`9/9` ca PG + MariaDB + DropResponseProxy + in-flight `NOT_FOUND`). Chưa test SIGKILL đa pod FastAPI thật. | `FEASIBLE_VERIFIED_WITH_CONDITIONS` |

---

## 2. Mức Bằng chứng & Phạm vi Kiểm chứng

- **`GATE0_VERIFIED` (thực nghiệm trên `erpnext-kiemthu:8081` + PostgreSQL `kiemthu:5433`, 05/12/2026):** Toàn bộ **9 bộ kịch bản `GATE0-01`..`GATE0-09` (`10/10` đơn vị kiểm thử PASS)** với nguyên mẫu `gate0_commerce` (0 sửa core ERPNext/Frappe, `0/153` sai lệch Bin/SLE/SRE, `132` dữ liệu PoC cũ nguyên vẹn). Kết luận tổng thể: **`CONDITIONAL GO`** (xem [GATE0_Summary.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Summary.md)).
- **`POC_VERIFIED` (từ SA-01.8 trên `erpnext-kiemthu:8081`):** `RETEST-01..07`, `POC-TK-08/09/10/11`, `POC-DH-03/04/05/06`, `POC-IT-01/02`.
- **`CODE_VERIFIED` (đọc trực tiếp kho CSKH & lõi ERPNext):** `agent/erp/erpnext.py`, `agent/core/thao_tac_don.py`, `agent/shipping/service.py`, `agent/shipping/ghtk.py`, `agent/omnichannel/outbox.py`, `agent/core/du_lieu_ca_nhan.py`, `agent/core/ho_so_khach.py`, `agent/api/contacts.py`, `taxes_and_totals.py`, `sales_and_purchase_return.py`.
- **Chưa kiểm chứng trong Gate 0 (chuyển sang pha Triển khai & UAT):** Trình duyệt ERPNext Desk UI thực tế, CSV Data Import trực tiếp, tải cực đại nhiều pod/worker (SIGKILL), API/webhook GHN/GHTK thật, webhook Zalo/Meta thật cho `customer_confirmation_event_ref`, và merge/unmerge Customer 360 trên lượt voucher.

---

## 3. Quyết định Nghiệp vụ Đã Phê duyệt & Giả định Thiết kế Còn lại

### 3.1. 10 Quyết định Nghiệp vụ Đã Phê duyệt (Khóa làm chuẩn thiết kế)

| Mã | Quyết định đã chốt bởi Chủ dự án |
|---|---|
| **`OPEN-01`** | Nhiều KM tự động cùng hợp lệ → chọn lợi ích cao nhất cho khách (`max_benefit`), bằng nhau xét `priority` và tiêu chí phân xử cuối xác định; tối đa **1 chương trình/đơn**. |
| **`OPEN-02`** | Làm tròn số nguyên VND theo `ROUND_HALF_UP`; khớp tuyệt đối `0đ` giữa ERPNext, CSKH, snapshot báo giá và COD. |
| **`OPEN-03`** | Cho phép đổi voucher sau khi xác nhận đơn nhưng trước bàn giao (kiểm tra lại điều kiện, xử lý vận đơn active và xác nhận lại với khách). |
| **`OPEN-04`** | Kiểm kê `counted_qty < reserved_stock` → tạm khóa bán bền vững SKU/kho, cảnh báo Dashboard, xử lý các đơn liên quan trước khi điều chỉnh kho (không tự hủy đơn). |
| **`OPEN-05`** | Chưa giữ hàng theo lô lúc xác nhận đơn; áp FEFO khi xuất kho nếu triển khai phạm vi Should về lô/HSD. |
| **`OPEN-06`** | Chỉ hỗ trợ bàn giao toàn bộ đơn; không triển khai bàn giao một phần. |
| **`OPEN-07`** | Hoàn tiền trả một phần theo giá thực tế sau phân bổ khuyến mãi của phần hàng trả; không tự động thu hồi ưu đãi phần giữ lại. |
| **`OPEN-08`** | AI chỉ tạo vận đơn sau khi đơn đã xác nhận, giữ đủ 100% hàng và vượt qua kiểm tra quyền. |
| **`OPEN-09`** | Sau bàn giao không sửa trực tiếp mặt hàng/SL hay hủy đơn thương mại; chuyển sang đổi trả hoặc hỗ trợ vận chuyển. |
| **`OPS-01`** | Khóa quyền ghi nghiệp vụ vận hành trực tiếp trên ERPNext Desk; nhân viên thao tác qua Dashboard CSKH. |

### 3.2. Giả định Thiết kế Chưa Xác nhận Riêng (Ghi rõ để rà soát tại ADR)

1. **Giảm giá ngoài chính sách (`GC-20/21` Should):** Giả định **thay thế** chương trình khuyến mãi thường để giữ nguyên tắc 1 ưu đãi/đơn (không cộng dồn mặc định).
2. **Tiêu chí tie-break cuối cùng cho `OPEN-01`:** `policy_code ASC` (khi bằng cả số tiền giảm và `priority`).
3. **Thời hạn `quote_token`:** Giả định mặc định `30 phút` (cấu hình được).
4. **Ngưỡng retry & lease:** Giả định retry deadlock MariaDB tối đa `2` lần (`50–150 ms` jitter); worker lease `60s`; retry đối soát tối đa `5` lần trước khi chuyển `manual_required`.
5. **Chính sách hoàn phí vận chuyển khi trả hàng:** Giả định không tự hoàn phí vận chuyển chiều đi với đơn đã giao thành công (nhân viên có thể quyết định ngoại lệ kèm lý do).
6. **Quy trình `Administrator / break-glass`:** Giả định tạm dừng giao dịch SKU/kho liên quan, ghi nhật ký audit và chạy `reconcile_bin_vs_sle_sre` trước khi mở lại.

---

## 4. Tóm tắt Công việc Mới, Thành phần Cần Sửa & Điều chỉnh WP từ SA-03.5

### 4.1. Công việc phát triển mới trọng tâm (`PROPOSED_NEW_COMPONENT`)
- **Custom Frappe App `cskh_commerce` (đóng gói Docker image, 0 sửa core):**
  - 6 Custom DocType: `CSKH Promotion Policy` (+ 2 child target tables), `CSKH Coupon Usage`, `CSKH Idempotency Key`, `CSKH Order Lock`, `CSKH Stock Discrepancy Event`, `CSKH Stock Hold`.
  - Fixtures Custom Fields (`Item` tư vấn, `Customer.custom_cskh_contact_id UNIQUE`, `Sales Order` & `Sales Order Item` promo/shipping/receiver `allow_on_submit=1`, `Sales Order.custom_cskh_order_id`, `Sales Order`/`Delivery Note`/`Stock Entry.custom_idempotency_key`).
  - Core modules: `stock_locks.py` (thư viện khóa toàn cục), `hooks.py` (hook phòng thủ đa sự kiện chặn đường ghi ngoài RPC + `Item Price >= 0`), `idempotency.py` (server `SHA-256` + xử lý 2 request đồng thời + `409`), `api/pricing.py` (`quote_order` VND `Decimal`/`Largest Remainder`), `api/orders.py` (`confirm`, `amend`, `cancel`), `api/inventory.py` (`deliver`, `return_goods`, `post_stock_entry`, `reconcile_stock_controlled`, `release_stock_hold_controlled`, `reconcile_bin_vs_sle_sre`), `api/customers.py` (`ensure_customer`).
- **CSKH PostgreSQL & FastAPI:**
  - Migration mới: `commerce_commands`, `order_erp_revisions`, `quote_snapshots`, `contact_erp_links` (1:N), `domain_outbox`, `shipments` (1:N) + `shipping_webhook_events`, `return_requests`/`return_items`, `payment_transactions`, `contact_addresses`, `discount_override_approvals` (Should).
  - Dịch vụ điều phối 5 hợp đồng đề xuất (`confirm_order`, `amend_order`, `cancel_order`, `record_handoff`, `record_inspected_return`), Reconciliation Worker (`pending_reconcile` & `handoff_pending_stock_out`) và `erp_item_drift_reconciler`.
  - 5 module UI Dashboard mới (`05d-doi-tra.js`, `05e-san-pham.js`, `05f-gia-ban.js`, `05g-khuyen-mai.js`, `05h-van-don.js`).

### 4.2. Thành phần hiện có cần sửa
- **Vá 4 lỗi nền tảng độc lập (`WP-CM-01a/01b`):** `agent/omnichannel/outbox.py:305-351` & `outbox_worker.py:56-87` (`D-02`), `agent/core/du_lieu_ca_nhan.py:553-624` & `ho_so_khach.py` (`D-03`), `agent/shipping/ghtk.py:255-286` (`D-04`), `agent/api/contacts.py:1179-1363,1826-1863` (`D-07`).
- **Tích hợp ERP & Đơn/Kho/Vận chuyển:** `agent/erp/erpnext.py` (lọc hiệu lực `Item Price`, đọc `reserved_stock`, gọi RPC `cskh_commerce`, SBB v15), `agent/erp/cong.py` (bỏ cache 900s khi chốt đơn), `agent/erp/day_don.py` & `vong_dong_bo.py` (thay bằng Durable Command + Reconciliation), `agent/core/thao_tac_don.py` & `agent/api/don_kho.py` (ngừng ghi PG `ton_kho`), `agent/shipping/service.py:1303-1312` (gỡ tự hủy đơn/trả kho khi hủy vận đơn), `agent/core/tools.py` (dùng `quote_token` thay boolean LLM trần) & `agent/core/agent.py` (chặn AI hứa miệng giảm giá).

### 4.3. Các Work Package SA-03.5 cần hiệu chỉnh khi chuyển sang lập kế hoạch triển khai
- **Bỏ khỏi phạm vi triển khai (do không làm Internal-only và không làm Dual Provider):** Toàn bộ `PROVIDER_INTERNAL` (`WP-PI-01..08`), `A_ONLY` (`WP-A-01..02`) và `C_ONLY` (`WP-C-01a..05`).
- **Hiệu chỉnh nội dung kỹ thuật trên 6 WP giữ lại từ [SA-03.5_Work_Packages_Revised.json](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/architecture-impact/SA-03.5_Work_Packages_Revised.json):**
  1. **`WP-PE-02` & `WP-PE-05`:** Hợp nhất mô hình khuyến mãi sang Custom DocType `CSKH Promotion Policy` + `CSKH Coupon Usage` (bỏ phụ thuộc `Pricing Rule` & `Coupon Code` native để tránh dual-engine), bổ sung phân bổ chiết khấu cấp dòng (`KM-03`) vs cấp đơn (`KM-04`) và tách phí ship (`KM-05`).
  2. **`WP-PE-04a`:** Chuyển sang mô hình **100% đường ghi thương mại/kho đi qua RPC `cskh_commerce`** (`TI-F03`); hook `doc_events` đóng vai trò phòng thủ từ chối đường ghi ngoài RPC thay vì khóa muộn `before_submit`; kiểm chứng đầu tiên ở **`GATE0-06`**.
  3. **`WP-PE-04b`:** Bổ sung lưu bền vững `CSKH Stock Discrepancy Event` + `CSKH Stock Hold` khi `counted_qty < reserved_stock` (`OPEN-04` / `TI-F06`) và kiểm tra hold trong cùng ranh giới khóa `confirm_order`.
  4. **`WP-PE-03`:** Bổ sung rõ 3 nhánh `amend_sales_order_atomic`, `CSKH Order Lock` (`active_sales_order` + `current_revision`), khóa `Delivery Note` gốc khi trả hàng nhiều kho (`TI-F05`) và lưu `CSKH Idempotency Key` trong cùng MariaDB TX.
  5. **`WP-PE-07a` & `WP-CM-03`:** Chuẩn hóa `commerce_commands` (lưu `canonical_payload` + lease + không xem `NOT_FOUND` là rollback theo `TI-F01`), `order_erp_revisions` và `quote_snapshots` (gắn bằng chứng xác nhận khách theo `TI-F04`).
  6. **Chèn mốc `Gate 0` (chạy `GATE0-01..09` trên `erpnext-kiemthu:8081` + `kiemthu:5433`)** để xác minh toàn bộ bất biến cốt lõi trước khi khóa ADR và kế hoạch triển khai.

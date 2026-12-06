# KN-05.2 – Tóm tắt Kết quả Kiểm chứng Gate 0

- **Ngày thực thi:** 05/12/2026 | **Đề xuất kiến trúc:** **`CONDITIONAL GO`** (0 lỗi NO-GO; đủ căn cứ chuyển sang ADR & TO-BE sau khi chốt các điểm xác nhận bên dưới; không đồng nghĩa nghiệm thu production).
- **Chi tiết JSON & log thô:** [GATE0_Test_Results.json](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Test_Results.json)

## 1. Môi trường Thực thi Cô lập
- **ERPNext sandbox:** Project `erpnext-kiemthu`, `http://127.0.0.1:8081`, site `poc.kiemthu.local`, DB `_ae2fa0072ef05831`, company `POC Cosmetics Co`, ERPNext `15.120.0`, Frappe `15.118.0`, MariaDB `10.6.28`. Toàn bộ `132` SKU `POC-*` bảo toàn; `nexterp:8080` và `marketing_agent` không bị đụng tới.
- **PostgreSQL harness:** DB kiểm thử `kiemthu@127.0.0.1:5433` (PostgreSQL `16.15`, schema tạm `gate0_harness` đã dọn sạch sau kiểm chứng). Không sửa core ERPNext/Frappe, không sửa code production CSKH, không gọi LLM hay API GHN/GHTK thật.

## 2. Phương án Prototype & Ánh xạ sang `cskh_commerce`
- Dựng Custom Frappe App độc lập **`gate0_commerce`** (chỉ cài trên sandbox `erpnext-kiemthu`, giữ nguyên `poc_tx_ext`), ánh xạ 1-1 sang kiến trúc mục tiêu **`cskh_commerce`**:
  - `locks.py` → `stock_locks.py` (thứ tự khóa toàn cục: `Idempotency Key` → `Order Lock` → `DN/DN Items` → `Item/Bin` → `Stock Hold` → `Policy`; MariaDB 10.6 `LOCK IN SHARE MODE`; rollback đầy đủ trước retry `1213/1205`).
  - `hooks.py` & `guards.py` → `hooks.py` (Custom DocPerm + RPC identity + `ContextVar` không giả mạo + hook đa sự kiện `before_insert/validate/before_submit/before_cancel/update_after_submit` + `override_whitelisted_methods` + chặn `Item Price < 0`).
  - `pricing.py` & `api.py` → `api/{pricing,orders,inventory}.py` (1 Promotion Engine `OPEN-01`, `Decimal`/`ROUND_HALF_UP`/`Largest Remainder`, `Property Setter` `precision=6` chỉ cho trường đơn giá `SOI`/`DNI`, 6 bảng InnoDB tương ứng 6 Custom DocType).

## 3. Kết quả Thực nghiệm `GATE0-01`..`GATE0-09` (10/10 đơn vị PASS)

| Kịch bản | Kết quả | Bằng chứng DB trọng yếu (trích từ `GATE0_Test_Results.json`) |
|---|---|---|
| **`GATE0-06A`** *(Ưu tiên #1)* | **PASS** | Chặn **`47/47`** đường ghi ngoài RPC trên 3 tài khoản (`gate0-staff`, `gate0-service`, `poc-api-bot` full role); `0` biến đổi dữ liệu. |
| **`GATE0-06B`** *(Ưu tiên #1)* | **PASS** | `20/20` vòng đua `confirm` vs `Material Issue` (`8` confirm / `12` issue thắng, `0` dual-commit, `0` `SRE=1/SLE=0`, `0` lệch Bin); đa SKU ngược `10/10`, tạo Bin `5/5`, deadlock rollback-retry `OK`, `Material Receipt` `10/10`, `Stock Recon` `10/10`. |
| **`GATE0-01` + `TI-F02`** | **PASS** | `100k×3 - 10k` khớp **`290,000.0`** trên SO/SOI/DN (`0đ` drift, `0` rò rỉ SKU không đủ ĐK); Largest Remainder `291,429+48,571=340,000`; đua tổng lượt `20/20`, lượt/khách `20/20`, tồn=1 `20/20` (`0` overcommit); 2 key cùng `cskh_order_id` chỉ tạo `1` SO. |
| **`GATE0-02`** | **PASS** | `11/11` ca: tăng/giảm/thêm/bỏ SKU, vượt tồn rollback giữ SO cũ, rớt `min_amt` `409`, giữ voucher cũ không đếm trùng (`used=1`), **fault injection sau cancel bảo toàn `old_so docstatus=1` & `SRE=3`**, đổi voucher `VC1→VC2` (`OPEN-03`), chặn stale revision & sau bàn giao (`OPEN-09`). |
| **`GATE0-03`** | **PASS** | `5/5` ca: giải phóng SRE, hoàn voucher đúng `1` lần (lặp tuần tự/đồng thời/khác key), đua hủy vs bàn giao `10/10` (`6` hủy / `4` bàn giao), chặn hủy sau bàn giao, hủy vận đơn mock giữ nguyên SRE & voucher. |
| **`GATE0-04`** | **PASS** | `6/6` ca: confirm/vận đơn không trừ `actual_qty`, chặn partial shipment (`OPEN-06`), bàn giao trùng key/khác key chỉ `1` DN, khác payload `409`, lỗi ERPNext 503 bảo toàn `handoff_pending_stock_out` rồi đối soát thành công. |
| **`GATE0-05`** | **PASS*** | `4/4` ca (sau sửa `REM-02`): 1 request gồm 1 tốt (`WH_MAIN`) + 1 hỏng (`WH_DAMAGED`), 2 key đua 2 kho không vượt lượng giao, trả 1 phần khớp `96,667 + 193,333 = 290,000đ` (`OPEN-07`), hoàn tiền PG idempotent & chặn vượt thực thu. |
| **`GATE0-07`** | **PASS** | `9/9` ca PG+MariaDB: `DropResponseProxy` sau 200 OK khôi phục `1` SO; **in-flight `NOT_FOUND` không suy thành rollback**, retry cùng key nhận `idempotent_replay=True` (`1` SO); crash sau dispatch/commit khôi phục từ `canonical_payload`; lease 2 worker loại trừ nhau; `409` mismatch; stale revision; `manual_required`. |
| **`GATE0-08`** | **PASS*** | `4/4` nhóm `TI-F04`: chặn AI boolean trần, chưa xác nhận, hết hạn, sai khách/hội thoại, sửa payload, 2 command đua 1 token, tái dùng override approval; đua đổi giá `6/6`, khóa SKU `6/6`, sửa policy `6/6` (sau sửa `REM-03`). |
| **`GATE0-09`** | **PASS** | `6/6` ca `TI-F06`/`OPEN-04`: `counted < reserved` commit bền vững `Stock Discrepancy Event` + `Stock Hold` dù trả `409`; chặn đơn mới & AI; đua kiểm kê vs chốt đơn `10/10`; không tự hủy đơn cũ; chặn gỡ hold sớm cho đến khi xử lý đơn & điều chỉnh khớp tồn. |

- **Quét toàn vẹn cuối kỳ (`reconcile_bin_vs_sle_sre`):** `153/153` Bin `GATE0-` có **`0` sai lệch** so với SLE/SRE (`190` SO, `421` Idempotency Keys, `11` Hold/Events). *(\*Các lỗi phát hiện trước khi sửa — MariaDB `FOR SHARE`, quy tắc đơn giá trả FIFO `sales_and_purchase_return.py:142-152`, và ghi đè `used_count` khi sửa policy — đã ghi rõ trước/sau trong `GATE0_Test_Results.json`.)*

## 4. Phần ERPNext Tận dụng được vs Phải Phát triển Bổ sung
- **Tận dụng ERPNext `15.120.0`:** `Item`, `Item Price`, `Price List`, `Warehouse` (`WH_MAIN`/`WH_DAMAGED`), `Bin`, `SLE`, `SRE` (`enable_stock_reservation=1`, `allow_partial_reservation=0`, `allow_negative_stock=0`), `Sales Order` + `update_child_qty_rate` (khi bọc khóa), `Delivery Note` (`over_delivery_receipt_allowance=0`), `Return Delivery Note`, `Stock Entry`, `Stock Reconciliation` (khi `SRE=0`), `Custom DocPerm`, `Property Setter`, MariaDB ACID transaction.
- **Phát triển bổ sung:** Custom App `cskh_commerce` (6 Custom DocType, thư viện khóa toàn cục, hook phòng thủ đa sự kiện + `override_whitelisted_methods`, Promotion Engine duy nhất + Largest Remainder VND, 7 RPC nguyên tử, kiểm kê hold bền vững, job đối soát) + tầng CSKH PG/FastAPI (`commerce_commands`, `order_erp_revisions`, `quote_snapshots`, `discount_override_approvals`, `return_requests`, `payment_transactions`, `shipments` 1:N, Reconciliation Worker, Dashboard UI).

## 5. Vấn đề Chưa Giải quyết, Blocker ADR & Điều kiện `CONDITIONAL GO`
- **Không có technical blocker gây `NO-GO`.**
- **Điều kiện cần chốt khi khóa ADR (2 điểm):**
  1. Phê duyệt chính thức 6 **Giả định thiết kế** (override giảm giá thay KM thường / 1 ưu đãi mỗi đơn; tie-break `policy_code ASC`; TTL `quote_token` 30 phút; ngưỡng retry/lease/reconcile; chính sách hoàn phí ship; quy trình `Administrator/break-glass`).
  2. Chấp thuận đánh đổi kỹ thuật **`TI-F02`** đã chứng minh trên ERPNext `15.120.0`: đặt `Property Setter precision=6` cục bộ cho trường đơn giá `SOI`/`DNI` (không đổi precision toàn hệ thống; bảo đảm `0đ` sai lệch cho `1 <= qty <= 9,999`) và khi trả 1 phần FIFO giữ `orig_rate` trên `Return DN` (tránh chặn `417` tại `sales_and_purchase_return.py:142-152`) trong khi PG `payment_transactions` chịu trách nhiệm hoàn tiền nguyên VND bằng Largest Remainder.
- **Điều kiện hoàn thiện trong pha Triển khai & UAT (không chặn ADR):**
  1. Khóa read-only trường `used_count` khỏi mọi API sửa `CSKH Promotion Policy` (bài học `REM-03`).
  2. Kiểm thử trực tiếp UI trình duyệt ERPNext Desk Lockdown, CSV Data Import và tải nhiều pod/worker song song (SIGKILL recovery & concurrency tải cao).
  3. UAT live với API/webhook GHN/GHTK thật, trích xuất `customer_confirmation_event_ref` từ webhook Zalo/Meta thật, kiểm thử merge/undo-merge Customer 360 trên lượt voucher (Bất biến #7) và UI cảnh báo `CSKH Stock Hold`.

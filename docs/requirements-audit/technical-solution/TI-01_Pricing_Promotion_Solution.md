# TI-01 – Giải pháp Kỹ thuật: Giá bán, Khuyến mãi và Voucher

- **Ngày thiết kế:** 05/12/2026 *(Hiệu chỉnh TI-F02, TI-F04 & quyết định chủ dự án đã chốt: `OPEN-01, 02, 03, 07`, `OPS-01`)*
- **Kiến trúc tham chiếu đã thống nhất:** Tận dụng có chọn lọc ERPNext `15.120.0` (Frappe `15.118.0`, MariaDB `10.6.28`) kết hợp Custom Frappe App (`cskh_commerce`, không sửa core) và hệ thống CSKH hiện tại (FastAPI + PostgreSQL + Dashboard CSKH). Không triển khai Dual Provider.
- **Quyết định nghiệp vụ đã phê duyệt áp dụng cho TI-01:** `OPEN-01` (nhiều KM tự động → chọn lợi ích cao nhất cho khách, bằng nhau xét `priority`, cuối cùng tie-break xác định; 1 chương trình/đơn), `OPEN-02` (làm tròn nguyên VND theo `ROUND_HALF_UP`, khớp tuyệt đối ERPNext/CSKH/báo giá/COD), `OPEN-03` (cho đổi voucher sau xác nhận nhưng trước bàn giao, có re-validate & xác nhận lại khách), `OPEN-07` (hoàn tiền trả một phần theo giá thực sau phân bổ KM của sản phẩm được trả, không thu hồi ưu đãi phần giữ lại).
- **Giả định thiết kế *(chưa phê duyệt riêng bởi chủ dự án)*:** (1) Giảm giá ngoài chính sách (`GC-20/21` Should) thay thế chương trình thường — giữ nguyên quy tắc 1 ưu đãi/đơn, không cộng dồn; (2) tiêu chí tie-break cuối sau lợi ích và `priority` là `policy_code` tăng dần; (3) thời hạn `quote_token` mặc định `30` phút (cấu hình được); (4) chính sách hoàn phí vận chuyển mặc định không hoàn khi đơn đã giao thành công.
- **Căn cứ đối chiếu:** [RB-KN05.2-001](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/RB-KN05.2-001_Business_Requirements_Baseline_v1.0.md) (§2.2, §3.2), [SA-01](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/SA-01_ERPNext_Environment_Verification.md) (§4.2–4.3), [SA-01.8 PoC Review](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.8_ERPNext_PoC_Review.md) (`RETEST-01 1F1`, `RETEST-05`, `RETEST-06`), [poc_tx_ext_api.py](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/retests/poc_tx_ext_api.py), [agent/erp/erpnext.py](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/agent/erp/erpnext.py#L277-L298), [agent/core/tools.py](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/agent/core/tools.py#L1354-L1602).

---

## 1. Phân định Tận dụng ERPNext vs Tự phát triển (Nguyên tắc Một Bộ máy Duy nhất)

### 1.1. Đánh giá từng thành phần ERPNext dựa trên bằng chứng `SA-01.8`

| Thành phần ERPNext | Bằng chứng hiện có | Quyết định sử dụng trong TI-01 | Lý do kỹ thuật |
|---|---|---|---|
| **`Price List` & `Item Price`** | `POC_VERIFIED` (`POC-GC-01/02/12`); `CODE_VERIFIED` (`SA-01.0 §4.2`: 26 dòng `Item Price` có `valid_from` khác nhau `2026-08-30` vs `2026-09-02`). | **TẬN DỤNG LÀM SoR GIÁ GỐC** + bổ sung validation chặn giá âm (`price_list_rate >= 0`) và sửa adapter lọc ngày hiệu lực. | `Item Price` theo bảng giá & ngày hiệu lực đã chạy ổn định (`get_item_details`); không bị thay đổi khi áp khuyến mãi đơn hàng. |
| **`calculate_taxes_and_totals()`** & **`set_missing_values()`** | `POC_VERIFIED` (`RETEST-06` `6.1`–`6.4`, `poc_tx_ext_api.py:204-212`). | **TẬN DỤNG** (cả in-memory cho báo giá lẫn lúc lưu `Sales Order`). | Khởi tạo `Sales Order` trong bộ nhớ tính đúng đơn giá, dòng hàng, phân bổ `distributed_discount_amount`, thuế và tổng cuối với `0` bản ghi DB. |
| **`ignore_pricing_rule = 1`** | `POC_VERIFIED` (`RETEST-06` `6.3` in-memory & `6.4` lưu DB thật). | **BẬT CỨNG `= 1`** trên mọi báo giá & `Sales Order` đi qua `cskh_commerce`. | Chặn hoàn toàn việc ERPNext tự cộng dồn Item `Pricing Rule` + Transaction `Pricing Rule` (`POC-GC-06`), bảo đảm **chỉ có 1 bộ máy duy nhất quyết định khuyến mãi**. |
| **`Pricing Rule` (chuẩn ERPNext)** | `POC_VERIFIED` (`POC-GC-05/06`, `RETEST-01 1F1`, `SA-01.8 §2.6`). | **KHÔNG DÙNG LÀM ENGINE TỰ ĐỘNG** cho khuyến mãi CSKH. | Thiếu trần giảm tối đa, tự cộng dồn Item+Transaction, chỉ có `Date` (không có giờ/phút `KM-09`), `update_child_qty_rate` không re-evaluate `min_amt`, và chặn xóa SKU chưa từng giao dịch (`RETEST-07`). |
| **`Coupon Code` (chuẩn ERPNext)** | `POC_VERIFIED` (`RETEST-05`: `0/80` overcommit tổng lượt, `50–80%` `TimestampMismatchError` nếu không khóa/retry, thiếu giới hạn/khách `5C2`). | **KHÔNG DÙNG BẢNG NATIVE LÀM BỘ ĐẾM CHÍNH** (chuyển hợp nhất vào `CSKH Promotion Policy` + `CSKH Coupon Usage`). | Gộp tổng lượt + lượt mỗi khách + khóa `SELECT ... FOR UPDATE` vào cùng 1 bộ Custom DocType trong `cskh_commerce` loại bỏ cả `TimestampMismatchError` lẫn phân mảnh dữ liệu giữa `Coupon Code` native và bảng usage tùy biến. |
| **`discount_amount` cấp đơn & cấp dòng** | `POC_VERIFIED` (`RETEST-06 6.3/6.4`) + `CODE_VERIFIED` (`SA-01.0 §4.3`: `Sales Order Item` có `price_list_rate`, `discount_amount`, `distributed_discount_amount`, `rate`, `net_rate`). | **TẬN DỤNG CẢ HAI CẤP** tùy phạm vi khuyến mãi (chi tiết tại Mục 2). | Không mặc định `discount_amount` cấp đơn cho mọi loại khuyến mãi vì sẽ phân bổ sai vào SKU không đủ điều kiện khi trả hàng một phần. |

### 1.2. Vì sao đặt Promotion Policy & Coupon Usage Ledger trong Custom Frappe App (MariaDB) thay vì PostgreSQL?

- **Tính nguyên tử trong 1 DB transaction (quyết định kiến trúc cốt lõi):** Trong luồng `confirm_order()`, `amend_order()` và `cancel_order()`, việc kiểm tra điều kiện khuyến mãi, khóa `SELECT ... FOR UPDATE` trên giới hạn tổng lượt & lượt mỗi khách (`cskh_contact_id`), ghi/hoàn bút toán `CSKH Coupon Usage`, giữ 100% `Stock Reservation Entry` và `Submit`/`Cancel` `Sales Order` diễn ra trong **cùng 1 MariaDB transaction duy nhất**.
- Nếu đặt Promotion/Voucher Engine ở PostgreSQL trong khi `Sales Order` và tồn kho nằm ở MariaDB, hệ thống sẽ bị tách làm 2 giao dịch không có 2PC: lỗi sau khi trừ lượt voucher ở PG nhưng `Sales Order` thiếu hàng ở MariaDB (hoặc timeout khi hủy đơn) sẽ buộc phải xây thêm saga hoàn bù phức tạp cho voucher.
- **Một nguồn quyết định duy nhất (chấm dứt dual-engine):** `cskh_commerce.pricing` (chạy trên ERPNext/MariaDB) là **nơi duy nhất** tính khuyến mãi và quản lý lượt sử dụng. FastAPI CSKH và AI Agent **không bao giờ tự tính lại số tiền giảm** — chỉ gọi API báo giá/xác nhận của `cskh_commerce` và lưu snapshot kết quả để đối chiếu/hiển thị trên Dashboard.

---

## 2. Cơ chế Truyền Kết quả Khuyến mãi vào `Sales Order` (Không sửa Giá gốc & Phân bổ Chuẩn)

### 2.1. Quy tắc bất biến đối với giá gốc (`BR-GC-01`, `BR-GC-02`)

1. `Item Price` là nguồn duy nhất cho `price_list_rate`. Áp khuyến mãi cho một đơn hàng **tuyệt đối không sửa `Item Price`**.
2. Trên mọi `Sales Order Item`, luôn nạp `price_list_rate` hiện hành từ `Item Price` (lọc `valid_from <= today_vn` và `(valid_upto IS NULL OR valid_upto >= today_vn)` theo múi giờ `Asia/Ho_Chi_Minh`, `ORDER BY valid_from DESC LIMIT 1`).
3. Luôn đặt `Sales Order.ignore_pricing_rule = 1` trước khi gọi `calculate_taxes_and_totals()`.

### 2.2. Ma trận ánh xạ từng loại khuyến mãi vào `Sales Order` (Hiệu chỉnh `TI-F02`: Làm tròn VND, Phân bổ & Tách phí ship)

> **Hiệu chỉnh `TI-F02` (Loại bỏ công thức chia `line_discount / qty` gây lệch 1đ):** Mọi logic tiền tệ sử dụng **`Decimal` / số nguyên VND** với **`ROUND_HALF_UP`** (`OPEN-02`). Không dùng phép chia làm tròn đơn giá `item.discount_amount = line_discount / qty` khi `line_discount % qty != 0` (ví dụ `100,000 × 3`, giảm `10,000đ` → tổng đúng `290,000đ`, chia làm tròn `3,333đ/sp` sẽ thành `290,001đ`!). Không chỉ ghi số đúng vào Custom Field khi tổng chứng từ chuẩn sai, không mặc định `disable_rounded_total = 1` tự giải quyết sai lệch, không tách dòng hàng và không đổi precision toàn hệ thống nếu chưa đánh giá tác động.

| Loại khuyến mãi | Cách truyền vào `Sales Order` (`ignore_pricing_rule = 1`) | Xử lý Phân bổ dòng & Trả hàng một phần (`OPEN-07`) | Xử lý Làm tròn VND & Phần dư (`TI-F02`) |
|---|---|---|---|
| **KM cấp sản phẩm / danh mục (`KM-03`: % hoặc cố định, có/không có trần)** | **Đã kiểm chứng thực nghiệm Gate 0 (`GATE0-01` & `GATE0-02`):** Tính số tiền giảm nguyên VND trên tập dòng đủ điều kiện (áp trần `max_discount_amount`, phân bổ **Largest Remainder** chỉ vào các dòng đủ điều kiện — SKU không đủ điều kiện nhận đúng `0đ`). Đặt **`Property Setter precision = 6` cục bộ** chỉ cho các trường đơn giá (`rate`, `base_rate`, `net_rate`, `base_net_rate`, `discount_amount`) của `Sales Order Item` & `Delivery Note Item` (cột MariaDB sẵn là `decimal(21,9)`, **không đổi precision toàn hệ thống**), ghi `item.rate = round(net_line_vnd / qty, 6)`, `item.discount_amount = price_list_rate - item.rate`, giữ `so.discount_amount = 0` và `disable_rounded_total = 1`. | SKU **không thuộc chương trình** có `discount_amount = 0` và `net_amount = price_list_rate * qty` tuyệt đối (0 rò rỉ chiết khấu). Khi **trả một phần trên FIFO** (`GATE0-05`, `OPEN-07`), do lõi ERPNext `sales_and_purchase_return.py:142-152` chặn `Return DN rate > orig DN rate`, `Return Delivery Note` giữ nguyên `orig_rate` (`96,666.666667` → tổng các đợt trả vẫn khớp `-290,000.00` tuyệt đối), còn tiền hoàn nguyên VND do CSKH PG `payment_transactions` tính bằng Largest Remainder (`96,667 + 193,333 = 290,000đ`). | Đã chứng minh thực nghiệm trên ERPNext `15.120.0`: `100,000 × 3`, giảm `10,000` cho **`so.grand_total = 290,000.0`, `soi.net_amount = 290,000.0`, `dn.grand_total = 290,000.0` (sai lệch `0đ`)**; bảo đảm toán học `0đ` cho mọi `1 <= qty <= 9,999` và chặn cứng fail-closed trước commit nếu lệch `> 0`. |
| **KM cấp giá trị đơn hàng (`KM-04`: % hoặc cố định toàn đơn, có/không có trần)** | **Đã kiểm chứng thực nghiệm Gate 0 (`GATE0-01`):** Tính tổng giảm `D_order` nguyên VND, phân bổ về từng dòng bằng **Largest Remainder** (`SUM(line_discount_vnd) == D_order`), rồi truyền vào `Sales Order Item` bằng cùng cơ chế `rate` 6dp ở trên (`so.discount_amount = 0`, `disable_rounded_total = 1`) — tránh việc `apply_discount_amount` chuẩn ERPNext tạo `net_amount` có phần lẻ `.57`/`.43` trên từng dòng hàng! | Từng dòng `Sales Order Item` có `net_amount` là **số nguyên VND chính xác** (ví dụ `10,000` trên `300k + 50k` → `291,429` và `48,571`, tổng `340,000.0` khớp cả SO & DN), làm căn cứ hoàn tiền trả 1 phần chuẩn xác theo `OPEN-07`. | `SUM(line_discount_vnd) == D_order` tuyệt đối bằng số nguyên VND; `so.grand_total == dn.grand_total == subtotal - D_order` (`0đ` lệch). |
| **Miễn / Giảm phí vận chuyển (`KM-05`, Should)** | **Tách hoàn toàn khỏi chiết khấu tiền hàng!** `Sales Order` chỉ ghi nhận tiền hàng hóa (`goods_net_total = so.grand_total`); phí vận chuyển gốc (`shipping_fee_original`) và mức giảm phí vận chuyển (`shipping_fee_discount`) quản lý tách biệt trên CSKH `orders` & Custom Fields tham chiếu `custom_shipping_fee_*`. | Khi trả hàng một phần, tiền hoàn hàng hóa chỉ tính trên `custom_net_line_total`; không hoàn nhầm phí vận chuyển *(giả định thiết kế: không hoàn phí ship nếu đơn đã giao thành công)*. | **Một công thức duy nhất cho Tổng thanh toán & COD (chống cộng phí ship 2 lần):** `shipping_fee_final = max(0, shipping_fee_original - shipping_fee_discount)`; `order_payable_total = goods_net_total + shipping_fee_final`; `cod_amount = max(0, order_payable_total - paid_amount)`. |
| **Giảm giá ngoài chính sách (`GC-20/21`, Should)** | Bắt buộc có `override_approval_id` hợp lệ gắn chặt `(cskh_contact_id, cart/order_id, approved_amount)` do người có quyền `don.giam_gia` duyệt (chống tái sử dụng cho nhiều đơn). Áp như chiết khấu cấp đơn thay thế chương trình thường *(giả định thiết kế: giữ 1 ưu đãi/đơn, không cộng dồn)*. | Phân bổ Largest Remainder theo dòng tương tự `KM-04`, lưu `custom_override_approved_by` & lý do duyệt. | Số nguyên VND, chặn `approved_amount > subtotal` (`BR-GC-05`). |

> **Ràng buộc an toàn `BR-GC-05`:** Tổng tiền hàng sau giảm (`grand_total`) và đơn giá từng dòng (`rate`) **tuyệt đối không âm (`>= 0`)**; mọi biểu thức tính toán trong `cskh_commerce` đều kẹp `discount = min(raw_discount, cap, eligible_subtotal)`.

---

## 3. Thiết kế Dữ liệu Tối thiểu (`cskh_commerce` MariaDB & CSKH PostgreSQL)

### 3.1. Custom DocType trong `cskh_commerce` (ERPNext / MariaDB)

#### A. `CSKH Promotion Policy` (Thay thế `Pricing Rule` + bộ đếm `Coupon Code` cho nghiệp vụ CSKH)

| Trường (`fieldname`) | Kiểu dữ liệu | Ràng buộc / Ý nghĩa |
|---|---|---|
| `policy_code` | `Data` | `unique=1, reqd=1` — Mã định danh chương trình (dùng làm `name`). |
| `title` | `Data` | `reqd=1` — Tên hiển thị trên Dashboard CSKH & báo giá. |
| `status` | `Select` | `draft / active / paused / expired / archived` (chỉ `active` mới được áp). |
| `trigger_mode` | `Select` | `auto / coupon` (tự động hay bắt buộc nhập mã). |
| `coupon_code` | `Data` | `unique=1` (bắt buộc khi `trigger_mode='coupon'`, chuẩn hóa UPPERCASE, thỏa `BR-GC-03`). |
| `scope` | `Select` | `item / category / order / shipping` (`KM-03`, `KM-04`, `KM-05`). |
| `discount_type` | `Select` | `percent / fixed` (`KM-01`, `KM-02`). |
| `discount_value` | `Float` | `> 0`; nếu `percent` thì `<= 100`. |
| `max_discount_amount` | `Currency` | `>= 0` (trần giảm tối đa; `0` = không giới hạn trần). |
| `min_order_amount` | `Currency` | `>= 0` (ngưỡng tổng tiền hàng tối thiểu). |
| `min_item_qty` | `Float` | `>= 0` (số lượng tối thiểu cho phạm vi `item`/`category`). |
| `applicable_items` | `Table` | Child table `CSKH Promo Target Item` (`item_code` Link `Item` — **không gắn link ngược chặn xóa SKU** hoặc cho phép gỡ sạch ở `on_trash` nếu SKU chưa giao dịch, xử lý `RETEST-07`!). |
| `applicable_categories` | `Table` | Child table `CSKH Promo Target Group` (`item_group` Link `Item Group`). |
| `valid_from_dt` / `valid_to_dt` | `Datetime` | Lưu theo chuẩn múi giờ `Asia/Ho_Chi_Minh` (hỗ trợ cả ngày lẫn khung giờ `KM-09` sau này). |
| `max_total_uses` | `Int` | `>= 0` (`0` = không giới hạn tổng lượt). |
| `used_count` | `Int` | `default=0, read_only=1` — Cập nhật nguyên tử dưới khóa `SELECT ... FOR UPDATE`; **bắt buộc loại trừ khỏi mọi API sửa chính sách của admin** (bài học `GATE0-08 REM-03`: tránh ghi đè `used_count` khi sửa điều kiện đồng thời với chốt đơn). |
| `max_uses_per_customer` | `Int` | `>= 0` (`0` = không giới hạn mỗi khách). |
| `priority` | `Int` | `default=100` — Phục vụ quy tắc chọn 1 chương trình khi nhiều KM tự động cùng hợp lệ (`OPEN-01`). |
| `cskh_actor_username` | `Data` | Lưu người tạo/sửa thực tế trên Dashboard CSKH (bổ sung cho `owner` API bot). |

#### B. `CSKH Coupon Usage` (Coupon Usage Ledger tối thiểu trong cùng MariaDB)

| Trường (`fieldname`) | Kiểu dữ liệu | Ràng buộc / Ý nghĩa |
|---|---|---|
| `policy` | `Link` (`CSKH Promotion Policy`) | `reqd=1, index=1`. |
| `coupon_code` | `Data` | `index=1` (lưu snapshot mã lúc dùng). |
| `cskh_contact_id` | `Data` | `reqd=1, index=1` — **UUID Customer 360 ổn định của CSKH** (không dùng tên hay SĐT chưa xác minh!). |
| `sales_order` | `Link` (`Sales Order`) | `reqd=1, index=1`. |
| `cskh_order_id` | `Data` | `reqd=1, index=1` — UUID `orders.id` bất biến phía CSKH. |
| `discount_amount` | `Currency` | Số tiền giảm thực tế đã chốt. |
| `status` | `Select` | `active / released` (`reqd=1`). |
| `idempotency_key` | `Data` | `unique=1, reqd=1` — Chống ghi nhận trùng 2 lượt cho cùng một lệnh xác nhận. |
| `used_at` / `released_at` | `Datetime` | Mốc ghi nhận và mốc hoàn lượt. |
| `release_reason` | `Data` | Lý do hoàn lượt (`order_cancelled_before_handoff` / `order_amended`). |
| **Composite Index (DB)** | `INDEX` | `(policy, cskh_contact_id, status)` và `(sales_order, status)` để kiểm đếm lượt mỗi khách và hoàn lượt dưới khóa trong `< 1 ms`. |

#### C. Custom Fields bổ sung trên `Sales Order` & `Sales Order Item` (ERPNext)

- Trên `Sales Order`: `custom_cskh_order_id` (`Data, index=1`), `custom_cskh_contact_id` (`Data, index=1`), `custom_promo_policy` (`Link CSKH Promotion Policy`), `custom_promo_coupon_code` (`Data`), `custom_promo_discount_total` (`Currency`), `custom_override_approval_id` (`Data`), `custom_quote_hash` (`Data`), `custom_shipping_fee_original` (`Currency`), `custom_shipping_fee_discount` (`Currency`).
- Trên `Sales Order Item`: `custom_line_promo_discount` (`Currency`), `custom_allocated_order_discount` (`Currency`), `custom_net_line_total` (`Currency`).

#### D. Bảng phía PostgreSQL CSKH (`PROPOSED_NEW_COMPONENT` — Hiệu chỉnh `TI-F04`)

- **`quote_snapshots`**: `(quote_token UUID PK, cskh_contact_id UUID NOT NULL, conversation_id UUID, quote_message_ref TEXT, customer_confirmation_event_ref TEXT, confirmation_source TEXT CHECK ('customer_message','dashboard_staff_confirmed'), confirmed_by_actor TEXT, canonical_cart_payload JSONB NOT NULL, quote_result JSONB NOT NULL, quote_hash TEXT NOT NULL, goods_subtotal BIGINT, discount_total BIGINT, shipping_fee_final BIGINT, payable_total BIGINT, status TEXT CHECK ('quoted','confirmed','in_flight','consumed','expired','superseded'), active_command_id UUID, expires_at TIMESTAMPTZ NOT NULL, confirmed_at TIMESTAMPTZ, used_by_order_id UUID)`.
  - **Cơ chế chống lạm dụng `TI-F04`:**
    1. `quote_token` do **server tạo**, gắn chặt `(cskh_contact_id, conversation_id, canonical_cart_payload, quote_hash)` và tham chiếu tin nhắn báo giá (`quote_message_ref`).
    2. **Phân biệt khách xác nhận vs AI suy diễn:** LLM **tuyệt đối không được tự truyền boolean xác nhận** (`tools.py:1373` bị loại bỏ). Trạng thái `confirmed` chỉ được ghi bởi server khi có `customer_confirmation_event_ref` (sự kiện tin nhắn khách thực tế sau `quote_message_ref` qua bộ kiểm xác nhận phía server/HITL) hoặc thao tác nhân viên trên Dashboard (`confirmation_source='dashboard_staff_confirmed'`, có `confirmed_by_actor` + audit log).
    3. **Hash báo giá xác định:** `quote_hash = sha256(canonical_json(items_sorted, prices_int, policy_code, discount_int, shipping_final_int, payable_total_int))` — **KHÔNG chứa timestamp hay giá trị ngẫu nhiên** để re-quote cho cùng giỏ hàng & giá/KM ra đúng hash giống hệt.
    4. **Chống dùng trùng & đồng thời:** Khi bắt đầu `confirm_order()`, khóa `SELECT ... FROM quote_snapshots WHERE quote_token = $1 FOR UPDATE`; kiểm chưa hết hạn, đúng `cskh_contact_id`, đúng `conversation_id`, đúng `quote_hash`, và `status = 'confirmed'`; chuyển sang `status = 'in_flight', active_command_id = $cmd` trong PG TX 1. Nếu lệnh khác dùng cùng token trong khi đang `in_flight`/`pending_reconcile`/`consumed` → **từ chối `409 QUOTE_TOKEN_ALREADY_IN_USE`** (chỉ cho phép **retry của đúng `active_command_id`** tiếp tục!).
- **`discount_override_approvals`** (phạm vi `Should`, `GC-20/21`): Gắn chặt `(approval_id, cskh_contact_id, cart_or_order_ref, approved_amount, approved_by, status: pending/approved/in_flight/consumed/rejected, consumed_order_id)` — khóa `FOR UPDATE` chống tái sử dụng 1 phiếu duyệt cho nhiều đơn.

---

## 4. Hợp đồng API & Luồng Nghiệp vụ Chi tiết

### 4.1. Luồng Báo giá Stateless (`quote_order`) — Không giữ hàng, Không tiêu thụ voucher

- **ERPNext RPC (đề xuất):** `POST /api/method/cskh_commerce.api.pricing.quote_order`
- **CSKH API (đề xuất):** `POST /api/bao-gia` (dùng chung cho Dashboard `05c-don-tao.js` và AI Tool `bao_gia_don_hang`).
- **Quy trình thực thi trong `quote_order`:**
  1. Đọc danh sách `items = [{item_code, qty}]`, `price_list`, `cskh_contact_id`, `coupon_code` (tùy chọn), `override_approval_id` (tùy chọn), `shipping_fee_estimate` (từ GHN/GHTK nếu có).
  2. Kiểm tra từng SKU trên `Item`: nếu `disabled = 1` hoặc `is_sales_item = 0` → trả lỗi `422 ITEM_DISCONTINUED` (`BR-SP-03`).
  3. Lấy đơn giá gốc sống từ `Item Price` (lọc `valid_from`/`valid_upto` theo `Asia/Ho_Chi_Minh`, `price_list_rate >= 0`).
  4. **Đánh giá khuyến mãi (chỉ đọc, 0 ghi DB):**
     - Nếu có `override_approval_id` hợp lệ → áp giảm ngoài chính sách (bỏ qua KM thường theo giả định `OPEN-01`).
     - Nếu có `coupon_code` → tìm `CSKH Promotion Policy` khớp `coupon_code` (`status='active'`, trong khoảng `valid_from_dt..valid_to_dt`); **quy ước giới hạn `0` = không giới hạn** (chỉ kiểm `used_count >= max_total_uses` khi `max_total_uses > 0`, và chỉ kiểm lượt mỗi khách khi `max_uses_per_customer > 0` — loại trừ lỗi `0` chặn nhầm mọi voucher!); khi đang sửa đơn giữ nguyên voucher cũ, **loại trừ chính `cskh_order_id` hiện tại** (`AND cskh_order_id <> %s`) khỏi phép đếm lượt để đơn không tự vi phạm giới hạn; kiểm `min_order_amount` / `applicable_items` / `applicable_categories`. Nếu không đạt → trả `coupon_valid = false` kèm `coupon_error_code` rõ ràng (`COUPON_NOT_FOUND / COUPON_EXPIRED / COUPON_EXHAUSTED / COUPON_CUSTOMER_LIMIT_REACHED / MIN_ORDER_NOT_MET / ITEM_NOT_ELIGIBLE`).
     - Nếu không nhập mã → lọc các `CSKH Promotion Policy` có `trigger_mode='auto'` đang hiệu lực & đủ điều kiện, **chọn duy nhất 1 chương trình** theo `OPEN-01` đã phê duyệt: `ORDER BY computed_discount DESC, priority ASC, policy_code ASC LIMIT 1` *(lợi ích cao nhất → priority nhỏ hơn ưu tiên cao hơn → tie-break cuối xác định `policy_code` tăng dần — giả định thiết kế)*.
  5. Khởi tạo `Sales Order` **in-memory** (`frappe.get_doc`, **không gọi `insert()`/`save()`**) với `ignore_pricing_rule = 1`, áp mức giảm cấp dòng hoặc cấp đơn theo Mục 2.2, gọi `doc.calculate_taxes_and_totals()`.
  6. Trả về JSON gồm: `items` (`price_list_rate`, `line_promo_discount`, `allocated_order_discount`, `net_line_total`), `subtotal`, `applied_policy`, `discount_total`, `grand_total`, `quote_hash = sha256(canonical_pricing_snapshot)`.
  7. FastAPI lưu `quote_snapshots` (hạn 15 phút) và trả `quote_token` về Dashboard / AI Tool.

### 4.2. Luồng Tiêu thụ & Hoàn lượt Voucher Nguyên tử (Trong cùng TX MariaDB với Đơn & Tồn)

- **Lúc `confirm_order()` (xem trình tự TX đầy đủ tại `TI-02 §4.1`):**
  1. Trong cùng MariaDB TX (sau `frappe.db.rollback()` ở đầu RPC trước khi mở TX nghiệp vụ), khóa **`tabBin FOR UPDATE`** (tăng dần), **`tabCSKH Stock Hold FOR UPDATE`**, rồi khóa **`tabCSKH Promotion Policy FOR UPDATE`** theo thứ tự tăng dần `policy_code` (khi đổi voucher ở `amend_order` khóa **cả policy cũ và policy mới** theo thứ tự tăng dần chống deadlock!).
  2. Tái đọc dữ liệu mới nhất (không dùng ORM snapshot cũ): đọc lại `Item.disabled/is_sales_item`, `Item Price` hiện hành (kèm `modified`), và `CSKH Promotion Policy` đã khóa → tái tính `live_quote_hash` và so với `expected_quote_hash`. Nếu lệch → ném `409 PRICE_OR_PROMO_CHANGED` bắt buộc xác nhận lại khách (`BR-GC-08`). *(Các thao tác sửa `Item Price` / `Item` / `Policy` chạy trên bảng riêng nên chỉ khóa `tabBin` là không đủ; cơ chế re-read + re-hash sau khi nắm khóa + kiểm `Item`/`Policy` ngăn chốt đơn với dữ liệu cũ!)*
  3. Kiểm tra lại giới hạn tổng lượt (`max_total_uses > 0 and used_count >= max_total_uses`) và giới hạn mỗi khách (`max_uses_per_customer > 0` trên `cskh_contact_id` — lưu ý điều kiện thiết kế: khi Customer 360 merge/unmerge 2 hồ sơ, cần tra trên tập `merged_contact_ids` hoặc `canonical_contact_id` để tránh tách/gộp vượt giới hạn voucher; kiểm thử merge/unmerge voucher ngoài phạm vi Gate 0 cần test ở giai đoạn tích hợp Customer 360).
  4. Lưu & `submit()` `Sales Order` với `ignore_pricing_rule = 1` + kiểm 100% `SRE` giữ đủ hàng.
  5. Chèn bản ghi `CSKH Coupon Usage (status='active', idempotency_key=...)` và `UPDATE \`tabCSKH Promotion Policy\` SET used_count = used_count + 1 WHERE name = %s`. Nếu bất kỳ bước nào trước commit thất bại → MariaDB rollback toàn bộ!
- **Lúc `cancel_order()` (hủy đơn hợp lệ trước bàn giao — Bất biến #3):**
  1. Trong cùng MariaDB TX, khóa `Order Lock` → `tabBin FOR UPDATE` → `tabCSKH Promotion Policy FOR UPDATE`.
  2. Hủy `Sales Order` (`so.cancel()`, tự giải phóng `SRE`).
  3. Kiểm tra tính toàn vẹn trước khi hoàn lượt (tuyệt đối **không dùng `GREATEST(0, used_count - 1)` để che giấu lỗi dữ liệu**!):
     - Đếm số dòng `CSKH Coupon Usage` có `sales_order = %s AND status = 'active'`.
     - Nếu `count > 1` → **rollback & ném `DataIntegrityError` + cảnh báo P0**!
     - Nếu `count == 1`: xác minh `policy.used_count >= 1` (nếu `used_count < 1` → rollback & ném `DataIntegrityError`!), sau đó cập nhật `status = 'released'` và `used_count = used_count - 1`.
     - Nếu `count == 0` (đơn không dùng voucher hoặc đã giải phóng) → không trừ `used_count`.
- **Lúc `amend_order()` (sửa sản phẩm/số lượng sau Submit):**
  - Luôn gọi lại `evaluate_promotion()` trên giỏ hàng mới trong cùng TX MariaDB (khắc phục lỗi `RETEST-01 1F1` bỏ qua `min_amt`).
  - Nếu đơn vẫn dùng cùng mã khuyến mãi nhưng đổi số tiền giảm: xử lý theo nhánh `update_child_qty_rate` hay `Cancel & Amend` (chi tiết tại `TI-02 §3.2`).
  - Nếu đơn rơi xuống dưới `min_order_amount` khiến khuyến mãi không còn hợp lệ: yêu cầu xác nhận lại giá mới với khách (`409 PROMO_NO_LONGER_ELIGIBLE`) trước khi ghi đè; khi khách đồng ý gỡ mã, giải phóng `CSKH Coupon Usage` cũ đúng 1 lần trong cùng TX!

### 4.3. Kiểm soát AI Agent & Phân quyền (`BR-GC-06`, `GC-23 Won't`)

- **AI không tự tính giá/giảm giá:** Tool `tra_cuu_khuyen_mai` chỉ trả danh sách chương trình đang `active` có phạm vi công khai; tool `bao_gia_don_hang` gọi thẳng `/api/bao-gia` → `quote_order` và nhận `quote_token` bất biến.
- **Chặn lời hứa ngoài chính sách bằng mã nguồn:** Giữ nguyên 6 lớp lưới tại `agent/core/agent.py`, bổ sung quy tắc hậu kiểm: nếu câu trả lời AI nêu mức giảm giá/quà tặng không xuất hiện trong `tool_outputs` của lượt đó → chặn và yêu cầu viết lại hoặc chuyển nhân viên (`WP-CM-02`).
- **Không có AI tool tạo/sửa khuyến mãi hay tự duyệt giảm giá ngoại lệ:** `GC-23` (`Won't`) được bảo vệ ở tầng đăng ký `TOOLS` và test canh bảo mật; giảm giá ngoài chính sách (`GC-20/21`) chỉ cho AI gọi tool `de_xuat_giam_gia_ngoai_chinh_sach` tạo phiếu chờ người có quyền `don.giam_gia` duyệt.

---

## 5. Bằng chứng, Điều kiện Khả thi và Các điểm Chưa được Chứng minh (Cập nhật sau Gate 0)

| Hạng mục | Mức bằng chứng hiện tại | Giải trình & Điều kiện còn cần kiểm chứng |
|---|---|---|
| Đọc `Item Price` theo bảng giá/ngày hiệu lực & giữ nguyên giá gốc | `GATE0_VERIFIED` (`GATE0-01`, `GATE0-08`, `POC-GC-02/12`) | Cần sửa `agent/erp/erpnext.py:277-298` (đang lấy `rows[0]` thô) và đóng `valid_upto` lịch sử cho 26 bản ghi `Item Price` (không xóa lịch sử giá). |
| Chặn `Item Price < 0` | `GATE0_VERIFIED` (`GATE0-06A`: hook `validate` chặn `price_list_rate = -5000` trả `417`) | Đã kiểm chứng trực tiếp trên nguyên mẫu `gate0_commerce`. |
| Báo giá VND chính xác (`TI-F02`), `ignore_pricing_rule=1`, Largest Remainder & `Property Setter precision=6` cục bộ | `GATE0_VERIFIED` (`GATE0-01`, `GATE0-02`, `GATE0-05`: `100k×3-10k = 290,000.0` khớp `0đ` trên SO/SOI/DN, `0` rò rỉ SKU không đủ ĐK, trả 1 phần `96,667+193,333=290,000đ`) | Cần chốt chấp thuận ở ADR: `Property Setter precision=6` cục bộ cho trường đơn giá `SOI`/`DNI` (không đổi precision toàn hệ thống) và giữ `orig_rate` trên `Return DN` cho trả 1 phần FIFO. |
| Khóa `CSKH Promotion Policy FOR UPDATE` + `CSKH Coupon Usage` (tổng lượt & mỗi khách, `0`=không giới hạn, giữ voucher khi sửa, hoàn lượt nghiêm ngặt) | `GATE0_VERIFIED` (`GATE0-01`: `20/20` tổng lượt, `20/20` mỗi khách, `0` overcommit; `GATE0-02`: giữ & đổi voucher; `GATE0-03`: hoàn đúng 1 lần; `GATE0-08`: đua đổi giá/SKU/policy `18/18`) | Lưu ý pha triển khai: khóa cứng không cho API sửa policy ghi đè `used_count` (`REM-03`); kiểm thử merge/unmerge Customer 360 trên lượt voucher (Bất biến #7). |
| Bảo vệ `quote_token` & bằng chứng xác nhận khách (`TI-F04`) | `GATE0_VERIFIED` (`GATE0-08` trên PG `kiemthu`: chặn AI boolean trần, chưa xác nhận, hết hạn, sai khách/hội thoại, sửa payload, đua 2 command trên 1 token, tái dùng override approval) | Chưa kiểm thử end-to-end trên webhook Zalo/Meta thật để trích xuất `customer_confirmation_event_ref`. |
| `KM-06` (Mua X tặng Y, Should), `KM-07` (Combo, Could), `KM-08` (Nhóm khách, Could) | `UNVERIFIED` (`SOURCE_ONLY` ở SA-01.8) | Nằm ngoài phạm vi Must; riêng `KM-06` dòng quà tặng (`is_free_item=1`) cần kiểm chứng giữ đủ 100% `SRE` nếu triển khai Should. |

*(Xem chi tiết kết quả thực nghiệm tại [GATE0_Summary.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Summary.md) và [GATE0_Test_Results.json](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/technical-solution/gate0/GATE0_Test_Results.json).)*

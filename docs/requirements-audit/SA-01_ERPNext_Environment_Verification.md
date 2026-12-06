# SA-01.0 – Báo cáo xác minh môi trường ERPNext hiện tại

- **Ngày xác minh:** 05/12/2026
- **Mục đích:** Chuẩn bị dữ liệu đầu vào thực tế cho bước *ERPNext Capability Analysis* thuộc **KN-05.2**.
- **Phạm vi & Ràng buộc tuân thủ:**
  - **Chỉ đọc 100% (Read-only):** Không tạo, sửa, xóa, submit hay cancel bất kỳ chứng từ/bản ghi nào trong ERPNext; không thay đổi mã nguồn, tệp `.env`, cấu hình Docker, CSDL `marketing_agent` hay checklist chính thức.
  - **Bảo mật thông tin xác thực:** Tuyệt đối không hiển thị API Key, API Secret, mật khẩu CSDL, mật khẩu tài khoản, `encryption_key` hay HTTP `Authorization` header.
  - **Giới hạn giai đoạn:** Chỉ ghi nhận sự kiện thực tế của môi trường ERPNext; **chưa thực hiện ERPNext Capability Analysis** và **chưa đề xuất lựa chọn kiến trúc mục tiêu (TO-BE)**.

## Quy ước gắn nhãn nguồn bằng chứng

Mọi thông tin trong báo cáo được phân loại tường minh theo 3 mức bằng chứng:

- **`LIVE VERIFIED`**: Xác minh trực tiếp trên môi trường ERPNext đang chạy tại máy hiện tại (`http://localhost:8080`, Docker Compose stack `nexterp`, container `erpnext-web` / `erpnext-proxy` / `erpnext-db` và Docker daemon cục bộ) bằng lệnh kiểm tra chỉ đọc.
- **`CONFIG / CODE EVIDENCE`**: Trích xuất trực tiếp từ tệp cấu hình và mã nguồn dự án (`docker-compose.erpnext.yml`, `trien_khai/docker-compose.erpnext.yml`, `nginx.erpnext.conf`, `agent/erp/*.py`, `scripts/*.py`, các cờ không phải bí mật trong `.env`).
- **`UNVERIFIED`**: Không thể hoặc không được phép xác minh trực tiếp trong đợt kiểm tra này (nêu rõ lý do ở từng mục).

---

## 1. Phiên bản chính xác của ERPNext, Frappe Framework và thành phần runtime

| Thành phần | Phiên bản chính xác | Nguồn xác minh | Mức bằng chứng |
|---|---|---|---|
| **ERPNext** | `15.120.0` | `importlib.metadata` trong container `erpnext-web` & `sites/apps.json` (`branch: v15.120.0`) | **`LIVE VERIFIED`** |
| **Frappe Framework** | `15.118.0` | `importlib.metadata` trong container `erpnext-web` & `sites/apps.json` | **`LIVE VERIFIED`** |
| **Python (trong container ERPNext)** | `3.11.16` | `/home/frappe/frappe-bench/env/bin/python` (`sys.version`) | **`LIVE VERIFIED`** |
| **MariaDB** | `10.6.28-MariaDB-ubu2204` | `SELECT VERSION()` từ site `localhost` qua `erpnext-db` | **`LIVE VERIFIED`** |
| **Redis (Cache / Queue)** | `6.2.24` | `frappe.cache().info("server")` qua `erpnext-redis-cache` | **`LIVE VERIFIED`** |
| **Nginx Reverse Proxy** | `nginx:alpine` (digest `sha256:72ba65eb42c1...`) | Container `erpnext-proxy` đang chạy & `docker-compose.erpnext.yml` | **`LIVE VERIFIED`** |

### Thông số hệ thống chung của site đang chạy (`System Settings` — **`LIVE VERIFIED`**)

| Trường `System Settings` | Giá trị thực tế |
|---|---|
| `language` | `vi` (Tiếng Việt) |
| `country` | `Vietnam` |
| `time_zone` | `Asia/Ho_Chi_Minh` |
| `date_format` | `dd-mm-yyyy` |
| `float_precision` | `3` |
| `currency_precision` | `""` (rỗng — dùng mặc định theo tiền tệ `VND`) |
| `setup_complete` | `1` (đã hoàn tất Setup Wizard) |

---

## 2. Phương thức triển khai

### 2.1. Môi trường đang chạy thực tế trên máy hiện tại (**`LIVE VERIFIED`**)

- **Hình thức triển khai:** **Docker Compose** (chạy Frappe Bench đóng gói sẵn bên trong official Docker image `frappe/erpnext`, không cài Bench trực tiếp trên host macOS).
- **Tệp định nghĩa:** `docker-compose.erpnext.yml` (project `name: nexterp`) kết hợp `nginx.erpnext.conf`.
- **Site duy nhất đang hoạt động:** `localhost` (`common_site_config.json`: `default_site = "localhost"`, `db_host = "erpnext-db"`, `db_port = 3306`, `redis_cache = "redis://erpnext-redis-cache:6379"`, `redis_queue = "redis://erpnext-redis-queue:6379"`).
- **Cơ sở dữ liệu của site (`sites/localhost/site_config.json`):** `db_type = "mariadb"`, `db_name = "_77f5e42251d79843"`, `developer_mode = null`, `maintenance_mode = null`, `pause_scheduler = null`. Tệp chỉ chứa 5 khóa chuẩn (`db_host`, `db_name`, `db_password`, `db_type`, `encryption_key` — không hiển thị giá trị bí mật).

#### Danh sách 5 container đang chạy thuộc stack `nexterp` (**`LIVE VERIFIED`**)

| Container | Image ID / Digest | Trạng thái | Cổng lắng nghe | Vai trò |
|---|---|---|---|---|
| `erpnext-proxy` | `72ba65eb42c1` (`nginx@sha256:72ba65eb...`) | Up 21 hours | `127.0.0.1:8080->80/tcp` | Nginx reverse proxy (chỉ bind loopback), phục vụ `/assets/` và ép header `X-Frappe-Site-Name: localhost` |
| `erpnext-web` | `3dbb54eeb910` (`frappe/erpnext@sha256:3dbb54ee...`) | Up 21 hours | Nội bộ (`8000/tcp`) | Gunicorn phục vụ Frappe/ERPNext HTTP API & Desk |
| `erpnext-db` | `553351e202c5` (`mariadb@sha256:553351e2...`) | Up 21 hours | Nội bộ (`3306/tcp`) | MariaDB 10.6.28 (`utf8mb4_unicode_ci`) |
| `erpnext-redis-cache` | `d0c875bdacfb` (`redis@sha256:d0c875bd...`) | Up 21 hours | Nội bộ (`6379/tcp`) | Redis cache cho Frappe |
| `erpnext-redis-queue` | `d0c875bdacfb` (`redis@sha256:d0c875bd...`) | Up 21 hours | Nội bộ (`6379/tcp`) | Redis queue (hiện chưa có worker tiêu thụ) |

#### Volumes gắn với stack `nexterp` (**`LIVE VERIFIED`**)

- `nexterp_erpnext_db_data` (`/var/lib/mysql` trong `erpnext-db`)
- `nexterp_erpnext_sites_data` (`/home/frappe/frappe-bench/sites` trong `erpnext-web`, `:ro` trong `erpnext-proxy`)
- `nexterp_erpnext_assets_data` (`/home/frappe/frappe-bench/assets` trong `erpnext-web`, `/var/www/html/assets:ro` trong `erpnext-proxy`)
- `nexterp_erpnext_apps_data` (`/home/frappe/frappe-bench/apps` trong `erpnext-web`, `:ro` trong `erpnext-proxy` để phân giải symlink assets)

> **Lưu ý vận hành thực tế trên bản dev `nexterp` (`LIVE VERIFIED` + `CONFIG / CODE EVIDENCE`):** Stack đang chạy **KHÔNG có** các container `queue-short`, `queue-long`, `scheduler` và `websocket`. Mọi tác vụ nền (`RQ` background jobs), tác vụ định kỳ (`bench schedule`, ví dụ: email, repost stock ledger/valuation nền, tác vụ hết hạn theo lịch) và sự kiện thời gian thực Socket.IO **không chạy** trên stack `nexterp` cục bộ này.

### 2.2. Cấu hình triển khai cho VPS (`CONFIG / CODE EVIDENCE` — trạng thái chạy thực tế trên VPS là `UNVERIFIED`)

- Tệp `trien_khai/docker-compose.erpnext.yml` (project `name: cskh-erp`) và lớp `ERP` trong `scripts/cua_hang.py` (dòng 978–1118) định nghĩa mô hình triển khai đầy đủ theo bố cục chính thức của `frappe_docker`:
  - **9 service**: `db`, `redis-cache`, `redis-queue`, `configurator`, `backend`, `websocket` (`socketio.js`), `queue-short`, `queue-long`, `scheduler` (`bench schedule`), `frontend` (`nginx-entrypoint.sh`).
  - **Cùng digest image** với môi trường cục bộ (`frappe/erpnext@sha256:3dbb54ee...`, `mariadb@sha256:553351e2...`, `redis@sha256:d0c875bd...`).
  - Không mở cổng trực tiếp ra ngoài; giao tiếp nội bộ giữa app cửa hàng và ERPNext qua mạng Docker ngoài `cskh-nen` tại `http://cskh-erp-frontend:8080`, giữ nguyên tên site `localhost` (`FRAPPE_SITE_NAME_HEADER=localhost`) để khôi phục nguyên vẹn bản sao lưu `bench backup --with-files`.
  - Mật khẩu sinh ngẫu nhiên vào `trien_khai/erp/.env.erp` thay vì gõ cố định như bản dev.
- Trạng thái thực tế của VPS (có đang chạy hay không, phiên bản và dữ liệu trên VPS nếu có) là **`UNVERIFIED`** vì quá trình kiểm tra chỉ chạy trên máy cục bộ.

---

## 3. Danh sách app đã cài đặt và custom app

| Hạng mục | Kết quả xác minh thực tế | Mức bằng chứng |
|---|---|---|
| Danh sách app cài trên site `localhost` (`frappe.get_installed_apps()`) | `["frappe", "erpnext"]` (đúng **2 app chuẩn**) | **`LIVE VERIFIED`** |
| **Custom app** | **Không có (`0` custom app)** | **`LIVE VERIFIED`** |
| Đường dẫn cài đặt trong container | `frappe`: editable `/home/frappe/frappe-bench/apps/frappe`<br>`erpnext`: editable `/home/frappe/frappe-bench/apps/erpnext` | **`LIVE VERIFIED`** |
| `Server Script` | `0` bản ghi | **`LIVE VERIFIED`** |
| `Client Script` | `0` bản ghi | **`LIVE VERIFIED`** |
| `Webhook` | `0` bản ghi | **`LIVE VERIFIED`** |
| `Workflow` | `0` bản ghi | **`LIVE VERIFIED`** |
| `Custom DocPerm` | `0` bản ghi (dùng phân quyền mặc định theo Role của ERPNext) | **`LIVE VERIFIED`** |
| `Notification` | `2` bản ghi (mặc định của ERPNext) | **`LIVE VERIFIED`** |

---

## 4. DocType, Custom Field, Property Setter và cấu hình theo 7 nhóm nghiệp vụ

Toàn bộ số lượng bản ghi, cấu trúc trường và trạng thái tồn tại DocType dưới đây đều **`LIVE VERIFIED`** trực tiếp trên site `localhost`.

### 4.1. Sản phẩm (Products)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú schema & dữ liệu thực tế |
|---|---|---|---|---|
| `Item` | Có | Không | **13** | 13/13 bản ghi có `disabled = 0`, `is_sales_item = 1`, `has_batch_no = 0`, `has_expiry_date = 0`. Khớp số lượng 13 SKU BLANICA trong `data/catalog.json` (`CONFIG / CODE EVIDENCE`). Không có Custom Field nào trên `Item`. |
| `Item Group` | Có | Không | **6** | 1 nhóm gốc (`Tất cả các nhóm hàng`, `is_group=1`) + 5 nhóm lá mặc định tiếng Việt (`Sản phẩm`, `Nguyên liệu thô`, `Dịch vụ`, `Phụ tùng lắp ráp`, `Tiêu hao`). |
| `Brand` | Có | Không | **0** | Chưa tạo thương hiệu nào. |
| `Product Bundle` | Có | Không | **0** | Chưa cấu hình gói/combo sản phẩm. |
| `Item Attribute` | Có | Không | **2** | Các thuộc tính mẫu mặc định của ERPNext (chưa dùng biến thể trên 13 Item). |
| `Item Variant Settings` | Có | Single | — | Single DocType chuẩn tồn tại. |
| `UOM` | Có | Không | **239** | Bộ đơn vị tính chuẩn của ERPNext (`Stock Settings.stock_uom = "Số"`). |

- **Property Setter đáng chú ý trên `Item` (`LIVE VERIFIED`):** `item_code` (`reqd=1`, `hidden=0`), `naming_series` (`hidden=1`, `reqd=0`), `barcodes` (`hidden=0`).
- **Tích hợp hiện tại (`CONFIG / CODE EVIDENCE` — `agent/erp/erpnext.py:47-48,255-275`, `scripts/nap_san_pham_erp.py`):** Hệ thống hiện chỉ đọc 5 trường `Item` (`item_code`, `item_name`, `item_group`, `stock_uom`, `is_sales_item`); các thông tin tư vấn mỹ phẩm (loại da, thành phần, cách dùng, lưu ý...) không lưu trên ERPNext mà nằm ở `data/catalog.json`.

### 4.2. Giá bán (Pricing)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú schema & dữ liệu thực tế |
|---|---|---|---|---|
| `Price List` | Có | Không | **2** | `Bán hàng tiêu chuẩn` (`VND`, `selling=1`, `buying=0`, `enabled=1`) và `Mua hàng mặc định` (`VND`, `selling=0`, `buying=1`, `enabled=1`). |
| `Item Price` | Có | Không | **26** | Toàn bộ 26 bản ghi đều thuộc `Bán hàng tiêu chuẩn` (`selling=1`, `buying=0`), phủ 13 SKU khác nhau. |
| `Item Tax Template` | Có | Không | **1** | Mẫu thuế mặc định khi khởi tạo company. |
| `Sales Taxes and Charges Template` | Có | Không | **1** | Mẫu thuế bán hàng mặc định. |

- **Schema `Item Price` trên ERPNext `15.120.0` (`LIVE VERIFIED`):** Gồm 19 trường dữ liệu (`item_code`, `uom`, `packing_unit`, `item_name`, `brand`, `item_description`, `price_list`, `customer`, `supplier`, `batch_no`, `buying`, `selling`, `currency`, `price_list_rate`, `valid_from`, `lead_time_days`, `valid_upto`, `note`, `reference`). **Không có cột `min_qty` trên `Item Price`** (trường điều kiện số lượng tối thiểu nằm trên `Pricing Rule`, không nằm trên `Item Price`).
- **Trạng thái dữ liệu thực tế `Item Price` (`LIVE VERIFIED`):**
  - `with_valid_from = 26`, `with_valid_upto = 0`, `with_packing_unit = 0`, `with_customer = 0`.
  - **Cả 13 SKU đều có 2 bản ghi `Item Price` trùng cặp `(item_code, price_list)`** (ví dụ: `BLA-BODY-ARMPIT-10ML` có 2 dòng `280000` với `valid_from = 2026-08-30` và `2026-09-02`, đều không có `valid_upto`).
  - Trong mã nguồn hiện tại (`CONFIG / CODE EVIDENCE` — `agent/erp/erpnext.py:277-298`), `NguonErpNext.gia()` lấy `rows[0]` từ `GET /api/resource/Item Price` theo bộ lọc `(item_code, price_list, selling=1)` mà không truyền `order_by` và không lọc `valid_from`/`valid_upto`.

### 4.3. Khuyến mãi (Promotions)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú |
|---|---|---|---|---|
| `Pricing Rule` | Có | Không | **0** | DocType chuẩn tồn tại (module `Accounts`), chưa có bản ghi. |
| `Coupon Code` | Có | Không | **0** | DocType chuẩn tồn tại (module `Accounts`), chưa có bản ghi. |
| `Promotional Scheme` | Có | Không | **0** | DocType chuẩn tồn tại (module `Accounts`), chưa có bản ghi. |
| `Loyalty Program` | Có | Không | **0** | DocType chuẩn tồn tại (module `Accounts`), chưa có bản ghi. |
| `Loyalty Point Entry` | Có | Không | **0** | DocType chuẩn tồn tại (module `Accounts`), chưa có bản ghi. |

- Trên `Sales Order` có sẵn các trường chuẩn: `coupon_code`, `apply_discount_on`, `additional_discount_percentage`, `discount_amount`, `base_discount_amount`; trên `Sales Order Item` có sẵn `price_list_rate`, `discount_percentage`, `discount_amount`, `distributed_discount_amount`, `margin_rate_or_amount`, `rate`, `net_rate` (**`LIVE VERIFIED`**).
- Không có Custom Field nào liên quan khuyến mãi (**`LIVE VERIFIED`**). Mã tích hợp hiện tại chưa đọc/ghi bất kỳ DocType khuyến mãi nào (**`CONFIG / CODE EVIDENCE`**).

### 4.4. Tồn kho (Inventory)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú schema & dữ liệu thực tế |
|---|---|---|---|---|
| `Warehouse` | Có | Không | **5** | 1 kho cha + 4 kho lá của công ty `CSKHAgent` (`CAT`); chi tiết ở Mục 6. |
| `Bin` | Có | Không | **13** | Toàn bộ 13 bản ghi nằm tại `Cửa hàng - CAT`; `with_reserved = 0`, `with_sre_reserved = 0`. Schema ERPNext 15.120.0 có đủ 15 trường (`item_code`, `warehouse`, `actual_qty`, `planned_qty`, `indented_qty`, `ordered_qty`, `projected_qty`, `reserved_qty`, `reserved_qty_for_production`, `reserved_qty_for_sub_contract`, `reserved_qty_for_production_plan`, `reserved_stock`, `stock_uom`, `valuation_rate`, `stock_value`). |
| `Stock Entry` | Có | Có | **1** | `MAT-STE-2026-00001` (`Material Receipt`, `docstatus=1`, `posting_date=2026-08-30`). |
| `Stock Ledger Entry` | Có | Không | **13** | 13 bút toán nhập kho đầu kỳ tương ứng 13 SKU từ `MAT-STE-2026-00001`. |
| `Stock Reconciliation` | Có | Có | **0** | Chưa có phiếu kiểm kê/điều chỉnh tồn. |
| `Stock Reservation Entry` | Có | Có | **0** | DocType chuẩn tồn tại (module `Stock`), hiện chưa kích hoạt (`enable_stock_reservation = 0`). |
| `Batch` | Có | Không | **0** | **Schema xác minh thực tế:** Trên ERPNext `15.120.0`, `Batch` **CÓ trường `batch_qty`**, cùng `batch_id`, `item`, `manufacturing_date`, `expiry_date`, `disabled`, `use_batchwise_valuation`, `allow_negative_stock_for_batch`, `parent_batch`, `stock_uom`. REST `GET /api/resource/Batch?fields=["name","expiry_date","batch_qty"]` trả `200 OK` (`8.5 ms`). |
| `Serial and Batch Bundle` | Có | Có | **0** | DocType chuẩn v15 cho giao dịch lô/seri; chưa có bản ghi. |

### 4.5. Đơn hàng (Orders)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú schema & dữ liệu thực tế |
|---|---|---|---|---|
| `Sales Order` | Có | Có | **8** | Phân bố trạng thái: **2 `Draft` (`docstatus=0`)**, **6 `Cancelled` (`docstatus=2`)**, **0 `Submitted` đang hiệu lực (`docstatus=1`)**. Trong 8 đơn: `6` đơn có `po_no`, `1` đơn có `custom_shipping_tracking_number`, `0` đơn bật `reserve_stock = 1`. |
| `Delivery Note` | Có | Có | **0** | Chưa có phiếu xuất kho/giao hàng nào. |
| `Sales Invoice` | Có | Có | **0** | Chưa có hóa đơn bán hàng nào. |
| `Payment Entry` | Có | Có | **0** | Chưa có phiếu thu/chi nào. |
| `Mode of Payment` | Có | Không | **5** | Các phương thức thanh toán mặc định. |
| `Payment Terms Template` | Có | Không | **0** | Chưa cấu hình điều khoản thanh toán. |
| `POS Profile` | Có | Không | **0** | Chưa cấu hình POS. |

- Trường giữ hàng chuẩn trên `Sales Order` (`reserve_stock`) và `Sales Order Item` (`reserve_stock`, `stock_reserved_qty`) đều có mặt trong metadata (**`LIVE VERIFIED`**).
- Mã tích hợp hiện tại (`CONFIG / CODE EVIDENCE` — `agent/erp/erpnext.py:579-672`, `.env`): đặt `ERP_GHI_DON=true`, **`ERP_SUBMIT_DON=false`** (khi tạo `Sales Order` mặc định chỉ dừng ở trạng thái `Draft`), ánh xạ khóa idempotency vào `po_no`, đọc trạng thái giao qua `Delivery Note Item.against_sales_order` (`docstatus=1`).

### 4.6. Khách hàng (Customers)

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú |
|---|---|---|---|---|
| `Customer` | Có | Không | **3** | `Customer.naming_series` bị ẩn (`hidden=1, reqd=0`) vì đặt tên theo `Customer Name`. |
| `Contact` | Có | Không | **3** | Có Custom Field mặc định của ERPNext: `is_billing_contact` (`Check`). |
| `Address` | Có | Không | **0** | Có 2 Custom Field mặc định của ERPNext: `tax_category` (`Link`), `is_your_company_address` (`Check`). |
| `Customer Group` | Có | Không | **5** | 1 nhóm gốc (`Tất cả các nhóm khách hàng`) + 4 nhóm lá (`Cá nhân`, `Thương mại`, `Không lợi nhuận`, `Chính phủ.`). |
| `Territory` | Có | Không | **3** | 1 gốc (`Tất cả các vùng lãnh thổ`) + 2 lá (`Vietnam`, `Phần còn lại của thế giới`). |

### 4.7. Vận chuyển (Shipping) & Tổng hợp Custom Field / Property Setter

| DocType | Tồn tại | Submittable | Số bản ghi thực tế | Ghi chú |
|---|---|---|---|---|
| `Shipment` | Có | Có | **0** | DocType chuẩn quản lý vận chuyển của ERPNext, chưa sử dụng. |
| `Shipment Parcel` | Có | Không | **0** | DocType chi tiết kiện hàng, chưa sử dụng. |
| `Shipping Rule` | Có | Không | **0** | Quy tắc tính phí vận chuyển chuẩn, chưa sử dụng. |

#### Danh sách đầy đủ 13 Custom Field đang tồn tại trên site `localhost` (**`LIVE VERIFIED`**)

**A. 5 Custom Field do dự án tạo trên `Sales Order`** (khớp 100% đặc tả `scripts/cau_hinh_erpnext_van_don.py` — **`LIVE VERIFIED`**):

| `fieldname` | Nhãn (`label`) | Kiểu (`fieldtype`) | `insert_after` | `read_only` | `allow_on_submit` | `no_copy` | `reqd` |
|---|---|---|---|---|---|---|---|
| `custom_shipping_tracking_number` | Mã vận đơn | `Data` | `po_no` | `1` | `1` | `1` | `0` |
| `custom_shipping_carrier` | Đơn vị vận chuyển | `Data` | `custom_shipping_tracking_number` | `1` | `1` | `1` | `0` |
| `custom_shipping_status` | Trạng thái vận chuyển | `Data` | `custom_shipping_carrier` | `1` | `1` | `1` | `0` |
| `custom_shipping_synced_at` | Đồng bộ vận chuyển lúc | `Datetime` | `custom_shipping_status` | `1` | `1` | `1` | `0` |
| `custom_shipping_reference` | Tham chiếu vận chuyển | `Data` | `custom_shipping_synced_at` | `1` | `1` | `1` | `0` |

**B. 8 Custom Field mặc định do chính ERPNext cài lên DocType lõi của Frappe (`LIVE VERIFIED`):**
- `Address`: `tax_category` (`Link`), `is_your_company_address` (`Check`).
- `Contact`: `is_billing_contact` (`Check`).
- `Communication`: `company` (`Link`, `read_only=1`).
- `Email Account`: `company` (`Link`).
- `Print Settings`: `compact_item_print` (`Check`), `print_uom_after_quantity` (`Check`), `print_taxes_with_zero_amount` (`Check`).

#### Tổng hợp 102 `Property Setter` hiện có (**`LIVE VERIFIED`**)

Toàn bộ `102` bản ghi `Property Setter` trên site đều là cấu hình chuẩn tự sinh bởi ERPNext Setup/Settings (không có tùy biến nghiệp vụ ngoài luồng), phân bổ theo nhóm trường chính:
- Làm tròn & viết số bằng chữ trên các chứng từ mua/bán (`in_words`: 16, `rounded_total`: 16, `base_rounded_total`: 16, `disable_rounded_total`: 8).
- Hiển thị trường mã vạch (`scan_barcode`: 12, `barcode`: 8, `Item.barcodes`: 1) do `Stock Settings.show_barcode_field = 1`.
- Hiển thị `tax_id` trên `Sales Order`, `Delivery Note`, `Sales Invoice` (6).
- Quy tắc đặt tên `naming_series` / `item_code` trên `Item`, `Customer`, `Supplier` (8).
- Cột hiển thị danh sách `Sales Order` (`customer_name`, `delivery_date`, `grand_total`, `status`, `per_delivered`, `per_billed`: 6).
- Ẩn `additional_discount_account` / `discount_account` trên `Sales Invoice` & `Sales Invoice Item` (4) do `enable_discount_accounting = 0`, và khóa `Packed Item.rate` (`read_only=1`: 1).

---

## 5. Quyền API thực tế của tài khoản tích hợp

### 5.1. Danh sách tài khoản trên ERPNext & Xác định tài khoản tích hợp

| Tài khoản (`User`) | `enabled` | `user_type` | Có `api_key` | Vai trò & Nhận diện | Mức bằng chứng |
|---|---|---|---|---|---|
| **`Administrator`** | `1` | `System User` | **Có (`1`)** | 50 roles (toàn quyền siêu quản trị). **Khớp cặp khóa đang lưu trong `.env` (sau khi loại ký tự `#` dẫn đầu ở bộ nhớ tạm để gọi `GET /api/method/frappe.auth.get_logged_user` — trả `200 OK`, `"Administrator"`, `76.4 ms`).** | **`LIVE VERIFIED`** |
| `huynhlehoaibao23@gmail.com` | `1` | `System User` | **Có (`1`)** | 46 roles (bao gồm `System Manager`, `Stock Manager`, `Sales Manager`, `Sales Master Manager`, `Item Manager`, `Accounts Manager`, `Delivery Manager`, `Script Manager`, `Purchase Manager`...). | **`LIVE VERIFIED`** |
| `Guest` | `1` | `Website User` | Không (`0`) | Tài khoản khách ẩn danh mặc định của Frappe. | **`LIVE VERIFIED`** |

> **Phát hiện thực tế về nguồn cấu hình kết nối (`.env` vs CSDL động `cau_hinh_bi_mat`):**
> 1. **`LIVE VERIFIED` (`.env` cục bộ — không in giá trị bí mật):** Hiện tại trong `.env`, 3 biến `ERPNEXT_URL`, `ERPNEXT_API_KEY`, `ERPNEXT_API_SECRET` đều đang có ký tự `#` đặt ngay sau dấu `=` (`ERPNEXT_URL=#http://localhost:8080`, `ERPNEXT_API_KEY=#<15 ký tự>`, `ERPNEXT_API_SECRET=#<15 ký tự>`). Với cú pháp này, `pydantic-settings` đọc nguyên chuỗi bắt đầu bằng `#` (không coi là rỗng) và gọi trực tiếp bằng giá trị thô đó sẽ gặp `401 Unauthorized` (`67.2 ms`). Khi bỏ ký tự `#` dẫn đầu trong bộ nhớ tạm (không sửa tệp `.env`), cặp khóa xác thực thành công là tài khoản **`Administrator`**.
> 2. **`UNVERIFIED` (CSDL động trên `marketing_agent`):** Sau KN-02.1, `NguonErpNext` đọc cấu hình ưu tiên từ CSDL động (`cau_hinh_dong` / `cau_hinh_bi_mat`) trước khi rơi về `.env` (`CONFIG / CODE EVIDENCE` — `agent/erp/erpnext.py:164-176`). Do tuân thủ quy tắc an toàn **không truy vấn CSDL production `marketing_agent`**, giá trị `ERPNEXT_URL` và danh tính cặp khóa đang lưu trong `marketing_agent.cau_hinh_bi_mat` (nếu có) là **`UNVERIFIED`**. Tuy nhiên, vì site ERPNext `localhost` chỉ có đúng **2 tài khoản có `api_key`** (`Administrator` và `huynhlehoaibao23@gmail.com`), ma trận quyền ở Mục 5.2 bao phủ **100% các tài khoản API có thể đang được dùng**.
> 3. **Chưa có tài khoản dịch vụ tích hợp riêng biệt** (dedicated integration user theo nguyên tắc đặc quyền tối thiểu) trên site ERPNext hiện tại (`LIVE VERIFIED`).

### 5.2. Ma trận quyền thực tế trên 21 DocType trọng yếu (**`LIVE VERIFIED`**)

Kiểm tra trực tiếp qua `frappe.permissions.get_doc_permissions(frappe.new_doc(dt), user=u)` trên site đang chạy (không tạo/lưu chứng từ; kết hợp xác nhận `Custom DocPerm = 0`):

| DocType | Submittable | `Administrator` (`R/C/W/Sub/Can/Del/Am`) | `huynhlehoaibao23@gmail.com` (`R/C/W/Sub/Can/Del/Am`) |
|---|---|---|---|
| `Item` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Item Price` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Price List` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Pricing Rule` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Coupon Code` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Bin` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | **`1 / 0 / 0 / 0 / 0 / 0 / 0`** *(chỉ đọc)* |
| `Warehouse` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Batch` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Serial and Batch Bundle` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 0` |
| `Stock Entry` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Stock Reconciliation` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Stock Reservation Entry` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 0` |
| `Sales Order` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Delivery Note` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Sales Invoice` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Payment Entry` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 1` |
| `Customer` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Address` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Contact` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Custom Field` | Không | `1 / 1 / 1 / 1* / 1* / 1 / 1*` | `1 / 1 / 1 / 0 / 0 / 1 / 0` |
| `Shipment` | **Có** | `1 / 1 / 1 / 1 / 1 / 1 / 1` | `1 / 1 / 1 / 1 / 1 / 1 / 0` |

*Ghi chú: `R=read, C=create, W=write, Sub=submit, Can=cancel, Del=delete, Am=amend`. Với `Administrator`, Frappe trả `1` cho mọi cờ quyền (`1*` trên DocType không submittable chỉ mang nghĩa vượt kiểm tra phân quyền, không biến DocType thành submittable).*

### 5.3. Xác minh gọi REST API thực tế chỉ đọc qua HTTP (`http://localhost:8080`) (**`LIVE VERIFIED`**)

Thực hiện bằng token `Administrator` (chỉ gọi HTTP `GET`, không tạo/sửa/submit/cancel bất kỳ chứng từ nào):

| Endpoint REST (`GET`) | HTTP Status | Độ trễ đo được | Kết quả thực tế |
|---|---|---|---|
| `/api/method/ping` *(không auth)* | `200` | `129.4 ms` | `{"message": "pong"}` |
| `/api/method/frappe.auth.get_logged_user` | `200` | `76.4 ms` | `"Administrator"` |
| `/api/resource/Item` (`disabled=0, is_sales_item=1`) | `200` | `69.8 ms` | `13` bản ghi |
| `/api/resource/Bin` (`warehouse="Cửa hàng - CAT"`) | `200` | `13.8 ms` | `13` bản ghi |
| `/api/resource/Item Price` (`Bán hàng tiêu chuẩn`, `selling=1`) | `200` | `10.0 ms` | `26` bản ghi |
| `/api/resource/Custom Field` (`dt="Sales Order"`) | `200` | `12.1 ms` | `5` bản ghi |
| `/api/resource/Sales Order` | `200` | `9.8 ms` | `8` bản ghi |
| `/api/resource/Batch` (`fields=["name","expiry_date","batch_qty"]`) | `200` | `8.5 ms` | `0` bản ghi *(không bị lỗi 417)* |
| `/api/resource/Stock Settings/Stock Settings` | `200` | `52.3 ms` | Đọc đầy đủ Single Doc |
| `/api/resource/Selling Settings/Selling Settings` | `200` | `9.7 ms` | Đọc đầy đủ Single Doc |

---

## 6. Cấu hình Stock Reservation, Stock Settings, Selling Settings, Warehouse và Price List

Toàn bộ giá trị trong Mục 6 đều **`LIVE VERIFIED`** trực tiếp trên site `localhost`.

### 6.1. Stock Reservation & `Stock Settings` (**`LIVE VERIFIED`**)

| Trường `Stock Settings` | Giá trị thực tế | Ý nghĩa hiện hành |
|---|---|---|
| **`enable_stock_reservation`** | **`0` (Tắt)** | Chức năng *Stock Reservation Entry* (giữ tồn kho chuyên biệt của v15) hiện **chưa bật**. |
| `allow_partial_reservation` | `1` (Bật) | Cho phép giữ hàng một phần (chỉ có hiệu lực khi `enable_stock_reservation = 1`). |
| `auto_reserve_serial_and_batch` | `1` (Bật) | Tự động chọn lô/seri khi giữ hàng (khi reservation bật). |
| `auto_reserve_stock_for_sales_order_on_purchase` | `0` (Tắt) | Không tự động giữ hàng theo đơn mua gắn Sales Order. |
| `allow_negative_stock` | `0` (Tắt) | Không cho phép xuất kho âm. |
| `allow_negative_stock_for_batch` | `0` (Tắt) | Không cho phép tồn lô âm. |
| `default_warehouse` | `"Cửa hàng - CAT"` | Kho mặc định cho giao dịch kho. |
| `item_naming_by` | `"Item Code"` | Định danh sản phẩm bằng mã SKU (`item_code`). |
| `stock_uom` | `"Số"` | Đơn vị tính tồn kho mặc định (bản dịch tiếng Việt của `Nos`). |
| `valuation_method` | `"FIFO"` | Phương pháp định giá tồn kho. |
| `pick_serial_and_batch_based_on` | `"FIFO"` | Thứ tự chọn lô/seri mặc định là `FIFO` (chưa đặt `"Expiry"` / FEFO). |
| `use_serial_batch_fields` | `1` (Bật) | Bật dùng trường `batch_no`/`serial_no` trực tiếp bên cạnh Serial & Batch Bundle. |
| `auto_create_serial_and_batch_bundle_for_outward` | `1` (Bật) | Tự động tạo Serial and Batch Bundle khi xuất kho. |
| `disable_serial_no_and_batch_selector` | `0` (Tắt) | Không tắt hộp thoại chọn lô/seri trên Desk. |
| `do_not_use_batchwise_valuation` | `0` (Tắt) | Cho phép định giá theo lô. |
| `do_not_update_serial_batch_on_creation_of_auto_bundle` | `1` (Bật) | Giữ nguyên trường lô/seri khi tự tạo bundle. |
| `naming_series_prefix` | `"BATCH-"` | Tiền tố mã lô (với `use_naming_series = 0`). |
| `auto_insert_price_list_rate_if_missing` | `1` (Bật) | Tự tạo `Item Price` nếu giao dịch có giá mà bảng giá chưa có. |
| `update_price_list_based_on` | `"Rate"` | Cập nhật bảng giá dựa theo `Rate`. |
| `update_existing_price_list_rate` | `0` (Tắt) | Không tự ghi đè `Item Price` đã có. |
| `over_delivery_receipt_allowance` | `0.0` | Không cho phép giao/nhận vượt quá số lượng đơn hàng. |
| `show_barcode_field` | `1` (Bật) | Hiển thị trường quét mã vạch. |
| `stock_frozen_upto` / `stock_frozen_upto_days` | `null` / `0` | Chưa khóa sổ tồn kho. |
| `stock_auth_role` | `null` | Chưa đặt vai trò ngoại lệ cho khóa sổ kho. |

### 6.2. `Selling Settings` (**`LIVE VERIFIED`**)

| Trường `Selling Settings` | Giá trị thực tế | Ý nghĩa hiện hành |
|---|---|---|
| `selling_price_list` | `"Bán hàng tiêu chuẩn"` | Bảng giá bán mặc định. |
| `cust_master_name` | `"Customer Name"` | Đặt mã `Customer` theo tên khách hàng (không theo naming series). |
| **`customer_group`** | **`null`** | Chưa đặt nhóm khách mặc định trong `Selling Settings`. |
| **`territory`** | **`""` (rỗng)** | Chưa đặt khu vực mặc định trong `Selling Settings`. |
| `so_required` | `"No"` | Không bắt buộc có Sales Order trước Delivery Note / Sales Invoice. |
| `dn_required` | `"No"` | Không bắt buộc có Delivery Note trước Sales Invoice. |
| `editable_price_list_rate` | `0` (Tắt) | Không cho sửa trực tiếp `price_list_rate` trên dòng chứng từ bán. |
| `validate_selling_price` | `0` (Tắt) | Chưa bật kiểm tra chặn giá bán thấp hơn giá vốn/giá mua. |
| `maintain_same_sales_rate` | `0` (Tắt) | Không khóa đồng nhất đơn giá xuyên suốt SO → DN → SI (`maintain_same_rate_action = "Stop"`). |
| `fallback_to_default_price_list` | `0` (Tắt) | Không tự rơi về bảng giá mặc định khi bảng giá đang chọn thiếu giá. |
| `allow_negative_rates_for_items` | `0` (Tắt) | Không cho đơn giá âm. |
| `allow_zero_qty_in_sales_order` | `0` (Tắt) | Không cho số lượng `0` trên Sales Order. |
| `allow_multiple_items` | `1` (Bật) | Cho phép cùng 1 `item_code` xuất hiện nhiều dòng trên cùng chứng từ bán. |
| `dont_reserve_sales_order_qty_on_sales_return` | `0` (Tắt) | Mặc định khi trả hàng vẫn tuân theo xử lý chuẩn đối với số lượng giữ trên SO. |
| `enable_discount_accounting` | `0` (Tắt) | Chưa bật hạch toán riêng tài khoản chiết khấu. |
| `set_zero_rate_for_expired_batch` | `0` (Tắt) | Không tự đặt giá `0` cho lô hết hạn. |
| `sales_update_frequency` | `"Each Transaction"` | Cập nhật thống kê bán hàng theo từng giao dịch. |

### 6.3. Công ty, `Warehouse` và `Price List` (**`LIVE VERIFIED`**)

#### Công ty (`Company`)

| `name` | `abbr` | `default_currency` | `country` |
|---|---|---|---|
| `CSKHAgent` | `CAT` | `VND` | `Vietnam` |

#### Danh sách `Warehouse` (5 kho)

| `name` | `warehouse_name` | `is_group` | `disabled` | `parent_warehouse` | Số dòng `Bin` thực tế |
|---|---|---|---|---|---|
| `Tất cả các kho hàng - CAT` | Tất cả các kho hàng | `1` | `0` | `null` | `0` |
| **`Cửa hàng - CAT`** *(kho đang dùng)* | Cửa hàng | `0` | `0` | `Tất cả các kho hàng - CAT` | **`13`** |
| `Hàng chuyển đi - CAT` | Hàng chuyển đi | `0` | `0` | `Tất cả các kho hàng - CAT` | `0` |
| `Hoàn thành Hàng - CAT` | Hoàn thành Hàng | `0` | `0` | `Tất cả các kho hàng - CAT` | `0` |
| `Đang trong tiến độ hoàn thành - CAT` | Đang trong tiến độ hoàn thành | `0` | `0` | `Tất cả các kho hàng - CAT` | `0` |

#### Danh sách `Price List` (2 bảng giá)

| `name` | `currency` | `enabled` | `selling` | `buying` | `price_not_uom_dependent` | Số `Item Price` thực tế |
|---|---|---|---|---|---|---|
| **`Bán hàng tiêu chuẩn`** *(đang dùng)* | `VND` | `1` | `1` | `0` | `0` | **`26`** (13 SKU) |
| `Mua hàng mặc định` | `VND` | `1` | `0` | `1` | `0` | `0` |

#### Đối chiếu với cờ cấu hình phía ứng dụng CSKH (`CONFIG / CODE EVIDENCE` — `.env`)

- `ERP_LOAI=erpnext`, `ERP_MA_KHO=Cửa hàng - CAT`, `ERP_PRICELIST=Bán hàng tiêu chuẩn` (trùng khớp tên thật trên ERPNext).
- `ERP_NHOM_KHACH=""`, `ERP_KHU_VUC_KHACH=""` (khi tạo `Customer`, `NguonErpNext._nhom_la()` tự truy vấn nhóm lá đầu tiên có `is_group=0` từ ERPNext).
- `ERP_GHI_DON=true`, `ERP_SUBMIT_DON=false`, `ERP_NGAY_GIAO_SAU=3`, `ERP_TTL_TON=60.0`, `ERP_HAN_CHO_GIAY=4.0`, `ERP_NGAT_MACH_GIAY=30.0`.

---

## 7. Khả năng tạo hoặc sử dụng môi trường ERPNext kiểm thử độc lập

### 7.1. Tài nguyên Docker liên quan ERPNext đang tồn tại trên máy (**`LIVE VERIFIED`**)

1. **Local Docker image cache đã có sẵn toàn bộ ảnh đúng digest:** `frappe/erpnext@sha256:3dbb54ee...` (v15 / `15.120.0`), `mariadb@sha256:553351e2...`, `redis@sha256:d0c875bd...`, `nginx@sha256:72ba65eb...`. Không cần tải lại ảnh `frappe/erpnext` và đảm bảo khớp tuyệt đối phiên bản schema/migration.
2. **Stack đang hoạt động (`nexterp`):** 5 container (`erpnext-proxy`, `erpnext-web`, `erpnext-db`, `erpnext-redis-cache`, `erpnext-redis-queue`), 4 volume (`nexterp_erpnext_db_data`, `nexterp_erpnext_sites_data`, `nexterp_erpnext_assets_data`, `nexterp_erpnext_apps_data`), bind cổng `127.0.0.1:8080`.
3. **Stack đã dừng tồn tại sẵn trên máy (`erpnext-company-a`):** 11 container ở trạng thái `Exited` từ 2–5 tuần trước (bố cục `frappe_docker` đầy đủ gồm `db`, `redis-cache`, `redis-queue`, `configurator`, `create-site`, `backend`, `websocket`, `queue-default`, `queue-long`, `scheduler`, `frontend`), có 4 volume riêng (`erpnext-company-a_db-data`, `erpnext-company-a_logs`, `erpnext-company-a_redis-queue-data`, `erpnext-company-a_sites`). Nguồn gốc dữ liệu, cổng lắng nghe và phiên bản chính xác bên trong các volume của `erpnext-company-a` là **`UNVERIFIED`** (không khởi động container trong quá trình kiểm tra chỉ đọc).
4. **Volume lẻ còn sót:** `aiagent_mar_erpnext_db_data` (nội dung **`UNVERIFIED`**).

### 7.2. Đánh giá kỹ thuật các phương án lập môi trường ERPNext kiểm thử độc lập

| Phương án | Mức độ cô lập dữ liệu khỏi `nexterp` | Worker / Scheduler | Ràng buộc kỹ thuật cần lưu ý |
|---|---|---|---|
| **A. Dựng Docker Compose stack kiểm thử riêng** (ví dụ project `erpnext-kiemthu`, volume riêng, cổng loopback riêng như `127.0.0.1:8081`, ghim cùng digest `sha256:3dbb54ee...`) | **Cô lập hoàn toàn 100%** (tách riêng MariaDB, Redis, sites, assets, network, port) | Có thể bật đủ `queue-short`, `queue-long`, `scheduler`, `websocket` theo mẫu `trien_khai/docker-compose.erpnext.yml` | Khả thi ngay trên máy cục bộ bằng ảnh cache sẵn. Có thể khởi tạo site trắng (`bench new-site`) hoặc khôi phục từ bản `bench backup --with-files` của `nexterp` (tham khảo quy trình giữ `encryption_key` của `ERP.nhap()` trong `scripts/cua_hang.py`, không ghi đè vào `nexterp`). Không được dùng lại `container_name` cứng (`erpnext-web`, `erpnext-db`...) của `docker-compose.erpnext.yml`. |
| **B. Tạo site thứ hai trong cùng stack `nexterp` hiện tại** (`bench new-site`) | **Không cô lập hoàn toàn** (dùng chung container MariaDB `erpnext-db`, chung Redis, chung volume `nexterp_erpnext_sites_data`) | **Thiếu** (stack `nexterp` không chạy worker/scheduler/websocket) | `nginx.erpnext.conf` đang ép cứng `proxy_set_header X-Frappe-Site-Name localhost;` nên không định tuyến được site thứ hai nếu không sửa cấu hình nginx của môi trường hiện có. Nguy cơ thao tác nhầm site hoặc ảnh hưởng tài nguyên chung cao hơn Phương án A. |
| **C. Tái sử dụng stack đã dừng `erpnext-company-a`** | Cô lập volume với `nexterp` | Có sẵn đầy đủ container `queue-default`, `queue-long`, `scheduler`, `websocket` | Trạng thái dữ liệu và phiên bản bên trong `erpnext-company-a_*` hiện là **`UNVERIFIED`** (image ghi tag `frappe/erpnext:v15`, chưa chắc trùng digest `sha256:3dbb54ee...` với `nexterp`); cần kiểm tra xem có dữ liệu quan trọng không trước khi bật hoặc dọn bỏ. |

- **Khả năng ghép nối kiểm thử an toàn với ứng dụng CSKH (`CONFIG / CODE EVIDENCE`):**
  - CSDL kiểm thử của ứng dụng (`kiemthu` trên PostgreSQL cổng `5433`) hoàn toàn tách khỏi `marketing_agent`.
  - Hai script tiện ích `scripts/cau_hinh_erpnext_van_don.py` và `scripts/kiem_thu_erpnext_van_don.py` đã có chốt an toàn chỉ cho phép ghi khi host thuộc `{127.0.0.1, localhost, ::1}`. Do đó, một stack ERPNext kiểm thử lắng nghe trên cổng loopback riêng (ví dụ `127.0.0.1:8081`) tương thích trực tiếp với luồng kiểm thử tích hợp mà không đụng tới cổng `127.0.0.1:8080` của `nexterp`.

---

## 8. Commit, tag mã nguồn ERPNext/Frappe và Docker Image Digest

| Thành phần | Version | Branch / Tag | Commit Hash / Image Digest | Nguồn & Mức bằng chứng |
|---|---|---|---|---|
| **ERPNext** | `15.120.0` | `v15.120.0` | `945e825bee3d0d645f6cb59bcaab90fcbfb98ce3` | `sites/apps.json` (`is_repo: true`) trong `erpnext-web` — **`LIVE VERIFIED`** |
| **Frappe Framework** | `15.118.0` | `null` *(không ghi trong `apps.json`)* | **`UNVERIFIED`** *(trong `sites/apps.json` là `null`; thư mục `.git` đã được lược khỏi official Docker image; OCI image labels = `null`)* | `sites/apps.json` & `docker image inspect` — Phiên bản `15.118.0` **`LIVE VERIFIED`**, commit hash **`UNVERIFIED`** |
| **Docker Image `frappe/erpnext`** | tag gốc `v15` | — | `sha256:3dbb54eeb910672c145d913c543feebb5e819e0f6c2071570894a73b5984de1a` | Container `erpnext-web`, `docker-compose.erpnext.yml`, `trien_khai/docker-compose.erpnext.yml` — **`LIVE VERIFIED`** |
| **Docker Image `mariadb`** | tag gốc `10.6` | — | `sha256:553351e202c5f01c9e703d7d1d2b037a0aedb43c4fed79b3615d9183655f02c5` | Container `erpnext-db`, cả hai compose — **`LIVE VERIFIED`** |
| **Docker Image `redis`** | tag gốc `6.2-alpine` | — | `sha256:d0c875bdacfb5c4d2c2d9124de3f53cee1dc9ceff8936bd459fabc135cb33015` | `erpnext-redis-cache/queue`, cả hai compose — **`LIVE VERIFIED`** |
| **Docker Image `nginx`** | tag gốc `alpine` | — | `sha256:72ba65eb42c10344912a84ff42408db7d34f2feb642204570ab8fc5ffd29f1d3` | `erpnext-proxy`, `docker-compose.erpnext.yml` — **`LIVE VERIFIED`** |

---

## 9. Tóm tắt các mục `UNVERIFIED` & Dữ kiện thực tế đầu vào cho bước tiếp theo

### 9.1. Danh sách các mục `UNVERIFIED`

1. **Cấu hình động lưu trong CSDL production `marketing_agent` (`cau_hinh_bi_mat` / `cau_hinh_dong`):** Không truy vấn trực tiếp để tuân thủ quy tắc an toàn CSDL production; do đó chưa xác minh URL/tài khoản API nào đang được ghi đè tại tầng CSDL production (trên site ERPNext `localhost` chỉ tồn tại 2 user có `api_key` là `Administrator` và `huynhlehoaibao23@gmail.com`).
2. **Trạng thái thực tế của môi trường VPS (`cskh-erp`):** Chỉ có bằng chứng cấu hình từ `trien_khai/docker-compose.erpnext.yml` và `scripts/cua_hang.py`, chưa kiểm tra trực tiếp trên máy chủ VPS.
3. **Commit hash chính xác của `frappe` (`15.118.0`):** Không tồn tại trong `sites/apps.json` (`commit_hash: null`), không có `.git` trong image và OCI image labels là `null`.
4. **Dữ liệu và phiên bản bên trong stack dừng `erpnext-company-a` và volume `aiagent_mar_erpnext_db_data`:** Không khởi động container để bảo toàn nguyên trạng chỉ đọc.

### 9.2. Các dữ kiện thực tế cần ghi nhận làm đầu vào cho SA-01.1 (ERPNext Capability Analysis)

*(Chỉ liệt kê sự kiện đo được trên môi trường hiện tại — chưa đánh giá năng lực và chưa đề xuất kiến trúc.)*

- Môi trường chạy chuẩn **ERPNext `15.120.0` / Frappe `15.118.0`**, không có custom app, không có Server/Client Script, không có Webhook, không có Workflow.
- 5 Custom Field vận chuyển (`custom_shipping_*`) đã được cài sẵn trên `Sales Order` với `allow_on_submit=1`, `read_only=1`, `no_copy=1`.
- Stack dev `nexterp` hiện thiếu `queue-short`, `queue-long`, `scheduler`, `websocket`; các thành phần này chỉ có mặt trong compose VPS (`trien_khai/docker-compose.erpnext.yml`).
- Toàn bộ 13 `Item` hiện chưa bật theo dõi lô/hạn sử dụng (`has_batch_no=0`, `has_expiry_date=0`), `Batch` có 0 bản ghi (nhưng DocType `Batch` trên `15.120.0` vẫn có sẵn trường `batch_qty` và phản hồi REST API `200 OK`).
- Toàn bộ 13 SKU đang có 2 bản ghi `Item Price` lặp cặp `(item_code, price_list)` trong `Bán hàng tiêu chuẩn` (tổng 26 dòng, đều không có `valid_upto`).
- `Stock Settings.enable_stock_reservation = 0`, `pick_serial_and_batch_based_on = "FIFO"`, `allow_negative_stock = 0`; `Selling Settings.customer_group = null`, `territory = ""`, `editable_price_list_rate = 0`, `validate_selling_price = 0`; `.env` đặt `ERP_SUBMIT_DON = false` và cả 8 `Sales Order` hiện có đều là `Draft` (2) hoặc `Cancelled` (6), chưa có đơn `Submitted` nào.
- Tài khoản API xác thực từ bộ khóa `.env` (khi bỏ `#`) là `Administrator` (toàn quyền), chưa có tài khoản dịch vụ tích hợp tách biệt.
- Máy cục bộ đã có sẵn cache Docker image đúng digest, đủ điều kiện dựng một stack ERPNext kiểm thử cô lập hoàn toàn khỏi `nexterp` khi bước thử nghiệm cần thực thi.

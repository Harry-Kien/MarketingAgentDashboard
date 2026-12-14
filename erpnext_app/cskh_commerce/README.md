# `cskh_commerce` — Thin Custom Frappe App (KN-05.2 / B1-Lean)

App Frappe mỏng cài đặt lên ERPNext `15.120.0` / Frappe `15.118.0` mà **không sửa core ERPNext/Frappe**.

## 1. Trách nhiệm (WP-PE-01 & WP-PE-02)

- **Schema & metadata chuẩn (`WP-PE-02` — `schema.py`):**
  - 5 Custom DocType Frappe: `CSKH Promotion Policy`, `CSKH Coupon Usage` (hỗ trợ đối soát merge/unmerge C360 `PG0-03`), `CSKH Stock Discrepancy Event`, `CSKH Promo Target Item`, `CSKH Promo Target Group`.
  - 3 bảng khóa InnoDB nóng có khóa chính đơn/phức hợp: `tabCSKH Idempotency Key`, `tabCSKH Order Lock`, `tabCSKH Stock Hold` (cùng `tabCSKH Break Glass Audit` từ `WP-PE-01`) và 6 composite index phục vụ khóa/kiểm đếm voucher `< 1ms`.
  - Custom Fields trên `Item` (đủ 6 trường tư vấn `SP-10`, không lưu giá/tồn tĩnh), `Customer` (`custom_cskh_contact_id` hỗ trợ 1:N), `Sales Order` (liên kết đơn/C360/KM/giao nhận + 5 trường `custom_shipping_*`), `Sales Order Item` (3 trường tiền tệ nguyên VND) và `Delivery Note` (đơn & RMA).
  - `Property Setter precision=6` cục bộ trên 10 trường đơn giá của `Sales Order Item` và `Delivery Note Item` (`TD-01`, không sửa global `System Settings`).
  - `Stock Settings` (`enable_stock_reservation=1`, `allow_partial_reservation=0`, `allow_negative_stock=0`) và 2 kho chuẩn `WH_MAIN`, `WH_DAMAGED` theo Company (bảo toàn nguyên vẹn kho `POC-WH-*` và 6 bảng `tabGate0*`).
- **Phân quyền tối thiểu (`OPS-01`):**
  - `CSKH Commerce API` (`desk_access=0`, gắn service user cấu hình trong `site_config.json::cskh_commerce_api_users`, không dùng `Administrator`): chỉ đọc trên 5 DocType giao dịch (`Sales Order`, `Stock Reservation Entry`, `Stock Entry`, `Delivery Note`, `Stock Reconciliation`) và DocType khuyến mãi; được tạo/cập nhật có kiểm soát qua Native REST trên `Item`, `Item Price`, `Item Group`, `Brand`, `File`, `Customer`, `Contact`, `Address`.
  - `CSKH Staff Desk` (`desk_access=1`) và toàn bộ vai trò nghiệp vụ Desk mặc định (`Sales/Stock/Item/Accounts/Delivery/Manufacturing/Website User & Manager`): chỉ đọc (`write=create=submit=cancel=delete=amend=import=0`) trên các DocType thương mại/kho/giá/khuyến mãi.
- **Bảo vệ đường ghi & khóa cạnh tranh (`TI-F03`, `GATE0-08`):**
  - `hooks.py` + `guards.py` chặn ghi trực tiếp trên 5 DocType giao dịch, 4 DocType khuyến mãi, `Data Import`, `Bulk Update`, 8 core whitelisted methods của ERPNext và các endpoint Desk Bulk Edit / Bulk Delete / Rename.
  - Mọi thao tác ghi `Item` (`disabled`, thông tin sản phẩm) và `Item Price` (giá bán nguyên VND) qua Native REST đều kích hoạt khóa dùng chung `tabItem -> tabBin (-> tabItem Price) FOR UPDATE` đồng bộ thứ tự với RPC đơn hàng/tồn kho, kèm kiểm tra `modified` tươi chống lost update.
  - Cung cấp 2 Custom RPC mỏng (`set_item_status_atomic`, `set_item_price_atomic`) có `begin_fresh_tx()` và deadlock retry cho thao tác upsert/đổi trạng thái chịu tranh chấp cao.
- **Quy trình khẩn cấp break-glass (`DA-06`):**
  - Ngay cả `Administrator` cũng bị chặn ghi trực tiếp qua HTTP/Desk trên DocType bảo vệ nếu chưa mở phiên break-glass.
  - Mở phiên bằng `cskh_commerce.api.begin_break_glass(reason, ticket_ref, ttl_minutes<=30)` (hoặc `break_glass_context(...)` trên CLI); mọi thay đổi được ghi vào bảng append-only `tabCSKH Break Glass Audit`; kết thúc bằng `end_break_glass(session_id, reconciliation_note)` sau khi đối soát dữ liệu.

## 2. Cài đặt idempotent trên môi trường kiểm thử

```bash
.venv/bin/python -m scripts.setup.cai_dat_cskh_commerce
```

- Script kiểm tra cô lập 5 lớp (`assert_poc_isolation`), cài đặt `cskh_commerce` vào toàn bộ container Python (`backend`, `queue-short`, `queue-long`, `scheduler`) và `configurator`, cấu hình `Custom DocPerm`, vai trò, service user, `site_config.json`, bảng kiểm toán `DA-06` và khởi động lại worker.
- Chạy lại nhiều lần hoàn toàn an toàn (idempotent): không tạo trùng vai trò/quyền/bảng và giữ nguyên API Key/Secret hiện hành (chỉ xoay bí mật khi truyền `--rotate-secrets`).
- Mọi API Key/Secret được lưu ra tệp ngoài repo với quyền `0600` (không đưa vào source code và không in ra terminal).

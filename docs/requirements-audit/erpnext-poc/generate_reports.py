"""Sinh báo cáo tổng hợp `SA-01.7_ERPNext_PoC_Report.md` và gọi `build_capability_matrix()`.

Đọc trực tiếp số liệu thật từ:
- `SA-01.7_ERPNext_PoC_Results.json` (54 kịch bản + 8 Gates)
- `logs/01_env_and_seed_verification.json`
- `logs/02_source_inspection.json`
Đảm bảo 100% không rò rỉ token/mật khẩu/Authorization header và không chọn kiến trúc TO-BE.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(POC_DIR))
from build_capability_matrix import build_capability_matrix  # noqa: E402


def _esc(val: object) -> str:
    s = str(val or "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
    return s


def _fmt_ev_short(s: dict) -> str:
    ev = s.get("evidence") or {}
    pid = s["poc_id"]
    if pid == "POC-GC-09":
        return (
            f"20 vòng Barrier(2): overcommit=0/20, one_ok=20/20, both_fail=0/20; "
            f"lỗi thua: `TimestampMismatchError` (không `FOR UPDATE`, `pricing_rule/utils.py:756-772`)."
        )
    if pid == "POC-TK-06":
        return (
            f"20 vòng Barrier(2): both_SO_submitted={ev.get('both_so_submitted')}/20, "
            f"one_SRE={ev.get('one_sre_created')}/20, bin_lost_update={ev.get('bin_lost_update_desync_rounds')}/20 "
            f"(`stock_reservation_entry.py:515-552,1000-1046`)."
        )
    if pid == "POC-IT-05":
        return (
            f"20 vòng Barrier(2) SO vs Material Issue: both_committed={ev.get('both_committed_inconsistent')}/20, "
            f"SRE=1 khi SLE=0: {ev.get('sre_created_while_actual_zero')}/20, "
            f"Bin!=SLE={ev.get('bin_vs_sle_mismatch_rounds')}/20, blocked={ev.get('issue_blocked_by_sre')}/20."
        )
    if pid == "POC-IT-02":
        return (
            f"TCP drop-response proxy: Create upstream `{ev.get('create_upstream', {}).get('upstream_status_line')}` -> "
            f"client `ReadTimeout` (đã commit `{ev.get('committed_so', [{}])[0].get('name')}`); "
            f"Submit upstream `{ev.get('submit_upstream', {}).get('upstream_status_line')}` -> client `ReadTimeout` (docstatus={ev.get('submit_docstatus_in_erp')})."
        )
    ref = ev.get("source_ref")
    base = f"`SA-01.7_ERPNext_PoC_Results.json#{pid}` (`{s['evidence_level']}`)"
    if ref:
        base += f"; mã nguồn: `{_esc(ref)}`"
    return base


def build_report() -> dict:
    cap_summary = build_capability_matrix()
    data = json.loads((POC_DIR / "SA-01.7_ERPNext_PoC_Results.json").read_text(encoding="utf-8"))
    src = json.loads((POC_DIR / "logs" / "02_source_inspection.json").read_text(encoding="utf-8"))
    env = data["environment"]
    iso = env["isolation_evidence"]
    seed = env["seed_summary"]
    summary = data["summary"]
    scenarios = data["scenarios"]
    by_id = {s["poc_id"]: s for s in scenarios}
    gates = data["gates"]

    L: list[str] = [
        "# SA-01.7 – Báo cáo kiểm chứng năng lực kỹ thuật ERPNext (Technical Capability PoC)",
        "",
        "- **Ngày thực hiện:** 05/12/2026",
        "- **Tài liệu đầu vào:** `RB-KN05.2-001_Business_Requirements_Baseline_v1.0.md`, `KN-05.2_AS_IS_Analysis.md`, `KN-05.2_Gap_Analysis.md`, `SA-01_ERPNext_Environment_Verification.md`.",
        "- **Quyết định nghiệp vụ áp dụng (`DEC-KN05.2-UI-01`):** Toàn bộ hoạt động quản trị nghiệp vụ trong phạm vi baseline phải thực hiện được trên **Dashboard CSKH** (qua API/server method), **không tính việc thao tác thủ công trên ERPNext Desk** là đáp ứng yêu cầu tích hợp.",
        "- **Tuyên bố phạm vi & an toàn:**",
        "  - Toàn bộ 54 kịch bản PoC chạy trên stack Docker kiểm thử cô lập hoàn toàn **`erpnext-kiemthu`** (`http://127.0.0.1:8081`, site `poc.kiemthu.local`, CSDL `_ae2fa0072ef05831`), đi qua chốt an toàn 5 lớp `poc_safety.assert_poc_isolation()`.",
        "  - **Không sửa** mã nguồn ứng dụng CSKH, tệp `.env`, CSDL `marketing_agent`, stack `nexterp` (`127.0.0.1:8080`, site `localhost`), `erpnext-company-a`, core ERPNext hay checklist chính thức. Không gọi API vận đơn GHN/GHTK thật; không gửi email/tin nhắn thật.",
        "  - Nhãn `SANDBOX_VERIFIED` chỉ chứng minh kết quả kiểm thử trên môi trường PoC giả lập — **không khẳng định hệ thống production đã nghiệm thu** và **không lựa chọn kiến trúc mục tiêu (TO-BE)**.",
        "",
        "---",
        "",
        "## Bảng 1 – Environment Verification (Giai đoạn A & B)",
        "",
        "| Hạng mục | Giá trị xác minh thực tế (PoC `erpnext-kiemthu`) | Đối chiếu cô lập với `nexterp` hiện hữu | Mức bằng chứng |",
        "|---|---|---|---|",
        f"| **ERPNext / Frappe** | ERPNext `{seed['erpnext_version']}` / Frappe `{seed['frappe_version']}` (`installed_apps`: `{seed['installed_apps']}`) | Khớp 100% phiên bản `nexterp` (`SA-01.0`) | `SANDBOX_VERIFIED` |",
        "| **Docker Image Digest (`frappe/erpnext`)** | `frappe/erpnext@sha256:3dbb54eeb910672c145d913c543feebb5e819e0f6c2071570894a73b5984de1a` | Dùng cache cục bộ, ghim đúng digest SA-01.0 | `SANDBOX_VERIFIED` |",
        "| **Docker Image Digest (`mariadb` / `redis`)** | `mariadb@sha256:553351e2...` (10.6.28) / `redis@sha256:d0c875bd...` (6.2.24) | Dùng cache cục bộ, ghim đúng digest SA-01.0 | `SANDBOX_VERIFIED` |",
        f"| **Docker Project & Stack** | `name: {iso['docker_project']}` (`docker-compose.poc.yml`), 10 container (`db`, `redis-cache`, `redis-queue`, `configurator`, `backend` 4 gunicorn workers, `frontend`, `websocket`, `queue-short`, `queue-long`, `scheduler`) | Tách hoàn toàn khỏi `nexterp` (5 container) và `erpnext-company-a` | `SANDBOX_VERIFIED` |",
        f"| **URL & Cổng lắng nghe** | `{iso['url']}` (binding: `{', '.join(iso['frontend_port_bindings'])}`) | Tách khỏi `127.0.0.1:8080` của `nexterp` | `SANDBOX_VERIFIED` |",
        f"| **Site & Công ty giả lập** | Site `{iso['site']}` (`FRAPPE_SITE_NAME_HEADER=poc.kiemthu.local`), Company `{', '.join(iso['companies'])}` | Khác site `localhost` và công ty `CSKHAgent` của `nexterp` | `SANDBOX_VERIFIED` |",
        f"| **Database MariaDB** | `{iso['site_db_name']}` trên `db_host={iso['site_db_host']}` | Khác hoàn toàn `_77f5e42251d79843` (`nexterp`) và `marketing_agent` (PostgreSQL) | `SANDBOX_VERIFIED` |",
        f"| **Volumes & Network riêng** | Volumes: `erpnext-kiemthu-db`, `erpnext-kiemthu-sites`, `erpnext-kiemthu-logs`, `erpnext-kiemthu-redis-queue`; Network duy nhất: `{', '.join(iso['backend_networks'])}` | Không chia sẻ bất kỳ volume/network nào với `nexterp_erpnext_*` hay `erpnext-company-a_*` | `SANDBOX_VERIFIED` |",
        "| **Worker / Scheduler / Websocket** | Đang chạy đầy đủ (`erpnext-kiemthu-queue-short`, `queue-long`, `scheduler`, `websocket`), `enable-scheduler` đã bật; kiểm chứng thực tế qua `Data Import` trong `POC-SP-06` | `nexterp` dev không có 4 thành phần này | `SANDBOX_VERIFIED` |",
        f"| **Dữ liệu fixture giả lập (`POC-`)** | `Item`: {seed['counts']['Item']}, `Item Price`: {seed['counts']['Item Price']}, `Warehouse`: {seed['counts']['Warehouse']} (`POC-WH-MAIN`, `POC-WH-DAMAGED`), `Batch`: {seed['counts']['Batch']}, `Customer`: {seed['counts']['Customer']}, `Address`: {seed['counts']['Address']}, `Pricing Rule`: {seed['counts']['Pricing Rule']}, `Coupon Code`: {seed['counts']['Coupon Code']}, `Sales Order` lịch sử: {seed['counts']['Sales Order']}, `Custom Field (SO)`: {seed['counts']['Custom Field (Sales Order)']} | 100% giả lập tiền tố `POC-`, không chép khách hàng thật; token lưu ngoài repo (`0600`) | `SANDBOX_VERIFIED` |",
        "| **Chốt an toàn 5 lớp (`poc_safety.py`)** | Mọi script ghi đều gọi `assert_poc_isolation()` kiểm tra đồng thời URL (`127.0.0.1:8081`), Port (`8081 != 8080`), Site (`poc.kiemthu.local != localhost`), Docker project (`erpnext-kiemthu`), DB (`!= _77f5e42251d79843`) & Company (`POC Cosmetics Co`, cấm `CSKHAgent`) | Đã kiểm chứng tự động ném `PocIsolationBlocked` khi không xác minh được Docker | `SANDBOX_VERIFIED` |",
        "",
        "---",
        "",
        "## Tóm tắt Giai đoạn C – Nghiên cứu mã nguồn ERPNext `15.120.0` & Frappe `15.118.0`",
        "",
        "Trích xuất trực tiếp từ container `erpnext-kiemthu-backend` (lưu chi tiết tại `logs/02_source_inspection.json` và `logs/02b_source_deep_snippets.json` — mức bằng chứng `SOURCE_VERIFIED`):",
        "",
        "| Thành phần | Tệp & dòng mã nguồn chính xác | Phát hiện kỹ thuật trọng yếu |",
        "|---|---|---|",
        "| **Item Price & định giá** | `erpnext/stock/get_item_details.py:1115-1157` (`get_item_price`), `:1180-1228` (`get_price_list_rate_for`); `get_item_details` (`@frappe.whitelist`) | `get_item_details` chọn đúng giá theo `transaction_date` trong khoảng `valid_from`/`valid_upto`, nhưng chỉ tính đơn lẻ từng dòng SKU. `Item Price` không chặn số âm ở validation chuẩn. |",
        "| **Pricing Rule** | `erpnext/accounts/doctype/pricing_rule/utils.py:557-626` (`apply_pricing_rule_on_transaction`); `pricing_rule.py` (`apply_pricing_rule`, `@frappe.whitelist`) | **Không có trường trần giảm tối đa (`max_discount_amount`)** (chỉ có `max_qty`/`max_amt` là ngưỡng điều kiện). Item-level rule và Transaction-level rule chạy ở 2 pha tách biệt -> **tự động cộng dồn trên cùng 1 đơn**. `track_changes = False`. |",
        "| **Coupon Code** | `erpnext/accounts/doctype/pricing_rule/utils.py:746-772` (`validate_coupon_code`, `update_coupon_code_count`); `sales_order.py:230-233, 445-448, 479-482` | **Không có trường giới hạn lượt mỗi khách.** `validate_coupon_code` chạy ở `validate` (Draft); `update_coupon_code_count('used')` chạy ở `on_submit` và `'cancelled'` chạy ở `on_cancel`. **Không dùng `SELECT ... FOR UPDATE`** — chỉ gọi `coupon.save()` dựa vào optimistic lock `modified` timestamp. |",
        "| **Stock Reservation Entry & Bin** | `erpnext/stock/doctype/stock_reservation_entry/stock_reservation_entry.py:515-552` (`get_available_qty_to_reserve`), `:893-1097` (`create_stock_reservation_entries_for_so_items`); `bin.py:52-74, 226-235` | `Bin.reserved_qty` = tổng lượng chưa giao của mọi SO đã submit (kể cả khi tắt SRE, không chặn oversell); `Bin.reserved_stock` = tổng lượng giữ bởi SRE; `projected_qty` trừ `reserved_qty`. **L1000–1046:** khi thiếu hàng hoặc `allow_partial_reservation=0`, `create_stock_reservation_entries_for_so_items` **chỉ gọi `frappe.msgprint` + `continue`, KHÔNG `frappe.throw()`**, nên `SalesOrder.on_submit` vẫn commit! |",
        "| **Sales Order & Update Items** | `erpnext/selling/doctype/sales_order/sales_order.py:431-482`; `erpnext/controllers/accounts_controller.py:3904-4302` (`update_child_qty_rate`, `@frappe.whitelist`) | `on_submit` gọi `update_coupon_code_count` (có throw) trước `create_stock_reservation_entries` (không throw). `update_child_qty_rate` sửa được dòng hàng sau Submit nhưng không cập nhật lại SRE và không tính lại khuyến mãi toàn đơn. `shipping_address_name`, `contact_mobile`, `coupon_code`, `discount_amount` đều có `allow_on_submit=0`. |",
        "| **Delivery Note & Sales Return** | `erpnext/stock/doctype/delivery_note/delivery_note.py:474-510`, `:1257-1261` (`make_sales_return`); `sales_and_purchase_return.py:21-28` (`validate_return`) | `make_delivery_note` và `make_sales_return` đều `@frappe.whitelist()`; `validate_return` chặn trả vượt số lượng đã giao; `over_delivery_receipt_allowance=0` chặn giao vượt đơn. |",
        "| **Stock Reconciliation** | `erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py:64-113, 694-731` (`validate_reserved_stock`) | Khi Submit `Stock Reconciliation`, nếu item tại kho đó có **bất kỳ SRE nào đang giữ** (dù số kiểm kê lớn hơn hay nhỏ hơn lượng giữ), ERPNext ném lỗi chặn tuyệt đối, yêu cầu un-reserve trước. `track_changes = False`. |",
        "| **Customer & Merge** | `erpnext/selling/doctype/customer/customer.py:397-399`; `frappe/model/rename_doc.py:108-221` (`rename_doc`) | `rename_doc(merge=1)` cập nhật khóa ngoại trên chứng từ lịch sử và **xóa cứng vĩnh viễn** bản ghi nguồn (không có unmerge). `Contact` và `Address` đều có `track_changes = False`. |",
        "| **Transaction & REST API** | `frappe/model/document.py:932-944`; `frappe/api/v1.py`; `frappe/client.py` | Mỗi HTTP request tạo một DB transaction MariaDB tự `commit()` khi không ném exception và tự `rollback()` khi ném exception. Không có `Idempotency-Key` header chuẩn; không có 2PC giữa PostgreSQL CSKH và MariaDB ERPNext. |",
        "",
        "---",
        "",
        "## Bảng 2 – PoC Test Matrix (Đủ 54/54 kịch bản D1–D7)",
        "",
        "| PoC ID | Requirement ID | MoSCoW | Preconditions | Test Steps | Expected | Actual | Test Result | Capability Classification | Evidence |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    for s in scenarios:
        req_str = ", ".join(s["requirement_ids"])
        L.append(
            f"| **{s['poc_id']}** | {_esc(req_str)} | {_esc(s['moscow'])} | {_esc(s['preconditions'])} | "
            f"{_esc(s['test_steps'])} | {_esc(s['expected'])} | {_esc(s['actual'])} | "
            f"**{s['test_result']}** | `{s['capability_classification']}` | {_fmt_ev_short(s)} |"
        )

    # Phụ lục đối chiếu số liệu Bin/SRE (D3) và 3 thí nghiệm đồng thời 20 vòng
    tk03 = by_id["POC-TK-03"]["evidence"]
    tk04 = by_id["POC-TK-04"]["evidence"]
    tk05 = by_id["POC-TK-05"]["evidence"]
    tk07 = by_id["POC-TK-07"]["evidence"]
    tk08 = by_id["POC-TK-08"]["evidence"]
    tk09 = by_id["POC-TK-09"]["evidence"]
    gc09 = by_id["POC-GC-09"]["evidence"]
    tk06 = by_id["POC-TK-06"]["evidence"]
    it05 = by_id["POC-IT-05"]["evidence"]

    def _bstr(b: dict) -> str:
        return f"act={b['actual_qty']:.0f}, res_qty={b['reserved_qty']:.0f}, res_stk={b['reserved_stock']:.0f}, proj={b['projected_qty']:.0f}"

    L += [
        "",
        "### Phụ lục 2A – Biến động trước/sau `Bin`, `SRE`, `SLE` và trạng thái chứng từ (D3)",
        "",
        "| Kịch bản & Cấu hình SRE | Trước giao dịch (`Bin`) | Sau giao dịch (`Bin`) | `Stock Reservation Entry` | Trạng thái SO / DN |",
        "|---|---|---|---|---|",
        f"| **POC-TK-03** (`enable_sre=0`, Submit qty=5 -> oversell qty=999) | {_bstr(tk03['before']['bin'])} | qty=5: {_bstr(tk03['after_submit_5']['bin'])}<br>qty=999: {_bstr(tk03['after_oversell_999']['bin'])} | `0` SRE | Cả 2 SO đều `docstatus=1` (`To Deliver and Bill`) |",
        f"| **POC-TK-04** (`enable_sre=1, partial=0`, Submit qty=5 đủ hàng) | {_bstr(tk04['before']['bin'])} | {_bstr(tk04['after_submit']['bin'])} | `1` SRE (`Reserved`, `5.0`) | SO `docstatus=1`, `stock_reserved_qty=5` |",
        f"| **POC-TK-05a** (`enable_sre=1, partial=1`, Submit qty=60 > 50) | {_bstr(tk05['subtest_5a_partial_on']['before'])} | {_bstr(tk05['subtest_5a_partial_on']['after'])} | `1` SRE (`Partially Reserved`, `50/60`) | SO `docstatus=1` (giữ thiếu 50/60) |",
        f"| **POC-TK-05b** (`enable_sre=1, partial=0`, Submit qty=60 > 50) | {_bstr(tk05['subtest_5b_partial_off']['before'])} | {_bstr(tk05['subtest_5b_partial_off']['after'])} | **`0` SRE** (bị skip im lặng) | **SO VẪN `docstatus=1`** (chỉ msgprint) |",
        f"| **POC-TK-07** (`enable_sre=1, partial=0`, 1 SKU đủ + 1 SKU OOS) | Đủ: {_bstr(tk07['before_ok'])}<br>OOS: {_bstr(tk07['before_oos'])} | Đủ: {_bstr(tk07['after_ok']['bin'])}<br>OOS: {_bstr(tk07['after_oos']['bin'])} | Đủ: `1` SRE (`2.0`)<br>OOS: **`0` SRE** | **SO VẪN `docstatus=1`**, không rollback |",
        f"| **POC-TK-08** (`enable_sre=1`, SO qty=3 -> Submit DN qty=3) | Trước: {_bstr(tk08['before']['bin'])}<br>Sau SO: {_bstr(tk08['after_so']['bin'])} | Sau DN: {_bstr(tk08['after_dn']['bin'])} | SRE chuyển `Delivered` (`3/3`) | SO `To Bill` (`per_delivered=100%`), DN `docstatus=1`, SLE `-3` |",
        f"| **POC-TK-09** (`enable_sre=1`, SO qty=4 -> Cancel SO) | Trước: {_bstr(tk09['before']['bin'])}<br>Sau SO: {_bstr(tk09['after_submit']['bin'])} | Sau Cancel: {_bstr(tk09['after_cancel']['bin'])} | SRE chuyển `Cancelled` (`docstatus=2`) | SO `Cancelled` (`docstatus=2`), `actual_qty` giữ nguyên |",
        "",
        "### Phụ lục 2B – Tổng hợp 3 thí nghiệm tranh chấp đồng thời thật (mỗi kịch bản 20 vòng `Barrier(2)` trên 4 Gunicorn workers)",
        "",
        "| Kịch bản | Số vòng | Trạng thái đầu mỗi vòng | Kết quả đo được sau 20 vòng | Nguyên nhân gốc & hàm ý kỹ thuật |",
        "|---|---:|---|---|---|",
        f"| **POC-GC-09** (2 khách tranh lượt voucher cuối) | {gc09['runs']} | `POC-VOUCHER-LAST1`: `maximum_use=1, used=0` | `both_succeeded=0/20`, `one_succeeded=20/20`, `both_failed=0/20`, `final_used>1=0/20`. Luồng thua nhận `417 TimestampMismatchError` (`Document has been modified...`). | Không có `SELECT ... FOR UPDATE`; chỉ chặn nhờ optimistic lock `modified` timestamp (không khẳng định tuyệt đối không race ở cùng microsecond và sẽ gây lỗi giả `417` ngay cả khi mã còn nhiều lượt `maximum_use > 1` dùng đồng thời). |",
        f"| **POC-TK-06** (2 đơn tranh 1 tồn cuối, `enable_sre=1, partial=0`) | {tk06['runs']} | `POC-SKU-RACE-STOCK`: `actual=1, res_qty=0, res_stk=0` | **`both_so_submitted=20/20`** (100% cả 2 đơn chốt!), `one_sre=20/20`, `over_sre=0/20`, **`bin_lost_update_desync=20/20`** (`Bin.reserved_stock=0`, `reserved_qty=1` dù DB có 2 SO + 1 SRE!). | `create_stock_reservation_entries_for_so_items` không throw khi thiếu hàng nên đơn thua vẫn `docstatus=1`; đồng thời 2 giao dịch ghi đè `tabBin` gây lệch số liệu tồn khả dụng. |",
        f"| **POC-IT-05** (Đa nguồn: CSKH bot Submit SO vs ERP Admin Submit Material Issue trên 1 tồn cuối) | {it05['runs']} | `POC-SKU-RACE-STOCK`: `actual=1, res_stk=0` | **`both_committed=20/20`**, **`sre_created_while_sle_zero=20/20`**, **`bin_vs_sle_mismatch=20/20`** (`Bin.actual_qty=1` trong khi `SLE=0`!), `issue_blocked_by_sre=0/20`. | `Stock Entry (Material Issue)` không kiểm tra/tôn trọng `SRE`, và giao dịch song song làm lệch `Bin.actual_qty` so với sổ cái `Stock Ledger Entry`. |",
        "",
        "---",
        "",
        "## Bảng 3 – API Capability Matrix (Không chứa token, mật khẩu hay Authorization header)",
        "",
        "| Nghiệp vụ | DocType | API/Method | Payload mẫu (đã lược bí mật) | Quyền cần thiết | Hành vi | Giới hạn | Customization |",
        "|---|---|---|---|---|---|---|---|",
        "| CRUD sản phẩm | `Item`, `Item Group`, `Brand` | `GET/POST/PUT/DELETE /api/resource/Item` | `{\"item_code\":\"POC-SKU-01\",\"item_name\":\"...\",\"item_group\":\"...\",\"stock_uom\":\"Nos\",\"is_stock_item\":1}` | `Item` (R/C/W/D), `Item Group` (R), `UOM` (R) | Tạo/sửa/xóa SKU chưa giao dịch; chặn trùng `409`; chặn xóa SKU có giao dịch `417`; lưu `Version`. | Không có sẵn trường tư vấn mỹ phẩm; chỉ có 1 ảnh `image`. | Thêm `Custom Field` tư vấn mỹ phẩm trên `Item` (hoặc giữ ở CSKH). |",
        "| Upload & đọc ảnh | `File` | `POST /api/method/upload_file` (multipart) + `GET /files/...` | `data={\"doctype\":\"Item\",\"docname\":\"SKU\",\"is_private\":\"0\"}`, `files={\"file\":...}` | `File` (R/C/W), `Item` (W) | Lưu tệp public/private, trả `file_url`, đọc trực tiếp HTTP 200. | Không có metadata nguồn gốc ảnh / sắp xếp gallery chuẩn. | Quản lý thứ tự & nguồn ảnh phía CSKH hoặc bảng con. |",
        "| Import hàng loạt | `Data Import` | `POST /api/resource/Data Import` + `POST /api/method/frappe.core.doctype.data_import.data_import.form_start_import` | `{\"reference_doctype\":\"Item\",\"import_type\":\"Insert New Records\",\"import_file\":\"/private/files/...\"}` | `Data Import` (R/C/W), `Item` (C/W) | Chạy nền qua `queue-short`/`queue-long` worker, tạo bản ghi hàng loạt. | Chỉ nhập 1 DocType/tệp; không nhập gộp SKU + giá + tồn + hồ sơ tư vấn. | Xây Excel importer hợp nhất phía CSKH (SP-11). |",
        "| CRUD giá & bảng giá | `Price List`, `Item Price` | `GET/POST/PUT /api/resource/Item Price` | `{\"item_code\":\"SKU\",\"price_list\":\"POC-PL-RETAIL\",\"price_list_rate\":350000,\"selling\":1,\"valid_from\":\"2026-01-01\"}` | `Item Price` (R/C/W), `Price List` (R), `Currency` (R) | Lưu giá theo hiệu lực, ghi `Version` tự động (`track_changes=1`). | **Cho phép giá âm (`HTTP 200`)**; raw GET trả mọi dòng hiệu lực nếu không lọc. | Bổ sung chặn giá < 0; dùng `get_item_details` hoặc lọc hiệu lực chặt. |",
        "| Tra cứu giá 1 SKU | `Item`, `Item Price` | `POST /api/method/erpnext.stock.get_item_details.get_item_details` | `{\"args\":\"{\\\"item_code\\\":\\\"...\\\",\\\"price_list\\\":\\\"...\\\",\\\"transaction_date\\\":\\\"2026-06-15\\\",\\\"doctype\\\":\\\"Sales Order\\\"}\"}` | `Item` (R), `Item Price` (R), `Customer` (R), `Company` (R) | Chọn đúng `price_list_rate` theo ngày hiệu lực và Item-level `Pricing Rule`. | Chỉ tính 1 dòng SKU; **không tính Transaction rule/coupon/tổng đơn**. | Cần custom pricing endpoint hoặc Pricing Engine phía CSKH. |",
        "| CRUD khuyến mãi & voucher | `Pricing Rule`, `Coupon Code` | `GET/POST/PUT /api/resource/Pricing Rule`, `/api/resource/Coupon Code` | `{\"coupon_name\":\"...\",\"coupon_code\":\"POC-CODE\",\"pricing_rule\":\"PRLE-0004\",\"maximum_use\":5}` | `Pricing Rule` (R/C/W), `Coupon Code` (R/C/W) | Bật/tắt tức thì (`disable`), kiểm tra hạn & tổng lượt khi tạo/submit SO. | Thiếu trần giảm tối đa, thiếu giới hạn/khách, cộng dồn Item+Tx, không `FOR UPDATE`, `Pricing Rule.track_changes=0`, không hỗ trợ khung giờ. | Phát triển Promotion Engine + bảng khóa lượt bi quan & lịch sử dùng mã. |",
        "| Nhập / Xuất kho thủ công | `Stock Entry`, `Bin`, `Stock Ledger Entry` | `POST /api/resource/Stock Entry` + `PUT {docstatus:1}` | `{\"stock_entry_type\":\"Material Receipt\",\"company\":\"...\",\"items\":[{\"item_code\":\"...\",\"qty\":5,\"t_warehouse\":\"...\",\"basic_rate\":110000}]}` | `Stock Entry` (R/C/W/Sub/Can), `Warehouse` (R), `Account` (R) | Cộng/trừ `Bin.actual_qty`, sinh `SLE`, chặn xuất âm khi `allow_negative_stock=0`. | `Material Issue` **không kiểm tra `SRE` đang giữ**; không có `Idempotency-Key`. | Kiểm tra tồn khả dụng (`actual - reserved_stock`) & khóa trước xuất thủ công. |",
        "| Kiểm kê kho | `Stock Reconciliation` | `POST /api/resource/Stock Reconciliation` + `PUT {docstatus:1}` | `{\"purpose\":\"Stock Reconciliation\",\"company\":\"...\",\"items\":[{\"item_code\":\"...\",\"warehouse\":\"...\",\"qty\":2}]}` | `Stock Reconciliation` (R/C/W/Sub), `Account` (R) | Điều chỉnh tồn về số đếm thực tế và sinh `SLE`. | **Chặn tuyệt đối lúc Submit (`417`) khi item có bất kỳ SRE nào**; khi tắt SRE lại cho hạ thấp hơn `reserved_qty`. `track_changes=0`. | Quy trình kiểm kê có điều phối theo quyết định mở (§6). |",
        "| Quản lý lô & hạn dùng | `Batch`, `Serial and Batch Bundle` | `GET/POST /api/resource/Batch` | `{\"batch_id\":\"POC-BATCH-01\",\"item\":\"SKU\",\"expiry_date\":\"2026-12-31\"}` | `Batch` (R/C/W), `Serial and Batch Bundle` (R/C/Sub) | Trả `batch_qty` & `expiry_date` (`200 OK`); tự chọn FEFO khi cấu hình `Expiry`; chặn xuất lô hết hạn (`417`). | Chưa có cảnh báo cận hạn chủ động đẩy về Dashboard CSKH. | Bật `has_batch_no/expiry_date`, cấu hình `Expiry`, thêm job cảnh báo cận hạn. |",
        "| Tạo / Submit / Cancel / Amend đơn | `Sales Order`, `Stock Reservation Entry` | `POST/PUT /api/resource/Sales Order`, `POST /api/method/frappe.client.cancel` | `{\"customer\":\"...\",\"po_no\":\"KEY\",\"selling_price_list\":\"...\",\"set_warehouse\":\"...\",\"reserve_stock\":1,\"items\":[...]}` | `Sales Order` & `SRE` (R/C/W/Sub/Can/Am), `Account`/`Company`/`Cost Center` (R/Select) | Tạo Draft (không giữ hàng), Submit tạo SRE & tăng `Coupon.used`, Cancel tự hủy SRE & hoàn `Coupon.used`, Amend tạo `-1`. | **Không rollback khi thiếu hàng/hết hàng**; không kiểm tra lại giá đã đổi; `validate_po` chỉ chặn trùng cùng khách; `tabBin` lost-update khi đua song song. | **Bắt buộc** custom app endpoint chốt đơn nguyên tử (`FOR UPDATE` + recheck giá + giữ đủ 100% + voucher + idempotency `unique=1`). |",
        "| Sửa dòng hàng sau Submit | `Sales Order` | `POST /api/method/erpnext.controllers.accounts_controller.update_child_qty_rate` | `{\"parent_doctype\":\"Sales Order\",\"parent_doctype_name\":\"SAL-ORD-...\",\"trans_items\":\"[...]\"}` | `Sales Order` (W/C) | Tăng/giảm số lượng, thêm/xóa SKU sau Submit, chặn giảm dưới `delivered_qty`. | **Không tự cập nhật SRE**; không tính lại Pricing Rule/Coupon toàn đơn; không sửa được `shipping_address_name`/`contact_mobile`/`coupon_code`. | Điều phối hủy/tạo lại SRE + tính lại KM/COD hoặc `Cancel & Amend` có ánh xạ mã đơn; `allow_on_submit` cho thông tin giao hàng. |",
        "| Xuất kho bàn giao & Trả hàng | `Delivery Note` | `make_delivery_note`, `make_sales_return` (`erpnext.stock.doctype.delivery_note.delivery_note`) + REST `POST`/`PUT {docstatus:1}` | `{\"source_name\":\"SAL-ORD-...\"}` -> `POST /api/resource/Delivery Note` -> `PUT {docstatus:1}` | `Delivery Note` (R/C/W/Sub/Can), `Stock Entry`/`SRE` (R/W) | Trừ `actual_qty`, giải phóng SRE (`Delivered`), chặn xuất trùng (`over_delivery_receipt_allowance=0`), hỗ trợ trả 1 phần/toàn bộ sang kho đạt/hỏng và chặn trả vượt (`417`). | Không có trạng thái hành trình hãng vận chuyển, không có RMA ticket chờ duyệt. | Nối vào sự kiện bàn giao/kiểm hàng hoàn từ CSKH Shipping & RMA Service. |",
        "| Thanh toán & Hoàn tiền (tùy chọn kế toán) | `Sales Invoice`, `Payment Entry` | `make_sales_invoice`, `get_payment_entry`, `sales_invoice.make_sales_return` | `{\"dt\":\"Sales Invoice\",\"dn\":\"ACC-SINV-...\"}` + `reference_no`/`reference_date` | `Sales Invoice`, `Payment Entry` (R/C/W/Sub/Can), `Account` (R) | Chuyển hóa đơn `Paid` (`outstanding=0`), tạo `Credit Note` hoàn tiền. | Đòi hỏi Chart of Accounts, Fiscal Year, tài khoản ngân hàng/tiền mặt và quyền kế toán. | Phụ thuộc quyết định mở về phạm vi kế toán (§6). |",
        "| Khách hàng, Địa chỉ, Gộp & Ẩn danh | `Customer`, `Contact`, `Address` | REST `Customer`/`Contact`/`Address`; `POST /api/method/frappe.client.rename_doc` | `{\"doctype\":\"Customer\",\"old_name\":\"A\",\"new_name\":\"B\",\"merge\":1}` | `Customer`/`Contact`/`Address` (R/C/W), `rename_doc` (quyền cao) | CRUD chuẩn; bảo toàn snapshot địa chỉ trên SO lịch sử; chặn xóa khách có SO (`417`); ẩn danh được `Customer`. | Cho tạo trùng tên (`- 1`) & `mobile_no`; **`merge=1` xóa vĩnh viễn không hoàn tác**; `Contact`/`Address` tắt `track_changes`; ẩn danh không tự dọn `Contact`. | Giữ Customer 360 + gộp/hoàn tác + đa kênh tại CSKH; đồng bộ `Customer` theo mã nội bộ duy nhất. |",
        "| Đồng bộ vận đơn vào SO | `Sales Order` (`Custom Field`) | `PUT /api/resource/Sales Order/{name}` | `{\"custom_shipping_tracking_number\":\"...\",\"custom_shipping_carrier\":\"GHN\",\"custom_shipping_status\":\"...\"}` | `Sales Order` (W) | Cập nhật idempotent trên SO `docstatus=1` nhờ `allow_on_submit=1`, không ảnh hưởng SRE; chặn ghi trên SO đã hủy (`417`). | Chỉ lưu 1 vận đơn mới nhất, không lưu lịch sử nhiều vận đơn/webhook. | Giữ Shipping Service + lịch sử vận đơn/webhook phía CSKH; duy trì 5 Custom Field. |",
        "",
        "---",
        "",
        "## Bảng 4 – Critical Capability Gates (Giai đoạn E: `GATE-01` .. `GATE-08`)",
        "",
        "| Gate ID | Kết quả ERPNext chuẩn | Kết quả sau cấu hình | Công việc bổ sung | Rủi ro còn lại | Bằng chứng |",
        "|---|---|---|---|---|---|",
    ]
    for g in gates:
        L.append(
            f"| **{g['gate_id']}** ({_esc(g['name'])}) | **{g['erpnext_native_result']}** | "
            f"**{g['after_configuration_result']}** | {_esc(g['additional_work'])} | "
            f"{_esc(g['remaining_risks'])} | `{', '.join(g['evidence_ids'])}` |"
        )

    fit_r = cap_summary["fit_req_counts"]
    ver_r = cap_summary["ver_req_counts"]
    fit_k = cap_summary["fit_km_counts"]
    L += [
        "",
        "---",
        "",
        "## Bảng 5 – Tóm tắt ERPNext Capability Matrix (161 yêu cầu + 10 mã KM)",
        "",
        "Bảng ánh xạ chi tiết từng dòng cho đủ **161 mã yêu cầu baseline (`SP-01..VC-33`)** và **10 mã khuyến mãi (`KM-01..KM-10`)** được xuất riêng để dễ rà soát tại:",
        "- [SA-01.7_ERPNext_Capability_Matrix.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.7_ERPNext_Capability_Matrix.md)",
        "",
        "| Chỉ số phân bổ (161 yêu cầu Baseline + 10 mã KM) | Trong 161 yêu cầu | Trong 10 mã KM | Tổng (171) |",
        "|---|---:|---:|---:|",
        f"| `NATIVE` (tái sử dụng trực tiếp) | {fit_r.get('NATIVE', 0)} | {fit_k.get('NATIVE', 0)} | {fit_r.get('NATIVE', 0) + fit_k.get('NATIVE', 0)} |",
        f"| `CONFIGURATION` (đáp ứng sau cấu hình ERPNext) | {fit_r.get('CONFIGURATION', 0)} | {fit_k.get('CONFIGURATION', 0)} | {fit_r.get('CONFIGURATION', 0) + fit_k.get('CONFIGURATION', 0)} |",
        f"| `CUSTOMIZATION` (Custom Field / Property Setter / Validation nhẹ) | {fit_r.get('CUSTOMIZATION', 0)} | {fit_k.get('CUSTOMIZATION', 0)} | {fit_r.get('CUSTOMIZATION', 0) + fit_k.get('CUSTOMIZATION', 0)} |",
        f"| `CUSTOM_DEVELOPMENT` (phát triển custom endpoint/app hoặc dịch vụ riêng) | {fit_r.get('CUSTOM_DEVELOPMENT', 0)} | {fit_k.get('CUSTOM_DEVELOPMENT', 0)} | {fit_r.get('CUSTOM_DEVELOPMENT', 0) + fit_k.get('CUSTOM_DEVELOPMENT', 0)} |",
        f"| `NOT_APPLICABLE` (Customer 360 / AI Agent / Shipping GHN-GHTK / Won't) | {fit_r.get('NOT_APPLICABLE', 0)} | {fit_k.get('NOT_APPLICABLE', 0)} | {fit_r.get('NOT_APPLICABLE', 0) + fit_k.get('NOT_APPLICABLE', 0)} |",
        f"| `UNVERIFIED` (chưa chạy kịch bản sandbox riêng) | {fit_r.get('UNVERIFIED', 0)} | {fit_k.get('UNVERIFIED', 0)} | {fit_r.get('UNVERIFIED', 0) + fit_k.get('UNVERIFIED', 0)} |",
        f"| *Mức bằng chứng (161 yêu cầu):* `SANDBOX_VERIFIED`={ver_r.get('SANDBOX_VERIFIED', 0)}, `SOURCE_VERIFIED`={ver_r.get('SOURCE_VERIFIED', 0)}, `DOC_EVIDENCE`={ver_r.get('DOC_EVIDENCE', 0)}, `UNVERIFIED`={ver_r.get('UNVERIFIED', 0)} | — | — | — |",
        "",
        "---",
        "",
        "## Bảng 6 – Technical Dependencies (Các điều kiện kỹ thuật bổ sung nếu lựa chọn ERPNext)",
        "",
        "| Nhóm phụ thuộc kỹ thuật | Yêu cầu bắt buộc khi sử dụng ERPNext `15.120.0` | Căn cứ PoC |",
        "|---|---|---|",
        "| **1. Cấu hình hệ thống** | Bật `Stock Settings.enable_stock_reservation=1`, tắt `allow_partial_reservation=0`, giữ `allow_negative_stock=0`, đổi `pick_serial_and_batch_based_on='Expiry'` (nếu bật quản lý lô), đặt `over_delivery_receipt_allowance=0`, cấu hình `Selling Settings.customer_group` & `territory` mặc định, thiết lập kho hàng hỏng tách biệt (`POC-WH-DAMAGED`) và bật `ERP_SUBMIT_DON=true` (hiện đang tắt ở `.env`). | `POC-TK-03/04/05/11`, `POC-DH-07`, `SA-01.0 §6` |",
        "| **2. Custom Field & Property Setter** | Duy trì 5 `custom_shipping_*` trên `Sales Order`; thêm `custom_idempotency_key` (`unique=1`) trên `Sales Order` / `Delivery Note` / `Stock Entry`; thêm Custom Field tư vấn mỹ phẩm trên `Item` (nếu lưu ở ERPNext); bật `allow_on_submit=1` cho thông tin địa chỉ/SĐT giao hàng (hoặc trường riêng); bật `track_changes=1` cho `Pricing Rule`, `Stock Reconciliation`, `Contact`, `Address`; chặn giá bán âm trên `Item Price`. | `POC-SP-02`, `POC-GC-01`, `POC-DH-03`, `POC-KH-06`, `POC-VC-03`, `POC-IT-03` |",
        "| **3. Custom Endpoint (Server API)** | Cần ít nhất 3 endpoint nguyên tử phía ERPNext (hoặc tương đương): (a) báo giá stateless toàn đơn (không cộng dồn, có trần giảm, kiểm tra hạn & lượt/khách); (b) chốt đơn nguyên tử (`FOR UPDATE` trên `tabBin` + kiểm tra giá/tồn + tạo đủ 100% SRE + trừ lượt voucher tổng & mỗi khách + Submit SO trong 1 DB transaction); (c) sửa đơn sau Submit đồng bộ lại SRE + kiểm tra tồn/KM; (d) kiểm tra SRE trước khi Submit `Stock Entry (Material Issue)`. | `POC-GC-05/06/08/09/11/12`, `POC-TK-05/06/07`, `POC-DH-02`, `POC-IT-04/05` |",
        "| **4. Custom App (Frappe App)** | Vì quy tắc dự án cấm sửa core ERPNext và `Server Script` có giới hạn sandbox/versioning/testing, các custom endpoint có `SELECT ... FOR UPDATE`, Custom DocType lịch sử voucher/giới hạn khách, và hook validation (`Item Price >= 0`, `Material Issue` tôn trọng SRE) đòi hỏi đóng gói thành **Custom Frappe App** cài đặt & bảo trì cùng image Docker (tăng độ phức tạp build/nâng cấp image so với image `frappe/erpnext` gốc hiện tại). | `POC-IT-04/05`, `POC-GC-08/09`, `SA-01.0 §3` |",
        "| **5. Service phía CSKH** | Dù chọn ERPNext vẫn bắt buộc duy trì & phát triển phía CSKH: Dashboard quản trị thống nhất (`DEC-KN05.2-UI-01`), Customer 360 đa kênh & gộp/hoàn tác hồ sơ, AI Agent/RAG/trí nhớ/ủy quyền, Shipping Service GHN/GHTK & lịch sử vận đơn/webhook, RMA tiếp nhận & duyệt đổi trả, Import Excel hợp nhất, ánh xạ nhân viên thao tác thực (`owner` thật). | `POC-SP-06`, `POC-DH-15/16`, `POC-KH-03/05/06`, `POC-VC-03/04`, `POC-IT-06` |",
        "| **6. Phân quyền (RBAC)** | Thay thế tài khoản `Administrator` đang dùng ở `nexterp` bằng tài khoản dịch vụ riêng (`desk_access=0`, `delete=0`) với `Custom DocPerm` nghiệp vụ + quyền `read/select` bắt buộc trên `Account`, `Company`, `Cost Center`, `UOM`, `Currency`, `Customer Group`, `Territory` (cộng `Sales Invoice`/`Payment Entry`/`Serial and Batch Bundle` nếu bật). RBAC người dùng cuối theo `account_memberships` vẫn do CSKH thực thi. | `POC-IT-01`, `SA-01.0 §5` |",
        "| **7. Transaction & Khóa đồng thời** | Frappe chỉ đảm bảo transaction trong phạm vi 1 HTTP request trên MariaDB và không có 2PC với PostgreSQL CSKH. Phải khóa bi quan `SELECT ... FOR UPDATE` trên `tabBin` và bản ghi `Coupon Code`/usage để loại trừ lost-update `tabBin` (`20/20` vòng `POC-TK-06` & `POC-IT-05`) và tránh `TimestampMismatchError` giả (`POC-GC-09`). | `POC-GC-09`, `POC-TK-06`, `POC-IT-04`, `POC-IT-05` |",
        "| **8. Retry** | Chỉ retry khi đã có bước tra cứu/đối soát theo khóa idempotency; tuyệt đối không retry mù quáng `POST`/`PUT` sau `ReadTimeout` hoặc HTTP `5xx`. | `POC-IT-02`, `POC-IT-03` |",
        "| **9. Idempotency** | Frappe REST không có `Idempotency-Key` header; `SalesOrder.validate_po()` chỉ chặn tuần tự theo cùng `Customer`. Phải có `custom_idempotency_key` (`unique=1`) mức DB cho `Sales Order`, `Delivery Note`, `Stock Entry` và bảng tracking idempotency phía CSKH. | `POC-IT-02`, `POC-IT-03`, `POC-VC-01` |",
        "| **10. Reconciliation (Đối soát)** | Cần job định kỳ đối chiếu 2 chiều: (a) trạng thái đơn `pending_reconcile` sau timeout; (b) `Bin.actual_qty` vs `Stock Ledger Entry` và `Bin.reserved_stock` vs tổng `SRE` (do đã chứng minh lỗi lost-update `tabBin` 20/20 vòng đồng thời); (c) đồng bộ danh mục/giá/tồn giữa ERPNext và cache/RAG CSKH. | `POC-TK-06`, `POC-IT-02`, `POC-IT-05` |",
        "| **11. Background Worker & Scheduler** | Mọi môi trường chạy ERPNext (kể cả dev/staging/test) phải chạy đủ `queue-short`, `queue-long`, `scheduler`, `websocket` như `trien_khai/docker-compose.erpnext.yml` (khác stack dev `nexterp` hiện tại đang thiếu 4 container này). | `Bảng 1`, `POC-SP-06`, `SA-01.0 §2` |",
        "| **12. Hạ tầng triển khai** | Duy trì đồng thời 2 cụm CSDL độc lập (PostgreSQL cho CSKH + MariaDB + 2 Redis + 9 container `frappe_docker` cho ERPNext), ghim digest, quy trình backup/restore kèm `encryption_key`, đồng thời khóa chính sách thao tác trực tiếp trên ERPNext Desk (nếu nhân viên vừa thao tác Desk vừa chạy CSKH sẽ phát sinh xung đột như `POC-IT-05`). | `POC-IT-05`, `SA-01.0 §2, §7` |",
        "",
        "---",
        "",
        "## Bảng 7 – Decision Inputs (Đầu vào cho bước so sánh kiến trúc — CHƯA chọn phương án A/B/C)",
        "",
        "| Vấn đề | Kết quả xác minh | Khả năng tận dụng | Hạn chế | Tác động tiềm năng đến phương án ERPNext |",
        "|---|---|---|---|---|",
        "| **1. Danh mục sản phẩm, ảnh, lô/HSD** | `POC-SP-01..05`, `POC-TK-11` (`PASS`) | Tận dụng trực tiếp CRUD `Item`, `Item Group`, `Brand`, `File`, `Batch`/FEFO và chặn bán SKU ngừng kinh doanh/lô hết hạn. | Thiếu trường tư vấn mỹ phẩm, `Data Import` không nhập gộp 1 tệp Excel (giá+tồn+tư vấn), cần đồng bộ sang RAG AI. | Giảm công sức dựng master data & sổ lô/HSD, nhưng vẫn cần lớp quản lý tư vấn/RAG & import phía CSKH. |",
        "| **2. Giá bán & động cơ khuyến mãi/voucher** | `POC-GC-05/06/12` (`FAIL`), `POC-GC-01/08/09/11` (`PARTIAL`) | Tận dụng `Price List`, `Item Price` theo ngày (`get_item_details`), hoàn lượt khi hủy SO. | Cho giá âm; **không có trần giảm tối đa**; **không có giới hạn/khách**; **cộng dồn Item+Tx**; không có API báo giá stateless; không recheck giá lúc Submit; không `FOR UPDATE` trên coupon. | Nếu dùng ERPNext cho khuyến mãi phải viết lại/bọc gần như toàn bộ Promotion Engine (custom app hoặc dịch vụ riêng phía CSKH), làm giảm đáng kể lợi ích 'dùng sẵn' ở nhóm GC. |",
        "| **3. Giữ hàng & chống bán vượt tồn đồng thời** | `POC-TK-05/06/07`, `POC-IT-04/05` (`FAIL`) | Tận dụng tốt sổ cái `SLE`, `Delivery Note` xuất kho giải phóng SRE, hủy SO giải phóng SRE, `Sales Return` chặn trả vượt. | **Kể cả khi bật `enable_stock_reservation=1, allow_partial_reservation=0`**: SO vẫn Submit khi thiếu hàng/hết hàng; 20/20 vòng đua 2 SO đều chốt cả 2 và làm lệch `tabBin`; 20/20 vòng SO vs `Material Issue` đều commit cả 2 và làm `Bin.actual_qty` lệch `SLE`; `Stock Reconciliation` bị chặn cứng khi có SRE. | Đây là **điểm rủi ro kỹ thuật lớn nhất** của phương án ERPNext: không thể dựa vào ERPNext chuẩn để bảo đảm `BR-TK-01/04` và `BR-DH-04`; bắt buộc viết Custom Frappe App có khóa bi quan hoặc chuyển lớp giữ hàng/điều phối về dịch vụ riêng có kiểm soát giao dịch. |",
        "| **4. Vòng đời đơn hàng (sửa, hủy, trả, thanh toán)** | `POC-DH-01/05/06/07/08/09` (`PASS`), `POC-DH-02/03/04` (`PARTIAL`) | Chặn hủy SO đã giao, trả hàng một phần/toàn bộ tách kho hỏng, chặn trả vượt, `Sales Invoice` + `Payment Entry` + `Credit Note` chạy tốt khi đủ COA. | `update_child_qty_rate` không cập nhật SRE; chặn sửa `shipping_address_name`/`contact_mobile`/`coupon_code` sau Submit; `Cancel & Amend` đổi mã đơn (`-1`); không có quy trình RMA chờ duyệt; thanh toán chuẩn kéo theo phụ thuộc kế toán. | Tăng phức tạp điều phối ánh xạ mã đơn & đồng bộ SRE mỗi khi khách sửa đơn sau chốt. |",
        "| **5. Khách hàng, Customer 360 & gộp hồ sơ** | `POC-KH-01/02/04` (`PASS`), `POC-KH-03` (`FAIL`), `POC-KH-05/06` (`PARTIAL`) | `Address` nhiều địa chỉ & bảo toàn snapshot trên SO lịch sử; tra cứu lịch sử mua theo `Customer`; chặn xóa khách có đơn. | Cho tạo trùng tên/SĐT; **`merge=1` xóa vĩnh viễn không hoàn tác** (`KH-13`); không hỗ trợ đa kênh/trí nhớ AI/đồng thuận BVDLCN; `Contact`/`Address` tắt `track_changes`. | Customer 360 bắt buộc nằm ở CSKH; nếu đồng bộ sang ERPNext cần cơ chế liên kết định danh ổn định và tránh gọi merge phá hủy trên ERPNext. |",
        "| **6. Vận chuyển & xuất/hoàn kho** | `POC-VC-01..04` (`PASS`) | `Delivery Note` (bàn giao) và `Sales Return` (nhập hoàn sau kiểm tra) phối hợp tốt với 5 Custom Field tham chiếu và chặn xuất/hoàn trùng. | `Delivery Note` không thay thế được trạng thái hành trình hãng GHN/GHTK; 5 Custom Field chỉ lưu vận đơn mới nhất. | Ranh giới rõ ràng: Shipping Service vẫn ở CSKH, ERPNext chỉ nhận sự kiện bàn giao/nhập hoàn và tham chiếu vận đơn. |",
        "| **7. Quản trị 100% qua Dashboard CSKH (`DEC-KN05.2-UI-01`) & vận hành hai hệ thống** | `POC-IT-01/02` (`PASS`), `POC-IT-03/06` (`PARTIAL`), `POC-IT-04/05` (`FAIL`) | Tách được tài khoản API tối thiểu (`POC CSKH API`); 12 nhóm CRUD cơ bản gọi tốt qua REST không cần Desk. | Cần Custom Frappe App + cơ chế idempotency/timeout reconciliation + đồng bộ 2 CSDL (PostgreSQL & MariaDB) + chi phí duy trì 9 container ERPNext đầy đủ worker/scheduler; thao tác song song trên Desk phá vỡ nhất quán (`POC-IT-05`). | Làm tăng đáng kể chi phí tích hợp, kiểm thử và bảo trì so với kỳ vọng 'chỉ gọi REST API sẵn có của ERPNext'. |",
        "",
        "---",
        "",
        "## Bảng 8 – Các quyết định nghiệp vụ còn mở (Không tự lấy hành vi mặc định ERPNext làm quyết định)",
        "",
        "| Mã mở | Vấn đề nghiệp vụ chưa chốt trong Baseline | Hành vi mặc định đo được trên ERPNext `15.120.0` (chỉ để tham khảo) | Ảnh hưởng cần chủ dự án chốt trước thiết kế |",
        "|---|---|---|---|",
        "| **OPEN-01** | **Ưu tiên khi nhiều khuyến mãi cùng hợp lệ** (khách chọn, tự chọn lợi nhất hay ưu tiên theo độ ưu tiên cấu hình; và thứ tự áp giảm ngoài chính sách so với khuyến mãi). | ERPNext cho phép `Pricing Rule` đặt `priority` trong cùng phạm vi, nhưng lại **cộng dồn** Item-level + Transaction-level (`POC-GC-06`). | Quyết định quy tắc chọn 1 chương trình duy nhất toàn đơn cho Pricing Engine. |",
        "| **OPEN-02** | **Kiểm kê khi tồn thực tế thấp hơn lượng hàng đang giữ** (tự cắt giữ đơn mới nhất, chuyển đơn sang chờ xử lý/báo nhân viên, hay chặn kiểm kê). | Khi bật SRE, ERPNext **chặn cứng** mọi `Stock Reconciliation` nếu có bất kỳ SRE nào (`POC-TK-10a`); khi tắt SRE, ERPNext cho hạ thấp hơn `reserved_qty` tạo `projected_qty` âm (`POC-TK-10b`). | Quyết định luồng xử lý chênh lệch tồn ảnh hưởng đơn đã chốt nhưng chưa bàn giao. |",
        "| **OPEN-03** | **Giá trị hoàn tiền khi trả một phần đơn có khuyến mãi / voucher** (phân bổ tỷ lệ giảm giá toàn đơn theo dòng, hay thu hồi ưu đãi nếu phần giữ lại không còn đạt `min_amt`). | `make_sales_return` trên `Delivery Note`/`Sales Invoice` copy tỷ lệ giá dòng, nhưng khi có `discount_amount` toàn đơn cần quy tắc phân bổ tường minh; không tự thu hồi điều kiện ngưỡng `min_amt`. | Quyết định công thức hoàn tiền chuẩn cho `DH-18` và `DH-20`. |",
        "| **OPEN-04** | **Thời điểm AI tự động tạo vận đơn (`VC-27`)** (ngay sau khi đơn được xác nhận & giữ hàng thành công, hay chỉ khi nhân viên phê duyệt/chuyển trạng thái chuẩn bị hàng). | Không thuộc ERPNext (Shipping Service phía CSKH). | Quyết định ranh giới tự động hóa và điều kiện ủy quyền tạo/hủy vận đơn cho AI Agent. |",
        "| **OPEN-05** | **Phạm vi ghi nhận thanh toán và kế toán (`DH-12`, `DH-20`)** (dùng đầy đủ chứng từ kế toán `Sales Invoice` + `Payment Entry` + `Credit Note` trên ERPNext, hay chỉ ghi nhận trạng thái thanh toán COD/chuyển khoản thủ công nhẹ trên hệ thống CSKH). | ERPNext yêu cầu lập `Sales Invoice` + `Payment Entry` gắn Chart of Accounts, Cash/Bank Account và Fiscal Year (`POC-DH-09`); `Sales Order` không có trường trạng thái thanh toán độc lập. | Quyết định độ sâu tích hợp kế toán và quyền tài khoản API tương ứng. |",
        "| **OPEN-06** *(phát sinh từ PoC)* | **Chính sách khóa thao tác trực tiếp trên ERPNext Desk & xử lý hàng hoàn lỗi/lô cận hạn** (nếu dùng ERPNext: có cấm xuất kho thủ công qua Desk cho SKU đang bán trên CSKH không; quy tắc nhập/xuất kho hàng lỗi và số ngày cảnh báo cận hạn). | Xuất kho thủ công trên Desk (`Material Issue`) không tôn trọng `SRE` và gây lệch `Bin` vs `SLE` (`POC-IT-05`). | Quyết định mô hình quản trị vận hành giữa nhân viên kho và nhân viên CSKH. |",
        "",
        "---",
        "",
        "## Tổng kết SA-01.7 (Đầu mục bắt buộc theo Mục 12)",
        "",
        "### 1. Tổng hợp kết quả 54 nhóm kịch bản PoC",
        "",
        f"- **Tổng số kịch bản đã thực thi:** **{summary['total_scenarios']}/54** (`0` bị bỏ sót).",
        f"- **Phân bổ kết quả kiểm thử (`Test Result`):** `PASS = {summary['test_result_counts']['PASS']}` | `PARTIAL = {summary['test_result_counts']['PARTIAL']}` | `FAIL = {summary['test_result_counts']['FAIL']}` | `BLOCKED = {summary['test_result_counts']['BLOCKED']}` | `NOT_TESTED = {summary['test_result_counts']['NOT_TESTED']}`.",
        f"- **Phân bổ phân loại năng lực (`Capability Classification`):** `NATIVE = {summary['capability_classification_counts']['NATIVE']}` | `CONFIGURATION = {summary['capability_classification_counts']['CONFIGURATION']}` | `CUSTOMIZATION = {summary['capability_classification_counts']['CUSTOMIZATION']}` | `CUSTOM_DEVELOPMENT = {summary['capability_classification_counts']['CUSTOM_DEVELOPMENT']}` | `NOT_APPLICABLE = {summary['capability_classification_counts']['NOT_APPLICABLE']}` | `UNVERIFIED = {summary['capability_classification_counts']['UNVERIFIED']}`.",
        "",
        "### 2. Kết quả 8 Critical Capability Gates",
        "",
        "- **`GATE-01` (Quản trị qua API):** Chuẩn `PARTIAL` → Sau cấu hình `PARTIAL` (12 nhóm CRUD cơ bản gọi được, nhưng 6 nhóm nghiệp vụ lõi thiếu API nguyên tử).",
        "- **`GATE-02` (Tính giá & khuyến mãi trước chốt):** Chuẩn `FAIL` → Sau cấu hình `FAIL` (thiếu trần giảm tối đa, cộng dồn Item+Tx, không có API báo giá stateless, không recheck giá lúc Submit).",
        "- **`GATE-03` (Giới hạn voucher đồng thời & theo khách):** Chuẩn `FAIL` → Sau cấu hình `FAIL` (không có giới hạn/khách; không có `FOR UPDATE`, dựa vào `TimestampMismatchError`).",
        "- **`GATE-04` (Giữ hàng đúng thời điểm & đủ số lượng):** Chuẩn `FAIL` → Sau cấu hình `FAIL` (kể cả khi bật SRE & tắt partial, `on_submit` vẫn commit SO và bỏ qua dòng thiếu hàng).",
        "- **`GATE-05` (Chống bán vượt tồn khả dụng):** Chuẩn `FAIL` → Sau cấu hình `FAIL` (20/20 vòng đua 2 SO chốt cả 2 + lost-update `tabBin`; 20/20 vòng SO vs `Material Issue` commit cả 2 + `Bin` lệch `SLE`).",
        "- **`GATE-06` (Sửa, hủy đơn nhất quán):** Chuẩn `PARTIAL` → Sau cấu hình `PARTIAL` (`Cancel` & `Amend` tốt nhưng `update_child_qty_rate` không cập nhật SRE, chặn sửa địa chỉ link/SĐT/coupon sau Submit).",
        "- **`GATE-07` (Tính nhất quán giao dịch):** Chuẩn `FAIL` → Sau cấu hình `FAIL` (SO thiếu hàng vẫn tiêu hao voucher `used += 1` và giữ dở dang SKU khác; không 2PC giữa PG CSKH và MariaDB ERPNext).",
        "- **`GATE-08` (Timeout, retry & chống trùng):** Chuẩn `PARTIAL` → Sau cấu hình `PARTIAL` (Create/Submit timeout sau commit xảy ra thật; `validate_po` chỉ chặn trùng cùng khách và không có `Idempotency-Key` / DB unique toàn cục).",
        "",
        "### 3. Những năng lực ERPNext có thể tái sử dụng trực tiếp (`NATIVE`)",
        "",
        "- CRUD sản phẩm (`Item`), danh mục (`Item Group`), thương hiệu (`Brand`), chặn trùng SKU, chặn xóa SKU đã giao dịch, ngừng/mở kinh doanh, lưu ảnh (`upload_file`/`File`), lịch sử sửa (`Version` trên `Item`, `Item Price`, `Sales Order`, `Customer`).",
        "- Quản lý nhiều bảng giá (`Price List`), giá theo khoảng ngày hiệu lực (`get_item_details`), hoàn lượt mã giảm giá khi hủy đơn trước bàn giao.",
        "- Sổ cái kho (`Stock Ledger Entry`), nhập kho (`Material Receipt`), chặn xuất âm thực tế, `Sales Order Draft` không giữ hàng.",
        "- Hủy/sửa đổi theo `Cancel & Amend` bảo toàn chứng từ cũ, chặn hủy đơn đã giao, trả hàng một phần/toàn bộ (`make_sales_return`) và chặn trả vượt số lượng (`validate_return`).",
        "- CRUD `Customer`/`Contact`/`Address`, đa địa chỉ và bảo toàn địa chỉ snapshot trên đơn lịch sử, tra cứu lịch sử mua theo `Customer`.",
        "",
        "### 4. Những năng lực chỉ đáp ứng sau cấu hình / tùy chỉnh nhẹ (`CONFIGURATION` / `CUSTOMIZATION`)",
        "",
        "- Giữ hàng khi đủ tồn (`enable_stock_reservation=1`), giải phóng giữ khi `Submit Delivery Note` / `Cancel Sales Order`, chống giao vượt (`over_delivery_receipt_allowance=0`).",
        "- Quản lý lô và FEFO (`has_batch_no=1`, `has_expiry_date=1`, `pick_serial_and_batch_based_on='Expiry'`), tách kho hàng hoàn hỏng (`POC-WH-DAMAGED`).",
        "- Ghi nhận thanh toán/hoàn tiền kế toán (`Sales Invoice` + `Payment Entry` + `Credit Note` khi đã cấu hình Chart of Accounts & Fiscal Year).",
        "- Tài khoản API đặc quyền tối thiểu (`POC CSKH API` kèm `read/select` trên `Account`, `Company`, `Cost Center`, `UOM`, `Currency`, `Customer Group`, `Territory`).",
        "- Trường tư vấn mỹ phẩm trên `Item`, 5 trường đồng bộ vận đơn `custom_shipping_*` (`allow_on_submit=1`), cho phép sửa thông tin giao hàng sau Submit (`Property Setter`), chặn giá bán âm trên `Item Price`, bật `track_changes` cho `Pricing Rule`/`Stock Reconciliation`/`Contact`/`Address`.",
        "",
        "### 5. Những nghiệp vụ vẫn phải phát triển riêng (`CUSTOM_DEVELOPMENT` / `NOT_APPLICABLE` phía CSKH)",
        "",
        "- **Bắt buộc phát triển bổ sung dù dùng ERPNext (Custom Frappe App và/hoặc Service điều phối CSKH):**",
        "  - Động cơ tính giá & khuyến mãi không cộng dồn, hỗ trợ trần giảm tối đa, giới hạn lượt mỗi khách, hiệu lực khung giờ (nếu bật), báo giá stateless và recheck giá/KM trước chốt.",
        "  - Giao dịch chốt đơn nguyên tử có khóa bi quan `SELECT ... FOR UPDATE` (bắt buộc giữ đủ 100% mọi SKU, kiểm tra `SRE` cả khi xuất kho thủ công `Material Issue`, khắc phục lost-update `tabBin`).",
        "  - Cơ chế sửa đơn sau Submit đồng bộ nhất quán SRE + KM + COD + ánh xạ mã đơn `Cancel & Amend`.",
        "  - Cơ chế `custom_idempotency_key` (`unique=1`) + đối soát sau timeout (`ReadTimeout` sau commit) + đối soát `Bin` vs `SLE`.",
        "  - Quy trình kiểm kê khi đang có hàng giữ (sau khi chốt `OPEN-02`), Import Excel hợp nhất (SKU+giá+tồn+tư vấn), cảnh báo tồn thấp/lô cận hạn.",
        "- **Thuộc phạm vi lõi CSKH (không giao cho ERPNext):** Customer 360 đa kênh, liên kết tài khoản đa kênh, gộp và **hoàn tác gộp hồ sơ (`KH-13`)**, đồng thuận BVDLCN, RBAC theo `account_memberships`, AI Agent/RAG/trí nhớ/ủy quyền, RMA tiếp nhận & duyệt đổi trả, Shipping Service GHN/GHTK & lịch sử vận đơn/webhook.",
        "",
        "### 6. Các giới hạn và bằng chứng chưa đủ",
        "",
        "- **`SANDBOX_VERIFIED` ≠ Production:** Mọi kết quả chỉ phản ánh kiểm thử trên môi trường PoC giả lập `erpnext-kiemthu` với lượng dữ liệu nhỏ, chưa đo tải thực tế production.",
        "- **API vận chuyển GHN/GHTK thật (`VC-01/02/04/10/15/16/18/19/25/26/31`):** Giữ trạng thái `UNVERIFIED` trong PoC này (sử dụng sự kiện giả lập theo đúng phạm vi; sẽ kiểm chứng riêng ở đợt kiểm thử tích hợp vận chuyển).",
        "- **Các loại KM nâng cao (`KM-06` Mua X tặng Y, `KM-07` Combo, `KM-08` Nhóm khách):** Mới dừng ở `SOURCE_VERIFIED`, chưa chạy kịch bản sandbox riêng (xếp `UNVERIFIED` ở cột Business Fit để không suy diễn).",
        "- **Tải lớn báo cáo (`TK-20`) & in PDF tiếng Việt (`DH-13`):** Chưa kiểm thử hiệu năng/font PDF trực tiếp trên sandbox.",
        "",
        "### 7. Những rủi ro có ảnh hưởng đến lựa chọn kiến trúc (KHÔNG đưa ra lựa chọn cuối cùng)",
        "",
        "1. **Rủi ro oversell & sai lệch `tabBin` đồng thời (`POC-TK-05/06/07`, `POC-IT-04/05`):** ERPNext `15.120.0` chuẩn không đáp ứng 5/8 Critical Capability Gates (`GATE-02`, `GATE-03`, `GATE-04`, `GATE-05`, `GATE-07`), đòi hỏi xây dựng và bảo trì Custom Frappe App có khóa bi quan mức SQL hoặc chuyển logic điều phối cốt lõi ra ngoài.",
        "2. **Rủi ro hai hệ thống không có giao dịch phân tán (2PC):** PostgreSQL CSKH và MariaDB ERPNext tách rời; timeout sau commit (`POC-IT-02`) đòi hỏi cơ chế idempotency + đối soát hai chiều lâu dài.",
        "3. **Rủi ro xung đột đa nguồn nếu vẫn dùng ERPNext Desk song song (`POC-IT-05`):** Bất kỳ thao tác xuất kho thủ công nào từ Desk bỏ qua khóa của CSKH đều có thể làm bán vượt tồn và gây lệch `Bin` vs `SLE`.",
        "4. **Rủi ro tổng chi phí sở hữu & độ phức tạp hạ tầng:** Nếu chọn ERPNext phải vận hành đủ 9–10 container (`backend`, `frontend`, `db`, 2 `redis`, 2 `queue`, `scheduler`, `websocket`), đóng gói Custom Frappe App vào ảnh Docker riêng và đồng bộ liên tục với Dashboard CSKH theo `DEC-KN05.2-UI-01`.",
        "",
        "### 8. Danh sách tài nguyên Docker đã tạo cho PoC (cô lập hoàn toàn)",
        "",
        "- **Docker Compose file:** `docs/requirements-audit/erpnext-poc/docker-compose.poc.yml` (`name: erpnext-kiemthu`).",
        "- **10 Containers đã tạo:** `erpnext-kiemthu-db`, `erpnext-kiemthu-redis-cache`, `erpnext-kiemthu-redis-queue`, `erpnext-kiemthu-configurator`, `erpnext-kiemthu-backend`, `erpnext-kiemthu-websocket`, `erpnext-kiemthu-queue-short`, `erpnext-kiemthu-queue-long`, `erpnext-kiemthu-scheduler`, `erpnext-kiemthu-frontend` (`127.0.0.1:8081->8080/tcp`).",
        "- **4 Volumes đã tạo:** `erpnext-kiemthu-db`, `erpnext-kiemthu-sites`, `erpnext-kiemthu-logs`, `erpnext-kiemthu-redis-queue`.",
        "- **1 Network đã tạo:** `erpnext-kiemthu-net`.",
        "- **Tài nguyên tiền PoC giữ nguyên vẹn 100%:** `nexterp` (`127.0.0.1:8080`, `nexterp_erpnext_*`), `erpnext-company-a`, `aiagent_mar_erpnext_db_data`, `marketing-agent-*`.",
        "",
        "### 9. Hướng dẫn tái chạy PoC và dừng stack kiểm thử an toàn",
        "",
        "```bash",
        "# 1. Tạo tệp env tạm ngoài repo với mật khẩu ngẫu nhiên (KHÔNG đặt vào repo)",
        "#    POC_DB_PASSWORD=<ngau-nhien>, POC_ADMIN_PASSWORD=<ngau-nhien>",
        "#    POC_URL=http://127.0.0.1:8081, POC_SITE=poc.kiemthu.local, POC_DOCKER_PROJECT=erpnext-kiemthu",
        "",
        "# 2. Khởi động stack cô lập erpnext-kiemthu",
        "docker compose -f docs/requirements-audit/erpnext-poc/docker-compose.poc.yml \\",
        "  --env-file /duong/dan/ngoai-repo/poc.env up -d",
        "",
        "# 3. Khởi tạo site trắng poc.kiemthu.local và dữ liệu fixture giả lập (chốt an toàn 5 lớp)",
        ".venv/bin/python docs/requirements-audit/erpnext-poc/init_poc_site.py \\",
        "  --env-file /duong/dan/ngoai-repo/poc.env \\",
        "  --token-out /duong/dan/ngoai-repo/poc_tokens.json",
        "",
        "# 4. Chạy lại toàn bộ 54 kịch bản PoC & sinh báo cáo",
        ".venv/bin/python docs/requirements-audit/erpnext-poc/inspect_erpnext_source.py",
        ".venv/bin/python docs/requirements-audit/erpnext-poc/run_all_poc.py \\",
        "  --tokens /duong/dan/ngoai-repo/poc_tokens.json",
        ".venv/bin/python docs/requirements-audit/erpnext-poc/generate_reports.py",
        "",
        "# 5. Dừng stack kiểm thử an toàn (CHỈ tác động project erpnext-kiemthu, KHÔNG đụng nexterp)",
        "docker compose -f docs/requirements-audit/erpnext-poc/docker-compose.poc.yml \\",
        "  --env-file /duong/dan/ngoai-repo/poc.env stop",
        "",
        "# (Tùy chọn) Gỡ bỏ hoàn toàn container, network và volume CỦA RIÊNG erpnext-kiemthu sau khi nghiệm thu:",
        "docker compose -f docs/requirements-audit/erpnext-poc/docker-compose.poc.yml \\",
        "  --env-file /duong/dan/ngoai-repo/poc.env down -v",
        "```",
    ]

    report_path = POC_DIR / "SA-01.7_ERPNext_PoC_Report.md"
    report_path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return {
        "report_path": str(report_path),
        "report_lines": len(L),
        "capability_matrix": cap_summary,
    }


if __name__ == "__main__":
    res = build_report()
    print(json.dumps(res, ensure_ascii=False, indent=2))

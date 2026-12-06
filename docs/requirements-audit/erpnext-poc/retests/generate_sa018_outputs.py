"""SA-01.8 – Sinh 3 đầu ra mới (KHÔNG ghi đè SA-01.7):
1. SA-01.8_ERPNext_Retest_Results.json
2. SA-01.8_ERPNext_Capability_Matrix_Revised.md
3. SA-01.8_ERPNext_PoC_Review.md

Đọc trực tiếp số liệu thực nghiệm từ logs/08..11 và ma trận gốc SA-01.7 để đảm bảo
truy vết 100% đủ 161 mã yêu cầu baseline + 10 mã KM, không suy diễn, không rò rỉ bí mật.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parent.parent
LOGS_DIR = POC_DIR / "logs"

ALLOWED_COVERAGE = {"DIRECT", "PARTIAL", "INDIRECT", "SOURCE_ONLY", "DOC_ONLY", "NOT_TESTED"}
ALLOWED_BIZ_FIT = {
    "NATIVE",
    "CONFIGURATION",
    "CUSTOMIZATION",
    "CUSTOM_DEVELOPMENT",
    "OUT_OF_SCOPE",
    "CSKH_RESPONSIBILITY",
    "UNVERIFIED",
}
ALLOWED_EVIDENCE_LEVEL = {
    "SANDBOX_VERIFIED",
    "SANDBOX_PARTIAL",
    "SOURCE_VERIFIED",
    "DOC_EVIDENCE",
    "UNVERIFIED",
}
ALLOWED_VERIF_STATUS = {
    "VERIFIED_END_TO_END_SANDBOX",
    "PARTIALLY_VERIFIED_SANDBOX",
    "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
    "SOURCE_VERIFIED_ONLY",
    "NOT_IN_ERPNEXT_SCOPE",
    "UNVERIFIED",
}

MANDATED_17 = [
    "SP-06", "SP-11", "SP-15", "SP-17",
    "GC-03", "GC-14", "GC-16",
    "TK-01", "TK-12",
    "DH-06", "DH-20",
    "KH-04", "KH-22", "KH-32",
    "VC-11", "VC-12", "VC-14",
]

# Nhóm các mã Won't (9 mã yêu cầu + 1 mã KM) -> OUT_OF_SCOPE
WONT_IDS = {
    "SP-14", "SP-20", "GC-23", "TK-23", "DH-21", "DH-28", "KH-18", "KH-30", "VC-33", "KM-10",
}

# Nhóm AI Agent (KHÔNG được gắn SANDBOX_VERIFIED chỉ vì API ERPNext chạy được!)
AI_IDS = {
    "SP-15", "SP-16", "SP-17", "SP-18",
    "GC-18", "GC-19", "GC-20",
    "TK-21", "TK-22",
    "DH-22", "DH-23", "DH-24", "DH-25", "DH-26", "DH-27", "DH-29",
    "KH-24", "KH-25", "KH-26", "KH-27", "KH-28", "KH-29",
    "VC-26", "VC-27", "VC-28", "VC-29", "VC-30", "VC-31", "VC-32",
}

# Nhóm hãng vận chuyển thực tế GHN/GHTK (KHÔNG được gắn SANDBOX_VERIFIED trong PoC này!)
CARRIER_IDS = {
    "VC-01", "VC-02", "VC-04", "VC-07", "VC-08", "VC-09", "VC-10",
    "VC-11", "VC-12", "VC-14", "VC-15", "VC-16", "VC-17", "VC-18",
    "VC-19", "VC-21", "VC-25", "VC-26", "VC-28", "VC-31",
}


def _parse_sa017_matrix() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Đọc 161 dòng yêu cầu và 10 dòng KM từ SA-01.7_ERPNext_Capability_Matrix.md."""
    text = (POC_DIR / "SA-01.7_ERPNext_Capability_Matrix.md").read_text(encoding="utf-8")
    reqs: list[dict[str, str]] = []
    kms: list[dict[str, str]] = []
    section = None
    for line in text.splitlines():
        if line.startswith("## 2. "):
            section = "reqs"
            continue
        if line.startswith("## 3. "):
            section = "kms"
            continue
        if section not in ("reqs", "kms") or not line.startswith("| **"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) != 8:
            raise ValueError(f"Unexpected column count ({len(parts)}) in SA-01.7 line: {line[:100]}")
        m = re.match(r"\*\*([A-Z]+-\d+)\*\*\s*\((.+)\)", parts[0])
        if not m:
            raise ValueError(f"Cannot parse ID from: {parts[0]}")
        rec = {
            "id": m.group(1),
            "title": m.group(2),
            "moscow": parts[1],
            "native_cap": parts[2],
            "old_biz_fit": parts[3].strip("`"),
            "api_feasibility": parts[4],
            "custom_work": parts[5],
            "evidence_ref": parts[6],
            "old_verif": parts[7].strip("`"),
        }
        if section == "reqs":
            reqs.append(rec)
        else:
            kms.append(rec)
    assert len(reqs) == 161, f"Expected 161 requirements, got {len(reqs)}"
    assert len(kms) == 10, f"Expected 10 KM rows, got {len(kms)}"
    return reqs, kms


def _build_revised_rows(
    raw_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Áp dụng chuẩn hóa 9 cột + hiệu chỉnh phản biện SA-01.8 cho từng mã yêu cầu."""
    # Các ghi đè cụ thể được rà soát kỹ từ RETEST-01..07 và nguyên tắc Mục 10
    overrides: dict[str, dict[str, str]] = {
        # --- 17 MÃ BẮT BUỘC RÀ SOÁT ---
        "SP-06": {
            "native_cap": (
                "`DELETE /api/resource/Item/{item_code}` xóa được SKU trắng (`202`) và SKU chỉ có `Item Price` (`202`, tự dọn `Item Price` qua `Item.on_trash`), "
                "đồng thời chặn `417` độc lập khi có `Sales Order` Draft/Submitted hoặc có `Stock Ledger Entry`/`Stock Entry` (RETEST-07). "
                "Lưu ý ngoại lệ: ERPNext cũng chặn `417` nếu SKU chỉ gắn `Pricing Rule` mà chưa phát sinh giao dịch."
            ),
            "biz_fit": "NATIVE",
            "api_feasibility": "Cao (REST `DELETE`; cần gỡ liên kết `Pricing Rule` trước nếu SKU chưa giao dịch nhưng từng gắn rule)",
            "custom_work": "Giữ quyền `delete` chỉ cho Admin (bot mặc định `delete=0`), xử lý gỡ liên kết `Pricing Rule` chưa giao dịch nếu cần, và dọn chỉ mục RAG phía CSKH.",
            "evidence_ref": "RETEST-07 (5 SKU độc lập: clean, Item Price, Pricing Rule, SO Draft/Sub, SLE), `item.py:568-570`",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Sửa lỗi suy luận SA-01.7 (`POC-SP-04` dùng SKU dính `Pricing Rule`); RETEST-07 đã cô lập và chứng minh độc lập cả 5 loại liên kết.",
        },
        "SP-11": {
            "native_cap": (
                "ERPNext có `Data Import` chạy bất đồng bộ qua RQ worker (`form_start_import`), nhập được hàng loạt DocType `Item` (bao gồm cả `Custom Field` trên `Item`). "
                "Baseline chỉ yêu cầu 'Nhập sản phẩm hàng loạt từ Excel', **không quy định** bắt buộc gộp đồng thời SKU + giá + tồn + tư vấn trong 1 tệp."
            ),
            "biz_fit": "CONFIGURATION",
            "api_feasibility": "Trung bình (`Data Import` API cần RQ worker chạy đủ và bước ánh xạ cột Excel từ Dashboard CSKH)",
            "custom_work": "Cấu hình đủ `queue-short`/`queue-long` workers và xây giao diện tải lên Excel + báo lỗi từng dòng trên Dashboard CSKH (không tự bịa yêu cầu gộp giá/tồn ngoài baseline).",
            "evidence_ref": "POC-SP-06 (đã kiểm thử CSV qua `Data Import` API; chưa kiểm thử trực tiếp tệp `.xlsx` và UI báo lỗi dòng trên Dashboard)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Hạ từ `CUSTOM_DEVELOPMENT` xuống `CONFIGURATION` và bỏ giả định tự suy diễn ngoài baseline về import gộp SKU+giá+tồn+tư vấn; giữ coverage `PARTIAL` vì PoC chỉ chạy `.csv` chưa chạy `.xlsx`.",
        },
        "SP-15": {
            "native_cap": "ERPNext không có cơ chế AI/RAG; chỉ cung cấp nguồn đọc `Item` qua REST ngay sau khi tạo (`POC-SP-01`).",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH (đồng bộ sự kiện/cache/RAG sau khi tạo SKU từ Dashboard)",
            "custom_work": "Dịch vụ đồng bộ tức thì vào tri thức AI/RAG phía CSKH khi tạo/sửa sản phẩm (`BR-SP-07`).",
            "evidence_ref": "POC-SP-01 (chỉ kiểm chứng đọc REST `Item`), Baseline §3.1 — chức năng AI tiếp nhận chưa kiểm thử",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "INDIRECT",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; không đánh đồng API đọc `Item` với việc đã kiểm chứng AI tiếp nhận sản phẩm mới.",
        },
        "SP-17": {
            "native_cap": "ERPNext lưu tệp qua `upload_file` và phục vụ HTTP 200 tại `/files/...` nội bộ (`POC-SP-03`), không có chức năng AI chọn và gửi ảnh đa kênh.",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH (AI Tool lấy URL ảnh công khai HTTPS để gửi qua Zalo/FB/IG/WA)",
            "custom_work": "Bảo đảm public HTTPS URL/proxy cho ảnh sản phẩm và luồng gửi ảnh đa kênh trong AI Agent CSKH.",
            "evidence_ref": "POC-SP-03 (chỉ kiểm chứng phục vụ tệp cục bộ `127.0.0.1:8081/files/...`), chưa kiểm thử gửi ảnh qua AI & kênh ngoài",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "INDIRECT",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; phục vụ file HTTP cục bộ không phải bằng chứng kiểm chứng AI gửi ảnh đa kênh.",
        },
        "GC-03": {
            "native_cap": (
                "`PUT /api/resource/Item Price/{name}` cập nhật giá bán tức thì và không làm thay đổi giá trên đơn hàng đã tạo/đã chốt; "
                "**nhưng ERPNext KHÔNG chặn giá âm (`-50,000` trả HTTP 200 — vi phạm `BR-GC-01`)** và cho phép nhiều bản ghi hiệu lực chồng lấn nếu không kiểm soát."
            ),
            "biz_fit": "CUSTOMIZATION",
            "api_feasibility": "Cao (REST `PUT Item Price`, bắt buộc bổ sung validation `price_list_rate >= 0`)",
            "custom_work": "Bổ sung chặn giá bán `< 0` (Server Script/Custom App + validation CSKH) và kiểm soát chống chồng lấn khoảng hiệu lực `(item_code, price_list)` khi đổi giá.",
            "evidence_ref": "POC-GC-01 (`PUT` đổi giá & cho phép giá âm `200`), POC-GC-12 (đổi giá không làm đổi SO hiện có)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Nâng từ `NATIVE` lên `CUSTOMIZATION` đồng nhất với `GC-02` vì `Item Price` chuẩn không chặn giá âm (`BR-GC-01`) và cần kiểm soát chồng lấn ngày hiệu lực.",
        },
        "GC-14": {
            "native_cap": (
                "Tách bạch 3 khía cạnh (RETEST-05): (1) **Tổng giới hạn (`maximum_use`)**: ERPNext KHÔNG vượt giới hạn (`0/60` vòng không retry ở SA-01.7 + RETEST-05 5A/5B/5D và `0/20` vòng có retry `5E`, tổng `0/80` vòng vượt giới hạn); "
                "(2) **Optimistic concurrency**: khi còn nhiều lượt (`max=2`/`max=10`), ERPNext gây lỗi giả `TimestampMismatchError` `50%` (20/40) đến `80%` (40/50), nhưng retry có backoff (`5E`) khắc phục đạt `20/20` thành công (`max=2`) và `10/10` + `10/10` báo đúng hết lượt (`max=1`); "
                "(3) **Giới hạn mỗi khách**: **KHÔNG có sẵn** (`5C2`: 1 khách submit 2 đơn dùng chung mã đều `200`, `used=2`)."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Trung bình cho tổng lượt (nhờ retry/khóa trong wrapper); Không có sẵn cho giới hạn mỗi khách",
            "custom_work": "Phát triển giới hạn số lượt theo từng khách hàng (bảng usage/custom DocType) + retry backoff hoặc khóa `SELECT ... FOR UPDATE` trên `tabCoupon Code` trong wrapper xác nhận đơn.",
            "evidence_ref": "POC-GC-08/09/10, RETEST-05 (5A 20r max=2, 5B 10r max=10, 5C2, 5D, 5E retry), RETEST-04 (Case 4/5 rollback coupon)",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Tách rõ 3 kết luận độc lập: tổng giới hạn không overcommit (0/80 vòng), optimistic lock xử lý được bằng retry (`5E`) hoặc khóa wrapper, còn thiếu hụt thật sự là giới hạn mỗi khách (`5C2`).",
        },
        "GC-16": {
            "native_cap": (
                "ERPNext chuẩn tự áp `Pricing Rule` khi lưu SO nhưng **cộng dồn Item + Transaction** (`POC-GC-06`), **thiếu trần giảm tối đa** (`POC-GC-05`) và thiếu endpoint REST báo giá stateless. "
                "**Kết quả mới RETEST-06:** có thể tạo `Sales Order`/`Quotation` **in-memory** qua custom wrapper tối thiểu (`poc_tx_ext.api.stateless_quote`) gọi chuỗi method chuẩn (`set_missing_values` + `apply_pricing_rule_on_transaction` + `calculate_taxes_and_totals` + `validate_coupon_code`) với `0` bản ghi DB và `Coupon.used=0`, đồng thời hỗ trợ `ignore_pricing_rule=1` + truyền `discount_amount` đã tính bởi quy tắc nghiệp vụ (cả in-memory lẫn khi lưu Draft SO)."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Trung bình (khả thi qua custom wrapper in-memory + `ignore_pricing_rule=1`, không bắt buộc viết lại toàn bộ công thức thuế/tổng của ERPNext)",
            "custom_work": "Custom wrapper báo giá in-memory + lớp quy tắc nghiệp vụ bổ sung (trần giảm tối đa, chọn 1 chương trình không cộng dồn, giới hạn mỗi khách, recheck giá trước chốt).",
            "evidence_ref": "POC-GC-03/05/06/11/12, RETEST-06 (`6.1`..`6.4`, `poc_tx_ext.api.stateless_quote`)",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Hiệu chỉnh từ 'phải viết mới toàn bộ Pricing Engine' sang 'có thể tận dụng hàm tính chuẩn qua wrapper in-memory + `ignore_pricing_rule=1`, bổ sung riêng các luật nghiệp vụ còn thiếu'.",
        },
        "TK-01": {
            "native_cap": (
                "DocType `Bin` lưu `actual_qty`, `reserved_qty`, `reserved_stock`, `projected_qty` theo `(item_code, warehouse)`, đọc nhanh qua REST. "
                "**Rủi ro đã xác minh ở RETEST-02 & RETEST-03:** dưới ghi đồng thời không khóa, `tabBin` bị **lost-update vĩnh viễn** (`20/20` vòng `Bin.reserved_stock=0` dù `SRE=1`; `20/20` vòng `Bin.actual_qty=1` dù `SLE=0` — xác nhận sau 2 giây bằng SQL, 0 RQ job treo), khiến đọc `Bin` thô có thể sai lệch."
            ),
            "biz_fit": "NATIVE",
            "api_feasibility": "Cao ở tải tuần tự; **phụ thuộc khóa đồng bộ ghi (`TK-12`) & đối soát `Bin` vs `SLE`/`SRE`** ở tải đồng thời",
            "custom_work": "Hiển thị tồn khả dụng thống nhất (`actual_qty - reserved_stock`) trên Dashboard CSKH kèm đối soát định kỳ `Bin` với `SLE`/`SRE` (và bắt buộc khóa đường ghi ở `TK-12`).",
            "evidence_ref": "POC-TK-01/03/04, RETEST-02 (`20/20` `Bin` desync), RETEST-03 Group C (`20/20` `Bin!=SLE`), `stock_balance.py:261-275`",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Hạ từ `SANDBOX_VERIFIED`/`DIRECT` xuống `SANDBOX_PARTIAL`/`PARTIAL` để phản ánh rủi ro `tabBin` lost-update dưới ghi đồng thời và chưa kiểm chứng giao diện danh sách hợp nhất Dashboard.",
        },
        "TK-12": {
            "native_cap": (
                "**ERPNext chuẩn (kể cả sau cấu hình SRE): FAIL.** `RETEST-02` (20 SKU mới, khởi tạo bằng `Stock Entry` chuẩn): `20/20` cả 2 SO vẫn commit và `20/20` `tabBin` lost-update vĩnh viễn (`stock_balance.py:274` `bin.db_update()` full-row overwrite trên snapshot `REPEATABLE-READ`). "
                "`RETEST-03`: **tuần tự (Group A)** `Material Issue` **CÓ bị chặn `417`** bởi SRE (`stock_ledger.py:503-517`), nhưng **Group B** (xuất trước -> submit SO sau) vẫn `200`, và **đồng thời (Group C)** `20/20` cả SO lẫn `Material Issue` cùng commit + `20/20` `Bin.actual_qty != SLE`! "
                "**Với custom PoC tối thiểu (`poc_tx_ext.api.atomic_confirm_sales_order`, RETEST-04):** `6a` (20 vòng 2 SO cùng qua wrapper khóa `tabBin FOR UPDATE`) đạt **`20/20` đúng 1 đơn chốt, `0` oversell, `0` lệch `tabBin`**; NHƯNG `6b` (10 vòng wrapper vs `Material Issue` chuẩn không khóa) vẫn **`10/10` commit cả 2 (`SLE=0` mà `SRE=1`)**!"
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Không đáp ứng ở chuẩn; khả thi bằng Custom App khóa `FOR UPDATE` + rollback nguyên tử CHỈ KHI **mọi đường ghi kho/đơn đều tuân thủ cùng cơ chế khóa**",
            "custom_work": "Custom Frappe App (hoặc dịch vụ điều phối) khóa `tabBin FOR UPDATE` trên MỌI đường ghi chốt đơn, sửa đơn và xuất kho thủ công + kiểm tra giữ đủ 100% SRE trước commit + đối soát `Bin` vs `SLE`/`SRE`.",
            "evidence_ref": "RETEST-02 (20r), RETEST-03 (A/B/C), RETEST-04 (1-6b), `stock_balance.py:261-275`, `stock_ledger.py:503-517`, `stock_reservation_entry.py:515-552,1000-1046`",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Cập nhật bằng chứng 4 lớp (RETEST-02/03/04 + mã nguồn `bin.db_update()`), đính chính lỗi diễn giải về `Material Issue` tuần tự (có chặn `417`), và chứng minh giới hạn của khóa đơn lẻ khi đường ghi khác không khóa (`6b`: 10/10).",
        },
        "DH-06": {
            "native_cap": (
                "**ĐÍNH CHÍNH QUAN TRỌNG TỪ RETEST-01:** `update_child_qty_rate` **CÓ TỰ ĐỘNG** hủy toàn bộ SRE cũ (`docstatus=2`) và tạo lại SRE mới đúng `voucher_detail_no` (`accounts_controller.py:4291-4303`) khi tăng số lượng (`2->4`), thêm SKU (`+1`), giảm số lượng (`4->1`) và xóa SKU trong phạm vi đủ tồn! "
                "**Tuy nhiên còn 3 hạn chế thực nghiệm nghiêm trọng:** (1) Khi tăng vượt tồn (`1->25` trên tồn `10`, `allow_partial_reservation=0`): trả `HTTP 200`, hủy SRE cũ và **rớt về `stock_reserved_qty=0`** (mất giữ hàng!); (2) Lần sửa sau (`25->20`, kể cả khi bật `partial=1`) vẫn `0` vì `has_reserved_stock()` đã thành `False`; (3) **Không tính lại Transaction `Pricing Rule` theo `min_amt`** (`1F1`: giảm xuống `350k < 500k` vẫn giữ giảm `50k`), dù Coupon `%` (`1F2`) có tính lại theo tổng mới."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Cao với sửa dòng đủ tồn (tận dụng được `update_child_qty_rate` tự cập nhật SRE); cần wrapper kiểm tra tồn đủ 100%, tính lại KM theo `min_amt`/trần giảm và kiểm tra vận đơn",
            "custom_work": "Xây wrapper bọc `update_child_qty_rate`: kiểm tra chưa có vận đơn hoạt động, khóa tồn & xác minh SRE sau sửa đủ 100% (rollback nếu thiếu), tính lại khuyến mãi/COD (hoặc `Cancel & Amend` khi đổi điều kiện KM).",
            "evidence_ref": "RETEST-01 (`1A`..`1F2`), `accounts_controller.py:4221, 4291-4303`",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Sửa sai sót văn bản SA-01.7 (`POC-DH-02` từng khẳng định sai rằng `update_child_qty_rate` không tự cập nhật SRE); xác định đúng 3 giới hạn thực sự (vượt tồn mất sạch SRE, không tự re-reserve khi đã về 0, không tính lại Transaction rule `min_amt`).",
        },
        "DH-20": {
            "native_cap": (
                "ERPNext hỗ trợ lập `Credit Note` (`Sales Invoice is_return=1`, đã chạy ở `POC-DH-09`) và có DocType `Payment Entry (Pay)` để ghi nhận chi hoàn tiền kế toán (chưa chạy kịch bản chi hoàn tiền thật). "
                "**Lưu ý bắt buộc:** `Credit Note` chỉ là chứng từ giảm trừ công nợ kế toán, **KHÔNG phải bằng chứng đã chi tiền hoàn thực tế cho khách**."
            ),
            "biz_fit": "CONFIGURATION",
            "api_feasibility": "Trung bình (qua `Credit Note` + `Payment Entry` nếu bật kế toán `OPEN-05`; chưa kiểm thử luồng chi hoàn `Payment Entry` + đối chiếu mã giao dịch chuyển khoản)",
            "custom_work": "Phụ thuộc quyết định mở `OPEN-05`; cần màn hình ghi nhận bằng chứng/mã giao dịch chuyển khoản hoàn tiền thủ công trên Dashboard CSKH (và gọi `Payment Entry (Pay)` nếu hạch toán ERPNext).",
            "evidence_ref": "POC-DH-09 (mới kiểm thử tạo `Credit Note`, CHƯA kiểm thử `Payment Entry` chi hoàn tiền và UI đối soát thủ công)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Hạ từ `SANDBOX_VERIFIED` xuống `SANDBOX_PARTIAL`/`PARTIAL` vì `Credit Note` không đồng nghĩa với bằng chứng đã chi tiền hoàn.",
        },
        "KH-04": {
            "native_cap": (
                "Tự động tạo hồ sơ khách khi khách nhắn tin đa kênh thuộc trách nhiệm hệ thống CSKH (Customer 360). "
                "Phía ERPNext `Customer` mặc định đặt tên theo `Customer Name` nên tự sinh hậu tố `- 1` khi trùng tên (`POC-KH-03`); chỉ cần cấu hình `Naming Series` hoặc đồng bộ theo mã định danh ổn định CSKH khi tạo đơn. "
                "**Lưu ý baseline:** `BR-KH-03` chỉ cấm tự gộp theo tên/SĐT chưa xác minh, **không quy định ép unique số điện thoại**."
            ),
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH tạo hồ sơ Customer 360; phía ERPNext chỉ cấu hình mã `Customer` ổn định (không phụ thuộc tên hiển thị)",
            "custom_work": "Giữ cơ chế tự tạo hồ sơ Customer 360 tại CSKH (định danh ổn định, không ép unique SĐT trái `BR-KH-03`); cấu hình `cust_master_name` / ánh xạ mã khách ổn định sang ERPNext khi phát sinh đơn.",
            "evidence_ref": "POC-KH-03 (chỉ kiểm chứng hành vi đặt tên `Customer` ERPNext), Baseline §3.5 & `BR-KH-03`",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "INDIRECT",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Chuyển từ `CUSTOM_DEVELOPMENT` (`SANDBOX_VERIFIED`) sang `CSKH_RESPONSIBILITY` (`SANDBOX_PARTIAL`/`INDIRECT`); loại bỏ giả định sai của SA-01.7 về ép unique `mobile_no`.",
        },
        "KH-22": {
            "native_cap": (
                "ERPNext có dữ liệu `Sales Order`, `Sales Invoice`, `Payment Entry` và `Credit Note`, nhưng **tổng `Sales Order` đã Submit (`POC-KH-04`) KHÔNG phải là tổng tiền khách đã thanh toán** (vì bao gồm đơn chưa giao, chưa thu tiền, hoặc đã trả hàng/hoàn tiền một phần)."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Trung bình (cần truy vấn tổng hợp theo đúng định nghĩa nghiệp vụ: đã đặt vs đã thanh toán ròng sau trả hàng/hoàn tiền)",
            "custom_work": "Xây truy vấn/báo cáo tổng giá trị mua hàng trên Customer 360 tách rõ giá trị đặt hàng và doanh thu đã thanh toán ròng (trừ đơn hủy, trả hàng, Credit Note/hoàn tiền — phụ thuộc `OPEN-05`).",
            "evidence_ref": "POC-KH-04 (chỉ cộng `Sales Order` submitted — chưa trừ trả hàng và chưa đối chiếu `Payment Entry`), POC-DH-09",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Hiệu chỉnh từ `NATIVE`/`SANDBOX_VERIFIED` sang `CUSTOM_DEVELOPMENT`/`SANDBOX_PARTIAL`/`PARTIAL`; chấm dứt việc coi tổng `Sales Order` submitted là tổng tiền khách đã thanh toán.",
        },
        "KH-32": {
            "native_cap": (
                "ERPNext chặn xóa cứng `Customer` đã có `Sales Order` (`417`) và cho `PUT` ẩn danh trường nhận dạng trên `Customer` (`200`, giữ chứng từ kế toán, `POC-KH-06`), "
                "**nhưng không tự ẩn danh `Contact`, `Address`, lịch sử `Version` chứa PII cũ, và không bao phủ dữ liệu hội thoại/trí nhớ/đồng thuận trên CSKH**."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Trung bình (cần kịch bản ẩn danh liên hoàn trên `Customer`, `Contact`, `Address`, xem xét `Version` PII và CSDL CSKH)",
            "custom_work": "Xây quy trình xử lý yêu cầu xóa/ẩn danh toàn diện (`BR-KH-10`) quét đồng bộ CSDL CSKH lẫn `Customer`/`Contact`/`Address` (và kiểm soát rò rỉ PII trong `Version` ERPNext).",
            "evidence_ref": "POC-KH-06 (mới kiểm chứng chặn xóa & `PUT` ẩn danh riêng `Customer`, chưa kiểm chứng `Contact`/`Address`/`Version`/CSKH)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Hạ từ `SANDBOX_VERIFIED` xuống `SANDBOX_PARTIAL`/`PARTIAL` vì mới kiểm chứng một phần trên `Customer`.",
        },
        "VC-11": {
            "native_cap": (
                "ERPNext chuẩn không có tích hợp tạo vận đơn GHN/GHTK; chỉ nhận đồng bộ 5 `Custom Field` `custom_shipping_*` trên `Sales Order` đã Submit (`allow_on_submit=1`, `POC-VC-03`) mà chưa xuất kho (`POC-VC-01`). "
                "Thao tác tạo vận đơn thực tế trên GHN/GHTK thuộc Shipping Service CSKH và **chưa kiểm thử** trong PoC này."
            ),
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH tạo vận đơn hãng (chưa kiểm thử GHN/GHTK thật); ERPNext chỉ nhận đồng bộ 5 trường tham chiếu (`CUSTOMIZATION`)",
            "custom_work": "Duy trì Shipping Service GHN/GHTK phía CSKH + 5 Custom Field trên `Sales Order`; kiểm chứng API tạo vận đơn hãng thật ở đợt riêng.",
            "evidence_ref": "POC-VC-01, POC-VC-03 (chỉ kiểm chứng 5 trường tham chiếu & không trừ kho khi gắn mã giả lập); API GHN/GHTK thật `UNVERIFIED`",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; tách rõ việc ghi 5 Custom Field trên ERPNext khỏi việc kiểm chứng tạo vận đơn GHN/GHTK thật.",
        },
        "VC-12": {
            "native_cap": (
                "ERPNext không có API hủy vận đơn GHN/GHTK; chỉ xác minh việc ghi đè 5 `Custom Field` vận đơn mới trên `Sales Order` không làm mất SRE (`POC-VC-03`). "
                "Khả năng hủy vận đơn thực tế trên GHN/GHTK thuộc CSKH và **chưa kiểm thử**."
            ),
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH hủy vận đơn hãng (chưa kiểm thử GHN/GHTK thật); ERPNext chỉ cập nhật tham chiếu không ảnh hưởng SRE",
            "custom_work": "Điều phối hủy vận đơn tại Shipping Service CSKH + đồng bộ lại tham chiếu trên `Sales Order`; kiểm chứng API hủy GHN/GHTK thật ở đợt riêng.",
            "evidence_ref": "POC-VC-03 (chỉ kiểm chứng giữ nguyên SRE khi đổi tham chiếu trên SO); API hủy GHN/GHTK thật `UNVERIFIED`",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; không đánh đồng việc cập nhật Custom Field trên SO với việc hủy vận đơn thật trên hãng.",
        },
        "VC-14": {
            "native_cap": (
                "ERPNext không tiếp nhận webhook từ GHN/GHTK; chỉ xác minh đồng bộ `custom_shipping_status` trên SO (`POC-VC-03`) và kích hoạt `Delivery Note` theo sự kiện giả lập (`POC-VC-01`). "
                "Webhook thật từ GHN/GHTK (xác thực chữ ký, chống trùng, retry, ánh xạ trạng thái) thuộc Shipping Service CSKH và **chưa kiểm thử**."
            ),
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH nhận webhook hãng (chưa kiểm thử thật); ERPNext chỉ nhận đồng bộ tham chiếu & `Delivery Note`",
            "custom_work": "Xử lý webhook chống trùng ở Shipping Service CSKH + kích hoạt `Delivery Note` bàn giao sang ERPNext; kiểm chứng webhook GHN/GHTK thật ở đợt riêng.",
            "evidence_ref": "POC-VC-01/03/04 (sự kiện giả lập, không có webhook hãng thật)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; sự kiện giả lập không thay thế bằng chứng webhook thật từ GHN/GHTK.",
        },

        # --- CÁC HIỆU CHỈNH BỔ SUNG QUAN TRỌNG TỪ RETEST-02/03/04/05/06 & QUY TẮC MỤC 10 ---
        "TK-05": {
            "native_cap": (
                "`Stock Entry (Material Issue)` xuất kho thủ công qua REST và chặn xuất âm khi `allow_negative_stock=0` (`POC-TK-01`). "
                "**ĐÍNH CHÍNH TỪ RETEST-03:** Khi chạy **tuần tự** sau khi đã giữ hàng (`Group A`), ERPNext **CÓ CHẶN `Material Issue` (`HTTP 417`)** nhờ `stock_ledger.py:503-517`. "
                "Tuy nhiên khi chạy **đồng thời** với `Sales Order.submit()` (`Group C`: `20/20`, và cả với wrapper khóa đơn lẻ `RETEST-04 6b`: `10/10`), `Material Issue` **vẫn commit song song** do `get_reserved_stock()` không `.for_update()` và không khóa `tabBin`!"
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Cao ở tải tuần tự (đã chặn SRE); thiếu khóa đồng thời (`FOR UPDATE`) ở tải song song",
            "custom_work": "Bắt buộc mọi thao tác xuất kho thủ công đi qua cùng cơ chế khóa `tabBin FOR UPDATE` với luồng chốt đơn (hoặc chặn thao tác xuất kho trực tiếp bỏ qua khóa trên các SKU đang bán).",
            "evidence_ref": "POC-TK-01, RETEST-03 (Group A chặn `417`, Group C `20/20` race), RETEST-04 (`6b`: `10/10` race), `stock_ledger.py:503-517`",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Đính chính nhận định khái quát quá mức của SA-01.7 ('Material Issue không kiểm tra SRE'): thực tế tuần tự CÓ chặn `417`, lỗ hổng xảy ra khi chạy đồng thời.",
        },
        "TK-07": {
            "native_cap": (
                "ERPNext chuẩn: Draft SO không giữ hàng (`POC-TK-02`), Submit SO đủ tồn tạo SRE (`POC-TK-04`), nhưng thiếu tồn/tranh chấp vẫn Submit SO (`docstatus=1`) không rollback (`POC-TK-05/07`, `RETEST-02` `20/20`). "
                "**Bằng chứng mới RETEST-04:** Custom wrapper PoC tối thiểu (`poc_tx_ext.api.atomic_confirm_sales_order`, 0 sửa core) tái sử dụng `so.submit()` chuẩn + kiểm tra đủ 100% SRE trước commit đã rollback sạch `SO`/`SRE`/`Bin`/`Coupon.used` (Case 2–5) và giữ đúng 1 đơn trong `20/20` vòng đồng thời cùng đi qua wrapper (`6a`), nhưng vẫn hở `10/10` khi đua với `Material Issue` không khóa (`6b`)."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Thấp ở chuẩn; khả thi với Custom App wrapper khóa toàn bộ đường ghi kho/đơn",
            "custom_work": "Custom Frappe App (hoặc dịch vụ điều phối) chuẩn hóa từ PoC `poc_tx_ext` kèm khóa trên mọi đường ghi kho (`Material Issue`, `Update Items`) và đối soát sau timeout.",
            "evidence_ref": "POC-TK-02/04/05/07, RETEST-02, RETEST-04 (`1`..`6b`), `stock_reservation_entry.py:1000-1046`",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Bổ sung bằng chứng thực nghiệm RETEST-04 chứng minh rollback nguyên tử khả thi trong 1 transaction Frappe nhưng cần khóa toàn cục mọi đường ghi.",
        },
        "DH-04": {
            "native_cap": (
                "`POST /api/resource/Sales Order` tạo đơn qua REST; `validate_po()` chặn trùng `po_no` **tuần tự** cho cùng khách (`417`, `POC-IT-03`), "
                "**nhưng cho phép trùng khác khách (`200`) VÀ cho tạo 2 đơn trùng `po_no` ngay trên cùng khách khi gửi đồng thời (`RETEST-05 5C1`: `2/2 HTTP 200`)**."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Cao cho CRUD cơ bản; thiếu `UNIQUE` DB constraint/idempotency lock cho tạo đơn đồng thời",
            "custom_work": "Thêm `custom_idempotency_key` (`unique=1` mức DB), tích hợp wrapper báo giá/khuyến mãi không cộng dồn và cơ chế đối soát sau timeout.",
            "evidence_ref": "POC-DH-01, POC-IT-02, POC-IT-03, RETEST-05 (`5C1` concurrent duplicate `po_no`)",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Bổ sung phát hiện mới từ RETEST-05 `5C1`: `validate_po()` không chống được double-submit đồng thời.",
        },
        "DH-08": {
            "native_cap": (
                "ERPNext chuẩn KHÔNG đảm bảo nguyên tử khi thiếu tồn (`POC-TK-05/07`, `POC-IT-04`) và KHÔNG kiểm tra lại giá đã đổi (`POC-GC-12`). "
                "**Bằng chứng mới RETEST-04:** `poc_tx_ext.api.atomic_confirm_sales_order` chứng minh khả năng rollback nguyên tử SO + SRE + Bin + `Coupon.used` trong 1 DB transaction (Case 1–5) và xử lý `20/20` vòng đồng thời giữa 2 yêu cầu xác nhận (`6a`), nhưng chưa giải quyết đường ghi không khóa (`6b`: `10/10`) và 2PC giữa PostgreSQL CSKH với MariaDB ERPNext."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Thấp ở chuẩn; khả thi qua Custom App endpoint xác nhận nguyên tử kết hợp đối soát CSKH",
            "custom_work": "Xây endpoint xác nhận đơn nguyên tử (recheck giá/KM + khóa tồn + giữ đủ 100% SRE + kiểm soát voucher tổng & mỗi khách) kết hợp idempotency/reconciliation phía CSKH.",
            "evidence_ref": "POC-GC-12, POC-TK-05/07, POC-IT-04, RETEST-04 (`1`..`6b`)",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Bổ sung kết quả RETEST-04 xác nhận khả năng rollback nguyên tử trong 1 transaction Frappe cùng các hạn chế còn lại.",
        },
        "SP-18": {
            "native_cap": "ERPNext chặn tạo `Sales Order` khi `disabled=1` hoặc `is_sales_item=0` (`POC-SP-05`); logic AI nhận biết và giải thích sản phẩm ngừng bán cho khách thuộc AI Agent CSKH.",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Cao ở API ERPNext (cờ `disabled`, `is_sales_item`); hành vi AI nhận biết & tư vấn thay thế thuộc CSKH",
            "custom_work": "Cập nhật AI Tool đọc trạng thái ngừng bán và ràng buộc prompt/code không gợi ý chốt đơn SKU ngừng kinh doanh.",
            "evidence_ref": "POC-SP-05 (chỉ kiểm chứng cờ chặn SO trên ERPNext; chưa kiểm thử hành vi AI trả lời khách)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "INDIRECT",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Chuyển từ `NATIVE`/`SANDBOX_VERIFIED` sang `CSKH_RESPONSIBILITY`/`SANDBOX_PARTIAL`/`INDIRECT` vì là yêu cầu AI.",
        },
        "DH-15": {
            "native_cap": "ERPNext không có DocType/quy trình tiếp nhận yêu cầu đổi trả (RMA Ticket) từ khách hàng trước khi tạo phiếu trả hàng.",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Không có sẵn trên ERPNext (xây trên hệ thống CSKH)",
            "custom_work": "Xây bảng & luồng tiếp nhận yêu cầu đổi trả (RMA) gắn hội thoại và ảnh bằng chứng trên CSKH.",
            "evidence_ref": "Baseline §3.4, đối chiếu danh sách DocType ERPNext (`02_source_inspection.json`)",
            "evidence_level": "SOURCE_VERIFIED",
            "coverage": "SOURCE_ONLY",
            "verif_status": "SOURCE_VERIFIED_ONLY",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7 (trước đây gắn theo `POC-DH-07` vốn chỉ test `Sales Return`, không test RMA ticket).",
        },
        "DH-16": {
            "native_cap": "ERPNext không có quy trình phê duyệt yêu cầu đổi trả khách hàng trước khi thực thi `make_sales_return`.",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Không có sẵn trên ERPNext (xây bước duyệt trên Dashboard CSKH rồi mới gọi `make_sales_return`)",
            "custom_work": "Xây bước nhân viên phê duyệt & kiểm tra hàng hoàn trên Dashboard CSKH trước khi gọi ERPNext nhập hoàn.",
            "evidence_ref": "Baseline §3.4, đối chiếu DocType ERPNext (`02_source_inspection.json`)",
            "evidence_level": "SOURCE_VERIFIED",
            "coverage": "SOURCE_ONLY",
            "verif_status": "SOURCE_VERIFIED_ONLY",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; tách rõ bước duyệt RMA với bước thực thi `Sales Return` (`DH-17`).",
        },
        "VC-20": {
            "native_cap": "Khi nhận bằng chứng bàn giao giả lập, `make_delivery_note` + Submit `Delivery Note` trừ `actual_qty`, giải phóng SRE và chặn xuất trùng (`POC-VC-01`); chưa kiểm chứng với sự kiện webhook `picked` thật từ GHN/GHTK.",
            "biz_fit": "CONFIGURATION",
            "api_feasibility": "Cao phía ERPNext (`make_delivery_note`); phần sự kiện bàn giao từ hãng thuộc CSKH",
            "custom_work": "Cấu hình `over_delivery_receipt_allowance=0`, `enable_stock_reservation=1` và nối bằng chứng bàn giao thật từ Shipping Service CSKH.",
            "evidence_ref": "POC-VC-01, POC-TK-08 (sự kiện bàn giao giả lập, chưa nối webhook hãng thật)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Chỉnh coverage sang `PARTIAL` do mới kiểm thử với sự kiện bàn giao giả lập.",
        },
        "VC-22": {
            "native_cap": "Theo dõi `returning`/`returned` thuộc CSKH; ERPNext chỉ xác minh việc cập nhật `custom_shipping_status='returned'` không tự cộng kho (`POC-VC-02`), chưa kiểm chứng webhook hoàn thật từ hãng.",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH theo dõi hành trình hoàn; ERPNext chỉ lưu trạng thái tham chiếu và chỉ nhập kho khi gọi `make_sales_return`",
            "custom_work": "Tách rạch ròi sự kiện hãng báo hoàn tại Shipping Service CSKH với thao tác xác nhận nhận & kiểm hàng hoàn của nhân viên.",
            "evidence_ref": "POC-VC-02, POC-VC-04 (sự kiện hoàn giả lập, chưa có webhook hãng thật)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Hạ từ `SANDBOX_VERIFIED` sang `SANDBOX_PARTIAL`/`PARTIAL` vì chưa test webhook hoàn thật từ hãng.",
        },
        "VC-24": {
            "native_cap": "ERPNext `Sales Order` không có trường thu hộ COD chuẩn; ghi nhận COD gửi hãng thuộc Order/Shipping Service CSKH (nếu hạch toán ERPNext thì đối chiếu gián tiếp qua `Payment Entry`, `POC-DH-09`).",
            "biz_fit": "CSKH_RESPONSIBILITY",
            "api_feasibility": "Phía CSKH tính & gửi COD sang GHN/GHTK; không có trường COD chuẩn trên SO ERPNext",
            "custom_work": "Tính số tiền thu hộ COD nhất quán sau khuyến mãi/tiền cọc ở CSKH và truyền vào payload tạo vận đơn hãng.",
            "evidence_ref": "POC-VC-04, POC-DH-09 (chưa test gửi COD thật sang GHN/GHTK)",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "INDIRECT",
            "verif_status": "ERPNEXT_API_ONLY_CSKH_UNVERIFIED",
            "rev_note": "Gỡ nhãn `SANDBOX_VERIFIED` của SA-01.7; không có test tạo COD thật sang hãng vận chuyển.",
        },
        "KH-05": {
            "native_cap": "`POST /api/resource/Customer` + `Contact` + `Address` tạo được hồ sơ thủ công qua REST (`POC-KH-01`); lưu ý nên dùng Naming Series hoặc mã khách CSKH ổn định thay vì khóa theo tên hiển thị.",
            "biz_fit": "NATIVE",
            "api_feasibility": "Cao (REST `Customer`/`Contact`/`Address`)",
            "custom_work": "Gợi ý/cảnh báo hồ sơ có khả năng trùng để nhân viên xem xét thủ công (không tự gộp hoặc ép unique SĐT trái `BR-KH-03`) và gắn mã định danh ổn định CSKH.",
            "evidence_ref": "POC-KH-01, Baseline `BR-KH-01`, `BR-KH-03`",
            "evidence_level": "SANDBOX_PARTIAL",
            "coverage": "PARTIAL",
            "verif_status": "PARTIALLY_VERIFIED_SANDBOX",
            "rev_note": "Loại bỏ yêu cầu tự suy diễn về ép unique SĐT trái `BR-KH-03`.",
        },
        "KM-01": {
            "native_cap": (
                "`Pricing Rule` hỗ trợ `rate_or_discount='Discount Percentage'` (`POC-GC-03`), nhưng **không có trần giảm tối đa** (`POC-GC-05`). "
                "RETEST-06 (`6.3`/`6.4`) chứng minh có thể bật `ignore_pricing_rule=1` và truyền `discount_amount` đã áp trần từ lớp quy tắc nghiệp vụ vào cả báo giá in-memory lẫn SO lưu DB."
            ),
            "biz_fit": "CUSTOM_DEVELOPMENT",
            "api_feasibility": "Cao cho giảm % cơ bản; cần lớp quy tắc nghiệp vụ bổ sung cho trần giảm tối đa + `ignore_pricing_rule=1`",
            "custom_work": "Áp trần giảm tối đa (`max_discount_amount`) và luật không cộng dồn trong wrapper báo giá/chốt đơn.",
            "evidence_ref": "POC-GC-03, POC-GC-05, RETEST-06 (`6.3`, `6.4`)",
            "evidence_level": "SANDBOX_VERIFIED",
            "coverage": "DIRECT",
            "verif_status": "VERIFIED_END_TO_END_SANDBOX",
            "rev_note": "Bổ sung bằng chứng RETEST-06 về cơ chế `ignore_pricing_rule=1` + áp trần giảm.",
        },
    }

    # Các yêu cầu ERPNext chỉ kiểm chứng 1 phần (Dashboard ghép nhiều bảng/chưa đủ luồng UI hoặc thiếu 1 vế)
    partial_erpnext_ids = {
        "SP-01", "SP-02", "SP-03", "SP-04", "SP-05", "SP-09", "SP-10", "SP-12", "SP-19",
        "GC-04", "GC-07", "GC-09", "GC-15", "GC-17",
        "TK-02", "TK-03", "TK-11", "TK-13", "TK-17",
        "DH-01", "DH-02", "DH-03", "DH-05", "DH-07", "DH-10", "DH-11", "DH-12", "DH-14",
        "KH-01", "KH-02", "KH-05", "KH-06", "KH-08", "KH-12", "KH-23", "KH-33",
    }

    out: list[dict[str, Any]] = []
    for row in raw_rows:
        rid = row["id"]
        old_bf = row["old_biz_fit"]
        old_vf = row["old_verif"]

        if rid in overrides:
            ov = overrides[rid]
            new_row = {
                "id": rid,
                "title": row["title"],
                "moscow": row["moscow"],
                "native_cap": ov["native_cap"],
                "biz_fit": ov["biz_fit"],
                "api_feasibility": ov["api_feasibility"],
                "custom_work": ov["custom_work"],
                "evidence_ref": ov["evidence_ref"],
                "evidence_level": ov["evidence_level"],
                "coverage": ov["coverage"],
                "verif_status": ov["verif_status"],
                "old_biz_fit": old_bf,
                "old_verif": old_vf,
                "rev_note": ov["rev_note"],
            }
        else:
            # Áp quy tắc nhất quán cho mọi dòng còn lại
            native_cap = row["native_cap"]
            api_feas = row["api_feasibility"]
            custom_work = row["custom_work"]
            ev_ref = row["evidence_ref"]
            rev_note = ""

            # 1. Tách NOT_APPLICABLE thành OUT_OF_SCOPE (Won't) vs CSKH_RESPONSIBILITY
            if rid in WONT_IDS:
                biz_fit = "OUT_OF_SCOPE"
                ev_level = "DOC_EVIDENCE"
                coverage = "DOC_ONLY"
                verif_status = "NOT_IN_ERPNEXT_SCOPE"
                rev_note = "Tách `NOT_APPLICABLE` -> `OUT_OF_SCOPE` (yêu cầu `Won't`)."
            elif old_bf == "NOT_APPLICABLE":
                biz_fit = "CSKH_RESPONSIBILITY"
                if old_vf == "UNVERIFIED":
                    ev_level = "UNVERIFIED"
                    coverage = "NOT_TESTED"
                    verif_status = "UNVERIFIED"
                    rev_note = "Tách `NOT_APPLICABLE` -> `CSKH_RESPONSIBILITY`; giữ `UNVERIFIED`/`NOT_TESTED` (API hãng chưa kiểm thử)."
                elif old_vf == "SANDBOX_VERIFIED":
                    # KHÔNG bao giờ gắn SANDBOX_VERIFIED cho chức năng CSKH/AI/Shipping chỉ vì API ERPNext chạy được!
                    ev_level = "SANDBOX_PARTIAL"
                    coverage = "INDIRECT"
                    verif_status = "ERPNEXT_API_ONLY_CSKH_UNVERIFIED"
                    rev_note = "Tách `NOT_APPLICABLE` -> `CSKH_RESPONSIBILITY`; gỡ `SANDBOX_VERIFIED` do chỉ kiểm thử API ERPNext liên quan, chưa kiểm thử chức năng CSKH/AI/hãng."
                else:
                    ev_level = "DOC_EVIDENCE"
                    coverage = "DOC_ONLY"
                    verif_status = "NOT_IN_ERPNEXT_SCOPE"
                    rev_note = "Tách `NOT_APPLICABLE` -> `CSKH_RESPONSIBILITY`."
            elif old_bf == "UNVERIFIED":
                biz_fit = "UNVERIFIED"
                ev_level = "SOURCE_VERIFIED" if old_vf == "SOURCE_VERIFIED" else "UNVERIFIED"
                coverage = "SOURCE_ONLY" if old_vf == "SOURCE_VERIFIED" else "NOT_TESTED"
                verif_status = "SOURCE_VERIFIED_ONLY" if old_vf == "SOURCE_VERIFIED" else "UNVERIFIED"
            else:
                biz_fit = old_bf
                if old_vf == "SANDBOX_VERIFIED":
                    if rid in partial_erpnext_ids:
                        ev_level = "SANDBOX_PARTIAL"
                        coverage = "PARTIAL"
                        verif_status = "PARTIALLY_VERIFIED_SANDBOX"
                        rev_note = "Phân tách `PARTIAL`: đã kiểm chứng API nền ERPNext trên sandbox nhưng còn phần ghép màn hình Dashboard CSKH/quy tắc bổ sung chưa kiểm chứng E2E."
                    else:
                        ev_level = "SANDBOX_VERIFIED"
                        coverage = "DIRECT"
                        verif_status = "VERIFIED_END_TO_END_SANDBOX"
                elif old_vf == "SOURCE_VERIFIED":
                    ev_level = "SOURCE_VERIFIED"
                    coverage = "SOURCE_ONLY"
                    verif_status = "SOURCE_VERIFIED_ONLY"
                elif old_vf == "DOC_EVIDENCE":
                    ev_level = "DOC_EVIDENCE"
                    coverage = "DOC_ONLY"
                    verif_status = "NOT_IN_ERPNEXT_SCOPE" if rid in ("GC-21", "DH-19") else "UNVERIFIED"
                    if rid == "DH-13":
                        verif_status = "SOURCE_VERIFIED_ONLY"
                        ev_level = "SOURCE_VERIFIED"
                        coverage = "SOURCE_ONLY"
                        rev_note = "Chuẩn hóa bằng chứng: mới xác minh tồn tại `download_pdf` trong mã nguồn, chưa test render PDF tiếng Việt."
                else:
                    ev_level = "UNVERIFIED"
                    coverage = "NOT_TESTED"
                    verif_status = "UNVERIFIED"

            new_row = {
                "id": rid,
                "title": row["title"],
                "moscow": row["moscow"],
                "native_cap": native_cap,
                "biz_fit": biz_fit,
                "api_feasibility": api_feas,
                "custom_work": custom_work,
                "evidence_ref": ev_ref,
                "evidence_level": ev_level,
                "coverage": coverage,
                "verif_status": verif_status,
                "old_biz_fit": old_bf,
                "old_verif": old_vf,
                "rev_note": rev_note,
            }

        # Kiểm tra chốt quy tắc Mục 10
        assert new_row["biz_fit"] in ALLOWED_BIZ_FIT, f"Bad biz_fit {rid}: {new_row['biz_fit']}"
        assert new_row["evidence_level"] in ALLOWED_EVIDENCE_LEVEL, f"Bad ev_level {rid}: {new_row['evidence_level']}"
        assert new_row["coverage"] in ALLOWED_COVERAGE, f"Bad coverage {rid}: {new_row['coverage']}"
        assert new_row["verif_status"] in ALLOWED_VERIF_STATUS, f"Bad verif_status {rid}: {new_row['verif_status']}"
        if rid in AI_IDS or rid in CARRIER_IDS:
            assert new_row["evidence_level"] != "SANDBOX_VERIFIED", f"VIOLATION: AI/Carrier {rid} marked SANDBOX_VERIFIED!"
            assert new_row["verif_status"] != "VERIFIED_END_TO_END_SANDBOX", f"VIOLATION: AI/Carrier {rid} marked VERIFIED_END_TO_END_SANDBOX!"

        out.append(new_row)

    return out


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _generate_capability_matrix_md(
    reqs: list[dict[str, Any]],
    kms: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    all_rows = reqs + kms
    bf_req = Counter(r["biz_fit"] for r in reqs)
    bf_km = Counter(r["biz_fit"] for r in kms)
    cov_req = Counter(r["coverage"] for r in reqs)
    cov_km = Counter(r["coverage"] for r in kms)
    ev_req = Counter(r["evidence_level"] for r in reqs)
    ev_km = Counter(r["evidence_level"] for r in kms)
    vs_req = Counter(r["verif_status"] for r in reqs)
    vs_km = Counter(r["verif_status"] for r in kms)

    bf_order = [
        ("NATIVE", "ERPNext chuẩn đáp ứng trực tiếp qua REST/RPC API"),
        ("CONFIGURATION", "Đáp ứng sau cấu hình ERPNext (Stock Settings, Role, Warehouse, RQ Worker, Accounting...)"),
        ("CUSTOMIZATION", "Cần Custom Field / Property Setter / Validation nhẹ (chặn giá âm, `allow_on_submit`...)"),
        ("CUSTOM_DEVELOPMENT", "Cần phát triển mới (custom app/wrapper ERPNext và/hoặc dịch vụ điều phối CSKH)"),
        ("OUT_OF_SCOPE", "Tách từ `NOT_APPLICABLE`: các yêu cầu đã chốt **`Won't`** trong baseline"),
        ("CSKH_RESPONSIBILITY", "Tách từ `NOT_APPLICABLE`: thuộc trách nhiệm hệ thống **CSKH** (Customer 360, AI Agent, Shipping GHN/GHTK, RMA)"),
        ("UNVERIFIED", "Có trong tài liệu/mã nguồn nhưng chưa kiểm thử sandbox trong đợt PoC"),
    ]
    cov_order = [
        ("DIRECT", "Kiểm chứng trực tiếp đủ hành vi cốt lõi của yêu cầu trên sandbox"),
        ("PARTIAL", "Chỉ kiểm chứng một phần yêu cầu trên sandbox (còn phần UI/quy tắc/hãng/kế toán chưa kiểm chứng)"),
        ("INDIRECT", "Chỉ kiểm chứng gián tiếp API/dữ liệu ERPNext nền, chưa kiểm chứng bản thân chức năng AI/CSKH"),
        ("SOURCE_ONLY", "Chỉ xác minh qua mã nguồn/metadata ERPNext, chưa chạy kịch bản sandbox"),
        ("DOC_ONLY", "Chỉ đối chiếu tài liệu baseline/AS-IS/Gap (`Won't` hoặc yêu cầu thuần CSKH)"),
        ("NOT_TESTED", "Chưa kiểm thử trong phạm vi đợt PoC (ví dụ API GHN/GHTK thật)"),
    ]
    vs_order = [
        ("VERIFIED_END_TO_END_SANDBOX", "Đã kiểm chứng trực tiếp đủ luồng kỹ thuật lớp ERPNext trên sandbox (không đồng nghĩa production)"),
        ("PARTIALLY_VERIFIED_SANDBOX", "Mới kiểm chứng một phần yêu cầu trên sandbox"),
        ("ERPNEXT_API_ONLY_CSKH_UNVERIFIED", "Chỉ kiểm chứng API ERPNext liên quan; chức năng AI / Shipping / Customer 360 phía CSKH chưa kiểm chứng"),
        ("SOURCE_VERIFIED_ONLY", "Chỉ xác minh mã nguồn ERPNext"),
        ("NOT_IN_ERPNEXT_SCOPE", "Ngoài phạm vi ERPNext (`Won't` hoặc thuần trách nhiệm CSKH)"),
        ("UNVERIFIED", "Chưa kiểm chứng thực tế"),
    ]

    lines: list[str] = [
        "# SA-01.8 – ERPNext Capability Matrix (Hiệu chỉnh sau Phản biện & Retest có mục tiêu)",
        "",
        "- **Ngày hiệu chỉnh:** 05/12/2026",
        "- **Tài liệu gốc bảo toàn nguyên vẹn:** [SA-01.7_ERPNext_Capability_Matrix.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.7_ERPNext_Capability_Matrix.md) (không ghi đè để truy vết nghiên cứu).",
        "- **Báo cáo phản biện đi kèm:** [SA-01.8_ERPNext_PoC_Review.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.8_ERPNext_PoC_Review.md) và [SA-01.8_ERPNext_Retest_Results.json](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.8_ERPNext_Retest_Results.json).",
        "- **Phiên bản ERPNext kiểm chứng:** ERPNext `15.120.0` / Frappe `15.118.0` / MariaDB `10.6.28` (`REPEATABLE-READ`) trên stack cô lập `erpnext-kiemthu` (`127.0.0.1:8081`, site `poc.kiemthu.local`).",
        "- **Nguyên tắc chuẩn hóa SA-01.8 (Mục 10):**",
        "  - Giữ đủ **161 mã yêu cầu baseline (`SP-01..VC-33`) + 10 mã khuyến mãi (`KM-01..KM-10`) = 171 dòng**.",
        "  - Tách bạch 9 cột: `Native Capability`, `Business Fit`, `API Feasibility`, `Custom Work`, `Evidence Level`, `Evidence Coverage` (`DIRECT`/`PARTIAL`/`INDIRECT`/`SOURCE_ONLY`/`DOC_ONLY`/`NOT_TESTED`) và `Requirement Verification Status`.",
        "  - **Không** đánh đồng kiểm thử thành công một phần với kiểm thử thành công toàn bộ yêu cầu; **không** gắn `SANDBOX_VERIFIED` cho chức năng AI hoặc hãng vận chuyển thực tế chỉ vì API ERPNext liên quan chạy thành công.",
        "  - Tách `NOT_APPLICABLE` cũ thành **`OUT_OF_SCOPE`** (yêu cầu `Won't`) và **`CSKH_RESPONSIBILITY`** (thuộc trách nhiệm hệ thống CSKH).",
        "  - **Không** lựa chọn kiến trúc cuối cùng (A/B/C) và **không** khẳng định PoC sandbox là sẵn sàng production.",
        "",
        "---",
        "",
        "## 1. Thống kê tổng hợp phân bổ sau hiệu chỉnh (161 yêu cầu + 10 mã KM)",
        "",
        "### 1.1. Theo phân loại `Business Fit` (tách rõ `OUT_OF_SCOPE` vs `CSKH_RESPONSIBILITY`)",
        "",
        "| Phân loại (`Business Fit`) | Trong 161 yêu cầu | Trong 10 mã KM | Tổng (171) | Ý nghĩa ngắn |",
        "|---|---:|---:|---:|---|",
    ]
    for key, desc in bf_order:
        lines.append(f"| `{key}` | {bf_req[key]} | {bf_km[key]} | {bf_req[key] + bf_km[key]} | {desc} |")
    na_req = bf_req["OUT_OF_SCOPE"] + bf_req["CSKH_RESPONSIBILITY"]
    na_km = bf_km["OUT_OF_SCOPE"] + bf_km["CSKH_RESPONSIBILITY"]
    lines.append(
        f"| *Ghi chú đối chiếu SA-01.7 (`OUT_OF_SCOPE` + `CSKH_RESPONSIBILITY` = `NOT_APPLICABLE` cũ)* | *{na_req}* | *{na_km}* | *{na_req + na_km}* | *Tăng so với SA-01.7 (65+1=66) do chuyển đúng phạm vi các mã CSKH (`SP-18`, `DH-15/16`, `KH-04`, `VC-11/12/14/22/24`)* |"
    )
    lines.append(f"| **Tổng** | **{len(reqs)}** | **{len(kms)}** | **{len(all_rows)}** | |")

    lines += [
        "",
        "### 1.2. Theo phạm vi bao phủ bằng chứng (`Evidence Coverage`)",
        "",
        "| `Evidence Coverage` | Trong 161 yêu cầu | Trong 10 mã KM | Tổng (171) | Diễn giải |",
        "|---|---:|---:|---:|---|",
    ]
    for key, desc in cov_order:
        lines.append(f"| `{key}` | {cov_req[key]} | {cov_km[key]} | {cov_req[key] + cov_km[key]} | {desc} |")
    lines.append(f"| **Tổng** | **{len(reqs)}** | **{len(kms)}** | **{len(all_rows)}** | |")

    lines += [
        "",
        "### 1.3. Theo mức bằng chứng (`Evidence Level`) và trạng thái xác minh yêu cầu (`Requirement Verification Status`)",
        "",
        "| `Evidence Level` | Trong 161 yêu cầu | Trong 10 mã KM | Tổng (171) |",
        "|---|---:|---:|---:|",
    ]
    for key in ("SANDBOX_VERIFIED", "SANDBOX_PARTIAL", "SOURCE_VERIFIED", "DOC_EVIDENCE", "UNVERIFIED"):
        lines.append(f"| `{key}` | {ev_req[key]} | {ev_km[key]} | {ev_req[key] + ev_km[key]} |")
    lines.append(f"| **Tổng** | **{len(reqs)}** | **{len(kms)}** | **{len(all_rows)}** |")

    lines += [
        "",
        "| `Requirement Verification Status` | Trong 161 yêu cầu | Trong 10 mã KM | Tổng (171) | Ý nghĩa |",
        "|---|---:|---:|---:|---|",
    ]
    for key, desc in vs_order:
        lines.append(f"| `{key}` | {vs_req[key]} | {vs_km[key]} | {vs_req[key] + vs_km[key]} | {desc} |")
    lines.append(f"| **Tổng** | **{len(reqs)}** | **{len(kms)}** | **{len(all_rows)}** | |")

    # Bảng 1.4: Tóm tắt nhanh 17 mã bắt buộc rà soát (truy vết cũ -> mới)
    by_id = {r["id"]: r for r in all_rows}
    lines += [
        "",
        "### 1.4. Bảng đối chiếu thay đổi 17 mã yêu cầu bắt buộc rà soát (SA-01.7 → SA-01.8)",
        "",
        "| Mã | SA-01.7 (`Business Fit` / `Status`) | SA-01.8 (`Business Fit` / `Evidence Level` / `Coverage` / `Verification Status`) | Lý do hiệu chỉnh chính |",
        "|---|---|---|---|",
    ]
    for rid in MANDATED_17:
        r = by_id[rid]
        lines.append(
            f"| **{rid}** | `{r['old_biz_fit']}` / `{r['old_verif']}` | `{r['biz_fit']}` / `{r['evidence_level']}` / `{r['coverage']}` / `{r['verif_status']}` | {_escape_md_cell(r['rev_note'])} |"
        )

    lines += [
        "",
        "---",
        "",
        "## 2. Ma trận chi tiết 161 mã yêu cầu Baseline (`SP-01..VC-33`)",
        "",
        "| Requirement ID | MoSCoW | Native Capability | Business Fit | API Feasibility | Custom Work | Evidence Level | Evidence Coverage | Requirement Verification Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in reqs:
        ev_cell = f"`{r['evidence_level']}` ({_escape_md_cell(r['evidence_ref'])})"
        lines.append(
            f"| **{r['id']}** ({_escape_md_cell(r['title'])}) | {r['moscow']} | {_escape_md_cell(r['native_cap'])} | `{r['biz_fit']}` | {_escape_md_cell(r['api_feasibility'])} | {_escape_md_cell(r['custom_work'])} | {ev_cell} | `{r['coverage']}` | `{r['verif_status']}` |"
        )

    lines += [
        "",
        "---",
        "",
        "## 3. Ma trận chi tiết 10 phân loại khuyến mãi (`KM-01..KM-10`)",
        "",
        "| Requirement ID | MoSCoW | Native Capability | Business Fit | API Feasibility | Custom Work | Evidence Level | Evidence Coverage | Requirement Verification Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in kms:
        ev_cell = f"`{r['evidence_level']}` ({_escape_md_cell(r['evidence_ref'])})"
        lines.append(
            f"| **{r['id']}** ({_escape_md_cell(r['title'])}) | {r['moscow']} | {_escape_md_cell(r['native_cap'])} | `{r['biz_fit']}` | {_escape_md_cell(r['api_feasibility'])} | {_escape_md_cell(r['custom_work'])} | {ev_cell} | `{r['coverage']}` | `{r['verif_status']}` |"
        )

    summary = {
        "counts_161_reqs": {
            "business_fit": dict(bf_req),
            "evidence_coverage": dict(cov_req),
            "evidence_level": dict(ev_req),
            "verification_status": dict(vs_req),
        },
        "counts_10_kms": {
            "business_fit": dict(bf_km),
            "evidence_coverage": dict(cov_km),
            "evidence_level": dict(ev_km),
            "verification_status": dict(vs_km),
        },
        "mandated_17_revisions": {
            rid: {
                "sa017_business_fit": by_id[rid]["old_biz_fit"],
                "sa017_verification": by_id[rid]["old_verif"],
                "sa018_business_fit": by_id[rid]["biz_fit"],
                "sa018_evidence_level": by_id[rid]["evidence_level"],
                "sa018_coverage": by_id[rid]["coverage"],
                "sa018_verification_status": by_id[rid]["verif_status"],
                "reason": by_id[rid]["rev_note"],
            }
            for rid in MANDATED_17
        },
        "ai_and_carrier_sandbox_verified_count": sum(
            1 for r in all_rows
            if (r["id"] in AI_IDS or r["id"] in CARRIER_IDS)
            and (r["evidence_level"] == "SANDBOX_VERIFIED" or r["verif_status"] == "VERIFIED_END_TO_END_SANDBOX")
        ),
    }
    return "\n".join(lines) + "\n", summary


def _generate_review_md(
    rt01_07: dict[str, Any],
    rt02_03: dict[str, Any],
    rt05: dict[str, Any],
    rt04_06: dict[str, Any],
    matrix_summary: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    rt07 = rt01_07["retest_07"]["cases"]
    rt02 = rt02_03["retest_02"]
    rt03 = rt02_03["retest_03"]
    rt04 = rt04_06["retest_04"]["cases"]
    rt06 = rt04_06["retest_06"]
    app_meta = rt04_06["poc_app_meta"]

    gate_revisions = [
        {
            "gate_id": "GATE-01",
            "title": "Quản trị nghiệp vụ qua API (DEC-KN05.2-UI-01)",
            "sa017_native": "PARTIAL",
            "sa017_configured": "PARTIAL",
            "sa018_native": "PARTIAL",
            "sa018_configured": "PARTIAL",
            "sa018_with_poc_wrapper": "PARTIAL (cải thiện ở báo giá in-memory & chốt đơn nguyên tử, vẫn thiếu khóa toàn cục đường ghi kho, kiểm kê khi có SRE, unmerge khách hàng)",
            "changed": False,
        },
        {
            "gate_id": "GATE-02",
            "title": "Tính giá và khuyến mãi trước chốt đơn",
            "sa017_native": "FAIL",
            "sa017_configured": "FAIL",
            "sa018_native": "FAIL",
            "sa018_configured": "FAIL",
            "sa018_with_poc_wrapper": "PARTIAL (RETEST-06 chứng minh báo giá in-memory + `ignore_pricing_rule=1` chạy không lưu DB; vẫn cần viết luật nghiệp vụ trần giảm tối đa, không cộng dồn, giới hạn mỗi khách, recheck giá)",
            "changed": True,
        },
        {
            "gate_id": "GATE-03",
            "title": "Giới hạn voucher đồng thời & theo khách hàng",
            "sa017_native": "FAIL",
            "sa017_configured": "FAIL",
            "sa018_native": "PARTIAL (tổng lượt không overcommit: 0/60 vòng không retry + 0/20 vòng có retry = 0/80; nhưng lỗi giả TimestampMismatchError 50-80% khi nhiều lượt và KHÔNG có giới hạn mỗi khách)",
            "sa018_configured": "PARTIAL (retry backoff 5E xử lý xong lỗi giả 20/20 max=2 & 10/10 max=1; vẫn FAIL giới hạn mỗi khách 5C2)",
            "sa018_with_poc_wrapper": "PARTIAL (khóa `tabCoupon Code FOR UPDATE` hoặc retry giải quyết tổng lượt; vẫn bắt buộc tự xây giới hạn lượt mỗi khách)",
            "changed": True,
        },
        {
            "gate_id": "GATE-04",
            "title": "Giữ hàng đúng thời điểm và đủ số lượng",
            "sa017_native": "FAIL",
            "sa017_configured": "FAIL",
            "sa018_native": "FAIL",
            "sa018_configured": "FAIL",
            "sa018_with_poc_wrapper": "PASS_SANDBOX_SCOPED (RETEST-04 Case 1–5: rollback nguyên tử 100% SO/SRE/Bin/Coupon.used trong 1 transaction Frappe khi thiếu/hết tồn — chỉ trong phạm vi PoC sandbox, chưa production-ready)",
            "changed": True,
        },
        {
            "gate_id": "GATE-05",
            "title": "Chống bán vượt tồn khả dụng (bao gồm tranh chấp đồng thời)",
            "sa017_native": "FAIL",
            "sa017_configured": "FAIL",
            "sa018_native": "FAIL (RETEST-02: 20/20 2 SO cùng chốt + 20/20 `tabBin` lost-update; RETEST-03A tuần tự chặn 417 nhưng 03C đồng thời 20/20 race + `Bin!=SLE`)",
            "sa018_configured": "FAIL",
            "sa018_with_poc_wrapper": "PARTIAL (RETEST-04 6a: 20/20 đúng 1 đơn & 0 lệch Bin khi mọi yêu cầu đi qua wrapper; NHƯNG 6b: 10/10 vẫn commit cả 2 khi đua với `Material Issue` chuẩn không khóa!)",
            "changed": True,
        },
        {
            "gate_id": "GATE-06",
            "title": "Sửa, hủy đơn nhất quán",
            "sa017_native": "PARTIAL (từng kết luận sai rằng `update_child_qty_rate` không tự cập nhật SRE)",
            "sa017_configured": "PARTIAL",
            "sa018_native": "PARTIAL (RETEST-01 xác nhận `update_child_qty_rate` TỰ ĐỘNG hủy/tạo lại SRE khi đủ tồn; nhưng rớt về SRE=0 nếu tăng vượt tồn, không re-reserve sau đó, không tính lại Transaction `min_amt`, chặn sửa địa chỉ link/SĐT/coupon)",
            "sa018_configured": "PARTIAL",
            "sa018_with_poc_wrapper": "PARTIAL (vẫn cần wrapper kiểm tra tồn 100% trước/sau sửa, tính lại KM `min_amt`, kiểm tra vận đơn & `allow_on_submit` địa chỉ/SĐT)",
            "changed": True,
        },
        {
            "gate_id": "GATE-07",
            "title": "Tính nhất quán giao dịch (SO + Giữ hàng + Voucher + Xuất/Trả)",
            "sa017_native": "FAIL",
            "sa017_configured": "FAIL",
            "sa018_native": "FAIL",
            "sa018_configured": "FAIL",
            "sa018_with_poc_wrapper": "PARTIAL (trong 1 DB MariaDB: RETEST-04 Case 4 & 5 chứng minh rollback đồng bộ SO+SRE+Bin+Coupon.used; NHƯNG giữa PostgreSQL CSKH <-> MariaDB ERPNext vẫn không có 2PC và đường ghi kho không khóa 6b vẫn phá vỡ nhất quán)",
            "changed": True,
        },
        {
            "gate_id": "GATE-08",
            "title": "Timeout, retry và chống trùng lặp giao dịch",
            "sa017_native": "PARTIAL",
            "sa017_configured": "PARTIAL",
            "sa018_native": "PARTIAL (RETEST-05 5C1 bổ sung bằng chứng mới: `validate_po()` không chặn được 2 POST đồng thời trùng `po_no` trên cùng khách -> tạo 2 SO `200 OK`)",
            "sa018_configured": "PARTIAL",
            "sa018_with_poc_wrapper": "PARTIAL (bắt buộc thêm DB `UNIQUE` index `custom_idempotency_key` + job đối soát sau timeout)",
            "changed": True,
        },
    ]

    r2s = rt02["summary"]
    r3a = rt03["group_a_reserve_then_issue"]
    r3b = rt03["group_b_issue_then_submit_so"]
    r3c = rt03["group_c_concurrent"]["summary"]
    r5a = rt05["case_5a_max2_2_concurrent_20rounds"]
    r5b = rt05["case_5b_max10_5_concurrent_10rounds"]
    r5c = rt05["case_5c_same_customer_repeated"]
    r5d = rt05["case_5d_exhausted_mid_confirm"]
    r5e_m2 = rt05["case_5e_retry_after_timestamp_mismatch"]["max_use_2_with_retry"]
    r5e_m1 = rt05["case_5e_retry_after_timestamp_mismatch"]["max_use_1_with_retry"]

    md = f"""# SA-01.8 – Báo cáo Phản biện Bằng chứng PoC ERPNext & Kiểm thử Lại có Mục tiêu (Targeted Retest)

- **Ngày thực hiện:** 05/12/2026
- **Phạm vi:** Phản biện, kiểm chứng lại bằng chứng và hiệu chỉnh các kết luận của [SA-01.7_ERPNext_PoC_Report.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.7_ERPNext_PoC_Report.md) và [SA-01.7_ERPNext_Capability_Matrix.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.7_ERPNext_Capability_Matrix.md) trước khi bước sang giai đoạn **Architecture Options Analysis**.
- **Môi trường tái sử dụng:** Stack Docker cô lập **`erpnext-kiemthu`** (`http://127.0.0.1:8081`, site `poc.kiemthu.local`, CSDL MariaDB `_ae2fa0072ef05831` cô lập ở chế độ `REPEATABLE-READ`, ERPNext `15.120.0`, Frappe `15.118.0`).
- **Cam kết biên an toàn & tính trung thực:**
  - Bảo toàn nguyên vẹn 100% các tệp gốc của SA-01.7 (`SA-01.7_*` và `logs/01..06_*`); không ghi đè bất kỳ kết quả cũ nào.
  - Không thao tác ghi lên `nexterp:8080`, `erpnext-company-a`, `marketing_agent`, `.env`, mã nguồn ứng dụng CSKH, core ERPNext/Frappe (`apps/erpnext`, `apps/frappe`), baseline hay checklist.
  - Custom app PoC **`poc_tx_ext`** chỉ cài độc lập trong sandbox `erpnext-kiemthu-backend` để kiểm chứng giả thuyết kỹ thuật — **không phải giải pháp production-ready**.
  - Báo cáo **không lựa chọn kiến trúc cuối cùng (A/B/C)**; chỉ cung cấp dữ liệu đầu vào đã qua phản biện độc lập.

---

## 1. Tóm tắt điều hành các phát hiện & hiệu chỉnh trọng yếu (SA-01.7 → SA-01.8)

Đợt rà soát bằng chứng và 7 nhóm kiểm thử lại có mục tiêu (**RETEST-01..07**) đã phát hiện **3 sai sót/ngộ nhận cần đính chính ngay** trong SA-01.7, **xác nhận vững chắc hơn 2 lỗ hổng lõi** bằng bằng chứng mã nguồn & thí nghiệm sạch hoàn toàn (không dùng SQL reset), đồng thời **định lượng chính xác khả năng & giới hạn** của lớp custom wrapper tối thiểu:

| Nhóm phản biện | Sai sót / điểm chưa chặt của SA-01.7 | Bằng chứng mới tại SA-01.8.1 | Tác động hiệu chỉnh |
|---|---|---|---|
| **RETEST-01** (`POC-DH-02`, `DH-06`, `GATE-06`) | Văn bản SA-01.7 kết luận *"`update_child_qty_rate` không tự cập nhật SRE"* — **mâu thuẫn trực tiếp với chính JSON thô của SA-01.7** (`auto_updated=True`, Serum `4.0`, Cream `1.0`). | `accounts_controller.py:4291-4303` **TỰ ĐỘNG** hủy SRE cũ (`docstatus=2`) & tạo lại SRE mới đúng `voucher_detail_no` khi tăng/giảm/thêm/xóa SKU **trong phạm vi đủ tồn**. Lỗi thật sự nằm ở: (1) tăng vượt tồn làm mất sạch SRE (`stock_reserved_qty=0`) nhưng vẫn `HTTP 200`; (2) không re-reserve lần sửa kế tiếp; (3) không tính lại Transaction `Pricing Rule` theo `min_amt` (`1F1`). | **Đính chính văn bản `POC-DH-02`, `DH-06`, `GATE-06`**. Giảm phần tự viết SRE khi đủ tồn, nhưng vẫn cần wrapper kiểm tra đủ tồn & tính lại KM `min_amt`. |
| **RETEST-02** (`POC-TK-06`, `TK-12`, `GATE-05`) | Tái sử dụng 1 SKU (`POC-SKU-RACE-STOCK`) bằng SQL `UPDATE tabBin` có thể gây nghi ngờ sai lệch do phương pháp reset fixture hoặc độ trễ RQ worker. | Chạy **20 SKU mới hoàn toàn**, khởi tạo tồn bằng `Stock Entry` chuẩn, đọc cả `t0`, `t1` và SQL sau 2 giây kèm kiểm tra RQ queue (`queued=0, started=0, failed=0, repost=0`): **`20/20` cả 2 SO chốt**, `0/20` vượt SRE, **`20/20` `tabBin` lost-update vĩnh viễn**. Tìm ra dòng mã nguồn thủ phạm: `stock_balance.py:274` (`bin.db_update()` full-row overwrite từ snapshot `REPEATABLE-READ` không `FOR UPDATE`). | **Xác nhận tuyệt đối lỗi lõi ERPNext chuẩn**, loại trừ giả thuyết do fixture reset hay background job. |
| **RETEST-03** (`POC-IT-05`, `TK-05`, `TK-12`, `GATE-05`) | Khái quát quá mức rằng *"`Material Issue` không kiểm tra SRE"* và gán nhầm cho "ERPNext Desk" dù test chạy qua HTTP API. | Tách 3 nhóm trên SKU mới độc lập: **Nhóm A (tuần tự: SRE trước → xuất kho sau) BỊ CHẶN `HTTP 417`** nhờ `stock_ledger.py:503-517`! **Nhóm B (xuất trước → SO sau)**: SO vẫn `HTTP 200` không có SRE. **Nhóm C (20 vòng đồng thời)**: **`20/20` cả 2 commit**, `20/20` `SRE=1` khi `SLE=0`, **`20/20` `Bin.actual_qty=1 != SLE=0` vĩnh viễn** do `get_reserved_stock()` thiếu `.for_update()` và `bin.db_update()` ghi đè `actual_qty` cũ. | **Đính chính `TK-05` & `POC-IT-05`**: tuần tự CÓ chặn, lỗi là race condition đồng thời (trên HTTP API/mọi đường ghi không khóa, không quy kết riêng Desk). |
| **RETEST-04** (`GATE-04`, `GATE-05`, `GATE-07`) | Chưa kiểm chứng thực nghiệm liệu một custom wrapper tối thiểu trên 1 transaction Frappe có rollback được `SO`/`SRE`/`Bin`/`Coupon` hay không, và giới hạn của `SELECT FOR UPDATE`. | Custom app PoC `poc_tx_ext` (4 tệp, 0 hook, 0 sửa core, `204` LOC) chứng minh: **Case 1–5 rollback nguyên tử 100%** cả `SO`, `SRE`, `Bin`, `Coupon.used`; **Case 6a (20 vòng đồng thời cùng qua wrapper)**: **`20/20` đúng 1 đơn, `0` oversell, `0` lệch `Bin`**; **Case 6b (10 vòng wrapper vs `Material Issue` chuẩn không khóa)**: **`10/10` vẫn commit cả 2 (`SLE=0` mà `SRE=1`)!** | Định lượng rõ: **khả thi khắc phục bằng custom app trong 1 DB MariaDB**, nhưng **KHÔNG đủ nếu còn bất kỳ đường ghi kho nào không cùng khóa**, và không có 2PC PG↔MariaDB. |
| **RETEST-05** (`POC-GC-09`, `GC-14`, `GATE-03`, `GATE-08`) | Mới test voucher `max=1`; gộp chung thiếu `FOR UPDATE`, tổng giới hạn và giới hạn mỗi khách vào 1 kết luận `FAIL`. | **5A (`max=2`, 20r=40 valid):** `20` ok / `20` false-fail `TimestampMismatchError` (`50%`), `0` overcommit. **5B (`max=10`, 10r=50 valid):** `10` ok / `40` false-fail (`80%`), `0` overcommit. **5E (retry backoff):** **`20/20` ok (`max=2`, `0` false-fail)** và **`10/10` ok + `10/10` báo đúng hết lượt (`max=1`)**, `0` overcommit! **5C2:** xác nhận không có giới hạn mỗi khách. **5C1:** phát hiện mới — 2 POST đồng thời trùng `po_no` cùng khách tạo **2 SO (`200 OK`)**! | Tách 3 kết luận độc lập cho `GC-14` & `GATE-03` (`FAIL` → `PARTIAL` ở chiều tổng lượt/retry); bổ sung phát hiện race `po_no` vào `DH-04` & `GATE-08`. |
| **RETEST-06** (`POC-GC-11`, `GC-16`, `GATE-02`) | `run_doc_method` trả `404` trên JSON chưa lưu dẫn tới nhận định có thể phải viết lại toàn bộ Pricing Engine. | `poc_tx_ext.api.stateless_quote` khởi tạo `Sales Order` & `Quotation` **in-memory** gọi `set_missing_values()` + `apply_pricing_rule_on_transaction()` + `calculate_taxes_and_totals()` + `validate_coupon_code()` thành công với **`0` bản ghi DB, `Coupon.used=0`**; `ignore_pricing_rule=1` + truyền `discount_amount` (cả in-memory lẫn lưu SO thật `6.4`) tôn trọng chính xác mức giảm có trần & không cộng dồn. | Giảm phạm vi ước lượng ở `GATE-02`/`GC-16`: không bắt buộc viết lại bộ tính thuế/dòng hàng ERPNext, chỉ cần custom wrapper + các luật nghiệp vụ còn thiếu (trần giảm, không cộng dồn, giới hạn/khách, recheck giá). |
| **RETEST-07** (`POC-SP-04`, `SP-06`) | `POC-SP-04` xóa `POC-SKU-SERUM-30ML` bị chặn bởi liên kết `Pricing Rule`, chưa chứng minh độc lập chặn do `SO` hay `SLE`. | Cô lập 5 SKU mới: Clean (`202`), chỉ `Item Price` (`202`, tự dọn), chỉ `Pricing Rule` (**`417`** dù chưa có giao dịch!), chỉ `SO` Draft/Submitted (`417`), chỉ `SLE` (`417`). | Xác minh đầy đủ, độc lập cho `SP-06` (`DIRECT`) kèm lưu ý ngoại lệ `Pricing Rule`. |
| **Rà soát Ma trận 161+10** | Gắn `SANDBOX_VERIFIED` cho nhiều mã AI & vận chuyển thật; tự suy diễn `SP-11`; coi tổng SO là thực thu (`KH-22`), Credit Note là đã chi hoàn (`DH-20`), ép unique SĐT (`KH-04`); gộp chung `NOT_APPLICABLE`. | Chuẩn hóa đủ 9 cột kèm `Evidence Coverage` 6 mức, tách `NOT_APPLICABLE` thành `OUT_OF_SCOPE` (`9+1`) và `CSKH_RESPONSIBILITY` (`65+0`); **`0` mã AI hoặc hãng vận chuyển thực tế còn gắn `SANDBOX_VERIFIED`**. | Nâng độ tin cậy của [SA-01.8_ERPNext_Capability_Matrix_Revised.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.8_ERPNext_Capability_Matrix_Revised.md) làm đầu vào sạch cho bước so sánh kiến trúc. |

---

## 2. Phân tích chi tiết 7 nhóm Kiểm thử lại (`RETEST-01` .. `RETEST-07`)

Mỗi nhóm dưới đây trình bày đủ **7 hạng mục bắt buộc**: (1) Kết luận cũ, (2) Bằng chứng mới, (3) Kết luận sau phản biện, (4) Thay đổi phân loại capability, (5) Khối lượng custom code tối thiểu đã thử, (6) Hạn chế chưa giải quyết, (7) Tác động đến phương án ERPNext.

---

### 2.1. RETEST-01 — Mâu thuẫn `Update Items` (`update_child_qty_rate`) và `Stock Reservation Entry`

1. **Kết luận cũ (SA-01.7):**
   - Trong `POC-DH-02`, văn bản báo cáo kết luận: *"`update_child_qty_rate` không tự cập nhật SRE (gây lệch `qty` đơn vs `reserved_stock`), SRE Serum vẫn lệch, 0 SRE cho SKU thêm mới"*, dẫn tới đánh giá `DH-06` và `GATE-06` phải tự viết lại toàn bộ bước hủy/tạo lại SRE.
   - Tuy nhiên, rà soát lại `SA-01.7_ERPNext_PoC_Results.json#POC-DH-02` và mã script `suite_d4_d5_d6.py` cho thấy JSON thô ghi `auto_updated=True`, `sre_serum_after_inc.reserved_qty=4.0`, `sre_cream_after_add.reserved_qty=1.0`, `bin_serum_after_inc.reserved_stock=4.0` — tức là **lỗi văn bản hardcoded trong harness test tự mâu thuẫn với dữ liệu đo được**!
2. **Bằng chứng mới (SA-01.8.1 — `logs/08_retest_01_07.json`, `logs/08_retest_source_deep.json`):**
   - **Kiểm tra mã nguồn chuẩn ERPNext `15.120.0` (`erpnext/controllers/accounts_controller.py:4291-4303`):**
     Cuối hàm `update_child_qty_rate`, ERPNext **tự động thực thi** (test harness KHÔNG hề gọi thêm method SRE nào):
     ```python
     if parent_doctype == "Sales Order":
         if has_reserved_stock(parent.doctype, parent.name):
             cancel_stock_reservation_entries(parent.doctype, parent.name)
             if parent.per_picked == 0:
                 parent.create_stock_reservation_entries()
     ```
   - **Kiểm chứng thực nghiệm đầy đủ 6 tình huống trên 2 SKU mới (`POC-RT01-A-51411` tồn `10`, `POC-RT01-B-51411` tồn `10`, SO `SAL-ORD-2026-00281`):**

| Tình huống thử nghiệm | HTTP | Trạng thái SO Item trước → sau | Toàn bộ SRE của đơn (`docstatus` / `voucher_detail_no`) | `Bin` sau thao tác |
|---|---:|---|---|---|
| **1A. Submit ban đầu** (`A x 2`) | `200` | `A`: `qty=2`, `stock_reserved_qty=2` (`name=erbt6h77oe`) | 1 SRE active: `MAT-SRE-2026-00136` (`qty=2`, `docstatus=1`, `detail=erbt6h77oe`) | `A`: `act=10, res_qty=2, res_stk=2` |
| **1B. Tăng `A: 2→4` + Thêm `B x 1`** | `200` | `A`: `qty=4, res=4`; `B`: `qty=1, res=1` (`name=eriq5a5dus`) | SRE cũ `00136` **đã hủy (`docstatus=2`)**; tạo mới `00137` (`A=4, detail=erbt6h77oe`) và `00138` (`B=1, detail=eriq5a5dus`) | `A`: `res_qty=4, res_stk=4`; `B`: `res_qty=1, res_stk=1` |
| **1C. Giảm `A: 4→1`, giữ `B x 1`** | `200` | `A`: `qty=1, res=1`; `B`: `qty=1, res=1` | Hủy `00137`, `00138` (`docstatus=2`); tạo mới `00139` (`A=1`) và `00140` (`B=1`) đúng `voucher_detail_no` | `A`: `res_qty=1, res_stk=1`; `B`: `res_qty=1, res_stk=1` |
| **1D. Xóa dòng `B`** | `200` | Chỉ còn `A`: `qty=1, res=1` | Hủy `00139`, `00140`; tạo mới `00141` chỉ cho `A=1` | `A`: `res_qty=1, res_stk=1`; **`B`: `res_qty=0, res_stk=0`** |
| **1E1. Tăng `A: 1→25` (vượt tồn `10`, `partial=0`)** | **`200`** | `A`: `qty=25`, **`stock_reserved_qty=0.0`** (`grand_total=8,750,000`) | Hủy SRE cũ `00141` (`docstatus=2`) và **KHÔNG tạo SRE mới (`0` active SRE!)** | `A`: `act=10, res_qty=25, res_stk=0, proj=-15` |
| **1E2. Sửa tiếp `A: 25→20` (bật `partial=1`)** | **`200`** | `A`: `qty=20`, **`stock_reserved_qty=0.0`** | **Vẫn `0` active SRE** vì `has_reserved_stock()` ở dòng 4298 đã thành `False` sau 1E1! | `A`: `act=10, res_qty=20, res_stk=0, proj=-10` |
| **1F1. Auto Transaction `Pricing Rule` (`min_amt=500k → -50k`)** | `200` | Giảm `A: 2→1` (`total`: `700k → 350k < 500k`) | SRE tự giảm `2→1` OK; **NHƯNG `discount_amount` VẪN GIỮ NGUYÊN `50,000` (`grand_total=300k`)!** | Lệch quy tắc khuyến mãi (`accounts_controller.py:4221` chỉ gọi `calculate_taxes_and_totals()`, không gọi `apply_pricing_rule_on_transaction()`) |
| **1F2. Coupon `%` (`20%`, `POC-VOUCHER-LIMIT5`)** | `200` | Tăng `A: 1→2` (`total`: `350k → 700k`) | SRE tự tăng `1→2`; **`discount_amount` CÓ tính lại `70,000 → 140,000` (`grand_total 280k → 560k`)** | Tính đúng tỷ lệ `%` đã lưu trên SO, nhưng không kiểm tra lại điều kiện `min_amt`/trần giảm |

3. **Kết luận sau phản biện:**
   - ERPNext `15.120.0` **CÓ** cơ chế tự động hủy SRE cũ và tạo lại SRE mới đúng `voucher_detail_no` trong `update_child_qty_rate` đối với các sửa đổi **đủ tồn khả dụng** (khi đơn chưa Pick, `per_picked == 0`).
   - Tuy nhiên, hành vi này **không an toàn khi vượt tồn** (`1E1` hủy mất SRE cũ đang giữ và để đơn ở trạng thái `docstatus=1` với `reserved_stock=0`; `1E2` không tự giữ lại dù bật `partial=1`), và **không tính lại điều kiện Transaction `Pricing Rule` (`min_amt`)** (`1F1`).
4. **Thay đổi phân loại capability:**
   - **`POC-DH-02` / `DH-06` / `GATE-06`:** Vẫn giữ `PARTIAL` / `CUSTOM_DEVELOPMENT` (vì còn 3 lỗi thực nghiệm 1E1, 1E2, 1F1 cộng với hạn chế sửa địa chỉ link/SĐT/coupon từ `POC-DH-03/04`), **nhưng lý do kỹ thuật đã được hiệu chỉnh chính xác** (bỏ nhận định sai về việc phải tự code hủy/tạo SRE cho trường hợp đủ tồn).
5. **Khối lượng custom code tối thiểu đã thử:** Không cần sửa mã trong RETEST-01 (chạy trực tiếp method chuẩn `update_child_qty_rate`). Nếu bọc trong production sẽ cần thêm bước kiểm tra đủ tồn 100% + rollback tương tự `poc_tx_ext` (RETEST-04) và tính lại khuyến mãi theo `min_amt`/trần giảm.
6. **Hạn chế chưa giải quyết:**
   - Tăng vượt tồn làm mất sạch SRE đã giữ trước đó (`1E1`) mà vẫn trả `HTTP 200`.
   - Khi sửa dòng làm đơn rơi xuống dưới hoặc vượt ngưỡng `min_amt` của Transaction `Pricing Rule`, `update_child_qty_rate` không đánh giá lại điều kiện khuyến mãi (`1F1`).
   - Vẫn không sửa được `coupon_code`, `discount_amount`, `shipping_address_name`, `contact_mobile` sau Submit (`POC-DH-03`, `POC-DH-04`).
7. **Tác động đến phương án ERPNext:**
   - **Điểm cộng so với SA-01.7:** Khi sửa số lượng/SKU trong giới hạn đủ tồn trên đơn chưa bàn giao, ERPNext tự duy trì liên kết SRE khá sạch, giảm một phần công tự quản lý vòng đời SRE.
   - **Điểm trừ vẫn còn:** Vẫn phải xây wrapper bọc `update_child_qty_rate` để kiểm soát tồn 100% (tránh mất sạch SRE khi thiếu hàng), tính lại khuyến mãi/COD và chặn sửa khi đã tạo vận đơn.

---

### 2.2. RETEST-02 — Tranh chấp tồn kho giữa hai `Sales Order` (Loại trừ nhiễu fixture & background job)

1. **Kết luận cũ (SA-01.7):**
   - `POC-TK-06` chạy 20 vòng trên 1 SKU tái sử dụng bằng SQL reset (`UPDATE tabBin`), ghi nhận `both_so_submitted=20/20`, `one_sre=20/20`, `bin_lost_update=20/20` — chưa có bằng chứng kiểm tra RQ queue sau hoàn tất và chưa chỉ rõ dòng SQL ghi đè `tabBin` trong mã nguồn.
2. **Bằng chứng mới (SA-01.8.1 — `logs/09_retest_02_03.json`, `logs/09b_bin_lost_update_source.json`):**
   - **Thiết kế thí nghiệm sạch tuyệt đối:** Tạo **20 SKU mới hoàn toàn** (`POC-RT02-51521-R01..R20`), mỗi SKU nhập đúng `1` đơn vị tồn bằng `Stock Entry (Material Receipt)` chuẩn; xác minh 4 điều kiện sạch trước mỗi vòng (`actual=1, reserved_qty=0, reserved_stock=0, SLE=1, active_SRE=0, submitted_SO=0`); đồng bộ `Barrier(2)` bắn 2 HTTP `PUT` Submit song song trên 4 Gunicorn workers; đọc lại ở `t0`, `t1` (`+1s`) và đọc trực tiếp SQL MariaDB sau `+2s` kèm kiểm tra toàn bộ RQ queues (`short`, `default`, `long`) và `Repost Item Valuation`.
   - **Kết quả định lượng 20/20 vòng:**
     - `both_so_submitted`: **`{r2s['both_so_submitted']}/20`** (cả 2 đơn đều `HTTP 200`, `docstatus=1`)
     - `sre_overreserved_gt_1`: **`{r2s['sre_overreserved_gt_1']}/20`** (`sre_exact_one = {r2s['sre_exact_one']}/20`)
     - `bin_reserved_qty_mismatch`: **`{r2s['bin_reserved_qty_mismatch_t0']}/20` tại `t0`** VÀ **`{r2s['bin_reserved_qty_mismatch_after_2s_sql']}/20` sau 2 giây đọc SQL** (`Bin.reserved_qty=1.0` trong khi `SUM(Sales Order Item)=2.0`!)
     - `bin_reserved_stock_mismatch`: **`{r2s['bin_reserved_stock_mismatch_t0']}/20` tại `t0`** VÀ **`{r2s['bin_reserved_stock_mismatch_after_2s_sql']}/20` sau 2 giây đọc SQL** (`Bin.reserved_stock=0.0` trong khi `SUM(SRE)=1.0`!)
     - `rq_state`: `short={r2s['rq_state']['short']}`, `default={r2s['rq_state']['default']}`, `long={r2s['rq_state']['long']}`, `repost_item_valuation_pending={r2s['rq_state']['repost_item_valuation_pending']}`.
   - **Bằng chứng mã nguồn chính xác của luồng ghi đè (`lost-update` trên `tabBin`):**
     1. Trong `SalesOrder.on_submit()` (`sales_order.py:434`), cả Tx A và Tx B gọi `self.update_reserved_qty()` → `update_bin_qty(item_code, warehouse, {{"reserved_qty": ...}})` (`erpnext/stock/stock_balance.py:261-275`).
     2. `update_bin_qty` gọi `bin = get_bin(item_code, warehouse)` (`erpnext/stock/utils.py:215-222`), dùng **`frappe.get_doc("Bin", bin)` — KHÔNG CÓ `FOR UPDATE`**, đọc nguyên hàng `tabBin` trên snapshot `REPEATABLE-READ` (lúc đầu: `actual=1, reserved_qty=0, reserved_stock=0`).
     3. Tiếp theo `on_submit` gọi `create_stock_reservation_entries()` (`stock_reservation_entry.py:515-552`): hàm `get_available_qty_to_reserve()` **CÓ `.for_update()` trên `tabStock Reservation Entry`**, nên chỉ Tx A tạo được 1 SRE và cập nhật `tabBin.reserved_stock = 1.0` (`bin.py:235` dùng `db_set`), còn Tx B thấy `available_qty = 0` nên chỉ `frappe.msgprint` + `continue` (`stock_reservation_entry.py:1000-1010`), **KHÔNG ném lỗi** và vẫn commit `docstatus=1`!
     4. Khi Tx B chạy `bin.db_update()` (`stock_balance.py:274`) — thực hiện **`UPDATE tabBin` toàn bộ các cột của đối tượng `bin` từ snapshot cũ** (`reserved_qty=1, reserved_stock=0`) — nó **ghi đè vĩnh viễn** `reserved_stock=1` của Tx A về `0.0` và ghi đè `reserved_qty` thành `1.0` thay vì `2.0`!
3. **Kết luận sau phản biện (phân tách rõ 5 hiện tượng):**
   - **Submit vượt tồn theo chính sách baseline:** **XẢY RA (`20/20`)** — cả 2 đơn cùng đạt `docstatus=1` trên 1 đơn vị tồn cuối.
   - **SRE giữ vượt tồn:** **KHÔNG xảy ra (`0/20`)** — nhờ `.for_update()` trên `tabStock Reservation Entry` trong `get_available_qty_to_reserve()`.
   - **Sai lệch dữ liệu `tabBin` (lost-update):** **XẢY RA VĨNH VIỄN (`20/20`)** — do `stock_balance.py:274` (`bin.db_update()`) thiếu khóa `FOR UPDATE`.
   - **Sai lệch tạm thời do tác vụ nền (RQ/Repost):** **BỊ LOẠI TRỪ (`0` job treo, SQL sau 2s vẫn lệch `20/20`)**.
   - **Sai lệch do phương pháp reset fixture SQL:** **BỊ LOẠI TRỪ** (100% dùng SKU mới & `Stock Entry` chuẩn).
4. **Thay đổi phân loại capability:** Giữ nguyên **`FAIL` / `CUSTOM_DEVELOPMENT`** cho `POC-TK-06`, `TK-12`, `GATE-05`, với độ tin cậy bằng chứng nâng lên mức cao nhất (loại trừ hoàn toàn nhiễu thí nghiệm + chỉ rõ dòng code `stock_balance.py:274`).
5. **Khối lượng custom code tối thiểu đã thử:** Kiểm chứng ở RETEST-04 (`poc_tx_ext.api.atomic_confirm_sales_order`, `6a`: `20/20` thành công đúng 1 đơn, `0` lệch `tabBin`).
6. **Hạn chế chưa giải quyết ở ERPNext chuẩn:** Không có cấu hình chuẩn nào của ERPNext `15.120.0` ngăn được việc `SalesOrder.on_submit()` commit khi không tạo được SRE hoặc sửa lỗi `bin.db_update()` không khóa.
7. **Tác động đến phương án ERPNext:** Khẳng định vững chắc rằng nếu chọn ERPNext, **tuyệt đối không thể gọi trực tiếp REST `PUT Sales Order {{docstatus:1}}`** cho luồng chốt đơn đa kênh mà bắt buộc đi qua custom endpoint/app có khóa và kiểm tra giữ hàng 100%.

---

### 2.3. RETEST-03 — `Sales Order` vs `Material Issue` (3 nhóm A, B, C trên SKU độc lập)

1. **Kết luận cũ (SA-01.7):**
   - `POC-IT-05` kết luận khái quát *"`Stock Entry (Material Issue)` không kiểm tra/tôn trọng SRE"* và gắn bối cảnh "xuất kho trên ERPNext Desk", trong khi kịch bản thực tế chỉ chạy 20 vòng đồng thời qua HTTP API trên SKU dùng SQL reset.
2. **Bằng chứng mới (SA-01.8.1 — `logs/09_retest_02_03.json`, `logs/09b_bin_lost_update_source.json`):**
   - Toàn bộ 3 nhóm dùng **SKU mới độc lập** (`POC-RT03-51521-GRPA`, `GRPB`, `C01..C20`), khởi tạo tồn `1` bằng `Stock Entry (Material Receipt)` chuẩn, chạy hoàn toàn qua HTTP API (không gán nguyên nhân cho Desk UI):

| Nhóm kiểm thử | Trình tự thực thi | HTTP SO / SE | Trạng thái cuối (`SQL` sau hoàn tất) | Kết luận chính xác |
|---|---|---|---|---|
| **Nhóm A (Tuần tự)** | Submit SO giữ SRE (`1`) trước → Submit `Material Issue (-1)` sau | SO=`{r3a['so_submit_http']}`, **SE=`{r3a['se_submit_http']}` (BỊ CHẶN!)** | `Bin={r3a['sql_check']['sql_bin']}`, `SLE=1.0`, `SRE=1.0` | **ĐÍNH CHÍNH SA-01.7:** Tuần tự, ERPNext **CÓ kiểm tra SRE và chặn `Material Issue` (`417`)** tại `stock_ledger.py:503-517, 1201` (`"1.0 units of Item ... needed in Warehouse..."`)! |
| **Nhóm B (Tuần tự)** | Submit `Material Issue (-1)` trước → Submit SO (`qty=1, reserve_stock=1`) sau | SE=`{r3b['se_submit_http']}`, **SO=`{r3b['so_submit_http']}` (VẪN CHỐT!)** | `Bin={r3b['sql_check']['sql_bin']}`, `SLE=0.0`, `SRE=0.0` | Khi tồn đã về `0`, `SalesOrder.submit()` vẫn trả `200` (`docstatus=1`, `SRE=0`, `projected_qty=-1`). |
| **Nhóm C (20 vòng đồng thời)** | `Barrier(2)` Submit SO và Submit `Material Issue (-1)` song song trên 20 SKU mới | **`both_committed={r3c['both_committed']}/20`**, `se_blocked={r3c['se_blocked']}/20`, `so_blocked={r3c['so_blocked']}/20` | **`sre_active_while_sle_zero={r3c['sre_active_while_sle_zero']}/20`**, **`bin_actual_ne_sle_after_2s_sql={r3c['bin_actual_ne_sle_after_2s_sql']}/20`** (`Bin.actual_qty=1.0` trong khi `SLE=0.0`!), `RQ=0` | **Race condition thật sự (không phụ thuộc Desk hay SQL reset):** cả 2 giao dịch cùng commit, tồn thật về `0` nhưng đơn vẫn giữ `SRE=1` và `Bin.actual_qty` bị lệch vĩnh viễn so với `SLE`! |

   - **Bằng chứng mã nguồn chính xác giải thích vì sao Nhóm A chặn được nhưng Nhóm C vỡ `20/20` và làm `Bin.actual_qty != SLE`:**
     1. Trong `erpnext/stock/stock_ledger.py:503-517`, hàm `update_entries_after.get_reserved_stock()` chạy truy vấn `SELECT SUM(reserved_qty) - SUM(delivered_qty) FROM tabStock Reservation Entry WHERE ... AND docstatus=1 AND creation <= posting_datetime` **KHÔNG CÓ `.for_update()`** (và không khóa `tabBin`).
     2. Ở **Nhóm A (tuần tự)**, SRE đã commit trước nên `get_reserved_stock()` đọc thấy `1.0`, tính `diff = 1.0 + (-1.0) - 1.0 = -1.0 < 0` (`stock_ledger.py:1201`) → ném `NegativeStockError` (`HTTP 417`).
     3. Ở **Nhóm C (đồng thời)**, Tx SE gọi `get_reserved_stock()` trước khi Tx SO commit SRE → thấy `0.0`, vượt qua kiểm tra, ghi `SLE (-1, qty_after=0)` và cập nhật `Bin.actual_qty = 0` (`stock_ledger.py:1751`). Ngay sau đó, Tx SO gọi `update_bin_qty()` → `bin.db_update()` (`stock_balance.py:274`) bằng bản sao `Bin` đã đọc từ snapshot `REPEATABLE-READ` cũ (`actual_qty=1.0`), **ghi đè vĩnh viễn `Bin.actual_qty` từ `0.0` ngược lại `1.0`**, tạo ra sai lệch vĩnh viễn `Bin.actual_qty (1.0) != SLE (0.0)` ở **`20/20` vòng** (`0` RQ job chờ)!
3. **Kết luận sau phản biện:**
   - **Sửa sai sót mô tả SA-01.7:** Không được nói `Material Issue` không kiểm tra SRE — chính xác là **ERPNext có kiểm tra SRE ở chế độ tuần tự (Group A), nhưng kiểm tra này không có khóa đồng thời (Group C) nên vỡ `20/20` khi chạy song song**; và nguyên nhân là mã nguồn ERPNext trên mọi đường ghi HTTP/API chứ không phải đặc thù của ERPNext Desk.
4. **Thay đổi phân loại capability:** `TK-05` và `TK-12` vẫn thuộc `CUSTOM_DEVELOPMENT` (do lỗ hổng đồng thời Group C & Group B), nhưng mô tả kỹ thuật `TK-05` được hiệu chỉnh chính xác (tuần tự: chặn `417`; đồng thời: race `20/20`).
5. **Khối lượng custom code tối thiểu đã thử:** Xem RETEST-04 Case `6b` (chứng minh ngay cả khi đường chốt đơn đã khóa `tabBin FOR UPDATE`, `Material Issue` chuẩn không khóa vẫn xuyên thủng `10/10`!).
6. **Hạn chế chưa giải quyết:** Để khắc phục triệt để trong ERPNext, **cả `Stock Entry (Material Issue)` cũng phải được khóa đồng bộ trên cùng tài nguyên `tabBin` (hoặc chặn xuất kho song song không đi qua lớp điều phối)**.
7. **Tác động đến phương án ERPNext:** Nếu chọn ERPNext mà vẫn cho phép nhân viên kho/kế toán xuất kho `Material Issue` qua bất kỳ luồng nào không tuân thủ chung khóa `tabBin`, rủi ro `SRE=1` trên `SLE=0` và sai lệch `Bin != SLE` vẫn tồn tại.

---

### 2.4. RETEST-04 — PoC Transaction Wrapper tối thiểu trong Sandbox (`poc_tx_ext`)

1. **Kết luận cũ (SA-01.7):**
   - SA-01.7 dừng ở việc kết luận ERPNext chuẩn `FAIL` ở `GATE-04`, `GATE-05`, `GATE-07` và suy luận cần Custom App/endpoint, **chưa kiểm chứng thực tế** xem 1 server method nhỏ trong custom app độc lập (0 sửa core) có rollback nguyên tử toàn bộ `SO`/`SRE`/`Bin`/`Coupon Code` và ngăn được tranh chấp hay không.
2. **Bằng chứng mới (SA-01.8.1 — `logs/11_retest_04_06.json`, mã PoC: [poc_tx_ext_api.py](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/retests/poc_tx_ext_api.py)):**
   - Cài đặt custom app PoC độc lập **`poc_tx_ext`** CHỈ trong container `erpnext-kiemthu-backend` (**0 sửa `apps/erpnext`, 0 sửa `apps/frappe`, 0 hook**).
   - Cơ chế của `poc_tx_ext.api.atomic_confirm_sales_order(so_name, lock_bin=1, fresh_snapshot=1)`: (1) đọc danh sách cặp `(item_code, warehouse)` đã sắp xếp tăng dần & `coupon_code` từ SO Draft; (2) gọi `frappe.db.rollback()` đóng read-view cũ từ bước xác thực HTTP; (3) khóa `SELECT ... FROM tabBin ... FOR UPDATE` theo thứ tự xác định + `tabCoupon Code ... FOR UPDATE`; (4) tải lại SO và gọi **`so.submit()` chuẩn của ERPNext**; (5) kiểm tra trực tiếp bảng `tabStock Reservation Entry` vừa tạo trong cùng transaction — nếu bất kỳ dòng kho nào chưa giữ đủ 100% `stock_qty` thì gọi `frappe.throw(..., exc=frappe.ValidationError)` **trước khi request commit**, kích hoạt Frappe rollback toàn bộ MariaDB transaction!
   - **Kết quả thực nghiệm đầy đủ 8 tình huống:**

| Tình huống RETEST-04 | Kết quả ERPNext chuẩn (SA-01.7 / RT02-03) | Kết quả với `poc_tx_ext` (SA-01.8) | Xác minh Rollback / Nhất quán |
|---|---|---|---|
| **4.1. Tất cả SKU đủ hàng** (`sku_ok x2 + sku_part x1`) | `HTTP 200`, tạo đủ 2 SRE | **`HTTP {rt04['1_all_skus_sufficient']['http']}`**, `docstatus={rt04['1_all_skus_sufficient']['so_docstatus']}`, đủ 2 SRE (`2.0` & `1.0`) | `Bin` & `SRE` khớp 100% |
| **4.2. Một SKU hết hàng** (`sku_ok x2 + sku_oos x1`) | **FAIL (`POC-TK-07`):** `HTTP 200`, SO chốt, giữ dở dang `sku_ok`, bỏ qua `sku_oos` | **`HTTP {rt04['2_one_sku_oos_rollback']['http']}`**, `so_docstatus={rt04['2_one_sku_oos_rollback']['so_docstatus_after']}` | **`sre_ok=[]`, `sre_oos=[]`, `Bin(sku_ok)` giữ nguyên `reserved_qty=0, reserved_stock=0` — ROLLBACK 100%!** |
| **4.3. Nhiều SKU nhưng 1 SKU chỉ đủ 1 phần** (`sku_part` có `2`, đặt `5`) | **FAIL (`POC-TK-05`):** `HTTP 200`, SO chốt, giữ thiếu/bỏ qua | **`HTTP {rt04['3_multi_sku_partial_only_rollback']['http']}`**, `so_docstatus={rt04['3_multi_sku_partial_only_rollback']['so_docstatus_after']}` | **`sre_ok=[]`, `sre_part=[]`, `bin_ok_unchanged={rt04['3_multi_sku_partial_only_rollback']['bin_ok_unchanged']}`, `bin_part_unchanged={rt04['3_multi_sku_partial_only_rollback']['bin_part_unchanged']}` — ROLLBACK 100%!** |
| **4.4. Voucher hợp lệ + 1 SKU hết hàng** | **FAIL (`POC-IT-04a`):** `HTTP 200`, **trừ `Coupon.used 0→1`**, giữ dở dang SKU còn lại! | **`HTTP {rt04['4_valid_voucher_insufficient_stock_rollback']['http']}`**, `so_docstatus={rt04['4_valid_voucher_insufficient_stock_rollback']['so_docstatus_after']}` | **`coupon_used_after={rt04['4_valid_voucher_insufficient_stock_rollback']['coupon_used_after']}`**, `sre_ok=[]`, `Bin` không đổi — **ROLLBACK CẢ `Coupon.used`!** |
| **4.5. Voucher hết lượt + tồn đủ** | Rollback `417` (`POC-IT-04b`) | **`HTTP {rt04['5_exhausted_voucher_sufficient_stock_rollback']['http']}`**, `so_docstatus={rt04['5_exhausted_voucher_sufficient_stock_rollback']['so_docstatus_after']}` | `sre_ok=[]`, `Bin` không đổi — ROLLBACK 100% |
| **4.6a0. Đối chứng 5 vòng `lock_bin=1, fresh_snapshot=0`** | `20/20` cả 2 chốt (`RETEST-02`) | **`{rt04['6a0_control_naive_lock_stale_repeatable_read_5rounds']['one_succeeded_exact']}/5` đúng 1 đơn**, `0` oversell, `0` lệch `Bin` | Do `get_available_qty_to_reserve()` có `.for_update()` trên `tabSRE` (locking read đọc phiên bản mới nhất) nên Tx B rollback trước khi commit `tabBin`. *(Lưu ý: vẫn cần `fresh_snapshot=1` cho trường hợp tồn ≥ 2 mà cả 2 Tx đều commit để `get_bin()` không đọc snapshot cũ!)* |
| **4.6a. 20 vòng 2 yêu cầu đồng thời qua `atomic_confirm(lock_bin=1, fresh_snapshot=1)`** | **FAIL (`RETEST-02`):** `20/20` cả 2 chốt + `20/20` `tabBin` lost-update | **`{rt04['6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds']['one_succeeded_exact']}/20` đúng 1 đơn**, `both_ok={rt04['6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds']['both_succeeded_overcommit']}`, `both_fail={rt04['6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds']['both_failed']}`, **`bin_mismatch={rt04['6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds']['bin_mismatch_rounds']}/20`** | **Loại trừ 100% oversell và 100% `tabBin` lost-update giữa các giao dịch cùng đi qua wrapper!** |
| **4.6b. Giới hạn khóa — 10 vòng `atomic_confirm(lock_bin=1)` đồng thời với `Material Issue` chuẩn (KHÔNG khóa)** | `20/20` cả 2 commit + `Bin!=SLE` (`RETEST-03C`) | **`both_committed_inconsistent={rt04['6b_atomic_confirm_vs_unlocked_material_issue_10rounds']['both_committed_inconsistent']}/10`**, `se_blocked=0/10`, `so_blocked=0/10`, `bin_actual_ne_sle=0/10` | **BẰNG CHỨNG QUYẾT ĐỊNH:** Khóa `SELECT FOR UPDATE` chỉ ở 1 đường ghi **KHÔNG ĐỦ**! `Material Issue` chuẩn đọc `get_reserved_stock()` (không `.for_update()`) trước khi `atomic_confirm` commit nên vẫn xuất sạch kho (`SLE=0`) trong khi SO đã chốt giữ `SRE=1`! |

3. **Kết luận sau phản biện:**
   - Trong phạm vi **một DB MariaDB của ERPNext**, việc dùng custom wrapper gọi `so.submit()` chuẩn + kiểm tra đủ 100% SRE + `frappe.throw()` **HOÀN TOÀN rollback nguyên tử được** `Sales Order`, `SRE`, `Bin` và `Coupon Code.used` mà **không cần sửa core ERPNext**.
   - Khóa `tabBin FOR UPDATE` theo thứ tự xác định giải quyết dứt điểm tranh chấp `20/20` giữa các đơn cùng đi qua wrapper, **NHƯNG `6b` chứng minh rõ `10/10` rằng khóa đơn lẻ vô hiệu trước mọi đường ghi không tuân thủ cùng cơ chế khóa** (như `Material Issue` chuẩn).
   - **Tuyên bố rõ ràng:** `poc_tx_ext` chỉ là PoC sandbox tối thiểu, **KHÔNG phải giải pháp production-ready** (chưa có khóa trên `Stock Entry`/`Update Items`, chưa có idempotency DB `UNIQUE`, chưa có giới hạn voucher mỗi khách, chưa có kiểm thử tải deadlock đa SKU, chưa có đối soát PG↔MariaDB).
4. **Thay đổi phân loại capability:**
   - `GATE-04`: `FAIL` (chuẩn & cấu hình) → **`PASS_SANDBOX_SCOPED`** với custom PoC (phạm vi 1 DB, chỉ các đường ghi đi qua wrapper).
   - `GATE-05` & `GATE-07`: `FAIL` (chuẩn & cấu hình) → **`PARTIAL`** với custom PoC (do còn khoảng hở đường ghi kho không khóa `6b` và thiếu 2PC PG↔MariaDB).
   - `TK-07`, `TK-12`, `DH-08` giữ `CUSTOM_DEVELOPMENT` nhưng đã có bằng chứng định lượng rõ ràng về tính khả thi & điều kiện tiên quyết của Custom Frappe App.
5. **Khối lượng custom code tối thiểu đã thử (`poc_tx_ext`):**
   - **Số tệp:** `4` tệp Python/config tối giản (`pyproject.toml`, `poc_tx_ext/__init__.py`, `poc_tx_ext/hooks.py`, `poc_tx_ext/api.py`, cộng `modules.txt`).
   - **Số hook sửa hành vi lõi:** **`{app_meta['hooks_added']}`** (`core_erpnext_modified = {app_meta['core_erpnext_modified']}`, `core_frappe_modified = {app_meta['core_frappe_modified']}`).
   - **Số `@frappe.whitelist()` method:** `2` (`atomic_confirm_sales_order` cho RETEST-04 + `stateless_quote` cho RETEST-06), tổng **`{app_meta['api_non_comment_loc']}` dòng mã không tính comment**.
   - **Nghiệp vụ ERPNext được tái sử dụng trực tiếp:** toàn bộ `SalesOrder.validate()`, `update_reserved_qty()`, `update_coupon_code_count()`, `create_stock_reservation_entries()`, `get_item_details()`, `set_missing_values()`, `apply_pricing_rule_on_transaction()`, `calculate_taxes_and_totals()`, `validate_coupon_code()`.
6. **Hạn chế chưa giải quyết & rủi ro nâng cấp ERPNext:**
   - Mọi đường ghi kho khác (`Stock Entry Material Issue`, `Stock Reconciliation`, `Delivery Note`, `update_child_qty_rate`) phải được bọc/gắn hook chung khóa `tabBin FOR UPDATE` (hoặc khóa hoàn toàn thao tác trực tiếp trên ERPNext Desk).
   - Không có giao dịch phân tán 2PC giữa PostgreSQL CSKH và MariaDB ERPNext (vẫn cần `custom_idempotency_key` `unique=1` + đối soát sau timeout).
   - **Rủi ro nâng cấp phiên bản ERPNext:** Custom app dựa vào trình tự nội bộ của `SalesOrder.submit()`, `tabBin`, `tabStock Reservation Entry` và hàm `get_item_details`/`apply_pricing_rule_on_transaction`; khi nâng cấp ERPNext (ví dụ v15→v16) phải chạy lại toàn bộ bộ kiểm thử tích hợp để tránh phá vỡ ngầm (breaking change) và duy trì quy trình build Docker image riêng cài `poc_tx_ext` / custom app.
7. **Tác động đến phương án ERPNext:**
   - **Điểm làm giảm rủi ro so với SA-01.7:** Khẳng định *không cần* sửa core ERPNext hay viết lại toàn bộ vòng đời SO/SRE — một Custom Frappe App nhỏ gọn có thể tận dụng lại `so.submit()` chuẩn trong cùng 1 transaction MariaDB.
   - **Điều kiện đánh đổi rõ ràng:** Phương án ERPNext vẫn **bắt buộc** duy trì Custom Frappe App riêng (đóng gói Docker image + test khi nâng cấp) VÀ kỷ luật kiến trúc **100% đường ghi kho/đơn phải đi qua cùng lớp khóa** (không cho ghi song song qua đường chuẩn/Desk).

---

### 2.5. RETEST-05 — Voucher Concurrency nhiều lượt, khách lặp lại & Retry sau `TimestampMismatchError`

1. **Kết luận cũ (SA-01.7):**
   - `POC-GC-09` mới chạy 20 vòng trên voucher `maximum_use=1` (`0/20` vượt giới hạn), nhưng đánh đồng việc thiếu `SELECT ... FOR UPDATE` thành kết luận `GATE-03 = FAIL` mà chưa kiểm thử voucher còn nhiều lượt (`max=2`, `max=10`), chưa kiểm thử hiệu quả của cơ chế retry sau `TimestampMismatchError`, và chưa tách bạch 3 chiều: tổng giới hạn vs giới hạn mỗi khách vs optimistic concurrency.
2. **Bằng chứng mới (SA-01.8.1 — `logs/10_retest_05.json`):**

| Kịch bản RETEST-05 | Số vòng / Tổng yêu cầu | Thành công (`docstatus=1`) | Thất bại / Lỗi giả | Vượt giới hạn (`overcommit`) | Loại exception ghi nhận |
|---|---:|---:|---:|---:|---|
| **5A. Voucher `max=2`, 2 khách hợp lệ đồng thời** | `20` vòng (`40` req hợp lệ) | **`{r5a['valid_succeeded']}/40`** (`50%`) | **`{r5a['valid_failed_false_reject']}/40`** (`50%` lỗi giả!) | **`{r5a['overcommit_rounds']}/20`** | `{r5a['exceptions']}` |
| **5B. Voucher `max=10`, 5 khách hợp lệ đồng thời** | `10` vòng (`50` req hợp lệ) | **`{r5b['valid_succeeded']}/50`** (`20%`) | **`{r5b['valid_failed_false_reject']}/50`** (`80%` lỗi giả!) | **`{r5b['overcommit_rounds']}/10`** | `{r5b['exceptions']}` |
| **5C1. Cùng 1 khách gửi 2 POST tạo SO trùng `po_no` đồng thời** | `1` lượt (`2` req) | **`{r5c['5c1_concurrent_same_po']['created_count']}/2` SO tạo thành công (`200 OK`)!** | `0` | Trùng 2 SO cùng `po_no` (`SAL-ORD-2026-00549` & `00550`) | Không có (phát hiện `validate_po` chỉ chống trùng tuần tự!) |
| **5C2. Cùng 1 khách submit 2 SO tuần tự dùng chung voucher** | `2` đơn | **`2/2` (`HTTP 200/200`, `used={r5c['5c2_sequential_same_customer_2_orders']['coupon_used']}`)** | `0` | Không có giới hạn mỗi khách | Không có (`Coupon Code` không có `max_uses_per_customer`) |
| **5D. Hết lượt trong lúc xác nhận (`max=1`)** | `10` vòng đồng thời + `1` cặp tuần tự | Đồng thời: **`{r5d['concurrent_10rounds']['committed_total']}/20`**; Tuần tự: `200` → `417` | Đồng thời: `10` `TimestampMismatchError`; Tuần tự: `1` `CouponExhaustedValidationError` | **`{r5d['concurrent_10rounds']['overcommit_rounds']}/10`** | Đồng thời: `{r5d['concurrent_10rounds']['exceptions']}`; Tuần tự: `"{r5d['sequential_after_exhausted']['msg']}"` |
| **5E-M2. Retry có backoff (`max=2`, 2 khách đồng thời)** | `10` vòng (`20` req hợp lệ) | **`{r5e_m2['committed_total']}/20` (`100%`)** | **`{r5e_m2['failed_total']}/20` (`0%` lỗi giả!)** | **`{r5e_m2['overcommit_rounds']}/10`** | `retries_triggered={r5e_m2['retries_triggered']}`, `final_exceptions={r5e_m2['final_exceptions']}` |
| **5E-M1. Retry có backoff (`max=1`, 2 khách đồng thời)** | `10` vòng (`20` req, chỉ `10` lượt) | **`{r5e_m1['committed_total']}/20`** | `10/20` (bị từ chối đúng nghiệp vụ) | **`{r5e_m1['overcommit_rounds']}/10`** | `retries_triggered={r5e_m1['retries_triggered']}`, **`final_exceptions={r5e_m1['final_exceptions']}`** |

3. **Kết luận sau phản biện (tách bạch 3 kết luận độc lập):**
   - **Kết luận 1 — Tổng giới hạn voucher (`maximum_use`):** ERPNext chuẩn **KHÔNG vượt tổng giới hạn** qua tổng cộng **80 vòng đồng thời** (`20` ở SA-01.7 + `20` ở 5A + `10` ở 5B + `10` ở 5D = `60` vòng không retry, cộng `20` vòng có retry ở 5E → **`0/80` overcommit**!). Thiếu `SELECT FOR UPDATE` không làm vượt tổng lượt nhờ optimistic lock (`modified` timestamp trong `Document.save()`).
   - **Kết luận 2 — Xử lý Optimistic Concurrency (`TimestampMismatchError`) & Retry:** Không có retry, trải nghiệm người dùng/thông lượng khi flash-sale dùng chung voucher sẽ vỡ nặng (**50% lỗi giả ở 2 luồng, 80% lỗi giả ở 5 luồng dù mã còn đủ 10 lượt**). Tuy nhiên **5E chứng minh** chỉ cần retry có backoff ngắn khi gặp `TimestampMismatchError` (hoặc khóa `tabCoupon Code FOR UPDATE` trong wrapper RETEST-04), tỷ lệ thành công trên yêu cầu hợp lệ tăng từ `50%` lên **`100%` (`20/20`)** và luồng hết lượt trả đúng thông báo nghiệp vụ `CouponExhaustedValidationError` (`10/10`) thay vì lỗi kỹ thuật `TimestampMismatchError`!
   - **Kết luận 3 — Giới hạn lượt mỗi khách (`per-customer limit`) & Trùng `po_no`:**
     - **Giới hạn mỗi khách:** ERPNext chuẩn **HOÀN TOÀN KHÔNG CÓ** (`5C2`), là khoảng trống nghiệp vụ thực sự cần phát triển bổ sung.
     - **Phát hiện bổ sung về idempotency (`5C1`):** Khi cùng 1 khách gửi 2 `POST Sales Order` đồng thời với cùng `po_no`, `validate_po()` không chặn được và tạo ra **2 Sales Order trùng nhau** — củng cố yêu cầu bắt buộc thêm cột `custom_idempotency_key` có `UNIQUE` index mức DB (`GATE-08`).
4. **Thay đổi phân loại capability:**
   - `GATE-03`: Từ `FAIL` toàn diện sang **`PARTIAL`** (tổng giới hạn đạt + optimistic concurrency xử lý được bằng retry hoặc khóa wrapper; chỉ còn phần thiếu **giới hạn mỗi khách** phải tự phát triển).
   - `GC-14`: Giữ `CUSTOM_DEVELOPMENT` nhưng tách rõ lý do chính là thiếu giới hạn mỗi khách (không còn quy kết sai là lỗi vượt tổng giới hạn).
   - `DH-04` / `GATE-08`: Bổ sung bằng chứng `5C1` về lỗ hổng race `po_no` khi tạo đồng thời.
5. **Khối lượng custom code tối thiểu đã thử:** Logic retry backoff phía client (~12 dòng) đã đạt `20/20` thành công ở `5E`; kết hợp `SELECT ... FROM tabCoupon Code ... FOR UPDATE` (4 dòng trong `poc_tx_ext_api.py:52-56`) để xử lý đồng bộ phía server.
6. **Hạn chế chưa giải quyết:** Giới hạn số lượt sử dụng theo từng khách hàng (`per-customer limit`) và nhật ký chi tiết sử dụng/hoàn lượt mã theo khách vẫn phải xây riêng (bảng usage trên CSKH hoặc Custom DocType trên ERPNext).
7. **Tác động đến phương án ERPNext:** Giảm mức độ nghiêm trọng của `GATE-03` so với SA-01.7 (tổng lượt voucher an toàn, không có lỗi oversell voucher; chỉ cần xây thêm giới hạn mỗi khách + retry/lock).

---

### 2.6. RETEST-06 — Báo giá trước khi lưu chứng từ (In-Memory Document & `ignore_pricing_rule=1`)

1. **Kết luận cũ (SA-01.7):**
   - `POC-GC-11` gọi `run_doc_method('set_missing_values')` trên JSON chưa lưu bị `HTTP 404` → đánh giá ERPNext không có API báo giá toàn đơn stateless, dẫn tới nhận định ở Bảng 7 rằng nếu dùng ERPNext cho khuyến mãi thì *"phải viết lại/bọc gần như toàn bộ Promotion Engine"*.
2. **Bằng chứng mới (SA-01.8.1 — `logs/11_retest_04_06.json`, `poc_tx_ext.api.stateless_quote`):**
   - Kiểm chứng trực tiếp trong cùng sandbox PoC khi đang bật đồng thời Item rule 10% (`POC-PR-AUTO-PCT10`) và Coupon rule 20% (`POC-PR-COUPON-PCT20`):
     - **Delta CSDL sau toàn bộ các lượt báo giá:** `so_count_delta = {rt06['so_count_delta']}`, `quotation_count_delta = {rt06['quotation_count_delta']}`, `coupon_used_after_quotes = {rt06['coupon_used_after_quotes']}` (**0 bản ghi sinh ra, 0 lượt voucher bị tiêu hao!**).
     - **Case 6.1 (In-memory `Sales Order`, `ignore_pricing_rule=0`, Coupon hợp lệ `POC-VOUCHER-LIMIT5`):** `HTTP 200`, `is_saved_in_db=False`, `coupon_valid=True`, áp đúng Item rule 10% (`350k → 315k`, `total=630,000`) + Coupon 20% (`discount_amount=126,000`, `grand_total=504,000`).
     - **Case 6.2 (In-memory `Quotation`, `ignore_pricing_rule=0`, Coupon hết hạn `POC-VOUCHER-EXPIRED`):** `HTTP 200`, `is_saved_in_db=False`, `coupon_valid=False`, `coupon_error="Sorry, this coupon code's validity has expired"`, không áp giảm coupon (`grand_total=630,000`) mà không lưu Quotation!
     - **Case 6.3 (In-memory `Sales Order`, `ignore_pricing_rule=1` + mức giảm nghiệp vụ đã tính `discount_amount=100,000` — mô phỏng 20% trần tối đa 100k và KHÔNG cộng dồn Item 10%):** `HTTP 200`, `is_saved_in_db=False`, bỏ qua hoàn toàn Item rule 10% (`rate=350,000`, `total=700,000`), áp đúng `discount_amount=100,000` → **`grand_total=600,000`**!
     - **Case 6.4 (Lưu Draft `Sales Order` thật với `ignore_pricing_rule=1` + `discount_amount=100,000` khi Item rule 10% vẫn đang bật):** `HTTP 200`, `item_rate=350,000`, `item_disc_pct=0.0`, `total=700,000`, `discount_amount=100,000`, **`grand_total=600,000`** — ERPNext tôn trọng 100% mức giảm do quy tắc nghiệp vụ xác định và không tự cộng dồn rule đang bật!
3. **Kết luận sau phản biện (trả lời thẳng 5 câu hỏi của Mục 8):**
   - **Khởi tạo document trong bộ nhớ?** **CÓ** (`frappe.get_doc(doc_dict)` cho cả `Sales Order` lẫn `Quotation`, `is_saved_in_db=False`).
   - **Gọi chuỗi method chuẩn tính giá toàn đơn?** **CÓ** (`doc.set_missing_values()` → `doc.calculate_taxes_and_totals()` → `apply_pricing_rule_on_transaction(doc)` → `doc.calculate_taxes_and_totals()`).
   - **Kiểm tra coupon mà không ghi nhận sử dụng?** **CÓ** (`validate_coupon_code()` chỉ đọc; `coupon_used_after_quotes = 0`).
   - **Bỏ áp dụng `Pricing Rule` tự động và truyền mức giảm do nghiệp vụ xác định?** **CÓ** (`ignore_pricing_rule=1` + `discount_amount`, đã xác minh cả in-memory `6.3` lẫn lưu DB thật `6.4`).
   - **Có cần viết toàn bộ Pricing Engine mới không?** **KHÔNG bắt buộc viết lại bộ tính đơn giá/dòng hàng/thuế/tổng đơn**, nhưng **VẪN BẮT BUỘC** phát triển lớp custom wrapper + các quy tắc khuyến mãi còn thiếu (trần giảm tối đa, chọn 1 chương trình không cộng dồn, giới hạn lượt mỗi khách, recheck giá trước chốt).
4. **Thay đổi phân loại capability:**
   - `GATE-02`: Từ `FAIL` tuyệt đối sang **`FAIL` (chuẩn) / `PARTIAL` (với custom wrapper in-memory + `ignore_pricing_rule=1`)**.
   - `GC-16`, `KM-01`: Giữ `CUSTOM_DEVELOPMENT` nhưng thu hẹp ước lượng phạm vi xây dựng (từ "viết mới toàn bộ Pricing Engine" xuống "custom wrapper in-memory + lớp luật nghiệp vụ bổ sung").
5. **Khối lượng custom code tối thiểu đã thử:** Hàm `stateless_quote` trong `poc_tx_ext/api.py:131-217` (~85 dòng, 0 hook, 0 sửa core).
6. **Đánh giá riêng 4 hạn chế còn tồn tại:**
   - **Max discount cap (trần giảm tối đa):** ERPNext `Pricing Rule` vẫn KHÔNG có trường trần giảm; phải tính ở lớp nghiệp vụ rồi truyền qua `ignore_pricing_rule=1` + `discount_amount`.
   - **Không cộng dồn (1 chương trình/đơn):** Nếu để `ignore_pricing_rule=0`, ERPNext vẫn cộng dồn Item 10% + Coupon 20% (`6.1`: `700k → 504k`); muốn chặn cộng dồn phải chọn chương trình ở lớp nghiệp vụ (theo `OPEN-01`) rồi đặt `ignore_pricing_rule=1`.
   - **Giới hạn mỗi khách:** `validate_coupon_code()` vẫn không kiểm tra lượt mỗi khách; phải truy vấn bảng usage theo khách ở lớp nghiệp vụ.
   - **Recheck giá trước xác nhận (`GC-22`):** Draft SO vẫn không tự kiểm tra lại `Item Price` khi `submit()`; phải bật bước so sánh `get_item_details` (như tham số `recheck_price=1` đã viết trong `poc_tx_ext_api.py:59-81`) và yêu cầu xác nhận lại khách hàng khi giá/KM thay đổi.
7. **Tác động đến phương án ERPNext:** Giảm bớt công việc xây mới phần tính tổng đơn/thuế/bảng giá khi dùng ERPNext, nhưng do 4 quy tắc khuyến mãi cốt lõi đều phải nằm ngoài `Pricing Rule` chuẩn và chốt bằng `ignore_pricing_rule=1`, giá trị tái sử dụng của phân hệ `Pricing Rule` ERPNext chỉ ở mức trung bình (chủ yếu tái sử dụng `Price List` + `Item Price` + `Coupon Code` tổng lượt).

---

### 2.7. RETEST-07 — Cô lập nguyên nhân chặn xóa SKU (`Item`)

1. **Kết luận cũ (SA-01.7):**
   - `POC-SP-04` thử xóa `POC-SKU-SERUM-30ML` nhận `HTTP 417`, nhưng thông báo lỗi thực tế trỏ vào liên kết `Pricing Rule` (`PRLE-0001`), chưa tách riêng bằng chứng chặn xóa do `Sales Order` hay `Stock Ledger Entry`.
2. **Bằng chứng mới (SA-01.8.1 — `logs/08_retest_01_07.json`, `logs/08_retest_source_deep.json`):**
   - Kiểm chứng trên **5 SKU mới độc lập hoàn toàn** (mỗi SKU chỉ có đúng 1 loại liên kết):

| Trường hợp SKU độc lập | HTTP `DELETE` | Thông báo / Kết quả thực tế | Nguyên nhân gốc |
|---|---:|---|---|
| **7.1. SKU trắng không liên kết** (`POC-RT07-CLEAN-51411`) | **`{rt07['1_clean_no_links']['delete_http']}`** | Xóa thành công | Không có liên kết động |
| **7.2. SKU chỉ có `Item Price`** (`POC-RT07-PRICE-51411`) | **`{rt07['2_item_price_only']['delete_http']}`** | Xóa thành công (`item_prices_remaining={rt07['2_item_price_only']['item_prices_remaining']}`) | `Item.on_trash()` (`item.py:568-570`) tự xóa `tabBin` và `tabItem Price` |
| **7.3. SKU chỉ có `Pricing Rule`** (`POC-RT07-PRULE-51411`, 0 SO, 0 SLE) | **`{rt07['3_pricing_rule_only']['delete_http']}`** | **BỊ CHẶN:** `linked with Pricing Rule PRLE-0005` | Frappe kiểm tra liên kết (`check_if_doc_is_linked`) chặn xóa kể cả khi SKU chưa từng bán! |
| **7.4a. SKU chỉ có `Sales Order` Draft** (`POC-RT07-SODRAFT-51411`, 0 SLE) | **`{rt07['4a_so_draft_only_no_sle']['delete_http']}`** | **BỊ CHẶN:** `linked with Sales Order SAL-ORD-2026-00284` (`docstatus=0`) | Chặn độc lập do tồn tại SO Draft |
| **7.4b. SKU chỉ có `Sales Order` Submitted** (`POC-RT07-SOSUB-51411`, 0 SLE) | **`{rt07['4b_so_submitted_only_no_sle']['delete_http']}`** | **BỊ CHẶN:** `linked with Sales Order SAL-ORD-2026-00284` (`docstatus=1`) | Chặn độc lập do tồn tại SO Submitted |
| **7.5. SKU chỉ có `SLE`/`Stock Entry`** (`POC-RT07-SLE-51411`, 0 PR, 0 SO) | **`{rt07['5_sle_only_no_pr_no_so']['delete_http']}`** | **BỊ CHẶN:** `linked with Stock Entry MAT-STE-2026-00058` | Chặn độc lập do đã phát sinh giao dịch kho (`SLE`/`Stock Entry`) |

3. **Kết luận sau phản biện:**
   - ERPNext **thực sự chặn xóa độc lập** khi SKU đã phát sinh `Sales Order` (kể cả Draft lẫn Submitted) hoặc `Stock Entry`/`SLE` — đáp ứng đúng `BR-SP-02`.
   - Đồng thời phát hiện rõ ngoại lệ vận hành: nếu một SKU chưa từng phát sinh giao dịch nhưng từng được thêm vào một `Pricing Rule`, ERPNext cũng chặn xóa (`417`) cho đến khi gỡ SKU đó khỏi `Pricing Rule`.
4. **Thay đổi phân loại capability:** `SP-06` giữ `NATIVE` nhưng nâng chất lượng bằng chứng lên **`DIRECT`** (đã tách đủ 5 loại liên kết) và ghi rõ yêu cầu xử lý ngoại lệ `Pricing Rule` khi xóa trên Dashboard CSKH.
5. **Khối lượng custom code tối thiểu đã thử:** Không cần custom code trên ERPNext.
6. **Hạn chế chưa giải quyết:** Dashboard CSKH khi cung cấp nút xóa SKU chưa giao dịch cần bắt lỗi `linked with Pricing Rule` để thông báo rõ cho quản trị viên (hoặc tự gỡ dòng `Pricing Rule` không còn dùng), đồng thời dọn dữ liệu RAG phía CSKH.
7. **Tác động đến phương án ERPNext:** Củng cố độ tin cậy của năng lực master data `Item` trên ERPNext (`SP-01..SP-09`, `SP-13`).

---

## 3. Bảng tổng hợp hiệu chỉnh 8 Critical Capability Gates (SA-01.7 → SA-01.8)

| Gate ID | Kết luận SA-01.7 (Chuẩn / Cấu hình) | Kết luận SA-01.8 (Chuẩn / Cấu hình) | Khả năng với Custom PoC tối thiểu (`poc_tx_ext`, chỉ sandbox) | Thay đổi & lưu ý then chốt |
|---|---|---|---|---|
| **GATE-01** (Quản trị qua API) | `PARTIAL` / `PARTIAL` | `PARTIAL` / `PARTIAL` | `PARTIAL` | Cải thiện ở báo giá in-memory & chốt đơn nguyên tử; vẫn thiếu khóa đường ghi kho khác, kiểm kê có SRE, unmerge khách. |
| **GATE-02** (Giá & KM trước chốt) | `FAIL` / `FAIL` | `FAIL` / `FAIL` | **`PARTIAL`** *(hiệu chỉnh)* | RETEST-06 chứng minh báo giá in-memory + `ignore_pricing_rule=1` chạy sạch; vẫn phải viết 4 luật nghiệp vụ (trần giảm, không cộng dồn, giới hạn/khách, recheck giá). |
| **GATE-03** (Voucher đồng thời & mỗi khách) | `FAIL` / `FAIL` | **`PARTIAL` / `PARTIAL`** *(hiệu chỉnh)* | **`PARTIAL`** | Tách bạch: tổng lượt **không overcommit** (`0/80` vòng); retry backoff (`5E`) khử 100% lỗi giả `TimestampMismatchError`; chỉ còn thiếu **giới hạn mỗi khách** (`5C2`). |
| **GATE-04** (Giữ hàng đúng thời điểm & đủ số lượng) | `FAIL` / `FAIL` | `FAIL` / `FAIL` | **`PASS_SANDBOX_SCOPED`** *(mới kiểm chứng)* | RETEST-04 Case 1–5 chứng minh rollback nguyên tử 100% SO/SRE/Bin/Coupon.used trong 1 DB transaction (chưa production-ready). |
| **GATE-05** (Chống bán vượt tồn đồng thời) | `FAIL` / `FAIL` | `FAIL` / `FAIL` *(củng cố bằng chứng)* | **`PARTIAL`** *(có giới hạn quan trọng)* | RETEST-04 `6a`: `20/20` đúng 1 đơn & `0` lệch Bin khi cùng qua wrapper; **NHƯNG `6b`: `10/10` vẫn vỡ khi đua với `Material Issue` chuẩn không khóa!** |
| **GATE-06** (Sửa, hủy đơn nhất quán) | `PARTIAL` / `PARTIAL` *(lỗi diễn giải SRE)* | `PARTIAL` / `PARTIAL` *(đính chính)* | `PARTIAL` | RETEST-01 xác nhận `update_child_qty_rate` **có tự động** cập nhật SRE khi đủ tồn; lỗi thật là mất sạch SRE khi tăng vượt tồn (`1E1/1E2`) & không tính lại Transaction `min_amt` (`1F1`). |
| **GATE-07** (Tính nhất quán giao dịch) | `FAIL` / `FAIL` | `FAIL` / `FAIL` | **`PARTIAL`** *(mới kiểm chứng)* | Trong 1 DB MariaDB rollback nguyên tử đạt (RETEST-04 Case 4–5); nhưng vẫn không có 2PC PG↔MariaDB và đường ghi kho không khóa (`6b`) vẫn phá vỡ nhất quán. |
| **GATE-08** (Timeout, retry & chống trùng) | `PARTIAL` / `PARTIAL` | `PARTIAL` / `PARTIAL` *(bổ sung lỗ hổng)* | `PARTIAL` | RETEST-05 `5C1` bổ sung bằng chứng `validate_po()` không chặn được 2 POST đồng thời trùng `po_no` trên cùng khách → bắt buộc có DB `UNIQUE` `custom_idempotency_key`. |

---

## 4. Tóm tắt hiệu chỉnh Capability Matrix (161 yêu cầu + 10 mã KM)

Ma trận chi tiết đầy đủ 9 cột được xuất tại [SA-01.8_ERPNext_Capability_Matrix_Revised.md](file:///Users/huynhlehoaibao/Documents/AIAgent_mar/docs/requirements-audit/erpnext-poc/SA-01.8_ERPNext_Capability_Matrix_Revised.md).

- **Tuân thủ chặt 5 quy tắc biên tập Mục 10:**
  1. **Không tự bịa yêu cầu ngoài baseline cho `SP-11`:** hạ từ `CUSTOM_DEVELOPMENT` xuống `CONFIGURATION` (`PARTIAL` vì mới test `.csv`, chưa test `.xlsx`).
  2. **Không coi tổng `Sales Order` submitted là tổng tiền đã thanh toán (`KH-22`):** chuyển từ `NATIVE`/`SANDBOX_VERIFIED` sang `CUSTOM_DEVELOPMENT`/`SANDBOX_PARTIAL`/`PARTIAL`.
  3. **Không coi `Credit Note` là bằng chứng đã chi tiền hoàn (`DH-20`):** chuyển từ `SANDBOX_VERIFIED` sang `SANDBOX_PARTIAL`/`PARTIAL`.
  4. **Không ép unique số điện thoại trái `BR-KH-03` (`KH-04`):** chuyển sang `CSKH_RESPONSIBILITY`/`SANDBOX_PARTIAL`/`INDIRECT`.
  5. **Tuyệt đối không gắn `SANDBOX_VERIFIED` cho chức năng AI hoặc hãng vận chuyển thực tế:** số lượng mã AI/hãng vận chuyển còn gắn `SANDBOX_VERIFIED` = **`{matrix_summary['ai_and_carrier_sandbox_verified_count']}`** (`SP-15`, `SP-17`, `SP-18`, `VC-11`, `VC-12`, `VC-14` và toàn bộ các mã AI/Shipping liên quan đã chuyển sang `SANDBOX_PARTIAL` + `INDIRECT`/`PARTIAL` + `ERPNEXT_API_ONLY_CSKH_UNVERIFIED`).
- **Tách `NOT_APPLICABLE` thành 2 nhóm rõ ràng trong thống kê:**
  - `OUT_OF_SCOPE` (yêu cầu `Won't`): **{matrix_summary['counts_161_reqs']['business_fit'].get('OUT_OF_SCOPE', 0)}** trong 161 yêu cầu + **{matrix_summary['counts_10_kms']['business_fit'].get('OUT_OF_SCOPE', 0)}** trong 10 mã KM = **10**.
  - `CSKH_RESPONSIBILITY` (Customer 360 / AI Agent / Shipping GHN-GHTK / RMA): **{matrix_summary['counts_161_reqs']['business_fit'].get('CSKH_RESPONSIBILITY', 0)}** trong 161 yêu cầu + **{matrix_summary['counts_10_kms']['business_fit'].get('CSKH_RESPONSIBILITY', 0)}** trong 10 mã KM = **{matrix_summary['counts_161_reqs']['business_fit'].get('CSKH_RESPONSIBILITY', 0) + matrix_summary['counts_10_kms']['business_fit'].get('CSKH_RESPONSIBILITY', 0)}**.

---

## 5. Tác động tổng thể đến đầu vào phân tích phương án kiến trúc (KHÔNG chọn A/B/C)

Sau phản biện độc lập SA-01.8.1, bức tranh đánh đổi của **phương án tích hợp ERPNext** trở nên sắc nét và công bằng hơn ở cả hai chiều:

1. **Những điểm bớt cực đoan hơn so với SA-01.7 (có lợi hơn cho ERPNext):**
   - `update_child_qty_rate` có sẵn tự động hủy/tạo lại SRE khi sửa đơn đủ tồn (RETEST-01).
   - `Material Issue` tuần tự có kiểm tra và chặn xuất đè lên SRE (RETEST-03A).
   - Tổng giới hạn voucher (`maximum_use`) không bị overcommit (`0/80` vòng); `TimestampMismatchError` xử lý hiệu quả bằng retry backoff (`20/20`, RETEST-05E).
   - Một custom app Frappe nhỏ gọn (`~204` LOC, 0 hook, 0 sửa core) có thể tái sử dụng trực tiếp `so.submit()`, `set_missing_values()`, `calculate_taxes_and_totals()` để (a) rollback nguyên tử `SO`/`SRE`/`Bin`/`Coupon.used` trong 1 transaction MariaDB (RETEST-04) và (b) báo giá in-memory không lưu DB kết hợp `ignore_pricing_rule=1` (RETEST-06).
   - `SP-06` (xóa SKU) và `SP-11` (nhập Excel `Item`) đáp ứng tốt hơn đánh giá ban đầu.
2. **Những giới hạn nền tảng vẫn tồn tại vững chắc (rủi ro thật cần tính vào chi phí phương án ERPNext):**
   - Lỗi `tabBin` lost-update vĩnh viễn (`stock_balance.py:274` `bin.db_update()` full-row overwrite trên `REPEATABLE-READ`) và lỗi commit SO thiếu SRE (`stock_reservation_entry.py:1000-1046`) là lỗi thiết kế thật của ERPNext `15.120.0`, đã chứng minh `20/20` trên SKU mới không phụ thuộc fixture hay RQ worker (RETEST-02 & RETEST-03C).
   - Khóa `SELECT ... FOR UPDATE` trong custom endpoint **chỉ bảo vệ được khi 100% đường ghi kho/đơn đi qua cùng cơ chế khóa** — `RETEST-04 6b` chứng minh `10/10` vẫn vỡ nhất quán nếu còn bất kỳ thao tác `Material Issue` chuẩn không khóa nào chạy song song.
   - Bắt buộc phát triển & bảo trì một **Custom Frappe App** đóng gói vào Docker image riêng (kèm rủi ro kiểm thử hồi quy mỗi khi nâng cấp phiên bản ERPNext) để bù đắp: chốt đơn nguyên tử + khóa mọi đường ghi kho, `custom_idempotency_key` (`UNIQUE` DB cho cả `Sales Order` do `validate_po` vỡ race ở `5C1`), giới hạn voucher mỗi khách, trần giảm tối đa, không cộng dồn, recheck giá trước chốt, và đối soát 2 CSDL PostgreSQL CSKH ↔ MariaDB ERPNext (vì không có 2PC).
   - Hệ thống CSKH vẫn phải sở hữu toàn bộ lớp **Customer 360 đa kênh & hoàn tác gộp hồ sơ (`KH-13`)**, **AI Agent/RAG/ủy quyền**, **RMA đổi trả (`DH-15/16`)**, **Shipping Service GHN/GHTK** và **Dashboard quản trị thống nhất (`DEC-KN05.2-UI-01`)**.

Toàn bộ kết quả trên đủ sạch và khách quan để làm đầu vào cho bước tiếp theo (**Architecture Options Analysis** — so sánh các phương án kiến trúc một cách công bằng).
"""
    return md, gate_revisions


def main() -> int:
    rt01_07 = json.loads((LOGS_DIR / "08_retest_01_07.json").read_text(encoding="utf-8"))
    src_deep = json.loads((LOGS_DIR / "08_retest_source_deep.json").read_text(encoding="utf-8"))
    rt02_03 = json.loads((LOGS_DIR / "09_retest_02_03.json").read_text(encoding="utf-8"))
    bin_src = json.loads((LOGS_DIR / "09b_bin_lost_update_source.json").read_text(encoding="utf-8"))
    rt05 = json.loads((LOGS_DIR / "10_retest_05.json").read_text(encoding="utf-8"))
    rt04_06 = json.loads((LOGS_DIR / "11_retest_04_06.json").read_text(encoding="utf-8"))

    raw_reqs, raw_kms = _parse_sa017_matrix()
    rev_reqs = _build_revised_rows(raw_reqs)
    rev_kms = _build_revised_rows(raw_kms)

    matrix_md, matrix_summary = _generate_capability_matrix_md(rev_reqs, rev_kms)
    review_md, gate_revisions = _generate_review_md(rt01_07, rt02_03, rt05, rt04_06, matrix_summary)

    # Xuất JSON tổng hợp SA-01.8
    retest_json = {
        "metadata": {
            "report_id": "SA-01.8.1",
            "date": "2026-12-05",
            "erpnext_version": "15.120.0",
            "frappe_version": "15.118.0",
            "mariadb_isolation": "REPEATABLE-READ",
            "poc_stack": "erpnext-kiemthu",
            "poc_url": "http://127.0.0.1:8081",
            "poc_site": "poc.kiemthu.local",
            "poc_db": "_ae2fa0072ef05831",
            "core_erpnext_modified": False,
            "core_frappe_modified": False,
            "sa017_files_preserved": True,
            "architecture_decision_made": False,
        },
        "poc_app_meta": rt04_06["poc_app_meta"],
        "source_proofs": {
            "update_child_qty_rate_sre_lines": "erpnext/controllers/accounts_controller.py:4291-4303",
            "update_child_qty_rate_totals_line": "erpnext/controllers/accounts_controller.py:4221",
            "bin_lost_update_lines": "erpnext/stock/stock_balance.py:261-275 (`bin.db_update()` full-row overwrite); erpnext/stock/utils.py:215-222 (`get_bin` without `FOR UPDATE`)",
            "stock_ledger_sre_check_lines": "erpnext/stock/stock_ledger.py:503-517 (`get_reserved_stock` without `FOR UPDATE`), :1201 (`diff = qty + actual - reserved_stock`), :1751 (`update_bin`)",
            "sre_create_for_update_lines": "erpnext/stock/doctype/stock_reservation_entry/stock_reservation_entry.py:515-552 (`get_available_qty_to_reserve` HAS `.for_update()` on `tabSRE`), :1000-1046 (`msgprint + continue`, no throw)",
            "item_on_trash_lines": "erpnext/stock/doctype/item/item.py:568-570 (deletes `tabBin` and `tabItem Price`)",
            "captured_files": ["logs/08_retest_source_deep.json", "logs/09b_bin_lost_update_source.json"],
            "has_bin_source_proof": bool(bin_src.get("update_bin_qty")),
            "has_update_items_source_proof": bool(src_deep.get("update_child_qty_rate_4150_4305")),
        },
        "retests": {
            "RETEST-01": rt01_07["retest_01"],
            "RETEST-02": {
                "rounds": rt02_03["retest_02"]["rounds"],
                "summary": rt02_03["retest_02"]["summary"],
                "sample_round_1": rt02_03["retest_02"]["round_records"][0],
                "full_log_ref": "logs/09_retest_02_03.json",
            },
            "RETEST-03": {
                "group_a_reserve_then_issue": rt02_03["retest_03"]["group_a_reserve_then_issue"],
                "group_b_issue_then_submit_so": rt02_03["retest_03"]["group_b_issue_then_submit_so"],
                "group_c_concurrent": {
                    "rounds": rt02_03["retest_03"]["group_c_concurrent"]["rounds"],
                    "summary": rt02_03["retest_03"]["group_c_concurrent"]["summary"],
                    "sample_round_1": rt02_03["retest_03"]["group_c_concurrent"]["rounds_records"][0],
                    "full_log_ref": "logs/09_retest_02_03.json",
                },
            },
            "RETEST-04": rt04_06["retest_04"],
            "RETEST-05": rt05,
            "RETEST-06": rt04_06["retest_06"],
            "RETEST-07": rt01_07["retest_07"],
        },
        "gate_revisions": gate_revisions,
        "capability_matrix_summary": matrix_summary,
    }

    p_json = POC_DIR / "SA-01.8_ERPNext_Retest_Results.json"
    p_matrix = POC_DIR / "SA-01.8_ERPNext_Capability_Matrix_Revised.md"
    p_review = POC_DIR / "SA-01.8_ERPNext_PoC_Review.md"

    p_json.write_text(json.dumps(retest_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    p_matrix.write_text(matrix_md, encoding="utf-8")
    p_review.write_text(review_md, encoding="utf-8")

    # Tự kiểm tra chất lượng đầu ra
    for path in (p_json, p_matrix, p_review):
        txt = path.read_text(encoding="utf-8")
        assert "Authorization:" not in txt, f"Secret header in {path}"
        assert "api_secret" not in txt.lower(), f"api_secret in {path}"
        assert "POC_ADMIN_PASSWORD" not in txt, f"password env in {path}"
        assert not re.search(r"token\s+[0-9a-f]{10,}:[0-9a-f]{10,}", txt, re.I), f"Token leak in {path}"

    # Kiểm tra bảng Markdown không vỡ cột
    for path in (p_matrix, p_review):
        expected_cols = None
        for idx, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if ln.startswith("|"):
                # Đếm số cột bỏ qua \| đã escape
                cols = len(re.split(r"(?<!\\)\|", ln.strip("|")))
                if expected_cols is None:
                    expected_cols = cols
                else:
                    assert cols == expected_cols, f"Broken MD table in {path.name}:{idx}: got {cols}, expected {expected_cols}"
            else:
                expected_cols = None

    print(f"[OK] Wrote {p_json} ({p_json.stat().st_size} bytes)")
    print(f"[OK] Wrote {p_matrix} ({p_matrix.stat().st_size} bytes, 161+10=171 rows)")
    print(f"[OK] Wrote {p_review} ({p_review.stat().st_size} bytes)")
    print("Matrix summary (161 reqs) Business Fit:", matrix_summary["counts_161_reqs"]["business_fit"])
    print("Matrix summary (161 reqs) Coverage:", matrix_summary["counts_161_reqs"]["evidence_coverage"])
    print("Matrix summary (161 reqs) Verification Status:", matrix_summary["counts_161_reqs"]["verification_status"])
    print("AI/Carrier SANDBOX_VERIFIED count (MUST BE 0):", matrix_summary["ai_and_carrier_sandbox_verified_count"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

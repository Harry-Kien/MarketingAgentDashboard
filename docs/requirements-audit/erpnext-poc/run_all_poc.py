"""Trình chạy tổng hợp 54 kịch bản PoC SA-01.7 theo thứ tự tuần tự (tránh xung đột cấu hình).

Cách dùng:
    .venv/bin/python docs/requirements-audit/erpnext-poc/run_all_poc.py \
        --tokens /path/to/poc_tokens.json

Hoặc dùng `--merge-only` để gộp lại `SA-01.7_ERPNext_PoC_Results.json` từ các log đã chạy.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parent
LOGS_DIR = POC_DIR / "logs"


def _run_suite(script: str, tokens: str) -> None:
    cmd = [sys.executable, str(POC_DIR / "tests_poc" / script), "--tokens", tokens]
    print(f"\n>>> Running {script} ...")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"Suite {script} exited with code {proc.returncode}")


def merge_results() -> dict[str, Any]:
    env_info = json.loads((LOGS_DIR / "01_env_and_seed_verification.json").read_text(encoding="utf-8"))
    parts = [
        "03_results_d1_d2.json",
        "04_results_d3.json",
        "05_results_d4_d5_d6.json",
        "06_results_d7.json",
    ]
    scenarios: list[dict[str, Any]] = []
    for fname in parts:
        p = LOGS_DIR / fname
        if p.exists():
            scenarios.extend(json.loads(p.read_text(encoding="utf-8")))

    by_id = {s["poc_id"]: s for s in scenarios}

    def _r(pid: str) -> dict[str, Any]:
        return by_id.get(pid, {})

    # Tổng hợp 8 Critical Capability Gates dựa trực tiếp trên bằng chứng sandbox + source
    gates = [
        {
            "gate_id": "GATE-01",
            "name": "Quản trị nghiệp vụ qua API (DEC-KN05.2-UI-01)",
            "erpnext_native_result": "PARTIAL",
            "after_configuration_result": "PARTIAL",
            "additional_work": "Custom endpoint/orchestration cho báo giá stateless, chốt đơn nguyên tử, sửa đơn đồng bộ SRE/KM, import Excel hợp nhất, unmerge khách hàng; cấp Custom DocPerm cho tài khoản API riêng.",
            "remaining_risks": "Thao tác trên Desk bỏ qua logic điều phối phía CSKH có thể gây lệch trạng thái nếu vẫn cho người dùng thao tác song song trên Desk.",
            "evidence_ids": ["POC-SP-01", "POC-SP-02", "POC-SP-03", "POC-SP-06", "POC-IT-01", "POC-IT-06"],
        },
        {
            "gate_id": "GATE-02",
            "name": "Tính giá và khuyến mãi trước chốt đơn",
            "erpnext_native_result": "FAIL",
            "after_configuration_result": "FAIL",
            "additional_work": "Phát triển pricing/promotion engine hoặc custom endpoint riêng để: (1) áp trần giảm tối đa (max cap), (2) chặn cộng dồn Item + Transaction rule trên toàn đơn, (3) tính báo giá stateless không lưu SO, (4) kiểm tra lại giá/KM ngay trước lúc Submit (BR-GC-07/08).",
            "remaining_risks": "Nếu vẫn dùng Pricing Rule chuẩn song song với logic CSKH dễ lệch kết quả khi admin tạo rule trên ERPNext.",
            "evidence_ids": ["POC-GC-02", "POC-GC-03", "POC-GC-04", "POC-GC-05", "POC-GC-06", "POC-GC-11", "POC-GC-12"],
        },
        {
            "gate_id": "GATE-03",
            "name": "Giới hạn voucher đồng thời & theo khách hàng",
            "erpnext_native_result": "FAIL",
            "after_configuration_result": "FAIL",
            "additional_work": "Xây cơ chế khóa hàng bi quan (`SELECT ... FOR UPDATE` trên bảng coupon/usage), bổ sung kiểm soát giới hạn lượt mỗi khách (Coupon Code chuẩn không có trường này), chuẩn hóa thông báo hết lượt thay cho TimestampMismatchError và xử lý concurrent tranh chấp khi maximum_use > 1.",
            "remaining_risks": "Ở ERPNext chuẩn, `update_coupon_code_count()` không khóa `FOR UPDATE`; chỉ dựa vào optimistic `modified` timestamp (chặn 20/20 vượt lượt trong test 1 slot nhưng gây lỗi giả TimestampMismatchError khi 2 khách hợp lệ dùng cùng mã nhiều lượt đồng thời).",
            "evidence_ids": ["POC-GC-07", "POC-GC-08", "POC-GC-09", "POC-GC-10"],
        },
        {
            "gate_id": "GATE-04",
            "name": "Giữ hàng đúng thời điểm và đủ số lượng",
            "erpnext_native_result": "FAIL",
            "after_configuration_result": "FAIL",
            "additional_work": "Bật `enable_stock_reservation=1`, `allow_partial_reservation=0`, đồng thời BẮT BUỘC bổ sung server-side validation/custom app hoặc orchestration ném lỗi rollback khi bất kỳ dòng nào không giữ đủ 100% thay vì chỉ `frappe.msgprint` + `continue` như `stock_reservation_entry.py:1000-1046`.",
            "remaining_risks": "Ngay cả sau cấu hình (`enable_stock_reservation=1, allow_partial_reservation=0`), `SalesOrder.submit()` vẫn thành công (`docstatus=1`) khi thiếu hàng hoặc hết hàng, chỉ bỏ qua dòng thiếu SRE.",
            "evidence_ids": ["POC-TK-02", "POC-TK-03", "POC-TK-04", "POC-TK-05", "POC-TK-07"],
        },
        {
            "gate_id": "GATE-05",
            "name": "Chống bán vượt tồn khả dụng (bao gồm tranh chấp đồng thời)",
            "erpnext_native_result": "FAIL",
            "after_configuration_result": "FAIL",
            "additional_work": "Khóa hàng bi quan trên tồn khả dụng (`tabBin` `FOR UPDATE`) trước khi submit SO và trước khi xuất kho thủ công (`Stock Entry Material Issue`), bắt buộc chặn submit SO khi `available_to_reserve < qty`.",
            "remaining_risks": "Trong 20 vòng tranh chấp đồng thời (`POC-TK-06`): 20/20 vòng cả 2 SO vẫn submit (`docstatus=1`) và 20/20 vòng xảy ra mất đồng bộ `tabBin` (lost-update `reserved_stock=0` dù có 1 SRE). Trong 20 vòng đa nguồn SO vs Material Issue (`POC-IT-05`): 20/20 vòng cả SO (kèm SRE=1) lẫn Material Issue (-1) cùng commit và 20/20 vòng `Bin.actual_qty=1` bị lệch so với `Stock Ledger Entry=0` (`issue_blocked_by_sre=0/20`). `allow_negative_stock=0` chỉ chặn lúc xuất kho, không chặn lúc chốt `Sales Order`.",
            "evidence_ids": ["POC-TK-03", "POC-TK-05", "POC-TK-06", "POC-TK-10", "POC-IT-05"],
        },
        {
            "gate_id": "GATE-06",
            "name": "Sửa, hủy đơn nhất quán",
            "erpnext_native_result": "PARTIAL",
            "after_configuration_result": "PARTIAL",
            "additional_work": "Tùy chỉnh `allow_on_submit` (hoặc trường riêng) cho địa chỉ/SĐT giao hàng; xây dịch vụ điều phối khi gọi `update_child_qty_rate` để tự hủy/tạo lại SRE và tính lại giá/KM/COD; quản lý ánh xạ mã đơn khi phải `Cancel & Amend` (vì ERPNext đổi tên thành `<SO>-1`).",
            "remaining_risks": "Gọi `update_child_qty_rate` chuẩn không cập nhật SRE (gây lệch `qty` đơn vs `reserved_stock`), và không cho sửa `coupon_code`/chiết khấu/địa chỉ link sau Submit.",
            "evidence_ids": ["POC-DH-02", "POC-DH-03", "POC-DH-04", "POC-DH-05", "POC-DH-06", "POC-TK-09"],
        },
        {
            "gate_id": "GATE-07",
            "name": "Tính nhất quán giao dịch (SO + Giữ hàng + Voucher + Xuất/Trả)",
            "erpnext_native_result": "FAIL",
            "after_configuration_result": "FAIL",
            "additional_work": "Bắt buộc đóng gói bước kiểm tra giá + khóa tồn + giữ đủ 100% SRE + tiêu hao voucher (tổng & mỗi khách) + submit SO trong MỘT giao dịch nguyên tử (custom Frappe endpoint trong custom app hoặc dịch vụ điều phối với cơ chế bù trừ chặt chẽ).",
            "remaining_risks": "Trong `POC-IT-04`, khi 1 SKU hết hàng và voucher hợp lệ, ERPNext vẫn submit SO, tiêu hao voucher (`used` tăng 0->1) và giữ dở dang SKU còn lại mà không rollback; ngoài ra 2 hệ thống CSKH PostgreSQL và ERPNext MariaDB không chia sẻ 2PC transaction.",
            "evidence_ids": ["POC-TK-07", "POC-IT-04", "POC-IT-05"],
        },
        {
            "gate_id": "GATE-08",
            "name": "Timeout, retry và chống trùng lặp giao dịch",
            "erpnext_native_result": "PARTIAL",
            "after_configuration_result": "PARTIAL",
            "additional_work": "Thêm Custom Field `custom_idempotency_key` (`unique=1`) trên Sales Order / Delivery Note / Stock Entry, cài đặt luồng lookup-before-create + reconciliation job đối soát sau timeout phía CSKH (vì Frappe REST không có `Idempotency-Key` header).",
            "remaining_risks": "Trong `POC-IT-02`, cả Create và Submit đều đã commit `200 OK` trong ERPNext dù client nhận `ReadTimeout`. Trong `POC-IT-03`, `SalesOrder.validate_po()` chỉ chặn trùng `po_no` tuần tự cho cùng một `Customer` (HTTP 417) nhưng vẫn cho phép trùng khác khách (HTTP 200), không có DB `UNIQUE` index và không áp dụng cho Delivery Note / Stock Entry.",
            "evidence_ids": ["POC-IT-02", "POC-IT-03", "POC-VC-01", "POC-DH-08"],
        },
    ]

    result_counts = dict(Counter(s["test_result"] for s in scenarios))
    class_counts = dict(Counter(s["capability_classification"] for s in scenarios))
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_scenarios": len(scenarios),
        "test_result_counts": {
            k: result_counts.get(k, 0) for k in ("PASS", "PARTIAL", "FAIL", "BLOCKED", "NOT_TESTED")
        },
        "capability_classification_counts": {
            k: class_counts.get(k, 0)
            for k in ("NATIVE", "CONFIGURATION", "CUSTOMIZATION", "CUSTOM_DEVELOPMENT", "NOT_APPLICABLE", "UNVERIFIED")
        },
    }

    merged = {
        "meta": {
            "document_id": "SA-01.7",
            "title": "ERPNext Technical Capability Proof of Concept Results",
            "erpnext_version": env_info["seed_summary"]["erpnext_version"],
            "frappe_version": env_info["seed_summary"]["frappe_version"],
            "sandbox_only_disclaimer": "Kết quả mang mức SANDBOX_VERIFIED trên stack cô lập erpnext-kiemthu (127.0.0.1:8081, site poc.kiemthu.local), KHÔNG đồng nghĩa đã nghiệm thu production và KHÔNG lựa chọn kiến trúc TO-BE.",
        },
        "environment": env_info,
        "summary": summary,
        "gates": gates,
        "scenarios": scenarios,
    }
    out_path = POC_DIR / "SA-01.7_ERPNext_PoC_Results.json"
    out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[OK] Merged {len(scenarios)} scenarios & {len(gates)} gates -> {out_path}")
    print("Test Result Counts:", summary["test_result_counts"])
    print("Capability Counts:", summary["capability_classification_counts"])
    return merged


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", default="")
    parser.add_argument("--merge-only", action="store_true")
    args = parser.parse_args()
    if not args.merge_only:
        if not args.tokens:
            raise SystemExit("Thiếu --tokens khi không dùng --merge-only")
        for script in ("suite_d1_d2.py", "suite_d3.py", "suite_d4_d5_d6.py", "suite_d7_and_gates.py"):
            _run_suite(script, args.tokens)
    merge_results()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

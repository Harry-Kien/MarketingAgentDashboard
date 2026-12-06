# Kế hoạch Triển khai KN-05.2 theo Phương án `B1-Lean` (`IP-01..IP-04`)

- **Ngày lập:** `2026-12-06` | **Trạng thái:** `PROPOSED_FOR_EXECUTION` (sẵn sàng lập trình ngay sau khi chủ dự án duyệt; chưa chỉnh sửa file Excel checklist).
- **Nguồn yêu cầu:** `RB-KN05.2-001 v2.0_DRAFT` (`OWNER_APPROVED_PENDING_SOURCE_VERIFICATION` — `OI-05` tệp đề cương chi tiết KLTN vẫn `SOURCE_NOT_AVAILABLE`, không cản trở lập kế hoạch kỹ thuật).
- **Tệp dữ liệu đồng bộ:** `Implementation_Work_Packages_B1-Lean.json` (đủ 22 Work Package hoạt động, bảng đối chiếu 37 WP `SA-03.5`, truy vết 113/113 Must và dữ liệu cập nhật Checklist `IP-04`).

## 1. Tóm tắt Quyết định Triển khai `B1-Lean`

- **Nguyên tắc lõi:** CSKH đa kênh + AI Agent là sản phẩm chính khóa luận; ERPNext là hệ thống hỗ trợ nhằm giảm khối lượng phát triển; **chính thức kết thúc giai đoạn nghiên cứu/PoC/Gate 0 tổng thể**.
- **Ranh giới kỹ thuật `B1-Lean` (không đánh đổi tính đúng đắn nghiệp vụ):**
  1. **Tái sử dụng trực tiếp 2.592 dòng `gate0_commerce`** nâng cấp thành Thin Custom App `cskh_commerce` (cài đặt bằng script idempotent thay vì build Docker Frappe custom) cho **7 nhóm thao tác cần nguyên tử MariaDB**: `quote`, `confirm`, `amend` (3 nhánh), `cancel`, `deliver`, `return`, `stock_entry`/`stocktake+Stock Hold`/`hold_release` + `Policy CRUD` & `lookup_idempotency`.
  2. **Ưu tiên ERPNext Native REST API & cấu hình chuẩn** cho toàn bộ thao tác đọc (`Item`, `Item Group`, `Item Price`, `Bin`, `SLE`, `SRE`, `SO`, `DN`, `Customer`) và CRUD ít tranh chấp (`Item` mô tả, `Item Group`, `File` ảnh, Custom Fields tư vấn `SP-10`).
  3. **Bảo vệ cứng tính đồng thời trên đường ghi REST (`Mục 1`):** Mọi thao tác ghi qua ERPNext Native REST ảnh hưởng đến **trạng thái kinh doanh (`Item.disabled`, `SP-07`) hoặc giá bán (`Item Price`, `GC-02/03`)** bắt buộc đi qua API Role có phân quyền RBAC và kích hoạt **hook khóa dùng chung (`guards.py` + `locks.py`)** trong `cskh_commerce` để bảo toàn bất biến cạnh tranh `GATE0-08` và `OPS-01`.
  4. **Tận dụng tối đa CSKH hiện có:** Dùng lại `outbox_jobs` (vá `D-02`, bỏ bảng `domain_outbox` riêng), nâng cấp trực tiếp `05-don-kho.js`/`05b-kho.js`/`erpnext.py`/`tools.py`/`KN-05.1` shipping, áp dụng môi trường demo sạch (`TB-M06`) và bảo toàn **100% 113 `Must`, 4 `KM` Must, 70 `BR-*`, 6 `Won't CODE_ENFORCED_BLOCK` + `KB-17`, `WP-CD-01/02`, `D-02/03/04/07` và `WP-EV-01`**.

## 2. Danh mục 22 Work Package `B1-Lean` sau Hiệu chỉnh (`IP-01`)

Đối chiếu toàn bộ **37 Work Package** áp dụng cho B1 trong `SA-03.5` (`27` bắt buộc + `10` tùy chọn): **5 `KEEP`**, **1 `REUSE`**, **12 `MODIFY`**, **8 `MERGE`** (tinh gọn còn 22 WP hoạt động), **1 `REMOVE`** (`WP-CM-03` hấp thụ vào `WP-CM-01a` & `WP-PE-07a` — 0 mất yêu cầu), **0 `SPLIT`**, **0 `NEW`**, và **10 `DEFER_OPTIONAL`** (`Should/Could/OPTIONAL_KB_EXTRA` giữ nguyên ngoài phạm vi `AD-03`). Độ phủ yêu cầu xác minh tự động: **113/113 `Must`**, **6/6 `Won't CODE_ENFORCED_BLOCK` + `KB-17`**, **4/4 lỗi gốc `D-02/03/04/07`**, **9/9 điều kiện `PG0-01..09`** và **13/13 `E2E-01..13`**.

| WP ID | Hành động `IP-01` | Tên Work Package | Mốc / Đợt | Phụ thuộc | `O / M / P` (giờ) | `Expected` | Impl / Test / Eval | Trạng thái thực tế |
|---|---|---|---|---|---|---:|---|---|
| **WP-PE-01** | `MODIFY` | Khởi tạo Thin Custom App cskh_commerce, Script cài đặt Idempotent & Khóa ERPNext Desk (OPS-01, PG0-01) | `M1` / Wave 1 | Không | `8 / 12 / 18` | **12.3h** | `7.3 / 5.0 / 0.0` | PROTOTYPE_READY_FOR_PROMOTION |
| **WP-CM-01b** | `KEEP` | Vá 2 lỗi gốc an toàn: PDPL xóa nguyên tử ho_so_khach (D-03), GHTK Timeout (D-04) & Phạm vi contacts.py | `M1` / Wave 1 | Không | `8 / 12 / 18` | **12.3h** | `7.3 / 5.0 / 0.0` | OPEN_NOT_FIXED_YET |
| **WP-PE-02** | `REUSE` | Schema cskh_commerce, Custom Fields Tư vấn Sản phẩm (SP-10), Property Setter precision=6 (TD-01) & Sổ cái Voucher | `M1` / Wave 1 | WP-PE-01 | `7 / 10 / 15` | **10.3h** | `6.8 / 3.5 / 0.0` | PROTOTYPE_READY_FOR_PROMOTION |
| **WP-CM-02** | `KEEP` | Mở rộng RBAC Fail-Closed (quyen.py), Ủy quyền AI 3 cấp (uy_quyen.py) & Guardrail Chặn hứa giảm giá / 6 Won't + KB-17 | `M1` / Wave 1 | Không | `11 / 16 / 24` | **16.5h** | `10.0 / 6.5 / 0.0` | PARTIAL_BASE_EXISTS |
| **WP-PE-04** | `MERGE` | Promote Lõi Kho, Giữ hàng, Bàn giao, Nhập hoàn & Kiểm kê Stock Hold từ gate0_commerce | `M2` / Wave 1 | WP-PE-02 | `9 / 13 / 19` | **13.3h** | `6.8 / 6.5 / 0.0` | PROTOTYPE_VERIFIED_SCOPED |
| **WP-PE-03** | `MERGE` | Promote Promotion Engine, Voucher Usage & RPC Xác nhận/Sửa/Hủy Đơn nguyên tử từ gate0_commerce (PG0-06) | `M2` / Wave 1 | WP-PE-02, WP-PE-04 | `12 / 17 / 25` | **17.5h** | `9.5 / 8.0 / 0.0` | PROTOTYPE_VERIFIED_SCOPED |
| **WP-PE-06** | `MODIFY` | ERPNext Adapter v2 (agent/erp/erpnext.py & cong.py): Native REST cho Đọc/CRUD đơn giản + Client Thin RPC | `M2` / Wave 1 | WP-PE-04, WP-PE-03 | `14 / 20 / 29` | **20.5h** | `14.0 / 6.5 / 0.0` | PARTIAL_READ_ONLY |
| **WP-CM-07** | `MODIFY` | Dashboard & API — Quản trị Sản phẩm, Danh mục, Ảnh, Tư vấn, Giá bán & Khuyến mãi/Voucher (Must gọn) | `M3` / Wave 1 | WP-CM-02, WP-PE-06 | `18 / 25 / 36` | **25.7h** | `19.2 / 6.5 / 0.0` | MISSING_UI_AND_WRITE_API |
| **WP-CM-09** | `MODIFY` | Adapter Đồng bộ Hồ sơ Tư vấn Sản phẩm -> RAG (SP-10/15/18, RB-F03/F04) dùng chung Pipeline Tri thức | `M3` / Wave 1 | WP-PE-06, WP-CM-07 | `9 / 13 / 20` | **13.5h** | `8.5 / 5.0 / 0.0` | MISSING_AUTO_INDEXER |
| **WP-PE-07a** | `MODIFY` | Business Services Đơn hàng, Quote Token (TI-F04), Durable Command (commerce_commands) & Đối soát (D-07, PG0-04/07) | `M4` / Wave 1 | WP-PE-06, WP-CM-02 | `18 / 26 / 38` | **26.7h** | `17.7 / 9.0 / 0.0` | PROTOTYPE_SCOPED_HARNESS_ONLY |
| **WP-CM-08** | `MODIFY` | Dashboard CSKH — Kho 3 chỉ số + Kiểm kê Stock Hold (FM-08) & Đơn hàng 8 trục + Sửa/Hủy/Duyệt (FM-09) | `M4` / Wave 1 | WP-PE-07a, WP-CM-07 | `16 / 22 / 32` | **22.7h** | `16.7 / 6.0 / 0.0` | PARTIAL_LEGACY_PG_UI |
| **WP-B-01** | `MODIFY` | Cắt bỏ đường ghi Kho PostgreSQL cũ (INV-20), Gỡ catalog.json Runtime & Kiểm chứng Single SoR | `M4` / Wave 1 | WP-PE-07a, WP-CM-08 | `7 / 10 / 15` | **10.3h** | `5.3 / 5.0 / 0.0` | NOT_STARTED |
| **WP-CM-04** | `MERGE` | Customer 360 (KH-06/07), contact_erp_links 1:N, AI Memory UI (KH-26) & Merge/Unmerge kiểm soát Voucher (PG0-03) | `M5` / Wave 1 | WP-CM-01b, WP-CM-02, WP-PE-03, WP-PE-06 | `15 / 22 / 32` | **22.5h** | `15.0 / 7.5 / 0.0` | PARTIAL_75_PERCENT_EXISTS |
| **WP-CM-05** | `MODIFY` | Vận chuyển shipments 1:N, Hủy vận đơn tách Hủy đơn (sửa BUG-17-04), Tính phí/Tra cứu, FM-11 & Live GHN/GHTK (PG0-05) | `M5` / Wave 1 | WP-CM-01b, WP-CM-02, WP-PE-07a | `18 / 26 / 38` | **26.7h** | `17.7 / 9.0 / 0.0` | PARTIAL_65_PERCENT_EXISTS |
| **WP-CM-10** | `MODIFY` | Refactor & Mở rộng AI Business Tools (tools.py) gắn Business Services, 3 cấp Ủy quyền, KH-25 (OI-04b) & Contract AI Trace | `M5` / Wave 1 | WP-CM-02, WP-CM-09, WP-PE-07a, WP-CM-04, WP-CM-05 | `16 / 23 / 34` | **23.7h** | `15.7 / 8.0 / 0.0` | PARTIAL_LEGACY_TOOLS |
| **WP-CD-01** | `KEEP` | Kiểm soát Thời hạn Hiệu lực (effective_from/to, superseded_at) & Phạm vi Truy xuất (audience_scope) theo KD-05 | `M6` / Wave 2 | WP-CM-02, WP-CM-09 | `7 / 10 / 16` | **10.5h** | `6.5 / 4.0 / 0.0` | PARTIAL_PUBLISHED_GATE_ONLY |
| **WP-CM-06** | `MODIFY` | Quản lý Đổi trả RMA (FM-10: DH-15/16/17, VC-22/23, TK-10) — Đúng phạm vi Must (RB-F05) | `M6` / Wave 2 | WP-PE-04, WP-CM-02, WP-CM-05, WP-CM-10 | `12 / 17 / 25` | **17.5h** | `11.5 / 6.0 / 0.0` | MISSING_RMA_MODULE |
| **WP-CM-01a** | `MODIFY` | Hardening Outbox (D-02: tách HTTP ngoài DB TX, Lease/Fencing Token, SKIP LOCKED) & Kiểm thử Multi-Worker (PG0-02) | `M6` / Wave 2 | WP-PE-07a | `10 / 15 / 23` | **15.5h** | `9.5 / 6.0 / 0.0` | OPEN_NOT_FIXED_YET |
| **WP-CD-02** | `KEEP` | Kiểm thử Bảo mật Tự động: Cô lập Dữ liệu/Memory (6 ca OI-04b), KD-05/06/07 & Chống Indirect Prompt Injection (PG0-09) | `M6` / Wave 2 | WP-CD-01, WP-CM-01b, WP-CM-02, WP-CM-10 | `8 / 12 / 18` | **12.3h** | `3.3 / 9.0 / 0.0` | NOT_STARTED |
| **WP-PE-08** | `MODIFY` | Script Migration Idempotent (5 chế độ), Môi trường Demo sạch (TB-M06) & Diễn tập Backup/Restore (PG0-08) | `M6` / Wave 2 | WP-B-01, WP-CM-04, WP-CM-05, WP-CM-06 | `9 / 13 / 20` | **13.5h** | `6.5 / 7.0 / 0.0` | NOT_STARTED |
| **WP-B-02** | `MERGE` | Nghiệm thu Toàn trình E2E-01..13, Hồi quy Test Suite, Playwright UI & Benchmark NFR (QR-11/12/14/15/16) | `M6` / Wave 2 | WP-CM-01a, WP-CD-02, WP-PE-08 | `16 / 22 / 32` | **22.7h** | `4.0 / 18.7 / 0.0` | NOT_STARTED |
| **WP-EV-01** | `KEEP` | Thực nghiệm Khóa luận Đối chứng E1 / E2 / E3 (KD-08) & Ablation 6 Lớp Lưới Bảo vệ (CH1–CH3) | `M6` / Wave 2 | WP-CM-10, WP-CD-02, WP-PE-08 | `10 / 15 / 23` | **15.5h** | `0.0 / 0.0 / 15.5` | PARTIAL_HARNESS_NO_RUNS |

### Đối chiếu các WP `SA-03.5` được gộp, loại bỏ hoặc giữ tùy chọn
| Mã `SA-03.5` | PERT cũ | Hành động | Ánh xạ mới | Lý do tinh gọn (0 mất yêu cầu) |
|---|---:|---|---|---|
| `WP-PE-04a` | 23.0h | `MERGE` | WP-PE-04 | Gộp với WP-PE-04b vì locks.py (390L) và toàn bộ RPC kho/kiểm kê/Stock Hold đã có sẵn & PASS Gate 0. |
| `WP-PE-04b` | 15.7h | `MERGE` | WP-PE-04 | Gộp vào WP-PE-04 vì deliver_order_atomic và return_goods_atomic đã có sẵn & PASS GATE0-04/05. |
| `WP-PE-03` | 31.3h | `MERGE` | WP-PE-03 | Gộp với WP-PE-05 vì confirm/amend/cancel và pricing.py đã chạy thống nhất trong gate0_commerce (PASS GATE0-01/02/03). |
| `WP-PE-05` | 25.0h | `MERGE` | WP-PE-03 | Gộp vào WP-PE-03; giữ trọn Promotion Engine, Voucher Usage, Policy CRUD RPC và fuzz test PG0-06. |
| `WP-PE-07b` | 18.7h | `MERGE` | WP-CM-04 & WP-CM-09 | Tách gọn: ánh xạ C360 <-> ERP Customer 1:N gộp vào WP-CM-04; ERP Item drift poller gộp vào WP-CM-09 (0 mất yêu cầu). |
| `WP-B-02` | 16.7h | `MERGE` | WP-B-02 | Gộp WP-CM-11a vào WP-B-02 để chạy một đợt nghiệm thu E2E-01..13 + hồi quy + Playwright + NFR OI-04c. |
| `WP-CM-03` | 22.8h | `REMOVE` | WP-CM-01a & WP-PE-07a | Bỏ xây mới hệ thống domain_outbox thứ hai theo RB-F05 §14.4 & TB-T02: tin nhắn/sự kiện dùng outbox_jobs (WP-CM-01a), lệnh thương mại dùng commerce_commands (WP-PE-07a). 0 mất yêu cầu. |
| `WP-CM-04` | 26.7h | `MERGE` | WP-CM-04 | Gộp ánh xạ contact_erp_links 1:N từ WP-PE-07b; tái sử dụng ~75% C360 hiện có + bổ sung PG0-03 merge voucher check. |
| `WP-CM-11a` | 18.7h | `MERGE` | WP-B-02 | Gộp vào WP-B-02 để chạy thống nhất cập nhật test hồi quy, 13 E2E, Playwright và NFR OI-04c. |
| `WP-CM-12` | 24.7h | `DEFER_OPTIONAL` | BACKLOG_SHOULD | Phạm vi Should (SP-06/11/13/19, GC-04/15) — chưa chọn triển khai. |
| `WP-CM-13` | 26.7h | `DEFER_OPTIONAL` | BACKLOG_SHOULD | Phạm vi Should (GC-20/21, DH-13/14/18/20/27) — chưa chọn triển khai. |
| `WP-CM-14` | 24.7h | `DEFER_OPTIONAL` | BACKLOG_SHOULD | Phạm vi Should (TK-05/14..17/20/22, VC-18/32) — chưa chọn triển khai. |
| `WP-CM-15` | 23.0h | `DEFER_OPTIONAL` | BACKLOG_SHOULD | Phạm vi Should (KH-05/15/16/21/22/23/29) — chưa chọn triển khai. |
| `WP-PE-09` | 25.0h | `DEFER_OPTIONAL` | BACKLOG_SHOULD | Phạm vi Should phía ERPNext (lô/HSD FEFO, Excel import) — chưa chọn triển khai. |
| `WP-CM-16` | 31.0h | `DEFER_OPTIONAL` | BACKLOG_COULD | Phạm vi Could — chưa chọn triển khai. |
| `WP-PE-10` | 22.7h | `DEFER_OPTIONAL` | BACKLOG_COULD | Phạm vi Could phía ERPNext — chưa chọn triển khai. |
| `WP-KB-01R` | 21.0h | `DEFER_OPTIONAL` | OPTIONAL_KB_EXTRA (#1) | Chốt giữ ngoài AD-03 theo OI-02 (ưu tiên mở rộng 1); năng lực nền Product-to-RAG đã bảo toàn tại WP-CM-09. |
| `WP-KB-02R` | 10.3h | `DEFER_OPTIONAL` | OPTIONAL_KB_EXTRA (#2) | Chốt giữ ngoài AD-03 theo OI-02 (ưu tiên mở rộng 2). |
| `WP-KB-03` | 12.7h | `DEFER_OPTIONAL` | OPTIONAL_KB_EXTRA (#3) | Chốt giữ ngoài AD-03 theo OI-02 (ưu tiên mở rộng 3). |

## 3. Thứ tự Triển khai theo Lát cắt Dọc & Biểu đồ Phụ thuộc (`IP-02`)

Không chờ làm xong toàn bộ Backend mới làm Dashboard và AI Tools: kế hoạch tổ chức theo **6 mốc nghiệm thu dọc (`M1..M6`)** để có luồng End-to-End chạy thật ngay từ giữa Đợt 1, đồng thời xử lý các lỗi gốc (`D-03`, `D-04`, `D-07`, `D-02`) ngay trước hoặc cùng luồng phụ thuộc.

```mermaid
flowchart LR
  M1A["WP-PE-01 (cskh_commerce + Desk Lock)"] --> M1B["WP-PE-02 (Schema + SP-10 + precision=6)"]
  M1B --> M2A["WP-PE-04 (Inventory/StockHold RPC)"] --> M2B["WP-PE-03 (Promo/Voucher/Order RPC)"]
  M2B --> M2C["WP-PE-06 (Adapter v2: REST + RPC)"]
  M1C["WP-CM-02 (RBAC + 3-level AI + 6 Wont Blocks)"] --> M3A["WP-CM-07 (UI SP/Giá/KM)"]
  M2C --> M3A --> M3B["WP-CM-09 (Đồng bộ SP sang RAG)"] --> CD1["WP-CD-01 (KD-05)"]
  M2C --> M4A["WP-PE-07a (Quote + Durable Cmd + D-07)"] --> M4B["WP-CM-08 (UI Kho 3 chỉ số + Đơn 8 trục)"] --> M4C["WP-B-01 (Cắt PG ton_kho)"]
  M1D["WP-CM-01b (Vá D-03 & D-04)"] --> M5A["WP-CM-04 (C360 + PG0-03)"]
  M1D --> M5B["WP-CM-05 (Shipping 1:N + BUG-17-04)"]
  M4A --> M5B --> M6A["WP-CM-06 (RMA Must)"]
  M5A --> M5C["WP-CM-10 (AI Tools + OI-04b)"]
  M5B --> M5C
  M4A --> M6B["WP-CM-01a (Vá D-02 Outbox Multi-Worker)"]
  CD1 --> CD2["WP-CD-02 (Security & OI-04b Suite)"]
  M5C --> CD2
  M4C --> M6C["WP-PE-08 (Demo sạch + Restore Drill)"] --> M6D["WP-B-02 (13 E2E + Playwright + NFR)"]
  CD2 --> M6D
  M6B --> M6D
  M6C --> EV["WP-EV-01 (Thực nghiệm E1/E2/E3)"]
  CD2 --> EV
```

## 4. Các Mốc Nghiệm thu Độc lập (`M1..M6`)

| Mốc | Khung thời gian | Đợt | Work Packages | Cổng nghiệm thu (Exit Gate) |
|---|---|---|---|---|
| **M1** — Nền tảng Thin App cskh_commerce, Khóa Desk & Chốt an toàn (D-03, D-04, RBAC/Won't) | `06/12/2026 – 10/12/2026` | Wave 1 | WP-PE-01, WP-CM-01b, WP-PE-02, WP-CM-02 | cskh_commerce cài đặt idempotent, chặn ghi Desk/REST ngoài role, khóa cạnh tranh Item/Item Price, vá xong D-03/D-04, test bảo mật 6 Won't + KB-17 + guardrail BR-GC-06 PASS. |
| **M2** — Lõi Giao dịch Nguyên tử (Kho/SRE/Stock Hold + Promotion/Voucher + SO RPC) & Adapter v2 | `10/12/2026 – 14/12/2026` | Wave 1 | WP-PE-04, WP-PE-03, WP-PE-06 | Toàn bộ 7 RPC nguyên tử + Policy CRUD + fuzz test >= 100 ca 0đ drift (PG0-06) + ERPNext Adapter v2 (Native REST + Thin RPC, 0 fallback catalog.json) PASS. |
| **M3** — Lát cắt dọc 1: Quản trị Sản phẩm, Giá, Khuyến mãi & Tự động đồng bộ Product-to-RAG (E2E-01) | `14/12/2026 – 17/12/2026` | Wave 1 | WP-CM-07, WP-CM-09 | Nghiệm thu độc lập luồng SP mới/cập nhật -> đặt giá -> tạo KM/Voucher -> tự lập chỉ mục RAG tách giá/tồn (RB-F03/F04) trên Dashboard CSKH. |
| **M4** — Lát cắt dọc 2: Kho 3 chỉ số, Quote Token, Đơn hàng nguyên tử, Đối soát & Cắt ghi PG Kho (E2E-02, 03, 04, 07, 10, 11) | `15/12/2026 – 21/12/2026` | Wave 1 | WP-PE-07a, WP-CM-08, WP-B-01 | Nghiệm thu độc lập trọn luồng Báo giá -> Xác nhận/Duyệt -> Sửa/Đổi voucher/Hủy -> Kiểm kê Stock Hold -> Đối soát timeout; 0 ghi PG ton_kho (INV-20). |
| **M5** — Lát cắt dọc 3: Customer 360 (PG0-03), Vận chuyển 1:N (PG0-05) & Toàn bộ AI Business Tools (E2E-05, 06, 12, 13) | `19/12/2026 – 26/12/2026 (Mốc kết thúc học phần)` | Wave 1 | WP-CM-04, WP-CM-05, WP-CM-10 | Demo hoàn chỉnh E2E thương mại + CSKH + AI 3 cấp ủy quyền (TC-17-007 PASS) + KH-25 xuyên kênh + shipments 1:N (BUG-17-04 đã gỡ) đúng mốc 26/12/2026. |
| **M6** — Đổi trả RMA, Hardening D-02, Bảo mật KD-05/06/07, Migration Demo, E2E/NFR & Thực nghiệm E1/E2/E3 | `27/12/2026 – 05/01/2027 (06/01 – 11/01: Đóng băng mã, Báo cáo & Bảo vệ)` | Wave 2 | WP-CD-01, WP-CM-06, WP-CM-01a, WP-CD-02, WP-PE-08, WP-B-02, WP-EV-01 | 13/13 E2E PASS, 9/9 PG0-01..09 đóng, 4/4 D-02/03/04/07 đã vá, NFR QR-11..16 đã đo, thực nghiệm E1/E2/E3 + 6-layer ablation hoàn tất cho Chương 5 khóa luận. |

## 5. Tổng hợp Remaining Effort Tính lại Từ Dưới Lên (`IP-03`)

> **Minh bạch tính toán:** Không lấy lại con số ước lượng sơ bộ `270–330h` của báo cáo tối ưu trước. Toàn bộ số liệu dưới đây là **tổng cộng chính xác từ 22 Work Package** (không tính trùng lợi ích tái sử dụng Gate 0, không khấu trừ gộp thêm phần công việc của thành viên còn lại).

| Hạng mục Effort | Optimistic (`O`) | Most Likely (`M`) | Pessimistic (`P`) | PERT `Expected` | Ghi chú phân tách |
|---|---:|---:|---:|---:|---|
| **1. Triển khai KN-05.2 (code, refactor, DB, Thin App, UI, AI Tools)** | — | — | — | **218.8h** | Chiếm `57.3%` tổng kỹ thuật (15 WP Đợt 1 + 7 WP Đợt 2). |
| **2. Kiểm thử & Hardening (unit, integration, concurrency, security, Playwright, PG0, NFR)** | — | — | — | **147.7h** | Chiếm `38.7%` tổng kỹ thuật; bảo vệ toàn bộ 20 bất biến & `PG0-01..09`. |
| **3. Thực nghiệm khóa luận (`WP-EV-01`: E1/E2/E3 + 6-layer ablation)** | `10h` | `15h` | `23h` | **15.5h** | Chiếm `4.1%` tổng kỹ thuật; gọi LLM API thật cần duyệt chi phí trước. |
| **TỔNG KỸ THUẬT `AD-03` (`B1-Lean`, 22 WP)** | **`258h`** | **`371h`** | **`550h`** | **`382.0h`** | **Giảm `231.4h` (`-37.7%`) so với `613.4h` gốc của `SA-03.5`.** |
| — *Trong đó Đợt 1 (`06/12 – 26/12`, 15 WP)* | `186h` | `267h` | `393h` | **`274.5h`** | Toàn bộ lõi thương mại E2E, C360, Shipping 1:N & AI Business Tools. |
| — *Trong đó Đợt 2 (`27/12 – 05/01`, 7 WP)* | `72h` | `104h` | `157h` | **`107.5h`** | `WP-CD-01/02`, RMA Must, `D-02`, Migration demo, `E2E-01..13`, NFR & `E1/E2/E3`. |
| **4. Viết báo cáo khóa luận & chuẩn bị bảo vệ (TÁCH RIÊNG)** | — | — | — | **`60 – 90h`** | Viết song song Chương 3–6, đồ thị thực nghiệm & slide bảo vệ (`06/12 – 11/01`). |
| **5. Chưa xác định do phụ thuộc ngoài (TÁCH RIÊNG)** | — | — | — | **`15 – 35h`** | Đồng bộ `INT-01..03`, tài khoản live GHN/GHTK, duyệt chạy LLM API, test `QR-14` người thật. |

## 6. Đánh giá Rủi ro Tiến độ (`26/12/2026` & `11/01/2027`) và Kiểm soát

- **Cảnh báo trung thực về quỹ thời gian:** Từ `06/12/2026` đến `26/12/2026` còn **20 ngày** (năng lực hữu dụng ước tính cho 1 lập trình viên khi vừa viết báo cáo song song chỉ khoảng **`120 – 160h`**) và đến `11/01/2027` còn **36 ngày** (**`200 – 260h`** kỹ thuật + **`60 – 90h`** viết báo cáo). Trong khi đó tổng PERT kỹ thuật `B1-Lean` là **`382.0h`** (`O = 258h`; riêng Đợt 1 là **`274.5h`**, `O = 186h`).
- **Kết luận rủi ro:** Khối lượng toàn bộ 22 WP **vượt quá năng lực lập trình thủ công của 1 người**, nhưng **nằm trong vùng khả thi ở mức `O = 258h`** nếu áp dụng đồng thời 3 biện pháp quản trị (không tự ý cắt yêu cầu Must):
  1. **Tăng tốc triển khai có kiểm soát bằng AI coding assistant + tái sử dụng tối đa mã Gate 0 & UI sẵn có** (mục tiêu bám sát cận Optimistic `O` của từng WP, vẫn chạy đủ kiểm thử tự động `pytest`/Playwright).
  2. **Đệm phân đợt mềm tại mốc `26/12/2026`:** Nếu đến `22/12` tốc độ thực tế cho thấy Đợt 1 bị quá tải, có thể trượt `WP-CM-04` (phần sổ nhiều địa chỉ/merge voucher `PG0-03`) hoặc một phần UI ít ảnh hưởng demo sang đầu Đợt 2 (`27–29/12`) để bảo vệ cứng mốc `M5` demo được luồng **Tư vấn -> Báo giá -> Đặt/Sửa/Hủy đơn -> Tạo vận đơn -> AI 3 cấp ủy quyền** vào `26/12/2026` — và vẫn hoàn tất đủ 100% 113 `Must` trước `05/01/2027`.
  3. **Bảo vệ cứng quỹ thời gian viết báo cáo & chạy thực nghiệm (`WP-EV-01`):** Tuyệt đối không để lỗi UI hay bug biên kéo dài quá `05/01/2027`; dành trọn `06/01 – 11/01/2027` cho đóng băng mã, tổng hợp số liệu thực nghiệm Chương 5 và diễn tập bảo vệ.

## 7. Các Điểm Phụ thuộc & Hợp đồng Tích hợp với Công việc Thành viên Còn lại

> Không đánh giá tiến độ, không tự thiết kế lại schema và không phân công công việc cho thành viên còn lại; chỉ chốt 3 điểm giao tiếp bắt buộc để không triển khai trùng Knowledge Pipeline, AI Trace hay Tin nhắn tự động:

| Mã | Điểm tích hợp | WP phía KN-05.2 | Yêu cầu hợp đồng cần thống nhất trước khi code |
|---|---|---|---|
| **INT-01** | Cải tiến nguồn tri thức, lưu trữ tài liệu & Knowledge Pipeline dùng chung | WP-CM-09, WP-CD-01, WP-CD-02 | Chốt hợp đồng dùng chung 1 cặp bảng documents/document_versions/chunks (pgvector) mà không xây Knowledge Pipeline thứ hai và không tự thiết kế lại schema của đầu mối nguồn tri thức/lưu trữ. KN-05.2 chỉ đăng ký producer source_type='erpnext_product_advisory' (kèm source_version, content_hash) và điểm phụ thuộc bộ lọc hiệu lực/phạm vi KD-05 (effective_from/to, superseded_at, audience_scope). Dữ liệu thương mại sống (giá/tồn/KM/đơn) tuyệt đối không đọc từ kho tài liệu. |
| **INT-02** | AI Trace, Grounding & Confidence Score thống nhất (messages.dau_vet_ai) | WP-CM-10, WP-EV-01 | Chốt hợp đồng payload JSON trên messages.dau_vet_ai (agent/core/dau_vet_ai.py) mà không xây AI Trace thứ hai hay thay đổi cách chấm Grounding/Confidence Score. KN-05.2 cung cấp đầy đủ đầu ra có cấu trúc của 4 nguồn căn cứ: (a) RAG chunks đã lọc KD-05, (b) Business Tools inputs/outputs sống, (c) kết quả giao dịch thương mại (command_id, so_name, sync_status), và (d) quyết định ủy quyền 3 cấp + 6 lớp lưới bảo vệ. |
| **INT-03** | Tách biệt Tin nhắn tự động vs Thông báo nghiệp vụ giao dịch bắt buộc | WP-CM-01a, WP-PE-07a, WP-CM-05 | Chốt ranh giới rõ ràng, không triển khai trùng Tin nhắn tự động: các thông báo giao dịch bắt buộc của KN-05.2 (DH-29 kết quả đơn, VC-29 mã vận đơn, VC-30 mốc giao hàng) đi trực tiếp qua outbox_jobs idempotent theo sự kiện giao dịch xác thực (kèm chốt BR-CROSS-06 và kiểm tra cửa sổ kênh) — độc lập, không bị tắt nhầm hoặc gửi trùng với kịch bản Tin nhắn tự động hội thoại. |

## 8. Work Package Đề xuất Triển khai Đầu tiên & Dữ liệu Cập nhật Checklist (`IP-04`)

### 8.1. Work Package đề xuất bắt đầu ngay đầu tiên
- **Ưu tiên #1 (đường găng chính): `WP-PE-01`** (*Khởi tạo Thin Custom App `cskh_commerce`, Script cài đặt Idempotent & Khóa ERPNext Desk*, `Expected = 12.3h`, `O = 8h`, **0 dependency**). Lý do: trực tiếp mở khóa toàn bộ chuỗi `WP-PE-02 -> WP-PE-04 -> WP-PE-03 -> WP-PE-06 -> mọi lát cắt dọc`, tái sử dụng ngay mã `gate0_commerce` đã PASS Gate 0 nên có thể hoàn tất và kiểm chứng trong 1,5–2 ngày đầu tiên.
- **Có thể chạy xen kẽ/song song ngay (0 dependency):** **`WP-CM-01b`** (`12.3h`, vá khẩn cấp `D-03` & `D-04`) và **`WP-CM-02`** (`16.5h`, RBAC + khung 3 cấp ủy quyền + guardrail giảm giá & 6 `Won't`).

### 8.2. Đề xuất cấu trúc cập nhật vào Checklist công việc (`IP-04` — chưa chỉnh sửa file Excel gốc)
Dữ liệu đầy đủ 9 trường chuẩn hóa (`WP ID`, `Tên công việc`, `Phạm vi`, `Mức ưu tiên`, `Dependency`, `Trạng thái`, `Remaining Effort`, `Kết quả nghiệm thu`, `Mốc triển khai đề xuất`) và **chưa phân công cho thành viên còn lại** được đồng bộ tại `checklist_update_proposal_ip04` trong `Implementation_Work_Packages_B1-Lean.json` để chủ dự án duyệt trước khi cập nhật `Check list công việc (7).xlsx`:

| WP ID | Tên công việc | Phạm vi | Ưu tiên | Dependency | Trạng thái | Remaining Effort | Mốc đề xuất | Kết quả nghiệm thu rút gọn |
|---|---|---|---|---|---|---|---|---|
| **WP-PE-01** | Khởi tạo Thin Custom App cskh_commerce, Script cài đặt Idempotent & Khóa ERPNext Desk (OPS-01, PG0-01) | AD-03 Minimum (Must) \| 1. Nền tảng tích hợp ERPNext & Thin Custom App | P0 - Critical Path (Đề xuất làm đầu tiên) | Không | Đã có nền / Prototype (Chờ triển khai production) | 12.3h (O=8, M=12, P=18) | M1 — Wave 1 (06/12 - 26/12) (mục tiêu 07/12/2026) | Script cài đặt chạy lại 2 lần idempotent; 100% vector ghi ngoài RPC/API Role bị chặn (PG0-01); sửa... |
| **WP-CM-01b** | Vá 2 lỗi gốc an toàn: PDPL xóa nguyên tử ho_so_khach (D-03), GHTK Timeout (D-04) & Phạm vi contacts.py | AD-03 Minimum (Must + Defect Fix) \| 1. Nền tảng tích hợp ERPNext & Thin Custom App | P0 - Critical Safety | Không | Chưa bắt đầu (Chờ duyệt kế hoạch) | 12.3h (O=8, M=12, P=18) | M1 — Wave 1 (06/12 - 26/12) (mục tiêu 08/12/2026) | Sau lệnh xóa PDPL: SELECT COUNT(*) FROM ho_so_khach WHERE contact_id = X trả về 0; GHTK timeout không... |
| **WP-PE-02** | Schema cskh_commerce, Custom Fields Tư vấn Sản phẩm (SP-10), Property Setter precision=6 (TD-01) & Sổ cái Voucher | AD-03 Minimum (Must) \| 1. Nền tảng tích hợp ERPNext & Thin Custom App | P0 - Critical Path | WP-PE-01 | Đã có nền / Prototype (Chờ triển khai production) | 10.3h (O=7, M=10, P=15) | M1 — Wave 1 (06/12 - 26/12) (mục tiêu 09/12/2026) | Chạy bootstrap 2 lần không lỗi; Property Setter precision=6 chỉ gắn cục bộ lên 5 trường đơn giá SOI/DNI... |
| **WP-CM-02** | Mở rộng RBAC Fail-Closed (quyen.py), Ủy quyền AI 3 cấp (uy_quyen.py) & Guardrail Chặn hứa giảm giá / 6 Won't + KB-17 | AD-03 Minimum (Must + Security Blocks) \| 1. Nền tảng tích hợp ERPNext & Thin Custom App | P0 - Critical Security | Không | Đã có nền / Prototype (Chờ triển khai production) | 16.5h (O=11, M=16, P=24) | M1 — Wave 1 (06/12 - 26/12) (mục tiêu 10/12/2026) | 100% route mới khai báo Depends(can_quyen(...)); test bảo mật 6 Won't + KB-17 PASS; test chặn AI hứa miệng... |
| **WP-PE-04** | Promote Lõi Kho, Giữ hàng, Bàn giao, Nhập hoàn & Kiểm kê Stock Hold từ gate0_commerce | AD-03 Minimum (Must) \| 3. Tồn kho và giữ hàng | P0 - Critical Path | WP-PE-02 | Đã có nền / Prototype (Chờ triển khai production) | 13.3h (O=9, M=13, P=19) | M2 — Wave 1 (06/12 - 26/12) (mục tiêu 11/12/2026) | Tất cả bất biến INV-04, INV-09, INV-10, INV-11, INV-13, INV-14 PASS trên app cskh_commerce chính thức (0... |
| **WP-PE-03** | Promote Promotion Engine, Voucher Usage & RPC Xác nhận/Sửa/Hủy Đơn nguyên tử từ gate0_commerce (PG0-06) | AD-03 Minimum (Must + 4 KM Must) \| 4. Đơn hàng và giao dịch thương mại | P0 - Critical Path | WP-PE-02, WP-PE-04 | Đã có nền / Prototype (Chờ triển khai production) | 17.5h (O=12, M=17, P=25) | M2 — Wave 1 (06/12 - 26/12) (mục tiêu 13/12/2026) | 100% bất biến INV-01, INV-04, INV-05, INV-06, INV-07, INV-13 PASS; fuzz test >= 100 tổ hợp đạt 0đ lệch... |
| **WP-PE-06** | ERPNext Adapter v2 (agent/erp/erpnext.py & cong.py): Native REST cho Đọc/CRUD đơn giản + Client Thin RPC | AD-03 Minimum (Must) \| 1. Nền tảng tích hợp ERPNext & Thin Custom App | P0 - Critical Path | WP-PE-04, WP-PE-03 | Đã có nền / Prototype (Chờ triển khai production) | 20.5h (O=14, M=20, P=29) | M2 — Wave 1 (06/12 - 26/12) (mục tiêu 14/12/2026) | Đọc danh sách sản phẩm không bỏ sót SKU thiếu Bin/giá; lỗi ERPNext trả lỗi fail-closed (0 fallback... |
| **WP-CM-07** | Dashboard & API — Quản trị Sản phẩm, Danh mục, Ảnh, Tư vấn, Giá bán & Khuyến mãi/Voucher (Must gọn) | AD-03 Minimum (Must) \| 2. Sản phẩm, giá bán và khuyến mãi | P0 - Vertical Slice 1 | WP-CM-02, WP-PE-06 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 25.7h (O=18, M=25, P=36) | M3 — Wave 1 (06/12 - 26/12) (mục tiêu 16/12/2026) | Tạo/sửa/ngừng bán/mở bán SP (không bị chặn bởi lỗi RAG), tải ảnh, nhập hồ sơ tư vấn, đặt giá nguyên VND... |
| **WP-CM-09** | Adapter Đồng bộ Hồ sơ Tư vấn Sản phẩm -> RAG (SP-10/15/18, RB-F03/F04) dùng chung Pipeline Tri thức | AD-03 Minimum (Must) \| 2. Sản phẩm, giá bán và khuyến mãi | P1 - Vertical Slice 1 | WP-PE-06, WP-CM-07 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 13.5h (O=9, M=13, P=20) | M3 — Wave 1 (06/12 - 26/12) (mục tiêu 17/12/2026) | Tạo/sửa hồ sơ tư vấn SP tự lập chỉ mục vào RAG mà không chứa giá/tồn; đổi giá/tồn = 0 re-embed; sự kiện cũ... |
| **WP-PE-07a** | Business Services Đơn hàng, Quote Token (TI-F04), Durable Command (commerce_commands) & Đối soát (D-07, PG0-04/07) | AD-03 Minimum (Must + Defect D-07) \| 4. Đơn hàng và giao dịch thương mại | P0 - Critical Path | WP-PE-06, WP-CM-02 | Đã có nền / Prototype (Chờ triển khai production) | 26.7h (O=18, M=26, P=38) | M4 — Wave 1 (06/12 - 26/12) (mục tiêu 18/12/2026) | Báo giá & cho_duyet giữ 0 hàng/0 voucher; duyệt đơn kiểm tra sống giá/KM/tồn; AI boolean trần bị từ chối... |
| **WP-CM-08** | Dashboard CSKH — Kho 3 chỉ số + Kiểm kê Stock Hold (FM-08) & Đơn hàng 8 trục + Sửa/Hủy/Duyệt (FM-09) | AD-03 Minimum (Must) \| 3. Tồn kho và giữ hàng | P0 - Vertical Slice 2 | WP-PE-07a, WP-CM-07 | Đã có nền / Prototype (Chờ triển khai production) | 22.7h (O=16, M=22, P=32) | M4 — Wave 1 (06/12 - 26/12) (mục tiêu 20/12/2026) | Nhân viên thao tác đủ nhập kho, kiểm kê thiếu bật Stock Hold, tạo/duyệt/sửa/đổi voucher/hủy đơn và ghi... |
| **WP-B-01** | Cắt bỏ đường ghi Kho PostgreSQL cũ (INV-20), Gỡ catalog.json Runtime & Kiểm chứng Single SoR | AD-03 Minimum (Must) \| 3. Tồn kho và giữ hàng | P0 - Critical Invariant | WP-PE-07a, WP-CM-08 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 10.3h (O=7, M=10, P=15) | M4 — Wave 1 (06/12 - 26/12) (mục tiêu 21/12/2026) | Chạy trọn chuỗi tạo/duyệt/sửa/hủy/bàn giao/hoàn hàng trên kiemthu ghi nhận 0 thay đổi dòng ở bảng ton_kho &... |
| **WP-CM-04** | Customer 360 (KH-06/07), contact_erp_links 1:N, AI Memory UI (KH-26) & Merge/Unmerge kiểm soát Voucher (PG0-03) | AD-03 Minimum (Must) \| 5. Customer 360 và vận chuyển | P1 - Vertical Slice 3 | WP-CM-01b, WP-CM-02, WP-PE-03, WP-PE-06 | Đã có nền / Prototype (Chờ triển khai production) | 22.5h (O=15, M=22, P=32) | M5 — Wave 1 (06/12 - 26/12) (mục tiêu 22/12/2026) | CRUD trường cơ bản & nhiều địa chỉ hoạt động, tối đa 1 địa chỉ mặc định; nhân viên sửa/xóa được từng mẩu AI... |
| **WP-CM-05** | Vận chuyển shipments 1:N, Hủy vận đơn tách Hủy đơn (sửa BUG-17-04), Tính phí/Tra cứu, FM-11 & Live GHN/GHTK (PG0-05) | AD-03 Minimum (Must) \| 5. Customer 360 và vận chuyển | P0 - Vertical Slice 3 | WP-CM-01b, WP-CM-02, WP-PE-07a | Đã có nền / Prototype (Chờ triển khai production) | 26.7h (O=18, M=26, P=38) | M5 — Wave 1 (06/12 - 26/12) (mục tiêu 24/12/2026) | Tạo/hủy vận đơn giữ nguyên tồn kho/SRE/voucher (INV-08); hủy vận đơn cũ cho tạo vận đơn thay thế; webhook... |
| **WP-CM-10** | Refactor & Mở rộng AI Business Tools (tools.py) gắn Business Services, 3 cấp Ủy quyền, KH-25 (OI-04b) & Contract AI Trace | AD-03 Minimum (Must) \| 7. Dashboard và AI Business Tools | P0 - Core Thesis Value | WP-CM-02, WP-CM-09, WP-PE-07a, WP-CM-04, WP-CM-05 | Đã có nền / Prototype (Chờ triển khai production) | 23.7h (O=16, M=23, P=34) | M5 — Wave 1 (06/12 - 26/12) (mục tiêu 26/12/2026) | AI thực hiện đầy đủ tư vấn + báo giá + đặt/sửa/hủy đơn + tạo/hủy vận đơn (theo 3 cấp ủy quyền & OPEN-08/09)... |
| **WP-CD-01** | Kiểm soát Thời hạn Hiệu lực (effective_from/to, superseded_at) & Phạm vi Truy xuất (audience_scope) theo KD-05 | AD-03 Minimum (Confirmed Design) \| 2. Sản phẩm, giá bán và khuyến mãi | P1 - Confirmed Design Work | WP-CM-02, WP-CM-09 | Đã có nền / Prototype (Chờ triển khai production) | 10.5h (O=7, M=10, P=16) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 28/12/2026) | Tài liệu internal_only không bao giờ xuất hiện trong truy vấn khách; tài liệu chưa tới effective_from, quá... |
| **WP-CM-06** | Quản lý Đổi trả RMA (FM-10: DH-15/16/17, VC-22/23, TK-10) — Đúng phạm vi Must (RB-F05) | AD-03 Minimum (Must) \| 6. Đổi trả và hậu mãi | P1 - Post-Sale Must | WP-PE-04, WP-CM-02, WP-CM-05, WP-CM-10 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 17.5h (O=12, M=17, P=25) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 29/12/2026) | Tạo -> duyệt -> kiểm hàng -> nhập hoàn tách kho WH_MAIN/WH_DAMAGED hoạt động; hàng hỏng không bao giờ cộng... |
| **WP-CM-01a** | Hardening Outbox (D-02: tách HTTP ngoài DB TX, Lease/Fencing Token, SKIP LOCKED) & Kiểm thử Multi-Worker (PG0-02) | AD-03 Minimum (Must + Defect D-02) \| 8. Tích hợp, kiểm thử, migration và thực nghiệm khóa luận | P1 - Production Hardening | WP-PE-07a | Chưa bắt đầu (Chờ duyệt kế hoạch) | 15.5h (O=10, M=15, P=23) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 30/12/2026) | 2 worker song song claim cùng batch không gửi trùng bất kỳ tin nhắn nào; stale worker sau hết lease bị chặn... |
| **WP-CD-02** | Kiểm thử Bảo mật Tự động: Cô lập Dữ liệu/Memory (6 ca OI-04b), KD-05/06/07 & Chống Indirect Prompt Injection (PG0-09) | AD-03 Minimum (Confirmed Design) \| 8. Tích hợp, kiểm thử, migration và thực nghiệm khóa luận | P1 - Confirmed Design Work | WP-CD-01, WP-CM-01b, WP-CM-02, WP-CM-10 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 12.3h (O=8, M=12, P=18) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 31/12/2026) | 100% các ca internal_only, hết hiệu lực, 0 re-embed đổi giá/tồn, 6 ca OI-04b, PDPL 0 dòng ho_so_khach và... |
| **WP-PE-08** | Script Migration Idempotent (5 chế độ), Môi trường Demo sạch (TB-M06) & Diễn tập Backup/Restore (PG0-08) | AD-03 Minimum (Must) \| 8. Tích hợp, kiểm thử, migration và thực nghiệm khóa luận | P1 - Cutover Readiness | WP-B-01, WP-CM-04, WP-CM-05, WP-CM-06 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 13.5h (O=9, M=13, P=20) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 02/01/2027) | Chạy apply 2 lần liên tiếp tạo 0 bản ghi trùng; verify xác nhận bảo toàn mã đơn/C360 ID/vận đơn/bảng cũ và... |
| **WP-B-02** | Nghiệm thu Toàn trình E2E-01..13, Hồi quy Test Suite, Playwright UI & Benchmark NFR (QR-11/12/14/15/16) | AD-03 Minimum (Must + NFR Verification) \| 8. Tích hợp, kiểm thử, migration và thực nghiệm khóa luận | P0 - Final Acceptance Gate | WP-CM-01a, WP-CD-02, WP-PE-08 | Chưa bắt đầu (Chờ duyệt kế hoạch) | 22.7h (O=16, M=22, P=32) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 04/01/2027) | 13/13 E2E PASS; toàn bộ pytest hồi quy + ruff/mypy sạch; Playwright 0 lỗi console/vỡ bố cục; mọi điều kiện... |
| **WP-EV-01** | Thực nghiệm Khóa luận Đối chứng E1 / E2 / E3 (KD-08) & Ablation 6 Lớp Lưới Bảo vệ (CH1–CH3) | AD-03 Minimum (Thesis Evaluation) \| 8. Tích hợp, kiểm thử, migration và thực nghiệm khóa luận | P0 - Core Thesis Deliverable | WP-CM-10, WP-CD-02, WP-PE-08 | Đã có nền / Prototype (Chờ triển khai production) | 15.5h (O=10, M=15, P=23) | M6 — Wave 2 (27/12 - 05/01) (mục tiêu 05/01/2027) | Chế độ --kho PASS trên CI 0 tốn phí; thực nghiệm thật giữ cố định cùng mô hình/dataset/guardrails giữa... |

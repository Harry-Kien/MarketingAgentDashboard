# RB-KN05.2-001 — Final Baseline Review Summary (Post RB-F01..06 & OI-01..05)

- **Kết luận phê duyệt:** **`OWNER_APPROVED_PENDING_SOURCE_VERIFICATION`** (Ngày: `2026-12-05` | Phê duyệt chính sách & phạm vi: `Project Owner`). Giữ tên tệp `RB-KN05.2-001_Business_Requirements_Baseline_v2.0_DRAFT.md` (chưa chuyển `APPROVED` hoàn toàn theo Mục 20 vì thiếu tệp đề cương chi tiết KLTN trong workspace).
- **Tài liệu chính:** `RB-KN05.2-001_Business_Requirements_Baseline_v2.0_DRAFT.md`, `RB-KN05.2-001_Traceability_and_Change_Register.json`, `design-decisions/ADR-KN05.2-001_Approved.md`, `design-decisions/TO-BE_Design_KN05.2_Approved.md`.

## 1. Thống kê yêu cầu cuối cùng (0 renumber, 0 nâng MoSCoW, 0 cộng trùng)
- **KN-05.2 (161 mã):** **113 Must | 29 Should | 10 Could | 9 Won't** (`SP:20, GC:23, TK:23, DH:29, KH:33, VC:33`). AS-IS trong 113 Must (`erpnext`): **29 SATISFIED, 38 PARTIAL, 26 MISSING, 20 CONFLICT**.
- **Phân tách 9 `Won't`:** `3 NOT_IMPLEMENTED` (`SP-14, DH-21, KH-18`) + `6 CODE_ENFORCED_BLOCK` (`SP-20, GC-23, TK-23, DH-28, KH-30, VC-33` — chỉ rõ cấm `AI Agent`, nhân viên có quyền vẫn thao tác). `KB-17` thuộc KB review (không tính là Won't thứ 10).
- **Phân loại phụ (không cộng vào 161):** **10 `KM-01..10`** (`4M/2S/3C/1W`), **70 `BR-*`**, **17 `KB-01..17`** (`4 EXISTING, 2 CONFIRMED_DESIGN, 10 OPTIONAL_EXTENSION, 1 OUT_OF_SCOPE`).
- **Release 1 Disposition (`RB-R1-002 v1.1` — đủ 251 dòng):** `107 RETAIN | 29 EXTEND | 77 MODIFY | 29 SUPERSEDE | 3 DEFERRED | 1 CLOSED | 5 REFERENCE_ONLY`. **29 FR tính lại:** **8 RETAIN, 6 EXTEND, 10 MODIFY, 5 SUPERSEDE** (0 xung đột tồn đọng).

## 2. Trạng thái 16 Change Requests (`OI-01`)
- **16/16 CR (`CR-KN05.2-01..11, 12a..12e`):** **`APPROVED`** (`Project Owner`, `2026-12-05`); tách bạch hoàn toàn với trạng thái triển khai & nghiệm thu production (`NOT_ACCEPTED_PRODUCTION`). Bảo toàn giới hạn: `CR-10` không nâng `DH-18/20/27` thành Must; `CR-11` không nâng `GC-20/21` thành Must.
- **`CR-001`:** Đóng chính thức `CLOSED_SUPERSEDED` (Native Inbox, loại Chatwoot/ZaloCRM; bảo toàn lịch sử). **`CR-002`:** Tiếp tục hoãn `DEFERRED_OUT_OF_CURRENT_SCOPE` (`AC-23.5`, `DEC-MVP-40`). Video/Social giữ trong phạm vi loại trừ.

## 3. Kết quả xử lý 6 nhóm hiệu chỉnh `RB-F01..06`
- **`RB-F01` (Gate 0 evidence):** Gỡ **6 mapping sai** (`DH-13, DH-15, VC-09, TK-01, DH-03, GC-20`), hiệu chỉnh & tách phạm vi **26 requirement có assertion Gate 0** (`15 PROTOTYPE_VERIFIED_SCOPED`, `10 PROTOTYPE_PARTIAL_SUPPORT`, `1 MOCK_INTEGRATION_VERIFIED [VC-12]`; sửa đúng `TK-06->09/06B`, `TK-07->01/02/04/06B`, `TK-08->03`, `TK-09->04`, bổ sung `GC-14/TK-12/...`). Gate 0 giữ `CONDITIONAL GO`.
- **`RB-F02` (Xung đột R1):** Cập nhật mục tiêu đầy đủ cho `QR-02`, chuyển `FR-09/FR-23/FR-24` sang `MODIFY`, tính lại 29 FR (`8/6/10/5`) và loại bỏ 100% quy tắc R1 trái TO-BE còn active.
- **`RB-F03` (Tách 4 trạng thái SP/RAG):** Tách `Business / Commercial / Advisory / Index Readiness` trên `SP-07/10/15/16/18`; mở bán & bán hàng không bị chặn bởi lỗi embedding; vô hiệu hóa qua `source_version + content_hash + watermark + fail-closed`.
- **`RB-F04` (KB bắt buộc vs tùy chọn):** Giữ 3 gói `WP-KB-01R/02R/03` ngoài Must nhưng bảo toàn đủ 10 năng lực KB bắt buộc (gồm theo dõi trạng thái & retry tối thiểu Product-to-RAG trong `WP-CM-09`).
- **`RB-F05` (AC, Actor & TI invariants):** Tách lọc thương hiệu `SP-02` khỏi CRUD `SP-13 (Should)`; tách `DH-17 (Must)` khỏi UI `DH-18/20 (Should)`; chỉ rõ actor bị cấm ở 6 `Won't` + `KB-17`; ghi rõ hợp đồng logic (`outbox_jobs`, tên quyền/bảng/RPC); phủ đủ 18 bất biến `TI-F01..06`.
- **`RB-F06` (Release 1 Disposition):** Hoàn thiện đầy đủ `release1_source_disposition` cho cả **251/251 dòng** `requirements_source_register.csv`.

## 4. Kết quả xử lý `OI-01..05` & Phạm vi triển khai cuối cùng (`AD-03`)
- **`OI-01..04c` (`RESOLVED_APPROVED`):** 16 CR `APPROVED`; 3 gói `OPTIONAL_KB_EXTRA` (`WP-KB-01R` #1, `WP-KB-02R` #2, `WP-KB-03` #3) giữ ngoài `AD-03`; Handover thông thường không tạo trùng `cong_viec` (`CR-12d`); Manual không tự Resolve vì idle + lịch tuần/ngày lễ + SLA `80%` cấu hình được (`CR-12e`, khớp mã `0062`/`giai_quyet.py`); `CR-002` hoãn; `KH-25` chốt truy cập xuyên kênh & không tự Handover kênh chưa liên kết; `QR-11/12/14/15/16` ghi nhận `TARGET_APPROVED` (chưa `MEASURED_PASS`).
- **`OI-05` (`PARTIALLY_COMPLETED`):** Đã tạo `ADR-KN05.2-001_Approved.md` và `TO-BE_Design_KN05.2_Approved.md` (22 quyết định TB); đã kiểm tra PDF root 201p vs CSV 204p. **Nguồn chưa xác minh:** `EC401.R11_23520807_23520102_Đề cương chi tiết KLTN (1).pdf` = **`SOURCE_NOT_AVAILABLE`** trong workspace (không tự đánh dấu `MATCH`).
- **Phạm vi `AD-03`:** Minimum = R1 hiệu lực + 113 Must + 4 KM Must + `WP-CD-01/02` + `D-02/03/04/07` (`OPEN_NOT_FIXED_YET`) + `E1/E2/E3` + 20 bất biến + 9 `PG0-01..09` + Migration/Cutover + Regression/NFR/UAT. Optional = `29 Should, 10 Could, KM-05..09, WP-KB-01R/02R/03` (chưa chọn).

## 5. Điều kiện triển khai còn lại, Validation & Khuyến nghị
- **Điều kiện còn lại trong Implementation:** Hoàn tất 9 nhóm `PG0-01..09`, vá 4 lỗi gốc `D-02/03/04/07`, chạy thực nghiệm `E1/E2/E3` và benchmark `QR-11/12/14/15/16` (theo Test Plan, không bịa số liệu).
- **Validation tĩnh:** Kiểm tra bằng bộ validator 36 mục (xem báo cáo chạy thực tế kèm theo) + `git diff --check` sạch.
- **Khuyến nghị cuối cùng:** **`OWNER_APPROVED — PENDING_SOURCE_VERIFICATION`** — Toàn bộ nội dung nghiệp vụ, 16 CR, 6 nhóm hiệu chỉnh `RB-F01..06` và kiến trúc `ADR/TO-BE` đã hoàn tất, nhất quán và sẵn sàng bước sang **Implementation Planning** ngay khi chủ dự án cung cấp tệp đề cương chi tiết KLTN để đóng bước đối chiếu cuối cùng (`OI-05`) và nâng tệp Baseline sang `RB-KN05.2-001_Business_Requirements_Baseline_v2.0.md` (`APPROVED`).

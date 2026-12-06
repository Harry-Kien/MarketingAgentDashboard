# Hướng Dẫn Phối Hợp Phát Triển & Hợp Đồng Tích Hợp (`INT-01..INT-03`) — B1-Lean

> [!IMPORTANT]
> Tài liệu này quy định nhánh nền chung, ranh giới module giữa hai thành viên, quy tắc cấp số migration và **danh sách yêu cầu hợp đồng tích hợp (`INT-01`, `INT-02`, `INT-03`) cần thống nhất**.
> Lưu ý: các trường metadata tại `INT-01` là **yêu cầu hợp đồng nghiệp vụ/kỹ thuật cần hai bên thống nhất**, **chưa phải schema vật lý đã phê duyệt**; luồng `KN-05.2` không tự ý viết migration hoặc sửa pipeline Kho tri thức thay thành viên phụ trách `BA-AI-01/02`.

---

## 1. Nhánh nền phát triển chung

- **Nhánh nền chuẩn:** `develop/kn052-b1-lean` (khởi tạo từ nhánh tích hợp chọn lọc đã hoàn tất kiểm thử hồi quy, chứa đầy đủ 8 WP `M1`–`M3` của `KN-05.2` + các bản vá tương thích Nhóm A).
- **Nguyên tắc phân nhánh:**
  - Không phát triển tiếp trực tiếp trên đầu `origin/main` (`6f7a251`) vì `origin/main` đang chứa migration `0070`/`0071` trùng số và các luồng vượt phạm vi `B1-Lean`.
  - Mọi hạng mục mới phải tách nhánh tính năng ngắn hạn từ `develop/kn052-b1-lean`:
    - Luồng thương mại `KN-05.2`: `feat/wp-pe-07a-order-services`, `feat/wp-cm-08-kho-don-ui`, `feat/wp-cm-04-c360`...
    - Luồng AI & Tri thức (`BA-AI-*`): `feat/ba-ai-01-nguon-tri-thuc`, `feat/ba-ai-02-rag-tai-lieu`, `feat/ba-ai-05-ai-trace`, `feat/ba-ai-06-tin-nhan-tu-dong`...

---

## 2. Phân định phạm vi trách nhiệm giữa hai thành viên

| Thành viên / Nhánh công việc | Hạng mục phụ trách | Vùng mã nguồn sở hữu chính | Vùng không tự ý chỉnh sửa chéo |
|---|---|---|---|
| **Thành viên phụ trách AI & Kho tri thức** | - `BA-AI-01`: Nguồn tri thức & đồng bộ Google.<br/>- `BA-AI-02`: Quản lý tài liệu gốc & dữ liệu RAG.<br/>- `BA-AI-05`: AI Trace, Grounding & Confidence.<br/>- `BA-AI-06`: Tin nhắn tự động. | `agent/api/tri_thuc_api.py`, `agent/core/rag.py`, `agent/core/dau_vet_ai.py` *(phối hợp hợp đồng `INT-02`)*, module tin nhắn tự động & các màn Dashboard cấu hình tri thức / tin tự động riêng. | `erpnext_app/cskh_commerce/*`, `agent/erp/*`, `agent/shipping/*`, `agent/core/kiem_soat_giao_dich.py`, `agent/api/san_pham_gia_km.py`, `agent/api/don_kho.py`, `agent/api/contacts.py`, `dashboard/src/05*.js`, `dashboard/src/29*.js`, `dashboard/src/30*.js`. |
| **Thành viên phụ trách Thương mại & Vận hành (`KN-05.2`)** | - ERPNext & Custom App `cskh_commerce`.<br/>- Sản phẩm, giá bán, khuyến mãi (`WP-CM-07`).<br/>- Đơn hàng, kho, vận chuyển, đổi trả (`WP-PE-07a`, `WP-CM-08`, `WP-B-01`, `WP-CM-05`, `WP-CM-06`).<br/>- Customer 360 (`WP-CM-04`).<br/>- Business Services, AI Business Tools & Kiểm soát giao dịch AI (`WP-CM-02`, `WP-CM-10`). | `erpnext_app/cskh_commerce/*`, `agent/erp/*`, `agent/shipping/*`, `agent/core/kiem_soat_giao_dich.py`, `agent/core/thao_tac_don.py`, `agent/core/tools.py`, `agent/api/san_pham_gia_km.py`, `agent/api/don_kho.py`, `agent/api/contacts.py`, `dashboard/src/05*.js`, `29*.js`, `30*.js`. | Không tự tạo migration bảng Kho tri thức hoặc viết lại bộ lưu trữ/đồng bộ tài liệu của `BA-AI-01/02` (`WP-CM-09` đang tạm hoãn cho tới khi chốt xong `INT-01`). |

---

## 3. Quy tắc cấp số Migration & Quy trình Pull Request

1. **Chuỗi migration `0001..0073` đã khóa cứng:** Tuyệt đối không đổi tên, đổi số, xóa hoặc sửa nội dung bất kỳ tệp nào từ `0001` đến `0073` (luôn giữ định dạng dòng `LF` để không lệch checksum `schema_migrations`).
2. **Cấp phát tuần tự từ `0074` trở đi:**
   - Trước khi tạo tệp SQL mới trong `agent/migrations/versions/`, thành viên phải đăng ký số kế tiếp từ **`0074+`** với chủ dự án để khóa số, tránh hai nhánh cùng tạo `0074_*.sql`.
   - Nếu máy cá nhân của thành viên từng chạy thử `0070_sua_don_khong_tu_dong.sql` hoặc `0071_ai_tao_viec.sql` từ `origin/main`, cần dựng lại CSDL kiểm thử sạch từ `develop/kn052-b1-lean` (`python -m scripts.dung_csdl_kiem_thu`) trước khi chạy pytest.
3. **Quy tắc đóng gói & PR:**
   - Chỉ sửa tệp nguồn trong `dashboard/src/*.js`, **không sửa tay `dashboard/app.js`**; trước khi mở PR chạy `python -m scripts.dong_goi_dashboard` và `python -m scripts.dong_goi_dashboard --kiem`.
   - Không chạy format tự động toàn tệp lên `dashboard/app.css` hoặc các module dùng chung ngoài phạm vi PR.
   - Mọi route mới dưới `/api` hoặc `/tich-hop` bắt buộc dùng `Depends(can_quyen("..."))` và mọi phép kiểm quyền nội bộ trong `agent/api/*.py` bắt buộc đi qua `xac_thuc.duoc_phep(...)` (được canh bởi `tests/test_kiem_quyen_qua_duoc_phep.py`).

---

## 4. Ba Hợp Đồng Tích Hợp Cần Thống Nhất (`INT-01`, `INT-02`, `INT-03`)

### `INT-01` — Hợp đồng Kho tri thức RAG, Metadata tài liệu & Thứ tự ưu tiên nguồn (`BA-AI-01/02` ↔ `WP-CM-09` / `WP-CD-01`)
*(Danh sách yêu cầu hợp đồng cần hai bên thống nhất trước khi mở lại `WP-CM-09` và `WP-CD-01`; chưa phải thiết kế bảng vật lý đã phê duyệt)*:
1. **Phân định nguồn sự thật (`KD-01`):**
   - ERPNext (`nguon_thuong_mai="erpnext"`) là nguồn sự thật duy nhất cho **giá bán, tồn kho khả dụng, chương trình khuyến mãi/voucher và trạng thái đơn hàng**.
   - Kho tri thức RAG chỉ lưu **tri thức tư vấn sản phẩm** (`SP-10`: loại da phù hợp, thành phần chính, công dụng, hướng dẫn sử dụng, lưu ý an toàn) và chính sách chung; không nhúng giá bán/số lượng tồn kho động làm nguồn báo giá.
2. **Yêu cầu metadata ở cấp bản ghi tài liệu và/hoặc chunk để phục vụ truy xuất an toàn:**
   - **Định danh SKU liên kết (`sku` / danh sách `item_codes` ở cấp bản ghi và chunk):** cho phép truy xuất chính xác tri thức của đúng SKU đang tư vấn, đồng thời hỗ trợ thu hồi/ẩn ngay tri thức của SKU ngừng kinh doanh (`SP-15`/`SP-18`).
   - **Metadata nguồn (`source_type`, `source_ref` / `external_id`):** phân biệt rõ tài liệu nhập tay, tài liệu đồng bộ Google (`BA-AI-01`) và hồ sơ tư vấn đồng bộ từ ERPNext (`WP-CM-09`) để cập nhật idempotent không ghi đè chéo.
   - **Phiên bản tài liệu (`version` / `version_id`):** truy vết chính xác câu trả lời AI dựa trên phiên bản tài liệu nào tại thời điểm trả lời.
   - **Trạng thái lập chỉ mục (`indexing_status`):** tách rõ bản nháp / đang băm vector / đã xuất bản / lỗi đồng bộ — bộ truy xuất runtime chỉ đọc các chunk đã xuất bản thành công và đồng bộ hoàn tất.
   - **Phạm vi đối tượng truy xuất (`audience` / `audience_scope` theo `KD-05`):** phân tách cứng tài liệu được phép trả lời khách hàng (`customer_public` / theo kênh) với quy trình/ghi chú chỉ dành cho nhân viên nội bộ (`internal_only`), ngăn rò rỉ tài liệu nội bộ ra hội thoại khách.
   - **Hiệu lực thời gian của tài liệu (`effective_from`, `effective_to`, `superseded_at` theo `KD-05` / `WP-CD-01`):** loại trừ tài liệu chưa tới ngày hiệu lực, đã hết hạn hoặc đã bị thay thế bởi phiên bản mới ngay tại tầng truy vấn RAG.

### `INT-02` — Hợp đồng AI Trace, Grounding & Không che giấu giao dịch (`BA-AI-05` ↔ `WP-CM-02` / `WP-CM-10`)
1. Bảo toàn đủ `6` mã lớp lưới gốc trong `agent.core.agent.LOP_LUOI` và thứ tự chạy rào chắn thương mại `kiem_soat_giao_dich` (`BR-GC-06`, `BR-CROSS-06`) ngay sau `6` lớp lưới.
2. Giữ ổn định cấu trúc phân loại căn cứ `can_cu` trong `agent/core/dau_vet_ai.py` (`ma` thuộc `{"du", "chua_du", "khong_co", "mau_thuan", "khong_can"}`).
3. Giữ nguyên quy tắc phân biệt nguồn trong `dau_vet_ai._mau_thuan()` và `_co_ket_qua_giao_dich_hop_le()`:
   - Không báo mâu thuẫn giả khi dữ liệu thương mại đến từ ERPNext sống (`nguon_thuong_mai="erpnext"`) và câu trả lời AI tuân thủ đúng giá ERPNext (không trích nhầm giá cũ từ tài liệu RAG).
   - Bắt buộc chặn chuyển người (`tin_cay_thap`) khi mâu thuẫn tri thức chưa có nguồn ERPNext phân xử hoặc khi AI trích nhầm giá cũ từ RAG trái với giá ERPNext sống.
   - Không che giấu kết quả giao dịch thương mại thật vừa thực thi trong lượt (`tao_don_hang`, `de_xuat_sua_don`, `xin_huy_don`...).

### `INT-03` — Hợp đồng Tin nhắn tự động (`BA-AI-06`) & An toàn kênh gửi
1. Mọi tin nhắn tự động thuộc `BA-AI-06` phải đi qua `OutboundService` chuẩn (tuân thủ cửa sổ nhắn tin 24h của nền tảng, khóa idempotency chống gửi lặp, loại trừ tuyệt đối tài khoản `phong_thu` và hội thoại nhóm Zalo).
2. Tôn trọng khóa điều phối lượt với AI Agent và chế độ tiếp quản của nhân viên (`mode == "human"` hoặc hội thoại đang `escalated` chờ nhân viên xử lý) để không gửi chồng tin tự động cắt ngang nhân viên hoặc lượt giao dịch đang mở.

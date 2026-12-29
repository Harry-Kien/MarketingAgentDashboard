# Kiến trúc hệ thống

> **Sơ đồ cơ sở dữ liệu trong tài liệu này được SINH RA từ
> `agent/schema.sql` và `agent/migrations/versions/*.sql`** bằng
> `python -m scripts.reporting.sinh_so_do --ghi`.
> Đừng sửa tay phần đó — sửa schema rồi sinh lại.
>
> Lý do: sơ đồ vẽ tay đúng đúng một ngày, ngày người ta vẽ nó. Repo này đã
> dính hai lần tài liệu nói ngược mã trong cùng một ngày, nên phần nào sinh
> được thì sinh.

---

## 1. Sơ đồ khối

Ranh giới quyết định hình dạng hệ thống là `ChannelAdapter`: mọi kênh vào
và ra đều đi qua nó. Đổi Zalo cá nhân sang Zalo OA là viết thêm một lớp con
— không đụng agent, RAG hay dashboard. Hệ thống chỉ làm chăm sóc khách:
dựng video và đăng bài đã gỡ khỏi mã ngày 19.11.2026.

```mermaid
flowchart TB
    subgraph kenh["Kênh native — ChannelAdapter là ranh giới"]
        zalo["Zalo cá nhân · Zalo OA"]
        cw["Facebook · Instagram · WhatsApp<br/>website chat"]
    end

    subgraph loi["Lõi agent"]
        gac["Chốt vào<br/>trần chi phí · quét injection"]
        rag[("RAG<br/>pgvector")]
        hs[("Hồ sơ khách")]
        llm["Vòng gọi model<br/>+ công cụ nghiệp vụ"]
        luoi["Sáu lớp lưới<br/>tuân thủ · thẩm quyền · hứa suông"]
    end

    subgraph ra["Đầu ra"]
        khach["Khách"]
        nguoi["Hàng đợi trực<br/>chờ-lâu-nhất-trước"]
    end

    zalo & cw --> gac
    gac --> rag & hs --> llm --> luoi
    luoi -->|đủ thẩm quyền| khach
    luoi -->|vượt khả năng| nguoi

    canh["Canh gác<br/>9 phép kiểm"] -.->|báo khi ĐỔI trạng thái| nguoi
```

---

## 2. Luồng một tin nhắn

Đường đi từ lúc khách gõ tới lúc có người nhận việc. Nhánh **ảnh không kèm
chữ** tách riêng có chủ đích: nhìn ảnh da rồi khuyên dùng gì chính là chẩn
đoán, việc mà hệ thống không có thẩm quyền.

```mermaid
sequenceDiagram
    autonumber
    actor K as Khách
    participant C as Kênh
    participant M as handle_inbound
    participant A as core.agent
    participant T as Công cụ
    participant N as Người trực

    K->>C: "da em dầu, có gì hợp không?"
    C->>M: webhook / polling
    M->>M: chống trùng · lưu tin · lưu ảnh kèm

    alt Ảnh không kèm chữ
        M->>N: chuyển người ngay
        M-->>K: câu báo (đổi theo giờ trực)
    else Có chữ
        M->>A: respond(history, hồ sơ khách)
        A->>A: quét prompt injection
        A->>A: tra RAG + nạp hồ sơ khách
        loop tối đa N vòng
            A->>T: tra_cuu_san_pham / goi_y_san_pham …
            T-->>A: số liệu thật
        end
        A->>A: 6 lớp lưới
        alt Đủ thẩm quyền
            A-->>M: câu trả lời có căn cứ
            M-->>K: tách 2-3 tin, có nhịp gõ
        else Vượt khả năng
            A-->>M: escalate + lý do
            M->>N: ghi chú nội bộ + nhãn
            M-->>K: câu CỐ ĐỊNH, không phải lời model
        end
    end
```

---

## 3. Trường hợp sử dụng

```mermaid
flowchart LR
    khach((Khách))
    nv((Nhân viên trực))
    qt((Quản trị))
    ngoai((Ứng dụng ngoài<br/>qua MCP))

    khach --- u1["Hỏi sản phẩm, giá, tồn kho"]
    khach --- u2["Hỏi chính sách"]
    khach --- u3["Đặt hàng"]
    khach --- u4["Gửi ảnh"]

    nv --- u5["Nhận hội thoại chuyển người"]
    nv --- u6["Duyệt câu trả lời (chế độ assist)"]
    nv --- u8["Nhập kho, xử lý đơn"]

    qt --- u9["Xoá dữ liệu khách (Luật BVDLCN)"]
    qt --- u10["Bật/tắt agent, đổi ngưỡng"]
    qt --- u11["Quản lý tài khoản"]

    ngoai --- u12["Tra cứu, xem số liệu"]
    ngoai --- u13["Soạn bài nháp"]
```

---

## 4. Cơ sở dữ liệu

100 bảng, chia theo phần nghiệp vụ. `schema.sql` là baseline; mọi
thay đổi mới đi qua migration có version và checksum:

| Nhóm | Bảng |
|---|---|
| **Hội thoại** | `conversations` · `messages` · `ho_so_khach` · `processed_webhooks` · `hoi_thoai_nhan` · `hoi_thoai_ghi_chu` · `tra_loi_nhanh` · `csat` · `quy_tac_tu_dong` · `quy_tac_lan_chay` · `tin_tu_dong` · `tin_tu_dong_lan_gui` |
| **Bán hàng** | `orders` · `danh_muc_nha` · `san_pham_nha` · `khuyen_mai_nha` · `ton_kho` · `kho_bien_dong` · `shipping_waybill_requests` · `shipping_events` |
| **Lệnh thương mại và đối soát** | `quote_snapshots` · `commerce_commands` · `order_items` · `order_erp_revisions` · `payment_transactions` · `voucher_reconciliation_alerts` · `inventory_commands` · `stocktake_evidences` |
| **Tri thức (RAG)** | `documents` · `document_versions` · `chunks` · `nguon_tri_thuc` |
| **Không còn dùng (video, bài đăng — gỡ 19.11.2026)** | `videos` · `video_assets` · `posts` · `post_metrics` |
| **Quyền và vai trò** | `vai_tro` · `vai_tro_quyen` · `nguoi_dung_vai_tro` |
| **Nhãn** | `nhan` · `hoi_thoai_gan_nhan` · `khach_gan_nhan` |
| **Công việc và thông báo** | `cong_viec` · `cong_viec_lich_su` · `thong_bao` |
| **Lịch ca** | `ca_truc` · `ca_nghi` |
| **Dữ liệu cá nhân** | `yeu_cau_chu_the` |
| **Hồ sơ agent và ủy quyền AI** | `agent_ho_so` · `ai_uy_quyen` · `ai_de_xuat` |
| **Vận hành** | `nguoi_dung` · `phien` · `events` · `zalo_oa_token` · `ky_nang_cai_dat` · `goi_ky_nang` · `goi_ky_nang_lich_su` · `ky_nang_lich_su` · `tich_hop_ung_dung` · `cau_hinh_agent` · `cau_hinh_bi_mat` · `mcp_may_chu` · `ket_noi_kiem_tra` · `lich_su_ket_noi` |
| **Tài khoản kênh** | `channel_accounts` · `credential_secrets` · `account_memberships` · `account_health_events` |
| **Inbox native** | `webhook_deliveries` · `webhook_nhan` · `tin_vao` · `attachments` · `media_tep` · `media_lan_don` · `outbox_jobs` · `inbox_events` · `conversation_reads` · `worker_heartbeats` |
| **Customer 360** | `contacts` · `contact_points` · `contact_tags` · `contact_notes` · `contact_consents` · `contact_merges` · `data_retention_jobs` · `contact_addresses` · `contact_erp_links` · `contact_owner_history` · `truong_khach` |
| **Routing và SLA** | `teams` · `team_members` · `routing_rules` · `routing_cursors` · `conversation_assignments` · `sla_policies` · `sla_events` · `sla_muc_tieu` · `sla_chuyen_giao` · `lich_lam_viec` |

Invariant định tuyến quan trọng nhất là `(account_id, external_id)`, không
phải `(channel, external_id)`. Hai Page có thể cùng nhìn thấy một external
ID; thiếu account scope sẽ nhập nhầm hội thoại và gửi reply ra sai Page.
Adapter gắn `account_id` từ lúc parse inbound; outbound lấy account từ bản
ghi conversation và fail closed khi account sai hoặc đã bị khóa.

```mermaid
erDiagram
    conversations {
        UUID id
        TEXT channel
        TEXT nen_tang
        TEXT external_id
        TEXT customer_name
        TEXT customer_ref
        TEXT status
        TEXT outcome
        _ con_20_cot_nua
    }
    messages {
        UUID id
        UUID conversation_id
        TEXT role
        TEXT content
        BOOLEAN delivered
        NUMERIC cost_usd
        JSONB attachments
        TEXT direction
        _ con_12_cot_nua
    }
    documents {
        UUID id
        TEXT title
        TEXT source
        INT chunk_count
        UUID account_id
        TEXT source_type
    }
    chunks {
        UUID id
        UUID document_id
        INT ord
        TEXT content
        UUID document_version_id
    }
    videos {
        UUID id
        UUID conversation_id
        TEXT title
        TEXT brief
        TEXT kind
        TEXT status
        TEXT renderer
        REAL duration_s
        _ con_4_cot_nua
    }
    video_assets {
        UUID id
        UUID video_id
        INT ord
        TEXT file_path
        INT width
        INT height
        JSONB analysis
        BOOLEAN usable
    }
    events {
        BIGSERIAL id
        TEXT kind
        TEXT actor
        UUID ref_id
        JSONB detail
    }
    processed_webhooks {
        TEXT message_key
    }
    orders {
        UUID id
        TEXT ma_don
        UUID conversation_id
        TEXT channel
        TEXT khach_ten
        TEXT khach_sdt
        TEXT khach_dia_chi
        JSONB items
        _ con_43_cot_nua
    }
    posts {
        UUID id
        UUID video_id
        TEXT tieu_de
        TEXT noi_dung
        JSONB hashtags
        JSONB kenh
        TEXT trang_thai
        TIMESTAMPTZ lich_dang
        _ con_3_cot_nua
    }
    post_metrics {
        BIGSERIAL id
        UUID post_id
        TEXT kenh
        TEXT url
        BIGINT luot_xem
        BIGINT luot_thich
        BIGINT binh_luan
        BIGINT chia_se
        _ con_2_cot_nua
    }
    ho_so_khach {
        UUID id
        TEXT customer_ref
        TEXT channel
        TEXT ten
        TEXT sdt
        JSONB ghi_nho
        TIMESTAMPTZ lan_dau
        TIMESTAMPTZ lan_cuoi
        _ con_1_cot_nua
    }
    ton_kho {
        TEXT ma
        INT so_luong
        TIMESTAMPTZ cap_nhat_luc
    }
    kho_bien_dong {
        BIGSERIAL id
        TEXT ma
        INT thay_doi
        TEXT ly_do
        TEXT ma_don
        TEXT ghi_chu
        TIMESTAMPTZ luc
        TEXT khoa_chong_trung
    }
    nguoi_dung {
        UUID id
        TEXT ten_dang_nhap
        TEXT mat_khau_bam
        TEXT ho_ten
        TEXT vai_tro
        BOOLEAN khoa
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ dang_nhap_cuoi
        _ con_11_cot_nua
    }
    vai_tro {
        UUID id
        TEXT ten
        TEXT mo_ta
        BOOLEAN he_thong
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
        BOOLEAN dang_dung
    }
    vai_tro_quyen {
        UUID vai_tro_id
        TEXT quyen
        KEY PRIMARY
    }
    nguoi_dung_vai_tro {
        UUID nguoi_dung_id
        UUID vai_tro_id
        UUID gan_boi
        TIMESTAMPTZ gan_luc
        KEY PRIMARY
    }
    phien {
        TEXT token
        UUID nguoi_dung_id
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ het_han
    }
    zalo_oa_token {
        TEXT app_id
        TEXT refresh_token
    }
    channel_accounts {
        UUID id
        TEXT channel
        TEXT display_name
        TEXT external_account_id
        TEXT status
        JSONB capabilities
        JSONB metadata
        BOOLEAN is_legacy
        _ con_6_cot_nua
    }
    credential_secrets {
        UUID account_id
        INT key_version
        BYTEA nonce
        BYTEA ciphertext
    }
    account_memberships {
        UUID account_id
        UUID user_id
        TEXT role
        KEY PRIMARY
    }
    account_health_events {
        BIGSERIAL id
        UUID account_id
        TEXT status
        TEXT code
        JSONB detail
        TIMESTAMPTZ observed_at
    }
    webhook_deliveries {
        UUID id
        UUID account_id
        TEXT dedupe_key
        TEXT raw_sha256
        BOOLEAN signature_valid
        TEXT status
        INT attempts
        JSONB metadata
        _ con_3_cot_nua
    }
    attachments {
        UUID id
        UUID message_id
        INT ordinal
        TEXT kind
        TEXT url
        TEXT original_url
        TEXT storage_key
        TEXT mime_type
        _ con_3_cot_nua
    }
    outbox_jobs {
        UUID id
        UUID account_id
        UUID conversation_id
        UUID message_id
        TEXT kind
        JSONB payload
        TEXT idempotency_key
        TEXT status
        _ con_7_cot_nua
    }
    inbox_events {
        BIGSERIAL sequence_id
        UUID account_id
        TEXT topic
        UUID ref_id
        JSONB payload
    }
    conversation_reads {
        UUID conversation_id
        UUID user_id
        TIMESTAMPTZ last_read_at
        KEY PRIMARY
    }
    worker_heartbeats {
        TEXT worker_name
        TEXT worker_id
        TIMESTAMPTZ last_seen_at
        JSONB detail
    }
    contacts {
        UUID id
        TEXT display_name
        TEXT phone
        TEXT email
        JSONB profile
        TEXT status
        UUID merged_into
        INT version
        _ con_5_cot_nua
    }
    contact_points {
        UUID id
        UUID contact_id
        UUID channel_account_id
        TEXT external_user_id
        TEXT handle
        JSONB verified_fields
        JSONB metadata
        TIMESTAMPTZ first_seen
        _ con_1_cot_nua
    }
    contact_tags {
        UUID contact_id
        TEXT tag
        UUID created_by
        KEY PRIMARY
    }
    contact_notes {
        UUID id
        UUID contact_id
        TEXT body
        TEXT visibility
        UUID created_by
        UUID updated_by
    }
    contact_consents {
        UUID id
        UUID contact_id
        UUID account_id
        TEXT purpose
        TEXT status
        TEXT source
        JSONB evidence
        UUID captured_by
        _ con_2_cot_nua
    }
    contact_merges {
        UUID id
        UUID source_contact_id
        UUID target_contact_id
        UUID actor_id
        TEXT reason
        INT expected_source_version
        INT expected_target_version
        JSONB snapshot
        _ con_5_cot_nua
    }
    data_retention_jobs {
        UUID id
        UUID contact_id
        TEXT kind
        TEXT status
        UUID requested_by
        UUID approved_by
        TEXT reason
        BOOLEAN dry_run
        _ con_7_cot_nua
    }
    teams {
        UUID id
        TEXT name
        TEXT description
        TEXT status
    }
    team_members {
        UUID team_id
        UUID user_id
        TEXT role
        JSONB skills
        INT max_active
        BOOLEAN is_available
        TIMESTAMPTZ joined_at
        KEY PRIMARY
    }
    sla_policies {
        UUID id
        UUID account_id
        TEXT priority
        INT first_response_minutes
        INT resolution_minutes
        JSONB business_hours
        BOOLEAN active
        NULLS UNIQUE
        _ con_1_cot_nua
    }
    routing_rules {
        UUID id
        UUID account_id
        UUID team_id
        TEXT priority
        JSONB required_skills
        INT weight
        BOOLEAN active
    }
    conversation_assignments {
        UUID id
        UUID conversation_id
        UUID assigned_user_id
        UUID assigned_team_id
        UUID actor_id
        TEXT source
        TEXT reason
        TIMESTAMPTZ started_at
        _ con_1_cot_nua
    }
    sla_events {
        BIGSERIAL id
        UUID conversation_id
        TEXT kind
        TIMESTAMPTZ due_at
        JSONB detail
        INT chu_ky
    }
    routing_cursors {
        UUID rule_id
        UUID last_user_id
    }
    ky_nang_cai_dat {
        TEXT ten
        BOOLEAN bat
        JSONB ban_mo_ta
        TEXT tao_boi
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
        TEXT goi
    }
    tich_hop_ung_dung {
        TEXT ten
        TEXT nhan
        TEXT dia_chi
        BOOLEAN bat
        TEXT tao_boi
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
    }
    cau_hinh_agent {
        TEXT khoa
        JSONB gia_tri
        TEXT sua_boi
        TIMESTAMPTZ sua_luc
    }
    cau_hinh_bi_mat {
        TEXT khoa
        INTEGER key_version
        BYTEA nonce
        BYTEA ciphertext
        TEXT sua_boi
        TIMESTAMPTZ sua_luc
        TIMESTAMPTZ kiem_luc
        TEXT kiem_ket_qua
    }
    goi_ky_nang {
        TEXT ten
        TEXT phien_ban
        BOOLEAN bat
        JSONB noi_dung
        TEXT tao_boi
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
    }
    goi_ky_nang_lich_su {
        BIGSERIAL id
        TEXT ten
        TEXT phien_ban
        JSONB noi_dung
        TIMESTAMPTZ thay_luc
        TEXT thay_boi
    }
    mcp_may_chu {
        TEXT ten
        TEXT nhan
        TEXT dia_chi
        BOOLEAN bat
        INTEGER key_version
        BYTEA nonce
        BYTEA ciphertext
        JSONB suc_khoe
        _ con_3_cot_nua
    }
    ky_nang_lich_su {
        BIGSERIAL id
        TEXT ten
        JSONB noi_dung
        TIMESTAMPTZ thay_luc
        TEXT thay_boi
    }
    contact_owner_history {
        BIGSERIAL id
        UUID contact_id
        UUID owner_user_id
        UUID actor_id
        TEXT ly_do
        TIMESTAMPTZ luc
    }
    truong_khach {
        TEXT ma
        TEXT nhan
        TEXT kieu
        TEXT goi_y
        BOOLEAN bat_buoc
        JSONB lua_chon
        BOOLEAN hien_danh_sach
        INT thu_tu
        _ con_4_cot_nua
    }
    cong_viec {
        UUID id
        TEXT tieu_de
        TEXT mo_ta
        UUID nguoi_nhan
        UUID nguoi_giao
        TEXT trang_thai
        TEXT uu_tien
        TIMESTAMPTZ han
        _ con_11_cot_nua
    }
    agent_ho_so {
        UUID id
        TEXT ten
        TEXT mo_ta
        TEXT huong_dan
        NUMERIC nguong_tu_tin
        NUMERIC tran_chi_phi
        BOOLEAN bat
        TIMESTAMPTZ tao_luc
        _ con_1_cot_nua
    }
    tra_loi_nhanh {
        UUID id
        TEXT ma_tat
        TEXT noi_dung
        UUID tao_boi
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
    }
    hoi_thoai_nhan {
        UUID conversation_id
        TEXT nhan
        UUID tao_boi
        TIMESTAMPTZ tao_luc
        KEY PRIMARY
    }
    hoi_thoai_ghi_chu {
        UUID id
        UUID conversation_id
        TEXT noi_dung
        UUID tao_boi
        TIMESTAMPTZ tao_luc
    }
    csat {
        UUID id
        UUID conversation_id
        UUID nguoi_xu_ly
        TIMESTAMPTZ gui_luc
        SMALLINT diem
        TIMESTAMPTZ tra_loi_luc
    }
    quy_tac_tu_dong {
        UUID id
        TEXT ten
        TEXT su_kien
        JSONB dieu_kien
        JSONB hanh_dong
        BOOLEAN bat
        INT thu_tu
        UUID tao_boi
        _ con_4_cot_nua
    }
    quy_tac_lan_chay {
        BIGSERIAL id
        UUID quy_tac_id
        UUID conversation_id
        TEXT ket_qua
        JSONB chi_tiet
        TIMESTAMPTZ luc
    }
    ca_truc {
        UUID id
        UUID nguoi_dung_id
        SMALLINT thu
        SMALLINT bat_dau
        SMALLINT ket_thuc
        TIMESTAMPTZ tao_luc
    }
    ca_nghi {
        UUID id
        UUID nguoi_dung_id
        TIMESTAMPTZ tu_luc
        TIMESTAMPTZ den_luc
        TEXT ly_do
        UUID tao_boi
        TIMESTAMPTZ tao_luc
    }
    yeu_cau_chu_the {
        UUID id
        TEXT loai
        TEXT dau_van_tay
        TEXT kenh_nhan
        TEXT noi_dung
        BOOLEAN co_ben_thu_ba
        TIMESTAMPTZ nhan_luc
        TIMESTAMPTZ han_phan_hoi
        _ con_9_cot_nua
    }
    tin_vao {
        UUID id
        TEXT dedupe_key
        UUID account_id
        TEXT kenh
        JSONB payload
        TEXT trang_thai
        INT so_lan_thu
        TIMESTAMPTZ cho_den
        _ con_2_cot_nua
    }
    document_versions {
        UUID id
        UUID document_id
        INT version
        TEXT status
        TEXT content
        TEXT index_status
        TEXT index_error
        INT chunk_count
        _ con_5_cot_nua
    }
    shipping_waybill_requests {
        UUID id
        UUID order_id
        TEXT ma_don
        TEXT provider
        TEXT client_order_code
        TEXT trang_thai
        TEXT ma_van_don
        BIGINT phi_van_chuyen
        _ con_21_cot_nua
    }
    thong_bao {
        UUID id
        UUID nguoi_nhan_id
        TEXT loai
        TEXT tieu_de
        TEXT noi_dung
        UUID conversation_id
        UUID cong_viec_id
        UUID order_id
        _ con_4_cot_nua
    }
    nhan {
        UUID id
        TEXT loai
        TEXT ten
        TEXT mau
        TEXT mo_ta
        BOOLEAN dang_dung
        INT thu_tu
        UUID tao_boi
        _ con_2_cot_nua
    }
    hoi_thoai_gan_nhan {
        UUID conversation_id
        UUID nhan_id
        TEXT loai
        UUID gan_boi
        TIMESTAMPTZ gan_luc
    }
    khach_gan_nhan {
        UUID contact_id
        UUID nhan_id
        TEXT loai
        UUID gan_boi
        TIMESTAMPTZ gan_luc
    }
    ket_noi_kiem_tra {
        TEXT dich_vu
        BOOLEAN ok
        TEXT chi_tiet
        INT ms
        TEXT dau_van_tay
        TEXT kiem_boi
        TIMESTAMPTZ kiem_luc
    }
    lich_su_ket_noi {
        BIGSERIAL id
        TEXT dich_vu
        TEXT truong
        TEXT hanh_dong
        BOOLEAN bi_mat
        UUID account_id
        TEXT doi_tuong
        TEXT sua_boi
        _ con_1_cot_nua
    }
    webhook_nhan {
        BIGSERIAL id
        TEXT dich_vu
        UUID account_id
        TEXT phuong_thuc
        TEXT duong
        INT ma_http
        INT thoi_gian_ms
        TEXT loi
        _ con_1_cot_nua
    }
    cong_viec_lich_su {
        UUID id
        UUID cong_viec_id
        TEXT loai
        UUID nguoi_id
        UUID tu_nguoi
        UUID den_nguoi
        TEXT tu_trang_thai
        TEXT den_trang_thai
        _ con_2_cot_nua
    }
    lich_lam_viec {
        SMALLINT id
        BOOLEAN bat
        JSONB tuan
        JSONB ngay_nghi
        TEXT sua_boi
        TIMESTAMPTZ sua_luc
    }
    sla_muc_tieu {
        TEXT muc_tieu
        TEXT che_do
        INT nguong_canh_bao
        TEXT sua_boi
        TIMESTAMPTZ sua_luc
    }
    sla_chuyen_giao {
        UUID id
        UUID conversation_id
        INT chu_ky
        INT lan
        TIMESTAMPTZ bat_dau
        TIMESTAMPTZ due_at
        TIMESTAMPTZ canh_bao_luc
        TIMESTAMPTZ vi_pham_luc
        _ con_8_cot_nua
    }
    media_tep {
        TEXT sha256
        TEXT storage_key
        TEXT mime_type
        BIGINT size_bytes
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ mat_tep_luc
    }
    media_lan_don {
        UUID id
        TIMESTAMPTZ bat_dau
        TIMESTAMPTZ xong_luc
        TEXT nguon
        BOOLEAN xem_truoc
        INT thoi_han_ngay
        INT so_tep_xoa
        BIGINT byte_giai_phong
        _ con_4_cot_nua
    }
    ai_uy_quyen {
        TEXT hanh_dong
        TEXT muc
        BIGINT nguong_vnd
        TEXT sua_boi
        TIMESTAMPTZ sua_luc
    }
    ai_de_xuat {
        UUID id
        UUID conversation_id
        TEXT hanh_dong
        TEXT che_do_ai
        TEXT muc_uy_quyen
        TEXT ly_do_can_duyet
        TEXT trang_thai
        UUID order_id
        _ con_16_cot_nua
    }
    nguon_tri_thuc {
        UUID id
        UUID account_id
        TEXT ten
        TEXT loai
        TEXT ma_ngoai
        TEXT url_goc
        TEXT pham_vi_sheet
        TEXT che_do_xuat_ban
        _ con_14_cot_nua
    }
    tin_tu_dong {
        UUID id
        TEXT loai
        TEXT ten
        TEXT noi_dung
        BOOLEAN bat
        INT thu_tu
        TEXT tu_khoa
        TEXT kenh
        _ con_8_cot_nua
    }
    tin_tu_dong_lan_gui {
        BIGSERIAL id
        UUID tin_tu_dong_id
        TEXT loai
        UUID conversation_id
        UUID tin_khach_id
        TEXT ket_qua
        TEXT ly_do
        TEXT khoa
        _ con_2_cot_nua
    }
    quote_snapshots {
        TEXT quote_token
        UUID conversation_id
        UUID contact_id
        UUID account_id
        TEXT channel
        UUID target_order_id
        TEXT price_list
        TEXT company
        _ con_36_cot_nua
    }
    commerce_commands {
        UUID id
        TEXT command_type
        UUID order_id
        TEXT cskh_order_id
        UUID contact_id
        UUID conversation_id
        TEXT quote_token
        TEXT idempotency_key
        _ con_32_cot_nua
    }
    order_items {
        UUID id
        UUID order_id
        INT line_no
        TEXT item_code
        TEXT item_name
        TEXT warehouse
        NUMERIC qty
        BIGINT price_list_rate_vnd
        _ con_6_cot_nua
    }
    order_erp_revisions {
        UUID id
        UUID order_id
        TEXT cskh_order_id
        INT revision_no
        TEXT sales_order_name
        TEXT previous_sales_order_name
        TEXT delivery_note_name
        TEXT action_type
        _ con_15_cot_nua
    }
    payment_transactions {
        UUID id
        UUID order_id
        TEXT idempotency_key
        BIGINT amount_vnd
        TEXT payment_method
        TEXT reference_code
        TEXT note
        TEXT recorded_by
        _ con_3_cot_nua
    }
    voucher_reconciliation_alerts {
        UUID id
        TEXT alert_key
        TEXT anomaly_type
        TEXT scope_classification
        TEXT policy_code
        TEXT sales_order
        UUID order_id
        JSONB evidence_json
        _ con_6_cot_nua
    }
    inventory_commands {
        UUID id
        TEXT command_type
        TEXT idempotency_key
        TEXT warehouse
        TEXT item_code
        JSONB items_payload
        JSONB canonical_payload
        TEXT request_hash
        _ con_16_cot_nua
    }
    stocktake_evidences {
        TEXT evidence_ref
        UUID inventory_command_id
        TEXT idempotency_key
        TEXT item_code
        TEXT warehouse
        BIGINT verified_counted_qty
        BIGINT system_actual_before
        BIGINT system_actual_after
        _ con_19_cot_nua
    }
    contact_addresses {
        UUID id
        UUID contact_id
        TEXT label
        TEXT receiver_name
        TEXT receiver_phone
        TEXT receiver_phone_normalized
        TEXT province_name
        TEXT ward_name
        _ con_7_cot_nua
    }
    contact_erp_links {
        UUID id
        UUID contact_id
        TEXT erp_customer_id
        BOOLEAN is_primary
        TEXT status
        UUID origin_contact_id
        TEXT link_source
        UUID source_merge_id
        _ con_2_cot_nua
    }
    shipping_events {
        UUID id
        UUID order_id
        UUID waybill_request_id
        TEXT ma_don
        TEXT provider
        TEXT ma_van_don
        TEXT client_order_code
        TEXT event_type
        _ con_7_cot_nua
    }
    khuyen_mai_nha {
        UUID id
        TEXT ten
        TIMESTAMPTZ bat_dau
        TIMESTAMPTZ ket_thuc
        JSONB bac
        TEXT san_pham
        BOOLEAN bat
        TIMESTAMPTZ tao_luc
        _ con_1_cot_nua
    }
    danh_muc_nha {
        BOOLEAN mot_dong
        TEXT thuong_hieu
        TEXT nguon
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
    }
    san_pham_nha {
        TEXT ma
        BIGINT thu_tu
        TEXT ten
        BIGINT gia
        BOOLEAN ngung_ban
        JSONB thong_tin
        TIMESTAMPTZ tao_luc
        TIMESTAMPTZ sua_luc
    }
    channel_accounts ||--o{ account_health_events : ""
    channel_accounts ||--o{ account_memberships : ""
    nguoi_dung ||--o{ account_memberships : ""
    conversations ||--o{ ai_de_xuat : ""
    messages ||--o{ ai_de_xuat : ""
    nguoi_dung ||--o{ ai_de_xuat : ""
    orders ||--o{ ai_de_xuat : ""
    media_tep ||--o{ attachments : ""
    messages ||--o{ attachments : ""
    nguoi_dung ||--o{ ca_nghi : ""
    nguoi_dung ||--o{ ca_truc : ""
    agent_ho_so ||--o{ channel_accounts : ""
    document_versions ||--o{ chunks : ""
    documents ||--o{ chunks : ""
    contacts ||--o{ commerce_commands : ""
    conversations ||--o{ commerce_commands : ""
    orders ||--o{ commerce_commands : ""
    outbox_jobs ||--o{ commerce_commands : ""
    quote_snapshots ||--o{ commerce_commands : ""
    contacts ||--o{ cong_viec : ""
    conversations ||--o{ cong_viec : ""
    nguoi_dung ||--o{ cong_viec : ""
    orders ||--o{ cong_viec : ""
    cong_viec ||--o{ cong_viec_lich_su : ""
    nguoi_dung ||--o{ cong_viec_lich_su : ""
    contacts ||--o{ contact_addresses : ""
    nguoi_dung ||--o{ contact_addresses : ""
    channel_accounts ||--o{ contact_consents : ""
    contacts ||--o{ contact_consents : ""
    nguoi_dung ||--o{ contact_consents : ""
    contact_merges ||--o{ contact_erp_links : ""
    contacts ||--o{ contact_erp_links : ""
    orders ||--o{ contact_erp_links : ""
    contacts ||--o{ contact_merges : ""
    nguoi_dung ||--o{ contact_merges : ""
    contacts ||--o{ contact_notes : ""
    nguoi_dung ||--o{ contact_notes : ""
    contacts ||--o{ contact_owner_history : ""
    nguoi_dung ||--o{ contact_owner_history : ""
    channel_accounts ||--o{ contact_points : ""
    contacts ||--o{ contact_points : ""
    contacts ||--o{ contact_tags : ""
    nguoi_dung ||--o{ contact_tags : ""
    contacts ||--o{ contacts : ""
    nguoi_dung ||--o{ contacts : ""
    conversations ||--o{ conversation_assignments : ""
    nguoi_dung ||--o{ conversation_assignments : ""
    teams ||--o{ conversation_assignments : ""
    conversations ||--o{ conversation_reads : ""
    nguoi_dung ||--o{ conversation_reads : ""
    channel_accounts ||--o{ conversations : ""
    contact_points ||--o{ conversations : ""
    contacts ||--o{ conversations : ""
    nguoi_dung ||--o{ conversations : ""
    teams ||--o{ conversations : ""
    channel_accounts ||--o{ credential_secrets : ""
    conversations ||--o{ csat : ""
    nguoi_dung ||--o{ csat : ""
    contacts ||--o{ data_retention_jobs : ""
    nguoi_dung ||--o{ data_retention_jobs : ""
    documents ||--o{ document_versions : ""
    nguoi_dung ||--o{ document_versions : ""
    channel_accounts ||--o{ documents : ""
    document_versions ||--o{ documents : ""
    nguon_tri_thuc ||--o{ documents : ""
    contacts ||--o{ ho_so_khach : ""
    conversations ||--o{ hoi_thoai_gan_nhan : ""
    nguoi_dung ||--o{ hoi_thoai_gan_nhan : ""
    nhan ||--o{ hoi_thoai_gan_nhan : ""
    conversations ||--o{ hoi_thoai_ghi_chu : ""
    nguoi_dung ||--o{ hoi_thoai_ghi_chu : ""
    conversations ||--o{ hoi_thoai_nhan : ""
    nguoi_dung ||--o{ hoi_thoai_nhan : ""
    channel_accounts ||--o{ inbox_events : ""
    nguoi_dung ||--o{ inventory_commands : ""
    contacts ||--o{ khach_gan_nhan : ""
    nguoi_dung ||--o{ khach_gan_nhan : ""
    nhan ||--o{ khach_gan_nhan : ""
    agent_ho_so ||--o{ messages : ""
    conversations ||--o{ messages : ""
    nguoi_dung ||--o{ messages : ""
    nguoi_dung ||--o{ nguoi_dung_vai_tro : ""
    vai_tro ||--o{ nguoi_dung_vai_tro : ""
    channel_accounts ||--o{ nguon_tri_thuc : ""
    nguoi_dung ||--o{ nhan : ""
    commerce_commands ||--o{ order_erp_revisions : ""
    orders ||--o{ order_erp_revisions : ""
    quote_snapshots ||--o{ order_erp_revisions : ""
    orders ||--o{ order_items : ""
    contacts ||--o{ orders : ""
    conversations ||--o{ orders : ""
    nguoi_dung ||--o{ orders : ""
    channel_accounts ||--o{ outbox_jobs : ""
    conversations ||--o{ outbox_jobs : ""
    messages ||--o{ outbox_jobs : ""
    nguoi_dung ||--o{ payment_transactions : ""
    orders ||--o{ payment_transactions : ""
    nguoi_dung ||--o{ phien : ""
    posts ||--o{ post_metrics : ""
    videos ||--o{ posts : ""
    channel_accounts ||--o{ quote_snapshots : ""
    commerce_commands ||--o{ quote_snapshots : ""
    contacts ||--o{ quote_snapshots : ""
    conversations ||--o{ quote_snapshots : ""
    messages ||--o{ quote_snapshots : ""
    orders ||--o{ quote_snapshots : ""
    conversations ||--o{ quy_tac_lan_chay : ""
    quy_tac_tu_dong ||--o{ quy_tac_lan_chay : ""
    nguoi_dung ||--o{ quy_tac_tu_dong : ""
    nguoi_dung ||--o{ routing_cursors : ""
    routing_rules ||--o{ routing_cursors : ""
    channel_accounts ||--o{ routing_rules : ""
    teams ||--o{ routing_rules : ""
    orders ||--o{ shipping_events : ""
    shipping_waybill_requests ||--o{ shipping_events : ""
    orders ||--o{ shipping_waybill_requests : ""
    conversations ||--o{ sla_chuyen_giao : ""
    messages ||--o{ sla_chuyen_giao : ""
    nguoi_dung ||--o{ sla_chuyen_giao : ""
    conversations ||--o{ sla_events : ""
    channel_accounts ||--o{ sla_policies : ""
    inventory_commands ||--o{ stocktake_evidences : ""
    nguoi_dung ||--o{ stocktake_evidences : ""
    nguoi_dung ||--o{ team_members : ""
    teams ||--o{ team_members : ""
    ai_de_xuat ||--o{ thong_bao : ""
    channel_accounts ||--o{ thong_bao : ""
    cong_viec ||--o{ thong_bao : ""
    contacts ||--o{ thong_bao : ""
    conversations ||--o{ thong_bao : ""
    nguoi_dung ||--o{ thong_bao : ""
    orders ||--o{ thong_bao : ""
    outbox_jobs ||--o{ thong_bao : ""
    nguoi_dung ||--o{ tin_tu_dong : ""
    conversations ||--o{ tin_tu_dong_lan_gui : ""
    tin_tu_dong ||--o{ tin_tu_dong_lan_gui : ""
    nguoi_dung ||--o{ tra_loi_nhanh : ""
    vai_tro ||--o{ vai_tro_quyen : ""
    videos ||--o{ video_assets : ""
    conversations ||--o{ videos : ""
    orders ||--o{ voucher_reconciliation_alerts : ""
    channel_accounts ||--o{ webhook_deliveries : ""
    nguoi_dung ||--o{ yeu_cau_chu_the : ""
```

Sơ đồ lược bớt các cột đo lường (`tokens_in`, `latency_ms`, `created_at`…)
để còn đọc được. Định nghĩa đầy đủ nằm ở [`agent/schema.sql`](../agent/schema.sql).

---

## 5. Năm nguyên tắc

| Nguyên tắc | Nằm ở đâu |
|---|---|
| Không phát ngôn không căn cứ — giá, tồn kho, đơn chỉ đến từ công cụ | `agent/ai_agent/tools.py` |
| Biết dừng đúng lúc — sáu lớp lưới độc lập, mỗi lớp canh một cách trượt | `agent/ai_agent/agent.py` |
| Reply đúng tài khoản nguồn — không fallback khi `account_id` sai | `agent/channels/factory.py`, `agent/api/omnichannel/hoi_thoai_cu.py` |
| Bí mật từng account chỉ tồn tại dưới dạng AES-GCM ciphertext | `agent/security/credential_vault.py` |
| Migration tiến về phía trước có version, checksum và transaction lock | `agent/migrations/runner.py` |

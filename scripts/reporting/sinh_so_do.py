"""
Sinh sơ đồ cơ sở dữ liệu TỪ baseline và migrations, không vẽ tay.

    python -m scripts.reporting.sinh_so_do            in ra màn hình
    python -m scripts.reporting.sinh_so_do --ghi      ghi vào docs/kien-truc.md

VÌ SAO SINH RA CHỨ KHÔNG VẼ
---------------------------
Sơ đồ ERD vẽ tay đúng đúng một ngày: ngày người ta vẽ nó. Thêm một cột,
đổi một khoá ngoại, và tài liệu bắt đầu nói dối — im lặng, vì không có gì
kiểm tra sơ đồ với schema.

Repo này đã dính đúng chuyện đó hai lần trong một ngày: README liệt kê bốn
thiếu sót đã làm xong từ lâu, và `he_thong.py` viết rằng proxy "không làm
được" trong khi lớp proxy đang chạy. Cả hai đều là tài liệu nói ngược mã.

Sinh từ toàn bộ SQL mà Postgres đọc lúc khởi động thì sơ đồ không thể âm
thầm bỏ sót bảng mới trong migration.

GIỚI HẠN — NÓI RÕ ĐỂ KHÔNG AI TIN NHẦM
--------------------------------------
Bộ đọc ở đây là regex, không phải bộ phân tích cú pháp SQL đầy đủ. Nó hiểu
đúng lối viết của `schema.sql` hiện tại: `CREATE TABLE IF NOT EXISTS`, cột
một dòng, `REFERENCES <bảng>` nằm cùng dòng với cột. Viết SQL theo kiểu
khác — ràng buộc khoá ngoại tách riêng ở cuối bảng chẳng hạn — thì nó bỏ
sót mà không báo.

Chấp nhận được vì `schema.sql` là file của chính dự án này và giữ một lối
viết. Ngày nào lối viết đổi, phải sửa cả đây — và có test canh việc số bảng
sinh ra khớp với số bảng trong schema.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SCHEMA = ROOT / "agent" / "schema.sql"
MIGRATIONS = ROOT / "agent" / "migrations" / "versions"
RA = ROOT / "docs" / "kien-truc.md"

# Nhóm bảng theo phần nghiệp vụ. Một ERD 16 bảng phẳng thì không ai đọc
# nổi; chia nhóm là thứ biến một mớ hộp thành một câu chuyện.
NHOM = {
    "Hội thoại": ["conversations", "messages", "ho_so_khach", "processed_webhooks",
                  "hoi_thoai_nhan", "hoi_thoai_ghi_chu", "tra_loi_nhanh", "csat",
                  "quy_tac_tu_dong", "quy_tac_lan_chay", "tin_tu_dong",
                  "tin_tu_dong_lan_gui"],
    "Bán hàng": ["orders", "danh_muc_nha", "san_pham_nha", "khuyen_mai_nha", "ton_kho", "kho_bien_dong", "shipping_waybill_requests", "shipping_events"],
    # Đơn hàng bền vững và kho B1-Lean (0079–0080). Tách khỏi "Bán hàng" vì
    # đây là sổ LỆNH và bằng chứng đối soát với ERPNext, không phải số liệu
    # bán hàng: gộp chung thì ERD nhóm ấy có 13 hộp và không ai đọc nổi.
    "Lệnh thương mại và đối soát": [
        "quote_snapshots", "commerce_commands", "order_items", "order_erp_revisions",
        "payment_transactions", "voucher_reconciliation_alerts",
        "inventory_commands", "stocktake_evidences",
    ],
    "Tri thức (RAG)": ["documents", "document_versions", "chunks", "nguon_tri_thuc"],
    # Video và đăng bài đã gỡ khỏi mã ngày 19.11.2026. Bảng còn trong CSDL
    # (có dữ liệu cũ, migration đã chốt checksum) nên vẫn phải có nhóm —
    # nhãn nói rõ để người đọc sơ đồ không tưởng đó là tính năng đang chạy.
    "Không còn dùng (video, bài đăng — gỡ 19.11.2026)": [
        "videos", "video_assets", "posts", "post_metrics",
    ],
    "Quyền và vai trò": [
        "vai_tro", "vai_tro_quyen", "nguoi_dung_vai_tro",
    ],
    # Danh mục nhãn (0056). `hoi_thoai_nhan` và `contact_tags` ở hai nhóm
    # trên là bảng chữ tự do CŨ — thôi được ghi, giữ làm ảnh chụp.
    "Nhãn": ["nhan", "hoi_thoai_gan_nhan", "khach_gan_nhan"],
    "Công việc và thông báo": ["cong_viec", "cong_viec_lich_su", "thong_bao"],
    "Lịch ca": ["ca_truc", "ca_nghi"],
    "Dữ liệu cá nhân": ["yeu_cau_chu_the"],
    "Hồ sơ agent và ủy quyền AI": ["agent_ho_so", "ai_uy_quyen", "ai_de_xuat"],
    "Vận hành": [
        "nguoi_dung", "phien", "events", "zalo_oa_token", "ky_nang_cai_dat",
        "goi_ky_nang", "goi_ky_nang_lich_su", "ky_nang_lich_su",
        "tich_hop_ung_dung",
        "cau_hinh_agent", "cau_hinh_bi_mat", "mcp_may_chu",
        "ket_noi_kiem_tra", "lich_su_ket_noi",
    ],
    "Tài khoản kênh": [
        "channel_accounts",
        "credential_secrets",
        "account_memberships",
        "account_health_events",
    ],
    "Inbox native": [
        "webhook_deliveries",
        "webhook_nhan",
        "tin_vao",
        "attachments",
        "media_tep",
        "media_lan_don",
        "outbox_jobs",
        "inbox_events",
        "conversation_reads",
        "worker_heartbeats",
    ],
    "Customer 360": [
        "contacts", "contact_points", "contact_tags", "contact_notes",
        "contact_consents", "contact_merges", "data_retention_jobs",
        "contact_addresses", "contact_erp_links",
        "contact_owner_history", "truong_khach",
    ],
    "Routing và SLA": [
        "teams", "team_members", "routing_rules", "routing_cursors",
        "conversation_assignments", "sla_policies", "sla_events",
        "sla_muc_tieu", "sla_chuyen_giao", "lich_lam_viec",
    ],
}

# Cột nào đáng hiện trên sơ đồ. Vẽ đủ 20 cột mỗi bảng thì sơ đồ thành bảng
# tính. Chỉ giữ khoá, khoá ngoại, và cột mang ý nghĩa nghiệp vụ.
BO_QUA_COT = {
    "created_at", "updated_at", "tokens_in", "tokens_out", "cache_read",
    "latency_ms", "model", "sources", "grounded", "confidence",
}


def doc_sql() -> str:
    """SQL thực tế theo đúng thứ tự app áp: baseline rồi migrations."""
    sources = [SCHEMA, *sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))]
    return "\n\n".join(path.read_text(encoding="utf-8") for path in sources)


def doc_schema() -> tuple[dict[str, list[tuple[str, str]]], list[tuple[str, str]]]:
    """Trả về ({bảng: [(cột, kiểu)]}, [(bảng con, bảng cha)])."""
    sql = doc_sql()
    bang: dict[str, list[tuple[str, str]]] = {}
    khoa_ngoai: list[tuple[str, str]] = []

    for khoi in re.finditer(
        r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\n\);", sql, re.S
    ):
        ten, than = khoi.group(1), khoi.group(2)
        cot: list[tuple[str, str]] = []
        for dong in than.splitlines():
            d = dong.strip()
            if not d or d.startswith("--"):
                continue
            m = re.match(r"(\w+)\s+([A-Z][A-Z0-9_]*(?:\(\d+(?:,\s*\d+)?\))?)", d)
            if not m:
                continue
            ten_cot, kieu = m.group(1), m.group(2)
            if ten_cot not in BO_QUA_COT:
                cot.append((ten_cot, kieu.split("(")[0]))
        for ref in re.findall(r"REFERENCES\s+(\w+)", than):
            khoa_ngoai.append((ten, ref))
        bang[ten] = cot

    # Baseline cũ thêm một số cột bằng ALTER; migration account-aware cũng
    # thêm `conversations.account_id`. Bỏ qua ALTER là ERD đúng bảng nhưng
    # sai chính khóa định tuyến quan trọng nhất.
    for match in re.finditer(
        r"ALTER TABLE\s+(\w+)\s+ADD COLUMN IF NOT EXISTS\s+"
        r"(\w+)\s+([A-Z][A-Z0-9_]*(?:\(\d+(?:,\s*\d+)?\))?)",
        sql,
        re.S,
    ):
        table, column, kind = match.groups()
        if table in bang and column not in BO_QUA_COT:
            item = (column, kind.split("(")[0])
            if item not in bang[table]:
                bang[table].append(item)

    # Một câu `ALTER TABLE` (như migration 0041) có thể khai báo nhiều cột
    # mang `REFERENCES` phân tách bởi dấu phẩy trước dấu `;`. Tách từng câu
    # `ALTER TABLE` rồi tìm mọi `REFERENCES` trong câu đó để không đếm thiếu.
    for match in re.finditer(
        r"ALTER TABLE\s+(\w+)\b([^;]+);",
        sql,
        re.S,
    ):
        table, than = match.groups()
        for ref in re.findall(r"REFERENCES\s+(\w+)", than):
            khoa_ngoai.append((table, ref))
    return bang, khoa_ngoai


def erd(bang: dict, khoa_ngoai: list) -> str:
    """Sơ đồ quan hệ thực thể, dạng Mermaid."""
    d = ["```mermaid", "erDiagram"]
    for ten, cot in bang.items():
        d.append(f"    {ten} {{")
        for c, k in cot[:8]:      # 8 cột là ngưỡng còn đọc được khi in ra giấy
            d.append(f"        {k} {c}")
        if len(cot) > 8:
            d.append(f"        _ con_{len(cot) - 8}_cot_nua")
        d.append("    }")
    for con, cha in sorted(set(khoa_ngoai)):
        d.append(f"    {cha} ||--o{{ {con} : \"\"")
    d.append("```")
    return "\n".join(d)


def kien_truc() -> str:
    """Sơ đồ khối. Phần này VIẾT TAY, vì nó là quyết định chứ không phải dữ liệu."""
    return """```mermaid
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
        luoi["«SO_LUOI_HOA» lớp lưới<br/>tuân thủ · thẩm quyền · hứa suông"]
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
```"""


def luong_tin() -> str:
    """Luồng một tin nhắn, từ lúc khách gõ tới lúc có người nhận việc."""
    return """```mermaid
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
        A->>A: «SO_LUOI» lớp lưới
        alt Đủ thẩm quyền
            A-->>M: câu trả lời có căn cứ
            M-->>K: tách 2-3 tin, có nhịp gõ
        else Vượt khả năng
            A-->>M: escalate + lý do
            M->>N: ghi chú nội bộ + nhãn
            M-->>K: câu CỐ ĐỊNH, không phải lời model
        end
    end
```"""


def truong_hop_dung() -> str:
    return """```mermaid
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
```"""


def dung_tai_lieu() -> str:
    bang, kn = doc_schema()
    nhom_md = []
    for ten_nhom, ds in NHOM.items():
        co = [b for b in ds if b in bang]
        nhom_md.append(f"| **{ten_nhom}** | {' · '.join(f'`{b}`' for b in co)} |")
    chua_nhom = [b for b in bang if not any(b in v for v in NHOM.values())]
    if chua_nhom:
        nhom_md.append(f"| (chưa xếp nhóm) | {' · '.join(f'`{b}`' for b in chua_nhom)} |")

    # Điền số lớp lưới NGAY TRONG hàm này, không để ở `main()`.
    #
    # `tests/unit/architecture/test_so_do.py` so nội dung file trên đĩa với đúng giá trị hàm
    # này trả về. Điền ở `main()` thì file đã có "Sáu" còn hàm vẫn trả
    # "«SO_LUOI_HOA»" — test báo tài liệu cũ vĩnh viễn, trong khi tài liệu
    # thực ra đang đúng. Hàm này phải là bản đầy đủ của tài liệu.
    return _dien_so_lop_luoi(f"""# Kiến trúc hệ thống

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

{kien_truc()}

---

## 2. Luồng một tin nhắn

Đường đi từ lúc khách gõ tới lúc có người nhận việc. Nhánh **ảnh không kèm
chữ** tách riêng có chủ đích: nhìn ảnh da rồi khuyên dùng gì chính là chẩn
đoán, việc mà hệ thống không có thẩm quyền.

{luong_tin()}

---

## 3. Trường hợp sử dụng

{truong_hop_dung()}

---

## 4. Cơ sở dữ liệu

{len(bang)} bảng, chia theo phần nghiệp vụ. `schema.sql` là baseline; mọi
thay đổi mới đi qua migration có version và checksum:

| Nhóm | Bảng |
|---|---|
{chr(10).join(nhom_md)}

Invariant định tuyến quan trọng nhất là `(account_id, external_id)`, không
phải `(channel, external_id)`. Hai Page có thể cùng nhìn thấy một external
ID; thiếu account scope sẽ nhập nhầm hội thoại và gửi reply ra sai Page.
Adapter gắn `account_id` từ lúc parse inbound; outbound lấy account từ bản
ghi conversation và fail closed khi account sai hoặc đã bị khóa.

{erd(bang, kn)}

Sơ đồ lược bớt các cột đo lường (`tokens_in`, `latency_ms`, `created_at`…)
để còn đọc được. Định nghĩa đầy đủ nằm ở [`agent/schema.sql`](../agent/schema.sql).

---

## 5. Năm nguyên tắc

| Nguyên tắc | Nằm ở đâu |
|---|---|
| Không phát ngôn không căn cứ — giá, tồn kho, đơn chỉ đến từ công cụ | `agent/ai_agent/tools.py` |
| Biết dừng đúng lúc — «SO_LUOI_CHU» lớp lưới độc lập, mỗi lớp canh một cách trượt | `agent/ai_agent/agent.py` |
| Reply đúng tài khoản nguồn — không fallback khi `account_id` sai | `agent/channels/factory.py`, `agent/api/omnichannel/hoi_thoai_cu.py` |
| Bí mật từng account chỉ tồn tại dưới dạng AES-GCM ciphertext | `agent/security/credential_vault.py` |
| Migration tiến về phía trước có version, checksum và transaction lock | `agent/migrations/runner.py` |
""")


_SO_CHU = {4: ("Bốn", "bốn"), 5: ("Năm", "năm"), 6: ("Sáu", "sáu"),
           7: ("Bảy", "bảy"), 8: ("Tám", "tám")}


def _dien_so_lop_luoi(md: str) -> str:
    """
    Điền số lớp lưới bằng cách ĐẾM, không gõ.

    ĐO ĐƯỢC 22.09.2026: con số này từng được gõ tay ở năm chỗ và lệch nhau
    — `CLAUDE.md` ghi sáu, tài liệu do script này sinh ra ghi năm. Tài liệu
    sinh tự động mà vẫn chứa một con số gõ tay thì nó chỉ *trông* như được
    sinh ra; phần sai nhất lại là phần không ai nghi ngờ.
    """
    from agent.ai_agent.agent import LOP_LUOI

    n = len(LOP_LUOI)
    hoa, thuong = _SO_CHU.get(n, (str(n), str(n)))
    return (md.replace("«SO_LUOI_HOA»", hoa)
              .replace("«SO_LUOI_CHU»", thuong)
              .replace("«SO_LUOI»", str(n)))


def main() -> int:
    md = dung_tai_lieu()
    if "--ghi" in sys.argv:
        RA.write_text(md, encoding="utf-8")
        print(f"Đã ghi {RA.relative_to(ROOT)}")
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

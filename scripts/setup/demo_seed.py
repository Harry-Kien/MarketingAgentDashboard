"""
Nạp dữ liệu trình diễn để xem dashboard chạy NGAY, chưa cần nối kênh hay Vertex.

    python -m scripts.setup.demo_seed
    python -m scripts.setup.demo_seed --clear                  # gỡ sạch dữ liệu mẫu
    python -m scripts.setup.demo_seed --tren-csdl-co-du-lieu   # xem «Chốt an toàn»

Chỉ cần Postgres đang chạy (docker compose up -d db). Tạo bảy hội thoại mỹ
phẩm ở đủ ba kết cục — AI tự trả lời, AI soạn nháp chờ duyệt, AI chuyển
người — để hộp thư, băng ca trực và các chỉ số có gì mà hiện.

VÌ SAO KHÔNG TỰ VIẾT CÂU INSERT
-------------------------------
Bản trước chèn thẳng vào `conversations`, `messages`, `documents`. Lược đồ đi
tiếp (hội thoại theo tài khoản kênh, hồ sơ khách bắt buộc, tài liệu có phiên
bản), script đứng yên, và nó nổ ngay câu đầu tiên — ở đúng bước đầu tiên của
người vừa cài xong, mà không test nào chạy nó để biết.

Bản này đi lại đúng đường một tin thật đi, chỉ bỏ hai chỗ gọi ra ngoài (model
và nhà cung cấp kênh):

    tin khách            `WebchatAdapter.parse` -> `InboxService.ingest`
                         (sổ webhook, hồ sơ khách, hội thoại, hạn SLA)
    AI tự gửi, câu máy   chính các lệnh của hàng gửi: insert_message ->
                         insert_job -> finish_enqueue -> mark_sent
    AI soạn nháp,        `_luu_ban_nhap` và `_cap_nhat_hoi_thoai` của luồng
    AI chuyển người      tin vào

Thêm một cột bắt buộc vào hội thoại hay tin nhắn thì sửa ở MỘT chỗ — mã của
hệ thống — và script này đi theo. Canh: tests/integration/platform/test_demo_seed.py.

TÀI KHOẢN KÊNH MẪU LÀ MỘT KÊNH ĐÃ TẮT
-------------------------------------
Hội thoại phải thuộc một tài khoản kênh. Tài khoản mẫu là webchat ở trạng
thái `disabled`, cùng cách Phòng thử agent dựng tài khoản giả của nó: nhân
viên bấm trả lời vào hội thoại mẫu thì bị chặn kèm lý do «kênh đã tắt», thay
vì tin vào hàng gửi, thử tám lần rồi chết — và không gì đi ra ngoài được.

HAI VIỆC CỐ Ý KHÔNG LÀM
-----------------------
* Không ghi nhật ký kiểm toán thay AI (`ai.tu_gui`, `conversation.escalated`).
  Bảng `events` chỉ thêm được, `--clear` không gỡ nổi: ghi vào là để lại vĩnh
  viễn những dòng «AI đã trả lời khách» cho những người khách không có thật.
  Chỉ ghi `demo.seed` / `demo.clear` — đúng việc đã xảy ra.
* Không báo nhân viên (chuông thông báo, tin báo ngoài Telegram / n8n): không
  có khách nào đang chờ ai cả.

CHỐT AN TOÀN
------------
Script này GHI dữ liệu giả. Gõ nhầm trên máy đang chạy với khách thật là trộn
bảy hội thoại giả vào hộp thư nhân viên đang dùng. Nên nó từ chối khi CSDL đã
có hội thoại không mang dấu mẫu, trừ khi thêm `--tren-csdl-co-du-lieu`. Gỡ
(`--clear`) thì không cần cờ: đó là đường lui, và nó chỉ chạm dòng mang dấu.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

# Console Windows mặc định cp1252, không in được tiếng Việt.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import asyncpg  # noqa: E402

from agent import cau_hinh_dong, db  # noqa: E402
from agent.ai_agent.agent import Reply  # noqa: E402
from agent.channels.webchat import WebchatAdapter  # noqa: E402
from agent.commerce import bang_san_pham  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu  # noqa: E402
from agent.omnichannel.automation import thong_bao_ai  # noqa: E402
from agent.omnichannel.inbox import xu_ly_tin_vao  # noqa: E402
from agent.omnichannel.inbox.inbox_service import (  # noqa: E402
    InboxService,
    PostgresInboxRepository,
)
from agent.omnichannel.outbox.outbound_service import (  # noqa: E402
    PostgresOutboundTransaction,
    handover_idempotency_key,
)
from agent.omnichannel.outbox.outbox import PostgresOutboxRepository  # noqa: E402
from agent.operations import gio_lam_viec  # noqa: E402
from scripts.setup.tao_tai_khoan import loi_moi_dang_nhap  # noqa: E402

# Dấu của dữ liệu mẫu: tiền tố `external_id` của hội thoại và của danh tính
# khách. Giữ nguyên chuỗi của bản trước để `--clear` gỡ được cả dữ liệu mẫu
# kiểu cũ còn nằm trong CSDL đã nâng cấp.
MARK = "demo:"

KENH_MAU = "webchat"
MA_TAI_KHOAN_MAU = "demo"
TEN_TAI_KHOAN_MAU = "Kênh trình diễn (dữ liệu mẫu)"

CO_GO = "--clear"
CO_NAP_DE = "--tren-csdl-co-du-lieu"

MA_LOI = 1
MA_TU_CHOI = 2

# Danh mục MẪU đi kèm repo, không phải `data/catalog.json` của cửa hàng: dữ
# liệu trình diễn không được mang tên và giá hàng thật vào những câu trả lời
# không ai kiểm.
DANH_MUC_MAU = ROOT / "data" / "catalog.example.json"


class TuChoiNap(RuntimeError):
    """CSDL đích đã có hội thoại thật — không nạp dữ liệu giả vào đó."""

    def __init__(self, so_that: int):
        self.so_that = so_that
        super().__init__(
            f"TỪ CHỐI nạp dữ liệu trình diễn: {_ten_csdl()} đang có {so_that} hội thoại thật "
            f"(không mang dấu mẫu «{MARK}»).\n"
            "Nạp vào đây là trộn hội thoại GIẢ vào hộp thư nhân viên đang dùng với khách thật.\n"
            "Nếu đây đúng là máy thử và bạn vẫn muốn nạp:\n"
            f"  python -m scripts.setup.demo_seed {CO_NAP_DE}\n"
            "Gỡ dữ liệu mẫu đã nạp trước đó:\n"
            f"  python -m scripts.setup.demo_seed {CO_GO}"
        )


def _ten_csdl() -> str:
    """Tên CSDL và máy chủ để người chạy nhận ra mình đang trỏ vào đâu — KHÔNG kèm mật khẩu."""
    phan = urlsplit(settings.database_url)
    return f"CSDL «{phan.path.lstrip('/') or '?'}» trên {phan.hostname or '?'}"


# ───────────────────────────────── Kịch bản ─────────────────────────────────


@dataclass(frozen=True, slots=True)
class Luot:
    """Một câu khách hỏi và câu AI đáp."""

    hoi: str
    dap: str
    # Tên tài liệu làm căn cứ — đúng thứ `messages.sources` lưu (tên tệp trong
    # kho tri thức, không đuôi). Rỗng = câu trả lời không có căn cứ.
    can_cu: tuple[str, ...] = ()
    tin_cay: float = 0.0
    # Mã hàng / mã đơn trong danh mục mẫu mà lượt này nói tới (test đối chiếu).
    san_pham: tuple[str, ...] = ()
    don_hang: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class KichBan:
    ten_khach: str
    luot: tuple[Luot, ...]
    # Kết cục của LƯỢT CUỐI: auto = AI tự gửi, assist = nháp chờ người duyệt,
    # escalated = chuyển người. Các lượt trước đó luôn là AI tự gửi.
    ket_cuc: str = "auto"
    ly_do_chuyen: str = ""
    # Mã lớp lưới đã buộc chuyển người (`Reply.luoi_bat`); None = model tự xin chuyển.
    luoi: str | None = None


def _gia(sp: dict) -> str:
    return f"{int(sp['gia']):,}".replace(",", ".") + "đ"


def _ton(sp: dict) -> str:
    if int(sp["ton_kho"]) > 0:
        return f"bên em còn {sp['ton_kho']} sản phẩm"
    return ("hiện đang tạm hết hàng. " + str(sp.get("ghi_chu_ton_kho") or "")).strip()


def kich_ban() -> list[KichBan]:
    """
    Bảy hội thoại, dựng TỪ danh mục mẫu: tên, giá, tồn kho, cách dùng, mã đơn
    đều đọc ra từ tệp chứ không gõ lại — đổi danh mục thì câu chữ đổi theo,
    xoá một mã thì nổ `KeyError` ngay ở đây thay vì trình diễn món hàng không có.

    Ba kịch bản chuyển người đi đúng ranh giới của agent: xin giảm giá ngoài
    thẩm quyền, thai kỳ, và bệnh da. Hai câu sau là câu mã BUỘC chuyển
    (`agent._bat_buoc_chuyen`) — test đối chiếu từng lý do với chính hàm ấy.
    """
    du_lieu = json.loads(DANH_MUC_MAU.read_text(encoding="utf-8"))
    sp = {muc["ma"]: muc for muc in du_lieu["san_pham"]}
    don = {muc["ma"]: muc for muc in du_lieu["don_hang"]}

    chong_nang, tay_trang = sp["AS-SP01"], sp["AS-CL03"]
    niacinamide, combo = sp["AS-SR03"], sp["AS-CB01"]
    dang_giao = don["AS20260818"]
    ngay_nhan = datetime.strptime(dang_giao["du_kien"], "%Y-%m-%d").strftime("%d/%m/%Y")

    return [
        KichBan("Trần Minh Anh", (
            Luot("Shop ơi kem chống nắng Aurora Daily Sun còn hàng không ạ?",
                 f"Dạ {chong_nang['ten']} {chong_nang['dung_tich']} giá {_gia(chong_nang)}, "
                 f"{_ton(chong_nang)} chị nhé.",
                 can_cu=("huong-dan-dung-tung-san-pham",), tin_cay=0.87, san_pham=("AS-SP01",)),
            Luot("Da dầu dùng được không em?",
                 f"Dạ dùng được chị nhé: {chong_nang['ten']} hợp {chong_nang['da_phu_hop'][0]}, "
                 f"kết cấu {chong_nang['ket_cau']}. {chong_nang['cach_dung']}",
                 can_cu=("huong-dan-dung-tung-san-pham",), tin_cay=0.84, san_pham=("AS-SP01",)),
        )),
        KichBan("Nguyễn Thu Hà", (
            Luot("Dầu tẩy trang Aurora Cleansing Oil giá bao nhiêu vậy shop?",
                 f"Dạ {tay_trang['ten']} {tay_trang['dung_tich']} giá {_gia(tay_trang)} ạ, "
                 f"{_ton(tay_trang)}",
                 can_cu=("huong-dan-dung-tung-san-pham",), tin_cay=0.9, san_pham=("AS-CL03",)),
        )),
        KichBan("Phạm Quốc Đạt", (
            Luot("Anh lấy 5 bộ combo da dầu thì shop giảm thêm được bao nhiêu?",
                 f"Dạ {combo['ten']} đang có giá {_gia(combo)} anh nhé. Mức giảm thêm cho đơn "
                 "số lượng lớn em không có thẩm quyền quyết, em chuyển anh sang bạn phụ trách ạ.",
                 can_cu=("chinh-sach-thuong-mai",), tin_cay=0.62, san_pham=("AS-CB01",)),
        ), ket_cuc="escalated",
            ly_do_chuyen="Khách xin giảm giá cho đơn số lượng lớn — ngoài thẩm quyền của agent"),
        KichBan("Lê Bảo Ngọc", (
            Luot(f"Đơn {dang_giao['ma']} của em tới đâu rồi ạ?",
                 f"Dạ đơn {dang_giao['ma']} ({dang_giao['san_pham']}) "
                 f"{dang_giao['trang_thai'].lower()} qua {dang_giao['don_vi_van_chuyen']}, "
                 f"dự kiến chị nhận ngày {ngay_nhan} ạ.",
                 can_cu=("van-chuyen-doi-tra",), tin_cay=0.88, don_hang=(dang_giao["ma"],)),
        )),
        KichBan("Vũ Hoàng Lan", (
            Luot("Em đang mang thai 3 tháng thì dùng Retinol Aurora Night Retinol được không shop?",
                 "Dạ câu này liên quan tới sức khoẻ thai kỳ nên em không tự tư vấn ạ. "
                 "Em chuyển chị sang bạn nhân viên có chuyên môn để hỗ trợ mình nhé.",
                 tin_cay=0.41),
        ), ket_cuc="escalated", luoi="bat_buoc_chuyen",
            ly_do_chuyen="Câu hỏi chạm vào tình huống bắt buộc chuyển người: 'mang thai'"),
        KichBan("Đặng Khánh Linh", (
            Luot("Serum Niacinamide Aurora dùng sáng hay tối vậy shop?",
                 f"Dạ {niacinamide['ten']} dùng được cả "
                 f"{' và '.join(niacinamide['thoi_diem'])} chị nhé: {niacinamide['cach_dung']} "
                 f"Giá {_gia(niacinamide)}, {_ton(niacinamide)} ạ.",
                 can_cu=("huong-dan-dung-tung-san-pham",), tin_cay=0.81, san_pham=("AS-SR03",)),
        ), ket_cuc="assist"),
        KichBan("Bùi Thanh Trúc", (
            Luot("Mặt em đang nổi mụn viêm, sưng mấy hôm nay, bôi kem dưỡng đêm của shop "
                 "có hết không ạ?",
                 "Dạ tình trạng này cần người có chuyên môn xem trực tiếp nên em không tự tư vấn ạ. "
                 "Em chuyển chị sang bạn nhân viên hỗ trợ mình ngay nhé.",
                 tin_cay=0.38),
        ), ket_cuc="escalated", luoi="bat_buoc_chuyen",
            ly_do_chuyen="Câu hỏi chạm vào tình huống bắt buộc chuyển người: 'mụn viêm'"),
    ]


# ─────────────────────────────── Chốt an toàn ───────────────────────────────


async def so_hoi_thoai_that() -> int:
    """
    Số hội thoại KHÔNG mang dấu mẫu. Hội thoại giả của Phòng thử agent không
    tính: mở Phòng thử một lần không được khoá luôn đường nạp dữ liệu mẫu.
    """
    dong = await db.fetchrow_chac(
        "SELECT count(*) AS n FROM conversations conversation "
        "WHERE conversation.external_id NOT LIKE $1 "
        f"AND {sql_khong_phai_hoi_thoai_phong_thu('conversation')}",
        MARK + "%",
    )
    return int(dong["n"])


# ──────────────────────────────────── Gỡ ────────────────────────────────────


async def _go_du_lieu_mau() -> dict[str, int]:
    """
    Gỡ mọi dòng mang dấu mẫu, trong MỘT giao dịch: hoặc sạch, hoặc nguyên.

    Tin nhắn, việc gửi, sự kiện SLA đi theo hội thoại (ON DELETE CASCADE).
    Phần còn lại phải gỡ tay, theo đúng thứ tự khoá ngoại:

    * Sổ webhook — nếu sót, lần nạp sau thấy mọi tin khách «đã nhận rồi» và
      lặng lẽ không nạp gì.
    * Danh tính và hồ sơ khách mẫu — chỉ khi không còn hội thoại nào trỏ tới.
      Hồ sơ mẫu đã bị gộp vào một khách thật thì khoá ngoại chặn, cả giao
      dịch quay lui và lỗi hiện ra, thay vì xoá mất một nửa.
    """
    dau = MARK + "%"
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            hoi_thoai = await conn.fetch(
                "DELETE FROM conversations WHERE external_id LIKE $1 RETURNING id", dau)
            diem = await conn.fetch(
                "DELETE FROM contact_points p WHERE p.external_user_id LIKE $1 "
                "AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.contact_point_id = p.id) "
                "RETURNING p.contact_id", dau)
            khach = await conn.fetch(
                "DELETE FROM contacts k WHERE k.id = ANY($1::uuid[]) "
                "AND NOT EXISTS (SELECT 1 FROM contact_points p WHERE p.contact_id = k.id) "
                "AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.contact_id = k.id) "
                "RETURNING k.id", [d["contact_id"] for d in diem])
            tai_khoan = await conn.fetchval(
                "SELECT id FROM channel_accounts WHERE channel = $1 AND external_account_id = $2",
                KENH_MAU, MA_TAI_KHOAN_MAU)
            if tai_khoan is not None:
                await conn.execute(
                    "DELETE FROM webhook_deliveries WHERE account_id = $1", tai_khoan)
                await conn.execute("DELETE FROM channel_accounts WHERE id = $1", tai_khoan)
            # Tài liệu «demo» là của bản script cũ. Bản này không nạp tài liệu:
            # tài liệu thật phải qua `scripts.data.ingest` mới có phiên bản và
            # embedding, và một chính sách giả nằm trong kho là thứ agent sẽ
            # đem trích cho khách thật.
            tai_lieu = await conn.fetch("DELETE FROM documents WHERE source = 'demo' RETURNING id")
    return {"hoi_thoai": len(hoi_thoai), "khach": len(khach), "tai_lieu": len(tai_lieu)}


async def clear() -> None:
    da_go = await _go_du_lieu_mau()
    await db.log_event("demo.clear", actor="script", **da_go)
    print(f"Đã gỡ dữ liệu trình diễn: {da_go['hoi_thoai']} hội thoại, "
          f"{da_go['khach']} hồ sơ khách, {da_go['tai_lieu']} tài liệu.")


# ─────────────────────────────────── Nạp ────────────────────────────────────


async def _tao_tai_khoan_mau() -> UUID:
    dong = await db.fetchrow_chac(
        "INSERT INTO channel_accounts (channel, display_name, external_account_id, "
        "                              status, capabilities, metadata, is_legacy) "
        "VALUES ($1, $2, $3, 'disabled', '{}', $4, FALSE) RETURNING id",
        KENH_MAU, TEN_TAI_KHOAN_MAU, MA_TAI_KHOAN_MAU, {"du_lieu_mau": True},
    )
    return dong["id"]


async def _gan_nguoi_quan_ly_kenh(tai_khoan: UUID) -> int:
    """
    Cho người đang có quyền quản lý kênh làm thành viên kênh mẫu. Trả số người.

    Kênh thật có thành viên từ lúc nối kênh; kênh mẫu do script chèn thẳng nên
    không ai là thành viên. Hệ quả đo được: quản trị NHÌN thấy hội thoại mẫu
    nhưng «Tiếp quản» bị từ chối, nên cũng không tạo được đơn thử — dữ liệu
    trình diễn mà không trình diễn được gì.

    Chỉ người đã có `kenh.sua` và chưa bị khoá: họ vốn tự thêm được mình vào
    bất kỳ kênh nào, nên việc gắn ở đây không cho ai thêm tầm nhìn mới.
    """
    dong = await db.fetch(
        "INSERT INTO account_memberships (account_id, user_id, role) "
        "SELECT DISTINCT $1::uuid, nd.id, 'manager' "
        "FROM nguoi_dung nd "
        "JOIN nguoi_dung_vai_tro ndvt ON ndvt.nguoi_dung_id = nd.id "
        "JOIN vai_tro vt ON vt.id = ndvt.vai_tro_id AND vt.dang_dung "
        "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
        # «Quản trị» dựng sẵn không có dòng nào trong `vai_tro_quyen` — quyền
        # của nó tính từ mã. Chỉ nối bảng quyền là bỏ sót đúng người cần nhất
        # (cùng khuôn với `agent/security/vai_tro.py`).
        "WHERE NOT nd.khoa "
        "  AND (vq.quyen = 'kenh.sua' OR (vt.he_thong AND vt.ten = 'Quản trị')) "
        "ON CONFLICT DO NOTHING RETURNING user_id",
        tai_khoan,
    )
    return len(dong)


async def _ghi_tin_da_gui(
    hang_gui: PostgresOutboxRepository, *, cid: UUID, tai_khoan: UUID, ref: str,
    vai: str, noi_dung: str, khoa: str, so_do: dict | None = None,
) -> None:
    """
    Ghi một tin chiều ra ĐÃ TỚI KÊNH bằng chính các lệnh của hàng gửi.

    Việc gửi sinh ra đã ở `processing` trong cùng giao dịch với tin, rồi được
    chốt `sent` ngay: nó không bao giờ hiện ra dưới dạng `pending` cho worker
    của ứng dụng (nếu đang chạy) nhặt lấy và đem gửi thật. Không qua
    `OutboundService.queue_text`: lớp ấy — đúng việc của nó — từ chối kênh đã
    tắt, mà ở đây ta ghi lại lịch sử chứ không gửi.

    `mark_sent` tự quyết phần còn lại theo vai của tin: câu của AI đạt hạn
    phản hồi đầu, câu máy tự nói (`system`) thì không.
    """
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            tx = PostgresOutboundTransaction(conn)
            tin = await tx.insert_message(cid, vai, noi_dung, khoa, so_do)
            viec = await tx.insert_job(
                tai_khoan, cid, tin, "send_text",
                {"conversation_ref": ref, "text": noi_dung}, khoa)
            await tx.finish_enqueue(tai_khoan, cid, tin, viec["job_id"])
            await conn.execute(
                "UPDATE outbox_jobs SET status = 'processing', attempts = 1, "
                "locked_at = now(), locked_by = 'demo_seed', updated_at = now() "
                "WHERE id = $1", viec["job_id"])
    await hang_gui.mark_sent(
        viec["job_id"], {"detail": "", "provider_message_id": f"{KENH_MAU}:{khoa}"})


def _tra_loi(luot: Luot, kb: KichBan, la_luot_cuoi: bool, rng: random.Random) -> Reply:
    """`Reply` như `agent.respond()` trả về — để các hàm của luồng tin vào nhận được."""
    chuyen = la_luot_cuoi and kb.ket_cuc == "escalated"
    return Reply(
        text=luot.dap,
        escalate=chuyen,
        escalate_reason=kb.ly_do_chuyen if chuyen else "",
        grounded=bool(luot.can_cu),
        confidence=luot.tin_cay,
        sources=list(luot.can_cu),
        cost_usd=round(rng.uniform(0.0016, 0.0052), 6),
        tokens_in=rng.randint(700, 1500),
        tokens_out=rng.randint(60, 190),
        cache_read=rng.randint(1800, 5200),
        latency_ms=rng.randint(900, 2600),
        model=settings.model_chat,
        luoi_bat=kb.luoi if chuyen else None,
    )


async def _nap_hoi_thoai(
    so: int, kb: KichBan, *, kenh: WebchatAdapter, hop_thu: InboxService,
    hang_gui: PostgresOutboxRepository, rng: random.Random,
) -> None:
    ref = f"{MARK}{so}"
    tai_khoan = kenh.account_id
    for j, luot in enumerate(kb.luot):
        tin_khach = kenh.parse({
            "visitor_id": ref, "visitor_name": kb.ten_khach,
            "client_message_id": f"{ref}:{j}", "text": luot.hoi,
            "received_at": datetime.now(timezone.utc).isoformat(),
        })
        if tin_khach is None:
            raise RuntimeError(f"kênh webchat không đọc được tin mẫu {ref}:{j}")
        nhan = await hop_thu.ingest(tin_khach)
        if nhan.duplicate or nhan.conversation_id is None:
            # Vừa gỡ sạch xong mà sổ webhook vẫn báo trùng: có tiến trình khác
            # đang nạp cùng lúc. Dừng, đừng nạp tiếp lên một hội thoại dở.
            raise RuntimeError(f"tin mẫu {ref}:{j} bị coi là đã nhận — có lượt nạp khác đang chạy?")
        cid = nhan.conversation_id

        # Câu «em là trợ lý AI»: một lần mỗi hội thoại, trước câu AI đầu tiên,
        # và chỉ khi cửa hàng đang bật — như `thong_bao_ai.gui_neu_chua`.
        if j == 0 and (cau_hinh_dong.lay("THONG_BAO_AI") or "bat") == "bat":
            await bang_san_pham.nap_ten()
            await _ghi_tin_da_gui(
                hang_gui, cid=cid, tai_khoan=tai_khoan, ref=ref, vai="system",
                noi_dung=thong_bao_ai.cau_thong_bao(), khoa=thong_bao_ai.khoa(cid))

        la_cuoi = j == len(kb.luot) - 1
        ket_cuc = kb.ket_cuc if la_cuoi else "auto"
        tra_loi = _tra_loi(luot, kb, la_cuoi, rng)

        if ket_cuc == "auto":
            await _ghi_tin_da_gui(
                hang_gui, cid=cid, tai_khoan=tai_khoan, ref=ref, vai="agent",
                noi_dung=tra_loi.text, khoa=f"ai:{tin_khach.dedupe_key}:part:0",
                so_do={
                    "grounded": tra_loi.grounded, "confidence": tra_loi.confidence,
                    "sources": tra_loi.sources, "model": tra_loi.model,
                    "tokens_in": tra_loi.tokens_in, "tokens_out": tra_loi.tokens_out,
                    "cache_read": tra_loi.cache_read, "cost_usd": tra_loi.cost_usd,
                    "latency_ms": tra_loi.latency_ms,
                })
            await xu_ly_tin_vao._cap_nhat_hoi_thoai(cid, tra_loi, "auto", False)
            continue

        if ket_cuc == "escalated":
            # Khách nhận câu CỐ ĐỊNH trong cấu hình, không phải lời model —
            # lời model nằm lại làm nháp ở bước dưới.
            phien_ban = await db.fetchrow_chac(
                "SELECT version FROM conversations WHERE id = $1", cid)
            await _ghi_tin_da_gui(
                hang_gui, cid=cid, tai_khoan=tai_khoan, ref=ref, vai="system",
                noi_dung=gio_lam_viec.tin_chuyen_nguoi(),
                khoa=handover_idempotency_key(cid, int(phien_ban["version"])))
        # Dấu vết «vì sao AI nói câu này» để trống: không có lượt model nào
        # chạy, và một dấu vết dựng tay sẽ kể một căn cứ không tồn tại.
        await xu_ly_tin_vao._luu_ban_nhap(None, tra_loi, cid)
        await xu_ly_tin_vao._cap_nhat_hoi_thoai(cid, tra_loi, ket_cuc, True)


async def seed(*, tren_csdl_co_du_lieu: bool = False) -> None:
    """
    Nạp lại TỪ ĐẦU: gỡ dữ liệu mẫu cũ rồi nạp bộ mới.

    Nạp-đè từng dòng không làm được ở đây: các hàm của hệ thống cộng dồn chi
    phí và số tin, chạy hai lần là nhân đôi. Gỡ rồi nạp thì hai lần chạy cho
    cùng một kết quả, và một lượt nạp chết giữa chừng tự lành ở lần sau.
    """
    so_that = await so_hoi_thoai_that()
    if so_that and not tren_csdl_co_du_lieu:
        raise TuChoiNap(so_that)

    await _go_du_lieu_mau()
    tai_khoan = await _tao_tai_khoan_mau()
    so_quan_ly = await _gan_nguoi_quan_ly_kenh(tai_khoan)
    # Chính bộ đọc của kênh webchat dựng `InboundMessage` — hình dạng tin
    # khách vì thế là hình dạng kênh ấy thật sự sinh ra, không phải bản chép tay.
    kenh = WebchatAdapter(account_id=tai_khoan, credentials={})
    hop_thu = InboxService(PostgresInboxRepository())
    hang_gui = PostgresOutboxRepository()
    rng = random.Random(20260819)

    ds = kich_ban()
    for so, kb in enumerate(ds):
        await _nap_hoi_thoai(so, kb, kenh=kenh, hop_thu=hop_thu, hang_gui=hang_gui, rng=rng)

    await db.log_event("demo.seed", actor="script", conversations=len(ds))
    print(f"Đã nạp {len(ds)} hội thoại mẫu vào «{TEN_TAI_KHOAN_MAU}» — một kênh đã tắt, "
          "không gửi gì ra ngoài.")
    print(loi_moi_dang_nhap())
    if so_quan_ly:
        print(f"{so_quan_ly} tài khoản quản lý kênh đã là thành viên kênh mẫu — tiếp quản và "
              "tạo đơn thử được ngay.")
    else:
        # Im ở đây là người cài mở dashboard, thấy hội thoại, bấm Tiếp quản và
        # nhận một câu từ chối không liên quan gì tới việc họ vừa làm.
        print("CHƯA có tài khoản quản lý kênh nào, nên chưa ai tiếp quản được hội thoại mẫu. "
              "Tạo tài khoản xong thì chạy lại:  python -m scripts.setup.demo_seed")
    print("\nLưu ý: hội thoại mẫu trích tên tài liệu trong data/knowledge.example, nhưng script "
          "này KHÔNG nạp kho tri thức. Nạp bằng:")
    print("  python -m scripts.data.ingest data/knowledge")
    print(f"Gỡ dữ liệu mẫu trước khi nối kênh thật:  python -m scripts.setup.demo_seed {CO_GO}")


async def main(argv: list[str] | None = None) -> int:
    doi_so = list(sys.argv[1:] if argv is None else argv)
    la = [a for a in doi_so if a not in (CO_GO, CO_NAP_DE)]
    if la:
        # Cờ lạ từng bị bỏ qua, nên gõ nhầm `--claer` là NẠP — ngược ý người gõ.
        print(f"Không hiểu đối số: {' '.join(la)}. Chưa làm gì cả.")
        print(f"Dùng:  python -m scripts.setup.demo_seed [{CO_GO} | {CO_NAP_DE}]")
        return MA_TU_CHOI

    await db.init_db()
    try:
        if CO_GO in doi_so:
            await clear()
        else:
            await seed(tren_csdl_co_du_lieu=CO_NAP_DE in doi_so)
    except TuChoiNap as exc:
        print(exc)
        return MA_TU_CHOI
    except asyncpg.ForeignKeyViolationError as exc:
        print("KHÔNG gỡ được dữ liệu mẫu: còn dữ liệu khác trỏ tới nó (ví dụ hồ sơ khách mẫu "
              "đã gộp vào khách thật, hay đơn hàng tạo từ một hội thoại mẫu).")
        print("Chưa xoá gì — giao dịch đã quay lui. Gỡ phần phụ thuộc ấy trên dashboard rồi chạy lại.")
        print(f"  Chi tiết: {exc}")
        return MA_LOI
    finally:
        await db.close_db()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

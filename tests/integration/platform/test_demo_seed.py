"""
`python -m scripts.setup.demo_seed` chạy được trên lược đồ HIỆN TẠI, và không
làm bẩn một CSDL đang có khách thật.

VÌ SAO CÓ TỆP NÀY
-----------------
Script nạp dữ liệu trình diễn từng tự viết câu INSERT của riêng nó. Lược đồ đi
tiếp (hội thoại theo tài khoản kênh, hồ sơ khách bắt buộc, tài liệu có phiên
bản), script đứng yên, và không test nào chạy nó — nên nó nổ ngay câu đầu
tiên mà không ai biết, đúng ở bước đầu tiên của người vừa cài xong.

Ba điều canh ở đây:

1. Nạp được, và dữ liệu mẫu có ĐÚNG hình dạng hệ thống tự sinh khi tin thật
   đi vào (tài khoản kênh, hồ sơ khách, sổ webhook, sổ gửi) — không phải một
   dạng chèn tay mà màn hình nào đó không đọc nổi.
2. Nạp hai lần không nhân đôi; gỡ thì sạch và không đụng dữ liệu khác.
3. Từ chối nạp vào CSDL đã có hội thoại thật, trừ khi có cờ tường minh.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

DANH_MUC_MAU = ROOT / "data" / "catalog.example.json"
TRI_THUC_MAU = ROOT / "data" / "knowledge.example"


@pytest.fixture
def csdl(csdl_kiem_thu, monkeypatch):
    """
    Trỏ `settings.database_url` vào CSDL tạm TRƯỚC khi script kịp mở kết nối.

    `conftest` đưa `settings` về mặc định xuất xưởng, mà mặc định ấy là CSDL
    `marketing_agent` của máy. Script này GHI — quên vá một dòng là nạp hội
    thoại giả vào dữ liệu thật, nên chốt tên CSDL nằm ngay ở đây.
    """
    from agent import db
    from agent.config import settings

    assert csdl_kiem_thu.rsplit("/", 1)[-1].startswith("kt_"), csdl_kiem_thu
    monkeypatch.setattr(settings, "database_url", csdl_kiem_thu)
    monkeypatch.setattr(db, "_pool", None)
    asyncio.run(_dung_luoc_do(csdl_kiem_thu))
    return csdl_kiem_thu


async def _dung_luoc_do(url: str) -> None:
    """
    Dựng lược đồ bằng kết nối KHÔNG hạn giờ, trước khi script mở pool của nó.

    Pool của ứng dụng (`db.init_db`) đặt hạn 30 giây mỗi lệnh. Lần dựng đầu
    trên CSDL trắng chạy cả `schema.sql` lẫn mọi migration; khi máy đang chạy
    nhiều bộ test cùng lúc thì quá 30 giây và test đỏ vì hạ tầng, không vì
    script. Dựng sẵn ở đây thì `init_db` của script chỉ còn là bước kiểm lại.
    """
    import asyncpg

    from agent.migrations.runner import apply_all

    conn = await asyncpg.connect(url)
    try:
        await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
        await apply_all(conn)
    finally:
        await conn.close()


def _chay(kich_ban):
    """Mở pool trên CSDL tạm, chạy kịch bản, đóng pool — trong MỘT vòng lặp."""
    from agent import db
    from agent.config import settings

    assert "/kt_" in settings.database_url, "test này không được chạm CSDL thật"

    async def boc():
        await db.init_db()
        try:
            return await kich_ban()
        finally:
            await db.close_db()

    return asyncio.run(boc())


def _lenh(*doi_so: str) -> int:
    """Chạy đúng điểm vào dòng lệnh; nó tự mở và đóng CSDL."""
    from agent.config import settings
    from scripts.setup import demo_seed

    assert "/kt_" in settings.database_url, "test này không được chạm CSDL thật"
    return asyncio.run(demo_seed.main(list(doi_so)))


async def _dem(bang: str, dieu_kien: str = "TRUE") -> int:
    from agent import db

    return (await db.fetchrow_chac(f"SELECT count(*) AS n FROM {bang} WHERE {dieu_kien}"))["n"]


async def _hoi_thoai_mau() -> list[dict]:
    from agent import db

    return await db.fetch(
        """
        SELECT c.id, c.external_id, c.channel, c.customer_name, c.customer_ref,
               c.status, c.mode, c.state, c.outcome, c.msg_count, c.account_id,
               c.contact_id, c.contact_point_id, c.first_responded_at,
               a.channel AS kenh_tk, a.external_account_id, a.status AS trang_thai_tk,
               a.is_legacy, p.channel_account_id, p.external_user_id,
               p.contact_id AS khach_cua_diem, k.display_name, k.status AS trang_thai_khach,
               k.profile->>'created_from' AS nguon_khach,
               (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS so_tin
        FROM conversations c
        JOIN channel_accounts a ON a.id = c.account_id
        JOIN contact_points p ON p.id = c.contact_point_id
        JOIN contacts k ON k.id = c.contact_id
        WHERE c.external_id LIKE 'demo:%'
        ORDER BY c.external_id
        """)


async def _tin_cua(cid) -> list[dict]:
    from agent import db

    return await db.fetch(
        "SELECT role, content, delivered, direction, delivery_status, sources "
        "FROM messages WHERE conversation_id = $1 ORDER BY created_at, id", cid)


async def _hoi_thoai_that() -> dict:
    """
    Một hội thoại KHÔNG phải mẫu, đi vào bằng đúng đường tin thật: tài khoản
    Zalo đang bật, tin khách qua `InboxService.ingest`.
    """
    from agent import db
    from agent.channels.base import InboundMessage
    from agent.omnichannel.inbox.inbox_service import InboxService, PostgresInboxRepository

    tk = await db.fetchrow_chac(
        "INSERT INTO channel_accounts (channel, display_name, external_account_id, status) "
        "VALUES ('zalo_personal', 'Zalo cửa hàng', 'zl-that', 'active') RETURNING id")
    kq = await InboxService(PostgresInboxRepository()).ingest(InboundMessage(
        account_id=tk["id"], channel="zalo_personal", conversation_ref="84901234567",
        customer_ref="84901234567", customer_name="Chị Hoa",
        text="Shop ơi kem chống nắng còn hàng không ạ", dedupe_key="zl-tin-1",
        received_at=datetime.now(timezone.utc)))
    return {"tai_khoan": tk["id"], "hoi_thoai": kq.conversation_id}


async def _anh_chup_du_lieu_that(that: dict) -> dict:
    """Mọi dòng thuộc hội thoại thật — so trước/sau phải bằng nhau từng trường."""
    from agent import db

    cid, tk = that["hoi_thoai"], that["tai_khoan"]
    return {
        "hoi_thoai": await db.fetch("SELECT * FROM conversations WHERE id = $1", cid),
        "tin": await db.fetch(
            "SELECT * FROM messages WHERE conversation_id = $1 ORDER BY id", cid),
        "tai_khoan": await db.fetch("SELECT * FROM channel_accounts WHERE id = $1", tk),
        "diem": await db.fetch(
            "SELECT * FROM contact_points WHERE channel_account_id = $1 ORDER BY id", tk),
        "khach": await db.fetch(
            "SELECT k.* FROM contacts k JOIN contact_points p ON p.contact_id = k.id "
            "WHERE p.channel_account_id = $1 ORDER BY k.id", tk),
        "so_webhook": await db.fetch(
            "SELECT * FROM webhook_deliveries WHERE account_id = $1 ORDER BY id", tk),
    }


# ───────────────────────── 1. Nạp được, đúng hình dạng ─────────────────────────


def test_nap_duoc_tren_luoc_do_hien_tai_va_dung_so_luong(csdl):
    from scripts.setup import demo_seed

    kb = demo_seed.kich_ban()

    async def kich_ban():
        await demo_seed.seed()
        hoi_thoai = await _hoi_thoai_mau()
        return hoi_thoai, {h["external_id"]: await _tin_cua(h["id"]) for h in hoi_thoai}

    hoi_thoai, tin = _chay(kich_ban)

    assert len(hoi_thoai) == len(kb) > 0
    for h, k in zip(hoi_thoai, kb, strict=True):
        cua_h = tin[h["external_id"]]
        assert [t["content"] for t in cua_h if t["role"] == "customer"] == [
            luot.hoi for luot in k.luot]
        assert [t["content"] for t in cua_h if t["role"] == "agent"] == [
            luot.dap for luot in k.luot]
        # Tin máy tự nói (câu "em là trợ lý AI", câu báo chuyển người) mang
        # vai `system` — không được lẫn vào vai `agent`, kẻo câu cố định bị
        # tính là AI đã trả lời khách.
        assert {t["role"] for t in cua_h} <= {"customer", "agent", "system"}
        assert h["msg_count"] == h["so_tin"] == len(cua_h), (
            "msg_count lệch số tin thật — hộp thư đếm sai")
        assert h["customer_name"] == k.ten_khach
    # Đủ ba kết cục thì băng ca trực mới có gì để hiện.
    assert {k.ket_cuc for k in kb} == {"auto", "assist", "escalated"}


def test_hoi_thoai_mau_gan_tai_khoan_kenh_va_ho_so_khach_nhu_tin_that(csdl):
    from scripts.setup import demo_seed

    async def kich_ban():
        await demo_seed.seed()
        return (await _hoi_thoai_mau(),
                await _dem("channel_accounts"),
                await _dem("webhook_deliveries", "status = 'processed'"),
                await _dem("webhook_deliveries"),
                await _dem("messages", "role = 'customer'"),
                await _dem("contacts"))

    hoi_thoai, so_tk, so_da_xu_ly, so_webhook, so_tin_khach, so_khach = _chay(kich_ban)

    # MỘT tài khoản kênh, và nó ĐÃ TẮT: worker không bao giờ gửi được gì ra
    # ngoài qua nó, nhân viên bấm trả lời thì bị chặn kèm lý do thay vì tin
    # chết trong hàng gửi sau tám lần thử.
    assert so_tk == 1
    assert {h["account_id"] for h in hoi_thoai} == {hoi_thoai[0]["account_id"]}
    for h in hoi_thoai:
        assert (h["kenh_tk"], h["external_account_id"], h["trang_thai_tk"], h["is_legacy"]) == (
            "webchat", "demo", "disabled", False)
        assert h["channel"] == "webchat"
        # Hồ sơ khách do đường danh tính của hệ thống tạo ra — cùng dấu
        # `created_from` mà mọi khách nhắn tin thật mang.
        assert h["nguon_khach"] == "inbound"
        assert h["trang_thai_khach"] == "active"
        assert h["display_name"] == h["customer_name"]
        assert h["channel_account_id"] == h["account_id"]
        assert h["external_user_id"] == h["customer_ref"]
        assert h["khach_cua_diem"] == h["contact_id"]
    # Mỗi khách mẫu một hồ sơ riêng — không gộp theo tên, không dùng chung.
    assert len({h["contact_id"] for h in hoi_thoai}) == len(hoi_thoai) == so_khach
    # Tin khách đi qua sổ webhook như tin thật, và đã xử lý xong.
    assert so_webhook == so_da_xu_ly == so_tin_khach > 0


def test_trang_thai_va_tin_khop_ket_cuc_cua_tung_kich_ban(csdl):
    from scripts.setup import demo_seed

    kb = demo_seed.kich_ban()

    async def kich_ban():
        await demo_seed.seed()
        hoi_thoai = await _hoi_thoai_mau()
        return (hoi_thoai,
                {h["external_id"]: await _tin_cua(h["id"]) for h in hoi_thoai},
                await _dem("outbox_jobs", "status <> 'sent'"),
                await _dem("outbox_jobs"),
                await _dem("messages", "delivery_status = 'sent'"))

    hoi_thoai, tin, viec_con_do, so_viec, so_da_gui = _chay(kich_ban)

    # KHÔNG việc gửi nào còn dở: một job `pending` là worker của ứng dụng sẽ
    # cố gửi tin giả ra kênh, thử tám lần rồi kêu «tin chết».
    assert viec_con_do == 0
    assert so_viec == so_da_gui > 0

    for h, k in zip(hoi_thoai, kb, strict=True):
        cua_h = tin[h["external_id"]]
        khach = [t for t in cua_h if t["role"] == "customer"]
        ai = [t for t in cua_h if t["role"] == "agent"]
        assert all((t["direction"], t["delivery_status"]) == ("inbound", "received")
                   for t in khach)
        assert h["state"] == "open"
        if k.ket_cuc == "auto":
            assert (h["status"], h["mode"]) == ("auto", "auto")
            assert all(t["delivered"] and t["delivery_status"] == "sent" for t in ai)
            assert h["first_responded_at"] is not None, "AI đã trả lời mà SLA chưa ghi nhận"
        elif k.ket_cuc == "assist":
            assert (h["status"], h["mode"]) == ("assist", "assist")
            assert (ai[-1]["delivered"], ai[-1]["delivery_status"]) == (False, "draft")
        else:
            assert (h["status"], h["mode"], h["outcome"]) == ("escalated", "human", "escalated")
            # Lời model lúc chuyển người KHÔNG tới khách: hệ thống giữ làm
            # nháp và gửi câu cố định trong cấu hình.
            assert (ai[-1]["delivered"], ai[-1]["delivery_status"]) == (False, "draft")
            assert h["first_responded_at"] is None, (
                "câu báo chuyển người không phải là phản hồi — khách vẫn đang chờ người")
        for t, luot in zip(ai, k.luot, strict=True):
            assert list(t["sources"]) == list(luot.can_cu)


# ───────────────────── 2. Nạp lại không nhân đôi, gỡ thì sạch ─────────────────────


def test_nap_hai_lan_khong_nhan_doi(csdl):
    from scripts.setup import demo_seed

    bang = ("conversations", "messages", "contacts", "contact_points",
            "channel_accounts", "webhook_deliveries", "outbox_jobs")

    async def kich_ban():
        await demo_seed.seed()
        lan_1 = {b: await _dem(b) for b in bang}
        await demo_seed.seed()
        lan_2 = {b: await _dem(b) for b in bang}
        return lan_1, lan_2

    lan_1, lan_2 = _chay(kich_ban)
    assert lan_1["conversations"] > 0 and lan_1["messages"] > 0
    assert lan_2 == lan_1


def test_lenh_chay_hai_lan_cung_khong_nhan_doi_va_khong_tu_chan_minh(csdl, capsys):
    """Dữ liệu mẫu của lần trước không phải «hội thoại thật» — lần hai vẫn nạp."""
    assert _lenh() == 0
    lan_1 = _chay(lambda: _dem("messages"))
    assert _lenh() == 0
    assert _chay(lambda: _dem("messages")) == lan_1 > 0


def test_go_sach_du_lieu_mau_roi_nap_lai_duoc(csdl):
    from scripts.setup import demo_seed

    bang = ("conversations", "messages", "contacts", "contact_points",
            "channel_accounts", "webhook_deliveries", "outbox_jobs", "inbox_events",
            "sla_events", "attachments")

    async def kich_ban():
        await demo_seed.seed()
        truoc = await _dem("conversations")
        await demo_seed.clear()
        sau_go = {b: await _dem(b) for b in bang}
        # Sổ webhook còn sót thì lần nạp sau coi mọi tin khách là «đã nhận
        # rồi» và lặng lẽ không nạp gì — phải nạp lại được đủ.
        await demo_seed.seed()
        return truoc, sau_go, await _dem("conversations"), await _dem("messages", "role = 'customer'")

    truoc, sau_go, nap_lai, tin_khach = _chay(kich_ban)
    assert truoc > 0
    assert sau_go == {b: 0 for b in bang}
    assert nap_lai == truoc and tin_khach > 0


def test_go_va_nap_khong_dung_du_lieu_khong_phai_mau(csdl):
    async def dung():
        that = await _hoi_thoai_that()
        return that, await _anh_chup_du_lieu_that(that)

    that, ban_dau = _chay(dung)

    assert _lenh("--tren-csdl-co-du-lieu") == 0
    sau_nap, so_mau = _chay(lambda: _ca_hai(that))
    assert so_mau > 0
    assert sau_nap == ban_dau, "nạp dữ liệu mẫu đã sửa dữ liệu của hội thoại thật"

    assert _lenh("--clear") == 0
    sau_go, so_mau = _chay(lambda: _ca_hai(that))
    assert so_mau == 0
    assert sau_go == ban_dau, "gỡ dữ liệu mẫu đã đụng dữ liệu của hội thoại thật"
    assert _chay(lambda: _dem("conversations")) == 1


async def _ca_hai(that: dict):
    return (await _anh_chup_du_lieu_that(that),
            await _dem("conversations", "external_id LIKE 'demo:%'"))


def test_go_bi_chan_thi_khong_xoa_nua_voi(csdl, capsys):
    """
    Hồ sơ khách mẫu đã bị gộp vào một khách thật: khoá ngoại không cho xoá.
    Khi ấy phải còn NGUYÊN — không phải mất hội thoại mà kẹt lại hồ sơ.
    """
    from scripts.setup import demo_seed

    async def dung():
        from agent import db

        that = await _hoi_thoai_that()
        await demo_seed.seed(tren_csdl_co_du_lieu=True)
        await db.execute(
            """
            INSERT INTO contact_merges (source_contact_id, target_contact_id, reason,
                                        expected_source_version, expected_target_version, snapshot)
            SELECT mau.contact_id, that.contact_id, 'gộp thử', 1, 1, '{}'::jsonb
            FROM conversations mau, conversations that
            WHERE mau.external_id = 'demo:0' AND that.id = $1
            """, that["hoi_thoai"])
        return await _dem("conversations"), await _dem("messages"), await _dem("contacts")

    truoc = _chay(dung)
    capsys.readouterr()

    ma = _lenh("--clear")

    in_ra = capsys.readouterr().out
    assert ma != 0 and "Chưa xoá gì" in in_ra
    sau = _chay(lambda: _ba_so())
    assert sau == truoc, "gỡ hỏng giữa chừng mà đã xoá mất một phần"


async def _ba_so():
    return await _dem("conversations"), await _dem("messages"), await _dem("contacts")


# ─────────────── 3. Không trộn hội thoại giả vào hộp thư có khách thật ───────────────


def test_tu_choi_nap_khi_csdl_da_co_hoi_thoai_that(csdl, capsys):
    from scripts.setup import demo_seed

    _chay(_hoi_thoai_that)
    capsys.readouterr()

    ma = _lenh()

    in_ra = capsys.readouterr().out
    assert ma != 0 and ma == demo_seed.MA_TU_CHOI
    assert "1 hội thoại thật" in in_ra and "--tren-csdl-co-du-lieu" in in_ra
    so = _chay(lambda: _dem_ca_bo())
    assert so == {"conversations": 1, "messages": 1, "channel_accounts": 1, "contacts": 1}, (
        "đã từ chối mà vẫn ghi gì đó vào CSDL")


async def _dem_ca_bo() -> dict:
    return {b: await _dem(b) for b in ("conversations", "messages", "channel_accounts", "contacts")}


def test_ham_seed_goi_thang_cung_bi_chan(csdl):
    """Chốt nằm trong `seed()`, không chỉ ở lớp đọc cờ — nhập hàm về gọi cũng không lách được."""
    from scripts.setup import demo_seed

    async def kich_ban():
        await _hoi_thoai_that()
        with pytest.raises(demo_seed.TuChoiNap):
            await demo_seed.seed()
        return await _dem("conversations")

    assert _chay(kich_ban) == 1


def test_co_co_tuong_minh_thi_nap_duoc_ben_canh_du_lieu_that(csdl):
    from scripts.setup import demo_seed

    _chay(_hoi_thoai_that)
    assert _lenh("--tren-csdl-co-du-lieu") == 0
    so_mau = _chay(lambda: _dem("conversations", "external_id LIKE 'demo:%'"))
    assert so_mau == len(demo_seed.kich_ban())


def test_hoi_thoai_phong_thu_khong_bi_tinh_la_hoi_thoai_that(csdl):
    """Mở Phòng thử agent một lần không được khoá luôn đường nạp dữ liệu mẫu."""
    from scripts.setup import demo_seed

    async def kich_ban():
        from agent.ai_agent.playground import phong_thu_phien

        await phong_thu_phien.hoi_thoai_thu("phien-thu")
        await demo_seed.seed()
        return await _dem("conversations", "external_id LIKE 'demo:%'")

    assert _chay(kich_ban) == len(demo_seed.kich_ban())


def test_go_du_lieu_mau_khong_can_co_va_chay_duoc_tren_csdl_co_khach_that(csdl):
    """Gỡ là đường LUI: phải chạy được đúng trên máy đã lỡ có cả hai loại."""
    _chay(_hoi_thoai_that)
    assert _lenh("--clear") == 0
    assert _chay(lambda: _dem("conversations")) == 1


async def _tao_nguoi(ten: str, *, quan_tri: bool, khoa: bool = False):
    from agent import db

    nd = await db.fetchrow_chac(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten, khoa) "
        "VALUES ($1, 'x', $1, $2) RETURNING id", ten, khoa)
    if quan_tri:
        await db.execute(
            "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
            "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị'", nd["id"])
    return nd["id"]


async def _thanh_vien_kenh_mau() -> dict:
    from agent import db

    dong = await db.fetch(
        "SELECT nd.ten_dang_nhap, am.role FROM account_memberships am "
        "JOIN channel_accounts ca ON ca.id = am.account_id "
        "JOIN nguoi_dung nd ON nd.id = am.user_id "
        "WHERE ca.external_account_id = 'demo'")
    return {d["ten_dang_nhap"]: d["role"] for d in dong}


def test_nguoi_quan_ly_kenh_duoc_lam_thanh_vien_kenh_mau(csdl, capsys):
    """
    Đo được 29.12.2026 trên bản xem trước: hội thoại mẫu HIỆN ra với quản trị
    nhưng bấm «Tiếp quản» thì bị từ chối («người nhận phải là thành viên
    kênh»), kéo theo không tạo được đơn thử — dữ liệu trình diễn mà chỉ nhìn
    được, không làm được gì. Kênh thật có thành viên từ lúc nối kênh; kênh mẫu
    do script chèn thẳng nên phải tự gắn.
    """
    async def kich_ban():
        from scripts.setup import demo_seed

        await _tao_nguoi("kt_sep", quan_tri=True)
        await _tao_nguoi("kt_sep_bi_khoa", quan_tri=True, khoa=True)
        await _tao_nguoi("kt_nhan_vien_khong_vai", quan_tri=False)
        await demo_seed.seed()
        lan_mot = await _thanh_vien_kenh_mau()
        await demo_seed.seed()
        return lan_mot, await _thanh_vien_kenh_mau()

    lan_mot, lan_hai = _chay(kich_ban)
    # Chỉ người có quyền quản lý kênh và chưa bị khoá. Người không vai trò
    # không được nhân dịp nạp mẫu mà có thêm tầm nhìn.
    assert lan_mot == {"kt_sep": "manager"}
    assert lan_hai == lan_mot, "nạp lại không được nhân đôi hay làm rơi thành viên"


def test_nap_khi_chua_co_tai_khoan_nao_thi_noi_ro_cach_lam_sau(csdl, capsys):
    """`cai_dat.ps1` nạp mẫu TRƯỚC khi có tài khoản: không ai để gắn, phải nói ra."""
    assert _lenh() == 0
    ra = capsys.readouterr().out
    assert _chay(_thanh_vien_kenh_mau) == {}
    assert "chạy lại" in ra and "scripts.setup.demo_seed" in ra and "tiếp quản" in ra.lower()


def test_co_la_thi_khong_lam_gi(csdl, capsys):
    """Gõ nhầm `--claer` từng rơi xuống nhánh NẠP — ngược hẳn ý người gõ."""
    ma = _lenh("--claer")
    in_ra = capsys.readouterr().out
    assert ma != 0 and "--claer" in in_ra
    assert _chay(lambda: _dem("conversations")) == 0


# ───────────────────────────── Dòng lệnh và lời in ─────────────────────────────


def test_dong_cuoi_noi_dia_chi_theo_cau_hinh_khong_in_cung(csdl, capsys, monkeypatch):
    from agent.config import settings
    from scripts.setup import tao_tai_khoan

    monkeypatch.setattr(settings, "public_base_url", "https://shop.test")
    assert _lenh() == 0
    in_ra = capsys.readouterr().out
    assert tao_tai_khoan.loi_moi_dang_nhap() in in_ra
    assert "https://shop.test" in in_ra
    assert "localhost:8000" not in in_ra


def test_diem_vao_cu_van_tro_toi_cung_module():
    import scripts.demo_seed as cu
    from scripts.setup import demo_seed

    assert cu.seed is demo_seed.seed and cu.clear is demo_seed.clear


@pytest.mark.parametrize("module", ["scripts.setup.demo_seed", "scripts.demo_seed"])
def test_hai_diem_vao_dong_lenh_tra_ma_thoat_khac_0_khi_tu_choi(module):
    """
    Chạy THẬT bằng `python -m`, qua cả điểm vào cũ: mã thoát phải ra tới shell,
    không dừng ở giá trị trả về của `main()`.

    Dùng cờ lạ vì nhánh ấy thoát TRƯỚC khi mở CSDL; `DATABASE_URL` trỏ vào một
    cổng không ai nghe để dù nhánh ấy có hỏng, tiến trình con cũng không với
    tới được CSDL nào của máy.
    """
    import subprocess

    from scripts.setup import demo_seed

    moi_truong = {**os.environ, "PYTHONUTF8": "1", "GCP_PROJECT_ID": "test",
                  "DATABASE_URL": "postgresql://khong:khong@127.0.0.1:1/khong_co"}
    kq = subprocess.run(
        [sys.executable, "-m", module, "--khong-co-co-nay"], cwd=ROOT, env=moi_truong,
        capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
    assert kq.returncode == demo_seed.MA_TU_CHOI, kq.stderr[-800:]
    assert "--khong-co-co-nay" in kq.stdout and "Chưa làm gì cả" in kq.stdout


# ─────────────── Nội dung: mỹ phẩm, đúng danh mục, đúng ranh giới agent ───────────────


def _danh_muc() -> dict:
    return json.loads(DANH_MUC_MAU.read_text(encoding="utf-8"))


def _gia(so: int) -> str:
    return f"{so:,}".replace(",", ".") + "đ"


def test_san_pham_va_don_hang_trong_kich_ban_co_that_trong_danh_muc_mau():
    from scripts.setup import demo_seed

    dm = _danh_muc()
    san_pham = {sp["ma"]: sp for sp in dm["san_pham"]}
    don = {d["ma"] for d in dm["don_hang"]}
    da_dung = set()
    for k in demo_seed.kich_ban():
        for luot in k.luot:
            assert luot.san_pham or luot.don_hang or k.ket_cuc == "escalated", (
                f"lượt «{luot.hoi}» không gắn mã hàng hay mã đơn nào trong danh mục mẫu")
            for ma in luot.san_pham:
                assert ma in san_pham, f"mã {ma} không có trong catalog.example.json"
                assert san_pham[ma]["ten"] in luot.dap, (
                    f"câu trả lời không gọi đúng tên của {ma}: {luot.dap}")
                da_dung.add(ma)
            for ma in luot.don_hang:
                assert ma in don and ma in luot.hoi and ma in luot.dap
            # Giá nói ra phải là giá của chính món đang nói tới.
            gia_hop_le = {_gia(san_pham[ma]["gia"]) for ma in luot.san_pham}
            for gia in re.findall(r"\d{1,3}(?:\.\d{3})+đ", luot.dap):
                assert gia in gia_hop_le, f"giá {gia} không phải giá trong danh mục: {luot.dap}"
    assert len(da_dung) >= 3


def test_khong_con_tan_du_noi_that():
    from scripts.setup import demo_seed

    tan_du = ("ghế", "bàn nâng", "đèn", "desk pro", "lumen", "công thái học", "piston")
    for k in demo_seed.kich_ban():
        for luot in k.luot:
            chu = f"{luot.hoi} {luot.dap}".lower()
            assert not [t for t in tan_du if t in chu], chu


def test_can_cu_trich_dan_la_tai_lieu_co_that_trong_kho_tri_thuc_mau():
    """`messages.sources` là TÊN tài liệu — tên bịa thì màn hình trích một nguồn không tồn tại."""
    from scripts.setup import demo_seed

    co = {p.stem for p in TRI_THUC_MAU.glob("*.md")}
    da_trich = {ten for k in demo_seed.kich_ban() for luot in k.luot for ten in luot.can_cu}
    assert da_trich and da_trich <= co, da_trich - co


def test_kich_ban_khop_ranh_gioi_cua_agent():
    """
    Dữ liệu mẫu không được trình diễn một agent mà sáu lớp lưới không cho
    phép tồn tại: tự trả lời câu y tế, gọi tên bệnh, hay hứa chuyển người
    rồi vẫn để hội thoại ở chế độ tự động.
    """
    from agent.ai_agent import agent as nao
    from scripts.setup import demo_seed

    kb = demo_seed.kich_ban()
    ly_do_y_te = 0
    for k in kb:
        cuoi = k.luot[-1]
        for luot in k.luot:
            assert nao._chan_doan_y_te(luot.dap) is None, luot.dap
        if k.ket_cuc != "escalated":
            for luot in k.luot:
                assert nao._bat_buoc_chuyen(luot.hoi) is None, (
                    f"«{luot.hoi}» là câu mã BUỘC chuyển người, không thể có kết cục {k.ket_cuc}")
                assert not nao._promises_handoff(luot.dap), luot.dap
                assert not nao._stalls(luot.dap), luot.dap
            continue
        buoc = nao._bat_buoc_chuyen(cuoi.hoi)
        if buoc:
            ly_do_y_te += 1
            assert (k.luoi, k.ly_do_chuyen) == ("bat_buoc_chuyen", buoc)
        else:
            assert nao._promises_handoff(cuoi.dap), (
                f"kịch bản chuyển người mà không lưới nào giải thích được: {cuoi.hoi}")
            assert k.ly_do_chuyen
    # Có cả hai ranh giới: y tế / bệnh da (mã buộc chuyển) và ngoài thẩm quyền.
    assert ly_do_y_te >= 2
    assert sum(1 for k in kb if k.ket_cuc == "escalated") > ly_do_y_te

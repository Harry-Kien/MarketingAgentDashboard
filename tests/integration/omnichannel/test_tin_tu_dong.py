"""
Tin nhắn tự động (agent/omnichannel/automation/tin_tu_dong.py) — BA-AI-06.

Canh các chốt nghiệp vụ:
  1. thứ tự ưu tiên Từ khóa > Ngoài giờ > Chào mừng, mỗi tin khách tối đa MỘT tin tự động;
  2. phối hợp AI Agent toàn cục: AI bật → tạm ngừng toàn bộ 4 loại (tin vào, vòng nền Vắng mặt,
     hủy job `ttd:*` đang chờ trong outbox, chặn race ở delivery_guard), kể cả khi kênh tắt hoặc
     hội thoại đang mode='human'; AI tắt → tự khôi phục theo cờ `bat` đã lưu, không đổi cờ `bat`,
     không gửi bù lượt chờ cũ; không còn `tra_loi_thay_ai` / `ai_nhuong`;
  3. phân biệt hội thoại chỉ mới chuyển sang `mode='human'` khi AI tắt (chưa có tin nhân viên)
     với hội thoại nhân viên đã thật sự trả lời (`da_co_nv_nhan`) và nhân viên vừa nhắn 30 phút;
  4. đối tượng nhận, khung giờ tùy chỉnh (bao gồm qua nửa đêm UTC+7), tần suất gửi và
     chặn cấu hình mâu thuẫn (422);
  5. loại trừ tuyệt đối nhóm Zalo, Phòng thử, bình luận; cửa sổ 24 giờ; cụm cấm quảng cáo;
  6. đi qua outbox, vai `system` (không tính phản hồi đầu SLA), nhãn «Tin tự động»;
  7. migration 0078 & 0088 chạy lại không nhân bản, bảo toàn quy tắc tự động trên main;
  8. giao diện `cc-tin-tu-dong` giữ nguyên `15-tu-dong.js`, hiện banner trạng thái AI, không còn
     `tra_loi_thay_ai`, đóng gói vào cả `app.js` và `app-erpnext.js`.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.omnichannel.automation import tin_tu_dong as ttd
from agent.omnichannel.automation.tin_tu_dong import MucTin, NguCanhTin
from tests.conftest import nguoi_thu

ROOT = Path(__file__).resolve().parents[3]
MIGRATION_0078 = ROOT / "agent" / "migrations" / "versions" / "0078_tin_nhan_tu_dong.sql"
MIGRATION_0088 = ROOT / "agent" / "migrations" / "versions" / "0088_hoan_thien_tin_nhan_tu_dong.sql"


# ============================================================ quyết định (thuần)

def _m(id_, loai, **k) -> MucTin:
    return MucTin(id=id_, loai=loai, ten=k.pop("ten", id_), noi_dung=k.pop("noi_dung", "Dạ"), **k)


def _nc(**k) -> NguCanhTin:
    mac_dinh = dict(
        conversation_id="c1",
        kenh="facebook",
        van_ban="shop ơi giá ship bao nhiêu",
        trong_gio=False,
        tin_dau=True,
        ai_phu_trach=False,
        ai_toan_cuc_bat=False,
        cho_nguoi=False,
        contact_id="k1",
        tin_khach_id="t1",
        dot_nghi="2026-12-08T08:00",
    )
    mac_dinh.update(k)
    return NguCanhTin(**mac_dinh)


BA_LOAI = [
    _m("chao", "chao_mung"),
    _m("ngoai", "ngoai_gio"),
    _m("ship", "tu_khoa", tu_khoa=("ship",)),
]


def test_uu_tien_tu_khoa_roi_ngoai_gio_roi_chao_mung():
    qd = ttd.quyet_dinh(BA_LOAI, _nc())
    assert qd.gui is not None and qd.gui.id == "ship"
    bo = {m.id: ly_do for m, ly_do, _k in qd.bo_qua}
    assert set(bo) == {"chao", "ngoai"}
    assert all("tối đa một tin tự động" in x for x in bo.values())
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo"))
    assert qd.gui is not None and qd.gui.id == "ngoai"
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo", trong_gio=True))
    assert qd.gui is not None and qd.gui.id == "chao" and qd.bo_qua == []


def test_cung_loai_theo_thu_tu_roi_luc_tao():
    ds = [_m("b", "tu_khoa", tu_khoa=("ship",), thu_tu=20),
          _m("a", "tu_khoa", tu_khoa=("ship",), thu_tu=10)]
    assert ttd.quyet_dinh(ds, _nc()).gui.id == "a"
    ds = [_m("b", "tu_khoa", tu_khoa=("ship",), tao_luc="2"),
          _m("a", "tu_khoa", tu_khoa=("ship",), tao_luc="1")]
    assert ttd.quyet_dinh(ds, _nc()).gui.id == "a"


def test_cau_da_gui_thi_cau_ke_tiep_duoc_xet_va_khong_ghi_nhieu():
    nc = _nc(van_ban="alo")
    k_ngoai = ttd.khoa(BA_LOAI[1], nc)
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo", da_gui=frozenset({k_ngoai})))
    assert qd.gui is not None and qd.gui.id == "chao"
    assert [m.id for m, *_ in qd.bo_qua] == []


def test_tu_khoa_mot_lan_moi_24_gio_moi_hoi_thoai():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(gui_24h_gan_day=frozenset({"ship"})))
    assert qd.gui is not None and qd.gui.id == "ngoai"


def test_ai_bat_tam_ngung_toan_bo():
    for nc in (_nc(ai_toan_cuc_bat=True), _nc(ai_phu_trach=True)):
        qd = ttd.quyet_dinh(BA_LOAI, nc)
        assert qd.gui is None
        assert len(qd.bo_qua) == 3
        assert all("AI Agent đang bật" in ly for _m2, ly, _k in qd.bo_qua)
    assert ttd.ly_do_khong_gui(_m("v", "vang_mat"), _nc(ai_toan_cuc_bat=True)) is not None


def test_cho_nhan_vien_chi_con_cau_bao_vang():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(cho_nguoi=True))
    assert qd.gui is not None and qd.gui.id == "ngoai"
    bo = {m.id: ly for m, ly, _k in qd.bo_qua}
    assert "nhân viên" in bo["ship"] and "nhân viên" in bo["chao"]


def test_nhan_vien_vua_nhan_thi_khong_loai_nao_gui():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(nhan_vien_vua_nhan=True))
    assert qd.gui is None and len(qd.bo_qua) == 3
    assert ttd.ly_do_khong_gui(_m("v", "vang_mat"), _nc(nhan_vien_vua_nhan=True, cho_nguoi=True))


def test_loai_tru_tuyet_doi_thang_moi_thu():
    for ly in ("hội thoại nhóm — máy không nói vào nhóm", "hội thoại Phòng thử"):
        ds = [_m("ship", "tu_khoa", tu_khoa=("ship",))]
        qd = ttd.quyet_dinh(ds, _nc(loai_tru=ly))
        assert qd.gui is None and qd.bo_qua[0][1] == ly


def test_kenh_va_khung_gio():
    ds = [
        _m("zl", "chao_mung", kenh=("zalo_personal",), thu_tu=10),
        _m("moi", "chao_mung", doi_tuong="khach_moi", thu_tu=20),
        _m("cu", "tu_khoa", tu_khoa=("ship",), doi_tuong="khach_cu"),
    ]
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo", la_khach_cu=False)).gui.id == "moi"
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo", la_khach_cu=True)).gui is None
    assert ttd.quyet_dinh(ds, _nc(van_ban="ship", la_khach_cu=True)).gui.id == "cu"
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo", kenh="zalo_personal")).gui.id == "zl"


def test_khung_thoi_gian_tuy_chinh_cung_ngay_va_qua_nua_dem():
    from agent.operations.lich_lam_viec import VN

    # Thứ Sáu = weekday 4 (2026-12-11 là Thứ Sáu), Thứ Bảy = 5 (2026-12-12).
    t_fri_10 = datetime(2026, 12, 11, 10, 0, tzinfo=VN)
    t_fri_2230 = datetime(2026, 12, 11, 22, 30, tzinfo=VN)
    t_sat_0300 = datetime(2026, 12, 12, 3, 0, tzinfo=VN)
    t_sat_0700 = datetime(2026, 12, 12, 7, 0, tzinfo=VN)
    t_sun_0300 = datetime(2026, 12, 13, 3, 0, tzinfo=VN)

    # Cùng ngày: 08:00 → 17:30 Thứ Hai–Thứ Sáu (0..4)
    assert ttd.khop_khung_tuy_chinh("08:00", "17:30", [0, 1, 2, 3, 4], t_fri_10) is True
    assert ttd.khop_khung_tuy_chinh("08:00", "17:30", [0, 1, 2, 3, 4], t_fri_2230) is False

    # Qua nửa đêm: 22:00 → 07:00 chỉ chọn Thứ Sáu (4)
    assert ttd.khop_khung_tuy_chinh("22:00", "07:00", [4], t_fri_2230) is True
    assert ttd.khop_khung_tuy_chinh("22:00", "07:00", [4], t_sat_0300) is True
    assert ttd.khop_khung_tuy_chinh("22:00", "07:00", [4], t_sat_0700) is False
    assert ttd.khop_khung_tuy_chinh("22:00", "07:00", [4], t_sun_0300) is False

    # Cùng một ca qua nửa đêm (22:30 Thứ Sáu và 03:00 Thứ Bảy) mang CÙNG khóa đợt nghỉ.
    assert ttd.dot_tuy_chinh("22:00", "07:00", t_fri_2230) == ttd.dot_tuy_chinh("22:00", "07:00", t_sat_0300)
    assert ttd.dot_tuy_chinh("22:00", "07:00", t_fri_2230) == "tc:2026-12-11:22:00-07:00"

    # Kiểm tra qua UTC cũng tự đổi đúng về UTC+7.
    t_utc = t_sat_0300.astimezone(timezone.utc)
    assert ttd.khop_khung_tuy_chinh("22:00", "07:00", [4], t_utc) is True


def test_tu_khoa_khong_phan_biet_dau_va_hoa():
    assert ttd.khop_tu_khoa(["phí ship"], "PHI SHIP bao nhieu a")
    assert not ttd.khop_tu_khoa(["", "  "], "bất kỳ")


def test_khoa_idempotency_dung_dinh_nghia_mot_lan():
    nc = _nc()
    chao, ngoai, ship = BA_LOAI
    # Chào mừng (mặc định 1 lần mỗi khách): đổi hội thoại vẫn cùng khoá.
    assert ttd.khoa(chao, nc) == ttd.khoa(chao, _nc(conversation_id="c2"))
    assert ttd.khoa(chao, _nc(contact_id=None)) != ttd.khoa(chao, _nc(contact_id=None, conversation_id="c2"))
    # Chào mừng đặt tần suất 1 lần mỗi hội thoại: đổi hội thoại → khác khoá.
    chao_ht = _m("chao2", "chao_mung", tan_suat="mot_lan_hoi_thoai")
    assert ttd.khoa(chao_ht, nc) != ttd.khoa(chao_ht, _nc(conversation_id="c2"))
    # Ngoài giờ (1 lần mỗi đợt nghỉ): đổi đợt nghỉ → khác khoá; cùng đợt nghỉ → cùng khoá.
    assert ttd.khoa(ngoai, nc) != ttd.khoa(ngoai, _nc(dot_nghi="2026-12-09T08:00"))
    assert ttd.khoa(ngoai, nc) == ttd.khoa(ngoai, _nc(tin_khach_id="t2"))
    # Từ khóa (1 lần mỗi 24h): mỗi tin khách một khoá idempotency.
    assert ttd.khoa(ship, nc) != ttd.khoa(ship, _nc(tin_khach_id="t2"))
    for m in BA_LOAI:
        assert ttd.loai_tu_khoa_idempotency(ttd.khoa(m, nc)) == m.loai
    assert ttd.loai_tu_khoa_idempotency(ttd.khoa_vang_mat("c1", "t1")) == "vang_mat"
    assert ttd.loai_tu_khoa_idempotency("tu_dong:abc") is None
    assert ttd.loai_tu_khoa_idempotency(None) is None


def test_chon_vang_mat_theo_so_phut_va_kenh():
    ds = [
        _m("lau", "vang_mat", so_phut=30, thu_tu=1),
        _m("nhanh", "vang_mat", so_phut=5, thu_tu=2, doi_tuong="khach_moi"),
        _m("zl", "vang_mat", so_phut=1, kenh=("zalo_personal",), thu_tu=0),
    ]
    assert ttd.chon_vang_mat(ds, "facebook", 3) is None
    assert ttd.chon_vang_mat(ds, "facebook", 6, la_khach_cu=False).id == "nhanh"
    assert ttd.chon_vang_mat(ds, "facebook", 6, la_khach_cu=True) is None
    assert ttd.chon_vang_mat(ds, "facebook", 40).id == "lau"
    assert ttd.chon_vang_mat(ds, "zalo_personal", 2).id == "zl"
    assert ttd.chon_vang_mat(ds, "facebook", 40, trong_gio=False) is None


def test_chuan_hoa_luc_luu():
    kenh = ("facebook", "zalo_personal", "telegram")
    for payload, mau_loi in (
        ({"loai": "chao_mung", "ten": "x", "noi_dung": "Serum này đặc trị mụn ạ"}, "cấm"),
        ({"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "tu_khoa": [" "]}, "từ khóa"),
        ({"loai": "chao_mung", "ten": "x", "noi_dung": "Dạ", "kenh": ["tiktok"]}, "kênh"),
        ({"loai": "gui_mau", "ten": "x", "noi_dung": "Dạ"}, "loại"),
        ({"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "tu_khoa": ["ship"], "tra_loi_thay_ai": True}, "Trả lời thay AI"),
        ({"loai": "chao_mung", "ten": "x", "noi_dung": "Dạ", "doi_tuong": "khach_cu"}, "Khách hàng cũ"),
        ({"loai": "ngoai_gio", "ten": "x", "noi_dung": "Dạ", "khung_gio": "moi_luc"}, "Luôn trả lời"),
        ({"loai": "ngoai_gio", "ten": "x", "noi_dung": "Dạ", "khung_gio": "trong_gio"}, "Trong giờ"),
        ({"loai": "vang_mat", "ten": "x", "noi_dung": "Dạ", "khung_gio": "ngoai_gio"}, "Ngoài giờ"),
        ({"loai": "vang_mat", "ten": "x", "noi_dung": "Dạ", "khung_gio": "moi_luc"}, "Luôn trả lời"),
        ({"loai": "chao_mung", "ten": "x", "noi_dung": "Dạ", "tan_suat": "moi_dot_nghi"}, "tần suất"),
        ({"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "tu_khoa": ["a"], "tan_suat": "moi_luot_cho"}, "tần suất"),
        ({"loai": "ngoai_gio", "ten": "x", "noi_dung": "Dạ", "tan_suat": "moi_luot_cho"}, "tần suất"),
        ({"loai": "vang_mat", "ten": "x", "noi_dung": "Dạ", "tan_suat": "moi_dot_nghi"}, "tần suất"),
        ({"loai": "ngoai_gio", "ten": "x", "noi_dung": "Dạ", "khung_gio": "tuy_chinh",
          "gio_bat_dau": "22:00", "gio_ket_thuc": "22:00", "ngay_trong_tuan": [0]}, "trùng nhau"),
        ({"loai": "ngoai_gio", "ten": "x", "noi_dung": "Dạ", "khung_gio": "tuy_chinh",
          "gio_bat_dau": "22:00", "gio_ket_thuc": "07:00", "ngay_trong_tuan": []}, "ngày"),
    ):
        with pytest.raises(ttd.TinTuDongHong, match=mau_loi):
            ttd.chuan_hoa(payload, kenh_hop_le=kenh)

    assert ttd.chuan_hoa(
        {"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "bat": False}, kenh_hop_le=kenh
    )["tu_khoa"] == []

    tc = ttd.chuan_hoa(
        {
            "loai": "ngoai_gio",
            "ten": "  Ca   đêm ",
            "noi_dung": "Dạ shop nghỉ từ 22h đến 7h sáng ạ.",
            "doi_tuong": "tat_ca",
            "khung_gio": "tuy_chinh",
            "gio_bat_dau": "22:00",
            "gio_ket_thuc": "07:00",
            "ngay_trong_tuan": [4, 5, 4],
            "tan_suat": "moi_dot_nghi",
            "kenh": ["facebook", "telegram", "facebook"],
        },
        kenh_hop_le=kenh,
    )
    assert tc["ten"] == "Ca đêm"
    assert tc["kenh"] == ["facebook", "telegram"]
    assert tc["ngay_trong_tuan"] == [4, 5]
    assert tc["tra_loi_thay_ai"] is False


def test_tin_tu_dong_hien_nhan_trong_hoi_thoai():
    from agent.api.omnichannel.inbox import tac_gia
    tg = tac_gia({"role": "system", "client_idempotency_key": "ttd:chao_mung:k1"})
    assert tg["tin_tu_dong"] == "chao_mung" and tg["ten"] == "Tin tự động · Chào mừng"
    tg = tac_gia({"role": "system", "client_idempotency_key": "thong_bao_ai:c1"})
    assert tg["tin_tu_dong"] is None
    assert tac_gia({"role": "customer", "client_idempotency_key": "ttd:chao_mung:k1"})["tin_tu_dong"] is None
    js = (ROOT / "dashboard" / "src" / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
    assert 'm.role === "system" && tg.tin_tu_dong' in js


def test_chi_mot_cho_goi_va_khong_con_quy_tac_tu_dong():
    """Một chỗ gọi duy nhất, không còn Quy tắc tự động phía trước, không còn nhánh `ai_nhuong`."""
    src = (ROOT / "agent/omnichannel/inbox/xu_ly_tin_vao.py").read_text(encoding="utf-8")
    assert src.count("tin_tu_dong.chay_tin_khach(") == 1
    assert re.search(r"\btu_dong\.chay_tin_khach", src) is None
    i = src.index("tin_tu_dong.chay_tin_khach(")
    assert src.index("agent_bat.agent_duoc_tra_loi(") < i
    assert "ai_nhuong" not in src


def test_vong_vang_mat_duoc_dung_trong_lifespan():
    src = (ROOT / "agent" / "main.py").read_text(encoding="utf-8")
    assert "_nen(_tin_tu_dong.vang_mat_loop(" in src
    assert "app.include_router(tin_tu_dong_router)" in src
    # Đã gỡ router Quy tắc tự động khỏi app.
    assert re.search(r"\btu_dong_router\b", src) is None
    assert not (ROOT / "agent/omnichannel/automation/tu_dong.py").exists()
    assert not (ROOT / "agent/api/operations/tu_dong_api.py").exists()


# ============================================================ chạy (Postgres thật)

async def _mo(url: str, *, ai_bat: bool = False):
    from agent import db, runtime
    from agent.migrations.runner import apply_all

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps,
                                  decoder=json.loads, schema="pg_catalog")

    db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
    async with db._pool.acquire() as conn:
        await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
        await apply_all(conn)
        await conn.execute(
            "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi, sua_luc) "
            "VALUES ('enabled', $1::jsonb, 'kt', now() - interval '2 hours') "
            "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri, sua_luc = EXCLUDED.sua_luc",
            ai_bat,
        )
        tk = await conn.fetchval(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('facebook','fb','active','fb-1') RETURNING id")
        kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Chị Lan') RETURNING id")
        d = await conn.fetchval(
            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
            "VALUES ($1,$2,'k1') RETURNING id", kh, tk)
        cid = await conn.fetchval(
            "INSERT INTO conversations (account_id, channel, external_id, customer_ref, "
            "customer_name, contact_id, contact_point_id) "
            "VALUES ($1,'facebook','k1','k1','Chị Lan',$2,$3) RETURNING id", tk, kh, d)
        tin = await conn.fetchval(
            "INSERT INTO messages (conversation_id, role, content) VALUES ($1,'customer','alo') "
            "RETURNING id", cid)
    await runtime.dong_bo()
    return db, tk, cid, tin


async def _dong(db):
    from agent import runtime

    await db._pool.close()
    db._pool = None
    runtime.STATE["enabled"] = runtime.MAC_DINH["enabled"]


async def _v(db, sql, *a):
    r = await db.fetchrow(sql, *a)
    return next(iter(r.values())) if r else None


async def _tin(db, loai, noi_dung="Dạ shop chào chị ạ.", **k):
    khung = k.get("khung_gio", ttd.KHUNG_GIO_MAC_DINH[loai])
    tan_suat = k.get("tan_suat", ttd.TAN_SUAT_MAC_DINH[loai])
    return await _v(
        db,
        "INSERT INTO tin_tu_dong (loai, ten, noi_dung, tu_khoa, kenh, doi_tuong, "
        "khung_gio, gio_bat_dau, gio_ket_thuc, ngay_trong_tuan, tan_suat, so_phut, bat) "
        "VALUES ($1,$2,$3,$4::text[],$5::text[],$6,$7,$8,$9,$10::smallint[],$11,$12,$13) RETURNING id",
        loai,
        k.get("ten", loai),
        noi_dung,
        k.get("tu_khoa", []),
        k.get("kenh", []),
        k.get("doi_tuong", "tat_ca"),
        khung,
        k.get("gio_bat_dau"),
        k.get("gio_ket_thuc"),
        k.get("ngay_trong_tuan", []),
        tan_suat,
        k.get("so_phut", 10),
        k.get("bat", True),
    )


def _msg(tk, text="alo"):
    return SimpleNamespace(channel="facebook", text=text, account_id=tk, conversation_ref="k1")


class _Kenh:
    def __init__(self):
        self.duoc = True

    async def can_send_now(self, _ref):
        return self.duoc


@pytest.fixture
def gio_lam(monkeypatch):
    from agent.operations import gio_lam_viec
    trong = {"v": True}
    monkeypatch.setattr(gio_lam_viec, "dang_trong_gio", lambda *a, **k: trong["v"])
    return trong


@pytest.fixture
def kenh(monkeypatch):
    from agent.channels import registry
    k = _Kenh()

    async def lay(_id):
        return k
    monkeypatch.setattr(registry, "get_for_account", lay)
    return k


def test_chao_mung_qua_outbox_mot_lan_moi_khach(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "chao_mung")
            kq1 = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            kq2 = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            job = await db.fetch("SELECT idempotency_key FROM outbox_jobs WHERE conversation_id=$1", cid)
            tin_ra = await db.fetch("SELECT role, content, client_idempotency_key FROM messages "
                                    "WHERE conversation_id=$1 AND role <> 'customer'", cid)
            lan = await db.fetch("SELECT ket_qua, khoa FROM tin_tu_dong_lan_gui")
            return kq1, kq2, job, tin_ra, lan
        finally:
            await _dong(db)

    kq1, kq2, job, tin_ra, lan = asyncio.run(chay())
    assert kq1.da_gui and kq1.loai == "chao_mung" and not kq2.da_gui
    assert len(job) == 1 and job[0]["idempotency_key"].startswith("ttd:chao_mung:")
    assert [(r["role"], r["content"]) for r in tin_ra] == [("system", "Dạ shop chào chị ạ.")]
    assert tin_ra[0]["client_idempotency_key"].startswith("ttd:chao_mung:")
    assert [r["ket_qua"] for r in lan] == ["da_gui"]


def test_ngoai_gio_mot_lan_moi_dot_nghi_va_ai_bat_tam_ngung(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        from agent import runtime

        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=True)
        try:
            tid = await _tin(db, "ngoai_gio", "Dạ shop nghỉ rồi, 8 giờ sáng mai em trả lời chị ạ.")
            gio_lam["v"] = False
            # Khi AI toàn cục bật: tạm ngừng hoàn toàn dù ai_phu_trach=False (kênh tắt/human),
            # giữ nguyên cờ `bat = True` của mẫu.
            luc_ai_bat = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            bat_sau_ai = await _v(db, "SELECT bat FROM tin_tu_dong WHERE id=$1", tid)
            # Tắt AI → tự khôi phục gửi tin mới, 1 lần mỗi đợt nghỉ.
            await runtime.luu({"enabled": False}, boi="kt")
            a = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            b = await ttd.chay_tin_khach(_msg(tk, "còn đó không"), cid, ai_phu_trach=False)
            so = await _v(db, "SELECT count(*) FROM outbox_jobs WHERE conversation_id=$1", cid)
            return luc_ai_bat, bat_sau_ai, a, b, so
        finally:
            await _dong(db)

    luc_ai_bat, bat_sau_ai, a, b, so = asyncio.run(chay())
    assert not luc_ai_bat.da_gui and bat_sau_ai is True
    assert a.da_gui and not b.da_gui and so == 1


def test_ai_bat_huy_tin_tu_dong_cho_gui_trong_outbox_va_giu_thong_bao_bat_buoc(
    csdl_kiem_thu, gio_lam, kenh
):
    async def chay():
        from agent import runtime
        from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository
        from agent.omnichannel.outbox.outbox import PostgresOutboxRepository

        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "chao_mung", "Dạ shop chào chị ạ.")
            kq = await ttd.chay_tin_khach(_msg(tk), cid, tin_khach_id=tin)
            assert kq.da_gui
            await OutboundService(PostgresOutboundRepository()).queue_text(
                conversation_id=cid,
                role="system",
                text="Em đang chuyển nhân viên hỗ trợ chị ngay ạ.",
                idempotency_key=f"handover:{cid}:v1",
            )
            # Bật AI Agent → hủy ngay job `ttd:*`, giữ nguyên job `handover:*`.
            await runtime.luu({"enabled": True}, boi="kt")
            jobs = await db.fetch(
                "SELECT idempotency_key, status, last_error FROM outbox_jobs "
                "WHERE conversation_id=$1 ORDER BY created_at",
                cid,
            )
            lan = await db.fetchrow(
                "SELECT ket_qua, ly_do FROM tin_tu_dong_lan_gui ORDER BY id DESC LIMIT 1"
            )
            # Chốt thứ hai `delivery_guard` cho job `ttd:*` đang ở trạng thái processing.
            repo = PostgresOutboxRepository()
            truoc = await repo.claim(worker_id="w-test", limit=10)
            for j in truoc:
                await repo.mark_sent(j.id, {"detail": "ok"})
            q2 = await OutboundService(PostgresOutboundRepository()).queue_text(
                conversation_id=cid,
                role="system",
                text="Tin tự động đang kẹt processing",
                idempotency_key=f"ttd:tu_khoa:race:{cid}",
            )
            claimed = await repo.claim(worker_id="w-test", limit=10)
            ttd_job = next(j for j in claimed if j.id == q2.job_id)
            async with repo.delivery_guard(ttd_job) as duoc:
                pass
            st_race = await db.fetchrow(
                "SELECT status, last_error FROM outbox_jobs WHERE id=$1", q2.job_id
            )
            return jobs, lan, duoc, st_race
        finally:
            await _dong(db)

    jobs, lan, duoc, st_race = asyncio.run(chay())
    theo_key = {r["idempotency_key"]: (r["status"], r["last_error"]) for r in jobs}
    ttd_key = next(k for k in theo_key if k.startswith("ttd:chao_mung:"))
    ho_key = next(k for k in theo_key if k.startswith("handover:"))
    assert theo_key[ttd_key] == ("cancelled", "ai_agent_enabled")
    assert theo_key[ho_key] == ("pending", None)
    assert lan["ket_qua"] == "bo_qua" and "AI Agent đang bật" in lan["ly_do"]
    assert duoc is False
    assert (st_race["status"], st_race["last_error"]) == ("cancelled", "ai_agent_enabled")


def test_ai_tat_khong_gui_bu_vang_mat_cu_nhung_gui_luot_moi(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        from agent import runtime

        db, tk, cid, tin_cu = await _mo(csdl_kiem_thu, ai_bat=True)
        try:
            await _tin(db, "vang_mat", "Dạ nhân viên đang bận, chị chờ em chút ạ.", so_phut=10)
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            await db.execute(
                "UPDATE messages SET created_at = now() - interval '20 minutes' WHERE id=$1",
                tin_cu,
            )
            khi_bat = await ttd.quet_vang_mat()
            # Tắt AI lúc này: lượt chờ phát sinh trước mốc tắt AI KHÔNG được gửi bù.
            await runtime.luu({"enabled": False}, boi="kt")
            sau_tat_khong_bu = await ttd.quet_vang_mat()
            # Lượt chờ mới phát sinh SAU mốc tắt AI → được gửi bình thường.
            await db.execute(
                "UPDATE cau_hinh_agent SET sua_luc = now() - interval '30 minutes' WHERE khoa = 'enabled'"
            )
            sau_luot_moi = await ttd.quet_vang_mat()
            return khi_bat, sau_tat_khong_bu, sau_luot_moi
        finally:
            await _dong(db)

    assert asyncio.run(chay()) == (0, 0, 1)


def test_tu_khoa_chay_khi_ai_tat_va_khong_lap_trong_24_gio(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "tu_khoa", "Dạ phí ship 30.000đ ạ.", tu_khoa=["ship"])
            # Dù AI tắt đẩy hội thoại sang mode='human', chưa có tin nhân viên nên
            # tin thứ 2 khớp từ khóa vẫn gửi được; lặp lại trong 24h không gửi lại.
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            a = await ttd.chay_tin_khach(_msg(tk, "phi SHIP sao a"), cid, tin_khach_id=tin)
            tin2 = await _v(
                db, "INSERT INTO messages (conversation_id, role, content) "
                "VALUES ($1,'customer','ship nhanh không') RETURNING id", cid,
            )
            b = await ttd.chay_tin_khach(_msg(tk, "ship nhanh không"), cid, tin_khach_id=tin2)
            so = await _v(db, "SELECT count(*) FROM outbox_jobs WHERE conversation_id=$1", cid)
            return a, b, so
        finally:
            await _dong(db)

    a, b, so = asyncio.run(chay())
    assert a.da_gui and not b.da_gui and so == 1


@pytest.mark.parametrize("cach", ["nhom", "phong_thu"])
def test_nhom_zalo_va_phong_thu_khong_bao_gio_gui(csdl_kiem_thu, gio_lam, kenh, cach):
    async def chay():
        from agent.channels.base import THREAD_NHOM

        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "chao_mung")
            await _tin(db, "tu_khoa", tu_khoa=["alo"])
            if cach == "nhom":
                await db.execute("UPDATE conversations SET thread_type=$2 WHERE id=$1",
                                 cid, int(THREAD_NHOM))
            else:
                await db.execute("UPDATE conversations SET nen_tang='phong_thu' WHERE id=$1", cid)
            kq = await ttd.chay_tin_khach(_msg(tk), cid, tin_khach_id=tin)
            so = await _v(db, "SELECT count(*) FROM outbox_jobs")
            lan = await db.fetch("SELECT ket_qua, ly_do FROM tin_tu_dong_lan_gui")
            return kq, so, lan
        finally:
            await _dong(db)

    kq, so, lan = asyncio.run(chay())
    assert not kq.da_gui and so == 0
    assert lan and all(r["ket_qua"] == "bo_qua" for r in lan)
    assert all(("nhóm" if cach == "nhom" else "Phòng thử") in r["ly_do"] for r in lan)


def test_ngoai_cua_so_24_gio_thi_bo_qua_co_ly_do(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "chao_mung")
            kenh.duoc = False
            kq = await ttd.chay_tin_khach(_msg(tk), cid, tin_khach_id=tin)
            return kq, await _v(db, "SELECT count(*) FROM outbox_jobs"), \
                await db.fetchrow("SELECT ket_qua, ly_do FROM tin_tu_dong_lan_gui")
        finally:
            await _dong(db)

    kq, so, lan = asyncio.run(chay())
    assert not kq.da_gui and so == 0
    assert lan["ket_qua"] == "bo_qua" and "24 giờ" in lan["ly_do"]


def test_noi_dung_bi_sua_thanh_cau_cam_thi_hong_va_bao(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "chao_mung", "Serum này đặc trị mụn ạ")
            kq = await ttd.chay_tin_khach(_msg(tk), cid, tin_khach_id=tin)
            return kq, await _v(db, "SELECT count(*) FROM outbox_jobs"), \
                await _v(db, "SELECT ket_qua FROM tin_tu_dong_lan_gui"), \
                await _v(db, "SELECT count(*) FROM events WHERE kind='tin_tu_dong.loi'")
        finally:
            await _dong(db)

    kq, so, ket_qua, loi = asyncio.run(chay())
    assert not kq.da_gui and so == 0 and ket_qua == "hong" and loi == 1


def test_cho_nhan_vien_va_nhan_vien_vua_nhan(csdl_kiem_thu, gio_lam, kenh):
    """Phân biệt hội thoại chỉ mới mode='human' (chưa có tin nhân viên) với nhân viên đã trả lời."""
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "tu_khoa", "Dạ ship 30k ạ.", tu_khoa=["ship"])
            await _tin(db, "ngoai_gio", "Dạ shop ngoài giờ làm việc ạ.")
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            # 1) Nhân viên đã nhắn cách đây 45 phút (>30 phút): `da_co_nv_nhan=True`, `nv_vua_nhan=False`
            #    → chặn Từ khóa/Chào mừng (nhân viên đang tiếp nhận), vẫn cho Ngoài giờ khi ngoài giờ.
            await db.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) "
                "VALUES ($1,'staff','em chào chị', now() - interval '45 minutes')", cid,
            )
            a = await ttd.chay_tin_khach(_msg(tk, "ship bao nhiêu"), cid, tin_khach_id=tin)
            ly_a = await _v(db, "SELECT ly_do FROM tin_tu_dong_lan_gui ORDER BY id DESC LIMIT 1")
            # 2) Nhân viên vừa nhắn (<30 phút): `nv_vua_nhan=True` → chặn CẢ Ngoài giờ.
            gio_lam["v"] = False
            await db.execute(
                "INSERT INTO messages (conversation_id, role, content) "
                "VALUES ($1,'staff','em đây ạ')", cid,
            )
            b = await ttd.chay_tin_khach(_msg(tk, "còn đó không"), cid, tin_khach_id=tin)
            ly_b = await _v(db, "SELECT ly_do FROM tin_tu_dong_lan_gui ORDER BY id DESC LIMIT 1")
            return a, ly_a, b, ly_b, await _v(db, "SELECT count(*) FROM outbox_jobs")
        finally:
            await _dong(db)

    a, ly_a, b, ly_b, so = asyncio.run(chay())
    assert not a.da_gui and "nhân viên" in ly_a
    assert not b.da_gui and "nhân viên" in ly_b and so == 0


def test_csdl_hong_khong_nem(monkeypatch):
    from agent import db, runtime

    async def hong(*_a, **_k):
        raise RuntimeError("mất kết nối")

    monkeypatch.setattr(db, "fetch", hong)
    monkeypatch.setattr(db, "log_event", hong)
    cu = runtime.STATE["enabled"]
    runtime.STATE["enabled"] = False
    try:
        kq = asyncio.run(ttd.chay_tin_khach(_msg("x"), "c", ai_phu_trach=False))
        assert not kq.da_gui
    finally:
        runtime.STATE["enabled"] = cu


def test_vang_mat_mot_lan_moi_luot_cho(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "vang_mat", "Dạ nhân viên đang bận, chị chờ em chút ạ.", so_phut=10)
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            await db.execute(
                "UPDATE messages SET created_at = now() - interval '15 minutes' WHERE id=$1", tin
            )
            gio_lam["v"] = False
            ngoai_gio = await ttd.quet_vang_mat()
            gio_lam["v"] = True
            a = await ttd.quet_vang_mat()
            b = await ttd.quet_vang_mat()
            job = await db.fetch("SELECT idempotency_key FROM outbox_jobs WHERE conversation_id=$1", cid)
            return ngoai_gio, a, b, job
        finally:
            await _dong(db)

    ngoai_gio, a, b, job = asyncio.run(chay())
    assert (ngoai_gio, a, b) == (0, 1, 0)
    assert len(job) == 1 and job[0]["idempotency_key"].startswith("ttd:vang_mat:")


def test_vang_mat_khong_gui_khi_chua_du_phut_hoac_nhan_vien_vua_nhan(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            await _tin(db, "vang_mat", so_phut=10)
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            await db.execute("UPDATE messages SET created_at = now() - interval '5 minutes' WHERE id=$1", tin)
            chua_du = await ttd.quet_vang_mat()
            await db.execute("UPDATE messages SET created_at = now() - interval '25 minutes' WHERE id=$1", tin)
            await db.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) "
                "VALUES ($1,'staff','dạ', now() - interval '28 minutes')", cid,
            )
            nv = await ttd.quet_vang_mat()
            return chua_du, nv
        finally:
            await _dong(db)

    assert asyncio.run(chay()) == (0, 0)


# ============================================================ migration 0078 & 0088

def test_migration_0078_chuyen_quy_tac_gui_mau_va_chay_lai_khong_nhan_ban(csdl_kiem_thu):
    async def chay():
        from agent.migrations.runner import apply_all
        conn = await asyncpg.connect(csdl_kiem_thu)
        try:
            await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
            await apply_all(conn)
            await conn.execute(
                "INSERT INTO tra_loi_nhanh (ma_tat, noi_dung) VALUES "
                "('ngoaigio','Dạ shop nghỉ rồi ạ.'), ('chao','Dạ chào chị ạ.'), ('ship','Dạ ship 30k ạ.')")
            them = ("INSERT INTO quy_tac_tu_dong (ten, su_kien, dieu_kien, hanh_dong, bat, thu_tu, "
                    "cho_ai_tra_loi) VALUES ($1,'tin_khach',$2::jsonb,$3::jsonb,$4,$5,$6)")
            qt = [
                ("Ngoài giờ", {"ngoai_gio": True},
                 [{"loai": "gui_mau", "ma_tat": "ngoaigio"}], True, 10, False),
                ("Chào", {"lan_dau": True, "kenh": ["facebook"]},
                 [{"loai": "gui_mau", "ma_tat": "chao"},
                  {"loai": "tao_viec", "tieu_de": "Chào khách mới"}], True, 20, True),
                ("Ship", {"chua_tu": ["ship", "phí ship"], "ngoai_gio": False},
                 [{"loai": "gui_mau", "ma_tat": "ship"}], True, 30, False),
                ("Mọi tin", {}, [{"loai": "gui_mau", "ma_tat": "chao"}], True, 40, False),
                ("Có thẻ", {"lan_dau": True, "nhan_hoi_thoai_co": ["x"]},
                 [{"loai": "gui_mau", "ma_tat": "chao"}], True, 50, False),
                ("Mẫu đã xoá", {}, [{"loai": "gui_mau", "ma_tat": "khongco"}], True, 60, False),
                ("Chỉ gắn thẻ", {}, [{"loai": "chuyen_nguoi", "ly_do": "x"}], True, 70, False),
            ]
            for ten, dk, hd, bat, tt, ai in qt:
                await conn.execute(them, ten, json.dumps(dk), json.dumps(hd), bat, tt, ai)
            await conn.execute(
                "INSERT INTO quy_tac_tu_dong (ten, su_kien, dieu_kien, hanh_dong, bat, thu_tu) "
                "VALUES ('Chuỗi','tin_khach', to_jsonb($1::text), to_jsonb($2::text), true, 80)",
                json.dumps({"ngoai_gio": True}), json.dumps([{"loai": "gui_mau", "ma_tat": "ngoaigio"}]))
            sql = MIGRATION_0078.read_text(encoding="utf-8")
            await conn.execute(sql)
            lan1 = await conn.fetch(
                "SELECT t.loai, t.noi_dung, t.bat, t.tu_khoa, t.kenh, t.khung_gio, "
                "t.tra_loi_thay_ai, t.ghi_chu, q.ten AS quy_tac "
                "FROM tin_tu_dong t JOIN quy_tac_tu_dong q ON q.id = t.nguon_quy_tac_id "
                "ORDER BY q.thu_tu")
            await conn.execute(sql)
            lan2 = await conn.fetchval("SELECT count(*) FROM tin_tu_dong")
            # Chạy lại 0088 idempotent → chuẩn hóa khung_gio và tắt tra_loi_thay_ai, giữ nguyên quy_tac_tu_dong.
            await conn.execute(MIGRATION_0088.read_text(encoding="utf-8"))
            so_qt = await conn.fetchval("SELECT count(*) FROM quy_tac_tu_dong")
            so_ttai = await conn.fetchval("SELECT count(*) FROM tin_tu_dong WHERE tra_loi_thay_ai")
            return lan1, lan2, so_qt, so_ttai
        finally:
            await conn.close()

    lan1, lan2, so_qt, so_ttai = asyncio.run(chay())
    assert len(lan1) == 6 and lan2 == 6
    assert so_qt == 8
    assert so_ttai == 0


# ============================================================ API

UID = "00000000-0000-0000-0000-000000000001"


def _app(url: str, nguoi: dict, *, ai_bat: bool = False) -> FastAPI:
    from agent import db, runtime
    from agent.api.operations.tin_tu_dong_api import router
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.migrations.runner import apply_all

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps,
                                  decoder=json.loads, schema="pg_catalog")

    @app.on_event("startup")
    async def _mo_app():
        db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
        async with db._pool.acquire() as conn:
            await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
            await apply_all(conn)
            await conn.execute(
                "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi, sua_luc) "
                "VALUES ('enabled', $1::jsonb, 'kt', now()) "
                "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri",
                ai_bat,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1,'kt','x','kt') ON CONFLICT DO NOTHING", UUID(UID))
        await runtime.dong_bo()

    @app.on_event("shutdown")
    async def _dong_app():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None
        runtime.STATE["enabled"] = runtime.MAC_DINH["enabled"]

    return app


QL = ("dinh_tuyen.doc", "dinh_tuyen.sua")
CHAO = {"loai": "chao_mung", "ten": "Chào khách mới", "noi_dung": "Dạ shop chào chị ạ."}


def test_api_tao_liet_ke_sua_sap_xep_xoa(csdl_kiem_thu):
    # Vẫn cho phép tạo/sửa/bật-tắt/sắp xếp tin tự động ngay cả khi AI Agent toàn cục đang bật.
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QL), ai_bat=True)) as k:
        r = k.post("/api/tin-tu-dong", json=CHAO)
        assert r.status_code == 201, r.text
        a = r.json()
        assert a["bat"] is True and a["doi_tuong"] == "tat_ca" and a["tan_suat"] == "mot_lan_khach"
        assert "tra_loi_thay_ai" not in a

        b_res = k.post("/api/tin-tu-dong", json={
            "loai": "ngoai_gio",
            "ten": "Ca đêm cuối tuần",
            "noi_dung": "Dạ shop nghỉ từ 22h đến 7h sáng ạ.",
            "doi_tuong": "khach_cu",
            "kenh": ["facebook", "zalo_oa"],
            "khung_gio": "tuy_chinh",
            "gio_bat_dau": "22:00",
            "gio_ket_thuc": "07:00",
            "ngay_trong_tuan": [4, 5],
            "tan_suat": "moi_dot_nghi",
        })
        assert b_res.status_code == 201, b_res.text
        b = b_res.json()
        assert b["gio_bat_dau"] == "22:00" and b["gio_ket_thuc"] == "07:00"
        assert b["ngay_trong_tuan"] == [4, 5]

        ds = k.get("/api/tin-tu-dong").json()
        assert ds["ai_dang_bat"] is True
        assert len(ds["tin"]) == 2
        assert ds["doi_tuong_theo_loai"]["chao_mung"] == ["tat_ca", "khach_moi"]
        assert ds["khung_gio_theo_loai"]["ngoai_gio"] == ["ngoai_gio", "tuy_chinh"]
        assert ds["khung_gio_theo_loai"]["vang_mat"] == ["trong_gio", "tuy_chinh"]

        # Toggle switch bằng PATCH /bat không làm mất cấu hình đã lưu.
        p = k.patch(f"/api/tin-tu-dong/{b['id']}/bat", json={"bat": False})
        assert p.status_code == 200 and p.json()["bat"] is False
        assert p.json()["gio_bat_dau"] == "22:00"

        r = k.put(f"/api/tin-tu-dong/{a['id']}", json={**CHAO, "bat": False})
        assert r.status_code == 200 and r.json()["bat"] is False

        # Bảo toàn API sap-xep trong cùng nhóm loại trên main.
        a2 = k.post("/api/tin-tu-dong", json={**CHAO, "ten": "Chào 2"}).json()
        assert k.post("/api/tin-tu-dong/sap-xep", json={"ids": [a2["id"], a["id"]]}).status_code == 200
        chao_list = [t["ten"] for t in k.get("/api/tin-tu-dong").json()["tin"] if t["loai"] == "chao_mung"]
        assert chao_list == ["Chào 2", "Chào khách mới"]

        assert k.delete(f"/api/tin-tu-dong/{a['id']}").status_code == 200
        assert k.delete(f"/api/tin-tu-dong/{a['id']}").status_code == 404
        assert k.get("/api/tin-tu-dong/lan-gui").json() == {"lan_gui": []}


def test_api_422_cum_cam_tu_khoa_rong_kenh_la(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QL))) as k:
        for body in (
            {**CHAO, "noi_dung": "Serum này đặc trị mụn ạ"},
            {**CHAO, "loai": "tu_khoa", "tu_khoa": []},
            {**CHAO, "kenh": ["tiktok"]},
            {**CHAO, "loai": "gui_mau"},
            {**CHAO, "khung_gio": "luc_nao"},
            {**CHAO, "doi_tuong": "khach_cu"},
            {**CHAO, "loai": "ngoai_gio", "khung_gio": "moi_luc"},
            {**CHAO, "loai": "vang_mat", "khung_gio": "ngoai_gio"},
            {**CHAO, "loai": "tu_khoa", "tu_khoa": ["ship"], "tra_loi_thay_ai": True},
        ):
            r = k.post("/api/tin-tu-dong", json=body)
            assert r.status_code == 422, (body, r.text)
        assert k.get("/api/tin-tu-dong").json()["tin"] == []


def test_api_phan_quyen(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("dinh_tuyen.doc"))) as k:
        assert k.get("/api/tin-tu-dong").status_code == 200
        assert k.get("/api/tin-tu-dong/lan-gui").status_code == 200
        assert k.post("/api/tin-tu-dong", json=CHAO).status_code == 403
        assert k.patch(f"/api/tin-tu-dong/{UID}/bat", json={"bat": False}).status_code == 403
        assert k.post("/api/tin-tu-dong/sap-xep", json={"ids": [UID]}).status_code == 403
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("kho.doc"))) as k:
        assert k.get("/api/tin-tu-dong").status_code == 403


def test_moi_route_khai_quyen():
    from agent.api.operations.tin_tu_dong_api import router
    for r in router.routes:
        ten = [getattr(d.call, "__qualname__", "") for d in r.dependant.dependencies]
        assert any("can_quyen" in t for t in ten), r.path


# ============================================================ giao diện

def test_tab_tin_nhan_tu_dong_tren_dashboard():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    html_erp = (ROOT / "dashboard" / "index-erpnext.html").read_text(encoding="utf-8")
    js = (ROOT / "dashboard" / "src" / "cai-dat/15b-tin-tu-dong.js").read_text(encoding="utf-8")
    nen = (ROOT / "dashboard" / "src" / "nen/01-nen.js").read_text(encoding="utf-8")
    nav = (ROOT / "dashboard" / "src" / "nen/01b-dieu-huong.js").read_text(encoding="utf-8")
    for ten, h in (("index.html", html), ("index-erpnext.html", html_erp)):
        assert 'data-tab="cc-tin-tu-dong"' in h and 'id="cc-tin-tu-dong" data-gan="cc-tin-tu-dong"' in h, ten
        assert "Tin nhắn &amp; Mẫu trả lời" in h, ten
        assert 'data-tab="cc-tu-dong"' not in h and 'id="cc-tu-dong"' not in h, ten
    assert '"cc-tin-tu-dong": ["dinh_tuyen.doc", "hoi_thoai.tra_loi", "tra_loi_nhanh.sua"]' in nav
    assert '"cc-tu-dong": "cc-tin-tu-dong"' in nav
    assert 'GAN_TAB["cc-tin-tu-dong"]' in js
    assert "ttdAiBanner" in js and "ttdCapNhatTrangThaiAi" in js and "mauNhanhKhuVuc" in js
    assert "ttdCapNhatTrangThaiAi" in nen
    assert "tra_loi_thay_ai" not in js
    assert re.search(r"(?<![`\w])prompt\(", js) is None and "hoiHop(" in js
    # Đã gỡ hoàn toàn mã nguồn Quy tắc tự động.
    assert not (ROOT / "dashboard" / "src" / "cai-dat/15-tu-dong.js").exists()
    assert not (ROOT / "dashboard" / "src" / "cai-dat/21a-nhan-loc.js").exists()
    # Đóng gói đầy đủ vào cả hai bundle trên main.
    for bundle in ("app.js", "app-erpnext.js"):
        src = (ROOT / "dashboard" / bundle).read_text(encoding="utf-8")
        assert 'GAN_TAB["cc-tin-tu-dong"]' in src and "ttdAiBanner" in src and "mauNhanhKhuVuc" in src, bundle
        assert "loadQuyTac" not in src, bundle


def test_quy_tac_cu_trong_csdl_khong_con_chay_khi_khach_nhan(
    csdl_kiem_thu, gio_lam, kenh, monkeypatch
):
    """Bảng `quy_tac_tu_dong` còn dữ liệu lịch sử nhưng không được kích hoạt trên luồng tin vào."""
    async def chay():
        from agent.channels.base import InboundMessage
        from agent.omnichannel.inbox import xu_ly_tin_vao

        async def _khong_goi_ai(*_a, **_k):
            raise AssertionError("AI đang tắt, không được gọi brain.respond")
        monkeypatch.setattr(xu_ly_tin_vao.brain, "respond", _khong_goi_ai)

        db, tk, _cid_cu, _tin_cu = await _mo(csdl_kiem_thu, ai_bat=False)
        try:
            nid = await _v(db, "INSERT INTO nhan (loai, ten) VALUES ('hoi_thoai','Đổi trả cũ') RETURNING id")
            await db.execute(
                "INSERT INTO quy_tac_tu_dong (ten, su_kien, dieu_kien, hanh_dong, bat) "
                "VALUES ('Rule cũ', 'tin_khach', $1::jsonb, $2::jsonb, true)",
                {"chua_tu": ["đổi trả"]},
                [{"loai": "gan_nhan_hoi_thoai", "nhan_id": str(nid)},
                 {"loai": "tao_viec", "tieu_de": "Việc từ quy tắc cũ"}],
            )
            tin_vao = InboundMessage(
                account_id=tk,
                channel="facebook",
                conversation_ref="kh-rule-cu",
                customer_ref="kh-rule-cu",
                customer_name="Chị Hoa",
                text="em muốn đổi trả ạ",
                dedupe_key="m-rule-cu-1",
                received_at=datetime.now(timezone.utc),
            )
            await xu_ly_tin_vao.handle_inbound(tin_vao)
            c = await db.fetchrow(
                "SELECT id FROM conversations WHERE external_id = 'kh-rule-cu'"
            )
            so_nhan = await _v(db, "SELECT count(*) FROM hoi_thoai_gan_nhan WHERE conversation_id=$1", c["id"])
            so_viec = await _v(db, "SELECT count(*) FROM cong_viec WHERE conversation_id=$1", c["id"])
            so_chay = await _v(db, "SELECT count(*) FROM quy_tac_lan_chay")
            return so_nhan, so_viec, so_chay
        finally:
            await _dong(db)

    assert asyncio.run(chay()) == (0, 0, 0)


def test_vong_vang_mat_ghi_nhip_tim():
    import inspect

    from agent.omnichannel.automation import tin_tu_dong

    nguon = inspect.getsource(tin_tu_dong.vang_mat_loop)
    assert "worker_heartbeats" in nguon and "tin-tu-dong-vang-mat" in nguon

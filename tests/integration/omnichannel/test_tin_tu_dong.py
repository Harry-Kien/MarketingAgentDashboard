"""
Tin nhắn tự động (agent/omnichannel/automation/tin_tu_dong.py) — BA-AI-06.

Canh các chốt ghi ở đầu mô-đun:
  1. thứ tự ưu tiên Từ khoá > Ngoài giờ > Chào mừng, mỗi tin khách tối đa
     MỘT tin tự động;
  2. nhường AI / nhân viên đúng bảng `BANG_NHUONG` (bảng dashboard vẽ);
  3. chống gửi lặp: chào mừng một lần mỗi khách, ngoài giờ một lần mỗi đợt
     nghỉ, từ khoá một lần mỗi tin + 24 giờ, vắng mặt một lần mỗi lượt chờ;
  4. loại trừ tuyệt đối nhóm Zalo và Phòng thử; cửa sổ gửi 24 giờ;
  5. đi qua outbox, vai `system`, nhãn «Tin tự động» trong hội thoại;
  6. migration 0078 chuyển quy tắc gửi mẫu cũ sang, chạy lại không nhân bản.
"""
from __future__ import annotations

import asyncio
import json
import re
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
MIGRATION = ROOT / "agent" / "migrations" / "versions" / "0078_tin_nhan_tu_dong.sql"


# ============================================================ quyết định (thuần)

def _m(id_, loai, **k) -> MucTin:
    return MucTin(id=id_, loai=loai, ten=k.pop("ten", id_), noi_dung=k.pop("noi_dung", "Dạ"), **k)


def _nc(**k) -> NguCanhTin:
    mac_dinh = dict(conversation_id="c1", kenh="facebook", van_ban="shop ơi giá ship bao nhiêu",
                    trong_gio=False, tin_dau=True, ai_phu_trach=False, cho_nguoi=False,
                    contact_id="k1", tin_khach_id="t1", dot_nghi="2026-12-08T08:00")
    mac_dinh.update(k)
    return NguCanhTin(**mac_dinh)


BA_LOAI = [_m("chao", "chao_mung"), _m("ngoai", "ngoai_gio"),
           _m("ship", "tu_khoa", tu_khoa=("ship",))]


def test_uu_tien_tu_khoa_roi_ngoai_gio_roi_chao_mung():
    qd = ttd.quyet_dinh(BA_LOAI, _nc())
    assert qd.gui is not None and qd.gui.id == "ship"
    # Hai câu kia KHỚP mà không gửi — có lý do, không im lặng.
    bo = {m.id: ly_do for m, ly_do, _k in qd.bo_qua}
    assert set(bo) == {"chao", "ngoai"}
    assert all("tối đa một tin tự động" in x for x in bo.values())
    # Không có từ khoá trong tin: ngoài giờ thắng chào mừng.
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo"))
    assert qd.gui.id == "ngoai"
    # Trong giờ, tin đầu: chỉ còn chào mừng.
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo", trong_gio=True))
    assert qd.gui.id == "chao" and qd.bo_qua == []


def test_cung_loai_theo_thu_tu_roi_luc_tao():
    ds = [_m("b", "tu_khoa", tu_khoa=("ship",), thu_tu=20),
          _m("a", "tu_khoa", tu_khoa=("ship",), thu_tu=10)]
    assert ttd.quyet_dinh(ds, _nc()).gui.id == "a"
    ds = [_m("b", "tu_khoa", tu_khoa=("ship",), tao_luc="2"),
          _m("a", "tu_khoa", tu_khoa=("ship",), tao_luc="1")]
    assert ttd.quyet_dinh(ds, _nc()).gui.id == "a"


def test_cau_da_gui_thi_cau_ke_tiep_duoc_xet_va_khong_ghi_nhieu():
    """Im lặng không phải là thắng: câu đã gửi rồi thì câu sau được xét."""
    nc = _nc(van_ban="alo")
    k_ngoai = ttd.khoa(BA_LOAI[1], nc)
    qd = ttd.quyet_dinh(BA_LOAI, _nc(van_ban="alo", da_gui=frozenset({k_ngoai})))
    assert qd.gui.id == "chao"
    # Câu bị bỏ vì ĐÃ GỬI không ghi lý do — mỗi tin khách một dòng nhiễu.
    assert [m.id for m, *_ in qd.bo_qua] == []


def test_tu_khoa_mot_lan_moi_24_gio_moi_hoi_thoai():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(tu_khoa_gan_day=frozenset({"ship"})))
    assert qd.gui.id == "ngoai"


def test_nhuong_ai():
    nc = _nc(ai_phu_trach=True, van_ban="alo", trong_gio=False)
    qd = ttd.quyet_dinh(BA_LOAI, nc)
    assert qd.gui is None and not qd.ai_nhuong
    assert all("nhường AI" in ly for _m2, ly, _k in qd.bo_qua)
    # Từ khoá thường: nhường AI.
    qd = ttd.quyet_dinh(BA_LOAI, _nc(ai_phu_trach=True))
    assert qd.gui is None
    # Từ khoá «Trả lời thay AI»: gửi, và AI bỏ qua chính tin đó.
    thay = [_m("ship", "tu_khoa", tu_khoa=("ship",), tra_loi_thay_ai=True)]
    qd = ttd.quyet_dinh(thay, _nc(ai_phu_trach=True))
    assert qd.gui.id == "ship" and qd.ai_nhuong is True
    # Chưa ai phụ trách: gửi, không có gì để nhường.
    qd = ttd.quyet_dinh(thay, _nc(ai_phu_trach=False))
    assert qd.gui.id == "ship" and qd.ai_nhuong is False


def test_cho_nhan_vien_chi_con_cau_bao_vang():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(cho_nguoi=True))
    assert qd.gui.id == "ngoai"
    bo = {m.id: ly for m, ly, _k in qd.bo_qua}
    assert "nhân viên" in bo["ship"] and "nhân viên" in bo["chao"]


def test_nhan_vien_vua_nhan_thi_khong_loai_nao_gui():
    qd = ttd.quyet_dinh(BA_LOAI, _nc(nhan_vien_vua_nhan=True))
    assert qd.gui is None and len(qd.bo_qua) == 3
    assert ttd.ly_do_khong_gui(_m("v", "vang_mat"), _nc(nhan_vien_vua_nhan=True, cho_nguoi=True))


def test_loai_tru_tuyet_doi_thang_moi_thu():
    for ly in ("hội thoại nhóm — máy không nói vào nhóm", "hội thoại Phòng thử"):
        thay = [_m("ship", "tu_khoa", tu_khoa=("ship",), tra_loi_thay_ai=True)]
        qd = ttd.quyet_dinh(thay, _nc(loai_tru=ly))
        assert qd.gui is None and qd.bo_qua[0][1] == ly


def test_kenh_va_khung_gio():
    ds = [_m("zl", "chao_mung", kenh=("zalo_personal",)),
          _m("tg", "chao_mung", khung_gio="trong_gio")]
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo")).gui is None        # facebook, ngoài giờ
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo", trong_gio=True)).gui.id == "tg"
    assert ttd.quyet_dinh(ds, _nc(van_ban="alo", kenh="zalo_personal")).gui.id == "zl"


def test_tu_khoa_khong_phan_biet_dau_va_hoa():
    assert ttd.khop_tu_khoa(["phí ship"], "PHI SHIP bao nhieu a")
    assert not ttd.khop_tu_khoa(["", "  "], "bất kỳ")


def test_khoa_idempotency_dung_dinh_nghia_mot_lan():
    nc = _nc()
    chao, ngoai, ship = BA_LOAI
    # Chào mừng: một lần mỗi KHÁCH — đổi hội thoại vẫn cùng khoá.
    assert ttd.khoa(chao, nc) == ttd.khoa(chao, _nc(conversation_id="c2"))
    assert ttd.khoa(chao, _nc(contact_id=None)) != ttd.khoa(chao, _nc(contact_id=None, conversation_id="c2"))
    # Ngoài giờ: một lần mỗi đợt nghỉ.
    assert ttd.khoa(ngoai, nc) != ttd.khoa(ngoai, _nc(dot_nghi="2026-12-09T08:00"))
    assert ttd.khoa(ngoai, nc) == ttd.khoa(ngoai, _nc(tin_khach_id="t2"))
    # Từ khoá: một lần mỗi tin khách.
    assert ttd.khoa(ship, nc) != ttd.khoa(ship, _nc(tin_khach_id="t2"))
    for m in BA_LOAI:
        assert ttd.loai_tu_khoa_idempotency(ttd.khoa(m, nc)) == m.loai
    assert ttd.loai_tu_khoa_idempotency(ttd.khoa_vang_mat("c1", "t1")) == "vang_mat"
    assert ttd.loai_tu_khoa_idempotency("tu_dong:abc") is None
    assert ttd.loai_tu_khoa_idempotency(None) is None


def test_bang_nhuong_tren_man_hinh_khop_luat_trong_ma():
    """Dashboard vẽ BANG_NHUONG; bảng nói "Gửi" thì mã phải gửi, và ngược lại."""
    tinh_huong = {"ai": dict(ai_phu_trach=True), "cho_nguoi": dict(cho_nguoi=True), "chua_ai": {}}
    for loai in ("tu_khoa", "ngoai_gio", "chao_mung", "vang_mat"):
        for cot, k in tinh_huong.items():
            chu = ttd.BANG_NHUONG[loai][cot]
            if chu.startswith("Không áp dụng"):
                continue
            ly = ttd.ly_do_khong_gui(_m("x", loai), _nc(**k))
            if chu.startswith("Gửi"):
                assert ly is None, (loai, cot, ly)
            else:
                assert ly is not None, (loai, cot)
    assert ttd.BANG_NHUONG["tu_khoa"]["ai"].startswith("Nhường AI")
    assert ttd.ly_do_khong_gui(_m("x", "tu_khoa", tra_loi_thay_ai=True), _nc(ai_phu_trach=True)) is None


def test_chon_vang_mat_theo_so_phut_va_kenh():
    ds = [_m("lau", "vang_mat", so_phut=30, thu_tu=1), _m("nhanh", "vang_mat", so_phut=5, thu_tu=2),
          _m("zl", "vang_mat", so_phut=1, kenh=("zalo_personal",), thu_tu=0)]
    assert ttd.chon_vang_mat(ds, "facebook", 3) is None
    assert ttd.chon_vang_mat(ds, "facebook", 6).id == "nhanh"
    assert ttd.chon_vang_mat(ds, "facebook", 40).id == "lau"
    assert ttd.chon_vang_mat(ds, "zalo_personal", 2).id == "zl"


def test_chuan_hoa_luc_luu():
    kenh = ("facebook", "zalo_personal")
    with pytest.raises(ttd.TinTuDongHong, match="cấm"):
        ttd.chuan_hoa({"loai": "chao_mung", "ten": "x", "noi_dung": "Serum này đặc trị mụn ạ"},
                      kenh_hop_le=kenh)
    with pytest.raises(ttd.TinTuDongHong, match="từ khoá"):
        ttd.chuan_hoa({"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "tu_khoa": [" "]},
                      kenh_hop_le=kenh)
    with pytest.raises(ttd.TinTuDongHong, match="kênh"):
        ttd.chuan_hoa({"loai": "chao_mung", "ten": "x", "noi_dung": "Dạ", "kenh": ["tiktok"]},
                      kenh_hop_le=kenh)
    with pytest.raises(ttd.TinTuDongHong, match="loại"):
        ttd.chuan_hoa({"loai": "gui_mau", "ten": "x", "noi_dung": "Dạ"}, kenh_hop_le=kenh)
    # Câu từ khoá TẮT được lưu khi chưa có từ khoá (câu chuyển từ quy tắc cũ).
    assert ttd.chuan_hoa({"loai": "tu_khoa", "ten": "x", "noi_dung": "Dạ", "bat": False},
                         kenh_hop_le=kenh)["tu_khoa"] == []
    # Trường không thuộc loại về mặc định.
    d = ttd.chuan_hoa({"loai": "chao_mung", "ten": "  Chào   khách ", "noi_dung": "Dạ",
                       "tu_khoa": ["ship"], "tra_loi_thay_ai": True, "so_phut": 99,
                       "kenh": ["facebook", "facebook"]}, kenh_hop_le=kenh)
    assert d["ten"] == "Chào khách" and d["tu_khoa"] == [] and d["tra_loi_thay_ai"] is False
    assert d["so_phut"] == 10 and d["kenh"] == ["facebook"]
    d = ttd.chuan_hoa({"loai": "vang_mat", "ten": "v", "noi_dung": "Dạ", "khung_gio": "ngoai_gio",
                       "so_phut": 15}, kenh_hop_le=kenh)
    assert d["khung_gio"] == "moi_luc" and d["so_phut"] == 15


def test_tin_tu_dong_hien_nhan_trong_hoi_thoai():
    from agent.api.omnichannel.inbox import tac_gia
    tg = tac_gia({"role": "system", "client_idempotency_key": "ttd:chao_mung:k1"})
    assert tg["tin_tu_dong"] == "chao_mung" and tg["ten"] == "Tin tự động · Chào mừng"
    tg = tac_gia({"role": "system", "client_idempotency_key": "thong_bao_ai:c1"})
    assert tg["tin_tu_dong"] is None
    # Chỉ tin vai system: khoá trùng tiền tố ở tin khách không biến nó thành tin tự động.
    assert tac_gia({"role": "customer", "client_idempotency_key": "ttd:chao_mung:k1"})["tin_tu_dong"] is None
    js = (ROOT / "dashboard" / "src" / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
    assert 'm.role === "system" && tg.tin_tu_dong' in js


def test_chi_mot_cho_goi_va_sau_quy_tac_tu_dong():
    """Một chỗ gọi duy nhất, sau quy tắc và sau khi biết AI có trả lời không."""
    src = (ROOT / 'agent/omnichannel/inbox/xu_ly_tin_vao.py').read_text(encoding="utf-8")
    assert src.count("tin_tu_dong.chay_tin_khach(") == 1
    i = src.index("tin_tu_dong.chay_tin_khach(")
    assert src.index("tu_dong.chay_tin_khach(msg, cid)") < src.index("agent_bat.agent_duoc_tra_loi(") < i
    # AI nhường khi câu «trả lời thay AI» đã gửi — trước khi agent chạy.
    assert "if tin_td.ai_nhuong:" in src[i:]


def test_vong_vang_mat_duoc_dung_trong_lifespan():
    src = (ROOT / "agent" / "main.py").read_text(encoding="utf-8")
    assert "_nen(_tin_tu_dong.vang_mat_loop(" in src
    assert "app.include_router(tin_tu_dong_router)" in src


# ============================================================ chạy (Postgres thật)

async def _mo(url: str):
    from agent import db
    from agent.migrations.runner import apply_all

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps,
                                  decoder=json.loads, schema="pg_catalog")

    db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
    async with db._pool.acquire() as conn:
        await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
        await apply_all(conn)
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
    return db, tk, cid, tin


async def _dong(db):
    await db._pool.close()
    db._pool = None


async def _v(db, sql, *a):
    r = await db.fetchrow(sql, *a)
    return next(iter(r.values())) if r else None


async def _tin(db, loai, noi_dung="Dạ shop chào chị ạ.", **k):
    return await _v(
        db, "INSERT INTO tin_tu_dong (loai, ten, noi_dung, tu_khoa, kenh, so_phut, tra_loi_thay_ai) "
            "VALUES ($1,$2,$3,$4::text[],$5::text[],$6,$7) RETURNING id",
        loai, k.get("ten", loai), noi_dung, k.get("tu_khoa", []), k.get("kenh", []),
        k.get("so_phut", 10), k.get("tra_loi_thay_ai", False))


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
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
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
    # Vai system: không tính là phản hồi đầu SLA, và hiện nhãn «Tin tự động».
    assert [(r["role"], r["content"]) for r in tin_ra] == [("system", "Dạ shop chào chị ạ.")]
    assert tin_ra[0]["client_idempotency_key"].startswith("ttd:chao_mung:")
    assert [r["ket_qua"] for r in lan] == ["da_gui"]


def test_ngoai_gio_mot_lan_moi_dot_nghi_va_nhuong_ai(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "ngoai_gio", "Dạ shop nghỉ rồi, 8 giờ sáng mai em trả lời chị ạ.")
            gio_lam["v"] = False
            nhuong = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=True, tin_khach_id=tin)
            a = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            b = await ttd.chay_tin_khach(_msg(tk, "còn đó không"), cid, ai_phu_trach=False)
            so = await _v(db, "SELECT count(*) FROM outbox_jobs WHERE conversation_id=$1", cid)
            lan = await db.fetch("SELECT ket_qua, ly_do FROM tin_tu_dong_lan_gui ORDER BY id")
            return nhuong, a, b, so, lan
        finally:
            await _dong(db)

    nhuong, a, b, so, lan = asyncio.run(chay())
    assert not nhuong.da_gui and a.da_gui and not b.da_gui
    assert so == 1                         # mười tin ngoài giờ không thành mười câu báo
    assert lan[0]["ket_qua"] == "bo_qua" and "nhường AI" in lan[0]["ly_do"]
    assert [r["ket_qua"] for r in lan[1:]] == ["da_gui"]


def test_tu_khoa_tra_loi_thay_ai_va_khong_lap_trong_24_gio(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "tu_khoa", "Dạ phí ship 30.000đ ạ.", tu_khoa=["ship"], tra_loi_thay_ai=True)
            a = await ttd.chay_tin_khach(_msg(tk, "phi SHIP sao a"), cid, ai_phu_trach=True,
                                         tin_khach_id=tin)
            tin2 = await _v(db, "INSERT INTO messages (conversation_id, role, content) "
                                "VALUES ($1,'customer','ship nhanh không') RETURNING id", cid)
            b = await ttd.chay_tin_khach(_msg(tk, "ship nhanh không"), cid, ai_phu_trach=True,
                                         tin_khach_id=tin2)
            so = await _v(db, "SELECT count(*) FROM outbox_jobs WHERE conversation_id=$1", cid)
            return a, b, so
        finally:
            await _dong(db)

    a, b, so = asyncio.run(chay())
    assert a.da_gui and a.ai_nhuong
    assert not b.da_gui and not b.ai_nhuong          # tin sau: AI trả lời bình thường
    assert so == 1


@pytest.mark.parametrize("cach", ["nhom", "phong_thu"])
def test_nhom_zalo_va_phong_thu_khong_bao_gio_gui(csdl_kiem_thu, gio_lam, kenh, cach):
    async def chay():
        from agent.channels.base import THREAD_NHOM
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "chao_mung")
            await _tin(db, "tu_khoa", tu_khoa=["alo"], tra_loi_thay_ai=True)
            if cach == "nhom":
                await db.execute("UPDATE conversations SET thread_type=$2 WHERE id=$1",
                                 cid, int(THREAD_NHOM))
            else:
                await db.execute("UPDATE conversations SET nen_tang='phong_thu' WHERE id=$1", cid)
            kq = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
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
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "chao_mung")
            kenh.duoc = False
            kq = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            return kq, await _v(db, "SELECT count(*) FROM outbox_jobs"), \
                await db.fetchrow("SELECT ket_qua, ly_do FROM tin_tu_dong_lan_gui")
        finally:
            await _dong(db)

    kq, so, lan = asyncio.run(chay())
    assert not kq.da_gui and so == 0
    assert lan["ket_qua"] == "bo_qua" and "24 giờ" in lan["ly_do"]


def test_noi_dung_bi_sua_thanh_cau_cam_thi_hong_va_bao(csdl_kiem_thu, gio_lam, kenh):
    """Soi cụm cấm LÚC GỬI: nội dung sửa thẳng trong CSDL lọt qua API."""
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "chao_mung", "Serum này đặc trị mụn ạ")
            kq = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            return kq, await _v(db, "SELECT count(*) FROM outbox_jobs"), \
                await _v(db, "SELECT ket_qua FROM tin_tu_dong_lan_gui"), \
                await _v(db, "SELECT count(*) FROM events WHERE kind='tin_tu_dong.loi'")
        finally:
            await _dong(db)

    kq, so, ket_qua, loi = asyncio.run(chay())
    assert not kq.da_gui and so == 0 and ket_qua == "hong" and loi == 1


def test_cho_nhan_vien_va_nhan_vien_vua_nhan(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "chao_mung")
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            a = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            ly = await _v(db, "SELECT ly_do FROM tin_tu_dong_lan_gui")
            await _tin(db, "ngoai_gio")
            gio_lam["v"] = False
            await db.execute("INSERT INTO messages (conversation_id, role, content) "
                             "VALUES ($1,'staff','em đây ạ')", cid)
            b = await ttd.chay_tin_khach(_msg(tk), cid, ai_phu_trach=False, tin_khach_id=tin)
            return a, ly, b, await _v(db, "SELECT count(*) FROM outbox_jobs")
        finally:
            await _dong(db)

    a, ly, b, so = asyncio.run(chay())
    assert not a.da_gui and "nhân viên" in ly
    assert not b.da_gui and so == 0       # nhân viên vừa nhắn: kể cả báo ngoài giờ cũng không


def test_csdl_hong_khong_nem(monkeypatch):
    from agent import db

    async def hong(*_a, **_k):
        raise RuntimeError("mất kết nối")
    monkeypatch.setattr(db, "fetch", hong)
    monkeypatch.setattr(db, "log_event", hong)
    kq = asyncio.run(ttd.chay_tin_khach(_msg("x"), "c", ai_phu_trach=False))
    assert not kq.da_gui and not kq.ai_nhuong


def test_vang_mat_mot_lan_moi_luot_cho(csdl_kiem_thu, gio_lam, kenh):
    async def chay():
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "vang_mat", "Dạ nhân viên đang bận, chị chờ em chút ạ.", so_phut=10)
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            await db.execute("UPDATE messages SET created_at = now() - interval '15 minutes' "
                             "WHERE id=$1", tin)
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
        db, tk, cid, tin = await _mo(csdl_kiem_thu)
        try:
            await _tin(db, "vang_mat", so_phut=10)
            await db.execute("UPDATE conversations SET mode='human', status='escalated' WHERE id=$1", cid)
            await db.execute("UPDATE messages SET created_at = now() - interval '5 minutes' WHERE id=$1", tin)
            chua_du = await ttd.quet_vang_mat()
            await db.execute("UPDATE messages SET created_at = now() - interval '25 minutes' WHERE id=$1", tin)
            # Nhân viên nhắn TRƯỚC tin khách 20 phút: vẫn "vừa nhắn" (30 phút).
            await db.execute("INSERT INTO messages (conversation_id, role, content, created_at) "
                             "VALUES ($1,'staff','dạ', now() - interval '28 minutes')", cid)
            nv = await ttd.quet_vang_mat()
            return chua_du, nv
        finally:
            await _dong(db)

    assert asyncio.run(chay()) == (0, 0)


# ============================================================ migration 0078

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
            # Dòng JSONB mã hoá hai lần (codec cũ) — vẫn phải chuyển được.
            await conn.execute(
                "INSERT INTO quy_tac_tu_dong (ten, su_kien, dieu_kien, hanh_dong, bat, thu_tu) "
                "VALUES ('Chuỗi','tin_khach', to_jsonb($1::text), to_jsonb($2::text), true, 80)",
                json.dumps({"ngoai_gio": True}), json.dumps([{"loai": "gui_mau", "ma_tat": "ngoaigio"}]))
            sql = MIGRATION.read_text(encoding="utf-8")
            await conn.execute(sql)
            lan1 = await conn.fetch("SELECT t.loai, t.noi_dung, t.bat, t.tu_khoa, t.kenh, t.khung_gio, "
                                    "t.tra_loi_thay_ai, t.ghi_chu, q.ten AS quy_tac "
                                    "FROM tin_tu_dong t JOIN quy_tac_tu_dong q ON q.id = t.nguon_quy_tac_id "
                                    "ORDER BY q.thu_tu")
            await conn.execute(sql)
            lan2 = await conn.fetchval("SELECT count(*) FROM tin_tu_dong")
            quy_tac = {r["ten"]: r for r in await conn.fetch(
                "SELECT ten, bat, hanh_dong::text AS hd, cho_ai_tra_loi FROM quy_tac_tu_dong")}
            su_kien = await conn.fetch("SELECT kind, count(*) n FROM events "
                                       "WHERE kind LIKE 'tin_tu_dong.chuyen%' GROUP BY kind")
            return lan1, lan2, quy_tac, {r["kind"]: r["n"] for r in su_kien}
        finally:
            await conn.close()

    lan1, lan2, quy_tac, su_kien = asyncio.run(chay())
    t = {r["quy_tac"]: r for r in lan1}
    assert set(t) == {"Ngoài giờ", "Chào", "Ship", "Mọi tin", "Có thẻ", "Chuỗi"}
    assert lan2 == 6                                   # chạy lại không nhân bản
    assert (t["Ngoài giờ"]["loai"], t["Ngoài giờ"]["noi_dung"], t["Ngoài giờ"]["bat"]) == \
        ("ngoai_gio", "Dạ shop nghỉ rồi ạ.", True)
    assert (t["Chào"]["loai"], t["Chào"]["kenh"], t["Chào"]["bat"]) == ("chao_mung", ["facebook"], True)
    assert (t["Ship"]["loai"], t["Ship"]["tu_khoa"], t["Ship"]["khung_gio"]) == \
        ("tu_khoa", ["ship", "phí ship"], "trong_gio")
    assert t["Ship"]["tra_loi_thay_ai"] is True        # quy tắc cũ: AI bỏ qua tin đã gửi mẫu
    # Mất điều kiện → TẮT kèm lý do, không lặng lẽ gửi rộng hơn quy tắc cũ.
    assert t["Mọi tin"]["bat"] is False and "MỌI tin" in t["Mọi tin"]["ghi_chu"]
    assert t["Có thẻ"]["bat"] is False and "thẻ phân loại" in t["Có thẻ"]["ghi_chu"]
    assert t["Chuỗi"]["loai"] == "ngoai_gio"
    # Quy tắc: bỏ gui_mau, giữ hành động khác; hết hành động thì tắt.
    for ten in ("Ngoài giờ", "Ship", "Mọi tin", "Có thẻ", "Chào", "Chuỗi"):
        assert "gui_mau" not in quy_tac[ten]["hd"], ten
        assert quy_tac[ten]["cho_ai_tra_loi"] is False
    assert quy_tac["Chào"]["bat"] is True and "tao_viec" in quy_tac["Chào"]["hd"]
    assert quy_tac["Ngoài giờ"]["bat"] is False
    assert quy_tac["Chỉ gắn thẻ"]["bat"] is True
    # Mẫu đã xoá: không chuyển được → ghi sự kiện, không mất im lặng.
    assert su_kien == {"tin_tu_dong.chuyen_quy_tac": 6, "tin_tu_dong.chuyen_loi": 1}


# ============================================================ API

UID = "00000000-0000-0000-0000-000000000001"


def _app(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.api.operations.tin_tu_dong_api import router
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
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1,'kt','x','kt') ON CONFLICT DO NOTHING", UUID(UID))

    @app.on_event("shutdown")
    async def _dong_app():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    return app


QL = ("dinh_tuyen.doc", "dinh_tuyen.sua")
CHAO = {"loai": "chao_mung", "ten": "Chào khách mới", "noi_dung": "Dạ shop chào chị ạ."}


def test_api_tao_liet_ke_sua_sap_xep_xoa(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QL))) as k:
        r = k.post("/api/tin-tu-dong", json=CHAO)
        assert r.status_code == 201, r.text
        a = r.json()
        assert a["thu_tu"] == 100 and a["bat"] is True
        b = k.post("/api/tin-tu-dong", json={**CHAO, "ten": "Chào 2"}).json()
        assert b["thu_tu"] == 110                      # câu mới xuống cuối nhóm
        ds = k.get("/api/tin-tu-dong").json()
        assert [t["ten"] for t in ds["tin"]] == ["Chào khách mới", "Chào 2"]
        assert ds["uu_tien"] == ["tu_khoa", "ngoai_gio", "chao_mung"]
        assert ds["bang_nhuong"] == ttd.BANG_NHUONG and ds["chinh_sach"] == list(ttd.CHINH_SACH)
        r = k.put(f"/api/tin-tu-dong/{a['id']}", json={**CHAO, "bat": False})
        assert r.status_code == 200 and r.json()["bat"] is False and r.json()["thu_tu"] == 100
        assert k.post("/api/tin-tu-dong/sap-xep", json={"ids": [b["id"], a["id"]]}).status_code == 200
        assert [t["ten"] for t in k.get("/api/tin-tu-dong").json()["tin"]] == ["Chào 2", "Chào khách mới"]
        assert k.delete(f"/api/tin-tu-dong/{a['id']}").status_code == 200
        assert k.delete(f"/api/tin-tu-dong/{a['id']}").status_code == 404
        assert k.get("/api/tin-tu-dong/lan-gui").json() == {"lan_gui": []}


def test_api_422_cum_cam_tu_khoa_rong_kenh_la(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QL))) as k:
        for body in ({**CHAO, "noi_dung": "Serum này đặc trị mụn ạ"},
                     {**CHAO, "loai": "tu_khoa", "tu_khoa": []},
                     {**CHAO, "kenh": ["tiktok"]},
                     {**CHAO, "loai": "gui_mau"},
                     {**CHAO, "khung_gio": "luc_nao"}):
            r = k.post("/api/tin-tu-dong", json=body)
            assert r.status_code == 422, (body, r.text)
        assert k.get("/api/tin-tu-dong").json()["tin"] == []


def test_api_phan_quyen(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("dinh_tuyen.doc"))) as k:
        assert k.get("/api/tin-tu-dong").status_code == 200
        assert k.get("/api/tin-tu-dong/lan-gui").status_code == 200
        assert k.post("/api/tin-tu-dong", json=CHAO).status_code == 403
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
    js = (ROOT / "dashboard" / "src" / "cai-dat/15b-tin-tu-dong.js").read_text(encoding="utf-8")
    nav = (ROOT / "dashboard" / "src" / "nen/01b-dieu-huong.js").read_text(encoding="utf-8")
    assert 'data-tab="cc-tin-tu-dong"' in html and 'id="cc-tin-tu-dong" data-gan="cc-tin-tu-dong"' in html
    # Tab mới đứng NGAY TRƯỚC tab quy tắc cũ.
    assert html.index('data-tab="cc-tin-tu-dong"') < html.index('data-tab="cc-tu-dong"')
    assert '"cc-tin-tu-dong": ["dinh_tuyen.doc"]' in nav
    assert 'GAN_TAB["cc-tin-tu-dong"]' in js
    # Bảng nhường và chính sách vẽ từ API, không chép lại ở JS.
    assert "r.bang_nhuong" in js and "r.chinh_sach" in js
    # Hộp hỏi chung của dashboard, không `prompt()` của trình duyệt.
    assert re.search(r"(?<![`\w])prompt\(", js) is None and "hoiHop(" in js
    app = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert 'GAN_TAB["cc-tin-tu-dong"]' in app       # đã đóng gói


def test_vong_vang_mat_ghi_nhip_tim():
    """Vòng vắng mặt canh sự IM LẶNG — chính nó chết cũng im lặng. Nhịp tim
    trong worker_heartbeats là dấu hiệu duy nhất để biết nó còn chạy."""
    import inspect

    from agent.omnichannel.automation import tin_tu_dong

    nguon = inspect.getsource(tin_tu_dong.vang_mat_loop)
    assert "worker_heartbeats" in nguon and "tin-tu-dong-vang-mat" in nguon

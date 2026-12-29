"""
Gói cước và hạn mức — vượt gói phải NÓI RA, không được im lặng.

- 0 = không giới hạn: bản chạy một cửa hàng như hiện nay không đổi gì.
- Thêm kênh / nhân viên vượt gói: lỗi nói rõ gói cho tối đa bao nhiêu.
- Hết lượt AI tháng: hội thoại MỚI chuyển người; hội thoại đã có AI trả lời
  trong tháng KHÔNG bị cắt giữa chừng.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from agent import goi_cuoc


@pytest.fixture
def goi(monkeypatch):
    hop = {"kenh": 0, "nhan_vien": 0, "ai": 0, "da_co": False}

    async def fetchrow(sql, *a):
        if "da_co" in sql:
            return {"da_co": hop["da_co"], "da_dung": hop["ai"]}
        return {"kenh": hop["kenh"], "nhan_vien": hop["nhan_vien"], "hoi_thoai_ai_thang": hop["ai"]}

    monkeypatch.setattr(goi_cuoc.db, "fetchrow", fetchrow)

    def dat(ten="co_ban", kenh=0, nv=0, ai=0):
        monkeypatch.setattr(goi_cuoc.settings, "goi_cuoc", ten)
        monkeypatch.setattr(goi_cuoc.settings, "gioi_han_kenh", kenh)
        monkeypatch.setattr(goi_cuoc.settings, "gioi_han_nhan_vien", nv)
        monkeypatch.setattr(goi_cuoc.settings, "gioi_han_hoi_thoai_ai_thang", ai)
    hop["dat"] = dat
    return hop


def test_khong_dat_gi_la_khong_gioi_han(goi):
    goi["dat"]("khong_gioi_han")
    goi.update(kenh=999, nhan_vien=999, ai=99999)
    asyncio.run(goi_cuoc.kiem_them_kenh())
    asyncio.run(goi_cuoc.kiem_them_nhan_vien())
    assert asyncio.run(goi_cuoc.con_luot_ai(uuid.uuid4())) is True


def test_vuot_kenh_va_nhan_vien_noi_ro(goi):
    goi["dat"]("co_ban", kenh=3, nv=5)
    goi.update(kenh=3, nhan_vien=5)
    with pytest.raises(goi_cuoc.VuotHanMuc, match="tối đa 3 tài khoản kênh"):
        asyncio.run(goi_cuoc.kiem_them_kenh())
    with pytest.raises(goi_cuoc.VuotHanMuc, match="tối đa 5 nhân viên"):
        asyncio.run(goi_cuoc.kiem_them_nhan_vien())
    goi.update(kenh=2, nhan_vien=4)
    asyncio.run(goi_cuoc.kiem_them_kenh())
    asyncio.run(goi_cuoc.kiem_them_nhan_vien())


def test_het_luot_ai_khong_cat_hoi_thoai_dang_do(goi):
    goi["dat"]("dung_thu", ai=200)
    goi.update(ai=200, da_co=False)
    assert asyncio.run(goi_cuoc.con_luot_ai(uuid.uuid4())) is False
    goi["da_co"] = True
    assert asyncio.run(goi_cuoc.con_luot_ai(uuid.uuid4())) is True


def test_agent_bat_chuyen_nguoi_khi_het_luot(goi, monkeypatch):
    from agent.ai_agent import agent_bat
    monkeypatch.setattr(agent_bat.runtime, "enabled", lambda: True)
    goi["dat"]("dung_thu", ai=1)
    goi.update(ai=1, da_co=False)
    kq = asyncio.run(agent_bat.agent_duoc_tra_loi(None, {"id": uuid.uuid4(), "status": "auto",
                                                          "mode": "auto"}))
    assert not kq.duoc and "Hết lượt hội thoại AI" in kq.ly_do


def test_tao_kenh_vuot_goi_la_402():
    import inspect

    from agent.api.integrations import channel_accounts
    src = inspect.getsource(channel_accounts._raise_public)
    assert "VuotHanMuc" in src and "402" in src


# ---------------- mặt phẳng điều khiển ----------------

def test_doi_goi_chi_sua_dong_goi_giu_phan_con_lai():
    from scripts.deployment import cua_hang as ch
    env = "DATABASE_URL=x\nGOI_CUOC=dung_thu\nGIOI_HAN_KENH=2\nWEBHOOK_SECRET=bi-mat\n"
    moi = ch.dat_goi_env(env, "chuyen_nghiep")
    assert "DATABASE_URL=x" in moi and "WEBHOOK_SECRET=bi-mat" in moi
    assert "GOI_CUOC=chuyen_nghiep" in moi and "GIOI_HAN_KENH=10" in moi
    assert "GIOI_HAN_NHAN_VIEN=20" in moi and "GIOI_HAN_HOI_THOAI_AI_THANG=8000" in moi
    assert moi.count("GIOI_HAN_KENH=") == 1
    with pytest.raises(ch.LoiCuaHang):
        ch.dat_goi_env(env, "kim_cuong")


def test_cua_hang_moi_bat_dau_o_goi_dung_thu():
    from scripts.deployment import cua_hang as ch
    env = ch.sinh_tep("shopa", "shopa.vi-du.vn", ch.sinh_bi_mat())[".env"]
    k, nv, ai = ch.GOI["dung_thu"]
    assert "GOI_CUOC=dung_thu" in env
    assert f"GIOI_HAN_KENH={k}" in env and f"GIOI_HAN_HOI_THOAI_AI_THANG={ai}" in env


# ---------------- nhân viên: mở khoá cũng là thêm một người đang hoạt động ----------------

class _KetNoiGia:
    """Kết nối giả cho `khoa_nguoi_dung`: một tài khoản đích, ghi lại mọi câu lệnh ghi."""

    def __init__(self, dang_khoa: bool | None, hop: dict | None = None):
        self.dang_khoa = dang_khoa              # None = không có tài khoản ấy
        self.id = uuid.uuid4()
        self.lenh: list[tuple[str, tuple]] = []
        self.hop = hop or {}
        self.thu_tu: list[str] = []             # khoá hạn mức / đếm / ghi — theo thứ tự xảy ra

    async def fetchrow(self, sql, *a):
        if sql.lstrip().startswith("INSERT INTO nguoi_dung"):
            self.thu_tu.append("ghi")
            self.lenh.append((sql, a))
            return {"id": self.id, "ten_dang_nhap": a[0], "ho_ten": a[2], "vai_tro": a[3]}
        return None if self.dang_khoa is None else {"id": self.id, "khoa": self.dang_khoa}

    async def fetchval(self, sql, *a):
        if "count(*)" in sql and "nguoi_dung" in sql:
            # Số người đang hoạt động NHÌN TỪ TRONG GIAO DỊCH, sau khi cầm khoá
            # hạn mức. `nhan_vien_gd` cho phép nó khác con số pool nhìn thấy.
            self.thu_tu.append("dem")
            return self.hop.get("nhan_vien_gd", self.hop.get("nhan_vien", 0))
        return None

    async def execute(self, sql, *a):
        if "pg_advisory_xact_lock" in sql:      # khoá, không phải lệnh ghi
            self.thu_tu.append("khoa_han_muc")
            return
        self.thu_tu.append("ghi")
        self.lenh.append((sql, a))

    def transaction(self):
        return self

    def acquire(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def doi_khoa(self) -> list[bool]:
        return [a[1] for sql, a in self.lenh if sql.startswith("UPDATE nguoi_dung SET khoa")]


@pytest.fixture
def nhan_su(goi, monkeypatch):
    """Gọi thẳng hàm route với CSDL giả; trả hàm `mo(dang_khoa, khoa=False)` -> (kết quả, kết nối)."""
    from agent.api.administration import quyen as q
    from agent.api.administration import tai_khoan
    from agent.api.operations import nhan_su as ns

    async def _rong(*a, **k):
        return {}

    async def _tap_rong(*a, **k):
        return set()

    async def _dung(*a, **k):
        return True

    async def _khong_viec(*a, **k):
        return {"tong": 0, "so_hoi_thoai": 0, "so_cong_viec": 0}

    monkeypatch.setattr(q, "quyen_cua_nguoi", _tap_rong)
    monkeypatch.setattr(q, "vai_tro_nhay_cam_cua", _rong)
    monkeypatch.setattr(q, "ghi_lich_su", _rong)
    monkeypatch.setattr(q, "_con_nguoi_giu_quyen_song_con", _dung)
    monkeypatch.setattr(ns, "viec_dang_giu", _khong_viec)
    nguoi = {"id": str(uuid.uuid4()), "ten_dang_nhap": "sep", "quyen": ["nguoi_dung.sua"]}

    def mo(dang_khoa: bool | None, khoa: bool = False):
        ket_noi = goi["ket_noi"] = _KetNoiGia(dang_khoa, goi)   # giữ lại: ca bị chặn không trả về gì
        monkeypatch.setattr(tai_khoan.db, "pool", lambda: ket_noi)
        kq = asyncio.run(tai_khoan.khoa_nguoi_dung(
            "nv.c", khoa=khoa, bo_qua_viec=False, xac_nhan_nhay_cam=False, nguoi=nguoi))
        return kq, ket_noi

    goi["mo"] = mo
    goi["nguoi"] = nguoi
    return goi


def test_mo_khoa_khi_goi_da_day_nhan_vien_thi_bi_chan(nhan_su):
    """
    Gói 3 người: khoá C → tạo D → mở khoá C là 4 người đang hoạt động. Chỉ
    đường TẠO hỏi hạn mức thì hạn mức nhân viên là thứ ai cũng vượt được bằng
    hai cú bấm — và `dang_dung()` đếm `NOT khoa` nên con số vượt hiện ngay.
    """
    from fastapi import HTTPException

    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=3)

    with pytest.raises(HTTPException) as loi:
        nhan_su["mo"](True)

    assert loi.value.status_code == 422
    assert "tối đa 3 nhân viên" in str(loi.value.detail) and "nâng gói" in str(loi.value.detail)
    assert nhan_su["ket_noi"].lenh == [], "bị gói chặn mà vẫn ghi vào CSDL"


def test_mo_khoa_bi_chan_tra_dung_ma_va_cau_cua_duong_tao_nguoi_dung(nhan_su, monkeypatch):
    """Một hạn mức, hai đường vào: người dùng phải gặp CÙNG một mã và CÙNG một câu."""
    from fastapi import HTTPException

    from agent.api.administration import tai_khoan

    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=3)
    with pytest.raises(HTTPException) as mo_khoa:
        nhan_su["mo"](True)
    monkeypatch.setattr(tai_khoan.db, "pool", lambda: _KetNoiGia(None, nhan_su))
    with pytest.raises(HTTPException) as tao:
        asyncio.run(tai_khoan.them_nguoi_dung(
            tai_khoan.TaoNguoiDungIn(ten_dang_nhap="nv.d", mat_khau="mat-khau-dai"),
            nguoi=nhan_su["nguoi"]))

    assert (mo_khoa.value.status_code, mo_khoa.value.detail) == \
        (tao.value.status_code, tao.value.detail)
    assert mo_khoa.value.status_code == 422 and "tối đa 3 nhân viên" in mo_khoa.value.detail


def test_mo_khoa_khi_goi_con_cho_thi_duoc(nhan_su):
    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=2)

    kq, ket_noi = nhan_su["mo"](True)

    assert kq["khoa"] is False and ket_noi.doi_khoa() == [False]


def test_goi_day_khong_chan_viec_khoa_va_khong_chan_nguoi_von_dang_mo(nhan_su):
    """Hạn mức chỉ chặn việc THÊM người đang hoạt động. Khoá bớt phải luôn làm được."""
    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=5)                  # đang vượt sẵn (hạ gói): càng phải khoá được

    kq, ket_noi = nhan_su["mo"](False, khoa=True)
    assert kq["khoa"] is True and ket_noi.doi_khoa() == [True]
    # "Mở khoá" một người vốn không bị khoá không thêm ai: không phải lỗi hạn mức.
    kq, ket_noi = nhan_su["mo"](False, khoa=False)
    assert kq["khoa"] is False


def test_khong_gioi_han_thi_mo_khoa_khong_hoi_gi(nhan_su):
    nhan_su["dat"]("khong_gioi_han")
    nhan_su.update(nhan_vien=999)

    _, ket_noi = nhan_su["mo"](True)

    assert ket_noi.doi_khoa() == [False]


# ------------- hai lượt cùng lúc: đếm phải nằm TRONG giao dịch, sau một khoá chung -------------

def test_mo_khoa_dem_trong_giao_dich_sau_khi_cam_khoa_han_muc(nhan_su):
    """
    Đếm qua pool TRƯỚC giao dịch là hai lượt mở khoá cùng lúc đều thấy "còn một
    chỗ" rồi cùng ghi — gói 3 người thành 4. Ở đây pool thấy còn chỗ (2/3) nhưng
    kết nối đang cầm khoá hạn mức thấy đã đầy (3/3): phải tin con số sau khoá.
    """
    from fastapi import HTTPException

    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=2, nhan_vien_gd=3)

    with pytest.raises(HTTPException) as loi:
        nhan_su["mo"](True)

    assert loi.value.status_code == 422 and "tối đa 3 nhân viên" in str(loi.value.detail)
    ket_noi = nhan_su["ket_noi"]
    assert ket_noi.thu_tu == ["khoa_han_muc", "dem"], "phải cầm khoá rồi mới đếm, và không ghi gì"


def test_tao_nguoi_dung_cung_dem_sau_cung_mot_khoa(nhan_su, monkeypatch):
    """Tạo và mở khoá tranh cùng một chỗ trống: phải xếp hàng sau CÙNG một khoá."""
    from fastapi import HTTPException

    from agent.api.administration import tai_khoan

    nhan_su["dat"]("co_ban", nv=3)
    nhan_su.update(nhan_vien=2, nhan_vien_gd=3)
    ket_noi = _KetNoiGia(None, nhan_su)
    monkeypatch.setattr(tai_khoan.db, "pool", lambda: ket_noi)

    with pytest.raises(HTTPException) as loi:
        asyncio.run(tai_khoan.them_nguoi_dung(
            tai_khoan.TaoNguoiDungIn(ten_dang_nhap="nv.d", mat_khau="mat-khau-dai"),
            nguoi=nhan_su["nguoi"]))

    assert loi.value.status_code == 422 and "tối đa 3 nhân viên" in str(loi.value.detail)
    assert ket_noi.thu_tu == ["khoa_han_muc", "dem"] and ket_noi.lenh == []


def test_khong_gioi_han_thi_khong_cam_khoa_han_muc(nhan_su):
    """Gói không giới hạn không được xếp hàng mọi lượt mở khoá sau một cái khoá vô ích."""
    nhan_su["dat"]("khong_gioi_han")
    nhan_su.update(nhan_vien=999)

    _kq, ket_noi = nhan_su["mo"](True)

    assert "khoa_han_muc" not in ket_noi.thu_tu and ket_noi.doi_khoa() == [False]


# ------------------------------------------------- hạn mức kênh trong giao dịch

class _KetNoiKenh:
    """Kết nối đang mở giao dịch của lượt sắp ghi một kênh: ghi lại thứ tự khoá / đếm."""

    def __init__(self, dang_dung: int):
        self.dang_dung = dang_dung
        self.thu_tu: list[tuple[str, object]] = []

    async def execute(self, sql, *a):
        assert "pg_advisory_xact_lock" in sql
        self.thu_tu.append(("khoa", a[0]))

    async def fetchval(self, sql, *a):
        # Cùng phép đếm với `dang_dung()`: kênh cũ và kênh đã tắt không tính.
        assert "channel_accounts" in sql and "is_legacy" in sql and "disabled" in sql
        self.thu_tu.append(("dem", None))
        return self.dang_dung


def test_them_kenh_dem_trong_giao_dich_sau_khi_cam_khoa_han_muc(goi):
    """
    Pool thấy còn một chỗ; trong giao dịch, sau khi cầm khoá, gói đã đầy (lượt
    kia vừa ghi xong). Con số quyết định là con số ĐẾM SAU KHOÁ, trên chính
    kết nối sắp ghi — không phải con số pool.
    """
    goi["dat"]("co_ban", kenh=3)
    goi.update(kenh=2)
    ket_noi = _KetNoiKenh(dang_dung=3)

    with pytest.raises(goi_cuoc.VuotHanMuc, match="tối đa 3 tài khoản kênh"):
        asyncio.run(goi_cuoc.kiem_them_kenh(ket_noi))

    assert [buoc for buoc, _ in ket_noi.thu_tu] == ["khoa", "dem"]
    # Khoá riêng của kênh: thêm kênh không xếp hàng sau lượt mở khoá nhân viên.
    assert ket_noi.thu_tu[0][1] == goi_cuoc.KHOA_HAN_MUC_KENH
    assert goi_cuoc.KHOA_HAN_MUC_KENH != goi_cuoc.KHOA_HAN_MUC_NHAN_VIEN


def test_them_kenh_con_cho_trong_giao_dich_thi_qua(goi):
    goi["dat"]("co_ban", kenh=3)
    ket_noi = _KetNoiKenh(dang_dung=2)

    asyncio.run(goi_cuoc.kiem_them_kenh(ket_noi))

    assert [buoc for buoc, _ in ket_noi.thu_tu] == ["khoa", "dem"]


def test_khong_gioi_han_kenh_thi_khong_cam_khoa_han_muc(goi):
    """Gói không giới hạn không được xếp hàng mọi lượt nối kênh sau một cái khoá vô ích."""
    goi["dat"]("khong_gioi_han")
    ket_noi = _KetNoiKenh(dang_dung=999)

    asyncio.run(goi_cuoc.kiem_them_kenh(ket_noi))

    assert ket_noi.thu_tu == []

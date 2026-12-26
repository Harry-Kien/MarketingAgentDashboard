"""
Hạn dùng của gói cước — mặt phẳng điều khiển và app cửa hàng.

Trước 26.12.2026 gói không có ngày hết: cửa hàng dùng thử chạy mãi, và người
vận hành không có chỗ nào nhìn ra ai đã hết hạn. Canh ở đây:

- tạo mới thì có hạn dùng thử; cửa hàng có từ trước thì KHÔNG tự nhiên có hạn;
- gia hạn cộng từ ngày hết hạn cũ, không ăn mất những ngày đã trả tiền;
- quá hạn thì AI ngừng TRƯỚC, người vẫn trả lời khách; hết ân hạn mới tạm dừng;
- tạm dừng vì hạn luôn được báo, không bao giờ xoá dữ liệu;
- người vận hành tự tay tạm dừng thì gia hạn KHÔNG tự bật lại.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import date, timedelta

import pytest

from agent import goi_cuoc
from agent.config import Settings
from scripts.deployment import cua_hang as ch
from scripts.deployment import han_goi

NAY = date(2026, 12, 26)


class _Runner:
    def __init__(self):
        self.lenh: list[tuple[list[str], object]] = []
        self.danh_sach: list[dict] = []

    def __call__(self, lenh, *, dau_vao=None, cwd=None, nhi_phan=False):
        self.lenh.append((list(lenh), dau_vao))
        out = ""
        if "inspect" in lenh:
            out = "healthy\n"
        elif isinstance(dau_vao, str) and "json_agg" in dau_vao:
            out = json.dumps(self.danh_sach)
        return subprocess.CompletedProcess(lenh, 0, out, "")

    def sql(self) -> str:
        return "\n".join(d for _, d in self.lenh if isinstance(d, str))

    def docker(self) -> list[list[str]]:
        return [x for x, _ in self.lenh if x[:2] == ["docker", "compose"]]


@pytest.fixture
def mp(tmp_path, monkeypatch):
    monkeypatch.setattr(ch.time, "sleep", lambda s: None)
    r = _Runner()
    ch.khoi_tao(goc=tmp_path)
    return ch.MatPhang(chay=r, goc=tmp_path), r


def _co_cua_hang(mp, *, het_han, trang_thai="chay", dung_vi_han=False, nhac=None, ma="shopa"):
    m, r = mp
    noi = m.thu_muc / ma
    noi.mkdir(parents=True)
    (noi / ".env").write_text("WEBHOOK_SECRET=bi-mat\nGOI_CUOC=co_ban\n", encoding="utf-8")
    r.danh_sach.append({"ma": ma, "ten": "Shop", "ten_mien": f"{ma}.vi-du.vn", "goi": "co_ban",
                        "trang_thai": trang_thai, "dung_vi_han": dung_vi_han,
                        "het_han": het_han.isoformat() if het_han else None,
                        "nhac_han": nhac})
    return noi


# ------------------------------------------------------------ mặt phẳng điều khiển

def test_tao_moi_co_han_dung_thu_o_ca_so_lan_env(mp):
    m, r = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    han = han_goi.hom_nay() + timedelta(days=han_goi.NGAY_DUNG_THU)
    assert f"GOI_HET_HAN={han}" in (m.thu_muc / "shopa" / ".env").read_text(encoding="utf-8")
    assert f"het_han = '{han}'" in r.sql()


def test_bang_cu_duoc_them_cot_va_cua_hang_cu_khong_tu_nhien_co_han():
    assert "ADD COLUMN IF NOT EXISTS het_han DATE" in ch.SQL_DIEU_KHIEN
    assert "het_han DATE NOT NULL" not in ch.SQL_DIEU_KHIEN
    assert "het_han DATE DEFAULT" not in ch.SQL_DIEU_KHIEN


@pytest.mark.parametrize("cu, thang, moi", [
    (date(2027, 1, 10), 1, date(2027, 2, 10)),   # còn hạn: cộng tiếp, không mất ngày
    (date(2026, 11, 1), 1, date(2027, 1, 26)),   # đã quá hạn: tính từ hôm nay
    (None, 2, date(2027, 2, 26)),
    (date(2027, 1, 31), 1, date(2027, 2, 28)),   # tháng ngắn hơn
])
def test_ngay_gia_han(cu, thang, moi):
    assert han_goi.cong_thang(cu, thang, NAY) == moi


@pytest.mark.parametrize("thang", [0, -1, 61])
def test_so_thang_vo_ly_bi_chan(thang):
    with pytest.raises(ValueError):
        han_goi.cong_thang(None, thang, NAY)


def test_gia_han_ghi_env_giu_bi_mat_va_dung_lai_app(mp):
    m, r = mp
    noi = _co_cua_hang(mp, het_han=NAY + timedelta(days=3))
    moi = m.gia_han("shopa", thang=1, nay=NAY)
    env = (noi / ".env").read_text(encoding="utf-8")
    assert f"GOI_HET_HAN={moi}" in env and "WEBHOOK_SECRET=bi-mat" in env
    assert "nhac_han = NULL" in r.sql()
    assert any("--force-recreate" in x for x in r.docker())


def test_gia_han_bat_lai_cua_hang_bi_dung_vi_han(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY - timedelta(days=30), trang_thai="tam_dung", dung_vi_han=True)
    m.gia_han("shopa", thang=1, nay=NAY)
    assert "trang_thai = 'chay'" in r.sql()


def test_gia_han_khong_bat_cua_hang_nguoi_tu_tay_dung(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY, trang_thai="tam_dung")
    m.gia_han("shopa", thang=1, nay=NAY)
    assert "trang_thai = 'chay'" not in r.sql() and r.docker() == []


def test_gia_han_ma_la_thi_bao(mp):
    with pytest.raises(ch.LoiCuaHang):
        mp[0].gia_han("khongco", thang=1, nay=NAY)


@pytest.mark.parametrize("con, viec", [
    (8, None), (7, "nhac"), (1, "nhac"), (0, "nhac"), (-1, "het_han"),
    (-han_goi.NGAY_AN_HAN, "het_han"), (-han_goi.NGAY_AN_HAN - 1, "tam_dung"),
])
def test_moc_han(con, viec):
    v = han_goi.viec_can_lam(NAY + timedelta(days=con), None, NAY)
    assert (v and v.loai) == viec


def test_nhac_moi_moc_mot_lan_va_khong_co_han_thi_thoi():
    v = han_goi.viec_can_lam(NAY + timedelta(days=6), None, NAY)
    assert v is not None
    assert han_goi.viec_can_lam(NAY + timedelta(days=5), v.moc, NAY) is None
    assert han_goi.viec_can_lam(NAY + timedelta(days=3), v.moc, NAY) is not None
    assert han_goi.viec_can_lam(None, None, NAY) is None


def test_quet_het_an_han_thi_tam_dung_va_bao_khong_xoa(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY - timedelta(days=han_goi.NGAY_AN_HAN + 1))
    viec = m.quet_han(nay=NAY)
    assert len(viec) == 1 and "tạm dừng" in viec[0] and "shopa" in viec[0]
    assert "dung_vi_han = true" in r.sql()
    assert ["docker", "compose", "-p", "cskh-shopa", "stop"] in r.docker()
    assert "DROP" not in r.sql()


def test_chua_bao_duoc_ai_thi_khong_danh_dau_da_nhac(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY + timedelta(days=2))
    assert m.quet_han(nay=NAY, bao=lambda _: False)
    assert "nhac_han = '" not in r.sql()
    m.quet_han(nay=NAY)
    assert "nhac_han = '3'" in r.sql()


def test_quet_bo_qua_cua_hang_da_dung_san(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY - timedelta(days=90), trang_thai="tam_dung")
    assert m.quet_han(nay=NAY) == [] and r.docker() == []


def test_mot_cua_hang_hong_khong_chan_cua_hang_sau(mp, monkeypatch):
    m, r = mp
    qua = NAY - timedelta(days=60)
    _co_cua_hang(mp, het_han=qua, ma="shopa")
    _co_cua_hang(mp, het_han=qua, ma="shopb")
    that = m.doi_trang_thai

    def hong(ma, lenh, **kw):
        if ma == "shopa":
            raise ch.LoiCuaHang("docker chết")
        that(ma, lenh, **kw)
    monkeypatch.setattr(m, "doi_trang_thai", hong)
    viec = m.quet_han(nay=NAY)
    assert "HỎNG" in viec[0] and "tạm dừng" in viec[1]


def test_nguoi_van_hanh_tu_bat_lai_thi_xoa_dau_dung_vi_han(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=NAY, trang_thai="tam_dung", dung_vi_han=True)
    m.doi_trang_thai("shopa", "chay")
    assert "dung_vi_han = false" in r.sql()


def test_doi_goi_cua_hang_tam_dung_khong_bat_lai_container(mp):
    """
    Cửa hàng hết ân hạn đã bị dừng. Đổi gói mà `up -d --force-recreate` là nó
    chạy ngầm trở lại: sổ vẫn ghi tạm dừng, Caddy không trỏ tới, `quet_han`
    bỏ qua — một cửa hàng chưa đóng tiền gửi nốt tin tồn mà không ai thấy.
    """
    m, r = mp
    noi = _co_cua_hang(mp, het_han=NAY - timedelta(days=30), trang_thai="tam_dung",
                       dung_vi_han=True)

    da_dung_lai = m.doi_goi("shopa", "chuyen_nghiep")

    env = (noi / ".env").read_text(encoding="utf-8")
    assert "GOI_CUOC=chuyen_nghiep" in env and "GIOI_HAN_KENH=10" in env
    assert "WEBHOOK_SECRET=bi-mat" in env
    assert "goi = 'chuyen_nghiep'" in r.sql()
    assert r.docker() == [], "đổi gói đã bật lại container của cửa hàng tạm dừng"
    assert "trang_thai = 'chay'" not in r.sql()
    assert da_dung_lai is False


def test_doi_goi_cua_hang_dang_chay_thi_van_dung_lai_app(mp):
    m, r = mp
    _co_cua_hang(mp, het_han=None)

    assert m.doi_goi("shopa", "chuyen_nghiep") is True

    assert ["docker", "compose", "-p", "cskh-shopa", "up", "-d", "--force-recreate",
            "app"] in r.docker()


def test_doi_goi_ma_la_thi_bao_ro(mp):
    with pytest.raises(ch.LoiCuaHang, match="khongco"):
        mp[0].doi_goi("khongco", "co_ban")


@pytest.mark.parametrize("trang_thai, dung_vi_han, phai_co", [
    ("tam_dung", True, "gia_han"), ("tam_dung", False, "cua_hang chay shopa")])
def test_lenh_goi_cua_hang_tam_dung_noi_ro_khi_nao_co_hieu_luc(
        mp, monkeypatch, capsys, trang_thai, dung_vi_han, phai_co):
    m, _ = mp
    _co_cua_hang(mp, het_han=NAY - timedelta(days=30), trang_thai=trang_thai,
                 dung_vi_han=dung_vi_han)
    monkeypatch.setattr(ch, "MatPhang", lambda **kw: m)

    assert ch.main(["goi", "shopa", "co_ban"]) == 0

    out = capsys.readouterr().out
    assert "Đã dựng lại app" not in out, "in 'đã dựng lại' cho một cửa hàng không hề được dựng"
    assert "tạm dừng" in out and "bật lại" in out and phai_co in out


def test_lenh_quet_han_nam_trong_lich_cua_vps():
    kich_ban = (ch.TRIEN_KHAI / "cai_vps.sh").read_text(encoding="utf-8")
    assert "cua_hang quet_han" in kich_ban


# ------------------------------------------------------------ app cửa hàng

def _dat_han(monkeypatch, ngay):
    monkeypatch.setattr(goi_cuoc.settings, "goi_het_han", ngay)
    monkeypatch.setattr(goi_cuoc.settings, "gioi_han_hoi_thoai_ai_thang", 0)
    monkeypatch.setattr(goi_cuoc, "hom_nay", lambda: NAY)


def test_env_trong_la_khong_co_han_va_ngay_sai_thi_khong_len(monkeypatch):
    monkeypatch.setenv("GOI_HET_HAN", "")
    assert Settings(_env_file=None).goi_het_han is None
    monkeypatch.setenv("GOI_HET_HAN", "2027-01-05")
    assert Settings(_env_file=None).goi_het_han == date(2027, 1, 5)
    monkeypatch.setenv("GOI_HET_HAN", "mai")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


@pytest.mark.parametrize("lech, trang_thai", [
    (None, "khong_han"), (30, "con_han"), (7, "sap_het"), (0, "sap_het"), (-1, "het_han")])
def test_trang_thai_han(monkeypatch, lech, trang_thai):
    _dat_han(monkeypatch, None if lech is None else NAY + timedelta(days=lech))
    assert goi_cuoc.han_dung().trang_thai == trang_thai


def test_het_han_thi_ai_chuyen_nguoi_kem_ly_do(monkeypatch):
    from agent.ai_agent import agent_bat
    monkeypatch.setattr(agent_bat.runtime, "enabled", lambda: True)
    monkeypatch.setattr(agent_bat.runtime, "co_nguon_csdl", lambda: False)
    _dat_han(monkeypatch, NAY - timedelta(days=1))
    hoi_thoai = {"id": None, "status": "auto", "mode": "auto"}
    kq = asyncio.run(agent_bat.agent_duoc_tra_loi(None, hoi_thoai))
    assert not kq.duoc and "hết hạn" in kq.ly_do and "25/12/2026" in kq.ly_do
    _dat_han(monkeypatch, NAY)
    assert asyncio.run(agent_bat.agent_duoc_tra_loi(None, hoi_thoai)).duoc

"""
Sao lưu mã hoá + bản ngoài máy.

Bản sao lưu chứa SĐT, địa chỉ, ảnh da của khách (dữ liệu nhạy cảm — Luật
BVDLCN 91/2025). Ba ràng buộc:
  1. có mật khẩu thì KHÔNG còn bản thường nào trên đĩa;
  2. bản chưa mã hoá KHÔNG BAO GIỜ được chép ra ngoài máy;
  3. mã hoá không được làm hỏng phép thử phục hồi — phục hồi phải đọc được.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.deployment import goi_ma_hoa
from scripts.maintenance import sao_luu as sl

SQL = b"CREATE TABLE t (id int);\nINSERT INTO t VALUES (1);\n" + sl.DAU_KET_THUC + b"\n"


@pytest.fixture
def kho(tmp_path, monkeypatch):
    k = tmp_path / "backup"
    monkeypatch.setattr(sl, "KHO", k)
    monkeypatch.setattr(sl, "DAU_MOC_NGOAI", tmp_path / ".sao_luu_ra_ngoai_may")
    monkeypatch.setattr(sl, "_container", lambda: "marketing-agent-db-1")
    monkeypatch.setattr(sl.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout=SQL, stderr=b""))
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "")
    monkeypatch.setattr(sl.settings, "sao_luu_thu_muc_ngoai", "")
    return k


def test_co_mat_khau_thi_khong_con_ban_thuong(kho, monkeypatch):
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "mk-thu-nghiem-dai")
    ok, ghi = sl.sao_luu_db(kho / "db-20261028-010000.sql.gz")
    assert ok and "đã mã hoá" in ghi
    assert [p.name for p in kho.iterdir()] == ["db-20261028-010000.sql.gz.cskh"]
    tep = kho / "db-20261028-010000.sql.gz.cskh"
    assert SQL not in tep.read_bytes() and b"INSERT INTO" not in tep.read_bytes()
    assert sl.doc_ban_db(tep) == SQL
    with pytest.raises(goi_ma_hoa.LoiGoi):
        sl.doc_ban_db(tep, mat_khau="sai")


def test_khong_mat_khau_thi_noi_ro_la_chua_ma_hoa(kho):
    ok, ghi = sl.sao_luu_db(kho / "db-1.sql.gz")
    assert ok and "CHƯA MÃ HOÁ" in ghi
    assert sl.doc_ban_db(kho / "db-1.sql.gz") == SQL


def test_ban_ma_hoa_ma_mat_mat_khau_thi_no_to(kho, monkeypatch):
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "mk")
    sl.sao_luu_db(kho / "db-1.sql.gz")
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "")
    with pytest.raises(goi_ma_hoa.LoiGoi, match="SAO_LUU_MAT_KHAU"):
        sl.doc_ban_db(kho / "db-1.sql.gz.cskh")


def test_chep_ra_ngoai_chi_ban_ma_hoa(kho, tmp_path, monkeypatch):
    ngoai = tmp_path / "OneDrive" / "SaoLuu"
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "mk")
    monkeypatch.setattr(sl.settings, "sao_luu_thu_muc_ngoai", str(ngoai))
    ok, ghi = sl.sao_luu_db(kho / "db-1.sql.gz")
    assert ok and "đã chép ra" in ghi
    assert [p.name for p in ngoai.iterdir()] == ["db-1.sql.gz.cskh"]     # không có tệp ".dang-chep"
    moc = json.loads(sl.DAU_MOC_NGOAI.read_text(encoding="utf-8"))
    assert moc["ok"] is True

    # Bản thường: TỪ CHỐI chép.
    (kho / "db-0.sql.gz").write_bytes(b"x")
    ok, ghi = sl.chep_ra_ngoai(kho / "db-0.sql.gz", str(ngoai))
    assert not ok and "KHÔNG chép bản chưa mã hoá" in ghi
    assert not (ngoai / "db-0.sql.gz").exists()


def test_chep_hong_thi_ghi_dau_moc_hong(kho, tmp_path, monkeypatch):
    la_tep = tmp_path / "khong-phai-thu-muc"
    la_tep.write_text("x")
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "mk")
    monkeypatch.setattr(sl.settings, "sao_luu_thu_muc_ngoai", str(la_tep))
    ok, ghi = sl.sao_luu_db(kho / "db-1.sql.gz")
    assert ok, "bản trong máy vẫn tốt — hỏng chép ra ngoài không được làm hỏng cả lượt"
    assert "KHÔNG chép ra ngoài được" in ghi
    assert json.loads(sl.DAU_MOC_NGOAI.read_text(encoding="utf-8"))["ok"] is False


def test_giu_n_ban_tinh_chung_hai_loai(kho, monkeypatch):
    kho.mkdir()
    for i in range(1, 6):
        (kho / f"db-2026102{i}-000000.sql.gz").write_bytes(b"x")
    for i in range(6, 9):
        (kho / f"db-2026102{i}-000000.sql.gz.cskh").write_bytes(b"x")
    sl.don_ban_cu(3)
    assert [p.name for p in sl.ban_db()] == [
        "db-20261026-000000.sql.gz.cskh", "db-20261027-000000.sql.gz.cskh",
        "db-20261028-000000.sql.gz.cskh"]


def test_ban_dat_ten_tay_khong_bi_coi_la_moi_nhat(kho):
    """
    Đo 26.12.2026: `db-truoc-nang-cap-2026-12-14` đứng sau `db-20261225-…`
    khi xếp theo tên (chữ đứng sau số), nên `--thu-phuc-hoi` thử bản cũ 11
    ngày rồi báo ĐẠT — xanh giả cho đúng bản cần phục hồi.
    """
    kho.mkdir()
    for ten in ("db-truoc-nang-cap-2026-12-14.sql.gz", "db-20261215-192445.sql.gz",
                "db-20261225-163631.sql.gz"):
        (kho / ten).write_bytes(b"x")
    assert sl.ban_db()[-1].name == "db-20261225-163631.sql.gz"


def test_don_ban_cu_khong_dem_va_khong_xoa_ban_dat_ten_tay(kho, tmp_path, monkeypatch):
    """Người tự giữ một mốc thì máy không được xoá nó, cũng không để nó chiếm chỗ bản mới."""
    ngoai = tmp_path / "ngoai"
    monkeypatch.setattr(sl.settings, "sao_luu_thu_muc_ngoai", str(ngoai))
    tay = "db-truoc-nang-cap-2026-12-14.sql.gz.cskh"
    for thu_muc in (kho, ngoai):
        thu_muc.mkdir()
        (thu_muc / tay).write_bytes(b"x")
        for ngay in range(21, 26):
            (thu_muc / f"db-202612{ngay}-000000.sql.gz.cskh").write_bytes(b"x")
    assert sl.don_ban_cu(3) == 4
    for thu_muc in (kho, ngoai):
        assert {p.name for p in thu_muc.iterdir()} == {
            tay, *(f"db-202612{ngay}-000000.sql.gz.cskh" for ngay in (23, 24, 25))}


@pytest.mark.parametrize("giu", [0, -1])
def test_giu_0_la_khong_don_chu_khong_phai_xoa_sach(kho, tmp_path, monkeypatch, giu):
    """
    `--giu 0` / `SAO_LUU_GIU_LAI=0` từng xoá SẠCH mọi bản — kể cả bản vừa tạo
    xong — rồi `main` in "Xong" và thoát 0. Ở mọi cấu hình khác của kho, 0
    nghĩa là "không giới hạn"; ở đây nó phải nghĩa là KHÔNG dọn.
    """
    ngoai = tmp_path / "ngoai"
    monkeypatch.setattr(sl.settings, "sao_luu_thu_muc_ngoai", str(ngoai))
    for thu_muc in (kho, ngoai):
        thu_muc.mkdir()
        for ngay in range(21, 26):
            (thu_muc / f"db-202612{ngay}-000000.sql.gz.cskh").write_bytes(b"x")
    (kho / "knowledge-20261225-000000.tar.gz").write_bytes(b"x")
    (kho / "tep-20261225-000000.tar.gz.cskh").write_bytes(b"x")
    truoc = {p.name for p in kho.iterdir()}

    assert sl.don_ban_cu(giu) == 0

    assert {p.name for p in kho.iterdir()} == truoc and len(truoc) == 7
    assert len(list(ngoai.iterdir())) == 5


def test_moi_noi_doc_sao_luu_deu_hieu_ban_ma_hoa():
    """Bật mã hoá mà một chỗ chỉ tìm *.sql.gz là chỗ đó báo 'chưa có bản sao nào' — đỏ giả."""
    goc = Path(__file__).resolve().parents[3]
    assert ".cskh" in (goc / "agent" / "suc_khoe.py").read_text(encoding="utf-8")
    src = (goc / 'scripts/maintenance/sao_luu.py').read_text(encoding="utf-8")
    i = src.index("def thu_phuc_hoi(")
    assert "ban_db()" in src[i:i + 2000] and "doc_ban_db(" in src[i:i + 2500]


# ------------------------------------------------------------------ san_sang

def test_san_sang_ma_hoa_sao_luu():
    from datetime import datetime, timedelta, timezone

    from scripts.maintenance.san_sang import CANH_BAO, DU, doc_ma_hoa_sao_luu as doc

    moi = {"luc": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(), "ok": True}
    cu = {"luc": (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(), "ok": True}
    assert doc(False, False, False, None)["muc"] == CANH_BAO
    assert doc(True, False, True, moi)["muc"] == CANH_BAO          # mật khẩu có, bản mới vẫn thường
    assert doc(True, True, False, None)["muc"] == CANH_BAO          # chỉ một bản cùng máy
    assert doc(True, True, True, cu)["muc"] == CANH_BAO             # bản ngoài máy cũ
    assert doc(True, True, True, {**moi, "ok": False, "ghi": "USB rút"})["muc"] == CANH_BAO
    assert doc(True, True, True, moi)["muc"] == DU


def test_ho_so_bvdlcn_khai_dung_cau_hinh(monkeypatch):
    from scripts.reporting import sinh_ho_so_bvdlcn as h

    monkeypatch.setattr(h.settings, "sao_luu_mat_khau", "")
    assert "chưa mã hoá" in h.sinh() and "mã hoá AES-256-GCM" not in h.sinh()
    monkeypatch.setattr(h.settings, "sao_luu_mat_khau", "mk")
    monkeypatch.setattr(h.settings, "sao_luu_thu_muc_ngoai", "")
    assert "mã hoá AES-256-GCM" in h.sinh() and "Chưa có bản ngoài máy" in h.sinh()


# ------------------------------------------------------------------ ping "còn sống"

def test_ping_con_song(monkeypatch):
    from scripts.maintenance import canh_gac_ngoai as cg

    goi: list[str] = []

    class _R:
        def close(self):
            pass

    def mo(req, timeout=0):
        goi.append(req.full_url)
        return _R()

    monkeypatch.setattr(cg.urllib.request, "urlopen", mo)
    assert cg.ping_con_song(True, "https://hc-ping.com/abc") == "đã ping"
    assert cg.ping_con_song(False, "https://hc-ping.com/abc/") == "đã ping /fail"
    assert goi == ["https://hc-ping.com/abc", "https://hc-ping.com/abc/fail"]
    assert "chưa đặt" in cg.ping_con_song(True, "")


def test_ping_hong_khong_nem_khong_lo_url(monkeypatch):
    from scripts.maintenance import canh_gac_ngoai as cg

    def no(*a, **k):
        raise cg.urllib.error.URLError("mất mạng")
    monkeypatch.setattr(cg.urllib.request, "urlopen", no)
    kq = cg.ping_con_song(True, "https://hc-ping.com/bi-mat-uuid")
    assert "hỏng" in kq and "bi-mat-uuid" not in kq


def test_nguoi_canh_ping_moi_luot():
    import inspect

    from scripts.maintenance import canh_gac_ngoai as cg

    assert "ping_con_song(song)" in inspect.getsource(cg.main)


def test_san_sang_ping():
    from scripts.maintenance.san_sang import CANH_BAO, DU, doc_ping_con_song

    assert doc_ping_con_song(False)["muc"] == CANH_BAO
    assert doc_ping_con_song(True)["muc"] == DU



# ------------------------------------------------------------------ rà soát 28.10.2026

def test_bat_mat_khau_thi_ma_hoa_lai_ban_cu_giu_moc_thoi_gian(kho, monkeypatch):
    import os

    sl.sao_luu_db(kho / "db-20261001-000000.sql.gz")            # chưa có mật khẩu: bản thường
    cu = kho / "db-20261001-000000.sql.gz"
    os.utime(cu, (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr(sl.settings, "sao_luu_mat_khau", "mk")
    ok, ghi = sl.sao_luu_db(kho / "db-20261028-000000.sql.gz")
    assert ok and "mã hoá lại 1 bản cũ" in ghi
    ten = sorted(p.name for p in kho.iterdir())
    assert ten == ["db-20261001-000000.sql.gz.cskh", "db-20261028-000000.sql.gz.cskh"]
    da = kho / "db-20261001-000000.sql.gz.cskh"
    assert int(da.stat().st_mtime) == 1_700_000_000 and sl.doc_ban_db(da) == SQL


def test_khong_sao_luu_lai_khi_ban_moi_con_tuoi(kho):
    assert sl.ban_moi_con_tuoi() is False
    sl.sao_luu_db(kho / "db-1.sql.gz")
    assert sl.ban_moi_con_tuoi() is True
    import inspect

    import agent.main as m
    assert "ban_moi_con_tuoi" in inspect.getsource(m.backup_loop)


def test_san_sang_chi_co_tep_tai_lieu_la_chan(tmp_path, monkeypatch):
    """Tệp knowledge-* vẫn ghi mỗi ngày khi pg_dump hỏng — bản cũ nhìn nó mà báo xanh."""
    from scripts.maintenance import san_sang

    (tmp_path / "data" / "backup").mkdir(parents=True)
    (tmp_path / "data" / "backup" / "knowledge-20261028.tar.gz").write_bytes(b"x")
    monkeypatch.setattr(san_sang, "ROOT", tmp_path)
    monkeypatch.setattr(sl, "KHO", tmp_path / "data" / "backup")
    monkeypatch.setattr(san_sang, "trong_silo", lambda: False)
    assert san_sang.kiem_sao_luu()["muc"] == san_sang.CHAN


def test_dau_van_tay_co_khoa_khong_do_nguoc_duoc(monkeypatch):
    import base64
    import hashlib

    from agent.security import du_lieu_ca_nhan as dl

    from agent.config import settings
    monkeypatch.setattr(settings, "credential_master_keys", "1:" + base64.b64encode(b"k" * 32).decode())
    a = dl._dau_van_tay("0967627336")
    assert a != hashlib.sha256(b"0967627336").hexdigest()[:16]     # không phải sha256 trần
    assert a == dl._dau_van_tay("0967627336")                       # ổn định
    # Xoay khoá (thêm version mới) không đổi dấu băm.
    monkeypatch.setattr(settings, "credential_master_keys",
                        "1:" + base64.b64encode(b"k" * 32).decode() + ",2:" + base64.b64encode(b"m" * 32).decode())
    assert dl._dau_van_tay("0967627336") == a


def test_so_khong_con_du_lieu_cung_dong_yeu_cau_xoa():
    import inspect

    from agent.api.administration import pdpd_api

    src = inspect.getsource(pdpd_api.pdpd_xoa)
    assert 'kq.get("khong_con_du_lieu")' in src

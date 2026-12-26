"""
Mặt phẳng điều khiển: những chỗ lệnh báo "xong" mà việc CHƯA xong.

Mỗi ca dưới đây canh một kiểu hỏng im lặng đã đo được trên máy thật:

- `khoi_dong_lai` chỉ `restart` container cũ — `.env` mới và image mới không
  được áp, cửa hàng chạy mã cũ mà `kiem` vẫn xanh;
- `tao` bật app TRƯỚC khi cổng biết khoá của cửa hàng — lần khai tuyến đầu bị
  401 và dòng "Cổng nền tảng" đỏ tới chu kỳ sau;
- lời nhắc sau `tao`/`nhap`/`cong bat`/`cong noi` bảo người vận hành làm điều
  sai (khai webhook của ứng dụng dùng chung về tên miền cửa hàng là cắt tin
  của mọi cửa hàng khác) hoặc báo "đã nối" khi chưa có ứng dụng nào được nối;
- `cong trang_thai` thoát 0 trong khi cổng không xác minh được webhook nào;
- bản sao lưu mã hoá không có lệnh mở;
- nhật ký lỗi của Caddy ghi nguyên mã cấp quyền OAuth và verify token;
- sổ cổng sinh ra dưới umask chặt thì container cổng không đọc được.

Runner giả ghi lại từng lệnh, giống `test_cua_hang_cong.py`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

from scripts.deployment import cua_hang as ch
from scripts.deployment import goi_ma_hoa

GOC = Path(__file__).resolve().parents[3]
NGUON = (GOC / "scripts" / "deployment" / "cua_hang.py").read_text(encoding="utf-8")


class _Runner:
    def __init__(self):
        self.lenh: list[tuple[list[str], object]] = []
        self.danh_sach: list[dict] = []
        self.health = "healthy"
        self.pg_dump = b"PGDMP-du-lieu-khach-0909123456"
        self.trang_thai_cong: object = None
        self.truoc_khi_chay = None          # hàm(lệnh) gọi TRƯỚC khi lệnh "chạy"

    def __call__(self, lenh, *, dau_vao=None, cwd=None, nhi_phan=False):
        lenh = list(lenh)
        if self.truoc_khi_chay:
            self.truoc_khi_chay(lenh)
        self.lenh.append((lenh, dau_vao))
        out: object = ""
        if "pg_dump" in lenh:
            return subprocess.CompletedProcess(lenh, 0, self.pg_dump, b"")
        if "pg_restore" in lenh:
            return subprocess.CompletedProcess(lenh, 0, b"", b"")
        if "curl" in lenh and any("/trang-thai" in x for x in lenh):
            out = self.trang_thai_cong if isinstance(self.trang_thai_cong, str) \
                else json.dumps(self.trang_thai_cong)
        elif "inspect" in lenh:
            out = self.health + "\n"
        elif isinstance(dau_vao, str) and "json_agg" in dau_vao:
            out = json.dumps(self.danh_sach)
        elif isinstance(dau_vao, str) and "count(*)" in dau_vao:
            out = "61\n"
        elif isinstance(dau_vao, str) and "INSERT INTO cua_hang" in dau_vao:
            ma = dau_vao.split("VALUES ('", 1)[1].split("'", 1)[0]
            ten_mien = dau_vao.rsplit("', '", 1)[1].split("'", 1)[0]
            self.danh_sach.append({"ma": ma, "ten_mien": ten_mien, "trang_thai": "chay"})
        elif isinstance(dau_vao, str) and "DELETE FROM cua_hang WHERE ma = '" in dau_vao:
            ma = dau_vao.split("WHERE ma = '", 1)[1].split("'", 1)[0]
            self.danh_sach[:] = [c for c in self.danh_sach if c["ma"] != ma]
        return subprocess.CompletedProcess(lenh, 0, out, "")


@pytest.fixture
def mp(tmp_path, monkeypatch):
    """(mặt phẳng, runner, gốc). `ch.main` cũng dùng đúng mặt phẳng này."""
    monkeypatch.setattr(ch.time, "sleep", lambda s: None)
    r = _Runner()
    ch.khoi_tao(goc=tmp_path, email="ban@vi-du.vn")
    m = ch.MatPhang(chay=r, goc=tmp_path)
    monkeypatch.setattr(ch, "MatPhang", lambda **kw: m)
    return m, r, tmp_path


def _dien(goc: Path, **gia_tri: str) -> None:
    """Người vận hành tự mở .env.nen điền — không qua dòng lệnh."""
    tep = goc / ".env.nen"
    s = tep.read_text(encoding="utf-8")
    for khoa, gt in gia_tri.items():
        assert f"{khoa}=\n" in s, khoa
        s = s.replace(f"{khoa}=\n", f"{khoa}={gt}\n")
    tep.write_text(s, encoding="utf-8", newline="\n")


_META = {"CONG_META_APP_ID": "app-chung", "CONG_META_APP_SECRET": "bi-mat-chung"}
_ZALO = {"CONG_ZALO_OA_APP_ID": "zalo-chung", "CONG_ZALO_OA_SECRET_KEY": "zalo-bi-mat"}


def _compose(r: _Runner, tu: int = 0) -> list[list[str]]:
    return [lenh for lenh, _ in r.lenh[tu:] if lenh[:2] == ["docker", "compose"]]


# ------------------------------------------------------------ 1. khoi_dong_lai

def test_khoi_dong_lai_dung_lai_container_chu_khong_restart(mp):
    m, r, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    truoc = len(r.lenh)

    m.doi_trang_thai("shopa", "khoi_dong_lai")

    compose = _compose(r, truoc)
    # `restart` giữ nguyên container cũ: không đọc lại env_file, không đổi image.
    assert not any("restart" in lenh for lenh in compose), compose
    # Không nêu tên dịch vụ: sidecar cũng phải nhận image mới.
    assert ["docker", "compose", "-p", "cskh-shopa", "up", "-d", "--force-recreate"] in compose


def test_khoi_dong_lai_app_khong_len_thi_khong_bao_xong(mp, capsys):
    m, r, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    r.health = "unhealthy"                       # image mới hỏng: container dựng lại không khoẻ
    capsys.readouterr()

    ma = ch.main(["khoi_dong_lai", "shopa"])

    ra = capsys.readouterr()
    assert ma == 2 and "không lên" in ra.err
    assert "xong" not in ra.out and "đã dựng lại" not in ra.out


def test_khoi_dong_lai_bao_ro_la_da_dung_lai(mp, capsys):
    m, _, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    capsys.readouterr()

    assert ch.main(["khoi_dong_lai", "shopa"]) == 0

    assert "dựng lại" in capsys.readouterr().out


def test_khoi_dong_lai_khong_cho_cua_hang_tam_dung_chay_lai(mp):
    m, r, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    r.danh_sach[0]["trang_thai"] = "tam_dung"
    truoc = len(r.lenh)

    # Dựng lại là BẬT container: cửa hàng tạm dừng sẽ lặng lẽ gửi nốt tin tồn
    # trong khi sổ vẫn ghi nó tạm dừng và Caddy không trỏ tới nó.
    with pytest.raises(ch.LoiCuaHang, match="tạm dừng"):
        m.doi_trang_thai("shopa", "khoi_dong_lai")

    assert not _compose(r, truoc)


def test_khoi_dong_lai_ma_khong_co_thi_bao_ro(mp):
    m, r, _ = mp

    with pytest.raises(ch.LoiCuaHang, match="shopx"):
        m.doi_trang_thai("shopx", "khoi_dong_lai")

    assert not _compose(r)


def test_tam_dung_va_chay_van_nhu_cu(mp):
    m, r, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    truoc = len(r.lenh)

    m.doi_trang_thai("shopa", "tam_dung")
    m.doi_trang_thai("shopa", "chay")

    compose = _compose(r, truoc)
    assert ["docker", "compose", "-p", "cskh-shopa", "stop"] in compose
    assert ["docker", "compose", "-p", "cskh-shopa", "up", "-d"] in compose


# ------------------------------------------------- 2. sổ cổng TRƯỚC khi app chạy

def _so_luc_bat_app(r: _Runner, goc: Path, ma: str) -> list[dict]:
    """Ghi lại sổ cổng đúng lúc container app của `ma` được cho CHẠY."""
    thay: list[dict] = []

    def nhin(lenh: list[str]) -> None:
        if (lenh[:2] == ["docker", "compose"] and f"cskh-{ma}" in lenh and "up" in lenh
                and "--no-start" not in lenh):
            tep = goc / "cong" / "cua_hang.json"
            thay.append(json.loads(tep.read_text(encoding="utf-8"))["cua_hang"]
                        if tep.exists() else {})

    r.truoc_khi_chay = nhin
    return thay


def test_tao_ghi_so_cong_truoc_khi_bat_app(mp):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META, **_ZALO)
    thay = _so_luc_bat_app(r, goc, "shopa")

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    # App khai tuyến ngay lúc khởi động. Cổng chưa có dấu khoá của nó thì trả
    # 401, và cửa hàng mới mang dòng "Cổng nền tảng" đỏ tới chu kỳ sau.
    khoa = ch.doc_env_cua_hang(goc / "cua_hang" / "shopa" / ".env")["CONG_NEN_TANG_KHOA"]
    assert len(thay) == 1, thay
    assert thay[0].get("shopa", {}).get("khoa_sha256") == hashlib.sha256(khoa.encode()).hexdigest()
    assert thay[0]["shopa"]["dang_chay"] is True


def test_nhap_cua_hang_mang_khoa_cong_cung_ghi_so_truoc_khi_bat_app(mp, tmp_path):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    # Gói chuyển nhà từ một máy đã qua cổng mang theo khoá cổng trong cấu hình.
    noi = m._chuan_bi("shopb", "shopb.vi-du.vn", None,
                      them_env={"CONG_NEN_TANG_KHOA": "khoa-mang-theo", "MA_CUA_HANG": "shopb"})
    tam = tmp_path / "goi-mo"
    tam.mkdir()
    (tam / "csdl.dump").write_bytes(b"PGDMP")
    (tam / "du_lieu.tar").write_bytes(b"TAR")
    thay = _so_luc_bat_app(r, goc, "shopb")

    m._nhap_csdl_va_bat("shopb", "Shop B", "shopb.vi-du.vn", noi, tam, {"so_tin": 61}, False)

    assert len(thay) == 1, thay
    assert thay[0].get("shopb", {}).get("khoa_sha256") == \
        hashlib.sha256(b"khoa-mang-theo").hexdigest()


def test_nhap_do_dang_thi_cua_hang_roi_so_cong(mp, tmp_path):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    noi = m._chuan_bi("shopb", "shopb.vi-du.vn", None,
                      them_env={"CONG_NEN_TANG_KHOA": "khoa-mang-theo", "MA_CUA_HANG": "shopb"})
    tam = tmp_path / "goi-mo"
    tam.mkdir()
    (tam / "csdl.dump").write_bytes(b"PGDMP")
    (tam / "du_lieu.tar").write_bytes(b"TAR")
    r.health = "unhealthy"                       # app nhập về không lên

    with pytest.raises(ch.LoiCuaHang, match="không lên"):
        m._nhap_csdl_va_bat("shopb", "Shop B", "shopb.vi-du.vn", noi, tam, {"so_tin": 61}, False)
    m._don_nhap_do("shopb")                      # `nhap` gọi đúng hàm này khi hỏng

    # Sổ giờ được ghi TRƯỚC khi bật app, nên dọn nhập dở phải gỡ cả dòng trong
    # sổ: để lại là cổng giữ tuyến cho một cửa hàng không còn tồn tại.
    so = json.loads((goc / "cong" / "cua_hang.json").read_text(encoding="utf-8"))["cua_hang"]
    assert "shopb" not in so
    assert not (goc / "cua_hang" / "shopb").exists()


# ------------------------------------------------- 2b. gói cước sau khi `nhap`

_MAY_CU = {"CREDENTIAL_MASTER_KEYS": "1:" + base64.b64encode(b"\x07" * 32).decode(),
           "GIO_LAM_VIEC": "8-22"}
_KHOA_HAN_MUC = ("GIOI_HAN_KENH", "GIOI_HAN_NHAN_VIEN", "GIOI_HAN_HOI_THOAI_AI_THANG")


def _goi_chuyen_nha(thu_muc: Path, cau_hinh: dict[str, str]) -> tuple[Path, str]:
    """Gói chuyển nhà mã hoá THẬT, đúng bố cục `chuyen_nha.dong_goi`, 61 tin như runner đếm."""
    import io
    import tarfile

    from scripts.deployment import chuyen_nha

    manifest = {"phien_ban": chuyen_nha.PHIEN_BAN, "so_tin": 61, "so_hoi_thoai": 7,
                "so_khach": 5, "erp": []}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for ten, nd in (("manifest.json", json.dumps(manifest).encode()),
                        ("cau_hinh.json", json.dumps(cau_hinh).encode()),
                        ("csdl.dump", b"PGDMP"), ("du_lieu.tar", b"TAR")):
            muc = tarfile.TarInfo(ten)
            muc.size = len(nd)
            tar.addfile(muc, io.BytesIO(nd))
    buf.seek(0)
    goi = thu_muc / "goi-thu.cskh"
    with goi.open("wb") as f:
        goi_ma_hoa.ma_hoa(buf, f, "mat-khau-goi-thu")
    return goi, "mat-khau-goi-thu"


def _sql_da_chay(r: _Runner) -> list[str]:
    return [dv for _, dv in r.lenh if isinstance(dv, str)]


@pytest.mark.parametrize("goi_may_cu", [None, ""])
def test_nhap_tu_may_cu_khong_bi_bop_ve_han_muc_dung_thu(mp, tmp_path, monkeypatch, goi_may_cu):
    """
    `.env` máy cũ không có GOI_*: cửa hàng ấy đang chạy KHÔNG giới hạn. Nhập
    lên VPS mà nhận hạn mức dùng thử (200 hội thoại AI/tháng) là cửa hàng
    thật chuyển giữa tháng hết lượt ngay lần khởi động đầu — AI chuyển người
    MỌI khách mới, và người vận hành chỉ biết khi chủ shop gọi.
    """
    m, r, goc = mp
    cau_hinh = dict(_MAY_CU) if goi_may_cu is None else {**_MAY_CU, "GOI_CUOC": goi_may_cu}
    goi, mk = _goi_chuyen_nha(tmp_path, cau_hinh)

    kq = m.nhap("shopx", "Shop X", "x.vi-du.vn", goi, mk)

    env = ch.doc_env_cua_hang(goc / "cua_hang" / "shopx" / ".env")
    assert env["GOI_CUOC"] == "khong_gioi_han"
    assert [env[k] for k in _KHOA_HAN_MUC] == ["0", "0", "0"]
    assert env["GIO_LAM_VIEC"] == "8-22", "cấu hình mang theo khác vẫn phải tới nơi"
    # Sổ điều khiển nói cùng một điều với .env — `liet_ke` đọc sổ.
    sql = _sql_da_chay(r)
    i_dang_ky = next(i for i, s in enumerate(sql) if "INSERT INTO cua_hang" in s)
    i_goi = next(i for i, s in enumerate(sql)
                 if "UPDATE cua_hang SET goi = 'khong_gioi_han'" in s and "'shopx'" in s)
    assert i_dang_ky < i_goi
    assert kq["goi"] == "khong_gioi_han"
    # App đọc ĐÚNG những khoá này: tên khoá lệch là hạn mức lặng lẽ không áp.
    from agent.config import Settings
    for k in ("GOI_CUOC", *_KHOA_HAN_MUC):
        monkeypatch.setenv(k, env[k])
    cai = Settings(_env_file=None)
    assert (cai.gioi_han_kenh, cai.gioi_han_nhan_vien, cai.gioi_han_hoi_thoai_ai_thang) == (0, 0, 0)


def test_nhap_giu_nguyen_goi_ma_may_cu_mang_theo(mp, tmp_path):
    m, r, goc = mp
    goi, mk = _goi_chuyen_nha(tmp_path, {
        **_MAY_CU, "GOI_CUOC": "co_ban", "GIOI_HAN_KENH": "3", "GIOI_HAN_NHAN_VIEN": "5",
        "GIOI_HAN_HOI_THOAI_AI_THANG": "1500"})

    kq = m.nhap("shopx", "Shop X", "x.vi-du.vn", goi, mk)

    noi_dung = (goc / "cua_hang" / "shopx" / ".env").read_text(encoding="utf-8")
    env = ch.doc_env_cua_hang(goc / "cua_hang" / "shopx" / ".env")
    assert env["GOI_CUOC"] == "co_ban"
    assert [env[k] for k in _KHOA_HAN_MUC] == ["3", "5", "1500"]
    assert noi_dung.count("GOI_CUOC=") == 1, "hai dòng GOI_CUOC là app đọc dòng nào tuỳ may rủi"
    assert any("UPDATE cua_hang SET goi = 'co_ban'" in s for s in _sql_da_chay(r))
    assert kq["goi"] == "co_ban"


def test_nhap_goi_mang_theo_thieu_han_muc_thi_khong_muon_han_muc_dung_thu(mp, tmp_path):
    """Máy cũ khai tên gói mà không khai hạn mức thì đang chạy với mặc định của app: 0."""
    m, _, goc = mp
    goi, mk = _goi_chuyen_nha(tmp_path, {**_MAY_CU, "GOI_CUOC": "co_ban"})

    m.nhap("shopx", "Shop X", "x.vi-du.vn", goi, mk)

    env = ch.doc_env_cua_hang(goc / "cua_hang" / "shopx" / ".env")
    assert env["GOI_CUOC"] == "co_ban"
    assert [env[k] for k in _KHOA_HAN_MUC] == ["0", "0", "0"]


def test_tao_moi_van_o_goi_dung_thu_ca_env_lan_so(mp):
    """Nới cho `nhap` không được nới luôn cho `tao`: cửa hàng mới vẫn là dùng thử."""
    m, r, goc = mp

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    env = ch.doc_env_cua_hang(goc / "cua_hang" / "shopa" / ".env")
    k, nv, ai = ch.GOI["dung_thu"]
    assert env["GOI_CUOC"] == "dung_thu"
    assert [env[x] for x in _KHOA_HAN_MUC] == [str(k), str(nv), str(ai)]
    assert not any("UPDATE cua_hang SET goi" in s for s in _sql_da_chay(r))
    assert "goi         TEXT NOT NULL DEFAULT 'dung_thu'" in ch.SQL_DIEU_KHIEN


def test_main_nhap_in_goi_va_lenh_doi_goi(mp, tmp_path, capsys):
    _, _, _ = mp
    goi, mk = _goi_chuyen_nha(tmp_path, dict(_MAY_CU))
    tep_mk = tmp_path / "mk.txt"
    tep_mk.write_text(mk + "\n", encoding="utf-8")

    assert ch.main(["nhap", "shopx", "--ten", "Shop X", "--ten-mien", "x.vi-du.vn",
                    "--goi", str(goi), "--mat-khau-tep", str(tep_mk)]) == 0

    out = capsys.readouterr().out
    assert "khong_gioi_han" in out and "cua_hang goi shopx" in out


def test_tai_lieu_len_vps_noi_goi_sau_khi_nhap():
    """Đổi GOI_SAU_NHAP mà quên tài liệu thì người vận hành đọc một gói, máy chạy gói khác."""
    tai_lieu = (GOC / "docs" / "deployment" / "len-vps.md").read_text(encoding="utf-8")
    buoc_nhap = tai_lieu[tai_lieu.index("## 7. Nhập cửa hàng trên VPS"):
                         tai_lieu.index(f"## {ch.BUOC_LEN_VPS_KHAI_WEBHOOK}. ")]
    assert f"`{ch.GOI_SAU_NHAP}`" in buoc_nhap
    assert "scripts.deployment.cua_hang goi " in buoc_nhap


# --------------------------------------------- 3+4. lời nhắc đúng với tình trạng

def _tao(capsys, ma: str = "shopa") -> tuple[int, str, str]:
    capsys.readouterr()
    ket_qua = ch.main(["tao", ma, "--ten", "Shop", "--ten-mien", f"{ma}.vi-du.vn"])
    ra = capsys.readouterr()
    return ket_qua, ra.out, ra.err


def test_tao_khong_co_cong_thi_nhac_khai_webhook_theo_ten_mien_cua_hang(mp, capsys):
    ket_qua, out, err = _tao(capsys)

    assert ket_qua == 0
    assert "khai URL webhook Meta/Zalo theo tên miền ấy" in out
    assert "CẢNH BÁO" not in out + err


def test_tao_qua_cong_thi_khong_bao_khai_webhook_theo_ten_mien_cua_hang(mp, capsys):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META, **_ZALO)

    ket_qua, out, err = _tao(capsys)

    assert ket_qua == 0
    # Làm theo câu cũ trên ứng dụng DÙNG CHUNG là trỏ webhook của mọi cửa hàng
    # về một cửa hàng — tin của các cửa hàng còn lại mất hết.
    assert "khai URL webhook Meta/Zalo theo tên miền ấy" not in out
    assert "KHÔNG khai" in out and "https://noi.vi-du.vn" in out
    assert "Meta" in out and "Zalo OA" in out
    assert "trỏ DNS" in out                      # tên miền cửa hàng vẫn cần cho dashboard
    assert "CẢNH BÁO" not in out + err


def test_tao_qua_cong_chi_dung_chung_meta_thi_noi_rieng_tung_ung_dung(mp, capsys):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META)                          # Zalo OA để trống cả cặp: cố ý không dùng chung

    ket_qua, out, err = _tao(capsys)

    assert ket_qua == 0 and "CẢNH BÁO" not in out + err
    dong_cong = next(d for d in out.splitlines() if "KHÔNG khai" in d)
    assert "Meta" in dong_cong and "Zalo OA" not in dong_cong
    dong_rieng = next(d for d in out.splitlines() if "Zalo OA" in d)
    assert "RIÊNG" in dong_rieng and "shopa.vi-du.vn" in dong_rieng


def test_tao_khi_cong_bat_ma_chua_dien_ung_dung_thi_canh_bao(mp, capsys):
    m, _, _ = mp
    m.cong_bat("noi.vi-du.vn")                   # chưa điền cặp nào

    ket_qua, out, err = _tao(capsys)

    assert ket_qua == 0                          # cửa hàng đã dựng xong; chạy lại `tao` là sai
    assert "CẢNH BÁO" in err
    for khoa in (*_META, *_ZALO):
        assert khoa in err, khoa
    assert "cong bat" in err and "cong noi shopa" in err
    # Cửa hàng đang chạy đường ứng dụng RIÊNG: không được nói webhook do cổng nhận.
    assert "KHÔNG khai" not in out
    assert "khai URL webhook Meta/Zalo theo tên miền ấy" in out


def _noi(capsys, ma: str = "shopa") -> tuple[int, str, str]:
    capsys.readouterr()
    ket_qua = ch.main(["cong", "noi", ma])
    ra = capsys.readouterr()
    return ket_qua, ra.out, ra.err


def test_cong_noi_chua_dien_ung_dung_thi_khong_bao_da_dung_chung(mp, capsys):
    m, _, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.cong_bat("noi.vi-du.vn")

    ket_qua, out, err = _noi(capsys)

    assert ket_qua == 1, "nối mà không ứng dụng nào được dùng chung thì lệnh chưa đạt mục đích"
    assert "CẢNH BÁO" in err
    for khoa in (*_META, *_ZALO):
        assert khoa in err, khoa
    assert "cong bat" in err and "cong noi shopa" in err
    assert "đã nối vào cổng" not in out
    assert "CHƯA" in out
    # Khoá cổng vẫn được ghi (khai tuyến chạy được ngay khi ứng dụng được điền).
    assert ch.doc_env_cua_hang(goc / "cua_hang" / "shopa" / ".env")["CONG_NEN_TANG_KHOA"]


def test_cong_noi_nua_cap_thi_neu_dung_khoa_con_thieu(mp, capsys):
    m, _, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, CONG_META_APP_ID="app-chung", **_ZALO)       # quên secret của Meta

    ket_qua, out, err = _noi(capsys)

    assert ket_qua == 1
    assert "CẢNH BÁO" in err and "CONG_META_APP_SECRET" in err
    assert "CONG_ZALO_OA_SECRET_KEY" not in err and "CONG_META_APP_ID" not in err
    assert "Zalo OA" in out                      # ứng dụng đủ cặp vẫn được nối và được nói ra


def test_cong_noi_du_ung_dung_thi_bao_dung_chung_cai_nao(mp, capsys):
    m, _, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META, **_ZALO)

    ket_qua, out, err = _noi(capsys)

    assert ket_qua == 0 and "CẢNH BÁO" not in out + err
    assert "đã nối vào cổng" in out and "Meta" in out and "Zalo OA" in out
    assert "đăng nhập lại" in out


def test_cong_noi_chi_meta_thi_khong_canh_bao_nhung_noi_ro_zalo_van_rieng(mp, capsys):
    m, _, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META)

    ket_qua, out, err = _noi(capsys)

    assert ket_qua == 0 and "CẢNH BÁO" not in out + err
    assert "Meta" in out
    assert any("Zalo OA" in d and "RIÊNG" in d for d in out.splitlines())


def test_khong_bi_mat_ung_dung_nao_lot_ra_man_hinh(mp, capsys):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META, **_ZALO)

    _, out1, err1 = _tao(capsys)
    _, out2, err2 = _noi(capsys)

    khoa = ch.doc_env_cua_hang(goc / "cua_hang" / "shopa" / ".env")["CONG_NEN_TANG_KHOA"]
    for bi_mat in ("bi-mat-chung", "zalo-bi-mat", khoa):
        assert bi_mat not in out1 + err1 + out2 + err2


def test_nhap_tro_dung_buoc_khai_webhook_trong_tai_lieu():
    dong = "\n".join(ch.nhac_webhook("cskh.vi-du.vn", {}, sau_nhap=True))

    assert "https://cskh.vi-du.vn" in dong and "khai lại webhook" in dong
    assert f"docs/deployment/len-vps.md, bước {ch.BUOC_LEN_VPS_KHAI_WEBHOOK}" in dong
    # Số bước lấy từ CHÍNH tài liệu: đánh số lại tài liệu mà quên mã thì đỏ ở đây.
    tai_lieu = (GOC / "docs" / "deployment" / "len-vps.md").read_text(encoding="utf-8")
    assert re.search(rf"^## {ch.BUOC_LEN_VPS_KHAI_WEBHOOK}\. Khai lại địa chỉ ở Meta và Zalo",
                     tai_lieu, re.M)


def test_nhap_cua_hang_qua_cong_cung_khong_bao_khai_theo_ten_mien():
    env = {"CONG_NEN_TANG_KHOA": "k", "CONG_NEN_TANG_URL": "https://noi.vi-du.vn",
           "CONG_META_APP_ID": "app-chung"}

    dong = "\n".join(ch.nhac_webhook("cskh.vi-du.vn", env, sau_nhap=True))

    assert "KHÔNG khai" in dong and "https://noi.vi-du.vn" in dong
    assert "khai lại webhook Meta/Zalo OA theo https://cskh.vi-du.vn" not in dong


def test_main_nhap_dung_loi_nhac_chung():
    """`nhap` không tự gõ lại câu nhắc — câu gõ tay là câu từng trỏ sai bước."""
    khoi = NGUON[NGUON.index('ts.lenh == "nhap"'):NGUON.index('ts.lenh == "erp"')]
    assert "_in_loi_nhac(ts.ma, ts.ten_mien, mp, sau_nhap=True)" in khoi
    assert "bước" not in khoi and "webhook" not in khoi
    ham = NGUON[NGUON.index("def _in_loi_nhac("):NGUON.index("def _lenh_cong(")]
    assert "nhac_webhook(ten_mien, env, sau_nhap=sau_nhap)" in ham
    assert "canh_bao_noi_cong(" in ham


def test_nhap_thieu_tep_mat_khau_thi_bao_loi_ro_chu_khong_no_traceback(mp, tmp_path, capsys):
    """
    `nhap` chạy đúng lúc đang gián đoạn. Một traceback FileNotFoundError ở đó
    là thứ người vận hành phải tự dịch; một dòng LỖI nói tệp nào thì không.
    """
    ma = ch.main(["nhap", "shopx", "--ten", "Shop X", "--ten-mien", "x.vi-du.vn",
                  "--goi", str(tmp_path / "goi.cskh"),
                  "--mat-khau-tep", str(tmp_path / "khong-co.txt")])

    loi = capsys.readouterr().err
    assert ma == 2
    assert "LỖI:" in loi and "tệp mật khẩu" in loi and "khong-co.txt" in loi


def test_cong_bat_tro_dung_buoc_trong_tai_lieu(mp, capsys):
    _, _, goc = mp
    tai_lieu = (GOC / "docs" / "deployment" / "cong-nen-tang.md").read_text(encoding="utf-8")
    dien, (meta, zalo) = ch.BUOC_CONG_DIEN_UNG_DUNG, ch.BUOC_CONG_KHAI_DIA_CHI
    assert f"**{dien}. Điền ứng dụng.**" in tai_lieu
    assert f"**{meta}. Khai địa chỉ của cổng trong ứng dụng Meta.**" in tai_lieu
    assert f"**{zalo}. Khai địa chỉ của cổng trong ứng dụng Zalo.**" in tai_lieu

    assert ch.main(["cong", "bat", "--ten-mien", "noi.vi-du.vn"]) == 0
    chua_dien = capsys.readouterr().out
    _dien(goc, **_META, **_ZALO)
    assert ch.main(["cong", "bat"]) == 0
    da_dien = capsys.readouterr().out

    # Chưa điền ứng dụng thì việc kế tiếp là ĐIỀN, chưa phải khai địa chỉ.
    assert f"bước {dien})" in chua_dien and "chạy lại" in chua_dien
    assert f"bước {meta}–{zalo}" in chua_dien
    assert f"cong-nen-tang.md, bước {meta}–{zalo})" in da_dien
    assert f"bước {dien})" not in da_dien


# -------------------------------------------------------- 5. cong trang_thai

_NEN_DU = {"CONG_TEN_MIEN": "noi.vi-du.vn", **_META, **_ZALO}


def _tt(**ghi_de) -> dict:
    tt = {"cua_hang": 2, "tuyen": 3,
          "dem": {"da_chuyen": 5, "khong_tuyen": 0, "khong_ho_tro": 1,
                  "cua_hang_tu_choi": 0, "cua_hang_hong": 0},
          "san_sang": {"meta": True}}
    tt.update(ghi_de)
    return tt


def test_trang_thai_cong_khoe_thi_in_du_va_khong_bao_dong():
    dong, hong = ch.danh_gia_cong(_tt(), _NEN_DU)

    ra = "\n".join(dong)
    assert hong == []
    assert "2 cửa hàng" in ra and "3 tuyến" in ra
    for ten, gia_tri in _tt()["dem"].items():
        assert f"{ten}={gia_tri}" in ra
    assert "san_sang" in ra and "meta" in ra


def test_trang_thai_cong_in_moi_bo_dem_ke_ca_bo_dem_chua_tung_biet():
    tt = _tt()
    tt["dem"]["bo_dem_moi_tinh"] = 7

    dong, hong = ch.danh_gia_cong(tt, _NEN_DU)

    assert "bo_dem_moi_tinh=7" in "\n".join(dong) and hong == []


@pytest.mark.parametrize("ten", ["khong_tuyen", "cua_hang_hong", "cua_hang_ngat", "chu_ky_sai",
                                 "zalo_chu_ky_sai", "khoa_sai", "mat_so"])
def test_trang_thai_cong_bo_dem_hong_khac_0_la_bao_dong(ten):
    tt = _tt()
    tt["dem"][ten] = 2

    dong, hong = ch.danh_gia_cong(tt, _NEN_DU)

    assert len(hong) == 1 and f"{ten}=2" in hong[0]
    assert f"{ten}=2" in "\n".join(dong)


def test_trang_thai_cong_yeu_cau_khong_chu_ky_khong_lam_do_lenh():
    """Máy quét Internet sinh ra bộ đếm này mỗi ngày; đỏ vì nó là đỏ vĩnh viễn."""
    tt = _tt()
    tt["dem"]["khong_chu_ky"] = 40

    dong, hong = ch.danh_gia_cong(tt, _NEN_DU)

    assert hong == [] and "khong_chu_ky=40" in "\n".join(dong)


def test_trang_thai_cong_bi_mat_meta_rong_la_bao_dong():
    dong, hong = ch.danh_gia_cong(_tt(san_sang={"meta": False}), _NEN_DU)

    # Cổng không có bí mật Meta thì KHÔNG xác minh được webhook nào của Meta.
    assert len(hong) == 1 and "san_sang.meta" in hong[0] and "cong bat" in hong[0]
    assert "meta=false" in "\n".join(dong)


def test_trang_thai_cong_khong_doc_duoc_so_la_bao_dong():
    dong, hong = ch.danh_gia_cong(_tt(san_sang={"meta": True, "so": False}), _NEN_DU)

    assert len(hong) == 1 and "san_sang.so" in hong[0] and "503" in hong[0]
    assert "so=false" in "\n".join(dong)


def test_trang_thai_cong_ban_cu_thieu_khoa_moi_khong_phai_la_hong():
    # Cổng dựng từ image cũ: không có `san_sang`, không có ba bộ đếm mới.
    tt = {"cua_hang": 1, "tuyen": 1, "dem": {"da_chuyen": 3, "khong_tuyen": 0,
                                               "cua_hang_hong": 0}}

    dong, hong = ch.danh_gia_cong(tt, _NEN_DU)

    assert hong == []
    assert "không báo" in "\n".join(dong)        # nói ra là cổng KHÔNG báo, đừng im


def test_trang_thai_cong_chi_dung_zalo_thi_meta_chua_san_sang_khong_do_vinh_vien():
    nen = {"CONG_TEN_MIEN": "noi.vi-du.vn", "CONG_META_APP_ID": "", "CONG_META_APP_SECRET": "",
           **_ZALO}

    dong, hong = ch.danh_gia_cong(_tt(san_sang={"meta": False, "so": True}), nen)

    # Tài liệu cho phép để trống cặp Meta khi chỉ dùng Zalo. Bảng luôn đỏ là
    # bảng người ta thôi đọc — nhưng vẫn IN ra để ai cũng thấy Meta không chạy.
    assert hong == []
    assert "meta=false" in "\n".join(dong) and "không dùng Meta" in "\n".join(dong)


def test_trang_thai_cong_chua_dien_ung_dung_nao_thi_van_la_hong():
    nen = {"CONG_TEN_MIEN": "noi.vi-du.vn", "CONG_META_APP_ID": "", "CONG_META_APP_SECRET": "",
           "CONG_ZALO_OA_APP_ID": "", "CONG_ZALO_OA_SECRET_KEY": ""}

    _, hong = ch.danh_gia_cong(_tt(san_sang={"meta": False}), nen)

    assert len(hong) == 1 and "san_sang.meta" in hong[0]


@pytest.mark.parametrize("tt", [{"cua_hang": 1, "tuyen": 0, "dem": "khong-phai-bang"},
                                {"cua_hang": 1, "tuyen": 0}, ["khong", "phai", "bang"]])
def test_trang_thai_cong_tra_loi_la_thi_bao_dong_chu_khong_coi_la_khoe(tt):
    _, hong = ch.danh_gia_cong(tt, _NEN_DU)

    assert hong and "dem" in hong[0]


def test_lenh_cong_trang_thai_tra_ma_khac_0_va_in_ly_do(mp, capsys):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien(goc, **_META, **_ZALO)
    capsys.readouterr()

    r.trang_thai_cong = _tt()
    assert ch.main(["cong", "trang_thai"]) == 0
    khoe = capsys.readouterr()
    assert "san_sang" in khoe.out and "da_chuyen=5" in khoe.out and khoe.err == ""

    r.trang_thai_cong = _tt(san_sang={"meta": False, "so": True})
    assert ch.main(["cong", "trang_thai"]) == 1
    hong = capsys.readouterr()
    assert "meta=false" in hong.out and "san_sang.meta" in hong.err

    tt = _tt()
    tt["dem"]["khong_tuyen"] = 1                 # điều kiện cũ vẫn giữ
    r.trang_thai_cong = tt
    assert ch.main(["cong", "trang_thai"]) == 1
    capsys.readouterr()

    r.trang_thai_cong = "<html>502</html>"
    assert ch.main(["cong", "trang_thai"]) == 2
    assert "không đọc được" in capsys.readouterr().err


# ------------------------------------------------------------- 6. giai_ma

def _sao_luu(m: ch.MatPhang, goc: Path) -> tuple[Path, str]:
    (goc / "cua_hang" / "shopa").mkdir(parents=True, exist_ok=True)
    tep = m.sao_luu("shopa")
    assert tep.name.endswith(".dump.cskh")
    return tep, m.mat_khau_sao_luu(sinh_neu_thieu=False)


def test_giai_ma_ra_dung_byte_va_khong_in_mat_khau(mp, capsys):
    m, r, goc = mp
    # Nhị phân thật: đủ 256 giá trị byte, có \n, \r\n và 0x1A — ghi qua chế độ
    # văn bản trên Windows là bản khôi phục lệch byte mà vẫn "giải mã xong".
    r.pg_dump = b"PGDMP" + bytes(range(256)) * 40 + b"\n\r\n\x1a khach 0909123456\n"
    tep, mk = _sao_luu(m, goc)
    ra = goc / "khoi-phuc" / "ch_shopa.dump"
    ra.parent.mkdir()
    capsys.readouterr()

    assert ch.main(["giai_ma", str(tep), "--ra", str(ra)]) == 0

    man_hinh = capsys.readouterr()
    assert ra.read_bytes() == r.pg_dump
    assert mk and mk not in man_hinh.out + man_hinh.err
    assert all(mk not in " ".join(map(str, lenh)) for lenh, _ in r.lenh)
    assert "BẢN RÕ" in man_hinh.out              # nhắc xoá: tệp này là dữ liệu khách không mã hoá
    assert not list(ra.parent.glob("*.dang-ghi"))
    assert tep.exists(), "giải mã không được đụng tới bản sao lưu"


def test_giai_ma_sai_mat_khau_thi_bao_loi_va_khong_de_lai_tep(mp, capsys):
    m, _, goc = mp
    tep, mk = _sao_luu(m, goc)
    env = goc / ".env.nen"
    env.write_text(env.read_text(encoding="utf-8").replace(mk, "mat-khau-khac-han"),
                   encoding="utf-8", newline="\n")
    ra = goc / "ra.dump"
    capsys.readouterr()

    assert ch.main(["giai_ma", str(tep), "--ra", str(ra)]) == 2

    man_hinh = capsys.readouterr()
    assert "sai mật khẩu" in man_hinh.err and "SAO_LUU_MAT_KHAU" in man_hinh.err
    assert "mat-khau-khac-han" not in man_hinh.out + man_hinh.err
    assert not ra.exists() and not list(goc.glob("*.dang-ghi"))


def test_giai_ma_tep_cut_thi_bao_loi_va_khong_de_lai_ban_ro_do_dang(mp, capsys):
    m, _, goc = mp
    tep, _ = _sao_luu(m, goc)
    cut = goc / "cut.dump.cskh"
    cut.write_bytes(tep.read_bytes()[:-9])       # chép dở qua mạng chập chờn
    ra = goc / "ra.dump"
    capsys.readouterr()

    assert ch.main(["giai_ma", str(cut), "--ra", str(ra)]) == 2

    assert "HỎNG" in capsys.readouterr().err
    assert not ra.exists() and not list(goc.glob("*.dang-ghi"))


def test_giai_ma_tu_choi_ghi_de_tep_da_co(mp, capsys):
    m, _, goc = mp
    tep, _ = _sao_luu(m, goc)
    ra = goc / "da-co.dump"
    ra.write_bytes(b"thu dang can giu")
    capsys.readouterr()

    assert ch.main(["giai_ma", str(tep), "--ra", str(ra)]) == 2

    assert "KHÔNG ghi đè" in capsys.readouterr().err
    assert ra.read_bytes() == b"thu dang can giu"
    # Kể cả ghi đè lên chính bản sao lưu.
    assert ch.main(["giai_ma", str(tep), "--ra", str(tep)]) == 2
    assert tep.read_bytes()[:8] == goi_ma_hoa.MAGIC


def test_giai_ma_thieu_mat_khau_thi_khong_tu_sinh_cai_moi(mp, capsys):
    m, _, goc = mp
    tep, mk = _sao_luu(m, goc)
    env = goc / ".env.nen"
    env.write_text(env.read_text(encoding="utf-8").replace(f"SAO_LUU_MAT_KHAU={mk}\n", ""),
                   encoding="utf-8", newline="\n")
    capsys.readouterr()

    assert ch.main(["giai_ma", str(tep), "--ra", str(goc / "ra.dump")]) == 2

    # Sinh mật khẩu mới ở đây là ghi một mật khẩu KHÔNG mở được bản nào vào
    # .env.nen — và người vận hành tưởng đó là mật khẩu của bản sao lưu.
    assert "SAO_LUU_MAT_KHAU" in capsys.readouterr().err
    assert "SAO_LUU_MAT_KHAU" not in env.read_text(encoding="utf-8")


def test_giai_ma_nhan_mat_khau_tu_tep_khi_khoi_phuc_tren_may_khac(mp, capsys):
    m, r, goc = mp
    tep, mk = _sao_luu(m, goc)
    env = goc / ".env.nen"                       # máy mới: .env.nen mang mật khẩu KHÁC
    env.write_text(env.read_text(encoding="utf-8").replace(mk, "mat-khau-may-moi"),
                   encoding="utf-8", newline="\n")
    tep_mk = goc / "mat-khau-cu.txt"
    tep_mk.write_text(mk + "\n", encoding="utf-8")
    ra = goc / "ra.dump"
    capsys.readouterr()

    assert ch.main(["giai_ma", str(tep), "--ra", str(ra), "--mat-khau-tep", str(tep_mk)]) == 0

    man_hinh = capsys.readouterr()
    assert ra.read_bytes() == r.pg_dump and mk not in man_hinh.out + man_hinh.err


def test_giai_ma_khong_nhan_mat_khau_tren_dong_lenh():
    # Đối số dòng lệnh nằm lại trong lịch sử shell và danh sách tiến trình.
    khoi = NGUON[NGUON.index('add_parser("giai_ma"'):]
    khoi = khoi[:khoi.index("add_parser(", 20)]
    assert "--mat-khau-tep" in khoi and '"--mat-khau"' not in khoi


# ------------------------------------------------------- 7. nhật ký Caddy

def _khoi_toan_cuc(caddy: str) -> str:
    """Khối tuỳ chọn toàn cục: từ `{` đầu tệp tới `}` đứng một mình ở đầu dòng."""
    assert caddy.startswith("{\n")
    return caddy[:caddy.index("\n}\n") + 3]


@pytest.mark.parametrize("email", ["", "ops@vi-du.vn"])
def test_caddy_che_query_va_header_trong_nhat_ky(email):
    caddy = ch.sinh_caddy([("shopa", "shopa.vi-du.vn")], email)
    khoi = _khoi_toan_cuc(caddy)

    # Đặt ở khối TOÀN CỤC: lượt quay về OAuth của ứng dụng riêng đi qua tên
    # miền cửa hàng, nên che riêng khối của cổng là chưa đủ.
    assert "shopa.vi-du.vn" not in khoi and caddy.count("format filter") == 1
    assert re.search(r"\tlog \{\n\t\tformat filter \{", khoi)
    m = re.search(r'request>uri regexp "([^"]+)" "([^"]+)"', khoi)
    assert m, "thiếu bộ lọc query của request>uri"
    for uri, bi_mat in (("/noi/meta/callback?code=XYZ&state=shopa.x", ("XYZ", "shopa.x")),
                        ("/webhook/native/meta?hub.mode=subscribe&hub.verify_token=BIMAT"
                         "&hub.challenge=9", ("BIMAT",)),
                        ("/api/connect/zalo-oa/callback?oa_id=1&code=XYZ", ("XYZ",))):
        da_che = re.sub(m.group(1), m.group(2), uri)
        assert all(b not in da_che for b in bi_mat), da_che
        assert da_che.startswith(uri.split("?")[0]), "đường dẫn phải còn để gỡ lỗi"
    assert re.sub(m.group(1), m.group(2), "/healthz") == "/healthz"
    # Xoá CẢ khối header chứ không liệt kê tên: X-Hub-Signature-256, khoá tích
    # hợp, secret token của Telegram... danh sách đen sẽ cũ đi trong im lặng.
    assert re.search(r"^\t\t\t\trequest>headers delete$", khoi, re.M)
    assert re.search(r"^\t\t\t\tresp_headers delete$", khoi, re.M)
    if email:
        assert f"\temail {email}\n" in khoi


def test_caddy_van_ghi_nhat_ky_loi():
    khoi = _khoi_toan_cuc(ch.sinh_caddy([], ""))

    # Che chứ không tắt: nhật ký lỗi upstream là thứ duy nhất nói cổng đang chết.
    assert "discard" not in khoi
    assert not re.search(r"level\s+(ERROR|FATAL|PANIC)", khoi, re.I)
    assert "wrap json" in khoi


def test_caddyfile_that_cua_may_chu_mang_bo_loc(mp):
    m, _, goc = mp

    assert "format filter" in (goc / "caddy" / "Caddyfile").read_text(encoding="utf-8")   # khoi_tao
    m.cong_bat("noi.vi-du.vn")
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    caddy = (goc / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    assert caddy.count("format filter") == 1 and caddy.index("format filter") < caddy.index("shopa.vi-du.vn {")
    assert "reverse_proxy cskh-cong:8000" in caddy and "reverse_proxy cskh-shopa-app:8000" in caddy
    assert caddy.count("{") == caddy.count("}")


# ------------------------------------------------------- 8. quyền của sổ cổng

def test_so_cong_dat_quyen_tuong_minh_truoc_khi_doi_ten(mp, monkeypatch):
    m, _, goc = mp
    goi: list[tuple[str, str, int | None]] = []
    chmod_that, replace_that = os.chmod, os.replace

    def chmod(duong, quyen, **kw):
        goi.append(("chmod", Path(duong).name, quyen))
        return chmod_that(duong, quyen, **kw)

    def replace(nguon, dich, **kw):
        goi.append(("replace", Path(dich).name, None))
        return replace_that(nguon, dich, **kw)

    monkeypatch.setattr(ch.os, "chmod", chmod)
    monkeypatch.setattr(ch.os, "replace", replace)

    m.cong_bat("noi.vi-du.vn")

    # Sổ chỉ giữ BĂM của khoá nên cho mọi người đọc là an toàn; còn để mặc
    # umask (027/077) thì uid 10001 trong container cổng không đọc được và
    # MỌI webhook nhận 503.
    assert ("chmod", "cong", 0o755) in goi
    i_doi = goi.index(("replace", "cua_hang.json", None))
    quyen_tep = [q for ten, tep, q in goi[:i_doi] if ten == "chmod" and tep.startswith("cua_hang.")]
    assert quyen_tep == [0o644], "đặt quyền SAU khi đổi tên là có lúc cổng đọc trúng tệp 0600"


def test_cong_bat_tao_san_thu_muc_tep_xac_thuc_zalo_doc_duoc(mp, monkeypatch):
    """
    Zalo đòi tải được tệp `zalo_verifier….html` ở gốc tên miền cổng trước khi
    nhận địa chỉ webhook. Để người vận hành tự `mkdir` dưới umask 027/077 là
    container cổng (uid 10001) không bước vào được thư mục: Zalo nhận 404 và
    không dòng nào trên màn hình của họ nói vì sao.
    """
    m, _, goc = mp
    quyen: list[tuple[str, int]] = []
    chmod_that = os.chmod

    def chmod(duong, q, **kw):
        quyen.append((Path(duong).name, q))
        return chmod_that(duong, q, **kw)

    monkeypatch.setattr(ch.os, "chmod", chmod)

    m.cong_bat("noi.vi-du.vn")

    assert (m.goc / "cong" / "xac_thuc").is_dir()
    assert ("xac_thuc", 0o755) in quyen


@pytest.mark.skipif(os.name == "nt", reason="Windows: quyền theo ACL, chmod không có nghĩa")
def test_so_cong_doc_duoc_duoi_umask_chat(mp):
    m, _, goc = mp
    cu = os.umask(0o077)
    try:
        m.cong_bat("noi.vi-du.vn")
        m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    finally:
        os.umask(cu)

    tep = goc / "cong" / "cua_hang.json"
    assert stat.S_IMODE(tep.stat().st_mode) == 0o644
    assert stat.S_IMODE(tep.parent.stat().st_mode) == 0o755
    assert not list(tep.parent.glob("*.tam"))


def test_khong_dat_duoc_quyen_so_cong_thi_noi_ra(mp, monkeypatch, capsys):
    m, _, _ = mp
    chmod_that = os.chmod

    def chmod(duong, quyen, **kw):
        if Path(duong).name.startswith("cua_hang."):
            raise PermissionError("không phải chủ tệp")
        return chmod_that(duong, quyen, **kw)

    monkeypatch.setattr(ch.os, "chmod", chmod)

    m.cong_bat("noi.vi-du.vn")

    assert "CẢNH BÁO" in capsys.readouterr().err


# ------------------------------------------------- 9. đường dẫn trong mã có thật

def test_duong_dan_nhac_trong_ma_deu_ton_tai():
    sinh_ra = ("trien_khai/.env.nen", "trien_khai/cua_hang", "trien_khai/erp", "trien_khai/sao_luu",
               "trien_khai/caddy", "trien_khai/cong")
    nhac = set(re.findall(r"(?<![\w./-])((?:scripts|trien_khai|docs|agent|tests)/[\w./-]*\w)", NGUON))
    assert len(nhac) > 10, "biểu thức không còn bắt được đường dẫn nào"
    # Phải đúng NGUYÊN đường dẫn: `scripts/goi_ma_hoa` (thiếu thư mục, thiếu
    # đuôi) là thứ người đọc dán vào trình soạn thảo rồi không mở ra được gì.
    thieu = sorted(d for d in nhac if not d.startswith(sinh_ra) and not (GOC / d).exists())
    assert not thieu, thieu

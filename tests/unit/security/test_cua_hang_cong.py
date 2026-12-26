"""
Mặt phẳng điều khiển nối cửa hàng vào cổng nền tảng.

Người vận hành khai ứng dụng Meta / Zalo OA MỘT lần; từ đó `cua_hang tao`
phải cho ra một cửa hàng mà chủ cửa hàng chỉ cần bấm "Đăng nhập Facebook".
Sót một biến ở đây là cửa hàng lên bình thường, đăng nhập được, và không tin
nào về — nên từng mảnh của đường nối có một ca canh.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from scripts.deployment import cua_hang as ch

GOC = Path(__file__).resolve().parents[3]


class _Runner:
    def __init__(self, danh_sach=None):
        self.lenh: list[tuple[list[str], str | None]] = []
        self.danh_sach = danh_sach if danh_sach is not None else []

    def __call__(self, lenh, *, dau_vao=None, cwd=None, nhi_phan=False):
        self.lenh.append((list(lenh), dau_vao))
        out = ""
        if "inspect" in lenh:
            out = "healthy\n"
        elif dau_vao and "json_agg" in dau_vao:
            out = json.dumps(self.danh_sach)
        elif dau_vao and "INSERT INTO cua_hang" in dau_vao:
            # Lệnh `tao` ghi cửa hàng rồi mới sinh Caddy + sổ cổng từ danh sách.
            ma = dau_vao.split("VALUES ('", 1)[1].split("'", 1)[0]
            ten_mien = dau_vao.rsplit("', '", 1)[1].split("'", 1)[0]
            self.danh_sach.append({"ma": ma, "ten_mien": ten_mien, "trang_thai": "chay"})
        return subprocess.CompletedProcess(lenh, 0, out, "")


@pytest.fixture
def mp(tmp_path, monkeypatch):
    monkeypatch.setattr(ch.time, "sleep", lambda s: None)
    r = _Runner()
    ch.khoi_tao(goc=tmp_path, email="ban@vi-du.vn")
    return ch.MatPhang(chay=r, goc=tmp_path), r, tmp_path


def _dien_ung_dung(goc: Path) -> None:
    """Người vận hành tự mở .env.nen điền ứng dụng — không qua dòng lệnh."""
    tep = goc / ".env.nen"
    s = tep.read_text(encoding="utf-8")
    for khoa, gia_tri in (("CONG_META_APP_ID", "app-chung"), ("CONG_META_APP_SECRET", "bi-mat-chung"),
                          ("CONG_ZALO_OA_APP_ID", "zalo-chung"), ("CONG_ZALO_OA_SECRET_KEY", "zalo-bi-mat")):
        assert f"{khoa}=\n" in s, khoa
        s = s.replace(f"{khoa}=\n", f"{khoa}={gia_tri}\n")
    tep.write_text(s, encoding="utf-8", newline="\n")


def _env(goc: Path, ma: str) -> dict[str, str]:
    return ch.doc_env_cua_hang(goc / "cua_hang" / ma / ".env")


def _so(goc: Path) -> dict:
    return json.loads((goc / "cong" / "cua_hang.json").read_text(encoding="utf-8"))["cua_hang"]


# ---------------------------------------------------------------- chưa bật cổng

def test_chua_bat_cong_thi_tao_cua_hang_y_nhu_truoc(mp):
    m, r, goc = mp

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    env = _env(goc, "shopa")
    assert not any(k.startswith(("CONG_", "MA_CUA_HANG", "META_APP")) for k in env)
    assert "cskh-cong" not in (goc / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    assert not (goc / "cong" / "cua_hang.json").exists()


# --------------------------------------------------------------------- bật cổng

def test_bat_cong_sinh_cho_dien_ung_dung_va_khong_dua_bi_mat_len_dong_lenh(mp):
    m, r, goc = mp

    m.cong_bat("noi.vi-du.vn")
    _dien_ung_dung(goc)
    m.cong_bat("noi.vi-du.vn")                      # chạy lại sau khi điền: không đổi gì đã có

    nen = m.cau_hinh_nen()
    assert nen["CONG_TEN_MIEN"] == "noi.vi-du.vn"
    assert len(nen["CONG_META_VERIFY_TOKEN"]) >= 24
    assert nen["CONG_META_APP_SECRET"] == "bi-mat-chung"      # lần hai không xoá thứ đã điền
    for lenh, _ in r.lenh:
        dong = " ".join(lenh)
        assert "bi-mat-chung" not in dong and nen["CONG_META_VERIFY_TOKEN"] not in dong
    # Cổng được dựng bằng compose của lớp nền, đọc bí mật từ tệp env.
    assert any("--profile" in lenh and "cong" in lenh and "up" in lenh for lenh, _ in r.lenh)


def test_caddy_dua_cong_ra_ngoai_nhung_giu_duong_khai_tuyen_o_trong(mp):
    m, r, goc = mp

    m.cong_bat("noi.vi-du.vn")

    caddy = (goc / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    khoi = caddy[caddy.index("noi.vi-du.vn {"):]
    assert "reverse_proxy cskh-cong:8000" in khoi
    # /tuyen quyết định tin của Trang nào về cửa hàng nào. Nó chỉ được gọi từ
    # mạng nội bộ; khoá của cửa hàng là lớp thứ hai, không phải lớp duy nhất.
    assert "/tuyen*" in khoi and "/trang-thai*" in khoi and "respond @noi_bo 404" in khoi


def test_ten_mien_cong_sai_bi_chan(mp):
    m, _, _ = mp

    with pytest.raises(ch.LoiCuaHang):
        m.cong_bat("noi.vi-du.vn; rm -rf /")


# ------------------------------------------------------- tạo cửa hàng khi có cổng

def test_tao_cua_hang_khi_co_cong_thi_noi_san_ca_ung_dung_lan_khoa(mp):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    _dien_ung_dung(goc)

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    env = _env(goc, "shopa")
    assert env["MA_CUA_HANG"] == "shopa"
    assert env["CONG_NEN_TANG_URL"] == "https://noi.vi-du.vn"
    assert env["CONG_NEN_TANG_NOI_BO"] == "http://cskh-cong:8000"
    assert (env["META_APP_ID"], env["META_APP_SECRET"]) == ("app-chung", "bi-mat-chung")
    assert (env["ZALO_OA_APP_ID"], env["ZALO_OA_SECRET_KEY"]) == ("zalo-chung", "zalo-bi-mat")
    # Cờ nói ứng dụng NÀO là ứng dụng chung: cửa hàng so App ID đang dùng với
    # nó, chứ không đoán theo việc giá trị nằm trong .env hay trong CSDL.
    assert (env["CONG_META_APP_ID"], env["CONG_ZALO_OA_APP_ID"]) == ("app-chung", "zalo-chung")
    assert "CONG_META_APP_SECRET" not in env and "CONG_ZALO_OA_SECRET_KEY" not in env

    so = _so(goc)
    khoa = env["CONG_NEN_TANG_KHOA"]
    assert so["shopa"] == {"ten_mien": "shopa.vi-du.vn", "noi_bo": "http://cskh-shopa-app:8000",
                           "khoa_sha256": hashlib.sha256(khoa.encode()).hexdigest(), "dang_chay": True}
    # Sổ của cổng chỉ giữ DẤU của khoá, và khoá không đi qua dòng lệnh nào.
    assert khoa not in (goc / "cong" / "cua_hang.json").read_text(encoding="utf-8")
    assert all(khoa not in " ".join(lenh) for lenh, _ in r.lenh)


def test_moi_cua_hang_mot_khoa_cong_rieng(mp):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.tao("shopb", "Shop B", "shopb.vi-du.vn")

    # Chung một khoá là cửa hàng này khai được tuyến dưới tên cửa hàng kia.
    assert _env(goc, "shopa")["CONG_NEN_TANG_KHOA"] != _env(goc, "shopb")["CONG_NEN_TANG_KHOA"]
    assert set(_so(goc)) == {"shopa", "shopb"}


def test_chua_dien_ung_dung_thi_cua_hang_khong_nhan_ung_dung_rong(mp):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")                      # chưa điền app id / secret

    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    env = _env(goc, "shopa")
    # `META_APP_ID=` rỗng trong .env che mất giá trị mặc định mà không báo gì.
    assert "META_APP_ID" not in env and "ZALO_OA_APP_ID" not in env
    assert "CONG_META_APP_ID" not in env and "CONG_ZALO_OA_APP_ID" not in env
    assert env["CONG_NEN_TANG_KHOA"]


def test_cua_hang_tam_dung_o_lai_so_cong_nhung_khong_nhan_tin(mp):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.tao("shopb", "Shop B", "shopb.vi-du.vn")

    next(c for c in r.danh_sach if c["ma"] == "shopb")["trang_thai"] = "tam_dung"
    m._ghi_caddy()

    # Tạm dừng KHÔNG phải đã xoá: rời khỏi sổ là cổng coi Trang của nó vô chủ
    # và cửa hàng khác nhặt được. Ở lại sổ với cờ "không chạy" thì tuyến được
    # giữ mà cổng không gửi vào một container không lên.
    so = _so(goc)
    assert (so["shopa"]["dang_chay"], so["shopb"]["dang_chay"]) == (True, False)


def test_cua_hang_da_xoa_thi_roi_so_cong(mp):
    m, r, goc = mp
    m.cong_bat("noi.vi-du.vn")
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.tao("shopb", "Shop B", "shopb.vi-du.vn")

    r.danh_sach[:] = [c for c in r.danh_sach if c["ma"] != "shopb"]     # `danh_sach` lọc bỏ `da_xoa`
    m._ghi_caddy()

    # Rời sổ là tín hiệu để cổng cho Trang của nó nối sang cửa hàng khác.
    assert set(_so(goc)) == {"shopa"}


def test_bat_lai_cong_khi_env_nen_khong_ket_thuc_bang_xuong_dong_khong_lam_hong_dong_cuoi(mp):
    m, _, goc = mp
    m.cong_bat("noi.vi-du.vn")
    tep = goc / ".env.nen"
    # Người vận hành xoá tay một dòng ứng dụng và trình soạn thảo bỏ dấu xuống dòng cuối.
    s = tep.read_text(encoding="utf-8").replace("CONG_ZALO_OA_SECRET_KEY=\n", "").rstrip("\n")
    tep.write_text(s + "\nDONG_CUOI=gia-tri", encoding="utf-8", newline="\n")

    m.cong_bat("noi.vi-du.vn")

    nen = m.cau_hinh_nen()
    assert nen["DONG_CUOI"] == "gia-tri" and nen["CONG_ZALO_OA_SECRET_KEY"] == ""


# ------------------------------------------------------- nối cửa hàng đã có sẵn

def test_noi_cua_hang_cu_vao_cong_va_dung_lai_app(mp):
    m, r, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")       # tạo TRƯỚC khi có cổng
    m.cong_bat("noi.vi-du.vn")
    _dien_ung_dung(goc)
    assert "shopa" not in _so(goc)

    m.cong_noi("shopa")

    env = _env(goc, "shopa")
    assert env["MA_CUA_HANG"] == "shopa" and env["META_APP_ID"] == "app-chung"
    assert _so(goc)["shopa"]["khoa_sha256"] == hashlib.sha256(env["CONG_NEN_TANG_KHOA"].encode()).hexdigest()
    # Biến môi trường chỉ được đọc lúc khởi động.
    assert any("--force-recreate" in lenh for lenh, _ in r.lenh)

    khoa = env["CONG_NEN_TANG_KHOA"]
    m.cong_noi("shopa")                               # nối lại không đổi khoá đang dùng
    assert _env(goc, "shopa")["CONG_NEN_TANG_KHOA"] == khoa


def test_khong_noi_cua_hang_dang_tam_dung(mp):
    m, r, goc = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")
    m.cong_bat("noi.vi-du.vn")
    r.danh_sach[0]["trang_thai"] = "tam_dung"
    truoc = len(r.lenh)

    # Nối là dựng lại app — tức là lặng lẽ cho một cửa hàng đang tạm dừng chạy
    # lại và gửi nốt tin tồn, trong khi sổ vẫn ghi nó tạm dừng.
    with pytest.raises(ch.LoiCuaHang, match="tạm dừng"):
        m.cong_noi("shopa")

    assert not any("up" in lenh for lenh, _ in r.lenh[truoc:])
    assert "CONG_NEN_TANG_KHOA" not in _env(goc, "shopa")


def test_noi_khi_chua_bat_cong_thi_bao_ro(mp):
    m, _, _ = mp
    m.tao("shopa", "Shop A", "shopa.vi-du.vn")

    with pytest.raises(ch.LoiCuaHang, match="cong bat"):
        m.cong_noi("shopa")


# ------------------------------------------------------------- tệp đi theo repo

def test_lop_nen_co_dich_vu_cong_khong_mo_cong_ra_ngoai():
    nen = (GOC / "trien_khai" / "docker-compose.nen.yml").read_text(encoding="utf-8")
    khoi = nen[nen.index("\n  cong:"):nen.index("\nvolumes:")]

    assert "container_name: cskh-cong" in khoi and "profiles:" in khoi
    assert "agent.api.cong_nen_tang:tao_tu_moi_truong" in khoi
    # Chỉ Caddy nói chuyện với bên ngoài; cổng mở port là /tuyen lộ ra Internet.
    assert "ports:" not in khoi
    assert "CONG_META_APP_SECRET" in khoi and ":ro" in khoi
    # Nhật ký truy cập của uvicorn ghi cả query: mã cấp quyền OAuth và verify token.
    assert "--no-access-log" in khoi


def test_so_cong_khong_len_git():
    assert "trien_khai/cong/" in (GOC / ".gitignore").read_text(encoding="utf-8")

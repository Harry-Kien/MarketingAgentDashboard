"""Màn "Bắt đầu" trên dashboard: hiện đúng lúc, dẫn đúng chỗ, không báo xong nhầm."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.operations import bat_dau
from tests.unit.dashboard.test_bo_cuc_va_trang_thai_rong import _node
from tests.unit.platform.test_bat_dau import DU

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "dashboard"
SRC = (DB / "src/van-hanh/24-bat-dau.js").read_text(encoding="utf-8")
NEN = """
const window = { GAN_TAB: {} };
const esc = (s) => String(s ?? "").replace(/</g, "&lt;");
const nut = { hidden: true }, so = { textContent: "" };
const $ = (c) => (c === "#c-batdau" ? so : nut);
const state = { view: "hoithoai" }; let quyen = true, traVe;
const coQuyen = () => quyen, manDuocThay = () => quyen;
const api = () => traVe();
"""


def _ve(dk: dict, duoc: str = "true") -> str:
    d = bat_dau.xep_buoc(dk)
    return _node(NEN + SRC + f"console.log(JSON.stringify({{ h: window.bdVe({json.dumps(d)}, () => {duoc}) }}));")["h"]


@pytest.mark.parametrize("trang", ["index.html", "index-erpnext.html"])
def test_muc_dung_dau_thanh_ben_va_an_san(trang):
    """Ẩn sẵn trong HTML: cửa hàng đã xong hết không được thấy mục này nháy lên rồi mất."""
    h = (DB / trang).read_text(encoding="utf-8")
    dau = h[h.index('<div class="rail__nav">'):]
    assert dau.index('data-view="batdau" hidden') < dau.index('data-view="hoithoai"')
    assert '<section class="tabpanel" id="bat-dau" data-gan="bat-dau"' in h


@pytest.mark.parametrize("goi", ["nguon.json", "nguon-erpnext.json"])
def test_ca_hai_goi_deu_co_man(goi):
    assert "van-hanh/24-bat-dau.js" in json.loads((DB / goi).read_text(encoding="utf-8"))


def test_con_viec_thi_hien_xong_het_thi_an():
    d = _node(NEN + SRC + """
      const ra = [];
      batDauDat({ xong_het: false, con_lai: 3 }); ra.push([nut.hidden, so.textContent]);
      batDauDat({ xong_het: true, con_lai: 0 }); ra.push([nut.hidden, so.textContent]);
      state.view = "batdau"; batDauDat({ xong_het: true, con_lai: 0 }); ra.push([nut.hidden, so.textContent]);
      quyen = false; batDauDat({ xong_het: false, con_lai: 3 }); ra.push([nut.hidden, 0]);
      console.log(JSON.stringify(ra));""")
    assert d == [[False, 3], [True, ""], [False, ""], [True, 0]]


def test_xong_het_roi_roi_man_thi_muc_tu_an():
    d = _node(NEN + SRC + """
      const ra = []; traVe = () => new Promise(() => {});
      state.view = "batdau"; batDauDat({ xong_het: true, con_lai: 0 }); ra.push(nut.hidden);
      state.view = "kho"; nhipBatDau(); ra.push(nut.hidden);
      console.log(JSON.stringify(ra)); process.exit(0);""")
    assert d == [False, True]


def test_dang_mo_thi_tu_cap_nhat_nhung_khong_goi_moi_6_giay():
    d = _node(NEN + SRC + """
      (async () => {
        let goi = 0, gio = Date.now(); Date.now = () => gio;
        traVe = async () => { goi++; return { xong_het: false, con_lai: goi }; };
        const cho = () => new Promise((r) => { setTimeout(r, 5); });
        nhipBatDau(); await cho(); gio += 6000; nhipBatDau(); await cho(); const som = goi;
        gio += 60000; nhipBatDau(); await cho();
        console.log(JSON.stringify([som, goi, so.textContent])); process.exit(0);
      })();""")
    assert d == [1, 2, 2]


def test_cau_tra_loi_cu_ve_muon_khong_de_len_cai_moi():
    d = _node(NEN + SRC + """
      (async () => {
        let xong; traVe = () => new Promise((r) => { xong = r; }); const cu = batDauTai(1000);
        traVe = async () => ({ xong_het: true, con_lai: 0 }); await batDauTai(1000);
        xong({ xong_het: false, con_lai: 4 }); await cu;
        console.log(JSON.stringify([nut.hidden, so.textContent])); process.exit(0);
      })();""")
    assert d == [True, ""]


def test_nhip_lam_moi_co_goi():
    assert "nhipBatDau()" in (DB / "src/nen/10-vong-lam-moi.js").read_text(encoding="utf-8")


def test_may_chu_treo_hay_loi_khong_chan_dang_nhap():
    d = _node(NEN + SRC + """
      console.error = () => {};
      (async () => {
        const t = Date.now();
        traVe = () => new Promise(() => {}); await batDauTai(30);
        traVe = () => Promise.reject(new Error("500")); await batDauTai(5000);
        quyen = false; traVe = () => { throw new Error("không được gọi"); }; await batDauTai(30);
        console.log(JSON.stringify({ nhanh: Date.now() - t < 2000, an: nut.hidden }));
        process.exit(0);
      })();""")
    assert d == {"nhanh": True, "an": True}


def test_mot_nut_noi_bat_cho_viec_ke_tiep():
    h = _ve({**DU, "ai_thieu": "Thiếu khoá", "kenh": [], "da_thu": False})
    assert h.count("btn--primary") == 1
    assert h.index("btn--primary") < h.index('data-bd-toi="ai-phong-thu"')
    assert "Xong 2/5" in h and h.count("is-xong") == 4


def test_khong_kiem_duoc_thi_khong_ve_dau_xong():
    h = _ve({**DU, "kenh": bat_dau.LOI})
    assert "Chưa kiểm tra được" in h and "Xong 4/5" in h and "đã sẵn sàng" not in h


def test_khong_co_quyen_thi_noi_ro_thay_vi_nut_bam_vao_loi():
    h = _ve({**DU, "kenh": []}, "false")
    assert "data-bd-toi" not in h and "Cần người có quyền" in h


def test_ghi_chu_cua_may_chu_duoc_thoat_ky_tu():
    assert "<img" not in _ve({**DU, "ai_thieu": "<img src=x>"})


def test_menu_va_may_chu_doi_cung_mot_quyen():
    """Lệch nhau là mục hiện ra mà bấm vào chỉ thấy lỗi 403."""
    api = (ROOT / "agent/api/operations/bat_dau.py").read_text(encoding="utf-8")
    nen = (DB / "src/nen/01b-dieu-huong.js").read_text(encoding="utf-8")
    assert 'can_quyen("cau_hinh.sua")' in api
    assert '"bat-dau": ["cau_hinh.sua"]' in nen and 'coQuyen("cau_hinh.sua")' in SRC

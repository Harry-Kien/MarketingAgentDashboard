"""
`dashboard/app.js` là tệp SINH RA theo `dashboard/nguon.json` — xem
`scripts/development/dong_goi_dashboard.py` cho lý do nối tệp thay vì ES module.

Canh hai chiều hỏng im lặng:
  · sửa `src/` mà quên đóng gói -> trình duyệt chạy mã CŨ, sửa như không;
  · sửa thẳng `app.js` -> lần đóng gói sau xoá mất, không ai báo.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.development import dong_goi_dashboard as dg

ROOT = Path(__file__).resolve().parents[3]


def test_app_js_khop_voi_src():
    assert (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8") == dg.dong_goi(), (
        "dashboard/app.js lệch với dashboard/src/ — sửa ở src/ rồi chạy "
        "python -m scripts.development.dong_goi_dashboard (đừng sửa thẳng app.js)")


def test_app_js_mang_dong_canh_bao_sinh_ra():
    dau = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")[:200]
    assert "ĐỪNG SỬA TAY" in dau and "dashboard/src" in dau


def test_tep_nguon_du_nho_de_doc():
    """Mục đích của việc tách: không tệp nào quay lại thành một khối nghìn dòng."""
    tep = dg.cac_tep()
    assert len(tep) >= 10
    dai = {p.name: len(p.read_text(encoding="utf-8").splitlines()) for p in tep}
    qua = {k: v for k, v in dai.items() if v > 1000}
    assert not qua, f"tệp nguồn quá 1000 dòng, tách tiếp: {qua}"


def test_che_do_kiem_bao_do_khi_lech(tmp_path, monkeypatch):
    """Canh chính bộ canh: `--kiem` phải trả 1 khi app.js cũ."""
    gia = tmp_path / "app.js"
    gia.write_text("// cũ\n", encoding="utf-8")
    monkeypatch.setattr(dg, "DICH", gia)
    assert dg.main(["--kiem"]) == 1
    gia.write_text(dg.dong_goi(), encoding="utf-8")
    assert dg.main(["--kiem"]) == 0


@pytest.fixture
def nguon_tam(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    manifest = tmp_path / "nguon.json"
    monkeypatch.setattr(dg, "SRC", src)
    monkeypatch.setattr(dg, "MANIFEST", manifest)
    return src, manifest


def test_thu_tu_noi_theo_danh_sach_khong_theo_thu_muc(nguon_tam):
    src, manifest = nguon_tam
    for ten, ma in (("z/00-dau.js", "// đầu\n"), ("a/99-cuoi.js", "// cuối\n")):
        p = src / ten
        p.parent.mkdir()
        p.write_text(ma, encoding="utf-8")
    manifest.write_text(json.dumps(["z/00-dau.js", "a/99-cuoi.js"]), encoding="utf-8")
    assert dg.dong_goi() == dg.DAU_TEP + "// đầu\n// cuối\n"


@pytest.mark.parametrize("danh_sach,loi", [
    ([], "không rỗng"),
    ({"nguon": []}, "không rỗng"),
    ([1], "đường dẫn JavaScript"),
    (["a.js", "a.js"], "trùng"),
    (["thieu.js"], "Thiếu tệp"),
    (["../ngoai.js"], "không hợp lệ"),
    (["a.css"], "không hợp lệ"),
    (["a.js", "./a.js"], "cùng một tệp"),
])
def test_danh_sach_hong_phai_bao_loi(nguon_tam, danh_sach, loi):
    src, manifest = nguon_tam
    (src / "a.js").write_text("// a\n", encoding="utf-8")
    manifest.write_text(json.dumps(danh_sach), encoding="utf-8")
    with pytest.raises(SystemExit, match=loi):
        dg.dong_goi()


def test_nguon_quen_khai_bao_khong_duoc_bi_bo_sot(nguon_tam):
    src, manifest = nguon_tam
    (src / "a.js").write_text("// a\n", encoding="utf-8")
    (src / "moi.js").write_text("// chức năng mới\n", encoding="utf-8")
    manifest.write_text('["a.js"]', encoding="utf-8")
    with pytest.raises(SystemExit, match="chưa khai"):
        dg.dong_goi()


def test_danh_sach_khong_doc_duoc_phai_bao_loi(nguon_tam):
    _, manifest = nguon_tam
    with pytest.raises(SystemExit, match="Không đọc được"):
        dg.cac_tep()
    manifest.write_text("[", encoding="utf-8")
    with pytest.raises(SystemExit, match="Không đọc được"):
        dg.cac_tep()

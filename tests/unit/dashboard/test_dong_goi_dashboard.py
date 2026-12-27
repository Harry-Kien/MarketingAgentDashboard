"""
`dashboard/app.js` là tệp SINH RA theo `dashboard/nguon.json` — xem
`scripts/development/dong_goi_dashboard.py` cho lý do nối tệp thay vì ES module.
Từ khi có chế độ ERPNext còn một gói thứ hai, cùng khuôn:
`dashboard/app-erpnext.js` sinh theo `dashboard/nguon-erpnext.json`.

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


def test_app_erpnext_js_khop_voi_src():
    assert (ROOT / "dashboard" / "app-erpnext.js").read_text(encoding="utf-8") == dg.dong_goi(dg.MANIFEST_ERPNEXT), (
        "dashboard/app-erpnext.js lệch với dashboard/src/ — sửa ở src/ rồi chạy "
        "python -m scripts.development.dong_goi_dashboard (đừng sửa thẳng app-erpnext.js)")


def test_app_erpnext_js_mang_dong_canh_bao_va_tro_dung_danh_sach():
    dau = (ROOT / "dashboard" / "app-erpnext.js").read_text(encoding="utf-8")[:200]
    assert "ĐỪNG SỬA TAY" in dau and "dashboard/nguon-erpnext.json" in dau


def test_hai_goi_chi_khac_nhau_o_bo_ma_don_kho():
    """
    Phần dùng chung của hai danh sách phải là MỘT, cùng thứ tự. Thêm tệp vào
    gói này mà quên gói kia là một màn hình chết im lặng ở đúng một chế độ.
    """
    dg.kiem_phan_chung()
    md = [p.relative_to(dg.SRC).as_posix() for p in dg.cac_tep(dg.MANIFEST)]
    erp = [p.relative_to(dg.SRC).as_posix() for p in dg.cac_tep(dg.MANIFEST_ERPNEXT)]
    rieng_md = [t for t in md if t not in erp]
    rieng_erp = [t for t in erp if t not in md]
    assert rieng_md and all(t.startswith("thuong-mai/05") for t in rieng_md), rieng_md
    assert rieng_erp and all(t.startswith("thuong-mai-erpnext/") for t in rieng_erp), rieng_erp
    # Mọi tệp của thư mục ERPNext đều vào gói ERPNext, không tệp nào vào gói mặc định.
    assert set(rieng_erp) == {p.relative_to(dg.SRC).as_posix()
                              for p in (dg.SRC / "thuong-mai-erpnext").glob("*.js")}


def test_tep_nguon_du_nho_de_doc():
    """Mục đích của việc tách: không tệp nào quay lại thành một khối nghìn dòng."""
    tep = sorted(set(dg.cac_tep()) | set(dg.cac_tep(dg.MANIFEST_ERPNEXT)))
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


def test_che_do_kiem_bao_do_khi_goi_erpnext_lech(tmp_path, monkeypatch):
    """`--kiem` canh CẢ HAI gói: app.js khớp mà app-erpnext.js cũ thì vẫn phải trả 1."""
    gia = tmp_path / "app-erpnext.js"
    gia.write_text("// cũ\n", encoding="utf-8")
    monkeypatch.setattr(dg, "DICH_ERPNEXT", gia)
    assert dg.main(["--kiem"]) == 1
    gia.write_text(dg.dong_goi(dg.MANIFEST_ERPNEXT), encoding="utf-8")
    assert dg.main(["--kiem"]) == 0


def test_ghi_lai_ca_hai_goi(tmp_path, monkeypatch):
    a, b = tmp_path / "app.js", tmp_path / "app-erpnext.js"
    monkeypatch.setattr(dg, "DICH", a)
    monkeypatch.setattr(dg, "DICH_ERPNEXT", b)
    assert dg.main([]) == 0
    assert a.read_text(encoding="utf-8") == dg.dong_goi()
    assert b.read_text(encoding="utf-8") == dg.dong_goi(dg.MANIFEST_ERPNEXT)
    assert a.read_bytes() != b.read_bytes() and b"\r\n" not in b.read_bytes()


@pytest.fixture
def nguon_tam(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    manifest = tmp_path / "nguon.json"
    monkeypatch.setattr(dg, "SRC", src)
    monkeypatch.setattr(dg, "MANIFEST", manifest)
    return src, manifest


@pytest.fixture
def hai_goi_tam(nguon_tam, tmp_path, monkeypatch):
    """Hai danh sách tạm trên cùng một `src/` tạm: chung.js, một tệp riêng mỗi gói."""
    src, manifest = nguon_tam
    manifest_erp = tmp_path / "nguon-erpnext.json"
    monkeypatch.setattr(dg, "MANIFEST_ERPNEXT", manifest_erp)
    for ten in ("chung.js", "chung2.js", "thuong-mai/05-don.js", "thuong-mai-erpnext/05-don.js"):
        p = src / ten
        p.parent.mkdir(exist_ok=True)
        p.write_text(f"// {ten}\n", encoding="utf-8")
    manifest.write_text(json.dumps(["chung.js", "thuong-mai/05-don.js", "chung2.js"]), encoding="utf-8")
    manifest_erp.write_text(json.dumps(["chung.js", "thuong-mai-erpnext/05-don.js", "chung2.js"]), encoding="utf-8")
    return src, manifest, manifest_erp


def test_tep_rieng_cua_goi_kia_duoc_vang_nhung_khong_duoc_co_mat(hai_goi_tam):
    _, manifest, manifest_erp = hai_goi_tam
    dg.kiem_phan_chung()
    assert "thuong-mai-erpnext" not in dg.dong_goi(manifest)
    assert "// thuong-mai-erpnext/05-don.js" in dg.dong_goi(manifest_erp)
    assert dg.dong_goi(manifest_erp).startswith(dg.DAU_TEP_ERPNEXT)
    # Nối cả hai bộ Đơn/Kho vào một gói: bộ sau đè tên hàm của bộ trước, không lỗi nào báo.
    manifest.write_text(json.dumps(
        ["chung.js", "thuong-mai/05-don.js", "thuong-mai-erpnext/05-don.js", "chung2.js"]), encoding="utf-8")
    with pytest.raises(SystemExit, match="riêng của gói khác"):
        dg.dong_goi(manifest)


@pytest.mark.parametrize("ds_erp,loi", [
    (["chung.js", "thuong-mai-erpnext/05-don.js"], "chưa khai"),                # quên chung2.js ở gói ERPNext
    (["chung2.js", "thuong-mai-erpnext/05-don.js", "chung.js"], "lệch nhau"),   # đủ tệp, khác thứ tự
])
def test_phan_chung_lech_phai_bao_loi(hai_goi_tam, ds_erp, loi):
    _, _, manifest_erp = hai_goi_tam
    manifest_erp.write_text(json.dumps(ds_erp), encoding="utf-8")
    with pytest.raises(SystemExit, match=loi):
        dg.main(["--kiem"])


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

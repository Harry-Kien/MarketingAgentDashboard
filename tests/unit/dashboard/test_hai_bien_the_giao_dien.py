"""
Dashboard có HAI biến thể, và hai biến thể không được trôi xa nhau.

    index.html          + app.js           mặc định — kho Postgres của hệ thống
    index-erpnext.html  + app-erpnext.js   cửa hàng dùng ERPNext làm nguồn kho

VÌ SAO HAI TỆP MÀ KHÔNG MỘT
---------------------------
Màn Đơn / Kho / Vận chuyển của chế độ ERPNext gọi bộ route riêng
(`/api/kho-quan-tri/*`, `/api/don-hang-thuong-mai/*`) — ngoài chế độ ấy chúng
trả 503. Hai bộ mã lại khai trùng tên hàm toàn cục nên không nối chung một
gói được. Máy chủ chọn biến thể ở từng yêu cầu (`agent/giao_dien.py`).

CÁI GIÁ CỦA HAI TỆP, VÀ PHÉP CANH
---------------------------------
Hai bản HTML dài 2.600 dòng thì sớm muộn có người sửa một tab Cài đặt ở bản
này mà quên bản kia. Lỗi ấy không nổ: nó chỉ hiện ra ở cửa hàng chạy chế độ
còn lại, nhiều tuần sau. Nên phần CHUNG phải giống nhau TỪNG BYTE; chỗ được
phép khác nằm gọn trong các cặp mốc `@thuong-mai:mo <tên>` …
`@thuong-mai:dong <tên>`.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from agent.giao_dien import TRANG_ERPNEXT, TRANG_MAC_DINH, chon_tep, trang_goc

ROOT = Path(__file__).resolve().parents[3]
DASH = ROOT / "dashboard"
MAC_DINH = (DASH / "index.html").read_text(encoding="utf-8")
ERPNEXT = (DASH / "index-erpnext.html").read_text(encoding="utf-8")
JS_MAC_DINH = (DASH / "app.js").read_text(encoding="utf-8")
JS_ERPNEXT = (DASH / "app-erpnext.js").read_text(encoding="utf-8")
CSS = (DASH / "app.css").read_text(encoding="utf-8")

_MOC = re.compile(r"<!-- @thuong-mai:(mo|dong) ([\w-]+) -->")
VUNG = ["menu-van-chuyen", "hop-van-don", "man-don-hang", "man-kho", "goi-js"]


def _tach(html: str) -> tuple[str, dict[str, str]]:
    """(phần ngoài mốc — giữ lại chính các dòng mốc, nội dung từng vùng)."""
    ngoai, vung, vi_tri, dang_mo = [], {}, 0, None
    for m in _MOC.finditer(html):
        loai, ten = m.groups()
        if loai == "mo":
            assert dang_mo is None, f"vùng {ten} mở khi {dang_mo} chưa đóng — mốc không lồng nhau"
            assert ten not in vung, f"vùng {ten} xuất hiện hai lần"
            ngoai.append(html[vi_tri:m.end()])
            dang_mo, vi_tri = ten, m.end()
        else:
            assert dang_mo == ten, f"mốc đóng {ten} không khớp mốc mở {dang_mo}"
            vung[ten] = html[vi_tri:m.start()]
            dang_mo, vi_tri = None, m.start()
    assert dang_mo is None, f"vùng {dang_mo} không có mốc đóng"
    ngoai.append(html[vi_tri:])
    return "".join(ngoai), vung


NGOAI_MD, VUNG_MD = _tach(MAC_DINH)
NGOAI_ERP, VUNG_ERP = _tach(ERPNEXT)


# ---------------- hai biến thể không trôi xa nhau ----------------

def test_hai_bien_the_co_cung_bo_vung_theo_cung_thu_tu():
    assert list(VUNG_MD) == VUNG, "index.html: thêm/bớt vùng thì cập nhật VUNG và cả hai tệp"
    assert list(VUNG_ERP) == VUNG, "index-erpnext.html lệch bộ vùng với index.html"


def test_phan_ngoai_moc_giong_nhau_tung_byte():
    if NGOAI_MD == NGOAI_ERP:
        return
    a, b = NGOAI_MD.splitlines(), NGOAI_ERP.splitlines()
    i = next((k for k, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    pytest.fail(
        "index.html và index-erpnext.html lệch nhau NGOÀI các vùng @thuong-mai — sửa phần "
        "dùng chung ở tệp này thì phải sửa y hệt ở tệp kia.\n"
        f"Lệch đầu tiên ở dòng {i + 1} (tính trên phần ngoài mốc):\n"
        f"  index.html         : {a[i] if i < len(a) else '<hết tệp>'!r}\n"
        f"  index-erpnext.html : {b[i] if i < len(b) else '<hết tệp>'!r}")


def test_bo_tach_vung_bat_duoc_lech_that():
    """Canh chính bộ canh: bộ tách lỗi mà trả hai chuỗi rỗng thì phép so trên xanh mãi."""
    assert len(NGOAI_MD) > 100_000, "phần chung ngắn bất thường — bộ tách đang nuốt mất nội dung"
    lech, _ = _tach(MAC_DINH.replace('id="toast"', 'id="toast-x"', 1))
    assert lech != NGOAI_ERP
    # Sửa BÊN TRONG vùng thì không được báo lệch.
    trong, _ = _tach(MAC_DINH.replace('id="orderSearch"', 'id="orderSearch-x"', 1))
    assert trong == NGOAI_MD
    with pytest.raises(AssertionError):
        _tach("<!-- @thuong-mai:mo a -->\n<!-- @thuong-mai:mo b -->\n<!-- @thuong-mai:dong b -->")
    with pytest.raises(AssertionError):
        _tach("<!-- @thuong-mai:mo a -->")


# ---------------- mỗi biến thể nạp đúng gói của nó ----------------

def test_moi_bien_the_nap_dung_mot_goi_js():
    """Khung của biến thể này ghép với mã của biến thể kia là nút bấm chết, không lỗi nào báo."""
    assert re.findall(r'<script src="([^"]+)"', MAC_DINH) == ["/app.js"]
    assert re.findall(r'<script src="([^"]+)"', ERPNEXT) == ["/app-erpnext.js"]
    assert VUNG_MD["goi-js"].strip() == '<script src="/app.js"></script>'
    assert VUNG_ERP["goi-js"].strip() == '<script src="/app-erpnext.js"></script>'


def test_man_van_chuyen_chi_co_o_bien_the_erpnext():
    assert VUNG_MD["menu-van-chuyen"].strip() == "" and VUNG_MD["hop-van-don"].strip() == ""
    assert 'data-view="vanchuyen"' not in MAC_DINH
    assert 'class="rail__item" data-view="vanchuyen"' in VUNG_ERP["menu-van-chuyen"]
    assert '<section class="view" data-view="vanchuyen">' in VUNG_ERP["man-don-hang"]
    assert 'id="waybillDetail"' in VUNG_ERP["hop-van-don"]
    # Mã màn Vận chuyển cũng chỉ nằm trong gói ERPNext.
    assert "async function loadVanChuyen(" in JS_ERPNEXT
    assert "async function loadVanChuyen(" not in JS_MAC_DINH


def test_goi_mac_dinh_khong_goi_bo_route_chi_song_o_che_do_erpnext():
    """
    Ngoài chế độ ERPNext hai bộ route này trả 503. Gói mặc định mà gọi vào
    (kể cả từ một tệp dùng chung) là một nút chỉ bấm ra thông báo lỗi.
    """
    for duong in ("/kho-quan-tri", "/don-hang-thuong-mai"):
        assert duong not in JS_MAC_DINH, f"app.js gọi {duong} — route chỉ dùng được ở chế độ ERPNext"
        assert duong in JS_ERPNEXT
    # Và gói mặc định vẫn là màn Đơn / Kho của kho Postgres.
    for duong in ('api("/orders/bang?"', 'api("/kho/bien-dong/bang?"', 'api("/kho")'):
        assert duong in JS_MAC_DINH, f"app.js mất lời gọi {duong} của màn Đơn/Kho mặc định"


def test_khung_don_kho_mac_dinh_la_khung_cua_kho_postgres():
    """Vùng thương mại của index.html phải khớp bộ mã mặc định, không phải bộ ERPNext."""
    for moc in ('id="orderfilter"', 'id="orderChannel"', 'id="orderPay"', 'id="orderShip"'):
        assert moc in VUNG_MD["man-don-hang"] and moc not in VUNG_ERP["man-don-hang"]
    for moc in ('id="khofilter"', 'id="khoCategory"', 'id="khoStatus"'):
        assert moc in VUNG_MD["man-kho"] and moc not in VUNG_ERP["man-kho"]
    for moc in ('id="dhNutLoc"', 'id="dhNutTaoDon"', 'id="dhBannerDoiSoat"'):
        assert moc in VUNG_ERP["man-don-hang"] and moc not in MAC_DINH
    for moc in ('id="khoNutLoc"', 'id="khoNutKiemKe"', 'id="khoNutNhapKho"'):
        assert moc in VUNG_ERP["man-kho"] and moc not in MAC_DINH


def test_chu_erpnext_cua_man_don_kho_chi_hien_o_bien_the_erpnext():
    """
    Cửa hàng không dùng ERPNext không được thấy màn Đơn / Kho nói "Nguồn chuẩn
    ERPNext". Vùng thương mại của biến thể mặc định không nhắc tới ERPNext, và
    phần dùng chung chỉ hiện chữ ấy sau khi hỏi `dangChayGoiErpnext()`.
    """
    for ten in ("man-don-hang", "man-kho", "menu-van-chuyen", "hop-van-don"):
        assert "ERPNext" not in VUNG_MD[ten], f"vùng {ten} của index.html nhắc tới ERPNext"
    assert "ERPNext" in VUNG_ERP["man-kho"]
    assert "function laGoiThuongMaiErpnext()" in JS_ERPNEXT
    assert "function laGoiThuongMaiErpnext()" not in JS_MAC_DINH
    chi_tiet = (DASH / "src" / "khach-hang" / "04b-khach-chi-tiet.js").read_text(encoding="utf-8")
    hien = [d for d in chi_tiet.splitlines()
            if "Hồ sơ khách hàng trên ERPNext" in d or "trạng thái trên ERPNext" in d]
    assert len(hien) == 2, "mốc đã đổi — cập nhật hai câu chữ đang canh"
    for dong in hien:
        assert "dangChayGoiErpnext()" in dong, (
            "chữ ERPNext trong hồ sơ khách (tệp dùng chung) phải đứng sau dangChayGoiErpnext(): "
            + dong.strip()[:120])


# ---------------- máy chủ chọn biến thể ----------------

@pytest.mark.parametrize("duong", ["", ".", "index.html", "index-erpnext.html"])
def test_trang_goc_theo_che_do(duong):
    assert chon_tep(duong, False) == TRANG_MAC_DINH == "index.html"
    assert chon_tep(duong, True) == TRANG_ERPNEXT == "index-erpnext.html"


@pytest.mark.parametrize("duong", [
    "app.js", "app-erpnext.js", "app.css", "widget.js", "demo-web.html",
    "src", "src/index.html", "src\\index.html", "index.htm", "khong-co.html",
])
def test_tep_khac_khong_doi_theo_che_do(duong):
    """Mỗi URL một nội dung: chỉ trang gốc đổi theo chế độ (lý do ở agent/giao_dien.py)."""
    assert chon_tep(duong, False) == duong
    assert chon_tep(duong, True) == duong


def test_hai_bien_the_ma_ham_chon_tro_toi_deu_co_that():
    for che_do in (False, True):
        tep = DASH / trang_goc(che_do)
        assert tep.is_file(), f"thiếu {tep.name} — trang gốc sẽ 404 ở chế độ này"


def test_may_chu_chon_theo_tung_yeu_cau_khong_chot_luc_khoi_dong(monkeypatch):
    """
    `ERP_LOAI` đổi được lúc đang chạy. Cùng một tiến trình, đổi chế độ rồi xin
    lại trang gốc phải nhận biến thể kia — và ETag phải khác, để trình duyệt
    đang giữ bản cũ nhận 200 chứ không phải 304.

    KHÔNG dùng `with TestClient(app)`: dạng đó chạy lifespan (mở Postgres);
    lớp StaticFiles được mount lúc import.
    """
    from fastapi.testclient import TestClient

    from agent.config import settings
    from agent.main import app

    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    client = TestClient(app)

    monkeypatch.setattr(settings, "erp_loai", "tep")
    mac_dinh = client.get("/")
    assert mac_dinh.status_code == 200 and '<script src="/app.js">' in mac_dinh.text
    assert 'data-view="vanchuyen"' not in mac_dinh.text
    assert "no-cache" in mac_dinh.headers.get("cache-control", "")

    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    erp = client.get("/")
    assert erp.status_code == 200 and '<script src="/app-erpnext.js">' in erp.text
    assert "no-cache" in erp.headers.get("cache-control", "")
    assert erp.headers["etag"] != mac_dinh.headers["etag"]
    # Trình duyệt còn giữ bản mặc định hỏi lại bằng ETag cũ: phải nhận bản mới.
    assert client.get("/", headers={"If-None-Match": mac_dinh.headers["etag"]}).status_code == 200
    # Gọi thẳng tên biến thể kia cũng không lách được chế độ.
    assert '<script src="/app-erpnext.js">' in client.get("/index.html").text
    assert client.get("/app-erpnext.js").status_code == 200 and client.get("/app.js").status_code == 200

    # Odoo là ERP ngoài nhưng KHÔNG phải ERPNext: vẫn là giao diện mặc định.
    monkeypatch.setattr(settings, "erp_loai", "odoo")
    assert '<script src="/app.js">' in client.get("/").text
    assert '<script src="/app.js">' in client.get("/index-erpnext.html").text


# ---------------- các phép soi "nút chết" cũng phải chạy trên biến thể ERPNext ----------------

def test_bien_the_erpnext_khong_co_nut_chet(monkeypatch):
    """
    `test_nut_chet` chỉ đọc index.html + app.js. Chạy lại ĐÚNG hai phép soi ấy
    trên cặp tệp ERPNext thay vì chép lại: bộ soi được sửa thì cả hai biến thể
    cùng hưởng, không có bản chép nào mục dần.
    """
    from tests.unit.dashboard import test_nut_chet as nc

    monkeypatch.setattr(nc, "HTML", ERPNEXT)
    monkeypatch.setattr(nc, "JS", JS_ERPNEXT)
    nc.test_moi_data_hanh_dong_deu_co_handler()
    nc.test_moi_dieu_khien_co_id_deu_duoc_nhac_toi()


# ---------------- CSS dùng chung đủ cho cả hai bộ giao diện ----------------

def _class_dung(js: str, html: str) -> set[str]:
    dung: set[str] = set()
    for m in re.finditer(r'class="([^"$]*)"', js + html):
        dung.update(c for c in m.group(1).split() if c and not c.startswith("${"))
    for m in re.finditer(r'classList\.(?:add|toggle|remove)\("([a-z0-9_-]+)"', js):
        dung.add(m.group(1))
    return dung


def test_bien_the_erpnext_cung_khong_dung_class_thieu_css():
    """
    Cùng phép soi với `test_ra_soat_ma_chet::test_moi_class_dung_trong_giao_dien_deu_co_CSS`
    (vốn chỉ đọc app.js + index.html), cho biến thể ERPNext.
    """
    co = set(re.findall(r"\.([a-zA-Z][\w-]*)", CSS))
    # `tab__goc`: móc cho JS (xem test gốc). Bốn tên còn lại là NHÃN CỘT của
    # bảng đơn / thẻ đơn ERPNext: nhánh tính năng đặt tên ô mà không viết luật
    # riêng, ô ăn kiểu của `.dh-table td` / `.dh-card`. Không tự thêm luật ở
    # đây vì đó là quyết định thiết kế của người viết màn hình. Thêm tên vào
    # danh sách này phải kèm lý do như thế.
    khong_can_kieu = {"tab__goc", "dh-card__meta", "dh-khach-col", "dh-money", "dh-time"}
    dung = _class_dung(JS_ERPNEXT, ERPNEXT)
    thieu = sorted(c for c in dung - co - khong_can_kieu if not c.startswith("is-"))
    assert not thieu, "class dùng ở biến thể ERPNext nhưng không có CSS: " + ", ".join(thieu)
    con_dung = khong_can_kieu & dung
    assert con_dung == khong_can_kieu, f"danh sách miễn trừ đã cũ: {sorted(khong_can_kieu - con_dung)}"
    assert not (khong_can_kieu - {"tab__goc"}) & co, "tên đã có CSS thì gỡ khỏi danh sách miễn trừ"


def test_luat_rieng_cua_bang_erpnext_khong_de_len_bang_mac_dinh():
    """
    Hai bộ giao diện dùng chung tên lớp `.kho-act-col` với nghĩa khác nhau: bộ
    mặc định 148px và cho nút xuống dòng, bộ ERPNext 152px không xuống dòng.
    Luật của ERPNext phải đứng sau bộ chọn chỉ biến thể ấy khớp được: anh em
    đứng sau `#khoBannerDoiSoat` (màn Kho) hoặc nằm trong màn Vận chuyển.
    """
    khoi = re.findall(r"([^{}]*\.kho-act-col)\s*\{([^}]*)\}", CSS)
    tran = [k for k in khoi if k[0].strip().splitlines()[-1].strip() == ".kho-act-col"]
    assert len(tran) == 1 and "148px" in tran[0][1] and "nowrap" not in tran[0][1]
    assert any("#khoBannerDoiSoat ~ *" in k[0] and "nowrap" in k[1] for k in khoi)
    # Bộ chọn anh em chỉ đúng khi dải cảnh báo là con TRỰC TIẾP của màn Kho và
    # đứng trước tab tồn kho; và biến thể mặc định không có phần tử ấy.
    kho = VUNG_ERP["man-kho"]
    dau = kho.index('<section class="view" data-view="kho">')
    con_dau = kho[dau:].split("\n")[1]
    assert 'id="khoBannerDoiSoat"' in con_dau and con_dau.startswith("        <div ")
    assert re.search(r'\n        <section[^>]*id="khoTabTon"', kho), "tab tồn kho phải là anh em của dải cảnh báo"
    assert "khoBannerDoiSoat" not in MAC_DINH

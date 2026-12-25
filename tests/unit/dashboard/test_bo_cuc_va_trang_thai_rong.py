"""
Bố cục và trạng thái rỗng của dashboard — các lỗi người kiểm thử tìm ra khi
đi qua mọi tab trên app thật ở 1024×768 và 375×812 (25.12.2026).

Mỗi mục dưới đây từng là một lỗi KHÔNG nổ: không toast, không nhật ký, chỉ
là màn hình sai — tab đang chọn nằm ngoài tầm nhìn, hàng nút bị cắt, trang
mọc thanh cuộn ngang, chủ cửa hàng đọc một câu lỗi viết cho lập trình viên.
Test canh ở đây để lần dọn CSS sau không lặng lẽ đưa chúng trở lại.

JS có hành vi thì chạy THẬT bằng node trên đúng mã trong `dashboard/src/`;
CSS thì ghim quy tắc then chốt (đã nhìn tận mắt trên trình duyệt lúc sửa).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from tests.node_tam import chay_node

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "dashboard" / "src"
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

MA_CHUA_NOI = "LEGACY_CATALOG_FALLBACK_FORBIDDEN"


def _src(ten: str) -> str:
    return (SRC / ten).read_text(encoding="utf-8")


def _ham(src: str, ten: str) -> str:
    m = re.search(rf"(?:async )?function {ten}\(.*?\n\}}\n", src, re.S)
    assert m, f"không thấy hàm {ten}()"
    return m.group(0)


def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("máy không có node")
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _khong_chu_thich(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _quy_tac(css: str) -> list[tuple[str, str]]:
    """(bộ chọn, thân) của mọi quy tắc lá — đủ cho CSS phẳng + @media một tầng."""
    return [(m.group(1).strip(), m.group(2))
            for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", _khong_chu_thich(css))]


def _khoi_media(dieu_kien: str) -> str:
    """Nối thân mọi khối `@media <điều kiện>` — đếm ngoặc vì khối chứa quy tắc lồng."""
    css = _khong_chu_thich(CSS)
    ra = []
    for m in re.finditer(r"@media\s*" + re.escape(dieu_kien) + r"\s*\{", css):
        sau, i = 1, m.end()
        while sau and i < len(css):
            sau += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        ra.append(css[m.end():i - 1])
    assert ra, f"app.css không có khối @media {dieu_kien}"
    return "\n".join(ra)


def _than(bo_chon: str) -> str:
    """Thân của quy tắc có ĐÚNG bộ chọn ấy (gộp nếu khai nhiều lần)."""
    ra = [than for chon, than in _quy_tac(CSS)
          if bo_chon in [c.strip() for c in chon.split(",")]]
    assert ra, f"app.css không có quy tắc `{bo_chon}`"
    return "\n".join(ra)


# ------------------------------------------------------------------ 1. Sản phẩm / Khuyến mãi

_NEN_SP = r"""
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const window = {};
const nghe = {};
const document = { addEventListener(ten, fn) { (nghe[ten] = nghe[ten] || []).push(fn); },
  getElementById() { return null; } };
const diToi = [];
function doiMan(ten) { diToi.push(["doiMan", ten]); return true; }
function knChonPhan(p) { diToi.push(["knChonPhan", p]); }
function manDuocThay() { return true; }
function tabDuocThay() { return true; }
"""

# Đúng thân lỗi máy chủ trả ở cấu hình xuất xưởng (`ERP_LOAI=tep`), chép từ
# agent/erp/cong.py + agent/erp/loi_v2.py — `api()` gắn nó vào `err.chi_tiet`.
_LOI_CHUA_NOI = {
    "ok": False, "ma_loi": MA_CHUA_NOI, "phan_loai": "du_lieu_khong_hop_le",
    "nhom_loi_ui": "mat_ket_noi", "tieu_de_loi": "Chưa cấu hình kết nối tới ERPNext",
    "huong_dan": ("Hệ thống đang ở chế độ tệp cục bộ; quản trị sản phẩm và khuyến mãi yêu cầu kết nối "
                  "trực tiếp tới ERPNext (không đọc dữ liệu từ catalog.json)."),
    "cho_phep_ghi": False,
    "thong_diep": ("Nguồn ERP hiện tại ('tep') không hỗ trợ nghiệp vụ thương mại ERPNext v2; "
                   "cấm fallback sang data/catalog.json."),
    "http_status": 503,
}


def _chay_sp(kich_ban: str):
    return _node(_NEN_SP + _src("thuong-mai/29-san-pham-gia.js") + kich_ban)


def test_ma_loi_dashboard_nhan_dung_la_ma_may_chu_tra():
    """Hai đầu phải cùng một chuỗi: máy chủ đổi tên mã mà dashboard không đổi
    theo thì khối đỏ viết cho lập trình viên lặng lẽ quay lại."""
    assert f'ma_loi="{MA_CHUA_NOI}"' in (ROOT / "agent" / "erp" / "cong.py").read_text(encoding="utf-8")
    assert f'"{MA_CHUA_NOI}"' in _src("thuong-mai/29-san-pham-gia.js")


def test_chua_noi_erp_la_trang_thai_rong_de_hieu_khong_phai_khoi_loi_do():
    d = _chay_sp(r"""
    const err = Object.assign(new Error(%s), { ma: 503, chi_tiet: %s });
    const pt = window.spPhanTichLoiERP(err);
    const html = window.spVeKhungLoiERP(pt, "data-sp-tai-lai");
    console.log(JSON.stringify({ pt, html }));
    """ % (json.dumps(_LOI_CHUA_NOI["thong_diep"]), json.dumps(_LOI_CHUA_NOI)))
    pt, html = d["pt"], d["html"]
    assert pt["chuaNoiErp"] is True
    assert pt["choPhepGhi"] is False, "chưa nối ERPNext thì nút Thêm/Tạo phải khoá"
    # Không còn câu chữ của lập trình viên, ở cả khung lẫn chú thích nút bị khoá.
    for chu in ("catalog.json", "fallback", "'tep'", "v2", "ERP_LOAI"):
        for noi in (html, pt["tieuDe"], pt["thongDiep"], pt["huongDan"]):
            assert chu not in noi, f"còn chữ kỹ thuật {chu!r}: {noi}"
    assert "sp-canh-bao--do" not in html and 'role="alert"' not in html, (
        "cấu hình xuất xưởng không phải một sự cố — không được hiện khối đỏ")
    # Ba điều chủ cửa hàng cần biết: cần ERPNext, hàng xem ở Kho, đi đâu để nối.
    assert "ERPNext" in html and "danh mục nội bộ" in html and "Kho" in html
    assert "Tích hợp hệ thống ngoài" in html
    assert 'data-sp-di-toi="kho"' in html and 'data-sp-di-toi="erpnext"' in html
    assert 'data-sp-tai-lai="1"' in html, "vừa nối xong ERPNext thì phải tải lại được ngay tại chỗ"


@pytest.mark.parametrize("loi", [
    # 503 vì ERPNext rớt mạng: cùng nhóm `mat_ket_noi` nhưng KHÁC mã.
    {"ma": 503, "chi_tiet": {"ma_loi": "ERPNEXT_UNREACHABLE", "nhom_loi_ui": "mat_ket_noi",
                             "tieu_de_loi": "Chưa kết nối hoặc mất kết nối tới ERPNext",
                             "thong_diep": "Không thể kết nối tới máy chủ ERPNext (ConnectError).",
                             "cho_phep_ghi": False}},
    {"ma": 500, "chi_tiet": "Internal Server Error"},
    {"ma": 403, "chi_tiet": {"nhom_loi_ui": "thieu_quyen_truy_cap", "thong_diep": "Thiếu quyền đọc Item."}},
])
def test_loi_khac_van_hien_do_khong_bi_nuot(loi):
    d = _chay_sp(r"""
    const loi = %s;
    const err = Object.assign(new Error(typeof loi.chi_tiet === "string" ? loi.chi_tiet : loi.chi_tiet.thong_diep), loi);
    const pt = window.spPhanTichLoiERP(err);
    console.log(JSON.stringify({ pt, html: window.spVeKhungLoiERP(pt, "data-km-tai-lai") }));
    """ % json.dumps(loi))
    assert not d["pt"].get("chuaNoiErp")
    assert "sp-canh-bao--do" in d["html"] and 'role="alert"' in d["html"]
    assert "data-sp-di-toi" not in d["html"]
    chu = loi["chi_tiet"] if isinstance(loi["chi_tiet"], str) else loi["chi_tiet"]["thong_diep"]
    assert chu.replace("'", "&#39;") in d["html"], "lỗi thật phải hiện nguyên câu máy chủ trả"


def test_hai_nut_cua_trang_thai_rong_dua_toi_dung_cho():
    d = _chay_sp(r"""
    const bam = (dich) => { for (const fn of nghe.click || []) fn({ target: { closest: (s) =>
      s === "[data-sp-di-toi]" ? { dataset: { spDiToi: dich } } : null } }); };
    bam("kho"); bam("erpnext");
    for (const fn of nghe.click || []) fn({ target: { closest: () => null } });
    console.log(JSON.stringify(diToi));
    """)
    assert d == [["doiMan", "kho"], ["doiMan", "cc-ket-noi"], ["knChonPhan", "tich-hop"]]
    # Đích của nút phải còn thật trong giao diện.
    assert 'data-view="kho"' in HTML and 'id="cc-ket-noi"' in HTML
    assert 'data-kn-phan-nut="tich-hop"' in HTML and "Tích hợp hệ thống ngoài" in HTML


def test_trang_thai_rong_co_css():
    for lop in ("sp-chua-noi", "sp-chua-noi__tieu-de", "sp-chua-noi__y", "sp-chua-noi__nut"):
        assert re.search(rf"\.{lop}\b\s*[{{,]", CSS), f"thiếu CSS cho .{lop}"
        assert lop in _src("thuong-mai/29-san-pham-gia.js")


def test_nut_bi_khoa_o_hai_tab_san_pham_trong_la_bi_khoa():
    """Nhìn trên app thật: chưa nối ERPNext thì "+ Thêm sản phẩm" / "+ Tạo
    khuyến mãi" đã `disabled` nhưng vẫn xanh đậm, con trỏ vẫn là bàn tay —
    bấm vào không có gì xảy ra, và không gì trên nút báo trước điều đó."""
    for tab in ("#sp-danh-sach", "#sp-khuyen-mai"):
        than = _than(f"{tab} .btn:disabled")
        assert re.search(r"opacity:\s*\.\d+", than) and re.search(r"cursor:\s*not-allowed", than)
        assert f'id="{tab[1:]}"' in HTML


_KICH_BAN_VE_TAB = r"""
const window = { GAN_TAB: {} };
const GAN_LOI = new Set();
const state = { tab: {}, toiQuyen: new Set(["x"]) };
const api = () => {}, esc = (s) => s, toast = () => {};
class CustomEvent { constructor(ten, o) { this.type = ten; this.detail = o && o.detail; } }
function el(cls) {
  const e = { className: cls || "", dataset: {}, hidden: false, children: [], nghe: {},
    classList: { contains: (c) => (e.className || "").split(" ").includes(c) },
    after(x) { e.parent.children.splice(e.parent.children.indexOf(e) + 1, 0, x); x.parent = e.parent; },
    append(x) { e.children.push(x); x.parent = e; },
    remove() { const a = e.parent.children; a.splice(a.indexOf(e), 1); },
    addEventListener(ten, fn) { (e.nghe[ten] = e.nghe[ten] || []).push(fn); },
    dispatchEvent(ev) { (e.nghe[ev.type] || []).forEach((fn) => fn(ev)); } };
  return e;
}
const tab = el("tabpanel"); tab.id = "sp-danh-sach"; tab.dataset.gan = "sp-danh-sach"; tab.append(el("tab__goc"));
const view = el("view");
const document = { createElement: () => el(""), getElementById: () => tab };
const $ = () => view;
const $$ = (s, goc) => (s === ".tab__gan" ? goc.children.filter((c) => c.className === "tab__gan") : []);
function tabCuaMan() { return "sp-danh-sach"; }
function cacTab() { return [tab]; }
function tabDuocThay() { return true; }
function tabDongBoThanh() {}
__MA__
const dem = { gan: 0, hienKhe: 0, hienKhung: 0 };
tab.addEventListener("tab:hien", () => { dem.hienKhung += 1; });
window.GAN_TAB["sp-danh-sach"] = (cho) => { dem.gan += 1; cho.addEventListener("tab:hien", () => { dem.hienKhe += 1; }); };
const ra = [];
veTab("sanpham"); ra.push({ ...dem });
veTab("sanpham"); ra.push({ ...dem });
// Mô-đun đăng ký MUỘN được vòng làm mới gắn (ganTabDangHien -> ganKhe); lần
// tab hiện lại kế tiếp vẫn phải báo cho nó.
const tab2 = el("tabpanel"); tab2.dataset.gan = "muon"; tab2.append(el("tab__goc"));
let hienMuon = 0;
window.GAN_TAB["muon"] = (cho) => cho.addEventListener("tab:hien", () => { hienMuon += 1; });
ganKhe(tab2);
document.getElementById = () => tab2;
veTab("sanpham");
console.log(JSON.stringify({ ra, hienMuon }));
"""


def test_lan_dau_gan_tab_khong_tai_hai_lan():
    """
    Gốc của lượt gọi trùng (`/san-pham-quan-tri/bo-chon`, `/khuyen-mai-quan-tri`
    mỗi cái HAI lần khi mở tab): `veTab` vừa gắn mô-đun — mô-đun tự tải ngay —
    vừa phát `tab:hien` cho chính khe ấy trong cùng một nhịp, và mô-đun nào
    cũng nghe `tab:hien` để tải lại. Hợp đồng ở 00-gan-tab.js nói `tab:hien`
    là cho lần tab hiện LẠI.
    """
    src = _src("nen/01b-dieu-huong.js")
    ma = "\n".join(_ham(src, t) for t in ("daGan", "ganKhe", "veTab"))
    d = _node(_KICH_BAN_VE_TAB.replace("__MA__", ma))
    lan1, lan2 = d["ra"]
    assert lan1 == {"gan": 1, "hienKhe": 0, "hienKhung": 1}, (
        f"lần đầu: mô-đun đã tự tải lúc gắn, không phát thêm tab:hien cho khe: {lan1}")
    assert lan2 == {"gan": 1, "hienKhe": 1, "hienKhung": 2}, (
        f"tab hiện LẠI thì khe phải được báo để tải lại: {lan2}")
    assert d["hienMuon"] == 1, "khe gắn ở nhịp làm mới vẫn phải nhận tab:hien lần hiện kế tiếp"


# ------------------------------------------------------------------ 2. tooltip `.sla-tip`

_HIEN_TIP = (":hover", ":focus-within", ".is-open")


def test_tooltip_an_khong_chiem_vung_cuon():
    """
    `.sla-tip` là hộp `position:absolute` rộng ~310px neo vào dấu "?". Ẩn bằng
    `visibility:hidden` thì nó VẪN nằm trong vùng cuộn: dấu "?" gần mép phải
    là cả trang mọc thanh cuộn ngang (đo: scrollWidth 1042 > 1009 ở Cấu hình
    AI → Cơ bản). `display:none` là cách duy nhất để hộp ẩn không có kích thước.
    """
    assert re.search(r"display:\s*none", _than(".sla-tip")), "tooltip ẩn phải là display:none"
    sai = []
    for chon, than in _quy_tac(CSS):
        if not re.search(r"(?<![\w-])display\s*:", than):
            continue
        for c in (x.strip() for x in chon.split(",")):
            if not re.search(r"\.sla-tip(?![\w-])", c):
                continue          # .sla-tip__y, .sla-tip-boc… là phần tử khác
            if c == ".sla-tip" and re.search(r"display:\s*none", than):
                continue
            if not any(h in c for h in _HIEN_TIP):
                sai.append(c)
    assert not sai, f"quy tắc đặt display cho .sla-tip ngoài lúc đang mở — tooltip ẩn lại chiếm vùng cuộn: {sai}"


def test_tooltip_van_mo_bang_re_chuot_ban_phim_va_bam():
    hien = [c.strip() for chon, than in _quy_tac(CSS) if re.search(r"display:\s*grid", than)
            for c in chon.split(",")]
    for cach in (".sla-tip-boc:hover .sla-tip", ".sla-tip-boc:focus-within .sla-tip",
                 ".sla-tip-boc.is-open .sla-tip"):
        assert cach in hien, f"thiếu đường mở tooltip: {cach}"


def test_tooltip_hien_ra_duoc_day_vao_trong_man_hinh():
    src = _src("nen/01-nen.js")
    d = _node(_ham(src, "slaTipDoDich") + r"""
    console.log(JSON.stringify({
      vua:        slaTipDoDich({ left: 100, right: 410 }, 1009),
      tranPhai:   slaTipDoDich({ left: 732, right: 1042 }, 1009),
      tranTrai:   slaTipDoDich({ left: -30, right: 260 }, 375),
      quaRong:    slaTipDoDich({ left: 40, right: 400 }, 375),
    }));""")
    assert d["vua"] == 0
    assert d["tranPhai"] == 1009 - 8 - 1042, "tràn phải: kéo sang trái vừa đủ, chừa mép 8px"
    assert d["tranTrai"] == 8 + 30, "tràn trái: đẩy sang phải"
    assert d["quaRong"] == 8 - 40, "rộng hơn màn hình: ưu tiên mép trái (đầu câu) nằm trong màn hình"
    can = _ham(src, "slaTipCanChinh")
    assert "--sla-tip-dich" in can
    # Dịch bằng LỀ, không bằng transform: đo trên Chrome, `translate` đưa hộp
    # vào trong màn hình nhưng vùng cuộn của trang vẫn tính theo chỗ cũ
    # (scrollWidth 1185 / 1009) — thanh cuộn ngang vẫn mọc.
    goc = _than(".sla-tip")
    assert re.search(r"margin-left:\s*var\(--sla-tip-dich", goc), "hộp neo bằng left"
    assert re.search(r"margin-right:\s*calc\(-1 \* var\(--sla-tip-dich", goc), "hộp neo bằng right"
    assert not re.search(r"(translate|transform):[^;]*--sla-tip-dich", _khong_chu_thich(CSS))
    for su_kien in ("mouseover", "focusin", "click"):
        assert re.search(rf'addEventListener\("{su_kien}",\s*slaTipKhiMo', src), (
            f"mở tooltip bằng {su_kien} mà không căn lại là vẫn tràn khỏi màn hình")


def test_tooltip_mo_ngang_het_cho_thi_mo_xuong_duoi_khong_de_len_dau_hoi():
    """Đo ở Kết nối → Lịch sử (cột phải): hộp mở ngang bị kéo lùi 184px và
    nằm đè lên chính dấu "?" cùng tiêu đề nó giải thích."""
    src = _src("nen/01-nen.js")
    d = _node(_ham(src, "slaTipDeNut") + r"""
    const nut = { left: 815, right: 835, top: 267, bottom: 287 };
    console.log(JSON.stringify({
      ngangBiKeo: slaTipDeNut({ left: 845, right: 1185, top: 261, bottom: 339 }, -184, nut),
      ngangVua:   slaTipDeNut({ left: 845, right: 1185, top: 261, bottom: 339 }, 0, nut),
      duoi:       slaTipDeNut({ left: 815, right: 1125, top: 295, bottom: 380 }, -124, nut),
    }));""")
    assert d == {"ngangBiKeo": True, "ngangVua": False, "duoi": False}
    can = _ham(src, "slaTipCanChinh")
    assert "slaTipDeNut(" in can and '"sla-tip--duoi"' in can
    assert 'classList.remove("sla-tip--duoi")' in can, "mỗi lần mở phải đo lại từ đầu — cửa sổ có thể vừa rộng ra"
    duoi = _than(".sla-tip.sla-tip--duoi")
    assert re.search(r"top:\s*calc\(100% \+ 8px\)\s*!important", duoi)
    assert re.search(r"left:\s*0\s*!important", duoi)


# ------------------------------------------------------------------ 3. thanh tab

_NEN_TAB = r"""
function thanh(rongNhin, rongCuon, cuonTrai) {
  const lop = new Set();
  return { scrollLeft: cuonTrai, clientWidth: rongNhin, scrollWidth: rongCuon, lop,
    classList: { toggle: (c, b) => (b ? lop.add(c) : lop.delete(c)) },
    getBoundingClientRect() { return { left: 200, right: 200 + rongNhin }; } };
}
// Nút nằm ở toạ độ NỘI DUNG [x, x + rong) của thanh.
function nut(bar, x, rong) {
  return { getBoundingClientRect: () => ({ left: 200 + x - bar.scrollLeft, right: 200 + x + rong - bar.scrollLeft }) };
}
"""


def test_tab_dang_chon_duoc_cuon_vao_tam_nhin():
    """Đo trên app thật: Cấu hình chung có 6 tab, thanh rộng 951 trong khung
    727 và giấu thanh cuộn — chọn "Điều phối hội thoại" (qua địa chỉ, thông
    báo, nút "Cấu hình") thì trông như không tab nào được chọn."""
    src = _src("nen/01b-dieu-huong.js")
    d = _node(_NEN_TAB + _ham(src, "tabCuonToi") + r"""
    const ra = {};
    let b = thanh(727, 951, 0);
    tabCuonToi(b, nut(b, 780, 160));            // khuất bên phải
    const p = nut(b, 780, 160).getBoundingClientRect();
    ra.phai = { cuon: b.scrollLeft, trongKhung: p.left >= 200 && p.right <= 927 };
    b = thanh(727, 951, 224);
    tabCuonToi(b, nut(b, 0, 120));              // khuất bên trái
    ra.trai = b.scrollLeft;
    b = thanh(727, 951, 100);
    tabCuonToi(b, nut(b, 300, 150));            // đang thấy trọn: không giật thanh
    ra.yen = b.scrollLeft;
    console.log(JSON.stringify(ra));""")
    assert d["phai"]["cuon"] > 0 and d["phai"]["trongKhung"], d
    assert d["trai"] == 0, "tab đầu khuất bên trái phải kéo thanh về đầu"
    assert d["yen"] == 100, "tab đã thấy trọn thì không đụng vị trí cuộn"
    ve_tab = _ham(src, "veTab")
    assert "tabDongBoThanh(" in ve_tab, "đổi tab / tải trang (đều qua veTab) phải cuộn tab đang chọn vào tầm nhìn"
    dong_bo = _ham(src, "tabDongBoThanh")
    assert "tabCuonToi(" in dong_bo and "tabDanhDauTran(" in dong_bo


def test_thanh_tab_bao_con_cuon_duoc():
    src = _src("nen/01b-dieu-huong.js")
    d = _node(_NEN_TAB + _ham(src, "tabDanhDauTran") + r"""
    const xem = (b) => { tabDanhDauTran(b); return [...b.lop].sort(); };
    console.log(JSON.stringify({
      vua: xem(thanh(727, 727, 0)), dau: xem(thanh(727, 951, 0)),
      giua: xem(thanh(727, 951, 100)), cuoi: xem(thanh(727, 951, 224)),
    }));""")
    assert d == {"vua": [], "dau": ["is-tran-phai"], "giua": ["is-tran-phai", "is-tran-trai"],
                 "cuoi": ["is-tran-trai"]}
    # Dấu hiệu NHÌN THẤY được: mép còn nội dung mờ dần. Thanh cuộn vẫn giấu
    # (`scrollbar-width:none`), nên thiếu ba quy tắc này là không có gì báo.
    for chon in (".tabbar.is-tran-phai", ".tabbar.is-tran-trai", ".tabbar.is-tran-trai.is-tran-phai"):
        assert re.search(r"mask-image:\s*linear-gradient", _than(chon)), f"{chon} phải làm mờ mép"
    # Cuộn tay, đổi cỡ cửa sổ cũng phải cập nhật dấu hiệu.
    assert re.search(r'addEventListener\("scroll",', src) and "tabDanhDauTran(bar)" in src
    assert re.search(r'addEventListener\("resize",', src)


# ------------------------------------------------------------------ 4. hộp "+ Thêm tài khoản"

def test_hop_them_tai_khoan_khong_cao_qua_man_hinh():
    """
    Đo trên app thật: bước 1 cao 850px trên màn 812px (hàng nút "Nhập thủ
    công / Đóng" bị cắt), bước 2 WhatsApp cao hơn màn hình ở cả hai khổ và
    mọc hai thanh cuộn. Hộp phải vừa màn hình, THÂN cuộn bên trong, hàng nút
    đứng yên ở đáy — và chỉ MỘT thanh cuộn.
    """
    lop_phu = _than("#knThemHop")
    assert re.search(r"overflow:\s*hidden", lop_phu), (
        "lớp phủ còn cuộn thì có hai thanh cuộn (lớp phủ + thân hộp)")
    hop = _than("#knThemHop .kn-hop__panel")
    assert re.search(r"max-height:\s*calc\(100dvh\s*-", hop), "hộp phải bị chặn theo chiều cao màn hình"
    assert re.search(r"overflow:\s*hidden", hop)
    for than_cuon in ("#knThemDs", "#knThemNoiDung"):
        t = _than(than_cuon)
        assert re.search(r"overflow-y:\s*auto", t) and re.search(r"min-height:\s*0", t), (
            f"{than_cuon} là phần DUY NHẤT được cuộn")
    assert re.search(r"flex:\s*0 0 auto", _than("#knThemHop .kn-hop__cuoi")), "hàng nút không được co lại hay bị đẩy khỏi hộp"
    # Cấu trúc mà CSS trên dựa vào: thân cuộn và hàng nút là anh em trong cùng cột.
    b1 = HTML[HTML.index('id="knThemBuoc1"'):HTML.index('id="knThemBuoc2"')]
    assert 'id="knThemDs"' in b1 and 'class="kn-hop__cuoi"' in b1
    b2 = HTML[HTML.index('id="knThemForm"'):HTML.index("</form>", HTML.index('id="knThemForm"'))]
    assert 'id="knThemNoiDung"' in b2 and 'class="kn-hop__cuoi"' in b2


def test_o_verify_token_hien_du_chuoi_de_chep():
    """Đo trên app thật (1024px): ô Verify token nằm nửa hàng, rộng 260px mà
    chuỗi hệ thống sinh cần 323px — người dùng chép chuỗi này sang Meta, chép
    thiếu là Meta từ chối webhook mà không nói vì sao."""
    chon = '.kn-noi__o--hai > .field:has(input[name="verify_token"])'
    assert re.search(r"grid-column:\s*1\s*/\s*-1", _than(chon)), "ô verify token phải chiếm cả hàng"
    # Quy tắc trên bám vào tên ô và lớp bọc do 18-ket-noi-kenh.js vẽ ra.
    nguon = _src("ket-noi/18-ket-noi-kenh.js")
    assert 'name: "verify_token"' in nguon and "kn-noi__o--hai" in nguon


# ------------------------------------------------------------------ 5. đầu trang mobile, Nhật ký

def test_dau_trang_mobile_mot_hang_khop_chieu_cao_cac_thanh_dinh_dang_neo():
    """
    Đo ở 375px: đầu trang xuống hai hàng, cao 102px, trong khi mọi thanh dính
    bên dưới neo theo `--masthead-h: 59px` — mất 1/8 màn hình và thanh dính
    chui xuống dưới đầu trang. Sau khi sửa: một hàng, cao đúng 59px.
    """
    m = dict(_quy_tac(_khoi_media("(max-width: 560px)")))
    dau = m[".masthead"]
    assert '"id controls"' in dau and '"id" "controls"' not in _khong_chu_thich(CSS), (
        "đầu trang mobile không được xếp nhận diện và nút điều khiển thành hai hàng")
    assert re.search(r"grid-template-columns:\s*minmax\(0,\s*1fr\)\s+auto", dau), (
        "cột nút điều khiển giữ đúng cỡ của nó; cột tên co lại")
    an = next(than for chon, than in m.items() if ".masthead__sub" in chon)
    assert re.search(r"display:\s*none", an), "dòng phụ là thứ nhường chỗ, không phải đèn trạng thái"
    ten = m[".masthead__title"]
    assert re.search(r"white-space:\s*normal", ten) and "ellipsis" not in ten, (
        "tên cửa hàng xuống dòng chứ không bị cắt cụt bằng dấu …")
    # Đèn trạng thái giữ chữ: bỏ chữ là chỉ còn màu để phân biệt chạy/dừng.
    for chon, than in m.items():
        if "killswitch" in chon:
            assert not re.search(r"display:\s*none", than), chon
    # Các thanh dính neo theo biến này; đầu trang một hàng cao đúng bằng nó.
    assert len(re.findall(r"--masthead-h:\s*\d+px", _khong_chu_thich(CSS))) == 1


def test_nhat_ky_khong_ngat_ten_dang_nhap_giua_chu():
    """Đo ở 375px: cột Người thực hiện bị bóp còn 120px, tên hiện thành
    "chu_shop_th / u". `overflow-wrap:anywhere` cho phép cột co xuống một ký
    tự; `break-word` vẫn ngắt được tên dài bất thường nhưng không bóp cột."""
    cot = _than(".nk-td--actor")
    assert re.search(r"overflow-wrap:\s*break-word", cot) and "anywhere" not in cot
    assert "nk-td--actor" in _src("quan-tri/27-nhat-ky.js") or any(
        "nk-td--actor" in t.read_text(encoding="utf-8") for t in SRC.rglob("*.js"))


# ------------------------------------------------------------------ 6. tao_tai_khoan

@pytest.mark.parametrize("dia_chi, mong", [
    ("https://cskh.cua-hang.vn/", "Đăng nhập tại https://cskh.cua-hang.vn"),
    ("http://127.0.0.1:8019", "Đăng nhập tại http://127.0.0.1:8019"),
])
def test_tao_tai_khoan_chi_dung_dia_chi_dang_cau_hinh(monkeypatch, dia_chi, mong):
    from agent.config import settings
    from scripts.setup import tao_tai_khoan

    monkeypatch.setattr(settings, "public_base_url", dia_chi)
    assert tao_tai_khoan.loi_moi_dang_nhap() == mong


@pytest.mark.parametrize("dia_chi", ["http://host.docker.internal:8000", "", "khong-phai-url"])
def test_tao_tai_khoan_khong_khang_dinh_dia_chi_minh_khong_biet(monkeypatch, dia_chi):
    """`host.docker.internal` là địa chỉ để container n8n gọi vào, không phải
    thứ người dùng mở bằng trình duyệt — và script không biết app nghe cổng
    nào. Khi ấy nói trung tính, không in một địa chỉ như thể chắc chắn."""
    from agent.config import settings
    from scripts.setup import tao_tai_khoan

    monkeypatch.setattr(settings, "public_base_url", dia_chi)
    loi = tao_tai_khoan.loi_moi_dang_nhap()
    assert not loi.startswith("Đăng nhập tại http"), loi
    assert "host.docker.internal" not in loi
    assert "mặc định" in loi and "8000" in loi, "vẫn gợi ý cổng mặc định cho người chạy tại chỗ"


def test_tao_tai_khoan_khong_con_in_cung_dia_chi():
    nguon = (ROOT / "scripts" / "setup" / "tao_tai_khoan.py").read_text(encoding="utf-8")
    assert 'print("Đăng nhập tại http://127.0.0.1:8000")' not in nguon
    assert 'Đăng nhập tại http://127.0.0.1:8000")' not in nguon
    assert nguon.count("loi_moi_dang_nhap()") >= 3, "cả nhánh tạo mới lẫn đổi mật khẩu phải dùng chung một câu"

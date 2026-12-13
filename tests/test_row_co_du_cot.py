"""
Mọi `.row` phải có `.row__flag` — thiếu là nội dung biến mất hoàn toàn.

LỖI THẬT, NGƯỜI DÙNG BÁO BẰNG ẢNH CHỤP MÀN HÌNH (03.09.2026)

`.row` là lưới ba cột:

    grid-template-columns: 3px minmax(0, 1fr) auto;
                           ^^^ dải màu trạng thái

Cột đầu rộng ĐÚNG 3px và dành cho `.row__flag`. Bỏ nó đi thì `.row__body`
tụt lên cột 3px, và toàn bộ chữ bị `overflow: hidden` cắt sạch — trên màn
hình chỉ còn đúng MỘT ký tự ở mép trái.

Hai panel của màn Cấu hình mắc đúng lỗi này: "Ai đổi gì, lúc nào" và
"Không chỉnh được ở đây". Người dùng nhìn thấy một danh sách toàn dòng
trống, chỉ có mốc thời gian bên phải.

VÌ SAO KHÔNG CÓ TEST NÀO BẮT ĐƯỢC

Không lỗi JS, không lỗi HTTP, HTML hợp lệ, `node --check` xanh. Nó chỉ sai
về BỐ CỤC — và bố cục thì chỉ lộ ra khi mở lên nhìn.

Ca kiểm này biến "phải nhìn mới thấy" thành "chạy test là biết".
"""
from __future__ import annotations

import pathlib
import re
import sys

import pytest
from tests.node_tam import chay_node  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT))

# `<div class="row">` mở ra rồi tới thẻ con ĐẦU TIÊN.
_MO_ROW = re.compile(
    r'<div class="row(?:\s[^"]*)?">\s*(?:<!--.*?-->\s*)?<(\w+)([^>]*)>',
    re.S,
)


def _cot_dau_khong_phai_flag(van_ban: str) -> list[str]:
    xau = []
    for m in _MO_ROW.finditer(van_ban):
        thuoc_tinh = m.group(2)
        if "row__flag" in thuoc_tinh:
            continue
        dong = van_ban[: m.start()].count("\n") + 1
        xau.append(f"dòng {dong}: <{m.group(1)}{thuoc_tinh[:60]}>")
    return xau


def test_row_grid_van_co_cot_flag_3px():
    """
    Nếu ai đó bỏ cột 3px khỏi `.row` thì cả ca kiểm dưới thành vô nghĩa —
    và bố cục đổi trên toàn dashboard, không chỉ hai panel này.
    """
    khoi = re.search(r"(?m)^\.row\s*\{([^}]*)\}", CSS)
    assert khoi, "không tìm thấy luật .row"
    than = " ".join(khoi.group(1).split())
    assert "grid-template-columns: 3px" in than, (
        f".row không còn bắt đầu bằng cột 3px: {than[:120]}"
    )


def test_row_trong_html_deu_co_flag():
    xau = _cot_dau_khong_phai_flag(HTML)
    assert not xau, (
        "index.html có .row thiếu .row__flag — nội dung sẽ tụt vào cột 3px "
        "và biến mất:\n" + "\n".join(xau[:8])
    )


def test_row_trong_js_deu_co_flag():
    xau = _cot_dau_khong_phai_flag(JS)
    assert not xau, (
        "app.js dựng .row thiếu .row__flag — nội dung sẽ tụt vào cột 3px "
        "và biến mất:\n" + "\n".join(xau[:8])
    )


def test_ca_kiem_that_su_bat_duoc_loi():
    """
    Canh chính bộ canh. Regex viết hỏng thì nó không khớp gì cả và hai ca
    trên xanh vĩnh viễn — xanh giả, đúng thứ vừa để lọt lỗi này tới tay
    người dùng.
    """
    hong = '<div class="row"><span class="row__body">chu</span></div>'
    assert _cot_dau_khong_phai_flag(hong), "regex không bắt được .row thiếu flag"

    lanh = ('<div class="row"><span class="row__flag"></span>'
            '<span class="row__body">chu</span></div>')
    assert not _cot_dau_khong_phai_flag(lanh), "báo đỏ oan trên .row hợp lệ"


def test_bat_duoc_ca_khi_flag_co_bien_the_mau():
    """`row__flag row__flag--auto` vẫn là flag, không được báo nhầm."""
    lanh = ('<div class="row"><span class="row__flag row__flag--halt"></span>'
            '<span class="row__body">x</span></div>')
    assert not _cot_dau_khong_phai_flag(lanh)


@pytest.mark.parametrize(
    "vung",
    ["#cauhinh-ds", "#kynang-tatca", "#tichhop-ds",
     "#cauhinh-lichsu"],
)
def test_chu_giai_thich_van_duoc_xuong_dong(vung):
    """
    Kèm luôn phần đã sửa lượt trước, cộng `#cauhinh-lichsu` bị bỏ sót lúc
    đó. Cả năm vùng đều là chữ giải thích, không phải nhãn xem trước.
    """
    khoi = re.search(
        re.escape(vung) + r"[^{}]*\.row__sub[^{}]*\{([^}]*)\}", CSS
    )
    assert khoi, f"{vung} .row__sub chưa có luật cho xuống dòng"
    assert "white-space: normal" in " ".join(khoi.group(1).split())


def test_nhat_ky_khong_do_JSON_tho_ra_man_hinh():
    """
    `{"mode":"auto","enabled":"True","zalo_account_id":null,...}` là thứ lập
    trình viên đọc được, không phải người trực ca. Nó dài 200 ký tự và chôn
    mất thứ duy nhất đáng nhìn: cái gì vừa đổi.
    """
    assert "doiThayCauHinh" in JS, "lịch sử cấu hình vẫn đổ JSON thô"
    assert "JSON.stringify(x.chi_tiet)" not in JS


# ------------------------------------------------------------------ giữ từ test_dashboard_chu_khong_bi_cat.py

_VUNG_PHAI_XUONG_DONG = ("#cauhinh-ds", "#kynang-tatca", "#tichhop-ds")


def _khoi_css(selector: str) -> str:
    for m in re.finditer(r"([^{}]+)\{([^}]*)\}", CSS):
        if selector in m.group(1):
            return m.group(2)
    return ""


def test_luat_chung_van_giu_nowrap():
    """Không được sửa `.row__sub` chung — danh sách hội thoại vẫn cần cắt cụt."""
    than = _khoi_css(".row__sub")
    assert "nowrap" in than, (
        "luật .row__sub chung đã mất nowrap — danh sách hội thoại sẽ dài ra"
    )


@pytest.mark.parametrize("vung", _VUNG_PHAI_XUONG_DONG)
def test_vung_do_that_su_ton_tai_trong_html(vung):
    assert f'id="{vung.lstrip("#")}"' in HTML, (
        f"{vung} có luật CSS nhưng không có phần tử nào mang id đó"
    )


def test_man_cau_hinh_va_ky_nang_deu_dung_row_sub():
    for ham in ("loadCauHinh", "veDongKyNang"):
        i = JS.find(f"function {ham}")
        assert i != -1, f"không tìm thấy {ham} trong app.js"
        than = JS[i:i + 2600]
        assert "row__sub" in than, (
            f"{ham} không còn dùng .row__sub — luật cho chữ xuống dòng thành vô dụng"
        )


def test_ve_su_co_tren_5_kenh_co_row_flag():
    """Khi có > 5 kênh cần xác thực, dòng tổng hợp themKenh vẫn có .row__flag ở cột đầu."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("cần node để kiểm tra _veSuCo")
    src = (ROOT / "dashboard" / "src" / "quan-tri/16-lich-ca.js").read_text(encoding="utf-8")
    fn = src[src.index("function _veSuCo("):src.index("function _veNhanVienCa(")]
    script = (
        "const dom = {\n"
        "  '#cvSuCoPanel': { classList: { toggle() {} } },\n"
        "  '#dsChet': { innerHTML: '' },\n"
        "  '#dsKenhLoi': { innerHTML: '' },\n"
        "  '#cvSuCoNote': { textContent: '' },\n"
        "};\n"
        "function $(s) { return dom[s] || null; }\n"
        "function esc(s) { return String(s ?? ''); }\n"
        + fn
        + "\nconst kenh = Array.from({ length: 7 }, (_, i) => ({ display_name: 'K' + i, kenh_nhan: 'Zalo', muc: 'canh_bao', ly_do: 'Hết phiên' }));\n"
        "_veSuCo({ tin_nhan_loi: { muc: [], so_luong: 0 }, kenh_can_xac_thuc: kenh, so_kenh_can_xac_thuc: 7 });\n"
        "console.log(JSON.stringify({ html: dom['#dsKenhLoi'].innerHTML }));\n"
    )
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    html = json.loads(r.stdout)["html"]
    assert "Còn 2 kênh cần xác thực khác." in html
    assert "Xem tất cả (7)" in html
    assert not _cot_dau_khong_phai_flag(html)

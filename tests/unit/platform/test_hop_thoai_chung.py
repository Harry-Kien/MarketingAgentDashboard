"""
Dashboard không còn hộp prompt()/alert() của trình duyệt; mọi chỗ hỏi
người dùng đi qua MỘT hộp thoại chung (`hoiHop`).

VÌ SAO
------
prompt() có đúng một ô chữ: không nhãn, không ô số, không ô ngày, không
kiểm gì. Hỏi hai thứ là hai hộp nối nhau — bấm Huỷ ở hộp sau là mất hộp
trước. Đo trên hệ thống thật 14.09.2026: Tạo việc bắt gõ ngày dạng
YYYY-MM-DD vào ô chữ; Nhập kho, Kiểm kê, Gộp khách, Đo bài đăng, Tắt agent
đều là chuỗi prompt. Một hộp chung, dựng ô theo mô tả, dùng lại lớp phủ
`.cong` của màn đăng nhập — cả app chỉ có một kiểu hộp thoại.

Cùng đợt: những lỗi giao diện đo được bằng DOM trên 17 màn ở 1366px và
375px — dải nút gợi ý Phòng thử tràn tới 3.312px, Nhật ký hiện JSON thô
bị cắt, ô cấu hình không có nhãn, nhãn trạng thái tràn mép ở khổ điện
thoại, 74 nút cao 26px không bấm được bằng ngón tay.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
# Gói thứ hai, cho cửa hàng dùng ERPNext: màn Đơn/Kho là bộ mã KHÁC
# (dashboard/src/thuong-mai-erpnext/), nên ràng buộc về hộp thoại phải canh
# riêng cho nó chứ không suy từ `app.js`.
JS_ERPNEXT = (ROOT / "dashboard" / "app-erpnext.js").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")


def _khoi(dau: str, dai: int = 1400, js: str = JS) -> str:
    i = js.index(dau)
    return js[i:i + dai]


# ---------------- không còn hộp của trình duyệt ----------------

def _bo_chu_thich(js: str) -> str:
    """
    Xoá chú thích nhưng GIỮ số dòng (thay bằng dòng trống), để dòng báo
    lỗi trỏ đúng chỗ. Chú thích của chính bản vá nhắc tới "prompt()" — quét
    cả chú thích là chốt đỏ vì lời giải thích của nó.
    """
    js = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), js, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", js)


def test_khong_con_prompt_hay_alert_nao():
    """Chốt tổng: thêm một prompt() mới ở bất kỳ đâu là đỏ ngay — ở CẢ hai gói."""
    for ten, js in (("app.js", JS), ("app-erpnext.js", JS_ERPNEXT)):
        ma = _bo_chu_thich(js)
        con = [m.start() for m in re.finditer(r"(?<![\w.])(prompt|alert)\(", ma)]
        dong = sorted({ma.count("\n", 0, i) + 1 for i in con})
        assert not dong, f"{ten}: còn prompt()/alert() ở dòng: {dong}"


def test_bo_chu_thich_van_bat_duoc_prompt_that():
    """
    Canh chính bộ lọc trên: lọc quá tay là chốt tổng xanh với mọi thứ.

    Chỉ bỏ `//` ĐẦU DÒNG, cố ý: bỏ `//` giữa dòng là cắt luôn `https://`
    trong chuỗi, và mã sau đó thành thứ không còn là mã.
    """
    assert "prompt(" not in _bo_chu_thich("/* prompt() */ x = 1;\n  // prompt(\n")
    assert "prompt(" in _bo_chu_thich("/* ok */ const a = prompt('x'); // ghi chú\n")
    assert "https://x" in _bo_chu_thich('u = "https://x"; // web\n')


def test_hop_thoai_chung_ton_tai_va_dong_duoc_bang_esc():
    assert 'id="congHoi"' in HTML and 'id="hoiform"' in HTML
    assert "function hoiHop(" in JS and "function hoiDong(" in JS
    assert 'e.key === "Escape" && hoiDangMo' in JS
    # Hộp mới thay hộp cũ, không chồng hai Promise treo mãi.
    assert "if (hoiDangMo) hoiDong(null);" in JS


def test_tam_cho_hoi_deu_di_qua_hop_chung():
    # Phần dùng chung + màn Kho của gói mặc định (kho Postgres).
    for dau in ('$("#cv-them")', '$$("[data-knhap]")', '$$("[data-kkiemke]")',
                "async function rtYeuCauDem",
                # 18a của nhánh gộp bắt nút Tắt AI bằng uỷ quyền sự kiện, không gắn từng nút.
                'const agentBat = e.target.closest("[data-agentbat]")'):
        assert "hoiHop(" in _khoi(dau), f"{dau} chưa dùng hoiHop"
    # Gộp khách (Customer 360) không còn nút `#gopLam` hỏi lý do qua hoiHop:
    # nay là một hộp riêng có bước xem trước, mở bằng lớp phủ chung
    # `spMoModalLop` — vẫn không có prompt() nào (chốt tổng ở trên canh).
    assert "window.spMoModalLop(modal" in _khoi("async function khMoGop", dai=2600)
    # Gói ERPNext: nhập kho / kiểm kê là hộp riêng trên cùng lớp phủ chung.
    for dau in ("window.khoMoModalNhapKho = async function", "window.khoMoModalKiemKe = async function"):
        assert "window.spMoModalLop" in _khoi(dau, js=JS_ERPNEXT), f"{dau} (ERPNext) không dùng lớp phủ chung"


def test_tao_viec_co_o_ngay_that():
    """Gõ YYYY-MM-DD vào ô chữ là gõ sai một nửa số lần; ô ngày thì không."""
    khoi = _khoi('$("#cv-them")')
    assert 'type: "date"' in khoi
    # Hạn "ngày X" = hết ngày X giờ máy người dùng, không phải 0h UTC.
    assert 'new Date(d.han + "T23:59:59")' in khoi


def test_nhap_kho_kiem_ke_co_o_so():
    # Gói mặc định: hỏi qua hộp chung, ô số do `hoiHop` dựng.
    assert 'type: "number"' in _khoi('$$("[data-knhap]")')
    khoi = _khoi('$$("[data-kkiemke]")')
    assert 'type: "number"' in khoi and "required: true" in khoi
    # Gói ERPNext: hộp riêng, ô số viết thẳng trong khung.
    khoi_nhap = _khoi("function veBangVaTongHop()", dai=2600, js=JS_ERPNEXT)
    assert 'type="number"' in khoi_nhap and "required" in khoi_nhap
    khoi_kk = _khoi("function veModalKiemKe()", dai=3200, js=JS_ERPNEXT)
    assert 'type="number" name="counted_qty" min="0" step="1" required' in khoi_kk


# ---------------- lỗi giao diện đo được ----------------

def test_nhat_ky_khong_hien_json_tho():
    khoi = _khoi("function nkDong(b)", dai=1800)
    assert "b.hanh_dong" in khoi and "b.ket_qua" in khoi
    assert "JSON.stringify" not in khoi, "dòng chính của Nhật ký không được in JSON thô"
    assert "function loadEvents" not in JS, "caller loadEvents cũ gọi /api/events đã được loại bỏ"


def test_goi_y_phong_thu_xuong_dong():
    khoi = _khoi("async function loadPhongThu")
    assert 'class="row__sub row__sub--truot"' in khoi
    assert "veChatPhongThu();" in khoi     # khung chat không trống trơn lúc mới mở


def test_o_cau_hinh_co_nhan_cho_bo_doc_man_hinh():
    khoi = _khoi("function oNhapCauHinh")
    assert khoi.count('aria-label="${esc(m.nhan)}"') == 3
    assert 'aria-label="Hồ sơ agent cho' in JS
    assert 'data-api-khoa="${m.khoa}" aria-label=' in JS


def test_kho_dien_thoai_nut_du_cao_va_nhan_khong_tran():
    # app.css của nhánh gộp có nhiều khối 560px (khối đầu là .ls-hai-cot): gom MỌI khối, không chỉ khối đầu.
    khoi, pos = [], 0
    while (i := CSS.find("@media (max-width: 560px)", pos)) != -1:
        j = sau = CSS.index("{", i) + 1
        sau_dem = 1
        while sau_dem:
            sau_dem += {"{": 1, "}": -1}.get(CSS[j], 0)
            j += 1
        khoi.append(CSS[sau:j - 1])
        pos = j
    mobile = "\n".join(khoi)
    # So trên bản ép khoảng trắng: một luật viết một dòng hay viết kiểu
    # Prettier (mỗi thuộc tính một dòng) phải cùng đạt.
    gon = _gon(mobile)
    assert _gon(".btn--sm, .chip { padding: 7px 12px; min-height: 34px; }") in gon
    assert _gon(".row__side { max-width: 46%; flex-wrap: wrap; }") in gon
    assert _gon(".tag, .src, .pill { white-space: normal;") in gon
    # Nhãn nằm trong tiêu đề một dòng: tiêu đề phải xuống dòng ở khổ hẹp.
    assert _gon(".row__title { white-space: normal;") in gon


def _gon(css: str) -> str:
    return re.sub(r"\s*([{}:;,])\s*", r"\1", css)


def test_khong_con_chu_PII_trong_danh_sach_khach():
    """Chủ shop không biết PII là gì; họ biết SĐT và email."""
    assert "Chưa có PII xác minh" not in JS

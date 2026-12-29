"""
Tab đang mở chạy SAI gói giao diện thì phải có người biết.

VÌ SAO
------
Dashboard có hai gói (`app.js` cho kho Postgres, `app-erpnext.js` cho cửa
hàng dùng ERPNext) và máy chủ chọn theo chế độ ở từng lượt tải TRANG GỐC
(`agent/giao_dien.py`). Tab đã mở thì không ai chọn lại hộ: ở contact center
người trực để tab suốt ca, nên chế độ đổi (`ERP_LOAI` đổi rồi khởi động lại)
là tab ấy tiếp tục chạy gói cũ trên máy chủ mới.

  · Gói ERPNext trên máy chủ kho Postgres: mọi lời gọi `/api/don-hang-thuong-mai/*`,
    `/api/kho-quan-tri/*` nhận 503 `ERPNEXT_MODE_REQUIRED`. Vòng làm mới 6 giây
    bắn toast "Không nối được máy chủ" mãi — sai nguyên nhân, không lối ra.
  · Gói mặc định trên máy chủ ERPNext: TỆ HƠN, vì không lỗi nào hiện. Màn Đơn /
    Kho đọc bộ route của kho Postgres trong khi nguồn chuẩn đã là ERPNext.

Máy chủ là nguồn sự thật: `/api/toi` (tab gọi lúc khởi động và mỗi nhịp 6
giây) mang `goi_giao_dien`. Tab so với gói mình đang chạy; lệch thì hiện một
dải thông báo có nút «Tải lại» — KHÔNG tự tải lại, vì tự tải lại là xoá chữ
người trực đang gõ dở.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent import giao_dien
from agent.config import settings
from agent.security import xac_thuc
from tests.node_tam import chay_node

ROOT = Path(__file__).resolve().parents[3]
DASH = ROOT / "dashboard"
NGUON = DASH / "src" / "nen" / "01a-goi-lech.js"
GOI = {
    "mac_dinh": (DASH / "app.js", DASH / "index.html"),
    "erpnext": (DASH / "app-erpnext.js", DASH / "index-erpnext.html"),
}

_NGUOI = {"id": "00000000-0000-4000-8000-000000000001", "ten_dang_nhap": "lan",
          "ho_ten": "Lan", "quyen": ["hoi_thoai.doc"], "phai_doi_mat_khau": False}


def _doc(tep: Path) -> str:
    return tep.read_text(encoding="utf-8")


def _bo_chu_thich(js: str) -> str:
    """Chú thích của mã này nhắc đúng những chuỗi đang canh (`location.reload()`,
    câu toast) — soi cả chú thích là đếm nhầm chữ thành mã."""
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"^\s*//.*$", "", js, flags=re.M)


# ---------------- máy chủ: /api/toi báo gói đúng ----------------

@pytest.fixture
def client(monkeypatch):
    """App ĐẦY ĐỦ, không lifespan (không mở Postgres); phiên được giả ở đúng
    một chỗ mà cả middleware đăng nhập lẫn `/api/toi` cùng đọc."""
    from agent.main import app

    async def phien(_token: str) -> dict:
        return _NGUOI

    monkeypatch.setattr(xac_thuc, "doc_phien", phien)
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    return TestClient(app)


@pytest.mark.parametrize("erp_loai,goi", [
    ("tep", "mac_dinh"), ("", "mac_dinh"), (None, "mac_dinh"),
    # Odoo là ERP ngoài nhưng KHÔNG phải ERPNext: vẫn là gói mặc định.
    ("odoo", "mac_dinh"),
    ("erpnext", "erpnext"), (" ERPNext ", "erpnext"),
])
def test_api_toi_bao_goi_giao_dien_theo_che_do(client, monkeypatch, erp_loai, goi):
    monkeypatch.setattr(settings, "erp_loai", erp_loai)
    kq = client.get("/api/toi")
    assert kq.status_code == 200, kq.text
    than = kq.json()
    assert than["goi_giao_dien"] == goi
    # Trường mới không được đè hay làm rơi thứ dashboard vẫn đọc.
    assert than["id"] == _NGUOI["id"] and than["quyen"] == _NGUOI["quyen"]


def test_api_toi_va_trang_goc_khong_bao_gio_tra_loi_khac_nhau(client, monkeypatch):
    """
    Canh "một phép chọn": gói `/api/toi` báo phải là gói mà trang gốc máy chủ
    đang phục vụ nạp — ở mọi chế độ, kể cả khi chốt một chiều sau cutover bật.
    Hai nơi tự tính riêng thì sớm muộn lệch nhau, và lệch là dải thông báo
    hiện mãi dù người dùng đã tải lại (hoặc không bao giờ hiện).
    """
    script = {"mac_dinh": '<script src="/app.js">', "erpnext": '<script src="/app-erpnext.js">'}
    da_thay = set()
    for erp_loai, khoa_cutover in [("tep", False), ("odoo", False), ("erpnext", False), ("tep", True)]:
        monkeypatch.setattr(settings, "erp_loai", erp_loai)
        monkeypatch.setattr(settings, "single_sor_cutover_locked", khoa_cutover, raising=False)
        goi = client.get("/api/toi").json()["goi_giao_dien"]
        trang = client.get("/").text
        assert script[goi] in trang, (erp_loai, khoa_cutover, goi)
        da_thay.add(goi)
    assert da_thay == {"mac_dinh", "erpnext"}, "bảng chế độ phải đi qua cả hai gói"


def test_api_toi_khong_ghi_vao_ban_ghi_phien(client, monkeypatch):
    """`doc_phien` trả cùng một dict cho middleware và route; gắn trường thẳng
    vào đó là sửa dữ liệu của nơi khác (và của bộ đệm phiên, nếu sau này có)."""
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    assert client.get("/api/toi").json()["goi_giao_dien"] == "erpnext"
    assert "goi_giao_dien" not in _NGUOI


def test_api_toi_chua_dang_nhap_van_401_khong_lo_che_do(monkeypatch):
    from agent.main import app

    async def khong_phien(_token: str):
        return None

    monkeypatch.setattr(xac_thuc, "doc_phien", khong_phien)
    kq = TestClient(app).get("/api/toi")
    assert kq.status_code == 401 and "goi_giao_dien" not in kq.text


def test_ten_goi_la_ham_thuan_cung_bang_voi_trang_goc():
    assert giao_dien.ten_goi(False) == giao_dien.GOI_MAC_DINH == "mac_dinh"
    assert giao_dien.ten_goi(True) == giao_dien.GOI_ERPNEXT == "erpnext"
    # Tên gói và trang gốc đi theo CÙNG một đối số — không có bảng thứ hai.
    assert giao_dien.trang_goc(False) == "index.html" and giao_dien.trang_goc(True) == "index-erpnext.html"


# ---------------- hai gói đều mang đoạn phát hiện lệch ----------------

@pytest.mark.parametrize("goi", sorted(GOI))
def test_ca_hai_goi_mang_doan_phat_hien_lech(goi):
    js = _doc(GOI[goi][0])
    assert _doc(NGUON) in js, f"{GOI[goi][0].name} thiếu 01a-goi-lech.js — khai vào cả hai nguon*.json rồi đóng gói lại"
    for moc in ("function tenGoiDangChay()", "function goiLech(", "function datGoiMayChu(",
                "function goiTheoLoi("):
        assert moc in js, f"{GOI[goi][0].name} thiếu {moc}"


@pytest.mark.parametrize("goi", sorted(GOI))
def test_ten_goi_phia_js_khop_ten_goi_may_chu(goi):
    """Hai phía so CHUỖI với nhau: đổi tên ở một phía là dải hiện ở mọi tab."""
    js = _doc(GOI[goi][0])
    m = re.search(r'function tenGoiDangChay\(\) \{ return dangChayGoiErpnext\(\) \? "(\w+)" : "(\w+)"; \}', js)
    assert m, "tenGoiDangChay() đã đổi dạng — cập nhật phép canh này"
    assert m.groups() == (giao_dien.GOI_ERPNEXT, giao_dien.GOI_MAC_DINH)


@pytest.mark.parametrize("goi", sorted(GOI))
def test_vong_lam_moi_dua_goi_may_chu_vao_phep_so(goi):
    js = _doc(GOI[goi][0])
    i = js.index("async function dongBoQuyen()")
    than = js[i:js.index("\n}", i)]
    assert "datGoiMayChu(nguoi.goi_giao_dien)" in than, (
        "dongBoQuyen() (chạy lúc khởi động và mỗi 6 giây) phải đưa `goi_giao_dien` "
        "của /api/toi vào datGoiMayChu() — không thì không ai so")


@pytest.mark.parametrize("goi", sorted(GOI))
def test_api_xu_ly_rieng_503_can_che_do_erpnext(goi):
    from agent.api.commerce.chot_che_do import MA_LOI

    js = _doc(GOI[goi][0])
    assert f'const MA_LOI_CAN_ERPNEXT = "{MA_LOI}";' in js, "mã lỗi phía JS lệch với chốt chế độ phía máy chủ"
    i = js.index("async function api(")
    than = js[i:js.index("\n}", i)]
    assert "goiTheoLoi(res.status, detail)" in than and "datGoiMayChu(" in than, (
        "api() phải nhận ra 503 ERPNEXT_MODE_REQUIRED và bật dải «tải lại» thay vì "
        "ném một lỗi chung chung")


@pytest.mark.parametrize("goi", sorted(GOI))
def test_khung_trang_co_dai_thong_bao_va_nut_tai_lai(goi):
    html = _doc(GOI[goi][1])
    m = re.search(r'<div id="goi-lech"[^>]*>', html)
    assert m, f"{GOI[goi][1].name} thiếu dải #goi-lech"
    the = m.group(0)
    # role="alert" đứng SẴN trong HTML: vùng báo phải có mặt trước khi chữ được
    # đặt vào thì trình đọc màn hình mới đọc lên. `hidden`: mặc định không hiện.
    assert 'role="alert"' in the and " hidden" in the and 'class="goi-lech"' in the
    assert re.search(r'<button type="button"[^>]*id="goiLechTaiLai"[^>]*>Tải lại</button>', html)
    assert 'id="goiLechNoi"' in html


def test_dai_thong_bao_co_css():
    css = _doc(DASH / "app.css")
    assert re.search(r"^\.goi-lech \{", css, re.M) and re.search(r"^\.goi-lech__noi \{", css, re.M)


def test_khong_tu_tai_lai_trang():
    """Tự `location.reload()` khi thấy lệch là xoá chữ người trực đang gõ dở.
    Lệnh tải lại chỉ được nằm trong handler của nút."""
    ma = _bo_chu_thich(_doc(NGUON))
    assert ma.count("location.reload()") == 1
    i = ma.index("location.reload()")
    assert '$("#goiLechTaiLai")?.addEventListener("click"' in ma[max(0, i - 200):i]


# ---------------- hành vi: chạy mã thật bằng node ----------------

_IN_KET_QUA = "process.stdout.write(JSON.stringify(ra));\n"

_KHUNG = r"""
const dom = {};
function mk() {
  return { hidden: true, textContent: "", _lop: new Set(),
    classList: { toggle(c, b) { b ? this._o._lop.add(c) : this._o._lop.delete(c); } },
    addEventListener(su, fn) { this["on_" + su] = fn; } };
}
for (const id of ["#goi-lech", "#goiLechNoi", "#goiLechTaiLai"]) { dom[id] = mk(); dom[id].classList._o = dom[id]; }
function $(s) { return dom[s] || null; }
const toasts = [], canhBao = [];
function toast(m, bad) { toasts.push([m, !!bad]); }
const console = { warn(...a) { canhBao.push(a.join(" ")); }, log() {}, error() {} };
let taiLai = 0;
const location = { reload() { taiLai++; } };
const state = {};
let GOI_ERP = __GOI_ERP__;
function dangChayGoiErpnext() { return GOI_ERP; }
__MA__
const ra = {};
__KICH_BAN__
process.stdout.write(JSON.stringify(ra));
"""


def _chay(kich_ban: str, *, goi_erp: bool, tu_in: bool = False) -> dict:
    """`tu_in`: kịch bản bất đồng bộ tự in `ra` khi xong — bỏ dòng in đồng bộ của khung."""
    node = shutil.which("node")
    if not node:
        pytest.skip("cần node để chạy mã phát hiện lệch gói")
    khung = _KHUNG.replace(_IN_KET_QUA, "") if tu_in else _KHUNG
    ma = (khung.replace("__GOI_ERP__", "true" if goi_erp else "false")
          .replace("__MA__", _doc(NGUON)).replace("__KICH_BAN__", kich_ban))
    kq = chay_node(node, ma, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert kq.returncode == 0, kq.stderr
    return json.loads(kq.stdout)


def test_ham_so_sanh_goi():
    ra = _chay("""
      ra.bang = [
        goiLech("mac_dinh", "mac_dinh"), goiLech("erpnext", "erpnext"),
        goiLech("erpnext", "mac_dinh"), goiLech("mac_dinh", "erpnext"),
        goiLech(undefined, "mac_dinh"), goiLech(null, "erpnext"), goiLech("", "erpnext"),
        goiLech("goi-moi-chua-biet", "mac_dinh"),
      ];
      ra.ten = tenGoiDangChay();
    """, goi_erp=False)
    assert ra["ten"] == "mac_dinh"
    # Khớp -> không lệch; khác -> lệch; máy chủ KHÔNG nói (bản máy chủ cũ hơn
    # tab) -> không đoán. Tên gói tab chưa biết vẫn là lệch: máy chủ đã có gói
    # mới mà tab này không phải gói ấy.
    assert ra["bang"] == [False, False, True, True, False, False, False, True]
    assert _chay("ra.ten = tenGoiDangChay();", goi_erp=True)["ten"] == "erpnext"


@pytest.mark.parametrize("goi_erp,goi_may_chu,chu_phai_co", [
    (False, "erpnext", "ERPNext"),
    (True, "mac_dinh", "kho của hệ thống"),
])
def test_lech_thi_hien_dai_co_nut_tai_lai_va_khong_tu_tai_lai(goi_erp, goi_may_chu, chu_phai_co):
    ra = _chay(f"""
      datGoiMayChu({json.dumps(goi_may_chu)});
      ra.an = dom["#goi-lech"].hidden; ra.chu = dom["#goiLechNoi"].textContent;
      ra.taiLaiTruocKhiBam = taiLai; ra.toasts = toasts.slice();
      // Nhịp 6 giây kế tiếp báo cùng điều ấy: không bắn lại toast.
      datGoiMayChu({json.dumps(goi_may_chu)}); datGoiMayChu({json.dumps(goi_may_chu)});
      ra.soToast = toasts.length;
      dom["#goiLechTaiLai"].on_click();
      ra.taiLaiSauKhiBam = taiLai;
    """, goi_erp=goi_erp)
    assert ra["an"] is False
    assert chu_phai_co in ra["chu"] and "Tải lại" in ra["chu"]
    assert ra["taiLaiTruocKhiBam"] == 0, "thấy lệch mà tự tải lại là xoá chữ đang gõ"
    assert ra["taiLaiSauKhiBam"] == 1
    assert ra["soToast"] == 1 and ra["toasts"][0][1] is True


@pytest.mark.parametrize("goi_erp,goi_may_chu", [(False, "mac_dinh"), (True, "erpnext")])
def test_khop_thi_khong_hien_gi(goi_erp, goi_may_chu):
    ra = _chay(f"""
      datGoiMayChu({json.dumps(goi_may_chu)});
      ra.an = dom["#goi-lech"].hidden; ra.toasts = toasts.length; ra.chu = dom["#goiLechNoi"].textContent;
    """, goi_erp=goi_erp)
    assert ra == {"an": True, "toasts": 0, "chu": ""}


def test_che_do_quay_lai_khop_thi_dai_tu_tat():
    """Chiều ngược: dải không được dính mãi. Máy chủ quay về đúng chế độ của
    tab (đổi nhầm rồi đổi lại) thì tab này lại là tab đúng."""
    ra = _chay("""
      datGoiMayChu("erpnext"); ra.luc_lech = dom["#goi-lech"].hidden;
      datGoiMayChu("mac_dinh"); ra.luc_khop = dom["#goi-lech"].hidden; ra.chu = dom["#goiLechNoi"].textContent;
      datGoiMayChu("erpnext"); ra.lech_lai = dom["#goi-lech"].hidden; ra.soToast = toasts.length;
    """, goi_erp=False)
    assert ra["luc_lech"] is False and ra["luc_khop"] is True and ra["chu"] == ""
    # Lệch LẠI là một sự kiện mới: phải báo lại.
    assert ra["lech_lai"] is False and ra["soToast"] == 2


def test_may_chu_khong_noi_goi_nao_thi_khong_doan_nhung_co_ghi_lai():
    ra = _chay("""
      datGoiMayChu(undefined); datGoiMayChu(undefined);
      ra.an = dom["#goi-lech"].hidden; ra.toasts = toasts.length; ra.canhBao = canhBao;
    """, goi_erp=True)
    assert ra["an"] is True and ra["toasts"] == 0
    assert len(ra["canhBao"]) == 1 and "goi_giao_dien" in ra["canhBao"][0], (
        "máy chủ thôi báo gói thì phép so chết câm — ít nhất phải để lại một dòng trong console")


def test_503_can_che_do_erpnext_chi_la_lech_goi_o_goi_erpnext():
    chi_tiet = {"ok": False, "ma_http": 503, "ma_loi": "ERPNEXT_MODE_REQUIRED", "thong_diep": "x"}
    kich_ban = f"""
      const ct = {json.dumps(chi_tiet)};
      ra.dung = goiTheoLoi(503, ct);
      ra.sai_ma_http = goiTheoLoi(500, ct);
      ra.sai_ma_loi = goiTheoLoi(503, {{ ma_loi: "ERPNEXT_UNAVAILABLE" }});
      ra.chuoi = goiTheoLoi(503, "Service Unavailable");
      ra.rong = goiTheoLoi(503, null);
    """
    erp = _chay(kich_ban, goi_erp=True)
    assert erp == {"dung": "mac_dinh", "sai_ma_http": "", "sai_ma_loi": "", "chuoi": "", "rong": ""}
    # Gói mặc định không gọi bộ route ERPNext (test_hai_bien_the_giao_dien canh).
    # Nếu vẫn nhận mã này thì đó là lỗi MÃ, tải lại không chữa được — không
    # được bảo người dùng tải lại.
    assert _chay(kich_ban, goi_erp=False)["dung"] == ""


def test_api_that_bat_dai_khi_nhan_503_can_che_do_erpnext():
    """Chạy `api()` THẬT của gói ERPNext với fetch giả trả đúng thân lỗi của chốt."""
    from agent.api.commerce.chot_che_do import MA_LOI

    nen = _doc(DASH / "src" / "nen" / "01-nen.js")
    ham_api = nen[nen.index("async function api("):nen.index("\n}", nen.index("async function api(")) + 2]
    than = {"detail": {"ok": False, "ma_http": 503, "ma_loi": MA_LOI,
                       "thong_diep": "Chức năng này chỉ dùng khi cửa hàng lấy ERPNext làm nguồn kho và đơn hàng."}}
    kich_ban = ham_api + f"""
      let than = {json.dumps(than)}, ma = 503;
      globalThis.fetch = async () => ({{ ok: false, status: ma, statusText: "Service Unavailable", json: async () => than }});
      (async () => {{
        try {{ await api("/don-hang-thuong-mai"); ra.nem = false; }}
        catch (e) {{ ra.nem = true; ra.cau = e.message; ra.ma = e.ma; ra.goi_lech = e.goi_lech === true; ra.ma_loi = e.chi_tiet.ma_loi; }}
        ra.an = dom["#goi-lech"].hidden; ra.chu = dom["#goiLechNoi"].textContent;
        // Chiều ngược: 503 KHÁC (ERPNext sập) không được biến thành "tải lại".
        dom["#goi-lech"].hidden = true;
        than = {{ detail: {{ ma_loi: "ERPNEXT_UNAVAILABLE", thong_diep: "ERPNext không phản hồi" }} }};
        try {{ await api("/don-hang-thuong-mai"); }}
        catch (e) {{ ra.cau_khac = e.message; ra.goi_lech_khac = e.goi_lech === true; }}
        ra.an_khac = dom["#goi-lech"].hidden;
        process.stdout.write(JSON.stringify(ra));
      }})();
    """
    ra = _chay(kich_ban, goi_erp=True, tu_in=True)
    assert ra["nem"] is True and ra["ma"] == 503 and ra["ma_loi"] == MA_LOI, "nơi gọi vẫn phải nhận lỗi để dừng"
    assert ra["goi_lech"] is True and ra["an"] is False
    assert "Tải lại" in ra["cau"] and "kho của hệ thống" in ra["chu"]
    assert ra["goi_lech_khac"] is False and ra["an_khac"] is True
    assert ra["cau_khac"] == "ERPNext không phản hồi"


def test_vong_lam_moi_khong_bao_mat_ket_noi_khi_that_ra_la_lech_goi():
    """503 của chốt chế độ mà hiện "Không nối được máy chủ" mỗi 6 giây là báo
    SAI nguyên nhân — máy chủ vẫn sống, tab mới là thứ sai."""
    ma = _bo_chu_thich(_doc(DASH / "src" / "nen" / "10-vong-lam-moi.js"))
    i = ma.index("async function refresh()")
    than = ma[i:ma.index("\n}", i)]
    bat = than[than.rindex("} catch (e) {"):]
    assert "if (e && e.goi_lech) return;" in bat
    assert bat.index("e.goi_lech") < bat.index("Không nối được máy chủ")

"""
URL webhook vận chuyển đầy đủ (kèm token) chỉ HIỆN MỘT LẦN trên dashboard.

Nhánh KN-05.2 từng vẽ nút «Sao chép URL» gọi
`POST /api/ket-noi/van-chuyen/webhook/sao-chep-url`: mỗi lần bấm, máy chủ đọc
token bảo mật từ kho ra và trả nguyên văn. Một phiên quản trị bị chiếm là kẻ
ấy lấy được token, rồi giả webhook của hãng — đánh dấu đơn "hoàn về", cộng
hàng vào kho — không để lại dấu nào khác một dòng "sao chép URL".

Máy chủ đã gỡ route ấy; token chỉ đi ra trong đúng câu trả lời của lượt
«Sinh token mới» (`url_day_du_mot_lan`). Phía máy chủ có
`tests/integration/commerce/test_ket_noi_tich_hop.py` canh. Tệp này canh NỬA
GIAO DIỆN, vì giao diện có hai cách âm thầm làm hỏng luật ấy:

  - còn gọi route cũ → nút chết (404) đúng lúc người ta cần URL nhất;
  - cất URL một-lần vào bộ nhớ trình duyệt hay biến sống lâu cho "tiện" →
    token nằm lại trên máy dùng chung, đúng thứ luật hiện-một-lần muốn tránh.

Chạy THẬT bộ nghe sự kiện của thẻ trong Node với DOM giả tối thiểu — đọc mã
như văn bản thì đổi tên biến là qua mặt được.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tests.node_tam import chay_node  # noqa: E402

GOI = ("app.js", "app-erpnext.js")
NGUON = ROOT / "dashboard" / "src" / "ket-noi" / "22-ket-noi-tich-hop.js"
TOKEN = "TOKENmotlanKHONGduocLUU0123456789abcdefXYZ"


def _doc(ten: str) -> str:
    return (ROOT / "dashboard" / ten).read_text(encoding="utf-8")


def _ham(js: str, ten: str) -> str:
    m = re.search(r"(?m)^(?:async )?function " + re.escape(ten) + r"\(.*?\n\}\n", js, re.S)
    assert m, f"không thấy hàm {ten}()"
    return m.group(0)


def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("không có node trên PATH")
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


# DOM giả: đủ cho đúng những gì bộ nghe của thẻ chạm tới. Mọi chỗ ghi ra ngoài
# thẻ (bộ nhớ trình duyệt, cookie, `state`, `window`) đều được ghi sổ để soi.
_SAN = r"""
const TOKEN = %(token)s;
const so = { api: [], toast: [], hoi: [], chen: [], nap: 0, kho: [], chep: [], thuTu: [], go: 0 };
const _khoGia = (ten) => new Proxy({}, {
  get: (_t, k) => (k === "setItem" ? (a, b) => so.kho.push([ten, String(a), String(b)])
    : (k === "getItem" ? () => null : undefined)),
  set: (_t, k, v) => { so.kho.push([ten, String(k), String(v)]); return true; },
});
const localStorage = _khoGia("localStorage");
const sessionStorage = _khoGia("sessionStorage");
const state = {};
const window = globalThis;
const document = { set cookie(v) { so.kho.push(["cookie", "", String(v)]); }, querySelector: () => null,
  getElementById: () => null };
const CSS = { escape: (s) => String(s) };
let chanClipboard = false;
/* Node >= 21 có sẵn `navigator` chỉ-đọc trên globalThis: gán thẳng là im lặng
 * không ăn, và nhánh sao chép sẽ chạy vào đối tượng thật không có clipboard. */
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: {
  writeText: async (v) => { if (chanClipboard) throw new Error("NotAllowedError"); so.chep.push(v); } } } });
const $$ = () => [];
const $ = () => null;
function toast(m, loi = false) { so.toast.push([String(m), Boolean(loi)]); }
let traLoiHoi = true;
async function hoiHop(o) { so.hoi.push(o); return traLoiHoi; }
let traLoiApi = () => ({ ok: true });
async function api(duong, o = {}) {
  so.api.push([o.method || "GET", duong, o.body ? JSON.parse(o.body) : null]);
  so.thuTu.push("api");
  return traLoiApi(duong, o);
}
function phanTu(dataset, them = {}) {
  const el = {
    dataset, disabled: false, value: "", defaultValue: "", daFocus: 0, daSelect: 0,
    focus() { this.daFocus += 1; }, select() { this.daSelect += 1; }, scrollIntoView() {},
    hasAttribute: () => false,
    closest(sel) { return sel === "button" ? this : (this._closest && this._closest[sel]) || null; },
  };
  return Object.assign(el, them);
}
const oDiaChi = phanTu({ knttWhBase: "ghn" });
const thanThe = { insertAdjacentHTML(vt, html) { so.chen.push(["than-the", vt, html]); so.thuTu.push("chen"); } };
let oMotLan = null;
const bang = () => ({
  '[data-kntt-wh-base="ghn"]': oDiaChi,
  '[data-kntt-wh-acc="ghn"] .kntt-wh-than': thanThe,
  '[data-kntt-wh-mot-lan-url="ghn"]': oMotLan,
});
let nghe = null;
const goc = {
  addEventListener(loai, fn) { if (loai === "click") nghe = fn; },
  contains: () => true,
  querySelector(sel) { const b = bang(); return sel in b ? b[sel] : null; },
  insertAdjacentHTML(vt, html) { so.chen.push(["goc", vt, html]); so.thuTu.push("chen"); },
};
/* `napLai` thật gán lại innerHTML của khu vực: mọi thứ đã chèn trước đó MẤT. */
async function napLai() { so.nap += 1; so.thuTu.push("nap"); so.chen.length = 0; oMotLan = null; }
const bam = (dataset, them) => nghe({ target: phanTu(dataset, them) });
const ketQua = (them = {}) => console.log(JSON.stringify(Object.assign({}, so, {
  state, bien: [knttDvMo, knttNtMo, knttWhMo],
  /* Thuộc tính lạ trên globalThis: chỗ một "bộ nhớ đệm cho tiện" sẽ hiện ra. */
  toanCuc: Object.keys(globalThis).filter((k) => typeof globalThis[k] === "string" && globalThis[k].includes(TOKEN)),
}, them)));
"""


def _ma(js: str, kich_ban: str) -> str:
    return (
        _SAN % {"token": json.dumps(TOKEN)}
        + "let knttDvMo = null;\nlet knttNtMo = null;\nlet knttWhMo = null;\n"
        + _ham(js, "esc") + _ham(js, "knttKhoiUrlMotLan") + _ham(js, "knttGanSuKien")
        + "knttGanSuKien(goc, napLai, 'tich_hop');\n"
        + "(async () => {\n" + kich_ban + "\n})();\n"
    )


_TRA_URL = """
  traLoiApi = () => ({ ok: true, url_day_du_mot_lan: {
    ghtk: "https://cskh.vi-du.vn/webhook/shipping/ghtk?token=" + TOKEN,
    ghn: "https://cskh.vi-du.vn/webhook/shipping/ghn?token=" + TOKEN } });
"""


@pytest.mark.parametrize("goi", GOI)
def test_goi_khong_con_goi_duong_doc_lai_url_va_khong_con_co_cu(goi):
    js = _doc(goi)
    assert "sao-chep-url" not in js, "route đọc lại token đã gỡ ở máy chủ — gọi nó là nút chết 404"
    assert "co_the_sao_chep_url" not in js, "cờ này máy chủ không còn trả; dựa vào nó là nút tắt vĩnh viễn"
    assert "data-kntt-wh-chep" not in js and "knttWhChep" not in js
    # Câu toast cũ bảo người dùng bấm một nút không còn tồn tại. (Chú thích trong
    # nguồn vẫn nhắc tên nút cũ để giải thích vì sao gỡ — nên chỉ soi câu chỉ dẫn.)
    assert "Bấm «Sao chép URL»" not in js and ">Sao chép URL</button>" not in js
    # Và cái thay thế phải có mặt — gỡ sạch mà không có gì thay thì người dùng
    # sinh token xong không bao giờ thấy URL, xanh ở trên là xanh vô nghĩa.
    assert "url_day_du_mot_lan" in js and "knttKhoiUrlMotLan" in js


def test_nguon_khong_dung_bo_nho_trinh_duyet_va_chi_doc_url_mot_lan_o_mot_cho():
    nguon = NGUON.read_text(encoding="utf-8")
    for cam in ("localStorage", "sessionStorage", "indexedDB", "document.cookie"):
        assert cam not in nguon, f"{NGUON.name} dùng {cam} — URL một-lần không được có đường tới đó"
    # Bỏ chú thích khối rồi đếm: mỗi chỗ ĐỌC khoá này là một chỗ token có thể rò.
    ma = re.sub(r"/\*.*?\*/", "", nguon, flags=re.S)
    assert ma.count("url_day_du_mot_lan") == 1
    khac = [
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "dashboard" / "src").rglob("*.js")
        if p != NGUON and "url_day_du_mot_lan" in p.read_text(encoding="utf-8")
    ]
    assert khac == [], f"tệp khác cũng đọc URL một-lần: {khac}"


@pytest.mark.parametrize("goi", GOI)
def test_sinh_token_hien_url_mot_lan_trong_the_va_khong_cat_di_dau(goi):
    kq = _node(_ma(_doc(goi), _TRA_URL + """
  oDiaChi.value = oDiaChi.defaultValue = "https://cskh.vi-du.vn";
  await bam({ knttWhSinh: "ghn" });
  const html = so.chen.map((c) => c[2]).join("");
  ketQua({ html, chenLuc: so.chen.map((c) => [c[0], c[1]]) });
""")).copy()
    assert kq["api"] == [["PUT", "/ket-noi/van-chuyen/webhook", {"sinh_moi": True}]], (
        "đúng MỘT lời gọi: không gửi lại địa chỉ chưa đổi, không gọi thêm đường nào để lấy URL")
    assert len(kq["hoi"]) == 1 and kq["hoi"][0]["nguy_hiem"] is True
    # Chèn SAU khi dựng lại — chèn trước thì `napLai` xoá mất ngay và người dùng không thấy gì.
    assert kq["thuTu"] == ["api", "nap", "chen"]
    assert kq["chenLuc"] == [["than-the", "afterbegin"]]
    html = kq["html"]
    ghn = f"https://cskh.vi-du.vn/webhook/shipping/ghn?token={TOKEN}"
    ghtk = f"https://cskh.vi-du.vn/webhook/shipping/ghtk?token={TOKEN}"
    assert f'value="{ghn}"' in html and f'value="{ghtk}"' in html
    assert html.index(ghn) < html.index(ghtk), "hãng đang mở phải đứng đầu"
    assert html.count("readonly") == 2 and html.count("data-kntt-wh-mot-lan-chep=") == 2
    assert "chỉ hiện lần này" in html and "Sinh token mới" in html and "đăng ký lại với hãng" in html
    # Token chỉ được nằm trong ô chỉ-đọc: không ở thuộc tính data-*, không ở toast.
    assert html.count(TOKEN) == 2
    assert not re.search(r'data-[a-z-]+="[^"]*' + re.escape(TOKEN), html)
    assert all(TOKEN not in t for t, _ in kq["toast"])
    assert [loi for _, loi in kq["toast"]] == [False]
    # Và không cất đi đâu ngoài DOM của thẻ.
    assert kq["kho"] == [], f"ghi vào bộ nhớ trình duyệt: {[k[:2] for k in kq['kho']]}"
    assert TOKEN not in json.dumps(kq["state"]) and TOKEN not in json.dumps(kq["bien"])
    assert kq["toanCuc"] == []
    assert kq["bien"][2] == "ghn", "ngăn webhook của hãng vừa sinh phải còn mở sau khi dựng lại"


@pytest.mark.parametrize("goi", GOI)
def test_dung_lai_danh_sach_la_url_mat_va_khong_co_gi_ve_lai(goi):
    """Sau lượt sinh, mọi thao tác dựng lại (Tải lại, Lưu, Kiểm tra) không được vẽ lại URL."""
    kq = _node(_ma(_doc(goi), _TRA_URL + """
  oDiaChi.value = oDiaChi.defaultValue = "https://cskh.vi-du.vn";
  await bam({ knttWhSinh: "ghn" });
  const truoc = so.chen.length;
  traLoiApi = () => ({ ok: true });
  await bam({ knttTaiLai: "1" });
  ketQua({ truoc, sau: so.chen.length, goiSau: so.api.slice(1) });
"""))
    assert kq["truoc"] == 1 and kq["sau"] == 0
    assert kq["nap"] == 2
    assert kq["goiSau"] == [], "Tải lại đi qua napLai (đã thay bằng bản giả) — bộ nghe không được tự gọi đường nào lấy URL"


@pytest.mark.parametrize("goi", GOI)
def test_nut_sao_chep_lay_tu_o_dang_hien_khong_goi_may_chu(goi):
    kq = _node(_ma(_doc(goi), """
  oMotLan = phanTu({ knttWhMotLanUrl: "ghn" }, { value: "https://cskh.vi-du.vn/webhook/shipping/ghn?token=" + TOKEN });
  await bam({ knttWhMotLanChep: "ghn" });
  const lan1 = { chep: so.chep.slice(), toast: so.toast.slice() };
  chanClipboard = true; so.toast.length = 0;
  await bam({ knttWhMotLanChep: "ghn" });
  const hop = { remove() { so.go += 1; } };
  await bam({ knttWhMotLanAn: "ghn" }, { _closest: { "[data-kntt-wh-mot-lan]": hop } });
  ketQua({ lan1, boiDen: [oMotLan.daFocus, oMotLan.daSelect] });
"""))
    assert kq["api"] == [], "sao chép KHÔNG được gọi máy chủ — không có đường nào đọc lại token"
    assert kq["lan1"]["chep"] == [f"https://cskh.vi-du.vn/webhook/shipping/ghn?token={TOKEN}"]
    assert kq["lan1"]["toast"][0][1] is False and TOKEN not in kq["lan1"]["toast"][0][0]
    # Trình duyệt chặn clipboard: phải nói ra và bôi sẵn, không im lặng coi như đã chép.
    assert kq["toast"][0][1] is True and "Ctrl+C" in kq["toast"][0][0]
    assert kq["boiDen"] == [1, 1]
    assert kq["go"] == 1, "nút «ẩn URL» phải gỡ khối khỏi DOM"
    assert kq["kho"] == [] and kq["nap"] == 0


@pytest.mark.parametrize("goi", GOI)
def test_thieu_dia_chi_cong_khai_bao_ro_va_khong_sinh_gi(goi):
    """Hai ngả tới 422: ô địa chỉ trống (chặn từ đầu) và máy chủ từ chối (địa chỉ sai dạng)."""
    kq = _node(_ma(_doc(goi), """
  // (a) Ô địa chỉ trống: không hỏi xác nhận, không gọi máy chủ.
  await bam({ knttWhSinh: "ghn" });
  const a = { api: so.api.slice(), hoi: so.hoi.length, toast: so.toast.slice(), focus: oDiaChi.daFocus };
  // (b) Có gõ địa chỉ mới nhưng máy chủ trả 422.
  so.toast.length = 0;
  oDiaChi.defaultValue = ""; oDiaChi.value = " http://khong-https.vi-du.vn ";
  traLoiApi = () => { const e = new Error("Địa chỉ công khai phải là HTTPS"); e.ma = 422; throw e; };
  await bam({ knttWhSinh: "ghn" });
  const b = { api: so.api.slice(), toast: so.toast.slice(), nap: so.nap, chen: so.chen.length };
  // (c) Lỗi KHÁC 422 không được nuốt thành câu "thiếu địa chỉ".
  so.toast.length = 0;
  traLoiApi = () => { const e = new Error("Máy chủ chưa bật mã hóa bí mật"); e.ma = 503; throw e; };
  await bam({ knttWhSinh: "ghn" });
  ketQua({ a, b, c: so.toast.slice() });
"""))
    a, b = kq["a"], kq["b"]
    assert a["api"] == [] and a["hoi"] == 0 and a["focus"] == 1
    assert len(a["toast"]) == 1 and a["toast"][0][1] is True
    assert "địa chỉ máy chủ công khai" in a["toast"][0][0] and "Chưa sinh token" in a["toast"][0][0]
    # Địa chỉ vừa gõ đi KÈM lượt sinh (đã cắt khoảng trắng) — không thì máy chủ ghép URL từ địa chỉ cũ.
    assert b["api"] == [["PUT", "/ket-noi/van-chuyen/webhook",
                         {"sinh_moi": True, "public_base_url": "http://khong-https.vi-du.vn"}]]
    assert b["nap"] == 0 and b["chen"] == 0, "422 = chưa đổi gì: không dựng lại, không vẽ khối URL"
    assert len(b["toast"]) == 1 and b["toast"][0][1] is True
    assert "Chưa sinh token" in b["toast"][0][0] and "Địa chỉ công khai phải là HTTPS" in b["toast"][0][0]
    assert kq["c"] == [["Máy chủ chưa bật mã hóa bí mật", True]]
    assert kq["kho"] == []


@pytest.mark.parametrize("goi", GOI)
def test_khong_xac_nhan_thi_khong_goi_va_may_chu_khong_tra_url_thi_noi_ra(goi):
    kq = _node(_ma(_doc(goi), """
  oDiaChi.value = oDiaChi.defaultValue = "https://cskh.vi-du.vn";
  traLoiHoi = false;
  await bam({ knttWhSinh: "ghn" });
  const huy = so.api.length;
  traLoiHoi = true;                       // máy chủ trả 200 nhưng thiếu url_day_du_mot_lan
  await bam({ knttWhSinh: "ghn" });
  ketQua({ huy });
"""))
    assert kq["huy"] == 0, "bấm Huỷ ở hộp xác nhận mà vẫn sinh là thay token đang chạy ngoài ý muốn"
    assert len(kq["api"]) == 1 and kq["chen"] == []
    # Token ĐÃ đổi mà không có URL: im lặng là webhook của hãng 401 mãi không ai hiểu vì sao.
    assert kq["toast"] == [[kq["toast"][0][0], True]] and "Sinh token mới" in kq["toast"][0][0]

"""
Giao diện tab gộp «Tin nhắn & Mẫu trả lời» (BA-AI-06) và khung gợi ý "/" trong ô nhắn tin.

Canh hai bất biến:
  · Tab gộp «Tin nhắn & Mẫu trả lời» (`cc-tin-tu-dong`) hiển thị đồng bộ trên cả hai
    biến thể Dashboard, có đủ hai khu vực độc lập quyền, giữ kênh Telegram, và đã gỡ
    hoàn toàn Quy tắc tự động (`cc-tu-dong`, `#qtForm`, `15-tu-dong.js`, `21a-nhan-loc.js`).
  · Khung "/" + mã tắt trong ô nhắn tin THẬT SỰ chạy — chạy đoạn JS thật bằng node
    với DOM giả tối thiểu, không chỉ dò chữ trong mã.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
HTML_ERP = (ROOT / "dashboard" / "index-erpnext.html").read_text(encoding="utf-8")
JS_TTD = (ROOT / "dashboard" / "src" / "cai-dat/15b-tin-tu-dong.js").read_text(encoding="utf-8")
JS_CSKH = (ROOT / "dashboard" / "src" / "hoi-thoai/14-cskh.js").read_text(encoding="utf-8")


def test_tab_gop_tin_nhan_va_mau_tra_loi_khong_con_quy_tac_tu_dong():
    for ten, html in (("index.html", HTML), ("index-erpnext.html", HTML_ERP)):
        assert 'data-tab="cc-tin-tu-dong"' in html, ten
        assert "Tin nhắn &amp; Mẫu trả lời" in html, ten
        assert 'id="cc-tin-tu-dong" data-gan="cc-tin-tu-dong"' in html, ten
        for cu in ('data-tab="cc-tu-dong"', 'id="cc-tu-dong"', 'id="qtForm"', 'id="qtDs"',
                   'id="qtNgan"', 'id="mauNhanhForm"'):
            assert cu not in html, (ten, cu)
    assert not (ROOT / "dashboard" / "src" / "cai-dat/15-tu-dong.js").exists()
    assert not (ROOT / "dashboard" / "src" / "cai-dat/21a-nhan-loc.js").exists()


def test_modal_tin_tu_dong_du_truong_va_khong_con_tra_loi_thay_ai():
    for truong in ('name="ten"', 'name="loai"', 'name="noi_dung"', 'name="tu_khoa"',
                   'name="so_phut"', 'name="doi_tuong"', 'name="tan_suat"', 'name="kenh"',
                   'name="khung_gio"', 'name="gio_bat_dau"', 'name="gio_ket_thuc"',
                   'name="ngay_trong_tuan"', 'name="bat"'):
        assert truong in JS_TTD, truong
    for bo in ("tra_loi_thay_ai", "ai_nhuong", "data-ttd-len", "data-ttd-xuong", "bang_nhuong"):
        assert bo not in JS_TTD, bo
    # Giữ kênh Telegram mới trên main.
    assert 'telegram: "Telegram"' in JS_TTD and '"telegram"' in JS_TTD
    # Hai khu vực có nút thêm ngang hàng tiêu đề và kiểm quyền độc lập.
    assert "data-ttd-tao" in JS_TTD and "data-mau-tao" in JS_TTD
    assert "data-ttd-mo-nhat-ky" in JS_TTD
    assert "_ttdDocTin()" in JS_TTD and "_ttdDocMau()" in JS_TTD
    assert "mauNhanhKhuVuc" in JS_TTD and "mauNhanhModal" in JS_TTD


_NODE_TEST = r"""
const elems = {};
function mkEl(tag) {
  return { tag, id: "", hidden: false, innerHTML: "", style: {}, attrs: {}, listeners: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(t, f) { (this.listeners[t] ||= []).push(f); } };
}
globalThis.window = { innerHeight: 800, innerWidth: 1200 };
globalThis.Event = class { constructor(t) { this.type = t; } };
const o = { value: "", listeners: {},
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
  getBoundingClientRect() { return { left: 0, top: 500, width: 400 }; },
  focus() { document.activeElement = o; }, setSelectionRange() {},
  dispatchEvent(ev) { for (const f of this.listeners[ev.type] || []) f(ev); } };
globalThis.document = { activeElement: null, createElement: mkEl, addEventListener() {},
  body: { kids: [], appendChild(e) { this.kids.push(e); if (e.id) elems["#" + e.id] = e; },
          contains(e) { return e === o || this.kids.includes(e); } } };
globalThis.$ = (s) => elems[s] || null;
globalThis.esc = (s) => String(s);
const goiApi = [];
globalThis.api = async (url) => { goiApi.push(url); return { mau: [
  { ma_tat: "ship", noi_dung: "Dạ phí ship 30.000đ ạ." },
  { ma_tat: "shop", noi_dung: "Dạ shop mở cửa 8h ạ." }] }; };
const cho = (ms) => new Promise((r) => setTimeout(r, ms));
function kiem(dk, loi) { if (!dk) { console.log("HONG: " + loi); process.exit(1); } }
//MA_THAT//
(async () => {
  ganMauNhanh(o);
  o.value = "/sh"; o.dispatchEvent(new Event("input"));
  await cho(300);
  const k = $("#mau-nhanh");
  kiem(k && !k.hidden, "gõ /sh mà khung mẫu không mở");
  kiem(goiApi[0] === "/tra-loi-nhanh?q=sh", "không tìm mẫu theo mã đã gõ: " + goiApi[0]);
  kiem(k.innerHTML.includes("/ship") && k.innerHTML.includes("/shop"), "khung thiếu mẫu");
  let chan = false;
  const phim = (key) => ({ key, isComposing: false, keyCode: 0, preventDefault() {},
                           stopImmediatePropagation() { chan = true; } });
  for (const f of o.listeners.keydown) f(phim("ArrowDown"));
  for (const f of o.listeners.keydown) f(phim("Enter"));
  kiem(o.value === "Dạ shop mở cửa 8h ạ.", "Enter không chèn mẫu đang chọn: " + o.value);
  kiem(chan, "Enter chọn mẫu lọt xuống thành nút Gửi");
  kiem(k.hidden, "chèn xong khung không đóng");
  o.value = "chị ơi /sh"; o.dispatchEvent(new Event("input"));
  await cho(300);
  kiem(goiApi.length === 1, "'/' giữa câu cũng mở khung mẫu");
  console.log("OK");
})();
"""


def test_go_gach_cheo_chen_mau_tra_loi_nhanh(tmp_path):
    """
    Nhân viên gõ "/" + mã tắt trong ô nhắn tin → khung gợi ý mẫu, ↓ chọn,
    Enter chèn (không gửi). Chạy ĐÚNG đoạn mã trong 14-cskh.js.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("máy không có node — phần kiểm tĩnh ở test_o_nhan_tin_gan_khung_mau vẫn chạy")
    ma = JS_CSKH[:JS_CSKH.index("/* ---------------- Nhãn, ghi chú")]
    tep = tmp_path / "go_gach_cheo.js"
    tep.write_text(_NODE_TEST.replace("//MA_THAT//", ma), encoding="utf-8")
    kq = subprocess.run([node, str(tep)], capture_output=True, text=True, encoding="utf-8",
                        timeout=60)
    assert kq.returncode == 0 and kq.stdout.strip().endswith("OK"), kq.stdout + kq.stderr


def test_o_nhan_tin_gan_khung_mau():
    """Khung chỉ chạy được khi ô nhắn tin của hội thoại GỌI `ganMauNhanh`."""
    src = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    assert "ganMauNhanh(o_moi)" in src
    # Gắn TRƯỚC trình Enter-gửi: trình nghe gắn trước chạy trước, và nó chặn
    # (stopImmediatePropagation) để Enter chọn mẫu không thành Gửi.
    assert src.index("ganMauNhanh(o_moi)") < src.index('o_moi.addEventListener("keydown"')

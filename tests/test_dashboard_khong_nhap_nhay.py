"""Vòng làm mới 6 giây không được làm panel nhấp nháy, và không được đốt ERP.

HAI LỖI ĐƯỢC CANH Ở ĐÂY
-----------------------
1. **Nhấp nháy.** `refresh()` chạy mỗi 6 giây và gọi lại `loadHeThong()`.
   Hàm đó ghi `box.innerHTML = 'Đang hỏi từng dịch vụ…'` NGAY ĐẦU, tức là
   xoá trắng panel, rồi mới đi dò 5 dịch vụ. Người xem thấy nội dung biến
   mất rồi hiện lại, sáu giây một lần.

   Ô chờ chỉ có ý nghĩa khi NGƯỜI vừa bấm nút. Làm mới ngầm phải vẽ đè, im
   lặng.

2. **Đốt hạn mức ERP.** `loadKho()` cũng nằm trong vòng 6 giây, và nó gọi
   `loadErpCauHinh()` → `GET /erp/suc-khoe` → chạm vào ERP thật. Mở tab Kho
   rồi đi ăn trưa là 600 lượt gọi ERP mỗi giờ cho một dòng chữ gần như
   không đổi.

VÌ SAO TEST BẰNG CÁCH ĐỌC MÃ
----------------------------
Bộ test của dự án là pytest, và dựng cả trình duyệt để đếm số lần vẽ lại là
chi phí lớn hơn thứ nó canh. Đọc mã bắt được đúng hai khuôn đã gây lỗi:
gán ô chờ vô điều kiện, và gọi ERP không có phanh.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "dashboard" / "app.js"


def _ma() -> str:
    return APP_JS.read_text(encoding="utf-8")


def _than_ham(ten: str) -> str:
    """Thân của một `async function` cho tới hàm kế tiếp."""
    ma = _ma()
    i = ma.index(f"async function {ten}(")
    j = ma.find("\nasync function ", i + 1)
    k = ma.find("\nfunction ", i + 1)
    het = min(x for x in (j, k, len(ma)) if x > 0)
    return ma[i:het]


# --- 1. Không nhấp nháy ----------------------------------------------

def test_loadHeThong_khong_xoa_trang_panel_vo_dieu_kien():
    than = _than_ham("loadHeThong")
    assert "Đang hỏi từng dịch vụ" in than, "mất ô chờ — có thể vừa sửa nhầm"

    # Ô chờ phải nằm TRONG một khối điều kiện. Điều kiện thường ở dòng
    # TRƯỚC, nên soi mỗi dòng gán là soi sai chỗ — bản đầu của test này mắc
    # đúng lỗi đó và đỏ khi mã đã đúng.
    dong = than.splitlines()
    i = next(k for k, d in enumerate(dong) if "Đang hỏi từng dịch vụ" in d)
    truoc = " ".join(d.strip() for d in dong[max(0, i - 2):i + 1])
    assert "if (" in truoc, (
        "Ô chờ đang được gán vô điều kiện. Vòng làm mới 6 giây sẽ xoá trắng "
        "panel rồi vẽ lại — đó chính là nhấp nháy.\n"
        f"Ngữ cảnh: {truoc}"
    )


def test_loadHeThong_nhan_co_bao_dang_cho():
    # Người bấm nút thì thấy ô chờ (họ vừa yêu cầu, cần phản hồi ngay).
    # Vòng nền thì không.
    than = _than_ham("loadHeThong")
    assert re.search(r"async function loadHeThong\(\s*\w+", than), (
        "loadHeThong phải nhận cờ phân biệt 'người bấm' với 'vòng nền'"
    )


def test_nut_kiem_tra_van_hien_o_cho():
    ma = _ma()
    assert re.search(r'#hethongrun"\)\?\.addEventListener\("click",\s*\(\)\s*=>',
                     ma), (
        "Nút Kiểm tra phải gọi loadHeThong với cờ đang-chờ. Gán thẳng tên "
        "hàm thì tham số đầu là Event — dựa vào đó là dựa vào tình cờ."
    )


# --- 2. Không đốt hạn mức ERP ----------------------------------------

def test_loadErpCauHinh_co_phanh():
    than = _than_ham("loadErpCauHinh")
    assert "ERP_CAUHINH_MOI_MS" in than or "Date.now()" in than, (
        "loadErpCauHinh chạy trong vòng 6 giây và gọi thật vào ERP. Phải có "
        "phanh, nếu không mở tab Kho rồi đi ăn trưa là 600 lượt gọi mỗi giờ."
    )


def test_phanh_du_thua():
    ma = _ma()
    m = re.search(r"ERP_CAUHINH_MOI_MS\s*=\s*(\d+)", ma)
    assert m, "thiếu hằng số chu kỳ làm mới cấu hình ERP"
    assert int(m.group(1)) >= 30_000, (
        "Chu kỳ dưới 30 giây là vẫn đang đốt hạn mức ERP cho một dòng chữ "
        "gần như không đổi"
    )


def test_thu_ket_noi_van_lam_moi_ngay_lap_tuc():
    # Phanh không được làm người bấm "Thử kết nối" thấy dòng cấu hình cũ.
    ma = _ma()
    assert re.search(r"loadErpCauHinh\(\s*true\s*\)", ma), (
        "Sau khi Thử kết nối phải làm mới NGAY, bỏ qua phanh"
    )


# --- Cú pháp vẫn hợp lệ sau khi sửa ----------------------------------

def test_app_js_khong_hong_cu_phap():
    # Phép kiểm rẻ nhất bắt được lỗi đắt nhất: sửa JS làm hỏng cả dashboard
    # thì pytest không thấy gì, và người dùng nhận một trang trắng.
    ma = _ma()
    assert ma.count("{") == ma.count("}"), "ngoặc nhọn lệch"
    assert ma.count("(") == ma.count(")"), "ngoặc tròn lệch"


# --- Chống giật khung tin nhắn (từ test_hotfix_khong_giat_khung_tin.py) ---

def test_dong_bo_luong_tin_khong_dap_lai_dom_khi_khong_doi():
    import json
    import shutil
    import subprocess
    import pytest

    if not shutil.which("node"):
        pytest.skip("cần node để kiểm tra _dongBoLuongTin")
    ht_js = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    fn_code = ht_js[ht_js.index("function _taoNodeMuc"):ht_js.index("async function loadThread")]
    script = fn_code + r"""
    const ops = [];
    class FakeEl {
      constructor(html) {
        this.html = html;
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this._scrollTop = 0;
        this.scrollHeight = 1000;
        this.clientHeight = 400;
        this._imgs = [];
      }
      get scrollTop() { return this._scrollTop; }
      set scrollTop(v) { ops.push(['scrollTop', v]); this._scrollTop = v; }
      set innerHTML(v) { ops.push(['innerHTML', v]); this.html = v; this.children = []; }
      insertBefore(node, ref) {
        ops.push(['insertBefore', node.dataset.mucKey]);
        if (node.parentNode) {
          const idx = node.parentNode.children.indexOf(node);
          if (idx >= 0) node.parentNode.children.splice(idx, 1);
        }
        node.parentNode = this;
        const pos = ref ? this.children.indexOf(ref) : -1;
        if (pos >= 0) this.children.splice(pos, 0, node);
        else this.children.push(node);
      }
      replaceWith(node) {
        ops.push(['replaceWith', this.dataset.mucKey, node.dataset.mucKey]);
        const p = this.parentNode;
        const idx = p.children.indexOf(this);
        this.parentNode = null;
        node.parentNode = p;
        p.children[idx] = node;
      }
      remove() {
        ops.push(['remove', this.dataset.mucKey || 'placeholder']);
        if (!this.parentNode) return;
        const idx = this.parentNode.children.indexOf(this);
        if (idx >= 0) this.parentNode.children.splice(idx, 1);
        this.parentNode = null;
      }
      querySelectorAll() { return this._imgs; }
    }
    global.document = {
      createElement() {
        let raw = '';
        return {
          set innerHTML(v) { raw = v; },
          get content() { return { firstElementChild: new FakeEl(raw) }; },
        };
      },
    };

    const thread = new FakeEl('');
    const m1 = { key: 'm:1', html: '<div class="msg">Tin 1 <img src="/a.png"></div>' };
    const m2 = { key: 'm:2', html: '<div class="msg">Tin 2</div>' };

    const r1 = _dongBoLuongTin(thread, [m1, m2], { moiMo: true, dangODay: true });
    const node1Ref = thread.children[0];
    const node2Ref = thread.children[1];
    ops.length = 0;

    thread._scrollTop = 320;
    const r2 = _dongBoLuongTin(thread, [m1, m2], { moiMo: false, dangODay: false });
    const opsWhenUnchanged = [...ops];
    const scrollAfterUnchanged = thread.scrollTop;
    ops.length = 0;

    const m3 = { key: 'm:3', html: '<div class="msg">Tin 3 mới</div>' };
    const r3 = _dongBoLuongTin(thread, [m1, m2, m3], { moiMo: false, dangODay: false });
    const kept1 = thread.children[0] === node1Ref;
    const kept2 = thread.children[1] === node2Ref;
    const opsAppendReadingOld = [...ops];
    const scrollAfterAppendOld = thread.scrollTop;
    ops.length = 0;

    const m4 = { key: 'm:4', html: '<div class="msg">Tin 4 mới</div>' };
    thread.scrollHeight = 1400;
    const r4 = _dongBoLuongTin(thread, [m1, m2, m3, m4], { moiMo: false, dangODay: true });
    const scrollAfterAppendBottom = thread.scrollTop;
    ops.length = 0;

    const m2Sua = { key: 'm:2', html: '<div class="msg">Tin 2 · Đã gửi</div>' };
    const r5 = _dongBoLuongTin(thread, [m1, m2Sua, m3, m4], { moiMo: false, dangODay: false });
    const opsPatchOne = [...ops];
    const kept1AfterPatch = thread.children[0] === node1Ref;

    console.log(JSON.stringify({
      r1Len: r1.length, r2Len: r2.length, opsWhenUnchanged, scrollAfterUnchanged,
      r3Len: r3.length, kept1, kept2, opsAppendReadingOld, scrollAfterAppendOld,
      r4Len: r4.length, scrollAfterAppendBottom, r5Len: r5.length, opsPatchOne, kept1AfterPatch,
    }));
    """
    out = subprocess.check_output(["node", "-e", script], text=True, encoding="utf-8")
    kq = json.loads(out.strip().splitlines()[-1])
    assert kq["r1Len"] == 2
    assert kq["r2Len"] == 0
    assert kq["opsWhenUnchanged"] == [], "Không được chạm DOM khi dữ liệu không đổi"
    assert kq["scrollAfterUnchanged"] == 320
    assert kq["r3Len"] == 1 and kq["kept1"] and kq["kept2"]
    assert kq["opsAppendReadingOld"] == [["insertBefore", "m:3"]]
    assert kq["scrollAfterAppendOld"] == 320, "Đang đọc tin cũ không được giật scrollTop"
    assert kq["r4Len"] == 1 and kq["scrollAfterAppendBottom"] == 1400
    assert kq["r5Len"] == 1 and kq["opsPatchOne"] == [["replaceWith", "m:2", "m:2"]]
    assert kq["kept1AfterPatch"] is True


def test_load_thread_chi_cap_nhat_phan_doi_va_convlist_khong_ve_lai_mu():
    ht_js = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    assert "if (!box || box._convListHtml === html) return;" in ht_js
    assert "detailEl.dataset.convId === String(c.id)" in ht_js
    assert "if (headHtml !== detailEl.dataset.headSig)" in ht_js
    assert "if (formSig !== detailEl.dataset.formSig)" in ht_js
    assert "_dongBoLuongTin(" in ht_js

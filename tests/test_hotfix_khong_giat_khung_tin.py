"""
Kiểm thử hồi quy Hotfix — Khung tin nhắn không giật/nhấp nháy qua vòng làm mới:
  1. `_dongBoLuongTin` không chạm DOM (0 mutation, giữ nguyên node tin & <img>)
     khi danh sách tin/ghi chú/đề xuất không đổi.
  2. Khi có tin mới nối vào cuối: giữ nguyên node tin cũ (không dựng lại),
     cuộn xuống đáy nếu đang ở đáy, giữ nguyên `scrollTop` nếu đang đọc tin cũ.
  3. Khi 1 tin đổi (vd delivery_status hoặc mở ô Sửa): chỉ thay đúng node đó.
  4. `loadThread` cập nhật tiêu đề/ngăn Chi tiết/ô soạn độc lập, không đập
     lại toàn bộ `#convdetail.innerHTML` trên cùng hội thoại.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HT_JS = (ROOT / "dashboard" / "src" / "03-hoi-thoai.js").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="cần node để kiểm tra _dongBoLuongTin")
def test_dong_bo_luong_tin_khong_dap_lai_dom_khi_khong_doi():
    fn_code = HT_JS[HT_JS.index("function _taoNodeMuc"):HT_JS.index("async function loadThread")]
    script = fn_code + r"""
    // DOM giả tối giản đếm mọi thao tác DOM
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

    // 1. Lần đầu mở hội thoại -> chèn 2 tin và cuộn xuống đáy
    const r1 = _dongBoLuongTin(thread, [m1, m2], { moiMo: true, dangODay: true });
    const node1Ref = thread.children[0];
    const node2Ref = thread.children[1];
    ops.length = 0;

    // 2. Refresh 6s kế tiếp, dữ liệu KHÔNG đổi -> 0 DOM op, 0 scrollTop write!
    thread._scrollTop = 320;
    const r2 = _dongBoLuongTin(thread, [m1, m2], { moiMo: false, dangODay: false });
    const opsWhenUnchanged = [...ops];
    const scrollAfterUnchanged = thread.scrollTop;
    ops.length = 0;

    // 3. Có tin mới m3 khi đang đọc tin cũ (dangODay=false) -> giữ nguyên node1 & node2, không đổi scrollTop
    const m3 = { key: 'm:3', html: '<div class="msg">Tin 3 mới</div>' };
    const r3 = _dongBoLuongTin(thread, [m1, m2, m3], { moiMo: false, dangODay: false });
    const kept1 = thread.children[0] === node1Ref;
    const kept2 = thread.children[1] === node2Ref;
    const opsAppendReadingOld = [...ops];
    const scrollAfterAppendOld = thread.scrollTop;
    ops.length = 0;

    // 4. Có tin mới m4 khi đang ở đáy (dangODay=true) -> giữ node cũ, cuộn xuống đáy
    const m4 = { key: 'm:4', html: '<div class="msg">Tin 4 mới</div>' };
    thread.scrollHeight = 1400;
    const r4 = _dongBoLuongTin(thread, [m1, m2, m3, m4], { moiMo: false, dangODay: true });
    const scrollAfterAppendBottom = thread.scrollTop;
    ops.length = 0;

    // 5. Đổi trạng thái 1 tin (m2 đổi HTML) -> chỉ replaceWith m2, giữ nguyên m1, m3, m4
    const m2Sua = { key: 'm:2', html: '<div class="msg">Tin 2 · Đã gửi</div>' };
    const r5 = _dongBoLuongTin(thread, [m1, m2Sua, m3, m4], { moiMo: false, dangODay: false });
    const opsPatchOne = [...ops];
    const kept1AfterPatch = thread.children[0] === node1Ref;

    console.log(JSON.stringify({
      r1Len: r1.length,
      r2Len: r2.length,
      opsWhenUnchanged,
      scrollAfterUnchanged,
      r3Len: r3.length,
      kept1,
      kept2,
      opsAppendReadingOld,
      scrollAfterAppendOld,
      r4Len: r4.length,
      scrollAfterAppendBottom,
      r5Len: r5.length,
      opsPatchOne,
      kept1AfterPatch,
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
    assert "if (!box || box._convListHtml === html) return;" in HT_JS
    assert "detailEl.dataset.convId === String(c.id)" in HT_JS
    assert "if (headHtml !== detailEl.dataset.headSig)" in HT_JS
    assert "if (formSig !== detailEl.dataset.formSig)" in HT_JS
    assert "_dongBoLuongTin(" in HT_JS

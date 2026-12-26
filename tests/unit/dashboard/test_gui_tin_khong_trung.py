"""
Nhân viên bấm Gửi hai lần thì khách chỉ nhận MỘT tin.

Bản trước dashboard gửi thân chỉ có `{text}`; máy chủ tự sinh khoá chống
trùng NGẪU NHIÊN cho mỗi lời gọi, và ô soạn không khoá trong lúc chờ. Mạng
chậm, nhân viên nhấn Enter hai lần: hai POST, hai khoá khác nhau, hai tin —
khách nhận cùng một câu báo giá hai lần. Khoá chống trùng của máy chủ có sẵn
(`SendBody.idempotency_key`), chỉ là không ai gửi nó lên.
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

JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
HOI_THOAI = (ROOT / "dashboard/src/hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")


def _ham(ten: str) -> str:
    m = re.search(r"(?m)^(?:async )?function " + ten + r"\(.*?\n\}\n", JS, re.S)
    assert m, f"không thấy hàm {ten}()"
    return m.group(0)


def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("không có node trên PATH")
    r = chay_node(node, ma, capture_output=True, text=True,
                  encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


_SAN = """
const state = { toiQuyen: null, soanGhiChu: {} };
const calls = [];
let hong = false;
async function api(u, o) {
  calls.push(JSON.parse(o.body));
  await new Promise((r) => setTimeout(r, 5));
  if (hong) throw new Error("mất mạng");
  return { ok: true };
}
"""


def test_hai_lan_bam_gui_cung_mot_cau_dung_chung_mot_khoa():
    ma = _ham("khoaGuiTin") + _ham("guiTuKhungSoan") + _SAN + """
(async () => {
  // Hai lời gọi chồng nhau — đúng cảnh nhấn Enter hai lần khi mạng chậm.
  await Promise.all([
    guiTuKhungSoan("c1", "Dạ giá 245.000đ ạ", false),
    guiTuKhungSoan("c1", "Dạ giá 245.000đ ạ", false),
  ]);
  console.log(JSON.stringify(calls));
})();
"""
    goi = _node(ma)
    assert len(goi) == 2
    assert goi[0]["text"] == "Dạ giá 245.000đ ạ"
    assert goi[0]["idempotency_key"], "không gửi khoá thì máy chủ tự sinh khoá ngẫu nhiên"
    assert goi[0]["idempotency_key"] == goi[1]["idempotency_key"]


def test_gui_hong_roi_thu_lai_van_cung_khoa_gui_xong_thi_khoa_moi():
    """
    Lời gọi báo lỗi mạng KHÔNG có nghĩa là máy chủ chưa nhận. Thử lại bằng
    khoá cũ thì máy chủ nhận ra bản trùng; thử lại bằng khoá mới là hai tin.
    Còn sau khi gửi XONG, cùng một câu gõ lại là một tin mới thật sự.
    """
    ma = _ham("khoaGuiTin") + _ham("guiTuKhungSoan") + _SAN + """
(async () => {
  hong = true;
  try { await guiTuKhungSoan("c1", "ok ạ", false); } catch (e) {}
  hong = false;
  await guiTuKhungSoan("c1", "ok ạ", false);
  await guiTuKhungSoan("c1", "ok ạ", false);
  await guiTuKhungSoan("c1", "câu khác", false);
  await guiTuKhungSoan("c2", "câu khác", false);
  console.log(JSON.stringify(calls.map((c) => c.idempotency_key)));
})();
"""
    k = _node(ma)
    assert k[0] == k[1], "thử lại sau lỗi phải dùng lại khoá cũ"
    assert k[2] != k[1], "gửi xong rồi thì lần gõ sau là tin mới"
    assert len({k[1], k[2], k[3], k[4]}) == 4, "khác câu hoặc khác hội thoại thì khác khoá"
    assert all(k)


def test_ghi_chu_noi_bo_khong_doi_than_gui():
    """Đường ghi chú có hợp đồng riêng — không được dính khoá của đường gửi khách."""
    ma = _ham("khoaGuiTin") + _ham("guiTuKhungSoan") + _SAN + """
(async () => {
  await guiTuKhungSoan("c1", "khách hay bom hàng", true);
  console.log(JSON.stringify(calls));
})();
"""
    assert _node(ma) == [{"noi_dung": "khách hay bom hàng"}]


def test_o_soan_khoa_trong_luc_dang_gui():
    """
    Khoá chung chỉ cứu được phía máy chủ. Không khoá ô soạn thì nhân viên vẫn
    thấy hai dòng "Đang gửi" và không biết tin nào thật.
    """
    khoi = HOI_THOAI[HOI_THOAI.index('$("#replyform").addEventListener("submit"'):]
    khoi = khoi[:khoi.index("refresh();")]
    assert "dataset.dangGui" in khoi and "finally" in HOI_THOAI[
        HOI_THOAI.index('$("#replyform").addEventListener("submit"'):][:2000]

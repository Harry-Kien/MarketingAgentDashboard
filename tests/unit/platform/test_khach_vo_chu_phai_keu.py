"""
Khách chưa có chủ phải nhìn thấy được.

Chủ dự án chọn "khách chưa giao là của chung, không tự gán chủ". Hệ quả đã
biết trước ngay lúc chọn: phần lớn khách sẽ ở mãi trạng thái vô chủ.

Một hàng chờ không ai đếm thì không ai thấy. File này canh bộ đếm Backend
và bộ lọc Chưa phân công tại Customer 360.

BA-CV-01 (c702030) đã bỏ loadVoChu và ô tuổi khách vô chủ ở Tổng quan.
BA-KH-01 giữ nghiệp vụ phân công tại Customer 360; không khôi phục ô cũ.

Cùng khuôn với `tests/unit/omnichannel/test_tin_chet_phai_keu.py` — cùng một loại lỗi.
"""
from __future__ import annotations

from tests.nguon_api import nguon_api
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

ROUTES = nguon_api()
CONTACTS = (ROOT / 'agent/api/customers/contacts.py').read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")


def test_overview_tra_so_khach_vo_chu():
    assert '"khach_vo_chu"' in ROUTES
    assert '"lau_nhat"' in ROUTES


def test_chi_so_va_bo_loc_dung_CHUNG_mot_dinh_nghia():
    """
    Hai định nghĩa "vô chủ" lệch nhau là con số nói một đằng, danh sách hiện
    một nẻo — rồi người ta thôi tin cả hai, và thôi nhìn cả hai.

    Cả hai phải là `owner_user_id IS NULL AND status = 'active'`.
    """
    mau = "owner_user_id IS NULL AND status = 'active'"
    assert mau in ROUTES, "chỉ số trong overview dùng định nghĩa khác"
    assert mau in CONTACTS, "endpoint /khach-vo-chu dùng định nghĩa khác"


def test_khong_cat_theo_24_gio():
    """
    Khách vô chủ từ tháng trước vẫn là khách không ai phụ trách.

    Cắt theo 24 giờ là để họ tự biến mất khỏi màn hình sau một đêm — đúng
    cái đã xảy ra với tin chết trước đây.
    """
    vt = ROUTES.index("owner_user_id IS NULL AND status = 'active'")
    doan = ROUTES[max(0, vt - 400):vt + 200]
    assert "$1" not in doan.split("FROM contacts")[-1], (
        "truy vấn khách vô chủ không được nhận mốc thời gian"
    )


def test_customer_360_loc_va_dem_chua_phan_cong_ke_ca_khach_cu():
    """Chạy hàm JS thật: số đếm khớp danh sách và cập nhật sau phân công.

    Test BA-KH-01 ở test_man_khach_giu_chu_dang_go đã bảo vệ nhãn
    Chưa phân công. Ở đây bảo vệ hành vi lọc/đếm, không lặp test nhãn đó.
    """
    node = shutil.which("node")
    assert node, "Cần Node.js để kiểm thử hành vi Customer 360"
    nguon = (ROOT / "dashboard/src/khach-hang/04-khach-hang.js").read_text(encoding="utf-8")
    ham = re.search(r"async function loadContacts\(\) \{.*?\n\}", nguon, re.S)
    assert ham, "Không tìm thấy hàm nạp Customer 360"
    script = r'''
      const dom = {};
      function $(sel) {
        return dom[sel] ||= { textContent: '', innerHTML: '', scrollTop: 0,
          count: { textContent: '' }, querySelector() { return this.count; } };
      }
      const state = { view: 'khachhang', chuLoc: 'vo_chu', toiId: 'nv1',
        toiQuyen: new Set(), khachDaChon: new Set() };
      const contacts = [
        { id: 'cu', display_name: 'Khách chờ lâu', owner_user_id: null,
          first_seen: '2020-01-01T00:00:00Z', last_seen: '2020-01-01T00:00:00Z' },
        { id: 'toi', display_name: 'Khách của tôi', owner_user_id: 'nv1' },
        { id: 'khac', display_name: 'Khách người khác', owner_user_id: 'nv2' }
      ];
      async function api() { return contacts; }
      function _taiDanhMucNhanKhach() {}
      function _khachNhanDangLoc() { return []; }
      function gopDoO() {}
      function _veChipLocKhach() {}
      function veChonBar() {}
      function _kenhKhachTomTat() { return ''; }
      function esc(v) { return v; }
      function clock(v) { return v || ''; }
      function snapshot() {
        return { html: $('#contactlist').innerHTML,
          so: $('[data-chuloc="vo_chu"]').count.textContent,
          tong: $('[data-chuloc="tat_ca"]').count.textContent,
          cuaToi: $('[data-chuloc="cua_toi"]').count.textContent };
      }
    ''' + ham.group(0) + r'''
      (async () => {
        await loadContacts(); const truoc = snapshot();
        contacts[0].owner_user_id = 'nv1';
        await loadContacts(); const sau = snapshot();
        state.chuLoc = 'cua_toi'; await loadContacts(); const cuaToi = snapshot();
        console.log(JSON.stringify({ truoc, sau, cuaToi }));
      })().catch(e => { console.error(e); process.exitCode = 1; });
    '''
    r = chay_node(node, script, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    kq = json.loads(r.stdout)
    assert (kq["truoc"]["so"], kq["truoc"]["tong"], kq["truoc"]["cuaToi"]) == (" 1", " 3", " 1")
    assert 'data-contact="cu"' in kq["truoc"]["html"]
    assert 'data-contact="toi"' not in kq["truoc"]["html"]
    assert 'data-contact="khac"' not in kq["truoc"]["html"]
    assert (kq["sau"]["so"], kq["sau"]["tong"], kq["sau"]["cuaToi"]) == ("", " 3", " 2")
    assert 'data-contact=' not in kq["sau"]["html"]
    assert "Mọi khách trong phạm vi của bạn đều đã có người phụ trách." in kq["sau"]["html"]
    assert 'data-contact="cu"' in kq["cuaToi"]["html"]
    assert 'data-contact="toi"' in kq["cuaToi"]["html"]
    assert 'data-contact="khac"' not in kq["cuaToi"]["html"]


def test_co_ham_doi_ngay():
    assert "function ngayTu(" in JS

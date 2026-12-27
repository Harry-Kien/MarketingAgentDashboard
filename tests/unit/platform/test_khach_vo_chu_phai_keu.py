"""
Khách chưa có chủ phải nhìn thấy được.

Chủ dự án chọn "khách chưa giao là của chung, không tự gán chủ". Hệ quả đã
biết trước ngay lúc chọn: phần lớn khách sẽ ở mãi trạng thái vô chủ.

Một hàng chờ không ai đếm thì không ai thấy. File này canh bộ đếm Backend
và bộ lọc Chưa phân công tại Customer 360.

BA-CV-01 (c702030) đã bỏ loadVoChu và ô tuổi khách vô chủ ở Tổng quan.
BA-KH-01 giữ nghiệp vụ phân công tại Customer 360; không khôi phục ô cũ.

Phương án C ("đơn giản hóa phân công khách hàng") sau đó gỡ nốt chip lọc và
KPI "Chưa phân công" khỏi GIAO DIỆN Customer 360. Bộ đếm và bộ lọc vô chủ còn
lại ở máy chủ: `/api/khach-vo-chu`, chỉ số `khach_vo_chu` của overview, tham số
`owners=vo_chu` và KPI `chua_phan_cong` của `/api/contacts/bang`. Vì giao diện
không còn tự đếm/tự lọc, phép canh "số đếm khớp danh sách, kể cả khách cũ"
được dời về đúng chỗ ấy — xem
`test_bo_loc_va_so_dem_chua_phan_cong_o_may_chu_dung_chung_dinh_nghia`.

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


def test_bo_loc_va_so_dem_chua_phan_cong_o_may_chu_dung_chung_dinh_nghia():
    """
    Trước Phương án C, test JS bên dưới chạy `loadContacts` với ba khách (vô
    chủ từ 2020, của tôi, của người khác) và canh: lọc "vô chủ" chỉ ra khách vô
    chủ KỂ CẢ khách cũ, số trên chip khớp danh sách, lọc "của tôi" ra đúng khách
    của tôi. Trình duyệt nay không lọc/đếm nữa — `/api/contacts/bang` làm việc
    ấy — nên canh ở hàm dựng mệnh đề của máy chủ.

    Phần bộ lọc chạy hàm thật: mệnh đề lọc vô chủ phải đúng là
    `owner_user_id IS NULL`, không kèm tham số nào (không mốc thời gian để
    khách cũ tự rơi khỏi danh sách). Phần số đếm soi câu truy vấn KPI: phải
    đếm `chua_phan_cong` bằng CHÍNH biểu thức ấy. Hành vi trên CSDL thật (số
    đếm theo phạm vi kênh, lọc kết hợp) do
    `tests/integration/customers/test_wp_cm_04_phase1_customer_360.py` canh.
    """
    import inspect
    import uuid

    from agent.customers import khach_hang_360 as kh

    def loc(**kw) -> tuple[list[str], list]:
        menh_de: list[str] = []
        tham_so: list = ["<user>", "<is_admin>"]  # hai tham số nền $1, $2
        mac_dinh = dict(co_loc_owner=False, gom_vo_chu=False, ds_owner_uuids=[],
                        ds_channels=[], ds_accounts=[], ds_nhan=[],
                        chi_da_kenh=False, sql_so_kenh_trong_pham_vi="0")
        kh._them_menh_de_loc_khach(menh_de, tham_so, **{**mac_dinh, **kw})
        return menh_de, tham_so[2:]

    toi = uuid.uuid4()
    # Lọc "vô chủ": một mệnh đề, KHÔNG tham số — không có chỗ cho mốc thời gian.
    co, gom, ds = kh._phan_tich_bo_loc_owners(["vo_chu"], caller_user_id=toi)
    assert loc(co_loc_owner=co, gom_vo_chu=gom, ds_owner_uuids=ds) == (
        ["(contact.owner_user_id IS NULL)"], [])
    # Lọc "của tôi": đúng id người gọi, không lẫn khách vô chủ hay của người khác.
    co, gom, ds = kh._phan_tich_bo_loc_owners(["cua_toi"], caller_user_id=toi)
    assert loc(co_loc_owner=co, gom_vo_chu=gom, ds_owner_uuids=ds) == (
        ["(contact.owner_user_id = ANY($3::uuid[]))"], [[toi]])
    # Cả hai: HOẶC trong cùng nhóm.
    co, gom, ds = kh._phan_tich_bo_loc_owners(["vo_chu", "cua_toi"], caller_user_id=toi)
    assert loc(co_loc_owner=co, gom_vo_chu=gom, ds_owner_uuids=ds) == (
        ["(contact.owner_user_id IS NULL OR contact.owner_user_id = ANY($3::uuid[]))"], [[toi]])
    # Không lọc người phụ trách thì không thêm mệnh đề nào (tổng = mọi khách thấy được).
    assert loc() == ([], [])

    # Số đếm dùng chung định nghĩa với bộ lọc — và cùng một `base_where` với
    # danh sách, nên cũng không cắt theo thời gian.
    kpi = inspect.getsource(kh._kpi_va_kenh_co)
    assert "FILTER (WHERE contact.owner_user_id IS NULL)::int AS chua_phan_cong" in kpi
    doan_dem = kpi[kpi.index("COUNT(*)::int AS tong_khach_hang"):kpi.index("*base_args")]
    assert "first_seen" not in doan_dem and "last_seen" not in doan_dem and "interval" not in doan_dem


def _cat_ham(nguon: str, ten: str) -> str:
    m = re.search(r"(?:async )?function " + ten + r"\(.*?\n\}", nguon, re.S)
    assert m, f"Không tìm thấy hàm {ten}"
    return m.group(0)


def test_customer_360_loc_va_dem_chua_phan_cong_ke_ca_khach_cu():
    """Chạy hàm JS thật: KPI và danh sách lấy từ MỘT phản hồi Backend (Phương án C).

    Customer 360 chỉ giữ 2 KPI (`Tổng khách hàng`, `Khách hàng đa kênh`),
    lọc theo kênh/nhãn gửi lên `/contacts/bang` và không tự lọc/cắt khách cũ
    theo thời gian ở trình duyệt. Định nghĩa SQL vô chủ phía Backend vẫn giữ
    ở các test bên trên để tương thích.
    """
    node = shutil.which("node")
    assert node, "Cần Node.js để kiểm thử hành vi Customer 360"
    nguon = (ROOT / "dashboard/src/khach-hang/04-khach-hang.js").read_text(encoding="utf-8")
    ham = "\n".join(_cat_ham(nguon, t) for t in ("khLucTruoc", "khVeKpi", "khCoLoc", "loadContacts"))
    script = r'''
      const dom = {};
      function $(sel) {
        return dom[sel] ||= { textContent: '', innerHTML: '', hidden: false, disabled: false };
      }
      const state = { view: 'khachhang', toiId: 'nv1', contactQuery: '',
        toiQuyen: new Set(['khach.doc']), khachDaChon: new Set() };
      const khachBang = { offset: 0, limit: 25, loc: { channels: ['zalo_oa'], nhan_ids: [] },
        kenh: [], nhan: [], pop: {}, sig: '', daTaiDm: true };
      const urls = [];
      let phanHoi = null;
      async function api(u) { urls.push(u); return JSON.parse(JSON.stringify(phanHoi)); }
      function khDamBaoLoc() {}
      function veChonBar() {}
      function coQuyen(q) { return state.toiQuyen.has(q); }
      function khCoTaoDon() { return false; }
      function chipNhan() { return ''; }
      function _chuVietTat() { return 'K'; }
      function _kenhKhachTomTat() { return ''; }
      function num(n) { return String(n); }
      function esc(v) { return String(v ?? ''); }
      function clock(v) { return v || ''; }
      const kpi = (tong, daKenh) => ({ tong_khach_hang: tong, da_kenh: daKenh });
    ''' + ham + r'''
      (async () => {
        phanHoi = { items: [{ id: 'cu', display_name: 'Khách từ 2020',
          first_seen: '2020-01-01T00:00:00Z', last_seen: '2020-01-01T00:00:00Z' }],
          total: 1, offset: 0, has_more: false, kenh_co: [], kpi: kpi(3, 1) };
        await loadContacts();
        const truoc = { url: urls.at(-1), kpi: $('#khachKpi').innerHTML, html: $('#contactlist').innerHTML };
        phanHoi = { items: [], total: 0, offset: 0, has_more: false, kenh_co: [], kpi: kpi(3, 0) };
        khachBang.sig = ''; await loadContacts();
        const sau = { kpi: $('#khachKpi').innerHTML, html: $('#contactlist').innerHTML };
        console.log(JSON.stringify({ truoc, sau }));
      })().catch(e => { console.error(e); process.exitCode = 1; });
    '''
    r = chay_node(node, script, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    kq = json.loads(r.stdout)
    url = kq["truoc"]["url"]
    assert url.startswith("/contacts/bang?") and "channels=zalo_oa" in url
    assert "owners=" not in url
    assert "limit=25" in url and "offset=0" in url
    # KPI hiện đúng số Backend trả (2 KPI), không còn KPI Tôi phụ trách / Chưa phân công.
    assert re.search(r"Tổng khách hàng</span>\s*<span class=\"readout__value\">3<", kq["truoc"]["kpi"])
    assert re.search(r"Khách hàng đa kênh</span>\s*<span class=\"readout__value\">1<", kq["truoc"]["kpi"])
    assert "Chưa phân công" not in kq["truoc"]["kpi"] and "Tôi phụ trách" not in kq["truoc"]["kpi"]
    # Khách từ 2020 vẫn hiện: giao diện không cắt theo thời gian.
    assert 'data-contact="cu"' in kq["truoc"]["html"]
    assert re.search(r"Khách hàng đa kênh</span>\s*<span class=\"readout__value\">0<", kq["sau"]["kpi"])
    assert "data-contact=" not in kq["sau"]["html"]
    assert "data-kh-xoa-loc" in kq["sau"]["html"], "đang lọc mà rỗng phải có lối đặt lại bộ lọc"


def test_co_ham_doi_ngay():
    assert "function ngayTu(" in JS

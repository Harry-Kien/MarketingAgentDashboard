"""
Giao diện Nhật ký (UX-18-01/02/03) và nhịp chung màn Cấu hình AI (UX-17-04).

Vẽ thật bằng Node trên chính `dashboard/src/quan-tri/27-nhat-ky.js` — đọc chuỗi mã
nguồn thì "có chữ data-nk-lk" vẫn xanh dù nút ấy hiện cho người không có
quyền.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC27 = ROOT / "dashboard" / "src" / "quan-tri/27-nhat-ky.js"
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

_NODE = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const fn = new Function(
  'state', 'esc', 'gioTin', 'clock', 'dongCT', 'api', 'toast', 'hoiHop', 'window', 'document', 'GAN_TAB',
  src + '; return { nkDong, nkVeChiTiet, nkChuoiLoc, nk };');
const m = fn({ toiQuyen: new Set(['nhat_ky.doc']) },
  (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;'),
  () => '10:30', () => '10:30', (t, c) => `<div><b>${t}</b><span>${c}</span></div>`,
  async () => ({}), () => {}, async () => null, {}, { addEventListener() {} }, {});
const ds = JSON.parse(process.argv[2]);
const locs = {};
for (const k of ['tat_ca', 'nghiep_vu', 'van_hanh', 'ky_thuat']) {
  m.nk.hien = k;
  locs[k] = m.nkChuoiLoc();
}
m.nk.hien = 'tat_ca';
console.log(JSON.stringify({
  dong: ds.map((b) => m.nkDong(b)),
  chi_tiet: m.nkVeChiTiet(ds[0]),
  loc: m.nkChuoiLoc(),
  locs,
}));
"""


def _ban_ghi(**them) -> dict:
    b = {
        "id": 7, "luc": "2026-11-25T10:30:00+07:00", "kind": "order.created",
        "hanh_dong": "Lên đơn", "muc_do": {"ma": "nghiep_vu", "nhan": "Nghiệp vụ quan trọng"},
        "nhom": {"ma": "don_hang", "nhan": "Đơn hàng"}, "gom": None,
        "tac_nhan": {"loai": "ai", "nhan": "AI", "ten": None, "id": None},
        "tai_khoan": None, "doi_tuong": None, "hoi_thoai_id": None, "ref_id": None,
        "luot_id": None, "su_kien_goc": None, "che_do_ai": None, "muc_uy_quyen": None,
        "trang_thai": {"ma": "thanh_cong", "nhan": "Thành công"},
        "ket_qua": "mã đơn: DH1", "chi_tiet": {},
        "lien_ket": [
            {"loai": "don_hang", "id": "d1", "nhan": "Đơn DH1", "mo_duoc": True},
            {"loai": "hoi_thoai", "id": "h1", "nhan": "Hội thoại h1", "mo_duoc": False},
        ],
    }
    b.update(them)
    return b


def _ve(ds: list[dict]) -> dict:
    ra = subprocess.check_output(
        ["node", "-e", _NODE, str(SRC27), json.dumps(ds, ensure_ascii=False)])
    # Đọc bytes rồi giải UTF-8: `text=True` dùng mã trang của Windows (cp1258)
    # và vỡ ở chữ "Đ".
    return json.loads(ra.decode("utf-8"))


def test_dong_noi_ai_lam_gi_voi_ai_va_chi_mo_duoc_khi_co_quyen():
    kq = _ve([_ban_ghi(), _ban_ghi(
        id=8, kind="erp.ngat_mach", hanh_dong="ERP lỗi liên tiếp — tạm ngừng gọi",
        muc_do={"ma": "ky_thuat", "nhan": "Kỹ thuật"}, lien_ket=[],
        gom={"so_lan": 12, "id_cu_nhat": 1, "tu": "2026-11-25T08:00:00+07:00",
             "den": "2026-11-25T10:30:00+07:00"})])
    dong, gop = kq["dong"]
    # Đối tượng mở được là NÚT đi tới; không mở được chỉ là chữ.
    assert 'data-nk-lk="don_hang|d1"' in dong
    assert "data-nk-lk=\"hoi_thoai|h1\"" not in dong and "Hội thoại h1" in dong
    assert "mã đơn: DH1" in dong and "25/11/2026 10:30" in dong
    # Mã kỹ thuật không lên dòng — chỉ ở phần chi tiết kỹ thuật.
    assert "order.created" not in dong and "erp.ngat_mach" not in gop.split("data-nk-tung=")[0]
    assert "order.created" in kq["chi_tiet"] and "Dữ liệu kỹ thuật" in kq["chi_tiet"]
    # Dòng gộp: số lần, khoảng giờ, và lối xem từng lần.
    assert "×12" in gop and "12 lần" in gop and "data-nk-tung" in gop
    assert "Kỹ thuật" in gop


def test_mac_dinh_tat_ca_gop_dong_lap_va_bon_che_do_doc_lap():
    kq = _ve([_ban_ghi()])
    assert "muc_do=" not in kq["loc"] and "gom=true" in kq["loc"]
    assert "muc_do=" not in kq["locs"]["tat_ca"]
    assert "muc_do=nghiep_vu" in kq["locs"]["nghiep_vu"] and "van_hanh" not in kq["locs"]["nghiep_vu"]
    assert "muc_do=van_hanh" in kq["locs"]["van_hanh"] and "nghiep_vu" not in kq["locs"]["van_hanh"]
    assert "muc_do=ky_thuat" in kq["locs"]["ky_thuat"] and "van_hanh" not in kq["locs"]["ky_thuat"]


def test_bo_loc_muc_khong_dung_lop_cua_cong_tac_ai():
    """
    `applyRuntime()` (01-nen.js) gỡ `is-on` và KHOÁ mọi `.modeswitch__opt`
    khi AI tắt — bộ lọc nhật ký mà mượn lớp ấy thì chết theo công tắc AI.
    """
    src = SRC27.read_text(encoding="utf-8")
    assert "modeswitch__opt" not in re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "nk-hien__opt" in src
    nen = (ROOT / "dashboard" / "src" / "nen/01-nen.js").read_text(encoding="utf-8")
    assert '$$(".modeswitch__opt")' in nen  # lý do của chốt trên vẫn còn


# ---------------------------------------------------------------- UX-17-04

_TAB_AI = ("ai-co-ban", "ai-tri-thuc", "ai-ky-nang", "ai-chinh-sach", "ai-phong-thu")


def test_moi_tab_cau_hinh_ai_co_mot_cau_dan_o_cung_cho():
    for tab in _TAB_AI:
        i = HTML.index(f'<section class="tabpanel" id="{tab}"')
        dau = HTML[i:i + 400]
        # Câu dẫn là con ĐẦU của tab, đứng TRƯỚC `.tab__goc` — mô-đun gắn
        # vào tab thay `.tab__goc`, không thay câu dẫn.
        assert re.search(r'role="tabpanel"[^>]*>\s*<p class="ai-tab__dan">[^<]{20,}</p>', dau), tab


def test_khoi_nha_cung_cap_nam_trong_panel_va_ky_nang_co_trang_thai_bang_chu():
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")
    assert '<section class="panel ai-ncc">' in src23
    src11 = (ROOT / "dashboard" / "src" / "ai/11-ky-nang.js").read_text(encoding="utf-8")
    than = re.search(r"function veDongKyNang\(.*?\n\}\n", src11, re.S).group(0)
    assert '"Đang bật"' in than and '"Đang tắt"' in than
    css = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")
    assert '.view[data-view="cauhinhai"] .pill' in css
    # Không còn khoảng cách viết cứng trong HTML của màn.
    i = HTML.index('<section class="view" data-view="cauhinhai">')
    j = HTML.index('<section class="view"', i + 20)
    assert 'style="margin-top' not in HTML[i:j]


# =====================================================================
#  BA-NK-01 giao diện Nhật ký hoạt động (từ test_ba_nk_01.py)
# =====================================================================

CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")


def _chay_node(kich_ban: str, du_lieu: dict | None = None) -> dict:
    script = f"""
    const fs = require('fs');
    const src = fs.readFileSync(process.argv[1], 'utf8');
    const fn = new Function(
      'state', 'esc', 'gioTin', 'clock', 'dongCT', 'api', 'toast', 'hoiHop', 'window', 'document', 'GAN_TAB',
      src + `; return {{
        nk, NK_HIEN, nkVeKhung, nkVeBangSuKien, nkDong, nkDongDeXuat,
        nkVeChiTiet, nkChuoiLoc, nkVietHoaChuoi, nkKetQuaHienThi, nkDanhSachChipLoc
      }};`
    );
    const m = fn(
      {{ toiQuyen: new Set(['nhat_ky.doc']) }},
      (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'),
      () => '10:30',
      () => '10:30',
      (t, c) => `<div class="ctt__dong"><b>${{t}}</b><span>${{c}}</span></div>`,
      async () => ({{}}),
      () => {{}},
      async () => null,
      {{ matchMedia: () => ({{ matches: false }}) }},
      {{ addEventListener() {{}} }},
      {{}}
    );
    const payload = JSON.parse(process.argv[2]);
    {kich_ban}
    """
    out = subprocess.check_output(
        ["node", "-e", script, str(SRC27), json.dumps(du_lieu or {}, ensure_ascii=False)]
    )
    return json.loads(out.decode("utf-8"))


def test_khung_nhat_ky_co_4_che_do_doc_lap_thanh_cong_cu_va_popover_day_du():
    kq = _chay_node("""
      const el = { innerHTML: '' };
      m.nk.danhMuc = {
        nhom: [{ ma: 'don_hang', nhan: 'Đơn hàng & vận chuyển' }],
        loai_tac_nhan: [{ ma: 'nhan_vien', nhan: 'Nhân viên' }],
        trang_thai: [{ ma: 'loi', nhan: 'Lỗi' }],
        nguoi: [{ id: 'u1', ten: 'Nguyễn Văn A' }],
      };
      m.nkVeKhung(el);
      const htmlMacDinh = el.innerHTML;
      const cheDo = m.NK_HIEN.map((x) => {
        m.nk.hien = x.ma;
        return { ma: x.ma, nhan: x.nhan, query: m.nkChuoiLoc() };
      });
      m.nk.hien = 'nghiep_vu';
      m.nk.loc = { q: 'DH1', loai_doi_tuong: 'don_hang', trang_thai: 'loi', hoi_thoai_id: '11111111-2222-3333-4444-555555555555' };
      m.nk.gom = false;
      const queryCoTimKiem = m.nkChuoiLoc();
      m.nkVeKhung(el);
      const htmlCoLoc = el.innerHTML;
      console.log(JSON.stringify({ htmlMacDinh, cheDo, queryCoTimKiem, htmlCoLoc, chips: m.nkDanhSachChipLoc() }));
    """)

    # 1. Hai tab chính giữ nguyên + 4 chế độ xem đúng thứ tự
    assert 'data-nk-xem="su_kien"' in kq["htmlMacDinh"]
    assert 'data-nk-xem="de_xuat"' in kq["htmlMacDinh"]
    assert [x["nhan"] for x in kq["cheDo"]] == ["Tất cả", "Nghiệp vụ", "Vận hành", "Kỹ thuật"]

    # 2. Lọc độc lập, không cộng dồn
    by_ma = {x["ma"]: x["query"] for x in kq["cheDo"]}
    assert "muc_do=" not in by_ma["tat_ca"]
    assert by_ma["nghiep_vu"] == "muc_do=nghiep_vu&gom=true"
    assert by_ma["van_hanh"] == "muc_do=van_hanh&gom=true"
    assert by_ma["ky_thuat"] == "muc_do=ky_thuat&gom=true"
    # Khi đang ở chế độ Nghiệp vụ và gõ từ khoá q, vẫn giữ nguyên lọc Nghiệp vụ (không tự nhảy sang Tất cả)
    assert "muc_do=nghiep_vu" in kq["queryCoTimKiem"]

    # 3. Thanh công cụ 1 hàng + Popover 2 cột chứa đủ tất cả trường lọc, bỏ khung nâng cao riêng
    html = kq["htmlMacDinh"]
    assert "nk-loc-nangcao" not in html
    for sel in ('data-nk-q', 'data-nk-mo-loc', 'id="nkLocPop"', 'data-nk-csv', 'data-nk-xoa-loc', 'data-nk-ap-dung'):
        assert sel in html, sel
    for field_name in (
        'name="loai_doi_tuong"',
        'name="nhom"',
        'name="loai_tac_nhan"',
        'name="nguoi_id"',
        'name="trang_thai"',
        'type="datetime-local" name="tu"',
        'type="datetime-local" name="den"',
        'name="hoi_thoai_id"',
        'name="luot_id"',
        'name="gom"',
    ):
        assert field_name in html, field_name

    # 4. Đếm số điều kiện lọc trên nút Bộ lọc và render chip tương ứng
    assert len(kq["chips"]) == 4  # loai_doi_tuong, trang_thai, hoi_thoai_id, gom=false
    assert 'data-nk-dem-loc>4<' in kq["htmlCoLoc"]
    assert 'data-nk-chips' in kq["htmlCoLoc"]


def test_bang_5_cot_dinh_dang_thoi_gian_va_viet_hoa_ma_ky_thuat_khong_doi_du_lieu_goc():
    mau = [
        {
            "id": 101,
            "luc": "2026-12-02T14:18:00+07:00",
            "kind": "channel_account.reconnected",
            "hanh_dong": "Kết nối lại tài khoản kênh",
            "muc_do": {"ma": "van_hanh", "nhan": "Vận hành"},
            "nhom": {"ma": "cau_hinh", "nhan": "Cấu hình & tài liệu"},
            "gom": None,
            "tac_nhan": {"loai": "he_thong", "nhan": "Hệ thống", "ten": None, "id": None},
            "tai_khoan": {"id": "acc1", "ten": "Hoài Bảo", "kenh": "zalo_personal", "ton_tai": True},
            "doi_tuong": "Hoài Bảo",
            "hoi_thoai_id": None,
            "ref_id": "acc1",
            "luot_id": None,
            "su_kien_goc": None,
            "che_do_ai": None,
            "muc_uy_quyen": None,
            "trang_thai": {"ma": "thanh_cong", "nhan": "Thành công"},
            "ket_qua": "kết nối lại: Thành công · trạng thái: Đang hoạt động (active) · nguồn: status_recovery",
            "chi_tiet": {"status": "active", "trigger": "status_recovery", "channel": "zalo_personal"},
            "lien_ket": [{"loai": "tai_khoan_kenh", "id": "acc1", "nhan": "Hoài Bảo", "mo_duoc": True}],
        },
        {
            "id": 102,
            "luc": "2026-12-02T12:14:00+07:00",
            "kind": "cong_viec.sua",
            "hanh_dong": "Sửa công việc",
            "muc_do": {"ma": "nghiep_vu", "nhan": "Nghiệp vụ quan trọng"},
            "nhom": {"ma": "cong_viec", "nhan": "Công việc"},
            "gom": None,
            "tac_nhan": {"loai": "nhan_vien", "nhan": "Nhân viên", "ten": "admin", "id": "u-admin"},
            "tai_khoan": None,
            "doi_tuong": "Tư vấn cho anh B",
            "hoi_thoai_id": None,
            "ref_id": "cv1",
            "luot_id": None,
            "su_kien_goc": None,
            "che_do_ai": None,
            "muc_uy_quyen": None,
            "trang_thai": {"ma": "thanh_cong", "nhan": "Thành công"},
            "ket_qua": "trạng thái: dang_lam",
            "chi_tiet": {"trang_thai": "dang_lam"},
            "lien_ket": [{"loai": "cong_viec", "id": "cv1", "nhan": "Công việc “Tư vấn cho anh B”", "mo_duoc": True}],
        },
        {
            "id": 103,
            "luc": "2026-11-30T17:37:00+07:00",
            "kind": "channel_account.created",
            "hanh_dong": "Tạo tài khoản kênh",
            "muc_do": {"ma": "nghiep_vu", "nhan": "Nghiệp vụ quan trọng"},
            "nhom": {"ma": "cau_hinh", "nhan": "Cấu hình & tài liệu"},
            "gom": None,
            "tac_nhan": {"loai": "nhan_vien", "nhan": "Nhân viên", "ten": "admin", "id": "u-admin"},
            "tai_khoan": {"id": "acc1", "ten": "Hoài Bảo", "kenh": "zalo_personal", "ton_tai": True},
            "doi_tuong": "Hoài Bảo",
            "hoi_thoai_id": None,
            "ref_id": "acc1",
            "luot_id": None,
            "su_kien_goc": None,
            "che_do_ai": None,
            "muc_uy_quyen": None,
            "trang_thai": {"ma": "thanh_cong", "nhan": "Thành công"},
            "ket_qua": "kênh: zalo_personal · trạng thái: Đang hoạt động (active)",
            "chi_tiet": {"channel": "zalo_personal", "status": "active"},
            "lien_ket": [],
        },
    ]
    kq = _chay_node("""
      const bang = m.nkVeBangSuKien(payload.items);
      const ct0 = m.nkVeChiTiet(payload.items[0]);
      const ct1 = m.nkVeChiTiet(payload.items[1]);
      console.log(JSON.stringify({ bang, ct0, ct1, gocSauRender: payload.items }));
    """, {"items": mau})

    bang = kq["bang"]
    # Đúng 5 cột chuẩn, không có card .row trong bảng sự kiện
    headers = re.findall(r"<th[^>]*>(.*?)</th>", bang)
    assert headers == ["Thời gian", "Người thực hiện", "Hành động", "Đối tượng", "Kết quả"]
    assert 'class="row ' not in bang

    # Thời gian dd/mm/yyyy HH:mm & người thực hiện hiển thị tên nhân viên khi có
    assert "02/12/2026 14:18" in bang
    assert "02/12/2026 12:14" in bang
    assert "30/11/2026 17:37" in bang
    assert ">admin<" in bang and ">Hệ thống<" in bang

    # Bấm vào tên hành động mở chi tiết (`data-nk-mo`)
    assert 'class="nk-act-btn" data-nk-mo="101">Kết nối lại tài khoản kênh</button>' in bang

    # Việt hoá mã kỹ thuật ở lớp hiển thị
    for ma_tho in ("dang_lam", "zalo_personal", "(active)", "status_recovery"):
        assert ma_tho not in bang, f"còn mã kỹ thuật thô trên bảng: {ma_tho}"
    assert "Đang làm" in bang
    assert "Zalo cá nhân" in bang
    assert "Đang hoạt động" in bang
    assert "Khôi phục trạng thái" in bang

    # Ngăn chi tiết chỉ đọc: không có nút sửa/xoá sự kiện, giữ nguyên JSON gốc trong `chi_tiet`
    assert "Chỉ đọc" in kq["ct0"]
    assert "&quot;status&quot;: &quot;active&quot;" in kq["ct0"]
    assert "&quot;trigger&quot;: &quot;status_recovery&quot;" in kq["ct0"]
    assert "&quot;trang_thai&quot;: &quot;dang_lam&quot;" in kq["ct1"]
    assert kq["gocSauRender"][1]["chi_tiet"] == {"trang_thai": "dang_lam"}


def test_css_su_dung_bien_hien_co_khong_ghi_de_token_toan_cuc():
    assert ".nk-table" in CSS and ".nk-loc-grid" in CSS
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in CSS
    # Không thêm màu hex cứng của Ant Design vào khu vực .nk-*
    nk_css = CSS[CSS.index(".nk-khung"):]
    assert "#1677ff" not in nk_css.lower() and "#1890ff" not in nk_css.lower()

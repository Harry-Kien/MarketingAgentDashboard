"""
Kiểm thử BA-NK-01 — Cải thiện giao diện Nhật ký hoạt động:
  1. Bảng dữ liệu 5 cột (Thời gian dd/mm/yyyy HH:mm, Người thực hiện, Hành động, Đối tượng, Kết quả), không dùng card .row cho Sự kiện.
  2. 4 chế độ xem độc lập (Tất cả, Nghiệp vụ, Vận hành, Kỹ thuật), không cộng dồn; Backend giữ nguyên sự cố quan trọng (`su_co`).
  3. Thanh công cụ 1 hàng (Tìm kiếm, Bộ lọc popover 2 cột chứa đủ 9 trường + gộp sự kiện lặp, Xuất CSV), bỏ khung nâng cao riêng, có đếm & chip lọc.
  4. Việt hoá mã kỹ thuật (`dang_lam`, `zalo_personal`, `active`, `status_recovery`...) tại lớp hiển thị, không đổi dữ liệu gốc trong `chi_tiet`.
  5. Ngăn chi tiết chỉ đọc (`cvx-ngan`), không cho sửa/xoá bản ghi gốc; giữ nguyên tab Đề xuất của AI & phê duyệt.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC27 = ROOT / "dashboard" / "src" / "27-nhat-ky.js"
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

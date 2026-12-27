"""
Vòng làm mới 6 giây không được xoá chữ nhân viên đang gõ, và chỉ có MỘT
chỗ đổi màn.

Hai ràng buộc khác nhau, cùng một gốc: `setInterval(refresh, 6000)` gọi lại
hàm nạp của màn đang mở, và hàm nạp thường dựng lại DOM bằng `innerHTML`.

ĐO ĐƯỢC 22.09.2026 — `loadContactDetail` dựng lại cả panel Customer 360 mỗi
6 giây, trong đó có ô ghi chú bàn giao `maxlength="5000"`. Người trực gõ dở,
sáu giây sau ô trống trơn: không lỗi, không toast, không nhật ký. Đúng loại
hỏng im lặng mà CLAUDE.md xếp nguy hiểm nhất.

Điều đáng nói là repo đã giải đúng bài này ở ba chỗ khác — ô sửa tin nhắn
(`state.suaText`), ô Sức khoẻ kênh (`state.sucKhoeKenh`), ô tick chọn khách
(`state.khachDaChon`) — và bỏ sót đúng cái panel có ô dài nhất. Nên test này
canh TOÀN BỘ các hàm chạy định kỳ, không chỉ cái vừa vá: chỗ tiếp theo sẽ
đỏ ngay lúc viết, không phải lúc khách mất bàn giao ca.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from tests.node_tam import chay_node  # noqa: E402

GOC = Path(__file__).resolve().parents[3]
APP_JS = GOC / "dashboard" / "app.js"
JS = APP_JS.read_text(encoding="utf-8")
DONG = JS.splitlines()

O_NHAP = re.compile(r"<(input|textarea|select)\b", re.I)

# Dấu hiệu hàm CÓ giữ trạng thái người dùng qua lần vẽ lại.
DAU_HIEU_GIU = (
    "_luuDangGo",
    "_traDangGo",
    "state.suaText",
    "state.sucKhoeKenh",
    "state.khachDaChon",
    "document.activeElement",
)

# Hàm dựng lại ô nhập nhưng KHÔNG cần giữ, kèm lý do. Thêm vào đây là một
# quyết định phải giải thích được, không phải chỗ để dập tắt test.
MIEN_TRU: dict[str, str] = {
    "loadQuyTac":
        "#qtDs chỉ có nút, không ô nhập; ô tích kênh dựng MỘT lần (khi còn "
        "rỗng); biểu mẫu #qtForm là HTML tĩnh, không bao giờ bị dựng lại",
}


def _bo_chu_thich(src: str) -> str:
    """
    Gỡ chú thích trước khi soi.

    ĐO ĐƯỢC ngay khi viết test này: thử phá mã bằng cách comment dòng
    `_traDangGo(oGoc, dangGo);` thì TEST VẪN XANH — chuỗi vẫn nằm đó, chỉ
    là sau dấu `//`. Một bộ đo khớp cả mã đã tắt là bộ đo xanh giả, và xanh
    giả thì không ai đi kiểm lại.
    """
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    return re.sub(r"(?m)//.*$", " ", src)


def _than_ham(ten: str) -> str | None:
    """Cắt thân một hàm khai ở cột 0 (mã này viết hàm ở cấp ngoài cùng)."""
    bien = [
        (i, m.group(1))
        for i, l in enumerate(DONG)
        if (m := re.match(r"(?:async )?function ([A-Za-z0-9_]+)\(", l))
    ]
    for k, (i, t) in enumerate(bien):
        if t == ten:
            het = bien[k + 1][0] if k + 1 < len(bien) else len(DONG)
            return _bo_chu_thich("\n".join(DONG[i:het]))
    return None


def _ham_chay_dinh_ky() -> set[str]:
    """Hàm nào bị `refresh()` gọi lại mỗi 6 giây."""
    m = re.search(r"async function refresh\(\)\s*\{(.*?)\n\}", JS, re.S)
    assert m, "không tìm thấy refresh() — bộ kiểm này bám vào nó"
    ten = set(re.findall(r"\b(load[A-Za-z0-9_]+|fill[A-Za-z0-9_]+)\(", m.group(1)))
    # loadContacts() gọi tiếp loadContactDetail() nên cái sau cũng định kỳ;
    # từ WP-CM-04 Phase 3, chỗ vẽ modal thật nằm ở _veChiTietKhach().
    ten.add("loadContactDetail")
    ten.add("_veChiTietKhach")
    return ten


def test_refresh_van_la_vong_sau_giay():
    """Neo của cả file: đổi chu kỳ thì đọc lại test này, đừng sửa số cho xanh."""
    assert re.search(r"setInterval\(refresh,\s*6000\)", JS), (
        "không còn vòng làm mới 6 giây — nếu cố ý bỏ, sửa cả tài liệu và "
        "test này; nếu vô ý, panel sẽ ngừng tự cập nhật"
    )


def _ham_phu_dung_o_nhap() -> set[str]:
    """
    Hàm phụ kiểu `oNhapApi`, `oNhapCauHinh`, `oTruongKhach`: trả chuỗi HTML
    chứa ô nhập để hàm nạp nhúng vào.

    ĐO ĐƯỢC 16.11.2026: bộ đo dưới chỉ tìm `<input` NGAY trong thân hàm nạp,
    nên `loadCaiDatApi` và `loadCauHinh` — dựng ô qua hàm phụ — lọt qua: khoá
    API đang dán bị xoá mỗi 6 giây rồi toast xanh "Đã lưu 0 khoá", mà test
    này vẫn xanh. Quy ước đặt tên `o` + chữ hoa là của chính mã này.
    """
    ra = set()
    for l in DONG:
        m = re.match(r"function (o[A-Z][A-Za-z0-9_]*)\(", l)
        if m and (than := _than_ham(m.group(1))) and O_NHAP.search(than):
            ra.add(m.group(1))
    return ra


def test_bo_do_thay_ham_phu_dung_o_nhap():
    """Đổi tên hàm phụ là bộ đo dưới mù lại — đỏ ở đây thay vì xanh giả."""
    assert {"oNhapApi", "oNhapCauHinh"} <= _ham_phu_dung_o_nhap()


def test_moi_ham_chay_dinh_ky_deu_giu_chu_dang_go():
    phu = _ham_phu_dung_o_nhap()
    hong = []
    for ten in sorted(_ham_chay_dinh_ky()):
        than = _than_ham(ten)
        if than is None or ".innerHTML" not in than:
            continue
        dung_o = O_NHAP.search(than) or any(
            re.search(r"\b" + p + r"\(", than) for p in phu if p != ten)
        if not dung_o:
            continue
        if ten in MIEN_TRU or any(d in than for d in DAU_HIEU_GIU):
            continue
        hong.append(ten)

    assert not hong, (
        "Hàm chạy lại mỗi 6 giây mà dựng lại ô nhập, không giữ chữ đang gõ: "
        + ", ".join(hong)
        + ".\nGọi _luuDangGo() trước khi gán innerHTML và _traDangGo() ngay "
        "sau, như loadContactDetail; hoặc khai vào MIEN_TRU KÈM LÝ DO."
    )


def test_panel_khach_giu_chu_dung_thu_tu():
    """
    Có gọi thôi chưa đủ — phải lưu TRƯỚC và trả SAU.
    Gọi ngược thứ tự thì vẫn xanh ở test trên mà chữ vẫn mất.

    WP-CM-04 Phase 3 tách chỗ vẽ modal sang `_veChiTietKhach`; vòng 6 giây
    đi qua `loadContactDetail` -> `_veChiTietKhach`, nên canh cả mắt xích.
    """
    nap = _than_ham("loadContactDetail")
    assert nap and "_veChiTietKhach(" in nap, "loadContactDetail phải vẽ qua _veChiTietKhach"
    than = _than_ham("_veChiTietKhach")
    assert than, "không tìm thấy _veChiTietKhach"
    luu = than.find("_luuDangGo(")
    # Phải là chỗ vẽ CHÍNH. Nhánh lỗi ở đầu hàm cũng gán innerHTML
    # ($("#contactdetail").innerHTML = "<p …lỗi…>") và bắt nhầm vào đó thì
    # test so sai thứ tự rồi đỏ oan.
    ve = than.find("oGoc.innerHTML =")
    tra = than.find("_traDangGo(")
    assert -1 not in (luu, ve, tra), (
        "thiếu một trong ba mốc lưu/vẽ/trả — chỗ vẽ chính phải gán qua "
        "biến `oGoc` để phân biệt với nhánh lỗi ở đầu hàm"
    )
    assert luu < ve < tra, (
        "phải theo đúng thứ tự: _luuDangGo() -> gán innerHTML -> _traDangGo()"
    )


def test_chi_giu_lai_o_nguoi_dung_da_sua():
    """
    Giữ TẤT CẢ các ô là chữa lỗi im lặng bằng lỗi im lặng tệ hơn: đồng
    nghiệp vừa đổi trường tuỳ biến ở máy khác sẽ bị giá trị cũ trên màn này
    đè ngược lại, và không ai biết.
    """
    than = _than_ham("_luuDangGo")
    assert than, "không tìm thấy _luuDangGo"
    assert "_oDaSua(" in than, (
        "_luuDangGo phải lọc qua _oDaSua, nếu không nó đè dữ liệu mới của "
        "máy chủ bằng giá trị cũ đang hiện trên màn"
    )
    sua = _than_ham("_oDaSua")
    assert sua and "defaultValue" in sua and "defaultChecked" in sua, (
        "_oDaSua phải so với defaultValue/defaultChecked — đó chính là bản "
        "máy chủ vừa dựng, nên lệch nghĩa là người dùng đã gõ"
    )


def test_chi_mot_cho_doi_man():
    """
    ĐO ĐƯỢC 22.09.2026: `doiMan()` tự ghi là "MỘT chỗ đổi màn", nhưng đúng
    logic ấy bị chép ở BỐN chỗ khác, và mỗi bản chép gọi một hàm nạp khác
    nhau — `refresh()`, `loadContacts()`, `loadConversations()`. Hệ quả đo
    được: mở hồ sơ khách từ hội thoại thì thiếu `loadTruongKhach()`, nên
    `oTruongKhach()` thấy danh sách rỗng và `return ""` — toàn bộ trường
    tuỳ biến biến mất không một lời báo.

    Nguy hiểm dài hạn lớn hơn: thêm bất kỳ chốt nào vào `doiMan` (quyền,
    mức tầm nhìn, nhật ký) thì các bản chép đi vòng qua chốt ấy.
    """
    cho = [
        i + 1
        for i, l in enumerate(DONG)
        if 'rail__item").forEach' in l and "classList.toggle" in l
    ]
    assert len(cho) == 1, (
        f"logic đổi màn xuất hiện ở {len(cho)} chỗ (dòng {cho}) — phải gọi "
        "doiMan(ten) thay vì chép lại, nếu không mọi chốt thêm vào doiMan "
        "đều bị đi vòng"
    )
    trong_doi_man = _than_ham("doiMan")
    assert trong_doi_man and 'rail__item").forEach' in trong_doi_man, (
        "chỗ duy nhất ấy phải nằm trong doiMan()"
    )


@pytest.mark.parametrize("ten", ["_khoaO", "_oDaSua", "_luuDangGo", "_traDangGo"])
def test_ham_giu_chu_van_con(ten: str):
    """Xoá một trong bốn hàm này là mở lại lỗ, nên đỏ ngay chứ không âm thầm."""
    assert _than_ham(ten), f"thiếu {ten}() — cơ chế giữ chữ đang gõ đã bị gỡ"


def test_c360_modal_4_tab_khong_giat_khi_polling_va_ton_trong_quyen():
    """WP-CM-04 Phase 3 (thay bố cục 5 tab BA-KH-01): chạy JS thật trong Node.

    Giữ nguyên các bất biến BA-KH-01 đã nghiệm thu:
    - Polling lặp lại khi dữ liệu không đổi -> 0 lần ghi đè innerHTML, giữ tab và scrollTop.
    - Kênh gộp trùng, không suy đoán khi rỗng (Phương án C đã bỏ trạng thái phân công khách).
    - Danh tính ưu tiên tên trên nền tảng trước tên nền tảng & tài khoản kết nối.
    - Tab tương tác dùng lại tenKenhTiepNhan + trangThaiChamHT của Inbox.
    - Lịch sử phân biệt lỗi tải và trạng thái rỗng.
    Bổ sung theo phạm vi Phase 3: đúng 4 tab, header/footer cố định, che PII và quyền chỉ đọc.
    """
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("cần node để kiểm tra JS Customer 360")
    ht_js = (GOC / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    kh_js = (GOC / "dashboard" / "src" / "khach-hang/04-khach-hang.js").read_text(encoding="utf-8")
    ct_js = (GOC / "dashboard" / "src" / "khach-hang/04b-khach-chi-tiet.js").read_text(encoding="utf-8")
    kenh_fn = ht_js[ht_js.index("const CHANNEL_LABEL"):ht_js.index("function srcBadge")]
    tt_fn = ht_js[ht_js.index("function trangThaiChamHT"):ht_js.index("function nguoiTinCuoi")]
    script = (
        "const dom = {};\n"
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        "function clock(x){return x === '2026-12-01T05:00:00Z' ? '18 giờ' : (x ? '5 phút' : '—');}\n"
        "function $(s){return dom[s] || null;}\n"
        "function $$(s, r){return [];}\n"
        "function nhanKhachHtml(){return '<div class=\"nhan-wrap\">VIP</div>';}\n"
        "function vnd(n){return Number(n||0).toLocaleString('vi-VN')+'đ';}\n"
        # Dựng trước theo gói ERPNext (có bảng nhãn theo trục, có form tạo đơn độc
        # lập); cuối `run()` gỡ các năng lực ấy để vẽ lại như gói mặc định. Khai
        # bằng `var` chứ không `function` để gỡ được: mã thật hỏi `typeof ... ===
        # "function"`.
        "var dhTheTruc = function(truc, gt){return '<span class=\"truc\">'+truc+':'+(gt||'')+'</span>';};\n"
        "var goiErpnext = true; function dangChayGoiErpnext(){return goiErpnext;}\n"
        "var ORDER_LABEL, ORDER_TONE, NHAN_GIAO;\n"
        "function doiMan(){}\n"
        "function _dongBoUrl(){}\n"
        "const window = { spMoModalLop(el){ el.classList.remove('is-off'); }, spDongModalLop(el){ el.classList.add('is-off'); }, donTaoMoTuDanhSach(){} };\n"
        "const document = { activeElement: null, addEventListener(){}, getElementById(){return null;} };\n"
        "const truongKhach = { ds: [] };\n"
        "const state = { toiId: 'u1', toiQuyen: new Set(['khach.doc','khach.sua','khach.giao','khach.gop','khach.xoa','don.doc','don.tao','kho.doc']), view: 'khachhang', openContact: 'c1', contactTab: 'tong_quan', khachLichSu: { c1: { dangTai: false, su_kien: [{ loai: 'hop_nhat', tieu_de: 'Hợp nhất khách hàng', mo_ta: 'Gộp A vào B', nguoi_thuc_hien: 'Admin', luc: '2026-12-01T10:00:00Z', merge_id: 'm1', can_undo: true }, { loai: 'cap_nhat', tieu_de: 'Cập nhật hồ sơ', mo_ta: 'Cập nhật: display_name, phone', nguoi_thuc_hien: 'system', luc: '2026-12-01T09:00:00Z' }], loi: '' } } };\n"
        "function coQuyen(q){ return state.toiQuyen.has(q); }\n"
        "let writes = 0;\n"
        "const detailEl = { dataset: {}, scrollTop: 180, _html: '', addEventListener(){}, querySelector(s){ return s === '.kh-tab-body' ? detailEl : null; }, querySelectorAll(){return [];}, get innerHTML(){return this._html;}, set innerHTML(v){writes++; this._html = v;} };\n"
        "dom['#contactdetail'] = detailEl;\n"
        "dom['#khachModal'] = { hidden: true, classList: { _s: new Set(['is-off']), contains(x){return this._s.has(x);}, remove(x){this._s.delete(x);}, add(x){this._s.add(x);} } };\n"
        "const sample = {\n"
        "  id: 'c1', display_name: 'Nguyễn Thị Lan', phone: '0909123456', email: 'lan@example.com', pii_masked: false,\n"
        "  status: 'active', version: 3, first_seen: '2026-11-01T00:00:00Z', last_seen: '2026-12-01T00:00:00Z',\n"
        "  owner_user_id: 'u1', owner_ho_ten: 'Lan NV', owner_ten_dang_nhap: 'lan',\n"
        "  contact_points: [{ channel: 'zalo_personal', account_name: 'Zalo Shop 1', platform_name: 'Lan Zalo', handle: 'lanzl', last_seen: '2026-12-01T00:00:00Z' }],\n"
        "  addresses: [{ id: 'a1', label: 'Nhà riêng', receiver_name: 'Lan', receiver_phone: '0909123456', full_address: '12 Lê Lợi, Bến Nghé, TP.HCM', is_default: true, version: 1 }],\n"
        "  notes: [{ id: 'n1', body: 'Khách thích giao sáng', visibility: 'team', created_at: '2026-12-01T00:00:00Z', author_name: 'Lan NV', created_by: 'u1' }],\n"
        "  conversations: [{ id: 'cv1', channel: 'zalo_oa', account_name: 'OA Chính', mode: 'auto', status: 'auto', state: 'open', updated_at: '2026-12-01T00:00:00Z' }],\n"
        "  can_view_orders: true,\n"
        "  orders: [{ id: 'o1', ma_don: 'DH-001', created_at: '2026-12-01T00:00:00Z', tong_tien: 320000, trang_thai: 'da_chot', ma_van_don: 'GHN-1', trang_thai_giao_hang: 'delivering', axes: { thuong_mai: 'da_xac_nhan', thanh_toan: 'chua_thanh_toan', van_chuyen: 'chua_tao_van_don' } }],\n"
        "  orders_total: 1, primary_erp_customer_id: 'CUST-0001',\n"
        "  erp_links: [{ erp_customer_id: 'CUST-0001', is_primary: true, status: 'active', link_source: 'jit_order_confirm', created_at: '2026-12-01T00:00:00Z' }],\n"
        "  consents: [{ purpose: 'cham_soc', status: 'granted', source: 'chat', evidence: { description: 'Khách đồng ý qua Zalo' }, updated_at: '2026-12-01T00:00:00Z' }],\n"
        "  retention_jobs: [{ id: 'j1', kind: 'delete', status: 'running', dry_run: false, reason: 'Khách yêu cầu', requested_at: '2026-12-01T00:00:00Z' }],\n"
        "  _memory: { ai_memory_enabled: true, processing_basis: 'explicit_consent', items: [{ id: 'm1', noi_dung: 'Loại da: da dầu', nguon: 'khach_noi', luc: '2026-12-01T00:00:00Z', nhan_vien_xac_nhan: false }] },\n"
        "};\n"
        "async function api(u){ if (u === '/contacts/c1') return JSON.parse(JSON.stringify(sample)); return {}; }\n"
        + kenh_fn + "\n" + tt_fn + "\n" + kh_js + "\n" + ct_js + "\n"
        + """
        async function run() {
          await loadContactDetail('c1');
          const tqHtml = detailEl.innerHTML;
          const w1 = writes;
          detailEl.scrollTop = 240;
          // 10 chu kỳ polling liên tiếp (~60s) dữ liệu không đổi -> 0 DOM mutation
          for (let i = 0; i < 10; i++) await loadContactDetail('c1');
          const wAfterPoll = writes;
          const scrollAfterPoll = detailEl.scrollTop;
          const c = state.contactData;
          c._memory = sample._memory;
          state.contactTab = 'hoi_thoai'; _veChiTietKhach(c, true); const htHtml = detailEl.innerHTML;
          const htEmptyMem = khVeTuongTac({ ...c, _memory: { ai_memory_enabled: false, processing_basis: 'blocked_by_withdrawal', items: [] } });
          const luc18h = khLucTruoc('2026-12-01T05:00:00Z');
          state.contactTab = 'don_hang'; _veChiTietKhach(c, true); const dhHtml = detailEl.innerHTML;
          state.toiQuyen.add('nguoi_dung.sua'); state.toiQuyen.add('cau_hinh.sua');
          const dhAdminHtml = _veTabDonHang(sample);
          state.toiQuyen.delete('nguoi_dung.sua'); state.toiQuyen.delete('cau_hinh.sua');
          state.contactTab = 'lich_su'; _veChiTietKhach(c, true); const lsHtml = detailEl.innerHTML;
          state.khachLichSu.c1 = { dangTai: false, su_kien: [], loi: 'Not Found' };
          const lsErrHtml = _veTabLichSu('c1');
          state.khachLichSu.c1 = { dangTai: false, su_kien: [], loi: '' };
          const lsEmptyHtml = _veTabLichSu('c1');
          const noDonHtml = _veTabDonHang({ ...sample, can_view_orders: false, orders: [] });
          const maskedHtml = _veTabTongQuan({ ...sample, pii_masked: true, phone: '09***56',
            addresses: [{ id: 'a2', label: 'Khác', receiver_name: 'L***', receiver_phone: '09***', full_address: '***', pii_masked: true }] });
          state.toiQuyen = new Set(['khach.doc']);
          const roHtml = _htmlChiTietKhach(sample, 'tong_quan') + khVeTuongTac(sample) + _veTabRiengTu(sample);
          const kenhDedup = _kenhKhachTomTat({ channels: ['zalo_personal', 'facebook', 'messenger', 'zalo_personal', ''] });
          const kenhRong = _kenhKhachTomTat({ channels: [] });
          // ---- cùng dữ liệu, gói MẶC ĐỊNH (kho Postgres): không có bảng nhãn theo
          // trục, không có form tạo đơn độc lập, không nhắc tới ERPNext ----
          dhTheTruc = undefined; goiErpnext = false; delete window.donTaoMoTuDanhSach;
          ORDER_LABEL = { da_chot: 'Đã chốt' }; ORDER_TONE = { da_chot: 'chot' }; NHAN_GIAO = { delivering: 'đang giao' };
          state.toiQuyen = new Set(['khach.doc','khach.sua','khach.xoa','don.doc','don.tao','kho.doc','nguoi_dung.sua','cau_hinh.sua']);
          const mdTqHtml = _htmlChiTietKhach(sample, 'tong_quan');
          const mdDhHtml = _veTabDonHang(sample);
          console.log(JSON.stringify({ w1, wAfterPoll, scrollAfterPoll, luc18h, tqHtml, htHtml, htEmptyMem, dhHtml, dhAdminHtml, lsHtml, lsErrHtml, lsEmptyHtml, noDonHtml, maskedHtml, roHtml, kenhDedup, kenhRong, mdTqHtml, mdDhHtml }));
        }
        run().catch(e => { console.error(e); process.exitCode = 1; });
        """
    )
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    # Lần mở đầu: khung "Đang tải" + một lần vẽ hồ sơ; polling sau đó không vẽ lại.
    assert out["w1"] <= 2
    assert out["wAfterPoll"] == out["w1"], "Polling không đổi dữ liệu không được ghi lại innerHTML"
    assert out["scrollAfterPoll"] == 240
    assert out["kenhDedup"] == "Zalo · Facebook"
    assert out["kenhRong"] == ""
    tq = out["tqHtml"]
    # Đúng 4 tab đã thống nhất; header, footer cố định và chỉ phần thân cuộn.
    assert tq.count("data-khtab=") == 4
    for nhan in ("Tổng quan", "Tương tác", "Đơn hàng", "Lịch sử &amp; quyền riêng tư"):
        assert f">{nhan}</button>" in tq
    assert "sp-modal__dau" in tq and "sp-modal__chan" in tq and "kh-tab-body" in tq
    assert "data-kh-don" in tq and "data-kh-close" in tq, "footer phải có Đóng và Tạo đơn hàng theo quyền"
    assert tq.index("Lan Zalo") < tq.index("Zalo · Zalo Shop 1")
    assert "Sổ địa chỉ" in tq and "12 Lê Lợi" in tq and 'data-kh-default' not in tq  # địa chỉ đã là mặc định
    assert 'data-kh-address="them"' in tq and "privacy-pill" not in tq
    assert out["luc18h"] == "18 giờ trước"
    assert "5 phút trước" in tq
    ht = out["htHtml"]
    assert "Zalo OA" in ht and "AI xử lý" in ht and "conv-dot--ai" in ht and "data-open-conv" in ht
    assert "Thông tin AI ghi nhớ" in ht and "AI Memory" not in ht
    assert "5 phút trước" in ht
    assert "Loại da: da dầu" in ht and 'data-kh-confirm-memory="m1"' in ht
    assert "Khách thích giao sáng" in ht and "Cả đội" in ht and "Lan NV" in ht
    assert "Chưa có thông tin ghi nhớ." in out["htEmptyMem"]
    assert "AI tạm ngừng sử dụng thông tin ghi nhớ" in out["htEmptyMem"]
    dh = out["dhHtml"]
    assert "DH-001" in dh and 'data-open-order="o1"' in dh
    assert "01/12/2026" in dh and "07:00" in dh
    assert "Hồ sơ khách hàng trên ERPNext" not in dh and "CUST-0001" not in dh
    dh_admin = out["dhAdminHtml"]
    assert "Hồ sơ khách hàng trên ERPNext" in dh_admin and "CUST-0001" in dh_admin
    assert "Tạo khi xác nhận đơn" in dh_admin, "nguồn liên kết ERP phải hiển thị bằng tiếng Việt"
    assert "không có quyền xem đơn hàng" in out["noDonHtml"]
    # Gói ERPNext đọc trạng thái theo trục máy chủ trả về.
    assert "thuong_mai:da_xac_nhan" in dh and "van_chuyen:chua_tao_van_don" in dh
    # Gói mặc định (kho Postgres): đủ quyền quản trị cũng KHÔNG thấy chữ ERPNext,
    # không có nút Tạo đơn (gói này chỉ tạo đơn từ hội thoại — nút ấy bấm vào là
    # lỗi), và trạng thái đơn nói bằng nhãn của màn Đơn. Cột `trang_thai_van_chuyen`
    # không ai ghi ở chế độ này nên trục vận chuyển luôn là "chưa tạo vận đơn" —
    # phải đọc mã vận đơn thật, không được báo sai theo trục.
    md = out["mdDhHtml"]
    assert "DH-001" in md and 'data-open-order="o1"' in md
    assert "ERPNext" not in md and "CUST-0001" not in md
    assert "ERPNext" not in out["mdTqHtml"] and "data-kh-don" not in out["mdTqHtml"]
    assert "Đã chốt" in md and "tag--chot" in md and "Chưa thu" in md
    assert "Đang giao" in md and "Chưa tạo vận đơn" not in md
    ls = out["lsHtml"]
    assert "Hợp nhất khách hàng" in ls and 'data-merge-undo="m1"' in ls
    assert "Cập nhật: Tên khách hàng, Số điện thoại" in ls and "display_name" not in ls
    assert "Hệ thống" in ls and "Chăm sóc khách hàng" in ls
    assert "Sự đồng ý" in ls and "Khách đồng ý qua Zalo" in ls and "{" not in ls.split("Bằng chứng:")[1][:40]
    assert "data-contact-rt" in ls and "Kiểm đếm dữ liệu sẽ xóa" in ls and "người thứ hai phê duyệt" in ls
    assert "Hệ thống kiểm tra các đơn hàng liên quan trước khi xử lý yêu cầu xóa." in ls and "Backend" not in ls
    assert 'data-kh-continue="j1"' in ls and "Xóa dữ liệu" in ls
    assert "kh-err" in out["lsErrHtml"] and "Not Found" in out["lsErrHtml"]
    assert "kh-empty" in out["lsEmptyHtml"] and "Not Found" not in out["lsEmptyHtml"]
    # Hồ sơ bị che PII: không mở đường thêm/sửa địa chỉ dựa trên giá trị đã che.
    assert "Dữ liệu cá nhân đang được che" in out["maskedHtml"]
    assert "data-kh-address" not in out["maskedHtml"] and "data-kh-del-address" not in out["maskedHtml"]
    # Chỉ có khach.doc: không có nút sửa, phân công, gộp, tạo đơn, ghi chú, sửa AI Memory, consent hay xóa dữ liệu.
    ro = out["roHtml"]
    for moc in ("data-kh-sua", "data-kh-giao", "data-kh-gop", "data-kh-don", 'data-kh-note="', "data-kh-memory",
                "data-kh-consent", "data-contact-rt", "data-kh-continue", "data-kh-address"):
        assert moc not in ro, moc

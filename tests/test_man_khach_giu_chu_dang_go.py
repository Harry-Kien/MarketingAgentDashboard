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

GOC = Path(__file__).resolve().parent.parent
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
    "loadTamNhin":
        "chỉ vẽ radio lấy trạng thái từ máy chủ; đổi là lưu ngay, và "
        "listener gắn trên #tamnhin nên sống ngoài khối bị dựng lại",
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
    # loadContacts() gọi tiếp loadContactDetail() nên cái sau cũng định kỳ.
    ten.add("loadContactDetail")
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
    """
    than = _than_ham("loadContactDetail")
    assert than, "không tìm thấy loadContactDetail"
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


def test_c360_5_tab_popover_checkbox_an_mac_dinh_va_khong_giat_khi_polling():
    """BA-KH-01: kiểm chứng logic JS thật trong Node:
    - 5 tab dùng chung thanh tiêu đề, tên nền tảng & trạng thái đồng bộ BA-UX-01/BA-HT-01.
    - Danh tính ưu tiên tên trên nền tảng trước tên nền tảng & tài khoản kết nối.
    - Polling lặp lại khi dữ liệu không đổi -> 0 lần ghi đè innerHTML, giữ nguyên tab & scrollTop.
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
        "function clock(x){return x ? '10:30' : '—';}\n"
        "function $(s){return dom[s] || null;}\n"
        "function $$(s, r){return [];}\n"
        "function nhanKhachHtml(){return '<div class=\"nhan-wrap\">VIP</div>';}\n"
        "function ganLuaChon(){}\n"
        "function toast(){}\n"
        "function vnd(n){return Number(n||0).toLocaleString('vi-VN')+'đ';}\n"
        "const ORDER_LABEL = { da_chot: 'Đã chốt' };\n"
        "const NHAN_GIAO = { delivering: 'đang giao' };\n"
        "const VAN_DON_YEU_CAU_LABEL = { not_sent: 'Chưa gửi hãng' };\n"
        "const document = { activeElement: null, addEventListener(){}, getElementById(){return null;} };\n"
        "const truongKhach = { ds: [] };\n"
        "const state = { toiId: 'u1', toiQuyen: new Set(['khach.doc','khach.sua','khach.giao','khach.gop','khach.xoa','don.doc']), view: 'khachhang', openContact: 'c1', contactTab: 'tong_quan', khachLichSu: { c1: { dangTai: false, su_kien: [{ loai: 'hop_nhat', tieu_de: 'Hợp nhất khách hàng', mo_ta: 'Gộp A vào B', nguoi_thuc_hien: 'Admin', luc: '2026-12-01T10:00:00Z', merge_id: 'm1', can_undo: true }], loi: '' } } };\n"
        "let writes = 0;\n"
        "const detailEl = { dataset: {}, scrollTop: 180, _html: '', addEventListener(){}, querySelector(){return null;}, querySelectorAll(){return [];}, get innerHTML(){return this._html;}, set innerHTML(v){writes++; this._html = v;} };\n"
        "dom['#contactdetail'] = detailEl;\n"
        "const sample = {\n"
        "  id: 'c1', display_name: 'Nguyễn Thị Lan', phone: '0909123456', email: 'lan@example.com', pii_masked: false,\n"
        "  status: 'active', version: 3, first_seen: '2026-11-01T00:00:00Z', last_seen: '2026-12-01T00:00:00Z',\n"
        "  owner_user_id: 'u1', owner_ho_ten: 'Lan NV', owner_ten_dang_nhap: 'lan',\n"
        "  contact_points: [{ channel: 'zalo_personal', account_name: 'Zalo Shop 1', platform_name: 'Lan Zalo', handle: 'lanzl', last_seen: '2026-12-01T00:00:00Z' }],\n"
        "  ai_memory: [{ noi_dung: 'Loại da: da dầu', nguon: 'khach_noi', channel: 'zalo_personal', luc: '2026-12-01T00:00:00Z' }],\n"
        "  notes: [{ body: 'Khách thích giao sáng', visibility: 'team', created_at: '2026-12-01T00:00:00Z' }],\n"
        "  conversations: [{ id: 'cv1', channel: 'zalo_oa', account_name: 'OA Chính', mode: 'auto', status: 'auto', state: 'open', updated_at: '2026-12-01T00:00:00Z' }],\n"
        "  can_view_orders: true,\n"
        "  orders: [{ id: 'o1', ma_don: 'DH-001', created_at: '2026-12-01T00:00:00Z', tong_tien: 320000, trang_thai: 'da_chot', trang_thai_giao_hang: 'delivering' }],\n"
        "  consents: [{ purpose: 'cham_soc', status: 'granted', source: 'chat' }],\n"
        "  retention_jobs: [],\n"
        "};\n"
        "async function api(u){ if (u === '/contacts/c1') return sample; return {}; }\n"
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

          state.contactTab = 'hoi_thoai'; _veChiTietKhach(sample, true); const htHtml = detailEl.innerHTML;
          state.contactTab = 'don_hang'; _veChiTietKhach(sample, true); const dhHtml = detailEl.innerHTML;
          state.contactTab = 'lich_su'; _veChiTietKhach(sample, true); const lsHtml = detailEl.innerHTML;
          state.khachLichSu.c1 = { dangTai: false, su_kien: [], loi: 'Not Found' };
          const lsErrHtml = _veTabLichSu('c1');
          state.khachLichSu.c1 = { dangTai: false, su_kien: [], loi: '' };
          const lsEmptyHtml = _veTabLichSu('c1');
          state.contactTab = 'rieng_tu'; _veChiTietKhach(sample, true); const rtHtml = detailEl.innerHTML;
          const noDonHtml = _veTabDonHang({ ...sample, can_view_orders: false, orders: [] });
          const kenhDedup = _kenhKhachTomTat({ channels: ['zalo_personal', 'facebook', 'messenger', 'zalo_personal', ''] });
          const kenhRong = _kenhKhachTomTat({ channels: [] });
          const chuChuaGiao = chuKhach({ owner_user_id: null });
          console.log(JSON.stringify({ w1, wAfterPoll, scrollAfterPoll, tqHtml, htHtml, dhHtml, lsHtml, lsErrHtml, lsEmptyHtml, rtHtml, noDonHtml, kenhDedup, kenhRong, chuChuaGiao }));
        }
        run();
        """
    )
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["w1"] == 1
    assert out["wAfterPoll"] == 1, "Polling không đổi dữ liệu không được ghi lại innerHTML"
    assert out["scrollAfterPoll"] == 240
    # Nền tảng loại bỏ trùng lặp, không suy đoán khi rỗng; thuật ngữ Chưa phân công
    assert out["kenhDedup"] == "Zalo · Facebook"
    assert out["kenhRong"] == ""
    assert "Chưa phân công" in out["chuChuaGiao"] and "chưa có chủ" not in out["chuChuaGiao"].lower()
    # Header cố định không còn badge PII; Tổng quan dùng tiêu đề Kênh liên hệ
    assert "kh-sticky-top" in out["tqHtml"] and "privacy-pill" not in out["tqHtml"]
    assert "Kênh liên hệ" in out["tqHtml"] and "Danh tính và kênh liên hệ" not in out["tqHtml"]
    # Tab Tổng quan: tên trên nền tảng đứng trước tên nền tảng & tài khoản
    assert out["tqHtml"].index("Lan Zalo") < out["tqHtml"].index("Zalo · Zalo Shop 1")
    assert "Loại da: da dầu" in out["tqHtml"] and "Khách thích giao sáng" in out["tqHtml"]
    # Tab Hội thoại: tái sử dụng tenKenhTiepNhan + trangThaiChamHT
    assert "Zalo OA" in out["htHtml"] and "AI xử lý" in out["htHtml"] and "conv-dot--ai" in out["htHtml"]
    # Tab Đơn hàng: hiển thị đúng đơn liên kết và thông báo khi thiếu quyền don.doc
    assert "DH-001" in out["dhHtml"] and "Đã chốt" in out["dhHtml"] and "đang giao" in out["dhHtml"]
    assert "don.doc" in out["noDonHtml"]
    # Tab Lịch sử: phân biệt lỗi tải API và trạng thái rỗng
    assert "Hợp nhất khách hàng" in out["lsHtml"] and "data-merge-undo" in out["lsHtml"]
    assert "kh-err" in out["lsErrHtml"] and "Not Found" in out["lsErrHtml"]
    assert "kh-empty" in out["lsEmptyHtml"] and "Not Found" not in out["lsEmptyHtml"]
    # Tab Quyền riêng tư: chuẩn hóa thuật ngữ
    assert "v3" in out["rtHtml"] and "contact-consent-form" in out["rtHtml"] and "data-contact-rt" in out["rtHtml"]
    assert "Quyền xem dữ liệu cá nhân" in out["rtHtml"] and "Được phép xem dữ liệu cá nhân" in out["rtHtml"]
    assert "Sự đồng ý sử dụng dữ liệu" in out["rtHtml"] and "(Consent)" not in out["rtHtml"]
    assert "Kiểm đếm dữ liệu sẽ xóa" in out["rtHtml"] and "quy trình phê duyệt hai người" in out["rtHtml"]

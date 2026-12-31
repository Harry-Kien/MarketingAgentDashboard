"""
Tab Kết nối & Tích hợp bố cục lại (UX-08-01…09, UX-20-01…06, MD-UX-20-01/02).

Canh những chỗ mà lần dọn dẹp sau dễ gỡ mất:
- MỘT trạng thái cho mỗi tài khoản, suy từ sức khoẻ thật — không còn
  "Sẵn sàng" xanh cạnh chấm đỏ "lỗi kết nối" (UX-20-01).
- Mã kỹ thuật dịch thành chuyện gì / vì sao / làm gì; mã vẫn còn để tra
  (UX-20-05).
- Thao tác chia nhóm theo mục đích; thao tác nguy hiểm HỎI TRƯỚC qua hộp
  thoại chung và nói hậu quả (UX-08-05, UX-20-06).
- Kênh khách hàng tách khỏi hệ thống ngoài; mỗi dịch vụ một bảng gập
  (UX-08-01, UX-08-04, MD-UX-20-01).
- Khả năng nền tảng ghi rõ KHÔNG phải trạng thái (MD-UX-20-02).
- Dòng thời gian một tài khoản cần quyền VÀ phạm vi kênh (UX-08-09).

Không cần Postgres; phần CSDL thật ở test_ket_noi_hop_nhat_pg.py.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agent.api.integrations import ket_noi_tich_hop as api_kn
from agent.api.integrations.channel_accounts import _raise_public, get_account_repository
from agent.api.routes import nguoi_da_dang_nhap
from agent.omnichannel.accounts import giai_thich_loi_kenh as gtl
from agent.omnichannel.accounts import suc_khoe_kenh as skk
from agent.omnichannel.accounts.account_service import AccountAlreadyExists
from agent.omnichannel.accounts.accounts import AccountStatus
from tests.conftest import nguoi_thu
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "dashboard" / "src"
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")


def _src(ten: str) -> str:
    return (SRC / ten).read_text(encoding="utf-8")


# ------------------------------------------------------------------ một trạng thái

@pytest.mark.parametrize("status,muc,hanh_dong,ky_vong", [
    ("active", skk.XANH, "", skk.HOAT_DONG),
    ("active", skk.VANG, "nhan_thu", skk.HOAT_DONG),          # cảnh báo, vẫn chạy
    ("active", skk.DO, "dang_nhap_meta", skk.CAN_XAC_THUC),   # quyền Meta đã hết
    ("active", skk.DO, "", skk.LOI),
    ("pending", skk.VANG, "nhan_tin", skk.CHUA_KET_NOI),
    ("pending", skk.DO, "quet_qr", skk.CHUA_KET_NOI),
    ("degraded", skk.DO, "xac_minh", skk.LOI),
    ("reauth_required", skk.DO, "quet_qr", skk.CAN_XAC_THUC),
    ("disabled", skk.TAT, "bat_lai", skk.TAM_NGAT),
    ("trang_thai_la", skk.XANH, "", skk.LOI),                 # lạ -> đỏ, không xanh giả
])
def test_trang_thai_hop_nhat(status, muc, hanh_dong, ky_vong):
    assert skk.trang_thai_ket_noi(status=status, muc=muc, hanh_dong=hanh_dong) == ky_vong


def test_zalo_mat_ket_noi_khong_bao_gio_hien_hoat_dong():
    """Ví dụ gốc của UX-20-01: Zalo hiện "sẵn sàng" trong khi sức khoẻ ghi lỗi."""
    for st in ("degraded", "pending", "reauth_required"):
        d = skk.danh_gia(channel="zalo_personal", status=st, ly_do_hong="sidecar không phản hồi")
        tt = skk.trang_thai_ket_noi(status=st, muc=d.muc, hanh_dong=d.hanh_dong)
        assert tt != skk.HOAT_DONG, st


def test_nam_trang_thai_du_nhan_tieng_viet():
    assert list(skk.NHAN_TRANG_THAI_KET_NOI.values()) == [
        "Chưa kết nối", "Hoạt động", "Tạm ngắt", "Cần xác thực lại", "Lỗi"]


# ------------------------------------------------------------------ giải thích mã

def test_moi_trang_thai_tai_khoan_deu_co_loi_giai_thich():
    """Thêm một AccountStatus mới mà quên dịch là người dùng lại thấy mã thô."""
    for st in AccountStatus:
        if st.value == "active":
            continue
        g = gtl.tra(st.value)
        assert g is not None, st.value
        assert g.tieu_de and g.nguyen_nhan and g.cach_sua


@pytest.mark.parametrize("ma", [
    "reauth_required", "degraded", "disconnected", "AccountAlreadyExists",
    "provider.unreachable", "provider.unauthorized", "zalo_personal.can_quet_lai",
    "meta.token_chet",
])
def test_ma_backlog_neu_ten_duoc_dich(ma):
    g = gtl.giai_thich(ma, ly_do="lý do gốc")
    assert g and g["ma"] == ma and g["ly_do_goc"] == "lý do gốc"
    # Lời người đọc không lặp lại chính cái mã.
    for k in ("tieu_de", "nguyen_nhan", "cach_sua"):
        assert ma not in g[k] and g[k].strip()


def test_ma_la_van_noi_duoc_theo_ho():
    assert "nền tảng" in gtl.tra("provider.ma_moi_chua_co").tieu_de
    assert "Zalo" in gtl.tra("zalo_personal.gi_do").tieu_de
    assert gtl.tra("") is None and gtl.tra(None) is None
    assert gtl.tra("hoan_toan_la") is None


def test_cach_sua_rieng_theo_kenh():
    zalo = gtl.tra("provider.unreachable", kenh="zalo_personal").cach_sua
    chung = gtl.tra("provider.unreachable", kenh="webchat").cach_sua
    assert "sidecar" in zalo and zalo != chung
    assert "Facebook" in gtl.tra("reauth_required", kenh="instagram").cach_sua


def test_loi_409_kem_cach_sua():
    with pytest.raises(HTTPException) as e:
        _raise_public(AccountAlreadyExists("tài khoản kênh này đã tồn tại"))
    assert e.value.status_code == 409
    assert e.value.detail.startswith("tài khoản kênh này đã tồn tại — ")
    assert "Kiểm tra kết nối" in e.value.detail


# ------------------------------------------------------------------ dòng thời gian: quyền

class _KhoGia:
    def __init__(self, *tk):
        self.tk = tk

    async def list_for_user(self, user_id, *, is_admin):
        return list(self.tk)


def _app(*quyen, kho=None):
    app = FastAPI()
    app.include_router(api_kn.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(*quyen, ten="nv", id=uuid4())
    app.dependency_overrides[get_account_repository] = lambda: kho or _KhoGia()
    return TestClient(app)


def test_dong_thoi_gian_can_quyen_doc_kenh():
    assert _app("cau_hinh.sua").get(f"/api/ket-noi/kenh/{uuid4()}/dong-thoi-gian").status_code == 403


def test_dong_thoi_gian_ngoai_pham_vi_kenh_la_404():
    """Đoán UUID của kênh không được giao thì không đọc được lịch sử của nó."""
    r = _app("kenh.doc").get(f"/api/ket-noi/kenh/{uuid4()}/dong-thoi-gian")
    assert r.status_code == 404


def test_dong_thoi_gian_an_so_cau_hinh_khi_thieu_quyen(monkeypatch):
    from types import SimpleNamespace

    from agent import ket_noi_tich_hop as kn
    from agent.omnichannel.accounts.accounts import Channel

    tk = SimpleNamespace(id=uuid4(), display_name="Zalo shop", channel=Channel.ZALO_PERSONAL)
    goi: dict = {}

    async def dtg(account_id, **kw):
        goi.update(kw)
        return []

    monkeypatch.setattr(kn, "dong_thoi_gian", dtg)
    d = _app("kenh.doc", kho=_KhoGia(tk)).get(f"/api/ket-noi/kenh/{tk.id}/dong-thoi-gian").json()
    assert goi["xem_cau_hinh"] is False and "cau_hinh" not in d["loai"]
    d = _app("kenh.doc", "cau_hinh.sua", kho=_KhoGia(tk)).get(
        f"/api/ket-noi/kenh/{tk.id}/dong-thoi-gian?loai=suc_khoe").json()
    assert goi["xem_cau_hinh"] is True and goi["loai"] == {"suc_khoe"}
    r = _app("kenh.doc", kho=_KhoGia(tk)).get(f"/api/ket-noi/kenh/{tk.id}/dong-thoi-gian?loai=bia")
    assert r.status_code == 422


# ------------------------------------------------------------------ giao diện: bố cục

def test_ba_khu_vuc_tach_kenh_khach_khoi_he_thong_ngoai():
    t = HTML[HTML.index('<section class="tabpanel" id="cc-ket-noi"'):HTML.index('id="cc-sla"')]
    for phan in ("kenh", "tich-hop", "lich-su"):
        assert f'data-kn-phan-nut="{phan}"' in t and f'data-kn-thuoc="{phan}"' in t
    assert "Kênh giao tiếp khách hàng" in t and "Tích hợp hệ thống ngoài" in t
    kenh = t[t.index('data-kn-thuoc="kenh"'):t.index('data-kn-thuoc="tich-hop"')]
    # Kênh khách KHÔNG lẫn ô của ERP/vận chuyển; lịch sử không nằm cuối trang kênh.
    for o in ('id="connectiongrid"', 'id="kn-suckhoe"', 'id="kn-dieukien"'):
        assert o in kenh
    assert "erp" not in kenh.lower() and 'id="kn-ls-o"' not in kenh
    assert 'id="kn-ls-o"' in t and 'id="kn-dtg-o"' in t
    # Mô-đun gắn vào tự chuyển vào khu vực tích hợp, không nằm lửng cuối tab.
    assert '$("#kn-phan-tich-hop")' in _src("ket-noi/22-ket-noi-tich-hop.js")


def test_mot_dich_vu_mot_bang_gap():
    src = _src("ket-noi/22-ket-noi-tich-hop.js")
    the = src[src.index("function knttTheDichVu"):src.index("function knttKenhCu")]
    assert 'aria-expanded="${mo ? "true" : "false"}"' in the
    assert '${mo ? "" : " hidden"}' in the, "bảng đóng sẵn, chỉ mở khi chọn"
    assert "knttDvMo = knttDvMo === ma ? null : ma" in src, "mở một bảng thì bảng khác đóng"
    # Webhook là chi tiết kỹ thuật -> nằm trong phần nâng cao.
    assert the.index("Chi tiết nâng cao") < the.index("wh.xac_minh")


def test_tai_khoan_khong_con_ve_o_ba_noi():
    """Plugin kênh không còn vẽ dòng tài khoản riêng (UX-08-02)."""
    src = _src("ket-noi/22-ket-noi-tich-hop.js")
    assert "function knttTaiKhoan" not in src and "knttPlugin" not in src
    assert "state.knttTk" in src and "state.knttTk" in _src("ket-noi/18a-ket-noi-tai-khoan.js")


def test_kha_nang_tach_khoi_trang_thai():
    src = _src("ket-noi/18a-ket-noi-tai-khoan.js")
    ham = _ham(src, "knKhaNang")
    assert "Khả năng được nền tảng hỗ trợ" in ham
    assert "KHÔNG phải trạng thái tài khoản" in ham
    assert "<details" in ham, "dải khả năng phải gập được, không chiếm chỗ"


# ------------------------------------------------------------------ giao diện: chạy thật bằng node

def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("máy không có node")
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


_NEN = r"""
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const state = { knMo: {} };
const document = { addEventListener() {}, querySelector() { return null; } };
const $ = () => null, $$ = () => [];
const hoSoAgent = { ds: [] };
const CHANNEL_LABEL = { zalo_personal: "Zalo cá nhân", facebook: "Facebook", webchat: "Web chat",
  zalo_oa: "Zalo OA", instagram: "Instagram", whatsapp: "WhatsApp" };
const KN_NUT = { quet_qr: "Quét QR", xac_minh: "Xác minh lại", bat_lai: "Bật lại" };
function srcBadge(ch) { return `<span class="src">${ch}</span>`; }
function goc_cong_khai() { return "https://vd.test"; }
function knttLuc(x) { return String(x); }
function knttThongKe() { return ""; }
class HTMLDetailsElement {}
"""


def _ham(src: str, ten: str) -> str:
    i = src.index(f"function {ten}(")
    j = src.index("\n}\n", i) + 3
    return src[i:j]


def _ma_18a() -> str:
    src = _src("ket-noi/18a-ket-noi-tai-khoan.js")
    hang = "\n".join(src[src.index(f"const {t} ="):src.index(";\n", src.index(f"const {t} =")) + 2]
                     for t in ("KENH_META", "KN_ADAPTER_DA_GO", "ACCOUNT_STATUS_LABEL",
                               "KN_TT_TAM", "KN_NHAN_TT_MAC_DINH", "GOI_Y_LOI"))
    ham = "\n".join(_ham(src, t) for t in (
        "knLaLegacyDaGo", "callbackTheoKenh", "connectionCallback", "htmlToken", "oTokenDaHien",
        "knMo", "knTrangThai", "knCanQuetQrZalo", "knPillTT", "knBadgeKenh", "knViecDeDoc",
        "knLoiDeDoc", "knNhomNut", "knKhaNang", "knNangCaoTaiKhoan", "knMenuMuc",
        "knDongTaiKhoan", "knChiTietTaiKhoan", "lyDoKetNoi"))
    return _NEN + hang + "\n" + ham


def _ma_18() -> str:
    src = _src("ket-noi/18-ket-noi-kenh.js")
    hang = "\n".join(src[src.index(f"const {t} ="):src.index(";\n", src.index(f"const {t} =")) + 2]
                     for t in ("KN_DK_NHAN", "KN_NHOM_NEN_TANG", "KN_NEN_TANG_THEM"))
    ham = "\n".join(_ham(src, t) for t in (
        "knCanXuLy", "knVeThietLapNenTang", "knKiemDieuKienNenTang", "knVeChonNenTang"))
    kn_mo = _ham(_src("ket-noi/18a-ket-noi-tai-khoan.js"), "knMo")
    return _NEN + 'const ADAPTER_KENH_CU = new Set(["zalocrm", "chatwoot"]);\n' + kn_mo + "\n" + hang + "\n" + ham


def test_dong_tai_khoan_mot_trang_thai_va_nhom_nut():
    ma = _ma_18a() + r"""
    const tk = { id: "a1", channel: "zalo_personal", display_name: "Zalo Lan", status: "degraded",
                 external_account_id: "84901", agent_bat: true };
    state.knSucKhoe = { a1: { trang_thai: "loi", nhan_trang_thai: "Mất kết nối dịch vụ Sidecar",
      muc: "do", canh_bao: false, viec: "Mất kết nối dịch vụ Sidecar Zalo.", hanh_dong: "xac_minh",
      giai_thich: { ma: "provider.unreachable", tieu_de: "Không liên lạc được với nền tảng",
        nguyen_nhan: "Sidecar chưa chạy.", cach_sua: "Bật sidecar.", ly_do_goc: "ECONNREFUSED" } } };
    const dongLoi = knDongTaiKhoan(tk);
    const chiTietLoi = knChiTietTaiKhoan(tk);

    const tkHetPhien = { ...tk, id: "a2", status: "reauth_required" };
    state.knSucKhoe.a2 = { trang_thai: "can_xac_thuc", nhan_trang_thai: "Cần xác thực lại phiên đăng nhập",
      muc: "do", canh_bao: false, viec: "Phiên Zalo đã hết.", hanh_dong: "quet_qr",
      giai_thich: { ma: "zalo_personal.can_quet_lai", tieu_de: "Cần xác thực lại phiên đăng nhập",
        nguyen_nhan: "Phiên hết hạn.", cach_sua: "Bấm Quét QR.", ly_do_goc: "zpw_sek" } };
    const dongHetPhien = knDongTaiKhoan(tkHetPhien);
    const chiTietHetPhien = knChiTietTaiKhoan(tkHetPhien);

    const tkMang = { ...tk, id: "a3", status: "degraded" };
    state.knSucKhoe.a3 = { trang_thai: "loi", nhan_trang_thai: "Mất kết nối mạng, đang kết nối lại",
      muc: "vang", canh_bao: false, viec: "Đang kết nối lại.", hanh_dong: "xac_minh", giai_thich: null };
    const dongMang = knDongTaiKhoan(tkMang);

    state.knSucKhoe = {};
    const dongTam = knDongTaiKhoan({ ...tk, status: "disabled" });
    const legacy = { id: "lg1", channel: "zalocrm", display_name: "Zalo cũ", status: "disabled",
                     external_account_id: "old", has_credentials: false, is_legacy: true };
    const dongLegacy = knDongTaiKhoan(legacy);
    const chiTietLegacy = knChiTietTaiKhoan(legacy);
    console.log(JSON.stringify({ dongLoi, chiTietLoi, dongHetPhien, chiTietHetPhien,
                                 dongMang, dongTam, dongLegacy, chiTietLegacy }));
    """
    d = _node(ma)
    dong_loi, chi_tiet_loi = d["dongLoi"], d["chiTietLoi"]
    dong_het, chi_tiet_het = d["dongHetPhien"], d["chiTietHetPhien"]
    dong_mang, dong_tam = d["dongMang"], d["dongTam"]
    dong_legacy, chi_tiet_legacy = d["dongLegacy"], d["chiTietLegacy"]
    # Bảng thống nhất: MỘT nhãn trạng thái trên dòng, không hiện "Sẵn sàng" hay mã thô.
    assert dong_loi.count('class="knh-tt knh-tt--') == 1 and "Mất kết nối dịch vụ Sidecar" in dong_loi
    assert "Sẵn sàng" not in dong_loi
    assert "provider.unreachable" not in dong_loi and "ECONNREFUSED" not in dong_loi
    assert 'data-kn-chitiet="a1"' in dong_loi
    # Lỗi sidecar / mất mạng / tạm ngắt KHÔNG được hiện nút Quét QR; chỉ cần xác thực lại mới hiện.
    assert 'data-qr="a1"' not in dong_loi and 'data-qr="a1"' not in chi_tiet_loi
    assert 'data-qr="a3"' not in dong_mang and "knh-tt--canh-bao" in dong_mang
    assert 'data-qr="a2"' in dong_het and 'data-qr="a2"' in chi_tiet_het
    # Chi tiết tài khoản: lời giải thích ở phần chính, mã thô chỉ trong Chi tiết nâng cao.
    chinh = chi_tiet_loi[:chi_tiet_loi.index("Chi tiết nâng cao")]
    assert chinh.count('class="knh-tt knh-tt--') == 1 and "Mất kết nối dịch vụ Sidecar" in chinh
    assert "Không liên lạc được với nền tảng" in chinh and "Bật sidecar." in chinh
    assert "provider.unreachable" not in chinh and "ECONNREFUSED" not in chinh
    nang_cao = chi_tiet_loi[chi_tiet_loi.index("Chi tiết nâng cao"):]
    assert "provider.unreachable" in nang_cao and "ECONNREFUSED" in nang_cao
    # Đủ bốn nhóm theo mục đích ở tài khoản cần xác thực lại; Xoá chỉ nằm trong nhóm nguy hiểm.
    for nhom in ("Kết nối", "Kiểm tra", "Điều khiển AI", "Quản lý tài khoản"):
        assert f'<span class="knh-nhom__ten">{nhom}</span>' in chi_tiet_het
    nguy = chi_tiet_loi[chi_tiet_loi.index("knh-nhom--nguy"):]
    assert "data-xoa-tk=" in nguy and "data-disable=" in nguy
    assert "data-xoa-tk=" not in chi_tiet_loi[:chi_tiet_loi.index("knh-nhom--nguy")]
    # Fallback khi sức khoẻ chưa về: vẫn MỘT nhãn, tạm ngắt có nút Bật lại, không Quét QR.
    assert "Tạm ngắt" in dong_tam and 'data-kn-lam="bat_lai"' in dong_tam and "data-disable=" not in dong_tam
    assert "data-qr=" not in dong_tam
    # Adapter cũ đã gỡ ở TECH-04: không cho bật lại / kiểm tra / quét QR.
    for html_cu in (dong_legacy, chi_tiet_legacy):
        assert 'data-kn-lam="bat_lai"' not in html_cu
        assert "data-verify=" not in html_cu and "data-qr=" not in html_cu


def test_kenh_chua_noi_gon_mot_dong_kem_nut():
    ma = _ma_18() + r"""
    state.knDangNhap = { meta: false, zalo_oa: true };
    state.knDieuKien = [{ ten: "Ứng dụng Meta", muc: "vang", viec: "Chưa khai ứng dụng Meta trong .env" }];
    console.log(JSON.stringify({
      html: knVeChonNenTang("facebook"),
      fb: knKiemDieuKienNenTang("facebook"),
      oa: knKiemDieuKienNenTang("zalo_oa"),
    }));
    """
    d = _node(ma)
    h = d["html"]
    assert h.count('data-kn-chon-nt="') == 7, "bảy nền tảng native, tính cả Telegram"
    for ma_kenh in ("zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp", "webchat", "telegram"):
        assert f'data-kn-chon-nt="{ma_kenh}"' in h
    assert "Thiếu điều kiện" in h and "channel-card" not in h
    assert d["fb"]["chan"] and "Chưa khai ứng dụng Meta" in d["fb"]["chan"][0]
    assert d["oa"]["chan"] == []


def test_can_xu_ly_loai_tru_tam_ngat_va_legacy_da_go():
    ma = _ma_18() + r"""
    console.log(JSON.stringify({
      hoatDong: knCanXuLy({ channel: "facebook", trang_thai: "hoat_dong", canh_bao: false }),
      canhBao: knCanXuLy({ channel: "facebook", trang_thai: "hoat_dong", canh_bao: true }),
      loi: knCanXuLy({ channel: "zalo_personal", trang_thai: "loi", canh_bao: false }),
      tamNgat: knCanXuLy({ channel: "webchat", trang_thai: "tam_ngat", canh_bao: false }),
      legacy: knCanXuLy({ channel: "zalocrm", trang_thai: "loi", canh_bao: false }),
    }));
    """
    d = _node(ma)
    assert d["hoatDong"] is False and d["tamNgat"] is False and d["legacy"] is False
    assert d["canhBao"] is True and d["loi"] is True


def test_thiet_lap_nen_tang_thu_gon_mac_dinh():
    ma = _ma_18() + r"""
    const html = knVeThietLapNenTang([
      { ten: "Địa chỉ công khai", muc: "xanh", viec: "Đang dùng HTTPS." },
      { ten: "Ứng dụng Meta", muc: "vang", viec: "Chưa khai META_APP_ID." },
    ]);
    console.log(JSON.stringify(html));
    """
    h = _node(ma)
    assert "Thiết lập nền tảng" in h and "1/2 sẵn sàng" in h
    assert 'data-sla-tip' in h
    assert '<details class="kn-tlnt" data-kn-mo="dieukien">' in h, "phải thu gọn mặc định (không có thuộc tính open)"


def test_ly_do_ket_noi_noi_loi_truoc_ma_sau():
    ma = _ma_18a() + r"""
    console.log(JSON.stringify([
      lyDoKetNoi({ code: "provider.unauthorized", detail: { ly_do: "Invalid secret key" } }),
      lyDoKetNoi({}),
    ]));
    """
    a, b = _node(ma)
    assert a.startswith("Nền tảng từ chối") and a.endswith("(mã: provider.unauthorized)")
    assert "Invalid secret key" in a and b


def test_ly_do_ket_noi_o_cap_tep_khong_long():
    """Hàm lồng trong loadKetNoi gọi từ form thêm kênh là ReferenceError."""
    src = _src("ket-noi/18a-ket-noi-tai-khoan.js")
    assert re.search(r"^function lyDoKetNoi\(", src, re.M)
    assert "function lyDoKetNoi" not in _ham(src, "loadKetNoi")


# ------------------------------------------------------------------ thao tác nguy hiểm hỏi trước

def _khoi(src: str, dau: str, dai: int = 1600) -> str:
    i = src.index(dau)
    return src[i:i + dai]


@pytest.mark.parametrize("dau,goi", [
    ('closest("[data-disable]")', "/disable"),
    ('closest("[data-xoa-tk]")', 'method: "DELETE"'),
    ('closest("[data-agentbat]")', "/agent"),
    ('closest("[data-qr]")', "quetQR("),
])
def test_thao_tac_nguy_hiem_hoi_qua_hop_thoai_truoc_khi_goi(dau, goi):
    k = _khoi(_src("ket-noi/18a-ket-noi-tai-khoan.js"), dau, 2600)
    assert "hoiHop(" in k and k.index("hoiHop(") < k.index(goi), dau


def test_hop_thoai_noi_hau_qua():
    src = _src("ket-noi/18a-ket-noi-tai-khoan.js")
    ngat = _khoi(src, 'closest("[data-disable]")')
    assert "KHÔNG vào hệ thống" in ngat and "nguy_hiem: true" in ngat
    xoa = _khoi(src, 'closest("[data-xoa-tk]")', 2400)
    assert "KHÔNG khôi phục được" in xoa and "nguy_hiem: true" in xoa


def test_khu_ket_noi_khong_con_confirm_cua_trinh_duyet():
    for ten in ("ket-noi/18-ket-noi-kenh.js", "ket-noi/18a-ket-noi-tai-khoan.js", "ket-noi/22-ket-noi-tich-hop.js",
                "ket-noi/22b-ket-noi-lich-su.js"):
        ma = re.sub(r"/\*.*?\*/", "", _src(ten), flags=re.S)
        assert not re.search(r"(?<![\w.])confirm\(", ma), ten


def test_khong_dung_lai_luoi_khi_khong_doi():
    """Dựng lại mỗi 6 giây là đóng menu / ô chọn đang mở và đóng `<details>` vừa mở."""
    src = _src("ket-noi/18a-ket-noi-tai-khoan.js")
    than = _ham(src, "loadKetNoi")
    assert "if (luoi._knHtml === html) return;" in than
    assert than.index("luoi._knHtml === html") < than.index("luoi.innerHTML = html")
    assert "if (o._knHtml === html) return;" in _ham(src, "knVeLaiChiTiet")
    assert 'document.addEventListener("toggle"' in src


# ------------------------------------------------------------------ lịch sử

def test_lich_su_loc_o_may_chu():
    src = _src("ket-noi/22b-ket-noi-lich-su.js")
    assert "/ket-noi/lich-su?" in src and 'q.set("dich_vu"' in src and 'q.set("tu"' in src
    assert "/dong-thoi-gian?" in src and 'q.set("loai"' in src
    import inspect

    from agent import ket_noi_tich_hop as kn
    nguon = inspect.getsource(kn.doc_lich_su)
    assert "sua_luc >= ${}" in nguon and "account_id = ${}" in nguon


def test_dong_thoi_gian_chi_lay_lan_doi_trang_thai():
    import inspect

    from agent import ket_noi_tich_hop as kn
    nguon = inspect.getsource(kn.dong_thoi_gian) + inspect.getsource(kn._doc_nguon_dong_thoi_gian)
    assert "IS DISTINCT FROM status" in nguon, "nhịp tim sidecar sẽ chôn dòng mất kết nối"


# ------------------------------------------------------------------ Telegram

def test_cua_so_them_tai_khoan_co_telegram_va_khong_doi_dieu_kien_nao():
    """Telegram là kênh nối được ngay: không được vướng điều kiện của kênh khác."""
    ma = _ma_18() + r"""
    // Máy chưa khai ứng dụng Meta/Zalo OA và chưa có địa chỉ công khai.
    state.knDangNhap = { meta: false, zalo_oa: false };
    state.knDieuKien = [{ ten: "Địa chỉ công khai", muc: "do", viec: "chưa có tunnel" }];
    console.log(JSON.stringify({ tele: knKiemDieuKienNenTang("telegram"),
      fb: knKiemDieuKienNenTang("facebook"), the: knVeChonNenTang("telegram") }));
    """
    d = _node(ma)
    assert d["tele"] == {"chan": [], "luuY": [], "quaCong": False, "mayChu": False}
    assert d["fb"]["chan"], "Facebook thì vẫn phải chặn khi chưa khai ứng dụng Meta"
    assert any("xét duyệt" in c for c in d["fb"]["luuY"]), "phải nói trước chuyện Meta xét duyệt"
    assert 'data-kn-chon-nt="telegram"' in d["the"] and "BotFather" in d["the"]


def test_tai_khoan_telegram_co_nut_dan_token_moi_con_kenh_khac_thi_khong():
    """
    Token bị thu hồi là kiểu hỏng duy nhất buộc người dùng tự sửa. Không có
    nút này thì cách sửa duy nhất là xoá tài khoản — mất liên kết hội thoại.
    """
    ma = _ma_18a() + r"""
    const tele = { id: "t1", channel: "telegram", display_name: "Bot CSKH", status: "reauth_required",
                   external_account_id: "123" };
    state.knSucKhoe = { t1: { trang_thai: "can_xac_thuc", nhan_trang_thai: "Cần xác thực lại" } };
    const zalo = { id: "z1", channel: "zalo_personal", display_name: "Zalo", status: "active",
                   external_account_id: "84" };
    console.log(JSON.stringify({ menu: knMenuMuc(tele, knTrangThai(tele)),
      chiTiet: knChiTietTaiKhoan(tele), khac: knMenuMuc(zalo, knTrangThai(zalo)) }));
    """
    d = _node(ma)
    assert 'data-kn-doi-token="t1"' in d["menu"] and "Dán bot token mới" in d["menu"]
    assert 'btn--primary" data-kn-doi-token="t1"' in d["chiTiet"], "đang hỏng thì nút sửa phải nổi"
    assert "data-kn-doi-token" not in d["khac"]


def test_noi_telegram_luu_token_roi_kiem_ngay():
    src = _src("ket-noi/18-ket-noi-kenh.js")
    noi, doi = _ham(src, "knNoiTelegram"), _ham(src, "knDoiTokenTelegram")
    assert 'channel: "telegram"' in noi and "return knKiemTelegram(id)" in noi
    assert "/credentials" in doi and '"PUT"' in doi and "knKiemTelegram(id)" in doi
    # Ô token là ô mật khẩu: không hiện trên màn hình, không vào lịch sử gõ.
    assert 'name: "bot_token", label: "Bot token", type: "password"' in src
    assert 'kenh === "telegram"' in _ham(src, "knBatDauKetNoi")


# ------------------------------------------------------------------ trình hướng dẫn nối kênh

def _ma_18_noi() -> str:
    src = _src("ket-noi/18-ket-noi-kenh.js")
    hang = "\n".join(src[src.index(f"const {t} ="):src.index(";\n", src.index(f"const {t} =")) + 2]
                     for t in ("KN_DK_NHAN", "KN_O_TOKEN_TELEGRAM", "KN_O_NHAP", "KN_NHOM_NEN_TANG",
                               "KN_NEN_TANG_THEM"))
    ham = "\n".join(_ham(src, t) for t in (
        "knBiMat", "knKiemDieuKienNenTang", "knVeChonNenTang", "knVeO", "knVeBuocNoi"))
    # `_ham` cắt từ chữ `function`, nên hàm async phải trả lại chữ `async`.
    ham_cho = "\n".join("async " + _ham(src, t) for t in (
        "knKiemTelegram", "knNoiTelegram", "knNoiWhatsApp"))
    return _NEN + hang + "\n" + ham + "\n" + ham_cho


def test_chon_kenh_chia_hai_nhom_kenh_noi_ngay_dung_truoc():
    """
    Người mới không biết kênh nào làm xong trong hai phút, kênh nào phải chờ
    Meta duyệt cả tuần. Bảy thẻ ngang hàng là để họ tự đoán — và họ chọn
    Facebook trước, kẹt ở đó, tưởng cả hệ thống khó dùng.
    """
    ma = _ma_18_noi() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    console.log(JSON.stringify({ h: knVeChonNenTang(), ds: KN_NEN_TANG_THEM }));
    """
    d = _node(ma)
    h = d["h"]
    assert h.index("Nối ngay") < h.index('data-kn-chon-nt="telegram"') < h.index("Cần thiết lập trước")
    for ngay in ("telegram", "webchat", "zalo_personal"):
        assert h.index(f'data-kn-chon-nt="{ngay}"') < h.index("Cần thiết lập trước"), ngay
    for sau in ("facebook", "instagram", "zalo_oa", "whatsapp"):
        assert h.index(f'data-kn-chon-nt="{sau}"') > h.index("Cần thiết lập trước"), sau
    # Mỗi kênh tự nói: làm mấy bước, và nút cuối tên là gì.
    for p in d["ds"]:
        assert p["nut"] and len(p["buoc"]) >= 2, p["ma"]
        assert p["nhom"] in ("ngay", "thiet_lap"), p["ma"]


def test_buoc_hai_moi_kenh_co_huong_dan_va_dung_o_can_nhap():
    ma = _ma_18_noi() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    const ra = {};
    for (const p of KN_NEN_TANG_THEM) ra[p.ma] = knVeBuocNoi(p.ma);
    console.log(JSON.stringify(ra));
    """
    d = _node(ma)

    def o_nhap(html: str) -> set[str]:
        return set(re.findall(r'<(?:input|textarea)[^>]* name="([a-z_]+)"', html))

    assert o_nhap(d["telegram"]) == {"ten", "bot_token"}
    assert o_nhap(d["webchat"]) == {"ten", "web"}
    assert o_nhap(d["zalo_personal"]) == {"ten"}
    assert o_nhap(d["whatsapp"]) == {"ten", "external_account_id", "access_token", "app_secret",
                                     "verify_token"}
    # Kênh đăng nhập: không ô nào — hệ thống tự lấy token, không bắt người dán.
    for dang_nhap in ("facebook", "instagram", "zalo_oa"):
        assert o_nhap(d[dang_nhap]) == set(), dang_nhap
    for ma_kenh, html in d.items():
        assert html.count("<li>") >= 2, f"{ma_kenh}: phải có các bước đánh số"
    # Khoá bí mật là ô mật khẩu; verify token do MÁY sinh sẵn, người không phải nghĩ ra.
    for ten in ("bot_token",):
        assert re.search(rf'<input type="password"[^>]* name="{ten}"', d["telegram"])
    for ten in ("access_token", "app_secret"):
        assert re.search(rf'<input type="password"[^>]* name="{ten}"', d["whatsapp"])
    assert re.search(r'name="verify_token"[^>]* value="[A-Za-z0-9_-]{16,}"', d["whatsapp"])


def test_thieu_dieu_kien_thi_buoc_hai_chi_duong_di_sua_khong_cho_nhap():
    """Trước đây chỉ có dòng chữ đỏ và nút Tiếp tục bị mờ — ngõ cụt, không nói đi đâu để sửa."""
    ma = _ma_18_noi() + r"""
    state.knDangNhap = { meta: false, zalo_oa: true };
    state.knDieuKien = [{ ten: "Ứng dụng Meta", muc: "vang", viec: "Chưa khai ứng dụng Meta" }];
    console.log(JSON.stringify({ fb: knVeBuocNoi("facebook"), tele: knVeBuocNoi("telegram") }));
    """
    d = _node(ma)
    assert "Chưa khai ứng dụng Meta" in d["fb"] and "data-kn-mo-thiet-lap" in d["fb"]
    assert "data-kn-mo-thiet-lap" not in d["tele"]


_GIA_API = r"""
const goi = [];
let xacMinh = [];
async function api(duong, tuy = {}) {
  goi.push([tuy.method || "GET", duong, tuy.body ? JSON.parse(tuy.body) : null]);
  if (duong === "/channel-accounts") return { id: "tk1" };
  if (duong.endsWith("/verify")) return xacMinh.shift();
  return null;
}
function lyDoKetNoi(kq) { return (kq.detail && kq.detail.ly_do) || kq.code || ""; }
"""


def test_dan_token_sai_roi_dan_lai_khong_de_lai_tai_khoan_thua():
    """
    Lần đầu dán nhầm token: tài khoản đã được tạo. Lần sửa mà lại TẠO nữa là
    danh sách có một bot chết nằm cạnh bot sống, và người dùng không biết cái
    nào là cái nào.
    """
    ma = _ma_18_noi() + _GIA_API + r"""
    (async () => {
      xacMinh = [{ ok: false, code: "provider.unauthorized", detail: { ly_do: "token sai" } },
                 { ok: true, detail: { username: "blanica_bot" } }];
      const l1 = await knNoiTelegram({ ten: "Bot", bot_token: " 1:sai " });
      const l2 = await knNoiTelegram({ ten: "Bot", bot_token: "2:dung" }, l1.id);
      console.log(JSON.stringify({ l1, l2, goi }));
    })();
    """
    d = _node(ma)
    assert d["l1"]["ok"] is False and d["l1"]["id"] == "tk1" and "token sai" in d["l1"]["tin"]
    assert d["l2"]["ok"] is True and "@blanica_bot" in d["l2"]["tin"]
    tao = [g for g in d["goi"] if g[0] == "POST" and g[1] == "/channel-accounts"]
    assert len(tao) == 1 and tao[0][2]["credentials"] == {"bot_token": "1:sai"}
    assert ["PUT", "/channel-accounts/tk1/credentials", {"credentials": {"bot_token": "2:dung"}}] in d["goi"]


def test_noi_whatsapp_trong_trinh_huong_dan_roi_kiem_ngay():
    """WhatsApp từng bị đẩy xuống form sáu ô dùng chung, nhãn ô còn nhắc tới Zalo và widget."""
    ma = _ma_18_noi() + _GIA_API + r"""
    (async () => {
      xacMinh = [{ ok: true, detail: {} }];
      const kq = await knNoiWhatsApp({ ten: "WA", external_account_id: " 1055 ", access_token: "tok",
                                       app_secret: "bi", verify_token: "vt" });
      console.log(JSON.stringify({ kq, goi }));
    })();
    """
    d = _node(ma)
    tao = d["goi"][0]
    assert tao[0] == "POST" and tao[2]["channel"] == "whatsapp" and tao[2]["external_account_id"] == "1055"
    assert tao[2]["credentials"] == {"access_token": "tok", "app_secret": "bi", "verify_token": "vt"}
    assert d["goi"][1][:2] == ["POST", "/channel-accounts/tk1/verify"] and d["kq"]["ok"] is True
    # Không còn đường vòng xuống form thủ công.
    src = _src("ket-noi/18-ket-noi-kenh.js")
    assert "connection-create" not in _ham(src, "knBatDauKetNoi")


def test_cua_so_noi_kenh_mot_cu_bam_la_sang_buoc_hai_va_loi_hien_tai_cho():
    src = _src("ket-noi/18-ket-noi-kenh.js")
    for o in ('id="knThemBuoc1"', 'id="knThemBuoc2"', 'id="knThemLui"', 'id="knThemLoi"',
              'id="knThemNoiDung"', 'id="knThemTiepTuc"'):
        assert o in HTML, o
    assert 'role="alert"' in HTML[HTML.index('id="knThemLoi"') - 120:HTML.index('id="knThemLoi"') + 120]
    # Lỗi khi nối KHÔNG đóng cửa sổ: đóng là mất hết thứ vừa gõ, phải dán lại từ đầu.
    gui = src[src.index('$("#knThemForm")?.addEventListener("submit"'):][:1800]
    assert "knBaoLoiNoi(" in gui and gui.index("knBaoLoiNoi(") < gui.index("knDongHopThem(")
    # Chưa có kênh nào: nút bắt đầu nằm ngay giữa màn hình, không phải đi tìm ở góc.
    assert "data-kn-mo-them" in _src("ket-noi/18a-ket-noi-tai-khoan.js")


def test_noi_telegram_xong_co_duong_nhan_thu_ngay():
    """
    "Đã nối" mới chỉ là token đúng. Người dùng tin kênh chạy khi tự nhắn một
    tin và thấy nó vào hộp thư — nên đưa luôn đường mở bot, khỏi đi tìm.
    """
    ma = _ma_18_noi() + _GIA_API + r"""
    (async () => {
      xacMinh = [{ ok: true, detail: { username: "blanica_bot" } }, { ok: true, detail: { username: "x\"><b" } }];
      const tot = await knNoiTelegram({ ten: "Bot", bot_token: "1:a" });
      const la = await knNoiTelegram({ ten: "Bot", bot_token: "1:a" });
      console.log(JSON.stringify({ tot, la }));
    })();
    """
    d = _node(ma)
    assert d["tot"]["username"] == "blanica_bot"
    assert d["la"]["username"] == "", "tên lạ không được thành đường link"
    khoi = _ham(_src("ket-noi/18-ket-noi-kenh.js"), "knBatDauKetNoi")
    assert "https://t.me/" in khoi and 'rel="noopener noreferrer"' in khoi


def test_dung_ung_dung_chung_thi_facebook_instagram_zalo_oa_la_kenh_noi_ngay():
    """
    Cửa hàng trên dịch vụ nhiều cửa hàng dùng ứng dụng của nhà cung cấp: chủ
    cửa hàng chỉ bấm đăng nhập. Vẫn xếp ba kênh ấy dưới "Cần thiết lập trước"
    và dặn "tự tạo ứng dụng Meta" là bảo họ đi làm một việc không tồn tại.
    """
    ma = _ma_18_noi() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    state.knQuaCong = { meta: true, zalo_oa: true };
    const chung = { h: knVeChonNenTang(), fb: knVeBuocNoi("facebook"), wa: knVeBuocNoi("whatsapp") };
    state.knQuaCong = { meta: false, zalo_oa: true };
    const rieng = { h: knVeChonNenTang(), fb: knVeBuocNoi("facebook") };
    state.knQuaCong = undefined;
    console.log(JSON.stringify({ chung, rieng, cu: knVeChonNenTang() }));
    """
    d = _node(ma)
    h = d["chung"]["h"]
    for ngay in ("facebook", "instagram", "zalo_oa"):
        assert h.index(f'data-kn-chon-nt="{ngay}"') < h.index("Cần thiết lập trước"), ngay
    # WhatsApp chưa dùng chung ứng dụng được: vẫn phải tự khai.
    assert h.index('data-kn-chon-nt="whatsapp"') > h.index("Cần thiết lập trước")
    assert "do chính cửa hàng tạo" not in d["chung"]["fb"]
    assert "do chính cửa hàng tạo" in d["chung"]["wa"]

    # Cửa hàng tự khai ứng dụng Meta riêng: Facebook về lại nhóm cần thiết lập.
    h2 = d["rieng"]["h"]
    assert h2.index('data-kn-chon-nt="facebook"') > h2.index("Cần thiết lập trước")
    assert h2.index('data-kn-chon-nt="zalo_oa"') < h2.index("Cần thiết lập trước")
    assert "do chính cửa hàng tạo" in d["rieng"]["fb"]
    # Máy chủ cũ không gửi `qua_cong`: giữ nguyên cách xếp trước đây.
    assert d["cu"].index('data-kn-chon-nt="facebook"') > d["cu"].index("Cần thiết lập trước")


def test_man_ket_noi_doc_co_qua_cong_tu_may_chu():
    src = _src("ket-noi/18-ket-noi-kenh.js")
    assert "state.knQuaCong = d.qua_cong || {}" in src


# ------------------------------------------------------------------ cửa sổ nối kênh không tự xoá thứ đang gõ

# DOM giả vừa đủ: đếm số lần `innerHTML` bị gán (= số lần vẽ lại) và dựng lại
# các ô nhập từ HTML, để thấy được việc vẽ lại xoá mất thứ người dùng đã gõ.
_DOM_GIA = r"""
const _pt = {};
function _moi(id) {
  const o = { id, hidden: false, disabled: false, textContent: "", _html: "", soLanVe: 0, o_nhap: [],
    classList: { contains: () => false, add() {}, remove() {} }, focus() {} };
  Object.defineProperty(o, "innerHTML", { get() { return o._html; }, set(h) {
    o._html = h; o.soLanVe += 1;
    o.o_nhap = [...h.matchAll(/<input[^>]* name="([a-z_]+)"[^>]* value="([^"]*)"/g)]
      .map((m) => ({ name: m[1], value: m[2], focus() {} }));
  } });
  return o;
}
const $ = (s) => ((!s.startsWith("#") || s.includes(" ")) ? null : (_pt[s] ||= _moi(s)));
const $$ = (s) => (s === "#knThemNoiDung input" ? $("#knThemNoiDung").o_nhap : []);
"""


def _ma_hop_them() -> str:
    src = _src("ket-noi/18-ket-noi-kenh.js")
    nen = _ma_18_noi().replace("const $ = () => null, $$ = () => [];", _DOM_GIA)
    assert _DOM_GIA in nen, "khung DOM giả không cắm được vào _NEN"
    bien = 'let knNenTangChon = "", knNoiDo = "", knNoiDoKenh = "", knBuoc2DaVe = "";\n'
    return nen + bien + "\n".join(_ham(src, t) for t in (
        "knBaoLoiNoi", "knDauBuoc2", "knVeHopThem", "knLamMoiHopThem", "knNhoTaiKhoanDo",
        "knChonNenTang"))


def test_vong_lam_moi_khong_xoa_chu_dang_go_va_loi_trong_cua_so_noi_kenh():
    """
    Vòng làm mới chạy 6 giây một lần và từng gán lại `innerHTML` của bước 2:
    token đang gõ dở biến mất, thông báo lỗi sau khi bấm nút sống được vài
    chục mili giây, verify token của WhatsApp đổi sau mỗi lượt — chuỗi người
    dùng chép sang Meta khác chuỗi đã lưu. Bắt được bằng cách bấm thật trên
    trình duyệt (25.12.2026), không test nào trước đó thấy.
    """
    ma = _ma_hop_them() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    knChonNenTang("whatsapp");
    const o = $("#knThemNoiDung");
    const lay = (ten) => o.o_nhap.find((x) => x.name === ten).value;
    const vt = lay("verify_token");
    o.o_nhap.find((x) => x.name === "access_token").value = "dang-go-do";
    knBaoLoiNoi("Meta chưa nhận token");
    knLamMoiHopThem(); knLamMoiHopThem();
    const yen = { ve: o.soLanVe, tok: lay("access_token"), vt: lay("verify_token"),
                  loi: $("#knThemLoi").textContent, an: $("#knThemLoi").hidden };
    // Điều kiện đổi giữa chừng (địa chỉ công khai rớt): phải vẽ lại để báo,
    // nhưng vẫn không được làm mất thứ đã gõ.
    state.knDieuKien = [{ ten: "Địa chỉ công khai", muc: "vang", viec: "chưa có HTTPS" }];
    knLamMoiHopThem();
    const doi = { ve: o.soLanVe, tok: lay("access_token"), vt: lay("verify_token"),
                  loi: $("#knThemLoi").textContent, co_bao: o.innerHTML.includes("chưa có HTTPS") };
    console.log(JSON.stringify({ vt, yen, doi }));
    """
    d = _node(ma)
    assert d["yen"] == {"ve": 1, "tok": "dang-go-do", "vt": d["vt"],
                        "loi": "Meta chưa nhận token", "an": False}
    assert d["doi"] == {"ve": 2, "tok": "dang-go-do", "vt": d["vt"],
                        "loi": "Meta chưa nhận token", "co_bao": True}
    # Chốt nằm trên ĐƯỜNG THẬT: vòng làm mới gọi hàm biết giữ, không gọi hàm vẽ thẳng.
    src = _src("ket-noi/18-ket-noi-kenh.js")
    lam_moi = src[src.index("if ($(\"#knThemHop\") && !$(\"#knThemHop\").classList.contains(\"is-off\")) {"):][:160]
    assert "knLamMoiHopThem()" in lam_moi and "knVeHopThem()" not in lam_moi


def test_quay_lai_roi_chon_lai_dung_kenh_thi_sua_tai_khoan_dang_do():
    """
    Nối hỏng → "← Chọn kênh khác" → chọn lại đúng kênh ấy → thử lại từng TẠO
    thêm một tài khoản: danh sách có hai "Telegram CSKH" hỏng nằm cạnh nhau.
    """
    ma = _ma_hop_them() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    state.knTaiKhoan = [{ id: "tk1" }];
    const ra = {};
    knChonNenTang("telegram"); knNhoTaiKhoanDo("telegram", "tk1");
    knChonNenTang(""); knChonNenTang("telegram");
    ra.chon_lai = knNoiDo;
    knChonNenTang("whatsapp");
    ra.kenh_khac = knNoiDo;
    // Tài khoản dở đã bị xoá khỏi danh sách: sửa nó là PUT vào hư không.
    knChonNenTang("telegram"); knNhoTaiKhoanDo("telegram", "tk1");
    state.knTaiKhoan = [];
    knChonNenTang(""); knChonNenTang("telegram");
    ra.da_xoa = knNoiDo;
    knNhoTaiKhoanDo("telegram", "tk2"); knNhoTaiKhoanDo("", "");
    ra.sau_khi_xong = knNoiDo;
    console.log(JSON.stringify(ra));
    """
    d = _node(ma)
    assert d == {"chon_lai": "tk1", "kenh_khac": "", "da_xoa": "", "sau_khi_xong": ""}
    src = _src("ket-noi/18-ket-noi-kenh.js")
    gui = src[src.index('$("#knThemForm")?.addEventListener("submit"'):][:1800]
    assert "knNhoTaiKhoanDo(kenh, kq.id || knNoiDo)" in gui and 'knNhoTaiKhoanDo("", "")' in gui


# ------------------------------------------------------------------ lời giải thích đúng theo kênh

@pytest.mark.parametrize("ma", ["provider.unauthorized", "provider.token_expired", "reauth_required"])
def test_whatsapp_sai_token_duoc_chi_di_dan_lai_khong_phai_dang_nhap_facebook(ma):
    """WhatsApp nối bằng token dán tay — đăng nhập Facebook không cấp token mới cho nó."""
    g = gtl.tra(ma, kenh="whatsapp")
    assert "đăng nhập facebook" not in g.cach_sua.lower()
    assert "access token" in g.cach_sua.lower()
    # Trang Facebook thì vẫn đăng nhập lại.
    assert "Đăng nhập Facebook" in gtl.tra(ma, kenh="facebook").cach_sua


@pytest.mark.parametrize("kenh", ["telegram", "facebook", "whatsapp", "zalo_oa", "webchat", ""])
def test_khong_lien_lac_duoc_khong_do_cho_sidecar_o_kenh_khong_dung_sidecar(kenh):
    """Chỉ Zalo cá nhân đi qua sidecar. Bảo người nối Telegram đi kiểm sidecar là chỉ sai đường."""
    g = gtl.tra("provider.unreachable", kenh=kenh)
    assert "sidecar" not in f"{g.tieu_de} {g.nguyen_nhan} {g.cach_sua}".lower(), kenh
    zalo = gtl.tra("provider.unreachable", kenh="zalo_personal")
    assert "sidecar" in zalo.nguyen_nhan.lower() and "sidecar" in zalo.cach_sua.lower()


def test_ly_do_goc_khong_phai_la_chinh_cai_ma():
    """
    Adapter trả `provider.unauthorized` không kèm lời nào thì sổ sức khoẻ ghi
    mã vào chỗ lý do, và màn hình in "Lý do gốc từ nền tảng: provider.
    unauthorized" — nền tảng chưa từng nói câu ấy.
    """
    g = gtl.giai_thich("provider.unauthorized", kenh="whatsapp", ly_do=" provider.unauthorized ")
    assert g["ma"] == "provider.unauthorized" and g["ly_do_goc"] is None
    that = gtl.giai_thich("provider.unauthorized", kenh="whatsapp", ly_do="Invalid OAuth access token")
    assert that["ly_do_goc"] == "Invalid OAuth access token"


def test_cau_mot_dong_cho_chuong_va_toast_noi_loi_truoc_ma_sau():
    """Chuông và toast chỉ có một dòng: phải là lời + việc cần làm, mã nằm cuối cho người hỗ trợ."""
    c = gtl.cau_cho_nguoi("provider.unauthorized", kenh="whatsapp")
    assert c.endswith("(mã: provider.unauthorized)") and not c.startswith("provider.")
    assert "access token" in c.lower()
    # Lý do thật của nền tảng thì giữ; lý do chỉ là cái mã thì không lặp lại.
    assert "Invalid OAuth" in gtl.cau_cho_nguoi(
        "provider.unauthorized", kenh="facebook", ly_do="Invalid OAuth access token")
    assert gtl.cau_cho_nguoi("provider.unauthorized", kenh="telegram",
                             ly_do="provider.unauthorized").count("provider.unauthorized") == 1
    # Mã không có trong bảng: giữ lời gốc, không bịa ra lời giải thích.
    assert gtl.cau_cho_nguoi("hoan_toan_la", ly_do="lời gốc") == "lời gốc (mã: hoan_toan_la)"
    assert gtl.cau_cho_nguoi("", ly_do="") == ""


def test_huong_dan_xac_thuc_lai_rieng_tung_kenh():
    """Gợi ý dùng chung "xác thực lại hoặc quét QR" bảo người nối Telegram đi tìm một mã QR không có."""
    assert "QR" in gtl.huong_dan_xac_thuc("zalo_personal")
    for kenh, can in (("telegram", "bot token"), ("whatsapp", "access token"),
                      ("facebook", "Đăng nhập Facebook"), ("instagram", "Đăng nhập Facebook"),
                      ("zalo_oa", "Zalo OA")):
        cau = gtl.huong_dan_xac_thuc(kenh)
        assert can.lower() in cau.lower() and "QR" not in cau, kenh
    assert gtl.huong_dan_xac_thuc("kenh_la").strip()


# ------------------------------------------------------------------ qua cổng: thẻ tài khoản không bảo tự khai webhook

def test_qua_cong_thi_the_tai_khoan_khong_bao_khai_webhook_ve_ten_mien_cua_hang():
    """
    Cửa hàng dùng ứng dụng của nhà cung cấp: địa chỉ webhook của ứng dụng là
    của CỔNG. Thẻ tài khoản vẫn in "Callback URL" theo tên miền cửa hàng kèm
    nút "Xem verify token" là mời chủ cửa hàng đi khai lại webhook của ứng
    dụng chung — làm thật thì cắt tin của mọi cửa hàng khác.
    """
    ma = _ma_18a() + r"""
    const tk = (kenh) => ({ id: "a-" + kenh, channel: kenh, display_name: kenh, status: "active",
                            external_account_id: "1" });
    const t = { url_webhook: "https://vd.test/webhook/native/rieng", kiem: null, webhook: {} };
    const p = { ma: "x", webhook: { xac_minh: "Dán verify token vào Meta", su_kien: ["messages"], thong_ke: {} } };
    const ve = (kenh) => knNangCaoTaiKhoan(tk(kenh), {}, t, p);
    state.knQuaCong = { meta: true, zalo_oa: true };
    const chung = Object.fromEntries(["facebook", "instagram", "zalo_oa", "whatsapp"].map((k) => [k, ve(k)]));
    state.knQuaCong = { meta: false, zalo_oa: false };
    const rieng = { facebook: ve("facebook"), zalo_oa: ve("zalo_oa") };
    state.knQuaCong = undefined;
    console.log(JSON.stringify({ chung, rieng, cu: ve("facebook") }));
    """
    d = _node(ma)
    for kenh in ("facebook", "instagram", "zalo_oa"):
        h = d["chung"][kenh]
        assert "Do nhà cung cấp dịch vụ quản lý" in h, kenh
        assert "Callback URL" not in h and "vd.test" not in h, kenh
        assert "data-verifytoken-kenh" not in h and "Dán verify token" not in h, kenh
    # WhatsApp CHƯA dùng chung ứng dụng: vẫn tự khai, nên vẫn phải thấy đủ.
    wa = d["chung"]["whatsapp"]
    assert "Callback URL" in wa and "data-verifytoken-kenh" in wa and "nhà cung cấp dịch vụ" not in wa
    # Tự khai ứng dụng riêng, hoặc máy chủ cũ không gửi `qua_cong`: giữ nguyên.
    for h in (d["rieng"]["facebook"], d["cu"]):
        assert "Callback URL" in h and "data-verifytoken-kenh" in h
    assert "Callback URL" in d["rieng"]["zalo_oa"]


# ------------------------------------------------------------------ WhatsApp: đường dán lại token

def test_whatsapp_can_xac_thuc_co_nut_dan_lai_token_khong_phai_ket_noi_lai_meta():
    ma = _ma_18a() + r"""
    const tk = (kenh) => ({ id: "x-" + kenh, channel: kenh, display_name: kenh, status: "reauth_required",
                            external_account_id: "1" });
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knSucKhoe = Object.fromEntries(["whatsapp", "facebook"].map((k) =>
      ["x-" + k, { trang_thai: "can_xac_thuc", nhan_trang_thai: "Cần xác thực lại" }]));
    const ra = {};
    for (const k of ["whatsapp", "facebook"]) {
      ra[k] = { menu: knMenuMuc(tk(k), knTrangThai(tk(k))), chiTiet: knChiTietTaiKhoan(tk(k)) };
    }
    state.knSucKhoe = { "x-whatsapp": { trang_thai: "hoat_dong", nhan_trang_thai: "Hoạt động" } };
    ra.khoe = knChiTietTaiKhoan({ ...tk("whatsapp"), status: "active" });
    console.log(JSON.stringify(ra));
    """
    d = _node(ma)
    for cho in ("menu", "chiTiet"):
        wa, fb = d["whatsapp"][cho], d["facebook"][cho]
        assert 'data-kn-doi-khoa-wa="x-whatsapp"' in wa and "Dán lại access token" in wa, cho
        assert "data-kn-ket-noi-lai" not in wa, "đăng nhập Facebook không cấp token cho WhatsApp"
        assert 'data-kn-ket-noi-lai="meta"' in fb and "data-kn-doi-khoa-wa" not in fb, cho
    assert 'btn--primary" data-kn-doi-khoa-wa="x-whatsapp"' in d["whatsapp"]["chiTiet"]
    # Đang chạy tốt vẫn đổi được token (token tạm sắp hết), nhưng nút không nổi.
    assert 'data-kn-doi-khoa-wa="x-whatsapp"' in d["khoe"]
    assert 'btn--primary" data-kn-doi-khoa-wa' not in d["khoe"]


def test_dan_lai_token_whatsapp_giu_phan_con_lai_va_doc_ket_qua_kiem():
    """
    Hai chỗ dễ sai: (1) PUT thay CẢ BỘ khoá — phải xin máy chủ giữ App secret
    và verify token; (2) `/verify` trả 200 kèm `ok:false` — không đọc `ok` là
    báo xanh cho một token Meta vừa từ chối.
    """
    src = _src("ket-noi/18-ket-noi-kenh.js")
    ma = _ma_18_noi() + _GIA_API + "async " + _ham(src, "knDoiKhoaWhatsApp") + r"""
    const bao = [];
    function toast(tin, loi) { bao.push([tin, Boolean(loi)]); }
    let nhap = null;
    async function hoiHop(c) { nhap && (nhap.o = c.truong.map((t) => [t.name, t.type || "text", Boolean(t.required)])); return nhap && nhap.d; }
    async function loadSucKhoeKenh() {} async function loadKetNoi() {}
    (async () => {
      nhap = { d: { access_token: "  tok-moi  ", app_secret: "" } };
      xacMinh = [{ ok: false, code: "provider.unauthorized", detail: {} }];
      await knDoiKhoaWhatsApp("tk1");
      const hong = { goi: goi.splice(0), bao: bao.splice(0), o: nhap.o };
      nhap = { d: { access_token: "tok-2", app_secret: " bi-moi " } };
      xacMinh = [{ ok: true, detail: {} }];
      await knDoiKhoaWhatsApp("tk1");
      const tot = { goi: goi.splice(0), bao: bao.splice(0) };
      nhap = { d: null };
      await knDoiKhoaWhatsApp("tk1");
      console.log(JSON.stringify({ hong, tot, huy: goi }));
    })();
    """
    d = _node(ma)
    assert d["hong"]["goi"] == [
        ["PUT", "/channel-accounts/tk1/credentials",
         {"credentials": {"access_token": "tok-moi"}, "giu_phan_con_lai": True}],
        ["POST", "/channel-accounts/tk1/verify", None]]
    assert len(d["hong"]["bao"]) == 1 and d["hong"]["bao"][0][1] is True
    assert "provider.unauthorized" in d["hong"]["bao"][0][0]
    assert ["access_token", "password", True] in d["hong"]["o"], "token là ô mật khẩu, bắt buộc"
    assert ["app_secret", "password", False] in d["hong"]["o"]
    assert d["tot"]["goi"][0][2] == {"credentials": {"access_token": "tok-2", "app_secret": "bi-moi"},
                                     "giu_phan_con_lai": True}
    assert d["tot"]["bao"][0][1] is False
    assert d["huy"] == [], "bấm Huỷ thì không gọi gì"
    # Nút chính theo sức khoẻ và nút trên thẻ đi chung một đường.
    assert 'doi_token_whatsapp: "Dán lại access token"' in src
    assert 'lam === "doi_token_whatsapp"' in _ham(src, "knLam")
    assert "knDoiKhoaWhatsApp(" in _ham(_src("ket-noi/18a-ket-noi-tai-khoan.js"), "knXuLyClick")


# ------------------------------------------------------------------ lời báo lỗi: của máy chủ, đúng theo kênh

def test_toast_kiem_ket_noi_dung_loi_giai_thich_cua_may_chu():
    """
    Bảng gợi ý ở giao diện không biết kênh: Telegram mất mạng được bảo đi kiểm
    "dịch vụ trung gian (sidecar)". Máy chủ biết kênh — dùng lời của nó.
    """
    ma = _ma_18a() + r"""
    const g = { ma: "provider.unreachable", tieu_de: "Không liên lạc được với nền tảng",
                nguyen_nhan: "…", cach_sua: "Kiểm tra máy chủ có ra được Internet tới api.telegram.org không.",
                ly_do_goc: null };
    console.log(JSON.stringify({
      co: lyDoKetNoi({ code: "provider.unreachable", detail: {}, giai_thich: g }),
      co_ly_do: lyDoKetNoi({ code: "provider.rejected", detail: { ly_do: "Bad Request: chat not found" },
                             giai_thich: { ...g, ma: "provider.rejected", tieu_de: "Nền tảng từ chối yêu cầu" } }),
      lap_ma: lyDoKetNoi({ code: "provider.unauthorized", detail: { ly_do: "provider.unauthorized" },
                           giai_thich: { ...g, tieu_de: "Nền tảng từ chối thông tin đăng nhập" } }),
      cu: lyDoKetNoi({ code: "provider.unreachable", detail: {} }),
      bang: GOI_Y_LOI,
    }));
    """
    d = _node(ma)
    assert d["co"] == ("Không liên lạc được với nền tảng — Kiểm tra máy chủ có ra được Internet tới "
                       "api.telegram.org không. (mã: provider.unreachable)")
    assert "chat not found" in d["co_ly_do"] and d["co_ly_do"].endswith("(mã: provider.rejected)")
    assert d["lap_ma"].count("provider.unauthorized") == 1, "lý do chỉ là cái mã thì không lặp lại"
    # Máy chủ cũ không gửi lời giải thích: bảng dự phòng cũng không được đổ cho sidecar.
    assert "sidecar" not in json.dumps(d["bang"], ensure_ascii=False).lower()
    assert "sidecar" not in d["cu"].lower() and d["cu"].endswith("(mã: provider.unreachable)")


def test_ly_do_goc_khong_in_khi_no_chi_la_cai_ma():
    ma = _ma_18a() + r"""
    const tk = { id: "w1", channel: "whatsapp", display_name: "WA", status: "reauth_required",
                 external_account_id: "1" };
    const g = (goc) => ({ giai_thich: { ma: "provider.unauthorized", tieu_de: "t", nguyen_nhan: "n",
                                        cach_sua: "c", ly_do_goc: goc } });
    console.log(JSON.stringify({ lap: knNangCaoTaiKhoan(tk, g("provider.unauthorized"), null, null),
                                 that: knNangCaoTaiKhoan(tk, g("Invalid OAuth access token"), null, null) }));
    """
    d = _node(ma)
    assert "Lý do gốc từ nền tảng" not in d["lap"] and "<code>provider.unauthorized</code>" in d["lap"]
    assert "Lý do gốc từ nền tảng" in d["that"] and "Invalid OAuth access token" in d["that"]


# ------------------------------------------------------------------ điều kiện chặn do máy chủ khai

def test_trinh_noi_kenh_chan_som_theo_dieu_kien_may_chu_khai():
    """
    Máy chủ là nơi sẽ từ chối, nên nó khai kênh nào CHẮC CHẮN chưa nối được.
    Zalo cá nhân thiếu bí mật sidecar từng cho điền hết rồi 503 sau sáu giây;
    Facebook thiếu HTTPS từng chỉ là một dòng "Lưu ý" trước khi 503.
    """
    ma = _ma_18_noi() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [
      { ten: "Địa chỉ công khai", muc: "do", viec: "Địa chỉ đang là http://…",
        chan: ["facebook", "instagram", "zalo_oa"], ly_do_chan: "Facebook và Zalo chỉ cho đăng nhập quay về một địa chỉ HTTPS công khai." },
      { ten: "Bí mật sidecar Zalo cá nhân", muc: "vang", sua_o: "may_chu", chan: ["zalo_personal"],
        viec: "Máy chủ chưa cấu hình ZALO_SIDECAR_SECRET. Sinh bằng: python -m scripts.setup.sinh_token ZALO_SIDECAR_SECRET" },
    ];
    const ra = { dk: {}, buoc: {} };
    for (const p of KN_NEN_TANG_THEM) { ra.dk[p.ma] = knKiemDieuKienNenTang(p.ma); ra.buoc[p.ma] = knVeBuocNoi(p.ma); }
    ra.the = knVeChonNenTang();
    console.log(JSON.stringify(ra));
    """
    d = _node(ma)
    dk, buoc = d["dk"], d["buoc"]
    assert len(dk["zalo_personal"]["chan"]) == 1 and "ZALO_SIDECAR_SECRET" in dk["zalo_personal"]["chan"][0]
    assert "<input" not in buoc["zalo_personal"] and "Chưa nối được" in buoc["zalo_personal"]
    # Việc của người quản trị MÁY CHỦ: không đẩy người dùng tới một màn hình không sửa được nó.
    assert "data-kn-mo-thiet-lap" not in buoc["zalo_personal"] and "máy chủ" in buoc["zalo_personal"]
    for kenh in ("facebook", "instagram", "zalo_oa"):
        assert dk[kenh]["chan"] == ["Facebook và Zalo chỉ cho đăng nhập quay về một địa chỉ HTTPS công khai."], kenh
        assert "data-kn-mo-thiet-lap" in buoc[kenh], kenh
        assert not any("Địa chỉ công khai chưa sẵn sàng" in c for c in dk[kenh]["luuY"]), "đã chặn thì không nhắc lại thành lưu ý"
    for kenh in ("telegram", "webchat", "whatsapp"):
        assert dk[kenh]["chan"] == [] and "<input" in buoc[kenh], kenh
    # WhatsApp không qua đăng nhập: vẫn lưu được, chỉ nhắc là webhook cần địa chỉ công khai.
    assert any("Địa chỉ công khai chưa sẵn sàng" in c for c in dk["whatsapp"]["luuY"])
    the = d["the"]
    i = the.index('data-kn-chon-nt="zalo_personal"')
    assert "Thiếu điều kiện" in the[i:the.index("</button>", i)]
    i = the.index('data-kn-chon-nt="telegram"')
    assert "Thiếu điều kiện" not in the[i:the.index("</button>", i)]


def test_bang_dieu_kien_dung_nhan_cua_may_chu():
    """ "Chưa cấu hình" cho một mục ĐÃ nhập đủ nhưng chưa kiểm là nói sai việc cần làm."""
    ma = _ma_18() + r"""
    console.log(JSON.stringify(knVeThietLapNenTang([
      { ten: "Ứng dụng Meta", muc: "vang", nhan: "Chưa kiểm tra", viec: "Bấm Kiểm tra ứng dụng." },
      { ten: "Ứng dụng Zalo OA", muc: "vang", viec: "Chưa cấu hình ứng dụng Zalo OA." },
    ])));
    """
    h = _node(ma)
    assert ">Chưa kiểm tra</span>" in h and h.count(">Chưa cấu hình</span>") == 1
    assert "0/2 sẵn sàng" in h
    cap_nhat = _ham(_src("ket-noi/18-ket-noi-kenh.js"), "knCapNhatThietLapNenTang")
    assert "k.nhan ||" in cap_nhat, "vòng làm mới vẽ lại bảng này — phải cùng cách chọn nhãn"


# ------------------------------------------------------------------ kênh web: địa chỉ phải là tên miền

def test_goc_website_tu_choi_chuoi_khong_phai_ten_mien():
    """
    `new URL()` nhận gần như mọi thứ: "khongcothat" thành https://khongcothat,
    và trình duyệt đổi dấu cách thành %20 thay vì báo lỗi — kênh được tạo, bật
    xanh "Hoạt động", và không website nào khớp được địa chỉ ấy.
    """
    src = _src("ket-noi/18-ket-noi-kenh.js")
    ca = ["khongcothat", "abc!!", "thu%20khong%20co%20that%20!!", "-shop.vn", "shop..vn", "shop.vn.",
          "ftp://shop.vn", "shop.123", "a_b.vn",
          "blanica.vn", "https://shop.com.vn:8443/a", "localhost:3000", "http://127.0.0.1:8000/x",
          "http://[::1]:3000", "xn--ca-hng-rta.vn"]
    d = _node(_ham(src, "knGocWebsite") + f"\nconsole.log(JSON.stringify({json.dumps(ca)}.map(knGocWebsite)));")
    assert d[:9] == [""] * 9, dict(zip(ca, d, strict=True))
    assert d[9:] == ["https://blanica.vn", "https://shop.com.vn:8443", "https://localhost:3000",
                     "http://127.0.0.1:8000", "http://[::1]:3000", "https://xn--ca-hng-rta.vn"]


@pytest.mark.parametrize("goc, canh_bao", [
    ("https://cskh.blanica.vn", False), ("https://abc.trycloudflare.com", False),
    ("http://host.docker.internal:8000", True), ("http://localhost:8000", True),
    ("https://192.168.1.10", True), ("http://cskh.blanica.vn", True), ("", True),
])
def test_ma_nhung_tro_ve_dia_chi_noi_bo_thi_phai_noi(goc, canh_bao):
    """
    Mã nhúng lấy `widget.js` từ địa chỉ công khai của hệ thống. Địa chỉ ấy còn
    là địa chỉ nội bộ (mặc định xuất xưởng) thì khách ngoài mạng không tải
    được tệp: khung chat không hiện, không lỗi nào báo cho chủ cửa hàng.
    """
    src = _src("ket-noi/18-ket-noi-kenh.js")
    cau = _node(_ham(src, "knCanhBaoGocNhung")
                + f"\nconsole.log(JSON.stringify(knCanhBaoGocNhung({json.dumps(goc)})));")
    assert bool(cau) is canh_bao, cau
    if canh_bao:
        assert "Thiết lập nền tảng" in cau and "khung chat" in cau
    assert "knCanhBaoGocNhung(goc_cong_khai())" in src[src.index("async function knNoiWebsite"):][:2500]


# ------------------------------------------------------------------ đăng nhập Facebook / Zalo: chờ kết quả THẬT

_CUA_SO_GIA = r"""
const nhat = [];
let chanCuaSo = false, traLoi = null;
const window = { open(url, ten, kich) {
  nhat.push(["open", url, ten]);
  if (chanCuaSo) return null;
  const c = { dong: false, location: { href: "" }, document: { title: "", body: { textContent: "" } },
              close() { c.dong = true; nhat.push(["close"]); } };
  window.cuoi = c;
  return c;
} };
async function api(duong) {
  nhat.push(["api", duong]);
  if (traLoi instanceof Error) throw traLoi;
  return traLoi;
}
"""


def _ma_oauth() -> str:
    src10 = _src("nen/10-vong-lam-moi.js")
    oauth = src10[src10.index("const KN_OAUTH ="):]
    oauth = oauth[:oauth.index(";\n") + 2] + "async " + _ham(src10, "knBatDauOAuth")
    return _ma_18_noi() + _CUA_SO_GIA + oauth + "async " + _ham(_src("ket-noi/18-ket-noi-kenh.js"), "knBatDauKetNoi")


def test_dang_nhap_hong_thi_trinh_noi_kenh_o_lai_va_bao_tai_cho():
    """
    Nút đăng nhập từng `.click()` một nút ẩn rồi trả `ok: true` NGAY: cửa sổ
    nối kênh tự đóng, và lỗi của máy chủ ("địa chỉ công khai không trả lời")
    chỉ kịp hiện trong một toast vài giây.
    """
    ma = _ma_oauth() + r"""
    state.knDangNhap = { meta: true, zalo_oa: true };
    state.knDieuKien = [];
    (async () => {
      traLoi = new Error("Địa chỉ công khai đang không trả lời");
      const hong = { kq: await knBatDauKetNoi("facebook"), nhat: nhat.splice(0), dong: window.cuoi.dong };
      traLoi = { url: "https://facebook.example/dialog" };
      const tot = { kq: await knBatDauKetNoi("instagram"), nhat: nhat.splice(0),
                    href: window.cuoi.location.href, dong: window.cuoi.dong };
      const zalo = { kq: await knBatDauKetNoi("zalo_oa"), nhat: nhat.splice(0) };
      traLoi = {};
      const rong = { kq: await knBatDauKetNoi("facebook"), dong: window.cuoi.dong };
      nhat.splice(0); chanCuaSo = true;
      const chan = { kq: await knBatDauKetNoi("facebook"), nhat: nhat.splice(0) };
      console.log(JSON.stringify({ hong, tot, zalo, rong, chan }));
    })();
    """
    d = _node(ma)
    assert d["hong"]["kq"]["ok"] is False and "không trả lời" in d["hong"]["kq"]["tin"]
    assert d["hong"]["dong"] is True, "hỏng thì đóng cửa sổ trắng, đừng để nó treo đó"
    # Cửa sổ mở TRƯỚC khi hỏi máy chủ: hỏi xong mới mở (tới 12 giây sau cú bấm)
    # là trình duyệt coi như pop-up tự bật và chặn.
    assert [x[0] for x in d["hong"]["nhat"]] == ["open", "api", "close"]
    assert d["hong"]["nhat"][0][1] == "" and d["hong"]["nhat"][1][1] == "/connect/meta/start"
    assert d["tot"]["kq"]["ok"] is True and d["tot"]["href"] == "https://facebook.example/dialog"
    assert d["tot"]["dong"] is False
    assert d["zalo"]["nhat"][1] == ["api", "/connect/zalo-oa/start"] and d["zalo"]["kq"]["ok"] is True
    assert d["rong"]["kq"]["ok"] is False and d["rong"]["dong"] is True, "không có địa chỉ đăng nhập = hỏng"
    assert d["chan"]["kq"]["ok"] is False and "pop-up" in d["chan"]["kq"]["tin"]
    assert [x[0] for x in d["chan"]["nhat"]] == ["open"], "bị chặn cửa sổ thì khỏi hỏi máy chủ"


def test_moi_duong_dang_nhap_di_chung_mot_ham():
    """Ba chỗ bấm đăng nhập (trình nối kênh, nút theo sức khoẻ, "Kết nối lại") không được mỗi chỗ một kiểu."""
    src18, src18a = _src("ket-noi/18-ket-noi-kenh.js"), _src("ket-noi/18a-ket-noi-tai-khoan.js")
    src10 = _src("nen/10-vong-lam-moi.js")
    bat_dau = _ham(src18, "knBatDauKetNoi")
    assert ".click()" not in bat_dau and 'knBatDauOAuth("meta")' in bat_dau and 'knBatDauOAuth("zalo_oa")' in bat_dau
    assert 'knBatDauOAuth("meta")' in _ham(src18, "knLam")
    assert "knBatDauOAuth(" in _ham(src18a, "knXuLyClick")
    # Không còn chỗ nào hỏi máy chủ xong mới mở cửa sổ.
    assert not re.search(r"window\.open\(\s*r\.url", src10)
    ham = _ham(src10, "knBatDauOAuth")
    assert ham.index("window.open(") < ham.index("await "), "mở cửa sổ phải đứng trước mọi await"


# ------------------------------------------------------------------ form nhập thủ công có Telegram

def test_form_nhap_thu_cong_co_telegram_va_luu_dung_ten_khoa():
    """
    "Nhập thủ công (nâng cao)" liệt kê sáu kênh, thiếu đúng Telegram — kênh
    DUY NHẤT nối bằng một token dán tay. Và adapter Telegram đọc `bot_token`:
    lưu token dưới tên `access_token` là tài khoản tạo được nhưng không bao
    giờ xác minh nổi, với một câu lỗi không nhắc gì tới tên khoá.
    """
    form = HTML[HTML.index('<form id="connectionform"'):]
    form = form[:form.index("</form>")]
    chon = form[form.index('<select name="channel"'):form.index("</select>")]
    assert '<option value="telegram">Telegram</option>' in chon
    src = _src("nen/10-vong-lam-moi.js")
    bang = src[src.index("const KENH_TRUONG ="):src.index("const O_CREDENTIAL =")]
    d = _node(bang + "\nconsole.log(JSON.stringify(KENH_TRUONG.telegram));")
    assert [(t["o"], t["bat_buoc"]) for t in d["truong"]] == [("access_token", True)]
    assert d["truong"][0]["nhan"] == "Bot token" and "BotFather" in d["truong"][0]["goi_y"]
    assert not d.get("dang_nhap")
    gui = src[src.index("const credentials = {};"):][:900]
    assert 'form.channel === "telegram"' in gui and "credentials.bot_token = form.access_token" in gui
    # Mọi kênh của form đều có khai báo trường — thiếu là chọn kênh mà form không đổi gì.
    for ma_kenh in re.findall(r'<option value="([a-z_]+)"', chon):
        assert f"\n  {ma_kenh}: {{" in bang, ma_kenh


# ------------------------------------------------------------------ nhãn nút đã đổi tên

@pytest.mark.parametrize("tep", ["agent/api/integrations/oauth_zalo_oa.py",
                                 "dashboard/src/van-hanh/02-van-hanh.js"])
def test_huong_dan_goi_dung_ten_nut_kiem_tra_ket_noi(tep):
    """
    Nút trên thẻ tài khoản tên là "Kiểm tra kết nối". Trang hiện sau khi nối
    OA và màn Vận hành vẫn bảo bấm "Xác minh provider" — một nút không còn
    tồn tại, đúng lúc người dùng cần biết bấm gì tiếp.
    """
    noi_dung = (ROOT / tep).read_text(encoding="utf-8")
    hien = [d for d in noi_dung.splitlines()
            if "Xác minh provider" in d and not d.strip().startswith(("#", "//", "*", "/*"))]
    assert hien == [], hien
    assert "Kiểm tra kết nối" in noi_dung


# ------------------------------------------------------------------ Thiết lập nền tảng: không xanh cho thứ chưa ai xác nhận

def _ma_22(*ten_ham: str) -> str:
    src = _src("ket-noi/22-ket-noi-tich-hop.js")
    return _NEN + "\n".join(_ham(src, t) for t in ten_ham)


def test_chip_tai_khoan_nen_tang_khong_goi_tai_khoan_hong_la_dang_bat():
    """
    Một WhatsApp đang "Cần xác thực lại" từng hiện ở đầu mục là "1 đang bật" —
    cùng tài khoản ấy ở bảng bên dưới mang nhãn đỏ. Đếm theo MỘT thước: bao
    nhiêu cái hoạt động trên bao nhiêu cái chưa tạm ngắt.
    """
    d = _node(_ma_22("knttCotTaiKhoanNenTang") + r"""
    console.log(JSON.stringify([{ tong: 1, dang_bat: 1, hoat_dong: 0 }, { tong: 3, dang_bat: 2, hoat_dong: 1 },
      { tong: 2, dang_bat: 2, hoat_dong: 2 }, { tong: 1, dang_bat: 0, hoat_dong: 0 },
      { tong: 0, dang_bat: 0, hoat_dong: 0 }].map(knttCotTaiKhoanNenTang)));
    """)
    assert ">0/1 hoạt động<" in d[0] and "knh-tt--canh-bao" in d[0] and "đang bật" not in d[0]
    assert ">1/2 hoạt động<" in d[1] and ">2 hoạt động<" in d[2]
    assert ">1 tạm ngắt<" in d[3] and ">Chưa có tài khoản<" in d[4]


def test_ket_qua_chi_kiem_hinh_dang_khong_mang_dau_tich():
    """Dấu ✓ là lời hứa "nền tảng đã xác nhận". Zalo OA và địa chỉ công khai chưa hỏi ai câu nào."""
    d = _node(_ma_22("knttDauKetQua") + r"""
    console.log(JSON.stringify([{ ok: true }, { ok: false }, { ok: true, chi_kiem_hinh_dang: true },
      { ok: false, chi_kiem_hinh_dang: true }].map(knttDauKetQua)));
    """)
    assert d[0] == "✓ " and d[1] == "✗ " and d[3] == "✗ "
    assert "✓" not in d[2] and "hình dạng" in d[2].lower()
    src = _src("ket-noi/22-ket-noi-tich-hop.js")
    assert "knttDauKetQua(r) + r.chi_tiet" in _ham(src, "knttKiem")
    meo = src[src.index("const KNTT_TIP_KIEM ="):src.index("const KNTT_NHAN_CHON =")]
    zalo = meo[meo.index("ung_dung_zalo_oa:"):]
    assert "hợp lệ" not in zalo and "KHÔNG hỏi Zalo" in zalo


def test_app_id_khong_phai_so_bi_chan_ngay_o_giao_dien():
    """Chặn trước khi gửi: câu lỗi hiện cạnh ô đang gõ, không phải sau một vòng lên máy chủ."""
    d = _node(_ma_22("knttLoiHinhDang") + r"""
    console.log(JSON.stringify([{ META_APP_ID: "thu_khong_co_that" }, { ZALO_OA_APP_ID: "12ab" },
      { META_APP_ID: "1234567890123", META_APP_SECRET: "chu-va-so-deu-duoc" }, { ZALO_OA_APP_ID: "4321098765432109876" },
      { META_APP_SECRET: "khong-co-app-id" }, {}].map(knttLoiHinhDang)));
    """)
    assert "Meta App ID" in d[0] and "chữ số" in d[0] and "thu_khong_co_that" not in d[0]
    assert "Zalo OA App ID" in d[1]
    assert d[2:] == ["", "", "", ""]
    src = _src("ket-noi/22-ket-noi-tich-hop.js")
    for ten in ("knttLuu", "knttKiem"):
        ham = _ham(src, ten)
        assert "knttLoiHinhDang(" in ham and ham.index("knttLoiHinhDang(") < ham.index("await api("), ten


def test_loi_bao_khong_noi_mot_cau_hai_lan():
    """
    Bấm thật trên trình duyệt: toast Telegram ra "Bot token không đúng hình
    dạng (Bot token không đúng hình dạng. Token do @BotFather…) — …". Lý do
    do chính máy chủ viết đã mở đầu bằng tiêu đề thì chỉ cần lý do ấy.
    """
    ly_do = ("Bot token không đúng hình dạng. Token do @BotFather cấp có dạng 123456789:AA… — "
             "dán nguyên chuỗi ấy, không phải tên bot.")
    py = gtl.cau_cho_nguoi("telegram.token_sai_dang", kenh="telegram", ly_do=ly_do)
    assert py == f"{ly_do} (mã: telegram.token_sai_dang)"
    g = gtl.giai_thich("telegram.token_sai_dang", kenh="telegram", ly_do=ly_do)
    js = _node(_ma_18a() + f"""
    console.log(JSON.stringify(lyDoKetNoi({{ code: "telegram.token_sai_dang",
      detail: {{ ly_do: {json.dumps(ly_do)} }}, giai_thich: {json.dumps(g)} }})));
    """)
    assert js == py

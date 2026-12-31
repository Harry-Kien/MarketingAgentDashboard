"""
Màn "Kết nối kênh": mỗi kênh một dòng xanh/vàng/đỏ kèm đúng một việc cần làm.

Canh ba chỗ từng hỏng IM LẶNG (19.11.2026):
- Trang Facebook "Đang chạy" màu xanh trong khi quyền dữ liệu còn 5 ngày —
  vòng canh token đã biết từ hôm trước nhưng chỉ báo vào webhook và nhật ký.
- Zalo OA "active" mà chưa từng có webhook nào tới.
- Địa chỉ công khai là tunnel tạm, đổi tên miền là webhook chết.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from agent.omnichannel.accounts import suc_khoe_kenh as skk  # noqa: E402

BAY_GIO = datetime(2026, 11, 19, 10, 0, tzinfo=timezone.utc)
CO_TIN = BAY_GIO - timedelta(hours=3)


def _dg(**kw):
    kw.setdefault("bay_gio", BAY_GIO)
    return skk.danh_gia(**kw)


# ------------------------------------------------------------------ luật
def test_trang_xanh_ma_token_con_5_ngay_phai_hien_vang_kem_nut_dang_nhap():
    d = _dg(channel="facebook", status="active", tin_vao_gan_nhat=CO_TIN,
            token={"kind": "meta.token_sap_het", "ngay_con_lai": 5.3,
                   "luc": BAY_GIO - timedelta(hours=2)})
    assert d.muc == skk.VANG and d.hanh_dong == "dang_nhap_meta"
    assert "5 ngày" in d.viec


def test_token_con_duoi_3_ngay_la_do():
    d = _dg(channel="facebook", status="active", tin_vao_gan_nhat=CO_TIN,
            token={"kind": "meta.token_sap_het", "ngay_con_lai": 2,
                   "luc": BAY_GIO - timedelta(hours=1)})
    assert d.muc == skk.DO


def test_token_chet_la_do():
    d = _dg(channel="instagram", status="active", tin_vao_gan_nhat=CO_TIN,
            token={"kind": "meta.token_chet", "ngay_con_lai": None,
                   "luc": BAY_GIO - timedelta(hours=1)})
    assert d.muc == skk.DO and d.hanh_dong == "dang_nhap_meta"


def test_su_kien_token_cu_khong_con_tinh():
    """Quá 2 ngày không có sự kiện mới = đã cấp quyền lại — không báo mãi."""
    d = _dg(channel="facebook", status="active", tin_vao_gan_nhat=CO_TIN,
            token={"kind": "meta.token_sap_het", "ngay_con_lai": 5,
                   "luc": BAY_GIO - timedelta(days=3)})
    assert d.muc == skk.XANH


def test_kenh_webhook_chua_tung_nhan_tin_la_vang():
    d = _dg(channel="zalo_oa", status="active", tin_vao_gan_nhat=None)
    assert d.muc == skk.VANG and d.hanh_dong == "nhan_thu"


def test_webchat_chua_co_tin_van_xanh():
    """Webchat không qua webhook của hãng — chưa có khách không phải là hỏng."""
    assert _dg(channel="webchat", status="active").muc == skk.XANH


@pytest.mark.parametrize("kenh, hanh_dong", [
    ("zalo_personal", "quet_qr"), ("facebook", "dang_nhap_meta"),
    ("zalo_oa", "xac_minh")])
def test_mat_quyen_la_do_kem_dung_nut(kenh, hanh_dong):
    d = _dg(channel=kenh, status="reauth_required")
    assert d.muc == skk.DO and d.hanh_dong == hanh_dong


def test_zalo_ca_nhan_phan_biet_5_tinh_trang_va_chi_hien_quet_qr_khi_can_xac_thuc():
    # 1. Hoạt động
    ok = _dg(channel="zalo_personal", status="active")
    assert ok.muc == skk.XANH and ok.hanh_dong == ""

    # 2. Mất kết nối dịch vụ Sidecar -> KHÔNG đòi Quét QR
    sc = _dg(channel="zalo_personal", status="degraded",
             ma_loi="zalo_personal.sidecar_khong_toi",
             ly_do_hong="ConnectError: sidecar không phản hồi")
    assert sc.muc == skk.DO and sc.hanh_dong == "xac_minh"
    assert sc.nhan_trang_thai == "Mất kết nối dịch vụ Sidecar"
    assert "Sidecar" in sc.viec

    # 3. Mất kết nối mạng, đang kết nối lại -> vàng, KHÔNG đòi Quét QR
    mang = _dg(channel="zalo_personal", status="degraded",
               ma_loi="zalo_personal.mat_ket_noi_mang",
               ly_do_hong="fetch failed")
    assert mang.muc == skk.VANG and mang.hanh_dong == "xac_minh"
    assert mang.nhan_trang_thai == "Mất kết nối mạng, đang kết nối lại"

    # 4. Lỗi chưa xác định -> KHÔNG coi là hết hạn phiên, KHÔNG đòi Quét QR
    la = _dg(channel="zalo_personal", status="degraded",
             ma_loi="zalo_personal.loi_chua_xac_dinh",
             ly_do_hong="Failed to encrypt params")
    assert la.muc == skk.DO and la.hanh_dong == "xac_minh"
    assert la.hanh_dong != "quet_qr"

    # 5. Cần xác thực lại phiên đăng nhập -> MỚI hiện nút Quét QR
    reauth = _dg(channel="zalo_personal", status="reauth_required",
                 ma_loi="zalo_personal.can_quet_lai")
    assert reauth.muc == skk.DO and reauth.hanh_dong == "quet_qr"
    assert reauth.nhan_trang_thai == "Cần xác thực lại phiên đăng nhập"

    # 6. Tạm ngắt do người dùng chủ động -> Bật lại, KHÔNG Quét QR
    tat = _dg(channel="zalo_personal", status="disabled")
    assert tat.muc == skk.TAT and tat.hanh_dong == "bat_lai"
    assert tat.nhan_trang_thai == "Tạm ngắt do người dùng chủ động"


def test_trang_cho_nhan_tin_la_vang_nut_nhan_tin():
    d = _dg(channel="facebook", status="pending")
    assert d.muc == skk.VANG and d.hanh_dong == "nhan_tin"


def test_tam_ngat_la_tat():
    assert _dg(channel="facebook", status="disabled").muc == skk.TAT


def test_moi_dong_khong_xanh_deu_co_viec_can_lam():
    """Một dòng đỏ không kèm việc cần làm là dòng người ta thôi đọc."""
    for kenh in ("facebook", "instagram", "whatsapp", "zalo_oa", "zalo_personal", "webchat"):
        for st in ("pending", "degraded", "reauth_required", "disabled", "active"):
            d = _dg(channel=kenh, status=st)
            assert d.viec.strip()
            if d.muc in (skk.DO, skk.VANG) and st != "degraded":
                assert d.hanh_dong, (kenh, st)


@pytest.mark.parametrize("url, muc", [
    ("http://host.docker.internal:8000", skk.DO),
    ("", skk.DO),
    ("https://abc-def.trycloudflare.com", skk.VANG),
    ("https://cskh.blanica.vn", skk.XANH),
])
def test_dia_chi_cong_khai(url, muc):
    assert skk.danh_gia_dia_chi_cong_khai(url).muc == muc


# ------------------------------------------------------------------ route
def test_route_dat_truoc_account_id():
    """Sau `/{account_id}` thì "suc-khoe-tong" bị hiểu là UUID → 422."""
    from agent.api.integrations.channel_accounts import router

    duong = [getattr(r, "path", "") for r in router.routes]
    assert duong.index("/api/channel-accounts/suc-khoe-tong") < duong.index(
        "/api/channel-accounts/{account_id}")


def test_route_suc_khoe_tong_tren_app_that(app_that):
    from tests.integration.ai.test_nghiem_thu_saas import _kenh_webchat, _quan_tri_vao

    qt = _quan_tri_vao(app_that)
    _kenh_webchat(qt)
    r = qt.get("/api/channel-accounts/suc-khoe-tong")
    assert r.status_code == 200, r.text
    d = r.json()
    assert {x["ten"] for x in d["dieu_kien"]} >= {"Địa chỉ công khai"}
    assert d["kenh"] and all(k["muc"] in ("xanh", "vang", "do", "tat") for k in d["kenh"])
    assert set(d["dem"]) == {"xanh", "vang", "do", "tat"}


def test_su_kien_token_khop_dung_tai_khoan(app_that):
    """Vòng canh ghi account_id → dòng của đúng tài khoản chuyển vàng."""
    from agent import db
    from tests.integration.ai.test_nghiem_thu_saas import _kenh_webchat, _quan_tri_vao, _sql

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, ten="Web có token giả")

    async def ghi():
        # Webchat không phải Meta nên luật bỏ qua token — chỉ kiểm khớp số ngày.
        await db.log_event("meta.token_sap_het", account_id=tk, tai_khoan="x",
                           kenh="webchat", ngay_con_lai=4.0)
    _sql(app_that, ghi)
    d = qt.get("/api/channel-accounts/suc-khoe-tong").json()
    dong = next(k for k in d["kenh"] if k["id"] == tk)
    assert dong["token_con_ngay"] == 4.0


# ------------------------------------------------------------------ cảnh báo token từ vòng canh (BA-CV-01 S17a)
def test_tao_viec_kenh_chong_trung_va_bao_nhan_vien(app_that):
    """BA-CV-01 (S17a): helper `tao_tu_kenh` đã được gỡ bỏ; cảnh báo token chỉ đi qua thông báo kênh chống trùng."""
    from agent import db
    from agent.operations import cong_viec, thong_bao_noi_bo as tb
    from tests.integration.ai.test_nghiem_thu_saas import _kenh_webchat, _quan_tri_vao, _sql

    assert not hasattr(cong_viec, "tao_tu_kenh")
    qt = _quan_tri_vao(app_that)
    acc_id = _kenh_webchat(qt, ten="Fanpage S17a")

    async def chay():
        await tb.bao_kenh_can_xac_thuc(acc_id, ten_tai_khoan="Fanpage S17a", kenh="facebook", ly_do="Token sắp hết")
        await tb.bao_kenh_can_xac_thuc(acc_id, ten_tai_khoan="Fanpage S17a", kenh="facebook", ly_do="Token sắp hết")
        r_cv = await db.fetchrow("SELECT count(*) AS n FROM cong_viec")
        return r_cv["n"]

    n_cv = _sql(app_that, chay)
    ds_tb = [x for x in qt.get("/api/toi/thong-bao").json()["thong_bao"] if x["loai"] == "kenh_can_xac_thuc"]
    assert n_cv == 0 and len(ds_tb) == 1 and ds_tb[0]["lien_ket"]["id"] == acc_id


def test_vong_canh_token_sinh_viec():
    """BA-CV-01 (S17a): vòng canh token phải gọi bao_kenh_can_xac_thuc() và ghi account_id."""
    import inspect

    from agent import main

    src = inspect.getsource(main)
    khoi = src[src.index('"meta.token_sap_het" if kq["muc"] == "sap_het"'):][:2500]
    assert "account_id=str(acc.id)" in khoi
    assert "bao_kenh_can_xac_thuc(" in khoi
    assert "tao_tu_kenh(" not in khoi


# ------------------------------------------------------------------ kênh website
def _js(ten: str) -> str:
    return (ROOT / "dashboard" / "src" / ten).read_text(encoding="utf-8")


def test_noi_website_luu_dia_chi_website_duoc_phep():
    """
    Kênh web thiếu `allowed_origins` bị máy chủ từ chối MỌI phiên (403): khung
    chat hiện ra mà khách gõ gì cũng không vào. Form cũ không có ô ấy — nút
    "Chat trên website" phải gửi nó, và form cũ phải chặn kênh web.
    """
    khoi = _js("ket-noi/18-ket-noi-kenh.js")
    khoi = khoi[khoi.index("async function knNoiWebsite"):][:2500]
    src = _js("nen/10-vong-lam-moi.js")
    assert "allowed_origins: [goc]" in khoi
    assert "widget_secret: knBiMat()" in khoi
    assert "/enable" in khoi
    form = src[src.index("const credentials = {};") - 700:src.index("const credentials = {};")]
    assert 'form.channel === "webchat"' in form and "return;" in form


def test_goc_website_chi_lay_scheme_ten_mien_cong():
    """Origin của trình duyệt không mang đường dẫn — lưu cả đường dẫn là không phiên nào khớp."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("máy không có node")
    src = _js("ket-noi/18-ket-noi-kenh.js")
    bat_dau = src.index("function knGocWebsite")
    ham = src[bat_dau:src.index("\n}\n", bat_dau) + 2]
    ca = ["blanica.vn/san-pham/kem", "https://shop.vn:8443/a?b=1", "http://localhost:3000/x", "", "a b c"]
    out = subprocess.run(
        [node, "-e", ham + f"\nconsole.log(JSON.stringify({json.dumps(ca)}.map(knGocWebsite)))"],
        capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == ["https://blanica.vn", "https://shop.vn:8443",
                               "http://localhost:3000", "", ""]


def test_kenh_web_chi_mo_tren_dung_website(app_that):
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao

    qt = _quan_tri_vao(app_that)
    r = qt.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Website BLANICA",
        "capabilities": {"send_text": True, "receive_message": True}, "metadata": {},
        "credentials": {"widget_secret": "x" * 43, "allowed_origins": ["https://blanica.vn"]},
    })
    assert r.status_code == 201, r.text
    tk = r.json()["id"]
    assert qt.post(f"/api/channel-accounts/{tk}/enable").status_code == 200
    app_that.cookies.clear()
    dung = app_that.post(f"/webchat/{tk}/session", json={}, headers={"Origin": "https://blanica.vn"})
    la = app_that.post(f"/webchat/{tk}/session", json={}, headers={"Origin": "https://khac.vn"})
    assert dung.status_code == 200 and dung.json().get("token")
    assert la.status_code == 403


def test_man_ket_noi_tai_suc_khoe_kenh_moi_vong():
    src = _js("nen/10-vong-lam-moi.js")
    # Màn Kết nối cũ là tab cc-ket-noi; khối kênh LUÔN ở lại dù mô-đun Tích
    # hợp gắn vào, nên nạp theo `tabDangHien`, không theo `dangMo`.
    i = src.index('if (tabDangHien("cc-ket-noi")')
    nhanh = src[i:src.index("\n    }", i)]
    assert "loadSucKhoeKenh()" in nhanh
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    for o in ('id="kn-dieukien"', 'id="kn-suckhoe"', 'id="connection-add-toggle"', 'id="knThemHop"'):
        assert o in html, o
    kn_js = _js("ket-noi/18-ket-noi-kenh.js")
    for ma_kenh in ("zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp", "webchat"):
        assert f'ma: "{ma_kenh}"' in kn_js, ma_kenh


# ------------------------------------------------------------------ nút chính phải là việc SỬA ĐƯỢC lỗi
def test_whatsapp_mat_quyen_la_dan_lai_token_khong_phai_dang_nhap_facebook():
    """
    WhatsApp nối bằng token DÁN TAY. Đăng nhập Facebook chỉ cấp token cho
    Trang/Instagram — bấm xong tài khoản WhatsApp vẫn đỏ y nguyên, và không
    còn nút nào khác để thử: ngõ cụt (bấm thật trên trình duyệt 25.12.2026).
    """
    d = _dg(channel="whatsapp", status="reauth_required")
    assert d.muc == skk.DO and d.hanh_dong == "doi_token_whatsapp"
    assert "đăng nhập facebook" not in d.viec.lower() and "access token" in d.viec.lower()
    # Vẫn là MẤT QUYỀN chứ không phải hỏng: nhãn trạng thái là "Cần xác thực lại".
    assert skk.trang_thai_ket_noi(
        status="active", muc=skk.DO, hanh_dong="doi_token_whatsapp") == skk.CAN_XAC_THUC
    # Trang và Instagram thì đăng nhập Facebook vẫn là đường đúng.
    for kenh in ("facebook", "instagram"):
        assert _dg(channel=kenh, status="reauth_required").hanh_dong == "dang_nhap_meta"


def test_whatsapp_khong_nhan_canh_bao_quyen_facebook():
    """Vòng canh token chỉ hỏi Trang và Instagram; sự kiện lạc sang WhatsApp không được đẻ nút đăng nhập."""
    d = _dg(channel="whatsapp", status="active", tin_vao_gan_nhat=CO_TIN,
            token={"kind": "meta.token_chet", "ngay_con_lai": None,
                   "luc": BAY_GIO - timedelta(hours=1)})
    assert d.hanh_dong != "dang_nhap_meta"


@pytest.mark.parametrize("ma", ["telegram.token_sai_dang", "telegram.vong_keo_vo"])
def test_telegram_token_hong_thi_nut_chinh_la_dan_token_moi(ma):
    """Xác minh lại bằng một token sai hình dạng thì vẫn sai: việc cần làm là dán token khác."""
    d = _dg(channel="telegram", status="degraded", ly_do_hong=ma, ma_loi=ma)
    assert d.muc == skk.DO and d.hanh_dong == "doi_token"
    assert ma not in d.viec, "mã thô không phải là lời cho người vận hành"


def test_telegram_mat_mang_thi_van_la_kiem_lai():
    """Token đúng mà mạng rớt: dán token mới không chữa được gì."""
    d = _dg(channel="telegram", status="degraded", ma_loi="provider.unreachable",
            ly_do_hong="Không tới được api.telegram.org (ConnectTimeout).")
    assert d.hanh_dong == "xac_minh" and "api.telegram.org" in d.viec


@pytest.mark.parametrize("kenh", ["telegram", "whatsapp", "zalo_oa", "webchat", "facebook"])
@pytest.mark.parametrize("ma", ["provider.unreachable", "provider.rejected", "provider.invalid_response"])
def test_viec_can_lam_khong_bao_gio_la_ma_tho(kenh, ma):
    """
    Adapter không kèm lời nào thì sổ sức khoẻ chỉ còn mã, và nó từng được in
    thẳng ra dòng tài khoản: "provider.unreachable".
    """
    d = _dg(channel=kenh, status="degraded", ly_do_hong=ma, ma_loi=ma)
    assert "provider." not in d.viec and d.viec.strip()


# ------------------------------------------------------------------ đường thật: WhatsApp dán lại token
def _whatsapp(qt, ten="WA CSKH") -> str:
    r = qt.post("/api/channel-accounts", json={
        "channel": "whatsapp", "display_name": ten, "external_account_id": "1055" + ten[-1:],
        "capabilities": {"send_text": True, "receive_message": True}, "metadata": {},
        "credentials": {"access_token": "token-cu", "app_secret": "bi-mat-app", "verify_token": "vt-da-khai"},
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _dat_suc_khoe(app_that, tk: str, status: str, code: str, detail: dict | None = None) -> None:
    """Đặt tài khoản vào đúng tình trạng mà một lần /verify hỏng để lại — không gọi mạng."""
    from uuid import UUID

    from agent import db
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.accounts import AccountStatus
    from tests.integration.ai.test_nghiem_thu_saas import _sql

    async def chay():
        await PostgresAccountRepository().record_health(
            UUID(tk), status=AccountStatus(status), code=code, detail=detail or {})
        await db.execute("UPDATE channel_accounts SET status = $2 WHERE id = $1", UUID(tk), status)
    _sql(app_that, chay)


def test_whatsapp_sai_token_ra_dung_nut_va_khong_in_ma_tho(app_that):
    """
    Meta từ chối token WhatsApp: adapter trả `provider.unauthorized` không kèm
    lời nào. Màn hình từng in đúng cái mã ấy ở ba chỗ (việc cần làm, "lý do
    gốc từ nền tảng", lý do trên dòng) và đưa nút "Đăng nhập Facebook".
    """
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao

    qt = _quan_tri_vao(app_that)
    tk = _whatsapp(qt)
    _dat_suc_khoe(app_that, tk, "reauth_required", "provider.unauthorized")

    dong = next(k for k in qt.get("/api/channel-accounts/suc-khoe-tong").json()["kenh"] if k["id"] == tk)
    assert dong["hanh_dong"] == "doi_token_whatsapp" and dong["trang_thai"] == "can_xac_thuc"
    g = dong["giai_thich"]
    assert g["ma"] == "provider.unauthorized", "mã vẫn còn để người hỗ trợ tra"
    assert g["ly_do_goc"] is None, "nền tảng không nói gì thì không bịa ra lý do gốc"
    for chu in (dong["viec"], g["tieu_de"], g["nguyen_nhan"], g["cach_sua"]):
        assert "provider." not in chu and "đăng nhập facebook" not in chu.lower(), chu
    the = next(a for a in qt.get("/api/channel-accounts").json() if a["id"] == tk)
    assert "provider." not in the.get("ly_do_hong", ""), the.get("ly_do_hong")


def test_dan_lai_access_token_khong_xoa_app_secret_va_verify_token(app_that):
    """
    Đổi khoá THAY cả bộ. Dán lại mỗi access token mà không giữ phần còn lại
    là xoá App secret: webhook của Meta từ đó sai chữ ký, tin khách bị từ chối
    im lặng trong khi tài khoản vừa chuyển xanh.
    """
    from uuid import UUID

    from agent.api.integrations.channel_accounts import _loader
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql

    qt = _quan_tri_vao(app_that)
    tk = _whatsapp(qt)
    r = qt.put(f"/api/channel-accounts/{tk}/credentials",
               json={"credentials": {"access_token": "token-moi", "app_secret": ""},
                     "giu_phan_con_lai": True})
    assert r.status_code == 204, r.text

    async def doc():
        return await _loader(PostgresAccountRepository()).load(UUID(tk))
    assert _sql(app_that, doc) == {
        "access_token": "token-moi", "app_secret": "bi-mat-app", "verify_token": "vt-da-khai"}
    # Không xin giữ thì vẫn là thay cả bộ như trước (đường "nhập lại từ đầu").
    assert qt.put(f"/api/channel-accounts/{tk}/credentials",
                  json={"credentials": {"access_token": "chi-moi-token"}}).status_code == 204
    assert _sql(app_that, doc) == {"access_token": "chi-moi-token"}


# ------------------------------------------------------------------ điều kiện chặn do MÁY CHỦ khai
def _dieu_kien(qt) -> dict:
    return {x["ten"]: x for x in qt.get("/api/channel-accounts/suc-khoe-tong").json()["dieu_kien"]}


def test_thieu_bi_mat_sidecar_thi_may_chu_khai_chan_zalo_ca_nhan(app_that, monkeypatch):
    """
    Cấu hình xuất xưởng để trống ZALO_SIDECAR_SECRET. Zalo cá nhân vẫn nằm
    trong nhóm "Nối ngay": điền xong, gửi, sáu giây sau mới nhận 503.
    """
    from agent.config import settings
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao

    qt = _quan_tri_vao(app_that)
    monkeypatch.setattr(settings, "zalo_sidecar_secret", "")
    thieu = next(v for k, v in _dieu_kien(qt).items() if "sidecar" in k.lower())
    assert thieu["muc"] != "xanh" and thieu["chan"] == ["zalo_personal"]
    # Không sửa được từ dashboard: trình nối kênh phải nói "nhờ người quản trị máy chủ".
    assert thieu["sua_o"] == "may_chu"
    assert "ZALO_SIDECAR_SECRET" in thieu["viec"] and "sinh_token" in thieu["viec"]

    monkeypatch.setattr(settings, "zalo_sidecar_secret", "bi-mat-du-dai-de-ky")
    du = next(v for k, v in _dieu_kien(qt).items() if "sidecar" in k.lower())
    assert du["muc"] == "xanh" and du["chan"] == []


def test_dia_chi_cong_khai_khong_https_chan_cac_kenh_dang_nhap(app_that, monkeypatch):
    """
    Máy chủ CHẮC CHẮN từ chối bắt đầu đăng nhập Facebook / Zalo OA khi địa chỉ
    công khai không phải HTTPS. Điều đã biết chắc thì phải là điều kiện chặn,
    không phải một dòng "Lưu ý" rồi để người ta bấm và nhận 503.
    """
    from agent.config import settings
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao

    qt = _quan_tri_vao(app_that)
    monkeypatch.setattr(settings, "public_base_url", "http://host.docker.internal:8000")
    dc = _dieu_kien(qt)["Địa chỉ công khai"]
    assert sorted(dc["chan"]) == ["facebook", "instagram", "zalo_oa"]
    assert "HTTPS" in dc["ly_do_chan"]
    # WhatsApp, Telegram, web chat, Zalo cá nhân không qua đăng nhập — không bị chặn vì nó.
    monkeypatch.setattr(settings, "public_base_url", "https://cskh.blanica.vn")
    assert _dieu_kien(qt)["Địa chỉ công khai"]["chan"] == []
    # Tunnel tạm vẫn đăng nhập được: cảnh báo, không chặn.
    monkeypatch.setattr(settings, "public_base_url", "https://abc-def.trycloudflare.com")
    assert _dieu_kien(qt)["Địa chỉ công khai"]["chan"] == []

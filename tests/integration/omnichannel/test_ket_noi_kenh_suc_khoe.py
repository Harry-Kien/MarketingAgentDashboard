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


def test_zalo_ca_nhan_dang_ket_noi_la_do_va_giu_ly_do():
    d = _dg(channel="zalo_personal", status="degraded", ly_do_hong="sidecar không phản hồi")
    assert d.muc == skk.DO and "sidecar" in d.viec and d.hanh_dong == "quet_qr"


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

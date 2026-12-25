"""
Phía CỬA HÀNG của cổng nền tảng: đăng nhập đi vòng qua cổng, và khai tuyến.

Hai chỗ dễ hỏng im lặng nhất:
- cửa hàng khai webhook của ứng dụng DÙNG CHUNG về tên miền của riêng mình —
  mọi cửa hàng khác mất tin ngay lúc ấy, và không cửa hàng nào thấy lỗi;
- lời khai tuyến rỗng vì đọc CSDL hỏng — cổng hiểu là "đã gỡ hết" và cắt tuyến.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from agent import cau_hinh_dong
from agent.config import settings
from agent.omnichannel.accounts import cong_nen_tang as cnt
from agent.omnichannel.accounts.accounts import AccountStatus, Channel

ID_OA = UUID("11111111-1111-1111-1111-111111111111")


def _dong_bo(ham):
    """Repo không cài plugin asyncio: `async def test_` trần sẽ được thu thập rồi KHÔNG chạy."""
    @functools.wraps(ham)
    def boc(*a, **k):
        return asyncio.run(ham(*a, **k))
    return boc


def _tk(kenh: Channel, ma_ngoai: str, *, status=AccountStatus.ACTIVE, ten="", id_=None):
    return SimpleNamespace(id=id_ or UUID(int=hash(ma_ngoai) % 10**12), channel=kenh, status=status,
                           external_account_id=ma_ngoai, display_name=ten or f"Tài khoản {ma_ngoai}")


@pytest.fixture
def qua_cong(monkeypatch):
    """Cửa hàng `shopa` được mặt phẳng điều khiển nối vào cổng, dùng ứng dụng chung."""
    monkeypatch.setattr(settings, "cong_meta_app_id", "app-chung")
    monkeypatch.setattr(settings, "cong_zalo_oa_app_id", "zalo-chung")
    monkeypatch.setattr(settings, "cong_nen_tang_url", "https://noi.vi-du.vn")
    monkeypatch.setattr(settings, "cong_nen_tang_noi_bo", "http://cskh-cong:8000")
    monkeypatch.setattr(settings, "cong_nen_tang_khoa", "khoa-cua-shop-a")
    monkeypatch.setattr(settings, "ma_cua_hang", "shopa")
    monkeypatch.setattr(settings, "meta_app_id", "app-chung")
    monkeypatch.setattr(settings, "meta_app_secret", "bi-mat-chung")
    monkeypatch.setattr(settings, "zalo_oa_app_id", "zalo-chung")
    monkeypatch.setattr(settings, "public_base_url", "https://shopa.vi-du.vn")
    for khoa in ("META_APP_ID", "META_APP_SECRET", "ZALO_OA_APP_ID", "PUBLIC_BASE_URL"):
        monkeypatch.delitem(cau_hinh_dong._gia_tri, khoa, raising=False)
    monkeypatch.setattr(cnt, "_GAN_NHAT", None)


# ------------------------------------------------------------ bật / không bật

def test_mac_dinh_khong_qua_cong_va_moi_thu_nhu_cu(monkeypatch):
    for ten in ("cong_nen_tang_url", "cong_nen_tang_noi_bo", "cong_nen_tang_khoa", "ma_cua_hang"):
        monkeypatch.setattr(settings, ten, "")

    assert cnt.bat() is False
    assert cnt.dung_cho("meta") is False and cnt.dieu_kien() is None


def test_cua_hang_tu_khai_ung_dung_rieng_thi_khong_di_qua_cong(qua_cong, monkeypatch):
    assert cnt.dung_cho("meta") is True and cnt.dung_cho("zalo-oa") is True

    # Ghi App ID vào Thiết lập nền tảng = dùng ứng dụng của chính cửa hàng. Đăng
    # nhập bằng ứng dụng ấy mà quay về cổng thì Meta từ chối: địa chỉ quay về
    # của cổng chỉ được khai trong ứng dụng dùng chung.
    monkeypatch.setitem(cau_hinh_dong._gia_tri, "META_APP_ID", "app-rieng-cua-shop")

    assert cnt.dung_cho("meta") is False and cnt.dung_cho("zalo-oa") is True


def test_chep_app_id_chung_vao_dashboard_khong_bien_no_thanh_ung_dung_rieng(qua_cong, monkeypatch):
    """
    Màn Thiết lập nền tảng có nút lưu giá trị đang lấy từ `.env` vào CSDL. Nếu
    "ứng dụng chung" được đoán theo NGUỒN cấu hình thì một cú bấm ấy làm cửa
    hàng tin rằng ứng dụng là của riêng mình — và lần nối Trang sau nó ghi đè
    địa chỉ webhook của ứng dụng chung, cắt tin của mọi cửa hàng khác.
    """
    monkeypatch.setitem(cau_hinh_dong._gia_tri, "META_APP_ID", "app-chung")

    assert cau_hinh_dong.nguon("META_APP_ID") == "csdl"
    assert cnt.dung_cho("meta") is True


def test_ung_dung_rieng_nam_trong_env_khong_bi_coi_la_ung_dung_chung(qua_cong, monkeypatch):
    # Cửa hàng chuyển từ máy cũ mang theo ứng dụng riêng trong `.env`, người
    # vận hành mới chỉ điền ứng dụng Zalo cho cổng.
    monkeypatch.setattr(settings, "cong_meta_app_id", "")
    monkeypatch.setattr(settings, "meta_app_id", "app-rieng-tu-may-cu")

    assert cnt.dung_cho("meta") is False and cnt.dung_cho("zalo-oa") is True


def test_state_mang_ma_cua_hang_de_cong_biet_dua_ve_dau(qua_cong):
    boc = cnt.boc_state("abc-DEF_1")

    assert boc == "shopa.abc-DEF_1"
    assert cnt.mo_state(boc) == "abc-DEF_1"
    assert cnt.mo_state("abc-DEF_1") == "abc-DEF_1"          # chưa bọc thì giữ nguyên
    assert cnt.dia_chi_quay_ve("meta") == "https://noi.vi-du.vn/noi/meta/callback"


# ---------------------------------------------------------------- đăng nhập Meta

def test_dang_nhap_meta_quay_ve_cong_nhung_van_kiem_ten_mien_cua_cua_hang(qua_cong):
    from agent.api.integrations import oauth_meta

    assert oauth_meta._dia_chi_quay_ve() == "https://noi.vi-du.vn/noi/meta/callback"
    # Cổng chỉ chuyển hướng; trình duyệt vẫn phải TỚI được cửa hàng thì lượt
    # đăng nhập mới xong. Phép thử "địa chỉ công khai có trả lời" phải hỏi đúng nơi ấy.
    assert oauth_meta._goc_cong_khai() == "https://shopa.vi-du.vn"


def test_khong_qua_cong_thi_dang_nhap_meta_quay_ve_chinh_cua_hang(qua_cong, monkeypatch):
    from agent.api.integrations import oauth_meta

    monkeypatch.setattr(settings, "cong_nen_tang_url", "")

    assert oauth_meta._dia_chi_quay_ve() == "https://shopa.vi-du.vn/api/connect/meta/callback"


@_dong_bo
async def test_qua_cong_thi_cua_hang_khong_duoc_khai_webhook_cua_ung_dung_ve_minh(qua_cong, monkeypatch):
    from agent.channels import webhook_app_meta

    async def khong_duoc_goi(*a, **k):
        raise AssertionError("đã gọi Meta đổi địa chỉ webhook của ứng dụng dùng chung")

    async def dong_bo(**k):
        return None

    monkeypatch.setattr(webhook_app_meta, "khai_callback", khong_duoc_goi)
    monkeypatch.setattr(cau_hinh_dong, "dong_bo", dong_bo)

    ok, ly_do = await webhook_app_meta.dang_ky_cho_he_thong("https://shopa.vi-du.vn")

    # Meta chỉ có MỘT ô địa chỉ cho cả ứng dụng: một cửa hàng ghi đè là mọi cửa
    # hàng khác ngừng nhận tin, và không cửa hàng nào thấy lỗi.
    assert ok is False and "cổng nền tảng" in ly_do

    # Chốt theo ỨNG DỤNG, không theo "cổng đang bật": mất một biến của cổng mà
    # ứng dụng vẫn là ứng dụng chung thì ghi đè vẫn cắt tin mọi cửa hàng khác.
    monkeypatch.setattr(settings, "cong_nen_tang_khoa", "")
    assert cnt.bat() is False
    ok, ly_do = await webhook_app_meta.dang_ky_cho_he_thong("https://shopa.vi-du.vn")
    assert ok is False and "dùng chung" in ly_do


class _YeuCau:
    """Vừa đủ để `_goc_dashboard` đọc: lượt gọi tới từ dashboard của cửa hàng."""
    headers = {"origin": "https://shopa.vi-du.vn"}
    url = SimpleNamespace(scheme="https", netloc="shopa.vi-du.vn", hostname="shopa.vi-du.vn")


@_dong_bo
async def test_bat_dau_dang_nhap_meta_boc_state_va_luot_quay_ve_mo_dung_state_ay(qua_cong, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from agent import db
    from agent.api.integrations import oauth_meta

    async def khong_lam_gi(*a, **k):
        return None

    async def co_tra_loi(goc):
        return True

    monkeypatch.setattr(cau_hinh_dong, "dong_bo", khong_lam_gi)
    monkeypatch.setattr(db, "log_event", khong_lam_gi)
    monkeypatch.setattr(oauth_meta, "_cong_khai_tra_loi", co_tra_loi)

    url = (await oauth_meta.meta_start(_YeuCau(), user={"id": "u1", "username": "an"}))["url"]
    q = parse_qs(urlsplit(url).query)

    assert q["redirect_uri"] == ["https://noi.vi-du.vn/noi/meta/callback"]
    (state,) = q["state"]
    # Thiếu tiền tố này cổng không biết đưa trình duyệt về cửa hàng nào.
    assert state.startswith("shopa.")
    # ... và lượt quay về phải bóc đúng tiền tố ấy mới tìm lại được lượt bắt
    # đầu. Không bóc thì dừng ở "Phiên kết nối không còn hiệu lực"; bóc đúng
    # thì đi tiếp tới bước kế — ở đây là thiếu mã cấp quyền.
    trang = (await oauth_meta.meta_callback(code="", state=state, error="")).body.decode()
    assert "Thiếu mã cấp quyền" in trang


@_dong_bo
async def test_bat_dau_dang_nhap_zalo_oa_boc_state_va_callback_bo_tien_to(qua_cong, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from agent.api.integrations import oauth_zalo_oa

    async def khong_lam_gi(*a, **k):
        return None

    monkeypatch.setattr(cau_hinh_dong, "dong_bo", khong_lam_gi)
    monkeypatch.setattr(settings, "zalo_oa_secret_key", "zalo-bi-mat")
    da_doi: list[dict] = []

    async def doi_ma(code, verifier):
        da_doi.append({"code": code})
        raise oauth_zalo_oa.HTTPException(502, "dừng ở bước đổi mã")

    monkeypatch.setattr(oauth_zalo_oa, "_doi_token", doi_ma)
    monkeypatch.setattr(oauth_zalo_oa.db, "log_event", khong_lam_gi)

    from starlette.requests import Request

    yeu_cau = Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                       "scheme": "https", "server": ("shopa.vi-du.vn", 443),
                       "headers": [(b"host", b"shopa.vi-du.vn")]})
    url = (await oauth_zalo_oa.zalo_oa_start(request=yeu_cau, user={"id": "u1"}))["url"]
    q = parse_qs(urlsplit(url).query)
    (state,) = q["state"]
    assert state.startswith("shopa.") and q["redirect_uri"] == ["https://noi.vi-du.vn/noi/zalo-oa/callback"]

    with pytest.raises(oauth_zalo_oa.HTTPException) as loi:
        await oauth_zalo_oa.zalo_oa_callback(
            request=yeu_cau, code="ma", state=state, error="", nguoi={"id": "u1"})

    # Tới được bước đổi mã = state đã bọc được nhận ra. Không bóc tiền tố thì
    # dừng ở 400 "lượt cấp quyền không hợp lệ" và không bao giờ tới đây.
    assert loi.value.status_code == 502 and len(da_doi) == 1


def test_dang_nhap_zalo_oa_cung_quay_ve_cong(qua_cong):
    from agent.api.integrations import oauth_zalo_oa

    assert oauth_zalo_oa._dia_chi_quay_ve() == "https://noi.vi-du.vn/noi/zalo-oa/callback"


# -------------------------------------------------------------------- khai tuyến

def _gui_ghi_lai(tra=(200, {"da_nhan": 0, "xung_dot": []})):
    goi: list = []

    async def gui(url, dau, than):
        goi.append((url, dau, than))
        if isinstance(tra, Exception):
            raise tra
        return tra

    return gui, goi


def _liet_ke(*ds):
    async def lay():
        return list(ds)
    return lay


def _cong_gia(*, co_chu=(), token_dung=None):
    """
    Cổng thu gọn: tuyến trong `co_chu` đã giữ sẵn; tuyến khác phải kèm đúng token.
    `token_dung(ma_ngoai)` trả token mà "nền tảng" chịu nhận cho Trang ấy.
    """
    goi: list[dict] = []
    token_dung = token_dung or (lambda ma: f"token-{ma}")

    async def gui(url, dau, than):
        goi.append(than)
        can = [{"kenh": t["kenh"], "ma_ngoai": t["ma_ngoai"]} for t in than["tuyen"]
               if t["ma_ngoai"] not in co_chu and t.get("bang_chung") != token_dung(t["ma_ngoai"])]
        return 200, {"da_nhan": len(than["tuyen"]) - len(can), "xung_dot": [], "can_bang_chung": can}

    return gui, goi


def _bang_chung(**theo_ma):
    da_lay: list[str] = []

    async def lay(tk):
        da_lay.append(str(tk.external_account_id))
        return theo_ma.get(str(tk.external_account_id), f"token-{tk.external_account_id}")

    return lay, da_lay


@_dong_bo
async def test_trang_moi_thi_nop_token_cua_dung_trang_ay_lam_bang_chung(qua_cong):
    gui, goi = _cong_gia(co_chu={"100"})
    lay, da_lay = _bang_chung()

    kq = await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100"), _tk(Channel.FACEBOOK, "200")),
                              gui=gui, bang_chung=lay)

    # Lượt đầu không mang token nào; chỉ Trang cổng đòi mới được nộp, ở lượt hai.
    assert [[t.get("bang_chung") for t in lan["tuyen"]] for lan in goi] == [
        [None, None], [None, "token-200"]]
    assert da_lay == ["200"]
    assert kq.ok and kq.so_tuyen == 2 and kq.chua_chung_minh == ()


@_dong_bo
async def test_moi_tuyen_da_giu_thi_khong_lay_token_nao_ra_khoi_kho(qua_cong):
    gui, goi = _cong_gia(co_chu={"100", "oa-1"})
    lay, da_lay = _bang_chung()

    await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100"),
                                          _tk(Channel.ZALO_OA, "oa-1", id_=ID_OA)), gui=gui, bang_chung=lay)

    # Hai phút khai một lần: lần nào cũng giải mã token và gửi đi là rủi ro không đổi lấy gì.
    assert len(goi) == 1 and da_lay == []


@pytest.mark.parametrize("token", ["token-cua-trang-khac", "", ConnectionError("kho bí mật hỏng")])
@_dong_bo
async def test_khong_chung_minh_duoc_thi_noi_ten_trang_va_bao_do(qua_cong, token):
    gui, _ = _cong_gia()

    async def lay(tk):
        if isinstance(token, Exception):
            raise token
        return token

    kq = await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100", ten="Blanica Hà Nội")),
                              gui=gui, bang_chung=lay)

    assert kq.ok is True and kq.chua_chung_minh == ("Blanica Hà Nội",) and kq.so_tuyen == 0
    dk = cnt.dieu_kien()
    assert dk["muc"] == "do" and "Blanica Hà Nội" in dk["viec"] and "đăng nhập lại" in dk["viec"].lower()


@_dong_bo
async def test_zalo_oa_can_dang_nhap_lai_van_giu_tuyen_con_facebook_thi_khong(qua_cong):
    gui, goi = _gui_ghi_lai()

    await cnt.khai_tuyen(liet_ke=_liet_ke(
        _tk(Channel.ZALO_OA, "oa-1", id_=ID_OA, status=AccountStatus.REAUTH_REQUIRED),
        _tk(Channel.FACEBOOK, "100", status=AccountStatus.REAUTH_REQUIRED),
        _tk(Channel.ZALO_OA, "oa-2", status=AccountStatus.DISABLED)), gui=gui)

    # Webhook Zalo OA của cửa hàng vẫn nhận tin khi token gửi đã hết hạn, và
    # Zalo không có đường lấy bù: nhả tuyến lúc này là tin khách mất hẳn.
    # Webhook Meta của cửa hàng thì từ chối tài khoản ở trạng thái ấy.
    assert [t["ma_ngoai"] for t in goi[0][2]["tuyen"]] == ["oa-1"]


@_dong_bo
async def test_khai_toan_bo_tai_khoan_dang_nhan_tin_cua_cac_kenh_qua_cong(qua_cong):
    gui, goi = _gui_ghi_lai()
    ds = _liet_ke(
        _tk(Channel.FACEBOOK, "100"),
        _tk(Channel.INSTAGRAM, "ig-1", status=AccountStatus.DEGRADED),
        _tk(Channel.ZALO_OA, "oa-1", id_=ID_OA),
        _tk(Channel.TELEGRAM, "bot"),                                   # tự kéo tin, không qua cổng
        _tk(Channel.FACEBOOK, "300", status=AccountStatus.PENDING),      # chưa bật: chưa giữ tuyến
        _tk(Channel.FACEBOOK, "400", status=AccountStatus.DISABLED),
    )

    kq = await cnt.khai_tuyen(liet_ke=ds, gui=gui)

    (url, dau, than), = goi
    assert url == "http://cskh-cong:8000/tuyen"
    assert dau == {"x-cua-hang": "shopa", "x-khoa-cong": "khoa-cua-shop-a"}
    assert sorted((t["kenh"], t["ma_ngoai"], t["duong"]) for t in than["tuyen"]) == [
        ("facebook", "100", "/webhook/native/meta"),
        ("instagram", "ig-1", "/webhook/native/meta"),
        ("zalo_oa", "oa-1", f"/webhook/native/zalo-oa/{ID_OA}"),
    ]
    assert kq.ok and kq.so_tuyen == 3 and cnt.dieu_kien()["muc"] == "xanh"


@_dong_bo
async def test_ung_dung_rieng_thi_tai_khoan_kenh_ay_khong_vao_loi_khai(qua_cong, monkeypatch):
    monkeypatch.setitem(cau_hinh_dong._gia_tri, "META_APP_ID", "app-rieng-cua-shop")
    gui, goi = _gui_ghi_lai()

    await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100"),
                                          _tk(Channel.ZALO_OA, "oa-1", id_=ID_OA)), gui=gui)

    # Trang nối bằng ứng dụng riêng nhận webhook thẳng về cửa hàng. Giữ tuyến ở
    # cổng cho nó chỉ để chặn cửa hàng khác một cách vô cớ.
    assert [t["kenh"] for t in goi[0][2]["tuyen"]] == ["zalo_oa"]


@_dong_bo
async def test_doc_tai_khoan_hong_thi_khong_gui_loi_khai_rong(qua_cong):
    gui, goi = _gui_ghi_lai()

    async def hong():
        raise ConnectionError("CSDL đang khởi động lại")

    kq = await cnt.khai_tuyen(liet_ke=hong, gui=gui)

    # Khai là khai TOÀN BỘ: gửi danh sách rỗng lúc này là bảo cổng "tôi đã gỡ
    # hết", cổng cắt tuyến, và tin của mọi Trang ngừng về.
    assert goi == [] and kq.ok is False
    assert cnt.dieu_kien()["muc"] == "do"


@pytest.mark.parametrize("tra", [ConnectionError("không tới được cổng"), (401, {}), (503, {})])
@_dong_bo
async def test_cong_khong_nhan_loi_khai_thi_bang_dieu_kien_do_len(qua_cong, tra):
    gui, _ = _gui_ghi_lai(tra)

    kq = await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100")), gui=gui)

    assert kq.ok is False
    dk = cnt.dieu_kien()
    assert dk["muc"] == "do" and "tin" in dk["viec"]


@_dong_bo
async def test_trang_dang_thuoc_cua_hang_khac_thi_noi_ten_trang_ra(qua_cong):
    gui, _ = _gui_ghi_lai((200, {"da_nhan": 1, "xung_dot": [{"kenh": "facebook", "ma_ngoai": "100"}]}))

    kq = await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100", ten="Blanica Hà Nội"),
                                               _tk(Channel.FACEBOOK, "200")), gui=gui)

    assert kq.ok is True and kq.xung_dot == ("Blanica Hà Nội",)
    dk = cnt.dieu_kien()
    assert dk["muc"] == "do" and "Blanica Hà Nội" in dk["viec"]


# ---------------------------------------------- hai phía nói cùng một thứ tiếng

@_dong_bo
async def test_loi_khai_cua_cua_hang_duoc_cong_that_nhan_va_dan_tin_ve(qua_cong, tmp_path):
    """Cửa hàng thật khai với cổng thật: lệch tên trường hay đường dẫn là đỏ ở đây."""
    from agent.api.cong_nen_tang import CauHinhCong, tao_ung_dung
    from agent.cong_nen_tang.chu_ky import ky_meta

    so = tmp_path / "so.json"
    so.write_text(json.dumps({"cua_hang": {"shopa": {
        "ten_mien": "shopa.vi-du.vn", "noi_bo": "http://cskh-shopa-app:8000",
        "khoa_sha256": hashlib.sha256(b"khoa-cua-shop-a").hexdigest()}}}), encoding="utf-8")
    da_chuyen: list[str] = []

    async def vao_cua_hang(url, than, dau):
        da_chuyen.append(url)
        return 200

    async def nen_tang(kenh, ma_ngoai, token):
        return token == f"token-{ma_ngoai}"

    cong = TestClient(tao_ung_dung(CauHinhCong(
        meta_app_secret="bi-mat-chung", meta_verify_token="v", so_cua_hang=so,
        bang_tuyen=tmp_path / "t.sqlite"), gui=vao_cua_hang, xac_minh=nen_tang), follow_redirects=False)

    async def gui(url, dau, than):
        r = cong.put(url.removeprefix("http://cskh-cong:8000"), headers=dau, json=than)
        return r.status_code, r.json()

    lay, _ = _bang_chung()
    kq = await cnt.khai_tuyen(liet_ke=_liet_ke(_tk(Channel.FACEBOOK, "100"),
                                               _tk(Channel.ZALO_OA, "oa-1", id_=ID_OA)),
                              gui=gui, bang_chung=lay)
    assert kq.ok and kq.so_tuyen == 2 and kq.xung_dot == () and kq.chua_chung_minh == ()

    lo = json.dumps({"object": "page", "entry": [{"id": "100", "messaging": []}]}).encode()
    cong.post("/webhook/native/meta", content=lo,
              headers={"x-hub-signature-256": ky_meta("bi-mat-chung", lo)})
    cong.post("/webhook/native/zalo-oa", content=json.dumps({"recipient": {"id": "oa-1"}}).encode())
    assert da_chuyen == ["http://cskh-shopa-app:8000/webhook/native/meta",
                         f"http://cskh-shopa-app:8000/webhook/native/zalo-oa/{ID_OA}"]

    # Sau đăng nhập, cổng đưa trình duyệt về đúng cửa hàng theo `state` cửa hàng đã bọc.
    r = cong.get("/noi/meta/callback", params={"code": "c", "state": cnt.boc_state("xyz")})
    assert r.headers["location"].startswith("https://shopa.vi-du.vn/api/connect/meta/callback?")


# -------------------------------------------------------------------- vòng nền

@_dong_bo
async def test_vong_khai_chi_ghi_su_kien_khi_doi_trang_thai(qua_cong, monkeypatch):
    lan = iter([cnt.KetQuaKhai(False, "không gọi được cổng (ConnectError)"),
                cnt.KetQuaKhai(False, "không gọi được cổng (ConnectError)"),
                cnt.KetQuaKhai(True, so_tuyen=2),
                cnt.KetQuaKhai(True, so_tuyen=2, xung_dot=("Blanica Hà Nội",))])

    async def khai_gia(**k):
        return next(lan)

    da_ghi: list[str] = []

    async def ghi(loi):
        da_ghi.append(loi)

    monkeypatch.setattr(cnt, "khai_tuyen", khai_gia)

    await cnt.vong_khai_tuyen(moi_giay=0, log_error=ghi, so_vong=4)

    # Hai phút một dòng lỗi y hệt là thứ nhật ký người ta thôi đọc; còn một lỗi
    # MỚI (Trang rơi vào tay cửa hàng khác) thì phải có dòng riêng.
    assert len(da_ghi) == 2
    assert "không gọi được cổng" in da_ghi[0] and "Blanica Hà Nội" in da_ghi[1]


@_dong_bo
async def test_khong_dung_cong_thi_vong_khai_thoat_ngay(monkeypatch):
    monkeypatch.setattr(settings, "cong_nen_tang_url", "")

    async def khong_duoc_goi(**k):
        raise AssertionError("đã khai tuyến dù không dùng cổng")

    monkeypatch.setattr(cnt, "khai_tuyen", khong_duoc_goi)

    await cnt.vong_khai_tuyen(moi_giay=0, so_vong=3)


# --------------------------------------------------- màn Thiết lập nền tảng

def test_dung_ung_dung_chung_thi_khong_chi_dia_chi_cua_cua_hang_de_khai(qua_cong, monkeypatch):
    from agent.api.integrations import ket_noi_tich_hop as knth

    meta = knth._url_nen_tang("ung_dung_meta")
    zalo = knth._url_nen_tang("ung_dung_zalo_oa")

    # Địa chỉ của riêng cửa hàng không được khai trong ứng dụng dùng chung. Hiện
    # nó kèm nút chép là mời chủ cửa hàng đi dán vào một nơi họ không có quyền.
    for ds in (meta, zalo):
        assert len(ds) == 1 and ds[0]["chep_duoc"] is False
        assert "shopa.vi-du.vn" not in ds[0]["url"] and "nhà cung cấp" in ds[0]["ghi_chu"]

    monkeypatch.setitem(cau_hinh_dong._gia_tri, "META_APP_ID", "app-rieng-cua-shop")
    rieng = knth._url_nen_tang("ung_dung_meta")
    assert [u["url"] for u in rieng] == ["https://shopa.vi-du.vn/api/connect/meta/callback",
                                         "https://shopa.vi-du.vn/webhook/native/meta"]

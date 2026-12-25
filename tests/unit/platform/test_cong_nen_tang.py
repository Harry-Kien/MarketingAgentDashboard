"""
Cổng nền tảng: MỘT ứng dụng Meta / Zalo OA của nhà cung cấp cho MỌI cửa hàng.

Meta và Zalo chỉ cho mỗi ứng dụng một địa chỉ webhook và một địa chỉ quay về
sau đăng nhập, còn mỗi cửa hàng là một container riêng. Cổng đứng giữa: nhận
một lần rồi chia về đúng cửa hàng. Chia nhầm ở đây là tin khách của cửa hàng
này lọt sang cửa hàng khác — nên mọi ca dưới đây canh đúng chỗ ấy.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.cong_nen_tang.bang_tuyen import BangTuyen
from agent.cong_nen_tang.so_cua_hang import SoCuaHang
import agent.api.cong_nen_tang as cong_mod
from agent.api.cong_nen_tang import CauHinhCong, tao_ung_dung

REPO = Path(__file__).resolve().parents[3]

BI_MAT_APP = "bi-mat-ung-dung-thu"
VERIFY = "verify-thu"
KHOA = {"shopa": "khoa-cua-shop-a", "shopb": "khoa-cua-shop-b"}
META = "/webhook/native/meta"
OA_A = "/webhook/native/zalo-oa/11111111-1111-1111-1111-111111111111"


def _ky(than: bytes, bi_mat: str = BI_MAT_APP) -> str:
    return "sha256=" + hmac.new(bi_mat.encode(), than, hashlib.sha256).hexdigest()


def _ghi_so(tep: Path, cac_ma=("shopa", "shopb"), tam_dung=()) -> None:
    tep.write_text(json.dumps({"cua_hang": {
        ma: {"ten_mien": f"{ma}.vi-du.vn", "noi_bo": f"http://cskh-{ma}-app:8000",
             "khoa_sha256": hashlib.sha256(KHOA[ma].encode()).hexdigest(),
             "dang_chay": ma not in tam_dung}
        for ma in cac_ma}}), encoding="utf-8")


class _Cong:
    """Một cổng thật (SQLite thật, sổ cửa hàng thật) với đường chuyển tiếp ghi lại."""

    def __init__(self, tmp_path: Path, *, tra: dict[str, object] | None = None,
                 verify: str = VERIFY, bi_mat: str = BI_MAT_APP) -> None:
        self.so = tmp_path / "cua_hang.json"
        _ghi_so(self.so)
        self.da_gui: list[tuple[str, bytes, dict[str, str]]] = []
        self._tra = tra or {}

        async def gui(url: str, than: bytes, dau: dict[str, str]) -> int:
            self.da_gui.append((url, than, dau))
            kq = next((v for k, v in self._tra.items() if k in url), 200)
            if isinstance(kq, Exception):
                raise kq
            return int(kq)  # type: ignore[arg-type]

        self.da_hoi: list[tuple[str, str]] = []
        self.nen_tang_chet = False
        self.khi_hoi_nen_tang = None          # việc xảy ra TRONG lúc cổng đang chờ nền tảng trả lời

        async def xac_minh(kenh: str, ma_ngoai: str, token: str) -> bool:
            """Đóng vai Meta / Zalo: token của Trang nào thì chỉ nhận đúng Trang ấy."""
            self.da_hoi.append((kenh, ma_ngoai))
            if self.khi_hoi_nen_tang:
                self.khi_hoi_nen_tang()
            if self.nen_tang_chet:
                raise ConnectionError("không gọi được nền tảng")
            return token == f"token-{ma_ngoai}"

        self.app = tao_ung_dung(CauHinhCong(
            meta_app_secret=bi_mat, meta_verify_token=verify,
            so_cua_hang=self.so, bang_tuyen=tmp_path / "tuyen.sqlite"), gui=gui, xac_minh=xac_minh)
        self.http = TestClient(self.app, follow_redirects=False)

    def khai(self, ma: str, tuyen: list[tuple[str, str, str]], khoa: str | None = None,
             bang_chung: str | None = "dung"):
        """`bang_chung="dung"`: nộp token thật của từng Trang; None: không nộp gì."""
        def muc(k, i, d):
            m = {"kenh": k, "ma_ngoai": i, "duong": d}
            if bang_chung is not None:
                m["bang_chung"] = f"token-{i}" if bang_chung == "dung" else bang_chung
            return m
        return self.http.put("/tuyen", headers={
            "x-cua-hang": ma, "x-khoa-cong": KHOA[ma] if khoa is None else khoa},
            json={"tuyen": [muc(*t) for t in tuyen]})

    def meta(self, payload: dict, chu_ky: str | None = None):
        than = json.dumps(payload).encode()
        return self.http.post(META, content=than, headers={
            "x-hub-signature-256": _ky(than) if chu_ky is None else chu_ky})


def _lo(*trang: str, loai: str = "page") -> dict:
    return {"object": loai, "entry": [
        {"id": t, "time": 1, "messaging": [{"sender": {"id": f"khach-{t}"},
                                            "message": {"text": f"tin cho {t}"}}]}
        for t in trang]}


@pytest.fixture
def cong(tmp_path):
    return _Cong(tmp_path)


# ------------------------------------------------------------ chia webhook Meta

def test_lo_gom_trang_cua_hai_cua_hang_thi_moi_noi_chi_nhan_phan_cua_minh(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    cong.khai("shopb", [("facebook", "200", META)])

    r = cong.meta(_lo("100", "200"))

    assert r.status_code == 200
    theo_noi = {url: (than, dau) for url, than, dau in cong.da_gui}
    assert set(theo_noi) == {"http://cskh-shopa-app:8000" + META, "http://cskh-shopb-app:8000" + META}
    than_a, dau_a = theo_noi["http://cskh-shopa-app:8000" + META]
    assert [e["id"] for e in json.loads(than_a)["entry"]] == ["100"]
    assert b"tin cho 200" not in than_a          # tin của cửa hàng B không tới A
    # Thân đã tách khác byte với thân Meta ký, nên cổng ký lại bằng bí mật ứng
    # dụng: cửa hàng vẫn tự kiểm chữ ký như trước, không phải tin lời cổng.
    assert dau_a["x-hub-signature-256"] == _ky(than_a)


def test_chu_ky_sai_thi_tu_choi_va_khong_chuyen_gi(cong):
    cong.khai("shopa", [("facebook", "100", META)])

    r = cong.meta(_lo("100"), chu_ky=_ky(b"than khac"))

    # Cổng KÝ LẠI phần chuyển đi. Không kiểm chữ ký vào thì ai cũng nhờ cổng ký
    # được một tin bịa cho bất kỳ cửa hàng nào.
    assert r.status_code == 401
    assert cong.da_gui == []


def test_trang_chua_ai_khai_thi_khong_chuyen_va_co_dem_lai(cong):
    cong.khai("shopa", [("facebook", "100", META)])

    r = cong.meta(_lo("100", "999"))

    # 200 để Meta không gửi lại mãi một Trang không ai nhận — nhưng phải ĐẾM,
    # nếu không thì tin rơi mà không ai biết.
    assert r.status_code == 200
    assert len(cong.da_gui) == 1
    assert cong.http.get("/trang-thai").json()["dem"]["khong_tuyen"] == 1


def test_instagram_di_theo_tuyen_rieng_khong_lan_voi_trang_trung_ma(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    cong.khai("shopb", [("instagram", "100", META)])

    cong.meta(_lo("100", loai="instagram"))

    assert [url for url, _, _ in cong.da_gui] == ["http://cskh-shopb-app:8000" + META]


@pytest.mark.parametrize("hong", [503, ConnectionError("container đang khởi động lại")])
def test_cua_hang_khong_nhan_duoc_thi_bao_meta_gui_lai(tmp_path, hong):
    cong = _Cong(tmp_path, tra={"shopa": hong})
    cong.khai("shopa", [("facebook", "100", META)])
    cong.khai("shopb", [("facebook", "200", META)])

    r = cong.meta(_lo("100", "200"))

    # Trả 200 ở đây là Meta coi như đã giao: tin của cửa hàng A mất hẳn. Cửa
    # hàng B nhận hai lần cũng vô hại — hộp thư chống trùng theo khoá tin.
    assert r.status_code == 503
    assert len(cong.da_gui) == 2


@pytest.mark.parametrize("ma_tra", [401, 408, 429])
def test_cua_hang_qua_tai_tam_thoi_thi_cung_bao_gui_lai(tmp_path, ma_tra):
    cong = _Cong(tmp_path, tra={"shopa": ma_tra})
    cong.khai("shopa", [("facebook", "100", META)])

    assert cong.meta(_lo("100")).status_code == 503


def test_mot_cua_hang_hong_KEO_DAI_khong_bat_nen_tang_gui_lai_mai_cho_moi_cua_hang(tmp_path, caplog):
    """
    Lô của Meta chở tin của NHIỀU cửa hàng, và 503 là cho cả lô. Một cửa hàng
    hỏng mãi (đổi bí mật mà sót `cong noi`: 401 vĩnh viễn) thì cổng trả 503 mãi,
    Meta gửi lại mãi rồi tắt webhook của CẢ ứng dụng — tức là của mọi cửa hàng.
    Quá hạn chờ thì cổng thôi xin gửi lại THAY cho cửa hàng ấy, và phải kêu.
    """
    cong = _Cong(tmp_path, tra={"shopa": 401})
    cong.khai("shopa", [("facebook", "100", META)])
    cong.khai("shopb", [("facebook", "200", META)])
    lop = cong.app.state.cong
    gio = [1000.0]
    lop._dong_ho = lambda: gio[0]

    assert cong.meta(_lo("100", "200")).status_code == 503      # hỏng thoáng qua: vẫn xin gửi lại
    gio[0] += cong_mod.NGAT_SAU_GIAY - 1
    assert cong.meta(_lo("100", "200")).status_code == 503      # chưa quá hạn

    gio[0] += 2
    with caplog.at_level(logging.ERROR):
        r = cong.meta(_lo("100", "200"))

    assert r.status_code == 200 and r.json()["da_chuyen"] == 1   # shopb vẫn nhận, Meta thôi gửi lại
    assert _dem(cong)["cua_hang_ngat"] == 1
    assert _dong(caplog, "shopa") and _dong(caplog, "cong noi")


def test_cua_hang_len_lai_thi_het_ngat_va_lan_hong_sau_lai_duoc_cho(tmp_path):
    cong = _Cong(tmp_path, tra={"shopa": 503})
    cong.khai("shopa", [("facebook", "100", META)])
    lop = cong.app.state.cong
    gio = [1000.0]
    lop._dong_ho = lambda: gio[0]

    cong.meta(_lo("100"))
    gio[0] += cong_mod.NGAT_SAU_GIAY + 1
    assert cong.meta(_lo("100")).status_code == 200              # đang ngắt
    # Cổng VẪN thử giao mỗi lần — không thử thì không bao giờ biết nó đã lên lại.
    assert len(cong.da_gui) == 2

    cong._tra["shopa"] = 200
    assert cong.meta(_lo("100")).json()["da_chuyen"] == 1

    cong._tra["shopa"] = 503
    assert cong.meta(_lo("100")).status_code == 503              # hỏng MỚI: lại được chờ


# Đường Zalo OA cổng KHÔNG kiểm chữ ký (cửa hàng kiểm), nên ai biết mã OA cũng
# gõ vào được và làm cửa hàng trả 401. Câu trả lời ấy nói về NGƯỜI GỬI, không
# nói gì về sức khoẻ cửa hàng — nó không được phép bật, kéo dài hay xoá chuỗi
# hỏng mà bộ ngắt đang đếm.

def _zalo(cong, oa: str = "oa-1"):
    return cong.http.post("/webhook/native/zalo-oa", content=json.dumps({"oa_id": oa}).encode())


def _cong_co_dong_ho(tmp_path, tra):
    cong = _Cong(tmp_path, tra=tra)
    cong.khai("shopa", [("facebook", "100", META), ("zalo_oa", "oa-1", OA_A)])
    gio = [1000.0]
    cong.app.state.cong._dong_ho = lambda: gio[0]
    return cong, gio


def test_su_kien_zalo_gia_khong_bat_duoc_bo_ngat_cua_cua_hang(tmp_path, caplog):
    cong, gio = _cong_co_dong_ho(tmp_path, {"zalo-oa": 401})

    with caplog.at_level(logging.WARNING):
        r = _zalo(cong)

    # Không xin gửi lại (gửi lại một sự kiện sai chữ ký thì vẫn sai), nhưng
    # phải ĐẾM và kêu: nếu đây là Zalo thật thì Secret Key ở cửa hàng đang lệch
    # và tin của OA này đang mất.
    assert (r.status_code, r.json()) == (200, {"ok": True, "da_chuyen": 0})
    assert _dem(cong)["zalo_chu_ky_sai"] == 1 and _dem(cong)["cua_hang_hong"] == 0
    assert _dong(caplog, "shopa") and _dong(caplog, "Secret Key")

    # Mười phút sau cửa hàng hỏng THẬT một nhịp (đang dựng lại): đây là lần
    # hỏng đầu tiên, tin của nó phải được xin gửi lại chứ không bị bỏ.
    gio[0] += cong_mod.NGAT_SAU_GIAY + 1
    cong._tra = {"zalo-oa": 401, "shopa": 503}
    assert cong.meta(_lo("100")).status_code == 503
    assert _dem(cong)["cua_hang_ngat"] == 0


def test_su_kien_zalo_gia_khong_xoa_duoc_chuoi_hong_dang_dem(tmp_path):
    cong, gio = _cong_co_dong_ho(tmp_path, {"zalo-oa": 503})

    assert _zalo(cong).status_code == 503        # đường Zalo của shopa hỏng thật
    gio[0] += cong_mod.NGAT_SAU_GIAY - 1
    cong._tra = {"zalo-oa": 401}
    _zalo(cong)                                  # cửa hàng "trả lời" 401 cho một sự kiện bịa
    gio[0] += 2
    cong._tra = {"zalo-oa": 503}

    # Xoá được chuỗi hỏng bằng sự kiện bịa là giữ được cổng trả 503 mãi cho một
    # cửa hàng hỏng thật — đúng thứ bộ ngắt sinh ra để chặn.
    assert _zalo(cong).status_code == 200
    assert _dem(cong)["cua_hang_ngat"] == 1


@pytest.mark.parametrize("ten_dau", ["x-zevent-signature", "x-zevent-timestamp", "content-type"])
def test_dau_zalo_ngoai_ascii_bi_tu_choi_truoc_khi_toi_cua_hang(tmp_path, ten_dau):
    """
    Đầu Zalo đi nguyên văn sang cửa hàng. Giá trị ngoài ASCII thì thư viện gửi
    ném lỗi NGAY Ở CỔNG, trước khi cửa hàng được hỏi — và lỗi ấy từng được tính
    là "không gọi được cửa hàng": người lạ bật được bộ ngắt bằng một cái đầu.
    """
    cong, _ = _cong_co_dong_ho(tmp_path, {})

    r = cong.http.post("/webhook/native/zalo-oa", content=json.dumps({"oa_id": "oa-1"}).encode(),
                       headers={ten_dau: "mac=\u00e9".encode("latin-1")})

    assert r.status_code == 400
    assert cong.da_gui == [] and cong.app.state.cong._hong_tu == {}


@pytest.mark.parametrize("gia_tri", [b" mac=abc", b"mac=abc ", b"mac=a\tbc"])
def test_dau_zalo_co_khoang_trang_o_ria_cung_bi_tu_choi(tmp_path, gia_tri):
    # Máy chủ HTTP thường đã cắt khoảng trắng ở rìa, nhưng cổng không được DỰA
    # vào điều đó: giá trị như vậy làm thư viện gửi từ chối dựng yêu cầu.
    cong, _ = _cong_co_dong_ho(tmp_path, {})

    r = cong.http.post("/webhook/native/zalo-oa", content=json.dumps({"oa_id": "oa-1"}).encode(),
                       headers={"x-zevent-signature": gia_tri})

    assert r.status_code == 400 and cong.da_gui == []


@pytest.mark.parametrize("loi", [
    UnicodeEncodeError("ascii", "\u00e9", 0, 1, "thu"),
    # Lỗi này thuộc họ "lỗi truyền tải" của httpx nhưng nghĩa là yêu cầu CỦA
    # CỔNG dựng sai (đầu không hợp lệ) — cửa hàng chưa hề được hỏi.
    httpx.LocalProtocolError("Illegal header value"),
    httpx.UnsupportedProtocol("thiếu http://"),
])
def test_loi_khong_phai_mang_tren_duong_chua_kiem_nguoi_gui_khong_bat_bo_ngat(tmp_path, loi):
    """
    Lớp thứ hai, cho thứ đầu vào chưa ai nghĩ tới: trên đường cổng chưa kiểm
    người gửi, chỉ lỗi nói rằng KHÔNG TỚI ĐƯỢC cửa hàng mới là bằng chứng cửa
    hàng hỏng. Lỗi khác có thể do chính nội dung người lạ gửi gây ra.
    """
    cong, gio = _cong_co_dong_ho(tmp_path, {"zalo-oa": loi})

    assert _zalo(cong).status_code == 503        # chưa giao được: vẫn xin gửi lại
    assert cong.app.state.cong._hong_tu == {}
    gio[0] += cong_mod.NGAT_SAU_GIAY + 1
    cong._tra = {"zalo-oa": ConnectionError("container đang khởi động lại")}

    assert _zalo(cong).status_code == 503        # lần hỏng THẬT đầu tiên: được chờ, không bị bỏ
    assert _dem(cong)["cua_hang_ngat"] == 0


@pytest.mark.parametrize("loi", [
    httpx.ConnectError("từ chối kết nối"), httpx.ReadTimeout("quá hạn"),
    httpx.RemoteProtocolError("đứt giữa chừng"), ConnectionError("container đang khởi động lại")])
def test_loi_mang_that_tren_duong_zalo_van_duoc_tinh_vao_bo_ngat(tmp_path, loi):
    # Thu hẹp quá tay thì cửa hàng chết hẳn sẽ giữ cổng trả 503 mãi cho Zalo.
    cong, gio = _cong_co_dong_ho(tmp_path, {"zalo-oa": loi})

    assert _zalo(cong).status_code == 503
    gio[0] += cong_mod.NGAT_SAU_GIAY + 1
    assert _zalo(cong).status_code == 200 and _dem(cong)["cua_hang_ngat"] == 1


def test_duong_zalo_hong_keo_dai_khong_ngat_luon_duong_meta(tmp_path):
    cong, gio = _cong_co_dong_ho(tmp_path, {"zalo-oa": 503})

    assert _zalo(cong).status_code == 503
    gio[0] += cong_mod.NGAT_SAU_GIAY + 1
    assert _zalo(cong).status_code == 200        # đường Zalo của shopa: đã quá hạn, ngắt

    # Đường Meta của cùng cửa hàng chưa hỏng lần nào: lần hỏng đầu của NÓ vẫn
    # được chờ. Gộp hai đường vào một chuỗi là để đường này quyết thay đường kia.
    cong._tra = {"zalo-oa": 503, "shopa": 503}
    assert cong.meta(_lo("100")).status_code == 503


def test_cua_hang_tu_choi_4xx_thi_khong_bat_meta_gui_lai(tmp_path):
    cong = _Cong(tmp_path, tra={"shopa": 404})
    cong.khai("shopa", [("facebook", "100", META)])

    r = cong.meta(_lo("100"))

    # Gửi lại một lô mà cửa hàng đã TỪ CHỐI thì kết quả vẫn thế, và Meta tắt
    # webhook của cả ứng dụng nếu lỗi kéo dài — tức là của mọi cửa hàng.
    assert r.status_code == 200
    assert cong.http.get("/trang-thai").json()["dem"]["cua_hang_tu_choi"] == 1


def test_loai_su_kien_la_khong_lam_no_cong(cong):
    r = cong.meta({"object": "permissions", "entry": [{"id": "1"}]})

    assert r.status_code == 200
    assert cong.http.get("/trang-thai").json()["dem"]["khong_ho_tro"] == 1


# --------------------------------------------------------------- xác minh Meta

def test_xac_minh_webhook_chi_nhan_dung_verify_token(cong):
    dung = cong.http.get(META, params={"hub.mode": "subscribe", "hub.verify_token": VERIFY,
                                       "hub.challenge": "4242"})
    sai = cong.http.get(META, params={"hub.mode": "subscribe", "hub.verify_token": "khac",
                                      "hub.challenge": "4242"})

    assert (dung.status_code, dung.text) == (200, "4242")
    assert sai.status_code == 403


def test_chua_dat_verify_token_thi_khong_ai_xac_minh_duoc(tmp_path):
    cong = _Cong(tmp_path, verify="")

    r = cong.http.get(META, params={"hub.mode": "subscribe", "hub.verify_token": "",
                                    "hub.challenge": "4242"})

    assert r.status_code == 403


# -------------------------------------------------------------------- khai tuyến

def test_khai_tuyen_can_dung_khoa_cua_chinh_cua_hang(cong):
    assert cong.khai("shopa", [("facebook", "100", META)], khoa="doan-mo").status_code == 401
    assert cong.khai("shopa", [("facebook", "100", META)], khoa=KHOA["shopb"]).status_code == 401
    assert cong.meta(_lo("100")).status_code == 200 and cong.da_gui == []


def test_cua_hang_khong_cuop_duoc_tuyen_cua_cua_hang_khac(cong):
    cong.khai("shopa", [("facebook", "100", META)])

    r = cong.khai("shopb", [("facebook", "100", META), ("facebook", "200", META)])

    assert r.status_code == 200
    # Báo xung đột nhưng không nói AI đang giữ: tên cửa hàng khác là chuyện riêng.
    assert r.json()["xung_dot"] == [{"kenh": "facebook", "ma_ngoai": "100"}]
    assert r.json()["da_nhan"] == 1
    cong.meta(_lo("100"))
    assert [url for url, _, _ in cong.da_gui] == ["http://cskh-shopa-app:8000" + META]


@pytest.mark.parametrize("bang_chung", [None, "", "token-999", "x" * 5000])
def test_tuyen_moi_phai_co_bang_chung_kiem_soat_trang(cong, bang_chung):
    """
    Cửa hàng tự khai mã Trang. Tin lời khai là ai khai trước một Trang KHÔNG
    phải của mình thì nhận tin của Trang ấy — chủ cửa hàng chỉ cần tạo tay một
    tài khoản kênh mang mã Trang của người khác.
    """
    r = cong.khai("shopb", [("facebook", "100", META)], bang_chung=bang_chung)

    assert r.status_code == 200
    assert r.json() == {"da_nhan": 0, "xung_dot": [],
                        "can_bang_chung": [{"kenh": "facebook", "ma_ngoai": "100"}]}
    cong.meta(_lo("100"))
    assert cong.da_gui == []
    # Chủ thật vẫn nối được: kẻ khai trước không giữ được chỗ.
    assert cong.khai("shopa", [("facebook", "100", META)]).json()["da_nhan"] == 1


def test_tuyen_da_giu_thi_khai_lai_khong_can_bang_chung_va_khong_hoi_nen_tang(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    cong.da_hoi.clear()

    r = cong.khai("shopa", [("facebook", "100", META)], bang_chung=None)

    # Hai phút khai lại một lần: mỗi lần lại nộp token và hỏi Meta là đưa token
    # của mọi Trang đi vòng quanh vô ích.
    assert r.json()["da_nhan"] == 1 and r.json()["can_bang_chung"] == []
    assert cong.da_hoi == []


def test_nen_tang_khong_tra_loi_thi_chua_nhan_tuyen_va_khong_no(cong):
    cong.nen_tang_chet = True

    r = cong.khai("shopa", [("facebook", "100", META)])

    assert r.status_code == 200
    assert r.json()["can_bang_chung"] == [{"kenh": "facebook", "ma_ngoai": "100"}]


def test_thieu_bang_chung_cho_trang_moi_khong_lam_roi_tuyen_dang_chay(cong):
    cong.khai("shopa", [("facebook", "100", META)])

    cong.khai("shopa", [("facebook", "100", META), ("facebook", "101", META)], bang_chung=None)

    cong.meta(_lo("100"))
    assert len(cong.da_gui) == 1


def test_tuyen_vua_duoc_nha_trong_luc_cong_dang_cho_nen_tang_cung_khong_lot_qua(cong, tmp_path):
    """
    Trang 100 đang của shopb. shopa khai 100 (không bằng chứng) kèm một Trang
    khác có bằng chứng. Nếu cổng xét "có cần bằng chứng không" TRƯỚC rồi mới
    ghi, thì shopb nhả 100 đúng trong lúc cổng chờ nền tảng là 100 vào tay
    shopa mà không ai chứng minh gì — và tin của khách shopb chảy sang shopa.
    """
    cong.khai("shopb", [("facebook", "100", META)])
    cong.khi_hoi_nen_tang = lambda: BangTuyen(tmp_path / "tuyen.sqlite").khai("shopb", [])

    r = cong.http.put("/tuyen", headers={"x-cua-hang": "shopa", "x-khoa-cong": KHOA["shopa"]}, json={
        "tuyen": [{"kenh": "facebook", "ma_ngoai": "100", "duong": META},
                  {"kenh": "facebook", "ma_ngoai": "101", "duong": META, "bang_chung": "token-101"}]})

    assert r.json() == {"da_nhan": 1, "xung_dot": [],
                        "can_bang_chung": [{"kenh": "facebook", "ma_ngoai": "100"}]}
    cong.meta(_lo("100"))
    assert cong.da_gui == []


def test_bang_tuyen_tu_no_khong_nhan_tuyen_vo_chu_khi_thieu_bang_chung(tmp_path):
    bang = BangTuyen(tmp_path / "t.sqlite")

    # Mặc định là "chưa chứng minh gì": quên truyền thì hỏng-đóng.
    assert bang.khai("shopa", [("facebook", "100", META)]) == ([], [("facebook", "100")])
    assert bang.tim("facebook", "100") is None

    assert bang.khai("shopa", [("facebook", "100", META)],
                     da_chung_minh={("facebook", "100")}) == ([], [])
    assert bang.tim("facebook", "100") == ("shopa", META)
    # Đã giữ thì lần sau không cần chứng minh lại.
    assert bang.khai("shopa", [("facebook", "100", META)]) == ([], [])


def test_khai_lai_la_khai_toan_bo_tuyen_thoi_khai_thi_duoc_nha(cong):
    cong.khai("shopa", [("facebook", "100", META), ("facebook", "101", META)])
    cong.khai("shopa", [("facebook", "101", META)])        # đã gỡ Trang 100

    assert cong.khai("shopb", [("facebook", "100", META)]).json()["xung_dot"] == []
    cong.meta(_lo("100"))
    assert [url for url, _, _ in cong.da_gui] == ["http://cskh-shopb-app:8000" + META]


@pytest.mark.parametrize("kenh, duong", [
    ("facebook", "/api/users"),                       # mượn cổng gọi API nội bộ
    ("facebook", OA_A),                               # đường của kênh khác
    ("zalo_oa", "/webhook/native/zalo-oa/../../api"),
    ("telegram", META),                               # kênh không đi qua cổng
])
def test_duong_chuyen_tiep_la_bi_tu_choi(cong, kenh, duong):
    r = cong.khai("shopa", [(kenh, "100", duong)])

    assert r.status_code == 422


def test_cua_hang_tam_dung_van_giu_tuyen_nhung_khong_duoc_chuyen_tin(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    _ghi_so(cong.so, tam_dung=("shopa",))

    assert cong.meta(_lo("100")).status_code == 200
    assert cong.da_gui == []
    assert cong.http.get("/trang-thai").json()["dem"]["khong_tuyen"] == 1
    # Tạm dừng không phải bỏ: cửa hàng khác không nhặt được Trang ấy.
    assert cong.khai("shopb", [("facebook", "100", META)]).json()["xung_dot"] == [
        {"kenh": "facebook", "ma_ngoai": "100"}]


def test_cua_hang_da_xoa_thi_trang_cua_no_noi_duoc_cho_khac(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    _ghi_so(cong.so, cac_ma=("shopb",))               # shopa đã bị xoá khỏi dịch vụ

    # Không có đường này thì Trang của một khách dựng lại dưới mã mới bị khoá
    # mãi, và cách gỡ duy nhất là xoá cả bảng tuyến.
    khong_bang_chung = cong.khai("shopb", [("facebook", "100", META)], bang_chung=None).json()
    assert khong_bang_chung["da_nhan"] == 0 and khong_bang_chung["can_bang_chung"]

    assert cong.khai("shopb", [("facebook", "100", META)]).json() == {
        "da_nhan": 1, "xung_dot": [], "can_bang_chung": []}
    cong.meta(_lo("100"))
    assert [url for url, _, _ in cong.da_gui] == ["http://cskh-shopb-app:8000" + META]


def test_mat_so_cua_hang_thi_bao_gui_lai_chu_khong_nuot_tin(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    cong.so.unlink()

    # Sổ mất thì cổng không biết ai là ai. Trả 200 lúc này là bảo Meta "đã
    # giao" cho tin của MỌI cửa hàng.
    assert cong.meta(_lo("100")).status_code == 503
    assert cong.http.post("/webhook/native/zalo-oa", content=b'{"oa_id": "x"}').status_code == 503
    assert cong.da_gui == []


def test_bang_tuyen_con_nguyen_sau_khi_khoi_dong_lai(tmp_path):
    BangTuyen(tmp_path / "t.sqlite").khai("shopa", [("facebook", "100", META)],
                                          da_chung_minh={("facebook", "100")})

    assert BangTuyen(tmp_path / "t.sqlite").tim("facebook", "100") == ("shopa", META)


# ------------------------------------------------------- sổ cửa hàng (đọc tệp)

def test_so_cua_hang_doc_lai_khi_tep_doi_va_thieu_tep_thi_khong_ai_qua(tmp_path):
    tep = tmp_path / "so.json"
    so = SoCuaHang(tep)
    assert so.xac_thuc("shopa", KHOA["shopa"]) is False       # chưa có tệp: hỏng-đóng

    _ghi_so(tep, cac_ma=("shopa",))
    assert so.xac_thuc("shopa", KHOA["shopa"]) is True
    assert so.xac_thuc("shopb", KHOA["shopb"]) is False


# --------------------------------------------------- chuyển tiếp đăng nhập OAuth

@pytest.mark.parametrize("kenh, dich", [
    ("meta", "/api/connect/meta/callback"),
    ("zalo-oa", "/api/connect/zalo-oa/callback"),
])
def test_dang_nhap_xong_duoc_dua_ve_dung_ten_mien_cua_cua_hang(cong, kenh, dich):
    r = cong.http.get(f"/noi/{kenh}/callback", params={"code": "ma-cap-quyen", "state": "shopb.abc-DEF_1"})

    assert r.status_code == 302
    assert r.headers["location"] == f"https://shopb.vi-du.vn{dich}?code=ma-cap-quyen&state=shopb.abc-DEF_1"


@pytest.mark.parametrize("state", ["", "khonglama", "shopz.abc", "evil.example.com.abc",
                                   "https://evil.example.com/.abc"])
def test_state_khong_chi_ra_cua_hang_co_that_thi_khong_chuyen_di_dau(cong, state):
    r = cong.http.get("/noi/meta/callback", params={"code": "ma", "state": state})

    # Đích chỉ lấy từ sổ cửa hàng, không bao giờ từ thứ trình duyệt gửi lên:
    # nếu không, đây là chỗ đưa mã cấp quyền của người dùng cho trang lạ.
    assert r.status_code == 400
    assert "location" not in r.headers


# ------------------------------------------------------------- webhook Zalo OA

def test_su_kien_zalo_oa_duoc_chuyen_nguyen_ven_ve_dung_tai_khoan(cong):
    cong.khai("shopa", [("zalo_oa", "oa-1", OA_A)])
    than = json.dumps({"app_id": "app", "event_name": "user_send_text",
                       "sender": {"id": "khach"}, "recipient": {"id": "oa-1"},
                       "message": {"text": "chào"}, "timestamp": "1700000000000"}).encode()

    r = cong.http.post("/webhook/native/zalo-oa", content=than,
                       headers={"x-zevent-signature": "mac=abc"})

    assert r.status_code == 200
    (url, da_gui, dau), = cong.da_gui
    assert url == "http://cskh-shopa-app:8000" + OA_A
    # Nguyên byte và nguyên chữ ký: cửa hàng tự kiểm bằng khoá của Zalo, cổng
    # không ký thay nên không cần giữ bí mật ứng dụng Zalo.
    assert da_gui == than and dau["x-zevent-signature"] == "mac=abc"


def test_su_kien_oa_gui_di_va_su_kien_follow_cung_tim_ra_dung_oa(cong):
    cong.khai("shopa", [("zalo_oa", "oa-1", OA_A)])

    for su_kien in ({"event_name": "oa_send_text", "sender": {"id": "oa-1"}, "recipient": {"id": "khach"}},
                    {"event_name": "follow", "oa_id": "oa-1", "follower": {"id": "khach"}}):
        cong.http.post("/webhook/native/zalo-oa", content=json.dumps(su_kien).encode())

    assert [url for url, _, _ in cong.da_gui] == ["http://cskh-shopa-app:8000" + OA_A] * 2


def test_cua_hang_hong_thi_zalo_cung_duoc_bao_gui_lai(tmp_path):
    cong = _Cong(tmp_path, tra={"shopa": 500})
    cong.khai("shopa", [("zalo_oa", "oa-1", OA_A)])

    r = cong.http.post("/webhook/native/zalo-oa",
                       content=json.dumps({"recipient": {"id": "oa-1"}}).encode())

    assert r.status_code == 503


# ------------------------------------------------------------ cổng đứng riêng

def test_cong_khong_keo_theo_cau_hinh_hay_csdl_cua_cua_hang():
    """
    Cổng nhìn thấy webhook của MỌI cửa hàng và chạy không có `.env` cửa hàng
    nào. Lỡ nhập `agent.config` hay `agent.db` là nó bắt đầu đọc biến môi
    trường của cửa hàng, và một ngày nào đó dùng nhầm bí mật của cửa hàng.
    """
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-c",
         "import sys, agent.api.cong_nen_tang; "
         "print(sorted(m for m in sys.modules if m in ('agent.config', 'agent.db', 'agent.main')))"],
        capture_output=True, text=True, timeout=60, cwd=str(Path(__file__).resolve().parents[3]))

    assert r.returncode == 0, r.stderr[-400:]
    assert r.stdout.strip() == "[]"


# ------------------------------------------ hỏi nền tảng: token này của Trang nào

def _nen_tang_gia(tra: dict):
    import httpx

    da_goi: list = []

    def xu_ly(request):
        da_goi.append(request)
        return httpx.Response(200, json=tra)

    return httpx.AsyncClient(transport=httpx.MockTransport(xu_ly)), da_goi


@pytest.mark.parametrize("kenh, tra, ma_dung", [
    ("facebook", {"id": "100"}, "100"),
    ("instagram", {"id": "100", "instagram_business_account": {"id": "ig-1"}}, "ig-1"),
    ("zalo_oa", {"error": 0, "data": {"oa_id": "oa-1"}}, "oa-1"),
])
def test_xac_minh_so_khop_ma_voi_thu_nen_tang_tra_ve(kenh, tra, ma_dung):
    import asyncio

    from agent.api.cong_nen_tang import xac_minh_voi_nen_tang

    async def chay():
        http, da_goi = _nen_tang_gia(tra)
        dung = await xac_minh_voi_nen_tang(kenh, ma_dung, "TOKEN-BI-MAT", http=http)
        sai = await xac_minh_voi_nen_tang(kenh, "ma-cua-nguoi-khac", "TOKEN-BI-MAT", http=http)
        return dung, sai, da_goi

    dung, sai, da_goi = asyncio.run(chay())

    assert dung is True and sai is False
    # httpx ghi URL đầy đủ vào nhật ký ở mức INFO: token chỉ được đi trong header.
    assert all("TOKEN-BI-MAT" not in str(r.url) for r in da_goi)
    assert all("TOKEN-BI-MAT" in " ".join(r.headers.values()) for r in da_goi)


def test_cong_va_cua_hang_goi_cung_mot_phien_ban_graph():
    from agent.api import cong_nen_tang as c
    from agent.config import Settings

    # Cổng không nạp cấu hình cửa hàng; hai nơi phải lấy số phiên bản từ cùng một chỗ.
    assert c.GRAPH_MAC_DINH.endswith("/" + Settings.model_fields["graph_version"].default)


# ------------------------------------------ từ chối thì phải để lại dấu vết
#
# Lượt chạy thật trong Docker lộ ra: bí mật ứng dụng gõ sai (hoặc đã đổi phía
# Meta) thì MỌI webhook bị 401, mà `/trang-thai` toàn số 0 và nhật ký trống —
# trông y hệt "không ai nhắn". Các ca dưới canh việc mỗi kiểu từ chối đều có
# bộ đếm và một dòng nhật ký, và dòng ấy không mang thứ gì phải giữ kín.

def _dong(caplog, chua: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if chua in r.getMessage()]


def _toan_bo(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records)


def _dem(cong) -> dict:
    return cong.http.get("/trang-thai").json()["dem"]


def test_chu_ky_sai_duoc_dem_va_ghi_nhat_ky_ma_khong_lo_gi(cong, caplog):
    cong.khai("shopa", [("facebook", "100", META)])
    chu_ky = _ky(b"than khac")

    with caplog.at_level(logging.WARNING):
        r = cong.meta(_lo("100"), chu_ky=chu_ky)

    assert r.status_code == 401
    assert _dem(cong)["chu_ky_sai"] == 1
    assert _dong(caplog, "chữ ký"), "401 mà nhật ký trống thì không ai biết webhook đang bị từ chối"
    nhat_ky = _toan_bo(caplog)
    assert chu_ky not in nhat_ky and chu_ky.removeprefix("sha256=") not in nhat_ky
    assert BI_MAT_APP not in nhat_ky and "tin cho 100" not in nhat_ky


def test_thieu_chu_ky_duoc_dem_RIENG_khong_lan_vao_chu_ky_sai(cong):
    """
    Cổng nằm trên Internet: máy quét nào POST vào đường webhook cũng ra 401.
    Gộp chúng vào `chu_ky_sai` thì bộ đếm ấy khác 0 gần như mọi lúc, `cong
    trang_thai` đỏ vĩnh viễn, và lần bí mật Meta lệch THẬT không ai nhìn ra.
    """
    r = cong.http.post(META, content=json.dumps(_lo("100")).encode())

    assert r.status_code == 401
    assert _dem(cong)["khong_chu_ky"] == 1
    assert _dem(cong)["chu_ky_sai"] == 0


def test_cong_chua_co_bi_mat_thi_nhat_ky_noi_thang_ten_bien(tmp_path, caplog):
    cong = _Cong(tmp_path, bi_mat="")

    with caplog.at_level(logging.WARNING):
        r = cong.meta(_lo("100"))             # Meta ký đúng, nhưng cổng không có gì để so

    # "Chữ ký sai" ở đây sẽ đẩy người vận hành đi soi phía Meta; lỗi nằm ở .env.nen.
    assert r.status_code == 401 and _dem(cong)["chu_ky_sai"] == 1
    assert _dong(caplog, "CONG_META_APP_SECRET")


def test_bi_quet_chu_ky_sai_thi_dem_du_nhung_nhat_ky_khong_phinh(cong, caplog):
    with caplog.at_level(logging.WARNING):
        for i in range(40):
            cong.meta(_lo("100"), chu_ky=f"sha256={i:064x}")

    # Đường này không cần đăng nhập: mỗi yêu cầu một dòng là ai cũng làm đầy đĩa
    # của cổng được. Bộ đếm giữ con số đúng; nhật ký chỉ cần cho biết CÓ chuyện.
    assert _dem(cong)["chu_ky_sai"] == 40
    assert 1 <= len(_dong(caplog, "chữ ký")) <= 2


def test_khoa_cong_sai_duoc_dem_va_ghi_ten_cua_hang_khong_ghi_khoa(cong, caplog):
    with caplog.at_level(logging.WARNING):
        r = cong.khai("shopa", [("facebook", "100", META)], khoa="doan-mo-khoa")

    assert r.status_code == 401
    assert _dem(cong)["khoa_sai"] == 1
    assert _dong(caplog, "shopa"), "phải biết cửa hàng NÀO đang khai bằng khoá sai"
    assert "doan-mo-khoa" not in _toan_bo(caplog)


def test_khoa_sai_tu_ma_cua_hang_la_khong_lam_phinh_nhat_ky(cong, caplog):
    with caplog.at_level(logging.WARNING):
        for i in range(30):
            cong.http.put("/tuyen", headers={"x-cua-hang": f"la{i:03d}", "x-khoa-cong": "x"},
                          json={"tuyen": []})

    assert _dem(cong)["khoa_sai"] == 30
    # Mã cửa hàng là thứ người gọi tự gõ: ghi theo từng mã lạ là mỗi mã một dòng.
    assert 1 <= len(_dong(caplog, "khoá")) <= 2
    assert "la007" not in _toan_bo(caplog)


def test_mat_so_duoc_dem_va_trang_thai_noi_so_khong_doc_duoc(cong):
    cong.khai("shopa", [("facebook", "100", META)])
    truoc = cong.http.get("/trang-thai").json()
    assert truoc["san_sang"]["so"] is True and truoc["dem"]["mat_so"] == 0

    cong.so.unlink()
    cong.meta(_lo("100"))
    cong.http.post("/webhook/native/zalo-oa", content=b'{"oa_id": "x"}')
    assert cong.khai("shopa", [("facebook", "100", META)]).status_code == 503

    sau = cong.http.get("/trang-thai").json()
    # 503 không vào bộ đếm thì "cổng đang trả 503 cho mọi cửa hàng" cũng toàn số 0.
    assert sau["dem"]["mat_so"] == 3
    assert sau["san_sang"]["so"] is False


def test_verify_token_sai_de_lai_dau_vet_khong_lo_token(cong, caplog):
    with caplog.at_level(logging.WARNING):
        cong.http.get(META, params={"hub.mode": "subscribe", "hub.verify_token": "token-go-nham",
                                    "hub.challenge": "4242"})

    assert _dong(caplog, "verify token")
    assert "token-go-nham" not in _toan_bo(caplog) and VERIFY not in _toan_bo(caplog)


def test_su_kien_zalo_la_dem_du_nhung_nhat_ky_khong_phinh(cong, caplog):
    with caplog.at_level(logging.WARNING):
        for i in range(40):
            cong.http.post("/webhook/native/zalo-oa", content=json.dumps({"oa_id": f"la-{i}"}).encode())

    # Webhook Zalo vào cổng KHÔNG được kiểm chữ ký (cửa hàng kiểm), nên đường
    # này ai cũng gõ được — cùng lý do với ca chữ ký sai ở trên.
    assert _dem(cong)["khong_tuyen"] == 40
    assert 1 <= len(_dong(caplog, "Zalo OA")) <= 2


def test_nhat_ky_thua_gop_dong_lap_va_noi_da_gop_bao_nhieu(caplog):
    from agent.cong_nen_tang.nhat_ky_thua import NhatKyThua

    gio = [0.0]
    nk = NhatKyThua(logging.getLogger("thu.nhat_ky_thua"), khoang_giay=60, dong_ho=lambda: gio[0])

    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            nk.ghi(logging.WARNING, "a", "việc a")
        nk.ghi(logging.WARNING, "b", "việc b")        # khoá khác không bị việc a che
        gio[0] = 61.0
        nk.ghi(logging.WARNING, "a", "việc a")

    dong = [r.getMessage() for r in caplog.records]
    assert len(dong) == 3 and dong[0] == "việc a" and dong[1] == "việc b"
    # Gộp mà không nói đã gộp thì một dòng trông như một lần.
    assert "việc a" in dong[2] and "4" in dong[2]


# ---------------------------------------- khởi động với cấu hình thiếu

def _cau_hinh(tmp_path: Path, bi_mat: str = BI_MAT_APP, verify: str = VERIFY) -> CauHinhCong:
    return CauHinhCong(meta_app_secret=bi_mat, meta_verify_token=verify,
                       so_cua_hang=tmp_path / "cua_hang.json", bang_tuyen=tmp_path / "tuyen.sqlite")


def test_thieu_bi_mat_thi_co_canh_bao_neu_ten_bien_va_hau_qua(tmp_path):
    from agent.api.cong_nen_tang import canh_bao_khoi_dong

    thieu = "\n".join(canh_bao_khoi_dong(_cau_hinh(tmp_path, bi_mat="", verify="")))
    assert "CONG_META_APP_SECRET" in thieu and "401" in thieu
    assert "CONG_META_VERIFY_TOKEN" in thieu and "403" in thieu

    # Chiều ngược lại: cảnh báo luôn hiện thì không ai đọc nữa.
    assert canh_bao_khoi_dong(_cau_hinh(tmp_path)) == []
    chi_thieu_bi_mat = "\n".join(canh_bao_khoi_dong(_cau_hinh(tmp_path, bi_mat="")))
    assert "CONG_META_APP_SECRET" in chi_thieu_bi_mat
    assert "CONG_META_VERIFY_TOKEN" not in chi_thieu_bi_mat


def _chay_factory(tmp_path: Path, sau_do: str = "", **bien: str) -> str:
    """Gọi đúng hàm uvicorn gọi, trong một tiến trình RIÊNG, trả về stderr của nó."""
    _ghi_so(tmp_path / "cua_hang.json")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONG_")}
    env.update(PYTHONUTF8="1", CONG_SO_CUA_HANG=str(tmp_path / "cua_hang.json"),
               CONG_BANG_TUYEN=str(tmp_path / "du_lieu" / "tuyen.sqlite"), **bien)
    r = subprocess.run(
        [sys.executable, "-c",
         "from agent.api.cong_nen_tang import tao_tu_moi_truong; tao_tu_moi_truong(); " + sau_do],
        capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=str(REPO), env=env)
    assert r.returncode == 0, r.stderr[-600:]
    return r.stderr


_DONG_CO_GIO_VA_MUC = r"(?m)^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\S* +{muc} .*{chua}"


def test_tien_trinh_cong_len_voi_bi_mat_rong_thi_keu_ngay_luc_khoi_dong(tmp_path):
    loi_ra = _chay_factory(tmp_path)

    # Trước đây: bốn dòng uvicorn, healthcheck `healthy`, và không chữ nào nói
    # cổng sẽ từ chối mọi webhook. Dòng phải có giờ và mức — không có thì
    # `docker logs` không lọc được và không biết nó thuộc lần khởi động nào.
    for bien in ("CONG_META_APP_SECRET", "CONG_META_VERIFY_TOKEN"):
        mau = _DONG_CO_GIO_VA_MUC.replace("{muc}", "WARNING").replace("{chua}", bien)
        assert re.search(mau, loi_ra), loi_ra[-600:]


def test_tien_trinh_cong_du_bi_mat_thi_khong_canh_bao_va_khong_in_bi_mat(tmp_path):
    loi_ra = _chay_factory(tmp_path, CONG_META_APP_SECRET="bi-mat-khong-duoc-in-ra",
                           CONG_META_VERIFY_TOKEN="verify-khong-duoc-in-ra")

    assert "WARNING" not in loi_ra, loi_ra[-600:]
    assert "khong-duoc-in-ra" not in loi_ra
    # Vẫn phải có dòng khởi động: "không cảnh báo" chỉ có nghĩa khi nhật ký đang bật.
    mau = _DONG_CO_GIO_VA_MUC.replace("{muc}", "INFO").replace("{chua}", "2 cửa hàng")
    assert re.search(mau, loi_ra), loi_ra[-600:]


def test_bat_nhat_ky_cho_cong_khong_bat_luon_dong_url_cua_httpx(tmp_path):
    loi_ra = _chay_factory(
        tmp_path, "import logging; "
        "logging.getLogger('httpx').info('HTTP Request: GET https://vi-du/me?dau-vet-url=1'); "
        "logging.getLogger('agent.cong_nen_tang.so_cua_hang').info('dong-cua-cong')")

    # httpx ghi URL ĐẦY ĐỦ ở INFO cho mỗi lần cổng gọi Meta / Zalo. Bật INFO ở
    # logger gốc để có dòng của cổng là bật luôn những dòng ấy.
    assert "dong-cua-cong" in loi_ra
    assert "dau-vet-url" not in loi_ra


# ----------------------------------- sổ có đó nhưng không đọc được

def test_so_co_nhung_khong_doc_duoc_thi_503_chu_khong_no(cong, caplog):
    cong.khai("shopa", [("facebook", "100", META)])
    # Thư mục mang tên tệp sổ: `stat` qua, còn đọc thì hệ điều hành từ chối —
    # đúng hình dạng "tệp có đó mà người dùng của container không đọc được".
    cong.so.unlink()
    cong.so.mkdir()
    with pytest.raises(OSError) as hdh:
        cong.so.read_text(encoding="utf-8")

    with caplog.at_level(logging.ERROR):
        r = cong.meta(_lo("100"))

    assert r.status_code == 503                    # trước đây: 500 kèm traceback
    tt = cong.http.get("/trang-thai").json()
    assert tt["san_sang"]["so"] is False and tt["dem"]["mat_so"] == 1
    assert cong.da_gui == []
    loai = type(hdh.value).__name__
    assert any(str(cong.so) in d and loai in d for d in _dong(caplog, "sổ")), _toan_bo(caplog)

    cong.so.rmdir()
    _ghi_so(cong.so)
    assert cong.meta(_lo("100")).status_code == 200  # có lại sổ thì tự chạy lại
    assert len(cong.da_gui) == 1


def test_so_bi_doi_quyen_tai_cho_thi_cong_biet_ngay_khong_doi_khoi_dong_lai(tmp_path):
    """
    `chmod` không đổi mtime hay kích thước. Chỉ so hai thứ ấy thì cổng tiếp tục
    báo `san_sang.so=true` trên một tệp nó KHÔNG còn đọc được — xanh giả cho
    tới lần khởi động lại kế tiếp, lúc mọi webhook đột nhiên nhận 503 mà không
    ai vừa đổi gì. Thấy khi chạy thật trong Docker 26.12.2026.
    """
    tep = tmp_path / "so.json"
    _ghi_so(tep, cac_ma=("shopa",))
    so = SoCuaHang(tep)
    assert so.doc_duoc() is True
    that = tep.stat()

    class TepMatQuyen:
        """Cùng mtime, cùng kích thước; chỉ ctime đổi (chmod) và đọc thì bị từ chối."""

        def stat(self):
            return SimpleNamespace(st_mtime_ns=that.st_mtime_ns, st_size=that.st_size,
                                   st_ctime_ns=that.st_ctime_ns + 5_000_000_000)

        def read_bytes(self):
            raise PermissionError(13, "Permission denied")

        def __str__(self):
            return str(tep)

    so._tep = TepMatQuyen()

    assert so.doc_duoc() is False


def test_so_khong_doc_duoc_thi_nhat_ky_khong_phinh_theo_so_yeu_cau(tmp_path, caplog):
    so = SoCuaHang(tmp_path / "khong-co.json")

    with caplog.at_level(logging.ERROR):
        for _ in range(50):
            assert so.doc_duoc() is False

    # Mỗi webhook hỏi sổ vài lần; mỗi lần một dòng lỗi thì chính sự cố mất sổ
    # làm đầy đĩa.
    assert 1 <= len(caplog.records) <= 2


def test_so_hong_json_giu_ban_dang_dung_va_khong_ghi_lap(tmp_path, caplog):
    tep = tmp_path / "so.json"
    _ghi_so(tep, cac_ma=("shopa",))
    so = SoCuaHang(tep)
    assert so.dem() == 1

    tep.write_text('{"cua_hang": {"shopa": ', encoding="utf-8")     # đang ghi dở
    with caplog.at_level(logging.ERROR):
        for _ in range(50):
            assert so.dem() == 1 and so.doc_duoc() is True

    assert 1 <= len(caplog.records) <= 2


# ------------------------------- thân trả lời đếm tin ĐÃ GIAO, không đếm đích

def test_than_tra_loi_dem_so_da_giao_chu_khong_phai_so_dich(tmp_path):
    cong = _Cong(tmp_path, tra={"shopa": 404})
    cong.khai("shopa", [("facebook", "100", META)])
    cong.khai("shopb", [("facebook", "200", META)])

    r = cong.meta(_lo("100", "200"))

    # shopa từ chối, shopb nhận: "da_chuyen": 2 là nói dối người đọc nhật ký gỡ lỗi.
    assert (r.status_code, r.json()) == (200, {"ok": True, "da_chuyen": 1})


def test_cua_hang_tam_dung_khong_duoc_tinh_la_da_chuyen(cong):
    cong.khai("shopa", [("zalo_oa", "oa-1", OA_A)])
    _ghi_so(cong.so, tam_dung=("shopa",))

    r = cong.http.post("/webhook/native/zalo-oa", content=json.dumps({"oa_id": "oa-1"}).encode())

    assert (r.status_code, r.json()) == (200, {"ok": True, "da_chuyen": 0})


# --------------------------------------- tệp xác thực tên miền của Zalo
#
# Zalo từ chối webhook cho tới khi tên miền được xác thực bằng một tệp đặt ở
# GỐC tên miền. Tên miền của cổng chỉ dẫn về cổng, nên cổng phải tự trả tệp ấy.
# Đường này không cần đăng nhập và nằm ở gốc: sai một ly là mở đường đọc tệp
# tuỳ ý trên máy giữ sổ của mọi cửa hàng.

TEP_ZALO = "zalo_verifierQk9xAbCd1234.html"
NOI_DUNG_ZALO = '<html><head><meta name="zalo-platform-site-verification" content="Qk9x"/></head></html>'


def _thu_muc_xac_thuc(cong) -> Path:
    thu_muc = cong.so.parent / "xac_thuc"
    thu_muc.mkdir(exist_ok=True)
    return thu_muc


def test_tep_xac_thuc_zalo_tai_duoc_o_goc_ten_mien(cong):
    (_thu_muc_xac_thuc(cong) / TEP_ZALO).write_text(NOI_DUNG_ZALO, encoding="utf-8")

    r = cong.http.get("/" + TEP_ZALO)

    assert r.status_code == 200 and r.text == NOI_DUNG_ZALO
    # Văn bản thuần + cấm đoán kiểu: tệp trong thư mục này không bao giờ được
    # trình duyệt chạy như một trang mang tên miền của cổng.
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("duong", [
    "/google0123456789abcdef.html",                  # có trên đĩa, nhưng cổng chỉ nhận mẫu Zalo
    "/meta.txt",                                     # như trên
    "/ghi-chu.html",
    "/zalo_verifier.html",                           # thiếu mã
    "/zalo_verifierKhongCoTep99.html",               # đúng mẫu, không có tệp
    "/con/" + TEP_ZALO,                              # thư mục con
    "/xac_thuc/" + TEP_ZALO,
    "/" + TEP_ZALO + ".bak",
    "/" + TEP_ZALO.upper(),
    "/cua_hang.json",                                # sổ nằm ngay thư mục cha
    "/tuyen.sqlite",
    "/%2e%2e/cua_hang.json",
    "/..%2fcua_hang.json",
    "/zalo_verifier..%2fcua_hang.json",
    "/zalo_verifier%2e%2e%2fcua_hang.html",
    "/zalo_verifier..%5ccua_hang.html",
    "/zalo_verifierQk9x%00AbCd.html",
    "/zalo_verifier" + "a" * 65 + ".html",
    "/favicon.ico",
    "/",
])
def test_ten_la_o_goc_deu_404(cong, duong):
    thu_muc = _thu_muc_xac_thuc(cong)
    for ten in (TEP_ZALO, "google0123456789abcdef.html", "meta.txt", "ghi-chu.html",
                "zalo_verifier.html", "zalo_verifier" + "a" * 65 + ".html"):
        (thu_muc / ten).write_text("khong-duoc-tra-ra", encoding="utf-8")
    (thu_muc / "con").mkdir()
    (thu_muc / "con" / TEP_ZALO).write_text("khong-duoc-tra-ra", encoding="utf-8")

    r = cong.http.get(duong)

    assert r.status_code == 404, f"{duong} -> {r.status_code}"
    assert "khong-duoc-tra-ra" not in r.text and "khoa_sha256" not in r.text


def test_chua_co_thu_muc_xac_thuc_thi_404_chu_khong_no(cong):
    assert not (cong.so.parent / "xac_thuc").exists()

    assert cong.http.get("/" + TEP_ZALO).status_code == 404


def test_tep_xac_thuc_qua_lon_thi_khong_tra_va_co_ghi_lai(cong, caplog):
    (_thu_muc_xac_thuc(cong) / TEP_ZALO).write_bytes(b"x" * (64 * 1024 + 1))

    with caplog.at_level(logging.WARNING):
        r = cong.http.get("/" + TEP_ZALO)

    # Tệp xác thực thật dài vài trăm byte. Tệp to lọt vào đây là nhầm tệp, và
    # đường không đăng nhập thì không phải chỗ đọc cả tệp to vào bộ nhớ.
    assert r.status_code == 404
    assert _dong(caplog, TEP_ZALO), "người vận hành đặt tệp rồi mà Zalo vẫn báo lỗi thì phải có chỗ nói vì sao"


def test_thu_muc_xac_thuc_khong_doc_duoc_thi_404_nhung_phai_keu(cong, caplog, monkeypatch):
    thu_muc = _thu_muc_xac_thuc(cong)
    (thu_muc / TEP_ZALO).write_text(NOI_DUNG_ZALO, encoding="utf-8")
    stat_that = Path.stat

    def stat_bi_cam(self, *a, **kw):
        # Máy chủ đặt umask 077: thư mục vừa tạo là 0700 của root, người dùng
        # của container không bước vào được.
        if thu_muc in self.parents:
            raise PermissionError(13, "Permission denied", str(self))
        return stat_that(self, *a, **kw)

    monkeypatch.setattr(Path, "stat", stat_bi_cam)
    with caplog.at_level(logging.WARNING):
        r = cong.http.get("/" + TEP_ZALO)

    # Người vận hành ĐÃ đặt tệp, Zalo vẫn báo chưa xác thực: 404 trơn không nói vì sao.
    assert r.status_code == 404
    assert any(str(thu_muc) in d and "PermissionError" in d for d in _dong(caplog, "xác thực")), _toan_bo(caplog)


def test_thu_muc_mang_ten_tep_xac_thuc_thi_404_va_noi_vi_sao(cong, caplog):
    ten = "zalo_verifierLaThuMuc1.html"
    (_thu_muc_xac_thuc(cong) / ten).mkdir()

    with caplog.at_level(logging.WARNING):
        r = cong.http.get("/" + ten)

    assert r.status_code == 404
    assert _dong(caplog, ten)


def test_hoi_tep_xac_thuc_khong_co_thi_im_lang(cong, caplog):
    _thu_muc_xac_thuc(cong)

    with caplog.at_level(logging.DEBUG):
        for i in range(20):
            assert cong.http.get(f"/zalo_verifierKhongCo{i:04d}.html").status_code == 404

    # Đường không đăng nhập: tên đúng mẫu mà không có tệp là chuyện của máy quét.
    assert [r.getMessage() for r in caplog.records if r.name.startswith("agent.")] == []


def test_duong_xac_thuc_khong_che_duong_nao_cua_cong(cong):
    from starlette.routing import Match

    duong_xac_thuc = [r for r in cong.app.routes if "zalo_verifier" in getattr(r, "path", "")]
    assert len(duong_xac_thuc) == 1
    # Mẫu bắt-tất `/{ten}` từng nuốt `/healthz` của app cửa hàng; ở cổng nó sẽ
    # nuốt luôn đường webhook nếu ai đó đổi thứ tự đăng ký.
    assert not [r.path for r in cong.app.routes if re.fullmatch(r"/\{[^/]+\}", getattr(r, "path", ""))]
    for cach, duong in (("GET", "/healthz"), ("GET", "/trang-thai"), ("PUT", "/tuyen"),
                        ("GET", META), ("POST", META), ("POST", "/webhook/native/zalo-oa"),
                        ("GET", "/noi/meta/callback"), ("GET", "/noi/zalo-oa/callback")):
        scope = {"type": "http", "method": cach, "path": duong, "path_params": {}, "headers": []}
        assert duong_xac_thuc[0].matches(scope)[0] == Match.NONE, duong

    (_thu_muc_xac_thuc(cong) / TEP_ZALO).write_text(NOI_DUNG_ZALO, encoding="utf-8")
    assert cong.http.get("/healthz").json() == {"ok": True}
    assert "dem" in cong.http.get("/trang-thai").json()
    assert cong.khai("shopa", [("facebook", "100", META)]).json()["da_nhan"] == 1
    assert cong.http.post("/" + TEP_ZALO).status_code == 405       # chỉ đọc


def test_thu_muc_xac_thuc_mac_dinh_nam_canh_so_va_doi_duoc_bang_bien_moi_truong(monkeypatch, tmp_path):
    for bien in ("CONG_THU_MUC_XAC_THUC", "CONG_SO_CUA_HANG"):
        monkeypatch.delenv(bien, raising=False)
    # Trong container `/cong` đã được gắn chỉ-đọc từ `trien_khai/cong/` của máy
    # chủ: mặc định nằm cạnh sổ thì không phải thêm volume nào.
    assert CauHinhCong.tu_moi_truong().noi_dat_tep_xac_thuc == Path("/cong/xac_thuc")

    monkeypatch.setenv("CONG_THU_MUC_XAC_THUC", str(tmp_path / "noi-khac"))
    assert CauHinhCong.tu_moi_truong().noi_dat_tep_xac_thuc == tmp_path / "noi-khac"


def test_cong_chi_nhan_mau_zalo_va_dung_chung_cho_kiem_ten_voi_cua_hang():
    from agent.api import cong_nen_tang as c
    from agent.core import tep_xac_thuc as chung

    nguon = Path(c.__file__).read_text(encoding="utf-8")
    # Hai chỗ kiểm tên thì cái lỏng hơn quyết định: cổng không được tự viết mẫu.
    assert "MAU_CONG" in nguon and "re.compile" not in nguon
    assert chung.ten_hop_le(TEP_ZALO, chung.MAU_CONG) is True
    for ten in ("google0123456789abcdef.html", "meta.txt"):
        assert chung.ten_hop_le(ten, chung.MAU_CUA_HANG) is True
        assert chung.ten_hop_le(ten, chung.MAU_CONG) is False

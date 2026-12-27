"""Bộ route thương mại ERPNext KHOÁ HẲN khi cửa hàng không dùng ERPNext.

VÌ SAO CÓ TỆP NÀY
-----------------
Kho Postgres là chế độ mặc định; hai router `/api/kho-quan-tri` và
`/api/don-hang-thuong-mai` là của luồng "ERPNext là nguồn duy nhất". Trước
đây thứ duy nhất ngăn chúng chạy ở chế độ mặc định là lời gọi
`lay_nguon_erpnext_v2()` nằm đâu đó TRONG thân nghiệp vụ — và ở ba route nó
nằm SAU các lệnh ghi, hoặc không có:

  · `POST /{id}/huy`        gọi hãng huỷ vận đơn THẬT, ghi `dang_huy` lên đơn
                             cũ, rồi mới vấp 503 — vận đơn đã huỷ, đơn vẫn chốt,
                             kho không hoàn;
  · `POST /{id}/thanh-toan` không hỏi ERP: ghi đè `so_tien_da_thu` của đơn cũ
                             bằng tổng một cuốn sổ bắt đầu từ 0 — mất số đã
                             thu, COD và mã VietQR đòi khách thừa tiền;
  · `GET  /{id}/van-chuyen?refresh=true` đổi trạng thái giao của đơn cũ mà
                             không chạy hậu kỳ (hoàn kho, tin cho khách).

Giao diện mặc định không gọi các route này, nên không test nào thấy. Chốt
đặt ở CỬA router: route mới thêm vào sau tự được khoá, không ai phải nhớ.
"""
from __future__ import annotations

import re

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agent.api.commerce import chot_che_do
from agent.api.commerce import don_hang_thuong_mai as api_don
from agent.api.commerce import kho_quan_tri as api_kho
from agent.config import settings

_UUID = "00000000-0000-4000-8000-000000000001"

# App TRẦN chỉ có hai router: app đầy đủ có middleware đăng nhập đứng trước mọi
# thứ dưới `/api/` và trả 401 cho lời gọi không phiên, nên qua nó không phân
# biệt được "chốt chạy trước phụ thuộc của route" với "chốt không hề chạy".
_app_tran = FastAPI()
_app_tran.include_router(api_kho.router)
_app_tran.include_router(api_don.router)


def _moi_loi_goi() -> list[tuple[str, str]]:
    ra = []
    for router in (api_kho.router, api_don.router):
        for route in router.routes:
            duong = re.sub(r"\{order_id\}", _UUID, route.path)
            duong = re.sub(r"\{[^}]+\}", "x", duong)
            for phuong_thuc in sorted(route.methods - {"HEAD", "OPTIONS"}):
                ra.append((phuong_thuc, duong))
    return ra


def test_bang_loi_goi_bao_du_ca_hai_router():
    """Tự canh: bảng lời gọi rỗng thì mọi test tham số bên dưới xanh giả."""
    loi_goi = _moi_loi_goi()
    assert len(loi_goi) >= 30, loi_goi
    assert ("POST", f"/api/don-hang-thuong-mai/{_UUID}/huy") in loi_goi
    assert ("POST", f"/api/don-hang-thuong-mai/{_UUID}/thanh-toan") in loi_goi
    assert ("GET", f"/api/don-hang-thuong-mai/{_UUID}/van-chuyen") in loi_goi
    assert ("POST", "/api/kho-quan-tri/nhap-kho") in loi_goi


@pytest.mark.parametrize("che_do", ["tep", "odoo", "", None])
@pytest.mark.parametrize("phuong_thuc,duong", _moi_loi_goi())
def test_route_erpnext_tra_503_truoc_khi_cham_bat_cu_thu_gi(monkeypatch, che_do, phuong_thuc, duong):
    """Không phiên, không CSDL, thân rỗng: vẫn phải là 503 của chốt.

    Nếu chốt đứng SAU `can_quyen` hay sau thân hàm thì lời gọi này ra
    401/403/422 (hoặc nổ vì chưa có pool) chứ không ra 503 — tức test đỏ.
    """
    monkeypatch.setattr(settings, "erp_loai", che_do)
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    kq = TestClient(_app_tran).request(phuong_thuc, duong, json={})
    assert kq.status_code == 503, (phuong_thuc, duong, kq.status_code, kq.text[:200])
    than = kq.json()["detail"]
    assert than["ma_loi"] == "ERPNEXT_MODE_REQUIRED", than
    assert than["ok"] is False


def test_chot_mo_khi_cua_hang_dung_erpnext(monkeypatch):
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    for che_do in ("erpnext", " ERPNext "):
        monkeypatch.setattr(settings, "erp_loai", che_do)
        assert chot_che_do.can_che_do_erpnext() is None


def test_chot_dong_voi_moi_che_do_khac(monkeypatch):
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    for che_do in ("tep", "odoo", "", None, "erpnext2"):
        monkeypatch.setattr(settings, "erp_loai", che_do)
        with pytest.raises(HTTPException) as loi:
            chot_che_do.can_che_do_erpnext()
        assert loi.value.status_code == 503
        assert loi.value.detail["ma_loi"] == "ERPNEXT_MODE_REQUIRED"


def test_moi_route_cua_hai_router_deu_mang_chot():
    """Canh cấu trúc: chốt gắn ở cửa router, không phải nhớ gắn từng route."""
    for router in (api_kho.router, api_don.router):
        assert router.routes, router.prefix
        for route in router.routes:
            ham = [d.call for d in route.dependant.dependencies]
            assert chot_che_do.can_che_do_erpnext in ham, route.path
            # Đứng ĐẦU: chạy trước xác thực và trước mọi phụ thuộc đọc CSDL.
            assert ham[0] is chot_che_do.can_che_do_erpnext, route.path

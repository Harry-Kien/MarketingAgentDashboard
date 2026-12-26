"""
Hạn mức NHÂN VIÊN của gói không vượt được bằng khoá → tạo → mở khoá.

`goi_cuoc.dang_dung()` đếm `NOT khoa`. Trước 26.12.2026 chỉ đường TẠO tài
khoản hỏi hạn mức: gói 3 người thì khoá C, tạo D, mở khoá C là có 4 người đang
hoạt động — hai cú bấm, không lỗi nào.

Chạy trên app đầy đủ + Postgres thật vì phép đếm là SQL và chốt nằm cạnh một
giao dịch có `FOR UPDATE`. Bản đơn vị (CSDL giả): tests/unit/ai/test_goi_cuoc.py.
"""
from __future__ import annotations

from tests.integration.ai.test_nghiem_thu_saas import MK, _quan_tri_vao, _sql


def _tao(qt, ten: str):
    return qt.post("/api/nguoi-dung", json={"ten_dang_nhap": ten, "mat_khau": MK, "ho_ten": ten})


def _dang_hoat_dong(app_that) -> int:
    from agent import goi_cuoc

    return _sql(app_that, goi_cuoc.dang_dung)["nhan_vien"]


def test_khoa_tao_mo_khoa_khong_vuot_duoc_han_muc_nhan_vien(app_that, monkeypatch):
    from agent import db, goi_cuoc

    qt = _quan_tri_vao(app_that)
    assert _tao(qt, "nv.c").status_code == 200
    day = _dang_hoat_dong(app_that)
    monkeypatch.setattr(goi_cuoc.settings, "goi_cuoc", "dung_thu")
    monkeypatch.setattr(goi_cuoc.settings, "gioi_han_nhan_vien", day)      # gói vừa đầy

    tu_choi_tao = _tao(qt, "nv.d")
    assert tu_choi_tao.status_code == 422
    assert f"tối đa {day} nhân viên" in tu_choi_tao.json()["detail"]

    # Khoá C nhường một chỗ, D vào chỗ ấy: gói lại đầy.
    assert qt.post("/api/nguoi-dung/nv.c/khoa?khoa=true").status_code == 200
    assert _tao(qt, "nv.d").status_code == 200
    assert _dang_hoat_dong(app_that) == day

    mo = qt.post("/api/nguoi-dung/nv.c/khoa?khoa=false")

    # Cùng mã, cùng câu với đường tạo tài khoản — một hạn mức, một lời báo.
    assert (mo.status_code, mo.json()) == (tu_choi_tao.status_code, tu_choi_tao.json())
    con_khoa = _sql(app_that, lambda: db.fetchrow(
        "SELECT khoa FROM nguoi_dung WHERE ten_dang_nhap = 'nv.c'"))["khoa"]
    assert con_khoa is True and _dang_hoat_dong(app_that) == day

    # Có chỗ thì mở được: chốt chặn việc VƯỢT, không chặn việc mở khoá.
    assert qt.post("/api/nguoi-dung/nv.d/khoa?khoa=true").status_code == 200
    assert qt.post("/api/nguoi-dung/nv.c/khoa?khoa=false").status_code == 200
    assert _dang_hoat_dong(app_that) == day


def test_hai_luot_mo_khoa_cung_luc_chi_mot_luot_lot_qua_cho_trong_cuoi(app_that, monkeypatch):
    """
    Còn đúng MỘT chỗ, hai lượt mở khoá hai người khác nhau tới cùng lúc. Đếm
    hạn mức ngoài giao dịch thì cả hai cùng thấy "còn một chỗ" và cùng ghi.
    Chạy trên Postgres thật vì thứ được kiểm là khoá tư vấn của chính CSDL.
    """
    import asyncio

    import httpx

    from agent import goi_cuoc
    from agent.api.routes import TEN_COOKIE
    from tests.conftest import GOC_WEB

    qt = _quan_tri_vao(app_that)
    for ten in ("nv.e", "nv.f"):
        assert _tao(qt, ten).status_code == 200
        assert qt.post(f"/api/nguoi-dung/{ten}/khoa?khoa=true").status_code == 200
    day = _dang_hoat_dong(app_that)
    monkeypatch.setattr(goi_cuoc.settings, "goi_cuoc", "dung_thu")
    monkeypatch.setattr(goi_cuoc.settings, "gioi_han_nhan_vien", day + 1)   # còn đúng một chỗ

    async def _hai_luot():
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_that.app), base_url=GOC_WEB,
                headers={"origin": GOC_WEB}, cookies={TEN_COOKIE: qt.token}) as c:
            return await asyncio.gather(*(
                c.post(f"/api/nguoi-dung/{ten}/khoa?khoa=false") for ten in ("nv.e", "nv.f")))

    ma = sorted(r.status_code for r in _sql(app_that, _hai_luot))

    assert ma == [200, 422], f"hai lượt cùng lúc phải một qua một bị chặn, được {ma}"
    assert _dang_hoat_dong(app_that) == day + 1

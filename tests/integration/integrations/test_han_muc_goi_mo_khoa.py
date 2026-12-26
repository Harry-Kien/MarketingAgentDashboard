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

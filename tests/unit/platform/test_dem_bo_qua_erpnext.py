"""
Khối cảnh báo "N test ERPNext bị bỏ qua" phải nói ĐÚNG số test bị bỏ qua.

VÌ SAO
------
Bộ đếm cũ tăng ở CHỖ GỌI `bo_qua_neu_khong_co_erpnext_kiemthu()`. Nhưng phần
lớn bộ test ERPNext gọi nó trong fixture phạm vi module/lớp, và pytest chỉ
chạy thân fixture MỘT lần rồi phát lại đúng ngoại lệ `skip` ấy cho mọi test
còn lại của nhóm. Chỗ gọi chạy 1 lần, bộ đếm tăng 1, trong khi cả chục test
bị bỏ qua.

ĐO ĐƯỢC 29.12.2026 trên máy không có container, chạy 13 tệp gọi hàm ấy:
pytest báo 87 test `SKIPPED` với đúng lý do này, khối cảnh báo nói "67 test".
Riêng năm tệp đơn vị: 28 test bị bỏ qua, bộ đếm cũ ra 15. (Một tệp đã tự vá
bằng cách gọi hàm nhiều lần cho đủ số — vá từng tệp là tệp sau lại quên.)

Khối ấy sinh ra để chống đúng một thứ: con số bỏ qua bị đọc lướt. Một con số
nhỏ hơn sự thật là xanh giả nhẹ — người đọc tưởng mất ít test hơn thực tế.

Nên con số lấy từ BÁO CÁO của pytest (mỗi test bị bỏ qua một báo cáo, kèm lý
do), không lấy từ chỗ gọi.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import conftest

ROOT = Path(__file__).resolve().parents[3]


def _bao_cao(nodeid: str, ly_do: str, *, dang_tuple: bool = True) -> SimpleNamespace:
    """Hình dạng `TestReport` của một test bị bỏ qua: `longrepr` là bộ ba
    (tệp, dòng, "Skipped: <lý do>")."""
    longrepr = ("tests/x.py", 12, f"Skipped: {ly_do}") if dang_tuple else f"Skipped: {ly_do}"
    return SimpleNamespace(nodeid=nodeid, longrepr=longrepr)


def test_dem_theo_bao_cao_moi_test_mot_lan():
    ly_do = conftest.LY_DO_THIEU_ERPNEXT
    bao_cao = [_bao_cao(f"tests/a.py::test_{i}", ly_do) for i in range(7)]
    assert conftest.dem_bo_qua_vi_thieu_erpnext(bao_cao) == 7


def test_khong_dem_test_bo_qua_vi_ly_do_khac():
    """Chiều ngược: không được biến thành "đếm mọi thứ bị bỏ qua" — khi ấy khối
    ERPNext nuốt luôn số của khối Postgres và cả hai đều sai."""
    bao_cao = [
        _bao_cao("tests/a.py::test_1", conftest.LY_DO_THIEU_ERPNEXT),
        _bao_cao("tests/a.py::test_2", "chưa cấp TEST_DATABASE_URL cho integration PostgreSQL"),
        _bao_cao("tests/a.py::test_3", "cần node để kiểm tra JS"),
        SimpleNamespace(nodeid="tests/a.py::test_4", longrepr=None),
    ]
    assert conftest.dem_bo_qua_vi_thieu_erpnext(bao_cao) == 1
    assert conftest.dem_bo_qua_vi_thieu_erpnext([]) == 0


def test_mot_test_khong_bi_dem_hai_lan():
    ly_do = conftest.LY_DO_THIEU_ERPNEXT
    bao_cao = [_bao_cao("tests/a.py::test_1", ly_do), _bao_cao("tests/a.py::test_1", ly_do)]
    assert conftest.dem_bo_qua_vi_thieu_erpnext(bao_cao) == 1


def test_doc_duoc_ly_do_o_ca_hai_dang_longrepr():
    """Báo cáo đi qua JSON (giữa các tiến trình) thì bộ ba thành danh sách;
    cũng có nơi để `longrepr` là một chuỗi. Không đọc được là đếm thiếu im lặng."""
    ly_do = conftest.LY_DO_THIEU_ERPNEXT
    ds = SimpleNamespace(nodeid="a::t1", longrepr=["tests/x.py", 3, f"Skipped: {ly_do}"])
    chuoi = _bao_cao("a::t2", ly_do, dang_tuple=False)
    assert conftest.dem_bo_qua_vi_thieu_erpnext([ds, chuoi]) == 2


def test_ly_do_bo_qua_va_ly_do_dem_la_mot_hang(monkeypatch):
    """Hàm bỏ qua và hàm đếm so CHUỖI: hai chuỗi gõ tay riêng là sửa một bên
    thì khối cảnh báo lặng lẽ về 0 — tức biến mất."""
    monkeypatch.setitem(conftest._CO_ERPNEXT_KIEMTHU, "co", False)
    with pytest.raises(pytest.skip.Exception) as bo_qua:
        conftest.bo_qua_neu_khong_co_erpnext_kiemthu()
    assert str(bo_qua.value) == conftest.LY_DO_THIEU_ERPNEXT


# ---------------- đầu-cuối: pytest thật, fixture phạm vi module ----------------

_TEP_THU = '''
import pytest
from tests import conftest

# Không gọi docker: đặt sẵn câu trả lời của phép dò container.
conftest._CO_ERPNEXT_KIEMTHU["co"] = {co_container}


@pytest.fixture(scope="module")
def moi_truong_module():
    conftest.bo_qua_neu_khong_co_erpnext_kiemthu()


@pytest.mark.parametrize("i", range(5))
def test_can_erpnext(moi_truong_module, i):
    pass


def test_tu_goi_trong_than():
    conftest.bo_qua_neu_khong_co_erpnext_kiemthu()


def test_bo_qua_vi_ly_do_khac():
    pytest.skip("lý do chẳng liên quan ERPNext")


def test_chay_binh_thuong():
    pass
'''


def _chay_pytest_that(tmp_path: Path, *, co_container: bool) -> str:
    tep = tmp_path / "test_gia_lap_erpnext.py"
    tep.write_text(_TEP_THU.format(co_container=co_container), encoding="utf-8")
    # Tệp ini riêng neo `rootdir` vào thư mục tạm. Không có nó pytest lấy gốc ổ
    # đĩa làm rootdir và quét từng thư mục cha của tệp test (đo được: gần một
    # phút, và vấp thư mục tạm của tiến trình khác vừa biến mất).
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    moi_truong = {**os.environ, "PYTHONUTF8": "1", "KHONG_DUNG_POSTGRES_LOCAL": "1"}
    moi_truong.pop("TEST_DATABASE_URL", None)
    moi_truong.pop("PYTEST_ADDOPTS", None)
    # `-p tests.conftest`: nạp conftest THẬT của kho làm plugin cho một tệp test
    # nằm ngoài kho — khối cảnh báo chạy đúng mã đang canh, không phải bản chép.
    kq = subprocess.run(
        [sys.executable, "-m", "pytest", str(tep), "-p", "tests.conftest", "-q",
         "-p", "no:cacheprovider"],
        cwd=ROOT, env=moi_truong, capture_output=True, encoding="utf-8", errors="replace",
        timeout=180, stdin=subprocess.DEVNULL,
    )
    assert kq.returncode == 0, kq.stdout + kq.stderr
    return kq.stdout


def test_fixture_pham_vi_module_van_dem_du_tung_test(tmp_path):
    ra = _chay_pytest_that(tmp_path, co_container=False)
    # pytest tự đếm: 5 (fixture module) + 1 (gọi trong thân) + 1 (lý do khác).
    assert "1 passed, 7 skipped" in ra, ra
    assert "CẢNH BÁO: TEST ERPNext KIỂM THỬ KHÔNG CHẠY" in ra
    assert "6 test thương mại" in ra, (
        "khối cảnh báo phải nói 6 (5 test dùng fixture phạm vi module + 1 gọi thẳng), "
        "không tính test bỏ qua vì lý do khác:\n" + ra)


def test_may_co_container_thi_khong_co_khoi_canh_bao(tmp_path):
    """Chiều ngược: không bỏ qua thì không được doạ."""
    ra = _chay_pytest_that(tmp_path, co_container=True)
    assert "7 passed, 1 skipped" in ra, ra
    assert "TEST ERPNext KIỂM THỬ KHÔNG CHẠY" not in ra

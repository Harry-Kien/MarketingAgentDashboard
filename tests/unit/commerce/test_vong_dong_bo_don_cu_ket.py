"""
`vong_dong_bo_loop` ở chế độ ERPNext: ĐỨNG YÊN nhưng không IM LẶNG.

Không cần Postgres (giả `db.fetch`). Bản chạy câu SQL thật:
tests/integration/commerce/test_don_cu_ket_cho_dong_bo_erpnext.py.

Hai thứ phải cùng đúng, và sửa cái này rất dễ làm hỏng cái kia:
  * còn đơn luồng cũ kẹt `cho_dong_bo` thì vòng nền KÊU ngay nhịp đầu;
  * vòng cũ KHÔNG được vì thế mà chạy lại — không đẩy đơn, không gọi ERP.
    «Một nguồn sự thật» là quyết định kiến trúc; cảnh báo không phải cớ để
    lén dựng lại đường ghi ERP thứ hai.
"""
from __future__ import annotations

import asyncio
import logging
import re

import pytest

from agent import db
from agent.config import settings
from agent.erp import day_don, nha_may, vong_dong_bo

TEN_LOG = "agent.erp.vong_dong_bo"


class _Dung(Exception):
    pass


def _chay_vong(monkeypatch, so_nhip: int) -> None:
    """Chạy vòng THẬT `so_nhip` nhịp, không ngủ thật."""
    dem = {"n": 0}

    async def ngu(giay, *a, **k):
        assert giay == vong_dong_bo.MOI_GIAY
        dem["n"] += 1
        if dem["n"] >= so_nhip:
            raise _Dung

    monkeypatch.setattr(vong_dong_bo.asyncio, "sleep", ngu)
    with pytest.raises(_Dung):
        asyncio.run(vong_dong_bo.vong_dong_bo_loop())


@pytest.fixture
def erpnext(monkeypatch):
    """Chế độ ERPNext; mọi đường đẩy đơn / gọi ERP của vòng cũ là bẫy nổ."""
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    monkeypatch.setattr(settings, "erp_ghi_don", True)   # bật mà vẫn phải đứng yên

    tra = {"hang": [], "sql": [], "loi": None, "vong_cu_chay": []}

    async def cam(*a, **k):
        # GHI LẠI chứ không chỉ ném: vòng nền bọc từng việc trong
        # `except Exception`, một `AssertionError` ném ở đây sẽ bị nuốt đúng
        # như lỗi thật — và bẫy thành bẫy không bao giờ sập.
        tra["vong_cu_chay"].append(1)
        raise AssertionError("chế độ ERPNext mà vòng đồng bộ cũ vẫn chạy")

    monkeypatch.setattr(vong_dong_bo, "quet_mot_luot", cam)
    monkeypatch.setattr(vong_dong_bo, "keo_trang_thai_giao", cam)
    monkeypatch.setattr(vong_dong_bo, "doi_soat_ton_kho", cam)
    monkeypatch.setattr(vong_dong_bo, "hoi_ton_biet_ngung_ban", cam)   # kẻo gọi ERP qua mạng
    monkeypatch.setattr(day_don, "day_don", cam)

    async def fetch(sql, *tham_so):
        tra["sql"].append(" ".join(sql.split()))
        if tra["loi"] is not None:
            raise tra["loi"]
        return list(tra["hang"])

    async def log_event(*a, **k):
        return None

    async def khong_lam_gi(*a, **k):
        return None

    monkeypatch.setattr(db, "fetch", fetch)
    monkeypatch.setattr(db, "log_event", log_event)
    # Không để bước nạp cấu hình ERP hỏng sớm rồi `continue` — nếu ai gỡ chốt
    # chế độ thì luồng phải đi TỚI các bẫy ở trên, không được rẽ ra trước đó.
    monkeypatch.setattr(nha_may, "dong_bo_neu_can", khong_lam_gi)
    yield tra
    assert tra["vong_cu_chay"] == [], "cảnh báo đơn kẹt không được kéo vòng đồng bộ cũ chạy lại"


def _hang(*ma: str, giay: float = 7200.0) -> list[dict]:
    return [{"ma_don": m, "giay": giay, "tong": len(ma)} for m in ma]


def _muc(caplog, muc: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == TEN_LOG and r.levelno == muc]


def test_khoi_dong_con_don_ket_thi_keu_ngay_nhip_dau_va_khong_day_don(erpnext, monkeypatch, caplog):
    erpnext["hang"] = _hang("DH-CU-1", "DH-CU-2")
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        # Hai nhịp: bẫy «vòng cũ chạy lại» chỉ sập được ở phần SAU lần ngủ đầu.
        _chay_vong(monkeypatch, 2)
    (dong,) = _muc(caplog, logging.WARNING)
    assert "2 đơn" in dong and "DH-CU-1" in dong and "DH-CU-2" in dong
    assert "ERPNext" in dong and "san_sang" in dong
    assert len(erpnext["sql"]) == 1, "nhịp đầu phải đếm đúng một lần"


def test_con_so_khong_doi_thi_khong_keu_lap(erpnext, monkeypatch, caplog):
    """Một dòng y nguyên mỗi giờ là dòng bị lọc bỏ — kêu lại chỉ khi con số đổi."""
    erpnext["hang"] = _hang("DH-CU-1")
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        _chay_vong(monkeypatch, vong_dong_bo.DEM_DON_CU_KET_MOI_LAN * 2 + 1)
    assert len(_muc(caplog, logging.WARNING)) == 1
    # Đếm lại THƯA (nhịp 1, 61, 121), không phải mỗi phút.
    assert len(erpnext["sql"]) == 3


def test_con_so_doi_thi_keu_lai_va_het_ket_thi_bao_het(erpnext, monkeypatch, caplog):
    lan = {"n": 0}
    kich_ban = [_hang("A"), _hang("A", "B"), []]
    fetch_goc = db.fetch

    async def fetch(sql, *tham_so):
        erpnext["hang"] = kich_ban[min(lan["n"], 2)]
        lan["n"] += 1
        return await fetch_goc(sql, *tham_so)

    monkeypatch.setattr(db, "fetch", fetch)
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        _chay_vong(monkeypatch, vong_dong_bo.DEM_DON_CU_KET_MOI_LAN * 2 + 1)
    canh = _muc(caplog, logging.WARNING)
    assert len(canh) == 2 and "1 đơn" in canh[0] and "2 đơn" in canh[1]
    (het,) = _muc(caplog, logging.INFO)
    assert "Không còn đơn" in het


def test_khong_don_ket_thi_khong_mot_dong_nao(erpnext, monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        _chay_vong(monkeypatch, 1)
    assert [r for r in caplog.records if r.name == TEN_LOG] == []


def test_dem_hong_thi_noi_ra_va_vong_nen_khong_chet(erpnext, monkeypatch, caplog):
    erpnext["loi"] = TimeoutError("postgresql://user:BI_MAT@db")
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        _chay_vong(monkeypatch, 2)          # qua được nhịp 2 = vòng không chết
    (dong,) = _muc(caplog, logging.WARNING)
    assert "TimeoutError" in dong and "BI_MAT" not in dong


def test_che_do_mac_dinh_vong_nen_khong_dem_khong_keu(monkeypatch, caplog):
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    monkeypatch.setattr(settings, "erp_ghi_don", False)

    async def cam(*a, **k):
        raise AssertionError("chế độ mặc định không được đếm đơn mồ côi")

    monkeypatch.setattr(vong_dong_bo, "don_cu_ket_cho_dong_bo", cam)
    with caplog.at_level(logging.INFO, logger=TEN_LOG):
        _chay_vong(monkeypatch, 2)
    assert [r for r in caplog.records if r.name == TEN_LOG] == []


def test_bo_dem_va_vong_day_dung_chung_mot_dieu_kien(monkeypatch):
    """
    «Đơn mồ côi» phải là ĐÚNG tập đơn vòng cũ từng đẩy. Hai điều kiện chép tay
    lệch nhau là bộ đếm báo sạch cho những đơn không còn ai đẩy.
    """
    cau: list[str] = []

    async def fetch(sql, *tham_so):
        cau.append(" ".join(sql.split()))
        return []

    monkeypatch.setattr(db, "fetch", fetch)
    asyncio.run(vong_dong_bo.PostgresKhoDon().don_cho_dong_bo())
    asyncio.run(vong_dong_bo.don_cu_ket_cho_dong_bo())
    dk = " ".join(vong_dong_bo._DON_CHO_VONG_CU.split())
    assert all(dk in c for c in cau) and len(cau) == 2
    for can in ("trang_thai = 'cho_dong_bo'", "COALESCE(che_do_giao_dich, 'legacy') = 'legacy'",
                "commerce_commands"):
        assert can in dk
    # Và đếm thì chỉ ĐỌC.
    assert not re.search(r"\b(UPDATE|INSERT|DELETE)\b", cau[1], re.I)

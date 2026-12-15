"""
Mọi ô tìm của dashboard tìm được không dấu, và "%" là chữ chứ không phải lệnh.

Chạy trên Postgres thật: `bo_dau` là hàm trong CSDL, và đúng kiểu sai ở đây là
câu SQL vẫn chạy nhưng trả rỗng — nhân viên tưởng khách chưa từng mua hàng.
"""
from __future__ import annotations

import pytest

from tests.conftest import toan_quyen
from tests.integration.customers.test_pham_vi_that import _chay


async def _khach(pool, ids, q):
    from agent.customers.kho_khach import PostgresContactRepository

    ds = await PostgresContactRepository(lambda: pool).list_visible(
        user_id=ids["thao"], is_admin=True, query=q, account_id=None, limit=50,
        nguoi={"id": ids["thao"], "quyen": frozenset({"khach.doc", "khach.xem_tat_ca"})})
    return {d["display_name"] for d in ds}


async def _don(pool, ids, q):
    from agent.api.commerce.don_kho import list_orders_bang

    r = await list_orders_bang(
        status="all", q=q, channel="all", thanh_toan="all", van_chuyen="all", tu_ngay="",
        den_ngay="", page=1, page_size=20, nguoi={**toan_quyen(), "id": ids["thao"]})
    return {d["khach_ten"] for d in r["items"]}


async def _goi_y(pool, ids, q):
    from agent.operations.goi_y_don import goi_y_hoi_thoai_khach

    r = await goi_y_hoi_thoai_khach({**toan_quyen(), "id": ids["thao"]}, q, 20)
    return {d["ten"] for d in r["khach"]}


async def _viec(pool, ids, q):
    from agent.api.operations import cong_viec

    r = await cong_viec.liet_ke(**{**_mac_dinh(cong_viec.liet_ke), "q": q,
                                    "nguoi": {**toan_quyen(), "id": ids["thao"]}})
    return {d["tieu_de"] for d in r["cong_viec"]}


def _mac_dinh(ham):
    """Giá trị mặc định thật của route, vì gọi thẳng thì FastAPI không điền hộ."""
    import inspect

    ra = {}
    for ten, p in inspect.signature(ham).parameters.items():
        ra[ten] = getattr(p.default, "default", p.default)
    return ra


async def _lich_su(pool, ids, q):
    from agent.operations.nhan_su import lich_su_phan_quyen

    r = await lich_su_phan_quyen(loai="tat_ca", ref_id=None, limit=20, truoc=None, q=q,
                                 tim_theo="tat_ca")
    return {d["chi_tiet"].get("ho_ten") for d in r["lich_su"]}


async def _so_kho(pool, ids, q):
    from agent.commerce.kho import so_bien_dong_bang

    r = await so_bien_dong_bang(q=q, ten_theo_ma={"BL1": "Kem chống nắng"})
    return {d["ghi_chu"] for d in r["items"]}


NGUYEN = "Nguyễn Đức"
MAN = [_khach, _don, _goi_y, _viec, _lich_su, _so_kho]


async def _gieo(pool, ids):
    async with pool.acquire() as c:
        kid = await c.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", NGUYEN)
        await c.execute("INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                        "VALUES ($1,$2,'ext-n')", kid, ids["tk"])
        await c.execute("INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi) "
                        "VALUES ('DH1',$1,'0900000001','HN')", NGUYEN)
        await c.execute("INSERT INTO cong_viec (tieu_de) VALUES ($1)", NGUYEN)
        await c.execute("INSERT INTO events (kind, actor, detail) VALUES ('auth.tao_nguoi_dung','x',$1)",
                        {"ho_ten": NGUYEN})
        await c.execute("INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ghi_chu) "
                        "VALUES ('BL1',1,'nhap',$1)", NGUYEN)


@pytest.mark.parametrize("man", MAN, ids=lambda f: f.__name__.strip("_"))
def test_tim_khong_dau_va_thoat_ky_tu(csdl_kiem_thu, man):
    async def kich_ban(pool, ids):
        await _gieo(pool, ids)
        return {q: await man(pool, ids, q) for q in ("nguyen duc", "NGUYỄN ĐỨC", "%", "_guyen")}

    r = _chay(csdl_kiem_thu, kich_ban)
    assert NGUYEN in r["nguyen duc"], "gõ không dấu phải ra"
    assert NGUYEN in r["NGUYỄN ĐỨC"], "gõ hoa có dấu phải ra"
    assert not r["%"], "'%' không được khớp mọi dòng"
    assert not r["_guyen"], "'_' không được khớp một ký tự bất kỳ"


def test_so_kho_tim_theo_ten_san_pham_khong_dau(csdl_kiem_thu):
    async def kich_ban(pool, ids):
        await _gieo(pool, ids)
        return await _so_kho(pool, ids, "kem chong nang")

    assert _chay(csdl_kiem_thu, kich_ban) == {NGUYEN}

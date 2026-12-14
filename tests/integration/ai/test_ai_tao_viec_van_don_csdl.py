"""
GAP-17-02 trên app ĐẦY ĐỦ và Postgres thật: AI tạo công việc, AI tạo vận đơn.

Đường đi thật: công cụ AI -> chốt ủy quyền (`tools.run_tool`) -> tự làm /
đề xuất / chặn -> (duyệt qua API -> thi hành KIỂM LẠI) -> sự kiện kiểm toán.
Chỉ mục một-phần chống trùng, vị từ ON CONFLICT của việc huỷ đơn, trigger
việc-mở-trên-hội-thoại-đóng và khoá advisory của vận đơn chỉ lộ ra trên
Postgres thật — giả lập `db` thì xanh giả.

Hãng vận chuyển là `MockShippingProvider` đội tên `ghn`: KHÔNG gọi GHN/GHTK.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.integration.commerce.test_don_hang_tien_erp import _hoi_thoai, _ton  # noqa: E402
from tests.integration.commerce.test_hoan_thien_luong import _dong  # noqa: E402
from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql  # noqa: E402

MO_TA = "Khách hẹn giao sau 18h thứ Bảy, gọi lại xác nhận trước khi giao."


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    from agent import canh_gac, runtime
    from agent.ai_agent import uy_quyen

    monkeypatch.setitem(runtime.STATE, "mode", "auto")
    monkeypatch.setattr(canh_gac, "bao_nhan_vien_nen", lambda *a, **k: None)
    uy_quyen.xoa_dem()
    yield
    uy_quyen.xoa_dem()


@pytest.fixture
def hang(monkeypatch):
    """Hãng 'ghn' là bản giả trong bộ nhớ; đếm số lần bị gọi."""
    from agent.config import settings
    from agent.shipping import service
    from agent.shipping.mock import MockShippingProvider

    gia = MockShippingProvider(code="ghn", name="GHN giả")
    goi: list[str] = []
    goc = gia.tao_van_don

    async def dem(req):
        goi.append(req.ma_don)
        return await goc(req)
    monkeypatch.setattr(gia, "tao_van_don", dem)
    monkeypatch.setattr(settings, "shipping_provider", "ghn")
    monkeypatch.setitem(service._PROVIDERS, "ghn", gia)
    return goi


def _cong_cu(app, ten: str, args: dict, conv) -> dict:
    from agent.ai_agent import tools

    async def goi():
        return await tools.run_tool(ten, args, conv)
    return _sql(app, goi)


def _muc(qt, ma: str, muc: str) -> None:
    from agent.ai_agent import uy_quyen

    r = qt.put("/api/ai-uy-quyen", json={"hanh_dong": {ma: {"muc": muc}}})
    assert r.status_code == 200, r.text
    uy_quyen.xoa_dem()


def _su_kien(app, conv) -> list[tuple[str, dict]]:
    from agent import db

    async def doc():
        return [(r["kind"], r["detail"]) for r in await db.fetch(
            "SELECT kind, detail FROM events WHERE ref_id = $1 AND kind LIKE 'ai.%' "
            "ORDER BY id", conv)]
    return _sql(app, doc)


def _viec(app, conv) -> list[dict]:
    from agent import db

    async def doc():
        return [dict(r) for r in await db.fetch(
            "SELECT * FROM cong_viec WHERE conversation_id = $1 ORDER BY tao_luc", conv)]
    return _sql(app, doc)


def _de_xuat(app, conv) -> list[dict]:
    from agent import db

    async def doc():
        return [dict(r) for r in await db.fetch(
            "SELECT * FROM ai_de_xuat WHERE conversation_id = $1 ORDER BY tao_luc", conv)]
    return _sql(app, doc)


def _don(app, conv, trang_thai: str = "da_chot", **them) -> tuple[uuid.UUID, str]:
    from agent import db

    ma = "AV" + uuid.uuid4().hex[:8].upper()

    async def tao():
        r = await db.fetchrow(
            "INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi, items, "
            "tong_tien, trang_thai, conversation_id) VALUES ($1, 'Chị Lan', '0912345678', "
            "'12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh', $2, 100000, $3, $4) RETURNING id",
            ma, [{"ma": "SP1", "ten": "Kem", "so_luong": 1, "don_gia": 100000,
                  "thanh_tien": 100000}], trang_thai, conv)
        for k, v in them.items():
            await db.execute(f"UPDATE orders SET {k} = $2 WHERE id = $1", r["id"], v)
        return r["id"]
    return _sql(app, tao), ma


VIEC = {"tieu_de": "Gọi lại khách hẹn giờ giao", "mo_ta": MO_TA, "uu_tien": "cao"}


# ══ A · Tạo công việc ═════════════════════════════════════════════════════

def test_tu_dong_tao_viec_chua_phan_cong_va_chong_trung(app_that):
    qt = _quan_tri_vao(app_that)
    conv = _hoi_thoai(app_that)
    kq = _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)
    assert kq["da_tao_viec"] is True and kq["viec_da_xong"] is False, kq
    assert "CHƯA" in kq["ghi_chu"] and not kq.get("can_chuyen_nhan_vien")
    v = _viec(app_that, conv)
    assert len(v) == 1
    assert v[0]["nguon"] == "agent" and v[0]["ai_chu_dong"] is True
    assert v[0]["nguoi_nhan"] is None and v[0]["uu_tien"] == "cao"
    assert v[0]["contact_id"] is not None and v[0]["trang_thai"] == "moi"

    # Cùng việc, khác hoa thường và khoảng trắng: KHÔNG thêm dòng.
    kq2 = _cong_cu(app_that, "tao_cong_viec",
                   {**VIEC, "tieu_de": "gọi lại  KHÁCH hẹn giờ giao"}, conv)
    assert kq2["da_tao_viec"] is False and kq2["da_co_san"] is True
    assert kq2["cong_viec_id"] == str(v[0]["id"])
    assert len(_viec(app_that, conv)) == 1

    kinds = [k for k, _ in _su_kien(app_that, conv)]
    assert "ai.hanh_dong.tu_dong" in kinds and "ai.hanh_dong.trung" in kinds
    tu_dong = dict(_su_kien(app_that, conv))["ai.hanh_dong.tu_dong"]
    assert tu_dong["hanh_dong"] == "tao_cong_viec" and tu_dong["muc_uy_quyen"] == "tu_dong"
    assert tu_dong["ket_qua"]["cong_viec_id"] == str(v[0]["id"])

    # Người điều phối được báo việc chưa phân công; lịch sử việc có dòng "tao".
    tb = [t for t in qt.get("/api/toi/thong-bao").json()["thong_bao"]
          if "Gọi lại khách" in (t.get("tieu_de") or "") + (t.get("noi_dung") or "")]
    assert tb, "việc chưa phân công phải có chuông"
    assert _dong(app_that, "SELECT count(*) n FROM cong_viec_lich_su WHERE cong_viec_id=$1 "
                 "AND loai='tao'", v[0]["id"])["n"] == 1


def test_toi_da_ba_viec_ai_mo_va_viec_tra_loi_khach_bi_tu_choi(app_that):
    conv = _hoi_thoai(app_that)
    for i in range(3):
        assert _cong_cu(app_that, "tao_cong_viec",
                        {**VIEC, "tieu_de": f"Kiểm hàng lô {i}"}, conv)["da_tao_viec"]
    kq = _cong_cu(app_that, "tao_cong_viec", {**VIEC, "tieu_de": "Kiểm hàng lô 9"}, conv)
    assert kq["bi_chan"] and kq["can_chuyen_nhan_vien"]
    kq = _cong_cu(app_that, "tao_cong_viec", {**VIEC, "tieu_de": "Trả lời khách giúp em"},
                  _hoi_thoai(app_that))
    assert kq["da_tao_viec"] is False and "chuyen_nhan_vien" in kq["ghi_chu"]
    assert len(_viec(app_that, conv)) == 3


def test_viec_gan_don_cua_khach_khac_bi_chan(app_that):
    conv, khac = _hoi_thoai(app_that), _hoi_thoai(app_that)
    _, ma_khac = _don(app_that, khac)
    kq = _cong_cu(app_that, "tao_cong_viec", {**VIEC, "ma_don": ma_khac}, conv)
    assert kq["bi_chan"] and ma_khac not in kq["ghi_chu"]
    assert _viec(app_that, conv) == []
    assert "ai.hanh_dong.chan" in [k for k, _ in _su_kien(app_that, conv)]

    oid, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_cong_viec", {**VIEC, "ma_don": ma}, conv)
    assert kq["da_tao_viec"] is True
    assert _viec(app_that, conv)[0]["order_id"] == oid


def test_viec_ai_khong_bi_huy_don_ghi_de_khong_bi_resolve_dong_ho(app_that):
    """
    Hai luật cũ của nguon='agent' (một việc mở mỗi hội thoại; Resolve đóng hộ)
    không được chạm việc AI chủ động tạo — không thì "gọi lại khách" bị ghi
    đè thành việc huỷ đơn, hoặc thành "Hoàn thành" mà chưa ai làm.
    """
    from agent import db
    from agent.operations import cong_viec
    from agent.omnichannel.handover import giai_quyet

    conv = _hoi_thoai(app_that)
    assert _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)["da_tao_viec"]
    oid, ma = _don(app_that, conv)

    async def huy():
        return await cong_viec.tao_tu_yeu_cau_xu_ly_don(
            order_id=oid, conversation_id=conv, loai="huy",
            tieu_de=f"Xử lý yêu cầu hủy đơn {ma}", mo_ta="đổi ý")
    assert _sql(app_that, huy) is not None
    v = {x["tieu_de"]: x for x in _viec(app_that, conv)}
    assert set(v) == {VIEC["tieu_de"], f"Xử lý yêu cầu hủy đơn {ma}"}
    assert v[VIEC["tieu_de"]]["order_id"] is None, "việc AI không bị biến thành việc huỷ đơn"

    async def dong_ho():
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                await giai_quyet.dong_viec_tu_sinh(conn, conv)
    _sql(app_that, dong_ho)
    assert {x["trang_thai"] for x in _viec(app_that, conv)} == {"moi"}

    async def resolve():
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                return await giai_quyet.kiem_tra_dieu_kien_resolve(conn, conv)
    with pytest.raises(giai_quyet.ConversationHasPendingTasksError):
        _sql(app_that, resolve)


def test_muc_khong_su_dung_khong_tao_viec(app_that):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_cong_viec", "khong_su_dung")
    conv = _hoi_thoai(app_that)
    kq = _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)
    assert kq["bi_chan"] and kq["can_chuyen_nhan_vien"]
    assert _viec(app_that, conv) == [] and _de_xuat(app_that, conv) == []
    chan = dict(_su_kien(app_that, conv))["ai.hanh_dong.chan"]
    assert chan["hanh_dong"] == "tao_cong_viec" and chan["muc_uy_quyen"] == "khong_su_dung"


def test_co_phe_duyet_de_xuat_roi_duyet_moi_tao_viec(app_that):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_cong_viec", "co_phe_duyet")
    conv = _hoi_thoai(app_that)
    kq = _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)
    assert kq["da_de_xuat"] is True and kq["da_tao_viec"] is False
    assert _viec(app_that, conv) == []
    # Gọi lại: một thẻ, không hai.
    _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)
    dx = _de_xuat(app_that, conv)
    assert len(dx) == 1 and dx[0]["hanh_dong"] == "tao_cong_viec"
    assert dx[0]["muc_uy_quyen"] == "co_phe_duyet" and dx[0]["order_id"] is None

    ds = qt.get(f"/api/ai-de-xuat?hoi_thoai={conv}").json()["de_xuat"]
    assert ds[0]["duoc_duyet"] is True and ds[0]["ten_hanh_dong"] == "Tạo công việc"
    r = qt.post(f"/api/ai-de-xuat/{dx[0]['id']}/duyet")
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    v = _viec(app_that, conv)
    assert len(v) == 1 and v[0]["ai_chu_dong"] and v[0]["tieu_de"] == VIEC["tieu_de"]
    assert r.json()["ket_qua"]["cong_viec_id"] == str(v[0]["id"])
    assert qt.post(f"/api/ai-de-xuat/{dx[0]['id']}/duyet").status_code == 409
    kinds = [k for k, _ in _su_kien(app_that, conv)]
    for k in ("ai.de_xuat.tao", "ai.de_xuat.trung", "ai.de_xuat.duyet", "ai.de_xuat.thuc_hien"):
        assert k in kinds, kinds


def test_goi_y_de_xuat_tu_choi_thi_khong_co_viec(app_that, monkeypatch):
    from agent import runtime

    qt = _quan_tri_vao(app_that)
    monkeypatch.setitem(runtime.STATE, "mode", "assist")
    conv = _hoi_thoai(app_that)
    kq = _cong_cu(app_that, "tao_cong_viec", dict(VIEC), conv)
    assert kq["da_de_xuat"] is True
    dx = _de_xuat(app_that, conv)[0]
    assert dx["che_do_ai"] == "goi_y"
    r = qt.post(f"/api/ai-de-xuat/{dx['id']}/tu-choi", json={"ly_do": "không cần"})
    assert r.status_code == 200, r.text
    assert _viec(app_that, conv) == []
    assert "ai.de_xuat.tu_choi" in [k for k, _ in _su_kien(app_that, conv)]


# ══ B · Tạo vận đơn ═══════════════════════════════════════════════════════

def test_tu_dong_tao_van_don_qua_bon_chot_va_chong_trung(app_that, hang):
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["da_tao_van_don"] is True, kq
    assert "KHÔNG hứa ngày giao" in kq["ghi_chu"]
    d = _dong(app_that, "SELECT ma_van_don, don_vi_van_chuyen FROM orders WHERE id=$1", oid)
    assert d["ma_van_don"] == kq["ma_van_don"] and d["don_vi_van_chuyen"] == "ghn"
    assert hang == [ma]
    # Chốt 3: đã giữ hàng trong sổ kho.
    assert _dong(app_that, "SELECT so_luong FROM ton_kho WHERE ma='SP1'")["so_luong"] == 99

    # Chốt 4: gọi lại không gọi hãng lần hai.
    kq2 = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq2["da_tao_van_don"] is False and kq2["da_co_san"] is True
    assert hang == [ma]
    ev = dict(_su_kien(app_that, conv))
    assert ev["ai.hanh_dong.tu_dong"]["hanh_dong"] == "tao_van_don"
    assert ev["ai.hanh_dong.tu_dong"]["ket_qua"]["ma_van_don"] == kq["ma_van_don"]
    assert "ai.hanh_dong.trung" in ev


def test_don_cua_khach_khac_khong_tao_van_don(app_that, hang):
    _ton(app_that)
    conv, khac = _hoi_thoai(app_that), _hoi_thoai(app_that)
    oid, ma = _don(app_that, khac)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["bi_chan"] and kq["can_chuyen_nhan_vien"]
    for lo in ("khách khác", "người khác", "hội thoại khác"):
        assert lo not in kq["ghi_chu"], "không nói mã là của người khác"
    assert hang == []
    assert _dong(app_that, "SELECT ma_van_don FROM orders WHERE id=$1", oid)["ma_van_don"] is None
    assert "ai.hanh_dong.chan" in [k for k, _ in _su_kien(app_that, conv)]


def test_hang_chua_cau_hinh_thi_loi_ro_va_chuyen_nguoi(app_that, monkeypatch):
    from agent.config import settings

    monkeypatch.setattr(settings, "shipping_provider", "mock")
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert "Chưa nối hãng" in kq["loi"] and kq["can_chuyen_nhan_vien"] is True
    assert kq["da_tao_van_don"] is False
    assert _dong(app_that, "SELECT ma_van_don FROM orders WHERE id=$1", oid)["ma_van_don"] is None
    loi = dict(_su_kien(app_that, conv))["ai.hanh_dong.loi"]
    assert loi["hanh_dong"] == "tao_van_don" and loi["ma_don"] == ma


@pytest.mark.parametrize("trang_thai,them,ton,mong", [
    ("cho_duyet", {}, True, "chưa chốt"),                                  # chốt 1
    ("da_huy", {}, True, "chưa chốt"),                                     # chốt 1
    ("da_chot", {"khach_dia_chi": "Q1"}, True, "Thiếu thông tin giao hàng"),  # chốt 2
    ("da_chot", {}, False, "Không thể xuất kho"),                          # chốt 3
])
def test_bon_chot_chan_va_khong_goi_hang(app_that, hang, trang_thai, them, ton, mong):
    if ton:
        _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv, trang_thai, **them)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["da_tao_van_don"] is False and kq["can_chuyen_nhan_vien"] is True
    assert mong in kq["loi"], kq
    assert hang == []
    assert _dong(app_that, "SELECT ma_van_don FROM orders WHERE id=$1", oid)["ma_van_don"] is None


def test_muc_khong_su_dung_khong_tao_van_don(app_that, hang):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_van_don", "khong_su_dung")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    _, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["bi_chan"] and hang == [] and _de_xuat(app_that, conv) == []


def test_co_phe_duyet_duyet_thi_kiem_lai_roi_tao_mot_lan(app_that, hang):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_van_don", "co_phe_duyet")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["da_de_xuat"] is True and kq["da_tao_van_don"] is False
    assert "CHƯA" in kq["ghi_chu"] and hang == []
    dx = _de_xuat(app_that, conv)
    assert len(dx) == 1 and dx[0]["order_id"] == oid and dx[0]["hanh_dong"] == "tao_van_don"
    assert dx[0]["can_cu"]["rui_ro"], "người duyệt phải thấy vận đơn không xoá được"

    r = qt.post(f"/api/ai-de-xuat/{dx[0]['id']}/duyet")
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    ma_vd = r.json()["ket_qua"]["ma_van_don"]
    assert _dong(app_that, "SELECT ma_van_don FROM orders WHERE id=$1", oid)["ma_van_don"] == ma_vd
    assert hang == [ma]
    assert qt.post(f"/api/ai-de-xuat/{dx[0]['id']}/duyet").status_code == 409
    assert hang == [ma]
    kinds = [k for k, _ in _su_kien(app_that, conv)]
    for k in ("ai.de_xuat.tao", "ai.de_xuat.duyet", "ai.de_xuat.thuc_hien"):
        assert k in kinds, kinds


def test_duyet_khi_dieu_kien_da_doi_thi_khong_tao(app_that, hang):
    """Đơn bị huỷ sau lúc đề xuất: duyệt kiểm lại, không gọi hãng."""
    from agent.ai_agent import uy_quyen

    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_van_don", "co_phe_duyet")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    did = _de_xuat(app_that, conv)[0]["id"]
    _dong(app_that, "UPDATE orders SET trang_thai='da_huy' WHERE id=$1 RETURNING 1", oid)
    r = qt.post(f"/api/ai-de-xuat/{did}/duyet")
    assert r.status_code == 200 and r.json()["ok"] is False
    assert r.json()["trang_thai"] == "loi" and "huỷ" in r.json()["loi"]
    assert hang == []
    assert uy_quyen.NHAN_TRANG_THAI["loi"]


def test_tu_choi_de_xuat_van_don_khong_goi_hang(app_that, hang):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_van_don", "co_phe_duyet")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    did = _de_xuat(app_that, conv)[0]["id"]
    r = qt.post(f"/api/ai-de-xuat/{did}/tu-choi", json={"ly_do": "để kho gói trước"})
    assert r.status_code == 200, r.text
    assert hang == []
    assert _dong(app_that, "SELECT ma_van_don FROM orders WHERE id=$1", oid)["ma_van_don"] is None
    assert _de_xuat(app_that, conv)[0]["trang_thai"] == "tu_choi"


def test_nhan_vien_tao_van_don_o_man_don_hang_dong_the_de_xuat(app_that, hang):
    qt = _quan_tri_vao(app_that)
    _muc(qt, "tao_van_don", "co_phe_duyet")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    oid, ma = _don(app_that, conv)
    _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    did = _de_xuat(app_that, conv)[0]["id"]
    r = qt.post(f"/api/orders/{oid}/van-don", json={})
    assert r.status_code == 200, r.text
    sau = _de_xuat(app_that, conv)[0]
    assert sau["trang_thai"] == "da_thuc_hien" and sau["ket_qua"]["qua"] == "man_don_hang"
    assert qt.post(f"/api/ai-de-xuat/{did}/duyet").status_code == 409
    assert hang == [ma], "không tạo vận đơn thứ hai"


def test_goi_y_van_don_la_de_xuat(app_that, hang, monkeypatch):
    from agent import runtime

    monkeypatch.setitem(runtime.STATE, "mode", "assist")
    _ton(app_that)
    conv = _hoi_thoai(app_that)
    _, ma = _don(app_that, conv)
    kq = _cong_cu(app_that, "tao_van_don", {"ma_don": ma}, conv)
    assert kq["da_de_xuat"] is True and hang == []
    assert _de_xuat(app_that, conv)[0]["che_do_ai"] == "goi_y"

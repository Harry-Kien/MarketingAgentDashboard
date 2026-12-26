"""
Huỷ đơn mà bước TRẢ KHO hỏng giữa chừng — lần bấm lại phải làm nốt.

`huy_don` đặt `da_huy` trong một giao dịch, commit, RỒI mới trả kho và nhắc
việc làm tay (huỷ Sales Order bên ERP, hoàn tiền). Mất kết nối, tiến trình bị
khởi động lại, hay `kho.tra_hang` ném lỗi đúng khoảng giữa ấy thì đơn đã huỷ mà
hàng còn bị giữ. Trước bản này lần bấm lại thấy "đã huỷ từ trước" và trả `ok`
ngay: hàng nằm trong sổ giữ của một đơn không còn sống, VĨNH VIỄN — kho báo hết
trong khi kệ còn, không lỗi, không nhật ký.

Chạy lại được vì các bước hậu huỷ luỹ đẳng: `kho.tra_hang` tự chống trùng theo
sổ (mọi lý do hoàn), việc nhắc có `khoa_chong_trung` duy nhất trong CSDL.

Không Postgres: kết nối là đồ giả giữ MỘT dòng đơn. Bản chạy SQL thật:
tests/integration/commerce/test_nhap_hoan_sau_sua_don.py.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from agent.commerce import thao_tac_don
from agent.operations import cong_viec, thong_bao_noi_bo

OID = uuid.uuid4()


class _Ctx:
    def __init__(self, gia_tri=None):
        self.gia_tri = gia_tri

    async def __aenter__(self):
        return self.gia_tri

    async def __aexit__(self, *a):
        return False


class ConnGia:
    def __init__(self, don: dict):
        self.don = don

    def transaction(self):
        return _Ctx()

    async def fetchrow(self, sql: str, *a):
        s = " ".join(sql.split())
        if s.startswith("SELECT") and "FROM orders" in s:
            assert "FOR UPDATE" in s
            return dict(self.don)
        if "FROM shipping_waybill_requests" in s:
            return None
        if s.startswith("UPDATE orders SET trang_thai='da_huy'"):
            if self.don["trang_thai"] == "da_huy":
                return None
            self.don["trang_thai"] = "da_huy"
            return dict(self.don)
        raise AssertionError(f"câu SQL lạ: {s}")


def _don(**k) -> dict:
    d = {"trang_thai": "da_chot", "conversation_id": None, "ma_don": "DH-BL-1",
         "erp_ma_don": None, "ma_van_don": None, "don_vi_van_chuyen": None,
         "trang_thai_giao_hang": None, "van_don_da_lay_hang": None, "so_tien_da_thu": 0}
    d.update(k)
    return d


@pytest.fixture
def san(monkeypatch):
    hop: dict = {"don": _don(), "tra_hang": [], "tra_ve": 1, "viec": [], "su_kien": [],
                 "chot_tb": []}

    class Pool:
        def acquire(self):
            return _Ctx(ConnGia(hop["don"]))

    async def tra_hang(ma_don, ly_do="huy_don"):
        hop["tra_hang"].append((ma_don, ly_do))
        kq = hop["tra_ve"]
        if isinstance(kq, BaseException):
            raise kq
        return kq

    async def tao_viec(ma_don, *, tieu_de, mo_ta, khoa, conversation_id=None, uu_tien="cao"):
        hop["viec"].append(khoa)
        return None

    async def log_event(kind, **kw):
        hop["su_kien"].append((kind, kw))

    async def chot_tb(conn, oid):
        hop["chot_tb"].append(oid)

    monkeypatch.setattr(thao_tac_don.db, "pool", lambda: Pool())
    monkeypatch.setattr(thao_tac_don.db, "log_event", log_event)
    monkeypatch.setattr(thao_tac_don.kho, "tra_hang", tra_hang)
    monkeypatch.setattr(cong_viec, "tao_tu_don_hang", tao_viec)
    monkeypatch.setattr(thong_bao_noi_bo, "ket_thuc_duyet_don", chot_tb)
    return hop


def huy(**k):
    return asyncio.run(thao_tac_don.huy_don(OID, actor="lan", **k))


def _loai(san) -> list[str]:
    return [k for k, _ in san["su_kien"]]


def test_tra_kho_hong_lan_dau_thi_bam_lai_tra_not(san):
    san["don"].update(erp_ma_don="SAL-1", so_tien_da_thu=50000)
    san["tra_ve"] = ConnectionError("mất kết nối đúng lúc trả kho")
    with pytest.raises(ConnectionError):
        huy()
    assert san["don"]["trang_thai"] == "da_huy", "tiền đề của lỗi: đơn ĐÃ huỷ, kho CHƯA trả"
    assert san["viec"] == [] and san["su_kien"] == []

    san["tra_ve"] = 1
    kq = huy()
    assert kq["ok"] is True and kq["da_huy_tu_truoc"] is True
    assert kq["da_tra_kho"] == 1 and kq["ma_don"] == "DH-BL-1"
    assert san["tra_hang"][-1] == ("DH-BL-1", "huy_don")
    # Việc làm tay của lần đầu cũng chưa tới tay ai — phải có ở lần này.
    assert "SAL-1" in kq["can_huy_tay"] and san["viec"] == ["don_hang:erp_huy_tay:DH-BL-1"]
    assert "50.000" in kq["can_hoan_tien"]
    assert san["chot_tb"] == [OID]
    # Và phải để lại DẤU VẾT: sổ kho vừa có dòng hoàn, nhật ký phải nói ai, vì sao.
    (ct,) = [kw for k, kw in san["su_kien"] if k == "order.cancel"]
    assert ct["actor"] == "lan" and ct["so_mat_hang_tra_kho"] == 1 and ct["bu_hau_huy"] is True
    assert "CHƯA" in kq["ghi_chu"] and "trả" in kq["ghi_chu"]


def test_bam_lai_don_da_huy_tron_ven_thi_khong_tra_kho_lan_nua(san):
    """`kho.tra_hang` thấy sổ đã có dòng hoàn thì trả 0 — bấm bao nhiêu lần cũng thế."""
    san["don"].update(trang_thai="da_huy")
    san["tra_ve"] = 0
    kq = huy()
    assert kq == {"ok": True, "da_huy_tu_truoc": True, "ma_don": "DH-BL-1", "da_tra_kho": 0,
                  "can_kiem_kho": False,
                  "ghi_chu": "Đơn đã huỷ từ trước, không trả kho lần nữa."}
    # Không có gì được bù thì KHÔNG ghi nhật ký huỷ lần hai: mỗi lần bấm thừa
    # thêm một dòng `order.cancel` là sổ kiểm toán nói đơn bị huỷ nhiều lần.
    assert _loai(san) == []


def test_bam_lai_don_co_erp_van_nhac_nhung_khong_ghi_nhat_ky_thua(san):
    san["don"].update(trang_thai="da_huy", erp_ma_don="SAL-9")
    san["tra_ve"] = 0
    kq = huy()
    assert "SAL-9" in kq["can_huy_tay"]
    assert san["viec"] == ["don_hang:erp_huy_tay:DH-BL-1"]      # CSDL chống trùng theo khoá
    assert _loai(san) == []


@pytest.mark.parametrize("tt_giao,da_lay,khoa", [
    ("returned", True, "don_hang:kiem_hang_hoan:DH-BL-1"),
    ("cancelled", True, "don_hang:kiem_kho_huy_vd:DH-BL-1"),
    ("cancelled", None, "don_hang:kiem_kho_huy_vd:DH-BL-1"),
])
def test_bam_lai_don_hang_da_roi_kho_thi_van_KHONG_tu_cong_kho(san, tt_giao, da_lay, khoa):
    """Chạy lại hậu huỷ phải giữ đúng luật BUG-17-04: không chắc hàng còn trong kho thì người kiểm."""
    san["don"].update(trang_thai="da_huy", ma_van_don="GHN1", trang_thai_giao_hang=tt_giao,
                      van_don_da_lay_hang=da_lay)
    kq = huy()
    assert san["tra_hang"] == [], "hàng đã rời kho mà tự cộng tồn"
    assert kq["da_tra_kho"] == 0 and kq["can_kiem_kho"] is True
    assert san["viec"] == [khoa]


def test_bam_lai_don_van_don_da_huy_chua_lay_hang_thi_tra_kho(san):
    san["don"].update(trang_thai="da_huy", ma_van_don="GHN1", trang_thai_giao_hang="cancelled",
                      van_don_da_lay_hang=False)
    kq = huy()
    assert san["tra_hang"] == [("DH-BL-1", "huy_don")] and kq["da_tra_kho"] == 1


@pytest.mark.parametrize("tt_giao", ["delivering", "ready_to_pick", "delivery_failed", "returning", ""])
def test_bam_lai_don_bi_huy_bang_duong_khac_khi_hang_dang_di_thi_khong_dung_kho(san, tt_giao):
    """Đơn `da_huy` do ERP từ chối/webhook mà vận đơn còn sống: không trả kho, không sinh việc."""
    san["don"].update(trang_thai="da_huy", ma_van_don="GHN1", trang_thai_giao_hang=tt_giao,
                      van_don_da_lay_hang=True)
    kq = huy()
    assert san["tra_hang"] == [] and san["viec"] == []
    assert kq["da_tra_kho"] == 0 and kq["can_kiem_kho"] is False


def test_bam_lai_ma_tra_kho_van_hong_thi_van_NO(san):
    """Nuốt lỗi ở đây là quay lại đúng lỗi cũ: trả `ok` cho một đơn còn giữ hàng."""
    san["don"].update(trang_thai="da_huy")
    san["tra_ve"] = ConnectionError("vẫn mất kết nối")
    with pytest.raises(ConnectionError):
        huy()


def test_bam_lai_tu_hoi_thoai_khac_van_bi_chan_truoc_khi_dung_kho(san):
    san["don"].update(trang_thai="da_huy", conversation_id=uuid.uuid4())
    with pytest.raises(thao_tac_don.LoiThaoTacDon) as e:
        huy(conversation_id=uuid.uuid4())
    assert e.value.ma == 409 and san["tra_hang"] == []


def test_huy_lan_dau_khong_doi(san):
    san["don"].update(erp_ma_don="SAL-1")
    kq = huy()
    assert kq == {"ok": True, "ma_don": "DH-BL-1", "da_tra_kho": 1, "can_kiem_kho": False,
                  "can_huy_tay": kq["can_huy_tay"]}
    assert "da_huy_tu_truoc" not in kq
    assert _loai(san) == ["order.cancel", "order.cancel_can_huy_tay"]
    (ct,) = [kw for k, kw in san["su_kien"] if k == "order.cancel"]
    assert ct["trang_thai_cu"] == "da_chot" and "bu_hau_huy" not in ct


# ------------------------------------------- lời báo của đề xuất AI phải khớp

def _thi_hanh_de_xuat_huy(monkeypatch, kq_huy: dict):
    from agent.ai_agent import uy_quyen
    from agent.api.ai import uy_quyen_ai

    da_dong: list = []

    async def huy(oid, *, actor, conversation_id=None):
        return kq_huy

    async def dong(oid, ly_do, *, boi):
        da_dong.append((oid, ly_do))

    monkeypatch.setattr(thao_tac_don, "huy_don", huy)
    monkeypatch.setattr(uy_quyen, "dong_theo_don", dong)
    oid = uuid.uuid4()
    kq = asyncio.run(uy_quyen_ai._thi_hanh_huy_don(
        {"tham_so": {"order_id": str(oid)}, "conversation_id": uuid.uuid4()},
        {"ten_dang_nhap": "lan", "ten_hien_thi": "Lan"}))
    return kq, da_dong


def test_duyet_de_xuat_huy_ma_lan_bam_lai_vua_tra_kho_thi_bao_la_da_lam(monkeypatch):
    """
    Lần bấm lại vừa trả nốt hàng về kho mà thẻ vẫn báo "không thi hành lần
    nữa" là nói ngược việc vừa xảy ra — người duyệt tưởng kho còn kẹt.
    """
    (ok, kq, loi, _), da_dong = _thi_hanh_de_xuat_huy(monkeypatch, {
        "ok": True, "da_huy_tu_truoc": True, "da_tra_kho": 2, "ma_don": "DH-1",
        "ghi_chu": "Đơn đã huỷ từ trước nhưng kho CHƯA được trả — vừa trả nốt 2 mặt hàng về kho."})
    assert ok is True and loi is None and kq["da_tra_kho"] == 2
    assert len(da_dong) == 1


def test_duyet_de_xuat_huy_tren_don_da_huy_tron_ven_van_bao_khong_thi_hanh(monkeypatch):
    (ok, _kq, loi, _), da_dong = _thi_hanh_de_xuat_huy(monkeypatch, {
        "ok": True, "da_huy_tu_truoc": True, "da_tra_kho": 0, "ma_don": "DH-1",
        "ghi_chu": "Đơn đã huỷ từ trước, không trả kho lần nữa."})
    assert ok is False and "đã huỷ từ trước" in loi
    assert da_dong == []

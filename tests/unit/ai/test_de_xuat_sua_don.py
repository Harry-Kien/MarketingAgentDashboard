"""GAP-17-01: proposal-only order changes, no ERP mutation or paid model."""
import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from agent.api.ai import uy_quyen_ai as api
from agent.commerce import thao_tac_don as service
from agent.ai_agent import tools, uy_quyen
from agent.erp import nha_may


@pytest.fixture
def context(monkeypatch):
    cid, oid = uuid4(), uuid4()
    order = dict(id=oid, ma_don="TEST-17", trang_thai="da_chot",
                 items=[dict(ma="SP1", ten="Sản phẩm thử", so_luong=1, don_gia=100)],
                 updated_at="2026-11-25", erp_ma_don="SO-TEST")

    async def read(sql, ma, conv):
        assert "conversation_id=$2" in sql
        return deepcopy(order) if ma == "TEST-17" and conv == cid else None

    monkeypatch.setattr(service.db, "fetchrow", read)
    erp = AsyncMock(return_value=dict(name="SO-TEST", docstatus=1,
                                     status="To Deliver and Bill", modified="v1"))
    gateway = type("ReadOnlyERP", (), {"doc_don": erp})()
    monkeypatch.setattr(nha_may, "cong", lambda: gateway)
    proposal = AsyncMock(return_value=(uuid4(), True))
    monkeypatch.setattr(uy_quyen, "tao_de_xuat", proposal)
    args = dict(ma_don="TEST-17", ma_san_pham="SP1", so_luong=2, ly_do="Khách cần thêm")
    return cid, order, args, proposal, erp


def test_quantity_proposal_no_execution(context):
    cid, order, args, proposal, erp = context
    result = asyncio.run(service.de_xuat_sua_don(args, cid))
    assert result["da_de_xuat"] and result["da_sua"] is False
    data = proposal.call_args.kwargs
    assert data["de_xuat"]["truoc"]["items"][0]["so_luong"] == 1
    assert data["de_xuat"]["sau"]["items"][0]["so_luong"] == 2
    assert order["items"][0]["so_luong"] == 1
    assert data["quyet"].can_duyet
    erp.assert_awaited_once_with("SO-TEST")


@pytest.mark.parametrize("key,value", [("ma_don", ""), ("ma_san_pham", ""),
    ("ly_do", ""), ("so_luong", None), ("so_luong", True), ("so_luong", 0),
    ("so_luong", 1000), ("so_luong", "2"), ("so_luong", 1), ("ma_san_pham", "OTHER")])
def test_missing_or_invalid_input(context, key, value):
    cid, _, args, proposal, _ = context
    args[key] = value
    assert not asyncio.run(service.de_xuat_sua_don(args, cid))["da_de_xuat"]
    proposal.assert_not_awaited()


@pytest.mark.parametrize("other_owner", [False, True])
def test_missing_or_foreign_order(context, other_owner):
    cid, _, args, proposal, erp = context
    if other_owner:
        cid = uuid4()
    else:
        args["ma_don"] = "NOT-FOUND"
    assert not asyncio.run(service.de_xuat_sua_don(args, cid))["da_de_xuat"]
    proposal.assert_not_awaited()
    erp.assert_not_awaited()


@pytest.mark.parametrize("field,value", [("trang_thai", "da_huy"),
    ("trang_thai", "da_giao"), ("trang_thai", "cho_dong_bo"),
    ("ma_van_don", "GHN1"), ("yeu_cau_huy_luc", "today")])
def test_ineligible_order(context, field, value):
    cid, order, args, proposal, _ = context
    order[field] = value
    assert not asyncio.run(service.de_xuat_sua_don(args, cid))["da_de_xuat"]
    proposal.assert_not_awaited()


@pytest.mark.parametrize("failure", [TimeoutError("SECRET"), RuntimeError("SECRET")])
def test_erp_errors_fail_closed(context, failure):
    cid, _, args, proposal, erp = context
    erp.side_effect = failure
    result = asyncio.run(service.de_xuat_sua_don(args, cid))
    assert not result["da_de_xuat"] and "SECRET" not in str(result)
    proposal.assert_not_awaited()


@pytest.mark.parametrize("changed", [None, "local", "erp", "owner"])
def test_approval_revalidates_and_never_claims_success(context, changed):
    """
    Cổng giả chỉ có `doc_don` (không có năng lực sửa) — dù `.env` của máy
    đặt ERP_LOAI=erpnext, đề xuất còn hiệu lực vẫn rơi về xử lý tay, còn đề
    xuất đã cũ (đơn đổi, sai hội thoại) thì KHÔNG thi hành và không giao
    việc sửa tay theo một bức ảnh cũ.
    """
    cid, order, args, proposal, erp = context

    async def run():
        await service.de_xuat_sua_don(args, cid)
        data = proposal.call_args.kwargs
        dx = dict(hanh_dong="sua_don", conversation_id=cid, order_id=order["id"],
                  tham_so=data["tham_so"], de_xuat=data["de_xuat"])
        if changed == "local":
            order["updated_at"] = "v2"
        if changed == "erp":
            erp.return_value["modified"] = "v2"
        if changed == "owner":
            dx["conversation_id"] = uuid4()
        ok, result, error, _ = await api._thi_hanh(dx, {"ten_dang_nhap": "tester"})
        assert not ok and error and result["da_sua"] is False
        if changed is None:
            assert result["can_xu_ly_thu_cong"] is True
        else:
            assert not result.get("can_xu_ly_thu_cong")
    asyncio.run(run())


def test_business_permission_required(monkeypatch):
    monkeypatch.setattr(api.db, "fetchrow", AsyncMock(return_value={
        "conversation_id": uuid4(), "hanh_dong": "sua_don"}))
    monkeypatch.setattr(api, "chan_neu_ngoai_kenh", AsyncMock())
    monkeypatch.setattr(api.xac_thuc, "duoc_phep", lambda *_: False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api._kiem_quyen_de_xuat(uuid4(), {}))
    assert exc.value.status_code == 403


def test_support_flag_and_dispatch(monkeypatch):
    hd = uy_quyen.DANH_MUC["sua_don"]
    assert hd.ho_tro and hd.cau_hinh_duoc and hd.mac_dinh == "co_phe_duyet"
    assert "tu_dong" not in hd.muc_cho_phep
    assert hd.quyen_thi_hanh == "don.sua"
    assert uy_quyen.CONG_CU_HANH_DONG["de_xuat_sua_don"] == "sua_don"
    assert asyncio.run(uy_quyen.phan_loai_cong_cu("de_xuat_sua_don")) == "hanh_dong"
    assert any(t["name"] == "de_xuat_sua_don" for t in tools.TOOLS)


def test_actual_tool_dispatch_and_skill_disable(context, monkeypatch):
    from agent.ky_nang import kho_ky_nang

    cid, _, args, proposal, _ = context
    monkeypatch.setattr(service.db, "log_event", AsyncMock())
    disabled = AsyncMock(return_value=False)
    monkeypatch.setattr(kho_ky_nang, "dang_tat", disabled)
    monkeypatch.setattr(kho_ky_nang, "tim_plugin", AsyncMock(return_value=None))
    assert asyncio.run(tools.run_tool("de_xuat_sua_don", args, cid))["da_de_xuat"]
    proposal.assert_awaited_once()
    disabled.return_value = True
    assert asyncio.run(tools.run_tool("de_xuat_sua_don", args, cid))["can_chuyen_nhan_vien"]
    proposal.assert_awaited_once()


def test_channel_scope_rechecked(monkeypatch):
    monkeypatch.setattr(api.db, "fetchrow", AsyncMock(return_value={
        "conversation_id": uuid4(), "hanh_dong": "sua_don"}))
    monkeypatch.setattr(api, "chan_neu_ngoai_kenh", AsyncMock(side_effect=HTTPException(403)))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api._kiem_quyen_de_xuat(uuid4(), {}))
    assert exc.value.status_code == 403


def test_erp_timeout_during_approval(context):
    cid, order, args, proposal, erp = context

    async def run():
        await service.de_xuat_sua_don(args, cid)
        data = proposal.call_args.kwargs
        erp.side_effect = TimeoutError("sensitive detail")
        ok, result, error, _ = await api._thi_hanh(dict(
            hanh_dong="sua_don", conversation_id=cid, order_id=order["id"],
            tham_so=data["tham_so"], de_xuat=data["de_xuat"]), {})
        assert not ok and result == {"da_sua": False} and "sensitive" not in error
        assert "đối soát" in error
    asyncio.run(run())


@pytest.mark.parametrize("status", ["Completed", "Closed", "Cancelled", "To Bill"])
def test_ineligible_erp_status(context, status):
    cid, _, args, proposal, erp = context
    erp.return_value["status"] = status
    assert not asyncio.run(service.de_xuat_sua_don(args, cid))["da_de_xuat"]
    proposal.assert_not_awaited()


@pytest.mark.parametrize("loai", ["tep", "odoo", "erpnext"])
def test_khong_co_duong_tu_dong_thi_xu_ly_tay(context, monkeypatch, loai):
    """
    ERP không phải ERPNext, hoặc là ERPNext mà cổng không có năng lực sửa:
    duyệt chỉ chuyển sang chờ xử lý tay — không giả thành công, không ghi gì.
    """
    from agent.config import settings

    cid, order, args, proposal, erp = context
    monkeypatch.setattr(settings, "erp_loai", loai)

    async def run():
        assert (await service.de_xuat_sua_don(args, cid))["da_de_xuat"]
        data = proposal.call_args.kwargs
        ok, result, reason, _ = await api._thi_hanh(dict(
            hanh_dong="sua_don", conversation_id=cid, order_id=order["id"],
            tham_so=data["tham_so"], de_xuat=data["de_xuat"]), {})
        assert not ok and result["can_xu_ly_thu_cong"] and not result["da_sua"]
        assert reason.startswith("CHƯA sửa đơn")
        assert (loai in reason) if loai != "erpnext" else ("năng lực sửa" in reason)
        assert erp.await_count == 2  # đọc lúc đề xuất và lúc duyệt; cổng giả không có hàm ghi
    asyncio.run(run())


def test_de_xuat_mang_van_tay_va_phien_ban(context):
    cid, order, args, proposal, _ = context
    asyncio.run(service.de_xuat_sua_don(args, cid))
    ts = proposal.call_args.kwargs["tham_so"]
    assert ts["phien_ban"] == service.PHIEN_BAN_DE_XUAT_SUA
    assert ts["van_tay"] == service.van_tay(proposal.call_args.kwargs["de_xuat"]["truoc"])
    assert proposal.call_args.kwargs["de_xuat"]["sau"]["tong_tien"] == 200


def test_muc_khong_su_dung_chan_de_xuat(context, monkeypatch):
    """Quản trị đặt «Sửa đơn» = Không sử dụng: AI không tạo đề xuất, chuyển người."""
    cid, _, args, proposal, _ = context
    chan = AsyncMock(return_value={"bi_chan": True, "can_chuyen_nhan_vien": True})
    monkeypatch.setattr(uy_quyen, "chan_chuyen_nguoi", chan)
    kq = asyncio.run(service.de_xuat_sua_don(
        args, cid, quyet=uy_quyen.QuyetDinh("sua_don", "tu_dong", "khong_su_dung")))
    assert kq["can_chuyen_nhan_vien"]
    proposal.assert_not_awaited()
    chan.assert_awaited_once()


@pytest.mark.parametrize("co_km", [False, True])
def test_don_co_khuyen_mai_thi_nhac_nguoi_duyet_tinh_lai_muc_giam(context, co_km):
    """Mua 2 giảm 10%, bớt còn 1 thì mức giảm đổi. Người duyệt phải được nhắc."""
    cid, order, args, proposal, _ = context
    if co_km:
        order["items"][0].update(khuyen_mai="Ưu đãi Tết", giam_phan_tram=10, gia_goc=110)
    asyncio.run(service.de_xuat_sua_don(args, cid))
    rui_ro = proposal.call_args.kwargs["can_cu"]["rui_ro"]
    assert any("Ưu đãi Tết" in r for r in rui_ro) is co_km

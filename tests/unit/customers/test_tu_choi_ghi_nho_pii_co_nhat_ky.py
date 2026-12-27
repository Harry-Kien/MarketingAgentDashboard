"""Từ chối lưu dữ liệu cá nhân vào trí nhớ AI thì phải để lại dấu vết.

VÌ SAO CÓ TỆP NÀY
-----------------
Khi khách chưa đồng ý rõ ràng, luồng tự động không lưu mẩu có dấu hiệu là
dữ liệu cá nhân (số điện thoại, email, địa chỉ). Quyết định ấy đúng. Nhưng nó
`return` trơn: nhân viên thấy AI "quên" điều khách vừa nói mà không nơi nào
cho biết đó là chốt quyền riêng tư chứ không phải lỗi — và ngược lại, khi
chốt hỏng (không bao giờ kích hoạt, hoặc chặn hết) cũng không ai thấy.

Dòng nhật ký KHÔNG được mang nội dung khách gõ: ghi số điện thoại vào log để
báo rằng mình đã không lưu số điện thoại là làm hỏng chính điều đang bảo vệ.
"""
from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

from agent.customers import ho_so_khach


def _gia_ngu_canh(monkeypatch, *, can_cu: str, contact_id):
    async def _ngu_canh(**_kw):
        return {"blocked": False, "contact_id": contact_id, "origin_contact_id": contact_id,
                "contact_point_id": None}

    async def _can_cu(_db, *, contact_id=None):
        return can_cu

    monkeypatch.setattr(ho_so_khach, "_phan_giai_ngu_canh_contact", _ngu_canh)
    monkeypatch.setattr(ho_so_khach, "xac_dinh_can_cu_xu_ly_ghi_nho_ai", _can_cu)


def test_tu_choi_luu_pii_ghi_nhat_ky_khong_kem_noi_dung(monkeypatch, caplog):
    cid = uuid4()
    _gia_ngu_canh(monkeypatch, can_cu="cskh_operational_minimization", contact_id=cid)

    with caplog.at_level(logging.INFO, logger="agent.ho_so_khach"):
        asyncio.run(ho_so_khach.ghi("zuid-1", "zalo_oa", "Số của em là 0912345678 nhé"))

    dong = [r.getMessage() for r in caplog.records if r.name == "agent.ho_so_khach"]
    assert len(dong) == 1, dong
    assert "chưa có đồng ý" in dong[0] and str(cid) in dong[0]
    assert "0912345678" not in dong[0] and "Số của em" not in dong[0]

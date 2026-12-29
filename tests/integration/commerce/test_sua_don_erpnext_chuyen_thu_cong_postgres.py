"""
Cửa hàng ERPNext (Single SoR): duyệt đề xuất SỬA ĐƠN luồng cũ không được chết
ở «Lỗi hệ thống» — trên Postgres THẬT, qua đúng cửa API nút Duyệt, ERP giả.

NGÕ CỤT ĐÃ CÓ THẬT
------------------
`thuc_thi_sua_don.thuc_hien` đi tới `kho.dieu_chinh_theo_sua_don`; ở chế độ
ERPNext chốt INV-20 ném `LoiViPhamSingleSoRKhoLegacy`; cửa API bắt `Exception`
và ghi đề xuất `loi` với «Lỗi hệ thống: LoiViPhamSingleSoRKhoLegacy». Người
duyệt đọc «lỗi hệ thống» thì chờ kỹ thuật, không ai sửa đơn cho khách — mà
đây không phải lỗi: chế độ này không có đường tự động.

Test đi qua HTTP + Postgres chứ không gọi thẳng `thuc_hien`, vì cái cần canh
là TRẠNG THÁI ĐỀ XUẤT người duyệt thấy và đường đóng việc tay sau đó
(`hoan-tat-thu-cong`) — thứ bản giả lập `db` không có.

Dùng chung lược đồ dựng tay với `test_sua_don_erp_postgres.py` (CSDL `kiemthu`,
schema ngẫu nhiên, tự xoá). Không chạy lifespan, worker, mô hình hay ERP thật.
"""
from __future__ import annotations

import asyncio
import logging
from uuid import UUID

import pytest

from agent import db
from agent.commerce import kho, thao_tac_don, thuc_thi_sua_don
from tests.integration.commerce.test_sua_don_erp_postgres import (
    ARGS,
    _csdl_tam,
    _loai_su_kien,
    _so_kho,
)


async def _chua_doi_gi(mt) -> None:
    assert mt.cong.so_lan_ghi == 0, "chuyển xử lý tay mà Sales Order vẫn bị ghi"
    assert await kho.lay("SP-A") == 10 and await kho.lay("SP-B") == 10
    assert await _so_kho() == [], "chế độ ERPNext mà sổ kho PostgreSQL có dòng mới"
    don = await db.fetchrow("SELECT * FROM orders WHERE id=$1", mt.oid)
    assert don["trang_thai"] == "da_chot" and don["tong_tien"] == 330000
    assert [i["so_luong"] for i in don["items"]] == [1, 2]


def test_o_erpnext_duyet_sua_don_chuyen_xu_ly_tay_roi_dong_duoc_bang_tay(monkeypatch, caplog):
    async def run():
        async with _csdl_tam(monkeypatch, "erpnext") as mt:
            kho_goi: list[dict] = []
            kho_that = kho.dieu_chinh_theo_sua_don

            async def soi_kho(ma_don, thay_doi):
                # Ghi lại rồi gọi hàm THẬT — chốt Single SoR không bị che.
                kho_goi.append(dict(thay_doi))
                return await kho_that(ma_don, thay_doi)
            monkeypatch.setattr(kho, "dieu_chinh_theo_sua_don", soi_kho)

            dx1 = await thao_tac_don.de_xuat_sua_don(ARGS, mt.cid)
            dx2 = await thao_tac_don.de_xuat_sua_don(dict(ARGS, so_luong=4), mt.cid)
            assert dx1["da_de_xuat"] and dx2["da_de_xuat"]

            async with mt.trinh_khach(monkeypatch) as client:
                p1 = f"/api/ai-de-xuat/{dx1['de_xuat_id']}"
                with caplog.at_level(logging.WARNING, logger="agent.thuc_thi_sua_don"):
                    r = await client.post(p1 + "/duyet")
                assert r.status_code == 200, r.text
                kq = r.json()

                # 1. Kết cục là VIỆC CỦA NGƯỜI, có lý do đọc được — không phải lỗi hệ thống.
                assert kq["ok"] is False and kq["trang_thai"] == "cho_xu_ly_thu_cong", kq
                assert kq["nhan_trang_thai"] == "Chờ xử lý thủ công — chưa sửa đơn"
                assert kq["ket_qua"]["can_xu_ly_thu_cong"] is True and kq["ket_qua"]["da_sua"] is False
                assert kq["ket_qua"]["ma_ly_do"] == thuc_thi_sua_don.MA_LY_DO_SINGLE_SOR
                assert kq["ket_qua"]["erp_ma_don"] == "SO-PG" and kq["ket_qua"]["thay_doi"] == {"SP-A": 2}
                for can in ("CHƯA sửa đơn", "ERPNext", "SO-PG", "SP-A từ 1 thành 3",
                            "Xác nhận đã xử lý thủ công"):
                    assert can in kq["loi"], (can, kq["loi"])
                assert "Lỗi hệ thống" not in kq["loi"] and "LoiViPham" not in kq["loi"]

                # 2. Kho PostgreSQL KHÔNG bị gọi, ERP KHÔNG bị ghi, sổ đơn nguyên.
                assert kho_goi == [], "chế độ ERPNext mà đường sửa đơn vẫn gọi kho PostgreSQL"
                await _chua_doi_gi(mt)

                # 3. Có nhật ký: dòng WARNING cho người vận hành + sự kiện kiểm toán có mã lý do.
                canh = [x for x in caplog.records if x.name == "agent.thuc_thi_sua_don"]
                assert len(canh) == 1 and canh[0].levelno == logging.WARNING
                assert "DH-PG" in canh[0].getMessage()
                sk = await db.fetchrow(
                    "SELECT actor, detail FROM events WHERE kind='ai.de_xuat.cho_xu_ly_thu_cong'")
                assert sk is not None and sk["actor"] == "nv_duyet"
                assert sk["detail"]["ket_qua"]["ma_ly_do"] == thuc_thi_sua_don.MA_LY_DO_SINGLE_SOR
                assert "ai.de_xuat.loi" not in await _loai_su_kien()

                luu = await db.fetchrow("SELECT * FROM ai_de_xuat WHERE id=$1", UUID(dx1["de_xuat_id"]))
                assert luu["trang_thai"] == "cho_xu_ly_thu_cong" and luu["duyet_boi"] == mt.uid
                assert luu["thuc_hien_luc"] is None and luu["loi"] == kq["loi"]

                # 4. Không phải ngõ cụt mới: chưa sửa tay thì KHÔNG đóng được…
                r_som = await client.post(p1 + "/hoan-tat-thu-cong", json={"ghi_chu": "bấm thử"})
                assert r_som.status_code == 409 and "bằng chứng" in r_som.json()["detail"].lower()

                # …nhân viên sửa Sales Order trên ERPNext + sổ đơn (mô phỏng) thì đóng được.
                mt.cong.so["items"][0]["qty"] = 3.0
                mt.cong.so["modified"] = "m-tay"
                await db.execute(
                    "UPDATE orders SET items=$2, tong_tien=630000, updated_at=now() WHERE id=$1",
                    mt.oid, [dict(mt.items[0], so_luong=3, thanh_tien=450000), mt.items[1]])
                r_xong = await client.post(
                    p1 + "/hoan-tat-thu-cong",
                    json={"ghi_chu": "Đã Update Items trên ERPNext", "ma_tham_chieu": "SO-PG"})
                assert r_xong.status_code == 200, r_xong.text
                assert r_xong.json()["trang_thai"] == "da_thuc_hien"
                assert r_xong.json()["ket_qua"]["qua"] == "xu_ly_thu_cong"

                # 5. CHIỀU NGƯỢC — nhánh mới không biến mọi thứ thành việc tay: đề xuất
                # viết theo đơn CŨ vẫn «không thi hành» (`loi`), không thành việc tay oan.
                r2 = await client.post(f"/api/ai-de-xuat/{dx2['de_xuat_id']}/duyet")
                assert r2.status_code == 200 and r2.json()["trang_thai"] == "loi", r2.text
                assert "đề xuất mới" in r2.json()["loi"]
                assert not r2.json()["ket_qua"].get("can_xu_ly_thu_cong")

            assert kho_goi == [] and mt.cong.so_lan_ghi == 0
            assert await _so_kho() == []
            ev = await _loai_su_kien()
            assert "don.sua" not in ev and ev.count("ai.de_xuat.thuc_hien") == 0
    asyncio.run(run())


@pytest.mark.parametrize("loai", ["tep", "odoo"])
def test_che_do_mac_dinh_khong_dinh_nhanh_single_sor(monkeypatch, caplog, loai):
    """
    Chiều ngược: chế độ kho PostgreSQL giữ NGUYÊN kết cục và câu chữ cũ — không
    mã lý do Single SoR, không dòng cảnh báo của nhánh ERPNext, kho không bị gọi.
    """
    async def run():
        async with _csdl_tam(monkeypatch, loai) as mt:
            dx = await thao_tac_don.de_xuat_sua_don(ARGS, mt.cid)
            async with mt.trinh_khach(monkeypatch) as client:
                with caplog.at_level(logging.WARNING, logger="agent.thuc_thi_sua_don"):
                    kq = (await client.post(f"/api/ai-de-xuat/{dx['de_xuat_id']}/duyet")).json()
            assert kq["trang_thai"] == "cho_xu_ly_thu_cong", kq
            assert kq["ket_qua"] == {"can_xu_ly_thu_cong": True, "da_sua": False}
            assert kq["loi"] == (f"CHƯA sửa đơn. ERP đang dùng ({loai}) không có đường sửa đơn "
                                 "tự động — nhân viên sửa trên sổ đơn/ERP rồi xác nhận.")
            assert not [x for x in caplog.records if x.name == "agent.thuc_thi_sua_don"]
            await _chua_doi_gi(mt)
    asyncio.run(run())

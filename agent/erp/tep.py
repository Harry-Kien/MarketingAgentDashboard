"""
Adapter đọc danh mục CỦA HỆ THỐNG (bảng `san_pham_nha`) — nguồn MẶC ĐỊNH.

Tên cấu hình vẫn là `ERP_LOAI=tep` vì danh mục từng là một tệp JSON, và mọi cửa
hàng đã cài đều ghi chữ ấy trong `.env`. Truyền `duong_dan` thì đọc đúng tệp ấy:
test hợp đồng dùng lối này để chạy không cần CSDL.

VÌ SAO NÓ TỒN TẠI KHI ĐÃ CÓ ADAPTER ERP THẬT
--------------------------------------------
Không có adapter này làm mặc định thì máy vừa clone về phải dựng xong Odoo mới
chạy được một dòng — và CI job `clone-sach` chết.

Nó cũng là bản đối chiếu: test hợp đồng chạy chung cho cả bốn adapter, và
adapter này là cái rẻ nhất để chạy chúng.

VÌ SAO ĐỌC HỎNG THÌ NÉM CHỨ KHÔNG TRẢ RỖNG
------------------------------------------
Trả rỗng nghĩa là "cửa hàng không có sản phẩm nào". Agent tin, chuyển hết
cho người, và không có dòng log nào nói vì sao. Đó đúng là khuôn hỏng im
lặng đã cắn repo này bốn lần.
"""
from __future__ import annotations

import pathlib

from agent.erp import ho_so
from agent.erp.hop_dong import Gia, LoiERP, SanPhamERP, TonKho


class NguonTep:
    ten = "tep"

    def __init__(self, duong_dan: pathlib.Path | None = None):
        self._duong_dan = duong_dan

    async def _doc(self) -> dict:
        try:
            return await ho_so.doc_danh_muc(self._duong_dan)
        except Exception as exc:  # noqa: BLE001
            raise LoiERP(f"Không đọc được danh mục của hệ thống: {type(exc).__name__}") from exc

    async def danh_muc_tron_goi(self) -> dict:
        """
        Cả danh mục kèm giá và tồn trong MỘT lần đọc.

        Đi đường chung (hỏi giá, tồn từng mã) thì 100 món là 200 lượt đọc CSDL cho
        mỗi câu hỏi của khách, và giá kẹt lại trong bộ đệm của cổng 15 phút sau
        khi một tiến trình khác vừa đổi.
        """
        d = await self._doc()
        # Chưa có giá thì không đưa ra: mời khách hỏi rồi trả lời bằng số bịa.
        sp = [{**x, "loai": x.get("loai") or "", "dung_tich": x.get("dung_tich") or "",
               "duoc_gioi_thieu": ho_so.du_tu_van(x),
               # Không ghi tồn thì là 0, KHÔNG bỏ món đi: số sống ở bảng `ton_kho`
               # được `danh_muc.lay_song` chồng lên sau bước này.
               "ton_kho": x.get("ton_kho") or 0}
              for x in d.get("san_pham", [])
              if not x.get("ngung_ban") and x.get("gia") is not None]
        return {"san_pham": sp, "don_hang": d.get("don_hang", [])}

    async def danh_sach_san_pham(
        self, chi_ban_duoc: bool = True
    ) -> list[SanPhamERP]:
        ds = [
            SanPhamERP(
                ma=str(sp.get("ma", "")),
                ten=str(sp.get("ten", "")),
                loai=str(sp.get("loai") or ""),
                dung_tich=str(sp.get("dung_tich") or ""),
                ban_duoc_phep=not sp.get("ngung_ban", False),
            )
            for sp in (await self._doc()).get("san_pham", [])
        ]
        return [sp for sp in ds if sp.ban_duoc_phep] if chi_ban_duoc else ds

    async def gia(self, ma: str) -> Gia | None:
        for sp in (await self._doc()).get("san_pham", []):
            if sp.get("ma") == ma and sp.get("gia") is not None:
                return Gia(gia_ban=int(sp["gia"]), nguon="danh_muc")
        return None

    async def ton_kho(self, ma: str) -> TonKho | None:
        for sp in (await self._doc()).get("san_pham", []):
            if sp.get("ma") == ma and sp.get("ton_kho") is not None:
                return TonKho(ban_duoc=int(sp["ton_kho"]))
        return None

    async def suc_khoe(self) -> bool:
        try:
            await self._doc()
        except LoiERP:
            return False
        return True

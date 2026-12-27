"""
Adapter ERPNext — REST của Frappe.

CHƯA XÁC MINH TRÊN INSTANCE THẬT
--------------------------------
Dựng theo tài liệu Frappe. Tên DocType và tên trường ở bản ERPNext của bạn
có thể khác. `python -m scripts.integrations.thu_erp` gọi thật và in ra thứ nó tìm thấy —
chạy nó TRƯỚC khi cho khách thật đi qua đường này.

BA CÁI BẪY, CẢ BA ĐỀU HỎNG IM LẶNG
----------------------------------
1. `limit_page_length=0`. Frappe mặc định trả 20 bản ghi. Quên tham số này
   thì cửa hàng 60 SKU chỉ thấy 20, agent tư vấn trên danh mục bị cắt cụt,
   và không có lỗi nào được ném.

2. `ban_duoc = actual_qty - reserved_qty`. `actual_qty` là hàng trong kho;
   phần đã bị đơn khác đặt nằm ở `reserved_qty`. Lấy nhầm `actual_qty` là
   hứa bán món đã có người mua.

3. Danh sách rỗng KHÁC số 0. Không có bản ghi `Bin` nghĩa là chưa biết, và
   trả 0 là nói dối một cách tự tin — tầng trên không phân biệt được.

VÌ SAO NÉM CHỨ KHÔNG NUỐT LỖI
-----------------------------
Adapter ném `LoiERP`; `agent/erp/cong.py` là nơi DUY NHẤT quyết định biến
lỗi thành `None`. Nuốt lỗi ở đây thì bộ đếm ngắt mạch không bao giờ tăng và
mạch không bao giờ mở.
"""
from __future__ import annotations

import json
from datetime import date as _date
from datetime import datetime as _datetime
from datetime import timezone as _timezone
from datetime import timedelta as _timedelta
from typing import Any
from urllib.parse import quote

import httpx

from agent.core.tls import ngu_canh_tls
from agent.config import settings
from agent.erp.hop_dong import (DongDon, Gia, KetQuaDon, Lo, LoiERP,
                                SanPhamERP, TonKho, TuChoiERP)
from agent.erp.thuong_mai_v2 import (
    TapPhuongThucErpNextV2,
    chon_ban_ghi_gia_hieu_luc,
)

# Frappe mặc định phân trang 20. Xem bẫy số 1 ở đầu file.
KHONG_PHAN_TRANG = "0"

_TRUONG_ITEM = ["item_code", "item_name", "item_group", "stock_uom",
                "is_sales_item"]
_TRUONG_GIA = [
    "price_list_rate",
    "currency",
    "price_list",
    "valid_from",
    "valid_upto",
    "batch_no",
    "selling",
    "modified",
]
_TRUONG_BIN = ["actual_qty", "reserved_qty", "reserved_stock", "warehouse"]

# Hai bộ trường cho `Batch`, thử theo thứ tự.
#
# ERPNext v14 có `batch_qty` là trường thật. v15 chuyển số lượng lô sang
# `Serial and Batch Bundle`, và tuỳ bản mà `batch_qty` còn hay mất. Hỏi một
# trường không tồn tại thì Frappe trả 417, nên phải thử rồi lùi.
#
# Lùi về bộ KHÔNG có số lượng chứ không bỏ luôn tính năng: biết hạn của lô
# mà không biết còn bao nhiêu vẫn hơn không biết gì — miễn là `so_luong`
# mang None để tầng trên không tưởng nhầm là đã bán hết.
_TRUONG_LO = ["name", "expiry_date", "batch_qty"]
_TRUONG_LO_KHONG_SO = ["name", "expiry_date"]

# Nhãn thay cho thông tin nhận dạng sau khi khách yêu cầu xoá. Khớp
# `agent/core/du_lieu_ca_nhan.AN_DANH` để hai bên đọc ra cùng một thứ.
AN_DANH = "[đã ẩn danh theo yêu cầu]"

# TB-M02 / BR-VC-11: Delivery Note của ERPNext chỉ phản ánh chứng từ XUẤT KHO
# (`trang_thai_giu_hang = da_xuat_kho`), TUYỆT ĐỐI không ánh xạ sang trạng thái
# giao nhận của hãng vận chuyển (`InternalShippingStatus`: delivering/delivered).
# Khi vừa lập Delivery Note bàn giao tại cửa kho, ERPNext đặt `status = "To Bill"`;
# nếu suy diễn sang `delivered` sẽ báo sai khách "đã giao hàng" và ghi đè webhook GHN/GHTK.

_TRUONG_VAN_DON = (
    "custom_shipping_tracking_number",
    "custom_shipping_carrier",
    "custom_shipping_status",
    "custom_shipping_synced_at",
    "custom_shipping_reference",
)


_DOC_META_KEYS = ("doctype", "docstatus", "modified", "creation", "owner")


def _khop_truong_van_don(key: str, actual: object, expected: str) -> bool:
    """So khớp giá trị trường vận đơn, chịu được hậu tố `.000000` của Datetime."""
    thuc_te = str(actual or "").strip()
    ky_vong = str(expected or "").strip()
    if key == "custom_shipping_synced_at":
        return thuc_te[:19] == ky_vong[:19]
    return thuc_te == ky_vong


def _doc_json_dict(res: httpx.Response, ngu_canh: str) -> dict:
    try:
        goi = res.json()
    except ValueError as exc:
        raise LoiERP(f"ERPNext trả thân không phải JSON khi {ngu_canh}") from exc
    data = goi.get("data") if isinstance(goi, dict) else None
    if not isinstance(data, dict):
        raise LoiERP(f"ERPNext trả dữ liệu không hợp lệ khi {ngu_canh}")
    return dict(data)


def _thong_diep_loi(res: httpx.Response) -> str:
    """Bóc thông điệp người đọc được ra khỏi lỗi của Frappe.

    Frappe nhét lỗi thật vào `exception` hoặc `_server_messages` (một chuỗi
    JSON lồng trong JSON). Trả nguyên `res.text` là ném cả trang HTML lỗi
    vào ghi chú đơn, và người trực không đọc nổi.
    """
    try:
        goi = res.json()
    except ValueError:
        return f"ERPNext {res.status_code}"
    if goi.get("exception"):
        return str(goi["exception"])
    tin = goi.get("_server_messages")
    if tin:
        try:
            trong = json.loads(tin)
            if trong:
                return str(json.loads(trong[0]).get("message") or trong[0])
        except (ValueError, TypeError, KeyError):
            return str(tin)
    return str(goi.get("message") or f"ERPNext {res.status_code}")


class NguonErpNext(TapPhuongThucErpNextV2):
    ten = "erpnext"

    def __init__(
        self,
        goc: str | None = None,
        api_key: str | None = None,
        api_secret: str | None = None,
        ma_kho: str | None = None,
        pricelist: str | None = None,
        nhom_khach: str | None = None,
        khu_vuc_khach: str | None = None,
        ngay_giao_sau: int | None = None,
        submit_don: bool | None = None,
        client: httpx.AsyncClient | None = None,
        # Hạn NGOÀI CÙNG của thư viện HTTP, không phải hạn của đường chat.
        #
        # `Cong` cắt sớm hơn bằng `asyncio.wait_for` theo `ERP_HAN_CHO_GIAY`
        # (mặc định 4s) cho mỗi lần thử. Con số ở đây chỉ để một kết nối
        # treo không nằm lại mãi sau khi cổng đã bỏ cuộc — nên nó phải LỚN
        # HƠN hạn của cổng, không nhỏ hơn.
        #
        # Bản trước để 15s và KHÔNG có hạn nào ở cổng, nên nó thành hạn thật
        # mà khách phải chờ. Nay 10s là trần dọn dẹp, không phải trần chờ.
        han_cho: float = 10.0,
        *,
        company: str | None = None,
        ma_kho_hong: str | None = None,
        han_cho_doc: float | None = None,
        han_cho_ghi: float = 15.0,
    ):
        from agent import cau_hinh_dong

        # Mặc định đọc qua cấu hình động (dashboard → CSDL → .env). Tham số
        # tường minh vẫn thắng: `kiem-tra` trên dashboard truyền giá trị chưa lưu.
        self._goc = (goc if goc is not None else cau_hinh_dong.lay("ERPNEXT_URL")).rstrip("/")
        khoa = api_key if api_key is not None else cau_hinh_dong.lay("ERPNEXT_API_KEY")
        bi_mat = (
            api_secret if api_secret is not None else cau_hinh_dong.lay("ERPNEXT_API_SECRET")
        )
        self._ma_kho = ma_kho if ma_kho is not None else cau_hinh_dong.lay("ERP_MA_KHO")
        self._pricelist = (
            pricelist if pricelist is not None else cau_hinh_dong.lay("ERP_PRICELIST")
        )
        self._company = (
            company if company is not None else settings.erp_company
        ).strip()
        self._ma_kho_hong = (
            ma_kho_hong if ma_kho_hong is not None else settings.erp_ma_kho_hong
        ).strip()
        self._han_cho_doc = float(han_cho_doc if han_cho_doc is not None else han_cho)
        self._han_cho_ghi = float(han_cho_ghi)
        self._dem_company = ""
        self._dem_kho_chuan: dict[str, str] = {}
        # Để trống là TỰ DÒ từ ERP. Điền vào .env khi muốn đơn rơi đúng nhóm
        # của cửa hàng thay vì nhóm đầu tiên ERP trả về.
        self._nhom_khach = (
            nhom_khach if nhom_khach is not None
            else settings.erp_nhom_khach
        )
        self._khu_vuc_khach = (
            khu_vuc_khach if khu_vuc_khach is not None
            else settings.erp_khu_vuc_khach
        )
        self._dem_nhom: dict[str, str] = {}
        # Số ngày cộng vào hôm nay để ra ngày giao hẹn trên Sales Order.
        self._ngay_giao_sau = int(
            ngay_giao_sau if ngay_giao_sau is not None
            else settings.erp_ngay_giao_sau
        )
        self._submit_don = bool(
            submit_don if submit_don is not None
            else settings.erp_submit_don
        )

        # Nổ lúc DỰNG, không đợi tới lời gọi đầu tiên.
        #
        # Thiếu mã kho mà vẫn chạy được thì lời gọi `Bin` trả về tồn của MỌI
        # kho cộng lại — một con số trông hoàn toàn hợp lý và sai. Không ai
        # phát hiện cho tới khi giao hàng từ kho không có hàng.
        if not self._goc:
            raise ValueError("Thiếu ERPNEXT_URL")
        if not khoa:
            raise ValueError("Thiếu ERPNEXT_API_KEY")
        if not bi_mat:
            raise ValueError("Thiếu ERPNEXT_API_SECRET")
        if not self._ma_kho:
            raise ValueError(
                "Thiếu ERP_MA_KHO. Bin của ERPNext là theo từng kho, nên "
                "'còn bao nhiêu' là câu hỏi không có đáp án nếu không nói "
                "kho nào."
            )
        if not self._pricelist:
            raise ValueError(
                "Thiếu ERP_PRICELIST. Không nói bảng giá nào thì mỗi sản "
                "phẩm có thể trả về nhiều mức giá khác nhau."
            )

        self._so_huu_client = client is None
        self._client = client or httpx.AsyncClient(
            verify=ngu_canh_tls(),
            base_url=self._goc, timeout=han_cho
        )
        self._headers = {"Authorization": f"token {khoa}:{bi_mat}"}

    async def aclose(self) -> None:
        """Đóng `httpx.AsyncClient` nội bộ khi Adapter tự khởi tạo (tránh rò socket)."""
        if self._so_huu_client:
            await self._client.aclose()

    async def dong(self) -> None:
        await self.aclose()

    async def __aenter__(self) -> NguonErpNext:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    # --- gọi thô ------------------------------------------------------

    async def _lay(self, doctype: str, loc: list, truong: list[str]) -> list[dict]:
        try:
            res = await self._client.get(
                f"/api/resource/{doctype}",
                params={
                    "filters": json.dumps(loc),
                    "fields": json.dumps(truong),
                    "limit_page_length": KHONG_PHAN_TRANG,
                },
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise LoiERP(f"Không gọi được ERPNext: {exc}") from exc

        if res.status_code != 200:
            # Ném chứ không trả rỗng. Rỗng nghĩa là "không có hàng nào" —
            # một câu trả lời khác hẳn "không hỏi được".
            raise LoiERP(
                f"ERPNext trả {res.status_code} khi đọc {doctype}"
            )
        try:
            return res.json().get("data", [])
        except ValueError as exc:
            raise LoiERP(f"ERPNext trả thân không phải JSON cho {doctype}") from exc

    # --- hợp đồng -----------------------------------------------------

    async def danh_sach_san_pham(
        self, chi_ban_duoc: bool = True
    ) -> list[SanPhamERP]:
        loc: list = [["disabled", "=", 0]]
        if chi_ban_duoc:
            loc.append(["is_sales_item", "=", 1])
        rows = await self._lay("Item", loc, _TRUONG_ITEM)
        return [
            SanPhamERP(
                ma=str(r.get("item_code") or ""),
                ten=str(r.get("item_name") or r.get("item_code") or ""),
                loai=str(r.get("item_group") or ""),
                dung_tich=str(r.get("stock_uom") or ""),
                # Đọc từ dữ liệu, KHÔNG suy từ tham số lọc. Suy ra thì khi
                # gọi với chi_ban_duoc=False mọi món đều mang cờ True —
                # sai, và sai một cách không thể phát hiện từ bên ngoài.
                ban_duoc_phep=bool(r.get("is_sales_item", 1)),
            )
            for r in rows
            if r.get("item_code")
        ]

    async def gia(self, ma: str) -> Gia | None:
        rows = await self._lay(
            "Item Price",
            [
                ["item_code", "=", ma],
                ["price_list", "=", self._pricelist],
                ["selling", "=", 1],
            ],
            _TRUONG_GIA,
        )
        if not rows:
            return None
        return chon_ban_ghi_gia_hieu_luc(
            rows,
            mac_dinh_pricelist=self._pricelist,
        )

    async def ton_kho(self, ma: str) -> TonKho | None:
        rows = await self._lay(
            "Bin",
            [["item_code", "=", ma], ["warehouse", "=", self._ma_kho]],
            _TRUONG_BIN,
        )
        if not rows:
            # Chưa biết, KHÔNG phải hết hàng. Xem bẫy số 3 ở đầu file.
            return None
        r = rows[0]
        co = float(r.get("actual_qty") or 0)
        # ERPNext v15 bật Stock Reservation ghi lượng giữ vào `reserved_stock` bên cạnh `reserved_qty`.
        giu = max(
            float(r.get("reserved_qty") or 0),
            float(r.get("reserved_stock") or 0),
        )
        # `max(0, ...)`: reserved > actual xảy ra thật khi kho đang lệch, và
        # số âm làm mọi phép so sánh "đủ hàng không" phía trên hành xử lạ.
        return TonKho(
            ban_duoc=max(0, int(co - giu)),
            ma_kho=str(r.get("warehouse") or self._ma_kho),
        )

    async def lo_hang(self, ma: str) -> list[Lo]:
        """
        Các lô CÒN HIỆU LỰC của một mã, kèm hạn dùng.

        Năng lực tuỳ chọn — xem ghi chú ở `NguonERP` trong hop_dong.py.

        Lọc `disabled = 0`: lô đã vô hiệu hoá vẫn nằm trong bảng, và lấy cả
        chúng là báo cho khách hạn của một lô cửa hàng đã ngừng bán.
        """
        loc = [["item", "=", ma], ["disabled", "=", 0]]
        try:
            rows = await self._lay("Batch", loc, _TRUONG_LO)
            co_so_luong = True
        except LoiERP:
            # Bản ERPNext này không có `batch_qty`. Lùi về bộ không số
            # lượng — và ĐÁNH DẤU, để `so_luong` mang None chứ không phải 0.
            rows = await self._lay("Batch", loc, _TRUONG_LO_KHONG_SO)
            co_so_luong = False

        ra: list[Lo] = []
        for r in rows:
            if not r.get("name"):
                continue
            sl: int | None = None
            if co_so_luong:
                tho = r.get("batch_qty")
                # `batch_qty` vắng mặt trong CHÍNH bản ghi này (Frappe trả
                # null cho trường ảo chưa tính) khác với "bản này không có
                # trường đó". Cả hai đều thành None, và đó là đúng.
                if tho is not None:
                    sl = max(0, int(float(tho)))
            ra.append(Lo(
                ma_lo=str(r["name"]),
                het_han=str(r["expiry_date"]) if r.get("expiry_date") else None,
                so_luong=sl,
            ))
        return ra

    async def suc_khoe(self) -> bool:
        try:
            res = await self._client.get(
                "/api/method/frappe.auth.get_logged_user",
                headers=self._headers,
            )
            if res.status_code != 200:
                return False
            user = str(res.json().get("message") or "").strip()
            # Không bao giờ chấp nhận Guest hoặc Administrator làm tài khoản tích hợp sống (OPS-01).
            return bool(user and user not in ("Guest", "Administrator"))
        except Exception:  # noqa: BLE001
            return False

    # --- đường GHI ----------------------------------------------------
    #
    # Mọi thứ dưới đây tạo dữ liệu KHÔNG XOÁ ĐƯỢC trong ERP của cửa hàng.
    # Chúng chỉ chạy khi `ERP_GHI_DON=true` — xem agent/erp/day_don.py.

    async def _tao(self, doctype: str, than: dict) -> dict:
        try:
            res = await self._client.post(
                f"/api/resource/{doctype}",
                json=than,
                headers={**self._headers, "content-type": "application/json"},
            )
        except httpx.HTTPError as exc:
            # NÉM, không trả thất bại. Mất mạng giữa chừng nghĩa là KHÔNG
            # BIẾT ERP đã nhận hay chưa — tầng trên phải thử lại, và bước tra
            # trước khi tạo sẽ chặn đơn thứ hai.
            raise LoiERP(f"Mất kết nối khi tạo {doctype}: {exc}") from exc

        if res.status_code in (200, 201):
            return res.json().get("data", {})
        if res.status_code >= 500:
            # 5xx cũng là KHÔNG BIẾT: ERP có thể đã ghi xong rồi mới ngã.
            raise LoiERP(f"ERPNext {res.status_code} khi tạo {doctype}")
        # 4xx là ERP hiểu và TỪ CHỐI. Đây là câu trả lời, không phải sự cố.
        raise TuChoiERP(_thong_diep_loi(res))

    async def _nhom_la(self, doctype: str, da_dat: str, bien_env: str) -> str:
        """
        Tên một nhóm LÁ của `doctype` — nhóm cha thì ERPNext từ chối.

        LỖI THẬT, ĐO ĐƯỢC 15.09.2026. Bản trước gõ cứng "All Customer
        Groups" và "All Territories". Cả hai là nhóm CHA trong mọi bản cài
        mặc định, nên ERPNext trả thẳng:

            Cannot select a Group type Customer Group.

        Nghĩa là bật `ERP_GHI_DON=true` thì MỌI đơn bị từ chối ngay ở bước
        tạo khách. Lỗi nằm im từ ngày viết vì cờ ghi đơn mặc định tắt, và
        adapter giả trong test nhận mọi giá trị — kể cả giá trị ERPNext sẽ
        từ chối.

        KHÔNG gõ cứng một tên khác ("Individual") để chữa: tên ấy đúng trên
        bản cài này, và cửa hàng sau có thể đã xoá hoặc đổi tên nó. Hỏi ERP
        thì chạy được trên mọi bản cài.

        Lọc `is_group = 0` NGAY TRONG truy vấn: bản cài có 40 nhóm thì kéo
        cả 40 về rồi bỏ 39 là phí một vòng mạng mỗi lần.

        Nhớ lại sau lần hỏi đầu: mỗi đơn thường là một khách mới, và hỏi
        lại là hai vòng mạng thừa cho từng đơn.
        """
        if da_dat:
            return da_dat
        dem = self._dem_nhom.get(doctype)
        if dem:
            return dem
        ds = await self._lay(doctype, [["is_group", "=", 0]], ["name"])
        if not ds:
            raise LoiERP(
                f"ERPNext không có {doctype} nào dùng được (mọi mục đều là "
                f"nhóm cha). Tạo một {doctype} không phải nhóm trong ERPNext, "
                f"hoặc đặt {bien_env} trong .env trỏ vào đúng nhóm muốn dùng."
            )
        ten = str(ds[0]["name"])
        self._dem_nhom[doctype] = ten
        return ten

    async def bao_dam_khach(self, ten: str, sdt: str, dia_chi: str) -> str:
        # Tra theo số điện thoại TRƯỚC. Tạo mới mỗi đơn thì một người thành
        # mười bản ghi, và báo cáo bán hàng bên ERP thành vô nghĩa.
        co = await self._lay(
            "Customer", [["mobile_no", "=", sdt]], ["name"]
        )
        if co:
            return str(co[0]["name"])
        moi = await self._tao("Customer", {
            "customer_name": ten,
            "mobile_no": sdt,
            "customer_type": "Individual",
            "customer_group": await self._nhom_la(
                "Customer Group", self._nhom_khach, "ERP_NHOM_KHACH"),
            "territory": await self._nhom_la(
                "Territory", self._khu_vuc_khach, "ERP_KHU_VUC_KHACH"),
            "primary_address": dia_chi,
        })
        return str(moi.get("name") or "")

    async def tim_don(self, khoa: str) -> str | None:
        """
        Đơn đã có bên ERP chưa — và nếu có mà còn NHÁP thì submit nốt.

        Lần trước có thể đã tạo xong rồi mới hỏng ở bước submit (mạng đứt,
        ERP 5xx). Bản trước thấy đơn là trả "xong": bản nháp nằm đó mãi, kho
        ERP không giữ chỗ, và mọi lần thử lại đều "xong" (rà soát 11.2026).
        """
        co = await self._lay(
            "Sales Order", [["po_no", "=", khoa]], ["name", "docstatus"],
        )
        if not co:
            return None
        ten = str(co[0]["name"])
        if self._submit_don and int(co[0].get("docstatus") or 0) == 0:
            try:
                await self._submit("Sales Order", ten)
            except TuChoiERP as exc:
                # LoiERP, không phải TuChoiERP: đơn ĐÃ có bên ERP. Từ chối ở
                # đây là tầng trên huỷ đơn bên này và trả kho — trong khi bản
                # nháp vẫn nằm bên ERP. Thử lại, quá số lần thì người xem.
                raise LoiERP(f"Đơn {ten} còn là bản nháp, submit bị từ chối: {exc}") from exc
        return ten

    async def doc_don(self, erp_ma_don: str) -> dict | None:
        """Đọc bằng chứng hiện hành của Sales Order, không tạo/sửa/hủy gì."""
        co = await self._lay(
            "Sales Order",
            [["name", "=", erp_ma_don]],
            ["name", "status", "docstatus", "modified"],
        )
        return dict(co[0]) if co else None

    # --- SỬA đơn đã submit ("Update Items") -----------------------------
    #
    # Ba hàm dưới là năng lực `NguonSuaDonERP` (hop_dong.py). Đã chạy thật
    # trên ERPNext 15.120 TEST ngày 03.12.2026: đổi số lượng, thêm dòng, bỏ
    # dòng đều cập nhật `reserved_qty` của Bin và `grand_total`; lỗi kiểm
    # (dòng/mã không có) trả 4xx và KHÔNG ghi nửa chừng — Frappe cuộn lại
    # cả yêu cầu.

    async def doc_don_day_du(self, erp_ma_don: str) -> dict:
        """Sales Order đầy đủ, kèm bảng `items` (tên dòng, đã giao, đã lập HĐ).

        Khác `doc_don` (danh sách 4 trường): sửa đơn cần TÊN DÒNG con để
        "Update Items" sửa đúng dòng ấy thay vì xoá rồi thêm — xoá dòng đã
        giữ chỗ rồi thêm lại là mất dấu `delivered_qty` của dòng cũ.
        """
        ma = str(erp_ma_don or "").strip()
        if not ma:
            raise TuChoiERP("Thiếu mã Sales Order ERPNext")
        try:
            res = await self._client.get(
                f"/api/resource/Sales%20Order/{quote(ma, safe='')}",
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise LoiERP(f"Không gọi được ERPNext: {exc}") from exc
        if res.status_code == 404:
            raise TuChoiERP(f"ERPNext không có Sales Order {ma}")
        if res.status_code in (408, 429) or res.status_code >= 500:
            raise LoiERP(f"ERPNext trả {res.status_code} khi đọc Sales Order")
        if res.status_code >= 400:
            raise TuChoiERP(_thong_diep_loi(res))
        return _doc_json_dict(res, "đọc Sales Order")

    async def chung_tu_phu_thuoc(self, erp_ma_don: str) -> dict[str, list[str]]:
        """Phiếu giao / hoá đơn (kể cả NHÁP) đang trỏ vào Sales Order này.

        Kể cả nháp: "Update Items" không nhìn phiếu nháp, nên sửa đơn xong
        thì phiếu giao nháp vẫn mang số lượng CŨ — kho đóng gói theo phiếu
        ấy và khách nhận sai số hàng. `per_delivered = 0` không bắt được
        chuyện này vì nháp chưa tính vào đó.
        """
        giao = await self._lay(
            "Delivery Note",
            [["Delivery Note Item", "against_sales_order", "=", erp_ma_don],
             ["docstatus", "<", 2]],
            ["name"],
        )
        hoa_don = await self._lay(
            "Sales Invoice",
            [["Sales Invoice Item", "sales_order", "=", erp_ma_don],
             ["docstatus", "<", 2]],
            ["name"],
        )
        return {
            "phieu_giao": sorted({str(r["name"]) for r in giao if r.get("name")}),
            "hoa_don": sorted({str(r["name"]) for r in hoa_don if r.get("name")}),
        }

    async def sua_dong_don(self, erp_ma_don: str, dong: list[dict]) -> None:
        """Gọi "Update Items" của ERPNext cho một Sales Order ĐÃ SUBMIT.

        `dong` là TOÀN BỘ dòng sau khi sửa: dòng có `docname` là dòng cũ
        được sửa; dòng không có là dòng mới; dòng cũ vắng mặt bị XOÁ. Đó là
        luật của chính ERPNext (`validate_and_delete_children`), nên tầng
        trên phải gửi đủ, không gửi "chỉ phần đổi".

        VÌ SAO KHÔNG PUT THẲNG `items` NHƯ ĐƠN NHÁP
        ------------------------------------------
        Đơn đã submit thì PUT bị từ chối ("Cannot edit submitted document"),
        và huỷ-rồi-sửa bản sửa đổi (amend) đẻ ra MỘT SALES ORDER MỚI tên
        khác — mọi thứ trỏ về tên cũ (vận đơn, đối soát, `orders.erp_ma_don`)
        đứt. "Update Items" sửa tại chỗ, giữ tên, và tự cập nhật giữ chỗ kho.

        NÉM, KHÔNG TRẢ THẤT BẠI: 4xx là ERP từ chối (TuChoiERP — câu trả lời,
        thử lại vẫn vậy); mạng đứt / 5xx là KHÔNG BIẾT đã ghi chưa (LoiERP) —
        tầng trên phải ĐỌC LẠI đơn để biết, không được gửi lại mù.
        """
        ma = str(erp_ma_don or "").strip()
        if not ma or not dong:
            raise TuChoiERP("Thiếu mã Sales Order hoặc dòng hàng để sửa")
        try:
            res = await self._client.post(
                "/api/method/erpnext.controllers.accounts_controller.update_child_qty_rate",
                data={
                    "parent_doctype": "Sales Order",
                    "trans_items": json.dumps(dong, ensure_ascii=False),
                    "parent_doctype_name": ma,
                    "child_docname": "items",
                },
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise LoiERP(f"Mất kết nối khi sửa Sales Order {ma}: {exc}") from exc
        if res.status_code in (408, 429) or res.status_code >= 500:
            raise LoiERP(f"ERPNext {res.status_code} khi sửa Sales Order {ma}")
        if res.status_code >= 400:
            raise TuChoiERP(_thong_diep_loi(res))

    async def doc_van_don(self, erp_ma_don: str) -> dict:
        """Đọc các custom field vận chuyển của đúng một Sales Order.

        Dùng resource endpoint thay vì list endpoint để phân biệt rõ đơn
        không tồn tại và cấu hình custom field còn thiếu. Cả hai đều là lỗi
        vĩnh viễn, retry mạng không thể chữa được.
        """
        ma = str(erp_ma_don or "").strip()
        if not ma:
            raise TuChoiERP("Thiếu mã Sales Order ERPNext")
        try:
            res = await self._client.get(
                f"/api/resource/Sales%20Order/{quote(ma, safe='')}",
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise LoiERP(f"Không gọi được ERPNext: {exc}") from exc
        if res.status_code == 404:
            raise TuChoiERP(f"ERPNext không có Sales Order {ma}")
        if res.status_code in (408, 429) or res.status_code >= 500:
            raise LoiERP(f"ERPNext trả {res.status_code} khi đọc vận đơn")
        if res.status_code >= 400:
            raise TuChoiERP(_thong_diep_loi(res))
        # Frappe có thể lược các custom field đang NULL khỏi document JSON.
        # Vì vậy "không có key" ở GET chỉ có nghĩa là đang rỗng; khả năng ghi
        # thật sự được xác minh ở phản hồi PUT ngay sau đó.
        return _doc_json_dict(res, "đọc vận đơn")

    async def dong_bo_van_don(
        self,
        *,
        erp_ma_don: str,
        ma_van_don: str,
        don_vi: str,
        trang_thai: str,
        dong_bo_luc: _datetime,
        tham_chieu: str,
    ) -> bool:
        """Ghi vận đơn idempotent; True khi có PUT, False khi ERP đã khớp."""
        ma = str(erp_ma_don or "").strip()
        if not ma:
            raise TuChoiERP("Thiếu mã Sales Order ERPNext")
        luc = dong_bo_luc.astimezone(_timezone.utc).replace(tzinfo=None).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        payload = {
            "custom_shipping_tracking_number": ma_van_don,
            "custom_shipping_carrier": don_vi.upper(),
            "custom_shipping_status": trang_thai,
            "custom_shipping_synced_at": luc,
            "custom_shipping_reference": tham_chieu,
        }
        doc = await self.doc_van_don(ma)
        if int(doc.get("docstatus") or 0) == 2 or str(doc.get("status") or "").strip().lower() == "cancelled":
            from agent.erp.hop_dong import DonERPDaHuy

            raise DonERPDaHuy(
                f"Sales Order {ma} trên ERPNext đã bị huỷ (docstatus=2), bỏ qua đồng bộ vận đơn."
            )
        if all(_khop_truong_van_don(k, doc.get(k), v) for k, v in payload.items()):
            return False
        try:
            res = await self._client.put(
                f"/api/resource/Sales%20Order/{quote(ma, safe='')}",
                json=payload,
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            # Có thể ERP đã ghi nhưng phản hồi bị mất. Không PUT mù ở đây;
            # lượt retry sẽ GET trước và nhận ra dữ liệu đã khớp.
            raise LoiERP(f"Không nhận được phản hồi ERPNext: {exc}") from exc
        if res.status_code in (408, 429) or res.status_code >= 500:
            raise LoiERP(f"ERPNext trả {res.status_code} khi ghi vận đơn")
        if res.status_code >= 400:
            raise TuChoiERP(_thong_diep_loi(res))
        written = _doc_json_dict(res, "ghi vận đơn")
        if any(meta in written for meta in _DOC_META_KEYS):
            # Frappe bỏ qua âm thầm trường chưa tồn tại hoặc bị chặn ghi và vẫn
            # trả 200 OK. Vì payload luôn mang giá trị khác rỗng, trường nào
            # không hiện đúng trong tài liệu sau PUT là lỗi schema/quyền.
            thieu = [
                k for k, v in payload.items()
                if not _khop_truong_van_don(k, written.get(k), v)
            ]
            if thieu:
                raise TuChoiERP(
                    "ERPNext không lưu được trường vận đơn "
                    f"({', '.join(thieu)}) — kiểm tra Custom Field / "
                    "allow_on_submit / quyền ghi"
                )
        return True

    async def tao_don(
        self, khoa: str, khach_id: str, dong: list[DongDon], ghi_chu: str = ""
    ) -> KetQuaDon:
        if not dong:
            raise ValueError("Đơn không có dòng hàng nào")
        try:
            kq = await self._tao("Sales Order", {
                "customer": khach_id,
                # `po_no` mang khoá idempotency. Nó cũng là thứ `tim_don`
                # tra, nên hai bên phải dùng ĐÚNG một trường.
                "po_no": khoa,
                "set_warehouse": self._ma_kho,
                "selling_price_list": self._pricelist,
                # BẮT BUỘC với Sales Order — thiếu nó ERPNext từ chối MỌI
                # đơn ("Please enter Delivery Date"). Đo được 15.09.2026.
                #
                # Cộng thêm ngày chứ không đặt đúng hôm nay: đặt hôm nay là
                # hứa giao trong ngày với cả đơn nhận lúc 23h, và ERPNext
                # dùng ngày này để tính đơn trễ — mọi đơn sẽ đỏ trong báo
                # cáo của cửa hàng ngay từ hôm sau.
                "delivery_date": (
                    _date.today() + _timedelta(days=self._ngay_giao_sau)
                ).isoformat(),
                "items": [
                    {"item_code": d.ma, "qty": d.so_luong, "rate": d.don_gia}
                    for d in dong
                ],
                "remarks": ghi_chu,
            })
        except TuChoiERP as exc:
            return KetQuaDon(thanh_cong=False, ly_do=str(exc))

        ten_don = str(kq.get("name") or "")
        # ERPNext CHỈ giữ chỗ hàng khi Sales Order được submit. Đơn tạo qua
        # API luôn là Draft, và Frappe BỎ QUA `docstatus` gửi kèm lúc tạo —
        # bản đầu đặt nó trong payload, đơn vẫn Draft, `reserved_qty` vẫn 0,
        # mà kết cục trả về là "xong". Submit phải là lời gọi RIÊNG.
        #
        # Mặc định tắt vì submit là chứng từ chính thức: vào sổ, không sửa
        # được nữa, chỉ huỷ được. Cùng khuôn ERP_GHI_DON.
        if self._submit_don and ten_don:
            try:
                await self._submit("Sales Order", ten_don)
            except TuChoiERP as exc:
                # Đơn ĐÃ nằm trong ERP ở dạng nháp — nói rõ chứ đừng báo
                # hỏng hẳn, nếu không người vận hành sẽ tạo lại và thành hai.
                return KetQuaDon(
                    thanh_cong=True, erp_ma_don=ten_don,
                    ly_do=f"đơn đã tạo nhưng CHƯA submit ({exc}) — kho chưa giữ chỗ",
                )
        return KetQuaDon(thanh_cong=True, erp_ma_don=ten_don)

    async def _submit(self, doctype: str, ten: str) -> None:
        """Chuyển một chứng từ từ Draft sang chính thức.

        Lỗi mạng và 5xx là KHÔNG BIẾT (LoiERP → thử lại; `tim_don` sẽ submit
        nốt bản nháp). Bản trước để `httpx` ném thẳng ra — tầng trên gặp một
        lỗi lạ thay vì một kết cục có nghĩa.
        """
        try:
            res = await self._client.put(
                f"{self._goc}/api/resource/{doctype}/{ten}",
                json={"docstatus": 1}, headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise LoiERP(f"Mất kết nối khi submit {doctype} {ten}: {exc}") from exc
        if res.status_code >= 500:
            raise LoiERP(f"ERPNext {res.status_code} khi submit {doctype} {ten}")
        if res.status_code >= 400:
            raise TuChoiERP(_thong_diep_loi(res))

    async def doc_trang_thai_xuat_kho_dn(
        self, erp_ma_don: str
    ) -> dict[str, Any] | None:
        """Đọc bằng chứng xuất kho từ `Delivery Note` đã submit (`docstatus=1`, `is_return=0`).

        Chỉ phản ánh trục giữ hàng / xuất kho (`trang_thai_giu_hang = da_xuat_kho`),
        tách biệt hoàn toàn với trục vận chuyển của hãng giao vận (`TB-M02`, `BR-VC-11`).
        """
        ma_so = str(erp_ma_don or "").strip()
        if not ma_so:
            return None
        rows = await self._lay(
            "Delivery Note",
            [
                ["Delivery Note Item", "against_sales_order", "=", ma_so],
                ["docstatus", "=", 1],
                ["is_return", "=", 0],
            ],
            ["name", "status"],
        )
        if not rows:
            return None
        dn = rows[0]
        return {
            "da_xuat_kho": True,
            "delivery_note": str(dn.get("name") or ""),
            "erp_dn_status": str(dn.get("status") or ""),
            "trang_thai_giu_hang": "da_xuat_kho",
        }

    async def trang_thai_giao(self, erp_ma_don: str) -> str | None:
        """Trả `None` trên ERPNext để Delivery Note không bao giờ ghi đè trạng thái giao vận (`TB-M02`, `BR-VC-11`).

        Trên ERPNext, `Delivery Note` là chứng từ xuất kho bàn giao (`TK-09`), không phải
        trạng thái vận trình của GHN/GHTK (`status = "To Bill"` xuất hiện ngay lúc hàng vừa
        rời kho). Nguồn sự thật duy nhất của trục giao nhận là sự kiện hãng vận chuyển.
        """
        _ = erp_ma_don
        return None

    async def an_danh_khach(self, sdt: str) -> int:
        """Xoá thông tin nhận dạng khỏi Customer, GIỮ bản ghi.

        ERPNext không cho xoá `Customer` đã có Sales Order — và cũng không
        nên: chứng từ kế toán phải còn. Ẩn danh giữ chứng từ mà không giữ
        người.

        `customer_name` là trường bắt buộc nên không để rỗng được; ghi một
        nhãn nói rõ vì sao nó trống nghĩa hơn là một chuỗi vô nghĩa.
        """
        co = await self._lay("Customer", [["mobile_no", "=", sdt]], ["name"])
        for kh in co:
            try:
                res = await self._client.put(
                    f"/api/resource/Customer/{kh['name']}",
                    json={"customer_name": AN_DANH, "mobile_no": "",
                          "email_id": "", "primary_address": ""},
                    headers={**self._headers,
                             "content-type": "application/json"},
                )
            except httpx.HTTPError as exc:
                raise LoiERP(f"Không ẩn danh được khách bên ERPNext: {exc}") from exc
            if res.status_code not in (200, 201):
                raise LoiERP(_thong_diep_loi(res))
        return len(co)

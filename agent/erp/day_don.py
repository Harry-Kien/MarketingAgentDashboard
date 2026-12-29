"""
Đẩy một đơn đã chốt sang ERP.

CÔNG TẮC MẶC ĐỊNH TẮT
---------------------
`ERP_GHI_DON=false` là mặc định CÓ CHỦ Ý, theo đúng khuôn `shipping_provider`
đã đặt ra trong repo này: bật lên là hành động có hậu quả không rút lại được,
nên nó phải là một quyết định rõ ràng của người vận hành, không phải hệ quả
của việc cập nhật mã.

Tắt thì đơn vẫn lưu Postgres như trước. Không có gì hỏng, chỉ là ERP không
biết — đúng trạng thái hệ thống đã sống suốt thời gian qua.

BỐN LƯỚI CHỐNG ĐƠN TRÙNG
------------------------
Bốn, không phải một, vì hậu quả là khách bị tính tiền hai lần:

  1. `tim_don(khoa)` — tra trước khi tạo. Chặn trường hợp ERP đã nhận nhưng
     mạng đứt trước khi ta thấy phản hồi.
  2. Khoá idempotency gửi kèm (`po_no` / `client_order_ref`) — để lưới 1 có
     cái mà tra.
  3. `orders.erp_ma_don` đã có giá trị thì không đẩy nữa.
  4. UNIQUE index trên `orders.erp_ma_don` — lưới cuối, ở tầng CSDL. Ba lưới
     trên đều là mã, và mã thì trượt được.

BA KẾT CỤC CỦA MỘT LẦN ĐẨY, KHÔNG PHẢI HAI
------------------------------------------
  xong      ERP nhận → `da_chot` + `erp_ma_don`. Báo khách đã chốt.
  tu_choi   ERP hiểu và không đồng ý → `da_huy`. Đây là CÂU TRẢ LỜI, thử lại
            bao nhiêu lần cũng thế. Báo khách và chuyển người.
  cho_lai   Mất mạng, 5xx, timeout → `cho_dong_bo`. Ta KHÔNG BIẾT ERP đã ghi
            hay chưa. Nói với khách "đã ghi nhận", TUYỆT ĐỐI không nói "đã
            chốt xong".

Gộp `tu_choi` với `cho_lai` là hoặc thử lại vô ích một đơn sẽ luôn bị từ
chối, hoặc bỏ mất một đơn chỉ vì mạng chớp.

Cột «→ trạng thái đơn» ở trên là của chế độ ERP-LÀ-SỔ-CÁI (`ERP_LOAI=odoo`,
và `erpnext` luồng cũ): ERP không nhận thì đơn không được coi là có.

KẾT CỤC THỨ TƯ — CHỈ Ở ADAPTER
------------------------------
  xep_hang  `ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`: kho của hệ thống là
            chính, đơn ĐÃ chốt ở đây. `day_don_da_luu` không gọi ERPNext mà
            chỉ ghi `orders.erp_day_trang_thai='cho_day'`; bộ đẩy nền
            (`agent/erp/bo_day_don.py`) mới gọi. Báo khách đã chốt.

Ở adapter ba kết cục trên vẫn là ba kết cục của MỘT LẦN ĐẨY, nhưng chúng chỉ
đổi cột hàng chờ (`cho_day` / `da_day` / `khong_nhan`) — KHÔNG BAO GIỜ đổi
`trang_thai`, không huỷ đơn, không trả hàng. ERPNext ốm hay khó tính không
được quyền huỷ đơn của một cửa hàng đang bán bằng kho của mình.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from agent.config import settings
from agent.erp.hop_dong import DongDon, LoiERP, NguonGhiERP, TuChoiERP


@dataclass(frozen=True)
class KetQuaDay:
    """Kết cục của một lần đẩy. `ket_cuc` quyết định ta nói gì với khách."""

    ket_cuc: str            # "tat" | "xong" | "tu_choi" | "cho_lai" | "xep_hang"
    erp_ma_don: str = ""
    ly_do: str = ""

    @property
    def duoc_noi_da_chot(self) -> bool:
        """Chỉ được nói 'đã chốt' khi ERP đã xác nhận, hoặc khi tính năng tắt.

        Đây là ranh giới quan trọng nhất của cả module. `cho_lai` nghĩa là ta
        không biết ERP có đơn hay không — nói 'đã chốt' lúc đó là hứa một
        thứ có thể không tồn tại.

        `xep_hang` (adapter) cũng được nói: đơn đã chốt ở kho của hệ thống,
        thứ quyết định có hàng cho khách hay không. ERPNext ở đó chỉ là bản
        sao hạ nguồn — nó chưa nhận thì lời hứa với khách vẫn đứng.
        """
        return self.ket_cuc in ("xong", "tat", "xep_hang")


def items_cua_don(items: Any) -> list[dict]:
    """
    `orders.items` như nó nằm trong CSDL → danh sách dòng hàng.

    Kết nối của ứng dụng giải mã JSONB sẵn, nhưng script và công cụ đọc thẳng
    thì nhận chuỗi. Dòng không phải dict bị bỏ: thà đẩy thiếu rồi ERP từ chối
    có lý do, còn hơn ném `AttributeError` giữa vòng nền.
    """
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except ValueError:
            return []
    return [it for it in (items or []) if isinstance(it, dict)]


def _dong_tu_items(items: list[dict]) -> list[DongDon]:
    return [
        DongDon(
            ma=str(it["ma"]),
            so_luong=int(it.get("so_luong") or 1),
            don_gia=int(it.get("don_gia") or 0),
        )
        for it in items
    ]


async def day_don(
    ma_don: str,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    items: list[dict],
    ghi_chu: str = "",
    nguon: NguonGhiERP | None = None,
    *,
    _da_dong_bo: bool = False,
) -> KetQuaDay:
    """Đẩy một đơn sang ERP. Không bao giờ ném — luôn trả một kết cục.

    Ném ra ngoài là để một lỗi ERP làm hỏng luồng chốt đơn vốn đã chạy đúng.
    Đơn đã nằm trong Postgres rồi; việc còn lại chỉ là ERP có biết hay không.
    """
    from agent.commerce import kho as _kho

    if _kho.la_che_do_single_sor_erpnext():
        return KetQuaDay(
            ket_cuc="tu_choi",
            ly_do=(
                "Chế độ Single SoR ERPNext B1-Lean chỉ xác nhận đơn qua "
                "commerce_commands & confirm_sales_order_atomic, không đẩy qua day_don legacy."
            ),
        )

    if not settings.erp_ghi_don:
        return KetQuaDay(ket_cuc="tat")

    if nguon is None:
        from agent import cau_hinh_dong
        from agent.erp import nha_may

        # Bản «ghi»: ở adapter cấu hình ERPNext phải được đồng bộ dù nguồn đọc
        # là tệp; ngoài adapter chúng gọi lại đúng hai hàm cũ.
        try:
            if not _da_dong_bo:
                await nha_may.dong_bo_ghi_neu_can()
            else:
                nha_may.kiem_loi_ghi_neu_can()
        except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
            return KetQuaDay(ket_cuc="cho_lai", ly_do=str(exc))

        # NGUỒN GHI, không phải nguồn đọc: ở adapter nguồn đọc là tệp, đẩy
        # qua nó là «đẩy xong» vào hư không.
        nguon = nha_may.tao_nguon_ghi()  # type: ignore[assignment]

    if not isinstance(nguon, NguonGhiERP):
        # Cấu hình mâu thuẫn: bật ghi đơn nhưng nguồn đang là `tep`. Nói ra
        # chứ đừng im lặng coi như đã đẩy.
        return KetQuaDay(
            ket_cuc="tu_choi",
            ly_do=f"ERP_GHI_DON đang bật nhưng nguồn {getattr(nguon, 'ten', '?')!r} "
                  "không ghi được. Đặt ERP_LOAI=erpnext hoặc odoo; hoặc giữ "
                  "ERP_LOAI=tep và đặt ERP_DICH_DAY_DON=erpnext để kho của hệ "
                  "thống là chính, ERPNext chỉ nhận đơn.",
        )

    try:
        # Lưới 1: ERP đã có đơn này chưa. Chặn trường hợp lần trước ERP đã
        # nhận nhưng ta mất phản hồi.
        da_co = await nguon.tim_don(ma_don)
        if da_co:
            await _ghi_nhat_ky("erp.don_da_ton_tai", ma_don=ma_don,
                               erp_ma_don=da_co)
            return KetQuaDay(ket_cuc="xong", erp_ma_don=da_co)

        khach_id = await nguon.bao_dam_khach(khach_ten, khach_sdt, khach_dia_chi)
        if not khach_id:
            return KetQuaDay(
                ket_cuc="cho_lai",
                ly_do="ERP không trả về mã khách hàng",
            )

        kq = await nguon.tao_don(ma_don, khach_id, _dong_tu_items(items),
                                 ghi_chu)
    except TuChoiERP as exc:
        await _ghi_nhat_ky("erp.don_bi_tu_choi", ma_don=ma_don, ly_do=str(exc))
        return KetQuaDay(ket_cuc="tu_choi", ly_do=str(exc))
    except LoiERP as exc:
        # KHÔNG BIẾT ERP đã ghi hay chưa. Thử lại, và lưới 1 sẽ chặn đơn thứ
        # hai ở lần sau.
        await _ghi_nhat_ky("erp.don_cho_dong_bo", ma_don=ma_don, ly_do=str(exc))
        return KetQuaDay(ket_cuc="cho_lai", ly_do=str(exc))
    except Exception as exc:  # noqa: BLE001
        # Lỗi ngoài dự kiến cũng là KHÔNG BIẾT. Không được im.
        await _ghi_nhat_ky("erp.don_loi_la", ma_don=ma_don,
                           loi=type(exc).__name__)
        return KetQuaDay(ket_cuc="cho_lai", ly_do=f"{type(exc).__name__}: {exc}")

    if not kq.thanh_cong:
        await _ghi_nhat_ky("erp.don_bi_tu_choi", ma_don=ma_don, ly_do=kq.ly_do)
        return KetQuaDay(ket_cuc="tu_choi", ly_do=kq.ly_do)

    if kq.ly_do:
        # ERP CÓ đơn nhưng kèm lời cảnh báo (ERPNext: tạo được mà chưa
        # submit — kho bên ERP chưa giữ chỗ). Bản trước bỏ `ly_do` ở đây:
        # kết cục "xong" sạch sẽ, không ai biết đơn đang là bản nháp.
        await _ghi_nhat_ky("erp.don_chua_submit", ma_don=ma_don,
                           erp_ma_don=kq.erp_ma_don, ly_do=kq.ly_do)
    await _ghi_nhat_ky("erp.don_da_day", ma_don=ma_don,
                       erp_ma_don=kq.erp_ma_don)
    return KetQuaDay(ket_cuc="xong", erp_ma_don=kq.erp_ma_don, ly_do=kq.ly_do)


async def day_don_da_luu(
    id_don,
    ma_don: str,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    items: list[dict],
    ghi_chu: str = "",
) -> KetQuaDay:
    """
    Đẩy một đơn ĐÃ LƯU, ĐÃ GIỮ HÀNG, trạng thái `da_chot` sang ERP — rồi ghi
    kết cục vào `orders`. Một hàm cho cả hai lối vào: đơn agent tự chốt
    (`tools._tao_don_hang`) và đơn người duyệt trên dashboard.

    VÌ SAO GỘP
    ----------
    Trước 29.10.2026 chỉ lối agent đẩy. Nút Duyệt chỉ đổi trạng thái, và
    vòng nền chỉ thử lại đơn `cho_dong_bo` — nên mọi đơn từ 1 triệu trở lên
    (đúng loại đơn đáng tiền nhất) KHÔNG BAO GIỜ vào ERP, không lỗi, không
    nhật ký. Hai lối viết riêng là hai bản của cùng ba kết cục, sớm muộn
    lệch nhau.

    Ba kết cục, đúng như lối agent:
      tu_choi  trả hàng về kho, đơn `da_huy`, ghi lý do
      cho_lai  đơn `cho_dong_bo` để vòng nền thử lại (lưới 1 chặn đơn đôi)
      xong     ghi `erp_ma_don`

    Ở ADAPTER hàm này KHÔNG gọi ERPNext: nó xếp đơn vào hàng chờ đẩy và trả
    `xep_hang` ngay (xem đầu tệp). Người đang chờ nút Duyệt hay khách đang
    chờ câu «đã chốt» không phải chờ một hệ thống hạ nguồn.
    """
    from agent import db
    from agent.commerce import kho
    from agent.erp import nha_may

    if kho.la_che_do_single_sor_erpnext():
        return KetQuaDay(
            ket_cuc="tu_choi",
            ly_do=(
                "Chế độ Single SoR ERPNext B1-Lean chỉ đồng bộ đơn qua "
                "commerce_commands & confirm_sales_order_atomic, không đẩy qua day_don_da_luu legacy."
            ),
        )

    if nha_may.la_adapter_erpnext():
        return await _xep_hang_cho_adapter(id_don, ma_don)

    # D-07: Đơn thuộc giao thức B1-Lean chỉ đồng bộ qua `commerce_commands`,
    # tuyệt đối không cho luồng legacy đẩy trùng hoặc đụng vào bảng `ton_kho` nội bộ.
    che_do = await db.fetchrow(
        "SELECT che_do_giao_dich FROM orders WHERE id = $1",
        id_don,
    )
    if che_do is not None and str(che_do.get("che_do_giao_dich") or "legacy") == "b1_lean":
        return KetQuaDay(
            ket_cuc="tu_choi",
            ly_do="Đơn B1-Lean chỉ đồng bộ qua dịch vụ commerce_commands, không đẩy qua luồng legacy.",
        )

    kq = await day_don(
        ma_don=ma_don, khach_ten=khach_ten, khach_sdt=khach_sdt,
        khach_dia_chi=khach_dia_chi, items=items, ghi_chu=ghi_chu,
    )
    # Mọi UPDATE dưới đây đều kèm điều kiện trạng thái: lời gọi ERP mất vài
    # giây, và người có thể bấm Huỷ đúng lúc ấy. UPDATE theo id trơn là đơn
    # vừa huỷ (hàng đã trả kho) SỐNG LẠI thành `cho_dong_bo` — vòng nền đẩy
    # nó sang ERP, kho bên này không trừ lại (rà soát 11.2026).
    if kq.ket_cuc == "tu_choi":
        # ERP hiểu và không đồng ý. Trả hàng, huỷ đơn — thà không có đơn
        # còn hơn có đơn mà kho không bao giờ xuất.
        await kho.tra_hang(ma_don, ly_do="erp_tu_choi")
        await db.execute(
            "UPDATE orders SET trang_thai='da_huy', erp_loi=$2, updated_at=now() "
            "WHERE id = $1 AND trang_thai = 'da_chot'", id_don, kq.ly_do,
        )
    elif kq.ket_cuc == "cho_lai":
        # KHÔNG BIẾT ERP đã ghi hay chưa. Giữ hàng, giữ đơn, để vòng nền thử.
        await db.execute(
            "UPDATE orders SET trang_thai='cho_dong_bo', erp_loi=$2, "
            "erp_so_lan_thu = erp_so_lan_thu + 1, updated_at=now() "
            "WHERE id = $1 AND trang_thai = 'da_chot'",
            id_don, kq.ly_do,
        )
    elif kq.erp_ma_don:
        # Mã ERP là SỰ THẬT (đơn đã có bên ERP), nên ghi kể cả khi đơn vừa bị
        # huỷ — người huỷ tay bên ERP cần biết mã nào.
        dong = await db.fetchrow(
            "UPDATE orders SET erp_ma_don=$2, erp_dong_bo_luc=now(), erp_loi=$3 "
            "WHERE id = $1 RETURNING trang_thai, conversation_id",
            id_don, kq.erp_ma_don, kq.ly_do or None,
        )
        if dong is not None and dong["trang_thai"] == "da_huy":
            await bao_don_huy_con_song_ben_erp(
                ma_don, kq.erp_ma_don, dong.get("conversation_id"))
        elif kq.ly_do:
            await bao_don_chua_submit(
                ma_don, kq.erp_ma_don, kq.ly_do,
                dong.get("conversation_id") if dong else None)
    return kq


async def _xep_hang_cho_adapter(id_don, ma_don: str) -> KetQuaDay:
    """Adapter: ghi đơn vào hàng chờ đẩy. Không gọi mạng, không đổi `trang_thai`."""
    from agent.erp import hang_cho_day

    if not settings.erp_ghi_don:
        # Công tắc là nút TẠM DỪNG của adapter: đơn chốt trong lúc tạm dừng
        # KHÔNG tự vào hàng chờ khi bật lại (bật lại mà hệ thống tự tạo một
        # loạt Sales Order cũ là điều người bấm không hề yêu cầu).
        return KetQuaDay(ket_cuc="tat")
    hien, vua_xep = await hang_cho_day.xep_hang(id_don)
    if hien == "cho_day":
        if vua_xep:
            await _ghi_nhat_ky("erp.don_xep_hang_day", ma_don=ma_don)
        return KetQuaDay(ket_cuc="xep_hang")
    if hien == "da_day":
        dong = await hang_cho_day.doc(id_don)
        return KetQuaDay(ket_cuc="xong", erp_ma_don=str((dong or {}).get("erp_ma_don") or ""))
    # Đơn chưa chốt, đơn Phòng thử, đơn B1-Lean, đơn ERPNext đã từ chối…:
    # không thuộc hàng chờ. `tat` = «không đẩy, và không sao» — lối gọi nào
    # cũng đã hiểu kết cục này là đơn giữ nguyên.
    return KetQuaDay(ket_cuc="tat", ly_do="đơn không thuộc diện đẩy sang ERPNext")


async def bao_don_huy_con_song_ben_erp(ma_don: str, erp_ma_don: str,
                                       conversation_id=None) -> None:
    """
    ERP nhận đơn đúng lúc người huỷ đơn bên này: đơn đã huỷ, hàng đã trả kho,
    còn bên ERP là một Sales Order sống — kho ERP sẽ xuất hàng cho nó.

    Không tự huỷ bên ERP (huỷ chứng từ là việc có hậu quả kế toán); sinh
    VIỆC cho người, vì một dòng nhật ký là thứ không ai đọc.
    """
    from agent.operations import cong_viec

    await _ghi_nhat_ky("erp.don_huy_nhung_erp_da_nhan", ma_don=ma_don,
                       erp_ma_don=erp_ma_don)
    await cong_viec.tao_tu_don_hang(
        ma_don,
        tieu_de=f"Huỷ tay đơn ERP {erp_ma_don} (đơn {ma_don} đã huỷ)",
        mo_ta=(f"Đơn {ma_don} bị huỷ trong lúc hệ thống đang đẩy sang ERP, và "
               f"ERP đã nhận thành {erp_ma_don}. Bên này hàng đã trả về kho; bên "
               "ERP đơn vẫn sống. Vào ERP huỷ đơn này, kẻo kho ERP xuất hàng."),
        khoa=f"don_hang:erp_huy_tay:{erp_ma_don}",
        conversation_id=conversation_id,
    )


async def bao_don_chua_submit(ma_don: str, erp_ma_don: str, ly_do: str,
                              conversation_id=None) -> None:
    """Đơn nằm bên ERP ở dạng NHÁP: kho ERP chưa giữ chỗ. Người phải submit tay."""
    from agent.operations import cong_viec

    await cong_viec.tao_tu_don_hang(
        ma_don,
        tieu_de=f"Submit tay đơn ERP {erp_ma_don}",
        mo_ta=(f"Đơn {ma_don} đã vào ERP thành {erp_ma_don} nhưng CHƯA submit "
               f"({ly_do[:300]}). Kho ERP chưa giữ chỗ hàng. Mở đơn trong ERP, "
               "sửa chỗ ERP báo rồi bấm Submit."),
        khoa=f"don_hang:erp_chua_submit:{erp_ma_don}",
        conversation_id=conversation_id, uu_tien="thuong",
    )


async def _ghi_nhat_ky(loai: str, **chi_tiet) -> None:
    """Mọi kết cục đều để lại dấu vết.

    Không có nhật ký thì đơn kẹt `cho_dong_bo` chỉ lộ ra khi khách gọi hỏi
    hàng đâu.
    """
    try:
        from agent import db

        await db.log_event(loai, **chi_tiet)
    except Exception:  # noqa: BLE001
        pass

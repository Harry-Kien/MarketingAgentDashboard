"""
Nghiệp vụ SAU khi trạng thái vận chuyển của đơn đổi: xuất kho bàn giao, COD,
việc cho người và tin báo khách.

Ba đường cùng dẫn tới đây — webhook của hãng, tra cứu chủ động, đối soát — nên
phần này nằm ở một mô-đun DƯỚI cả `service` lẫn `doi_soat`: `doi_soat` gọi được
mà không nhập ngược `service` (`service` đã nhập `doi_soat`; nhập ngược là
vòng phụ thuộc trong chính gói vận chuyển).

Bàn giao xuất kho vẫn phải gọi sang `agent.commerce.service` — cạnh ấy còn
tạo vòng giữa hai gói (thương mại cũng gọi vận chuyển khi huỷ đơn) và chưa
gỡ được từ phía này.

Chỉ áp cho ĐƠN THƯƠNG MẠI (`che_do_giao_dich = 'b1_lean'`). Đơn luồng cũ giữ
nguyên cách xử lý trong `service.xu_ly_webhook_van_chuyen`.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent import db
from agent.operations import cong_viec
from agent.shipping.hau_ky import _bao_khach, _noi_dung_thong_bao_van_chuyen
from agent.shipping.models import InternalShippingStatus, TRANG_THAI_DA_LAY_HANG
from agent.shipping.nha_cung_cap import NHAN_HANG_VAN_CHUYEN
from agent.shipping.thu_ho import _xu_ly_cod_sau_giao_thanh_cong


async def _kich_hoat_ban_giao_neu_can(
    don: Mapping[str, Any],
    *,
    carrier_code: str,
    ma_van_don: str,
    erp_adapter: Any = None,
    actor: str = "shipping_webhook",
) -> dict[str, Any]:
    """Kích hoạt xuất kho bàn giao đúng 1 lần qua `ban_giao_xuat_kho` -> `deliver_order_atomic` (bên ngoài PG TX)."""
    if str(don.get("che_do_giao_dich") or "legacy") != "b1_lean":
        return {"triggered": False, "reason": "not_commercial_order"}
    if don.get("erp_delivery_note") or str(don.get("trang_thai_giu_hang") or "") == "da_xuat_kho":
        return {
            "triggered": False,
            "already_handed_off": True,
            "erp_delivery_note": don.get("erp_delivery_note"),
        }
    if str(don.get("trang_thai_giu_hang") or "") == "cho_xuat_kho_ban_giao":
        return {
            "triggered": False,
            "handoff_pending": True,
            "trang_thai_dong_bo": don.get("trang_thai_dong_bo"),
        }
    if (
        str(don.get("trang_thai_thuong_mai") or "") != "da_xac_nhan"
        or str(don.get("trang_thai_giu_hang") or "") != "da_giu_du"
        or not str(don.get("erp_ma_don") or "").strip()
        or int(don.get("erp_order_revision") or 0) < 1
    ):
        return {
            "triggered": False,
            "reason": f"order_not_eligible:{don.get('trang_thai_thuong_mai')}:{don.get('trang_thai_giu_hang')}",
        }

    from agent.commerce.service import (
        LoiNghiepVuThuongMai,
        ban_giao_xuat_kho,
        lay_nguon_erpnext_v2,
    )

    try:
        erp_v2 = await lay_nguon_erpnext_v2(erp_adapter)
    except LoiNghiepVuThuongMai as exc:
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            ma_loi=exc.ma_loi,
            loi=exc.thong_diep[:300],
        )
        return {"triggered": False, "ok": False, "ma_loi": exc.ma_loi, "loi": exc.thong_diep}
    if not hasattr(erp_v2, "deliver_order_atomic"):
        return {"triggered": False, "ok": False, "ma_loi": "ERP_DELIVER_RPC_UNSUPPORTED"}

    exp_rev = int(don["erp_order_revision"])
    try:
        kq = await ban_giao_xuat_kho(
            order_id=don["id"],
            expected_revision=exp_rev,
            bang_chung_ban_giao={
                "handoff_source": "carrier_webhook_picked",
                "handoff_ref": f"{carrier_code}:{ma_van_don}",
            },
            idempotency_key=f"cmd:deliver:{don['id']}:r{exp_rev}",
            send_notification=False,
            caller_type="system",
            adapter=erp_v2,
        )
    except LoiNghiepVuThuongMai as exc:
        if exc.ma_loi in ("ALREADY_HANDED_OFF", "CONCURRENT_ORDER_COMMAND_IN_FLIGHT"):
            return {
                "triggered": False,
                "already_handed_off": exc.ma_loi == "ALREADY_HANDED_OFF",
                "in_flight": exc.ma_loi == "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
                "ma_loi": exc.ma_loi,
            }
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            ma_loi=exc.ma_loi,
            loi=exc.thong_diep[:300],
        )
        await cong_viec.tao_tu_don_hang(
            str(don["ma_don"]),
            tieu_de=f"Kiểm tra xuất kho bàn giao đơn {don['ma_don']} ({exc.ma_loi})",
            mo_ta=(
                f"Hãng {carrier_code.upper()} đã xác nhận lấy vận đơn {ma_van_don}, "
                f"nhưng bước xuất kho trên ERPNext chưa hoàn tất ({exc.ma_loi}: {exc.thong_diep}). "
                "Kiểm tra chứng từ / Stock Hold và hoàn tất xuất kho bàn giao."
            )[:1000],
            khoa=f"don_hang:xuat_kho_van_chuyen:{don['ma_don']}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
        return {"triggered": True, "ok": False, "ma_loi": exc.ma_loi, "loi": exc.thong_diep, "chi_tiet": exc.chi_tiet}

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            khong_ro_ket_qua=True,
            command_id=kq.get("command_id"),
        )
        return {
            "triggered": True,
            "ok": False,
            "khong_ro_ket_qua": True,
            "trang_thai_giao_dich": "chua_ro_ket_qua",
            "command_id": kq.get("command_id"),
        }

    await db.log_event(
        "shipping.webhook_handoff_triggered",
        ref_id=don["id"],
        actor=actor,
        ma_don=str(don["ma_don"]),
        ma_van_don=ma_van_don,
        erp_delivery_note=kq.get("erp_delivery_note"),
        idempotent_replay=bool(kq.get("idempotent_replay")),
    )
    return {
        "triggered": True,
        "ok": True,
        "idempotent_replay": bool(kq.get("idempotent_replay")),
        "erp_delivery_note": kq.get("erp_delivery_note"),
    }


async def _khi_hang_hoan(
    don: Mapping[str, Any],
    st_noi_bo: InternalShippingStatus,
    *,
    carrier_code: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
) -> None:
    """Hàng đang hoàn hoặc đã hoàn về: ghi nhận và sinh việc, KHÔNG tự nhập kho hay hoàn tiền."""
    ma_don = str(don["ma_don"])
    oid = don["id"]
    if st_noi_bo == InternalShippingStatus.RETURNING:
        await db.log_event(
            "shipping.returning",
            ref_id=oid,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            carrier=carrier_code,
            st_goc=trang_thai_goc,
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Theo dõi đơn đang hoàn về kho {ma_don}",
            mo_ta=(
                f"Hãng {carrier_code.upper()} báo vận đơn {ma_van_don} đang trên đường hoàn về kho "
                f"(mã {trang_thai_goc or 'returning'}). Chưa tác động tồn kho hoặc hoàn tiền."
            )[:1000],
            khoa=f"don_hang:dang_hoan:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="thuong",
        )
        return

    # Đã hoàn về kho: mỹ phẩm phải được kiểm số lượng và seal trước khi nhập
    # lại, nên hệ thống không tự cộng tồn hay hoàn tiền (thuộc CM-06).
    await db.log_event(
        "shipping.returned_cho_kiem_hang",
        ref_id=oid,
        ma_don=ma_don,
        ma_van_don=ma_van_don,
        carrier=carrier_code,
    )
    nhac_erp = f" Chứng từ ERPNext: {don['erp_ma_don']}." if don.get("erp_ma_don") else ""
    await cong_viec.tao_tu_don_hang(
        ma_don,
        tieu_de=f"Kiểm tra hàng hoàn đơn {ma_don}",
        mo_ta=(
            f"Hãng {carrier_code.upper()} xác nhận đã hoàn vận đơn {ma_van_don} về kho. "
            "Kiểm tra hàng thực tế và xử lý hoàn hàng/hoàn tiền theo quy trình đổi trả — hệ thống "
            f"KHÔNG tự nhập lại tồn kho hay hoàn tiền.{nhac_erp}"
        )[:1000],
        khoa=f"don_hang:kiem_hang_hoan:{ma_don}",
        conversation_id=don.get("conversation_id"),
        uu_tien="cao",
    )


async def _xu_ly_nghiep_vu_sau_cap_nhat_van_chuyen(
    don: Mapping[str, Any],
    st_noi_bo: InternalShippingStatus,
    *,
    carrier_code: str,
    provider_name_hien: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
    mo_ta: str = "",
    payload: Mapping[str, Any] | None = None,
    actor: str = "system",
    erp_adapter: Any = None,
) -> dict[str, Any]:
    """
    Điều phối các nghiệp vụ sau khi cập nhật trạng thái đơn thương mại (dùng chung cho
    webhook, tra cứu chủ động và đối soát): xuất kho bàn giao, COD, công việc sự cố/hoàn/hủy
    và thông báo Outbox VC-30.
    """
    ma_don = str(don["ma_don"])
    oid = don["id"]
    da_huy_don = str(don.get("trang_thai") or "") == "da_huy" or str(don.get("trang_thai_thuong_mai") or "") == "da_huy"
    ket_qua: dict[str, Any] = {"handoff": None, "cod": None, "notification": None}

    # 1. Đã lấy hàng -> xuất kho bàn giao đúng 1 lần trên ERPNext (`ban_giao_xuat_kho`).
    if st_noi_bo in TRANG_THAI_DA_LAY_HANG and not da_huy_don:
        ket_qua["handoff"] = await _kich_hoat_ban_giao_neu_can(
            don,
            carrier_code=carrier_code,
            ma_van_don=ma_van_don,
            erp_adapter=erp_adapter,
            actor=actor,
        )

    # 2. Xử lý từng mốc trạng thái nghiệp vụ.
    if st_noi_bo == InternalShippingStatus.DELIVERED:
        if da_huy_don:
            await db.log_event(
                "shipping.giao_don_da_huy",
                ref_id=oid,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
            )
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Hãng báo ĐÃ GIAO đơn đã huỷ {ma_don}",
                mo_ta=(
                    f"Đơn {ma_don} đã huỷ nhưng {carrier_code.upper()} báo đã giao vận đơn {ma_van_don}. "
                    "Liên hệ khách để thu tiền hoặc thu hồi hàng và đối chiếu chứng từ ERPNext."
                )[:1000],
                khoa=f"don_hang:giao_don_da_huy:{ma_van_don or ma_don}",
                conversation_id=don.get("conversation_id"),
                uu_tien="cao",
            )
            ket_qua["can_nguoi_xem"] = True
            return ket_qua

        await db.execute(
            "UPDATE orders SET trang_thai = 'da_giao', updated_at = now() "
            "WHERE id = $1 AND trang_thai <> 'da_huy'",
            oid,
        )
        ket_qua["cod"] = await _xu_ly_cod_sau_giao_thanh_cong(
            don,
            carrier_code=carrier_code,
            ma_van_don=ma_van_don,
            trang_thai_goc=trang_thai_goc,
            payload=payload,
            actor=actor,
        )

    elif st_noi_bo == InternalShippingStatus.CANCELLED:
        # Hãng báo hủy vận đơn ngoài luồng hủy đơn hàng: KHÔNG tự hủy đơn, KHÔNG giải phóng tồn/voucher.
        if not da_huy_don:
            await db.log_event(
                "shipping.carrier_cancelled_outside_order_cancel",
                ref_id=oid,
                actor=actor,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
                da_lay_hang=bool(don.get("van_don_da_lay_hang")),
            )
            nhac_erp = f" ({don['erp_ma_don']})" if don.get("erp_ma_don") else ""
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Hãng báo hủy vận đơn {ma_van_don} ngoài luồng hủy đơn ({ma_don})",
                mo_ta=(
                    f"Hãng {carrier_code.upper()} báo vận đơn {ma_van_don} của đơn {ma_don}{nhac_erp} đã hủy "
                    f"ngoài luồng hủy đơn hàng (lý do: {mo_ta or 'không ghi'}). Hệ thống CHỈ ghi nhận trạng thái "
                    "vận chuyển, KHÔNG tự hủy đơn, KHÔNG giải phóng tồn giữ hoặc hoàn voucher — nhân viên cần kiểm tra và xử lý."
                )[:1000],
                khoa=f"don_hang:van_don_huy_ngoai_luong:{ma_don}",
                conversation_id=don.get("conversation_id"),
                uu_tien="cao",
            )
            ket_qua["can_nguoi_xem"] = True
        return ket_qua

    elif st_noi_bo == InternalShippingStatus.DELIVERY_FAILED:
        await db.log_event(
            "shipping.delivery_alert",
            ref_id=oid,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            ly_do=mo_ta or "Giao hàng không thành công",
        )
        await cong_viec.tao_tu_van_chuyen(
            ma_don,
            tieu_de=f"Gọi khách hẹn giao lại đơn {ma_don}",
            mo_ta=(
                f"Hãng {carrier_code.upper()} báo giao không thành công (mã {trang_thai_goc or 'failed'}). "
                f"Lý do hãng ghi: {mo_ta or 'không ghi'}. Gọi khách hẹn giao lại trước khi hãng hoàn hàng."
            )[:1000],
            khoa=f"van_chuyen:that_bai:{ma_van_don}:{trang_thai_goc or 'failed'}",
            conversation_id=don.get("conversation_id"),
        )

    elif st_noi_bo in (InternalShippingStatus.RETURNING, InternalShippingStatus.RETURNED):
        await _khi_hang_hoan(
            don, st_noi_bo, carrier_code=carrier_code, ma_van_don=ma_van_don,
            trang_thai_goc=trang_thai_goc,
        )

    # 3. Thông báo khách hàng qua Outbox theo mốc VC-30 (xác định sẵn, chống trùng theo `ma_van_don`).
    mau_vc30 = _noi_dung_thong_bao_van_chuyen(
        st_noi_bo,
        ma_don=ma_don,
        ma_van_don=ma_van_don,
        ten_hang=provider_name_hien or NHAN_HANG_VAN_CHUYEN.get(carrier_code, carrier_code.upper()),
        trang_thai_goc=trang_thai_goc,
        mo_ta=mo_ta,
    )
    if mau_vc30 is not None:
        ket_qua["notification"] = await _bao_khach(don.get("conversation_id"), mau_vc30[0], mau_vc30[1])

    return ket_qua

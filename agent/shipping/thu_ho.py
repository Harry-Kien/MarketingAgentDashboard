"""
Tiền thu hộ (COD): shipper phải thu bao nhiêu, và hãng đã XÁC NHẬN thu bao nhiêu.

Hai con số ấy khác nhau về bản chất. Số "phải thu" do ta tính từ đơn; số "đã
thu" chỉ có khi hãng gửi bằng chứng đối soát. Lấy số phải thu điền vào chỗ đã
thu là đánh dấu đơn đã có tiền khi tiền chưa về — lệch công nợ mà không ai thấy.

Tách khỏi `service` để `sau_cap_nhat` và `doi_soat` gọi được mà không tạo vòng
phụ thuộc (`service` nhập `doi_soat`).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent import db
from agent.operations import cong_viec


def tien_thu_ho(order: dict) -> int:
    """
    Tiền shipper thu hộ (COD).

    - Với đơn `b1_lean`: dùng đúng `cod_yeu_cau_thu_ho_vnd` (hoặc `payable_total_vnd - so_tien_da_thu`),
      tuyệt đối không dùng `tong_tien` cũ vì thiếu phí ship/voucher đơn hàng.
    - Với đơn `legacy`: `max(0, tong_tien - so_tien_da_thu)`.
    """
    if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean":
        if order.get("cod_yeu_cau_thu_ho_vnd") is not None:
            return max(0, int(order["cod_yeu_cau_thu_ho_vnd"]))
        tong_b1 = int(order.get("payable_total_vnd") or order.get("tong_tien") or 0)
        da_thu_b1 = int(order.get("so_tien_da_thu") or 0)
        return max(0, tong_b1 - da_thu_b1)
    tong = int(order.get("tong_tien") or 0)
    da_thu = int(order.get("so_tien_da_thu") or 0)
    return max(0, tong - da_thu)


def _doc_so_tien_nguyen_khong_am(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or str(val).strip() == "":
        return None
    try:
        so = int(round(float(val)))
        return so if so >= 0 else None
    except (TypeError, ValueError):
        return None


def _trich_so_tien_cod_xac_nhan_tu_hang(
    payload: Mapping[str, Any] | None,
    *,
    carrier_code: str = "",
    trang_thai_goc: str = "",
) -> int | None:
    """
    Chỉ trích số tiền COD khi payload từ hãng có dữ liệu xác nhận thực thu / đối soát COD.

    - Không bao giờ fallback sang COD yêu cầu trên đơn (`cod_yeu_cau_thu_ho_vnd`).
    - GHN: `CODAmount` chỉ là số tiền cấu hình cần thu hộ; chỉ coi là hãng xác nhận thu/đối soát
      khi kèm `CODTransferDate` (mốc GHN chuyển tiền COD) không rỗng.
    - GHTK: `pick_money` là số tiền cần thu hộ; `status_id = 5` mới là "Đã giao / Chưa đối soát",
      chỉ khi `status_id = 6` ("Đã đối soát") mới có xác nhận COD từ hãng.
    """
    if not isinstance(payload, Mapping):
        return None

    for key in ("cod_collected_vnd", "cod_collected_amount", "actual_cod_amount"):
        so = _doc_so_tien_nguyen_khong_am(payload.get(key))
        if so is not None:
            return so

    hang = (carrier_code or "").strip().lower()
    if hang == "ghn":
        transfer_date = payload.get("CODTransferDate")
        if transfer_date is None:
            transfer_date = payload.get("cod_transfer_date")
        has_transfer = (
            transfer_date is not None
            and not isinstance(transfer_date, bool)
            and str(transfer_date).strip().lower() not in ("", "null", "none")
        )
        if has_transfer:
            for key in ("CODAmount", "cod_amount"):
                so = _doc_so_tien_nguyen_khong_am(payload.get(key))
                if so is not None:
                    return so
        return None

    if hang == "ghtk":
        status_id = str(trang_thai_goc or payload.get("status_id") or "").strip()
        if status_id == "6":
            return _doc_so_tien_nguyen_khong_am(payload.get("pick_money"))
        return None

    return None


async def _xu_ly_cod_sau_giao_thanh_cong(
    don: Mapping[str, Any],
    *,
    carrier_code: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
    payload: Mapping[str, Any] | None = None,
    actor: str = "system",
) -> dict[str, Any] | None:
    """
    Ghi nhận COD sau khi giao thành công: chỉ cập nhật `cod_hang_bao_da_thu_vnd` khi hãng có dữ liệu
    xác nhận COD thực thu/đối soát; nếu thiếu dữ liệu thì giữ chưa xác nhận (`NULL` + `cho_thu_ho`)
    và tuyệt đối không tự đánh dấu đã thanh toán.
    """
    oid = don["id"]
    ma_don = str(don["ma_don"])
    cod_yeu_cau = tien_thu_ho(dict(don))
    cod_bao = _trich_so_tien_cod_xac_nhan_tu_hang(
        payload,
        carrier_code=carrier_code,
        trang_thai_goc=trang_thai_goc,
    )

    if cod_bao is None:
        if cod_yeu_cau > 0:
            await db.execute(
                """
                UPDATE orders
                SET trang_thai_doi_soat_cod = 'cho_thu_ho',
                    updated_at = now()
                WHERE id = $1
                  AND trang_thai_doi_soat_cod IN ('khong_ap_dung', 'chua_thu_ho')
                """,
                oid,
            )
            await db.log_event(
                "shipping.cod_unconfirmed_pending_reconcile",
                ref_id=oid,
                actor=actor,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
                trang_thai_goc=trang_thai_goc,
                cod_yeu_cau_vnd=cod_yeu_cau,
            )
            return {
                "ok": True,
                "confirmed": False,
                "payment_auto_marked": False,
                "cod_hang_bao_da_thu_vnd": None,
                "trang_thai_doi_soat_cod": str(don.get("trang_thai_doi_soat_cod") or "")
                if str(don.get("trang_thai_doi_soat_cod") or "")
                in ("hang_bao_da_thu_cho_doi_soat", "da_doi_soat", "lech_doi_soat")
                else "cho_thu_ho",
                "reason": "missing_carrier_cod_confirmation",
            }
        return None

    if not ma_van_don or (cod_bao == 0 and cod_yeu_cau <= 0):
        return None

    from agent.commerce.thanh_toan import cap_nhat_thong_bao_cod_tu_hang_van_chuyen

    ket_qua = await cap_nhat_thong_bao_cod_tu_hang_van_chuyen(
        order_id=oid,
        cod_reported_vnd=cod_bao,
        carrier_waybill_ref=ma_van_don,
        actor=actor,
    )
    if cod_yeu_cau > 0 and cod_bao != cod_yeu_cau:
        if cod_bao == 0:
            await db.execute(
                """
                UPDATE orders
                SET trang_thai_doi_soat_cod = 'lech_doi_soat',
                    updated_at = now()
                WHERE id = $1
                  AND trang_thai_doi_soat_cod <> 'da_doi_soat'
                """,
                oid,
            )
            if ket_qua.get("trang_thai_doi_soat_cod") != "da_doi_soat":
                ket_qua["trang_thai_doi_soat_cod"] = "lech_doi_soat"
        await db.log_event(
            "shipping.cod_discrepancy",
            ref_id=oid,
            actor=actor,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            cod_yeu_cau_vnd=cod_yeu_cau,
            cod_hang_bao_vnd=cod_bao,
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Lệch tiền COD đơn {ma_don} ({ma_van_don})",
            mo_ta=(
                f"Đơn {ma_don} yêu cầu thu hộ {cod_yeu_cau:,}đ nhưng hãng {carrier_code.upper()} "
                f"báo thu {cod_bao:,}đ cho vận đơn {ma_van_don}. Đối soát công nợ COD trước khi chốt thanh toán."
            ).replace(",", ".")[:1000],
            khoa=f"don_hang:lech_cod:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    return ket_qua

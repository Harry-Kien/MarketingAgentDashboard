"""
Hàng chờ đẩy đơn sang ERPNext ở chế độ ADAPTER — chỉ SQL, không gọi mạng.

Chế độ adapter (`ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`): kho của hệ thống
là chính, ERPNext chỉ nhận Sales Order của đơn đã chốt. Hàng chờ là MỘT cột
trên chính bảng `orders` (`erp_day_trang_thai`, migration 0086), tách hẳn khỏi
`trang_thai`:

    NULL ──xep_hang──▶ cho_day ──ERPNext nhận──────────▶ da_day
                          │  ▲
                          │  └──day_lai (người bấm)── khong_nhan
                          └──từ chối / quá số lần────────▶ khong_nhan

BA ĐIỀU MÔ-ĐUN NÀY KHÔNG BAO GIỜ LÀM
------------------------------------
  * Đổi `trang_thai` của đơn. Không câu SQL nào ở đây ghi cột ấy — đơn đã
    chốt ở kho của hệ thống, ERPNext ốm hay khó tính không có quyền huỷ nó.
  * Trả hàng về kho. Cùng lý do.
  * Đụng `updated_at`. Đó là «phiên bản» của đơn mà bằng chứng sửa đơn dựa
    vào; thử lại ERPNext không phải là đơn thay đổi.

VÌ SAO KHOÁ THUÊ, KHÔNG GIỮ `FOR UPDATE` QUA LỜI GỌI MẠNG
---------------------------------------------------------
`nhan_viec` khoá dòng đúng một câu lệnh (SKIP LOCKED để hai tiến trình không
nhận trùng) rồi ghi `erp_day_khoa_luc` + `erp_day_khoa_boi` và nhả. Lời gọi
ERPNext mất vài giây tới vài chục giây; giữ giao dịch suốt lúc ấy là giữ một
kết nối của pool và khoá luôn nút Huỷ của người. Tiến trình chết giữa chừng
thì khoá thuê quá hạn sau `KHOA_QUA_HAN_PHUT`, đơn tự quay lại hàng. Cùng
khuôn `agent/erp/dong_bo_van_don.py`.

Mô-đun này là LÁ của cây phụ thuộc: không nhập `day_don`, `vong_dong_bo` hay
`bo_day_don` — chúng nhập nó.
"""
from __future__ import annotations

from typing import Any

from agent import db
from agent.core.nen_tang import sql_khong_phai_don_phong_thu

# Khớp `agent/erp/vong_dong_bo.py` (có test canh hai bên không lệch nhau).
# Khai lại ở đây chứ không nhập: `vong_dong_bo` nhập bộ đẩy, bộ đẩy nhập
# mô-đun này — nhập ngược lại là vòng phụ thuộc.
SO_LAN_TOI_DA = 8
TRE_TOI_DA_GIAY = 1800

# Dài hơn hạn ghi của ERPNext (15 giây × vài bước) rất nhiều: khoá chỉ được
# coi là mồ côi khi tiến trình giữ nó chắc chắn đã chết.
KHOA_QUA_HAN_PHUT = 15

# Đơn chờ đẩy lâu hơn mức này thì sức khoẻ phải lên tiếng: hoặc ERPNext đã
# hỏng cả giờ, hoặc bộ đẩy không chạy (tạm dừng, thiếu cấu hình, vòng nền tắt).
NGUONG_CHO_LAU_PHUT = 60

_LA_LEGACY = "COALESCE(o.che_do_giao_dich, 'legacy') = 'legacy'"


def tre_lan_sau(so_lan_da_thu: int) -> float:
    """Giây phải chờ trước lần thử kế tiếp: 2, 4, 8… phút, trần 30 phút."""
    return float(min(2 ** max(0, so_lan_da_thu) * 60, TRE_TOI_DA_GIAY))


async def xep_hang(id_don: Any) -> tuple[str | None, bool]:
    """
    Đưa một đơn ĐÃ CHỐT vào hàng chờ. Trả (trạng thái hàng chờ hiện tại, vừa xếp?).

    Chỉ nhận đơn luồng cũ, đang `da_chot`, chưa có `erp_ma_don`, chưa từng vào
    hàng chờ và không phải đơn Phòng thử (đơn thử không được sinh Sales Order
    thật). Gọi lại bao nhiêu lần cũng chỉ một dòng — nút Duyệt bấm đôi hay
    lượt thử lại của agent không làm đơn bị đẩy hai lần.
    """
    moi = await db.fetchrow(
        f"""
        UPDATE orders o
           SET erp_day_trang_thai = 'cho_day', erp_day_xep_luc = now(),
               erp_day_thu_lai_luc = now(), erp_so_lan_thu = 0, erp_loi = NULL,
               erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL
         WHERE o.id = $1 AND o.trang_thai = 'da_chot' AND o.erp_ma_don IS NULL
           AND o.erp_day_trang_thai IS NULL AND {_LA_LEGACY}
           AND {sql_khong_phai_don_phong_thu("o")}
        RETURNING o.id
        """,
        id_don,
    )
    if moi is not None:
        return "cho_day", True
    hien = await doc(id_don)
    return (hien or {}).get("erp_day_trang_thai"), False


async def doc(id_don: Any) -> dict | None:
    dong = await db.fetchrow(
        "SELECT ma_don, trang_thai, erp_ma_don, erp_loi, erp_so_lan_thu, "
        "erp_day_trang_thai, erp_day_lan_tay FROM orders WHERE id = $1",
        id_don,
    )
    return dict(dong) if dong is not None else None


async def don_dep() -> list[dict]:
    """
    Dọn hàng chờ trước mỗi lượt đẩy. Trả các đơn ĐÃ HUỶ vừa được gỡ ra.

    `thao_tac_don.huy_don` tự gỡ đơn khỏi hàng chờ, nhưng nó không phải lối
    huỷ duy nhất (và sẽ không mãi là duy nhất). Đẩy một đơn đã huỷ sang
    ERPNext là kho ERP xuất hàng cho đơn không còn tồn tại — nên bộ đẩy tự
    canh lấy thay vì tin mọi lối huỷ đều nhớ.

    Không đụng dòng đang có khoá thuê còn hạn: lượt đẩy đang chạy sẽ tự ghi
    kết cục của nó (ERPNext có thể đã nhận).
    """
    # Đã có mã ERP mà còn nằm trong hàng: lưới 3 chống đơn trùng — không đẩy nữa.
    await db.execute(
        "UPDATE orders SET erp_day_trang_thai = 'da_day', erp_day_khoa_luc = NULL, "
        "erp_day_khoa_boi = NULL WHERE erp_day_trang_thai = 'cho_day' "
        "AND erp_ma_don IS NOT NULL"
    )
    rows = await db.fetch(
        """
        UPDATE orders
           SET erp_day_trang_thai = NULL, erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL
         WHERE erp_day_trang_thai = 'cho_day' AND trang_thai = 'da_huy'
           AND (erp_day_khoa_luc IS NULL
                OR erp_day_khoa_luc < now() - $1 * interval '1 minute')
        RETURNING id, ma_don, erp_so_lan_thu, conversation_id
        """,
        KHOA_QUA_HAN_PHUT,
    )
    return [dict(r) for r in rows]


async def nhan_viec(khoa_boi: str) -> dict | None:
    """Nhận MỘT đơn tới lượt và giữ khoá thuê. `None` khi hàng chờ không còn gì tới lượt."""
    dong = await db.fetchrow(
        f"""
        WITH viec AS (
            SELECT o.id FROM orders o
             WHERE o.erp_day_trang_thai = 'cho_day' AND o.trang_thai <> 'da_huy'
               AND o.erp_ma_don IS NULL AND {_LA_LEGACY}
               AND COALESCE(o.erp_day_thu_lai_luc, now()) <= now()
               AND (o.erp_day_khoa_luc IS NULL
                    OR o.erp_day_khoa_luc < now() - $1 * interval '1 minute')
             ORDER BY COALESCE(o.erp_day_thu_lai_luc, o.created_at), o.created_at
             LIMIT 1
               FOR UPDATE SKIP LOCKED
        )
        UPDATE orders o
           SET erp_day_khoa_luc = now(), erp_day_khoa_boi = $2
          FROM viec
         WHERE o.id = viec.id
        RETURNING o.id, o.ma_don, o.khach_ten, o.khach_sdt, o.khach_dia_chi,
                  o.items, o.ghi_chu, o.erp_so_lan_thu, o.erp_day_lan_tay,
                  o.conversation_id
        """,
        KHOA_QUA_HAN_PHUT, khoa_boi,
    )
    return dict(dong) if dong is not None else None


async def ghi_da_day(id_don: Any, erp_ma_don: str, ly_do: str = "") -> dict | None:
    """
    ERPNext đã nhận. Ghi theo `id` TRƠN, không kèm điều kiện khoá hay trạng thái.

    Mã Sales Order là SỰ THẬT ở bên kia: đơn có bị huỷ đúng lúc đang đẩy, hay
    khoá thuê có bị tiến trình khác lấy mất, thì bản ghi bên này vẫn phải
    mang mã ấy — người huỷ tay bên ERPNext cần biết huỷ chứng từ nào. Trả
    `trang_thai` để nơi gọi biết có phải sinh việc huỷ tay không.

    VẬN ĐƠN TẠO TRƯỚC KHI ERPNEXT NHẬN ĐƠN. Lúc tạo vận đơn, tầng vận chuyển
    chỉ đánh dấu «cần đồng bộ mã vận đơn sang ERP» khi đơn ĐÃ có `erp_ma_don`.
    Ở adapter đơn có thể được giao hãng trong lúc còn chờ đẩy (ERPNext ốm
    không được chặn việc giao hàng) — khi ấy dấu kia đứng ở `not_required`
    mãi mãi và mã vận đơn không bao giờ sang ERPNext, không lỗi nào báo.
    Nên chính lúc này, khi liên kết Sales Order vừa có, ta bật dấu ấy lên.
    """
    dong = await db.fetchrow(
        f"""
        UPDATE orders o
           SET erp_ma_don = $2, erp_dong_bo_luc = now(), erp_loi = $3,
               erp_day_trang_thai = 'da_day', erp_day_thu_lai_luc = NULL,
               erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL,
               erp_van_chuyen_trang_thai = CASE
                   WHEN NULLIF(TRIM(o.ma_van_don), '') IS NOT NULL
                    AND o.erp_van_chuyen_trang_thai = 'not_required'
                   THEN 'pending' ELSE o.erp_van_chuyen_trang_thai END,
               erp_van_chuyen_thu_lai_luc = CASE
                   WHEN NULLIF(TRIM(o.ma_van_don), '') IS NOT NULL
                    AND o.erp_van_chuyen_trang_thai = 'not_required'
                   THEN now() ELSE o.erp_van_chuyen_thu_lai_luc END
         WHERE o.id = $1 AND {_LA_LEGACY}
        RETURNING o.ma_don, o.trang_thai, o.conversation_id
        """,
        id_don, erp_ma_don, (ly_do or None),
    )
    return dict(dong) if dong is not None else None


async def ghi_chua_xong(
    id_don: Any, khoa_boi: str, ly_do: str, *, so_lan_moi: int, bo_cuoc: bool,
) -> dict | None:
    """
    Lần đẩy này KHÔNG tới nơi. `bo_cuoc=False`: ở lại hàng, hẹn giờ thử lại.
    `bo_cuoc=True` (ERPNext từ chối, hoặc quá số lần): sang `khong_nhan`.

    Kèm điều kiện khoá thuê và `cho_day`: nếu người vừa huỷ đơn (hàng chờ đã
    gỡ) hoặc khoá đã về tay tiến trình khác thì KHÔNG ghi gì — trả `None` để
    nơi gọi biết không sinh việc cho một đơn không còn chờ.
    """
    dong = await db.fetchrow(
        """
        UPDATE orders
           SET erp_so_lan_thu = $4, erp_loi = $3,
               erp_day_trang_thai = CASE WHEN $5 THEN 'khong_nhan' ELSE 'cho_day' END,
               erp_day_thu_lai_luc = CASE WHEN $5 THEN NULL
                                          ELSE now() + $6 * interval '1 second' END,
               erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL
         WHERE id = $1 AND erp_day_khoa_boi = $2 AND erp_day_trang_thai = 'cho_day'
        RETURNING ma_don, items, erp_so_lan_thu, erp_day_trang_thai,
                  erp_day_lan_tay, conversation_id
        """,
        id_don, khoa_boi, (ly_do or "")[:500], so_lan_moi, bo_cuoc,
        tre_lan_sau(so_lan_moi),
    )
    if dong is not None:
        return dict(dong)
    # Không còn là việc của ta.
    await nha_khoa(id_don, khoa_boi)
    return None


async def nha_khoa(id_don: Any, khoa_boi: str) -> None:
    """Trả việc về hàng mà KHÔNG tính lượt thử. Chỉ nhả khoá còn mang tên ta."""
    await db.execute(
        "UPDATE orders SET erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL "
        "WHERE id = $1 AND erp_day_khoa_boi = $2",
        id_don, khoa_boi,
    )


async def day_lai(id_don: Any, *, actor: str) -> tuple[str, dict | None]:
    """
    Người bấm «Đẩy lại sang ERPNext». Trả (kết cục, dòng):
      "ok"               đơn quay lại hàng chờ, bộ đếm về 0
      "khong_thay"       không có đơn này
      "sai_trang_thai"   đơn không ở `khong_nhan` (đang chờ, đã đẩy, đã huỷ,
                         chưa từng vào hàng chờ…) — dòng trả kèm để nói vì sao

    Chỉ `khong_nhan`: đặt lại bộ đếm của một đơn ĐANG chờ là xoá mất lịch lùi
    dần và có thể chen ngang một lượt đẩy đang chạy.
    """
    dong = await db.fetchrow(
        f"""
        UPDATE orders o
           SET erp_day_trang_thai = 'cho_day', erp_day_xep_luc = now(),
               erp_day_thu_lai_luc = now(), erp_so_lan_thu = 0, erp_loi = NULL,
               erp_day_khoa_luc = NULL, erp_day_khoa_boi = NULL,
               erp_day_lan_tay = o.erp_day_lan_tay + 1
         WHERE o.id = $1 AND o.erp_day_trang_thai = 'khong_nhan'
           AND o.erp_ma_don IS NULL AND o.trang_thai <> 'da_huy' AND {_LA_LEGACY}
        RETURNING o.ma_don, o.trang_thai, o.erp_ma_don, o.erp_day_trang_thai,
                  o.erp_day_lan_tay
        """,
        id_don,
    )
    if dong is None:
        hien = await doc(id_don)
        return ("khong_thay" if hien is None else "sai_trang_thai"), hien
    await db.log_event("erp.don_day_lai_thu_cong", actor=actor,
                       ma_don=dong["ma_don"], lan_tay=int(dong["erp_day_lan_tay"]))
    return "ok", dict(dong)


async def go_khi_huy(id_don: Any) -> dict | None:
    """
    Đơn vừa bị huỷ: gỡ khỏi hàng chờ. Trả `None` nếu đơn chưa từng vào hàng
    chờ hoặc ERPNext đã nhận (`da_day` — lời nhắc huỷ Sales Order sẵn có lo);
    ngược lại trả `{"truoc", "da_thu", "dang_day"}`: trạng thái hàng chờ lúc
    huỷ, số lần đã thử, và có lượt đẩy đang chạy hay không. Nơi gọi dùng
    `co_the_da_sang()` để quyết có bắt người tra ERPNext theo `po_no` không.

    `cho_day` → gỡ (về NULL). `khong_nhan` → GIỮ NGUYÊN: đó là lịch sử của
    đơn, và nó đã không còn nằm trong tầm của bộ đẩy.

    KHÔNG xoá khoá thuê: lượt đẩy đang chạy (nếu có) vẫn cần nó để nhận ra
    mình đã bị vượt mặt, và `ghi_da_day` vẫn ghi được mã ERP nếu ERPNext lỡ nhận.
    """
    dong = await db.fetchrow(
        """
        WITH cu AS (
            SELECT id, erp_day_trang_thai, erp_so_lan_thu, erp_day_khoa_luc FROM orders
             WHERE id = $1 AND erp_day_trang_thai IN ('cho_day', 'khong_nhan')
               FOR UPDATE
        )
        UPDATE orders o
           SET erp_day_trang_thai = CASE WHEN cu.erp_day_trang_thai = 'cho_day'
                                         THEN NULL ELSE o.erp_day_trang_thai END
          FROM cu WHERE o.id = cu.id
        RETURNING cu.erp_day_trang_thai AS truoc, cu.erp_so_lan_thu AS da_thu,
                  (cu.erp_day_khoa_luc IS NOT NULL
                   AND cu.erp_day_khoa_luc >= now() - $2 * interval '1 minute') AS dang_day
        """,
        id_don, KHOA_QUA_HAN_PHUT,
    )
    if dong is None:
        return None
    return {"truoc": str(dong["truoc"]), "da_thu": int(dong["da_thu"] or 0),
            "dang_day": bool(dong["dang_day"])}


def co_the_da_sang(cu: dict | None) -> bool:
    """
    Đơn vừa rời hàng chờ: ERPNext CÓ THỂ đang giữ Sales Order của nó không?

      * đang chờ, chưa thử lần nào, không lượt đẩy nào đang chạy → chắc chắn
        chưa: nhắc người đi tra một thứ chắc chắn không tồn tại là dạy họ bỏ
        qua lời nhắc;
      * đang chờ mà đã thử, hoặc một lượt đẩy đang chạy đúng lúc này → có thể;
      * `khong_nhan` vì ERPNext TỪ CHỐI → chưa: nó đã trả lời «không», và lưới
        tra `po_no` chạy ngay trước lần ấy không thấy đơn;
      * `khong_nhan` vì thử ĐỦ SỐ LẦN mà không tới nơi → có thể: không ai biết
        lần nào đã lọt. (Bị từ chối đúng ở lần cuối cũng rơi vào đây — thừa
        một lời nhắc còn hơn sót một Sales Order sống cho đơn đã huỷ.)
    """
    if not cu:
        return False
    if cu.get("truoc") == "khong_nhan":
        return int(cu.get("da_thu") or 0) >= SO_LAN_TOI_DA
    return int(cu.get("da_thu") or 0) > 0 or bool(cu.get("dang_day"))


async def dem() -> dict:
    """
    Số liệu cho sức khoẻ và `san_sang`: bao nhiêu đơn ERPNext không nhận, bao
    nhiêu đơn đang chờ và đơn chờ lâu nhất đã bao lâu. Đơn đã huỷ không đếm —
    nó không còn là việc của ai.
    """
    row = await db.fetchrow_chac(
        """
        SELECT count(*) FILTER (WHERE erp_day_trang_thai = 'khong_nhan') AS khong_nhan,
               count(*) FILTER (WHERE erp_day_trang_thai = 'cho_day') AS cho_day,
               coalesce(max(EXTRACT(EPOCH FROM (now() - COALESCE(erp_day_xep_luc, created_at))))
                        FILTER (WHERE erp_day_trang_thai = 'cho_day'), 0) AS cho_lau_nhat_giay,
               (array_agg(ma_don ORDER BY created_at)
                        FILTER (WHERE erp_day_trang_thai = 'khong_nhan'))[1:5] AS ma_khong_nhan
          FROM orders
         WHERE erp_day_trang_thai IN ('cho_day', 'khong_nhan') AND trang_thai <> 'da_huy'
        """
    )
    return {
        "khong_nhan": int(row["khong_nhan"] or 0),
        "cho_day": int(row["cho_day"] or 0),
        "cho_lau_nhat_phut": int(float(row["cho_lau_nhat_giay"] or 0) // 60),
        "ma_khong_nhan": [str(m) for m in (row["ma_khong_nhan"] or [])],
    }

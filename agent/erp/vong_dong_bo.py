"""
Vòng nền: thử lại đơn kẹt `cho_dong_bo`, và đối soát tồn kho.

VÌ SAO PHẢI CÓ
--------------
`cho_dong_bo` nghĩa là "đã ghi nhận, chưa vào được ERP". Không có ai thử lại
thì nó là NGÕ CỤT: đơn nằm đó mãi, khách chờ, và biểu hiện duy nhất ra ngoài
là một dòng trạng thái không ai xem.

Và không có bộ đối soát thì tồn kho lệch chỉ lộ ra khi khách phàn nàn.

BACKOFF, KHÔNG PHẢI THỬ LIÊN TỤC
--------------------------------
ERP đang bảo trì mà quét mỗi 30 giây là đập vào một hệ thống đang ốm. Giãn
theo số lần đã thử, tối đa `TRE_TOI_DA_GIAY`.

BỎ CUỘC CÓ TIẾNG, KHÔNG BỎ CUỘC IM LẶNG
---------------------------------------
Quá `SO_LAN_TOI_DA` thì dừng thử và KÊU. Thử mãi mãi là giấu một đơn hỏng
sau một vòng lặp bận rộn — nhìn từ ngoài không phân biệt được với đang chạy
bình thường.

Ở CHẾ ĐỘ ERPNEXT: ĐỨNG YÊN, NHƯNG KHÔNG IM
------------------------------------------
Cửa hàng chạy ERPNext Single SoR thì vòng này không đẩy gì nữa (đơn đi qua
lệnh bền vững). Đơn luồng cũ còn `cho_dong_bo` đúng lúc chuyển chế độ vì thế
thành đơn mồ côi — cũng là một ngõ cụt, chỉ khác là do đổi chế độ chứ không
do ERP ốm. Vòng không tự đẩy lại; nó ĐẾM và KÊU (`don_cu_ket_cho_dong_bo`),
và `scripts/maintenance/san_sang.py` hiện cùng con số ấy thành một mục.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

log = logging.getLogger("agent.erp.vong_dong_bo")

MOI_GIAY = 60.0

# Quá số lần này thì dừng thử và kêu. Người phải vào xem.
SO_LAN_TOI_DA = 8

# Giãn dần: 2^n phút, chặn ở 30 phút.
TRE_TOI_DA_GIAY = 1800

# Đối soát tồn kho mỗi bao nhiêu lượt quét. Nó đọc cả danh mục, và tồn kho
# lệch là chuyện của giờ chứ không phải của phút — quét nó mỗi phút là đốt
# hạn mức gọi ERP cho một câu hỏi đổi rất chậm.
DOI_SOAT_MOI_LAN = 15

# Ở chế độ ERPNext Single SoR vòng này đứng yên; cứ bấy nhiêu nhịp (≈ 1 giờ)
# nó đếm lại đơn luồng cũ còn kẹt. Thưa vì con số ấy chỉ đổi khi người xử lý
# tay, và chỉ KÊU khi con số đổi — xem `_bao_don_cu_ket`.
DEM_DON_CU_KET_MOI_LAN = 60

# Đơn mà vòng này CHỊU TRÁCH NHIỆM đẩy sang ERP: luồng cũ, đang chờ, và không
# có lệnh bền vững nào lo. Một chỗ khai cho cả câu «lấy để đẩy» lẫn câu «đếm
# đơn mồ côi»: hai bản chép tay sớm muộn lệch nhau, và lúc ấy bộ đếm báo sạch
# cho đúng những đơn không còn ai đẩy.
_DON_CHO_VONG_CU = """
    trang_thai = 'cho_dong_bo'
    AND COALESCE(che_do_giao_dich, 'legacy') = 'legacy'
    AND NOT EXISTS (
        SELECT 1 FROM commerce_commands cc WHERE cc.order_id = orders.id
    )
"""


def tre_lan_sau(so_lan_da_thu: int) -> float:
    """Giây phải chờ trước lần thử kế tiếp."""
    return float(min(2 ** max(0, so_lan_da_thu) * 60, TRE_TOI_DA_GIAY))


class KhoDon(Protocol):
    """Những gì vòng nền cần từ CSDL. Tách ra để test không cần Postgres."""

    async def don_cho_dong_bo(self, gioi_han: int = 20) -> list[dict]: ...

    async def danh_dau_da_day(self, id_don: Any, erp_ma_don: str,
                              ly_do: str = "") -> bool | None: ...

    async def danh_dau_that_bai(self, id_don: Any, ly_do: str) -> None: ...

    async def danh_dau_bo_cuoc(self, id_don: Any, ly_do: str) -> None: ...


async def quet_mot_luot(
    kho_don: KhoDon,
    day: Callable[[dict], Awaitable[Any]],
    ghi_nhat_ky: Callable[..., Awaitable[None]] | None = None,
) -> dict:
    """Thử lại mọi đơn đang kẹt. Trả về thống kê một lượt quét.

    KHÔNG bao giờ ném: một đơn hỏng không được làm dừng cả vòng nền, nếu
    không thì đơn thứ hai trở đi không bao giờ được thử.
    """
    thong_ke = {"da_xet": 0, "xong": 0, "bo_cuoc": 0, "con_cho": 0, "hoan": 0}

    for don in await kho_don.don_cho_dong_bo():
        thong_ke["da_xet"] += 1
        so_lan = int(don.get("erp_so_lan_thu") or 0)

        if so_lan >= SO_LAN_TOI_DA:
            await kho_don.danh_dau_bo_cuoc(
                don["id"], f"Đã thử {so_lan} lần, dừng lại. Cần người xem."
            )
            await _kêu(ghi_nhat_ky, "erp.don_bo_cuoc",
                       ma_don=don.get("ma_don"), so_lan=so_lan)
            thong_ke["bo_cuoc"] += 1
            continue

        # Chưa tới lượt. Không phải lỗi — chỉ là backoff.
        if float(don.get("_giay_tu_lan_thu_cuoi") or 1e9) < tre_lan_sau(so_lan):
            thong_ke["hoan"] += 1
            continue

        try:
            kq = await day(don)
        except Exception as exc:  # noqa: BLE001
            # Vòng nền không được chết. Ghi lại rồi đi tiếp sang đơn sau.
            await kho_don.danh_dau_that_bai(
                don["id"], f"{type(exc).__name__}: {exc}"[:200]
            )
            thong_ke["con_cho"] += 1
            continue

        if kq.ket_cuc == "xong":
            con_song = await kho_don.danh_dau_da_day(
                don["id"], kq.erp_ma_don, ly_do=getattr(kq, "ly_do", "") or "")
            if con_song is False:
                # Đơn bị huỷ trong lúc đẩy: ERP có đơn, bên này thì không.
                # `PostgresKhoDon` đã sinh việc huỷ tay; ở đây chỉ đếm.
                thong_ke["huy_giua_chung"] = thong_ke.get("huy_giua_chung", 0) + 1
                continue
            await _kêu(ghi_nhat_ky, "erp.don_dong_bo_muon",
                       ma_don=don.get("ma_don"), erp_ma_don=kq.erp_ma_don,
                       so_lan=so_lan + 1)
            thong_ke["xong"] += 1
        elif kq.ket_cuc == "tu_choi":
            # Từ chối là CÂU TRẢ LỜI. Thử lại vô nghĩa.
            await kho_don.danh_dau_bo_cuoc(don["id"], kq.ly_do)
            await _kêu(ghi_nhat_ky, "erp.don_bi_tu_choi_khi_thu_lai",
                       ma_don=don.get("ma_don"), ly_do=kq.ly_do)
            thong_ke["bo_cuoc"] += 1
        else:
            await kho_don.danh_dau_that_bai(don["id"], kq.ly_do)
            thong_ke["con_cho"] += 1

    return thong_ke


async def _kêu(ghi_nhat_ky, loai: str, **chi_tiet) -> None:
    if ghi_nhat_ky is None:
        return
    try:
        await ghi_nhat_ky(loai, **chi_tiet)
    except Exception:  # noqa: BLE001
        pass


class PostgresKhoDon:
    """Hiện thực `KhoDon` trên bảng `orders`.

    Bảng `orders` CHÍNH LÀ hàng đợi — xem migration 0008. Không dựng bảng
    job riêng, vì thế là một đơn tồn tại ở hai nơi.
    """

    async def don_cho_dong_bo(self, gioi_han: int = 20) -> list[dict]:
        from agent import db

        rows = await db.fetch(
            f"""
            SELECT id, ma_don, khach_ten, khach_sdt, khach_dia_chi, items,
                   ghi_chu, erp_so_lan_thu,
                   EXTRACT(EPOCH FROM (now() - updated_at)) AS _giay_tu_lan_thu_cuoi
            FROM orders
            WHERE {_DON_CHO_VONG_CU}
            ORDER BY created_at
            LIMIT $1
            """,
            gioi_han,
        )
        return [dict(r) for r in rows]

    async def danh_dau_da_day(self, id_don, erp_ma_don: str, ly_do: str = "") -> bool:
        """
        Trả False khi đơn KHÔNG còn `cho_dong_bo` (bị huỷ trong lúc đẩy).

        `AND trang_thai='cho_dong_bo'`: bản trước UPDATE theo id trơn, nên
        đơn người vừa huỷ (hàng đã trả kho) sống lại thành `da_chot` — kho
        không trừ lại, hàng bị bán hai lần (rà soát 11.2026).
        """
        from agent import db
        from agent.erp import day_don

        dong = await db.fetchrow(
            "UPDATE orders SET trang_thai='da_chot', erp_ma_don=$2, "
            "erp_dong_bo_luc=now(), erp_loi=$3, updated_at=now() "
            "WHERE id=$1 AND trang_thai='cho_dong_bo' "
            "AND COALESCE(che_do_giao_dich, 'legacy')='legacy' "
            "RETURNING ma_don, conversation_id",
            id_don, erp_ma_don, (ly_do or None),
        )
        if dong is not None:
            if ly_do:
                await day_don.bao_don_chua_submit(
                    dong["ma_don"], erp_ma_don, ly_do, dong.get("conversation_id"))
            return True
        # ERP ĐÃ nhận. Ghi mã ERP lên đơn (đã huỷ) để người huỷ tay biết mã
        # nào, rồi sinh việc — im lặng là kho ERP xuất hàng cho đơn đã huỷ.
        hien = await db.fetchrow(
            "UPDATE orders SET erp_ma_don=$2, erp_dong_bo_luc=now() "
            "WHERE id=$1 AND COALESCE(che_do_giao_dich, 'legacy')='legacy' "
            "RETURNING ma_don, trang_thai, conversation_id",
            id_don, erp_ma_don,
        )
        if hien is not None:
            await day_don.bao_don_huy_con_song_ben_erp(
                hien["ma_don"], erp_ma_don, hien.get("conversation_id"))
        return False

    async def danh_dau_that_bai(self, id_don, ly_do: str) -> None:
        from agent import db

        await db.execute(
            "UPDATE orders SET erp_so_lan_thu = erp_so_lan_thu + 1, "
            "erp_loi=$2, updated_at=now() "
            "WHERE id=$1 AND COALESCE(che_do_giao_dich, 'legacy')='legacy'",
            id_don, ly_do[:500],
        )

    async def danh_dau_bo_cuoc(self, id_don, ly_do: str) -> None:
        from agent import db

        # `cho_duyet` chứ không phải `da_huy`: máy bỏ cuộc, NGƯỜI quyết định
        # số phận đơn. Tự huỷ đơn của khách vì ERP không nhận là vượt thẩm
        # quyền — có thể chỉ là cấu hình sai, sửa xong là đẩy được.
        #
        # `AND trang_thai='cho_dong_bo'`: đơn người đã huỷ không được "sống
        # lại" thành chờ duyệt.
        don = await db.fetchrow(
            "UPDATE orders SET trang_thai='cho_duyet', erp_loi=$2, "
            "updated_at=now() WHERE id=$1 AND trang_thai='cho_dong_bo' "
            "AND COALESCE(che_do_giao_dich, 'legacy')='legacy' "
            "RETURNING id, ma_don, conversation_id",
            id_don, ly_do[:500],
        )
        if don is not None:
            from agent.operations import thong_bao_noi_bo

            await thong_bao_noi_bo.bao_can_duyet_don(
                don["id"],
                conversation_id=don.get("conversation_id"),
                ma_don=str(don["ma_don"]),
            )


    async def don_da_day(self, gioi_han: int = 50) -> list[dict]:
        """Đơn đã vào ERP nhưng chưa tới trạng thái cuối.

        Cột là `trang_thai_giao_hang`, KHÔNG phải `trang_thai_giao`. Cột
        sau đã bị migration 0007 xoá và thay bằng cột trước, kèm đổi luôn từ
        vựng tiếng Việt sang giá trị `InternalShippingStatus`. Bản đầu của
        hàm này đọc tên cột cũ — câu SQL sẽ nổ lúc chạy thật, trong một vòng
        nền không ai nhìn.

        Bỏ qua `delivered` và `returned`: chúng là trạng thái CUỐI, hỏi lại
        ERP về chúng mỗi phút là đốt hạn mức cho một câu trả lời không bao
        giờ đổi nữa.

        Bỏ qua cả đơn ĐÃ CÓ MÃ VẬN ĐƠN: với chúng, webhook của hãng vận
        chuyển là nguồn sự thật và là đường duy nhất có tác dụng phụ (đổi đơn
        sang `da_giao`, mở đổi/trả). Phiếu giao bên ERP chuyển "To Bill" ngay
        lúc kho bàn giao cho hãng; ghi `delivered` từ đó là webhook `delivered`
        thật bị chốt chống lặp coi là trùng, và đơn kẹt `da_chot` mãi.
        """
        from agent import db

        rows = await db.fetch(
            """
            SELECT id, ma_don, erp_ma_don,
                   trang_thai_giao_hang AS trang_thai_giao
            FROM orders
            WHERE erp_ma_don IS NOT NULL
              AND ma_van_don IS NULL
              AND COALESCE(che_do_giao_dich, 'legacy') = 'legacy'
              AND NULLIF(TRIM(don_vi_van_chuyen), '') IS NULL
              AND (trang_thai_giao_hang IS NULL
                   OR trang_thai_giao_hang NOT IN ('delivered', 'returned', 'cancelled'))
              AND trang_thai <> 'da_huy'
            ORDER BY updated_at
            LIMIT $1
            """,
            gioi_han,
        )
        return [dict(r) for r in rows]

    async def ghi_trang_thai_giao(self, id_don, trang_thai: str) -> None:
        from agent import db

        await db.execute(
            "UPDATE orders SET trang_thai_giao_hang=$2, "
            "cap_nhat_van_chuyen_luc=now(), updated_at=now() "
            "WHERE id=$1 AND COALESCE(che_do_giao_dich, 'legacy')='legacy' "
            "AND NULLIF(TRIM(ma_van_don), '') IS NULL "
            "AND NULLIF(TRIM(don_vi_van_chuyen), '') IS NULL",
            id_don, trang_thai,
        )


async def hoi_ton_biet_ngung_ban(cong):
    """
    Dựng hàm `hoi_erp(ma)` cho `doi_soat_ton_kho`, biết phân biệt ba trạng
    thái: còn bán, chưa tra được, và ĐÃ RỜI danh mục bán.

    VÌ SAO KHÔNG SỬA `cong().ton_kho()`. Cổng hỏi bảng `Bin` của ERPNext,
    và một mã đã vô hiệu VẪN CÓ `Bin` với số lượng thật — đo được
    14.09.2026: `AS-CB01` trả `ban_duoc=25` trong khi nó không còn trong
    danh mục bán. Cổng không có cách nào biết, và bắt nó biết nghĩa là mỗi
    lần hỏi tồn kho lại kèm một lời gọi hỏi danh mục, ở đúng chỗ nóng nhất
    là lúc chốt đơn.

    Nên hỏi danh mục ĐÚNG MỘT LẦN mỗi vòng đối soát rồi dùng chung: đọc lại
    cho từng mã là nhân số lời gọi ERP với số dòng tồn kho.

    Danh mục đọc không được thì KHÔNG vu oan mã nào — trả về hành vi cũ.
    Một lần ERP trượt mà kêu lên toàn bộ bảng tồn kho là lần sau không ai
    đọc cảnh báo ấy nữa.
    """
    try:
        dm = await cong.danh_muc()
        con_ban = {sp.get("ma") for sp in (dm.get("san_pham") or [])}
    except Exception:  # noqa: BLE001
        con_ban = None

    async def hoi(ma):
        if con_ban is not None and ma not in con_ban:
            return False
        return await cong.ton_kho(ma, bo_qua_cache=True)

    return hoi


async def doi_soat_ton_kho(
    ton_noi_bo: dict[str, int],
    hoi_erp,
    ghi_nhat_ky: Callable[..., Awaitable[None]] | None = None,
    nguong_lech: int = 0,
) -> dict:
    """So tồn kho nội bộ với ERP. Lệch thì KÊU.

    VÌ SAO CẦN
    ----------
    Bảng `ton_kho` nội bộ giờ chỉ là chỗ giữ tạm; ERP là sổ cái. Nhưng "chỉ
    là chỗ giữ tạm" là một ý định, không phải một sự thật được kiểm. Giữ chỗ
    không tan, đơn huỷ ngoài hệ thống, nhập kho tay bên ERP — mỗi thứ đều
    làm hai bên lệch, và không thứ nào tự báo.

    KHÔNG TỰ SỬA
    ------------
    Chỉ báo, không ghi đè. Máy tự "chữa" một con số nó không hiểu vì sao
    lệch là xoá mất bằng chứng của lỗi thật, và lần sau lệch lại.

    `hoi_erp(ma)` trả `TonKho | None | False`, và BA giá trị ấy là ba
    chuyện khác nhau:

      `TonKho`  tra được, so số.
      `None`    CHƯA tra được — ERP chậm, mạng trượt. Tạm thời, lần sau tự
                hết. Bỏ qua, không kêu: kêu ở đây là báo động giả hàng loạt.
      `False`   ERP nói KHÔNG CÓ mã này. Vĩnh viễn — mã đã bị vô hiệu hoặc
                xoá bên sổ cái, còn bảng nội bộ vẫn giữ một dòng.

    VÌ SAO TÁCH `False` RA KHỎI `None`. Gộp chúng là bảo đảm chuyện thứ hai
    không bao giờ được phát hiện: `khong_tra_duoc` lúc nào cũng khác 0 vì
    ERP thỉnh thoảng chậm, nên nhìn mãi thành quen. Đo được 14.09.2026: 22
    dòng tồn kho thuộc diện ấy nằm im nhiều tuần, không ai biết.
    """
    lech: list[dict] = []
    ngung_ban: list[dict] = []
    khong_tra_duoc = 0

    for ma, so_noi_bo in ton_noi_bo.items():
        try:
            t = await hoi_erp(ma)
        except Exception:  # noqa: BLE001
            khong_tra_duoc += 1
            continue
        if t is False:
            # Nói CÒN BAO NHIÊU, không chỉ nói "có một mã lạ": số ấy là hàng
            # thật đang nằm trong kho, và nó quyết định việc cần làm tiếp.
            ngung_ban.append({"ma": ma, "noi_bo": int(so_noi_bo)})
            continue
        if t is None:
            khong_tra_duoc += 1
            continue
        if abs(int(t.ban_duoc) - int(so_noi_bo)) > nguong_lech:
            lech.append({"ma": ma, "noi_bo": int(so_noi_bo),
                         "erp": int(t.ban_duoc)})

    if lech:
        await _kêu(ghi_nhat_ky, "erp.lech_ton_kho",
                   so_ma=len(lech), chi_tiet=lech[:20])
    if ngung_ban:
        await _kêu(ghi_nhat_ky, "erp.ma_ngung_ban",
                   so_ma=len(ngung_ban), chi_tiet=ngung_ban[:20])

    return {
        "da_soat": len(ton_noi_bo),
        "lech": lech,
        "ngung_ban": ngung_ban,
        "khong_tra_duoc": khong_tra_duoc,
    }


async def keo_trang_thai_giao(
    don_da_day: list[dict],
    hoi_erp,
    ghi,
    ghi_nhat_ky: Callable[..., Awaitable[None]] | None = None,
) -> dict:
    """Kéo trạng thái giao hàng từ ERP về cho các đơn đã đẩy.

    VÌ SAO CẦN
    ----------
    Đơn đẩy sang ERP xong là hết đường một chiều. Kho xuất hàng, ERP ghi
    phiếu giao — còn bên này vẫn thấy `da_chot` mãi mãi. Khách hỏi "đơn tới
    đâu rồi", agent tra sổ nội bộ và trả lời bằng thứ nó không biết.

    KHÔNG GHI ĐÈ BẰNG `None`
    ------------------------
    `None` nghĩa là CHƯA BIẾT — chưa có phiếu giao, hoặc ERP trả trạng thái
    lạ. Ghi đè trạng thái đang có bằng "chưa biết" là xoá mất thông tin
    đúng, và lần sau lại phải hỏi lại từ đầu.

    Không bao giờ ném: một đơn hỏng không được làm dừng cả lượt.
    """
    tk = {"da_xet": 0, "cap_nhat": 0, "chua_biet": 0, "hong": 0}

    for don in don_da_day:
        tk["da_xet"] += 1
        try:
            tt = await hoi_erp(don["erp_ma_don"])
        except Exception:  # noqa: BLE001
            tk["hong"] += 1
            continue

        if tt is None:
            tk["chua_biet"] += 1
            continue
        if tt == don.get("trang_thai_giao"):
            continue

        await ghi(don["id"], tt)
        await _kêu(ghi_nhat_ky, "erp.trang_thai_giao_moi",
                   ma_don=don.get("ma_don"), erp_ma_don=don["erp_ma_don"],
                   tu=don.get("trang_thai_giao"), sang=tt)
        tk["cap_nhat"] += 1

    return tk


async def don_cu_ket_cho_dong_bo(gioi_han: int = 20) -> dict:
    """
    Đơn luồng cũ còn `cho_dong_bo` — ở chế độ ERPNext là đơn MỒ CÔI.

    VÌ SAO CẦN
    ----------
    Ở chế độ ERPNext Single SoR `vong_dong_bo_loop` đứng yên có chủ ý: đơn đi
    qua lệnh bền vững, không qua `day_don` cũ. Nhưng đơn luồng cũ đang chờ
    đúng lúc chuyển chế độ thì rơi giữa hai vòng — vòng cũ đã nghỉ, vòng mới
    không biết tới chúng (không có dòng `commerce_commands`). Không lỗi,
    không nhật ký; khách đã được báo «đã ghi nhận» và chờ mãi.

    Hàm này KHÔNG đẩy và không sửa gì — chỉ đếm cho người thấy. Tự đẩy lại là
    dựng lại đường ghi ERP thứ hai mà chế độ ấy đã bỏ.

    `so_don` là tổng THẬT; `ma_don` chỉ liệt kê tối đa `gioi_han` đơn, lâu
    nhất trước — con số không được nhỏ đi vì danh sách bị cắt.
    """
    from agent import db

    rows = await db.fetch(
        f"""
        SELECT ma_don,
               EXTRACT(EPOCH FROM (now() - created_at)) AS giay,
               count(*) OVER () AS tong
        FROM orders
        WHERE {_DON_CHO_VONG_CU}
        ORDER BY created_at
        LIMIT $1
        """,
        gioi_han,
    )
    if not rows:
        return {"so_don": 0, "ma_don": [], "lau_nhat_phut": 0}
    return {
        "so_don": int(rows[0]["tong"]),
        "ma_don": [str(r["ma_don"]) for r in rows],
        "lau_nhat_phut": int(float(rows[0]["giay"] or 0) // 60),
    }


def mo_ta_don_cu_ket(ket: dict, toi_da_ma: int = 5) -> str:
    """Một câu cho người đọc: bao nhiêu đơn, đơn nào, kẹt bao lâu."""
    ma = [str(m) for m in (ket.get("ma_don") or [])]
    ds = ", ".join(ma[:toi_da_ma]) + ("…" if int(ket.get("so_don") or 0) > min(len(ma), toi_da_ma) else "")
    phut = int(ket.get("lau_nhat_phut") or 0)
    lau = f"{phut // 60} giờ" if phut >= 120 else f"{phut} phút"
    return f"{int(ket.get('so_don') or 0)} đơn luồng cũ kẹt «chờ đồng bộ» ({ds}), lâu nhất {lau}"


def _bao_don_cu_ket(ket: dict, da_bao: int | None) -> int:
    """
    KÊU khi số đơn mồ côi KHÁC lần báo trước; trả con số vừa xét.

    `da_bao=None` là nhịp đầu sau khởi động: còn đơn kẹt thì kêu ngay. Sau đó
    chỉ kêu khi con số đổi — một dòng WARNING lặp y nguyên mỗi giờ là dòng
    người ta lọc bỏ, và lúc con số thật sự tăng thì không ai còn đọc. Chỗ
    nhìn thấy THƯỜNG TRỰC là `python -m scripts.maintenance.san_sang`.
    """
    so = int(ket.get("so_don") or 0)
    if so == (da_bao or 0):
        return so
    if so == 0:
        log.info("Không còn đơn luồng cũ nào kẹt «chờ đồng bộ» (lần trước: %s).", da_bao)
        return so
    log.warning(
        "%s — cửa hàng đang chạy ERPNext Single SoR nên KHÔNG vòng nền nào đẩy các đơn này "
        "sang ERP nữa; cần người xử lý tay (xem: python -m scripts.maintenance.san_sang).",
        mo_ta_don_cu_ket(ket))
    return so


async def _nhip_adapter_erpnext() -> bool:
    """
    Một nhịp của chế độ ADAPTER (`ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`).
    Trả `False` khi cửa hàng KHÔNG chạy adapter — vòng đi tiếp đường cũ.

    Adapter chỉ làm hai việc, đều là ĐẨY: đơn đã chốt và mã vận đơn. Nó cố ý
    KHÔNG chạy ba thứ còn lại của vòng cũ:
      * `quet_mot_luot` — máy trạng thái `cho_dong_bo → cho_duyet`, thứ đổi
        trạng thái đơn theo ý ERP; ở adapter ERPNext không có quyền ấy;
      * kéo trạng thái giao từ ERP về — trạng thái giao do hãng vận chuyển báo;
      * đối soát tồn — kho của hệ thống là chính, lệch với ERPNext không phải
        là sai để mà báo.
    """
    from agent import db
    from agent.config import settings
    from agent.erp import nha_may

    try:
        if not nha_may.la_adapter_erpnext():
            return False
    except ValueError as exc:
        # Chốt khởi động đã chặn cấu hình vô nghĩa; tới được đây là cấu hình
        # đổi trong lúc chạy. Đứng yên chứ không rơi về máy trạng thái cũ dưới
        # một cấu hình không ai hiểu — và nói ra.
        await db.log_event("erp.vong_dong_bo_loi", error=f"ValueError: {exc}"[:200])
        return True
    if not settings.erp_ghi_don:
        # Nút TẠM DỪNG: không gọi ERPNext. Đơn ở nguyên trong hàng chờ.
        return True
    try:
        from agent.erp import bo_day_don

        await bo_day_don.quet_hang_cho()
    except Exception as exc:  # noqa: BLE001 — vòng nền không được chết
        await db.log_event(
            "erp.vong_dong_bo_loi", error=f"{type(exc).__name__}: {exc}"[:200])
    try:
        from agent.erp import dong_bo_van_don

        await dong_bo_van_don.quet_dong_bo_van_don()
    except Exception as exc:  # noqa: BLE001
        await db.log_event(
            "shipping.erp_sync_loop_failed", error=f"{type(exc).__name__}: {exc}"[:200])
    return True


async def vong_dong_bo_loop() -> None:
    """Chạy mãi. Chỉ làm gì khi `ERP_GHI_DON` bật."""
    from agent import db
    from agent.config import settings
    from agent.commerce import kho as _kho_che_do
    from agent.erp import day_don as _day_don

    kho_don = PostgresKhoDon()

    async def _day(don: dict):
        return await _day_don.day_don(
            ma_don=don["ma_don"],
            khach_ten=don["khach_ten"],
            khach_sdt=don["khach_sdt"],
            khach_dia_chi=don["khach_dia_chi"],
            items=don["items"] or [],
            ghi_chu=str(don.get("ghi_chu") or ""),
            _da_dong_bo=True,
        )

    lan = 0
    so_ket_da_bao: int | None = None
    while True:
        lan += 1
        # WP-B-01 / INV-20 / TB-M02: Ở chế độ Single SoR ERPNext B1-Lean, mọi lệnh
        # đơn hàng & kho đi qua durable commands (`vong_doi_soat_thuong_mai_loop`),
        # bảng `ton_kho` PostgreSQL chỉ đọc bảo toàn lịch sử (không đối soát ngầm)
        # và tuyệt đối không kéo trạng thái Delivery Note đè lên vận đơn hãng giao nhận.
        if _kho_che_do.la_che_do_single_sor_erpnext():
            # Đứng yên là chủ ý; IM LẶNG thì không. Đơn luồng cũ còn chờ lúc
            # chuyển chế độ không còn vòng nào đẩy — đếm ngay nhịp đầu (và
            # thưa dần về sau) để chuyện ấy vào nhật ký thay vì nằm im.
            if lan % DEM_DON_CU_KET_MOI_LAN == 1:
                try:
                    so_ket_da_bao = _bao_don_cu_ket(await don_cu_ket_cho_dong_bo(), so_ket_da_bao)
                except Exception as exc:  # noqa: BLE001 — vòng nền không được chết
                    log.warning("Không đếm được đơn luồng cũ kẹt «chờ đồng bộ»: %s",
                                type(exc).__name__)
            await asyncio.sleep(MOI_GIAY)
            continue

        # Chế độ adapter có nhịp riêng và KHÔNG đi tiếp xuống máy trạng thái
        # cũ bên dưới (xem `_nhip_adapter_erpnext`).
        if await _nhip_adapter_erpnext():
            await asyncio.sleep(MOI_GIAY)
            continue

        can_erp = bool(settings.erp_ghi_don) or (
            settings.erp_loai != "tep" and lan % DOI_SOAT_MOI_LAN == 1
        )
        if can_erp:
            try:
                from agent.erp import nha_may as _nm_db

                await _nm_db.dong_bo_neu_can()
            except Exception as exc:  # noqa: BLE001 — hỏng-đóng, không fallback .env
                await db.log_event(
                    "erp.dong_bo_cau_hinh_loi",
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
                await asyncio.sleep(MOI_GIAY)
                continue

        if settings.erp_ghi_don:
            try:
                await quet_mot_luot(kho_don, _day, db.log_event)
            except Exception as exc:  # noqa: BLE001 — vòng nền không được chết
                await db.log_event(
                    "erp.vong_dong_bo_loi",
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )

            # Kéo trạng thái giao hàng NGƯỢC từ ERP về. Không có bước này
            # thì đơn đẩy sang ERP xong là hết đường một chiều: kho xuất
            # hàng mà bên này vẫn thấy `da_chot` mãi mãi.
            try:
                from agent.erp import nha_may as _nm

                nguon = _nm.tao_nguon()
                if hasattr(nguon, "trang_thai_giao"):
                    await keo_trang_thai_giao(
                        await kho_don.don_da_day(),
                        nguon.trang_thai_giao,
                        kho_don.ghi_trang_thai_giao,
                        db.log_event,
                    )
            except Exception as exc:  # noqa: BLE001
                await db.log_event(
                    "erp.keo_trang_thai_loi",
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )

            # GHN đã tạo mã là một giao dịch độc lập. Quét riêng phần ghi
            # vận đơn sang ERP để lỗi ERP không bao giờ gọi tạo GHN lần hai.
            if settings.erp_loai == "erpnext":
                try:
                    from agent.erp.dong_bo_van_don import quet_dong_bo_van_don

                    await quet_dong_bo_van_don(_da_dong_bo=True)
                except Exception as exc:  # noqa: BLE001
                    await db.log_event(
                        "shipping.erp_sync_loop_failed",
                        error=f"{type(exc).__name__}: {exc}"[:200],
                    )

        # Đối soát thưa hơn nhiều lần đẩy đơn: nó quét cả danh mục, và tồn
        # kho lệch là chuyện của giờ chứ không phải của phút.
        if settings.erp_loai != "tep" and lan % DOI_SOAT_MOI_LAN == 1:
            try:
                from agent.commerce import kho as _kho
                from agent.erp import nha_may

                await doi_soat_ton_kho(
                    await _kho.lay_tat_ca(),
                    await hoi_ton_biet_ngung_ban(nha_may.cong()),
                    db.log_event,
                )
            except Exception as exc:  # noqa: BLE001
                await db.log_event(
                    "erp.doi_soat_loi",
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )

        await asyncio.sleep(MOI_GIAY)

"""
Kho hàng — tồn kho thật, thay đổi theo giao dịch.

VẤN ĐỀ TRƯỚC LỚP NÀY
--------------------
`ton_kho` là một con số nằm trong `data/catalog.json`. Agent ĐỌC nó để trả
lời "còn hàng không", nhưng chốt đơn xong thì con số không đổi. Bán một
trăm đơn của sản phẩm còn 19 cái thì nó vẫn báo 19.

Với khách, hậu quả là được xác nhận đơn cho món đã hết. Với doanh nghiệp,
là một cuộc gọi xin lỗi và một đơn huỷ.

TÁCH DỮ LIỆU THAM CHIẾU KHỎI DỮ LIỆU GIAO DỊCH
----------------------------------------------
Tên, giá, thành phần, cách dùng ít đổi và nên nằm trong file — dễ đọc, dễ
sửa, vào được git. Tồn kho thì đổi mỗi lần bán, nên phải nằm trong CSDL nơi
có giao dịch và khoá hàng.

Nên `data/catalog.json` vẫn là nguồn của thông tin sản phẩm, còn số tồn
sống nằm ở bảng `ton_kho` và được chồng lên khi đọc danh mục.

MỌI THAY ĐỔI ĐỀU ĐƯỢC GHI LẠI
-----------------------------
Bảng `kho_bien_dong` ghi từng lần cộng trừ kèm lý do và mã đơn. Không có
sổ này thì khi tồn kho lệch với thực tế, không ai truy được lệch từ đâu —
và tồn kho LUÔN lệch, đó là chuyện thường ngày của mọi kho hàng.
"""
from __future__ import annotations

from .. import db

# Dưới mức này thì cảnh báo trên dashboard. Không phải con số khoa học —
# nó là "đủ để kịp nhập thêm trước khi hết", và mỗi ngành một khác.
NGUONG_SAP_HET = 10


async def dong_bo_tu_danh_muc(san_pham: list[dict]) -> int:
    """
    Nạp tồn kho ban đầu từ danh mục. Chạy một lần khi khởi động.

    KHÔNG ghi đè số đang có: file danh mục là ảnh chụp lúc viết ra, còn
    bảng này là số sống. Ghi đè là xoá sạch lịch sử bán hàng.
    """
    them = 0
    for sp in san_pham:
        ma = sp.get("ma")
        if not ma:
            continue
        r = await db.fetchrow(
            "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, $2) "
            "ON CONFLICT (ma) DO NOTHING RETURNING ma",
            ma, int(sp.get("ton_kho") or 0),
        )
        if r:
            them += 1
    return them


async def lay_tat_ca() -> dict[str, int]:
    """Số tồn sống của mọi mã, để chồng lên danh mục khi đọc."""
    rows = await db.fetch("SELECT ma, so_luong FROM ton_kho")
    return {r["ma"]: int(r["so_luong"]) for r in rows}


async def lay(ma: str) -> int | None:
    r = await db.fetchrow("SELECT so_luong FROM ton_kho WHERE ma = $1", ma)
    return int(r["so_luong"]) if r else None


async def giu_hang(items: list[dict], ma_don: str) -> tuple[bool, str]:
    """
    Trừ kho cho một đơn. Trả (thành công, lý do nếu hỏng).

    NGUYÊN TỬ VÀ CÓ KHOÁ HÀNG. Hai khách cùng chốt món cuối cùng trong một
    giây là chuyện có thật; không khoá thì cả hai đều được xác nhận và một
    người sẽ nhận cuộc gọi xin lỗi.

    Trừ được HẾT hoặc KHÔNG TRỪ GÌ. Trừ một nửa rồi hết hàng ở món thứ ba
    là để lại một đơn dở dang và một kho sai số.
    """
    if not items:
        return True, ""

    # GỘP THEO MÃ trước khi kiểm và trừ. Hai dòng cùng mã (khách gọi một
    # món hai lần, hoặc hai tên gần nhau khớp cùng một sản phẩm) mà kiểm
    # riêng từng dòng thì dòng nào cũng "đủ", rồi UPDATE thứ hai đâm vào
    # CHECK so_luong >= 0 và NÉM LỖI — đơn đã INSERT nằm lại mà kho không
    # trừ (rà soát 11.2026). Gộp lại thì "không đủ" là một câu trả lời
    # bình thường, không phải một ngoại lệ.
    gop: dict[str, int] = {}
    ten_cua: dict[str, str] = {}
    for it in items:
        ma, sl = it.get("ma"), int(it.get("so_luong") or 1)
        if not ma:
            continue
        gop[ma] = gop.get(ma, 0) + sl
        ten_cua.setdefault(ma, str(it.get("ten") or ma))

    async with db.pool().acquire() as conn:
        async with conn.transaction():
            # Khoá theo thứ tự mã cố định: hai đơn cùng chứa A và B mà khoá
            # ngược thứ tự nhau là deadlock.
            for ma in sorted(gop):
                sl = gop[ma]
                # FOR UPDATE khoá đúng dòng này tới hết giao dịch.
                row = await conn.fetchrow(
                    "SELECT so_luong FROM ton_kho WHERE ma = $1 FOR UPDATE", ma
                )
                if row is None:
                    return False, f"Mã {ma} không có trong kho."
                con = int(row["so_luong"])
                if con < sl:
                    ten = ten_cua[ma]
                    return False, (
                        f"{ten} chỉ còn {con} sản phẩm, không đủ {sl}."
                        if con else f"{ten} đã hết hàng."
                    )

            # Tới đây là chắc chắn đủ cả lô -> mới trừ.
            for ma in sorted(gop):
                sl = gop[ma]
                await conn.execute(
                    "UPDATE ton_kho SET so_luong = so_luong - $2, cap_nhat_luc = now() "
                    "WHERE ma = $1", ma, sl,
                )
                await conn.execute(
                    "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ma_don) "
                    "VALUES ($1, $2, 'ban', $3)", ma, -sl, ma_don,
                )
    return True, ""


# Mọi lý do CỘNG HÀNG LẠI vào kho. Thêm lý do mới mà quên khai ở đây vẫn an
# toàn: `tra_hang` luôn gộp thêm `ly_do` của chính lời gọi vào tập này.
LY_DO_HOAN = frozenset({"huy_don", "hoan_hang", "erp_tu_choi"})
# Mọi lý do GIỮ hàng cho một đơn — `tra_hang` hoàn số RÒNG của chúng.
# `sua_don` KHÔNG được nằm trong LY_DO_HOAN: nó không phải một lần hoàn, và
# xếp nhầm vào đó là một lần sửa đơn chặn luôn việc trả kho khi huỷ.
LY_DO_GIU = frozenset({"ban", "sua_don"})


async def dieu_chinh_theo_sua_don(ma_don: str, thay_doi: dict[str, int]) -> tuple[bool, str]:
    """
    Giữ thêm / trả bớt hàng khi một đơn ĐÃ GIỮ HÀNG được sửa số lượng.

    `thay_doi[ma]` = số lượng MỚI − số lượng CŨ: dương là giữ thêm (phải đủ
    hàng), âm là trả bớt. Ghi sổ `sua_don` cùng `ma_don`, để `tra_hang` lúc
    huỷ hoàn đúng số ròng — cùng một sổ với lúc lên đơn, không phải sổ riêng.

    Nguyên tử như `giu_hang`: thiếu một mã thì KHÔNG đổi mã nào. Đơn đã
    hoàn kho (huỷ/hoàn hàng) thì từ chối: giữ thêm cho một đơn đã trả kho là
    trừ hàng của một đơn không còn sống.
    """
    gop = {str(ma): int(sl) for ma, sl in thay_doi.items() if ma and int(sl) != 0}
    if not gop:
        return True, ""
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            # Cùng khoá với `tra_hang`: huỷ đơn và sửa đơn chạy đè nhau thì một
            # bên phải chờ bên kia, không được cùng thấy "chưa hoàn".
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('tra_hang:' || $1))", ma_don)
            if await conn.fetchrow(
                "SELECT 1 FROM kho_bien_dong WHERE ma_don = $1 AND ly_do = ANY($2::text[]) LIMIT 1",
                ma_don, sorted(LY_DO_HOAN),
            ):
                return False, f"Đơn {ma_don} đã trả hàng về kho — không giữ thêm được."
            for ma in sorted(gop):
                row = await conn.fetchrow(
                    "SELECT so_luong FROM ton_kho WHERE ma = $1 FOR UPDATE", ma)
                if row is None:
                    return False, f"Mã {ma} không có trong kho."
                if gop[ma] > 0 and int(row["so_luong"]) < gop[ma]:
                    con = int(row["so_luong"])
                    return False, (f"{ma} chỉ còn {con} sản phẩm, không đủ giữ thêm {gop[ma]}."
                                   if con else f"{ma} đã hết hàng.")
            for ma in sorted(gop):
                await conn.execute(
                    "UPDATE ton_kho SET so_luong = so_luong - $2, cap_nhat_luc = now() "
                    "WHERE ma = $1", ma, gop[ma])
                await conn.execute(
                    "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ma_don) "
                    "VALUES ($1, $2, 'sua_don', $3)", ma, -gop[ma], ma_don)
    return True, ""


async def tra_hang(ma_don: str, ly_do: str = "huy_don") -> int:
    """
    Trả lại kho khi đơn bị huỷ.

    Đọc từ sổ biến động chứ không đọc từ đơn: sổ là thứ ghi CHÍNH XÁC đã
    trừ bao nhiêu. Đơn có thể đã bị sửa, sổ thì không.

    Không trả trùng: mỗi lần bán chỉ được hoàn đúng một lần — với MỌI lý do
    hoàn cộng lại, không phải mỗi lý do một lần. Bản trước chặn trùng theo
    từng `ly_do`: shop huỷ đơn (huy_don) rồi GHTK báo hàng về (hoan_hang) là
    cộng kho HAI lần, kho báo có hàng trong khi kệ trống (rà soát 28.10.2026).
    Kiểm trong giao dịch, có khoá theo mã đơn: hai webhook tới cùng lúc không
    được cùng thấy "chưa hoàn".
    """
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('tra_hang:' || $1))", ma_don)
            da_hoan = await conn.fetchrow(
                "SELECT 1 FROM kho_bien_dong WHERE ma_don = $1 AND ly_do = ANY($2::text[]) LIMIT 1",
                ma_don, sorted(LY_DO_HOAN | {ly_do}),
            )
            if da_hoan:
                return 0
            # Trả theo số RÒNG của `ban` và `sua_don` (dòng sửa đơn: âm = giữ
            # thêm, dương = đã trả bớt). Chỉ đọc `ban` thì đơn 1 chai sửa lên 3
            # rồi huỷ chỉ trả 1 — kho mất 2 chai vĩnh viễn; đơn 3 sửa xuống 1
            # rồi huỷ trả 3 — kho thừa 2 chai không có trên kệ.
            ban = await conn.fetch(
                "SELECT ma, -SUM(thay_doi)::int AS thay_doi FROM kho_bien_dong "
                "WHERE ma_don = $1 AND ly_do = ANY($2::text[]) "
                "GROUP BY ma HAVING SUM(thay_doi) < 0 ORDER BY ma",
                ma_don, sorted(LY_DO_GIU),
            )
            if not ban:
                return 0
            for b in ban:
                sl = abs(int(b["thay_doi"]))
                await conn.execute(
                    "UPDATE ton_kho SET so_luong = so_luong + $2, cap_nhat_luc = now() "
                    "WHERE ma = $1", b["ma"], sl,
                )
                await conn.execute(
                    "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ma_don) "
                    "VALUES ($1, $2, $3, $4)", b["ma"], sl, ly_do, ma_don,
                )
    return len(ban)


async def nhap_hang(ma: str, so_luong: int, ghi_chu: str = "") -> dict:
    """Nhập thêm hàng. Người vận hành bấm trên dashboard."""
    so_luong = int(so_luong)
    if so_luong <= 0:
        raise ValueError("Số lượng nhập phải lớn hơn 0")

    # Cộng kho và ghi sổ trong CÙNG giao dịch. Tách hai câu thì lỗi ở câu
    # thứ hai để lại kho đã cộng mà sổ không có dòng nào — đúng loại lệch
    # mà sổ biến động sinh ra để truy.
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "UPDATE ton_kho SET so_luong = so_luong + $2, cap_nhat_luc = now() "
                "WHERE ma = $1 RETURNING ma, so_luong", ma, so_luong,
            )
            if row is None:
                raise LookupError(f"Không có mã {ma} trong kho")
            await conn.execute(
                "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ghi_chu) "
                "VALUES ($1, $2, 'nhap', $3)", ma, so_luong, ghi_chu,
            )
    return {"ma": row["ma"], "ton_moi": int(row["so_luong"])}


async def dieu_chinh(ma: str, so_luong_moi: int, ly_do: str) -> dict:
    """
    Kiểm kê: đặt lại số tồn về đúng thực tế đếm được.

    Kho LUÔN lệch — vỡ, mất, đếm sai. Cần một đường sửa hợp lệ, và đường
    đó phải ghi sổ như mọi thay đổi khác, kèm lý do bắt buộc.
    """
    if not ly_do.strip():
        raise ValueError("Điều chỉnh kho bắt buộc phải có lý do")

    # Đọc số cũ VÀ ghi số mới dưới cùng một khoá dòng. Bản trước đọc rồi
    # mới ghi, ngoài giao dịch: một đơn bán chen vào giữa thì `lech` ghi sổ
    # sai đúng bằng số vừa bán, và sổ không còn cộng ra số tồn.
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            r = await conn.fetchrow(
                "SELECT so_luong FROM ton_kho WHERE ma = $1 FOR UPDATE", ma
            )
            if r is None:
                raise LookupError(f"Không có mã {ma} trong kho")
            cu = int(r["so_luong"])
            lech = int(so_luong_moi) - cu
            await conn.execute(
                "UPDATE ton_kho SET so_luong = $2, cap_nhat_luc = now() WHERE ma = $1",
                ma, int(so_luong_moi),
            )
            await conn.execute(
                "INSERT INTO kho_bien_dong (ma, thay_doi, ly_do, ghi_chu) "
                "VALUES ($1, $2, 'kiem_ke', $3)", ma, lech, ly_do,
            )
    return {"ma": ma, "cu": cu, "moi": int(so_luong_moi), "lech": lech}


async def sap_het(nguong: int = NGUONG_SAP_HET) -> list[dict]:
    return await db.fetch(
        "SELECT ma, so_luong FROM ton_kho WHERE so_luong <= $1 ORDER BY so_luong",
        nguong,
    )


async def so_bien_dong(ma: str = "", limit: int = 50) -> list[dict]:
    sql = "SELECT ma, thay_doi, ly_do, ma_don, ghi_chu, luc FROM kho_bien_dong "
    args: list = []
    if ma:
        sql += "WHERE ma = $1 "
        args.append(ma)
    sql += f"ORDER BY luc DESC LIMIT ${len(args) + 1}"
    args.append(min(limit, 200))
    rows = await db.fetch(sql, *args)
    for r in rows:
        r["luc"] = r["luc"].isoformat()
        r["thay_doi"] = int(r["thay_doi"])
    return rows

"""
Đọc vai trò, quyền và ghi lịch sử phân quyền — luôn trên kết nối của nơi gọi.

Nhận `conn` chứ không tự mở kết nối: phép kiểm "còn ai giữ quyền sống còn"
chỉ đúng khi chạy TRONG giao dịch đang đổi vai trò. Đọc trước rồi ghi sau thì
hai quản trị cùng gỡ của nhau là không còn ai vào được.
"""
from __future__ import annotations

from typing import Any

from agent.security.quyen import QUYEN, QUYEN_NHAY_CAM


# Quyền mà nếu mất người cuối cùng giữ nó thì không ai sửa lại được.
QUYEN_SONG_CON = "nguoi_dung.sua"


async def quyen_cua_vai_tro(conn, ids, *, chi_dang_dung: bool = False) -> set[str]:
    """
    Tập quyền của các vai trò — "Quản trị" dựng sẵn = toàn bộ.

    `chi_dang_dung=False` (mặc định) tính cả vai trò đã ngừng dùng: dùng khi
    xét NỘI DUNG vai trò (ai được sửa, ngừng, dùng lại nó). Vai trò ngừng
    dùng vẫn có thể được dùng lại, nên người yếu hơn không được đụng vào nó
    — không thì đó là chỗ "đậu" một vai trò mạnh để bật lên sau.
    """
    ids = list(ids)
    if not ids:
        return set()
    if await conn.fetchval(
        "SELECT bool_or(he_thong AND ten = 'Quản trị') FROM vai_tro "
        "WHERE id = ANY($1::uuid[]) AND (dang_dung OR NOT $2::bool)",
        ids, chi_dang_dung):
        return set(QUYEN)
    rows = await conn.fetch(
        "SELECT DISTINCT vq.quyen FROM vai_tro_quyen vq "
        "JOIN vai_tro vt ON vt.id = vq.vai_tro_id "
        "WHERE vq.vai_tro_id = ANY($1::uuid[]) AND (vt.dang_dung OR NOT $2::bool)",
        ids, chi_dang_dung)
    return {r["quyen"] for r in rows} & set(QUYEN)


async def quyen_cua_nguoi(conn, nguoi_dung_id) -> set[str]:
    """Quyền HIỆU LỰC của một người: hợp quyền các vai trò ĐANG DÙNG."""
    ids = [r["vai_tro_id"] for r in await conn.fetch(
        "SELECT vai_tro_id FROM nguoi_dung_vai_tro WHERE nguoi_dung_id = $1",
        nguoi_dung_id)]
    return await quyen_cua_vai_tro(conn, ids, chi_dang_dung=True)


async def vai_tro_nhay_cam_cua(conn, nguoi_dung_id) -> dict[str, list[str]]:
    """
    Vai trò ĐANG DÙNG của một người -> các quyền NHẠY CẢM nó cấp (SEC-13-01).

    Theo VAI TRÒ chứ không chỉ theo quyền: người mở khoá cần biết phải gỡ
    vai trò nào ("Quản trị") trước khi mở, không phải đọc lại 10 mã quyền.
    Vai trò ngừng dùng không cấp gì nên không tính — cảnh báo về thứ không
    có hiệu lực là dạy người ta bấm qua cảnh báo.
    """
    rows = await conn.fetch(
        "SELECT vt.id, vt.ten FROM nguoi_dung_vai_tro x "
        "JOIN vai_tro vt ON vt.id = x.vai_tro_id "
        "WHERE x.nguoi_dung_id = $1 AND vt.dang_dung ORDER BY vt.ten",
        nguoi_dung_id)
    ra: dict[str, list[str]] = {}
    for r in rows:
        nc = await quyen_cua_vai_tro(conn, [r["id"]], chi_dang_dung=True)
        nc &= set(QUYEN_NHAY_CAM)
        if nc:
            ra[r["ten"]] = sorted(nc)
    return ra


async def ghi_lich_su(conn, loai: str, *, nguoi: dict, ref_id=None, **chi_tiet) -> None:
    """
    Ghi một dòng lịch sử nhân sự/phân quyền BẰNG KẾT NỐI CỦA GIAO DỊCH.

    Không nuốt lỗi — xem đầu tệp. Hỏng ở đây thì giao dịch rollback và thao
    tác báo lỗi, thay vì một lần đổi quyền không ai truy được.
    """
    await conn.execute(
        "INSERT INTO events (kind, actor, ref_id, detail) VALUES ($1,$2,$3,$4)",
        loai, nguoi.get("ten_dang_nhap", "?"), ref_id, chi_tiet,
    )


async def _con_nguoi_giu_quyen_song_con(conn) -> bool:
    return bool(await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM nguoi_dung_vai_tro ndvt "
        "JOIN vai_tro vt ON vt.id = ndvt.vai_tro_id AND vt.dang_dung "
        "JOIN nguoi_dung nd ON nd.id = ndvt.nguoi_dung_id "
        "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
        "WHERE nd.khoa = false "
        "  AND (vq.quyen = $1 OR (vt.he_thong AND vt.ten = 'Quản trị')))",
        QUYEN_SONG_CON,
    ))


async def _anh_vai_tro(conn, vai_tro_id) -> dict[str, Any]:
    """Ảnh chụp một vai trò cho lịch sử: tên, mô tả, quyền (đã lọc danh mục)."""
    vt = await conn.fetchrow(
        "SELECT ten, mo_ta FROM vai_tro WHERE id = $1", vai_tro_id)
    return {"ten": vt["ten"] if vt else "", "mo_ta": vt["mo_ta"] if vt else "",
            "quyen": sorted(await quyen_cua_vai_tro(conn, [vai_tro_id]))}


async def _ten_vai_tro_cua(conn, nguoi_dung_id) -> list[str]:
    return [r["ten"] for r in await conn.fetch(
        "SELECT vt.ten FROM nguoi_dung_vai_tro x "
        "JOIN vai_tro vt ON vt.id = x.vai_tro_id "
        "WHERE x.nguoi_dung_id = $1 ORDER BY vt.ten", nguoi_dung_id)]

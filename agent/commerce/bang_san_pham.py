"""
Danh mục sản phẩm của cửa hàng trong PostgreSQL — NGUỒN DUY NHẤT của tên, giá và
phần tư vấn khi cửa hàng không lấy hàng từ ERPNext.

BA TRẠNG THÁI, KHÔNG CÓ TRẠNG THÁI THỨ TƯ
----------------------------------------
- Bảng `danh_muc_nha` có dòng: hàng thật, chỉ đọc CSDL. Tệp `catalog.json` còn
  trên đĩa cũng KHÔNG được ngó tới: hai nơi cùng nói giá thì sớm muộn lệch.
- Chưa có dòng, mà `catalog.json` là hàng thật (không cờ `du_lieu_mau`): cửa hàng
  vừa lên từ bản cũ. Chuyển sang CSDL ngay ở lần đọc này, đúng một lần.
- Chưa có dòng, không có tệp thật: dùng hàng mẫu để máy vừa cài chạy được ngay.

CSDL lỗi thì NÉM, không lui về hàng mẫu: lui là AI chào khách những món cửa hàng
không bán, bằng giá không ai đặt.

Module lá: chỉ phụ thuộc `db` và `config`, để cả `agent/erp` lẫn miền thương mại
cùng đọc được mà không thành vòng phụ thuộc.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from agent import db
from agent.config import ROOT

CATALOG_PATH = ROOT / "data" / "catalog.json"
CATALOG_MAU = ROOT / "data" / "catalog.example.json"
_KHOA = "danh_muc_nha"
# Cột riêng của bảng; mọi trường khác của sản phẩm nằm trong `thong_tin`.
_COT = ("ma", "ten", "gia", "ngung_ban")

log = logging.getLogger(__name__)
_ten_da_biet: str | None = None


def ten_da_biet() -> str | None:
    """Tên cửa hàng ở lần đọc danh mục gần nhất của tiến trình này; None nếu chưa đọc lần nào."""
    return _ten_da_biet


def doc_tep() -> dict:
    """Danh mục trong TỆP: `catalog.json` nếu có, không thì hàng mẫu. Chỉ dùng khi CSDL chưa có danh mục."""
    tep = CATALOG_PATH if CATALOG_PATH.exists() else CATALOG_MAU
    if not tep.exists():
        return {"du_lieu_mau": True, "san_pham": [], "don_hang": []}
    try:
        d = json.loads(tep.read_text(encoding="utf-8"))
    except OSError as exc:
        # Cùng một loại lỗi với tệp hỏng: tách khỏi OSError của việc nối CSDL.
        raise ValueError(f"không mở được {tep.name}: {type(exc).__name__}") from exc
    if not isinstance(d, dict) or not isinstance(d.get("san_pham"), list):
        # Không coi là danh mục rỗng: rỗng nghĩa là "cửa hàng không có hàng".
        raise ValueError(f"{tep.name} thiếu danh sách san_pham")
    if tep == CATALOG_MAU:
        d["du_lieu_mau"] = True
    return d


def _tu_dong(r: Any) -> dict:
    return {**r["thong_tin"], "ma": r["ma"], "ten": r["ten"], "gia": r["gia"]}


async def _doc_bang(conn: Any = None) -> dict | None:
    """Danh mục thật trong CSDL, None nếu cửa hàng chưa có."""
    # MỘT câu lệnh: đọc dòng cửa hàng và sản phẩm bằng hai câu thì lượt thêm món
    # đầu tiên chen vào giữa cho ra "đã có hàng thật, mà không có món nào".
    sql = ("SELECT c.thuong_hieu, s.ma, s.ten, s.gia, s.ngung_ban, s.thong_tin "
           "FROM danh_muc_nha c LEFT JOIN san_pham_nha s ON true ORDER BY s.thu_tu")
    rows = await (conn.fetch(sql) if conn is not None else db.fetch(sql))
    if not rows:
        return None
    co = [r for r in rows if r["ma"] is not None]
    return {"thuong_hieu": rows[0]["thuong_hieu"], "don_hang": [],
            "san_pham": [_tu_dong(r) for r in co if not r["ngung_ban"]],
            "ngung_ban": [_tu_dong(r) for r in co if r["ngung_ban"]]}


async def doc(conn: Any = None) -> dict:
    """
    Danh mục đang dùng: `thuong_hieu`, `san_pham` (đang bán), `ngung_ban`.

    Có cờ `du_lieu_mau: True` khi đó là hàng mẫu đi kèm phần mềm.
    """
    global _ten_da_biet
    d = await _doc_bang(conn)
    if d is None:
        tep = doc_tep()
        if tep.get("du_lieu_mau") is True:
            d = tep
        else:
            if conn is not None:
                await _nhap_tep(conn, tep)
            else:
                async with db.pool().acquire() as moi, moi.transaction():
                    await khoa_ghi(moi)
                    await _nhap_tep(moi, tep)
            d = await _doc_bang(conn) or tep
    _ten_da_biet = str(d.get("thuong_hieu") or "")
    return d


async def nap_ten() -> None:
    """
    Đọc lại tên cửa hàng cho tiến trình này; hỏng thì giữ tên đã biết.

    Tên không đáng để làm hỏng một lượt trả lời khách, nhưng lỗi phải để lại dấu.
    """
    try:
        await doc()
    except Exception as exc:  # noqa: BLE001
        log.warning("Chưa đọc được tên cửa hàng: %s", type(exc).__name__)


# ------------------------------------------------------------------ ghi

async def khoa_ghi(conn: Any) -> None:
    """
    Xếp hàng mọi lượt ghi danh mục tới hết giao dịch.

    Mã tự sinh, chặn trùng tên và "món thật đầu tiên thay hàng mẫu" đều là
    đọc-rồi-ghi trên CẢ danh mục, nên khoá từng dòng không đủ.
    """
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", _KHOA)


async def dat_cua_hang(conn: Any, thuong_hieu: str | None, nguon: str) -> None:
    """Đánh dấu cửa hàng đã có hàng thật. `thuong_hieu=None` thì giữ tên đang có."""
    await conn.execute(
        "INSERT INTO danh_muc_nha (thuong_hieu, nguon) VALUES (COALESCE($1, ''), $2) "
        "ON CONFLICT (mot_dong) DO UPDATE SET "
        "thuong_hieu = COALESCE($1, danh_muc_nha.thuong_hieu), sua_luc = now()",
        thuong_hieu, nguon)


async def ghi(conn: Any, sp: dict, *, ngung_ban: bool = False) -> None:
    """Thêm hoặc thay một sản phẩm. Trường lạ được giữ nguyên trong `thong_tin`."""
    await conn.execute(
        "INSERT INTO san_pham_nha (ma, ten, gia, ngung_ban, thong_tin) VALUES ($1,$2,$3,$4,$5) "
        "ON CONFLICT (ma) DO UPDATE SET ten = EXCLUDED.ten, gia = EXCLUDED.gia, "
        "ngung_ban = EXCLUDED.ngung_ban, thong_tin = EXCLUDED.thong_tin, sua_luc = now()",
        str(sp["ma"]), str(sp.get("ten") or ""), sp.get("gia"), ngung_ban,
        {k: v for k, v in sp.items() if k not in _COT})


def _doc_gia(tho: Any) -> int | None:
    """Giá nguyên không âm, None nếu để trống. Ném nếu không chắc: làm tròn hộ là bịa một mức giá."""
    if tho is None or tho == "":
        return None
    gia = int(tho)
    if isinstance(tho, bool) or gia < 0 or (isinstance(tho, float) and gia != tho):
        raise ValueError(tho)
    return gia


async def thay_toan_bo(conn: Any, d: dict, nguon: str) -> tuple[int, list[str]]:
    """
    Thay cả danh mục bằng `d`. Trả (số món đã ghi, những chỗ phải bỏ hoặc để trống).

    Một món sai không được chặn cả danh mục: cửa hàng lên bản mới mà ngừng bán hết
    vì một ô giá ghi "liên hệ" là hỏng nặng hơn chính ô ấy. Giá không đọc được thì
    để trống (AI không đưa món chưa biết giá ra), và nơi gọi phải nói ra danh sách này.
    """
    await conn.execute("DELETE FROM san_pham_nha")
    await dat_cua_hang(conn, str(d.get("thuong_hieu") or ""), nguon)
    da_co: set[str] = set()
    sai: list[str] = []
    tat_ca = [(sp, False) for sp in d["san_pham"]] + [(sp, True) for sp in d.get("ngung_ban") or []]
    for sp, ngung in tat_ca:
        if not isinstance(sp, dict):
            sai.append(f"bỏ một dòng không phải sản phẩm: {str(sp)[:40]!r}")
            continue
        ma = str(sp.get("ma") or "").strip()
        if not ma or ma in da_co:
            sai.append(f"bỏ món {sp.get('ten')!r}: mã {'trùng ' + ma if ma else 'trống'}")
            continue
        da_co.add(ma)
        moi = {**sp, "ma": ma}
        try:
            moi["gia"] = _doc_gia(sp.get("gia"))
        except (TypeError, ValueError, OverflowError):
            moi.update(gia=None, gia_khong_doc_duoc=str(sp["gia"]))
            sai.append(f"{ma}: giá không đọc được {sp['gia']!r}, để trống")
        await ghi(conn, moi, ngung_ban=ngung or bool(sp.get("ngung_ban")))
    return len(da_co), sai


async def _nhap_tep(conn: Any, d: dict) -> None:
    """Chuyển `catalog.json` của bản cũ sang CSDL. Tệp để nguyên trên đĩa làm bản đối chiếu."""
    # Hỏi lại SAU khoá: hai tiến trình cùng khởi động đều thấy bảng trống.
    if await conn.fetchrow("SELECT 1 FROM danh_muc_nha") is not None:
        return
    so, sai = await thay_toan_bo(conn, d, "catalog.json")
    if sai:
        log.warning("Chuyển danh mục sang CSDL, có %d chỗ cần xem lại: %s", len(sai), "; ".join(sai))
    await db.log_event("danh_muc.chuyen_tu_tep", conn=conn, so_san_pham=so, can_xem_lai=sai[:50])

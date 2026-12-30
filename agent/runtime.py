"""
Trạng thái vận hành thay đổi được lúc chạy — không cần khởi động lại.

`enabled = False` là công tắc ngắt: mọi tin nhắn chuyển thẳng cho người.
Doanh nghiệp sẽ hỏi về nút này trước khi hỏi bất cứ điều gì khác.

VÌ SAO POSTGRESQL LÀ NGUỒN CHÍNH THỨC GIỮA CÁC TIẾN TRÌNH
---------------------------------------------------------
`STATE` vẫn được giữ trong RAM làm bản đệm và để các hàm đọc đồng bộ
(`enabled()`, `mode()`) dùng lại trong cùng lượt xử lý mà không hỏi CSDL ở
mọi hàm nhỏ. Tuy nhiên khi triển khai nhiều tiến trình (API + Worker hoặc
nhiều worker uvicorn), chỉ gọi `nap()` một lần lúc khởi động khiến tiến trình
B giữ giá trị `STATE` cũ trong RAM sau khi tiến trình A đã đổi cấu hình.

Bản AI-Đ2.1 dùng bảng `cau_hinh_agent` trong PostgreSQL làm nguồn chính thức:
- `dong_bo()` đọc lại toàn bộ `KHOA_BEN_VUNG` từ CSDL và NÉM LỖI khi đọc thất
  bại, để điểm kiểm tra quyền hoạt động AI xử lý hỏng-đóng (không tin giá trị
  `enabled=True` cũ trong RAM).
- `nap()` bọc `dong_bo()` và không ném lỗi (giữ hành vi khởi động khi chưa
  migrate và cho các màn hình đọc tổng quan).
- `luu()` chỉ ghi các khoá được truyền lên rồi gọi `dong_bo()` để hợp nhất
  trạng thái từ các tiến trình khác vào RAM và kết quả trả về.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from agent import db
from agent.config import settings

logger = logging.getLogger(__name__)

# Các callback đăng ký một chiều khi bật AI toàn cục (vd. tin_tu_dong hủy job
# `ttd:*` đang chờ gửi trong outbox) để tránh vòng phụ thuộc runtime <-> nghiệp vụ.
_khi_bat_ai: dict[str, Callable[[], Awaitable[Any]]] = {}


def dang_ky_khi_bat_ai(ten: str, ham: Callable[[], Awaitable[Any]]) -> None:
    _khi_bat_ai[ten] = ham

# Khoá nào được phép ghi xuống CSDL và nạp lên lại.
KHOA_BEN_VUNG = (
    "enabled",
    "mode",
    "confidence_floor",
    "max_cost_per_conversation",
    "tran_chi_phi_ngay_usd",
    "phong_thu_tran_ngay_usd",
)

STATE: dict[str, object] = {
    "enabled": settings.agent_enabled,
    "mode": settings.agent_mode,               # assist | auto
    "confidence_floor": settings.confidence_floor,
    "max_cost_per_conversation": settings.max_cost_per_conversation,
    "tran_chi_phi_ngay_usd": settings.tran_chi_phi_ngay_usd,
    "phong_thu_tran_ngay_usd": settings.phong_thu_tran_ngay_usd,
}

# Giá trị mặc định, chụp lại TRƯỚC khi nạp từ CSDL. Dashboard hiện nó cạnh
# giá trị đang dùng để người vận hành biết mình đã lệch khỏi mặc định bao
# nhiêu — và biết đường quay về.
MAC_DINH: dict[str, object] = dict(STATE)

_DB_FETCH_GOC = db.fetch
_DB_POOL_GOC = db.pool

# Giá trị gần nhất đọc từ `cau_hinh_agent` theo từng pool kết nối.
# Dùng để đưa khoá về `MAC_DINH` khi tiến trình khác gọi `dat_lai_mac_dinh()`
# xoá dòng trong CSDL, đồng thời không ghi đè các kiểm thử cô lập sửa trực
# tiếp `runtime.STATE` trong RAM trên một CSDL trống.
_GIA_TRI_CSDL: dict[str, object] = {}
# Giữ CHÍNH ĐỐI TƯỢNG, không giữ `id()` của nó: pool cũ bị dọn thì pool mới có
# thể nhận đúng địa chỉ ô nhớ ấy, và cấu hình của CSDL cũ ở lại, lúc có lúc không.
_CHUA_THAY_POOL = object()
_POOL_DA_THAY: object = _CHUA_THAY_POOL


def enabled() -> bool:
    return bool(STATE["enabled"])


def mode() -> str:
    return str(STATE["mode"])


def update(**fields) -> dict:
    """Đổi trong bộ nhớ. KHÔNG ghi CSDL — dùng `luu()` cho đường có ghi."""
    allowed = set(STATE)
    for k, v in fields.items():
        if k in allowed and v is not None:
            STATE[k] = v
    return dict(STATE)


def co_nguon_csdl() -> bool:
    """
    Có pool Postgres đã khởi tạo hoặc lớp `db` đang được giả lập để đọc CSDL.

    Trong mọi tiến trình vận hành thật (`lifespan` gọi `db.init_db()` trước khi
    nhận lưu lượng), hàm luôn trả `True` kể cả khi Postgres gặp lỗi sau đó.
    """
    return (
        getattr(db, "_pool", None) is not None
        or db.fetch is not _DB_FETCH_GOC
        or db.pool is not _DB_POOL_GOC
    )


def _giai_ma(gt: object) -> object:
    if isinstance(gt, str):
        # Hai dạng cùng tồn tại trong CSDL: dòng cũ ghi mã hoá hai lần
        # ('"auto"' — loads ra "auto"), dòng mới là chuỗi thường ("auto" —
        # loads ném ValueError). Ném thì GIỮ NGUYÊN chuỗi, không bỏ qua:
        # bỏ qua là `mode` lặng lẽ quay về mặc định sau mỗi lần khởi động.
        try:
            return json.loads(gt)
        except ValueError:
            return gt
    return gt


def _ap_dung_dong_csdl(rows: list[dict]) -> dict[str, object]:
    global _POOL_DA_THAY
    pool_hien_tai = getattr(db, "_pool", None)
    if _POOL_DA_THAY is not _CHUA_THAY_POOL and _POOL_DA_THAY is not pool_hien_tai:
        # Sang pool mới (vd. CSDL kiểm thử mới trong cùng tiến trình pytest):
        # xoá dấu vết giá trị cũ để không nhầm với việc xoá dòng trong CSDL mới.
        _GIA_TRI_CSDL.clear()
    _POOL_DA_THAY = pool_hien_tai

    tu_db: dict[str, object] = {}
    for r in rows:
        khoa = r["khoa"]
        if khoa not in KHOA_BEN_VUNG:
            continue
        tu_db[khoa] = _giai_ma(r["gia_tri"])

    for k in KHOA_BEN_VUNG:
        if k in tu_db:
            STATE[k] = tu_db[k]
            _GIA_TRI_CSDL[k] = tu_db[k]
        elif k in _GIA_TRI_CSDL:
            if STATE.get(k) == _GIA_TRI_CSDL[k]:
                STATE[k] = MAC_DINH[k]
            _GIA_TRI_CSDL.pop(k, None)

    return dict(STATE)


async def dong_bo() -> dict[str, object]:
    """
    Đọc lại các khoá bền vững từ `cau_hinh_agent` (PostgreSQL là nguồn chính).

    Không nuốt lỗi đọc CSDL: các điểm quyết định quyền hoạt động AI phải bắt
    ngoại lệ và xử lý hỏng-đóng thay vì tin giá trị cũ trong RAM.
    """
    rows = await db.fetch(
        "SELECT khoa, gia_tri FROM cau_hinh_agent WHERE khoa = ANY($1)",
        list(KHOA_BEN_VUNG),
    )
    return _ap_dung_dong_csdl(rows)


async def nap() -> dict:
    """
    Nạp cấu hình đã lưu từ CSDL, không ném lỗi khi CSDL chưa sẵn sàng.

    CSDL chưa migrate thì giữ nguyên mặc định và đi tiếp: máy vừa clone phải
    chạy được, và một bảng chưa có không phải lý do để agent không khởi động.
    """
    try:
        return await dong_bo()
    except Exception:  # noqa: BLE001
        return dict(STATE)


async def luu(fields: dict, *, boi: str = "staff") -> dict:
    """
    Đổi VÀ ghi xuống CSDL, chỉ chạm đúng các khoá có trong `fields`.

    Ghi trước, đồng bộ lại toàn bộ `KHOA_BEN_VUNG` từ CSDL sau. Nếu ghi hỏng,
    ngoại lệ nổi lên và RAM không đổi. Nếu hai tiến trình cùng cập nhật các
    khoá khác nhau, từng khoá nằm ở dòng riêng trong `cau_hinh_agent` nên
    không ghi đè nhau, và `dong_bo()` hợp nhất thay đổi của tiến trình khác
    vào RAM cũng như giá trị trả về.
    """
    ghi = {k: v for k, v in fields.items()
           if k in KHOA_BEN_VUNG and v is not None}
    for k, v in ghi.items():
        await db.execute(
            """
            INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi)
            VALUES ($1, $2::jsonb, $3)
            ON CONFLICT (khoa) DO UPDATE
                SET gia_tri = EXCLUDED.gia_tri, sua_boi = EXCLUDED.sua_boi,
                    sua_luc = CASE
                        WHEN cau_hinh_agent.gia_tri IS DISTINCT FROM EXCLUDED.gia_tri
                        THEN now()
                        ELSE cau_hinh_agent.sua_luc
                    END
            """,
            # Truyền giá trị THẲNG: codec jsonb trong agent/db.py đã json.dumps.
            # Bản trước dumps thêm một lần nên cột lưu một CHUỖI JSON thay vì
            # object/bool (jsonb_typeof = 'string') — đọc lên vẫn ra vì `nap`
            # có nhánh json.loads, nên không ai thấy. Xem ghi nhớ JSONB.
            k, v, boi,
        )
    ram_rieng = {k: v for k, v in fields.items()
                 if k not in KHOA_BEN_VUNG and v is not None}
    if ram_rieng:
        update(**ram_rieng)
    ket_qua: dict
    if co_nguon_csdl():
        try:
            ket_qua = await dong_bo()
        except Exception:  # noqa: BLE001
            logger.warning(
                "runtime.luu: đã ghi CSDL nhưng đồng bộ lại thất bại",
                exc_info=True,
            )
            for k, v in ghi.items():
                STATE[k] = v
                _GIA_TRI_CSDL[k] = v
            ket_qua = dict(STATE)
    else:
        for k, v in ghi.items():
            STATE[k] = v
            _GIA_TRI_CSDL[k] = v
        ket_qua = dict(STATE)
    if getattr(db, "_pool", None) is not None and ghi.get("enabled") is True:
        # BA-AI-06: đồng bộ trạng thái xong mới gọi móc khi bật AI toàn cục
        # (hủy tin nhắn tự động `ttd:*` đang chờ gửi trong outbox).
        for ten_moc, ham in list(_khi_bat_ai.items()):
            try:
                await ham()
            except Exception:  # noqa: BLE001 — không làm hỏng thao tác bật AI
                logger.warning(
                    "runtime.luu: móc khi bật AI '%s' thất bại",
                    ten_moc,
                    exc_info=True,
                )
    return ket_qua


async def dat_lai_mac_dinh(*, boi: str = "staff") -> dict:
    """
    Xoá cấu hình đã lưu và quay về mặc định của `.env`.

    XOÁ ĐÚNG NHỮNG KHOÁ CỦA MÌNH, không xoá cả bảng.

    Bản đầu chạy `DELETE FROM cau_hinh_agent` trần. Bảng ấy là kho khoá–giá
    trị dùng chung, nên mọi thứ lưu thêm vào sau này — ví dụ xác nhận bảng
    giá — bị quét sạch khi ai đó bấm "Quay về mặc định" cho một việc hoàn
    toàn khác. Nút ấy hứa đặt lại các thiết lập trong `KHOA_BEN_VUNG`,
    không hứa xoá thứ người khác vừa xác nhận tuần trước.
    """
    await db.execute(
        "DELETE FROM cau_hinh_agent WHERE khoa = ANY($1)",
        list(KHOA_BEN_VUNG),
    )
    for k in KHOA_BEN_VUNG:
        STATE[k] = MAC_DINH[k]
        _GIA_TRI_CSDL.pop(k, None)
    await db.log_event("runtime.dat_lai_mac_dinh", actor=boi)
    return dict(STATE)


# Hội thoại agent đang soạn trả lời — dashboard dùng để vẽ bong bóng "đang gõ".
BUSY: set[str] = set()


def mark_busy(conversation_id) -> None:
    BUSY.add(str(conversation_id))


def clear_busy(conversation_id) -> None:
    BUSY.discard(str(conversation_id))


def is_busy(conversation_id) -> bool:
    return str(conversation_id) in BUSY

"""
Gói cước và hạn mức của MỘT cửa hàng (mô hình silo: mỗi app một cửa hàng).

Hạn mức nằm trong `.env` của cửa hàng, do mặt phẳng điều khiển đặt theo gói
(`python -m scripts.deployment.cua_hang goi <ma> <ten_goi>`). 0 = không giới hạn — bản
chạy một cửa hàng như hiện nay không đổi gì.

VƯỢT HẠN MỨC KHÔNG ĐƯỢC LÀ IM LẶNG
---------------------------------
- Thêm kênh / nhân viên vượt gói: báo rõ gói cho tối đa bao nhiêu (402).
- Hết hạn gói: AI ngừng nhận MỌI hội thoại kèm lý do, nhân viên vẫn làm việc.
- Hết lượt hội thoại AI trong tháng: hội thoại MỚI chuyển cho người như khi
  agent tắt — sinh việc, ghi nhật ký — không ngừng trả lời mà không ai biết.
  Hội thoại AI đã trả lời trong tháng thì KHÔNG bị cắt giữa chừng: cắt giữa
  một cuộc tư vấn là tệ hơn cả không bắt đầu.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from agent import db
from agent.config import settings
from agent.operations.gio_lam_viec import VN

SAP_HET_NGAY = 7

# Ngày theo giờ Việt Nam: "tháng này" của chủ shop bắt đầu 0h ngày 1 giờ VN.
_DAU_THANG = "date_trunc('month', now() AT TIME ZONE 'Asia/Ho_Chi_Minh') AT TIME ZONE 'Asia/Ho_Chi_Minh'"


class VuotHanMuc(ValueError):
    """Thao tác vượt hạn mức của gói hiện tại."""


@dataclass(frozen=True)
class HanMuc:
    goi: str
    kenh: int
    nhan_vien: int
    hoi_thoai_ai_thang: int


@dataclass(frozen=True)
class HanDung:
    het_han: date | None
    con_ngay: int | None
    trang_thai: str      # khong_han | con_han | sap_het | het_han


def hom_nay() -> date:
    return datetime.now(VN).date()


def han_dung() -> HanDung:
    han = settings.goi_het_han
    if han is None:
        return HanDung(None, None, "khong_han")
    con = (han - hom_nay()).days
    return HanDung(han, con, "het_han" if con < 0 else
                   "sap_het" if con <= SAP_HET_NGAY else "con_han")


def han_muc() -> HanMuc:
    return HanMuc(settings.goi_cuoc or "khong_gioi_han", max(0, settings.gioi_han_kenh),
                  max(0, settings.gioi_han_nhan_vien),
                  max(0, settings.gioi_han_hoi_thoai_ai_thang))


async def dang_dung() -> dict[str, int]:
    r = await db.fetchrow(
        "SELECT "
        " (SELECT count(*) FROM channel_accounts WHERE NOT is_legacy "
        "    AND status <> 'disabled') AS kenh, "
        " (SELECT count(*) FROM nguoi_dung WHERE NOT khoa) AS nhan_vien, "
        f" (SELECT count(DISTINCT conversation_id) FROM messages WHERE role = 'agent' "
        f"    AND created_at >= {_DAU_THANG}) AS hoi_thoai_ai_thang")
    return {k: int(r[k] or 0) for k in ("kenh", "nhan_vien", "hoi_thoai_ai_thang")} if r else \
        {"kenh": 0, "nhan_vien": 0, "hoi_thoai_ai_thang": 0}


# Khoá tư vấn chung cho MỌI đường thêm một kênh đang dùng (tạo mới, bật lại
# kênh đã tắt, đăng nhập lại Meta). Tên cố định: các đường phải xếp hàng sau
# cùng một cái khoá. Khác khoá của nhân viên — nối kênh không phải chờ một lượt
# mở khoá tài khoản.
KHOA_HAN_MUC_KENH = "han_muc:kenh"


async def kiem_them_kenh(conn: Any = None) -> None:
    """
    Còn chỗ cho thêm một kênh đang dùng không; hết thì `VuotHanMuc`.

    `conn` là kết nối ĐANG MỞ GIAO DỊCH của chính thao tác sắp ghi: hàm cầm
    khoá tư vấn tới hết giao dịch rồi mới đếm, trên chính kết nối ấy. Kho
    Postgres (`PostgresAccountRepository.create`, `.update_status`) tự gọi
    dạng này — đó là chốt quyết định. Gọi không tham số là hỏi trước cho
    nhanh và cho đúng thứ tự lỗi (đếm qua pool): hai lượt tới cùng lúc đều
    thấy "còn một chỗ", nên nó KHÔNG đủ để chặn.
    """
    hm = han_muc()
    if not hm.kenh:
        return      # không giới hạn: không xếp hàng ai sau một cái khoá vô ích
    if conn is None:
        dang = (await dang_dung())["kenh"]
    else:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", KHOA_HAN_MUC_KENH)
        # Cùng điều kiện với `dang_dung()` — kênh cũ và kênh đã tắt không tính.
        dang = int(await conn.fetchval(
            "SELECT count(*) FROM channel_accounts "
            "WHERE NOT is_legacy AND status <> 'disabled'") or 0)
    if dang >= hm.kenh:
        raise VuotHanMuc(f"Gói {hm.goi} cho tối đa {hm.kenh} tài khoản kênh. "
                         "Tắt một kênh cũ hoặc nâng gói.")


# Khoá tư vấn chung cho MỌI đường thêm một nhân viên đang hoạt động (tạo tài
# khoản, mở khoá). Tên cố định: hai đường phải xếp hàng sau cùng một cái khoá.
KHOA_HAN_MUC_NHAN_VIEN = "han_muc:nhan_vien"


async def kiem_them_nhan_vien(conn: Any = None) -> None:
    """
    Còn chỗ cho thêm một nhân viên đang hoạt động không; hết thì `VuotHanMuc`.

    `conn` là kết nối ĐANG MỞ GIAO DỊCH của chính thao tác sắp ghi. Có nó thì
    hàm cầm khoá tư vấn tới hết giao dịch rồi mới đếm, trên chính kết nối ấy.
    Đếm qua pool trước giao dịch là kiểm-rồi-mới-ghi: hai lượt tới cùng lúc
    đều thấy "còn một chỗ", cùng ghi, và gói 3 người thành 4 — không lỗi nào.
    Mọi đường GHI phải truyền `conn`; gọi không tham số chỉ dành cho chỗ chỉ
    muốn biết còn chỗ hay không (không ghi gì sau đó).
    """
    hm = han_muc()
    if not hm.nhan_vien:
        return      # không giới hạn: không xếp hàng ai sau một cái khoá vô ích
    if conn is None:
        dang = (await dang_dung())["nhan_vien"]
    else:
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext($1))", KHOA_HAN_MUC_NHAN_VIEN)
        dang = int(await conn.fetchval(
            "SELECT count(*) FROM nguoi_dung WHERE NOT khoa") or 0)
    if dang >= hm.nhan_vien:
        raise VuotHanMuc(f"Gói {hm.goi} cho tối đa {hm.nhan_vien} nhân viên đang hoạt động. "
                         "Khoá một tài khoản cũ hoặc nâng gói.")


async def con_luot_ai(conversation_id: Any) -> bool:
    """Agent còn được nhận hội thoại này không, theo hạn mức tháng."""
    hm = han_muc()
    if not hm.hoi_thoai_ai_thang:
        return True
    r = await db.fetchrow(
        f"SELECT EXISTS (SELECT 1 FROM messages WHERE conversation_id = $1 AND role = 'agent' "
        f"  AND created_at >= {_DAU_THANG}) AS da_co, "
        f" (SELECT count(DISTINCT conversation_id) FROM messages WHERE role = 'agent' "
        f"  AND created_at >= {_DAU_THANG}) AS da_dung", conversation_id)
    if r is None:
        return True
    return bool(r["da_co"]) or int(r["da_dung"] or 0) < hm.hoi_thoai_ai_thang


async def tom_tat() -> dict[str, Any]:
    """Gói, mức đã dùng và hạn cho màn Hệ thống. `toi_da` 0 = không giới hạn."""
    hm, han, dung = han_muc(), han_dung(), await dang_dung()
    return {
        "goi": hm.goi,
        "het_han": han.het_han.isoformat() if han.het_han else None,
        "con_ngay": han.con_ngay,
        "trang_thai": han.trang_thai,
        "muc": {k: {"da_dung": dung[k], "toi_da": getattr(hm, k)}
                for k in ("kenh", "nhan_vien", "hoi_thoai_ai_thang")},
    }

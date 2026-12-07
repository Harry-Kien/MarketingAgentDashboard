"""
Dịch vụ nghiệp vụ lõi Customer 360 (`WP-CM-04` Phase 1):
- `KH-01`, `KH-02`: Danh sách phân trang server-side (không giới hạn 100 dòng), 4 KPI trong phạm vi quyền,
  tìm kiếm an toàn PII và bộ lọc kết hợp (`OR` trong cùng nhóm, `AND` giữa các nhóm).
- `KH-03`, `KH-04`, `KH-06` (`QD-01`, `QD-02`): Cập nhật hồ sơ cơ bản (`display_name`, `phone`, `email`)
  kèm khóa lạc quan `expected_version`, chuẩn hóa SĐT/email, chặn ghi đè bằng giá trị che `***`,
  cảnh báo trùng SĐT không chặn lưu và tuyệt đối không lộ sự tồn tại hồ sơ ngoài phạm vi quyền/PII.
- `KH-07`: Sổ địa chỉ giao hàng `contact_addresses` (nhiều địa chỉ, tự động mặc định địa chỉ đầu tiên,
  tối đa 1 mặc định bảo vệ tới tầng CSDL, tách biệt thông tin người nhận khỏi hồ sơ và snapshot đơn hàng).
- `KH-08`: Bảo vệ trường tùy chỉnh có cờ `la_du_lieu_ca_nhan` theo quyền xem PII.
- `KH-09` (`QD-04`): CRUD ghi chú nội bộ bảo toàn tác giả gốc `created_by`, phân quyền theo tác giả và quản lý.
- `KH-20`: Truy vấn lịch sử đơn hàng B1-Lean + legacy không bỏ sót đơn trực tiếp (`conversation_id IS NULL`),
  không trùng lặp, tuân thủ phạm vi kênh và không truy vấn bừa theo `erp_customer_id`.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from agent import db
from agent.commerce.service import sql_dieu_kien_pham_vi_don
from agent.commerce.thanh_toan import _dinh_dang_iso_vn, tom_tat_tai_chinh_va_cod_don
from agent.core import du_lieu_ca_nhan, lien_ket_erp_khach, pham_vi
from agent.core import nhan as nhan_loi
from agent.core.lien_he_nhom import sql_khong_phai_nhom
from agent.core.nen_tang import (
    chuan_hoa_nen_tang,
    sql_khong_phai_diem_phong_thu,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_khach_phong_thu,
    sql_nen_tang_tin_cay,
    xac_dinh_nen_tang,
)


class LoiNghiepVuKhachHang(RuntimeError):
    """Lỗi nghiệp vụ / phân quyền / xung đột phiên bản có mã HTTP rõ ràng cho Customer 360."""

    def __init__(
        self,
        http_status: int,
        ma_loi: str,
        thong_bao: str,
        *,
        chi_tiet: Mapping[str, Any] | None = None,
    ) -> None:
        self.http_status = int(http_status)
        self.ma_loi = str(ma_loi)
        self.thong_bao = str(thong_bao)
        self.chi_tiet = dict(chi_tiet or {})
        super().__init__(self.thong_bao)


_MAU_SDT_KY_TU_CHO_PHEP = re.compile(r"^\+?[0-9\s.\-()]+$")
_MAU_EMAIL_CHUAN = re.compile(r"^[a-z0-9.!#$%&'+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_MAU_KY_TU_DIEU_KHIEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SQL_NEN_TANG_DIEM = sql_nen_tang_tin_cay(
    "cv_ch.nen_tang", "acc_ch.channel", "cv_ch.channel"
)

_KHOA_PROFILE_NOI_BO_AN = frozenset({
    "erp_customer_lease_owner",
    "erp_customer_lease_until",
})

_KHOA_HE_THONG_CONG_KHAI_KHONG_PII = frozenset({
    "created_from",
    "backfilled",
})

_NHAN_DIA_CHI_CHUAN_AN_TOAN = frozenset({
    "Nhà riêng",
    "Cơ quan",
})

_THONG_BAO_GHI_CHU_AN_PII = (
    "[Nội dung ghi chú được ẩn do có khả năng chứa dữ liệu cá nhân — cần quyền xem PII]"
)

_MAU_EMAIL_TRONG_VAN_BAN = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
_MAU_LIEN_KET_MXH_CA_NHAN = re.compile(
    r"(?:facebook\.com|fb\.com|zalo\.me|instagram\.com|tiktok\.com/@)\S+",
    re.IGNORECASE,
)
_MAU_CUM_SO_DINH_DANH = re.compile(r"(?:\+?\d[\d\s.\-()]{6,}\d)")
_MAU_TU_KHOA_DIA_CHI_HOAC_DINH_DANH = re.compile(
    r"(?:"
    r"\b(?:số\s+nhà|địa\s+chỉ|đ/c|cccd|cmnd|căn\s+cước|hộ\s+chiếu|ngày\s+sinh|sinh\s+nhật|"
    r"số\s+tài\s+khoản|stk|mã\s+số\s+thuế|mst|bệnh\s+lý|viêm\s+da|dị\s+ứng\s+thuốc|"
    r"điều\s+trị\s+da\s+liễu|đơn\s+thuốc)\b"
    r"|"
    r"(?:^|[\s,;:])(?:ngõ|ngách|hẻm|đường|phường|quận|chung\s+cư|tòa\s+nhà|khu\s+phố|ấp|thôn)\s+\S+"
    r")",
    re.IGNORECASE,
)


def co_kha_nang_chua_pii_van_ban(van_ban: str | None) -> bool:
    """Bộ phân loại đa tín hiệu bảo thủ phát hiện văn bản tự do có khả năng chứa PII / dữ liệu nhạy cảm (`F-09`, `F-10`).

    Không chỉ dựa vào regex SĐT: quét đồng thời email, liên kết trang cá nhân, dãy số định danh (SĐT/CCCD/STK >= 8 chữ số),
    từ khóa địa chỉ cư trú chi tiết, giấy tờ định danh/ngày sinh và thông tin bệnh lý/da liễu nhạy cảm.
    """
    s = (van_ban or "").strip()
    if not s:
        return False
    if _MAU_EMAIL_TRONG_VAN_BAN.search(s) or _MAU_LIEN_KET_MXH_CA_NHAN.search(s):
        return True
    if _MAU_TU_KHOA_DIA_CHI_HOAC_DINH_DANH.search(s):
        return True
    for m in _MAU_CUM_SO_DINH_DANH.finditer(s):
        digits = "".join(ch for ch in m.group(0) if ch.isdigit())
        if len(digits) >= 8:
            return True
    return False


# ============================================================================
# 1. Chuẩn hóa, kiểm tra định dạng & bảo vệ chống lưu nhầm giá trị che PII
# ============================================================================


def mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    return "*" * max(0, len(value) - 3) + value[-3:]


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return "***" if value else value
    local, domain = value.rsplit("@", 1)
    return (local[:1] or "*") + "***@" + domain


def kiem_khong_chua_gia_tri_che_pii(gia_tri: str | None, *, ten_truong: str) -> None:
    """Từ chối mọi chuỗi chứa ký tự masking `*` hoặc dấu ẩn danh PDPL làm dữ liệu thật."""
    if gia_tri is None:
        return
    s = str(gia_tri).strip()
    if not s:
        return
    if "*" in s or s == du_lieu_ca_nhan.AN_DANH:
        raise LoiNghiepVuKhachHang(
            422,
            "MASKED_VALUE_REJECTED",
            f"{ten_truong} đang chứa giá trị đã che PII ('*'); không chấp nhận lưu giá trị che làm dữ liệu thật.",
        )


def chuan_hoa_ten_khach(ten: str | None, *, ten_truong: str = "Họ và tên") -> str:
    raw = str(ten or "").replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    raw = re.sub(r"\s{2,}", " ", raw)
    if not raw:
        raise LoiNghiepVuKhachHang(422, "MISSING_DISPLAY_NAME", f"{ten_truong} không được để trống.")
    if len(raw) > 160:
        raise LoiNghiepVuKhachHang(422, "DISPLAY_NAME_TOO_LONG", f"{ten_truong} không được vượt quá 160 ký tự.")
    if _MAU_KY_TU_DIEU_KHIEN.search(raw):
        raise LoiNghiepVuKhachHang(422, "INVALID_CONTROL_CHARS", f"{ten_truong} chứa ký tự điều khiển không hợp lệ.")
    kiem_khong_chua_gia_tri_che_pii(raw, ten_truong=ten_truong)
    return raw


def chuan_hoa_sdt_lien_he(
    sdt: str | None,
    *,
    bat_buoc: bool = False,
    ten_truong: str = "Số điện thoại",
) -> tuple[str | None, str | None]:
    """Chuẩn hóa SĐT, trả `(sdt_luu, sdt_normalized)`.

    - Số Việt Nam `+84xxxxxxxxx` / `84xxxxxxxxx` (11 chữ số) -> `0xxxxxxxxx`.
    - Số quốc tế khác bắt đầu bằng `+` -> giữ `+<digits>` ở `sdt_luu` và `<digits>` ở `sdt_normalized`.
    - Chặn giá trị masking `*` và chuỗi có chữ cái/ký tự lạ (`422`).
    """
    raw = str(sdt or "").strip()
    if not raw:
        if bat_buoc:
            raise LoiNghiepVuKhachHang(422, "MISSING_PHONE", f"{ten_truong} là bắt buộc.")
        return None, None

    kiem_khong_chua_gia_tri_che_pii(raw, ten_truong=ten_truong)
    if not _MAU_SDT_KY_TU_CHO_PHEP.fullmatch(raw) or "+" in raw[1:]:
        raise LoiNghiepVuKhachHang(
            422,
            "INVALID_PHONE_FORMAT",
            f"{ten_truong} không đúng định dạng hợp lệ.",
        )

    digits = "".join(ch for ch in raw if ch.isdigit())
    if digits.startswith("84") and 10 <= len(digits) <= 12:
        vn = du_lieu_ca_nhan.chuan_hoa_sdt(digits)
        return vn, vn
    if len(digits) < 9 or len(digits) > 15:
        raise LoiNghiepVuKhachHang(
            422,
            "INVALID_PHONE_LENGTH",
            f"{ten_truong} phải có từ 9 đến 15 chữ số.",
        )
    if raw.startswith("+"):
        return f"+{digits}", digits
    return digits, digits


def chuan_hoa_email_lien_he(email: str | None, *, ten_truong: str = "Email") -> str | None:
    raw = str(email or "").strip()
    if not raw:
        return None
    kiem_khong_chua_gia_tri_che_pii(raw, ten_truong=ten_truong)
    lower = raw.lower()
    if len(lower) > 254 or ".." in lower or _MAU_KY_TU_DIEU_KHIEN.search(lower) or not _MAU_EMAIL_CHUAN.fullmatch(lower):
        raise LoiNghiepVuKhachHang(422, "INVALID_EMAIL_FORMAT", f"{ten_truong} không đúng định dạng hợp lệ.")
    return lower


def chuan_hoa_chuoi_truong(
    gia_tri: str | None,
    *,
    ten_truong: str,
    bat_buoc: bool = True,
    toi_da: int = 200,
    chan_mask_pii: bool = False,
) -> str | None:
    raw = str(gia_tri or "").replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    raw = re.sub(r"\s{2,}", " ", raw)
    if not raw:
        if bat_buoc:
            raise LoiNghiepVuKhachHang(422, "MISSING_REQUIRED_FIELD", f"{ten_truong} không được để trống.")
        return None
    if len(raw) > toi_da:
        raise LoiNghiepVuKhachHang(
            422,
            "FIELD_TOO_LONG",
            f"{ten_truong} không được vượt quá {toi_da} ký tự.",
        )
    if _MAU_KY_TU_DIEU_KHIEN.search(raw):
        raise LoiNghiepVuKhachHang(422, "INVALID_CONTROL_CHARS", f"{ten_truong} chứa ký tự điều khiển không hợp lệ.")
    if chan_mask_pii:
        kiem_khong_chua_gia_tri_che_pii(raw, ten_truong=ten_truong)
    return raw


def ghep_dia_chi_day_du(
    *,
    street_address: str,
    ward_name: str,
    district_name: str | None,
    province_name: str,
) -> str:
    phan = [street_address.strip(), ward_name.strip()]
    if district_name and district_name.strip():
        phan.append(district_name.strip())
    phan.append(province_name.strip())
    return ", ".join(p for p in phan if p)


def dinh_dang_dia_chi_cong_khai(
    row: Mapping[str, Any],
    *,
    can_view_pii: bool,
) -> dict[str, Any]:
    """Định dạng bản ghi `contact_addresses` theo chính sách bảo vệ PII (`KH-07`, `F-08`).

    Khi người xem không có quyền PII: che đồng bộ tên người nhận, SĐT, Phường/Xã, Quận/Huyện,
    địa chỉ cụ thể và nhãn tự do (chỉ giữ nhãn chuẩn không chứa PII như 'Nhà riêng', 'Cơ quan' và Tỉnh/Thành phố).
    """
    label_raw = str(row["label"])
    street = str(row["street_address"])
    ward = str(row["ward_name"])
    district = str(row["district_name"]) if row.get("district_name") else None
    province = str(row["province_name"])
    r_phone = str(row["receiver_phone"])
    r_name = str(row["receiver_name"])

    if can_view_pii:
        label_out = label_raw
        r_name_out = r_name
        phone_out = r_phone
        ward_out = ward
        district_out = district
        street_out = street
        full_addr = ghep_dia_chi_day_du(
            street_address=street,
            ward_name=ward,
            district_name=district,
            province_name=province,
        )
    else:
        label_out = label_raw if label_raw in _NHAN_DIA_CHI_CHUAN_AN_TOAN else "***"
        r_name_out = "***"
        phone_out = mask_phone(r_phone) or "***"
        ward_out = "***"
        district_out = "***" if district else None
        street_out = "***"
        full_addr = ghep_dia_chi_day_du(
            street_address="***",
            ward_name="***",
            district_name=district_out,
            province_name=province,
        )

    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    elif isinstance(meta, Mapping):
        meta = dict(meta)
    else:
        meta = {}

    return {
        "id": str(row["id"]),
        "contact_id": str(row["contact_id"]),
        "label": label_out,
        "receiver_name": r_name_out,
        "receiver_phone": phone_out,
        "province_name": province,
        "ward_name": ward_out,
        "district_name": district_out,
        "street_address": street_out,
        "full_address": full_addr,
        "is_default": bool(row["is_default"]),
        "version": int(row["version"]),
        "pii_masked": not can_view_pii,
        "metadata": meta if can_view_pii else {},
        "created_by": str(row["created_by"]) if row.get("created_by") else None,
        "updated_by": str(row["updated_by"]) if row.get("updated_by") else None,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def loc_profile_cong_khai(
    profile_raw: Any,
    *,
    can_view_pii: bool,
    duoc_xem_noi_dung: bool,
    co_quyen_xem_erp: bool = False,
    ma_truong_pii: set[str] | None = None,
    ma_truong_an_toan: set[str] | None = None,
) -> dict[str, Any]:
    """Lọc `contacts.profile` theo chính sách bảo thủ (`F-02`, `F-09`).

    - Ẩn `erp_customer_id` nếu người gọi không có quyền xem liên kết ERP (`don.doc` hoặc `khach.sua`).
    - Khi `not can_view_pii`: chỉ hiển thị rõ các trường đã được quản trị phân loại tường minh là không chứa PII
      (`ma_truong_an_toan`) VÀ giá trị thực tế không mang dấu hiệu PII; mọi trường PII, trường cũ chưa phân loại
      hoặc khóa JSONB lạ đều bị che `"***"`.
    """
    if not duoc_xem_noi_dung:
        return {}
    if isinstance(profile_raw, str):
        try:
            prof = json.loads(profile_raw)
        except ValueError:
            prof = {}
    elif isinstance(profile_raw, Mapping):
        prof = dict(profile_raw)
    else:
        prof = {}

    for k_an in _KHOA_PROFILE_NOI_BO_AN:
        prof.pop(k_an, None)
    if not co_quyen_xem_erp:
        prof.pop("erp_customer_id", None)

    if not can_view_pii:
        tap_bat_buoc_che = set(ma_truong_pii or ())
        for k_cur, v_cur in list(prof.items()):
            if k_cur in _KHOA_HE_THONG_CONG_KHAI_KHONG_PII or k_cur == "erp_customer_id":
                continue
            if v_cur in (None, "", []):
                continue
            da_xac_nhan_an_toan = (
                ma_truong_an_toan is not None
                and k_cur in ma_truong_an_toan
                and k_cur not in tap_bat_buoc_che
            )
            gia_tri_nghi_pii = isinstance(v_cur, str) and co_kha_nang_chua_pii_van_ban(v_cur)
            if (k_cur in tap_bat_buoc_che) or (not da_xac_nhan_an_toan) or gia_tri_nghi_pii:
                prof[k_cur] = "***"
    return prof


def _tach_danh_sach_tham_so_chuoi(values: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for raw in values or ():
        for piece in str(raw or "").split(","):
            s = piece.strip()
            if s and s not in out:
                out.append(s)
    return out


# ============================================================================
# 2. Danh sách khách hàng phân trang server-side, bộ lọc kết hợp & 4 KPI (KH-01, KH-02)
# ============================================================================


def _phan_tich_bo_loc_owners(
    owners_raw: Sequence[str] | None,
    *,
    caller_user_id: UUID,
) -> tuple[bool, bool, list[UUID]]:
    """Phân tích nhóm lọc người phụ trách (`OR` giữa các giá trị trong nhóm).

    Trả `(co_loc_owner, gom_chua_phan_cong, ds_owner_uuid)`:
    - Token `"tat_ca"` / `"all"` -> bỏ lọc nhóm này.
    - Token `"cua_toi"` / `"me"` -> quy về `caller_user_id`.
    - Token `"chua_phan_cong"` / `"vo_chu"` / `"unassigned"` / `"none"` -> `owner_user_id IS NULL`.
    - UUID hợp lệ -> `owner_user_id = ANY(...)`.
    """
    tokens = _tach_danh_sach_tham_so_chuoi(owners_raw)
    if not tokens or any(t.lower() in ("tat_ca", "all") for t in tokens):
        return False, False, []

    gom_vo_chu = False
    uuids: list[UUID] = []
    for t in tokens:
        low = t.lower()
        if low in ("cua_toi", "me"):
            if caller_user_id not in uuids:
                uuids.append(caller_user_id)
        elif low in ("chua_phan_cong", "vo_chu", "unassigned", "none", "null"):
            gom_vo_chu = True
        else:
            try:
                u = UUID(t)
            except ValueError as exc:
                raise LoiNghiepVuKhachHang(
                    422,
                    "INVALID_OWNER_FILTER",
                    f"Giá trị lọc người phụ trách không hợp lệ: {t!r}.",
                ) from exc
            if u not in uuids:
                uuids.append(u)
    return True, gom_vo_chu, uuids


def _phan_tich_bo_loc_channels(channels_raw: Sequence[str] | None) -> list[str]:
    tokens = _tach_danh_sach_tham_so_chuoi(channels_raw)
    if not tokens or any(t.lower() in ("tat_ca", "all") for t in tokens):
        return []
    out: list[str] = []
    for t in tokens:
        low = t.lower()
        if low == "zalo":
            norm = "zalo_personal"
        else:
            norm = chuan_hoa_nen_tang(low) or low
        if norm == "phong_thu":
            continue
        if norm not in out:
            out.append(norm)
    return out


async def lay_chinh_sach_truong_pii(conn: Any) -> tuple[set[str], set[str]]:
    """Trả `(tap_ma_can_che_pii, tap_ma_da_xac_nhan_an_toan)` theo nguyên tắc bảo thủ (`F-09`).

    - Trường có `la_du_lieu_ca_nhan = TRUE` HOẶC chưa được phân loại tường minh (`da_phan_loai_pii = FALSE`)
      đều thuộc `tap_ma_can_che_pii` khi hiển thị cho người không có quyền xem PII.
    - Chỉ trường có `da_phan_loai_pii = TRUE AND la_du_lieu_ca_nhan = FALSE` mới thuộc `tap_ma_da_xac_nhan_an_toan`.
    """
    cols = await conn.fetch(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'truong_khach'
          AND column_name IN ('la_du_lieu_ca_nhan', 'da_phan_loai_pii')
        """
    )
    tap_cot = {str(r["column_name"]) for r in cols}
    if "la_du_lieu_ca_nhan" not in tap_cot:
        rows_all = await conn.fetch("SELECT ma FROM truong_khach")
        return ({str(r["ma"]) for r in rows_all}, set())

    sql_da_pl = "COALESCE(da_phan_loai_pii, FALSE)" if "da_phan_loai_pii" in tap_cot else "FALSE"
    rows = await conn.fetch(
        f"SELECT ma, COALESCE(la_du_lieu_ca_nhan, FALSE) AS la_pii, {sql_da_pl} AS da_pl FROM truong_khach"
    )
    can_che: set[str] = set()
    an_toan: set[str] = set()
    for r in rows:
        ma = str(r["ma"])
        if bool(r["la_pii"]) or not bool(r["da_pl"]):
            can_che.add(ma)
        else:
            an_toan.add(ma)
    return can_che, an_toan


async def lay_tap_ma_truong_pii(conn: Any) -> set[str]:
    can_che, _ = await lay_chinh_sach_truong_pii(conn)
    return can_che


async def truy_van_danh_sach_khach_hang(
    conn: Any,
    *,
    user_id: UUID,
    is_admin: bool,
    nguoi: Mapping[str, Any],
    muc: str = pham_vi.MUC_MAC_DINH,
    query: str = "",
    account_id: UUID | None = None,
    account_ids: Sequence[UUID] | None = None,
    channels: Sequence[str] | None = None,
    owners: Sequence[str] | None = None,
    nhan_id: UUID | None = None,
    nhan_ids: Sequence[UUID] | None = None,
    chi_da_kenh: bool = False,
    limit: int = 50,
    offset: int = 0,
    tinh_kpi: bool = True,
    co_quyen_xem_erp: bool = False,
) -> dict[str, Any]:
    """Truy vấn danh sách khách hàng phân trang server-side kèm tổng số bản ghi và 4 KPI chuẩn (`KH-01`, `KH-02`)."""
    if isinstance(limit, bool) or limit < 1 or limit > 200:
        raise LoiNghiepVuKhachHang(422, "INVALID_PAGINATION_LIMIT", "Tham số limit phải nằm trong khoảng 1..200.")
    if isinstance(offset, bool) or offset < 0:
        raise LoiNghiepVuKhachHang(422, "INVALID_PAGINATION_OFFSET", "Tham số offset không được âm.")

    ds_accounts: list[UUID] = list(
        dict.fromkeys(([account_id] if account_id else []) + list(account_ids or []))
    )
    ds_nhan: list[UUID] = list(
        dict.fromkeys(([nhan_id] if nhan_id else []) + list(nhan_ids or []))
    )
    ds_channels = _phan_tich_bo_loc_channels(channels)
    co_loc_owner, gom_vo_chu, ds_owner_uuids = _phan_tich_bo_loc_owners(
        owners, caller_user_id=user_id
    )

    # Tham số nền cố định: $1 = user_id, $2 = is_admin
    base_args: list[Any] = [user_id, is_admin]
    loc_pham_vi, tham_so_pham_vi = pham_vi.dieu_kien_khach(
        nguoi=dict(nguoi),
        muc=muc,
        so_tham_so=len(base_args),
        bi_danh="contact",
    )
    base_args.extend(tham_so_pham_vi)

    # Biểu thức kiểm tra một contact có thuộc phạm vi kênh của người gọi hay không
    sql_co_diem_trong_pham_vi = f"""
        EXISTS (
            SELECT 1 FROM contact_points visible_point
            LEFT JOIN account_memberships visible_membership
              ON visible_membership.account_id = visible_point.channel_account_id
             AND visible_membership.user_id = $1
            WHERE visible_point.contact_id = contact.id
              AND {sql_khong_phai_diem_phong_thu("visible_point")}
              AND ($2 OR visible_membership.user_id IS NOT NULL)
        )
    """

    # Biểu thức đếm số kênh chuẩn hóa KHÁC NHAU của contact TRONG PHẠM VI KÊNH của người gọi
    # (Tuyệt đối không đếm kênh ngoài phạm vi của người gọi để tránh rò rỉ thông tin đa kênh!)
    sql_so_kenh_trong_pham_vi = f"""
        (
            SELECT COUNT(DISTINCT {_SQL_NEN_TANG_DIEM})::int
            FROM contact_points pt_ch
            JOIN channel_accounts acc_ch
              ON acc_ch.id = pt_ch.channel_account_id
            LEFT JOIN LATERAL (
                SELECT c2.nen_tang, c2.channel
                FROM conversations c2
                WHERE c2.contact_point_id = pt_ch.id
                  AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                ORDER BY c2.updated_at DESC
                LIMIT 1
            ) cv_ch ON TRUE
            LEFT JOIN account_memberships mem_ch
              ON mem_ch.account_id = pt_ch.channel_account_id
             AND mem_ch.user_id = $1
            WHERE pt_ch.contact_id = contact.id
              AND {sql_khong_phai_diem_phong_thu("pt_ch")}
              AND ($2 OR mem_ch.user_id IS NOT NULL)
        )
    """

    base_where = f"""
        contact.status = 'active'
        AND {loc_pham_vi}
        AND {sql_khong_phai_nhom("contact")}
        AND {sql_khong_phai_khach_phong_thu("contact")}
        AND {sql_co_diem_trong_pham_vi}
    """

    kpi = {
        "tong_khach_hang": 0,
        "cua_toi": 0,
        "chua_phan_cong": 0,
        "da_kenh": 0,
    }
    kenh_co: list[str] = []

    if tinh_kpi:
        kpi_row = await conn.fetchrow(
            f"""
            SELECT
                COUNT(*)::int AS tong_khach_hang,
                COUNT(*) FILTER (WHERE contact.owner_user_id = $1)::int AS cua_toi,
                COUNT(*) FILTER (WHERE contact.owner_user_id IS NULL)::int AS chua_phan_cong,
                COUNT(*) FILTER (WHERE {sql_so_kenh_trong_pham_vi} >= 2)::int AS da_kenh
            FROM contacts contact
            WHERE {base_where}
            """,
            *base_args,
        )
        if kpi_row:
            kpi = {
                "tong_khach_hang": int(kpi_row["tong_khach_hang"] or 0),
                "cua_toi": int(kpi_row["cua_toi"] or 0),
                "chua_phan_cong": int(kpi_row["chua_phan_cong"] or 0),
                "da_kenh": int(kpi_row["da_kenh"] or 0),
            }

        kenh_rows = await conn.fetch(
            f"""
            SELECT DISTINCT {_SQL_NEN_TANG_DIEM} AS ch
            FROM contacts contact
            JOIN contact_points pt_ch ON pt_ch.contact_id = contact.id
            JOIN channel_accounts acc_ch ON acc_ch.id = pt_ch.channel_account_id
            LEFT JOIN LATERAL (
                SELECT c2.nen_tang, c2.channel
                FROM conversations c2
                WHERE c2.contact_point_id = pt_ch.id
                  AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                ORDER BY c2.updated_at DESC
                LIMIT 1
            ) cv_ch ON TRUE
            LEFT JOIN account_memberships mem_ch
              ON mem_ch.account_id = pt_ch.channel_account_id
             AND mem_ch.user_id = $1
            WHERE {base_where}
              AND {sql_khong_phai_diem_phong_thu("pt_ch")}
              AND ($2 OR mem_ch.user_id IS NOT NULL)
            ORDER BY ch ASC
            """,
            *base_args,
        )
        kenh_co = [str(r["ch"]) for r in kenh_rows if r.get("ch")]

    # Xây dựng mệnh đề lọc kết hợp: OR trong cùng nhóm, AND giữa các nhóm
    filter_args: list[Any] = list(base_args)
    where_clauses: list[str] = [base_where]

    # Nhóm lọc 1: Người phụ trách (OR giữa vô chủ và danh sách UUID được chọn)
    if co_loc_owner:
        owner_or: list[str] = []
        if gom_vo_chu:
            owner_or.append("contact.owner_user_id IS NULL")
        if ds_owner_uuids:
            filter_args.append(ds_owner_uuids)
            owner_or.append(f"contact.owner_user_id = ANY(${len(filter_args)}::uuid[])")
        if owner_or:
            where_clauses.append("(" + " OR ".join(owner_or) + ")")
        else:
            where_clauses.append("FALSE")

    # Nhóm lọc 2: Kênh liên hệ / Tài khoản kênh (OR trong nhóm, CHỈ xét trên điểm liên hệ người gọi được phép thấy!)
    if ds_channels or ds_accounts:
        ch_conds: list[str] = []
        if ds_channels:
            filter_args.append(ds_channels)
            ch_conds.append(f"{_SQL_NEN_TANG_DIEM} = ANY(${len(filter_args)}::text[])")
        if ds_accounts:
            filter_args.append(ds_accounts)
            ch_conds.append(f"pt_ch.channel_account_id = ANY(${len(filter_args)}::uuid[])")
        where_clauses.append(
            f"""
            EXISTS (
                SELECT 1
                FROM contact_points pt_ch
                JOIN channel_accounts acc_ch ON acc_ch.id = pt_ch.channel_account_id
                LEFT JOIN LATERAL (
                    SELECT c2.nen_tang, c2.channel
                    FROM conversations c2
                    WHERE c2.contact_point_id = pt_ch.id
                      AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                    ORDER BY c2.updated_at DESC
                    LIMIT 1
                ) cv_ch ON TRUE
                LEFT JOIN account_memberships mem_ch
                  ON mem_ch.account_id = pt_ch.channel_account_id
                 AND mem_ch.user_id = $1
                WHERE pt_ch.contact_id = contact.id
                  AND {sql_khong_phai_diem_phong_thu("pt_ch")}
                  AND ($2 OR mem_ch.user_id IS NOT NULL)
                  AND ({" OR ".join(ch_conds)})
            )
            """
        )

    # Nhóm lọc 3: Nhãn khách hàng (OR giữa các nhãn được chọn)
    if ds_nhan:
        filter_args.append(ds_nhan)
        where_clauses.append(
            f"""
            EXISTS (
                SELECT 1 FROM khach_gan_nhan loc_nhan
                WHERE loc_nhan.contact_id = contact.id
                  AND loc_nhan.nhan_id = ANY(${len(filter_args)}::uuid[])
            )
            """
        )

    if chi_da_kenh:
        where_clauses.append(f"{sql_so_kenh_trong_pham_vi} >= 2")

    # Tìm kiếm theo tên, định danh kênh trong phạm vi, và SĐT/email theo quyền xem PII + xem nội dung
    q_clean = (query or "").strip()
    co_bang_dia_chi = bool(await conn.fetchval("SELECT to_regclass('public.contact_addresses') IS NOT NULL"))
    co_bang_erp_links = await lien_ket_erp_khach.co_bang_contact_erp_links(conn)

    if q_clean:
        q_esc = q_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filter_args.append(q_esc)
        idx_q = len(filter_args)

        # Điều kiện người gọi thực sự được xem PII của dòng contact này (kết hợp vai trò kênh & mức an_noi_dung)
        sql_duoc_tim_pii = f"""
            (
                ($2 OR EXISTS (
                    SELECT 1 FROM contact_points pii_s_pt
                    JOIN account_memberships pii_s_mem
                      ON pii_s_mem.account_id = pii_s_pt.channel_account_id
                     AND pii_s_mem.user_id = $1
                     AND pii_s_mem.role IN ('owner', 'manager')
                    WHERE pii_s_pt.contact_id = contact.id
                      AND {sql_khong_phai_diem_phong_thu("pii_s_pt")}
                ))
                AND (
                    { "TRUE" if muc != "an_noi_dung" else "($2 OR contact.owner_user_id IS NULL OR contact.owner_user_id = $1)" }
                )
            )
        """

        pii_match_clauses = [
            f"contact.phone ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'",
            f"contact.email ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'",
        ]
        digits = "".join(ch for ch in q_clean if ch.isdigit())
        if len(digits) >= 3:
            digits_vn = ("0" + digits[2:]) if (len(digits) == 11 and digits.startswith("84")) else digits
            filter_args.append(digits_vn)
            idx_d = len(filter_args)
            pii_match_clauses.append(
                f"COALESCE(contact.phone_normalized, regexp_replace(COALESCE(contact.phone, ''), '\\D', '', 'g')) LIKE '%' || ${idx_d} || '%'"
            )
            if co_bang_dia_chi:
                pii_match_clauses.append(
                    f"""
                    EXISTS (
                        SELECT 1 FROM contact_addresses addr_s
                        WHERE addr_s.contact_id = contact.id
                          AND (
                              addr_s.receiver_phone ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                              OR COALESCE(addr_s.receiver_phone_normalized, '') LIKE '%' || ${idx_d} || '%'
                          )
                    )
                    """
                )
        elif co_bang_dia_chi:
            pii_match_clauses.append(
                f"""
                EXISTS (
                    SELECT 1 FROM contact_addresses addr_s
                    WHERE addr_s.contact_id = contact.id
                      AND addr_s.receiver_phone ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                )
                """
            )

        # Tìm theo định danh kênh (handle, external_user_id, platform_display_name) CHỈ trên kênh người gọi có quyền!
        sql_tim_dinh_danh_kenh = f"""
            EXISTS (
                SELECT 1
                FROM contact_points id_pt
                LEFT JOIN account_memberships id_mem
                  ON id_mem.account_id = id_pt.channel_account_id
                 AND id_mem.user_id = $1
                WHERE id_pt.contact_id = contact.id
                  AND {sql_khong_phai_diem_phong_thu("id_pt")}
                  AND ($2 OR id_mem.user_id IS NOT NULL)
                  AND (
                      COALESCE(id_pt.handle, '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                      OR COALESCE(id_pt.external_user_id, '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                      OR COALESCE(id_pt.metadata->>'platform_display_name', '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                      OR COALESCE(id_pt.metadata->>'display_name', '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                      OR COALESCE(id_pt.metadata->>'name', '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                      OR COALESCE(id_pt.metadata->>'customer_name', '') ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                  )
            )
        """

        where_clauses.append(
            f"""
            (
                contact.display_name ILIKE '%' || ${idx_q} || '%' ESCAPE '\\'
                OR {sql_tim_dinh_danh_kenh}
                OR ({sql_duoc_tim_pii} AND ({" OR ".join(pii_match_clauses)}))
            )
            """
        )

    where_sql = " AND ".join(where_clauses)
    total = int(
        await conn.fetchval(
            f"SELECT COUNT(*)::int FROM contacts contact WHERE {where_sql}",
            *filter_args,
        )
        or 0
    )

    sql_erp_select = (
        """
        (
            SELECT el.erp_customer_id
            FROM contact_erp_links el
            WHERE el.contact_id = contact.id AND el.status = 'active'
            ORDER BY el.is_primary DESC, el.created_at ASC, el.erp_customer_id ASC
            LIMIT 1
        ) AS primary_erp_customer_id,
        (
            SELECT COUNT(*)::int
            FROM contact_erp_links el_c
            WHERE el_c.contact_id = contact.id AND el_c.status = 'active'
        ) AS erp_link_count,
        """
        if co_bang_erp_links and co_quyen_xem_erp
        else "NULL::text AS primary_erp_customer_id, 0::int AS erp_link_count,"
    )

    co_cot_manual = bool(
        await conn.fetchval(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'contacts' AND column_name = 'display_name_manual'
            """
        )
    )
    sql_manual_col = (
        "COALESCE(contact.display_name_manual, FALSE) AS display_name_manual,"
        if co_cot_manual
        else "FALSE AS display_name_manual,"
    )

    page_args = [*filter_args, limit, offset]
    idx_lim = len(page_args) - 1
    idx_off = len(page_args)

    rows = await conn.fetch(
        f"""
        SELECT contact.id,
               contact.display_name,
               {sql_manual_col}
               contact.phone,
               contact.email,
               contact.profile,
               contact.status,
               contact.version,
               contact.first_seen,
               contact.last_seen,
               contact.owner_user_id,
               chu.ho_ten AS owner_ho_ten,
               chu.ten_dang_nhap AS owner_ten_dang_nhap,
               ($2 OR EXISTS (
                   SELECT 1 FROM contact_points pii_point
                   JOIN account_memberships pii_membership
                     ON pii_membership.account_id = pii_point.channel_account_id
                    AND pii_membership.user_id = $1
                    AND pii_membership.role IN ('owner', 'manager')
                   WHERE pii_point.contact_id = contact.id
                     AND {sql_khong_phai_diem_phong_thu("pii_point")}
               )) AS can_view_pii,
               (
                   SELECT COUNT(*)::int
                   FROM contact_points count_point
                   LEFT JOIN account_memberships count_mem
                     ON count_mem.account_id = count_point.channel_account_id
                    AND count_mem.user_id = $1
                   WHERE count_point.contact_id = contact.id
                     AND {sql_khong_phai_diem_phong_thu("count_point")}
                     AND ($2 OR count_mem.user_id IS NOT NULL)
               ) AS contact_point_count,
               (
                   SELECT COUNT(*)::int
                   FROM conversations count_conversation
                   LEFT JOIN account_memberships conv_mem
                     ON conv_mem.account_id = count_conversation.account_id
                    AND conv_mem.user_id = $1
                   WHERE count_conversation.contact_id = contact.id
                     AND {sql_khong_phai_hoi_thoai_phong_thu("count_conversation")}
                     AND ($2 OR conv_mem.user_id IS NOT NULL)
               ) AS conversation_count,
               COALESCE((
                   SELECT array_agg(sub_ch.ch ORDER BY sub_ch.mx DESC)
                   FROM (
                       SELECT {_SQL_NEN_TANG_DIEM} AS ch,
                              max(pt_ch.last_seen) AS mx
                       FROM contact_points pt_ch
                       JOIN channel_accounts acc_ch
                         ON acc_ch.id = pt_ch.channel_account_id
                       LEFT JOIN LATERAL (
                           SELECT c2.nen_tang, c2.channel
                           FROM conversations c2
                           WHERE c2.contact_point_id = pt_ch.id
                             AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                           ORDER BY c2.updated_at DESC
                           LIMIT 1
                       ) cv_ch ON TRUE
                       LEFT JOIN account_memberships mem_ch
                         ON mem_ch.account_id = pt_ch.channel_account_id
                        AND mem_ch.user_id = $1
                       WHERE pt_ch.contact_id = contact.id
                         AND {sql_khong_phai_diem_phong_thu("pt_ch")}
                         AND ($2 OR mem_ch.user_id IS NOT NULL)
                       GROUP BY {_SQL_NEN_TANG_DIEM}
                   ) sub_ch
               ), ARRAY[]::text[]) AS channels,
               {sql_erp_select}
               {nhan_loi.sql_nhan_da_gan("khach_gan_nhan", "contact_id", "contact.id")}
                   AS nhan
        FROM contacts contact
        LEFT JOIN nguoi_dung chu ON chu.id = contact.owner_user_id
        WHERE {where_sql}
        ORDER BY contact.last_seen DESC, contact.id DESC
        LIMIT ${idx_lim} OFFSET ${idx_off}
        """,
        *page_args,
    )

    ma_truong_pii, ma_truong_an_toan = await lay_chinh_sach_truong_pii(conn)
    items: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        channels_list = list(d.get("channels") or [])
        d["channels"] = channels_list
        d["is_multi_channel"] = len(channels_list) >= 2
        xem_nd_dong = pham_vi.duoc_xem_noi_dung(dict(nguoi), d, muc=muc)
        d["profile"] = loc_profile_cong_khai(
            d.get("profile"),
            can_view_pii=bool(d.get("can_view_pii")) and xem_nd_dong,
            duoc_xem_noi_dung=xem_nd_dong,
            co_quyen_xem_erp=co_quyen_xem_erp and xem_nd_dong,
            ma_truong_pii=ma_truong_pii,
            ma_truong_an_toan=ma_truong_an_toan,
        )
        items.append(d)

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total,
        "kpi": kpi,
        "kenh_co": kenh_co,
    }


# ============================================================================
# 3. Chỉnh sửa hồ sơ cơ bản + Cảnh báo trùng SĐT không lộ PII ngoài scope (KH-06)
# ============================================================================


async def _tim_canh_bao_trung_sdt_trong_pham_vi(
    conn: Any,
    *,
    contact_id_hien_tai: UUID,
    phone_normalized: str,
    user_id: UUID,
    is_admin: bool,
    nguoi: Mapping[str, Any],
    muc: str,
) -> list[dict[str, Any]]:
    """QD-02: Chỉ trả cảnh báo trùng đối với các hồ sơ khách nằm TRONG phạm vi quyền xem
    VÀ người gọi có quyền xem PII của hồ sơ đó.

    Tuyệt đối không trả ID, tên, số lượng hay cờ tồn tại của bất kỳ hồ sơ nào nằm ngoài
    phạm vi kênh, bị ẩn bởi `pham_vi`, hoặc người gọi không có quyền xem PII (chống dò SĐT).
    """
    args: list[Any] = [user_id, is_admin, contact_id_hien_tai, phone_normalized]
    loc_pv, ts_pv = pham_vi.dieu_kien_khach(
        nguoi=dict(nguoi),
        muc=muc,
        so_tham_so=len(args),
        bi_danh="dup",
    )
    args.extend(ts_pv)

    sql_xem_noi_dung_dup = (
        "TRUE"
        if muc != "an_noi_dung"
        else "($2 OR dup.owner_user_id IS NULL OR dup.owner_user_id = $1)"
    )

    rows = await conn.fetch(
        f"""
        SELECT dup.id,
               dup.display_name,
               COALESCE((
                   SELECT array_agg(DISTINCT {_SQL_NEN_TANG_DIEM})
                   FROM contact_points pt_ch
                   JOIN channel_accounts acc_ch ON acc_ch.id = pt_ch.channel_account_id
                   LEFT JOIN LATERAL (
                       SELECT c2.nen_tang, c2.channel
                       FROM conversations c2
                       WHERE c2.contact_point_id = pt_ch.id
                         AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                       ORDER BY c2.updated_at DESC
                       LIMIT 1
                   ) cv_ch ON TRUE
                   LEFT JOIN account_memberships mem_ch
                     ON mem_ch.account_id = pt_ch.channel_account_id
                    AND mem_ch.user_id = $1
                   WHERE pt_ch.contact_id = dup.id
                     AND {sql_khong_phai_diem_phong_thu("pt_ch")}
                     AND ($2 OR mem_ch.user_id IS NOT NULL)
               ), ARRAY[]::text[]) AS channels
        FROM contacts dup
        WHERE dup.id <> $3
          AND dup.status = 'active'
          AND dup.phone_normalized = $4
          AND {loc_pv}
          AND {sql_khong_phai_nhom("dup")}
          AND {sql_khong_phai_khach_phong_thu("dup")}
          AND {sql_xem_noi_dung_dup}
          AND EXISTS (
              SELECT 1 FROM contact_points v_pt
              LEFT JOIN account_memberships v_mem
                ON v_mem.account_id = v_pt.channel_account_id
               AND v_mem.user_id = $1
              WHERE v_pt.contact_id = dup.id
                AND {sql_khong_phai_diem_phong_thu("v_pt")}
                AND ($2 OR v_mem.user_id IS NOT NULL)
          )
          AND ($2 OR EXISTS (
              SELECT 1 FROM contact_points pii_pt
              JOIN account_memberships pii_mem
                ON pii_mem.account_id = pii_pt.channel_account_id
               AND pii_mem.user_id = $1
               AND pii_mem.role IN ('owner', 'manager')
              WHERE pii_pt.contact_id = dup.id
                AND {sql_khong_phai_diem_phong_thu("pii_pt")}
          ))
        ORDER BY dup.last_seen DESC, dup.id DESC
        LIMIT 10
        """,
        *args,
    )
    if not rows:
        return []

    matches = [
        {
            "contact_id": str(r["id"]),
            "display_name": str(r["display_name"]),
            "channels": [str(c) for c in (r["channels"] or []) if c],
        }
        for r in rows
    ]
    return [
        {
            "code": "DUPLICATE_PHONE_IN_SCOPE",
            "message": (
                f"Số điện thoại này đang trùng với {len(matches)} hồ sơ khách hàng khác trong phạm vi quản lý. "
                "Hệ thống đã lưu thông tin và không tự động hợp nhất hồ sơ."
            ),
            "matching_contacts": matches,
        }
    ]


async def cap_nhat_ho_so_co_ban_khach(
    conn: Any,
    *,
    contact_id: UUID,
    display_name: str,
    co_gui_phone: bool,
    phone_raw: str | None,
    co_gui_email: bool,
    email_raw: str | None,
    expected_version: int,
    can_view_pii: bool,
    user_id: UUID,
    actor_username: str,
    is_admin: bool,
    nguoi: Mapping[str, Any],
    muc: str,
) -> dict[str, Any]:
    """Cập nhật `display_name`, `phone`, `email` của hồ sơ khách với optimistic concurrency (`KH-06`)."""
    ten_sach = chuan_hoa_ten_khach(display_name)
    phone_luu: str | None = None
    phone_norm: str | None = None
    if co_gui_phone:
        phone_luu, phone_norm = chuan_hoa_sdt_lien_he(phone_raw, bat_buoc=False)
    email_luu: str | None = None
    if co_gui_email:
        email_luu = chuan_hoa_email_lien_he(email_raw)

    async with conn.transaction():
        hien_tai = await conn.fetchrow(
            f"""
            SELECT id, display_name, display_name_manual, phone, phone_normalized,
                   email, status, version, owner_user_id, first_seen, last_seen, updated_at
            FROM contacts
            WHERE id = $1
              AND {sql_khong_phai_nhom("contacts")}
              AND {sql_khong_phai_khach_phong_thu("contacts")}
            FOR UPDATE
            """,
            contact_id,
        )
        if hien_tai is None or hien_tai["status"] == "deleted":
            raise LoiNghiepVuKhachHang(404, "CONTACT_NOT_FOUND", "Không tìm thấy hồ sơ khách hàng.")
        if hien_tai["status"] != "active":
            raise LoiNghiepVuKhachHang(
                409,
                "CONTACT_NOT_ACTIVE",
                "Hồ sơ khách hàng này đã được hợp nhất hoặc đang chờ xóa — không thể chỉnh sửa trực tiếp.",
            )
        if int(hien_tai["version"]) != int(expected_version):
            raise LoiNghiepVuKhachHang(
                409,
                "VERSION_CONFLICT",
                f"Hồ sơ vừa được cập nhật bởi phiên khác (version hiện tại: {hien_tai['version']}, "
                f"phiên bản gửi lên: {expected_version}). Vui lòng tải lại trước khi lưu.",
                chi_tiet={
                    "current_version": int(hien_tai["version"]),
                    "expected_version": int(expected_version),
                },
            )

        # Nếu người gọi bị che PII trên hồ sơ này, không cho phép ghi đè hoặc xóa SĐT/email đã có sẵn
        if not can_view_pii:
            if co_gui_phone and hien_tai["phone"] and phone_luu != hien_tai["phone"]:
                raise LoiNghiepVuKhachHang(
                    403,
                    "PII_OVERWRITE_FORBIDDEN",
                    "Bạn không có quyền xem dữ liệu định danh (PII) trên kênh này nên không thể sửa hoặc xóa số điện thoại hiện có.",
                )
            if co_gui_email and hien_tai["email"] and email_luu != hien_tai["email"]:
                raise LoiNghiepVuKhachHang(
                    403,
                    "PII_OVERWRITE_FORBIDDEN",
                    "Bạn không có quyền xem dữ liệu định danh (PII) trên kênh này nên không thể sửa hoặc xóa email hiện có.",
                )

        phone_moi = phone_luu if co_gui_phone else hien_tai["phone"]
        phone_norm_moi = phone_norm if co_gui_phone else hien_tai["phone_normalized"]
        email_moi = email_luu if co_gui_email else hien_tai["email"]

        changed_fields: list[str] = []
        if ten_sach != hien_tai["display_name"] or not bool(hien_tai["display_name_manual"]):
            changed_fields.append("display_name")
        if phone_moi != hien_tai["phone"] or phone_norm_moi != hien_tai["phone_normalized"]:
            changed_fields.append("phone")
        if email_moi != hien_tai["email"]:
            changed_fields.append("email")

        cap_nhat = await conn.fetchrow(
            """
            UPDATE contacts
            SET display_name = $2,
                display_name_manual = TRUE,
                phone = $3,
                phone_normalized = $4,
                email = $5,
                version = version + 1,
                updated_at = now()
            WHERE id = $1
            RETURNING id, display_name, display_name_manual, phone, email,
                      status, version, owner_user_id, first_seen, last_seen, updated_at
            """,
            contact_id,
            ten_sach,
            phone_moi,
            phone_norm_moi,
            email_moi,
        )

        # Ghi nhật ký kiểm toán KHÔNG chứa PII thô (chỉ lưu tên trường thay đổi & dấu vân tay băm một chiều)
        audit_detail: dict[str, Any] = {
            "changed_fields": changed_fields,
            "old_version": int(hien_tai["version"]),
            "new_version": int(cap_nhat["version"]),
            "display_name_manual": True,
        }
        if "phone" in changed_fields and phone_norm_moi:
            audit_detail["phone_fingerprint"] = du_lieu_ca_nhan._dau_van_tay(phone_norm_moi)

        await db.log_event(
            "khach.cap_nhat_ho_so",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            **audit_detail,
        )

        warnings: list[dict[str, Any]] = []
        if phone_norm_moi and can_view_pii:
            warnings = await _tim_canh_bao_trung_sdt_trong_pham_vi(
                conn,
                contact_id_hien_tai=contact_id,
                phone_normalized=phone_norm_moi,
                user_id=user_id,
                is_admin=is_admin,
                nguoi=nguoi,
                muc=muc,
            )

    out = {
        "id": str(cap_nhat["id"]),
        "display_name": str(cap_nhat["display_name"]),
        "display_name_manual": bool(cap_nhat["display_name_manual"]),
        "phone": cap_nhat["phone"] if can_view_pii else mask_phone(cap_nhat["phone"]),
        "email": cap_nhat["email"] if can_view_pii else mask_email(cap_nhat["email"]),
        "pii_masked": not can_view_pii,
        "status": str(cap_nhat["status"]),
        "version": int(cap_nhat["version"]),
        "owner_user_id": str(cap_nhat["owner_user_id"]) if cap_nhat["owner_user_id"] else None,
        "updated_at": cap_nhat["updated_at"].isoformat() if cap_nhat["updated_at"] else None,
        "warnings": warnings,
    }
    return out


# ============================================================================
# 4. Sổ địa chỉ giao hàng `contact_addresses` (KH-07)
# ============================================================================


async def _khoa_khach_hoat_dong_trong_tx(conn: Any, contact_id: UUID) -> dict[str, Any]:
    row = await conn.fetchrow(
        f"""
        SELECT id, status, version
        FROM contacts
        WHERE id = $1
          AND {sql_khong_phai_nhom("contacts")}
          AND {sql_khong_phai_khach_phong_thu("contacts")}
        FOR UPDATE
        """,
        contact_id,
    )
    if row is None or row["status"] == "deleted":
        raise LoiNghiepVuKhachHang(404, "CONTACT_NOT_FOUND", "Không tìm thấy hồ sơ khách hàng.")
    if row["status"] != "active":
        raise LoiNghiepVuKhachHang(
            409,
            "CONTACT_NOT_ACTIVE",
            "Hồ sơ khách hàng đã được hợp nhất hoặc đang chờ xóa — không thể chỉnh sửa dữ liệu con.",
        )
    return dict(row)


async def liet_ke_dia_chi_khach(
    conn: Any,
    *,
    contact_id: UUID,
    can_view_pii: bool,
    duoc_xem_noi_dung: bool = True,
) -> list[dict[str, Any]]:
    if not duoc_xem_noi_dung:
        return []
    co_bang = bool(await conn.fetchval("SELECT to_regclass('public.contact_addresses') IS NOT NULL"))
    if not co_bang:
        return []
    rows = await conn.fetch(
        """
        SELECT id, contact_id, label, receiver_name, receiver_phone,
               province_name, ward_name, district_name, street_address,
               is_default, version, metadata, created_by, updated_by,
               created_at, updated_at
        FROM contact_addresses
        WHERE contact_id = $1
        ORDER BY is_default DESC, updated_at DESC, id DESC
        """,
        contact_id,
    )
    return [dinh_dang_dia_chi_cong_khai(r, can_view_pii=can_view_pii) for r in rows]


async def them_dia_chi_khach(
    conn: Any,
    *,
    contact_id: UUID,
    label: str,
    receiver_name: str,
    receiver_phone: str,
    province_name: str,
    ward_name: str,
    district_name: str | None,
    street_address: str,
    is_default: bool,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    """Thêm địa chỉ giao hàng mới cho khách (`KH-07`, `F-08`).

    - Yêu cầu quyền PII hợp lệ trên hồ sơ khách hàng trước khi ghi thông tin người nhận/địa chỉ.
    - Địa chỉ đầu tiên tự động trở thành mặc định.
    - Không cập nhật ngược thông tin hồ sơ khách (`contacts`) và không ảnh hưởng snapshot đơn hàng.
    """
    if not can_view_pii:
        raise LoiNghiepVuKhachHang(
            403,
            "PII_ADDRESS_CREATE_FORBIDDEN",
            "Bạn không có quyền thao tác dữ liệu định danh (PII) trên kênh này nên không thể thêm địa chỉ giao hàng.",
        )
    nhan_dc = chuan_hoa_chuoi_truong(label or "Nhà riêng", ten_truong="Nhãn địa chỉ", toi_da=80) or "Nhà riêng"
    ten_nn = chuan_hoa_chuoi_truong(
        receiver_name, ten_truong="Tên người nhận", toi_da=160, chan_mask_pii=True
    ) or ""
    sdt_luu, sdt_norm = chuan_hoa_sdt_lien_he(
        receiver_phone, bat_buoc=True, ten_truong="SĐT người nhận"
    )
    assert sdt_luu is not None
    tinh = chuan_hoa_chuoi_truong(
        province_name, ten_truong="Tỉnh/Thành phố", toi_da=120, chan_mask_pii=True
    ) or ""
    phuong = chuan_hoa_chuoi_truong(
        ward_name, ten_truong="Phường/Xã", toi_da=120, chan_mask_pii=True
    ) or ""
    quan = chuan_hoa_chuoi_truong(
        district_name, ten_truong="Quận/Huyện", bat_buoc=False, toi_da=120, chan_mask_pii=True
    )
    duong = chuan_hoa_chuoi_truong(
        street_address, ten_truong="Địa chỉ cụ thể", toi_da=300, chan_mask_pii=True
    ) or ""

    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        so_hien_co = int(
            await conn.fetchval(
                "SELECT COUNT(*)::int FROM contact_addresses WHERE contact_id = $1",
                contact_id,
            )
            or 0
        )
        # Quy tắc bắt buộc: Địa chỉ đầu tiên tự động trở thành mặc định.
        la_mac_dinh = True if so_hien_co == 0 else bool(is_default)
        if la_mac_dinh and so_hien_co > 0:
            await conn.execute(
                """
                UPDATE contact_addresses
                SET is_default = FALSE, updated_by = $2, updated_at = now()
                WHERE contact_id = $1 AND is_default = TRUE
                """,
                contact_id,
                actor_id,
            )

        row = await conn.fetchrow(
            """
            INSERT INTO contact_addresses (
                contact_id, label, receiver_name, receiver_phone, receiver_phone_normalized,
                province_name, ward_name, district_name, street_address,
                is_default, metadata, created_by, updated_by
            ) VALUES (
                $1, $2, $3, $4, $5,
                $6, $7, $8, $9,
                $10, $11::text::jsonb, $12, $12
            )
            RETURNING id, contact_id, label, receiver_name, receiver_phone,
                      province_name, ward_name, district_name, street_address,
                      is_default, version, metadata, created_by, updated_by,
                      created_at, updated_at
            """,
            contact_id,
            nhan_dc,
            ten_nn,
            sdt_luu,
            sdt_norm,
            tinh,
            phuong,
            quan,
            duong,
            la_mac_dinh,
            json.dumps({"origin_contact_id": str(contact_id)}, ensure_ascii=False),
            actor_id,
        )
        await db.log_event(
            "khach.dia_chi_them",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            address_id=str(row["id"]),
            label_type="preset" if nhan_dc in _NHAN_DIA_CHI_CHUAN_AN_TOAN else "custom",
            is_default=la_mac_dinh,
        )
    return dinh_dang_dia_chi_cong_khai(row, can_view_pii=can_view_pii)


async def cap_nhat_dia_chi_khach(
    conn: Any,
    *,
    contact_id: UUID,
    address_id: UUID,
    updates: Mapping[str, Any],
    expected_version: int | None,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    if not can_view_pii:
        raise LoiNghiepVuKhachHang(
            403,
            "PII_ADDRESS_EDIT_FORBIDDEN",
            "Bạn không có quyền xem dữ liệu định danh (PII) trên kênh này nên không thể chỉnh sửa địa chỉ giao hàng hiện có.",
        )

    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        cu = await conn.fetchrow(
            """
            SELECT * FROM contact_addresses
            WHERE id = $1 AND contact_id = $2
            FOR UPDATE
            """,
            address_id,
            contact_id,
        )
        if cu is None:
            raise LoiNghiepVuKhachHang(404, "ADDRESS_NOT_FOUND", "Không tìm thấy địa chỉ giao hàng.")
        if expected_version is not None and int(cu["version"]) != int(expected_version):
            raise LoiNghiepVuKhachHang(
                409,
                "ADDRESS_VERSION_CONFLICT",
                f"Địa chỉ vừa được cập nhật bởi phiên khác (version hiện tại: {cu['version']}, gửi lên: {expected_version}).",
            )

        nhan_dc = (
            chuan_hoa_chuoi_truong(updates["label"], ten_truong="Nhãn địa chỉ", toi_da=80)
            if "label" in updates
            else str(cu["label"])
        )
        ten_nn = (
            chuan_hoa_chuoi_truong(
                updates["receiver_name"], ten_truong="Tên người nhận", toi_da=160, chan_mask_pii=True
            )
            if "receiver_name" in updates
            else str(cu["receiver_name"])
        )
        if "receiver_phone" in updates:
            sdt_luu, sdt_norm = chuan_hoa_sdt_lien_he(
                updates["receiver_phone"], bat_buoc=True, ten_truong="SĐT người nhận"
            )
        else:
            sdt_luu, sdt_norm = str(cu["receiver_phone"]), cu["receiver_phone_normalized"]

        tinh = (
            chuan_hoa_chuoi_truong(
                updates["province_name"], ten_truong="Tỉnh/Thành phố", toi_da=120, chan_mask_pii=True
            )
            if "province_name" in updates
            else str(cu["province_name"])
        )
        phuong = (
            chuan_hoa_chuoi_truong(
                updates["ward_name"], ten_truong="Phường/Xã", toi_da=120, chan_mask_pii=True
            )
            if "ward_name" in updates
            else str(cu["ward_name"])
        )
        quan = (
            chuan_hoa_chuoi_truong(
                updates["district_name"], ten_truong="Quận/Huyện", bat_buoc=False, toi_da=120, chan_mask_pii=True
            )
            if "district_name" in updates
            else cu["district_name"]
        )
        duong = (
            chuan_hoa_chuoi_truong(
                updates["street_address"], ten_truong="Địa chỉ cụ thể", toi_da=300, chan_mask_pii=True
            )
            if "street_address" in updates
            else str(cu["street_address"])
        )

        la_mac_dinh = bool(cu["is_default"])
        if "is_default" in updates and updates["is_default"] is not None:
            muon_mac_dinh = bool(updates["is_default"])
            if muon_mac_dinh and not la_mac_dinh:
                await conn.execute(
                    """
                    UPDATE contact_addresses
                    SET is_default = FALSE, updated_by = $2, updated_at = now()
                    WHERE contact_id = $1 AND is_default = TRUE AND id <> $3
                    """,
                    contact_id,
                    actor_id,
                    address_id,
                )
                la_mac_dinh = True
            elif not muon_mac_dinh and la_mac_dinh:
                raise LoiNghiepVuKhachHang(
                    422,
                    "CANNOT_UNSET_DEFAULT_DIRECTLY",
                    "Không thể bỏ trạng thái mặc định trực tiếp; hãy chọn một địa chỉ khác làm mặc định.",
                )

        row = await conn.fetchrow(
            """
            UPDATE contact_addresses
            SET label = $3,
                receiver_name = $4,
                receiver_phone = $5,
                receiver_phone_normalized = $6,
                province_name = $7,
                ward_name = $8,
                district_name = $9,
                street_address = $10,
                is_default = $11,
                version = version + 1,
                updated_by = $12,
                updated_at = now()
            WHERE id = $1 AND contact_id = $2
            RETURNING id, contact_id, label, receiver_name, receiver_phone,
                      province_name, ward_name, district_name, street_address,
                      is_default, version, metadata, created_by, updated_by,
                      created_at, updated_at
            """,
            address_id,
            contact_id,
            nhan_dc,
            ten_nn,
            sdt_luu,
            sdt_norm,
            tinh,
            phuong,
            quan,
            duong,
            la_mac_dinh,
            actor_id,
        )
        await db.log_event(
            "khach.dia_chi_sua",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            address_id=str(address_id),
            label_type="preset" if nhan_dc in _NHAN_DIA_CHI_CHUAN_AN_TOAN else "custom",
            is_default=la_mac_dinh,
            changed_fields=sorted(updates.keys()),
        )
    return dinh_dang_dia_chi_cong_khai(row, can_view_pii=can_view_pii)


async def dat_dia_chi_mac_dinh_khach(
    conn: Any,
    *,
    contact_id: UUID,
    address_id: UUID,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    if not can_view_pii:
        raise LoiNghiepVuKhachHang(
            403,
            "PII_ADDRESS_DEFAULT_FORBIDDEN",
            "Bạn không có quyền thao tác dữ liệu định danh (PII) trên kênh này nên không thể thay đổi địa chỉ mặc định.",
        )
    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        muc_tieu = await conn.fetchrow(
            "SELECT * FROM contact_addresses WHERE id = $1 AND contact_id = $2 FOR UPDATE",
            address_id,
            contact_id,
        )
        if muc_tieu is None:
            raise LoiNghiepVuKhachHang(404, "ADDRESS_NOT_FOUND", "Không tìm thấy địa chỉ giao hàng.")

        if not bool(muc_tieu["is_default"]):
            await conn.execute(
                """
                UPDATE contact_addresses
                SET is_default = FALSE, updated_by = $2, updated_at = now()
                WHERE contact_id = $1 AND is_default = TRUE AND id <> $3
                """,
                contact_id,
                actor_id,
                address_id,
            )
            muc_tieu = await conn.fetchrow(
                """
                UPDATE contact_addresses
                SET is_default = TRUE, version = version + 1, updated_by = $3, updated_at = now()
                WHERE id = $1 AND contact_id = $2
                RETURNING *
                """,
                address_id,
                contact_id,
                actor_id,
            )
            await db.log_event(
                "khach.dia_chi_mac_dinh",
                actor=actor_username,
                ref_id=contact_id,
                conn=conn,
                address_id=str(address_id),
                label_type="preset" if str(muc_tieu["label"]) in _NHAN_DIA_CHI_CHUAN_AN_TOAN else "custom",
            )
    return dinh_dang_dia_chi_cong_khai(muc_tieu, can_view_pii=can_view_pii)


async def xoa_dia_chi_khach(
    conn: Any,
    *,
    contact_id: UUID,
    address_id: UUID,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    if not can_view_pii:
        raise LoiNghiepVuKhachHang(
            403,
            "PII_ADDRESS_DELETE_FORBIDDEN",
            "Bạn không có quyền xem dữ liệu định danh (PII) trên kênh này nên không thể xóa địa chỉ giao hàng hiện có.",
        )

    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        cu = await conn.fetchrow(
            "SELECT id, label, is_default FROM contact_addresses WHERE id = $1 AND contact_id = $2 FOR UPDATE",
            address_id,
            contact_id,
        )
        if cu is None:
            raise LoiNghiepVuKhachHang(404, "ADDRESS_NOT_FOUND", "Không tìm thấy địa chỉ giao hàng.")

        await conn.execute("DELETE FROM contact_addresses WHERE id = $1 AND contact_id = $2", address_id, contact_id)

        new_default_id: str | None = None
        if bool(cu["is_default"]):
            ke_tiep = await conn.fetchrow(
                """
                SELECT id FROM contact_addresses
                WHERE contact_id = $1
                ORDER BY updated_at DESC, created_at DESC, id DESC
                LIMIT 1
                FOR UPDATE
                """,
                contact_id,
            )
            if ke_tiep is not None:
                await conn.execute(
                    """
                    UPDATE contact_addresses
                    SET is_default = TRUE, version = version + 1, updated_by = $2, updated_at = now()
                    WHERE id = $1
                    """,
                    ke_tiep["id"],
                    actor_id,
                )
                new_default_id = str(ke_tiep["id"])
        else:
            cur_def = await conn.fetchval(
                "SELECT id FROM contact_addresses WHERE contact_id = $1 AND is_default = TRUE LIMIT 1",
                contact_id,
            )
            new_default_id = str(cur_def) if cur_def else None

        await db.log_event(
            "khach.dia_chi_xoa",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            address_id=str(address_id),
            label_type="preset" if str(cu["label"]) in _NHAN_DIA_CHI_CHUAN_AN_TOAN else "custom",
            new_default_address_id=new_default_id,
        )
    return {
        "deleted": True,
        "address_id": str(address_id),
        "default_address_id": new_default_id,
    }


def chuan_bi_snapshot_gop_dia_chi(
    *,
    merge_id: UUID,
    source_contact_id: UUID,
    target_contact_id: UUID,
    source_addresses: Sequence[Mapping[str, Any]],
    target_addresses: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Tạo snapshot theo từng bước merge cho `contact_addresses` (`F-01`, không lưu PII thô vào snapshot!).

    - Giữ `origin_contact_id` làm metadata truy vết nguồn gốc, còn `from_contact_id` ghi nhận đúng hồ sơ
      nguồn của bước merge hiện tại (`A -> B` hay `B -> C`).
    - Lưu `version_after_merge` của từng địa chỉ chuyển sang để lúc Unmerge phát hiện chính xác các chỉnh sửa
      phát sinh sau khi gộp mà không cần so sánh chuỗi hay lưu bản sao PII trong `contact_merges.snapshot`.
    """
    target_has_default = any(bool(a.get("is_default")) for a in target_addresses)
    target_default_before = next((str(a["id"]) for a in target_addresses if a.get("is_default")), None)
    moved_entries: list[dict[str, Any]] = []
    assigned_default = False

    for addr in source_addresses:
        meta_raw = addr.get("metadata")
        meta = dict(meta_raw) if isinstance(meta_raw, Mapping) else {}
        becomes_default = False
        if not target_has_default and not assigned_default and bool(addr.get("is_default")):
            becomes_default = True
            assigned_default = True
        ver_before = int(addr.get("version") or 1)
        moved_entries.append(
            {
                "address_id": str(addr["id"]),
                "from_contact_id": str(source_contact_id),
                "to_contact_id": str(target_contact_id),
                "origin_contact_id": str(meta.get("origin_contact_id") or source_contact_id),
                "was_default_before_merge": bool(addr.get("is_default")),
                "is_default_after_merge": becomes_default,
                "version_before_merge": ver_before,
                "version_after_merge": ver_before + 1,
                "prev_source_merge_id": str(meta["source_merge_id"]) if meta.get("source_merge_id") else None,
            }
        )

    return {
        "merge_id": str(merge_id),
        "from_contact_id": str(source_contact_id),
        "to_contact_id": str(target_contact_id),
        "target_default_address_id_before": target_default_before,
        "moved_addresses": moved_entries,
    }


def chuan_bi_hoan_tac_dia_chi(
    *,
    merge_step_snapshot: Mapping[str, Any],
    source_status: str,
    target_status: str,
    current_target_addresses: Sequence[Mapping[str, Any]],
    current_source_addresses: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Tính kế hoạch khôi phục `contact_addresses` khi Unmerge một bước theo LIFO (`F-01`)."""
    if source_status != "merged":
        raise ValueError("Hồ sơ nguồn không ở trạng thái 'merged'; không thể hoàn tác bước gộp này.")
    if target_status != "active":
        raise ValueError("Hồ sơ đích không còn ở trạng thái 'active'; bắt buộc hoàn tác theo thứ tự LIFO.")

    from_cid = str(merge_step_snapshot["from_contact_id"])
    moved_by_id = {str(x["address_id"]): dict(x) for x in (merge_step_snapshot.get("moved_addresses") or ())}
    source_has_default = any(bool(a.get("is_default")) for a in current_source_addresses)

    restore_to_source: list[dict[str, Any]] = []
    kept_on_target: list[dict[str, Any]] = []
    manual_review_required: list[dict[str, Any]] = []
    restored_default = source_has_default

    for cur in current_target_addresses:
        aid = str(cur["id"])
        snap_item = moved_by_id.get(aid)
        if snap_item is None:
            kept_on_target.append(dict(cur))
            continue

        cur_ver = int(cur.get("version") or 1)
        expected_ver = int(snap_item.get("version_after_merge") or 0)
        if expected_ver <= 0 or cur_ver > expected_ver:
            # Địa chỉ đã được nhân viên chỉnh sửa hoặc đổi trạng thái mặc định sau khi gộp -> bảo toàn & báo đối soát!
            manual_review_required.append(
                {
                    "address_id": aid,
                    "reason": "post_merge_address_modified",
                    "version_after_merge": expected_ver,
                    "current_version": cur_ver,
                }
            )
            kept_on_target.append(dict(cur))
            continue

        want_default = bool(snap_item.get("was_default_before_merge")) and not restored_default
        if want_default:
            restored_default = True
        restore_to_source.append(
            {
                "address_id": aid,
                "restore_to_contact_id": from_cid,
                "origin_contact_id": str(snap_item["origin_contact_id"]),
                "restore_is_default": want_default,
                "restore_source_merge_id": snap_item.get("prev_source_merge_id"),
            }
        )

    if not restored_default and restore_to_source:
        restore_to_source[0]["restore_is_default"] = True

    return {
        "merge_id": str(merge_step_snapshot["merge_id"]),
        "from_contact_id": from_cid,
        "restore_to_source": restore_to_source,
        "kept_on_target": kept_on_target,
        "manual_review_required": manual_review_required,
    }


# ============================================================================
# 5. Ghi chú nội bộ khách hàng `contact_notes` (KH-09, QD-04)
# ============================================================================


def _dinh_dang_ghi_chu(
    row: Mapping[str, Any],
    *,
    can_view_pii: bool = False,
) -> dict[str, Any]:
    """Định dạng ghi chú khách hàng theo nguyên tắc fail-closed (`F-10`).

    `contact_notes.body` là văn bản tự do chưa có cơ chế chứng thực không chứa PII;
    không dùng regex/heuristic làm chốt bảo mật duy nhất. Khi người gọi không có quyền
    xem PII trên hồ sơ (`can_view_pii = False`), nội dung `body` luôn bị thu hồi.
    """
    author_name = row.get("author_ho_ten") or row.get("author_ten_dang_nhap") or None
    updated_name = row.get("updated_ho_ten") or row.get("updated_ten_dang_nhap") or None
    body_goc = str(row["body"])
    can_an_pii = not bool(can_view_pii)
    return {
        "id": str(row["id"]),
        "contact_id": str(row["contact_id"]),
        "body": _THONG_BAO_GHI_CHU_AN_PII if can_an_pii else body_goc,
        "pii_redacted": can_an_pii,
        "visibility": str(row["visibility"]),
        "created_by": str(row["created_by"]) if row.get("created_by") else None,
        "author_name": str(author_name) if author_name else None,
        "author_username": str(row["author_ten_dang_nhap"]) if row.get("author_ten_dang_nhap") else None,
        "updated_by": str(row["updated_by"]) if row.get("updated_by") else None,
        "updated_by_name": str(updated_name) if updated_name else None,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


async def liet_ke_ghi_chu_khach(
    conn: Any,
    *,
    contact_id: UUID,
    la_quan_ly_ghi_chu: bool,
    can_view_pii: bool = False,
    duoc_xem_noi_dung: bool = True,
) -> list[dict[str, Any]]:
    if not duoc_xem_noi_dung:
        return []
    co_updated_by = bool(
        await conn.fetchval(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'contact_notes' AND column_name = 'updated_by'
            """
        )
    )
    sql_upd_col = "n.updated_by," if co_updated_by else "NULL::uuid AS updated_by,"
    sql_upd_join = (
        "LEFT JOIN nguoi_dung nd_upd ON nd_upd.id = n.updated_by"
        if co_updated_by
        else "LEFT JOIN nguoi_dung nd_upd ON FALSE"
    )
    rows = await conn.fetch(
        f"""
        SELECT n.id, n.contact_id, n.body, n.visibility,
               n.created_by, {sql_upd_col}
               n.created_at, n.updated_at,
               nd_aut.ho_ten AS author_ho_ten,
               nd_aut.ten_dang_nhap AS author_ten_dang_nhap,
               nd_upd.ho_ten AS updated_ho_ten,
               nd_upd.ten_dang_nhap AS updated_ten_dang_nhap
        FROM contact_notes n
        LEFT JOIN nguoi_dung nd_aut ON nd_aut.id = n.created_by
        {sql_upd_join}
        WHERE n.contact_id = $1
          AND (n.visibility = 'team' OR $2::bool)
        ORDER BY n.created_at DESC, n.id DESC
        LIMIT 100
        """,
        contact_id,
        la_quan_ly_ghi_chu,
    )
    return [_dinh_dang_ghi_chu(r, can_view_pii=can_view_pii) for r in rows]


async def them_ghi_chu_khach(
    conn: Any,
    *,
    contact_id: UUID,
    body: str,
    visibility: str,
    actor_id: UUID,
    actor_username: str,
    la_quan_ly_ghi_chu: bool,
    can_view_pii: bool = False,
) -> dict[str, Any]:
    noi_dung = (body or "").strip()
    if not noi_dung or len(noi_dung) > 5000:
        raise LoiNghiepVuKhachHang(422, "INVALID_NOTE_BODY", "Nội dung ghi chú phải từ 1 đến 5000 ký tự.")
    if visibility not in ("team", "manager"):
        raise LoiNghiepVuKhachHang(422, "INVALID_NOTE_VISIBILITY", "Phạm vi ghi chú chỉ nhận 'team' hoặc 'manager'.")
    if visibility == "manager" and not la_quan_ly_ghi_chu:
        raise LoiNghiepVuKhachHang(
            403,
            "MANAGER_NOTE_FORBIDDEN",
            "Chỉ quản lý kênh mới được tạo ghi chú ở phạm vi 'Chỉ quản lý'.",
        )
    if not can_view_pii and co_kha_nang_chua_pii_van_ban(noi_dung):
        raise LoiNghiepVuKhachHang(
            403,
            "PII_IN_TEAM_NOTE_FORBIDDEN",
            "Không được lưu dữ liệu định danh hoặc thông tin nhạy cảm (PII) vào ghi chú chung khi chưa có quyền PII.",
        )

    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        row_ins = await conn.fetchrow(
            """
            INSERT INTO contact_notes (contact_id, body, visibility, created_by)
            VALUES ($1, $2, $3, $4)
            RETURNING id
            """,
            contact_id,
            noi_dung,
            visibility,
            actor_id,
        )
        await db.log_event(
            "contact.note_added",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            note_id=str(row_ins["id"]),
            visibility=visibility,
        )
        row = await conn.fetchrow(
            """
            SELECT n.id, n.contact_id, n.body, n.visibility,
                   n.created_by, n.updated_by, n.created_at, n.updated_at,
                   nd_aut.ho_ten AS author_ho_ten,
                   nd_aut.ten_dang_nhap AS author_ten_dang_nhap,
                   NULL::text AS updated_ho_ten,
                   NULL::text AS updated_ten_dang_nhap
            FROM contact_notes n
            LEFT JOIN nguoi_dung nd_aut ON nd_aut.id = n.created_by
            WHERE n.id = $1
            """,
            row_ins["id"],
        )
    return _dinh_dang_ghi_chu(row, can_view_pii=can_view_pii)


async def cap_nhat_ghi_chu_khach(
    conn: Any,
    *,
    contact_id: UUID,
    note_id: UUID,
    body: str | None,
    visibility: str | None,
    actor_id: UUID,
    actor_username: str,
    la_quan_ly_ghi_chu: bool,
    can_view_pii: bool = False,
) -> dict[str, Any]:
    """Chỉnh sửa ghi chú theo `QD-04` & `F-10`: bảo toàn `created_by` ban đầu, fail-closed khi thiếu quyền PII."""
    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        cu = await conn.fetchrow(
            "SELECT * FROM contact_notes WHERE id = $1 AND contact_id = $2 FOR UPDATE",
            note_id,
            contact_id,
        )
        if cu is None:
            raise LoiNghiepVuKhachHang(404, "NOTE_NOT_FOUND", "Không tìm thấy ghi chú.")
        # Không làm lộ sự tồn tại của ghi chú 'manager' cho nhân viên không có quyền quản lý
        if cu["visibility"] == "manager" and not la_quan_ly_ghi_chu:
            raise LoiNghiepVuKhachHang(404, "NOTE_NOT_FOUND", "Không tìm thấy ghi chú.")

        la_tac_gia = cu["created_by"] is not None and str(cu["created_by"]) == str(actor_id)
        if not la_tac_gia and not la_quan_ly_ghi_chu:
            raise LoiNghiepVuKhachHang(
                403,
                "NOTE_NOT_AUTHOR",
                "Bạn chỉ được chỉnh sửa ghi chú do chính mình tạo.",
            )
        da_co_nguoi_khac_sua = cu.get("updated_by") is not None and str(cu["updated_by"]) != str(actor_id)
        if not can_view_pii and (da_co_nguoi_khac_sua or co_kha_nang_chua_pii_van_ban(str(cu["body"]))):
            raise LoiNghiepVuKhachHang(
                403,
                "PII_NOTE_EDIT_FORBIDDEN",
                "Ghi chú này đã được quản lý cập nhật hoặc chứa dữ liệu cá nhân đang được bảo vệ; cần quyền PII để chỉnh sửa.",
            )

        noi_dung_moi = str(cu["body"]) if body is None else body.strip()
        if not noi_dung_moi or len(noi_dung_moi) > 5000:
            raise LoiNghiepVuKhachHang(422, "INVALID_NOTE_BODY", "Nội dung ghi chú phải từ 1 đến 5000 ký tự.")
        if not can_view_pii and co_kha_nang_chua_pii_van_ban(noi_dung_moi):
            raise LoiNghiepVuKhachHang(
                403,
                "PII_IN_TEAM_NOTE_FORBIDDEN",
                "Không được lưu dữ liệu định danh hoặc thông tin nhạy cảm (PII) vào ghi chú chung khi chưa có quyền PII.",
            )

        vis_moi = str(cu["visibility"]) if visibility is None else visibility
        if vis_moi not in ("team", "manager"):
            raise LoiNghiepVuKhachHang(422, "INVALID_NOTE_VISIBILITY", "Phạm vi ghi chú chỉ nhận 'team' hoặc 'manager'.")
        if vis_moi == "manager" and not la_quan_ly_ghi_chu:
            raise LoiNghiepVuKhachHang(
                403,
                "MANAGER_NOTE_FORBIDDEN",
                "Chỉ quản lý kênh mới được đặt phạm vi ghi chú 'Chỉ quản lý'.",
            )

        await conn.execute(
            """
            UPDATE contact_notes
            SET body = $3,
                visibility = $4,
                updated_by = $5,
                updated_at = now()
            WHERE id = $1 AND contact_id = $2
            """,
            note_id,
            contact_id,
            noi_dung_moi,
            vis_moi,
            actor_id,
        )
        await db.log_event(
            "contact.note_updated",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            note_id=str(note_id),
            visibility=vis_moi,
            original_author_id=str(cu["created_by"]) if cu["created_by"] else None,
        )
        row = await conn.fetchrow(
            """
            SELECT n.id, n.contact_id, n.body, n.visibility,
                   n.created_by, n.updated_by, n.created_at, n.updated_at,
                   nd_aut.ho_ten AS author_ho_ten,
                   nd_aut.ten_dang_nhap AS author_ten_dang_nhap,
                   nd_upd.ho_ten AS updated_ho_ten,
                   nd_upd.ten_dang_nhap AS updated_ten_dang_nhap
            FROM contact_notes n
            LEFT JOIN nguoi_dung nd_aut ON nd_aut.id = n.created_by
            LEFT JOIN nguoi_dung nd_upd ON nd_upd.id = n.updated_by
            WHERE n.id = $1
            """,
            note_id,
        )
    return _dinh_dang_ghi_chu(row, can_view_pii=can_view_pii)


async def xoa_ghi_chu_khach(
    conn: Any,
    *,
    contact_id: UUID,
    note_id: UUID,
    actor_id: UUID,
    actor_username: str,
    la_quan_ly_ghi_chu: bool,
    can_view_pii: bool = False,
) -> dict[str, Any]:
    async with conn.transaction():
        await _khoa_khach_hoat_dong_trong_tx(conn, contact_id)
        cu = await conn.fetchrow(
            "SELECT id, body, visibility, created_by, updated_by FROM contact_notes WHERE id = $1 AND contact_id = $2 FOR UPDATE",
            note_id,
            contact_id,
        )
        if cu is None:
            raise LoiNghiepVuKhachHang(404, "NOTE_NOT_FOUND", "Không tìm thấy ghi chú.")
        if cu["visibility"] == "manager" and not la_quan_ly_ghi_chu:
            raise LoiNghiepVuKhachHang(404, "NOTE_NOT_FOUND", "Không tìm thấy ghi chú.")

        la_tac_gia = cu["created_by"] is not None and str(cu["created_by"]) == str(actor_id)
        if not la_tac_gia and not la_quan_ly_ghi_chu:
            raise LoiNghiepVuKhachHang(
                403,
                "NOTE_NOT_AUTHOR",
                "Bạn chỉ được xóa ghi chú do chính mình tạo.",
            )
        da_co_nguoi_khac_sua = cu.get("updated_by") is not None and str(cu["updated_by"]) != str(actor_id)
        if not can_view_pii and not la_quan_ly_ghi_chu and (
            da_co_nguoi_khac_sua or co_kha_nang_chua_pii_van_ban(str(cu["body"]))
        ):
            raise LoiNghiepVuKhachHang(
                403,
                "PII_NOTE_DELETE_FORBIDDEN",
                "Ghi chú này đã được quản lý cập nhật hoặc chứa dữ liệu cá nhân đang được bảo vệ; cần quyền PII để xóa.",
            )

        await conn.execute("DELETE FROM contact_notes WHERE id = $1 AND contact_id = $2", note_id, contact_id)
        await db.log_event(
            "contact.note_deleted",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            note_id=str(note_id),
            visibility=str(cu["visibility"]),
        )
    return {"deleted": True, "note_id": str(note_id)}


# ============================================================================
# 6. Lịch sử đơn hàng B1-Lean + Legacy không trùng lặp, đúng scope (KH-20)
# ============================================================================


async def truy_van_lich_su_don_khach(
    conn: Any,
    *,
    contact_id: UUID,
    user_id: UUID,
    xem_tat_ca_don: bool,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Đọc lịch sử đơn hàng của một hồ sơ Customer 360 (`KH-20`).

    - Gồm đơn có `o.contact_id = $1` trực tiếp (kể cả đơn không gắn hội thoại `o.conversation_id IS NULL`)
      VÀ đơn legacy chưa có `o.contact_id` (`o.contact_id IS NULL AND cv.contact_id = $1`).
    - TUYỆT ĐỐI KHÔNG truy vấn bừa theo `o.erp_customer_id` để tránh làm lộ đơn của hồ sơ khác sau unmerge.
    - Dùng `LATERAL (... LIMIT 1)` cho yêu cầu vận đơn và lệnh treo để không bao giờ nhân đôi dòng đơn hàng.
    - Kiểm tra phạm vi kênh chặt cho từng đơn thông qua `sql_dieu_kien_pham_vi_don` dùng chung với module Đơn hàng
      (đơn gắn hội thoại phải thuộc kênh hội thoại mà người xem là thành viên; đơn trực tiếp `conversation_id IS NULL`
      là đơn hàng nội bộ dùng chung hiển thị cho tài khoản đã được phép mở hồ sơ khách này và có `don.doc`).
    """
    if isinstance(limit, bool) or limit < 1 or limit > 200:
        raise LoiNghiepVuKhachHang(422, "INVALID_PAGINATION_LIMIT", "Tham số limit phải nằm trong khoảng 1..200.")
    if isinstance(offset, bool) or offset < 0:
        raise LoiNghiepVuKhachHang(422, "INVALID_PAGINATION_OFFSET", "Tham số offset không được âm.")

    co_cot_b1 = bool(
        await conn.fetchval(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'orders' AND column_name = 'che_do_giao_dich'
            """
        )
    )
    co_bang_cmd = bool(
        await conn.fetchval("SELECT to_regclass('public.commerce_commands') IS NOT NULL")
    )
    co_bang_wb = bool(
        await conn.fetchval("SELECT to_regclass('public.shipping_waybill_requests') IS NOT NULL")
    )

    if co_cot_b1:
        sql_so_huu_don = "(o.contact_id = $1 OR (o.contact_id IS NULL AND cv.contact_id = $1))"
    else:
        sql_so_huu_don = "(cv.contact_id = $1)"

    sql_pham_vi_don = f"""
        {sql_khong_phai_don_phong_thu("o")}
        AND (cv.id IS NULL OR {sql_khong_phai_hoi_thoai_phong_thu("cv")})
        AND {sql_so_huu_don}
        AND {sql_dieu_kien_pham_vi_don("$3", "$2", alias_order="o")}
    """

    total = int(
        await conn.fetchval(
            f"""
            SELECT COUNT(*)::int
            FROM orders o
            LEFT JOIN conversations cv ON cv.id = o.conversation_id
            WHERE {sql_pham_vi_don}
            """,
            contact_id,
            user_id,
            xem_tat_ca_don,
        )
        or 0
    )

    sql_wb_join = (
        """
        LEFT JOIN LATERAL (
            SELECT rw.trang_thai
            FROM shipping_waybill_requests rw
            WHERE rw.order_id = o.id
            ORDER BY rw.created_at DESC NULLS LAST
            LIMIT 1
        ) r ON TRUE
        """
        if co_bang_wb
        else "LEFT JOIN LATERAL (SELECT NULL::text AS trang_thai) r ON TRUE"
    )

    sql_cmd_col = (
        """
        EXISTS (
            SELECT 1 FROM commerce_commands cc_u
            WHERE cc_u.order_id = o.id
              AND cc_u.status IN ('unknown_timeout', 'pending_reconcile', 'manual_required')
        ) AS has_pending_command
        """
        if co_bang_cmd
        else "FALSE AS has_pending_command"
    )

    rows = await conn.fetch(
        f"""
        SELECT o.*,
               cv.nen_tang AS cv_nen_tang,
               cv.channel AS cv_channel,
               cv_acc.channel AS cv_acc_channel,
               r.trang_thai AS van_don_trang_thai_yeucau,
               {sql_cmd_col}
        FROM orders o
        LEFT JOIN conversations cv ON cv.id = o.conversation_id
        LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv.account_id
        {sql_wb_join}
        WHERE {sql_pham_vi_don}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT $4 OFFSET $5
        """,
        contact_id,
        user_id,
        xem_tat_ca_don,
        limit,
        offset,
    )

    items: list[dict[str, Any]] = []
    for row_rec in rows:
        r = dict(row_rec)
        che_do = str(r.get("che_do_giao_dich") or "legacy")
        tong_tien_legacy = int(r.get("tong_tien") or 0)
        tai_chinh = tom_tat_tai_chinh_va_cod_don(r)
        payable = int(tai_chinh["payable_total_vnd"])

        nen_tang_chuan = xac_dinh_nen_tang(
            r.get("cv_nen_tang"),
            r.get("cv_acc_channel"),
            r.get("cv_channel"),
            r.get("channel"),
        ) or str(r.get("channel") or "noi_bo")

        axes = {
            "phe_duyet": str(r.get("trang_thai_phe_duyet") or ("cho_duyet" if r.get("trang_thai") == "cho_duyet" else "khong_can")),
            "thuong_mai": str(
                r.get("trang_thai_thuong_mai")
                or (
                    "da_huy"
                    if r.get("trang_thai") == "da_huy"
                    else ("da_xac_nhan" if r.get("trang_thai") in ("da_chot", "da_giao") else "yeu_cau_dat_hang")
                )
            ),
            "giu_hang": str(r.get("trang_thai_giu_hang") or "chua_giu"),
            "van_chuyen": str(r.get("trang_thai_van_chuyen") or "chua_tao_van_don"),
            "thanh_toan": str(tai_chinh["trang_thai_thanh_toan"]),
            "doi_tra": str(r.get("trang_thai_doi_tra") or "khong_co"),
            "hoan_tien": str(tai_chinh["trang_thai_hoan_tien"]),
            "dong_bo": str(r.get("trang_thai_dong_bo") or "chua_dong_bo"),
        }

        items.append(
            {
                "id": str(r["id"]),
                "ma_don": str(r["ma_don"]),
                "che_do_giao_dich": che_do,
                "contact_id": str(r["contact_id"]) if r.get("contact_id") else str(contact_id),
                "conversation_id": str(r["conversation_id"]) if r.get("conversation_id") else None,
                "created_at": _dinh_dang_iso_vn(r.get("created_at")),
                "updated_at": _dinh_dang_iso_vn(r.get("updated_at")),
                "erp_ma_don": r.get("erp_ma_don"),
                "erp_customer_id": r.get("erp_customer_id"),
                "erp_delivery_note": r.get("erp_delivery_note"),
                "erp_order_revision": int(r.get("erp_order_revision") or 0),
                "applied_policy_code": r.get("applied_policy_code"),
                "applied_voucher_code": r.get("applied_voucher_code"),
                "goods_subtotal_vnd": int(tai_chinh["goods_subtotal_vnd"]),
                "promo_discount_vnd": int(tai_chinh["promo_discount_vnd"]),
                "goods_net_total_vnd": int(tai_chinh["goods_net_total_vnd"]),
                "shipping_fee_vnd": int(tai_chinh["shipping_fee_vnd"]),
                "shipping_fee_discount_vnd": int(tai_chinh["shipping_discount_vnd"]),
                "payable_total_vnd": payable,
                "paid_amount_vnd": int(tai_chinh["actual_received_vnd"]),
                "remaining_payable_vnd": int(tai_chinh["remaining_payable_vnd"]),
                "tong_tien": payable if che_do == "b1_lean" else tong_tien_legacy,
                "trang_thai": r.get("trang_thai"),
                "trang_thai_giao_hang": r.get("trang_thai_giao_hang"),
                "ma_van_don": r.get("ma_van_don"),
                "van_don_trang_thai_yeucau": r.get("van_don_trang_thai_yeucau")
                or ("confirmed" if str(r.get("ma_van_don") or "").strip() else "not_sent"),
                "axes": axes,
                "has_pending_command": bool(r.get("has_pending_command")),
                "channel": r.get("channel"),
                "nen_tang_chuan": nen_tang_chuan,
            }
        )

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total,
    }

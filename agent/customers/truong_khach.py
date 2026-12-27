"""
Trường thông tin khách do người vận hành tự thêm.

VÌ SAO KIỂM KIỂU Ở ĐÂY CHỨ KHÔNG CHỈ Ở GIAO DIỆN
-------------------------------------------------
Dashboard vẽ ô nhập theo kiểu: `so` ra ô số, `chon` ra danh sách. Nếu chỉ
dựa vào đó thì mọi thứ trông đúng — cho tới khi có ai gọi API trực tiếp,
hoặc dashboard được sửa, hoặc một bản cũ còn mở trong tab nào đó.

Khi ấy `so` nhận một chuỗi, `chon` nhận một giá trị không có trong danh
sách, và nó LƯU ĐƯỢC. Không lỗi. Màn hình sau đó hiện một ô rỗng, hoặc một
giá trị lạ, và không ai truy được nó vào từ đâu.

Đây đúng nguyên tắc của repo: ràng buộc nằm trong MÃ, không nằm trong giao
diện — cùng lý lẽ với sáu lớp lưới trong `agent/ai_agent/agent.py`.

VÌ SAO `bat_buoc` CHỈ ÉP LÚC GHI
---------------------------------
Thêm một trường bắt buộc hôm nay không làm cho 400 hồ sơ khách cũ trở nên
sai. Ép lúc ĐỌC là màn Khách hàng vỡ với toàn bộ dữ liệu có sẵn; ép lúc ghi
là từ nay ai sửa hồ sơ thì phải điền nốt.
"""
from __future__ import annotations

from datetime import date
from typing import Any

KIEU = ("chu", "so", "ngay", "chon", "nhieu_chon", "dung_sai")

NHAN_KIEU = {
    "chu": "Chữ",
    "so": "Số",
    "ngay": "Ngày",
    "chon": "Chọn một",
    "nhieu_chon": "Chọn nhiều",
    "dung_sai": "Đúng / sai",
}

MA_TOI_DA = 40
SO_TRUONG_TOI_DA = 40

# Khóa kỹ thuật nội bộ trên `contacts.profile` — không cho phép đặt trùng làm mã trường tùy chỉnh.
MA_HE_THONG_DAT_TRUOC = frozenset({
    "created_from",
    "backfilled",
    "erp_customer_id",
    "erp_customer_lease_owner",
    "erp_customer_lease_until",
    "zalo_group",
    "is_group",
})


class TruongHong(ValueError):
    """Giá trị không hợp với định nghĩa trường."""


def kiem_ma(ma: str) -> str:
    """
    `ma` là KHOÁ trong `contacts.profile`, nên nó phải là định danh an toàn.

    Không chấp nhận dấu tiếng Việt, khoảng trắng, dấu chấm: khoá JSONB có
    dấu chấm làm mọi truy vấn đường dẫn (`profile -> 'a.b'`) trở nên mơ hồ,
    và người viết truy vấn sau này sẽ không đoán ra vì sao nó không khớp.
    """
    import re

    if not re.fullmatch(r"[a-z][a-z0-9_]{0,%d}" % (MA_TOI_DA - 1), ma or ""):
        raise TruongHong(
            f"Mã trường không hợp lệ: {ma!r}. Chỉ dùng chữ thường không dấu, "
            f"số và gạch dưới; bắt đầu bằng chữ; tối đa {MA_TOI_DA} ký tự."
        )
    if ma in MA_HE_THONG_DAT_TRUOC:
        raise TruongHong(
            f"Mã trường {ma!r} là khóa kỹ thuật đặt trước của hệ thống; vui lòng chọn mã khác."
        )
    return ma


def _kiem_ngay(gia_tri: Any, nhan: str) -> str:
    if not isinstance(gia_tri, str):
        raise TruongHong(f"“{nhan}” phải là ngày dạng YYYY-MM-DD.")
    try:
        date.fromisoformat(gia_tri)
    except ValueError as exc:
        raise TruongHong(
            f"“{nhan}” không phải ngày hợp lệ: {gia_tri!r}. Dùng YYYY-MM-DD."
        ) from exc
    return gia_tri


def kiem_gia_tri(dinh_nghia: dict, gia_tri: Any) -> Any:
    """
    Ép một giá trị về đúng kiểu của trường, hoặc NÉM.

    Trả về giá trị đã chuẩn hoá — không trả `None` khi hỏng: trả `None` là
    lưu một ô rỗng thay cho dữ liệu người dùng vừa gõ, và họ không biết.
    """
    kieu = dinh_nghia["kieu"]
    nhan = dinh_nghia.get("nhan") or dinh_nghia["ma"]

    if gia_tri is None or gia_tri == "":
        if dinh_nghia.get("bat_buoc"):
            raise TruongHong(f"“{nhan}” là trường bắt buộc.")
        return None

    if kieu == "chu":
        if not isinstance(gia_tri, str):
            raise TruongHong(f"“{nhan}” phải là chữ.")
        if len(gia_tri) > 2000:
            raise TruongHong(f"“{nhan}” dài quá 2000 ký tự.")
        return gia_tri.strip()

    if kieu == "so":
        # `bool` là con của `int` trong Python, nên `isinstance(True, int)`
        # là True. Không loại nó ra thì `True` lặng lẽ lưu thành 1 — sai
        # kiểu mà không nổ, và sáu tháng sau có một cột "Tuổi" toàn số 1.
        #
        # Loại ra rồi nó rơi xuống nhánh ép chuỗi, `float("True")` ném, và
        # người gửi nhận 422 nói rõ trường nào. Đó mới là thứ đáng có.
        if isinstance(gia_tri, bool) or not isinstance(gia_tri, (int, float)):
            try:
                return float(str(gia_tri).replace(",", "."))
            except (TypeError, ValueError) as exc:
                raise TruongHong(f"“{nhan}” phải là số.") from exc
        return float(gia_tri)

    if kieu == "ngay":
        return _kiem_ngay(gia_tri, nhan)

    if kieu == "dung_sai":
        if isinstance(gia_tri, bool):
            return gia_tri
        if str(gia_tri).lower() in ("true", "1", "co", "có"):
            return True
        if str(gia_tri).lower() in ("false", "0", "khong", "không"):
            return False
        raise TruongHong(f"“{nhan}” phải là đúng hoặc sai.")

    cho_phep = list(dinh_nghia.get("lua_chon") or [])

    if kieu == "chon":
        if gia_tri not in cho_phep:
            raise TruongHong(
                f"“{nhan}” chỉ nhận: {', '.join(map(str, cho_phep))}. "
                f"Nhận được: {gia_tri!r}")
        return gia_tri

    if kieu == "nhieu_chon":
        if not isinstance(gia_tri, list):
            raise TruongHong(f"“{nhan}” phải là danh sách lựa chọn.")
        la = [g for g in gia_tri if g not in cho_phep]
        if la:
            raise TruongHong(
                f"“{nhan}” có lựa chọn không hợp lệ: "
                f"{', '.join(map(str, la))}")
        # Bỏ trùng nhưng GIỮ THỨ TỰ người dùng chọn: `set` làm thứ tự nhảy
        # mỗi lần tải trang, và người ta tưởng dữ liệu bị đổi.
        da_thay: list[Any] = []
        for g in gia_tri:
            if g not in da_thay:
                da_thay.append(g)
        return da_thay

    raise TruongHong(f"Kiểu trường không biết: {kieu!r}")


def kiem_ho_so(dinh_nghia: list[dict], gui_len: dict[str, Any]) -> dict[str, Any]:
    """
    Kiểm cả cụm giá trị gửi lên, trả về bản đã chuẩn hoá.

    Khoá LẠ thì NÉM chứ không bỏ qua.

    Bỏ qua im lặng là kịch bản tệ nhất ở đây: người vận hành vừa xoá một
    trường, dashboard cũ trong tab kia vẫn gửi khoá cũ lên, máy chủ nuốt, và
    họ thấy "đã lưu" trong khi dữ liệu vừa gõ không đi đâu cả.
    """
    theo_ma = {d["ma"]: d for d in dinh_nghia}
    la = sorted(set(gui_len) - set(theo_ma))
    if la:
        raise TruongHong(
            f"Không có trường: {', '.join(la)}. "
            "Có thể trường vừa bị xoá — tải lại trang.")

    ra: dict[str, Any] = {}
    for ma, d in theo_ma.items():
        if ma not in gui_len:
            continue
        sach = kiem_gia_tri(d, gui_len[ma])
        if sach is not None:
            if d.get("la_du_lieu_ca_nhan") and isinstance(sach, str) and "*" in sach:
                nhan = d.get("nhan") or ma
                raise TruongHong(
                    f"“{nhan}” chứa ký tự che PII ('*'); không chấp nhận giá trị đã che làm dữ liệu thật."
                )
            ra[ma] = sach
    return ra


def chuan_bi_gop_profile_truong_khach(
    source_profile: dict[str, Any] | None,
    target_profile: dict[str, Any] | None,
    dinh_nghia: list[dict[str, Any]],
    *,
    merge_id: str | None = None,
    source_contact_id: str | None = None,
    target_contact_id: str | None = None,
    source_version: int = 1,
    target_version_after_merge: int = 1,
    source_field_versions: dict[str, int] | None = None,
    target_field_versions: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Chuẩn bị dữ liệu trường tùy chỉnh theo từng bước Merge phục vụ Phase 2 (`KH-08`, `F-01`).

    - Tách bạch các khóa kỹ thuật (`MA_HE_THONG_DAT_TRUOC`) khỏi các trường tùy chỉnh nghiệp vụ.
    - Ưu tiên giữ nguyên giá trị hiện có trên `target`; chỉ bù các trường tùy chỉnh đang trống từ `source`.
    - Ghi lại `copied_fields` kèm `copied_at_target_version` và `target_field_versions` trên cột tách biệt
      `contacts.profile_field_versions` để khi Unmerge KHÔNG chỉ dựa vào so sánh giá trị hiện tại (chống lỗi A-B-A
      khi nhân viên sửa rồi đổi lại đúng giá trị cũ sau khi gộp).
    """
    src = dict(source_profile or {})
    dst = dict(target_profile or {})
    src_fver = {str(k): int(v) for k, v in (source_field_versions or {}).items()}
    dst_fver = {str(k): int(v) for k, v in (target_field_versions or {}).items()}
    tap_ma_tuy_chinh = {str(d["ma"]) for d in dinh_nghia if d.get("ma")} | (
        (set(src) | set(dst)) - set(MA_HE_THONG_DAT_TRUOC)
    )

    src_custom = {k: src[k] for k in sorted(tap_ma_tuy_chinh) if k in src and src[k] not in (None, "")}
    dst_custom = {k: dst[k] for k in sorted(tap_ma_tuy_chinh) if k in dst and dst[k] not in (None, "")}

    merged_profile = dict(dst)
    merged_field_versions = dict(dst_fver)
    copied_keys: list[str] = []
    copied_fields: dict[str, dict[str, Any]] = {}
    conflicting_keys: dict[str, dict[str, Any]] = {}
    ver_mark = int(target_version_after_merge)

    for k, v in src_custom.items():
        if k not in dst_custom:
            merged_profile[k] = v
            merged_field_versions[k] = ver_mark
            copied_keys.append(k)
            copied_fields[k] = {
                "copied_value": v,
                "copied_at_target_version": ver_mark,
                "prev_target_field_version": dst_fver.get(k),
            }
        elif dst_custom[k] != v:
            conflicting_keys[k] = {"source": v, "target": dst_custom[k]}

    return {
        "merged_target_profile": merged_profile,
        "merged_target_field_versions": merged_field_versions,
        "copied_keys": copied_keys,
        "conflicting_keys": conflicting_keys,
        "snapshot": {
            "merge_id": merge_id,
            "from_contact_id": source_contact_id,
            "to_contact_id": target_contact_id,
            "source_version_before": int(source_version),
            "target_version_after_merge": ver_mark,
            "source_custom_fields": src_custom,
            "source_field_versions_before": src_fver,
            "target_custom_fields": dst_custom,
            "target_field_versions_before": dst_fver,
            "copied_keys": copied_keys,
            "copied_fields": copied_fields,
        },
    }


def chuan_bi_hoan_tac_profile_truong_khach(
    current_target_profile: dict[str, Any] | None,
    merge_custom_snapshot: dict[str, Any],
    *,
    current_target_field_versions: dict[str, int] | None = None,
    source_status: str = "merged",
    target_status: str = "active",
) -> dict[str, Any]:
    """Khôi phục trường tùy chỉnh cho một bước Unmerge theo thứ tự LIFO (`F-01`).

    - Khôi phục `source` về đúng `source_custom_fields` và `source_field_versions_before` của bước merge này.
    - Trên `target`:
      + Bảo toàn mọi trường mới được điền sau khi gộp và mọi trường nhân viên đã chỉnh sửa sau khi gộp.
      + Xác định chỉnh sửa sau merge dựa trên `current_target_field_versions[k] > copied_at_target_version`
        (kể cả khi giá trị hiện tại trùng lại `copied_value`), KHÔNG chỉ dựa vào so sánh giá trị!
      + Nếu thiếu metadata phiên bản trường trên bản ghi cũ và giá trị không rõ nguồn gốc, đưa vào `manual_review_keys`
        và giữ nguyên trên `target` thay vì xóa mù quáng.
    """
    if source_status != "merged":
        raise ValueError("Hồ sơ nguồn không ở trạng thái 'merged'; không thể hoàn tác.")
    if target_status != "active":
        raise ValueError("Hồ sơ đích không còn 'active'; bắt buộc hoàn tác theo thứ tự LIFO từ lần gộp mới nhất.")

    cur_dst = dict(current_target_profile or {})
    has_fver_tracking = current_target_field_versions is not None
    cur_fver = {str(k): int(v) for k, v in (current_target_field_versions or {}).items()}

    copied_fields: dict[str, dict[str, Any]] = dict(merge_custom_snapshot.get("copied_fields") or {})
    removed_from_target: list[str] = []
    preserved_post_merge_edits: list[str] = []
    manual_review_keys: list[str] = []

    next_target_profile = dict(cur_dst)
    next_target_fver = dict(cur_fver)

    for k, meta in copied_fields.items():
        if k not in next_target_profile:
            # Nhân viên đã chủ động xóa ô này trên target sau khi gộp -> tôn trọng thao tác sau merge.
            preserved_post_merge_edits.append(k)
            continue

        copied_val = meta.get("copied_value")
        copied_ver = meta.get("copied_at_target_version")
        cur_val = next_target_profile[k]

        if not has_fver_tracking or copied_ver is None or k not in cur_fver:
            # Thiếu bằng chứng phiên bản trường -> không tự đoán bằng so sánh giá trị; giữ nguyên trên target và báo đối soát!
            manual_review_keys.append(k)
            continue

        if int(cur_fver[k]) > int(copied_ver) or cur_val != copied_val:
            # Nhân viên đã cập nhật trường này trên target sau khi gộp (kể cả sửa đi rồi sửa lại về cùng giá trị!) -> BẢO TOÀN!
            preserved_post_merge_edits.append(k)
            continue

        next_target_profile.pop(k, None)
        prev_fver = meta.get("prev_target_field_version")
        if prev_fver is None:
            next_target_fver.pop(k, None)
        else:
            next_target_fver[k] = int(prev_fver)
        removed_from_target.append(k)

    return {
        "from_contact_id": merge_custom_snapshot.get("from_contact_id"),
        "restored_source_profile": dict(merge_custom_snapshot.get("source_custom_fields") or {}),
        "restored_source_field_versions": {
            str(k): int(v)
            for k, v in (merge_custom_snapshot.get("source_field_versions_before") or {}).items()
        },
        "updated_target_profile": next_target_profile,
        "updated_target_field_versions": next_target_fver,
        "removed_from_target": removed_from_target,
        "preserved_post_merge_edits": preserved_post_merge_edits,
        "manual_review_keys": manual_review_keys,
    }

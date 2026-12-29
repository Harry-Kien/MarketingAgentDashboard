"""
Chốt PHÍA MÁY CHỦ cho quy tắc «nhập phí vận chuyển tay» của báo giá đơn hàng.

VÌ SAO CÓ TỆP NÀY
-----------------
Quy tắc nghiệp vụ: khi hãng vận chuyển đã sẵn sàng tính phí, chỉ người có
`don.duyet` hoặc `cau_hinh.sua` mới được tự gõ phí ship / giảm phí ship; người
khác phải dùng phí do hãng tính. Trước đây quy tắc ấy CHỈ là hai cờ gửi cho
giao diện (`co_ngoai_le_phi_thu_cong`, `cho_phep_nhap_phi_thu_cong`): giao diện
ẩn ô nhập, còn `tao_bao_gia_song` nhận nguyên `shipping_fee_vnd` /
`shipping_discount_vnd` người gọi gửi lên. Nhân viên chỉ có `don.tao` gửi thẳng
yêu cầu là đặt được phí ship 0đ. Ràng buộc nằm trong mã, không nằm ở chỗ ẩn nút.

Cờ của giao diện và chốt ở đây dùng CHUNG `co_ngoai_le_phi_thu_cong` /
`cho_phep_nhap_phi_thu_cong` — hai nơi tự viết lại điều kiện là hai nơi sẽ lệch.

VÌ SAO HAI BƯỚC
---------------
Phí hãng phụ thuộc giá trị hàng khai báo (bảo hiểm), mà giá trị ấy chỉ có sau
khi ERPNext báo giá. Nên:
- `kiem_phi_ship_tu_khai` chạy TRƯỚC khi gọi ERPNext: chặn ngay giảm phí tự khai
  và yêu cầu thiếu địa chỉ, không tốn một lượt báo giá.
- `doi_chieu_phi_voi_hang` chạy SAU báo giá ERPNext, TRƯỚC khi lưu Quote
  Snapshot: máy chủ tự hỏi lại hãng bằng đúng tham số giao diện dùng khi bấm
  «Tính phí vận chuyển» (địa chỉ, mã hàng + số lượng, tạm tính hàng trước ưu
  đãi) rồi so với số gửi lên. Lệch thì TỪ CHỐI, không lặng lẽ sửa số.

VÌ SAO ĐĂNG KÝ CHỨ KHÔNG NHẬP `agent.shipping.service`
------------------------------------------------------
Vận chuyển đứng trên thương mại và đã nhập `agent.commerce.service`; nhập ngược
lại là vòng phụ thuộc mà `tests/unit/architecture/test_ranh_gioi_phu_thuoc.py`
cấm (xem `cong_van_chuyen.py`, cùng lý do). `agent/shipping/service.py` tự đăng
ký hai hàm ở cuối tệp. Thiếu đăng ký thì NỔ: bỏ qua chốt khi chưa nạp vận chuyển
là mở lại đúng lỗ này mà không ai biết.

GIỚI HẠN ĐÃ BIẾT (cần chủ dự án quyết, không tự bịa quy tắc ở đây)
-----------------------------------------------------------------
Chốt xác nhận phí khớp hãng cho địa chỉ KHAI LÚC BÁO GIÁ. Địa chỉ chốt đơn
(`/xac-nhan-truc-tiep`, `/yeu-cau-cho-duyet`) và luồng «sửa thông tin giao hàng»
(DH-05, cố ý giữ nguyên phí khi đổi địa chỉ) không bị ràng với địa chỉ ấy.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai
from agent.commerce.noi_dung_don import _items_tu_json
from agent.security.xac_thuc import duoc_phep

log = logging.getLogger(__name__)

QUYEN_NGOAI_LE_PHI_THU_CONG: tuple[str, ...] = ("don.duyet", "cau_hinh.sua")

MA_GIAM_PHI_CAN_QUYEN = "SHIPPING_DISCOUNT_REQUIRES_PRIVILEGE"
MA_THIEU_DIA_CHI_DOI_CHIEU = "SHIPPING_FEE_VERIFICATION_ADDRESS_REQUIRED"
MA_KHONG_DOI_CHIEU_DUOC = "SHIPPING_FEE_VERIFICATION_UNAVAILABLE"
MA_PHI_KHONG_KHOP_HANG = "SHIPPING_FEE_NOT_CARRIER_CALCULATED"

HamDocCauHinh = Callable[[], Awaitable[dict[str, Any]]]
HamTinhPhi = Callable[..., Awaitable[dict[str, Any]]]

_HAM_DOC_CAU_HINH: HamDocCauHinh | None = None
_HAM_TINH_PHI: HamTinhPhi | None = None


def dang_ky_cong_phi_van_chuyen(*, doc_cau_hinh: HamDocCauHinh, tinh_phi: HamTinhPhi) -> None:
    """Phía vận chuyển trao `cau_hinh_van_chuyen_hien_tai` và `tinh_phi_van_chuyen` của mình."""
    global _HAM_DOC_CAU_HINH, _HAM_TINH_PHI
    _HAM_DOC_CAU_HINH = doc_cau_hinh
    _HAM_TINH_PHI = tinh_phi


def _lay_cong() -> tuple[HamDocCauHinh, HamTinhPhi]:
    if _HAM_DOC_CAU_HINH is None or _HAM_TINH_PHI is None:
        raise RuntimeError(
            "THIEU_DANG_KY_CONG_PHI_VAN_CHUYEN: chưa có hàm đọc cấu hình / tính phí của hãng — "
            "`agent.shipping.service` chưa được nạp. Không tạo báo giá cho người không có ngoại lệ "
            "khi chưa kiểm được phí ship; nhập `agent.shipping.service` ở điểm vào của tiến trình."
        )
    return _HAM_DOC_CAU_HINH, _HAM_TINH_PHI


def co_ngoai_le_phi_thu_cong(nguoi: Mapping[str, Any] | None) -> bool:
    """Người này có được tự gõ phí ship / giảm phí ship kể cả khi hãng đã sẵn sàng không."""
    return any(duoc_phep(dict(nguoi or {}), q) for q in QUYEN_NGOAI_LE_PHI_THU_CONG)


def cho_phep_nhap_phi_thu_cong(nguoi: Mapping[str, Any] | None, *, san_sang_tinh_phi: bool) -> bool:
    """Điều kiện duy nhất của quy tắc; cờ gửi giao diện và chốt máy chủ cùng đọc ở đây."""
    return (not san_sang_tinh_phi) or co_ngoai_le_phi_thu_cong(nguoi)


@dataclass(frozen=True, slots=True)
class PhieuDoiChieuPhi:
    """Việc còn nợ sau bước kiểm trước: phải hỏi lại hãng rồi mới được lưu báo giá."""

    khach_dia_chi: str
    phi_gui_len_vnd: int
    ten_nguoi_goi: str


def _chuan_dia_chi(dia_chi: Any) -> str:
    return " ".join(str(dia_chi or "").split()).casefold()


def _gio_theo_ma(items: Any) -> dict[str, int]:
    """Gộp giỏ về `{mã: số lượng}`; dòng không đọc được số lượng làm cả giỏ thành «không so được»."""
    gop: dict[str, int] = {}
    if not isinstance(items, (str, list, tuple)):
        return gop
    for it in _items_tu_json(items):
        ma = str(it.get("item_code") or it.get("ma") or "").strip()
        sl = it.get("qty") if it.get("qty") is not None else it.get("so_luong")
        if not ma or isinstance(sl, bool) or not isinstance(sl, int):
            return {}
        gop[ma] = gop.get(ma, 0) + sl
    return gop


def _la_phi_ke_thua_cua_don(
    don_sua: Mapping[str, Any],
    *,
    phi_vnd: int,
    dia_chi: str,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """
    Phí giữ nguyên của đơn đang sửa, khi địa chỉ và giỏ hàng cũng giữ nguyên, không phải phí tự khai.

    Cùng điều kiện giao diện dùng để quyết «phí cũ còn hợp lệ» (vân tay địa chỉ + mã:số lượng).
    Nhờ vậy người thường đổi voucher trên đơn có phí do quản lý gõ tay vẫn lưu được, còn thêm
    hàng nặng hơn mà giữ phí cũ thì phải qua đối chiếu với hãng.
    """
    gio_don = _gio_theo_ma(don_sua.get("items"))
    return (
        phi_vnd == int(don_sua.get("phi_van_chuyen") or 0)
        and _chuan_dia_chi(dia_chi) == _chuan_dia_chi(don_sua.get("khach_dia_chi"))
        and bool(gio_don)
        and gio_don == _gio_theo_ma(items)
    )


async def kiem_phi_ship_tu_khai(
    *,
    caller_type: str,
    nguoi: Mapping[str, Any] | None,
    phi_vnd: int,
    giam_vnd: int,
    items: Sequence[Mapping[str, Any]],
    khach_dia_chi: str | None,
    don_sua: Mapping[str, Any] | None,
) -> PhieuDoiChieuPhi | None:
    """
    Bước kiểm TRƯỚC khi gọi ERPNext. Trả `None` khi không cần đối chiếu với hãng.

    `system` là tiến trình nội bộ, không phải người gọi từ ngoài. `ai_tool` KHÔNG bao giờ có
    ngoại lệ: mô hình tự khai phí ship cũng là phí tự khai.
    """
    if caller_type == "system" or (caller_type == "staff" and co_ngoai_le_phi_thu_cong(nguoi)):
        return None

    doc_cau_hinh, _ = _lay_cong()
    try:
        cau_hinh = await doc_cau_hinh()
    except Exception as exc:  # noqa: BLE001 -- hỏng-đóng: không đọc được cấu hình thì không coi như «hãng chưa sẵn sàng»
        log.exception("Không đọc được cấu hình vận chuyển để kiểm phí ship của báo giá")
        raise LoiNghiepVuThuongMai(
            503,
            MA_KHONG_DOI_CHIEU_DUOC,
            "Chưa đọc được cấu hình hãng vận chuyển nên chưa kiểm được phí vận chuyển của báo giá. "
            "Vui lòng thử lại, hoặc nhờ người có quyền duyệt đơn nhập phí.",
        ) from exc
    if not bool(cau_hinh.get("san_sang_tinh_phi")):
        return None

    giam_ke_thua = int((don_sua or {}).get("shipping_fee_discount_vnd") or 0)
    if giam_vnd > giam_ke_thua:
        raise LoiNghiepVuThuongMai(
            403,
            MA_GIAM_PHI_CAN_QUYEN,
            "Tài khoản không được tự đặt giảm phí vận chuyển khi hãng vận chuyển đã sẵn sàng tính phí "
            f"(cần quyền {' hoặc '.join(QUYEN_NGOAI_LE_PHI_THU_CONG)}).",
            chi_tiet={
                "giam_gui_len_vnd": int(giam_vnd),
                "giam_duoc_giu_vnd": giam_ke_thua,
                "quyen_yeu_cau": list(QUYEN_NGOAI_LE_PHI_THU_CONG),
            },
        )

    dia_chi_don = str((don_sua or {}).get("khach_dia_chi") or "").strip()
    dia_chi = str(khach_dia_chi or "").strip() or dia_chi_don
    if don_sua is not None and _la_phi_ke_thua_cua_don(don_sua, phi_vnd=phi_vnd, dia_chi=dia_chi, items=items):
        return None
    if not dia_chi:
        raise LoiNghiepVuThuongMai(
            422,
            MA_THIEU_DIA_CHI_DOI_CHIEU,
            "Cần địa chỉ giao hàng (khach_dia_chi) để máy chủ đối chiếu phí vận chuyển với hãng "
            "trước khi tạo báo giá.",
        )
    ten = "agent" if caller_type == "ai_tool" else str((nguoi or {}).get("ten_dang_nhap") or (nguoi or {}).get("id") or "")
    return PhieuDoiChieuPhi(khach_dia_chi=dia_chi, phi_gui_len_vnd=int(phi_vnd), ten_nguoi_goi=ten)


def _tam_tinh_hang(bao_gia: Mapping[str, Any]) -> int:
    # Cùng thứ tự ưu tiên với cột `goods_subtotal_vnd` của Quote Snapshot.
    gt = bao_gia["subtotal_vnd"] if bao_gia.get("subtotal_vnd") is not None else bao_gia.get("goods_subtotal_vnd")
    return max(0, int(gt or 0))


async def doi_chieu_phi_voi_hang(
    phieu: PhieuDoiChieuPhi | None,
    *,
    items: Sequence[Mapping[str, Any]],
    bao_gia: Mapping[str, Any],
) -> None:
    """Bước kiểm SAU báo giá ERPNext: hỏi lại hãng, lệch hoặc không hỏi được thì từ chối."""
    if phieu is None:
        return
    _, tinh_phi = _lay_cong()
    tam_tinh = _tam_tinh_hang(bao_gia)
    try:
        kq = await tinh_phi(
            khach_dia_chi=phieu.khach_dia_chi,
            # Chỉ mã + số lượng: khối lượng phải do máy chủ suy ra, không nhận `weight_gram` người gọi cài vào dòng hàng.
            items=[{"item_code": str(it["item_code"]), "qty": int(it["qty"])} for it in items],
            gia_tri_don_vnd=tam_tinh,
            thu_ho_cod_vnd=tam_tinh,
            caller_type="system",
            nguoi_thuc_hien={"worker_id": f"doi_chieu_phi_bao_gia:{phieu.ten_nguoi_goi}"},
        )
        if kq.get("ok") is not True:
            raise RuntimeError("bộ tính phí của hãng không trả kết quả thành công")
        phi_hang = int(kq["phi_van_chuyen_vnd"])
    except LoiNghiepVuThuongMai as exc:
        # Hãng trả lời rõ (địa chỉ sai, từ chối) thì giữ 4xx; còn lại là «chưa hỏi được» — 503, không phải 504
        # để giao diện không hiểu nhầm thành giao dịch chưa rõ kết quả.
        ma_http = exc.ma_http if 400 <= exc.ma_http < 500 else 503
        raise LoiNghiepVuThuongMai(
            ma_http,
            MA_KHONG_DOI_CHIEU_DUOC,
            f"Chưa đối chiếu được phí vận chuyển với hãng nên chưa tạo báo giá: {exc.thong_diep}",
            chi_tiet={"ma_loi_goc": exc.ma_loi},
        ) from exc
    except Exception as exc:  # noqa: BLE001 -- hỏng-đóng: bộ tính phí nổ thì người không có ngoại lệ không được qua
        log.exception("Bộ tính phí của hãng lỗi khi máy chủ đối chiếu phí ship của báo giá")
        raise LoiNghiepVuThuongMai(
            503,
            MA_KHONG_DOI_CHIEU_DUOC,
            "Chưa đối chiếu được phí vận chuyển với hãng nên chưa tạo báo giá. "
            "Vui lòng thử lại sau, hoặc nhờ người có quyền duyệt đơn nhập phí.",
        ) from exc

    if phi_hang != phieu.phi_gui_len_vnd:
        raise LoiNghiepVuThuongMai(
            409,
            MA_PHI_KHONG_KHOP_HANG,
            f"Phí vận chuyển gửi lên ({phieu.phi_gui_len_vnd:,}đ) không khớp phí hãng tính cho địa chỉ và "
            f"sản phẩm của báo giá ({phi_hang:,}đ). Vui lòng tính lại phí vận chuyển qua hãng.",
            chi_tiet={
                "phi_gui_len_vnd": phieu.phi_gui_len_vnd,
                "phi_hang_tinh_vnd": phi_hang,
                "don_vi": str(kq.get("don_vi") or ""),
            },
        )

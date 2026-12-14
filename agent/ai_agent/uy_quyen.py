"""
Ba mức ỦY QUYỀN THỰC THI của AI — theo từng HÀNH ĐỘNG nghiệp vụ (mục 17).

HAI TẦNG, KHÔNG PHẢI MỘT
------------------------
    chế độ AI (toàn cục, `runtime.mode()`)   Tắt · Gợi ý · Tự động
    mức của từng hành động (bảng ai_uy_quyen) Không sử dụng · Có phê duyệt · Tự động

Ở chế độ GỢI Ý, mọi hành động thay đổi dữ liệu thành ĐỀ XUẤT chờ người
duyệt, bất kể mức của hành động — AI gợi ý thì không tự làm. Ở chế độ TỰ
ĐỘNG, mức của từng hành động mới quyết định. Hội thoại nhân viên bật "Duyệt
trước khi gửi" được tính như Gợi ý: lời AI còn phải chờ người duyệt mà hành
động thì đã tự chạy là hai nửa của cùng một lượt nói hai chuyện khác nhau.

VÌ SAO CHỐT NẰM Ở `tools.run_tool`, KHÔNG Ở PROMPT
-------------------------------------------------
Đo được 22.11.2026 trên CSDL đang chạy: chế độ chung là `assist` (Gợi ý),
và trong bảng `orders` có đơn `da_chot` — AI vẫn lên đơn thật ở chế độ được
gọi là "AI gợi ý, người quyết". Chế độ chỉ chặn GỬI TIN (xu_ly_tin_vao), còn
công cụ thì chạy trong `respond()`, trước khi tầng kênh biết chế độ. Dặn
model "đừng lên đơn ở chế độ gợi ý" là đúng loại ràng buộc trượt được. Nên
chốt đặt ở cửa thi hành công cụ — cửa DUY NHẤT mọi công cụ đi qua — và đọc
chế độ ở đó, không nhận nó làm tham số từ ai.

AI KHÔNG ĐỔI ĐƯỢC CHÍNH SÁCH: không công cụ nào ghi bảng `ai_uy_quyen`; chỉ
API `PUT /api/ai-uy-quyen` (quyền `agent.dieu_khien`) ghi. Có test canh.

HÀNH ĐỘNG LẠ = KHÔNG SỬ DỤNG (hỏng-đóng)
---------------------------------------
Chọn "Không sử dụng" (chuyển nhân viên) chứ không "Có phê duyệt" cho hành
động mã chưa biết: phê duyệt chỉ có nghĩa khi hệ thống có một đường THI HÀNH
kiểm lại được điều kiện nghiệp vụ lúc duyệt. Hành động lạ không có đường ấy,
nên "Có phê duyệt" sẽ là một nút Duyệt hoặc không làm được gì, hoặc chạy lại
nguyên tham số model đưa — đúng thứ "AI khẳng định hợp lệ mà không có căn
cứ" chủ dự án cấm. Chuyển người thì luôn an toàn.

LỊCH SỬ: mọi bước ghi sự kiện `ai.de_xuat.*` / `ai.hanh_dong.*` với
`ref_id` = hội thoại và `de_xuat_id` trong chi tiết — màn tra cứu kiểm toán
(mục 18) đọc từ đó.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from agent import db, runtime
from agent.commerce import noi_dung_don
from agent.config import settings

log = logging.getLogger("agent.uy_quyen")
_DA_DONG_BO_RUNTIME: ContextVar[bool] = ContextVar("uy_quyen_da_dong_bo_rt", default=False)


@contextmanager
def da_dong_bo_runtime():
    """Đánh dấu `runtime.dong_bo()` vừa chạy ngay trước đó để `che_do_hieu_luc` không hỏi CSDL lặp."""
    tok = _DA_DONG_BO_RUNTIME.set(True)
    try:
        yield
    finally:
        _DA_DONG_BO_RUNTIME.reset(tok)

MUC = ("khong_su_dung", "co_phe_duyet", "tu_dong")
NHAN_MUC = {
    "khong_su_dung": "Không sử dụng",
    "co_phe_duyet": "Có phê duyệt",
    "tu_dong": "Tự động",
}
# 0066 bổ sung trạng thái; giữ da_duyet cho tạo/hủy đơn và lịch sử.
TRANG_THAI = ("cho_duyet", "da_duyet", "dang_thuc_thi", "da_thuc_hien",
              "cho_xu_ly_thu_cong", "loi", "tu_choi", "het_han")
NHAN_TRANG_THAI = {
    "cho_duyet": "Chờ duyệt",
    "da_duyet": "Đã duyệt — đang thực hiện",
    "dang_thuc_thi": "Đang kiểm tra và xử lý yêu cầu",
    "cho_xu_ly_thu_cong": "Chờ xử lý thủ công — chưa sửa đơn",
    "da_thuc_hien": "Đã thực hiện",
    "loi": "Duyệt nhưng không thực hiện được",
    "tu_choi": "Đã từ chối",
    "het_han": "Hết hạn",
}
CHE_DO = ("goi_y", "tu_dong")
MUC_HANH_DONG_LA = "khong_su_dung"
# `ket_qua.qua` của một đề xuất sửa đơn đã được hệ thống sửa THẬT trên ERP —
# phân biệt với `xu_ly_thu_cong` (người sửa tay, hệ thống chỉ đối soát).
QUA_SUA_ERP = "tu_dong_erp"

# Hạn chờ duyệt mặc định. Đơn vị GIỜ: đề xuất là việc trong ca, không phải
# việc trong tuần — để lâu thì tồn kho, giá, ý khách đều đã khác.
KHOA_HAN = "ai_de_xuat_han_gio"
HAN_MAC_DINH_GIO = 24
HAN_TOI_DA_GIO = 168


@dataclass(frozen=True)
class HanhDong:
    ma: str
    ten: str
    mo_ta: str
    # Hệ thống đã có Business Service/RPC thực thi và kiểm lại lúc thi hành chưa.
    # False = "Chưa kích hoạt dịch vụ — chuyển nhân viên": mức hiệu lực luôn về
    # `khong_su_dung` để chặn thực thi an toàn cho tới WP triển khai tương ứng.
    ho_tro: bool
    mac_dinh: str
    cau_hinh_duoc: bool = True
    # Tách biệt trạng thái cấu hình quyền với khả năng hệ thống hỗ trợ (`ho_tro`):
    # True cho phép quản trị lưu trước mức ủy quyền 3 cấp cho 6 hành động nghiệp vụ,
    # nhưng chừng nào `ho_tro=False` thì thực thi thực tế vẫn bị khoá cứng.
    cho_phep_cau_hinh_muc: bool = False
    # Quyền NGHIỆP VỤ người duyệt phải có thêm, ngoài `ai.duyet`: duyệt
    # không được là đường vòng để làm qua AI việc mình không được làm tay.
    quyen_thi_hanh: str | None = None
    co_nguong: bool = False
    ghi_chu: str = ""
    # Các mức quản trị được chọn. Mặc định cả ba; hành động nào không được
    # tự động (sửa đơn đã vào sổ) thì bỏ `tu_dong` ở đây — và CSDL cũng chặn
    # (migration 0070), vì một ràng buộc chỉ nằm ở một chỗ là ràng buộc trượt.
    muc_cho_phep: tuple[str, ...] = ("khong_su_dung", "co_phe_duyet", "tu_dong")
    wp_phu_thuoc: str = ""
    tien_dieu_kien: tuple[str, ...] = ()


DANH_MUC: dict[str, HanhDong] = {
    "tao_don": HanhDong(
        "tao_don", "Tạo đơn hàng",
        "Lên đơn từ thông tin khách đã xác nhận: giá lấy từ danh mục, tồn kho "
        "đọc sống, địa chỉ đã kiểm.",
        ho_tro=True, mac_dinh="tu_dong", cho_phep_cau_hinh_muc=True,
        quyen_thi_hanh="don.sua", co_nguong=True,
        ghi_chu="Ở mức Tự động, đơn từ ngưỡng giá trị trở lên vẫn chờ duyệt "
                "(đơn nằm ở trạng thái Chờ duyệt, đã giữ hàng).",
        tien_dieu_kien=(
            "khach_da_xac_nhan",
            "du_thong_tin_nhan_hang",
            "gia_tu_danh_muc",
            "du_ton_kho_song",
        )),
    "huy_don": HanhDong(
        "huy_don", "Huỷ đơn hàng",
        "Huỷ đơn khách xin huỷ và trả hàng về kho. Không huỷ được đơn đã giao.",
        ho_tro=True, mac_dinh="co_phe_duyet", cho_phep_cau_hinh_muc=True,
        quyen_thi_hanh="don.sua",
        ghi_chu="Ở mức Không sử dụng, AI chỉ ghi nhận yêu cầu lên đơn rồi chuyển "
                "nhân viên. Huỷ ở đây KHÔNG huỷ bên ERP hay hãng vận chuyển — "
                "kết quả thi hành nói rõ phần cần huỷ tay.",
        tien_dieu_kien=(
            "thuoc_khach_hien_tai",
            "khach_da_xac_nhan",
            "open09_chua_ban_giao_van_chuyen",
        )),
    "chuyen_nhan_vien": HanhDong(
        "chuyen_nhan_vien", "Chuyển nhân viên theo quy tắc",
        "Chuyển hội thoại cho người khi vượt thẩm quyền, thiếu căn cứ, hoặc "
        "khách yêu cầu.",
        ho_tro=True, mac_dinh="tu_dong", cau_hinh_duoc=False,
        ghi_chu="Luôn bật: bốn trong sáu lớp lưới an toàn kết thúc bằng chuyển "
                "người. Tắt nó là để các lớp ấy phán đúng rồi không còn chỗ giao việc."),
    "sua_don": HanhDong(
        "sua_don", "Sửa đơn đã xác nhận",
        "Đổi số lượng sản phẩm trên đơn đã chốt, theo yêu cầu của khách.",
        ho_tro=True, mac_dinh="co_phe_duyet", quyen_thi_hanh="don.sua",
        muc_cho_phep=("khong_su_dung", "co_phe_duyet"),
        ghi_chu="AI chỉ ĐỀ XUẤT; không bao giờ tự sửa. Người duyệt bấm Duyệt thì hệ "
                "thống kiểm lại (đơn chưa giao, chưa có vận đơn, chưa lập hoá đơn, "
                "giá danh mục, tồn kho) rồi sửa Sales Order trên ERPNext bằng "
                "«Update Items». Không đủ điều kiện, hoặc ERP không phải ERPNext, "
                "thì đề xuất chuyển sang chờ nhân viên xử lý tay.",
        wp_phu_thuoc="WP-PE-03, WP-PE-07a, WP-CM-10",
        tien_dieu_kien=(
            "thuoc_khach_hien_tai",
            "khach_da_xac_nhan",
            "open09_chua_ban_giao_van_chuyen",
            "khong_co_van_don_hoat_dong",
        )),
    "huy_van_don": HanhDong(
        "huy_van_don", "Yêu cầu huỷ vận đơn",
        "Gửi yêu cầu huỷ vận đơn khi kiện hàng chưa bàn giao cho bưu tá lấy hàng.",
        ho_tro=False, mac_dinh="co_phe_duyet", cho_phep_cau_hinh_muc=True,
        quyen_thi_hanh="van_chuyen.huy",
        ghi_chu="Chưa triển khai dịch vụ huỷ vận đơn cho AI; sau điểm bàn giao "
                "vận chuyển luôn chặn cứng theo OPEN-09.",
        wp_phu_thuoc="WP-CM-05, WP-CM-10",
        tien_dieu_kien=(
            "thuoc_khach_hien_tai",
            "khach_da_xac_nhan",
            "co_van_don_hoat_dong",
            "open09_chua_ban_giao_van_chuyen",
        )),
    "tiep_nhan_doi_tra": HanhDong(
        "tiep_nhan_doi_tra", "Tiếp nhận yêu cầu đổi trả",
        "Ghi nhận hồ sơ yêu cầu đổi trả có cấu trúc từ đơn đã giao để nhân viên thẩm định.",
        ho_tro=False, mac_dinh="tu_dong", cho_phep_cau_hinh_muc=True,
        quyen_thi_hanh="doi_tra.tao",
        ghi_chu="AI chỉ tiếp nhận thông tin yêu cầu đổi trả, tuyệt đối không tự "
                "phê duyệt đổi trả hay hoàn tiền. Hiện dùng công cụ xin_doi_tra "
                "chuyển nhân viên cho tới khi triển khai dịch vụ RMA.",
        wp_phu_thuoc="WP-CM-06, WP-CM-10",
        tien_dieu_kien=(
            "thuoc_khach_hien_tai",
            "don_da_giao",
            "chi_tiep_nhan_khong_duyet_rma_hoan_tien",
        )),
    "hoan_tien": HanhDong(
        "hoan_tien", "Hoàn tiền", "Trả lại tiền khách đã thanh toán.",
        ho_tro=False, mac_dinh="co_phe_duyet",
        ghi_chu="Hệ thống không đọc/ghi được tài khoản ngân hàng — chuyển nhân viên."),
    "giam_gia": HanhDong(
        "giam_gia", "Giảm giá ngoài chính sách", "Giá thấp hơn giá trong danh mục.",
        ho_tro=False, mac_dinh="co_phe_duyet",
        ghi_chu="Giá lên đơn LUÔN lấy từ danh mục — AI không đặt giá được; chuyển nhân viên."),
    "doi_tra": HanhDong(
        "doi_tra", "Đổi / trả hàng ngoài chính sách", "Duyệt đổi mẫu hoặc nhận trả hàng.",
        ho_tro=False, mac_dinh="co_phe_duyet",
        ghi_chu="AI chỉ ghi nhận yêu cầu lên đơn (xin_doi_tra) rồi chuyển nhân viên."),
    "tao_van_don": HanhDong(
        "tao_van_don", "Tạo vận đơn",
        "Gửi một đơn đã chốt của chính khách đang nhắn sang hãng vận chuyển.",
        ho_tro=True, mac_dinh="tu_dong", quyen_thi_hanh="don.sua",
        ghi_chu="Chỉ đơn ĐÃ CHỐT thuộc đúng hội thoại đang chat, qua đủ bốn chốt của "
                "nút «Tạo vận đơn» (trạng thái đơn, thông tin người nhận, kho, chống "
                "trùng), và chỉ khi đã nối hãng thật GHN/GHTK. Thiếu điều kiện nào thì "
                "AI chuyển nhân viên. Vận đơn thật không xoá được — muốn người xem "
                "trước thì chọn Có phê duyệt.",
        wp_phu_thuoc="WP-CM-05, WP-CM-10",
        tien_dieu_kien=(
            "thuoc_khach_hien_tai",
            "open08_don_da_xac_nhan",
            "open08_du_giu_hang",
            "open08_dia_chi_hop_le",
            "open08_khong_trung_van_don",
            "open08_khong_unknown_timeout",
        )),
    "tao_cong_viec": HanhDong(
        "tao_cong_viec", "Tạo công việc",
        "Tạo một việc nội bộ gắn hội thoại khi có việc ngoài nhắn tin cần người làm.",
        ho_tro=True, mac_dinh="tu_dong", quyen_thi_hanh="cong_viec.sua",
        ghi_chu="Việc ra đời chưa phân công, người điều phối được báo. KHÔNG tạo khi "
                "chỉ chuyển hội thoại cho người (mục 14.2). Trùng tiêu đề với một việc "
                "đang mở thì không tạo thêm; mỗi hội thoại tối đa 3 việc AI đang mở."),
}

# Sáu hành động thương mại thuộc khung ủy quyền 3 cấp (WP-CM-02).
HANH_DONG_6_NGHIEP_VU: tuple[str, ...] = (
    "tao_don",
    "sua_don",
    "huy_don",
    "tao_van_don",
    "huy_van_don",
    "tiep_nhan_doi_tra",
)

# Công cụ AI -> hành động nó gây ra. Công cụ nào thay đổi dữ liệu nghiệp vụ
# mà KHÔNG có ở đây và cũng không ở hai tập dưới thì bị coi là hành động lạ.
CONG_CU_HANH_DONG: dict[str, str] = {
    "tao_don_hang": "tao_don",
    "xin_huy_don": "huy_don",
    # Công cụ này CHỈ tạo đề xuất, ở mọi mức — mức chỉ quyết AI được đề
    # xuất hay phải chuyển người (Không sử dụng). Xếp ở đây để chốt ở
    # `tools.run_tool` chặn nó như mọi hành động khác, không có lối riêng.
    "de_xuat_sua_don": "sua_don",
    # GAP-17-02 (mục 14.3, 17.5): chủ dự án đã duyệt hai hành động này.
    "tao_van_don": "tao_van_don",
    "tao_cong_viec": "tao_cong_viec",
}
# Chỉ đọc. Không cần dòng chính sách nào (phiếu việc 17.5).
CONG_CU_DOC = frozenset({
    "tim_kien_thuc", "tra_cuu_san_pham", "goi_y_san_pham", "gui_anh_san_pham",
    "tra_cuu_don_hang", "tra_cuu_van_chuyen",
})
# Ghi nhận yêu cầu của khách rồi CHUYỂN NGƯỜI: là lối an toàn, chạy ở mọi
# chế độ. Chặn nó ở chế độ Gợi ý là chặn đúng đường đưa khách tới người.
CONG_CU_CHUYEN_NGUOI = frozenset({"chuyen_nhan_vien", "xin_doi_tra"})
# Loại plugin chỉ đọc (agent/ky_nang/ban_mo_ta.py). `mcp` xét riêng theo cờ ghi.
LOAI_PLUGIN_DOC = frozenset({"tra_tai_lieu", "tra_bang", "goi_api_doc"})
LOAI_PLUGIN_CHUYEN_NGUOI = frozenset({"chuyen_chuyen_biet"})


class LoiDeXuat(Exception):
    """Không làm được việc với đề xuất. `ma` là mã HTTP tầng API trả."""

    def __init__(self, ma: int, thong_diep: str) -> None:
        super().__init__(thong_diep)
        self.ma = ma
        self.thong_diep = thong_diep


# ---------------------------------------------------------------------------
#  Chính sách
# ---------------------------------------------------------------------------

# Đệm 30 giây: chốt chạy ở MỌI lời gọi công cụ ghi, không được hỏi CSDL mỗi
# lần; nhưng tiến trình nền và tiến trình API là hai tiến trình, nên không
# dựa vào xoá đệm lúc ghi được — 30 giây là độ trễ tối đa để đổi có hiệu lực.
_DEM_GIAY = 30.0
_dem: tuple[float, dict[str, dict]] | None = None


def xoa_dem() -> None:
    global _dem
    _dem = None


async def doc_chinh_sach() -> dict[str, dict]:
    """Những dòng quản trị đã ĐỔI. Không đọc được CSDL thì {} và kêu."""
    global _dem
    bay_gio = time.monotonic()
    if _dem is not None and bay_gio - _dem[0] < _DEM_GIAY:
        return _dem[1]
    try:
        rows = await db.fetch(
            "SELECT hanh_dong, muc, nguong_vnd, sua_boi, sua_luc FROM ai_uy_quyen")
    except Exception as exc:  # noqa: BLE001
        # Giữ đệm cũ nếu có: một lần CSDL chập chờn không được lặng lẽ đưa
        # mọi hành động về mặc định — mặc định của `tao_don` là Tự động,
        # tức đúng lúc hỏng lại nới ra. Không có đệm (máy mới, test không
        # CSDL) thì dùng mặc định của mã và KÊU.
        log.warning("Không đọc được chính sách ủy quyền AI: %s: %s",
                    type(exc).__name__, exc)
        return _dem[1] if _dem is not None else {}
    bang = {r["hanh_dong"]: dict(r) for r in rows}
    _dem = (bay_gio, bang)
    return bang


def cho_phep_doi_muc(hd: HanhDong) -> bool:
    """Cho phép quản trị cấu hình mức 3 cấp trên nền tảng (tách khỏi cờ `ho_tro`)."""
    return hd.cau_hinh_duoc and (hd.ho_tro or hd.cho_phep_cau_hinh_muc)


def dich_vu_san_sang(ma: str) -> bool:
    """Business Service/RPC đã sẵn sàng để cho phép thực thi hay chưa."""
    hd = DANH_MUC.get(ma)
    return bool(hd and hd.ho_tro)


def muc_cau_hinh_hop_le(hd: HanhDong, muc: str | None) -> str:
    """Mức cấu hình được lưu (hoặc mặc định), tách biệt với khả năng thực thi thực tế."""
    if not hd.ho_tro and not hd.cho_phep_cau_hinh_muc:
        return "khong_su_dung"
    if not hd.cau_hinh_duoc:
        return hd.mac_dinh
    return muc if muc in MUC else hd.mac_dinh


async def muc_cau_hinh_cua(ma: str) -> str:
    """Mức cấu hình 3 cấp đã lưu cho hành động (kể cả hành động chờ Business Service)."""
    hd = DANH_MUC.get(ma)
    if hd is None:
        return MUC_HANH_DONG_LA
    dong = (await doc_chinh_sach()).get(ma)
    return muc_cau_hinh_hop_le(hd, dong.get("muc") if dong else None)


def muc_hop_le(hd: HanhDong, muc: str | None) -> str:
    """Mức hiệu lực của một hành động trong danh mục, từ giá trị đã lưu."""
    if not hd.ho_tro:
        return "khong_su_dung"
    if not hd.cau_hinh_duoc:
        return hd.mac_dinh
    # Giá trị ngoài `muc_cho_phep` (dòng chèn tay, bản mã cũ) về MẶC ĐỊNH,
    # không giữ nguyên: "sửa đơn" đọc ra `tu_dong` mà vẫn dùng là đúng thứ
    # chủ dự án cấm.
    return muc if muc in MUC and muc in hd.muc_cho_phep else hd.mac_dinh


async def muc_cua(ma: str) -> str:
    """Mức hiệu lực. Hành động lạ = `khong_su_dung` (hỏng-đóng)."""
    hd = DANH_MUC.get(ma)
    if hd is None:
        return MUC_HANH_DONG_LA
    dong = (await doc_chinh_sach()).get(ma)
    return muc_hop_le(hd, dong.get("muc") if dong else None)


async def nguong_tao_don() -> int:
    """Ngưỡng giá trị đơn phải duyệt ở mức Tự động. Không đặt = `.env`."""
    dong = (await doc_chinh_sach()).get("tao_don")
    if dong and dong.get("nguong_vnd") is not None:
        return int(dong["nguong_vnd"])
    return settings.nguong_tu_chot_vnd


async def han_gio() -> int:
    try:
        dong = await db.fetchrow(
            "SELECT gia_tri FROM cau_hinh_agent WHERE khoa = $1", KHOA_HAN)
    except Exception:  # noqa: BLE001 — bảng chưa có: dùng mặc định
        return HAN_MAC_DINH_GIO
    gt = dong["gia_tri"] if dong else None
    try:
        gio = int(str(gt).strip('"')) if gt is not None else HAN_MAC_DINH_GIO
    except ValueError:
        return HAN_MAC_DINH_GIO
    return gio if 1 <= gio <= HAN_TOI_DA_GIO else HAN_MAC_DINH_GIO


async def mo_ta_chinh_sach() -> dict[str, Any]:
    """Cho màn Cấu hình AI Agent → Ủy quyền."""
    from agent.ky_nang import kho_ky_nang

    bang = await doc_chinh_sach()
    cong_cu_cua_hd = {ma: ten for ten, ma in CONG_CU_HANH_DONG.items()}
    ds = []
    for hd in DANH_MUC.values():
        dong = bang.get(hd.ma) or {}
        muc = muc_hop_le(hd, dong.get("muc"))
        muc_ch = muc_cau_hinh_hop_le(hd, dong.get("muc"))
        ten_cc = cong_cu_cua_hd.get(hd.ma) if hd.ho_tro and hd.cau_hinh_duoc else None
        cong_cu_bat = None if ten_cc is None else (not await kho_ky_nang.dang_tat(ten_cc))
        if hd.ho_tro and not hd.cau_hinh_duoc:
            trang_thai_thuc_thi = "luon_bat"
        elif hd.ho_tro and hd.cau_hinh_duoc:
            trang_thai_thuc_thi = "san_sang_co_dieu_kien"
        elif not hd.ho_tro and hd.cho_phep_cau_hinh_muc:
            trang_thai_thuc_thi = "cho_dich_vu_nghiep_vu"
        else:
            trang_thai_thuc_thi = "cam_cung"
        ds.append({
            "ma": hd.ma, "ten": hd.ten, "mo_ta": hd.mo_ta, "ghi_chu": hd.ghi_chu,
            "ho_tro": hd.ho_tro,
            "dich_vu_san_sang": hd.ho_tro,
            "cau_hinh_duoc": hd.ho_tro and hd.cau_hinh_duoc,
            "cho_phep_cau_hinh_muc": cho_phep_doi_muc(hd),
            "ho_tro_de_xuat": hd.ho_tro,
            "muc_cho_phep": [m for m in MUC if m in hd.muc_cho_phep],
            "muc": muc, "nhan_muc": NHAN_MUC[muc],
            "muc_cau_hinh": muc_ch, "nhan_muc_cau_hinh": NHAN_MUC[muc_ch],
            "trang_thai_thuc_thi": trang_thai_thuc_thi,
            "wp_phu_thuoc": hd.wp_phu_thuoc or None,
            "tien_dieu_kien": list(hd.tien_dieu_kien),
            "mac_dinh": hd.mac_dinh if (hd.ho_tro or hd.cho_phep_cau_hinh_muc) else "khong_su_dung",
            "da_doi": bool(dong) and cho_phep_doi_muc(hd),
            "quyen_thi_hanh": hd.quyen_thi_hanh,
            "co_nguong": hd.co_nguong,
            "nguong_vnd": (await nguong_tao_don()) if hd.co_nguong else None,
            "nguong_mac_dinh": settings.nguong_tu_chot_vnd if hd.co_nguong else None,
            "cong_cu": ten_cc,
            "cong_cu_bat": cong_cu_bat,
            "sua_boi": dong.get("sua_boi"),
            "sua_luc": dong["sua_luc"].isoformat() if dong.get("sua_luc") else None,
        })
    rt = await runtime.nap()
    return {
        "hanh_dong": ds,
        "muc": [{"ma": m, "nhan": NHAN_MUC[m]} for m in MUC],
        "ai_bat": bool(rt["enabled"]),
        "che_do_chung": str(rt["mode"]),
        "han_gio": await han_gio(),
        "han_toi_da_gio": HAN_TOI_DA_GIO,
        "hanh_dong_la": NHAN_MUC[MUC_HANH_DONG_LA],
    }


async def luu_chinh_sach(ma: str, muc: str, *, nguong_vnd: int | None = None,
                         boi: str = "staff") -> dict:
    """
    Ghi mức cấu hình của MỘT hành động. Ném ValueError khi không hợp lệ.

    Lưu ý an toàn: cho phép lưu trước mức cấu hình 3 cấp đối với 6 hành động thương
    mại (`cho_phep_cau_hinh_muc=True`), nhưng `muc_cua(ma)` vẫn trả `khong_su_dung`
    chừng nào `ho_tro=False` nên cấu hình trước không bao giờ mở khoá thực thi sớm.
    """
    hd = DANH_MUC.get(ma)
    if hd is None:
        raise ValueError(f"Không có hành động {ma!r} trong danh mục.")
    if not hd.ho_tro and not hd.cho_phep_cau_hinh_muc:
        raise ValueError(f"«{hd.ten}» chưa được hệ thống hỗ trợ — AI luôn chuyển nhân viên.")
    if not hd.cau_hinh_duoc:
        raise ValueError(f"«{hd.ten}» không đổi được: {hd.ghi_chu}")
    if muc not in MUC:
        raise ValueError(f"Mức không hợp lệ: {muc!r}.")
    if muc not in hd.muc_cho_phep:
        raise ValueError(f"«{hd.ten}» không đặt được mức {NHAN_MUC[muc]}.")
    if nguong_vnd is not None and not hd.co_nguong:
        raise ValueError(f"«{hd.ten}» không có ngưỡng giá trị.")
    if nguong_vnd is not None and nguong_vnd < 0:
        raise ValueError("Ngưỡng không được âm.")
    truoc = (await doc_chinh_sach()).get(ma) or {}
    await db.execute(
        """
        INSERT INTO ai_uy_quyen (hanh_dong, muc, nguong_vnd, sua_boi)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (hanh_dong) DO UPDATE
            SET muc = EXCLUDED.muc, nguong_vnd = EXCLUDED.nguong_vnd,
                sua_boi = EXCLUDED.sua_boi, sua_luc = now()
        """, ma, muc, nguong_vnd, boi[:100])
    xoa_dem()
    await db.log_event(
        "ai.uy_quyen.sua", actor=boi, hanh_dong=ma,
        muc_truoc=truoc.get("muc") or muc_cau_hinh_hop_le(hd, None), muc_sau=muc,
        muc_hieu_luc_sau=muc_hop_le(hd, muc),
        dich_vu_san_sang=hd.ho_tro,
        nguong_truoc=truoc.get("nguong_vnd"), nguong_sau=nguong_vnd)
    return {
        "ma": ma,
        "muc": muc_hop_le(hd, muc),
        "muc_cau_hinh": muc,
        "dich_vu_san_sang": hd.ho_tro,
        "nguong_vnd": nguong_vnd,
    }


async def luu_han_gio(gio: int, *, boi: str = "staff") -> int:
    if not 1 <= gio <= HAN_TOI_DA_GIO:
        raise ValueError(f"Hạn chờ duyệt phải từ 1 tới {HAN_TOI_DA_GIO} giờ.")
    await db.execute(
        """
        INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES ($1, $2::jsonb, $3)
        ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri,
            sua_boi = EXCLUDED.sua_boi, sua_luc = now()
        """, KHOA_HAN, gio, boi[:100])
    await db.log_event("ai.uy_quyen.sua_han", actor=boi, han_gio=gio)
    return gio


# ---------------------------------------------------------------------------
#  Chốt ở cửa thi hành công cụ
# ---------------------------------------------------------------------------

async def che_do_hieu_luc(conversation_id: Any) -> tuple[str, str]:
    """
    (`goi_y` | `tu_dong`, lý do). Đọc tại chỗ, không nhận làm tham số: nơi
    gọi quên truyền thì không được thành "tự động".
    """
    from agent.ai_agent.observability import luot_ai

    if not _DA_DONG_BO_RUNTIME.get() and runtime.co_nguon_csdl():
        try:
            await runtime.dong_bo()
        except Exception:  # noqa: BLE001
            # Không đọc được chế độ chung từ CSDL thì xử lý như Gợi ý:
            # sai về phía hỏi người, không sai về phía tự thực hiện.
            log.warning(
                "uy_quyen: không đọc được chế độ AI từ CSDL — xử lý như Gợi ý",
                exc_info=True,
            )
            return "goi_y", "Không đọc được chế độ AI từ cơ sở dữ liệu — xử lý như Gợi ý"
    che_do_hien_hanh = runtime.mode()
    che_do_ap_dung = luot_ai.che_do_khong_nang_quyen(che_do_hien_hanh)
    if che_do_ap_dung != "auto":
        if che_do_hien_hanh == "auto":
            return (
                "goi_y",
                "Lượt AI bắt đầu ở chế độ Gợi ý — không tự nâng quyền lên Tự động giữa lượt",
            )
        return "goi_y", "Chế độ AI đang là Gợi ý — AI không tự thực hiện hành động thay đổi dữ liệu"
    if conversation_id is None:
        return "tu_dong", ""
    try:
        dong = await db.fetchrow(
            "SELECT duyet_truoc_khi_gui FROM conversations WHERE id = $1", conversation_id)
    except Exception:  # noqa: BLE001
        # Không biết cờ riêng của hội thoại thì xử lý như Gợi ý: sai về phía
        # hỏi người, không sai về phía tự làm.
        return "goi_y", "Không đọc được cờ duyệt riêng của hội thoại — xử lý như Gợi ý"
    if dong and dong.get("duyet_truoc_khi_gui"):
        return "goi_y", "Hội thoại này bật «Duyệt trước khi gửi» — xử lý như Gợi ý"
    return "tu_dong", ""


async def phan_loai_cong_cu(ten: str) -> str:
    """`doc` | `chuyen_nguoi` | `hanh_dong` | `mcp_ghi` | `la`."""
    if ten in CONG_CU_DOC:
        return "doc"
    if ten in CONG_CU_CHUYEN_NGUOI:
        return "chuyen_nguoi"
    if ten in CONG_CU_HANH_DONG:
        return "hanh_dong"
    from agent.ky_nang import kho_ky_nang

    bm = await kho_ky_nang.tim_plugin(ten)
    if bm is not None:
        if bm.loai in LOAI_PLUGIN_DOC:
            return "doc"
        if bm.loai in LOAI_PLUGIN_CHUYEN_NGUOI:
            return "chuyen_nguoi"
        if bm.loai == "mcp":
            return "mcp_ghi" if bm.cau_hinh.get("ghi") else "doc"
    return "la"


@dataclass(frozen=True)
class QuyetDinh:
    hanh_dong: str
    che_do: str          # goi_y | tu_dong
    muc: str             # mức của hành động theo chính sách
    ly_do_che_do: str = ""

    @property
    def can_duyet(self) -> bool:
        return self.che_do == "goi_y" or self.muc == "co_phe_duyet"

    @property
    def bi_cam(self) -> bool:
        return self.muc == "khong_su_dung"

    def ly_do_duyet(self) -> str:
        if self.che_do == "goi_y":
            return self.ly_do_che_do
        ten = DANH_MUC[self.hanh_dong].ten if self.hanh_dong in DANH_MUC else self.hanh_dong
        return f"Chính sách: «{ten}» ở mức Có phê duyệt"


async def quyet_dinh(hanh_dong: str, conversation_id: Any) -> QuyetDinh:
    che_do, ly_do = await che_do_hieu_luc(conversation_id)
    return QuyetDinh(hanh_dong, che_do, await muc_cua(hanh_dong), ly_do)


async def chan_chuyen_nguoi(ten_cong_cu: str, ly_do: str, conversation_id: Any, *,
                            hanh_dong: str | None = None,
                            muc_uy_quyen: str | None = None) -> dict:
    """Kết quả công cụ khi chính sách KHÔNG cho AI làm — chuyển người thật."""
    from agent.evaluation import thu_nghiem

    cid = _uuid(conversation_id)
    if not thu_nghiem.dang_thu.get():
        await db.log_event("ai.hanh_dong.chan", actor="agent", ref_id=cid,
                           cong_cu=ten_cong_cu, hanh_dong=hanh_dong, muc_uy_quyen=muc_uy_quyen,
                           conversation_id=str(cid) if cid else None, ly_do=ly_do[:300])
    return {
        "bi_chan": True,
        "ly_do": ly_do,
        "can_chuyen_nhan_vien": True,
        "ghi_chu": (
            f"{ly_do}. KHÔNG tự làm việc này và KHÔNG nói là đã làm. Nói với "
            "khách là đã ghi nhận và nhân viên sẽ hỗ trợ tiếp — hội thoại đã "
            "được chuyển cho người."
        ),
    }


# ---------------------------------------------------------------------------
#  Đề xuất và vòng đời
# ---------------------------------------------------------------------------

def _uuid(x: Any) -> UUID | None:
    if isinstance(x, UUID):
        return x
    try:
        return UUID(str(x)) if x else None
    except (TypeError, ValueError):
        return None


async def _su_kien(kind: str, dong: Any, *, actor: str = "system", **them: Any) -> None:
    """
    MỘT khuôn cho mọi sự kiện vòng đời đề xuất — màn tra cứu kiểm toán (mục
    18) đọc đúng các khoá này: `ref_id` = hội thoại; chi tiết luôn có
    `de_xuat_id`, `hanh_dong`, `muc_uy_quyen`, `conversation_id`.
    """
    await db.log_event(
        kind, actor=actor, ref_id=dong["conversation_id"],
        de_xuat_id=str(dong["id"]), hanh_dong=dong["hanh_dong"],
        muc_uy_quyen=dong.get("muc_uy_quyen"),
        conversation_id=str(dong["conversation_id"]), **them)


async def tao_de_xuat(
    *, conversation_id: Any, quyet: QuyetDinh, ly_do_can_duyet: str,
    tham_so: dict, de_xuat: dict, can_cu: dict, khoa_trung: str,
    order_id: Any = None, cho_phep_hoan_tat: bool = False,
) -> tuple[UUID, bool]:
    """
    Ghi một yêu cầu phê duyệt. Trả (id, mới?) — trùng một đề xuất đang mở
    cho cùng việc thì trả id cũ, không đẻ thẻ thứ hai: khách nhắn "huỷ đơn"
    ba lần là MỘT việc cần duyệt.

    `cho_phep_hoan_tat=True` chỉ dùng khi giao dịch nghiệp vụ gốc (vd. đơn
    `cho_duyet` đã lưu và đã giữ hàng) đã hoàn tất từ trước điểm dừng, cần
    gắn thẻ đề xuất để nhân viên xử lý tiếp.
    """
    if not cho_phep_hoan_tat:
        from agent.ai_agent import agent_bat
        from agent.ai_agent.observability import luot_ai

        # Chỉ kiểm tra chốt giữa lượt khi đang trong lượt AI vận hành (`luot_ai`);
        # mọi lệnh gọi qua `tools.run_tool` ngoài `handle_inbound` đã qua chốt ở
        # cửa `_run_tool_that`, còn đường test/hành động ngoài lượt không phụ thuộc
        # bảng `cau_hinh_agent`.
        if luot_ai.hien_tai() is not None:
            await agent_bat.bao_dam_ai_con_bat(
                diem=f"tao_de_xuat:{quyet.hanh_dong}",
                conversation_id=conversation_id,
            )
    cid = _uuid(conversation_id)
    if cid is None:
        raise ValueError("Đề xuất phải thuộc một hội thoại (phiếu việc 17.14).")
    hd = DANH_MUC.get(quyet.hanh_dong)
    if hd is None or not hd.ho_tro:
        raise ValueError(f"Hành động {quyet.hanh_dong!r} không có đường thi hành.")
    gio = await han_gio()
    dong = await db.fetchrow(
        """
        INSERT INTO ai_de_xuat (conversation_id, hanh_dong, che_do_ai, muc_uy_quyen,
            ly_do_can_duyet, order_id, tham_so, de_xuat, can_cu, khoa_trung, het_han_luc)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, now() + $11::interval)
        ON CONFLICT (khoa_trung) WHERE trang_thai IN
            ('cho_duyet', 'da_duyet', 'dang_thuc_thi', 'cho_xu_ly_thu_cong')
        DO NOTHING
        RETURNING id, conversation_id, hanh_dong, muc_uy_quyen
        """,
        cid, quyet.hanh_dong, quyet.che_do, quyet.muc, ly_do_can_duyet[:500],
        _uuid(order_id), tham_so, de_xuat, can_cu, khoa_trung[:300], timedelta(hours=gio),
    )
    if dong is None:
        cu = await db.fetchrow(
            "SELECT id, conversation_id, hanh_dong, muc_uy_quyen FROM ai_de_xuat WHERE khoa_trung = $1 "
            "AND trang_thai IN ('cho_duyet', 'da_duyet', 'dang_thuc_thi', 'cho_xu_ly_thu_cong')",
            khoa_trung[:300])
        if cu is None:   # vừa được xử lý giữa hai câu — thử lại một lần là đủ
            return await tao_de_xuat(
                conversation_id=cid, quyet=quyet, ly_do_can_duyet=ly_do_can_duyet,
                tham_so=tham_so, de_xuat=de_xuat, can_cu=can_cu,
                khoa_trung=khoa_trung, order_id=order_id,
                cho_phep_hoan_tat=cho_phep_hoan_tat)
        await _su_kien("ai.de_xuat.trung", cu, actor="agent")
        return cu["id"], False
    await _su_kien(
        "ai.de_xuat.tao", dong, actor="agent", che_do_ai=quyet.che_do,
        ly_do=ly_do_can_duyet[:300], order_id=str(order_id) if order_id else None,
        het_han_gio=gio, de_xuat=de_xuat, can_cu=can_cu)
    from agent.operations import thong_bao_noi_bo

    await thong_bao_noi_bo.bao_can_duyet_de_xuat(
        cid, dong["id"], tieu_de=str(de_xuat.get("tieu_de") or hd.ten),
        quyen_thi_hanh=hd.quyen_thi_hanh)
    return dong["id"], True


async def het_han_qua_han(conversation_id: Any = None, *, chi_id: Any = None) -> int:
    """Đổi các đề xuất quá hạn sang `het_han` (lười: gọi lúc đọc/duyệt)."""
    rows = await db.fetch(
        """
        UPDATE ai_de_xuat SET trang_thai = 'het_han', cap_nhat_luc = now()
        WHERE trang_thai = 'cho_duyet' AND het_han_luc <= now()
          AND ($1::uuid IS NULL OR conversation_id = $1)
          AND ($2::uuid IS NULL OR id = $2)
        RETURNING id, conversation_id, hanh_dong, muc_uy_quyen
        """, _uuid(conversation_id), _uuid(chi_id))
    for r in rows:
        await _su_kien("ai.de_xuat.het_han", r)
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.ket_thuc_duyet_de_xuat(None, r["id"])
    return len(rows)


async def nhan_duyet(de_xuat_id: UUID, nguoi: dict) -> dict:
    """
    `cho_duyet` -> `da_duyet`, trong MỘT giao dịch có khoá dòng.

    Đây là chốt chống thi hành hai lần: hai người bấm Duyệt cùng lúc thì
    người thứ hai chờ khoá, rồi thấy trạng thái không còn `cho_duyet`.
    """
    nguoi_id = _uuid(nguoi.get("id"))
    # Quá hạn: ghi `het_han` NGOÀI giao dịch dưới. Ghi bên trong rồi ném là
    # giao dịch cuộn lại — đề xuất nằm `cho_duyet` mãi dù đã quá hạn (bắt
    # được bằng test trên Postgres thật, giả lập `db` thì không thấy).
    if await het_han_qua_han(None, chi_id=de_xuat_id):
        raise LoiDeXuat(409, "Đề xuất đã hết hạn — không thi hành.")
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            dong = await conn.fetchrow(
                "SELECT * FROM ai_de_xuat WHERE id = $1 FOR UPDATE", de_xuat_id)
            if dong is None:
                raise LoiDeXuat(404, "Không có đề xuất này")
            if dong["trang_thai"] == "cho_duyet" and dong["het_han_luc"] <= await conn.fetchval("SELECT now()"):
                # Vừa quá hạn trong tích tắc giữa hai câu: từ chối, lần đọc
                # kế tiếp (`liet_ke`) sẽ đổi trạng thái.
                raise LoiDeXuat(409, "Đề xuất đã hết hạn — không thi hành.")
            if dong["trang_thai"] != "cho_duyet":
                raise LoiDeXuat(409, "Đề xuất đã được xử lý: "
                                + NHAN_TRANG_THAI.get(dong["trang_thai"], dong["trang_thai"]))
            # Chính sách đổi SAU khi đề xuất ra đời: quản trị đã nói AI không
            # được làm việc này nữa, thì đề xuất cũ cũng không chạy.
            if await muc_cua(dong["hanh_dong"]) == "khong_su_dung":
                raise LoiDeXuat(409, "Chính sách hiện tại không cho AI làm việc này "
                                     "(Không sử dụng) — đề xuất không còn hiệu lực.")
            # Chống tạo đơn trùng sau khi nhân viên đã tạo đơn thủ công (BA-DH-01.1):
            # nếu đề xuất `tao_don` chưa có `order_id` (chế độ Gợi ý) nhưng nhân viên
            # đã trực tiếp tạo đơn thay thế cho đề xuất này hoặc tạo đơn thủ công
            # cùng sản phẩm/số lượng sau thời điểm đề xuất ra đời, chặn duyệt tại đây
            # để không sinh thêm đơn thứ hai và không trừ kho lần hai.
            if dong["hanh_dong"] == "tao_don" and dong.get("order_id") is None:
                don_thay = await conn.fetchrow(
                    "SELECT o.ma_don, o.trang_thai "
                    "FROM events e "
                    "JOIN orders o ON o.id = e.ref_id "
                    "WHERE e.kind = 'order.created' "
                    "  AND e.detail ->> 'de_xuat_ai_id' = $1 "
                    "  AND o.trang_thai <> 'da_huy' "
                    "ORDER BY e.id DESC LIMIT 1",
                    str(de_xuat_id),
                )
                if don_thay is not None:
                    raise LoiDeXuat(
                        409,
                        f"Nhân viên đã tạo đơn thủ công {don_thay['ma_don']} thay cho "
                        "đề xuất này — không tạo thêm đơn trùng.",
                    )
                dx_obj = noi_dung_don._dict_tu_json(dong.get("de_xuat"))
                sau_dx = noi_dung_don._dict_tu_json(dx_obj.get("sau"))
                items_dx = noi_dung_don._items_tu_json(sau_dx.get("items"))
                if items_dx:
                    vt_dx = noi_dung_don.van_tay_san_pham(items_dx)
                    don_sau = await conn.fetch(
                        "SELECT ma_don, items "
                        "FROM orders "
                        "WHERE conversation_id = $1 "
                        "  AND tao_boi <> 'agent' "
                        "  AND trang_thai <> 'da_huy' "
                        "  AND created_at >= $2 "
                        "ORDER BY created_at DESC LIMIT 20",
                        dong["conversation_id"],
                        dong["tao_luc"],
                    )
                    for d_tc in don_sau:
                        if noi_dung_don.van_tay_san_pham(
                            noi_dung_don._items_tu_json(d_tc.get("items"))
                        ) == vt_dx:
                            raise LoiDeXuat(
                                409,
                                f"Nhân viên đã tạo đơn thủ công {d_tc['ma_don']} với cùng "
                                "sản phẩm sau khi đề xuất này ra đời — không tạo thêm đơn trùng.",
                            )
            dong = await conn.fetchrow(
                "UPDATE ai_de_xuat SET trang_thai=CASE WHEN hanh_dong='sua_don' "
                "THEN 'dang_thuc_thi' ELSE 'da_duyet' END, duyet_boi=$2, duyet_luc=now(), "
                "cap_nhat_luc=now() WHERE id=$1 RETURNING *", de_xuat_id, nguoi_id)
    await _su_kien("ai.de_xuat.duyet", dong, actor=str(nguoi.get("ten_dang_nhap") or "?"),
                   nguoi_duyet_id=str(nguoi_id) if nguoi_id else None)
    from agent.operations import thong_bao_noi_bo

    await thong_bao_noi_bo.ket_thuc_duyet_de_xuat(None, dong["id"])
    return dict(dong)


async def ghi_ket_qua(de_xuat_id: UUID, *, ok: bool, ket_qua: dict | None,
                      loi: str | None, actor: str) -> dict:
    """Finalize a claimed proposal; manual review is never execution success."""
    thu_cong = not ok and bool((ket_qua or {}).get("can_xu_ly_thu_cong"))
    trang_thai = "da_thuc_hien" if ok else "cho_xu_ly_thu_cong" if thu_cong else "loi"
    dong = await db.fetchrow(
        """
        UPDATE ai_de_xuat SET trang_thai = $2,
               thuc_hien_luc = CASE WHEN $2 = 'cho_xu_ly_thu_cong' THEN NULL ELSE now() END,
               ket_qua = $3,
               loi = $4, cap_nhat_luc = now()
        WHERE id = $1 AND trang_thai IN ('da_duyet', 'dang_thuc_thi') RETURNING *
        """, de_xuat_id, trang_thai, ket_qua, (loi or None))
    if dong is None:
        raise LoiDeXuat(409, "Đề xuất không ở trạng thái Đã duyệt.")
    su_kien = "thuc_hien" if ok else "cho_xu_ly_thu_cong" if thu_cong else "loi"
    await _su_kien("ai.de_xuat." + su_kien, dong, actor=actor,
                   ket_qua=ket_qua, loi=(loi or None))
    return dict(dong)


async def hoan_tat_thu_cong(
    de_xuat_id: UUID,
    *,
    nguoi: dict,
    ket_qua: dict,
    ghi_chu: str,
) -> dict:
    """Chốt đề xuất `cho_xu_ly_thu_cong` -> `da_thuc_hien` với khoá dòng chống xác nhận trùng."""
    nguoi_id = _uuid(nguoi.get("id"))
    actor = str(nguoi.get("ten_dang_nhap") or "?")
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            hien = await conn.fetchrow(
                "SELECT * FROM ai_de_xuat WHERE id = $1 FOR UPDATE", de_xuat_id)
            if hien is None:
                raise LoiDeXuat(404, "Không có đề xuất này")
            if hien["hanh_dong"] != "sua_don":
                raise LoiDeXuat(409, "Chỉ đề xuất sửa đơn mới dùng xác nhận xử lý thủ công.")
            if hien["trang_thai"] != "cho_xu_ly_thu_cong":
                raise LoiDeXuat(
                    409,
                    "Đề xuất không ở trạng thái chờ xử lý thủ công: "
                    + NHAN_TRANG_THAI.get(hien["trang_thai"], hien["trang_thai"]),
                )
            dong = await conn.fetchrow(
                """
                UPDATE ai_de_xuat
                   SET trang_thai = 'da_thuc_hien',
                       thuc_hien_luc = now(),
                       ket_qua = $2,
                       loi = NULL,
                       cap_nhat_luc = now()
                 WHERE id = $1 AND trang_thai = 'cho_xu_ly_thu_cong'
                 RETURNING *
                """,
                de_xuat_id,
                ket_qua,
            )
    await _su_kien(
        "ai.de_xuat.xu_ly_thu_cong",
        dong,
        actor=actor,
        nguoi_xu_ly_id=str(nguoi_id) if nguoi_id else None,
        qua="xu_ly_thu_cong",
        order_id=str(dong["order_id"]) if dong.get("order_id") else None,
        ket_qua=ket_qua,
        ghi_chu=ghi_chu[:500],
    )
    return dict(dong)


async def tu_choi(de_xuat_id: UUID, nguoi: dict, ly_do: str = "") -> dict:
    dong = await db.fetchrow(
        """
        UPDATE ai_de_xuat SET trang_thai = 'tu_choi', tu_choi_boi = $2, tu_choi_luc = now(),
               ly_do_tu_choi = $3, cap_nhat_luc = now()
        WHERE id = $1 AND trang_thai = 'cho_duyet' RETURNING *
        """, de_xuat_id, _uuid(nguoi.get("id")), (ly_do or "").strip()[:500] or None)
    if dong is None:
        hien = await db.fetchrow("SELECT trang_thai FROM ai_de_xuat WHERE id = $1", de_xuat_id)
        if hien is None:
            raise LoiDeXuat(404, "Không có đề xuất này")
        raise LoiDeXuat(409, "Đề xuất đã được xử lý: "
                        + NHAN_TRANG_THAI.get(hien["trang_thai"], hien["trang_thai"]))
    await _su_kien("ai.de_xuat.tu_choi", dong, actor=str(nguoi.get("ten_dang_nhap") or "?"),
                   nguoi_tu_choi_id=str(_uuid(nguoi.get("id")) or "") or None,
                   ly_do=(ly_do or "")[:300])
    from agent.operations import thong_bao_noi_bo

    await thong_bao_noi_bo.ket_thuc_duyet_de_xuat(None, dong["id"])
    return dict(dong)


async def dong_theo_don(order_id: Any, su_kien: str, *, boi: str) -> int:
    """
    Đơn vừa được duyệt/huỷ ở màn Đơn hàng (không qua thẻ): đóng đề xuất
    ĐANG CHỜ của chính đơn ấy, kẻo thẻ còn nút Duyệt cho một việc đã xong —
    bấm vào chỉ ra 409, và lịch sử nói "chờ duyệt" mãi.

      duyet  -> đề xuất `tao_don` của đơn: đã thực hiện (qua màn Đơn hàng)
      huy    -> đề xuất `huy_don` của đơn: đã thực hiện; `tao_don`: từ chối
      van_don -> đề xuất `tao_van_don` của đơn: đã thực hiện (nhân viên đã
                 bấm «Tạo vận đơn»; thẻ còn nút Duyệt là mời tạo lần hai)
    """
    if su_kien not in ("duyet", "huy", "van_don"):
        raise ValueError(su_kien)
    try:
        return await _dong_theo_don(order_id, su_kien, boi=boi)
    except Exception as exc:  # noqa: BLE001
        # Đơn ĐÃ duyệt/huỷ xong rồi; ném ở đây là trả 500 cho một thao tác
        # thành công. Nhưng không im: thẻ sẽ còn nút Duyệt (bấm ra 409), nên
        # phải để lại dấu cho người tra.
        log.error("Không đóng được đề xuất AI theo đơn %s: %s: %s",
                  order_id, type(exc).__name__, exc)
        await db.log_event("ai.de_xuat.loi_dong_theo_don", order_id=str(order_id),
                           su_kien=su_kien, ly_do=f"{type(exc).__name__}: {exc}"[:200])
        return 0


async def _dong_theo_don(order_id: Any, su_kien: str, *, boi: str) -> int:
    oid = _uuid(order_id)
    if oid is None:
        return 0
    if su_kien == "duyet":
        sql = ("UPDATE ai_de_xuat SET trang_thai='da_thuc_hien', thuc_hien_luc=now(), "
               "ket_qua=$2, cap_nhat_luc=now() WHERE order_id=$1 AND hanh_dong='tao_don' "
               "AND trang_thai='cho_duyet' RETURNING id, conversation_id, hanh_dong, "
               "muc_uy_quyen, trang_thai")
        rows = await db.fetch(sql, oid, {"qua": "man_don_hang", "boi": boi, "viec": "duyệt đơn"})
    elif su_kien == "van_don":
        rows = await db.fetch(
            "UPDATE ai_de_xuat SET trang_thai='da_thuc_hien', thuc_hien_luc=now(), "
            "ket_qua=$2, cap_nhat_luc=now() WHERE order_id=$1 AND hanh_dong='tao_van_don' "
            "AND trang_thai='cho_duyet' RETURNING id, conversation_id, hanh_dong, "
            "muc_uy_quyen, trang_thai",
            oid, {"qua": "man_don_hang", "boi": boi, "viec": "tạo vận đơn"})
    elif su_kien == "huy":
        rows = await db.fetch(
            "UPDATE ai_de_xuat SET trang_thai = CASE WHEN hanh_dong='huy_don' "
            "THEN 'da_thuc_hien' ELSE 'tu_choi' END, "
            "thuc_hien_luc = CASE WHEN hanh_dong='huy_don' THEN now() END, "
            "ly_do_tu_choi = CASE WHEN hanh_dong='huy_don' THEN NULL "
            "ELSE 'Đơn đã bị huỷ ở màn Đơn hàng' END, "
            "ket_qua=$2, cap_nhat_luc=now() WHERE order_id=$1 AND trang_thai='cho_duyet' "
            "RETURNING id, conversation_id, hanh_dong, muc_uy_quyen, trang_thai",
            oid, {"qua": "man_don_hang", "boi": boi, "viec": "huỷ đơn"})
    else:
        raise ValueError(su_kien)
    for r in rows:
        # Cùng hai loại sự kiện như đi qua thẻ — chỉ khác `qua` — để lịch sử
        # đề xuất không có một trạng thái cuối mà không có sự kiện nào ghi.
        await _su_kien("ai.de_xuat.thuc_hien" if r["trang_thai"] == "da_thuc_hien"
                       else "ai.de_xuat.tu_choi", r, actor=boi, qua="man_don_hang",
                       su_kien_don=su_kien)
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.ket_thuc_duyet_de_xuat(None, r["id"])
    return len(rows)


async def gan_tin_nhan(conversation_id: Any, de_xuat_ids: list) -> None:
    """Gắn tin AI vừa lưu của lượt này vào các đề xuất nó sinh ra (Xem căn cứ)."""
    ids = [u for u in (_uuid(x) for x in de_xuat_ids) if u is not None]
    if not ids:
        return
    try:
        await db.execute(
            """
            UPDATE ai_de_xuat SET message_id = (
                SELECT id FROM messages WHERE conversation_id = $1 AND role = 'agent'
                ORDER BY created_at DESC LIMIT 1)
            WHERE id = ANY($2::uuid[]) AND message_id IS NULL
            """, _uuid(conversation_id), ids)
    except Exception as exc:  # noqa: BLE001 — liên kết hỏng không chặn câu trả lời
        await db.log_event("ai.de_xuat.loi_gan_tin", ref_id=_uuid(conversation_id),
                           ly_do=f"{type(exc).__name__}: {exc}"[:200])


def _iso(x: Any) -> str | None:
    return x.isoformat() if x is not None else None


async def liet_ke(conversation_id: UUID, *, nguoi: dict | None = None) -> list[dict]:
    """Thẻ đề xuất của MỘT hội thoại, kèm người duyệt được không."""
    await het_han_qua_han(conversation_id)
    rows = await db.fetch(
        """
        SELECT d.*, nd1.ho_ten AS ten_duyet, nd2.ho_ten AS ten_tu_choi
        FROM ai_de_xuat d
        LEFT JOIN nguoi_dung nd1 ON nd1.id = d.duyet_boi
        LEFT JOIN nguoi_dung nd2 ON nd2.id = d.tu_choi_boi
        WHERE d.conversation_id = $1 ORDER BY d.tao_luc
        """, conversation_id)
    from agent.security import xac_thuc

    ra = []
    for r in rows:
        hd = DANH_MUC.get(r["hanh_dong"])
        can = ["ai.duyet", *([hd.quyen_thi_hanh] if hd and hd.quyen_thi_hanh else [])]
        thieu = [q for q in can if nguoi is None or not xac_thuc.duoc_phep(nguoi, q)]
        kq_obj = r["ket_qua"] if isinstance(r["ket_qua"], dict) else {}
        da_thu_cong = (
            r["trang_thai"] == "da_thuc_hien"
            and kq_obj.get("qua") == "xu_ly_thu_cong"
        )
        nhan_tt = (
            "Đã xử lý thủ công"
            if da_thu_cong
            else "Đã sửa đơn trên ERPNext"
            if r["trang_thai"] == "da_thuc_hien" and kq_obj.get("qua") == QUA_SUA_ERP
            else NHAN_TRANG_THAI.get(r["trang_thai"], r["trang_thai"])
        )
        ra.append({
            "id": str(r["id"]),
            "hanh_dong": r["hanh_dong"],
            "ten_hanh_dong": hd.ten if hd else r["hanh_dong"],
            "che_do_ai": r["che_do_ai"],
            "muc_uy_quyen": r["muc_uy_quyen"],
            "nhan_muc": NHAN_MUC.get(r["muc_uy_quyen"], r["muc_uy_quyen"]),
            "ly_do_can_duyet": r["ly_do_can_duyet"],
            "trang_thai": r["trang_thai"],
            "nhan_trang_thai": nhan_tt,
            "order_id": str(r["order_id"]) if r["order_id"] else None,
            "message_id": str(r["message_id"]) if r["message_id"] else None,
            "de_xuat": r["de_xuat"] or {},
            "can_cu": r["can_cu"] or {},
            "tao_luc": _iso(r["tao_luc"]),
            "het_han_luc": _iso(r["het_han_luc"]),
            "duyet_boi": r["ten_duyet"], "duyet_luc": _iso(r["duyet_luc"]),
            "tu_choi_boi": r["ten_tu_choi"], "tu_choi_luc": _iso(r["tu_choi_luc"]),
            "ly_do_tu_choi": r["ly_do_tu_choi"],
            "thuc_hien_luc": _iso(r["thuc_hien_luc"]),
            "ket_qua": r["ket_qua"], "loi": r["loi"],
            "duoc_duyet": r["trang_thai"] == "cho_duyet" and not thieu,
            "duoc_hoan_tat_thu_cong": (
                r["trang_thai"] == "cho_xu_ly_thu_cong"
                and r["hanh_dong"] == "sua_don"
                and not thieu
            ),
            "thieu_quyen": (
                thieu
                if r["trang_thai"] in ("cho_duyet", "cho_xu_ly_thu_cong")
                else []
            ),
        })
    return ra


# ---------------------------------------------------------------------------
#  Tiền điều kiện nghiệp vụ cứng (OPEN-08, OPEN-09, BR-CROSS-01) & Chặn 6 Won't + KB-17
# ---------------------------------------------------------------------------

# Các trạng thái vận chuyển tính là ĐÃ BÀN GIAO cho hãng vận chuyển (OPEN-09):
# sau mốc này tuyệt đối chặn tự động / đề xuất sửa đơn, huỷ đơn, huỷ vận đơn.
TRANG_THAI_VAN_CHUYEN_DA_BAN_GIAO = frozenset({
    "picked", "picked_up", "in_transit", "delivering", "out_for_delivery",
    "delivery_failed", "delivered", "returning", "returned",
    "da_lay_hang", "dang_giao", "giao_that_bai", "da_giao", "dang_hoan", "da_hoan",
})

TRANG_THAI_DON_KHONG_SUA_HUY = frozenset({
    "dang_giao", "da_giao", "da_huy", "completed", "cancelled", "closed",
})

HANH_DONG_CAN_SO_HUU_DON = frozenset({
    "sua_don", "huy_don", "tao_van_don", "huy_van_don", "tiep_nhan_doi_tra",
})


@dataclass(frozen=True)
class KetQuaTienDieuKien:
    hanh_dong: str
    hop_le: bool
    vi_pham: tuple[str, ...] = ()
    ly_do: str = ""


@dataclass(frozen=True)
class QuyetDinhThucThi:
    """
    Kết quả tách 3 tầng cho một hành động AI:
      1. `muc_cau_hinh`: trạng thái cấu hình quyền 3 cấp quản trị đã lưu.
      2. `dich_vu_san_sang`: khả năng hệ thống hỗ trợ (`ho_tro` — Business Service/RPC).
      3. `duoc_thuc_thi_tu_dong` / `duoc_tao_de_xuat`: kết quả thực thi thực tế sau khi
         áp chế độ toàn cục + `muc_hieu_luc` + `tien_dieu_kien` cứng (OPEN-08, OPEN-09).
    """
    hanh_dong: str
    muc_cau_hinh: str
    dich_vu_san_sang: bool
    muc_hieu_luc: str
    che_do: str
    tien_dieu_kien: KetQuaTienDieuKien
    duoc_thuc_thi_tu_dong: bool
    duoc_tao_de_xuat: bool
    bi_chan_an_toan: bool
    ly_do_chan: str = ""


def _da_qua_diem_ban_giao_open09(bc: Mapping[str, Any]) -> bool:
    """Kiểm tra mốc bàn giao vận chuyển theo OPEN-09 (hỏng-đóng khi cờ mập mờ)."""
    if bool(bc.get("da_ban_giao_van_chuyen")) or bool(bc.get("van_don_da_lay_hang")):
        return True
    if bc.get("delivery_note_docstatus") == 1 or bool(bc.get("da_xuat_kho")):
        return True
    tt_vc = str(bc.get("trang_thai_van_chuyen") or bc.get("trang_thai_giao_hang") or "").strip().lower()
    if tt_vc in TRANG_THAI_VAN_CHUYEN_DA_BAN_GIAO:
        return True
    tt_don = str(bc.get("trang_thai_don") or bc.get("trang_thai") or "").strip().lower()
    return tt_don in TRANG_THAI_DON_KHONG_SUA_HUY


def kiem_tra_tien_dieu_kien_cung(
    hanh_dong: str,
    bang_chung: Mapping[str, Any] | None = None,
) -> KetQuaTienDieuKien:
    """
    Kiểm tra tiền điều kiện nghiệp vụ cứng ở Backend.

    Cấu hình ủy quyền (`tu_dong` hay `co_phe_duyet`) KHÔNG BAO GIỜ được vượt qua
    Business Rules (`OPEN-08`, `OPEN-09`, `BR-CROSS-01`, xác nhận của khách hàng).
    Thiếu bằng chứng bắt buộc = từ chối (fail-closed).
    """
    hd = DANH_MUC.get(hanh_dong)
    if hd is None:
        return KetQuaTienDieuKien(
            hanh_dong=hanh_dong,
            hop_le=False,
            vi_pham=("hanh_dong_la",),
            ly_do="Hành động không nằm trong danh mục ủy quyền.",
        )
    if hanh_dong == "chuyen_nhan_vien":
        return KetQuaTienDieuKien(hanh_dong=hanh_dong, hop_le=True)
    if not hd.ho_tro and not hd.cho_phep_cau_hinh_muc:
        return KetQuaTienDieuKien(
            hanh_dong=hanh_dong,
            hop_le=False,
            vi_pham=("hanh_dong_bi_cam_cung",),
            ly_do=f"«{hd.ten}» bị cấm thực thi tự động trên AI.",
        )
    if bang_chung is None:
        return KetQuaTienDieuKien(
            hanh_dong=hanh_dong,
            hop_le=False,
            vi_pham=("thieu_bang_chung_nghiep_vu",),
            ly_do="Thiếu bằng chứng nghiệp vụ bắt buộc để kiểm tra điều kiện thực thi.",
        )

    loi: list[str] = []
    if hanh_dong in HANH_DONG_CAN_SO_HUU_DON and bang_chung.get("thuoc_khach_hien_tai") is not True:
        loi.append("khong_thuoc_pham_vi_khach")

    if hanh_dong == "tao_don":
        if bang_chung.get("khach_da_xac_nhan") is not True:
            loi.append("chua_co_xac_nhan_khach")
        if bang_chung.get("du_thong_tin_nhan_hang") is not True:
            loi.append("thieu_thong_tin_nhan_hang")
        if bang_chung.get("gia_tu_danh_muc") is not True or bool(bang_chung.get("co_giam_gia_tuy_y")):
            loi.append("gia_khong_tu_nguon_tham_quyen")
        if bang_chung.get("du_ton_kho_song") is not True:
            loi.append("khong_du_ton_kho_song")

    elif hanh_dong == "sua_don":
        if bang_chung.get("khach_da_xac_nhan") is not True:
            loi.append("chua_co_xac_nhan_khach")
        if _da_qua_diem_ban_giao_open09(bang_chung):
            loi.append("open09_da_ban_giao_hoac_da_xuat_kho")
        if bool(bang_chung.get("co_van_don_hoat_dong")) or str(bang_chung.get("ma_van_don") or "").strip():
            loi.append("da_co_van_don_hoat_dong")
        if bool(bang_chung.get("co_van_don_unknown_timeout")) or str(bang_chung.get("trang_thai_don") or "") == "cho_dong_bo":
            loi.append("dang_cho_doi_soat_giao_dich")

    elif hanh_dong == "huy_don":
        if bang_chung.get("khach_da_xac_nhan") is not True:
            loi.append("chua_co_xac_nhan_khach")
        if _da_qua_diem_ban_giao_open09(bang_chung):
            loi.append("open09_da_ban_giao_hoac_da_xuat_kho")
        if bool(bang_chung.get("co_van_don_unknown_timeout")):
            loi.append("open09_van_don_unknown_timeout")
        if bool(bang_chung.get("co_van_don_hoat_dong")):
            loi.append("can_huy_van_don_truoc_khi_huy_don")

    elif hanh_dong == "tao_van_don":
        # OPEN-08: 5 điều kiện cứng trước khi cho phép tạo vận đơn.
        tt_don = str(bang_chung.get("trang_thai_don") or bang_chung.get("trang_thai") or "").strip().lower()
        don_xac_nhan = (
            bang_chung.get("don_da_xac_nhan") is True
            or tt_don in ("da_chot", "confirmed", "sales_order_submitted")
        )
        if not don_xac_nhan:
            loi.append("open08_don_chua_xac_nhan")
        if "erp_docstatus" in bang_chung and bang_chung.get("erp_docstatus") != 1:
            loi.append("open08_sales_order_chua_submit")
        if bang_chung.get("du_giu_hang") is not True:
            loi.append("open08_chua_giu_du_hang")
        if bang_chung.get("dia_chi_hop_le") is not True:
            loi.append("open08_dia_chi_khong_hop_le")
        so_vd = bang_chung.get("so_van_don_hoat_dong", 0)
        if bool(bang_chung.get("co_van_don_hoat_dong")) or (isinstance(so_vd, int) and so_vd > 0):
            loi.append("open08_da_co_van_don_hoat_dong")
        if bool(bang_chung.get("co_van_don_unknown_timeout")):
            loi.append("open08_dang_co_unknown_timeout")

    elif hanh_dong == "huy_van_don":
        if bang_chung.get("khach_da_xac_nhan") is not True:
            loi.append("chua_co_xac_nhan_khach")
        if bang_chung.get("co_van_don_hoat_dong") is not True:
            loi.append("khong_co_van_don_hoat_dong")
        if _da_qua_diem_ban_giao_open09(bang_chung):
            loi.append("open09_da_ban_giao_hoac_da_xuat_kho")
        if bool(bang_chung.get("co_van_don_unknown_timeout")):
            loi.append("open09_van_don_unknown_timeout")

    elif hanh_dong == "tiep_nhan_doi_tra":
        tt_don = str(bang_chung.get("trang_thai_don") or bang_chung.get("trang_thai") or "").strip().lower()
        da_giao = bang_chung.get("don_da_giao") is True or tt_don in ("da_giao", "delivered", "completed")
        if not da_giao:
            loi.append("don_chua_giao_khong_the_doi_tra")
        if not str(bang_chung.get("ly_do") or "").strip() and bang_chung.get("co_ly_do_doi_tra") is not True:
            loi.append("thieu_ly_do_doi_tra")
        if bool(bang_chung.get("yeu_cau_tu_duyet_rma")) or bool(bang_chung.get("yeu_cau_tu_hoan_tien")):
            loi.append("cam_tu_duyet_doi_tra_hoac_hoan_tien")

    if loi:
        return KetQuaTienDieuKien(
            hanh_dong=hanh_dong,
            hop_le=False,
            vi_pham=tuple(loi),
            ly_do="Không thoả tiền điều kiện nghiệp vụ cứng: " + ", ".join(loi),
        )
    return KetQuaTienDieuKien(hanh_dong=hanh_dong, hop_le=True)


async def quyet_dinh_kem_dieu_kien(
    hanh_dong: str,
    conversation_id: Any,
    bang_chung: Mapping[str, Any] | None = None,
) -> QuyetDinhThucThi:
    """
    Hợp nhất 3 tầng kiểm soát ủy quyền AI (cấu hình 3 cấp + cờ dịch vụ sẵn sàng +
    tiền điều kiện cứng OPEN-08/OPEN-09/phạm vi dữ liệu).
    """
    hd = DANH_MUC.get(hanh_dong)
    dich_vu = bool(hd and hd.ho_tro)
    muc_ch = await muc_cau_hinh_cua(hanh_dong)
    muc_hl = await muc_cua(hanh_dong)
    che_do, ly_do_cd = await che_do_hieu_luc(conversation_id)
    kq_dk = kiem_tra_tien_dieu_kien_cung(hanh_dong, bang_chung)

    if hd is None:
        return QuyetDinhThucThi(
            hanh_dong=hanh_dong, muc_cau_hinh="khong_su_dung", dich_vu_san_sang=False,
            muc_hieu_luc="khong_su_dung", che_do=che_do, tien_dieu_kien=kq_dk,
            duoc_thuc_thi_tu_dong=False, duoc_tao_de_xuat=False, bi_chan_an_toan=True,
            ly_do_chan="Hành động lạ ngoài danh mục — chặn hỏng-đóng.",
        )
    if not dich_vu:
        # Kể cả quản trị đã đặt `muc_cau_hinh = "tu_dong"`, khi Business Service
        # chưa triển khai (`ho_tro=False`) thì thực thi thực tế luôn bị chặn cứng.
        co_de_xuat_thu_cong = (
            hanh_dong == "sua_don"
            and muc_ch != "khong_su_dung"
            and kq_dk.hop_le
        )
        phu_thuoc = f" ({hd.wp_phu_thuoc})" if hd.wp_phu_thuoc else ""
        return QuyetDinhThucThi(
            hanh_dong=hanh_dong, muc_cau_hinh=muc_ch, dich_vu_san_sang=False,
            muc_hieu_luc="khong_su_dung", che_do=che_do, tien_dieu_kien=kq_dk,
            duoc_thuc_thi_tu_dong=False, duoc_tao_de_xuat=co_de_xuat_thu_cong,
            bi_chan_an_toan=True,
            ly_do_chan=(
                kq_dk.ly_do if not kq_dk.hop_le
                else f"Dịch vụ nghiệp vụ cho «{hd.ten}» chưa kích hoạt{phu_thuoc} — chặn thực thi tự động."
            ),
        )
    if muc_hl == "khong_su_dung":
        return QuyetDinhThucThi(
            hanh_dong=hanh_dong, muc_cau_hinh=muc_ch, dich_vu_san_sang=True,
            muc_hieu_luc=muc_hl, che_do=che_do, tien_dieu_kien=kq_dk,
            duoc_thuc_thi_tu_dong=False, duoc_tao_de_xuat=False, bi_chan_an_toan=True,
            ly_do_chan=f"Chính sách ủy quyền đặt «{hd.ten}» ở mức Không sử dụng.",
        )
    if not kq_dk.hop_le:
        return QuyetDinhThucThi(
            hanh_dong=hanh_dong, muc_cau_hinh=muc_ch, dich_vu_san_sang=True,
            muc_hieu_luc=muc_hl, che_do=che_do, tien_dieu_kien=kq_dk,
            duoc_thuc_thi_tu_dong=False, duoc_tao_de_xuat=False, bi_chan_an_toan=True,
            ly_do_chan=kq_dk.ly_do,
        )
    if che_do == "goi_y" or muc_hl == "co_phe_duyet":
        return QuyetDinhThucThi(
            hanh_dong=hanh_dong, muc_cau_hinh=muc_ch, dich_vu_san_sang=True,
            muc_hieu_luc=muc_hl, che_do=che_do, tien_dieu_kien=kq_dk,
            duoc_thuc_thi_tu_dong=False, duoc_tao_de_xuat=True, bi_chan_an_toan=False,
            ly_do_chan=ly_do_cd if che_do == "goi_y" else f"Chính sách «{hd.ten}» yêu cầu phê duyệt.",
        )
    return QuyetDinhThucThi(
        hanh_dong=hanh_dong, muc_cau_hinh=muc_ch, dich_vu_san_sang=True,
        muc_hieu_luc=muc_hl, che_do=che_do, tien_dieu_kien=kq_dk,
        duoc_thuc_thi_tu_dong=True, duoc_tao_de_xuat=False, bi_chan_an_toan=False,
    )


# ---------------------------------------------------------------------------
#  Rào chắn mã nguồn cho 6 Won't CODE_ENFORCED_BLOCK + KB-17 (Mục 3.3)
#  Tái sử dụng nguồn sự thật duy nhất từ `kiem_soat_giao_dich` (giữ tính thuần).
# ---------------------------------------------------------------------------
from agent.commerce.kiem_soat_giao_dich import DANH_MUC_CAM_AI, QuyTacCamAI, ViPhamCamAI, kiem_tra_cong_cu_bi_cam_cung  # noqa: F401 -- tái xuất hợp đồng chặn AI

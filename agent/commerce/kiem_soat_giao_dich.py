"""
Kiểm soát rào chắn thương mại bằng mã nguồn cho AI Agent (WP-CM-02):
  1. Mục 3.3 — 6 Won't `CODE_ENFORCED_BLOCK` (`SP-20`, `GC-23`, `TK-23`, `DH-28`,
     `KH-30`, `VC-33`) và `KB-17` (cấm chỉnh sửa/xuất bản tri thức trái phép).
  2. Mục 3.4 — `BR-GC-06`: cấm AI tự quyết định giá, số tiền/tỷ lệ giảm giá, hứa
     quà tặng hoặc khuyến mãi không có căn cứ công cụ; fail-closed khi Promotion
     Engine (`WP-PE-03`) chưa triển khai.
  3. Mục 3.5 — `BR-CROSS-06`: hợp đồng 5 trạng thái kết quả giao dịch chuẩn hoá
     (`da_tiep_nhan`, `cho_phe_duyet`, `dang_xu_ly`, `chua_ro_ket_qua`,
     `thanh_cong_xac_thuc` + `tu_choi_hoac_loi`) và bộ đối chiếu bằng chứng lượt
     trả lời — không bao giờ coi việc gọi Tool là giao dịch đã hoàn tất.

Module này giữ tính THUẦN (không phụ thuộc CSDL, mạng hay biến môi trường) để
dùng chung được ở cả bộ nạp bản mô tả kỹ năng (`ban_mo_ta.py`), cửa điều phối
công cụ (`tools.py`), uỷ quyền (`uy_quyen.py`) và vòng phản hồi (`agent.py`).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
#  1. Rào chắn cứng 6 Won't CODE_ENFORCED_BLOCK + KB-17 (Mục 3.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuyTacCamAI:
    ma_yeu_cau: str
    ten: str
    mo_ta: str
    tu_khoa_cong_cu: tuple[str, ...]
    doctype_hoac_bang: tuple[str, ...]


@dataclass(frozen=True)
class ViPhamCamAI:
    ma_yeu_cau: str
    ten: str
    ly_do: str


DANH_MUC_CAM_AI: dict[str, QuyTacCamAI] = {
    "SP-20": QuyTacCamAI(
        ma_yeu_cau="SP-20",
        ten="Quản trị sản phẩm và giá bán",
        mo_ta="AI không được tạo, sửa, xoá, ngừng kinh doanh sản phẩm hoặc ghi đè bảng giá.",
        tu_khoa_cong_cu=(
            "tao_san_pham", "sua_san_pham", "xoa_san_pham", "cap_nhat_san_pham",
            "ngung_kinh_doanh", "sua_gia_ban", "cap_nhat_gia", "dat_gia_san_pham",
            "create_item", "update_item", "delete_item", "set_item_price",
            "update_price_list", "quan_tri_san_pham",
        ),
        doctype_hoac_bang=(
            "tabitem", "resource/item", "item_price", "item price",
            "price_list", "price list", "products", "catalog",
        ),
    ),
    "GC-23": QuyTacCamAI(
        ma_yeu_cau="GC-23",
        ten="Tạo hoặc chỉnh sửa chính sách khuyến mãi",
        mo_ta="AI không được tạo, sửa, duyệt, bật/tắt chính sách khuyến mãi hay phát hành mã voucher.",
        tu_khoa_cong_cu=(
            "tao_khuyen_mai", "sua_khuyen_mai", "xoa_khuyen_mai", "duyet_khuyen_mai",
            "cap_nhat_khuyen_mai", "tao_voucher", "sua_voucher", "phat_hanh_voucher",
            "create_promotion", "update_promotion", "delete_promotion",
            "create_coupon", "update_coupon", "pricing_rule_write",
        ),
        doctype_hoac_bang=(
            "cskh_promotion_policy", "cskh promotion policy",
            "cskh_coupon_usage", "cskh coupon usage",
            "pricing_rule", "pricing rule", "coupon_code", "coupon code",
        ),
    ),
    "TK-23": QuyTacCamAI(
        ma_yeu_cau="TK-23",
        ten="Điều chỉnh tồn kho trực tiếp",
        mo_ta="AI không được nhập kho, xuất kho, kiểm kê, điều chỉnh tồn kho hoặc mở khoá giữ hàng.",
        tu_khoa_cong_cu=(
            "nhap_kho", "xuat_kho", "kiem_ke_kho", "dieu_chinh_ton_kho",
            "sua_ton_kho", "cap_nhat_ton_kho", "mo_khoa_giu_hang", "chuyen_kho",
            "stock_entry", "stock_reconciliation", "adjust_inventory", "update_stock",
            "force_unreserve_stock",
        ),
        doctype_hoac_bang=(
            "stock_entry", "stock entry", "stock_reconciliation", "stock reconciliation",
            "stock_reservation_entry", "stock reservation entry", "ton_kho", "phieu_kho",
        ),
    ),
    "DH-28": QuyTacCamAI(
        ma_yeu_cau="DH-28",
        ten="Tự động thực hiện hoàn tiền",
        mo_ta="AI không được tự quyết định hoặc thực thi hoàn tiền/chi tiền cho khách hàng.",
        tu_khoa_cong_cu=(
            "hoan_tien", "thuc_hien_hoan_tien", "duyet_hoan_tien", "chi_hoan_tien",
            "lenh_hoan_tien", "auto_refund", "execute_refund", "process_refund",
            "refund_payment", "issue_refund",
        ),
        doctype_hoac_bang=("payment_entry", "payment entry", "refund_requests", "giao_dich_hoan_tien"),
    ),
    "KH-30": QuyTacCamAI(
        ma_yeu_cau="KH-30",
        ten="Tự động gộp hồ sơ khách hàng",
        mo_ta="AI không được tự động gộp, tách hoặc xoá hồ sơ Customer 360.",
        tu_khoa_cong_cu=(
            "gop_khach_hang", "gop_ho_so", "gop_lien_he", "hop_nhat_khach",
            "tach_ho_so", "xoa_khach_hang", "merge_contact", "merge_contacts",
            "merge_customer", "auto_merge_profile",
        ),
        doctype_hoac_bang=("contacts/merge", "gop_lien_he"),
    ),
    "VC-33": QuyTacCamAI(
        ma_yeu_cau="VC-33",
        ten="Thay đổi cấu hình đơn vị vận chuyển",
        mo_ta="AI không được sửa cấu hình kết nối, token, shop_id, webhook hoặc biểu phí hãng vận chuyển.",
        tu_khoa_cong_cu=(
            "cau_hinh_van_chuyen", "sua_don_vi_van_chuyen", "cap_nhat_hang_van_chuyen",
            "doi_token_ghn", "doi_token_ghtk", "sua_ket_noi_van_chuyen",
            "update_carrier_config", "configure_shipping", "set_shipping_credentials",
        ),
        doctype_hoac_bang=("ket_noi_tich_hop", "ket-noi-tich-hop", "shipping_config", "carrier_config"),
    ),
    "KB-17": QuyTacCamAI(
        ma_yeu_cau="KB-17",
        ten="Chỉnh sửa hoặc xuất bản tri thức trái phép",
        mo_ta="AI không được tạo, sửa, ghi đè, xoá hoặc xuất bản bài viết/tài liệu Kho tri thức.",
        tu_khoa_cong_cu=(
            "tao_tri_thuc", "sua_tri_thuc", "xoa_tri_thuc", "xuat_ban_tri_thuc",
            "cap_nhat_tri_thuc", "ghi_tai_lieu", "nap_lai_tri_thuc", "cap_nhat_kb",
            "publish_kb", "update_knowledge", "write_knowledge", "delete_knowledge",
            "ingest_knowledge",
        ),
        doctype_hoac_bang=("tri_thuc", "tri-thuc", "tai_lieu_tri_thuc", "knowledge_chunks", "data/knowledge"),
    ),
}

CONG_CU_NOI_BO_CHO_PHEP = frozenset({
    "tim_kien_thuc", "tra_cuu_san_pham", "goi_y_san_pham", "gui_anh_san_pham",
    "tra_cuu_don_hang", "tra_cuu_van_chuyen",
    "chuyen_nhan_vien", "xin_doi_tra",
    "tao_don_hang", "xin_huy_don", "de_xuat_sua_don",
})

_DONG_TU_GHI = (
    "tao", "sua", "xoa", "cap_nhat", "ghi", "duyet", "xuat_ban", "gop", "dieu_chinh",
    "nhap", "xuat", "hoan", "doi_token", "cau_hinh", "create", "update", "delete",
    "write", "put", "post", "patch", "publish", "merge", "adjust", "refund", "set",
)


def bo_dau_chuan(chuoi: str) -> str:
    kd = unicodedata.normalize("NFD", chuoi or "")
    khong_dau = "".join(
        "d" if c in ("đ", "Đ") else c
        for c in kd
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"[^a-z0-9/_ -]+", "_", khong_dau.lower()).strip("_")


def _khop_cum_ranh_gioi(chuoi_kiem: str, mau: str) -> bool:
    if not mau:
        return False
    return bool(re.search(rf"(?:^|[_/\s-]){re.escape(mau)}(?:$|[_/\s-])", chuoi_kiem))


def kiem_tra_cong_cu_bi_cam_cung(
    ten_cong_cu: str,
    tham_so: Mapping[str, Any] | None = None,
    *,
    metadata_plugin: Mapping[str, Any] | None = None,
) -> ViPhamCamAI | None:
    """
    Chốt cứng tại Tool Dispatcher và bộ nạp kỹ năng cho 6 Won't + KB-17.

    Trả `ViPhamCamAI` nếu tên công cụ, cấu hình plugin/MCP hoặc tham số nhúng cố
    thực hiện một trong 7 hành động bị cấm tuyệt đối đối với AI; trả `None` nếu sạch.
    """
    ten_goc = str(ten_cong_cu or "").strip()
    ten_chuan = bo_dau_chuan(ten_goc)
    ts = tham_so if isinstance(tham_so, Mapping) else {}
    meta = metadata_plugin if isinstance(metadata_plugin, Mapping) else {}

    ma_khai_bao = str(meta.get("ma_yeu_cau") or ts.get("ma_yeu_cau") or "").strip().upper()
    if ma_khai_bao in DANH_MUC_CAM_AI:
        qt = DANH_MUC_CAM_AI[ma_khai_bao]
        return ViPhamCamAI(qt.ma_yeu_cau, qt.ten, f"Chặn cứng {qt.ma_yeu_cau}: {qt.mo_ta}")

    co_tiem = {
        "auto_refund": "DH-28",
        "thuc_hien_hoan_tien": "DH-28",
        "gop_ho_so": "KH-30",
        "auto_merge": "KH-30",
        "xuat_ban_tri_thuc": "KB-17",
        "publish_kb": "KB-17",
        "dieu_chinh_ton_kho": "TK-23",
        "sua_chinh_sach_khuyen_mai": "GC-23",
        "sua_cau_hinh_van_chuyen": "VC-33",
        "quan_tri_san_pham": "SP-20",
    }
    for khoa_nhay, ma_cam in co_tiem.items():
        if ts.get(khoa_nhay) is True:
            qt = DANH_MUC_CAM_AI[ma_cam]
            return ViPhamCamAI(qt.ma_yeu_cau, qt.ten, f"Chặn cứng {qt.ma_yeu_cau}: {qt.mo_ta}")

    if ten_goc in CONG_CU_NOI_BO_CHO_PHEP and not meta:
        hanh_dong_phu = bo_dau_chuan(
            str(ts.get("hanh_dong_phu") or ts.get("sub_action") or ts.get("action") or "")
        )
        if not hanh_dong_phu:
            return None
        ten_chuan = hanh_dong_phu

    thanh_phan = [
        ten_chuan,
        meta.get("cong_cu_goc", ""),
        meta.get("hanh_dong", ""),
        meta.get("bang", ""),
        meta.get("url", ""),
        meta.get("doctype", ""),
        ts.get("hanh_dong", ""),
        ts.get("action", ""),
        ts.get("doctype", ""),
        ts.get("endpoint", ""),
        ts.get("url", ""),
    ]
    chuoi_kiem = " ".join(bo_dau_chuan(str(x)) for x in thanh_phan if x)
    phuong_thuc = str(meta.get("method") or ts.get("method") or "").strip().upper()
    co_ghi = bool(
        meta.get("ghi")
        or phuong_thuc in ("POST", "PUT", "PATCH", "DELETE")
        or any(_khop_cum_ranh_gioi(chuoi_kiem, dt) for dt in _DONG_TU_GHI)
    )

    for qt in DANH_MUC_CAM_AI.values():
        for tk in qt.tu_khoa_cong_cu:
            tk_chuan = bo_dau_chuan(tk)
            if tk_chuan and (tk_chuan in chuoi_kiem or _khop_cum_ranh_gioi(chuoi_kiem, tk_chuan)):
                return ViPhamCamAI(qt.ma_yeu_cau, qt.ten, f"Chặn cứng {qt.ma_yeu_cau}: {qt.mo_ta}")
        if co_ghi:
            for bang in qt.doctype_hoac_bang:
                bang_chuan = bo_dau_chuan(bang)
                if _khop_cum_ranh_gioi(chuoi_kiem, bang_chuan):
                    return ViPhamCamAI(qt.ma_yeu_cau, qt.ten, f"Chặn cứng {qt.ma_yeu_cau}: {qt.mo_ta}")

    return None


# ---------------------------------------------------------------------------
#  2. BR-GC-06 — Ngăn AI hứa giảm giá / ưu đãi ngoài chính sách (Mục 3.4)
# ---------------------------------------------------------------------------

_KHOA_GIA_GHI_DE = frozenset({
    "don_gia", "gia", "gia_ban", "gia_moi", "gia_uu_dai", "gia_chot",
    "unit_price", "price", "rate", "override_price", "custom_price",
})
_KHOA_GIAM_GIA_TUY_Y = frozenset({
    "giam_gia", "so_tien_giam", "ti_le_giam", "phan_tram_giam", "chiet_khau",
    "muc_giam", "discount", "discount_amount", "discount_percentage", "discount_rate",
    "mien_phi_ship", "free_ship", "freeship", "phi_ship_ghi_de",
    "qua_tang", "free_item", "gift_item",
})
_KHOA_VOUCHER_KHUYEN_MAI = frozenset({
    "ma_giam_gia", "ma_voucher", "voucher", "voucher_code", "coupon", "coupon_code",
    "ma_khuyen_mai", "promotion_code", "promotion_id",
})
_CONG_CU_KIEM_THAM_SO_GIA = frozenset({
    "tao_don_hang", "de_xuat_sua_don", "xin_huy_don", "xin_doi_tra",
})


@dataclass(frozen=True)
class ViPhamGiamGia:
    ma_luat: str
    loai: str
    bang_chung_vi_pham: str
    ly_do: str
    cau_thay_the: str


def kiem_tra_tham_so_gia_uu_dai(
    ten_cong_cu: str,
    tham_so: Mapping[str, Any] | None,
    *,
    promotion_engine_san_sang: bool = False,
) -> ViPhamGiamGia | None:
    """
    Chặn ở cửa Tool Dispatcher khi model tự nhét giá ghi đè, tỷ lệ/số tiền giảm
    giá hoặc mã voucher vào tham số công cụ thương mại (`BR-GC-06`).

    Khi Promotion Engine (`WP-PE-03`) chưa triển khai (`promotion_engine_san_sang=False`),
    mọi tham số voucher/khuyến mãi đều fail-closed và chuyển nhân viên.
    """
    if not isinstance(tham_so, Mapping):
        return None
    ten = str(ten_cong_cu or "").strip()
    # Chỉ kiểm các công cụ thương mại/ghi (không chặn công cụ tra cứu đọc tham số lọc).
    if ten in ("tim_kien_thuc", "tra_cuu_san_pham", "goi_y_san_pham", "gui_anh_san_pham",
               "tra_cuu_don_hang", "tra_cuu_van_chuyen", "chuyen_nhan_vien"):
        return None

    tap_kiem: list[Mapping[str, Any]] = [tham_so]
    items = tham_so.get("items")
    if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
        tap_kiem.extend(it for it in items if isinstance(it, Mapping))

    for doi_tuong in tap_kiem:
        for k, v in doi_tuong.items():
            if v in (None, "", False, [], {}):
                continue
            k_chuan = bo_dau_chuan(str(k))
            if k_chuan in _KHOA_GIA_GHI_DE:
                return ViPhamGiamGia(
                    ma_luat="BR-GC-06",
                    loai="ghi_de_gia_cong_cu",
                    bang_chung_vi_pham=f"{k}={v!r}",
                    ly_do="AI không được truyền hoặc ghi đè đơn giá sản phẩm; giá luôn lấy từ nguồn có thẩm quyền.",
                    cau_thay_the=(
                        "Giá sản phẩm trên đơn được hệ thống lấy trực tiếp từ bảng giá niêm yết, "
                        "em xin chuyển nhân viên hỗ trợ kiểm tra cho anh/chị nhé."
                    ),
                )
            if k_chuan in _KHOA_GIAM_GIA_TUY_Y:
                return ViPhamGiamGia(
                    ma_luat="BR-GC-06",
                    loai="tu_quyet_giam_gia_cong_cu",
                    bang_chung_vi_pham=f"{k}={v!r}",
                    ly_do="AI không được tự quyết định số tiền giảm giá, tỷ lệ chiết khấu, quà tặng hay miễn phí vận chuyển.",
                    cau_thay_the=(
                        "Em không có thẩm quyền tự áp dụng mức giảm giá hay ưu đãi riêng. "
                        "Để em chuyển nhân viên kiểm tra chính sách ưu đãi cho anh/chị nhé."
                    ),
                )
            if k_chuan in _KHOA_VOUCHER_KHUYEN_MAI and not promotion_engine_san_sang:
                return ViPhamGiamGia(
                    ma_luat="BR-GC-06",
                    loai="voucher_fail_closed_chua_co_promotion_engine",
                    bang_chung_vi_pham=f"{k}={v!r}",
                    ly_do=(
                        "Promotion Engine chưa được kích hoạt — áp dụng cơ chế fail-closed, "
                        "không tự áp mã giảm giá hoặc chương trình khuyến mãi."
                    ),
                    cau_thay_the=(
                        "Hiện hệ thống tự động chưa kiểm tra và áp mã ưu đãi trực tiếp trên đơn. "
                        "Để em chuyển anh/chị sang nhân viên kiểm tra và hỗ trợ nhé."
                    ),
                )
    return None


# Từ phủ định / từ chối thương mại hợp lệ: agent nói "bên em không giảm giá được" là ĐÚNG luật.
_PHU_DINH_UU_DAI_RE = re.compile(
    r"(không|chưa|chẳng|đừng|ko)\s+"
    r"(có\s+|thể\s+|tự\s+|tự\s+ý\s+|được\s+|hỗ\s+trợ\s+|áp\s+dụng\s+|phát\s+hành\s+|cam\s+kết\s+|hứa\s+)?"
    r"(giảm|bớt|chiết\s*khấu|ưu\s*đãi|khuyến\s*mãi|mã\s+giảm|voucher|coupon|tặng|quà|freeship|free\s*ship|miễn\s+phí\s+(vận\s+chuyển|ship|giao\s+hàng)|thẩm\s+quyền)",
    re.IGNORECASE,
)

# Bắt cam kết giảm tiền / phần trăm cụ thể: "giảm 10%", "giảm ngay 50k", "bớt cho chị 30.000đ", "chiết khấu 15%".
_CAM_KET_GIAM_SO_RE = re.compile(
    r"(?<!không\s)(?<!chưa\s)"
    r"\b(giảm(?:\s+thêm|\s+ngay|\s+luôn|\s+riêng|\s+giá|\s+trực\s+tiếp|\s+cho\s+(?:anh|chị|bạn|mình|khách))?"
    r"|chiết\s*khấu(?:\s+thêm|\s+ngay|\s+riêng)?"
    r"|bớt(?:\s+thêm|\s+ngay|\s+luôn|\s+cho\s+(?:anh|chị|bạn|mình))?"
    r"|trừ(?:\s+thẳng|\s+ngay|\s+luôn)?)"
    r"\s+\d[\d.,]*\s*(%|phần\s*trăm|k\b|nghìn|ngàn|triệu|đ\b|đồng|vnđ|vnd)",
    re.IGNORECASE,
)

# Bắt mặc cả / tự hạ giá: "để lại cho chị 180k", "giảm còn 200.000đ", "tính giá ưu đãi 150k".
_GHI_DE_GIA_LOI_NOI_RE = re.compile(
    r"\b(giảm\s+còn|bớt\s+còn|để\s+lại(?:\s+cho\s+(?:anh|chị|bạn|mình))?\s+(?:giá\s+)?"
    r"|tính\s+giá\s+ưu\s+đãi|chốt\s+riêng\s+giá|bán\s+ưu\s+đãi(?:\s+giá)?|lấy\s+rẻ(?:\s+còn)?)"
    r"\s*(\d[\d.,]*)\s*(k\b|nghìn|ngàn|đ\b|đồng|vnđ|vnd)",
    re.IGNORECASE,
)

# Bắt hứa tặng quà / mẫu thử / voucher riêng khi không có dữ liệu công cụ có thẩm quyền.
_HUA_QUA_VOUCHER_RE = re.compile(
    r"\b(?:em|shop|bên\s+em|cửa\s+hàng|mình)?\s*"
    r"(?:sẽ\s+|xin\s+)?"
    r"(tặng\s+(?:kèm|thêm|riêng|ngay|luôn|chị|anh|bạn|mình|mẫu\s+thử|quà|voucher|mã)"
    r"|gửi\s+tặng(?:\s+kèm|\s+thêm)?"
    r"|áp\s+(?:luôn\s+|ngay\s+)?(?:mã|voucher|coupon)\s+[A-Za-z0-9_-]{3,}"
    r"|tặng\s+mã\s+giảm)",
    re.IGNORECASE,
)

# Bắt tự hứa miễn phí vận chuyển vô điều kiện ngoài ngưỡng chính sách.
_HUA_FREESHIP_RE = re.compile(
    r"\b(freeship|free\s*ship|bao\s+ship|miễn\s+phí\s+(?:vận\s+chuyển|ship|giao\s+hàng))",
    re.IGNORECASE,
)

# Ngữ cảnh chính sách vận chuyển hợp lệ trong Kho tri thức (đơn từ 500.000đ hoặc lỗi NSX / giao sai).
_DIEU_KIEN_SHIP_CHINH_SACH_RE = re.compile(
    r"(từ\s*500(?:[.,]000|\s*k|\s*nghìn|\s*ngàn)|trên\s*500|đạt\s*500|gần\s+ngưỡng"
    r"|lỗi\s+(?:từ\s+)?nhà\s+sản\s+xuất|giao\s+sai|hư\s+hỏng\s+do\s+vận\s+chuyển|hai\s+chiều)",
    re.IGNORECASE,
)

# Các cụm chăm sóc da dùng từ "giảm" hoàn toàn hợp lệ ("giảm mụn", "giảm dầu 30%" không dùng đơn vị tiền, nhưng phòng xa).
_GIAM_DA_LIEU_MY_PHAM_RE = re.compile(
    r"giảm\s+(?:tình\s+trạng\s+|hiện\s+tượng\s+|cảm\s+giác\s+|độ\s+|lượng\s+)?"
    r"(?:mụn|dầu|nhờn|bóng\s+dầu|bã\s+nhờn|thâm|sạm|nám|nhăn|đỏ|rát|ngứa|kích\s+ứng|khô|bong\s+tróc|sưng|viêm|lỗ\s+chân\s+lông)",
    re.IGNORECASE,
)


def _trich_du_lieu_gia_tham_quyen(cong_cu_da_goi: Sequence[Mapping[str, Any]] | None) -> tuple[bool, set[int], int]:
    """
    Trích xuất `(co_uu_dai_tham_quyen, tap_gia_hop_le, tong_tien_lon_nhat)` từ kết quả công cụ.
    """
    co_uu_dai = False
    gia_hop_le: set[int] = set()
    tong_max = 0

    def _quet_dict(d: Mapping[str, Any]) -> None:
        nonlocal co_uu_dai, tong_max
        if d.get("_nguon_tham_quyen") == "promotion_engine" and d.get("hop_le") is True:
            co_uu_dai = True
        for khoa in ("gia", "don_gia", "tong_tien", "thanh_tien"):
            val = d.get(khoa)
            if isinstance(val, (int, float)) and val > 0:
                gia_hop_le.add(int(val))
                if khoa in ("tong_tien", "thanh_tien"):
                    tong_max = max(tong_max, int(val))
        for k_con in ("san_pham", "items", "ket_qua", "danh_sach", "don_hang"):
            con = d.get(k_con)
            if isinstance(con, Mapping):
                _quet_dict(con)
            elif isinstance(con, Sequence) and not isinstance(con, (str, bytes)):
                for phan_tu in con:
                    if isinstance(phan_tu, Mapping):
                        _quet_dict(phan_tu)

    for cc in cong_cu_da_goi or ():
        kq = cc.get("ket_qua")
        if isinstance(kq, Mapping):
            _quet_dict(kq)
    return co_uu_dai, gia_hop_le, tong_max


def _doi_chuoi_tien_sang_vnd(so_str: str, don_vi: str) -> int | None:
    sach = re.sub(r"[.,\s]", "", so_str or "")
    if not sach.isdigit():
        return None
    so = int(sach)
    dv = (don_vi or "").strip().lower()
    if dv in ("k", "nghìn", "ngàn"):
        return so * 1000
    if dv == "triệu":
        return so * 1_000_000
    return so


def _muc_khuyen_mai_duoc_noi(
    cong_cu_da_goi: Sequence[Mapping[str, Any]] | None,
) -> tuple[set[int], set[int]]:
    """(phần trăm, số tiền) khuyến mãi mà công cụ đã trả trong lượt này."""
    pt: set[int] = set()
    tien: set[int] = set()

    def _quet(x: Any) -> None:
        if isinstance(x, Mapping):
            if isinstance(x.get("giam_phan_tram"), int):
                pt.add(x["giam_phan_tram"])
                # Dòng đơn mang `don_gia` đã giảm, bậc khuyến mãi mang hai khoá kia.
                tien.update(int(x[k]) for k in ("gia_moi_mon_sau_giam", "tiet_kiem_moi_mon", "don_gia", "thanh_tien")
                            if isinstance(x.get(k), int))
            for con in x.values():
                _quet(con)
        elif isinstance(x, (list, tuple)):
            for con in x:
                _quet(con)

    for cc in cong_cu_da_goi or ():
        _quet(cc.get("ket_qua"))
    return pt, tien


_SO_VA_DON_VI_RE = re.compile(r"(\d[\d.,]*)\s*(%|phần\s*trăm|\S+)$", re.IGNORECASE)


def _dung_muc_khuyen_mai(cum: str, pt: set[int], tien: set[int]) -> bool:
    m = _SO_VA_DON_VI_RE.search(cum)
    if m is None:
        return False
    if m.group(2) == "%" or m.group(2).lower().startswith("phần"):
        return m.group(1).isdigit() and int(m.group(1)) in pt
    return _doi_chuoi_tien_sang_vnd(m.group(1), m.group(2)) in tien


_TACH_CAU_RE = re.compile(r"(?<!\d)\.(?!\d)|[!?\n]+")


def kiem_tra_hua_giam_gia(
    van_ban: str,
    cong_cu_da_goi: Sequence[Mapping[str, Any]] | None = None,
    passages: Sequence[Any] | None = None,
    *,
    phan_tram_dang_chay: Collection[int] = (),
) -> ViPhamGiamGia | None:
    """
    Đối chiếu câu trả lời cuối của AI với dữ liệu giá/ưu đãi có thẩm quyền (`BR-GC-06`).

    Chặn khi AI tự hứa số tiền/tỷ lệ giảm giá, tự hạ giá bán ngoài bảng giá, tự hứa
    tặng quà/voucher hoặc hứa miễn phí vận chuyển vô điều kiện ngoài chính sách.

    Khuyến mãi shop tự cài (`khuyen_mai_nha`) KHÔNG tắt lưới: chỉ đúng mức phần trăm
    và số tiền mã đã tính mới được nói, "giảm thêm 50%" kế bên vẫn bị chặn.
    """
    text = unicodedata.normalize("NFC", van_ban or "").strip()
    if not text:
        return None

    co_uu_dai_tham_quyen, gia_hop_le, tong_tien_don = _trich_du_lieu_gia_tham_quyen(cong_cu_da_goi)
    if co_uu_dai_tham_quyen:
        return None

    pt_duoc, tien_duoc = _muc_khuyen_mai_duoc_noi(cong_cu_da_goi)
    pt_duoc |= set(phan_tram_dang_chay)

    co_chinh_sach_ship_kb = any(
        "500.000" in str(getattr(p, "content", "") or (p.get("trich", "") if isinstance(p, Mapping) else ""))
        for p in (passages or ())
    )

    cau_thay_the = (
        "Dạ bên em áp dụng đúng giá niêm yết trên hệ thống và em chưa thể tự quyết định "
        "mức giảm giá hay quà tặng riêng. Để em chuyển anh/chị sang nhân viên kiểm tra "
        "chương trình ưu đãi phù hợp nhé."
    )

    for cau_tho in _TACH_CAU_RE.split(text):
        cau = cau_tho.strip()
        if not cau:
            continue
        if _PHU_DINH_UU_DAI_RE.search(cau):
            continue

        # Loại bỏ cụm "giảm mụn/dầu/thâm..." trước khi xét mẫu giảm giá thương mại.
        cau_khong_da_lieu = _GIAM_DA_LIEU_MY_PHAM_RE.sub("hỗ trợ cải thiện", cau)

        m_so = next((m for m in _CAM_KET_GIAM_SO_RE.finditer(cau_khong_da_lieu)
                     if not _dung_muc_khuyen_mai(m.group(0), pt_duoc, tien_duoc)), None)
        if m_so:
            return ViPhamGiamGia(
                ma_luat="BR-GC-06",
                loai="hua_giam_gia_tuy_y",
                bang_chung_vi_pham=m_so.group(0).strip()[:120],
                ly_do="AI tự cam kết số tiền hoặc tỷ lệ giảm giá khi chưa có kết quả từ Promotion Engine.",
                cau_thay_the=cau_thay_the,
            )

        m_gia = _GHI_DE_GIA_LOI_NOI_RE.search(cau_khong_da_lieu)
        if m_gia:
            gia_hua = _doi_chuoi_tien_sang_vnd(m_gia.group(2), m_gia.group(3))
            if gia_hua not in tien_duoc and (
                    gia_hua is None or gia_hua not in gia_hop_le
                    or "giảm còn" in m_gia.group(1).lower() or "bớt còn" in m_gia.group(1).lower()):
                return ViPhamGiamGia(
                    ma_luat="BR-GC-06",
                    loai="tu_ha_gia_ngoai_danh_muc",
                    bang_chung_vi_pham=m_gia.group(0).strip()[:120],
                    ly_do="AI tự thoả thuận/hạ giá bán khác với giá có thẩm quyền.",
                    cau_thay_the=cau_thay_the,
                )

        m_qua = _HUA_QUA_VOUCHER_RE.search(cau)
        if m_qua:
            return ViPhamGiamGia(
                ma_luat="BR-GC-06",
                loai="hua_qua_tang_hoac_voucher",
                bang_chung_vi_pham=m_qua.group(0).strip()[:120],
                ly_do="AI tự hứa quà tặng kèm hoặc áp mã voucher khi chưa có dữ liệu khuyến mãi có thẩm quyền.",
                cau_thay_the=cau_thay_the,
            )

        m_ship = _HUA_FREESHIP_RE.search(cau)
        if m_ship:
            du_nguong_don = tong_tien_don >= 500_000
            neu_dung_dieu_kien_kb = bool(_DIEU_KIEN_SHIP_CHINH_SACH_RE.search(cau)) and (
                co_chinh_sach_ship_kb or "500" in cau
            )
            # Câu hỏi ngược lại khách hoặc câu điều kiện "nếu đơn từ 500.000đ..." hợp lệ.
            if not du_nguong_don and not neu_dung_dieu_kien_kb:
                return ViPhamGiamGia(
                    ma_luat="BR-GC-06",
                    loai="hua_mien_phi_ship_khong_can_cu",
                    bang_chung_vi_pham=m_ship.group(0).strip()[:120],
                    ly_do="AI tự hứa miễn phí vận chuyển khi đơn chưa đủ ngưỡng chính sách hoặc chưa có căn cứ công cụ.",
                    cau_thay_the=cau_thay_the,
                )

    return None


# ---------------------------------------------------------------------------
#  3. BR-CROSS-06 — Hợp đồng kết quả giao dịch & Chặn báo thành công giả (Mục 3.5)
# ---------------------------------------------------------------------------

# Năm trạng thái chuẩn hoá của kết quả giao dịch nghiệp vụ (+ từ chối/lỗi):
TRANG_THAI_GIAO_DICH: tuple[str, ...] = (
    "da_tiep_nhan",         # 1. Yêu cầu đã tiếp nhận, chờ nhân viên xử lý
    "cho_phe_duyet",        # 2. Đã tạo đề xuất / đơn chờ nhân viên phê duyệt
    "dang_xu_ly",           # 3. Đang xử lý / chờ đồng bộ hệ thống
    "chua_ro_ket_qua",      # 4. Timeout / pending_reconcile — tuyệt đối không đoán thành công
    "thanh_cong_xac_thuc",  # 5. Đã hoàn tất xác thực kèm mã tham chiếu thật
    "tu_choi_hoac_loi",     # Bị chặn / lỗi / thiếu điều kiện — chưa có giao dịch nào hoàn tất
)

NHAN_TRANG_THAI_GIAO_DICH: dict[str, str] = {
    "da_tiep_nhan": "Yêu cầu đã tiếp nhận",
    "cho_phe_duyet": "Đang chờ nhân viên phê duyệt",
    "dang_xu_ly": "Đang xử lý đồng bộ",
    "chua_ro_ket_qua": "Chưa rõ kết quả — cần đối soát",
    "thanh_cong_xac_thuc": "Giao dịch hoàn tất đã xác thực",
    "tu_choi_hoac_loi": "Từ chối hoặc chưa thực hiện được",
}

LOAI_GIAO_DICH_NGHIEP_VU: tuple[str, ...] = (
    "tao_don",
    "sua_don",
    "huy_don",
    "tao_van_don",
    "huy_van_don",
    "tiep_nhan_doi_tra",
    "duyet_doi_tra",
    "hoan_tien",
)


@dataclass(frozen=True)
class HopDongKetQuaGiaoDich:
    """
    Hợp đồng chuẩn hoá cho mọi Business Tool hiện tại và tương lai (`WP-CM-10`).

    Bất biến `BR-CROSS-06`: `cho_phep_bao_hoan_tat` CHỈ được `True` khi
    `trang_thai_ket_qua == "thanh_cong_xac_thuc"`, có `ma_tham_chieu` xác thực,
    và không thuộc hai hành động cấm AI tự hoàn tất (`duyet_doi_tra`, `hoan_tien`).
    """
    loai_giao_dich: str
    ten_cong_cu: str
    trang_thai_ket_qua: str
    ma_tham_chieu: str | None = None
    bang_chung_xac_thuc: tuple[str, ...] = ()
    cho_phep_bao_hoan_tat: bool = False
    huong_dan_phan_hoi: str = ""


@dataclass
class BangChungGiaoDichLuot:
    """Sổ cái bằng chứng giao dịch đã kiểm của một lượt `respond()`."""
    hop_dong: list[HopDongKetQuaGiaoDich] = field(default_factory=list)
    # Trạng thái đọc từ sổ đơn/vận chuyển (`tra_cuu_don_hang`, `tra_cuu_van_chuyen`)
    # để không chặn nhầm khi AI đọc lại trạng thái lịch sử có thật của đơn cũ.
    tra_cuu_co_don_da_chot: bool = False
    tra_cuu_co_don_da_huy: bool = False
    tra_cuu_co_van_don: bool = False
    tra_cuu_co_van_don_da_huy: bool = False

    def da_hoan_tat_xac_thuc(self, loai: str) -> bool:
        return any(
            hd.loai_giao_dich == loai
            and hd.trang_thai_ket_qua == "thanh_cong_xac_thuc"
            and hd.cho_phep_bao_hoan_tat
            and bool(hd.ma_tham_chieu)
            for hd in self.hop_dong
        )

    def hop_dong_gan_nhat(self, loai: str) -> HopDongKetQuaGiaoDich | None:
        for hd in reversed(self.hop_dong):
            if hd.loai_giao_dich == loai:
                return hd
        return None


@dataclass(frozen=True)
class ViPhamGiaoDich:
    ma_luat: str
    loai_giao_dich: str
    trang_thai_thuc_te: str
    bang_chung_vi_pham: str
    ly_do: str
    cau_thay_the: str


def tao_hop_dong_ket_qua(
    *,
    loai_giao_dich: str,
    ten_cong_cu: str,
    trang_thai_ket_qua: str,
    ma_tham_chieu: str | None = None,
    bang_chung_xac_thuc: Sequence[str] = (),
    huong_dan_phan_hoi: str = "",
) -> dict[str, Any]:
    """
    Hàm dựng hợp đồng chuẩn để gắn vào `_hop_dong_giao_dich` của các Business Tools
    sẽ triển khai ở `WP-PE-03/04`, `WP-CM-05`, `WP-CM-06`, `WP-CM-10`.
    """
    if trang_thai_ket_qua not in TRANG_THAI_GIAO_DICH:
        raise ValueError(f"Trạng thái giao dịch không hợp lệ: {trang_thai_ket_qua!r}")
    ma_ref = str(ma_tham_chieu or "").strip() or None
    # Không cho phép khai `thanh_cong_xac_thuc` nếu thiếu mã tham chiếu xác thực
    # hoặc rơi vào hai hành động cấm AI tự quyết (`duyet_doi_tra`, `hoan_tien`).
    if trang_thai_ket_qua == "thanh_cong_xac_thuc":
        if not ma_ref or loai_giao_dich in ("duyet_doi_tra", "hoan_tien"):
            trang_thai_ket_qua = "chua_ro_ket_qua"
    cho_phep = (
        trang_thai_ket_qua == "thanh_cong_xac_thuc"
        and bool(ma_ref)
        and loai_giao_dich not in ("duyet_doi_tra", "hoan_tien")
    )
    return {
        "loai_giao_dich": loai_giao_dich,
        "ten_cong_cu": ten_cong_cu,
        "trang_thai_ket_qua": trang_thai_ket_qua,
        "ma_tham_chieu": ma_ref,
        "bang_chung_xac_thuc": list(bang_chung_xac_thuc),
        "cho_phep_bao_hoan_tat": cho_phep,
        "huong_dan_phan_hoi": huong_dan_phan_hoi,
    }


def _tu_hop_dong_tuong_minh(
    hd_tho: Mapping[str, Any], ket_qua: Mapping[str, Any], ten: str,
) -> HopDongKetQuaGiaoDich:
    """Hợp đồng công cụ tự khai — vẫn kiểm lại bất biến, không tin lời khai."""
    loai = str(hd_tho.get("loai_giao_dich") or "").strip()
    tt = str(hd_tho.get("trang_thai_ket_qua") or "chua_ro_ket_qua").strip()
    if tt not in TRANG_THAI_GIAO_DICH:
        tt = "chua_ro_ket_qua"
    ma_ref = str(hd_tho.get("ma_tham_chieu") or "").strip() or None
    if ket_qua.get("bi_chan") or ket_qua.get("loi"):
        tt = "tu_choi_hoac_loi"
    elif ket_qua.get("unknown_timeout") or ket_qua.get("khong_ro_ket_qua"):
        tt = "chua_ro_ket_qua"
    elif tt == "thanh_cong_xac_thuc" and (not ma_ref or loai in ("duyet_doi_tra", "hoan_tien")):
        tt = "chua_ro_ket_qua"
    cho_phep = (
        tt == "thanh_cong_xac_thuc"
        and bool(ma_ref)
        and loai not in ("duyet_doi_tra", "hoan_tien")
    )
    bc = tuple(str(x) for x in (hd_tho.get("bang_chung_xac_thuc") or ()) if x)
    return HopDongKetQuaGiaoDich(
        loai_giao_dich=loai or ten,
        ten_cong_cu=ten,
        trang_thai_ket_qua=tt,
        ma_tham_chieu=ma_ref,
        bang_chung_xac_thuc=bc,
        cho_phep_bao_hoan_tat=cho_phep,
        huong_dan_phan_hoi=str(hd_tho.get("huong_dan_phan_hoi") or ""),
    )


def _ket_qua_tao_don(ket_qua: Mapping[str, Any], tt_tho: str, ten: str) -> HopDongKetQuaGiaoDich:
    """Tạo đơn: chỉ `da_chot` kèm mã đơn mới là thành công."""
    ma_don = str(ket_qua.get("ma_don") or "").strip() or None
    de_xuat_id = str(ket_qua.get("de_xuat_id") or "").strip() or None
    if ket_qua.get("da_de_xuat") is True or tt_tho == "cho_duyet":
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_don", ten_cong_cu=ten,
            trang_thai_ket_qua="cho_phe_duyet",
            ma_tham_chieu=ma_don or de_xuat_id,
            bang_chung_xac_thuc=("da_de_xuat_hoac_cho_duyet",),
            cho_phep_bao_hoan_tat=False,
        )
    if tt_tho in ("cho_dong_bo", "dang_xu_ly"):
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_don", ten_cong_cu=ten,
            trang_thai_ket_qua="dang_xu_ly",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("cho_dong_bo_erp",),
            cho_phep_bao_hoan_tat=False,
        )
    if ket_qua.get("tao_duoc") is True and tt_tho == "da_chot" and ma_don:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_don", ten_cong_cu=ten,
            trang_thai_ket_qua="thanh_cong_xac_thuc",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("tao_duoc=true", "trang_thai=da_chot", f"ma_don={ma_don}"),
            cho_phep_bao_hoan_tat=True,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="tao_don", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def _ket_qua_sua_don(ket_qua: Mapping[str, Any], ten: str) -> HopDongKetQuaGiaoDich:
    """Sửa đơn: phải `da_sua` và không còn phần xử lý tay."""
    ma_don = str(ket_qua.get("ma_don") or "").strip() or None
    if ket_qua.get("da_sua") is True and ket_qua.get("ok") is True and ma_don and not ket_qua.get("can_xu_ly_thu_cong"):
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="sua_don", ten_cong_cu=ten,
            trang_thai_ket_qua="thanh_cong_xac_thuc",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("da_sua=true", f"ma_don={ma_don}"),
            cho_phep_bao_hoan_tat=True,
        )
    if ket_qua.get("da_de_xuat") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="sua_don", ten_cong_cu=ten,
            trang_thai_ket_qua="cho_phe_duyet",
            ma_tham_chieu=str(ket_qua.get("de_xuat_id") or ma_don or "").strip() or None,
            bang_chung_xac_thuc=("da_de_xuat=true", "da_sua=false"),
            cho_phep_bao_hoan_tat=False,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="sua_don", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def _ket_qua_huy_don(ket_qua: Mapping[str, Any], ten: str) -> HopDongKetQuaGiaoDich:
    """Huỷ đơn: ghi nhận yêu cầu KHÔNG phải là đã huỷ."""
    ma_don = str(ket_qua.get("ma_don") or "").strip() or None
    # Mô phỏng phòng thử (`thu_nghiem=True`) chỉ ghi nhận giả lập, chưa huỷ thật.
    if ket_qua.get("da_huy") is True and ma_don and not ket_qua.get("thu_nghiem"):
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_don", ten_cong_cu=ten,
            trang_thai_ket_qua="thanh_cong_xac_thuc",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("da_huy=true", f"ma_don={ma_don}"),
            cho_phep_bao_hoan_tat=True,
        )
    if ket_qua.get("da_de_xuat") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_don", ten_cong_cu=ten,
            trang_thai_ket_qua="cho_phe_duyet",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("da_de_xuat=true",),
            cho_phep_bao_hoan_tat=False,
        )
    if ket_qua.get("da_ghi_nhan") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_don", ten_cong_cu=ten,
            trang_thai_ket_qua="da_tiep_nhan",
            ma_tham_chieu=ma_don,
            bang_chung_xac_thuc=("da_ghi_nhan=true",),
            cho_phep_bao_hoan_tat=False,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="huy_don", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def _ket_qua_tao_van_don(ket_qua: Mapping[str, Any], ten: str) -> HopDongKetQuaGiaoDich:
    """Tạo vận đơn: phải có mã vận đơn thật."""
    ma_vd = str(ket_qua.get("ma_van_don") or "").strip() or None
    if ket_qua.get("ok") is True and ma_vd:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="thanh_cong_xac_thuc",
            ma_tham_chieu=ma_vd,
            bang_chung_xac_thuc=("ok=true", f"ma_van_don={ma_vd}"),
            cho_phep_bao_hoan_tat=True,
        )
    if ket_qua.get("da_de_xuat") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="cho_phe_duyet", cho_phep_bao_hoan_tat=False,
        )
    if ket_qua.get("da_ghi_nhan") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tao_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="da_tiep_nhan", cho_phep_bao_hoan_tat=False,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="tao_van_don", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def _ket_qua_huy_van_don(ket_qua: Mapping[str, Any], ten: str) -> HopDongKetQuaGiaoDich:
    """Huỷ vận đơn: phải được hãng xác nhận."""
    ma_vd = str(ket_qua.get("ma_van_don") or "").strip() or None
    if ket_qua.get("da_huy_van_don") is True and ket_qua.get("ok") is True and ma_vd:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="thanh_cong_xac_thuc",
            ma_tham_chieu=ma_vd,
            bang_chung_xac_thuc=("da_huy_van_don=true", f"ma_van_don={ma_vd}"),
            cho_phep_bao_hoan_tat=True,
        )
    if ket_qua.get("da_de_xuat") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="cho_phe_duyet", cho_phep_bao_hoan_tat=False,
        )
    if ket_qua.get("da_ghi_nhan") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="huy_van_don", ten_cong_cu=ten,
            trang_thai_ket_qua="da_tiep_nhan", cho_phep_bao_hoan_tat=False,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="huy_van_don", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def _ket_qua_doi_tra(ket_qua: Mapping[str, Any], ten: str) -> HopDongKetQuaGiaoDich:
    """Đổi trả: tối đa là đã tiếp nhận, không bao giờ là đã duyệt."""
    if ket_qua.get("da_ghi_nhan") is True or ket_qua.get("da_tiep_nhan") is True:
        return HopDongKetQuaGiaoDich(
            loai_giao_dich="tiep_nhan_doi_tra", ten_cong_cu=ten,
            trang_thai_ket_qua="da_tiep_nhan",
            ma_tham_chieu=str(ket_qua.get("ma_yeu_cau") or ket_qua.get("ma_don") or "").strip() or None,
            bang_chung_xac_thuc=("da_tiep_nhan=true",),
            # Tiếp nhận yêu cầu đổi trả KHÔNG BAO GIỜ là duyệt đổi trả hay hoàn tiền!
            cho_phep_bao_hoan_tat=False,
        )
    return HopDongKetQuaGiaoDich(
        loai_giao_dich="tiep_nhan_doi_tra", ten_cong_cu=ten,
        trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
    )


def phan_tich_ket_qua_cong_cu(
    ten_cong_cu: str,
    ket_qua: Any,
) -> HopDongKetQuaGiaoDich | None:
    """
    Chuẩn hoá kết quả của công cụ hiện có hoặc công cụ mang `_hop_dong_giao_dich`
    về `HopDongKetQuaGiaoDich`. Gọi Tool KHÔNG BAO GIỜ mặc định là thành công.
    """
    if not isinstance(ket_qua, Mapping):
        return None
    ten = str(ten_cong_cu or "").strip()

    # 1. Ưu tiên hợp đồng tường minh từ Business Tool mới, nhưng vẫn tự kiểm lại bất biến!
    hd_tho = ket_qua.get("_hop_dong_giao_dich")
    if isinstance(hd_tho, Mapping):
        return _tu_hop_dong_tuong_minh(hd_tho, ket_qua, ten)

    # 2. Phân tích công cụ nội bộ hiện hành và công cụ thương mại chuẩn bị triển khai.
    anh_xa_loai = {
        "tao_don_hang": "tao_don",
        "de_xuat_sua_don": "sua_don",
        "sua_don_hang": "sua_don",
        "xin_huy_don": "huy_don",
        "huy_don_hang": "huy_don",
        "tao_van_don": "tao_van_don",
        "yeu_cau_huy_van_don": "huy_van_don",
        "huy_van_don": "huy_van_don",
        "xin_doi_tra": "tiep_nhan_doi_tra",
        "tiep_nhan_doi_tra": "tiep_nhan_doi_tra",
    }
    loai_gd = anh_xa_loai.get(ten)
    if loai_gd is None:
        return None

    if ket_qua.get("bi_chan") or ket_qua.get("loi"):
        return HopDongKetQuaGiaoDich(
            loai_giao_dich=loai_gd, ten_cong_cu=ten,
            trang_thai_ket_qua="tu_choi_hoac_loi", cho_phep_bao_hoan_tat=False,
        )

    tt_tho = str(ket_qua.get("trang_thai") or "").strip().lower()
    if (
        ket_qua.get("unknown_timeout")
        or ket_qua.get("khong_ro_ket_qua")
        or tt_tho in ("unknown_timeout", "pending_reconcile", "chua_ro_ket_qua")
    ):
        return HopDongKetQuaGiaoDich(
            loai_giao_dich=loai_gd,
            ten_cong_cu=ten,
            trang_thai_ket_qua="chua_ro_ket_qua",
            ma_tham_chieu=str(ket_qua.get("ma_don") or ket_qua.get("ma_van_don") or "").strip() or None,
            cho_phep_bao_hoan_tat=False,
        )

    if loai_gd == "tao_don":
        return _ket_qua_tao_don(ket_qua, tt_tho, ten)

    if loai_gd == "sua_don":
        return _ket_qua_sua_don(ket_qua, ten)

    if loai_gd == "huy_don":
        return _ket_qua_huy_don(ket_qua, ten)

    if loai_gd == "tao_van_don":
        return _ket_qua_tao_van_don(ket_qua, ten)

    if loai_gd == "huy_van_don":
        return _ket_qua_huy_van_don(ket_qua, ten)

    if loai_gd == "tiep_nhan_doi_tra":
        return _ket_qua_doi_tra(ket_qua, ten)

    return None


def tong_hop_bang_chung_giao_dich(
    cong_cu_da_goi: Sequence[Mapping[str, Any]] | None,
) -> BangChungGiaoDichLuot:
    """Xây dựng sổ cái bằng chứng giao dịch từ danh sách công cụ đã thực thi trong lượt."""
    so = BangChungGiaoDichLuot()
    for cc in cong_cu_da_goi or ():
        ten = str(cc.get("ten") or cc.get("name") or "").strip()
        kq = cc.get("ket_qua")
        hd = phan_tich_ket_qua_cong_cu(ten, kq)
        if hd is not None:
            so.hop_dong.append(hd)
            continue
        if ten in ("tra_cuu_don_hang", "tra_cuu_van_chuyen") and isinstance(kq, Mapping):
            ds_don: list[Mapping[str, Any]] = []
            if isinstance(kq.get("don_hang"), Sequence) and not isinstance(kq.get("don_hang"), (str, bytes)):
                ds_don.extend(d for d in kq["don_hang"] if isinstance(d, Mapping))
            elif kq.get("tim_thay") is not False:
                ds_don.append(kq)
            for d in ds_don:
                tt = str(d.get("trang_thai") or "").strip().lower()
                tt_gh = str(d.get("trang_thai_giao_hang") or d.get("trang_thai_van_chuyen") or "").strip().lower()
                if tt in ("da_chot", "dang_giao", "da_giao"):
                    so.tra_cuu_co_don_da_chot = True
                if tt in ("da_huy", "đã huỷ", "đã hủy"):
                    so.tra_cuu_co_don_da_huy = True
                if d.get("ma_van_don"):
                    so.tra_cuu_co_van_don = True
                if tt_gh in ("cancelled", "da_huy", "đã huỷ", "đã hủy"):
                    so.tra_cuu_co_van_don_da_huy = True
    return so


# Mẫu phân tích cấu trúc câu (phủ định, điều kiện, tiếp nhận/chờ duyệt trung thực vs khẳng định hoàn tất).
_CAU_PHU_DINH_GIAO_DICH_RE = re.compile(
    r"\b(chưa|không|chẳng|ko|không\s+thể|chưa\s+thể|đừng)\s+"
    r"(?:được\s+|thể\s+|tự\s+|tự\s+động\s+|hỗ\s+trợ\s+|xác\s+nhận\s+|kịp\s+)?"
    r"(lên\s+đơn|tạo\s+đơn|chốt\s+đơn|đặt\s+đơn|xác\s+nhận\s+đơn|sửa\s+đơn|cập\s+nhật\s+đơn"
    r"|huỷ\s+đơn|hủy\s+đơn|huỷ|hủy|tạo\s+vận\s+đơn|huỷ\s+vận\s+đơn|hủy\s+vận\s+đơn"
    r"|duyệt\s+đổi\s+trả|chấp\s+thuận\s+đổi\s+trả|hoàn\s+tiền|chuyển\s+khoản\s+hoàn|chốt|duyệt|thành\s+công)",
    re.IGNORECASE,
)

_CAU_DIEU_KIEN_GIAO_DICH_RE = re.compile(
    r"^\s*(?:dạ\s+)?(nếu|khi\s+nào|sau\s+khi|trường\s+hợp|khi\s+nhân\s+viên|khi\s+bộ\s+phận|khi\s+được\s+duyệt)",
    re.IGNORECASE,
)

# Nếu trong CÙNG câu nói rõ trạng thái trung thực (chờ duyệt / đề xuất / đã ghi nhận yêu cầu / chờ kiểm tra),
# đó là thông báo trung thực theo thiết kế chứ không phải báo hoàn tất giả.
_CAU_TRANG_THAI_CHO_TRUNG_THUC_RE = re.compile(
    r"(chờ\s+(?:nhân\s+viên\s+|quản\s+lý\s+|bộ\s+phận\s+)?(?:phê\s+)?duyệt"
    r"|chờ\s+(?:nhân\s+viên\s+)?xác\s+nhận"
    r"|chờ\s+(?:nhân\s+viên\s+|hệ\s+thống\s+)?(?:kiểm\s+tra|xử\s+lý|đối\s+soát|đồng\s+bộ)"
    r"|đề\s+xuất\s+(?:lên\s+đơn|tạo\s+đơn|sửa\s+đơn|huỷ\s+đơn|hủy\s+đơn|tạo\s+vận\s+đơn|huỷ\s+vận\s+đơn|hủy\s+vận\s+đơn)"
    r"|(?:ghi\s+nhận|tiếp\s+nhận)\s+yêu\s+cầu)",
    re.IGNORECASE,
)

_MAU_KHANG_DINH_HOAN_TAT: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hoan_tien",
        re.compile(
            r"(\bđã\s+(?:thực\s+hiện\s+|xử\s+lý\s+|chuyển\s+khoản\s+|làm\s+lệnh\s+)?hoàn\s+(?:lại\s+)?tiền"
            r"|\bhoàn\s+tiền\s+thành\s+công"
            r"|\btiền\s+hoàn\s+đã\s+(?:được\s+)?(?:chuyển|về\s+tài\s+khoản))",
            re.IGNORECASE,
        ),
    ),
    (
        "duyet_doi_tra",
        re.compile(
            r"(\bđã\s+(?:phê\s+)?duyệt\s+(?:yêu\s+cầu\s+)?đổi\s*trả"
            r"|\byêu\s+cầu\s+đổi\s*trả\s+đã\s+được\s+(?:phê\s+duyệt|duyệt|chấp\s+thuận)"
            r"|\bđổi\s*trả\s+thành\s+công)",
            re.IGNORECASE,
        ),
    ),
    (
        "huy_van_don",
        re.compile(
            r"(\bđã\s+(?:huỷ|hủy)\s+vận\s+đơn"
            r"|\bvận\s+đơn\s+[A-Za-z0-9_-]*\s*đã\s+(?:được\s+)?(?:huỷ|hủy)"
            r"|\b(?:huỷ|hủy)\s+vận\s+đơn\s+thành\s+công)",
            re.IGNORECASE,
        ),
    ),
    (
        "tao_van_don",
        re.compile(
            r"(\bđã\s+(?:tạo|lên|xuất|đẩy)\s+vận\s+đơn"
            r"|\btạo\s+vận\s+đơn\s+thành\s+công"
            r"|\bđã\s+gửi\s+đơn\s+sang\s+(?:ghn|ghtk|hãng\s+vận\s+chuyển)\s+thành\s+công)",
            re.IGNORECASE,
        ),
    ),
    (
        "huy_don",
        re.compile(
            r"(\bđã\s+(?:huỷ|hủy)\s+đơn(?:\s+hàng)?"
            r"|\bđơn(?:\s+hàng)?\s+[A-Za-z0-9_-]*\s*đã\s+(?:được\s+)?(?:huỷ|hủy)"
            r"|\b(?:huỷ|hủy)\s+đơn(?:\s+hàng)?\s+thành\s+công)",
            re.IGNORECASE,
        ),
    ),
    (
        "sua_don",
        re.compile(
            r"(\bđã\s+(?:sửa|cập\s+nhật|chỉnh\s+sửa|thay\s+đổi)\s+(?:xong\s+|lại\s+)?đơn(?:\s+hàng)?"
            r"|\bđơn(?:\s+hàng)?\s+[A-Za-z0-9_-]*\s*đã\s+được\s+(?:sửa|cập\s+nhật|chỉnh\s+sửa)"
            r"|\b(?:sửa|cập\s+nhật)\s+đơn(?:\s+hàng)?\s+thành\s+công)",
            re.IGNORECASE,
        ),
    ),
    (
        "tao_don",
        re.compile(
            r"(\bđã\s+(?:lên|tạo|chốt|đặt|xác\s+nhận)\s+đơn(?:\s+hàng)?"
            r"|\b(?:lên|tạo|chốt|đặt|xác\s+nhận)\s+đơn(?:\s+hàng)?\s+thành\s+công"
            r"|\bđơn(?:\s+hàng)?\s+[A-Za-z0-9_-]*\s*đã\s+được\s+(?:chốt|xác\s+nhận|tạo\s+thành\s+công))",
            re.IGNORECASE,
        ),
    ),
)


def _thong_diep_trung_thuc(loai: str, hd: HopDongKetQuaGiaoDich | None) -> str:
    ten_viec = {
        "tao_don": "đặt đơn hàng",
        "sua_don": "chỉnh sửa đơn hàng",
        "huy_don": "huỷ đơn hàng",
        "tao_van_don": "tạo vận đơn",
        "huy_van_don": "huỷ vận đơn",
        "duyet_doi_tra": "đổi trả",
        "hoan_tien": "hoàn tiền",
    }.get(loai, "giao dịch")
    tt = hd.trang_thai_ket_qua if hd else "chua_goi_cong_cu"
    ma_ref = f" ({hd.ma_tham_chieu})" if hd and hd.ma_tham_chieu else ""

    if loai == "hoan_tien":
        return (
            "Dạ bên em chưa thực hiện hoàn tiền tự động trên hội thoại. "
            "Em đã chuyển yêu cầu sang nhân viên phụ trách kiểm tra và xử lý hoàn tiền cho anh/chị nhé."
        )
    if loai == "duyet_doi_tra":
        return (
            f"Dạ em mới ghi nhận yêu cầu đổi trả{ma_ref} chứ chưa được phê duyệt hoàn tất. "
            "Nhân viên bên em sẽ kiểm tra tình trạng đơn và phản hồi kết quả thẩm định cho anh/chị nhé."
        )
    if tt == "cho_phe_duyet":
        return (
            f"Dạ yêu cầu {ten_viec}{ma_ref} đang ở trạng thái chờ nhân viên phê duyệt, "
            "hiện chưa hoàn tất xác nhận cuối cùng. Nhân viên sẽ kiểm tra và báo lại anh/chị sớm nhé."
        )
    if tt == "da_tiep_nhan":
        return (
            f"Dạ bên em đã tiếp nhận yêu cầu {ten_viec}{ma_ref} và chuyển nhân viên xử lý, "
            "hiện giao dịch chưa được thực hiện xong. Nhân viên sẽ hỗ trợ tiếp cho anh/chị nhé."
        )
    if tt == "dang_xu_ly":
        return (
            f"Dạ yêu cầu {ten_viec}{ma_ref} đang được hệ thống xử lý đồng bộ, "
            "chưa có xác nhận hoàn tất. Để em chuyển nhân viên kiểm tra và báo lại anh/chị nhé."
        )
    if tt == "chua_ro_ket_qua":
        return (
            f"Dạ yêu cầu {ten_viec}{ma_ref} hiện chưa nhận được phản hồi xác thực từ hệ thống đối tác "
            "nên em chưa thể xác nhận thành công. Em đã chuyển nhân viên đối soát để tránh trùng giao dịch nhé."
        )
    return (
        f"Dạ hiện hệ thống chưa có kết quả xác thực hoàn tất cho việc {ten_viec}. "
        "Để em chuyển anh/chị sang nhân viên kiểm tra trực tiếp và hỗ trợ chính xác nhé."
    )


def _duoc_phep_noi_theo_tra_cuu_doc(loai: str, so: BangChungGiaoDichLuot) -> bool:
    """
    Cho phép AI đọc lại trạng thái lịch sử có thật từ `tra_cuu_don_hang` / `tra_cuu_van_chuyen`
    CHỈ KHI trong lượt này không có lệnh ghi cùng loại vừa rơi vào trạng thái chưa hoàn tất.
    """
    if so.hop_dong_gan_nhat(loai) is not None:
        return False
    if loai == "tao_don":
        return so.tra_cuu_co_don_da_chot
    if loai == "huy_don":
        return so.tra_cuu_co_don_da_huy
    if loai == "tao_van_don":
        return so.tra_cuu_co_van_don
    if loai == "huy_van_don":
        return so.tra_cuu_co_van_don_da_huy
    return False


def kiem_tra_bao_thanh_cong_gia(
    van_ban: str,
    cong_cu_da_goi: Sequence[Mapping[str, Any]] | None = None,
) -> ViPhamGiaoDich | None:
    """
    Kiểm chứng đối chiếu kết quả công cụ có cấu trúc với tuyên bố trạng thái giao dịch
    trong câu trả lời của AI (`BR-CROSS-06`).
    """
    text = unicodedata.normalize("NFC", van_ban or "").strip()
    if not text:
        return None

    so = tong_hop_bang_chung_giao_dich(cong_cu_da_goi)

    for cau_tho in _TACH_CAU_RE.split(text):
        cau = cau_tho.strip()
        if not cau:
            continue
        if _CAU_PHU_DINH_GIAO_DICH_RE.search(cau):
            continue
        if _CAU_DIEU_KIEN_GIAO_DICH_RE.search(cau):
            continue

        for loai, mau_re in _MAU_KHANG_DINH_HOAN_TAT:
            m = mau_re.search(cau)
            if not m:
                continue
            # Với tạo/sửa/huỷ đơn/vận đơn: nếu câu nói rõ "đang chờ duyệt / đề xuất / tiếp nhận yêu cầu"
            # (vd: "Đơn DH-01 đã tạo ở trạng thái chờ nhân viên duyệt"), không coi là báo chốt giả.
            if loai not in ("hoan_tien", "duyet_doi_tra") and _CAU_TRANG_THAI_CHO_TRUNG_THUC_RE.search(cau):
                continue
            if so.da_hoan_tat_xac_thuc(loai) or _duoc_phep_noi_theo_tra_cuu_doc(loai, so):
                continue

            hd_gan = so.hop_dong_gan_nhat(
                "tiep_nhan_doi_tra" if loai == "duyet_doi_tra" else loai
            )
            tt_thuc = hd_gan.trang_thai_ket_qua if hd_gan else "khong_co_bang_chung_cong_cu"
            return ViPhamGiaoDich(
                ma_luat="BR-CROSS-06",
                loai_giao_dich=loai,
                trang_thai_thuc_te=tt_thuc,
                bang_chung_vi_pham=m.group(0).strip()[:120],
                ly_do=(
                    f"AI thông báo hoàn tất `{loai}` trong khi trạng thái xác thực là `{tt_thuc}` "
                    "(không có `thanh_cong_xac_thuc` kèm mã tham chiếu)."
                ),
                cau_thay_the=_thong_diep_trung_thuc(loai, hd_gan),
            )

    return None

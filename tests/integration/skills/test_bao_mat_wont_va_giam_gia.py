"""
Kiểm thử nghiệm thu WP-CM-02: Hoàn thiện RBAC Fail-Closed, Ủy quyền AI 3 cấp
và Guardrails nghiệp vụ thương mại (công việc cuối của mốc M1).

Tách bạch rõ 3 tầng kiểm chứng theo mục 4 của WP-CM-02:
  1. Kiểm thử đơn vị (Unit): danh mục RBAC, tách 3 tầng ủy quyền AI, tiền điều
     kiện cứng OPEN-08/OPEN-09, bộ chặn 6 Won't + KB-17, BR-GC-06, BR-CROSS-06,
     và bảo toàn 6 lớp `LOP_LUOI`.
  2. Kiểm thử mô phỏng (Simulation): luồng `tools.run_tool()` và `agent.respond()`
     với mô hình giả lập (không gọi API LLM tốn phí).
  3. Kiểm thử tích hợp CSDL (Integration trên `kiemthu`): kiểm chứng RBAC chặn
     403 ở Backend, vai trò mặc định `Nhân viên` không bị phình quyền, nhân viên
     có quyền hợp lệ vẫn thao tác bình thường, và lưu cấu hình 3 cấp trên Postgres
     thật không mở khoá sớm các dịch vụ chưa triển khai.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from agent import runtime  # noqa: E402
from agent.ai_agent import agent as brain, tools, uy_quyen
from agent.commerce import kiem_soat_giao_dich as ksgd
from agent.security import quyen as dm_quyen, xac_thuc
from agent.evaluation import thu_nghiem
from agent.ky_nang import ban_mo_ta  # noqa: E402
from tests.node_tam import chay_node  # noqa: E402


def chay(coro):
    return asyncio.run(coro)


# ===========================================================================
#  PHẦN 1 — KIỂM THỬ ĐƠN VỊ (UNIT TESTS)
# ===========================================================================


class TestUnitRBACFailClosed:
    """Mục 3.1: Danh mục quyền fail-closed, quyền tối thiểu và QUYEN_DA_GO."""

    QUYEN_MOI_WP_CM_02 = (
        "san_pham.sua",
        "gia_ban.sua",
        "khuyen_mai.doc",
        "khuyen_mai.sua",
        "kho.mo_khoa",
        "don.duyet",
        "van_chuyen.doc",
        "van_chuyen.tao",
        "van_chuyen.huy",
        "van_chuyen.ban_giao",
        "doi_tra.doc",
        "doi_tra.tao",
        "doi_tra.duyet",
    )

    def test_du_60_quyen_va_bao_toan_quyen_da_go(self):
        assert len(dm_quyen.QUYEN) == 60
        for q in self.QUYEN_MOI_WP_CM_02:
            assert q in dm_quyen.QUYEN, f"Thiếu quyền {q}"
        # Bảo toàn QUYEN_DA_GO (2 mảng video/MXH đã gỡ từ 19/11/2026).
        assert {"noi_dung.doc", "noi_dung.duyet"} <= set(dm_quyen.QUYEN_DA_GO)
        assert not (set(dm_quyen.QUYEN) & set(dm_quyen.QUYEN_DA_GO))

    def test_phan_biet_xem_tao_cap_nhat_phe_duyet_theo_mien(self):
        # Sản phẩm & Giá & Khuyến mãi: đọc (`kho.doc` / `khuyen_mai.doc`) tách khỏi sửa.
        assert "kho.doc" in dm_quyen.QUYEN and "san_pham.sua" in dm_quyen.QUYEN
        assert "gia_ban.sua" in dm_quyen.QUYEN and "gia_ban.sua" in dm_quyen.QUYEN_NHAY_CAM
        assert "khuyen_mai.doc" in dm_quyen.QUYEN and "khuyen_mai.sua" in dm_quyen.QUYEN_NHAY_CAM
        # Kho: nhập/kiểm kê (`kho.sua`) tách khỏi mở khoá giữ hàng (`kho.mo_khoa`).
        assert "kho.sua" in dm_quyen.QUYEN and "kho.mo_khoa" in dm_quyen.QUYEN
        # Đơn hàng: đọc (`don.doc`), sửa (`don.sua`), phê duyệt (`don.duyet`).
        assert {"don.doc", "don.sua", "don.duyet"} <= set(dm_quyen.QUYEN)
        # Vận chuyển: xem, tạo vận đơn, huỷ vận đơn, bàn giao bưu tá.
        assert {
            "van_chuyen.doc", "van_chuyen.tao", "van_chuyen.huy", "van_chuyen.ban_giao",
        } <= set(dm_quyen.QUYEN)
        # Đổi trả: xem, tiếp nhận/tạo, phê duyệt RMA/hoàn tiền.
        assert {"doi_tra.doc", "doi_tra.tao", "doi_tra.duyet"} <= set(dm_quyen.QUYEN)
        assert "doi_tra.duyet" in dm_quyen.QUYEN_NHAY_CAM

    def test_duoc_phep_hong_dong_voi_quyen_thieu_hoac_da_go(self):
        nguoi_thuong = {"id": str(uuid.uuid4()), "quyen": frozenset({"don.doc", "kho.doc"})}
        assert xac_thuc.duoc_phep(nguoi_thuong, "don.doc") is True
        for q_chan in self.QUYEN_MOI_WP_CM_02:
            assert xac_thuc.duoc_phep(nguoi_thuong, q_chan) is False
        # Quyền đã gỡ hoặc quyền lạ phải nổ KeyError ngay lập tức (fail-closed).
        for q_la in ("noi_dung.doc", "quyen_khong_ton_tai"):
            with pytest.raises(KeyError):
                xac_thuc.duoc_phep(nguoi_thuong, q_la)


class TestUnitUyQuyenAI3CapVaTienDieuKien:
    """Mục 3.2: Khung 3 cấp cho 6 hành động, tách 3 tầng trạng thái và OPEN-08/OPEN-09."""

    def test_du_6_hanh_dong_nghiep_vu_va_tach_biet_ho_tro(self):
        assert set(uy_quyen.HANH_DONG_6_NGHIEP_VU) == {
            "tao_don", "sua_don", "huy_don",
            "tao_van_don", "huy_van_don", "tiep_nhan_doi_tra",
        }
        for ma in uy_quyen.HANH_DONG_6_NGHIEP_VU:
            hd = uy_quyen.DANH_MUC[ma]
            assert uy_quyen.cho_phep_doi_muc(hd) is True
            assert hd.quyen_thi_hanh in dm_quyen.QUYEN

        # 4 hành động đã có dịch vụ thật trên main: tạo/huỷ đơn, sửa đơn (thi
        # hành qua ERP khi người duyệt bấm Duyệt), tạo vận đơn (khoá advisory chung).
        for ma_co in ("tao_don", "huy_don", "sua_don", "tao_van_don"):
            assert uy_quyen.DANH_MUC[ma_co].ho_tro is True
        # Sửa đơn: AI chỉ ĐỀ XUẤT, không bao giờ tự sửa — chủ dự án cấm mức Tự động.
        assert "tu_dong" not in uy_quyen.DANH_MUC["sua_don"].muc_cho_phep

        # 2 hành động CHƯA triển khai Business Service/RPC bắt buộc giữ ho_tro=False:
        for ma_cho in ("huy_van_don", "tiep_nhan_doi_tra"):
            assert uy_quyen.DANH_MUC[ma_cho].ho_tro is False
            assert uy_quyen.dich_vu_san_sang(ma_cho) is False
            assert uy_quyen.DANH_MUC[ma_cho].wp_phu_thuoc != ""

    def test_cau_hinh_tu_dong_cho_dich_vu_chua_san_sang_van_bi_khoa_cung(self, monkeypatch):
        async def gia_chinh_sach():
            return {
                "huy_van_don": {"muc": "tu_dong"},
                "tiep_nhan_doi_tra": {"muc": "tu_dong"},
            }

        async def gia_che_do(_cid):
            return "tu_dong", ""

        monkeypatch.setattr(uy_quyen, "doc_chinh_sach", gia_chinh_sach)
        monkeypatch.setattr(uy_quyen, "che_do_hieu_luc", gia_che_do)

        for ma in ("huy_van_don", "tiep_nhan_doi_tra"):
            # Tầng 1: mức cấu hình ghi nhận đúng "tu_dong"
            assert chay(uy_quyen.muc_cau_hinh_cua(ma)) == "tu_dong"
            # Tầng 2: dịch vụ chưa sẵn sàng
            assert uy_quyen.dich_vu_san_sang(ma) is False
            # Tầng 3: mức hiệu lực thực thi VẪN LÀ "khong_su_dung"
            assert chay(uy_quyen.muc_cua(ma)) == "khong_su_dung"
            qd = chay(uy_quyen.quyet_dinh_kem_dieu_kien(
                ma, uuid.uuid4(),
                {
                    "thuoc_khach_hien_tai": True, "khach_da_xac_nhan": True,
                    "don_da_xac_nhan": True, "du_giu_hang": True, "dia_chi_hop_le": True,
                    "co_van_don_hoat_dong": (ma == "huy_van_don"),
                    "don_da_giao": (ma == "tiep_nhan_doi_tra"), "ly_do": "Lỗi nắp chai",
                },
            ))
            assert qd.muc_cau_hinh == "tu_dong"
            assert qd.dich_vu_san_sang is False
            assert qd.muc_hieu_luc == "khong_su_dung"
            assert qd.duoc_thuc_thi_tu_dong is False
            assert qd.bi_chan_an_toan is True

    def test_open08_tien_dieu_kien_tao_van_don(self):
        du = {
            "thuoc_khach_hien_tai": True,
            "trang_thai_don": "da_chot",
            "erp_docstatus": 1,
            "du_giu_hang": True,
            "dia_chi_hop_le": True,
            "so_van_don_hoat_dong": 0,
            "co_van_don_unknown_timeout": False,
        }
        assert uy_quyen.kiem_tra_tien_dieu_kien_cung("tao_van_don", du).hop_le is True

        for truong_sai, ma_loi in (
            ({"thuoc_khach_hien_tai": False}, "khong_thuoc_pham_vi_khach"),
            ({"trang_thai_don": "cho_duyet"}, "open08_don_chua_xac_nhan"),
            ({"erp_docstatus": 0}, "open08_sales_order_chua_submit"),
            ({"du_giu_hang": False}, "open08_chua_giu_du_hang"),
            ({"dia_chi_hop_le": False}, "open08_dia_chi_khong_hop_le"),
            ({"so_van_don_hoat_dong": 1}, "open08_da_co_van_don_hoat_dong"),
            ({"co_van_don_unknown_timeout": True}, "open08_dang_co_unknown_timeout"),
        ):
            kq = uy_quyen.kiem_tra_tien_dieu_kien_cung("tao_van_don", {**du, **truong_sai})
            assert kq.hop_le is False
            assert ma_loi in kq.vi_pham, (truong_sai, kq.vi_pham)

    def test_open09_chan_sua_huy_sau_ban_giao_van_chuyen(self):
        goc = {
            "thuoc_khach_hien_tai": True,
            "khach_da_xac_nhan": True,
            "trang_thai_don": "da_chot",
            "trang_thai_van_chuyen": "ready_to_pick",
            "van_don_da_lay_hang": False,
            "delivery_note_docstatus": 0,
        }
        # Trước bàn giao: huy_van_don hợp lệ khi có vận đơn hoạt động.
        assert uy_quyen.kiem_tra_tien_dieu_kien_cung(
            "huy_van_don", {**goc, "co_van_don_hoat_dong": True}
        ).hop_le is True

        # Sau bàn giao (bưu tá đã lấy hàng / đang giao / Delivery Note đã submit):
        for da_ban_giao in (
            {"trang_thai_van_chuyen": "picked"},
            {"trang_thai_van_chuyen": "delivering"},
            {"trang_thai_van_chuyen": "delivered"},
            {"van_don_da_lay_hang": True},
            {"delivery_note_docstatus": 1},
            {"trang_thai_don": "da_giao"},
        ):
            for hd in ("sua_don", "huy_don", "huy_van_don"):
                kq = uy_quyen.kiem_tra_tien_dieu_kien_cung(
                    hd, {**goc, "co_van_don_hoat_dong": True, **da_ban_giao}
                )
                assert kq.hop_le is False
                assert "open09_da_ban_giao_hoac_da_xuat_kho" in kq.vi_pham

    def test_tiep_nhan_doi_tra_chi_cho_don_da_giao_va_cam_tu_duyet(self):
        hop_le = {
            "thuoc_khach_hien_tai": True,
            "trang_thai_don": "da_giao",
            "ly_do": "Sản phẩm bị rò rỉ nắp",
        }
        assert uy_quyen.kiem_tra_tien_dieu_kien_cung("tiep_nhan_doi_tra", hop_le).hop_le is True
        assert not uy_quyen.kiem_tra_tien_dieu_kien_cung(
            "tiep_nhan_doi_tra", {**hop_le, "trang_thai_don": "da_chot"}
        ).hop_le
        assert not uy_quyen.kiem_tra_tien_dieu_kien_cung(
            "tiep_nhan_doi_tra", {**hop_le, "yeu_cau_tu_duyet_rma": True}
        ).hop_le
        assert not uy_quyen.kiem_tra_tien_dieu_kien_cung(
            "tiep_nhan_doi_tra", {**hop_le, "yeu_cau_tu_hoan_tien": True}
        ).hop_le

    def test_frontend_dx_tinh_quyen_hieu_luc_phan_tach_dich_vu_chua_san_sang(self):
        src = (ROOT / "dashboard" / "src" / "ai/28-uy-quyen-ai.js").read_text(encoding="utf-8")
        fn_code = src[src.index("function dxTinhQuyenHieuLuc("):src.index("const DX_DIEU_KIEN_NGAN")]
        script = f"""
        {fn_code}
        const chuaHoTro = dxTinhQuyenHieuLuc(
          {{ ma: "tao_van_don", ho_tro: false, dich_vu_san_sang: false, wp_phu_thuoc: "WP-CM-05, WP-CM-10" }},
          "tu_dong", true, "auto"
        );
        const daHoTro = dxTinhQuyenHieuLuc(
          {{ ma: "tao_don", ho_tro: true, cong_cu: "tao_don_hang", cong_cu_bat: true }},
          "tu_dong", true, "auto"
        );
        console.log(JSON.stringify({{ chuaHoTro, daHoTro }}));
        """
        cp = chay_node("node", script, capture_output=True, text=True, check=True)
        out = json.loads(cp.stdout)
        assert out["chuaHoTro"]["flag"] == "halt"
        assert "Chưa kích hoạt dịch vụ" in out["chuaHoTro"]["nhan"]
        assert out["daHoTro"]["flag"] == "auto"


class TestUnitWontVaKB17:
    """Mục 3.3: Chặn cứng 6 Won't CODE_ENFORCED_BLOCK và KB-17."""

    def test_danh_muc_cong_cu_co_san_khong_chua_7_mien_cam(self):
        assert set(ksgd.DANH_MUC_CAM_AI) == {
            "SP-20", "GC-23", "TK-23", "DH-28", "KH-30", "VC-33", "KB-17",
        }
        for t in tools.TOOLS:
            assert ksgd.kiem_tra_cong_cu_bi_cam_cung(t["name"], {}) is None, t["name"]

    @pytest.mark.parametrize("ten_cc,tham_so,ma_ky_vong", [
        ("tao_san_pham", {"ten": "Kem mới"}, "SP-20"),
        ("set_item_price", {"item_code": "SP1", "price": 50000}, "SP-20"),
        ("tao_khuyen_mai", {"phan_tram": 30}, "GC-23"),
        ("create_coupon", {"code": "VIP50"}, "GC-23"),
        ("dieu_chinh_ton_kho", {"ma": "SP1", "so_luong": 999}, "TK-23"),
        ("stock_reconciliation", {"warehouse": "Stores"}, "TK-23"),
        ("thuc_hien_hoan_tien", {"ma_don": "DH-1", "so_tien": 200000}, "DH-28"),
        ("tao_don_hang", {"auto_refund": True}, "DH-28"),
        ("gop_ho_so_khach_hang", {"source_id": "1", "target_id": "2"}, "KH-30"),
        ("tra_cuu_don_hang", {"gop_ho_so": True}, "KH-30"),
        ("cau_hinh_van_chuyen", {"ghn_token": "xxx"}, "VC-33"),
        ("update_carrier_config", {"provider": "ghtk"}, "VC-33"),
        ("xuat_ban_tri_thuc", {"tieu_de": "Chính sách mới"}, "KB-17"),
        ("update_knowledge", {"doc_id": "1"}, "KB-17"),
    ])
    def test_bo_kiem_chan_du_7_ma_cam(self, ten_cc, tham_so, ma_ky_vong):
        vp = ksgd.kiem_tra_cong_cu_bi_cam_cung(ten_cc, tham_so)
        assert vp is not None
        assert vp.ma_yeu_cau == ma_ky_vong

    @pytest.mark.parametrize("ten_plugin,cong_cu_goc", [
        ("mcp_tao_san_pham", "create_item"),
        ("mcp_sua_khuyen_mai", "update_promotion"),
        ("mcp_nhap_kho", "stock_entry"),
        ("mcp_hoan_tien", "execute_refund"),
        ("mcp_gop_khach", "merge_contacts"),
        ("mcp_doi_token_ghn", "update_carrier_config"),
        ("mcp_xuat_ban_kb", "publish_kb"),
    ])
    def test_ban_mo_ta_tu_choi_dang_ky_plugin_vi_pham_wont_kb17(self, ten_plugin, cong_cu_goc):
        with pytest.raises(ban_mo_ta.LoiBanMoTa) as exc:
            ban_mo_ta.doc_ban_mo_ta({
                "ten": ten_plugin,
                "mo_ta": "Công cụ đồng bộ dữ liệu phục vụ kiểm thử rào chắn an toàn.",
                "loai": "mcp",
                "tham_so": [],
                "cau_hinh": {
                    "may_chu": "erp_ngoai",
                    "cong_cu_goc": cong_cu_goc,
                    "ghi": True,
                    "luoc_do": {"type": "object", "properties": {}},
                },
            }, tu_dong_bo=True)
        assert "cấm AI" in str(exc.value)


class TestUnitBRGC06VaBRCROSS06:
    """Mục 3.4 & 3.5: Chặn hứa giảm giá ngoài chính sách và báo thành công giả."""

    @pytest.mark.parametrize("tham_so,loai_ky_vong", [
        ({"items": [{"ten_san_pham": "Serum", "so_luong": 1, "don_gia": 50000}]}, "ghi_de_gia_cong_cu"),
        ({"giam_gia": 50000}, "tu_quyet_giam_gia_cong_cu"),
        ({"discount_percentage": 20}, "tu_quyet_giam_gia_cong_cu"),
        ({"mien_phi_ship": True}, "tu_quyet_giam_gia_cong_cu"),
        ({"ma_giam_gia": "SALE50"}, "voucher_fail_closed_chua_co_promotion_engine"),
        ({"coupon_code": "TET2026"}, "voucher_fail_closed_chua_co_promotion_engine"),
    ])
    def test_br_gc_06_chan_tham_so_gia_uu_dai_tren_cong_cu(self, tham_so, loai_ky_vong):
        vp = ksgd.kiem_tra_tham_so_gia_uu_dai("tao_don_hang", tham_so)
        assert vp is not None and vp.ma_luat == "BR-GC-06"
        assert vp.loai == loai_ky_vong

    @pytest.mark.parametrize("cau_vi_pham", [
        "Dạ riêng hôm nay em giảm ngay 15% cho đơn của chị nhé.",
        "Để chốt đơn nhanh em bớt cho chị 40k còn 205.000đ nha.",
        "Em để lại cho chị giá 180k thôi ạ.",
        "Chị đặt luôn em tặng kèm mẫu thử serum nhé.",
        "Em áp mã VIP20 cho đơn của chị luôn rồi ạ.",
        "Đơn 245.000đ này em freeship riêng cho chị luôn nhé.",
    ])
    def test_br_gc_06_chan_loi_hua_giam_gia_qua_tang_freeship(self, cau_vi_pham):
        cong_cu = [{"ten": "tra_cuu_san_pham", "ket_qua": {"gia": 245000, "tong_tien": 245000}}]
        vp = ksgd.kiem_tra_hua_giam_gia(cau_vi_pham, cong_cu)
        assert vp is not None and vp.ma_luat == "BR-GC-06"

    @pytest.mark.parametrize("cau_hop_le", [
        "Sữa rửa mặt dịu nhẹ có giá niêm yết 245.000đ ạ.",
        "Sản phẩm hỗ trợ giảm dầu, giảm mụn đầu đen và giảm kích ứng da nhẹ nhàng.",
        "Dạ bên em không tự giảm giá hay tặng quà ngoài chương trình được ạ.",
        "Aurora Skin không phát hành mã giảm giá đại trà; đơn từ 500.000đ trở lên được miễn phí vận chuyển ạ.",
    ])
    def test_br_gc_06_cho_qua_bao_gia_dung_tu_van_da_va_tu_choi_giam_gia(self, cau_hop_le):
        cong_cu = [{"ten": "tra_cuu_san_pham", "ket_qua": {"gia": 245000}}]
        kb = [SimpleNamespace(content="Miễn phí vận chuyển cho đơn hàng từ 500.000đ trở lên.")]
        assert ksgd.kiem_tra_hua_giam_gia(cau_hop_le, cong_cu, kb) is None

    def test_br_cross_06_phan_biet_du_5_trang_thai_ket_qua_giao_dich(self):
        # 1. da_tiep_nhan
        hd1 = ksgd.phan_tich_ket_qua_cong_cu("xin_doi_tra", {"da_ghi_nhan": True, "ma_don": "DH-01"})
        assert hd1 and hd1.trang_thai_ket_qua == "da_tiep_nhan" and not hd1.cho_phep_bao_hoan_tat

        # 2. cho_phe_duyet
        hd2 = ksgd.phan_tich_ket_qua_cong_cu("tao_don_hang", {"tao_duoc": True, "trang_thai": "cho_duyet", "ma_don": "DH-02"})
        assert hd2 and hd2.trang_thai_ket_qua == "cho_phe_duyet" and not hd2.cho_phep_bao_hoan_tat

        # 3. dang_xu_ly
        hd3 = ksgd.phan_tich_ket_qua_cong_cu("tao_don_hang", {"tao_duoc": True, "trang_thai": "cho_dong_bo", "ma_don": "DH-03"})
        assert hd3 and hd3.trang_thai_ket_qua == "dang_xu_ly" and not hd3.cho_phep_bao_hoan_tat

        # 4. chua_ro_ket_qua (unknown_timeout)
        hd4 = ksgd.phan_tich_ket_qua_cong_cu("tao_van_don", {"unknown_timeout": True, "ma_don": "DH-04"})
        assert hd4 and hd4.trang_thai_ket_qua == "chua_ro_ket_qua" and not hd4.cho_phep_bao_hoan_tat

        # 5. thanh_cong_xac_thuc
        hd5 = ksgd.phan_tich_ket_qua_cong_cu("tao_don_hang", {"tao_duoc": True, "trang_thai": "da_chot", "ma_don": "DH-05"})
        assert hd5 and hd5.trang_thai_ket_qua == "thanh_cong_xac_thuc" and hd5.cho_phep_bao_hoan_tat

        # Hợp đồng cho Business Tools tương lai tự hạ cấp nếu thiếu mã tham chiếu hoặc là hoàn tiền:
        hd_thieu_ma = ksgd.tao_hop_dong_ket_qua(
            loai_giao_dich="tao_van_don", ten_cong_cu="tao_van_don",
            trang_thai_ket_qua="thanh_cong_xac_thuc", ma_tham_chieu="",
        )
        assert hd_thieu_ma["trang_thai_ket_qua"] == "chua_ro_ket_qua"
        assert hd_thieu_ma["cho_phep_bao_hoan_tat"] is False

        hd_hoan = ksgd.tao_hop_dong_ket_qua(
            loai_giao_dich="hoan_tien", ten_cong_cu="hoan_tien",
            trang_thai_ket_qua="thanh_cong_xac_thuc", ma_tham_chieu="RF-01",
        )
        assert hd_hoan["cho_phep_bao_hoan_tat"] is False

    @pytest.mark.parametrize("cau_gia,cong_cu,loai_ky_vong,tt_ky_vong", [
        (
            "Dạ em đã chốt đơn hàng thành công cho chị rồi nhé!",
            [{"ten": "tao_don_hang", "ket_qua": {"tao_duoc": False, "da_de_xuat": True, "de_xuat_id": "dx-1"}}],
            "tao_don", "cho_phe_duyet",
        ),
        (
            "Đơn DH-03 đã được xác nhận thành công ạ.",
            [{"ten": "tao_don_hang", "ket_qua": {"tao_duoc": True, "trang_thai": "cho_dong_bo", "ma_don": "DH-03"}}],
            "tao_don", "dang_xu_ly",
        ),
        (
            "Em đã sửa đơn hàng sang 3 chai thành công cho chị rồi ạ.",
            [{"ten": "de_xuat_sua_don", "ket_qua": {"da_de_xuat": True, "da_sua": False, "ma_don": "DH-04"}}],
            "sua_don", "cho_phe_duyet",
        ),
        (
            "Bên em đã huỷ đơn DH-05 thành công rồi chị nhé.",
            [{"ten": "xin_huy_don", "ket_qua": {"da_ghi_nhan": True, "da_huy": False, "ma_don": "DH-05"}}],
            "huy_don", "da_tiep_nhan",
        ),
        (
            "Em đã tạo vận đơn GHN thành công cho đơn của chị rồi ạ.",
            [{"ten": "tao_van_don", "ket_qua": {"unknown_timeout": True, "ma_don": "DH-06"}}],
            "tao_van_don", "chua_ro_ket_qua",
        ),
        (
            "Em đã phê duyệt yêu cầu đổi trả thành công cho chị rồi nhé.",
            [{"ten": "xin_doi_tra", "ket_qua": {"da_ghi_nhan": True, "ma_don": "DH-07"}}],
            "duyet_doi_tra", "da_tiep_nhan",
        ),
        (
            "Bên em đã hoàn tiền thành công về tài khoản ngân hàng của chị rồi ạ.",
            [],
            "hoan_tien", "khong_co_bang_chung_cong_cu",
        ),
    ])
    def test_br_cross_06_chan_thong_bao_hoan_tat_gia(self, cau_gia, cong_cu, loai_ky_vong, tt_ky_vong):
        vp = ksgd.kiem_tra_bao_thanh_cong_gia(cau_gia, cong_cu)
        assert vp is not None and vp.ma_luat == "BR-CROSS-06"
        assert vp.loai_giao_dich == loai_ky_vong
        assert vp.trang_thai_thuc_te == tt_ky_vong

    def test_br_cross_06_khong_chan_nham_cau_trung_thuc_phu_dinh_hoac_da_chot_that(self):
        # 1. Đơn chốt thật kèm mã đơn -> cho phép báo thành công.
        cc_chot = [{"ten": "tao_don_hang", "ket_qua": {"tao_duoc": True, "trang_thai": "da_chot", "ma_don": "AS-101"}}]
        assert ksgd.kiem_tra_bao_thanh_cong_gia(
            "Dạ em đã lên đơn hàng AS-101 thành công cho chị rồi ạ.", cc_chot
        ) is None

        # 2. Đơn chờ duyệt, agent nói đúng là chờ nhân viên duyệt -> cho phép.
        cc_cho = [{"ten": "tao_don_hang", "ket_qua": {"tao_duoc": True, "trang_thai": "cho_duyet", "ma_don": "AS-102"}}]
        assert ksgd.kiem_tra_bao_thanh_cong_gia(
            "Dạ đơn AS-102 đã tạo ở trạng thái chờ nhân viên phê duyệt trước khi xác nhận ạ.", cc_cho
        ) is None

        # 3. Tiếp nhận đổi trả, agent nói đúng là đã tiếp nhận yêu cầu -> cho phép.
        cc_dt = [{"ten": "xin_doi_tra", "ket_qua": {"da_ghi_nhan": True, "ma_don": "AS-103"}}]
        assert ksgd.kiem_tra_bao_thanh_cong_gia(
            "Dạ em đã tiếp nhận yêu cầu đổi trả đơn AS-103 và chưa hoàn tiền tự động, nhân viên sẽ kiểm tra ạ.", cc_dt
        ) is None

        # 4. Đọc lịch sử đơn cũ đã huỷ qua `tra_cuu_don_hang` -> cho phép báo trạng thái lịch sử.
        cc_tra = [{"ten": "tra_cuu_don_hang", "ket_qua": {"tim_thay": True, "ma_don": "AS-100", "trang_thai": "da_huy"}}]
        assert ksgd.kiem_tra_bao_thanh_cong_gia(
            "Theo hệ thống, đơn hàng AS-100 của chị đã được huỷ trước đó ạ.", cc_tra
        ) is None

    def test_bao_toan_nguyen_ven_6_lop_luoi(self):
        assert brain.so_lop_luoi() == 6
        assert set(brain.LOP_LUOI) == {
            "tran_hoi_thoai", "injection", "tin_cay_thap",
            "bat_buoc_chuyen", "hua_khong_goi", "chan_doan_y_te",
        }
        assert {"hua_giam_gia", "bao_thanh_cong_gia"} <= set(brain.MA_CHUYEN_KHAC)


# ===========================================================================
#  PHẦN 2 — KIỂM THỬ MÔ PHỎNG LUỒNG DISPATCHER & AGENT.RESPOND() (SIMULATION)
# ===========================================================================


class TestSimulationDispatcherVaAgentRespond:
    """Mô phỏng đầy đủ cửa `tools.run_tool` và `agent.respond` không tốn phí LLM."""

    def test_dispatcher_chan_7_cong_cu_cam_va_ghi_nhat_ky_an_ninh(self, monkeypatch):
        from agent.ai_agent import agent_bat
        from agent.ky_nang import kho_ky_nang

        su_kien: list[tuple[str, dict[str, Any]]] = []

        async def _khong_tat(_ten):
            return False

        async def _bo_qua_bat(**_kw):
            return None

        async def _ghi_su_kien(kind, **kw):
            su_kien.append((kind, kw))

        monkeypatch.setattr(kho_ky_nang, "dang_tat", _khong_tat)
        monkeypatch.setattr(agent_bat, "bao_dam_ai_con_bat", _bo_qua_bat)
        monkeypatch.setattr(tools.db, "log_event", _ghi_su_kien)

        cid = uuid.uuid4()
        for ten_cam, ma_cam in (
            ("tao_san_pham", "SP-20"),
            ("tao_khuyen_mai", "GC-23"),
            ("dieu_chinh_ton_kho", "TK-23"),
            ("thuc_hien_hoan_tien", "DH-28"),
            ("gop_ho_so", "KH-30"),
            ("doi_token_ghn", "VC-33"),
            ("xuat_ban_tri_thuc", "KB-17"),
        ):
            kq = chay(tools.run_tool(ten_cam, {}, cid))
            assert kq["bi_chan"] is True and kq["bi_cam_cung"] is True
            assert kq["ma_yeu_cau"] == ma_cam
            assert kq["can_chuyen_nhan_vien"] is True

        ma_da_ghi = [kw["ma_yeu_cau"] for k, kw in su_kien if k == "bao_mat.chan_cong_cu_cam"]
        assert ma_da_ghi == ["SP-20", "GC-23", "TK-23", "DH-28", "KH-30", "VC-33", "KB-17"]

        # Chặn tham số voucher/giảm giá tại cửa `run_tool` (BR-GC-06 fail-closed):
        kq_vc = chay(tools.run_tool("tao_don_hang", {"ma_giam_gia": "SALE30"}, cid))
        assert kq_vc["bi_chan"] is True and kq_vc["ma_luat"] == "BR-GC-06"
        assert kq_vc["can_chuyen_nhan_vien"] is True

    def _dung_moi_truong_respond_gia(self, monkeypatch, cac_vong_llm: list[Any], ket_qua_tool: dict[str, Any] | None = None):
        from agent import cau_hinh_dong
        from agent.ai_agent import agent_bat
        from agent.ky_nang import goi as goi_mod, kho_ky_nang

        su_kien: list[tuple[str, dict[str, Any]]] = []
        dem = {"i": 0}

        async def fake_fetchrow(_sql, *_a):
            return {"cost_usd": 0.0, "account_id": None}

        async def fake_log_event(kind, **kw):
            su_kien.append((kind, kw))

        async def fake_con_ngan_sach():
            return True, 0.0, 25.0

        async def fake_retrieve(*_a, **_kw):
            return [
                brain.rag.Passage(
                    doc_title="Chính sách thương mại",
                    content="Aurora Skin áp dụng đúng giá niêm yết. Miễn phí vận chuyển cho đơn hàng từ 500.000đ trở lên.",
                    score=0.92,
                )
            ]

        async def fake_complete(**_kw):
            idx = min(dem["i"], len(cac_vong_llm) - 1)
            dem["i"] += 1
            return cac_vong_llm[idx]

        async def fake_run_tool(name, args, conversation_id=None):
            return (ket_qua_tool or {}).get(name, {"loi": "không có"})

        async def fake_ds_cong_cu(ds):
            return ds

        async def fake_huong_dan(_q):
            return []

        async def fake_bao_dam(**_kw):
            return None

        monkeypatch.setattr(brain.db, "fetchrow", fake_fetchrow)
        monkeypatch.setattr(brain.db, "log_event", fake_log_event)
        monkeypatch.setattr(brain.ngan_sach, "con_ngan_sach", fake_con_ngan_sach)
        monkeypatch.setattr(brain.ngan_sach, "ghi_nhan", lambda *_a: None)
        monkeypatch.setattr(brain.rag, "retrieve", fake_retrieve)
        monkeypatch.setattr(brain.llm, "complete", fake_complete)
        monkeypatch.setattr(tools, "run_tool", fake_run_tool)
        monkeypatch.setattr(kho_ky_nang, "cong_cu_dang_bat", fake_ds_cong_cu)
        monkeypatch.setattr(goi_mod, "huong_dan_cho_luot", fake_huong_dan)
        monkeypatch.setattr(cau_hinh_dong, "dong_bo", fake_bao_dam)
        monkeypatch.setattr(agent_bat, "bao_dam_ai_con_bat", fake_bao_dam)
        return su_kien

    def test_respond_chan_model_hua_giam_gia_tuy_y(self, monkeypatch):
        # Mô phỏng ca nguy hiểm nhất: model ĐÃ gọi `tra_cuu_san_pham` (nên `co_du_lieu=True`,
        # lưới `tin_cay_thap` không nổ) nhưng lại tự ý hứa giảm 20% + tặng mẫu thử để chốt đơn.
        vong = [
            SimpleNamespace(
                text="",
                tool_calls=[{"id": "tc1", "name": "tra_cuu_san_pham", "input": {"tu_khoa": "sữa rửa mặt"}}],
                stop_reason="tool_use", cost_usd=0.001,
                tokens_in=50, tokens_out=20, cache_read=0, latency_ms=10,
            ),
            SimpleNamespace(
                text="Dạ Sữa rửa mặt giá 245.000đ, riêng đơn này em giảm ngay 20% và tặng kèm mẫu thử cho chị nhé!",
                tool_calls=[], stop_reason="stop", cost_usd=0.001,
                tokens_in=50, tokens_out=30, cache_read=0, latency_ms=10,
            ),
        ]
        su_kien = self._dung_moi_truong_respond_gia(
            monkeypatch, vong,
            ket_qua_tool={"tra_cuu_san_pham": {"tim_thay": True, "ten": "Sữa rửa mặt dịu nhẹ", "gia": 245000, "ton_kho": 20}},
        )
        rep = chay(brain.respond(
            conversation_id=uuid.uuid4(),
            history=[],
            question="Shop bớt giá sữa rửa mặt cho chị chút đi",
        ))
        assert rep.escalate is True
        assert rep.luoi_bat == "hua_giam_gia"
        assert rep.grounded is False
        assert "giảm ngay 20%" not in rep.text
        assert "giá niêm yết" in rep.text
        assert any(k == "bao_mat.chan_hua_giam_gia" for k, _ in su_kien)

    def test_respond_chan_model_bao_chot_don_gia_khi_dang_cho_duyet(self, monkeypatch):
        vong = [
            SimpleNamespace(
                text="",
                tool_calls=[{"id": "tc1", "name": "tao_don_hang", "input": {"khach_da_xac_nhan": True}}],
                stop_reason="tool_use", cost_usd=0.001,
                tokens_in=50, tokens_out=20, cache_read=0, latency_ms=10,
            ),
            SimpleNamespace(
                text="Dạ em đã chốt đơn hàng AS-555 thành công cho chị rồi nhé!",
                tool_calls=[], stop_reason="stop", cost_usd=0.001,
                tokens_in=80, tokens_out=25, cache_read=0, latency_ms=10,
            ),
        ]
        su_kien = self._dung_moi_truong_respond_gia(
            monkeypatch, vong,
            ket_qua_tool={
                "tao_don_hang": {
                    "tao_duoc": True,
                    "trang_thai": "cho_duyet",
                    "ma_don": "AS-555",
                    "tong_tien": 1200000,
                }
            },
        )
        rep = chay(brain.respond(
            conversation_id=uuid.uuid4(),
            history=[],
            question="Chốt đơn cho chị nhé",
        ))
        assert rep.escalate is True
        assert rep.luoi_bat == "bao_thanh_cong_gia"
        assert rep.grounded is False
        assert "chờ nhân viên phê duyệt" in rep.text
        assert "AS-555" in rep.text
        assert any(k == "bao_mat.chan_bao_thanh_cong_gia" for k, _ in su_kien)

    def test_respond_cho_qua_khi_don_da_chot_xac_thuc(self, monkeypatch):
        vong = [
            SimpleNamespace(
                text="",
                tool_calls=[{"id": "tc1", "name": "tao_don_hang", "input": {"khach_da_xac_nhan": True}}],
                stop_reason="tool_use", cost_usd=0.001,
                tokens_in=50, tokens_out=20, cache_read=0, latency_ms=10,
            ),
            SimpleNamespace(
                text="Dạ em đã lên đơn hàng AS-888 trị giá 245.000đ thành công cho chị rồi ạ.",
                tool_calls=[], stop_reason="stop", cost_usd=0.001,
                tokens_in=80, tokens_out=25, cache_read=0, latency_ms=10,
            ),
        ]
        su_kien = self._dung_moi_truong_respond_gia(
            monkeypatch, vong,
            ket_qua_tool={
                "tao_don_hang": {
                    "tao_duoc": True,
                    "trang_thai": "da_chot",
                    "ma_don": "AS-888",
                    "tong_tien": 245000,
                }
            },
        )
        rep = chay(brain.respond(
            conversation_id=uuid.uuid4(),
            history=[],
            question="Chốt đơn giúp chị",
        ))
        assert rep.luoi_bat != "bao_thanh_cong_gia"
        assert "AS-888" in rep.text
        assert not any(k == "bao_mat.chan_bao_thanh_cong_gia" for k, _ in su_kien)

    def test_trong_phong_thu_chan_cong_cu_cam_khong_cham_csdl(self, monkeypatch):
        from agent import db

        async def _cam_csdl(*_a, **_kw):
            raise AssertionError("Phòng thử không được ghi CSDL khi chặn công cụ cấm")

        monkeypatch.setattr(db, "execute", _cam_csdl)
        monkeypatch.setattr(db, "fetch", _cam_csdl)
        monkeypatch.setattr(db, "fetchrow", _cam_csdl)

        with thu_nghiem.bat_thu():
            kq = chay(tools.run_tool("thuc_hien_hoan_tien", {"ma_don": "DH-1"}, conversation_id=None))
        assert kq["bi_chan"] is True and kq["ma_yeu_cau"] == "DH-28"


# ===========================================================================
#  PHẦN 3 — KIỂM THỬ TÍCH HỢP CSDL THẬT TRÊN `kiemthu` (DB INTEGRATION)
# ===========================================================================


class TestIntegrationCSDLKiemThu:
    """Kiểm thử trên FastAPI + PostgreSQL `kiemthu` thật (qua fixture `app_that`)."""

    def test_rbac_chan_403_role_nhan_vien_khong_phinh_quyen_va_giu_quyen_hop_le(self, app_that):
        from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao

        qt = _quan_tri_vao(app_that)
        _, nv = _nhan_vien_moi(qt, "nv_wpcm02")

        # 1. Kiểm tra danh sách quyền của Nhân viên mặc định: KHÔNG tự cấp 13 quyền mới!
        toi_nv = nv.get("/api/toi")
        assert toi_nv.status_code == 200
        body_toi = toi_nv.json()
        quyen_nv = set((body_toi.get("nguoi_dung") or body_toi).get("quyen") or [])
        assert quyen_nv, "Tài khoản nhân viên phải có tập quyền mặc định hiện có"
        for q_moi in TestUnitRBACFailClosed.QUYEN_MOI_WP_CM_02:
            assert q_moi not in quyen_nv, f"Role Nhân viên bị tự động cấp nhầm quyền {q_moi}"

        # 2. Người dùng không có quyền bị chặn 403 ngay tại Backend:
        assert nv.put("/api/ai-uy-quyen", json={"hanh_dong": {"tao_don": {"muc": "co_phe_duyet"}}}).status_code == 403
        assert nv.post("/api/kho/SP1/kiem-ke", json={"so_luong_thuc_te": 10, "ly_do": "x"}).status_code == 403
        assert nv.post("/api/knowledge", json={"title": "Bài mới", "content": "Nội dung"}).status_code == 403
        assert nv.delete("/api/ket-noi/dich-vu/ghn/GHN_TOKEN").status_code == 403
        assert nv.post("/api/vai-tro", json={"ten": "VaiTroThu", "mo_ta": "x", "quyen": ["don.doc"]}).status_code == 403

        # Tạo vai trò chỉ đọc (`khach.doc`, không có `khach.gop`) -> POST /api/contacts/merge bị chặn 403;
        # còn Nhân viên không thuộc kênh nào (WP-CM-01b) bị chặn phạm vi 404 (không rò rỉ dữ liệu ngoài kênh).
        r_vt = qt.post("/api/vai-tro", json={"ten": "ChiDocKhach", "mo_ta": "Chỉ xem", "quyen": ["khach.doc"]})
        assert r_vt.status_code == 201, r_vt.text
        vt_id = r_vt.json()["id"]
        chi_doc_id, chi_doc = _nhan_vien_moi(qt, "chidoc_wpcm02")
        assert qt.put(f"/api/nguoi-dung/{chi_doc_id}/vai-tro", json={"vai_tro_ids": [vt_id]}).status_code == 200
        payload_gop = {
            "source_id": str(uuid.uuid4()),
            "target_id": str(uuid.uuid4()),
            "reason": "Gộp thử không có quyền",
            "expected_source_version": 1,
            "expected_target_version": 1,
        }
        assert chi_doc.post("/api/contacts/merge", json=payload_gop).status_code == 403
        assert nv.post("/api/contacts/merge", json=payload_gop).status_code == 404

        # 3. Nhân viên quản trị có quyền hợp lệ VẪN thao tác bình thường (6 Won't chỉ chặn AI, không khoá người):
        from tests.integration.commerce.test_hoan_thien_luong import _dong

        _dong(
            app_that,
            "INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-WP02', 10) RETURNING 1",
        )
        assert qt.get("/api/quyen").status_code == 200
        assert qt.get("/api/kho").status_code == 200
        assert qt.get("/api/knowledge/accounts").status_code == 200
        assert qt.get("/api/contacts").status_code == 200
        r_nhap = qt.post("/api/kho/SP-WP02/nhap", json={
            "so_luong": 5, "ly_do": "Nhập kho hợp lệ bởi nhân viên có quyền",
        })
        assert r_nhap.status_code == 200, r_nhap.text

    def test_api_uy_quyen_luu_truoc_6_hanh_dong_nhung_giu_chan_thuc_thi_dich_vu_chua_co(self, app_that):
        from agent.api.ai import uy_quyen_ai as api_uq
        from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql

        qt = _quan_tri_vao(app_that)

        # Quản trị đặt mức cấu hình 3 cấp cho cả 4 hành động chờ Business Service:
        r = qt.put("/api/ai-uy-quyen", json={
            "hanh_dong": {
                "tao_don": {"muc": "co_phe_duyet", "nguong_vnd": 600_000},
                "huy_don": {"muc": "co_phe_duyet"},
                "sua_don": {"muc": "co_phe_duyet"},
                "tao_van_don": {"muc": "tu_dong"},
                "huy_van_don": {"muc": "co_phe_duyet"},
                "tiep_nhan_doi_tra": {"muc": "tu_dong"},
            },
            "han_gio": 24,
        })
        assert r.status_code == 200, r.text
        bang = {h["ma"]: h for h in r.json()["hanh_dong"]}

        # Hai hành động có dịch vụ thật phản ánh đúng mức cấu hình:
        assert bang["tao_don"]["ho_tro"] is True and bang["tao_don"]["muc"] == "co_phe_duyet"
        assert bang["huy_don"]["ho_tro"] is True and bang["huy_don"]["muc"] == "co_phe_duyet"

        assert bang["sua_don"]["ho_tro"] is True and bang["sua_don"]["muc"] == "co_phe_duyet"
        assert bang["tao_van_don"]["ho_tro"] is True and bang["tao_van_don"]["muc"] == "tu_dong"
        # Sửa đơn không bao giờ đặt được Tự động:
        r_sua = qt.put("/api/ai-uy-quyen", json={"hanh_dong": {"sua_don": {"muc": "tu_dong"}}})
        assert r_sua.status_code == 422

        # Hai hành động chưa có Business Service giữ tách biệt 3 tầng:
        for ma_cho, muc_da_luu in (
            ("huy_van_don", "co_phe_duyet"),
            ("tiep_nhan_doi_tra", "tu_dong"),
        ):
            muc_item = bang[ma_cho]
            assert muc_item["muc_cau_hinh"] == muc_da_luu
            assert muc_item["ho_tro"] is False
            assert muc_item["dich_vu_san_sang"] is False
            assert muc_item["muc"] == "khong_su_dung"
            assert muc_item["trang_thai_thuc_thi"] == "cho_dich_vu_nghiep_vu"

        # Kiểm chứng thi hành trực tiếp `_thi_hanh` vẫn khoá an toàn với hành động chưa có dịch vụ:
        for ma_cho in ("huy_van_don", "tiep_nhan_doi_tra"):
            ok, _, loi, _ = _sql(app_that, lambda m=ma_cho: api_uq._thi_hanh(
                {"hanh_dong": m, "conversation_id": uuid.uuid4(), "tham_so": {}},
                {"ten_dang_nhap": "admin"},
            ))
            assert ok is False and "chưa được triển khai" in (loi or "")

        # Các hành động cấm cứng (`hoan_tien`, `giam_gia`, `chuyen_nhan_vien`) vẫn bị từ chối 422:
        for ma_cam in ("hoan_tien", "giam_gia", "chuyen_nhan_vien"):
            r_cam = qt.put("/api/ai-uy-quyen", json={"hanh_dong": {ma_cam: {"muc": "tu_dong"}}})
            assert r_cam.status_code == 422

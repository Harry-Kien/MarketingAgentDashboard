"""
BA-AI-05 — màn "Xem căn cứ" vẽ đủ bốn tầng dấu vết và phần giải thích độ
tin cậy, CHẠY THẬT bằng node trên đúng mã trong `dashboard/app.js`.

Dữ liệu đầu vào dựng bằng chính `dau_vet_ai.dung()` / `dau_vet_ai.doc()` của
máy chủ — không gõ tay hình dạng JSON, để test đỏ khi hai phía lệch nhau.
"""
from __future__ import annotations

import json

from agent.ai_agent import agent as brain
from agent.ai_agent import agent_ho_so
from agent.ai_agent.observability import dau_vet_ai
from tests.integration.omnichannel.test_ux_hoi_thoai_quy_tac import SRC, _ham, _ma_can_cu, _node


def _ks(**ghi_de):
    ra = [{"ma": m, "loai": "lop_luoi", "ket_qua": "qua"} for m in brain.LOP_LUOI]
    ra += [{"ma": m, "loai": "rao_thuong_mai", "ket_qua": "qua"} for m in dau_vet_ai.RAO_THUONG_MAI]
    for r in ra:
        r["ket_qua"] = ghi_de.get(r["ma"], r["ket_qua"])
    return ra


def _dv():
    r = brain.Reply(
        text="Dạ serum B5 giá 350.000đ, shop đổi trả trong 7 ngày ạ", confidence=0.72,
        tri_thuc=[{"title": "Chính sách đổi trả", "diem": 0.72, "version": 3,
                   "trich": "Đổi trả trong 7 ngày", "duoc_dung": True, "lan_tra": "dau_luot",
                   "loai_nguon": "google_doc"},
                  {"title": "Phí giao hàng", "diem": 0.31, "trich": "ship 30k", "duoc_dung": False}],
        cong_cu=[
            {"ten": "tra_cuu_san_pham", "tham_so": {"ten_san_pham": "serum b5"},
             "ket_qua": {"tim_thay": True, "ten": "Serum B5", "gia": 350000,
                         "nguon_thuong_mai": "erpnext"}},
            {"ten": "tra_cuu_van_chuyen", "tham_so": {"ma_don": "DH1"}, "ket_qua": {"loi": "ERP hết giờ"}},
            {"ten": "tao_don_hang", "tham_so": {"khach_sdt": "0912345678"},
             "ket_qua": {"da_de_xuat": True, "de_xuat_id": "dx-77"}},
        ],
        kiem_soat=_ks(), tin_hieu={"can_du_lieu_song": ["gia"]})
    return dau_vet_ai.dung(r, ho_so=agent_ho_so.mac_dinh(), che_do_chung="assist",
                           duyet_rieng=False, tu_gui=False, luot={"luot_id": "L-9"})


def _ve(m: dict) -> str:
    return _node(_ma_can_cu() + """
const state = { chiTietTin: new Set(["m1"]) };
const m = %s;
console.log(JSON.stringify({ day: veCanCuDayDu(m), gon: veChiTietTin(m, true) }));
""" % json.dumps(m, ensure_ascii=False))


def test_xem_can_cu_ve_du_bon_tang_va_tin_cay():
    dv = _dv()
    kq = _ve({"id": "m1", "role": "agent", "delivery_status": "draft", "confidence": 0.72,
              "content": "Dạ", "dau_vet_ai": dv})
    day = kq["day"]
    tang = ["1 · Tài liệu đã truy xuất", "2 · Dữ liệu kinh doanh AI đã tra",
            "3 · Thao tác AI đã thực hiện", "4 · Kiểm soát và uỷ quyền"]
    vt = [day.index(t) for t in tang]
    assert vt == sorted(vt), "bốn tầng phải đúng thứ tự"
    # Độ tin cậy đứng TRƯỚC bốn tầng, có nhãn mức, có lý do từng thành phần.
    tc = dv["tin_cay"]
    assert day.index("Độ tin cậy") < vt[0]
    assert tc["nhan_muc"] in day and f"{tc['diem']:.2f}".replace(".", ",") in day
    assert "Vì sao điểm như vậy" in day
    for t in tc["thanh_phan"]:
        assert t["ly_do"].split(":")[0] in day
    # (a) đoạn nào AI dùng, nguồn tài liệu.
    assert "AI đã dùng" in day and "Có tra, không thấy dùng" in day and "google_doc" in day
    # (b) nguồn ERPNext, lỗi công cụ.
    assert "ERPNext (dữ liệu sống)" in day and "ERP hết giờ" in day
    # (c) đề xuất chờ duyệt + quyết định uỷ quyền.
    assert "Chờ nhân viên duyệt" in day and "Tạo đề xuất — chờ nhân viên duyệt" in day
    # (d) sáu lớp lưới và rào thương mại, kết cục lượt.
    assert "Sáu lớp lưới an toàn" in day and "Rào thương mại" in day and "BR-CROSS-06" in day
    assert "AI soạn nháp — chờ người duyệt" in day
    # Không phần trăm; số thập phân kiểu Việt; không lộ số điện thoại.
    assert "%" not in day and "0912345678" not in day
    # Bản tóm trong luồng: có mức tin cậy và thao tác, KHÔNG mã tham chiếu.
    gon = kq["gon"]
    assert "Độ tin cậy" in gon and "Tạo đơn hàng: Chờ nhân viên duyệt" in gon
    assert "dx-77" not in gon and "<pre" not in gon


def test_xem_can_cu_tin_cu_noi_ro_chua_tinh_khong_bia_diem():
    cu = {"phien_ban": 1, "tin_cay": {"diem": 0.81, "nguong": 0.55, "co_can_cu": True},
          "cong_cu": [{"ten": "tra_cuu_san_pham", "ket_qua": {"tim_thay": True, "ten": "Serum"}}],
          "tri_thuc": [{"title": "Bảng giá", "diem": 0.81}], "can_cu": {"ma": "du", "nhan": "Đủ căn cứ"},
          "che_do": {"chung": "assist"}, "chuyen_nguoi": {"co": False}}
    day = _ve({"id": "m1", "role": "agent", "delivery_status": "draft", "confidence": 0.81,
               "dau_vet_ai": dau_vet_ai.doc(cu)})["day"]
    assert "chưa tính" in day and "Tin ghi trước khi có điểm tin cậy" in day
    assert "Vì sao điểm như vậy" not in day
    assert "Danh mục sản phẩm của hệ thống" in day, "tầng (b) suy được từ dấu vết cũ vẫn hiện"


def test_luot_khong_de_lai_tin_van_ve_tu_dau_vet_trong_nhat_ky():
    gon = dau_vet_ai.tom_tat(dau_vet_ai.doi_ket_cuc(_dv(), "bo_loi_thoi"))
    luot = {"luot_id": "L-9", "tin_khach": None, "tra_loi": [],
            "buoc": [{"hanh_dong": "Bỏ câu trả lời lỗi thời", "luc": "2026-12-06T08:00:00Z",
                      "trang_thai": {"nhan": "Thành công"}, "chi_tiet": {"dau_vet": gon}}],
            "ket_qua": {"hanh_dong": "Bỏ câu trả lời lỗi thời"}}
    html = _node(_ma_can_cu() + _ham("veLuotXuLy") + """
console.log(JSON.stringify(veLuotXuLy(%s)));
""" % json.dumps(luot, ensure_ascii=False))
    assert "Bỏ câu trả lời vì lỗi thời" in html
    assert "Tạo đơn hàng" in html and "Chờ nhân viên duyệt" in html, \
        "thao tác thật của lượt bị bỏ vẫn phải thấy được"
    assert "Chính sách đổi trả" in html


def test_ham_ve_nam_o_nguon_src_khong_chi_o_app_js():
    src = (SRC / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
    for ham in ("veTinCay", "veTaiLieu", "veDuLieuSong", "veGiaoDich", "veKiemSoat"):
        assert f"function {ham}(" in src
    assert "function dauVetTuNhatKy(" in (SRC / "hoi-thoai/19b-can-cu-luot.js").read_text(encoding="utf-8")

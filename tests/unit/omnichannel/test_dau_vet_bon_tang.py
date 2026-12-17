"""
BA-AI-05 — dấu vết bốn tầng và điểm tin cậy theo bằng chứng
(`agent/ai_agent/observability/dau_vet_ai.py`, phiên bản 2). Thuần, không CSDL, không model.

Canh:
  · từng tầng được ghi: (a) tài liệu, (b) dữ liệu sống, (c) giao dịch,
    (d) kiểm soát — kể cả lượt KHÔNG gửi tin (chuyển người, chờ duyệt, bị chặn);
  · từng thành phần của công thức tin cậy;
  · dấu vết cũ (bản 1, chuỗi JSON) vẫn đọc được, và KHÔNG bịa điểm cho nó;
  · không lộ dữ liệu cá nhân thô ở tầng mới;
  · hợp đồng INT-02 không đổi (tập `can_cu.ma`, sáu lớp lưới, rào thương mại).
"""
from __future__ import annotations

import json

import pytest

from agent.ai_agent import agent as brain
from agent.ai_agent import agent_ho_so
from agent.ai_agent.observability import dau_vet_ai


def _hs(nguong: float = 0.55):
    return agent_ho_so.HoSo(id=None, ten="Mặc định", huong_dan="", nguong_tu_tin=nguong,
                            tran_chi_phi=0.25)


def _dung(reply, **them):
    kw = dict(ho_so=_hs(), che_do_chung="assist", duyet_rieng=False, tu_gui=False)
    kw.update(them)
    return dau_vet_ai.dung(reply, **kw)


def _ks_du(**ghi_de) -> list[dict]:
    """Kết quả sáu lớp + hai rào như agent.py ghi cho một lượt sạch."""
    ra = [{"ma": m, "loai": "lop_luoi", "ket_qua": "qua"} for m in brain.LOP_LUOI]
    ra += [{"ma": m, "loai": "rao_thuong_mai", "ket_qua": "qua"} for m in dau_vet_ai.RAO_THUONG_MAI]
    for r in ra:
        if r["ma"] in ghi_de:
            r["ket_qua"] = ghi_de[r["ma"]]
    return ra


SP_ERP = {"tim_thay": True, "ten": "Serum B5", "gia": 350000, "ton_kho": 12,
          "nguon_thuong_mai": "erpnext"}


# ════════════════════════════════════════════════════════ cấu trúc ổn định

def test_phien_ban_2_va_du_khoa_bon_tang_giu_khoa_ban_1():
    dv = _dung(brain.Reply(text="Dạ chào chị ạ", kiem_soat=_ks_du()))
    assert dv["phien_ban"] == dau_vet_ai.PHIEN_BAN == 2
    for k in ("tri_thuc", "du_lieu_song", "giao_dich", "kiem_soat", "tin_cay"):
        assert k in dv, k
    # Khoá bản 1 vẫn còn — người đọc cũ (hộp thư, nhật ký, dashboard) không vỡ.
    for k in ("ho_so", "che_do", "luoi", "chuyen_nguoi", "cong_cu", "nguon", "can_cu",
              "goi_ky_nang", "model", "de_xuat"):
        assert k in dv, k
    assert dv["tin_cay"]["cong_thuc"] == dau_vet_ai.CONG_THUC_TIN_CAY


def test_int02_tap_ma_can_cu_va_sau_lop_luoi_khong_doi():
    assert set(dau_vet_ai.TRANG_THAI_CAN_CU) == {"du", "chua_du", "khong_co", "mau_thuan", "khong_can"}
    assert set(dau_vet_ai.NEN_CAN_CU) == set(dau_vet_ai.TRANG_THAI_CAN_CU)
    assert list(brain.LOP_LUOI) == ["tran_hoi_thoai", "injection", "tin_cay_thap",
                                    "bat_buoc_chuyen", "hua_khong_goi", "chan_doan_y_te"]
    dv = _dung(brain.Reply(text="x", kiem_soat=_ks_du()))
    assert [x["ma"] for x in dv["kiem_soat"]["lop_luoi"]] == list(brain.LOP_LUOI)
    # Rào thương mại là mục RIÊNG, sau sáu lớp — không trộn vào danh mục lưới.
    assert [x["ma"] for x in dv["kiem_soat"]["rao_thuong_mai"]] == ["hua_giam_gia", "bao_thanh_cong_gia"]
    assert not set(dau_vet_ai.RAO_THUONG_MAI) & set(brain.LOP_LUOI)
    assert set(dau_vet_ai.RAO_THUONG_MAI) <= set(brain.MA_CHUYEN_KHAC)


# ════════════════════════════════════════════════════════ (a) tài liệu

def test_tang_a_doan_duoc_dung_va_lan_tra():
    from agent.tri_thuc import rag

    doan = [rag.Passage(doc_title="Đổi trả", content="Shop nhận đổi trả trong 7 ngày kể từ khi nhận hàng.",
                        score=0.8, version=3, source="doi-tra.md"),
            rag.Passage(doc_title="Giao hàng", content="Phí vận chuyển nội thành tính theo cân nặng.",
                        score=0.4),
            rag.Passage(doc_title="Thành phần", content="Serum chứa niacinamide làm sáng da.", score=0.6)]
    tt = brain._tri_thuc_cho_dau_vet(doan, van_ban="Dạ shop nhận đổi trả trong 7 ngày ạ",
                                     so_dau_luot=2)
    assert [t["duoc_dung"] for t in tt] == [True, False, False]
    assert [t["lan_tra"] for t in tt] == ["dau_luot", "dau_luot", "ai_tu_tra"]
    assert tt[0]["nguon"] == "doi-tra.md" and tt[0]["version"] == 3
    dv = _dung(brain.Reply(text="x", tri_thuc=tt))
    assert dv["tri_thuc"][0]["duoc_dung"] is True and dv["tri_thuc"][0]["nguon"] == "doi-tra.md"
    assert dv["tri_thuc"][1]["duoc_dung"] is False


def test_tang_a_truong_tuy_chon_co_thi_hien_khong_thi_bo():
    """Nhánh BA-AI-01 thêm `source_type`... vào Passage: có thì hiện, không thì thôi."""
    from agent.tri_thuc import rag

    class DoanMoi(rag.Passage):
        pass

    p = DoanMoi(doc_title="Chính sách", content="x", score=0.5)
    p.source_type = "google_doc"  # type: ignore[attr-defined]
    tt = brain._tri_thuc_cho_dau_vet([p, rag.Passage(doc_title="Cũ", content="y", score=0.5)])
    assert tt[0]["loai_nguon"] == "google_doc"
    assert "loai_nguon" not in tt[1] and "nguon" not in tt[1]


# ════════════════════════════════════════════════════════ (b) dữ liệu sống

def test_tang_b_nguon_tom_tat_loi_va_tham_so_da_che():
    r = brain.Reply(text="Dạ serum B5 giá 350.000đ ạ", cong_cu=[
        {"ten": "tra_cuu_san_pham", "tham_so": {"ten_san_pham": "serum b5"}, "ket_qua": SP_ERP, "ms": 5},
        {"ten": "tra_cuu_don_hang", "tham_so": {"sdt": "0912345678"},
         "ket_qua": {"tim_thay": False}},
        {"ten": "tra_cuu_van_chuyen", "tham_so": {"ma_don": "DH1"}, "ket_qua": {"loi": "ERP hết giờ"}},
        {"ten": "tim_kien_thuc", "tham_so": {"cau_hoi": "đổi trả"}, "ket_qua": {"tim_thay": True}},
    ])
    ds = _dung(r)["du_lieu_song"]
    assert [d["ten"] for d in ds] == ["tra_cuu_san_pham", "tra_cuu_don_hang", "tra_cuu_van_chuyen"], \
        "tra tài liệu là tầng (a), không phải dữ liệu sống"
    sp, don, vc = ds
    assert sp["nguon"] == "erpnext" and sp["co_du_lieu"] is True
    assert "350.000" in sp["tom_tat"] and "Serum B5" in sp["tom_tat"]
    assert don["nguon"] == "so_don" and don["co_du_lieu"] is False
    assert don["tham_so"]["sdt"] == dau_vet_ai.AN
    assert vc["loi"] == "ERP hết giờ" and vc["co_du_lieu"] is False


# ════════════════════════════════════════════════════════ (c) giao dịch

def test_tang_c_tao_don_thanh_cong_cho_duyet_bi_chan():
    r = brain.Reply(text="x", cong_cu=[
        {"ten": "tao_don_hang", "tham_so": {"khach_sdt": "0912345678"},
         "ket_qua": {"tao_duoc": True, "trang_thai": "da_chot", "ma_don": "AS2611"}},
        {"ten": "de_xuat_sua_don", "tham_so": {},
         "ket_qua": {"da_de_xuat": True, "de_xuat_id": "dx-1", "ma_don": "AS2611"}},
        {"ten": "xin_huy_don", "tham_so": {},
         "ket_qua": {"bi_chan": True, "ly_do": "Chính sách ủy quyền: AI không được «Huỷ đơn»",
                     "can_chuyen_nhan_vien": True}},
        {"ten": "tao_cong_viec", "tham_so": {},
         "ket_qua": {"da_tao_viec": True, "cong_viec_id": "cv-9", "command_id": "cmd-1"}},
    ])
    gd = _dung(r)["giao_dich"]
    assert [g["ten"] for g in gd] == ["tao_don_hang", "de_xuat_sua_don", "xin_huy_don", "tao_cong_viec"]
    tao, sua, huy, viec = gd
    assert tao["thanh_cong"] is True and tao["ket_qua"] == "thanh_cong" and tao["ma_tham_chieu"] == "AS2611"
    assert tao["uy_quyen"]["quyet_dinh"] == "tu_thuc_hien"
    assert sua["ket_qua"] == "cho_duyet" and sua["de_xuat_id"] == "dx-1"
    assert sua["uy_quyen"]["quyet_dinh"] == "cho_duyet" and sua["thanh_cong"] is False
    assert huy["ket_qua"] == "bi_chan" and huy["uy_quyen"]["quyet_dinh"] == "bi_chan"
    assert "Huỷ đơn" in huy["uy_quyen"]["ly_do"]
    assert viec["ket_qua"] == "da_tiep_nhan" and viec["ma_tham_chieu"] == "cv-9"
    assert viec["command_id"] == "cmd-1", "khoá giao dịch tuỳ chọn (WP-CM-10) có thì chép"


def test_tang_c_phong_thu_la_mo_phong_khong_bao_thanh_cong():
    r = brain.Reply(text="x", cong_cu=[{"ten": "xin_huy_don", "tham_so": {},
                                        "ket_qua": {"da_huy": True, "ma_don": "DH1", "thu_nghiem": True}}])
    g = _dung(r)["giao_dich"][0]
    assert g["ket_qua"] == "mo_phong" and g["thanh_cong"] is False


# ════════════════════════════════════════════════════════ (d) kiểm soát

def test_tang_d_ghi_tung_lop_va_ket_cuc():
    ks = _ks_du(bat_buoc_chuyen="bat", hua_khong_goi="bo_qua", chan_doan_y_te="bo_qua")
    r = brain.Reply(text="Để em chuyển chị cho nhân viên", escalate=True,
                    escalate_reason="Câu hỏi về thai kỳ", luoi_bat="bat_buoc_chuyen", kiem_soat=ks)
    k = _dung(r, che_do_chung="auto")["kiem_soat"]
    kq = {x["ma"]: x["ket_qua"] for x in k["lop_luoi"]}
    assert kq["bat_buoc_chuyen"] == "bat" and kq["chan_doan_y_te"] == "bo_qua"
    assert kq["tin_cay_thap"] == "qua"
    assert k["chuyen_nguoi"]["co"] is True and k["chuyen_nguoi"]["la_luoi"] is True
    assert k["ket_cuc"]["ma"] == "chuyen_nguoi", "lượt chuyển người cũng phải để lại dấu vết"
    assert k["uy_quyen"]["che_do"] == "auto"


@pytest.mark.parametrize("bat,mong", [
    ("tran_hoi_thoai", ["bat", "khong_chay", "khong_chay", "khong_chay", "khong_chay", "khong_chay"]),
    ("injection", ["qua", "bat", "khong_chay", "khong_chay", "khong_chay", "khong_chay"]),
    ("tran_ngay", ["qua", "khong_chay", "khong_chay", "khong_chay", "khong_chay", "khong_chay"]),
])
def test_tang_d_dung_som_o_chang_1_khong_ghi_qua_cho_lop_chua_chay(bat, mong):
    r = brain.Reply(text="x", escalate=True, luoi_bat=bat)
    lop = _dung(r)["kiem_soat"]["lop_luoi"]
    assert [x["ket_qua"] for x in lop] == mong


def test_tang_d_reply_cu_khong_ghi_kiem_soat_thi_khong_ro_khong_doan_qua():
    lop = _dung(brain.Reply(text="x", luoi_bat="chan_doan_y_te", escalate=True))["kiem_soat"]["lop_luoi"]
    kq = {x["ma"]: x["ket_qua"] for x in lop}
    assert kq["chan_doan_y_te"] == "bat"
    assert set(v for m, v in kq.items() if m != "chan_doan_y_te") == {"khong_ro"}


def test_tang_d_rao_thuong_mai_ghi_ly_do():
    ks = _ks_du()
    for x in ks:
        if x["ma"] == "bao_thanh_cong_gia":
            x.update(ket_qua="bat", ly_do="BR-CROSS-06: chưa có mã đơn")
    r = brain.Reply(text="x", escalate=True, luoi_bat="bao_thanh_cong_gia", kiem_soat=ks)
    rao = {x["ma"]: x for x in _dung(r)["kiem_soat"]["rao_thuong_mai"]}
    assert rao["bao_thanh_cong_gia"]["ket_qua"] == "bat"
    assert rao["bao_thanh_cong_gia"]["ma_luat"] == "BR-CROSS-06"
    assert "chưa có mã đơn" in rao["bao_thanh_cong_gia"]["ly_do"]


def test_doi_ket_cuc_khong_sua_ban_goc():
    dv = _dung(brain.Reply(text="x", kiem_soat=_ks_du()), tu_gui=True)
    assert dv["kiem_soat"]["ket_cuc"]["ma"] == "tu_gui"
    moi = dau_vet_ai.doi_ket_cuc(dv, "ban_nhap")
    assert moi["kiem_soat"]["ket_cuc"]["ma"] == "ban_nhap"
    assert dv["kiem_soat"]["ket_cuc"]["ma"] == "tu_gui"


# ════════════════════════════════════════════════════════ điểm tin cậy

def _tc(**kw):
    mac_dinh = dict(can_cu={"ma": "du", "nhan": "Đủ căn cứ"}, diem_khop=0.8, nguong=0.55,
                    so_doan=2, du_lieu_song=[], giao_dich=[], lop_luoi=[], rao_thuong_mai=[],
                    chuyen_nguoi=False, can_du_lieu_song=[])
    mac_dinh.update(kw)
    return dau_vet_ai.tinh_tin_cay(**mac_dinh)


def _ma(tc):
    return [t["ma"] for t in tc["thanh_phan"]]


@pytest.mark.parametrize("ma,diem", list(dau_vet_ai.NEN_CAN_CU.items()) + [(None, 0.30)])
def test_tin_cay_nen_theo_can_cu(ma, diem):
    tc = _tc(can_cu={"ma": ma, "nhan": "x"}, so_doan=0)
    assert tc["thanh_phan"][0] == {**tc["thanh_phan"][0], "ma": "nen_can_cu", "gia_tri": diem}
    assert tc["diem"] == diem


def test_tin_cay_nen_giu_thu_tu_nghiem_khac():
    n = dau_vet_ai.NEN_CAN_CU
    assert n["du"] > n["chua_du"] > n["khong_co"] > n["mau_thuan"]


def test_tin_cay_cong_erpnext_hon_du_lieu_he_thong():
    erp = _tc(du_lieu_song=[{"co_du_lieu": True, "nguon": "erpnext"}])
    he = _tc(du_lieu_song=[{"co_du_lieu": True, "nguon": "danh_muc"}])
    assert "du_lieu_erpnext" in _ma(erp) and erp["diem"] == 0.95
    assert "du_lieu_he_thong" in _ma(he) and he["diem"] == 0.90
    # Mâu thuẫn thì dữ liệu sống không được kéo điểm lên.
    mt = _tc(can_cu={"ma": "mau_thuan"}, du_lieu_song=[{"co_du_lieu": True, "nguon": "erpnext"}])
    assert mt["diem"] == 0.10


def test_tin_cay_tru_khop_tai_lieu_yeu_chi_khi_chi_dua_tai_lieu():
    yeu = _tc(can_cu={"ma": "chua_du"}, diem_khop=0.3)
    assert "khop_tai_lieu_yeu" in _ma(yeu) and yeu["diem"] == 0.35
    co_song = _tc(can_cu={"ma": "chua_du"}, diem_khop=0.3,
                  du_lieu_song=[{"co_du_lieu": True, "nguon": "danh_muc"}])
    assert "khop_tai_lieu_yeu" not in _ma(co_song)
    khong_doan = _tc(can_cu={"ma": "khong_co"}, diem_khop=0.0, so_doan=0)
    assert "khop_tai_lieu_yeu" not in _ma(khong_doan)


def test_tin_cay_tru_tra_hut_co_tran():
    mot = _tc(du_lieu_song=[{"co_du_lieu": False, "ten": "tra_cuu_don_hang"}])
    assert mot["diem"] == 0.75
    nhieu = _tc(du_lieu_song=[{"co_du_lieu": False, "ten": f"t{i}"} for i in range(6)])
    gt = next(t for t in nhieu["thanh_phan"] if t["ma"] == "tra_cuu_hut_hoac_loi")["gia_tri"]
    assert gt == -dau_vet_ai.TRU_TRA_HUT_TOI_DA
    # Không còn biết (None — dấu vết rút gọn) KHÔNG bị tính là tra hụt.
    assert "tra_cuu_hut_hoac_loi" not in _ma(_tc(du_lieu_song=[{"co_du_lieu": None}]))


def test_tin_cay_tru_khi_cau_hoi_can_du_lieu_song_ma_khong_tra():
    tc = _tc(can_du_lieu_song=["gia"])
    assert "thieu_du_lieu_song" in _ma(tc) and tc["diem"] == 0.60
    assert "giá" in next(t for t in tc["thanh_phan"] if t["ma"] == "thieu_du_lieu_song")["ly_do"]
    da_tra = _tc(can_du_lieu_song=["gia"], du_lieu_song=[{"co_du_lieu": True, "nguon": "erpnext"}])
    assert "thieu_du_lieu_song" not in _ma(da_tra)
    da_len_don = _tc(can_du_lieu_song=["gia"], giao_dich=[{"ket_qua": "cho_duyet"}])
    assert "thieu_du_lieu_song" not in _ma(da_len_don)


def test_tin_cay_giao_dich_loi_tru_xac_thuc_cong_chua_ro_tran():
    assert _tc(giao_dich=[{"ket_qua": "that_bai"}])["diem"] == 0.65
    assert _tc(giao_dich=[{"ket_qua": "thanh_cong", "thanh_cong": True}])["diem"] == 0.90
    assert _tc(giao_dich=[{"ket_qua": "chua_ro"}])["diem"] == dau_vet_ai.TRAN_GIAO_DICH_CHUA_RO


def test_tin_cay_tran_luoi_rao_va_chuyen_nguoi_khong_bi_cong_vuot():
    gioi = dict(du_lieu_song=[{"co_du_lieu": True, "nguon": "erpnext"}],
                giao_dich=[{"ket_qua": "thanh_cong", "thanh_cong": True}])
    luoi = _tc(lop_luoi=[{"ket_qua": "bat", "nhan": "Lưới ④"}], **gioi)
    assert luoi["diem"] == dau_vet_ai.TRAN_LUOI_BAT and luoi["muc"] == "thap"
    rao = _tc(rao_thuong_mai=[{"ket_qua": "bat", "ma_luat": "BR-GC-06", "nhan": "x"}], **gioi)
    assert rao["diem"] == dau_vet_ai.TRAN_RAO_BAT
    cn = _tc(chuyen_nguoi=True, **gioi)
    assert cn["diem"] == dau_vet_ai.TRAN_CHUYEN_NGUOI and "chuyen_nguoi" in _ma(cn)
    # Đã có trần lưới thì không thêm trần chuyển người (một nguyên nhân, một dòng).
    assert "chuyen_nguoi" not in _ma(_tc(chuyen_nguoi=True, lop_luoi=[{"ket_qua": "bat"}]))


def test_tin_cay_muc_va_tat_dinh():
    assert dau_vet_ai.muc_tin_cay(0.75) == "cao"
    assert dau_vet_ai.muc_tin_cay(0.74) == "trung_binh"
    assert dau_vet_ai.muc_tin_cay(0.5) == "trung_binh"
    assert dau_vet_ai.muc_tin_cay(0.49) == "thap"
    assert _tc() == _tc()


def test_tin_cay_tu_reply_that_su_lieu_bi_luoi_chan_khong_hien_cao():
    """Bản cũ: câu bị lưới bắt vẫn mang 0,8 (thưởng dữ liệu công cụ)."""
    r = brain.Reply(text="Chị bị viêm da cơ địa", escalate=True, luoi_bat="chan_doan_y_te",
                    confidence=0.8, cong_cu=[{"ten": "tra_cuu_san_pham", "ket_qua": SP_ERP}],
                    kiem_soat=_ks_du(chan_doan_y_te="bat"))
    tc = _dung(r)["tin_cay"]
    assert tc["diem_khop"] == 0.8 and tc["diem"] <= 0.30 and tc["muc"] == "thap"
    assert any("Lớp lưới" in t["ly_do"] for t in tc["thanh_phan"])


# ════════════════════════════════════════════════════════ đọc dấu vết cũ

DV_CU = {
    "phien_ban": 1, "ho_so": {"id": None, "ten": "Mặc định"},
    "che_do": {"chung": "assist", "duyet_rieng": False, "tu_gui": False},
    "tin_cay": {"diem": 0.81, "nguong": 0.55, "co_can_cu": True},
    "luoi": {"ma": "bat_buoc_chuyen", "nhan": "x", "la_luoi": True},
    "chuyen_nguoi": {"co": True, "ly_do": "thai kỳ"},
    "cong_cu": [{"ten": "tra_cuu_san_pham", "ket_qua": SP_ERP},
                {"ten": "tao_don_hang", "ket_qua": dau_vet_ai.AN}],
    "tri_thuc": [{"title": "Bảng giá"}], "can_cu": {"ma": "du", "nhan": "Đủ căn cứ"},
}


@pytest.mark.parametrize("dang", ["dict", "chuoi", "bytes"])
def test_doc_dau_vet_cu_moi_dang(dang):
    goc = {"dict": DV_CU, "chuoi": json.dumps(DV_CU, ensure_ascii=False),
           "bytes": json.dumps(DV_CU).encode()}[dang]
    dv = dau_vet_ai.doc(goc)
    assert dv["ban_cu"] is True and dv["luoi"]["ma"] == "bat_buoc_chuyen"
    # Điểm theo bằng chứng KHÔNG bịa cho tin cũ; điểm khớp cũ giữ lại đúng tên.
    assert dv["tin_cay"]["diem"] is None and dv["tin_cay"]["chua_tinh"] is True
    assert dv["tin_cay"]["diem_khop"] == 0.81
    assert dv["du_lieu_song"][0]["nguon"] == "erpnext"
    # Kết quả đã rút gọn: không đoán thành công hay thất bại.
    gd = dv["giao_dich"][0]
    assert gd["ten"] == "tao_don_hang" and gd["thanh_cong"] is False
    assert gd["uy_quyen"]["quyet_dinh"] == "khong_ro" and gd["ket_qua"] == "chua_ro"
    kq = {x["ma"]: x["ket_qua"] for x in dv["kiem_soat"]["lop_luoi"]}
    assert kq["bat_buoc_chuyen"] == "bat" and kq["injection"] == "khong_ro"
    assert dv["kiem_soat"]["ket_cuc"]["ma"] == "chuyen_nguoi"


def test_doc_khong_doan_khi_rong_hoac_hong():
    assert dau_vet_ai.doc(None) is None
    assert dau_vet_ai.doc("{hỏng") is None
    assert dau_vet_ai.doc("[1, 2]") is None
    moi = _dung(brain.Reply(text="x", kiem_soat=_ks_du()))
    assert dau_vet_ai.doc(moi) is moi
    assert dau_vet_ai.doc(json.dumps(moi, ensure_ascii=False)) == json.loads(
        json.dumps(moi, ensure_ascii=False))


# ════════════════════════════════════════════════════════ dữ liệu cá nhân, trần

def test_tang_moi_khong_lo_du_lieu_ca_nhan_tho():
    r = brain.Reply(
        text="x", escalate=True, escalate_reason="Khách 0912345678 xin huỷ",
        cong_cu=[
            {"ten": "tra_cuu_don_hang", "tham_so": {"so_dien_thoai": "0912345678"},
             "ket_qua": {"tim_thay": True, "ma_don": "DH7", "nguoi_nhan": "Trần Văn Bình",
                         "ghi_chu": "gọi 0987654321"}},
            {"ten": "xin_huy_don", "tham_so": {"khach_ten": "Trần Văn Bình"},
             "ket_qua": {"loi": "Không liên lạc được 0987654321 / binh@vidu.vn"}},
        ], kiem_soat=_ks_du())
    dv = _dung(r)
    tom = dau_vet_ai.tom_tat(dv)
    for chu in (json.dumps(dv, ensure_ascii=False), json.dumps(tom, ensure_ascii=False)):
        for pii in ("0912345678", "0987654321", "Trần Văn Bình", "binh@vidu.vn"):
            assert pii not in chu, pii
    assert "DH7" in json.dumps(dv, ensure_ascii=False)


def test_vuot_tran_giu_giao_dich_kiem_soat_tin_cay():
    to = {"tim_thay": True, "mo_ta": "x" * 4000, "ds": ["y" * 300] * 30}
    cc = [{"ten": "tra_cuu_san_pham", "tham_so": {"q": "z" * 3000}, "ket_qua": to} for _ in range(10)]
    cc.append({"ten": "tao_don_hang", "tham_so": {},
               "ket_qua": {"tao_duoc": True, "trang_thai": "da_chot", "ma_don": "AS1"}})
    r = brain.Reply(text="x", cong_cu=cc, kiem_soat=_ks_du(),
                    tri_thuc=[{"title": f"t{i}", "trich": "w" * 300} for i in range(10)])
    dv = _dung(r)
    assert len(json.dumps(dv, ensure_ascii=False).encode()) <= dau_vet_ai.TRAN_BYTE
    assert dv.get("da_rut_gon")
    assert any(g["ma_tham_chieu"] == "AS1" for g in dv["giao_dich"]), "giao dịch không được bị bỏ"
    assert len(dv["kiem_soat"]["lop_luoi"]) == 6 and dv["tin_cay"]["diem"] is not None


def test_tom_tat_cho_luot_khong_de_lai_tin():
    r = brain.Reply(text="x", cong_cu=[{"ten": "tao_don_hang", "tham_so": {},
                                        "ket_qua": {"da_de_xuat": True, "de_xuat_id": "d1"}}],
                    kiem_soat=_ks_du())
    dv = dau_vet_ai.doi_ket_cuc(_dung(r), "bo_loi_thoi")
    tom = dau_vet_ai.tom_tat(dv)
    assert tom["ket_cuc"]["ma"] == "bo_loi_thoi"
    assert tom["giao_dich"][0]["de_xuat_id"] == "d1"
    assert dau_vet_ai.tom_tat(None) is None


@pytest.mark.parametrize("cau,mong", [
    ("Serum này giá bao nhiêu ạ", ["gia"]),
    ("còn hàng không shop", ["ton_kho"]),
    ("đơn hàng của em tới đâu rồi", ["don_hang"]),
    ("có voucher giảm giá không", ["khuyen_mai"]),
    ("gia đình em da dầu dùng được không", []),
    ("tham gia chương trình thế nào", []),
    ("chào shop", []),
])
def test_nhu_cau_du_lieu_song(cau, mong):
    assert dau_vet_ai.nhu_cau_du_lieu_song(cau) == mong


# ════════════════════════════════════════════════════════ tầng kênh

def test_nhat_ky_ket_qua_luot_ghi_diem_bang_chung_khong_diem_khop(monkeypatch):
    import asyncio
    import uuid

    from agent.omnichannel.inbox import xu_ly_tin_vao as x

    ghi: list[tuple[str, dict]] = []

    async def log_event(kind, **kw):
        ghi.append((kind, kw))

    monkeypatch.setattr(x.db, "log_event", log_event)
    r = brain.Reply(text="x", confidence=0.8, escalate=True, luoi_bat="chan_doan_y_te",
                    kiem_soat=_ks_du(chan_doan_y_te="bat"))
    dv = _dung(r)
    asyncio.run(x._ghi_ket_qua_luot(uuid.uuid4(), r, "ai.soan_nhap", dv, 1))
    d = ghi[0][1]
    assert d["diem_tin_cay"] == dv["tin_cay"]["diem"] <= 0.30 and d["diem_khop"] == 0.8
    assert d["muc_tin_cay"] == "thap" and d["ket_cuc"] == "chuyen_nguoi"
    # Dấu vết hỏng: điểm tin cậy None, KHÔNG điền điểm khớp thế chỗ.
    ghi.clear()
    asyncio.run(x._ghi_ket_qua_luot(uuid.uuid4(), r, "ai.soan_nhap", None, 1))
    assert ghi[0][1]["diem_tin_cay"] is None and ghi[0][1]["diem_khop"] == 0.8


def test_luot_khong_de_lai_tin_van_co_dau_vet_gon():
    from agent.omnichannel.inbox import xu_ly_tin_vao as x

    r = brain.Reply(text="x", cong_cu=[{"ten": "tao_don_hang", "tham_so": {},
                                        "ket_qua": {"tao_duoc": True, "trang_thai": "da_chot",
                                                    "ma_don": "AS9"}}], kiem_soat=_ks_du())
    tom = x._dau_vet_luot_khong_tin(r, _hs(), "bo_loi_thoi")
    assert tom["ket_cuc"]["ma"] == "bo_loi_thoi"
    assert tom["giao_dich"][0]["ma_tham_chieu"] == "AS9"


def test_luot_khong_de_lai_tin_dau_vet_hong_thi_none_khong_nem(monkeypatch):
    from agent.omnichannel.inbox import xu_ly_tin_vao as x

    def hong(*a, **k):
        raise RuntimeError("hỏng")

    monkeypatch.setattr(x.dau_vet_ai, "dung", hong)
    assert x._dau_vet_luot_khong_tin(brain.Reply(text="x"), _hs(), "bo_loi_thoi") is None

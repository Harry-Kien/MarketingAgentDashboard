"""
Ba công cụ nhận TÊN sản phẩm từ model — và ba cách chốt đơn sai mà không nổ.

  1. Tên mơ hồ ("kem tẩy lông" khớp bốn món khác giá) mà lấy món ĐỨNG ĐẦU
     danh mục: tra nhầm giá, gửi nhầm ảnh, và nặng nhất — lên đơn nhầm món,
     nhầm tiền. Với mã thì mọi thứ đều "khớp", nên không dòng nhật ký nào ghi.
  2. Số lượng rác: chuỗi lạ làm công cụ NÉM (lượt AI hỏng), số âm và 0 bị
     lặng lẽ đổi thành 1 — đơn một chai cho khách không đặt chai nào.
  3. `ERP_LOAI=tep`: chốt tồn đọc số TĨNH trong tệp danh mục, trong khi số
     thật nằm ở bảng `ton_kho` và phần tư vấn đọc số ấy. AI vừa nói "còn
     hàng" thì công cụ báo "hết hàng"; món ghi 0 trong tệp không bao giờ lên
     đơn được dù kho vừa nhập thêm.

Không CSDL, không model: danh mục dựng tay, ghi đơn và kho là đồ giả có đếm.
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from agent.ai_agent import tools, uy_quyen
from agent.ai_agent.lop_luoi import _co_du_lieu_that
from agent.config import settings

TOAN_THAN = {"ma": "KTL01", "ten": "Kem tẩy lông toàn thân Silk Touch", "gia": 189000,
             "ton_kho": 0}          # tệp ghi 0 — số tĩnh của ngày viết tệp
NHAY_CAM = {"ma": "KTL02", "ten": "Kem tẩy lông vùng nhạy cảm Gentle Care", "gia": 229000,
            "ton_kho": 7}
NGAN = {"ma": "K1", "ten": "Kem tẩy lông", "gia": 150000, "ton_kho": 5}
DAI = {"ma": "K2", "ten": "Kem tẩy lông vùng kín", "gia": 220000, "ton_kho": 5}

HAI_MON_HOA = [TOAN_THAN, NHAY_CAM]
TEN_NGAN_LA_CHUOI_CON = [DAI, NGAN]          # món khớp chính xác KHÔNG đứng đầu

# Mã chặn công cụ lên đơn của AI khi ERPNext là nguồn duy nhất (mục 4).
MA_CHAN_SINGLE_SOR = "AI_ORDER_TOOL_AWAITING_WP_CM_10"


def chay(coro):
    return asyncio.run(coro)


def _don(ten: str, so_luong=1) -> dict:
    return {
        "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000, "khach_ten": "Chị Lan", "khach_sdt": "0912345678",
        "khach_dia_chi": "giao ở cổng chợ Bến Thành",
        "items": [{"ten_san_pham": ten, "so_luong": so_luong}],
    }


@pytest.fixture
def len_don(monkeypatch):
    """Ghi đơn, giữ hàng, cổng ERP đều là đồ giả CÓ ĐẾM — thấy được chốt nào đã chạm."""
    from agent.erp import day_don, nha_may

    hop: dict = {"luu": [], "giu": [], "hoi_erp": [], "xoa": [], "giu_tra": (True, ""),
                 "ban_duoc": 50}

    class Cong:
        async def ton_kho(self, ma, bo_qua_cache=False):
            hop["hoi_erp"].append(ma)
            ton = hop["ban_duoc"]
            return None if ton is None else SimpleNamespace(ban_duoc=ton)

    async def luu(**kw):
        hop["luu"].append(kw)
        return {"row": {"id": uuid.uuid4(), "ma_don": "DH-GIA"}}

    async def giu(lines, ma_don):
        hop["giu"].append(lines)
        return hop["giu_tra"]

    async def execute(sql, *a):
        hop["xoa"].append(sql)

    async def khong_lam_gi(*a, **k):
        return None

    async def chinh_sach():
        return {}

    async def day(*a, **k):
        return SimpleNamespace(ket_cuc="tat", ly_do="")

    monkeypatch.setattr(nha_may, "cong", lambda: Cong())
    monkeypatch.setattr(tools, "_luu_don_moi", luu)
    monkeypatch.setattr(tools.kho, "giu_hang", giu)
    monkeypatch.setattr(tools.db, "execute", execute)
    monkeypatch.setattr(tools.db, "log_event", khong_lam_gi)
    monkeypatch.setattr(uy_quyen, "doc_chinh_sach", chinh_sach)
    monkeypatch.setattr(day_don, "day_don_da_luu", day)
    monkeypatch.setattr(settings, "nguong_tu_chot_vnd", 10**12)
    monkeypatch.setattr(settings, "erp_loai", "tep")
    return hop


# ══ 1 · Tên mơ hồ ═══════════════════════════════════════════════════════

def test_len_don_ten_mo_ho_KHONG_tao_don_va_tra_ung_vien(len_don):
    kq = chay(tools._tao_don_hang(_don("kem tẩy lông"), HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False
    assert len_don["luu"] == [] and len_don["giu"] == [], "tên mơ hồ mà vẫn ghi đơn/giữ hàng"
    assert kq["ung_vien"] == [
        {"ma": "KTL01", "ten": TOAN_THAN["ten"], "gia": 189000},
        {"ma": "KTL02", "ten": NHAY_CAM["ten"], "gia": 229000},
    ]
    assert "kem tẩy lông" in kq["ly_do"] and "hỏi lại" in kq["ly_do"].lower()
    # Model hỏi lại khách — KHÔNG phải ca phải đẩy cho người.
    assert not kq.get("can_chuyen_nhan_vien")


def test_len_don_mot_dong_mo_ho_thi_ca_don_khong_len(len_don):
    """Đơn hai dòng, dòng sau mơ hồ: không được lên "nửa đơn" với dòng đầu."""
    don = _don(NHAY_CAM["ten"])
    don["items"].append({"ten_san_pham": "kem tẩy lông", "so_luong": 1})
    kq = chay(tools._tao_don_hang(don, HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False and len(kq["ung_vien"]) == 2
    assert len_don["luu"] == []


def test_len_don_ten_khop_chinh_xac_thang_mon_chi_chua_no(len_don):
    kq = chay(tools._tao_don_hang(_don("kem tẩy lông", 2), TEN_NGAN_LA_CHUOI_CON, uuid.uuid4()))
    assert kq["tao_duoc"] is True, kq
    assert [(ln["ma"], ln["don_gia"], ln["so_luong"]) for ln in kq["items"]] == [("K1", 150000, 2)]
    assert kq["tong_tien"] == 300000


def test_len_don_ten_day_du_cua_tung_ung_vien_thi_len_dung_mon(len_don):
    """Vòng hỏi lại phải KHÉP được: model gọi lại bằng tên/mã trong `ung_vien`."""
    for khoa in ("ten", "ma"):
        kq = chay(tools._tao_don_hang(_don(NHAY_CAM[khoa]), HAI_MON_HOA, uuid.uuid4()))
        assert kq["tao_duoc"] is True and kq["items"][0]["ma"] == "KTL02", (khoa, kq)


def test_len_don_khong_co_trong_danh_muc_van_bao_nhu_cu(len_don):
    kq = chay(tools._tao_don_hang(_don("nước hoa"), HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False and "trong danh mục" in kq["ly_do"]
    assert "ung_vien" not in kq


def test_gui_anh_ten_mo_ho_khong_gui_va_tra_ung_vien():
    kq = chay(tools._gui_anh_san_pham({"ten_san_pham": "kem tẩy lông"}, HAI_MON_HOA, {}))
    assert kq["gui_duoc"] is False
    assert [u["ten"] for u in kq["ung_vien"]] == [TOAN_THAN["ten"], NHAY_CAM["ten"]]
    assert "hỏi lại" in kq["ly_do"].lower()


def test_gui_anh_ten_khop_chinh_xac_thang_mon_chi_chua_no(monkeypatch):
    da_hoi: list[str] = []

    def anh(ma):
        da_hoi.append(ma)
        return None                      # chưa có ảnh: đủ để biết món nào được chọn

    monkeypatch.setattr(tools, "_anh_san_pham", anh)
    kq = chay(tools._gui_anh_san_pham({"ten_san_pham": "kem tẩy lông"}, TEN_NGAN_LA_CHUOI_CON, {}))
    assert da_hoi == ["K1"]
    assert kq["gui_duoc"] is False and "Chưa có ảnh cho Kem tẩy lông." in kq["ly_do"]
    assert "ung_vien" not in kq


def test_gui_anh_khong_ro_mon_nao_van_hoi_lai_ten():
    kq = chay(tools._gui_anh_san_pham({"ten_san_pham": "nước hoa"}, HAI_MON_HOA, {}))
    assert kq["gui_duoc"] is False and "Hỏi lại tên" in kq["ly_do"]
    assert "ung_vien" not in kq


def test_tra_cuu_ten_mo_ho_o_diem_tuyet_doi_cung_hoi_lai():
    """Nhánh "tên mơ hồ" có từ trước nhưng chỉ xét điểm < 1.0 — đúng ca này lọt."""
    kq = chay(tools._tra_cuu_san_pham({"ten_san_pham": "kem tẩy lông"}, HAI_MON_HOA))
    # CHƯA chốt món nào, nhưng trả đủ tên + giá TỪNG ứng viên để agent hỏi
    # lại có căn cứ ("loại A giá X hay loại B giá Y").
    assert kq["tim_thay"] is False
    assert kq["ung_vien"] == [
        {"ma": TOAN_THAN["ma"], "ten": TOAN_THAN["ten"], "gia": TOAN_THAN["gia"]},
        {"ma": NHAY_CAM["ma"], "ten": NHAY_CAM["ten"], "gia": NHAY_CAM["gia"]}]
    assert kq["so_ung_vien"] == 2
    assert "không tự chọn" in kq["ghi_chu"]
    # Giá chỉ được nằm TRONG từng ứng viên. Một khoá `gia`/`ton_kho` ở tầng
    # trên là giá của riêng món đứng đầu — model sẽ đọc nó như đã tra xong.
    assert set(kq) == {"tim_thay", "ghi_chu", "ung_vien", "so_ung_vien"}


def test_tra_cuu_ten_khop_chinh_xac_thang_mon_chi_chua_no(monkeypatch):
    async def khong_co_lo(ma):
        return None

    monkeypatch.setattr(tools, "_han_dung", khong_co_lo)
    kq = chay(tools._tra_cuu_san_pham({"ten_san_pham": "kem tay long"}, TEN_NGAN_LA_CHUOI_CON))
    assert kq["tim_thay"] is True and kq["ma"] == "K1" and kq["gia"] == 150000


def test_len_don_mo_ho_van_la_du_lieu_that_de_model_hoi_lai_co_can_cu(len_don):
    """
    Câu hỏi lại sau `tao_don_hang` mơ hồ — "bên em có loại A giá X và loại B
    giá Y, chị lấy loại nào" — phải ĐI TỚI KHÁCH. Nó tới được vì kết quả mang
    tên và GIÁ THẬT từ danh mục và lưới tin cậy tính `tao_duoc: False` là dữ
    liệu hệ thống. Đổi hình dạng kết quả thành thứ lưới coi là "tra hụt"
    (`loi`, `bi_chan`, `tim_thay: False`, `so_luong: 0`) là khách vừa gật
    chốt đơn thì bị chuyển người chỉ vì một câu hỏi lại.

    (`tra_cuu_san_pham` mơ hồ thì KHÁC: nó giữ `tim_thay: False` của nhánh có
    từ trước nên không tính là dữ liệu thật — xem chú thích trong công cụ.)
    """
    kq = chay(tools._tao_don_hang(_don("kem tẩy lông"), HAI_MON_HOA, uuid.uuid4()))
    assert _co_du_lieu_that(kq) is True
    assert {u["gia"] for u in kq["ung_vien"]} == {189000, 229000}


def test_ung_vien_bi_chan_so_luong_va_noi_ro_tong(len_don):
    """Tên một chữ khớp nửa danh mục không được đổ cả danh mục vào ngữ cảnh model."""
    nhieu = [{"ma": f"S{i:02d}", "ten": f"Serum số {i}", "gia": 100000 + i} for i in range(20)]
    kq = chay(tools._tao_don_hang(_don("serum"), nhieu, uuid.uuid4()))
    assert kq["tao_duoc"] is False
    assert len(kq["ung_vien"]) == tools.UNG_VIEN_TOI_DA < 20
    assert kq["so_ung_vien"] == 20 and "20" in kq["ly_do"]


# ══ 2 · Số lượng ════════════════════════════════════════════════════════

@pytest.mark.parametrize("so_luong", [
    "hai chai", "", None, 0, -3, "-1", "0", 2.5, "2.5", True, [2], {"n": 2}, float("nan"),
])
def test_so_luong_khong_phai_so_nguyen_duong_thi_khong_len_don(len_don, so_luong):
    kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"], so_luong), HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False, f"{so_luong!r} mà vẫn lên đơn: {kq}"
    assert "số lượng" in kq["ly_do"].lower() and NHAY_CAM["ten"] in kq["ly_do"]
    assert len_don["luu"] == [] and len_don["giu"] == []


def test_thieu_han_khoa_so_luong_cung_khong_tu_dien_1(len_don):
    don = _don(NHAY_CAM["ten"])
    del don["items"][0]["so_luong"]
    kq = chay(tools._tao_don_hang(don, HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False and "số lượng" in kq["ly_do"].lower()
    assert len_don["luu"] == []


@pytest.mark.parametrize("so_luong,mong", [(3, 3), ("3", 3), (" 4 ", 4), (2.0, 2)])
def test_so_luong_nguyen_duong_viet_kieu_nao_cung_nhan(len_don, so_luong, mong):
    kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"], so_luong), HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is True and kq["items"][0]["so_luong"] == mong
    assert kq["tong_tien"] == 229000 * mong


# ══ 3 · Chốt tồn ở chế độ tệp ════════════════════════════════════════════

def test_tep_khong_hoi_so_tinh_trong_tep_ma_de_kho_quyet(len_don):
    """
    Món ghi 0 trong tệp (và cổng `tep` sẽ đáp 0) nhưng kho thật còn hàng:
    phải lên đơn được. Chốt là `kho.giu_hang` — khoá dòng, hết-hoặc-không.
    """
    len_don["ban_duoc"] = 0                          # con số tĩnh của tệp
    kq = chay(tools._tao_don_hang(_don(TOAN_THAN["ten"]), HAI_MON_HOA, uuid.uuid4()))
    assert len_don["hoi_erp"] == [], "chế độ tệp mà vẫn hỏi cổng = đọc số tĩnh trong tệp"
    assert kq["tao_duoc"] is True, kq
    assert [ln["ma"] for ln in len_don["giu"][0]] == ["KTL01"]


def test_tep_kho_bao_thieu_thi_don_bi_xoa_va_ly_do_toi_tay_model(len_don):
    """Bỏ cổng đọc KHÔNG được mở đường bán quá tồn: kho từ chối thì không có đơn."""
    len_don["giu_tra"] = (False, f"{TOAN_THAN['ten']} chỉ còn 1 sản phẩm, không đủ 3.")
    kq = chay(tools._tao_don_hang(_don(TOAN_THAN["ten"], 3), HAI_MON_HOA, uuid.uuid4()))
    assert kq == {"tao_duoc": False,
                  "ly_do": f"{TOAN_THAN['ten']} chỉ còn 1 sản phẩm, không đủ 3."}
    assert any("DELETE FROM orders" in s for s in len_don["xoa"])


# Từ lượt gộp KN05.2: ERPNext KHÔNG còn đi đường này (xem mục 4 bên dưới) —
# công cụ lên đơn của AI đóng trước khi hỏi tồn. Đường "ERP ngoài đọc tồn sống"
# của main vì thế chỉ còn chạy ở `odoo`; viết hoa/khoảng trắng vẫn phải nhận ra.
@pytest.mark.parametrize("loai", ["odoo", " Odoo "])
def test_erp_ngoai_van_doc_ton_song_truoc_khi_ghi(len_don, monkeypatch, loai):
    monkeypatch.setattr(settings, "erp_loai", loai)
    len_don["ban_duoc"] = 0
    kq = chay(tools._tao_don_hang(_don(TOAN_THAN["ten"]), HAI_MON_HOA, uuid.uuid4()))
    assert len_don["hoi_erp"] == ["KTL01"]
    assert kq["tao_duoc"] is False and "hết hàng" in kq["ly_do"]
    assert len_don["luu"] == [], "ERP báo hết mà vẫn ghi đơn"


def test_erp_ngoai_khong_tra_duoc_ton_van_chuyen_nguoi(len_don, monkeypatch):
    # `odoo` chứ không `erpnext`: ở ERPNext công cụ bị chặn TRƯỚC khi hỏi tồn và
    # cũng trả `can_chuyen_nhan_vien`, nên test này sẽ xanh mà không hề chạm
    # nhánh "cổng không trả được tồn" nó mang tên. `hoi_erp` chứng minh đã chạm.
    monkeypatch.setattr(settings, "erp_loai", "odoo")
    len_don["ban_duoc"] = None
    kq = chay(tools._tao_don_hang(_don(TOAN_THAN["ten"]), HAI_MON_HOA, uuid.uuid4()))
    assert len_don["hoi_erp"] == ["KTL01"]
    assert kq["tao_duoc"] is False and kq["can_chuyen_nhan_vien"] is True
    assert kq.get("ma_loi") != MA_CHAN_SINGLE_SOR
    assert len_don["luu"] == []


def test_loi_thu_cong_va_loi_AI_hoi_chung_mot_cho_ve_erp_ngoai(monkeypatch):
    """Hai bản sao của câu "đang dùng ERP ngoài?" thì sớm muộn một lối đọc tệp, một lối đọc kho."""
    import inspect

    from agent.commerce import thao_tac_don

    for loai, mong in [("tep", False), ("", False), (None, False), (" TEP ", False),
                       ("erpnext", True), ("odoo", True)]:
        monkeypatch.setattr(settings, "erp_loai", loai)
        assert thao_tac_don.dung_erp_ngoai() is mong, loai
    for ham in (tools._tao_don_hang, thao_tac_don._tinh_gia_va_kiem_ton_thu_cong):
        assert "dung_erp_ngoai()" in inspect.getsource(ham), ham.__name__


def test_can_cu_de_xuat_khong_khoe_da_doc_ton_khi_chua_doc():
    """
    Thẻ đề xuất ghi "Tồn kho đọc sống: đủ hàng" trong khi chế độ tệp không đọc
    gì là xanh giả ngay trước mắt người duyệt.
    """
    dong = [{"ten": "Kem A", "don_gia": 100000, "so_luong": 2}]

    def muc_ton(kiem_ton):
        (m,) = [n for n in tools._nguon_tao_don(dong, kiem_ton=kiem_ton)
                if "tồn kho" in n["ten"].lower() or "giữ hàng" in n["ten"].lower()]
        return (m["ten"] + " " + m["chi_tiet"]).lower()

    assert "đọc sống" in muc_ton("erp_song") and "đủ hàng" in muc_ton("erp_song")
    assert "đã giữ" in muc_ton("da_giu")
    chua = muc_ton("chua_kiem")
    assert "chưa kiểm" in chua and "đủ hàng" not in chua and "đọc sống" not in chua


def test_goi_y_o_che_do_tep_de_xuat_noi_that_la_chua_kiem_ton(len_don, monkeypatch):
    de_xuat: list[dict] = []

    async def tao_de_xuat(**kw):
        de_xuat.append(kw)
        return uuid.uuid4(), True

    async def con_bat(**kw):
        return None

    from agent.ai_agent import agent_bat

    monkeypatch.setattr(uy_quyen, "tao_de_xuat", tao_de_xuat)
    monkeypatch.setattr(agent_bat, "bao_dam_ai_con_bat", con_bat)
    quyet = uy_quyen.QuyetDinh("tao_don", "goi_y", "tu_dong", "Chế độ AI đang là Gợi ý")
    for loai, mong in (("tep", "chưa kiểm"), ("odoo", "đọc sống")):
        de_xuat.clear()
        monkeypatch.setattr(settings, "erp_loai", loai)
        kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"]), HAI_MON_HOA, uuid.uuid4(), quyet))
        assert kq.get("da_de_xuat") is True, kq
        nguon = " | ".join(f"{n['ten']} {n['chi_tiet']}" for n in de_xuat[0]["can_cu"]["nguon"])
        assert mong in nguon.lower(), (loai, nguon)
    assert len_don["luu"] == [] and len_don["giu"] == []


# ══ 4 · ERPNext là nguồn duy nhất: công cụ lên đơn của AI ĐÓNG ═══════════
#
# Quyết định của chủ dự án ở lượt gộp KN05.2: kho PostgreSQL là mặc định; khi
# cửa hàng dùng ERPNext thì đơn phải đi qua báo giá + lệnh bền mà AI chưa được
# nối vào. Đường cũ (giữ hàng ở bảng `ton_kho`, chốt bằng một cờ xác nhận) vì
# thế phải đóng TRƯỚC mọi chốt khác — và đóng thì phải có người nhận việc.


def _khong_cham_gi(hop: dict) -> None:
    assert hop["hoi_erp"] == [], "đã bị chặn mà vẫn gọi ERP hỏi tồn"
    assert hop["luu"] == [], "đã bị chặn mà vẫn ghi đơn"
    assert hop["giu"] == [], "đã bị chặn mà vẫn trừ kho PostgreSQL"
    assert hop["xoa"] == [], "đã bị chặn mà vẫn chạy SQL trên bảng đơn"


@pytest.mark.parametrize("loai", ["erpnext", " ERPNext "])
def test_erpnext_ai_khong_len_don_va_phai_chuyen_nguoi(len_don, monkeypatch, loai):
    monkeypatch.setattr(settings, "erp_loai", loai)
    kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"]), HAI_MON_HOA, uuid.uuid4()))
    assert kq["tao_duoc"] is False and kq["bi_chan"] is True
    assert kq["ma_loi"] == MA_CHAN_SINGLE_SOR
    _khong_cham_gi(len_don)
    # Chặn mà không ai nhận là hỏng im lặng: khách vừa gật chốt, đơn không có,
    # hội thoại không tới tay ai. Cờ này là thứ vòng công cụ trong `agent.py`
    # đọc để chuyển người THẬT (lưới `cong_cu_yeu_cau`) — không trông vào việc
    # model nghe lời `ghi_chu_cho_agent`.
    assert kq["can_chuyen_nhan_vien"] is True
    assert "KHÔNG nói đã chốt" in kq["ghi_chu_cho_agent"]
    # Và lý do chặn không được tính là "đã tra ra số liệu" để nâng độ tin cậy.
    assert _co_du_lieu_that(kq) is False


def test_erpnext_chan_ca_khi_khach_chua_xac_nhan_va_ca_duong_thi_hanh(len_don, monkeypatch):
    """
    Chốt đứng ĐẦU hàm: không được có lối nào lọt xuống giữ hàng PostgreSQL —
    kể cả đường thi hành đề xuất đã duyệt (`ep_da_chot`), thứ bỏ qua ngưỡng.
    """
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    chua_gat = _don(NHAY_CAM["ten"])
    chua_gat["khach_da_xac_nhan"] = False
    for kq in (
        chay(tools._tao_don_hang(chua_gat, HAI_MON_HOA, uuid.uuid4())),
        chay(tools._tao_don_hang(_don(NHAY_CAM["ten"]), HAI_MON_HOA, uuid.uuid4(),
                                 ep_da_chot=True, nguon_thuc_thi="phe_duyet_de_xuat_ai")),
    ):
        assert kq["ma_loi"] == MA_CHAN_SINGLE_SOR and kq["can_chuyen_nhan_vien"] is True, kq
    _khong_cham_gi(len_don)


def test_erpnext_che_do_goi_y_khong_tao_de_xuat_len_don(len_don, monkeypatch):
    """
    Đề xuất "lên đơn" ở ERPNext là thẻ không ai thi hành được (đường thi hành
    cũng bị khoá): tạo ra nó là hứa với người duyệt một nút Duyệt chết.
    """
    de_xuat: list[dict] = []

    async def tao_de_xuat(**kw):
        de_xuat.append(kw)
        return uuid.uuid4(), True

    monkeypatch.setattr(uy_quyen, "tao_de_xuat", tao_de_xuat)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    quyet = uy_quyen.QuyetDinh("tao_don", "goi_y", "tu_dong", "Chế độ AI đang là Gợi ý")
    kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"]), HAI_MON_HOA, uuid.uuid4(), quyet))
    assert kq["ma_loi"] == MA_CHAN_SINGLE_SOR and kq["can_chuyen_nhan_vien"] is True
    assert not kq.get("da_de_xuat") and de_xuat == []
    _khong_cham_gi(len_don)


def test_chot_single_sor_khong_lan_sang_che_do_mac_dinh(len_don, monkeypatch):
    """Chiều ngược: `tep`/`odoo` không được dính chốt của ERPNext."""
    for loai in ("tep", "odoo", "", None):
        monkeypatch.setattr(settings, "erp_loai", loai)
        assert tools._chan_tao_don_single_sor() is None, loai
        kq = chay(tools._tao_don_hang(_don(NHAY_CAM["ten"]), HAI_MON_HOA, uuid.uuid4()))
        assert kq["tao_duoc"] is True and "ma_loi" not in kq, (loai, kq)

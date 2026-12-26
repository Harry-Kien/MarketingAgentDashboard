"""
Tách chữ từ tệp tải lên kho tri thức: .docx, .pdf, .xlsx, .txt, .md.

Điều phải canh không phải "đọc được chữ" mà là "đọc THIẾU thì có ai biết
không". Một trang quét ảnh, một công thức Excel chưa tính, một bảng giá lẫn
trong tài liệu — cái nào im lặng cũng thành agent trả lời thiếu căn cứ hoặc
báo giá cũ, và không ai lần ra nguyên nhân là cái tệp hôm ấy.
"""
from __future__ import annotations

import io
import time
import unicodedata
import zipfile
from datetime import datetime

import openpyxl
import pytest

from agent.tri_thuc import tach_tep
from agent.tri_thuc.tach_tep import LoiTep, tach

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DOAN_DAI = "Khách được đổi trả trong bảy ngày kể từ khi nhận hàng nếu sản phẩm còn nguyên tem."


def _docx(than: str, them: dict[str, bytes] | None = None, dau: str = "") -> bytes:
    ra = io.BytesIO()
    with zipfile.ZipFile(ra, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8"?>{dau}<w:document xmlns:w="{W}" '
                   'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
                   f"<w:body>{than}</w:body></w:document>")
        for ten, nd in (them or {}).items():
            z.writestr(ten, nd)
    return ra.getvalue()


def _p(chu: str) -> str:
    return f"<w:p><w:r><w:t>{chu}</w:t></w:r></w:p>"


def _xlsx(*trang: tuple[str, list[list]], sua=None) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for ten, hang in trang:
        ws = wb.create_sheet(ten)
        for h in hang:
            ws.append(h)
    if sua:
        sua(wb)
    ra = io.BytesIO()
    wb.save(ra)
    return ra.getvalue()


def _pdf(*trang: list[str]) -> bytes:
    """PDF tối giản viết tay; trang rỗng = trang không có lớp chữ (như ảnh quét)."""
    vat: list[bytes] = []
    n = len(trang)
    con = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    vat.append(b"<</Type/Catalog/Pages 2 0 R>>")
    vat.append(f"<</Type/Pages/Count {n}/Kids[{con}]>>".encode())
    vat.append(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    for i, dong in enumerate(trang):
        vat.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents {5 + 2 * i} 0 R"
                   "/Resources<</Font<</F1 3 0 R>>>>>>".encode())
        nd = ("BT /F1 12 Tf 14 TL 50 800 Td " + " ".join(f"({d}) Tj T*" for d in dong) + " ET"
              if dong else "").encode()
        vat.append(b"<</Length %d>>stream\n%s\nendstream" % (len(nd), nd))
    ra = io.BytesIO(b"")
    ra.write(b"%PDF-1.4\n")
    cho = []
    for i, v in enumerate(vat, 1):
        cho.append(ra.tell())
        ra.write(b"%d 0 obj%s\nendobj\n" % (i, v))
    x = ra.tell()
    ra.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(vat) + 1))
    for c in cho:
        ra.write(b"%010d 00000 n \n" % c)
    ra.write(b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(vat) + 1, x))
    return ra.getvalue()


# ---------------- Word ----------------

def _bang(*hang: list[str]) -> str:
    return "<w:tbl>" + "".join(
        "<w:tr>" + "".join(f"<w:tc>{_p(o)}</w:tc>" for o in h) + "</w:tr>" for h in hang) + "</w:tbl>"


def test_docx_giu_thu_tu_doan_van_va_bang():
    bang = _bang(["Loại da", "Cách dùng", "Lưu ý"], ["Da dầu", "Ngày hai lần", "Tránh mắt"])
    kq = tach("huong-dan.docx", _docx(_p("Mở đầu tài liệu") + bang + _p(DOAN_DAI)))
    # Mỗi hàng tự đứng được khi bị cắt rời: mang theo tên cột.
    assert "Loại da: Da dầu\nCách dùng: Ngày hai lần\nLưu ý: Tránh mắt" in kq.van_ban
    assert kq.van_ban.index("Mở đầu") < kq.van_ban.index("Da dầu") < kq.van_ban.index("đổi trả")


def test_docx_bang_hai_cot_khong_coi_hang_dau_la_tieu_de():
    """"Giờ mở cửa | 8h-21h" không có hàng tiêu đề; gán nhầm là dòng sau thành "Giờ mở cửa: Địa chỉ"."""
    kq = tach("a.docx", _docx(_bang(["Giờ mở cửa", "8h đến 21h"], ["Địa chỉ", "Số 12 Lê Lợi"])))
    assert "Giờ mở cửa: 8h đến 21h" in kq.van_ban
    assert "Địa chỉ: Số 12 Lê Lợi" in kq.van_ban


def test_docx_bang_long_nhau_khong_lap_chu():
    trong = _bang(["Bước một", "Làm sạch"])
    ngoai = f"<w:tbl><w:tr><w:tc>{_p('Quy trình dưỡng da')}</w:tc><w:tc>{trong}</w:tc></w:tr></w:tbl>"
    assert tach("a.docx", _docx(ngoai)).van_ban.count("Làm sạch") == 1


def test_docx_doc_ca_chu_trong_o_noi_dung_va_lien_ket():
    """Content control (`w:sdt`) là nơi mẫu Word đặt chữ — bỏ qua là mất im lặng."""
    than = ("<w:sdt><w:sdtContent>" + _p("Chữ trong ô nội dung") + "</w:sdtContent></w:sdt>"
            "<w:p><w:hyperlink><w:r><w:t>chữ trong liên kết</w:t></w:r></w:hyperlink></w:p>")
    kq = tach("a.docx", _docx(than))
    assert "Chữ trong ô nội dung" in kq.van_ban
    assert "chữ trong liên kết" in kq.van_ban


def test_docx_khong_lay_chu_da_xoa_va_khong_lap_hop_chu():
    than = ("<w:p><w:del><w:r><w:delText>điều khoản đã bỏ</w:delText></w:r></w:del>"
            "<w:r><w:t>Điều khoản mới đang áp dụng</w:t></w:r></w:p>"
            "<w:p><mc:AlternateContent><mc:Choice><w:r><w:t>Hộp chữ cuối trang</w:t></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:t>Hộp chữ cuối trang</w:t></w:r></mc:Fallback></mc:AlternateContent></w:p>")
    kq = tach("a.docx", _docx(than))
    assert "đã bỏ" not in kq.van_ban
    assert kq.van_ban.count("Hộp chữ cuối trang") == 1


def test_docx_co_anh_thi_noi_ra_la_chu_trong_anh_khong_doc_duoc():
    kq = tach("a.docx", _docx(_p(DOAN_DAI), {"word/media/image1.png": b"x"}))
    assert any("1 ảnh" in c for c in kq.canh_bao)


def test_docx_phong_chu_tcvn3_thi_canh_bao():
    """Tệp Word cũ dùng .VnTime: mã ký tự là Latin-1, đọc ra "®æi tr¶ hµng"."""
    kq = tach("a.docx", _docx(_p("ChÝnh s¸ch ®æi tr¶ hµng cña c«ng ty ¸p dông cho mäi kh¸ch hµng")))
    assert any("phông chữ cũ" in c for c in kq.canh_bao)
    assert not tach("b.docx", _docx(_p(DOAN_DAI))).canh_bao


# ---------------- Tệp độc hại / hỏng ----------------

def test_docx_thuc_the_xml_bi_tu_choi():
    dau = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
    with pytest.raises(LoiTep):
        tach("a.docx", _docx("<w:p><w:r><w:t>&a;</w:t></w:r></w:p>", dau=dau))


@pytest.mark.parametrize("ten", ["a.docx", "a.xlsx"])
def test_bom_nen_bi_tu_choi_truoc_khi_giai_nen(ten, monkeypatch):
    monkeypatch.setattr(tach_tep, "GIAI_NEN_TOI_DA", 1_000_000)
    with pytest.raises(LoiTep, match="giải nén"):
        tach(ten, _docx(_p("a"), {"word/to.bin": b"0" * 2_000_000}))


@pytest.mark.parametrize("ten", ["a.docx", "a.xlsx", "a.pdf"])
def test_tep_hong_hoac_sai_duoi_bao_loi_doc_duoc(ten):
    with pytest.raises(LoiTep) as e:
        tach(ten, b"khong phai tep that " * 20)
    assert "Traceback" not in str(e.value)


@pytest.mark.parametrize("ten,goi_y", [("a.doc", ".docx"), ("a.xls", ".xlsx"), ("a.exe", "Chỉ nhận"), ("a", "Chỉ nhận")])
def test_dinh_dang_khong_nhan_thi_chi_cach_di_tiep(ten, goi_y):
    with pytest.raises(LoiTep, match=goi_y):
        tach(ten, b"x" * 100)


def test_tep_rong_va_tep_khong_du_chu_bi_tu_choi():
    with pytest.raises(LoiTep):
        tach("a.txt", b"")
    with pytest.raises(LoiTep):
        tach("a.docx", _docx(_p("ngắn")))


# ---------------- PDF ----------------

def test_pdf_doc_duoc_chu_va_noi_dong_bi_xuong_hang():
    kq = tach("a.pdf", _pdf(["Chinh sach doi tra ap dung cho moi", "khach hang mua tai cua hang.", "Muc hai bat dau o day."]))
    assert "cho moi khach hang mua tai cua hang." in kq.van_ban
    assert "\n\nMuc hai" in kq.van_ban
    assert kq.canh_bao == []


def test_pdf_toan_anh_quet_bi_tu_choi_chu_khong_nap_rong():
    with pytest.raises(LoiTep, match="ảnh quét"):
        tach("a.pdf", _pdf([], []))


def test_pdf_co_trang_khong_chu_thi_neu_dich_danh_trang():
    kq = tach("a.pdf", _pdf(["Trang nay co chu de doc duoc day du."], [], ["Trang ba cung co chu."]))
    assert any("trang 2" in c.lower() for c in kq.canh_bao)


def test_pdf_co_mat_khau_bi_tu_choi():
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(io.BytesIO(_pdf(["Noi dung bi mat khong ai doc duoc"]))))
    w.encrypt("bimat", algorithm="AES-256")
    ra = io.BytesIO()
    w.write(ra)
    with pytest.raises(LoiTep, match="mật khẩu"):
        tach("a.pdf", ra.getvalue())


# ---------------- Excel ----------------

def test_xlsx_bo_cot_gia_ton_va_liet_ke_da_bo():
    kq = tach("a.xlsx", _xlsx(("Sản phẩm", [
        ["Mã SP", "Tên", "Giá bán", "Tồn kho", "Hạn dùng (tháng)"],
        ["SR01", "Serum cấp ẩm", 350000, 12, 24.0],
    ])))
    assert "Tên: Serum cấp ẩm" in kq.van_ban
    assert "Hạn dùng (tháng): 24" in kq.van_ban and "24.0" not in kq.van_ban
    assert "350000" not in kq.van_ban
    assert any("Giá bán" in c and "Tồn kho" in c for c in kq.canh_bao)
    assert kq.item_codes == ["SR01"]


def test_xlsx_hang_tieu_de_khong_nam_dau_trang():
    """Bảng tự kẻ hay có tên cửa hàng ở trên; lấy nhầm nó làm tiêu đề là mọi cột mất tên."""
    kq = tach("a.xlsx", _xlsx(("T", [
        ["CỬA HÀNG BLANICA"], [], ["Loại da", "Cách dùng"], ["Da khô", "Thoa buổi tối"],
    ])))
    assert "Loại da: Da khô\nCách dùng: Thoa buổi tối" in kq.van_ban
    assert "CỬA HÀNG BLANICA" in kq.van_ban


def test_xlsx_ngay_va_phan_tram_hien_nhu_nguoi_doc_thay():
    def sua(wb):
        wb["T"]["C2"].number_format = "0%"

    kq = tach("a.xlsx", _xlsx(("T", [
        ["Hoạt chất", "Ngày thử", "Nồng độ"], ["Niacinamide", datetime(2026, 3, 9), 0.05]]), sua=sua))
    assert "Ngày thử: 09/03/2026" in kq.van_ban
    assert "Nồng độ: 5%" in kq.van_ban


def test_xlsx_cong_thuc_chua_tinh_va_trang_an_duoc_noi_ra():
    def sua(wb):
        wb["Ẩn"].sheet_state = "hidden"

    kq = tach("a.xlsx", _xlsx(
        ("T", [["Tên", "Ghi chú"], ["Serum cấp ẩm cho da khô", "=A2"]]),
        ("Ẩn", [["Tên", "Ghi chú"], ["giá vốn nội bộ", "x"]]), sua=sua))
    assert "giá vốn nội bộ" not in kq.van_ban
    assert any("công thức" in c for c in kq.canh_bao)
    assert any("ẩn" in c.lower() and "Ẩn" in c for c in kq.canh_bao)


# ---------------- Văn bản ----------------

def test_txt_utf8_bom_va_chuan_hoa_dau():
    """PDF và máy Mac tách dấu rời (NFD); để nguyên thì tìm theo từ khoá không khớp."""
    nfd = unicodedata.normalize("NFD", DOAN_DAI)
    kq = tach("a.txt", b"\xef\xbb\xbf" + nfd.encode())
    assert kq.van_ban == DOAN_DAI


def test_txt_khong_phai_utf8_bi_tu_choi_thay_vi_nap_chu_hong():
    with pytest.raises(LoiTep, match="UTF-8"):
        tach("a.txt", "Chính sách đổi trả".encode("cp1258", "replace") * 5)


# ---------------- Chung ----------------

def test_dong_gia_trong_van_ban_duoc_giu_nhung_canh_bao():
    """"Miễn phí ship đơn từ 500.000đ" là chính sách thật — bỏ im lặng là mất
    chính sách; giữ im lặng là giá cũ thành căn cứ. Nên: giữ, và nói ra."""
    kq = tach("a.txt", (DOAN_DAI + "\n\nMiễn phí giao hàng cho đơn từ 500.000đ.").encode())
    assert "500.000đ" in kq.van_ban
    assert any("500.000đ" in c for c in kq.canh_bao)


def test_danh_gia_khong_bi_canh_bao_nham_la_gia():
    """Cảnh báo thừa nhiều thì người ta thôi đọc, kể cả cái đúng."""
    assert tach("a.txt", (DOAN_DAI + "\n\n2. Đánh giá làn da trước khi dùng.").encode()).canh_bao == []


def test_doan_qua_dai_duoc_cat_de_khong_bi_embedding_bo_duoi():
    """Một đoạn 9.000 ký tự không dòng trống từng thành MỘT chunk, và model
    embedding lặng lẽ bỏ phần quá hạn token. Bộ tách tệp cắt trước; từ
    26.12.2026 `rag.chunk_text` cũng tự cắt (xem `test_chia_doan.py`)."""
    kq = tach("a.txt", (DOAN_DAI + " ").encode() * 120)
    doan = kq.van_ban.split("\n\n")
    assert max(map(len, doan)) <= tach_tep.DOAN_TOI_DA
    assert " ".join(doan).split() == ((DOAN_DAI + " ") * 120).split()


def test_qua_nhieu_chu_bi_tu_choi_chu_khong_cat_cut(monkeypatch):
    monkeypatch.setattr(tach_tep, "KY_TU_TOI_DA", 200)
    with pytest.raises(LoiTep, match="chia"):
        tach("a.txt", (DOAN_DAI * 5).encode())


def test_ten_tai_lieu_lay_tu_ten_tep_khong_mang_duong_dan():
    kq = tach("..\\..\\C/Chính_sách đổi trả.txt", DOAN_DAI.encode())
    assert kq.ten == "Chính sách đổi trả"


# ---------------- Tiến trình con ----------------

def test_tien_trinh_con_tra_dung_ket_qua_va_loi():
    kq = tach_tep.tach_rieng("Đổi trả.txt", DOAN_DAI.encode())
    assert (kq.ten, kq.van_ban) == ("Đổi trả", DOAN_DAI)
    with pytest.raises(LoiTep, match=".docx"):
        tach_tep.tach_rieng("a.doc", b"x" * 50)


def test_tien_trinh_con_khong_mang_bi_mat(monkeypatch):
    """Tệp lạ khai thác được thư viện đọc thì cũng không đọc được khoá nào."""
    monkeypatch.setenv("CREDENTIAL_MASTER_KEYS", "bi-mat-thu")
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    assert not {"CREDENTIAL_MASTER_KEYS", "DATABASE_URL"} & set(tach_tep.moi_truong_con())


def test_tep_lam_treo_bi_dung_dung_han(monkeypatch):
    monkeypatch.setattr(tach_tep, "HAN_GIAY", 1)
    monkeypatch.setattr(tach_tep, "LENH_CON", ("-c", "import time; time.sleep(60)"))
    t0 = time.monotonic()
    with pytest.raises(LoiTep, match="quá lâu"):
        tach_tep.tach_rieng("a.txt", DOAN_DAI.encode())
    assert time.monotonic() - t0 < 15

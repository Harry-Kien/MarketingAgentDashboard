"""
`rag.chunk_text` phải tự cắt đoạn dài — trên MỌI đường nạp, không riêng tải tệp.

Trước đây hàm chỉ cắt ở dòng trống. Đường tải tệp tự cắt trước
(`tach_tep._cat_doan`), nhưng dán tay vào form và đồng bộ Google thì đi thẳng
tới đây. Nhân viên dán chính sách 5.500 ký tự, mỗi mục một dòng, không dòng
trống nào -> MỘT đoạn 5.500 ký tự: công cụ tìm tri thức chỉ trả phần đầu, cả
khối vào ngữ cảnh mỗi lượt khớp, và một vector cho cả tài liệu làm điểm khớp
loãng. Không lỗi, không cảnh báo — tài liệu vẫn hiện "đã xuất bản".

Không gọi API, không cần CSDL.
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from agent.tri_thuc import rag, tach_tep

ROOT = Path(__file__).resolve().parents[3]
SIZE = 900
OVERLAP = 150
# Trần của MỘT chunk khi có gối: đuôi chunk trước + dòng trống + một đoạn ≤ size.
# Văn bản tách tốt bằng dòng trống xưa nay vẫn chạm trần này; đoạn dài bị cắt
# cũng không được vượt nó.
TRAN_CO_GOI = SIZE + OVERLAP + 2


def _ban_cu(text: str, size: int = SIZE, overlap: int = OVERLAP) -> list[str]:
    """Nguyên văn `chunk_text` trước khi sửa — mốc so cho văn bản đã tách tốt."""
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                chunks.append(cur)
            cur = (cur[-overlap:] + "\n\n" + p) if cur and overlap else p
    if cur:
        chunks.append(cur)
    return chunks or [text[:size]]


def _chinh_sach_xuong_dong_don() -> str:
    """~5.500 ký tự, mỗi mục một dòng, KHÔNG dòng trống — đúng thứ nhân viên dán."""
    dong = [
        f"{i}. Mục {i}: khách được đổi trả trong bảy ngày kể từ khi nhận hàng nếu còn nguyên tem"
        for i in range(1, 66)
    ]
    van_ban = "\n".join(dong)
    assert 5400 <= len(van_ban) <= 5700 and "\n\n" not in van_ban
    return van_ban


def _bo_trang(s: str) -> str:
    return "".join(s.split())


# =====================================================================
#  Đoạn dài hơn ngưỡng phải bị cắt, và không mất chữ nào
# =====================================================================

def test_van_ban_xuong_dong_don_khong_thanh_mot_doan_khong_lo():
    van_ban = _chinh_sach_xuong_dong_don()

    doan = rag.chunk_text(van_ban, overlap=0)

    assert len(doan) > 1
    assert max(map(len, doan)) <= SIZE
    # Cắt Ở xuống dòng: mỗi mục còn nguyên một dòng, đủ và đúng thứ tự.
    assert [d for khuc in doan for d in khuc.split("\n") if d] == van_ban.split("\n")


def test_duong_mac_dinh_cua_save_draft_cung_duoc_cat_va_khong_mat_muc_nao():
    """`save_draft` gọi `chunk_text(text)` với gối mặc định — đo đúng lời gọi ấy."""
    van_ban = _chinh_sach_xuong_dong_don()

    doan = rag.chunk_text(van_ban)

    assert len(doan) > 1
    assert max(map(len, doan)) <= TRAN_CO_GOI
    for muc in van_ban.split("\n"):
        assert any(muc in khuc for khuc in doan), muc


def test_cat_o_het_cau_khi_khong_co_xuong_dong():
    van_ban = " ".join(f"Câu số {i} nói về một điều khoản đổi trả của cửa hàng." for i in range(120))
    assert len(van_ban) > 5 * SIZE and "\n" not in van_ban

    doan = rag.chunk_text(van_ban, overlap=0)

    assert max(map(len, doan)) <= SIZE
    assert all(khuc.endswith(".") for khuc in doan), "có đoạn bị cắt giữa câu"
    assert " ".join(doan).split() == van_ban.split()


def test_mot_dong_khong_dau_cau_van_cat_duoc_o_khoang_trang():
    van_ban = " ".join(f"tu{i}" for i in range(900))
    assert len(van_ban) > 4 * SIZE

    doan = rag.chunk_text(van_ban, overlap=0)

    assert len(doan) > 1 and max(map(len, doan)) <= SIZE
    assert " ".join(doan).split() == van_ban.split(), "cắt giữa từ hoặc mất từ"


def test_mot_khoi_khong_khoang_trang_van_bi_cat_cung_va_du_ky_tu():
    """Bảng mã, URL dài, chữ dán từ PDF mất khoảng trắng: không có chỗ nào đẹp
    để cắt thì vẫn phải cắt — còn hơn để nguyên một chunk quá hạn token."""
    van_ban = "".join(chr(ord("a") + i % 26) for i in range(2500))

    doan = rag.chunk_text(van_ban, overlap=0)

    assert [len(k) for k in doan] == [SIZE, SIZE, 700]
    assert "".join(doan) == van_ban


@pytest.mark.parametrize("overlap", [0, OVERLAP])
def test_doan_dai_nam_giua_cac_doan_binh_thuong_khong_mat_chu(overlap: int):
    dai = _chinh_sach_xuong_dong_don()
    van_ban = f"Mở đầu ngắn.\n\n{dai}\n\nKết thúc ngắn."

    doan = rag.chunk_text(van_ban, overlap=overlap)

    assert max(map(len, doan)) <= (TRAN_CO_GOI if overlap else SIZE)
    assert "Mở đầu ngắn." in doan[0] and "Kết thúc ngắn." in doan[-1]
    for muc in dai.split("\n"):
        assert any(muc in khuc for khuc in doan), muc
    if not overlap:
        assert _bo_trang("".join(doan)) == _bo_trang(van_ban)


# =====================================================================
#  \r\n — tệp và bản dán từ Windows
# =====================================================================

def test_crlf_tach_dung_nhu_lf():
    """`"\\r\\n\\r\\n".split("\\n\\n")` không tách gì cả: tài liệu có dòng trống
    đàng hoàng vẫn thành một đoạn, chỉ vì nó đi qua một máy Windows."""
    lf = "\n\n".join(f"Đoạn {i}: " + "nội dung chính sách " * 20 for i in range(8))
    crlf = lf.replace("\n", "\r\n")

    assert rag.chunk_text(crlf) == rag.chunk_text(lf)
    assert len(rag.chunk_text(crlf)) > 1


def test_crlf_xuong_dong_don_van_cat_duoc_va_khong_con_cr():
    van_ban = _chinh_sach_xuong_dong_don()

    doan = rag.chunk_text(van_ban.replace("\n", "\r\n"), overlap=0)

    assert doan == rag.chunk_text(van_ban, overlap=0)
    assert not any("\r" in khuc for khuc in doan)


# =====================================================================
#  Văn bản đang tách tốt: KHÔNG ĐƯỢC ĐỔI
# =====================================================================

def test_van_ban_ngan_khong_doi():
    assert rag.chunk_text("Đổi trả trong bảy ngày.") == ["Đổi trả trong bảy ngày."]
    assert rag.chunk_text("Dòng một\nDòng hai") == ["Dòng một\nDòng hai"]
    assert rag.chunk_text("Đoạn một.\n\nĐoạn hai.") == ["Đoạn một.\n\nĐoạn hai."]


def test_van_ban_trong_van_tra_mot_phan_tu_nhu_cu():
    """`embed([])` rồi `zip(strict=True)` là chỗ khác nổ; hàm này giữ lời cũ."""
    assert rag.chunk_text("") == _ban_cu("") == [""]
    assert rag.chunk_text("  \n\n ") == _ban_cu("  \n\n ")


@pytest.mark.parametrize("overlap", [0, OVERLAP])
def test_van_ban_tach_tot_bang_dong_trong_cho_dung_ket_qua_cu(overlap: int):
    """Mọi đoạn ≤ ngưỡng thì kết quả phải khớp TỪNG KÝ TỰ với bản trước khi sửa,
    kể cả phần gối giữa hai chunk — nạp lại kho không được sinh phiên bản khác."""
    van_ban = "\n\n".join(
        f"Điều {i}. " + f"Nội dung điều {i} của chính sách. " * (3 + i % 9) for i in range(40)
    ) + "\n\n" + "x" * SIZE          # đúng bằng ngưỡng: vẫn KHÔNG bị cắt
    assert max(len(p) for p in van_ban.split("\n\n")) <= SIZE

    assert rag.chunk_text(van_ban, overlap=overlap) == _ban_cu(van_ban, overlap=overlap)
    assert len(rag.chunk_text(van_ban, overlap=overlap)) > 3


def test_kho_tri_thuc_mau_chia_doan_y_nhu_truoc():
    """Tài liệu thật của kho: sửa hàm này mà đổi cách chia chúng thì lần nạp lại
    kế tiếp sinh vector khác cho cả kho mà không ai chủ ý."""
    da_so = 0
    for ten in ("knowledge", "knowledge.example"):
        for tep in sorted((ROOT / "data" / ten).glob("*.md")):
            van_ban = tep.read_text(encoding="utf-8")
            if "\r" in van_ban or max(len(p.strip()) for p in van_ban.split("\n\n")) > SIZE:
                continue
            assert rag.chunk_text(van_ban) == _ban_cu(van_ban), tep.name
            da_so += 1
    assert da_so >= 5, "không so được tệp nào — test này đang xanh giả"


# =====================================================================
#  Hai bản của cùng một phép cắt không được lệch nhau
# =====================================================================

def test_nguong_va_cach_cat_khop_voi_duong_tai_tep():
    """`tach_tep` không import được `rag` (nó chạy ở tiến trình con không có
    CSDL), nên phép cắt đoạn dài tồn tại ở HAI nơi. Lệch nhau thì cùng một văn
    bản cho hai bộ chunk khác nhau tuỳ người ta tải tệp hay dán tay."""
    mac_dinh = inspect.signature(rag.chunk_text).parameters["size"].default
    assert mac_dinh == tach_tep.DOAN_TOI_DA == SIZE

    mau = [
        _chinh_sach_xuong_dong_don(),
        " ".join(f"Câu số {i} nói về một điều khoản đổi trả của cửa hàng." for i in range(120)),
        " ".join(f"tu{i}" for i in range(900)),
        "a" * 2500,
        "Ngắn thôi.",
        "Đầu dòng\n" + "chữ " * 400 + "hết câu. " + "tiếp " * 300,
    ]
    for doan in mau:
        assert list(rag._cat_doan_dai(doan, SIZE)) == list(tach_tep._cat_doan(doan)), doan[:40]


def test_nguong_khong_duong_khong_lam_treo():
    """Cắt 0 ký tự mỗi vòng là vòng lặp vô tận — treo cả lượt nạp, không lỗi."""
    assert list(rag._cat_doan_dai("abc def", 0)) == ["abc def"]

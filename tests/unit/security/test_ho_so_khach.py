"""
Kiểm thử trí nhớ về khách hàng. Không gọi API model.

Trí nhớ là ranh giới giữa chatbot và agent, nhưng nó cũng là chỗ dễ tạo ra
hai loại hỏng nghiêm trọng:

  1. BỊA — ghi vào hồ sơ điều khách chưa từng nói, rồi lần sau tư vấn dựa
     trên đó. Tệ hơn quên, vì khách không biết hệ thống đang tin điều gì.
  2. KHO DỮ LIỆU NGOÀI TẦM KIỂM SOÁT — xây trí nhớ mà quên đường xoá thì
     yêu cầu xoá theo Nghị định 13/2023 chỉ dọn được một nửa.

Bộ này canh cả hai.
"""
from __future__ import annotations

import asyncio
import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from agent.security import du_lieu_ca_nhan  # noqa: E402
from agent.customers import ho_so_khach as hs  # noqa: E402


# =====================================================================
#  Không được bịa
# =====================================================================

def test_khong_goi_model_de_trich_xuat():
    """
    Cách thường thấy là gọi thêm một lượt model "trích xuất thông tin khách
    hàng". Cách đó tốn tiền mỗi lượt VÀ bịa được. Ở đây mọi mẩu phải suy ra
    từ việc đã xảy ra hoặc từ chính chữ khách gõ.
    """
    src = inspect.getsource(hs)
    for cam in ("llm.complete", "import llm", "from .llm", "from ..core import llm"):
        assert cam not in src, f"trí nhớ đang gọi model: {cam!r} — nguồn bịa"


def test_moi_mau_deu_co_nguon_goc():
    """Không có mẩu nào được phép vô danh — phải truy được nó từ đâu ra."""
    src = inspect.getsource(hs.ghi)
    assert '"nguon": nguon' in src
    assert "if nguon not in NGUON" in src, "nguồn lạ phải bị quy về mặc định"


def test_tu_khoa_loai_da_lay_tu_catalog_khong_go_tay():
    """
    Gõ tay danh sách loại da ở đây thì thêm một loại vào danh mục phải sửa
    hai chỗ, và chỗ thứ hai sẽ bị quên.
    """
    tu = asyncio.run(hs._tu_khoa_loai_da())
    assert "da dầu" in tu and "da nhạy cảm" in tu
    assert "mọi loại da" not in tu, "'mọi loại da' không nói gì về khách này"


def test_tu_khoa_dai_khop_truoc_tu_khoa_ngan():
    """"da hỗn hợp thiên dầu" phải thắng "da hỗn hợp" khi cả hai cùng khớp."""
    tu = asyncio.run(hs._tu_khoa_loai_da())
    if "da hỗn hợp thiên dầu" in tu and "da hỗn hợp" in tu:
        assert tu.index("da hỗn hợp thiên dầu") < tu.index("da hỗn hợp")


# =====================================================================
#  Xếp hạng độ tin cậy
# =====================================================================

def test_mau_suy_tu_hanh_dong_duoc_uu_tien():
    """
    Chỗ ngồi trong ngữ cảnh có hạn. Khi phải bỏ bớt, mẩu suy từ hành động
    thật phải ở lại trước mẩu chỉ nghe được.
    """
    uu = hs._UU_TIEN_NGUON
    assert uu["hanh_dong"] > uu["khach_noi"] > uu["agent_ghi"]
    cu = "2026-01-01T00:00:00+00:00"
    moi = "2026-06-01T00:00:00+00:00"
    xep = hs._xep([
        {"noi_dung": "nghe được", "nguon": "agent_ghi", "luc": moi},
        {"noi_dung": "Quan tâm: trị mụn", "nguon": "hanh_dong", "luc": cu},
    ])
    assert [m["noi_dung"] for m in xep] == ["Quan tâm: trị mụn", "nghe được"]


def test_gioi_han_so_mau_trong_ngu_canh():
    """Quá nhiều mẩu thì loãng và tốn token."""
    assert 1 <= hs.SO_GHI_NHO_TOI_DA <= 15
    assert "[:SO_GHI_NHO_TOI_DA]" in inspect.getsource(hs.lam_ngu_canh)


# =====================================================================
#  Ngữ cảnh
# =====================================================================

def test_ngu_canh_rong_khi_chua_biet_gi():
    """
    Khối trống vẫn tốn token và vẫn khiến model cố diễn giải. Chưa biết gì
    thì đừng chèn gì.
    """
    src = inspect.getsource(hs.lam_ngu_canh)
    assert 'return ""' in src


def test_ngu_canh_dan_model_uu_tien_loi_khach_lue_nay():
    """
    Ghi chú cũ có thể sai — khách đổi sản phẩm, da đổi tình trạng. Model
    phải tin lời khách lúc này hơn hồ sơ.
    """
    src = inspect.getsource(hs.lam_ngu_canh)
    assert "tin lời khách lúc này" in src


# =====================================================================
#  Ràng buộc bảo vệ dữ liệu cá nhân
# =====================================================================

def test_ho_so_bi_xoa_khi_khach_yeu_cau():
    """
    Xây trí nhớ mà quên đường xoá là tạo ra một kho dữ liệu cá nhân ngoài
    tầm kiểm soát — yêu cầu xoá chỉ dọn được một nửa.
    """
    src = inspect.getsource(du_lieu_ca_nhan.xoa)
    assert "ho_so_khach.xoa" in src, "luồng xoá đang bỏ sót hồ sơ ghi nhớ"
    assert "so_ho_so_xoa" in src, "phải báo cáo số hồ sơ đã xoá"


def test_xoa_theo_sdt_chuan_hoa_duoc():
    src = inspect.getsource(hs.xoa)
    assert "regexp_replace" in src, (
        "phải chuẩn hoá số trước khi tìm, nếu không yêu cầu xoá sẽ trượt"
    )


def test_xoa_khong_co_dinh_danh_thi_khong_lam_gi():
    """Gọi nhầm không được xoá sạch bảng."""
    import asyncio
    assert asyncio.run(hs.xoa()) == 0


# =====================================================================
#  Ghi trùng
# =====================================================================

def test_khong_ghi_trung_cung_mot_dieu():
    """Khách nói "da dầu" mười lần thì hồ sơ vẫn chỉ có một dòng."""
    src = inspect.getsource(hs.ghi)
    assert 'm.get("noi_dung", "").lower() == noi_dung.lower()' in src
    assert '"so_lan"' in src


@pytest.mark.parametrize("tin, mong_doi", [
    ("Em da dầu, hay bị bóng vùng chữ T", "da dầu"),
    ("Em da nhạy cảm nên hay bị đỏ", "da nhạy cảm"),
    # Cách người Việt hay viết nhất — "da khô" KHÔNG liền nhau. So khớp
    # chuỗi thô bỏ lỡ đúng những câu này.
    ("da em khô lắm ạ", "da khô"),
    ("da mình khô căng sau khi rửa", "da khô"),
    ("da của em nhạy cảm lắm", "da nhạy cảm"),
    ("da tôi hỗn hợp thiên dầu", "da hỗn hợp thiên dầu"),
])
def test_quet_duoc_loai_da_tu_loi_khach(tin, mong_doi):
    """Khớp chính chữ khách gõ, không suy diễn."""
    low = hs._go_dai_tu(tin.lower())
    khop = [t for t in asyncio.run(hs._tu_khoa_loai_da()) if t in low]
    assert khop and khop[0] == mong_doi, f"{tin!r} -> {khop}"


def test_go_dai_tu_khong_lam_hong_cau_khac():
    """Chỉ đụng cụm "da <đại từ>", không đụng chữ 'da' ở chỗ khác."""
    assert hs._go_dai_tu("da em khô") == "da khô"
    assert hs._go_dai_tu("em muốn mua kem dưỡng da") == "em muốn mua kem dưỡng da"
    assert hs._go_dai_tu("da dầu") == "da dầu"


# =====================================================================
#  Máy vừa clone repo — chỉ có catalog.example.json
# =====================================================================

def test_quet_loai_da_van_chay_khi_chi_co_ban_mau():
    """
    LỖI NÀY ĐÃ XẢY RA THẬT, và chỉ lộ ra khi clone repo về thư mục trắng
    rồi chạy test: 7 ca đỏ trên bản clone, xanh trên máy phát triển.

    `_tu_khoa_loai_da` tự đọc thẳng `data/catalog.json`, không có đường lui
    sang bản mẫu. Máy vừa cài chỉ có `catalog.example.json` nên hàm trả về
    RỖNG — và cả nguồn "quét chính lời khách" của hồ sơ ngừng hoạt động
    trong im lặng. Khách gõ "em da dầu", hồ sơ không ghi gì, lượt sau agent
    hỏi lại đúng câu đó.

    Không có gì nổ. Không dòng nhật ký nào. Chỉ là hồ sơ trống hơn lẽ ra.
    """
    # `tests/unit/conftest.py` đã giả lập đúng máy vừa clone: chưa có hàng thật.
    tu = asyncio.run(hs._tu_khoa_loai_da())
    assert tu, "máy chỉ có bản mẫu thì bộ quét loại da chết câm"
    assert "da dầu" in tu


def test_doc_danh_muc_dung_chung_mot_cho_voi_tools():
    """
    Hai chỗ đọc cùng một danh mục theo hai cách khác nhau thì sớm muộn cũng
    lệch — và cái lệch đó chính là lỗi ở trên.
    """
    src = inspect.getsource(hs._tu_khoa_loai_da)
    assert "bang_san_pham.doc()" in src and "read_text" not in src


def test_loai_da_cua_mon_moi_duoc_nhan_ra_ngay(monkeypatch):
    """Bản trước nhớ mãi từ lần gọi đầu: loại da mới chỉ có tác dụng sau khi khởi động lại."""
    from agent.commerce import bang_san_pham

    asyncio.run(hs._tu_khoa_loai_da())

    async def co_mon_moi(_conn=None):
        return {"thuong_hieu": "x", "san_pham": [{"ma": "A", "da_phu_hop": ["Da Mốc"]}]}

    monkeypatch.setattr(bang_san_pham, "_doc_bang", co_mon_moi)
    assert asyncio.run(hs._tu_khoa_loai_da()) == ("da mốc",)


# =====================================================================
#  Hành vi thật của kho ghi nhớ (CSDL giả trong RAM, không soi chuỗi nguồn)
# =====================================================================

@pytest.fixture
def kho(monkeypatch):
    """Một hồ sơ trong RAM: `ghi` đọc và ghi đúng vào đây."""
    o = {"ghi_nho": [], "lan_dau": None, "ten": ""}

    async def _bao_dam(customer_ref, channel, ten=""):
        return {"ghi_nho": [dict(m) for m in o["ghi_nho"]], "ten": ten}

    async def _execute(sql, customer_ref, channel, mau):
        o["ghi_nho"] = mau

    async def _lay(customer_ref, channel):
        return o

    monkeypatch.setattr(hs, "_bao_dam", _bao_dam)
    monkeypatch.setattr(hs.db, "execute", _execute)
    monkeypatch.setattr(hs, "lay", _lay)
    return o


def _noi_dung(kho):
    return [m["noi_dung"] for m in kho["ghi_nho"]]


def _chay(coro):
    import asyncio
    return asyncio.run(coro)


def test_dieu_khach_noi_ve_an_toan_khong_bi_hanh_dong_day_ra(kho):
    """
    "Em đang mang thai, dị ứng cồn, da nhạy cảm" là thứ phải nhớ MÃI. Bản
    trước xếp mọi mẩu hành động lên trên lời khách: sau sáu lượt gợi ý với
    nhu cầu khác chữ thì "mang thai" rơi khỏi prompt, sau mười sáu thì bị xoá
    khỏi CSDL — lần sau agent tư vấn như chưa từng biết.
    """
    async def kich_ban():
        await hs.tu_tin_nhan("k1", "zalo", "Em đang mang thai, hay bị dị ứng, da nhạy cảm")
        for i in range(25):
            await hs.tu_tool("k1", "zalo", "goi_y_san_pham", {"nhu_cau": f"nhu cầu số {i}"})
        return await hs.lam_ngu_canh("k1", "zalo")

    ngu_canh = _chay(kich_ban())
    for can in ("Khách nói đang mang thai", "Khách từng nói bị dị ứng", "Loại da: da nhạy cảm"):
        assert can in _noi_dung(kho), f"mẩu {can!r} đã bị xoá khỏi hồ sơ"
        assert can in ngu_canh, f"mẩu {can!r} không còn trong ngữ cảnh đưa cho model"
    assert len(kho["ghi_nho"]) <= hs.SO_GHI_NHO_TOI_DA * 2 + hs.SO_GHI_NHO_BEN_TOI_DA
    assert ngu_canh.count("\n- ") + 1 <= hs.SO_GHI_NHO_TOI_DA + 1


@pytest.mark.parametrize("tin", [
    "Sản phẩm này có gây kích ứng không shop?",
    "kem này dùng có bị dị ứng không ạ",
    "Dùng lâu có kích ứng da không shop",
    "Em không bị dị ứng gì cả, mẹ em mới đang mang thai",
    "em chưa có bầu",
    "em đâu có mang thai",
    "vợ em đang có bầu",
    "Bà bầu dùng được không? Em hỏi cho bạn em đang mang thai",
    # "da không" chứa chuỗi con "da khô": so chuỗi con là mọi khách hỏi câu
    # này bị ghi thành "Loại da: da khô".
    "kem này hợp da không shop",
])
def test_cau_hoi_va_cau_phu_dinh_khong_thanh_su_that_ve_khach(kho, tin):
    """
    Bản trước so chuỗi con: "có gây kích ứng không shop?" ghi thành "Khách
    từng nói da bị kích ứng", rồi vào prompt mọi lần sau dưới tiêu đề "Điều
    đã biết về khách này". Đó là BỊA — đúng loại hỏng tệp này canh.
    """
    _chay(hs.tu_tin_nhan("k1", "zalo", tin))
    assert _noi_dung(kho) == []


@pytest.mark.parametrize("tin,mong", [
    ("Em đang mang thai 3 tháng", "Khách nói đang mang thai"),
    ("em bị dị ứng cồn, dùng được không shop?", "Khách từng nói bị dị ứng"),
    ("em bị dị ứng dùng được không shop", "Khách từng nói bị dị ứng"),
    ("em không dùng được do dị ứng", "Khách từng nói bị dị ứng"),
    ("da em hay bị kích ứng lắm", "Khách từng nói da bị kích ứng"),
    ("em đang cho con bú", "Khách nói đang cho con bú"),
])
def test_loi_khang_dinh_cua_khach_van_duoc_ghi(kho, tin, mong):
    _chay(hs.tu_tin_nhan("k1", "zalo", tin))
    assert mong in _noi_dung(kho)


def test_tin_go_bang_dau_to_hop_van_khop_tu_khoa(kho):
    """
    Bộ gõ tổ hợp (NFD) cho ra cùng chữ, khác byte. Không chuẩn hoá thì không
    từ khoá có dấu nào khớp và mẩu an toàn lặng lẽ không được ghi.
    """
    import unicodedata
    tin = unicodedata.normalize("NFD", "em bị dị ứng nặng lắm")
    assert "dị ứng" not in tin, "tiền đề: chuỗi NFD phải khác byte với từ khoá"
    _chay(hs.tu_tin_nhan("k1", "zalo", tin))
    assert "Khách từng nói bị dị ứng" in _noi_dung(kho)


def test_phu_dinh_loai_da_khong_ghi_nham(kho):
    _chay(hs.tu_tin_nhan("k1", "zalo", "em không phải da dầu, em da khô"))
    assert _noi_dung(kho) == ["Loại da: da khô"]


def test_don_tao_duoc_thi_ghi_dung_ten_mon(kho):
    """
    Schema công cụ đặt tên món ở khoá `ten_san_pham`; bản trước đọc `ten`
    nên đơn một món không ghi gì, đơn hai món ghi mẩu rác "Đã mua: ,".
    """
    args = {"khach_ten": "Lan", "items": [
        {"ten_san_pham": "Kem chống nắng", "so_luong": 1},
        {"ten_san_pham": "Serum B5", "so_luong": 2}]}
    kq = {"tao_duoc": True, "trang_thai": "da_chot", "ma_don": "DH1",
          "items": [{"ten": "Kem chống nắng SPF50", "so_luong": 1},
                    {"ten": "Serum B5 30ml", "so_luong": 2}]}
    _chay(hs.tu_tool("k1", "zalo", "tao_don_hang", args, ket_qua=kq))
    assert _noi_dung(kho) == ["Đã mua: Kem chống nắng SPF50, Serum B5 30ml"]


def test_don_cho_duyet_khong_ghi_la_da_mua(kho):
    args = {"items": [{"ten_san_pham": "Kem chống nắng", "so_luong": 1}]}
    kq = {"tao_duoc": True, "trang_thai": "cho_duyet", "items": [{"ten": "Kem chống nắng SPF50"}]}
    _chay(hs.tu_tool("k1", "zalo", "tao_don_hang", args, ket_qua=kq))
    assert _noi_dung(kho) == ["Đã đặt, chờ xác nhận: Kem chống nắng SPF50"]


@pytest.mark.parametrize("kq", [
    {"tao_duoc": False, "ly_do": "Hết hàng"},
    {"loi": "CSDL hỏng"},
    None,
    "chuỗi lạ",
])
def test_don_khong_tao_duoc_thi_khong_ghi_la_da_mua(kho, kq):
    """Đơn hụt mà ghi "Đã mua" là hồ sơ nói khách đã mua thứ họ chưa từng mua."""
    args = {"items": [{"ten_san_pham": "Kem chống nắng", "so_luong": 1}]}
    _chay(hs.tu_tool("k1", "zalo", "tao_don_hang", args, ket_qua=kq))
    assert _noi_dung(kho) == []


def test_agent_truyen_ket_qua_cong_cu_cho_ho_so():
    """Không truyền kết quả thì chốt "chỉ ghi khi tạo được đơn" không có gì để soi."""
    nguon = (ROOT / "agent/ai_agent/agent.py").read_text(encoding="utf-8")
    assert "ket_qua=out" in nguon

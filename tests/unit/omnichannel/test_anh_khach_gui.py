"""
Kiểm thử ảnh khách gửi. Không gọi API, không cần CSDL.

LỖI FILE NÀY SINH RA ĐỂ CANH
----------------------------
Bộ đọc webhook Chatwoot từng có đúng ba dòng này:

    text = payload.get("content")
    if not isinstance(text, str) or not text.strip():
        return None      # ảnh, file, tin hệ thống — chưa xử lý

Chú thích nói "chưa xử lý". Thực tế là BIẾN MẤT: khách gửi ảnh không kèm
chữ thì không tạo hội thoại, không vào CSDL, không một dòng nhật ký nào.
Hệ thống không hề biết tin đó từng tồn tại, và khách ngồi chờ một câu trả
lời sẽ không bao giờ tới.

Trớ trêu là đúng những khách cần giúp nhất lại gửi kiểu đó — người ta chụp
chỗ da đang nổi mụn thay vì tả bằng lời.

Đây là kiểu hỏng tệ nhất trong cả hệ thống: im lặng, không dấu vết, và chỉ
lộ ra khi có người tình cờ đối chiếu hộp thư Chatwoot với dashboard.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from agent.omnichannel.inbox import xu_ly_tin_vao  # noqa: E402
from tests.nguon_ham import nguon_ca_luong


# =====================================================================
#  Ảnh không kèm chữ -> chuyển người, không đoán
# =====================================================================

def test_anh_khong_kem_chu_thi_chuyen_nguoi():
    """
    Người ta chụp chỗ da đang có vấn đề thay vì tả bằng lời. Nhìn ảnh da
    rồi khuyên dùng gì chính là CHẨN ĐOÁN — đúng việc mà prompt đã cấm và
    `_bat_buoc_chuyen` đã chặn khi khách mô tả bằng CHỮ.

    Chặn chữ mà bỏ lọt ảnh thì chốt tuân thủ chỉ là hình thức: khách nào
    gửi ảnh là đi vòng qua được.
    """
    src = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    # Điều kiện tính MỘT lần thành `anh_khong_chu` (tin tự động cũng cần nó
    # để nhường câu báo chuyển người), rồi nhánh thoát sớm rẽ theo biến ấy.
    assert "anh_khong_chu = bool(msg.attachments) and not msg.text.strip()" in src
    assert "if anh_khong_chu:" in src


def test_chuyen_nguoi_vi_anh_van_bao_cho_khach():
    """
    Nhánh này thoát sớm, không đi qua đoạn báo chuyển người ở cuối hàm.
    Quên gọi thì khách gửi ảnh xong nhận lại đúng sự im lặng — vẫn bị bỏ
    rơi, chỉ khác là nay có bản ghi để sau này truy ra.
    """
    src = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    truoc_return = src.split("if anh_khong_chu:")[1]
    assert "adapter_bao_nguoi" in truoc_return.split("history = await")[0]


def test_bao_nguoi_cham_ca_hai_phia():
    """Nhân viên cần ghi chú trong hộp thư của kênh; khách cần một câu."""
    src = inspect.getsource(xu_ly_tin_vao.adapter_bao_nguoi)
    assert "bao_nhan_vien_tiep_quan" in src
    assert "bao_khach_dang_chuyen_nguoi" in src


def test_nhanh_anh_dung_CHUNG_duong_bao_voi_nhanh_chu():
    """
    Ca này canh đúng cái lỗi đã xảy ra, chứ không canh một dòng chữ.

    Hai nhánh — tin có chữ và tin CHỈ CÓ ẢNH — từng tự viết lấy đoạn báo
    chuyển người. Nhánh có chữ được sửa để ghi nhật ký khi gửi hỏng; nhánh
    ảnh thì không, và nó nằm im với `suppress(Exception)` câm. Bản sao ít
    người đọc hơn luôn là bản mục trước.

    Chừng nào cả hai còn gọi CÙNG một hàm thì lỗi ấy không tái phát được.
    Tách ra lần nữa là ca này đỏ.
    """
    anh = inspect.getsource(xu_ly_tin_vao.adapter_bao_nguoi)
    chu = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    for ham in ("bao_nhan_vien_tiep_quan", "bao_khach_dang_chuyen_nguoi"):
        assert ham in anh and ham in chu, f"{ham} không dùng chung cho cả hai nhánh"
    # Và không nhánh nào được tự gọi thẳng xuống adapter nữa.
    assert "adapter.send_text" not in anh
    assert "adapter.bao_chuyen_nguoi" not in anh


def test_cau_bao_van_theo_gio_lam_viec():
    """Ngoài giờ thì không được hứa 'sẽ nhắn lại sớm' ở đây nữa."""
    src = inspect.getsource(xu_ly_tin_vao.bao_khach_dang_chuyen_nguoi)
    assert "gio_lam_viec.tin_chuyen_nguoi()" in src


def test_nhanh_anh_khong_con_nuot_loi_im_lang():
    """
    `suppress(Exception)` ở nhánh này nghĩa là: khách gửi ảnh, câu báo gửi
    hỏng, khách nhận lại đúng sự im lặng mà docstring của hàm nói là phải
    tránh — và không ai biết.
    """
    src = inspect.getsource(xu_ly_tin_vao.adapter_bao_nguoi)
    assert "suppress(Exception)" not in src


# =====================================================================
#  Ảnh kèm chữ: agent phải BIẾT là có ảnh
# =====================================================================

def test_agent_duoc_bao_la_co_anh():
    """
    Không nói thì agent trả lời câu chữ như thể ảnh không tồn tại — khách
    gửi ảnh kèm "cái này còn hàng không ạ?" mà nhận về "mình muốn hỏi sản
    phẩm nào ạ?".
    """
    src = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    assert "khách gửi kèm" in src


def test_anh_duoc_luu_vao_csdl():
    """Không lưu thì dashboard không hiện được, và người trực vào sau
    không biết khách từng gửi gì."""
    from agent.omnichannel.inbox.inbox_service import PostgresInboxTransaction

    ingest = inspect.getsource(xu_ly_tin_vao._ingest_inbound)
    normalized = inspect.getsource(PostgresInboxTransaction.insert_attachment)
    assert "InboxService" in ingest
    assert "INSERT INTO attachments" in normalized

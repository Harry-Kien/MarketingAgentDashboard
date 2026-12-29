"""
Hướng dẫn cho người dùng phải nói đúng chữ đang có trên màn hình.

Người đọc `docs/huong-dan-su-dung.md` là nhân viên cửa hàng: họ dò ĐÚNG chữ in
đậm trên màn. Đổi tên một nút mà quên tài liệu thì họ kẹt và tưởng máy hỏng —
không có lỗi nào hiện ra. Nên chữ đậm và tên quyền được đối chiếu với mã.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

from agent.security.quyen import QUYEN

GOC = Path(__file__).resolve().parents[3]
TAI_LIEU = GOC / "docs" / "huong-dan-su-dung.md"

# Chữ đậm để nhấn ý, không phải tên nút. Khai từng cái: thêm vào đây là một
# lựa chọn có chủ ý, không phải cách cho test im.
NHAN_Y = {"đậm", "xem", "Đổi mật khẩu quản trị.", "Nhập sản phẩm thật", "Dạy AI",
          "Thử AI", "Nối kênh", "Đặt giờ làm việc", "Đặt câu chào và báo ngoài giờ",
          "Để AI ở chế độ Gợi ý"}
# «…» không phải quyền: tên vai trò dựng sẵn và một ô tick.
NGOAC_KHAC = {"Nhân viên", "Quản trị", "Cho vào mọi kênh đang hoạt động"}


def _chu_tren_man() -> str:
    tep = [GOC / "dashboard" / "index.html", *(GOC / "dashboard" / "src").rglob("*.js")]
    chu = "\n".join(t.read_text(encoding="utf-8") for t in tep)
    chu = re.sub(r"<!--.*?-->|/\*.*?\*/|^\s*//[^\n]*", " ", chu, flags=re.S | re.M)
    return html.unescape(chu)


def _co_nhan(nhan: str, man: str) -> bool:
    """Nhãn đứng TRỌN giữa thẻ hoặc dấu nháy — không tính chữ lẫn trong câu dài.
    Chấp nhận số bản đi sau ("Publish v${...}")."""
    return re.search(r"[>\"'`}]\s*" + re.escape(nhan) + r"\s*(?:v(?=\$))?[<\"'`$]", man) is not None


def test_moi_ten_nut_trong_huong_dan_co_tren_man_hinh():
    man = _chu_tren_man()
    dam = set(re.findall(r"\*\*(.+?)\*\*", TAI_LIEU.read_text(encoding="utf-8"))) - NHAN_Y
    assert len(dam) > 30, "không đọc được tên nút nào — mẫu tìm đã hỏng"
    assert not sorted(n for n in dam if not _co_nhan(n, man))


def test_phep_doi_chieu_bat_duoc_ten_sai():
    assert not _co_nhan("Nút Không Hề Có", _chu_tren_man())


def test_moi_ten_quyen_trong_huong_dan_co_that():
    ngoac = set(re.findall(r"«(.+?)»", TAI_LIEU.read_text(encoding="utf-8"))) - NGOAC_KHAC
    assert ngoac
    assert not ngoac - set(QUYEN.values())


def test_lien_ket_trong_huong_dan_mo_duoc():
    for duong in re.findall(r"\]\(([^)#]+)\)", TAI_LIEU.read_text(encoding="utf-8")):
        assert (TAI_LIEU.parent / duong).is_file(), duong

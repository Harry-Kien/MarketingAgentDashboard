"""
Sự kiện hộp thư máy chủ PHÁT phải có người NGHE ở giao diện.

Đã hỏng thật: worker ghi `outbox.sent` / `outbox.dead` còn giao diện chỉ nghe
`message.sent` — một tên không nơi nào phát. Không có lỗi nào hiện ra: nhãn
"Đang gửi" chỉ đứng yên tới nhịp làm mới 6 giây, và tin chết cũng vậy.
"""
from __future__ import annotations

import re
from pathlib import Path

from agent.omnichannel.outbox.outbox import OutboxStatus

ROOT = Path(__file__).resolve().parents[3]
NGUON = ROOT / "dashboard" / "src" / "nen" / "10-vong-lam-moi.js"


def _phat() -> set[str]:
    ra: set[str] = set()
    for p in (ROOT / "agent").rglob("*.py"):
        for doan in p.read_text(encoding="utf-8").split("INSERT INTO inbox_events")[1:]:
            m = re.search(r"VALUES\s*\(\$1,\s*'([a-z_]+\.[a-z_]+)'", doan[:200])
            if m:
                ra.add(m.group(1))
    # `_mark_failed_on_connection` ghép tên từ trạng thái của quyết định thử lại.
    return ra | {f"outbox.{OutboxStatus.RETRY.value}", f"outbox.{OutboxStatus.DEAD.value}"}


def _nghe() -> set[str]:
    ma = NGUON.read_text(encoding="utf-8")
    dau = ma.index('["message.created"')
    khoi = ma[dau:ma.index("addEventListener(topic, schedule)", dau)]
    return set(re.findall(r'"([a-z_]+\.[a-z_]+)"', khoi))


def test_bo_do_tim_duoc_su_kien():
    """Biểu thức tìm hỏng thì hai test dưới xanh giả."""
    assert {"message.created", "outbox.sent", "conversation.takeover"} <= _phat()


def test_moi_su_kien_phat_deu_co_nguoi_nghe():
    assert not _phat() - _nghe()


def test_khong_nghe_ten_khong_ai_phat():
    """Nghe một tên đã chết là tưởng có cập nhật tức thì trong khi không có."""
    thua = {t for t in _nghe() - _phat() if not t.startswith("sla.")}
    # `conversation.priority_changed` đi qua tham số ở uu_tien.py.
    assert thua <= {"conversation.priority_changed"}


def test_bam_gui_khong_noi_da_gui_khi_moi_xep_hang():
    ma = (ROOT / "dashboard/src/hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    assert '"Đã gửi."' not in ma


def test_noi_luong_xong_thi_tai_lai_mot_luot():
    """Luồng bắt đầu từ sự kiện mới nhất: khe giữa tải trang và nối phải được lấp."""
    assert 'stream.addEventListener("open", schedule)' in NGUON.read_text(encoding="utf-8")


def test_so_khach_o_thanh_ben_khong_theo_o_tim():
    """Tìm "nguyen" ra 1 khách mà thanh bên đổi từ 3 thành 1 là nói sai tổng số."""
    ma = (ROOT / "dashboard/src/khach-hang/04-khach-hang.js").read_text(encoding="utf-8")
    # Màn khách Customer 360 gom "đang tìm hay đang lọc" vào `khCoLoc()` (bộ lọc
    # nay nhiều nhóm, không chỉ nhãn). Ràng buộc giữ nguyên: số ở thanh bên chỉ
    # được ghi khi KHÔNG tìm và KHÔNG lọc — nên canh cả hai nửa: chỗ ghi phải
    # đứng sau `khCoLoc()`, và `khCoLoc()` phải tính cả ô tìm.
    assert re.search(r'if \(!khCoLoc\(\)\) \$\("#c-khachhang"\)', ma)
    co_loc = re.search(r"function khCoLoc\(\) \{([^}]*)\}", ma)
    assert co_loc and "state.contactQuery" in co_loc.group(1) and "khachBang.loc" in co_loc.group(1)

"""
Thanh chọn 2 hồ sơ để gộp khách hàng tại Customer 360 — chốt màn hình (Phương án C).

Phương án C đã bỏ phân công khách hàng loạt (#chonGiao); ô tick trên bảng chỉ
còn phục vụ gộp đúng hai hồ sơ khi có quyền `khach.gop`, sống qua vòng làm mới
và nằm ngoài nút mở chi tiết khách.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")


def test_co_o_tick_va_thanh_giao():
    assert 'id="chonbar"' in HTML and 'id="chonGop"' in HTML
    assert 'id="chonGiao"' not in HTML and 'id="congGiao"' not in HTML
    assert 'data-chon="${esc(c.id)}"' in JS


def test_goi_endpoint_mot_giao_dich_khong_lap_endpoint_don():
    doan = JS[JS.index('$("#chonGop")?.addEventListener'):]
    doan = doan[:doan.index("\n")]
    assert "khMoGop(" in doan
    assert "veChonBar" in JS and "$(\"#chonGop\").disabled = n !== 2;" in JS


def test_tick_song_qua_vong_lam_moi():
    """Tick khách rồi thấy mất sạch sau 6 giây là thứ người ta bỏ luôn."""
    assert "state.khachDaChon" in JS
    assert 'state.khachDaChon.has(c.id) ? " checked"' in JS


def test_o_tick_nam_ngoai_nut_hang():
    """<button> không được chứa điều khiển khác — ô tick phải nằm ở <td> riêng trước nút mở khách."""
    i = JS.index('data-chon="${esc(c.id)}"')
    j = JS.index('<button type="button" class="kh-khach-nut"', i)
    assert "<td>" in JS[i:j] and "<button" not in JS[i - 80:i]


def test_khong_co_quyen_giao_thi_khong_thay_o_tick():
    # Chỉ hiển thị cột tick gộp khi người dùng có quyền `khach.gop`.
    khoi = JS.split("async function loadContacts", 1)[1].split("\n}\n", 1)[0]
    assert 'const coGop = coQuyen("khach.gop");' in khoi
    assert '${coGop ? `<td><input type="checkbox" data-chon="${esc(c.id)}"' in khoi

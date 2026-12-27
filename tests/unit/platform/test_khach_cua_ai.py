"""
"Khách nào là của mình" — canh ranh giới Phương án C tại Customer 360.

VÌ SAO
------
Chủ dự án hỏi đúng câu này: "đăng nhập vào thì sao biết đâu là khách hàng
của mình, đâu là của người khác". Câu trả lời đầu tiên nằm ở GIAO DIỆN: ba
trạng thái, ba màu, đọc được bằng cách liếc —

    của mình        xanh · "Bạn phụ trách"
    của người khác  xám  · tên người ấy
    chưa giao       vàng · "chưa có chủ" — của chung, ai cũng trả lời được

— cùng ba chip lọc có số đếm ("Khách của tôi" rỗng trông hệt như bộ lọc hỏng).

Sau đó chủ dự án chốt đơn giản hóa Customer 360 (Phương án C, commit
"đơn giản hóa phân công khách hàng"):
- Bỏ hoàn toàn nghiệp vụ/giao diện phân công khách hàng lâu dài khỏi màn vận
  hành (`chuKhach`, chip `data-chuloc`, KPI "Tôi phụ trách" / "Chưa phân công",
  bộ lọc người phụ trách, menu `data-kh-giao`, `#tamnhin`).
- Quản lý khách hàng dùng chung theo RBAC và phạm vi kênh.
- Giữ `state.toiId = nguoi.id` (cho Inbox/ghi chú tác giả), `.pill--toi` (dùng
  cho badge "Mặc định" ở sổ địa chỉ) và giữ tương thích Backend API/lịch sử.

TỆP NÀY CANH HAI NỬA
--------------------
1. Giao diện: việc gỡ phải GỠ HẾT. Một chip lọc hay một menu "Giao cho…" còn
   sót mà mã phía sau đã mất là nút bấm chết, không lỗi nào báo.
2. Máy chủ: ba trạng thái ở trên KHÔNG mất theo giao diện. `owner_user_id`,
   bộ lọc `owners` và ba số đếm `tong_khach_hang` / `cua_toi` /
   `chua_phan_cong` của `/api/contacts/bang` vẫn còn (route giao/thu hồi chủ
   và mức tầm nhìn khách có test riêng ở `tests/integration/customers/`). Các
   khẳng định trước đây soi JS — "của tôi" so với id thật, ba trạng thái tách
   bạch, số đếm đi cùng danh sách — nay soi đúng chỗ còn giữ ràng buộc ấy.

Lưu ý ranh giới: lớp chặn thật vẫn nằm ở máy chủ — `account_memberships`
(kênh) và mức tầm nhìn trong `agent/security/pham_vi.py`. Bộ lọc `owners` chỉ
thu hẹp thứ máy chủ đã cho phép thấy.
"""
from __future__ import annotations

import inspect
import re
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
KH_JS = (ROOT / "dashboard" / "src" / "khach-hang" / "04-khach-hang.js").read_text(encoding="utf-8")
CT_JS = (ROOT / "dashboard" / "src" / "khach-hang" / "04b-khach-chi-tiet.js").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")


# ---------------- giao diện: đã gỡ thì gỡ hết ----------------

def test_khach_cua_minh_khac_mau_khong_chi_khac_ten():
    # Phương án C: không còn hàm/nhãn `chuKhach`, nhưng giữ `.pill--toi` cho địa chỉ mặc định.
    assert "function chuKhach" not in JS
    assert ".pill--toi {" in CSS
    assert 'class="pill pill--toi">Mặc định<' in CT_JS, "`.pill--toi` hết người dùng — gỡ luật CSS hoặc sửa test"


def test_ba_trang_thai_deu_co_nhan_rieng():
    # Đảm bảo không còn rò rỉ nhãn hay menu phân công khách trên Customer 360.
    assert 'data-kh-giao' not in JS
    for src in (KH_JS, CT_JS):
        assert "Bạn phụ trách" not in src
        assert "Chưa phân công" not in src


def test_chip_loc_hien_so_luong():
    for loc in ("tat_ca", "cua_toi", "vo_chu"):
        assert f'data-chuloc="{loc}"' not in HTML
    assert 'id="tamnhin"' not in HTML and "loadTamNhin" not in JS
    # Luật này còn người dùng (chip đếm ở màn Nhãn): chip chưa có số thì không
    # chừa một khoảng trống. Ép khoảng trắng: Prettier viết luật thành nhiều dòng.
    assert ".chip__dem:empty{display:none;}" in re.sub(r"\s*([{}:;,])\s*", r"\1", CSS)
    assert 'class="chip__dem"' in JS


def test_loc_khach_cua_toi_so_voi_id_that():
    """`state.toiId` lấy từ /api/toi lúc đăng nhập vẫn phải giữ cho Inbox & tác giả ghi chú."""
    assert "state.toiId = nguoi.id;" in JS


def test_man_hinh_noi_ro_loc_rong_nghia_la_gi():
    """Rỗng khi lọc trên bảng khách vẫn phải giải thích rõ và có nút đặt lại."""
    doan = JS[JS.index("async function loadContacts"):]
    doan = doan[:doan.index("\n}\n")]
    assert "Không có khách hàng khớp từ khóa hoặc bộ lọc hiện tại." in doan
    assert "data-kh-xoa-loc" in doan


# ---------------- máy chủ: ba trạng thái vẫn còn nguyên ----------------

def test_may_chu_quy_cua_toi_ve_id_phien_va_tach_bach_ba_trang_thai():
    """
    Trước Phương án C, JS so `contact.owner_user_id === state.toiId`. Nay phép
    so ấy nằm ở máy chủ: `owners=cua_toi` phải quy về id của NGƯỜI GỌI (lấy từ
    phiên), không phải một id trình duyệt gửi lên; "chưa giao" là một trạng
    thái riêng chứ không phải "của ai đó có id rỗng".
    """
    from agent.customers import khach_hang_360 as kh

    toi, khac = uuid.uuid4(), uuid.uuid4()
    phan_tich = kh._phan_tich_bo_loc_owners

    assert phan_tich(["cua_toi"], caller_user_id=toi) == (True, False, [toi])
    assert phan_tich([str(khac)], caller_user_id=toi) == (True, False, [khac])
    assert phan_tich(["vo_chu"], caller_user_id=toi) == (True, True, [])
    assert phan_tich(["chua_phan_cong"], caller_user_id=toi) == (True, True, [])
    # Chọn nhiều trong cùng nhóm là HOẶC: khách của tôi + khách chưa giao.
    assert phan_tich(["cua_toi", "vo_chu"], caller_user_id=toi) == (True, True, [toi])
    # Không lọc / "tất cả" = không thêm điều kiện nào.
    assert phan_tich(None, caller_user_id=toi) == (False, False, [])
    assert phan_tich(["tat_ca", "cua_toi"], caller_user_id=toi) == (False, False, [])
    # Giá trị lạ phải nổ 422, không lặng lẽ thành "không có khách nào" —
    # rỗng vì lọc sai trông hệt như rỗng vì chưa ai giao khách cho bạn.
    with pytest.raises(kh.LoiNghiepVuKhachHang):
        phan_tich(["cua-toi-go-sai"], caller_user_id=toi)


def test_may_chu_dem_ba_trang_thai_tren_cung_mot_pham_vi():
    """
    Ba con số từng nằm trên ba chip lọc (tất cả / của tôi / chưa giao) nay do
    `/api/contacts/bang` trả trong `kpi`. Chúng phải ra từ MỘT truy vấn trên
    MỘT phạm vi nhìn thấy, và "của tôi" phải đếm theo tham số $1 = người gọi:
    ba truy vấn rời là ba con số có thể lệch nhau giữa hai lần đọc.
    """
    from agent.customers import khach_hang_360 as kh

    nguon = inspect.getsource(kh._kpi_va_kenh_co)
    dem = nguon[nguon.index("COUNT(*)::int AS tong_khach_hang"):nguon.index("*base_args")]
    assert "FILTER (WHERE contact.owner_user_id = $1)::int AS cua_toi" in dem
    assert "FILTER (WHERE contact.owner_user_id IS NULL)::int AS chua_phan_cong" in dem
    assert dem.count("FROM contacts contact") == 1 and dem.count("WHERE {base_where}") == 1
    # $1 đúng là người gọi: tham số nền cố định của truy vấn danh sách.
    assert re.search(r"base_args[^=\n]*=\s*\[user_id, is_admin\]", inspect.getsource(kh)), (
        "tham số nền của truy vấn khách không còn mở đầu bằng người gọi — soát lại `$1` trong KPI `cua_toi`")

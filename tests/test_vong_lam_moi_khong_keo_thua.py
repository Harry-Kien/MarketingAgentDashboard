"""
Vòng làm mới 6 giây không được kéo dữ liệu mà màn đang mở không dùng.

ĐO ĐƯỢC 22.09.2026 trên dashboard đang chạy (đếm bằng cách vá `fetch`):
đứng ở màn Nhân sự, mỗi nhịp làm mới vẫn phát

    GET /api/conversations?status=can_nguoi&limit=200
    GET /api/videos?limit=30

Hai khối chúng nuôi — `#queue` và `#videoqueue` — nằm TRONG màn Ca trực,
nên lúc ấy dữ liệu đổ vào DOM bị ẩn. Mỗi tab là 30 request/phút, hai phần
ba trong đó kéo tới 200 hội thoại và 30 video mà không ai nhìn. Nhân với
số người trực thì đó là tải thật trên máy chủ, đổi lấy không gì cả.
(Hàng chờ video đã gỡ ngày 19.11.2026 cùng tính năng video; `#queue` còn
lại vẫn chịu đúng chốt ấy.)

Đây không phải lỗi gây sai kết quả, nên không test chức năng nào bắt được —
và cũng vì thế nó sống lâu. Với một SaaS, chi phí mỗi tab mỗi phút là con
số phải giữ, không phải con số để mặc.

`/api/overview` thì CỐ Ý vẫn chạy mọi lúc: nó nuôi các con số trên thanh
điều hướng, và người trực cần thấy "Ca trực" nhảy số kể cả khi đang đứng ở
màn khác — đó chính là cách họ biết có việc mới.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
DONG = JS.splitlines()


def _than_ham(ten: str) -> str:
    bien = [
        (i, m.group(1))
        for i, l in enumerate(DONG)
        if (m := re.match(r"(?:async )?function ([A-Za-z0-9_]+)\(", l))
    ]
    for k, (i, t) in enumerate(bien):
        if t == ten:
            het = bien[k + 1][0] if k + 1 < len(bien) else len(DONG)
            return "\n".join(DONG[i:het])
    raise AssertionError(f"không tìm thấy {ten}()")


def _man_chua(oid: str) -> str:
    """Khối `id=oid` nằm trong màn nào."""
    i = HTML.find(f'id="{oid}"')
    assert i != -1, f"không còn #{oid}"
    # Từ phiếu việc 20.11.2026 Ca trực là TAB `cv-ca-truc` của màn Công
    # việc — chốt đúng ở mức tab, không phải mức màn.
    j = HTML.rfind('<section class="tabpanel"', 0, i)
    assert j != -1, f"#{oid} không nằm trong tab nào"
    return HTML[j: j + 120].split('id="')[1].split('"')[0]


def test_hai_khoi_nang_van_thuoc_man_ca_truc():
    """
    BA-CV-01: Hàng chờ chú ý `#cvCanChuY` và Sự cố `#cvSuCoPanel` thuộc tab
    `cv-ca-truc`, được nạp duy nhất bởi `loadTongQuanCa()` khi tab đang mở.
    """
    assert _man_chua("cvCanChuY") == "cv-ca-truc"
    assert _man_chua("cvSuCoPanel") == "cv-ca-truc"


def test_load_overview_dung_som_khi_khong_o_man_ca_truc():
    """BA-CV-01: `loadOverview()` không còn kéo 200 hội thoại `can_nguoi`, và `loadTongQuanCa()` chỉ chạy khi `dangMo("cv-ca-truc")`."""
    than_ov = _than_ham("loadOverview")
    assert "/conversations?status=can_nguoi" not in than_ov, (
        "loadOverview() không được kéo /conversations?status=can_nguoi nữa"
    )
    than_rf = _than_ham("refresh")
    dong_ca = next((d for d in than_rf.splitlines() if 'dangMo("cv-ca-truc")' in d), "")
    assert "loadTongQuanCa()" in dong_ca, "loadTongQuanCa() phải bị khoá trong if (dangMo(\"cv-ca-truc\"))"


def test_overview_van_chay_o_moi_man():
    """
    Chốt chiều ngược: đừng tối ưu quá tay. `/overview` nuôi các con số trên
    thanh điều hướng — cắt nó là người trực đứng ở màn khác không còn thấy
    "Ca trực" nhảy số, tức là mất đúng tín hiệu báo có việc mới.
    """
    than = _than_ham("loadOverview")
    i_overview = than.find('api("/overview")')
    assert i_overview != -1, "loadOverview() không còn gọi /overview"
    assert '!dangMo("cv-ca-truc")' not in than[:i_overview], (
        "/overview đang bị chặn khi không ở tab cv-ca-truc"
    )

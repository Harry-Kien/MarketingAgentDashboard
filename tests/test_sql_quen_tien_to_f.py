"""
Chuỗi SQL chèn mảnh lọc bằng `{...}` mà QUÊN tiền tố `f`.

Lỗi thật (gộp nhánh 06.12.2026): `inbox.nguoi_nhan_duoc` gửi nguyên văn
`{sql_khong_phai_hoi_thoai_phong_thu("dang")}` tới Postgres — route "giao
cho người khác" nổ 500. Python không báo gì: chuỗi thường chứa ngoặc nhọn
là chuỗi hợp lệ. Ruff cũng không bắt (RUF027 chỉ có ở bản preview).

Quét AST: mọi hằng chuỗi THƯỜNG (không nằm trong f-string) trong agent/ có
chứa lời gọi hàm dựng mảnh SQL dạng `{sql_...(` là lỗi. Mảnh của f-string
nằm trong FormattedValue nên không bao giờ hiện ra ở đây.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAU = re.compile(r"\{\s*(?:\w+\.)?sql_\w+\(")


def _vi_pham(nguon: str) -> list[int]:
    ra = []
    for nut in ast.walk(ast.parse(nguon)):
        if isinstance(nut, ast.Constant) and isinstance(nut.value, str) and MAU.search(nut.value):
            ra.append(nut.lineno)
    return ra


def test_khong_co_chuoi_sql_quen_f():
    loi = []
    for f in sorted((ROOT / "agent").rglob("*.py")):
        for dong in _vi_pham(f.read_text(encoding="utf-8")):
            loi.append(f"{f.relative_to(ROOT)}:{dong}")
    assert not loi, "chuỗi SQL có {sql_...(} mà thiếu tiền tố f:\n" + "\n".join(loi)


def test_mau_bat_duoc_va_khong_bat_nham():
    assert _vi_pham('x = """AND {sql_khong_phai_hoi_thoai_phong_thu("dang")}"""')
    assert _vi_pham('x = "AND {nen_tang.sql_loc(c)}"')
    assert not _vi_pham('x = f"""AND {sql_khong_phai_hoi_thoai_phong_thu("dang")}"""')
    assert not _vi_pham('x = "AND {khong_phong_thu}".format(khong_phong_thu=1)')

"""
Đọc mã nguồn của CẢ MỘT LUỒNG, không chỉ của hàm cửa vào.

VÌ SAO CẦN
----------
Nhiều test canh ràng buộc bằng cách soi mã: "nhánh ảnh phải báo nhân viên",
"ảnh đi SAU lời", "trần ngày kiểm TRƯỚC khi gọi model". Chúng đọc
`inspect.getsource(handle_inbound)`. Khi hàm ấy được chia thành các bước có
tên thì ràng buộc vẫn nguyên, nhưng câu chữ nằm ở hàm con — test đỏ mà
không có gì hỏng, và cách "sửa" dễ nhất là xoá test.

`nguon_ca_luong` chèn mã của từng hàm con vào ĐÚNG CHỖ nó được gọi lần đầu,
nên cả phép kiểm "có mặt" lẫn phép kiểm THỨ TỰ giữ nguyên ý nghĩa.

Chỉ chèn hàm riêng (`_ten`) cùng mô-đun: hàm công khai và mô-đun khác có
test của chính chúng, gộp vào đây là một khẳng định `not in` bị sai lây.
"""
from __future__ import annotations

import ast
import inspect
import sys
import textwrap
from collections.abc import Callable
from typing import Any


def nguon_ca_luong(ham: Callable[..., Any], *, them: tuple[Callable[..., Any], ...] = ()) -> str:
    """Mã của `ham`, với mã các hàm riêng nó gọi chèn ngay sau câu lệnh gọi.

    `them`: hàm ngoài mô-đun cũng là một bước của luồng này (nêu đích danh).
    """
    goc = inspect.unwrap(ham)
    mo_dun = sys.modules[goc.__module__]
    ngoai = {h.__name__: h for h in them}
    return _chen(goc, vars(mo_dun), goc.__module__, ngoai, {goc.__name__})


def _chen(ham: Any, ten_mo_dun: dict[str, Any], goc: str,
          ngoai: dict[str, Any], da_chen: set[str]) -> str:
    nguon = textwrap.dedent(inspect.getsource(ham))
    cac_dong = nguon.splitlines()
    than = ast.parse(nguon).body[0]
    cho_chen: dict[int, list[str]] = {}
    for cau in (n for n in ast.walk(than) if isinstance(n, ast.stmt) and n is not than):
        # Câu phức hợp (if/with/try) chỉ xét phần ĐẦU; thân của nó là các câu khác.
        la_phuc_hop = isinstance(getattr(cau, "body", None), list)
        goi = [n for phan in ast.iter_child_nodes(cau)
               if not (la_phuc_hop and isinstance(phan, (ast.stmt, ast.ExceptHandler)))
               for n in ast.walk(phan) if isinstance(n, ast.Call)]
        # Thân câu phức hợp nằm ở dòng sau thì chèn lên đầu thân, kẻo chuỗi trả
        # về không còn là Python hợp lệ và phép kiểm bằng `ast` không đọc được.
        dau_than = cau.body[0] if la_phuc_hop and cau.body[0].lineno > cau.lineno else None
        cuoi = dau_than.lineno - 1 if dau_than else cau.end_lineno
        le = dau_than.col_offset if dau_than else cau.col_offset
        for n in sorted(goi, key=lambda n: (n.lineno, n.col_offset)):
            ten = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            con = ngoai.get(ten)
            if con is None and isinstance(n.func, ast.Name) and ten.startswith("_"):
                ung_vien = ten_mo_dun.get(ten)
                if inspect.isfunction(ung_vien) and ung_vien.__module__ == goc:
                    con = ung_vien
            if con is None or ten in da_chen:
                continue
            da_chen.add(ten)
            cho_chen.setdefault(cuoi, []).append(
                textwrap.indent(_chen(inspect.unwrap(con), ten_mo_dun, goc, ngoai, da_chen),
                                " " * le))
    ra: list[str] = []
    for i, dong in enumerate(cac_dong, 1):
        ra.append(dong)
        ra.extend(cho_chen.get(i, ()))
    return "\n".join(ra) + "\n"

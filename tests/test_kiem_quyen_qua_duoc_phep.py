"""
Mọi phép kiểm quyền trong `agent/api/` đi qua `xac_thuc.duoc_phep`.

`duoc_phep` NÉM khi tên quyền lạ. Viết thẳng `"x" in nguoi.get("quyen")` thì
gõ sai tên quyền thành `False` lặng lẽ — tính năng khoá với mọi người mà
không có gì chỉ về nguyên nhân. Rà 06.12.2026 tìm ra 20 chỗ như vậy.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAU = re.compile(r'"[a-z_]+\.[a-z_]+"\s+(?:not\s+)?in\s+\(?\w+\.get\("quyen"'
                 r'|in\s+\(\w+\.get\("quyen"\)\s+or\s+\(\)\)')


def test_khong_kiem_quyen_lach_duoc_phep():
    vi_pham = []
    for f in sorted((ROOT / "agent" / "api").glob("*.py")):
        for i, dong in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if MAU.search(dong):
                vi_pham.append(f"{f.relative_to(ROOT)}:{i}: {dong.strip()}")
    assert not vi_pham, "Dùng xac_thuc.duoc_phep(nguoi, 'ten.quyen'):\n" + "\n".join(vi_pham)


def test_mau_bat_duoc_ca_hai_kieu_viet():
    assert MAU.search('x = "kenh.sua" in user.get("quyen", ())')
    assert MAU.search('if "don.doc" not in (nguoi.get("quyen") or ()):')
    assert MAU.search('any(q in (_q.get("quyen") or ()) for q in A)')
    assert not MAU.search('x = duoc_phep(user, "kenh.sua")')

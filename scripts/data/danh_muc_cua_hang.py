"""Đọc danh mục của cửa hàng cho các lệnh dòng lệnh. Không chạy trực tiếp."""
from __future__ import annotations

import json

import asyncpg


async def doc() -> dict:
    """
    Danh mục đang dùng, đọc từ CSDL.

    Không VÀO được CSDL (chưa chạy, sai mật khẩu, chưa tạo) thì trả hàng mẫu và nói ra: các lệnh này phải chạy được
    trên máy vừa clone, chưa dựng CSDL. Hàng mẫu luôn mang cờ `du_lieu_mau`, nên
    lệnh đẩy hàng lên ERP vẫn chặn nó. Mọi lỗi khác thì ném.
    """
    from agent import db
    from agent.commerce import bang_san_pham, kho

    try:
        await db.init_db()
    except (OSError, asyncpg.InvalidAuthorizationSpecificationError, asyncpg.InvalidCatalogNameError) as exc:
        print(f"[CẢNH BÁO] Không vào được CSDL ({type(exc).__name__}): dùng HÀNG MẪU, "
              "không phải hàng của cửa hàng.")
        return {**json.loads(bang_san_pham.CATALOG_MAU.read_text(encoding="utf-8")), "du_lieu_mau": True}
    try:
        d = await bang_san_pham.doc()
        # Số trong danh mục là của ngày nhập món; đẩy số ấy sang ERP là lệch kho.
        ton = await kho.lay_tat_ca()
        for sp in d["san_pham"]:
            sp["ton_kho"] = ton.get(sp["ma"], sp.get("ton_kho"))
        return d
    finally:
        await db.close_db()

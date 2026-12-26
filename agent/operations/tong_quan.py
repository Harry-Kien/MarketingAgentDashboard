"""
Số liệu màn Tổng quan: hội thoại, tin, chi phí, AI tự lo, tin chết, khách chưa chủ.

Tách khỏi route để đổi định nghĩa một con số mà không chạm lớp HTTP, và để
màn khác gọi cùng một câu thay vì chép lại rồi lệch nhau.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from agent import db, runtime
from agent.ai_agent import llm
from agent.operations.phan_tich import co_nguoi_can_thiep
from agent.omnichannel.inbox.lien_he_nhom import sql_khong_phai_nhom
from agent.security.xac_thuc import duoc_phep
from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu, sql_khong_phai_khach_phong_thu
from agent.core.so_lieu import _num


async def so_lieu_tong_quan(
    since: datetime, xem_het: bool, nguoi_id: uuid.UUID, _quyen: dict,
) -> dict:
    """Số liệu màn Tổng quan 24 giờ, trong phạm vi kênh của người xem."""
    pham_vi = (
        "($%d OR EXISTS (SELECT 1 FROM account_memberships am "
        "WHERE am.account_id = c.account_id AND am.user_id = $%d))"
    )

    conv = await db.fetchrow(
        f"""
        SELECT count(*)                                              AS total,
               count(*) FILTER (WHERE status = 'auto')               AS handled,
               count(*) FILTER (WHERE status = 'escalated')          AS escalated,
               count(*) FILTER (WHERE status = 'assist')             AS waiting,
               coalesce(sum(cost_usd), 0)                            AS cost
        -- hội thoại phòng thử không phải khách
        FROM conversations c WHERE updated_at >= $1 AND channel <> 'phong_thu'
          AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
          AND {pham_vi % (2, 3)}
        """,
        since, xem_het, nguoi_id,
    ) or {}

    msg = await db.fetchrow(
        f"""
        SELECT count(*)                                           AS replies,
               count(*) FILTER (WHERE m.grounded IS TRUE)         AS grounded,
               coalesce(avg(m.latency_ms), 0)                     AS latency,
               coalesce(sum(m.tokens_in), 0)                      AS tin,
               coalesce(sum(m.tokens_out), 0)                     AS tout,
               coalesce(sum(m.cache_read), 0)                     AS cached
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id
        WHERE m.role = 'agent' AND m.created_at >= $1
          AND c.channel <> 'phong_thu'
          AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
          AND {pham_vi % (2, 3)}
        """,
        since, xem_het, nguoi_id,
    ) or {}

    # AI TỰ LO — đếm theo SỰ KIỆN, không theo `status` lúc này.
    #
    # Bản cũ: containment = hội thoại `status = 'auto'` / tổng. Duyệt một bản
    # nháp AI lật `assist` → `auto` (outbox.py), nên hội thoại người phải đọc
    # và bấm duyệt từng câu cũng thành "Agent tự xử lý" — con số tô hồng đúng
    # thứ nó sinh ra để đo (rà soát 20.11.2026). Giờ: trong số hội thoại có
    # tin AI trong 24 giờ, bao nhiêu KHÔNG có người can thiệp trong 24 giờ ấy
    # (chuyển người, tiếp quản, nhân viên gửi tin, duyệt nháp) — cùng định
    # nghĩa với màn Phân tích (agent/operations/phan_tich.py).
    ai = await db.fetchrow(
        f"""
        WITH ai AS (
            SELECT DISTINCT m.conversation_id
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE m.role = 'agent' AND m.created_at >= $1 AND c.channel <> 'phong_thu'
              AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
              AND {pham_vi % (2, 3)}
        )
        SELECT count(*) AS ai,
               count(*) FILTER (WHERE NOT {co_nguoi_can_thiep(
                   'ai.conversation_id', '$1', "'infinity'::timestamptz")}) AS tu_lo
        FROM ai
        """,
        since, xem_het, nguoi_id,
    ) or {}

    # Băng ca trực — signature của dashboard.
    tape = await db.fetch(
        f"""
        SELECT id, status, outcome, customer_name, updated_at, cost_usd, msg_count
        FROM conversations c
        -- hội thoại phòng thử không phải khách
        WHERE channel <> 'phong_thu'
          AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
          AND {pham_vi % (1, 2)}
        ORDER BY updated_at DESC
        LIMIT 72
        """,
        xem_het, nguoi_id,
    )

    # TIN CHẾT — không giới hạn 24 giờ, có chủ ý.
    #
    # Một tin không gửi được cho khách vẫn là một tin không gửi được, dù nó
    # chết từ tuần trước. Đo được trên hệ thống thật: ba tin của nhân viên
    # chết rải hơn một tuần mà không ai biết, vì không có chỗ nào đếm chúng.
    #
    # Cắt theo 24 giờ là để chúng tự biến mất khỏi màn hình sau một đêm —
    # đúng cái đã xảy ra.
    chet = await db.fetchrow(
        "SELECT count(*) AS n, max(updated_at) AS gan_nhat "
        "FROM outbox_jobs WHERE status = 'dead'"
    ) or {}

    # KHÁCH CHƯA CÓ CHỦ — cùng lý lẽ với tin chết ở trên, cũng không cắt
    # theo 24 giờ.
    #
    # Chủ dự án chọn "khách chưa giao là của chung, không tự gán chủ". Hệ
    # quả đã biết trước: phần lớn khách sẽ ở mãi trạng thái vô chủ. Một hàng
    # chờ không ai đếm thì không ai thấy — nên nó phải là một con số thường
    # trực, kèm TUỔI của khách vô chủ lâu nhất.
    #
    # Con số đứng im ở 400 thì người ta còn thấy. "Lâu nhất 62 ngày" thì họ
    # dừng lại.
    #
    # Dùng đúng mệnh đề của `/api/khach-vo-chu`: hai định nghĩa lệch nhau là
    # con số nói một đằng, danh sách hiện một nẻo.
    vo_chu = await db.fetchrow(
        "SELECT count(*) AS n, min(first_seen) AS lau_nhat FROM contacts "
        "WHERE owner_user_id IS NULL AND status = 'active' AND "
        + sql_khong_phai_nhom("contacts") + " AND "
        + sql_khong_phai_khach_phong_thu("contacts")
    ) or {}

    # VIỆC CẦN XỬ LÝ & QUÁ HẠN — dùng chung `cong_viec.dem_theo_pham_vi` để
    # đồng bộ số đếm giữa menu Công việc, tab Danh sách công việc và Tổng quan ca trực.
    from agent.operations import cong_viec as cv

    co_doc_cv = duoc_phep(_quyen, "cong_viec.doc")
    viec = await cv.dem_theo_pham_vi(_quyen) if co_doc_cv else {}

    total = int(conv.get("total") or 0)
    handled = int(conv.get("handled") or 0)
    co_ai = int(ai.get("ai") or 0)
    ai_tu_lo = int(ai.get("tu_lo") or 0)
    replies = int(msg.get("replies") or 0)
    grounded = int(msg.get("grounded") or 0)

    return {
        "conversations": {
            "total": total,
            "handled": handled,
            "escalated": int(conv.get("escalated") or 0),
            "waiting": int(conv.get("waiting") or 0),
            # `handled` giữ cho khách cũ của API, nhưng KHÔNG còn là tử số
            # của `containment`: nó là ảnh chụp `status = 'auto'`, gồm cả
            # hội thoại người đã duyệt từng câu. Xem khối "AI TỰ LO" ở trên.
            "ai": co_ai,
            "ai_tu_lo": ai_tu_lo,
            "containment": round(ai_tu_lo / co_ai, 4) if co_ai else None,
        },
        "quality": {
            "replies": replies,
            "grounding": round(grounded / replies, 4) if replies else None,
            "latency_ms": int(_num(msg.get("latency"))),
        },
        "cost": {
            "total_usd": round(_num(conv.get("cost")), 6),
            "chat_usd": round(_num(conv.get("cost")), 6),
            "per_conversation": round(_num(conv.get("cost")) / total, 6) if total else None,
            "tokens_in": int(msg.get("tin") or 0),
            "tokens_out": int(msg.get("tout") or 0),
            "cache_read": int(msg.get("cached") or 0),
        },
        "tin_chet": {
            "so": int(chet.get("n") or 0),
            "gan_nhat": (
                chet["gan_nhat"].isoformat() if chet.get("gan_nhat") else None
            ),
        },
        "khach_vo_chu": {
            "so": int(vo_chu.get("n") or 0),
            "lau_nhat": (
                vo_chu["lau_nhat"].isoformat() if vo_chu.get("lau_nhat") else None
            ),
        },
        "cong_viec": {
            "can_xu_ly": int(viec.get("can_xu_ly") or 0) if co_doc_cv else None,
            "qua_han": int(viec.get("qua_han") or 0),
            "chua_giao": int(viec.get("chua_phan_cong") or 0),
            "han_cu_nhat": (
                viec["han_cu_nhat"].isoformat()
                if viec.get("han_cu_nhat") else None
            ),
        },
        "runtime": await runtime.nap(),
        # Tách khỏi `runtime`: đó là trạng thái người vận hành LƯU, còn đây là
        # thứ máy chủ tự thấy. Gộp vào thì câu trả lời của POST /runtime (không
        # mang trường này) xoá mất cảnh báo ngay lần bấm công tắc đầu tiên.
        "ai_thieu": llm.thieu_cau_hinh(),
        # Địa chỉ CÔNG KHAI để dashboard dựng URL callback cho Meta.
        # Trình duyệt chỉ biết `location.origin` — tức 127.0.0.1 khi
        # người vận hành mở dashboard tại chỗ. Copy địa chỉ đó dán vào
        # Meta là Meta không bao giờ gọi vào được, mà không có gì nói
        # ra nguyên nhân. Chỉ máy chủ biết địa chỉ thật.
        "public_base_url": await _public_base_url_hien_hanh(),
        "tape": [
            {
                "id": str(t["id"]),
                "status": t["status"],
                "outcome": t["outcome"],
                "customer": t["customer_name"],
                "at": t["updated_at"].isoformat(),
                "cost": round(_num(t["cost_usd"]), 6),
                "messages": t["msg_count"],
            }
            for t in reversed(tape)
        ],
    }


async def _public_base_url_hien_hanh() -> str:
    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(nem_loi=False)
    if cau_hinh_dong.loi_doc("PUBLIC_BASE_URL"):
        return ""
    return (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/")


async def khach_theo_kenh(tu: datetime, xem_het: bool, nguoi_id: uuid.UUID, ngay: int) -> dict:
    """Khách, chất lượng và chi phí theo từng nền tảng kênh."""
    pham_vi_sql = (
        f"c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
        "AND ($2::bool OR EXISTS (SELECT 1 FROM account_memberships am "
        "                         WHERE am.account_id = c.account_id AND am.user_id = $3))"
    )

    rows = await db.fetch(
        f"""
        SELECT c.channel,
               coalesce(c.nen_tang, c.channel)                      AS nen_tang,
               count(*)                                            AS hoi_thoai,
               count(DISTINCT c.customer_ref)                      AS khach,
               coalesce(sum(c.msg_count), 0)                       AS tin,
               count(*) FILTER (WHERE c.status = 'auto')           AS tu_xu_ly,
               count(*) FILTER (WHERE c.status = 'escalated')      AS chuyen_nguoi,
               count(*) FILTER (WHERE c.status = 'assist')         AS cho_duyet,
               coalesce(sum(c.cost_usd), 0)                        AS chi_phi,
               max(c.updated_at)                                   AS gan_nhat
        FROM conversations c
        WHERE c.updated_at >= $1 AND {pham_vi_sql}
        GROUP BY c.channel, coalesce(c.nen_tang, c.channel)
        ORDER BY count(*) DESC
        """,
        tu, xem_het, nguoi_id,
    )

    chat_luong = {
        r["nen_tang"]: r
        for r in await db.fetch(
            f"""
            SELECT coalesce(c.nen_tang, c.channel)         AS nen_tang,
                   count(*)                                    AS luot_tra_loi,
                   count(*) FILTER (WHERE m.grounded IS TRUE)  AS co_can_cu,
                   coalesce(avg(m.latency_ms), 0)              AS tre_tb
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE m.role = 'agent' AND m.created_at >= $1 AND {pham_vi_sql}
            GROUP BY coalesce(c.nen_tang, c.channel)
            """,
            tu, xem_het, nguoi_id,
        )
    }

    kenh = []
    for r in rows:
        tong = int(r["hoi_thoai"]) or 1
        q = chat_luong.get(r["nen_tang"], {})
        tra_loi = int(q.get("luot_tra_loi") or 0)
        kenh.append({
            "kenh": r["channel"],
            "nen_tang": r["nen_tang"],
            "hoi_thoai": int(r["hoi_thoai"]),
            "khach": int(r["khach"] or 0),
            "tin": int(r["tin"] or 0),
            "tu_xu_ly": int(r["tu_xu_ly"]),
            "chuyen_nguoi": int(r["chuyen_nguoi"]),
            "cho_duyet": int(r["cho_duyet"]),
            "ty_le_tu_xu_ly": round(int(r["tu_xu_ly"]) / tong, 4),
            "ty_le_chuyen_nguoi": round(int(r["chuyen_nguoi"]) / tong, 4),
            "co_can_cu": round(int(q.get("co_can_cu") or 0) / tra_loi, 4) if tra_loi else None,
            "tre_tb_ms": int(_num(q.get("tre_tb"))),
            "chi_phi": round(_num(r["chi_phi"]), 6),
            "chi_phi_moi_hoi_thoai": round(_num(r["chi_phi"]) / tong, 6),
            "gan_nhat": r["gan_nhat"].isoformat() if r["gan_nhat"] else None,
        })

    return {
        "ngay": ngay,
        "kenh": kenh,
        "tong": {
            "hoi_thoai": sum(k["hoi_thoai"] for k in kenh),
            "khach": sum(k["khach"] for k in kenh),
            "chi_phi": round(sum(k["chi_phi"] for k in kenh), 6),
            "so_kenh": len(kenh),
        },
    }

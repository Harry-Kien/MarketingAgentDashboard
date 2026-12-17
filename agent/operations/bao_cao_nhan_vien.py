"""
Hiệu suất từng nhân viên trong một khoảng ngày: câu SQL và cách đọc một dòng.

Dùng chung cho màn Nhân viên, màn Phân tích và tệp xuất — ba nơi mà ra ba con
số khác nhau thì không ai tin con số nào.
"""
from __future__ import annotations

from typing import Any

from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu, sql_nen_tang_tin_cay


MUI_GIO = "Asia/Ho_Chi_Minh"


_SQL_NEN_TANG_HP = sql_nen_tang_tin_cay("c.nen_tang", "tk_hp.channel", "c.channel")


# Phạm vi hội thoại dùng chung cho `/api/phan-tich`, `/api/bao-cao/nhan-vien`
# và `/api/bao-cao/nhan-vien.xlsx`. Tham số:
#   $1 tu, $2 den, $3 xem mọi kênh, $4 người hỏi,
#   $5 account_id, $6 kenh (nền tảng), $7 nhan_vien, $8 ho_so.
# Hội thoại chưa gắn tài khoản kênh (`account_id IS NULL`) chỉ hiển thị cho
# tài khoản có `hoi_thoai.xem_tat_ca` ($3 = true).
HP_BAO_CAO = f"""
    SELECT c.id FROM conversations c
    LEFT JOIN channel_accounts tk_hp ON tk_hp.id = c.account_id, khoang k
    WHERE c.channel <> 'phong_thu'
      AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
      AND c.created_at < k.den
      AND ($3::bool OR EXISTS (SELECT 1 FROM account_memberships am
                               WHERE am.account_id = c.account_id AND am.user_id = $4))
      AND ($5::uuid IS NULL OR c.account_id = $5)
      AND ($6::text IS NULL OR {_SQL_NEN_TANG_HP} = $6)
      AND ($7::uuid IS NULL
           OR EXISTS (SELECT 1 FROM conversation_assignments ca
                      WHERE ca.conversation_id = c.id AND ca.assigned_user_id = $7
                        AND ca.started_at < k.den
                        AND (ca.ended_at IS NULL OR ca.ended_at >= k.tu))
           OR EXISTS (SELECT 1 FROM messages ms
                      WHERE ms.conversation_id = c.id AND ms.gui_boi = $7
                        AND ms.created_at >= k.tu AND ms.created_at < k.den))
      AND ($8::text IS NULL
           OR EXISTS (SELECT 1 FROM messages ma
                      WHERE ma.conversation_id = c.id AND ma.role = 'agent'
                        AND ma.ho_so_da_ghi
                        AND ma.created_at >= k.tu AND ma.created_at < k.den
                        AND CASE WHEN $8 = 'mac_dinh' THEN ma.agent_ho_so_id IS NULL
                                 ELSE ma.agent_ho_so_id::text = $8 END))
"""


_SQL_MAU = f"""
WITH khoang AS (
    SELECT ($1::date)::timestamp AT TIME ZONE '{MUI_GIO}' AS tu,
           ($2::date + 1)::timestamp AT TIME ZONE '{MUI_GIO}' AS den
),
/*PHAM_VI*/
giao AS (
    SELECT ca.assigned_user_id AS uid, ca.conversation_id, ca.started_at, ca.ended_at
    FROM conversation_assignments ca, khoang
    WHERE ca.assigned_user_id IS NOT NULL
      AND ca.started_at >= khoang.tu AND ca.started_at < khoang.den
      /*LOC_GIAO*/
),
phan_hoi AS (
    SELECT g.uid,
           extract(epoch FROM (
               SELECT min(m.created_at) FROM messages m
               WHERE m.conversation_id = g.conversation_id
                 AND m.gui_boi = g.uid AND m.created_at >= g.started_at
           ) - g.started_at) AS giay
    FROM giao g
),
tin AS (
    SELECT m.gui_boi AS uid, count(*) AS so
    FROM messages m, khoang
    WHERE m.gui_boi IS NOT NULL
      AND m.created_at >= khoang.tu AND m.created_at < khoang.den
      /*LOC_TIN*/
    GROUP BY 1
),
don AS (
    SELECT g.uid, count(DISTINCT o.id) AS so
    FROM giao g JOIN orders o
      ON o.conversation_id = g.conversation_id
     AND o.created_at >= g.started_at AND o.trang_thai <> 'da_huy'
    , khoang
    WHERE o.created_at < khoang.den
    GROUP BY 1
),
diem AS (
    SELECT c.nguoi_xu_ly AS uid, avg(c.diem) AS tb, count(*) AS so
    FROM csat c, khoang
    WHERE c.diem IS NOT NULL
      AND c.tra_loi_luc >= khoang.tu AND c.tra_loi_luc < khoang.den
      /*LOC_DIEM*/
    GROUP BY 1
),
-- Trễ SLA tính cho người ĐANG CẦM hội thoại lúc vi phạm xảy ra, trong
-- khoảng ngày của báo cáo. Bản trước nối mọi vi phạm của hội thoại với mọi
-- lượt giao: vi phạm xảy ra trước khi người ấy nhận bị tính cho họ, và hội
-- thoại giao ba lần thì một vi phạm thành ba (rà soát 20.11.2026).
tre AS (
    SELECT g.uid, count(DISTINCT s.id) AS so
    FROM giao g JOIN sla_events s
      ON s.conversation_id = g.conversation_id
     AND s.kind IN ('first_response_breached', 'resolution_breached')
     AND s.created_at >= g.started_at
     AND (g.ended_at IS NULL OR s.created_at < g.ended_at)
    , khoang
    WHERE s.created_at >= khoang.tu AND s.created_at < khoang.den
    GROUP BY 1
),
tong AS (
    SELECT n.id, n.ho_ten, n.ten_dang_nhap,
           (SELECT count(DISTINCT conversation_id) FROM giao WHERE uid = n.id) AS hoi_thoai,
           coalesce(tin.so, 0) AS tin_gui,
           (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY giay)
              FROM phan_hoi WHERE uid = n.id AND giay IS NOT NULL) AS phan_hoi_trung_vi,
           (SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY giay)
              FROM phan_hoi WHERE uid = n.id AND giay IS NOT NULL) AS phan_hoi_p90,
           (SELECT count(*) FROM phan_hoi WHERE uid = n.id AND giay IS NULL) AS chua_phan_hoi,
           coalesce(don.so, 0) AS don,
           coalesce(tre.so, 0) AS tre_sla,
           diem.tb AS csat_tb, coalesce(diem.so, 0) AS csat_so
    FROM nguoi_dung n
    LEFT JOIN tin ON tin.uid = n.id
    LEFT JOIN don ON don.uid = n.id
    LEFT JOIN tre ON tre.uid = n.id
    LEFT JOIN diem ON diem.uid = n.id
)
SELECT * FROM tong
-- Người bị khoá vẫn hiện nếu CÓ số liệu trong khoảng: nghỉ việc giữa tháng
-- không xoá được công của nửa tháng đầu.
WHERE (hoi_thoai > 0 OR tin_gui > 0
   OR id IN (SELECT id FROM nguoi_dung WHERE NOT khoa))
   /*LOC_NGUOI*/
ORDER BY tin_gui DESC, hoi_thoai DESC, ho_ten
"""


def sql_hieu_suat(pham_vi: str = "", loc_nguoi: str = "") -> str:
    """
    Câu báo cáo, tuỳ chọn thu hẹp theo một tập hội thoại.

    `pham_vi`: thân một CTE trả cột `id` — những hội thoại được tính (màn
    Phân tích lọc theo kênh, phạm vi tầm nhìn, hồ sơ AI). `loc_nguoi`: một
    vế `AND ...` trên cột `id` của nhân viên. Bỏ trống cả hai = đúng báo cáo
    gốc. MỘT câu cho hai màn: hai bản chép là hai định nghĩa "trễ SLA" sẽ
    lệch nhau ở lần sửa sau — đúng chuyện vừa xảy ra với vế trễ.

    Vế `tre` không cần lọc riêng: nó nối qua `giao`, đã lọc.
    """
    sql = _SQL_MAU
    if pham_vi:
        loc = "AND {cot} IN (SELECT id FROM pham_vi)"
        sql = (sql.replace("/*PHAM_VI*/", f"pham_vi AS ({pham_vi}),")
               .replace("/*LOC_GIAO*/", loc.format(cot="ca.conversation_id"))
               .replace("/*LOC_TIN*/", loc.format(cot="m.conversation_id"))
               .replace("/*LOC_DIEM*/", loc.format(cot="c.conversation_id")))
    return sql.replace("/*LOC_NGUOI*/", loc_nguoi)


def _so(x) -> float | None:
    return None if x is None else round(float(x), 1)


def dong_hieu_suat(rows) -> list[dict[str, Any]]:
    return [{
        "id": str(r["id"]), "ho_ten": r["ho_ten"] or r["ten_dang_nhap"],
        "ten_dang_nhap": r["ten_dang_nhap"], "hoi_thoai": r["hoi_thoai"],
        "tin_gui": r["tin_gui"], "phan_hoi_trung_vi_giay": _so(r["phan_hoi_trung_vi"]),
        "phan_hoi_p90_giay": _so(r["phan_hoi_p90"]), "chua_phan_hoi": r["chua_phan_hoi"],
        "don": r["don"], "tre_sla": r["tre_sla"],
        "csat_tb": None if r["csat_tb"] is None else round(float(r["csat_tb"]), 2),
        "csat_so": r["csat_so"],
    } for r in rows]

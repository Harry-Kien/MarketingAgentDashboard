"""
Màn Phân tích: hội thoại, khách, nhân viên, AI theo hồ sơ, tin nhắn, SLA.

MỌI CON SỐ ĐẾM THEO SỰ KIỆN, KHÔNG THEO ẢNH CHỤP TRẠNG THÁI
-----------------------------------------------------------
Số "tự xử lý" cũ (`/api/overview`, `/api/analytics/khach`) đếm hội thoại có
`status = 'auto'` LÚC NÀY. Duyệt một bản nháp AI lật `assist` → `auto`
(outbox.py), nên hội thoại người phải đọc và bấm duyệt từng câu cũng thành
"AI tự xử lý" — con số tô hồng đúng thứ nó sinh ra để đo. Ở đây mỗi con số
đếm một SỰ KIỆN có thời điểm (tin nhắn, `events`, `sla_events`) rơi trong
khoảng ngày, nên hỏi lại tuần trước vẫn ra đúng số của tuần trước.

Ngoại lệ có ghi nhãn: "đang mở" và "quá hạn bây giờ" là ảnh chụp lúc hỏi.

KHOẢNG NGÀY: [0h ngày `tu`, 0h ngày sau `den`) giờ Việt Nam — cùng quy ước
với `bao_cao_nhan_vien.py`.

BỘ LỌC (áp cho MỌI phần, qua CTE `hp` — "hội thoại trong phạm vi")
-----------------------------------------------------------------
- Phạm vi tầm nhìn: không có `hoi_thoai.xem_tat_ca` thì chỉ hội thoại của
  kênh mình là thành viên (`account_memberships`) — cùng mệnh đề với
  `/api/overview`. Báo cáo không được là cửa sau của danh sách hội thoại.
- `account_id`: một tài khoản kênh. `kenh`: nền tảng gốc
  (`coalesce(nen_tang, channel)`, như `/api/analytics/khach`).
- `nhan_vien`: hội thoại người ấy được giao (lượt giao chồng lên khoảng
  ngày) hoặc đã gửi tin trong khoảng.
- `ho_so`: hội thoại có ít nhất một tin AI trong khoảng do hồ sơ ấy viết
  (`mac_dinh` = chạy hồ sơ Mặc định). Hồ sơ chụp lúc tin được ghi
  (migration 0054), không phải hồ sơ đang gán cho kênh.
- Phòng thử (`channel = 'phong_thu'`) không bao giờ tính.

ĐỊNH NGHĨA — xem thêm docs/phan-tich.md
---------------------------------------
Hội thoại
  moi            hội thoại TẠO trong khoảng.
  hoat_dong      hội thoại có ít nhất một tin (mọi vai) trong khoảng.
  giai_quyet     số LƯỢT giải quyết: sự kiện `conversation.resolved` trong
                 khoảng (một hội thoại giải quyết, mở lại, giải quyết lại = 2).
  tu_giai_quyet  phần trong số trên do worker tự đóng vì nhàn rỗi.
  ty_le_xu_ly    hội thoại (khác nhau) được giải quyết / hội thoại có hoạt động.
  mo_lai         sự kiện `conversation.reopened` (ghi từ 20.11.2026 — trước
                 đó không có dấu vết, nên khoảng cũ hơn ra 0 chứ không phải
                 "không ai mở lại").
  chuyen_nguoi   hội thoại có sự kiện `conversation.escalated` trong khoảng.
  tiep_quan      hội thoại có sự kiện `conversation.takeover` trong khoảng.
  dang_mo        ẢNH CHỤP: hội thoại open/pending lúc hỏi.

Khách: khách (contact) có ít nhất một tin KHÁCH gửi trong khoảng. `moi` =
  `contacts.first_seen` trong khoảng; `quay_lai` = thấy lần đầu trước khoảng.

"Có người can thiệp" (dùng cho AI và `/api/overview`): trong khoảng, hội
  thoại có sự kiện chuyển người hoặc tiếp quản, HOẶC có tin nhân viên gửi,
  HOẶC có bản nháp AI được người duyệt (`messages.duyet_luc`, 0052). Duyệt
  nháp là can thiệp: ở chế độ Gợi ý không câu nào tới khách mà không qua
  tay người, và gọi đó là "AI tự lo" là đúng lỗi của con số cũ.

AI theo hồ sơ — mỗi hội thoại có tin AI trong khoảng quy cho hồ sơ của tin
  AI ĐẦU TIÊN trong khoảng:
  hoi_thoai      hội thoại có tin AI (gửi hay nháp) trong khoảng.
  tu_giai_quyet  được giải quyết trong khoảng VÀ không có người can thiệp.
  can_nguoi      có người can thiệp (dù sau đó có giải quyết hay không).
  dang_do        chưa giải quyết, chưa ai can thiệp — chưa có kết cục.
  ty_le_thanh_cong = tu_giai_quyet / (tu_giai_quyet + can_nguoi): chỉ tính
                 hội thoại ĐÃ có kết cục. Chia cho mọi hội thoại thì hội
                 thoại đang dở kéo tỉ lệ xuống; bỏ hẳn chúng mà không nói thì
                 tỉ lệ đẹp hơn thực tế — nên `dang_do` trả kèm.
  ty_le_can_nguoi = can_nguoi / hoi_thoai.
  ai_tu_chuyen   hội thoại AI tự chuyển người (`conversation.escalated`).
  ty_le_co_can_cu / ty_le_khong_can_cu: trên tin AI DO MODEL SINH (`model`
                 khác rỗng) — câu cố định (báo chuyển người, câu chào AI)
                 không qua tra cứu, đếm vào là méo tỉ lệ. KHÔNG báo "độ tin
                 cậy" của model: con số ấy do chính model tự chấm, hiện thành
                 phần trăm là mời người đọc tin nó như xác suất đúng (phiếu
                 việc của chủ dự án 20.11.2026).
  chi_phi_usd    tổng `messages.cost_usd` của tin AI trong khoảng.
  tu_dong_hoa (tổng) = hội thoại AI tự giải quyết / hội thoại có hoạt động.

Tin nhắn — theo nền tảng × vai, tin TẠO trong khoảng:
  nhan           chiều vào (`direction = 'inbound'`).
  gui            chiều ra ĐÃ tới kênh (`delivery_status = 'sent'`).
  loi            chiều ra hỏng (`failed`, `dead`).
  chua_gui       chiều ra còn lại: nháp chờ duyệt, đang xếp hàng.
  Nháp được duyệt về sau vẫn mang thời điểm tạo nháp.

SLA
  ty_le_dung_han_* = đạt / (đạt + trễ), sự kiện `*_met` / `*_breached` ghi
                 trong khoảng. Chỉ tính mục tiêu CÓ hạn (`due_at` khác NULL):
                 outbox ghi `first_response_met` cả cho hội thoại không có
                 chính sách SLA, đếm vào là "đúng hạn" một hạn không tồn tại.
  canh_bao_*     sự kiện cảnh báo sớm (ngưỡng SLA_NGUONG_CANH_BAO) trong khoảng.
  qua_han_*      ẢNH CHỤP: hội thoại đang mở đã quá hạn, lúc hỏi.
  Ba thước đo THỜI GIAN — trung bình kèm trung vị (một ca bỏ quên qua đêm
  kéo trung bình lên vài tiếng), lọc theo lúc KẾT THÚC rơi trong khoảng:
  phan_hoi_dau   từ lúc bắt đầu chu kỳ SLA (`started`, lui về lúc tạo hội
                 thoại ở chu kỳ 1) tới lúc gửi xong tin đầu tiên của AI hoặc
                 nhân viên; tách AI / nhân viên / không rõ (sự kiện trước
                 20.11.2026 không ghi ai trả lời).
  phan_hoi_sau_chuyen_giao  từ sự kiện `conversation.escalated` (lần đầu
                 trong khoảng của mỗi hội thoại) tới tin NHÂN VIÊN đầu tiên
                 sau đó; `chua_phan_hoi` = chuyển rồi mà chưa ai nhắn.
  thoi_gian_giai_quyet  từ lúc bắt đầu lượt phục vụ (tạo hội thoại, hoặc
                 lần mở lại gần nhất) tới sự kiện `conversation.resolved`.
  Mỗi thước đo theo CHẾ ĐỘ của mục tiêu SLA tương ứng (`sla_muc_tieu`,
  mục 15 — 22.11.2026): giờ làm việc của lịch chung, hoặc 24/7 — cùng lịch
  với hạn của chính mục tiêu ấy. `che_do_muc_tieu` trả kèm để màn hình nói
  rõ con số đo theo cách nào.
  Phản hồi đầu chỉ tính PHẢN HỒI THẬT (tin AI hoặc nhân viên); tin `system`
  — thông báo AI, câu báo chuyển người/ngoài giờ, tin mẫu tự động — là xác
  nhận tự động, không bao giờ đạt hạn (`phan_hoi_that.py`). Tách AI khỏi
  nhân viên để câu trả lời AI 2 giây không che ca chờ người 40 phút.
  chuyen_giao   MỤC TIÊU phản hồi sau chuyển giao (`sla_chuyen_giao`, 0062):
                mỗi LƯỢT chuyển một hạn. dung_han / tre_han đếm lượt có hạn
                chốt trong khoảng (trễ tính ở lúc vi phạm được ghi, hoặc lúc
                nhân viên nhắn muộn); canh_bao theo lúc cảnh báo; khong_han =
                chính sách không đặt số phút; thoi_gian = lúc chuyển → tin
                nhân viên chốt lượt. Thước đo `phan_hoi_sau_chuyen_giao` cũ
                (theo sự kiện, có cả dữ liệu trước 0062) giữ nguyên bên cạnh.
  AI và nhân viên trong GIẢI QUYẾT: lượt giải quyết (và sự kiện đạt / trễ
                hạn giải quyết) quy cho nhân viên nếu trong lượt phục vụ có
                người can thiệp (`co_nguoi_can_thiep`), không thì cho AI.
"""
from __future__ import annotations

import statistics
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from agent import db
from agent.core.lien_he_nhom import sql_khong_phai_nhom, sql_la_nhom
from agent.core.nen_tang import (
    THU_TU_NEN_TANG,
    TEN_NEN_TANG,
    chuan_hoa_nen_tang,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_tai_khoan_phong_thu,
    sql_nen_tang_tin_cay,
)
from agent.omnichannel import sla_muc_tieu
from agent.omnichannel.sla import thoi_gian_sla_da_tieu_thu

from .bao_cao_nhan_vien import (
    HP_BAO_CAO as _HP,
    MUI_GIO,
    _khoang,
    dong_hieu_suat,
    kiem_ho_so as _kiem_ho_so,
    sql_hieu_suat,
)
from .phu_thuoc import _xem_tat_ca_kenh, can_quyen

router = APIRouter(prefix="/api/phan-tich", tags=["phan-tich"])


def co_nguoi_can_thiep(cot: str, tu: str, den: str) -> str:
    """
    Biểu thức SQL: hội thoại `cot` có người can thiệp trong [tu, den).

    MỘT định nghĩa cho màn Phân tích và ô "AI tự lo" của `/api/overview` —
    hai bản chép là hai con số lệch nhau ngay lần sửa đầu tiên.
    """
    return f"""(
        EXISTS (SELECT 1 FROM events e_nguoi
                WHERE e_nguoi.ref_id = {cot}
                  AND e_nguoi.kind IN ('conversation.escalated', 'conversation.takeover')
                  AND e_nguoi.created_at >= {tu} AND e_nguoi.created_at < {den})
        OR EXISTS (SELECT 1 FROM messages m_nguoi
                   WHERE m_nguoi.conversation_id = {cot}
                     AND ((m_nguoi.role = 'staff'
                           AND m_nguoi.created_at >= {tu} AND m_nguoi.created_at < {den})
                          OR (m_nguoi.duyet_luc >= {tu} AND m_nguoi.duyet_luc < {den}))))"""


# Tham số chung của mọi câu: $1 tu, $2 den, $3 xem mọi kênh, $4 người hỏi,
# $5 tài khoản kênh, $6 nền tảng, $7 nhân viên, $8 hồ sơ AI. Mọi câu đều
# nhắc đủ tám (qua `_HP`) — Postgres từ chối tham số không ai dùng tới.
_KHOANG = f"""khoang AS (
    SELECT ($1::date)::timestamp AT TIME ZONE '{MUI_GIO}' AS tu,
           ($2::date + 1)::timestamp AT TIME ZONE '{MUI_GIO}' AS den
)"""

_DAU = f"WITH {_KHOANG}, hp AS ({_HP})"

# Hồ sơ của một tin AI, dạng khoá: `khong_ro` (tin trước 0054), `mac_dinh`,
# hoặc id hồ sơ.
_KHOA_HO_SO = ("CASE WHEN NOT m.ho_so_da_ghi THEN 'khong_ro' "
               "WHEN m.agent_ho_so_id IS NULL THEN 'mac_dinh' "
               "ELSE m.agent_ho_so_id::text END")

_SQL_HOI_THOAI = _DAU + f"""
SELECT
  (SELECT count(*) FROM conversations c JOIN hp ON hp.id = c.id, khoang k
    WHERE c.created_at >= k.tu) AS moi,
  (SELECT count(DISTINCT m.conversation_id) FROM messages m JOIN hp ON hp.id = m.conversation_id,
          khoang k WHERE m.created_at >= k.tu AND m.created_at < k.den) AS hoat_dong,
  (SELECT count(DISTINCT c.id) FROM messages m
    JOIN hp ON hp.id = m.conversation_id
    JOIN conversations c ON c.id = m.conversation_id, khoang k
    WHERE m.created_at >= k.tu AND m.created_at < k.den
      AND (coalesce(c.thread_type, 0) = 1
           OR (c.contact_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM contacts ct WHERE ct.id = c.contact_id AND {sql_la_nhom("ct")})))) AS hoat_dong_nhom,
  (SELECT count(DISTINCT c.id) FROM messages m
    JOIN hp ON hp.id = m.conversation_id
    JOIN conversations c ON c.id = m.conversation_id, khoang k
    WHERE m.created_at >= k.tu AND m.created_at < k.den
      AND c.contact_id IS NULL AND coalesce(c.thread_type, 0) <> 1) AS hoat_dong_chua_gan_khach,
  (SELECT count(*) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS giai_quyet,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS hoi_thoai_giai_quyet,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved'
      AND e.created_at >= k.tu AND e.created_at < k.den
      AND EXISTS (SELECT 1 FROM messages m
                  WHERE m.conversation_id = e.ref_id
                    AND m.created_at >= k.tu AND m.created_at < k.den)) AS hoi_thoai_giai_quyet_hoat_dong,
  (SELECT count(*) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved' AND e.detail ->> 'tu_dong' = 'true'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS tu_giai_quyet,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved' AND e.detail ->> 'tu_dong' = 'true'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS hoi_thoai_tu_giai_quyet,
  (SELECT count(*) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.reopened'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS mo_lai,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.reopened'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS hoi_thoai_mo_lai,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.escalated'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS chuyen_nguoi,
  (SELECT count(DISTINCT e.ref_id) FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.takeover'
      AND e.created_at >= k.tu AND e.created_at < k.den) AS tiep_quan,
  (SELECT count(*) FROM conversations c JOIN hp ON hp.id = c.id
    WHERE c.state IN ('open', 'pending')) AS dang_mo
"""

_SQL_THEO_NGAY = _DAU + f""",
ai_ngay AS (
    SELECT DISTINCT (m.created_at AT TIME ZONE '{MUI_GIO}')::date AS d, m.conversation_id
    FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
    WHERE m.role = 'agent' AND m.created_at >= k.tu AND m.created_at < k.den
),
nguoi_ngay AS (
    SELECT DISTINCT d, conversation_id FROM (
        SELECT (e.created_at AT TIME ZONE '{MUI_GIO}')::date AS d, e.ref_id AS conversation_id
        FROM events e, khoang k
        WHERE e.kind IN ('conversation.escalated', 'conversation.takeover')
          AND e.created_at >= k.tu AND e.created_at < k.den
        UNION ALL
        SELECT (m.created_at AT TIME ZONE '{MUI_GIO}')::date, m.conversation_id
        FROM messages m, khoang k
        WHERE m.role = 'staff' AND m.created_at >= k.tu AND m.created_at < k.den
        UNION ALL
        SELECT (m.duyet_luc AT TIME ZONE '{MUI_GIO}')::date, m.conversation_id
        FROM messages m, khoang k
        WHERE m.duyet_luc >= k.tu AND m.duyet_luc < k.den
    ) x
),
hd_ngay AS (
    SELECT (m.created_at AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(DISTINCT m.conversation_id) AS hoat_dong
    FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
    WHERE m.created_at >= k.tu AND m.created_at < k.den GROUP BY 1
),
kh_ngay AS (
    SELECT (m.created_at AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(DISTINCT c.contact_id) AS khach
    FROM messages m JOIN hp ON hp.id = m.conversation_id
    JOIN conversations c ON c.id = m.conversation_id
    JOIN contacts ct ON ct.id = c.contact_id, khoang k
    WHERE m.role = 'customer' AND c.contact_id IS NOT NULL
      AND coalesce(c.thread_type, 0) <> 1
      AND m.created_at >= k.tu AND m.created_at < k.den
      AND {sql_khong_phai_nhom("ct")}
    GROUP BY 1
),
moi_ngay AS (
    SELECT (c.created_at AT TIME ZONE '{MUI_GIO}')::date AS d, count(*) AS so
    FROM conversations c JOIN hp ON hp.id = c.id, khoang k
    WHERE c.created_at >= k.tu GROUP BY 1
),
xong_ngay AS (
    SELECT (e.created_at AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(*) AS so,
           count(DISTINCT e.ref_id) AS hoi_thoai_giai_quyet
    FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved'
      AND e.created_at >= k.tu AND e.created_at < k.den GROUP BY 1
),
ai_tong AS (
    SELECT a.d, count(*) AS ai,
           count(*) FILTER (WHERE n.conversation_id IS NOT NULL) AS can_nguoi
    FROM ai_ngay a LEFT JOIN nguoi_ngay n
      ON n.d = a.d AND n.conversation_id = a.conversation_id
    GROUP BY a.d
),
-- Xu hướng SLA: cùng định nghĩa "đạt/trễ" với ô tổng (chỉ mục tiêu có hạn),
-- bao gồm cả vi phạm phản hồi sau chuyển giao (`sla_chuyen_giao`).
sla_ngay AS (
    SELECT (s.created_at AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(*) FILTER (WHERE s.kind = 'first_response_met' AND s.due_at IS NOT NULL) AS dau_dat,
           count(*) FILTER (WHERE s.kind = 'first_response_breached') AS dau_tre,
           count(*) FILTER (WHERE s.kind = 'resolution_met' AND s.due_at IS NOT NULL) AS xong_dat,
           count(*) FILTER (WHERE s.kind = 'resolution_breached') AS xong_tre
    FROM sla_events s JOIN hp ON hp.id = s.conversation_id, khoang k
    WHERE s.created_at >= k.tu AND s.created_at < k.den GROUP BY 1
),
cg_ngay AS (
    SELECT (coalesce(g.vi_pham_luc, CASE WHEN g.ket_qua = 'tre' THEN g.ket_thuc_luc END)
            AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(*) AS cg_tre
    FROM sla_chuyen_giao g JOIN hp ON hp.id = g.conversation_id, khoang k
    WHERE coalesce(g.vi_pham_luc, CASE WHEN g.ket_qua = 'tre' THEN g.ket_thuc_luc END) >= k.tu
      AND coalesce(g.vi_pham_luc, CASE WHEN g.ket_qua = 'tre' THEN g.ket_thuc_luc END) < k.den
    GROUP BY 1
),
phi_ngay AS (
    SELECT (m.created_at AT TIME ZONE '{MUI_GIO}')::date AS d,
           count(*) AS so_tin,
           coalesce(sum(m.cost_usd), 0) AS chi_phi,
           coalesce(sum(m.tokens_in), 0) AS token_vao,
           coalesce(sum(m.tokens_out), 0) AS token_ra,
           coalesce(sum(m.cache_read), 0) AS token_cache
    FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
    WHERE m.role = 'agent' AND m.created_at >= k.tu AND m.created_at < k.den GROUP BY 1
)
SELECT g.d::date AS ngay,
       coalesce(moi_ngay.so, 0) AS moi,
       coalesce(hd_ngay.hoat_dong, 0) AS hoat_dong,
       coalesce(kh_ngay.khach, 0) AS khach,
       coalesce(xong_ngay.so, 0) AS giai_quyet,
       coalesce(xong_ngay.hoi_thoai_giai_quyet, 0) AS hoi_thoai_giai_quyet,
       coalesce(ai_tong.ai, 0) AS ai, coalesce(ai_tong.can_nguoi, 0) AS can_nguoi,
       coalesce(sla_ngay.dau_dat, 0) AS dau_dat, coalesce(sla_ngay.dau_tre, 0) AS dau_tre,
       coalesce(sla_ngay.xong_dat, 0) AS xong_dat, coalesce(sla_ngay.xong_tre, 0) AS xong_tre,
       coalesce(cg_ngay.cg_tre, 0) AS cg_tre,
       coalesce(phi_ngay.so_tin, 0) AS so_tin_ai,
       coalesce(phi_ngay.chi_phi, 0) AS chi_phi,
       coalesce(phi_ngay.token_vao, 0) AS token_vao,
       coalesce(phi_ngay.token_ra, 0) AS token_ra,
       coalesce(phi_ngay.token_cache, 0) AS token_cache
FROM generate_series($1::date, $2::date, interval '1 day') AS g(d)
LEFT JOIN moi_ngay ON moi_ngay.d = g.d::date
LEFT JOIN hd_ngay ON hd_ngay.d = g.d::date
LEFT JOIN kh_ngay ON kh_ngay.d = g.d::date
LEFT JOIN xong_ngay ON xong_ngay.d = g.d::date
LEFT JOIN ai_tong ON ai_tong.d = g.d::date
LEFT JOIN sla_ngay ON sla_ngay.d = g.d::date
LEFT JOIN cg_ngay ON cg_ngay.d = g.d::date
LEFT JOIN phi_ngay ON phi_ngay.d = g.d::date
ORDER BY 1
"""

_SQL_KHACH = _DAU + """,
kh AS (
    SELECT DISTINCT c.contact_id
    FROM messages m JOIN hp ON hp.id = m.conversation_id
    JOIN conversations c ON c.id = m.conversation_id, khoang k
    WHERE m.role = 'customer' AND c.contact_id IS NOT NULL
      AND coalesce(c.thread_type, 0) <> 1
      AND m.created_at >= k.tu AND m.created_at < k.den
)
SELECT count(*) AS tong,
       count(*) FILTER (WHERE ct.first_seen >= k.tu) AS moi,
       count(*) FILTER (WHERE ct.first_seen < k.tu) AS quay_lai
FROM kh JOIN contacts ct ON ct.id = kh.contact_id, khoang k
-- Nhóm Zalo không phải "khách mới" hay "khách quay lại" (mục 9.7).
WHERE """ + sql_khong_phai_nhom("ct") + "\n"

_SQL_AI = _DAU + f""",
tin_ai AS (
    SELECT m.conversation_id, m.created_at, m.grounded, m.cost_usd,
           coalesce(m.model, '') <> '' AS do_model, {_KHOA_HO_SO} AS ho_so
    FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
    WHERE m.role = 'agent' AND m.created_at >= k.tu AND m.created_at < k.den
      AND ($8::text IS NULL OR ({_KHOA_HO_SO}) = $8)
),
ht AS (
    SELECT DISTINCT ON (conversation_id) conversation_id, ho_so
    FROM tin_ai ORDER BY conversation_id, created_at
),
ket AS (
    SELECT ht.ho_so, ht.conversation_id,
           EXISTS (SELECT 1 FROM events e WHERE e.ref_id = ht.conversation_id
                   AND e.kind = 'conversation.resolved'
                   AND e.created_at >= k.tu AND e.created_at < k.den) AS xong,
           EXISTS (SELECT 1 FROM events e WHERE e.ref_id = ht.conversation_id
                   AND e.kind = 'conversation.escalated'
                   AND e.created_at >= k.tu AND e.created_at < k.den) AS ai_chuyen,
           {co_nguoi_can_thiep('ht.conversation_id', 'k.tu', 'k.den')} AS can_nguoi
    FROM ht, khoang k
),
theo_ht AS (
    SELECT ho_so, count(*) AS hoi_thoai,
           count(*) FILTER (WHERE xong AND NOT can_nguoi) AS tu_giai_quyet,
           count(*) FILTER (WHERE can_nguoi) AS can_nguoi,
           count(*) FILTER (WHERE NOT xong AND NOT can_nguoi) AS dang_do,
           count(*) FILTER (WHERE ai_chuyen) AS ai_tu_chuyen
    FROM ket GROUP BY ho_so
),
theo_tin AS (
    SELECT ho_so, count(*) AS tin,
           count(*) FILTER (WHERE do_model) AS tin_model,
           count(*) FILTER (WHERE do_model AND grounded IS TRUE) AS co_can_cu,
           count(*) FILTER (WHERE do_model AND grounded IS FALSE) AS khong_can_cu,
           count(*) FILTER (WHERE do_model AND grounded IS NULL) AS chua_danh_gia,
           coalesce(sum(cost_usd), 0) AS chi_phi
    FROM tin_ai GROUP BY ho_so
)
SELECT t.ho_so, hs.ten, t.tin, t.tin_model, t.co_can_cu, t.khong_can_cu, t.chua_danh_gia, t.chi_phi,
       coalesce(h.hoi_thoai, 0) AS hoi_thoai, coalesce(h.tu_giai_quyet, 0) AS tu_giai_quyet,
       coalesce(h.can_nguoi, 0) AS can_nguoi, coalesce(h.dang_do, 0) AS dang_do,
       coalesce(h.ai_tu_chuyen, 0) AS ai_tu_chuyen
FROM theo_tin t
LEFT JOIN theo_ht h ON h.ho_so = t.ho_so
LEFT JOIN agent_ho_so hs ON hs.id::text = t.ho_so
WHERE $8::text IS NULL OR t.ho_so = $8
ORDER BY t.tin DESC
"""

_SQL_NT_CONV = sql_nen_tang_tin_cay("c.nen_tang", "tk.channel", "c.channel")
_SQL_NT_DON_NGOAI = sql_nen_tang_tin_cay("o.channel")
_SQL_NT_DON_NGOAI_2 = sql_nen_tang_tin_cay("o2.channel")

_SQL_THEO_KENH = _DAU + f""",
tin_k AS (
    SELECT m.conversation_id,
           count(*) AS so_tin,
           count(*) FILTER (WHERE m.direction = 'inbound') AS tin_nhan,
           count(*) FILTER (WHERE m.direction <> 'inbound' AND m.delivery_status = 'sent') AS tin_gui,
           count(*) FILTER (WHERE m.direction <> 'inbound'
                            AND m.delivery_status IN ('failed', 'dead')) AS tin_loi,
           bool_or(m.role = 'customer') AS co_khach_nhan
    FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
    WHERE m.created_at >= k.tu AND m.created_at < k.den
    GROUP BY 1
)
SELECT {_SQL_NT_CONV} AS kenh,
       c.account_id,
       tk.display_name AS tai_khoan,
       count(*) FILTER (WHERE c.created_at >= k.tu AND c.created_at < k.den) AS hoi_thoai_moi,
       count(*) FILTER (WHERE coalesce(t.so_tin, 0) > 0) AS hoi_thoai_hoat_dong,
       count(DISTINCT CASE WHEN t.co_khach_nhan AND coalesce(c.thread_type, 0) <> 1
                                AND ct.id IS NOT NULL AND {sql_khong_phai_nhom("ct")}
                           THEN c.contact_id END) AS khach,
       coalesce(sum(t.tin_nhan), 0) AS tin_nhan,
       coalesce(sum(t.tin_gui), 0) AS tin_gui,
       coalesce(sum(t.tin_loi), 0) AS tin_loi
FROM conversations c
JOIN hp ON hp.id = c.id
LEFT JOIN channel_accounts tk ON tk.id = c.account_id
LEFT JOIN tin_k t ON t.conversation_id = c.id
LEFT JOIN contacts ct ON ct.id = c.contact_id, khoang k
GROUP BY 1, 2, 3
HAVING count(*) FILTER (WHERE c.created_at >= k.tu AND c.created_at < k.den) > 0
    OR count(*) FILTER (WHERE coalesce(t.so_tin, 0) > 0) > 0
ORDER BY hoi_thoai_hoat_dong DESC, hoi_thoai_moi DESC, 1
"""

_SQL_CHI_PHI_MODEL = _DAU + """
SELECT coalesce(nullif(m.model, ''), '(câu mẫu / không gọi model)') AS model,
       count(*) AS so_tin,
       coalesce(sum(m.cost_usd), 0) AS chi_phi,
       avg(m.latency_ms) FILTER (WHERE m.latency_ms IS NOT NULL) AS tre_tb,
       coalesce(sum(m.tokens_in), 0) AS token_vao,
       coalesce(sum(m.tokens_out), 0) AS token_ra,
       coalesce(sum(m.cache_read), 0) AS token_cache
FROM messages m JOIN hp ON hp.id = m.conversation_id, khoang k
WHERE m.role = 'agent' AND m.created_at >= k.tu AND m.created_at < k.den
GROUP BY 1
ORDER BY chi_phi DESC, so_tin DESC, 1
"""

_SQL_CHI_PHI_TOP = _DAU + f"""
SELECT c.id, c.customer_name, {_SQL_NT_CONV} AS kenh,
       tk.display_name AS tai_khoan,
       count(m.id) AS so_tin,
       coalesce(sum(m.cost_usd), 0) AS chi_phi,
       coalesce(sum(m.tokens_in), 0) AS token_vao,
       coalesce(sum(m.tokens_out), 0) AS token_ra
FROM messages m
JOIN hp ON hp.id = m.conversation_id
JOIN conversations c ON c.id = m.conversation_id
LEFT JOIN channel_accounts tk ON tk.id = c.account_id, khoang k
WHERE m.role = 'agent' AND m.created_at >= k.tu AND m.created_at < k.den
GROUP BY c.id, c.customer_name, {_SQL_NT_CONV}, tk.display_name
ORDER BY chi_phi DESC, so_tin DESC
LIMIT 5
"""

# Khối Hiệu quả bán hàng:
# - Đơn hàng gắn hội thoại lọc qua `hp` (đủ 6 tham số + account_memberships).
# - Đơn hàng chưa gắn hội thoại (`conversation_id IS NULL`) KHÔNG mặc định cho
#   nhân viên thường xem ($3 = true mới được xem) và KHÔNG bị gán sai khi lọc
#   theo tài khoản kênh / nhân viên / hồ sơ AI ($5, $7, $8).
_TT_DON_HIEN_TAI = """
    CASE WHEN o.trang_thai = 'da_huy' THEN 'da_huy'
         WHEN o.trang_thai = 'da_giao' OR o.trang_thai_giao_hang = 'delivered' THEN 'da_giao'
         ELSE o.trang_thai END
"""

_DON_PV = _DAU + f""",
don_pv AS (
    SELECT o.id, o.conversation_id, o.channel, o.items, o.tong_tien, o.trang_thai,
           o.so_tien_da_thu, o.da_thu_luc, o.created_at,
           {_TT_DON_HIEN_TAI} AS tt_hien_tai,
           {sql_nen_tang_tin_cay("c.nen_tang", "tk.channel", "c.channel", "o.channel")} AS kenh_goc,
           c.account_id AS tk_id,
           tk.display_name AS tk_ten
    FROM orders o
    LEFT JOIN conversations c ON c.id = o.conversation_id
    LEFT JOIN channel_accounts tk ON tk.id = c.account_id
    WHERE o.channel <> 'phong_thu'
      AND {sql_khong_phai_don_phong_thu("o")}
      AND (c.id IS NULL OR (c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu("c")}))
      AND (
        (o.conversation_id IS NOT NULL AND o.conversation_id IN (SELECT id FROM hp))
        OR (o.conversation_id IS NULL
            AND $3::bool
            AND $5::uuid IS NULL AND $7::uuid IS NULL AND $8::text IS NULL
            AND ($6::text IS NULL OR {_SQL_NT_DON_NGOAI} = $6))
      )
)"""

_SQL_BAN_HANG_TONG = _DON_PV + f""",
don_ky AS (
    SELECT * FROM don_pv d, khoang k
    WHERE d.created_at >= k.tu AND d.created_at < k.den
),
thu_ky AS (
    SELECT coalesce(sum(d.so_tien_da_thu), 0) AS so_tien_da_thu,
           count(*) AS so_don_thu
    FROM don_pv d, khoang k
    WHERE d.trang_thai <> 'da_huy'
      AND coalesce(d.so_tien_da_thu, 0) > 0
      AND d.da_thu_luc >= k.tu AND d.da_thu_luc < k.den
)
SELECT
  (SELECT count(*) FROM don_ky) AS tong_don,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai <> 'da_huy') AS khong_huy,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai = 'cho_duyet') AS cho_duyet,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai = 'da_chot') AS da_chot,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai = 'cho_dong_bo') AS cho_dong_bo,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai = 'da_giao') AS da_giao,
  (SELECT count(*) FROM don_ky WHERE tt_hien_tai = 'da_huy') AS da_huy,
  (SELECT coalesce(sum(tong_tien), 0) FROM don_ky WHERE tt_hien_tai <> 'da_huy') AS gia_tri_khong_huy,
  (SELECT count(*) FROM don_ky WHERE conversation_id IS NULL) AS don_ngoai_hoi_thoai,
  (SELECT count(DISTINCT d.conversation_id) FROM don_ky d, khoang k
    WHERE d.tt_hien_tai <> 'da_huy' AND d.conversation_id IS NOT NULL
      AND EXISTS (SELECT 1 FROM messages m
                  WHERE m.conversation_id = d.conversation_id
                    AND m.created_at >= k.tu AND m.created_at < k.den)) AS hoi_thoai_co_don,
  (SELECT so_tien_da_thu FROM thu_ky) AS so_tien_da_thu_ghi_nhan,
  (SELECT so_don_thu FROM thu_ky) AS so_don_ghi_nhan_thu,
  (SELECT count(*) FROM orders o2, khoang k
    WHERE o2.conversation_id IS NULL AND o2.channel <> 'phong_thu'
      AND {sql_khong_phai_don_phong_thu("o2")}
      AND o2.created_at >= k.tu AND o2.created_at < k.den
      AND $3::bool
      AND ($6::text IS NULL OR {_SQL_NT_DON_NGOAI_2} = $6)
      AND ($5::uuid IS NOT NULL OR $7::uuid IS NOT NULL OR $8::text IS NOT NULL)) AS don_ngoai_hoi_thoai_bi_loc
"""

_SQL_BAN_HANG_NGAY = _DON_PV + f""",
don_ngay AS (
    SELECT (d.created_at AT TIME ZONE '{MUI_GIO}')::date AS ngay,
           count(*) AS tong_don,
           count(*) FILTER (WHERE d.tt_hien_tai <> 'da_huy') AS khong_huy,
           count(*) FILTER (WHERE d.tt_hien_tai = 'da_huy') AS da_huy,
           coalesce(sum(d.tong_tien) FILTER (WHERE d.tt_hien_tai <> 'da_huy'), 0) AS gia_tri_khong_huy
    FROM don_pv d, khoang k
    WHERE d.created_at >= k.tu AND d.created_at < k.den
    GROUP BY 1
)
SELECT g.d::date AS ngay,
       coalesce(dn.tong_don, 0) AS tong_don,
       coalesce(dn.khong_huy, 0) AS khong_huy,
       coalesce(dn.da_huy, 0) AS da_huy,
       coalesce(dn.gia_tri_khong_huy, 0) AS gia_tri_khong_huy
FROM generate_series($1::date, $2::date, interval '1 day') AS g(d)
LEFT JOIN don_ngay dn ON dn.ngay = g.d::date
ORDER BY 1
"""

_SQL_BAN_HANG_SP = _DON_PV + """,
dong_sp AS (
    SELECT d.id AS order_id,
           coalesce(nullif(it ->> 'ma', ''), '(không mã)') AS ma,
           coalesce(nullif(it ->> 'ten', ''), nullif(it ->> 'ten_san_pham', ''),
                    nullif(it ->> 'ma', ''), 'Sản phẩm') AS ten,
           CASE WHEN (it ->> 'so_luong') ~ '^[0-9]+$'
                THEN (it ->> 'so_luong')::bigint ELSE 0 END AS so_luong,
           CASE WHEN (it ->> 'thanh_tien') ~ '^-?[0-9]+$'
                THEN (it ->> 'thanh_tien')::bigint
                WHEN (it ->> 'don_gia') ~ '^-?[0-9]+$' AND (it ->> 'so_luong') ~ '^[0-9]+$'
                THEN (it ->> 'don_gia')::bigint * (it ->> 'so_luong')::bigint
                ELSE 0 END AS thanh_tien
    FROM don_pv d, khoang k,
         LATERAL jsonb_array_elements(
             CASE WHEN jsonb_typeof(d.items) = 'array' THEN d.items ELSE '[]'::jsonb END
         ) AS it
    WHERE d.created_at >= k.tu AND d.created_at < k.den
      AND d.tt_hien_tai <> 'da_huy'
      AND jsonb_typeof(it) = 'object'
)
SELECT ma, max(ten) AS ten,
       count(DISTINCT order_id) AS so_don,
       coalesce(sum(so_luong), 0) AS so_luong,
       coalesce(sum(thanh_tien), 0) AS gia_tri
FROM dong_sp
WHERE so_luong > 0
GROUP BY ma
ORDER BY so_luong DESC, gia_tri DESC, ma ASC
LIMIT 10
"""

_SQL_BAN_HANG_KENH = _DON_PV + """
SELECT coalesce(d.kenh_goc, 'khong_ro') AS kenh,
       d.tk_id AS account_id,
       CASE WHEN d.conversation_id IS NULL THEN 'Ngoài hội thoại (chưa gắn tài khoản)'
            WHEN d.tk_id IS NULL THEN 'Chưa gắn tài khoản kênh'
            ELSE coalesce(d.tk_ten, 'Tài khoản đã xoá') END AS tai_khoan,
       (d.conversation_id IS NULL) AS ngoai_hoi_thoai,
       count(*) AS tong_don,
       count(*) FILTER (WHERE d.tt_hien_tai <> 'da_huy') AS khong_huy,
       count(*) FILTER (WHERE d.tt_hien_tai = 'da_giao') AS da_giao,
       count(*) FILTER (WHERE d.tt_hien_tai = 'da_huy') AS da_huy,
       coalesce(sum(d.tong_tien) FILTER (WHERE d.tt_hien_tai <> 'da_huy'), 0) AS gia_tri_khong_huy
FROM don_pv d, khoang k
WHERE d.created_at >= k.tu AND d.created_at < k.den
GROUP BY 1, 2, 3, 4
ORDER BY gia_tri_khong_huy DESC, tong_don DESC, 1
"""

_SQL_TIN = _DAU + f"""
SELECT {_SQL_NT_CONV} AS kenh, m.role AS vai,
       count(*) FILTER (WHERE m.direction = 'inbound') AS nhan,
       count(*) FILTER (WHERE m.direction <> 'inbound' AND m.delivery_status = 'sent') AS gui,
       count(*) FILTER (WHERE m.direction <> 'inbound'
                        AND m.delivery_status IN ('failed', 'dead')) AS loi,
       count(*) FILTER (WHERE m.direction <> 'inbound'
                        AND m.delivery_status NOT IN ('sent', 'failed', 'dead')) AS chua_gui
FROM messages m JOIN hp ON hp.id = m.conversation_id
JOIN conversations c ON c.id = m.conversation_id
LEFT JOIN channel_accounts tk ON tk.id = c.account_id, khoang k
WHERE m.created_at >= k.tu AND m.created_at < k.den
GROUP BY 1, 2 ORDER BY 1, 2
"""

_SQL_SLA = _DAU + """,
ev AS (
    SELECT s.kind, s.due_at FROM sla_events s JOIN hp ON hp.id = s.conversation_id, khoang k
    WHERE s.created_at >= k.tu AND s.created_at < k.den
)
SELECT
  (SELECT count(*) FROM ev WHERE kind = 'first_response_met' AND due_at IS NOT NULL) AS dau_dat,
  (SELECT count(*) FROM ev WHERE kind = 'first_response_breached') AS dau_tre,
  (SELECT count(*) FROM ev WHERE kind = 'first_response_warning') AS dau_canh_bao,
  (SELECT count(*) FROM ev WHERE kind = 'resolution_met' AND due_at IS NOT NULL) AS xong_dat,
  (SELECT count(*) FROM ev WHERE kind = 'resolution_breached') AS xong_tre,
  (SELECT count(*) FROM ev WHERE kind = 'resolution_warning') AS xong_canh_bao,
  (SELECT count(*) FROM conversations c JOIN hp ON hp.id = c.id
    WHERE c.state IN ('open', 'pending') AND c.first_responded_at IS NULL
      AND c.first_response_due_at < now()) AS qua_han_dau,
  (SELECT count(*) FROM conversations c JOIN hp ON hp.id = c.id
    WHERE c.state IN ('open', 'pending') AND c.resolved_at IS NULL
      AND c.resolution_due_at < now()) AS qua_han_xong,
  (SELECT count(*) FROM conversations c JOIN hp ON hp.id = c.id
    WHERE c.state IN ('open', 'pending')
      AND ((c.first_responded_at IS NULL AND c.first_response_due_at < now())
        OR (c.resolved_at IS NULL AND c.resolution_due_at < now()))) AS qua_han
"""

_SQL_PHAN_HOI = _DAU + """,
ph AS (
    SELECT s.kind, s.due_at,
           coalesce((s.detail ->> 'phan_hoi_luc')::timestamptz,
                    CASE WHEN s.kind = 'first_response_met' THEN s.created_at END) AS luc,
           coalesce(s.detail ->> 'vai', 'khong_ro') AS vai,
           s.detail ->> 'gui_boi' AS gui_boi,
           s.detail ->> 'ho_so' AS ho_so,
           coalesce((SELECT min(st.created_at) FROM sla_events st
                     WHERE st.conversation_id = s.conversation_id
                       AND st.chu_ky = s.chu_ky AND st.kind = 'started'),
                    CASE WHEN s.chu_ky = 1 THEN c.created_at END) AS bat_dau
    FROM sla_events s JOIN hp ON hp.id = s.conversation_id
    JOIN conversations c ON c.id = s.conversation_id, khoang k
    WHERE s.kind IN ('first_response_met', 'first_response_breached')
      AND s.created_at < k.den
      AND jsonb_typeof(s.detail) = 'object'
)
SELECT ph.kind, ph.due_at, ph.luc, ph.bat_dau, ph.vai,
       CASE WHEN ph.vai = 'staff' THEN ph.gui_boi END AS nv,
       CASE WHEN ph.vai = 'agent' THEN coalesce(ph.ho_so, 'mac_dinh') END AS hs
FROM ph, khoang k
WHERE ph.luc >= k.tu AND ph.luc < k.den
  AND ph.bat_dau IS NOT NULL AND ph.luc >= ph.bat_dau
"""

# Phản hồi sau chuyển giao: lần chuyển người ĐẦU TIÊN trong khoảng của mỗi
# hội thoại → tin nhân viên đầu tiên sau đó. Lấy lần đầu, không mọi lần: AI
# chuyển hai lần trước khi ai kịp nhắn thì cùng một tin nhân viên bị đếm hai
# lượt, một lượt trong đó ngắn giả tạo.
_SQL_CHUYEN_GIAO = _DAU + """,
cg AS (
    SELECT DISTINCT ON (e.ref_id) e.ref_id AS cid, e.created_at AS bat_dau
    FROM events e JOIN hp ON hp.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.escalated'
      AND e.created_at >= k.tu AND e.created_at < k.den
    ORDER BY e.ref_id, e.created_at
)
SELECT cg.bat_dau, m.created_at AS luc, m.gui_boi::text AS nv
FROM cg LEFT JOIN LATERAL (
    SELECT created_at, gui_boi FROM messages
    WHERE conversation_id = cg.cid AND role = 'staff' AND created_at >= cg.bat_dau
    ORDER BY created_at LIMIT 1
) m ON TRUE
"""

# Thời gian giải quyết: lượt phục vụ bắt đầu ở lúc tạo hội thoại, hoặc lần
# mở lại gần nhất TRƯỚC lúc giải quyết — không thì hội thoại mở lại sau ba
# tuần mang "thời gian giải quyết" ba tuần.
# `co_nguoi`: ai lo lượt ấy — AI một mình, hay có người can thiệp (cùng
# định nghĩa với phần AI). Cận trên +1 giây: tin nhân viên ghi cùng giây với
# lúc giải quyết vẫn là can thiệp.
_CO_NGUOI_LUOT = co_nguoi_can_thiep("x.cid", "x.bat_dau", "x.luc + interval '1 second'")

_SQL_TG_GIAI_QUYET = _DAU + """
SELECT x.luc, x.bat_dau, """ + _CO_NGUOI_LUOT + """ AS co_nguoi
FROM (
    SELECT e.ref_id AS cid, e.created_at AS luc,
           greatest(c.created_at, coalesce(
               (SELECT max(r.created_at) FROM events r
                WHERE r.ref_id = e.ref_id AND r.kind = 'conversation.reopened'
                  AND r.created_at < e.created_at), c.created_at)) AS bat_dau
    FROM events e JOIN hp ON hp.id = e.ref_id
    JOIN conversations c ON c.id = e.ref_id, khoang k
    WHERE e.kind = 'conversation.resolved'
      AND e.created_at >= k.tu AND e.created_at < k.den
) x
"""

# Đạt / trễ hạn giải quyết theo AI hay nhân viên: cùng sự kiện với ô tổng
# (`_SQL_SLA`), quy theo có người can thiệp từ đầu chu kỳ tới lúc ghi sự kiện.
_SQL_XONG_THEO_VAI = _DAU + """
SELECT x.kind, """ + _CO_NGUOI_LUOT + """ AS co_nguoi
FROM (
    SELECT s.conversation_id AS cid, s.kind, s.created_at AS luc,
           coalesce((SELECT min(st.created_at) FROM sla_events st
                     WHERE st.conversation_id = s.conversation_id
                       AND st.chu_ky = s.chu_ky AND st.kind = 'started'),
                    c.created_at) AS bat_dau
    FROM sla_events s JOIN hp ON hp.id = s.conversation_id
    JOIN conversations c ON c.id = s.conversation_id, khoang k
    WHERE s.created_at >= k.tu AND s.created_at < k.den
      AND (s.kind = 'resolution_breached'
           OR (s.kind = 'resolution_met' AND s.due_at IS NOT NULL))
) x
"""

# Mục tiêu phản hồi sau chuyển giao — mỗi lượt một dòng (`sla_chuyen_giao`).
# Lượt đang chờ luôn được lấy (ảnh chụp "đang chờ / đang quá hạn").
_SQL_CG = _DAU + """,
g AS (
    SELECT g.*, coalesce(g.vi_pham_luc,
                         CASE WHEN g.ket_qua = 'tre' THEN g.ket_thuc_luc END) AS luc_tre
    FROM sla_chuyen_giao g JOIN hp ON hp.id = g.conversation_id
)
SELECT g.ket_qua, g.bat_dau, g.due_at, g.phan_hoi_luc, g.phan_hoi_boi::text AS nv,
       coalesce(g.ket_qua = 'dat' AND g.ket_thuc_luc >= k.tu AND g.ket_thuc_luc < k.den,
                false) AS dat,
       coalesce(g.luc_tre >= k.tu AND g.luc_tre < k.den, false) AS tre,
       coalesce(g.canh_bao_luc >= k.tu AND g.canh_bao_luc < k.den, false) AS canh_bao,
       coalesce(g.ket_qua = 'khong_han' AND g.ket_thuc_luc >= k.tu AND g.ket_thuc_luc < k.den,
                false) AS khong_han,
       coalesce(g.ket_thuc_ly_do = 'phan_hoi' AND g.phan_hoi_luc >= k.tu
                AND g.phan_hoi_luc < k.den, false) AS do_duoc,
       (g.ket_thuc_luc IS NULL) AS dang_cho,
       coalesce(g.ket_thuc_luc IS NULL AND g.due_at < now(), false) AS qua_han
FROM g, khoang k
WHERE g.ket_thuc_luc IS NULL
   OR (g.ket_thuc_luc >= k.tu AND g.ket_thuc_luc < k.den)
   OR (g.luc_tre >= k.tu AND g.luc_tre < k.den)
   OR (g.canh_bao_luc >= k.tu AND g.canh_bao_luc < k.den)
"""


def _ti_le(tu: int, mau: int) -> float | None:
    return round(tu / mau, 4) if mau else None


def _so(x) -> float | None:
    return None if x is None else round(float(x), 1)


def _ten_ho_so(khoa: str, ten: str | None) -> str:
    if khoa == "mac_dinh":
        return "Mặc định"
    if khoa == "khong_ro":
        return "Không rõ (tin trước khi ghi hồ sơ)"
    return ten or "Hồ sơ đã xoá"


def _thong_ke(cap: list[tuple[Any, Any]], muc_tieu: str = "phan_hoi_dau") -> dict[str, Any]:
    """
    Số lượt, trung bình, trung vị (giây) của các cặp (bắt đầu, kết thúc).

    Độ dài tính bằng `thoi_gian_sla_da_tieu_thu` theo CHẾ ĐỘ của mục tiêu
    (giờ làm việc / 24/7) — cùng lịch với hạn SLA của mục tiêu ấy: hạn đặt
    theo giờ làm việc mà thời gian phản hồi đo 24/7 thì một tin tối hôm
    trước trả lời lúc 8 giờ sáng bị tính "trễ 11 tiếng" trong khi hạn của nó
    vẫn còn.
    """
    giay = sorted(thoi_gian_sla_da_tieu_thu(a, b, muc_tieu).total_seconds() for a, b in cap)
    return {"so": len(giay),
            "tb_giay": _so(statistics.fmean(giay)) if giay else None,
            "trung_vi_giay": _so(statistics.median(giay)) if giay else None}


def _phan_hoi_dau(rows: list, ten_nv: dict[str, str], ten_hs: dict[str, str]) -> dict[str, Any]:
    """Thời gian phản hồi đầu theo vai, theo từng nhân viên, theo từng hồ sơ AI."""
    def _dong(nhom: list) -> dict[str, Any]:
        dung = sum(1 for r in nhom if r["kind"] == "first_response_met" and r["due_at"] is not None)
        tre = sum(1 for r in nhom if r["kind"] == "first_response_breached")
        return {**_thong_ke([(r["bat_dau"], r["luc"]) for r in nhom]),
                "dung_han": dung, "tre_han": tre, "ty_le_dung_han": _ti_le(dung, dung + tre)}

    def _gom(khoa: str) -> dict[str, list]:
        ra: dict[str, list] = {}
        for r in rows:
            if r[khoa] is not None:
                ra.setdefault(r[khoa], []).append(r)
        return ra

    theo_vai = {vai: _dong([r for r in rows if r["vai"] == vai])
                for vai in ("agent", "staff", "khong_ro")}
    nhan_vien = [{"id": k, "ten": ten_nv.get(k, "Nhân viên đã xoá"), **_dong(v)}
                 for k, v in _gom("nv").items()]
    ho_so = [{"ho_so": k, "ten": _ten_ho_so(k, ten_hs.get(k)), **_dong(v)}
             for k, v in _gom("hs").items()]
    return {"tat_ca": _dong(rows), "theo_vai": theo_vai,
            # pyrefly: ignore[unsupported-operation]
            "nhan_vien": sorted(nhan_vien, key=lambda d: -d["so"]),
            # pyrefly: ignore[unsupported-operation]
            "ho_so": sorted(ho_so, key=lambda d: -d["so"])}


def _sau_chuyen_giao(rows: list, ten_nv: dict[str, str]) -> dict[str, Any]:
    co = [r for r in rows if r["luc"] is not None]
    theo_nv: dict[str, list] = {}
    for r in co:
        if r["nv"]:
            theo_nv.setdefault(r["nv"], []).append((r["bat_dau"], r["luc"]))
    cg = "phan_hoi_sau_chuyen_giao"
    return {**_thong_ke([(r["bat_dau"], r["luc"]) for r in co], cg),
            "chua_phan_hoi": len(rows) - len(co),
            "nhan_vien": sorted(
                ({"id": k, "ten": ten_nv.get(k, "Nhân viên đã xoá"), **_thong_ke(v, cg)}
                 # pyrefly: ignore[unsupported-operation]
                 for k, v in theo_nv.items()), key=lambda d: -d["so"])}


def _muc_tieu_chuyen_giao(rows: list, ten_nv: dict[str, str]) -> dict[str, Any]:
    """Mục tiêu phản hồi sau chuyển giao: đạt / trễ / cảnh báo theo LƯỢT."""
    cg = "phan_hoi_sau_chuyen_giao"
    dat = sum(1 for r in rows if r["dat"])
    tre = sum(1 for r in rows if r["tre"])
    do = [r for r in rows if r["do_duoc"]]
    theo_nv: dict[str, list] = {}
    for r in do:
        if r["nv"]:
            theo_nv.setdefault(r["nv"], []).append(r)

    def _dong(nhom: list) -> dict[str, Any]:
        d = sum(1 for r in nhom if r["ket_qua"] == "dat")
        t = sum(1 for r in nhom if r["ket_qua"] == "tre")
        return {**_thong_ke([(r["bat_dau"], r["phan_hoi_luc"]) for r in nhom], cg),
                "dung_han": d, "tre_han": t, "ty_le_dung_han": _ti_le(d, d + t)}

    return {
        "che_do": sla_muc_tieu.che_do(cg),
        "dung_han": dat, "tre_han": tre, "ty_le_dung_han": _ti_le(dat, dat + tre),
        "canh_bao": sum(1 for r in rows if r["canh_bao"]),
        "khong_han": sum(1 for r in rows if r["khong_han"]),
        "dang_cho": sum(1 for r in rows if r["dang_cho"]),
        "qua_han": sum(1 for r in rows if r["qua_han"]),
        "thoi_gian": _thong_ke([(r["bat_dau"], r["phan_hoi_luc"]) for r in do], cg),
        "nhan_vien": sorted(
            ({"id": k, "ten": ten_nv.get(k, "Nhân viên đã xoá"), **_dong(v)}
             # pyrefly: ignore[unsupported-operation]
             for k, v in theo_nv.items()), key=lambda d: -d["so"]),
    }


def _giai_quyet_theo_vai(gq: list, xv: list) -> dict[str, Any]:
    """Thời gian và đạt/trễ hạn giải quyết: AI một mình vs có nhân viên."""
    ra: dict[str, Any] = {}
    for vai, co in (("agent", False), ("staff", True)):
        dat = sum(1 for r in xv if bool(r["co_nguoi"]) is co and r["kind"] == "resolution_met")
        tre = sum(1 for r in xv if bool(r["co_nguoi"]) is co
                  and r["kind"] == "resolution_breached")
        ra[vai] = {**_thong_ke([(r["bat_dau"], r["luc"]) for r in gq
                                if bool(r["co_nguoi"]) is co], "giai_quyet"),
                   "dung_han": dat, "tre_han": tre, "ty_le_dung_han": _ti_le(dat, dat + tre)}
    return ra


async def tinh(tu: date, den: date, *, xem_het: bool, nguoi_id: uuid.UUID,
               account_id: uuid.UUID | None = None, kenh: str | None = None,
               nhan_vien: uuid.UUID | None = None, ho_so: str | None = None) -> dict[str, Any]:
    """Toàn bộ số liệu màn Phân tích. Tách khỏi route để test gọi thẳng."""
    kenh_loc = None
    if kenh:
        k_sach = kenh.strip().lower()
        kenh_loc = "khong_ro" if k_sach == "khong_ro" else (chuan_hoa_nen_tang(k_sach) or k_sach)
    ts = (tu, den, xem_het, nguoi_id, account_id, kenh_loc, nhan_vien, ho_so)

    ht = await db.fetchrow(_SQL_HOI_THOAI, *ts) or {}
    theo_ngay = await db.fetch(_SQL_THEO_NGAY, *ts)
    kh = await db.fetchrow(_SQL_KHACH, *ts) or {}
    theo_kenh = await db.fetch(_SQL_THEO_KENH, *ts)
    ai = await db.fetch(_SQL_AI, *ts)
    cp_model = await db.fetch(_SQL_CHI_PHI_MODEL, *ts)
    cp_top = await db.fetch(_SQL_CHI_PHI_TOP, *ts)
    tin = await db.fetch(_SQL_TIN, *ts)
    sla = await db.fetchrow(_SQL_SLA, *ts) or {}
    ph = await db.fetch(_SQL_PHAN_HOI, *ts)
    cg = await db.fetch(_SQL_CHUYEN_GIAO, *ts)
    gq = await db.fetch(_SQL_TG_GIAI_QUYET, *ts)
    xv = await db.fetch(_SQL_XONG_THEO_VAI, *ts)
    cgm = await db.fetch(_SQL_CG, *ts)
    nv = await db.fetch(sql_hieu_suat(pham_vi=_HP, loc_nguoi="AND ($7::uuid IS NULL OR id = $7)"), *ts)
    bh_tong = await db.fetchrow(_SQL_BAN_HANG_TONG, *ts) or {}
    bh_ngay = await db.fetch(_SQL_BAN_HANG_NGAY, *ts)
    bh_sp = await db.fetch(_SQL_BAN_HANG_SP, *ts)
    bh_kenh = await db.fetch(_SQL_BAN_HANG_KENH, *ts)

    ten_nv = {str(r["id"]): r["ho_ten"] or r["ten_dang_nhap"]
              for r in await db.fetch("SELECT id, ho_ten, ten_dang_nhap FROM nguoi_dung")}
    ten_hs = {str(r["id"]): r["ten"] for r in await db.fetch("SELECT id, ten FROM agent_ho_so")}

    def i(d, k) -> int:
        return int(d.get(k) or 0)

    muc_tieu_cg = _muc_tieu_chuyen_giao(cgm, ten_nv)

    dau_dat, dau_tre = i(sla, "dau_dat"), i(sla, "dau_tre")
    xong_dat, xong_tre = i(sla, "xong_dat"), i(sla, "xong_tre")
    hoat_dong = i(ht, "hoat_dong")
    hoi_thoai: dict[str, int | float | None] = {k: i(ht, k) for k in (
        "moi", "hoat_dong", "hoat_dong_nhom", "hoat_dong_chua_gan_khach",
        "giai_quyet", "hoi_thoai_giai_quyet",
        "hoi_thoai_giai_quyet_hoat_dong", "tu_giai_quyet", "hoi_thoai_tu_giai_quyet",
        "mo_lai", "hoi_thoai_mo_lai", "chuyen_nguoi", "tiep_quan", "dang_mo")}
    # Tỷ lệ xử lý: tử số là tập con chặt của mẫu số (`hoat_dong`), không vượt 100%.
    hoi_thoai["ty_le_xu_ly"] = _ti_le(i(ht, "hoi_thoai_giai_quyet_hoat_dong"), hoat_dong)

    ds_ai = [{
        "ho_so": r["ho_so"], "ten": _ten_ho_so(r["ho_so"], r["ten"]),
        "hoi_thoai": int(r["hoi_thoai"]), "tu_giai_quyet": int(r["tu_giai_quyet"]),
        "can_nguoi": int(r["can_nguoi"]), "dang_do": int(r["dang_do"]),
        "ai_tu_chuyen": int(r["ai_tu_chuyen"]),
        "ty_le_thanh_cong": _ti_le(int(r["tu_giai_quyet"]),
                                   int(r["tu_giai_quyet"]) + int(r["can_nguoi"])),
        "ty_le_chuyen_giao_thuc_te": _ti_le(int(r["ai_tu_chuyen"]), int(r["hoi_thoai"])),
        "ty_le_can_nguoi": _ti_le(int(r["can_nguoi"]), int(r["hoi_thoai"])),
        "tin": int(r["tin"]), "tin_model": int(r["tin_model"]),
        "co_can_cu": int(r["co_can_cu"]),
        "khong_can_cu": int(r["khong_can_cu"]),
        "chua_danh_gia": int(r["chua_danh_gia"]),
        "ty_le_co_can_cu": _ti_le(int(r["co_can_cu"]), int(r["tin_model"])),
        "ty_le_khong_can_cu": _ti_le(int(r["khong_can_cu"]), int(r["tin_model"])),
        "ty_le_chua_danh_gia": _ti_le(int(r["chua_danh_gia"]), int(r["tin_model"])),
        "chi_phi_usd": round(float(r["chi_phi"] or 0), 6),
    } for r in ai]
    ai_ht = sum(a["hoi_thoai"] for a in ds_ai)
    ai_tu = sum(a["tu_giai_quyet"] for a in ds_ai)
    ai_nguoi = sum(a["can_nguoi"] for a in ds_ai)
    ai_dang_do = sum(a["dang_do"] for a in ds_ai)
    ai_chuyen = sum(a["ai_tu_chuyen"] for a in ds_ai)
    ai_tin_model = sum(a["tin_model"] for a in ds_ai)
    ai_co_cc = sum(a["co_can_cu"] for a in ds_ai)
    ai_khong_cc = sum(a["khong_can_cu"] for a in ds_ai)
    ai_chua_dg = sum(a["chua_danh_gia"] for a in ds_ai)

    # Báo cáo Chi phí AI hợp nhất trong cùng phạm vi [tu, den) giờ VN + hp.
    cp_ngay = [{
        "ngay": r["ngay"].isoformat(),
        "so_tin": int(r["so_tin_ai"]),
        "chi_phi_usd": round(float(r["chi_phi"] or 0), 6),
        "chi_phi_vnd": round(float(r["chi_phi"] or 0) * 25000),
        "token_vao": int(r["token_vao"]),
        "token_ra": int(r["token_ra"]),
        "token_cache": int(r["token_cache"]),
    } for r in theo_ngay]
    tong_cp_usd = round(sum(float(r["chi_phi"] or 0) for r in theo_ngay), 6)
    tong_so_tin_ai = sum(int(r["so_tin_ai"]) for r in theo_ngay)
    tong_tok_vao = sum(int(r["token_vao"]) for r in theo_ngay)
    tong_tok_ra = sum(int(r["token_ra"]) for r in theo_ngay)
    tong_tok_cache = sum(int(r["token_cache"]) for r in theo_ngay)

    chi_phi_ai = {
        "tong": {
            "chi_phi_usd": tong_cp_usd,
            "chi_phi_vnd": round(tong_cp_usd * 25000),
            "so_tin": tong_so_tin_ai,
            "trung_binh_moi_tin_usd": (
                round(tong_cp_usd / tong_so_tin_ai, 6) if tong_so_tin_ai else None
            ),
            "token_vao": tong_tok_vao,
            "token_ra": tong_tok_ra,
            "token_cache": tong_tok_cache,
            # Trong llm.py, `tokens_in` là phần prompt mới (chưa cache), nên tổng
            # token đầu vào thực tế gửi lên mô hình là `tokens_in + cache_read`.
            "ty_le_cache": _ti_le(tong_tok_cache, tong_tok_vao + tong_tok_cache),
        },
        "theo_ngay": cp_ngay,
        "theo_model": [{
            "model": r["model"],
            "so_tin": int(r["so_tin"]),
            "chi_phi_usd": round(float(r["chi_phi"] or 0), 6),
            "chi_phi_vnd": round(float(r["chi_phi"] or 0) * 25000),
            # pyrefly: ignore[unnecessary-type-conversion]
            "tre_tb_ms": None if r["tre_tb"] is None else int(round(float(r["tre_tb"]))),
            "token_vao": int(r["token_vao"]),
            "token_ra": int(r["token_ra"]),
            "token_cache": int(r["token_cache"]),
        } for r in cp_model],
        "hoi_thoai_chi_phi_cao": [{
            "id": str(r["id"]),
            "khach_ten": r["customer_name"] or "Khách",
            "kenh": r["kenh"],
            "tai_khoan": r["tai_khoan"] or "Chưa gắn tài khoản kênh",
            "so_tin_ai": int(r["so_tin"]),
            "chi_phi_usd": round(float(r["chi_phi"] or 0), 6),
            "chi_phi_vnd": round(float(r["chi_phi"] or 0) * 25000),
            "token_vao": int(r["token_vao"]),
            "token_ra": int(r["token_ra"]),
        } for r in cp_top],
    }

    ban_hang = {
        "tong_don": i(bh_tong, "tong_don"),
        "khong_huy": i(bh_tong, "khong_huy"),
        "da_giao": i(bh_tong, "da_giao"),
        "da_huy": i(bh_tong, "da_huy"),
        "gia_tri_khong_huy": i(bh_tong, "gia_tri_khong_huy"),
        "so_tien_da_thu_ghi_nhan": i(bh_tong, "so_tien_da_thu_ghi_nhan"),
        "so_don_ghi_nhan_thu": i(bh_tong, "so_don_ghi_nhan_thu"),
        "hoi_thoai_co_don": i(bh_tong, "hoi_thoai_co_don"),
        "ty_le_chuyen_doi": _ti_le(i(bh_tong, "hoi_thoai_co_don"), hoat_dong),
        "don_ngoai_hoi_thoai": i(bh_tong, "don_ngoai_hoi_thoai"),
        "don_ngoai_hoi_thoai_bi_loc": i(bh_tong, "don_ngoai_hoi_thoai_bi_loc"),
        "theo_trang_thai": [
            {"trang_thai": k, "so_don": i(bh_tong, k)}
            for k in ("cho_duyet", "da_chot", "cho_dong_bo", "da_giao", "da_huy")
        ],
        "theo_ngay": [{
            "ngay": r["ngay"].isoformat(),
            "tong_don": int(r["tong_don"]),
            "khong_huy": int(r["khong_huy"]),
            "da_huy": int(r["da_huy"]),
            "gia_tri_khong_huy": int(r["gia_tri_khong_huy"]),
        } for r in bh_ngay],
        "san_pham_dat_nhieu": [{
            "ma": r["ma"],
            "ten": r["ten"],
            "so_don": int(r["so_don"]),
            "so_luong": int(r["so_luong"]),
            "gia_tri": int(r["gia_tri"]),
        } for r in bh_sp],
        "theo_kenh": [{
            "kenh": r["kenh"],
            "account_id": str(r["account_id"]) if r["account_id"] else None,
            "tai_khoan": r["tai_khoan"],
            "ngoai_hoi_thoai": bool(r["ngoai_hoi_thoai"]),
            "tong_don": int(r["tong_don"]),
            "khong_huy": int(r["khong_huy"]),
            "da_giao": int(r["da_giao"]),
            "da_huy": int(r["da_huy"]),
            "gia_tri_khong_huy": int(r["gia_tri_khong_huy"]),
        } for r in bh_kenh],
    }

    return {
        "tu": tu.isoformat(), "den": den.isoformat(),
        "bo_loc": {"account_id": str(account_id) if account_id else None, "kenh": kenh or None,
                   "nhan_vien": str(nhan_vien) if nhan_vien else None, "ho_so": ho_so},
        # Giữ cho dashboard cũ: chế độ của mục tiêu phản hồi đầu.
        "theo_gio_lam_viec": sla_muc_tieu.lich_cho("phan_hoi_dau") is not None,
        "che_do_muc_tieu": {m: ("gio_lam_viec" if sla_muc_tieu.lich_cho(m) is not None
                                else "24_7") for m in sla_muc_tieu.MUC_TIEU},
        "hoi_thoai": hoi_thoai,
        "theo_ngay": [{
            "ngay": r["ngay"].isoformat(),
            "moi": int(r["moi"]),
            "hoat_dong": int(r["hoat_dong"]),
            "khach": int(r["khach"]),
            "giai_quyet": int(r["giai_quyet"]),
            "hoi_thoai_giai_quyet": int(r["hoi_thoai_giai_quyet"]),
            "ai": int(r["ai"]), "can_nguoi": int(r["can_nguoi"]),
            "ty_le_can_nguoi": _ti_le(int(r["can_nguoi"]), int(r["ai"])),
            "dau_dat": int(r["dau_dat"]), "dau_tre": int(r["dau_tre"]),
            "xong_dat": int(r["xong_dat"]), "xong_tre": int(r["xong_tre"]),
            "cg_tre": int(r["cg_tre"]),
            "vi_pham": int(r["dau_tre"]) + int(r["xong_tre"]) + int(r["cg_tre"]),
            "ty_le_dung_han_dau": _ti_le(int(r["dau_dat"]), int(r["dau_dat"]) + int(r["dau_tre"])),
            "ty_le_dung_han_xong": _ti_le(int(r["xong_dat"]), int(r["xong_dat"]) + int(r["xong_tre"])),
            "chi_phi_ai_usd": round(float(r["chi_phi"] or 0), 6),
        } for r in theo_ngay],
        "khach": {k: i(kh, k) for k in ("tong", "moi", "quay_lai")},
        "theo_kenh": [{
            "kenh": r["kenh"],
            "account_id": str(r["account_id"]) if r["account_id"] else None,
            "tai_khoan": r["tai_khoan"] or "Chưa gắn tài khoản kênh",
            "hoi_thoai_moi": int(r["hoi_thoai_moi"]),
            "hoi_thoai_hoat_dong": int(r["hoi_thoai_hoat_dong"]),
            "khach": int(r["khach"]),
            "tin_nhan": int(r["tin_nhan"]),
            "tin_gui": int(r["tin_gui"]),
            "tin_loi": int(r["tin_loi"]),
        } for r in theo_kenh],
        "nhan_vien": dong_hieu_suat(nv),
        "ai_tong": {
            "hoi_thoai": ai_ht,
            "tu_giai_quyet": ai_tu,
            "can_nguoi": ai_nguoi,
            "dang_do": ai_dang_do,
            "ai_tu_chuyen": ai_chuyen,
            "ty_le_chuyen_giao_thuc_te": _ti_le(ai_chuyen, ai_ht),
            "ty_le_can_nguoi": _ti_le(ai_nguoi, ai_ht),
            # Giữ khoá `ty_le_chuyen_giao` cho tương thích ngược với kiểm thử cũ.
            "ty_le_chuyen_giao": _ti_le(ai_nguoi, ai_ht),
            "tu_dong_hoa": _ti_le(ai_tu, hoat_dong),
            "tin_model": ai_tin_model,
            "co_can_cu": ai_co_cc,
            "khong_can_cu": ai_khong_cc,
            "chua_danh_gia": ai_chua_dg,
            "ty_le_co_can_cu": _ti_le(ai_co_cc, ai_tin_model),
            "ty_le_khong_can_cu": _ti_le(ai_khong_cc, ai_tin_model),
            "ty_le_chua_danh_gia": _ti_le(ai_chua_dg, ai_tin_model),
            "chi_phi_usd": tong_cp_usd,
        },
        "ai": ds_ai,
        "chi_phi_ai": chi_phi_ai,
        "ban_hang": ban_hang,
        "tin_nhan": [{k: (r[k] if k in ("kenh", "vai") else int(r[k]))
                      for k in ("kenh", "vai", "nhan", "gui", "loi", "chua_gui")} for r in tin],
        "sla": {
            "dau_dat": dau_dat, "dau_tre": dau_tre, "dau_canh_bao": i(sla, "dau_canh_bao"),
            "ty_le_dung_han_dau": _ti_le(dau_dat, dau_dat + dau_tre),
            "xong_dat": xong_dat, "xong_tre": xong_tre, "xong_canh_bao": i(sla, "xong_canh_bao"),
            "ty_le_dung_han_xong": _ti_le(xong_dat, xong_dat + xong_tre),
            "vi_pham": dau_tre + xong_tre,
            "qua_han": i(sla, "qua_han"), "qua_han_dau": i(sla, "qua_han_dau"),
            "qua_han_xong": i(sla, "qua_han_xong"),
            "phan_hoi_dau": _phan_hoi_dau(ph, ten_nv, ten_hs),
            "phan_hoi_sau_chuyen_giao": _sau_chuyen_giao(cg, ten_nv),
            "chuyen_giao": muc_tieu_cg,
            "vi_pham_tat_ca": dau_tre + xong_tre + muc_tieu_cg["tre_han"],
            "thoi_gian_giai_quyet": {
                **_thong_ke([(r["bat_dau"], r["luc"]) for r in gq], "giai_quyet"),
                "theo_vai": _giai_quyet_theo_vai(gq, xv)},
        },
    }


@router.get("")
async def phan_tich(
    tu: date | None = Query(None), den: date | None = Query(None),
    account_id: uuid.UUID | None = Query(None),
    kenh: str | None = Query(None, max_length=40),
    nhan_vien: uuid.UUID | None = Query(None),
    ho_so: str | None = Query(None, max_length=40),
    nguoi: dict = Depends(can_quyen("bao_cao.doc")),
) -> dict[str, Any]:
    tu, den = _khoang(tu, den)
    return await tinh(tu, den, xem_het=_xem_tat_ca_kenh(nguoi),
                      nguoi_id=uuid.UUID(str(nguoi["id"])), account_id=account_id,
                      kenh=kenh, nhan_vien=nhan_vien, ho_so=_kiem_ho_so(ho_so))


@router.get("/bo-loc")
async def bo_loc(nguoi: dict = Depends(can_quyen("bao_cao.doc"))) -> dict[str, Any]:
    """Lựa chọn cho các ô lọc — kênh chỉ gồm kênh người hỏi được thấy."""
    xem_het = _xem_tat_ca_kenh(nguoi)
    nid = uuid.UUID(str(nguoi["id"]))
    tai_khoan = await db.fetch(
        f"SELECT tk.id, tk.display_name, tk.channel FROM channel_accounts tk "
        f"WHERE {sql_khong_phai_tai_khoan_phong_thu('tk')} "
        "AND ($1 OR EXISTS (SELECT 1 FROM account_memberships am "
        "                    WHERE am.account_id = tk.id AND am.user_id = $2)) "
        "ORDER BY tk.display_name", xem_het, nid)
    nen_tang = await db.fetch(
        f"SELECT DISTINCT kenh FROM ("
        f"  SELECT {_SQL_NT_CONV} AS kenh FROM conversations c "
        "  LEFT JOIN channel_accounts tk ON tk.id = c.account_id "
        f"  WHERE c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
        "    AND ($1 OR EXISTS (SELECT 1 FROM account_memberships am "
        "        WHERE am.account_id = c.account_id AND am.user_id = $2)) "
        "  UNION "
        f"  SELECT {_SQL_NT_DON_NGOAI} AS kenh FROM orders o "
        f"  WHERE o.channel <> 'phong_thu' AND {sql_khong_phai_don_phong_thu('o')} "
        "    AND o.conversation_id IS NULL AND $1"
        ") x", xem_het, nid)
    thu_tu_nt = {m: i for i, m in enumerate(THU_TU_NEN_TANG)}
    ds_kenh = sorted(
        {r["kenh"] for r in nen_tang if r["kenh"] and r["kenh"] != "phong_thu"},
        key=lambda x: (thu_tu_nt.get(x, 99), TEN_NEN_TANG.get(x, x)),
    )
    nhan_vien = await db.fetch(
        "SELECT id, coalesce(nullif(ho_ten, ''), ten_dang_nhap) AS ten, khoa FROM nguoi_dung "
        "ORDER BY khoa, 2")
    ho_so = await db.fetch("SELECT id, ten, bat FROM agent_ho_so ORDER BY ten")
    return {
        "tai_khoan": [{"id": str(r["id"]), "ten": r["display_name"], "kenh": r["channel"]}
                      for r in tai_khoan],
        "kenh": ds_kenh,
        "nhan_vien": [{"id": str(r["id"]), "ten": r["ten"], "khoa": r["khoa"]} for r in nhan_vien],
        "ho_so": [{"id": "mac_dinh", "ten": "Mặc định"}]
                 + [{"id": str(r["id"]), "ten": r["ten"], "bat": r["bat"]} for r in ho_so],
    }

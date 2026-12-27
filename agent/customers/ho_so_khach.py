"""
Trí nhớ về khách hàng — ranh giới giữa chatbot và agent.

VẤN ĐỀ
------
Trước lớp này, mỗi hội thoại bắt đầu từ con số không. Khách hôm qua đã nói
"em da dầu", hôm nay quay lại hỏi kem chống nắng thì agent hỏi lại loại da.
Khách mua serum tháng trước, agent không biết mà tư vấn trùng.

Một RAG chatbot cũng làm được đúng như vậy: tra tài liệu, trả lời, quên.
Cái làm nên agent là nó GIỮ LẠI hiểu biết về từng người và dùng ở lần sau.

CÁCH LẤY DỮ LIỆU — ĐÂY LÀ PHẦN QUAN TRỌNG
------------------------------------------
Cách thường thấy là gọi thêm một lượt model để "trích xuất thông tin khách
hàng" sau mỗi hội thoại. Cách đó tốn tiền mỗi lượt VÀ bịa được — model có
thể ghi "khách da nhạy cảm" trong khi khách chưa từng nói.

Ở đây làm ngược lại: hồ sơ dựng từ những gì ĐÃ XẢY RA, không từ suy đoán.

  agent gọi goi_y_san_pham(loai_da="da dầu")  ->  ghi: da dầu
  agent gọi tao_don_hang(...)                 ->  ghi: đã mua gì
  agent gọi chuyen_nhan_vien(ly_do=...)       ->  ghi: đã từng chuyển người
  khách gõ "em da dầu"                        ->  ghi: da dầu

Ba nguồn đầu suy từ hành động của agent. Nguồn thứ tư quét CHÍNH LỜI KHÁCH
bằng danh sách từ khoá lấy từ catalog — cũng không bịa được, vì mẩu ghi ra
đúng bằng chữ khách đã gõ.

Nguồn thứ tư cần thiết vì nguồn tool quá hẹp: khách nói rõ "em da dầu" mà
agent lại đi thẳng `tra_cuu_san_pham` thì không có tham số `loai_da` nào để
rút — thông tin rõ ràng nhất lại bị bỏ lỡ. Đã gặp đúng chuyện này khi thử.

TRÍ NHỚ ĐA KÊNH THEO CUSTOMER 360 (`WP-CM-04 Phase 2` — `KH-26`, `CR-KN05.2-12c`)
---------------------------------------------------------------------------------
Khi hai định danh kênh (ví dụ Zalo và Facebook) đã được nhân viên xác minh và
gộp về cùng một `contacts.id` (`contact_id`), AI đọc/ghi trí nhớ theo `contact_id`
chung đó thay vì bị cô lập theo từng cặp `(customer_ref, channel)`:
- Tôn trọng đồng thuận (`contact_consents`): khách rút lại đồng ý `ai_memory` /
  `personalization` thì dừng cả ghi mới lẫn đưa trí nhớ vào ngữ cảnh AI.
- Nhân viên sửa/xác nhận (`nhan_vien_xac_nhan = true`, `nguon = 'nhan_vien'`) luôn
  được ưu tiên cao hơn trích xuất tự động khi có mâu thuẫn (ví dụ loại da).
- Nhân viên xóa một mẩu ghi nhớ sẽ lưu dấu chặn (`ghi_nho_da_xoa`) để tin nhắn cũ
  không tự động khôi phục lại mẩu đã xóa, nhưng vẫn cho phép ghi nhận thông tin mới.
- Khi hoàn tác gộp (`Unmerge`), từng mẩu ghi nhớ tách về đúng hồ sơ nguồn theo
  `source_merge_id` / `from_contact_id` / `origin_point_id` — AI ngừng dùng ngay
  trí nhớ của khách hàng khác.
- Tuyệt đối KHÔNG đưa bảng ghi chú nội bộ của nhân viên vào ngữ cảnh AI.

RÀNG BUỘC BẢO VỆ DỮ LIỆU
------------------------
Hồ sơ là dữ liệu cá nhân theo Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15. Nó phải biến mất khi
khách yêu cầu xoá — xem `agent/security/du_lieu_ca_nhan.py`. Xây trí nhớ mà
quên đường xoá là tạo ra một kho dữ liệu ngoài tầm kiểm soát.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
from typing import Any
from uuid import UUID

from agent import db
from agent.channels.base import la_ref_nhom
from agent.core.nen_tang import xac_dinh_nen_tang
from agent.customers import nen_khach_hang

_log = logging.getLogger("agent.ho_so_khach")

# Bao nhiêu mẩu ghi nhớ được nhét vào ngữ cảnh. Quá nhiều thì loãng và tốn
# token; quá ít thì quên mất điều khách vừa nói tuần trước.
SO_GHI_NHO_TOI_DA = 8

# Mẩu BỀN — loại da và điều khách nói về an toàn (mang thai, dị ứng...) — có
# chỗ riêng, không tranh chỗ với mẩu hành động. Xem `_xep`. Phải nhỏ hơn
# `SO_GHI_NHO_TOI_DA` để mẩu bền luôn lọt trọn vào ngữ cảnh.
SO_GHI_NHO_BEN_TOI_DA = 6

# Loại mẩu, xếp theo mức đáng tin. `nhan_vien` do nhân viên CSKH xác nhận trực tiếp
# đứng cao nhất; tiếp theo là `hanh_dong`/`don_hang` suy ra từ việc đã xảy ra;
# `khach_noi` quét từ lời khách; `agent_ghi` là điều agent nghe được.
NGUON = ("nhan_vien", "hanh_dong", "don_hang", "khach_noi", "agent_ghi")

_MUC_DICH_CHAN_GHI_NHO_AI: tuple[str, ...] = (
    "ai_memory",
    "personalization",
    "ai_personalization",
    "data_processing",
)

# Các tiền tố thuộc tính đơn trị: tại một thời điểm, mẩu đã được nhân viên xác nhận
# sẽ ghi đè/ẩn các mẩu tự động mâu thuẫn cùng tiền tố để không bơm hai loại da trái nhau vào prompt.
_TIEN_TO_THUOC_TINH_DON_TRI: tuple[str, ...] = ("loại da:",)

# Từ khoá lấy TỪ CATALOG, không gõ tay: thêm một loại da vào danh mục là
# agent nhận ra loại da đó ngay, không phải sửa hai chỗ.
# Bộ từ khoá loại da chuẩn (dài trước ngắn để "da hỗn hợp thiên dầu" khớp trước "da hỗn hợp")
# giúp nhận diện lời khách ngay trên chế độ Single SoR ERPNext mà không cần đọc `data/catalog.json`.
_TU_KHOA_DA_CHUAN: tuple[str, ...] = (
    "da hỗn hợp thiên dầu",
    "da hỗn hợp thiên khô",
    "da dầu thiếu nước",
    "da khô thiếu ẩm",
    "da dầu mụn",
    "da nhạy cảm",
    "da hỗn hợp",
    "da lão hóa",
    "da lão hoá",
    "da thường",
    "da dầu",
    "da khô",
    "da mụn",
)
_TU_KHOA_DA: tuple[str, ...] = ()


def _tu_khoa_loai_da() -> tuple[str, ...]:
    global _TU_KHOA_DA
    if _TU_KHOA_DA:
        return _TU_KHOA_DA

    # Dùng CHUNG bộ đọc danh mục với `tools`, không tự mở file.
    #
    # Bản trước tự đọc thẳng `data/catalog.json` và không có đường lui sang
    # `catalog.example.json`. Trên máy vừa clone repo — nơi chỉ có bản mẫu —
    # hàm này trả về RỖNG, và cả nguồn "quét chính lời khách" của hồ sơ
    # ngừng hoạt động trong im lặng: khách gõ "em da dầu" mà hồ sơ không ghi
    # gì, rồi lượt sau agent hỏi lại đúng câu đó.
    #
    # Chính docstring của module này nói nguồn ấy là cần thiết vì nguồn tool
    # quá hẹp. Nó hỏng mà không ai biết, vì không có gì nổ — chỉ là hồ sơ
    # trống hơn lẽ ra phải có.
    #
    # Hai chỗ đọc cùng một file theo hai cách khác nhau thì sớm muộn cũng
    # lệch. Nay chỉ còn một chỗ.
    from agent.ai_agent import tools
    from agent.commerce import kho

    if kho.la_che_do_single_sor_erpnext():
        # Cửa hàng lấy ERPNext làm nguồn DUY NHẤT thì `data/catalog.json` không
        # còn là danh mục thật — dùng bộ từ khoá chuẩn thay cho nó. CHỈ ở chế
        # độ ấy: kho Postgres + `catalog.json` vẫn là mặc định, và nhánh dưới
        # giữ nguyên cách làm cũ (từ khoá lấy TỪ CATALOG, không gõ tay).
        tu = set(_TU_KHOA_DA_CHUAN)
    else:
        try:
            data = tools._catalog()
        except (OSError, ValueError):
            return ()
        tu = set()
        for sp in data.get("san_pham", []):
            for d in sp.get("da_phu_hop") or []:
                d = d.strip().lower()
                # "mọi loại da" không nói gì về khách này; "trẻ em trên 6 tháng"
                # là nhóm người dùng, không phải loại da.
                if d.startswith("da ") and d not in ("da không nhạy cảm",):
                    tu.add(d)
    # Dài trước ngắn: "da hỗn hợp thiên dầu" phải khớp trước "da hỗn hợp".
    _TU_KHOA_DA = tuple(sorted(tu, key=len, reverse=True))
    return _TU_KHOA_DA


# Người Việt hiếm khi viết "da khô" liền nhau — họ viết "da em khô", "da
# mình khô căng", "da của em nhạy cảm". So khớp chuỗi thô bỏ lỡ đúng cách
# nói phổ biến nhất. Bỏ đại từ nằm giữa trước khi khớp.
_DAI_TU = re.compile(
    r"\bda\s+(?:của\s+)?(?:em|mình|tôi|con|bạn|chị|anh|cháu)\b",
    re.IGNORECASE,
)


def _go_dai_tu(tin: str) -> str:
    return _DAI_TU.sub("da", tin)


# Điều khách nói mà hệ thống nên nhớ mãi, ngoài loại da.
_LUU_Y_LAU_DAI = (
    ("dị ứng", "Khách từng nói bị dị ứng"),
    ("kích ứng", "Khách từng nói da bị kích ứng"),
    ("mang thai", "Khách nói đang mang thai"),
    ("có bầu", "Khách nói đang mang thai"),
    ("cho con bú", "Khách nói đang cho con bú"),
)


_GHI_CHU_BEN = frozenset(ghi_chu for _, ghi_chu in _LUU_Y_LAU_DAI)

# `nhan_vien` đứng cao nhất: người đã đọc và xác nhận thì thắng mọi mẩu máy tự
# rút. MỘT bảng cho cả `_xep` lẫn bước hợp nhất xuyên kênh — hai bảng là hai
# thứ tự lệch nhau giữa lúc ghi và lúc đọc.
_UU_TIEN_NGUON = {"nhan_vien": 4, "hanh_dong": 3, "don_hang": 3, "khach_noi": 2, "agent_ghi": 1}


def _la_mau_ben(mau: dict) -> bool:
    nd = str(mau.get("noi_dung") or "")
    return nd in _GHI_CHU_BEN or nd.startswith("Loại da:")


def _xep(mau: list[dict]) -> list[dict]:
    """
    Mẩu bền đứng đầu và không bị mẩu hành động đẩy ra.

    Bản trước xếp chung một hàng theo nguồn rồi cắt đuôi: mỗi lượt
    `goi_y_san_pham(nhu_cau=...)` khác chữ là một mẩu "hành động" mới đứng
    trên lời khách. Sau sáu lượt, "đang mang thai" rơi khỏi prompt; sau mười
    sáu, nó bị xoá khỏi CSDL — đúng điều duy nhất không được phép quên.
    """
    theo_tin = sorted(
        mau,
        key=lambda m: (
            1 if m.get("nhan_vien_xac_nhan") else 0,
            _UU_TIEN_NGUON.get(m.get("nguon", ""), 0),
            m.get("luc", ""),
        ),
        reverse=True,
    )
    ben = [m for m in theo_tin if _la_mau_ben(m)][:SO_GHI_NHO_BEN_TOI_DA]
    khac = [m for m in theo_tin if not _la_mau_ben(m)]
    return ben + khac


# Từ đứng chen giữa từ phủ định và điều được nói: "không HỀ BỊ dị ứng".
_DEM_PHU_DINH = r"(?:(?:hề|có|bị|phải|đang|từng|gây|là)\s+)*"
_PHU_DINH = r"(?<!\w)(?:không|ko|hông|chưa|chẳng|chả|đâu)\s+" + _DEM_PHU_DINH
# Đuôi câu hỏi: "... kích ứng không shop", "... dị ứng da không ạ".
_DUOI_HOI = (
    r"(?:\s+\S+)?\s+(?:không|ko|hông|chưa)"
    r"(?:\s+(?:ạ|a|shop|sốp|ad|em|chị|anh|bạn|nhỉ|vậy|thế|hả|ơi|nha|nhé))*\s*$"
)
# Người được nhắc tới không phải khách: "mẹ em đang mang thai".
_NGUOI_KHAC = re.compile(
    r"(?<!\w)(?:mẹ|vợ|bạn|bạn gái|người yêu|bà xã|em gái|chị gái|con gái|"
    r"chị dâu|em dâu)\s+(?:của\s+)?(?:em|anh|chị|mình|tôi|tui|tớ)(?!\w)"
)


def _khach_khang_dinh(low: str, khoa: str, *, xet_cau_hoi: bool = True) -> bool:
    """
    Khách có NÓI VỀ MÌNH điều `khoa` không — hay chỉ hỏi, phủ định, kể về
    người khác.

    Bản trước so chuỗi con: "sản phẩm này có gây kích ứng không shop?" thành
    "Khách từng nói da bị kích ứng", rồi nằm trong prompt mọi lần sau. Thà bỏ
    sót còn hơn ghi sai: lưới ④ vẫn soi tin hiện tại, còn một mẩu sai trong hồ
    sơ thì đi theo khách mãi mà họ không biết hệ thống đang tin điều gì.

    Xét từng mệnh đề (cắt ở dấu câu), vì "em bị dị ứng cồn, dùng được không?"
    là một lời khẳng định đứng trước một câu hỏi.
    """
    # Khớp TRỌN TỪ. So chuỗi con thì "kem này hợp da không shop" chứa "da
    # khô" (+ "ng") và mọi khách hỏi câu ấy bị ghi thành da khô.
    k = r"(?<!\w)" + re.escape(khoa) + r"(?!\w)"
    for menh_de in re.split(r"[.,;!?\n]+", low):
        khop = re.search(k, menh_de)
        if not khop:
            continue
        if re.search(_PHU_DINH + k, menh_de):
            continue
        if xet_cau_hoi and re.search(k + _DUOI_HOI, menh_de):
            continue
        if _NGUOI_KHAC.search(menh_de[:khop.start()]):
            continue
        return True
    return False


def _chuan_khoa_noi_dung(noi_dung: str) -> str:
    return " ".join((noi_dung or "").strip().lower().split())


def _tien_to_don_tri(noi_dung: str) -> str | None:
    khoa = _chuan_khoa_noi_dung(noi_dung)
    for tt in _TIEN_TO_THUOC_TINH_DON_TRI:
        if khoa.startswith(tt):
            return tt
    return None


def _tao_id_mau(seed_prefix: str, noi_dung: str) -> str:
    digest = hashlib.md5(
        f"{seed_prefix}|{_chuan_khoa_noi_dung(noi_dung)}".encode("utf-8")
    ).hexdigest()[:16]
    return f"mem_{digest}"


def _giai_ma_danh_sach_json(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
    elif isinstance(raw, Sequence):
        parsed = list(raw)
    else:
        return []
    if not isinstance(parsed, list):
        return []
    return [dict(x) for x in parsed if isinstance(x, Mapping)]


def _ep_uuid_an_toan(gt: Any) -> UUID | None:
    if gt is None:
        return None
    if isinstance(gt, UUID):
        return gt
    try:
        return UUID(str(gt).strip())
    except (TypeError, ValueError):
        return None


def _co_pool_that(csdl: Any) -> bool:
    lay_pool = getattr(csdl, "pool", None)
    if callable(lay_pool):
        return getattr(csdl, "_pool", True) is not None
    return hasattr(csdl, "fetchval")


async def _phan_giai_contact_goc_hoat_dong(
    csdl: Any,
    contact_id: UUID,
) -> tuple[UUID | None, str | None]:
    """Lần theo chuỗi `contacts.merged_into` (tối đa 16 bước chống chu trình) tới hồ sơ `active`."""
    row = await csdl.fetchrow(
        """
        WITH RECURSIVE lineage AS (
            SELECT c.id, c.merged_into, c.status, c.display_name, ARRAY[c.id] AS path, 0 AS depth
            FROM contacts c
            WHERE c.id = $1
            UNION ALL
            SELECT p.id, p.merged_into, p.status, p.display_name, l.path || p.id, l.depth + 1
            FROM lineage l
            JOIN contacts p ON p.id = l.merged_into
            WHERE l.status = 'merged'
              AND l.merged_into IS NOT NULL
              AND NOT (p.id = ANY(l.path))
              AND l.depth < 16
        )
        SELECT id, status, display_name
        FROM lineage
        ORDER BY depth DESC
        LIMIT 1
        """,
        contact_id,
    )
    if not row:
        return None, None
    st = str(row.get("status") or "")
    if st == "deleted":
        return None, "deleted"
    if str(row.get("display_name") or "").startswith("Nhóm "):
        return None, "group"
    if st == "active":
        return UUID(str(row["id"])), "active"
    return None, st


async def khach_cho_phep_ghi_nho_ai(
    csdl: Any,
    *,
    contact_id: UUID | None,
    account_id: UUID | None = None,
) -> bool:
    """Kiểm tra khách có rút lại hoặc từ chối sự đồng ý ghi nhớ/cá nhân hóa AI hay không (`INV-19`).

    Fail-closed cấp hồ sơ Customer 360: bất kỳ bản ghi `withdrawn`/`denied` nào cho nhóm mục đích AI Memory
    trên hồ sơ `contact_id` (dù `account_id IS NULL` hay gắn với một tài khoản kênh cụ thể của hồ sơ)
    đều chặn khai thác và ghi mới trí nhớ AI xuyên kênh, tránh việc gộp sang kênh thiếu consent làm vô hiệu hóa rút đồng thuận.
    """
    _ = account_id
    if contact_id is None or not _co_pool_that(csdl):
        return True
    bi_chan = await csdl.fetchrow(
        """
        SELECT 1 AS chan
        FROM contact_consents
        WHERE contact_id = $1
          AND lower(btrim(purpose)) = ANY($2::text[])
          AND status IN ('withdrawn', 'denied')
        LIMIT 1
        """,
        contact_id,
        list(_MUC_DICH_CHAN_GHI_NHO_AI),
    )
    return bi_chan is None


async def xac_dinh_can_cu_xu_ly_ghi_nho_ai(
    csdl: Any,
    *,
    contact_id: UUID | None,
) -> str:
    """Trả căn cứ xử lý hiện hành của AI Memory trên hồ sơ (`explicit_consent` | `cskh_operational_minimization` | `blocked_by_withdrawal`)."""
    if contact_id is None or not _co_pool_that(csdl):
        return "cskh_operational_minimization"
    if not await khach_cho_phep_ghi_nho_ai(csdl, contact_id=contact_id):
        return "blocked_by_withdrawal"
    co_toan_ho_so = await csdl.fetchrow(
        """
        SELECT 1 AS ok
        FROM contact_consents
        WHERE contact_id = $1
          AND account_id IS NULL
          AND lower(btrim(purpose)) = ANY($2::text[])
          AND status = 'granted'
        LIMIT 1
        """,
        contact_id,
        list(_MUC_DICH_CHAN_GHI_NHO_AI),
    )
    if co_toan_ho_so:
        return "explicit_consent"
    du_moi_kenh_row = await csdl.fetchrow(
        """
        SELECT (count(cp.id) > 0 AND bool_and(cc.id IS NOT NULL)) AS ok
        FROM contact_points cp
        JOIN channel_accounts ca ON ca.id = cp.channel_account_id
        LEFT JOIN contact_consents cc
          ON cc.contact_id = cp.contact_id
         AND cc.account_id = cp.channel_account_id
         AND lower(btrim(cc.purpose)) = ANY($2::text[])
         AND cc.status = 'granted'
        WHERE cp.contact_id = $1
          AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
        """,
        contact_id,
        list(_MUC_DICH_CHAN_GHI_NHO_AI),
    )
    return "explicit_consent" if bool(du_moi_kenh_row and du_moi_kenh_row.get("ok")) else "cskh_operational_minimization"


async def _tap_contact_hoat_dong_cua_cap_legacy(
    csdl: Any,
    *,
    customer_ref: str,
    channel: str,
) -> set[UUID]:
    """Tìm tập `contact_id` hoạt động đang sở hữu cặp `(customer_ref, channel)` trên mọi tài khoản kênh thực."""
    ref_sach = (customer_ref or "").strip()
    kenh_norm = (channel or "").strip().lower()
    if (
        not ref_sach
        or not kenh_norm
        or kenh_norm in ("phong_thu", "c360")
        or ref_sach.startswith(("c360:", "unlinked:", "an-danh:"))
        or la_ref_nhom(ref_sach)
        or not _co_pool_that(csdl)
    ):
        return set()

    raw_rows = await csdl.fetch(
        """
        SELECT DISTINCT cp.contact_id
        FROM contact_points cp
        JOIN channel_accounts ca ON ca.id = cp.channel_account_id
        WHERE cp.external_user_id = $1
          AND (
              lower(btrim(COALESCE(ca.channel, ''))) = $2
              OR lower(btrim(COALESCE(cp.metadata->>'channel', ''))) = $2
          )
          AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
          AND COALESCE(cp.external_user_id, '') NOT LIKE 'nhom:%'
          AND COALESCE(cp.external_user_id, '') NOT LIKE 'an-danh:%'
        UNION
        SELECT DISTINCT cv.contact_id
        FROM conversations cv
        LEFT JOIN channel_accounts ca2 ON ca2.id = cv.account_id
        WHERE cv.customer_ref = $1
          AND cv.contact_id IS NOT NULL
          AND COALESCE(cv.thread_type, 0) <> 1
          AND COALESCE(cv.customer_ref, '') NOT LIKE 'nhom:%'
          AND COALESCE(cv.external_id, '') NOT LIKE 'nhom:%'
          AND lower(btrim(COALESCE(cv.channel, ''))) <> 'phong_thu'
          AND lower(btrim(COALESCE(cv.nen_tang, ''))) <> 'phong_thu'
          AND lower(btrim(COALESCE(ca2.channel, ''))) <> 'phong_thu'
          AND (
              lower(btrim(COALESCE(cv.channel, ''))) = $2
              OR lower(btrim(COALESCE(ca2.channel, ''))) = $2
              OR lower(btrim(COALESCE(cv.nen_tang, ''))) = $2
          )
        """,
        ref_sach,
        kenh_norm,
    )
    ket_qua: set[UUID] = set()
    for r in raw_rows:
        c_cand = _ep_uuid_an_toan(r.get("contact_id"))
        if c_cand is None:
            continue
        act_cid, st = await _phan_giai_contact_goc_hoat_dong(csdl, c_cand)
        if st == "active" and act_cid is not None:
            ket_qua.add(act_cid)
    return ket_qua


async def _la_cap_legacy_don_tri_cho_contact(
    csdl: Any,
    *,
    customer_ref: str,
    channel: str,
    contact_id: UUID,
) -> bool:
    """Chỉ trả `True` khi cặp legacy `(customer_ref, channel)` ánh xạ ĐƠN TRỊ duy nhất về `contact_id` (0 rò rỉ chéo tài khoản kênh)."""
    tap = await _tap_contact_hoat_dong_cua_cap_legacy(
        csdl, customer_ref=customer_ref, channel=channel
    )
    return tap == {contact_id}


async def _ket_luan_ngu_canh_contact(
    muc_tieu: Any, raw_cid: UUID | None, point_uuid: UUID | None, acc_uuid: UUID | None,
) -> dict[str, Any]:
    """Từ `contact_id` thô: lần về hồ sơ gốc còn hoạt động rồi kiểm sự đồng ý ghi nhớ AI — chặn fail-closed."""
    if raw_cid is None:
        return {
            "blocked": False,
            "contact_id": None,
            "origin_contact_id": None,
            "contact_point_id": point_uuid,
            "account_id": acc_uuid,
            "la_phong_thu": False,
        }

    active_cid, st = await _phan_giai_contact_goc_hoat_dong(muc_tieu, raw_cid)
    if st in ("deleted", "group"):
        return {
            "blocked": True,
            "contact_id": None,
            "origin_contact_id": None,
            "contact_point_id": point_uuid,
            "account_id": acc_uuid,
            "la_phong_thu": False,
        }
    if active_cid is not None:
        cho_phep = await khach_cho_phep_ghi_nho_ai(
            muc_tieu, contact_id=active_cid, account_id=acc_uuid
        )
        if not cho_phep:
            return {
                "blocked": True,
                "consent_withdrawn": True,
                "contact_id": active_cid,
                "origin_contact_id": raw_cid,
                "contact_point_id": point_uuid,
                "account_id": acc_uuid,
                "la_phong_thu": False,
            }

    return {
        "blocked": False,
        "contact_id": active_cid,
        "origin_contact_id": raw_cid or active_cid,
        "contact_point_id": point_uuid,
        "account_id": acc_uuid,
        "la_phong_thu": False,
    }


async def _phan_giai_ngu_canh_contact(
    *,
    customer_ref: str,
    channel: str,
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
    csdl: Any = None,
) -> dict[str, Any]:
    """Phân giải bảo thủ `contact_id` hoạt động từ `conversation_id` / `contact_id` / `(customer_ref, channel)`.

    - Tuyệt đối tách biệt kênh `phong_thu` và hội thoại nhóm (`thread_type = 1`, `nhom:...`).
    - Không tự gán `contact_id` khi `(customer_ref, channel)` mơ hồ (`>= 2` hồ sơ khác nhau).
    """
    muc_tieu = csdl if csdl is not None else db
    kenh_norm = (channel or "").strip().lower()
    la_phong_thu = kenh_norm == "phong_thu"
    if la_ref_nhom(customer_ref or ""):
        return {
            "blocked": True,
            "contact_id": None,
            "origin_contact_id": None,
            "contact_point_id": None,
            "account_id": None,
            "la_phong_thu": la_phong_thu,
        }
    if la_phong_thu or not _co_pool_that(muc_tieu):
        return {
            "blocked": False,
            "contact_id": None,
            "origin_contact_id": None,
            "contact_point_id": None,
            "account_id": None,
            "la_phong_thu": la_phong_thu,
        }

    cid_in = _ep_uuid_an_toan(contact_id)
    conv_uuid = _ep_uuid_an_toan(conversation_id)
    point_uuid: UUID | None = None
    acc_uuid: UUID | None = None
    raw_cid: UUID | None = cid_in

    if conv_uuid is not None:
        cv = await muc_tieu.fetchrow(
            """
            SELECT cv.contact_id, cv.contact_point_id, cv.account_id,
                   cv.thread_type, cv.channel, cv.nen_tang, cv.customer_ref, cv.external_id,
                   ca.channel AS account_channel
            FROM conversations cv
            LEFT JOIN channel_accounts ca ON ca.id = cv.account_id
            WHERE cv.id = $1
            """,
            conv_uuid,
        )
        if cv is not None:
            if (
                int(cv.get("thread_type") or 0) == 1
                or la_ref_nhom(str(cv.get("customer_ref") or ""))
                or la_ref_nhom(str(cv.get("external_id") or ""))
            ):
                return {
                    "blocked": True,
                    "contact_id": None,
                    "origin_contact_id": None,
                    "contact_point_id": None,
                    "account_id": None,
                    "la_phong_thu": False,
                }
            if any(
                str(cv.get(k) or "").strip().lower() == "phong_thu"
                for k in ("channel", "nen_tang", "account_channel")
            ):
                return {
                    "blocked": False,
                    "contact_id": None,
                    "origin_contact_id": None,
                    "contact_point_id": None,
                    "account_id": None,
                    "la_phong_thu": True,
                }
            point_uuid = _ep_uuid_an_toan(cv.get("contact_point_id"))
            acc_uuid = _ep_uuid_an_toan(cv.get("account_id"))
            if raw_cid is None:
                raw_cid = _ep_uuid_an_toan(cv.get("contact_id"))

    if raw_cid is None and customer_ref and kenh_norm:
        if acc_uuid is not None:
            # Đã biết rõ `account_id` từ hội thoại: chỉ phân giải `contact_points` thuộc ĐÚNG `account_id` này,
            # tuyệt đối không lấy `ho_so_khach` hay `contact_points` của tài khoản kênh khác cùng loại `channel`!
            pt_acc = await muc_tieu.fetchrow(
                """
                SELECT cp.id AS point_id, cp.contact_id
                FROM contact_points cp
                JOIN channel_accounts ca ON ca.id = cp.channel_account_id
                WHERE cp.channel_account_id = $1
                  AND cp.external_user_id = $2
                  AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
                  AND COALESCE(cp.external_user_id, '') NOT LIKE 'nhom:%'
                  AND COALESCE(cp.external_user_id, '') NOT LIKE 'an-danh:%'
                LIMIT 1
                """,
                acc_uuid,
                customer_ref,
            )
            if pt_acc is not None:
                raw_cid = _ep_uuid_an_toan(pt_acc.get("contact_id"))
                point_uuid = point_uuid or _ep_uuid_an_toan(pt_acc.get("point_id"))
        else:
            # Không có `conversation_id` / `account_id`: kiểm tra tính đơn trị toàn cục trên mọi kênh trước!
            tap_ung_vien = await _tap_contact_hoat_dong_cua_cap_legacy(
                muc_tieu, customer_ref=customer_ref, channel=kenh_norm
            )
            if len(tap_ung_vien) > 1:
                # Mơ hồ giữa >= 2 khách hàng / tài khoản kênh -> chặn fail-closed để không rò rỉ hoặc ghi đè chéo!
                return {
                    "blocked": True,
                    "ambiguous_legacy_ref": True,
                    "contact_id": None,
                    "origin_contact_id": None,
                    "contact_point_id": None,
                    "account_id": None,
                    "la_phong_thu": False,
                }
            if len(tap_ung_vien) == 1:
                raw_cid = next(iter(tap_ung_vien))
                pt_one = await muc_tieu.fetchrow(
                    """
                    SELECT cp.id AS point_id, cp.channel_account_id
                    FROM contact_points cp
                    JOIN channel_accounts ca ON ca.id = cp.channel_account_id
                    WHERE cp.external_user_id = $1
                      AND lower(btrim(COALESCE(ca.channel, ''))) = $2
                      AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
                    LIMIT 1
                    """,
                    customer_ref,
                    kenh_norm,
                )
                if pt_one is not None:
                    point_uuid = point_uuid or _ep_uuid_an_toan(pt_one.get("point_id"))
                    acc_uuid = acc_uuid or _ep_uuid_an_toan(pt_one.get("channel_account_id"))
            else:
                hs_exist = await muc_tieu.fetchrow(
                    "SELECT contact_id FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2",
                    customer_ref,
                    channel,
                )
                if hs_exist and hs_exist.get("contact_id"):
                    raw_cid = _ep_uuid_an_toan(hs_exist["contact_id"])

    return await _ket_luan_ngu_canh_contact(muc_tieu, raw_cid, point_uuid, acc_uuid)


async def _tai_cac_dong_ho_so_cua_contact(
    csdl: Any,
    contact_id: UUID,
    *,
    for_update: bool = False,
    include_unambiguous_legacy: bool = True,
) -> list[dict[str, Any]]:
    """Đọc toàn bộ dòng `ho_so_khach` thuộc `contact_id` (kèm dòng legacy `contact_id IS NULL` chỉ khi đơn trị 1-1)."""
    hau_to_khoa = " FOR UPDATE" if for_update else ""
    rows = await csdl.fetch(
        f"""
        SELECT h.*
        FROM ho_so_khach h
        WHERE lower(btrim(COALESCE(h.channel, ''))) <> 'phong_thu'
          AND COALESCE(h.customer_ref, '') NOT LIKE 'nhom:%'
          AND COALESCE(h.customer_ref, '') NOT LIKE 'an-danh:%'
          AND h.contact_id = $1
        ORDER BY h.lan_cuoi DESC, h.id ASC{hau_to_khoa}
        """,
        contact_id,
    )
    ket_qua = [dict(r) for r in rows]
    da_co_id = {str(r["id"]) for r in ket_qua if r.get("id") is not None}

    if include_unambiguous_legacy and _co_pool_that(csdl):
        cand_legacy = await csdl.fetch(
            f"""
            WITH RECURSIVE cluster_cids(id, depth) AS (
                SELECT $1::uuid, 0
                UNION ALL
                SELECT c.id, cc.depth + 1
                FROM contacts c
                JOIN cluster_cids cc ON c.merged_into = cc.id
                WHERE c.status = 'merged' AND cc.depth < 16
            ),
            owned_pairs AS (
                SELECT DISTINCT cp.external_user_id AS ref, lower(btrim(COALESCE(ca.channel, ''))) AS ch
                FROM contact_points cp
                JOIN channel_accounts ca ON ca.id = cp.channel_account_id
                WHERE cp.contact_id IN (SELECT id FROM cluster_cids)
                  AND lower(btrim(COALESCE(ca.channel, ''))) <> 'phong_thu'
                  AND COALESCE(cp.external_user_id, '') NOT LIKE 'nhom:%'
                  AND COALESCE(cp.external_user_id, '') NOT LIKE 'an-danh:%'
                UNION
                SELECT DISTINCT cv.customer_ref AS ref, lower(btrim(COALESCE(cv.channel, ''))) AS ch
                FROM conversations cv
                LEFT JOIN channel_accounts ca2 ON ca2.id = cv.account_id
                WHERE cv.contact_id IN (SELECT id FROM cluster_cids)
                  AND COALESCE(cv.thread_type, 0) <> 1
                  AND COALESCE(cv.customer_ref, '') NOT LIKE 'nhom:%'
                  AND COALESCE(cv.external_id, '') NOT LIKE 'nhom:%'
                  AND lower(btrim(COALESCE(cv.channel, ''))) <> 'phong_thu'
                  AND lower(btrim(COALESCE(ca2.channel, ''))) <> 'phong_thu'
            )
            SELECT h.*
            FROM ho_so_khach h
            WHERE h.contact_id IS NULL
              AND lower(btrim(COALESCE(h.channel, ''))) <> 'phong_thu'
              AND COALESCE(h.customer_ref, '') NOT LIKE 'nhom:%'
              AND COALESCE(h.customer_ref, '') NOT LIKE 'an-danh:%'
              AND EXISTS (
                  SELECT 1 FROM owned_pairs op
                  WHERE op.ref = h.customer_ref
                    AND op.ch = lower(btrim(COALESCE(h.channel, '')))
              )
            ORDER BY h.lan_cuoi DESC, h.id ASC{hau_to_khoa}
            """,
            contact_id,
        )
        for lr in cand_legacy:
            lr_dict = dict(lr)
            lid = str(lr_dict.get("id") or "")
            if lid in da_co_id:
                continue
            if await _la_cap_legacy_don_tri_cho_contact(
                csdl,
                customer_ref=str(lr_dict.get("customer_ref") or ""),
                channel=str(lr_dict.get("channel") or ""),
                contact_id=contact_id,
            ):
                ket_qua.append(lr_dict)
                da_co_id.add(lid)

    return ket_qua


def _tong_hop_mau_tu_cac_dong(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, str], datetime | None, datetime | None]:
    """Hợp nhất `ghi_nho` từ nhiều dòng kênh của cùng một khách, áp dụng tombstone và thứ tự ưu tiên."""
    tombstones: dict[str, str] = {}
    lan_dau_min: datetime | None = None
    lan_cuoi_max: datetime | None = None

    for r in rows:
        ld = r.get("lan_dau")
        lc = r.get("lan_cuoi")
        if isinstance(ld, datetime) and (lan_dau_min is None or ld < lan_dau_min):
            lan_dau_min = ld
        if isinstance(lc, datetime) and (lan_cuoi_max is None or lc > lan_cuoi_max):
            lan_cuoi_max = lc
        for ts in _giai_ma_danh_sach_json(r.get("ghi_nho_da_xoa")):
            khoa_xoa = _chuan_khoa_noi_dung(
                str(ts.get("noi_dung_chuan") or ts.get("noi_dung") or "")
            )
            if not khoa_xoa:
                continue
            luc_xoa = str(ts.get("deleted_at") or "")
            if khoa_xoa not in tombstones or luc_xoa > tombstones[khoa_xoa]:
                tombstones[khoa_xoa] = luc_xoa

    ung_vien: list[dict[str, Any]] = []
    for r in rows:
        row_id = str(r.get("id") or "")
        row_ch = str(r.get("channel") or "")
        row_ref = str(r.get("customer_ref") or "")
        row_cid = str(r["contact_id"]) if r.get("contact_id") else None
        for idx, m in enumerate(_giai_ma_danh_sach_json(r.get("ghi_nho"))):
            nd = str(m.get("noi_dung") or "").strip()
            if not nd:
                continue
            khoa = _chuan_khoa_noi_dung(nd)
            nv_xn = bool(m.get("nhan_vien_xac_nhan")) or str(m.get("nguon") or "") == "nhan_vien"
            luc_mau = str(m.get("luc") or "")
            if khoa in tombstones:
                luc_xoa = tombstones[khoa]
                # Mẩu tự động trùng với mẩu đã bị nhân viên xóa sẽ bị chặn; chỉ nhân viên xác nhận mới hơn mới ghi đè
                if not (nv_xn and luc_xoa and luc_mau > luc_xoa):
                    continue
            ban_sao = dict(m)
            ban_sao["id"] = str(m.get("id") or _tao_id_mau(f"{row_id}:{idx}", nd))
            ban_sao["noi_dung"] = nd
            ban_sao["nguon"] = str(m.get("nguon") or ("nhan_vien" if nv_xn else "agent_ghi"))
            ban_sao["nhan_vien_xac_nhan"] = nv_xn
            ban_sao["so_lan"] = max(1, int(m.get("so_lan") or 1))
            ban_sao["luc"] = luc_mau
            ban_sao["origin_channel"] = str(m.get("origin_channel") or row_ch)
            ban_sao["origin_customer_ref"] = str(m.get("origin_customer_ref") or row_ref)
            if not ban_sao.get("origin_contact_id") and row_cid:
                ban_sao["origin_contact_id"] = row_cid
            ban_sao["_row_id"] = row_id
            ban_sao["_row_channel"] = row_ch
            ung_vien.append(ban_sao)

    ung_vien.sort(
        key=lambda m: (
            1 if m.get("nhan_vien_xac_nhan") else 0,
            _UU_TIEN_NGUON.get(str(m.get("nguon") or ""), 0),
            str(m.get("luc") or ""),
        ),
        reverse=True,
    )

    theo_khoa: dict[str, dict[str, Any]] = {}
    da_chot_don_tri: dict[str, dict[str, Any]] = {}
    ket_qua: list[dict[str, Any]] = []

    for m in ung_vien:
        khoa = _chuan_khoa_noi_dung(m["noi_dung"])
        if khoa in theo_khoa:
            theo_khoa[khoa]["so_lan"] = int(theo_khoa[khoa].get("so_lan", 1)) + int(m.get("so_lan", 1))
            continue

        tt = _tien_to_don_tri(m["noi_dung"])
        if tt is not None and tt in da_chot_don_tri:
            winner = da_chot_don_tri[tt]
            # Nếu đã có mẩu được nhân viên xác nhận (hoặc độ ưu tiên/thời gian cao hơn) cho thuộc tính đơn trị
            # như "Loại da: ...", ẩn mẩu cũ/tự động mâu thuẫn để AI không nhận hai loại da trái ngược nhau.
            if winner.get("nhan_vien_xac_nhan") or not m.get("nhan_vien_xac_nhan"):
                continue

        theo_khoa[khoa] = m
        if tt is not None and tt not in da_chot_don_tri:
            da_chot_don_tri[tt] = m
        ket_qua.append(m)

    return ket_qua, tombstones, lan_dau_min, lan_cuoi_max


async def lay(
    customer_ref: str,
    channel: str,
    *,
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
) -> dict | None:
    """Hồ sơ của một khách (hợp nhất xuyên kênh theo `contact_id` nếu có), hoặc None nếu chưa từng gặp."""
    # Hội thoại NHÓM không có "trí nhớ về khách": nhóm không phải một
    # người. Bản trước khoá hồ sơ theo người gửi tin nhóm — hồ sơ riêng của
    # một thành viên bị đọc vào câu trả lời trong nhóm (lộ cho cả nhóm), và
    # chuyện trong nhóm bị ghi vào hồ sơ riêng của họ. AI đã không chạy với
    # tin nhóm (xu_ly_tin_vao); đây là lưới thứ hai ở chính chỗ đọc/ghi.
    if (not customer_ref and contact_id is None and conversation_id is None) or (
        customer_ref and la_ref_nhom(customer_ref)
    ):
        return None

    ctx = await _phan_giai_ngu_canh_contact(
        customer_ref=customer_ref,
        channel=channel,
        conversation_id=conversation_id,
        contact_id=contact_id,
    )
    if ctx["blocked"]:
        return None

    cid_eff: UUID | None = ctx["contact_id"]
    if cid_eff is not None:
        rows = await _tai_cac_dong_ho_so_cua_contact(db, cid_eff)
        if not rows:
            return None
        mau_gop, _, lan_dau, lan_cuoi = _tong_hop_mau_tu_cac_dong(rows)
        goc = dict(rows[0])
        goc["contact_id"] = cid_eff
        goc["ghi_nho"] = [
            {k: v for k, v in m.items() if not k.startswith("_")}
            for m in mau_gop
        ]
        if lan_dau is not None:
            goc["lan_dau"] = lan_dau
        if lan_cuoi is not None:
            goc["lan_cuoi"] = lan_cuoi
        return goc

    if not customer_ref:
        return None
    if _co_pool_that(db):
        # Đường chưa gắn `contact_id` (ví dụ hội thoại chưa nối C360 trên một tài khoản kênh cụ thể,
        # hoặc dữ liệu legacy thực sự không có contact): tuyệt đối KHÔNG đọc dòng đã thuộc về `contact_id` khác
        # và KHÔNG đọc dòng legacy mơ hồ khi cặp `(customer_ref, channel)` đã thuộc về hồ sơ C360 trên kênh khác!
        if (channel or "").strip().lower() != "phong_thu":
            tap_so_huu = await _tap_contact_hoat_dong_cua_cap_legacy(
                db, customer_ref=customer_ref, channel=channel
            )
            if tap_so_huu:
                return None
        eff_ref = (
            f"unlinked:{ctx['account_id']}:{customer_ref}"
            if ctx.get("account_id") is not None and (channel or "").strip().lower() != "phong_thu"
            else customer_ref
        )
        row_don = await db.fetchrow(
            "SELECT * FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2 AND contact_id IS NULL",
            eff_ref,
            channel,
        )
        if row_don is None and eff_ref != customer_ref:
            row_don = await db.fetchrow(
                "SELECT * FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2 AND contact_id IS NULL",
                customer_ref,
                channel,
            )
    else:
        row_don = await db.fetchrow(
            "SELECT * FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2",
            customer_ref,
            channel,
        )
    if not row_don:
        return None
    mau_don, _, _, _ = _tong_hop_mau_tu_cac_dong([dict(row_don)])
    out_don = dict(row_don)
    out_don["ghi_nho"] = [
        {k: v for k, v in m.items() if not k.startswith("_")}
        for m in mau_don
    ]
    return out_don


async def _bao_dam(
    customer_ref: str,
    channel: str,
    ten: str = "",
    *,
    contact_id: UUID | None = None,
    account_id: UUID | None = None,
    csdl: Any = None,
) -> dict:
    muc_tieu = csdl if csdl is not None else db
    if contact_id is not None and _co_pool_that(muc_tieu):
        dung_khoa_goc = False
        if customer_ref.startswith("c360:") and channel == "c360":
            dung_khoa_goc = True
        else:
            hien_co = await muc_tieu.fetchrow(
                "SELECT id, contact_id FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2",
                customer_ref,
                channel,
            )
            don_tri = await _la_cap_legacy_don_tri_cho_contact(
                muc_tieu,
                customer_ref=customer_ref,
                channel=channel,
                contact_id=contact_id,
            )
            if hien_co is not None:
                hc_cid = _ep_uuid_an_toan(hien_co.get("contact_id"))
                if hc_cid == contact_id or (hc_cid is None and don_tri):
                    dung_khoa_goc = True
            else:
                tap_all = await _tap_contact_hoat_dong_cua_cap_legacy(
                    muc_tieu, customer_ref=customer_ref, channel=channel
                )
                if don_tri or len(tap_all) == 0:
                    dung_khoa_goc = True

        khoa_ref = (
            customer_ref
            if dung_khoa_goc
            else f"c360:{contact_id}:{account_id or 'ch'}:{customer_ref}"
        )
        return await muc_tieu.fetchrow_chac(
            """
            INSERT INTO ho_so_khach (customer_ref, channel, ten, contact_id)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (customer_ref, channel) DO UPDATE
                SET ten = coalesce(nullif(EXCLUDED.ten, ''), ho_so_khach.ten),
                    contact_id = CASE
                        WHEN ho_so_khach.contact_id IS NULL THEN EXCLUDED.contact_id
                        ELSE ho_so_khach.contact_id
                    END,
                    lan_cuoi = now()
            RETURNING *
            """,
            khoa_ref,
            channel,
            ten,
            contact_id,
        )

    if _co_pool_that(muc_tieu) and (channel or "").strip().lower() != "phong_thu":
        hien_co_unlinked = await muc_tieu.fetchrow(
            "SELECT id, contact_id FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2",
            customer_ref,
            channel,
        )
        tap_so_huu = await _tap_contact_hoat_dong_cua_cap_legacy(
            muc_tieu, customer_ref=customer_ref, channel=channel
        )
        if (hien_co_unlinked is not None and hien_co_unlinked.get("contact_id") is not None) or tap_so_huu:
            khoa_unlinked = f"unlinked:{account_id or 'legacy'}:{customer_ref}"
            return await muc_tieu.fetchrow_chac(
                """
                INSERT INTO ho_so_khach (customer_ref, channel, ten)
                VALUES ($1, $2, $3)
                ON CONFLICT (customer_ref, channel) DO UPDATE
                    SET ten = coalesce(nullif(EXCLUDED.ten, ''), ho_so_khach.ten),
                        lan_cuoi = now()
                RETURNING *
                """,
                khoa_unlinked,
                channel,
                ten,
            )

    return await muc_tieu.fetchrow_chac(
        """
        INSERT INTO ho_so_khach (customer_ref, channel, ten)
        VALUES ($1, $2, $3)
        ON CONFLICT (customer_ref, channel) DO UPDATE
            SET ten = coalesce(nullif(EXCLUDED.ten, ''), ho_so_khach.ten),
                lan_cuoi = now()
        RETURNING *
        """,
        customer_ref,
        channel,
        ten,
    )


async def ghi(
    customer_ref: str,
    channel: str,
    noi_dung: str,
    *,
    nguon: str = "agent_ghi",
    ten: str = "",
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
    nhan_vien_xac_nhan: bool = False,
    actor_username: str | None = None,
) -> None:
    """
    Thêm một mẩu ghi nhớ.

    Không ghi trùng: cùng nội dung thì chỉ cập nhật thời điểm. Khách nói
    "da dầu" mười lần thì hồ sơ vẫn chỉ có một dòng.
    Không khôi phục mẩu đã bị nhân viên xóa (`ghi_nho_da_xoa`) từ luồng tự động.
    """
    noi_dung = (noi_dung or "").strip()
    if not noi_dung or not customer_ref or la_ref_nhom(customer_ref):
        return
    if nguon not in NGUON:
        nguon = "agent_ghi"

    la_nv_xac_nhan = bool(nhan_vien_xac_nhan) or nguon == "nhan_vien"
    ctx = await _phan_giai_ngu_canh_contact(
        customer_ref=customer_ref,
        channel=channel,
        conversation_id=conversation_id,
        contact_id=contact_id,
    )
    if ctx["blocked"]:
        return

    cid_eff: UUID | None = ctx["contact_id"]
    if not la_nv_xac_nhan:
        # Gate 2: Không mặc định thiếu consent là được khai thác/lưu trữ mọi thông tin.
        # Khi chưa có `explicit_consent` (căn cứ `cskh_operational_minimization`), luồng tự động từ chối lưu PII thô (SĐT, email, địa chỉ chi tiết).
        if nen_khach_hang.co_kha_nang_chua_pii_van_ban(noi_dung):
            can_cu = await xac_dinh_can_cu_xu_ly_ghi_nho_ai(db, contact_id=cid_eff)
            if can_cu != "explicit_consent":
                # Có dấu vết, KHÔNG kèm nội dung: ghi lại số điện thoại để báo rằng
                # mình đã không lưu số điện thoại là phá chính điều đang bảo vệ.
                _log.info(
                    "Bỏ qua một mẩu trí nhớ AI có dấu hiệu dữ liệu cá nhân vì khách chưa có đồng ý rõ ràng "
                    "(contact_id=%s, kênh=%s, nguồn=%s, căn cứ=%s)",
                    cid_eff, channel, nguon, can_cu,
                )
                return
    origin_cid: UUID | None = ctx["origin_contact_id"] or cid_eff
    point_uuid: UUID | None = ctx["contact_point_id"]
    khoa_moi = _chuan_khoa_noi_dung(noi_dung)

    # Kiểm tra tombstone xuyên kênh trên toàn bộ hồ sơ `contact_id` trước khi trích xuất tự động
    if cid_eff is not None and not la_nv_xac_nhan and _co_pool_that(db):
        cac_dong = await _tai_cac_dong_ho_so_cua_contact(db, cid_eff)
        _, tombstones_all, _, _ = _tong_hop_mau_tu_cac_dong(cac_dong)
        if khoa_moi in tombstones_all:
            return

    # Khách chưa nối Customer 360 thì gọi `_bao_dam` đúng như trước khi có
    # trí nhớ xuyên kênh: đường cũ (khoá theo `(customer_ref, channel)`) phải
    # chạy y nguyên, kể cả với bản thay thế chỉ biết ba tham số ấy.
    if cid_eff is None and ctx.get("account_id") is None:
        ho_so = await _bao_dam(customer_ref, channel, ten)
    else:
        ho_so = await _bao_dam(
            customer_ref,
            channel,
            ten,
            contact_id=cid_eff,
            account_id=ctx.get("account_id"),
        )
    da_xoa_cuc_bo = _giai_ma_danh_sach_json(ho_so.get("ghi_nho_da_xoa"))
    if not la_nv_xac_nhan:
        for ts in da_xoa_cuc_bo:
            if _chuan_khoa_noi_dung(str(ts.get("noi_dung_chuan") or ts.get("noi_dung") or "")) == khoa_moi:
                return

    mau = _giai_ma_danh_sach_json(ho_so.get("ghi_nho"))
    now_iso = datetime.now(timezone.utc).isoformat()
    row_id_str = str(ho_so.get("id") or f"{customer_ref}:{channel}")

    for m in mau:
        if m.get("noi_dung", "").lower() == noi_dung.lower():
            m["luc"] = now_iso
            m["so_lan"] = int(m.get("so_lan", 1)) + 1
            if not m.get("id"):
                m["id"] = _tao_id_mau(row_id_str, noi_dung)
            if la_nv_xac_nhan:
                m["nguon"] = "nhan_vien"
                m["nhan_vien_xac_nhan"] = True
                if actor_username:
                    m["updated_by"] = actor_username
            break
    else:
        item_moi: dict[str, Any] = {
            "id": _tao_id_mau(f"{row_id_str}:{now_iso}", noi_dung),
            "noi_dung": noi_dung,
            "nguon": nguon,
            "nhan_vien_xac_nhan": la_nv_xac_nhan,
            "luc": now_iso,
            "so_lan": 1,
            "origin_channel": channel,
            "origin_customer_ref": customer_ref,
        }
        if origin_cid is not None:
            item_moi["origin_contact_id"] = str(origin_cid)
        if point_uuid is not None:
            item_moi["origin_point_id"] = str(point_uuid)
        if actor_username:
            item_moi["updated_by"] = actor_username
        mau.append(item_moi)

    # Giữ mẩu mới nhất, nhưng ưu tiên mẩu nhân viên xác nhận rồi tới mẩu suy ra
    # từ hành động thật: chúng kiểm chứng được, còn `agent_ghi` chỉ là điều
    # agent nghe được. Mẩu bền (loại da, điều khách nói về an toàn) có chỗ
    # riêng — xem `_xep`.
    mau = _xep(mau)
    mau = mau[: SO_GHI_NHO_BEN_TOI_DA + SO_GHI_NHO_TOI_DA * 2]

    if _co_pool_that(db) and ho_so.get("id") is not None:
        if cid_eff is not None:
            await db.execute(
                "UPDATE ho_so_khach SET ghi_nho = $2, contact_id = COALESCE(contact_id, $3), lan_cuoi = now() "
                "WHERE id = $1",
                ho_so["id"],
                mau,
                cid_eff,
            )
        else:
            await db.execute(
                "UPDATE ho_so_khach SET ghi_nho = $2, lan_cuoi = now() WHERE id = $1",
                ho_so["id"],
                mau,
            )
    else:
        await db.execute(
            "UPDATE ho_so_khach SET ghi_nho = $3, lan_cuoi = now() "
            "WHERE customer_ref = $1 AND channel = $2",
            customer_ref,
            channel,
            mau,
        )


async def tu_tool(
    customer_ref: str,
    channel: str,
    ten_tool: str,
    args: dict,
    *,
    ket_qua: Any = None,
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
) -> None:
    """
    Rút hiểu biết từ một lời gọi công cụ.

    Đây là nguồn dữ liệu chính, và là lý do hồ sơ không thể bịa: agent chỉ
    gọi `goi_y_san_pham(loai_da="da dầu")` khi khách đã nói điều đó.

    `ket_qua` là thứ công cụ TRẢ VỀ. Việc mua hàng chỉ được ghi khi công cụ
    báo đã tạo được đơn — model gọi `tao_don_hang` không có nghĩa là có đơn.
    """
    if not customer_ref or la_ref_nhom(customer_ref):
        return

    if ten_tool == "goi_y_san_pham":
        if (loai := (args.get("loai_da") or "").strip()):
            await ghi(
                customer_ref,
                channel,
                f"Loại da: {loai}",
                nguon="hanh_dong",
                conversation_id=conversation_id,
                contact_id=contact_id,
            )
        if (nhu_cau := (args.get("nhu_cau") or "").strip()):
            await ghi(
                customer_ref,
                channel,
                f"Quan tâm: {nhu_cau}",
                nguon="hanh_dong",
                conversation_id=conversation_id,
                contact_id=contact_id,
            )

    elif ten_tool == "chuyen_nhan_vien":
        if (ly_do := (args.get("ly_do") or "").strip()):
            await ghi(
                customer_ref,
                channel,
                f"Đã từng chuyển nhân viên: {ly_do}"[:180],
                nguon="hanh_dong",
                conversation_id=conversation_id,
                contact_id=contact_id,
            )

    elif ten_tool == "tao_don_hang":
        # Không có kết quả, hoặc kết quả không nói "tạo được" -> KHÔNG ghi.
        # Bản trước ghi "Đã mua" cho cả đơn hụt (hết hàng, thiếu số điện
        # thoại): hồ sơ nói khách đã mua thứ họ chưa từng mua.
        if not isinstance(ket_qua, dict) or ket_qua.get("tao_duoc") is not True:
            return
        ten = (args.get("khach_ten") or "").strip()
        # Ưu tiên tên trong KẾT QUẢ (tên danh mục, đúng món đã lên đơn); lời
        # model gõ ở tham số có thể là tên rút gọn. Khoá của tham số là
        # `ten_san_pham` theo schema công cụ — bản trước đọc `ten` nên đơn
        # một món không ghi gì, đơn hai món ghi mẩu rác "Đã mua: ,".
        mon = [i for i in (ket_qua.get("items") or []) if isinstance(i, dict)] \
            or [i for i in (args.get("items") or []) if isinstance(i, dict)]
        ten_mon = [
            str(i.get("ten") or i.get("ten_san_pham") or i.get("ma") or "").strip()
            for i in mon
        ]
        sp = ", ".join(t for t in ten_mon if t)[:180]
        if sp:
            # Đơn chờ duyệt / chờ đồng bộ CHƯA phải đã mua: nhân viên còn có
            # thể từ chối. Ghi đúng mức đã xảy ra.
            dau = ("Đã mua" if ket_qua.get("trang_thai") == "da_chot"
                   else "Đã đặt, chờ xác nhận")
            await ghi(
                customer_ref,
                channel,
                f"{dau}: {sp}",
                nguon="don_hang",
                ten=ten,
                conversation_id=conversation_id,
                contact_id=contact_id,
            )


async def tu_tin_nhan(
    customer_ref: str,
    channel: str,
    tin: str,
    *,
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
) -> None:
    """
    Rút hiểu biết từ chính lời khách nói.

    Chỉ khớp từ khoá có sẵn trong catalog và một danh sách ngắn điều đáng
    nhớ lâu dài. Không suy diễn, không gọi model — mẩu ghi ra đúng bằng chữ
    khách đã gõ, nên không thể bịa.

    Cố ý KHÔNG bắt những thứ nhất thời ("hôm nay da em hơi khô") — hồ sơ để
    nhớ điều bền, không phải nhật ký tâm trạng.
    """
    if not customer_ref or not tin or la_ref_nhom(customer_ref):
        return
    # NFC trước khi so: bộ gõ tổ hợp cho ra cùng chữ khác byte, không chuẩn
    # hoá thì không từ khoá có dấu nào khớp và mẩu lặng lẽ không được ghi.
    low = _go_dai_tu(unicodedata.normalize("NFC", tin).lower())

    for tu in _tu_khoa_loai_da():
        # Với loại da chỉ loại câu PHỦ ĐỊNH ("em không phải da dầu"). Câu hỏi
        # "da dầu dùng được không shop?" gần như luôn do người da dầu hỏi.
        if tu in low and _khach_khang_dinh(low, tu, xet_cau_hoi=False):
            await ghi(
                customer_ref,
                channel,
                f"Loại da: {tu}",
                nguon="khach_noi",
                conversation_id=conversation_id,
                contact_id=contact_id,
            )
            break          # một loại da là đủ, khớp cái cụ thể nhất

    for khoa, ghi_chu in _LUU_Y_LAU_DAI:
        if khoa in low and _khach_khang_dinh(low, khoa):
            await ghi(
                customer_ref,
                channel,
                ghi_chu,
                nguon="khach_noi",
                conversation_id=conversation_id,
                contact_id=contact_id,
            )


async def lam_ngu_canh(
    customer_ref: str,
    channel: str,
    *,
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
) -> str:
    """
    Biến hồ sơ thành vài dòng chữ nhét vào ngữ cảnh biến động cho AI Agent.

    Trả RỖNG khi chưa biết gì hoặc khi khách đã rút lại sự đồng ý cá nhân hóa —
    thà không có phần này còn hơn có một khối trống, vì khối trống vẫn tốn token
    và vẫn khiến model cố diễn giải.
    Tuyệt đối KHÔNG nạp bảng ghi chú nội bộ của nhân viên vào đây.
    """
    # Không có định danh Customer 360 thì hỏi `lay` theo lời gọi cũ — cùng lý
    # do với `ghi`: đường cũ không được đổi hình dạng.
    if conversation_id is None and contact_id is None:
        ho_so = await lay(customer_ref, channel)
    else:
        ho_so = await lay(
            customer_ref,
            channel,
            conversation_id=conversation_id,
            contact_id=contact_id,
        )
    if not ho_so:
        return ""

    # `_xep` lại lúc đọc: hồ sơ ghi trước bản vá còn nằm theo thứ tự cũ.
    mau = _xep(list(ho_so.get("ghi_nho") or []))[:SO_GHI_NHO_TOI_DA]
    if not mau:
        return ""

    dong = [f"- {m['noi_dung']}" for m in mau]
    lan_dau = ho_so.get("lan_dau")
    quen = ""
    if lan_dau:
        ngay = (datetime.now(timezone.utc) - lan_dau).days
        if ngay >= 1:
            quen = f" (khách quen, lần đầu nhắn cách đây {ngay} ngày)"

    return (
        f"# Điều đã biết về khách này{quen}\n"
        + "\n".join(dong)
        + "\n\nDùng những điều này để KHỎI HỎI LẠI. Nhưng nếu khách nói khác "
          "đi thì tin lời khách lúc này, đừng cãi lại bằng ghi chú cũ."
    )


# =====================================================================
#  Quản trị Trí nhớ AI trên Customer 360 (`KH-26`) & Đồng bộ Merge/Unmerge
# =====================================================================


async def liet_ke_ghi_nho_cua_contact(
    conn: Any,
    *,
    contact_id: UUID,
    points: Sequence[Mapping[str, Any]] = (),
    conversations: Sequence[Mapping[str, Any]] = (),
    can_view_pii: bool = False,
) -> list[dict[str, Any]]:
    """Đọc danh sách mẩu AI Memory đã hợp nhất theo `contact_id` phục vụ Customer 360 (`KH-26`).

    - Hỗ trợ cả dòng đã gắn `ho_so_khach.contact_id = contact_id` lẫn dòng cũ khớp đơn trị với
      danh tính/hội thoại trong phạm vi xem hiện tại.
    - Fail-closed PII: nếu `not can_view_pii` và nội dung mẩu ghi nhớ có dấu hiệu chứa PII văn bản,
      che nội dung và đánh dấu `pii_redacted = True`.
    """
    rows_by_id: dict[str, dict[str, Any]] = {}
    for r in await _tai_cac_dong_ho_so_cua_contact(conn, contact_id):
        rows_by_id[str(r["id"])] = r

    if not rows_by_id:
        return []

    mau_gop, _, _, _ = _tong_hop_mau_tu_cac_dong(list(rows_by_id.values()))
    items: list[dict[str, Any]] = []
    for m in mau_gop:
        ch_goc = str(m.get("origin_channel") or m.get("_row_channel") or "")
        nt_mem = (
            "c360"
            if ch_goc == "c360"
            else xac_dinh_nen_tang(
                ch_goc,
                *(
                    [pt.get("nen_tang") for pt in points if pt.get("external_user_id") and pt.get("channel") == ch_goc]
                    + [cv.get("nen_tang") for cv in conversations if cv.get("customer_ref") and cv.get("channel") == ch_goc]
                ),
            )
        )
        nd_goc = str(m["noi_dung"])
        can_che = (not can_view_pii) and nen_khach_hang.co_kha_nang_chua_pii_van_ban(nd_goc)
        items.append(
            {
                "id": str(m["id"]),
                "noi_dung": "[Nội dung ghi nhớ ẩn do thiếu quyền xem dữ liệu định danh (PII)]" if can_che else nd_goc,
                "pii_redacted": can_che,
                "nguon": str(m.get("nguon") or "agent_ghi"),
                "nhan_vien_xac_nhan": bool(m.get("nhan_vien_xac_nhan")),
                "luc": m.get("luc"),
                "so_lan": int(m.get("so_lan") or 1),
                "channel": ch_goc,
                "nen_tang_chuan": nt_mem,
                "origin_contact_id": m.get("origin_contact_id"),
                "updated_by": m.get("updated_by"),
            }
        )
    return items


async def cap_nhat_mau_ghi_nho_khach(
    conn: Any,
    *,
    contact_id: UUID,
    memory_id: str,
    noi_dung_moi: str,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    """Nhân viên chỉnh sửa và xác nhận một mẩu AI Memory (`KH-26`).

    - Đặt `nguon = 'nhan_vien'`, `nhan_vien_xac_nhan = True` để thắng mọi trích xuất tự động mâu thuẫn.
    - Ghi tombstone cho nội dung cũ (nếu đổi nội dung) để hội thoại cũ không tự trích xuất lại mẩu sai.
    """
    mem_id = (memory_id or "").strip()
    nd_moi = (noi_dung_moi or "").strip()
    if not mem_id:
        raise nen_khach_hang.LoiNghiepVuKhachHang(422, "INVALID_MEMORY_ID", "Thiếu mã định danh mẩu ghi nhớ AI.")
    if not nd_moi or len(nd_moi) > 500:
        raise nen_khach_hang.LoiNghiepVuKhachHang(
            422,
            "INVALID_MEMORY_CONTENT",
            "Nội dung ghi nhớ AI phải từ 1 đến 500 ký tự.",
        )
    if not can_view_pii and nen_khach_hang.co_kha_nang_chua_pii_van_ban(nd_moi):
        raise nen_khach_hang.LoiNghiepVuKhachHang(
            403,
            "PII_IN_AI_MEMORY_FORBIDDEN",
            "Không được lưu dữ liệu định danh (PII) vào trí nhớ AI khi chưa có quyền PII trên kênh.",
        )

    async with conn.transaction():
        c_row = await conn.fetchrow(
            "SELECT id, status FROM contacts WHERE id = $1 FOR UPDATE",
            contact_id,
        )
        if c_row is None or c_row["status"] == "deleted":
            raise nen_khach_hang.LoiNghiepVuKhachHang(404, "CONTACT_NOT_FOUND", "Không tìm thấy khách hàng.")
        if c_row["status"] != "active":
            raise nen_khach_hang.LoiNghiepVuKhachHang(
                409,
                "CONTACT_NOT_ACTIVE",
                "Hồ sơ khách hàng đã được gộp hoặc không ở trạng thái hoạt động.",
            )

        rows = await _tai_cac_dong_ho_so_cua_contact(conn, contact_id, for_update=True)
        now_iso = datetime.now(timezone.utc).isoformat()
        khoa_moi = _chuan_khoa_noi_dung(nd_moi)
        tim_thay: dict[str, Any] | None = None
        khoa_cu_can_chan: str | None = None

        for r in rows:
            row_id = str(r["id"])
            ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
            ds_xoa = _giai_ma_danh_sach_json(r.get("ghi_nho_da_xoa"))
            co_sua_dong = False

            # Gỡ tombstone cũ nếu nhân viên chủ động xác nhận lại đúng nội dung này
            ds_xoa_loc = [
                ts
                for ts in ds_xoa
                if _chuan_khoa_noi_dung(str(ts.get("noi_dung_chuan") or ts.get("noi_dung") or "")) != khoa_moi
            ]
            if len(ds_xoa_loc) != len(ds_xoa):
                ds_xoa = ds_xoa_loc
                co_sua_dong = True

            for idx, m in enumerate(ds_mau):
                nd_cu = str(m.get("noi_dung") or "").strip()
                cur_id = str(m.get("id") or _tao_id_mau(f"{row_id}:{idx}", nd_cu))
                if cur_id == mem_id:
                    if not can_view_pii and nen_khach_hang.co_kha_nang_chua_pii_van_ban(nd_cu):
                        raise nen_khach_hang.LoiNghiepVuKhachHang(
                            403,
                            "PII_IN_AI_MEMORY_FORBIDDEN",
                            "Mẩu ghi nhớ này chứa dữ liệu định danh (PII); cần quyền PII trên kênh để chỉnh sửa.",
                        )
                    khoa_cu = _chuan_khoa_noi_dung(nd_cu)
                    if khoa_cu and khoa_cu != khoa_moi:
                        khoa_cu_can_chan = khoa_cu
                        ds_xoa.append(
                            {
                                "noi_dung_chuan": khoa_cu,
                                "deleted_at": now_iso,
                                "deleted_by": actor_username,
                                "reason": "replaced_by_staff_edit",
                                "origin_contact_id": str(m.get("origin_contact_id") or contact_id),
                            }
                        )
                    m["id"] = cur_id
                    m["noi_dung"] = nd_moi
                    m["nguon"] = "nhan_vien"
                    m["nhan_vien_xac_nhan"] = True
                    m["luc"] = now_iso
                    m["updated_by"] = actor_username
                    if not m.get("origin_contact_id"):
                        m["origin_contact_id"] = str(contact_id)
                    if not m.get("origin_channel"):
                        m["origin_channel"] = str(r.get("channel") or "c360")
                    co_sua_dong = True
                    tim_thay = dict(m)

            if co_sua_dong:
                await conn.execute(
                    "UPDATE ho_so_khach SET ghi_nho = $2, ghi_nho_da_xoa = $3, contact_id = COALESCE(contact_id, $4), lan_cuoi = now() WHERE id = $1",
                    r["id"],
                    ds_mau,
                    ds_xoa,
                    contact_id,
                )

        if tim_thay is None:
            raise nen_khach_hang.LoiNghiepVuKhachHang(
                404,
                "AI_MEMORY_ITEM_NOT_FOUND",
                "Không tìm thấy mẩu ghi nhớ AI trên hồ sơ khách hàng này.",
            )

        # Nếu mẩu cũ trùng ở một dòng kênh khác của cùng khách, dọn đồng bộ để không trồi lại bản cũ
        if khoa_cu_can_chan:
            for r in rows:
                ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
                ds_moi = [
                    m
                    for m in ds_mau
                    if _chuan_khoa_noi_dung(str(m.get("noi_dung") or "")) != khoa_cu_can_chan
                    or str(m.get("id") or "") == mem_id
                ]
                if len(ds_moi) != len(ds_mau):
                    await conn.execute(
                        "UPDATE ho_so_khach SET ghi_nho = $2, lan_cuoi = now() WHERE id = $1",
                        r["id"],
                        ds_moi,
                    )

        await db.log_event(
            "contact.ai_memory_updated",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            memory_id=mem_id,
            actor_id=str(actor_id),
            nhan_vien_xac_nhan=True,
        )

    return {
        "id": str(tim_thay["id"]),
        "contact_id": str(contact_id),
        "noi_dung": str(tim_thay["noi_dung"]),
        "nguon": "nhan_vien",
        "nhan_vien_xac_nhan": True,
        "luc": tim_thay["luc"],
        "so_lan": int(tim_thay.get("so_lan") or 1),
        "channel": str(tim_thay.get("origin_channel") or ""),
        "updated_by": actor_username,
    }


async def xoa_mau_ghi_nho_khach(
    conn: Any,
    *,
    contact_id: UUID,
    memory_id: str,
    actor_id: UUID,
    actor_username: str,
    can_view_pii: bool,
) -> dict[str, Any]:
    """Nhân viên xóa một mẩu AI Memory và ghi tombstone chống tự khôi phục từ lịch sử chat cũ (`KH-26`)."""
    mem_id = (memory_id or "").strip()
    if not mem_id:
        raise nen_khach_hang.LoiNghiepVuKhachHang(422, "INVALID_MEMORY_ID", "Thiếu mã định danh mẩu ghi nhớ AI.")

    async with conn.transaction():
        c_row = await conn.fetchrow(
            "SELECT id, status FROM contacts WHERE id = $1 FOR UPDATE",
            contact_id,
        )
        if c_row is None or c_row["status"] == "deleted":
            raise nen_khach_hang.LoiNghiepVuKhachHang(404, "CONTACT_NOT_FOUND", "Không tìm thấy khách hàng.")
        if c_row["status"] != "active":
            raise nen_khach_hang.LoiNghiepVuKhachHang(
                409,
                "CONTACT_NOT_ACTIVE",
                "Hồ sơ khách hàng đã được gộp hoặc không ở trạng thái hoạt động.",
            )

        rows = await _tai_cac_dong_ho_so_cua_contact(conn, contact_id, for_update=True)
        now_iso = datetime.now(timezone.utc).isoformat()
        khoa_bi_xoa: str | None = None
        origin_cid_xoa: str = str(contact_id)
        origin_point_xoa: str | None = None

        for r in rows:
            row_id = str(r["id"])
            ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
            for idx, m in enumerate(ds_mau):
                nd_cu = str(m.get("noi_dung") or "").strip()
                cur_id = str(m.get("id") or _tao_id_mau(f"{row_id}:{idx}", nd_cu))
                if cur_id == mem_id:
                    if not can_view_pii and nen_khach_hang.co_kha_nang_chua_pii_van_ban(nd_cu):
                        raise nen_khach_hang.LoiNghiepVuKhachHang(
                            403,
                            "PII_IN_AI_MEMORY_FORBIDDEN",
                            "Mẩu ghi nhớ này chứa dữ liệu định danh (PII); cần quyền PII trên kênh để xóa.",
                        )
                    khoa_bi_xoa = _chuan_khoa_noi_dung(nd_cu)
                    origin_cid_xoa = str(m.get("origin_contact_id") or contact_id)
                    origin_point_xoa = str(m["origin_point_id"]) if m.get("origin_point_id") else None
                    break
            if khoa_bi_xoa is not None:
                break

        if khoa_bi_xoa is None:
            raise nen_khach_hang.LoiNghiepVuKhachHang(
                404,
                "AI_MEMORY_ITEM_NOT_FOUND",
                "Không tìm thấy mẩu ghi nhớ AI cần xóa trên hồ sơ khách hàng này.",
            )

        tombstone_entry: dict[str, Any] = {
            "noi_dung_chuan": khoa_bi_xoa,
            "deleted_at": now_iso,
            "deleted_by": actor_username,
            "origin_contact_id": origin_cid_xoa,
        }
        if origin_point_xoa:
            tombstone_entry["origin_point_id"] = origin_point_xoa

        da_ghi_tombstone = False
        for r in rows:
            row_id = str(r["id"])
            ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
            ds_xoa = _giai_ma_danh_sach_json(r.get("ghi_nho_da_xoa"))
            ds_con: list[dict[str, Any]] = []
            co_xoa = False
            for idx, m in enumerate(ds_mau):
                nd_cu = str(m.get("noi_dung") or "").strip()
                cur_id = str(m.get("id") or _tao_id_mau(f"{row_id}:{idx}", nd_cu))
                if cur_id == mem_id or _chuan_khoa_noi_dung(nd_cu) == khoa_bi_xoa:
                    co_xoa = True
                else:
                    ds_con.append(m)
            if co_xoa:
                ds_xoa.append(dict(tombstone_entry))
                da_ghi_tombstone = True
                await conn.execute(
                    "UPDATE ho_so_khach SET ghi_nho = $2, ghi_nho_da_xoa = $3, contact_id = COALESCE(contact_id, $4), lan_cuoi = now() WHERE id = $1",
                    r["id"],
                    ds_con,
                    ds_xoa,
                    contact_id,
                )

        if not da_ghi_tombstone and rows:
            ds_xoa_0 = _giai_ma_danh_sach_json(rows[0].get("ghi_nho_da_xoa"))
            ds_xoa_0.append(dict(tombstone_entry))
            await conn.execute(
                "UPDATE ho_so_khach SET ghi_nho_da_xoa = $2, contact_id = COALESCE(contact_id, $3), lan_cuoi = now() WHERE id = $1",
                rows[0]["id"],
                ds_xoa_0,
                contact_id,
            )

        await db.log_event(
            "contact.ai_memory_deleted",
            actor=actor_username,
            ref_id=contact_id,
            conn=conn,
            memory_id=mem_id,
            actor_id=str(actor_id),
        )

    return {"deleted": True, "memory_id": mem_id, "contact_id": str(contact_id)}


async def gop_ghi_nho_khach_trong_tx(
    conn: Any,
    *,
    merge_id: UUID,
    source_id: UUID,
    target_id: UUID,
) -> dict[str, Any]:
    """Đồng bộ `ho_so_khach` khi gộp `source_id -> target_id` trong cùng giao dịch PG (`KH-12`, `KH-26`).

    Bảo toàn provenance (`origin_contact_id`, `from_contact_id`, `source_merge_id`) trên cả dòng `ho_so_khach`
    lẫn từng phần tử `ghi_nho` / `ghi_nho_da_xoa`, không lưu bản sao PII vào `contact_merges.snapshot`.
    """
    rows_src = await _tai_cac_dong_ho_so_cua_contact(
        conn, source_id, for_update=True, include_unambiguous_legacy=True
    )

    moved_rows_meta: list[dict[str, Any]] = []
    src_str = str(source_id)
    merge_str = str(merge_id)

    for r in rows_src:
        row_id_str = str(r["id"])
        prev_cid_str = str(r["contact_id"]) if r.get("contact_id") else None
        ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
        ds_xoa = _giai_ma_danh_sach_json(r.get("ghi_nho_da_xoa"))

        for idx, m in enumerate(ds_mau):
            nd = str(m.get("noi_dung") or "").strip()
            if not m.get("id"):
                m["id"] = _tao_id_mau(f"{row_id_str}:{idx}", nd)
            if not m.get("origin_contact_id"):
                m["origin_contact_id"] = src_str
            if not m.get("origin_channel"):
                m["origin_channel"] = str(r.get("channel") or "")
            m["prev_from_contact_id"] = m.get("from_contact_id")
            m["prev_source_merge_id"] = m.get("source_merge_id")
            m["from_contact_id"] = src_str
            m["source_merge_id"] = merge_str

        for ts in ds_xoa:
            if not ts.get("origin_contact_id"):
                ts["origin_contact_id"] = src_str
            ts["prev_from_contact_id"] = ts.get("from_contact_id")
            ts["prev_source_merge_id"] = ts.get("source_merge_id")
            ts["from_contact_id"] = src_str
            ts["source_merge_id"] = merge_str

        await conn.execute(
            """
            UPDATE ho_so_khach
            SET contact_id = $2,
                ghi_nho = $3,
                ghi_nho_da_xoa = $4
            WHERE id = $1
            """,
            r["id"],
            target_id,
            ds_mau,
            ds_xoa,
        )
        moved_rows_meta.append(
            {
                "ho_so_id": row_id_str,
                "prev_contact_id": prev_cid_str,
            }
        )

    return {
        "merge_id": merge_str,
        "from_contact_id": src_str,
        "to_contact_id": str(target_id),
        "moved_rows": moved_rows_meta,
    }


async def hoan_tac_gop_ghi_nho_khach_trong_tx(
    conn: Any,
    *,
    merge_id: UUID,
    source_id: UUID,
    target_id: UUID,
    source_point_ids: Sequence[UUID],
    ai_memory_step: Mapping[str, Any] | None,
) -> None:
    """Tách lại `ho_so_khach` khi Unmerge `source_id <- target_id` theo LIFO (`KH-13`, `KH-26`).

    - Khôi phục toàn bộ dòng `ho_so_khach` vốn thuộc `source_id` hoặc gắn với `contact_points` của `source_id`
      (bao gồm cả mẩu ghi nhớ phát sinh từ kênh của `source_id` trong thời gian gộp nhầm) về lại `source_id`.
    - Ngay sau khi hoàn tác, AI trên kênh của `target_id` ngừng thấy toàn bộ trí nhớ của `source_id`.
    """
    merge_str = str(merge_id)
    src_str = str(source_id)
    dst_str = str(target_id)
    moved_ids = {
        UUID(str(item["ho_so_id"]))
        for item in ((ai_memory_step or {}).get("moved_rows") or ())
        if isinstance(item, Mapping) and item.get("ho_so_id")
    }
    point_id_strs = {str(pid) for pid in source_point_ids}

    # Tập `(customer_ref, channel)` thuộc các `contact_points` đang trả về `source_id`
    src_point_pairs: set[tuple[str, str]] = set()
    if source_point_ids:
        pt_rows = await conn.fetch(
            """
            SELECT cp.external_user_id, lower(btrim(COALESCE(ca.channel, ''))) AS ch
            FROM contact_points cp
            JOIN channel_accounts ca ON ca.id = cp.channel_account_id
            WHERE cp.id = ANY($1::uuid[])
            """,
            list(source_point_ids),
        )
        for pr in pt_rows:
            if pr.get("external_user_id") and pr.get("ch"):
                src_point_pairs.add((str(pr["external_user_id"]), str(pr["ch"])))

    rows_target = await _tai_cac_dong_ho_so_cua_contact(
        conn, target_id, for_update=True, include_unambiguous_legacy=False
    )
    for r in rows_target:
        rid = UUID(str(r["id"]))
        pair = (str(r.get("customer_ref") or ""), str(r.get("channel") or "").strip().lower())
        ds_mau = _giai_ma_danh_sach_json(r.get("ghi_nho"))
        ds_xoa = _giai_ma_danh_sach_json(r.get("ghi_nho_da_xoa"))

        thuoc_ve_source = (rid in moved_ids) or (pair in src_point_pairs)
        if thuoc_ve_source:
            for m in ds_mau:
                if str(m.get("source_merge_id") or "") == merge_str:
                    m["from_contact_id"] = m.pop("prev_from_contact_id", None)
                    m["source_merge_id"] = m.pop("prev_source_merge_id", None)
                    if m["from_contact_id"] is None:
                        m.pop("from_contact_id", None)
                    if m["source_merge_id"] is None:
                        m.pop("source_merge_id", None)
                # Mẩu phát sinh trên kênh của `source` trong thời gian gộp nhầm mang `origin_contact_id = target_id` -> trả về `source_id`
                if str(m.get("origin_contact_id") or "") == dst_str and (
                    pair in src_point_pairs or str(m.get("origin_point_id") or "") in point_id_strs
                ):
                    m["origin_contact_id"] = src_str

            for ts in ds_xoa:
                if str(ts.get("source_merge_id") or "") == merge_str:
                    ts["from_contact_id"] = ts.pop("prev_from_contact_id", None)
                    ts["source_merge_id"] = ts.pop("prev_source_merge_id", None)
                    if ts["from_contact_id"] is None:
                        ts.pop("from_contact_id", None)
                    if ts["source_merge_id"] is None:
                        ts.pop("source_merge_id", None)
                if str(ts.get("origin_contact_id") or "") == dst_str:
                    ts["origin_contact_id"] = src_str

            await conn.execute(
                """
                UPDATE ho_so_khach
                SET contact_id = $2,
                    ghi_nho = $3,
                    ghi_nho_da_xoa = $4
                WHERE id = $1
                """,
                rid,
                source_id,
                ds_mau,
                ds_xoa,
            )
        else:
            # Dòng của `target_id`: gỡ bất kỳ mẩu/tombstone nào mang dấu vết `source_merge_id == merge_id` hoặc `origin_point_id` của `source`
            mau_giu: list[dict[str, Any]] = []
            mau_tra: list[dict[str, Any]] = []
            for m in ds_mau:
                if (
                    str(m.get("source_merge_id") or "") == merge_str
                    or str(m.get("origin_point_id") or "") in point_id_strs
                    or (str(m.get("from_contact_id") or "") == src_str and str(m.get("origin_contact_id") or "") == src_str)
                ):
                    m_copy = dict(m)
                    m_copy.pop("from_contact_id", None)
                    m_copy.pop("source_merge_id", None)
                    m_copy.pop("prev_from_contact_id", None)
                    m_copy.pop("prev_source_merge_id", None)
                    if str(m_copy.get("origin_contact_id") or "") == dst_str and str(
                        m_copy.get("origin_point_id") or ""
                    ) in point_id_strs:
                        m_copy["origin_contact_id"] = src_str
                    mau_tra.append(m_copy)
                else:
                    mau_giu.append(m)

            xoa_giu = [
                ts
                for ts in ds_xoa
                if str(ts.get("source_merge_id") or "") != merge_str
                and str(ts.get("origin_point_id") or "") not in point_id_strs
            ]
            if len(mau_giu) != len(ds_mau) or len(xoa_giu) != len(ds_xoa):
                await conn.execute(
                    "UPDATE ho_so_khach SET ghi_nho = $2, ghi_nho_da_xoa = $3 WHERE id = $1",
                    rid,
                    mau_giu,
                    xoa_giu,
                )
            if mau_tra:
                hs_src_c360 = await _bao_dam(
                    f"c360:{src_str}",
                    "c360",
                    contact_id=source_id,
                    csdl=conn,
                )
                mau_src_cur = _giai_ma_danh_sach_json(hs_src_c360.get("ghi_nho"))
                da_co_khoa = {_chuan_khoa_noi_dung(str(x.get("noi_dung") or "")) for x in mau_src_cur}
                for m_t in mau_tra:
                    k_t = _chuan_khoa_noi_dung(str(m_t.get("noi_dung") or ""))
                    if k_t and k_t not in da_co_khoa:
                        mau_src_cur.append(m_t)
                        da_co_khoa.add(k_t)
                await conn.execute(
                    "UPDATE ho_so_khach SET ghi_nho = $2, contact_id = $3, lan_cuoi = now() WHERE id = $1",
                    hs_src_c360["id"],
                    mau_src_cur,
                    source_id,
                )


def chuan_hoa_cap_danh_tinh(
    cap_danh_tinh: list[tuple[str, str]] | set[tuple[str, str]] | None,
) -> list[tuple[str, str]]:
    """Lọc các cặp (customer_ref, channel) hợp lệ để tra/xoá `ho_so_khach`."""
    if not cap_danh_tinh:
        return []
    ket_qua: set[tuple[str, str]] = set()
    for ref_tho, kenh_tho in cap_danh_tinh:
        ref = str(ref_tho or "").strip()
        kenh = str(kenh_tho or "").strip()
        if (
            not ref
            or not kenh
            or kenh.lower() == "phong_thu"
            or ref.startswith("an-danh:")
            or la_ref_nhom(ref)
        ):
            continue
        ket_qua.add((ref, kenh))
    return sorted(ket_qua)


async def xoa(
    customer_ref: str = "",
    channel: str = "",
    *,
    sdt: str = "",
    cap_danh_tinh: list[tuple[str, str]] | None = None,
    contact_ids: Sequence[UUID | str] | None = None,
    csdl: Any = None,
) -> int:
    """Xoá hồ sơ ghi nhớ AI trên mọi kênh, `contact_id` đã gộp và đuôi 9 chữ số `sdt` (`PDPL`).

    `ho_so_khach` lúc vận hành định danh theo `contact_id` và `(customer_ref, channel)`, còn cột
    `sdt` thường để rỗng (`NULL`). Vì vậy hàm xoá đồng thời theo `contact_id = ANY(...)`, danh sách
    cặp `(customer_ref, channel)` trên mọi kênh/hồ sơ đã gộp và đuôi 9 chữ số của `sdt` trong cùng giao dịch.
    """
    muc_tieu = csdl if csdl is not None else db
    cap_hop_le = chuan_hoa_cap_danh_tinh(cap_danh_tinh)
    cids_hop_le = [u for u in (_ep_uuid_an_toan(x) for x in (contact_ids or ())) if u is not None]
    so = re.sub(r"\D", "", sdt or "")
    co_sdt = len(so) >= 9

    if cids_hop_le and _co_pool_that(muc_tieu):
        clauses: list[str] = ["contact_id = ANY($1::uuid[])"]
        args: list[Any] = [cids_hop_le]
        idx = 2
        if co_sdt:
            clauses.append(f"regexp_replace(coalesce(sdt,''), '\\D', '', 'g') LIKE ${idx}")
            args.append(f"%{so[-9:]}")
            idx += 1
        if cap_hop_le:
            refs = [r for r, _ in cap_hop_le]
            kenhs = [k for _, k in cap_hop_le]
            clauses.append(
                f"(customer_ref, channel) IN (SELECT * FROM unnest(${idx}::text[], ${idx + 1}::text[]))"
            )
            args.extend([refs, kenhs])
        r = await muc_tieu.execute(
            f"DELETE FROM ho_so_khach WHERE {' OR '.join(clauses)}",
            *args,
        )
    elif cap_hop_le and co_sdt:
        refs = [r for r, _ in cap_hop_le]
        kenhs = [k for _, k in cap_hop_le]
        r = await muc_tieu.execute(
            "DELETE FROM ho_so_khach "
            "WHERE regexp_replace(coalesce(sdt,''), '\\D', '', 'g') LIKE $1 "
            "   OR (customer_ref, channel) IN ("
            "       SELECT * FROM unnest($2::text[], $3::text[])"
            "   )",
            f"%{so[-9:]}",
            refs,
            kenhs,
        )
    elif cap_hop_le:
        refs = [r for r, _ in cap_hop_le]
        kenhs = [k for _, k in cap_hop_le]
        r = await muc_tieu.execute(
            "DELETE FROM ho_so_khach "
            "WHERE (customer_ref, channel) IN ("
            "    SELECT * FROM unnest($1::text[], $2::text[])"
            ")",
            refs,
            kenhs,
        )
    elif co_sdt:
        r = await muc_tieu.execute(
            "DELETE FROM ho_so_khach "
            "WHERE regexp_replace(coalesce(sdt,''), '\\D', '', 'g') LIKE $1",
            f"%{so[-9:]}",
        )
    elif customer_ref:
        r = await muc_tieu.execute(
            "DELETE FROM ho_so_khach WHERE customer_ref = $1 AND channel = $2",
            customer_ref,
            channel,
        )
    else:
        return 0
    phan = r.split()
    return int(phan[-1]) if phan and phan[-1].isdigit() else 0

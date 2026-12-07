"""
Bảo vệ dữ liệu cá nhân — Luật 91/2025/QH15 và Nghị định 356/2025/NĐ-CP.

VÌ SAO PHẦN NÀY TỒN TẠI
-----------------------
Hệ thống đang lưu họ tên, số điện thoại, địa chỉ giao hàng và toàn bộ nội
dung hội thoại của khách hàng thật. Luật Bảo vệ dữ liệu cá nhân số
91/2025/QH15 — hiệu lực 01/01/2026, thay Nghị định 13/2023/NĐ-CP — cùng
Nghị định 356/2025/NĐ-CP hướng dẫn thi hành đặt ra các nghĩa vụ sau:

  Luật Điều 4 khoản 1  Chủ thể có quyền XEM, SỬA, YÊU CẦU XOÁ dữ liệu.
  Luật Điều 14         Xoá khi chủ thể yêu cầu, khi hết mục đích, hết hạn.
  Luật Điều 3 khoản 3  Chỉ lưu trong thời hạn phù hợp mục đích xử lý.
  NĐ 356 Điều 5        THỜI HẠN đáp ứng — xem agent/core/yeu_cau_chu_the.py.

Không có ba thứ này thì câu hỏi "nếu doanh nghiệp thật dùng cái này thì có
hợp pháp không" chưa có câu trả lời.

XOÁ HAY ẨN DANH — HAI CÁCH KHÁC NHAU CHO HAI LOẠI DỮ LIỆU
---------------------------------------------------------
Không phải cứ yêu cầu xoá là xoá sạch mọi thứ. Đơn hàng là chứng từ kế
toán: Luật Kế toán 2015 Điều 41 buộc lưu tối thiểu 10 năm. Xoá thẳng bản
ghi đơn là vi phạm một luật khác.

Nên:
  Hội thoại và tin nhắn  ->  XOÁ HẲN. Nội dung chat chứa số điện thoại,
                             địa chỉ, đôi khi cả tình trạng sức khoẻ da —
                             không có nghĩa vụ lưu giữ nào cả.
  Đơn hàng               ->  ẨN DANH. Giữ mã đơn, số tiền, ngày, sản phẩm
                             cho sổ sách; thay tên, số điện thoại và địa
                             chỉ bằng dấu hiệu đã ẩn danh.

Cách này thoả cả hai luật cùng lúc, và là cách các hệ thống quốc tế xử lý
xung đột giữa "quyền được xoá" và "nghĩa vụ lưu chứng từ".

MỌI LẦN XOÁ ĐỀU ĐƯỢC GHI LẠI
----------------------------
Ghi vào bảng `events`, không ghi lại dữ liệu đã xoá — chỉ ghi số điện thoại
đã băm, thời điểm, và đếm số bản ghi bị tác động. Ghi để CHỨNG MINH đã thực
hiện, không phải để giữ lại thứ vừa hứa xoá.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import inspect
import json
import re
from typing import Any
from uuid import UUID

from .. import db
from ..channels.base import TIEN_TO_NHOM
from . import ho_so_khach
from .lien_he_nhom import sql_khong_phai_nhom
from ..omnichannel import media_don
from ..config import settings

AN_DANH = "[đã ẩn danh theo yêu cầu]"


class ChuaDuyet(PermissionError):
    """
    Chưa có phiếu duyệt còn hiệu lực cho số này, nên không được xoá.

    Lớp riêng chứ không phải `ValueError`: route đã đổi `ValueError` thành
    422 "dữ liệu nhập sai", mà đây không phải chuyện nhập sai — người vận
    hành gõ đúng hết, chỉ là chưa có người thứ hai duyệt. Gộp hai thứ vào
    một mã lỗi là đẩy họ đi sửa ô nhập trong khi thứ cần làm nằm ở màn khác.
    """


def chuan_hoa_sdt(sdt: str) -> str:
    """
    Bỏ mọi thứ không phải chữ số, và quy +84 về 0.

    Khách nhắn "0967 627 336", "+84967627336", "84.967.627.336" đều là một
    người. Không chuẩn hoá thì yêu cầu xoá trượt và dữ liệu vẫn nằm đó.
    """
    so = re.sub(r"\D", "", sdt or "")
    if so.startswith("84") and len(so) > 9:
        so = "0" + so[2:]
    return so


def _dau_van_tay(sdt: str) -> str:
    """
    Băm số điện thoại để ghi nhật ký.

    Ghi số thật vào nhật ký thì việc xoá thành vô nghĩa — dữ liệu chỉ chuyển
    từ bảng này sang bảng khác. Băm cho phép chứng minh "đã xử lý yêu cầu
    của số này" mà không giữ lại chính số đó.
    """
    # HMAC có KHOÁ, không phải sha256 trần: Việt Nam chỉ có cỡ 10⁹ số điện
    # thoại, dò ngược sha256 trần mất vài giây — sổ yêu cầu và nhật ký xoá
    # vẫn đọc ra được số của người vừa xin xoá (rà soát 28.10.2026).
    import hmac

    return hmac.new(_khoa_van_tay(), sdt.encode(), hashlib.sha256).hexdigest()[:16]


def _khoa_van_tay() -> bytes:
    """
    Khoá dẫn từ khoá chủ của kho bí mật — bản có version NHỎ NHẤT, để xoay
    khoá (thêm version mới) không đổi dấu băm. Chưa cấu hình kho bí mật
    (máy dựng thử) thì lui về một hằng: vẫn chạy, nhưng chỉ ở đó.
    """
    from agent.config import settings
    from agent.security.credential_vault import InvalidMasterKeyConfiguration, parse_master_keys

    try:
        khoa = parse_master_keys(settings.credential_master_keys)
    except InvalidMasterKeyConfiguration:
        return b"dau-van-tay-chua-cau-hinh-kho-bi-mat"
    return hashlib.sha256(b"dau-van-tay-v1|" + khoa[min(khoa)]).digest()


# ---------------------------------------------------------------
#  Quyền được xem (Luật 91/2025 Điều 4 khoản 1)
# ---------------------------------------------------------------

# Lọc theo kênh cho `tra_cuu(..., chi_kenh_cua=uid)`. `$K` là id người hỏi;
# NULL = không lọc (luồng xoá, quản trị, người có quyền xem-tất-cả).
_KENH_HOI_THOAI = ("($K::uuid IS NULL OR EXISTS (SELECT 1 FROM account_memberships am "
                   "WHERE am.account_id = c.account_id AND am.user_id = $K::uuid))")
_KENH_DON = ("($K::uuid IS NULL OR EXISTS (SELECT 1 FROM conversations cv "
             "JOIN account_memberships am ON am.account_id = cv.account_id "
             "WHERE cv.id = o.conversation_id AND am.user_id = $K::uuid))")
_KENH_HO_SO = ("($K::uuid IS NULL OR EXISTS (SELECT 1 FROM contact_points p "
               "JOIN account_memberships am ON am.account_id = p.channel_account_id "
               "WHERE (p.contact_id = c.id OR p.contact_id = c.merged_into) "
               "AND am.user_id = $K::uuid))")
_KHONG_PHAI_HOI_THOAI_NHOM = (
    f"(coalesce(c.thread_type, 0) <> 1 "
    f"AND coalesce(c.customer_ref, '') NOT LIKE '{TIEN_TO_NHOM}%' "
    f"AND coalesce(c.external_id, '') NOT LIKE '{TIEN_TO_NHOM}%')"
)


@asynccontextmanager
async def _giao_dich_csdl(csdl: Any):
    """Bọc toàn bộ thao tác xoá/ẩn danh Postgres trong một giao dịch nguyên tử.

    Trên Postgres thật (`agent.db`), mượn kết nối từ pool và mở `conn.transaction()`
    để lỗi ở bất kỳ bước nào cũng rollback sạch toàn bộ bảng đã chạm. Với đối
    tượng giả lập trong kiểm thử đơn vị (`DbGia` không có `.pool`), nhường thẳng
    đối tượng đó để giữ tương thích kiểm thử bốn mắt.
    """
    lay_pool = getattr(csdl, "pool", None)
    if callable(lay_pool):
        async with lay_pool().acquire() as conn:
            async with conn.transaction():
                yield conn
    else:
        yield csdl


async def _thu_thap_cap_danh_tinh(
    csdl: Any,
    *,
    conv_ids: list[Any],
    contact_ids: list[Any],
    chi_kenh_cua: UUID | None = None,
) -> list[tuple[str, str]]:
    """Thu thập mọi cặp `(customer_ref, channel)` của khách trên tất cả kênh & hồ sơ gộp.

    Phải chạy TRƯỚC khi xoá `conversations` và ẩn danh `contact_points`, vì sau
    hai bước đó `customer_ref` / `external_user_id` gốc không còn trong CSDL để
    lần sang `ho_so_khach`.
    """
    cap_tho: set[tuple[str, str]] = set()
    if conv_ids:
        dong_ht = await csdl.fetch(
            "SELECT DISTINCT c.customer_ref, c.external_id, c.channel, "
            "       coalesce(ca.channel, '') AS account_channel "
            "FROM conversations c "
            "LEFT JOIN channel_accounts ca ON ca.id = c.account_id "
            "WHERE c.id = ANY($1::uuid[]) "
            f"  AND {_KHONG_PHAI_HOI_THOAI_NHOM} "
            f"  AND {_KENH_HOI_THOAI.replace('$K', '$2')}",
            conv_ids,
            chi_kenh_cua,
        )
        for r in dong_ht:
            ref = str(r.get("customer_ref") or r.get("external_id") or "").strip()
            for cot_kenh in ("channel", "account_channel"):
                kenh = str(r.get(cot_kenh) or "").strip()
                if ref and kenh:
                    cap_tho.add((ref, kenh))

    if contact_ids:
        dong_pt = await csdl.fetch(
            "SELECT DISTINCT p.external_user_id, "
            "       coalesce(ca.channel, '') AS account_channel, "
            "       coalesce(p.metadata->>'channel', '') AS meta_channel "
            "FROM contact_points p "
            "JOIN channel_accounts ca ON ca.id = p.channel_account_id "
            "WHERE p.contact_id = ANY($1::uuid[]) "
            "  AND ($2::uuid IS NULL OR EXISTS ("
            "      SELECT 1 FROM account_memberships am "
            "      WHERE am.account_id = p.channel_account_id AND am.user_id = $2::uuid"
            "  ))",
            contact_ids,
            chi_kenh_cua,
        )
        for r in dong_pt:
            ref = str(r.get("external_user_id") or "").strip()
            for cot_kenh in ("account_channel", "meta_channel"):
                kenh = str(r.get(cot_kenh) or "").strip()
                if ref and kenh:
                    cap_tho.add((ref, kenh))

    return ho_so_khach.chuan_hoa_cap_danh_tinh(cap_tho)


async def _dem_ho_so_ghi_nho(
    csdl: Any,
    *,
    sdt: str,
    cap_danh_tinh: list[tuple[str, str]],
    chi_kenh_cua: UUID | None = None,
) -> int:
    """Đếm số dòng `ho_so_khach` thuộc về khách (theo cặp danh tính đa kênh hoặc SĐT)."""
    so = chuan_hoa_sdt(sdt)
    if chi_kenh_cua is None:
        if cap_danh_tinh:
            refs = [r for r, _ in cap_danh_tinh]
            kenhs = [k for _, k in cap_danh_tinh]
            row = await csdl.fetchrow(
                "SELECT count(*) AS n FROM ho_so_khach "
                "WHERE regexp_replace(coalesce(sdt,''), '\\D', '', 'g') LIKE $1 "
                "   OR (customer_ref, channel) IN ("
                "       SELECT * FROM unnest($2::text[], $3::text[])"
                "   )",
                f"%{so[-9:]}",
                refs,
                kenhs,
            )
        else:
            row = await csdl.fetchrow(
                "SELECT count(*) AS n FROM ho_so_khach "
                "WHERE regexp_replace(coalesce(sdt,''), '\\D', '', 'g') LIKE $1",
                f"%{so[-9:]}",
            )
    else:
        if cap_danh_tinh:
            refs = [r for r, _ in cap_danh_tinh]
            kenhs = [k for _, k in cap_danh_tinh]
            row = await csdl.fetchrow(
                "SELECT count(*) AS n FROM ho_so_khach h "
                "WHERE (h.customer_ref, h.channel) IN ("
                "          SELECT * FROM unnest($2::text[], $3::text[])"
                "      ) "
                "   OR (regexp_replace(coalesce(h.sdt,''), '\\D', '', 'g') LIKE $1 "
                "       AND EXISTS ("
                "           SELECT 1 FROM channel_accounts ca "
                "           JOIN account_memberships am ON am.account_id = ca.id "
                "           WHERE ca.channel = h.channel AND am.user_id = $4::uuid"
                "       ))",
                f"%{so[-9:]}",
                refs,
                kenhs,
                chi_kenh_cua,
            )
        else:
            row = await csdl.fetchrow(
                "SELECT count(*) AS n FROM ho_so_khach h "
                "WHERE regexp_replace(coalesce(h.sdt,''), '\\D', '', 'g') LIKE $1 "
                "  AND EXISTS ("
                "      SELECT 1 FROM channel_accounts ca "
                "      JOIN account_memberships am ON am.account_id = ca.id "
                "      WHERE ca.channel = h.channel AND am.user_id = $2::uuid"
                "  )",
                f"%{so[-9:]}",
                chi_kenh_cua,
            )
    return int((row or {}).get("n") or 0)


async def tra_cuu(sdt: str, *, chi_kenh_cua: UUID | None = None) -> dict:
    """
    Hệ thống đang giữ những gì về số điện thoại này.

    `chi_kenh_cua`: chỉ trả dữ liệu thuộc kênh người này là thành viên. Trang
    PDPD mở cho quyền `khach.pii`, mà vai trò Nhân viên mặc định có quyền ấy
    — không lọc thì gõ một số điện thoại là đọc được tên, địa chỉ, hội thoại
    của khách ở MỌI kênh, lách bộ lọc kênh mà màn Khách hàng và Đơn hàng giữ.
    Luồng XOÁ (`xoa`) không bao giờ lọc: xoá thiếu một kênh là báo "đã xoá"
    mà dữ liệu còn đó.
    """
    so = chuan_hoa_sdt(sdt)
    if len(so) < 9:
        raise ValueError("Số điện thoại không hợp lệ")

    don = await db.fetch(
        "SELECT o.ma_don, o.khach_ten, o.khach_dia_chi, o.tong_tien, o.trang_thai, "
        "       o.created_at, o.conversation_id "
        "FROM orders o WHERE regexp_replace(o.khach_sdt, '\\D', '', 'g') LIKE $1 "
        f"  AND {_KENH_DON.replace('$K', '$2')} "
        "ORDER BY o.created_at DESC",
        f"%{so[-9:]}", chi_kenh_cua,
    )
    # Khách để lại số trong nội dung chat mà chưa lên đơn -> vẫn là dữ liệu
    # cá nhân đang lưu, phải tìm ra (loại trừ hội thoại nhóm để tin nhắn chứa
    # SĐT trong nhóm không làm xoá nhầm hội thoại/contact của cả nhóm).
    hoi_thoai = await db.fetch(
        "SELECT DISTINCT c.id, c.channel, c.customer_name, c.msg_count, c.updated_at, "
        "       c.contact_id "
        "FROM conversations c JOIN messages m ON m.conversation_id = c.id "
        "WHERE (regexp_replace(m.content, '\\D', '', 'g') LIKE $1 "
        "       OR c.id = ANY($2::uuid[])) "
        f"  AND {_KHONG_PHAI_HOI_THOAI_NHOM} "
        f"  AND {_KENH_HOI_THOAI.replace('$K', '$3')} "
        "ORDER BY c.updated_at DESC",
        f"%{so[-9:]}%",
        [d["conversation_id"] for d in don if d.get("conversation_id")],
        chi_kenh_cua,
    )

    # Hồ sơ CRM — NƠI LƯU THỨ TƯ, mở rộng đệ quy qua cả quan hệ gộp C360
    # (`contacts.merged_into` và `contact_merges` đang active theo cả hai chiều).
    # Nếu khách gộp hồ sơ Zalo (không có SĐT) với hồ sơ Facebook (có SĐT),
    # hồ sơ nguồn `merged` vẫn giữ tên/email/ghi chú/nhãn riêng; không lần theo
    # đồ thị gộp sẽ bỏ sót cả hồ sơ nguồn lẫn `ho_so_khach` của kênh kia.
    ho_so = await db.fetch(
        "WITH RECURSIVE cum_ho_so(id) AS ("
        "    SELECT c.id "
        "    FROM contacts c "
        "    WHERE c.status <> 'deleted' "
        f"     AND {sql_khong_phai_nhom('c')} "
        "      AND (right(regexp_replace(coalesce(c.phone, ''), '\\D', '', 'g'), 9) = $1 "
        "           OR c.id = ANY($2::uuid[])) "
        f"     AND {_KENH_HO_SO.replace('$K', '$3')} "
        "    UNION "
        "    SELECT c.id "
        "    FROM contacts c "
        "    JOIN cum_ho_so g ON ("
        "        c.merged_into = g.id "
        "        OR EXISTS (SELECT 1 FROM contacts cg WHERE cg.id = g.id AND cg.merged_into = c.id) "
        "        OR EXISTS ("
        "            SELECT 1 FROM contact_merges cm "
        "            WHERE cm.status = 'active' "
        "              AND ((cm.source_contact_id = g.id AND cm.target_contact_id = c.id) "
        "                   OR (cm.target_contact_id = g.id AND cm.source_contact_id = c.id))"
        "        )"
        "    ) "
        "    WHERE c.status <> 'deleted' "
        f"     AND {sql_khong_phai_nhom('c')} "
        f"     AND {_KENH_HO_SO.replace('$K', '$3')}"
        ") "
        "SELECT c.id, c.display_name, c.status, "
        "       c.phone IS NOT NULL AS co_sdt, c.email IS NOT NULL AS co_email, "
        "       (SELECT count(*) FROM contact_points p WHERE p.contact_id = c.id) AS danh_tinh, "
        "       (SELECT count(*) FROM contact_notes n WHERE n.contact_id = c.id) AS ghi_chu, "
        # Nhãn khách từ danh mục (0056) — đếm VÀ kể tên: "hệ thống đang giữ
        # gì về tôi" thì nhãn "khách khó tính" là câu trả lời, con số 1 thì
        # không. Nhãn hội thoại không ở đây: nó đi theo hội thoại, mà hội
        # thoại đã được liệt kê và bị xoá hẳn (bảng gắn CASCADE theo).
        "       (SELECT count(*) FROM khach_gan_nhan t WHERE t.contact_id = c.id) AS nhan, "
        "       ARRAY(SELECT n.ten FROM khach_gan_nhan t JOIN nhan n ON n.id = t.nhan_id "
        "             WHERE t.contact_id = c.id ORDER BY lower(n.ten)) AS nhan_ten, "
        "       (SELECT count(*) FROM contact_consents s WHERE s.contact_id = c.id) AS dong_y "
        "FROM contacts c "
        "WHERE c.id IN (SELECT id FROM cum_ho_so)",
        so[-9:],
        [h["contact_id"] for h in hoi_thoai if h.get("contact_id")],
        chi_kenh_cua,
    )

    # Vòng hai: hội thoại của chính những hồ sơ ấy (bao gồm cả kênh đã gộp).
    # Khách không phải lúc nào cũng gõ số của mình vào chat — vòng một tìm theo
    # nội dung tin nhắn nên bỏ sót đúng những hội thoại ấy.
    if ho_so:
        da_co = {h["id"] for h in hoi_thoai}
        them = await db.fetch(
            "SELECT DISTINCT c.id, c.channel, c.customer_name, c.msg_count, "
            "       c.updated_at, c.contact_id "
            "FROM conversations c WHERE c.contact_id = ANY($1::uuid[]) "
            f"  AND {_KHONG_PHAI_HOI_THOAI_NHOM} "
            f"  AND {_KENH_HOI_THOAI.replace('$K', '$2')}",
            [h["id"] for h in ho_so], chi_kenh_cua,
        )
        hoi_thoai.extend(h for h in them if h["id"] not in da_co)
        hoi_thoai.sort(key=lambda h: h["updated_at"], reverse=True)

    cap_danh_tinh = await _thu_thap_cap_danh_tinh(
        db,
        conv_ids=[h["id"] for h in hoi_thoai],
        contact_ids=[h["id"] for h in ho_so],
        chi_kenh_cua=chi_kenh_cua,
    )
    so_ho_so_ghi_nho = await _dem_ho_so_ghi_nho(
        db, sdt=so, cap_danh_tinh=cap_danh_tinh, chi_kenh_cua=chi_kenh_cua
    )

    # F-08: Đếm thêm dữ liệu còn tồn tại trong `contact_addresses` và `contact_erp_links`
    # (kể cả các hồ sơ đã chuyển `status = 'deleted'` nhưng đang chờ Phase 2 hoàn tất xóa/ẩn danh
    # theo định danh kỹ thuật lưu trên `data_retention_jobs.result`).
    so_dia_chi_luu = 0
    so_lien_ket_erp_luu = 0
    if callable(getattr(db, "pool", None)):
        cids_tra_cuu: set[UUID] = {UUID(str(h["id"])) for h in ho_so}
        phieu_treo = await db.fetch(
            "SELECT contact_id, result FROM data_retention_jobs "
            "WHERE kind = 'delete' AND sdt_van_tay = $1 AND status = 'running'",
            _van_tay_phieu(so),
        )
        for pt in phieu_treo:
            if pt.get("contact_id") is not None:
                cids_tra_cuu.add(UUID(str(pt["contact_id"])))
            res_obj = pt.get("result")
            if isinstance(res_obj, str):
                try:
                    res_obj = json.loads(res_obj)
                except ValueError:
                    res_obj = None
            if isinstance(res_obj, dict):
                for raw_cid in res_obj.get("pending_phase2_contact_ids") or ():
                    try:
                        cids_tra_cuu.add(UUID(str(raw_cid)))
                    except (TypeError, ValueError):
                        continue

        dong_moi = await db.fetchrow(
            "SELECT "
            "  CASE WHEN to_regclass('public.contact_addresses') IS NULL THEN 0 ELSE ("
            "    SELECT count(*)::int FROM contact_addresses ca_p "
            "    JOIN contacts c ON c.id = ca_p.contact_id "
            "    WHERE (right(regexp_replace(coalesce(ca_p.receiver_phone, ''), '\\D', '', 'g'), 9) = $1 "
            "           OR ca_p.contact_id = ANY($2::uuid[])) "
            f"     AND {_KENH_HO_SO.replace('$K', '$3')}"
            "  ) END AS n_dc, "
            "  CASE WHEN to_regclass('public.contact_erp_links') IS NULL THEN 0 ELSE ("
            "    SELECT count(*)::int FROM contact_erp_links el "
            "    JOIN contacts c ON c.id = el.contact_id "
            "    WHERE el.contact_id = ANY($2::uuid[]) AND el.status = 'active' "
            f"     AND {_KENH_HO_SO.replace('$K', '$3')}"
            "  ) END AS n_erp",
            so[-9:],
            list(cids_tra_cuu),
            chi_kenh_cua,
        )
        so_dia_chi_luu = int((dong_moi or {}).get("n_dc") or 0)
        so_lien_ket_erp_luu = int((dong_moi or {}).get("n_erp") or 0)

    for d in don:
        d["created_at"] = d["created_at"].isoformat()
        d["tong_tien"] = float(d["tong_tien"] or 0)
        d.pop("conversation_id", None)
    for h in hoi_thoai:
        h["id"] = str(h["id"])
        h["updated_at"] = h["updated_at"].isoformat()
        h.pop("contact_id", None)
    for h in ho_so:
        h["id"] = str(h["id"])

    return {
        "so_dien_thoai": so,
        "so_don_hang": len(don),
        "don_hang": don,
        "so_hoi_thoai": len(hoi_thoai),
        "hoi_thoai": hoi_thoai,
        "so_ho_so": len(ho_so),
        "ho_so_khach": ho_so,
        "so_ho_so_ghi_nho": so_ho_so_ghi_nho,
        "so_dia_chi_giao_hang": so_dia_chi_luu,
        "so_lien_ket_erp_con_lai": so_lien_ket_erp_luu,
        "co_du_lieu": bool(
            don or hoi_thoai or ho_so or so_ho_so_ghi_nho or so_dia_chi_luu or so_lien_ket_erp_luu
        ),
        "can_cu": "Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15, Điều 4 khoản 1; Nghị định 356/2025/NĐ-CP, Điều 5 khoản 3",
    }


# ---------------------------------------------------------------
#  Quyền được xoá (Luật 91/2025 Điều 4 khoản 1, Điều 14)
# ---------------------------------------------------------------

async def an_danh_ben_erp(sdt: str) -> dict:
    """Ẩn danh khách bên kho/ERP.

    VÌ SAO CẦN
    ----------
    Từ khi bật đẩy đơn, tên — số điện thoại — địa chỉ khách được tạo thành
    `Customer` (ERPNext) hoặc `res.partner` (Odoo) và nằm đó VĨNH VIỄN.
    Không có bước này thì hệ thống báo "đã xoá", nhật ký ghi
    `pdpd.xoa_du_lieu` làm bằng chứng tuân thủ — mà dữ liệu vẫn còn nguyên
    ở ERP. Đó là một bản ghi SAI SỰ THẬT về nghĩa vụ pháp lý.

    BA KẾT CỤC, KHÔNG PHẢI HAI
    --------------------------
      ap_dung=False   ERP chưa từng nhận dữ liệu khách (chưa bật ghi đơn,
                      hoặc nguồn là tệp). Không phải lỗi.
      da_lam=True     Đã ẩn danh xong.
      da_lam=False    ERP không với tới được. NGƯỜI VẬN HÀNH PHẢI BIẾT —
                      thời hạn đáp ứng yêu cầu xoá là do luật đặt, không
                      phải do hệ thống đặt.

    Không bao giờ ném: một lỗi ERP không được làm hỏng việc xoá dữ liệu ở
    những nơi khác vốn đã chạy đúng.
    """
    from agent.erp.hop_dong import NguonGhiERP

    if not settings.erp_ghi_don:
        return {"ap_dung": False, "da_lam": False, "so_ban_ghi": 0,
                "ghi_chu": "ERP_GHI_DON đang tắt — ERP chưa từng nhận dữ "
                           "liệu khách nào."}
    try:
        from agent.erp import nha_may

        nguon = nha_may.tao_nguon()
    except Exception as exc:  # noqa: BLE001
        return {"ap_dung": True, "da_lam": False, "so_ban_ghi": 0,
                "ly_do": f"{type(exc).__name__}: {exc}"[:200],
                "ghi_chu": "CHƯA ẩn danh được bên ERP — cần làm tay."}

    if not isinstance(nguon, NguonGhiERP):
        return {"ap_dung": False, "da_lam": False, "so_ban_ghi": 0,
                "ghi_chu": f"Nguồn {getattr(nguon, 'ten', '?')!r} không ghi "
                           "được — ERP chưa từng nhận dữ liệu khách nào."}

    try:
        n = await nguon.an_danh_khach(chuan_hoa_sdt(sdt))
    except Exception as exc:  # noqa: BLE001
        return {"ap_dung": True, "da_lam": False, "so_ban_ghi": 0,
                "ly_do": f"{exc}"[:200],
                "ghi_chu": "CHƯA ẩn danh được bên ERP — cần làm tay."}

    return {"ap_dung": True, "da_lam": True, "so_ban_ghi": int(n),
            "ghi_chu": f"Đã ẩn danh {n} bản ghi khách bên ERP."}


# ---------------------------------------------------------------
#  Phiếu duyệt bốn mắt cho việc xoá
#
#  Bảng `data_retention_jobs` có sẵn `requested_by` / `approved_by` và chốt
#  "người tạo không tự duyệt được" từ lâu. Thiếu đúng một việc: nút xoá
#  thật chưa bao giờ hỏi tới nó — nên quy trình duyệt chỉ canh việc ĐẾM,
#  còn việc không hoàn tác được thì một người bấm là xong.
#
#  Phiếu khoá theo SỐ ĐIỆN THOẠI vì đó là khoá mà `xoa()` dùng, và lưu dưới
#  dạng dấu vân tay vì phiếu ở lại bảng vĩnh viễn để làm bằng chứng — lưu số
#  thật là sau khi "đã xoá", chính số vừa hứa xoá vẫn nằm trong CSDL.
# ---------------------------------------------------------------

def che_sdt(so: str) -> str:
    """
    Số ở dạng che, đủ để người duyệt biết mình đang duyệt cho ai.

    Duyệt mà không biết duyệt cho số nào thì bốn mắt chỉ còn là hai cú bấm.
    """
    so = chuan_hoa_sdt(so)
    return f"{so[:4]}***{so[-2:]}" if len(so) >= 6 else "***"


def _van_tay_phieu(so: str) -> str:
    """Dấu vân tay dùng để khớp phiếu: băm 9 CHỮ SỐ CUỐI.

    Băm cả số thì "84967627336" và "0967627336" ra hai dấu khác nhau, và
    phiếu duyệt cho số này không khớp lúc xoá số kia — dù là một người.
    """
    return _dau_van_tay(chuan_hoa_sdt(so)[-9:])


async def xin_duyet_xoa(sdt: str, *, ly_do: str, nguoi_id, nguoi_ten: str = "?") -> dict:
    """
    Tạo phiếu xin xoá cho một số điện thoại. Người KHÁC phải duyệt.

    Trả lại phiếu đang có thay vì tạo phiếu thứ hai: bấm hai lần là chuyện
    thường, mà hai phiếu cho cùng một số nghĩa là duyệt một phiếu rồi vẫn
    còn một phiếu treo — không ai hiểu cái nào mới là cái đang có hiệu lực.
    """
    so = chuan_hoa_sdt(sdt)
    if len(so) < 9:
        raise ValueError("Số điện thoại không hợp lệ")
    van_tay = _van_tay_phieu(so)

    cu = await db.fetchrow(
        "SELECT id, status FROM data_retention_jobs "
        "WHERE kind = 'delete' AND sdt_van_tay = $1 AND xoa_thuc_hien_luc IS NULL "
        "  AND status IN ('pending_approval', 'approved') "
        "ORDER BY requested_at DESC LIMIT 1",
        van_tay,
    )
    if cu:
        return {"phieu_id": str(cu["id"]), "trang_thai": cu["status"], "da_co_san": True}

    row = await db.fetchrow_chac(
        "INSERT INTO data_retention_jobs "
        "  (contact_id, kind, requested_by, reason, dry_run, sdt_van_tay, sdt_che) "
        "VALUES ("
        # Gắn contact nếu tra được, để màn Khách hàng có đường lần ra. Không
        # tra được cũng KHÔNG chặn: đo trên CSDL thật, phần lớn dòng
        # `contacts` không có `phone`, nên bắt buộc có contact là bắt buộc
        # phiếu không bao giờ tạo được.
        "  (SELECT id FROM contacts WHERE phone IS NOT NULL "
        "     AND right(regexp_replace(phone, '\\D', '', 'g'), 9) = $1 "
        "   ORDER BY last_seen DESC LIMIT 1), "
        "  'delete', $2, $3, true, $4, $5) "
        "RETURNING id, status",
        so[-9:], UUID(str(nguoi_id)), ly_do, van_tay, che_sdt(so),
    )
    await db.log_event(
        "pdpd.xin_duyet_xoa", actor=nguoi_ten, ref_id=row["id"],
        # `_dau_van_tay(so)` chứ không phải `van_tay` (băm 9 số cuối, dùng để
        # KHỚP phiếu): nhật ký `pdpd.xoa_du_lieu` băm cả số, và hai dấu khác
        # nhau cho cùng một người thì người đi soát không nối được "ai xin
        # xoá" với "đã xoá" — đúng câu hỏi mà nhật ký này sinh ra để trả lời.
        dau_van_tay=_dau_van_tay(so), ly_do=ly_do,
        can_cu="Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15, Điều 4 khoản 1 và Điều 14; Nghị định 356/2025/NĐ-CP, Điều 5 khoản 4",
    )
    return {"phieu_id": str(row["id"]), "trang_thai": row["status"], "da_co_san": False}


async def so_nguoi_duyet_duoc() -> int:
    """
    Có bao nhiêu người đang dùng được quyền `khach.xoa`.

    VÌ SAO PHẢI ĐẾM

    Chốt bốn mắt chặn người tạo tự duyệt. Nếu cả hệ thống chỉ có MỘT tài
    khoản mang quyền ấy thì mọi phiếu đều treo vĩnh viễn — và nó treo đúng
    kiểu hỏng im lặng tệ nhất: không lỗi, không nhật ký, dashboard chỉ hiện
    "chờ người khác duyệt" mãi mãi, trong khi thời hạn đáp ứng yêu cầu xoá
    là do luật đặt chứ không do hệ thống đặt.

    Đếm cả vai trò `Quản trị`: nó nhận toàn bộ danh mục quyền tính từ mã chứ
    không từ `vai_tro_quyen`, nên đếm theo bảng ấy thôi sẽ ra 0 ở đúng hệ
    thống đang có quản trị viên.
    """
    r = await db.fetchrow(
        "SELECT count(DISTINCT n.id) AS n FROM nguoi_dung n "
        "JOIN nguoi_dung_vai_tro x ON x.nguoi_dung_id = n.id "
        "JOIN vai_tro vt ON vt.id = x.vai_tro_id AND vt.dang_dung "
        "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
        "     AND vq.quyen = 'khach.xoa' "
        "WHERE NOT n.khoa "
        "  AND (vq.quyen IS NOT NULL OR (vt.he_thong AND vt.ten = 'Quản trị'))"
    )
    return int((r or {}).get("n") or 0)


async def trang_thai_phieu(sdt: str) -> dict:
    """
    Số này đang có phiếu ở trạng thái nào — để giao diện nói trước, thay vì
    để người vận hành bấm Xoá rồi mới biết là chưa được phép.
    """
    so = chuan_hoa_sdt(sdt)
    nguoi_duyet = await so_nguoi_duyet_duoc()
    chua_co = {"co_phieu": False, "xoa_duoc": False, "trang_thai": None,
               "so_nguoi_duyet_duoc": nguoi_duyet}
    if len(so) < 9:
        return chua_co
    row = await db.fetchrow(
        "SELECT id, status, approved_by FROM data_retention_jobs "
        "WHERE kind = 'delete' AND sdt_van_tay = $1 AND xoa_thuc_hien_luc IS NULL "
        "  AND status IN ('pending_approval', 'approved', 'completed') "
        "ORDER BY requested_at DESC LIMIT 1",
        _van_tay_phieu(so),
    )
    if not row:
        return chua_co
    return {
        "co_phieu": True,
        "phieu_id": str(row["id"]),
        "trang_thai": row["status"],
        "xoa_duoc": row["approved_by"] is not None and row["status"] in ("approved", "completed"),
        "so_nguoi_duyet_duoc": nguoi_duyet,
    }


async def _gianh_phieu_duyet(so: str) -> dict:
    """
    Giành lấy một phiếu đã duyệt, chưa dùng, cho số này. Không có thì NÉM.

    Một câu lệnh duy nhất vừa tìm vừa đánh dấu đã dùng: tìm rồi mới cập nhật
    ở câu thứ hai thì hai người bấm Xoá cùng lúc sẽ cùng tìm thấy MỘT phiếu
    và cùng được đi tiếp — bốn mắt cho lần đầu, không mắt nào cho lần sau.
    `SKIP LOCKED` để hai lời gọi song song lấy hai phiếu khác nhau thay vì
    chờ nhau.

    Xoá luôn `sdt_che`: phiếu đã dùng ở lại làm bằng chứng, và thứ ở lại thì
    không được mang theo thông tin nhận dạng của số vừa hứa xoá.
    """
    row = await db.fetchrow(
        "UPDATE data_retention_jobs "
        "   SET xoa_thuc_hien_luc = now(), sdt_che = NULL "
        " WHERE id = (SELECT id FROM data_retention_jobs "
        "              WHERE kind = 'delete' AND sdt_van_tay = $1 "
        "                AND approved_by IS NOT NULL "
        "                AND status IN ('approved', 'completed') "
        "                AND xoa_thuc_hien_luc IS NULL "
        "              ORDER BY approved_at LIMIT 1 FOR UPDATE SKIP LOCKED) "
        "RETURNING id, requested_by, approved_by",
        _van_tay_phieu(so),
    )
    if row is None:
        raise ChuaDuyet(
            "Chưa có phiếu duyệt cho số này. Bấm 'Xin duyệt xoá', rồi một "
            "người KHÁC vào Hệ thống & Nhật ký → Sao lưu & Bảo trì duyệt phiếu ấy — xoá dữ liệu cá nhân "
            "không hoàn tác được nên cần hai người."
        )
    return dict(row)


async def _nha_phieu_duyet(phieu_id) -> None:
    """
    Trả phiếu về trạng thái chưa dùng khi việc xoá hỏng giữa chừng.

    Không trả thì một lỗi mạng tới ERP là mất luôn phiếu, và người vận hành
    phải đi xin duyệt lại cho đúng việc vừa được duyệt xong — thủ tục lặp
    lại vì máy hỏng là thứ khiến người ta tìm đường vòng qua chốt.
    """
    await db.execute(
        "UPDATE data_retention_jobs SET xoa_thuc_hien_luc = NULL WHERE id = $1",
        phieu_id,
    )


def _dem(ket_qua: str) -> int:
    """Số dòng từ chuỗi asyncpg trả về ("DELETE 3" -> 3)."""
    duoi = str(ket_qua or "").split()
    return int(duoi[-1]) if duoi and duoi[-1].isdigit() else 0


async def _xoa_ho_so_crm(ho_so: list[dict], *, csdl: Any = None) -> dict:
    """
    Dọn hồ sơ CRM của khách: nơi lưu THỨ TƯ, ngoài đơn hàng, hội thoại và ERP.

    VÌ SAO BƯỚC NÀY TỪNG KHÔNG TỒN TẠI VÀ VÌ SAO NÓ QUAN TRỌNG

    `xoa()` trước đây chạm đơn hàng, hội thoại, hồ sơ ghi nhớ và ERP — không
    chạm `contacts`. Nghĩa là sau khi hệ thống báo "đã xoá" và ghi nhật ký
    tuân thủ, tên khách, số điện thoại, email, ghi chú nhân viên viết về họ,
    nhãn và danh tính trên từng kênh vẫn còn nguyên trong CRM. Trớ trêu nhất:
    "Chạy đếm" của phiếu duyệt đếm ĐÚNG những bảng ấy — đếm thứ sẽ không bị
    xoá.

    XOÁ HAY ẨN DANH, VẪN LÀ HAI CÁCH CHO HAI LOẠI

      ghi chú, nhãn        -> XOÁ HẲN. Chữ nhân viên viết về một người, không
                              có nghĩa vụ lưu giữ nào.
      danh tính từng kênh  -> ẨN DANH. Xoá hẳn thì hội thoại còn lại (của
                              khách khác cùng kênh) vướng khoá ngoại RESTRICT;
                              mà giữ `external_user_id` là giữ đúng thứ dùng
                              để nhận ra người ấy ở lần nhắn sau. Thay bằng
                              khoá ngẫu nhiên: tin nhắn sau tạo hồ sơ mới,
                              đúng nghĩa đã quên người cũ.
      đồng ý marketing     -> GIỮ DÒNG, BỎ NỘI DUNG. Dòng đồng ý là bằng
                              chứng pháp lý cho việc đã từng được phép nhắn;
                              `evidence` thì có thể chứa chính số vừa hứa xoá.
      hồ sơ khách          -> ẨN DANH + đánh dấu `deleted`, giữ id để đơn
                              hàng và hội thoại còn lại không mồ côi khoá
                              ngoại.
    """
    muc_tieu = csdl if csdl is not None else db
    ids = [h["id"] for h in ho_so]
    if not ids:
        return {"ho_so": 0, "ghi_chu": 0, "nhan": 0, "danh_tinh": 0, "dong_y": 0}

    ghi_chu = _dem(await muc_tieu.execute(
        "DELETE FROM contact_notes WHERE contact_id = ANY($1::uuid[])", ids))
    # Xoá CẢ hai nơi: liên kết danh mục (0056) và bảng chữ tự do cũ — bảng
    # cũ thôi được ghi nhưng vẫn giữ chữ viết về người này từ trước 0056.
    # Danh mục nhãn thì KHÔNG đụng: tên nhãn là từ vựng của cửa hàng, không
    # phải dữ liệu của khách.
    nhan = _dem(await muc_tieu.execute(
        "DELETE FROM khach_gan_nhan WHERE contact_id = ANY($1::uuid[])", ids))
    nhan += _dem(await muc_tieu.execute(
        "DELETE FROM contact_tags WHERE contact_id = ANY($1::uuid[])", ids))
    danh_tinh = _dem(await muc_tieu.execute(
        "UPDATE contact_points SET handle = $2, "
        "       external_user_id = 'an-danh:' || id::text, "
        "       metadata = '{}'::jsonb, verified_fields = '{}'::jsonb, "
        "       updated_at = now() "
        "WHERE contact_id = ANY($1::uuid[])", ids, AN_DANH))
    dong_y = _dem(await muc_tieu.execute(
        "UPDATE contact_consents SET evidence = '{}'::jsonb, updated_at = now() "
        "WHERE contact_id = ANY($1::uuid[])", ids))
    await muc_tieu.execute(
        "UPDATE contact_merges "
        "   SET reason = $2, revert_reason = $2, status = 'reverted', "
        "       reverted_at = coalesce(reverted_at, now()) "
        " WHERE source_contact_id = ANY($1::uuid[]) "
        "    OR target_contact_id = ANY($1::uuid[])",
        ids,
        AN_DANH,
    )
    # `merged_into = NULL` không phải dọn dẹp cho đẹp: ràng buộc
    # `contacts_check` bắt trạng thái khác 'merged' phải có `merged_into`
    # rỗng, nên một hồ sơ đã gộp mà không xoá ô ấy thì câu UPDATE này NÉM,
    # và ném ở đây là cả lần xoá hỏng giữa chừng.
    n_ho_so = _dem(await muc_tieu.execute(
        "UPDATE contacts SET display_name = $2, phone = NULL, email = NULL, "
        "       profile = '{}'::jsonb, status = 'deleted', merged_into = NULL, "
        "       version = version + 1, updated_at = now() "
        "WHERE id = ANY($1::uuid[])", ids, AN_DANH))
    return {"ho_so": n_ho_so, "ghi_chu": ghi_chu, "nhan": nhan,
            "danh_tinh": danh_tinh, "dong_y": dong_y}


async def xoa(sdt: str, *, ly_do: str = "khách yêu cầu",
              nguoi_thuc_hien: str | None = None) -> dict:
    """
    Thực hiện yêu cầu xoá dữ liệu của một khách.

    KHÔNG HOÀN TÁC ĐƯỢC. Gọi `tra_cuu()` trước để người vận hành nhìn thấy
    sẽ mất gì.

    Hội thoại và tin nhắn xoá hẳn; đơn hàng ẩn danh để giữ nghĩa vụ lưu
    chứng từ kế toán. Xem phần đầu file để biết vì sao hai cách khác nhau.
    """
    so = chuan_hoa_sdt(sdt)
    if len(so) < 9:
        raise ValueError("Số điện thoại không hợp lệ")

    truoc = await tra_cuu(so)
    if not truoc["co_du_lieu"]:
        return {"so_dien_thoai": so, "da_xoa": False, "khong_con_du_lieu": True,
                "ghi_chu": "Không tìm thấy dữ liệu nào của số này."}

    # CHỐT BỐN MẮT. Ở TRONG LÕI, không ở route: route chỉ là một trong
    # những đường có thể gọi tới hàm này, và một chốt đặt trên đường đi thì
    # mỗi đường mới lại là một lần phải nhớ — quên một lần là phơi ra, không
    # ai báo. Ở đây thì mọi đường đều đi qua nó.
    #
    # Đặt SAU `co_du_lieu`: số không có dữ liệu gì thì không tiêu phiếu của
    # người ta cho một việc không làm gì cả.
    phieu = await _gianh_phieu_duyet(so)
    try:
        conv_ids = [h["id"] for h in truoc["hoi_thoai"]]
        contact_ids = [h["id"] for h in truoc["ho_so_khach"]]

        # Toàn bộ bước ghi trên Postgres gói trong một giao dịch nguyên tử:
        # nếu bất kỳ bước nào nổ giữa chừng, đơn hàng / hội thoại / trí nhớ AI /
        # hồ sơ CRM rollback đồng bộ thay vì để trạng thái xoá dở dang.
        async with _giao_dich_csdl(db) as tx:
            # Thu thập cặp `(customer_ref, channel)` và tham chiếu media TRƯỚC
            # khi xoá hội thoại / ẩn danh `contact_points`.
            cap_danh_tinh = await _thu_thap_cap_danh_tinh(
                tx, conv_ids=conv_ids, contact_ids=contact_ids
            )
            media_cua_khach = await media_don.tham_chieu_cua(conv_ids, csdl=tx)

            # 1. Ẩn danh đơn hàng — giữ mã đơn, tiền, ngày cho sổ sách.
            don = await tx.execute(
                "UPDATE orders SET khach_ten = $2, khach_sdt = $2, khach_dia_chi = $2, "
                "       updated_at = now() "
                "WHERE regexp_replace(khach_sdt, '\\D', '', 'g') LIKE $1",
                f"%{so[-9:]}", AN_DANH,
            )

            # 2. Xoá hội thoại. Tin nhắn đi theo nhờ ON DELETE CASCADE.
            hoi_thoai = 0
            if conv_ids:
                r = await tx.execute(
                    "DELETE FROM conversations WHERE id = ANY($1::uuid[])", conv_ids
                )
                hoi_thoai = int(r.split()[-1]) if r.split()[-1].isdigit() else len(conv_ids)

            # 3. Xoá hồ sơ ghi nhớ AI (`ho_so_khach`) trên mọi kênh & hồ sơ gộp.
            if "cap_danh_tinh" in inspect.signature(ho_so_khach.xoa).parameters:
                ho_so = await ho_so_khach.xoa(
                    sdt=so, cap_danh_tinh=cap_danh_tinh, csdl=tx
                )
            else:
                ho_so = await ho_so_khach.xoa(sdt=so)

            # 4. Dọn hồ sơ CRM — nơi lưu THỨ TƯ.
            crm = await _xoa_ho_so_crm(truoc["ho_so_khach"], csdl=tx)

        # 2b. Chỉ xoá tệp trên đĩa SAU khi giao dịch Postgres đã commit thành công,
        #     tránh mất tệp vật lý khi giao dịch CSDL rollback.
        media = await media_don.xoa_sau_pdpd(media_cua_khach)

        # 5. Ẩn danh khách bên kho/ERP — nơi lưu THỨ NĂM, ngoài Postgres và hồ
        #    sơ ghi nhớ. Bỏ qua bước này là báo "đã xoá" trong khi ERP còn nguyên.
        erp = await an_danh_ben_erp(so)

        # 5b. Chốt trung thực PDPL & bảo toàn định danh kỹ thuật cho Phase 2 (`F-08`):
        #     Nếu còn dòng trong `contact_addresses` hoặc `contact_erp_links` active chưa ẩn danh ERP,
        #     ghi lại đầy đủ danh sách UUID kỹ thuật (không lưu SĐT/PII!) vào `data_retention_jobs.result`
        #     với `status = 'running'` để Phase 2 vẫn truy vết và hoàn tất xóa được ngay cả sau khi `contacts.phone` đã xóa trắng.
        so_dia_chi_con = 0
        so_lien_ket_erp_con = 0
        pending_contact_ids: list[str] = []
        pending_address_ids: list[str] = []
        pending_erp_link_ids: list[str] = []
        pending_erp_customer_ids: list[str] = []
        if callable(getattr(db, "pool", None)):
            cids_uuid = [UUID(str(x)) for x in contact_ids]
            bang_check = await db.fetchrow(
                "SELECT to_regclass('public.contact_addresses') IS NOT NULL AS co_dc, "
                "       to_regclass('public.contact_erp_links') IS NOT NULL AS co_erp"
            )
            co_bang_dc = bool((bang_check or {}).get("co_dc"))
            co_bang_erp = bool((bang_check or {}).get("co_erp"))
            dc_rows = (
                await db.fetch(
                    "SELECT id, contact_id FROM contact_addresses "
                    "WHERE contact_id = ANY($1::uuid[]) "
                    "   OR right(regexp_replace(coalesce(receiver_phone, ''), '\\D', '', 'g'), 9) = $2",
                    cids_uuid,
                    so[-9:],
                )
                if co_bang_dc
                else []
            )
            erp_rows = (
                await db.fetch(
                    "SELECT id, contact_id, erp_customer_id FROM contact_erp_links "
                    "WHERE contact_id = ANY($1::uuid[]) AND status = 'active'",
                    cids_uuid,
                )
                if (co_bang_erp and not (erp["ap_dung"] and erp["da_lam"]))
                else []
            )
            pending_address_ids = sorted({str(r["id"]) for r in dc_rows})
            pending_erp_link_ids = sorted({str(r["id"]) for r in erp_rows})
            pending_erp_customer_ids = sorted({str(r["erp_customer_id"]) for r in erp_rows})
            pending_contact_ids = sorted(
                {str(r["contact_id"]) for r in dc_rows} | {str(r["contact_id"]) for r in erp_rows}
            )
            so_dia_chi_con = len(pending_address_ids)
            so_lien_ket_erp_con = len(pending_erp_link_ids)

            con_treo_job = bool(
                (erp["ap_dung"] and not erp["da_lam"])
                or (media["so_loi"] > 0)
                or (so_dia_chi_con > 0)
                or (so_lien_ket_erp_con > 0)
            )
            primary_cid = (
                UUID(pending_contact_ids[0])
                if pending_contact_ids
                else (cids_uuid[0] if cids_uuid else None)
            )
            job_result = {
                "da_xoa": not con_treo_job,
                "con_viec_chua_xong": con_treo_job,
                "all_target_contact_ids": [str(x) for x in cids_uuid],
                "pending_phase2_contact_ids": pending_contact_ids,
                "pending_address_ids": pending_address_ids,
                "pending_erp_link_ids": pending_erp_link_ids,
                "pending_erp_customer_ids": pending_erp_customer_ids,
                "erp_pending": bool(erp["ap_dung"] and not erp["da_lam"]),
                "media_pending_errors": int(media["so_loi"]),
            }
            await db.execute(
                "UPDATE data_retention_jobs "
                "SET contact_id = COALESCE(contact_id, $2::uuid), "
                "    status = CASE WHEN $3::bool THEN 'running' ELSE 'completed' END, "
                "    completed_at = CASE WHEN $3::bool THEN NULL ELSE now() END, "
                "    result = $4::text::jsonb "
                "WHERE id = $1",
                phieu["id"],
                primary_cid,
                con_treo_job,
                json.dumps(job_result, ensure_ascii=False),
            )
    except Exception:
        # Hỏng giữa chừng thì trả phiếu về trạng thái chưa dùng: bắt đi xin
        # duyệt lại cho đúng việc vừa được duyệt xong là thủ tục lặp lại vì
        # máy hỏng, và đó là thứ khiến người ta tìm đường vòng qua chốt.
        await _nha_phieu_duyet(phieu["id"])
        raise

    # 6. Ghi nhật ký để CHỨNG MINH đã thực hiện — băm số, không lưu số thật.
    #    Ghi CẢ phần chưa làm được: một bằng chứng tuân thủ che giấu phần
    #    còn thiếu thì tệ hơn không có bằng chứng nào.
    actor_thuc = (nguoi_thuc_hien or "").strip() or str(
        phieu.get("approved_by") or phieu.get("requested_by") or "system"
    )
    await db.log_event(
        "pdpd.xoa_du_lieu", actor=actor_thuc,
        dau_van_tay=_dau_van_tay(so),
        so_don_an_danh=truoc["so_don_hang"],
        so_hoi_thoai_xoa=hoi_thoai,
        so_tep_media_xoa=media["so_tep"],
        so_byte_media_xoa=media["so_byte"],
        so_tep_media_loi=media["so_loi"],
        so_ho_so_xoa=ho_so,
        # Hồ sơ CRM: đếm riêng từng bảng. Gộp thành một con số thì lần sau
        # một bảng lặng lẽ rơi khỏi luồng xoá mà tổng vẫn trông hợp lý.
        crm_ho_so=crm["ho_so"],
        crm_ghi_chu=crm["ghi_chu"],
        crm_nhan=crm["nhan"],
        crm_danh_tinh=crm["danh_tinh"],
        so_dia_chi_chua_xoa=so_dia_chi_con,
        so_lien_ket_erp_chua_xoa=so_lien_ket_erp_con,
        ho_so_con_treo_phase2=pending_contact_ids,
        erp_ap_dung=erp["ap_dung"],
        erp_da_lam=erp["da_lam"],
        erp_so_ban_ghi=erp["so_ban_ghi"],
        erp_ly_do=erp.get("ly_do", ""),
        ly_do=ly_do,
        # Bằng chứng bốn mắt: phiếu nào, ai xin, ai duyệt. Thiếu ba ô này
        # thì nhật ký chứng minh được "đã xoá" nhưng không chứng minh được
        # "có người thứ hai đồng ý", mà đó mới là thứ đang được hỏi khi có
        # tranh chấp.
        phieu_duyet=str(phieu["id"]),
        nguoi_xin=str(phieu["requested_by"]),
        nguoi_duyet=str(phieu["approved_by"]),
        can_cu="Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15, Điều 4 khoản 1 và Điều 14; Nghị định 356/2025/NĐ-CP, Điều 5 khoản 4",
    )
    con_thieu = erp["ap_dung"] and not erp["da_lam"]
    # Tệp media xoá hỏng (đĩa khoá tệp, quyền ghi) cũng là một nơi lưu CHƯA
    # xong — báo "đã xoá" khi ảnh da của khách còn nằm trên đĩa là nói dối.
    media_con = media["so_loi"] > 0
    du_lieu_moi_con = (so_dia_chi_con > 0) or (so_lien_ket_erp_con > 0)
    ghi_chu_du_lieu_moi = (
        f" CHƯA XONG: còn {so_dia_chi_con} địa chỉ giao hàng (contact_addresses) "
        f"và {so_lien_ket_erp_con} liên kết ERPNext (contact_erp_links) chưa được xử lý xóa/ẩn danh "
        "(hạng mục mở rộng quy trình PDPL tại WP-CM-04 Phase 2)."
        if du_lieu_moi_con
        else ""
    )
    return {
        "so_dien_thoai": so,
        # `da_xoa` chỉ True khi MỌI nơi lưu đã xong. ERP hoặc bảng mới còn nguyên mà báo
        # True là nói dối về một nghĩa vụ pháp lý.
        "da_xoa": not (con_thieu or media_con or du_lieu_moi_con),
        "con_viec_chua_xong": con_thieu or media_con or du_lieu_moi_con,
        "don_hang_an_danh": truoc["so_don_hang"],
        "hoi_thoai_da_xoa": hoi_thoai,
        "media": media,
        "ho_so_ghi_nho_da_xoa": ho_so,
        "crm": crm,
        "erp": erp,
        "chua_xu_ly_phase2": {
            "contact_addresses": so_dia_chi_con,
            "contact_erp_links": so_lien_ket_erp_con,
            "pending_contact_ids": pending_contact_ids,
            "pending_address_ids": pending_address_ids,
            "pending_erp_link_ids": pending_erp_link_ids,
            "pending_erp_customer_ids": pending_erp_customer_ids,
        },
        "phieu_duyet": str(phieu["id"]),
        "ghi_chu": (
            f"Đã ẩn danh {truoc['so_don_hang']} đơn hàng (giữ mã đơn và số "
            f"tiền cho sổ sách kế toán) và xoá hẳn {hoi_thoai} hội thoại "
            f"cùng toàn bộ tin nhắn, {media['so_tep']} tệp ảnh/video/tệp đính kèm. "
            + (f"CHƯA XONG: {media['so_loi']} tệp media không xoá được khỏi đĩa — "
               "xem nhật ký rồi chạy Dọn ngay ở mục Media. " if media_con else "")
            + f"Hồ sơ CRM: {crm['ho_so']} hồ sơ ẩn danh, {crm['ghi_chu']} ghi "
            f"chú và {crm['nhan']} nhãn xoá hẳn, {crm['danh_tinh']} danh "
            f"tính kênh ẩn danh. Không hoàn tác được. "
            + ("CHƯA XONG: " + erp["ghi_chu"] + " Phải vào ERP ẩn danh tay "
               "rồi ghi nhận lại." if con_thieu else erp["ghi_chu"])
            + ghi_chu_du_lieu_moi
        ),
        "chi_tiet_don": don,
    }


# ---------------------------------------------------------------
#  Thời hạn lưu trữ (Luật 91/2025 Điều 3 khoản 3, Điều 14 khoản 1)
# ---------------------------------------------------------------

async def don_theo_thoi_han(chi_dem: bool = False) -> dict:
    """
    Dọn dữ liệu cá nhân quá thời hạn lưu trữ — ở MỌI nơi lưu, không chỉ hội
    thoại.

    Chạy tự động mỗi ngày. `chi_dem=True` để xem sẽ dọn bao nhiêu mà chưa
    dọn — người vận hành cần nhìn trước khi một vòng lặp nền xoá dữ liệu.

    VÌ SAO KHÔNG CHỈ XOÁ HỘI THOẠI
    -----------------------------
    Bản trước chỉ xoá `conversations`. Hồ sơ CRM (tên, SĐT, email, ghi chú,
    nhãn, danh tính kênh), hồ sơ ghi nhớ của agent (`ho_so_khach`) và tải
    trọng sự kiện hộp thư (`inbox_events.payload` — nguyên văn tin khách)
    nằm đó MÃI MÃI, trong khi trang PDPD công bố "lưu 180 ngày". Một chính
    sách lưu trữ chỉ đúng cho một bảng là nói sai với khách.

      hội thoại + tin nhắn  quá hạn         -> XOÁ HẲN
      ho_so_khach           lan_cuoi quá hạn -> XOÁ HẲN
      inbox_events          quá hạn         -> XOÁ HẲN
      hồ sơ CRM (contacts)  last_seen quá hạn, KHÔNG còn hội thoại nào và
                            KHÔNG còn đơn đang mở -> ẨN DANH (`_xoa_ho_so_crm`,
                            cùng cách với yêu cầu xoá: giữ id cho khoá ngoại)

    KHÔNG xoá, KHÔNG sửa đơn hàng: chứng từ kế toán có thời hạn riêng dài
    hơn nhiều (Luật Kế toán 2015, Điều 41). Đơn chỉ được ĐỌC để biết khách
    còn đơn mở thì chưa quên khách.
    """
    ngay = max(1, int(settings.luu_hoi_thoai_ngay))
    han = str(ngay)
    dem = await db.fetchrow_chac(
        "SELECT "
        " (SELECT count(*) FROM conversations "
        "   WHERE updated_at < now() - ($1 || ' days')::interval) AS hoi_thoai, "
        " (SELECT count(*) FROM ho_so_khach "
        "   WHERE lan_cuoi < now() - ($1 || ' days')::interval) AS ho_so_ghi_nho, "
        " (SELECT count(*) FROM inbox_events "
        "   WHERE created_at < now() - ($1 || ' days')::interval) AS su_kien_hop_thu",
        han,
    )
    n = int(dem["hoi_thoai"] or 0)
    n_ghi_nho = int(dem["ho_so_ghi_nho"] or 0)
    n_su_kien = int(dem["su_kien_hop_thu"] or 0)
    # Hồ sơ CRM đếm SAU khi tính hội thoại sẽ xoá: khách chỉ còn hội thoại quá
    # hạn thì sau lượt này là không còn hội thoại nào.
    ho_so_qua_han = await db.fetch(_SQL_HO_SO_CRM_QUA_HAN, han)
    ra = {"thoi_han_ngay": ngay, "so_hoi_thoai_qua_han": n,
          "so_ho_so_ghi_nho_qua_han": n_ghi_nho, "so_su_kien_hop_thu_qua_han": n_su_kien,
          "so_ho_so_crm_qua_han": len(ho_so_qua_han)}
    if chi_dem or not (n or n_ghi_nho or n_su_kien or ho_so_qua_han):
        return {**ra, "da_xoa": 0}

    # Thứ tự: hội thoại trước, rồi mới ẩn danh hồ sơ CRM (truy vấn ở trên đã
    # coi hội thoại quá hạn như đã mất).
    da_xoa = _dem(await db.execute(
        "DELETE FROM conversations WHERE updated_at < now() - ($1 || ' days')::interval",
        han,
    ))
    ghi_nho = _dem(await db.execute(
        "DELETE FROM ho_so_khach WHERE lan_cuoi < now() - ($1 || ' days')::interval", han))
    su_kien = _dem(await db.execute(
        "DELETE FROM inbox_events WHERE created_at < now() - ($1 || ' days')::interval", han))
    crm = await _xoa_ho_so_crm([dict(h) for h in ho_so_qua_han])
    await db.log_event(
        "pdpd.don_theo_thoi_han", actor="system",
        so_hoi_thoai=da_xoa, thoi_han_ngay=ngay,
        # Đếm RIÊNG từng bảng: gộp một con số thì lần sau một bảng lặng lẽ
        # rơi khỏi luồng dọn mà tổng vẫn trông hợp lý.
        so_ho_so_ghi_nho=ghi_nho, so_su_kien_hop_thu=su_kien,
        crm_ho_so=crm["ho_so"], crm_ghi_chu=crm["ghi_chu"], crm_nhan=crm["nhan"],
        crm_danh_tinh=crm["danh_tinh"], crm_dong_y=crm["dong_y"],
        can_cu="Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15, Điều 3 khoản 3 và Điều 14 khoản 1",
    )
    return {**ra, "da_xoa": da_xoa, "ho_so_ghi_nho_da_xoa": ghi_nho,
            "su_kien_hop_thu_da_xoa": su_kien, "crm": crm}


# Hồ sơ CRM quá hạn: lâu không thấy khách, không còn hội thoại nào CÒN HẠN
# (hội thoại quá hạn sắp bị xoá cùng lượt), và không còn đơn đang mở —
# khách đang chờ hàng mà quên tên, quên số là nhân viên không gọi giao được.
# Trạng thái lạ (thêm sau này) coi là MỞ: giữ nhầm một hồ sơ thêm một ngày
# rẻ hơn quên nhầm một khách đang có đơn.
_SQL_HO_SO_CRM_QUA_HAN = (
    "SELECT c.id FROM contacts c "
    "WHERE c.status IN ('active', 'deletion_pending') "
    "  AND c.last_seen < now() - ($1 || ' days')::interval "
    "  AND NOT EXISTS (SELECT 1 FROM conversations cv WHERE cv.contact_id = c.id "
    "                  AND cv.updated_at >= now() - ($1 || ' days')::interval) "
    "  AND NOT EXISTS (SELECT 1 FROM contacts gop WHERE gop.merged_into = c.id) "
    "  AND (c.phone IS NULL OR NOT EXISTS ("
    "        SELECT 1 FROM orders o "
    "        WHERE o.trang_thai NOT IN ('da_huy', 'da_giao') "
    "          AND right(regexp_replace(o.khach_sdt, '\\D', '', 'g'), 9) "
    "              = right(regexp_replace(c.phone, '\\D', '', 'g'), 9)))"
)

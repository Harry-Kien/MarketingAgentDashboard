"""
Màn "Bắt đầu": cửa hàng còn thiếu gì trước khi nhận khách thật.

`scripts/maintenance/san_sang.py` đã trả lời câu này cho người dựng máy chủ, qua
dòng lệnh. Chủ cửa hàng không mở dòng lệnh, nên chỉ biết thiếu khi khách nhắn mà
AI im. Module này trả lời cùng câu hỏi bằng việc làm được ngay trên dashboard.

Hai luật:
  · Không kiểm được thì nói KHÔNG KIỂM ĐƯỢC (`xong = None`), không coi là xong.
  · Không gọi mô hình AI hay nhà cung cấp kênh: màn này mở mỗi lần đăng nhập, gọi
    thật mỗi lần là vừa tốn tiền vừa treo theo mạng của người khác.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable

from agent import db
from agent.config import settings
from agent.core.tim_chu import bo_dau
from agent.tri_thuc.chot import da_dien_du

_log = logging.getLogger(__name__)

# Giá trị của một nguồn đọc hỏng. Khác None và rỗng: "không biết" không phải "không có".
LOI: Any = object()
CHO_TOI_DA = 5.0

# Chủ đề phải có tài liệu riêng: AI trích nguyên văn khi khách hỏi, thiếu là phải
# chuyển người. Khớp ở TÊN hoặc TIÊU ĐỀ, không ở thân bài: tài liệu bán hàng nào
# cũng nhắc "đổi trả" một câu, tính cả là xanh giả.
CHU_DE = (("đổi trả", ("doi tra", "doi hang", "tra hang", "hoan tien")),
          ("giao hàng", ("giao hang", "van chuyen", "ship")))


async def kenh_da_xac_minh() -> list[dict]:
    """Kênh native đang bật mà lần kiểm GẦN NHẤT với nhà cung cấp là sống."""
    return [dict(r) for r in await db.fetch(
        """
        SELECT account.channel, count(*) AS total
        FROM channel_accounts account
        WHERE NOT account.is_legacy
          AND account.status = 'active'
          AND 'active' = (
              SELECT health.status FROM account_health_events health
              WHERE health.account_id = account.id
              ORDER BY health.observed_at DESC LIMIT 1
          )
        GROUP BY account.channel ORDER BY account.channel
        """
    )]


async def _san_pham() -> dict:
    from agent.commerce import bang_san_pham
    from agent.erp import ho_so, nha_may

    tu_erp = (settings.erp_loai or "tep").strip().lower() != "tep"
    if tu_erp:
        # Hỏi thẳng ERP và để lỗi nổi lên. `danh_muc.lay_song` lui về danh mục trong
        # hệ thống khi ERP hỏng: dùng nó ở đây là đếm hàng mẫu rồi báo "xong".
        await nha_may.dong_bo_neu_can()
        d = await nha_may.cong().danh_muc()
    else:
        d = await bang_san_pham.doc()
    sp = d.get("san_pham") or []
    return {"la_mau": d.get("du_lieu_mau") is True,
            "dang_ban": len(sp),
            "co_gia": sum(1 for x in sp if x.get("gia") not in (None, "")),
            "du_tu_van": sum(1 for x in sp if ho_so.du_tu_van(x)),
            "tu_van_o_tri_thuc": d.get("nguon_tri_thuc_tu_van") == "knowledge_base",
            "tu_erp": tu_erp}


async def _ai_thieu() -> str:
    from agent import cau_hinh_dong
    from agent.ai_agent import llm

    await cau_hinh_dong.dong_bo()
    return cau_hinh_dong.loi_nhom("model") or llm.thieu_cau_hinh()


async def _dia_chi() -> str:
    from agent import cau_hinh_dong

    return (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip()


async def _van_chuyen() -> dict:
    from agent.shipping import service

    return await service.thong_tin_van_hanh_van_chuyen()


async def _tai_lieu() -> list[tuple[str, str]]:
    # Cùng bộ lọc với `rag.retrieve`: tài liệu nội bộ, hết hiệu lực hay chỉ dành cho
    # kênh đã tắt thì AI không đọc được, tính vào đây là xanh giả.
    rows = await db.fetch(
        """
        SELECT d.title, v.content
        FROM documents d
        JOIN document_versions v ON v.id = d.current_published_version_id
        WHERE d.lifecycle_status = 'published'
          AND v.status = 'published' AND v.index_status = 'ready' AND v.superseded_at IS NULL
          AND d.audience_scope = 'customer_public'
          AND (d.effective_from IS NULL OR d.effective_from <= now())
          AND (d.effective_to IS NULL OR d.effective_to > now())
          AND (d.account_id IS NULL OR EXISTS (
              SELECT 1 FROM channel_accounts a WHERE a.id = d.account_id AND a.status = 'active'))
        """
    )
    return [(str(r["title"] or ""), str(r["content"] or "")) for r in rows]


async def _da_thu() -> bool:
    # Lượt thử trước khi đổi khoá hay mô hình không nói gì về cấu hình đang chạy.
    return await db.fetchrow(
        """
        SELECT 1 FROM events e
        WHERE e.kind = 'phong_thu.hoi' AND NOT EXISTS (
            SELECT 1 FROM events doi
            WHERE doi.kind IN ('cau_hinh_api.doi', 'cau_hinh_api.xoa')
              AND doi.detail->>'nhom' = 'model' AND doi.id > e.id)
        LIMIT 1
        """
    ) is not None


_NGUON: dict[str, Callable[[], Awaitable[Any]]] = {
    "san_pham": _san_pham, "ai_thieu": _ai_thieu, "kenh": kenh_da_xac_minh, "dia_chi": _dia_chi,
    "tai_lieu": _tai_lieu, "da_thu": _da_thu, "van_chuyen": _van_chuyen,
}


async def doc() -> dict:
    """Đọc mọi nguồn cùng lúc; nguồn nào hỏng hoặc treo thì chỉ bước đó mất."""
    async def mot(ten: str, ham: Callable[[], Awaitable[Any]]) -> Any:
        try:
            return await asyncio.wait_for(ham(), CHO_TOI_DA)
        except Exception as exc:  # noqa: BLE001 — một nguồn hỏng không được kéo đổ cả màn
            # Chỉ ghi loại lỗi: thông báo của thư viện có thể mang chuỗi kết nối.
            _log.warning("bat_dau: không đọc được %s (%s)", ten, type(exc).__name__)
            return LOI

    ten = list(_NGUON)
    return xep_buoc(dict(zip(ten, await asyncio.gather(*(mot(t, _NGUON[t]) for t in ten)), strict=True)))


def _doc_san_pham(d: dict) -> tuple[bool, str]:
    if d["tu_erp"]:
        return (d["co_gia"] > 0, f"{d['co_gia']} sản phẩm có giá, lấy từ ERP." if d["co_gia"]
                else "Chưa thấy sản phẩm có giá nào từ ERP. Thêm sản phẩm và giá ở bên ERP.")
    if d["la_mau"]:
        return False, "Đang là hàng mẫu. Hàng mẫu tự biến mất khi bạn lưu món thật đầu tiên."
    if not d["dang_ban"]:
        return False, "Chưa có sản phẩm nào đang bán."
    if not d["co_gia"]:
        return False, "Sản phẩm chưa có giá nên AI chưa chào được món nào."
    return True, f"{d['co_gia']} sản phẩm đang bán."


def _doc_kenh(kenh: list[dict], dia_chi: Any) -> tuple[bool, str]:
    if kenh:
        return True, f"{sum(int(k['total']) for k in kenh)} tài khoản đang nhận tin."
    ghi = "Chưa có kênh nào nhận được tin của khách."
    if dia_chi is LOI or not str(dia_chi).startswith("https://"):
        # Không nói trước thì chủ shop làm hết các bước bên Meta rồi mới vướng.
        ghi += " Facebook, Instagram và Zalo OA cần tên miền có HTTPS: nhờ người cài đặt máy chủ làm trước."
    return False, ghi


def _doc_chinh_sach(tai_lieu: list[tuple[str, str]]) -> tuple[bool, str]:
    def chu_de_cua(ten: str, noi_dung: str) -> str:
        tieu_de = re.findall(r"^#+\s*(.+)$", noi_dung, re.M)
        return " | ".join(re.sub(r"[-_\s]+", " ", bo_dau(x)) for x in [ten, *tieu_de])

    co = [(chu_de_cua(t, n), da_dien_du(n)) for t, n in tai_lieu if n.strip()]
    thieu, trong = [], []
    for ten, dau_hieu in CHU_DE:
        khop = [du for chu, du in co if any(k in chu for k in dau_hieu)]
        if not khop:
            thieu.append(ten)
        elif not all(khop):
            trong.append(ten)
    if thieu:
        return False, f"Chưa xuất bản tài liệu về: {', '.join(thieu)}. Đặt tên tài liệu có đúng những chữ này."
    if trong:
        return False, f"Tài liệu về {', '.join(trong)} còn chỗ trống chưa điền."
    return True, "AI đã có chính sách đổi trả và giao hàng để trả lời khách."


def _doc_chi_tiet(d: dict) -> tuple[bool, str]:
    if d["la_mau"] or not d["dang_ban"]:
        return False, "Làm sau khi có sản phẩm thật."
    con = d["dang_ban"] - d["du_tu_van"]
    return (con <= 0, f"{con} sản phẩm mới có tên và giá, AI chưa chủ động gợi ý." if con > 0
            else "Sản phẩm nào AI cũng có căn cứ để tư vấn.")


def _doc_van_chuyen(d: dict) -> tuple[bool, str]:
    if not d["san_sang"]:
        return False, str(d["ly_do_chua_san_sang"] or "Chưa nối hãng nào.")
    return True, f"Đang dùng {d['ten_hang']}."


def xep_buoc(dk: dict[str, Any]) -> dict:
    """Phần thuần: từ dữ kiện ra danh sách việc. `con_lai` chỉ đếm việc bắt buộc."""
    def buoc(ma: str, ten: str, vi_sao: str, toi: str, nut: str, quyen: list[str], nguon: str,
             ham: Callable[[Any], tuple[bool, str]], bat_buoc: bool = True) -> dict:
        xong: bool | None = None
        ghi = "Chưa kiểm tra được lúc này. Bấm «Kiểm tra lại» sau ít phút."
        if dk[nguon] is not LOI:
            xong, ghi = ham(dk[nguon])
        return {"ma": ma, "ten": ten, "vi_sao": vi_sao, "toi": toi, "nut": nut, "quyen": quyen,
                "bat_buoc": bat_buoc, "xong": xong, "ghi_chu": ghi}

    ds = [
        buoc("san_pham", "Thêm sản phẩm thật", "AI chỉ báo giá và chốt đơn những món có ở đây.",
             "sp-danh-sach", "Thêm sản phẩm", ["kho.doc"], "san_pham", _doc_san_pham),
        buoc("chinh_sach", "Viết chính sách đổi trả và giao hàng",
             "Khách hỏi là AI trả lời theo đúng lời bạn viết. Chưa có thì AI phải chuyển cho nhân viên.",
             "ai-tri-thuc", "Mở kho tri thức", ["cau_hinh.doc"], "tai_lieu", _doc_chinh_sach),
        buoc("ai", "Nhập khoá AI", "Chưa có khoá thì AI không trả lời được tin nào.",
             "ai-co-ban", "Nhập khoá AI", ["agent.doc", "cau_hinh.doc"], "ai_thieu",
             lambda t: (not t, f"{t}." if t else "Đã nhập đủ. Bước «Nhắn thử» sẽ cho biết khoá có chạy không.")),
        buoc("thu", "Nhắn thử với AI", "Đóng vai khách hỏi vài câu để xem AI trả lời đúng ý bạn chưa.",
             "ai-phong-thu", "Mở phòng thử", ["phong_thu.dung"], "da_thu",
             lambda t: (bool(t), "AI đã trả lời trong phòng thử." if t
                        else "AI chưa trả lời câu thử nào với cấu hình hiện tại.")),
        buoc("kenh", "Kết nối Facebook, Zalo hoặc kênh khác", "Tin nhắn của khách ở các kênh sẽ về chung một chỗ.",
             "cc-ket-noi", "Kết nối kênh", ["kenh.doc", "tich_hop.doc", "cau_hinh.doc"], "kenh",
             lambda k: _doc_kenh(k, dk["dia_chi"])),
        buoc("chi_tiet", "Thêm chi tiết cho sản phẩm", "Có loại da, công dụng, thành phần thì AI mới chủ động gợi ý.",
             "sp-danh-sach", "Bổ sung chi tiết", ["kho.doc"], "san_pham", _doc_chi_tiet, False),
        buoc("van_chuyen", "Nối hãng vận chuyển", "Để tạo vận đơn thật và cho khách theo dõi đơn.",
             "cc-ket-noi", "Nối GHN hoặc GHTK", ["kenh.doc", "tich_hop.doc", "cau_hinh.doc"], "van_chuyen",
             _doc_van_chuyen, False),
    ]
    if dk["san_pham"] is not LOI and dk["san_pham"].get("tu_van_o_tri_thuc"):
        ds = [b for b in ds if b["ma"] != "chi_tiet"]
    con = sum(1 for b in ds if b["bat_buoc"] and b["xong"] is not True)
    return {"buoc": ds, "con_lai": con, "tong": sum(1 for b in ds if b["bat_buoc"]), "xong_het": con == 0}

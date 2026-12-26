"""
Agent có được trả lời hội thoại này không — và nếu không thì VÌ SAO.

VÌ SAO TRẢ VỀ CẢ LÝ DO
-----------------------
Một hàm trả `True`/`False` là đủ để chặn, nhưng không đủ để ai đó trả lời
câu "vì sao kênh này agent không nói gì". Và câu ấy LUÔN được hỏi — thường
là vào lúc khách đã chờ hai tiếng.

Lý do đi kèm sẽ vào nhật ký ở chỗ chặn, nên dashboard và nhật ký kiểm toán
nói cùng một chuyện.

BA NẤC
------
    theo hội thoại      `conversations.mode = 'human'` — người đã tiếp quản
    công tắc toàn cục   `runtime.enabled` — cắt tất cả (Cấu hình AI Agent →
                        Cấu hình cơ bản, và đèn ngắt khẩn cấp ở thanh trên)
    theo tài khoản kênh `channel_accounts.agent_bat`

Hai nấc đầu không hỏi CSDL (`conv` do nơi gọi đọc sẵn), nên khi người vận
hành bấm ngắt khẩn cấp, không cần hỏi CSDL thêm lần nào. Nấc "người tiếp
quản" đứng đầu để BẬT lại AI không bao giờ giành hội thoại nhân viên đang
cầm, và TẮT AI không bắn thông báo thừa cho hội thoại ấy.

VÀ ĐIỀU QUAN TRỌNG NHẤT: TẮT KHÔNG PHẢI LÀ IM
----------------------------------------------
Hàm này chỉ nói agent có được trả lời không. Nó KHÔNG nói tin nhắn được
phép biến mất. Nơi gọi có nghĩa vụ chuyển hội thoại sang người và báo nhân
viên (thông báo nội bộ) — xem `agent/omnichannel/inbox/xu_ly_tin_vao.py`.

Bỏ vế ấy thì "agent là tuỳ chọn" biến thành "kênh chết im lặng": tin vào,
không ai trả lời, và dashboard vẫn xanh vì không có gì hỏng cả.
"""
from __future__ import annotations

import logging
from typing import Any, NamedTuple
from uuid import UUID

from agent import db, runtime

logger = logging.getLogger(__name__)


class KetQua(NamedTuple):
    duoc: bool
    ly_do: str = ""


class DungLuotAI(Exception):
    """
    Lượt AI vận hành bị dừng có chủ ý vì công tắc AI toàn cục đã tắt hoặc
    không đọc được trạng thái runtime từ PostgreSQL giữa lượt.

    Tách riêng khỏi lỗi kỹ thuật (`agent.error`) để nơi gọi kết thúc lượt sạch,
    giải phóng `BUSY`, không gửi tin fallback cho khách, không phát cảnh báo
    lỗi giả và không kích hoạt retry ở hộp thư bền.
    """

    def __init__(self, ly_do: str, *, diem: str = "", chi_phi_da_tieu: float = 0.0) -> None:
        super().__init__(ly_do)
        self.ly_do = ly_do
        self.diem = diem
        self.chi_phi_da_tieu = chi_phi_da_tieu


def _uuid_hoac_none(gia_tri: Any) -> UUID | None:
    if isinstance(gia_tri, UUID):
        return gia_tri
    try:
        return UUID(str(gia_tri)) if gia_tri else None
    except (TypeError, ValueError):
        return None


async def kiem_tra_tiep_tuc_luot(
    *, diem: str = "", conversation_id: Any = None
) -> KetQua:
    """
    Kiểm tra lại quyền hoạt động AI (nguồn PostgreSQL) tại các chốt giữa và cuối lượt.

    Kiểm đủ cả 3 cấp kiểm soát từ PostgreSQL:
    1. Công tắc AI toàn cục (`cau_hinh_agent.enabled`).
    2. Trạng thái hội thoại (`conversations.mode = 'human'`, `status = 'escalated'`,
       `state IN ('resolved', 'closed')` — nhân viên đã tiếp quản hoặc giải quyết).
    3. Công tắc AI theo tài khoản kênh (`channel_accounts.agent_bat`).

    - Phòng thử (`thu_nghiem.dang_thu.get() == True`) luôn được đi qua để tách
      biệt khỏi công tắc AI vận hành.
    - Lỗi đọc cấu hình hoặc trạng thái hội thoại từ CSDL -> hỏng-đóng, không
      dùng trạng thái cũ trong RAM để khởi tạo thêm hành động AI.
    """
    from agent.ai_agent.observability import luot_ai
    from agent.evaluation import thu_nghiem

    if thu_nghiem.dang_thu.get():
        return KetQua(True)

    if runtime.co_nguon_csdl():
        try:
            await runtime.dong_bo()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "agent_bat: không đọc được trạng thái hoạt động AI tại chốt %s "
                "(%s: %s) — dừng lượt AI hiện tại",
                diem or "giua_luot", type(exc).__name__, exc,
            )
            return KetQua(
                False,
                "Không đọc được trạng thái hoạt động AI từ cơ sở dữ liệu — dừng lượt AI hiện tại",
            )

    if not runtime.enabled():
        return KetQua(False, "Công tắc ngắt toàn hệ thống đang bật")

    cid = _uuid_hoac_none(conversation_id)
    if cid is None:
        luot = luot_ai.hien_tai()
        if luot:
            cid = _uuid_hoac_none(luot.get("hoi_thoai_id"))

    if cid is not None and getattr(db, "_pool", None) is not None:
        try:
            dong = await db.fetchrow(
                "SELECT c.mode, c.status, c.state, ca.agent_bat, ca.display_name "
                "FROM conversations c "
                "LEFT JOIN channel_accounts ca ON ca.id = c.account_id "
                "WHERE c.id = $1",
                cid,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "agent_bat: không đọc được trạng thái hội thoại %s tại chốt %s "
                "(%s: %s) — dừng lượt AI hiện tại",
                cid, diem or "giua_luot", type(exc).__name__, exc,
            )
            return KetQua(
                False,
                "Không đọc được trạng thái hội thoại từ cơ sở dữ liệu — dừng lượt AI hiện tại",
            )
        if dong is not None:
            if dong.get("mode") == "human" or dong.get("status") == "escalated":
                return KetQua(False, "Nhân viên đã tiếp quản hội thoại — dừng lượt AI hiện tại")
            if dong.get("state") in ("resolved", "closed"):
                return KetQua(False, "Hội thoại đã được giải quyết — dừng lượt AI hiện tại")
            if dong.get("agent_bat") is False:
                ten_kenh = dong.get("display_name") or ""
                return KetQua(
                    False,
                    f"Agent đang TẮT cho kênh “{ten_kenh}” — dừng lượt AI hiện tại",
                )

    return KetQua(True)


async def bao_dam_ai_con_bat(*, diem: str = "", conversation_id: Any = None) -> None:
    """Ném `DungLuotAI` nếu quyền hoạt động AI (toàn cục/kênh/hội thoại) đã bị thu hồi."""
    kq = await kiem_tra_tiep_tuc_luot(diem=diem, conversation_id=conversation_id)
    if not kq.duoc:
        raise DungLuotAI(kq.ly_do, diem=diem)


async def ghi_nhan_dung_luot(
    cid: Any, *, ly_do: str, chi_phi: float = 0.0, diem: str = "",
    dau_vet: dict | None = None,
) -> None:
    """
    Kết thúc sạch một lượt AI bị dừng giữa chừng do tắt AI, tiếp quản hoặc lỗi đọc runtime.

    - Cộng chi phí model đã tiêu (nếu có) và ghi sự kiện `agent.dung_do_tat`.
    - Chỉ báo chuông nội bộ (`thong_bao_noi_bo.bao_ai_chuyen_giao`) khi AI dừng do
      tắt công tắc hoặc lỗi đọc CSDL; khi nhân viên đã tiếp quản hoặc hội thoại đã
      giải quyết thì không bắn chuông thừa và không ghi đè trạng thái hội thoại.
    - Không ném ngoại lệ ra ngoài để hộp thư bền không retry lượt đã dừng.
    - `dau_vet` (bản gọn `dau_vet_ai.tom_tat`) đi kèm dòng nhật ký: lượt dừng
      ở chốt cuối có thể đã gọi công cụ thật — không có nó thì việc AI đã làm
      trong lượt không nối được về lượt (BA-AI-05).
    """
    from contextlib import suppress

    from agent.operations import thong_bao_noi_bo

    if chi_phi > 0:
        with suppress(Exception):
            await db.execute(
                "UPDATE conversations SET cost_usd = cost_usd + $2, updated_at = now() "
                "WHERE id = $1",
                cid, chi_phi,
            )
    with suppress(Exception):
        await db.log_event(
            "agent.dung_do_tat",
            actor="agent",
            ref_id=cid,
            ly_do=ly_do[:300],
            diem=diem,
            cost_usd=chi_phi,
            **({"dau_vet": dau_vet} if dau_vet else {}),
        )
    if "đã tiếp quản" not in ly_do and "đã được giải quyết" not in ly_do:
        await thong_bao_noi_bo.bao_ai_chuyen_giao(
            cid, ly_do=f"Lượt AI dừng giữa chừng: {ly_do}"
        )


async def agent_duoc_tra_loi(
    account_id: Any, conv: dict | None = None,
) -> KetQua:
    """
    Agent có được tự trả lời hội thoại này không.

    `conv` là dòng hội thoại đã đọc sẵn (để không phải truy vấn lại). Truyền
    None thì chỉ kiểm hai nấc đầu.
    """
    # Người đã tiếp quản xét TRƯỚC công tắc toàn cục (`conv` đã đọc sẵn, không
    # hỏi CSDL). Thứ tự này quyết định LÝ DO, và lý do quyết định có báo nhân
    # viên hay không (xu_ly_tin_vao chỉ im khi lý do là "người tiếp quản"):
    # xét công tắc trước thì lúc AI TẮT, mỗi tin khách vào một hội thoại nhân
    # viên đang cầm lại bắn một thông báo "AI chuyển giao" — trong khi AI
    # chẳng chuyển gì, nhân viên đang làm việc bình thường.
    if conv is not None:
        if conv.get("status") == "escalated" or conv.get("mode") == "human":
            return KetQua(False, "Hội thoại này đã do người tiếp quản")

    # PostgreSQL là nguồn chính thức cho trạng thái AI giữa nhiều tiến trình.
    # Đồng bộ cả `enabled` và `mode` ngay ở cửa vào lượt AI; nếu đọc CSDL lỗi
    # thì hỏng-đóng (tạm chuyển nhân viên), tuyệt đối không dùng giá trị
    # `enabled=True` cũ trong RAM để mở lượt AI mới.
    if runtime.co_nguon_csdl():
        try:
            await runtime.dong_bo()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "agent_bat: không đọc được trạng thái hoạt động AI từ CSDL "
                "(%s: %s) — chặn mở lượt AI mới",
                type(exc).__name__, exc,
            )
            return KetQua(
                False,
                "Không đọc được trạng thái hoạt động AI từ cơ sở dữ liệu — tạm chuyển nhân viên",
            )

    if not runtime.enabled():
        return KetQua(False, "Công tắc ngắt toàn hệ thống đang bật")

    from agent import goi_cuoc
    han = goi_cuoc.han_dung()
    if han.het_han and han.trang_thai == "het_han":
        return KetQua(False, f"Gói {goi_cuoc.han_muc().goi} đã hết hạn ngày "
                             f"{han.het_han:%d/%m/%Y} — gia hạn để agent nhận tiếp")

    if conv is not None and conv.get("id") is not None:
        if not await goi_cuoc.con_luot_ai(conv["id"]):
            hm = goi_cuoc.han_muc()
            return KetQua(False, f"Hết lượt hội thoại AI của gói {hm.goi} trong tháng "
                                 f"({hm.hoi_thoai_ai_thang}) — nâng gói để agent nhận tiếp")

    if account_id is not None:
        dong = await db.fetchrow(
            "SELECT agent_bat, display_name, agent_tat_ly_do "
            "FROM channel_accounts WHERE id = $1", account_id)
        # Tài khoản không tìm thấy: KHÔNG cho agent trả lời.
        #
        # Cho qua là mở đường cho một hội thoại trỏ vào tài khoản đã xoá
        # được agent trả lời nhân danh một kênh không còn tồn tại.
        if dong is None:
            return KetQua(False, "Không tìm thấy tài khoản kênh")
        if not dong["agent_bat"]:
            ly_do = dong["agent_tat_ly_do"] or "không ghi lý do"
            return KetQua(
                False,
                f"Agent đang TẮT cho kênh “{dong['display_name']}” ({ly_do})")

    return KetQua(True)

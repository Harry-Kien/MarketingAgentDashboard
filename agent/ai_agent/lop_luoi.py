"""
Tên sáu lớp lưới, mã chuyển người, và hai phép phân loại kết quả công cụ.

Vòng trả lời (`agent.respond`) và bộ dấu vết (`dau_vet_ai`) cùng đọc những
thứ này. Đứng riêng để dấu vết giải thích được lớp nào đã bắt mà không nhập
ngược chính vòng trả lời. Nơi THI HÀNH sáu lớp vẫn là `agent.py`.
"""
from __future__ import annotations

from agent.ai_agent import tools


# ĐO ĐƯỢC 22.09.2026: số lớp lưới được gõ tay ở NĂM chỗ, và chúng không
# khớp nhau. `CLAUDE.md` và `docs/architecture/ky-nang.md` ghi "sáu"; còn
# `docs/architecture/co-so-ly-thuyet.md`, `docs/kien-truc.md` và `docs/thuc-nghiem.md`
# ghi "năm". Tệ hơn con số: bảng trong `co-so-ly-thuyet.md` liệt kê
# `_stalls` như một lớp lưới — nó KHÔNG phải, nó là cú nhắc gọi lại công cụ
# và không hề đặt `luoi_bat` — đồng thời bỏ sót lưới ③ (tin cậy thấp) và
# lưới ⑥ (chẩn đoán y tế trong câu trả lời).
#
# CLAUDE.md dặn "đừng gỡ lớp nào mà không đọc co-so-ly-thuyet.md mục 6",
# rồi chính mục ấy mô tả sai tập hợp cần bảo vệ. Một người tin nó sẽ đi tìm
# `_stalls` để bảo trì và không biết lưới ⑥ tồn tại.
#
# Nên con số thôi không tự gõ nữa: đếm từ đây. Cùng lý do với
# `docs/kien-truc.md` — thứ nào sinh được thì sinh, đừng gõ.
LOP_LUOI: dict[str, str] = {
    # mã `luoi_bat`      -> chặn cách trượt nào
    "tran_hoi_thoai": "Trần chi phí một hội thoại",
    "injection": "Tin khách có dấu hiệu tiêm chỉ dẫn, quét TRƯỚC khi gọi model",
    "tin_cay_thap": "Căn cứ yếu hoặc nguồn mâu thuẫn — soi đoạn tri thức và dữ liệu công cụ lấy được",
    "bat_buoc_chuyen": "CÂU HỎI chạm luật quảng cáo / ranh giới y tế",
    "hua_khong_goi": "Model NÓI sẽ chuyển người nhưng không gọi công cụ",
    "chan_doan_y_te": "CÂU TRẢ LỜI chứa chẩn đoán y tế",
}


# Mã escalate KHÔNG phải lớp lưới: đường chuyển người chạy đúng thiết kế,
# không phải lưới bắt một cú trượt. Tách ra để đếm lưới không lẫn với
# chúng — gộp vào là con số phồng lên mà không ai biết vì sao.
MA_CHUYEN_KHAC: dict[str, str] = {
    "tran_ngay": "Chạm trần chi phí NGÀY (chốt ngân sách, phạm vi toàn cục)",
    "het_vong": "Hết số vòng gọi công cụ cho phép",
    "cong_cu_chuyen_nguoi": "Agent chủ động gọi công cụ chuyển người",
    "cong_cu_yeu_cau": "Công cụ trả về yêu cầu cần người xử lý",
    "dung_bat_thuong": "Model dừng bất thường (chặn an toàn, cắt vì hết token, gọi hàm hỏng)",
    "hua_khong_tra": "Model hứa tra cứu rồi dừng, đã nhắc một lần vẫn không gọi công cụ",
    "hua_giam_gia": "Chặn AI hứa giảm giá / ưu đãi ngoài chính sách (BR-GC-06)",
    "bao_thanh_cong_gia": "Chặn AI thông báo giao dịch hoàn tất khi chưa có bằng chứng xác thực (BR-CROSS-06)",
}


# Tool trả về TÀI LIỆU, không trả về dữ liệu hệ thống. Đoạn tìm được đi
# thẳng vào `passages` và tự nâng độ tin cậy qua điểm khớp của chính nó —
# không cần, và không được, cộng thưởng thêm lần nữa.
_TOOL_TRA_TAI_LIEU = {"tim_kien_thuc"}


def _la_tra_tai_lieu(ten: str) -> bool:
    """
    Công cụ `ten` trả TÀI LIỆU CỬA HÀNG — `tim_kien_thuc` hoặc plugin loại
    `tra_tai_lieu`.

    Plugin `tra_tai_lieu` là `tim_kien_thuc` giới hạn trong một nhóm tài liệu
    (agent/ky_nang/chay.py) — cùng hình dạng kết quả, cùng đường đi. Trước
    bản này chỉ so TÊN `tim_kien_thuc`, nên plugin bị đối xử như công cụ dữ
    liệu ở cả ba chỗ, và hỏng cả ba im lặng:
      · tham số được MỞ che → SĐT thật của khách đi vào API embedding;
      · kết quả bị CHE → hotline của shop thành [SĐT_n] trong mắt model;
      · đoạn tìm được không vào `sources` → câu trả lời mất trích dẫn.
    """
    if ten in _TOOL_TRA_TAI_LIEU:
        return True
    try:
        return tools._loai_cua(ten) == "tra_tai_lieu"
    except Exception:  # noqa: BLE001 — bộ đệm kỹ năng hỏng: coi như công cụ thường
        return False


def _co_du_lieu_that(out) -> bool:
    """
    Kết quả công cụ có mang DỮ LIỆU THẬT không — điều kiện để bật `co_du_lieu`.

    Bản trước bật cờ theo TÊN công cụ: `tra_cuu_san_pham` trả `tim_thay:
    False`, `goi_y_san_pham` trả `so_luong: 0`, công cụ trả `loi` — đều nâng
    độ tin cậy lên 0,8 như thể đã tra ra số liệu. Lưới "tin cậy thấp" vì vậy
    không bao giờ nổ ở đúng lượt agent tra hụt: xanh giả, cùng họ với lỗi đã
    sửa cho `tim_kien_thuc` (xem chú thích `_confidence`).
    """
    if not isinstance(out, dict):
        return bool(out)
    if "loi" in out or out.get("bi_chan"):
        return False
    # Tên khớp NHIỀU món: công cụ chưa chốt món nào (`tim_thay`/`gui_duoc`
    # False) nhưng trả ứng viên kèm giá đọc từ danh mục. Đó là số liệu thật —
    # agent hỏi lại "loại A giá X hay loại B giá Y" là đọc đúng từ đây. Coi là
    # tra hụt thì câu hỏi giá nào trúng hai món cũng chuyển người. Ứng viên
    # chỉ có TÊN thì chưa có con số nào để nói, nên không tính.
    ung_vien = out.get("ung_vien")
    if isinstance(ung_vien, list) and any(
            isinstance(u, dict) and u.get("gia") is not None for u in ung_vien):
        return True
    if out.get("tim_thay") is False:
        return False
    if out.get("so_luong") == 0:
        return False
    # Gửi ảnh hụt không mang số liệu nào — chỉ có lý do không gửi được.
    # KHÔNG làm vậy với `tao_duoc: False`: lý do không lên được đơn ("hết
    # hàng", "thiếu số điện thoại") chính là dữ liệu hệ thống mà agent phải
    # nói lại cho khách; coi nó là "tra hụt" thì agent chuyển người ngay ở
    # bước hỏi nốt thông tin đặt hàng.
    if out.get("gui_duoc") is False:
        return False
    return True

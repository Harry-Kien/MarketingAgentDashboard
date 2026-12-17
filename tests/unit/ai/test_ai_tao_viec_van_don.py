"""
GAP-17-02: AI tạo công việc và tạo vận đơn (mục 14.3, 17.5) — phần KHÔNG cần CSDL.

Mỗi test canh một cách hai hành động mới có thể trượt mà không ai biết: công
cụ có trong TOOLS mà không qua chốt ủy quyền, hành động đặt được "Có phê
duyệt" mà nút Duyệt không có đường thi hành, phòng thử gọi hãng thật, việc
AI tạo bị Resolve đóng hộ, yêu cầu huỷ đơn ghi đè lên việc AI vừa tạo.

Đường đi thật trên Postgres: tests/integration/ai/test_ai_tao_viec_van_don_csdl.py.
"""
from __future__ import annotations

import asyncio
import inspect
import re
import uuid

import pytest

from agent.config import ROOT
from agent.ai_agent import ai_cong_viec, ai_van_don, tools, uy_quyen
from agent.evaluation import thu_nghiem


def chay(coro):
    return asyncio.run(coro)


def _mo_ta(ten: str) -> str:
    return next(t for t in tools.TOOLS if t["name"] == ten)["description"]


# ══ 1 · Danh mục ủy quyền ═════════════════════════════════════════════════

@pytest.mark.parametrize("ma,quyen", [("tao_van_don", "don.sua"),
                                      ("tao_cong_viec", "cong_viec.sua")])
def test_hai_hanh_dong_da_duoc_ho_tro_mac_dinh_tu_dong(ma, quyen):
    """Bảng 17.5: tạo vận đơn hợp lệ và tạo công việc là nghiệp vụ thường — Tự động."""
    hd = uy_quyen.DANH_MUC[ma]
    assert hd.ho_tro and hd.cau_hinh_duoc and hd.mac_dinh == "tu_dong"
    assert hd.quyen_thi_hanh == quyen, "duyệt không được là đường vòng quanh quyền làm tay"
    assert set(hd.muc_cho_phep) == set(uy_quyen.MUC)
    assert uy_quyen.CONG_CU_HANH_DONG[ma] == ma


def test_ba_hanh_dong_17_6_van_chua_ho_tro():
    """Mục 17.6: hoàn tiền / giảm giá / đổi trả ngoài chính sách GIỮ NGUYÊN chuyển nhân viên."""
    for ma in ("hoan_tien", "giam_gia", "doi_tra"):
        assert not uy_quyen.DANH_MUC[ma].ho_tro, ma
        assert ma not in uy_quyen.CONG_CU_HANH_DONG.values()


def test_moi_hanh_dong_duyet_duoc_deu_co_duong_thi_hanh():
    """
    Hành động nào đặt được "Có phê duyệt" (hoặc bị chế độ Gợi ý ép thành đề
    xuất) mà thiếu dòng trong bảng THI_HANH thì nút Duyệt chỉ ra "Không có
    đường thi hành" — đỏ ở đây thay vì đỏ trước mặt người duyệt.
    """
    from agent.api.ai.uy_quyen_ai import THI_HANH

    can = {m for m, hd in uy_quyen.DANH_MUC.items() if hd.ho_tro and hd.cau_hinh_duoc}
    assert can <= set(THI_HANH), can - set(THI_HANH)
    assert set(THI_HANH) <= set(uy_quyen.DANH_MUC), "dòng thi hành cho hành động không tồn tại"


def test_khung_thi_hanh_la_bang_khong_phai_chuoi_if():
    from agent.api.ai import uy_quyen_ai

    src = inspect.getsource(uy_quyen_ai._thi_hanh)
    assert "THI_HANH.get(" in src and 'hanh_dong ==' not in src


def test_ghi_chu_trung_thuc_khong_con_noi_chua_co_cong_cu():
    for ma in ("tao_van_don", "tao_cong_viec"):
        g = uy_quyen.DANH_MUC[ma].ghi_chu
        assert "chưa có công cụ" not in g and "không tự tạo việc rời" not in g
    assert "bốn chốt" in uy_quyen.DANH_MUC["tao_van_don"].ghi_chu
    assert "14.2" in uy_quyen.DANH_MUC["tao_cong_viec"].ghi_chu


# ══ 2 · Công cụ cho model ═════════════════════════════════════════════════

def test_hai_cong_cu_qua_chot_uy_quyen_va_phong_thu():
    for ten in ("tao_van_don", "tao_cong_viec"):
        assert chay(uy_quyen.phan_loai_cong_cu(ten)) == "hanh_dong"
        assert ten in thu_nghiem.CO_TAC_DUNG_PHU, "phòng thử phải mô phỏng, không ghi"
        assert ten in tools._KHONG_CAN_DANH_MUC


def test_mo_ta_cong_cu_cam_hua_va_noi_khi_nao_khong_dung():
    vd = _mo_ta("tao_van_don")
    assert "KHÔNG nói đã gửi hàng" in vd and "hứa ngày giao" in vd
    assert "đơn đang chờ duyệt" in vd and "không thuộc khách này" in vd
    cv = _mo_ta("tao_cong_viec")
    assert "KHÔNG dùng để chuyển hội thoại" in cv and "chuyen_nhan_vien" in cv
    assert "đã xong" in cv and "TUYỆT ĐỐI" in cv
    for m in (vd, cv):
        assert len(m) < 600, "mô tả công cụ phải ngắn"


def test_phong_thu_khong_goi_hang_va_khong_noi_da_xong():
    vd = chay(thu_nghiem.mo_phong("tao_van_don", {"ma_don": "AS1"}, []))
    assert vd["thu_nghiem"] and vd["da_tao_van_don"] is False and "ma_van_don" not in vd
    cv = chay(thu_nghiem.mo_phong("tao_cong_viec", {"tieu_de": "x"}, []))
    assert cv["thu_nghiem"] and cv["viec_da_xong"] is False


def test_khong_goi_thang_provider_cua_hang():
    """AI đi đúng đường bốn chốt + khoá của nút người bấm, không vòng qua."""
    src = inspect.getsource(ai_van_don)
    assert "tao_van_don_co_khoa(" in src
    assert "provider.tao_van_don" not in src and "get_provider(" not in src


@pytest.mark.parametrize("tieu_de,la", [
    ("Trả lời khách về giá", True),
    ("Chuyển nhân viên tư vấn", True),
    ("Khách cần người hỗ trợ", True),
    ("Gọi lại khách hẹn giờ giao", False),
    ("Kiểm hàng thực tế mã SP1 trên kệ", False),
])
def test_viec_tra_loi_khach_tra_hinh_bi_nhan_ra(tieu_de, la):
    """Mục 14.2: không đổi tên đường "chuyển người sinh việc" rồi đưa nó trở lại."""
    assert ai_cong_viec.la_viec_chuyen_nguoi(tieu_de) is la


@pytest.mark.parametrize("ten,ham", [("tao_van_don", ai_van_don.tao_van_don),
                                     ("tao_cong_viec", ai_cong_viec.tao_cong_viec)])
def test_muc_khong_su_dung_thi_chuyen_nguoi_khong_cham_csdl(monkeypatch, ten, ham):
    su_kien = []

    async def log_event(kind, **kw):
        su_kien.append((kind, kw))

    async def khong_duoc_goi(*a, **k):
        raise AssertionError("mức Không sử dụng không được đọc/ghi CSDL nghiệp vụ")

    from agent import db

    monkeypatch.setattr(db, "log_event", log_event)
    monkeypatch.setattr(db, "fetchrow", khong_duoc_goi)
    monkeypatch.setattr(db, "fetch", khong_duoc_goi)
    quyet = uy_quyen.QuyetDinh(ten, "tu_dong", "khong_su_dung")
    kq = chay(ham({"ma_don": "AS1", "tieu_de": "Gọi lại khách", "mo_ta": "x" * 20},
                  uuid.uuid4(), quyet=quyet))
    assert kq["bi_chan"] and kq["can_chuyen_nhan_vien"]
    assert [k for k, _ in su_kien] == ["ai.hanh_dong.chan"]
    assert su_kien[0][1]["hanh_dong"] == ten


def test_cong_viec_thieu_mo_ta_thi_hoi_lai_khong_bia(monkeypatch):
    quyet = uy_quyen.QuyetDinh("tao_cong_viec", "tu_dong", "tu_dong")
    kq = chay(ai_cong_viec.tao_cong_viec({"tieu_de": "Gọi lại khách", "mo_ta": "gọi"},
                                         uuid.uuid4(), quyet=quyet))
    assert kq["da_tao_viec"] is False and "Không tự bịa" in kq["ghi_chu"]


# ══ 3 · Việc AI tạo không lẫn vào luật cũ của nguon='agent' ═════════════════

def _mig() -> str:
    return (ROOT / "agent/migrations/versions/0071_ai_tao_viec.sql").read_text(encoding="utf-8")


def test_migration_0071_tach_viec_ai_khoi_chi_muc_mot_viec():
    sql = _mig()
    assert "ADD COLUMN IF NOT EXISTS ai_chu_dong BOOLEAN NOT NULL DEFAULT false" in sql
    assert re.search(r"idx_cong_viec_agent_mot_viec\s+ON cong_viec \(conversation_id\)\s+"
                     r"WHERE nguon = 'agent' AND NOT ai_chu_dong AND trang_thai IN", sql)
    assert re.search(r"idx_cong_viec_ai_mot_tieu_de\s+ON cong_viec \(conversation_id, "
                     r"lower\(tieu_de\)\)\s+WHERE ai_chu_dong AND trang_thai IN", sql)


def test_cot_moi_chi_nam_trong_migration_khong_trong_schema():
    sql = (ROOT / "agent/schema.sql").read_text(encoding="utf-8")
    assert "ai_chu_dong" not in sql


def test_upsert_viec_huy_don_dung_dung_vi_tu_chi_muc_moi():
    """Vị từ ON CONFLICT lệch chỉ mục một-phần là Postgres không suy ra được — câu lệnh nổ."""
    from agent.operations import cong_viec

    src = inspect.getsource(cong_viec.tao_tu_yeu_cau_xu_ly_don)
    assert "WHERE nguon = 'agent' AND NOT ai_chu_dong" in src


def test_resolve_khong_dong_ho_va_bi_chan_boi_viec_ai():
    from agent.omnichannel.handover import giai_quyet

    assert "NOT ai_chu_dong" in inspect.getsource(giai_quyet.dong_viec_tu_sinh)
    assert "AND NOT ai_chu_dong)" in inspect.getsource(giai_quyet.kiem_tra_dieu_kien_resolve)


# ══ 4 · Một bản khoá cho nút người bấm và công cụ AI ═══════════════════════

def test_khoa_tao_van_don_dung_chung():
    from agent.api.commerce import don_kho
    from agent.shipping import service

    src = inspect.getsource(service.tao_van_don_co_khoa)
    assert "pg_try_advisory_lock" in src and "pg_advisory_unlock" in src
    assert src.index("pg_advisory_unlock") > src.index("tao_van_don_cho_don(")
    assert "tao_van_don_co_khoa(" in inspect.getsource(don_kho.tao_van_don)
    assert don_kho.HANG_THAT is service.HANG_THAT and "mock" not in service.HANG_THAT

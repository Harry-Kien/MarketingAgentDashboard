"""
Đèn "Đang chạy" ở đầu dashboard không được xanh khi AI chưa có khoá.

Trước đây đèn chỉ vẽ `runtime.enabled` — công tắc ngắt khẩn cấp. Cửa hàng mới
dựng, chưa nhập khoá model nào, vẫn thấy chấm xanh "Đang chạy" trong khi agent
không trả lời được một tin nào: mọi tin khách rơi vào chuyển người. Xanh giả
ở đúng chỗ người ta nhìn đầu tiên.

Phép kiểm ở đây KHÔNG gọi mạng: nó chỉ bắt "thiếu khoá / thiếu dự án", không
bắt "khoá sai" (việc ấy là của nút Kiểm tra và `san_sang`).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from agent import cau_hinh_dong as cd
from agent.ai_agent import llm
from agent.config import settings
from tests.node_tam import chay_node

ROOT = Path(__file__).resolve().parents[3]
NEN = (ROOT / "dashboard/src/nen/01-nen.js").read_text(encoding="utf-8")
VAN_HANH = (ROOT / "dashboard/src/van-hanh/02-van-hanh.js").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard/app.css").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    cu = dict(cd._gia_tri)
    cd._gia_tri.clear()
    monkeypatch.setattr(settings, "gcp_project_id", "")
    for ten in ("gemini_api_key", "anthropic_api_key", "openai_api_key"):
        if hasattr(settings, ten):
            monkeypatch.setattr(settings, ten, "")
    yield
    cd._gia_tri.clear()
    cd._gia_tri.update(cu)


@pytest.mark.parametrize("nha, khoa", [
    ("gemini_api", "GEMINI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"), ("openai", "OPENAI_API_KEY"),
])
def test_nha_cung_cap_can_khoa_ma_chua_co_thi_noi_ten_khoa(nha, khoa):
    cd._gia_tri["LLM_PROVIDER"] = nha

    assert khoa in llm.thieu_cau_hinh()

    cd._gia_tri[khoa] = "khoa-bia"
    assert llm.thieu_cau_hinh() == ""


@pytest.mark.parametrize("du_an", ["", "your-gcp-project-id"])
def test_vertex_chua_co_du_an_that_thi_noi_ten_bien(monkeypatch, du_an):
    cd._gia_tri["LLM_PROVIDER"] = "gemini"
    monkeypatch.setattr(settings, "gcp_project_id", du_an)

    assert "GCP_PROJECT_ID" in llm.thieu_cau_hinh()

    monkeypatch.setattr(settings, "gcp_project_id", "du-an-that")
    assert llm.thieu_cau_hinh() == ""


def test_overview_mang_tin_hieu_ai_thieu_gi():
    nguon = (ROOT / "agent/operations/tong_quan.py").read_text(encoding="utf-8")
    assert '"ai_thieu": llm.thieu_cau_hinh()' in nguon


def _nhan(rt: dict, thieu: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("máy không có node")
    m = re.search(r"function nhanDenAi\(.*?\n\}\n", NEN, re.S)
    assert m, "01-nen.js không có hàm thuần nhanDenAi()"
    ma = m.group(0) + f"\nconsole.log(JSON.stringify(nhanDenAi({json.dumps(rt)}, {json.dumps(thieu)})));"
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_den_xanh_chi_khi_bat_VA_du_cau_hinh():
    assert _nhan({"enabled": True}, "") == {"chu": "Đang chạy", "lop": "", "goi_y": ""}


def test_bat_ma_thieu_khoa_thi_den_vang_va_noi_thieu_gi():
    kq = _nhan({"enabled": True}, "Chưa có GEMINI_API_KEY")

    assert kq["chu"] == "AI chưa cấu hình" and kq["lop"] == "is-thieu"
    assert "GEMINI_API_KEY" in kq["goi_y"]


def test_da_ngat_thi_van_la_da_ngat_du_thieu_khoa():
    """Ngắt khẩn cấp là việc người vận hành CHỦ ĐỘNG làm — không được bị che."""
    assert _nhan({"enabled": False}, "Chưa có GEMINI_API_KEY")["chu"] == "Đã ngắt"
    assert _nhan({"enabled": False}, "")["lop"] == "is-off"


def test_dashboard_noi_tin_hieu_vao_den():
    ap = NEN[NEN.index("function applyRuntime("):]
    ap = ap[:ap.index("\n}\n")]
    assert "nhanDenAi(rt, state.aiThieu" in ap
    assert '"is-thieu"' in ap and "sw.title" in ap
    # Nhận tín hiệu TRƯỚC khi vẽ đèn, không thì lượt vẽ đầu luôn xanh.
    tai = VAN_HANH[VAN_HANH.index("async function loadOverview("):]
    assert tai.index("state.aiThieu = ") < tai.index("applyRuntime(o.runtime)")


def test_den_vang_co_kieu_rieng():
    assert ".killswitch.is-thieu" in CSS
    assert ".killswitch.is-thieu .killswitch__lamp" in CSS

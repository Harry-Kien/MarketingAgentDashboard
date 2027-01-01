"""Diễn tập SaaS: CI phải chạy nó, và nó không được đụng máy đang có cửa hàng."""
from __future__ import annotations

from pathlib import Path

from scripts.development import dien_tap_saas as dt

GOC = Path(__file__).resolve().parents[3]


def test_ci_chay_dien_tap():
    ci = (GOC / ".github" / "workflows" / "kiem-thu.yml").read_text(encoding="utf-8")
    assert "python -m scripts.development.dien_tap_saas" in ci


def test_may_da_co_cua_hang_thi_dung_va_khong_xoa_gi(tmp_path, monkeypatch):
    (tmp_path / ".env.nen").write_text("POSTGRES_MAT_KHAU=that\n", encoding="utf-8")
    monkeypatch.setattr(dt.ch, "TRIEN_KHAI", tmp_path)

    def cam(*a, **k):
        raise AssertionError("không được chạy lệnh nào")
    monkeypatch.setattr(dt.subprocess, "run", cam)
    monkeypatch.setattr(dt, "don", cam)
    assert dt.main() == 2
    assert (tmp_path / ".env.nen").exists()


def test_con_container_cung_ten_cung_dung(tmp_path, monkeypatch):
    monkeypatch.setattr(dt.ch, "TRIEN_KHAI", tmp_path)
    monkeypatch.setattr(dt.ch, "THU_MUC", tmp_path / "cua_hang")
    monkeypatch.setattr(dt, "lenh", lambda *a, **k: "cskh-postgres\n" if "ps" in a else "")
    monkeypatch.setattr(dt, "don", lambda: (_ for _ in ()).throw(AssertionError("đã dọn")))
    assert dt.main() == 2



def _cong_caddy(moi_truong: dict[str, str]) -> list[str]:
    import yaml
    cac = yaml.safe_load((GOC / "trien_khai" / "docker-compose.nen.yml").read_text(
        encoding="utf-8"))["services"]["caddy"]["ports"]
    return [c.replace("${CADDY_NGHE:-}", moi_truong.get("CADDY_NGHE", "")) for c in cac]


def test_may_that_caddy_nghe_moi_dia_chi():
    """Biến chỉ dành cho diễn tập: không đặt thì khách ngoài Internet vẫn vào được."""
    assert _cong_caddy({}) == ["80:80", "443:443"]


def test_dien_tap_chi_nghe_127_0_0_1(monkeypatch):
    """Máy CI của GitHub có dịch vụ giữ sẵn 127.0.0.2:443 (26.12.2026): nghe mọi
    địa chỉ thì Caddy không lên được, và CI đỏ tuỳ gặp máy nào."""
    monkeypatch.delenv("CADDY_NGHE", raising=False)
    monkeypatch.setattr(dt, "may_dang_co_cua_hang", lambda: "")
    monkeypatch.setattr(dt, "don", lambda: None)
    thay = {}
    monkeypatch.setattr(dt, "dien_tap", lambda: thay.update(dt.os.environ))
    assert dt.main() == 0
    assert _cong_caddy(thay) == ["127.0.0.1:80:80", "127.0.0.1:443:443"]


def test_dien_tap_du_moi_kenh_khach_nhan_tin():
    """Thêm một kênh mới mà quên diễn tập thì CI vẫn xanh trong khi kênh ấy chưa từng chạy thật."""
    from agent.omnichannel.accounts.accounts import Channel
    from scripts.development.dien_tap_kenh import KENH

    # Zalo cá nhân: cần điện thoại quét QR, không máy nào giả được.
    ngoai_le = {"zalo_personal", "webchat"}
    can = {c.value for c in Channel if not c.name.startswith("LEGACY_")} - ngoai_le
    assert {k.ten for k in KENH} == can


def test_ci_chay_bo_cai_vps():
    ci = (GOC / ".github" / "workflows" / "kiem-thu.yml").read_text(encoding="utf-8")
    assert "bash /srv/cskh/trien_khai/cai_vps.sh" in ci

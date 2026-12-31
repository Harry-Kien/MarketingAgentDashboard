"""
Người canh phải thấy sidecar Zalo chết, không chỉ thấy app chết.

LỖI THẬT, ĐO ĐƯỢC 08.09.2026
---------------------------
Sidecar chết một mình. App vẫn trả `healthz` 200, nên `_song()` nói "sống"
và người canh không làm gì suốt cả quãng ấy. Không tin báo động nào. Chỉ
phát hiện khi có người chạy `san_sang` bằng tay.

Hậu quả nặng hơn vẻ ngoài của nó: chưa có HTTPS công khai nên Zalo cá nhân
là kênh DUY NHẤT còn nhận được tin khách. Sidecar chết là hệ thống không
nhận tin từ đâu cả, trong khi mọi đèn trên dashboard vẫn xanh.

`dung_lai()` vốn đã có bước sidecar — nó chỉ không bao giờ chạy, vì cửa
vào là "app chết". Sửa ở chỗ PHÁT HIỆN, không phải chỗ dựng lại.

VÌ SAO BẬT RIÊNG SIDECAR, KHÔNG DỰNG LẠI CẢ CHUỖI
-------------------------------------------------
`dung_lai()` tắt và bật lại app. App đang phục vụ tốt mà bị tắt vì sidecar
chết là tự gây ra một khoảng chết thứ hai để chữa khoảng chết thứ nhất.

VÌ SAO ĐỌC CẤU HÌNH CHỨ KHÔNG HỎI CSDL
--------------------------------------
Máy không dùng Zalo cá nhân thì sidecar không chạy là ĐÚNG, nên phải biết
có dùng hay không. Bản nháp đầu hỏi bảng `channel_accounts` — đúng hơn về
ngữ nghĩa, nhưng làm người canh chết chung với thứ nó đang canh, vì
Postgres sập là lúc nó cần chạy nhất. `test_nguoi_canh_ngoai_khong_dung_csdl`
bắt được ngay bộ test đầy đủ đầu tiên.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.maintenance import canh_gac_ngoai as cg  # noqa: E402


def _gia(monkeypatch, *, app_song=True, sidecar_song=True, can_sidecar=True,
         bat_duoc=True) -> dict:
    """Dựng một vòng canh giả và ghi lại nó đã làm gì."""
    da_lam: dict = {"bat_sidecar": 0, "dung_lai": 0, "bao": []}

    monkeypatch.setattr(cg, "_song", lambda: (app_song, "HTTP 200" if app_song else "chết"))
    monkeypatch.setattr(cg, "_sidecar_song", lambda: sidecar_song)
    monkeypatch.setattr(cg, "_can_sidecar", lambda: can_sidecar)

    def bat():
        da_lam["bat_sidecar"] += 1
        return bat_duoc, "vừa bật" if bat_duoc else "không lên"

    def dung():
        da_lam["dung_lai"] += 1
        return True, "xong"

    monkeypatch.setattr(cg, "_bat_sidecar", bat)
    monkeypatch.setattr(cg, "dung_lai", dung)
    monkeypatch.setattr(cg, "_bao", lambda muc, ct: da_lam["bao"].append((muc, ct)))
    monkeypatch.setattr(cg, "_doc_truoc", dict)
    monkeypatch.setattr(cg, "_ghi", lambda t: None)
    # Các nhánh ngoài miền sidecar có thể sửa .env, khởi động Docker,
    # gửi báo động thật và phục hồi DB; test này không được gọi chúng.
    monkeypatch.setattr(cg, "_lo_cong_khai", lambda: None)
    monkeypatch.setattr(cg, "_lo_thu_phuc_hoi", lambda: None)
    monkeypatch.setattr(cg, "ping_con_song", lambda song: "đã cô lập")
    return da_lam


def test_sidecar_chet_mot_minh_thi_bat_lai(monkeypatch):
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=False)
    cg.main()
    assert da_lam["bat_sidecar"] == 1, "sidecar chết mà người canh đứng nhìn"


def test_bat_sidecar_khong_dung_lai_ca_chuoi(monkeypatch):
    """App đang phục vụ tốt không được tắt để chữa sidecar."""
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=False)
    cg.main()
    assert da_lam["dung_lai"] == 0


def test_bat_lai_xong_thi_bao_cho_nguoi(monkeypatch):
    """Tự chữa trong im lặng thì không ai biết nó hay chết ở đâu."""
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=False)
    cg.main()
    assert any("sidecar" in ct.lower() for _, ct in da_lam["bao"])


def test_bat_khong_len_thi_bao_hong(monkeypatch):
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=False, bat_duoc=False)
    cg.main()
    assert any(muc == "hong" for muc, _ in da_lam["bao"])


def test_khong_dung_zalo_ca_nhan_thi_khong_dung_toi(monkeypatch):
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=False, can_sidecar=False)
    cg.main()
    assert da_lam["bat_sidecar"] == 0 and da_lam["bao"] == []


def test_ca_hai_song_thi_khong_lam_gi(monkeypatch):
    da_lam = _gia(monkeypatch, app_song=True, sidecar_song=True)
    cg.main()
    assert da_lam["bat_sidecar"] == 0 and da_lam["dung_lai"] == 0


def test_app_chet_thi_di_duong_cu_khong_bat_rieng_sidecar(monkeypatch):
    """
    App chết thì `dung_lai()` đã dựng cả bốn bước, trong đó có sidecar.
    Bật riêng thêm một lần nữa là chạy hai tiến trình sidecar tranh cổng.
    """
    da_lam = _gia(monkeypatch, app_song=False, sidecar_song=False)
    cg.main()
    assert da_lam["bat_sidecar"] == 0


def test_khong_cau_hinh_sidecar_thi_coi_nhu_khong_can(monkeypatch):
    """
    `zalo_sidecar_secret` rỗng nghĩa là sidecar chưa từng được cấu hình:
    nó không chạy là ĐÚNG, và báo động ở đó là đỏ vĩnh viễn.
    """
    monkeypatch.setattr(cg.settings, "zalo_sidecar_secret", "")
    assert cg._can_sidecar() is False
    monkeypatch.setattr(cg.settings, "zalo_sidecar_secret", "x" * 32)
    assert cg._can_sidecar() is True


def test_nguoi_canh_van_khong_dung_csdl():
    """
    Bản nháp đầu của `_can_sidecar` hỏi bảng `channel_accounts`. Đúng hơn
    về ngữ nghĩa, nhưng làm người canh chết chung với thứ nó đang canh —
    Postgres sập là lúc nó cần chạy nhất. Test cũ đã bắt được; giữ ca này
    ngay cạnh mã sidecar để lần sau không ai thêm lại.
    """
    src = (ROOT / 'scripts/maintenance/canh_gac_ngoai.py').read_text(encoding="utf-8")
    for cam in ("from agent import db", "agent.db", "import asyncpg"):
        assert cam not in src, cam


def test_sidecar_bat_lai_toi_da_ba_lan_moi_gio_roi_bo_cuoc():
    from datetime import datetime, timedelta, timezone

    t0 = datetime(2026, 12, 14, 16, 0, tzinfo=timezone(timedelta(hours=7)))
    tt = cg.doc_trang_thai("")
    for i in range(3):
        tt, viec = cg.quyet_dinh_sidecar(tt, song=False, bay_gio=t0 + timedelta(minutes=5 * i))
        assert viec == "bat_lai", i
    tt, viec = cg.quyet_dinh_sidecar(tt, song=False, bay_gio=t0 + timedelta(minutes=15))
    assert viec == "bo_cuoc" and tt["sidecar_bo_cuoc"] is True
    # Lần sau vẫn hỏng: im lặng không spam.
    tt, viec = cg.quyet_dinh_sidecar(tt, song=False, bay_gio=t0 + timedelta(minutes=20))
    assert viec is None
    # Sống lại: reset cờ bỏ cuộc.
    tt, viec = cg.quyet_dinh_sidecar(tt, song=True, bay_gio=t0 + timedelta(minutes=25))
    assert viec is None and tt["sidecar_bo_cuoc"] is False
    # Quá 1 giờ: được phép thử bật lại tiếp.
    tt, viec = cg.quyet_dinh_sidecar(tt, song=False, bay_gio=t0 + timedelta(minutes=65))
    assert viec == "bat_lai"


def test_chay_sidecar_tim_node_du_path_toi_gian(monkeypatch):
    from scripts.integrations import chay_sidecar_zalo as csz

    monkeypatch.setattr(csz.shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(csz.Path, "is_file", lambda p: str(p) == "/usr/local/bin/node")
    assert csz._tim_node() == "/usr/local/bin/node"


def test_chu_dong_dung_he_thong_watchdog_khong_bat_lai(monkeypatch, tmp_path):
    """Khi `chu_dong_dung=True`, cả `main()` lẫn `quyet_dinh`/`quyet_dinh_sidecar` đều không dựng lại."""
    from datetime import datetime, timedelta, timezone

    tt_tep = tmp_path / ".canh_gac_ngoai"
    monkeypatch.setattr(cg, "TRANG_THAI", tt_tep)
    cg.dat_co_dung(he_thong=True, sidecar=True)

    t0 = datetime(2026, 12, 14, 17, 0, tzinfo=timezone(timedelta(hours=7)))
    tt = cg._doc_truoc()
    assert tt["chu_dong_dung"] is True and tt["sidecar_chu_dong_dung"] is True
    _, viec_app = cg.quyet_dinh(tt, song=False, bay_gio=t0)
    _, viec_sc = cg.quyet_dinh_sidecar(tt, song=False, bay_gio=t0)
    assert viec_app is None and viec_sc is None

    da_goi = {"dung_lai": 0, "bat_sidecar": 0}
    monkeypatch.setattr(cg, "_song", lambda: (False, "down"))
    monkeypatch.setattr(cg, "dung_lai", lambda: (da_goi.__setitem__("dung_lai", 1) or (True, "")))
    monkeypatch.setattr(cg, "_bat_sidecar", lambda: (da_goi.__setitem__("bat_sidecar", 1) or (True, "")))
    assert cg.main() == 0
    assert da_goi == {"dung_lai": 0, "bat_sidecar": 0}


def test_chu_dong_dung_rieng_sidecar_watchdog_ton_trong(monkeypatch, tmp_path):
    """Dừng riêng Sidecar bằng `chay_sidecar_zalo --dung`: App vẫn chạy nhưng Watchdog không bật lại Sidecar."""
    tt_tep = tmp_path / ".canh_gac_ngoai"
    monkeypatch.setattr(cg, "TRANG_THAI", tt_tep)
    cg.dat_co_dung(he_thong=False, sidecar=True)

    da_bat = []
    monkeypatch.setattr(cg, "_can_sidecar", lambda: True)
    monkeypatch.setattr(cg, "_sidecar_song", lambda: False)
    monkeypatch.setattr(cg, "_bat_sidecar", lambda: (da_bat.append(1) or (True, "ok")))
    cg._lo_sidecar()
    assert da_bat == []


def test_ghi_trang_thai_khong_xoa_co_dung_vua_dat_song_song(monkeypatch, tmp_path):
    """Lượt canh gác chạy dở không được ghi đè mất `chu_dong_dung=True` do `--dung` vừa đặt."""
    tt_tep = tmp_path / ".canh_gac_ngoai"
    monkeypatch.setattr(cg, "TRANG_THAI", tt_tep)
    cg.dat_co_dung(he_thong=True, sidecar=True)

    # Mô phỏng lượt canh đọc trạng thái cũ (chu_dong_dung=False) rồi ghi đè sau đó.
    cg._ghi({"trang_thai": "tot", "hong_lien_tiep": 0, "chu_dong_dung": False, "sidecar_chu_dong_dung": False})
    sau = cg._doc_truoc()
    assert sau["chu_dong_dung"] is True and sau["sidecar_chu_dong_dung"] is True


def test_canh_gac_vong_chong_chay_trung_va_don_pid_cu(monkeypatch, tmp_path):
    """Khóa `KHOA_VONG` ngăn sinh Watchdog thứ hai; `canh_gac_dang_chay` tự dọn PID cũ/trùng."""
    from scripts.development import tach_roi

    monkeypatch.setattr(cg, "TRANG_THAI", tmp_path / ".canh_gac_ngoai")
    monkeypatch.setattr(cg, "KHOA_VONG", tmp_path / ".canh_gac_ngoai.lock")
    monkeypatch.setattr(cg, "PID_CANH_GAC", tmp_path / ".canh_gac_ngoai.pid")

    # PID cũ trỏ sang tiến trình khác -> bị dọn, trả None.
    tach_roi.ghi_pid(cg.PID_CANH_GAC, 55555, dau_hieu="scripts.maintenance.canh_gac_ngoai --vong")
    monkeypatch.setattr(tach_roi, "lenh_tien_trinh", lambda _pid: "/bin/sleep 99")
    assert cg.canh_gac_dang_chay() is None
    assert not cg.PID_CANH_GAC.exists()

    # Đang giữ khoá vòng -> gọi `chay_vong()` lần 2 phải thoát 0 ngay, không chạy `main()`.
    da_chay = []
    monkeypatch.setattr(cg, "main", lambda: (da_chay.append(1) or 0))
    with tach_roi.khoa_tep(cg.KHOA_VONG, cho_giay=0.0):
        assert cg.chay_vong(chu_ky=60, toi_da_vong=1) == 0
    assert da_chay == []


def test_dung_sidecar_tu_choi_giet_tien_trinh_khac_tren_cong(monkeypatch, tmp_path):
    """Nếu cổng 3210 bị chiếm bởi tiến trình khác (không phải sidecar Zalo), từ chối dừng nhầm."""
    from scripts.development import tach_roi
    from scripts.integrations import chay_sidecar_zalo as csz

    monkeypatch.setattr(cg, "TRANG_THAI", tmp_path / ".canh_gac_ngoai")
    monkeypatch.setattr(csz, "PID_SIDECAR", tmp_path / ".sidecar_zalo.pid")
    tach_roi.ghi_pid(csz.PID_SIDECAR, 88888, dau_hieu="zalo-personal-sidecar src/server.mjs")

    da_dung = []
    monkeypatch.setattr(tach_roi, "lenh_tien_trinh", lambda _pid: "python -m http.server 3210")
    monkeypatch.setattr(tach_roi, "pid_nghe_cong", lambda _cong: [88888])
    monkeypatch.setattr(tach_roi, "dung_tien_trinh", lambda *a, **kw: (da_dung.append(a) or True))
    monkeypatch.setattr(csz, "_song", lambda _cong, giay=0.5: True)

    ok, mo_ta = csz.dung_sidecar(chu_dong=True)
    assert ok is False and "từ chối dừng nhầm" in mo_ta
    assert da_dung == []
    assert cg._doc_truoc()["sidecar_chu_dong_dung"] is True


def test_khoi_dong_dung_theo_thu_tu_va_khoa_dong_thoi(monkeypatch, tmp_path):
    """`dung_he_thong` đặt cờ dừng TRƯỚC khi tắt Watchdog → Tunnel → Sidecar → App, dưới khoá vòng đời."""
    from scripts.deployment import khoi_dong as k
    from scripts.development import tach_roi
    from scripts.integrations import chay_sidecar_zalo as csz

    thu_tu: list[str] = []
    monkeypatch.setattr(k, "KHOA_VONG_DOI", tmp_path / ".khoi_dong.lock")
    monkeypatch.setattr(k, "PID_APP", tmp_path / ".app.pid")
    monkeypatch.setattr(cg, "TRANG_THAI", tmp_path / ".canh_gac_ngoai")

    def ghi_co(**kw):
        thu_tu.append(f"co:{kw.get('he_thong')}:{kw.get('sidecar')}")
        return {}

    monkeypatch.setattr(cg, "dat_co_dung", ghi_co)
    monkeypatch.setattr(cg, "dung_canh_gac", lambda: (thu_tu.append("watchdog") or (True, "đã dừng")))
    monkeypatch.setattr(k, "_giet_tunnel_cu", lambda: (thu_tu.append("tunnel") or 0))
    monkeypatch.setattr(csz, "dung_sidecar", lambda chu_dong=True: (thu_tu.append("sidecar") or (True, "đã dừng")))
    app_con_song = {"v": True}
    monkeypatch.setattr(k, "_app_song", lambda: app_con_song["v"])
    monkeypatch.setattr(k, "_tat_app", lambda: (thu_tu.append("app"), app_con_song.__setitem__("v", False)))

    ok, _ket = k.dung_he_thong(ca_docker=False)
    assert ok is True
    assert thu_tu == ["co:True:True", "watchdog", "tunnel", "sidecar", "app"]

    # Khi đang có lệnh khác giữ `KHOA_VONG_DOI`, lệnh thứ 2 không được chạy chồng.
    with tach_roi.khoa_tep(k.KHOA_VONG_DOI, cho_giay=0.0):
        monkeypatch.setattr(sys, "argv", ["khoi_dong", "--dung"])
        # Rút gọn thời gian chờ bằng monkeypatch khoa_tep để test nhanh.
        goc_khoa = tach_roi.khoa_tep
        monkeypatch.setattr(tach_roi, "khoa_tep", lambda duong, cho_giay=0.0: goc_khoa(duong, cho_giay=0.0))
        assert k.main() == 1


def test_buoc_docker_bao_ro_huong_dan_tren_macos_va_linux(monkeypatch):
    """Giả lập macOS và Linux khi Docker daemon chưa bật."""
    from scripts.deployment import khoi_dong as k

    monkeypatch.setattr(k, "_docker_song", lambda: False)
    monkeypatch.setattr(k.sys, "platform", "darwin")
    ok_mac, mt_mac = k.buoc_docker()
    assert not ok_mac and "macOS" in mt_mac

    monkeypatch.setattr(k.sys, "platform", "linux")
    ok_lin, mt_lin = k.buoc_docker()
    assert not ok_lin and "systemctl" in mt_lin


def test_buoc_sidecar_bo_qua_gon_khi_chua_cau_hinh_bi_mat(monkeypatch, tmp_path):
    """Máy dev không dùng Zalo cá nhân (ZALO_SIDECAR_SECRET rỗng) không bị báo đỏ."""
    from scripts.deployment import khoi_dong as k

    (tmp_path / ".env").write_text("ZALO_SIDECAR_SECRET=\n", encoding="utf-8")
    monkeypatch.setattr(k, "GOC", tmp_path)
    monkeypatch.setattr(k, "_http_ok", lambda _u, timeout=3.0: False)
    ok, mo_ta = k.buoc_sidecar()
    assert ok is True and "bỏ qua" in mo_ta


def test_buoc_canh_gac_chong_sinh_trung_va_gia_lap_windows(monkeypatch, tmp_path):
    """Gọi nhiều lần không bật trùng Watchdog; nhánh Windows đi qua `python_that()`."""
    from scripts.deployment import khoi_dong as k
    from scripts.development import tach_roi

    monkeypatch.setattr(cg, "TRANG_THAI", tmp_path / ".canh_gac_ngoai")
    monkeypatch.setattr(cg, "PID_CANH_GAC", tmp_path / ".canh_gac_ngoai.pid")
    monkeypatch.setattr(cg, "NHAT_KY", tmp_path / "canh_gac_ngoai.log")

    # Đã có Watchdog hợp lệ -> không gọi tach_roi.bat.
    goi_bat = []
    monkeypatch.setattr(cg, "canh_gac_dang_chay", lambda: 4242)
    monkeypatch.setattr(tach_roi, "bat", lambda *a, **kw: (goi_bat.append(a) or "tách rời"))
    ok, mo_ta = k.buoc_canh_gac(chu_ky=60)
    assert ok is True and "đã chạy sẵn" in mo_ta and goi_bat == []

    # Giả lập Windows khi chưa chạy -> gọi python_that và truyền --vong --chu-ky 60.
    da_bat = {"pid": None}
    monkeypatch.setattr(cg, "dat_co_dung", lambda **_kw: {})
    monkeypatch.setattr(k.os, "name", "nt")
    monkeypatch.setattr(tach_roi, "python_that", lambda _p: ("C:\\Py312\\python.exe", {"__PYVENV_LAUNCHER__": "v"}))
    monkeypatch.setattr(cg, "canh_gac_dang_chay", lambda: da_bat["pid"])

    def bat_gia(lenh, **kw):
        goi_bat.append((lenh, kw))
        da_bat["pid"] = 7777
        return "tách rời (ngoài job của người bật)"

    monkeypatch.setattr(tach_roi, "bat", bat_gia)
    ok2, mo_ta2 = k.buoc_canh_gac(chu_ky=60)
    assert ok2 is True and "7777" in mo_ta2
    assert goi_bat[0][0] == [
        "C:\\Py312\\python.exe", "-u", "-m", "scripts.maintenance.canh_gac_ngoai", "--vong", "--chu-ky", "60"
    ]
    assert goi_bat[0][1]["tep_pid"] == cg.PID_CANH_GAC


def test_tat_app_chi_dung_cong_8000_khong_cham_8011(monkeypatch, tmp_path):
    """`_tat_app` chỉ dừng PID cổng 8000 và bộ lọc dự phòng khóa đúng cổng 8000."""
    from scripts.deployment import khoi_dong as k
    from scripts.development import tach_roi

    monkeypatch.setattr(k, "PID_APP", tmp_path / ".app.pid")
    da_dung: list[int] = []
    monkeypatch.setattr(tach_roi, "pid_nghe_cong", lambda cong: [80001] if cong == 8000 else [80111])
    monkeypatch.setattr(tach_roi, "la_tien_trinh_hop_le", lambda pid, *d: pid == 80001)
    monkeypatch.setattr(tach_roi, "dung_tien_trinh", lambda pid, *d, **kw: (da_dung.append(pid) or True))
    monkeypatch.setattr(k, "_app_song", lambda: False)

    k._tat_app()
    assert da_dung == [80001]

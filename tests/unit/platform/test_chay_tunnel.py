"""
Script bật tunnel phải tránh đúng ba cái bẫy đã dính thật.

BA CHUYỆN ĐÃ XẢY RA TRÊN MÁY ĐANG CHẠY (03.09.2026)

1. Hai `cloudflared` cùng sống. Mỗi lần `tunnel --url` cấp một tên miền
   NGẪU NHIÊN MỚI, nên bật hai lần là có hai tên miền. `.env` giữ một cái,
   Zalo gọi vào cái kia. Đo được: `.env` trỏ `rap-effect-...` đã chết trong
   khi `olive-pty-...` mới là cái đang chạy.

2. `ERR failed to serve tunnel connection ... ip=2606:4700:a8::8` lặp mãi.
   Đó là IPv6 của Cloudflare; nhiều mạng ở Việt Nam không đi IPv6 ổn định.

3. Tên miền đổi mà `.env` giữ cái cũ. Dashboard vẫn dựng URL webhook, Zalo
   vẫn nhận URL ấy — chỉ là không bao giờ gọi tới được. Không lỗi, không
   nhật ký, không ai biết. Đúng kiểu hỏng im lặng.

VÌ SAO SOI BẰNG AST CHỨ KHÔNG `in` CHUỖI

Chính đoạn docstring ở trên có đủ chữ "edge-ip-version", "taskkill",
"PUBLIC_BASE_URL". Quét cả tệp thì test xanh nhờ đọc trúng lời giải thích
của chính nó — xanh giả, đúng cái bẫy đã dính bốn lần trong repo này.
"""
from __future__ import annotations

import ast
import pathlib
from pathlib import Path
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

NGUON = (ROOT / 'scripts/deployment/chay_tunnel.py').read_text(encoding="utf-8")
CAY = ast.parse(NGUON)


def _ham(ten: str) -> ast.FunctionDef:
    for node in ast.walk(CAY):
        if isinstance(node, ast.FunctionDef) and node.name == ten:
            return node
    raise AssertionError(f"không tìm thấy {ten}")


def _than(ten: str) -> str:
    """Thân hàm, ĐÃ BỎ docstring — xem lý do ở cuối phần mô tả tệp."""
    node = _ham(ten)
    lenh = node.body
    if (lenh and isinstance(lenh[0], ast.Expr)
            and isinstance(lenh[0].value, ast.Constant)
            and isinstance(lenh[0].value.value, str)):
        lenh = lenh[1:]
    return "\n".join(ast.unparse(x) for x in lenh)


# ---------------------------------------------------------------
#  Bẫy 1 — không để hai tunnel cùng sống
# ---------------------------------------------------------------

def test_giet_tunnel_cu_TRUOC_khi_bat_cai_moi():
    than = _than("main")
    i_giet = than.find("_giet_tunnel_cu")
    # Bật qua `_bat_tach_roi` (tách khỏi người bật, 25.10.2026) — trước là Popen.
    i_bat = than.find("_bat_tach_roi(")
    assert i_giet != -1, "main không tắt tunnel cũ"
    assert i_bat != -1, "main không bật tunnel nào"
    assert i_giet < i_bat, "tắt tunnel cũ SAU khi bật cái mới là tắt luôn cái mới"


def test_giet_ca_hai_he_dieu_hanh():
    than = _than("_giet_tunnel_cu")
    assert "taskkill" in than, "thiếu nhánh Windows"
    assert "pkill" in than, "thiếu nhánh Linux/macOS"


# ---------------------------------------------------------------
#  Bẫy 2 — ép IPv4
# ---------------------------------------------------------------

def test_ep_IPv4_khi_goi_cloudflared():
    """
    Bỏ cờ này là log lại đầy `ERR ... ip=2606:4700:...` và tunnel rớt liên
    tục — người dùng đã gửi ảnh chụp đúng màn hình đó.
    """
    than = _than("main")
    assert "'--edge-ip-version'" in than and "'4'" in than, (
        "không ép IPv4 — tunnel sẽ rớt trên mạng không đi được IPv6"
    )


# ---------------------------------------------------------------
#  Bẫy 3 — .env phải theo kịp tên miền mới
# ---------------------------------------------------------------

def test_cap_nhat_ca_HAI_bien_moi_truong():
    """
    Sửa một quên một thì dashboard dựng nửa URL đúng nửa URL sai, và cái
    sai không kêu lên bao giờ.
    """
    than = _than("_doi_env")
    for bien in ("PUBLIC_BASE_URL", "WEBHOOK_PUBLIC_URL"):
        assert bien in than, f"_doi_env không cập nhật {bien}"


def test_chi_ghi_env_KHI_da_thong_that():
    """
    Ghi `.env` trước khi kiểm là ghi vào đó một tên miền có thể chết ngay —
    tức tự tay tạo lại đúng cái bẫy số 3.
    """
    than = _than("main")
    i_do = than.find("_thong(")
    i_ghi = than.find("_doi_env(")
    assert i_do != -1 and i_ghi != -1
    assert i_do < i_ghi, "ghi .env trước khi đo được là thông"


# ---------------------------------------------------------------
#  Phép đo phải KIÊN NHẪN
# ---------------------------------------------------------------

def test_do_theo_CUA_SO_THOI_GIAN_chu_khong_theo_so_lan():
    """
    Bản đầu thử 4 lượt cách nhau 2 giây, bắt đầu ngay khi có tên miền. Mạng
    biên Cloudflare cần thêm 20–30 giây nữa mới định tuyến tới, nên lượt nào
    cũng trượt và script kết luận "không thông" cho một tunnel khoẻ mạnh —
    rồi BỎ QUA bước ghi `.env`, để lại đúng cái bẫy số 3.

    Đo được: lượt 1 trượt, lượt 2–4 đều 200.
    """
    node = _ham("kiem_thong")
    mac_dinh = {
        a.arg: d for a, d in zip(
            node.args.args[-len(node.args.defaults):], node.args.defaults,
            strict=True,  # dung do dai theo dinh nghia cua lat cat
        )
    } if node.args.defaults else {}
    assert "han_giay" in mac_dinh, (
        "kiem_thong phải nhận hạn THỜI GIAN, không phải số lần thử"
    )
    han = mac_dinh["han_giay"].value
    assert han >= 45, (
        f"hạn {han}s quá ngắn — tunnel cần 20–30 giây mới định tuyến được"
    )


def test_XOA_DEM_DNS_trong_moi_luot_do():
    """
    Kiên nhẫn thôi KHÔNG cứu được, và đây là chỗ bản thứ hai vẫn sai.

    Tên miền `trycloudflare` vừa cấp xong nên lượt hỏi DNS đầu trả về
    "không có tên miền này", và Windows GHI NHỚ câu trả lời phủ định đó.
    Mọi lượt sau đọc lại bộ nhớ đệm chứ không hỏi ra ngoài nữa — chờ 60
    giây hay 600 giây đều y hệt.

    Đo được: `curl` trượt ở 0,003 giây với mã 6 ("không phân giải được"),
    trong khi `nslookup` cùng lúc trả về đủ bốn địa chỉ. Xoá đệm xong thì
    4/4 lượt đều 200.
    """
    than = _than("kiem_thong")
    assert "_xoa_dem_dns()" in than, (
        "không xoá đệm DNS — mọi lượt đo sau lượt đầu chỉ đọc lại câu trả "
        "lời phủ định đã lưu, và kiên nhẫn thành vô nghĩa"
    )


def test_xoa_dem_DNS_hong_thi_KHONG_lam_chet_script():
    """
    `ipconfig /flushdns` là lệnh phụ trợ. Để nó ném ra là đánh đổi một phép
    đo kém nhạy lấy việc hỏng cả bước bật tunnel.
    """
    than = _than("_xoa_dem_dns")
    assert "except" in than, "không bọc lỗi — lệnh phụ trợ hỏng sẽ giết script"


def test_bao_hong_thi_KHONG_ghi_env():
    """
    Nếu thật sự không thông, ghi `.env` là ghi một tên miền chết đè lên một
    tên miền có thể vẫn đang sống.
    """
    than = _than("main")
    i_do = than.find("_thong(")
    khuc = than[i_do:than.find("_doi_env(")]
    assert "return 1" in khuc, "không có đường thoát khi tunnel không thông"


# ---------------------------------------------------------------
#  Không được im lặng về việc tên miền sẽ đổi lại
# ---------------------------------------------------------------

def test_nhac_dan_lai_webhook():
    """
    `trycloudflare` cấp tên miền mới mỗi lần chạy. Không nhắc thì lần sau
    người ta bật tunnel, thấy "xong", và không hiểu vì sao Zalo im bặt —
    vì không nền tảng nào báo rằng nó đã ngừng gọi được.
    """
    than = _than("main")
    assert "webhook" in than.lower() and "Console" in than, (
        "không nhắc dán lại URL webhook sau khi tên miền đổi"
    )


def test_cloudflared_bat_tach_roi_khong_popen_tran():
    """Popen trần là tunnel chết theo phiên / lượt người canh — Facebook mất chiều nhận."""
    for ham in ("main", "chay_co_dinh"):
        assert "Popen" not in _than(ham), f"{ham} bật cloudflared bằng Popen trần"
        assert "_bat_tach_roi(" in _than(ham), ham
    assert "tach_roi.bat(" in _than("_bat_tach_roi")


# =====================================================================
#  DNS nội bộ mù (từ test_chay_tunnel_dns_noi_bo_mu.py)
# =====================================================================

from scripts.deployment.chay_tunnel import KET_QUA_DNS_NOI_BO_MU, doc_ket_qua_thong  # noqa: E402


def test_goi_duoc_bang_dns_noi_bo_thi_DAT():
    trang, _ = doc_ket_qua_thong(so_lan_ok=2, dns_noi_bo_mu=False, ok_qua_ip=0)
    assert trang == "thong"


def test_dns_noi_bo_mu_ma_goi_qua_IP_duoc_thi_VAN_DAT():
    """
    Ca đã cắn. Tunnel sống, chỉ máy này mù — phải coi là thông và GHI .env.
    """
    trang, ly_do = doc_ket_qua_thong(so_lan_ok=0, dns_noi_bo_mu=True, ok_qua_ip=1)
    assert trang == KET_QUA_DNS_NOI_BO_MU
    # Phải nói rõ bệnh nằm ở resolver của máy, không phải ở tunnel.
    assert "DNS" in ly_do or "phân giải" in ly_do


def test_dns_noi_bo_mu_va_qua_IP_cung_truot_thi_HONG():
    trang, _ = doc_ket_qua_thong(so_lan_ok=0, dns_noi_bo_mu=True, ok_qua_ip=0)
    assert trang == "hong"


def test_phan_giai_duoc_ma_goi_van_truot_thi_HONG():
    """Không được lấy cớ DNS để bỏ qua một tunnel hỏng thật."""
    trang, _ = doc_ket_qua_thong(so_lan_ok=0, dns_noi_bo_mu=False, ok_qua_ip=0)
    assert trang == "hong"


def test_dns_mu_van_GHI_env_va_van_bao_thanh_cong(monkeypatch, tmp_path):
    """
    Khẳng định quan trọng nhất tệp này: hậu quả thật của bản cũ không phải
    một dòng chữ sai, mà là `.env` GIỮ NGUYÊN tên miền đã chết.

    Chạy `main()` với mọi chặng mạng được thay bằng đồ giả, chỉ để xem nó có
    ghi `.env` hay không.
    """
    from scripts.deployment import chay_tunnel as ct

    da_ghi: list[str] = []
    monkeypatch.setattr(ct, "_cloudflared", lambda: "cloudflared")
    monkeypatch.setattr(ct, "_app_song", lambda: True)
    monkeypatch.setattr(ct, "_giet_tunnel_cu", lambda **_k: 0)
    monkeypatch.setattr(ct, "mo_nhat_ky",
                        lambda d, **k: (open(tmp_path / "t.log", "w"), d))
    monkeypatch.setattr(ct.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(ct, "_cho_domain",
                        lambda *a, **k: "https://x.trycloudflare.com")
    monkeypatch.setattr(ct, "kiem_thong",
                        lambda *a, **k: (KET_QUA_DNS_NOI_BO_MU,
                                         "máy này không phân giải được", 1))
    monkeypatch.setattr(ct, "_doi_env", lambda d: da_ghi.append(d))

    ma = ct.main()

    assert da_ghi == ["https://x.trycloudflare.com"], "KHÔNG ghi .env"
    assert ma == 0, "báo thất bại cho một tunnel đang phục vụ được"


def test_tunnel_hong_that_thi_KHONG_ghi_env(monkeypatch, tmp_path):
    """Vế còn lại: đừng ghi một tên miền không ai gọi tới được vào .env."""
    from scripts.deployment import chay_tunnel as ct

    da_ghi: list[str] = []
    monkeypatch.setattr(ct, "_cloudflared", lambda: "cloudflared")
    monkeypatch.setattr(ct, "_app_song", lambda: True)
    monkeypatch.setattr(ct, "_giet_tunnel_cu", lambda **_k: 0)
    monkeypatch.setattr(ct, "mo_nhat_ky",
                        lambda d, **k: (open(tmp_path / "t.log", "w"), d))
    monkeypatch.setattr(ct.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(ct, "_cho_domain",
                        lambda *a, **k: "https://x.trycloudflare.com")
    monkeypatch.setattr(ct, "kiem_thong",
                        lambda *a, **k: ("hong", "không gọi tới được", 0))
    monkeypatch.setattr(ct, "_doi_env", lambda d: da_ghi.append(d))

    assert ct.main() == 1
    assert da_ghi == []


# =====================================================================
#  Nhật ký tunnel không chặn khởi chạy (từ test_chay_tunnel_nhat_ky.py)
# =====================================================================

import pytest


from scripts.deployment.chay_tunnel import mo_nhat_ky  # noqa: E402


def test_mo_duoc_thi_dung_dung_duong_da_cho(tmp_path):
    duong = tmp_path / "tunnel.log"
    f, thuc = mo_nhat_ky(duong)
    try:
        assert thuc == duong
    finally:
        f.close()


def test_file_bi_giu_thi_LUI_SANG_TEN_KHAC_chu_khong_nem(tmp_path):
    """Đúng ca đã cắn: handle của tiến trình vừa bị kill chưa nhả."""
    duong = tmp_path / "tunnel.log"
    da_thu: list[Path] = []

    def mo_gia(p, *a, **k):
        da_thu.append(Path(p))
        if Path(p) == duong:
            raise PermissionError(32, "being used by another process")
        return open(p, *a, **k)

    f, thuc = mo_nhat_ky(duong, mo=mo_gia, cho_giay=0.0)
    try:
        assert thuc != duong, "vẫn cố ghi vào đúng file đang bị giữ"
        assert thuc.parent == duong.parent
        assert duong in da_thu, "chưa thử đường chính lần nào"
    finally:
        f.close()


def test_moi_duong_deu_bi_giu_thi_van_tra_ve_cho_ghi_duoc(tmp_path):
    """
    Cạn đường trong thư mục repo thì vẫn phải chạy tiếp — ghi tạm đâu cũng
    được, miễn là tunnel lên.
    """
    duong = tmp_path / "tunnel.log"

    def mo_gia(p, *a, **k):
        if Path(p).parent == tmp_path:
            raise PermissionError(32, "being used by another process")
        return open(p, *a, **k)

    f, thuc = mo_nhat_ky(duong, mo=mo_gia, cho_giay=0.0)
    try:
        assert thuc.parent != tmp_path
        f.write("thu")
    finally:
        f.close()


def test_khong_con_unlink_truoc_khi_mo():
    """
    `open(..., "w")` đã tự cắt file về rỗng. `unlink` trước đó không thêm gì
    ngoài đúng một cách để hỏng trên Windows.
    """
    nguon = (ROOT / 'scripts/deployment/chay_tunnel.py').read_text(encoding="utf-8")
    assert "NHAT_KY.unlink" not in nguon


def test_giet_tunnel_cu_CHO_tien_trinh_thoat_truoc_khi_di_tiep():
    """
    Kill rồi mở log ngay là canh một cuộc đua với hệ điều hành: `taskkill`
    trả về TRƯỚC khi tiến trình nhả xong handle ghi file.
    """
    from scripts.deployment import chay_tunnel

    da_nghi: list[float] = []

    class _KetQua:
        returncode = 0          # 0 = có tiến trình bị tắt

    n = chay_tunnel._giet_tunnel_cu(
        chay=lambda *a, **k: _KetQua(), nghi=da_nghi.append)

    assert n == 1
    assert da_nghi and da_nghi[0] > 0, "không chờ tiến trình nhả handle"


def test_khong_co_tunnel_nao_thi_khong_cho_vo_ich():
    """Không tắt gì thì không có handle nào để chờ — đừng bắt người dùng đợi."""
    from scripts.deployment import chay_tunnel

    da_nghi: list[float] = []

    class _KetQua:
        returncode = 1          # khác 0 = không tìm thấy tiến trình nào

    n = chay_tunnel._giet_tunnel_cu(
        chay=lambda *a, **k: _KetQua(), nghi=da_nghi.append)

    assert n == 0
    assert da_nghi == []

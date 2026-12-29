"""
Hệ thống đã sẵn sàng chạy với khách THẬT chưa — kiểm bằng máy, không bằng trí nhớ.

    python -m scripts.maintenance.san_sang

VÌ SAO CẦN LỆNH NÀY
-------------------
`docs/deployment/dua-vao-doanh-nghiep.md` liệt kê bảy việc bắt buộc trước khi chạy
thật. Nó là văn xuôi, và văn xuôi thì người ta đọc một lần rồi tin là mình
đã làm.

Đúng chuyện đó đã xảy ra trong chính dự án này: tài liệu ghi "sao lưu:
scripts/maintenance/sao_luu.py" ở cột ĐÃ ĐỦ, trong khi không có lịch nào gọi nó. Và
`CANH_GAC_WEBHOOK` để trống suốt nhiều ngày, nghĩa là toàn bộ hệ thống báo
động ghi vào hư không mà không ai biết.

Một danh sách kiểm mà máy tự chạy được thì không nói dối.

BA MỨC, KHÔNG PHẢI HAI
----------------------
  CHẶN     chạy thật là gây hại: bí mật mặc định, dữ liệu hư cấu
  CẢNH BÁO chạy được nhưng sẽ đau: chưa sao lưu, báo động không tới ai
  ĐỦ       xong

Gộp "chưa lý tưởng" chung với "nguy hiểm" thì danh sách đỏ rực và người ta
bỏ qua cả hai.
"""
from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.config import settings  # noqa: E402

CHAN, CANH_BAO, DU = "CHẶN", "cảnh báo", "đủ"

# Bí mật mặc định trong tài liệu công khai không phải bí mật.
MAU_MAC_DINH = ("doi-chuoi", "thay-doi", "changeme", "password", "secret",
                "thu-nghiem", "admin123", "123456")


def _muc(ten: str, muc: str, ghi: str, sua: str = "") -> dict:
    return {"ten": ten, "muc": muc, "ghi": ghi, "sua": sua}


def trong_silo() -> bool:
    """
    Đang chạy trong container của một cửa hàng (mô hình silo, VPS)?

    Bốn mục dưới đây được viết cho máy chạy tay (Windows, .env là tệp, sao
    lưu và người canh chạy NGAY trên máy). Trong container thì cấu hình là
    biến môi trường, sao lưu và người canh do MẶT PHẲNG ĐIỀU KHIỂN chạy từ
    bên ngoài (`scripts/deployment/cua_hang.py`), cổng chỉ Caddy mở. Đo 24.10.2026:
    chạy nguyên bản trong container ra 5 việc CHẶN, ba trong đó giả — một
    bảng đỏ giả là bảng người ta thôi đọc, và lúc đó mục đỏ THẬT trốn trong
    đám đỏ giả.

    Cờ đặt RÕ trong `.env` của cửa hàng (trien_khai/mau/env.cua_hang), không
    đoán qua `/.dockerenv`: đoán sai là âm thầm bỏ kiểm.
    """
    return os.environ.get("CSKH_SILO") == "1"


def _dau_moc(ten_tep: str) -> dict | None:
    """Dấu mốc mặt phẳng điều khiển ghi vào volume của cửa hàng (JSON có `luc`)."""
    f = ROOT / "data" / ten_tep
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"luc": None, "hong": "tệp dấu mốc không đọc được"}


def _tuoi_gio(luc: str | None) -> float | None:
    from datetime import datetime, timezone

    if not luc:
        return None
    try:
        t = datetime.fromisoformat(luc)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def _cong_mo_ra_ngoai(cong: int) -> bool:
    """
    Cổng có nghe trên mọi giao diện mạng không (0.0.0.0), hay chỉ localhost.

    Thử nối từ địa chỉ LAN của chính máy này: nối được nghĩa là máy khác
    trong cùng mạng cũng nối được.
    """
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except OSError:
        return False
    if ip.startswith("127."):
        return False
    s = socket.socket()
    s.settimeout(0.8)
    try:
        s.connect((ip, cong))
        return True
    except OSError:
        return False
    finally:
        s.close()


def kiem_bi_mat() -> dict:
    """Việc 1 — đổi mọi bí mật mặc định."""
    env = ROOT / ".env"
    if trong_silo() and not env.exists():
        # Container: cấu hình là biến môi trường (env_file của compose).
        dong_env = [f"{k}={v}" for k, v in os.environ.items()]
    elif not env.exists():
        return _muc("Bí mật", CHAN, "chưa có file .env", "cp .env.example .env")
    else:
        dong_env = env.read_text(encoding="utf-8", errors="replace").splitlines()
    xau = []
    for dong in dong_env:
        d = dong.strip()
        if not d or d.startswith("#") or "=" not in d:
            continue
        khoa, gia = d.split("=", 1)
        gia = gia.strip().strip('"').strip("'").lower()
        # Đường dẫn tệp không phải bí mật: `/run/secrets/gcp.json` chứa chữ
        # "secret" và từng bị báo CHẶN oan (24.10.2026) — trong container còn
        # có PATH, HOME... đều là đường dẫn.
        if gia.startswith("/"):
            continue
        if gia and any(m in gia for m in MAU_MAC_DINH):
            xau.append(khoa)      # CHỈ tên khoá, không bao giờ in giá trị
    if xau:
        return _muc("Bí mật", CHAN,
                    f"{len(xau)} khoá còn giá trị mặc định/thử nghiệm: "
                    + ", ".join(xau),
                    "đặt giá trị thật, sinh bằng: python -c "
                    '"import secrets; print(secrets.token_urlsafe(32))"')
    return _muc("Bí mật", DU, "không thấy giá trị mặc định nào")


def kiem_cookie() -> dict:
    """Việc 2 — cookie chỉ đi qua HTTPS."""
    if settings.cookie_bao_mat:
        return _muc("Cookie qua HTTPS", DU, "COOKIE_BAO_MAT=true")
    return _muc(
        "Cookie qua HTTPS", CANH_BAO,
        "COOKIE_BAO_MAT=false — cookie phiên đi ở dạng thường",
        "Chỉ bật SAU khi đã có HTTPS thật. Bật khi còn http://localhost thì "
        "trình duyệt không gửi cookie và không ai đăng nhập được.")


def _dang_chay(cong: int) -> bool:
    s = socket.socket()
    s.settimeout(0.8)
    try:
        s.connect(("127.0.0.1", cong))
        return True
    except OSError:
        return False
    finally:
        s.close()


def kiem_cong() -> dict:
    """
    Việc 3 — đóng cổng không cần mở ra ngoài.

    DỊCH VỤ ĐANG TẮT THÌ KHÔNG KẾT LUẬN LÀ AN TOÀN.
    Bản đầu của hàm này trả "đủ — không cổng nào mở ra LAN" trong khi
    Docker đang tắt. Không có gì để nối thì tất nhiên không nối được, và
    một dấu xanh vì lý do đó tệ hơn không kiểm: nó khiến người ta bật dịch
    vụ lên rồi tưởng đã kiểm rồi.
    """
    if trong_silo():
        # Trong container, app nghe 0.0.0.0 TRONG mạng Docker — thử nối từ
        # IP của container luôn "mở", vô nghĩa. Điều cần canh là compose
        # không publish cổng nào ngoài Caddy; tests/test_trien_khai_cong.py
        # canh điều đó ở mẫu compose.
        return _muc("Cổng ra mạng LAN", DU,
                    "container silo: chỉ Caddy mở 80/443, app/sidecar/Postgres không publish cổng")
    ho = [(3210, "Zalo sidecar"), (5678, "n8n"), (5433, "PostgreSQL"), (8000, "Dashboard")]
    chay = [(c, t) for c, t in ho if _dang_chay(c)]
    if not chay:
        return _muc("Cổng ra mạng LAN", CANH_BAO,
                    "chưa kiểm được — không dịch vụ nào đang chạy",
                    "docker compose up -d rồi chạy lại lệnh này")

    mo = [f"{t} :{c}" for c, t in chay if _cong_mo_ra_ngoai(c)]
    tat = [t for c, t in ho if not _dang_chay(c)]
    ghi_them = f" (chưa kiểm: {', '.join(tat)})" if tat else ""
    if mo:
        return _muc("Cổng ra mạng LAN", CANH_BAO,
                    "cả mạng LAN vào được: " + " · ".join(mo) + ghi_them,
                    "Chỉ cổng của lớp proxy được ra ngoài; còn lại buộc về "
                    "127.0.0.1 trong docker-compose.")
    return _muc("Cổng ra mạng LAN", DU,
                f"{len(chay)} dịch vụ đang chạy, không cổng nào ra LAN" + ghi_them)


async def kiem_tai_khoan() -> dict:
    """Việc 4 — mỗi người một tài khoản."""
    from agent import db
    try:
        await db.init_db()
        r = await db.fetch("SELECT ten_dang_nhap, vai_tro FROM nguoi_dung "
                           "WHERE NOT khoa")
    except Exception as exc:  # noqa: BLE001
        return _muc("Tài khoản", CANH_BAO,
                    f"không hỏi được CSDL ({type(exc).__name__})",
                    "docker compose up -d")
    if not r:
        return _muc("Tài khoản", CHAN, "chưa có tài khoản nào",
                    'python -m scripts.setup.tao_tai_khoan admin "mật khẩu" --quan-tri')
    qt = sum(1 for x in r if x["vai_tro"] == "quan_tri")
    if len(r) == 1:
        return _muc("Tài khoản", CANH_BAO,
                    "chỉ có 1 tài khoản — dùng chung thì nhật ký kiểm toán "
                    "thành vô nghĩa",
                    'python -m scripts.setup.tao_tai_khoan <tên> "mật khẩu"')
    return _muc("Tài khoản", DU, f"{len(r)} tài khoản ({qt} quản trị)")


def doc_sao_luu_silo(sao_luu: dict | None, phuc_hoi: dict | None) -> dict:
    """
    Phần thuần, cho container silo: `sao_luu` / `phuc_hoi` là dấu mốc mặt
    phẳng điều khiển ghi sau MỖI lần `cua_hang sao_luu` / `thu_phuc_hoi`
    THÀNH CÔNG (thất bại thì không ghi — dấu mốc cũ dần lên và mục này đỏ).
    """
    ten = "Sao lưu"
    sua = ("Trên máy chủ: python3 -m scripts.deployment.cua_hang sao_luu --tat-ca (cron 2 giờ sáng, "
           "do trien_khai/cai_vps.sh đặt) rồi python3 -m scripts.deployment.cua_hang thu_phuc_hoi <ma>")
    tuoi = _tuoi_gio((sao_luu or {}).get("luc"))
    if tuoi is None:
        return _muc(ten, CHAN, "chưa có bản sao lưu nào do máy chủ ghi nhận", sua)
    if tuoi > 36:
        return _muc(ten, CANH_BAO, f"bản mới nhất đã {int(tuoi)} giờ — lịch sao lưu đã ngừng?", sua)
    tuoi_ph = _tuoi_gio((phuc_hoi or {}).get("luc"))
    if tuoi_ph is None:
        return _muc(ten, CANH_BAO,
                    f"sao lưu {int(tuoi)} giờ trước, nhưng CHƯA TỪNG thử phục hồi", sua)
    if tuoi_ph > 24 * 31:
        return _muc(ten, CANH_BAO,
                    f"lần thử phục hồi cuối đã {int(tuoi_ph // 24)} ngày", sua)
    return _muc(ten, DU,
                f"sao lưu {int(tuoi)} giờ trước · thử phục hồi được "
                f"{(phuc_hoi or {}).get('so_bang', '?')} bảng, {int(tuoi_ph // 24)} ngày trước")


def kiem_sao_luu() -> dict:
    """Việc 5 — sao lưu tự động, và đã thử phục hồi."""
    if trong_silo():
        # `.sao_luu_ngoai` là tên CŨ (trước 16.11.2026) — vẫn là bằng chứng
        # "có bản sao lưu", nhưng không bao giờ là bằng chứng mã hoá/ngoài máy.
        moc = _dau_moc(DAU_MOC_SAO_LUU)
        return doc_sao_luu_silo(moc if moc is not None else _dau_moc(".sao_luu_ngoai"),
                                _dau_moc(".thu_phuc_hoi"))
    thu_muc = ROOT / "data" / "backup"
    if not thu_muc.exists() or not any(thu_muc.iterdir()):
        return _muc("Sao lưu", CHAN, "chưa có bản sao lưu nào",
                    "python -m scripts.maintenance.sao_luu — rồi đặt Task Scheduler chạy "
                    "hằng ngày, và THỬ PHỤC HỒI một lần")
    # CHỈ bản CSDL. Lấy tệp mới nhất của cả thư mục là xanh giả: tệp tài
    # liệu `knowledge-*` vẫn được ghi mỗi ngày kể cả khi pg_dump hỏng (rà
    # soát 28.10.2026).
    from scripts.maintenance import sao_luu

    ban = sorted(sao_luu.ban_db(thu_muc), key=lambda p: p.stat().st_mtime)
    if not ban:
        return _muc("Sao lưu", CHAN, "có tệp trong data/backup nhưng KHÔNG có bản CSDL nào",
                    "python -m scripts.maintenance.sao_luu — xem dòng 'cơ sở dữ liệu' báo gì")
    from datetime import datetime, timezone
    moi = datetime.fromtimestamp(ban[-1].stat().st_mtime, timezone.utc)
    ngay = (datetime.now(timezone.utc) - moi).days
    return doc_sao_luu_may(len(ban), ngay, _dau_moc(".thu_phuc_hoi"))


def doc_sao_luu_may(so_ban: int, ngay: int, phuc_hoi: dict | None) -> dict:
    """
    Phần thuần, cho máy chạy tay: có bản sao lưu gần đây VÀ đã thử phục hồi
    được trong 31 ngày qua (`python -m scripts.maintenance.sao_luu --thu-phuc-hoi` ghi
    dấu mốc `data/.thu_phuc_hoi` khi ĐẠT) thì mới là đủ.
    """
    if ngay > 2:
        return _muc("Sao lưu", CANH_BAO, f"bản mới nhất đã {ngay} ngày",
                    "đặt lịch chạy hằng ngày")
    tuoi = _tuoi_gio((phuc_hoi or {}).get("luc"))
    if tuoi is None or tuoi > 24 * 31:
        return _muc("Sao lưu", CANH_BAO,
                    f"{so_ban} bản, mới nhất {ngay} ngày trước — "
                    + ("CHƯA TỪNG thử phục hồi" if tuoi is None
                       else f"lần thử phục hồi cuối đã {int(tuoi // 24)} ngày"),
                    "Bản sao lưu chưa phục hồi thử thì chưa phải bản sao lưu. "
                    "Chạy: python -m scripts.maintenance.sao_luu --thu-phuc-hoi")
    return _muc("Sao lưu", DU,
                f"{so_ban} bản, mới nhất {ngay} ngày trước · thử phục hồi được "
                f"{(phuc_hoi or {}).get('so_bang', '?')} bảng, {int(tuoi // 24)} ngày trước")


def doc_ma_hoa_sao_luu(co_mat_khau: bool, ban_moi_ma_hoa: bool | None,
                       co_thu_muc_ngoai: bool, moc_ngoai: dict | None) -> dict:
    """
    Phần thuần: bản sao lưu có mã hoá không, và có bản NGOÀI MÁY không.

    Tách khỏi mục "Sao lưu" ở trên: mục ấy trả lời "có phục hồi được không",
    mục này trả lời "lạc ra ngoài thì có lộ không, và máy hỏng thì còn gì".
    Bản sao lưu chứa ảnh da và số điện thoại khách — dữ liệu nhạy cảm theo
    Luật BVDLCN 91/2025 — nên CẢNH BÁO, không im lặng coi là đủ.
    """
    ten = "Mã hoá + ngoài máy"
    if not co_mat_khau:
        return _muc(ten, CANH_BAO, "bản sao lưu CHƯA mã hoá — có SĐT, địa chỉ, ảnh da của khách",
                    "python -m scripts.setup.sinh_token SAO_LUU_MAT_KHAU, cất một bản mật khẩu "
                    "ngoài máy, rồi đặt SAO_LUU_THU_MUC_NGOAI (USB / thư mục OneDrive)")
    if ban_moi_ma_hoa is False:
        return _muc(ten, CANH_BAO, "đã đặt mật khẩu nhưng bản mới nhất vẫn chưa mã hoá",
                    "chạy python -m scripts.maintenance.sao_luu — hoặc khởi động lại app để vòng sao lưu đọc .env mới")
    if not co_thu_muc_ngoai:
        return _muc(ten, CANH_BAO, "đã mã hoá, nhưng chỉ có MỘT bản, cùng máy",
                    "đặt SAO_LUU_THU_MUC_NGOAI — máy hỏng hay mất là mất cả dữ liệu lẫn bản sao")
    tuoi = _tuoi_gio((moc_ngoai or {}).get("luc"))
    if not (moc_ngoai or {}).get("ok") or tuoi is None or tuoi > 48:
        ly_do = (moc_ngoai or {}).get("ghi") or "chưa chép lần nào"
        return _muc(ten, CANH_BAO, f"bản ngoài máy không tươi: {ly_do}"[:160],
                    "kiểm thư mục SAO_LUU_THU_MUC_NGOAI còn cắm/đồng bộ, rồi chạy python -m scripts.maintenance.sao_luu")
    return _muc(ten, DU, f"mã hoá AES-256-GCM · bản ngoài máy {int(tuoi)} giờ trước")


DAU_MOC_SAO_LUU = ".sao_luu_may_chu"
DAU_MOC_NGOAI_MAY = ".sao_luu_ra_ngoai_may"
DAU_MOC_PING = ".ping_con_song"


def doc_ma_hoa_sao_luu_silo(moc_sao_luu: dict | None, moc_ngoai: dict | None) -> dict:
    """
    Phần thuần, cho container silo: bản sao lưu trên VPS có MÃ HOÁ không, và
    có bản NGOÀI máy chủ không — đọc dấu mốc THẬT mặt phẳng điều khiển ghi.

    Trước 16.11.2026 mục này bị BỎ HẲN trong silo, nên bảng ra ĐỦ cho một
    cửa hàng mà bản sao lưu duy nhất là `pg_dump` rõ nằm cùng máy với CSDL
    (dấu mốc còn tên `.sao_luu_ngoai` — "ngoài" mà không ra ngoài). Xanh giả
    ở đúng chỗ không được giả: máy chủ hỏng là mất cả dữ liệu lẫn bản sao.
    """
    ten = "Mã hoá + ngoài máy"
    sua_ngoai = ("Trên máy chủ: đặt SAO_LUU_THU_MUC_NGOAI (thư mục mount từ nơi khác) hoặc "
                 "SAO_LUU_LENH_NGOAI (vd. rclone) trong trien_khai/.env.nen — docs/deployment/len-vps.md")
    if not moc_sao_luu or not moc_sao_luu.get("ma_hoa"):
        return _muc(ten, CHAN if moc_sao_luu else CANH_BAO,
                    "bản sao lưu trên máy chủ CHƯA mã hoá — có SĐT, địa chỉ, ảnh da của khách"
                    if moc_sao_luu else "chưa có bản sao lưu nào do máy chủ ghi nhận",
                    "Cập nhật mã trên máy chủ (git pull) rồi chạy: python3 -m scripts.deployment.cua_hang "
                    "sao_luu --tat-ca — bản mới sẽ mã hoá bằng SAO_LUU_MAT_KHAU")
    if moc_sao_luu.get("du_lieu") is False:
        return _muc(ten, CANH_BAO,
                    "bản sao lưu THIẾU volume dữ liệu (ảnh khách, tài liệu, danh mục): "
                    + str(moc_sao_luu.get("du_lieu_ghi") or "")[:100],
                    "Trên máy chủ: python3 -m scripts.deployment.cua_hang sao_luu <ma> và đọc dòng 'dữ liệu'")
    tuoi = _tuoi_gio((moc_ngoai or {}).get("luc"))
    if not (moc_ngoai or {}).get("ok") or tuoi is None:
        return _muc(ten, CANH_BAO, "đã mã hoá, nhưng CHƯA từng chép ra ngoài máy chủ — "
                                   "máy chủ hỏng là mất cả dữ liệu lẫn bản sao", sua_ngoai)
    if tuoi > 48:
        return _muc(ten, CANH_BAO, f"bản ngoài máy gần nhất đã {int(tuoi)} giờ — chép ra ngoài đang hỏng?",
                    sua_ngoai + ". Xem /var/log/cskh-sao-luu.log")
    return _muc(ten, DU, f"mã hoá AES-256-GCM · bản ngoài máy {int(tuoi)} giờ trước")


def kiem_ma_hoa_sao_luu() -> dict:
    if trong_silo():
        moc = _dau_moc(DAU_MOC_SAO_LUU)
        if moc is None:
            # Chỉ có dấu mốc tên cũ = bản rõ của mã trước 16.11.2026.
            moc = _dau_moc(".sao_luu_ngoai")
            moc = {**moc, "ma_hoa": False} if moc is not None else None
        return doc_ma_hoa_sao_luu_silo(moc, _dau_moc(DAU_MOC_NGOAI_MAY))

    from scripts.maintenance import sao_luu

    ban = sao_luu.ban_db()
    moi = ban[-1].name.endswith(sao_luu.DUOI_MA_HOA) if ban else None
    if settings.sao_luu_mat_khau and moi and any(
            not p.name.endswith(sao_luu.DUOI_MA_HOA) for p in ban):
        # Bản mới nhất đã mã hoá không có nghĩa là mọi bản đã mã hoá.
        moi = False
    moc = None
    try:
        moc = json.loads(sao_luu.DAU_MOC_NGOAI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return doc_ma_hoa_sao_luu(bool(settings.sao_luu_mat_khau), moi,
                              bool(settings.sao_luu_thu_muc_ngoai.strip()), moc)


def kiem_du_lieu_that() -> dict:
    """Việc 6 và 7 — danh mục, tài liệu và ảnh phải là của doanh nghiệp bạn."""
    thieu = []
    cat = ROOT / "data" / "catalog.json"
    if not cat.exists():
        thieu.append("chưa có data/catalog.json (đang dùng danh mục mẫu)")
    else:
        try:
            d = json.loads(cat.read_text(encoding="utf-8"))
            # CỜ CHUNG, không dò tên thương hiệu.
            #
            # Bản cũ tìm chuỗi "aurora". Nó đúng đúng một lần — với đúng bộ
            # dữ liệu mẫu ban đầu. Ai dựng dữ liệu mẫu mang tên thương hiệu
            # THẬT của mình (chuyện rất hay làm khi tập dùng hệ thống) là
            # phép kiểm báo XANH cho một danh mục vẫn hoàn toàn bịa.
            #
            # Xanh giả nguy hiểm hơn đỏ giả: đỏ giả thì người ta đi kiểm,
            # xanh giả thì không ai kiểm. Nên dấu hiệu phải do người TẠO dữ
            # liệu tự khai, không phải do người kiểm đoán từ cái tên.
            if d.get("du_lieu_mau") is True:
                thieu.append("catalog.json vẫn là DỮ LIỆU MẪU "
                             "(có cờ du_lieu_mau: true)")
            elif "aurora" in str(d.get("thuong_hieu", "")).lower():
                # Giữ lại cho các file cũ chưa có cờ.
                thieu.append("catalog.json vẫn là thương hiệu mẫu cũ")
        except ValueError:
            thieu.append("catalog.json không đọc được")

    tri_thuc = ROOT / "data" / "knowledge"
    if not tri_thuc.exists() or not any(tri_thuc.glob("*.md")):
        thieu.append("chưa có tài liệu thật trong data/knowledge/")
    else:
        # ĐẾM TỆP LÀ CHƯA ĐỦ — PHẢI XEM NÓ NÓI VỀ THƯƠNG HIỆU NÀO.
        #
        # Bản trước chỉ kiểm thư mục có tệp `.md` hay không, nên nó báo
        # XANH cho một kho tri thức toàn tài liệu của thương hiệu MẪU. Đo
        # được thật: sau khi nạp danh mục BLANICA, 12/19 tài liệu vẫn nói
        # về Aurora — và chúng chứa con số cụ thể như "miễn phí vận chuyển
        # từ 500.000đ".
        #
        # Agent trích dẫn nguyên văn những con số đó, KÈM TÊN TÀI LIỆU, và
        # nói với khách rằng đó là chính sách của cửa hàng. Không có gì nổ:
        # tài liệu có thật, trích dẫn đúng, chỉ là của một cửa hàng không
        # tồn tại.
        #
        # Xanh giả ngay trong phép kiểm gác cửa đi vào chạy thật.
        thuong_hieu_that = ""
        if cat.exists():
            try:
                thuong_hieu_that = str(
                    json.loads(cat.read_text(encoding="utf-8"))
                    .get("thuong_hieu", "")
                ).strip()
            except ValueError:
                pass
        if thuong_hieu_that and "aurora" not in thuong_hieu_that.lower():
            con_mau = [
                p.name for p in sorted(tri_thuc.glob("*.md"))
                if "aurora" in p.read_text(
                    encoding="utf-8", errors="replace").lower()
            ]
            if con_mau:
                thieu.append(
                    f"{len(con_mau)}/{len(list(tri_thuc.glob('*.md')))} tài "
                    f"liệu tri thức vẫn nói về thương hiệu MẪU (Aurora) "
                    f"trong khi danh mục là {thuong_hieu_that} — "
                    f"ví dụ: {', '.join(con_mau[:3])}"
                )

    manifest = ROOT / "data" / "products" / "manifest.json"
    if manifest.exists() and "KHÔNG phải ảnh chụp" in manifest.read_text(
            encoding="utf-8", errors="replace"):
        thieu.append("ảnh sản phẩm vẫn là ảnh model sinh, không phải hàng thật")

    if thieu:
        # Gợi ý phải khớp thứ đang thiếu.
        #
        # Bản trước luôn in câu về ẢNH, kể cả khi thứ thiếu là tài liệu tri
        # thức. Người đọc đi sửa ảnh trong khi lỗi nằm ở chỗ khác — một lời
        # khuyên sai chỗ tệ hơn không có lời khuyên nào.
        if any("tri thức" in t for t in thieu):
            sua = (
                "Agent TRÍCH DẪN NGUYÊN VĂN các tài liệu này kèm tên nguồn, "
                "nên chính sách của thương hiệu mẫu sẽ được nói với khách "
                "như chính sách của bạn. Dựng khung: python -m "
                "scripts.data.sinh_kho_tri_thuc --nganh my_pham · "
                "điền xong: python -m scripts.data.ingest data/knowledge"
            )
        else:
            sua = ("Bán hàng bằng ảnh không phải sản phẩm mình bán là quảng "
                   "cáo sai sự thật. Sửa xong chạy: python -m scripts.data.ingest")
        return _muc("Dữ liệu doanh nghiệp", CHAN, " · ".join(thieu), sua)
    return _muc("Dữ liệu doanh nghiệp", DU, "danh mục, tài liệu và ảnh đều là thật")


def doc_ten_trong_prompt(prompt: str, ten_danh_muc: str) -> dict:
    """
    Phần thuần: agent có tự giới thiệu ĐÚNG TÊN cửa hàng không.

    LỖI ĐÃ XẢY RA THẬT (14.09.2026)
    -------------------------------
    `agent/prompts/system.md` viết "nhân viên tư vấn của Aurora Skin" —
    thương hiệu MẪU của repo — trong khi danh mục thật là BLANICA. Agent
    chào khách thật bằng tên một cửa hàng không tồn tại, mỗi lần chào, suốt
    nhiều tuần.

    Không có gì nổ: câu chữ trôi chảy, `docs`, test, eval đều xanh. Mục
    "Dữ liệu doanh nghiệp" ở trên cũng xanh — nó kiểm danh mục, kho tri
    thức và ảnh, còn prompt thì không ai nghĩ tới. Đúng loại xanh giả mà
    CLAUDE.md cảnh báo, và nó nằm ở câu ĐẦU TIÊN khách đọc.

    Giờ prompt mang placeholder `{THUONG_HIEU}`, thay bằng tên từ danh mục
    lúc nạp. Phép kiểm này canh hai chiều: placeholder còn đó, và danh mục
    có tên để điền vào.
    """
    ten = "Tên cửa hàng agent nói"
    if "{THUONG_HIEU}" not in prompt:
        return _muc(
            ten, CHAN,
            "prompt hệ thống GÕ CỨNG tên thương hiệu — agent sẽ nói tên ấy "
            "với mọi khách, kể cả khi danh mục là thương hiệu khác",
            "Đặt lại {THUONG_HIEU} trong agent/prompts/system.md; tên thật "
            "lấy từ trường thuong_hieu của data/catalog.json",
        )
    if not ten_danh_muc or ten_danh_muc == tools_mac_dinh():
        return _muc(
            ten, CANH_BAO,
            f"danh mục chưa khai `thuong_hieu` — agent tự xưng là "
            f"“{tools_mac_dinh()}”",
            "Thêm trường thuong_hieu vào data/catalog.json để agent giới "
            "thiệu đúng tên cửa hàng",
        )
    return _muc(ten, DU, f"agent tự xưng là “{ten_danh_muc}”")


def tools_mac_dinh() -> str:
    from agent.ai_agent import tools

    return tools.TEN_THUONG_HIEU_MAC_DINH


def kiem_ten_trong_prompt() -> dict:
    from agent.ai_agent import tools

    prompt = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    return doc_ten_trong_prompt(prompt, tools.ten_thuong_hieu())


def doc_nguoi_canh(tuoi_phut: float | None) -> dict:
    """
    Phần thuần: `tuoi_phut` là tuổi của file trạng thái người canh bên ngoài
    (`data/.canh_gac_ngoai`), None nếu chưa từng có.

    Người canh chạy mỗi 5 phút và ghi file ấy MỖI lần chạy, kể cả khi mọi
    thứ tốt. File cũ hơn 15 phút nghĩa là chính người canh đã ngừng — task
    bị gỡ, máy vừa đăng nhập lại mà task chưa chạy, hay .bat hỏng. Đó là
    lúc "app chết thì ai dựng lại" không còn ai trả lời, và không gì trên
    dashboard nói ra: dashboard chỉ biết về chính nó.

    Đo được 14.09.2026: máy tắt lúc 09:50, người canh không chạy được khi
    máy tắt (đương nhiên), nhưng sau khi đăng nhập lại cũng không có gì cho
    biết nó đã chạy lại chưa và đã làm gì.
    """
    ten = "Người canh bên ngoài"
    sua = ("Trên VPS: cron `cua_hang kiem --sua` 5 phút một lần (trien_khai/cai_vps.sh "
           "đặt sẵn). Trên máy Windows: task schtasks, xem đầu scripts/maintenance/canh_gac_ngoai.py. "
           "Không có nó, app chết lúc 2 giờ sáng là chết tới sáng") if trong_silo() else (
           "Đăng ký task 5 phút một lần: xem đầu scripts/maintenance/canh_gac_ngoai.py "
           "(schtasks trên Windows, cron trên Linux). Không có nó, app chết "
           "lúc 2 giờ sáng là chết tới sáng")
    if tuoi_phut is None:
        return _muc(ten, CANH_BAO, "chưa từng chạy — không ai dựng lại app khi nó chết", sua)
    if tuoi_phut > 15:
        return _muc(ten, CANH_BAO,
                    f"lần chạy cuối cách đây {int(tuoi_phut)} phút — task đã ngừng?",
                    sua)
    return _muc(ten, DU, f"chạy cách đây {int(tuoi_phut)} phút")


def doc_ghi_don(ghi_don: bool, submit_don: bool) -> dict:
    """
    Phần thuần: đơn chốt xong có sang ERP không, và có giữ chỗ hàng không.

    HAI CÔNG TẮC, BA TRẠNG THÁI, và trạng thái giữa là chỗ dễ tưởng đã
    xong nhất.

    Tắt ghi đơn: ERP không biết gì về đơn nào. Kho nội bộ trừ, kho ERP
    không, và hai bên lệch dần theo từng đơn cho tới lần kiểm kê.

    Bật ghi đơn nhưng chưa submit: đơn sang ERP ở dạng NHÁP. Nhìn thấy
    được trong danh sách, nên mọi dấu hiệu nói đã xong — nhưng ERPNext chỉ
    giữ chỗ hàng khi đơn được submit, nên hai khách vẫn mua được cùng một
    món cuối. Đo được 15.09.2026: đơn SAL-ORD-2026-00001 sang tới nơi mà
    `reserved_qty` vẫn bằng 0.
    """
    ten = "Ghi đơn sang ERP"
    if not ghi_don:
        return _muc(
            ten, CANH_BAO,
            "ERP_GHI_DON đang TẮT — đơn chốt xong không sang ERP",
            "Kho nội bộ trừ, kho ERP không, hai bên lệch dần theo từng đơn. "
            "Đặt ERP_GHI_DON=true rồi mở ERP xem tận mắt đơn ĐẦU TIÊN",
        )
    if not submit_don:
        return _muc(
            ten, CANH_BAO,
            "đơn sang ERP ở dạng NHÁP — ERPNext CHƯA giữ chỗ tồn kho",
            "Đơn nhìn thấy được trong ERP nên trông như đã xong, nhưng hai "
            "khách vẫn mua được cùng một món cuối. Đặt ERP_SUBMIT_DON=true "
            "để đơn thành chứng từ chính thức và kho được giữ chỗ ngay",
        )
    return _muc(ten, DU, "đơn sang ERP dạng chính thức, kho được giữ chỗ ngay")


def kiem_ghi_don() -> dict:
    return doc_ghi_don(
        ghi_don=bool(settings.erp_ghi_don),
        submit_don=bool(settings.erp_submit_don),
    )


def doc_che_do_erp(
    che_do: str, *, loi_cau_hinh: str = "", ghi_don: bool = False,
    hang_cho: dict | None = None,
) -> dict:
    """
    Phần thuần: cửa hàng đang chạy CHẾ ĐỘ ERP nào, nói bằng một dòng.

    Hai biến quyết định chế độ (`ERP_LOAI` đọc ở đâu, `ERP_DICH_DAY_DON` đẩy
    đi đâu) cộng công tắc `ERP_GHI_DON` cho ra vài tổ hợp NỬA VỜI mà không
    lỗi nào báo — mục này sinh ra để gọi tên chúng:

      * tổ hợp vô nghĩa → CHẶN (máy chủ cũng không lên; câu lỗi đã kèm cách sửa);
      * `tep` thuần mà bật ghi đơn → CHẶN. Không có đích nào để đẩy, nên mỗi
        đơn chốt bị coi là «ERP từ chối» rồi HUỶ và trả hàng — đúng cái bẫy
        của người định bật adapter mà quên `ERP_DICH_DAY_DON`;
      * adapter mà tắt ghi đơn → cảnh báo: không đơn nào sang ERPNext;
      * adapter có đơn ERPNext KHÔNG NHẬN → cảnh báo kèm mã đơn.

    Ở adapter mọi cảnh báo đều là «sổ bên ERPNext thiếu», không phải «đơn
    hỏng»: kho của hệ thống là chính, đơn vẫn nguyên.
    """
    from agent.erp.nha_may import NHAN_CHE_DO

    ten = "Chế độ ERP"
    if loi_cau_hinh:
        return _muc(ten, CHAN, loi_cau_hinh,
                    "Sửa ERP_LOAI / ERP_DICH_DAY_DON trong .env theo câu trên rồi khởi động lại")
    nhan = NHAN_CHE_DO.get(che_do, che_do)
    if che_do == "khong_erp" and ghi_don:
        return _muc(
            ten, CHAN,
            f"{nhan} — nhưng ERP_GHI_DON đang BẬT mà không có đích nào để đẩy: "
            "mỗi đơn chốt sẽ bị coi là «ERP từ chối», bị HUỶ và trả hàng về kho",
            "Muốn ERPNext nhận đơn (kho của hệ thống vẫn là chính): đặt "
            "ERP_DICH_DAY_DON=erpnext. Không dùng ERP: đặt ERP_GHI_DON=false. "
            "Rồi khởi động lại",
        )
    if che_do != "adapter_erpnext":
        return _muc(ten, DU, nhan)

    if not ghi_don:
        return _muc(
            ten, CANH_BAO,
            f"{nhan} — nhưng ERP_GHI_DON đang TẮT: đơn chốt xong không được xếp hàng đẩy",
            "Đặt ERP_GHI_DON=true rồi mở ERPNext xem tận mắt Sales Order ĐẦU TIÊN. "
            "Đơn chốt trong lúc tắt không tự vào hàng chờ khi bật lại",
        )
    if hang_cho is None:
        return _muc(ten, CANH_BAO, f"{nhan} — không đếm được hàng chờ đẩy (CSDL không hỏi được)",
                    "Khởi động PostgreSQL rồi chạy lại")
    khong_nhan = int(hang_cho.get("khong_nhan") or 0)
    cho_day = int(hang_cho.get("cho_day") or 0)
    if khong_nhan:
        ma = ", ".join(hang_cho.get("ma_khong_nhan") or [])
        return _muc(
            ten, CANH_BAO,
            f"{nhan} — {khong_nhan} đơn ERPNext KHÔNG NHẬN ({ma}"
            f"{'…' if khong_nhan > len(hang_cho.get('ma_khong_nhan') or []) else ''}); "
            f"{cho_day} đơn đang chờ đẩy",
            "Đơn bên này vẫn nguyên, chỉ thiếu Sales Order bên ERPNext. Mở từng đơn → tab "
            "«Đồng bộ ERP» đọc lý do; hay gặp nhất là mã hàng chưa có Item bên ERPNext "
            "(item_code phải TRÙNG mã hàng — hệ thống không tự đẩy sản phẩm). Sửa bên "
            "ERPNext rồi bấm «Đẩy lại sang ERPNext»",
        )
    lau = int(hang_cho.get("cho_lau_nhat_phut") or 0)
    from agent.erp.hang_cho_day import NGUONG_CHO_LAU_PHUT

    if cho_day and lau >= NGUONG_CHO_LAU_PHUT:
        return _muc(
            ten, CANH_BAO,
            f"{nhan} — {cho_day} đơn chờ đẩy, lâu nhất {lau} phút",
            "ERPNext không nhận kịp: kiểm ERPNext có đang chạy, mục «Kho / ERP» ở màn "
            "Sức khoẻ, và tiến trình nền của ứng dụng (bộ đẩy chạy mỗi phút)",
        )
    return _muc(ten, DU, f"{nhan} · {cho_day} đơn đang chờ đẩy, không đơn nào bị từ chối")


async def kiem_che_do_erp() -> dict:
    from agent.erp import nha_may

    try:
        che_do = nha_may.che_do_erp()
    except ValueError as exc:
        return doc_che_do_erp("", loi_cau_hinh=str(exc))
    ghi_don = bool(settings.erp_ghi_don)
    if che_do != "adapter_erpnext":
        # Không mở CSDL: ngoài adapter không có hàng chờ nào để đếm.
        return doc_che_do_erp(che_do, ghi_don=ghi_don)

    from agent import db
    from agent.erp import hang_cho_day

    try:
        await db.init_db()
        hang_cho: dict | None = await hang_cho_day.dem()
    except Exception:  # noqa: BLE001 — không đếm được thì KHÔNG báo «đủ»
        hang_cho = None
    return doc_che_do_erp(che_do, ghi_don=ghi_don, hang_cho=hang_cho)


def doc_don_cu_ket(la_single_sor: bool, ket: dict | None) -> dict:
    """
    Phần thuần: còn đơn luồng cũ nào kẹt «chờ đồng bộ» mà KHÔNG AI đẩy nữa.

    Cửa hàng chạy ERPNext thì vòng đồng bộ cũ đứng yên có chủ ý (một nguồn sự
    thật, đơn đi qua lệnh bền vững). Đơn luồng cũ đang chờ đúng lúc chuyển
    chế độ rơi giữa hai vòng: không lỗi, không nhật ký, khách đã được báo
    «đã ghi nhận» và chờ mãi. Mục này chỉ để chuyện ấy LỘ RA — nó không đẩy
    lại hộ, vì tự đẩy là dựng lại đúng đường ghi ERP thứ hai đã bỏ.

    Chế độ kho PostgreSQL mặc định: ĐỦ mà không đếm. Ở đó đơn «chờ đồng bộ»
    là việc vòng cũ vẫn đang tự thử lại; báo vàng là vàng oan, và bảng vàng
    oan là bảng người ta thôi đọc.
    """
    ten = "Đơn cũ chờ đồng bộ"
    if not la_single_sor:
        return _muc(ten, DU, "không áp dụng — cửa hàng không chạy ERPNext Single SoR")
    so = int((ket or {}).get("so_don") or 0)
    if so == 0:
        return _muc(ten, DU, "không đơn luồng cũ nào kẹt chờ đồng bộ")
    from agent.erp.vong_dong_bo import mo_ta_don_cu_ket

    return _muc(
        ten, CANH_BAO,
        f"{mo_ta_don_cu_ket(ket or {})} — chế độ ERPNext KHÔNG còn vòng nào đẩy sang ERP",
        "Khách của các đơn này đã được báo «đã ghi nhận» và đang chờ. "
        "Hệ thống KHÔNG tự đẩy lại (ERPNext là nguồn duy nhất, đơn mới đi qua lệnh bền vững). "
        "Tra từng mã đơn trên ERPNext: chưa có Sales Order thì lập tay và báo khách. "
        "Nút Huỷ và đường đẩy đơn của luồng cũ đều bị khoá ở chế độ này — màn Đơn hàng "
        "không chốt được trạng thái đơn thì cần kỹ thuật hỗ trợ",
    )


async def kiem_don_cu_ket() -> dict:
    from agent.commerce import kho

    if not kho.la_che_do_single_sor_erpnext():
        # Không mở CSDL: mục không áp dụng thì không được vàng vì CSDL tắt.
        return doc_don_cu_ket(False, None)

    from agent import db
    from agent.erp import vong_dong_bo

    try:
        await db.init_db()
        ket = await vong_dong_bo.don_cu_ket_cho_dong_bo()
    except Exception as exc:  # noqa: BLE001
        # KHÔNG trả «đủ»: không đếm được thì không biết có đơn mồ côi hay không.
        return _muc("Đơn cũ chờ đồng bộ", CANH_BAO,
                    f"không hỏi được CSDL ({type(exc).__name__})",
                    "Khởi động PostgreSQL rồi chạy lại")
    return doc_don_cu_ket(True, ket)


def doc_van_chuyen(provider: str, co_token: bool, co_shop_id: bool,
                   url: str, ten_token: str = "GHN_TOKEN",
                   ten_shop: str = "GHN_SHOP_ID") -> dict:
    """
    Phần thuần: vận chuyển đang nối thật, hay đang chạy bằng hàng giả.

    LỖI THẬT, ĐO ĐƯỢC 15.09.2026. `SHIPPING_PROVIDER=mock` với token và
    shop id đều rỗng, và không mục nào ở đâu nói ra — bảng xanh hết.

    `MockShippingProvider.tao_van_don()` trả về một mã vận đơn trông như
    thật. Nhân viên bấm tạo vận đơn, nhận mã, nhắn cho khách, và hãng vận
    chuyển chưa bao giờ nghe nói tới đơn này. Khách tra mã thì không thấy
    gì. Đúng khuôn `ERP_LOAI=tep`: rất hữu ích lúc dựng, rất nguy hiểm khi
    không ai nhớ nó đang bật.

    CẢNH BÁO CHỨ KHÔNG CHẶN. Cửa hàng tự đi gửi hàng, không dùng hãng nào,
    là cách vận hành hợp lệ; chặn ở đó là bắt họ cấu hình thứ họ không
    dùng.

    THIẾU KHOÁ THÌ HỎNG, không phải cảnh báo: bật một hãng thật mà thiếu
    khoá là cấu hình mâu thuẫn, và MỌI lần tạo vận đơn đều hỏng.
    """
    ten = "Vận chuyển"
    p = (provider or "").strip().lower()

    if p in ("", "khong", "khong_dung", "none"):
        return _muc(ten, DU, "không nối hãng nào — cửa hàng tự gửi")

    if p == "mock":
        return _muc(
            ten, CANH_BAO,
            "đang dùng hãng GIẢ (mock) — mã vận đơn phát ra KHÔNG tra được "
            "ở đâu cả",
            "Đặt SHIPPING_PROVIDER=ghn (kèm GHN_TOKEN, GHN_SHOP_ID) hoặc "
            "ghtk (kèm GHTK_TOKEN, GHTK_KHO_ID). Để "
            "nguyên thì nhân viên sẽ nhắn cho khách một mã vận đơn không "
            "tồn tại, và chỉ vỡ ra khi khách hỏi lại",
        )

    if p not in {"ghn", "ghtk"}:
        return _muc(ten, CHAN, "tên hãng vận chuyển không được hỗ trợ",
                    "Chọn SHIPPING_PROVIDER=ghn hoặc ghtk; none nếu cửa hàng tự gửi")

    thieu = [t for t, co in ((ten_token, co_token),
                             (ten_shop, co_shop_id)) if not co]
    if thieu:
        return _muc(
            ten, CHAN,
            f"bật {p!r} nhưng thiếu {', '.join(thieu)} — mọi lần tạo vận đơn sẽ hỏng",
            f"Điền {', '.join(thieu)} trong .env, hoặc quay về "
            "SHIPPING_PROVIDER=mock nếu chưa tới lúc nối thật",
        )

    thap = (url or "").lower()
    if "dev-" in thap or "sandbox" in thap or "staging" in thap or "ghtklab" in thap:
        return _muc(
            ten, CANH_BAO,
            f"{p} đang trỏ vào môi trường THỬ ({url[:48]}…)",
            "Sandbox trả mã vận đơn thật-như-thật nhưng KHÔNG có kiện hàng "
            "nào được lấy — xanh hoàn toàn và sai hoàn toàn. Đổi sang địa "
            "chỉ production khi chạy thật",
        )

    return _muc(ten, DU, f"{p} đã đủ khoá, trỏ vào địa chỉ thật")


def kiem_van_chuyen() -> dict:
    # Đọc qua cau_hinh_dong (CSDL ưu tiên, .env dự phòng): kể cả SHIPPING_PROVIDER,
    # GHN_API_URL và GHTK_API_URL đều có thể cấu hình trên dashboard từ KN-05.1.
    from agent import cau_hinh_dong

    p = (
        cau_hinh_dong.lay("SHIPPING_PROVIDER")
        or getattr(settings, "shipping_provider", "")
        or ""
    ).strip().lower()
    if p == "ghtk":
        from agent.shipping.ghtk import KHOA_LAY_HANG

        co_kho = bool(cau_hinh_dong.lay("GHTK_KHO_ID")) or all(
            cau_hinh_dong.lay(k) for k in KHOA_LAY_HANG)
        return doc_van_chuyen(
            provider=p, co_token=bool(cau_hinh_dong.lay("GHTK_TOKEN")),
            co_shop_id=co_kho,
            url=cau_hinh_dong.lay("GHTK_API_URL") or getattr(settings, "ghtk_api_url", "") or "",
            ten_token="GHTK_TOKEN", ten_shop="GHTK_KHO_ID (hoặc đủ GHTK_LAY_*)",
        )
    return doc_van_chuyen(
        provider=p,
        co_token=bool(cau_hinh_dong.lay("GHN_TOKEN")),
        co_shop_id=bool(cau_hinh_dong.lay("GHN_SHOP_ID")),
        url=cau_hinh_dong.lay("GHN_API_URL") or getattr(settings, "ghn_api_url", "") or "",
    )


def doc_yeu_cau_chu_the(dem: dict | None) -> dict:
    """
    Phần thuần: sổ yêu cầu của khách (Luật BVDLCN 91/2025, NĐ 356/2025 Điều 5).

    QUÁ HẠN LÀ CHẶN, không phải cảnh báo: quá hạn nghĩa là vi phạm ĐÃ xảy
    ra, không còn là rủi ro. Sắp hết hạn (≤ 2 ngày) mới là cảnh báo.
    Không đọc được sổ thì cảnh báo — không được im lặng coi như "không có".
    """
    ten = "Yêu cầu của khách"
    if dem is None:
        return _muc(ten, CANH_BAO, "không đọc được sổ yêu cầu (CSDL?)",
                    "Kiểm CSDL rồi chạy lại — sổ này là nơi duy nhất đếm hạn luật định")
    qh = int(dem.get("qua_han", 0))
    qhph = int(dem.get("qua_han_phan_hoi", 0))
    sap = int(dem.get("sap_het_han", 0))
    if qh or qhph:
        phan = [f"{qh} quá hạn xử lý"] if qh else []
        phan += [f"{qhph} quá hạn phản hồi 2 ngày làm việc"] if qhph else []
        return _muc(ten, CHAN, ", ".join(phan),
                    "Dashboard → Nhật ký → Yêu cầu của khách: xử lý ngay. Quá hạn "
                    "là vi phạm Nghị định 356/2025 Điều 5")
    if sap:
        return _muc(ten, CANH_BAO, f"{sap} yêu cầu hết hạn trong 2 ngày tới",
                    "Dashboard → Nhật ký → Yêu cầu của khách")
    return _muc(ten, DU, f"{int(dem.get('dang_mo', 0))} yêu cầu đang mở, không cái nào sắp quá hạn")


def doc_thong_bao_ai(gia_tri: str) -> dict:
    """Báo khách đang nói với AI và dữ liệu da là nhạy cảm — NĐ 356/2025 Điều 10.3, 6.4."""
    ten = "Thông báo AI cho khách"
    if (gia_tri or "bat").strip().lower() == "bat":
        return _muc(ten, DU, "tin đầu mỗi hội thoại agent trả lời có câu báo trợ lý AI")
    return _muc(ten, CANH_BAO,
                "ĐANG TẮT — khách không được báo là đang nói với AI, không biết cách gặp người",
                "Dashboard → Cấu hình → Bảo vệ dữ liệu cá nhân → bật. Đây là nghĩa vụ theo "
                "Nghị định 356/2025 Điều 10 khoản 3 và Điều 6 khoản 4")


def kiem_thong_bao_ai() -> dict:
    from agent import cau_hinh_dong

    return doc_thong_bao_ai(cau_hinh_dong.lay("THONG_BAO_AI"))


async def kiem_yeu_cau_chu_the() -> dict:
    from agent import db
    from agent.security import yeu_cau_chu_the

    try:
        await db.init_db()
        return doc_yeu_cau_chu_the(await yeu_cau_chu_the.dem_canh_bao())
    except Exception as exc:  # noqa: BLE001
        print(f"[cảnh báo] không đọc được sổ yêu cầu ({type(exc).__name__})")
        return doc_yeu_cau_chu_the(None)


def doc_ping_con_song(co_url: bool) -> dict:
    """Có ai được báo khi CẢ MÁY tắt không — chỉ bên ngoài máy mới làm được."""
    ten = "Báo khi máy tắt"
    if co_url:
        return _muc(ten, DU, "người canh ping Healthchecks mỗi lượt — hết tín hiệu là có báo")
    return _muc(ten, CANH_BAO,
                "máy tắt / mất điện / mất mạng thì KHÔNG ai được báo — mọi báo động đều chạy trên chính máy này",
                "Tạo check miễn phí ở healthchecks.io (chu kỳ 5 phút, ân hạn 10 phút, nối Telegram/email), "
                "dán URL ping vào CANH_GAC_PING_URL trong .env")


def doc_ping_silo(co_url: bool, moc: dict | None) -> dict:
    """
    Container silo: "báo khi máy tắt" phải là cú ping THẬT từ máy chủ.

    Chỉ xét "có URL" là xanh giả sau khi lên VPS: URL đi theo gói chuyển nhà,
    nhưng người ping duy nhất từng có là task Windows trên máy cũ — VPS chết
    thì không ai báo, còn máy cũ vẫn ping hộ thì Healthchecks xanh cho một
    VPS đã tắt. Giờ cron `cua_hang kiem --sua` (5 phút) ping URL trong .env
    của cửa hàng và ghi dấu mốc; mục này đọc dấu mốc ấy.
    """
    ten = "Báo khi máy tắt"
    sua = ("Tạo check RIÊNG cho máy chủ này ở healthchecks.io (chu kỳ 5 phút, ân hạn 10 phút), "
           "dán URL vào CANH_GAC_PING_URL trong trien_khai/cua_hang/<ma>/.env, rồi "
           "cua_hang khoi_dong_lai <ma>. Cron `cua_hang kiem --sua` sẽ ping mỗi 5 phút")
    if not co_url:
        return _muc(ten, CANH_BAO, "máy chủ tắt / mất mạng thì KHÔNG ai được báo", sua)
    tuoi = _tuoi_gio((moc or {}).get("luc"))
    if tuoi is None:
        return _muc(ten, CANH_BAO, "có URL nhưng máy chủ CHƯA ping lần nào — cron người canh chưa chạy?", sua)
    if tuoi * 60 > 15:
        return _muc(ten, CANH_BAO, f"lần ping cuối cách đây {int(tuoi * 60)} phút — cron người canh đã ngừng?",
                    sua)
    if not (moc or {}).get("ok"):
        return _muc(ten, CANH_BAO, "máy chủ có ping nhưng KHÔNG tới được Healthchecks (mạng ra ngoài / URL sai)",
                    sua)
    return _muc(ten, DU, f"máy chủ ping Healthchecks {int(tuoi * 60)} phút trước — hết tín hiệu là có báo")


def kiem_ping_con_song() -> dict:
    co_url = bool(settings.canh_gac_ping_url.strip())
    if trong_silo():
        return doc_ping_silo(co_url, _dau_moc(DAU_MOC_PING))
    return doc_ping_con_song(co_url)


def kiem_nguoi_canh() -> dict:
    """Người canh bên ngoài (`scripts/maintenance/canh_gac_ngoai.py`) còn chạy không."""
    from datetime import datetime, timezone

    f = ROOT / "data" / ".canh_gac_ngoai"
    if not f.exists():
        return doc_nguoi_canh(None)
    moi = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)
    return doc_nguoi_canh((datetime.now(timezone.utc) - moi).total_seconds() / 60)


def kiem_bao_dong() -> dict:
    """Không nằm trong bảy việc, nhưng phát hiện được khi chạy thật."""
    if settings.canh_gac_webhook:
        return _muc("Báo động tới người", DU, "đã có CANH_GAC_WEBHOOK")
    return _muc("Báo động tới người", CANH_BAO,
                "CANH_GAC_WEBHOOK trống — canh gác chỉ ghi nhật ký, KHÔNG ai "
                "nhận được tin; khách được chuyển người cũng không ai được báo "
                "ngoài dashboard",
                "Trỏ vào một webhook n8n để định tuyến ra Zalo/Telegram. "
                "Agent chết lúc 2 giờ sáng thì tới sáng mới biết.")


async def kiem_kho_bi_mat_tai_khoan() -> dict:
    """Mọi key version đang dùng phải còn khả năng giải mã sau khi restart."""
    from agent import db
    from agent.security.credential_vault import (
        CredentialVault,
        InvalidMasterKeyConfiguration,
        parse_master_keys,
    )

    try:
        await db.init_db()
        rows = await db.fetch(
            "SELECT DISTINCT key_version FROM credential_secrets ORDER BY key_version"
        )
    except Exception as exc:  # noqa: BLE001
        return _muc(
            "Kho bí mật tài khoản",
            CANH_BAO,
            f"không hỏi được CSDL ({type(exc).__name__})",
            "Khởi động PostgreSQL và chạy lại readiness",
        )

    required = {int(row["key_version"]) for row in rows}
    try:
        keys = parse_master_keys(settings.credential_master_keys)
        CredentialVault(
            keys,
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration:
        if required:
            return _muc(
                "Kho bí mật tài khoản",
                CHAN,
                "thiếu master key version đang dùng: "
                + ", ".join(str(version) for version in sorted(required)),
                "Khôi phục đúng key version từ kho bí mật; không tạo key mới đè lên",
            )
        return _muc(
            "Kho bí mật tài khoản",
            CANH_BAO,
            "chưa cấu hình master key; hiện chưa có credential đã lưu",
            "Sinh key AES-256 theo hướng dẫn trong .env.example trước khi nối kênh",
        )

    missing = required - set(keys)
    if missing:
        return _muc(
            "Kho bí mật tài khoản",
            CHAN,
            "thiếu master key version đang dùng: "
            + ", ".join(str(version) for version in sorted(missing)),
            "Khôi phục đúng key version từ backup kho bí mật",
        )
    return _muc(
        "Kho bí mật tài khoản",
        DU,
        f"đọc được {len(required)} key version đang dùng",
    )


def doc_tham_do_sidecar(loi: str | None, co_tai_khoan: bool) -> dict:
    """
    Phần thuần: `loi` là chi tiết lỗi khi hỏi `status` sidecar bằng bí mật
    trong `.env`, None nếu sidecar trả lời được.

    Không bao giờ in bí mật — chỉ in kết luận.
    """
    ten = "Bí mật sidecar Zalo"
    if loi is None:
        return _muc(ten, DU, "sidecar nhận chữ ký ký bằng .env hiện tại")
    if "chữ ký" in loi.lower():
        return _muc(
            ten, CHAN,
            "sidecar ĐANG CHẠY nhưng với ZALO_SIDECAR_SECRET khác .env",
            "Mọi lời gọi hai chiều bị 401, tin khách rơi im lặng và nút Quét QR "
            "báo sai là 'sidecar chưa chạy'. Khởi động lại sidecar để nó đọc "
            ".env hiện tại: python -m scripts.integrations.chay_sidecar_zalo",
        )
    if not co_tai_khoan:
        return _muc(ten, DU, "chưa có tài khoản Zalo cá nhân, sidecar không cần chạy")
    return _muc(
        ten, CANH_BAO, f"sidecar không trả lời ({loi[:80]})",
        "python -m scripts.integrations.chay_sidecar_zalo — kênh Zalo cá nhân đang đứt",
    )


async def kiem_bi_mat_sidecar() -> dict:
    """
    Sidecar đang chạy có nhận chữ ký ký bằng `.env` hiện tại không.

    Hỏi THẲNG sidecar chứ không so với vault: từ 04.09.2026 app không còn tin
    bí mật trong vault nữa (xem bi_mat_may_chu.py), nên lệch chỉ còn một
    cách xảy ra — sidecar được bật với `.env` cũ. Đo được đúng cảnh đó: tám
    ngày không tin khách, mọi đèn xanh, nút Quét QR báo "chưa chạy".
    """
    from uuid import uuid4

    from agent.channels.zalo_personal import ZaloPersonalAdapter

    co_tai_khoan = False
    try:
        from agent import db
        await db.init_db()
        co_tai_khoan = bool(await db.fetch(
            "SELECT 1 FROM channel_accounts "
            "WHERE channel = 'zalo_personal' AND status <> 'disabled' LIMIT 1"
        ))
    except Exception:  # noqa: BLE001 — không có CSDL vẫn thăm dò được sidecar
        pass

    if not settings.zalo_sidecar_secret:
        return _muc("Bí mật sidecar Zalo", CANH_BAO if not co_tai_khoan else CHAN,
                    "ZALO_SIDECAR_SECRET trống trong .env",
                    "python -m scripts.setup.sinh_token ZALO_SIDECAR_SECRET rồi bật sidecar")
    adapter = ZaloPersonalAdapter(
        account_id=uuid4(),
        credentials={
            "sidecar_secret": settings.zalo_sidecar_secret,
            "sidecar_url": settings.zalo_sidecar_url,
        },
    )
    try:
        # Chữ ký được kiểm TRƯỚC khi tra tài khoản, nên id ngẫu nhiên vẫn
        # phân biệt được "sai chữ ký" với "không phản hồi".
        await adapter.status()
        loi = None
    except RuntimeError as exc:
        loi = str(exc)
    finally:
        await adapter.aclose()
    return doc_tham_do_sidecar(loi, co_tai_khoan)


def doc_phien_zalo(trang_thai: dict[str, str]) -> dict:
    """
    Phần thuần của `kiem_phien_zalo`: {tên tài khoản: trạng thái sidecar báo}.

    Hỏi THẲNG sidecar, không đọc `channel_accounts.status` hay lịch sử sức
    khoẻ: `kiem_kenh` coi kênh là thật khi nó TỪNG có một lần xanh — đo
    29.10.2026, cả hai nick Zalo mất phiên cả tháng mà mục ấy vẫn "đủ".
    """
    ten = "Phiên Zalo cá nhân"
    if not trang_thai:
        return _muc(ten, DU, "chưa có tài khoản Zalo cá nhân")
    dut = {k: v for k, v in trang_thai.items() if v != "connected"}
    if not dut:
        return _muc(ten, DU, f"{len(trang_thai)} nick đang kết nối")
    return _muc(
        ten, CHAN,
        "KHÔNG kết nối: " + ", ".join(f"{k} ({v})" for k, v in sorted(dut.items())),
        "Tin khách của nick này không vào và không gửi được. Vào dashboard → Kết nối "
        "→ Quét QR. Nếu lỗi là chữ ký, khởi động lại sidecar thay vì quét QR",
    )


async def kiem_phien_zalo() -> dict:
    """Từng nick Zalo cá nhân có ĐANG kết nối không — hỏi sidecar."""
    from agent.channels.zalo_personal import ZaloPersonalAdapter

    try:
        from agent import db
        await db.init_db()
        rows = await db.fetch(
            "SELECT id, display_name FROM channel_accounts "
            "WHERE channel = 'zalo_personal' AND status <> 'disabled' ORDER BY display_name")
    except Exception as exc:  # noqa: BLE001
        return _muc("Phiên Zalo cá nhân", CANH_BAO, f"không đọc được CSDL ({type(exc).__name__})", "")
    trang_thai: dict[str, str] = {}
    for r in rows:
        adapter = ZaloPersonalAdapter(account_id=r["id"], credentials={
            "sidecar_secret": settings.zalo_sidecar_secret,
            "sidecar_url": settings.zalo_sidecar_url,
        })
        try:
            trang_thai[str(r["display_name"])] = str((await adapter.status()).get("status") or "?")
        except RuntimeError as exc:
            trang_thai[str(r["display_name"])] = str(exc)[:60]
        finally:
            await adapter.aclose()
    return doc_phien_zalo(trang_thai)


def doc_khoa_api(provider: str, nguon_khoa: str, co_khoa: bool, giai_ma_hong: int) -> dict:
    ten = "Khoá API"
    if giai_ma_hong:
        return _muc(
            ten, CHAN, f"{giai_ma_hong} khoá trong CSDL không giải mã được",
            "khoá chủ vault đã đổi. Nhập lại khoá ở dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản, "
            "hoặc khôi phục CREDENTIAL_MASTER_KEYS cũ",
        )
    can_khoa = provider in ("gemini_api", "anthropic")
    if can_khoa and not co_khoa:
        return _muc(
            ten, CHAN, f"provider {provider} cần API key mà không có ở đâu cả",
            "Nhập ở dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản (hoặc .env). Không có thì agent "
            "không trả lời được một tin nào",
        )
    nguon = {"csdl": "khoá từ dashboard", "env": "khoá từ .env", "trong": "không cần khoá"}[nguon_khoa]
    return _muc(ten, DU, f"provider {provider} · {nguon}")


async def kiem_khoa_api() -> dict:
    """Provider hiện hành có khoá không, và khoá lấy từ đâu."""
    from agent import cau_hinh_dong, db

    try:
        await db.init_db()
        await cau_hinh_dong.nap()
        hong = await db.fetchrow(
            "SELECT count(*) AS n FROM events WHERE kind = 'cau_hinh_api.giai_ma_hong' "
            "AND created_at > now() - interval '10 minutes'"
        )
        giai_ma_hong = int(hong["n"]) if hong else 0
    except Exception as exc:  # noqa: BLE001 — không có CSDL thì vẫn đọc được .env
        # Nói ra là không đếm được, chứ không lặng lẽ coi như bằng 0: nuốt ở
        # đây nghĩa là khoá chủ vault đổi mà mục này vẫn báo "đủ".
        print(f"[cảnh báo] không đếm được sự kiện giải mã hỏng ({type(exc).__name__})")
        giai_ma_hong = 0
    provider = (cau_hinh_dong.lay("LLM_PROVIDER") or "gemini").lower()
    khoa = "GEMINI_API_KEY" if provider == "gemini_api" else "ANTHROPIC_API_KEY"
    if provider in ("gemini_api", "anthropic"):
        return doc_khoa_api(provider, cau_hinh_dong.nguon(khoa), bool(cau_hinh_dong.lay(khoa)), giai_ma_hong)
    return doc_khoa_api(provider, "trong", False, giai_ma_hong)


def doc_embedding(da_nap: str | None, hien_hanh: str) -> dict:
    """
    Phần thuần: `da_nap` là model ghi trong `embed_model_dang_dung` (None khi
    chưa có dòng nào), `hien_hanh` là model provider hiện hành sẽ dùng.

    Hai model cho hai không gian vector khác nhau. Kho nạp bằng A mà hỏi bằng
    B thì `<=>` vẫn trả về đủ số kết quả, xếp hạng vẫn có vẻ hợp lý, và
    không một lỗi nào được ghi — agent chỉ trích dẫn nhầm đoạn tài liệu.
    Đổi provider trên dashboard là lúc chuyện này xảy ra.

    VẮNG DÒNG KHÔNG PHẢI LÀ AN TOÀN: bookkeeping mới có gần đây, nên kho nạp
    trước đó không để lại dấu vết nào — và mọi kho như vậy dùng `EMBED_MODEL`
    mặc định. Coi None là `EMBED_MODEL` thì đúng cảnh "đổi sang gemini_api
    xong chưa nạp lại" được báo, thay vì xanh giả.
    """
    from agent.tri_thuc import rag

    ten = "Embedding"
    thuc = da_nap or rag.EMBED_MODEL
    if thuc == hien_hanh:
        ghi = hien_hanh + ("" if da_nap else " (chưa ghi nhận lần nạp nào)")
        return _muc(ten, DU, ghi)
    if da_nap:
        ghi = f"kho nạp bằng {da_nap}, đang hỏi bằng {hien_hanh}"
    else:
        ghi = (f"chưa ghi nhận lần nạp nào, đang hỏi bằng {hien_hanh} — kho có "
               f"thể được nạp bằng {rag.EMBED_MODEL} trước khi đổi provider")
    return _muc(
        ten, CANH_BAO,
        ghi + " — tìm kiếm trả kết quả sai mà không một lỗi nào",
        "Nạp lại kho tri thức (Tri thức → Nạp lại), hoặc: python -m "
        "scripts.data.ingest data/knowledge",
    )


async def kiem_embedding() -> dict:
    """Kho tri thức có được nạp bằng đúng model embedding đang hỏi không."""
    from agent import db
    from agent.tri_thuc import rag

    hien = rag.embed_model_hien_hanh()
    try:
        await db.init_db()
        row = await db.fetchrow(
            "SELECT gia_tri FROM cau_hinh_agent WHERE khoa = 'embed_model_dang_dung'"
        )
    except Exception as exc:  # noqa: BLE001
        return _muc("Embedding", CANH_BAO,
                    f"không hỏi được CSDL ({type(exc).__name__})",
                    "Khởi động PostgreSQL rồi chạy lại")
    return doc_embedding(str(row["gia_tri"]) if row else None, hien)


async def kiem_outbox() -> dict:
    """Outbox có thoát hàng hay đang chất tin mà worker đã chết."""
    from datetime import datetime, timedelta, timezone
    from agent import db

    try:
        await db.init_db()
        row = await db.fetchrow(
            """
            SELECT
                count(*) FILTER (
                    WHERE status IN ('pending','retry','processing')
                ) AS pending,
                count(*) FILTER (WHERE status = 'dead') AS dead,
                (SELECT last_seen_at FROM worker_heartbeats
                 WHERE worker_name = 'outbox') AS last_seen_at
            FROM outbox_jobs
            """
        )
    except Exception as exc:  # noqa: BLE001
        return _muc(
            "Outbox gửi tin",
            CANH_BAO,
            f"không hỏi được CSDL ({type(exc).__name__})",
            "Khởi động PostgreSQL và ứng dụng rồi chạy lại readiness",
        )

    pending = int((row or {}).get("pending") or 0)
    dead = int((row or {}).get("dead") or 0)
    heartbeat = (row or {}).get("last_seen_at")
    stale = heartbeat is None
    if heartbeat is not None:
        if heartbeat.tzinfo is None:
            heartbeat = heartbeat.replace(tzinfo=timezone.utc)
        stale = datetime.now(timezone.utc) - heartbeat > timedelta(minutes=2)

    if pending and stale:
        return _muc(
            "Outbox gửi tin",
            CHAN,
            f"{pending} job đang chờ nhưng worker không có heartbeat mới",
            "Khởi động lại FastAPI worker và kiểm tra /api/outbox/jobs",
        )
    if dead:
        return _muc(
            "Outbox gửi tin",
            CANH_BAO,
            f"có {dead} dead-letter cần xử lý",
            "Quản trị xem lỗi rồi retry/cancel qua API outbox",
        )
    if stale:
        return _muc(
            "Outbox gửi tin",
            CANH_BAO,
            "worker chưa có heartbeat; hiện không có job tồn",
            "Khởi động ứng dụng và chạy lại readiness",
        )
    return _muc("Outbox gửi tin", DU, "worker sống, không có dead-letter")


async def kiem_kenh() -> dict:
    """Chỉ coi account native đã có provider health xanh là kênh thật."""
    from agent import db
    try:
        await db.init_db()
        rows = await db.fetch(
            """
            SELECT account.channel, count(*) AS total
            FROM channel_accounts account
            WHERE NOT account.is_legacy
              AND account.status = 'active'
              AND EXISTS (
                  SELECT 1 FROM account_health_events health
                  WHERE health.account_id = account.id
                    AND health.status = 'active'
              )
            GROUP BY account.channel ORDER BY account.channel
            """
        )
    except Exception as exc:  # noqa: BLE001
        return _muc(
            "Kênh nhận tin", CHAN,
            f"không kiểm được account native ({type(exc).__name__})",
            "Khởi động PostgreSQL, tạo account trong màn Kết nối và bấm Kiểm tra kết nối",
        )
    if not rows:
        return _muc(
            "Kênh nhận tin", CHAN, "chưa có account native được provider xác minh",
            "Mở Kết nối, đăng nhập/cấp quyền rồi bấm Kiểm tra kết nối cho ít nhất một account",
        )
    labels = {
        "zalo_personal": "Zalo cá nhân", "zalo_oa": "Zalo OA",
        "facebook": "Facebook", "instagram": "Instagram",
        "whatsapp": "WhatsApp", "webchat": "Web chat", "telegram": "Telegram",
    }
    enabled = [f"{labels.get(row['channel'], row['channel'])} ({row['total']})" for row in rows]
    return _muc("Kênh nhận tin", DU, "provider đã xác minh: " + ", ".join(enabled))


def doc_webhook_zalo_oa(tai_khoan: list[dict], public_base_url: str, *,
                        qua_cong: bool = False) -> dict:
    """
    Địa chỉ webhook đã khai ở Zalo Console còn trỏ đúng chỗ không.

    VÌ SAO MỤC “Callback provider” KHÔNG THAY ĐƯỢC MỤC NÀY
    ------------------------------------------------------
    Mục kia hỏi "PUBLIC_BASE_URL có phải https không" — câu đó gần như luôn
    đúng, kể cả khi Zalo đang gọi vào một tên miền `trycloudflare` đã chết
    từ lần khởi động trước. Một mục luôn xanh không nói gì về việc tin khách
    có vào được hay không.

    Mục này đọc tên miền Zalo THẬT SỰ đã gọi vào — ghi lại mỗi lần một
    webhook qua được chữ ký — rồi so với tên miền hiện tại.

    Kết luận lấy theo mục TỆ NHẤT: một OA chết vẫn là một OA chết, dù ba OA
    khác đang chạy tốt.
    """
    from agent.omnichannel.accounts.webhook_da_toi import TRANG_CHUA_RO, TRANG_LECH, so_dia_chi

    if not tai_khoan:
        return _muc("Webhook Zalo OA", DU, "chưa nối OA nào")
    if qua_cong:
        # Qua cổng, Zalo gọi vào CỔNG; cổng chuyển tiếp với Host là tên
        # container nên "tên miền Zalo đã gọi vào" không bao giờ ghi được. So
        # tiếp là vàng vĩnh viễn kèm gợi ý "khai theo tên miền cửa hàng" —
        # làm theo trên ứng dụng dùng chung là cắt tin của mọi cửa hàng khác.
        return _muc("Webhook Zalo OA", DU,
                    "Zalo gọi vào cổng nền tảng, không gọi thẳng tên miền cửa hàng "
                    "— tin có về hay không xem mục “Cổng nền tảng”")

    goc = (public_base_url or "").rstrip("/")

    def dia_chi(tk: dict) -> str:
        # In địa chỉ THẬT của từng OA: bắt người vận hành tự thay `<account_id>`
        # giữa lúc kênh đang gián đoạn là thêm một chỗ để dán nhầm.
        ma = tk.get("id")
        return f"{goc}/webhook/native/zalo-oa/{ma if ma else '<account_id>'}"

    lech, chua_ro, can_dan = [], [], []
    for tk in tai_khoan:
        trang, ly_do = so_dia_chi(tk.get("metadata"), public_base_url)
        ten = str(tk.get("display_name") or "OA")
        if trang == TRANG_LECH:
            lech.append(f"{ten}: {ly_do}")
            can_dan.append(f"{ten} → {dia_chi(tk)}")
        elif trang == TRANG_CHUA_RO:
            chua_ro.append(ten)
            can_dan.append(f"{ten} → {dia_chi(tk)}")

    if lech:
        return _muc(
            "Webhook Zalo OA", CHAN, "; ".join(lech),
            "Vào Zalo Developers → OA → Webhook, dán lại: " + "; ".join(can_dan),
        )
    if chua_ro:
        return _muc(
            "Webhook Zalo OA", CANH_BAO,
            f"chưa có webhook nào của Zalo tới được ({', '.join(chua_ro)})",
            "Chưa chứng minh được địa chỉ trong Zalo Console là đúng — "
            "nhắn thử một tin vào OA rồi chạy lại lệnh này. "
            "Địa chỉ cần khai: " + "; ".join(can_dan),
        )
    return _muc("Webhook Zalo OA", DU,
                f"Zalo gọi đúng vào {_host_goc(public_base_url)}")


def _host_goc(url: str) -> str:
    from agent.omnichannel.accounts.webhook_da_toi import doc_host
    return doc_host(url) or url


async def kiem_webhook_zalo_oa() -> dict:
    from agent import db

    try:
        await db.init_db()
        dong = await db.fetch(
            "SELECT id, display_name, metadata FROM channel_accounts "
            "WHERE channel = 'zalo_oa' AND status IN ('active', 'degraded')")
    except Exception as exc:  # noqa: BLE001 — mất DB vẫn phải in đủ bảng readiness
        return _muc("Webhook Zalo OA", CHAN,
                    f"không đọc được CSDL ({type(exc).__name__})",
                    "Kiểm kết nối PostgreSQL rồi chạy lại readiness")
    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(nem_loi=False)
    from agent.omnichannel.accounts import cong_nen_tang as cong

    return doc_webhook_zalo_oa([dict(d) for d in dong],
                               cau_hinh_dong.lay("PUBLIC_BASE_URL") or "",
                               qua_cong=cong.dung_cho("zalo_oa"))


def doc_cong_nen_tang(kq) -> dict:
    """
    Cửa hàng nhận tin qua cổng nền tảng thì "tin có về không" do CỔNG quyết.

    `kq` là kết quả một lần khai tuyến THẬT (`KetQuaKhai`), hoặc None khi cửa
    hàng không dùng cổng. Không có mục này thì bảng sẵn sàng xanh trong khi
    cổng đang từ chối khoá của cửa hàng, hoặc đang giao tin của Trang mình
    cho cửa hàng khác.
    """
    ten = "Cổng nền tảng"
    if kq is None:
        return _muc(ten, DU, "không dùng cổng — cửa hàng tự khai webhook theo tên miền mình")
    if not kq.ok:
        return _muc(
            ten, CHAN, f"chưa khai được tuyến nhận tin với cổng — {kq.loi}",
            "Tin Facebook, Instagram, Zalo OA có thể không về. Kiểm cổng đang chạy "
            "(cua_hang cong trang_thai) và nối lại cửa hàng (cua_hang cong noi <mã>)")
    if kq.xung_dot:
        return _muc(
            ten, CHAN, "đang được một cửa hàng khác nhận tin: " + ", ".join(kq.xung_dot),
            "Tin của các tài khoản này KHÔNG về đây. Gỡ chúng ở cửa hàng kia trước, "
            "rồi đăng nhập lại kênh ở màn Kết nối")
    if kq.chua_chung_minh:
        return _muc(
            ten, CHAN,
            "chưa chứng minh được quyền quản trị với: " + ", ".join(kq.chua_chung_minh),
            "Tin của các tài khoản này CHƯA về đây — đăng nhập lại kênh ấy ở màn Kết nối")
    return _muc(ten, DU, f"cổng đang dẫn tin của {kq.so_tuyen} Trang/OA về cửa hàng này")


async def kiem_cong_nen_tang() -> dict:
    """
    HỎI cổng thật, không đọc trạng thái nhớ: lệnh này là một tiến trình khác
    với app, nên "lần khai gần nhất" của app không có ở đây. Khai tuyến là
    đúng việc app làm 120 giây một lần — gọi thêm một lượt không đổi gì.
    """
    from agent import cau_hinh_dong, db
    from agent.omnichannel.accounts import cong_nen_tang as cong

    if not cong.bat():
        return doc_cong_nen_tang(None)
    try:
        await db.init_db()
        await cau_hinh_dong.dong_bo(nem_loi=False)
        return doc_cong_nen_tang(await cong.khai_tuyen())
    except Exception as exc:  # noqa: BLE001 — mất DB/mạng vẫn phải in đủ bảng readiness
        return _muc("Cổng nền tảng", CHAN, f"không hỏi được cổng ({type(exc).__name__})",
                    "Kiểm kết nối PostgreSQL và cổng nền tảng rồi chạy lại readiness")


def doc_callback_cong_khai(url: str, ma_http: int | None, loi: str | None, la_app_nay: bool) -> dict:
    """
    Phán quyết tách khỏi phần gọi mạng, để test lái được mọi nhánh.

    VÌ SAO KHÔNG CÒN CHỈ KIỂM CHUỖI
    -------------------------------
    Bản trước của hàm này chỉ hỏi `url.startswith("https://")` rồi báo ĐỦ.
    Nghĩa là tên miền tunnel chết ba tiếng trước, tin Zalo OA và Facebook
    rơi vào hư không suốt ba tiếng, mà mục này vẫn xanh — vì chuỗi trong
    `.env` vẫn còn nguyên chữ `https`.

    Tên miền `trycloudflare` ĐỔI MỖI LẦN CHẠY. Đó không phải rủi ro hiếm,
    đó là mặc định: mỗi lần khởi động lại máy là một tên miền mới, và nếu
    quên dán lại URL webhook ở Meta/Zalo thì kênh chết im lặng. CLAUDE.md
    đã ghi đúng câu ấy; phép kiểm thì lại không canh nó.

    Zalo cá nhân KHÔNG đi qua tunnel (sidecar gọi thẳng 127.0.0.1), nên
    tunnel chết vẫn còn một kênh sống — và đó chính là điều khiến nó khó
    thấy: dashboard vẫn có tin mới, chỉ thiếu hẳn hai kênh kia.

    VÀ "GỌI TỚI ĐƯỢC BÂY GIỜ" VẪN CHƯA PHẢI ĐỦ
    ------------------------------------------
    Một tên miền `trycloudflare` đang sống vẫn là tên miền sẽ chết ở lần
    cloudflared chạy lại tiếp theo — đo được bốn lần đổi trong 24 giờ, một
    lần lúc 0h20 dù máy vẫn chạy bình thường. Nên URL tạm mà gọi được thì
    là CẢNH BÁO, không phải ĐỦ: nó nói "hôm nay chạy", không nói "dán một
    lần là xong".
    """
    ten = "Callback provider"
    if not url.startswith("https://"):
        return _muc(
            ten, CANH_BAO,
            "chưa có HTTPS công khai cho webhook",
            "Tạo hostname/tunnel HTTPS trỏ về cổng 8000 rồi cấu hình callback riêng của từng account",
        )
    if loi is not None:
        return _muc(
            ten, CHAN,
            f"URL công khai không gọi tới được ({loi})",
            "Tunnel đã chết hoặc đổi tên miền. Chạy python -m scripts.deployment.khoi_dong rồi DÁN LẠI "
            "URL webhook ở Meta và Zalo OA. Bỏ bước dán lại là hai kênh ấy chết im lặng",
        )
    if not la_app_nay:
        return _muc(
            ten, CANH_BAO,
            f"URL công khai trả {ma_http} nhưng không nhận ra ứng dụng này",
            "Tên miền có thể đã được cấp cho tunnel của người khác, hoặc proxy biên chặn "
            "/healthz. Mở thẳng URL trong trình duyệt để xem đang trỏ về đâu",
        )
    if "trycloudflare.com" in url:
        return _muc(
            ten, CANH_BAO,
            "gọi tới được, nhưng là tunnel TẠM — tên miền đổi mỗi lần "
            "cloudflared chạy lại",
            "Webhook đã dán vào Zalo/Meta sẽ chết ở lần đổi tiếp theo mà không "
            "có gì báo. Bật tunnel CỐ ĐỊNH: bốn bước ở đầu scripts/deployment/chay_tunnel.py "
            "(cần một tên miền và tài khoản Cloudflare miễn phí)",
        )
    return _muc(ten, DU, "URL công khai gọi tới được và trả đúng ứng dụng này")


def dia_chi_kiem_callback(cong_khai: str, webhook: str) -> str:
    """
    Địa chỉ công khai mà nền tảng THẬT SỰ gọi vào.

    Mọi địa chỉ webhook và callback của app dựng từ PUBLIC_BASE_URL;
    WEBHOOK_PUBLIC_URL chỉ còn `chay_tunnel` ghi. Cửa hàng trên VPS (silo)
    chỉ đặt biến đầu, nên đọc riêng biến sau là vàng "chưa có HTTPS" mãi mãi
    trên một cửa hàng đang nhận tin bình thường.
    """
    for u in (cong_khai, webhook):
        if (u or "").startswith("https://"):
            return u
    return webhook or cong_khai or ""


async def kiem_callback_cong_khai() -> dict:
    """Gọi THẬT vào URL công khai, không chỉ đọc chuỗi trong `.env`."""
    from urllib.parse import urlsplit

    import httpx

    from agent import cau_hinh_dong

    url = dia_chi_kiem_callback(cau_hinh_dong.lay("PUBLIC_BASE_URL") or "",
                                settings.webhook_public_url or "")
    if not url.startswith("https://"):
        return doc_callback_cong_khai(url, None, None, False)

    p = urlsplit(url)
    ma_http: int | None = None
    la_app_nay = False
    try:
        async with httpx.AsyncClient(timeout=10.0) as khach:
            r = await khach.get(f"{p.scheme}://{p.netloc}/healthz")
        ma_http = r.status_code
        # `/healthz` của app trả {"ok": true, "runtime": {...}}. Một tunnel
        # lạ chiếm tên miền cũ sẽ trả 404 hoặc JSON hình dạng khác, nên đây
        # phân biệt được "tới được" với "tới đúng app của mình".
        than = r.json() if r.status_code == 200 else {}
        la_app_nay = bool(than.get("ok")) and "runtime" in than
        loi = None
    except Exception as exc:  # noqa: BLE001 — mọi kiểu hỏng mạng đều là "không tới được"
        loi = type(exc).__name__
    return doc_callback_cong_khai(url, ma_http, loi, la_app_nay)


async def kiem_ton_kho() -> dict:
    """
    Mã trong danh mục có dòng tồn kho không — nếu không thì KHÔNG LÊN ĐƠN ĐƯỢC.

    `giu_hang` từ chối mã không có dòng trong `ton_kho`, nên thiếu một mã là
    hỏng đúng những đơn chứa mã đó, thiếu hết là hỏng mọi đơn. Đã xảy ra
    thật: hàm nạp tồn kho tồn tại nhưng không ai gọi, bảng trống suốt, và
    mọi đơn agent lên đều trả "Mã X không có trong kho".

    Không có gì nổ, không có dòng nhật ký nào, và mục này lúc đó chưa tồn
    tại nên `san_sang` vẫn báo đủ. Đó là lý do phải có nó.
    """
    from agent import db
    from agent.ai_agent import tools

    ma_danh_muc = {
        str(sp.get("ma")) for sp in tools._catalog().get("san_pham", [])
        if sp.get("ma")
    }
    if not ma_danh_muc:
        return _muc("Tồn kho", CANH_BAO, "danh mục chưa có sản phẩm nào",
                    "Nạp danh mục trước: python -m scripts.data.ingest")

    try:
        await db.init_db()
        rows = await db.fetch("SELECT ma FROM ton_kho")
    except Exception as exc:  # noqa: BLE001
        return _muc("Tồn kho", CANH_BAO,
                    f"không hỏi được CSDL ({type(exc).__name__})",
                    "Khởi động PostgreSQL rồi chạy lại")

    thieu = ma_danh_muc - {str(r["ma"]) for r in rows}
    if not thieu:
        return _muc("Tồn kho", DU,
                    f"đủ {len(ma_danh_muc)} mã có dòng tồn kho")

    vi_du = ", ".join(sorted(thieu)[:3])
    if len(thieu) == len(ma_danh_muc):
        return _muc(
            "Tồn kho", CHAN,
            f"KHÔNG mã nào có dòng tồn kho ({len(thieu)}/{len(ma_danh_muc)})",
            "Agent sẽ báo 'không có trong kho' cho MỌI đơn. "
            "Khởi động lại ứng dụng để nạp, hoặc chạy python -m scripts.data.ingest",
        )
    return _muc(
        "Tồn kho", CANH_BAO,
        f"{len(thieu)}/{len(ma_danh_muc)} mã chưa có dòng tồn kho ({vi_du}...)",
        "Đơn chứa những mã này sẽ hỏng. Khởi động lại ứng dụng để nạp",
    )


def doc_erp_song(loai: str, loi: str | None) -> dict:
    """
    Phần thuần: ERP được cấu hình có TRẢ LỜI không.

    Đo 24.10.2026: ERPNext đã tắt SÁU ngày, bộ ngắt mạch nổ 91 lần, và bảng
    này vẫn ghi "Ghi đơn sang ERP: đủ" — mục ấy chỉ đọc hai công tắc trong
    .env, chưa bao giờ hỏi ERP. Agent không nói sai (lùi về danh mục tệp)
    nhưng giá và tồn là số CŨ, và đơn không sang ERP. Xanh giả kiểu này
    đúng là thứ bảng này sinh ra để diệt.
    """
    ten = "ERP trả lời"
    if (loai or "tep").strip().lower() == "tep":
        return _muc(ten, DU, "không dùng ERP — danh mục và kho trong hệ thống")
    if loi is None:
        return _muc(ten, DU, f"{loai} trả lời")
    return _muc(ten, CHAN, f"{loai} KHÔNG trả lời ({loi}) — giá/tồn đang là số cũ từ tệp, "
                           "đơn không sang ERP",
                "Bật lại ERP (docker compose -f docker-compose.erpnext.yml up -d trên máy "
                "này; trên VPS: python3 -m scripts.deployment.cua_hang erp chay). Hoặc đặt ERP_LOAI=tep "
                "nếu thôi dùng ERP")


def doc_erp_song_adapter(loi: str | None) -> dict:
    """
    Phần thuần: ở chế độ ADAPTER, ERPNext (đích nhận đơn) có trả lời không.

    CẢNH BÁO chứ không chặn — khác `doc_erp_song`: ở đó ERP chết là giá/tồn
    thành số cũ; ở đây giá/tồn nằm ở kho của hệ thống, ERPNext chết chỉ làm
    đơn nằm lại trong hàng chờ đẩy. Cửa hàng vẫn bán được.
    """
    ten = "ERP trả lời"
    if loi is None:
        return _muc(ten, DU, "ERPNext (đích nhận đơn) trả lời")
    return _muc(
        ten, CANH_BAO,
        f"ERPNext (đích nhận đơn) KHÔNG trả lời ({loi}) — đơn vẫn chốt bình thường, "
        "đang nằm trong hàng chờ đẩy",
        "Bật lại ERPNext / kiểm ERPNEXT_URL. Hệ thống tự đẩy lại khi nối được; đơn "
        "thử quá 8 lần sẽ thành việc «ERPNext không nhận đơn» cho người xử lý",
    )


async def _erpnext_dich_day_tra_loi() -> str | None:
    """`None` khi ERPNext trả lời; ngược lại là lý do ngắn (không chứa bí mật)."""
    import httpx

    from agent import cau_hinh_dong

    url = (cau_hinh_dong.lay("ERPNEXT_URL") or "").rstrip("/")
    if not url:
        return "ERPNEXT_URL trống"
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.get(f"{url}/api/method/ping")
    except httpx.HTTPError as exc:
        return type(exc).__name__
    return None if r.status_code == 200 else f"HTTP {r.status_code}"


async def kiem_erp_song() -> dict:
    from agent.erp import nha_may

    try:
        if nha_may.la_adapter_erpnext():
            return doc_erp_song_adapter(await _erpnext_dich_day_tra_loi())
    except ValueError:
        pass  # mục «Chế độ ERP» đã CHẶN và nói cách sửa; ở đây đi đường cũ
    loai = (settings.erp_loai or "tep").strip().lower()
    if loai == "tep":
        return doc_erp_song(loai, None)
    if loai != "erpnext":
        # Không đoán là "trả lời" cho loại chưa có phép kiểm — đó là xanh giả.
        return _muc("ERP trả lời", CANH_BAO, f"chưa có phép kiểm sống cho {loai}",
                    "Mở ERP xem tận mắt, hoặc chạy python -m scripts.integrations.thu_erp")
    import httpx

    url = (settings.erpnext_url or "").rstrip("/")
    if not url:
        return doc_erp_song(loai, "ERPNEXT_URL trống")
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.get(f"{url}/api/method/ping")
        if r.status_code != 200:
            return doc_erp_song(loai, f"HTTP {r.status_code}")
    except httpx.HTTPError as exc:
        return doc_erp_song(loai, type(exc).__name__)
    return doc_erp_song(loai, None)


def doc_nguon_google(so_nguon: int, cau_hinh: dict, nguon_loi: list[str],
                     nhip_phut: float | None) -> dict:
    """
    Phần thuần: nguồn tri thức Google (BA-AI-01) có đang cập nhật kho không.

    Bốn kiểu hỏng, cả bốn đều im lặng nếu không có mục này: chưa dán khoá
    service account (đồng bộ tắt), khoá hỏng, một nguồn mất quyền, vòng nền
    đã chết. Trường hợp nào kho cũng đứng yên ở bản cũ — agent vẫn trả lời,
    chỉ là theo tài liệu tuần trước.
    """
    ten = "Nguồn tri thức Google"
    if so_nguon == 0:
        if cau_hinh.get("san_sang"):
            return _muc(ten, DU, "đã cấu hình service account, chưa thêm nguồn nào")
        return _muc(ten, DU, "chưa dùng (chưa cấu hình service account Google, chưa có nguồn)")
    if not cau_hinh.get("san_sang"):
        return _muc(ten, CANH_BAO,
                    f"{so_nguon} nguồn nhưng CHƯA CẤU HÌNH Google — kho không cập nhật. "
                    f"{cau_hinh.get('ly_do') or ''}".strip(),
                    "Dán khoá JSON của service account ở Trợ lý AI → Tri thức → Nguồn Google, "
                    "hoặc đặt GOOGLE_SERVICE_ACCOUNT_JSON trong .env")
    if nguon_loi:
        return _muc(ten, CANH_BAO,
                    f"{len(nguon_loi)}/{so_nguon} nguồn đồng bộ lỗi ({', '.join(nguon_loi[:3])})",
                    "Xem lỗi ở Trợ lý AI → Tri thức → Nguồn Google. Thường là chưa chia sẻ "
                    "tài liệu cho email service account")
    if nhip_phut is None or nhip_phut > 15:
        return _muc(ten, CANH_BAO,
                    "vòng đồng bộ không có nhịp tim mới"
                    + (f" ({nhip_phut:.0f} phút)" if nhip_phut is not None else ""),
                    "Khởi động lại ứng dụng (vai tat_ca hoặc worker)")
    return _muc(ten, DU, f"{so_nguon} nguồn, đồng bộ bình thường")


async def kiem_nguon_google() -> dict:
    from datetime import datetime, timezone

    from agent import cau_hinh_dong, db
    from agent.tri_thuc import dong_bo_google, google_api

    try:
        await db.init_db()
        await cau_hinh_dong.nap()
        rows = await db.fetch("SELECT ten, trang_thai FROM nguon_tri_thuc WHERE bat")
        nhip = await db.fetchrow(
            "SELECT last_seen_at FROM worker_heartbeats WHERE worker_name=$1",
            dong_bo_google.WORKER,
        )
    except Exception as exc:  # noqa: BLE001
        return _muc("Nguồn tri thức Google", CANH_BAO,
                    f"không hỏi được CSDL ({type(exc).__name__})",
                    "Khởi động PostgreSQL rồi chạy lại")
    nhip_phut = None
    if nhip and nhip.get("last_seen_at"):
        luc = nhip["last_seen_at"]
        if luc.tzinfo is None:
            luc = luc.replace(tzinfo=timezone.utc)
        nhip_phut = (datetime.now(timezone.utc) - luc).total_seconds() / 60
    return doc_nguon_google(
        len(rows), google_api.trang_thai_cau_hinh(),
        [str(r["ten"]) for r in rows if r["trang_thai"] == "loi"], nhip_phut,
    )


async def chay() -> int:
    muc = [
        kiem_bi_mat(), await kiem_khoa_api(), await kiem_embedding(),
        kiem_du_lieu_that(), kiem_ten_trong_prompt(),
        await kiem_kenh(), await kiem_callback_cong_khai(),
        await kiem_webhook_zalo_oa(), await kiem_cong_nen_tang(),
        await kiem_tai_khoan(), await kiem_kho_bi_mat_tai_khoan(),
        await kiem_bi_mat_sidecar(), await kiem_phien_zalo(),
        await kiem_outbox(), await kiem_ton_kho(),
        await kiem_che_do_erp(),
        await kiem_erp_song(), kiem_ghi_don(), await kiem_don_cu_ket(),
        kiem_van_chuyen(),
        await kiem_nguon_google(),
        await kiem_yeu_cau_chu_the(), kiem_thong_bao_ai(),
        kiem_sao_luu(), kiem_ma_hoa_sao_luu(),
        kiem_bao_dong(), kiem_nguoi_canh(), kiem_ping_con_song(),
        kiem_cookie(), kiem_cong(),
    ]

    dau = {CHAN: "[CHẶN]", CANH_BAO: "[cảnh báo]", DU: "[đủ]"}
    print("\nSẴN SÀNG CHẠY VỚI KHÁCH THẬT?\n" + "─" * 62)
    for m in muc:
        print(f"{dau[m['muc']]:<12} {m['ten']:<22} {m['ghi']}")
        if m["sua"] and m["muc"] != DU:
            for dong in m["sua"].split(". "):
                if dong.strip():
                    print(f"{'':<12} └─ {dong.strip()}")

    chan = [m for m in muc if m["muc"] == CHAN]
    canh = [m for m in muc if m["muc"] == CANH_BAO]
    print("─" * 62)
    if chan:
        print(f"CHƯA CHẠY ĐƯỢC: còn {len(chan)} việc CHẶN"
              + (f", {len(canh)} cảnh báo" if canh else ""))
        return 1
    if canh:
        print(f"Chạy được, nhưng còn {len(canh)} cảnh báo sẽ gây đau về sau.")
        return 0
    print("Đủ điều kiện chạy với khách thật.")
    return 0


def main() -> int:
    import asyncio
    return asyncio.run(chay())


if __name__ == "__main__":
    raise SystemExit(main())

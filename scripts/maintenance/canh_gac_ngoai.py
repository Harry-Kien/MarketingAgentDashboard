"""
Người canh BÊN NGOÀI — bắt cả trường hợp agent chết hẳn, và TỰ DỰNG LẠI.

    python -m scripts.maintenance.canh_gac_ngoai

VÌ SAO CẦN CÁI NÀY KHI ĐÃ CÓ agent/canh_gac.py
----------------------------------------------
Vòng canh gác kia chạy TRONG tiến trình agent. Nó phát hiện được suy giảm —
model chết, kênh mất kết nối, sao lưu cũ — nhưng không phát hiện được chính
tiến trình chết, vì lúc đó nó cũng chết theo.

Đó không phải chi tiết lý thuyết: tiến trình chết là kiểu hỏng TỆ NHẤT và
cũng THƯỜNG GẶP NHẤT — hết bộ nhớ, máy khởi động lại sau khi cập nhật, ai
đó đóng nhầm cửa sổ.

VÌ SAO KHÔNG CHỈ BÁO MÀ PHẢI DỰNG LẠI
------------------------------------
Đo được 06.09.2026: app và sidecar chết lúc 6h27, người canh gửi Telegram
đúng một lần lúc đổi trạng thái, rồi 5 tiếng khách nhắn vào hư không tới
khi có người mở terminal. Báo đúng mà không làm gì thì với khách cũng như
không báo. Nên khi app không trả lời HAI lần liên tiếp (10 phút), script
này tự gọi đúng bốn bước của `scripts.deployment.khoi_dong` — Docker, Postgres, app,
sidecar — và KHÔNG đụng tunnel hay `.env`: người canh không được tự đổi tên
miền công khai sau lưng người vận hành.

Hai lưới quanh việc dựng lại, vì dựng lại cũng có thể là sai:
  * chờ hai lần hỏng liên tiếp — một lần trượt mạng không được làm khởi động
    lại một app đang sống và làm rơi tin đang xử lý;
  * tối đa ba lần mỗi giờ — lỗi cấu hình mà cứ dựng lại là vòng lặp vô ích,
    lúc đó phải báo "bỏ cuộc" để người vào xem.

ĐẶT LỊCH / VÒNG LẶP ĐA NỀN TẢNG
--------------------------------
Môi trường phát triển & vận hành cục bộ (Windows / macOS / Linux — không phụ
thuộc bộ lập lịch riêng của từng hệ điều hành):

    python -m scripts.deployment.khoi_dong --khong-tunnel   bật đồng bộ DB, App, Sidecar và Watchdog (60s)
    python -m scripts.deployment.khoi_dong --dung           dừng sạch Watchdog và dịch vụ (không tự bật lại)
    python -m scripts.maintenance.canh_gac_ngoai --vong     chạy riêng vòng Watchdog (mặc định 60 giây)

Tùy chọn cho máy chủ đơn cần tự dựng lại sau khi khởi động lại máy:
- Windows — Task Scheduler: `scripts/canh_gac_ngoai.bat` (chạy mỗi 5 phút)
- Linux — cron: `*/5 * * * * cd /duong/dan/du-an && .venv/bin/python -m scripts.maintenance.canh_gac_ngoai`
- macOS — LaunchAgent: gọi `.venv/bin/python -u -m scripts.maintenance.canh_gac_ngoai` với `AbandonProcessGroup`
- VPS Docker: dùng `trien_khai/mau/compose.cua_hang.yml` (`restart: unless-stopped`)

CỐ Ý KHÔNG DÙNG CSDL
--------------------
Script này phải chạy được cả khi Postgres chết. Trạng thái lần trước lưu
vào một file cạnh nó, không lưu vào bảng — dùng CSDL ở đây là để người canh
chết chung với thứ nó đang canh.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.config import settings  # noqa: E402
from scripts.development import tach_roi  # noqa: E402

DIA_CHI = "http://127.0.0.1:8000/healthz"
CHO_GIAY = 10
# Trạng thái lần trước — file, không phải CSDL. Xem phần đầu.
TRANG_THAI = ROOT / "data" / ".canh_gac_ngoai"
KHOA_VONG = ROOT / "data" / ".canh_gac_ngoai.lock"
PID_CANH_GAC = ROOT / "data" / ".canh_gac_ngoai.pid"
NHAT_KY = ROOT / "data" / "canh_gac_ngoai.log"
DAU_HIEU_CANH_GAC = ("canh_gac_ngoai", "--vong")
CHU_KY_MAC_DINH = 60
GIOI_HAN_LOG_BYTE = 1048576

# Hỏng liên tiếp bao nhiêu lần thì dựng lại, và tối đa bao nhiêu lần một giờ.
NGUONG_DUNG_LAI = 2
TOI_DA_MOI_GIO = 3
_VN = timezone(timedelta(hours=7))

TIEU_DE = {
    "hong": "Agent KHÔNG PHẢN HỒI",
    "phuc_hoi": "Agent đã sống lại",
    "tu_dung_lai": "Agent chết — đã tự dựng lại",
    "tu_dung_lai_hong": "Agent chết — tự dựng lại THẤT BẠI",
    "bo_cuoc": f"Agent chết — đã dựng lại {TOI_DA_MOI_GIO} lần trong một giờ, bỏ cuộc",
}


def doc_trang_thai(tho: str) -> dict:
    """
    Trạng thái lần trước. Nhận cả dạng cũ (chỉ 'tot'/'hong') lẫn JSON.

    Dạng cũ vẫn phải hiểu được: máy đang chạy có sẵn file 'tot' hoặc
    'hong', và lần chạy đầu sau khi cập nhật không được coi đó là rác.
    """
    tho = (tho or "").strip()
    mac_dinh = {
        "trang_thai": "", "hong_lien_tiep": 0, "dung_lai": [], "da_bo_cuoc": False,
        "sidecar_dung_lai": [], "sidecar_bo_cuoc": False,
        "chu_dong_dung": False, "sidecar_chu_dong_dung": False,
    }
    if tho in ("tot", "hong"):
        return {**mac_dinh, "trang_thai": tho, "hong_lien_tiep": 1 if tho == "hong" else 0}
    try:
        d = json.loads(tho)
    except ValueError:
        return mac_dinh
    if not isinstance(d, dict):
        return mac_dinh
    return {
        "trang_thai": str(d.get("trang_thai") or ""),
        "hong_lien_tiep": int(d.get("hong_lien_tiep") or 0),
        "dung_lai": [str(x) for x in (d.get("dung_lai") or [])],
        "da_bo_cuoc": bool(d.get("da_bo_cuoc")),
        "sidecar_dung_lai": [str(x) for x in (d.get("sidecar_dung_lai") or [])],
        "sidecar_bo_cuoc": bool(d.get("sidecar_bo_cuoc")),
        "chu_dong_dung": bool(d.get("chu_dong_dung")),
        "sidecar_chu_dong_dung": bool(d.get("sidecar_chu_dong_dung")),
    }


def _trong_mot_gio(moc: list[str], bay_gio: datetime) -> list[str]:
    ra = []
    for m in moc:
        try:
            if bay_gio - datetime.fromisoformat(m) < timedelta(hours=1):
                ra.append(m)
        except ValueError:
            continue
    return ra


def quyet_dinh(truoc: dict, *, song: bool, bay_gio: datetime) -> tuple[dict, str | None]:
    """
    Hàm THUẦN: từ trạng thái trước và kết quả thăm dò, quyết định làm gì.

    Trả về (trạng thái mới, việc) với việc là một trong:
      None            không làm gì (vẫn tốt, đang dừng chủ động, hoặc đã báo rồi)
      "bao_hong"      lần hỏng đầu — báo, chưa dựng lại
      "dung_lai"      hỏng đủ số lần và còn lượt trong giờ — dựng lại
      "bo_cuoc"       hết lượt trong giờ — báo một lần rồi im
      "bao_phuc_hoi"  sống lại sau khi hỏng
    """
    dung_lai = _trong_mot_gio(truoc.get("dung_lai", []), bay_gio)
    giu_phu = {
        "sidecar_dung_lai": [str(x) for x in (truoc.get("sidecar_dung_lai") or [])],
        "sidecar_bo_cuoc": bool(truoc.get("sidecar_bo_cuoc")),
        "chu_dong_dung": bool(truoc.get("chu_dong_dung")),
        "sidecar_chu_dong_dung": bool(truoc.get("sidecar_chu_dong_dung")),
    }
    if giu_phu["chu_dong_dung"]:
        return {**truoc, "dung_lai": dung_lai, **giu_phu}, None
    if song:
        moi = {"trang_thai": "tot", "hong_lien_tiep": 0, "dung_lai": dung_lai,
               "da_bo_cuoc": False, **giu_phu}
        return moi, ("bao_phuc_hoi" if truoc.get("trang_thai") == "hong" else None)

    hong = int(truoc.get("hong_lien_tiep") or 0) + 1
    moi = {"trang_thai": "hong", "hong_lien_tiep": hong, "dung_lai": dung_lai,
           "da_bo_cuoc": bool(truoc.get("da_bo_cuoc")), **giu_phu}
    if hong < NGUONG_DUNG_LAI:
        return moi, ("bao_hong" if truoc.get("trang_thai") != "hong" else None)
    if len(dung_lai) < TOI_DA_MOI_GIO:
        moi["dung_lai"] = [*dung_lai, bay_gio.isoformat()]
        return moi, "dung_lai"
    if not moi["da_bo_cuoc"]:
        moi["da_bo_cuoc"] = True
        return moi, "bo_cuoc"
    return moi, None


def _tep_khoa_trang_thai() -> Path:
    """Khoá cạnh file trạng thái để test dùng `tmp_path` không chạm `data/` thật."""
    return TRANG_THAI.parent / f".{TRANG_THAI.name.lstrip('.')}.state.lock"


def _doc_truoc() -> dict:
    try:
        return doc_trang_thai(TRANG_THAI.read_text(encoding="utf-8"))
    except OSError:
        return doc_trang_thai("")


def _ghi(trang_thai: dict) -> None:
    """
    Ghi trạng thái nguyên tử dưới khoá tệp, bảo toàn cờ dừng chủ động vừa được đặt song song.

    Nếu lệnh `khoi_dong --dung` hoặc `chay_sidecar_zalo --dung` vừa bật cờ dừng
    trong lúc lượt canh gác đang chạy dở, lượt canh gác không được ghi đè mất cờ ấy.
    """
    try:
        with tach_roi.khoa_tep(_tep_khoa_trang_thai(), cho_giay=5.0):
            hien_tai = _doc_truoc()
            luu = {
                **doc_trang_thai(""),
                **trang_thai,
                "chu_dong_dung": bool(
                    hien_tai.get("chu_dong_dung") or trang_thai.get("chu_dong_dung")
                ),
                "sidecar_chu_dong_dung": bool(
                    hien_tai.get("sidecar_chu_dong_dung")
                    or trang_thai.get("sidecar_chu_dong_dung")
                ),
            }
            tach_roi.ghi_nguyen_tu(TRANG_THAI, json.dumps(luu, ensure_ascii=False))
    except (OSError, TimeoutError):
        pass


def dat_co_dung(*, he_thong: bool | None = None, sidecar: bool | None = None) -> dict:
    """Đặt hoặc gỡ cờ dừng chủ động một cách nguyên tử, dùng chung cho `khoi_dong` và `chay_sidecar_zalo`."""
    with tach_roi.khoa_tep(_tep_khoa_trang_thai(), cho_giay=5.0):
        moi = _doc_truoc()
        if he_thong is not None:
            moi["chu_dong_dung"] = bool(he_thong)
            if he_thong:
                moi["hong_lien_tiep"] = 0
        if sidecar is not None:
            moi["sidecar_chu_dong_dung"] = bool(sidecar)
        tach_roi.ghi_nguyen_tu(TRANG_THAI, json.dumps(moi, ensure_ascii=False))
        return moi


def _dang_chu_dong_dung(*, chi_sidecar: bool = False) -> bool:
    tt = _doc_truoc()
    return bool(tt.get("chu_dong_dung") or (chi_sidecar and tt.get("sidecar_chu_dong_dung")))


def _bao(muc_do: str, chi_tiet: str) -> None:
    print(f"[{muc_do}] {chi_tiet}")
    if not settings.canh_gac_webhook:
        return
    # Dùng CHUNG bộ dựng gói tin với canh_gac trong app: một mẫu cấu hình
    # cho cả hai đường báo động, không phải khai hai lần rồi lệch nhau.
    from agent.canh_gac import dung_goi_bao_dong

    goi = json.dumps(dung_goi_bao_dong(
        {
            "muc_do": muc_do,
            "tieu_de": TIEU_DE.get(muc_do, muc_do),
            "chi_tiet": chi_tiet,
            "nguon": "canh_gac_ngoai",
        },
        mau=settings.canh_gac_goi_tin,
    ), ensure_ascii=False).encode()
    yeu_cau = urllib.request.Request(
        settings.canh_gac_webhook, data=goi,
        headers={"Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(yeu_cau, timeout=15).close()
    except (urllib.error.URLError, OSError) as exc:
        # Báo động gửi hỏng thì in ra rồi thôi. Người canh không được chết
        # vì nơi nhận báo động đang hỏng.
        print(f"  (không gửi được báo động: {exc})")


def ping_con_song(song: bool, url: str | None = None) -> str:
    """
    Báo "còn sống" ra ngoài máy (Healthchecks: GET <url>, hỏng thì <url>/fail).

    Báo động thường (`_bao`) chạy TRÊN máy này — máy tắt là nó tắt theo, và
    đo được 03.09 và 14.09.2026: máy tắt hàng giờ, không một tin báo nào. Ping
    đảo chiều: im lặng mới là tín hiệu, và bên nhận nằm ở nơi khác.

    Không bao giờ ném, không in URL (URL là bí mật — ai có nó là ping giả).
    """
    url = (url if url is not None else settings.canh_gac_ping_url).strip()
    if not url:
        return "bỏ qua (chưa đặt CANH_GAC_PING_URL)"
    dich = url.rstrip("/") + ("" if song else "/fail")
    try:
        urllib.request.urlopen(urllib.request.Request(dich, method="GET"), timeout=10).close()
        return "đã ping" + ("" if song else " /fail")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return f"ping hỏng: {type(exc).__name__}"


def _song() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(DIA_CHI, timeout=CHO_GIAY) as r:
            return r.status == 200, f"HTTP {r.status}"
    except (urllib.error.URLError, OSError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


def dung_lai() -> tuple[bool, str]:
    """
    Dựng lại bằng đúng bốn bước của `khoi_dong`, KHÔNG đụng tunnel.

    Gọi hàm chứ không gọi `python -m scripts.deployment.khoi_dong`: lệnh đó còn bước
    tunnel, và tuỳ cờ nó ghi lại `PUBLIC_BASE_URL` trong `.env`. Người canh
    không được đổi cấu hình công khai sau lưng người vận hành — nó chỉ được
    làm đúng việc "bật lại thứ đã chết".
    """
    from scripts.deployment import khoi_dong as k

    ket: list[str] = []
    for ten, buoc in (("Docker", k.buoc_docker), ("Postgres", k.buoc_csdl),
                      ("app", lambda: k.buoc_app(bat_lai=True)), ("sidecar", k.buoc_sidecar)):
        ok, mo_ta = buoc()
        ket.append(f"{ten}: {mo_ta}")
        # In NGAY từng bước: lượt bị Task Scheduler dừng giữa chừng (23.10.2026,
        # nhiều lượt chỉ để lại dòng mốc giờ trống) vẫn để lại dấu nó dừng ở đâu.
        print(f"  · {ten}: {mo_ta}", flush=True)
        if not ok:
            return False, " · ".join(ket)
    return True, " · ".join(ket)


def _song_sau_dung_lai() -> bool:
    return _song()[0]




def _sidecar_song() -> bool:
    try:
        with urllib.request.urlopen(
                (settings.zalo_sidecar_url or "http://127.0.0.1:3210").rstrip("/") + "/healthz", timeout=CHO_GIAY) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _can_sidecar() -> bool:
    """
    Máy này có dùng Zalo cá nhân không — đọc CẤU HÌNH, không đọc CSDL.

    Hỏi bảng `channel_accounts` thì đúng hơn về mặt ngữ nghĩa, nhưng nó
    làm người canh chết chung với thứ nó đang canh: Postgres sập là lúc
    người canh cần chạy nhất. `tests/unit/platform/test_canh_gac.py` canh đúng ràng buộc
    ấy và đã bắt được bản nháp đầu của hàm này.

    `zalo_sidecar_secret` rỗng nghĩa là sidecar chưa từng được cấu hình —
    nó không chạy là ĐÚNG, và báo động ở đó là đỏ vĩnh viễn.
    """
    return bool((settings.zalo_sidecar_secret or "").strip())


def _bat_sidecar() -> tuple[bool, str]:
    from scripts.deployment import khoi_dong as k

    return k.buoc_sidecar()


def quyet_dinh_sidecar(truoc: dict, *, song: bool, bay_gio: datetime) -> tuple[dict, str | None]:
    """
    Phần thuần: sidecar chết một mình thì bật lại, tối đa `TOI_DA_MOI_GIO` lần/giờ.

    Nếu người dùng đang chủ động dừng hệ thống hoặc dừng riêng sidecar thì
    tuyệt đối không bật lại.
    """
    moc = _trong_mot_gio(truoc.get("sidecar_dung_lai", []), bay_gio)
    if truoc.get("chu_dong_dung") or truoc.get("sidecar_chu_dong_dung"):
        return {**truoc, "sidecar_dung_lai": moc}, None
    if song:
        return {**truoc, "sidecar_dung_lai": moc, "sidecar_bo_cuoc": False}, None
    if len(moc) < TOI_DA_MOI_GIO:
        return {
            **truoc,
            "sidecar_dung_lai": [*moc, bay_gio.isoformat()],
            "sidecar_bo_cuoc": False,
        }, "bat_lai"
    if not truoc.get("sidecar_bo_cuoc"):
        return {**truoc, "sidecar_dung_lai": moc, "sidecar_bo_cuoc": True}, "bo_cuoc"
    return {**truoc, "sidecar_dung_lai": moc, "sidecar_bo_cuoc": True}, None


def _lo_sidecar() -> None:
    """
    Sidecar chết MỘT MÌNH thì bật riêng nó, không dựng lại cả chuỗi.

    LỖI THẬT, đo được 08.09.2026: sidecar chết, app vẫn trả healthz 200,
    nên `_song()` nói "sống" và người canh không làm gì. `dung_lai()` vốn
    đã có bước sidecar — nó chỉ không bao giờ chạy, vì cửa vào là "app
    chết". Chỗ hỏng nằm ở phát hiện, không ở dựng lại.

    Nặng hơn vẻ ngoài của nó: khi chưa có HTTPS công khai thì Zalo cá nhân
    là kênh DUY NHẤT còn nhận được tin, nên sidecar chết là hệ thống không
    nhận tin từ đâu cả — mà mọi đèn vẫn xanh.

    Không gọi `dung_lai()`: hàm ấy tắt và bật lại app. App đang phục vụ tốt
    mà bị tắt vì sidecar chết là tự tạo một khoảng chết thứ hai để chữa
    khoảng chết thứ nhất.
    """
    if not _can_sidecar():
        return
    truoc = _doc_truoc()
    if truoc.get("chu_dong_dung") or truoc.get("sidecar_chu_dong_dung"):
        return
    moi, viec = quyet_dinh_sidecar(truoc, song=_sidecar_song(), bay_gio=datetime.now(_VN))
    if viec is None:
        if truoc.get("sidecar_bo_cuoc") != moi.get("sidecar_bo_cuoc"):
            _ghi(moi)
        return
    if _dang_chu_dong_dung(chi_sidecar=True):
        return
    _ghi(moi)
    if viec == "bo_cuoc":
        _bao(
            "bo_cuoc",
            f"sidecar Zalo đã thử bật lại {TOI_DA_MOI_GIO} lần trong một giờ nhưng vẫn không sống "
            "— kiểm tra sidecar.log hoặc chạy python -m scripts.integrations.chay_sidecar_zalo --hien.",
        )
        return
    if _dang_chu_dong_dung(chi_sidecar=True):
        return
    ok, mo_ta = _bat_sidecar()
    if ok:
        # Chữa xong vẫn phải báo: tự chữa trong im lặng thì không ai biết
        # nó hay chết ở đâu, và cũng không ai đi tìm nguyên nhân gốc.
        _bao("tu_dung_lai", f"sidecar Zalo đã chết một mình — đã bật lại ({mo_ta})")
    else:
        _bao("hong", f"sidecar Zalo chết và KHÔNG bật lại được ({mo_ta}). "
                     "Kênh Zalo cá nhân đang đứt — chạy "
                     "python -m scripts.integrations.chay_sidecar_zalo --hien để xem lỗi.")


TRANG_THAI_CONG_KHAI = ROOT / "data" / ".noi_lai_facebook"
NOI_LAI_TOI_DA_MOI_GIO = 3


def quyet_dinh_cong_khai(url: str, song: bool, moc: list[str],
                         bay_gio: datetime) -> tuple[str | None, list[str]]:
    """
    Phần thuần: địa chỉ công khai chết thì có bật `noi_lai_facebook` không.

    Trả (việc, mốc mới) với việc: None | "noi_lai" | "bo_cuoc".
    Không phải https (đã chọn chạy nội bộ, `khoi_dong --khong-tunnel`) thì
    không đụng: người vận hành CỐ Ý không có cổng công khai.
    """
    if not url.startswith("https://") or song:
        return None, moc
    con = _trong_mot_gio(moc, bay_gio)
    if len(con) >= NOI_LAI_TOI_DA_MOI_GIO:
        return "bo_cuoc", con
    return "noi_lai", [*con, bay_gio.isoformat()]


def _lo_cong_khai() -> None:
    """
    Tunnel chết thì bật `scripts.integrations.noi_lai_facebook` TÁCH RỜI: dựng lại tunnel
    và tự khai địa chỉ mới với Meta. Đo 25.10.2026: Meta gọi một tên miền
    tunnel đã chết từ lâu, Facebook không nhận tin khách nào, không gì báo
    đỏ — vì app vẫn sống, người canh chỉ nhìn app.

    Tách rời vì việc ấy mất 1–3 phút (chờ tunnel, bật lại app) mà lượt canh
    chỉ có 3 phút trước khi Task Scheduler dừng nó.
    """
    from scripts.integrations import noi_lai_facebook as nl
    from scripts.deployment.chay_tunnel import _doc_env

    url = _doc_env("PUBLIC_BASE_URL")
    if not url.startswith("https://"):
        return
    try:
        moc = json.loads(TRANG_THAI_CONG_KHAI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        moc = []
    viec, moc = quyet_dinh_cong_khai(url, nl.cong_khai_song_nhanh(url, timeout=8.0), moc,
                                     datetime.now(_VN))
    if viec is None:
        return
    TRANG_THAI_CONG_KHAI.write_text(json.dumps(moc), encoding="utf-8")
    if viec == "bo_cuoc":
        _bao("hong", f"địa chỉ công khai {url} vẫn chết sau {NOI_LAI_TOI_DA_MOI_GIO} lần dựng "
                     "lại tunnel trong một giờ — Facebook/Zalo OA không nhận được tin. "
                     "Xem data/noi_lai_facebook.log; lâu dài: lên VPS (docs/deployment/len-vps.md).")
        return
    from scripts.development import tach_roi

    exe, them = tach_roi.python_that(ROOT / ".venv" / "Scripts" / "python.exe") \
        if sys.platform == "win32" else (sys.executable, {})
    import os

    tach_roi.bat([exe, "-m", "scripts.integrations.noi_lai_facebook"], cwd=ROOT,
                 nhat_ky=ROOT / "data" / "noi_lai_facebook.out",
                 env={**os.environ, **them})
    _bao("tu_dung_lai", f"địa chỉ công khai {url} không trả lời — đã bật dựng lại tunnel "
                        "và tự khai với Meta (kết quả: data/noi_lai_facebook.log)")


THU_PHUC_HOI_MOI_NGAY = 7


def can_thu_phuc_hoi(tuoi_dau_moc_ngay: float | None, tuoi_lan_thu_ngay: float | None) -> bool:
    """
    Phần thuần: tới lúc tự thử phục hồi bản sao lưu chưa.

    Dấu mốc ĐẠT cũ hơn 7 ngày (hoặc chưa có) VÀ lần THỬ gần nhất (kể cả hỏng)
    đã quá 1 ngày — thử hỏng thì mai thử lại, không thử mỗi 5 phút.
    """
    if tuoi_dau_moc_ngay is not None and tuoi_dau_moc_ngay < THU_PHUC_HOI_MOI_NGAY:
        return False
    return tuoi_lan_thu_ngay is None or tuoi_lan_thu_ngay >= 1


def _lo_thu_phuc_hoi() -> None:
    """
    Tự chứng minh bản sao lưu dùng được, mỗi tuần một lần.

    Một lần thử phục hồi từ tháng trước không nói gì về bản sao lưu hôm nay —
    và việc "nhớ chạy tay mỗi tuần" là việc không ai làm. Chạy TÁCH RỜI: dựng
    CSDL tạm mất vài chục giây, lượt canh chỉ có 3 phút.
    """
    import os
    import time

    def tuoi(p: Path) -> float | None:
        return (time.time() - p.stat().st_mtime) / 86400 if p.exists() else None

    moc, lan = ROOT / "data" / ".thu_phuc_hoi", ROOT / "data" / ".thu_phuc_hoi_lan_thu"
    if not can_thu_phuc_hoi(tuoi(moc), tuoi(lan)):
        return
    lan.write_text(datetime.now(_VN).isoformat(), encoding="utf-8")
    from scripts.development import tach_roi

    exe, them = tach_roi.python_that(ROOT / ".venv" / "Scripts" / "python.exe") \
        if sys.platform == "win32" else (sys.executable, {})
    tach_roi.bat([exe, "-m", "scripts.maintenance.sao_luu", "--thu-phuc-hoi"], cwd=ROOT,
                 nhat_ky=ROOT / "data" / "thu_phuc_hoi.out", env={**os.environ, **them})
    print("[thu_phuc_hoi] đã bật thử phục hồi bản sao lưu (kết quả: data/thu_phuc_hoi.out)",
          flush=True)


def main() -> int:
    truoc = _doc_truoc()
    if truoc.get("chu_dong_dung"):
        print("[tam_dung] hệ thống đang dừng chủ động — bỏ qua kiểm tra và dựng lại", flush=True)
        return 0
    song, ly_do = _song()
    moi, viec = quyet_dinh(truoc, song=song, bay_gio=datetime.now(_VN))

    if viec == "bao_hong":
        _bao("hong", f"{DIA_CHI} không trả lời trong {CHO_GIAY}s — {ly_do}. "
                     f"Lần sau còn hỏng sẽ tự dựng lại.")
    elif viec == "dung_lai":
        if _dang_chu_dong_dung():
            print("[tam_dung] hệ thống vừa dừng chủ động — huỷ dựng lại", flush=True)
            return 0
        print(f"[dang_dung_lai] {ly_do}", flush=True)
        ok, mo_ta = dung_lai()
        if ok and _song_sau_dung_lai():
            _bao("tu_dung_lai", f"{ly_do} → {mo_ta}")
            moi = {**moi, "trang_thai": "tot", "hong_lien_tiep": 0}
            song = True
        else:
            _bao("tu_dung_lai_hong", f"{ly_do} → {mo_ta}")
    elif viec == "bo_cuoc":
        _bao("bo_cuoc", f"{ly_do}. Đã dựng lại {TOI_DA_MOI_GIO} lần trong một giờ mà vẫn chết — "
                        "cần người xem app.log và chạy python -m scripts.maintenance.san_sang")
    elif viec == "bao_phuc_hoi":
        _bao("phuc_hoi", f"{DIA_CHI} trả lời bình thường trở lại")
    else:
        print(f"[{moi['trang_thai']}] {ly_do}")

    _ghi(moi)

    # Chỉ khi app SỐNG. App chết thì `dung_lai()` đã dựng cả bốn bước, và
    # bật riêng thêm lần nữa là hai tiến trình sidecar tranh cổng 3210.
    if song:
        _lo_sidecar()
        try:
            _lo_cong_khai()
        except Exception as exc:  # noqa: BLE001 — canh cổng hỏng không được chặn ghi trạng thái
            print(f"[hong] canh địa chỉ công khai lỗi: {type(exc).__name__}: {exc}", flush=True)
        try:
            _lo_thu_phuc_hoi()
        except Exception as exc:  # noqa: BLE001 — cùng lý do
            print(f"[hong] tự thử phục hồi lỗi: {type(exc).__name__}: {exc}", flush=True)

    print(f"[ping] {ping_con_song(song)}", flush=True)
    # Mã thoát khác 0 khi hỏng, để Task Scheduler và cron cũng biết.
    return 0 if song else 1


def xoay_nhat_ky(duong: Path = NHAT_KY, gioi_han: int = GIOI_HAN_LOG_BYTE) -> None:
    """Xoay tệp nhật ký quá 1 MB sang `.1` (tương đương bản `.bat` trên Windows, chạy được cả 3 HĐH)."""
    try:
        if duong.exists() and duong.stat().st_size > gioi_han:
            os.replace(duong, duong.with_name(duong.name + ".1"))
    except OSError:
        # Trên Windows file đang mở bởi stdout có thể không đổi tên được — bỏ qua an toàn.
        pass


def canh_gac_dang_chay() -> int | None:
    """Trả PID của vòng Watchdog đang chạy nếu còn sống và đúng danh tính; tự dọn PID cũ/trùng."""
    pid = tach_roi.doc_pid(PID_CANH_GAC)
    if pid is None:
        return None
    if tach_roi.la_tien_trinh_hop_le(pid, *DAU_HIEU_CANH_GAC):
        return pid
    tach_roi.xoa_pid(PID_CANH_GAC, chi_neu_pid=pid)
    return None


def dung_canh_gac() -> tuple[bool, str]:
    """Dừng sạch vòng Watchdog nền (nếu đang chạy) sau khi xác minh đúng PID."""
    pid = canh_gac_dang_chay()
    if pid is None:
        return True, "không chạy"
    ok = tach_roi.dung_tien_trinh(pid, *DAU_HIEU_CANH_GAC, cho_giay=8.0)
    if ok:
        tach_roi.xoa_pid(PID_CANH_GAC, chi_neu_pid=pid)
        return True, f"đã dừng (PID {pid})"
    return False, f"không dừng được PID {pid}"


def chay_vong(chu_ky: int = CHU_KY_MAC_DINH, *, toi_da_vong: int | None = None) -> int:
    """
    Chạy Watchdog định kỳ đa nền tảng (mặc định 60 giây), bảo đảm duy nhất 1 tiến trình.

    Khóa cấp HĐH (`KHOA_VONG`) chặn triệt để tình trạng hai lệnh khởi động song song
    tạo ra hai tiến trình Watchdog trùng nhau; tín hiệu SIGTERM/SIGINT đánh thức ngay
    không chờ hết chu kỳ ngủ.
    """
    nhip = max(10, int(chu_ky))
    try:
        khoa = tach_roi.khoa_tep(KHOA_VONG, cho_giay=0.0)
        khoa.__enter__()
    except TimeoutError:
        print("[bo_qua] người canh bên ngoài đã có tiến trình khác đang chạy", flush=True)
        return 0

    dung_ev = threading.Event()
    cu_sigterm = None
    cu_sigint = None

    def _nhan_tin_hieu(_so: int, _khung: object) -> None:
        dung_ev.set()

    try:
        tach_roi.ghi_pid(PID_CANH_GAC, os.getpid(), dau_hieu="scripts.maintenance.canh_gac_ngoai --vong")
        if threading.current_thread() is threading.main_thread():
            cu_sigint = signal.signal(signal.SIGINT, _nhan_tin_hieu)
            if hasattr(signal, "SIGTERM"):
                cu_sigterm = signal.signal(signal.SIGTERM, _nhan_tin_hieu)

        print(f"[bat_dau] vòng canh gác đa nền tảng (PID {os.getpid()}, chu kỳ {nhip}s)", flush=True)
        vong = 0
        while not dung_ev.is_set():
            if _doc_truoc().get("chu_dong_dung"):
                print("[tam_dung] hệ thống đang dừng chủ động — thoát vòng canh gác", flush=True)
                break
            moc = datetime.now(_VN).strftime("%Y-%m-%d %H:%M:%S %z")
            print(f"[{moc}]", flush=True)
            try:
                main()
            except Exception as exc:  # noqa: BLE001 — vòng canh không được chết vì lỗi lẻ
                print(f"[hong] lỗi lượt canh gác: {type(exc).__name__}: {exc}", flush=True)
            vong += 1
            if toi_da_vong is not None and vong >= toi_da_vong:
                break
            if _doc_truoc().get("chu_dong_dung"):
                print("[tam_dung] phát hiện dừng chủ động — thoát vòng canh gác", flush=True)
                break
            dung_ev.wait(timeout=nhip)
        print(f"[ket_thuc] dừng vòng canh gác (PID {os.getpid()})", flush=True)
        return 0
    finally:
        if threading.current_thread() is threading.main_thread():
            if cu_sigint is not None:
                signal.signal(signal.SIGINT, cu_sigint)
            if cu_sigterm is not None and hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, cu_sigterm)
        tach_roi.xoa_pid(PID_CANH_GAC, chi_neu_pid=os.getpid())
        khoa.__exit__(None, None, None)


def _chay_cli(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--vong" not in args:
        return main()
    chu_ky = CHU_KY_MAC_DINH
    for i, a in enumerate(args):
        if a == "--chu-ky" and i + 1 < len(args) and args[i + 1].isdigit():
            chu_ky = int(args[i + 1])
        elif a.startswith("--chu-ky=") and a.split("=", 1)[1].isdigit():
            chu_ky = int(a.split("=", 1)[1])
    return chay_vong(chu_ky=chu_ky)


if __name__ == "__main__":
    raise SystemExit(_chay_cli())

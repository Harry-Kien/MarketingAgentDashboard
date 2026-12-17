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

ĐẶT LỊCH
--------
Windows — Task Scheduler, chạy mỗi 5 phút bằng `scripts/canh_gac_ngoai.bat`
(file .bat cố ý không dấu; xem chú thích trong đó):

    schtasks /create /tn "CanhGacMarketingAgent" /sc minute /mo 5 ^
      /tr "D:\\Marketing Dasbhboard CSKH\\scripts\\canh_gac_ngoai.bat" /st 00:00

Linux — cron:

    */5 * * * * cd /duong/dan/du-an && .venv/bin/python -m scripts.maintenance.canh_gac_ngoai

CỐ Ý KHÔNG DÙNG CSDL
--------------------
Script này phải chạy được cả khi Postgres chết. Trạng thái lần trước lưu
vào một file cạnh nó, không lưu vào bảng — dùng CSDL ở đây là để người canh
chết chung với thứ nó đang canh.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.config import settings  # noqa: E402

DIA_CHI = "http://127.0.0.1:8000/healthz"
CHO_GIAY = 10
# Trạng thái lần trước — file, không phải CSDL. Xem phần đầu.
TRANG_THAI = ROOT / "data" / ".canh_gac_ngoai"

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
    mac_dinh = {"trang_thai": "", "hong_lien_tiep": 0, "dung_lai": [], "da_bo_cuoc": False}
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
      None            không làm gì (vẫn tốt, hoặc vẫn hỏng nhưng đã báo rồi)
      "bao_hong"      lần hỏng đầu — báo, chưa dựng lại
      "dung_lai"      hỏng đủ số lần và còn lượt trong giờ — dựng lại
      "bo_cuoc"       hết lượt trong giờ — báo một lần rồi im
      "bao_phuc_hoi"  sống lại sau khi hỏng
    """
    dung_lai = _trong_mot_gio(truoc.get("dung_lai", []), bay_gio)
    if song:
        moi = {"trang_thai": "tot", "hong_lien_tiep": 0, "dung_lai": dung_lai, "da_bo_cuoc": False}
        return moi, ("bao_phuc_hoi" if truoc.get("trang_thai") == "hong" else None)

    hong = int(truoc.get("hong_lien_tiep") or 0) + 1
    moi = {"trang_thai": "hong", "hong_lien_tiep": hong, "dung_lai": dung_lai,
           "da_bo_cuoc": bool(truoc.get("da_bo_cuoc"))}
    if hong < NGUONG_DUNG_LAI:
        return moi, ("bao_hong" if truoc.get("trang_thai") != "hong" else None)
    if len(dung_lai) < TOI_DA_MOI_GIO:
        moi["dung_lai"] = [*dung_lai, bay_gio.isoformat()]
        return moi, "dung_lai"
    if not moi["da_bo_cuoc"]:
        moi["da_bo_cuoc"] = True
        return moi, "bo_cuoc"
    return moi, None


def _doc_truoc() -> dict:
    try:
        return doc_trang_thai(TRANG_THAI.read_text(encoding="utf-8"))
    except OSError:
        return doc_trang_thai("")


def _ghi(trang_thai: dict) -> None:
    try:
        TRANG_THAI.parent.mkdir(parents=True, exist_ok=True)
        TRANG_THAI.write_text(json.dumps(trang_thai, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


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
    if _sidecar_song() or not _can_sidecar():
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
    song, ly_do = _song()
    moi, viec = quyet_dinh(truoc, song=song, bay_gio=datetime.now(_VN))

    if viec == "bao_hong":
        _bao("hong", f"{DIA_CHI} không trả lời trong {CHO_GIAY}s — {ly_do}. "
                     f"Lần sau còn hỏng sẽ tự dựng lại.")
    elif viec == "dung_lai":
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

    _ghi(moi)
    print(f"[ping] {ping_con_song(song)}", flush=True)
    # Mã thoát khác 0 khi hỏng, để Task Scheduler và cron cũng biết.
    return 0 if song else 1


if __name__ == "__main__":
    raise SystemExit(main())

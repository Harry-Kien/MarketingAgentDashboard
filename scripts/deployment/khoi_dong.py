"""
Dựng cả hệ thống bằng MỘT lệnh, và nói thẳng cái nào chưa lên.

    python -m scripts.deployment.khoi_dong                  có cổng công khai + Watchdog (60s)
    python -m scripts.deployment.khoi_dong --khong-tunnel   chạy nội bộ + Watchdog (60s)
    python -m scripts.deployment.khoi_dong --khong-canh-gac chạy không bật Watchdog nền
    python -m scripts.deployment.khoi_dong --dung           chủ động dừng sạch Watchdog, Tunnel, Sidecar, App
    python -m scripts.deployment.khoi_dong --dung --ca-docker dừng thêm cả container Postgres + n8n

CHẠY KHÔNG TUNNEL CÓ ĐƯỢC KHÔNG — ĐƯỢC
--------------------------------------
`PUBLIC_BASE_URL=http://host.docker.internal:8000` là mặc định xuất xưởng
trong `.env.example`. Không tunnel là một LỰA CHỌN, không phải sự cố.

Cái vẫn chạy đầy đủ:

    Zalo cá nhân   sidecar gọi thẳng 127.0.0.1:8000, không đi qua tunnel.
                   Đo được: 34/39 tin khách vào bằng đúng đường này.
    Dashboard, agent tự trả lời, ERP, sao lưu

Cái mất — và chỉ mất CHIỀU NHẬN:

    Zalo OA, Facebook   máy chủ của họ gọi vào ta, nên cần địa chỉ công
                        khai. Chiều GỬI vẫn chạy, vì nó đi ra bằng API.
    Callback OAuth Meta

VÌ SAO CẦN LỆNH NÀY
-------------------
Hệ thống là NĂM tiến trình rời nhau, và trước bản này không cái nào tự lên
lại sau khi máy khởi động:

    Docker Desktop  →  Postgres (5433) + n8n (5678)
    uvicorn         →  ứng dụng (8000)
    Node            →  sidecar Zalo cá nhân (3210)
    cloudflared     →  tunnel công khai, và tên miền ghi vào .env

ĐO ĐƯỢC 03.09.2026: máy tắt lúc 19:52, bật lại lúc 22:41. Không cổng nào
trong 8000/5433/3210/5678 còn nghe. Ba tiếng đó khách nhắn vào rơi vào hư
không — không lỗi, không nhật ký, và dashboard cũng không chạy để mà hiện
đỏ. Đây là kiểu hỏng im lặng ở tầng tiến trình, tầng mà sáu lớp lưới trong
`agent/ai_agent/agent.py` không với tới.

`restart: unless-stopped` trong `docker-compose.yml` lo được nửa Docker.
Ba tiến trình còn lại nằm ngoài Docker nên vẫn phải có người bật — lệnh này
là người đó.

VÌ SAO BẬT APP HAI LẦN
----------------------
Có một vòng phụ thuộc thật, không né được:

    `chay_tunnel` cần app đang chạy   (nó đo /healthz XUYÊN QUA tunnel để
                                       biết tunnel có thông từ ngoài không)
    app cần .env đã có tên miền mới   (nó đọc .env MỘT LẦN lúc khởi động)

Nên: bật app → bật tunnel (ghi .env) → nếu .env đổi thì bật lại app. Lần
bật thứ hai chỉ xảy ra khi tên miền thật sự khác, và script nói rõ vì sao.

Bỏ bước bật lại là dashboard dựng URL webhook theo tên miền CŨ — vẫn hiện
ra một URL trông đúng, chỉ là không ai gọi tới được.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from scripts.development import tach_roi

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GOC = Path(__file__).resolve().parents[2]
CONG_APP = 8000
CONG_SIDECAR = 3210
KHOA_VONG_DOI = GOC / "data" / ".khoi_dong.lock"
PID_APP = GOC / "data" / ".app.pid"
DAU_HIEU_APP = ("uvicorn", "agent.main:app")
DOCKER_DESKTOP = (
    r"C:\Program Files\Docker\Docker\Docker Desktop.exe",
    r"C:\Program Files (x86)\Docker\Docker\Docker Desktop.exe",
)


# ---------------------------------------------------------------
#  Phép đo dùng chung
# ---------------------------------------------------------------

def _http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _cho(dieu_kien, giay: float, nhip: float = 1.0) -> bool:
    han = time.time() + giay
    while time.time() < han:
        if dieu_kien():
            return True
        time.sleep(nhip)
    return dieu_kien()


def _chay(*lenh: str, giay: float = 120.0) -> subprocess.CompletedProcess:
    """
    Chạy một lệnh ngắn, chờ xong.

    Trên Windows luôn kèm `CREATE_NO_WINDOW`. Đo 29–30.10.2026: người canh
    bật `noi_lai_facebook` TÁCH RỜI (không console); từ đó mọi lệnh con dạng
    console bật trần — `python -m scripts.deployment.chay_tunnel`, bước dựng lại
    sidecar — chết sau 3–18 giây với mã 0xC000013A. Tunnel chết cả buổi
    chiều, mỗi lượt canh "đã bật dựng lại" rồi hỏng y hệt. Tái hiện trên
    máy này: bật trần chết sau 4 giây, kèm `CREATE_NO_WINDOW` sống đủ 30
    giây và trả đúng kết quả. Cờ cấp cho tiến trình con một console ẩn
    riêng, nên nó không phụ thuộc vào việc người bật có console hay không.
    """
    co = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    return subprocess.run(
        list(lenh), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=giay, creationflags=co,
    )


def _doc_env(khoa: str) -> str:
    tep = GOC / ".env"
    if not tep.exists():
        return ""
    m = re.search(rf"(?m)^{re.escape(khoa)}=(.*)$",
                  tep.read_text(encoding="utf-8", errors="replace"))
    return m.group(1).strip() if m else ""


# ---------------------------------------------------------------
#  Từng tầng
# ---------------------------------------------------------------

NOI_BO = "http://host.docker.internal:8000"


def _doi_env_noi_bo() -> None:
    """Trả `.env` về địa chỉ mặc định xuất xưởng — xem `buoc_bo_tunnel`."""
    tep = GOC / ".env"
    if not tep.exists():
        return
    s = tep.read_text(encoding="utf-8", errors="replace")
    s = re.sub(r"(?m)^PUBLIC_BASE_URL=.*$", f"PUBLIC_BASE_URL={NOI_BO}", s)
    s = re.sub(r"(?m)^WEBHOOK_PUBLIC_URL=.*$",
               f"WEBHOOK_PUBLIC_URL={NOI_BO}/webhook", s)
    tep.write_text(s, encoding="utf-8")


def _giet_tunnel_cu() -> int:
    """
    Tắt mọi cloudflared đang chạy.

    Không tắt thì tiến trình vẫn sống và vẫn thử lại mãi với một tunnel đã
    bị Cloudflare huỷ — tốn CPU, và làm `tunnel.log` đầy `ERR` khiến lần sau
    đọc log không phân biệt được lỗi cũ với lỗi mới.
    """
    if sys.platform == "win32":
        r = _chay("taskkill", "/F", "/IM", "cloudflared.exe", giay=30)
        return 0 if r.returncode else 1
    return 0 if _chay("pkill", "-f", "cloudflared", giay=30).returncode else 1


def _docker_song() -> bool:
    try:
        return _chay("docker", "info", giay=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def buoc_docker() -> tuple[bool, str]:
    if _docker_song():
        return True, "đã chạy sẵn"

    if sys.platform != "win32":
        goi_y = (
            "mở Docker Desktop trên macOS rồi chạy lại"
            if sys.platform == "darwin"
            else "bật Docker daemon (ví dụ: sudo systemctl start docker) rồi chạy lại"
        )
        return False, f"Docker chưa chạy — {goi_y}"

    exe = next((p for p in DOCKER_DESKTOP if Path(p).exists()), None)
    if not exe:
        return False, "không thấy Docker Desktop — bật tay rồi chạy lại"
    try:
        subprocess.Popen([exe])
    except OSError as e:
        return False, f"không gọi được Docker Desktop: {e}"

    # Docker Desktop dựng máy ảo Linux, chậm hơn hẳn mọi tầng khác.
    print("  … Docker Desktop đang lên, việc này mất khoảng một phút")
    if _cho(_docker_song, giay=240, nhip=5):
        return True, "vừa bật"
    return False, "không lên sau 4 phút"


def buoc_csdl() -> tuple[bool, str]:
    r = _chay("docker", "compose", "up", "-d", giay=300)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "").strip()[:160]

    def san_sang() -> bool:
        return _chay(
            "docker", "compose", "exec", "-T", "db",
            "pg_isready", "-U", "agent", giay=15,
        ).returncode == 0

    if _cho(san_sang, giay=90, nhip=2):
        return True, "Postgres 5433 + n8n 5678"
    return False, "container lên nhưng Postgres không nhận kết nối"


def _app_song() -> bool:
    return _http_ok(f"http://127.0.0.1:{CONG_APP}/healthz")


def _bat_app() -> str:
    # Tách rời: lượt chạy của người canh bị Task Scheduler dừng là KHÔNG được
    # kéo app chết theo — xem scripts/development/tach_roi.py (đo được 23.10.2026).
    # Trình thông dịch THẬT, không qua bộ khởi chạy của venv: bộ khởi chạy
    # không sống nổi khi bật tách rời và kéo app chết theo (xem python_that).
    if os.name == "nt":
        exe, them = tach_roi.python_that(GOC / ".venv" / "Scripts" / "python.exe")
    else:
        exe, them = sys.executable, {}
    return tach_roi.bat(
        [exe, "-m", "uvicorn", "agent.main:app", "--host", "127.0.0.1", "--port", str(CONG_APP)],
        cwd=GOC, nhat_ky=GOC / "app.log", env={**os.environ, **them},
        tep_pid=PID_APP, dau_hieu="uvicorn agent.main:app --port 8000",
    )


def _tat_app() -> None:
    """
    Tắt đúng tiến trình uvicorn của hệ thống chính (cổng 8000), không chạm 8011/8012.

    Ưu tiên dừng theo PID đã ghi / PID đang nghe cổng 8000 sau khi xác minh đúng
    `uvicorn` + `agent.main:app` (chống PID cũ/trùng). Chỉ rơi về lọc dòng lệnh
    khóa cổng 8000 nếu cổng vẫn còn phản hồi.
    """
    ung_vien: list[int] = []
    pid_tep = tach_roi.doc_pid(PID_APP)
    if pid_tep is not None:
        if tach_roi.la_tien_trinh_hop_le(pid_tep, *DAU_HIEU_APP):
            ung_vien.append(pid_tep)
        else:
            tach_roi.xoa_pid(PID_APP, chi_neu_pid=pid_tep)

    for pid in tach_roi.pid_nghe_cong(CONG_APP):
        if pid not in ung_vien and tach_roi.la_tien_trinh_hop_le(pid, *DAU_HIEU_APP):
            ung_vien.append(pid)

    for pid in ung_vien:
        tach_roi.dung_tien_trinh(pid, *DAU_HIEU_APP, cho_giay=8.0)

    tach_roi.xoa_pid(PID_APP)
    if ung_vien and not _app_song():
        return

    if os.name != "nt":
        _chay("pkill", "-f", "uvicorn agent.main:app.*8000", giay=20)
        return
    r = _chay(
        "powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process -Filter \"Name like '%python%'\" | "
        "Where-Object { $_.CommandLine -like '*uvicorn*agent.main:app*8000*' } | "
        "Select-Object -ExpandProperty ProcessId",
        giay=60,
    )
    for dong in r.stdout.split():
        if dong.strip().isdigit():
            _chay("taskkill", "/F", "/PID", dong.strip(), giay=20)


def buoc_app(bat_lai: bool = False) -> tuple[bool, str]:
    if _app_song() and not bat_lai:
        for pid in tach_roi.pid_nghe_cong(CONG_APP):
            if tach_roi.la_tien_trinh_hop_le(pid, *DAU_HIEU_APP):
                tach_roi.ghi_pid(PID_APP, pid, dau_hieu="uvicorn agent.main:app --port 8000")
                break
        return True, f"đã chạy sẵn trên {CONG_APP}"
    if bat_lai:
        _tat_app()
        time.sleep(2)
    cach = _bat_app()
    # Chỉ nói cách bật khi nó là tin XẤU — "tách rời" là bình thường, in ra
    # mỗi lần chỉ làm nhật ký người canh khó đọc.
    them = f" · {cach}" if cach.startswith("KHÔNG") else ""
    if _cho(_app_song, giay=60):
        return True, ("bật lại để đọc .env mới" if bat_lai else "vừa bật") + them
    return False, "không lên sau 60 giây — xem app.log" + them


def buoc_sidecar() -> tuple[bool, str]:
    """
    Sidecar Zalo cá nhân. Giao hẳn cho `chay_sidecar_zalo` vì ba biến môi
    trường và cách truyền bí mật nằm trọn trong đó — chép lại ở đây là chép
    một chỗ dễ lệch.
    """
    if _http_ok(f"http://127.0.0.1:{CONG_SIDECAR}/healthz"):
        from scripts.integrations import chay_sidecar_zalo as csz

        pid_sc = csz.sidecar_dang_chay(str(CONG_SIDECAR))
        if pid_sc is not None:
            tach_roi.ghi_pid(csz.PID_SIDECAR, pid_sc, dau_hieu="zalo-personal-sidecar src/server.mjs")
        return True, f"đã chạy sẵn trên {CONG_SIDECAR}"
    if (GOC / ".env").exists() and not _doc_env("ZALO_SIDECAR_SECRET"):
        return True, "bỏ qua (chưa cấu hình ZALO_SIDECAR_SECRET)"
    r = _chay(sys.executable, "-m", "scripts.integrations.chay_sidecar_zalo", giay=180)
    if _http_ok(f"http://127.0.0.1:{CONG_SIDECAR}/healthz", timeout=8):
        return True, "vừa bật"
    return False, (r.stdout or r.stderr or "").strip().splitlines()[-1][:160] \
        if (r.stdout or r.stderr) else "không lên"


def buoc_canh_gac(chu_ky: int = 60) -> tuple[bool, str]:
    """
    Bật duy nhất 1 vòng Watchdog đa nền tảng (`scripts.maintenance.canh_gac_ngoai --vong`).

    Gỡ cờ dừng chủ động trước khi bật; nếu đã có tiến trình Watchdog hợp lệ đang
    chạy thì giữ nguyên, không tạo trùng.
    """
    from scripts.maintenance import canh_gac_ngoai as cg

    cg.dat_co_dung(he_thong=False, sidecar=False)
    pid_cu = cg.canh_gac_dang_chay()
    if pid_cu is not None:
        return True, f"đã chạy sẵn (PID {pid_cu})"

    cg.xoay_nhat_ky()
    if os.name == "nt":
        exe, them = tach_roi.python_that(GOC / ".venv" / "Scripts" / "python.exe")
    else:
        exe, them = sys.executable, {}

    cach = tach_roi.bat(
        [exe, "-u", "-m", "scripts.maintenance.canh_gac_ngoai", "--vong", "--chu-ky", str(int(chu_ky))],
        cwd=GOC,
        nhat_ky=cg.NHAT_KY,
        env={**os.environ, **them},
        tep_pid=cg.PID_CANH_GAC,
        dau_hieu="scripts.maintenance.canh_gac_ngoai --vong",
    )
    them_ct = f" · {cach}" if cach.startswith("KHÔNG") else ""
    if _cho(lambda: cg.canh_gac_dang_chay() is not None, giay=8, nhip=0.3):
        pid_moi = cg.canh_gac_dang_chay()
        return True, f"vừa bật (PID {pid_moi}, chu kỳ {int(chu_ky)}s)" + them_ct
    return False, "không lên sau 8 giây — xem data/canh_gac_ngoai.log" + them_ct


def dung_he_thong(*, ca_docker: bool = False) -> tuple[bool, list[tuple[str, bool, str]]]:
    """
    Chủ động dừng đồng bộ toàn hệ thống (Windows / macOS / Linux).

    Thứ tự chống tranh chấp:
      1. Khóa vòng đời (`KHOA_VONG_DOI`) để không chồng với lệnh khởi động song song.
      2. Ghi cờ `chu_dong_dung=True` trước — chặn ngay mọi lượt Watchdog (kể cả lịch HĐH).
      3. Dừng Watchdog → Tunnel → Sidecar Zalo → App (cổng 8000).
      4. Tùy chọn dừng container Docker của dự án (`--ca-docker`, không đụng ERPNext).
    """
    from scripts.integrations import chay_sidecar_zalo as csz
    from scripts.maintenance import canh_gac_ngoai as cg

    ket: list[tuple[str, bool, str]] = []
    with tach_roi.khoa_tep(KHOA_VONG_DOI, cho_giay=15.0):
        cg.dat_co_dung(he_thong=True, sidecar=True)
        ket.append(("Cờ dừng chủ động", True, "đã ghi — Watchdog sẽ không tự bật lại"))

        ok_cg, mo_ta_cg = cg.dung_canh_gac()
        ket.append(("Watchdog", ok_cg, mo_ta_cg))

        da_tat_tn = _giet_tunnel_cu()
        ket.append(("Tunnel", True, "đã dừng" if da_tat_tn else "không chạy"))

        ok_sc, mo_ta_sc = csz.dung_sidecar(chu_dong=True)
        ket.append(("Sidecar Zalo", ok_sc, mo_ta_sc))

        if _app_song() or tach_roi.doc_pid(PID_APP) is not None:
            _tat_app()
            if _cho(lambda: not _app_song(), giay=8, nhip=0.3):
                ket.append(("Ứng dụng", True, f"đã dừng cổng {CONG_APP}"))
            else:
                ket.append(("Ứng dụng", False, f"cổng {CONG_APP} vẫn còn phản hồi"))
        else:
            ket.append(("Ứng dụng", True, "không chạy"))

        if ca_docker:
            r = _chay("docker", "compose", "stop", giay=120)
            if r.returncode == 0:
                ket.append(("Postgres + n8n", True, "đã dừng container (giữ nguyên volume)"))
            else:
                ket.append(("Postgres + n8n", False, ly_do_hong(r)))

    return all(ok for _, ok, _ in ket), ket


def buoc_tunnel() -> tuple[bool, str, bool]:
    """Trả về (được không, mô tả, .env có đổi không)."""
    truoc = _doc_env("PUBLIC_BASE_URL")
    r = _chay(sys.executable, "-m", "scripts.deployment.chay_tunnel", giay=300)
    sau = _doc_env("PUBLIC_BASE_URL")
    if r.returncode != 0:
        return False, ly_do_hong(r), False
    return True, sau, (sau != truoc)


def ly_do_hong(r: subprocess.CompletedProcess) -> str:
    """
    Câu giải thích khi một bước con hỏng: dòng cuối stdout, KHÔNG có thì
    dòng cuối stderr (traceback), không có nữa thì mã thoát.

    Đo 26.10.2026: người canh dựng lại tunnel hai lần, nhật ký chỉ ghi
    "không bật được" — lỗi thật nằm trong stderr mà bản cũ không đọc. Một
    câu báo hỏng không nói vì sao là câu báo người ta không làm gì được.
    """
    for nguon in (r.stdout, r.stderr):
        dong = [d.strip() for d in (nguon or "").splitlines() if d.strip()]
        if dong:
            return dong[-1][:200]
    return f"thoát mã {r.returncode}, không in gì"


def buoc_bo_tunnel() -> tuple[bool, str, bool]:
    """
    Chạy KHÔNG tunnel, và trả `.env` về địa chỉ nội bộ.

    VÌ SAO PHẢI GHI LẠI `.env` CHỨ KHÔNG CHỈ BỎ QUA BƯỚC BẬT

    Bỏ tunnel mà để nguyên tên miền `trycloudflare` đã chết trong `.env` thì
    mục "Cổng công khai" đỏ VĨNH VIỄN — nó gọi một tên miền không còn tồn
    tại, và đúng là không gọi được. Đỏ thật về mặt kỹ thuật, nhưng vô nghĩa
    về mặt vận hành: không ai định cho nó sống cả.

    Một bảng giám sát luôn đỏ là bảng người ta thôi đọc, và lúc đó lần sau
    hỏng thật cũng không ai thấy. Nên `hong` phải dành cho "định cho nó chạy
    mà nó không chạy", còn "không định dùng" là `canh_bao` — và phép kiểm
    phân biệt hai thứ đó BẰNG CHÍNH giá trị trong `.env`.

    KÊNH NÀO CHỊU ẢNH HƯỞNG

    Zalo cá nhân KHÔNG chịu ảnh hưởng: sidecar gọi thẳng
    `127.0.0.1:8000/webhook/native/zalo-personal`. Đo được trên hệ thống
    này: 34/39 tin khách vào qua đúng đường ấy.

    Mất là mất chiều NHẬN của Zalo OA và Facebook (Meta gọi từ máy chủ của
    họ nên bắt buộc cần địa chỉ công khai), cùng callback OAuth Meta.
    Chiều GỬI của cả hai vẫn chạy — nó đi ra bằng API,
    không cần ai gọi vào.
    """
    truoc = _doc_env("PUBLIC_BASE_URL")
    _giet_tunnel_cu()
    _doi_env_noi_bo()
    sau = _doc_env("PUBLIC_BASE_URL")
    return True, f"BỎ QUA — {sau}", (sau != truoc)


# ---------------------------------------------------------------

def main() -> int:
    if "--dung" in sys.argv:
        print("DỪNG HỆ THỐNG")
        print("─" * 62)
        try:
            ok_het, ket_dung = dung_he_thong(ca_docker="--ca-docker" in sys.argv)
        except TimeoutError as exc:
            print(f"  [HỎNG]  Đang có lệnh khởi động/dừng khác chạy song song ({exc}).")
            return 1
        for ten, ok, mo_ta in ket_dung:
            print(f"  {'[xong]' if ok else '[HỎNG]':<9}{ten:<18}{mo_ta}")
        print("─" * 62)
        if not ok_het:
            print("CHƯA DỪNG HẾT — kiểm tra mục [HỎNG] ở trên.")
            return 1
        print("Đã dừng sạch. Watchdog sẽ không tự bật lại cho tới khi chạy lại khoi_dong.")
        return 0

    print("DỰNG HỆ THỐNG")
    print("─" * 62)

    try:
        khoa = tach_roi.khoa_tep(KHOA_VONG_DOI, cho_giay=15.0)
        khoa.__enter__()
    except TimeoutError as exc:
        print(f"  [HỎNG]  Đang có lệnh khởi động/dừng khác chạy song song ({exc}).")
        return 1

    try:
        ket: list[tuple[str, bool, str]] = []

        for ten, ham in (("Docker", buoc_docker), ("Postgres + n8n", buoc_csdl)):
            ok, mo_ta = ham()
            ket.append((ten, ok, mo_ta))
            print(f"  {'[đủ]' if ok else '[HỎNG]':<9}{ten:<18}{mo_ta}")
            if not ok:
                # Không có CSDL thì app lên rồi cũng chỉ để trả 500. Dừng ở đây
                # và nói rõ, hơn là dựng tiếp một hệ thống trông như đang chạy.
                print("\nDừng: các tầng sau đều cần Postgres.")
                return 1

        ok, mo_ta = buoc_app()
        ket.append(("Ứng dụng", ok, mo_ta))
        print(f"  {'[đủ]' if ok else '[HỎNG]':<9}{'Ứng dụng':<18}{mo_ta}")

        ok_sc, mo_ta_sc = buoc_sidecar()
        ket.append(("Sidecar Zalo", ok_sc, mo_ta_sc))
        print(f"  {'[đủ]' if ok_sc else '[HỎNG]':<9}{'Sidecar Zalo':<18}{mo_ta_sc}")

        bo_tunnel = "--khong-tunnel" in sys.argv
        ok_tn, mo_ta_tn, doi = buoc_bo_tunnel() if bo_tunnel else buoc_tunnel()
        ket.append(("Tunnel", ok_tn, mo_ta_tn))
        print(f"  {'[đủ]' if ok_tn else '[HỎNG]':<9}{'Tunnel':<18}{mo_ta_tn}")

        if ok_tn and doi:
            ok, mo_ta = buoc_app(bat_lai=True)
            # Lần 2 THAY lần 1, không cộng thêm. Lần 1 có thể trượt mốc 60 giây
            # khi máy đang bận (đo được 14.09.2026: bộ test chạy nền) rồi app
            # vẫn lên; lần 2 tắt nó đi và bật lại thành công. Giữ cả hai dòng
            # là in "CHƯA XONG — còn hỏng: Ứng dụng" cho một hệ thống đang
            # sống: đỏ giả, và đỏ giả là thứ làm người ta thôi tin bảng.
            ket = [x for x in ket if x[0] != "Ứng dụng"]
            ket.append(("Ứng dụng", ok, mo_ta))
            print(f"  {'[đủ]' if ok else '[HỎNG]':<9}{'Ứng dụng':<18}{mo_ta}")

        if "--khong-canh-gac" not in sys.argv and all(ok_b for _, ok_b, _ in ket):
            ok_cg, mo_ta_cg = buoc_canh_gac()
            ket.append(("Watchdog", ok_cg, mo_ta_cg))
            print(f"  {'[đủ]' if ok_cg else '[HỎNG]':<9}{'Watchdog':<18}{mo_ta_cg}")

        print("─" * 62)
        hong = [t for t, ok, _ in ket if not ok]
        if hong:
            print("CHƯA XONG — còn hỏng: " + ", ".join(hong))
            return 1

        print(f"Xong. Dashboard: http://127.0.0.1:{CONG_APP}")
        if bo_tunnel:
            print("\nCHẠY KHÔNG CỔNG CÔNG KHAI. Vẫn hoạt động đầy đủ:")
            print("  · Zalo cá nhân — sidecar gọi thẳng 127.0.0.1, không qua tunnel")
            print("  · Dashboard, agent tự trả lời, ERP, sao lưu")
            print("Tạm mất CHIỀU NHẬN của Zalo OA và Facebook — máy chủ của họ")
            print("cần một địa chỉ công khai để gọi vào. Chiều GỬI vẫn chạy.")
        elif doi:
            print("\nTÊN MIỀN VỪA ĐỔI — phải dán lại URL webhook vào Zalo/Meta")
            print("Console. Không nền tảng nào báo cho bạn biết nó đã ngừng gọi")
            print("được, nên bỏ bước này là kênh chết im lặng.")
        return 0
    finally:
        khoa.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())

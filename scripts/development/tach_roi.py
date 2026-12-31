"""
Bật một tiến trình chạy lâu (app, sidecar) TÁCH RỜI khỏi tiến trình bật nó.

VÌ SAO CÓ TỆP NÀY — ĐO ĐƯỢC 23.10.2026
--------------------------------------
Production chết rồi sống lại theo chu kỳ từ 11:15 đến 13:55: người canh
(task Windows `CanhGacMarketingAgent`) bật lại app, app lên, healthz 200,
rồi vài phút sau app biến mất — không một dòng "Shutting down" trong
app.log, tức bị GIẾT chứ không tự tắt.

Nguyên nhân: task có giới hạn chạy 3 phút. Đường dựng lại (Docker -> app
chờ tới 60 giây -> sidecar chờ tới 180 giây) vượt 3 phút khi máy đang bận,
Task Scheduler dừng lượt chạy — và dừng luôn cả CÂY tiến trình con, gồm
chính app vừa bật. Lần sau lại bật, lại bị giết. Cũng đúng cơ chế ấy làm
app do một phiên làm việc bật lên chết theo phiên (xem bộ nhớ dự án).

Tiến trình chạy lâu không được có số phận gắn với tiến trình ngắn hạn bật
nó. Nên mọi lần bật app/sidecar đi qua đây:

  · Windows: tách khỏi job (`CREATE_BREAKAWAY_FROM_JOB`), nhóm tiến trình
    riêng, không console — Ctrl+C hay đóng console của người bật không
    lan tới. Job không cho tách thì bật kiểu cũ VÀ NÓI RA, để nhật ký
    người canh cho thấy vì sao app có thể chết theo.
  · POSIX: phiên riêng (`start_new_session`) — cùng ý, khỏi SIGHUP.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

if os.name == "nt":
    _CO_RIENG = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    _CO_TACH_JOB = _CO_RIENG | subprocess.CREATE_BREAKAWAY_FROM_JOB
    _KHONG_CUA_SO = subprocess.CREATE_NO_WINDOW
else:
    _KHONG_CUA_SO = 0


def python_that(python_venv: Path) -> tuple[str, dict[str, str]]:
    """
    Từ `.venv/Scripts/python.exe` -> (trình thông dịch THẬT, biến môi trường).

    VÌ SAO: trên Windows `python.exe` trong venv chỉ là bộ khởi chạy — nó
    bật trình thông dịch gốc làm tiến trình CON, gói con trong một job
    "chết theo cha", rồi ngồi chờ (vì thế mỗi uvicorn có hai PID). Bật bộ
    khởi chạy ở chế độ tách rời (không console) thì nó không sống nổi: đo
    23.10.2026, tiến trình ngủ 300 giây bật qua bộ khởi chạy chết sau dưới 21
    giây, bật thẳng trình gốc thì sống — app production chết đúng như vậy.

    Làm đúng việc bộ khởi chạy làm, không qua nó: chạy trình gốc (`home`
    trong `pyvenv.cfg`) với `__PYVENV_LAUNCHER__` trỏ về venv — trình gốc
    đọc biến này để nhận `sys.prefix` là venv và nạp đúng thư viện của venv.

    Không phải venv (không có `pyvenv.cfg`) hoặc không phải Windows: trả
    nguyên đường dẫn, không thêm biến nào.
    """
    pv = python_venv if isinstance(python_venv, Path) else Path(python_venv)
    cfg = pv.parent.parent / "pyvenv.cfg"
    if os.name != "nt" or not cfg.exists():
        return str(python_venv), {}
    for dong in cfg.read_text(encoding="utf-8").splitlines():
        khoa, _, gia_tri = dong.partition("=")
        if khoa.strip() == "home":
            goc = type(pv)(gia_tri.strip()) / "python.exe"
            if goc.exists():
                return str(goc), {"__PYVENV_LAUNCHER__": str(python_venv)}
    return str(python_venv), {}


def ghi_nguyen_tu(duong: Path, noi_dung: str) -> None:
    """Ghi tệp qua bản tạm cùng thư mục rồi đổi tên nguyên tử, tránh hỏng JSON khi đọc/ghi đồng thời."""
    duong.parent.mkdir(parents=True, exist_ok=True)
    tam = duong.parent / f".{duong.name}.{os.getpid()}.tmp"
    tam.write_text(noi_dung, encoding="utf-8")
    os.replace(tam, duong)


@contextmanager
def khoa_tep(duong: Path, *, cho_giay: float = 0.0) -> Iterator[None]:
    """
    Khóa độc quyền cấp hệ điều hành trên `duong` (POSIX: fcntl.flock, Windows: msvcrt.locking).

    HĐH tự giải phóng khóa ngay khi tiến trình thoát hoặc crash nên không bị kẹt khóa cũ.
    Ném `TimeoutError` nếu không lấy được khóa trong `cho_giay`.
    """
    duong.parent.mkdir(parents=True, exist_ok=True)
    f = open(duong, "a+b")
    da_khoa = False
    try:
        if os.name == "nt":
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                f.write(b"0")
                f.flush()
        han = time.monotonic() + max(0.0, cho_giay)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                da_khoa = True
                break
            except OSError as exc:
                if time.monotonic() >= han:
                    raise TimeoutError(f"không lấy được khóa {duong.name}") from exc
                time.sleep(0.1)
        yield
    finally:
        if da_khoa:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        f.close()


def ghi_pid(tep_pid: Path, pid: int, *, dau_hieu: str = "") -> None:
    """Lưu PID kèm dấu hiệu nhận diện để tránh giết nhầm khi HĐH tái sử dụng PID."""
    du_lieu = {"pid": int(pid), "dau_hieu": dau_hieu, "luc": int(time.time())}
    ghi_nguyen_tu(tep_pid, json.dumps(du_lieu, ensure_ascii=False))


def doc_pid(tep_pid: Path) -> int | None:
    """Đọc PID từ tệp JSON hoặc số nguyên thuần; trả None nếu thiếu hoặc hỏng."""
    try:
        tho = tep_pid.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not tho:
        return None
    if tho.isdigit():
        pid = int(tho)
        return pid if pid > 0 else None
    try:
        du_lieu = json.loads(tho)
        pid = int(du_lieu.get("pid") or 0)
        return pid if pid > 0 else None
    except (ValueError, TypeError, AttributeError):
        return None


def xoa_pid(tep_pid: Path, *, chi_neu_pid: int | None = None) -> None:
    """Xoá tệp PID an toàn; nếu truyền `chi_neu_pid` thì chỉ xoá khi đúng PID sở hữu."""
    if chi_neu_pid is not None:
        hien_tai = doc_pid(tep_pid)
        if hien_tai is not None and hien_tai != chi_neu_pid:
            return
    try:
        tep_pid.unlink(missing_ok=True)
    except OSError:
        pass


def lenh_tien_trinh(pid: int) -> str | None:
    """Đọc dòng lệnh đầy đủ của `pid` trên Windows, macOS và Linux; trả None nếu không tồn tại."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            r = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}' "
                    f"-ErrorAction SilentlyContinue).CommandLine",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, creationflags=_KHONG_CUA_SO,
            )
            cmd = (r.stdout or "").strip()
            return cmd or None
        except (OSError, subprocess.SubprocessError):
            return None

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        # Tiến trình tồn tại nhưng thuộc user khác — vẫn kiểm tra cmdline, nếu không đọc được trả None.
        pass

    # Linux có /proc/<pid>/cmdline đọc tức thời không cần gọi tiến trình con.
    proc_cmd = Path(f"/proc/{int(pid)}/cmdline")
    if proc_cmd.is_file():
        try:
            raw = proc_cmd.read_bytes()
            cmd = " ".join(p.decode("utf-8", errors="replace") for p in raw.split(b"\x00") if p).strip()
            if cmd:
                return cmd
        except OSError:
            pass

    try:
        r = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "command="],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
        )
        cmd = (r.stdout or "").strip()
        return cmd or None
    except (OSError, subprocess.SubprocessError):
        return None


def la_tien_trinh_hop_le(
    pid: int | None, *dau_hieu: str, bo_qua_chinh_minh: bool = True
) -> bool:
    """
    Xác nhận `pid` còn sống VÀ khớp toàn bộ `dau_hieu` trong dòng lệnh.

    Chặn hai lỗi vận hành: PID cũ (tiến trình đã chết) và PID trùng (HĐH cấp lại
    PID đó cho một chương trình khác sau khi dịch vụ cũ thoát).
    """
    if pid is None or pid <= 0:
        return False
    if bo_qua_chinh_minh and pid == os.getpid():
        return False
    cmd = lenh_tien_trinh(pid)
    if not cmd:
        return False
    cmd_thuong = cmd.lower().replace("\\", "/")
    return all(d.lower().replace("\\", "/") in cmd_thuong for d in dau_hieu if d)


def pid_nghe_cong(cong: int) -> list[int]:
    """Liệt kê PID đang LISTEN trên cổng cục bộ `cong` (đa nền tảng, chỉ dùng kèm xác minh cmdline)."""
    if cong <= 0:
        return []
    pids: list[int] = []
    try:
        if os.name == "nt":
            r = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    f"(Get-NetTCPConnection -LocalPort {int(cong)} -State Listen "
                    f"-ErrorAction SilentlyContinue).OwningProcess | Sort-Object -Unique",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, creationflags=_KHONG_CUA_SO,
            )
            for dong in (r.stdout or "").splitlines():
                if dong.strip().isdigit():
                    pids.append(int(dong.strip()))
        else:
            try:
                r = subprocess.run(
                    ["lsof", "-nP", f"-tiTCP:{int(cong)}", "-sTCP:LISTEN"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                )
                for dong in (r.stdout or "").splitlines():
                    if dong.strip().isdigit():
                        pids.append(int(dong.strip()))
            except (OSError, subprocess.SubprocessError):
                pass
            if not pids and sys.platform.startswith("linux"):
                # Máy Linux tối giản có thể thiếu `lsof` nhưng có `ss`.
                import re

                r2 = subprocess.run(
                    ["ss", "-ltnp", f"sport = :{int(cong)}"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                )
                for m in re.finditer(r"pid=(\d+)", r2.stdout or ""):
                    pids.append(int(m.group(1)))
    except (OSError, subprocess.SubprocessError):
        return []
    # Khử trùng lặp, giữ thứ tự ổn định.
    return list(dict.fromkeys(p for p in pids if p > 0))


def dung_tien_trinh(pid: int, *dau_hieu: str, cho_giay: float = 8.0) -> bool:
    """
    Dừng `pid` CHỈ KHI xác nhận đúng `dau_hieu`; gửi tín hiệu nhẹ trước rồi mới buộc dừng.

    Trả True nếu tiến trình thuộc đúng dịch vụ và đã thoát (hoặc vừa được dừng sạch),
    False nếu `pid` không hợp lệ / thuộc tiến trình khác (từ chối dừng nhầm).
    """
    if not la_tien_trinh_hop_le(pid, *dau_hieu):
        return False

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T"],
                capture_output=True, text=True, timeout=10, creationflags=_KHONG_CUA_SO,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        except OSError:
            return False

    han = time.monotonic() + max(0.5, cho_giay)
    while time.monotonic() < han:
        if not la_tien_trinh_hop_le(pid, *dau_hieu):
            return True
        time.sleep(0.2)

    # Vẫn chưa thoát: xác minh lại đúng danh tính một lần nữa trước khi buộc dừng.
    if not la_tien_trinh_hop_le(pid, *dau_hieu):
        return True
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(int(pid)), "/T"],
                capture_output=True, text=True, timeout=10, creationflags=_KHONG_CUA_SO,
            )
        except (OSError, subprocess.SubprocessError):
            return False
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        except OSError:
            return False

    han_ep = time.monotonic() + 2.0
    while time.monotonic() < han_ep:
        if not la_tien_trinh_hop_le(pid, *dau_hieu):
            return True
        time.sleep(0.1)
    return not la_tien_trinh_hop_le(pid, *dau_hieu)


def bat(lenh: list[str], *, cwd: Path | str, nhat_ky: Path,
        env: dict[str, str] | None = None,
        tep_pid: Path | None = None, dau_hieu: str = "") -> str:
    """
    Bật `lenh` chạy nền, stdout/stderr ghi nối vào `nhat_ky`.

    Trả một câu mô tả cách đã bật — người gọi đưa nó vào nhật ký, vì "app
    vẫn có thể chết theo người bật" là điều người vận hành phải đọc được.
    """
    nhat_ky.parent.mkdir(parents=True, exist_ok=True)
    with open(nhat_ky, "a", encoding="utf-8") as f:
        chung = dict(cwd=str(cwd), stdout=f, stderr=f,
                     stdin=subprocess.DEVNULL, env=env)
        if os.name != "nt":
            proc = subprocess.Popen(lenh, start_new_session=True, **chung)
            mo_ta = "tách rời (phiên riêng)"
        else:
            try:
                proc = subprocess.Popen(lenh, creationflags=_CO_TACH_JOB, **chung)
                mo_ta = "tách rời (ngoài job của người bật)"
            except OSError as exc:
                # Job của người bật cấm tách (không có JOB_OBJECT_LIMIT_BREAKAWAY_OK).
                # Vẫn phải bật — app chết theo còn hơn không có app — nhưng nói ra.
                proc = subprocess.Popen(lenh, creationflags=_CO_RIENG, **chung)
                mo_ta = (
                    f"KHÔNG tách được khỏi job ({exc.winerror if hasattr(exc, 'winerror') else exc}) "
                    "— sẽ chết nếu tiến trình bật nó bị dừng"
                )
    pid = getattr(proc, "pid", None)
    if tep_pid is not None and isinstance(pid, int) and pid > 0:
        ghi_pid(tep_pid, pid, dau_hieu=dau_hieu)
    return mo_ta

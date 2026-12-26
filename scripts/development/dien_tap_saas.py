"""
Diễn tập SaaS TỪ ĐẦU TỚI CUỐI bằng đúng image, Caddy và sidecar của máy chủ thật.

    python -m scripts.development.dien_tap_saas

VÌ SAO CÓ TỆP NÀY
-----------------
Bộ pytest chạy app trong tiến trình Python; nó không bao giờ dựng Dockerfile,
không đi qua Caddy, không khởi động sidecar. Hỏng ở đó chỉ lộ ra trên máy chủ
của khách đầu tiên. CI chạy tệp này ở mỗi lần đẩy mã (job `saas`).

Tên miền dùng đuôi `.localhost`: Caddy tự ký chứng chỉ cho nó bằng CA nội bộ,
nên HTTPS được KIỂM THẬT mà không cần DNS. Không gọi model, không gửi gì ra ngoài.

KHÔNG chạy được trên máy đang có cửa hàng: nó tạo rồi XOÁ container, volume và
cấu hình cùng tên với bản thật. Có dấu hiệu là dừng ngay, không hỏi.
"""
from __future__ import annotations

import http.client
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time
from datetime import timedelta
from uuid import uuid4

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from scripts.deployment import cua_hang as ch
from scripts.deployment import han_goi
from scripts.development import dien_tap_kenh as kenh_ngoai

CUA_HANG = ("dientapa", "dientapb")
CONG = "cong.localhost"
GOC_WEB = "https://web.vi-du.vn"
TIN_KHACH = "Kem chống nắng còn hàng không ạ"
TIN_TRA_LOI = "Dạ còn ạ, em gửi mình ngay"


def lenh(*tham_so: str, cho_hong: bool = False) -> str:
    kq = subprocess.run(tham_so, cwd=ch.GOC, capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
    if kq.returncode and not cho_hong:
        raise SystemExit(f"HỎNG: {' '.join(tham_so[:6])}\n{(kq.stdout + kq.stderr)[-3000:]}")
    return kq.stdout


def dat(ten: str, dung: bool, them: object = "") -> None:
    print(f"{'ĐẠT ' if dung else 'HỎNG'} {ten}" + ("" if dung else f" — {them}"), flush=True)
    if not dung:
        raise SystemExit(1)


def may_dang_co_cua_hang() -> str:
    if (ch.TRIEN_KHAI / ".env.nen").exists() or ch.THU_MUC.exists():
        return "trien_khai/ đã có cấu hình cửa hàng"
    ten = lenh("docker", "ps", "-a", "--filter", "name=^cskh-", "--format", "{{.Names}}").split()
    ten += [v for v in lenh("docker", "volume", "ls", "-q").split() if v.startswith("cskh-")]
    return f"đang có {', '.join(ten[:5])}" if ten else ""


def don() -> None:
    subprocess.run(["docker", "rm", "-f", kenh_ngoai.MAY_GIA], capture_output=True)
    for ma in CUA_HANG:
        if (ch.THU_MUC / ma / "compose.yml").exists():
            subprocess.run(["docker", "compose", "-p", f"cskh-{ma}", "down", "-v"],
                           cwd=ch.THU_MUC / ma, capture_output=True)
    if (ch.TRIEN_KHAI / ".env.nen").exists():
        subprocess.run(["docker", "compose", "-f", "trien_khai/docker-compose.nen.yml",
                        "--env-file", "trien_khai/.env.nen", "--profile", "cong", "down", "-v"],
                       cwd=ch.GOC, capture_output=True)
    for thu_muc in (ch.THU_MUC, ch.SAO_LUU, ch.CADDYFILE.parent, ch.TRIEN_KHAI / "cong"):
        shutil.rmtree(thu_muc, ignore_errors=True)
    (ch.TRIEN_KHAI / ".env.nen").unlink(missing_ok=True)


class _QuaCaddy(http.client.HTTPSConnection):
    """Nối tới 127.0.0.1 nhưng xưng đúng tên miền: không phụ thuộc DNS của máy."""

    def connect(self) -> None:
        self.sock = self._context.wrap_socket(  # type: ignore[attr-defined]
            socket.create_connection(("127.0.0.1", 443), 20), server_hostname=self.host)


class Trinh:
    """Một trình duyệt tối giản: giữ cookie, kiểm chứng chỉ của Caddy."""

    def __init__(self, ten_mien: str, ctx: ssl.SSLContext):
        self.ten_mien, self.ctx, self.cookie = ten_mien, ctx, ""

    def goi_tho(self, duong: str, than: bytes, dau: dict[str, str]):
        """POST nguyên byte: chữ ký webhook tính trên byte, không trên JSON đã đọc."""
        return self.goi("POST", duong, than, dau)

    def goi(self, cach: str, duong: str, than: object = None,
            dau: dict[str, str] | None = None) -> tuple[int, object, dict[str, str]]:
        c = _QuaCaddy(self.ten_mien, context=self.ctx, timeout=30)
        h = {"Content-Type": "application/json", **({"Cookie": self.cookie} if self.cookie else {}),
             **(dau or {})}
        try:
            c.request(cach, duong, than if than is None or isinstance(than, bytes) else json.dumps(than), h)
            r = c.getresponse()
            tho = r.read().decode("utf-8", "replace")
            for k, v in r.getheaders():
                if k.lower() == "set-cookie" and duong == "/api/dang-nhap":
                    self.cookie = v.split(";")[0]
                    self.cookie_day_du = v
            try:
                return r.status, json.loads(tho), dict(r.getheaders())
            except ValueError:
                return r.status, tho, dict(r.getheaders())
        finally:
            c.close()


def cho(ham, giay: int = 60):
    het = time.monotonic() + giay
    while True:
        try:
            ra = ham()
        except (OSError, http.client.HTTPException):
            ra = None
        if ra or time.monotonic() > het:
            return ra
        time.sleep(1)


def suc_khoe(container: str) -> str:
    return lenh("docker", "inspect", "-f", "{{.State.Health.Status}}", container,
                cho_hong=True).strip()


def mat_khau_dau(ma: str) -> str:
    tep = ch.THU_MUC / ma / "quan_tri_lan_dau.txt"
    return next(d.split(": ", 1)[1] for d in tep.read_text(encoding="utf-8").splitlines()
                if d.startswith("Mật khẩu: "))


def dang_nhap(t: Trinh, mat_khau: str) -> int:
    return t.goi("POST", "/api/dang-nhap",
                 {"ten_dang_nhap": "quantri", "mat_khau": mat_khau})[0]


def dien_tap() -> None:
    a, b = CUA_HANG
    cli = (sys.executable, "-m", "scripts.deployment.cua_hang")

    lenh("docker", "build", "-t", ch.IMAGE_APP, ".")
    lenh("docker", "build", "-t", ch.IMAGE_SIDECAR, "connectors/zalo-personal-sidecar")
    dat("dựng image app và sidecar từ Dockerfile", True)

    lenh(*cli, "khoi_tao")
    lenh("docker", "compose", "-f", "trien_khai/docker-compose.nen.yml",
         "--env-file", "trien_khai/.env.nen", "up", "-d")
    dat("lớp nền Postgres + Caddy", bool(cho(lambda: suc_khoe(ch.PG) == "healthy")),
        suc_khoe(ch.PG))
    kenh_ngoai.dien_ung_dung_chung()
    lenh(*cli, "cong", "bat", "--ten-mien", CONG)
    for ma in CUA_HANG:
        lenh(*cli, "tao", ma, "--ten", ma, "--ten-mien", f"{ma}.localhost")
    dat("tạo hai cửa hàng, app khoẻ", True)
    for ma in CUA_HANG:
        dat(f"sidecar Zalo của {ma} khoẻ",
            bool(cho(lambda ma=ma: suc_khoe(f"cskh-{ma}-sidecar") == "healthy", 90)),
            suc_khoe(f"cskh-{ma}-sidecar"))

    ca = cho(lambda: lenh("docker", "exec", "cskh-caddy", "cat",
                          "/data/caddy/pki/authorities/local/root.crt", cho_hong=True))
    dat("Caddy cấp chứng chỉ", bool(ca))
    ctx = ssl.create_default_context(cadata=ca)
    ta, tb = Trinh(f"{a}.localhost", ctx), Trinh(f"{b}.localhost", ctx)
    dat("HTTPS tới cửa hàng", cho(lambda: ta.goi("GET", "/healthz")[0]) == 200)

    # --- đăng nhập và cô lập ---
    dat("đăng nhập bằng mật khẩu lần đầu", dang_nhap(ta, mat_khau_dau(a)) == 200)
    dat("cookie phiên Secure + HttpOnly", all(
        x in ta.cookie_day_du.lower() for x in ("secure", "httponly")))
    dat("mật khẩu cửa hàng A không vào được B", dang_nhap(tb, mat_khau_dau(a)) == 401)
    ke_gia = Trinh(f"{b}.localhost", ctx)
    ke_gia.cookie = ta.cookie
    dat("phiên của A không dùng được ở B", ke_gia.goi("GET", "/api/toi")[0] == 401)
    def noi_csdl(vai: str, csdl: str) -> bool:
        return subprocess.run(["docker", "exec", ch.PG, "psql", "-U", f"ch_{vai}", "-d",
                               f"ch_{csdl}", "-c", "select 1"], capture_output=True).returncode == 0
    # Đối chứng: thiếu nó thì gõ sai tên tài khoản cũng "không nối được" — xanh giả.
    dat("tài khoản CSDL của A nối được CSDL của A", noi_csdl(a, a))
    dat("tài khoản CSDL của A không nối được CSDL của B", not noi_csdl(a, b))
    dat("cổng nền tảng từ chối webhook không chữ ký",
        cho(lambda: Trinh(CONG, ctx).goi("POST", "/webhook/native/meta", {})[0]) == 401)
    dat("đường nội bộ của cổng bị Caddy chặn",
        Trinh(CONG, ctx).goi("GET", "/trang-thai")[0] == 404)

    # --- một tin khách đi trọn vòng ---
    ma_http, kenh, _ = ta.goi("POST", "/api/channel-accounts", {
        "channel": "webchat", "display_name": "Web",
        "capabilities": {"send_text": True, "receive_message": True},
        "credentials": {"widget_secret": secrets.token_urlsafe(24), "allowed_origins": [GOC_WEB]}})
    dat("nối kênh web", ma_http == 201, kenh)
    tk = kenh["id"]
    dat("bật kênh", ta.goi("POST", f"/api/channel-accounts/{tk}/enable")[0] == 200)
    khach = Trinh(f"{a}.localhost", ctx)
    ma_http, phien, _ = khach.goi("POST", f"/webchat/{tk}/session", {}, {"Origin": GOC_WEB})
    dat("khách mở khung chat", ma_http == 200, phien)
    dau = {"Origin": GOC_WEB, "Authorization": f"Bearer {phien['token']}"}
    ma_http, ra, _ = khach.goi("POST", f"/webchat/{tk}/messages", {
        "client_message_id": str(uuid4()), "text": TIN_KHACH, "visitor_name": "Khách thử"}, dau)
    dat("khách gửi tin", ma_http == 202, ra)

    def hoi_thoai() -> dict | None:
        ds = ta.goi("GET", "/api/conversations")[1]
        return next((x for x in ds if TIN_KHACH in json.dumps(x, ensure_ascii=False)
                     or x.get("customer") == "Khách thử"), None)
    hop = cho(hoi_thoai)
    dat("tin khách vào hộp thư của A", hop is not None, ta.goi("GET", "/api/conversations")[1])
    dang_nhap(tb, mat_khau_dau(b))
    dat("hộp thư của B vẫn trống", tb.goi("GET", "/api/conversations")[:2] == (200, []))

    ma_http, ra, _ = ta.goi("POST", f"/api/conversations/{hop['id']}/send", {"text": TIN_TRA_LOI})
    dat("nhân viên trả lời", ma_http == 200, ra)

    def khach_thay() -> bool:
        ds = khach.goi("GET", f"/webchat/{tk}/history", None, dau)[1]["items"]
        return any(x["content"] == TIN_TRA_LOI
                   and x["delivery_status"] in ("sent", "delivered", "read") for x in ds)
    dat("khách nhận được câu trả lời", bool(cho(khach_thay)),
        khach.goi("GET", f"/webchat/{tk}/history", None, dau)[1])

    # --- năm kênh ngoài, qua nền tảng giả mang đúng tên miền thật ---
    lenh(*cli, "goi", a, "chuyen_nghiep")      # gói dùng thử chỉ cho hai kênh
    kenh_ngoai.dung_may_gia(lenh)
    for t in (ta, tb):
        dat(f"{t.ten_mien} chạy lại", cho(lambda t=t: t.goi("GET", "/healthz")[0] == 200, 90))
    dat("cổng chạy lại", cho(lambda: Trinh(CONG, ctx).goi("GET", "/healthz")[0] == 200))
    kenh_ngoai.dien_tap(Trinh(CONG, ctx), ta, tb, dat, cho)
    print("RAM thật:\n" + lenh("docker", "stats", "--no-stream", "--format",
                               "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}"), flush=True)

    # --- sao lưu, hạn gói ---
    lenh(*cli, "sao_luu", a)
    lenh(*cli, "thu_phuc_hoi", a)
    dat("sao lưu mã hoá và thử phục hồi", True)

    nay = han_goi.hom_nay()
    lenh(*cli, "gia_han", a, "--den", str(nay - timedelta(days=1)))
    dat("hết hạn: dashboard báo", bool(cho(lambda: dict(
        ta.goi("GET", "/api/goi-cuoc")[1]).get("trang_thai") == "het_han")))
    lenh(*cli, "gia_han", a, "--den", str(nay - timedelta(days=han_goi.NGAY_AN_HAN + 1)))
    lenh(*cli, "quet_han", cho_hong=True)      # mã 1: chưa điền webhook báo động
    dat("quá ân hạn: A tạm dừng", lenh(
        "docker", "inspect", "-f", "{{.State.Running}}", f"cskh-{a}-app").strip() == "false")
    dat("B không bị ảnh hưởng", tb.goi("GET", "/api/toi")[0] == 200)
    lenh(*cli, "gia_han", a, "--thang", "1")
    dat("gia hạn: A chạy lại, hội thoại còn nguyên", bool(cho(hoi_thoai, 90)))

    # Luồng sự kiện mở như một dashboard thật: app phải tự tắt êm, không bị giết.
    sse = _QuaCaddy(f"{a}.localhost", context=ctx, timeout=30)
    sse.request("GET", "/api/inbox/events", headers={"Cookie": ta.cookie})
    dat("luồng sự kiện qua Caddy", sse.getresponse().status == 200)
    lenh("docker", "stop", f"cskh-{a}-app")
    sse.close()
    ma_thoat = lenh("docker", "inspect", "-f", "{{.State.ExitCode}}", f"cskh-{a}-app").strip()
    dat("app tắt êm khi dashboard đang mở", ma_thoat == "0", f"mã {ma_thoat}")
    lenh(*cli, "kiem", "--sua", cho_hong=True)
    dat("người canh tự bật lại app chết", bool(cho(
        lambda: suc_khoe(f"cskh-{a}-app") == "healthy", 120)))


def main() -> int:
    ly_do = may_dang_co_cua_hang()
    if ly_do:
        print(f"DỪNG: {ly_do}. Diễn tập sẽ xoá chúng nên không chạy ở đây.", file=sys.stderr)
        return 2
    # Máy CI của GitHub có dịch vụ giữ sẵn 127.0.0.2:443; mọi lệnh con đều thừa
    # hưởng biến này nên `cua_hang` không dựng lại Caddy ở địa chỉ khác.
    os.environ["CADDY_NGHE"] = "127.0.0.1:"
    try:
        dien_tap()
    except BaseException:
        for c in (*(f"cskh-{ma}-app" for ma in CUA_HANG), "cskh-cong", kenh_ngoai.MAY_GIA):
            nk = subprocess.run(["docker", "logs", "--tail", "40", c], capture_output=True,
                                text=True, encoding="utf-8", errors="replace")
            print(f"--- nhật ký {c} ---\n{nk.stdout}{nk.stderr}", file=sys.stderr)
        raise
    finally:
        don()
    print("DIỄN TẬP ĐẠT TRỌN VẸN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

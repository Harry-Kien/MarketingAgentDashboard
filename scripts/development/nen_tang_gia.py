"""
Meta, Zalo, Telegram GIẢ cho diễn tập SaaS — chỉ dùng thư viện chuẩn.

Chạy trong một container mang đúng tên miền thật (bí danh mạng Docker), nên
app gọi ĐÚNG địa chỉ nó sẽ gọi trên máy chủ mà không gói nào ra Internet.
Thử được: đường đi, chữ ký, tên trường mà mã này gửi. KHÔNG thử được: Meta hay
Zalo có duyệt ứng dụng, có đổi hợp đồng hay không — việc ấy cần tài khoản thật.

    python nen_tang_gia.py <cert.pem> <key.pem>
"""
from __future__ import annotations

import json
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

# Token -> danh tính. Token lạ bị từ chối, như nền tảng thật.
TRANG, IG, OA, WA, BOT = "1001", "1002", "1003", "1004", "123456789"
TOKEN_TRANG, TOKEN_IG, TOKEN_WA = "token-trang", "token-ig", "token-wa"
TOKEN_BOT = f"{BOT}:" + "a" * 35
REFRESH_OA, TOKEN_OA = "refresh-oa-0", "token-oa"
TIN_TELEGRAM = "Telegram: shop ơi cho hỏi"
TEN_MIEN = ("graph.facebook.com", "openapi.zalo.me", "oauth.zaloapp.com", "api.telegram.org")

_khoa = threading.Lock()
_da_gui: list[dict[str, Any]] = []
_refresh = [REFRESH_OA]

Tra = tuple[int, dict[str, Any]]


def _ghi(kenh: str, toi: str, chu: str) -> str:
    with _khoa:
        _da_gui.append({"kenh": kenh, "toi": toi, "chu": chu})
        return f"gia-{len(_da_gui)}"


def graph(cach: str, duong: str, hoi: dict[str, str], token: str, than: dict[str, Any]) -> Tra:
    duong = "/" + duong.split("/", 2)[2]                      # bỏ /vXX.X
    if duong == "/debug_token":
        return 200, {"data": {"is_valid": True, "expires_at": 0, "data_access_expires_at": 0}}
    cua = {TOKEN_TRANG: TRANG, TOKEN_IG: IG, TOKEN_WA: WA}.get(token)
    if cua is None:
        return 401, {"error": {"code": 190, "message": "Invalid OAuth access token"}}
    if cach == "POST" and duong.endswith("/messages"):
        ai = duong.split("/")[1]
        if ai not in ("me", cua):
            return 400, {"error": {"code": 100, "message": "token không thuộc tài khoản này"}}
        if than.get("sender_action"):
            return 200, {"recipient_id": "x"}
        if token == TOKEN_WA:
            ma = _ghi("whatsapp", str(than["to"]), than["text"]["body"])
            return 200, {"messages": [{"id": ma}]}
        kenh = "facebook" if token == TOKEN_TRANG else "instagram"
        return 200, {"message_id": _ghi(kenh, str(than["recipient"]["id"]), than["message"]["text"])}
    if cach == "GET" and duong == "/me":
        if hoi.get("fields") == "instagram_business_account":
            return 200, {"instagram_business_account": {"id": cua}}
        return 200, {"id": cua, "name": "Tài khoản thử"}
    if cach == "GET" and duong.count("/") == 1:
        return 200, {"id": duong[1:], "name": "Khách thử"}
    return 200, {"success": True, "data": []}


def zalo(may: str, duong: str, hoi: dict[str, str], token: str, than: dict[str, Any]) -> Tra:
    if may == "oauth.zaloapp.com":
        with _khoa:
            # Zalo giết refresh token ngay khi dùng: giả đúng luật ấy.
            if than.get("refresh_token") != _refresh[0]:
                return 200, {"error": -14014, "error_name": "Invalid refresh token"}
            _refresh[0] = f"refresh-oa-{time.monotonic_ns()}"
            return 200, {"access_token": TOKEN_OA, "refresh_token": _refresh[0], "expires_in": "90000"}
    if token != TOKEN_OA:
        return 200, {"error": -216, "message": "Access token is invalid"}
    if duong == "/v2.0/oa/getoa":
        return 200, {"error": 0, "data": {"oa_id": OA, "name": "OA thử"}}
    if duong == "/v3.0/oa/message/cs":
        ma = _ghi("zalo_oa", str(than["recipient"]["user_id"]), than["message"]["text"])
        return 200, {"error": 0, "data": {"message_id": ma}}
    if duong == "/v3.0/oa/user/detail":
        return 200, {"error": 0, "data": {"display_name": "Khách Zalo"}}
    return 200, {"error": 404, "message": "empty or invalid API"}


def telegram(duong: str, than: dict[str, Any]) -> Tra:
    _, bot, phuong_thuc = duong.split("/", 2)
    if bot != f"bot{TOKEN_BOT}":
        return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
    if phuong_thuc == "getMe":
        return 200, {"ok": True, "result": {"id": int(BOT), "is_bot": True, "first_name": "Bot",
                                            "username": "thu_bot"}}
    if phuong_thuc == "getUpdates":
        if int(than.get("offset") or 0) <= 1:
            nguoi = {"id": 5006, "is_bot": False, "first_name": "Khách Telegram thử"}
            return 200, {"ok": True, "result": [{"update_id": 1, "message": {
                "message_id": 1, "date": int(time.time()), "text": TIN_TELEGRAM,
                "from": nguoi, "chat": {"id": 5006, "type": "private"}}}]}
        time.sleep(2)
        return 200, {"ok": True, "result": []}
    if phuong_thuc == "sendMessage":
        _ghi("telegram", str(than["chat_id"]), str(than["text"]))
        return 200, {"ok": True, "result": {"message_id": 2}}
    return 200, {"ok": True, "result": True}


class XuLy(BaseHTTPRequestHandler):
    def _lam(self, cach: str) -> None:
        tho = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
        try:
            than = json.loads(tho) if tho.startswith("{") else {k: v[0] for k, v in parse_qs(tho).items()}
        except ValueError:
            than = {}
        u = urlsplit(self.path)
        hoi = {k: v[0] for k, v in parse_qs(u.query).items()}
        may = (self.headers.get("Host") or "").split(":")[0]
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ") \
            or hoi.get("access_token") or self.headers.get("access_token") or ""
        try:
            if u.path == "/_da_gui":
                with _khoa:
                    ma, ra = 200, {"da_gui": list(_da_gui)}
            elif may == "graph.facebook.com":
                ma, ra = graph(cach, u.path, hoi, token, than)
            elif may == "api.telegram.org":
                ma, ra = telegram(u.path, than)
            else:
                ma, ra = zalo(may, u.path, hoi, token, than)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            # Thân thiếu trường mà nền tảng đòi: từ chối và in ra để tìm.
            print(f"SAI HỢP ĐỒNG {may}{u.path}: {type(exc).__name__} {exc} {tho[:300]}", flush=True)
            ma, ra = 400, {"error": {"code": 100, "message": "thiếu trường"}}
        than_ra = json.dumps(ra).encode()
        self.send_response(ma)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(than_ra)))
        self.end_headers()
        self.wfile.write(than_ra)
        print(f"{cach} {may}{u.path} -> {ma}", flush=True)

    def do_GET(self) -> None:
        self._lam("GET")

    def do_POST(self) -> None:
        self._lam("POST")

    def log_message(self, *_: Any) -> None:
        pass


if __name__ == "__main__":
    may_chu = ThreadingHTTPServer(("0.0.0.0", 443), XuLy)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(sys.argv[1], sys.argv[2])
    may_chu.socket = ctx.wrap_socket(may_chu.socket, server_side=True)
    may_chu.serve_forever()

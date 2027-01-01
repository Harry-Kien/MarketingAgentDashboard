"""
Diễn tập NĂM kênh ngoài: tin vào -> đúng cửa hàng -> nhân viên trả lời -> nền tảng nhận.

Một phần của `dien_tap_saas` (đừng chạy riêng). Facebook, Instagram, Zalo OA đi
qua CỔNG bằng ứng dụng dùng chung; WhatsApp về thẳng tên miền cửa hàng; Telegram
do cửa hàng tự kéo. Zalo cá nhân cần quét QR bằng điện thoại nên không có ở đây.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.deployment import cua_hang as ch
from scripts.development import nen_tang_gia as gia

MAY_GIA = "cskh-nen-tang-gia"
META_APP_ID, META_SECRET = "900001", "bi-mat-meta-dien-tap"
ZALO_APP_ID, ZALO_SECRET = "900002", "bi-mat-zalo-dien-tap"


def sinh_chung_chi(thu_muc: Path) -> None:
    """CA + chứng chỉ cho các tên miền giả. Sống một ngày, chỉ trong thư mục tạm."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    nay = datetime.now(timezone.utc)

    def ky(ten: str, khoa, ca_ten, ca_khoa, la_ca: bool):
        b = (x509.CertificateBuilder()
             .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ten)]))
             .issuer_name(ca_ten).public_key(khoa.public_key())
             .serial_number(x509.random_serial_number())
             .not_valid_before(nay - timedelta(hours=1)).not_valid_after(nay + timedelta(days=1))
             .add_extension(x509.BasicConstraints(ca=la_ca, path_length=None), critical=True)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(khoa.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_khoa.public_key()),
                            critical=False))
        if la_ca:
            b = b.add_extension(x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False), critical=True)
        else:
            b = b.add_extension(x509.SubjectAlternativeName(
                [x509.DNSName(t) for t in gia.TEN_MIEN]), critical=False)
        return b.sign(ca_khoa, hashes.SHA256())

    ca_khoa, khoa = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_ten = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "dien-tap")])
    pem = serialization.Encoding.PEM
    (thu_muc / "ca.pem").write_bytes(ky("dien-tap", ca_khoa, ca_ten, ca_khoa, True).public_bytes(pem))
    (thu_muc / "cert.pem").write_bytes(
        ky("nen-tang-gia", khoa, ca_ten, ca_khoa, False).public_bytes(pem))
    (thu_muc / "key.pem").write_bytes(khoa.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def dien_ung_dung_chung() -> None:
    """Như người vận hành mở .env.nen điền tay — trước `cong bat`."""
    tep = ch.TRIEN_KHAI / ".env.nen"
    gia_tri = {"CONG_META_APP_ID": META_APP_ID, "CONG_META_APP_SECRET": META_SECRET,
               "CONG_ZALO_OA_APP_ID": ZALO_APP_ID, "CONG_ZALO_OA_SECRET_KEY": ZALO_SECRET}
    with tep.open("a", encoding="utf-8", newline="\n") as f:
        f.writelines(f"{k}={v}\n" for k, v in gia_tri.items())


def dung_may_gia(lenh: Callable[..., str]) -> None:
    thu_muc = Path(tempfile.mkdtemp(prefix="dien-tap-"))
    sinh_chung_chi(thu_muc)
    thu_muc.chmod(0o755)
    for t in thu_muc.iterdir():
        t.chmod(0o644)
    lenh("docker", "run", "-d", "--rm", "--name", MAY_GIA, "--user", "0", "--network", "cskh-nen",
         *(x for t in gia.TEN_MIEN for x in ("--network-alias", t)),
         "-v", f"{thu_muc}:/cc:ro", "-v", f"{ch.GOC / 'scripts' / 'development'}:/ma:ro",
         "--entrypoint", "python", ch.IMAGE_APP, "/ma/nen_tang_gia.py", "/cc/cert.pem", "/cc/key.pem")
    ca = (thu_muc / "ca.pem").read_text()
    for c in ("cskh-cong", *(f"cskh-{m}-app" for m in ("dientapa", "dientapb"))):
        kq = subprocess.run(
            ["docker", "exec", "-i", "--user", "0", c, "python", "-c",
             "import certifi,sys; open(certifi.where(),'a').write('\\n'+sys.stdin.read())"],
            input=ca, text=True, capture_output=True)
        if kq.returncode:
            raise SystemExit(f"HỎNG: đưa CA thử vào {c}: {kq.stderr[-500:]}")
        lenh("docker", "restart", c)


def da_gui() -> list[dict[str, Any]]:
    ra = subprocess.run(
        ["docker", "exec", MAY_GIA, "python", "-c",
         "import ssl,urllib.request as u; print(u.urlopen('https://127.0.0.1/_da_gui',"
         "context=ssl._create_unverified_context()).read().decode())"],
        capture_output=True, text=True, encoding="utf-8")
    return json.loads(ra.stdout)["da_gui"] if ra.returncode == 0 else []


def _ky_meta(than: bytes, bi_mat: str = META_SECRET) -> dict[str, str]:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(bi_mat.encode(), than, hashlib.sha256).hexdigest()}


def _ky_zalo(than: bytes, moc: str) -> dict[str, str]:
    chuoi = ZALO_APP_ID + than.decode() + moc + ZALO_SECRET
    return {"X-ZEvent-Signature": "mac=" + hashlib.sha256(chuoi.encode()).hexdigest()}


def _ms() -> int:
    return int(time.time() * 1000)


def tin_meta(doi_tuong: str, trang: str, khach: str, chu: str) -> bytes:
    return json.dumps({"object": doi_tuong, "entry": [{"id": trang, "time": _ms(), "messaging": [{
        "sender": {"id": khach}, "recipient": {"id": trang}, "timestamp": _ms(),
        "message": {"mid": f"m-{khach}", "text": chu}}]}]}, ensure_ascii=False).encode()


def tin_whatsapp(khach: str, chu: str) -> bytes:
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{
        "field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": gia.WA},
            "contacts": [{"wa_id": khach, "profile": {"name": "Khách WA"}}],
            "messages": [{"from": khach, "id": f"wamid.{khach}", "type": "text",
                          "timestamp": str(int(time.time())), "text": {"body": chu}}]}}]}]},
        ensure_ascii=False).encode()


@dataclass(frozen=True)
class Kenh:
    ten: str
    ma_ngoai: str
    khach: str
    khoa: dict[str, str] = field(hash=False)
    chu: str = ""


KENH = (
    Kenh("facebook", gia.TRANG, "5001", {"access_token": gia.TOKEN_TRANG}, "Facebook: còn hàng không"),
    Kenh("instagram", gia.IG, "5002", {"access_token": gia.TOKEN_IG, "app_secret": META_SECRET},
         "Instagram: giá bao nhiêu"),
    Kenh("zalo_oa", gia.OA, "5003", {"refresh_token": gia.REFRESH_OA}, "Zalo: ship tỉnh không"),
    Kenh("whatsapp", gia.WA, "84900005004",
         {"access_token": gia.TOKEN_WA, "app_secret": META_SECRET}, "WhatsApp: tư vấn giúp"),
    Kenh("telegram", gia.BOT, "5006", {"bot_token": gia.TOKEN_BOT}, gia.TIN_TELEGRAM),
)


def dien_tap(cong, cua_hang, cua_hang_khac, dat: Callable[..., None], cho: Callable[..., Any]) -> None:
    """`cong`, `cua_hang`, `cua_hang_khac` là các `Trinh` đã đăng nhập (trừ cổng)."""
    for k in KENH:
        ma, tk, _ = cua_hang.goi("POST", "/api/channel-accounts", {
            "channel": k.ten, "display_name": f"Thử {k.ten}", "external_account_id": k.ma_ngoai,
            "capabilities": {"send_text": True, "receive_message": True}, "credentials": k.khoa})
        dat(f"{k.ten}: nối kênh", ma == 201, tk)
        # Tắt AI trước khi mở kênh: diễn tập không gọi model.
        cua_hang.goi("POST", f"/api/channel-accounts/{tk['id']}/agent",
                     {"bat": False, "ly_do": "diễn tập"})
        ma, ra, _ = cua_hang.goi("POST", f"/api/channel-accounts/{tk['id']}/verify", {})
        dat(f"{k.ten}: nền tảng xác nhận kết nối", ma == 200 and "ok" in json.dumps(ra), ra)
        ma, ra, _ = cua_hang.goi("POST", f"/api/channel-accounts/{tk['id']}/enable")
        dat(f"{k.ten}: bật kênh", ma == 200, ra)

    gia_mao = tin_meta("page", gia.TRANG, "6666", "tin giả")
    dat("cổng từ chối tin Meta ký sai bí mật", cong.goi_tho(
        "/webhook/native/meta", gia_mao, _ky_meta(gia_mao, "bi-mat-sai"))[0] == 401)

    def giao(k: Kenh) -> bool:
        """Gửi lại tới khi cổng đã có tuyến — như Meta gửi lại; hộp thư chống trùng."""
        if k.ten == "whatsapp":
            than = tin_whatsapp(k.khach, k.chu)
            return cua_hang.goi_tho("/webhook/native/meta", than, _ky_meta(than))[0] == 200
        if k.ten == "zalo_oa":
            moc = str(_ms())
            than = json.dumps({"event_name": "user_send_text", "app_id": ZALO_APP_ID,
                               "sender": {"id": k.khach}, "recipient": {"id": k.ma_ngoai},
                               "message": {"msg_id": "z-1", "text": k.chu}, "timestamp": moc},
                              ensure_ascii=False).encode()
            ma, ra, _ = cong.goi_tho("/webhook/native/zalo-oa", than, _ky_zalo(than, moc))
        else:
            than = tin_meta("page" if k.ten == "facebook" else "instagram", k.ma_ngoai, k.khach, k.chu)
            ma, ra, _ = cong.goi_tho("/webhook/native/meta", than, _ky_meta(than))
        return ma == 200 and isinstance(ra, dict) and ra.get("da_chuyen") == 1

    for k in KENH:
        if k.ten != "telegram":
            dat(f"{k.ten}: tin khách tới đúng cửa hàng", bool(cho(lambda k=k: giao(k), 45)))

    for k in KENH:
        def tim(k=k) -> dict | None:
            ds = cua_hang.goi("GET", "/api/conversations")[1]
            return next((x for x in ds if k.chu in json.dumps(x, ensure_ascii=False)), None)
        hop = cho(tim, 45)
        dat(f"{k.ten}: tin nằm trong hộp thư", hop is not None)
        chu = f"Shop trả lời {k.ten}"
        ma, ra, _ = cua_hang.goi("POST", f"/api/conversations/{hop['id']}/send", {"text": chu})
        dat(f"{k.ten}: nhân viên trả lời", ma == 200, ra)
        mong = {"kenh": k.ten, "toi": k.khach, "chu": chu}
        dat(f"{k.ten}: nền tảng nhận đúng câu trả lời", bool(cho(lambda m=mong: m in da_gui(), 45)),
            da_gui())
        # Đúng MỘT lần: gửi lặp là khách thấy shop nói hai câu giống nhau.
        dat(f"{k.ten}: không gửi lặp", da_gui().count(mong) == 1, da_gui())

    dat("cửa hàng khác không thấy tin nào",
        cua_hang_khac.goi("GET", "/api/conversations")[:2] == (200, []))
    dat("đăng nhập Facebook quay về đúng cửa hàng", cong.goi(
        "GET", "/noi/meta/callback?state=dientapa.x&code=y")[2].get("Location", "").startswith(
        "https://dientapa.localhost/api/connect/meta/callback"))

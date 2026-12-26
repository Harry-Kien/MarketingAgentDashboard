"""
Mặt phẳng điều khiển SaaS: dựng, dừng, sao lưu, xoá từng CỬA HÀNG.

    python -m scripts.deployment.cua_hang khoi_tao                     sinh trien_khai/.env.nen + Caddyfile
    python -m scripts.deployment.cua_hang tao <ma> --ten "Tên" --ten-mien shop.vi-du.vn
    python -m scripts.deployment.cua_hang liet_ke
    python -m scripts.deployment.cua_hang kiem                         mã thoát ≠ 0 nếu có cửa hàng hỏng
    python -m scripts.deployment.cua_hang tam_dung <ma> | chay <ma>
    python -m scripts.deployment.cua_hang khoi_dong_lai <ma>           DỰNG LẠI container: áp .env và image mới
    python -m scripts.deployment.cua_hang sao_luu <ma> | --tat-ca
    python -m scripts.deployment.cua_hang thu_phuc_hoi <ma> | --tat-ca
    python -m scripts.deployment.cua_hang giai_ma <tệp.cskh> --ra <tệp>  mở bản sao lưu để khôi phục THẬT
    python -m scripts.deployment.cua_hang cong bat | noi <ma> | trang_thai   cổng nền tảng
    python -m scripts.deployment.cua_hang xoa <ma> --xac-nhan <ma>     sao lưu TRƯỚC, rồi mới xoá

MÔ HÌNH SILO
------------
Mỗi cửa hàng: một CSDL `ch_<ma>` + role `ch_<ma>` (không phải superuser,
chỉ sở hữu CSDL của mình), một container app, một container sidecar, một
volume dữ liệu, một tên miền có TLS. Chung: máy chủ Postgres và Caddy
(`trien_khai/docker-compose.nen.yml`). Lý do chọn silo thay vì RLS:
docs/superpowers/plans/2026-10-15-giai-doan-2-nen-saas-silo.md.

KHÔNG IN BÍ MẬT
---------------
Mật khẩu CSDL, khoá vault, mật khẩu quản trị viên đầu tiên đều ghi vào tệp
trong `trien_khai/cua_hang/<ma>/` (bị .gitignore chặn). SQL chứa mật khẩu
đi qua stdin của `psql`, không qua đối số dòng lệnh — đối số nằm trong danh
sách tiến trình mà ai trên máy cũng đọc được.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from scripts.deployment import han_goi

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GOC = Path(__file__).resolve().parents[2]
TRIEN_KHAI = GOC / "trien_khai"
THU_MUC = TRIEN_KHAI / "cua_hang"
MAU = TRIEN_KHAI / "mau"
CADDYFILE = TRIEN_KHAI / "caddy" / "Caddyfile"
ENV_NEN = TRIEN_KHAI / ".env.nen"
SAO_LUU = TRIEN_KHAI / "sao_luu"

PG = "cskh-postgres"
PG_QUAN_TRI = "quan_tri"
CSDL_DIEU_KHIEN = "saas_dieu_khien"
IMAGE_APP = os.environ.get("CSKH_IMAGE_APP", "cskh-app:latest")
IMAGE_SIDECAR = os.environ.get("CSKH_IMAGE_SIDECAR", "cskh-sidecar:latest")

# Gói cước: (số kênh, số nhân viên đang hoạt động, hội thoại AI mỗi tháng).
# 0 = không giới hạn. App tự chặn khi vượt — agent/goi_cuoc.py.
GOI: dict[str, tuple[int, int, int]] = {
    "dung_thu": (2, 3, 200),
    "co_ban": (3, 5, 1500),
    "chuyen_nghiep": (10, 20, 8000),
    "khong_gioi_han": (0, 0, 0),
}

# Gói đặt cho cửa hàng NHẬP từ máy cũ khi `.env` máy cũ không khai gói. Máy
# một-cửa-hàng không có GOI_* nên đang chạy không giới hạn; để nó rơi về hạn
# mức dùng thử của mẫu (200 hội thoại AI/tháng) là cửa hàng thật chuyển giữa
# tháng hết lượt ngay lần khởi động đầu, AI chuyển người MỌI khách mới. Cùng ý
# với hạn dùng: cửa hàng nhập không có hạn cho tới khi người vận hành gõ
# `gia_han` (docs/deployment/trien-khai-saas.md). Siết lại là việc CÓ CHỦ Ý:
# `cua_hang goi <mã> <gói>`.
GOI_SAU_NHAP = "khong_gioi_han"

# Mã đi thẳng vào TÊN role/CSDL/container — định danh SQL không tham số hoá
# được, nên chặn ở đây bằng danh sách ký tự cho phép, không bằng thoát chuỗi.
_MA = re.compile(r"^[a-z0-9]{3,20}$")
_TEN_MIEN = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class LoiCuaHang(Exception):
    """Lỗi người vận hành sửa được — in ra, mã thoát 2."""


# ---------------------------------------------------------------- thuần

def kiem_ma(ma: str) -> str:
    if not _MA.match(ma or ""):
        raise LoiCuaHang("Mã cửa hàng: 3–20 ký tự, chỉ chữ thường không dấu và số.")
    return ma


def kiem_ten_mien(ten_mien: str) -> str:
    ten_mien = (ten_mien or "").strip().lower()
    if not _TEN_MIEN.match(ten_mien):
        raise LoiCuaHang(f"Tên miền không hợp lệ: {ten_mien!r}")
    return ten_mien


def sinh_bi_mat() -> dict[str, str]:
    """Bí mật RIÊNG cho một cửa hàng. Không ký tự nào cần thoát trong URL/SQL."""
    return {
        "MAT_KHAU_DB": secrets.token_urlsafe(24),
        "KHOA_VAULT": base64.b64encode(secrets.token_bytes(32)).decode(),
        "WEBHOOK_SECRET": secrets.token_urlsafe(32),
        "SIDECAR_SECRET": secrets.token_urlsafe(32),
    }


def dien(mau: str, gia_tri: dict[str, str]) -> str:
    """Thay «KHOA». Còn «…» nào sót là nổ — tệp cấu hình thiếu một giá trị
    trông y hệt tệp đúng, và app lên với chuỗi «X» làm mật khẩu."""
    for k, v in gia_tri.items():
        mau = mau.replace(f"«{k}»", v)
    if (con := re.findall(r"«[A-Z_]+»", mau)):
        raise LoiCuaHang(f"mẫu còn chỗ chưa điền: {sorted(set(con))}")
    return mau


UID_APP = 10001       # người dùng `cskh` trong Dockerfile

# Đuôi bản sao lưu đã mã hoá — cùng định dạng gói chuyển nhà (scripts/deployment/goi_ma_hoa.py).
DUOI_MA_HOA = ".cskh"

# Dấu mốc ghi vào volume dữ liệu của cửa hàng. Tên khớp `agent/suc_khoe.py`
# và `scripts/maintenance/san_sang.py` — tests/unit/platform/test_sao_luu_silo.py canh không lệch.
DAU_MOC_SAO_LUU = ".sao_luu_may_chu"
DAU_MOC_NGOAI_MAY = ".sao_luu_ra_ngoai_may"
DAU_MOC_THU_PHUC_HOI = ".thu_phuc_hoi"
DAU_MOC_NGUOI_CANH = ".canh_gac_ngoai"
DAU_MOC_PING = ".ping_con_song"


def _ghi_ma_hoa(tep: Path, ban_ro: bytes, mat_khau: str, goi_ma_hoa) -> None:
    """Mã hoá trong bộ nhớ rồi ghi qua tệp tạm: bản rõ không chạm đĩa, tệp dở không mang tên thật."""
    import io

    tam = tep.with_name(tep.name + ".dang-ghi")
    with tam.open("wb") as f:
        goi_ma_hoa.ma_hoa(io.BytesIO(ban_ro), f, mat_khau)
    _chi_chu_doc(tam)
    tam.replace(tep)


def doc_env_cua_hang(tep: Path) -> dict[str, str]:
    if not tep.exists():
        return {}
    return {k: v.strip() for k, v in
            re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", tep.read_text(encoding="utf-8"), re.M)}


def _ping_that(url: str, song: bool) -> bool:
    """GET <url> (sống) hoặc <url>/fail (hỏng), kiểu Healthchecks. Không in URL — nó là bí mật."""
    import urllib.error
    import urllib.request

    dich = url.rstrip("/") + ("" if song else "/fail")
    try:
        urllib.request.urlopen(urllib.request.Request(dich, method="GET"), timeout=10).close()
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def doc_khoa_gcp(tep: Path) -> dict[str, str]:
    """
    Kiểm tệp khoá service account của Google Cloud (Vertex AI). Trả
    project_id và client_email — KHÔNG BAO GIỜ trả hay in private_key.

    Kiểm ngay lúc tạo cửa hàng chứ không để app tự phát hiện: khoá sai thì
    app vẫn lên khoẻ, healthz xanh, và agent chuyển người MỌI tin vì không
    gọi được mô hình — hỏng im lặng.
    """
    try:
        d = json.loads(Path(tep).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LoiCuaHang(f"không đọc được tệp khoá GCP ({type(exc).__name__})") from None
    if d.get("type") != "service_account":
        raise LoiCuaHang("tệp khoá GCP phải là khoá SERVICE ACCOUNT (type=service_account), "
                         "không phải OAuth client hay thông tin gcloud của người dùng.")
    thieu = [k for k in ("project_id", "client_email", "private_key") if not d.get(k)]
    if thieu:
        raise LoiCuaHang(f"tệp khoá GCP thiếu {', '.join(thieu)}")
    return {"project_id": str(d["project_id"]), "client_email": str(d["client_email"])}


def khoi_mo_hinh(gcp: dict[str, str] | None) -> tuple[str, str]:
    """(khối .env cho mô hình, dòng mount khoá vào compose)."""
    if not gcp:
        return ("# --- Mô hình: cửa hàng tự nhập khoá ở dashboard (Cấu hình → Model) ---\n"
                "LLM_PROVIDER=gemini_api\nGEMINI_API_KEY=", "")
    return ("# --- Mô hình: Vertex AI qua service account (tệp gcp.json cạnh .env, chỉ đọc) ---\n"
            f"# Tài khoản: {gcp['client_email']}\n"
            "LLM_PROVIDER=gemini\n"
            f"GCP_PROJECT_ID={gcp['project_id']}\n"
            "GCP_REGION=global\n"
            "GEMINI_REGION=us-central1\n"
            "GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/gcp.json",
            "      - ./gcp.json:/run/secrets/gcp.json:ro\n")


def sinh_tep(ma: str, ten_mien: str, bi_mat: dict[str, str], *,
             image_app: str = IMAGE_APP, image_sidecar: str = IMAGE_SIDECAR,
             gcp: dict[str, str] | None = None) -> dict[str, str]:
    k, nv, ai = GOI["dung_thu"]
    mo_hinh, gcp_mount = khoi_mo_hinh(gcp)
    gia_tri = {"MA": ma, "TEN_MIEN": ten_mien, "IMAGE_APP": image_app,
               "IMAGE_SIDECAR": image_sidecar, "GIOI_HAN_KENH": str(k),
               "GIOI_HAN_NHAN_VIEN": str(nv), "GIOI_HAN_AI": str(ai),
               "MO_HINH": mo_hinh, "GCP_MOUNT": gcp_mount, **bi_mat}
    return {
        ".env": dien((MAU / "env.cua_hang").read_text(encoding="utf-8"), gia_tri),
        "compose.yml": dien((MAU / "compose.cua_hang.yml").read_text(encoding="utf-8"), gia_tri),
    }


CONG_CONTAINER = "cskh-cong"
CONG_NOI_BO = f"http://{CONG_CONTAINER}:8000"
# Thứ người vận hành tự điền vào .env.nen -> biến mà cửa hàng đọc.
_UNG_DUNG_CHUNG = {"CONG_META_APP_ID": "META_APP_ID", "CONG_META_APP_SECRET": "META_APP_SECRET",
                   "CONG_ZALO_OA_APP_ID": "ZALO_OA_APP_ID",
                   "CONG_ZALO_OA_SECRET_KEY": "ZALO_OA_SECRET_KEY"}
# (tên cho người đọc, khoá App ID, khoá bí mật). Khoá App ID cũng là CỜ ghi
# vào .env cửa hàng: có cờ = cửa hàng đang dùng chung ứng dụng ấy.
_CAP_UNG_DUNG = (("Meta", "CONG_META_APP_ID", "CONG_META_APP_SECRET"),
                 ("Zalo OA", "CONG_ZALO_OA_APP_ID", "CONG_ZALO_OA_SECRET_KEY"))

# Số bước trong tài liệu mà lời nhắc của lệnh trỏ tới. Để ở MỘT chỗ và có
# test đối chiếu với đề mục thật (tests/unit/security/test_cua_hang_van_hanh.py):
# số gõ thẳng trong câu in đã từng trỏ sai bước mà không ai biết.
BUOC_LEN_VPS_KHAI_WEBHOOK = 8          # docs/deployment/len-vps.md
BUOC_CONG_DIEN_UNG_DUNG = 3            # docs/deployment/cong-nen-tang.md
BUOC_CONG_KHAI_DIA_CHI = (4, 5)        # như trên: Meta, Zalo

# Che nhật ký của Caddy. Khi upstream không trả lời (cổng/app đang dựng lại
# hay đã chết), Caddy ghi lỗi kèm NGUYÊN request: `uri` có `code=…` (mã cấp
# quyền OAuth, đổi được ra token Trang), `hub.verify_token=…`, `state=…`;
# header có X-Hub-Signature-256, khoá tích hợp, secret token của Telegram.
# `docker logs cskh-caddy` giữ chúng tới khi log xoay vòng.
#
# Che chứ KHÔNG tắt: dòng lỗi ấy là thứ duy nhất nói upstream đang chết.
# Đặt ở khối TOÀN CỤC vì lượt quay về OAuth của ứng dụng riêng đi qua tên
# miền cửa hàng, không chỉ qua cổng. Bỏ cả query và cả khối header thay vì
# liệt kê tên: danh sách đen thiếu một tên mới là lộ lại trong im lặng.
# Đã chạy thật với Caddy 2.11 (validate + tái hiện upstream tắt) 25.12.2026;
# bộ lọc `regexp` cần Caddy >= 2.5.
CADDY_DA_CHE = "?[da-che]"
_CADDY_CHE_NHAT_KY = f"""\tlog {{
\t\tformat filter {{
\t\t\twrap json
\t\t\tfields {{
\t\t\t\trequest>uri regexp "[?].*" "{CADDY_DA_CHE}"
\t\t\t\trequest>headers delete
\t\t\t\tresp_headers delete
\t\t\t}}
\t\t}}
\t}}
"""


def sinh_caddy_cong(ten_mien: str) -> str:
    """
    Cổng nền tảng ra Internet qua Caddy — TRỪ hai đường chỉ dành cho bên trong.

    `/tuyen` quyết định tin của Trang nào về cửa hàng nào. Cửa hàng gọi nó
    qua mạng Docker; chặn ở Caddy để khoá của cửa hàng không phải là lớp
    bảo vệ duy nhất.
    """
    return f"""{kiem_ten_mien(ten_mien)} {{
\tencode gzip
\trequest_body {{
\t\tmax_size 20MB
\t}}
\theader {{
\t\tStrict-Transport-Security "max-age=31536000"
\t\tX-Content-Type-Options nosniff
\t\tReferrer-Policy no-referrer
\t\t-Server
\t}}
\t@noi_bo path /tuyen* /trang-thai*
\trespond @noi_bo 404
\treverse_proxy {CONG_CONTAINER}:8000
}}
"""


def env_cong_cho_cua_hang(ma: str, nen: dict[str, str], khoa: str) -> dict[str, str]:
    """
    Biến môi trường nối MỘT cửa hàng vào cổng (rỗng nếu cổng chưa bật).

    Ứng dụng chưa điền thì KHÔNG ghi dòng nào cho nó: `META_APP_ID=` rỗng
    trong .env trông như đã cấu hình mà thực ra che mất giá trị mặc định.
    """
    if not nen.get("CONG_TEN_MIEN"):
        return {}
    ra = {"MA_CUA_HANG": ma, "CONG_NEN_TANG_URL": f"https://{nen['CONG_TEN_MIEN']}",
          "CONG_NEN_TANG_NOI_BO": CONG_NOI_BO, "CONG_NEN_TANG_KHOA": khoa}
    for _, *cap in _CAP_UNG_DUNG:
        if all(nen.get(k) for k in cap):          # đủ CẶP mới ghi: nửa cặp là ứng dụng hỏng
            ra.update({_UNG_DUNG_CHUNG[k]: nen[k] for k in cap})
            # Cờ "ứng dụng NÀO là ứng dụng chung": cửa hàng so App ID đang dùng
            # với nó. Không có cờ thì ứng dụng riêng mang từ máy cũ cũng bị coi
            # là ứng dụng chung chỉ vì nằm trong .env.
            ra[cap[0]] = nen[cap[0]]
    return ra


def ung_dung_chung_thieu(nen: dict[str, str]) -> dict[str, list[str]]:
    """Tên ứng dụng -> khoá CÒN TRỐNG trong .env.nen. Rỗng = đủ cặp, dùng chung được."""
    return {ten: [k for k in cap if not nen.get(k)] for ten, *cap in _CAP_UNG_DUNG}


def ung_dung_cua_hang_dung_chung(env: dict[str, str]) -> list[str]:
    """
    Ứng dụng mà MỘT cửa hàng thật sự đi qua cổng, đọc từ .env của chính nó.

    Đọc .env cửa hàng chứ không suy từ .env.nen: thứ app nạp lúc khởi động
    mới là sự thật, và hai tệp lệch nhau đúng vào lúc người vận hành sửa
    .env.nen mà chưa `cong noi` lại.
    """
    if not env.get("CONG_NEN_TANG_KHOA"):
        return []
    return [ten for ten, co, _ in _CAP_UNG_DUNG if env.get(co)]


def canh_bao_noi_cong(ma: str, env: dict[str, str], nen: dict[str, str]) -> list[str]:
    """
    Cảnh báo khi cửa hàng có khoá cổng mà ứng dụng dùng chung CHƯA tới nơi.

    `env_cong_cho_cua_hang` chỉ ghi ứng dụng khi đủ cặp. Thiếu cặp thì cửa
    hàng vẫn lên khoẻ và chạy đường ứng dụng RIÊNG — trong khi lệnh in "đã
    nối" và người vận hành tin là đã dùng chung. Rỗng = không có gì phải báo.

    Trống CẢ cặp của một ứng dụng khi ứng dụng kia đã đủ là chủ ý (tài liệu
    cho phép chỉ dùng Meta hoặc chỉ dùng Zalo) — không cảnh báo.
    """
    if not env.get("CONG_NEN_TANG_KHOA"):
        return []
    thieu = ung_dung_chung_thieu(nen)
    ra = [f"CẢNH BÁO: {ten} — trien_khai/.env.nen thiếu {k[0]} (mới điền nửa cặp): "
          f"ứng dụng {ten} KHÔNG được dùng chung."
          for ten, k in thieu.items() if len(k) == 1]
    if not ung_dung_cua_hang_dung_chung(env):
        trong = [k for ks in thieu.values() for k in ks]
        ly_do = (f"trien_khai/.env.nen còn trống: {', '.join(trong)}" if trong else
                 "ứng dụng đã điền trong .env.nen nhưng chưa được ghi vào .env của cửa hàng")
        ra.append(f"CẢNH BÁO: {ma} đã có khoá cổng nhưng CHƯA dùng chung ứng dụng nào — "
                  f"{ly_do}. Cửa hàng vẫn chạy đường ứng dụng RIÊNG: đăng nhập và webhook về "
                  "thẳng tên miền cửa hàng.")
    if ra:
        ra.append("Việc phải làm: điền đủ cặp App ID + bí mật trong trien_khai/.env.nen (nếu "
                  f"còn trống), chạy lại `cua_hang cong bat`, rồi `cua_hang cong noi {ma}`.")
    return ra


def nhac_webhook(ten_mien: str, env: dict[str, str], *, sau_nhap: bool = False) -> list[str]:
    """
    Lời nhắc khai DNS / webhook sau `tao` và `nhap`, theo ĐÚNG đường cửa hàng đi.

    Cửa hàng dùng chung ứng dụng qua cổng thì webhook do CỔNG nhận. Câu cũ
    ("khai URL webhook theo tên miền ấy") in vô điều kiện; làm theo nó trên
    ứng dụng dùng chung là trỏ webhook của MỌI cửa hàng về một cửa hàng.
    """
    chung = ung_dung_cua_hang_dung_chung(env)
    if not chung:
        if sau_nhap:
            return [f"Tiếp: trỏ DNS {ten_mien} về máy này, rồi khai lại webhook Meta/Zalo OA "
                    f"theo https://{ten_mien} (xem docs/deployment/len-vps.md, bước "
                    f"{BUOC_LEN_VPS_KHAI_WEBHOOK})."]
        return ["Nhớ trỏ DNS tên miền về máy này, rồi khai URL webhook Meta/Zalo theo tên miền ấy."]
    cong = env.get("CONG_NEN_TANG_URL", "cổng nền tảng")
    ra = [f"{'Tiếp' if sau_nhap else 'Nhớ'}: trỏ DNS {ten_mien} về máy này (dashboard của cửa hàng).",
          f"Webhook và đăng nhập {' + '.join(chung)} do CỔNG nhận ({cong}): KHÔNG khai địa chỉ "
          f"nào của ứng dụng dùng chung theo {ten_mien} — làm vậy là cắt tin của mọi cửa hàng khác."]
    rieng = [ten for ten, _, _ in _CAP_UNG_DUNG if ten not in chung]
    if rieng:
        ra.append(f"{' + '.join(rieng)}: không dùng chung. Nếu cửa hàng nối bằng ứng dụng RIÊNG "
                  f"thì khai webhook của ứng dụng riêng ấy theo https://{ten_mien}.")
    return ra


# Bộ đếm của cổng mà khác 0 là có việc phải xem. Bộ đếm KHÔNG nằm ở đây vẫn
# được in (lệnh in mọi thứ cổng trả về) — chỉ không tự làm đỏ lệnh.
_DEM_CONG_BAO_DONG = {
    "khong_tuyen": "tin KHÔNG được giao: Trang/OA chưa cửa hàng nào khai tuyến, hoặc cửa hàng "
                   "giữ nó đang tạm dừng",
    "cua_hang_hong": "cửa hàng không trả lời, trả 5xx, hoặc không nhận chữ ký của cổng — chạy "
                     "`cua_hang kiem`, và `cong noi <mã>` nếu vừa đổi bí mật ứng dụng",
    "cua_hang_ngat": "một cửa hàng hỏng liên tục quá lâu nên cổng THÔI xin nền tảng gửi lại cho "
                     "nó — tin của nó đang mất. Cửa hàng nào: docker logs cskh-cong; rồi "
                     "`cua_hang kiem` và `cong noi <mã>`",
    "chu_ky_sai": "cổng từ chối webhook Meta (401): cổng chưa có CONG_META_APP_SECRET, bí mật "
                  "lệch với ứng dụng thật (sửa .env.nen rồi `cong bat`), hoặc không phải Meta "
                  "gửi — lý do từng lần: docker logs cskh-cong",
    "zalo_chu_ky_sai": "một cửa hàng không nhận chữ ký của sự kiện Zalo OA (401), tin ấy KHÔNG "
                       "được giao và không được gửi lại: OA Secret Key lưu ở cửa hàng lệch với "
                       "Zalo, hoặc không phải Zalo gửi — cửa hàng nào: docker logs cskh-cong",
    "khoa_sai": "cổng từ chối lượt khai tuyến (401): khoá cổng trong .env cửa hàng không khớp "
                "dấu trong sổ — chạy `cong noi <mã>`; cửa hàng nào: docker logs cskh-cong",
    "mat_so": "có yêu cầu bị trả 503 vì cổng không đọc được sổ cửa hàng "
              "(trien_khai/cong/cua_hang.json)",
}


def _bool_cong(gia_tri: object) -> str:
    return "true" if gia_tri is True else "false" if gia_tri is False else str(gia_tri)


def danh_gia_cong(tt: object, nen: dict[str, str]) -> tuple[list[str], list[str]]:
    """
    Đọc câu trả lời `/trang-thai` của cổng -> (dòng in ra, việc HỎNG phải xem).

    In MỌI bộ đếm và MỌI cờ `san_sang` cổng trả về, không theo danh sách gõ
    cứng: cổng thêm bộ đếm mới thì lệnh tự hiện, không phải chờ ai nhớ sửa.

    Thiếu khoá KHÁC với hỏng. Cổng dựng từ image cũ không có `san_sang.so`
    hay ba bộ đếm mới — coi đó là hỏng thì lệnh đỏ vĩnh viễn trên mọi máy
    chưa cập nhật, và bảng luôn đỏ là bảng người ta thôi đọc. Chỉ giá trị
    CÓ MẶT và xấu (false, > 0) mới là hỏng.
    """
    dem = tt.get("dem") if isinstance(tt, dict) else None
    if not isinstance(tt, dict) or not isinstance(dem, dict):
        return (["cổng: trả lời không có bảng `dem`"],
                ["cổng trả lời không có bảng `dem` — không biết nó có đang giao tin hay không"])
    dong = [f"cổng: {tt.get('cua_hang')} cửa hàng, {tt.get('tuyen')} tuyến · "
            + " · ".join(f"{k}={v}" for k, v in sorted(dem.items()))]
    hong = [f"{ten}={dem[ten]} — {nghia}" for ten, nghia in _DEM_CONG_BAO_DONG.items()
            if isinstance(dem.get(ten), (int, float)) and dem[ten] > 0]

    san_sang = tt.get("san_sang")
    if not isinstance(san_sang, dict):
        dong.append("san_sang: cổng không báo (image cổng bản cũ — dựng lại image rồi `cong bat`)")
        return dong, hong
    ghi_chu = ""
    thieu = ung_dung_chung_thieu(nen)
    if san_sang.get("meta") is False:
        # Chỉ dùng Zalo (cặp Meta trống CẢ HAI, cặp Zalo đủ) là cấu hình tài
        # liệu cho phép: Meta chưa sẵn sàng khi ấy là đúng, không phải hỏng.
        if len(thieu["Meta"]) == 2 and not thieu["Zalo OA"]:
            ghi_chu = " (không dùng Meta: cặp CONG_META_* để trống trong .env.nen)"
        else:
            hong.append("san_sang.meta=false — cổng không có bí mật ứng dụng / verify token của "
                        "Meta nên KHÔNG xác minh được webhook Meta nào: điền CONG_META_APP_ID, "
                        "CONG_META_APP_SECRET trong trien_khai/.env.nen rồi chạy lại "
                        "`cua_hang cong bat`")
    if san_sang.get("so") is False:
        hong.append("san_sang.so=false — cổng không đọc được sổ cửa hàng "
                    "(trien_khai/cong/cua_hang.json): MỌI webhook đang bị trả 503. Chạy lại "
                    "`cua_hang cong bat` để ghi lại sổ, rồi kiểm quyền đọc của tệp")
    dong.append("san_sang: " + " · ".join(f"{k}={_bool_cong(v)}" for k, v in sorted(san_sang.items()))
                + ghi_chu)
    return dong, hong


def sinh_so_cong(cac_cua_hang: list[tuple[str, str, str, bool]]) -> str:
    """Sổ cửa hàng của cổng: (mã, tên miền, khoá, đang chạy) -> JSON chỉ giữ DẤU của khoá."""
    return json.dumps({"cua_hang": {
        ma: {"ten_mien": ten_mien, "noi_bo": f"http://cskh-{ma}-app:8000",
             "khoa_sha256": hashlib.sha256(khoa.encode()).hexdigest(), "dang_chay": dang_chay}
        for ma, ten_mien, khoa, dang_chay in sorted(cac_cua_hang)}}, ensure_ascii=False, indent=1) + "\n"


def sinh_caddy(cac_cua_hang: list[tuple[str, str]], email: str = "") -> str:
    dau = ("{\n" + (f"\temail {email}\n" if email else "") + _CADDY_CHE_NHAT_KY + "}\n\n")
    khoi = []
    for ma, ten_mien in sorted(cac_cua_hang):
        khoi.append(f"""{ten_mien} {{
\tencode gzip
\trequest_body {{
\t\tmax_size 20MB
\t}}
\theader {{
\t\tStrict-Transport-Security "max-age=31536000"
\t\tX-Content-Type-Options nosniff
\t\tReferrer-Policy strict-origin-when-cross-origin
\t\tX-Frame-Options SAMEORIGIN
\t\t-Server
\t}}
\treverse_proxy cskh-{ma}-app:8000
}}
""")
    return dau + "\n".join(khoi)


def sinh_caddy_erp(ten_mien: str) -> str:
    """ERPNext qua Caddy: TLS, header bảo mật; nhận tệp tới 50 MB như nginx của ERPNext."""
    return f"""{kiem_ten_mien(ten_mien)} {{
\tencode gzip
\trequest_body {{
\t\tmax_size 50MB
\t}}
\theader {{
\t\tStrict-Transport-Security "max-age=31536000"
\t\tX-Content-Type-Options nosniff
\t\t-Server
\t}}
\treverse_proxy cskh-erp-frontend:8080
}}
"""


_NHAN_MAY_CU = "Mang từ máy cũ (scripts.deployment.chuyen_nha)"
_NHAN_CONG = "Cổng nền tảng: ứng dụng Meta / Zalo OA của nhà cung cấp (cua_hang cong)"


def gop_env(env: str, them: dict[str, str], *, nhan: str = _NHAN_MAY_CU) -> str:
    """
    Gộp giá trị mang từ máy cũ vào .env vừa sinh: khoá đã có thì thay giá
    trị TẠI CHỖ, khoá chưa có thì thêm vào một khối riêng ở cuối — để người
    đọc .env thấy ngay dòng nào đến từ máy cũ.
    """
    dong = env.splitlines()
    con = dict(them)
    for i, d in enumerate(dong):
        m = re.match(r"^([A-Z][A-Z0-9_]*)=", d)
        if m and m.group(1) in con:
            dong[i] = f"{m.group(1)}={con.pop(m.group(1))}"
    if con:
        dong += ["", f"# --- {nhan} ---"]
        dong += [f"{k}={v}" for k, v in sorted(con.items())]
    return "\n".join(dong) + "\n"


# Khi có --gcp-khoa, các khoá này lấy từ tệp khoá/mẫu, KHÔNG từ máy cũ:
# project_id của khoá mới là sự thật, giá trị cũ có thể là dự án khác.
_KHOA_MO_HINH = ("LLM_PROVIDER", "GCP_PROJECT_ID", "GCP_REGION", "GEMINI_REGION")

# Diễn tập trên một máy có cửa hàng THẬT đang chạy: không vòng nền nào (không
# outbox gửi tin, không giữ phiên Zalo — hai sidecar một phiên là Zalo đá
# văng bản thật), không báo động ra ngoài.
_DIEN_TAP = {"VAI_TRO_TIEN_TRINH": "api", "CANH_GAC_WEBHOOK": "", "CANH_GAC_BAT": "false",
             "BAO_NHAN_VIEN_WEBHOOK": "", "BAO_NHAN_VIEN_CHUYEN_NGUOI": "false"}


def cau_hinh_nhap(cau_hinh: dict[str, str], *, co_gcp: bool, co_erp_vps: bool,
                  dien_tap: bool) -> dict[str, str]:
    """Phần thuần của `nhap`: từ cấu hình máy cũ ra giá trị ghi vào .env mới."""
    ra = dict(cau_hinh)
    provider = ra.get("LLM_PROVIDER", "gemini_api").strip().lower()
    if co_gcp:
        for k in _KHOA_MO_HINH:
            ra.pop(k, None)
    elif provider in ("gemini", "vertex"):
        raise LoiCuaHang(f"máy cũ dùng LLM_PROVIDER={provider} (Vertex AI qua gcloud) — trên VPS "
                         "cần tệp khoá service account: thêm --gcp-khoa <tệp.json>")
    if ra.get("ERP_LOAI", "tep").strip().lower() == "erpnext":
        if not co_erp_vps:
            raise LoiCuaHang("máy cũ dùng ERPNext nhưng VPS chưa có: chạy `cua_hang erp khoi_tao` "
                             "+ `erp chay` trước, hoặc thêm --khong-erp để chuyển sang danh mục tệp")
        ra["ERPNEXT_URL"] = ERP_URL_NOI_BO
    if dien_tap:
        ra.update(_DIEN_TAP)
    # `GOI_CUOC=` rỗng trên máy cũ nghĩa là KHÔNG khai gói. Mang dòng rỗng ấy
    # sang là đè mất gói `nhap` đặt sẵn (GOI_SAU_NHAP) bằng một tên trống.
    if not ra.get("GOI_CUOC", "").strip():
        ra.pop("GOI_CUOC", None)
    return ra


def dat_goi_env(env: str, goi: str) -> str:
    """Thay (hoặc thêm) các dòng gói cước trong nội dung .env — giữ nguyên phần còn lại."""
    if goi not in GOI:
        raise LoiCuaHang(f"Không có gói {goi!r}. Có: {', '.join(GOI)}")
    k, nv, ai = GOI[goi]
    return _dat_env(env, {"GOI_CUOC": goi, "GIOI_HAN_KENH": str(k),
                          "GIOI_HAN_NHAN_VIEN": str(nv),
                          "GIOI_HAN_HOI_THOAI_AI_THANG": str(ai)})


def _dat_env(env: str, moi: dict[str, str]) -> str:
    dong = env.splitlines()
    for khoa, gia_tri in moi.items():
        vi_tri = [i for i, d in enumerate(dong) if d.startswith(f"{khoa}=")]
        if vi_tri:
            dong[vi_tri[0]] = f"{khoa}={gia_tri}"
        else:
            dong.append(f"{khoa}={gia_tri}")
    return "\n".join(dong) + "\n"


def _q(s: str) -> str:
    """Chuỗi SQL. Bí mật do `sinh_bi_mat` sinh không có dấu nháy, nhưng
    thoát vẫn bắt buộc — đây là chỗ một ngày nào đó ai đó truyền chuỗi khác."""
    return "'" + s.replace("'", "''") + "'"


def sql_tao_csdl(ma: str, mat_khau: str) -> list[tuple[str, str]]:
    """(CSDL chạy, SQL). Tách vì CREATE DATABASE không chạy trong transaction."""
    kiem_ma(ma)
    r = f"ch_{ma}"
    return [
        ("postgres", f"CREATE ROLE {r} LOGIN PASSWORD {_q(mat_khau)} "
                     "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;"),
        ("postgres", f"CREATE DATABASE {r} OWNER {r};"),
        ("postgres", f"REVOKE ALL ON DATABASE {r} FROM PUBLIC;"),
        # Postgres mặc định cho PUBLIC quyền CONNECT vào MỌI CSDL. Đo được
        # 23.10.2026: role cửa hàng mới kết nối được vào CSDL khác (không đọc
        # được bảng — nhưng một lớp phòng thủ thiếu là một lớp). Thu ở CSDL hệ
        # thống mỗi lần tạo: chạy lại vô hại, và không phụ thuộc ai nhớ làm.
        ("postgres", f"REVOKE CONNECT ON DATABASE postgres, {CSDL_DIEU_KHIEN} FROM PUBLIC;"),
        # Extension tạo bằng superuser: role thường không tạo được `vector`.
        # App chạy schema.sql với CREATE EXTENSION IF NOT EXISTS — có sẵn rồi
        # thì lệnh ấy không đòi quyền gì.
        (r, 'CREATE EXTENSION IF NOT EXISTS vector; '
            'CREATE EXTENSION IF NOT EXISTS unaccent; '
            'CREATE EXTENSION IF NOT EXISTS pg_trgm; '
            'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"; '
            'CREATE EXTENSION IF NOT EXISTS pgcrypto; '
            f'ALTER SCHEMA public OWNER TO {r};'),
    ]


SQL_DIEU_KHIEN = """
CREATE TABLE IF NOT EXISTS cua_hang (
    ma          TEXT PRIMARY KEY CHECK (ma ~ '^[a-z0-9]{3,20}$'),
    ten         TEXT NOT NULL,
    ten_mien    TEXT NOT NULL UNIQUE,
    goi         TEXT NOT NULL DEFAULT 'dung_thu',
    trang_thai  TEXT NOT NULL DEFAULT 'chay'
                CHECK (trang_thai IN ('chay', 'tam_dung', 'da_xoa')),
    tao_luc     TIMESTAMPTZ NOT NULL DEFAULT now(),
    cap_nhat_luc TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Hạn dùng (26.12.2026). NULL = không có hạn: cửa hàng có từ trước phải chạy
-- như cũ, không được tự nhiên hết hạn vì nền tảng vừa cập nhật.
ALTER TABLE cua_hang ADD COLUMN IF NOT EXISTS het_han DATE;
ALTER TABLE cua_hang ADD COLUMN IF NOT EXISTS nhac_han TEXT;
ALTER TABLE cua_hang ADD COLUMN IF NOT EXISTS dung_vi_han BOOLEAN NOT NULL DEFAULT false;
"""


# ---------------------------------------------------------------- tác dụng phụ

Chay = Callable[..., subprocess.CompletedProcess]


def _chay_that(lenh: list[str], *, dau_vao: str | None = None,
               cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(lenh, input=dau_vao, cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", check=False)


def _chay_nhi_phan(lenh, *, dau_vao=None, cwd=None, nhi_phan=False):
    if nhi_phan:
        # dau_vao dạng bytes: đẩy bản sao lưu vào pg_restore qua stdin.
        return subprocess.run(lenh, cwd=cwd, input=dau_vao, capture_output=True, check=False)
    return _chay_that(lenh, dau_vao=dau_vao, cwd=cwd)


def _bay_gio() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MatPhang:
    """Mọi lệnh ra ngoài (docker, psql, HTTP) đi qua `chay` — test thay được."""

    def __init__(self, chay: Chay = _chay_nhi_phan, goc: Path = TRIEN_KHAI,
                 ping: Callable[[str, bool], bool] = _ping_that):
        self.chay = chay
        self.goc = goc
        self.thu_muc = goc / "cua_hang"
        self.ping = ping

    # --- psql qua docker exec, SQL qua stdin ---
    def sql(self, csdl: str, lenh: str, *, mot_dong: bool = False) -> str:
        args = ["docker", "exec", "-i", PG, "psql", "-U", PG_QUAN_TRI, "-d", csdl,
                "-v", "ON_ERROR_STOP=1", "-X", "-q"]
        if mot_dong:
            args += ["-At"]
        kq = self.chay(args, dau_vao=lenh)
        if kq.returncode != 0:
            # stderr của psql có thể nhắc lại câu lệnh — che mật khẩu trước khi in.
            loi = re.sub(r"PASSWORD '[^']*'", "PASSWORD '***'", kq.stderr or "")
            raise LoiCuaHang(f"psql ({csdl}) hỏng: {loi.strip()[:400]}")
        return kq.stdout

    def docker(self, *args: str, cwd: Path | None = None) -> str:
        kq = self.chay(["docker", *args], cwd=cwd)
        if kq.returncode != 0:
            raise LoiCuaHang(f"docker {' '.join(args[:3])} hỏng: {(kq.stderr or '').strip()[:400]}")
        return kq.stdout

    def danh_sach(self) -> list[dict]:
        self.sql(CSDL_DIEU_KHIEN, SQL_DIEU_KHIEN)
        ra = self.sql(CSDL_DIEU_KHIEN,
                      "SELECT coalesce(json_agg(c ORDER BY ma), '[]') FROM cua_hang c "
                      "WHERE trang_thai <> 'da_xoa';", mot_dong=True)
        return json.loads(ra.strip() or "[]")

    def _ghi_caddy(self) -> None:
        email = ""
        if (self.goc / ".env.nen").exists():
            m = re.search(r"^TLS_EMAIL=(.*)$",
                          (self.goc / ".env.nen").read_text(encoding="utf-8"), re.M)
            email = m.group(1).strip() if m else ""
        tat_ca = self.danh_sach()
        ds = [(c["ma"], c["ten_mien"]) for c in tat_ca if c["trang_thai"] == "chay"]
        tep = self.goc / "caddy" / "Caddyfile"
        tep.parent.mkdir(parents=True, exist_ok=True)
        noi_dung = sinh_caddy(ds, email)
        env_erp = self.goc / "erp" / ".env.erp"
        if env_erp.exists():
            m = re.search(r"^ERP_TEN_MIEN=(.+)$", env_erp.read_text(encoding="utf-8"), re.M)
            if m and m.group(1).strip():
                noi_dung += "\n" + sinh_caddy_erp(m.group(1).strip())
        nen = self.cau_hinh_nen()
        if nen.get("CONG_TEN_MIEN"):
            noi_dung += "\n" + sinh_caddy_cong(nen["CONG_TEN_MIEN"])
            # Sổ của cổng đi cùng Caddyfile: cả hai sinh từ danh sách cửa hàng,
            # và mọi lệnh đổi danh sách ấy đều đã gọi hàm này.
            self._cap_nhat_so_cong(tat_ca)
        tep.write_text(noi_dung, encoding="utf-8", newline="\n")
        # Caddy đọc lại cấu hình KHÔNG làm rơi kết nối đang mở.
        self.docker("exec", "cskh-caddy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile")

    # --- lệnh ---
    def _chuan_bi(self, ma: str, ten_mien: str, gcp_khoa: Path | None,
                  them_env: dict[str, str] | None = None, *, noi_cong: bool = False,
                  nhan_env: str = _NHAN_MAY_CU, goi_nen: str | None = None) -> Path:
        """
        CSDL + role + thư mục cấu hình của một cửa hàng MỚI. Chưa bật container.

        `goi_nen`: gói đặt vào .env TRƯỚC khi gộp `them_env` (None = giữ gói
        dùng thử của mẫu, đúng cho `tao`). Đặt trước chứ không sau để GOI_* mà
        cấu hình mang theo CÓ khai vẫn thắng — `nhap` chỉ lấp chỗ máy cũ để trống.

        `noi_cong` chỉ bật cho cửa hàng tạo mới. Cửa hàng NHẬP từ máy cũ mang
        theo Trang đã nối bằng ứng dụng riêng của nó; tự đổi sang ứng dụng
        dùng chung là mọi Trang ấy ngừng nhận tin. Muốn chuyển thì người vận
        hành chạy `cong noi <mã>` có chủ ý.
        """
        kiem_ma(ma)
        if any(c["ma"] == ma or c["ten_mien"] == ten_mien for c in self.danh_sach()):
            raise LoiCuaHang(f"Mã {ma} hoặc tên miền {ten_mien} đã có cửa hàng dùng.")
        gcp = doc_khoa_gcp(gcp_khoa) if gcp_khoa else None
        bi_mat = sinh_bi_mat()
        for csdl, lenh in sql_tao_csdl(ma, bi_mat["MAT_KHAU_DB"]):
            self.sql(csdl, lenh)
        if noi_cong:
            cong = env_cong_cho_cua_hang(ma, self.cau_hinh_nen(), secrets.token_urlsafe(32))
            them_env = {**(them_env or {}), **cong}

        noi = self.thu_muc / ma
        noi.mkdir(parents=True, exist_ok=False)
        for ten_tep, noi_dung in sinh_tep(ma, ten_mien, bi_mat, gcp=gcp).items():
            if ten_tep == ".env" and goi_nen:
                noi_dung = dat_goi_env(noi_dung, goi_nen)
            if ten_tep == ".env" and them_env:
                noi_dung = gop_env(noi_dung, them_env, nhan=nhan_env)
            (noi / ten_tep).write_text(noi_dung, encoding="utf-8", newline="\n")
        _chi_chu_doc(noi / ".env")
        if gcp_khoa:
            dich = noi / "gcp.json"
            dich.write_bytes(Path(gcp_khoa).read_bytes())
            _chi_chu_doc(dich)
            # Container chạy bằng uid 10001: tệp 0600 của root thì app không đọc
            # được khoá, Vertex báo lỗi xác thực, agent chuyển người MỌI tin.
            try:
                os.chown(dich, UID_APP, UID_APP)
            except (AttributeError, PermissionError, OSError):
                pass
        return noi

    def _dang_ky(self, ma: str, ten: str, ten_mien: str) -> None:
        """
        Ghi cửa hàng vào bảng điều khiển. Dòng `da_xoa` cũ cùng mã/tên miền
        được dọn trước: `xoa` giữ lại dòng ấy làm dấu vết, nên không dọn thì
        mã của một cửa hàng đã xoá không bao giờ dùng lại được (đo 24.10.2026).
        """
        self.sql(CSDL_DIEU_KHIEN,
                 f"DELETE FROM cua_hang WHERE trang_thai = 'da_xoa' AND "
                 f"(ma = {_q(ma)} OR ten_mien = {_q(ten_mien)}); "
                 f"INSERT INTO cua_hang (ma, ten, ten_mien) VALUES "
                 f"({_q(ma)}, {_q(ten)}, {_q(ten_mien)});")

    def tao(self, ma: str, ten: str, ten_mien: str, gcp_khoa: Path | None = None) -> Path:
        ten_mien = kiem_ten_mien(ten_mien)
        noi = self._chuan_bi(ma, ten_mien, gcp_khoa, noi_cong=True, nhan_env=_NHAN_CONG)

        self._dang_ky(ma, ten, ten_mien)
        self._ghi_han(ma, han_goi.hom_nay() + timedelta(days=han_goi.NGAY_DUNG_THU))
        # Sổ cổng TRƯỚC khi app chạy: app khai tuyến ngay lúc khởi động, cổng
        # chưa có dấu khoá của nó thì trả 401 và dòng "Cổng nền tảng" của cửa
        # hàng mới đỏ tới chu kỳ khai sau. `_ghi_caddy` ở cuối ghi lại sổ lần
        # nữa — vô hại, và giữ nguyên chỗ mọi lệnh khác vẫn dựa vào.
        self._cap_nhat_so_cong()
        self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", cwd=noi)
        self._cho_khoe(ma)

        mat_khau = secrets.token_urlsafe(16)
        kq = self.chay(["docker", "exec", "-i", f"cskh-{ma}-app", "python", "-m",
                        "scripts.setup.tao_tai_khoan", "quantri", "-", "--quan-tri"],
                       dau_vao=mat_khau + "\n")
        if kq.returncode != 0:
            raise LoiCuaHang(f"tạo quản trị viên hỏng: {(kq.stderr or '').strip()[:300]}")
        tep_mk = noi / "quan_tri_lan_dau.txt"
        tep_mk.write_text(f"Đăng nhập https://{ten_mien} — tài khoản: quantri\n"
                          f"Mật khẩu: {mat_khau}\nĐổi mật khẩu ngay lần đầu đăng nhập.\n",
                          encoding="utf-8")
        _chi_chu_doc(tep_mk)
        self._ghi_caddy()
        return tep_mk

    def nhap(self, ma: str, ten: str, ten_mien: str, goi: Path, mat_khau: str, *,
             gcp_khoa: Path | None = None, khong_erp: bool = False,
             dien_tap: bool = False) -> dict:
        """
        Dựng cửa hàng TỪ GÓI CHUYỂN NHÀ của máy cũ (scripts/deployment/chuyen_nha.py):
        CSDL, tệp dữ liệu, cấu hình, khoá kho bí mật, và ERPNext nếu có.

        Không tạo quản trị viên: tài khoản cũ đi theo CSDL. Cuối cùng so số
        tin nhắn với manifest — "khôi phục xong" mà thiếu dữ liệu là thứ
        chỉ lộ ra khi khách hỏi lại chuyện tuần trước.
        """
        import tempfile

        from scripts.deployment import chuyen_nha

        ten_mien = kiem_ten_mien(ten_mien)
        kiem_ma(ma)
        if any(c["ma"] == ma or c["ten_mien"] == ten_mien for c in self.danh_sach()):
            raise LoiCuaHang(f"Mã {ma} hoặc tên miền {ten_mien} đã có cửa hàng dùng.")
        if gcp_khoa:
            doc_khoa_gcp(gcp_khoa)          # khoá sai thì dừng NGAY, trước mọi bước chậm
        erp = ERP(self)
        with tempfile.TemporaryDirectory() as t:
            tam = Path(t)
            manifest = chuyen_nha.mo_goi(Path(goi), mat_khau, tam)
            cau_hinh = json.loads((tam / "cau_hinh.json").read_text(encoding="utf-8"))
            if khong_erp:
                cau_hinh["ERP_LOAI"] = "tep"
            them = cau_hinh_nhap(cau_hinh, co_gcp=bool(gcp_khoa),
                                 co_erp_vps=erp.env.exists(), dien_tap=dien_tap)
            # ERP TRƯỚC cửa hàng: hỏng ở đây thì chưa có gì của cửa hàng để dọn.
            if manifest.get("erp") and not khong_erp:
                erp.nhap(tam / "erp")
            noi = self._chuan_bi(ma, ten_mien, gcp_khoa, them_env=them, goi_nen=GOI_SAU_NHAP)
            try:
                return self._nhap_csdl_va_bat(ma, ten, ten_mien, noi, tam, manifest, dien_tap)
            except BaseException:
                # Nhập dở là tệ hơn không nhập: CSDL nửa vời, mã cửa hàng bị
                # chiếm, lần thử lại báo "đã có". Dọn sạch rồi mới ném tiếp.
                self._don_nhap_do(ma)
                raise

    def _don_nhap_do(self, ma: str) -> None:
        noi = self.thu_muc / ma
        if noi.exists():
            self.chay(["docker", "compose", "-p", f"cskh-{ma}", "down", "-v"], cwd=noi)
            for tep in noi.glob("*"):
                tep.unlink()
            noi.rmdir()
        for csdl, lenh in (("postgres", f"DROP DATABASE IF EXISTS ch_{ma} WITH (FORCE);"),
                           ("postgres", f"DROP ROLE IF EXISTS ch_{ma};"),
                           (CSDL_DIEU_KHIEN, f"DELETE FROM cua_hang WHERE ma = {_q(ma)};")):
            try:
                self.sql(csdl, lenh)
            except LoiCuaHang:
                pass
        # Sổ cổng được ghi TRƯỚC khi bật app (xem `_nhap_csdl_va_bat`), nên
        # dọn nhập dở phải gỡ cả dòng ở đó: để lại là cổng tiếp tục giữ tuyến
        # cho một cửa hàng không còn tồn tại.
        try:
            self._cap_nhat_so_cong()
        except LoiCuaHang:
            pass

    def _nhap_csdl_va_bat(self, ma: str, ten: str, ten_mien: str, noi: Path, tam: Path,
                          manifest: dict, dien_tap: bool) -> dict:
        kq = self.chay(["docker", "exec", "-i", PG, "pg_restore", "-U", PG_QUAN_TRI,
                        "-d", f"ch_{ma}", "--no-owner", f"--role=ch_{ma}", "--no-comments",
                        "--exit-on-error"],
                       dau_vao=(tam / "csdl.dump").read_bytes(), nhi_phan=True)
        if kq.returncode != 0:
            loi = (kq.stderr or b"").decode("utf-8", "replace").strip()[:500]
            raise LoiCuaHang(f"khôi phục CSDL hỏng: {loi}")
        so_tin = int(self.sql(f"ch_{ma}", "SELECT count(*) FROM messages;",
                              mot_dong=True).strip() or 0)
        if so_tin != manifest["so_tin"]:
            raise LoiCuaHang(f"CSDL khôi phục có {so_tin} tin, gói ghi {manifest['so_tin']} — "
                             "thiếu dữ liệu, KHÔNG bật cửa hàng.")

        self._dang_ky(ma, ten, ten_mien)
        # Sổ mặc định ghi 'dung_thu' — đúng cho `tao`, sai cho cửa hàng nhập.
        # Ghi ĐÚNG gói .env của nó đang mang: `liet_ke` đọc sổ, và sổ nói
        # dung_thu cho một cửa hàng không giới hạn là người vận hành tính sai.
        goi = doc_env_cua_hang(noi / ".env").get("GOI_CUOC") or GOI_SAU_NHAP
        self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET goi = {_q(goi)}, "
                                  f"cap_nhat_luc = now() WHERE ma = {_q(ma)};")
        # Tạo container + volume nhưng CHƯA chạy: tệp dữ liệu phải nằm sẵn
        # trong volume trước lần khởi động đầu, không thì app nạp danh mục
        # mẫu và ghi đè dấu "đã nạp" của tri thức.
        self.docker("compose", "-p", f"cskh-{ma}", "up", "--no-start", cwd=noi)
        m = re.search(r"^\s*image:\s*(\S+)", (noi / "compose.yml").read_text(encoding="utf-8"),
                      re.M)
        if m is None:
            raise LoiCuaHang("compose.yml của cửa hàng không có dòng image")
        kq = self.chay(["docker", "run", "--rm", "-i", "--user", str(UID_APP), "-v",
                        f"cskh-{ma}-du-lieu:/app/data", "--entrypoint", "tar", m.group(1),
                        "-xf", "-", "-C", "/app/data"],
                       dau_vao=(tam / "du_lieu.tar").read_bytes(), nhi_phan=True)
        if kq.returncode != 0:
            raise LoiCuaHang("chép tệp dữ liệu vào volume hỏng: "
                             + (kq.stderr or b"").decode("utf-8", "replace")[:300])
        # Gói từ một máy đã qua cổng mang theo khoá cổng: cùng lý do với `tao`,
        # cổng phải biết khoá ấy trước khi app khai tuyến lần đầu.
        self._cap_nhat_so_cong()
        self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", cwd=noi)
        self._cho_khoe(ma, giay=300)
        self._ghi_caddy()
        return {**manifest, "so_tin_da_nhap": so_tin, "dien_tap": dien_tap, "goi": goi}

    def _cho_khoe(self, ma: str, giay: int = 120) -> None:
        """Chờ container app báo healthy — migration chạy lần đầu mất vài giây."""
        het = time.monotonic() + giay
        while time.monotonic() < het:
            ra = self.docker("inspect", "-f", "{{.State.Health.Status}}", f"cskh-{ma}-app").strip()
            if ra == "healthy":
                return
            if ra == "unhealthy":
                break
            time.sleep(3)
        raise LoiCuaHang(f"cskh-{ma}-app không lên — xem: docker logs cskh-{ma}-app")

    def kiem(self) -> list[tuple[str, bool, str]]:
        ra = []
        for c in self.danh_sach():
            if c["trang_thai"] != "chay":
                continue
            try:
                trang = self.docker("inspect", "-f", "{{.State.Health.Status}}",
                                    f"cskh-{c['ma']}-app").strip()
            except LoiCuaHang as exc:
                trang = f"không có container ({exc})"
            ra.append((c["ma"], trang == "healthy", trang))
        return ra

    def doi_trang_thai(self, ma: str, lenh: str, *, vi_han: bool = False) -> None:
        kiem_ma(ma)
        noi = self.thu_muc / ma
        if lenh == "tam_dung":
            self.docker("compose", "-p", f"cskh-{ma}", "stop", cwd=noi)
            moi = "tam_dung"
        elif lenh == "chay":
            self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", cwd=noi)
            moi = "chay"
        else:
            self._dung_lai(ma, noi)
            return
        self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET trang_thai = {_q(moi)}, "
                                  f"dung_vi_han = {str(vi_han).lower()}, "
                                  f"cap_nhat_luc = now() WHERE ma = {_q(ma)};")
        self._ghi_caddy()

    def _dung_lai(self, ma: str, noi: Path) -> None:
        """
        `khoi_dong_lai`: DỰNG LẠI container của cửa hàng, không `restart`.

        `docker compose restart` khởi động lại đúng container CŨ: không đọc
        lại `env_file`, không đổi image. Mà lệnh này chính là thứ tài liệu
        bảo chạy "sau khi sửa .env" và "cập nhật phiên bản" — cửa hàng chạy
        tiếp mã cũ, cấu hình cũ, và `kiem` vẫn báo healthy. `--force-recreate`
        không nêu tên dịch vụ để sidecar cũng nhận image mới (sidecar không
        giữ gì trên đĩa: app nạp lại phiên Zalo từ kho bí mật).

        Chờ app khoẻ rồi mới về: image mới không lên được thì người vận hành
        phải biết NGAY ở lệnh này, không phải năm phút sau qua người canh.
        """
        trang_thai = next((c["trang_thai"] for c in self.danh_sach() if c["ma"] == ma), None)
        if trang_thai is None:
            raise LoiCuaHang(f"Không có cửa hàng {ma} — xem `cua_hang liet_ke`.")
        if trang_thai != "chay":
            # Dựng lại là BẬT container. Cửa hàng tạm dừng sẽ chạy lại và gửi
            # nốt tin tồn trong khi sổ vẫn ghi tạm dừng, Caddy không trỏ tới.
            raise LoiCuaHang(f"Cửa hàng {ma} đang tạm dừng — `cua_hang chay {ma}` sẽ dựng nó "
                             "với .env và image hiện có.")
        self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", "--force-recreate", cwd=noi)
        self._cho_khoe(ma, giay=300)        # 300 như `nhap`: migration trên CSDL có dữ liệu

    def doi_goi(self, ma: str, goi: str) -> bool:
        """
        Ghi gói vào .env và sổ. Trả True nếu ĐÃ dựng lại app để áp ngay.

        Cửa hàng không ở trạng thái `chay` thì chỉ ghi, KHÔNG `up`: dựng lại
        là BẬT container. Cửa hàng bị dừng vì hết ân hạn sẽ chạy ngầm trở lại
        và gửi nốt tin tồn trong khi sổ vẫn ghi tạm dừng, Caddy không trỏ tới,
        `quet_han` bỏ qua nó — cùng lý do `_dung_lai` và `cong_noi` từ chối.
        Khác hai lệnh ấy, ở đây KHÔNG từ chối: nâng gói cho khách vừa đóng tiền
        rồi mới `gia_han` là thứ tự tự nhiên, và `gia_han`/`chay` dựng container
        từ .env hiện có nên gói mới có hiệu lực đúng lúc cửa hàng chạy lại.
        """
        kiem_ma(ma)
        trang_thai = next((c["trang_thai"] for c in self.danh_sach() if c["ma"] == ma), None)
        if trang_thai is None:
            raise LoiCuaHang(f"Không có cửa hàng {ma} — xem `cua_hang liet_ke`.")
        tep = self.thu_muc / ma / ".env"
        tep.write_text(dat_goi_env(tep.read_text(encoding="utf-8"), goi),
                       encoding="utf-8", newline="\n")
        self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET goi = {_q(goi)}, "
                                  f"cap_nhat_luc = now() WHERE ma = {_q(ma)};")
        if trang_thai != "chay":
            return False
        # Hạn mức đọc từ .env lúc khởi động — phải dựng lại container để áp.
        self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", "--force-recreate", "app",
                    cwd=self.thu_muc / ma)
        return True

    # --- hạn dùng (scripts/deployment/han_goi.py) ---
    def _ghi_han(self, ma: str, het_han: date | None) -> None:
        """Ghi hạn vào .env (app đọc) và sổ (người vận hành đọc)."""
        tep = self.thu_muc / ma / ".env"
        tep.write_text(_dat_env(tep.read_text(encoding="utf-8"),
                                {"GOI_HET_HAN": het_han.isoformat() if het_han else ""}),
                       encoding="utf-8", newline="\n")
        gia_tri = _q(het_han.isoformat()) if het_han else "NULL"
        self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET het_han = {gia_tri}, nhac_han = NULL, "
                                  f"cap_nhat_luc = now() WHERE ma = {_q(ma)};")

    def gia_han(self, ma: str, *, thang: int | None = None, den: date | None = None,
                nay: date | None = None) -> date | None:
        """
        Cộng tháng, đặt tới một ngày, hoặc (không cho gì) bỏ hạn.

        Chỉ tự bật lại cửa hàng bị dừng VÌ HẾT HẠN. Người vận hành tự tay tạm
        dừng là vì lý do khác; đóng tiền không xoá lý do ấy.
        """
        kiem_ma(ma)
        c = next((c for c in self.danh_sach() if c["ma"] == ma), None)
        if c is None:
            raise LoiCuaHang(f"Không có cửa hàng {ma} — xem `cua_hang liet_ke`.")
        moi = den
        if thang is not None:
            cu = date.fromisoformat(c["het_han"]) if c.get("het_han") else None
            try:
                moi = han_goi.cong_thang(cu, thang, nay or han_goi.hom_nay())
            except ValueError as exc:
                raise LoiCuaHang(str(exc)) from exc
        self._ghi_han(ma, moi)
        if c["trang_thai"] == "chay":
            # Hạn đọc từ .env lúc khởi động — phải dựng lại container để áp.
            self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", "--force-recreate", "app",
                        cwd=self.thu_muc / ma)
        elif c.get("dung_vi_han"):
            self.doi_trang_thai(ma, "chay")
        return moi

    def quet_han(self, *, nay: date | None = None,
                 bao: Callable[[str], bool] = lambda _: True) -> list[str]:
        """
        Cron mỗi ngày: nhắc hạn, và tạm dừng cửa hàng quá ân hạn.

        Mốc chỉ được đánh dấu "đã nhắc" khi `bao` nói đã gửi được. Không gửi
        được thì mai nhắc lại — đánh dấu trước là lời nhắc duy nhất mất câm.
        """
        nay = nay or han_goi.hom_nay()
        ra = []
        for c in self.danh_sach():
            if c["trang_thai"] != "chay" or not c.get("het_han"):
                continue
            ma, han = c["ma"], date.fromisoformat(c["het_han"])
            viec = han_goi.viec_can_lam(han, c.get("nhac_han"), nay)
            if viec is None:
                continue
            ngay = han.strftime("%d/%m/%Y")
            if viec.loai == "tam_dung":
                try:
                    self.doi_trang_thai(ma, "tam_dung", vi_han=True)
                    loi_nhan = (f"{ma}: hết hạn {ngay}, đã qua {han_goi.NGAY_AN_HAN} ngày ân hạn — "
                                "đã tạm dừng, dữ liệu còn nguyên. Bật lại: cua_hang gia_han")
                except LoiCuaHang as exc:
                    # Một cửa hàng hỏng không được chặn những cửa hàng sau nó.
                    loi_nhan = f"{ma}: HỎNG khi tạm dừng vì hết hạn {ngay} — {exc}"
            elif viec.loai == "het_han":
                loi_nhan = (f"{ma}: ĐÃ HẾT HẠN {ngay}. AI ngừng nhận, nhân viên vẫn trả lời được; "
                            f"sẽ tạm dừng sau {han_goi.NGAY_AN_HAN} ngày ân hạn")
            else:
                loi_nhan = f"{ma}: còn {viec.con} ngày là hết hạn ({ngay})"
            ra.append(loi_nhan)
            if bao(loi_nhan) and viec.loai != "tam_dung":
                self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET nhac_han = {_q(viec.moc)} "
                                          f"WHERE ma = {_q(ma)};")
        return ra

    # --- cổng nền tảng (agent/cong_nen_tang/) ---
    def _ghi_so_cong(self, cac_cua_hang: list[dict]) -> None:
        """
        Sổ cửa hàng của cổng: mọi cửa hàng CHƯA XOÁ và đã có khoá cổng.

        Cửa hàng tạm dừng Ở LẠI sổ với `dang_chay: false`. Rời sổ là cổng coi
        Trang của nó vô chủ và cho cửa hàng khác nhận — chỉ cửa hàng đã xoá
        mới được như vậy.
        """
        ds = []
        for c in cac_cua_hang:
            khoa = doc_env_cua_hang(self.thu_muc / c["ma"] / ".env").get("CONG_NEN_TANG_KHOA", "")
            if khoa:
                ds.append((c["ma"], c["ten_mien"], khoa, c["trang_thai"] == "chay"))
        tep = self.goc / "cong" / "cua_hang.json"
        tep.parent.mkdir(parents=True, exist_ok=True)
        # Quyền TƯỜNG MINH, không để mặc umask: máy chủ đặt umask 027/077 thì
        # uid 10001 trong container cổng không đọc được sổ và MỌI webhook
        # nhận 503. Mở cho mọi người đọc là an toàn — sổ chỉ giữ băm của khoá.
        _cho_moi_nguoi_doc(tep.parent, 0o755)
        # Tạo SẴN thư mục tệp xác thực tên miền Zalo (cổng phục vụ nó ở gốc tên
        # miền). Để người vận hành tự mkdir dưới umask chặt là container cổng
        # không bước vào được: Zalo nhận 404 và không ai biết vì sao.
        xac_thuc = tep.parent / "xac_thuc"
        xac_thuc.mkdir(exist_ok=True)
        _cho_moi_nguoi_doc(xac_thuc, 0o755)
        # Ghi ra tệp tạm rồi đổi tên: cổng đọc lại sổ mỗi khi tệp đổi, đọc
        # trúng lúc đang ghi dở là thấy một sổ cụt. Đặt quyền TRƯỚC khi đổi
        # tên vì cùng lý do: không có lúc nào tệp mang tên thật mà chưa đọc được.
        tam = tep.with_suffix(".tam")
        tam.write_text(sinh_so_cong(ds), encoding="utf-8", newline="\n")
        _cho_moi_nguoi_doc(tam, 0o644)
        os.replace(tam, tep)

    def _cap_nhat_so_cong(self, cac_cua_hang: list[dict] | None = None) -> None:
        """Ghi lại sổ cổng nếu cổng đã bật; chưa bật thì không sinh tệp nào."""
        if self.cau_hinh_nen().get("CONG_TEN_MIEN"):
            self._ghi_so_cong(self.danh_sach() if cac_cua_hang is None else cac_cua_hang)

    def cong_bat(self, ten_mien: str) -> list[str]:
        """
        Bật cổng nền tảng. Chạy lại bao nhiêu lần cũng được: chỉ thêm dòng còn
        thiếu vào .env.nen, không đụng giá trị người vận hành đã điền.

        App ID / secret KHÔNG nhận qua tham số: dòng lệnh nằm lại trong lịch sử
        shell và danh sách tiến trình. Người vận hành mở .env.nen tự điền.
        """
        ten_mien = kiem_ten_mien(ten_mien)
        tep = self.goc / ".env.nen"
        if not tep.exists():
            raise LoiCuaHang("Chưa có trien_khai/.env.nen — chạy `cua_hang khoi_tao` trước.")
        nen = self.cau_hinh_nen()
        viec = []
        if nen.get("CONG_TEN_MIEN") not in (None, "", ten_mien):
            raise LoiCuaHang(
                f"Cổng đang dùng tên miền {nen['CONG_TEN_MIEN']}. Đổi tên miền là đổi địa chỉ "
                "đã khai với Meta/Zalo — sửa tay CONG_TEN_MIEN trong .env.nen nếu thật sự muốn.")
        them = []
        if "CONG_TEN_MIEN" not in nen:
            them += ["", "# --- Cổng nền tảng: MỘT ứng dụng Meta / Zalo OA cho mọi cửa hàng ---",
                     "# Xem docs/deployment/cong-nen-tang.md. Điền bốn dòng trống dưới đây rồi",
                     "# chạy lại `cua_hang cong bat`.",
                     f"CONG_TEN_MIEN={ten_mien}",
                     f"CONG_META_VERIFY_TOKEN={secrets.token_urlsafe(32)}"]
            viec.append("đã thêm cấu hình cổng vào trien_khai/.env.nen")
        them += [f"{k}=" for k in _UNG_DUNG_CHUNG if k not in nen]
        if them:
            # Tệp sửa tay có thể không kết thúc bằng xuống dòng: nối thẳng vào
            # là dính dòng mới vào GIÁ TRỊ của dòng cuối.
            dau = "" if tep.read_text(encoding="utf-8").endswith("\n") else "\n"
            with tep.open("a", encoding="utf-8", newline="\n") as f:
                f.write(dau + "\n".join(them) + "\n")
            _chi_chu_doc(tep)
        nen = self.cau_hinh_nen()
        self._ghi_caddy()
        self.docker("compose", "-f", str(self.goc / "docker-compose.nen.yml"),
                    "--env-file", str(tep), "--profile", "cong", "up", "-d", "cong")
        viec.append(f"cổng đang chạy ở https://{ten_mien}")
        thieu = [k for k in _UNG_DUNG_CHUNG if not nen.get(k)]
        if thieu:
            viec.append("CHƯA ĐIỀN trong trien_khai/.env.nen: " + ", ".join(thieu))
        return viec

    def cong_noi(self, ma: str) -> None:
        """Nối một cửa hàng ĐÃ CÓ vào cổng: ghi biến môi trường, dựng lại app."""
        kiem_ma(ma)
        nen = self.cau_hinh_nen()
        if not nen.get("CONG_TEN_MIEN"):
            raise LoiCuaHang("Cổng chưa bật — chạy `cua_hang cong bat --ten-mien ...` trước.")
        tep = self.thu_muc / ma / ".env"
        if not tep.exists():
            raise LoiCuaHang(f"Không thấy cấu hình của cửa hàng {ma}.")
        trang_thai = next((c["trang_thai"] for c in self.danh_sach() if c["ma"] == ma), "")
        if trang_thai != "chay":
            # Nối là dựng lại app. Với cửa hàng tạm dừng, đó là cho nó chạy lại
            # và gửi nốt tin tồn trong khi sổ vẫn ghi tạm dừng.
            raise LoiCuaHang(f"Cửa hàng {ma} đang tạm dừng — `cua_hang chay {ma}` rồi nối.")
        # Giữ khoá đang dùng: đổi khoá giữa chừng là cửa hàng khai tuyến bị từ
        # chối cho tới khi app dựng lại xong.
        khoa = doc_env_cua_hang(tep).get("CONG_NEN_TANG_KHOA") or secrets.token_urlsafe(32)
        tep.write_text(gop_env(tep.read_text(encoding="utf-8"),
                               env_cong_cho_cua_hang(ma, nen, khoa), nhan=_NHAN_CONG),
                       encoding="utf-8", newline="\n")
        _chi_chu_doc(tep)
        self._ghi_caddy()
        self.docker("compose", "-p", f"cskh-{ma}", "up", "-d", "--force-recreate", "app",
                    cwd=self.thu_muc / ma)

    def cong_trang_thai(self) -> dict:
        """Số liệu cổng tự đếm — đường này Caddy chặn từ ngoài nên hỏi từ trong container."""
        ra = self.docker("exec", CONG_CONTAINER, "curl", "-fsS", "http://127.0.0.1:8000/trang-thai")
        try:
            return json.loads(ra)
        except ValueError as exc:
            raise LoiCuaHang("cổng trả lời không đọc được") from exc

    # --- cấu hình của người vận hành (trien_khai/.env.nen) ---
    def cau_hinh_nen(self) -> dict[str, str]:
        tep = self.goc / ".env.nen"
        if not tep.exists():
            return {}
        return {k: v.strip() for k, v in
                re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", tep.read_text(encoding="utf-8"), re.M)}

    def mat_khau_sao_luu(self, *, sinh_neu_thieu: bool = True) -> str:
        """
        Mật khẩu mã hoá bản sao lưu (`SAO_LUU_MAT_KHAU` trong .env.nen).

        Thiếu thì SINH và ghi vào .env.nen chứ không lui về bản rõ: máy chủ
        cài trước 16.11.2026 không có dòng này, và "thiếu cấu hình thì ghi
        bản rõ" chính là lỗi đang sửa — `pg_dump` rõ chứa SĐT, địa chỉ, ảnh
        da của khách nằm trơ trên đĩa. In nhắc cất một bản mật khẩu NGOÀI
        máy: máy hỏng mà mật khẩu chỉ nằm trên máy thì bản ngoài máy là rác.
        """
        mk = self.cau_hinh_nen().get("SAO_LUU_MAT_KHAU", "")
        if mk or not sinh_neu_thieu:
            return mk
        from scripts.deployment import goi_ma_hoa

        mk = goi_ma_hoa.sinh_mat_khau()
        tep = self.goc / ".env.nen"
        tep.parent.mkdir(parents=True, exist_ok=True)
        cu = tep.read_text(encoding="utf-8") if tep.exists() else ""
        tep.write_text((cu.rstrip("\n") + "\n" if cu else "")
                       + "# Mã hoá bản sao lưu (AES-256-GCM). CẤT MỘT BẢN NGOÀI MÁY.\n"
                       + f"SAO_LUU_MAT_KHAU={mk}\n", encoding="utf-8", newline="\n")
        _chi_chu_doc(tep)
        print("ĐÃ SINH SAO_LUU_MAT_KHAU trong trien_khai/.env.nen — chép nó (cùng "
              "CREDENTIAL_MASTER_KEYS của từng cửa hàng) ra NGOÀI máy chủ ngay. "
              "Không có nó thì bản sao lưu không mở được.", file=sys.stderr)
        return mk

    def sao_luu(self, ma: str) -> Path:
        """
        Chỉ trả tệp bản CSDL — KHÔNG nói volume dữ liệu có sao lưu được không.
        Việc nào sắp PHÁ dữ liệu (như `xoa`) phải gọi `sao_luu_day_du` và đọc
        cờ `du_lieu`; dùng hàm này ở đó là đúng lỗi đã sửa 26.12.2026.
        """
        return self.sao_luu_day_du(ma)["tep"]

    def sao_luu_day_du(self, ma: str) -> dict:
        """
        `pg_dump` + volume `/app/data`, MÃ HOÁ ngay trong bộ nhớ (bản rõ không
        chạm đĩa), rồi chép ra ngoài máy nếu đã cấu hình.

        Ba dấu mốc, mỗi cái một nghĩa — gộp lại là lặp đúng lỗi tên
        `.sao_luu_ngoai` cũ: tên nói "ngoài" mà bản nằm CÙNG máy, và
        `san_sang` báo ĐỦ cho một cửa hàng chỉ có một bản rõ trên chính VPS.
          .sao_luu_may_chu       có bản (đã mã hoá) trên máy chủ
          .sao_luu_ra_ngoai_may  CHỈ ghi khi chép ra ngoài THẬT thành công
          .thu_phuc_hoi          phục hồi thử được (`thu_phuc_hoi`)
        """
        from scripts.deployment import goi_ma_hoa

        kiem_ma(ma)
        mk = self.mat_khau_sao_luu()
        dich = self.goc / "sao_luu" / ma
        dich.mkdir(parents=True, exist_ok=True)
        dau = f"ch_{ma}-{time.strftime('%Y%m%d-%H%M%S')}"
        kq = self.chay(["docker", "exec", PG, "pg_dump", "-U", PG_QUAN_TRI, "-Fc", f"ch_{ma}"],
                       nhi_phan=True)
        if kq.returncode != 0 or not kq.stdout:
            raise LoiCuaHang(f"pg_dump ch_{ma} hỏng hoặc rỗng — KHÔNG có bản sao lưu.")
        tep = dich / f"{dau}.dump{DUOI_MA_HOA}"
        _ghi_ma_hoa(tep, kq.stdout, mk, goi_ma_hoa)

        du_lieu_ok, du_lieu_ghi, tep_du_lieu = self._sao_luu_du_lieu(ma, dich, dau, mk)
        # Dấu mốc cho `san_sang`/sức khoẻ trong container — CHỈ ghi khi thành
        # công, nên lịch sao lưu ngừng thì dấu mốc cũ dần và mục Sao lưu tự đỏ.
        self._ghi_dau_moc(ma, DAU_MOC_SAO_LUU, {
            "luc": _bay_gio(), "tep": tep.name, "byte": len(kq.stdout), "ma_hoa": True,
            "du_lieu": du_lieu_ok, "du_lieu_ghi": du_lieu_ghi[:160]})
        ngoai_ok, ngoai_ghi = self.chep_ra_ngoai(
            ma, [tep] + ([tep_du_lieu] if tep_du_lieu else []))
        return {"tep": tep, "du_lieu": du_lieu_ok, "du_lieu_ghi": du_lieu_ghi,
                "ngoai": ngoai_ok, "ngoai_ghi": ngoai_ghi}

    def _sao_luu_du_lieu(self, ma: str, dich: Path, dau: str,
                         mk: str) -> tuple[bool, str, Path | None]:
        """
        Volume `/app/data`: ảnh khách gửi, tài liệu tri thức, danh mục, phiên
        Zalo. KHÔNG nằm trong CSDL — chỉ có `pg_dump` thì phục hồi xong agent
        trả lời bằng danh mục mẫu và mọi ảnh khách trả 404.

        Đọc qua `docker run` mount CHỈ ĐỌC chứ không `docker exec` vào app:
        cửa hàng đang tạm dừng (hay đang bị xoá) vẫn sao lưu được. Hỏng thì
        KHÔNG làm hỏng cả lượt — bản CSDL quan trọng hơn — nhưng ghi vào dấu
        mốc để `san_sang` nói ra, không im lặng.
        """
        from scripts.deployment import goi_ma_hoa

        compose = self.thu_muc / ma / "compose.yml"
        m = (re.search(r"^\s*image:\s*(\S+)", compose.read_text(encoding="utf-8"), re.M)
             if compose.exists() else None)
        if m is None:
            return False, "không đọc được image trong compose.yml của cửa hàng", None
        kq = self.chay(["docker", "run", "--rm", "-v", f"cskh-{ma}-du-lieu:/app/data:ro",
                        "--entrypoint", "tar", m.group(1), "-cf", "-", "-C", "/app/data", "."],
                       nhi_phan=True)
        if kq.returncode != 0 or not isinstance(kq.stdout, bytes) or not kq.stdout:
            loi = kq.stderr.decode("utf-8", "replace") if isinstance(kq.stderr, bytes) \
                else str(kq.stderr or "")
            return False, f"tar volume dữ liệu hỏng: {loi.strip()[:200]}", None
        tep = dich / f"{dau}-du-lieu.tar{DUOI_MA_HOA}"
        _ghi_ma_hoa(tep, kq.stdout, mk, goi_ma_hoa)
        return True, f"{len(kq.stdout) / 1_048_576:.1f} MB", tep

    def _cung_o_dia(self, a: Path, b: Path) -> bool:
        """Hai đường cùng một thiết bị? (thư mục "ngoài" mà cùng đĩa là không ngoài)."""
        try:
            return os.stat(a).st_dev == os.stat(b).st_dev
        except OSError:
            return False

    def chep_ra_ngoai(self, ma: str, cac_tep: list[Path]) -> tuple[bool | None, str]:
        """
        Chép bản ĐÃ MÃ HOÁ ra ngoài máy chủ. Hai cách, đặt trong .env.nen:

          SAO_LUU_THU_MUC_NGOAI  thư mục đã MOUNT từ nơi khác (Storage Box
                                 qua sshfs/NFS, ổ mạng). Cùng đĩa với máy chủ
                                 thì TỪ CHỐI — "ngoài" mà cùng đĩa là xanh giả.
          SAO_LUU_LENH_NGOAI     lệnh chép, ví dụ
                                 `rclone copyto {tep} b2:cskh/{ma}/{ten}`
                                 (rclone tự cài và cấu hình — script này không
                                 cài gì). Chạy KHÔNG qua shell; mã thoát ≠ 0
                                 là hỏng.

        Dấu mốc `.sao_luu_ra_ngoai_may` CHỈ ghi khi mọi tệp đã ra tới nơi.
        Hỏng thì trả (False, lý do) để `main` báo người vận hành; chưa cấu
        hình thì (None, …) — `san_sang` trong container tự nói là chưa có.
        """
        import shlex
        import shutil

        cfg = self.cau_hinh_nen()
        thu_muc = cfg.get("SAO_LUU_THU_MUC_NGOAI", "")
        lenh = cfg.get("SAO_LUU_LENH_NGOAI", "")
        if not thu_muc and not lenh:
            return None, "chưa cấu hình SAO_LUU_THU_MUC_NGOAI / SAO_LUU_LENH_NGOAI — chỉ có bản trên máy chủ"
        if any(not t.name.endswith(DUOI_MA_HOA) for t in cac_tep):
            return False, "KHÔNG chép bản chưa mã hoá ra ngoài máy"
        noi = []
        try:
            if thu_muc:
                goc_ngoai = Path(thu_muc)
                if not goc_ngoai.is_dir():
                    raise LoiCuaHang(f"thư mục ngoài {thu_muc} không tồn tại (chưa mount?)")
                if self._cung_o_dia(goc_ngoai, self.goc):
                    raise LoiCuaHang(f"{thu_muc} nằm CÙNG đĩa với máy chủ — không phải ngoài máy")
                d = goc_ngoai / ma
                d.mkdir(parents=True, exist_ok=True)
                for t in cac_tep:
                    tam = d / (t.name + ".dang-chep")
                    shutil.copyfile(t, tam)
                    if tam.stat().st_size != t.stat().st_size:
                        raise LoiCuaHang(f"chép {t.name} thiếu byte")
                    # Đổi tên sau khi chép xong: nơi đồng bộ không được thấy
                    # một tệp chép dở như thể nó là bản hoàn chỉnh.
                    tam.replace(d / t.name)
                noi.append("thư mục ngoài")
            if lenh:
                for t in cac_tep:
                    args = [a.replace("{tep}", str(t)).replace("{ten}", t.name)
                            .replace("{ma}", ma) for a in shlex.split(lenh)]
                    kq = self.chay(args)
                    if kq.returncode != 0:
                        raise LoiCuaHang(f"lệnh chép ngoài trả mã {kq.returncode}: "
                                         f"{str(kq.stderr or '').strip()[:200]}")
                noi.append(f"lệnh {shlex.split(lenh)[0]}")
        except (OSError, LoiCuaHang, ValueError) as exc:
            return False, f"KHÔNG chép ra ngoài được: {exc}"[:240]
        ghi = f"đã chép {len(cac_tep)} tệp ra ngoài ({', '.join(noi)})"
        self._ghi_dau_moc(ma, DAU_MOC_NGOAI_MAY, {
            "luc": _bay_gio(), "ok": True, "tep": [t.name for t in cac_tep], "ghi": ghi})
        return True, ghi

    def _ghi_dau_moc(self, ma: str, ten: str, noi_dung: dict) -> bool:
        """Ghi một tệp JSON nhỏ vào volume dữ liệu của cửa hàng (qua container app)."""
        kq = self.chay(["docker", "exec", "-i", f"cskh-{ma}-app", "sh", "-c",
                        f"cat > /app/data/{ten}"], dau_vao=json.dumps(noi_dung))
        return kq.returncode == 0

    def thu_phuc_hoi(self, ma: str) -> dict:
        """
        Phục hồi bản sao lưu MỚI NHẤT vào một CSDL tạm, đếm bảng, so với CSDL
        thật, rồi xoá CSDL tạm. Không đụng CSDL đang chạy.

        Bản sao lưu chưa từng phục hồi thử thì chưa phải bản sao lưu: tệp có
        thể rỗng một nửa, thiếu extension, hay hỏng định dạng — và chỉ biết
        vào đúng ngày cần nó.
        """
        kiem_ma(ma)
        kho = self.goc / "sao_luu" / ma
        # Cả bản rõ cũ (trước 16.11.2026) lẫn bản mã hoá; tên mang dấu thời
        # gian nên xếp theo tên là xếp theo thời gian.
        ds = sorted([*kho.glob(f"ch_{ma}-*.dump"), *kho.glob(f"ch_{ma}-*.dump{DUOI_MA_HOA}")],
                    key=lambda p: p.name)
        if not ds:
            raise LoiCuaHang(f"chưa có bản sao lưu nào của {ma} — chạy sao_luu {ma} trước.")
        tep = ds[-1]
        if tep.name.endswith(DUOI_MA_HOA):
            import io

            from scripts.deployment import goi_ma_hoa

            mk = self.mat_khau_sao_luu(sinh_neu_thieu=False)
            if not mk:
                raise LoiCuaHang("bản sao lưu đã mã hoá nhưng .env.nen thiếu SAO_LUU_MAT_KHAU")
            ra = io.BytesIO()
            try:
                with tep.open("rb") as f:
                    goi_ma_hoa.giai_ma(f, ra, mk)
            except goi_ma_hoa.LoiGoi as exc:
                raise LoiCuaHang(f"giải mã {tep.name} HỎNG: {exc}") from None
            du_lieu = ra.getvalue()
        else:
            du_lieu = tep.read_bytes()
        tam = f"thu_{ma}_{time.strftime('%Y%m%d%H%M%S')}"
        self.sql("postgres", f"CREATE DATABASE {tam};")
        try:
            self.sql(tam, 'CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS '
                          'unaccent; CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF '
                          'NOT EXISTS "uuid-ossp"; CREATE EXTENSION IF NOT EXISTS pgcrypto;')
            kq = self.chay(["docker", "exec", "-i", PG, "pg_restore", "-U", PG_QUAN_TRI,
                            "-d", tam, "--no-owner", "--exit-on-error"],
                           dau_vao=du_lieu, nhi_phan=True)
            if kq.returncode != 0:
                loi = (kq.stderr or b"").decode("utf-8", "replace").strip()[:400]
                raise LoiCuaHang(f"phục hồi {tep.name} HỎNG: {loi}")
            dem = ("SELECT count(*) FROM information_schema.tables "
                   "WHERE table_schema = 'public';")
            so_bang = int(self.sql(tam, dem, mot_dong=True).strip() or 0)
            so_that = int(self.sql(f"ch_{ma}", dem, mot_dong=True).strip() or 0)
            so_tin = int(self.sql(tam, "SELECT count(*) FROM messages;", mot_dong=True).strip() or 0)
            if so_bang == 0 or so_bang < so_that:
                raise LoiCuaHang(f"bản phục hồi có {so_bang} bảng, CSDL thật có {so_that} — thiếu.")
        finally:
            self.sql("postgres", f"DROP DATABASE IF EXISTS {tam} WITH (FORCE);")
        kq_moc = {"luc": _bay_gio(), "tep": tep.name, "so_bang": so_bang, "so_tin": so_tin}
        self._ghi_dau_moc(ma, DAU_MOC_THU_PHUC_HOI, kq_moc)
        return kq_moc

    def giai_ma_sao_luu(self, tep: Path, ra: Path, mat_khau: str | None = None) -> int:
        """
        Mở MỘT bản sao lưu đã mã hoá (`*.dump.cskh`, `*-du-lieu.tar.cskh`) ra
        tệp rõ để khôi phục THẬT. Trả số byte bản rõ.

        `thu_phuc_hoi` giải mã trong bộ nhớ rồi xoá — đúng cho việc thử, nhưng
        ngày cần khôi phục thật thì người vận hành cầm một tệp .cskh mà không
        lệnh nào mở được. Mật khẩu lấy từ ĐÚNG chỗ `thu_phuc_hoi` lấy
        (SAO_LUU_MAT_KHAU trong .env.nen) và KHÔNG sinh mới khi thiếu: mật
        khẩu mới không mở được bản nào mà nằm trong .env.nen y như mật khẩu thật.

        Không ghi đè: đích đã có có thể là thứ người vận hành đang giữ, hoặc
        chính tệp sao lưu. Giải mã qua tệp tạm và xoá nó khi hỏng — một bản rõ
        dở dang mang tên thật là thứ `pg_restore` nạp được một nửa.
        """
        from scripts.deployment import goi_ma_hoa

        tep, ra = Path(tep), Path(ra)
        if not tep.is_file():
            raise LoiCuaHang(f"không thấy tệp sao lưu {tep}")
        if ra.exists() or ra.is_symlink():
            raise LoiCuaHang(f"{ra} đã có — KHÔNG ghi đè. Chọn tên khác, hoặc tự xoá tệp cũ.")
        if not ra.parent.is_dir():
            raise LoiCuaHang(f"thư mục đích {ra.parent} không tồn tại")
        if mat_khau is None:
            nguon = "SAO_LUU_MAT_KHAU trong trien_khai/.env.nen"
            mat_khau = self.mat_khau_sao_luu(sinh_neu_thieu=False)
        else:
            nguon = "tệp --mat-khau-tep"
        if not mat_khau:
            raise LoiCuaHang(f"không có mật khẩu: {nguon} trống. Điền mật khẩu đã cất ngoài máy "
                             "vào SAO_LUU_MAT_KHAU, hoặc dùng --mat-khau-tep <tệp>.")
        tam = ra.with_name(ra.name + ".dang-ghi")
        try:
            # 0600 ngay lúc TẠO, không chmod sau: bản rõ là SĐT, địa chỉ, ảnh
            # da của khách — không được có lúc nào người khác trên máy đọc được.
            co = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
            with tep.open("rb") as vao, os.fdopen(os.open(tam, co, 0o600), "wb") as dich:
                so_byte = goi_ma_hoa.giai_ma(vao, dich, mat_khau)
        except goi_ma_hoa.LoiGoi as exc:
            tam.unlink(missing_ok=True)
            raise LoiCuaHang(f"giải mã {tep.name} HỎNG: {exc}. Mật khẩu lấy từ {nguon}.") from None
        except BaseException:
            tam.unlink(missing_ok=True)
            raise
        tam.replace(ra)
        return so_byte

    def sua_hong(self) -> list[tuple[str, str]]:
        """
        Người canh trên VPS (cron 5 phút): container app/sidecar nào không
        chạy hoặc `unhealthy` thì khởi động lại; MỌI lượt ghi nhịp đập vào
        volume để `san_sang` biết người canh còn sống.

        `restart: unless-stopped` chỉ lo container THOÁT. Container còn sống
        mà treo (healthcheck đỏ) thì Docker không tự khởi động lại — đúng
        kiểu chết mà vẫn "Up".
        """
        viec: list[tuple[str, str]] = []
        for c in self.danh_sach():
            if c["trang_thai"] != "chay":
                continue
            ma = c["ma"]
            song = True
            for vai in ("app", "sidecar"):
                ten = f"cskh-{ma}-{vai}"
                kq = self.chay(["docker", "inspect", "-f",
                                "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}",
                                ten])
                trang = (kq.stdout or "").strip() if kq.returncode == 0 else "không có"
                if trang.startswith("running") and "unhealthy" not in trang:
                    continue
                r = self.chay(["docker", "start" if not trang.startswith("running") else "restart",
                               ten])
                song = song and r.returncode == 0
                viec.append((ten, f"{trang or '?'} -> " + ("đã bật lại" if r.returncode == 0
                                                        else f"BẬT LẠI HỎNG: {(r.stderr or '')[:120]}")))
            self._ghi_dau_moc(ma, DAU_MOC_NGUOI_CANH, {"luc": _bay_gio()})
            self._ping_cua_hang(ma, song)
        return viec

    def _ping_cua_hang(self, ma: str, song: bool) -> None:
        """
        "Báo khi máy tắt" cho TỪNG cửa hàng trên VPS.

        Trước đây chỉ `scripts/maintenance/canh_gac_ngoai.py` (Windows) ping, và URL ping
        đi theo gói chuyển nhà sang VPS — nên sau khi lên VPS, hoặc không ai
        ping (VPS chết im lặng), hoặc máy Windows cũ vẫn ping hộ (xanh giả
        cho một VPS đã tắt). Giờ cron 5 phút trên chính VPS ping URL đặt
        trong .env của cửa hàng, và ghi dấu mốc `.ping_con_song` để
        `san_sang` kiểm cú ping THẬT, không chỉ kiểm "có URL".

        Không có URL thì không ghi dấu mốc: mục ấy sẽ tự nói "chưa ping".
        """
        url = doc_env_cua_hang(self.thu_muc / ma / ".env").get("CANH_GAC_PING_URL", "")
        if not url:
            return
        ok = self.ping(url, song)
        self._ghi_dau_moc(ma, DAU_MOC_PING, {"luc": _bay_gio(), "ok": ok, "song": song})
        if not ok:
            print(f"{ma}: ping Healthchecks HỎNG — kiểm mạng ra ngoài / URL", file=sys.stderr)

    def xoa(self, ma: str, xac_nhan: str) -> Path:
        kiem_ma(ma)
        if xac_nhan != ma:
            raise LoiCuaHang("Gõ lại đúng mã cửa hàng ở --xac-nhan để xoá.")
        kq = self.sao_luu_day_du(ma)    # pg_dump hỏng thì nổ ở đây, chưa xoá gì
        if not kq["du_lieu"]:
            # `sao_luu_day_du` cố ý KHÔNG ném khi tar volume hỏng: với lượt sao
            # lưu hằng đêm, có bản CSDL vẫn hơn không có gì. Ở đây thì khác —
            # dòng kế tiếp là `down -v`, và volume là nơi DUY NHẤT giữ ảnh
            # khách gửi, tri thức, danh mục, phiên Zalo. Chỉ nhìn `tep` (bản
            # CSDL) rồi xoá là mất hẳn nửa còn lại mà lệnh vẫn in "Đã xoá".
            raise LoiCuaHang(
                f"sao lưu volume dữ liệu của {ma} KHÔNG trọn ({kq['du_lieu_ghi']}) — CHƯA xoá "
                f"gì. Bản CSDL đã có ở {kq['tep']}, nhưng ảnh khách gửi, tri thức, danh mục và "
                "phiên Zalo chỉ nằm trong volume: xoá lúc này là mất hẳn. Sửa nguyên nhân "
                f"(image còn không? `cua_hang sao_luu {ma}` phải báo `dữ liệu: có`) rồi chạy lại.")
        ban = kq["tep"]
        noi = self.thu_muc / ma
        self.docker("compose", "-p", f"cskh-{ma}", "down", "-v", cwd=noi)
        self.sql("postgres", f"DROP DATABASE IF EXISTS ch_{ma} WITH (FORCE);")
        self.sql("postgres", f"DROP ROLE IF EXISTS ch_{ma};")
        self.sql(CSDL_DIEU_KHIEN, f"UPDATE cua_hang SET trang_thai = 'da_xoa', "
                                  f"cap_nhat_luc = now() WHERE ma = {_q(ma)};")
        for tep in noi.glob("*"):
            tep.unlink()
        noi.rmdir()
        self._ghi_caddy()
        return ban


def duong_sao_luu_bench(ra: str) -> list[str]:
    """
    Đường dẫn tệp trong bản in của `bench backup`. Bench in TƯƠNG ĐỐI với
    thư mục sites (`./localhost/private/backups/...`) — bản đầu chỉ bắt
    đường tuyệt đối nên không thấy tệp nào (đo 24.10.2026, ERPNext 15.120).
    """
    ra_duong = []
    for d in re.findall(r"((?:\./|/home/frappe/)\S+?\.(?:sql\.gz|tar|json))(?=\s|$)", ra):
        if d.startswith("./"):
            d = "/home/frappe/frappe-bench/sites/" + d[2:]
        if d not in ra_duong:
            ra_duong.append(d)
    return ra_duong


ERP_COMPOSE = "docker-compose.erpnext.yml"
ERP_SITE = "localhost"
ERP_BACKEND = "cskh-erp-backend"
ERP_URL_NOI_BO = "http://cskh-erp-frontend:8080"


class ERP:
    """
    ERPNext DÙNG CHUNG trên VPS (`trien_khai/docker-compose.erpnext.yml`).

    Một site tên `localhost` — đúng tên site trên máy cũ, để bản sao lưu
    khôi phục nguyên vẹn (tên site nằm trong đường dẫn tệp và cấu hình).
    """

    def __init__(self, mp: MatPhang):
        self.mp = mp
        self.thu_muc = mp.goc / "erp"
        self.env = self.thu_muc / ".env.erp"

    def _env(self) -> dict[str, str]:
        if not self.env.exists():
            raise LoiCuaHang("chưa có trien_khai/erp/.env.erp — chạy: cua_hang erp khoi_tao")
        return dict(re.findall(r"^([A-Z_]+)=(.*)$", self.env.read_text(encoding="utf-8"), re.M))

    def khoi_tao(self, ten_mien: str = "") -> list[str]:
        if self.env.exists():
            return ["đã có trien_khai/erp/.env.erp, không đổi gì"]
        if ten_mien:
            ten_mien = kiem_ten_mien(ten_mien)
        self.thu_muc.mkdir(parents=True, exist_ok=True)
        self.env.write_text(f"ERP_DB_MAT_KHAU={secrets.token_urlsafe(24)}\n"
                            f"ERP_ADMIN_MAT_KHAU={secrets.token_urlsafe(16)}\n"
                            f"ERP_TEN_MIEN={ten_mien}\n", encoding="utf-8", newline="\n")
        _chi_chu_doc(self.env)
        return ["đã sinh trien_khai/erp/.env.erp (mật khẩu CSDL + Administrator ERPNext)"]

    def chay(self) -> None:
        self.mp.docker("compose", "-f", str(self.mp.goc / ERP_COMPOSE), "--env-file",
                       str(self.env), "up", "-d")

    def _bench(self, *args: str, dau_vao: bytes | None = None) -> str:
        kq = self.mp.chay(["docker", "exec", "-i", ERP_BACKEND, "bench", *args],
                          dau_vao=dau_vao, nhi_phan=True)
        ra = (kq.stdout or b"").decode("utf-8", "replace")
        if kq.returncode != 0:
            loi = (kq.stderr or b"").decode("utf-8", "replace") + ra
            # bench có thể nhắc lại mật khẩu trong thông báo — che trước khi in.
            for gt in self._env().values():
                if len(gt) >= 12:
                    loi = loi.replace(gt, "***")
            raise LoiCuaHang(f"bench {' '.join(args[:2])} hỏng: {loi.strip()[-400:]}")
        return ra

    def co_site(self) -> bool:
        kq = self.mp.chay(["docker", "exec", ERP_BACKEND, "test", "-f",
                           f"sites/{ERP_SITE}/site_config.json"])
        return kq.returncode == 0

    def tao_site(self) -> None:
        e = self._env()
        if self.co_site():
            return
        self._bench("new-site", ERP_SITE, "--mariadb-root-password", e["ERP_DB_MAT_KHAU"],
                    "--admin-password", e["ERP_ADMIN_MAT_KHAU"], "--install-app", "erpnext",
                    "--mariadb-user-host-login-scope", "%")
        self._sau_site(e)

    def _sau_site(self, e: dict[str, str]) -> None:
        if e.get("ERP_TEN_MIEN"):
            self._bench("--site", ERP_SITE, "set-config", "host_name", f"https://{e['ERP_TEN_MIEN']}")
        self._bench("--site", ERP_SITE, "enable-scheduler")

    def nhap(self, thu_muc_sao_luu: Path) -> dict:
        """
        Khôi phục bản `bench backup --with-files` của máy cũ vào site mới.

        Ba thứ dễ quên, mỗi thứ là một kiểu hỏng im lặng:
          · khoá mã hoá (`encryption_key` trong site_config_backup.json):
            thiếu nó thì mật khẩu/API secret lưu trong ERPNext giải mã ra
            rác — khoá API của agent "đúng" mà ERPNext từ chối;
          · tệp đính kèm (public + private): thiếu thì ảnh sản phẩm, chứng
            từ đính kèm trả 404;
          · mật khẩu Administrator: bản sao lưu mang mật khẩu của máy cũ
            (có thể là `admin`) — đặt lại ngay.
        """
        e = self._env()
        tep = {p.name: p for p in thu_muc_sao_luu.glob("*")}
        db = next((p for n, p in tep.items() if n.endswith("-database.sql.gz")), None)
        if db is None:
            raise LoiCuaHang(f"{thu_muc_sao_luu} không có *-database.sql.gz")
        cfg = next((p for n, p in tep.items() if n.endswith("site_config_backup.json")), None)
        khoa = json.loads(cfg.read_text(encoding="utf-8")).get("encryption_key") if cfg else None
        if not khoa:
            raise LoiCuaHang("bản sao lưu ERP thiếu site_config_backup.json/encryption_key — "
                             "khôi phục không có khoá thì mọi API secret trong ERPNext thành rác")
        if not self.co_site():
            self.tao_site()
        # NGOÀI thư mục site: `restore` dọn private/backups của site giữa chừng,
        # tệp đặt ở đó biến mất trước bước giải nén tệp đính kèm ("Invalid
        # path" — đo 24.10.2026).
        dich = "/home/frappe/frappe-bench/nhap_erp"
        self.mp.chay(["docker", "exec", ERP_BACKEND, "mkdir", "-p", dich])
        for p in tep.values():
            self.mp.chay(["docker", "exec", "-i", ERP_BACKEND, "sh", "-c", f"cat > {dich}/{p.name}"],
                         dau_vao=p.read_bytes(), nhi_phan=True)
        # KHÔNG truyền --encryption-key cho `restore`: tham số ấy là khoá của
        # bản sao lưu ĐÃ MÃ HOÁ, không phải khoá của site. Truyền vào là
        # frappe đem tệp tar thường đi "giải mã" rồi báo "Invalid path"
        # (đo 24.10.2026). Khoá site đặt ngay sau bằng set-config.
        args = ["--site", ERP_SITE, "restore", "--force", f"{dich}/{db.name}",
                "--mariadb-root-password", e["ERP_DB_MAT_KHAU"]]
        for duoi, co in (("-files.tar", "--with-public-files"),
                         ("-private-files.tar", "--with-private-files")):
            p = next((p for n, p in tep.items() if n.endswith(duoi)), None)
            if p is not None:
                args += [co, f"{dich}/{p.name}"]
        self._bench(*args)
        self._bench("--site", ERP_SITE, "set-config", "encryption_key", khoa)
        self._bench("--site", ERP_SITE, "migrate")
        self._bench("--site", ERP_SITE, "set-admin-password", e["ERP_ADMIN_MAT_KHAU"])
        self._sau_site(e)
        self.mp.chay(["docker", "exec", ERP_BACKEND, "rm", "-rf", dich])
        return {"tep": sorted(tep)}

    def ping(self) -> bool:
        kq = self.mp.chay(["docker", "exec", ERP_BACKEND, "curl", "-s", "-m", "8",
                           "http://frontend:8080/api/method/ping"])
        return kq.returncode == 0 and "pong" in (kq.stdout or "")

    def sao_luu(self) -> Path:
        ra = self._bench("--site", ERP_SITE, "backup", "--with-files")
        duong = duong_sao_luu_bench(ra)
        if not any(d.endswith("-database.sql.gz") for d in duong):
            raise LoiCuaHang("bench backup không báo tệp CSDL nào — KHÔNG có bản sao lưu ERP")
        dich = self.thu_muc / "sao_luu" / time.strftime("%Y%m%d-%H%M%S")
        dich.mkdir(parents=True)
        for d in duong:
            kq = self.mp.chay(["docker", "exec", ERP_BACKEND, "cat", d], nhi_phan=True)
            (dich / Path(d).name).write_bytes(kq.stdout or b"")
        return dich


def _chi_chu_doc(tep: Path) -> None:
    try:
        os.chmod(tep, 0o600)
    except OSError:
        pass                    # Windows: quyền theo ACL, không theo chmod


def _cho_moi_nguoi_doc(duong: Path, quyen: int) -> None:
    """
    Đặt quyền đọc cho thứ một container chạy bằng uid KHÁC phải đọc được.

    Không nuốt lỗi như `_chi_chu_doc`: ở đó hỏng là tệp rộng quyền hơn ý
    muốn, ở đây hỏng là cổng mù sổ và mọi webhook 503 — phải có người biết.
    """
    try:
        os.chmod(duong, quyen)
    except OSError as exc:
        print(f"CẢNH BÁO: không đặt được quyền {quyen:o} cho {duong} ({type(exc).__name__}) — "
              f"container cổng (uid {UID_APP}) có thể không đọc được sổ cửa hàng. Kiểm bằng "
              "`cua_hang cong trang_thai`.", file=sys.stderr)


def bao_nguoi_van_hanh(noi_dung: str, goc: Path = TRIEN_KHAI) -> bool:
    """
    Gửi một dòng tới webhook của NGƯỜI VẬN HÀNH (`CANH_GAC_WEBHOOK` trong
    .env.nen — khác webhook của từng cửa hàng). Không có thì chỉ in: cron
    gửi đầu ra qua thư nếu máy có cấu hình mail, còn không thì nằm trong
    /var/log/cskh-canh.log do trien_khai/cai_vps.sh đặt.
    """
    tep = goc / ".env.nen"
    m = re.search(r"^CANH_GAC_WEBHOOK=(.+)$", tep.read_text(encoding="utf-8"), re.M) \
        if tep.exists() else None
    if not m or not m.group(1).strip():
        return False
    import urllib.request

    try:
        req = urllib.request.Request(
            m.group(1).strip(), data=json.dumps({"text": noi_dung}).encode("utf-8"),
            headers={"content-type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10):
            return True
    except OSError as exc:
        print(f"Không gửi được báo động: {type(exc).__name__}", file=sys.stderr)
        return False


def khoi_tao(goc: Path = TRIEN_KHAI, email: str = "") -> list[str]:
    """Sinh .env.nen (mật khẩu superuser Postgres) và Caddyfile rỗng nếu chưa có."""
    viec = []
    env = goc / ".env.nen"
    if not env.exists():
        env.write_text(f"POSTGRES_MAT_KHAU={secrets.token_urlsafe(32)}\nTLS_EMAIL={email}\n"
                       "# Webhook nhận báo động của người vận hành (n8n/Telegram/Slack...).\n"
                       "CANH_GAC_WEBHOOK=\n"
                       "# Mã hoá bản sao lưu (AES-256-GCM). CẤT MỘT BẢN NGOÀI MÁY.\n"
                       f"SAO_LUU_MAT_KHAU={secrets.token_urlsafe(24)}\n"
                       "# Chép bản sao lưu ra NGOÀI máy chủ — một trong hai (docs/deployment/len-vps.md):\n"
                       "#   thư mục đã mount từ nơi khác (Storage Box qua sshfs, NFS...)\n"
                       "SAO_LUU_THU_MUC_NGOAI=\n"
                       "#   hoặc lệnh chép, chạy không qua shell, ví dụ:\n"
                       "#   rclone copyto {tep} b2:cskh-sao-luu/{ma}/{ten}\n"
                       "SAO_LUU_LENH_NGOAI=\n",
                       encoding="utf-8", newline="\n")
        _chi_chu_doc(env)
        viec.append(f"đã sinh {env.relative_to(goc.parent)}")
    caddy = goc / "caddy" / "Caddyfile"
    if not caddy.exists():
        caddy.parent.mkdir(parents=True, exist_ok=True)
        caddy.write_text(sinh_caddy([], email), encoding="utf-8", newline="\n")
        viec.append(f"đã sinh {caddy.relative_to(goc.parent)}")
    return viec


def _in_loi_nhac(ma: str, ten_mien: str, mp: MatPhang, *, sau_nhap: bool = False) -> None:
    """Sau `tao`/`nhap`: nhắc DNS + webhook theo đúng đường cửa hàng đi, và cảnh báo nếu lệch."""
    env = doc_env_cua_hang(mp.thu_muc / ma / ".env")
    for dong in nhac_webhook(ten_mien, env, sau_nhap=sau_nhap):
        print(dong)
    for dong in canh_bao_noi_cong(ma, env, mp.cau_hinh_nen()):
        print(dong, file=sys.stderr)


def _lenh_cong(mp: MatPhang, ts: argparse.Namespace) -> int:
    if ts.viec == "bat":
        ten_mien = ts.ten_mien or mp.cau_hinh_nen().get("CONG_TEN_MIEN", "")
        if not ten_mien:
            raise LoiCuaHang("thiếu --ten-mien <tên miền của cổng>")
        for v in mp.cong_bat(ten_mien):
            print(v)
        tai_lieu = "docs/deployment/cong-nen-tang.md"
        khai = "–".join(str(b) for b in BUOC_CONG_KHAI_DIA_CHI)
        if all(ung_dung_chung_thieu(mp.cau_hinh_nen()).values()):
            # Chưa ứng dụng nào đủ cặp: khai địa chỉ lúc này là khai cho một
            # cổng chưa xác minh được webhook nào.
            print(f"Tiếp: điền ứng dụng vào trien_khai/.env.nen rồi chạy lại lệnh này "
                  f"({tai_lieu}, bước {BUOC_CONG_DIEN_UNG_DUNG}); xong mới khai địa chỉ của "
                  f"cổng trong ứng dụng Meta / Zalo (bước {khai}).")
        else:
            print(f"Tiếp: khai địa chỉ của cổng trong ứng dụng Meta / Zalo ({tai_lieu}, "
                  f"bước {khai}).")
        return 0
    if ts.viec == "noi":
        if not ts.ma:
            raise LoiCuaHang("thiếu mã cửa hàng: cua_hang cong noi <mã>")
        mp.cong_noi(ts.ma)
        env = doc_env_cua_hang(mp.thu_muc / ts.ma / ".env")
        chung = ung_dung_cua_hang_dung_chung(env)
        if chung:
            print(f"{ts.ma}: đã nối vào cổng và dựng lại app — dùng chung ứng dụng "
                  f"{' + '.join(chung)}. Trang đã nối bằng ứng dụng RIÊNG trước đây phải đăng "
                  "nhập lại để chuyển sang ứng dụng dùng chung.")
            rieng = [ten for ten, _, _ in _CAP_UNG_DUNG if ten not in chung]
            if rieng:
                print(f"{' + '.join(rieng)}: không dùng chung — kênh ấy cửa hàng vẫn đi đường "
                      "ứng dụng RIÊNG.")
        else:
            print(f"{ts.ma}: đã ghi khoá cổng và dựng lại app, nhưng CHƯA dùng chung ứng dụng nào.")
        canh_bao = canh_bao_noi_cong(ts.ma, env, mp.cau_hinh_nen())
        for dong in canh_bao:
            print(dong, file=sys.stderr)
        # Mã ≠ 0: lệnh tồn tại để chuyển cửa hàng sang ứng dụng dùng chung;
        # chưa chuyển được mà thoát 0 là kịch bản gọi nó tin rằng đã chuyển.
        return 1 if canh_bao else 0
    dong, hong = danh_gia_cong(mp.cong_trang_thai(), mp.cau_hinh_nen())
    for d in dong:
        print(d)
    for h in hong:
        print(f"HỎNG: {h}", file=sys.stderr)
    return 1 if hong else 0


def _doc_tep_mat_khau(duong: str) -> str:
    """
    Tệp mật khẩu thiếu hay sai mã hoá phải ra MỘT dòng LỖI nêu tên tệp. Hai
    lệnh đọc nó (`nhap`, `giai_ma`) đều chạy lúc đang gián đoạn — traceback ở
    đó là thứ người vận hành phải tự dịch. Chỉ nêu đường dẫn, không nêu nội dung.
    """
    try:
        return Path(duong).read_text(encoding="utf-8").strip()
    except (OSError, ValueError) as exc:
        raise LoiCuaHang(f"không đọc được tệp mật khẩu {duong} ({type(exc).__name__})") from None


def _lenh_giai_ma(mp: MatPhang, ts: argparse.Namespace) -> int:
    mat_khau = _doc_tep_mat_khau(ts.mat_khau_tep) if ts.mat_khau_tep else None
    so_byte = mp.giai_ma_sao_luu(Path(ts.tep), Path(ts.ra), mat_khau)
    print(f"Đã giải mã {Path(ts.tep).name} -> {ts.ra} ({so_byte} byte).")
    print("BẢN RÕ: tệp này là dữ liệu khách KHÔNG mã hoá — xoá ngay sau khi khôi phục xong, "
          "không chép ra ngoài máy.")
    return 0


def _bo_doc_lenh() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m scripts.deployment.cua_hang")
    sub = ap.add_subparsers(dest="lenh", required=True)
    k = sub.add_parser("khoi_tao")
    k.add_argument("--email-tls", default="")
    t = sub.add_parser("tao")
    t.add_argument("ma")
    t.add_argument("--ten", required=True)
    t.add_argument("--ten-mien", required=True)
    t.add_argument("--gcp-khoa", help="tệp khoá service account Google Cloud (Vertex AI)")
    n = sub.add_parser("nhap", help="dựng cửa hàng từ gói chuyển nhà của máy cũ")
    n.add_argument("ma")
    n.add_argument("--ten", required=True)
    n.add_argument("--ten-mien", required=True)
    n.add_argument("--goi", required=True)
    n.add_argument("--mat-khau-tep", required=True)
    n.add_argument("--gcp-khoa")
    n.add_argument("--khong-erp", action="store_true")
    n.add_argument("--dien-tap", action="store_true",
                   help="không vòng nền, không gửi tin, không giữ phiên Zalo — để thử khi máy cũ còn chạy")
    e = sub.add_parser("erp", help="ERPNext dùng chung trên VPS")
    e.add_argument("viec", choices=["khoi_tao", "chay", "tao_site", "nhap", "sao_luu", "ping"])
    e.add_argument("--ten-mien", default="")
    e.add_argument("--tu", help="thư mục bản sao lưu bench (cho `erp nhap`)")
    cg = sub.add_parser("cong", help="cổng nền tảng: một ứng dụng Meta / Zalo OA cho mọi cửa hàng")
    cg.add_argument("viec", choices=["bat", "noi", "trang_thai"])
    cg.add_argument("ma", nargs="?", help="mã cửa hàng (cho `cong noi`)")
    cg.add_argument("--ten-mien", default="", help="tên miền của cổng (cho `cong bat`)")
    sub.add_parser("liet_ke")
    kk = sub.add_parser("kiem")
    kk.add_argument("--sua", action="store_true",
                    help="bật lại container chết/treo và ghi nhịp đập người canh (cron)")
    tp = sub.add_parser("thu_phuc_hoi")
    tp.add_argument("ma", nargs="?")
    tp.add_argument("--tat-ca", action="store_true")
    gm = sub.add_parser("giai_ma", help="mở một bản sao lưu đã mã hoá (*.cskh) để khôi phục THẬT")
    gm.add_argument("tep", help="tệp trong trien_khai/sao_luu/<mã>/ — *.dump.cskh hoặc "
                                "*-du-lieu.tar.cskh")
    gm.add_argument("--ra", required=True, help="tệp bản rõ sẽ ghi; đã có thì từ chối")
    # Mật khẩu KHÔNG nhận thẳng trên dòng lệnh: đối số nằm lại trong lịch sử
    # shell và danh sách tiến trình.
    gm.add_argument("--mat-khau-tep",
                    help="tệp chứa mật khẩu sao lưu — khi SAO_LUU_MAT_KHAU của máy này không "
                         "phải mật khẩu đã mã hoá bản ấy (khôi phục trên máy khác)")
    for ten in ("tam_dung", "chay", "khoi_dong_lai"):
        sub.add_parser(ten).add_argument("ma")
    g = sub.add_parser("goi")
    g.add_argument("ma")
    g.add_argument("ten_goi", choices=sorted(GOI))
    gh = sub.add_parser("gia_han", help="gia hạn gói; cửa hàng bị dừng vì hết hạn tự chạy lại")
    gh.add_argument("ma")
    cach = gh.add_mutually_exclusive_group(required=True)
    cach.add_argument("--thang", type=int, help="cộng số tháng vào hạn hiện tại")
    cach.add_argument("--den", type=date.fromisoformat, help="đặt hạn tới ngày YYYY-MM-DD")
    cach.add_argument("--khong-han", action="store_true", help="bỏ hạn dùng")
    sub.add_parser("quet_han", help="nhắc hạn và tạm dừng cửa hàng quá ân hạn (cron mỗi ngày)")
    s = sub.add_parser("sao_luu")
    s.add_argument("ma", nargs="?")
    s.add_argument("--tat-ca", action="store_true")
    x = sub.add_parser("xoa")
    x.add_argument("ma")
    x.add_argument("--xac-nhan", required=True)
    return ap


def _lenh_erp(mp: MatPhang, ts: argparse.Namespace) -> int:
    erp = ERP(mp)
    if ts.viec == "khoi_tao":
        for v in erp.khoi_tao(ts.ten_mien):
            print(v)
    elif ts.viec == "chay":
        erp.chay()
        print("ERPNext đang khởi động (lần đầu mất 1–2 phút).")
    elif ts.viec == "tao_site":
        erp.tao_site()
        print("Đã tạo site ERPNext mới. Mật khẩu Administrator: trien_khai/erp/.env.erp")
    elif ts.viec == "nhap":
        if not ts.tu:
            raise LoiCuaHang("thiếu --tu <thư mục bản sao lưu>")
        print(f"Đã khôi phục ERPNext: {erp.nhap(Path(ts.tu))['tep']}")
    elif ts.viec == "sao_luu":
        print(f"Sao lưu ERPNext: {erp.sao_luu()}")
    else:
        ok = erp.ping()
        print("ERPNext trả lời" if ok else "ERPNext KHÔNG trả lời")
        return 0 if ok else 1
    if ts.viec in ("khoi_tao", "nhap", "tao_site"):
        mp._ghi_caddy()
    return 0


def main(argv: list[str] | None = None) -> int:
    ts = _bo_doc_lenh().parse_args(argv)

    mp = MatPhang(chay=_chay_nhi_phan)
    try:
        if ts.lenh == "khoi_tao":
            for v in khoi_tao(email=ts.email_tls) or ["đã có sẵn, không đổi gì"]:
                print(v)
            print("Tiếp: docker compose -f trien_khai/docker-compose.nen.yml "
                  "--env-file trien_khai/.env.nen up -d")
        elif ts.lenh == "nhap":
            mk = _doc_tep_mat_khau(ts.mat_khau_tep)
            kq = mp.nhap(ts.ma, ts.ten, ts.ten_mien, Path(ts.goi), mk,
                         gcp_khoa=Path(ts.gcp_khoa) if ts.gcp_khoa else None,
                         khong_erp=ts.khong_erp, dien_tap=ts.dien_tap)
            print(f"Đã nhập cửa hàng {ts.ma}: {kq['so_hoi_thoai']} hội thoại, "
                  f"{kq['so_tin_da_nhap']}/{kq['so_tin']} tin, {kq['so_khach']} khách, "
                  f"ERP: {'có' if kq.get('erp') and not ts.khong_erp else 'không'}"
                  + (" — CHẾ ĐỘ DIỄN TẬP (không vòng nền)" if kq["dien_tap"] else ""))
            # Nói ra gói: cửa hàng nhập KHÔNG nhận gói dùng thử như `tao`, và
            # người vận hành phải biết mình còn một việc nếu muốn tính tiền.
            print(f"Gói: {kq['goi']} — cửa hàng nhập giữ gói của máy cũ; máy cũ không khai thì "
                  f"{GOI_SAU_NHAP}, KHÔNG phải dùng thử. Đổi gói: `cua_hang goi {ts.ma} <gói>`.")
            _in_loi_nhac(ts.ma, ts.ten_mien, mp, sau_nhap=True)
        elif ts.lenh == "erp":
            return _lenh_erp(mp, ts)
        elif ts.lenh == "tao":
            tep = mp.tao(ts.ma, ts.ten, ts.ten_mien,
                         gcp_khoa=Path(ts.gcp_khoa) if ts.gcp_khoa else None)
            print(f"Đã dựng cửa hàng {ts.ma}. Thông tin đăng nhập đầu tiên: {tep} "
                  "(không in ra đây).")
            _in_loi_nhac(ts.ma, ts.ten_mien, mp)
        elif ts.lenh == "cong":
            return _lenh_cong(mp, ts)
        elif ts.lenh == "giai_ma":
            return _lenh_giai_ma(mp, ts)
        elif ts.lenh == "liet_ke":
            for c in mp.danh_sach():
                print(f"{c['ma']:20} {c['trang_thai']:9} {c['goi']:14} "
                      f"{c.get('het_han') or 'không hạn':10} {c['ten_mien']}  — {c['ten']}")
        elif ts.lenh == "kiem":
            if ts.sua:
                viec = mp.sua_hong()
                for ten, mo_ta in viec:
                    print(f"SỬA {ten}: {mo_ta}")
                if viec:
                    bao_nguoi_van_hanh("Người canh VPS đã phải bật lại: "
                                       + "; ".join(f"{t} ({m})" for t, m in viec))
            hong = 0
            for ma, ok, trang in mp.kiem():
                print(f"{'ỔN ' if ok else 'HỎNG'} {ma:20} {trang}")
                hong += not ok
            return 1 if hong else 0
        elif ts.lenh == "thu_phuc_hoi":
            ds = [c["ma"] for c in mp.danh_sach()] if ts.tat_ca else [ts.ma]
            if not ds or ds == [None]:
                raise LoiCuaHang("Chỉ rõ mã cửa hàng hoặc --tat-ca.")
            hong = []
            for ma in ds:
                try:
                    kq = mp.thu_phuc_hoi(ma)
                    print(f"{ma}: phục hồi {kq['tep']} được {kq['so_bang']} bảng, "
                          f"{kq['so_tin']} tin nhắn — CSDL tạm đã xoá.")
                except LoiCuaHang as exc:
                    print(f"{ma}: HỎNG — {exc}", file=sys.stderr)
                    hong.append(ma)
            if hong:
                bao_nguoi_van_hanh(f"Thử phục hồi sao lưu HỎNG: {', '.join(hong)}")
                return 1
        elif ts.lenh in ("tam_dung", "chay", "khoi_dong_lai"):
            mp.doi_trang_thai(ts.ma, ts.lenh)
            if ts.lenh == "khoi_dong_lai":
                print(f"khoi_dong_lai: {ts.ma} — đã dựng lại container app + sidecar "
                      "(áp .env và image hiện có), app khoẻ")
            else:
                print(f"{ts.lenh}: {ts.ma} xong")
        elif ts.lenh == "goi":
            da_dung_lai = mp.doi_goi(ts.ma, ts.ten_goi)
            k, nv, ai = GOI[ts.ten_goi]
            print(f"{ts.ma}: gói {ts.ten_goi} — {k or '∞'} kênh, {nv or '∞'} nhân viên, "
                  f"{ai or '∞'} hội thoại AI/tháng. "
                  + ("Đã dựng lại app." if da_dung_lai else
                     "Cửa hàng đang tạm dừng nên KHÔNG bật lại container: gói đã ghi vào .env "
                     "và sổ, có hiệu lực khi cửa hàng được bật lại — "
                     f"`cua_hang gia_han {ts.ma} …` nếu dừng vì hết hạn, hoặc "
                     f"`cua_hang chay {ts.ma}`."))
        elif ts.lenh == "gia_han":
            moi = mp.gia_han(ts.ma, thang=ts.thang, den=ts.den)
            print(f"{ts.ma}: " + (f"dùng tới hết {moi:%d/%m/%Y}" if moi else "không có hạn dùng"))
        elif ts.lenh == "quet_han":
            chua_bao = []

            def _bao(noi_dung: str) -> bool:
                if not bao_nguoi_van_hanh(noi_dung):
                    chua_bao.append(noi_dung)
                    return False
                return True

            viec = mp.quet_han(bao=_bao)
            for v in viec:
                print(v)
            if chua_bao:
                print("CHƯA BÁO ĐƯỢC cho người vận hành — điền CANH_GAC_WEBHOOK trong "
                      "trien_khai/.env.nen", file=sys.stderr)
            return 1 if chua_bao or any("HỎNG" in v for v in viec) else 0
        elif ts.lenh == "sao_luu":
            ds = [c["ma"] for c in mp.danh_sach()] if ts.tat_ca else [ts.ma]
            if not ds or ds == [None]:
                raise LoiCuaHang("Chỉ rõ mã cửa hàng hoặc --tat-ca.")
            van_de = []
            for ma in ds:
                # Bọc TỪNG cửa hàng: cron chạy `--tat-ca`, và một cửa hàng hỏng
                # (pg_dump rỗng, đĩa đầy lúc ghi) mà ném ra ngoài vòng lặp thì
                # mọi cửa hàng xếp sau nó không có bản đêm ấy — và nhánh báo ở
                # dưới không bao giờ chạy. OSError cũng bắt: đĩa đầy là kiểu
                # hỏng thật nhất của một lượt sao lưu.
                try:
                    kq = mp.sao_luu_day_du(ma)
                except (LoiCuaHang, OSError) as exc:
                    print(f"{ma}: HỎNG — {exc}", file=sys.stderr)
                    van_de.append(f"{ma}: KHÔNG có bản sao lưu — {exc}"[:300])
                    continue
                print(f"{ma}: {kq['tep']} (đã mã hoá) · dữ liệu: "
                      f"{'có' if kq['du_lieu'] else 'HỎNG'} ({kq['du_lieu_ghi']}) · ngoài máy: "
                      f"{kq['ngoai_ghi']}")
                if not kq["du_lieu"]:
                    van_de.append(f"{ma}: volume dữ liệu — {kq['du_lieu_ghi']}")
                if kq["ngoai"] is False:
                    van_de.append(f"{ma}: {kq['ngoai_ghi']}")
            # Hỏng một phần thì BÁO và trả mã ≠ 0: cron ghi log, nhưng log
            # không ai đọc — bản ngoài máy cũ dần trong im lặng là đúng kiểu
            # hỏng chỉ lộ ra vào ngày máy chủ chết.
            if van_de:
                bao_nguoi_van_hanh("Sao lưu chưa trọn: " + "; ".join(van_de))
                return 1
        elif ts.lenh == "xoa":
            print(f"Đã xoá {ts.ma}. Bản sao lưu cuối: {mp.xoa(ts.ma, ts.xac_nhan)}")
    except LoiCuaHang as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

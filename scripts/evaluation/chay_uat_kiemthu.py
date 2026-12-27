"""
Chạy phiên Dashboard/FastAPI nghiệm thu cô lập trên `erpnext-kiemthu:8081` + PostgreSQL `kiemthu`.

    .venv/bin/python -m scripts.evaluation.chay_uat_kiemthu
    .venv/bin/python -m scripts.evaluation.chay_uat_kiemthu --port 8011

VÌ SAO CÓ SCRIPT NÀY (Mục 6.1 WP-CM-07)
---------------------------------------
Tiến trình vận hành tại cổng `8000` kết nối vào CSDL chính `marketing_agent` và ERPNext chính
`nexterp:8080` (site `localhost` — cố ý CHƯA cài `cskh_commerce` trước khi cutover chính thức).
Tuyệt đối không sửa `.env`, không đổi cấu hình `marketing_agent` và không cài `cskh_commerce`
lên `8080` chỉ để xem trước giao diện.

Script này khởi chạy một tiến trình `VAI_TRO_TIEN_TRINH=api` độc lập (mặc định cổng `8011`):
1. Kiểm tra chốt cô lập 5 lớp `assert_poc_isolation` trên `http://127.0.0.1:8081` (`poc.kiemthu.local`).
2. Chỉ đọc/ghi CSDL kiểm thử `postgresql://agent:agent@127.0.0.1:5433/kiemthu` (tự chặn nếu URL trỏ `marketing_agent`).
3. Nạp thông tin kết nối tài khoản quyền tối thiểu `cskh-api@poc.kiemthu.local` từ tệp token ngoài repo
   vào cấu hình của riêng `kiemthu` mà KHÔNG in bất kỳ API key/secret nào ra màn hình.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GOC = Path(__file__).resolve().parents[2]
POC_DIR = GOC / "docs" / "requirements-audit" / "erpnext-poc"
API_EMAIL = "cskh-api@poc.kiemthu.local"

UNG_VIEN_TEP_TOKEN = (
    Path.home() / ".config" / "cskh_commerce" / "tokens.poc.kiemthu.local.json",
    Path.home() / ".config" / "cskh_commerce" / "cskh_commerce_tokens.json",
)


def _tim_tep_token(chi_dinh: str | None) -> Path:
    if chi_dinh:
        p = Path(chi_dinh).expanduser().resolve()
        if p.is_file():
            return p
        raise FileNotFoundError(f"Không tìm thấy tệp token chỉ định: {p}")
    env_p = os.environ.get("CSKH_COMMERCE_TOKEN_FILE", "").strip()
    if env_p and Path(env_p).is_file():
        return Path(env_p).resolve()
    for p in UNG_VIEN_TEP_TOKEN:
        if p.is_file():
            return p
    raise FileNotFoundError(
        "Không tìm thấy tệp token cskh-api@poc.kiemthu.local. "
        "Hãy chạy `python -m scripts.setup.cai_dat_cskh_commerce` trước hoặc truyền --token-file."
    )


def _doc_cap_khoa(tep: Path) -> tuple[str, str]:
    du_lieu = json.loads(tep.read_text(encoding="utf-8"))
    muc = du_lieu.get(API_EMAIL) if isinstance(du_lieu, dict) else None
    if not isinstance(muc, dict):
        raise RuntimeError(f"Tệp token không có mục '{API_EMAIL}'.")
    k = str(muc.get("api_key") or "").strip()
    s = str(muc.get("api_secret") or "").strip()
    if not k or not s:
        raise RuntimeError(f"Thiếu khóa kết nối cho '{API_EMAIL}' trong tệp token.")
    return k, s


async def _chuan_bi_csdl_kiemthu(
    *,
    db_url: str,
    api_key: str,
    api_secret: str,
    admin_user: str,
    admin_password: str | None,
) -> None:
    if "marketing_agent" in db_url:
        raise RuntimeError("CHẶN AN TOÀN: Không được trỏ phiên UAT vào CSDL production marketing_agent!")

    from agent import cau_hinh_dong, db
    from agent.security import xac_thuc

    await db.init_db()
    try:
        # Làm mới riêng 5 khóa do chính script UAT ghi trước đó để tương thích trên mọi worktree không có .env
        await db.execute("DELETE FROM cau_hinh_bi_mat WHERE sua_boi = 'uat_kiemthu'")
        await cau_hinh_dong.nap()
        # Ghi vào bảng cau_hinh_bi_mat của RIÊNG CSDL kiemthu để `nha_may.dong_bo_neu_can()` luôn lấy đúng 8081
        await cau_hinh_dong.dat("ERPNEXT_URL", "http://127.0.0.1:8081", sua_boi="uat_kiemthu")
        await cau_hinh_dong.dat("ERPNEXT_API_KEY", api_key, sua_boi="uat_kiemthu")
        await cau_hinh_dong.dat("ERPNEXT_API_SECRET", api_secret, sua_boi="uat_kiemthu")
        await cau_hinh_dong.dat("ERP_MA_KHO", "WH_MAIN - POC", sua_boi="uat_kiemthu")
        await cau_hinh_dong.dat("ERP_PRICELIST", "POC-PL-RETAIL", sua_boi="uat_kiemthu")

        mk = admin_password or "KiemThuUAT@2026"
        ten_chuan = admin_user.strip().lower()
        try:
            await xac_thuc.tao_nguoi_dung(
                ten_chuan,
                mk,
                vai_tro="quan_tri",
                gan_vai_tro_dung_san=True,
            )
        except ValueError:
            nd_hien = await db.fetchrow(
                "SELECT id, mat_khau_bam FROM nguoi_dung WHERE ten_dang_nhap = $1",
                ten_chuan,
            )
            if nd_hien is None:
                raise
            await db.execute(
                "UPDATE nguoi_dung SET khoa = false, phai_doi_mat_khau = false, hai_buoc_bat = false "
                "WHERE id = $1",
                nd_hien["id"],
            )
            await db.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE he_thong AND ten = 'Quản trị' "
                "ON CONFLICT DO NOTHING",
                nd_hien["id"],
            )
            if admin_password or not xac_thuc.kiem_mat_khau(mk, str(nd_hien["mat_khau_bam"])):
                await xac_thuc.doi_mat_khau(ten_chuan, mk)
    finally:
        await db.close_db()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Khởi chạy Dashboard nghiệm thu cô lập trên erpnext-kiemthu:8081 + PostgreSQL kiemthu."
    )
    parser.add_argument("--port", type=int, default=8011, help="Cổng lắng nghe UAT (mặc định: 8011, khác cổng 8000).")
    parser.add_argument("--token-file", default="", help="Đường dẫn tệp token ngoài repo của cskh-api@poc.kiemthu.local.")
    parser.add_argument("--admin-user", default="uat_admin", help="Tài khoản đăng nhập Dashboard trên CSDL kiemthu.")
    parser.add_argument("--admin-password", default="", help="Đặt lại mật khẩu cho tài khoản UAT trên kiemthu (tùy chọn).")
    args = parser.parse_args()

    if args.port == 8000:
        raise SystemExit("Từ chối dùng cổng 8000 để không ảnh hưởng tiến trình vận hành đang chạy.")

    sys.path.insert(0, str(GOC))
    sys.path.insert(0, str(POC_DIR))
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: PLC0415

    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company="POC Cosmetics Co",
    )

    tep_token = _tim_tep_token(args.token_file or None)
    api_key, api_secret = _doc_cap_khoa(tep_token)

    db_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://agent:agent@127.0.0.1:5433/kiemthu",
    )
    if "marketing_agent" in db_url:
        raise SystemExit("CHẶN AN TOÀN: TEST_DATABASE_URL không được trỏ vào marketing_agent.")

    # Cố định toàn bộ biến môi trường TRƯỚC khi nạp `agent.config` (không chạm tệp .env)
    os.environ["VAI_TRO_TIEN_TRINH"] = "api"
    os.environ["COMMERCE_DH29_DISPATCH_ENABLED"] = "false"
    os.environ["CANH_GAC_BAT"] = "false"
    os.environ["SAO_LUU_MOI_NGAY"] = "false"
    os.environ["TU_DONG_DON_DU_LIEU"] = "false"
    os.environ["COOKIE_BAO_MAT"] = "false"
    os.environ["GOI_CUOC"] = "khong_gioi_han"
    os.environ["GIOI_HAN_NHAN_VIEN"] = "0"
    os.environ["CANH_GAC_WEBHOOK"] = ""
    os.environ["BAO_NHAN_VIEN_WEBHOOK"] = ""
    os.environ["PUBLIC_BASE_URL"] = f"http://127.0.0.1:{args.port}"
    os.environ["DATABASE_URL"] = db_url
    os.environ["ERP_LOAI"] = "erpnext"
    os.environ["ERPNEXT_URL"] = EXPECTED_URL
    os.environ["ERPNEXT_API_KEY"] = api_key
    os.environ["ERPNEXT_API_SECRET"] = api_secret
    os.environ["ERP_COMPANY"] = "POC Cosmetics Co"
    os.environ["ERP_MA_KHO"] = "WH_MAIN - POC"
    os.environ["ERP_MA_KHO_HONG"] = "WH_DAMAGED - POC"
    os.environ["ERP_PRICELIST"] = "POC-PL-RETAIL"
    if not os.environ.get("CREDENTIAL_MASTER_KEYS", "").strip():
        from dotenv import dotenv_values  # noqa: PLC0415

        khoa_env = (dotenv_values(GOC / ".env").get("CREDENTIAL_MASTER_KEYS") or "").strip()
        os.environ["CREDENTIAL_MASTER_KEYS"] = (
            khoa_env or "1:MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
        )

    asyncio.run(
        _chuan_bi_csdl_kiemthu(
            db_url=db_url,
            api_key=api_key,
            api_secret=api_secret,
            admin_user=args.admin_user,
            admin_password=args.admin_password or None,
        )
    )

    print(
        f"[UAT SANDBOX] Dashboard sẵn sàng tại http://127.0.0.1:{args.port} · "
        f"CSDL=kiemthu · ERPNext={EXPECTED_URL} ({EXPECTED_SITE}) · "
        f"Tài khoản Dashboard={args.admin_user} (mặc định mật khẩu tạo mới: KiemThuUAT@2026)"
    )

    import uvicorn  # noqa: PLC0415

    os.chdir(GOC)
    if os.environ.get("SHIPPING_PROVIDER", "").strip().lower() == "mock":
        # Chế độ UAT cô lập dùng Mock hãng vận chuyển (không chạm guard KN-05.1 production).
        from agent.main import app as uat_app  # noqa: PLC0415
        from agent.shipping import service as shipping_service  # noqa: PLC0415
        from agent.shipping.mock import MockShippingProvider  # noqa: PLC0415

        shipping_service._PROVIDERS["mock"] = MockShippingProvider(
            code="mock", name="Hãng vận chuyển mô phỏng (Mock)"
        )
        _orig_hang = shipping_service.hang_van_chuyen_dang_su_dung
        shipping_service.hang_van_chuyen_dang_su_dung = lambda: _orig_hang() or "mock"
        uvicorn.run(uat_app, host="127.0.0.1", port=args.port)
    else:
        uvicorn.run("agent.main:app", host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
Tạo tài khoản đăng nhập cho dashboard.

    python -m scripts.setup.tao_tai_khoan admin "Mật khẩu mạnh" --quan-tri
    python -m scripts.setup.tao_tai_khoan lan "Mật khẩu khác"
    python -m scripts.setup.tao_tai_khoan admin "Mật khẩu mới" --doi-mat-khau

VÌ SAO ĐỔI MẬT KHẨU PHẢI CÓ CỜ RIÊNG
------------------------------------
Không có cờ thì gõ nhầm tên một tài khoản đang có là ghi đè mật khẩu của
người khác — im lặng, không hỏi lại. Người bị mất quyền truy cập sẽ không
hiểu chuyện gì xảy ra, và nhật ký chỉ ghi "đổi mật khẩu" chứ không ghi
"do gõ nhầm".

Bắt gõ thêm `--doi-mat-khau` biến một tai nạn thành một hành động có chủ ý.

VÌ SAO LÀ SCRIPT CHỨ KHÔNG PHẢI TRANG "TẠO TÀI KHOẢN ĐẦU TIÊN"
--------------------------------------------------------------
Trang bootstrap trên web là một cửa mở: giữa lúc cài xong và lúc chủ hệ
thống kịp vào tạo tài khoản, bất kỳ ai chạm được cổng đó đều tự phong mình
làm quản trị. Cửa sổ ấy có thể là vài giây, cũng có thể là vài ngày.

Chạy trên máy chủ thì người chạy đã có quyền trên máy đó rồi — không mở
thêm cửa nào.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from urllib.parse import urlsplit

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent import db            # noqa: E402
from agent.config import settings  # noqa: E402
from agent.security import xac_thuc  # noqa: E402

# Tên máy chỉ có nghĩa BÊN TRONG Docker (mặc định xuất xưởng của
# PUBLIC_BASE_URL, để container n8n gọi vào) — không phải địa chỉ người dùng
# mở bằng trình duyệt.
_TEN_MAY_NOI_BO = {"host.docker.internal"}


def loi_moi_dang_nhap() -> str:
    """Dòng cuối chỉ chỗ đăng nhập, theo cấu hình chứ không in cứng.

    Trước đây in cứng `http://127.0.0.1:8000`. Trên VPS (tên miền riêng) hay
    khi app chạy cổng khác thì đó là một địa chỉ SAI nói bằng giọng chắc
    chắn — người vừa tạo tài khoản đầu tiên mở nó ra, thấy "không kết nối
    được", và kết luận là cài hỏng.

    Script này không biết tiến trình app đang nghe cổng nào; thứ duy nhất nó
    biết là PUBLIC_BASE_URL. Có địa chỉ dùng được thì nói địa chỉ ấy; không
    thì nói trung tính và chỉ GỢI Ý cổng mặc định.
    """
    dia_chi = (settings.public_base_url or "").strip().rstrip("/")
    phan = urlsplit(dia_chi)
    if phan.scheme in ("http", "https") and phan.hostname and phan.hostname not in _TEN_MAY_NOI_BO:
        return f"Đăng nhập tại {dia_chi}"
    return ("Đăng nhập tại địa chỉ dashboard của bạn "
            "(chạy tại chỗ với cổng mặc định thì là http://127.0.0.1:8000).")


async def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    ten, mat_khau = argv[0], argv[1]
    if mat_khau == "-":
        # Đọc từ stdin: mật khẩu trên dòng lệnh nằm trong danh sách tiến
        # trình và lịch sử shell. `scripts/deployment/cua_hang.py` tạo quản trị viên
        # đầu tiên của mỗi cửa hàng theo đường này.
        mat_khau = sys.stdin.readline().strip()
    vai_tro = "quan_tri" if "--quan-tri" in argv else "nhan_vien"

    await db.init_db()
    try:
        if "--doi-mat-khau" in argv:
            if not await xac_thuc.doi_mat_khau(ten, mat_khau):
                print(f"Không có tài khoản {ten!r}. Bỏ --doi-mat-khau để tạo mới.")
                return 1
            print(f"Đã đổi mật khẩu cho {ten}.")
            # Vai trò KHÔNG đổi theo. Đổi mật khẩu và nâng quyền là hai việc
            # khác nhau; gộp lại thì một lệnh đặt lại mật khẩu quên gõ cờ có
            # thể lặng lẽ hạ quyền quản trị xuống nhân viên.
            print(f"Vai trò giữ nguyên. {loi_moi_dang_nhap()}")
            return 0

        dau_tien = not await xac_thuc.co_nguoi_dung_nao_chua()
        if dau_tien and vai_tro != "quan_tri":
            # Tài khoản đầu tiên phải là quản trị, nếu không hệ thống có
            # người dùng mà không ai tạo được người dùng tiếp theo.
            vai_tro = "quan_tri"
            print("Tài khoản đầu tiên -> đặt thành quản trị.")
        nd = await xac_thuc.tao_nguoi_dung(ten, mat_khau, vai_tro=vai_tro,
                                           gan_vai_tro_dung_san=True)
    except ValueError as exc:
        print(f"Không tạo được: {exc}")
        if "tồn tại" in str(exc):
            print("Đặt lại mật khẩu cho tài khoản đang có:")
            print(f'  python -m scripts.setup.tao_tai_khoan {ten} '
                  f'"mật khẩu mới" --doi-mat-khau')
        return 1
    finally:
        await db.close_db()

    print(f"Đã tạo {nd['ten_dang_nhap']} ({nd['vai_tro']}).")
    print(loi_moi_dang_nhap())
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))

"""
Xác thực và phân quyền cho dashboard.

VÌ SAO PHẢI CÓ TRƯỚC KHI ĐƯA VÀO DOANH NGHIỆP
---------------------------------------------
Dashboard cho phép: đọc tên, số điện thoại và địa chỉ khách hàng; đọc toàn
bộ nội dung hội thoại; gửi tin nhắn nhân danh doanh nghiệp; XOÁ VĨNH VIỄN
dữ liệu khách; sửa tồn kho; duyệt và huỷ đơn hàng.

Trước lớp này, bất kỳ ai chạm tới cổng 8000 đều làm được tất cả. Nó chỉ an
toàn nhờ nghe ở 127.0.0.1 — nghĩa là an toàn cho tới đúng ngày ai đó đưa
lên server.

Theo Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15, dữ liệu cá nhân phải có biện pháp bảo vệ.
"Không ai biết địa chỉ IP" không phải một biện pháp.

CHỌN CÁCH ĐƠN GIẢN NHẤT ĐỦ DÙNG
-------------------------------
Không dùng OAuth, không JWT, không thư viện ngoài. Một tiệm mỹ phẩm có 2-5
nhân viên; thứ họ cần là mỗi người một tài khoản để biết AI ĐÃ LÀM GÌ, chứ
không phải một hệ thống định danh liên thông.

  mật khẩu   scrypt trong thư viện chuẩn — chậm có chủ đích, chống dò
  phiên      token ngẫu nhiên trong CSDL, cookie HttpOnly
  quyền      hai vai: quản trị và nhân viên

VÌ SAO PHIÊN NẰM TRONG CSDL CHỨ KHÔNG PHẢI JWT
----------------------------------------------
JWT không thu hồi được. Nhân viên nghỉ việc lúc 9 giờ sáng thì token của họ
vẫn dùng được tới lúc hết hạn. Phiên trong CSDL thì xoá một dòng là xong —
và với hệ thống nắm dữ liệu khách hàng, thu hồi ngay là điều bắt buộc.
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from agent import db
from agent.security.quyen import QUYEN
from agent.security.mat_khau import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    _DAI_KHOA,
    _N,
    _P,
    _R,
    bam_mat_khau,
    kiem_mat_khau,
)

PHIEN_NGAY = 7          # phiên sống bao lâu

# Nhãn hiển thị và giá trị hợp lệ cho cột `nguoi_dung.vai_tro`.
#
# Cột ấy THÔI LÀM NGUỒN SỰ THẬT VỀ QUYỀN kể từ migration 0019. Nguồn sự thật
# là ba bảng `vai_tro` / `vai_tro_quyen` / `nguoi_dung_vai_tro`, và
# `doc_phien()` nạp chúng thành `nguoi["quyen"]`.
#
# Giữ cột lại vì tầng dashboard và `omnichannel/account_service.py` còn đọc
# để hiển thị, và vì xoá một cột trong cùng đợt với thay 73 điểm kiểm quyền
# là làm quá nhiều thứ động một lúc. Có test quét mã canh không chỗ nào
# dùng nó để QUYẾT ĐỊNH cho phép hay không.
VAI_TRO = ("quan_tri", "nhan_vien")


# ---------------------------------------------------------------
#  Tài khoản
# ---------------------------------------------------------------

# Cột `nguoi_dung.vai_tro` là DI SẢN, không còn cấp quyền gì: quyền nằm ở
# `nguoi_dung_vai_tro`. Migration 0019 chỉ chuyển người ĐÃ CÓ lúc nó chạy; trên
# máy cài mới (VPS) quản trị đầu tiên tạo bằng `scripts.setup.tao_tai_khoan` SAU đó
# — đăng nhập được mà không dùng được chức năng nào, và không còn ai gán
# quyền cho ai được nữa (phát hiện 20.11.2026).
VAI_TRO_DUNG_SAN = {"quan_tri": "Quản trị", "nhan_vien": "Nhân viên"}


async def tao_nguoi_dung(
    ten_dang_nhap: str, mat_khau: str, ho_ten: str = "",
    vai_tro: str = "nhan_vien", *, gan_vai_tro_dung_san: bool = False,
    ghi_nhat_ky: bool = True,
) -> dict:
    """
    `gan_vai_tro_dung_san`: gán luôn vai trò dựng sẵn tương ứng. Script dòng
    lệnh bật cờ này. Dashboard KHÔNG bật: ở đó tạo xong người quản lý gán vai
    trò bằng màn Nhân viên, và tài khoản chưa gán gì thì không có quyền gì
    (hỏng-đóng) — đúng ý.

    `ghi_nhat_ky=False`: API Nhân sự tự ghi dòng lịch sử ĐẦY ĐỦ hơn (ai tạo,
    vai trò nào, email) trong giao dịch của nó. Ghi cả hai là màn Lịch sử
    hiện mỗi lần tạo tài khoản thành hai dòng, một dòng mang tên "he_thong".
    """
    ten_dang_nhap = ten_dang_nhap.strip().lower()
    if len(ten_dang_nhap) < 3:
        raise ValueError("Tên đăng nhập phải từ 3 ký tự")
    if len(mat_khau) < 8:
        raise ValueError("Mật khẩu phải từ 8 ký tự")
    if vai_tro not in VAI_TRO:
        raise ValueError(f"Vai trò không hợp lệ. Chỉ nhận: {VAI_TRO}")
    from agent import goi_cuoc

    # Hỏi hạn mức và ghi trong MỘT giao dịch, sau khoá hạn mức dùng chung với
    # đường mở khoá (`goi_cuoc.kiem_them_nhan_vien`). Hỏi qua pool rồi mới
    # INSERT là hai lượt tạo cùng lúc đều thấy "còn một chỗ" và cùng ghi.
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await goi_cuoc.kiem_them_nhan_vien(conn)
            ban_ghi = await conn.fetchrow(
                "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                "VALUES ($1,$2,$3,$4) "
                "ON CONFLICT (ten_dang_nhap) DO NOTHING "
                "RETURNING id, ten_dang_nhap, ho_ten, vai_tro",
                ten_dang_nhap, bam_mat_khau(mat_khau), ho_ten or ten_dang_nhap, vai_tro,
            )
    if ban_ghi is None:
        raise ValueError(f"Tên đăng nhập {ten_dang_nhap!r} đã tồn tại")
    row = dict(ban_ghi)
    if gan_vai_tro_dung_san:
        await db.execute(
            "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
            "SELECT $1, id FROM vai_tro WHERE he_thong AND ten = $2 "
            "ON CONFLICT DO NOTHING", row["id"], VAI_TRO_DUNG_SAN[vai_tro])
    row["id"] = str(row["id"])
    if ghi_nhat_ky:
        await db.log_event("auth.tao_nguoi_dung", actor="he_thong",
                           ten_dang_nhap=ten_dang_nhap, vai_tro=vai_tro)
    return row


async def co_nguoi_dung_nao_chua() -> bool:
    r = await db.fetchrow("SELECT 1 FROM nguoi_dung LIMIT 1")
    return r is not None


async def doi_mat_khau(ten_dang_nhap: str, mat_khau_moi: str) -> bool:
    if len(mat_khau_moi) < 8:
        raise ValueError("Mật khẩu phải từ 8 ký tự")
    # Tắt luôn cờ "phải đổi mật khẩu" (0068): mật khẩu giờ chỉ CHÍNH người
    # này biết, lý do của cờ đã hết.
    r = await db.fetchrow(
        "UPDATE nguoi_dung SET mat_khau_bam = $2, phai_doi_mat_khau = false "
        "WHERE ten_dang_nhap = $1 "
        "RETURNING id", ten_dang_nhap.strip().lower(), bam_mat_khau(mat_khau_moi),
    )
    if r:
        # Đổi mật khẩu phải ĐÁ MỌI PHIÊN ĐANG MỞ. Không làm thế thì người
        # chiếm được tài khoản vẫn ngồi trong đó sau khi chủ đã đổi mật khẩu.
        await db.execute("DELETE FROM phien WHERE nguoi_dung_id = $1", r["id"])
    return r is not None


# Bảng chữ cho mật khẩu tạm: bỏ các ký tự đọc nhầm nhau khi quản trị đọc
# qua điện thoại hay chép tay (0/O, 1/l/I). Mật khẩu này sống tới lần đăng
# nhập kế tiếp — người nhận phải gõ lại được nó ngay lần đầu.
_CHU_MAT_KHAU_TAM = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def sinh_mat_khau_tam() -> str:
    """
    Mật khẩu tạm 12 ký tự ngẫu nhiên, chia ba cụm cho dễ đọc: `abcd-efgh-jkmn`.

    `secrets`, không `random`: đây là thứ mở được tài khoản. 12 ký tự trên
    bảng 55 chữ là ~69 bit — thừa cho một mật khẩu sống vài giờ và bị bộ
    đếm sai chặn sau 8 lần.
    """
    chu = "".join(secrets.choice(_CHU_MAT_KHAU_TAM) for _ in range(12))
    return f"{chu[:4]}-{chu[4:8]}-{chu[8:]}"


# ---------------------------------------------------------------
#  Phiên
# ---------------------------------------------------------------

# ---------------------------------------------------------------
#  Giới hạn tần suất đăng nhập
# ---------------------------------------------------------------
# VẤN ĐỀ
# ------
# scrypt làm mỗi lần thử tốn khoảng 100ms. Đó là LÀM CHẬM, không phải
# CHẶN: một tiến trình dò chạy liên tục vẫn thử được ~860.000 lần mỗi
# ngày, và mật khẩu do người tự đặt thì rất nhiều cái nằm trong khoảng
# đó. Không có lớp này thì người dò có thời gian vô hạn.
#
# ĐẾM TRONG BỘ NHỚ, KHÔNG ĐẾM TRONG CSDL
# --------------------------------------
# Nhật ký `auth.that_bai` đã nằm trong bảng `events`, nên đếm từ đó là
# cách gọn nhất về mặt mã. Nhưng nó bắt mỗi lần đăng nhập phải quét một
# bảng đang lớn dần theo ngày, và biến chốt bảo mật thành thứ hỏng theo
# khi bảng phình. Đếm trong bộ nhớ thì hằng số, không phụ thuộc CSDL, và
# kiểm thử được mà không cần Postgres.
#
# GIỚI HẠN PHẢI NÓI RÕ: khởi động lại tiến trình là xoá sạch bộ đếm, và
# nếu sau này chạy nhiều worker thì mỗi worker đếm riêng. Với triển khai
# hiện tại — một máy, một tiến trình — điều đó chấp nhận được. Ngày nào
# chạy nhiều tiến trình thì bộ đếm này phải chuyển sang Redis.
#
# KHOÁ THEO TÊN ĐĂNG NHẬP — VÀ CÁI GIÁ CỦA NÓ
# -------------------------------------------
# Khoá theo tên nghĩa là kẻ xấu gõ sai 8 lần vào tài khoản `admin` sẽ
# khoá luôn `admin` thật trong 15 phút. Đó là một dạng quấy rối, và ta
# chấp nhận có chủ đích: 15 phút chờ khó chịu hơn nhiều so với mất toàn
# bộ dữ liệu khách hàng. Cửa sổ ngắn để cái giá đó không quá đắt.
#
# Đếm CẢ tên không tồn tại. Bỏ qua tên lạ thì người dò chỉ cần đổi tên
# mỗi lượt là thoát — và tệ hơn, việc "tên này bị khoá, tên kia không"
# lại chỉ ra đúng tên nào có thật.

DANG_NHAP_TOI_DA = 8        # số lần sai cho phép trong một cửa sổ
# Theo IP: cao hơn vì nhiều nhân viên chung một mạng văn phòng (một IP NAT),
# nhưng vẫn chặn được kẻ dò đổi tên mỗi lượt — kiểu mà bộ đếm theo tên bỏ lọt.
DANG_NHAP_TOI_DA_IP = 30
DANG_NHAP_CUA_SO = 15 * 60  # độ dài cửa sổ, tính bằng giây

# ten_dang_nhap -> các mốc thời gian thất bại còn trong cửa sổ
_that_bai: dict[str, list[float]] = {}


def _bay_gio(t: float | None = None) -> float:
    return time.monotonic() if t is None else t


def _con_trong_cua_so(ten: str, t: float) -> list[float]:
    """Bỏ các lần sai đã quá cũ, trả về phần còn lại."""
    moc = [m for m in _that_bai.get(ten, []) if t - m < DANG_NHAP_CUA_SO]
    if moc:
        _that_bai[ten] = moc
    else:
        _that_bai.pop(ten, None)
    return moc


# Bộ đếm chỉ tự dọn khi CHÍNH tên đó bị chạm lại. Người dò đổi tên mỗi
# lượt thì không tên nào bị chạm lần hai, và cái dict này phình mãi — chốt
# chống dò tự biến thành đường làm cạn bộ nhớ. Quá mức này thì quét dọn
# một lượt toàn bộ.
_TOI_DA_TEN_THEO_DOI = 4096


def _don_toan_bo(t: float) -> None:
    """
    Dọn về dưới mức trần. Hai bước, và bước hai là bước bắt buộc.

    Chỉ bỏ mục hết hạn là KHÔNG đủ: người dò bắn 5.000 tên khác nhau trong
    vòng một phút thì chẳng mục nào hết hạn cả, và dict vẫn phình. Nên khi
    dọn xong mà vẫn quá trần thì bỏ tiếp các mục CŨ NHẤT cho tới khi vừa.

    Bỏ mục cũ nhất có làm mất bộ đếm của ai đó không? Có — nhưng không mất
    của người đang bị nhắm. Kẻ dò `admin` khiến `admin` liên tục được chạm,
    nên `admin` luôn nằm trong nhóm mới nhất và không bị bỏ. Thứ bị bỏ là
    các tên rác họ vừa bắn ra, tức đúng thứ nên bỏ.
    """
    for ten in [k for k, v in _that_bai.items()
                if all(t - m >= DANG_NHAP_CUA_SO for m in v)]:
        _that_bai.pop(ten, None)

    if len(_that_bai) < _TOI_DA_TEN_THEO_DOI:
        return
    theo_tuoi = sorted(_that_bai.items(), key=lambda kv: kv[1][-1])
    for ten, _ in theo_tuoi[: len(_that_bai) - _TOI_DA_TEN_THEO_DOI + 1]:
        _that_bai.pop(ten, None)


def ghi_that_bai(ten_dang_nhap: str, t: float | None = None) -> float:
    """Ghi một lần đăng nhập sai. Trả mốc vừa ghi, để `go_that_bai` gỡ đúng nó."""
    ten = (ten_dang_nhap or "").strip().lower()
    t = _bay_gio(t)
    if len(_that_bai) >= _TOI_DA_TEN_THEO_DOI:
        _don_toan_bo(t)
    moc = _con_trong_cua_so(ten, t)
    _that_bai[ten] = [*moc, t]
    return t


def go_that_bai(ten_dang_nhap: str, moc: float) -> None:
    """Gỡ ĐÚNG một mốc đã giữ chỗ: lượt ấy hoá ra không phải gõ sai."""
    ten = (ten_dang_nhap or "").strip().lower()
    con = list(_that_bai.get(ten, []))
    if moc in con:
        con.remove(moc)
    if con:
        _that_bai[ten] = con
    else:
        _that_bai.pop(ten, None)


def xoa_that_bai(ten_dang_nhap: str) -> None:
    """Đăng nhập đúng thì xoá lịch sử sai — người thật gõ nhầm vài lần
    rồi nhớ ra không đáng bị tính tiếp vào lần sau."""
    _that_bai.pop((ten_dang_nhap or "").strip().lower(), None)


def bi_khoa_tam(ten_dang_nhap: str, t: float | None = None,
                toi_da: int = DANG_NHAP_TOI_DA) -> int:
    """
    Còn phải chờ bao nhiêu GIÂY nữa mới được thử lại. 0 nghĩa là được thử.
    """
    ten = (ten_dang_nhap or "").strip().lower()
    t = _bay_gio(t)
    moc = _con_trong_cua_so(ten, t)
    if len(moc) < toi_da:
        return 0
    # Mở khoá khi lần sai thứ (n - TOI_DA + 1) tính từ cuối trôi khỏi cửa sổ.
    som_nhat = moc[-toi_da]
    return max(1, int(DANG_NHAP_CUA_SO - (t - som_nhat)) + 1)


class CanMaHaiBuoc(Exception):
    """Mật khẩu đúng, tài khoản bật 2FA, chưa gửi mã — hỏi mã, CHƯA tạo phiên."""


class MaHaiBuocSai(Exception):
    """Mật khẩu đúng nhưng mã 2FA sai — tính là một lần đăng nhập sai."""


async def dang_nhap(ten_dang_nhap: str, mat_khau: str, ma_2fa: str = "",
                    ip: str = "") -> str | None:
    """Trả token phiên, hoặc None nếu sai. KHÔNG nói sai ở đâu.

    Bật 2FA thì ném `CanMaHaiBuoc` (chưa gửi mã) hoặc `MaHaiBuocSai`.
    `ip` thêm một bộ đếm theo IP: kẻ dò đổi tên mỗi lượt vẫn bị chặn.
    """
    ten_dang_nhap = (ten_dang_nhap or "").strip().lower()

    # Chốt tần suất đứng TRƯỚC cả truy vấn CSDL: đang bị khoá thì không
    # tốn một lần đọc bảng nào, và cũng không tốn 100ms băm scrypt. Nếu
    # đặt sau, chính chốt chống dò lại trở thành đường làm nghẽn máy chủ.
    if (con := bi_khoa_tam(ten_dang_nhap)) > 0:
        await db.log_event("auth.khoa_tam", actor=ten_dang_nhap[:40],
                           ly_do=f"quá {DANG_NHAP_TOI_DA} lần sai",
                           con_giay=con)
        return None
    khoa_ip = f"ip:{ip}" if ip else ""
    if khoa_ip and (con := bi_khoa_tam(khoa_ip, toi_da=DANG_NHAP_TOI_DA_IP)) > 0:
        await db.log_event("auth.khoa_tam", actor=ten_dang_nhap[:40],
                           ly_do=f"IP quá {DANG_NHAP_TOI_DA_IP} lần sai", con_giay=con)
        return None

    # GIỮ CHỖ LẦN SAI TRƯỚC, gỡ ra nếu hoá ra đúng. Giữa phép kiểm ở trên và
    # dòng này không có `await`, nên bắn song song bao nhiêu lượt cũng chỉ lọt
    # đúng số lần cho phép. Ghi SAU khi băm thì lượt nào cũng thấy bộ đếm là 0.
    moc_ten = ghi_that_bai(ten_dang_nhap)
    moc_ip = ghi_that_bai(khoa_ip) if khoa_ip else 0.0
    try:
        token = await _thu_dang_nhap(ten_dang_nhap, mat_khau, ma_2fa, khoa_ip, moc_ip)
    except MaHaiBuocSai:
        raise
    except BaseException:
        # Hỏi mã 2FA, CSDL lỗi, khách ngắt kết nối: không phải gõ sai mật khẩu.
        go_that_bai(ten_dang_nhap, moc_ten)
        go_that_bai(khoa_ip, moc_ip)
        raise
    if token:
        xoa_that_bai(ten_dang_nhap)
        go_that_bai(khoa_ip, moc_ip)
    return token


async def _thu_dang_nhap(ten_dang_nhap: str, mat_khau: str, ma_2fa: str,
                         khoa_ip: str, moc_ip: float) -> str | None:
    """Phần có băm của `dang_nhap`. Lần sai đã được nơi gọi giữ chỗ sẵn."""
    nd = await db.fetchrow(
        "SELECT id, mat_khau_bam, vai_tro, khoa, hai_buoc_bat FROM nguoi_dung "
        "WHERE ten_dang_nhap = $1", ten_dang_nhap,
    )

    # Vẫn băm một lần dù không có tài khoản: trả lời ngay lập tức cho tên
    # không tồn tại là chỉ ra tên nào CÓ tồn tại.
    if nd is None:
        await asyncio.to_thread(lambda: kiem_mat_khau(mat_khau, bam_mat_khau("khong-co-that")))
        await db.log_event("auth.that_bai", actor=ten_dang_nhap[:40],
                           ly_do="không có tài khoản")
        return None

    if nd["khoa"]:
        await db.log_event("auth.that_bai", actor=ten_dang_nhap[:40],
                           ly_do="tài khoản bị khoá")
        go_that_bai(khoa_ip, moc_ip)     # chỉ tính theo tên
        return None

    # Ở LUỒNG RIÊNG: scrypt cố ý tốn ~100 ms CPU. Chạy thẳng là mỗi lần có ai
    # gõ mật khẩu, mọi người đang trực cùng đứng hình chừng ấy.
    if not await asyncio.to_thread(kiem_mat_khau, mat_khau, nd["mat_khau_bam"]):
        await db.log_event("auth.that_bai", actor=ten_dang_nhap[:40],
                           ly_do="sai mật khẩu")
        return None

    if nd.get("hai_buoc_bat"):
        if not (ma_2fa or "").strip():
            raise CanMaHaiBuoc()
        from agent.security import hai_buoc
        if not await hai_buoc.kiem(nd["id"], ma_2fa):
            await db.log_event("auth.that_bai", actor=ten_dang_nhap[:40],
                               ly_do="sai mã hai bước")
            raise MaHaiBuocSai()

    token = secrets.token_urlsafe(32)
    await db.execute(
        "INSERT INTO phien (token, nguoi_dung_id, het_han) VALUES ($1,$2,$3)",
        bam_token(token), nd["id"],
        datetime.now(timezone.utc) + timedelta(days=PHIEN_NGAY),
    )
    await db.execute(
        "UPDATE nguoi_dung SET dang_nhap_cuoi = now() WHERE id = $1", nd["id"]
    )
    await db.log_event("auth.dang_nhap", actor=ten_dang_nhap)
    return token


def bam_token(token: str) -> str:
    """
    Bản băm của token phiên — thứ DUY NHẤT bảng `phien` được giữ.

    Lưu nguyên văn thì ai cầm bản sao lưu CSDL là dán token vào cookie và
    vào thẳng dashboard. SHA-256 là đủ, không cần scrypt như mật khẩu:
    token là 32 byte ngẫu nhiên, không có gì để dò bằng từ điển.

    Đổi từ lưu nguyên văn sang băm KHÔNG cần migration: dòng cũ không còn
    khớp bản băm của chính nó, người đang đăng nhập phải vào lại một lần,
    và `don_phien_het_han` dọn dần. Xem tests/integration/security/test_phien_luu_bam.py.
    """
    return hashlib.sha256(token.encode()).hexdigest()


async def doc_phien(token: str) -> dict | None:
    """
    Người đứng sau token này, hoặc None nếu phiên hỏng/hết hạn.

    Quyền nạp trong CÙNG truy vấn này — không thêm vòng gọi CSDL, và tuyệt
    đối không cache vào phiên.

    Cache vào phiên nghĩa là thu quyền của một người lúc 9 giờ sáng mà họ
    vẫn dùng được tới lúc hết hạn. Đó đúng là thứ bảng `phien` sinh ra để
    tránh — xem `agent/schema.sql`, mục "Phiên nằm trong CSDL chứ không phải
    JWT". Cache là đưa lỗi ấy quay lại qua cửa sau.
    """
    if not token:
        return None
    r = await db.fetchrow(
        "SELECT n.id, n.ten_dang_nhap, n.ho_ten, n.vai_tro, n.khoa, "
        # Cờ 0068: middleware đọc nó ở MỖI request để chặn mọi màn tới khi
        # người này đổi mật khẩu quản trị vừa đặt — cùng lý do không cache
        # quyền: đặt cờ lúc 9 giờ thì 9 giờ 01 phải có hiệu lực.
        "       n.phai_doi_mat_khau, "
        "       COALESCE(array_agg(DISTINCT vt.ten) "
        "                FILTER (WHERE vt.ten IS NOT NULL), "
        "                ARRAY[]::text[]) AS vai_tro_ten, "
        "       COALESCE(array_agg(DISTINCT vq.quyen) "
        "                FILTER (WHERE vq.quyen IS NOT NULL), "
        "                ARRAY[]::text[]) AS quyen, "
        "       COALESCE(bool_or(vt.he_thong AND vt.ten = 'Quản trị'), false) "
        "           AS toan_quyen "
        "FROM phien p "
        "JOIN nguoi_dung n ON n.id = p.nguoi_dung_id "
        "LEFT JOIN nguoi_dung_vai_tro ndvt ON ndvt.nguoi_dung_id = n.id "
        # `vt.dang_dung` NGAY TRONG điều kiện nối, và quyền nối theo `vt.id`
        # chứ không theo `ndvt.vai_tro_id`: vai trò ngừng dùng (0058) thì
        # `vt` ra NULL và kéo luôn quyền của nó ra NULL. Nối quyền theo
        # `ndvt` là vai trò đã ngừng vẫn cấp đủ quyền — ô "Ngừng dùng" trên
        # màn hình thành trang trí.
        "LEFT JOIN vai_tro vt ON vt.id = ndvt.vai_tro_id AND vt.dang_dung "
        "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
        "WHERE p.token = $1 AND p.het_han > now() "
        "GROUP BY n.id",
        bam_token(token),
    )
    if r is None or r["khoa"]:
        return None
    nguoi = dict(r)
    nguoi["id"] = str(nguoi["id"])
    nguoi["vai_tro_ten"] = sorted(nguoi.get("vai_tro_ten") or [])
    # Vai trò `Quản trị` nhận TOÀN BỘ danh mục, tính từ mã chứ không từ CSDL.
    #
    # Gõ lại danh mục trong migration là tạo bản sao thứ hai, và bản sao sẽ
    # lệch ở phiên bản sau: thêm một quyền mới vào mã thì quản trị không có
    # nó, im lặng, và người ta sẽ đi sửa từng vai trò bằng tay.
    #
    # Lọc theo `QUYEN` ở nhánh còn lại cũng có lý do: quyền bị xoá khỏi danh
    # mục ở bản sau vẫn còn dòng trong `vai_tro_quyen`. Không lọc thì
    # `duoc_phep()` nhận một chuỗi không còn ý nghĩa gì.
    nguoi["quyen"] = (frozenset(QUYEN) if nguoi.pop("toan_quyen", False)
                      else frozenset(nguoi["quyen"]) & frozenset(QUYEN))
    return nguoi


async def dang_xuat(token: str) -> None:
    if token:
        await db.execute("DELETE FROM phien WHERE token = $1", bam_token(token))


async def don_phien_het_han() -> int:
    r = await db.execute("DELETE FROM phien WHERE het_han <= now()")
    phan = r.split()
    return int(phan[-1]) if phan and phan[-1].isdigit() else 0


def duoc_phep(nguoi: Mapping | None, quyen: str) -> bool:
    """
    Người này có quyền này không. Quyền lạ thì NÉM, không đoán.

    Ném chứ không trả False: trả False nghĩa là gõ sai tên quyền thì endpoint
    khoá với TẤT CẢ mọi người, một lỗi chính tả thành sự cố vận hành mà
    không có gì chỉ về phía nguyên nhân. Ném thì nó nổ ngay trước mặt người
    vừa gõ sai — và vì `can_quyen()` gọi kiểm ở thân factory, nó nổ lúc
    import, tức máy chủ không khởi động được.
    """
    if quyen not in QUYEN:
        raise KeyError(f"Quyền không có trong danh mục: {quyen}")
    if not nguoi:
        return False
    return quyen in nguoi.get("quyen", frozenset())

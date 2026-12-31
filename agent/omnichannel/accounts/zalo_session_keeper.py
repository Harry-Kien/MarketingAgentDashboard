"""
Giữ phiên Zalo cá nhân sống qua mọi lần khởi động lại.

VẤN ĐỀ LỚP NÀY GIẢI
-------------------
Phiên Zalo sống trong RAM của sidecar. Khởi động lại sidecar, khởi động lại
máy chủ, hay deploy một bản mới — phiên biến mất.

Vault vẫn giữ `session` đã mã hoá, và sidecar vẫn có endpoint
`restore-session`. Thứ thiếu là một chỗ GỌI nó.

Không có lớp này thì kênh Zalo chết câm sau mỗi lần restart: sidecar vẫn
`healthz` xanh, app vẫn xanh, thẻ tài khoản trên dashboard vẫn "Sẵn sàng" —
chỉ có tin khách là rơi vào hư không. Đây là kiểu hỏng tệ nhất trong hệ
thống này: mọi đèn đều xanh trong khi khách nhắn mà không ai nhận.

VÌ SAO KHÔNG KHÔI PHỤC VÔ ĐIỀU KIỆN
-----------------------------------
Gọi `restore-session` lên một phiên đang chạy là tự tay ngắt kết nối đang
tốt: `restore` dựng lại listener từ đầu, và khoảng giữa lúc ngắt và lúc nối
lại là khoảng tin khách rơi mất. Nên phải hỏi trạng thái trước.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

# Trạng thái sidecar coi là còn sống. Mọi giá trị khác đều đáng khôi phục,
# kể cả giá trị lạ: thà dựng lại một phiên còn tốt (mất vài giây) còn hơn để
# một phiên chết nằm im (mất mọi tin khách cho tới khi ai đó phát hiện).
CON_SONG = frozenset({"connected"})

# Đầu chuỗi lý do khi sidecar từ chối CHỮ KÝ. Đây không phải "hết phiên":
# quét QR lại không chữa được, chỉ đồng bộ lại bí mật mới chữa được. Đo
# được 04.09.2026: 1866 sự kiện "cần quét QR lại" với đúng lý do này.
DAU_LECH_BI_MAT = "LỆCH BÍ MẬT SIDECAR"

# Đầu chuỗi lý do khi KHÔNG VỚI TỚI dịch vụ sidecar (cổng 3210). Phiên vẫn
# nằm nguyên trong vault — không coi là hết hạn phiên, không đòi quét QR.
DAU_SIDECAR_KHONG_TOI = "SIDECAR KHÔNG TỚI"

# Đầu chuỗi lý do khi sidecar ĐANG CHẠY nhưng mất kết nối mạng ra Zalo. Hệ
# thống tiếp tục tự thử kết nối lại mỗi 60 giây bằng phiên hiện có.
DAU_MAT_KET_NOI_MANG = "MẤT KẾT NỐI MẠNG"

# Đầu chuỗi lý do cho lỗi phát sinh chưa phân loại được. Tuyệt đối KHÔNG coi
# lỗi chưa xác định là hết hạn phiên để tránh ép người dùng quét QR sai.
DAU_LOI_CHUA_XAC_DINH = "LỖI CHƯA XÁC ĐỊNH"

BAO_KHONG_TOI_MOI_GIAY = 3600

# Dấu hiệu mất kết nối tới DỊCH VỤ SIDECAR (giữa app Python và cổng 3210).
_DAU_LOI_SIDECAR = (
    "sidecar không phản hồi",       # ZaloPersonalAdapter._request bắt httpx.HTTPError
    "ConnectError", "ECONNREFUSED", "sidecar HTTP 5",
    "sidecar secret chưa được cấu hình",
)

# Dấu hiệu mất kết nối MẠNG từ sidecar ra Zalo (hoặc Zalo phản hồi lỗi tạm thời).
_DAU_LOI_MANG_ZALO = (
    "fetch failed", "ConnectTimeout", "ReadTimeout", "WriteTimeout",
    "PoolTimeout", "RemoteProtocolError", "ReadError", "NetworkError",
    "ECONNRESET", "ETIMEDOUT", "ENOTFOUND", "EAI_AGAIN",
    "EHOSTUNREACH", "ENETUNREACH", "ECONNABORTED", "socket hang up",
    "UND_ERR_", "Bad Gateway", "Service Unavailable", "Gateway Timeout",
    "Too Many Requests", "timed out", "network error",
)

# Dấu hiệu XÁC NHẬN phiên đăng nhập Zalo thực sự hết hiệu lực / bị thu hồi / chưa lưu.
# Đối chiếu trực tiếp với lỗi từ `zca-js` (zalo.js / apis/login.js) và thông điệp nội bộ.
_DAU_HET_PHIEN = (
    "chưa có session đã lưu",
    "missing required params",
    "đăng nhập thất bại",
    "zpw_sek",
    "session hết hạn",
    "hết hạn phiên",
    "phiên đã hết",
    "phiên zalo đã hết",
    "session expired",
    "invalid session",
    "invalid cookie",
    "cookie hết hạn",
    "unauthorized",
    "not logged in",
    "cần quét qr",
)


def la_loi_sidecar(ly_do: str) -> bool:
    """Lỗi không liên lạc được tới tiến trình Sidecar Zalo."""
    s = str(ly_do)
    if s.startswith((DAU_MAT_KET_NOI_MANG, DAU_LOI_CHUA_XAC_DINH, DAU_LECH_BI_MAT)):
        return False
    return s.startswith(DAU_SIDECAR_KHONG_TOI) or any(d in s for d in _DAU_LOI_SIDECAR)


def la_loi_mang_zalo(ly_do: str) -> bool:
    """Sidecar vẫn sống nhưng kết nối mạng tới Zalo gặp sự cố tạm thời."""
    s = str(ly_do)
    if s.startswith((DAU_SIDECAR_KHONG_TOI, DAU_LOI_CHUA_XAC_DINH, DAU_LECH_BI_MAT)):
        return False
    if s.startswith(DAU_MAT_KET_NOI_MANG):
        return True
    low = s.lower()
    return any(d.lower() in low for d in _DAU_LOI_MANG_ZALO)


def la_loi_mang(ly_do: str) -> bool:
    """Lỗi kết nối tạm thời (sidecar hoặc mạng tới Zalo), không phải mất phiên."""
    return la_loi_sidecar(ly_do) or la_loi_mang_zalo(ly_do)


def la_loi_het_phien(ly_do: str) -> bool:
    """Chỉ True khi có bằng chứng xác thực phiên thực sự hết hạn hoặc chưa lưu."""
    s = str(ly_do)
    if s.startswith((DAU_LECH_BI_MAT, DAU_SIDECAR_KHONG_TOI,
                     DAU_MAT_KET_NOI_MANG, DAU_LOI_CHUA_XAC_DINH)):
        return False
    low = s.lower()
    return any(d in low for d in _DAU_HET_PHIEN)


def phan_loai_loi(ly_do: str, *, buoc: str = "") -> str:
    """Phân loại lỗi thành đúng một trong 5 nhóm để không đánh đồng lỗi lạ thành hết phiên."""
    s = str(ly_do)
    if s.startswith(DAU_LECH_BI_MAT) or "chữ ký sidecar" in s.lower():
        return "lech_bi_mat"
    if s.startswith(DAU_SIDECAR_KHONG_TOI):
        return "sidecar_khong_toi"
    if s.startswith(DAU_MAT_KET_NOI_MANG):
        return "mat_ket_noi_mang"
    if s.startswith(DAU_LOI_CHUA_XAC_DINH):
        return "loi_chua_xac_dinh"
    if buoc == "status":
        # `/status` trên sidecar chỉ đọc Map trong RAM, không gọi Zalo: mọi lỗi
        # kết nối / timeout ở bước này đều là mất kết nối tới dịch vụ Sidecar.
        if la_loi_sidecar(s) or la_loi_mang_zalo(s):
            return "sidecar_khong_toi"
    if buoc == "restore" and "ReadTimeout" in s:
        # Bước `/status` trước đó đã thành công; timeout khi restore là mạng tới Zalo chậm/đứt.
        return "mat_ket_noi_mang"
    if la_loi_sidecar(s):
        return "sidecar_khong_toi"
    if la_loi_mang_zalo(s):
        return "mat_ket_noi_mang"
    if la_loi_het_phien(s):
        return "can_quet_lai"
    return "loi_chua_xac_dinh"


def den_luot_thu(row, lan_thu_cuoi: dict, *, khoang_giay: float, bay_gio: float | None = None) -> bool:
    """
    Tài khoản này có tới lượt thử khôi phục chưa.

    - Tài khoản đã chủ động tạm ngắt (`disabled`) KHÔNG BAO GIỜ tự khôi phục.
    - Tài khoản đã xác nhận hết phiên (`reauth_required`) chỉ thử thưa mỗi
      `khoang_giay` để tránh đăng nhập hỏng liên tục bằng phiên đã huỷ.
    - Các tài khoản còn lại (`active`, `degraded`, `pending`): kiểm tra mỗi nhịp 60s.
    """
    import time

    if row["status"] == "disabled":
        return False
    if row["status"] != "reauth_required":
        return True
    nay = time.monotonic() if bay_gio is None else bay_gio
    truoc = lan_thu_cuoi.get(row["id"])
    if truoc is not None and nay - truoc < khoang_giay:
        return False
    lan_thu_cuoi[row["id"]] = nay
    return True


async def _doi_trang_thai_an_toan(
    repository: Any,
    account_id: Any,
    status: Any,
    *,
    actor_id: Any,
) -> Any:
    """
    Đổi trạng thái bằng chốt nguyên tử `update_status_tru_khi_da_tat` (WHERE status <> 'disabled')
    để không bao giờ vô tình bật lại tài khoản quản trị vừa chủ động tạm ngắt giữa nhịp nền.
    """
    ham = getattr(repository, "update_status_tru_khi_da_tat", None)
    if ham is not None:
        return await ham(account_id, status, actor_id=actor_id)
    await repository.update_status(account_id, status, actor_id=actor_id)
    return True


async def _cap_nhat_suc_khoe_neu_doi(
    repository: Any,
    tk: Any,
    account_id: Any,
    *,
    status: Any,
    code: str,
    detail: dict[str, Any],
    actor_id: Any,
) -> bool:
    """Ghi `account_health_events` và đổi `channel_accounts.status` chỉ khi trạng thái hoặc mã lỗi đổi."""
    can_ghi = tk.status != status
    if not can_ghi:
        latest_health = getattr(repository, "latest_health", None)
        if latest_health is not None:
            cu = await latest_health(account_id)
            if not isinstance(cu, dict) or cu.get("code") != code or cu.get("status") != status.value:
                can_ghi = True
    if tk.status != status:
        doi = await _doi_trang_thai_an_toan(repository, account_id, status, actor_id=actor_id)
        if doi is None:
            return False
    if can_ghi:
        await repository.record_health(
            account_id, status=status, code=code, detail=detail,
        )
    return tk.status != status or can_ghi


async def dong_bo_phien_song(
    repository: Any,
    account_id: Any,
    *,
    own_id: str = "",
) -> bool:
    """
    Đồng bộ trạng thái `active` vào CSDL khi vòng 60s xác nhận phiên đang `connected`.

    Không bao giờ đụng tài khoản `disabled` (người dùng chủ động tạm ngắt — kể cả khi
    vừa bấm Tắt song song nhờ chốt `update_status_tru_khi_da_tat`) và không ghi lặp khi
    tài khoản đã `active` sẵn.
    """
    from agent.omnichannel.accounts.accounts import AccountStatus
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    tk = await repository.get(account_id)
    if tk is None or tk.status in {AccountStatus.DISABLED, AccountStatus.ACTIVE}:
        return False
    doi = await _doi_trang_thai_an_toan(
        repository, account_id, AccountStatus.ACTIVE, actor_id=SYSTEM_ACTOR_ID,
    )
    if doi is None:
        return False
    if own_id and str(getattr(tk, "external_account_id", "") or "").startswith("pending:"):
        bind = getattr(repository, "bind_external_identity", None)
        if bind is not None:
            await bind(account_id, own_id, actor_id=SYSTEM_ACTOR_ID)
    await repository.record_health(
        account_id,
        status=AccountStatus.ACTIVE,
        code="zalo_personal.connected",
        detail={"own_id": own_id},
    )
    from agent import db as _db
    if getattr(_db, "_pool", None) is not None:
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.ket_thuc_kenh_xac_thuc(None, account_id)
    return True


async def bao_phien_hong(
    repository, account_id, ly_do: str, *,
    da_bao_lech: set,
    bao_dong: Callable[..., Awaitable[None]],
    ghi_nhat_ky: Callable[..., Awaitable[None]],
    da_bao_khong_toi: dict | None = None,
    bay_gio: float | None = None,
) -> bool:
    """
    Cập nhật trạng thái thực tế vào CSDL và phát báo động có kiểm soát cho từng loại lỗi.

    Nguyên tắc:
    - Tài khoản đã chủ động tạm ngắt (`disabled`) tuyệt đối không bị ghi đè (chốt kép:
      kiểm sớm và `update_status_tru_khi_da_tat` ở CSDL).
    - Sidecar không tới, mất kết nối mạng, lệch bí mật và lỗi chưa xác định
      đều chuyển sang `degraded` kèm mã phân loại rõ ràng để Dashboard không
      hiển thị xanh giả ("Hoạt động"), NHƯNG không đổi sang `reauth_required`
      và không đòi quét QR; vòng 60s vẫn tiếp tục tự khôi phục.
    - Chỉ lỗi xác thực/hết phiên thực sự (`can_quet_lai`) mới đổi sang
      `reauth_required` và hiển thị yêu cầu Quét QR.
    """
    import time

    from agent.omnichannel.accounts.accounts import AccountStatus
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    tk = await repository.get(account_id)
    if tk is None or tk.status == AccountStatus.DISABLED:
        return False
    ten = getattr(tk, "display_name", None) or str(account_id)
    loai = phan_loai_loi(ly_do)
    ly_do_ngan = str(ly_do)[:200]

    if loai in ("sidecar_khong_toi", "mat_ket_noi_mang", "loi_chua_xac_dinh"):
        ma_suc_khoe = f"zalo_personal.{loai}"
        # Bảo toàn `reauth_required` khi sidecar vẫn chạy nhưng lỗi mạng/chưa xác định tạm thời
        # trong lượt thử lại 30 phút; chỉ chuyển `degraded` nếu sidecar thực sự không tới
        # hoặc tài khoản chưa ở `reauth_required`.
        if tk.status != AccountStatus.REAUTH_REQUIRED or loai == "sidecar_khong_toi":
            await _cap_nhat_suc_khoe_neu_doi(
                repository, tk, account_id,
                status=AccountStatus.DEGRADED,
                code=ma_suc_khoe,
                detail={"ly_do": ly_do_ngan},
                actor_id=SYSTEM_ACTOR_ID,
            )
        nho = da_bao_khong_toi if da_bao_khong_toi is not None else {}
        nay = time.monotonic() if bay_gio is None else bay_gio
        khoa = (account_id, loai)
        truoc = nho.get(khoa)
        if truoc is not None and nay - truoc < BAO_KHONG_TOI_MOI_GIAY:
            return False
        nho[khoa] = nay
        await ghi_nhat_ky(ma_suc_khoe, actor="system", ref_id=account_id, ly_do=ly_do_ngan)
        if loai == "sidecar_khong_toi":
            await bao_dong(
                f"Zalo cá nhân «{ten}»: mất kết nối dịch vụ Sidecar ({ly_do_ngan[:120]}). "
                "Phiên vẫn còn — KHÔNG cần quét QR. Kiểm sidecar: "
                "python -m scripts.integrations.chay_sidecar_zalo",
                tieu_de="Mất kết nối dịch vụ Sidecar Zalo", muc_do="hong",
            )
        elif loai == "mat_ket_noi_mang":
            await bao_dong(
                f"Zalo cá nhân «{ten}»: mất kết nối mạng tới Zalo ({ly_do_ngan[:120]}). "
                "Hệ thống đang tự kết nối lại bằng phiên hiện có — KHÔNG cần quét QR.",
                tieu_de="Zalo cá nhân mất kết nối mạng", muc_do="canh_bao",
            )
        else:
            await bao_dong(
                f"Zalo cá nhân «{ten}»: kết nối gián đoạn do lỗi chưa xác định ({ly_do_ngan[:120]}). "
                "Chưa coi là hết hạn phiên — phiên vẫn được giữ và hệ thống tiếp tục thử lại, "
                "KHÔNG cần quét QR.",
                tieu_de="Zalo cá nhân gián đoạn kết nối", muc_do="canh_bao",
            )
        return True

    if loai == "lech_bi_mat":
        await _cap_nhat_suc_khoe_neu_doi(
            repository, tk, account_id,
            status=AccountStatus.DEGRADED,
            code="zalo_personal.lech_bi_mat_sidecar",
            detail={"ly_do": ly_do_ngan},
            actor_id=SYSTEM_ACTOR_ID,
        )
        if account_id in da_bao_lech:
            return False
        da_bao_lech.add(account_id)
        await ghi_nhat_ky(
            "zalo_personal.lech_bi_mat_sidecar",
            actor="system", ref_id=account_id, ly_do=ly_do_ngan,
        )
        await bao_dong(
            f"Zalo cá nhân «{ten}»: sidecar chạy với bí mật khác .env — khởi động lại "
            "sidecar (python -m scripts.integrations.chay_sidecar_zalo), KHÔNG cần quét QR.",
            tieu_de="Zalo cá nhân cần xử lý", muc_do="hong",
        )
        return True

    # Chỉ còn nhánh `can_quet_lai`: đã có bằng chứng xác thực phiên hết hạn / thiếu phiên.
    if tk.status == AccountStatus.REAUTH_REQUIRED:
        return False
    doi = await _doi_trang_thai_an_toan(
        repository, account_id, AccountStatus.REAUTH_REQUIRED, actor_id=SYSTEM_ACTOR_ID,
    )
    if doi is None:
        return False
    await repository.record_health(
        account_id, status=AccountStatus.REAUTH_REQUIRED,
        code="zalo_personal.can_quet_lai", detail={"ly_do": ly_do_ngan},
    )
    from agent import db as _db
    if getattr(_db, "_pool", None) is not None:
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.bao_kenh_can_xac_thuc(
            account_id,
            ten_tai_khoan=ten,
            kenh="zalo_personal",
            ly_do=f"Zalo cá nhân «{ten}» cần xác thực lại phiên đăng nhập — quét lại mã QR.",
        )
    await ghi_nhat_ky(
        "zalo_personal.can_quet_lai",
        actor="system", ref_id=account_id, ly_do=ly_do_ngan,
    )
    await bao_dong(
        f"Zalo cá nhân «{ten}» đã hết hiệu lực phiên đăng nhập — tin khách KHÔNG vào và "
        "KHÔNG gửi được. Vào dashboard → Kết nối → Quét QR lại.",
        tieu_de="Zalo cá nhân cần xác thực lại", muc_do="hong",
    )
    return True


async def khoi_phuc_phien_dut(
    account_ids: Sequence[Any] | Iterable[Any],
    mo_adapter: Callable[[Any], Awaitable[tuple[Any, dict]]],
    *,
    canh_bao: Callable[[Any, str], Any] = lambda _account, _ly_do: None,
) -> dict[str, list]:
    """
    Duyệt các tài khoản, kiểm tra trạng thái thật trên Sidecar và khôi phục cái nào đang đứt.

    `mo_adapter(account_id)` trả `(adapter, credentials)`.
    `canh_bao(account_id, ly_do)` được gọi kèm tiền tố phân loại để tầng trên
    cập nhật đúng trạng thái CSDL/Dashboard và gửi cảnh báo phù hợp.
    """
    dang_song: list = []
    da_khoi_phuc: list = []
    can_quet_lai: list = []
    lech_bi_mat: list = []
    sidecar_khong_toi: list = []
    mat_ket_noi_mang: list = []
    loi_chua_xac_dinh: list = []

    for account_id in account_ids:
        adapter = None
        buoc = "status"
        try:
            adapter, credentials = await mo_adapter(account_id)
            du_lieu_tt = await adapter.status()
            trang_thai = str((du_lieu_tt or {}).get("status") or "")
            if trang_thai in CON_SONG:
                dang_song.append((account_id, str((du_lieu_tt or {}).get("own_id") or "")))
                continue

            session = (credentials or {}).get("session")
            if not isinstance(session, dict) or not session:
                # Chưa từng quét QR, hoặc session đã bị xoá. Máy không dựng
                # lại được — chỉ người cầm điện thoại mới làm được.
                can_quet_lai.append(account_id)
                canh_bao(account_id, "chưa có session đã lưu, cần quét QR lại")
                continue

            buoc = "restore"
            ket_qua_kp = await adapter.restore_session(session)
            da_khoi_phuc.append(account_id)
            dang_song.append((account_id, str((ket_qua_kp or {}).get("own_id") or "")))
        except Exception as exc:  # noqa: BLE001
            # Một tài khoản hỏng KHÔNG được kéo cả cụm: nhiều tài khoản Zalo
            # dùng chung một sidecar, và cụm chết vì một cái là mất tất.
            ly_do = f"{type(exc).__name__}: {exc}"[:200]
            loai = phan_loai_loi(ly_do, buoc=buoc)
            if loai == "lech_bi_mat":
                lech_bi_mat.append(account_id)
                canh_bao(
                    account_id,
                    f"{DAU_LECH_BI_MAT}: sidecar đang chạy với "
                    f"ZALO_SIDECAR_SECRET khác .env của ứng dụng. Khởi động "
                    f"lại sidecar: python -m scripts.integrations.chay_sidecar_zalo "
                    f"({ly_do})"[:200],
                )
            elif loai == "sidecar_khong_toi":
                sidecar_khong_toi.append(account_id)
                canh_bao(account_id, f"{DAU_SIDECAR_KHONG_TOI}: {ly_do}"[:200])
            elif loai == "mat_ket_noi_mang":
                mat_ket_noi_mang.append(account_id)
                canh_bao(account_id, f"{DAU_MAT_KET_NOI_MANG}: {ly_do}"[:200])
            elif loai == "can_quet_lai":
                can_quet_lai.append(account_id)
                canh_bao(account_id, ly_do)
            else:
                loi_chua_xac_dinh.append(account_id)
                canh_bao(account_id, f"{DAU_LOI_CHUA_XAC_DINH}: {ly_do}"[:200])
        finally:
            if adapter is not None:
                try:
                    await adapter.aclose()
                except Exception:  # noqa: BLE001 — dọn dẹp không được làm hỏng vòng
                    pass

    return {
        "dang_song": dang_song,
        "da_khoi_phuc": da_khoi_phuc,
        "can_quet_lai": can_quet_lai,
        "lech_bi_mat": lech_bi_mat,
        "sidecar_khong_toi": sidecar_khong_toi,
        "mat_ket_noi_mang": mat_ket_noi_mang,
        "loi_chua_xac_dinh": loi_chua_xac_dinh,
    }

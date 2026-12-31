"""API quản trị nhiều tài khoản trên từng kênh native."""
from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from agent.goi_cuoc import VuotHanMuc
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from agent import db
from agent.config import settings
from agent.channels.zalo_personal import ZaloPersonalAdapter
from agent.channels.kiem_hinh_dang import HinhDangSai
from agent.channels.kiem_hinh_dang import kiem as kiem_hinh_dang
from agent.security.xac_thuc import duoc_phep
from agent.omnichannel.accounts.credential_loader import VaultCredentialLoader
from agent.omnichannel.accounts.account_verification import NativeConnectionVerifier, NativeVerificationAdapterFactory
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
from agent.omnichannel.accounts.account_service import AccountActor, AccountAlreadyExists, AccountDisabled, AccountNotFound, ChannelAccountService, CreateAccountCommand
from agent.omnichannel.accounts.accounts import Channel
from agent.omnichannel.accounts.bi_mat_may_chu import ThieuBiMatMayChu, bo_sung_bi_mat_may_chu
from agent.security.credential_vault import (
    CredentialVault,
    InvalidMasterKeyConfiguration,
    parse_master_keys,
)

from agent.api.phu_thuoc import can_quyen
from agent.omnichannel.accounts.truy_van_tai_khoan import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    _BANG_GIU,
    _dang_giu,
    _tai_du_lieu_suc_khoe_kenh,
)
from agent.omnichannel.accounts.truy_van_tai_khoan import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    lay_kenh_can_xac_thuc,
)


router = APIRouter(prefix="/api/channel-accounts", tags=["channel-accounts"])


class CreateChannelAccountIn(BaseModel):
    channel: Channel
    display_name: str = Field(min_length=1, max_length=120)
    external_account_id: str | None = Field(default=None, max_length=240)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] | None = None


class RotateCredentialsIn(BaseModel):
    credentials: dict[str, Any]
    # Dán lại MỘT khoá (access token WhatsApp hết hạn) mà không phải nhập lại cả
    # bộ. Mặc định vẫn là thay cả bộ: đường "nhập lại từ đầu" phải xoá được khoá
    # cũ, không thì một khoá đã lộ sống mãi trong kho.
    giu_phan_con_lai: bool = False


# Một nhãn của tên miền: chữ/số/gạch, không mở hay đóng bằng gạch. Tên miền
# tiếng Việt tới đây đã ở dạng punycode (`xn--…`) vì trình duyệt gửi Origin như vậy.
_NHAN_TEN_MIEN = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def _loi_goc_website(goc: Any) -> str | None:
    """Vì sao `goc` không thể là Origin của một website; None khi dùng được."""
    if not isinstance(goc, str) or not goc.strip():
        return "trống"
    try:
        u = urlsplit(goc.strip())
        may = (u.hostname or "").lower()
        _ = u.port          # cổng không phải số thì ném ValueError ngay ở đây
    except ValueError:
        return "không đọc được"
    if u.scheme not in ("http", "https"):
        return "phải bắt đầu bằng https:// (hoặc http:// khi thử nội bộ)"
    if u.path not in ("", "/") or u.query or u.fragment or u.username or u.password:
        return "chỉ gồm tên miền, không kèm đường dẫn hay tham số"
    if may == "localhost":
        return None
    try:
        ipaddress.ip_address(may)
        return None
    except ValueError:
        pass
    nhan = may.split(".")
    # Một nhãn duy nhất ("khongcothat") không phải tên miền công khai nào; đuôi
    # toàn số là địa chỉ IP gõ thiếu.
    if len(nhan) < 2 or nhan[-1].isdigit() or not all(_NHAN_TEN_MIEN.match(n) for n in nhan):
        return "không phải tên miền (ví dụ đúng: https://tencuahang.vn)"
    return None


# Adapter đọc mấy khoá này từ credential để ghim máy giả lúc thử (có test giữ).
# Chúng KHÔNG được đi vào qua API: người có quyền nối kênh sẽ trỏ adapter sang
# máy của mình, và lần gọi kế tiếp mang theo access token; lượt làm mới Zalo OA
# còn mang BÍ MẬT ỨNG DỤNG trong header `secret_key` — với ứng dụng dùng chung
# qua cổng nền tảng, đó là bí mật của mọi cửa hàng. Đích do máy chủ quyết.
_KHOA_DIA_CHI_DICH = frozenset({"api_base", "oauth_url", "sidecar_url"})


def _tu_choi_dia_chi_dich(credentials: dict[str, Any] | None) -> None:
    la = sorted(_KHOA_DIA_CHI_DICH & {str(k) for k in (credentials or {})})
    if la:
        raise HTTPException(
            422, f"Không nhận {', '.join(la)} trong thông tin kết nối: địa chỉ của nền tảng do "
                 "máy chủ quyết, không nhập từ màn Kết nối.")


def _kiem_goc_webchat(channel: Channel, credentials: dict[str, Any] | None) -> None:
    """
    Kênh web chỉ mở khung chat trên ĐÚNG những website khai trong `allowed_origins`.

    Nhận một chuỗi rác ("thu khong co that !!") là tạo ra kênh "Hoạt động" màu
    xanh mà không trình duyệt nào gửi được Origin khớp: khung chat không bao
    giờ mở và không dòng nào báo (xanh giả, bấm thật 25.12.2026). Giao diện
    cũng kiểm, nhưng chốt phải ở đây — API còn được gọi bằng script.

    Chỉ kiểm khi khoá ấy CÓ trong yêu cầu: tài khoản web tạo chưa kèm khoá vẫn
    hợp lệ (nó ở trạng thái chờ cho tới khi có khoá).
    """
    if channel is not Channel.WEBCHAT or not credentials or "allowed_origins" not in credentials:
        return
    ds = credentials["allowed_origins"]
    ds = [ds] if isinstance(ds, str) else ds
    if not isinstance(ds, list) or not ds:
        raise HTTPException(422, "Kênh web cần ít nhất một địa chỉ website được phép mở khung chat.")
    for goc in ds:
        loi = _loi_goc_website(goc)
        if loi:
            raise HTTPException(
                422, f"Địa chỉ website {str(goc)[:80]!r} không dùng được: {loi}.")


def get_account_repository() -> PostgresAccountRepository:
    return PostgresAccountRepository()


def get_account_service(
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> ChannelAccountService:
    try:
        keys = parse_master_keys(settings.credential_master_keys)
        vault = CredentialVault(
            keys,
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Kho bí mật của tài khoản kênh chưa được cấu hình an toàn",
        ) from exc
    return ChannelAccountService(repository, vault)


def get_connection_verifier(
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> NativeConnectionVerifier:
    try:
        vault = CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration as exc:
        raise HTTPException(503, "Kho credential native chưa sẵn sàng") from exc
    loader = VaultCredentialLoader(repository, vault)
    return NativeConnectionVerifier(
        repository,
        NativeVerificationAdapterFactory(loader),
    )


def _loader(repository: PostgresAccountRepository) -> VaultCredentialLoader:
    """Mở vault. Lỗi cấu hình khoá thì nói rõ, đừng để 500 trắng."""
    try:
        vault = CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration as exc:
        raise HTTPException(503, "Kho credential native chưa sẵn sàng") from exc
    return VaultCredentialLoader(repository, vault)


def _actor(user: dict) -> AccountActor:
    return AccountActor(user_id=UUID(str(user["id"])),
                        quyen=frozenset(user.get("quyen", ())))


async def _lich_su(
    user: dict, account: Any, hanh_dong: str, truong: str, *, conn: Any = None
) -> bool:
    """Một dòng "ai đổi gì" cho màn Kết nối & Tích hợp — TÊN trường, không giá trị."""
    from agent import ket_noi_tich_hop

    kenh = getattr(account, "channel", "")
    return await ket_noi_tich_hop.ghi_lich_su(
        dich_vu=str(getattr(kenh, "value", kenh) or "kenh"), truong=truong,
        hanh_dong=hanh_dong, sua_boi=str(user.get("ten_dang_nhap") or "?"),
        bi_mat=hanh_dong == "doi_credential", account_id=getattr(account, "id", None),
        doi_tuong=getattr(account, "display_name", None), conn=conn)


def _raise_public(exc: Exception) -> None:
    if isinstance(exc, AccountNotFound):
        raise HTTPException(404, str(exc)) from exc
    # Lời gốc + CÁCH SỬA (UX-20-05): "tài khoản kênh này đã tồn tại" một mình
    # không nói người dùng phải đi đâu tiếp — tạo lại lần nữa cũng 409.
    from agent.omnichannel.accounts.giai_thich_loi_kenh import cau_loi

    if isinstance(exc, AccountAlreadyExists):
        raise HTTPException(409, cau_loi("AccountAlreadyExists", str(exc))) from exc
    if isinstance(exc, AccountDisabled):
        raise HTTPException(409, cau_loi("AccountDisabled", str(exc))) from exc
    if isinstance(exc, VuotHanMuc):
        # 402: yêu cầu hợp lệ, chỉ là gói không cho — nói rõ để nâng gói.
        raise HTTPException(402, str(exc)) from exc
    raise exc


@router.get("")
async def list_accounts(
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> list[dict[str, Any]]:
    accounts = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )

    # LÝ DO HỎNG PHẢI NẰM LẠI TRÊN THẺ, KHÔNG CHỈ CHỚP QUA TOAST.
    #
    # Trước đây API chỉ trả `status`, nên thẻ hiện "Gián đoạn" trống rỗng.
    # Người vận hành mở dashboard sáng hôm sau thấy một chữ vàng và không có
    # cách nào biết vì sao — toast báo lý do đã biến mất từ tối qua.
    #
    # MỘT truy vấn cho TẤT CẢ tài khoản, không phải một truy vấn mỗi thẻ:
    # 29 tài khoản là 29 lượt hỏi CSDL mỗi lần mở màn Kết nối.
    from agent.omnichannel.accounts import giai_thich_loi_kenh as gtl

    ly_do: dict[str, str] = {}
    kenh_cua = {str(a.id): a.channel.value for a in accounts}
    ids = [a.id for a in accounts if str(a.status) != "active"]
    if ids:
        try:
            rows = await db.fetch(
                """
                SELECT DISTINCT ON (account_id) account_id, code, detail
                FROM account_health_events
                WHERE account_id = ANY($1) AND status <> 'active'
                ORDER BY account_id, observed_at DESC
                """,
                ids,
            )
            for r in rows:
                ct = r["detail"] or {}
                if isinstance(ct, str):
                    import json as _json

                    try:
                        ct = _json.loads(ct)
                    except ValueError:
                        ct = {}
                # Adapter không kèm lời nào thì chỉ còn mã (`provider.
                # unauthorized`) — dịch nó, đừng in mã lên dòng tài khoản.
                dich = gtl.tra(r["code"], kenh=kenh_cua.get(str(r["account_id"]), ""))
                ly_do[str(r["account_id"])] = str(
                    (ct or {}).get("ly_do") or (dich.tieu_de if dich else r["code"]) or ""
                )[:200]
        except Exception:  # noqa: BLE001
            # Bảng chưa migrate hoặc CSDL nấc: thẻ mất phần lý do, nhưng màn
            # Kết nối vẫn hiện được. Mất một dòng phụ tốt hơn mất cả màn.
            ly_do = {}

    # TRẠNG THÁI AGENT THEO KÊNH — cùng lý lẽ với lý do hỏng ở trên.
    #
    # Một kênh đang tắt agent mà thẻ không hiện gì thì "vì sao kênh này
    # agent không trả lời" là câu hỏi không có chỗ nào trả lời: người ta sẽ
    # đi kiểm token, kiểm sidecar, kiểm mạng, và không ai nghĩ tới một ô
    # tick đã bấm từ tuần trước.
    #
    # Cũng MỘT truy vấn cho tất cả.
    agent_tt: dict[str, dict] = {}
    if accounts:
        try:
            for r in await db.fetch(
                "SELECT id, agent_bat, agent_tat_ly_do, agent_ho_so_id "
                "FROM channel_accounts WHERE id = ANY($1)",
                [a.id for a in accounts],
            ):
                agent_tt[str(r["id"])] = {
                    "agent_bat": r["agent_bat"],
                    "agent_tat_ly_do": r["agent_tat_ly_do"],
                    "agent_ho_so_id": (str(r["agent_ho_so_id"])
                                       if r["agent_ho_so_id"] else None),
                }
        except Exception:  # noqa: BLE001
            # Chưa migrate: thẻ mất phần này, màn Kết nối vẫn hiện được.
            agent_tt = {}

    ra = []
    for account in accounts:
        cong_khai = account.to_public(
            has_credentials=await repository.has_credentials(account.id)
        )
        if ly_do.get(str(account.id)):
            cong_khai["ly_do_hong"] = ly_do[str(account.id)]
        cong_khai.update(agent_tt.get(str(account.id), {}))
        ra.append(cong_khai)
    return ra


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_account(
    body: CreateChannelAccountIn,
    user: dict = Depends(can_quyen("kenh.sua")),
    service: ChannelAccountService = Depends(get_account_service),
) -> dict[str, Any]:
    if body.channel.value.startswith("legacy_") or body.channel in {
        Channel.LEGACY_ZALOCRM,
        Channel.LEGACY_CHATWOOT,
        Channel.LEGACY_MESSENGER,
    }:
        raise HTTPException(422, "Không thể tạo mới kết nối legacy")
    # Phần credential thuộc về MÁY CHỦ do máy chủ điền, người dùng không
    # phải đi chép từ `.env`. Xem agent/omnichannel/accounts/bi_mat_may_chu.py
    # Bắt lỗi DÁN NHẦM Ô ngay tại đây, khi người dùng còn đang nhìn form.
    # Để tới lúc gọi provider thì thông điệp là 'Invalid secret key' —
    # đúng, nhưng không nói được rằng họ dán nhầm ô nào.
    _tu_choi_dia_chi_dich(body.credentials)
    try:
        kiem_hinh_dang(body.channel.value, body.credentials)
    except HinhDangSai as exc:
        raise HTTPException(422, str(exc)) from exc
    _kiem_goc_webchat(body.channel, body.credentials)

    try:
        credentials = bo_sung_bi_mat_may_chu(body.channel, body.credentials)
    except ThieuBiMatMayChu as exc:
        raise HTTPException(503, str(exc)) from exc

    try:
        account = await service.create_account(
            CreateAccountCommand(
                channel=body.channel,
                display_name=body.display_name,
                external_account_id=body.external_account_id,
                capabilities=body.capabilities,
                metadata=body.metadata,
                credentials=credentials or None,
            ),
            actor=_actor(user),
        )
    except (AccountAlreadyExists, AccountDisabled, AccountNotFound, VuotHanMuc) as exc:
        _raise_public(exc)
    await _lich_su(user, account, "tao", "tai_khoan")
    return account.to_public(has_credentials=bool(credentials))


@router.get("/suc-khoe-tong")
async def suc_khoe_tong(
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Màn "Kết nối kênh": điều kiện chung + mỗi kênh một dòng xanh/vàng/đỏ.

    ĐẶT TRƯỚC `/{account_id}`: FastAPI khớp route theo thứ tự khai báo, và
    "suc-khoe-tong" lọt vào `/{account_id}` thì thành 422 "không phải UUID".

    Không gọi mạng: luật nằm ở `agent/omnichannel/accounts/suc_khoe_kenh.py`, số ngày
    còn lại của token lấy từ sự kiện vòng canh token đã ghi. Ba truy vấn cho
    MỌI tài khoản, không phải ba truy vấn mỗi thẻ.
    """
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    accounts = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )
    ly_do, ma_loi, tin_vao, token = await _tai_du_lieu_suc_khoe_kenh(accounts, can_tin_vao=True)

    kenh = [
        _dong_suc_khoe(a, ly_do=ly_do.get(str(a.id)), ma_loi=ma_loi.get(str(a.id), ""),
                       tin_vao=tin_vao.get(str(a.id)), token=token.get(str(a.id)))
        for a in accounts
    ]
    thu_tu = {skk.DO: 0, skk.VANG: 1, skk.XANH: 2, skk.TAT: 3}
    kenh.sort(key=lambda k: (thu_tu.get(str(k["muc"]), 9), str(k["channel"]),
                             str(k["display_name"])))
    return {
        **await _dieu_kien_nen_tang(kenh),
        "kenh": kenh,
        "dem": {m: sum(1 for k in kenh if k["muc"] == m)
                for m in (skk.DO, skk.VANG, skk.XANH, skk.TAT)},
        "dem_trang_thai": {t: sum(1 for k in kenh if k["trang_thai"] == t)
                           for t in skk.NHAN_TRANG_THAI_KET_NOI},
        "nhan_trang_thai": dict(skk.NHAN_TRANG_THAI_KET_NOI),
    }


def _dong_suc_khoe(a: Any, *, ly_do: str | None, ma_loi: str, tin_vao: Any,
                   token: dict[str, Any] | None) -> dict[str, Any]:
    """Một dòng của `suc_khoe_tong`: trạng thái, việc cần làm, nút, lời giải thích."""
    from agent.omnichannel.accounts import giai_thich_loi_kenh as gtl
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    d = skk.danh_gia(
        channel=a.channel.value, status=a.status.value, ly_do_hong=ly_do,
        tin_vao_gan_nhat=tin_vao, token=token, ma_loi=ma_loi)
    ngay = (token or {}).get("ngay_con_lai")
    tt = skk.trang_thai_ket_noi(status=a.status.value, muc=d.muc, hanh_dong=d.hanh_dong)
    # Mã để GIẢI THÍCH: chỉ khi không hoạt động bình thường. Tài khoản đang
    # chạy mà vẫn kèm lỗi cũ của tuần trước là báo động giả.
    # active mà hỏng chỉ có thể do quyền Meta -> mã của vòng canh token.
    ma_token = str((token or {}).get("kind") or "") if a.status.value == "active" else ""
    ma = ""
    if tt in (skk.LOI, skk.CAN_XAC_THUC, skk.CHUA_KET_NOI):
        ma = ma_token or ma_loi or a.status.value
    elif tt == skk.HOAT_DONG and d.muc == skk.VANG:
        ma = ma_token
    return {
        "id": str(a.id), "channel": a.channel.value, "display_name": a.display_name,
        "status": a.status.value, "muc": d.muc, "viec": d.viec,
        "hanh_dong": d.hanh_dong,
        "trang_thai": tt, "nhan_trang_thai": d.nhan_trang_thai or skk.NHAN_TRANG_THAI_KET_NOI[tt],
        # Hoạt động nhưng cần để ý (token sắp hết, chưa thấy tin nào về).
        "canh_bao": tt == skk.HOAT_DONG and d.muc == skk.VANG,
        "giai_thich": gtl.giai_thich(ma, kenh=a.channel.value, ly_do=ly_do),
        "tin_vao_gan_nhat": tin_vao.isoformat() if tin_vao else None,
        "token_con_ngay": round(float(ngay), 1) if ngay is not None else None,
    }


# Kênh nối bằng ĐĂNG NHẬP: máy chủ từ chối bắt đầu khi địa chỉ công khai không
# phải HTTPS (`oauth_meta._goc_cong_khai`, `oauth_zalo_oa._goc_cong_khai`) —
# kể cả khi qua cổng nền tảng, vì cổng vẫn phải đưa trình duyệt về cửa hàng.
_KENH_DANG_NHAP = ["facebook", "instagram", "zalo_oa"]


def _dk_ung_dung_meta(*, loi: str | None, co: bool, qua_cong: bool, kiem: str) -> dict[str, Any]:
    """
    Điều kiện "Ứng dụng Meta". XANH chỉ khi Meta ĐÃ xác nhận cặp App ID / Secret.

    Bản trước xanh ngay khi hai ô có chữ: lưu ba mục bịa là đầu mục hiện "3/3
    sẵn sàng" (xanh giả, bấm thật 25.12.2026). Meta có phép kiểm chỉ đọc, nên
    "sẵn sàng" phải dựa vào kết quả của nó. Chưa kiểm KHÔNG chặn đăng nhập:
    lần kiểm hỏng có thể chỉ vì mạng.
    """
    from agent import ket_noi_tich_hop as kn
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    ten = "Ứng dụng Meta (Facebook, Instagram)"
    if loi:
        return {"ten": ten, "muc": skk.DO, "viec": f"Lỗi đọc/giải mã CSDL: {loi}", "chan": []}
    if not co:
        return {"ten": ten, "muc": skk.VANG, "chan": [],
                "viec": "Chưa cấu hình ứng dụng Meta (App ID / App Secret) trong Thiết lập nền tảng "
                        "hoặc .env — nút đăng nhập Facebook chưa dùng được."}
    if qua_cong:
        return {"ten": ten, "muc": skk.XANH, "chan": [],
                "viec": "Dùng ứng dụng của nhà cung cấp dịch vụ — chỉ cần đăng nhập Facebook."}
    if kiem == kn.THANH_CONG:
        return {"ten": ten, "muc": skk.XANH, "chan": [],
                "viec": "Meta đã xác nhận ứng dụng — có thể nối Trang bằng đăng nhập Facebook."}
    if kiem == kn.LOI:
        return {"ten": ten, "muc": skk.DO, "nhan": "Cần kiểm tra", "chan": [],
                "viec": "Lần kiểm gần nhất Meta KHÔNG nhận App ID / App Secret này — sửa lại trong "
                        "Thiết lập nền tảng rồi bấm Kiểm tra ứng dụng."}
    return {"ten": ten, "muc": skk.VANG, "nhan": "Chưa kiểm tra", "chan": [],
            "viec": "Đã nhập App ID / App Secret nhưng CHƯA kiểm với Meta — mở Thiết lập nền tảng, "
                    "bấm Kiểm tra ứng dụng. Nút đăng nhập Facebook vẫn bấm được."}


def _dk_ung_dung_zalo_oa(*, loi: str | None, co: bool, qua_cong: bool, da_noi: bool) -> dict[str, Any]:
    """
    Điều kiện "Ứng dụng Zalo OA". Zalo KHÔNG có phép kiểm Secret Key trước khi
    cấp quyền, nên chỉ một OA đang chạy mới chứng minh được cặp khoá đúng —
    trước đó là "chờ cấp quyền", không phải "sẵn sàng".
    """
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    ten = "Ứng dụng Zalo OA"
    if loi:
        return {"ten": ten, "muc": skk.DO, "viec": f"Lỗi đọc/giải mã CSDL: {loi}", "chan": []}
    if not co:
        return {"ten": ten, "muc": skk.VANG, "chan": [],
                "viec": "Chưa cấu hình ứng dụng Zalo OA (App ID / Secret Key) trong Thiết lập nền tảng "
                        "hoặc .env — nút cấp quyền Zalo OA chưa dùng được."}
    if qua_cong:
        return {"ten": ten, "muc": skk.XANH, "chan": [],
                "viec": "Dùng ứng dụng của nhà cung cấp dịch vụ — chỉ cần cấp quyền Zalo OA."}
    if da_noi:
        return {"ten": ten, "muc": skk.XANH, "chan": [],
                "viec": "Đã nối OA bằng ứng dụng này — nối thêm OA bằng cấp quyền Zalo."}
    return {"ten": ten, "muc": skk.VANG, "nhan": "Chờ cấp quyền", "chan": [],
            "viec": "Đã nhập App ID / Secret Key. Zalo chỉ xác nhận chúng khi cấp quyền OA — bấm "
                    "+ Thêm tài khoản → Zalo OA để biết chắc."}


def _dk_sidecar_zalo() -> dict[str, Any]:
    """
    Zalo cá nhân cần bí mật của MÁY CHỦ để nói chuyện với sidecar.

    Cấu hình xuất xưởng để trống nó. Không khai ở đây thì Zalo cá nhân vẫn nằm
    trong nhóm "Nối ngay": người dùng điền xong, gửi, sáu giây sau mới nhận
    503. Hỏi đúng hàm mà đường tạo tài khoản dùng, để hai nơi không lệch nhau.
    """
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    ten = "Bí mật sidecar Zalo cá nhân"
    try:
        bo_sung_bi_mat_may_chu(Channel.ZALO_PERSONAL, {})
    except ThieuBiMatMayChu as exc:
        # `sua_o`: việc này KHÔNG sửa được từ dashboard. Trình nối kênh đọc nó
        # để khỏi đẩy người dùng tới "Thiết lập nền tảng", nơi không có ô nào cho nó.
        return {"ten": ten, "muc": skk.VANG, "chan": ["zalo_personal"], "sua_o": "may_chu",
                "viec": f"{exc} — việc của người quản trị máy chủ; xong thì khởi động lại ứng "
                        "dụng và bật sidecar: python -m scripts.integrations.chay_sidecar_zalo. "
                        "Chưa có thì CHƯA nối được Zalo cá nhân."}
    return {"ten": ten, "muc": skk.XANH, "chan": [],
            "viec": "Máy chủ đã có bí mật để gọi sidecar. Sidecar là tiến trình riêng — đang chạy "
                    "hay không xem ở dòng tài khoản Zalo cá nhân."}


async def _dieu_kien_nen_tang(kenh: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Điều kiện chung của màn Kết nối, và kênh nào CHẮC CHẮN chưa nối được vì nó.

    `chan` do MÁY CHỦ khai, giao diện chỉ đọc: máy chủ là nơi sẽ từ chối, nên
    nó là nơi biết chắc. Giao diện tự đoán thì hai nơi lệch nhau — đã xảy ra:
    thiếu HTTPS chỉ hiện là "Lưu ý" trong khi máy chủ luôn trả 503.
    """
    from agent import cau_hinh_dong
    from agent import ket_noi_tich_hop as kn
    from agent.omnichannel.accounts import cong_nen_tang
    from agent.omnichannel.accounts import suc_khoe_kenh as skk

    await cau_hinh_dong.dong_bo(nem_loi=False)

    loi_url = cau_hinh_dong.loi_doc("PUBLIC_BASE_URL")
    if loi_url:
        dc = skk.DongKenh(skk.DO, f"Lỗi đọc/giải mã CSDL cho PUBLIC_BASE_URL: {loi_url}", "")
    else:
        dc = skk.danh_gia_dia_chi_cong_khai(cau_hinh_dong.lay("PUBLIC_BASE_URL"))
    dk_dia_chi: dict[str, Any] = {"ten": "Địa chỉ công khai", "muc": dc.muc, "viec": dc.viec, "chan": []}
    if dc.muc == skk.DO:
        dk_dia_chi["chan"] = list(_KENH_DANG_NHAP)
        dk_dia_chi["ly_do_chan"] = dc.viec if loi_url else (
            "Facebook và Zalo chỉ cho đăng nhập quay về một địa chỉ HTTPS công khai — khai Địa "
            "chỉ công khai (HTTPS) trong Thiết lập nền tảng trước.")

    loi_meta = cau_hinh_dong.loi_doc("META_APP_ID") or cau_hinh_dong.loi_doc("META_APP_SECRET")
    meta_id = "" if loi_meta else (cau_hinh_dong.lay("META_APP_ID") or settings.messenger_app_id)
    meta_secret = "" if loi_meta else (cau_hinh_dong.lay("META_APP_SECRET") or settings.messenger_app_secret)
    co_meta = bool(not loi_meta and meta_id and meta_secret)
    qua_meta = co_meta and cong_nen_tang.dung_cho("meta")

    loi_zalo = cau_hinh_dong.loi_doc("ZALO_OA_APP_ID") or cau_hinh_dong.loi_doc("ZALO_OA_SECRET_KEY")
    co_zalo = bool(
        not loi_zalo
        and cau_hinh_dong.lay("ZALO_OA_APP_ID")
        and cau_hinh_dong.lay("ZALO_OA_SECRET_KEY")
    )
    qua_zalo = co_zalo and cong_nen_tang.dung_cho("zalo-oa")

    # Một truy vấn nhỏ, và chỉ khi có ứng dụng RIÊNG để mà kiểm.
    kiem_meta = ""
    if co_meta and not qua_meta:
        kiem_meta = kn.trang_thai("ung_dung_meta", (await kn.doc_ket_qua_kiem()).get("ung_dung_meta"))

    dieu_kien = [
        dk_dia_chi,
        _dk_ung_dung_meta(loi=loi_meta, co=co_meta, qua_cong=qua_meta, kiem=kiem_meta),
        _dk_ung_dung_zalo_oa(
            loi=loi_zalo, co=co_zalo, qua_cong=qua_zalo,
            da_noi=any(k["channel"] == "zalo_oa" and k["status"] == "active" for k in kenh)),
        _dk_sidecar_zalo(),
    ]
    # Qua cổng nền tảng thì "đã nối" chưa đủ: tuyến chưa khai được là tin khách
    # dừng ở cổng. Đưa nó lên cùng bảng điều kiện để có người nhìn thấy.
    dk_cong = cong_nen_tang.dieu_kien()
    if dk_cong is not None:
        dieu_kien.append(dk_cong)
    return {
        "dieu_kien": dieu_kien,
        "dang_nhap": {"meta": co_meta, "zalo_oa": co_zalo},
        # Kênh dùng ứng dụng của nhà cung cấp dịch vụ: màn nối kênh xếp nó vào
        # nhóm "Nối ngay" và thôi dặn chủ cửa hàng tự tạo ứng dụng.
        "qua_cong": {"meta": qua_meta, "zalo_oa": qua_zalo},
        "dia_chi_cong_khai": "" if loi_url else (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/"),
    }


@router.get("/{account_id}")
async def get_account(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    allowed = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )
    account = next((item for item in allowed if item.id == account_id), None)
    if account is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")
    cong_khai = account.to_public(
        has_credentials=await repository.has_credentials(account.id)
    )
    # Cùng ba trường agent mà DANH SÁCH đã trả. Danh sách có, chi tiết
    # không, là hai câu trả lời khác nhau cho cùng một câu hỏi — và người
    # gọi chi tiết sẽ tưởng kênh chưa gán hồ sơ nào. Bộ nghiệm thu bắt được.
    r = await db.fetchrow(
        "SELECT agent_bat, agent_tat_ly_do, agent_ho_so_id "
        "FROM channel_accounts WHERE id = $1", account.id)
    if r is not None:
        cong_khai["agent_bat"] = r["agent_bat"]
        cong_khai["agent_tat_ly_do"] = r["agent_tat_ly_do"]
        cong_khai["agent_ho_so_id"] = (str(r["agent_ho_so_id"])
                                       if r["agent_ho_so_id"] else None)
    return cong_khai


@router.put("/{account_id}/credentials", status_code=status.HTTP_204_NO_CONTENT)
async def rotate_credentials(
    account_id: UUID,
    body: RotateCredentialsIn,
    user: dict = Depends(can_quyen("kenh.sua")),
    service: ChannelAccountService = Depends(get_account_service),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> Response:
    # Đổi credential mà KHÔNG bổ sung lại phần của máy chủ là ghi đè một
    # secret đang đúng bằng chuỗi rỗng: tài khoản vẫn xanh trên dashboard,
    # chỉ có sidecar là im lặng từ chối mọi lệnh kể từ đó.
    account = await repository.get(account_id)
    if account is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")

    # Đường này QUAN TRỌNG HƠN đường tạo mới: nó chính là đường người ta
    # dùng để SỬA một credential dán nhầm. Không kiểm ở đây thì họ sửa,
    # dán nhầm y hệt lần nữa, và lại nhận đúng một thông điệp vô nghĩa.
    _tu_choi_dia_chi_dich(body.credentials)
    try:
        kiem_hinh_dang(account.channel.value, body.credentials)
    except HinhDangSai as exc:
        raise HTTPException(422, str(exc)) from exc
    _kiem_goc_webchat(account.channel, body.credentials)

    moi = body.credentials
    if body.giu_phan_con_lai:
        # Lưu là THAY cả bộ. Dán lại mỗi access token WhatsApp mà không giữ
        # phần còn lại là xoá App secret và verify token: webhook của Meta từ
        # đó sai chữ ký, tin khách bị từ chối im lặng trong khi tài khoản vừa
        # chuyển xanh. Ô để trống = giữ giá trị đang lưu.
        cu = await _loader(repository).load(account_id) or {}
        # Bỏ cả địa chỉ đích ĐÃ LƯU từ trước khi có chốt trên: giữ nó lại là
        # gộp một khoá mới vào đúng cái đích không ai còn kiểm.
        cu = {k: v for k, v in cu.items() if k not in _KHOA_DIA_CHI_DICH}
        moi = {**cu, **{k: v for k, v in body.credentials.items() if v not in (None, "")}}

    try:
        credentials = bo_sung_bi_mat_may_chu(account.channel, moi)
    except ThieuBiMatMayChu as exc:
        raise HTTPException(503, str(exc)) from exc

    try:
        await service.rotate_credentials(
            account_id,
            credentials,
            actor=_actor(user),
        )
    except (AccountNotFound, AccountDisabled) as exc:
        _raise_public(exc)
    # Chỉ TÊN các trường người gửi lên (access_token, app_secret...) — đủ để
    # trả lời "ai đổi token Trang này hôm qua" mà không giữ bản sao nào.
    await _lich_su(user, account, "doi_credential",
                   ",".join(sorted(str(k) for k in body.credentials))[:300] or "credentials")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class AgentBatIn(BaseModel):
    bat: bool
    ly_do: str = Field("", max_length=300)


@router.post("/{account_id}/agent")
async def bat_tat_agent(
    account_id: UUID,
    body: AgentBatIn,
    user: dict = Depends(can_quyen("agent.dieu_khien")),
) -> dict[str, Any]:
    """
    Bật/tắt agent cho MỘT kênh.

    Khác `disable_account`: đó là tắt cả kênh (không nhận tin nữa). Đây chỉ
    tắt phần agent tự trả lời — tin khách vẫn vào, vẫn hiện trên dashboard,
    chỉ là chuyển thẳng cho người.

    Quyền `agent.dieu_khien` chứ không `kenh.sua`: đây là quyết định về việc
    agent có nói với khách hay không, cùng họ với công tắc ngắt toàn cục.

    Tắt mà không ghi lý do thì được, nhưng câu hỏi "vì sao kênh này agent
    không trả lời" sẽ chỉ có một cách trả lời: đoán. Nên lý do vào cả cột
    lẫn nhật ký.
    """
    dong = await db.fetchrow(
        "UPDATE channel_accounts SET agent_bat = $2, "
        "  agent_tat_boi = CASE WHEN $2 THEN NULL ELSE $3 END, "
        "  agent_tat_luc = CASE WHEN $2 THEN NULL ELSE now() END, "
        "  agent_tat_ly_do = CASE WHEN $2 THEN NULL ELSE $4 END "
        "WHERE id = $1 RETURNING display_name, agent_bat",
        account_id, body.bat, user.get("ten_dang_nhap", "?"),
        body.ly_do.strip() or None)
    if dong is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")

    await db.log_event(
        "kenh.agent_bat_tat", actor=user.get("ten_dang_nhap", "?"),
        ref_id=account_id, bat=body.bat, ly_do=body.ly_do.strip())
    return {"account_id": str(account_id), "agent_bat": dong["agent_bat"],
            "display_name": dong["display_name"]}


class GanHoSoIn(BaseModel):
    ho_so_id: UUID | None = None


@router.put("/{account_id}/ho-so-agent")
async def gan_ho_so_agent(
    account_id: UUID,
    body: GanHoSoIn,
    user: dict = Depends(can_quyen("agent.dieu_khien")),
) -> dict[str, Any]:
    """
    Gán một hồ sơ agent cho kênh này. `null` = trả về hành vi mặc định.

    Không kiểm hồ sơ có `bat` hay không: một hồ sơ đang tắt vẫn gán được, và
    kênh ấy chạy bằng mặc định cho tới khi hồ sơ được bật lại. Chặn ở đây là
    buộc người vận hành nhớ đúng thứ tự hai thao tác, và họ sẽ không nhớ.
    """
    if body.ho_so_id is not None:
        co = await db.fetchrow(
            "SELECT 1 FROM agent_ho_so WHERE id = $1", body.ho_so_id)
        if not co:
            raise HTTPException(404, "Không tìm thấy hồ sơ agent")

    dong = await db.fetchrow(
        "UPDATE channel_accounts SET agent_ho_so_id = $2 WHERE id = $1 "
        "RETURNING display_name", account_id, body.ho_so_id)
    if dong is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")

    await db.log_event("kenh.ho_so_agent", actor=user.get("ten_dang_nhap", "?"),
                       ref_id=account_id,
                       ho_so=str(body.ho_so_id) if body.ho_so_id else None)
    return {"account_id": str(account_id),
            "ho_so_id": str(body.ho_so_id) if body.ho_so_id else None,
            "display_name": dong["display_name"]}


@router.post("/{account_id}/disable")
async def disable_account(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    service: ChannelAccountService = Depends(get_account_service),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    try:
        account = await service.disable_account(account_id, actor=_actor(user))
    except (AccountNotFound, AccountDisabled) as exc:
        _raise_public(exc)
    await _lich_su(user, account, "tat", "trang_thai")
    _khai_lai_tuyen_cong()
    return account.to_public(
        has_credentials=await repository.has_credentials(account.id)
    )


def _khai_lai_tuyen_cong() -> None:
    """
    Tài khoản vừa bật / tắt / xoá: báo cổng nền tảng ngay, không chờ vòng nền.

    Chờ hai phút thì Trang vừa gỡ ở đây chưa nối được sang cửa hàng khác, và
    Trang vừa bật chưa nhận được tin. Không dùng cổng thì hàm này không làm gì.
    """
    from agent.omnichannel.accounts import cong_nen_tang

    cong_nen_tang.khai_tuyen_nen()


@router.post("/{account_id}/enable")
async def enable_account(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    service: ChannelAccountService = Depends(get_account_service),
) -> dict[str, Any]:
    try:
        account = await service.enable_account(account_id, actor=_actor(user))
    except (AccountNotFound, AccountDisabled, VuotHanMuc) as exc:
        # `VuotHanMuc`: bật lại kênh đã tắt khi gói đã đầy. Không bắt ở đây
        # là dashboard nhận 500 trần trụi thay cho câu "nâng gói hoặc tắt
        # một kênh" (402).
        _raise_public(exc)
    await _lich_su(user, account, "bat", "trang_thai")
    _khai_lai_tuyen_cong()
    return account.to_public(has_credentials=True)


@router.get("/{account_id}/co-xoa-duoc")
async def kiem_xoa_duoc(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Xem trước: xoá được hay không, và nếu không thì vì sao.

    Có đường xem trước riêng để dashboard nói thẳng trong hộp thoại xác
    nhận, thay vì để người dùng bấm Xoá rồi nhận một lỗi.
    """
    await _chan_ngoai_pham_vi(account_id, user, repository)
    giu = await _dang_giu(account_id)
    return {"xoa_duoc": not giu, "dang_giu": giu}


@router.delete("/{account_id}")
async def xoa_tai_khoan(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Xoá hẳn một tài khoản kênh.

    BUG-LS-04: tách rõ sự kiện yêu cầu xoá (`kenh.yeu_cau_xoa`), xoá thành công
    (`kenh.xoa_tai_khoan` + `lich_su_ket_noi` chỉ khi DELETE thành công trong cùng
    transaction), và xoá thất bại (`kenh.xoa_that_bai`) — bảo toàn bất biến của `events`.
    """
    import asyncpg

    account = await repository.get(account_id)
    if account is None:
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")

    kenh_val = str(account.channel.value if hasattr(account.channel, "value")
                   else account.channel)
    ten_hien = account.display_name or ""
    await db.log_event(
        "kenh.yeu_cau_xoa",
        actor=user["ten_dang_nhap"],
        ref_id=account_id,
        channel=kenh_val,
        display_name=ten_hien,
    )

    giu = await _dang_giu(account_id)
    if giu:
        ly_do_chan = f"Còn {', '.join(giu)}"
        await db.log_event(
            "kenh.xoa_that_bai",
            actor=user["ten_dang_nhap"],
            ref_id=account_id,
            channel=kenh_val,
            display_name=ten_hien,
            ly_do=ly_do_chan,
        )
        raise HTTPException(
            409,
            f"Không xoá được: còn {', '.join(giu)}. Lịch sử khách không bị "
            "xoá theo tài khoản. Dùng \"Tạm ngắt\" để ngừng kênh mà vẫn giữ "
            "dữ liệu.",
        )

    try:
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                res = await db.execute(
                    "DELETE FROM channel_accounts WHERE id = $1", account_id, conn=conn
                )
                if res.endswith(" 0"):
                    raise HTTPException(404, "Không tìm thấy tài khoản kênh")
                await db.log_event(
                    "kenh.xoa_tai_khoan",
                    actor=user["ten_dang_nhap"],
                    ref_id=account_id,
                    conn=conn,
                    channel=kenh_val,
                    display_name=ten_hien,
                )
                await _lich_su(user, account, "xoa_tai_khoan", "tai_khoan", conn=conn)
    except HTTPException as exc:
        await db.log_event(
            "kenh.xoa_that_bai",
            actor=user["ten_dang_nhap"],
            ref_id=account_id,
            channel=kenh_val,
            display_name=ten_hien,
            ly_do=str(exc.detail)[:200],
        )
        raise
    except (asyncpg.ForeignKeyViolationError, asyncpg.RestrictViolationError) as exc:
        await db.log_event(
            "kenh.xoa_that_bai",
            actor=user["ten_dang_nhap"],
            ref_id=account_id,
            channel=kenh_val,
            display_name=ten_hien,
            ly_do=f"Ràng buộc dữ liệu: {type(exc).__name__}",
        )
        raise HTTPException(
            409,
            "Không xoá được: tài khoản vừa phát sinh dữ liệu liên kết mới. "
            "Dùng \"Tạm ngắt\" để ngừng kênh mà vẫn giữ dữ liệu.",
        ) from exc
    except Exception as exc:
        await db.log_event(
            "kenh.xoa_that_bai",
            actor=user["ten_dang_nhap"],
            ref_id=account_id,
            channel=kenh_val,
            display_name=ten_hien,
            ly_do=f"{type(exc).__name__}: {exc}"[:200],
        )
        raise
    _khai_lai_tuyen_cong()
    return {"da_xoa": str(account_id)}


@router.get("/{account_id}/health")
async def account_health(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    await _chan_ngoai_pham_vi(account_id, user, repository)
    return {"latest": await repository.latest_health(account_id)}


@router.post("/{account_id}/verify")
async def verify_account_connection(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    verifier: NativeConnectionVerifier = Depends(get_connection_verifier),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    try:
        result = await verifier.verify(
            account_id,
            actor_id=UUID(str(user["id"])),
        )
    except AccountNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    ra: dict[str, Any] = {
        "ok": result.ok,
        "code": result.code,
        "external_account_id": result.external_account_id,
        "detail": result.detail,
    }
    if not result.ok:
        # Lời giải thích ĐÚNG THEO KÊNH đi kèm kết quả. Giao diện từng tự ghép
        # câu từ một bảng không biết kênh: Telegram mất mạng được bảo đi kiểm
        # "dịch vụ trung gian (sidecar)" — thứ chỉ Zalo cá nhân mới có.
        from agent.omnichannel.accounts import giai_thich_loi_kenh as gtl

        account = await repository.get(account_id)
        ra["giai_thich"] = gtl.giai_thich(
            result.code, kenh=account.channel.value if account else "",
            ly_do=str((result.detail or {}).get("ly_do") or ""))
    return ra


async def _chan_ngoai_pham_vi(
    account_id: UUID, user: dict, repository: PostgresAccountRepository,
) -> None:
    """
    Kênh không giao cho người này thì 404, như `get_account`.

    `can_quyen` chỉ trả lời "được làm việc này không", không trả lời "trên
    kênh NÀY không". 404 chứ không 403: 403 xác nhận mã tài khoản có thật.
    """
    duoc_thay = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )
    if not any(account.id == account_id for account in duoc_thay):
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")


async def _zalo_personal_adapter(
    account_id: UUID,
    repository: PostgresAccountRepository,
) -> tuple[ZaloPersonalAdapter, dict[str, Any]]:
    """
    Mở adapter KHÔNG kiểm phạm vi — chỉ cho việc nền (bộ giữ phiên trong
    `main.py` chạy thay hệ thống, không có người dùng nào để hỏi).

    Route phải gọi `_zalo_personal_cho_nguoi`; có test canh.
    """
    account = await repository.get(account_id)
    if account is None or account.channel != Channel.ZALO_PERSONAL:
        raise HTTPException(404, "Không tìm thấy tài khoản Zalo cá nhân")
    try:
        vault = CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except InvalidMasterKeyConfiguration as exc:
        raise HTTPException(503, "Kho credential native chưa sẵn sàng") from exc
    credentials = await VaultCredentialLoader(repository, vault).load(account_id)
    if not credentials:
        raise HTTPException(409, "Tài khoản chưa có cấu hình sidecar")
    # Bí mật sidecar lấy từ .env, không tin bản trong vault — xem
    # agent/omnichannel/accounts/bi_mat_may_chu.py, mục "đè cả lúc đọc".
    try:
        credentials = bo_sung_bi_mat_may_chu(Channel.ZALO_PERSONAL, credentials)
    except ThieuBiMatMayChu as exc:
        raise HTTPException(503, str(exc)) from exc
    return (
        ZaloPersonalAdapter(account_id=account_id, credentials=credentials),
        credentials,
    )


async def _zalo_personal_cho_nguoi(
    account_id: UUID, user: dict, repository: PostgresAccountRepository,
) -> tuple[ZaloPersonalAdapter, dict[str, Any]]:
    """Như trên, cho một người dùng: kiểm phạm vi kênh TRƯỚC khi mở vault."""
    await _chan_ngoai_pham_vi(account_id, user, repository)
    return await _zalo_personal_adapter(account_id, repository)


# Sidecar Zalo cá nhân là TIẾN TRÌNH RIÊNG, không nằm trong repo và không
# nằm trong docker-compose. Nó tắt là chuyện thường — máy khởi động lại,
# người vận hành đóng nhầm cửa sổ.
#
# Trước bản này, ba đường dưới để `RuntimeError` lọt thẳng ra ngoài và
# FastAPI biến nó thành `500 Internal Server Error`. Người dùng bấm "Quét
# QR" và nhận đúng bốn chữ đó — trong khi ngoại lệ đã nói rõ "sidecar không
# phản hồi".
#
# 503 chứ không phải 500: đây là dịch vụ phụ thuộc chưa sẵn sàng, không
# phải lỗi lập trình. Mã đúng giúp người đọc log phân biệt hai loại.
def _loi_sidecar(exc: Exception) -> HTTPException:
    ly_do = str(exc) or type(exc).__name__
    if "chữ ký" in ly_do.lower():
        # Sidecar ĐANG CHẠY nhưng với ZALO_SIDECAR_SECRET khác app — thường
        # vì nó được bật trước khi `.env` đổi. Bản trước gộp vào "chưa chạy",
        # và người dùng đi bật một thứ đang chạy. Quét QR không chữa được.
        return HTTPException(
            503,
            "Sidecar Zalo cá nhân đang chạy với ZALO_SIDECAR_SECRET khác ứng "
            "dụng. Khởi động lại sidecar để nó đọc .env hiện tại: "
            "python -m scripts.integrations.chay_sidecar_zalo",
        )
    if "sidecar" in ly_do.lower() or isinstance(exc, (ConnectionError, OSError)):
        # Địa chỉ theo CẤU HÌNH, không gõ cứng "cổng 3210": máy đặt
        # ZALO_SIDECAR_URL sang cổng khác thì câu cũ chỉ tới chỗ không có gì nghe.
        return HTTPException(
            503,
            "Sidecar Zalo cá nhân chưa chạy. Bật nó bằng: python -m "
            "scripts.integrations.chay_sidecar_zalo — ứng dụng đang gọi nó ở "
            f"{settings.zalo_sidecar_url.strip() or '(chưa đặt ZALO_SIDECAR_URL)'} — rồi thử lại. "
            f"({ly_do[:120]})",
        )
    return HTTPException(502, f"Sidecar báo lỗi: {ly_do[:160]}")


@router.post("/{account_id}/zalo-personal/qr", status_code=202)
async def start_zalo_personal_qr(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.noi")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, _credentials = await _zalo_personal_cho_nguoi(account_id, user, repository)
    try:
        try:
            return await adapter.start_qr()
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _loi_sidecar(exc) from exc
    finally:
        await adapter.aclose()


@router.post("/{account_id}/zalo-personal/restore")
async def restore_zalo_personal_session(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.noi")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, credentials = await _zalo_personal_cho_nguoi(account_id, user, repository)
    session = credentials.get("session")
    if not isinstance(session, dict) or not session:
        await adapter.aclose()
        raise HTTPException(409, "Chưa có session đã mã hóa để khôi phục")
    try:
        try:
            return await adapter.restore_session(session)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _loi_sidecar(exc) from exc
    finally:
        await adapter.aclose()


@router.get("/{account_id}/zalo-personal/status")
async def zalo_personal_status(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, _credentials = await _zalo_personal_cho_nguoi(account_id, user, repository)
    try:
        try:
            return await adapter.status()
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _loi_sidecar(exc) from exc
    finally:
        await adapter.aclose()


@router.get("/{account_id}/verify-token")
async def doc_verify_token(
    account_id: UUID,
    _: dict = Depends(can_quyen("kenh.sua")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Đọc verify token của một tài khoản Meta để dán sang Meta.

    VÌ SAO RIÊNG TRƯỜNG NÀY ĐƯỢC RA KHỎI VAULT
    -------------------------------------------
    Ba loại bí mật của một tài khoản Meta không cùng mức nhạy cảm:

      access_token  -> đọc tin khách và nhắn thay Trang. Lộ là mất Trang.
      app_secret    -> giả mạo chữ ký webhook. Lộ là bị bơm tin giả.
      verify_token  -> chuỗi Meta dội lại khi bắt tay. Tự nó không mở gì.

    Verify token còn PHẢI được người vận hành dán sang Meta bằng tay. Giấu nó
    không tăng an toàn — chỉ khiến tính năng nối kênh bế tắc ở bước cuối, sau
    khi người ta đã làm xong toàn bộ phần khó.

    Endpoint RIÊNG cho MỘT trường, không thêm vào `to_public()`: ở đó mọi
    trường đi ra cùng lúc, và lần sau ai thêm trường mới là lọt luôn.
    """
    account = await repository.get(account_id)
    if account is None:
        raise HTTPException(404, "Không tìm thấy tài khoản")
    if account.channel not in {
        Channel.FACEBOOK,
        Channel.INSTAGRAM,
        Channel.WHATSAPP,
    }:
        raise HTTPException(422, "Kênh này không dùng verify token")

    credentials = await _loader(repository).load(account_id) or {}
    gia_tri = str(credentials.get("verify_token") or "")
    if not gia_tri:
        raise HTTPException(
            409,
            "Tài khoản chưa có verify token. Nối lại bằng đăng nhập Facebook.",
        )
    return {"verify_token": gia_tri}


KENH_META = {Channel.FACEBOOK, Channel.INSTAGRAM}


@router.post("/{account_id}/dang-ky-webhook")
async def dang_ky_webhook(
    account_id: UUID,
    _user: dict = Depends(can_quyen("kenh.sua")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Đăng ký một Trang ĐÃ nối vào webhook của app.

    VÌ SAO CÓ ĐƯỜNG RIÊNG THAY VÌ CHỈ LÀM TRONG OAUTH
    -------------------------------------------------
    Những Trang nối trước khi có bước đăng ký vẫn đang không nhận được tin,
    và không có gì trên màn hình nói ra điều đó. Bắt người dùng gỡ ra nối
    lại là mất lịch sử hội thoại của chính những Trang đó.

    Còn dùng được khi Meta huỷ đăng ký — điều họ làm khi app đổi trạng thái
    duyệt hoặc quyền bị thu hồi.
    """
    from agent.channels.dang_ky_webhook_meta import dang_ky_webhook_trang

    account = await repository.get(account_id)
    if account is None or account.channel not in KENH_META:
        raise HTTPException(404, "Không tìm thấy tài khoản Meta")

    creds = await _loader(repository).load(account_id) or {}
    page_id = str(account.external_account_id or "")
    ok, ly_do = await dang_ky_webhook_trang(
        page_id=page_id,
        page_token=str(creds.get("access_token") or ""),
    )
    if not ok:
        await db.log_event(
            "channel.dang_ky_webhook_loi", actor="admin",
            trang=account.display_name[:80], error=ly_do,
        )
        # 502 chứ không 200-kèm-cờ-false: chỗ gọi phía dashboard đã có sẵn
        # đường hiện lỗi đỏ, còn 200 thì nó báo xanh.
        raise HTTPException(502, "Đăng ký webhook thất bại: " + ly_do)

    await db.log_event(
        "channel.dang_ky_webhook", actor="admin",
        trang=account.display_name[:80],
    )
    return {"da_dang_ky": True, "trang": account.display_name}

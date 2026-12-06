"""API quản trị nhiều tài khoản trên từng kênh native."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent.goi_cuoc import VuotHanMuc
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from agent import db
from agent.config import settings
from agent.channels.zalo_personal import ZaloPersonalAdapter
from agent.channels.kiem_hinh_dang import HinhDangSai
from agent.channels.kiem_hinh_dang import kiem as kiem_hinh_dang
from agent.core.xac_thuc import duoc_phep
from agent.omnichannel.credential_loader import VaultCredentialLoader
from agent.omnichannel.account_verification import (
    NativeConnectionVerifier,
    NativeVerificationAdapterFactory,
)
from agent.omnichannel.account_repository import PostgresAccountRepository
from agent.omnichannel.account_service import (
    AccountActor,
    AccountAlreadyExists,
    AccountDisabled,
    AccountNotFound,
    ChannelAccountService,
    CreateAccountCommand,
)
from agent.omnichannel.accounts import Channel
from agent.omnichannel.bi_mat_may_chu import (
    ThieuBiMatMayChu,
    bo_sung_bi_mat_may_chu,
)
from agent.security.credential_vault import (
    CredentialVault,
    InvalidMasterKeyConfiguration,
    parse_master_keys,
)

from .routes import can_quyen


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
    from agent.omnichannel.giai_thich_loi_kenh import cau_loi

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
    ly_do: dict[str, str] = {}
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
                ly_do[str(r["account_id"])] = str(
                    (ct or {}).get("ly_do") or r["code"] or ""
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
    # phải đi chép từ `.env`. Xem agent/omnichannel/bi_mat_may_chu.py
    # Bắt lỗi DÁN NHẦM Ô ngay tại đây, khi người dùng còn đang nhìn form.
    # Để tới lúc gọi provider thì thông điệp là 'Invalid secret key' —
    # đúng, nhưng không nói được rằng họ dán nhầm ô nào.
    try:
        kiem_hinh_dang(body.channel.value, body.credentials)
    except HinhDangSai as exc:
        raise HTTPException(422, str(exc)) from exc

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


async def _tai_du_lieu_suc_khoe_kenh(
    accounts: list[Any], *, can_tin_vao: bool = True
) -> tuple[dict[str, str], dict[str, str], dict[str, Any], dict[str, dict[str, Any]]]:
    """Đọc lỗi sức khỏe gần nhất và sự kiện token Meta dùng chung cho Kết nối & Ca trực."""
    ids = [a.id for a in accounts]
    ly_do: dict[str, str] = {}
    ma_loi: dict[str, str] = {}
    tin_vao: dict[str, Any] = {}
    token: dict[str, dict[str, Any]] = {}
    if not ids:
        return ly_do, ma_loi, tin_vao, token
    for r in await db.fetch(
        "SELECT DISTINCT ON (account_id) account_id, code, detail "
        "FROM account_health_events WHERE account_id = ANY($1) AND status <> 'active' "
        "ORDER BY account_id, observed_at DESC",
        ids,
    ):
        ct = r["detail"] if isinstance(r["detail"], dict) else {}
        ly_do[str(r["account_id"])] = str(ct.get("ly_do") or r["code"] or "")[:200]
        ma_loi[str(r["account_id"])] = str(r["code"] or "")
    if can_tin_vao:
        for r in await db.fetch(
            "SELECT c.account_id, max(m.created_at) AS luc "
            "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE c.account_id = ANY($1) AND m.role = 'customer' GROUP BY c.account_id",
            ids,
        ):
            tin_vao[str(r["account_id"])] = r["luc"]
    theo_ten = {str(a.display_name or "")[:80]: str(a.id) for a in accounts}
    for r in await db.fetch(
        "SELECT kind, created_at, detail FROM events "
        "WHERE kind IN ('meta.token_sap_het', 'meta.token_chet') "
        "  AND created_at > now() - interval '2 days' ORDER BY created_at"
    ):
        ct = r["detail"] if isinstance(r["detail"], dict) else {}
        aid = str(ct.get("account_id") or theo_ten.get(str(ct.get("tai_khoan") or ""), ""))
        if aid:
            token[aid] = {
                "kind": r["kind"],
                "luc": r["created_at"],
                "ngay_con_lai": ct.get("ngay_con_lai"),
            }
    return ly_do, ma_loi, tin_vao, token


async def lay_kenh_can_xac_thuc(
    uid: UUID, *, is_admin: bool, limit: int = 5
) -> dict[str, Any]:
    """Lấy danh sách tài khoản kênh cần kết nối lại hoặc sắp hết hạn token Meta."""
    from agent.core import thong_bao_noi_bo as tb_nb

    accounts = await PostgresAccountRepository().list_for_user(uid, is_admin=is_admin)
    ly_do, _ma_loi, _tin_vao, token = await _tai_du_lieu_suc_khoe_kenh(
        accounts, can_tin_vao=False
    )
    muc: list[dict[str, Any]] = []
    for a in accounts:
        aid = str(a.id)
        st = a.status.value
        tk_ev = token.get(aid)
        la_sap_het = bool(tk_ev and tk_ev["kind"] == "meta.token_sap_het")
        la_chet = bool(tk_ev and tk_ev["kind"] == "meta.token_chet")
        if st not in ("reauth_required", "degraded") and not la_sap_het and not la_chet:
            continue
        muc_tt = "chet" if (st == "reauth_required" or la_chet) else "canh_bao"
        ly_do_k = ly_do.get(aid) or (
            "Cần kết nối/xác thực lại kênh."
            if st in ("reauth_required", "degraded")
            else (
                f"Token còn {tk_ev['ngay_con_lai']} ngày"
                if la_sap_het and tk_ev and tk_ev.get("ngay_con_lai") is not None
                else "Token cần gia hạn lại"
            )
        )
        muc.append({
            "id": aid,
            "channel": a.channel.value,
            "kenh_nhan": tb_nb.TEN_KENH.get(a.channel.value, a.channel.value),
            "display_name": a.display_name,
            "status": st,
            "muc": muc_tt,
            "ly_do": ly_do_k,
        })
    return {"so_luong": len(muc), "muc": muc[: max(1, min(limit, 50))]}


@router.get("/suc-khoe-tong")
async def suc_khoe_tong(
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    """
    Màn "Kết nối kênh": điều kiện chung + mỗi kênh một dòng xanh/vàng/đỏ.

    ĐẶT TRƯỚC `/{account_id}`: FastAPI khớp route theo thứ tự khai báo, và
    "suc-khoe-tong" lọt vào `/{account_id}` thì thành 422 "không phải UUID".

    Không gọi mạng: luật nằm ở `agent/omnichannel/suc_khoe_kenh.py`, số ngày
    còn lại của token lấy từ sự kiện vòng canh token đã ghi. Ba truy vấn cho
    MỌI tài khoản, không phải ba truy vấn mỗi thẻ.
    """
    from agent.omnichannel import giai_thich_loi_kenh as gtl
    from agent.omnichannel import suc_khoe_kenh as skk

    accounts = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )
    ly_do, ma_loi, tin_vao, token = await _tai_du_lieu_suc_khoe_kenh(accounts, can_tin_vao=True)

    kenh = []
    for a in accounts:
        aid = str(a.id)
        d = skk.danh_gia(
            channel=a.channel.value, status=a.status.value,
            ly_do_hong=ly_do.get(aid), tin_vao_gan_nhat=tin_vao.get(aid),
            token=token.get(aid))
        ngay = (token.get(aid) or {}).get("ngay_con_lai")
        tt = skk.trang_thai_ket_noi(status=a.status.value, muc=d.muc, hanh_dong=d.hanh_dong)
        # Mã để GIẢI THÍCH: chỉ khi không hoạt động bình thường. Tài khoản đang
        # chạy mà vẫn kèm lỗi cũ của tuần trước là báo động giả.
        # active mà hỏng chỉ có thể do quyền Meta -> mã của vòng canh token.
        ma_token = str((token.get(aid) or {}).get("kind") or "") if a.status.value == "active" else ""
        ma = ""
        if tt in (skk.LOI, skk.CAN_XAC_THUC, skk.CHUA_KET_NOI):
            ma = ma_token or ma_loi.get(aid) or a.status.value
        elif tt == skk.HOAT_DONG and d.muc == skk.VANG:
            ma = ma_token
        kenh.append({
            "id": aid, "channel": a.channel.value, "display_name": a.display_name,
            "status": a.status.value, "muc": d.muc, "viec": d.viec,
            "hanh_dong": d.hanh_dong,
            "trang_thai": tt, "nhan_trang_thai": skk.NHAN_TRANG_THAI_KET_NOI[tt],
            # Hoạt động nhưng cần để ý (token sắp hết, chưa thấy tin nào về).
            "canh_bao": tt == skk.HOAT_DONG and d.muc == skk.VANG,
            "giai_thich": gtl.giai_thich(ma, kenh=a.channel.value, ly_do=ly_do.get(aid)),
            "tin_vao_gan_nhat": tin_vao[aid].isoformat() if tin_vao.get(aid) else None,
            "token_con_ngay": round(float(ngay), 1) if ngay is not None else None,
        })
    thu_tu = {skk.DO: 0, skk.VANG: 1, skk.XANH: 2, skk.TAT: 3}
    kenh.sort(key=lambda k: (thu_tu.get(str(k["muc"]), 9), str(k["channel"]),
                             str(k["display_name"])))

    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(nem_loi=False)

    loi_url = cau_hinh_dong.loi_doc("PUBLIC_BASE_URL")
    if loi_url:
        dc = skk.DongKenh(skk.DO, f"Lỗi đọc/giải mã CSDL cho PUBLIC_BASE_URL: {loi_url}", "")
    else:
        dc = skk.danh_gia_dia_chi_cong_khai(cau_hinh_dong.lay("PUBLIC_BASE_URL"))

    loi_meta = cau_hinh_dong.loi_doc("META_APP_ID") or cau_hinh_dong.loi_doc("META_APP_SECRET")
    meta_id = "" if loi_meta else (cau_hinh_dong.lay("META_APP_ID") or settings.messenger_app_id)
    meta_secret = "" if loi_meta else (cau_hinh_dong.lay("META_APP_SECRET") or settings.messenger_app_secret)
    co_meta = bool(not loi_meta and meta_id and meta_secret)

    loi_zalo = cau_hinh_dong.loi_doc("ZALO_OA_APP_ID") or cau_hinh_dong.loi_doc("ZALO_OA_SECRET_KEY")
    co_zalo = bool(
        not loi_zalo
        and cau_hinh_dong.lay("ZALO_OA_APP_ID")
        and cau_hinh_dong.lay("ZALO_OA_SECRET_KEY")
    )

    dieu_kien = [
        {"ten": "Địa chỉ công khai", "muc": dc.muc, "viec": dc.viec},
        {"ten": "Ứng dụng Meta (Facebook, Instagram)",
         "muc": skk.DO if loi_meta else (skk.XANH if co_meta else skk.VANG),
         "viec": (f"Lỗi đọc/giải mã CSDL: {loi_meta}" if loi_meta else
                  ("Đã khai — có thể nối Trang bằng đăng nhập Facebook." if co_meta else
                   "Chưa cấu hình ứng dụng Meta (App ID / App Secret) trong Thiết lập nền tảng "
                   "hoặc .env — nút đăng nhập Facebook chưa dùng được."))},
        {"ten": "Ứng dụng Zalo OA",
         "muc": skk.DO if loi_zalo else (skk.XANH if co_zalo else skk.VANG),
         "viec": (f"Lỗi đọc/giải mã CSDL: {loi_zalo}" if loi_zalo else
                  ("Đã khai — có thể nối OA bằng cấp quyền Zalo." if co_zalo else
                   "Chưa cấu hình ứng dụng Zalo OA (App ID / Secret Key) trong Thiết lập nền tảng "
                   "hoặc .env — nút cấp quyền Zalo OA chưa dùng được."))},
    ]
    return {
        "dieu_kien": dieu_kien,
        "kenh": kenh,
        "dang_nhap": {"meta": co_meta, "zalo_oa": co_zalo},
        "dia_chi_cong_khai": "" if loi_url else (cau_hinh_dong.lay("PUBLIC_BASE_URL") or "").strip().rstrip("/"),
        "dem": {m: sum(1 for k in kenh if k["muc"] == m)
                for m in (skk.DO, skk.VANG, skk.XANH, skk.TAT)},
        "dem_trang_thai": {t: sum(1 for k in kenh if k["trang_thai"] == t)
                           for t in skk.NHAN_TRANG_THAI_KET_NOI},
        "nhan_trang_thai": dict(skk.NHAN_TRANG_THAI_KET_NOI),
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
    try:
        kiem_hinh_dang(account.channel.value, body.credentials)
    except HinhDangSai as exc:
        raise HTTPException(422, str(exc)) from exc

    try:
        credentials = bo_sung_bi_mat_may_chu(account.channel, body.credentials)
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
    return account.to_public(
        has_credentials=await repository.has_credentials(account.id)
    )


@router.post("/{account_id}/enable")
async def enable_account(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    service: ChannelAccountService = Depends(get_account_service),
) -> dict[str, Any]:
    try:
        account = await service.enable_account(account_id, actor=_actor(user))
    except (AccountNotFound, AccountDisabled) as exc:
        _raise_public(exc)
    await _lich_su(user, account, "bat", "trang_thai")
    return account.to_public(has_credentials=True)


# Bảng giữ dấu vết của KHÁCH. Xoá tài khoản kênh không được đụng tới chúng,
# và lược đồ đã canh việc đó bằng `ON DELETE RESTRICT`.
#
#   conversations        hội thoại đã diễn ra
#   contact_points       danh tính khách trên kênh đó
#   outbox_jobs          tin đang chờ gửi
#   webhook_deliveries   webhook đã nhận, dùng để chống trùng
#
# Ta hỏi TRƯỚC thay vì để Postgres ném lỗi ràng buộc, vì thông điệp của
# Postgres nói tên constraint chứ không nói "còn 12 hội thoại". Người vận
# hành cần biết CÁI GÌ đang giữ, để chọn giữa xoá và tạm ngắt.
_BANG_GIU = (
    ("conversations", "account_id", "hội thoại"),
    ("contact_points", "channel_account_id", "danh tính khách"),
    ("outbox_jobs", "account_id", "tin đang chờ gửi"),
    ("webhook_deliveries", "account_id", "webhook đã nhận"),
)


async def _dang_giu(account_id: UUID) -> list[str]:
    """Những gì đang giữ tài khoản này lại, viết bằng tiếng người."""
    giu: list[str] = []
    for bang, cot, nhan in _BANG_GIU:
        r = await db.fetchrow(
            f"SELECT count(*) AS n FROM {bang} WHERE {cot} = $1", account_id
        )
        n = int(r["n"]) if r else 0
        if n:
            giu.append(f"{n} {nhan}")
    return giu


@router.get("/{account_id}/co-xoa-duoc")
async def kiem_xoa_duoc(
    account_id: UUID,
    _: dict = Depends(can_quyen("kenh.doc")),
) -> dict[str, Any]:
    """
    Xem trước: xoá được hay không, và nếu không thì vì sao.

    Có đường xem trước riêng để dashboard nói thẳng trong hộp thoại xác
    nhận, thay vì để người dùng bấm Xoá rồi nhận một lỗi.
    """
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
    return {"da_xoa": str(account_id)}


@router.get("/{account_id}/health")
async def account_health(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    allowed = await repository.list_for_user(
        UUID(str(user["id"])),
        is_admin=duoc_phep(user, "kenh.sua"),
    )
    if not any(account.id == account_id for account in allowed):
        raise HTTPException(404, "Không tìm thấy tài khoản kênh")
    return {"latest": await repository.latest_health(account_id)}


@router.post("/{account_id}/verify")
async def verify_account_connection(
    account_id: UUID,
    user: dict = Depends(can_quyen("kenh.sua")),
    verifier: NativeConnectionVerifier = Depends(get_connection_verifier),
) -> dict[str, Any]:
    try:
        result = await verifier.verify(
            account_id,
            actor_id=UUID(str(user["id"])),
        )
    except AccountNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "ok": result.ok,
        "code": result.code,
        "external_account_id": result.external_account_id,
        "detail": result.detail,
    }


async def _zalo_personal_adapter(
    account_id: UUID,
    repository: PostgresAccountRepository,
) -> tuple[ZaloPersonalAdapter, dict[str, Any]]:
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
    # agent/omnichannel/bi_mat_may_chu.py, mục "đè cả lúc đọc".
    try:
        credentials = bo_sung_bi_mat_may_chu(Channel.ZALO_PERSONAL, credentials)
    except ThieuBiMatMayChu as exc:
        raise HTTPException(503, str(exc)) from exc
    return (
        ZaloPersonalAdapter(account_id=account_id, credentials=credentials),
        credentials,
    )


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
            "python -m scripts.chay_sidecar_zalo",
        )
    if "sidecar" in ly_do.lower() or isinstance(exc, (ConnectionError, OSError)):
        return HTTPException(
            503,
            "Sidecar Zalo cá nhân chưa chạy. Bật nó trên cổng 3210 rồi thử "
            f"lại. ({ly_do[:120]})",
        )
    return HTTPException(502, f"Sidecar báo lỗi: {ly_do[:160]}")


@router.post("/{account_id}/zalo-personal/qr", status_code=202)
async def start_zalo_personal_qr(
    account_id: UUID,
    _: dict = Depends(can_quyen("kenh.noi")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, _credentials = await _zalo_personal_adapter(account_id, repository)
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
    _: dict = Depends(can_quyen("kenh.noi")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, credentials = await _zalo_personal_adapter(account_id, repository)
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
    _: dict = Depends(can_quyen("kenh.doc")),
    repository: PostgresAccountRepository = Depends(get_account_repository),
) -> dict[str, Any]:
    adapter, _credentials = await _zalo_personal_adapter(account_id, repository)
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

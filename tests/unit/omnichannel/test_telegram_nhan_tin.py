"""
Vòng kéo tin Telegram: không mất tin, không lặp tin, và hỏng thì CÓ NGƯỜI BIẾT.

Vòng này chạy nền, không có request nào đứng chờ nó. Nên mọi kiểu hỏng của nó
mặc định là hỏng im lặng: bot bị đổi token, bot đang nối ở chỗ khác, CSDL
không ghi được — khách nhắn vào và không có gì xảy ra. Mỗi test dưới đây giữ
một đường báo ra ngoài.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest

from agent.channels.telegram import LoiTelegram
from agent.omnichannel.accounts import telegram_nhan_tin as tg
from agent.omnichannel.accounts.accounts import AccountStatus

ACC = uuid.UUID("22222222-2222-2222-2222-222222222222")


class _Adapter:
    """Bot giả: mỗi lượt kéo trả phần tử kế tiếp của kịch bản (list hoặc lỗi)."""

    def __init__(self, kich_ban):
        self.kich_ban = list(kich_ban)
        self.offset_da_gui: list[int | None] = []
        self.da_go_webhook = 0
        self.da_dong = False

    async def lay_cap_nhat(self, offset, cho_giay=25):
        self.offset_da_gui.append(offset)
        if not self.kich_ban:
            raise asyncio.CancelledError          # hết kịch bản: dừng vòng
        buoc = self.kich_ban.pop(0)
        if isinstance(buoc, BaseException):
            raise buoc
        return buoc

    def parse(self, u):
        return u.get("tin")

    def che(self, chu):
        return str(chu)

    async def go_webhook(self):
        self.da_go_webhook += 1

    async def aclose(self):
        self.da_dong = True


class _Kho:
    def __init__(self, trang_thai=AccountStatus.ACTIVE):
        self.trang_thai = trang_thai
        self.suc_khoe: list[tuple[str, str]] = []

    async def get(self, account_id):
        return type("TK", (), {"status": self.trang_thai, "display_name": "Bot thử"})()

    async def record_health(self, account_id, *, status, code, detail=None):
        self.suc_khoe.append((status.value, code))

    async def update_status(self, account_id, status, *, actor_id):
        self.trang_thai = status

    async def update_status_tru_khi_da_tat(self, account_id, status, *, actor_id):
        # Như câu UPDATE thật: xét trạng thái HIỆN TẠI của kho lúc ghi.
        if self.trang_thai == AccountStatus.DISABLED:
            return None
        self.trang_thai = status
        return await self.get(account_id)


def _chay(adapter, kho=None, nhan=None, ghi_bo_tin=None):
    kho = kho or _Kho()
    nhat_ky: list[str] = []
    da_nhan: list = []

    async def _nhan(tin):
        da_nhan.append(tin)

    async def _ghi(kind, **kw):
        nhat_ky.append(kind)

    async def _tao(account_id):
        return adapter

    async def _ngu(giay):
        return None

    async def _chinh():
        with pytest.raises(asyncio.CancelledError):
            await tg.nhan_mai(ACC, tao_adapter=_tao, kho=kho, nhan=nhan or _nhan,
                              ghi_nhat_ky=_ghi, ngu=_ngu, bao_can_xac_thuc=None,
                              ghi_bo_tin=ghi_bo_tin or (lambda *a, **k: _ghi("telegram.tin_bi_bo")))

    asyncio.run(_chinh())
    return kho, nhat_ky, da_nhan


def _u(ma: int, tin="tin") -> dict:
    return {"update_id": ma, "tin": tin}


# ------------------------------------------------------------------ một lượt

def test_moi_tin_duoc_ghi_va_offset_di_qua_tin_cuoi():
    ad = _Adapter([[_u(10, "a"), _u(11, "b")], []])
    _, _, da_nhan = _chay(ad)
    assert da_nhan == ["a", "b"]
    # Lượt sau gửi offset = cuối + 1: đó là cách báo Telegram "đã nhận xong".
    assert ad.offset_da_gui == [None, 12, 12]


def test_cap_nhat_khong_phai_tin_van_duoc_xac_nhan():
    """Không thì nó được gửi lại mãi, và mọi tin đứng sau nó cũng lặp theo."""
    ad = _Adapter([[_u(10, None), _u(11, "b")]])
    _, _, da_nhan = _chay(ad)
    assert da_nhan == ["b"] and ad.offset_da_gui[-1] == 12


def test_ghi_tin_hong_thi_khong_xac_nhan_tin_do():
    """CSDL hỏng giữa lô: tin đã ghi được xác nhận, tin chưa ghi phải được gửi lại."""
    lan = {"n": 0}

    async def nhan(tin):
        lan["n"] += 1
        if tin == "b" and lan["n"] == 2:
            raise ConnectionError("CSDL rớt")

    ad = _Adapter([[_u(10, "a"), _u(11, "b")], [_u(11, "b")]])
    _, nhat_ky, _ = _chay(ad, nhan=nhan)
    assert ad.offset_da_gui == [None, 11, 12]
    assert lan["n"] == 3


def test_tin_khong_bao_gio_ghi_duoc_thi_bo_qua_CO_GHI_LAI_khong_chan_ca_hang():
    """
    Một tin làm CSDL từ chối (ký tự \\u0000 trong JSONB) mà cứ thử lại mãi là
    mọi tin đứng sau nó không bao giờ tới. Webhook thì hãng tự bỏ sau vài lần;
    kéo tin thì phải tự bỏ — nhưng chỉ sau khi đã GHI LẠI là mình bỏ.
    """
    da: list = []

    async def nhan(tin):
        if tin == "doc":
            raise ValueError("JSONB không nhận \\u0000")
        da.append(tin)

    lo = [_u(1, "doc"), _u(2, "lanh")]
    ad = _Adapter([lo] * tg.THU_GHI_TOI_DA)
    _, nhat_ky, _ = _chay(ad, nhan=nhan)
    assert da == ["lanh"] and nhat_ky.count("telegram.tin_bi_bo") == 1
    assert ad.offset_da_gui == [None] * tg.THU_GHI_TOI_DA + [3]


def test_csdl_chet_thi_khong_bo_tin_nao():
    """Không ghi lại được việc bỏ tin nghĩa là CSDL đang chết: giữ tin, thử tiếp."""
    async def nhan(tin):
        raise ConnectionError("CSDL rớt")

    async def ghi_bo_tin(*a, **k):
        raise ConnectionError("CSDL rớt")

    ad = _Adapter([[_u(1, "a")]] * (tg.THU_GHI_TOI_DA + 4))
    _chay(ad, nhan=nhan, ghi_bo_tin=ghi_bo_tin)
    assert set(ad.offset_da_gui) == {None}, "offset không được vượt qua tin chưa ghi"


# ------------------------------------------------------------------ hỏng

def test_token_hong_thi_dung_keo_va_bao_can_xac_thuc_lai():
    ad = _Adapter([LoiTelegram(401, "Unauthorized")])
    kho = _Kho()
    nhat_ky: list[str] = []
    da_bao: list = []

    async def _ghi(kind, **kw):
        nhat_ky.append(kind)

    async def _tao(account_id):
        return ad

    async def _bao(account_id, **kw):
        da_bao.append(kw)

    async def _chinh():
        return await tg.nhan_mai(ACC, tao_adapter=_tao, kho=kho, nhan=None, ghi_nhat_ky=_ghi,
                                 ngu=None, bao_can_xac_thuc=_bao)

    assert asyncio.run(_chinh()) == "token_hong"
    assert kho.trang_thai == AccountStatus.REAUTH_REQUIRED
    assert kho.suc_khoe == [("reauth_required", "provider.unauthorized")]
    assert nhat_ky == ["telegram.token_hong"] and len(da_bao) == 1
    assert ad.da_dong, "kết thúc thì phải đóng kết nối"


def test_bot_dang_dat_webhook_o_noi_khac_thi_go_roi_keo_tiep():
    ad = _Adapter([LoiTelegram(409, "Conflict: can't use getUpdates method while webhook is active"),
                   [_u(5, "a")]])
    _, nhat_ky, da_nhan = _chay(ad)
    assert ad.da_go_webhook == 1 and da_nhan == ["a"]
    assert "telegram.go_webhook_cu" in nhat_ky


def test_hai_noi_cung_keo_mot_bot_thi_bao_ngay_khong_cho_ba_lan():
    ad = _Adapter([LoiTelegram(409, "Conflict: terminated by other getUpdates request")])
    kho, nhat_ky, _ = _chay(ad)
    assert kho.suc_khoe == [("degraded", "telegram.trung_nguoi_nhan")]
    assert kho.trang_thai == AccountStatus.DEGRADED
    assert "telegram.nhan_tin_loi" in nhat_ky


def test_mang_chap_chon_mot_hai_lan_thi_chua_bao():
    ad = _Adapter([LoiTelegram(0, "ReadTimeout"), LoiTelegram(0, "ConnectError"), []])
    kho, nhat_ky, _ = _chay(ad)
    assert kho.suc_khoe == [] and kho.trang_thai == AccountStatus.ACTIVE
    assert "telegram.nhan_tin_loi" not in nhat_ky


def test_mang_hong_lien_tiep_thi_bao_mot_lan_roi_bao_lai_khi_song():
    loi = [LoiTelegram(0, "ConnectError") for _ in range(6)]
    ad = _Adapter([*loi, [_u(1, "a")]])
    kho, nhat_ky, da_nhan = _chay(ad)
    assert kho.suc_khoe == [("degraded", "provider.unreachable"), ("active", "telegram.ready")]
    assert nhat_ky.count("telegram.nhan_tin_loi") == 1, "báo MỘT lần, không báo mỗi lượt"
    assert "telegram.nhan_tin_lai" in nhat_ky
    assert kho.trang_thai == AccountStatus.ACTIVE and da_nhan == ["a"]


def test_song_lai_khong_bat_lai_tai_khoan_nguoi_dung_da_ngat():
    """Người trực tạm ngắt kênh trong lúc mạng hỏng: vòng nền không được bật lại hộ."""
    loi = [LoiTelegram(0, "ConnectError") for _ in range(3)]
    ad = _Adapter([*loi, []])
    kho = _Kho()

    goc = kho.record_health

    async def ghi_roi_ngat(account_id, *, status, code, detail=None):
        await goc(account_id, status=status, code=code, detail=detail)
        if status == AccountStatus.DEGRADED:
            kho.trang_thai = AccountStatus.DISABLED     # người dùng bấm Tạm ngắt

    kho.record_health = ghi_roi_ngat
    _chay(ad, kho=kho)
    assert kho.trang_thai == AccountStatus.DISABLED


def test_nghi_dai_dan_nhung_co_tran():
    assert [tg.nghi_giay(n) for n in (1, 2, 3, 4)] == [2, 4, 8, 16]
    assert tg.nghi_giay(50) == tg.NGHI_TOI_DA_GIAY
    assert tg.nghi_giay(1, thu_lai_sau=45) == 45, "Telegram bảo chờ bao lâu thì chờ bấy lâu"


# ------------------------------------------------------------------ điều phối

def test_dieu_phoi_bat_tai_khoan_moi_dung_tai_khoan_bi_ngat_va_chay_lai_khi_doi_khoa():
    a, b = uuid.uuid4(), uuid.uuid4()
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 2, tzinfo=timezone.utc)
    cac_vong = iter([{a: t0}, {a: t0, b: t0}, {b: t0}, {b: t1}])
    da_bat: list = []
    da_dung: list = []

    async def liet_ke():
        return next(cac_vong)

    async def chay(account_id):
        da_bat.append(account_id)
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            da_dung.append(account_id)
            raise

    async def _chinh():
        await tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=chay, so_vong=4)

    asyncio.run(_chinh())
    assert da_bat == [a, b, b], "b chạy lại đúng một lần khi khoá của nó đổi"
    assert da_dung == [a, b, b], "thoát vòng thì mọi vòng con cũng phải dừng"


def test_dieu_phoi_bat_lai_vong_con_da_chet():
    a = uuid.uuid4()
    lan = {"n": 0}
    loi: list[str] = []

    async def liet_ke():
        return {a: None}

    async def chay(account_id):
        lan["n"] += 1
        if lan["n"] == 1:
            raise RuntimeError("vỡ bất ngờ")
        await asyncio.sleep(3600)

    async def log_error(s):
        loi.append(s)

    async def _chinh():
        await tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=chay,
                                        log_error=log_error, so_vong=3)

    asyncio.run(_chinh())
    assert lan["n"] == 2 and loi and "RuntimeError" in loi[0]


def test_liet_ke_hong_khong_lam_chet_vong_dieu_phoi():
    lan = {"n": 0}
    loi: list[str] = []

    async def liet_ke():
        lan["n"] += 1
        raise ConnectionError("CSDL chưa lên")

    async def log_error(s):
        loi.append(s)

    async def _chinh():
        await tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=None,
                                        log_error=log_error, so_vong=3)

    asyncio.run(_chinh())
    assert lan["n"] == 3 and len(loi) == 3


# ------------------------------------------------------------------ ghép thật

def test_adapter_that_va_vong_keo_that_noi_voi_nhau_qua_mot_telegram_gia():
    """
    Các ca trên dùng bot giả để soi từng nhánh. Ca này ghép adapter THẬT với
    vòng kéo THẬT, chỉ thay máy chủ Telegram: hai nửa viết riêng mà lệch tên
    hàm hay hình dạng dữ liệu thì chỉ ca này thấy.
    """
    import json

    import httpx

    from agent.channels.telegram import TelegramAdapter

    token = "123456789:AAExampleTokenKhongCoThat_abcdefghijklmno"
    da_hoi: list[dict] = []

    def telegram_gia(req: httpx.Request) -> httpx.Response:
        assert req.url.path == f"/bot{token}/getUpdates"
        than = json.loads(req.content)
        da_hoi.append(than)
        if len(da_hoi) == 1:
            return httpx.Response(200, json={"ok": True, "result": [{
                "update_id": 700, "message": {
                    "message_id": 9, "date": 1787760000, "text": "còn hàng không shop",
                    "from": {"id": 42, "first_name": "Lan"},
                    "chat": {"id": 42, "type": "private"}}}]})
        raise httpx.ReadError("dừng ca thử")

    da_nhan: list = []

    async def nhan(tin):
        da_nhan.append(tin)

    async def ngu(giay):
        raise asyncio.CancelledError          # lỗi đầu tiên sau lô tin: dừng

    async def tao(account_id):
        return TelegramAdapter(
            account_id=account_id, credentials={"bot_token": token},
            client=httpx.AsyncClient(transport=httpx.MockTransport(telegram_gia),
                                     base_url="https://api.telegram.org"))

    async def ghi(kind, **kw):
        return None

    async def chinh():
        with pytest.raises(asyncio.CancelledError):
            await tg.nhan_mai(ACC, tao_adapter=tao, kho=_Kho(), nhan=nhan, ghi_nhat_ky=ghi,
                              ghi_bo_tin=ghi, ngu=ngu, bao_can_xac_thuc=None)

    asyncio.run(chinh())
    assert [t.text for t in da_nhan] == ["còn hàng không shop"]
    assert (da_nhan[0].account_id, da_nhan[0].customer_ref, da_nhan[0].customer_name) == (ACC, "42", "Lan")
    assert da_hoi[0].get("offset") is None and da_hoi[1]["offset"] == 701


def test_vong_con_vo_lien_tuc_thi_dung_lai_thua_dan_khong_phai_moi_nhip():
    """
    Tài khoản hỏng cấu hình (thiếu khoá, kho khoá sai) làm vòng con vỡ NGAY mỗi
    lần dựng. Dựng lại mỗi nhịp là mỗi 20 giây một dòng lỗi, mãi mãi — bảng
    nhật ký đầy tới mức không ai đọc nữa. Lần đầu dựng lại ngay; sau đó thưa dần.
    """
    a = uuid.uuid4()
    lan = {"n": 0}
    loi: list[str] = []

    async def liet_ke():
        return {a: None}

    async def chay(account_id):
        lan["n"] += 1
        raise RuntimeError("thiếu khoá")

    async def log_error(s):
        loi.append(s)

    async def bao_vo(account_id, ten_loi):
        return None

    async def _chinh():
        await tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=chay,
                                        log_error=log_error, bao_vo=bao_vo, so_vong=14)

    asyncio.run(_chinh())
    assert 3 <= lan["n"] <= 6, f"dựng lại {lan['n']} lần trong 14 nhịp"
    assert len(loi) == lan["n"] or len(loi) == lan["n"] - 1


# ------------------------------------------------------------------ từ lượt soát mã 24.12.2026

def test_tai_khoan_dang_gian_doan_tu_truoc_thi_keo_duoc_la_xanh_lai():
    """
    Cờ "đã báo lỗi" từng chỉ nằm trong bộ nhớ của vòng con. App khởi động lại
    (hoặc đổi token) giữa lúc gián đoạn là vòng mới không biết mình đang nợ
    một lần báo sống lại — kênh nhận tin bình thường mà dashboard đỏ mãi.
    """
    kho = _Kho(AccountStatus.DEGRADED)
    kho, nhat_ky, da_nhan = _chay(_Adapter([[_u(1, "a")]]), kho=kho)
    assert kho.trang_thai == AccountStatus.ACTIVE and da_nhan == ["a"]
    assert ("active", "telegram.ready") in kho.suc_khoe


def test_xac_minh_tay_giua_luc_van_hong_thi_bi_ha_lai_khong_xanh_gia():
    """
    Hai nơi cùng kéo một bot: `getMe` vẫn thành công, nên người trực bấm "Kiểm
    tra kết nối" là tài khoản về xanh — trong khi vòng kéo vẫn 409, không tin
    nào vào. Xanh giả. Vòng kéo phải hạ lại khi thấy mình vẫn hỏng.
    """
    trung = [LoiTelegram(409, "Conflict: terminated by other getUpdates request") for _ in range(4)]
    kho = _Kho()
    goc = kho.record_health
    lan = {"n": 0}

    async def ghi(account_id, *, status, code, detail=None):
        await goc(account_id, status=status, code=code, detail=detail)
        lan["n"] += 1
        if lan["n"] == 1:
            kho.trang_thai = AccountStatus.ACTIVE       # người trực bấm xác minh: getMe ok

    kho.record_health = ghi
    kho, nhat_ky, _ = _chay(_Adapter(trung), kho=kho)
    assert kho.trang_thai == AccountStatus.DEGRADED
    assert kho.suc_khoe.count(("degraded", "telegram.trung_nguoi_nhan")) == 2


def test_dung_vong_con_khong_nuot_lenh_huy_cua_chinh_bo_dieu_phoi():
    """Nuốt mất là lúc tắt ứng dụng, `await task` trong main.py treo mãi."""
    a = uuid.uuid4()
    cac_vong = iter([{a: 1}, {}])
    vao_dong = asyncio.Event() if False else None

    async def _chinh():
        dang_dong = asyncio.Event()

        async def liet_ke():
            return next(cac_vong, {})

        async def chay(account_id):
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                dang_dong.set()
                await asyncio.sleep(0.2)          # đóng kết nối chậm
                raise

        dp = asyncio.create_task(tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=chay))
        await asyncio.wait_for(dang_dong.wait(), 2)   # bộ điều phối đang chờ vòng con dừng
        dp.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(dp, 2)

    assert vao_dong is None
    asyncio.run(_chinh())


def test_vong_con_vo_ba_lan_lien_thi_tai_khoan_khong_con_xanh():
    """Thiếu khoá, kho khoá sai: vòng con vỡ ngay mỗi lần dựng. Chỉ ghi nhật ký là kênh câm mà vẫn xanh."""
    a = uuid.uuid4()
    da_bao: list = []

    async def liet_ke():
        return {a: None}

    async def chay(account_id):
        raise RuntimeError("không giải mã được khoá")

    async def bao_vo(account_id, loi):
        da_bao.append((account_id, loi))

    async def _chinh():
        await tg.vong_nhan_tin_telegram(moi_giay=0.01, liet_ke=liet_ke, chay=chay,
                                        bao_vo=bao_vo, so_vong=40)

    asyncio.run(_chinh())
    assert len(da_bao) == 1 and da_bao[0][0] == a, "báo đúng một lần mỗi chuỗi vỡ"
    assert "RuntimeError" in da_bao[0][1]


def test_token_hong_cua_tai_khoan_DA_TAT_khong_keo_no_ra_khoi_trang_thai_tat():
    """
    Vòng kéo còn chạy dở lúc quản trị bấm Tắt: token hỏng không được ghi
    `reauth_required` đè lên `disabled` — đó là "không tắt", kênh quay lại
    bảng đang dùng và tính vào hạn mức gói mà không ai bấm Bật.
    """
    ad = _Adapter([LoiTelegram(401, "Unauthorized")])
    kho = _Kho(AccountStatus.DISABLED)
    da_bao: list = []

    async def _ghi(kind, **kw):
        pass

    async def _tao(account_id):
        return ad

    async def _bao(account_id, **kw):
        da_bao.append(kw)

    async def _chinh():
        return await tg.nhan_mai(ACC, tao_adapter=_tao, kho=kho, nhan=None, ghi_nhat_ky=_ghi,
                                 ngu=None, bao_can_xac_thuc=_bao)

    assert asyncio.run(_chinh()) == "token_hong"
    assert kho.trang_thai == AccountStatus.DISABLED
    assert da_bao == [], "kênh đã tắt thì không rung chuông đòi xác thực lại"

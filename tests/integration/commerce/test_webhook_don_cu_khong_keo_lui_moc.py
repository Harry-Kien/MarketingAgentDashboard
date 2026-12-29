"""
Webhook vận chuyển của ĐƠN LUỒNG CŨ không được kéo lùi mốc trạng thái.

Đơn luồng cũ (`che_do_giao_dich = 'legacy'`) là đơn của cửa hàng đang chạy
thật ở chế độ mặc định. Hãng phát lại webhook, phát sai thứ tự, hoặc phát
thiếu giờ sự kiện là chuyện thường ngày; đường này trước chỉ có MỘT chốt là
so giờ (`event_time >= cap_nhat_van_chuyen_luc`). Chốt ấy mù ở đúng hai ca:

  · webhook KHÔNG mang giờ đọc được  -> giờ lui về "bây giờ", luôn mới nhất;
  · webhook mang giờ MỚI hơn mốc cũ  -> hãng đóng dấu lại lúc phát lại.

Cả hai ca, một `delivering` tới trễ ghi đè `delivered`; một `delivery_fail`
tới sau `returned` còn sinh việc "gọi khách hẹn giao lại" cho kiện đã về kho.

Mỗi test có CHIỀU NGƯỢC: bản sửa không được biến thành "chặn hết" — chuỗi
đúng thứ tự và các lượt chuyển hợp lệ của hãng (giao lại sau khi giao hỏng,
hoàn hàng) vẫn phải đi tới nơi.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

import asyncpg
import pytest

from agent import db
from agent.commerce import kho
from agent.config import settings
from agent.shipping import service

BI_MAT = "bm-don-cu-khong-lui-moc"
# Mọi mốc "có giờ" nằm trong QUÁ KHỨ: webhook thiếu giờ lui về giờ nhận, tức
# luôn mới hơn tất cả — đúng ca chốt so giờ không bắt được.
T0 = datetime.now(timezone.utc) - timedelta(hours=8)


def _gio(so_gio: float) -> datetime:
    return T0 + timedelta(hours=so_gio)


@asynccontextmanager
async def _csdl(dsn: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(dsn)

    async def codec(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog",
        )

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=6, init=codec)
    cu = db._pool
    db._pool = pool
    try:
        yield pool
    finally:
        db._pool = cu
        await pool.close()


async def _mot_o(sql: str, *tham_so: Any) -> Any:
    dong = await db.fetchrow(sql, *tham_so)
    return None if dong is None else next(iter(dong.values()))


async def _tao_hoi_thoai() -> uuid.UUID:
    tk = (await db.fetchrow(
        "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
        "VALUES ('webchat', 'Web', 'active', $1) RETURNING id", uuid.uuid4().hex))["id"]
    kh = (await db.fetchrow(
        "INSERT INTO contacts (display_name) VALUES ('Khách đơn cũ') RETURNING id"))["id"]
    ma = uuid.uuid4().hex
    diem = (await db.fetchrow(
        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
        "VALUES ($1, $2, $3) RETURNING id", kh, tk, ma))["id"]
    return (await db.fetchrow(
        "INSERT INTO conversations (account_id, channel, external_id, customer_ref, "
        "contact_id, contact_point_id) VALUES ($1, 'webchat', $2, $2, $3, $4) "
        "RETURNING id", tk, ma, kh, diem))["id"]


async def _tao_don_cu(
    *,
    ma_van_don: str | None,
    trang_thai_giao_hang: str | None = "ready_to_pick",
    van_don_da_lay_hang: bool | None = False,
    erp_ma_don: str | None = None,
) -> dict[str, Any]:
    """Đơn luồng cũ đã chốt, đã giữ hàng ở kho Postgres, có hội thoại webchat để báo khách."""
    sku = f"SKU-LUI-{uuid.uuid4().hex[:6].upper()}"
    await db.execute("INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 10)", sku)
    conv = await _tao_hoi_thoai()
    oid = uuid.uuid4()
    ma_don = f"LUI-{oid.hex[:8].upper()}"
    items = [{"ma": sku, "ten": "Serum thử mốc", "don_gia": 150000, "so_luong": 2,
              "thanh_tien": 300000}]
    await db.execute(
        """
        INSERT INTO orders (
            id, ma_don, channel, conversation_id, khach_ten, khach_sdt, khach_dia_chi,
            items, tong_tien, trang_thai, erp_ma_don, ma_van_don, don_vi_van_chuyen,
            trang_thai_giao_hang, van_don_da_lay_hang, erp_van_chuyen_trang_thai
        )
        VALUES ($1, $2, 'webchat', $3, 'Khách thử', '0909000111',
                '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh',
                $4::jsonb, 300000, 'da_chot', $5, $6, 'ghn', $7, $8, $9)
        """,
        oid, ma_don, conv, items, erp_ma_don, ma_van_don, trang_thai_giao_hang,
        van_don_da_lay_hang, "pending" if (erp_ma_don and ma_van_don) else "not_required",
    )
    ok, ly_do = await kho.giu_hang(items, ma_don)
    assert ok, ly_do
    che_do = await _mot_o("SELECT che_do_giao_dich FROM orders WHERE id = $1", oid)
    assert che_do == "legacy", "test này canh ĐƯỜNG ĐƠN CŨ; đơn dựng ra phải là legacy"
    return {"id": oid, "ma_don": ma_don, "ma_van_don": ma_van_don, "conv": conv, "sku": sku}


async def _wh(don: dict[str, Any], status: str, luc: datetime | None, *,
              ma_van_don: str | None = None) -> dict[str, Any]:
    """Một webhook GHN. `luc=None` = hãng không gửi giờ sự kiện."""
    than: dict[str, Any] = {
        "OrderCode": ma_van_don if ma_van_don is not None else (don["ma_van_don"] or ""),
        "ClientOrderCode": don["ma_don"],
        "Status": status,
        "Description": f"mô tả {status}",
    }
    if luc is not None:
        than["Time"] = luc.isoformat()
    return await service.xu_ly_webhook_van_chuyen("ghn", than, {}, query_token=BI_MAT)


async def _anh_chup(don: dict[str, Any]) -> dict[str, Any]:
    """Mọi thứ một webhook có thể đụng tới — "không đổi gì" là hai ảnh chụp bằng nhau."""
    d = await db.fetchrow(
        "SELECT trang_thai, trang_thai_giao_hang, van_don_da_lay_hang, ma_van_don, "
        "erp_van_chuyen_trang_thai, cap_nhat_van_chuyen_luc, "
        "jsonb_array_length(COALESCE(lich_su_giao_hang, '[]'::jsonb)) AS so_moc "
        "FROM orders WHERE id = $1", don["id"])
    ma_vd = str(d["ma_van_don"] or "")
    return {
        **dict(d),
        "ton": await kho.lay(don["sku"]),
        "tin_khach": sorted(r["idempotency_key"] for r in await db.fetch(
            "SELECT idempotency_key FROM outbox_jobs WHERE conversation_id = $1", don["conv"])),
        "viec": sorted(str(r["khoa_chong_trung"]) for r in await db.fetch(
            "SELECT khoa_chong_trung FROM cong_viec WHERE khoa_chong_trung LIKE $1 "
            "OR ($2 <> '' AND khoa_chong_trung LIKE $3)",
            f"%{don['ma_don']}%", ma_vd, f"%{ma_vd}%")),
        "lan_doi_trang_thai": await _mot_o(
            "SELECT count(*) FROM events WHERE kind = 'shipping.status_changed' "
            "AND detail->>'ma_don' = $1", don["ma_don"]),
    }


def _chay(coro):
    return asyncio.run(coro)


@pytest.fixture
def bi_mat(monkeypatch):
    monkeypatch.setattr(settings, "shipping_webhook_secret", BI_MAT)


# ------------------------------------------------------------------ (a) đã giao rồi "đang giao" tới trễ

@pytest.mark.parametrize(
    ("ten_ca", "gio_su_kien_tre"),
    [
        ("gio_cu_hon_moc_da_giao", _gio(1.5)),
        ("khong_kem_gio", None),
        ("hang_dong_dau_lai_gio_moi_hon", _gio(3)),
    ],
)
def test_da_giao_roi_dang_giao_toi_tre_thi_giu_da_giao(csdl_kiem_thu, bi_mat, ten_ca, gio_su_kien_tre):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-LUI-A", erp_ma_don="SAL-LUI-A")
            assert not (await _wh(don, "picked", _gio(1))).get("ignored")
            assert not (await _wh(don, "delivered", _gio(2))).get("ignored")
            # Vòng đồng bộ ERP đã đẩy xong mốc "đã giao". Sự kiện trễ mà lọt là
            # cột này bị kéo về `pending` và ERP nhận lại một trạng thái cũ.
            await db.execute(
                "UPDATE orders SET erp_van_chuyen_trang_thai = 'synced' WHERE id = $1", don["id"])
            truoc = await _anh_chup(don)
            assert truoc["trang_thai_giao_hang"] == "delivered" and truoc["trang_thai"] == "da_giao"
            assert truoc["tin_khach"] == ["vandon-dagiao:GHN-LUI-A"]

            kq = await _wh(don, "delivering", gio_su_kien_tre)

            sau = await _anh_chup(don)
            assert sau["trang_thai_giao_hang"] == "delivered", (
                f"[{ten_ca}] 'delivering' tới trễ đã kéo đơn ĐÃ GIAO lùi về "
                f"{sau['trang_thai_giao_hang']!r}")
            assert kq["ok"] is True and kq.get("ignored") is True
            assert sau == truoc, f"[{ten_ca}] sự kiện bị bỏ qua vẫn để lại dấu: {sau} != {truoc}"

    _chay(kich_ban())


# ------------------------------------------------------------------ (b) phát lại đúng sự kiện cũ

def test_phat_lai_dung_su_kien_cu_khong_doi_gi_khong_bao_khach_lan_hai(csdl_kiem_thu, bi_mat):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            # Chuỗi 1: lấy hàng -> đang giao -> đã giao, rồi hãng phát lại cả ba.
            don = await _tao_don_cu(ma_van_don="GHN-LUI-B1")
            chuoi = [("picking", _gio(1)), ("delivering", _gio(2)), ("delivered", _gio(3))]
            for status, luc in chuoi:
                await _wh(don, status, luc)
            truoc = await _anh_chup(don)
            assert truoc["trang_thai_giao_hang"] == "delivered"
            assert truoc["tin_khach"] == ["vandon-dagiao:GHN-LUI-B1"]
            # `picking` trùng trạng thái ban đầu của đơn nên chỉ có 2 lượt đổi thật.
            assert truoc["lan_doi_trang_thai"] == 2
            for status, luc in [*reversed(chuoi), *chuoi]:
                kq = await _wh(don, status, luc)
                assert kq.get("ignored") is True, f"phát lại {status} không bị bỏ qua: {kq}"
            assert await _anh_chup(don) == truoc

            # Chuỗi 2: giao hỏng rồi hãng phát lại đúng sự kiện giao hỏng — việc
            # "gọi khách hẹn giao lại" không được sinh lần hai, mốc không đổi.
            don2 = await _tao_don_cu(ma_van_don="GHN-LUI-B2")
            await _wh(don2, "delivering", _gio(1))
            await _wh(don2, "delivery_fail", _gio(2))
            truoc2 = await _anh_chup(don2)
            assert truoc2["trang_thai_giao_hang"] == "delivery_failed"
            assert truoc2["viec"] == ["van_chuyen:that_bai:GHN-LUI-B2:delivery_fail"]
            assert (await _wh(don2, "delivery_fail", _gio(2))).get("ignored") is True
            # `delivering` CŨ HƠN mốc giao hỏng: chốt so giờ phải giữ — đây là ca
            # luật chuyển trạng thái KHÔNG bắt được (giao hỏng -> giao lại hợp lệ).
            assert (await _wh(don2, "delivering", _gio(1))).get("ignored") is True
            assert await _anh_chup(don2) == truoc2

    _chay(kich_ban())


# ------------------------------------------------------------------ (c) vận đơn đã huỷ / đã hoàn không bị mở lại

def test_su_kien_cua_van_don_khac_khong_duoc_ap_len_don(csdl_kiem_thu, bi_mat):
    """
    Webhook tìm đơn theo mã vận đơn, không thấy thì lui về MÃ ĐƠN. Vận đơn cũ
    đã huỷ rồi tạo lại thì hãng vẫn có thể phát sự kiện của kiện cũ kèm đúng
    mã đơn ấy — áp vào là đổi trạng thái theo một kiện hàng KHÁC (báo khách
    «đã giao» khi kiện thật còn trên đường). Đơn thương mại đã có chốt này
    (`_xu_ly_webhook_don_thuong_mai`); đơn luồng cũ thì chưa.
    """
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-KIEN-MOI")
            await _wh(don, "delivering", _gio(1))
            truoc = await _anh_chup(don)
            assert truoc["trang_thai_giao_hang"] == "delivering"

            for status in ("delivered", "cancel", "return"):
                kq = await _wh(don, status, _gio(3), ma_van_don="GHN-KIEN-CU")
                sau = await _anh_chup(don)
                assert kq.get("ignored") is True and kq.get("ly_do") == "waybill_mismatch", kq
                assert sau == truoc, f"sự kiện {status!r} của kiện khác vẫn để lại dấu: {sau}"
            # Chuyện này phải có dấu vết để tra, không được im.
            assert await _mot_o(
                "SELECT count(*) FROM events WHERE kind = 'shipping.webhook_ignored' "
                "AND detail->>'ma_don' = $1 AND detail->>'ly_do' = 'waybill_mismatch'",
                don["ma_don"]) == 3

    _chay(kich_ban())


@pytest.mark.parametrize("gio_tre", [None, _gio(5)], ids=["khong_kem_gio", "gio_moi_hon"])
def test_van_don_da_huy_khong_bi_su_kien_giao_do_mo_lai(csdl_kiem_thu, bi_mat, gio_tre):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-LUI-C1")
            assert await kho.lay(don["sku"]) == 8
            await _wh(don, "cancel", _gio(1))
            truoc = await _anh_chup(don)
            # Hàng chưa rời kho -> huỷ vận đơn đã cộng lại tồn và huỷ đơn.
            assert (truoc["trang_thai"], truoc["trang_thai_giao_hang"], truoc["ton"]) == (
                "da_huy", "cancelled", 10)
            assert truoc["van_don_da_lay_hang"] is False

            for status in ("picking", "delivering", "delivery_fail", "returning"):
                kq = await _wh(don, status, gio_tre)
                sau = await _anh_chup(don)
                assert sau["trang_thai_giao_hang"] == "cancelled", (
                    f"{status!r} tới sau đã mở lại vận đơn ĐÃ HUỶ thành "
                    f"{sau['trang_thai_giao_hang']!r}")
                assert kq.get("ignored") is True
                assert sau == truoc, f"{status!r} bị bỏ qua vẫn để lại dấu: {sau} != {truoc}"

    _chay(kich_ban())


@pytest.mark.parametrize("gio_tre", [None, _gio(5)], ids=["khong_kem_gio", "gio_moi_hon"])
def test_don_da_hoan_ve_khong_bi_su_kien_giao_do_mo_lai(csdl_kiem_thu, bi_mat, gio_tre):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(
                ma_van_don="GHN-LUI-C2", trang_thai_giao_hang="returning", van_don_da_lay_hang=True)
            await _wh(don, "returned", _gio(1))
            truoc = await _anh_chup(don)
            assert (truoc["trang_thai"], truoc["trang_thai_giao_hang"]) == ("da_huy", "returned")
            assert truoc["viec"] == [f"don_hang:kiem_hang_hoan:{don['ma_don']}"]

            for status in ("delivering", "delivery_fail", "returning", "cancel"):
                kq = await _wh(don, status, gio_tre)
                sau = await _anh_chup(don)
                assert sau["trang_thai_giao_hang"] == "returned", (
                    f"{status!r} tới sau đã mở lại đơn ĐÃ HOÀN VỀ thành "
                    f"{sau['trang_thai_giao_hang']!r}")
                assert kq.get("ignored") is True
                assert sau == truoc, f"{status!r} bị bỏ qua vẫn để lại dấu: {sau} != {truoc}"

    _chay(kich_ban())


def test_hang_bao_da_giao_van_don_da_huy_thi_giu_moc_nhung_van_goi_nguoi(csdl_kiem_thu, bi_mat):
    """
    Chặn lùi mốc không được nuốt luôn lưới an toàn "hãng giao đơn đã huỷ".

    Vận đơn đã huỷ (tồn đã cộng lại) mà hãng báo ĐÃ GIAO là hàng thật đã tới
    tay khách: mốc giao hàng giữ nguyên `cancelled`, đơn giữ `da_huy`, nhưng
    PHẢI có đúng một việc cho người — phát lại không sinh việc thứ hai.
    """
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-LUI-C3")
            await _wh(don, "cancel", _gio(1))
            truoc = await _anh_chup(don)
            khoa_viec = "don_hang:giao_don_da_huy:GHN-LUI-C3"
            assert khoa_viec not in truoc["viec"]

            for _ in range(2):
                kq = await _wh(don, "delivered", _gio(2))
                assert kq["ok"] is True
            sau = await _anh_chup(don)
            assert (sau["trang_thai"], sau["trang_thai_giao_hang"]) == ("da_huy", "cancelled")
            assert sau["viec"].count(khoa_viec) == 1
            assert sau["tin_khach"] == [], "không được cảm ơn khách cho đơn đã huỷ"
            assert sau["ton"] == truoc["ton"], "hệ thống không tự trừ lại kho"
            assert await _mot_o(
                "SELECT count(*) FROM events WHERE kind = 'shipping.giao_don_da_huy' "
                "AND detail->>'ma_don' = $1", don["ma_don"]) >= 1

    _chay(kich_ban())


def test_dang_giao_khong_bi_keo_ve_cho_lay_hang_va_dang_hoan_khong_ve_dang_giao(csdl_kiem_thu, bi_mat):
    """Lùi mốc giữa hai trạng thái CHƯA kết thúc — cùng luật với đơn thương mại."""
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-LUI-C4")
            await _wh(don, "picked", _gio(1))
            truoc = await _anh_chup(don)
            assert truoc["trang_thai_giao_hang"] == "delivering"
            for gio_tre in (None, _gio(2)):
                kq = await _wh(don, "picking", gio_tre)
                assert kq.get("ignored") is True
                assert await _anh_chup(don) == truoc, "'picking' tới trễ đã kéo đơn về chờ lấy hàng"

            don2 = await _tao_don_cu(ma_van_don="GHN-LUI-C5")
            await _wh(don2, "delivering", _gio(1))
            await _wh(don2, "returning", _gio(2))
            truoc2 = await _anh_chup(don2)
            assert truoc2["trang_thai_giao_hang"] == "returning"
            for status in ("picking", "delivering", "delivery_fail"):
                kq = await _wh(don2, status, None)
                assert kq.get("ignored") is True
                assert await _anh_chup(don2) == truoc2, f"{status!r} tới trễ đã kéo đơn ĐANG HOÀN lùi lại"

    _chay(kich_ban())


def test_su_kien_bi_chan_co_nhat_ky_noi_ro_ly_do_khong_kem_du_lieu_khach(csdl_kiem_thu, bi_mat, caplog):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don="GHN-LUI-LOG")
            await _wh(don, "picked", _gio(1))
            await _wh(don, "delivered", _gio(2))
            caplog.clear()
            with caplog.at_level(logging.INFO, logger="agent.shipping.service"):
                await _wh(don, "delivering", None)
                await _wh(don, "delivered", _gio(1.5))
            return don

    don = _chay(kich_ban())
    dong = [r for r in caplog.records if r.name == "agent.shipping.service"]
    van_ban = "\n".join(r.getMessage() for r in dong)
    assert all(r.levelno == logging.INFO for r in dong) and len(dong) == 2, van_ban
    assert "terminal_delivered" in van_ban and "stale_timestamp" in van_ban
    assert don["ma_don"] in van_ban and "GHN-LUI-LOG" in van_ban
    for rieng_tu in ("0909000111", "Khách thử", "Lê Lợi"):
        assert rieng_tu not in van_ban


# ------------------------------------------------------------------ (d) CHIỀU NGƯỢC: chuyển hợp lệ vẫn tiến

def test_chuoi_dung_thu_tu_va_chuyen_hop_le_cua_hang_van_tien(csdl_kiem_thu, bi_mat):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            # 1. picking -> delivering -> delivered: đóng đơn, cảm ơn khách đúng một lần.
            don = await _tao_don_cu(ma_van_don="GHN-TIEN-1", erp_ma_don="SAL-TIEN-1")
            assert (await _wh(don, "picking", _gio(1))).get("ignored") is True  # trùng mốc đầu
            kq = await _wh(don, "delivering", _gio(2))
            assert kq.get("trang_thai_noi_bo") == "delivering" and not kq.get("ignored")
            a = await _anh_chup(don)
            assert (a["trang_thai_giao_hang"], a["van_don_da_lay_hang"]) == ("delivering", True)
            kq = await _wh(don, "delivered", _gio(3))
            assert kq.get("trang_thai_noi_bo") == "delivered" and not kq.get("ignored")
            a = await _anh_chup(don)
            assert (a["trang_thai"], a["trang_thai_giao_hang"]) == ("da_giao", "delivered")
            assert a["tin_khach"] == ["vandon-dagiao:GHN-TIEN-1"]
            assert a["erp_van_chuyen_trang_thai"] == "pending", "mốc mới phải được đẩy sang ERP"
            assert a["so_moc"] == 2 and a["lan_doi_trang_thai"] == 2

            # 2. giao hỏng -> hãng giao LẠI -> đã giao: không lượt nào bị chặn oan.
            don2 = await _tao_don_cu(ma_van_don="GHN-TIEN-2")
            for status, luc, mong in [
                ("picked", _gio(1), "delivering"),
                ("delivery_fail", _gio(2), "delivery_failed"),
                ("storing", _gio(3), "delivering"),
                ("delivery_fail", _gio(4), "delivery_failed"),
                ("delivering", _gio(5), "delivering"),
                ("delivered", _gio(6), "delivered"),
            ]:
                kq = await _wh(don2, status, luc)
                assert not kq.get("ignored"), f"{status} lúc {luc} bị chặn oan: {kq}"
                assert (await _anh_chup(don2))["trang_thai_giao_hang"] == mong
            a2 = await _anh_chup(don2)
            assert a2["trang_thai"] == "da_giao" and a2["lan_doi_trang_thai"] == 6

            # 3. đang giao -> giao hỏng -> đang hoàn -> đã hoàn: huỷ đơn, sinh việc kiểm hàng,
            #    KHÔNG tự cộng tồn.
            don3 = await _tao_don_cu(ma_van_don="GHN-TIEN-3")
            for status, luc, mong in [
                ("delivering", _gio(1), "delivering"),
                ("delivery_fail", _gio(2), "delivery_failed"),
                ("waiting_to_return", _gio(3), "returning"),
                ("returned", _gio(4), "returned"),
            ]:
                kq = await _wh(don3, status, luc)
                assert not kq.get("ignored"), f"{status} bị chặn oan: {kq}"
                assert (await _anh_chup(don3))["trang_thai_giao_hang"] == mong
            a3 = await _anh_chup(don3)
            assert a3["trang_thai"] == "da_huy" and a3["ton"] == 8
            assert f"don_hang:kiem_hang_hoan:{don3['ma_don']}" in a3["viec"]

            # 4. Hàng đang hoàn mà khách nhận lại: đang hoàn -> đã giao vẫn đóng được đơn.
            don4 = await _tao_don_cu(ma_van_don="GHN-TIEN-4")
            await _wh(don4, "delivering", _gio(1))
            await _wh(don4, "returning", _gio(2))
            assert not (await _wh(don4, "delivered", _gio(3))).get("ignored")
            a4 = await _anh_chup(don4)
            assert (a4["trang_thai"], a4["trang_thai_giao_hang"]) == ("da_giao", "delivered")

            # 5. Đang giao mà hãng huỷ vận đơn: vẫn ghi nhận, sinh việc kiểm kho (hàng đã rời kho).
            don5 = await _tao_don_cu(ma_van_don="GHN-TIEN-5")
            await _wh(don5, "delivering", _gio(1))
            assert not (await _wh(don5, "cancel", _gio(2))).get("ignored")
            a5 = await _anh_chup(don5)
            assert (a5["trang_thai"], a5["trang_thai_giao_hang"], a5["ton"]) == (
                "da_huy", "cancelled", 8)
            assert f"don_hang:kiem_kho_huy_vd:{don5['ma_don']}" in a5["viec"]

            # 6. Webhook thiếu giờ nhưng ĐÚNG chiều vẫn tiến (không phải cứ thiếu giờ là chặn).
            don6 = await _tao_don_cu(ma_van_don="GHN-TIEN-6")
            for status, mong in [("picked", "delivering"), ("delivered", "delivered")]:
                assert not (await _wh(don6, status, None)).get("ignored")
                assert (await _anh_chup(don6))["trang_thai_giao_hang"] == mong

    _chay(kich_ban())


def test_don_chua_co_ma_van_don_van_duoc_gan_ma_tu_webhook_trung_trang_thai(csdl_kiem_thu, bi_mat):
    """Đơn tìm theo mã đơn, chưa có mã vận đơn: sự kiện trùng trạng thái vẫn gắn mã — đúng một lần."""
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            don = await _tao_don_cu(ma_van_don=None)
            kq = await _wh(don, "ready_to_pick", _gio(1), ma_van_don="GHN-GAN-MA")
            assert not kq.get("ignored")
            a = await _anh_chup(don)
            assert (a["ma_van_don"], a["trang_thai_giao_hang"]) == ("GHN-GAN-MA", "ready_to_pick")
            # Phát lại: mã đã gắn rồi, giờ là trùng thật.
            assert (await _wh(don, "ready_to_pick", _gio(1), ma_van_don="GHN-GAN-MA")).get("ignored") is True
            assert await _anh_chup(don) == a

    _chay(kich_ban())


# ------------------------------------------------------------------ tranh chấp: hai webhook cùng lúc

def test_hai_webhook_cung_luc_chi_mot_cai_ghi_va_moc_cuoi_khong_lui(csdl_kiem_thu, bi_mat):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            # Hai `delivered` giống hệt tới cùng lúc: đúng một lượt đổi trạng thái.
            don = await _tao_don_cu(ma_van_don="GHN-DUA-1")
            await _wh(don, "picked", _gio(1))
            kq = await asyncio.gather(*[_wh(don, "delivered", _gio(2)) for _ in range(4)])
            assert sum(1 for k in kq if not k.get("ignored")) == 1, kq
            a = await _anh_chup(don)
            assert (a["trang_thai"], a["trang_thai_giao_hang"]) == ("da_giao", "delivered")
            assert a["lan_doi_trang_thai"] == 2 and a["so_moc"] == 2
            assert a["tin_khach"] == ["vandon-dagiao:GHN-DUA-1"]

            # `delivered` và các `delivering` thiếu giờ đua nhau: cái nào thắng
            # trước thì mốc cuối vẫn phải là ĐÃ GIAO.
            for i in range(4):
                don_i = await _tao_don_cu(ma_van_don=f"GHN-DUA-2{i}")
                await _wh(don_i, "picked", _gio(1))
                await asyncio.gather(
                    _wh(don_i, "delivering", None), _wh(don_i, "delivered", _gio(2)),
                    _wh(don_i, "delivering", None), _wh(don_i, "picking", None),
                )
                a_i = await _anh_chup(don_i)
                assert (a_i["trang_thai"], a_i["trang_thai_giao_hang"]) == ("da_giao", "delivered"), a_i

    _chay(kich_ban())


class _CsdlGia:
    """`db.fetchrow` giả: câu ghi mốc giao không bao giờ trúng dòng nào."""

    def __init__(self, cac_lan_doc: list[dict[str, Any]]) -> None:
        self.cac_lan_doc = cac_lan_doc
        self.so_lan_ghi = 0

    async def fetchrow(self, sql: str, *tham_so: Any) -> dict[str, Any] | None:
        if "UPDATE orders" in sql:
            self.so_lan_ghi += 1
            return None
        return self.cac_lan_doc.pop(0) if len(self.cac_lan_doc) > 1 else self.cac_lan_doc[0]


def _goi_cap_nhat(monkeypatch, gia: _CsdlGia):
    from agent.shipping.models import InternalShippingStatus, WebhookEventResult

    monkeypatch.setattr(service.db, "fetchrow", gia.fetchrow)
    su_kien = WebhookEventResult(
        hop_le=True, ma_don="DH-GIA", ma_van_don="VD-GIA", don_vi="ghn",
        trang_thai_goc="delivered", trang_thai_noi_bo=InternalShippingStatus.DELIVERED,
        mo_ta="", thoi_gian=_gio(2), du_lieu_goc={},
    )
    return service._cap_nhat_trang_thai_giao(
        st_noi_bo=InternalShippingStatus.DELIVERED,
        order={"id": 1, "ma_don": "DH-GIA", "ma_van_don": "VD-GIA"},
        event_time=_gio(2), event=su_kien, provider_name="ghn", da_lay_hang=True,
    )


def test_moc_bi_doi_lien_tuc_thi_no_chu_khong_nuot_su_kien(monkeypatch):
    """Ba lượt liền mốc đều bị tiến trình khác đổi: nổ để hãng phát lại, không lặng lẽ bỏ một mốc thật."""
    gia = _CsdlGia([
        {"trang_thai": "da_chot", "trang_thai_giao_hang": "ready_to_pick", "ma_van_don": "VD-GIA",
         "van_don_da_lay_hang": False, "cap_nhat_van_chuyen_luc": _gio(h)}
        for h in (0.1, 0.2, 0.3, 0.4)
    ])
    with pytest.raises(RuntimeError, match="DH-GIA"):
        _chay(_goi_cap_nhat(monkeypatch, gia))
    assert gia.so_lan_ghi == 3


def test_ghi_khong_trung_dong_nao_du_khong_ai_chen_thi_canh_bao(monkeypatch, caplog):
    """Mốc không đổi mà câu ghi vẫn trượt: không phải tranh chấp — bỏ qua nhưng ở mức CẢNH BÁO."""
    gia = _CsdlGia([
        {"trang_thai": "da_chot", "trang_thai_giao_hang": "delivering", "ma_van_don": "VD-GIA",
         "van_don_da_lay_hang": True, "cap_nhat_van_chuyen_luc": _gio(1)},
    ])
    with caplog.at_level(logging.INFO, logger="agent.shipping.service"):
        assert _chay(_goi_cap_nhat(monkeypatch, gia)) is None
    assert gia.so_lan_ghi == 1
    dong = [r for r in caplog.records if r.name == "agent.shipping.service"]
    assert len(dong) == 1 and dong[0].levelno == logging.WARNING
    assert "khong_ghi_duoc" in dong[0].getMessage()

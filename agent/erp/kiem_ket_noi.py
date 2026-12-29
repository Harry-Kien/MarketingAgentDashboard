"""
Kiểm kết nối kho/ERP — MỘT bộ phép kiểm, hai nơi gọi.

`scripts/integrations/thu_erp.py` in nó ra terminal; `GET /api/erp/kiem-ket-noi` trả nó
cho dashboard. Viết hai lần là hai bộ sẽ lệch nhau, và người vận hành nhận
hai câu trả lời khác nhau cho cùng một câu hỏi.

CHỈ ĐỌC
-------
Không tạo, không sửa, không xoá gì bên ERP. Có test quét mã nguồn canh việc
này — xem `tests/unit/commerce/test_kiem_ket_noi_erp.py`.

BÍ MẬT KHÔNG BAO GIỜ RA KHỎI ĐÂY
--------------------------------
API key và secret không xuất hiện trong kết quả, kể cả dạng rút gọn. Kết quả
này đi qua HTTP tới trình duyệt và hay bị chụp màn hình gửi đi nhờ xem hộ.
"""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, TypeVar

from agent.config import settings
from agent.erp.hop_dong import LoiERP

T = TypeVar("T")

TOT, CANH_BAO, CHAN = "tot", "canh_bao", "chan"

# Lấy bao nhiêu mã đem đối chiếu với danh mục nội bộ. Đủ thấy xu hướng,
# không đủ làm nghẽn một instance đang phục vụ khách.
SO_MA_DOI_CHIEU = 200

# Dưới ngưỡng này thì việc hợp nhất hai nửa dữ liệu sẽ trả rỗng cho phần
# lớn danh mục — coi là CHẶN chứ không phải cảnh báo.
NGUONG_ANH_XA = 0.9

# Trên mức này thì chốt đơn (đọc tồn sống) sẽ để khách thấy chờ.
NGUONG_TRE_MS = 2000

# Frappe mặc định phân trang 20; các mức tròn khác cũng đáng ngờ.
MUC_PHAN_TRANG = (20, 80, 100, 500)


def _muc(ten: str, muc: str, ghi_chu: str, goi_y: str = "", **them) -> dict:
    return {"ten": ten, "trang_thai": muc, "ghi_chu": ghi_chu,
            "goi_y": goi_y, **them}


async def _do(ham: Callable[..., Awaitable[T]], *args: Any) -> tuple[T, float]:
    t0 = time.perf_counter()
    kq = await ham(*args)
    return kq, (time.perf_counter() - t0) * 1000


async def _kiem_bang_gia_da_xac_nhan(g: Any, muc: list[dict]) -> None:
    """Bảng giá nào là giá bán lẻ là việc NGƯỜI xác nhận, gắn với đúng tên bảng."""
    from agent.erp import xac_nhan as _xn

    da = await _xn.da_xac_nhan(g.nguon)
    if da:
        muc.append(_muc(
            "Bảng giá", TOT,
            f"'{g.nguon}' — {da.get('boi', '?')} đã xác nhận là giá bán lẻ "
            f"({str(da.get('luc', ''))[:10]})",
        ))
    else:
        muc.append(_muc(
            "Bảng giá", CANH_BAO,
            f"NGƯỜI phải xác nhận '{g.nguon}' đúng là giá BÁN LẺ",
            "Sai bảng giá thì agent báo giá sỉ cho khách lẻ, rất tự tin. "
            "Với Odoo đây là list_price, CHƯA qua pricelist. "
            "Xác nhận ở màn Kho khi đã kiểm.",
        ))


async def _kiem_ton_kho(nguon: Any, mau: Any, muc: list[dict]) -> None:
    """Tồn kho đọc được từ kho đã cấu hình hay không."""
    from agent import cau_hinh_dong

    try:
        t, tre_ton = await _do(nguon.ton_kho, mau.ma)
    except Exception as exc:  # noqa: BLE001
        t, tre_ton = None, 0.0
        muc.append(_muc("Tồn kho", CANH_BAO,
                        f"{type(exc).__name__}: {exc}"[:150]))
    if t is None:
        muc.append(_muc(
            "Tồn kho", CANH_BAO,
            f"{mau.ma} không có tồn ở kho '{cau_hinh_dong.lay('ERP_MA_KHO')}'",
            "Đúng nếu món này chưa từng nhập kho đó; sai nếu ERP_MA_KHO lệch",
        ))
    else:
        muc.append(_muc("Tồn kho", TOT,
                        f"{t.ban_duoc} bán được tại {t.ma_kho}, {tre_ton:.0f}ms"))


async def _kiem_anh_xa_ma(ds: list[Any], muc: list[dict]) -> None:
    """Mã nội bộ có khớp mã ERP không; lệch nhiều là chặn."""
    from agent.erp.anh_xa import doc_anh_xa, kiem
    from agent.erp.tep import NguonTep

    try:
        noi_bo = [sp.ma for sp in await NguonTep().danh_sach_san_pham()]
        kq = await kiem(noi_bo[:SO_MA_DOI_CHIEU], [sp.ma for sp in ds],
                        doc_anh_xa())
    except Exception as exc:  # noqa: BLE001
        kq = None
        muc.append(_muc("Ánh xạ mã", CANH_BAO,
                        f"chưa đối chiếu được: {type(exc).__name__}"))

    if kq is not None:
        if kq["tong"] == 0:
            muc.append(_muc("Ánh xạ mã", CANH_BAO,
                            "danh mục nội bộ rỗng, chưa đối chiếu được"))
        elif kq["ty_le"] >= NGUONG_ANH_XA:
            muc.append(_muc("Ánh xạ mã", TOT,
                            f"{kq['khop']}/{kq['tong']} mã nội bộ khớp ERP"))
        else:
            muc.append(_muc(
                "Ánh xạ mã", CHAN,
                f"chỉ {kq['khop']}/{kq['tong']} mã khớp ({kq['ty_le']:.0%})",
                "Thiếu: " + ", ".join(kq["thieu"][:8]) +
                " — lập data/anh_xa_ma.json",
            ))


def _kiem_do_tre(tre: float, tre_ds: float, tre_gia: float, muc: list[dict]) -> None:
    """Chốt đơn đọc tồn sống, nên độ trễ là thời gian khách phải chờ."""
    cham = max(tre, tre_ds, tre_gia)
    if cham > NGUONG_TRE_MS:
        muc.append(_muc(
            "Độ trễ", CANH_BAO,
            f"chậm nhất {cham:.0f}ms — chốt đơn đọc tồn SỐNG nên khách sẽ chờ",
            "Cân nhắc nới ERP_NGAT_MACH_GIAY, và đo lại vào giờ cao điểm",
            latency_ms=int(cham),
        ))
    else:
        muc.append(_muc("Độ trễ", TOT,
                        f"chậm nhất {cham:.0f}ms — đủ nhanh cho tồn sống lúc "
                        "chốt đơn", latency_ms=int(cham)))


async def kiem_tat_ca() -> dict:
    """Chạy toàn bộ phép kiểm. Không bao giờ ném — luôn trả một báo cáo.

    Ném ra ngoài thì endpoint trả 500 và người vận hành nhận một trang lỗi
    thay vì biết mình cấu hình thiếu chỗ nào.
    """
    from agent.erp import nha_may

    loai = (settings.erp_loai or "tep").strip().lower()
    muc: list[dict] = []

    try:
        la_adapter = nha_may.la_adapter_erpnext()
    except ValueError as exc:
        muc.append(_muc("Cấu hình", CHAN, str(exc)))
        return _bao_cao(loai, muc)
    if la_adapter:
        return await _kiem_adapter_erpnext(loai)

    if loai == "tep":
        muc.append(_muc(
            "Cấu hình", CHAN,
            "ERP_LOAI vẫn là 'tep' — agent đọc giá và tồn kho từ danh mục của hệ thống",
            "Đặt ERP_LOAI=erpnext hoặc odoo trong .env rồi khởi động lại",
        ))
        return _bao_cao(loai, muc)

    try:
        await nha_may.dong_bo_neu_can()
        # LẤY NGUỒN TỪ CHÍNH CỔNG AGENT ĐANG DÙNG, không dựng nguồn mới.
        #
        # Bản trước gọi `nha_may.tao_nguon()`, tức dựng một đối tượng KHÁC
        # từ cấu hình. Hai hệ quả, cái sau nặng hơn nhiều:
        #
        # 1. Test tiêm cổng giả vào `nha_may._cong` không có tác dụng — ca
        #    `test_kiem_ket_noi_khong_bao_gio_500` tiêm một nguồn HỎNG mà
        #    báo cáo vẫn trả về ERPNext thật, 22 sản phẩm, 295ms. Nó xanh
        #    suốt chỉ vì `ERP_LOAI=tep` thoát sớm ở trên; ngày ai đó nối ERP
        #    thật thì mới lộ ra là nó chưa từng kiểm thứ nó nói đang kiểm.
        #
        # 2. Ở chạy thật, phép kiểm soi một đối tượng KHÁC với đối tượng
        #    phục vụ khách. `Cong` có ngắt mạch: khi ERP hỏng liên tiếp, nó
        #    mở mạch và trả "không biết" cho agent. Nhưng `tao_nguon()` gọi
        #    thẳng, không qua mạch — nên phép kiểm báo XANH trong khi agent
        #    đang không đọc được gì. Đúng nghĩa xanh giả, ngay tại màn hình
        #    người vận hành mở ra để biết hệ thống có ổn không.
        nguon = nha_may.cong().nguon
    except ValueError as exc:
        # Adapter tự kiểm cấu hình lúc dựng, và thông báo của nó đã nói rõ
        # thiếu biến nào cùng lý do biến đó quan trọng.
        muc.append(_muc("Cấu hình", CHAN, str(exc)))
        return _bao_cao(loai, muc)
    except Exception as exc:  # noqa: BLE001
        muc.append(_muc("Cấu hình", CHAN, f"{type(exc).__name__}: {exc}"[:200]))
        return _bao_cao(loai, muc)

    from agent import cau_hinh_dong
    goc = {"erpnext": cau_hinh_dong.lay("ERPNEXT_URL"),
           "odoo": settings.odoo_url}.get(loai, "")
    muc.append(_muc("Nguồn", TOT, f"{nguon.ten} → {goc or '(chưa đặt URL)'}"))

    # --- 1. Nối và xác thực được không -------------------------------
    try:
        song, tre = await _do(nguon.suc_khoe)
    except Exception as exc:  # noqa: BLE001
        muc.append(_muc("Kết nối", CHAN, f"{type(exc).__name__}: {exc}"[:150]))
        return _bao_cao(loai, muc)

    if not song:
        muc.append(_muc(
            "Kết nối", CHAN, f"không xác thực được ({tre:.0f}ms)",
            "ERPNext: kiểm ERPNEXT_URL / API_KEY / API_SECRET · "
            "Odoo: kiểm ODOO_URL / DB / DANG_NHAP / API_KEY",
        ))
        return _bao_cao(loai, muc)
    muc.append(_muc("Kết nối", TOT, f"xác thực OK, {tre:.0f}ms", latency_ms=int(tre)))

    # --- 2. Đọc được danh mục không ----------------------------------
    try:
        ds, tre_ds = await _do(nguon.danh_sach_san_pham)
    except LoiERP as exc:
        muc.append(_muc(
            "Danh mục", CHAN, str(exc)[:150],
            "Tài khoản API cần quyền đọc Item (ERPNext) / product.product (Odoo)",
        ))
        return _bao_cao(loai, muc)
    except Exception as exc:  # noqa: BLE001
        muc.append(_muc("Danh mục", CHAN, f"{type(exc).__name__}: {exc}"[:150]))
        return _bao_cao(loai, muc)

    if not ds:
        muc.append(_muc(
            "Danh mục", CHAN, "đọc được nhưng RỖNG",
            "ERPNext: không Item nào thoả disabled=0 và is_sales_item=1 · "
            "Odoo: không product.product nào thoả active và sale_ok",
        ))
        return _bao_cao(loai, muc)

    mau = ds[0]
    muc.append(_muc(
        "Danh mục", TOT,
        f"{len(ds)} sản phẩm bán được, {tre_ds:.0f}ms · ví dụ "
        f"{mau.ma} — {mau.ten}", so_san_pham=len(ds),
    ))

    # Danh mục bị cắt cụt trông y hệt một cửa hàng nhỏ. Con số tròn trịa là
    # dấu hiệu duy nhất nhìn từ ngoài.
    if len(ds) in MUC_PHAN_TRANG:
        muc.append(_muc(
            "Phân trang", CANH_BAO,
            f"đúng {len(ds)} sản phẩm — trùng một mức phân trang mặc định",
            "Kiểm xem cửa hàng có đúng chừng ấy SKU không",
        ))

    # --- 3. Giá lấy từ bảng nào --------------------------------------
    try:
        g, tre_gia = await _do(nguon.gia, mau.ma)
    except Exception as exc:  # noqa: BLE001
        muc.append(_muc("Giá", CHAN, f"{type(exc).__name__}: {exc}"[:150]))
        return _bao_cao(loai, muc)

    if g is None:
        muc.append(_muc(
            "Giá", CHAN, f"{mau.ma} không tra được giá",
            "ERPNext: ERP_PRICELIST có thể trỏ sai bảng giá · "
            "Odoo: sản phẩm chưa đặt list_price",
        ))
        return _bao_cao(loai, muc)

    muc.append(_muc("Giá", TOT,
                    f"{g.gia_ban:,} {g.don_vi} từ '{g.nguon}', {tre_gia:.0f}ms"))
    # Máy KHÔNG tự biết bảng nào là bảng bán lẻ. Nó phải nói ra và bắt người
    # xác nhận, chứ không được im lặng coi như đúng.
    #
    # Nhưng cảnh báo không bao giờ tắt được thì tệ hơn không có cảnh báo:
    # người vận hành biết mục này LÚC NÀO CŨNG vàng, nên lần sau có một mục
    # vàng THẬT thì mắt họ lướt qua. Xác nhận được thì nó mới còn nghĩa.
    #
    # Xác nhận gắn với ĐÚNG TÊN bảng giá. Đổi ERP_PRICELIST sang bảng khác
    # là cảnh báo quay lại ngay — cái đã xác nhận không còn là cái đang chạy.
    await _kiem_bang_gia_da_xac_nhan(g, muc)

    # --- 4. Tồn kho lấy từ kho nào -----------------------------------
    await _kiem_ton_kho(nguon, mau, muc)

    # --- 5. Mã có khớp danh mục nội bộ không -------------------------
    await _kiem_anh_xa_ma(ds, muc)

    # --- 6. Độ trễ quyết định TTL ------------------------------------
    _kiem_do_tre(tre, tre_ds, tre_gia, muc)

    return _bao_cao(loai, muc)


async def _kiem_adapter_erpnext(loai: str) -> dict:
    """
    Bộ kiểm của chế độ ADAPTER: kho của hệ thống là chính, ERPNext nhận đơn.

    Khác hẳn bộ kiểm «nguồn duy nhất»: ở đây ERPNext không cấp giá hay tồn,
    nên không kiểm bảng giá, kho hay độ trễ đọc. Thứ đáng kiểm là: có GHI tới
    được không, công tắc có bật không, và mã hàng của hệ thống đã có Item bên
    ERPNext chưa — vì hệ thống KHÔNG tự đẩy sản phẩm sang, thiếu Item là lý
    do số một khiến ERPNext từ chối đơn.

    Vẫn CHỈ ĐỌC như cả mô-đun: xác thực và liệt kê Item, không tạo gì.
    """
    from agent import cau_hinh_dong
    from agent.erp import nha_may

    nhan = nha_may.NHAN_CHE_DO["adapter_erpnext"]
    muc: list[dict] = [_muc(
        "Chế độ", TOT,
        f"{nhan} — giá, tồn và danh mục đọc từ kho của hệ thống, KHÔNG từ ERPNext",
    )]
    try:
        await nha_may.dong_bo_ghi_neu_can()
        # Soi đúng CỔNG GHI đang phục vụ, không dựng nguồn mới — cùng lý do
        # `kiem_tat_ca` soi `nha_may.cong()` (xem chú thích dài ở đó).
        nguon = nha_may.cong_ghi().nguon
    except Exception as exc:  # noqa: BLE001 — thiếu URL/khoá thì nói thiếu gì, không 500
        muc.append(_muc("Cấu hình", CHAN, f"{exc}"[:300],
                        "Điền ERPNEXT_URL / API_KEY / API_SECRET, ERP_MA_KHO và "
                        "ERP_PRICELIST ở màn Kết nối"))
        return _bao_cao(loai, muc, che_do="adapter_erpnext")
    muc.append(_muc("Nguồn", TOT,
                    f"{nguon.ten} → {cau_hinh_dong.lay('ERPNEXT_URL') or '(chưa đặt URL)'}"))

    try:
        song, tre = await _do(nguon.suc_khoe)
    except Exception as exc:  # noqa: BLE001
        song, tre = False, 0.0
        muc.append(_muc("Kết nối", CHAN, f"{type(exc).__name__}: {exc}"[:150]))
    else:
        if song:
            muc.append(_muc("Kết nối", TOT, f"xác thực OK, {tre:.0f}ms", latency_ms=int(tre)))
        else:
            muc.append(_muc(
                "Kết nối", CHAN, f"không xác thực được ({tre:.0f}ms)",
                "Kiểm ERPNEXT_URL / API_KEY / API_SECRET. Đơn vẫn chốt bình thường ở "
                "hệ thống và nằm trong hàng chờ đẩy cho tới khi nối được",
            ))

    if settings.erp_ghi_don:
        muc.append(_muc("Đẩy đơn", TOT, "ERP_GHI_DON đang bật — đơn chốt xong được xếp hàng đẩy"))
    else:
        muc.append(_muc(
            "Đẩy đơn", CANH_BAO,
            "ERP_GHI_DON đang TẮT (tạm dừng) — đơn chốt xong KHÔNG sang ERPNext",
            "Đặt ERP_GHI_DON=true. Đơn chốt trong lúc tạm dừng không tự vào hàng chờ",
        ))
    if song:
        await _kiem_ma_hang_ben_erpnext(nguon, muc)
    return _bao_cao(loai, muc, che_do="adapter_erpnext")


async def _kiem_ma_hang_ben_erpnext(nguon: Any, muc: list[dict]) -> None:
    """Mã hàng của hệ thống đã có Item bên ERPNext chưa (item_code phải TRÙNG mã)."""
    from agent.erp.tep import NguonTep

    ten = "Mã hàng bên ERPNext"
    try:
        noi_bo = [sp.ma for sp in await NguonTep().danh_sach_san_pham()]
        ben_erp = {sp.ma for sp in await nguon.danh_sach_san_pham()}
    except Exception as exc:  # noqa: BLE001
        muc.append(_muc(ten, CANH_BAO,
                        f"chưa đối chiếu được: {type(exc).__name__}: {exc}"[:150],
                        "Tài khoản API cần quyền đọc Item"))
        return
    thieu = [m for m in noi_bo if m not in ben_erp]
    if not noi_bo:
        muc.append(_muc(ten, CANH_BAO, "danh mục của hệ thống rỗng, chưa đối chiếu được"))
    elif not thieu:
        muc.append(_muc(ten, TOT, f"{len(noi_bo)}/{len(noi_bo)} mã hàng đã có Item bên ERPNext"))
    else:
        muc.append(_muc(
            ten, CANH_BAO,
            f"{len(thieu)}/{len(noi_bo)} mã hàng CHƯA có Item bán được bên ERPNext: "
            + ", ".join(thieu[:8]) + ("…" if len(thieu) > 8 else ""),
            "Đơn có mã này sẽ bị ERPNext từ chối (đơn bên này vẫn nguyên, chờ «Đẩy "
            "lại»). Tạo Item bên ERPNext với item_code TRÙNG mã hàng — hệ thống "
            "không tự đẩy sản phẩm sang",
        ))


def _bao_cao(loai: str, muc: list[dict], *, che_do: str = "") -> dict:
    from agent import cau_hinh_dong

    co_chan = any(m["trang_thai"] == CHAN for m in muc)
    co_canh = any(m["trang_thai"] == CANH_BAO for m in muc)
    them: dict = {}
    if che_do:
        # Chỉ có ở chế độ adapter: giao diện dựa vào đây để KHÔNG gọi báo cáo
        # này là «sẵn sàng ĐỌC» — ở adapter ERPNext không được đọc giá/tồn.
        from agent.erp import nha_may

        them = {"che_do": che_do, "che_do_nhan": nha_may.NHAN_CHE_DO.get(che_do, che_do)}
    return {
        **them,
        "erp_loai": loai,
        "ghi_don": bool(settings.erp_ghi_don),
        "ma_kho": cau_hinh_dong.lay("ERP_MA_KHO") or "",
        "pricelist": cau_hinh_dong.lay("ERP_PRICELIST") or "",
        "trang_thai": CHAN if co_chan else (CANH_BAO if co_canh else TOT),
        "san_sang": not co_chan,
        "muc": muc,
    }

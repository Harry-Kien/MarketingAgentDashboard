"""
Canh ranh giới giữa các tầng của `agent/`, để cấu trúc không trôi ngược lại.

VÌ SAO ĐO CẢ IMPORT TRONG THÂN HÀM
----------------------------------
Trước đợt dọn này, gần một phần tư số mô-đun nằm trong một vòng phụ thuộc mà
không ai thấy: nó được giấu bằng `from agent... import` đặt trong thân hàm.
Máy chủ vẫn lên, test vẫn xanh — chỉ có người sửa là không biết sửa chỗ này
thì hỏng chỗ nào. Đo riêng import ở đầu tệp là đo đúng phần đã được giấu.

VÌ SAO LÀ TRẦN CHỈ-GIẢM
-----------------------
Hai con số (độ dài hàm, câu SQL trong tầng API) không về 0 được trong một đợt.
Đặt trần đúng bằng hiện trạng thì phần còn lại không chặn ai, mà phần mới thêm
thì phải đặt đúng chỗ. Hạ được thì hạ trần theo; ĐỪNG nâng trần để qua test.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
AGENT = ROOT / "agent"

# Số dòng MÃ (bỏ dòng trống, chú thích, docstring) tối đa của một hàm.
TRAN_DONG_MA = 120
# Vòng lặp mô hình ↔ công cụ là MỘT máy trạng thái: lý do chuyển người, mã
# lưới và cờ dữ liệu đều phải giữ nguyên nhân ĐẦU TIÊN qua các vòng. Cắt nó ra
# là rải trạng thái ấy qua nhiều hàm, đúng chỗ ít được phép sai nhất.
HAM_DAI_CO_LY_DO = {
    "agent/ai_agent/agent.py:_vong_lap_mo_hinh": 154,
    # NỢ MANG VỀ CÙNG LƯỢT GỘP NHÁNH feat/kn052-commerce (27.12.2026) — 22 hàm.
    #
    # Đây là các hàm GIAO DỊCH nhiều bước của tầng thương mại B1-Lean: mở giao
    # dịch PostgreSQL ngắn, đóng lại, gọi ERPNext, rồi mở giao dịch thứ hai để
    # ghi kết quả — thứ tự các bước và chỗ đóng/mở giao dịch chính là phần đúng
    # sai của chúng (giữ chỗ kho, lệnh bền vững, hoàn voucher, gộp/tách hồ sơ,
    # xoá dữ liệu cá nhân). Tách theo bước mà KHÔNG có ERPNext kiểm thử để chạy
    # lại là tách mù: test hiện có giả ERPNext bằng adapter tay, không bắt được
    # một bước bị đổi chỗ so với lời gọi thật. Hai hàm chỉ ĐỌC của cùng lượt
    # (`danh_sach_don_hang_thuong_mai`, `lay_chi_tiet_ton_kho_sku`) đã tách
    # được và không nằm ở đây.
    #
    # Trần mỗi hàm = đúng số dòng lúc gộp. Chốt MỘT CHIỀU: không hàm nào được
    # dài thêm, hàm nào ngắn xuống dưới 120 thì phải xoá khỏi bảng (dòng assert
    # cuối `test_khong_ham_nao_dai_qua_tran` bắt việc đó). Trả nợ khi có môi
    # trường ERPNext kiểm thử; ĐỪNG nâng số nào ở đây để qua test.
    "agent/commerce/don_hang_truy_van.py:chi_tiet_don_hang_thuong_mai": 278,
    "agent/commerce/kho_hoan_tat.py:_hoan_tat_ket_qua_kiem_ke_trong_pg": 180,
    "agent/commerce/kho_kiem_ke.py:kiem_ke_kho_co_bang_chung": 202,
    "agent/commerce/kho_kiem_ke.py:mo_khoa_ton_kho_co_kiem_soat": 212,
    "agent/commerce/kho_nhap.py:nhap_kho_nguyen_tu": 227,
    "agent/commerce/reconcile_worker.py:thuc_thi_doi_soat_lenh_da_claim": 251,
    "agent/commerce/service.py:ap_dung_ket_qua_lenh_da_xac_thuc": 369,
    "agent/commerce/service.py:ban_giao_xuat_kho": 267,
    "agent/commerce/service.py:duyet_va_xac_nhan_don": 524,
    "agent/commerce/service.py:gan_bang_chung_xac_nhan_khach": 178,
    "agent/commerce/service.py:huy_don_truoc_ban_giao": 408,
    "agent/commerce/service.py:sua_don_truoc_ban_giao": 366,
    "agent/commerce/service.py:tao_bao_gia_song": 196,
    "agent/commerce/service.py:tao_order_request_cho_duyet": 134,
    "agent/commerce/thanh_toan.py:ghi_nhan_thanh_toan_don_hang": 176,
    "agent/customers/identity.py:apply_merge": 372,
    "agent/customers/identity.py:apply_unmerge": 420,
    "agent/erp/thuong_mai_v2.py:an_danh_khach_v2": 131,
    "agent/erp/thuong_mai_v2.py:bao_dam_khach_v2": 161,
    "agent/erp/thuong_mai_v2.py:doc_tong_quan_ton_kho_v2": 270,
    "agent/security/du_lieu_ca_nhan.py:tiep_tuc_hoan_tat_phieu_xoa_treo": 168,
    "agent/security/du_lieu_ca_nhan.py:xoa": 257,
}

TRAN_SQL_TRONG_API = 308
GOI_CSDL = {"fetch", "fetchrow", "fetchval", "execute", "executemany", "acquire"}

# Ngoài `agent/api` mà được biết tới HTTP, mỗi tệp một lý do.
DUOC_BIET_HTTP = {
    "agent/main.py",                    # điểm vào, dựng app
    "agent/quan_sat.py",                # endpoint /metrics của chính nó
    "agent/channels/webhook_meta.py",   # xác minh chữ ký webhook, từ chối bằng mã HTTP
    "agent/ket_noi_tich_hop.py",        # dựng gói tải xuống
}


def _tep() -> dict[str, Path]:
    ra = {}
    for p in AGENT.rglob("*.py"):
        ten = p.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
        ra[ten.removesuffix(".__init__")] = p
    return ra


def _nhap(ten: str, p: Path, tat_ca: set[str]) -> set[str]:
    """Mọi mô-đun `agent.*` được nhập, kể cả trong thân hàm; bỏ `TYPE_CHECKING`."""
    goi = ten if p.name == "__init__.py" else ten.rpartition(".")[0]
    ra: set[str] = set()

    def di(nut: ast.AST) -> None:
        for con in ast.iter_child_nodes(nut):
            if isinstance(con, ast.If) and "TYPE_CHECKING" in ast.dump(con.test):
                continue
            if isinstance(con, ast.Import):
                ra.update(a.name for a in con.names)
            elif isinstance(con, ast.ImportFrom):
                goc = con.module or ""
                if con.level:
                    phan = goi.split(".")[:len(goi.split(".")) - con.level + 1]
                    goc = ".".join(phan + ([goc] if goc else []))
                for a in con.names:
                    ra.add(f"{goc}.{a.name}" if f"{goc}.{a.name}" in tat_ca else goc)
            di(con)

    di(ast.parse(p.read_text(encoding="utf-8")))
    return {x for x in ra if x in tat_ca and x != ten}


def _do_thi() -> dict[str, set[str]]:
    tep = _tep()
    return {ten: _nhap(ten, p, set(tep)) for ten, p in tep.items()}


def _vong(do_thi: dict[str, set[str]]) -> list[str] | None:
    """Một vòng phụ thuộc cụ thể, hoặc None — trả cả đường đi để biết sửa đâu."""
    xong: set[str] = set()
    for goc in sorted(do_thi):
        if goc in xong:
            continue
        duong = [goc]
        dang = {goc}
        ngan_xep = [iter(sorted(do_thi[goc]))]
        while ngan_xep:
            ke = next(ngan_xep[-1], None)
            if ke is None:
                ngan_xep.pop()
                het = duong.pop()
                dang.discard(het)
                xong.add(het)
            elif ke in dang:
                return [*duong[duong.index(ke):], ke]
            elif ke not in xong:
                duong.append(ke)
                dang.add(ke)
                ngan_xep.append(iter(sorted(do_thi[ke])))
    return None


def test_khong_con_vong_phu_thuoc():
    vong = _vong(_do_thi())
    assert vong is None, (
        "Vòng phụ thuộc: " + " → ".join(vong or [])
        + "\nTách phần dùng chung xuống một mô-đun lá; đừng giấu bằng import trong thân hàm."
    )


def test_bo_do_bat_duoc_vong_that():
    """Phép đo hỏng thì test trên xanh mãi — nên phải thử nó với một vòng có thật."""
    assert _vong({"a": {"b"}, "b": {"c"}, "c": {"a"}}) == ["a", "b", "c", "a"]
    assert _vong({"a": {"b", "c"}, "b": {"c"}, "c": set()}) is None
    # Import trong thân hàm phải được thấy: `run_tool` nhập `uy_quyen` trong hàm.
    assert "agent.ai_agent.uy_quyen" in _do_thi()["agent.ai_agent.tools"]


def test_nghiep_vu_khong_phu_thuoc_tang_api():
    """Nghiệp vụ gọi ngược lên route thì worker và CLI phải kéo cả máy chủ theo."""
    sai = {
        ten: sorted(x for x in nhap if x == "agent.main" or x.startswith("agent.api"))
        for ten, nhap in _do_thi().items()
        if ten != "agent.main" and not ten.startswith("agent.api")
    }
    assert not {k: v for k, v in sai.items() if v}


def test_nghiep_vu_khong_biet_toi_http():
    biet = set()
    for p in AGENT.rglob("*.py"):
        ten = p.relative_to(ROOT).as_posix()
        if ten.startswith("agent/api/"):
            continue
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            ds = ([a.name for a in n.names] if isinstance(n, ast.Import)
                  else [n.module or ""] if isinstance(n, ast.ImportFrom) else [])
            if any(x.split(".")[0] in ("fastapi", "starlette") for x in ds):
                biet.add(ten)
    assert biet <= DUOC_BIET_HTTP, f"Nghiệp vụ ném lỗi HTTP: {sorted(biet - DUOC_BIET_HTTP)}"
    assert DUOC_BIET_HTTP <= biet, f"Danh sách miễn trừ đã cũ: {sorted(DUOC_BIET_HTTP - biet)}"


def _dong_ma(ham: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    than = ham.body[1:] if ast.get_docstring(ham) else ham.body
    return len({n.lineno for cau in than for n in ast.walk(cau)
                if isinstance(n, (ast.stmt, ast.expr))})


def test_khong_ham_nao_dai_qua_tran():
    dai = {}
    for p in AGENT.rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                so = _dong_ma(n)
                if so > TRAN_DONG_MA:
                    dai[f"{p.relative_to(ROOT).as_posix()}:{n.name}"] = so
    moi = {k: v for k, v in dai.items() if v > HAM_DAI_CO_LY_DO.get(k, 0)}
    assert not moi, f"Hàm dài quá {TRAN_DONG_MA} dòng mã, tách theo bước: {moi}"
    assert set(HAM_DAI_CO_LY_DO) == set(dai), "Danh sách miễn trừ đã cũ"


def _dem_goi_csdl(nguon: str) -> int:
    return sum(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in GOI_CSDL
        for n in ast.walk(ast.parse(nguon))
    )


def test_sql_trong_tang_api_chi_duoc_giam():
    assert _dem_goi_csdl("async def f(c):\n    await c.fetch('SELECT 1')") == 1
    tong = sum(_dem_goi_csdl(p.read_text(encoding="utf-8")) for p in (AGENT / "api").rglob("*.py"))
    assert tong <= TRAN_SQL_TRONG_API, (
        f"Tầng API có {tong} lời gọi CSDL, trần là {TRAN_SQL_TRONG_API}. "
        "Đặt câu truy vấn mới ở mô-đun của miền (vd. agent/commerce/doc_don.py), route chỉ gọi."
    )


def test_moi_chu_bo_dem_da_dang_ky():
    """Đổi khoá trên dashboard mà bộ đệm không được xoá là chạy tiếp bằng khoá CŨ, im lặng."""
    import agent.main  # noqa: F401 — nạp đủ các mô-đun tự đăng ký
    from agent import cau_hinh_dong, nhat_ky

    dung_dang_ky = {
        p.relative_to(ROOT).as_posix()
        for p in AGENT.rglob("*.py")
        if "cau_hinh_dong.dang_ky_huy_cache(" in p.read_text(encoding="utf-8")
    }
    assert dung_dang_ky >= {
        "agent/ai_agent/llm.py", "agent/erp/nha_may.py", "agent/channels/registry.py",
        "agent/shipping/ghn.py", "agent/tri_thuc/google_api.py",
    }
    assert len(cau_hinh_dong._CACHE_DI_THEO) == len(dung_dang_ky)
    assert "cau_hinh_dong" in nhat_ky._NGUON_BI_MAT


def test_cong_huy_van_don_da_dang_ky_va_thieu_thi_no(monkeypatch):
    """
    Thương mại gọi "huỷ vận đơn ở hãng" qua điểm đăng ký thay vì nhập
    `agent.shipping.service` (vòng phụ thuộc). Đảo chiều kiểu này có một cách
    hỏng im lặng: không ai đăng ký, bước huỷ vận đơn bị bỏ qua, đơn huỷ trên
    ERPNext trong khi hãng vẫn tới lấy hàng. Hai nửa phải cùng đúng.
    """
    import pytest

    import agent.main  # noqa: F401 — điểm vào thật của máy chủ phải tự kéo theo phía đăng ký
    from agent.commerce import cong_van_chuyen
    from agent.shipping import service as shipping_service

    assert (cong_van_chuyen.lay_ham_huy_van_don_o_hang()
            is shipping_service._huy_van_don_o_hang_cho_thuong_mai)

    # Thiếu đăng ký là NỔ, không phải một hàm rỗng trả "đã huỷ".
    monkeypatch.setattr(cong_van_chuyen, "_HAM_HUY_VAN_DON_O_HANG", None)
    with pytest.raises(RuntimeError, match="THIEU_DANG_KY_CONG_VAN_CHUYEN"):
        cong_van_chuyen.lay_ham_huy_van_don_o_hang()


def test_huy_don_lay_cong_van_chuyen_truoc_khi_roi_giao_dich_khoa_don():
    """
    `huy_don_truoc_ban_giao` phải hỏi điểm đăng ký NGAY TRONG giao dịch khoá đơn.
    Hỏi sau khi giao dịch ấy đã đóng thì thiếu đăng ký để lại đơn kẹt ở
    `cancel_pending` — và không được nhập thẳng `agent.shipping.service` nữa.
    """
    nguon = (AGENT / "commerce" / "service.py").read_text(encoding="utf-8")
    ham = next(n for n in ast.walk(ast.parse(nguon))
               if isinstance(n, ast.AsyncFunctionDef) and n.name == "huy_don_truoc_ban_giao")
    than = ast.get_source_segment(nguon, ham) or ""
    vt_lay = than.index("cong_van_chuyen.lay_ham_huy_van_don_o_hang()")
    assert vt_lay < than.index("# PG TX 1 ĐÃ ĐÓNG!") < than.index("await huy_van_don_o_hang(")
    assert "agent.shipping.service" not in _do_thi()["agent.commerce.service"]


def test_patch_ham_huy_van_don_o_shipping_van_toi_thuong_mai(monkeypatch):
    """Đăng ký thẳng đối tượng hàm là giữ bản cũ mãi: test thay hàm ở `shipping.service` sẽ không tới nơi gọi."""
    import asyncio

    from agent.commerce import cong_van_chuyen
    from agent.shipping import service as shipping_service

    async def gia(**tham_so):
        return {"cancelled": True, "du_lieu_goc": tham_so}

    monkeypatch.setattr(shipping_service, "goi_hang_huy_van_don_truoc_huy_don", gia)
    kq = asyncio.run(cong_van_chuyen.lay_ham_huy_van_don_o_hang()(ma_van_don="VD1"))
    assert kq == {"cancelled": True, "du_lieu_goc": {"ma_van_don": "VD1"}}

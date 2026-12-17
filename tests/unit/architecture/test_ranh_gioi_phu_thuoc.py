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
HAM_DAI_CO_LY_DO = {"agent/ai_agent/agent.py:_vong_lap_mo_hinh": 154}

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

"""
API cho mục Cài đặt API trên dashboard.

BA LUẬT
-------
1. Không có đường nào trả giá trị bí mật ra ngoài. `GET` chỉ trả bốn ký tự
   cuối; test đặt một khoá rồi tìm chuỗi ấy trong toàn bộ phản hồi.
2. `kiem-tra` chạy bằng giá trị NGƯỜI VỪA GÕ, gộp đè lên giá trị hiện hành,
   và KHÔNG lưu gì. Người dùng phải thấy khoá sống hay chết trước khi bấm Lưu.
3. Chỉ quản trị viên ghi; nhân viên xem được trạng thái để biết vì sao agent
   im lặng.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from agent import cau_hinh_dong
from agent.ai_agent import llm
from agent.erp.erpnext import NguonErpNext
from agent.shipping import ghn, ghtk

from agent.api.phu_thuoc import can_quyen

router = APIRouter(prefix="/api/cai-dat-api", tags=["cai-dat-api"])

NHOM_HOP_LE = ("model", "erp", "van_chuyen", "google")


class GiaTriIn(BaseModel):
    gia_tri: str = Field(min_length=1, max_length=4000)


class KiemTraIn(BaseModel):
    nhom: str
    gia_tri: dict[str, str] = Field(default_factory=dict)


def _actor(user: dict) -> str:
    return str(user.get("ten_dang_nhap") or user.get("id") or "quan_tri")


def _hien_hanh(khoa: str, ghi_de: dict[str, str]) -> str:
    v = str(ghi_de.get(khoa) or "").strip()
    return v or cau_hinh_dong.lay(khoa)


def _che(chi_tiet: str, *bi_mat: str) -> str:
    """Xoá mọi lần khoá bí mật xuất hiện lại trong thông báo lỗi.

    Phòng khi provider (hay traceback của thư viện HTTP) echo nguyên văn khoá
    vào thông điệp lỗi — `chi_tiet` này chảy thẳng lên dashboard và vào log.
    Ngưỡng 8 ký tự để tránh che nhầm chuỗi ngắn tình cờ trùng (vd rỗng, "y").
    """
    for kh in bi_mat:
        if kh and len(kh) >= 8:
            chi_tiet = chi_tiet.replace(kh, "···")
    return chi_tiet


def _loi_csdl_chua_ghi_de(cac_khoa: tuple[str, ...], ghi_de: dict[str, str]) -> str | None:
    for k in cac_khoa:
        if not k or str(ghi_de.get(k) or "").strip():
            continue
        loi = cau_hinh_dong.loi_doc(k)
        if loi:
            return f"{cau_hinh_dong.DANH_MUC[k].nhan}: {loi}"
    return None


async def kiem_nhom(nhom: str, ghi_de: dict[str, str]) -> dict[str, Any]:
    """Kiểm một nhóm bằng giá trị gửi lên đè lên hiện hành. Không lưu.

    `khoa_da_kiem` liệt kê đúng những khoá bí mật đã THỰC SỰ được đưa vào
    lệnh gọi kiểm tra — không phải mọi khoá bí mật của nhóm. Nhóm "model"
    chỉ probe một trong hai khoá (theo provider); khoá còn lại chưa hề được
    gửi đi thì không được phép nhận kết quả "đạt"/"hỏng" của khoá kia — đó
    là xanh giả (CLAUDE.md: xanh giả nguy hiểm hơn đỏ giả). `kiem_tra` dùng
    danh sách này để biết ghi kết quả vào đúng khoá nào.
    """
    if nhom == "model":
        loi_p = _loi_csdl_chua_ghi_de(("LLM_PROVIDER",), ghi_de)
        if loi_p:
            return {"ok": False, "chi_tiet": loi_p, "ms": 0, "khoa_da_kiem": []}
        p = _hien_hanh("LLM_PROVIDER", ghi_de) or "gemini"
        if p == "gemini_api":
            khoa_da_kiem = ["GEMINI_API_KEY"]
        elif p == "anthropic":
            khoa_da_kiem = ["ANTHROPIC_API_KEY"]
        elif p == "openai":
            khoa_da_kiem = ["OPENAI_API_KEY"]
        else:
            # gemini / vertex: xác thực qua gcloud trên máy, không qua API key.
            khoa_da_kiem = []
        loi_csdl = _loi_csdl_chua_ghi_de(
            tuple(khoa_da_kiem) + ("MODEL_CHEAP",) + (("OPENAI_BASE_URL",) if p == "openai" else ()),
            ghi_de,
        )
        if loi_csdl:
            return {"ok": False, "chi_tiet": loi_csdl, "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        khoa = _hien_hanh(khoa_da_kiem[0], ghi_de) if khoa_da_kiem else ""
        them_llm: dict[str, Any] = {}
        if p == "openai":
            base_url = _hien_hanh("OPENAI_BASE_URL", ghi_de)
            if base_url:
                try:
                    cau_hinh_dong.kiem_gia_tri("OPENAI_BASE_URL", base_url)
                except cau_hinh_dong.KhoaKhongHopLe as exc:
                    return {"ok": False, "chi_tiet": str(exc), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
            them_llm["base_url"] = base_url
        ok, chi_tiet, ms = await llm.kiem_khoa(
            provider_name=p,
            api_key=khoa,
            model=_hien_hanh("MODEL_CHEAP", ghi_de),
            **them_llm,
        )
        return {"ok": ok, "chi_tiet": _che(chi_tiet, khoa), "ms": ms, "khoa_da_kiem": khoa_da_kiem}
    if nhom == "erp":
        khoa_da_kiem = ["ERPNEXT_API_KEY", "ERPNEXT_API_SECRET"]
        loi_csdl = _loi_csdl_chua_ghi_de(
            ("ERPNEXT_URL", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET", "ERP_MA_KHO", "ERP_PRICELIST"),
            ghi_de,
        )
        if loi_csdl:
            return {"ok": False, "chi_tiet": loi_csdl, "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        goc = _hien_hanh("ERPNEXT_URL", ghi_de)
        if goc:
            try:
                cau_hinh_dong.kiem_gia_tri("ERPNEXT_URL", goc)
            except cau_hinh_dong.KhoaKhongHopLe as exc:
                return {"ok": False, "chi_tiet": str(exc), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        api_key = _hien_hanh("ERPNEXT_API_KEY", ghi_de)
        api_secret = _hien_hanh("ERPNEXT_API_SECRET", ghi_de)
        try:
            nguon = NguonErpNext(
                goc=goc,
                api_key=api_key,
                api_secret=api_secret,
                ma_kho=_hien_hanh("ERP_MA_KHO", ghi_de) or None,
                pricelist=_hien_hanh("ERP_PRICELIST", ghi_de) or None,
            )
            song = await nguon.suc_khoe()
        except ValueError as exc:
            # Adapter tự kiểm cấu hình lúc dựng và nói rõ thiếu gì.
            return {"ok": False, "chi_tiet": _che(str(exc)[:200], api_key, api_secret), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "chi_tiet": _che(f"{type(exc).__name__}: {exc}"[:200], api_key, api_secret), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        return {"ok": bool(song), "chi_tiet": "ERPNext xác thực được" if song else "ERPNext từ chối xác thực", "ms": 0, "khoa_da_kiem": khoa_da_kiem}
    if nhom == "van_chuyen":
        # Kiểm GHTK khi cửa hàng chạy GHTK, hoặc khi chỉ có token GHTK. Kiểm
        # GHN cho một cửa hàng dùng GHTK là báo đỏ một hãng họ không dùng.
        tk_ghtk = _hien_hanh("GHTK_TOKEN", ghi_de)
        hang_hh = (cau_hinh_dong.lay("SHIPPING_PROVIDER") or "").strip().lower()
        if tk_ghtk and (hang_hh == "ghtk" or not _hien_hanh("GHN_TOKEN", ghi_de)):
            loi_csdl = _loi_csdl_chua_ghi_de(("GHTK_API_URL", "GHTK_TOKEN", "GHTK_MA_DOI_TAC"), ghi_de)
            if loi_csdl:
                return {"ok": False, "chi_tiet": loi_csdl, "ms": 0, "khoa_da_kiem": ["GHTK_TOKEN"]}
            ghtk_url = _hien_hanh("GHTK_API_URL", ghi_de)
            if ghi_de.get("GHTK_API_URL"):
                try:
                    cau_hinh_dong.kiem_gia_tri("GHTK_API_URL", ghtk_url)
                except cau_hinh_dong.KhoaKhongHopLe as exc:
                    return {"ok": False, "chi_tiet": str(exc), "ms": 0, "khoa_da_kiem": ["GHTK_TOKEN"]}
            ok, chi_tiet, ms = await ghtk.kiem_ket_noi(
                token=tk_ghtk, ma_doi_tac=_hien_hanh("GHTK_MA_DOI_TAC", ghi_de),
                api_url=ghtk_url or None,
            )
            return {"ok": ok, "chi_tiet": _che(chi_tiet, tk_ghtk), "ms": ms,
                    "khoa_da_kiem": ["GHTK_TOKEN"]}
        khoa_da_kiem = ["GHN_TOKEN"]
        loi_csdl = _loi_csdl_chua_ghi_de(("GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"), ghi_de)
        if loi_csdl:
            return {"ok": False, "chi_tiet": loi_csdl, "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        token = _hien_hanh("GHN_TOKEN", ghi_de)
        ghn_url = _hien_hanh("GHN_API_URL", ghi_de)
        if ghi_de.get("GHN_API_URL"):
            try:
                cau_hinh_dong.kiem_gia_tri("GHN_API_URL", ghn_url)
            except cau_hinh_dong.KhoaKhongHopLe as exc:
                return {"ok": False, "chi_tiet": str(exc), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        ok, chi_tiet, ms = await ghn.kiem_ket_noi(
            token=token,
            shop_id=_hien_hanh("GHN_SHOP_ID", ghi_de),
            api_url=ghn_url or None,
        )
        return {"ok": ok, "chi_tiet": _che(chi_tiet, token), "ms": ms, "khoa_da_kiem": khoa_da_kiem}
    if nhom == "google":
        khoa_da_kiem = ["GOOGLE_SERVICE_ACCOUNT_JSON"]
        loi_csdl = _loi_csdl_chua_ghi_de(("GOOGLE_SERVICE_ACCOUNT_JSON",), ghi_de)
        if loi_csdl:
            return {"ok": False, "chi_tiet": loi_csdl, "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        from agent.tri_thuc import google_api

        tho = _hien_hanh("GOOGLE_SERVICE_ACCOUNT_JSON", ghi_de)
        try:
            khoa_dv = google_api.doc_khoa(tho)
            async with google_api.tao_client() as client:
                # Lấy token mới bằng đúng khoá đang kiểm — không dùng token
                # cache của khoá đang lưu, kẻo khoá mới hỏng mà báo "đạt".
                google_api.xoa_cache_token()
                await google_api.lay_token(client, khoa_dv)
        except google_api.GoogleChuaCauHinh as exc:
            return {"ok": False, "chi_tiet": str(exc), "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "chi_tiet": _che(f"{type(exc).__name__}: {exc}"[:200], tho),
                    "ms": 0, "khoa_da_kiem": khoa_da_kiem}
        finally:
            google_api.xoa_cache_token()
        return {"ok": True, "chi_tiet": f"Google cấp token cho {khoa_dv.client_email}",
                "ms": 0, "khoa_da_kiem": khoa_da_kiem}
    raise HTTPException(422, f"nhóm không hợp lệ: {nhom!r}")


@router.get("")
async def liet_ke(_: dict = Depends(can_quyen("cau_hinh.doc"))) -> dict[str, Any]:
    await cau_hinh_dong.dong_bo(nem_loi=False)
    return {"muc": cau_hinh_dong.liet_ke(), "vault_san_sang": cau_hinh_dong.vault_san_sang()}


@router.put("/{khoa}", status_code=status.HTTP_204_NO_CONTENT)
async def dat(khoa: str, body: GiaTriIn, user: dict = Depends(can_quyen("cau_hinh.sua"))) -> Response:
    mo_ta = cau_hinh_dong.DANH_MUC.get(khoa)
    if mo_ta is not None and mo_ta.nhom == "nen_tang":
        raise HTTPException(
            422,
            "Cấu hình nền tảng phải cập nhật qua /api/ket-noi/dich-vu/{ma} để kiểm soát tác động.",
        )
    if khoa == "SHIPPING_PROVIDER":
        raise HTTPException(
            422,
            "Trạng thái sử dụng vận chuyển phải đổi qua /api/ket-noi/van-chuyen/su-dung.",
        )
    try:
        await cau_hinh_dong.dat(khoa, body.gia_tri, sua_boi=_actor(user))
    except cau_hinh_dong.KhoaKhongHopLe as exc:
        raise HTTPException(422, str(exc)) from exc
    except cau_hinh_dong.VaultChuaSanSang as exc:
        raise HTTPException(503, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{khoa}", status_code=status.HTTP_204_NO_CONTENT)
async def xoa(khoa: str, user: dict = Depends(can_quyen("cau_hinh.sua"))) -> Response:
    mo_ta = cau_hinh_dong.DANH_MUC.get(khoa)
    if mo_ta is not None and mo_ta.nhom == "nen_tang":
        raise HTTPException(
            422,
            "Cấu hình nền tảng phải xóa qua /api/ket-noi/dich-vu/{ma}/{khoa} để kiểm soát tác động.",
        )
    if khoa == "SHIPPING_PROVIDER":
        raise HTTPException(
            422,
            "Trạng thái sử dụng vận chuyển phải đổi qua /api/ket-noi/van-chuyen/su-dung.",
        )
    try:
        await cau_hinh_dong.xoa(khoa, sua_boi=_actor(user))
    except cau_hinh_dong.KhoaKhongHopLe as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/kiem-tra")
async def kiem_tra(body: KiemTraIn, _: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    if body.nhom not in NHOM_HOP_LE:
        raise HTTPException(422, f"nhóm không hợp lệ: {body.nhom!r}")
    await cau_hinh_dong.dong_bo(nem_loi=False)
    ket = await kiem_nhom(body.nhom, body.gia_tri)
    # Ghi kết quả TỪNG KHOÁ MỘT, không theo "cả body có rỗng hay không".
    #
    # Bản trước đòi `not body.gia_tri` mới ghi. Nhưng dashboard LUÔN gửi ô
    # chọn provider và các ô không bí mật đã điền sẵn (`giaTriApiDangGo()`
    # gom mọi ô có giá trị), nên `body.gia_tri` không bao giờ rỗng khi lời
    # gọi đến từ trình duyệt — điều kiện ấy luôn sai và `ghi_ket_qua_kiem`
    # là mã chết: bấm Kiểm tra bao nhiêu lần cũng không có dòng "kiểm lúc…"
    # nào hiện lên. Hỏng im lặng đúng nghĩa: không lỗi, không nhật ký.
    #
    # Điều thật sự cần hỏi là: lần probe này chạy bằng giá trị ĐANG LƯU của
    # khoá `k` hay bằng một giá trị người vừa gõ? Chỉ trường hợp đầu mới
    # được đóng dấu vào khoá đã lưu — dán một khoá khác vào ô rồi thấy nó
    # đạt, mà dashboard ghi "đạt" cho khoá đang lưu, là nói dối.
    #
    # Và chỉ ghi cho `khoa_da_kiem` — khoá THỰC SỰ được đưa vào lệnh gọi —
    # chứ không phải mọi khoá bí mật của nhóm: nhóm "model" có hai khoá
    # (Gemini/Anthropic) nhưng mỗi lần chỉ probe một, khoá còn lại không
    # được phép ăn theo kết quả của khoá kia (xanh giả).
    for khoa in ket["khoa_da_kiem"]:
        go = body.gia_tri.get(khoa)
        if go and go != cau_hinh_dong.lay(khoa):
            continue
        await cau_hinh_dong.ghi_ket_qua_kiem(khoa, ket["ok"], ket["chi_tiet"])
    return ket

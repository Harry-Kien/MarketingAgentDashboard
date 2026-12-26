"""
Ứng dụng HTTP của cổng nền tảng — một app RIÊNG, không gắn vào `agent.main`.

    Meta / Zalo ──► cổng ──► cskh-<mã>-app (mạng Docker nội bộ)
    Trình duyệt sau đăng nhập ──► cổng ──302──► https://<tên miền cửa hàng>

Ba việc, không hơn: chia webhook, đưa trình duyệt về đúng cửa hàng sau đăng
nhập, và giữ bảng tuyến do các cửa hàng khai. Cổng không đọc nội dung tin,
không giữ token của Trang nào, và không ghi nội dung tin vào nhật ký.

Kèm một việc phụ mà thiếu thì Zalo OA không nối được: trả tệp xác thực tên
miền `zalo_verifier….html` ở gốc tên miền của cổng (xem `Cong.tep_xac_thuc`).

Tệp này nằm ở tầng API vì nó nói HTTP; sổ cửa hàng và bảng tuyến ở
`agent/cong_nen_tang/`. Cố ý không nhập `agent.config` hay CSDL cửa hàng:
tiến trình này nhìn thấy webhook của MỌI cửa hàng, càng ít mã càng ít chỗ sai.

Chạy: `uvicorn --factory agent.api.cong_nen_tang:tao_tu_moi_truong`.
"""
from __future__ import annotations

import asyncio
import enum
import hmac
import json
import logging
import time
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from agent.cong_nen_tang.bang_tuyen import TOI_DA_TUYEN, BangTuyen, tuyen_hop_le
from agent.cong_nen_tang.chu_ky import chu_ky_meta_hop_le, ky_meta
from agent.cong_nen_tang.nhat_ky_thua import NhatKyThua
from agent.cong_nen_tang.so_cua_hang import MA_HOP_LE, SoCuaHang
from agent.core.phien_ban_graph import GRAPH_VERSION_MAC_DINH
from agent.core.tep_xac_thuc import MAU_CONG, TepQuaLon, doc_co_gioi_han, ten_hop_le, tim_tep
from agent.core.tls import ngu_canh_tls

logger = logging.getLogger(__name__)

# Meta gọi `object` là gì thì kênh trong hệ thống là gì. WhatsApp không ở đây:
# dùng chung ứng dụng cho WhatsApp cần Embedded Signup, một luồng khác hẳn.
KENH_META = {"page": "facebook", "instagram": "instagram"}
# Sau đăng nhập, trình duyệt về đường nào của cửa hàng.
DUONG_QUAY_VE = {"meta": "/api/connect/meta/callback", "zalo-oa": "/api/connect/zalo-oa/callback"}
# Meta chờ khoảng 20 giây rồi coi là hỏng; để dư cho chính cổng trả lời.
CHO_CUA_HANG_GIAY = 10.0
_TRANG_STATE_SAI = (
    "<!doctype html><meta charset=utf-8><title>Phiên kết nối không hợp lệ</title>"
    "<body style='font:15px system-ui;padding:32px'><h2>Phiên kết nối không hợp lệ</h2>"
    "<p>Hãy đóng cửa sổ này, quay lại trang quản lý và bấm kết nối một lần nữa.</p>")

GRAPH_MAC_DINH = f"https://graph.facebook.com/{GRAPH_VERSION_MAC_DINH}"
URL_HO_SO_ZALO_OA = "https://openapi.zalo.me/v2.0/oa/getoa"
# Mã cửa hàng trả mà gửi lại sau sẽ khác: quá tải, quá hạn — và 401: chữ ký
# cổng ký không khớp nghĩa là bí mật ứng dụng ở cổng và ở cửa hàng đang lệch
# (đổi bí mật mà chưa nối lại cửa hàng). Coi là "xong" thì tin mất cho tới khi
# có người để ý; báo gửi lại thì sửa xong tin vẫn về.
_MA_TAM_THOI = frozenset({401, 408, 429})
# Một cửa hàng hỏng LIÊN TỤC quá ngần này thì cổng thôi xin nền tảng gửi lại
# thay cho nó. Lô webhook chở tin của nhiều cửa hàng và mã 5xx là cho cả lô:
# một cửa hàng 401 vĩnh viễn (đổi bí mật mà sót `cong noi`) sẽ kéo cả ứng dụng
# vào vòng gửi lại, và nền tảng tắt webhook của ứng dụng khi lỗi kéo dài — tức
# là của MỌI cửa hàng. Mười phút: dài hơn một lần dựng lại container có chạy
# migration (lệnh `khoi_dong_lai` chờ tối đa 300 giây), ngắn hơn nhiều so với
# ngưỡng nền tảng bỏ cuộc.
NGAT_SAU_GIAY = 600
# Lỗi nói rằng CỬA HÀNG không tới được (từ chối kết nối, quá hạn, đứt giữa
# chừng). Lỗi ngoài nhóm này có thể do chính nội dung được chuyển gây ra —
# nên KHÔNG lấy cả `httpx.TransportError`: họ ấy gồm `LocalProtocolError` và
# `UnsupportedProtocol`, tức là yêu cầu của CỔNG dựng sai, cửa hàng chưa được hỏi.
_LOI_MANG = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, OSError)
_BANG_CHUNG_TOI_DA = 4096
# Tệp xác thực tên miền của Zalo dài vài trăm byte. Trần rộng gấp trăm lần mà
# vẫn đủ nhỏ để đường không đăng nhập này không thành chỗ đọc tệp to vào bộ nhớ.
TEP_XAC_THUC_TOI_DA = 64 * 1024
TEN_THU_MUC_XAC_THUC = "xac_thuc"
_TEN_BO_GHI = "cong-nen-tang"

Gui = Callable[[str, bytes, dict[str, str]], Awaitable[int]]
XacMinh = Callable[[str, str, str], Awaitable[bool]]


@dataclass(frozen=True)
class CauHinhCong:
    meta_app_secret: str
    meta_verify_token: str
    so_cua_hang: Path
    bang_tuyen: Path
    graph_url: str = GRAPH_MAC_DINH
    # None = thư mục `xac_thuc` cạnh tệp sổ. Trong container sổ ở `/cong`, đã
    # gắn chỉ-đọc từ `trien_khai/cong/` của máy chủ — mặc định ấy không đòi
    # thêm volume nào, và cổng không bao giờ ghi được vào thư mục nó phơi ra.
    thu_muc_xac_thuc: Path | None = None

    @property
    def noi_dat_tep_xac_thuc(self) -> Path:
        return self.thu_muc_xac_thuc or self.so_cua_hang.parent / TEN_THU_MUC_XAC_THUC

    @classmethod
    def tu_moi_truong(cls) -> CauHinhCong:
        thu_muc = os.environ.get("CONG_THU_MUC_XAC_THUC", "").strip()
        return cls(
            meta_app_secret=os.environ.get("CONG_META_APP_SECRET", ""),
            meta_verify_token=os.environ.get("CONG_META_VERIFY_TOKEN", ""),
            so_cua_hang=Path(os.environ.get("CONG_SO_CUA_HANG", "/cong/cua_hang.json")),
            bang_tuyen=Path(os.environ.get("CONG_BANG_TUYEN", "/app/data/cong/tuyen.sqlite")),
            graph_url=os.environ.get("CONG_GRAPH_URL", "").rstrip("/") or GRAPH_MAC_DINH,
            thu_muc_xac_thuc=Path(thu_muc) if thu_muc else None,
        )


async def _gui_that(url: str, than: bytes, dau: dict[str, str]) -> int:
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=CHO_CUA_HANG_GIAY,
                                 follow_redirects=False) as http:
        return (await http.post(url, content=than, headers=dau)).status_code


async def xac_minh_voi_nen_tang(kenh: str, ma_ngoai: str, token: str, *,
                                http: httpx.AsyncClient, graph: str = GRAPH_MAC_DINH) -> bool:
    """
    Hỏi chính Meta / Zalo: token này là của Trang / OA nào.

    Cửa hàng tự khai mã Trang, nên lời khai một mình nó không chứng minh gì.
    Token của Trang thì chỉ người quản trị Trang ấy lấy được — nền tảng trả về
    đúng mã của nó, và đó là thứ đem so.

    Token đi trong HEADER: httpx ghi URL đầy đủ vào nhật ký, token trong query
    là token nằm trong log. Cổng không lưu và không ghi token ở đâu cả.
    """
    if kenh == "zalo_oa":
        r = await http.get(URL_HO_SO_ZALO_OA, headers={"access_token": token})
        ma = ((r.json() or {}).get("data") or {}).get("oa_id") if r.status_code == 200 else None
    else:
        truong = "id" if kenh == "facebook" else "instagram_business_account"
        r = await http.get(f"{graph}/me", params={"fields": truong},
                           headers={"Authorization": f"Bearer {token}"})
        d = (r.json() or {}) if r.status_code == 200 else {}
        ma = d.get("id") if kenh == "facebook" else (d.get(truong) or {}).get("id")
    return bool(ma) and str(ma) == ma_ngoai


def _xac_minh_that(graph: str) -> XacMinh:
    async def xac_minh(kenh: str, ma_ngoai: str, token: str) -> bool:
        async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=CHO_CUA_HANG_GIAY) as http:
            return await xac_minh_voi_nen_tang(kenh, ma_ngoai, token, http=http, graph=graph)
    return xac_minh


def _ma_trong(payload: dict, khoa: str) -> Any:
    muc = payload.get(khoa)
    return muc.get("id") if isinstance(muc, dict) else None


class KetQua(enum.Enum):
    DA_GIAO = "da_giao"
    # Không giao, và gửi lại cũng không khác đi: đừng bắt nền tảng gửi lại.
    BO = "bo"
    GUI_LAI = "gui_lai"


class Cong:
    def __init__(self, cau_hinh: CauHinhCong, gui: Gui, xac_minh: XacMinh) -> None:
        self.cau_hinh = cau_hinh
        self.so = SoCuaHang(cau_hinh.so_cua_hang)
        self.bang = BangTuyen(cau_hinh.bang_tuyen)
        self.thu_muc_xac_thuc = cau_hinh.noi_dat_tep_xac_thuc
        self._gui = gui
        self._xac_minh = xac_minh
        # Đếm những thứ cổng NUỐT (trả 200 mà không giao được cho ai) và những
        # thứ cổng TỪ CHỐI (401, 503). Không có số này thì "không ai nhận",
        # "mọi webhook đang bị từ chối" và "không ai nhắn" trông y hệt nhau.
        self.dem = {"da_chuyen": 0, "khong_tuyen": 0, "khong_ho_tro": 0,
                    "cua_hang_tu_choi": 0, "cua_hang_hong": 0, "cua_hang_ngat": 0,
                    "chu_ky_sai": 0, "khong_chu_ky": 0, "zalo_chu_ky_sai": 0,
                    "khoa_sai": 0, "mat_so": 0}
        # Cổng chạy với `--no-access-log` (dòng truy cập mang mã cấp quyền
        # OAuth), nên dòng tự ghi ở đây là dấu vết DUY NHẤT của một lần từ
        # chối. Ghi thưa: phần lớn đường dưới đây ai cũng gõ vào được.
        self._nk = NhatKyThua(logger)
        # (cửa hàng, đường) -> lúc bắt đầu chuỗi hỏng CHƯA đứt. Trong bộ nhớ là
        # đủ: cổng khởi động lại thì mỗi nơi được chờ lại từ đầu, đúng ý. Theo
        # từng ĐƯỜNG chứ không theo cửa hàng: đường Zalo nhận cả sự kiện cổng
        # chưa kiểm người gửi, và nó không được quyết thay cho đường Meta.
        self._hong_tu: dict[tuple[str, str], float] = {}
        self._dong_ho: Callable[[], float] = time.monotonic

    def _khi_hong(self, noi: tuple[str, str]) -> KetQua:
        """
        Cửa hàng vừa không nhận: xin gửi lại, TRỪ KHI nó đã hỏng quá hạn chờ.

        Cổng vẫn thử giao mỗi lần (không thử thì không biết nó đã lên lại);
        thứ đổi đi chỉ là câu trả lời cho nền tảng. Tin của cửa hàng ấy trong
        lúc ngắt KHÔNG được gửi lại — nên phải đếm riêng và ghi ở mức ERROR.
        """
        bay_gio = self._dong_ho()
        tu = self._hong_tu.setdefault(noi, bay_gio)
        if bay_gio - tu <= NGAT_SAU_GIAY:
            return KetQua.GUI_LAI
        ma = noi[0]
        self.dem["cua_hang_ngat"] += 1
        self._nk.ghi(logging.ERROR, ("ngat", noi),
                     "cổng: cửa hàng %s hỏng liên tục quá %d giây — THÔI xin nền tảng gửi lại "
                     "cho nó để không kéo webhook của các cửa hàng khác; tin của nó đang KHÔNG "
                     "được giao. Chạy `cua_hang kiem`, và `cua_hang cong noi <mã>` nếu vừa đổi "
                     "bí mật ứng dụng", ma, NGAT_SAU_GIAY)
        return KetQua.BO

    async def chuyen(self, ma: str, duong: str, than: bytes, dau: dict[str, str], *,
                     da_kiem_nguoi_gui: bool) -> KetQua:
        """
        `da_kiem_nguoi_gui`: cổng đã tự kiểm chữ ký của nền tảng trước khi
        chuyển (Meta) hay chỉ đưa thư nguyên văn (Zalo OA, cửa hàng kiểm).
        """
        ch = self.so.tim(ma)
        if ch is None or not ch.dang_chay:
            # Cửa hàng tạm dừng hoặc đã xoá: không có container để nhận. Bảo nền
            # tảng gửi lại là gửi lại mãi cho một nơi không lên.
            self.dem["khong_tuyen"] += 1
            self._nk.ghi(logging.WARNING, ("tam_dung", ma),
                         "cổng: cửa hàng %s đang tạm dừng hoặc đã xoá — tin không được giao", ma)
            return KetQua.BO
        try:
            ma_tra = await self._gui(ch.noi_bo + duong, than, dau)
        except Exception as exc:  # noqa: BLE001 — mọi kiểu hỏng mạng đều là "chưa giao"
            self.dem["cua_hang_hong"] += 1
            self._nk.ghi(logging.ERROR, ("khong_goi_duoc", ma, type(exc).__name__),
                         "cổng: không gọi được cửa hàng %s (%s)", ma, type(exc).__name__)
            if da_kiem_nguoi_gui or isinstance(exc, _LOI_MANG):
                return self._khi_hong((ma, duong))
            # Chưa kiểm người gửi mà lỗi lại không phải lỗi mạng: không có gì
            # nói cửa hàng hỏng, nên xin gửi lại mà KHÔNG đụng chuỗi hỏng.
            return KetQua.GUI_LAI
        if ma_tra == 401 and not da_kiem_nguoi_gui:
            # Cổng chưa kiểm người gửi thì 401 này nói về NGƯỜI GỬI, không nói
            # gì về cửa hàng: ai biết mã OA cũng tạo ra được. Tính nó là "cửa
            # hàng hỏng" thì người lạ bật được bộ ngắt (tin thật mất đúng lúc
            # cửa hàng dựng lại); tính nó là "cửa hàng đã trả lời" thì người
            # lạ xoá được chuỗi hỏng (cổng trả 503 mãi cho một nơi hỏng thật).
            # Nên KHÔNG đụng chuỗi hỏng theo chiều nào, và không xin gửi lại.
            self.dem["zalo_chu_ky_sai"] += 1
            self._nk.ghi(logging.WARNING, ("zalo_chu_ky_sai", ma),
                         "cổng: cửa hàng %s không nhận chữ ký của một sự kiện Zalo OA (401) — "
                         "nếu Zalo gửi thật thì OA Secret Key lưu ở cửa hàng đang lệch và tin "
                         "của OA này KHÔNG được giao; nếu không thì là người lạ gõ vào cổng. "
                         "Không xin gửi lại; số lần ở bộ đếm zalo_chu_ky_sai", ma)
            return KetQua.BO
        if ma_tra >= 500 or ma_tra in _MA_TAM_THOI:
            self.dem["cua_hang_hong"] += 1
            self._nk.ghi(logging.ERROR, ("hong", ma, ma_tra), "cổng: cửa hàng %s trả %s", ma, ma_tra)
            return self._khi_hong((ma, duong))
        # Cửa hàng đã TRẢ LỜI (kể cả từ chối): chuỗi hỏng đứt ở đây.
        self._hong_tu.pop((ma, duong), None)
        if ma_tra >= 400:
            self.dem["cua_hang_tu_choi"] += 1
            self._nk.ghi(logging.WARNING, ("tu_choi", ma, ma_tra, duong),
                         "cổng: cửa hàng %s từ chối webhook (%s) ở %s", ma, ma_tra, duong)
            return KetQua.BO
        self.dem["da_chuyen"] += 1
        return KetQua.DA_GIAO

    def _can_so(self) -> None:
        if not self.so.doc_duoc():
            # Không có sổ thì mọi Trang đều trông như "không ai nhận". 503 để nền
            # tảng gửi lại sau, thay vì trả 200 và nuốt tin của mọi cửa hàng.
            # Vì sao không đọc được thì `SoCuaHang` đã ghi (đường dẫn, loại lỗi).
            self.dem["mat_so"] += 1
            raise HTTPException(503, "Cổng chưa đọc được sổ cửa hàng")

    async def _chung_minh(self, kenh: str, ma_ngoai: str, bang_chung: str) -> bool:
        if not bang_chung or len(bang_chung) > _BANG_CHUNG_TOI_DA:
            return False
        try:
            return bool(await self._xac_minh(kenh, ma_ngoai, bang_chung))
        except Exception as exc:  # noqa: BLE001 — nền tảng không trả lời = chưa chứng minh được
            logger.warning("cổng: chưa hỏi được nền tảng để xác minh %s (%s)", kenh, type(exc).__name__)
            return False

    @staticmethod
    def _ket_qua(cac_noi: list[KetQua]) -> JSONResponse:
        if KetQua.GUI_LAI in cac_noi:
            # 5xx để nền tảng gửi lại cả lô. Cửa hàng đã nhận rồi sẽ nhận lần
            # hai — hộp thư của cửa hàng chống trùng theo khoá tin.
            return JSONResponse({"ok": False}, status_code=503)
        # Đếm nơi ĐÃ NHẬN, không đếm đích: cửa hàng tạm dừng hay từ chối mà vẫn
        # được tính thì con số này nói "đã chuyển" cho tin không tới đâu cả.
        return JSONResponse({"ok": True, "da_chuyen": cac_noi.count(KetQua.DA_GIAO)})

    # ------------------------------------------------------------------ Meta

    async def xac_minh_meta(self, request: Request) -> PlainTextResponse:
        q = request.query_params
        token, thach_thuc = q.get("hub.verify_token", ""), q.get("hub.challenge", "")
        mong = self.cau_hinh.meta_verify_token
        if (q.get("hub.mode") != "subscribe" or not thach_thuc or not mong
                or not hmac.compare_digest(token.encode(), mong.encode())):
            ly_do = ("cổng chưa có CONG_META_VERIFY_TOKEN" if not mong
                     else "verify token gửi tới không khớp CONG_META_VERIFY_TOKEN, hoặc yêu cầu thiếu trường")
            self._nk.ghi(logging.WARNING, ("verify_sai", ly_do),
                         "cổng: từ chối xác minh địa chỉ webhook Meta (403) — %s", ly_do)
            raise HTTPException(403, "Verify token không hợp lệ")
        return PlainTextResponse(thach_thuc)

    def _tu_choi_chu_ky(self, co_chu_ky: bool) -> None:
        """
        Đếm và ghi một lần từ chối 401 — KHÔNG ghi chữ ký, bí mật hay thân tin.

        Ba lý do tách riêng vì chỗ phải sửa khác nhau: thiếu bí mật và lệch bí
        mật sửa ở `.env.nen` của cổng; yêu cầu không mang chữ ký thì không
        phải Meta gửi, không có gì để sửa.

        Yêu cầu không chữ ký đếm RIÊNG (`khong_chu_ky`): cổng nằm trên
        Internet nên máy quét nào cũng sinh ra nó. Gộp vào `chu_ky_sai` thì
        bộ đếm ấy luôn khác 0, `cong trang_thai` đỏ mãi, và lần bí mật lệch
        thật chìm trong nhiễu.
        """
        if not co_chu_ky:
            self.dem["khong_chu_ky"] += 1
            ly_do = "yêu cầu không mang chữ ký (không phải Meta gửi)"
            self._nk.ghi(logging.WARNING, ("khong_chu_ky", ly_do),
                         "cổng: từ chối webhook Meta (401) — %s; số lần ở bộ đếm khong_chu_ky",
                         ly_do)
            return
        self.dem["chu_ky_sai"] += 1
        if not self.cau_hinh.meta_app_secret:
            ly_do = "cổng chưa có CONG_META_APP_SECRET nên không kiểm được chữ ký nào"
        else:
            ly_do = ("chữ ký không khớp CONG_META_APP_SECRET (bí mật gõ sai, đã đổi phía Meta, "
                     "hoặc không phải Meta gửi)")
        self._nk.ghi(logging.WARNING, ("chu_ky_sai", ly_do),
                     "cổng: từ chối webhook Meta (401) — %s; số lần ở bộ đếm chu_ky_sai", ly_do)

    def _gom_theo_cua_hang(self, kenh: str, payload: dict) -> dict[tuple[str, str], list[Any]]:
        """
        (cửa hàng, đường) -> các `entry` của nó. Một lô của Meta có thể chở tin
        của nhiều Trang thuộc nhiều cửa hàng; mỗi cửa hàng chỉ được thấy phần mình.
        """
        theo_noi: dict[tuple[str, str], list[Any]] = {}
        for entry in payload.get("entry") or []:
            ma_ngoai = str(entry.get("id") or "") if isinstance(entry, dict) else ""
            tuyen = self.bang.tim(kenh, ma_ngoai) if ma_ngoai else None
            if tuyen is None:
                self.dem["khong_tuyen"] += 1
                logger.warning("cổng: %s %s chưa cửa hàng nào khai — tin không được giao",
                               kenh, ma_ngoai[:64])
                continue
            theo_noi.setdefault(tuyen, []).append(entry)
        return theo_noi

    async def nhan_meta(self, request: Request) -> JSONResponse:
        than = await request.body()
        bi_mat = self.cau_hinh.meta_app_secret
        chu_ky = request.headers.get("x-hub-signature-256", "")
        if not chu_ky_meta_hop_le(bi_mat, than, chu_ky):
            self._tu_choi_chu_ky(bool(chu_ky))
            raise HTTPException(401, "Chữ ký webhook Meta không hợp lệ")
        self._can_so()
        try:
            payload = json.loads(than)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Payload Meta không phải JSON") from exc
        loai = str(payload.get("object") or "") if isinstance(payload, dict) else ""
        kenh = KENH_META.get(loai)
        if kenh is None:
            self.dem["khong_ho_tro"] += 1
            logger.warning("cổng: bỏ qua webhook Meta loại %r", loai[:40])
            return JSONResponse({"ok": True, "da_chuyen": 0})

        async def mot_noi(noi: tuple[str, str], cac_entry: list[Any]) -> KetQua:
            phan = json.dumps({"object": loai, "entry": cac_entry},
                              ensure_ascii=False, separators=(",", ":")).encode()
            # Thân đã tách khác byte với thân Meta ký -> ký lại, để cửa hàng
            # vẫn tự kiểm chữ ký chứ không phải tin lời cổng.
            return await self.chuyen(noi[0], noi[1], phan, {
                "content-type": "application/json",
                "x-hub-signature-256": ky_meta(bi_mat, phan)}, da_kiem_nguoi_gui=True)

        return self._ket_qua(list(await asyncio.gather(
            *(mot_noi(noi, ds) for noi, ds in self._gom_theo_cua_hang(kenh, payload).items()))))

    # --------------------------------------------------------------- Zalo OA

    async def nhan_zalo_oa(self, request: Request) -> JSONResponse:
        """
        Chuyển NGUYÊN byte và nguyên chữ ký. Một sự kiện Zalo chỉ thuộc một OA
        nên không phải tách, và vì không tách nên không phải ký lại: cửa hàng
        tự kiểm chữ ký của Zalo, cổng chỉ là người đưa thư.
        """
        than = await request.body()
        self._can_so()
        try:
            payload = json.loads(than)
        except (ValueError, RecursionError):   # RecursionError: JSON lồng rất sâu
            payload = None
        if not isinstance(payload, dict):
            raise HTTPException(400, "Payload Zalo không phải JSON")
        # OA nằm ở chỗ khác nhau tuỳ chiều sự kiện: khách nhắn thì OA là người
        # nhận, OA nhắn thì OA là người gửi, sự kiện quan tâm thì có `oa_id`.
        ung_vien = (payload.get("oa_id"), _ma_trong(payload, "recipient"), _ma_trong(payload, "sender"))
        tuyen = next((t for t in (self.bang.tim("zalo_oa", str(u)) for u in ung_vien if u) if t), None)
        if tuyen is None:
            self.dem["khong_tuyen"] += 1
            # Ghi thưa: cổng không kiểm chữ ký Zalo (cửa hàng kiểm), nên dòng
            # này ai gõ vào cổng cũng sinh ra được.
            self._nk.ghi(logging.WARNING, "zalo_khong_tuyen",
                         "cổng: sự kiện Zalo OA không khớp OA nào đã khai — tin không được giao")
            return JSONResponse({"ok": True, "da_chuyen": 0})
        dau = {k: v for k, v in request.headers.items() if k.lower().startswith("x-zevent-")}
        dau["content-type"] = request.headers.get("content-type", "application/json")
        if not all(v.isascii() and v.isprintable() and v == v.strip() for v in dau.values()):
            # Đầu đi NGUYÊN VĂN sang cửa hàng. Giá trị ngoài ASCII, hoặc có
            # khoảng trắng ở rìa, thì thư viện
            # gửi ném lỗi ngay tại cổng — trông y như "không gọi được cửa
            # hàng" dù cửa hàng chưa hề được hỏi. Zalo thật chỉ gửi ASCII.
            raise HTTPException(400, "Đầu của sự kiện Zalo không hợp lệ")
        return self._ket_qua([await self.chuyen(tuyen[0], tuyen[1], than, dau,
                                                da_kiem_nguoi_gui=False)])

    # ---------------------------------------------------- quay về sau đăng nhập

    async def quay_ve(self, kenh: str, request: Request) -> Response:
        """
        Đưa trình duyệt về cửa hàng đã bắt đầu lượt đăng nhập.

        Cửa hàng gắn mã của mình vào đầu `state` ("shopa.<ngẫu nhiên>"). Cổng
        chỉ đọc mã ấy để TRA tên miền trong sổ — đích không bao giờ lấy từ thứ
        trình duyệt gửi lên. Kiểm `state` và đổi mã cấp quyền vẫn là việc của
        cửa hàng, nên cổng không cần bí mật nào ở đây.
        """
        duong = DUONG_QUAY_VE.get(kenh)
        ma, dau_cham, _ = request.query_params.get("state", "").partition(".")
        ch = self.so.tim(ma) if duong and dau_cham and MA_HOP_LE.match(ma) else None
        if ch is None:
            return HTMLResponse(_TRANG_STATE_SAI, status_code=400)
        return RedirectResponse(f"https://{ch.ten_mien}{duong}?{request.url.query}", status_code=302)

    # ------------------------------------------------------ cửa hàng khai tuyến

    async def khai_tuyen(self, request: Request) -> JSONResponse:
        self._can_so()
        ma = request.headers.get("x-cua-hang", "")
        if not self.so.xac_thuc(ma, request.headers.get("x-khoa-cong", "")):
            self.dem["khoa_sai"] += 1
            # Mã cửa hàng là thứ người gọi tự gõ. Chỉ nêu tên khi nó CÓ trong
            # sổ: ghi nguyên văn là mỗi mã bịa một dòng, và là chỗ chèn chữ
            # tuỳ ý vào nhật ký.
            ten = ma if self.so.tim(ma) is not None else "(mã không có trong sổ)"
            self._nk.ghi(logging.WARNING, ("khoa_sai", ten),
                         "cổng: từ chối lượt khai tuyến (401) — khoá cổng không khớp dấu trong sổ, "
                         "cửa hàng %s; số lần ở bộ đếm khoa_sai", ten)
            raise HTTPException(401, "Khoá cổng không hợp lệ")
        try:
            tho = (await request.json()).get("tuyen")
            cac_tuyen = [(str(t["kenh"]), str(t["ma_ngoai"]), str(t["duong"])) for t in tho]
            bang_chung = [str(t.get("bang_chung") or "") for t in tho]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(422, "Danh sách tuyến sai định dạng") from exc
        if len(cac_tuyen) > TOI_DA_TUYEN or not all(tuyen_hop_le(*t) for t in cac_tuyen):
            # Một tuyến sai là từ chối CẢ lời khai: ghi phần đúng rồi xoá phần
            # "không còn khai" sẽ cắt nhầm tuyến đang chạy của cửa hàng.
            raise HTTPException(422, "Có tuyến không hợp lệ")

        def con_ton_tai(chu: str) -> bool:
            return self.so.tim(chu) is not None

        async def chung_minh(t: tuple[str, str, str], chung: str) -> bool:
            # Chỉ để khỏi hỏi nền tảng vô ích (tuyến đã giữ, hoặc đằng nào cũng
            # xung đột). Đây KHÔNG phải chốt: chốt nằm trong giao dịch ghi của
            # bảng tuyến, nơi không có khoảng hở giữa "xét" và "ghi".
            chu = self.bang.tim(t[0], t[1])
            if chu is not None and (chu[0] == ma or con_ton_tai(chu[0])):
                return False
            return await self._chung_minh(t[0], t[1], chung)

        qua = await asyncio.gather(*(chung_minh(t, c) for t, c in zip(cac_tuyen, bang_chung, strict=True)))
        da_chung_minh = {(t[0], t[1]) for t, ok in zip(cac_tuyen, qua, strict=True) if ok}
        xung_dot, can = self.bang.khai(ma, cac_tuyen, da_chung_minh=da_chung_minh,
                                       con_ton_tai=con_ton_tai)
        if xung_dot or can:
            logger.warning("cổng: cửa hàng %s — %d tuyến thuộc cửa hàng khác, %d tuyến chưa có "
                           "bằng chứng kiểm soát", ma, len(xung_dot), len(can))
        return JSONResponse({
            "da_nhan": len(cac_tuyen) - len(xung_dot) - len(can),
            # Không nói AI đang giữ: tên cửa hàng khác là chuyện riêng của họ.
            "xung_dot": [{"kenh": k, "ma_ngoai": i} for k, i in xung_dot],
            "can_bang_chung": [{"kenh": k, "ma_ngoai": i} for k, i in can]})

    # ------------------------------------------------- xác thực tên miền Zalo

    async def tep_xac_thuc(self, ma: str) -> PlainTextResponse:
        """
        Trả tệp `zalo_verifier<mã>.html` ở gốc tên miền của cổng, KHÔNG cần đăng nhập.

        Zalo từ chối webhook cho tới khi tên miền được xác thực bằng tệp này,
        và tên miền của cổng chỉ dẫn về cổng — không trả ở đây thì không ai
        trả, người vận hành kẹt ở bước nối Zalo OA.

        Mọi chốt (danh sách tên đóng, chặn `..` và gạch chéo trước khi chạm
        đĩa, chỉ tệp nằm thẳng trong thư mục) ở `agent/core/tep_xac_thuc.py`,
        dùng chung với app cửa hàng. Đường khai TƯỜNG MINH chứ không bắt-tất
        `/{ten}`: mẫu bắt-tất ở gốc từng nuốt `/healthz` của app cửa hàng.
        """
        ten = f"zalo_verifier{ma}.html"
        tep = tim_tep(self.thu_muc_xac_thuc, ten, MAU_CONG)
        if tep is None:
            self._vi_sao_khong_tra(ten)
            raise HTTPException(404, "Không tìm thấy")
        try:
            than = doc_co_gioi_han(tep, TEP_XAC_THUC_TOI_DA)
        except (OSError, TepQuaLon) as exc:
            # Tệp CÓ đó mà không trả được: người vận hành đã đặt tệp, Zalo vẫn
            # báo chưa xác thực, và 404 trơn không nói vì sao. Tên đã qua mẫu
            # đóng và tệp có thật, nên ghi ra được.
            self._nk.ghi(logging.ERROR, ("tep_xac_thuc", tep.name),
                         "cổng: có tệp xác thực %s nhưng không trả được (%s) — Zalo sẽ báo tên miền "
                         "chưa xác thực", tep, type(exc).__name__)
            raise HTTPException(404, "Không tìm thấy") from None
        # Văn bản thuần và cấm đoán kiểu: thứ nằm trong thư mục này không bao
        # giờ được trình duyệt chạy như một trang mang tên miền của cổng — nơi
        # mã cấp quyền OAuth của mọi cửa hàng đi qua.
        return PlainTextResponse(than.decode("utf-8", errors="replace"),
                                 headers={"x-content-type-options": "nosniff"})

    def _vi_sao_khong_tra(self, ten: str) -> None:
        """
        404 cho một tệp người vận hành ĐÃ đặt thì phải nói vì sao.

        Không có tệp mang tên ấy là chuyện thường (máy quét, gõ nhầm) — im
        lặng. Nhưng có đó mà không trả được thì Zalo báo "chưa xác thực" và
        không dòng nào giải thích: thư mục tạo dưới umask 077 nên người dùng
        của container không bước vào được, hoặc thứ mang tên ấy là liên kết /
        thư mục.
        """
        if not ten_hop_le(ten, MAU_CONG):
            return          # tên lạ không được chạm đĩa, kể cả chỉ để hỏi
        try:
            (self.thu_muc_xac_thuc / ten).lstat()
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError as exc:
            self._nk.ghi(logging.ERROR, ("thu_muc_xac_thuc", type(exc).__name__),
                         "cổng: không đọc được thư mục tệp xác thực %s (%s) — tệp đặt trong đó "
                         "không trả được, Zalo sẽ báo tên miền chưa xác thực",
                         self.thu_muc_xac_thuc, type(exc).__name__)
            return
        # Một khoá gộp chung, không theo tên: trên hệ tệp không phân biệt hoa
        # thường, một mục trên đĩa khớp vô số cách viết tên mà người lạ gõ vào.
        self._nk.ghi(logging.ERROR, "tep_xac_thuc_la",
                     "cổng: %s có trong %s nhưng không phải tệp thường nằm thẳng trong thư mục "
                     "(liên kết trỏ ra ngoài, hoặc là thư mục) — không trả", ten, self.thu_muc_xac_thuc)

    def ta_thu_muc_xac_thuc(self) -> str:
        """Một câu cho dòng khởi động: thư mục có đọc được không, có mấy tệp."""
        try:
            so = sum(1 for t in self.thu_muc_xac_thuc.iterdir()
                     if tim_tep(self.thu_muc_xac_thuc, t.name, MAU_CONG) is not None)
        except FileNotFoundError:
            return "chưa có thư mục"
        except OSError as exc:
            return f"KHÔNG đọc được ({type(exc).__name__})"
        return f"{so} tệp zalo_verifier"

    # ---------------------------------------------------------------- theo dõi

    async def healthz(self) -> dict:
        return {"ok": True}

    async def trang_thai(self) -> dict:
        return {"cua_hang": self.so.dem(), "tuyen": self.bang.dem(), "dem": dict(self.dem),
                "san_sang": {"meta": bool(self.cau_hinh.meta_app_secret
                                          and self.cau_hinh.meta_verify_token),
                             # Sổ không đọc được là mọi webhook đang bị trả 503.
                             "so": self.so.doc_duoc()}}


def tao_ung_dung(cau_hinh: CauHinhCong, *, gui: Gui | None = None,
                 xac_minh: XacMinh | None = None) -> FastAPI:
    cong = Cong(cau_hinh, gui or _gui_that, xac_minh or _xac_minh_that(cau_hinh.graph_url))
    app = FastAPI(title="Cổng nền tảng", docs_url=None, redoc_url=None, openapi_url=None)
    for duong, ham, cach in (
        ("/webhook/native/meta", cong.xac_minh_meta, "GET"),
        ("/webhook/native/meta", cong.nhan_meta, "POST"),
        ("/webhook/native/zalo-oa", cong.nhan_zalo_oa, "POST"),
        ("/noi/{kenh}/callback", cong.quay_ve, "GET"),
        ("/tuyen", cong.khai_tuyen, "PUT"),
        ("/healthz", cong.healthz, "GET"),
        ("/trang-thai", cong.trang_thai, "GET"),
        ("/zalo_verifier{ma}.html", cong.tep_xac_thuc, "GET"),
    ):
        app.add_api_route(duong, ham, methods=[cach], response_model=None)
    app.state.cong = cong
    return app


def canh_bao_khoi_dong(cau_hinh: CauHinhCong) -> list[str]:
    """
    Cấu hình thiếu gì và thiếu thì HỎNG GÌ — mỗi thứ một câu.

    Cổng vẫn lên khi thiếu (chỉ dùng Zalo OA thì không cần bí mật Meta), nên
    healthcheck vẫn `healthy`. Không nói ra ở đây thì lần đầu người vận hành
    biết là khi khách nhắn mà không tin nào về.
    """
    thieu = []
    if not cau_hinh.meta_app_secret:
        thieu.append(
            "CONG_META_APP_SECRET đang rỗng — MỌI webhook Meta (Facebook, Instagram) sẽ bị từ chối "
            "401 và đếm vào chu_ky_sai. Điền trong trien_khai/.env.nen rồi chạy lại lệnh `cong bat`. "
            "Chỉ dùng Zalo OA thì bỏ qua dòng này.")
    if not cau_hinh.meta_verify_token:
        thieu.append(
            "CONG_META_VERIFY_TOKEN đang rỗng — Meta không xác minh được địa chỉ webhook của cổng "
            "(403), tức là không khai được webhook trong Meta App Dashboard. Chạy lại lệnh "
            "`cong bat` để sinh. Chỉ dùng Zalo OA thì bỏ qua dòng này.")
    return thieu


def cau_hinh_nhat_ky() -> None:
    """
    Cho dòng nhật ký của cổng có giờ và mức. Chỉ gọi từ điểm vào của TIẾN TRÌNH cổng.

    uvicorn chỉ cấu hình các logger `uvicorn.*`. Logger của cổng không có bộ
    ghi nào nên rơi về bộ ghi dự phòng của Python: chỉ từ WARNING trở lên, và
    trần trụi — không giờ, không mức. `docker logs` khi ấy không lọc được, và
    không biết một dòng thuộc lần khởi động nào.

    Gắn vào nhánh `agent`, KHÔNG gắn vào gốc: bật INFO ở gốc là bật luôn dòng
    `HTTP Request: <URL đầy đủ>` của httpx cho mọi lần cổng gọi Meta / Zalo.
    """
    nhanh = logging.getLogger("agent")
    if logging.getLogger().handlers or any(h.get_name() == _TEN_BO_GHI for h in nhanh.handlers):
        return          # đã có người cấu hình (`--log-config`), hoặc factory được gọi lần hai
    bo_ghi = logging.StreamHandler()
    bo_ghi.set_name(_TEN_BO_GHI)
    # Kèm độ lệch múi giờ: container chạy UTC, người đọc đối chiếu với giờ máy mình.
    bo_ghi.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s",
                                          datefmt="%Y-%m-%d %H:%M:%S%z"))
    nhanh.addHandler(bo_ghi)
    nhanh.setLevel(logging.INFO)


def tao_tu_moi_truong() -> FastAPI:
    """`uvicorn --factory agent.api.cong_nen_tang:tao_tu_moi_truong`."""
    cau_hinh_nhat_ky()
    cau_hinh = CauHinhCong.tu_moi_truong()
    for dong in canh_bao_khoi_dong(cau_hinh):
        logger.warning("cổng: %s", dong)
    app = tao_ung_dung(cau_hinh)
    cong: Cong = app.state.cong
    # Hỏi sổ NGAY: sổ mất hay không đọc được thì dòng lỗi hiện lúc khởi động,
    # chứ không đợi tới webhook đầu tiên của khách.
    logger.info("cổng: đã lên — %d cửa hàng trong sổ %s, %d tuyến; tệp xác thực tên miền ở %s: %s",
                cong.so.dem(), cau_hinh.so_cua_hang, cong.bang.dem(),
                cong.thu_muc_xac_thuc, cong.ta_thu_muc_xac_thuc())
    return app

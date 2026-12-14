"""
Đồng bộ nguồn tri thức Google -> kho RAG (BA-AI-01 / BA-AI-02).

MỘT ĐƯỜNG ỐNG, KHÔNG HAI
------------------------
Bộ đồng bộ không tự chia đoạn, không tự nhúng vector, không tự xuất bản:
nó gọi đúng `rag.save_draft` / `rag.publish_version` mà dashboard dùng. Vì
vậy mọi chốt của vòng đời Nháp → Xuất bản (khoá tài liệu, index phải xong,
phiên bản cũ thành `superseded`) áp nguyên cho tài liệu Google — và hai chốt
mới (KD-01, cấm sửa tay tài liệu đồng bộ) nằm ở chính `save_draft`.

IDEMPOTENT THEO HASH NỘI DUNG
-----------------------------
Mỗi phiên bản giữ `content_hash` (sha256 của văn bản ĐÃ LỌC KD-01). Nội dung
không đổi thì không gọi embedding — không tốn tiền, không sinh phiên bản
rác. `source_version` (số phiên bản Drive) chỉ để truy vết: Google tăng nó
cả khi đổi tên tệp hay chia sẻ, nên dựa vào nó là băm lại vô ích.

HỎNG PHẢI HIỆN
--------------
Mọi lượt kết thúc bằng một lần ghi `trang_thai` + `loi_cuoi` + `ket_qua_cuoi`
lên dòng nguồn (khối `finally`) và một sự kiện `tri_thuc.dong_bo` hoặc
`tri_thuc.dong_bo_loi`. Không có lượt nào thoát mà để nguồn kẹt ở
`dang_dong_bo` — kẹt quá 30 phút thì lượt sau giành lại.

XOÁ / MẤT QUYỀN CHỈ KHI CHẮC CHẮN
--------------------------------
Tài liệu bị lưu trữ (`luu_tru_ly_do='nguon_mat'`) khi Google trả 404/403
THẬT cho tệp, hoặc khi danh sách thư mục ĐỌC THÀNH CÔNG mà không còn tệp
ấy. Lỗi mạng, 5xx, 429, 403 hạn mức thì KHÔNG đụng gì: lưu trữ cả kho vì
một lần mạng chập chờn là agent mất căn cứ ở mọi câu — chuyển người cả ngày
mà không ai hiểu vì sao.
"""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from agent import db
from agent.tri_thuc import rag
from agent.tri_thuc import google_api, kd01

WORKER = "tri-thuc-google"
KET_LAI_SAU_PHUT = 30
TOI_THIEU_KY_TU = 20


@dataclass(slots=True)
class TaiLieuKeo:
    ma: str
    ten: str
    url: str
    phien_ban: str
    loai: str
    van_ban: str
    da_bo: list[str] = field(default_factory=list)
    item_codes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class KetQuaKeo:
    tai_lieu: list[TaiLieuKeo] = field(default_factory=list)
    # Tệp CÒN trên nguồn (kể cả tệp đọc lỗi tạm thời) — tài liệu ngoài tập
    # này mới bị coi là đã mất.
    con_tren_nguon: set[str] = field(default_factory=set)
    loi: list[str] = field(default_factory=list)
    bo_qua: list[str] = field(default_factory=list)


def _bam(van_ban: str) -> str:
    return hashlib.sha256(van_ban.encode("utf-8")).hexdigest()


async def _doc_tep(phien: google_api.PhienGoogle, tep: google_api.TepNgoai,
                   pham_vi_sheet: str | None) -> TaiLieuKeo | None:
    if tep.mime == google_api.MIME_DOC:
        kq = kd01.loc_van_ban(await phien.van_ban_doc(tep.ma))
        loai = "google_docs"
    elif tep.mime == google_api.MIME_SHEET:
        phan: list[str] = []
        da_bo: list[str] = []
        ma_hang: list[str] = []
        for ten, hang in await phien.bang(tep.ma, pham_vi_sheet):
            k = kd01.loc_bang(ten, hang)
            if k.van_ban:
                phan.append(k.van_ban)
            da_bo.extend(k.da_bo)
            ma_hang.extend(m for m in k.item_codes if m not in ma_hang)
        kq = kd01.KetQuaLoc(van_ban="\n\n".join(phan), da_bo=da_bo, item_codes=ma_hang)
        loai = "google_sheets"
    elif tep.mime in google_api.MIME_VAN_BAN:
        kq = kd01.loc_van_ban(await phien.van_ban_tep(tep.ma))
        loai = "google_drive"
    else:
        return None
    return TaiLieuKeo(
        ma=tep.ma, ten=tep.ten, url=tep.url, phien_ban=tep.phien_ban, loai=loai,
        van_ban=kq.van_ban, da_bo=kq.da_bo, item_codes=kq.item_codes,
    )


async def keo(phien: google_api.PhienGoogle, nguon: dict) -> KetQuaKeo:
    """Kéo tài liệu của một nguồn. Lỗi cấp NGUỒN thì ném; lỗi cấp tệp thì ghi lại."""
    kq = KetQuaKeo()
    ma = str(nguon["ma_ngoai"])
    if nguon["loai"] in ("google_docs", "google_sheets"):
        tep = await phien.thong_tin(ma)
        doc = await _doc_tep(phien, tep, nguon.get("pham_vi_sheet"))
        if doc is None:
            raise google_api.LoiGoogle(
                f"Tệp {tep.ten} có định dạng {tep.mime}, không phải "
                f"{'Google Docs' if nguon['loai'] == 'google_docs' else 'Google Sheets'}"
            )
        kq.tai_lieu.append(doc)
        kq.con_tren_nguon.add(tep.ma)
        return kq

    for tep in await phien.liet_ke_thu_muc(ma):
        if tep.mime == google_api.MIME_THU_MUC:
            kq.bo_qua.append(f"{tep.ten}: thư mục con không được đọc (chỉ đọc một tầng)")
            continue
        try:
            doc = await _doc_tep(phien, tep, None)
        except google_api.LoiGoogle as exc:
            if not exc.vinh_vien:
                kq.con_tren_nguon.add(tep.ma)
            kq.loi.append(f"{tep.ten}: {exc}")
            continue
        if doc is None:
            kq.bo_qua.append(f"{tep.ten}: định dạng {tep.mime} chưa hỗ trợ — chuyển sang Google Docs")
            continue
        kq.con_tren_nguon.add(tep.ma)
        kq.tai_lieu.append(doc)
    return kq


async def _gianh(nguon_id: UUID) -> dict | None:
    return await db.fetchrow(
        f"""
        UPDATE nguon_tri_thuc
        SET trang_thai='dang_dong_bo', dong_bo_luc=now()
        WHERE id=$1 AND (
            trang_thai <> 'dang_dong_bo'
            OR dong_bo_luc < now() - interval '{KET_LAI_SAU_PHUT} minutes'
        )
        RETURNING *
        """,
        nguon_id,
    )


def _meta(nguon: dict, tl: TaiLieuKeo) -> rag.MetaNguon:
    ma_hang = list(nguon.get("item_codes") or [])
    ma_hang.extend(m for m in tl.item_codes if m not in ma_hang)
    return rag.MetaNguon(
        source_type=tl.loai,
        source_ref=tl.ma,
        external_source_uri=tl.url or None,
        nguon_tri_thuc_id=nguon["id"],
        audience_scope=str(nguon["audience_scope"]),
        item_codes=ma_hang,
        effective_from=nguon.get("effective_from"),
        effective_to=nguon.get("effective_to"),
        content_hash=_bam(tl.van_ban),
        source_version=tl.phien_ban or None,
    )


async def _ghi_mot(nguon: dict, tl: TaiLieuKeo, kq: dict, actor: str) -> None:
    if tl.da_bo:
        kq["kd01"].append({"tai_lieu": tl.ten, "so_dong_bo": len(tl.da_bo),
                           "vi_du": [d[:120] for d in tl.da_bo[:3]]})
    doc = await db.fetchrow(
        """
        SELECT d.id, d.lifecycle_status, d.luu_tru_ly_do,
               d.current_published_version_id,
               v.id AS v_id, v.status AS v_status, v.index_status AS v_index,
               v.content_hash AS v_hash
        FROM documents d
        LEFT JOIN LATERAL (
            SELECT id, status, index_status, content_hash
            FROM document_versions WHERE document_id=d.id
            ORDER BY version DESC LIMIT 1
        ) v ON true
        WHERE d.nguon_tri_thuc_id=$1 AND d.source_ref=$2
        ORDER BY d.updated_at DESC LIMIT 1
        """,
        nguon["id"],
        tl.ma,
    )
    if doc and doc["lifecycle_status"] == "archived" and doc["luu_tru_ly_do"] is None:
        kq["bo_qua"].append(f"{tl.ten}: đã được lưu trữ tay trên dashboard — không tự đưa lại")
        return
    if len(tl.van_ban) < TOI_THIEU_KY_TU:
        kq["bo_qua"].append(f"{tl.ten}: không còn nội dung tư vấn sau khi lọc (KD-01) hoặc tệp trống")
        return

    meta = _meta(nguon, tl)
    tu_dong = nguon["che_do_xuat_ban"] == "tu_dong"
    if doc and doc["v_hash"] == meta.content_hash and doc["v_index"] == "ready":
        kq["khong_doi"] += 1
        await db.execute(
            """
            UPDATE documents
            SET external_source_uri=$2, audience_scope=$3, item_codes=$4,
                effective_from=$5, effective_to=$6,
                lifecycle_status=CASE
                    WHEN lifecycle_status='archived' AND luu_tru_ly_do='nguon_mat'
                    THEN CASE WHEN current_published_version_id IS NULL
                              THEN 'draft' ELSE 'published' END
                    ELSE lifecycle_status END,
                luu_tru_ly_do=NULL
            WHERE id=$1
            """,
            doc["id"], meta.external_source_uri, meta.audience_scope,
            list(meta.item_codes), meta.effective_from, meta.effective_to,
        )
        # Nháp chờ duyệt từ trước, nay nguồn đã chuyển sang tự động: xuất bản.
        if tu_dong and doc["v_status"] == "draft":
            await rag.publish_version(
                document_id=doc["id"], version_id=doc["v_id"],
                account_id=nguon["account_id"], actor=actor,
            )
            kq["da_xuat_ban"] += 1
        return

    nhap = await rag.save_draft(
        title=tl.ten,
        source=f"google:{nguon['id']}:{tl.ma}",
        text=tl.van_ban,
        account_id=nguon["account_id"],
        actor=actor,
        document_id=doc["id"] if doc else None,
        meta=meta,
    )
    kq["cap_nhat" if doc else "tao_moi"] += 1
    if tu_dong:
        await rag.publish_version(
            document_id=nhap["document_id"], version_id=nhap["version_id"],
            account_id=nguon["account_id"], actor=actor,
        )
        kq["da_xuat_ban"] += 1
    else:
        kq["cho_duyet"] += 1


async def _luu_tru_mat(nguon_id: UUID, con: set[str], actor: str) -> list[str]:
    rows = await db.fetch(
        """
        UPDATE documents
        SET lifecycle_status='archived', luu_tru_ly_do='nguon_mat', updated_at=now()
        WHERE nguon_tri_thuc_id=$1 AND lifecycle_status <> 'archived'
          AND NOT (coalesce(source_ref, '') = ANY($2::text[]))
        RETURNING id, title
        """,
        nguon_id,
        sorted(con),
    )
    for r in rows:
        await db.log_event("knowledge.archived", actor=actor, ref_id=r["id"],
                           ly_do="nguon_mat", nguon_tri_thuc_id=str(nguon_id))
    return [str(r["title"]) for r in rows]


async def ap_meta_nguon(nguon_id: UUID) -> None:
    """Đổi đối tượng/hiệu lực của nguồn có tác dụng NGAY, không chờ lượt đồng bộ."""
    await db.execute(
        """
        UPDATE documents d
        SET audience_scope=n.audience_scope, effective_from=n.effective_from,
            effective_to=n.effective_to, updated_at=now()
        FROM nguon_tri_thuc n
        WHERE n.id=$1 AND d.nguon_tri_thuc_id=n.id
        """,
        nguon_id,
    )


async def dong_bo_nguon(nguon_id: UUID, *, actor: str = "dong_bo_google") -> dict[str, Any]:
    """Một lượt đồng bộ một nguồn. Trả kết quả; không bao giờ để nguồn kẹt."""
    nguon = await _gianh(nguon_id)
    if nguon is None:
        ton_tai = await db.fetchrow("SELECT id FROM nguon_tri_thuc WHERE id=$1", nguon_id)
        if ton_tai is None:
            raise LookupError("Không tìm thấy nguồn tri thức")
        return {"dang_chay": True}

    kq: dict[str, Any] = {
        "tao_moi": 0, "cap_nhat": 0, "khong_doi": 0, "cho_duyet": 0,
        "da_xuat_ban": 0, "luu_tru": [], "loi": [], "kd01": [], "bo_qua": [],
    }
    loi_nguon: str | None = None
    try:
        khoa = google_api.doc_khoa()
        async with google_api.tao_client() as client:
            token = await google_api.lay_token(client, khoa)
            phien = google_api.PhienGoogle(client, token)
            try:
                keo_ve = await keo(phien, nguon)
            except google_api.LoiGoogle as exc:
                if exc.vinh_vien:
                    kq["luu_tru"] = await _luu_tru_mat(nguon["id"], set(), actor)
                raise
        kq["loi"].extend(keo_ve.loi)
        kq["bo_qua"].extend(keo_ve.bo_qua)
        for tl in keo_ve.tai_lieu:
            try:
                await _ghi_mot(nguon, tl, kq, actor)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — một tệp hỏng không chặn tệp khác
                kq["loi"].append(f"{tl.ten}: {type(exc).__name__}: {exc}"[:400])
        kq["luu_tru"] = await _luu_tru_mat(nguon["id"], keo_ve.con_tren_nguon, actor)
    except asyncio.CancelledError:
        loi_nguon = "Lượt đồng bộ bị dừng giữa chừng (ứng dụng tắt)"
        raise
    except google_api.GoogleChuaCauHinh as exc:
        loi_nguon = str(exc)
    except google_api.LoiGoogle as exc:
        loi_nguon = str(exc)
    except Exception as exc:  # noqa: BLE001 — mọi kiểu hỏng đều phải hiện lên nguồn
        loi_nguon = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        trang_thai, loi_cuoi = _ket_luan(kq, loi_nguon)
        await db.execute(
            """
            UPDATE nguon_tri_thuc
            SET trang_thai=$2, loi_cuoi=$3, ket_qua_cuoi=$4,
                dong_bo_xong_luc=CASE WHEN $2 IN ('ok','canh_bao') THEN now()
                                      ELSE dong_bo_xong_luc END
            WHERE id=$1
            """,
            nguon["id"], trang_thai, loi_cuoi, kq,
        )
        await db.log_event(
            "tri_thuc.dong_bo_loi" if trang_thai == "loi" else "tri_thuc.dong_bo",
            actor=actor, ref_id=nguon["id"], trang_thai=trang_thai,
            loi=loi_cuoi, tao_moi=kq["tao_moi"], cap_nhat=kq["cap_nhat"],
            khong_doi=kq["khong_doi"], luu_tru=len(kq["luu_tru"]),
        )
    # `loi` (danh sách lỗi từng tệp) và `loi_cuoi` (câu tổng kết) là HAI khoá:
    # gộp chung một tên thì cái sau đè cái trước, và lỗi cấp nguồn biến mất.
    return {**kq, "trang_thai": trang_thai, "loi_cuoi": loi_cuoi}


def _ket_luan(kq: dict, loi_nguon: str | None) -> tuple[str, str | None]:
    if loi_nguon:
        return "loi", loi_nguon
    if kq["loi"]:
        return "loi", f"{len(kq['loi'])} tài liệu đồng bộ lỗi: {kq['loi'][0]}"[:500]
    if kq["luu_tru"]:
        return "canh_bao", (
            f"{len(kq['luu_tru'])} tài liệu không còn trên Google (bị xoá hoặc thu hồi "
            f"quyền) — đã ngừng dùng: {', '.join(kq['luu_tru'][:3])}"
        )[:500]
    if kq["kd01"]:
        return "canh_bao", (
            "Đã bỏ dòng/cột giá, tồn kho, khuyến mãi hoặc đơn hàng khỏi "
            f"{len(kq['kd01'])} tài liệu (KD-01: ERPNext là nguồn duy nhất) — "
            "nên gỡ chúng khỏi tài liệu gốc"
        )
    if kq["bo_qua"]:
        return "canh_bao", f"Bỏ qua {len(kq['bo_qua'])} tệp: {kq['bo_qua'][0]}"[:500]
    return "ok", None


async def dong_bo_den_han(*, actor: str = "dong_bo_google") -> dict[str, Any]:
    """Một nhịp của vòng nền: đồng bộ các nguồn đã tới chu kỳ."""
    if google_api.email_dich_vu() is None:
        n = await db.fetchrow("SELECT count(*) AS n FROM nguon_tri_thuc WHERE bat")
        return {"chua_cau_hinh": True, "so_nguon": int((n or {}).get("n") or 0)}
    rows = await db.fetch(
        f"""
        SELECT id FROM nguon_tri_thuc
        WHERE bat AND (
            dong_bo_luc IS NULL
            OR (trang_thai <> 'dang_dong_bo'
                AND dong_bo_luc + make_interval(mins => chu_ky_phut) <= now())
            OR (trang_thai = 'dang_dong_bo'
                AND dong_bo_luc < now() - interval '{KET_LAI_SAU_PHUT} minutes')
        )
        ORDER BY dong_bo_luc NULLS FIRST
        LIMIT 20
        """
    )
    ket: dict[str, Any] = {"da_chay": 0, "loi": 0}
    for r in rows:
        kq = await dong_bo_nguon(r["id"], actor=actor)
        ket["da_chay"] += 1
        if kq.get("trang_thai") == "loi":
            ket["loi"] += 1
    return ket


async def _nhip(worker_id: str, chi_tiet: dict) -> None:
    await db.execute(
        "INSERT INTO worker_heartbeats (worker_name, worker_id, last_seen_at, detail) "
        "VALUES ($1, $2, now(), $3) "
        "ON CONFLICT (worker_name) DO UPDATE SET worker_id = excluded.worker_id, "
        "last_seen_at = excluded.last_seen_at, detail = excluded.detail",
        WORKER, worker_id, chi_tiet,
    )


async def vong_dong_bo_loop(*, worker_id: str, moi_giay: float = 60.0, log_error=None) -> None:
    """Vòng nền. Nhịp tim ghi MỖI vòng — kể cả khi chưa cấu hình — để
    `san_sang` phân biệt "chưa cấu hình" với "vòng đã chết"."""
    while True:
        try:
            ket = await dong_bo_den_han()
            await _nhip(worker_id, ket)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
        await asyncio.sleep(moi_giay)

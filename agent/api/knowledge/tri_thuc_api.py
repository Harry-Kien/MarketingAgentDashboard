"""API Knowledge Base: Draft/Published, versioning, rollback và probe RAG."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from agent import db
from agent.tri_thuc import rag, tach_tep
from agent.operations.lich_lam_viec import VN
from agent.core.nen_tang import sql_khong_phai_tai_khoan_phong_thu
from agent.security.xac_thuc import duoc_phep

from agent.api.phu_thuoc import can_quyen


router = APIRouter(prefix="/api")
GLOBAL_ACCOUNT_ID = UUID(int=0)


def _actor(user: dict) -> tuple[str, UUID | None]:
    try:
        actor_id = UUID(str(user["id"]))
    except (KeyError, TypeError, ValueError):
        actor_id = None
    return str(user.get("ten_dang_nhap") or user.get("ho_ten") or "unknown"), actor_id


async def _account_scope(account_id: UUID, user: dict) -> UUID | None:
    """Chốt tenant ở Backend; quyền cấu hình không tự mở mọi account."""
    try:
        user_id = UUID(str(user["id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(403, "Không xác định được phạm vi tài khoản") from exc
    can_see_all = duoc_phep(user, "hoi_thoai.xem_tat_ca")
    if account_id == GLOBAL_ACCOUNT_ID:
        if not can_see_all:
            raise HTTPException(403, "Chỉ quản trị được quản lý kho tri thức dùng chung")
        return None
    allowed = await db.fetchrow(
        """
        SELECT id FROM channel_accounts account
        WHERE account.id=$1 AND (
            $3 OR EXISTS (
                SELECT 1 FROM account_memberships membership
                WHERE membership.account_id=account.id
                  AND membership.user_id=$2
            )
        )
        """,
        account_id,
        user_id,
        can_see_all,
    )
    if allowed is None:
        raise HTTPException(403, "Không có quyền truy cập kho tri thức của tài khoản")
    return account_id


async def _document_scope(
    document_id: UUID, account_id: UUID, user: dict
) -> tuple[dict, UUID | None]:
    scope = await _account_scope(account_id, user)
    row = await db.fetchrow(
        "SELECT * FROM documents WHERE id=$1 AND account_id IS NOT DISTINCT FROM $2",
        document_id,
        scope,
    )
    if row is None:
        raise HTTPException(404, "Không tìm thấy tài liệu trong tài khoản")
    return row, scope


@router.get("/knowledge/accounts")
async def knowledge_accounts(
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> list[dict]:
    try:
        user_id = UUID(str(user["id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(403, "Không xác định được phạm vi tài khoản") from exc
    can_see_all = duoc_phep(user, "hoi_thoai.xem_tat_ca")
    rows = await db.fetch(
        f"""
        SELECT account.id, account.display_name, account.channel
        FROM channel_accounts account
        WHERE {sql_khong_phai_tai_khoan_phong_thu("account")}
          AND ($2 OR EXISTS (
            SELECT 1 FROM account_memberships membership
            WHERE membership.account_id=account.id
              AND membership.user_id=$1
          ))
        ORDER BY (account.status='active') DESC, account.display_name
        """,
        user_id,
        can_see_all,
    )
    result = [
        {"id": str(row["id"]), "name": row["display_name"], "channel": row["channel"]}
        for row in rows
    ]
    if can_see_all:
        result.insert(0, {
            "id": str(GLOBAL_ACCOUNT_ID),
            "name": "Kho dùng chung / dữ liệu legacy",
            "channel": "system",
        })
    return result


@router.get("/knowledge")
async def list_documents(
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> list[dict]:
    scope = await _account_scope(account_id, user)
    rows = await db.fetch(
        """
        SELECT d.id, d.title, d.source, d.chunk_count, d.lifecycle_status,
               d.created_at, d.updated_at,
               d.source_type, d.source_ref, d.external_source_uri,
               d.audience_scope, d.item_codes, d.effective_from, d.effective_to,
               d.nguon_tri_thuc_id, nguon.ten AS nguon_ten,
               draft.id AS draft_version_id,
               draft.version AS draft_version,
               draft.index_status, draft.index_error,
               draft.source_version AS draft_source_version,
               published.id AS published_version_id,
               published.version AS published_version,
               published.published_at,
               published.source_version AS published_source_version
        FROM documents d
        LEFT JOIN document_versions draft ON draft.id=d.current_draft_version_id
        LEFT JOIN document_versions published
          ON published.id=d.current_published_version_id
        LEFT JOIN nguon_tri_thuc nguon ON nguon.id=d.nguon_tri_thuc_id
        WHERE d.account_id IS NOT DISTINCT FROM $1
          AND d.lifecycle_status <> 'archived'
        ORDER BY d.updated_at DESC
        """,
        scope,
    )
    return [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "source": row["source"],
            "chunks": row["chunk_count"],
            "status": row["lifecycle_status"],
            "draft_version_id": str(row["draft_version_id"]) if row["draft_version_id"] else None,
            "draft_version": row["draft_version"],
            "index_status": row["index_status"],
            "index_error": row["index_error"],
            "published_version_id": (
                str(row["published_version_id"]) if row["published_version_id"] else None
            ),
            "published_version": row["published_version"],
            "published_at": row["published_at"].isoformat() if row["published_at"] else None,
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
            **_metadata(row),
        }
        for row in rows
    ]


def _hieu_luc(tu: datetime | None, den: datetime | None) -> str:
    bay_gio = datetime.now(timezone.utc)
    if tu is not None and tu > bay_gio:
        return "chua_toi"
    if den is not None and den <= bay_gio:
        return "het_han"
    return "dang_hieu_luc"


def _metadata(row: dict) -> dict:
    """Metadata INT-01 cho dashboard: nguồn gốc, đối tượng, hiệu lực, chỉ mục."""
    if row.get("draft_version"):
        indexing = rag.trang_thai_lap_chi_muc("draft", row.get("index_status"))
    elif row.get("published_version"):
        indexing = "da_xuat_ban"
    else:
        indexing = "nhap"
    return {
        "source_type": row["source_type"],
        "source_ref": row["source_ref"],
        "external_source_uri": row["external_source_uri"],
        "nguon_tri_thuc_id": str(row["nguon_tri_thuc_id"]) if row["nguon_tri_thuc_id"] else None,
        "nguon_ten": row.get("nguon_ten"),
        "audience_scope": row["audience_scope"],
        "item_codes": list(row["item_codes"] or []),
        "effective_from": row["effective_from"].isoformat() if row["effective_from"] else None,
        "effective_to": row["effective_to"].isoformat() if row["effective_to"] else None,
        "hieu_luc": _hieu_luc(row["effective_from"], row["effective_to"]),
        "indexing_status": indexing,
        "source_version": row.get("draft_source_version") or row.get("published_source_version"),
        "dong_bo_tu_google": row["source_type"] in rag.NGUON_GOOGLE,
    }


@router.get("/knowledge/{document_id}")
async def document_detail(
    document_id: UUID,
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict:
    await _document_scope(document_id, account_id, user)
    row = await db.fetchrow(
        """
        SELECT d.id, d.title, d.source, d.lifecycle_status,
               d.source_type, d.source_ref, d.external_source_uri,
               d.audience_scope, d.item_codes, d.effective_from, d.effective_to,
               d.nguon_tri_thuc_id,
               draft.id AS draft_version_id, draft.version AS draft_version,
               draft.content AS draft_content, draft.index_status,
               draft.index_error,
               published.id AS published_version_id,
               published.version AS published_version,
               published.content AS published_content,
               published.published_at
        FROM documents d
        LEFT JOIN document_versions draft ON draft.id=d.current_draft_version_id
        LEFT JOIN document_versions published
          ON published.id=d.current_published_version_id
        WHERE d.id=$1
        """,
        document_id,
    )
    if row is None:
        raise HTTPException(404, "Không tìm thấy tài liệu")
    ra = {
        key: (str(value) if key.endswith("_id") and value is not None else value)
        for key, value in dict(row).items()
    }
    ra["item_codes"] = list(row["item_codes"] or [])
    ra["dong_bo_tu_google"] = row["source_type"] in rag.NGUON_GOOGLE
    return ra


@router.get("/knowledge/{document_id}/versions")
async def document_versions(
    document_id: UUID,
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> list[dict]:
    await _document_scope(document_id, account_id, user)
    rows = await db.fetch(
        """
        SELECT id, version, status, content, index_status, index_error,
               chunk_count, created_at, published_at, content_hash,
               source_version, superseded_at
        FROM document_versions
        WHERE document_id=$1 ORDER BY version DESC
        """,
        document_id,
    )
    return [
        {
            **dict(row),
            "id": str(row["id"]),
            "created_at": row["created_at"].isoformat(),
            "published_at": row["published_at"].isoformat() if row["published_at"] else None,
            "superseded_at": row["superseded_at"].isoformat() if row["superseded_at"] else None,
            "indexing_status": rag.trang_thai_lap_chi_muc(row["status"], row["index_status"]),
        }
        for row in rows
    ]


_META_TAY = ("audience_scope", "item_codes", "effective_from", "effective_to")


class DocBody(BaseModel):
    account_id: UUID
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=20)
    # Metadata INT-01 cho tài liệu nhập tay. Không gửi trường nào = giữ
    # nguyên metadata đang có (client cũ không vô tình xoá hiệu lực).
    audience_scope: Literal["customer_public", "internal_only"] | None = None
    item_codes: list[str] | None = Field(default=None, max_length=200)
    effective_from: datetime | None = None
    effective_to: datetime | None = None


def _gio_vn(t: datetime | None) -> datetime | None:
    if t is None or t.tzinfo is not None:
        return t
    return t.replace(tzinfo=VN)


def _meta_tay(body: DocBody, document: dict | None) -> rag.MetaNguon | None:
    if document is not None and document.get("source_type") in rag.NGUON_GOOGLE:
        # Cùng chốt với rag.save_draft, nói sớm và rõ hơn cho dashboard.
        raise HTTPException(
            409, "Tài liệu này đồng bộ từ Google — sửa ở tài liệu gốc rồi bấm Đồng bộ ngay"
        )
    if not (set(_META_TAY) & body.model_fields_set):
        return None
    tu, den = _gio_vn(body.effective_from), _gio_vn(body.effective_to)
    if tu and den and den <= tu:
        raise HTTPException(422, "Ngày hết hiệu lực phải sau ngày bắt đầu hiệu lực")
    loai = str(document.get("source_type") or "nhap_tay") if document else "nhap_tay"
    return rag.MetaNguon(
        source_type=loai,
        source_ref=document.get("source_ref") if document else None,
        external_source_uri=document.get("external_source_uri") if document else None,
        audience_scope=body.audience_scope or "customer_public",
        item_codes=[m.strip() for m in body.item_codes or [] if m.strip()],
        effective_from=tu,
        effective_to=den,
    )


async def _save(body: DocBody, user: dict, document_id: UUID | None = None) -> dict:
    scope = await _account_scope(body.account_id, user)
    actor, actor_id = _actor(user)
    source = f"dashboard:{uuid4()}"
    document: dict | None = None
    if document_id is not None:
        document, scope = await _document_scope(document_id, body.account_id, user)
        source = str(document["source"])
    meta = _meta_tay(body, document)
    try:
        result = await rag.save_draft(
            document_id=document_id,
            title=body.title,
            source=source,
            text=body.text,
            account_id=scope,
            actor=actor,
            actor_id=actor_id,
            meta=meta,
            # Người đang mở sẵn form "Sửa nháp" bấm lưu sau khi tài liệu bị lưu
            # trữ: không có cờ này thì bản đã xuất bản cũ lặng lẽ quay lại.
            tu_choi_neu_luu_tru=True,
        )
    except rag.KnowledgeConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (LookupError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            503, f"Đã lưu Draft nhưng lập chỉ mục thất bại: {type(exc).__name__}: {exc}"
        ) from exc
    return {
        "document_id": str(result["document_id"]),
        "version_id": str(result["version_id"]),
        "version": result["version"],
        "index_status": result["index_status"],
        "chunks": result["chunks"],
        "status": "draft",
    }


# Mỗi tệp là một tiến trình con. Không có trần thì mười người cùng tải là mười
# tiến trình giành CPU với việc trả lời khách.
_DANG_TACH = asyncio.Semaphore(2)


@router.post("/knowledge/tach-tep")
async def tach_tep_tai_len(
    tep: UploadFile = File(...),
    _q: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    """Trả chữ tách từ tệp để người dùng soát. KHÔNG lưu, KHÔNG tạo embedding."""
    du_lieu = await tep.read(tach_tep.TEP_TOI_DA + 1)
    if len(du_lieu) > tach_tep.TEP_TOI_DA:
        raise HTTPException(413, f"Tệp lớn hơn {tach_tep.TEP_TOI_DA // 1024 // 1024} MB")
    try:
        async with _DANG_TACH:
            ket_qua = await asyncio.to_thread(tach_tep.tach_rieng, tep.filename or "", du_lieu)
    except tach_tep.LoiTep as exc:
        raise HTTPException(422, str(exc)) from exc
    return asdict(ket_qua)


@router.post("/knowledge", status_code=status.HTTP_201_CREATED)
async def add_document(
    body: DocBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    return await _save(body, user)


@router.put("/knowledge/{document_id}/draft")
async def update_document_draft(
    document_id: UUID,
    body: DocBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    return await _save(body, user, document_id)


class VersionBody(BaseModel):
    account_id: UUID
    version_id: UUID


@router.post("/knowledge/{document_id}/publish")
async def publish_document(
    document_id: UUID,
    body: VersionBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    _document, scope = await _document_scope(document_id, body.account_id, user)
    actor, actor_id = _actor(user)
    try:
        result = await rag.publish_version(
            document_id=document_id, version_id=body.version_id,
            account_id=scope, actor=actor, actor_id=actor_id,
            tu_choi_neu_luu_tru=True,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (rag.KnowledgeConflict, rag.KnowledgeNotReady) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {**result, "document_id": str(result["document_id"]), "version_id": str(result["version_id"])}


@router.post("/knowledge/{document_id}/rollback")
async def rollback_document(
    document_id: UUID,
    body: VersionBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    _document, scope = await _document_scope(document_id, body.account_id, user)
    actor, actor_id = _actor(user)
    try:
        result = await rag.rollback_version(
            document_id=document_id, source_version_id=body.version_id,
            account_id=scope, actor=actor, actor_id=actor_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (rag.KnowledgeConflict, rag.KnowledgeNotReady) as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, f"Rollback chưa hoàn tất: {type(exc).__name__}: {exc}") from exc
    return {**result, "document_id": str(result["document_id"]), "version_id": str(result["version_id"])}


@router.delete("/knowledge/{document_id}")
async def delete_document(
    document_id: UUID,
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    await _document_scope(document_id, account_id, user)
    actor, _actor_id = _actor(user)
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE documents SET lifecycle_status='archived', updated_at=now() WHERE id=$1",
                document_id,
            )
            await conn.execute(
                "INSERT INTO events (kind,actor,ref_id,detail) VALUES ('knowledge.archived',$1,$2,'{}')",
                actor,
                document_id,
            )
    return {"ok": True, "archived": True}


class ProbeBody(BaseModel):
    account_id: UUID
    question: str = Field(min_length=2)
    # Mặc định thử ĐÚNG góc nhìn của khách (không thấy tài liệu nội bộ).
    gom_noi_bo: bool = False


@router.post("/knowledge/probe")
async def probe(
    body: ProbeBody,
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict:
    scope = await _account_scope(body.account_id, user)
    # Chỉ truyền cờ khi bật: giữ nguyên lời gọi cũ cho mọi bản giả lập
    # `retrieve(q, k=5, account_id=...)` đang có.
    them: dict = {"gom_noi_bo": True} if body.gom_noi_bo else {}
    hits = (
        await rag.retrieve(body.question, k=5, account_id=scope, **them)
        if scope is not None
        else await rag.retrieve(body.question, k=5, **them)
    )
    return {
        "hits": [
            {
                "doc": hit.doc_title,
                "document_id": str(hit.document_id) if hit.document_id else None,
                "version_id": str(hit.version_id) if hit.version_id else None,
                "version": hit.version,
                "chunk_id": str(hit.chunk_id) if hit.chunk_id else None,
                "source": hit.source,
                "published_at": hit.published_at.isoformat() if hit.published_at else None,
                "score": round(hit.score, 4),
                "excerpt": hit.content[:280],
            }
            for hit in hits
        ]
    }

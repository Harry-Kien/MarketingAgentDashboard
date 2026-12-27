"""Quản trị yêu cầu lưu trữ/xóa dữ liệu với phê duyệt bốn mắt.

Endpoint trong module này cố ý chỉ thực thi dry-run. Xóa thật là thao tác không
hoàn tác và phải đi qua quy trình pháp lý/vận hành riêng sau khi kiểm tra kết quả.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException


from agent.api.phu_thuoc import can_quyen
from agent.customers.luu_tru_du_lieu import (
    PostgresRetentionRepository,
    RetentionConflict,
    RetentionNotFound,
)


router = APIRouter(prefix="/api/data-retention", tags=["data-retention"])


def get_retention_repository() -> PostgresRetentionRepository:
    return PostgresRetentionRepository()


def _actor(user: dict) -> UUID:
    return UUID(str(user["id"]))


async def _call(operation):
    try:
        return await operation
    except RetentionNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except RetentionConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/jobs")
async def list_retention_jobs(
    _: dict = Depends(can_quyen("khach.xoa")),
    repository: PostgresRetentionRepository = Depends(get_retention_repository),
):
    return {"jobs": await repository.list_jobs()}


@router.post("/jobs/{job_id}/approve")
async def approve_retention_job(
    job_id: UUID,
    user: dict = Depends(can_quyen("khach.xoa")),
    repository: PostgresRetentionRepository = Depends(get_retention_repository),
):
    return await _call(repository.approve(job_id, actor_id=_actor(user)))


@router.post("/jobs/{job_id}/cancel")
async def cancel_retention_job(
    job_id: UUID,
    user: dict = Depends(can_quyen("khach.xoa")),
    repository: PostgresRetentionRepository = Depends(get_retention_repository),
):
    return await _call(repository.cancel(job_id, actor_id=_actor(user)))


@router.post("/jobs/{job_id}/execute-dry-run")
async def execute_retention_dry_run(
    job_id: UUID,
    user: dict = Depends(can_quyen("khach.xoa")),
    repository: PostgresRetentionRepository = Depends(get_retention_repository),
):
    return await _call(repository.execute_dry_run(job_id, actor_id=_actor(user)))


@router.post("/jobs/{job_id}/continue-pending")
async def continue_pending_retention_job(
    job_id: UUID,
    user: dict = Depends(can_quyen("khach.xoa")),
):
    """Tiếp tục xử lý và hoàn tất phiếu xóa `status = 'running'` còn chờ từ Phase 1 hoặc sau khi ERPNext phục hồi (`PDPL`)."""
    from agent.security import du_lieu_ca_nhan

    try:
        return await du_lieu_ca_nhan.tiep_tuc_hoan_tat_phieu_xoa_treo(
            job_id,
            actor=str(user.get("ten_dang_nhap") or user.get("id") or "system"),
            actor_user=user,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except du_lieu_ca_nhan.ConNghiaVuChuaHoanTat as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

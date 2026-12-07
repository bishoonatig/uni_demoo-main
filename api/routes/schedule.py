from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from schemas.schedule import ScheduleSessionSwap, ScheduleSessionUpdate
from services.session_service import (
    delete_schedule_session as svc_delete_schedule_session,
    get_saved_schedule as svc_get_saved_schedule,
    get_schedule_quality_diagnostics as svc_get_schedule_quality_diagnostics,
    lock_schedule_session as svc_lock_schedule_session,
    unlock_schedule_session as svc_unlock_schedule_session,
    swap_schedule_sessions as svc_swap_schedule_sessions,
    update_schedule_session as svc_update_schedule_session,
)

router = APIRouter()


@router.get("/schedule")
def get_saved_schedule() -> dict[str, Any]:
    return svc_get_saved_schedule()


@router.get("/schedule/quality-diagnostics")
def get_schedule_quality_diagnostics() -> dict[str, Any]:
    return svc_get_schedule_quality_diagnostics()


@router.patch("/schedule/sessions/{session_id}")
def update_schedule_session(
    session_id: int, update: ScheduleSessionUpdate
) -> dict[str, Any]:
    return svc_update_schedule_session(session_id, update)


@router.delete("/schedule/sessions/{session_id}")
def delete_schedule_session(session_id: int) -> dict[str, int]:
    return svc_delete_schedule_session(session_id)


@router.post("/schedule/sessions/{session_id}/lock")
def lock_schedule_session(session_id: int) -> dict[str, Any]:
    return svc_lock_schedule_session(session_id)


@router.delete("/schedule/sessions/{session_id}/lock")
def unlock_schedule_session(session_id: int) -> dict[str, Any]:
    return svc_unlock_schedule_session(session_id)


@router.post("/schedule/sessions/swap")
def swap_schedule_sessions(update: ScheduleSessionSwap) -> dict[str, Any]:
    return svc_swap_schedule_sessions(update)

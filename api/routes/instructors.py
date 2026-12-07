from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from schemas.instructors import FridayAvailabilityUpdate, InstructorPermissionsUpdate
from services.instructor_service import (
    update_friday_availability as svc_update_friday_availability,
    update_instructor_permissions as svc_update_instructor_permissions,
)

router = APIRouter()


@router.patch("/data/instructors/{instructor_id}/permissions")
def update_instructor_permissions(
    instructor_id: int, update: InstructorPermissionsUpdate
) -> dict[str, Any]:
    return svc_update_instructor_permissions(instructor_id, update)


@router.patch("/data/instructors/{instructor_id}/friday-availability")
def update_friday_availability(
    instructor_id: int, update: FridayAvailabilityUpdate
) -> dict[str, Any]:
    return svc_update_friday_availability(instructor_id, update)

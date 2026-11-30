from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from core.database import connect
from services.group_service import sync_course_groups
from services.offering_service import (
    delete_course_offering as svc_delete_course_offering,
    update_course_offering as svc_update_course_offering,
)

router = APIRouter()


@router.patch("/data/course_offerings/{offering_id}")
def update_course_offering(offering_id: int, values: dict[str, Any]) -> dict[str, Any]:
    return svc_update_course_offering(offering_id, values)


@router.delete("/data/course_offerings/{offering_id}")
def delete_course_offering(offering_id: int) -> dict[str, Any]:
    return svc_delete_course_offering(offering_id)


@router.post("/data/course_offerings/{offering_id}/generate-groups")
def generate_missing_offering_groups(offering_id: int):
    with connect() as connection:
        result = sync_course_groups(connection, offering_id)
        if result["groups"]:
            term_id = connection.execute(
                "SELECT academic_term_id FROM course_offerings WHERE id = %s",
                (offering_id,),
            ).fetchone()[0]
            connection.execute(
                "DELETE FROM timetable_sessions WHERE academic_term_id = %s",
                (term_id,),
            )
            result["timetable_invalidated_terms"] = [term_id]
        return result

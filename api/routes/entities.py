from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from core.config import DELETABLE_ENTITIES, ENTITIES
from core.database import connect
from core.utils import json_value
from services.group_service import group_label
from services.offering_service import create_course_offering, normalize_room_type, offering_teaching_types
from services.slot_service import replace_weekly_time_slots

try:
    import psycopg
    from psycopg import sql
except ImportError:
    psycopg = None  # type: ignore[assignment]
    sql = None  # type: ignore[assignment]

router = APIRouter()


@router.get("/data/{entity}")
def list_entity(entity: str):
    config = ENTITIES.get(entity)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown data type.")
    table, primary_key, _ = config
    with connect() as connection:
        cursor = connection.execute(
            sql.SQL("SELECT * FROM {} ORDER BY {}").format(
                sql.Identifier(table), sql.Identifier(primary_key)
            )
        )
        rows = cursor.fetchall()
        columns = [column.name for column in cursor.description]
    records = [
        {key: json_value(value) for key, value in zip(columns, row)}
        for row in rows
    ]
    if entity == "student_groups":
        for record in records:
            record["group_label"] = group_label(record["group_number"])
    if entity == "course_offerings":
        for record in records:
            record["teaching_types"] = offering_teaching_types(record)
    return records


@router.post("/data/{entity}")
def create_entity(entity: str, values: dict[str, Any]):
    if entity == "student_groups":
        raise HTTPException(
            status_code=405,
            detail="Student groups are created automatically from course offering totals.",
        )
    config = ENTITIES.get(entity)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown data type.")
    table, _, allowed_fields = config
    if not values or set(values) - set(allowed_fields):
        raise HTTPException(status_code=422, detail="Some fields are empty or not valid.")
    if entity == "courses":
        required_fields = {"code", "name", "department_id"}
        if set(values) != required_fields:
            raise HTTPException(
                status_code=422,
                detail="Enter the course code, name, and department.",
            )
    if entity == "time_slots":
        return replace_weekly_time_slots(values)
    if entity == "course_offerings":
        return create_course_offering(values)
    values = values.copy()
    if entity == "rooms" and "room_type" in values:
        values["room_type"] = normalize_room_type(values["room_type"])
    fields = tuple(values)
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, fields)),
        sql.SQL(", ").join(sql.Placeholder() for _ in fields),
    )
    try:
        with connect() as connection:
            cursor = connection.execute(statement, tuple(values[field] for field in fields))
            row = cursor.fetchone()
            columns = [column.name for column in cursor.description]
    except Exception as error:
        if psycopg and isinstance(error, psycopg.errors.UndefinedColumn):
            raise HTTPException(
                status_code=503,
                detail="The database schema is outdated. Run 02_timetable_schema.sql against this database, then try again.",
            ) from error
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=400,
                detail="Could not save the record. Check the required fields and links to other records.",
            ) from error
        raise
    record = {key: json_value(value) for key, value in zip(columns, row)}
    return record


@router.delete("/data/{entity}/{record_id}")
def delete_entity(entity: str, record_id: int) -> dict[str, Any]:
    if entity not in DELETABLE_ENTITIES:
        raise HTTPException(status_code=404, detail="This record type cannot be deleted.")
    table, primary_key, _ = ENTITIES[entity]
    invalidated_terms: list[int] = []
    try:
        with connect() as connection:
            cursor = connection.execute(
                sql.SQL("DELETE FROM {} WHERE {} = %s RETURNING {}").format(
                    sql.Identifier(table),
                    sql.Identifier(primary_key),
                    sql.Identifier(primary_key),
                ),
                (record_id,),
            )
            if cursor.fetchone() is None:
                raise HTTPException(status_code=404, detail="Record not found.")
    except Exception as error:
        if psycopg and isinstance(error, psycopg.errors.ForeignKeyViolation):
            raise HTTPException(
                status_code=409,
                detail="Cannot delete this record because other records still use it. Delete or change those records first.",
            ) from error
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=400,
                detail="Could not delete the record.",
            ) from error
        raise
    return {
        "id": record_id,
        "timetable_invalidated_terms": invalidated_terms,
    }

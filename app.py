"""Application facade for the University Timetable Generator.

This module exposes the FastAPI `app` instance and re-exports domain services,
configuration constants, and data models for backward compatibility with existing
scripts and tests.

For the modern modular architecture, see:
- `core/`: Configuration, database pooling, and migrations
- `schemas/`: Pydantic request and response models
- `services/`: Business logic, group sync, offering preparation, and scheduling
- `api/`: REST API routers and controllers
- `main.py`: Application entrypoint
"""

from __future__ import annotations

# Core & Configuration
from core.config import (
    BREAK_DURATION_MINUTES,
    COURSE_ACTIVITY_TYPES,
    DATABASE_URL,
    DELETABLE_ENTITIES,
    ENTITIES,
    FRIDAY,
    MAX_GROUP_SIZE,
    PERIOD_DURATION_MINUTES,
    PERIODS_PER_DAY,
    SATURDAY,
    TEACHING_DAYS,
    TIMETABLE_RULES_VERSION,
)
from core.database import (
    apply_schema_migrations,
    connect,
    connection_pool,
)
from core.utils import json_value

# Main App & Lifespan
from main import (
    app,
    create_app,
    lifespan,
)

# Schemas
from schemas.instructors import (
    FridayAvailabilityUpdate,
    InstructorPermissionsUpdate,
)
from schemas.schedule import (
    ScheduleSessionSwap,
    ScheduleSessionUpdate,
)

# Services
from services.generator_service import (
    _generate_lock,
    _generate_timetable_core as _generate_timetable,
    generate_timetable as generate,
)
from services.group_service import (
    add_missing_groups,
    add_missing_groups_by_total,
    build_group_sizes,
    build_schedule_group_ids,
    group_label,
    purge_term_schedule,
    resync_all_term_groups,
    sync_course_groups,
    sync_term_groups,
)
from services.instructor_service import (
    invalidate_instructor_schedule,
    update_friday_availability,
    update_instructor_permissions,
)
from services.offering_service import (
    build_course_activity_specs,
    build_offering_activity_sessions,
    create_course_offering,
    delete_course_offering,
    is_seconded_lecture,
    normalize_room_type,
    normalize_teaching_types,
    offering_teaching_types,
    prepare_course_offering,
    update_course_offering,
)
from services.session_service import (
    delete_schedule_session,
    get_saved_schedule,
    load_saved_schedule_sessions,
    swap_schedule_sessions,
    update_schedule_session,
)
from services.slot_service import (
    build_daily_periods,
    ensure_schedule_load_fits_slots,
    replace_weekly_time_slots,
    schedule_slot_window,
)

__all__ = [
    "BREAK_DURATION_MINUTES",
    "COURSE_ACTIVITY_TYPES",
    "DATABASE_URL",
    "DELETABLE_ENTITIES",
    "ENTITIES",
    "FRIDAY",
    "FridayAvailabilityUpdate",
    "InstructorPermissionsUpdate",
    "MAX_GROUP_SIZE",
    "PERIOD_DURATION_MINUTES",
    "PERIODS_PER_DAY",
    "SATURDAY",
    "ScheduleSessionSwap",
    "ScheduleSessionUpdate",
    "TEACHING_DAYS",
    "TIMETABLE_RULES_VERSION",
    "_generate_lock",
    "_generate_timetable",
    "add_missing_groups",
    "add_missing_groups_by_total",
    "app",
    "apply_schema_migrations",
    "build_course_activity_specs",
    "build_daily_periods",
    "build_group_sizes",
    "build_offering_activity_sessions",
    "build_schedule_group_ids",
    "connect",
    "connection_pool",
    "create_app",
    "create_course_offering",
    "delete_course_offering",
    "delete_schedule_session",
    "ensure_schedule_load_fits_slots",
    "generate",
    "get_saved_schedule",
    "group_label",
    "invalidate_instructor_schedule",
    "is_seconded_lecture",
    "json_value",
    "lifespan",
    "load_saved_schedule_sessions",
    "normalize_room_type",
    "normalize_teaching_types",
    "offering_teaching_types",
    "prepare_course_offering",
    "purge_term_schedule",
    "replace_weekly_time_slots",
    "resync_all_term_groups",
    "schedule_slot_window",
    "swap_schedule_sessions",
    "sync_course_groups",
    "sync_term_groups",
    "update_course_offering",
    "update_friday_availability",
    "update_instructor_permissions",
    "update_schedule_session",
]

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)

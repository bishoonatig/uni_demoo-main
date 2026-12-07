from __future__ import annotations

from pydantic import BaseModel


class FridayAvailabilityUpdate(BaseModel):
    friday_available: bool


class InstructorPermissionsUpdate(BaseModel):
    part_time: bool | None = None
    friday_available: bool | None = None

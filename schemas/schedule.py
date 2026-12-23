from __future__ import annotations

from pydantic import BaseModel


class ScheduleSessionUpdate(BaseModel):
    room_id: int | None = None
    time_slot_id: int
    instructor_id: int | None = None


class ScheduleSessionSwap(BaseModel):
    first_session_id: int
    second_session_id: int
    swap_time: bool = True
    swap_room: bool = True


class GenerateTimetableRequest(BaseModel):
    optimizer: str = "cp_sat"
    optimization_mode: str = "balanced"

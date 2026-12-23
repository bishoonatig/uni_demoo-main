from __future__ import annotations

from typing import TYPE_CHECKING, Mapping, Sequence

from services.optimizers.base import BaseTimetableOptimizer
from services.optimizers.registry import register_optimizer

if TYPE_CHECKING:
    from timetable_scheduler import Assignment, Room, Session, TimeSlot


@register_optimizer
class CPSATOptimizer(BaseTimetableOptimizer):
    """Optimizer utilizing Google OR-Tools CP-SAT Constraint Programming Solver."""

    id = "cp_sat"
    name = "Best Quality (CP-SAT)"
    description = (
        "Finds the highest quality timetable it can within the time limit. "
        "Always follows every required scheduling rule. Supports both strategies."
    )
    supported_modes = ("balanced", "instructor_focused")

    def generate_schedule(
        self,
        sessions: Sequence[Session],
        rooms: Sequence[Room],
        time_slots: Sequence[TimeSlot],
        locked_time_slots: Mapping[int, int] | None = None,
        locked_room_ids: Mapping[int, int] | None = None,
        optimization_mode: str = "balanced",
    ) -> list[Assignment]:
        from timetable_scheduler import generate_schedule

        return generate_schedule(
            sessions,
            rooms,
            time_slots,
            locked_time_slots=locked_time_slots,
            locked_room_ids=locked_room_ids,
            optimization_mode=optimization_mode,
        )

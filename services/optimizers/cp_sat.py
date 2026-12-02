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
    name = "Google OR-Tools CP-SAT"
    description = (
        "Google OR-Tools CP-SAT solver. Preserves all hard timetable constraints "
        "and optimizes a weighted quality objective within the configured time limit."
    )

    def generate_schedule(
        self,
        sessions: Sequence[Session],
        rooms: Sequence[Room],
        time_slots: Sequence[TimeSlot],
        locked_time_slots: Mapping[int, int] | None = None,
        locked_room_ids: Mapping[int, int] | None = None,
    ) -> list[Assignment]:
        from timetable_scheduler import generate_schedule

        return generate_schedule(
            sessions,
            rooms,
            time_slots,
            locked_time_slots=locked_time_slots,
            locked_room_ids=locked_room_ids,
        )

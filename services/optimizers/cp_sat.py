from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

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
        "Exact constraint satisfaction solver. Guarantees global optimality, "
        "strict constraint satisfaction, and optimal room capacities."
    )

    def generate_schedule(
        self,
        sessions: Sequence[Session],
        rooms: Sequence[Room],
        time_slots: Sequence[TimeSlot],
    ) -> list[Assignment]:
        from timetable_scheduler import generate_schedule

        return generate_schedule(sessions, rooms, time_slots)

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Mapping, Sequence

if TYPE_CHECKING:
    from timetable_scheduler import Assignment, Room, Session, TimeSlot


class BaseTimetableOptimizer(ABC):
    """Abstract strategy for timetable generation optimizers."""

    id: str = "base"
    name: str = "Base Optimizer"
    description: str = "Base optimizer interface."
    supported_modes: tuple[str, ...] = ("balanced",)

    @abstractmethod
    def generate_schedule(
        self,
        sessions: Sequence[Session],
        rooms: Sequence[Room],
        time_slots: Sequence[TimeSlot],
        locked_time_slots: Mapping[int, int] | None = None,
        locked_room_ids: Mapping[int, int] | None = None,
        optimization_mode: str = "balanced",
    ) -> list[Assignment]:
        """Generate room and time slot assignments for all given sessions.

        `locked_time_slots` maps generated session IDs to fixed time-slot IDs.
        `locked_room_ids` maps generated session IDs to fixed physical room IDs.
        `optimization_mode` selects the soft objective profile; hard constraints
        are identical in every mode.
        Must raise `ScheduleInfeasibleError` or `ScheduleTimeoutError` if no valid
        schedule can be produced under the given academic constraints.
        """
        raise NotImplementedError

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from schemas.schedule import GenerateTimetableRequest
from services.generator_service import generate_timetable
from services.optimizers import list_optimizers
from timetable_scheduler import list_optimization_modes

router = APIRouter()


@router.get("/optimizers")
def get_available_optimizers() -> list[dict[str, Any]]:
    """Return all available timetable optimizers."""
    return list_optimizers()


@router.get("/optimization-modes")
def get_optimization_modes() -> list[dict[str, Any]]:
    """Return all available optimization modes."""
    return list_optimization_modes()


@router.post("/generate")
def generate(request: GenerateTimetableRequest | None = None) -> dict[str, Any]:
    """Generate timetable using the requested optimizer and optimization mode."""
    optimizer_id = request.optimizer if request else "cp_sat"
    optimization_mode = request.optimization_mode if request else "balanced"
    return generate_timetable(
        optimizer_id=optimizer_id, optimization_mode=optimization_mode
    )

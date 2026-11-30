from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from schemas.schedule import GenerateTimetableRequest
from services.generator_service import generate_timetable
from services.optimizers import list_optimizers

router = APIRouter()


@router.get("/optimizers")
def get_available_optimizers() -> list[dict[str, Any]]:
    """Return all available timetable optimizers."""
    return list_optimizers()


@router.post("/generate")
def generate(request: GenerateTimetableRequest | None = None) -> dict[str, Any]:
    """Generate timetable using the requested optimizer (default: 'cp_sat')."""
    optimizer_id = request.optimizer if request else "cp_sat"
    return generate_timetable(optimizer_id=optimizer_id)

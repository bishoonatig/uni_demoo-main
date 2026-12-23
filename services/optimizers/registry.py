from __future__ import annotations

from typing import Any, Type

from services.optimizers.base import BaseTimetableOptimizer

_OPTIMIZER_REGISTRY: dict[str, BaseTimetableOptimizer] = {}


def register_optimizer(optimizer_cls: Type[BaseTimetableOptimizer]) -> Type[BaseTimetableOptimizer]:
    """Register an optimizer class in the global optimizer registry."""
    instance = optimizer_cls()
    _OPTIMIZER_REGISTRY[instance.id] = instance
    return optimizer_cls


def get_optimizer(optimizer_id: str | None = None) -> BaseTimetableOptimizer:
    """Retrieve an optimizer instance by its ID. Defaults to 'cp_sat'."""
    optimizer_id = (optimizer_id or "cp_sat").strip().lower()
    if optimizer_id not in _OPTIMIZER_REGISTRY:
        available = ", ".join(repr(k) for k in _OPTIMIZER_REGISTRY)
        raise ValueError(f"Unknown optimizer '{optimizer_id}'. Available: {available}")
    return _OPTIMIZER_REGISTRY[optimizer_id]


def list_optimizers() -> list[dict[str, Any]]:
    """Return metadata for all registered optimizers for the frontend UI."""
    return [
        {
            "id": opt.id,
            "name": opt.name,
            "description": opt.description,
            "is_default": opt.id == "cp_sat",
            "supported_modes": list(opt.supported_modes),
        }
        for opt in _OPTIMIZER_REGISTRY.values()
    ]

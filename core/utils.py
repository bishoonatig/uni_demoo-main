from __future__ import annotations

from datetime import date, time
from typing import Any


def json_value(value: Any) -> Any:
    """Serialize dates and times to ISO 8601 strings for JSON responses."""
    if isinstance(value, (date, time)):
        return value.isoformat()
    return value

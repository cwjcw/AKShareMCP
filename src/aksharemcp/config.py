from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RateLimitConfig:
    max_rows: int | None
    min_interval_seconds: float
    source: str


def _parse_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except Exception:
        return None


def _parse_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except Exception:
        return None


def resolve_rate_limits(
    *,
    max_rows_env: str | None,
    min_interval_env: str | None,
    default_max_rows: int | None,
    default_min_interval_seconds: float,
) -> RateLimitConfig:
    max_rows = _parse_int(max_rows_env)
    min_interval = _parse_float(min_interval_env)

    if max_rows is not None or min_interval is not None:
        return RateLimitConfig(
            max_rows=max_rows if max_rows is not None else default_max_rows,
            min_interval_seconds=min_interval if min_interval is not None else default_min_interval_seconds,
            source="env",
        )

    return RateLimitConfig(
        max_rows=default_max_rows,
        min_interval_seconds=default_min_interval_seconds,
        source="default",
    )

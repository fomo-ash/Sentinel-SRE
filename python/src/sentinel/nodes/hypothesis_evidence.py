"""Small, inspectable gates for exploratory live hypotheses."""

from datetime import datetime


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def overlaps_metric_window(signal: dict, metric: dict) -> bool:
    """A signal must fall inside the cited metric's source window."""
    measurement = metric.get("measurement")
    if not isinstance(measurement, dict):
        return False
    start = _instant(measurement.get("window_start"))
    end = _instant(measurement.get("window_end"))
    observed = _instant(signal.get("observed_at"))
    return bool(start and end and observed and start <= observed <= end)


def same_metric_window(first: dict, second: dict) -> bool:
    """Require explicit matching windows before combining two metrics."""
    left = first.get("measurement")
    right = second.get("measurement")
    return bool(
        isinstance(left, dict)
        and isinstance(right, dict)
        and left.get("window_start")
        and left.get("window_end")
        and left.get("window_start") == right.get("window_start")
        and left.get("window_end") == right.get("window_end")
    )

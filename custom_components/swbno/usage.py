"""Parse hourly usage returned by the SWBNO customer portal."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

PORTAL_TZ = ZoneInfo("America/Chicago")
HOUR = timedelta(hours=1)
LABEL_FORMAT = "%Y-%m-%d %H:%M:%S"

NORMAL_USE = "Normal Use"
POSSIBLE_LEAK = "Possible Leak"
DATA_UNAVAILABLE = "Data Unavailable"


class UsageParseError(ValueError):
    """The hourly graph response had an unexpected shape."""


@dataclass(frozen=True, slots=True)
class HourlyUsage:
    """Gallons used during one hour that starts at ``start`` (UTC)."""

    start: datetime
    normal: float
    leak: float
    unavailable: float

    @property
    def gallons(self) -> float:
        """Metered consumption; the "Data Unavailable" series is not counted."""
        return self.normal + self.leak


@dataclass(frozen=True, slots=True)
class UsageData:
    """Published hourly usage, oldest first."""

    hours: list[HourlyUsage]
    last_updated: datetime | None


def parse_last_updated(value: Any) -> datetime | None:
    """Return the portal's LastUpdated value as an aware UTC datetime."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=PORTAL_TZ)
    return parsed.astimezone(UTC)


def _label_start(label: Any) -> datetime:
    if isinstance(label, Sequence) and not isinstance(label, str):
        text = " ".join(str(part) for part in label)
    elif isinstance(label, str):
        text = label
    else:
        raise UsageParseError(f"Unexpected hourly label type: {type(label).__name__}")
    try:
        local = datetime.strptime(text.strip(), LABEL_FORMAT)
    except ValueError as err:
        raise UsageParseError(f"Unexpected hourly label format: {text!r}") from err
    # Labels are local interval starts. A nonexistent spring-forward hour maps
    # onto the following hour, and the two are merged by the caller.
    return local.replace(tzinfo=PORTAL_TZ).astimezone(UTC)


def _gallons(value: Any) -> float:
    if value is None or value == "":
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        raise UsageParseError(f"Unexpected usage value: {value!r}") from err
    if number != number or number in (float("inf"), float("-inf")):
        raise UsageParseError(f"Unexpected usage value: {value!r}")
    return max(number, 0.0)


def _series(datasets: Any, label_count: int) -> dict[str, list[Any]]:
    if not isinstance(datasets, list):
        raise UsageParseError("Hourly datasets are missing")
    series: dict[str, list[Any]] = {}
    for dataset in datasets:
        if not isinstance(dataset, Mapping):
            continue
        name = dataset.get("label")
        data = dataset.get("data")
        if not isinstance(name, str) or not isinstance(data, list):
            continue
        if len(data) != label_count:
            raise UsageParseError(
                f"Dataset {name!r} has {len(data)} values for {label_count} labels"
            )
        series[name] = data
    if NORMAL_USE not in series:
        raise UsageParseError(f"The {NORMAL_USE!r} dataset is missing")
    return series


def parse_hourly_graph(graph: Mapping[str, Any], now: datetime) -> UsageData:
    """Extract published hours from a VXengage_GetHourlyGraph response.

    Hours that end after ``now`` or after the portal's LastUpdated time are
    zero padding and are dropped.
    """
    labels = graph.get("ComplexLabels")
    if not isinstance(labels, list):
        raise UsageParseError("Hourly labels are missing")
    series = _series(graph.get("ComplexSlidingGraphDataSets"), len(labels))
    empty = [None] * len(labels)
    normal = series[NORMAL_USE]
    leak = series.get(POSSIBLE_LEAK, empty)
    unavailable = series.get(DATA_UNAVAILABLE, empty)

    last_updated = parse_last_updated(graph.get("LastUpdated"))
    cutoff = now.astimezone(UTC)
    if last_updated is not None:
        cutoff = min(cutoff, last_updated)

    merged: dict[datetime, list[float]] = {}
    for index, label in enumerate(labels):
        start = _label_start(label)
        if start + HOUR > cutoff:
            continue
        totals = merged.setdefault(start, [0.0, 0.0, 0.0])
        totals[0] += _gallons(normal[index])
        totals[1] += _gallons(leak[index])
        totals[2] += _gallons(unavailable[index])

    hours = [
        HourlyUsage(start, *merged[start]) for start in sorted(merged)
    ]
    return UsageData(hours, last_updated)


def trim_leading_zero_hours(hours: Sequence[HourlyUsage]) -> list[HourlyUsage]:
    """Drop hours before the first nonzero reading (before meter installation)."""
    for index, hour in enumerate(hours):
        if hour.gallons > 0:
            return list(hours[index:])
    return []


def cumulative_sums(
    hours: Sequence[HourlyUsage], baseline: float
) -> list[tuple[datetime, float, float]]:
    """Return (start, gallons, running total) rows for long-term statistics."""
    total = baseline
    rows: list[tuple[datetime, float, float]] = []
    for hour in hours:
        total += hour.gallons
        rows.append((hour.start, round(hour.gallons, 3), round(total, 3)))
    return rows


def latest_complete_day(hours: Sequence[HourlyUsage]) -> tuple[date, float] | None:
    """Return the most recent local day whose final hour has been published."""
    if not hours:
        return None
    published_through = (hours[-1].start + HOUR).astimezone(PORTAL_TZ)
    day = published_through.date() - timedelta(days=1)
    day_hours = [
        hour for hour in hours if hour.start.astimezone(PORTAL_TZ).date() == day
    ]
    if not day_hours:
        return None
    return day, round(sum(hour.gallons for hour in day_hours), 3)

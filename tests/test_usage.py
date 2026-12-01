"""Tests for parsing SWBNO hourly usage."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from custom_components.swbno.usage import (
    HourlyUsage,
    UsageParseError,
    cumulative_sums,
    latest_complete_day,
    parse_hourly_graph,
    trim_leading_zero_hours,
)


def graph(labels, normal, leak=None, unavailable=None, last_updated=None):
    datasets = [{"label": "Normal Use", "data": normal}]
    if leak is not None:
        datasets.append({"label": "Possible Leak", "data": leak})
    if unavailable is not None:
        datasets.append({"label": "Data Unavailable", "data": unavailable})
    return {
        "ComplexLabels": [label.split(" ") for label in labels],
        "ComplexSlidingGraphDataSets": datasets,
        "LastUpdated": last_updated,
    }


def hour(start: datetime, gallons: float) -> HourlyUsage:
    return HourlyUsage(start, gallons, 0.0, 0.0)


def test_parse_converts_local_labels_and_drops_unpublished_padding() -> None:
    data = parse_hourly_graph(
        graph(
            [
                "2026-11-30 22:00:00",
                "2026-11-30 23:00:00",
                "2026-12-01 00:00:00",
            ],
            ["5", "7", "0"],
            leak=["0", "3", "0"],
            unavailable=["40", "0", "40"],
            last_updated="2026-12-01T00:00:00-06:00",
        ),
        now=datetime(2026, 12, 1, 20, tzinfo=UTC),
    )

    assert data.last_updated == datetime(2026, 12, 1, 6, tzinfo=UTC)
    assert [(h.start, h.gallons, h.unavailable) for h in data.hours] == [
        (datetime(2026, 12, 1, 4, tzinfo=UTC), 5.0, 40.0),
        (datetime(2026, 12, 1, 5, tzinfo=UTC), 10.0, 0.0),
    ]


def test_parse_uses_now_when_last_updated_is_missing() -> None:
    data = parse_hourly_graph(
        graph(["2026-12-01 10:00:00", "2026-12-01 11:00:00"], ["1", "2"]),
        now=datetime(2026, 12, 1, 17, 30, tzinfo=UTC),
    )

    assert [h.start for h in data.hours] == [datetime(2026, 12, 1, 16, tzinfo=UTC)]


def test_parse_merges_spring_forward_hours() -> None:
    data = parse_hourly_graph(
        graph(
            ["2026-03-08 01:00:00", "2026-03-08 02:00:00", "2026-03-08 03:00:00"],
            ["1", "2", "4"],
        ),
        now=datetime(2026, 3, 9, tzinfo=UTC),
    )

    assert [(h.start, h.gallons) for h in data.hours] == [
        (datetime(2026, 3, 8, 7, tzinfo=UTC), 1.0),
        (datetime(2026, 3, 8, 8, tzinfo=UTC), 6.0),
    ]


@pytest.mark.parametrize(
    "bad_graph",
    [
        {"ComplexLabels": [["2026-12-01", "00:00:00"]], "ComplexSlidingGraphDataSets": []},
        graph(["2026-12-01 00:00:00"], ["1", "2"]),
        graph(["12/01/2026 00:00"], ["1"]),
        graph(["2026-12-01 00:00:00"], ["n/a"]),
    ],
    ids=["missing-normal-use", "length-mismatch", "label-format", "value"],
)
def test_parse_rejects_unexpected_shapes(bad_graph) -> None:
    with pytest.raises(UsageParseError):
        parse_hourly_graph(bad_graph, now=datetime(2026, 12, 2, tzinfo=UTC))


def test_trim_and_cumulative_sums() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    hours = [
        hour(start, 0),
        hour(start.replace(hour=1), 0),
        hour(start.replace(hour=2), 1.5),
        hour(start.replace(hour=3), 0),
        hour(start.replace(hour=4), 2),
    ]

    trimmed = trim_leading_zero_hours(hours)

    assert cumulative_sums(trimmed, baseline=100) == [
        (start.replace(hour=2), 1.5, 101.5),
        (start.replace(hour=3), 0.0, 101.5),
        (start.replace(hour=4), 2.0, 103.5),
    ]
    assert trim_leading_zero_hours(hours[:2]) == []


def test_latest_complete_day_requires_the_final_local_hour() -> None:
    # Local 2026-11-30 22:00 and 23:00 CST, then 2026-12-01 00:00 CST.
    hours = [
        hour(datetime(2026, 12, 1, 4, tzinfo=UTC), 3),
        hour(datetime(2026, 12, 1, 5, tzinfo=UTC), 4),
        hour(datetime(2026, 12, 1, 6, tzinfo=UTC), 9),
    ]

    assert latest_complete_day(hours[:2]) == (date(2026, 11, 30), 7)
    assert latest_complete_day(hours) == (date(2026, 11, 30), 7)
    assert latest_complete_day([]) is None

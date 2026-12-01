"""Tests for statistics import and setup."""

from __future__ import annotations

from datetime import UTC, date, datetime

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.swbno.api import InvalidAuth
from custom_components.swbno.const import consumption_statistic_id

from .conftest import ACCOUNT, make_graph


def utc(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=UTC)


async def stored_rows(hass: HomeAssistant) -> list[tuple[datetime, float, float]]:
    statistic_id = consumption_statistic_id(ACCOUNT)
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        utc(29, 0),
        utc(30, 23),
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return [
        (datetime.fromtimestamp(row["start"], UTC), row["state"], row["sum"])
        for row in result.get(statistic_id, [])
    ]


async def test_imports_history_then_reimports_revisions(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    mock_client,
) -> None:
    freezer.move_to("2026-12-01 18:00:00+00:00")
    hass.config.units = US_CUSTOMARY_SYSTEM
    mock_client.async_get_hourly_graph.return_value = make_graph(
        [
            ("2026-11-29 21:00:00", 0, 0),
            ("2026-11-29 22:00:00", 0, 0),
            ("2026-11-29 23:00:00", 5, 1),
            ("2026-11-30 00:00:00", 10, 0),
            ("2026-11-30 01:00:00", 3, 0),
            ("2026-11-30 02:00:00", 99, 0),
        ],
        "2026-11-30T02:00:00-06:00",
    )
    config_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    mock_client.async_get_hourly_graph.assert_awaited_once_with(ACCOUNT, None, None)
    assert await stored_rows(hass) == [
        (utc(30, 5), 6.0, 6.0),
        (utc(30, 6), 10.0, 16.0),
        (utc(30, 7), 3.0, 19.0),
    ]
    latest = hass.states.get("sensor.swbno_water_latest_day_usage")
    assert latest.state == "6.0"
    assert latest.attributes["date"] == "2026-11-29"
    assert latest.attributes["unit_of_measurement"] == "gal"
    assert "state_class" not in latest.attributes
    assert (
        hass.states.get("sensor.swbno_water_data_through").state
        == "2026-11-30T08:00:00+00:00"
    )

    mock_client.async_get_hourly_graph.return_value = make_graph(
        [
            ("2026-11-30 00:00:00", 12, 0),
            ("2026-11-30 01:00:00", 3, 0),
            ("2026-11-30 02:00:00", 4, 0),
            ("2026-11-30 03:00:00", 0, 0),
        ],
        "2026-11-30T03:00:00-06:00",
    )
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    mock_client.async_get_hourly_graph.assert_awaited_with(
        ACCOUNT, date(2026, 11, 23), date(2026, 12, 2)
    )
    assert await stored_rows(hass) == [
        (utc(30, 5), 6.0, 6.0),
        (utc(30, 6), 12.0, 18.0),
        (utc(30, 7), 3.0, 21.0),
        (utc(30, 8), 4.0, 25.0),
    ]


async def test_rejected_credentials_start_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client
) -> None:
    mock_client.async_get_hourly_graph.side_effect = InvalidAuth("rejected")
    config_entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]

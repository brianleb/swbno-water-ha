"""Import SWBNO hourly water usage into Home Assistant long-term statistics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .api import ActionRequired, InvalidAuth, SwbnoClient, SwbnoError
from .const import (
    CONF_ACCOUNT_NUMBER,
    DOMAIN,
    REFRESH_DAYS,
    STATISTIC_NAME,
    UPDATE_INTERVAL,
    consumption_statistic_id,
)
from .usage import (
    HOUR,
    PORTAL_TZ,
    HourlyUsage,
    UsageParseError,
    cumulative_sums,
    latest_complete_day,
    parse_hourly_graph,
    trim_leading_zero_hours,
)

_LOGGER = logging.getLogger(__name__)

_SUPPORTS_UNIT_CLASS = "unit_class" in StatisticMetaData.__annotations__

# Windows (days) searched for the last statistic before a re-imported range.
BASELINE_SEARCH_DAYS = (2, 45, 800)

type SwbnoConfigEntry = ConfigEntry[SwbnoCoordinator]


@dataclass(frozen=True, slots=True)
class SwbnoData:
    """Summary of the most recently published usage."""

    data_through: datetime | None
    last_updated: datetime | None
    latest_day: date | None
    latest_day_gallons: float | None


class SwbnoCoordinator(DataUpdateCoordinator[SwbnoData]):
    """Fetch hourly usage and keep the external statistic up to date."""

    config_entry: SwbnoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SwbnoConfigEntry,
        client: SwbnoClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.account_number: str = config_entry.data[CONF_ACCOUNT_NUMBER]
        self.statistic_id = consumption_statistic_id(self.account_number)
        self._last_import: tuple[tuple[datetime, float, float], ...] | None = None

    async def _async_update_data(self) -> SwbnoData:
        last_start = await self._async_last_statistic_start()
        now = dt_util.utcnow()
        if last_start is None:
            start = end = None
        else:
            start = (last_start - timedelta(days=REFRESH_DAYS)).astimezone(PORTAL_TZ).date()
            end = now.astimezone(PORTAL_TZ).date() + timedelta(days=1)

        try:
            graph = await self.client.async_get_hourly_graph(
                self.account_number, start, end
            )
        except (InvalidAuth, ActionRequired) as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SwbnoError as err:
            raise UpdateFailed(f"Error fetching SWBNO usage: {err}") from err
        try:
            usage = parse_hourly_graph(graph, now)
        except UsageParseError as err:
            raise UpdateFailed(f"Unexpected SWBNO usage data: {err}") from err

        if last_start is None:
            hours = trim_leading_zero_hours(usage.hours)
            baseline = 0.0
        else:
            hours = usage.hours
            baseline = await self._async_sum_before(hours[0].start) if hours else 0.0
        if hours:
            self._import_statistics(hours, baseline)

        latest = latest_complete_day(usage.hours)
        return SwbnoData(
            data_through=usage.hours[-1].start + HOUR if usage.hours else None,
            last_updated=usage.last_updated,
            latest_day=latest[0] if latest else None,
            latest_day_gallons=latest[1] if latest else None,
        )

    async def _async_last_statistic_start(self) -> datetime | None:
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, self.statistic_id, True, {"sum"}
        )
        rows = result.get(self.statistic_id)
        if not rows:
            return None
        return dt_util.utc_from_timestamp(rows[0]["start"])

    async def _async_sum_before(self, first_start: datetime) -> float:
        """Return the running total of the last statistic before ``first_start``."""
        for days in BASELINE_SEARCH_DAYS:
            result = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                first_start - timedelta(days=days),
                first_start,
                {self.statistic_id},
                "hour",
                None,
                {"sum"},
            )
            rows = result.get(self.statistic_id)
            if rows:
                value = rows[-1].get("sum")
                return float(value) if value is not None else 0.0
        return 0.0

    def _import_statistics(self, hours: list[HourlyUsage], baseline: float) -> None:
        rows = tuple(cumulative_sums(hours, baseline))
        if rows == self._last_import:
            return
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=STATISTIC_NAME,
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_of_measurement=UnitOfVolume.GALLONS,
        )
        # Newer recorders require unit_class; releases before it was added reject it.
        if _SUPPORTS_UNIT_CLASS:
            metadata["unit_class"] = VolumeConverter.UNIT_CLASS
        statistics = [
            StatisticData(start=start, state=gallons, sum=total)
            for start, gallons, total in rows
        ]
        _LOGGER.debug(
            "Importing %s hourly SWBNO statistics from %s",
            len(statistics),
            rows[0][0],
        )
        async_add_external_statistics(self.hass, metadata, statistics)
        self._last_import = rows

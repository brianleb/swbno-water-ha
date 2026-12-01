"""Sensors summarizing SWBNO water usage."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BASE_URL, USAGE_PATH
from .const import DEVICE_NAME, DOMAIN, MANUFACTURER, account_key
from .coordinator import SwbnoConfigEntry, SwbnoCoordinator, SwbnoData


@dataclass(frozen=True, kw_only=True)
class SwbnoSensorEntityDescription(SensorEntityDescription):
    """Describes an SWBNO sensor."""

    value_fn: Callable[[SwbnoData], float | datetime | None]
    attributes_fn: Callable[[SwbnoData], dict[str, Any] | None] = lambda _: None


# No state_class: long-term usage history comes from the imported external
# statistic, so these sensors must not create competing statistics.
SENSORS: tuple[SwbnoSensorEntityDescription, ...] = (
    SwbnoSensorEntityDescription(
        key="latest_day_usage",
        translation_key="latest_day_usage",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        suggested_display_precision=0,
        value_fn=lambda data: data.latest_day_gallons,
        attributes_fn=lambda data: (
            {"date": data.latest_day.isoformat()} if data.latest_day else None
        ),
    ),
    SwbnoSensorEntityDescription(
        key="data_through",
        translation_key="data_through",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: data.data_through,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SwbnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SWBNO sensors."""
    coordinator = entry.runtime_data
    async_add_entities(SwbnoSensor(coordinator, description) for description in SENSORS)


class SwbnoSensor(CoordinatorEntity[SwbnoCoordinator], SensorEntity):
    """A sensor backed by the SWBNO coordinator."""

    _attr_has_entity_name = True
    entity_description: SwbnoSensorEntityDescription

    def __init__(
        self,
        coordinator: SwbnoCoordinator,
        description: SwbnoSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        key = account_key(coordinator.account_number)
        self._attr_unique_id = f"{key}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)},
            name=DEVICE_NAME,
            manufacturer=MANUFACTURER,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=BASE_URL + USAGE_PATH,
        )

    @property
    def native_value(self) -> float | datetime | None:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        return self.entity_description.attributes_fn(self.coordinator.data)

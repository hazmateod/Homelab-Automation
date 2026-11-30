"""Home Assistant entities driven by one BlackWatch health poll."""

from datetime import timedelta
import logging

import voluptuous as vol

from homeassistant.components.sensor import PLATFORM_SCHEMA, SensorDeviceClass, SensorEntity
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed

from .client import POLL_SECONDS, SnapshotError, endpoint, fetch, token

def validate_origin(value):
    endpoint(value)
    return value


PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend({
    vol.Required("origin"): vol.All(str, vol.Coerce(validate_origin)),
    vol.Required("token"): vol.All(str, vol.Coerce(token)),
})

SENSORS = {
    "overall_health": "overall_health",
    "dns_healthy": "dns_healthy",
    "dns_probes": "dns_probes_successful",
    "disk_highest": "disk_highest_percent",
    "pbs_health": "pbs_health",
    "active_alerts": "active_critical",
    "last_update": "last_successful_collection",
}


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    session = async_get_clientsession(hass)
    url = endpoint(config["origin"])

    async def update():
        try:
            return await fetch(session, url, config["token"])
        except SnapshotError as error:
            raise UpdateFailed(str(error)) from None

    coordinator = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), config_entry=None, name="BlackWatch HIMP health",
        update_method=update, update_interval=timedelta(seconds=POLL_SECONDS),
    )
    await coordinator.async_refresh()
    async_add_entities(BlackWatchSensor(coordinator, key, field) for key, field in SENSORS.items())


class BlackWatchSensor(CoordinatorEntity, SensorEntity):
    def __init__(self, coordinator, key, field):
        super().__init__(coordinator)
        self._key = key
        self._field = field
        self._attr_unique_id = f"blackwatch_{key}"
        self.entity_id = f"sensor.blackwatch_{key}"
        self._attr_name = f"BlackWatch {key.replace('_', ' ')}"
        if key == "last_update":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if key == "disk_highest":
            self._attr_native_unit_of_measurement = "%"

    @property
    def native_value(self):
        if not self.available or self.coordinator.data is None:
            return None
        value = self.coordinator.data[self._field]
        if self._key == "active_alerts" and value is not None:
            return value + self.coordinator.data["active_warning"]
        return value

    @property
    def extra_state_attributes(self):
        if not self.available or self.coordinator.data is None:
            return None
        data = self.coordinator.data
        if self._key == "active_alerts":
            return {"critical": data["active_critical"], "warning": data["active_warning"]}
        denominators = {"dns_healthy": "dns_expected", "dns_probes": "dns_probes_expected"}
        if self._key in denominators:
            return {"expected": data[denominators[self._key]]}
        if self._key == "overall_health":
            freshness = {"freshness": data["freshness"]}
            if data["schema_version"] == 2:
                freshness["components"] = data["components"]
            else:
                freshness["ttl_seconds"] = data["ttl_seconds"]
            return freshness
        return None

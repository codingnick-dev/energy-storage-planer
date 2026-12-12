"""SG Ready signal (computed only; nothing is switched by this integration)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EnergyStoragePlannerConfigEntry, EnergyStoragePlannerCoordinator
from .core.day_plan import hour_of


async def async_setup_entry(
    hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([
        SgReadySensor(entry.runtime_data, entry.entry_id),
        DayPlanSgReadySensor(entry.runtime_data, entry.entry_id),
    ])


class SgReadySensor(CoordinatorEntity[EnergyStoragePlannerCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "sg_ready"

    def __init__(self, coordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_sg_ready"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)}, name="Energy Storage Planner",
            manufacturer="Custom", model="Showcase planner",
        )

    @property
    def is_on(self) -> bool | None:
        plan = self.coordinator.data
        return None if plan is None else plan.extra["sg_ready"]["on"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        plan = self.coordinator.data
        if plan is None:
            return None
        state = plan.extra["sg_ready"]
        return {"reason": state["reason"], "on_since": state["since"]}


class DayPlanSgReadySensor(SgReadySensor):
    """What the plan from the start of the day said about SG Ready."""

    _attr_translation_key = "day_plan_sg_ready"

    def __init__(self, coordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}_day_plan_sg_ready"

    @property
    def is_on(self) -> bool | None:
        plan = self.coordinator.data
        if plan is None:
            return None
        hour = hour_of(plan.extra["day_plan"], dt_util.now())
        return None if hour is None else hour["sg_ready"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        plan = self.coordinator.data
        return None if plan is None else {"made": plan.extra["day_plan"]["made"]}

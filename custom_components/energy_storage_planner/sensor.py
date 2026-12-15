"""Sensors of the storage planner."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EnergyStoragePlannerConfigEntry, EnergyStoragePlannerCoordinator
from .core.planner import CHARGE, MODE_NAMES, NORMAL, SOLAR_ONLY, Plan, PlanSlot
from .core.sg_ready import reason_for
from .core.day_plan import hour_of

_MODE_STATE = {NORMAL: "normal", SOLAR_ONLY: "solar_only", CHARGE: "grid_charge"}


def _current_mode(plan: Plan) -> str:
    return _MODE_STATE[plan.mode_at(dt_util.now())]


def _day_plan_mode(plan: Plan) -> str | None:
    """Mode that this hour had in the plan made at the start of the day."""
    hour = hour_of(plan.extra["day_plan"], dt_util.now())
    return None if hour is None else _MODE_STATE[hour["mode"]]


def _current_slot(plan: Plan) -> tuple[PlanSlot | None, float]:
    """The plan entry for the running half hour, and how many hours it covers."""
    now = dt_util.now()
    cur = next((x for x in plan.slots if x.start <= now < x.start + plan.slot_length), None)
    # Less than a full slot if the plan was calculated in the middle of it.
    return cur, 1.0 if cur is None else cur.hours


def _charge_power_w(plan: Plan) -> int:
    """Power needed to get this hour's planned grid energy in, 0 if not grid charging."""
    cur, hours = _current_slot(plan)
    if cur is None or cur.mode != CHARGE:
        return 0
    return round(min(cur.grid_charge_kwh / hours, plan.extra["max_charge_kw"]) * 1000)


def _expected_load_w(plan: Plan) -> int | None:
    """House consumption the planner assumes for this hour, as average power."""
    cur, hours = _current_slot(plan)
    return None if cur is None else round(cur.load_kwh / hours * 1000)


def _expected_pv_w(plan: Plan) -> int | None:
    """Solar generation the planner assumes for this hour, as average power."""
    cur, hours = _current_slot(plan)
    return None if cur is None else round(cur.pv_kwh / hours * 1000)


def _day(plan: Plan, offset: int) -> str:
    tz = dt_util.get_default_time_zone()
    return plan.day_string((dt_util.now() + timedelta(days=offset)).date(), tz)


@dataclass(frozen=True, kw_only=True)
class PlanSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Plan], Any]


SENSORS: tuple[PlanSensorDescription, ...] = (
    PlanSensorDescription(
        key="mode", translation_key="mode",
        device_class=SensorDeviceClass.ENUM, options=["normal", "solar_only", "grid_charge"],
        value_fn=_current_mode,
    ),
    PlanSensorDescription(
        key="day_plan_mode", translation_key="day_plan_mode",
        device_class=SensorDeviceClass.ENUM, options=["normal", "solar_only", "grid_charge"],
        value_fn=_day_plan_mode,
    ),
    PlanSensorDescription(
        key="charge_power", translation_key="charge_power",
        native_unit_of_measurement=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT, value_fn=_charge_power_w,
    ),
    PlanSensorDescription(
        key="expected_load", translation_key="expected_load",
        native_unit_of_measurement=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT, value_fn=_expected_load_w,
    ),
    PlanSensorDescription(
        key="expected_pv", translation_key="expected_pv",
        native_unit_of_measurement=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT, value_fn=_expected_pv_w,
    ),
    # The setting itself, so automations can use the same value as the planner.
    PlanSensorDescription(
        key="reserve", translation_key="reserve",
        native_unit_of_measurement=PERCENTAGE, value_fn=lambda p: p.extra["reserve_pct"],
    ),
    PlanSensorDescription(
        key="max_soc", translation_key="max_soc",
        native_unit_of_measurement=PERCENTAGE, value_fn=lambda p: p.extra["max_soc_pct"],
    ),
    PlanSensorDescription(
        key="plan_today", translation_key="plan_today", value_fn=lambda p: _day(p, 0)
    ),
    PlanSensorDescription(
        key="plan_tomorrow", translation_key="plan_tomorrow", value_fn=lambda p: _day(p, 1)
    ),
    PlanSensorDescription(
        key="saving", translation_key="saving",
        native_unit_of_measurement="EUR", device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2, value_fn=lambda p: round(p.saving_eur, 3),
    ),
    PlanSensorDescription(
        key="grid_charge", translation_key="grid_charge",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1, value_fn=lambda p: round(p.total_grid_charge_kwh, 2),
    ),
    # Planner compared with having no battery, over the measured days.
    PlanSensorDescription(
        key="comparison", translation_key="comparison",
        native_unit_of_measurement="EUR", suggested_display_precision=2,
        value_fn=lambda p: (p.extra["savings"] or {}).get("total", {}).get("saving_planner"),
    ),
    PlanSensorDescription(
        key="explanation", translation_key="explanation",
        value_fn=lambda p: p.explanation[:255],
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coord = entry.runtime_data
    async_add_entities(PlanSensor(coord, d, entry.entry_id) for d in SENSORS)


class PlanSensor(CoordinatorEntity[EnergyStoragePlannerCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: PlanSensorDescription
    # Do not write large attributes to the database.
    _unrecorded_attributes = frozenset({"hours", "explanation_full", "inputs", "days", "total"})

    def __init__(self, coordinator, description: PlanSensorDescription, entry_id: str) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)}, name="Energy Storage Planner",
            manufacturer="Custom", model="Showcase planner",
        )

    @property
    def native_value(self) -> Any:
        plan = self.coordinator.data
        return None if plan is None else self.entity_description.value_fn(plan)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        plan = self.coordinator.data
        if plan is None:
            return None
        key = self.entity_description.key
        if key == "explanation":
            return {"explanation_full": plan.explanation, "reason": plan.reason or "plan_active",
                    "inputs": {k: v for k, v in plan.extra.items() if k not in ("day_plan", "savings")}}
        if key == "day_plan_mode":
            return {"made": plan.extra["day_plan"]["made"], "hours": plan.extra["day_plan"]["hours"]}
        if key == "comparison":
            return plan.extra["savings"]
        if key == "mode":
            tz = dt_util.get_default_time_zone()
            cur, _ = _current_slot(plan)
            cap = self.coordinator.params.capacity_kwh
            nxt = None
            if cur is not None:
                nxt = next((x for x in plan.slots if x.start > cur.start and x.mode != cur.mode), None)
            return {
                "mode_code": cur.mode if cur else NORMAL,
                # For later control logic (NOT executed here):
                "grid_charge_kwh_this_slot": round(cur.grid_charge_kwh, 2) if cur else 0.0,
                "target_soc_end_of_slot_pct": round(cur.soc_end_kwh / cap * 100, 1) if cur else None,
                "next_mode": _MODE_STATE[nxt.mode] if nxt else None,
                "next_change": nxt.start.astimezone(tz).isoformat() if nxt else None,
                "plan_active": plan.active,
                "legend": MODE_NAMES,
                "hours": [
                    {
                        "start": s.start.astimezone(tz).isoformat(),
                        "mode": s.mode,
                        "grid_charge_kwh": round(s.grid_charge_kwh, 2),
                        "soc_end_kwh": round(s.soc_end_kwh, 2),
                        "soc_end_pct": round(s.soc_end_kwh / cap * 100, 1),
                        "price_ct": round(s.price * 100, 2),
                        "pv_kwh": round(s.pv_kwh, 2),
                        "load_kwh": round(s.load_kwh, 2),
                        "sg_ready": reason_for(s, plan.extra["sg_surplus_kw"]) is not None,
                    }
                    for s in plan.slots
                ],
            }
        return None

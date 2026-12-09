"""Sensoren des Speicher-Planers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import SpeicherPlanerConfigEntry, SpeicherPlanerCoordinator
from .core.planner import CHARGE, IDLE, MODE_NAMES, NORMAL, Plan

_MODE_STATE = {NORMAL: "normal", IDLE: "halten", CHARGE: "laden"}


def _current_mode(plan: Plan) -> str:
    return _MODE_STATE[plan.mode_at(dt_util.now())]


def _day(plan: Plan, offset: int) -> str:
    tz = dt_util.get_default_time_zone()
    return plan.day_string((dt_util.now() + timedelta(days=offset)).date(), tz)


@dataclass(frozen=True, kw_only=True)
class PlanSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Plan], Any]


SENSORS: tuple[PlanSensorDescription, ...] = (
    PlanSensorDescription(
        key="modus", translation_key="modus",
        device_class=SensorDeviceClass.ENUM, options=["normal", "halten", "laden"],
        value_fn=_current_mode,
    ),
    PlanSensorDescription(
        key="plan_heute", translation_key="plan_heute", value_fn=lambda p: _day(p, 0)
    ),
    PlanSensorDescription(
        key="plan_morgen", translation_key="plan_morgen", value_fn=lambda p: _day(p, 1)
    ),
    PlanSensorDescription(
        key="ersparnis", translation_key="ersparnis",
        native_unit_of_measurement="EUR", device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2, value_fn=lambda p: round(p.saving_eur, 3),
    ),
    PlanSensorDescription(
        key="ladebedarf", translation_key="ladebedarf",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1, value_fn=lambda p: round(p.total_grid_charge_kwh, 2),
    ),
    PlanSensorDescription(
        key="erklaerung", translation_key="erklaerung",
        value_fn=lambda p: p.explanation[:255],
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: SpeicherPlanerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coord = entry.runtime_data
    async_add_entities(PlanSensor(coord, d, entry.entry_id) for d in SENSORS)


class PlanSensor(CoordinatorEntity[SpeicherPlanerCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: PlanSensorDescription
    # Grosse Attribute nicht in die Datenbank schreiben.
    _unrecorded_attributes = frozenset({"stunden", "erklaerung_voll", "eingaben"})

    def __init__(self, coordinator, description: PlanSensorDescription, entry_id: str) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)}, name="Speicher-Planer",
            manufacturer="Eigenbau", model="Showcase-Planer",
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
        if key == "erklaerung":
            return {"erklaerung_voll": plan.explanation, "grund": plan.reason or "plan_aktiv",
                    "eingaben": plan.extra}
        if key == "modus":
            tz = dt_util.get_default_time_zone()
            now = dt_util.now()
            cur = next((x for x in plan.slots if x.start <= now < x.start + timedelta(hours=1)), None)
            cap = self.coordinator.params.capacity_kwh
            nxt = None
            if cur is not None:
                nxt = next((x for x in plan.slots if x.start > cur.start and x.mode != cur.mode), None)
            return {
                "modus_code": cur.mode if cur else NORMAL,
                # Fuer eine spaetere Steuerlogik (wird hier NICHT ausgefuehrt):
                "netzladen_kwh_diese_stunde": round(cur.grid_charge_kwh, 2) if cur else 0.0,
                "ziel_soc_ende_stunde_prozent": round(cur.soc_end_kwh / cap * 100, 1) if cur else None,
                "naechster_modus": _MODE_STATE[nxt.mode] if nxt else None,
                "naechster_wechsel": nxt.start.astimezone(tz).isoformat() if nxt else None,
                "plan_aktiv": plan.active,
                "legende": MODE_NAMES,
                "stunden": [
                    {
                        "start": s.start.astimezone(tz).isoformat(),
                        "modus": s.mode,
                        "netzladen_kwh": round(s.grid_charge_kwh, 2),
                        "soc_ende_kwh": round(s.soc_end_kwh, 2),
                        "preis_ct": round(s.price * 100, 2),
                        "pv_kwh": round(s.pv_kwh, 2),
                        "verbrauch_kwh": round(s.load_kwh, 2),
                    }
                    for s in plan.slots
                ],
            }
        return None

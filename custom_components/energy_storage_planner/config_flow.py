"""Set-up via the UI (Settings -> Devices & Services)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_CAPACITY, CONF_EFFICIENCY, CONF_FEED_IN, CONF_GRID_POWER_ENTITY, CONF_HISTORY_DAYS, CONF_HORIZON,
    CONF_PV_POWER_ENTITY, CONF_REFERENCE_PRICE,
    CONF_INTERVAL, CONF_LOAD_ENTITY, CONF_MAX_POWER, CONF_MIN_SAVING,
    CONF_MAX_SOC, CONF_PV_TODAY_ENTITY, CONF_PV_TOMORROW_ENTITY, CONF_RESERVE, CONF_SG_MIN_MINUTES,
    CONF_SG_SURPLUS_KW, CONF_SOC_ENTITY,
    CONF_TEMPERATURE_ENTITY, CONF_WEAR, CONF_WEATHER_ENTITY, DEFAULTS, DOMAIN,
)


def _ent(**kw):
    return selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", **kw))


def _weather_fields(d: dict[str, Any]) -> dict:
    """Optional entities; "suggested_value" keeps them removable."""
    return {
        vol.Optional(
            CONF_TEMPERATURE_ENTITY,
            description={"suggested_value": d.get(CONF_TEMPERATURE_ENTITY)},
        ): _ent(device_class="temperature"),
        vol.Optional(
            CONF_WEATHER_ENTITY,
            description={"suggested_value": d.get(CONF_WEATHER_ENTITY)},
        ): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
        vol.Optional(
            CONF_PV_POWER_ENTITY,
            description={"suggested_value": d.get(CONF_PV_POWER_ENTITY)},
        ): _ent(device_class="power"),
        vol.Optional(
            CONF_GRID_POWER_ENTITY,
            description={"suggested_value": d.get(CONF_GRID_POWER_ENTITY)},
        ): _ent(device_class="power"),
    }


def _num(lo, hi, step, unit=None):
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=lo, max=hi, step=step, unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _schema(d: dict[str, Any], with_entities: bool = True) -> vol.Schema:
    fields: dict = {}
    if with_entities:
        fields[vol.Required(CONF_SOC_ENTITY, default=d.get(CONF_SOC_ENTITY))] = _ent(device_class="battery")
        fields[vol.Required(CONF_LOAD_ENTITY, default=d.get(CONF_LOAD_ENTITY))] = _ent()
        fields[vol.Required(CONF_PV_TODAY_ENTITY, default=d.get(CONF_PV_TODAY_ENTITY))] = _ent()
        fields[vol.Required(CONF_PV_TOMORROW_ENTITY, default=d.get(CONF_PV_TOMORROW_ENTITY))] = _ent()
    return vol.Schema({
        **fields,
        **_weather_fields(d),
        vol.Required(CONF_CAPACITY, default=d.get(CONF_CAPACITY, DEFAULTS[CONF_CAPACITY])): _num(0.5, 200, 0.1, "kWh"),
        vol.Required(CONF_MAX_POWER, default=d.get(CONF_MAX_POWER, DEFAULTS[CONF_MAX_POWER])): _num(0.1, 50, 0.1, "kW"),
        vol.Required(CONF_EFFICIENCY, default=d.get(CONF_EFFICIENCY, DEFAULTS[CONF_EFFICIENCY])): _num(40, 100, 1, "%"),
        vol.Required(CONF_RESERVE, default=d.get(CONF_RESERVE, DEFAULTS[CONF_RESERVE])): _num(0, 90, 1, "%"),
        vol.Required(CONF_MAX_SOC, default=d.get(CONF_MAX_SOC, DEFAULTS[CONF_MAX_SOC])): _num(50, 100, 1, "%"),
        vol.Required(CONF_WEAR, default=d.get(CONF_WEAR, DEFAULTS[CONF_WEAR])): _num(0, 50, 0.5, "ct/kWh"),
        vol.Required(CONF_FEED_IN, default=d.get(CONF_FEED_IN, DEFAULTS[CONF_FEED_IN])): _num(0, 50, 0.1, "ct/kWh"),
        vol.Required(CONF_MIN_SAVING, default=d.get(CONF_MIN_SAVING, DEFAULTS[CONF_MIN_SAVING])): _num(0, 10, 0.01, "EUR"),
        vol.Required(CONF_HORIZON, default=d.get(CONF_HORIZON, DEFAULTS[CONF_HORIZON])): _num(6, 48, 1, "h"),
        vol.Required(CONF_INTERVAL, default=d.get(CONF_INTERVAL, DEFAULTS[CONF_INTERVAL])): _num(5, 720, 5, "min"),
        vol.Required(CONF_HISTORY_DAYS, default=d.get(CONF_HISTORY_DAYS, DEFAULTS[CONF_HISTORY_DAYS])): _num(7, 365, 1, "d"),
        vol.Required(CONF_SG_MIN_MINUTES, default=d.get(CONF_SG_MIN_MINUTES, DEFAULTS[CONF_SG_MIN_MINUTES])): _num(0, 240, 15, "min"),
        vol.Required(CONF_SG_SURPLUS_KW, default=d.get(CONF_SG_SURPLUS_KW, DEFAULTS[CONF_SG_SURPLUS_KW])): _num(0, 20, 0.1, "kW"),
        vol.Required(CONF_REFERENCE_PRICE, default=d.get(CONF_REFERENCE_PRICE, DEFAULTS[CONF_REFERENCE_PRICE])): _num(0, 100, 0.1, "ct/kWh"),
    })


class EnergyStoragePlannerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Energy Storage Planner", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnergyStoragePlannerOptionsFlow()


class EnergyStoragePlannerOptionsFlow(OptionsFlow):
    """Change parameters later (the required entities stay as set up)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            # A cleared field is missing in user_input; store that explicitly.
            for key in (
                CONF_TEMPERATURE_ENTITY, CONF_WEATHER_ENTITY,
                CONF_PV_POWER_ENTITY, CONF_GRID_POWER_ENTITY,
            ):
                user_input.setdefault(key, None)
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current, with_entities=False))

"""Einrichtung ueber die Oberflaeche (Einstellungen -> Geraete & Dienste)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_CAPACITY, CONF_EFFICIENCY, CONF_FEED_IN, CONF_HISTORY_DAYS, CONF_HORIZON,
    CONF_INTERVAL, CONF_LOAD_ENTITY, CONF_MAX_POWER, CONF_MIN_SAVING,
    CONF_PV_TODAY_ENTITY, CONF_PV_TOMORROW_ENTITY, CONF_RESERVE, CONF_SOC_ENTITY,
    CONF_WEAR, DEFAULTS, DOMAIN,
)


def _ent(**kw):
    return selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", **kw))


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
        vol.Required(CONF_CAPACITY, default=d.get(CONF_CAPACITY, DEFAULTS[CONF_CAPACITY])): _num(0.5, 200, 0.1, "kWh"),
        vol.Required(CONF_MAX_POWER, default=d.get(CONF_MAX_POWER, DEFAULTS[CONF_MAX_POWER])): _num(0.1, 50, 0.1, "kW"),
        vol.Required(CONF_EFFICIENCY, default=d.get(CONF_EFFICIENCY, DEFAULTS[CONF_EFFICIENCY])): _num(40, 100, 1, "%"),
        vol.Required(CONF_RESERVE, default=d.get(CONF_RESERVE, DEFAULTS[CONF_RESERVE])): _num(0, 90, 1, "%"),
        vol.Required(CONF_WEAR, default=d.get(CONF_WEAR, DEFAULTS[CONF_WEAR])): _num(0, 50, 0.5, "ct/kWh"),
        vol.Required(CONF_FEED_IN, default=d.get(CONF_FEED_IN, DEFAULTS[CONF_FEED_IN])): _num(0, 50, 0.1, "ct/kWh"),
        vol.Required(CONF_MIN_SAVING, default=d.get(CONF_MIN_SAVING, DEFAULTS[CONF_MIN_SAVING])): _num(0, 10, 0.01, "EUR"),
        vol.Required(CONF_HORIZON, default=d.get(CONF_HORIZON, DEFAULTS[CONF_HORIZON])): _num(6, 48, 1, "h"),
        vol.Required(CONF_INTERVAL, default=d.get(CONF_INTERVAL, DEFAULTS[CONF_INTERVAL])): _num(5, 720, 5, "min"),
        vol.Required(CONF_HISTORY_DAYS, default=d.get(CONF_HISTORY_DAYS, DEFAULTS[CONF_HISTORY_DAYS])): _num(7, 365, 1, "Tage"),
    })


class SpeicherPlanerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Speicher-Planer", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SpeicherPlanerOptionsFlow()


class SpeicherPlanerOptionsFlow(OptionsFlow):
    """Parameter spaeter aendern (Sensoren bleiben, Zahlen sind aenderbar)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current, with_entities=False))

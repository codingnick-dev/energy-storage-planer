"""Speicher-Planer: berechnet einen Lade-/Halteplan fuer den Heimspeicher.

Nur Showcase: Die Integration liest Daten und liefert Sensoren. Sie steuert
keine Geraete (auch nicht den E3DC).
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

from .const import DOMAIN, SERVICE_RECALCULATE
from .coordinator import SpeicherPlanerConfigEntry, SpeicherPlanerCoordinator

PLATFORMS = ["sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: SpeicherPlanerConfigEntry) -> bool:
    coordinator = SpeicherPlanerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload_on_options))

    if not hass.services.has_service(DOMAIN, SERVICE_RECALCULATE):

        async def _recalculate(call: ServiceCall) -> dict:
            result: dict = {}
            for e in hass.config_entries.async_entries(DOMAIN):
                if e.state.value == "loaded":
                    await e.runtime_data.async_refresh()
                    plan = e.runtime_data.data
                    if plan is not None:
                        result = {
                            "modus": plan.mode_string,
                            "ersparnis_eur": round(plan.saving_eur, 3),
                            "erklaerung": plan.explanation,
                        }
            return result

        hass.services.async_register(
            DOMAIN, SERVICE_RECALCULATE, _recalculate,
            supports_response=SupportsResponse.OPTIONAL,
        )
    return True


async def _reload_on_options(hass: HomeAssistant, entry: SpeicherPlanerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SpeicherPlanerConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok and not hass.config_entries.async_loaded_entries(DOMAIN):
        hass.services.async_remove(DOMAIN, SERVICE_RECALCULATE)
    return ok

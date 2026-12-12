"""Storage planner: computes a charging plan for the home battery.

Showcase only: the integration reads data and provides sensors. It does not
control any device (including the E3DC).
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers.event import async_track_time_change

from .const import DOMAIN, SERVICE_RECALCULATE
from .coordinator import EnergyStoragePlannerConfigEntry, EnergyStoragePlannerCoordinator

PLATFORMS = ["sensor", "binary_sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry) -> bool:
    coordinator = EnergyStoragePlannerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload_on_options))

    # Recalculate on every full and half hour: the plan changes with the hour,
    # and SG Ready should react to the battery within half an hour.
    async def _on_half_hour(now) -> None:
        await coordinator.async_request_refresh()

    entry.async_on_unload(
        async_track_time_change(hass, _on_half_hour, minute=[0, 30], second=10)
    )

    if not hass.services.has_service(DOMAIN, SERVICE_RECALCULATE):

        async def _recalculate(call: ServiceCall) -> dict:
            result: dict = {}
            for e in hass.config_entries.async_entries(DOMAIN):
                if e.state.value == "loaded":
                    await e.runtime_data.async_refresh()
                    plan = e.runtime_data.data
                    if plan is not None:
                        result = {
                            "mode": plan.mode_string,
                            "saving_eur": round(plan.saving_eur, 3),
                            "explanation": plan.explanation,
                        }
            return result

        hass.services.async_register(
            DOMAIN, SERVICE_RECALCULATE, _recalculate,
            supports_response=SupportsResponse.OPTIONAL,
        )
    return True


async def _reload_on_options(hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok and not hass.config_entries.async_loaded_entries(DOMAIN):
        hass.services.async_remove(DOMAIN, SERVICE_RECALCULATE)
    return ok

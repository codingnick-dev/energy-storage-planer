"""Integration test against real Home Assistant (needs pytest-homeassistant-custom-component)."""
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.energy_storage_planner.const import DOMAIN
from custom_components.energy_storage_planner.core.profile import build_load_profile


def _prices(now):
    """Today+tomorrow, 15-minute grid, 04:00-05:00 tomorrow is cheap."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for q in range(96 * 2):
        t = start + timedelta(minutes=15 * q)
        price = 0.15 if (t.day != start.day and t.hour == 4) else 0.30
        out.append({"start_time": t.isoformat(), "price": price})
    return {"prices": {"Home": out}}


async def test_setup_and_sensors(recorder_mock, hass: HomeAssistant, enable_custom_integrations):
    now = dt_util.now().replace(hour=20, minute=0, second=0, microsecond=0)
    with patch("homeassistant.util.dt.now", return_value=now):
        async def fake_prices(call):
            return _prices(now)

        hass.services.async_register("tibber", "get_prices", fake_prices,
                                     supports_response=SupportsResponse.ONLY)
        hass.states.async_set("sensor.soc", "5", {"unit_of_measurement": "%"})
        hass.states.async_set("sensor.pv_today", "0.5", {"unit_of_measurement": "kWh"})
        hass.states.async_set("sensor.pv_tomorrow", "1.0", {"unit_of_measurement": "kWh"})
        hass.states.async_set("sensor.load", "400", {"unit_of_measurement": "W"})

        prof = build_load_profile([(now - timedelta(hours=i), 0.5) for i in range(200)])

        async def fake_profile(self, n):
            return prof

        entry = MockConfigEntry(domain=DOMAIN, data={
            "soc_entity": "sensor.soc", "load_entity": "sensor.load",
            "pv_today_entity": "sensor.pv_today", "pv_tomorrow_entity": "sensor.pv_tomorrow"})
        entry.add_to_hass(hass)
        with patch("custom_components.energy_storage_planner.coordinator.EnergyStoragePlannerCoordinator._build_profile", fake_profile):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        plan = entry.runtime_data.data
        assert plan.active, plan.explanation
        assert "C" in plan.mode_string
        from homeassistant.helpers import entity_registry as er
        reg = er.async_get(hass)

        def state_of(key):
            ent = reg.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
            assert ent, key
            return hass.states.get(ent)

        assert float(state_of("saving").state) > 0
        mode = state_of("mode")
        assert mode.state in ("normal", "solar_only", "grid_charge")
        assert len(mode.attributes["hours"]) >= 12
        for k in ("mode_code", "grid_charge_kwh_this_hour", "target_soc_end_of_hour_pct",
                  "next_mode", "next_change", "plan_active"):
            assert k in mode.attributes, k
        assert mode.attributes["plan_active"] is True
        assert mode.attributes["next_mode"] == "grid_charge"
        assert len(state_of("plan_tomorrow").state) == 24
        assert state_of("explanation").state.startswith("Grid charge")
        for key in ("plan_today", "grid_charge", "charge_power", "expected_load", "expected_pv"):
            assert state_of(key).state not in ("unknown", "unavailable")


async def test_profile_from_real_statistics(recorder_mock, hass: HomeAssistant, enable_custom_integrations):
    """Checks the riskiest part: load profile from the real recorder statistics."""
    from homeassistant.components.recorder.models import StatisticData, StatisticMetaData, StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics
    from homeassistant.components.recorder import get_instance
    from homeassistant.util import dt as dt_util
    from custom_components.energy_storage_planner.coordinator import EnergyStoragePlannerCoordinator

    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    meta = StatisticMetaData(mean_type=StatisticMeanType.ARITHMETIC, has_sum=False, name="Load", source="recorder",
                             statistic_id="sensor.load", unit_of_measurement="W", unit_class="power")
    # 10 days of 600 W every hour, 2000 W at 18:00 local
    stats = []
    for i in range(1, 24 * 10):
        t = now - timedelta(hours=i)
        local = dt_util.as_local(t)
        stats.append(StatisticData(start=t, mean=2000.0 if local.hour == 18 else 600.0,
                                   min=0, max=3000))
    async_import_statistics(hass, meta, stats)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "soc_entity": "sensor.soc", "load_entity": "sensor.load",
        "pv_today_entity": "sensor.pv_a", "pv_tomorrow_entity": "sensor.pv_b"})
    entry.add_to_hass(hass)
    coord = EnergyStoragePlannerCoordinator(hass, entry)
    prof = await coord._build_profile(dt_util.now())
    t18 = dt_util.now().replace(hour=18, minute=0)
    t03 = dt_util.now().replace(hour=3, minute=0)
    assert prof.expected(t18) == pytest.approx(2.0)   # 2000 W -> 2 kWh in the hour
    assert prof.expected(t03) == pytest.approx(0.6)
    assert coord.profile_info["source"] == "hourly mean power"

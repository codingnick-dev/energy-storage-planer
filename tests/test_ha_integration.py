"""Integrationstest gegen echtes Home Assistant (braucht pytest-homeassistant-custom-component)."""
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.speicher_planer.const import DOMAIN
from custom_components.speicher_planer.core.profile import build_load_profile


def _prices(now):
    """Heute+morgen, 15-Minuten-Raster, 04:00-05:00 morgen ist billig."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for q in range(96 * 2):
        t = start + timedelta(minutes=15 * q)
        price = 0.15 if (t.day != start.day and t.hour == 4) else 0.30
        out.append({"start_time": t.isoformat(), "price": price})
    return {"prices": {"Zuhause": out}}


async def test_setup_and_sensors(recorder_mock, hass: HomeAssistant, enable_custom_integrations):
    now = dt_util.now().replace(hour=20, minute=0, second=0, microsecond=0)
    with patch("homeassistant.util.dt.now", return_value=now):
        async def fake_prices(call):
            return _prices(now)

        hass.services.async_register("tibber", "get_prices", fake_prices,
                                     supports_response=SupportsResponse.ONLY)
        hass.states.async_set("sensor.soc", "5", {"unit_of_measurement": "%"})
        hass.states.async_set("sensor.pv_heute", "0.5", {"unit_of_measurement": "kWh"})
        hass.states.async_set("sensor.pv_morgen", "1.0", {"unit_of_measurement": "kWh"})
        hass.states.async_set("sensor.last", "400", {"unit_of_measurement": "W"})

        prof = build_load_profile([(now - timedelta(hours=i), 0.5) for i in range(200)])

        async def fake_profile(self, n):
            return prof

        entry = MockConfigEntry(domain=DOMAIN, data={
            "soc_entity": "sensor.soc", "load_entity": "sensor.last",
            "pv_today_entity": "sensor.pv_heute", "pv_tomorrow_entity": "sensor.pv_morgen"})
        entry.add_to_hass(hass)
        with patch("custom_components.speicher_planer.coordinator.SpeicherPlanerCoordinator._build_profile", fake_profile):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        plan = entry.runtime_data.data
        assert plan.active, plan.explanation
        assert "B" in plan.mode_string
        from homeassistant.helpers import entity_registry as er
        reg = er.async_get(hass)

        def state_of(key):
            ent = reg.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
            assert ent, key
            return hass.states.get(ent)

        assert float(state_of("ersparnis").state) > 0
        modus = state_of("modus")
        assert modus.state in ("normal", "halten", "laden")
        assert len(modus.attributes["stunden"]) >= 12
        for k in ("modus_code", "netzladen_kwh_diese_stunde", "ziel_soc_ende_stunde_prozent",
                  "naechster_modus", "naechster_wechsel", "plan_aktiv"):
            assert k in modus.attributes, k
        assert modus.attributes["plan_aktiv"] is True
        assert modus.attributes["naechster_modus"] == "laden"
        assert len(state_of("plan_morgen").state) == 24
        assert state_of("erklaerung").state.startswith("Netzladen")
        for key in ("plan_heute", "ladebedarf"):
            assert state_of(key).state not in ("unknown", "unavailable")


async def test_profile_from_real_statistics(recorder_mock, hass: HomeAssistant, enable_custom_integrations):
    """Prueft den riskantesten Teil: Verbrauchsprofil aus der echten Recorder-Statistik."""
    from homeassistant.components.recorder.models import StatisticData, StatisticMetaData, StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics
    from homeassistant.components.recorder import get_instance
    from homeassistant.util import dt as dt_util
    from custom_components.speicher_planer.coordinator import SpeicherPlanerCoordinator

    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    meta = StatisticMetaData(mean_type=StatisticMeanType.ARITHMETIC, has_sum=False, name="Last", source="recorder",
                             statistic_id="sensor.last", unit_of_measurement="W", unit_class="power")
    # 10 Tage lang jede Stunde 600 W, um 18 Uhr lokal 2000 W
    stats = []
    for i in range(1, 24 * 10):
        t = now - timedelta(hours=i)
        local = dt_util.as_local(t)
        stats.append(StatisticData(start=t, mean=2000.0 if local.hour == 18 else 600.0,
                                   min=0, max=3000))
    async_import_statistics(hass, meta, stats)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "soc_entity": "sensor.soc", "load_entity": "sensor.last",
        "pv_today_entity": "sensor.a", "pv_tomorrow_entity": "sensor.b"})
    entry.add_to_hass(hass)
    coord = SpeicherPlanerCoordinator(hass, entry)
    prof = await coord._build_profile(dt_util.now())
    t18 = dt_util.now().replace(hour=18, minute=0)
    t03 = dt_util.now().replace(hour=3, minute=0)
    assert prof.expected(t18) == pytest.approx(2.0)   # 2000 W -> 2 kWh in der Stunde
    assert prof.expected(t03) == pytest.approx(0.6)
    assert coord.profile_info["quelle"] == "Stundenmittel Leistung"

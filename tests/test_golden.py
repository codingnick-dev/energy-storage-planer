"""Guards the basic calculation.

Two fixed days with their exact results. If one of these fails, the planner
now decides differently than before. Only change the numbers on purpose.
"""

from datetime import datetime, timedelta, timezone

import pytest

from core.planner import BatteryParams, Slot, plan_battery

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

# Price in ct for each hour of a day: cheap night, peak in the morning and evening.
PRICES = [30, 29, 28, 27, 28, 31, 38, 44, 42, 37, 33, 31,
          30, 30, 32, 35, 40, 46, 48, 45, 40, 36, 33, 31]
WINTER_PV = [0] * 9 + [0.3, 0.6, 0.8, 0.8, 0.6, 0.3] + [0] * 9
SUMMER_PV = [0] * 6 + [0.5, 1.5, 3, 4, 5, 5.5, 5.5, 5, 4, 3, 1.5, 0.5] + [0] * 6


def day(pv, load, soc_kwh):
    slots = [Slot(T0 + timedelta(hours=i), PRICES[i] / 100, pv[i], load) for i in range(24)]
    plan = plan_battery(slots, soc_kwh, BatteryParams(reserve_kwh=0.0))
    return plan.mode_string, plan.total_grid_charge_kwh, plan.saving_eur


@pytest.mark.parametrize("pv, load, soc, expected", [
    (WINTER_PV, 1.6, 0.0, ("NNCCCSNNNNSSSCSSNNNNNNNN", 16.791, 1.256)),
    (SUMMER_PV, 0.6, 2.0, ("N" * 24, 0.0, 0.0)),
])
def test_same_decisions_as_before(pv, load, soc, expected):
    modes, grid_charge, saving = day(pv, load, soc)
    assert modes == expected[0]
    assert grid_charge == pytest.approx(expected[1], abs=0.01)
    assert saving == pytest.approx(expected[2], abs=0.001)


@pytest.mark.parametrize("pv, load, soc", [(WINTER_PV, 1.6, 0.0), (SUMMER_PV, 0.6, 2.0)])
def test_half_hour_slots_are_at_least_as_good(pv, load, soc):
    """The same day cut into half hours may decide finer, but never worse."""
    hourly = plan_battery(
        [Slot(T0 + timedelta(hours=i), PRICES[i] / 100, pv[i], load) for i in range(24)],
        soc, BatteryParams(reserve_kwh=0.0), g_step=0.25,
    )
    halves = plan_battery(
        [Slot(T0 + timedelta(minutes=30 * i), PRICES[i // 2] / 100, pv[i // 2] / 2, load / 2, 0.5)
         for i in range(48)],
        soc, BatteryParams(reserve_kwh=0.0), g_step=0.25,
    )
    assert halves.saving_eur >= hourly.saving_eur - 0.02
    assert halves.saving_eur == pytest.approx(hourly.saving_eur, abs=0.25)  # no big surprise

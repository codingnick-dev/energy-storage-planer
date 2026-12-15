from datetime import datetime, timedelta, timezone

import pytest

from core.planner import BatteryParams
from core.savings import MeasuredHour, add_up, evaluate_day

T0 = datetime(2026, 12, 12, tzinfo=timezone.utc)
P = BatteryParams(round_trip_efficiency=1.0, wear_cost_per_kwh=0.0, feed_in_tariff=0.08)


def hour(i, price, load, grid, mode="N", charge=0.0, pv=0.0, soc=0.0, shadow=None):
    return MeasuredHour(T0 + timedelta(hours=i), price, load, pv, grid, mode, charge, soc,
                        soc if shadow is None else shadow)


def test_grid_charging_saves_the_price_difference():
    # Cheap hour: charge 2 kWh. Expensive hour: use it.
    hours = [hour(0, 0.20, 0.0, 0.0, "C", 2.0), hour(1, 0.40, 2.0, 2.0)]
    day = evaluate_day(hours, 0.0, P, 0.38)
    assert day["cost_none"] == pytest.approx(0.80)
    assert day["saving_planner"] == pytest.approx(0.40)
    assert day["saving_standard"] == pytest.approx(0.0)
    assert day["saving_real"] == pytest.approx(0.0)  # the E3DC just bought the power


def test_energy_left_in_the_battery_counts():
    day = evaluate_day([hour(0, 0.30, 1.0, 3.0)], 2.0, P, 0.38)
    assert day["saving_real"] == pytest.approx(0.0)  # paid 0.60 more, stored 0.60 worth


def test_planner_uses_its_own_battery():
    # The real battery is empty, the planner's shadow battery still holds 2 kWh.
    day = evaluate_day([hour(0, 0.30, 2.0, 2.0, shadow=2.0)], 0.0, P, 0.38)
    assert day["display_planner"] == pytest.approx(2 * 0.38)  # nothing bought
    assert day["saving_planner"] == pytest.approx(0.0)  # used what was already stored


def test_display_ignores_what_is_stored():
    day = evaluate_day([hour(0, 0.30, 1.0, 3.0)], 2.0, P, 0.38)
    assert day["display_real"] == pytest.approx(0.38 - 0.90)


def test_display_compares_with_a_fixed_price():
    # 1 kWh from the grid at 30 ct, 2 kWh solar used directly.
    day = evaluate_day([hour(0, 0.30, 3.0, 1.0, pv=2.0)], 0.0, P, 0.38)
    # The 2 kWh of solar power could have been sold for 8 ct instead.
    assert day["display_real"] == pytest.approx(3 * 0.38 - 0.30 - 2 * 0.08)
    assert day["cost_fixed"] == pytest.approx(0.38)  # 1 kWh at the fixed tariff
    assert add_up([day, day])["display_real"] == pytest.approx(1.36)


def test_half_hour_entries_count_like_one_hour():
    # The same hour as one entry or as two halves gives the same result.
    whole = evaluate_day([hour(0, 0.30, 2.0, 2.0)], 0.0, P, 0.38)
    halves = evaluate_day([
        MeasuredHour(T0, 0.30, 1.0, 0.0, 1.0, "N", 0.0, 0.0, 0.0, 0.5),
        MeasuredHour(T0 + timedelta(minutes=30), 0.30, 1.0, 0.0, 1.0, "N", 0.0, 0.0, 0.0, 0.5),
    ], 0.0, P, 0.38)
    assert halves["hours"] == 1.0
    assert halves["display_real"] == pytest.approx(whole["display_real"])
    assert halves["saving_planner"] == pytest.approx(whole["saving_planner"])

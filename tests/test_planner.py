import random
from datetime import datetime, timedelta, timezone, date

import pytest

from core.planner import (
    BatteryParams, Slot, plan_battery, step_hour, NORMAL, SOLAR_ONLY, CHARGE,
)

T0 = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)


def make(prices, load=0.4, pv=0.0, start=T0):
    n = len(prices)
    loads = load if isinstance(load, list) else [load] * n
    pvs = pv if isinstance(pv, list) else [pv] * n
    return [Slot(start + timedelta(hours=i), prices[i], pvs[i], loads[i]) for i in range(n)]


def night_dip(n=24, base=0.30, dip=0.15, dip_hours=(8, 9)):
    """Start 20:00 -> Index 8/9 = 04:00/05:00."""
    return [dip if i in dip_hours else base for i in range(n)]


def test_flat_prices_stay_normal():
    plan = plan_battery(make([0.30] * 24), soc_kwh=2.0)
    assert plan.mode_string == "N" * 24
    assert not plan.active
    assert plan.saving_eur == 0.0
    assert "not worthwhile" in plan.explanation


def test_charges_in_price_dip_when_battery_empty():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    assert plan.active
    assert plan.saving_eur > 0.1
    charged = [i for i, s in enumerate(plan.slots) if s.mode == CHARGE]
    assert charged and set(charged) <= {8, 9}, plan.mode_string
    assert "Grid charge" in plan.explanation and "04:00" in plan.explanation


def test_no_grid_charge_when_pv_will_fill_battery():
    # Cheap at night, but plenty of PV tomorrow -> grid charging would be wasteful.
    pv = [0.0] * 14 + [3.0] * 10  # lots of PV from 10:00
    # Battery has enough for the night (0.1 kWh/h), PV refills it during the day.
    plan = plan_battery(make(night_dip(), load=0.1, pv=pv), soc_kwh=3.0)
    assert plan.total_grid_charge_kwh < 0.3, plan.mode_string


def test_full_battery_never_charges():
    # Without consumption a full battery stays full -> nothing to recharge.
    plan = plan_battery(make(night_dip(), load=0.0), soc_kwh=11.2)
    assert CHARGE not in plan.mode_string


def test_battery_drained_overnight_recharges_in_dip():
    # With base load the battery is empty by 04:00 -> charging in the price dip is right.
    plan = plan_battery(make(night_dip(), load=0.4), soc_kwh=11.2)
    assert CHARGE in plan.mode_string


def test_solar_only_when_now_cheap_and_later_expensive():
    prices = [0.05, 0.05, 0.60, 0.60, 0.60, 0.60]
    plan = plan_battery(make(prices, load=1.0), soc_kwh=4.0)
    assert plan.slots[0].mode in (SOLAR_ONLY, CHARGE)
    assert plan.slots[1].mode in (SOLAR_ONLY, CHARGE)
    assert plan.slots[2].mode == NORMAL
    assert plan.saving_eur > 0.5


def test_negative_prices_charge_at_full_power():
    prices = [0.30, -0.05, -0.05, 0.30, 0.30, 0.30]
    plan = plan_battery(make(prices, load=1.0), soc_kwh=0.0)
    assert plan.slots[1].mode == CHARGE
    assert plan.slots[1].grid_charge_kwh == pytest.approx(6.0, abs=0.01)


def test_small_spread_is_rejected_by_threshold():
    prices = [0.30] * 8 + [0.27, 0.27] + [0.30] * 14
    plan = plan_battery(make(prices, load=0.5), soc_kwh=0.0)
    assert plan.mode_string == "N" * 24
    assert plan.reason in ("normal_is_best", "saving_too_small")


def test_threshold_message_when_saving_too_small():
    p = BatteryParams(min_saving_eur=10.0)  # absurdly high
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0, params=p)
    assert plan.mode_string == "N" * 24
    assert plan.reason == "saving_too_small"
    assert "minimum saving" in plan.explanation


def test_efficiency_matters():
    # 15 ct -> 30 ct pays off at 90 %, but not at 40 % efficiency.
    prices = night_dip()
    good = plan_battery(make(prices, load=0.5), soc_kwh=0.0, params=BatteryParams(round_trip_efficiency=0.9))
    bad = plan_battery(make(prices, load=0.5), soc_kwh=0.0, params=BatteryParams(round_trip_efficiency=0.4))
    assert good.active and not bad.active


def test_day_string_and_mode_at():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    s = plan.day_string(date(2026, 12, 9))
    assert len(s) == 48  # one character per half hour, an hourly slot fills two
    assert s[:40] == "-" * 40 and s[40:] == "N" * 8  # 20:00..23:00 on 9 Dec
    s2 = plan.day_string(date(2026, 12, 10))
    assert len(s2) == 48 and CHARGE in s2[8:12]  # charging at 04:00 or 05:00
    assert plan.mode_at(T0 + timedelta(hours=8, minutes=30)) == plan.slots[8].mode


def test_empty_horizon():
    plan = plan_battery([], soc_kwh=1.0)
    assert plan.reason == "no_data" and not plan.active


def test_step_hour_energy_balance_basic():
    p = BatteryParams(round_trip_efficiency=1.0, wear_cost_per_kwh=0.0, feed_in_tariff=0.1)
    slot = Slot(T0, 0.3, pv_kwh=2.0, load_kwh=0.5)
    soc, cost, *_ = step_hour(p, slot, 5.0, NORMAL)
    assert soc == pytest.approx(6.5)  # 1.5 kWh surplus charged
    assert cost == pytest.approx(0.0)
    slot = Slot(T0, 0.3, pv_kwh=0.0, load_kwh=1.0)
    soc, cost, *_ = step_hour(p, slot, 5.0, NORMAL)
    assert soc == pytest.approx(4.0) and cost == pytest.approx(0.0)
    soc, cost, *_ = step_hour(p, slot, 5.0, SOLAR_ONLY)
    assert soc == pytest.approx(5.0) and cost == pytest.approx(0.3)


def test_surplus_is_exported_when_full():
    p = BatteryParams(wear_cost_per_kwh=0.0, feed_in_tariff=0.08)
    slot = Slot(T0, 0.3, pv_kwh=3.0, load_kwh=0.5)
    soc, cost, *_ = step_hour(p, slot, p.capacity_kwh, NORMAL)
    assert soc == pytest.approx(p.capacity_kwh)
    assert cost == pytest.approx(-2.5 * 0.08)


@pytest.mark.parametrize("seed", range(10))
def test_random_plans_respect_physics_and_beat_baseline(seed):
    rnd = random.Random(seed)
    n = 30
    prices = [rnd.uniform(-0.05, 0.45) for _ in range(n)]
    loads = [rnd.uniform(0.2, 1.5) for _ in range(n)]
    pvs = [max(0.0, rnd.uniform(-1.5, 4.0)) for _ in range(n)]
    p = BatteryParams(min_saving_eur=0.0)
    soc0 = rnd.uniform(0, p.capacity_kwh)
    plan = plan_battery(make(prices, load=loads, pv=pvs), soc_kwh=soc0, params=p)
    for s in plan.slots:
        assert -1e-6 <= s.soc_end_kwh <= p.capacity_kwh + 1e-6
        assert s.grid_charge_kwh <= p.max_charge_kw + 1e-6
    # An optimal plan must never be worse than normal mode (small rounding tolerance).
    assert plan.saving_eur >= -0.05


def test_saving_equals_cash_gain_plus_stored_energy_value():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    e = plan.extra
    cash = plan.baseline_cost_eur - plan.plan_cost_eur
    stored = (e["plan_end_soc_kwh"] - e["baseline_end_soc_kwh"]) * plan.end_value_per_kwh
    assert plan.saving_eur == pytest.approx(cash + stored)


@pytest.mark.parametrize("min_saving", [0.0, 100.0])  # plan accepted / rejected
def test_below_reserve_never_says_normal_while_house_needs_power(min_saving):
    p = BatteryParams(reserve_kwh=1.12, min_saving_eur=min_saving)
    plan = plan_battery(make([0.40, 0.39, 0.38, 0.30, 0.45]), 0.9, p)
    assert plan.slots[0].mode == SOLAR_ONLY
    assert all(s.mode != NORMAL for s in plan.slots if s.soc_start_kwh <= p.reserve_kwh)


def test_without_reserve_an_empty_battery_stays_normal():
    p = BatteryParams(reserve_kwh=0, min_saving_eur=100)
    plan = plan_battery(make([0.40, 0.39, 0.38]), 0.0, p)
    assert plan.mode_string == "NNN"


def test_battery_is_not_charged_above_the_maximum():
    # A sunny stretch that would fill the battery. With a limit at 80 % it stops there.
    slots = [Slot(T0 + timedelta(hours=i), 0.30, 3.0, 0.5) for i in range(6)]
    free = plan_battery(slots, 0.0, BatteryParams(reserve_kwh=0.0))
    capped = plan_battery(slots, 0.0, BatteryParams(reserve_kwh=0.0, max_soc_kwh=0.8 * 11.2))
    assert max(s.soc_end_kwh for s in free.slots) == pytest.approx(11.2)
    assert max(s.soc_end_kwh for s in capped.slots) == pytest.approx(0.8 * 11.2)

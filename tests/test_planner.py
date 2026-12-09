import random
from datetime import datetime, timedelta, timezone, date

import pytest

from core.planner import (
    BatteryParams, Slot, plan_battery, step_hour, NORMAL, IDLE, CHARGE,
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
    assert "lohnt sich" in plan.explanation


def test_charges_in_price_dip_when_battery_empty():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    assert plan.active
    assert plan.saving_eur > 0.1
    charged = [i for i, s in enumerate(plan.slots) if s.mode == CHARGE]
    assert charged and set(charged) <= {8, 9}, plan.mode_string
    assert "Netzladen" in plan.explanation and "04:00" in plan.explanation


def test_no_grid_charge_when_pv_will_fill_battery():
    # Nachts guenstig, aber morgen kommt reichlich PV -> Netzladen waere Verschwendung.
    pv = [0.0] * 14 + [3.0] * 10  # ab 10:00 viel PV
    # Speicher hat genug fuer die Nacht (0.1 kWh/h), PV fuellt ihn tagsueber wieder.
    plan = plan_battery(make(night_dip(), load=0.1, pv=pv), soc_kwh=3.0)
    assert plan.total_grid_charge_kwh < 0.3, plan.mode_string


def test_full_battery_never_charges():
    # Ohne Verbrauch bleibt der volle Speicher voll -> es gibt nichts nachzuladen.
    plan = plan_battery(make(night_dip(), load=0.0), soc_kwh=11.2)
    assert CHARGE not in plan.mode_string


def test_battery_drained_overnight_recharges_in_dip():
    # Mit Grundlast ist der Speicher bis 04:00 leer -> Laden im Preistief ist richtig.
    plan = plan_battery(make(night_dip(), load=0.4), soc_kwh=11.2)
    assert CHARGE in plan.mode_string


def test_hold_when_now_cheap_and_later_expensive():
    prices = [0.05, 0.05, 0.60, 0.60, 0.60, 0.60]
    plan = plan_battery(make(prices, load=1.0), soc_kwh=4.0)
    assert plan.slots[0].mode in (IDLE, CHARGE)
    assert plan.slots[1].mode in (IDLE, CHARGE)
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
    p = BatteryParams(min_saving_eur=10.0)  # absurd hoch
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0, params=p)
    assert plan.mode_string == "N" * 24
    assert plan.reason == "saving_too_small"
    assert "Mindestersparnis" in plan.explanation


def test_efficiency_matters():
    # 15 ct -> 30 ct lohnt mit 90 %, aber nicht mit 40 % Wirkungsgrad.
    prices = night_dip()
    good = plan_battery(make(prices, load=0.5), soc_kwh=0.0, params=BatteryParams(round_trip_efficiency=0.9))
    bad = plan_battery(make(prices, load=0.5), soc_kwh=0.0, params=BatteryParams(round_trip_efficiency=0.4))
    assert good.active and not bad.active


def test_day_string_and_mode_at():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    s = plan.day_string(date(2026, 12, 9))
    assert len(s) == 24
    assert s[:20] == "-" * 20 and s[20:] == "NNNN"  # 20:00..23:00 vom 9.12.
    s2 = plan.day_string(date(2026, 12, 10))
    assert len(s2) == 24 and s2[4] == CHARGE or s2[5] == CHARGE
    assert plan.mode_at(T0 + timedelta(hours=8, minutes=30)) == plan.slots[8].mode


def test_empty_horizon():
    plan = plan_battery([], soc_kwh=1.0)
    assert plan.reason == "no_data" and not plan.active


def test_step_hour_energy_balance_basic():
    p = BatteryParams(round_trip_efficiency=1.0, wear_cost_per_kwh=0.0, feed_in_tariff=0.1)
    slot = Slot(T0, 0.3, pv_kwh=2.0, load_kwh=0.5)
    soc, cost, _ = step_hour(p, slot, 5.0, NORMAL)
    assert soc == pytest.approx(6.5)  # 1.5 kWh Ueberschuss geladen
    assert cost == pytest.approx(0.0)
    slot = Slot(T0, 0.3, pv_kwh=0.0, load_kwh=1.0)
    soc, cost, _ = step_hour(p, slot, 5.0, NORMAL)
    assert soc == pytest.approx(4.0) and cost == pytest.approx(0.0)
    soc, cost, _ = step_hour(p, slot, 5.0, IDLE)
    assert soc == pytest.approx(5.0) and cost == pytest.approx(0.3)


def test_surplus_is_exported_when_full():
    p = BatteryParams(wear_cost_per_kwh=0.0, feed_in_tariff=0.08)
    slot = Slot(T0, 0.3, pv_kwh=3.0, load_kwh=0.5)
    soc, cost, _ = step_hour(p, slot, p.capacity_kwh, NORMAL)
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
    # Optimaler Plan darf nie schlechter sein als Normalbetrieb (kleine Rundungstoleranz).
    assert plan.saving_eur >= -0.05


def test_saving_equals_cash_gain_plus_stored_energy_value():
    plan = plan_battery(make(night_dip(), load=0.5), soc_kwh=0.0)
    e = plan.extra
    cash = plan.baseline_cost_eur - plan.plan_cost_eur
    stored = (e["plan_end_soc_kwh"] - e["baseline_end_soc_kwh"]) * plan.end_value_per_kwh
    assert plan.saving_eur == pytest.approx(cash + stored)

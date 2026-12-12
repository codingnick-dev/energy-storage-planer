from datetime import datetime, timedelta, timezone

from core.planner import BatteryParams, Slot, plan_battery
from core.sg_ready import GRID_CHARGE, MIN_RUNTIME, SOLAR_SURPLUS, SgReady, reason_for, switch

T0 = datetime(2026, 6, 1, 10, tzinfo=timezone.utc)


def test_on_while_grid_charging():
    slots = [Slot(T0 + timedelta(hours=i), p, 0.0, 1.0) for i, p in enumerate([0.10, 0.50, 0.50, 0.50])]
    plan = plan_battery(slots, 0.0, BatteryParams())
    assert [reason_for(s, 1.0) for s in plan.slots] == [GRID_CHARGE, None, None, None]


def test_on_when_solar_is_left_over_because_the_battery_is_full():
    slots = [Slot(T0 + timedelta(hours=i), 0.3, 6.0, 1.0) for i in range(4)]
    plan = plan_battery(slots, 8.0, BatteryParams())
    reasons = [reason_for(s, 1.0) for s in plan.slots]
    assert reasons[0] == SOLAR_SURPLUS  # only about 3 kWh still fit
    assert reasons[-1] == SOLAR_SURPLUS
    assert reason_for(plan.slots[-1], 5.5) is None  # threshold higher than the surplus


def test_stays_on_for_the_minimum_time():
    on = switch(SgReady(), SOLAR_SURPLUS, T0, 60)
    assert on.on and on.since == T0
    held = switch(on, None, T0 + timedelta(minutes=30), 60)
    assert held.on and held.reason == MIN_RUNTIME and held.since == T0
    assert not switch(held, None, T0 + timedelta(minutes=59, seconds=55), 60).on


def test_new_reason_keeps_the_start_time():
    on = switch(SgReady(), GRID_CHARGE, T0, 60)
    assert switch(on, SOLAR_SURPLUS, T0 + timedelta(hours=2), 60).since == T0


def test_charging_is_limited_to_what_fits_in_a_part_of_an_hour():
    slots = [Slot(T0, 0.10, 0.0, 0.5, hours=0.5), Slot(T0 + timedelta(hours=1), 0.60, 0.0, 8.0)]
    plan = plan_battery(slots, 0.0, BatteryParams())
    assert plan.slots[0].grid_charge_kwh == 3.0  # 6 kW for half an hour

"""Planner: decides for every hour what the battery should do.

The question
------------
For each hour there are three options: NORMAL, SOLAR_ONLY or CHARGE (and when
charging: how much). Which combination gives the smallest electricity bill?

The trick
---------
Trying every combination is impossible (3 options over 48 hours). So we work
from the LAST hour backwards:

* In the last hour, for every possible battery content (0 kWh, 0.05 kWh, ...
  full) we note the best option and what it costs.
* In the hour before, we again try every option. We already know what follows,
  because we just wrote it down: cost of this hour + best cost of the rest.
* ... and so on, back to the current hour.

Then we walk forwards: start with the real battery content and simply read off
the noted best option, hour by hour. (This is called "dynamic programming".)

Where to look
-------------
``battery.py``      what happens physically in one hour, and what it costs
``planner.py``      this file: finding the best plan
``explanation.py``  turning the plan into text
``models.py``       the data (battery settings, hours, plan)
"""

from __future__ import annotations

import math
import statistics
from dataclasses import replace
from datetime import tzinfo
from typing import Callable, Iterator, Sequence

from .battery import TINY, step_hour
from .explanation import describe_plan, explain
from .models import (
    CHARGE, MODE_NAMES, NORMAL, SOLAR_ONLY, BatteryParams, Plan, PlanSlot, Slot, build_slots,
)

__all__ = [
    "CHARGE", "MODE_NAMES", "NORMAL", "SOLAR_ONLY", "BatteryParams", "Plan", "PlanSlot",
    "Slot", "build_slots", "explain", "plan_battery", "step_hour",
]

# A decision for one hour: (mode, kWh to charge from the grid)
Choice = tuple[str, float]


def plan_battery(
    slots: Sequence[Slot],
    soc_kwh: float,
    params: BatteryParams | None = None,
    *,
    end_value: float | None = None,
    soc_step: float = 0.05,
    g_step: float = 0.5,
    tz: tzinfo | None = None,
) -> Plan:
    """Compute the cheapest plan.

    slots      the coming hours with price, solar and consumption
    soc_kwh    what is in the battery right now
    params     the battery settings
    end_value  worth of 1 kWh left at the end (default: estimated from prices)
    soc_step   how finely the battery content is divided, in kWh
    g_step     how finely the grid charging amount is divided, in kWh
    """
    battery = params or BatteryParams()
    slots = list(slots)
    if not slots:
        return Plan([], 0.0, 0.0, 0.0, False, 0.0, "No planning horizon.", "no_data")

    kwh_value = _value_of_stored_kwh(slots, battery) if end_value is None else end_value
    start_soc = min(max(soc_kwh, 0.0), battery.capacity_kwh)

    # 1. Backwards: find the best choice for every hour and battery content.
    best_choice = _find_best_choices(slots, battery, kwh_value, soc_step, g_step)

    # 2. Forwards: follow those choices, starting from the real battery content.
    planned = _simulate(slots, battery, start_soc, best_choice)

    # 3. For comparison: what if we never did anything special?
    normal = _simulate(slots, battery, start_soc, lambda hour, soc: (NORMAL, 0.0))

    # 4. How much better is the plan? Money saved, plus the worth of whatever
    #    additional energy is still in the battery at the end.
    planned_cost = sum(s.cost_eur for s in planned)
    normal_cost = sum(s.cost_eur for s in normal)
    extra_kwh_at_end = planned[-1].soc_end_kwh - normal[-1].soc_end_kwh
    saving = (normal_cost - planned_cost) + extra_kwh_at_end * kwh_value

    plan = Plan(
        slots=planned,
        baseline_cost_eur=normal_cost,
        plan_cost_eur=planned_cost,
        saving_eur=saving,
        active=True,
        end_value_per_kwh=kwh_value,
    )
    plan.extra.update(
        plan_end_soc_kwh=planned[-1].soc_end_kwh,
        baseline_end_soc_kwh=normal[-1].soc_end_kwh,
    )

    # 5. Is it worth it at all?
    if all(s.mode == NORMAL for s in planned):
        plan.active = False
        plan.reason = "normal_is_best"
    elif saving < battery.min_saving_eur:
        plan.active = False
        plan.reason = "saving_too_small"
        plan.extra.update(rejected_saving_eur=saving, rejected_plan=describe_plan(planned, tz))
        plan.slots = normal
        plan.plan_cost_eur = normal_cost
        plan.saving_eur = 0.0

    plan.slots = _protect_reserve(plan.slots, battery)
    plan.explanation = explain(plan, tz)
    return plan


def _protect_reserve(slots: list[PlanSlot], battery: BatteryParams) -> list[PlanSlot]:
    """At or below the reserve, say SOLAR_ONLY instead of NORMAL.

    For the calculation both are the same there (nothing gets discharged). For
    the real battery they are not: in normal mode it knows nothing about our
    reserve and would keep discharging.
    """
    if battery.reserve_kwh <= 0:
        return slots
    return [
        replace(s, mode=SOLAR_ONLY)
        if s.mode == NORMAL
        and s.load_kwh > s.pv_kwh
        and s.soc_start_kwh <= battery.reserve_kwh + 0.05
        else s
        for s in slots
    ]


def _value_of_stored_kwh(slots: Sequence[Slot], battery: BatteryParams) -> float:
    """What is 1 kWh worth that is still in the battery when the plan ends?

    It will replace buying power later, so we take a typical (median) price,
    minus the loss when discharging. Without this, emptying the battery
    completely by the end would always look best.
    """
    typical_price = statistics.median(s.price for s in slots)
    return typical_price * battery.one_way_efficiency


def _possible_choices(
    battery: BatteryParams, hour: Slot, soc_kwh: float, g_step: float
) -> Iterator[Choice]:
    """Everything that would make sense in this hour."""
    yield NORMAL, 0.0

    # Blocking discharge only matters if the house needs power the battery could deliver.
    if hour.load_kwh - hour.pv_kwh > TINY:
        yield SOLAR_ONLY, 0.0

    # Grid charging: solar surplus goes in first, the grid may fill the rest.
    max_charge = battery.max_charge_kw * hour.hours
    solar = min(max(hour.pv_kwh - hour.load_kwh, 0.0), max_charge)
    space_left = (battery.capacity_kwh - soc_kwh) / battery.one_way_efficiency - solar
    most = min(space_left, max_charge - solar)
    if most < 0.05:
        return
    amount = g_step
    while amount < most - TINY:
        yield CHARGE, amount
        amount += g_step
    yield CHARGE, most


def _find_best_choices(
    slots: list[Slot],
    battery: BatteryParams,
    kwh_value: float,
    soc_step: float,
    g_step: float,
) -> Callable[[int, float], Choice]:
    """Work backwards through the hours (see the explanation at the top).

    Returns a lookup: (hour number, battery content) -> best choice.
    """
    # The battery content is divided into levels: 0, 0.05, 0.10 ... kWh
    level_count = int(round(battery.capacity_kwh / soc_step)) + 1

    def level_of(soc_kwh: float) -> int:
        return min(max(int(round(soc_kwh / soc_step)), 0), level_count - 1)

    # cost_of_rest[level]: cheapest cost of all later hours, when starting them
    # with that battery content. After the last hour, stored energy counts as
    # money earned (a negative cost).
    cost_of_rest = [-kwh_value * level * soc_step for level in range(level_count)]
    table: list[list[Choice]] = [[] for _ in slots]

    for t in reversed(range(len(slots))):
        hour = slots[t]
        cost_from_this_hour = []
        for level in range(level_count):
            soc = level * soc_step
            best_cost, best = math.inf, (NORMAL, 0.0)
            for mode, amount in _possible_choices(battery, hour, soc, g_step):
                result = step_hour(battery, hour, soc, mode, amount)
                cost = result.cost_eur + cost_of_rest[level_of(result.soc_end_kwh)]
                # NORMAL comes first, anything else must be noticeably cheaper.
                if cost < best_cost - 1e-6:
                    best_cost, best = cost, (mode, amount)
            cost_from_this_hour.append(best_cost)
            table[t].append(best)
        cost_of_rest = cost_from_this_hour

    return lambda t, soc_kwh: table[t][level_of(soc_kwh)]


def _simulate(
    slots: list[Slot],
    battery: BatteryParams,
    soc_kwh: float,
    choose: Callable[[int, float], Choice],
) -> list[PlanSlot]:
    """Go through the hours one by one, asking ``choose`` what to do."""
    result: list[PlanSlot] = []
    for t, hour in enumerate(slots):
        mode, amount = choose(t, soc_kwh)
        outcome = step_hour(battery, hour, soc_kwh, mode, amount)
        if mode == CHARGE and outcome.grid_charge_kwh <= TINY:
            mode = NORMAL  # battery already full, nothing to charge
            outcome = step_hour(battery, hour, soc_kwh, mode)
        result.append(
            PlanSlot(
                start=hour.start,
                mode=mode,
                grid_charge_kwh=outcome.grid_charge_kwh,
                soc_start_kwh=soc_kwh,
                soc_end_kwh=outcome.soc_end_kwh,
                price=hour.price,
                pv_kwh=hour.pv_kwh,
                load_kwh=hour.load_kwh,
                cost_eur=outcome.cost_eur,
                solar_sold_kwh=outcome.solar_sold_kwh,
                hours=hour.hours,
            )
        )
        soc_kwh = outcome.soc_end_kwh
    return result

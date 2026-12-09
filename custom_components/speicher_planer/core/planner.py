"""Planner: finds the cheapest charge/hold plan for the home battery.

The idea in one sentence: for every hour of the planning horizon one of three
operating modes is chosen so that the total cost (grid import minus feed-in
revenue plus wear) is minimal.

Modes
-----
``N`` Normal       The battery covers the house load and absorbs PV surplus.
``H`` Hold         The battery is NOT discharged (the house draws from the
                   grid), but PV surplus may still charge it. Useful when
                   power is cheap now and expensive later.
``C`` Grid charge  The battery is additionally charged from the grid.

The method is classic dynamic programming over the state of charge (compute
backwards, read the plan forwards). It finds the global optimum rather than an
approximation built from individual rules.

This module knows neither Home Assistant nor time zones beyond ``datetime``.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Sequence

NORMAL = "N"
HOLD = "H"
CHARGE = "C"

MODE_NAMES = {NORMAL: "Normal", HOLD: "Hold", CHARGE: "Grid charge"}

_EPS = 1e-9
_HOUR = timedelta(hours=1)
# An alternative plan must be at least this much cheaper, otherwise N is kept.
_TIE_EPS = 1e-6


@dataclass(frozen=True)
class BatteryParams:
    """Physical and economic parameters of the battery."""

    capacity_kwh: float = 11.2
    max_charge_kw: float = 6.0
    max_discharge_kw: float = 6.0
    #: Combined charge+discharge efficiency (0.90 = 10 % loss per cycle)
    round_trip_efficiency: float = 0.90
    #: Reserve that must not be discharged, in kWh (e.g. 10 % backup power)
    reserve_kwh: float = 0.0
    #: Wear per kWh charged from the grid (EUR)
    wear_cost_per_kwh: float = 0.02
    #: Feed-in tariff for exported PV surplus (EUR/kWh)
    feed_in_tariff: float = 0.08
    #: Only activate a plan if it saves at least this much (EUR)
    min_saving_eur: float = 0.05

    @property
    def eta(self) -> float:
        """Efficiency per direction."""
        return math.sqrt(self.round_trip_efficiency)


@dataclass(frozen=True)
class Slot:
    """One hour with its expected values."""

    start: datetime
    price: float  # EUR/kWh grid import (gross, incl. taxes and levies)
    pv_kwh: float  # expected PV generation in this hour
    load_kwh: float  # expected house consumption in this hour


@dataclass(frozen=True)
class PlanSlot:
    start: datetime
    mode: str
    grid_charge_kwh: float
    soc_start_kwh: float
    soc_end_kwh: float
    price: float
    pv_kwh: float
    load_kwh: float
    cost_eur: float


@dataclass
class Plan:
    slots: list[PlanSlot]
    baseline_cost_eur: float
    plan_cost_eur: float
    saving_eur: float
    active: bool
    end_value_per_kwh: float
    explanation: str = ""
    reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def mode_string(self) -> str:
        return "".join(s.mode for s in self.slots)

    @property
    def total_grid_charge_kwh(self) -> float:
        return sum(s.grid_charge_kwh for s in self.slots)

    def mode_at(self, when: datetime) -> str:
        """Mode of the hour containing ``when`` ('N' if unknown)."""
        for s in self.slots:
            if s.start <= when < s.start + _HOUR:
                return s.mode
        return NORMAL

    def day_string(self, day: date, tz: tzinfo | None = None) -> str:
        """24 characters for one calendar day ('-' = not part of the plan)."""
        chars = ["-"] * 24
        for s in self.slots:
            local = s.start.astimezone(tz) if tz else s.start
            if local.date() == day and 0 <= local.hour < 24:
                chars[local.hour] = s.mode
        return "".join(chars)


# --------------------------------------------------------------------------- #
# Physics of a one-hour step
# --------------------------------------------------------------------------- #
def step_hour(
    p: BatteryParams,
    slot: Slot,
    soc: float,
    mode: str,
    grid_request_kwh: float = 0.0,
) -> tuple[float, float, float]:
    """Simulate one hour.

    Returns (new state of charge in kWh, cost in EUR, grid kWh actually charged).
    Cost is positive = money spent, negative = revenue.
    """
    eta = p.eta
    net = slot.load_kwh - slot.pv_kwh
    surplus = max(-net, 0.0)
    deficit = max(net, 0.0)

    room_grid_side = max((p.capacity_kwh - soc) / eta, 0.0)  # what still fits in
    charge_pv = min(surplus, room_grid_side, p.max_charge_kw)
    export = surplus - charge_pv

    grid_charge = 0.0
    if mode == CHARGE:
        grid_charge = min(
            grid_request_kwh,
            room_grid_side - charge_pv,
            p.max_charge_kw - charge_pv,
        )
        if grid_charge < _EPS:
            grid_charge = 0.0

    discharge = 0.0
    if mode == NORMAL and deficit > 0:
        discharge = min(
            deficit,
            p.max_discharge_kw,
            max(soc - p.reserve_kwh, 0.0) * eta,
        )

    grid_import = (deficit - discharge) + grid_charge
    new_soc = soc + (charge_pv + grid_charge) * eta - discharge / eta
    new_soc = min(max(new_soc, 0.0), p.capacity_kwh)

    cost = (
        grid_import * slot.price
        - export * p.feed_in_tariff
        + grid_charge * p.wear_cost_per_kwh
    )
    return new_soc, cost, grid_charge


# --------------------------------------------------------------------------- #
# Dynamic programming
# --------------------------------------------------------------------------- #
def default_end_value(slots: Sequence[Slot], p: BatteryParams) -> float:
    """Value of one kWh still in the battery at the end of the horizon.

    Without this value the planner would "give away" an empty battery at the
    end. It is valued at the median price it could replace.
    """
    if not slots:
        return 0.0
    return statistics.median(s.price for s in slots) * p.eta


def _actions(p: BatteryParams, slot: Slot, soc: float, g_step: float):
    """All sensible decisions for this hour and this state of charge."""
    yield NORMAL, 0.0
    if slot.load_kwh - slot.pv_kwh > _EPS:
        yield HOLD, 0.0
    eta = p.eta
    surplus = max(slot.pv_kwh - slot.load_kwh, 0.0)
    room = (p.capacity_kwh - soc) / eta - min(surplus, p.max_charge_kw)
    limit = min(room, p.max_charge_kw - min(surplus, p.max_charge_kw))
    if limit < 0.05:
        return
    g = g_step
    while g < limit - _EPS:
        yield CHARGE, g
        g += g_step
    yield CHARGE, limit  # "until full" or maximum power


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
    """Compute the cost-minimal plan for ``slots``."""
    p = params or BatteryParams()
    slots = list(slots)
    if not slots:
        return Plan([], 0.0, 0.0, 0.0, False, 0.0, "No planning horizon.", "no_data")

    ev = default_end_value(slots, p) if end_value is None else end_value
    n = len(slots)
    n_states = int(round(p.capacity_kwh / soc_step)) + 1

    def idx_of(soc: float) -> int:
        return min(max(int(round(soc / soc_step)), 0), n_states - 1)

    # Backwards: V[t][i] = minimal remaining cost from hour t at charge level i.
    terminal = [-ev * i * soc_step for i in range(n_states)]
    V: list[list[float]] = [[0.0] * n_states for _ in range(n + 1)]
    V[n] = terminal
    policy: list[list[tuple[str, float]]] = [[(NORMAL, 0.0)] * n_states for _ in range(n)]

    for t in range(n - 1, -1, -1):
        slot = slots[t]
        nxt = V[t + 1]
        cur = V[t]
        pol = policy[t]
        for i in range(n_states):
            soc = i * soc_step
            best_cost = math.inf
            best_act: tuple[str, float] = (NORMAL, 0.0)
            for mode, g in _actions(p, slot, soc, g_step):
                new_soc, cost, _ = step_hour(p, slot, soc, mode, g)
                total = cost + nxt[idx_of(new_soc)]
                # Normal is checked first; alternatives must be strictly better.
                if total < best_cost - _TIE_EPS:
                    best_cost, best_act = total, (mode, g)
            cur[i] = best_cost
            pol[i] = best_act

    # Forwards: read off the plan.
    soc = min(max(soc_kwh, 0.0), p.capacity_kwh)
    plan_slots: list[PlanSlot] = []
    total_cost = 0.0
    for t, slot in enumerate(slots):
        mode, g = policy[t][idx_of(soc)]
        new_soc, cost, charged = step_hour(p, slot, soc, mode, g)
        if mode == CHARGE and charged <= _EPS:
            mode = NORMAL  # battery was already full -> nothing to charge
            new_soc, cost, charged = step_hour(p, slot, soc, NORMAL)
        plan_slots.append(
            PlanSlot(slot.start, mode, charged, soc, new_soc, slot.price,
                     slot.pv_kwh, slot.load_kwh, cost)
        )
        total_cost += cost
        soc = new_soc
    plan_end_soc = soc

    # Reference: the whole horizon in normal mode.
    soc = min(max(soc_kwh, 0.0), p.capacity_kwh)
    base_cost = 0.0
    for slot in slots:
        soc, c, _ = step_hour(p, slot, soc, NORMAL)
        base_cost += c
    base_end_soc = soc

    plan_value = total_cost - ev * plan_end_soc
    base_value = base_cost - ev * base_end_soc
    saving = base_value - plan_value  # = cost advantage + value of the extra stored energy

    plan = Plan(
        slots=plan_slots,
        baseline_cost_eur=base_cost,
        plan_cost_eur=total_cost,
        saving_eur=saving,
        active=True,
        end_value_per_kwh=ev,
    )
    plan.extra.update(plan_end_soc_kwh=plan_end_soc, baseline_end_soc_kwh=base_end_soc)

    if all(s.mode == NORMAL for s in plan_slots):
        plan.active = False
        plan.reason = "normal_is_best"
    elif saving < p.min_saving_eur:
        # Gain too small -> reset everything to normal mode.
        plan.reason = "saving_too_small"
        plan.extra["rejected_saving_eur"] = saving
        plan.extra["rejected_mode_string"] = plan.mode_string
        soc = min(max(soc_kwh, 0.0), p.capacity_kwh)
        reset: list[PlanSlot] = []
        for slot in slots:
            new_soc, c, _ = step_hour(p, slot, soc, NORMAL)
            reset.append(PlanSlot(slot.start, NORMAL, 0.0, soc, new_soc, slot.price,
                                  slot.pv_kwh, slot.load_kwh, c))
            soc = new_soc
        plan.slots = reset
        plan.plan_cost_eur = base_cost
        plan.saving_eur = 0.0
        plan.active = False

    plan.explanation = explain(plan, tz)
    return plan


# --------------------------------------------------------------------------- #
# Plain-language explanation
# --------------------------------------------------------------------------- #
def _fmt_time(dt: datetime, first_day: date, tz: tzinfo | None) -> str:
    local = dt.astimezone(tz) if tz else dt
    day = ""
    delta = (local.date() - first_day).days
    if delta == 1:
        day = "tomorrow "
    elif delta > 1:
        day = local.strftime("%d.%m. ")
    return f"{day}{local:%H:%M}"


def explain(plan: Plan, tz: tzinfo | None = None) -> str:
    """Short English explanation of why the plan looks the way it does."""
    if not plan.slots:
        return "No planning horizon."
    first = plan.slots[0].start
    first_day = (first.astimezone(tz) if tz else first).date()

    if not plan.active:
        if plan.reason == "saving_too_small":
            return (
                "Normal mode: the best plan "
                f"({plan.extra.get('rejected_mode_string', '')}) would only save "
                f"{plan.extra.get('rejected_saving_eur', 0):.2f} EUR, "
                "which is below the minimum saving."
            )
        prices = [s.price for s in plan.slots]
        return (
            "Normal mode: grid charging is not worthwhile in the planning period "
            f"(price range {min(prices) * 100:.1f}-{max(prices) * 100:.1f} ct/kWh, "
            "nothing is left after losses and wear)."
        )

    parts: list[str] = []
    i = 0
    n = len(plan.slots)
    while i < n:
        mode = plan.slots[i].mode
        j = i
        while j + 1 < n and plan.slots[j + 1].mode == mode:
            j += 1
        if mode != NORMAL:
            block = plan.slots[i : j + 1]
            end = block[-1].start + _HOUR
            span = f"{_fmt_time(block[0].start, first_day, tz)}-{_fmt_time(end, first_day, tz).split(' ')[-1]}"
            if mode == CHARGE:
                kwh = sum(s.grid_charge_kwh for s in block)
                avg = sum(s.price * s.grid_charge_kwh for s in block) / max(kwh, _EPS)
                parts.append(f"Grid charge {span}: {kwh:.1f} kWh at avg {avg * 100:.1f} ct/kWh")
            else:
                parts.append(f"Hold {span} (battery not discharged)")
        i = j + 1

    return (
        "; ".join(parts)
        + f". Expected advantage over normal mode: {plan.saving_eur:.2f} EUR."
    )


# --------------------------------------------------------------------------- #
# Build slots from raw data
# --------------------------------------------------------------------------- #
def build_slots(
    starts: Sequence[datetime],
    prices: Sequence[float],
    pv_kwh: Sequence[float],
    load_kwh: Sequence[float],
) -> list[Slot]:
    """Convenience constructor that checks for equal lengths."""
    if not (len(starts) == len(prices) == len(pv_kwh) == len(load_kwh)):
        raise ValueError("starts, prices, pv_kwh and load_kwh must have the same length")
    return [Slot(*row) for row in zip(starts, prices, pv_kwh, load_kwh)]

"""The things the planner works with: battery, hours and the finished plan."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Sequence

# The three things the battery can do in an hour.
NORMAL = "N"  # powers the house and stores solar surplus
SOLAR_ONLY = "S"  # only solar surplus charges it, it is not discharged
CHARGE = "C"  # additionally charges from the grid

MODE_NAMES = {NORMAL: "Normal", SOLAR_ONLY: "Solar only", CHARGE: "Grid charge"}

ONE_HOUR = timedelta(hours=1)
HALF_HOUR = timedelta(minutes=30)  # the length of one planning slot in Home Assistant


@dataclass(frozen=True)
class BatteryParams:
    """Your battery and your prices. The real values come from the HA settings."""

    capacity_kwh: float = 11.2
    max_charge_kw: float = 6.0
    max_discharge_kw: float = 6.0
    #: 0.90 means: of 10 kWh put in, 9 kWh come out again
    round_trip_efficiency: float = 0.90
    #: This much always stays in the battery (e.g. for power cuts)
    reserve_kwh: float = 0.0
    #: The battery is never charged above this (kWh). None = up to the capacity.
    #: A full battery ages faster, so you may want to stop at 90 or 95 %.
    max_soc_kwh: float | None = None
    #: Battery wear, counted for every kWh charged from the grid (EUR)
    wear_cost_per_kwh: float = 0.02
    #: What you get for every kWh of solar power sent to the grid (EUR)
    feed_in_tariff: float = 0.08
    #: Plans that gain less than this are not worth it (EUR)
    min_saving_eur: float = 0.05

    @property
    def ceiling_kwh(self) -> float:
        """Up to here the battery is charged."""
        if self.max_soc_kwh is None:
            return self.capacity_kwh
        return min(self.max_soc_kwh, self.capacity_kwh)

    @property
    def one_way_efficiency(self) -> float:
        """The loss is split evenly between charging and discharging."""
        return math.sqrt(self.round_trip_efficiency)


@dataclass(frozen=True)
class Slot:
    """What we expect for one slot (one hour, or half an hour in Home Assistant)."""

    start: datetime
    price: float  # EUR per kWh bought from the grid
    pv_kwh: float  # solar generation
    load_kwh: float  # house consumption
    hours: float = 1.0  # length of the slot, shorter for the one that is already running


@dataclass(frozen=True)
class PlanSlot:
    """What the plan says for one hour."""

    start: datetime
    mode: str  # NORMAL, SOLAR_ONLY or CHARGE
    grid_charge_kwh: float  # bought from the grid to charge the battery
    soc_start_kwh: float  # battery content at the start of the hour
    soc_end_kwh: float  # battery content at the end of the hour
    price: float
    pv_kwh: float
    load_kwh: float
    cost_eur: float  # negative = you earned money
    solar_sold_kwh: float = 0.0  # solar power the battery did not take
    hours: float = 1.0


@dataclass
class Plan:
    """The result: one decision per hour, plus what it is expected to gain."""

    slots: list[PlanSlot]
    baseline_cost_eur: float  # cost if the battery just stayed in normal mode
    plan_cost_eur: float  # cost when following the plan
    saving_eur: float  # advantage of the plan, incl. energy left in the battery
    active: bool  # False = "just stay in normal mode"
    end_value_per_kwh: float  # what a kWh left in the battery at the end is worth
    explanation: str = ""
    reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def slot_length(self) -> timedelta:
        """How long one entry of the plan lasts (the first one may be shorter)."""
        if len(self.slots) > 1:
            return self.slots[1].start - self.slots[0].start
        return ONE_HOUR

    @property
    def mode_string(self) -> str:
        """One letter per slot, e.g. 'NNSSCCNN'."""
        return "".join(s.mode for s in self.slots)

    @property
    def total_grid_charge_kwh(self) -> float:
        return sum(s.grid_charge_kwh for s in self.slots)

    def mode_at(self, when: datetime) -> str:
        """Mode of the slot containing ``when`` (normal if unknown)."""
        for s in self.slots:
            if s.start <= when < s.start + self.slot_length:
                return s.mode
        return NORMAL

    def day_string(self, day: date, tz: tzinfo | None = None) -> str:
        """48 characters (one per half hour) for one day ('-' = not part of the plan)."""
        chars = ["-"] * 48
        cells = max(1, round(self.slot_length / HALF_HOUR))  # an hourly slot covers two
        for s in self.slots:
            local = s.start.astimezone(tz) if tz else s.start
            if local.date() == day:
                first = local.hour * 2 + local.minute // 30
                for cell in range(first, min(first + cells, 48)):
                    chars[cell] = s.mode
        return "".join(chars)


def build_slots(
    starts: Sequence[datetime],
    prices: Sequence[float],
    pv_kwh: Sequence[float],
    load_kwh: Sequence[float],
) -> list[Slot]:
    """Build hours from four lists of equal length."""
    if not (len(starts) == len(prices) == len(pv_kwh) == len(load_kwh)):
        raise ValueError("starts, prices, pv_kwh and load_kwh must have the same length")
    return [Slot(*row) for row in zip(starts, prices, pv_kwh, load_kwh)]

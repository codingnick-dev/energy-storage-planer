"""SG Ready: should the heat pump be told "power is cheap or free right now"?

Two situations count:

* the plan charges the battery from the grid: the cheapest hours
* solar power is left over that the battery cannot take (usually: it is full)

Once on, the signal stays on for a minimum time, so a passing cloud does not
switch the heat pump off and on again.

This only computes a signal. Nothing is switched here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .models import CHARGE, PlanSlot

GRID_CHARGE = "grid_charge"
SOLAR_SURPLUS = "solar_surplus"
MIN_RUNTIME = "min_runtime"


@dataclass(frozen=True)
class SgReady:
    on: bool = False
    since: datetime | None = None  # when it was switched on
    reason: str | None = None


def reason_for(slot: PlanSlot, surplus_kw: float) -> str | None:
    """Why SG Ready should be on in this hour, or None."""
    if slot.mode == CHARGE:
        return GRID_CHARGE
    left_over_kw = slot.solar_sold_kwh / slot.hours
    if left_over_kw > 0 and left_over_kw >= surplus_kw:
        return SOLAR_SURPLUS
    return None


def switch(previous: SgReady, reason: str | None, now: datetime, min_minutes: float) -> SgReady:
    """The new state, given what the current hour asks for."""
    if reason:
        return SgReady(True, previous.since if previous.on else now, reason)
    # One minute of slack: recalculations don't happen to the exact second.
    if previous.on and now - previous.since < timedelta(minutes=min_minutes - 1):
        return SgReady(True, previous.since, MIN_RUNTIME)
    return SgReady()

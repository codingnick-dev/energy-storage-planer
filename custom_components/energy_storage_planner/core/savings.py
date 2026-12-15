"""What did a day cost, and what would it have cost otherwise?

The same measured consumption, solar power and prices are played through four
times:

* none      no battery at all
* standard  plain self-consumption (simulated)
* planner   the battery follows the planner (simulated)
* real      what the E3DC actually did (measured grid power)

"saving" is the money saved compared to having no battery. Energy that is left
in the battery at the end of the day counts too.

The planner has its own "shadow battery": how full the battery would be if the
planner really controlled it. Without it, the planner would react to what the
E3DC did with the real battery.

"display" is how the E3DC portal appears to count its savings: the house
consumption at a fixed price, minus what was bought, minus the feed-in payment
that the solar power could have earned instead (checked against five days of
the portal's numbers). Energy left in the battery does not count there, so a
day with a lot of charging can be negative.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from .battery import step_hour
from .models import NORMAL, BatteryParams, Slot


@dataclass(frozen=True)
class MeasuredHour:
    start: datetime
    price: float  # EUR/kWh
    load_kwh: float
    pv_kwh: float
    grid_kwh: float  # positive = bought, negative = sold
    mode: str  # what the planner wanted, looking at its shadow battery
    grid_charge_kwh: float
    soc_kwh: float  # real battery content at the start of the hour
    shadow_soc_kwh: float  # the planner's battery at the start of the hour
    hours: float = 1.0  # 0.5 for a half-hour entry (the values above are for that part)


SCENARIOS = ("standard", "planner", "real")


def _simulate(hours, battery, soc_kwh, *, follow_planner):
    """(bought, sold) per hour and the battery content at the end."""
    flows = []
    for h in hours:
        result = step_hour(
            battery,
            Slot(h.start, h.price, h.pv_kwh, h.load_kwh, h.hours),
            soc_kwh,
            h.mode if follow_planner else NORMAL,
            h.grid_charge_kwh if follow_planner else 0.0,
        )
        soc_kwh = result.soc_end_kwh
        flows.append((result.bought_kwh, result.solar_sold_kwh))
    return flows, soc_kwh


def evaluate_day(
    hours: list[MeasuredHour], real_soc_end_kwh: float,
    battery: BatteryParams, reference_price: float,
) -> dict[str, float]:
    soc_start = hours[0].soc_kwh
    load_total = sum(h.load_kwh for h in hours)
    pv_total = sum(h.pv_kwh for h in hours)
    mean_price = sum(h.price * h.hours for h in hours) / sum(h.hours for h in hours)

    def bill(flows, soc_end, soc_start=soc_start):
        """Money for the day, corrected for what is now more (or less) stored."""
        cost = sum(b * h.price - s * battery.feed_in_tariff for h, (b, s) in zip(hours, flows))
        stored = (soc_end - soc_start) * battery.one_way_efficiency * mean_price
        return cost - stored

    def display(flows):
        paid = sum(b * h.price for h, (b, _) in zip(hours, flows))
        return load_total * reference_price - paid - pv_total * battery.feed_in_tariff

    none = [(max(h.load_kwh - h.pv_kwh, 0.0), max(h.pv_kwh - h.load_kwh, 0.0)) for h in hours]
    scenarios = {
        "standard": _simulate(hours, replace(battery, reserve_kwh=0.0), soc_start, follow_planner=False),
        "planner": _simulate(hours, battery, hours[0].shadow_soc_kwh, follow_planner=True),
        "real": ([(max(h.grid_kwh, 0.0), max(-h.grid_kwh, 0.0)) for h in hours], real_soc_end_kwh),
    }
    cost_none = bill(none, soc_start)
    # No battery and a fixed tariff instead of hourly prices.
    cost_fixed = sum(b * reference_price - s * battery.feed_in_tariff for b, s in none)
    result = {"hours": sum(h.hours for h in hours), "cost_none": cost_none, "cost_fixed": cost_fixed}
    for name in SCENARIOS:
        flows, soc_end = scenarios[name]
        start = hours[0].shadow_soc_kwh if name == "planner" else soc_start
        result[f"saving_{name}"] = cost_none - bill(flows, soc_end, start)
        result[f"display_{name}"] = display(flows)
    return result


def add_up(days: list[dict]) -> dict[str, float]:
    keys = [k for k in days[0] if k != "date"] if days else []
    return {k: round(sum(d[k] for d in days), 2) for k in keys}

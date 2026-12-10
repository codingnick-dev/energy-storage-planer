"""Turn a plan into a sentence a person can read."""

from __future__ import annotations

from datetime import date, datetime, tzinfo
from itertools import groupby

from .models import CHARGE, NORMAL, ONE_HOUR, SOLAR_ONLY, Plan, PlanSlot


def explain(plan: Plan, tz: tzinfo | None = None) -> str:
    """Short English explanation of what the plan does and why."""
    if not plan.slots:
        return "No planning horizon."

    # With nothing else planned, the only special thing may be the reserve.
    reserve_note = (
        " The battery is at its reserve, so it is not discharged for now."
        if not plan.active and plan.slots[0].mode == SOLAR_ONLY
        else ""
    )

    if plan.reason == "saving_too_small":
        return (
            "Normal mode: the best plan "
            f"({plan.extra.get('rejected_mode_string', '')}) would only save "
            f"{plan.extra.get('rejected_saving_eur', 0):.2f} EUR, "
            "which is below the minimum saving." + reserve_note
        )

    if not plan.active:
        prices = [s.price for s in plan.slots]
        return (
            "Normal mode: grid charging is not worthwhile in the planning period "
            f"(price range {min(prices) * 100:.1f}-{max(prices) * 100:.1f} ct/kWh, "
            "nothing is left after losses and wear)." + reserve_note
        )

    first_day = _local(plan.slots[0].start, tz).date()
    sentences = [
        _describe_block(list(block), first_day, tz)
        # groupby collects neighbouring hours that have the same mode
        for mode, block in groupby(plan.slots, key=lambda s: s.mode)
        if mode != NORMAL
    ]
    return (
        "; ".join(sentences)
        + f". Expected advantage over normal mode: {plan.saving_eur:.2f} EUR."
    )


def _describe_block(block: list[PlanSlot], first_day: date, tz: tzinfo | None) -> str:
    """E.g. 'Grid charge tomorrow 04:00-06:00: 6.3 kWh at avg 36.3 ct/kWh'."""
    start = _local(block[0].start, tz)
    end = _local(block[-1].start + ONE_HOUR, tz)
    span = f"{_day_prefix(start, first_day)}{start:%H:%M}-{end:%H:%M}"

    if block[0].mode != CHARGE:
        return f"Solar only {span} (battery not discharged)"

    kwh = sum(s.grid_charge_kwh for s in block)
    average_price = sum(s.price * s.grid_charge_kwh for s in block) / kwh
    return f"Grid charge {span}: {kwh:.1f} kWh at avg {average_price * 100:.1f} ct/kWh"


def _day_prefix(when: datetime, first_day: date) -> str:
    days_ahead = (when.date() - first_day).days
    if days_ahead == 0:
        return ""
    if days_ahead == 1:
        return "tomorrow "
    return when.strftime("%d.%m. ")


def _local(when: datetime, tz: tzinfo | None) -> datetime:
    return when.astimezone(tz) if tz else when

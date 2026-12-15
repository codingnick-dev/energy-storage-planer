"""The plan as it looked at the start of the day.

The planner changes its plan during the day. To compare "what was planned"
with "what really happened", the first plan of each day is kept unchanged.
"""

from __future__ import annotations

from datetime import datetime

from .models import Plan
from .sg_ready import reason_for


def snapshot(plan: Plan, now: datetime, surplus_kw: float) -> dict:
    """Today's hours of this plan, as plain data that can be saved."""
    today = now.date()
    return {
        "date": today.isoformat(),
        "made": now.isoformat(),
        "hours": [
            {
                "start": s.start.isoformat(),
                "mode": s.mode,
                "grid_charge_kwh": round(s.grid_charge_kwh, 2),
                "soc_end_kwh": round(s.soc_end_kwh, 2),
                "sg_ready": reason_for(s, surplus_kw) is not None,
                "minutes": round(plan.slot_length.total_seconds() / 60),
            }
            for s in plan.slots
            if s.start.date() == today
        ],
    }


def hour_of(day_plan: dict, now: datetime) -> dict | None:
    """What the day plan said for the running slot (older plans have hourly slots)."""
    for hour in day_plan["hours"]:
        passed = (now - datetime.fromisoformat(hour["start"])).total_seconds()
        if 0 <= passed < hour.get("minutes", 60) * 60:
            return hour
    return None

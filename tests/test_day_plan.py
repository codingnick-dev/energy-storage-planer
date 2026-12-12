import json
from datetime import datetime, timedelta, timezone

from core.day_plan import hour_of, snapshot
from core.planner import BatteryParams, Slot, plan_battery

T0 = datetime(2026, 12, 12, 0, tzinfo=timezone.utc)


def test_keeps_todays_hours_as_plain_data():
    slots = [Slot(T0 + timedelta(hours=i), 0.10 if i == 0 else 0.50, 0.0, 1.0) for i in range(30)]
    saved = snapshot(plan_battery(slots, 0.0, BatteryParams()), T0, 1.0)
    saved = json.loads(json.dumps(saved))  # survives saving and loading

    assert saved["date"] == "2026-12-12"
    assert len(saved["hours"]) == 24  # tomorrow is not part of today
    first = hour_of(saved, T0 + timedelta(minutes=30))
    assert first["mode"] == "C" and first["sg_ready"]
    assert hour_of(saved, T0 + timedelta(hours=25)) is None

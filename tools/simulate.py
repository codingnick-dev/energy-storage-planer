#!/usr/bin/env python3
"""Try the planner without Home Assistant.

    python tools/simulate.py                 # example scenario
    python tools/simulate.py --soc 20 --wear 5 --min-saving 0.2

Edit the scenario below or the parameters and see what the planner does.
"""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "energy_storage_planner"))
from core.planner import BatteryParams, Slot, plan_battery  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--soc", type=float, default=15, help="state of charge in %%")
ap.add_argument("--wear", type=float, default=2.0, help="ct per kWh charged")
ap.add_argument("--min-saving", type=float, default=0.05, help="minimum saving in EUR")
ap.add_argument("--efficiency", type=float, default=90, help="charge+discharge efficiency in %%")
a = ap.parse_args()

# Example: start 18:00, evening peak, price dip 03-06, little PV tomorrow
start = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
price_ct = [34, 36, 35, 31, 27, 24, 22, 20, 19, 18, 18, 19, 22, 26, 30, 32, 31, 29, 28, 27, 29, 33, 36, 35,
            33, 31, 30, 29, 28, 27, 28, 29, 30, 31, 33, 35]
pv = [0] * 14 + [0.1, 0.4, 0.8, 1.0, 0.9, 0.5, 0.2, 0.0] + [0] * 14
load = [0.9, 1.1, 0.8, 0.6, 0.5, 0.4, 0.3, 0.3, 0.3, 0.3, 0.3, 0.4, 0.6, 0.7, 0.6, 0.5, 0.5, 0.6,
        0.5, 0.5, 0.5, 0.6, 0.9, 1.1, 0.9, 0.7, 0.6, 0.6, 0.5, 0.5, 0.5, 0.6, 0.6, 0.7, 0.9, 1.0]
slots = [Slot(start + timedelta(hours=i), price_ct[i] / 100, pv[i], load[i]) for i in range(36)]

p = BatteryParams(round_trip_efficiency=a.efficiency / 100, wear_cost_per_kwh=a.wear / 100,
                  min_saving_eur=a.min_saving)
plan = plan_battery(slots, a.soc / 100 * p.capacity_kwh, p)

print(f"{'Time':>5} {'ct':>5} {'PV':>5} {'Load':>5} {'Mode':>5} {'Grid chg':>9} {'SoC kWh':>8}")
for s in plan.slots:
    print(f"{s.start:%H:%M} {s.price*100:5.1f} {s.pv_kwh:5.2f} {s.load_kwh:5.2f} {s.mode:>5} "
          f"{s.grid_charge_kwh:9.2f} {s.soc_end_kwh:8.2f}")
print()
print(plan.explanation)
e = plan.extra
if "plan_end_soc_kwh" in e and plan.active:
    cost_gain = plan.baseline_cost_eur - plan.plan_cost_eur
    extra_kwh = e["plan_end_soc_kwh"] - e["baseline_end_soc_kwh"]
    print()
    print("How the advantage is composed:")
    print(f"  Cost normal mode     {plan.baseline_cost_eur:6.2f} EUR   (battery at end: {e['baseline_end_soc_kwh']:.1f} kWh)")
    print(f"  Cost plan            {plan.plan_cost_eur:6.2f} EUR   (battery at end: {e['plan_end_soc_kwh']:.1f} kWh)")
    print(f"  = cash saved         {cost_gain:6.2f} EUR")
    print(f"  + {extra_kwh:.1f} kWh more in the battery at the end, valued at {plan.end_value_per_kwh*100:.1f} ct/kWh = {extra_kwh*plan.end_value_per_kwh:.2f} EUR")
    print(f"  = total advantage    {plan.saving_eur:6.2f} EUR")
else:
    print(f"Plan cost {plan.plan_cost_eur:.2f} EUR, normal mode {plan.baseline_cost_eur:.2f} EUR")

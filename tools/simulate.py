#!/usr/bin/env python3
"""Planer ohne Home Assistant ausprobieren.

    python tools/simulate.py                 # Beispiel-Szenario
    python tools/simulate.py --soc 20 --verschleiss 5 --mindest 0.2

Aendere unten SZENARIO oder die Parameter und schau, was der Planer macht.
"""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "speicher_planer"))
from core.planner import BatteryParams, Slot, plan_battery  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--soc", type=float, default=15, help="Ladestand in %%")
ap.add_argument("--verschleiss", type=float, default=2.0, help="ct je geladener kWh")
ap.add_argument("--mindest", type=float, default=0.05, help="Mindestersparnis EUR")
ap.add_argument("--wirkungsgrad", type=float, default=90, help="Laden+Entladen in %%")
a = ap.parse_args()

# Beispiel: Start 18:00, Abendspitze, Preistief 03-06 Uhr, wenig PV morgen
start = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
preis_ct = [34, 36, 35, 31, 27, 24, 22, 20, 19, 18, 18, 19, 22, 26, 30, 32, 31, 29, 28, 27, 29, 33, 36, 35,
            33, 31, 30, 29, 28, 27, 28, 29, 30, 31, 33, 35]
pv = [0] * 14 + [0.1, 0.4, 0.8, 1.0, 0.9, 0.5, 0.2, 0.0] + [0] * 14
last = [0.9, 1.1, 0.8, 0.6, 0.5, 0.4, 0.3, 0.3, 0.3, 0.3, 0.3, 0.4, 0.6, 0.7, 0.6, 0.5, 0.5, 0.6,
        0.5, 0.5, 0.5, 0.6, 0.9, 1.1, 0.9, 0.7, 0.6, 0.6, 0.5, 0.5, 0.5, 0.6, 0.6, 0.7, 0.9, 1.0]
slots = [Slot(start + timedelta(hours=i), preis_ct[i] / 100, pv[i], last[i]) for i in range(36)]

p = BatteryParams(round_trip_efficiency=a.wirkungsgrad / 100, wear_cost_per_kwh=a.verschleiss / 100,
                  min_saving_eur=a.mindest)
plan = plan_battery(slots, a.soc / 100 * p.capacity_kwh, p)

print(f"{'Zeit':>5} {'ct':>5} {'PV':>5} {'Last':>5} {'Modus':>5} {'Netz-lade':>9} {'SoC kWh':>8}")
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
    print("So setzt sich der Vorteil zusammen:")
    print(f"  Kosten Normalbetrieb {plan.baseline_cost_eur:6.2f} EUR   (Speicher am Ende: {e['baseline_end_soc_kwh']:.1f} kWh)")
    print(f"  Kosten Plan          {plan.plan_cost_eur:6.2f} EUR   (Speicher am Ende: {e['plan_end_soc_kwh']:.1f} kWh)")
    print(f"  = bar gespart        {cost_gain:6.2f} EUR")
    print(f"  + {extra_kwh:.1f} kWh mehr im Speicher am Ende, bewertet mit {plan.end_value_per_kwh*100:.1f} ct/kWh = {extra_kwh*plan.end_value_per_kwh:.2f} EUR")
    print(f"  = Vorteil gesamt     {plan.saving_eur:6.2f} EUR")
else:
    print(f"Kosten Plan {plan.plan_cost_eur:.2f} EUR, Normalbetrieb {plan.baseline_cost_eur:.2f} EUR")

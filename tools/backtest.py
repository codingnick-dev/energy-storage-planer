#!/usr/bin/env python3
"""Before/after comparison of the planner on real days.

    npm run backtest                         # this version of the planner
    npm run backtest -- --core ../old/custom_components/energy_storage_planner

The days in tools/data/backtest_days.txt were really lived: prices, house
consumption and solar power per half hour. The planner "lives them again" with a
battery, every half hour (or hour) it plans ahead and does the first step.
It knows the coming prices, solar power and consumption exactly, so this measures
the LOGIC of the planner, not how good the forecasts are.

To compare an algorithm change, run it once on the old code (a copy of an older
commit, see ``git worktree add``) and once on the new code with ``--core``.
"""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--core", default=str(ROOT / "custom_components" / "energy_storage_planner"),
                help="folder that contains the 'core' package to test")
ap.add_argument("--data", default=str(ROOT / "tools" / "data" / "backtest_days.txt"))
ap.add_argument("--horizon", type=int, default=36, help="hours planned ahead")
ap.add_argument("--soc-step", type=float, default=0.025, help="0.1 is much faster but less exact")
ap.add_argument("--feed-in", type=float, default=7.5, help="ct per kWh")
ap.add_argument("--wear", type=float, default=2.0,
                help="wear in ct per kWh that the PLANNER assumes; the bill always counts 2 ct")
ap.add_argument("--variants", default="hourly,half", help="hourly, half or both")
a = ap.parse_args()

sys.path.insert(0, a.core)
from core.battery import step_hour  # noqa: E402
from core.models import NORMAL, BatteryParams, Slot  # noqa: E402
from core.planner import plan_battery  # noqa: E402

BATTERY = BatteryParams(capacity_kwh=11.2, max_charge_kw=6.0, max_discharge_kw=6.0,
                        round_trip_efficiency=0.9, reserve_kwh=0.0, wear_cost_per_kwh=0.02,
                        feed_in_tariff=a.feed_in / 100)
PLANNER_BATTERY = BatteryParams(**{**BATTERY.__dict__, "wear_cost_per_kwh": a.wear / 100})
START = datetime(2026, 12, 9, 23, tzinfo=timezone.utc)
HALF = timedelta(minutes=30)


def load_days():
    text = Path(a.data).read_text().splitlines()
    soc0 = next(float(x.split(":")[1]) for x in text if x.startswith("# soc_start_pct"))
    entries = ";".join(x for x in text if not x.startswith("#")).replace(";;", ";").strip(";")
    rows = [tuple(int(v) for v in e.split(",")) for e in entries.split(";")]
    # price EUR/kWh, house kWh, solar kWh per half hour
    return soc0, [(p / 1e4, l / 1000, v / 1000) for p, l, v in rows]


def horizon_slots(truth, i, step):
    """The coming slots from half hour ``i`` on, as the planner sees them."""
    end = min(len(truth), i + a.horizon * 2)
    if step == 1:
        return [Slot(START + k * HALF, truth[k][0], truth[k][2], truth[k][1], 0.5)
                for k in range(i, end)]
    slots = []
    for k in range(i, end - 1, 2):  # whole hours only
        (p1, l1, v1), (p2, l2, v2) = truth[k], truth[k + 1]
        slots.append(Slot(START + k * HALF, (p1 + p2) / 2, v1 + v2, l1 + l2, 1.0))
    return slots


def run(truth, soc_pct, variant):
    """Live the days. Returns the cost of every half hour and the final battery content."""
    step = 1 if variant == "half" else 2
    soc = BATTERY.capacity_kwh * soc_pct / 100
    costs, socs, n = [], [], len(truth)
    i = 0
    while i < n:
        slots = horizon_slots(truth, i, step)
        # the last (odd) half hour of the data is simply run in normal mode
        if len(slots) >= 2 and (step == 1 or i + 1 < n):
            plan = plan_battery(slots, soc, PLANNER_BATTERY, soc_step=a.soc_step,
                                g_step=0.25 if variant == "half" else 0.5)
            mode, charge = plan.slots[0].mode, plan.slots[0].grid_charge_kwh
        else:
            mode, charge = NORMAL, 0.0
        for k in range(i, min(i + step, n)):
            share = charge / step
            outcome = step_hour(BATTERY, Slot(START + k * HALF, truth[k][0], truth[k][2],
                                              truth[k][1], 0.5), soc, mode, share)
            soc = outcome.soc_end_kwh
            costs.append(outcome.cost_eur)
            socs.append(soc)
        i += step
    return costs, socs


def main():
    soc_pct, truth = load_days()
    prices = [t[0] for t in truth]
    mean_price = sum(prices) / len(prices)
    soc_start = BATTERY.capacity_kwh * soc_pct / 100
    value = BATTERY.one_way_efficiency * mean_price  # worth of 1 kWh left in the battery

    results = {}
    names = ["standard"] + a.variants.split(",")
    for name in names:
        print(f"... {name}", file=sys.stderr, flush=True)
        results[name] = run(truth, soc_pct, "hourly" if name == "standard" else name) \
            if name != "standard" else run_standard(truth, soc_pct)

    days = sorted({(START + k * HALF).astimezone(timezone(timedelta(hours=1))).date()
                   for k in range(len(truth))})
    print(f"\nBacktest: {len(truth) / 48:.1f} days, planner with exact forecasts, "
          f"feed-in {a.feed_in} ct, planner wear {a.wear} ct, horizon {a.horizon} h\n")
    print("| Tag | " + " | ".join(names) + " |")
    print("|:--|" + "--:|" * len(names))
    for day in days:
        cells = []
        for name in names:
            costs = results[name][0]
            total = sum(c for k, c in enumerate(costs)
                        if (START + k * HALF).astimezone(timezone(timedelta(hours=1))).date() == day)
            cells.append(f"{total:.2f}")
        print(f"| {day:%d.%m.} | " + " | ".join(cells) + " |")
    print("\nCost in EUR per day (lower is better). The planner does not see beyond the "
          "end of the data, so only the time until"
          f" {a.horizon} hours before the end counts for the result:")

    cut = len(truth) - a.horizon * 2
    print("\n| | " + " | ".join(names) + " |")
    print("|:--|" + "--:|" * len(names))
    adjusted = {}
    for name in names:
        costs, socs = results[name]
        adjusted[name] = sum(costs[:cut]) - (socs[cut - 1] - soc_start) * value
    print(f"| Cost of {cut / 48:.1f} days, battery content at the end counted | "
          + " | ".join(f"{adjusted[n]:.2f}" for n in names) + " |")
    print("| Saving compared with standard | "
          + " | ".join(f"{adjusted['standard'] - adjusted[n]:.2f}" for n in names) + " |")


def run_standard(truth, soc_pct):
    soc = BATTERY.capacity_kwh * soc_pct / 100
    costs, socs = [], []
    for k, (p, load, pv) in enumerate(truth):
        outcome = step_hour(BATTERY, Slot(START + k * HALF, p, pv, load, 0.5), soc, NORMAL)
        soc = outcome.soc_end_kwh
        costs.append(outcome.cost_eur)
        socs.append(soc)
    return costs, socs


if __name__ == "__main__":
    main()

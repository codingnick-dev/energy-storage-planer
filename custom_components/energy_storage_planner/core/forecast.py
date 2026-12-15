"""Bring raw data (prices, PV forecast) onto a uniform hourly grid."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Mapping


def hour_key(dt: datetime) -> int:
    """Hours since 1970 (UTC). Independent of time zone and daylight saving."""
    return int(dt.timestamp() // 3600)


def aggregate_hourly_mean(points: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """Average values of any resolution (e.g. 15-minute prices) per hour."""
    acc: dict[int, list[float]] = defaultdict(list)
    for dt, v in points:
        if v is None:
            continue
        acc[hour_key(dt)].append(float(v))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def slot_key(dt: datetime) -> int:
    """Half hours since 1970 (UTC). Even numbers are the full hours."""
    return int(dt.timestamp() // 1800)


def aggregate_half_hourly_mean(points: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """Average values of any resolution per half hour (key = slot_key).

    If prices come per hour only, the second half hour gets the price of the first.
    """
    acc: dict[int, list[float]] = defaultdict(list)
    for dt, v in points:
        if v is not None:
            acc[slot_key(dt)].append(float(v))
    out = {k: sum(v) / len(v) for k, v in acc.items()}
    for k in list(out):
        if k % 2 == 0 and k + 1 not in out:
            out[k + 1] = out[k]
    return out


def aggregate_hourly_sum(points: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """Sum energy values per hour (e.g. PV in Wh per 15 minutes)."""
    acc: dict[int, float] = defaultdict(float)
    for dt, v in points:
        if v is None:
            continue
        acc[hour_key(dt)] += float(v)
    return dict(acc)


def parse_wh_period(mapping: Mapping[str, float]) -> list[tuple[datetime, float]]:
    """Read the ``wh_period`` attribute (Forecast.Solar / Open-Meteo Solar Forecast).

    Keys are ISO timestamps, values are Wh per period.
    """
    out: list[tuple[datetime, float]] = []
    for k, v in mapping.items():
        try:
            dt = datetime.fromisoformat(str(k))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        out.append((dt, float(v)))
    return out


# --------------------------------------------------------------------------- #
# Fallback: spread a daily PV energy value over the hours
# --------------------------------------------------------------------------- #
def day_length_hours(latitude_deg: float, day_of_year: int) -> float:
    """Astronomical day length in hours (simple approximation)."""
    decl = math.radians(23.44) * math.sin(2 * math.pi * (day_of_year - 81) / 365)
    lat = math.radians(latitude_deg)
    x = -math.tan(lat) * math.tan(decl)
    x = max(-1.0, min(1.0, x))
    return 24 / math.pi * math.acos(x)


def bell_weights(solar_noon: float, day_length: float) -> list[float]:
    """24 weights (sum 1) with a sine bell between sunrise and sunset."""
    rise = solar_noon - day_length / 2
    sset = solar_noon + day_length / 2
    w = []
    for h in range(24):
        mid = h + 0.5
        if rise <= mid <= sset and sset > rise:
            w.append(math.sin(math.pi * (mid - rise) / (sset - rise)))
        else:
            w.append(0.0)
    total = sum(w)
    if total <= 0:
        return [0.0] * 24
    return [x / total for x in w]


def distribute_daily(total_kwh: float, solar_noon: float, day_length: float) -> list[float]:
    """Spread a daily PV energy (kWh) over 24 local hours."""
    return [total_kwh * w for w in bell_weights(solar_noon, day_length)]

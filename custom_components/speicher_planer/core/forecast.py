"""Rohdaten (Preise, PV-Prognose) auf ein einheitliches Stundenraster bringen."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Mapping


def hour_key(dt: datetime) -> int:
    """Stunden seit 1970 (UTC). Unabhaengig von Zeitzone und Sommerzeit."""
    return int(dt.timestamp() // 3600)


def aggregate_hourly_mean(points: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """Mittelt beliebig fein aufgeloeste Werte (z. B. 15-Minuten-Preise) je Stunde."""
    acc: dict[int, list[float]] = defaultdict(list)
    for dt, v in points:
        if v is None:
            continue
        acc[hour_key(dt)].append(float(v))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def aggregate_hourly_sum(points: Iterable[tuple[datetime, float]]) -> dict[int, float]:
    """Summiert Energiewerte je Stunde (z. B. PV in Wh je 15 Minuten)."""
    acc: dict[int, float] = defaultdict(float)
    for dt, v in points:
        if v is None:
            continue
        acc[hour_key(dt)] += float(v)
    return dict(acc)


def parse_wh_period(mapping: Mapping[str, float]) -> list[tuple[datetime, float]]:
    """Liest das Attribut ``wh_period`` (Forecast.Solar / Open-Meteo Solar Forecast).

    Schluessel sind ISO-Zeitstempel, Werte Wh je Zeitraum.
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
# Fallback: PV-Tagesenergie ohne Stundenwerte auf Stunden verteilen
# --------------------------------------------------------------------------- #
def day_length_hours(latitude_deg: float, day_of_year: int) -> float:
    """Astronomische Tageslaenge in Stunden (einfache Naeherung)."""
    decl = math.radians(23.44) * math.sin(2 * math.pi * (day_of_year - 81) / 365)
    lat = math.radians(latitude_deg)
    x = -math.tan(lat) * math.tan(decl)
    x = max(-1.0, min(1.0, x))
    return 24 / math.pi * math.acos(x)


def bell_weights(solar_noon: float, day_length: float) -> list[float]:
    """24 Gewichte (Summe 1) mit Sinus-Glocke zwischen Sonnenauf- und -untergang."""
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
    """Verteilt eine Tages-PV-Energie (kWh) auf 24 lokale Stunden."""
    return [total_kwh * w for w in bell_weights(solar_noon, day_length)]

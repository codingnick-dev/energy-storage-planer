"""Verbrauchsprofil: erwarteter Hausverbrauch je Wochentag und Stunde.

Statt vieler Hilfssensoren wird einfach die Statistik-Historie (Stundenwerte)
von Home Assistant ausgewertet und je (Wochentag, Stunde) der Median gebildet.
Der Median ist robust gegen Ausreisser (Backofen, Waschmaschine, Urlaub).

Faellt fuer eine Kombination zu wenig Historie an, wird schrittweise
vergroebert:  (Wochentag, Stunde) -> (Werktag/Wochenende, Stunde) -> Stunde -> Gesamtmedian.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable


@dataclass
class LoadProfile:
    by_weekday_hour: dict[tuple[int, int], float] = field(default_factory=dict)
    by_daytype_hour: dict[tuple[bool, int], float] = field(default_factory=dict)
    by_hour: dict[int, float] = field(default_factory=dict)
    overall: float = 0.4
    sample_count: int = 0

    def expected(self, local_dt: datetime) -> float:
        """Erwarteter Verbrauch (kWh) in der Stunde, die um ``local_dt`` beginnt."""
        h = local_dt.hour
        wd = local_dt.weekday()
        v = self.by_weekday_hour.get((wd, h))
        if v is not None:
            return v
        v = self.by_daytype_hour.get((wd >= 5, h))
        if v is not None:
            return v
        v = self.by_hour.get(h)
        if v is not None:
            return v
        return self.overall

    def source(self, local_dt: datetime) -> str:
        """Welche Genauigkeitsstufe wurde benutzt? (fuer Diagnose/Tests)"""
        h, wd = local_dt.hour, local_dt.weekday()
        if (wd, h) in self.by_weekday_hour:
            return "weekday_hour"
        if (wd >= 5, h) in self.by_daytype_hour:
            return "daytype_hour"
        if h in self.by_hour:
            return "hour"
        return "overall"


def build_load_profile(
    samples: Iterable[tuple[datetime, float]],
    *,
    min_samples: int = 3,
    default_kwh_per_hour: float = 0.4,
) -> LoadProfile:
    """Baut das Profil aus (lokale Stundenstartzeit, kWh)-Paaren.

    Negative oder fehlende Werte werden ignoriert.
    """
    wh: dict[tuple[int, int], list[float]] = defaultdict(list)
    dh: dict[tuple[bool, int], list[float]] = defaultdict(list)
    hh: dict[int, list[float]] = defaultdict(list)
    allv: list[float] = []

    for dt, kwh in samples:
        if kwh is None or kwh < 0 or kwh != kwh:  # None, negativ, NaN
            continue
        wd, h = dt.weekday(), dt.hour
        wh[(wd, h)].append(kwh)
        dh[(wd >= 5, h)].append(kwh)
        hh[h].append(kwh)
        allv.append(kwh)

    prof = LoadProfile(overall=default_kwh_per_hour, sample_count=len(allv))
    if allv:
        prof.overall = statistics.median(allv)
    prof.by_weekday_hour = {k: statistics.median(v) for k, v in wh.items() if len(v) >= min_samples}
    prof.by_daytype_hour = {k: statistics.median(v) for k, v in dh.items() if len(v) >= min_samples}
    prof.by_hour = {k: statistics.median(v) for k, v in hh.items() if len(v) >= min_samples}
    return prof

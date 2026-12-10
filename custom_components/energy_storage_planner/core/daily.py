"""How much will a whole day need?

The hourly profile (``profile.py``) knows the SHAPE of a day: more in the
morning, less at night. But single hours are jumpy (a heat pump runs in one
hour and not in the next), so adding up hourly medians tends to miss part of
the consumption. Daily totals are much steadier. So:

1. Estimate how many kWh the whole day will need.
2. Stretch (or shrink) the hourly values so that they add up to that amount.

If the outdoor temperature is known, the estimate follows it: from past days we
learn "each degree colder costs about X kWh more". Until there is enough data
for that, the typical (median) day is used.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from itertools import combinations
from typing import Iterable

from .profile import LoadProfile

# Days needed before we dare to say what a typical day looks like.
MIN_DAYS = 3
# Days, and temperature difference between them, needed to learn from temperature.
MIN_DAYS_FOR_TEMPERATURE = 5
MIN_TEMPERATURE_SPREAD = 3.0
# Never stretch or shrink the hourly values by more than this.
MIN_FACTOR, MAX_FACTOR = 0.5, 2.0


@dataclass(frozen=True)
class DailyModel:
    typical_kwh: float | None = None  # median day; None = not enough days yet
    days: int = 0
    # Set only if consumption clearly depends on temperature:
    kwh_per_degree: float | None = None  # negative: warmer day, less consumption
    kwh_at_zero: float = 0.0
    coldest: float = 0.0
    warmest: float = 0.0
    lowest_day_kwh: float = 0.0

    def expected(self, temperature: float | None = None) -> float | None:
        """Expected consumption of a day with this average temperature."""
        if self.kwh_per_degree is None or temperature is None:
            return self.typical_kwh
        # Don't guess far beyond temperatures we have actually seen.
        temperature = min(max(temperature, self.coldest - 5), self.warmest + 5)
        kwh = self.kwh_at_zero + self.kwh_per_degree * temperature
        # A warm day still needs power for everything that is not heating.
        return max(kwh, self.lowest_day_kwh * 0.7)


def daily_values(
    samples: Iterable[tuple[datetime, float]], *, total: bool, min_hours: int = 22
) -> dict[date, float]:
    """Turn hourly values into one value per day (sum or average).

    Days with too many missing hours (like today) are left out. A sum is
    scaled up to 24 hours, so a single missing hour does not distort it.
    """
    per_day: dict[date, list[float]] = defaultdict(list)
    for when, value in samples:
        per_day[when.date()].append(value)
    result = {}
    for day, values in per_day.items():
        if len(values) >= min_hours:
            average = sum(values) / len(values)
            result[day] = average * 24 if total else average
    return result


def build_daily_model(
    consumption: dict[date, float], temperature: dict[date, float] | None = None
) -> DailyModel:
    """Learn from past days: kWh per day, and optionally temperature per day."""
    if len(consumption) < MIN_DAYS:
        return DailyModel(days=len(consumption))
    typical = statistics.median(consumption.values())
    model = DailyModel(typical_kwh=typical, days=len(consumption))

    pairs = [(temperature[d], kwh) for d, kwh in consumption.items() if temperature and d in temperature]
    if len(pairs) < MIN_DAYS_FOR_TEMPERATURE:
        return model
    temps = [t for t, _ in pairs]
    if max(temps) - min(temps) < MIN_TEMPERATURE_SPREAD:
        return model

    # Fit a straight line that ignores outliers: take the median of the slopes
    # between every two days ("Theil-Sen").
    slopes = [
        (kwh_b - kwh_a) / (t_b - t_a)
        for (t_a, kwh_a), (t_b, kwh_b) in combinations(pairs, 2)
        if abs(t_b - t_a) >= 1
    ]
    if not slopes:
        return model
    slope = statistics.median(slopes)
    if slope >= 0:  # warmer days needing more power: not a heating pattern
        return model
    return DailyModel(
        typical_kwh=typical,
        days=len(consumption),
        kwh_per_degree=slope,
        kwh_at_zero=statistics.median(kwh - slope * t for t, kwh in pairs),
        coldest=min(temps),
        warmest=max(temps),
        lowest_day_kwh=min(kwh for _, kwh in pairs),
    )


def scale_factor(profile: LoadProfile, day: date, expected_day_kwh: float | None) -> float:
    """What to multiply the hourly values with, so they add up to the day."""
    if expected_day_kwh is None:
        return 1.0
    hourly_sum = sum(profile.expected(datetime.combine(day, time(h))) for h in range(24))
    if hourly_sum <= 0:
        return 1.0
    return min(max(expected_day_kwh / hourly_sum, MIN_FACTOR), MAX_FACTOR)

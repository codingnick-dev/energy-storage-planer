"""How much will a whole day need?

The hourly profile (``profile.py``) knows the SHAPE of a day: more in the
morning, less at night. But single hours are jumpy (a heat pump runs in one
hour and not in the next), so adding up hourly medians tends to miss part of
the consumption. Daily totals are much steadier. So:

1. Estimate how many kWh the whole day will need.
2. Stretch (or shrink) the hourly values so that they add up to that amount.

If the outdoor temperature is known, the estimate follows it. We look at the
past days whose temperature was closest to tomorrow's (a few colder, a few
warmer) and draw a straight line through just those. Consumption over
temperature is not one straight line (steep while heating, flat in summer),
but any small piece of it nearly is. Until there is enough data, the typical
(median) day is used.

The weekday plays no role here. It only shapes the hours (``profile.py``).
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
# How many colder and how many warmer days to look at.
NEIGHBOURS = 3
# Never stretch or shrink the hourly values by more than this.
MIN_FACTOR, MAX_FACTOR = 0.5, 2.0


@dataclass(frozen=True)
class DailyModel:
    typical_kwh: float | None = None  # median day; None = not enough days yet
    days: int = 0
    # Past days as (average temperature, kWh), coldest first.
    points: tuple[tuple[float, float], ...] = ()
    uses_temperature: bool = False

    def expected(self, temperature: float | None = None) -> float | None:
        """Expected consumption of a day with this average temperature."""
        if not self.uses_temperature or temperature is None:
            return self.typical_kwh
        coldest, warmest = self.points[0][0], self.points[-1][0]
        # Don't guess far beyond temperatures we have actually seen.
        temperature = min(max(temperature, coldest - 3), warmest + 3)

        near = _neighbours(self.points, temperature)
        # Warmer never means more heating, so the line must not go up.
        slope = min(_slope(near), 0.0)
        kwh = statistics.median(k - slope * t for t, k in near) + slope * temperature
        lowest = min(k for _, k in self.points)
        return max(kwh, lowest * 0.7)

    def curve(self, step: float = 0.5) -> list[tuple[float, float]]:
        """The estimate over the whole temperature range, for drawing it."""
        if not self.uses_temperature:
            return []
        t, end = self.points[0][0] - 3, self.points[-1][0] + 3
        result = []
        while t <= end:
            result.append((t, self.expected(t)))
            t += step
        return result


def _neighbours(points, temperature):
    """The closest days below and above this temperature."""
    colder = [p for p in points if p[0] <= temperature][-NEIGHBOURS:]
    warmer = [p for p in points if p[0] > temperature][:NEIGHBOURS]
    near = colder + warmer
    if len(near) < NEIGHBOURS + 1:  # at the cold or warm end
        near = sorted(points, key=lambda p: abs(p[0] - temperature))[: 2 * NEIGHBOURS]
    return near


def _slope(points) -> float:
    """kWh per degree: the median of the slopes between every two days.

    This way one odd day (guests, holiday) hardly matters ("Theil-Sen").
    Days less than 1 degree apart say nothing about the slope.
    """
    slopes = [
        (kwh_b - kwh_a) / (t_b - t_a)
        for (t_a, kwh_a), (t_b, kwh_b) in combinations(points, 2)
        if abs(t_b - t_a) >= 1
    ]
    return statistics.median(slopes) if slopes else 0.0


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
    points = tuple(sorted(
        (temperature[d], kwh) for d, kwh in consumption.items() if temperature and d in temperature
    ))
    if len(consumption) < MIN_DAYS:
        return DailyModel(days=len(consumption), points=points)
    return DailyModel(
        typical_kwh=statistics.median(consumption.values()),
        days=len(consumption),
        points=points,
        # Only if there is enough data, and colder days really needed more.
        uses_temperature=(
            len(points) >= MIN_DAYS_FOR_TEMPERATURE
            and points[-1][0] - points[0][0] >= MIN_TEMPERATURE_SPREAD
            and _slope(points) < 0
        ),
    )


def scale_factor(profile: LoadProfile, day: date, expected_day_kwh: float | None) -> float:
    """What to multiply the hourly values with, so they add up to the day."""
    if expected_day_kwh is None:
        return 1.0
    hourly_sum = sum(profile.expected(datetime.combine(day, time(h))) for h in range(24))
    if hourly_sum <= 0:
        return 1.0
    return min(max(expected_day_kwh / hourly_sum, MIN_FACTOR), MAX_FACTOR)

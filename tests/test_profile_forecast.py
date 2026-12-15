from datetime import datetime, timedelta, timezone

import pytest

from core.profile import build_load_profile
from core.forecast import (
    aggregate_hourly_mean, aggregate_hourly_sum, parse_wh_period, hour_key,
    bell_weights, distribute_daily, day_length_hours,
)

MON = datetime(2026, 11, 2, 0, 0)  # a Monday


def samples(weekday_offset_days, hour, values):
    return [(MON + timedelta(days=weekday_offset_days + 7 * i, hours=hour), v)
            for i, v in enumerate(values)]


def test_median_per_weekday_and_hour_ignores_outlier():
    s = samples(0, 18, [0.5, 0.6, 5.0, 0.55, 0.52])  # Mondays 18:00, one outlier
    prof = build_load_profile(s)
    assert prof.expected(MON + timedelta(hours=18)) == pytest.approx(0.55)


def test_fallback_levels():
    s = samples(0, 18, [0.5, 0.6, 0.7]) + samples(1, 18, [0.9, 1.0, 1.1])  # Mo + Di
    prof = build_load_profile(s)
    mon18 = MON + timedelta(hours=18)
    wed18 = MON + timedelta(days=2, hours=18)
    sat18 = MON + timedelta(days=5, hours=18)
    assert prof.source(mon18) == "weekday_hour"
    assert prof.source(wed18) == "daytype_hour"      # workday/hour
    assert prof.expected(wed18) == pytest.approx(0.8)  # Median(0.5..0.7,0.9..1.1)
    assert prof.source(sat18) == "hour"
    assert prof.source(MON + timedelta(hours=3)) == "overall"


def test_ignores_bad_values_and_empty():
    prof = build_load_profile([(MON, -1.0), (MON, float("nan")), (MON, None)], default_kwh_per_hour=0.33)
    assert prof.sample_count == 0
    assert prof.expected(MON) == 0.33


def test_aggregate_quarter_hour_prices_to_hourly_mean():
    t = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)
    pts = [(t + timedelta(minutes=15 * i), p) for i, p in enumerate([0.10, 0.20, 0.30, 0.40])]
    out = aggregate_hourly_mean(pts)
    assert out == {hour_key(t): pytest.approx(0.25)}


def test_wh_period_sum_and_parse():
    d = {"2026-12-09T10:00:00+00:00": 100, "2026-12-09T10:15:00+00:00": 150,
         "2026-12-09T11:00:00+00:00": 200, "broken": 5}
    out = aggregate_hourly_sum(parse_wh_period(d))
    t10 = hour_key(datetime(2026, 12, 9, 10, tzinfo=timezone.utc))
    assert out[t10] == 250 and out[t10 + 1] == 200 and len(out) == 2


def test_bell_distribution_sums_to_total_and_is_symmetric():
    dl = day_length_hours(50.5, 345)  # December: short
    assert 7 < dl < 9
    vals = distribute_daily(4.0, 12.5, dl)
    assert sum(vals) == pytest.approx(4.0)
    assert vals[3] == 0 and vals[22] == 0
    assert max(vals) in (vals[12], vals[13])


def test_summer_day_longer_than_winter():
    assert day_length_hours(50.5, 172) > 15 > 9 > day_length_hours(50.5, 355)
    assert sum(bell_weights(12.5, 0)) == 0


def test_half_hourly_prices_and_hourly_fallback():
    from core.forecast import aggregate_half_hourly_mean, slot_key

    t = datetime(2026, 12, 9, 10, tzinfo=timezone.utc)
    quarters = [(t + timedelta(minutes=15 * i), p) for i, p in enumerate([0.30, 0.32, 0.40, 0.44])]
    out = aggregate_half_hourly_mean(quarters)
    assert out[slot_key(t)] == pytest.approx(0.31)
    assert out[slot_key(t) + 1] == pytest.approx(0.42)
    hourly = aggregate_half_hourly_mean([(t, 0.5)])  # hourly prices: both halves get it
    assert hourly[slot_key(t)] == hourly[slot_key(t) + 1] == 0.5

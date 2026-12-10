from datetime import date, datetime, timedelta

import pytest

from core.daily import build_daily_model, daily_values, scale_factor
from core.profile import build_load_profile

D0 = date(2026, 12, 1)


def days(values):
    return {D0 + timedelta(days=i): v for i, v in enumerate(values)}


def test_incomplete_days_are_ignored_and_sums_scaled_to_24_hours():
    start = datetime(2026, 12, 1)
    samples = [(start + timedelta(hours=i), 2.0) for i in range(23)]  # one hour missing
    samples += [(start + timedelta(days=1, hours=i), 2.0) for i in range(10)]
    assert daily_values(samples, total=True) == {D0: pytest.approx(48.0)}
    assert daily_values(samples, total=False) == {D0: pytest.approx(2.0)}


def test_too_few_days_gives_no_estimate():
    assert build_daily_model(days([40, 50])).expected(0.0) is None


def test_median_day_without_temperature():
    assert build_daily_model(days([40, 45, 90])).expected() == 45


def test_colder_day_needs_more():
    temps = days([-4, -2, 0, 2, 5, 7])
    use = {d: 40 - 2 * t for d, t in temps.items()}
    model = build_daily_model(use, temps)
    assert model.expected(-3) == pytest.approx(46)
    assert model.expected(4) == pytest.approx(32)
    assert model.expected(None) == model.typical_kwh


def test_one_odd_day_does_not_bend_the_line():
    temps = days([-4, -2, 0, 2, 5, 7])
    use = {d: 40 - 2 * t for d, t in temps.items()}
    use[D0 + timedelta(days=2)] = 80  # guests
    assert build_daily_model(use, temps).expected(-3) == pytest.approx(46, abs=1.5)


@pytest.mark.parametrize("temps", [
    [1, 1.5, 2, 2, 1],  # all days about equally cold
    [-4, -2, 0, 2],  # not enough days
])
def test_falls_back_to_median_when_temperature_tells_nothing(temps):
    t = days(temps)
    model = build_daily_model(days([30, 35, 40, 45, 50][: len(temps)]), t)
    assert not model.uses_temperature


def test_warmer_needs_more_is_not_trusted():
    temps = days([-4, -2, 0, 2, 5])
    assert not build_daily_model(days([30, 35, 40, 45, 50]), temps).uses_temperature


def test_no_wild_guesses_far_outside_known_temperatures():
    temps = days([-4, -2, 0, 2, 5])
    model = build_daily_model({d: 40 - 2 * t for d, t in temps.items()}, temps)
    assert model.expected(30) == model.expected(10)
    assert model.expected(30) >= 0.7 * 30


def test_follows_a_bend_steep_when_cold_flat_when_warm():
    temps = days([-6, -3, 0, 3, 6, 9, 12, 15, 17, 19, 21, 23])
    model = build_daily_model({d: 20 + 2 * max(15 - t, 0) for d, t in temps.items()}, temps)
    assert model.expected(-1.5) == pytest.approx(53)  # steep part
    assert model.expected(20) == pytest.approx(20)  # flat part
    assert model.curve()[0][1] > model.curve()[-1][1]


def test_hourly_values_are_stretched_to_the_day():
    start = datetime(2026, 11, 1)
    profile = build_load_profile([(start + timedelta(hours=i), 1.5) for i in range(24 * 21)])
    assert scale_factor(profile, D0, 45.0) == pytest.approx(1.25)
    assert scale_factor(profile, D0, None) == 1.0
    assert scale_factor(profile, D0, 500.0) == 2.0

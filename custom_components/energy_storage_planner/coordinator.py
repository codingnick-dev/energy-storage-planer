"""Coordinator: gathers input data, calls the planner and holds the result.

IMPORTANT: this integration CONTROLS NOTHING. It only reads sensors and the
Tibber price action and exposes a plan as sensors ("showcase").
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CAPACITY, CONF_EFFICIENCY, CONF_FEED_IN, CONF_HISTORY_DAYS, CONF_HORIZON,
    CONF_INTERVAL, CONF_LOAD_ENTITY, CONF_MAX_POWER, CONF_MIN_SAVING,
    CONF_PV_TODAY_ENTITY, CONF_PV_TOMORROW_ENTITY, CONF_RESERVE, CONF_SG_MIN_MINUTES,
    CONF_SG_SURPLUS_KW, CONF_SOC_ENTITY,
    CONF_TEMPERATURE_ENTITY, CONF_WEAR, CONF_WEATHER_ENTITY, DEFAULTS, DOMAIN,
    PROFILE_REFRESH_HOURS,
)
from .core.daily import DailyModel, build_daily_model, daily_values, scale_factor
from .core.forecast import (
    aggregate_hourly_mean, aggregate_hourly_sum, day_length_hours, distribute_daily,
    hour_key, parse_wh_period,
)
from .core.planner import BatteryParams, Plan, Slot, plan_battery
from .core.profile import LoadProfile, build_load_profile
from .core.sg_ready import SgReady, reason_for, switch
from .core.day_plan import snapshot

_LOGGER = logging.getLogger(__name__)
_HOUR = timedelta(hours=1)

type EnergyStoragePlannerConfigEntry = ConfigEntry["EnergyStoragePlannerCoordinator"]


def _num(state_obj, name: str) -> float:
    """Number from a state, otherwise a readable error."""
    if state_obj is None or state_obj.state in ("unknown", "unavailable", ""):
        raise UpdateFailed(f"{name} is not available")
    try:
        return float(state_obj.state)
    except ValueError as err:
        raise UpdateFailed(f"{name} has no numeric value: {state_obj.state}") from err


def _row_time(row) -> datetime:
    """Start time of a statistics row."""
    t = row["start"]
    if isinstance(t, (int, float)):
        t = t / 1000 if t > 1e11 else t  # milliseconds or seconds
        t = datetime.fromtimestamp(t, tz=timezone.utc)
    return t


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


class EnergyStoragePlannerCoordinator(DataUpdateCoordinator[Plan]):
    config_entry: EnergyStoragePlannerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EnergyStoragePlannerConfigEntry) -> None:
        self._cfg = {**DEFAULTS, **entry.data, **entry.options}
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(minutes=int(self._cfg[CONF_INTERVAL])),
        )
        self._profile: LoadProfile | None = None
        self._profile_built: datetime | None = None
        self.profile_info: dict[str, Any] = {}
        self._daily = DailyModel()
        self._sg_ready = SgReady()
        # The first plan of the day, saved to disk so a restart keeps it.
        self._day_plan: dict | None = None
        self._day_plan_store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.day_plan")

    # ------------------------------------------------------------------ #
    @property
    def params(self) -> BatteryParams:
        c = self._cfg
        return BatteryParams(
            capacity_kwh=float(c[CONF_CAPACITY]),
            max_charge_kw=float(c[CONF_MAX_POWER]),
            max_discharge_kw=float(c[CONF_MAX_POWER]),
            round_trip_efficiency=float(c[CONF_EFFICIENCY]) / 100,
            reserve_kwh=float(c[CONF_CAPACITY]) * float(c[CONF_RESERVE]) / 100,
            wear_cost_per_kwh=float(c[CONF_WEAR]) / 100,
            feed_in_tariff=float(c[CONF_FEED_IN]) / 100,
            min_saving_eur=float(c[CONF_MIN_SAVING]),
        )

    # ------------------------------------------------------------------ #
    async def _async_update_data(self) -> Plan:
        c = self._cfg
        p = self.params
        tz = dt_util.get_default_time_zone()
        now = dt_util.now()
        base = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)

        soc_pct = _num(self.hass.states.get(c[CONF_SOC_ENTITY]), "State-of-charge sensor")
        soc_kwh = p.capacity_kwh * min(max(soc_pct, 0.0), 100.0) / 100

        prices = await self._fetch_prices(now)
        pv = self._pv_hourly(now, tz)
        profile = await self._get_profile(now)
        temperatures = await self._forecast_temperatures()
        days: dict[date, dict[str, Any]] = {}

        slots: list[Slot] = []
        for i in range(int(c[CONF_HORIZON])):
            start = base + i * _HOUR
            k = hour_key(start)
            if k not in prices:
                break  # no prices known beyond this point
            local = start.astimezone(tz)
            day = local.date()
            if day not in days:
                days[day] = self._estimate_day(profile, day, temperatures.get(day))
            slots.append(
                Slot(start=local, price=prices[k], pv_kwh=pv.get(k, 0.0),
                     load_kwh=profile.expected(local) * days[day]["factor"])
            )
        if len(slots) < 2:
            raise UpdateFailed("Too few prices available (Tibber prices missing)")

        # The current hour is already partly over -> calculate pro rata.
        frac = 1 - now.minute / 60
        s0 = slots[0]
        slots[0] = Slot(s0.start, s0.price, s0.pv_kwh * frac, s0.load_kwh * frac, hours=frac)

        plan = await self.hass.async_add_executor_job(
            lambda: plan_battery(slots, soc_kwh, p, tz=tz)
        )
        plan.extra.update(
            soc_kwh=soc_kwh, soc_pct=soc_pct, computed=now.isoformat(),
            profile=self.profile_info, max_charge_kw=p.max_charge_kw,
            reserve_pct=float(c[CONF_RESERVE]),
            # For the dashboard diagram: past days and the estimate over temperature.
            temperature_points=[[round(t, 1), round(k, 1)] for t, k in self._daily.points],
            temperature_curve=[[round(t, 1), round(k, 1)] for t, k in self._daily.curve()],
            days={d.isoformat(): info for d, info in days.items()},
        )

        surplus_kw = float(c[CONF_SG_SURPLUS_KW])
        self._sg_ready = switch(
            self._sg_ready, reason_for(plan.slots[0], surplus_kw), now,
            float(c[CONF_SG_MIN_MINUTES]),
        )
        since = self._sg_ready.since
        plan.extra.update(
            sg_surplus_kw=surplus_kw,
            sg_ready={
                "on": self._sg_ready.on,
                "reason": self._sg_ready.reason,
                "since": since.isoformat() if since else None,
            },
            day_plan=await self._keep_day_plan(plan, now, surplus_kw),
        )
        return plan

    # ------------------------------------------------------------------ #
    async def _keep_day_plan(self, plan: Plan, now: datetime, surplus_kw: float) -> dict:
        """The first plan of today. Later calculations don't change it."""
        today = now.date().isoformat()
        if self._day_plan is None:
            self._day_plan = await self._day_plan_store.async_load()
        if self._day_plan is None or self._day_plan["date"] != today:
            self._day_plan = snapshot(plan, now, surplus_kw)
            await self._day_plan_store.async_save(self._day_plan)
        return self._day_plan

    # ------------------------------------------------------------------ #
    def _estimate_day(
        self, profile: LoadProfile, day: date, temperature: float | None
    ) -> dict[str, Any]:
        """Expected consumption of one day, and the factor for its hours."""
        kwh = self._daily.expected(temperature)
        return {
            "temperature": None if temperature is None else round(temperature, 1),
            "expected_kwh": None if kwh is None else round(kwh, 1),
            "factor": round(scale_factor(profile, day, kwh), 3),
        }

    async def _forecast_temperatures(self) -> dict[date, float]:
        """Average temperature per coming day from the weather forecast."""
        ent = self._cfg.get(CONF_WEATHER_ENTITY)
        if not ent or not self._cfg.get(CONF_TEMPERATURE_ENTITY):
            return {}
        try:
            resp = await self.hass.services.async_call(
                "weather", "get_forecasts", {"entity_id": ent, "type": "daily"},
                blocking=True, return_response=True,
            )
            out: dict[date, float] = {}
            for f in resp[ent]["forecast"]:
                high = f.get("temperature")
                if high is None:
                    continue
                low = f.get("templow")
                when = dt_util.as_local(datetime.fromisoformat(f["datetime"]))
                out[when.date()] = (high + (high if low is None else low)) / 2
            return out
        except Exception as err:  # noqa: BLE001 - the plan works without it
            _LOGGER.warning("No temperature forecast from %s: %s", ent, err)
            return {}

    # ------------------------------------------------------------------ #
    async def _fetch_prices(self, now: datetime) -> dict[int, float]:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=2)
        try:
            resp = await self.hass.services.async_call(
                "tibber", "get_prices",
                {"start": start.strftime("%Y-%m-%d %H:%M:%S"),
                 "end": end.strftime("%Y-%m-%d %H:%M:%S")},
                blocking=True, return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - any failure -> clear message
            raise UpdateFailed(f"tibber.get_prices failed: {err}") from err

        points: list[tuple[datetime, float]] = []
        for entries in (resp or {}).get("prices", {}).values():
            for e in entries:
                dt = datetime.fromisoformat(str(e["start_time"]))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=dt_util.get_default_time_zone())
                points.append((dt, float(e["price"])))
        if not points:
            raise UpdateFailed("tibber.get_prices returned no prices")
        return aggregate_hourly_mean(points)

    # ------------------------------------------------------------------ #
    def _pv_hourly(self, now: datetime, tz) -> dict[int, float]:
        """PV forecast per hour in kWh (key = hour_key)."""
        c = self._cfg
        out: dict[int, float] = {}
        for offset, ent in ((0, c[CONF_PV_TODAY_ENTITY]), (1, c[CONF_PV_TOMORROW_ENTITY])):
            st = self.hass.states.get(ent)
            if st is None or st.state in ("unknown", "unavailable"):
                _LOGGER.warning("PV forecast %s not available, assuming 0", ent)
                continue
            day = (now + timedelta(days=offset)).date()

            wh_period = st.attributes.get("wh_period")
            if isinstance(wh_period, dict) and wh_period:
                for k, wh in aggregate_hourly_sum(parse_wh_period(wh_period)).items():
                    out[k] = out.get(k, 0.0) + wh / 1000
                continue

            # Fallback: spread the daily total as a bell curve over the day.
            total = float(st.state)
            unit = st.attributes.get("unit_of_measurement", "kWh")
            total = total / 1000 if unit == "Wh" else total * 1000 if unit == "MWh" else total
            midday = datetime(day.year, day.month, day.day, 12, tzinfo=tz)
            utc_off = midday.utcoffset().total_seconds() / 3600
            noon = 12 - self.hass.config.longitude / 15 + utc_off
            dl = day_length_hours(self.hass.config.latitude, day.timetuple().tm_yday)
            for h, kwh in enumerate(distribute_daily(total, noon, dl)):
                t = datetime(day.year, day.month, day.day, h, tzinfo=tz)
                out[hour_key(t)] = out.get(hour_key(t), 0.0) + kwh
        return out

    # ------------------------------------------------------------------ #
    async def _get_profile(self, now: datetime) -> LoadProfile:
        stale = (
            self._profile is None
            or self._profile_built is None
            or now - self._profile_built > timedelta(hours=PROFILE_REFRESH_HOURS)
        )
        if stale:
            try:
                self._profile = await self._build_profile(now)
                self._profile_built = now
            except Exception as err:  # noqa: BLE001
                if self._profile is None:
                    raise UpdateFailed(f"Load profile could not be computed: {err}") from err
                _LOGGER.warning("Profile update failed, using old profile: %s", err)
        assert self._profile is not None
        return self._profile

    async def _build_profile(self, now: datetime) -> LoadProfile:
        ent = self._cfg[CONF_LOAD_ENTITY]
        days = int(self._cfg[CONF_HISTORY_DAYS])
        end = now.astimezone(timezone.utc)
        start = end - timedelta(days=days)
        instance = get_instance(self.hass)

        def _query():
            meta = get_metadata(self.hass, statistic_ids={ent})
            if ent not in meta:
                raise ValueError(
                    f"No long-term statistics for {ent} (sensor needs a state_class)"
                )
            m = meta[ent][1]
            rows = statistics_during_period(
                self.hass, start, end, {ent}, "hour", None, {"mean", "change"}
            ).get(ent, [])
            return m, rows

        m, rows = await instance.async_add_executor_job(_query)
        unit = (m.get("unit_of_measurement") or "").strip()
        use_change = unit in ("Wh", "kWh", "MWh")  # meter -> difference, power -> mean
        factor = {"Wh": 1e-3, "kWh": 1.0, "MWh": 1e3, "W": 1e-3, "kW": 1.0, "MW": 1e3}.get(unit)
        if factor is None:
            raise ValueError(f"Unknown unit {unit!r} on {ent}")

        tz = dt_util.get_default_time_zone()
        samples: list[tuple[datetime, float]] = []
        for r in rows:
            val = r.get("change") if use_change else r.get("mean")
            if val is None:
                continue
            samples.append((_row_time(r).astimezone(tz), float(val) * factor))

        prof = build_load_profile(samples)
        self._daily = build_daily_model(
            daily_values(samples, total=True),
            await self._temperature_history(start, end),
        )
        self.profile_info = {
            "source": "meter difference" if use_change else "hourly mean power",
            "history_hours": prof.sample_count,
            "median_overall_kwh_h": round(prof.overall, 3),
            "complete_days": self._daily.days,
            "typical_day_kwh": _rounded(self._daily.typical_kwh),
            "uses_temperature": self._daily.uses_temperature,
        }
        if prof.sample_count < 24:
            _LOGGER.warning("Only %s hours of history for the load profile", prof.sample_count)
        return prof

    async def _temperature_history(
        self, start: datetime, end: datetime
    ) -> dict[date, float]:
        """Average outdoor temperature of past days (empty if not set up)."""
        ent = self._cfg.get(CONF_TEMPERATURE_ENTITY)
        if not ent:
            return {}

        def _query():
            return statistics_during_period(
                self.hass, start, end, {ent}, "hour", None, {"mean"}
            ).get(ent, [])

        rows = await get_instance(self.hass).async_add_executor_job(_query)
        tz = dt_util.get_default_time_zone()
        samples = [
            (_row_time(r).astimezone(tz), float(r["mean"]))
            for r in rows
            if r.get("mean") is not None
        ]
        return daily_values(samples, total=False, min_hours=18)

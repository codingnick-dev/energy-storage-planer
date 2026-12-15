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
    CONF_MAX_SOC, CONF_PV_TODAY_ENTITY, CONF_PV_TOMORROW_ENTITY, CONF_RESERVE,
    CONF_SG_MIN_MINUTES,
    CONF_SG_SURPLUS_KW, CONF_SOC_ENTITY, CONF_GRID_POWER_ENTITY, CONF_PV_POWER_ENTITY,
    CONF_REFERENCE_PRICE, SAVINGS_DAYS,
    CONF_TEMPERATURE_ENTITY, CONF_WEAR, CONF_WEATHER_ENTITY, DEFAULTS, DOMAIN,
    PROFILE_REFRESH_HOURS,
)
from .core.daily import DailyModel, build_daily_model, daily_values, scale_factor
from .core.forecast import (
    aggregate_half_hourly_mean, aggregate_hourly_sum, day_length_hours, distribute_daily,
    hour_key, parse_wh_period, slot_key,
)
from .core.planner import BatteryParams, Plan, Slot, plan_battery
from .core.battery import step_hour
from .core.profile import LoadProfile, build_load_profile
from .core.sg_ready import SgReady, reason_for, switch
from .core.day_plan import snapshot
from .core.savings import MeasuredHour, add_up, evaluate_day

_LOGGER = logging.getLogger(__name__)
_HOUR = timedelta(hours=1)
_SLOT = timedelta(minutes=30)  # the planner decides for every half hour
SOC_STEP = 0.025  # kWh; with half-hour slots the battery needs a finer grid (see tools/backtest.py)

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
        # What the planner wanted in each past hour, for the savings comparison.
        self._journal: dict | None = None
        self._journal_store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.journal")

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
            max_soc_kwh=float(c[CONF_CAPACITY]) * float(c[CONF_MAX_SOC]) / 100,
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
        utc_now = now.astimezone(timezone.utc)
        base = utc_now.replace(minute=utc_now.minute // 30 * 30, second=0, microsecond=0)

        soc_pct = _num(self.hass.states.get(c[CONF_SOC_ENTITY]), "State-of-charge sensor")
        soc_kwh = p.capacity_kwh * min(max(soc_pct, 0.0), 100.0) / 100

        prices = await self._fetch_prices(now)
        pv = self._pv_hourly(now, tz)
        profile = await self._get_profile(now)
        temperatures = await self._forecast_temperatures()
        days: dict[date, dict[str, Any]] = {}

        # Half-hour slots. Prices have their own value per slot, solar power and
        # consumption are known per hour and are split evenly.
        full_slots: list[Slot] = []
        for i in range(int(c[CONF_HORIZON]) * 2):
            start = base + i * _SLOT
            if slot_key(start) not in prices:
                break  # no prices known beyond this point
            local = start.astimezone(tz)
            day = local.date()
            if day not in days:
                days[day] = self._estimate_day(profile, day, temperatures.get(day))
            full_slots.append(Slot(
                start=local, price=prices[slot_key(start)],
                pv_kwh=pv.get(hour_key(start), 0.0) / 2,
                load_kwh=profile.expected(local) * days[day]["factor"] / 2,
                hours=0.5,
            ))
        if len(full_slots) < 4:
            raise UpdateFailed("Too few prices available (Tibber prices missing)")

        # The current slot is already partly over -> calculate pro rata.
        frac = 1 - (utc_now - base) / _SLOT
        s0 = full_slots[0]
        slots = [Slot(s0.start, s0.price, s0.pv_kwh * frac, s0.load_kwh * frac, 0.5 * frac),
                 *full_slots[1:]]

        plan = await self.hass.async_add_executor_job(
            lambda: plan_battery(slots, soc_kwh, p, soc_step=SOC_STEP, g_step=0.25, tz=tz)
        )
        plan.extra.update(
            soc_kwh=soc_kwh, soc_pct=soc_pct, computed=now.isoformat(),
            profile=self.profile_info, max_charge_kw=p.max_charge_kw,
            reserve_pct=float(c[CONF_RESERVE]), max_soc_pct=float(c[CONF_MAX_SOC]),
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
        await self._write_journal(base, full_slots, soc_kwh, p, tz)
        plan.extra["savings"] = await self._savings(base, p)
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
    async def _write_journal(
        self, hour: datetime, slots: list[Slot], soc_kwh: float, params: BatteryParams, tz
    ) -> None:
        """Note what the planner wants at the start of each half hour.

        For the savings comparison it plans with its own "shadow battery", as if
        it had controlled the battery all along. (Entries from before the
        half-hour slots cover a whole hour and have no "hours" value.)
        """
        if self._journal is None:
            self._journal = await self._journal_store.async_load() or {}
        key = hour.isoformat()
        if key in self._journal:
            return
        previous = self._journal.get((hour - _SLOT).isoformat())
        if previous is None or "hours" not in previous:
            # An old hourly entry from one hour ago ends exactly now.
            earlier = self._journal.get((hour - _HOUR).isoformat())
            previous = earlier if earlier is not None and "hours" not in earlier else None
        shadow = (previous or {}).get("shadow_after", soc_kwh)  # after a gap: the real one

        plan = await self.hass.async_add_executor_job(
            lambda: plan_battery(slots, shadow, params, soc_step=SOC_STEP, g_step=0.25, tz=tz)
        )
        now = plan.slots[0]
        after = step_hour(params, slots[0], shadow, now.mode, now.grid_charge_kwh)
        self._journal[key] = {
            "price": slots[0].price, "mode": now.mode, "charge": now.grid_charge_kwh,
            "soc": soc_kwh, "shadow": shadow, "shadow_after": after.soc_end_kwh,
            "hours": 0.5,
        }
        oldest = (hour - timedelta(days=SAVINGS_DAYS + 1)).isoformat()
        self._journal = {k: v for k, v in self._journal.items() if k >= oldest}
        await self._journal_store.async_save(self._journal)

    async def _savings(self, now_hour: datetime, params: BatteryParams) -> dict | None:
        """Compare the past days. None if the measured values are not set up."""
        pv_entity = self._cfg.get(CONF_PV_POWER_ENTITY)
        grid_entity = self._cfg.get(CONF_GRID_POWER_ENTITY)
        if not pv_entity or not grid_entity:
            return None
        start = now_hour - timedelta(days=SAVINGS_DAYS)
        try:
            load, _ = await self._hourly_kwh(self._cfg[CONF_LOAD_ENTITY], start, now_hour)
            pv, _ = await self._hourly_kwh(pv_entity, start, now_hour)
            grid, _ = await self._hourly_kwh(grid_entity, start, now_hour)
        except Exception as err:  # noqa: BLE001 - the plan works without it
            _LOGGER.warning("Savings comparison not possible: %s", err)
            return None

        days: dict[date, list[MeasuredHour]] = {}
        soc_after: dict[date, float] = {}
        for key, entry in sorted(self._journal.items()):
            start = datetime.fromisoformat(key)
            hour = start.replace(minute=0)  # the measured values are per hour
            if hour + _HOUR > now_hour or not (hour in load and hour in pv and hour in grid):
                continue  # not over yet, or nothing measured
            if "shadow" not in entry:
                continue  # noted before the shadow battery existed
            first_half = self._journal.get((start - _SLOT).isoformat())
            if start.minute == 30 and first_half is not None and "hours" not in first_half:
                continue  # the old hourly entry before it already covers this half hour
            length = entry.get("hours", 1.0)  # half of the hour, or a whole one
            day = dt_util.as_local(start).date()
            days.setdefault(day, []).append(MeasuredHour(
                start, entry["price"], load[hour] * length, pv[hour] * length,
                grid[hour] * length, entry["mode"], entry["charge"], entry["soc"],
                entry["shadow"], length,
            ))
            following = self._journal.get((start + timedelta(hours=length)).isoformat(), entry)
            soc_after[day] = following["soc"]

        reference = float(self._cfg[CONF_REFERENCE_PRICE]) / 100
        results = [
            {"date": day.isoformat(), **{
                k: round(v, 2) for k, v in
                evaluate_day(hours, soc_after[day], params, reference).items()
            }}
            for day, hours in days.items()
        ]
        return {"days": results, "total": add_up(results), "reference_price_ct": reference * 100}

    async def _hourly_kwh(
        self, entity: str, start: datetime, end: datetime
    ) -> tuple[dict[datetime, float], str]:
        """Energy per hour from long-term statistics, and how it was derived."""

        def _query():
            meta = get_metadata(self.hass, statistic_ids={entity})
            if entity not in meta:
                raise ValueError(
                    f"No long-term statistics for {entity} (sensor needs a state_class)"
                )
            rows = statistics_during_period(
                self.hass, start, end, {entity}, "hour", None, {"mean", "change"}
            ).get(entity, [])
            return meta[entity][1], rows

        meta, rows = await get_instance(self.hass).async_add_executor_job(_query)
        unit = (meta.get("unit_of_measurement") or "").strip()
        use_change = unit in ("Wh", "kWh", "MWh")  # meter -> difference, power -> mean
        factor = {"Wh": 1e-3, "kWh": 1.0, "MWh": 1e3, "W": 1e-3, "kW": 1.0, "MW": 1e3}.get(unit)
        if factor is None:
            raise ValueError(f"Unknown unit {unit!r} on {entity}")
        values = {}
        for r in rows:
            val = r.get("change") if use_change else r.get("mean")
            if val is not None:
                values[_row_time(r).astimezone(timezone.utc)] = float(val) * factor
        return values, "meter difference" if use_change else "hourly mean power"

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
        return aggregate_half_hourly_mean(points)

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
        values, source = await self._hourly_kwh(ent, start, end)
        tz = dt_util.get_default_time_zone()
        samples = [(hour.astimezone(tz), kwh) for hour, kwh in values.items()]

        prof = build_load_profile(samples)
        self._daily = build_daily_model(
            daily_values(samples, total=True),
            await self._temperature_history(start, end),
        )
        self.profile_info = {
            "source": source,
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

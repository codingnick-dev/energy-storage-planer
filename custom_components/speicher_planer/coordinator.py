"""Koordinator: sammelt Eingangsdaten, ruft den Planer auf, haelt das Ergebnis.

WICHTIG: Diese Integration STEUERT NICHTS. Sie liest nur Sensoren und den
Tibber-Preisdienst und stellt einen Plan als Sensoren bereit ("Showcase").
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CAPACITY, CONF_EFFICIENCY, CONF_FEED_IN, CONF_HISTORY_DAYS, CONF_HORIZON,
    CONF_INTERVAL, CONF_LOAD_ENTITY, CONF_MAX_POWER, CONF_MIN_SAVING,
    CONF_PV_TODAY_ENTITY, CONF_PV_TOMORROW_ENTITY, CONF_RESERVE, CONF_SOC_ENTITY,
    CONF_WEAR, DEFAULTS, DOMAIN, PROFILE_REFRESH_HOURS,
)
from .core.forecast import (
    aggregate_hourly_mean, aggregate_hourly_sum, day_length_hours, distribute_daily,
    hour_key, parse_wh_period,
)
from .core.planner import BatteryParams, Plan, Slot, plan_battery
from .core.profile import LoadProfile, build_load_profile

_LOGGER = logging.getLogger(__name__)
_HOUR = timedelta(hours=1)

type SpeicherPlanerConfigEntry = ConfigEntry["SpeicherPlanerCoordinator"]


def _num(state_obj, name: str) -> float:
    """Zahl aus einem Zustand, sonst verstaendlicher Fehler."""
    if state_obj is None or state_obj.state in ("unknown", "unavailable", ""):
        raise UpdateFailed(f"{name} ist nicht verfuegbar")
    try:
        return float(state_obj.state)
    except ValueError as err:
        raise UpdateFailed(f"{name} hat keinen Zahlenwert: {state_obj.state}") from err


class SpeicherPlanerCoordinator(DataUpdateCoordinator[Plan]):
    config_entry: SpeicherPlanerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SpeicherPlanerConfigEntry) -> None:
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

        soc_pct = _num(self.hass.states.get(c[CONF_SOC_ENTITY]), "Ladestand-Sensor")
        soc_kwh = p.capacity_kwh * min(max(soc_pct, 0.0), 100.0) / 100

        prices = await self._fetch_prices(now)
        pv = self._pv_hourly(now, tz)
        profile = await self._get_profile(now)

        slots: list[Slot] = []
        for i in range(int(c[CONF_HORIZON])):
            start = base + i * _HOUR
            k = hour_key(start)
            if k not in prices:
                break  # ab hier kennen wir keine Preise mehr
            local = start.astimezone(tz)
            slots.append(
                Slot(start=local, price=prices[k], pv_kwh=pv.get(k, 0.0),
                     load_kwh=profile.expected(local))
            )
        if len(slots) < 2:
            raise UpdateFailed("Zu wenige Preise vorhanden (Tibber-Preise fehlen)")

        # Die laufende Stunde ist schon teilweise vorbei -> anteilig rechnen.
        frac = 1 - now.minute / 60
        s0 = slots[0]
        slots[0] = Slot(s0.start, s0.price, s0.pv_kwh * frac, s0.load_kwh * frac)

        plan = await self.hass.async_add_executor_job(
            lambda: plan_battery(slots, soc_kwh, p, tz=tz)
        )
        plan.extra.update(
            soc_kwh=soc_kwh, soc_pct=soc_pct, computed=now.isoformat(),
            profile=self.profile_info,
        )
        return plan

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
        except Exception as err:  # noqa: BLE001 - jede Stoerung -> klare Meldung
            raise UpdateFailed(f"tibber.get_prices fehlgeschlagen: {err}") from err

        points: list[tuple[datetime, float]] = []
        for entries in (resp or {}).get("prices", {}).values():
            for e in entries:
                dt = datetime.fromisoformat(str(e["start_time"]))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=dt_util.get_default_time_zone())
                points.append((dt, float(e["price"])))
        if not points:
            raise UpdateFailed("tibber.get_prices lieferte keine Preise")
        return aggregate_hourly_mean(points)

    # ------------------------------------------------------------------ #
    def _pv_hourly(self, now: datetime, tz) -> dict[int, float]:
        """PV-Prognose je Stunde in kWh (Schluessel = hour_key)."""
        c = self._cfg
        out: dict[int, float] = {}
        for offset, ent in ((0, c[CONF_PV_TODAY_ENTITY]), (1, c[CONF_PV_TOMORROW_ENTITY])):
            st = self.hass.states.get(ent)
            if st is None or st.state in ("unknown", "unavailable"):
                _LOGGER.warning("PV-Prognose %s nicht verfuegbar, rechne mit 0", ent)
                continue
            day = (now + timedelta(days=offset)).date()

            wh_period = st.attributes.get("wh_period")
            if isinstance(wh_period, dict) and wh_period:
                for k, wh in aggregate_hourly_sum(parse_wh_period(wh_period)).items():
                    out[k] = out.get(k, 0.0) + wh / 1000
                continue

            # Fallback: Tagessumme als Glocke ueber den Tag verteilen.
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
                    raise UpdateFailed(f"Verbrauchsprofil nicht berechenbar: {err}") from err
                _LOGGER.warning("Profil-Update fehlgeschlagen, nutze altes Profil: %s", err)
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
                    f"Keine Langzeitstatistik fuer {ent} (Sensor braucht state_class)"
                )
            m = meta[ent][1]
            rows = statistics_during_period(
                self.hass, start, end, {ent}, "hour", None, {"mean", "change"}
            ).get(ent, [])
            return m, rows

        m, rows = await instance.async_add_executor_job(_query)
        unit = (m.get("unit_of_measurement") or "").strip()
        use_change = unit in ("Wh", "kWh", "MWh")  # Zaehler -> Differenz, Leistung -> Mittel
        factor = {"Wh": 1e-3, "kWh": 1.0, "MWh": 1e3, "W": 1e-3, "kW": 1.0, "MW": 1e3}.get(unit)
        if factor is None:
            raise ValueError(f"Unbekannte Einheit {unit!r} an {ent}")

        tz = dt_util.get_default_time_zone()
        samples: list[tuple[datetime, float]] = []
        for r in rows:
            val = r.get("change") if use_change else r.get("mean")
            if val is None:
                continue
            t = r["start"]
            if isinstance(t, (int, float)):
                t = t / 1000 if t > 1e11 else t  # Millisekunden oder Sekunden
                t = datetime.fromtimestamp(t, tz=timezone.utc)
            samples.append((t.astimezone(tz), float(val) * factor))

        prof = build_load_profile(samples)
        self.profile_info = {
            "quelle": "Zaehlerdifferenz" if use_change else "Stundenmittel Leistung",
            "stunden_historie": prof.sample_count,
            "median_gesamt_kwh_h": round(prof.overall, 3),
        }
        if prof.sample_count < 24:
            _LOGGER.warning("Nur %s Stunden Historie fuer das Verbrauchsprofil", prof.sample_count)
        return prof

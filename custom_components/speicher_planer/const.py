"""Konstanten des Speicher-Planers."""

DOMAIN = "speicher_planer"

CONF_SOC_ENTITY = "soc_entity"
CONF_LOAD_ENTITY = "load_entity"
CONF_PV_TODAY_ENTITY = "pv_today_entity"
CONF_PV_TOMORROW_ENTITY = "pv_tomorrow_entity"
CONF_CAPACITY = "capacity_kwh"
CONF_MAX_POWER = "max_power_kw"
CONF_EFFICIENCY = "round_trip_efficiency_pct"
CONF_RESERVE = "reserve_pct"
CONF_WEAR = "wear_cost_ct"
CONF_FEED_IN = "feed_in_ct"
CONF_MIN_SAVING = "min_saving_eur"
CONF_HORIZON = "horizon_hours"
CONF_INTERVAL = "update_minutes"
CONF_HISTORY_DAYS = "history_days"

DEFAULTS = {
    CONF_CAPACITY: 11.2,
    CONF_MAX_POWER: 6.0,
    CONF_EFFICIENCY: 90,
    CONF_RESERVE: 10,
    CONF_WEAR: 2.0,
    CONF_FEED_IN: 8.0,
    CONF_MIN_SAVING: 0.05,
    CONF_HORIZON: 36,
    CONF_INTERVAL: 60,
    CONF_HISTORY_DAYS: 56,
}

# Das Verbrauchsprofil ist teuer (Datenbankabfrage) und aendert sich langsam.
PROFILE_REFRESH_HOURS = 6

SERVICE_RECALCULATE = "neu_berechnen"

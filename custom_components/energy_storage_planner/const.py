"""Constants of the storage planner."""

DOMAIN = "energy_storage_planner"

CONF_SOC_ENTITY = "soc_entity"
CONF_LOAD_ENTITY = "load_entity"
CONF_PV_TODAY_ENTITY = "pv_today_entity"
CONF_PV_TOMORROW_ENTITY = "pv_tomorrow_entity"
# Optional: lets the daily consumption estimate follow the weather.
CONF_TEMPERATURE_ENTITY = "temperature_entity"
CONF_WEATHER_ENTITY = "weather_entity"
# Optional: measured values for the savings comparison.
CONF_PV_POWER_ENTITY = "pv_power_entity"
CONF_GRID_POWER_ENTITY = "grid_power_entity"  # positive = buying
CONF_REFERENCE_PRICE = "reference_price_ct"
CONF_CAPACITY = "capacity_kwh"
CONF_MAX_POWER = "max_power_kw"
CONF_EFFICIENCY = "round_trip_efficiency_pct"
CONF_RESERVE = "reserve_pct"
CONF_MAX_SOC = "max_soc_pct"
CONF_WEAR = "wear_cost_ct"
CONF_FEED_IN = "feed_in_ct"
CONF_MIN_SAVING = "min_saving_eur"
CONF_HORIZON = "horizon_hours"
CONF_INTERVAL = "update_minutes"
CONF_HISTORY_DAYS = "history_days"
CONF_SG_MIN_MINUTES = "sg_min_minutes"
CONF_SG_SURPLUS_KW = "sg_surplus_kw"

DEFAULTS = {
    CONF_CAPACITY: 11.2,
    CONF_MAX_POWER: 6.0,
    CONF_EFFICIENCY: 90,
    CONF_RESERVE: 10,
    CONF_MAX_SOC: 100,
    CONF_WEAR: 2.0,
    CONF_FEED_IN: 8.0,
    CONF_MIN_SAVING: 0.05,
    CONF_HORIZON: 36,
    CONF_INTERVAL: 30,
    CONF_HISTORY_DAYS: 56,
    CONF_SG_MIN_MINUTES: 60,
    CONF_SG_SURPLUS_KW: 1.0,
    CONF_REFERENCE_PRICE: 38.0,
}

# The load profile is expensive (database query) and changes slowly.
PROFILE_REFRESH_HOURS = 6

# How many days the savings comparison looks back.
SAVINGS_DAYS = 30

SERVICE_RECALCULATE = "recalculate"

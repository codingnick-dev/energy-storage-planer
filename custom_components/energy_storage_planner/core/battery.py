"""What happens in the house and the battery during one hour."""

from __future__ import annotations

from typing import NamedTuple

from .models import CHARGE, NORMAL, BatteryParams, Slot

# Amounts smaller than this are rounding noise, not real energy.
TINY = 1e-9


class HourResult(NamedTuple):
    soc_end_kwh: float  # battery content after the hour
    cost_eur: float  # money spent (negative = earned)
    grid_charge_kwh: float  # bought from the grid to charge the battery


def step_hour(
    battery: BatteryParams,
    hour: Slot,
    soc_kwh: float,
    mode: str,
    wanted_grid_charge_kwh: float = 0.0,
) -> HourResult:
    """Play through one hour in the given mode."""
    efficiency = battery.one_way_efficiency

    # 1. Solar power feeds the house first. What is left over, or missing?
    solar_left_over = max(hour.pv_kwh - hour.load_kwh, 0.0)
    house_still_needs = max(hour.load_kwh - hour.pv_kwh, 0.0)

    # 2. Left-over solar goes into the battery, the rest is sold to the grid.
    space_in_battery = max((battery.capacity_kwh - soc_kwh) / efficiency, 0.0)
    solar_into_battery = min(solar_left_over, space_in_battery, battery.max_charge_kw)
    solar_sold = solar_left_over - solar_into_battery

    # 3. Grid charge mode: also buy power for the battery, as far as it fits.
    grid_into_battery = 0.0
    if mode == CHARGE:
        grid_into_battery = min(
            wanted_grid_charge_kwh,
            space_in_battery - solar_into_battery,
            battery.max_charge_kw - solar_into_battery,
        )
        if grid_into_battery < TINY:
            grid_into_battery = 0.0

    # 4. Normal mode: the battery supplies the house, down to the reserve.
    battery_to_house = 0.0
    if mode == NORMAL and house_still_needs > 0:
        available = max(soc_kwh - battery.reserve_kwh, 0.0) * efficiency
        battery_to_house = min(house_still_needs, battery.max_discharge_kw, available)

    # 5. New battery content. Losses happen on the way in and on the way out.
    soc_end = (
        soc_kwh
        + (solar_into_battery + grid_into_battery) * efficiency
        - battery_to_house / efficiency
    )
    soc_end = min(max(soc_end, 0.0), battery.capacity_kwh)

    # 6. The bill for this hour.
    bought_from_grid = (house_still_needs - battery_to_house) + grid_into_battery
    cost = (
        bought_from_grid * hour.price
        - solar_sold * battery.feed_in_tariff
        + grid_into_battery * battery.wear_cost_per_kwh
    )
    return HourResult(soc_end, cost, grid_into_battery)

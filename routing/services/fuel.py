"""Choose the cheapest fuel stops along a route.

This is the classic "gas station problem", solved greedily:

* At each station, look ahead within one tank's range.
* If a cheaper station is in range, buy only enough fuel to reach it.
* If not, fill the tank and drive to the cheapest station in range.
* The destination counts as a free "station", so the truck arrives with
  only as much fuel as it needed.

With a fixed route this greedy rule gives the minimum total cost.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


class NoFeasiblePlan(Exception):
    """Raised when a gap between stations is longer than the vehicle's range."""


@dataclass
class Stop:
    mile: float
    station: object
    price: Decimal
    gallons: float
    cost: Decimal


def plan_fuel_stops(candidates, route_miles, max_range_miles=500, mpg=10, start_fuel_gallons=None):
    """
    candidates: [(mile_along_route, station)] sorted by mile; station.price is a Decimal.
    start_fuel_gallons: fuel in the tank at the origin (default: a full tank).
    Returns (stops, total_gallons_bought, total_cost).
    """
    capacity = max_range_miles / mpg  # gallons in a full tank
    fuel = capacity if start_fuel_gallons is None else float(start_fuel_gallons)

    # Keep the cheapest station at each mile marker, drop anything past the end.
    nodes = []
    for mile, st in candidates:
        if 0 <= mile < route_miles:
            if nodes and abs(nodes[-1][0] - mile) < 1e-9:
                if st.price < nodes[-1][1].price:
                    nodes[-1] = (mile, st)
                continue
            nodes.append((mile, st))

    # Node list: origin (cannot buy), stations, destination (price 0, cannot buy).
    INF = Decimal("Infinity")
    points = [(0.0, None, INF)] + [(m, s, s.price) for m, s in nodes] + [(route_miles, None, Decimal(0))]

    stops, total_gallons, total_cost = [], 0.0, Decimal(0)
    i = 0
    while i < len(points) - 1:
        mile_i, station_i, price_i = points[i]
        reach = mile_i + max_range_miles

        # Stations reachable on a full tank from here.
        in_range = [j for j in range(i + 1, len(points)) if points[j][0] <= reach + 1e-9]
        if not in_range:
            raise NoFeasiblePlan(
                f"No fuel station within {max_range_miles} miles after mile {mile_i:.0f}.")

        cheaper = next((j for j in in_range if points[j][2] < price_i), None)
        if cheaper is not None:
            target = cheaper
            needed = (points[target][0] - mile_i) / mpg
            buy = max(0.0, needed - fuel)
        else:
            # Nothing cheaper ahead: fill up, then go to the cheapest station in range.
            target = min(in_range, key=lambda j: (points[j][2], -points[j][0]))
            buy = capacity - fuel

        if buy > 1e-9:
            if station_i is None:  # the origin: we cannot buy here
                raise NoFeasiblePlan(
                    f"Not enough starting fuel to reach a station from mile {mile_i:.0f}.")
            cost = (Decimal(str(buy)) * price_i).quantize(Decimal("0.01"), ROUND_HALF_UP)
            stops.append(Stop(mile_i, station_i, price_i, round(buy, 2), cost))
            total_gallons += buy
            total_cost += cost
            fuel += buy

        fuel -= (points[target][0] - mile_i) / mpg
        if fuel < -1e-6:
            raise NoFeasiblePlan(f"Ran out of fuel before mile {points[target][0]:.0f}.")
        i = target

    return stops, round(total_gallons, 2), total_cost

"""Glue: locations in, route + fuel plan out."""

import time

from django.conf import settings

from routing.models import FuelStation

from . import geo, ors
from .fuel import plan_fuel_stops


def _stations_in_box(points, margin_deg):
    lats = [p[0] for p in points]
    lngs = [p[1] for p in points]
    return list(
        FuelStation.objects.filter(
            lat__gte=min(lats) - margin_deg, lat__lte=max(lats) + margin_deg,
            lng__gte=min(lngs) - margin_deg, lng__lte=max(lngs) + margin_deg,
        ).only("id", "opis_id", "name", "address", "city", "state", "price", "lat", "lng")
    )


def build_plan(start_text, finish_text):
    t0 = time.perf_counter()
    max_range = settings.FUEL_MAX_RANGE_MILES
    mpg = settings.FUEL_MPG
    max_off = settings.FUEL_MAX_OFF_ROUTE_MILES

    counter = ors.CallCounter()
    start = ors.geocode(start_text, counter)
    finish = ors.geocode(finish_text, counter)
    for label, (lat, lng, _) in (("start", start), ("finish", finish)):
        if not ors.in_usa(lat, lng):
            raise ors.RoutingError(f"The {label} location must be in the USA.")

    route = ors.directions(start[:2], finish[:2], counter)
    points = route["points"]

    samples = geo.resample(points, step_miles=1.0)
    geo_miles = samples[-1][2] or 1.0
    scale = route["distance_miles"] / geo_miles  # align our miles with ORS's road distance

    nearby = geo.stations_near_route(samples, _stations_in_box(points, 0.3), max_off)
    candidates = [(mile * scale, st) for mile, _, st in nearby]
    off_route = {st.id: off for _, off, st in nearby}

    stops, gallons, cost = plan_fuel_stops(
        candidates, route["distance_miles"], max_range_miles=max_range, mpg=mpg)

    return {
        "start": {"query": start_text, "label": start[2], "lat": start[0], "lng": start[1]},
        "finish": {"query": finish_text, "label": finish[2], "lat": finish[0], "lng": finish[1]},
        "distance_miles": round(route["distance_miles"], 1),
        "duration_hours": round(route["duration_hours"], 2),
        "assumptions": {
            "max_range_miles": max_range,
            "mpg": mpg,
            "tank_gallons": max_range / mpg,
            "start_tank": "full",
            "max_off_route_miles": max_off,
        },
        "fuel_stops": [
            {
                "order": n,
                "mile_marker": round(s.mile, 1),
                "name": s.station.name,
                "address": s.station.address,
                "city": s.station.city,
                "state": s.station.state,
                "lat": s.station.lat,
                "lng": s.station.lng,
                "off_route_miles": round(off_route[s.station.id], 1),
                "price_per_gallon": str(s.price),
                "gallons": s.gallons,
                "cost": str(s.cost),
            }
            for n, s in enumerate(stops, start=1)
        ],
        "total_gallons_purchased": gallons,
        "total_fuel_cost": str(cost),
        "stations_considered": len(candidates),
        "route": {
            "type": "LineString",
            "coordinates": [[lng, lat] for lat, lng in geo.simplify(points)],
        },
        "meta": {
            "ors_calls": counter.calls,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000),
        },
    }

"""Small geometry helpers. Coordinates are (lat, lng) in degrees; distances in miles."""

import math
from collections import defaultdict

EARTH_RADIUS_MILES = 3958.8


def haversine(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def resample(points, step_miles=1.0):
    """Return [(lat, lng, mile_along_route)] spaced about step_miles apart.

    points: route vertices as (lat, lng). Keeps the first and last point.
    """
    out = [(points[0][0], points[0][1], 0.0)]
    travelled, since_last = 0.0, 0.0
    for (lat1, lng1), (lat2, lng2) in zip(points, points[1:]):
        seg = haversine(lat1, lng1, lat2, lng2)
        if seg == 0:
            continue
        pos = 0.0
        while since_last + (seg - pos) >= step_miles:
            pos += step_miles - since_last
            f = pos / seg
            out.append((lat1 + (lat2 - lat1) * f, lng1 + (lng2 - lng1) * f, travelled + pos))
            since_last = 0.0
        since_last += seg - pos
        travelled += seg
    last = points[-1]
    if out[-1][2] < travelled:
        out.append((last[0], last[1], travelled))
    return out


def stations_near_route(samples, stations, max_off_route_miles):
    """Match stations to the route.

    samples: output of resample(). stations: objects with .lat and .lng.
    Returns [(mile_along_route, off_route_miles, station)] sorted by mile.
    A grid index keeps this fast: each station only checks nearby route points.
    """
    cell = 0.25  # degrees, about 17 miles of latitude
    grid = defaultdict(list)
    for lat, lng, mile in samples:
        grid[(int(lat // cell), int(lng // cell))].append((lat, lng, mile))

    matched = []
    for st in stations:
        cy, cx = int(st.lat // cell), int(st.lng // cell)
        best = None
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for lat, lng, mile in grid.get((cy + dy, cx + dx), ()):
                    d = haversine(st.lat, st.lng, lat, lng)
                    if d <= max_off_route_miles and (best is None or d < best[1]):
                        best = (mile, d)
        if best:
            matched.append((best[0], best[1], st))
    matched.sort(key=lambda m: m[0])
    return matched


def simplify(points, max_points=800):
    """Thin a polyline for the response so the payload stays small."""
    if len(points) <= max_points:
        return points
    step = len(points) / (max_points - 1)
    out = [points[int(i * step)] for i in range(max_points - 1)]
    out.append(points[-1])
    return out

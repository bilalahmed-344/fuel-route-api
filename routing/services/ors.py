"""OpenRouteService client: geocoding and directions, with caching.

A request makes at most 3 ORS calls (geocode start, geocode finish, directions),
or 1 call when both locations are given as "lat,lng". Repeated requests are
served from the cache with 0 calls.
"""

import hashlib
import re

import requests
from django.conf import settings
from django.core.cache import cache

ORS_BASE_URL = "https://api.heigit.org/openrouteservice"
PHOTON_BASE_URL = "https://api.heigit.org/photon/v1"
TIMEOUT = 15
CACHE_SECONDS = 60 * 60 * 24
LATLNG = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")

# Rough bounding box of the contiguous USA plus Alaska and Hawaii.
US_BOUNDS = {"min_lat": 18.0, "max_lat": 72.0, "min_lng": -180.0, "max_lng": -65.0}


class RoutingError(Exception):
    """A location could not be found or ORS could not build a route."""


class CallCounter:
    """Counts real ORS calls made while handling one API request."""

    def __init__(self):
        self.calls = 0


def _key(prefix, *parts):
    raw = "|".join(str(p) for p in parts)
    return f"ors:{prefix}:{hashlib.sha1(raw.encode()).hexdigest()}"


def _headers():
    if not settings.ORS_API_KEY:
        raise RoutingError("ORS_API_KEY is not configured.")
    return {"Authorization": settings.ORS_API_KEY, "Content-Type": "application/json"}


def in_usa(lat, lng):
    b = US_BOUNDS
    return b["min_lat"] <= lat <= b["max_lat"] and b["min_lng"] <= lng <= b["max_lng"]


def geocode(text, counter):
    """Return (lat, lng, label). Accepts a place name or a "lat,lng" string."""
    m = LATLNG.match(text)
    if m:
        lat, lng = float(m.group(1)), float(m.group(2))
        return lat, lng, f"{lat:.5f},{lng:.5f}"

    key = _key("geo", text.strip().lower())
    hit = cache.get(key)
    if hit:
        return hit

    counter.calls += 1
    try:
        resp = requests.get(
            f"{PHOTON_BASE_URL}/api",
            params={"q": text, "limit": 1},
            headers=_headers(),
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RoutingError(f"Geocoding failed for '{text}': {exc}") from exc

    features = resp.json().get("features", [])
    if not features:
        raise RoutingError(f"Could not find a US location for '{text}'.")
    lng, lat = features[0]["geometry"]["coordinates"]
    props = features[0].get("properties", {})
    countrycode = (props.get("countrycode") or "").upper()
    if countrycode and countrycode != "US":
        raise RoutingError(f"The location '{text}' must be in the USA.")
    if not in_usa(lat, lng):
        raise RoutingError(f"The location '{text}' must be in the USA.")
    label = ", ".join(
        part for part in (props.get("name"), props.get("state"), props.get("country")) if part
    ) or text
    result = (lat, lng, label)
    cache.set(key, result, CACHE_SECONDS)
    return result


def directions(start, finish, counter):
    """Return {"points": [(lat, lng), ...], "distance_miles": float, "duration_hours": float}."""
    profile = getattr(settings, "ORS_PROFILE", "driving-car")
    key = _key("dir", profile, round(start[0], 5), round(start[1], 5),
               round(finish[0], 5), round(finish[1], 5))
    hit = cache.get(key)
    if hit:
        return hit

    counter.calls += 1
    body = {"coordinates": [[start[1], start[0]], [finish[1], finish[0]]]}  # ORS wants lng,lat
    try:
        resp = requests.post(
            f"{ORS_BASE_URL}/v2/directions/{profile}/geojson",
            json=body, headers=_headers(), timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise RoutingError(f"Routing request failed: {exc}") from exc
    if resp.status_code != 200:
        try:
            message = resp.json().get("error", {}).get("message", resp.text)
        except ValueError:
            message = resp.text
        raise RoutingError(f"Routing failed: {message}")

    feature = resp.json()["features"][0]
    summary = feature["properties"]["summary"]
    result = {
        "points": [(lat, lng) for lng, lat in feature["geometry"]["coordinates"]],
        "distance_miles": summary["distance"] / 1609.344,
        "duration_hours": summary["duration"] / 3600,
    }
    cache.set(key, result, CACHE_SECONDS)
    return result

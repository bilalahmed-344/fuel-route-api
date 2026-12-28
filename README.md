# Fuel Route API

A Django 6.1 API that takes a start and finish location in the USA and returns the driving route, the cheapest places to refuel along it, and the total fuel cost.

- Vehicle range: 500 miles (50-gallon tank at 10 mpg)
- Fuel prices: the provided OPIS truck stop CSV
- Routing and geocoding: [OpenRouteService](https://openrouteservice.org) directions and Photon geocoding via `api.heigit.org` (free API key)
- Map: Leaflet + OpenStreetMap tiles

## How it works

1. **Station coordinates are prepared once, offline.** The CSV has no coordinates, so `import_stations` matches each station's city and state against the US Census Gazetteer "Places" file and stores latitude and longitude in the database. Requests never geocode stations.
2. **One routing call per request.** The API geocodes the start and finish (skipped when you pass `"lat,lng"`), then makes one directions call. That is 1 to 3 external calls per request, and 0 for a repeated request, because those results are cached for 24 hours.
3. **Stations near the route.** The route is resampled every mile and stations within 10 miles of it are matched through a grid index, each with its mile marker.
4. **Cheapest stops.** A greedy algorithm for the "gas station problem" picks the stops. At each station, if a cheaper station is within range it buys just enough fuel to reach it; otherwise it fills the tank and moves to the cheapest station in range. For a fixed route this gives the minimum total cost (checked against a brute-force solver on 400 random cases).

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then put your ORS key in .env
python manage.py migrate
python manage.py createcachetable
python manage.py import_stations
python manage.py runserver
```

The Census Places file (`data/*_Gaz_place_national.txt`) is committed. After import, 6,238 of 6,626 stations have coordinates from the Census match (388 stations in 263 cities unmatched). If some cities are not matched, `python manage.py import_stations --geocode-missing` looks them up once with ORS.

## API

`POST /api/route/`

```json
{ "start": "Chicago, IL", "finish": "Houston, TX" }
```

`start` and `finish` accept a place name or `"lat,lng"`. `GET /api/route/?start=...&finish=...` works too.

The response includes `distance_miles`, `fuel_stops` (station, mile marker, price, gallons, cost), `total_gallons_purchased`, `total_fuel_cost`, the route as a GeoJSON `LineString`, `map_url` for an interactive map, and `meta.ors_calls` / `meta.elapsed_ms`.

`GET /api/route/map/?start=...&finish=...` returns the HTML map.

Errors: `400` for invalid input, a location outside the USA, or a location ORS cannot find; `422` when a stretch of the route has no station within 500 miles.

## Assumptions

- The truck starts with a **full tank**, so `total_fuel_cost` is the fuel bought on the trip. Trips under 500 miles need no stop and cost $0.
- Station coordinates are city centres, so a station counts as "on the route" within 10 miles.
- If a station appears more than once in the CSV, its lowest price is used. Non-US rows are dropped.
- Distances along the route are scaled to match ORS's road distance.

## Tests

```bash
python manage.py test
```

Tests mock ORS, so they need no key or network.

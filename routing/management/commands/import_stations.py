"""Load the fuel price CSV into the database and give each station coordinates.

The CSV has no latitude/longitude, so coordinates come from the US Census
Gazetteer "Places" file (matched on city + state). This runs once, offline,
so API requests never need to geocode stations.

Usage:
    python manage.py import_stations
    python manage.py import_stations --geocode-missing   # one-time ORS lookup for leftovers
"""

import csv
import re
import time
from decimal import Decimal
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routing.models import FuelStation

US_STATES = {
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "DC",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
}

# Census place names end in a type word, e.g. "Tomah city", "Big Cabin town".
PLACE_SUFFIX = re.compile(
    r"\s+(city and borough|consolidated government|unified government|"
    r"metropolitan government|urban county|city|town|village|borough|cdp|"
    r"municipality|plantation|comunidad|zona urbana)(\s*\(.*\))?$"
)


def normalize(name: str, strip_place_suffix: bool = False) -> str:
    """Make 'St. Louis', 'Saint Louis city' and 'ST LOUIS' compare equal.

    Census place names end in a type word ("Oklahoma City city"). CSV city
    names do not, so the suffix is stripped only for Gazetteer names.
    Otherwise "Oklahoma City" would become "oklahoma" and fail to match.
    """
    n = name.lower().strip()
    if strip_place_suffix:
        n = PLACE_SUFFIX.sub("", n)
    n = re.sub(r"^(st\.?|ste\.?)\s+", "saint ", n)
    n = re.sub(r"^(ft\.?)\s+", "fort ", n)
    n = re.sub(r"^(mt\.?)\s+", "mount ", n)
    n = re.sub(r"[^a-z0-9 ]", "", n)
    return re.sub(r"\s+", " ", n).strip()


def load_gazetteer(path: Path) -> dict:
    """Return {(state, normalized place name): (lat, lng)}.

    Handles both the tab-delimited (older) and pipe-delimited (2026+) files.
    """
    with path.open(encoding="latin-1") as f:
        first = f.readline()
        delimiter = "|" if "|" in first else "\t"
        f.seek(0)
        reader = csv.reader(f, delimiter=delimiter)
        header = [h.strip().upper() for h in next(reader)]
        i_state, i_name = header.index("USPS"), header.index("NAME")
        i_lat, i_lng = header.index("INTPTLAT"), header.index("INTPTLONG")

        places = {}
        for row in reader:
            key = (row[i_state].strip(), normalize(row[i_name], strip_place_suffix=True))
            # Keep the first match; a city and a CDP can share a name.
            places.setdefault(key, (float(row[i_lat]), float(row[i_lng])))
    return places


def read_stations(path: Path) -> dict:
    """Return {opis_id: row}, US only, keeping the cheapest row per station."""
    stations = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            state = row["State"].strip().upper()
            if state not in US_STATES:
                continue
            opis_id = int(row["OPIS Truckstop ID"])
            price = Decimal(row["Retail Price"]).quantize(Decimal("0.001"))
            current = stations.get(opis_id)
            if current is None or price < current["price"]:
                stations[opis_id] = {
                    "opis_id": opis_id,
                    "name": row["Truckstop Name"].strip(),
                    "address": row["Address"].strip(),
                    "city": row["City"].strip(),
                    "state": state,
                    "rack_id": int(row["Rack ID"]) if row["Rack ID"].strip() else None,
                    "price": price,
                }
    return stations


def ors_geocode(city: str, state: str, api_key: str):
    """One structured ORS geocode lookup. Only used at import time."""
    resp = requests.get(
        "https://api.heigit.org/photon/v1/structured",
        params={
            "city": city,
            "state": state,
            "countrycode": "US",
            "limit": 1,
        },
        headers={"Authorization": api_key},
        timeout=10,
    )
    resp.raise_for_status()
    features = resp.json().get("features", [])
    if not features:
        return None
    lng, lat = features[0]["geometry"]["coordinates"]
    return lat, lng


class Command(BaseCommand):
    help = "Import fuel stations from the CSV and attach coordinates."

    def add_arguments(self, parser):
        data = Path(settings.BASE_DIR) / "data"
        parser.add_argument(
            "--csv", default=data / "fuel-prices-for-be-assessment.csv", type=Path
        )
        parser.add_argument(
            "--gazetteer",
            type=Path,
            help="Census Places file (default: first *place_national*.txt in data/)",
        )
        parser.add_argument(
            "--geocode-missing",
            action="store_true",
            help="Look up unmatched cities with ORS (one call per city, run once).",
        )

    def handle(self, *args, **opts):
        gazetteer = opts["gazetteer"] or next(
            (Path(settings.BASE_DIR) / "data").glob("*place_national*.txt"), None
        )
        if not gazetteer or not gazetteer.exists():
            raise CommandError(
                "Census Places file not found in data/. Download and unzip it first."
            )
        if not opts["csv"].exists():
            raise CommandError(f"CSV not found: {opts['csv']}")

        places = load_gazetteer(gazetteer)
        stations = read_stations(opts["csv"])
        self.stdout.write(
            f"{len(places):,} Census places, {len(stations):,} unique US stations"
        )

        missing = {}
        for s in stations.values():
            coords = places.get((s["state"], normalize(s["city"])))
            if coords:
                s["lat"], s["lng"] = coords
            else:
                missing.setdefault((s["city"], s["state"]), []).append(s)

        if missing and opts["geocode_missing"]:
            api_key = getattr(settings, "ORS_API_KEY", "")
            if not api_key:
                raise CommandError("ORS_API_KEY is not set.")
            self.stdout.write(f"Geocoding {len(missing)} unmatched cities with ORS...")
            for (city, state), group in list(missing.items()):
                try:
                    coords = ors_geocode(city, state, api_key)
                except requests.RequestException as exc:
                    self.stderr.write(f"  {city}, {state}: {exc}")
                    coords = None
                if coords:
                    for s in group:
                        s["lat"], s["lng"] = coords
                    del missing[(city, state)]
                time.sleep(1.6)  # stay under ORS's per-minute geocoding limit

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(FuelStation(**s) for s in stations.values())

        located = sum(1 for s in stations.values() if "lat" in s)
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(stations):,} stations; {located:,} have coordinates, "
                f"{len(stations) - located:,} do not ({len(missing)} cities unmatched)."
            )
        )
        if missing:
            sample = ", ".join(f"{c}, {s}" for c, s in list(missing)[:10])
            self.stdout.write(f"Unmatched examples: {sample}")

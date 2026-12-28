from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from routing.models import FuelStation
from routing.services import geo
from routing.services.fuel import NoFeasiblePlan, plan_fuel_stops


def st(name, price):
    return SimpleNamespace(name=name, price=Decimal(price))


class FuelPlanTests(TestCase):
    def test_short_trip_needs_no_stop_with_full_tank(self):
        stops, gallons, cost = plan_fuel_stops([(100, st("A", "3.00"))], route_miles=400)
        self.assertEqual(stops, [])
        self.assertEqual(cost, Decimal(0))

    def test_buys_only_enough_to_reach_a_cheaper_station(self):
        # 900-mile trip. A at 300 ($4), B at 450 ($3). Start full (500 mi).
        cands = [(300, st("A", "4.00")), (450, st("B", "3.00"))]
        stops, gallons, cost = plan_fuel_stops(cands, route_miles=900)
        # From the origin we reach B (450) without buying; at B, the destination
        # (450 mi away) is in range, so buy just enough: 450 mi - 50 mi left = 40 gal.
        self.assertEqual([s.station.name for s in stops], ["B"])
        self.assertAlmostEqual(stops[0].gallons, 40.0)
        self.assertEqual(cost, Decimal("120.00"))

    def test_prefers_cheap_station_and_fills_up_there(self):
        # 1,150 miles. Cheap station at 200, expensive ones later.
        cands = [(200, st("Cheap", "2.50")), (600, st("Mid", "4.00")), (690, st("Pricey", "5.00"))]
        stops, gallons, cost = plan_fuel_stops(cands, route_miles=1150)
        self.assertEqual([s.station.name for s in stops], ["Cheap", "Mid", "Pricey"])
        # Fill up where it's cheap, buy as little as possible at the $5 station.
        self.assertEqual([s.gallons for s in stops], [20.0, 40.0, 5.0])
        self.assertEqual(cost, Decimal("235.00"))  # 20*2.50 + 40*4.00 + 5*5.00
        # Total fuel bought covers the miles beyond the starting tank.
        self.assertAlmostEqual(gallons, (1150 - 500) / 10, places=2)

    def test_gap_longer_than_range_raises(self):
        with self.assertRaises(NoFeasiblePlan):
            plan_fuel_stops([(100, st("A", "3.00"))], route_miles=1000)

    def test_total_bought_equals_fuel_needed_beyond_starting_tank(self):
        cands = [(m, st(f"S{m}", p)) for m, p in
                 [(150, "3.50"), (420, "3.10"), (610, "3.90"), (880, "2.95"), (1150, "3.30")]]
        stops, gallons, cost = plan_fuel_stops(cands, route_miles=1500)
        self.assertAlmostEqual(gallons, (1500 - 500) / 10, places=2)
        self.assertEqual(cost, sum(s.cost for s in stops))


class GeoTests(TestCase):
    def test_resample_spacing_and_total(self):
        pts = [(40.0, -100.0), (40.0, -99.0)]  # about 53 miles
        samples = geo.resample(pts, step_miles=1.0)
        self.assertAlmostEqual(samples[-1][2], geo.haversine(40, -100, 40, -99), places=3)
        self.assertGreater(len(samples), 50)

    def test_stations_near_route(self):
        samples = geo.resample([(40.0, -100.0), (40.0, -98.0)], 1.0)
        near = SimpleNamespace(lat=40.05, lng=-99.0)   # ~3.5 miles off
        far = SimpleNamespace(lat=41.0, lng=-99.0)     # ~69 miles off
        matched = geo.stations_near_route(samples, [near, far], max_off_route_miles=10)
        self.assertEqual([m[2] for m in matched], [near])


def fake_ors_response(url, *args, **kwargs):
    """Stand-in for requests.get/post: a straight route due west along lat 40."""
    resp = MagicMock(status_code=200)
    if "photon" in url:
        text = kwargs["params"]["q"]
        lng = -90.0 if text == "Eastville" else -105.0
        resp.json.return_value = {"features": [{
            "geometry": {"coordinates": [lng, 40.0]},
            "properties": {"name": text, "state": "Test", "country": "United States",
                           "countrycode": "US"}}]}
    else:
        coords = [[-90.0 - i * 0.5, 40.0] for i in range(31)]  # -90 to -105
        miles = geo.haversine(40, -90, 40, -105)
        resp.json.return_value = {"features": [{
            "geometry": {"coordinates": coords},
            "properties": {"summary": {"distance": miles * 1609.344, "duration": miles / 60 * 3600}}}]}
    return resp


@override_settings(ORS_API_KEY="test-key")
class RouteApiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        call_command("createcachetable", verbosity=0)

    def setUp(self):
        cache.clear()
        # Stations every ~100 miles along the route, alternating prices.
        for i, lng in enumerate([-91.5, -93.4, -95.3, -97.2, -99.1, -101.0, -102.9]):
            FuelStation.objects.create(
                opis_id=i, name=f"Stop {i}", address="I-80", city="Town", state="NE",
                price=Decimal("3.00") if i % 2 else Decimal("3.80"), lat=40.02, lng=lng)

    @patch("routing.services.ors.requests.post", side_effect=fake_ors_response)
    @patch("routing.services.ors.requests.get", side_effect=fake_ors_response)
    def test_plan_route_and_cache(self, mock_get, mock_post):
        res = self.client.post("/api/route/", {"start": "Eastville", "finish": "Westville"},
                               content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["meta"]["ors_calls"], 3)
        self.assertGreater(body["distance_miles"], 700)
        self.assertGreaterEqual(len(body["fuel_stops"]), 1)
        self.assertTrue(all(s["price_per_gallon"] == "3.000" for s in body["fuel_stops"]))
        self.assertIn("map_url", body)

        again = self.client.get("/api/route/", {"start": "Eastville", "finish": "Westville"})
        self.assertEqual(again.json()["meta"]["ors_calls"], 0)  # served from cache

        page = self.client.get(body["map_url"])
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "leaflet")

    @patch("routing.services.ors.requests.post", side_effect=fake_ors_response)
    def test_latlng_input_uses_one_call(self, mock_post):
        res = self.client.post("/api/route/", {"start": "40,-90", "finish": "40,-105"},
                               content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["meta"]["ors_calls"], 1)

    def test_rejects_location_outside_usa(self):
        res = self.client.post("/api/route/", {"start": "48.85,2.35", "finish": "40,-105"},
                               content_type="application/json")
        self.assertEqual(res.status_code, 400)

    def test_validation_error(self):
        res = self.client.post("/api/route/", {"start": "Dallas"}, content_type="application/json")
        self.assertEqual(res.status_code, 400)

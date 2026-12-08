from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIClient

from api.services.geo import LatLon
from api.services.geocoding import GeocodingError
from api.services.routing import Route
from api.services.stations import Station, StationIndex

# Straight-ish line north from Dallas: (lon, lat) every ~1 degree (~69 mi).
COORDS = [(-96.8, 32.8 + i) for i in range(12)]  # ~760 miles
FAKE_INDEX = StationIndex(
    [
        Station("1", "Cheap Stop", "I-35", "Wichita", "KS", 2.90, 37.7, -96.8),
        Station("2", "Pricey Stop", "I-35", "Oklahoma City", "OK", 3.90, 35.5, -96.8),
        Station("3", "Far Away", "I-10", "Phoenix", "AZ", 2.50, 33.4, -112.0),
    ]
)


def fake_geocode(query):
    points = {
        "Dallas, TX": (LatLon(32.8, -96.8), "Dallas, Texas, United States"),
        "Denver, CO": (LatLon(43.8, -96.8), "Denver, Colorado, United States"),
    }
    if query not in points:
        raise GeocodingError(f"Could not find '{query}' in the USA.")
    return points[query]


class RouteApiTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def _post(self, payload):
        route = Route(distance_miles=760.0, duration_seconds=36000, coordinates=COORDS)
        with (
            patch("api.views.geocode", side_effect=fake_geocode),
            patch("api.views.fetch_route", return_value=route) as mock_route,
            patch("api.views.get_station_index", return_value=FAKE_INDEX),
        ):
            response = self.client.post("/api/route/", payload, format="json")
        return response, mock_route

    def test_route_success_and_single_routing_call(self):
        response, mock_route = self._post(
            {"start": "Dallas, TX", "finish": "Denver, CO"}
        )
        self.assertEqual(response.status_code, 200)
        mock_route.assert_called_once()  # exactly one OSRM call
        body = response.json()
        self.assertEqual(body["distance_miles"], 760.0)
        self.assertEqual(body["route"]["type"], "LineString")
        self.assertTrue(body["fuel_stops"])
        # The far-away Phoenix station must never be selected.
        self.assertNotIn("Far Away", [s["name"] for s in body["fuel_stops"]])
        self.assertGreater(body["total_fuel_cost"], 0)
        self.assertEqual(body["assumptions"]["vehicle_range_miles"], 500)

    def test_unknown_location_is_400(self):
        response, _ = self._post({"start": "Atlantis", "finish": "Denver, CO"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "location_not_found")

    def test_missing_fields_is_400(self):
        response = self.client.post("/api/route/", {"start": "Dallas, TX"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_health(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.json()["stations_loaded"], 1000)

    def test_coordinate_input_skips_geocoding(self):
        route = Route(distance_miles=760.0, duration_seconds=36000, coordinates=COORDS)
        with (
            patch("api.views.geocode") as mock_geocode,
            patch("api.views.fetch_route", return_value=route),
            patch("api.views.get_station_index", return_value=FAKE_INDEX),
        ):
            response = self.client.post(
                "/api/route/",
                {
                    "start": {"lat": 32.8, "lng": -96.8},
                    "finish": {"lat": 43.8, "lng": -96.8},
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        mock_geocode.assert_not_called()

    def test_demo_page_loads(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Optimal Fuel Stops")

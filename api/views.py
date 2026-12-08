"""POST /api/route/  {"start": "Dallas, TX", "finish": "Denver, CO"}

Also accepts GET /api/route/?start=Dallas,TX&finish=Denver,CO and an
optional ``initial_fuel_gallons`` (0-50, default 50 = full tank).

Per request this makes at most three external calls: two Nominatim
geocodes (cached) and exactly one OSRM routing call. Station lookup and
the fuel optimisation are fully in-memory.
"""
from __future__ import annotations

from django.views.generic import TemplateView
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .services.fuel import MPG, RANGE_MILES, TANK_GALLONS, UnreachableRouteError, plan_fuel_stops
from .services.geo import LatLon, simplify_polyline
from .services.geocoding import GeocodingError, UpstreamError, geocode
from .services.routing import NoRouteError, fetch_route
from .services.stations import CORRIDOR_MILES, get_station_index


class LocationField(serializers.Field):
    """A place string ("Dallas, TX") or coordinates {"lat": .., "lng": ..}.

    Returns {"query": str, "point": LatLon | None}; coordinates skip
    geocoding entirely.
    """

    def to_internal_value(self, data):
        if isinstance(data, dict):
            try:
                lat = float(data["lat"])
                lon = float(data.get("lng", data.get("lon")))
            except (KeyError, TypeError, ValueError):
                raise serializers.ValidationError(
                    'Coordinates must look like {"lat": 32.78, "lng": -96.80}.'
                )
            # Rough USA bounding box (incl. AK/HI/PR); OSRM does the rest.
            if not (15.0 <= lat <= 72.0 and -180.0 <= lon <= -60.0):
                raise serializers.ValidationError(
                    "Coordinates must be in the USA."
                )
            return {"query": f"{lat},{lon}", "point": LatLon(lat=lat, lon=lon)}
        if isinstance(data, str) and data.strip():
            if len(data) > 200:
                raise serializers.ValidationError("Location is too long.")
            return {"query": data.strip(), "point": None}
        raise serializers.ValidationError(
            'Use a place string like "Dallas, TX" or {"lat": .., "lng": ..}.'
        )

    def to_representation(self, value):
        return value["query"]


class RouteRequestSerializer(serializers.Serializer):
    start = LocationField()
    finish = LocationField()
    initial_fuel_gallons = serializers.FloatField(
        required=False, default=TANK_GALLONS, min_value=0, max_value=TANK_GALLONS
    )


def _error(message: str, code: str, http_status: int) -> Response:
    return Response(
        {"error": {"code": code, "message": message}}, status=http_status
    )


class HealthView(APIView):
    def get(self, request):
        return Response(
            {"status": "ok", "stations_loaded": len(get_station_index())}
        )


class RouteView(APIView):
    def get(self, request):
        return self._handle(request.query_params)

    def post(self, request):
        return self._handle(request.data)

    def _handle(self, data) -> Response:
        serializer = RouteRequestSerializer(data=data)
        if not serializer.is_valid():
            return Response(
                {"error": {"code": "invalid_request", "message": serializer.errors}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        start_loc = serializer.validated_data["start"]
        finish_loc = serializer.validated_data["finish"]
        start_q, finish_q = start_loc["query"], finish_loc["query"]
        initial_fuel = serializer.validated_data["initial_fuel_gallons"]
        if start_q.lower() == finish_q.lower():
            return _error(
                "Start and finish must be different places.",
                "same_location",
                status.HTTP_400_BAD_REQUEST,
            )

        try:
            if start_loc["point"] is not None:
                start_point, start_display = start_loc["point"], start_q
            else:
                start_point, start_display = geocode(start_q)
            if finish_loc["point"] is not None:
                finish_point, finish_display = finish_loc["point"], finish_q
            else:
                finish_point, finish_display = geocode(finish_q)
            route = fetch_route(start_point, finish_point)
        except GeocodingError as exc:
            return _error(str(exc), "location_not_found", status.HTTP_400_BAD_REQUEST)
        except NoRouteError as exc:
            return _error(str(exc), "no_route", status.HTTP_422_UNPROCESSABLE_ENTITY)
        except UpstreamError as exc:
            return _error(str(exc), "upstream_unavailable", status.HTTP_502_BAD_GATEWAY)

        candidates = get_station_index().candidates_along_route(route.coordinates)
        try:
            plan = plan_fuel_stops(
                candidates,
                route.distance_miles,
                initial_fuel_gallons=initial_fuel,
            )
        except UnreachableRouteError as exc:
            return _error(
                str(exc), "unreachable_gap", status.HTTP_422_UNPROCESSABLE_ENTITY
            )

        simplified = simplify_polyline(route.coordinates)
        fuel_stops = [
            {
                "name": stop.candidate.name,
                "address": stop.candidate.address,
                "city": stop.candidate.city,
                "state": stop.candidate.state,
                "price_per_gallon": round(stop.candidate.price_per_gallon, 4),
                "lat": stop.candidate.lat,
                "lon": stop.candidate.lon,
                "mile_marker": round(stop.candidate.mile_marker, 1),
                "detour_miles": round(stop.candidate.detour_miles, 1),
                "gallons_purchased": round(stop.gallons_purchased, 2),
                "cost": round(stop.cost, 2),
            }
            for stop in plan.stops
        ]
        return Response(
            {
                "start": {
                    "query": start_q,
                    "display_name": start_display,
                    "lat": start_point.lat,
                    "lon": start_point.lon,
                },
                "finish": {
                    "query": finish_q,
                    "display_name": finish_display,
                    "lat": finish_point.lat,
                    "lon": finish_point.lon,
                },
                "distance_miles": round(route.distance_miles, 1),
                "duration_seconds": round(route.duration_seconds),
                "duration_hours": round(route.duration_seconds / 3600, 2),
                "route": {
                    "type": "LineString",
                    "coordinates": [[lon, lat] for lon, lat in simplified],
                },
                "fuel_stops": fuel_stops,
                "total_fuel_cost": round(plan.total_fuel_cost, 2),
                "total_gallons_purchased": round(plan.total_gallons_purchased, 2),
                "total_gallons_consumed": round(route.distance_miles / MPG, 2),
                "ending_fuel_gallons": round(plan.ending_fuel_gallons, 2),
                "candidate_stations_considered": len(candidates),
                "assumptions": {
                    "vehicle_range_miles": RANGE_MILES,
                    "fuel_economy_mpg": MPG,
                    "tank_capacity_gallons": TANK_GALLONS,
                    "initial_fuel_gallons": initial_fuel,
                    "initial_fuel_note": (
                        "Vehicle starts with initial_fuel_gallons (default: "
                        "full tank). Its cost is not counted; "
                        "total_fuel_cost is fuel bought en route only."
                    ),
                    "station_coordinates": (
                        "Source CSV has no coordinates; stations are placed "
                        "at their city/state centroid (US Census Gazetteer). "
                        f"Only stations within {CORRIDOR_MILES:g} miles of "
                        "the route are considered, and detour driving to a "
                        "station is not added to route distance."
                    ),
                },
            }
        )


class DemoView(TemplateView):
    """GET / -- Leaflet map demo (form + route + fuel stops)."""

    template_name = "api/demo.html"

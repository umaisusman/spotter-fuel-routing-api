"""Routing via the public OSRM demo server: exactly one call per request."""
from __future__ import annotations

import os
from dataclasses import dataclass

import requests

from .geo import LatLon
from .geocoding import USER_AGENT, UpstreamError

OSRM_BASE = os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org")
METERS_PER_MILE = 1609.344


class NoRouteError(Exception):
    """OSRM found no driving route (client error, 422)."""


@dataclass
class Route:
    distance_miles: float
    duration_seconds: float
    coordinates: list[tuple[float, float]]  # (lon, lat), full geometry


def fetch_route(start: LatLon, finish: LatLon) -> Route:
    url = (
        f"{OSRM_BASE}/route/v1/driving/"
        f"{start.lon},{start.lat};{finish.lon},{finish.lat}"
    )
    try:
        resp = requests.get(
            url,
            params={"overview": "full", "geometries": "geojson", "steps": "false"},
            headers={"User-Agent": USER_AGENT},
            timeout=20,
        )
        payload = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(f"Routing service unavailable: {exc}") from exc

    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise NoRouteError(
            f"No driving route found ({payload.get('code', 'unknown error')})."
        )
    route = payload["routes"][0]
    coords = [(float(lon), float(lat)) for lon, lat in route["geometry"]["coordinates"]]
    return Route(
        distance_miles=route["distance"] / METERS_PER_MILE,
        duration_seconds=float(route["duration"]),
        coordinates=coords,
    )

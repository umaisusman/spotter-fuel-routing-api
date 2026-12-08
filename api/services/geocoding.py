"""Geocoding via OpenStreetMap Nominatim (one call per distinct place).

Results are cached in-process (and via Django's cache) so repeat requests
for the same city do not re-hit Nominatim, per its usage policy. A proper
User-Agent is always sent.
"""
from __future__ import annotations

import hashlib
import os
import threading

import requests
from django.core.cache import cache

from .geo import LatLon

NOMINATIM_URL = os.environ.get(
    "NOMINATIM_URL", "https://nominatim.openstreetmap.org/search"
)
USER_AGENT = os.environ.get(
    "GEOCODER_USER_AGENT", "SpotterFuelRouteAssessment/1.0 (local development)"
)


class GeocodingError(Exception):
    """Location not found / not in the USA (client error)."""


class UpstreamError(Exception):
    """Geocoding or routing service failed (502)."""


_local_cache: dict[str, LatLon] = {}
_lock = threading.Lock()


def geocode(query: str) -> tuple[LatLon, str]:
    """Return (coordinates, display_name) for a US place string."""
    digest = hashlib.sha256(query.strip().lower().encode()).hexdigest()
    key = f"geocode:{digest}"
    with _lock:
        hit = _local_cache.get(key)
    if hit is not None:
        return hit, query
    cached = cache.get(key)
    if cached:
        point = LatLon(lat=cached[0], lon=cached[1])
        with _lock:
            _local_cache[key] = point
        return point, cached[2]

    try:
        resp = requests.get(
            NOMINATIM_URL,
            params={
                "q": query,
                "format": "jsonv2",
                "limit": 1,
                "addressdetails": 1,
                "countrycodes": "us",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise UpstreamError(f"Geocoding service unavailable: {exc}") from exc

    if not results:
        raise GeocodingError(
            f"Could not find '{query}' in the USA. "
            "Try a format like 'Dallas, TX'."
        )
    top = results[0]
    country = (top.get("address") or {}).get("country_code", "us")
    if country != "us":
        raise GeocodingError(f"'{query}' is not in the USA.")
    point = LatLon(lat=float(top["lat"]), lon=float(top["lon"]))
    display = top.get("display_name", query)
    cache.set(key, (point.lat, point.lon, display), timeout=60 * 60 * 24)
    with _lock:
        _local_cache[key] = point
    return point, display

"""Small geographic helpers (haversine, polyline resampling/simplification)."""
from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_RADIUS_MILES = 3958.7613


@dataclass(frozen=True)
class LatLon:
    lat: float
    lon: float


def haversine_miles(a: LatLon, b: LatLon) -> float:
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = lat2 - lat1
    dlon = math.radians(b.lon - a.lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(h)))


def cumulative_miles(coords: list[tuple[float, float]]) -> list[float]:
    """coords are (lon, lat) GeoJSON order; returns cumulative miles per point."""
    out = [0.0]
    for (lon1, lat1), (lon2, lat2) in zip(coords, coords[1:]):
        out.append(out[-1] + haversine_miles(LatLon(lat1, lon1), LatLon(lat2, lon2)))
    return out


def resample_polyline(
    coords: list[tuple[float, float]], step_miles: float = 1.0
) -> list[tuple[float, float, float]]:
    """Return [(lon, lat, mile_marker), ...] sampled every ``step_miles``.

    The final point is always included. Sampling (rather than projecting onto
    every OSRM segment) bounds station-projection work while keeping the
    mile-marker error well under a mile -- smaller than the city-centroid
    error in the station coordinates themselves.
    """
    if not coords:
        return []
    cum = cumulative_miles(coords)
    total = cum[-1]
    samples: list[tuple[float, float, float]] = []
    target = 0.0
    i = 1
    while target < total and i < len(coords):
        while i < len(coords) and cum[i] < target:
            i += 1
        if i >= len(coords):
            break
        seg = cum[i] - cum[i - 1]
        frac = 0.0 if seg == 0 else (target - cum[i - 1]) / seg
        lon = coords[i - 1][0] + frac * (coords[i][0] - coords[i - 1][0])
        lat = coords[i - 1][1] + frac * (coords[i][1] - coords[i - 1][1])
        samples.append((lon, lat, target))
        target += step_miles
    samples.append((coords[-1][0], coords[-1][1], total))
    return samples


def simplify_polyline(
    coords: list[tuple[float, float]], tolerance_deg: float = 0.001
) -> list[tuple[float, float]]:
    """Iterative Douglas-Peucker in degree space (~100 m at US latitudes).

    Keeps the map payload small without visibly changing the route line.
    """
    if len(coords) <= 2:
        return list(coords)
    keep = [False] * len(coords)
    keep[0] = keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi <= lo + 1:
            continue
        x1, y1 = coords[lo]
        x2, y2 = coords[hi]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy)
        worst, worst_i = -1.0, -1
        for i in range(lo + 1, hi):
            x, y = coords[i]
            dist = (
                abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm
                if norm
                else math.hypot(x - x1, y - y1)
            )
            if dist > worst:
                worst, worst_i = dist, i
        if worst > tolerance_deg and worst_i > 0:
            keep[worst_i] = True
            stack.append((lo, worst_i))
            stack.append((worst_i, hi))
    return [c for c, k in zip(coords, keep) if k]

"""Station index: preloaded once at startup, queried by spatial grid.

``data/stations.json`` is generated offline by
``scripts/build_station_index.py`` (the source CSV has no coordinates, so
stations are placed at their city/state centroid from the US Census
Gazetteer -- see README). No CSV parsing or external calls happen per
request; the index is a dict of 1-degree grid cells.
"""
from __future__ import annotations

import json
import math
import threading
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from .fuel import Candidate
from .geo import LatLon, haversine_miles, resample_polyline

CORRIDOR_MILES = 15.0


@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    address: str
    city: str
    state: str
    price_per_gallon: float
    lat: float
    lon: float


class StationIndex:
    def __init__(self, stations: list[Station]):
        self.stations = stations
        self._grid: dict[tuple[int, int], list[Station]] = {}
        for station in stations:
            self._grid.setdefault(self._cell(station.lat, station.lon), []).append(station)

    @staticmethod
    def _cell(lat: float, lon: float) -> tuple[int, int]:
        return (math.floor(lat), math.floor(lon))

    def __len__(self) -> int:
        return len(self.stations)

    def candidates_along_route(
        self,
        coordinates: list[tuple[float, float]],
        corridor_miles: float = CORRIDOR_MILES,
    ) -> list[Candidate]:
        """Stations within ``corridor_miles`` of the polyline, projected to
        a mile marker (distance along the route of the nearest point)."""
        samples = resample_polyline(coordinates, step_miles=1.0)
        if not samples:
            return []

        # Route-sample grid so each station only checks nearby samples.
        sample_grid: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
        for sample in samples:
            sample_grid.setdefault(self._cell(sample[1], sample[0]), []).append(sample)

        # Stations in grid cells the route passes through (plus neighbours,
        # since the corridor can cross a cell boundary).
        cells: set[tuple[int, int]] = set()
        for lon, lat, _ in samples:
            ci, cj = self._cell(lat, lon)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    cells.add((ci + di, cj + dj))

        candidates: list[Candidate] = []
        for cell in cells:
            for station in self._grid.get(cell, ()):
                nearest = self._nearest_sample(station, sample_grid)
                if nearest is None:
                    continue
                distance, mile_marker = nearest
                if distance <= corridor_miles:
                    candidates.append(
                        Candidate(
                            name=station.name,
                            city=station.city,
                            state=station.state,
                            price_per_gallon=station.price_per_gallon,
                            lat=station.lat,
                            lon=station.lon,
                            mile_marker=mile_marker,
                            detour_miles=distance,
                            address=station.address,
                            station_id=station.station_id,
                        )
                    )
        candidates.sort(key=lambda c: c.mile_marker)
        return candidates

    def _nearest_sample(self, station, sample_grid):
        ci, cj = self._cell(station.lat, station.lon)
        best: tuple[float, float] | None = None
        origin = LatLon(station.lat, station.lon)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for lon, lat, mile in sample_grid.get((ci + di, cj + dj), ()):
                    dist = haversine_miles(origin, LatLon(lat, lon))
                    if best is None or dist < best[0]:
                        best = (dist, mile)
        return best


_index: StationIndex | None = None
_lock = threading.Lock()


def get_station_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                path = Path(settings.STATIONS_JSON_PATH)
                payload = json.loads(path.read_text())
                rows = payload["stations"] if isinstance(payload, dict) else payload
                _index = StationIndex(
                    [
                        Station(
                            station_id=str(r["id"]),
                            name=r["name"],
                            address=r.get("address", ""),
                            city=r["city"],
                            state=r["state"],
                            price_per_gallon=float(r["price"]),
                            lat=float(r["lat"]),
                            lon=float(r["lon"]),
                        )
                        for r in rows
                    ]
                )
    return _index

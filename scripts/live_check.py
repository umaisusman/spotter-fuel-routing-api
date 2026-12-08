#!/usr/bin/env python3
"""Live end-to-end check against real Nominatim + OSRM (needs network).

Usage: python scripts/live_check.py ["Dallas, TX"] ["Denver, CO"]
Writes the full JSON response to examples/ and prints a summary + timing.
"""
import json
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from rest_framework.test import APIClient  # noqa: E402


def main() -> int:
    start = sys.argv[1] if len(sys.argv) > 1 else "Dallas, TX"
    finish = sys.argv[2] if len(sys.argv) > 2 else "Denver, CO"
    client = APIClient()
    t0 = time.perf_counter()
    response = client.post(
        "/api/route/", {"start": start, "finish": finish}, format="json"
    )
    elapsed = time.perf_counter() - t0
    body = response.json()
    print(f"HTTP {response.status_code} in {elapsed:.2f}s")
    if response.status_code != 200:
        print(json.dumps(body, indent=2))
        return 1
    print(
        f"{start} -> {finish}: {body['distance_miles']} mi, "
        f"{body['duration_hours']} h, "
        f"{body['candidate_stations_considered']} candidate stations, "
        f"{len(body['route']['coordinates'])} route points"
    )
    for stop in body["fuel_stops"]:
        print(
            f"  mile {stop['mile_marker']:>6}: {stop['name']} "
            f"({stop['city']}, {stop['state']}) @ ${stop['price_per_gallon']:.3f} "
            f"buy {stop['gallons_purchased']} gal = ${stop['cost']}"
        )
    print(
        f"  total purchased {body['total_gallons_purchased']} gal, "
        f"total_fuel_cost ${body['total_fuel_cost']}, "
        f"consumed {body['total_gallons_consumed']} gal, "
        f"ending fuel {body['ending_fuel_gallons']} gal"
    )
    slug = "_".join(
        "".join(ch if ch.isalnum() else "_" for ch in part.lower()).strip("_")
        for part in (start, finish)
    )
    out = BASE / "examples" / f"{slug}_response.json"
    out.write_text(json.dumps(body, indent=2))
    print(f"Full response written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

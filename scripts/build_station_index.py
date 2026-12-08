#!/usr/bin/env python3
"""Build data/stations.json from the assessment CSV.

The CSV has no coordinates, so each station is placed at the centroid of
its city/state from the US Census Bureau 2024 Gazetteer place file
(downloaded once, cached under data/.cache/). Matching is case-insensitive
with normalisation for Census name forms ("Indianapolis city (balance)",
"Augusta-Richmond County consolidated government (balance)",
"Town of Pecos city", "Boise City city", "Mc Calla" vs "McCalla", ...).

Usage:  python scripts/build_station_index.py
Prints the match rate; unmatched stations are excluded and counted in the
output metadata (they are mostly Canadian rows and unincorporated places
with no Census place entry).
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CSV_PATH = BASE / "data" / "fuel-prices-for-be-assessment.csv"
OUT_PATH = BASE / "data" / "stations.json"
CACHE = BASE / "data" / ".cache" / "2024_Gaz_place_national.zip"
GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2024_Gazetteer/2024_Gaz_place_national.zip"
)

SUFFIXES = [
    "consolidated government", "metro government", "unified government",
    "city and borough", "urban county", "municipality", "comunidad",
    "zona urbana", "township", "borough", "village", "county", "city",
    "town", "cdp",
]


def norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", text.strip().lower())
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\bsaint\b", "st", text)
    text = re.sub(r"\bft\b", "fort", text)
    text = re.sub(r"\bmt\b", "mount", text)
    return text


def gazetteer_index() -> dict[tuple[str, str], tuple[float, float]]:
    if not CACHE.exists():
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading Census Gazetteer from {GAZETTEER_URL} ...")
        urllib.request.urlretrieve(GAZETTEER_URL, CACHE)
    with zipfile.ZipFile(CACHE) as zf:
        text = zf.read(zf.namelist()[0]).decode("utf-8", errors="replace")

    index: dict[tuple[str, str], tuple[float, float]] = {}

    def add(name: str, state: str, lat: float, lon: float) -> None:
        for key_name in {norm(name), norm(name).replace(" ", "")}:
            index.setdefault((key_name, state), (lat, lon))

    for line in text.splitlines()[1:]:
        fields = [f.strip() for f in line.split("\t")]
        if len(fields) < 12:
            continue
        state, name = fields[0].upper(), fields[3]
        lat, lon = float(fields[10]), float(fields[11])

        base = re.sub(r"\s*\([^)]*\)\s*$", "", name)          # "(balance)"
        base = re.sub(r"^(Town|City|Village) of ", "", base)  # "Town of Pecos"
        add(base, state, lat, lon)                            # "Carson City"
        stripped = base
        while True:  # "Boise City city" -> "Boise City" -> "Boise"
            for suffix in SUFFIXES:
                if stripped.lower().endswith(" " + suffix) and len(stripped) > len(suffix) + 1:
                    stripped = stripped[: -(len(suffix) + 1)]
                    add(stripped, state, lat, lon)            # "Dallas"
                    break
            else:
                break
        if "-" in stripped:  # "Augusta-Richmond" -> also "Augusta"
            add(stripped.split("-")[0], state, lat, lon)
    return index


def main() -> int:
    gaz = gazetteer_index()
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))

    # Dedupe: same OPIS ID repeats (sometimes under a slightly different
    # name). Keep the cheapest row per ID.
    by_id: dict[str, dict] = {}
    for row in rows:
        sid = row["OPIS Truckstop ID"].strip()
        price = float(row["Retail Price"])
        if sid not in by_id or price < float(by_id[sid]["Retail Price"]):
            by_id[sid] = row
    deduped = list(by_id.values())

    stations, unmatched = [], []
    for row in deduped:
        city, state = row["City"].strip(), row["State"].strip().upper()
        hit = gaz.get((norm(city), state)) or gaz.get(
            (norm(city).replace(" ", ""), state)
        )
        if hit is None:
            unmatched.append((city, state))
            continue
        stations.append(
            {
                "id": row["OPIS Truckstop ID"].strip(),
                "name": row["Truckstop Name"].strip().title(),
                "address": row["Address"].strip(),
                "city": city,
                "state": state,
                "price": round(float(row["Retail Price"]), 4),
                "lat": hit[0],
                "lon": hit[1],
            }
        )

    stations.sort(key=lambda s: (s["state"], s["city"], s["name"]))
    payload = {
        "metadata": {
            "source_csv": CSV_PATH.name,
            "coordinate_source": "US Census Bureau 2024 Gazetteer place centroids (city/state)",
            "csv_rows": len(rows),
            "deduped_stations": len(deduped),
            "matched_stations": len(stations),
            "match_rate": round(len(stations) / len(deduped), 4) if deduped else 0,
            "unmatched_stations": len(unmatched),
            "unmatched_top": Counter(unmatched).most_common(15),
        },
        "stations": stations,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=1))
    meta = payload["metadata"]
    print(
        f"CSV rows {meta['csv_rows']} -> deduped {meta['deduped_stations']} "
        f"-> matched {meta['matched_stations']} "
        f"({meta['match_rate']:.1%}), unmatched {meta['unmatched_stations']}"
    )
    print("Top unmatched:", meta["unmatched_top"][:10])
    print(f"Wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

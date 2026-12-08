# Spotter Backend Assessment — Optimal Fuel Stops API

Django REST API that takes a start and finish location in the USA, fetches
the driving route, and works out the **minimum-cost fuel stops** for a
vehicle with a **500-mile range** and **10 mpg** (50-gallon tank), using
the supplied fuel-price CSV.

**Author:** Muhammad Umais Usman

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start": "Dallas, TX", "finish": "Denver, CO"}'
# GET also works: /api/route/?start=Dallas,TX&finish=Denver,CO
# Coordinates also work (skips geocoding):
#   {"start": {"lat": 32.7767, "lng": -96.797}, "finish": {"lat": 39.7392, "lng": -104.9903}}
# Health check:   /api/health/
# Map demo:       open http://127.0.0.1:8000/ (Leaflet: route + fuel stops)
# Postman:        import postman_collection.json ({{base_url}} variable)
```

No database setup or migrations are needed (the API is stateless; SQLite
is configured only because Django expects a database).

## Example (real captured output)

`POST /api/route/ {"start": "Dallas, TX", "finish": "Denver, CO"}` —
full response saved in `examples/dallas_denver_response.json`
(reproduce with `python scripts/live_check.py`):

```json
{
  "start": {"query": "Dallas, TX", "display_name": "Dallas, Dallas County, Texas, United States", "lat": 32.7762719, "lon": -96.7968559},
  "finish": {"query": "Denver, CO", "display_name": "Denver, Colorado, United States", "lat": 39.7392364, "lon": -104.984862},
  "distance_miles": 795.2,
  "duration_hours": 14.34,
  "route": {"type": "LineString", "coordinates": [[-96.79675, 32.775945], "... 419 points total, simplified for the map"]},
  "fuel_stops": [
    {"name": "7-Eleven #218", "city": "Harrold", "state": "TX", "price_per_gallon": 2.687,
     "mile_marker": 174.0, "gallons_purchased": 17.4, "cost": 46.76},
    {"name": "Quiktrip #7914", "city": "Amarillo", "state": "TX", "price_per_gallon": 2.846,
     "mile_marker": 366.0, "gallons_purchased": 12.12, "cost": 34.5}
  ],
  "total_fuel_cost": 81.26,
  "total_gallons_purchased": 29.52,
  "total_gallons_consumed": 79.52,
  "ending_fuel_gallons": 0.0,
  "candidate_stations_considered": 133
}
```

(Each stop also carries `address`, `lat`, `lon` and `detour_miles`; the
response also carries an `assumptions` object — see below. Sanity check:
79.52 gal consumed − 50 gal initial tank = 29.52 gal purchased, arriving
empty, which is exactly what a cost-minimising plan should do.)

## How it works

```
POST /api/route/
  ├─ geocode start + finish     Nominatim, countrycodes=us, cached
  ├─ ONE routing call           OSRM: /route/v1/driving/{lon,lat};{lon,lat}
  │                             ?overview=full&geometries=geojson
  ├─ station corridor filter    in-memory spatial grid (preloaded at startup)
  └─ optimal fuel plan          classic lookahead algorithm (below)
```

Per request there are at most **3 external calls** (2 cached geocodes +
exactly 1 OSRM call; a test asserts the single routing call). Everything
else is in-memory, so response time is dominated by OSRM/Nominatim
(~2–6 s observed for Dallas→Denver from a cold cache, including the
public OSRM demo server's latency; the station lookup + optimisation
itself is milliseconds).

### The station data problem

The CSV (`data/fuel-prices-for-be-assessment.csv`, 8,151 rows) has **no
coordinates** — only city/state. Geocoding 8k stations through Nominatim
at request time (or even once, at 1 req/s) is not viable, so
`scripts/build_station_index.py` enriches the data **offline, once**:

1. Dedupe by OPIS Truckstop ID (8,151 rows → **6,738** stations; the
   cheapest row wins when an ID repeats).
2. Match `City + State` (case-insensitive, with normalisation for Census
   name forms like "Indianapolis city (balance)",
   "Augusta-Richmond County consolidated government (balance)",
   "Boise City city", "Mc Calla" vs "McCalla") against the **US Census
   Bureau 2024 Gazetteer** place centroids.
3. Write `data/stations.json`, which is loaded once at startup into a
   1°×1° spatial grid.

**Match rate: 6,332 / 6,738 = 94.0%.** The 406 unmatched are mostly
Canadian rows (Calgary AB, Mississauga ON, …) and unincorporated places /
NJ townships with no Census *place* entry; they are excluded and counted
in the `metadata` block of `stations.json`. Rebuild any time with
`python scripts/build_station_index.py` (downloads the Gazetteer once,
cached under `data/.cache/`).

### Corridor filter + projection

The OSRM polyline is resampled every 1 mile; stations in grid cells near
the route whose nearest sampled point is within **15 miles** become
candidates, each projected to a **mile marker** (distance along the
route). Several stations share a city centroid, so at (nearly) the same
mile marker only the cheapest is kept — it dominates the rest.

### Optimal fuel algorithm

Classic "gas station problem" lookahead, provably optimal for a fixed
route when stopping itself is free:

> At each station, look ahead within one tank range. Buy only enough fuel
> to reach the next **cheaper** station (or the destination), capped by
> tank capacity. Buying more at a higher price can never help — those
> gallons could be bought cheaper later; buying less forces a purchase
> at a station that is no cheaper.

Complexity **O(n²)** worst case for n candidates (n ≈ 133 for
Dallas→Denver, 509 for LA→NY — trivial). Feasibility is checked first:
any gap between consecutive fueling opportunities over 500 miles returns
`422 unreachable_gap` instead of a plan that strands the driver.

One visible consequence: on long routes with gradually falling prices
the pure optimum includes some small top-ups (there is no per-stop cost
in the brief). Adding a stop penalty would turn this into a DP; the
lookahead is the right answer for the stated objective.

## Assumptions (also returned in every response)

- **Starts with a full tank** (50 gal). `total_fuel_cost` counts only
  fuel bought en route; the initial tank is not charged. Override with
  `"initial_fuel_gallons": 0–50` in the request.
- Station coordinates are **city/state centroids**, not exact truck-stop
  locations (the CSV has none), so a stop's `lat/lon`/`detour_miles` are
  approximate and detour driving is not added to route distance. The
  15-mile corridor bounds this error.
- Prices are taken as-is from the CSV; the cheapest station at a given
  location is assumed available.
- Locations must be in the USA (`countrycodes=us`); anything else is a
  `400 location_not_found`.

## Errors

| Case | Status | `error.code` |
|---|---|---|
| Missing/invalid fields, same start & finish | 400 | `invalid_request` / `same_location` |
| Place not found in the USA | 400 | `location_not_found` |
| No driving route | 422 | `no_route` |
| >500-mile gap with no fuel | 422 | `unreachable_gap` |
| Nominatim/OSRM down | 502 | `upstream_unavailable` |

## Tests

```bash
python manage.py test   # 13 tests
```

- `api/tests/test_fuel.py` — algorithm: cheaper-ahead logic, fill-up when
  prices rise ahead, range/bookkeeping invariants, unreachable gaps
  (including low initial fuel), cheapest-at-same-location.
- `api/tests/test_api.py` — API with mocked geocoding/routing (asserts
  exactly one routing call, off-route stations excluded, 400s, health,
  coordinate input skipping geocoding, demo page).

Live verification (real Nominatim + OSRM, needs network):
`python scripts/live_check.py "Dallas, TX" "Denver, CO"` — also verified
Los Angeles, CA → New York, NY (2,793.6 mi, 509 candidates, 16 stops,
$693.15 purchased on top of the initial full tank).

## Project layout

```
config/            Django settings/urls (env-driven, see .env.example)
api/views.py       POST/GET /api/route/, GET /api/health/, GET / map demo
api/templates/     Leaflet demo page (form, route line, stop markers/table)
postman_collection.json  ready-to-import API collection
Dockerfile / Procfile / render.yaml  deploy configs (gunicorn + whitenoise)
api/services/
  geocoding.py     Nominatim + cache, USA validation
  routing.py       single OSRM call
  stations.py      preloaded spatial-grid index, corridor projection
  fuel.py          optimal lookahead fuel planner
  geo.py           haversine, polyline resample/simplify (Douglas–Peucker)
api/tests/         unit + API tests
scripts/
  build_station_index.py   CSV + Census Gazetteer -> data/stations.json
  live_check.py            end-to-end check against real services
data/              source CSV + generated stations.json
examples/          captured real response
```

## Limitations / production notes

- Public OSRM demo + Nominatim are used as instructed by the brief's
  constraints; production would self-host OSRM (or use a routing
  provider) and respect Nominatim's usage policy with a real contact in
  `GEOCODER_USER_AGENT` (see `.env.example`).
- Exact station coordinates would need a geocoding pass over the 6,738
  deduped addresses (offline batch, cached) — the centroid approach is
  the pragmatic trade-off and is disclosed in every response.
- CORS is fully open because this is a read-only public assessment API
  consumed by a separate frontend.

## Deployment

The app is deploy-ready (gunicorn + whitenoise, env-driven settings):

- **Render:** `render.yaml` is a Blueprint — New → Blueprint → pick the
  repo. `DJANGO_SECRET_KEY` is generated, debug is off, and the Render
  hostname is added to `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`
  automatically (`RENDER_EXTERNAL_HOSTNAME`). Health check:
  `/api/health/`.
- **Docker:** `docker build -t fuel-api . && docker run -p 8000:8000 fuel-api`
  (honours `$PORT`).
- **Any Procfile host:** `web: gunicorn config.wsgi:application ...`
  (see `Procfile`).

Production env: `DJANGO_DEBUG=0`, a real `DJANGO_SECRET_KEY`,
`DJANGO_ALLOWED_HOSTS=your-domain`, and
`DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain` if a browser form on
another origin posts to it. Note free tiers cold-start; hit
`/api/health/` once to warm the instance before demoing.

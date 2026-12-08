"""Optimal (minimum-cost) fuel purchasing for a fixed route.

Classic "gas station problem": stations sit at known mile markers along the
route with known prices; the vehicle has a 50-gallon tank (500-mile range at
10 mpg). The optimal policy is a lookahead rule -- at each station, buy only
enough fuel to reach the next *cheaper* station (or the destination),
whichever comes first, capped by tank capacity. Buying more than that at a
higher price can never help, because every gallon beyond that point could
have been bought cheaper later; buying less would force a purchase at a
station that is no cheaper. This greedy is provably optimal for a fixed
route with no detour cost (see README).

Complexity: O(n^2) worst case for n candidate stations (each station scans
ahead within one tank range); n is a few hundred after corridor filtering,
so this is microseconds-to-milliseconds.
"""
from __future__ import annotations

from dataclasses import dataclass, field

RANGE_MILES = 500.0
MPG = 10.0
TANK_GALLONS = RANGE_MILES / MPG  # 50
EPS = 1e-9


class UnreachableRouteError(Exception):
    """A gap between consecutive fueling opportunities exceeds the range."""


@dataclass
class Candidate:
    """A station projected onto the route."""

    name: str
    city: str
    state: str
    price_per_gallon: float
    lat: float
    lon: float
    mile_marker: float
    detour_miles: float = 0.0
    address: str = ""
    station_id: str = ""


@dataclass
class FuelStop:
    candidate: Candidate
    gallons_purchased: float

    @property
    def cost(self) -> float:
        return self.gallons_purchased * self.candidate.price_per_gallon


@dataclass
class FuelPlan:
    stops: list[FuelStop] = field(default_factory=list)
    total_gallons_purchased: float = 0.0
    total_fuel_cost: float = 0.0
    ending_fuel_gallons: float = 0.0


def _dedupe_same_location(candidates: list[Candidate]) -> list[Candidate]:
    """Keep only the cheapest station at (nearly) the same mile marker.

    Several stations share a city centroid, hence the same projection; the
    cheapest of them dominates the rest for cost purposes.
    """
    ordered = sorted(candidates, key=lambda c: (c.mile_marker, c.price_per_gallon))
    kept: list[Candidate] = []
    for cand in ordered:
        if kept and abs(cand.mile_marker - kept[-1].mile_marker) < 0.1:
            continue  # sorted by price within the cluster: first is cheapest
        kept.append(cand)
    return kept


def plan_fuel_stops(
    candidates: list[Candidate],
    route_distance_miles: float,
    initial_fuel_gallons: float = TANK_GALLONS,
    range_miles: float = RANGE_MILES,
    mpg: float = MPG,
) -> FuelPlan:
    """Return the minimum-cost purchase plan.

    Assumption (stated in the API response): the vehicle starts with
    ``initial_fuel_gallons`` (default a full 50-gallon tank) whose cost is
    not counted -- only fuel bought en route is charged.
    """
    tank = range_miles / mpg
    if not 0 <= initial_fuel_gallons <= tank:
        raise ValueError(f"initial_fuel_gallons must be between 0 and {tank:g}")

    stations = _dedupe_same_location(
        [c for c in candidates if 0 <= c.mile_marker <= route_distance_miles]
    )

    # Feasibility: every leg between consecutive fueling opportunities
    # (start -> stations -> finish) must be within range on a full tank,
    # except the first leg, which is limited by the initial fuel.
    points = [0.0] + [s.mile_marker for s in stations] + [route_distance_miles]
    first_leg_limit = initial_fuel_gallons * mpg
    for idx, (a, b) in enumerate(zip(points, points[1:])):
        limit = first_leg_limit if idx == 0 else range_miles
        if b - a > limit + 1e-6:
            raise UnreachableRouteError(
                f"No fuel available for a {b - a:.0f}-mile stretch "
                f"(mile {a:.0f} to mile {b:.0f}); vehicle range is "
                f"{limit:.0f} miles on the fuel available there."
            )

    plan = FuelPlan()
    fuel = initial_fuel_gallons
    position = 0.0

    for i, station in enumerate(stations):
        fuel -= (station.mile_marker - position) / mpg
        position = station.mile_marker
        if fuel < -1e-6:  # pragma: no cover - feasibility check prevents this
            raise UnreachableRouteError("Ran out of fuel en route.")
        fuel = max(fuel, 0.0)

        # Look ahead: first cheaper station, or the destination.
        target_mile = route_distance_miles
        for nxt in stations[i + 1 :]:
            if nxt.mile_marker - station.mile_marker > range_miles:
                break
            if nxt.price_per_gallon < station.price_per_gallon:
                target_mile = nxt.mile_marker
                break
        reach_mile = min(target_mile, station.mile_marker + range_miles)
        needed = (reach_mile - station.mile_marker) / mpg
        buy = min(tank - fuel, max(0.0, needed - fuel))
        if buy > EPS:
            plan.stops.append(FuelStop(candidate=station, gallons_purchased=buy))
            plan.total_gallons_purchased += buy
            plan.total_fuel_cost += buy * station.price_per_gallon
            fuel += buy

    fuel -= (route_distance_miles - position) / mpg
    plan.ending_fuel_gallons = max(fuel, 0.0)
    return plan

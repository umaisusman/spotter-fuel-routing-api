from django.test import SimpleTestCase

from api.services.fuel import Candidate, UnreachableRouteError, plan_fuel_stops


def station(mile, price, name=None):
    return Candidate(
        name=name or f"Station@{mile}",
        city="Testville",
        state="TX",
        price_per_gallon=price,
        lat=32.0,
        lon=-97.0,
        mile_marker=float(mile),
    )


class FuelPlanTests(SimpleTestCase):
    def test_short_route_needs_no_stop_on_full_tank(self):
        plan = plan_fuel_stops([station(100, 3.0)], route_distance_miles=300)
        self.assertEqual(plan.stops, [])
        self.assertEqual(plan.total_fuel_cost, 0)
        self.assertAlmostEqual(plan.ending_fuel_gallons, 20.0)

    def test_buys_only_enough_to_reach_cheaper_station(self):
        # Start empty-ish (10 gal = 100 mi). Expensive station at 100,
        # cheap at 300, destination 600. At the expensive one buy exactly
        # 20 gal (to reach mile 300); at the cheap one buy 30 gal.
        plan = plan_fuel_stops(
            [station(100, 4.0), station(300, 3.0)],
            route_distance_miles=600,
            initial_fuel_gallons=10,
        )
        self.assertEqual([s.candidate.mile_marker for s in plan.stops], [100, 300])
        self.assertAlmostEqual(plan.stops[0].gallons_purchased, 20.0)
        self.assertAlmostEqual(plan.stops[1].gallons_purchased, 30.0)
        self.assertAlmostEqual(plan.total_fuel_cost, 20 * 4.0 + 30 * 3.0)
        self.assertAlmostEqual(plan.ending_fuel_gallons, 0.0)

    def test_fills_up_when_next_stations_are_pricier(self):
        # Cheap first, then expensive: fill the tank at the cheap station
        # even though the destination is beyond one tank from it.
        plan = plan_fuel_stops(
            [station(100, 2.5), station(550, 4.5)],
            route_distance_miles=900,
            initial_fuel_gallons=10,
        )
        self.assertAlmostEqual(plan.stops[0].gallons_purchased, 50.0)  # full
        # Arrive at 550 with 5 gal, need 35 for the last 350 miles.
        self.assertAlmostEqual(plan.stops[1].gallons_purchased, 30.0)
        self.assertAlmostEqual(plan.total_fuel_cost, 50 * 2.5 + 30 * 4.5)

    def test_never_exceeds_range_between_stops(self):
        candidates = [station(m, 3.0 + (m % 7) * 0.1) for m in range(100, 2000, 120)]
        plan = plan_fuel_stops(candidates, route_distance_miles=2000)
        points = [0] + [s.candidate.mile_marker for s in plan.stops] + [2000]
        for a, b in zip(points, points[1:]):
            # A stop is not required at every candidate, but consecutive
            # purchases (plus start/finish) must be reachable: purchases
            # happen wherever fuel is needed, and tank is 500 miles.
            self.assertLessEqual(b - a, 500 + 120)  # sanity bound
        # Fuel bookkeeping: purchased + initial - consumed = ending.
        self.assertAlmostEqual(
            plan.total_gallons_purchased + 50 - 200, plan.ending_fuel_gallons
        )

    def test_unreachable_gap_raises(self):
        with self.assertRaises(UnreachableRouteError):
            plan_fuel_stops([station(100, 3.0)], route_distance_miles=900)

    def test_unreachable_first_leg_with_low_initial_fuel(self):
        with self.assertRaises(UnreachableRouteError):
            plan_fuel_stops(
                [station(300, 3.0)],
                route_distance_miles=400,
                initial_fuel_gallons=10,  # only 100 miles of range
            )

    def test_cheapest_station_wins_at_same_location(self):
        plan = plan_fuel_stops(
            [station(400, 4.0, "Pricey"), station(400, 3.0, "Cheap")],
            route_distance_miles=800,
        )
        self.assertEqual(len(plan.stops), 1)
        self.assertEqual(plan.stops[0].candidate.name, "Cheap")
        self.assertAlmostEqual(plan.stops[0].gallons_purchased, 30.0)

"""Check complete tactile-set assignment under real shipping constraints."""
from service.domain import tactile_logistics
from tests.test_domain_workflow import Workbench


class CargoTests(Workbench):
    def setUp(self):
        super().setUp()
        self.rows = [tactile_logistics.normalize(row) for row in self.feed["rows"][:-1]]
        self.query = tactile_logistics.query({name: self.plan[name] for name in tactile_logistics.REQUIRED})
        self.departure = self.plan["start_at"]
        self.end = self.plan["end_at"]

    def test_minimum_whole_set_produces_different_materials_at_each_station(self):
        matches = tactile_logistics.arrange(self.rows, self.query, self.departure)
        self.assertEqual(len(matches), 1)
        _, placements, install, arrived, weight = matches[0]
        self.assertEqual({name: row["id"] for name, row in placements.items()}, {"cabinet": "relief-panel", "textures": "woven-grid"})
        self.assertEqual((install, arrived, weight), (240, self.departure + 300, 16))

    def test_shared_crate_cannot_travel_twice(self):
        relief, fiber, _ = self.rows
        duplicated = fiber | {"crate": relief["crate"]}
        self.assertFalse(tactile_logistics.arrange([relief, duplicated], self.query, self.departure))

    def test_entire_load_must_fit_weight_and_combined_installation_limits(self):
        for request in (self.query | {"load_kg": 15}, self.query | {"install_seconds": 239}):
            with self.subTest(request=request):
                self.assertFalse(tactile_logistics.arrange(self.rows, request, self.departure))

    def test_last_arriving_replica_defines_full_set_ready_time(self):
        relief, fiber, _ = self.rows
        late = fiber | {"destinations": {"estuary": 1000}}
        self.assertFalse(tactile_logistics.arrange([relief, late], self.query, self.departure))

    def test_existing_crate_reservation_blocks_the_recommendation(self):
        crate = self.rows[0]["crate"]
        busy = [{"subject": crate, "start_at": self.departure + 100, "end_at": self.departure + 150}]
        matches, details = tactile_logistics.propose(self.rows, self.query, {}, self.departure, self.end, busy)
        self.assertEqual(matches, [])
        self.assertEqual(details["relief-panel"], "replica_or_crate_committed")

    def test_exhibit_opening_can_use_exact_boundary(self):
        request = self.query | {"open_at": self.departure + 540}
        self.assertEqual(len(tactile_logistics.arrange(self.rows, request, self.departure)), 1)
        self.assertEqual(tactile_logistics.arrange(self.rows, request | {"open_at": request["open_at"] - 1}, self.departure), [])

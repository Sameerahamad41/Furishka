"""End-to-end API tests covering endpoints, retries, cancel/complete, validation, concurrency, and restarts."""
from __future__ import annotations

import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import PROJECT_ROOT, create_app


def _sample_order(order_id: str = "ORD-100", weight_kg: float = 400.0, priority: str = "standard") -> dict:
    return {
        "order_id": order_id,
        "customer": "Customer 01",
        "pickup_lat": 28.62,
        "pickup_lon": 77.21,
        "drop_lat": 28.70,
        "drop_lon": 77.30,
        "weight_kg": weight_kg,
        "volume_m3": 2.0,
        "temp_controlled": False,
        "hazmat": False,
        "priority": priority,
    }


class TestOrderRoutingAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.data_dir = PROJECT_ROOT / "data"
        self.app = create_app(
            drivers_csv=self.data_dir / "drivers.csv",
            trucks_csv=self.data_dir / "trucks.csv",
            db_path=":memory:",
        )
        self.client = TestClient(self.app)

    def test_health_and_fleet_listing_filters(self) -> None:
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["drivers_loaded"], 30)
        self.assertEqual(r.json()["trucks_loaded"], 32)

        all_trucks = self.client.get("/trucks").json()
        avail_trucks = self.client.get("/trucks?available_only=true").json()
        self.assertEqual(len(all_trucks), 32)
        self.assertEqual(len(avail_trucks), 30)  # 2 trucks in maintenance

        all_drivers = self.client.get("/drivers").json()
        avail_drivers = self.client.get("/drivers?available_only=true").json()
        self.assertEqual(len(all_drivers), 30)
        self.assertEqual(len(avail_drivers), 28)  # 2 drivers off duty

    def test_route_idempotent_retry_and_conflict(self) -> None:
        payload = _sample_order("ORD-RETRY-1")
        r1 = self.client.post("/orders/route", json=payload)
        self.assertEqual(r1.status_code, 200)
        body1 = r1.json()
        self.assertFalse(body1["idempotent_replay"])
        driver_id = body1["assignment"]["driver_id"]
        truck_id = body1["assignment"]["truck_id"]

        # Exact retry -> replays same assignment without double-booking
        r2 = self.client.post("/orders/route", json=payload)
        self.assertEqual(r2.status_code, 200)
        body2 = r2.json()
        self.assertTrue(body2["idempotent_replay"])
        self.assertEqual(body2["assignment"]["driver_id"], driver_id)
        self.assertEqual(body2["assignment"]["truck_id"], truck_id)
        self.assertEqual(len(self.client.get("/assignments").json()), 1)

        # Conflicting retry with same order_id -> 409 Conflict
        changed = dict(payload, weight_kg=999.0)
        r3 = self.client.post("/orders/route", json=changed)
        self.assertEqual(r3.status_code, 409)

    def test_cancel_and_complete_flows(self) -> None:
        payload = _sample_order("ORD-FLOW-1")
        assigned = self.client.post("/orders/route", json=payload).json()["assignment"]
        did = assigned["driver_id"]
        tid = assigned["truck_id"]
        est_hours = assigned["estimated_hours"]

        # Driver and truck are no longer in available lists
        avail_d_ids = {d["driver_id"] for d in self.client.get("/drivers?available_only=true").json()}
        avail_t_ids = {t["truck_id"] for t in self.client.get("/trucks?available_only=true").json()}
        self.assertNotIn(did, avail_d_ids)
        self.assertNotIn(tid, avail_t_ids)

        # Cancel frees driver and truck
        cancel_resp = self.client.delete("/assignments/ORD-FLOW-1")
        self.assertEqual(cancel_resp.status_code, 200)
        self.assertEqual(self.client.get("/assignments/ORD-FLOW-1").status_code, 404)

        avail_d_ids = {d["driver_id"] for d in self.client.get("/drivers?available_only=true").json()}
        avail_t_ids = {t["truck_id"] for t in self.client.get("/trucks?available_only=true").json()}
        self.assertIn(did, avail_d_ids)
        self.assertIn(tid, avail_t_ids)

        # Re-route and complete -> frees truck and driver, adds trip hours to driver
        r2 = self.client.post("/orders/route", json=payload).json()["assignment"]
        did2 = r2["driver_id"]
        before_hours = next(
            d["hours_driven_today"] for d in self.client.get("/drivers").json() if d["driver_id"] == did2
        )
        comp = self.client.post("/assignments/ORD-FLOW-1/complete")
        self.assertEqual(comp.status_code, 200)
        self.assertEqual(comp.json()["status"], "completed")
        after_hours = next(
            d["hours_driven_today"] for d in self.client.get("/drivers").json() if d["driver_id"] == did2
        )
        self.assertAlmostEqual(after_hours, round(before_hours + est_hours, 2), places=2)

    def test_bad_input_and_unroutable_orders(self) -> None:
        # Zero weight -> 422 validation error
        bad = _sample_order("ORD-BAD", weight_kg=0)
        self.assertEqual(self.client.post("/orders/route", json=bad).status_code, 422)

        # Overweight 9000 kg -> 422 unroutable with clear blocking rule
        too_heavy = _sample_order("O0026", weight_kg=9000.0)
        r_heavy = self.client.post("/orders/route", json=too_heavy)
        self.assertEqual(r_heavy.status_code, 422)
        self.assertEqual(r_heavy.json()["status"], "unroutable")
        self.assertTrue(any("Rule 2" in b for b in r_heavy.json()["blocking_rules"]))

    def test_batch_prioritizes_express_and_heavy_loads(self) -> None:
        batch = {
            "orders": [
                _sample_order("O_STD_SMALL", weight_kg=200.0, priority="standard"),
                _sample_order("O_EXP_HEAVY", weight_kg=6000.0, priority="express"),
                _sample_order("O_TOO_HEAVY", weight_kg=9000.0, priority="standard"),
            ]
        }
        resp = self.client.post("/orders/route-batch", json=batch)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["assigned_count"], 2)
        self.assertEqual(data["unroutable_count"], 1)
        # Express heavy order must be processed before standard small order
        self.assertEqual(data["results"][0]["assignment"]["order_id"], "O_EXP_HEAVY")

    def test_concurrent_requests_never_double_book(self) -> None:
        orders = [_sample_order(f"CONC-{i}") for i in range(6)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(lambda o: self.client.post("/orders/route", json=o), orders))

        assigned = [r.json()["assignment"] for r in responses if r.status_code == 200]
        truck_ids = [a["truck_id"] for a in assigned]
        driver_ids = [a["driver_id"] for a in assigned]
        self.assertEqual(len(truck_ids), len(set(truck_ids)))
        self.assertEqual(len(driver_ids), len(set(driver_ids)))

    def test_restart_persistence_with_sqlite_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "state.db"
            app1 = create_app(self.data_dir / "drivers.csv", self.data_dir / "trucks.csv", db_file)
            c1 = TestClient(app1)
            r = c1.post("/orders/route", json=_sample_order("PERSIST-1"))
            self.assertEqual(r.status_code, 200)
            app1.state.store.close()

            # Simulate service restart with a brand new app pointing to the same SQLite DB
            app2 = create_app(self.data_dir / "drivers.csv", self.data_dir / "trucks.csv", db_file)
            c2 = TestClient(app2)
            saved = c2.get("/assignments/PERSIST-1")
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["order_id"], "PERSIST-1")
            app2.state.store.close()


if __name__ == "__main__":
    unittest.main()

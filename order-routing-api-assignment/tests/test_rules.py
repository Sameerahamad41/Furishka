"""Unit tests covering all 8 hard routing rules and scoring preferences."""
from __future__ import annotations

import unittest

from app.geo import DEPOTS
from app.models import Driver, OrderRequest, Truck
from app.routing import select_best_pair


def _driver(
    driver_id: str = "D1",
    depot: str = "DEL",
    licence_class: str = "HMV",
    hazmat_certified: bool = True,
    hours_driven_today: float = 0.0,
    on_duty: bool = True,
    rating: float = 4.5,
    assigned_order_id: str | None = None,
) -> Driver:
    return Driver(
        driver_id=driver_id,
        name=f"Driver {driver_id}",
        licence_class=licence_class,  # type: ignore[arg-type]
        hazmat_certified=hazmat_certified,
        depot=depot,
        hours_driven_today=hours_driven_today,
        on_duty=on_duty,
        rating=rating,
        assigned_order_id=assigned_order_id,
    )


def _truck(
    truck_id: str = "T1",
    truck_type: str = "14ft",
    depot: str = "DEL",
    capacity_kg: float = 4000.0,
    capacity_m3: float = 22.0,
    gvw_kg: float = 7000.0,
    refrigerated: bool = False,
    hazmat_approved: bool = False,
    status: str = "available",
    assigned_order_id: str | None = None,
) -> Truck:
    return Truck(
        truck_id=truck_id,
        type=truck_type,
        capacity_kg=capacity_kg,
        capacity_m3=capacity_m3,
        gvw_kg=gvw_kg,
        refrigerated=refrigerated,
        hazmat_approved=hazmat_approved,
        depot=depot,
        status=status,
        assigned_order_id=assigned_order_id,
    )


def _order(
    order_id: str = "O1",
    depot: str = "DEL",
    weight_kg: float = 500.0,
    volume_m3: float = 2.0,
    temp_controlled: bool = False,
    hazmat: bool = False,
    priority: str = "standard",
    drop_lat: float | None = None,
    drop_lon: float | None = None,
    pickup_lat: float | None = None,
    pickup_lon: float | None = None,
) -> OrderRequest:
    lat, lon = DEPOTS[depot]
    return OrderRequest(
        order_id=order_id,
        customer="Customer 01",
        pickup_lat=pickup_lat if pickup_lat is not None else lat + 0.05,
        pickup_lon=pickup_lon if pickup_lon is not None else lon + 0.05,
        drop_lat=drop_lat if drop_lat is not None else lat + 0.15,
        drop_lon=drop_lon if drop_lon is not None else lon + 0.15,
        weight_kg=weight_kg,
        volume_m3=volume_m3,
        temp_controlled=temp_controlled,
        hazmat=hazmat,
        priority=priority,  # type: ignore[arg-type]
    )


class TestHardRoutingRules(unittest.TestCase):
    def test_rule_1_availability_and_existing_assignment(self) -> None:
        order = _order()
        # Truck in maintenance & driver off duty -> blocked
        match, reasons = select_best_pair(
            order,
            [_driver(on_duty=False), _driver(driver_id="D2", assigned_order_id="OX")],
            [_truck(status="maintenance"), _truck(truck_id="T2", assigned_order_id="OX")],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 1" in r for r in reasons))

    def test_rule_2_capacity_kg_and_m3(self) -> None:
        order = _order(weight_kg=3500, volume_m3=25.0)
        match, reasons = select_best_pair(
            order,
            [_driver()],
            [_truck(capacity_kg=4000, capacity_m3=22.0)],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 2" in r for r in reasons))

    def test_rule_3_temp_controlled_requires_refrigerated(self) -> None:
        order = _order(temp_controlled=True)
        match, reasons = select_best_pair(
            order,
            [_driver()],
            [_truck(refrigerated=False)],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 3" in r for r in reasons))

    def test_rule_4_hazmat_requires_certified_driver_and_approved_truck(self) -> None:
        order = _order(hazmat=True)
        # Approved truck but uncertified driver
        match, reasons = select_best_pair(
            order,
            [_driver(hazmat_certified=False)],
            [_truck(hazmat_approved=True)],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 4 (hazmat_driver)" in r for r in reasons))

        # Certified driver but unapproved truck
        match2, reasons2 = select_best_pair(
            order,
            [_driver(hazmat_certified=True)],
            [_truck(hazmat_approved=False)],
        )
        self.assertIsNone(match2)
        self.assertTrue(any("Rule 4 (hazmat_truck)" in r for r in reasons2))

    def test_rule_5_heavy_truck_requires_hmv_licence(self) -> None:
        order = _order()
        match, reasons = select_best_pair(
            order,
            [_driver(licence_class="LMV")],
            [_truck(gvw_kg=12000)],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 5" in r for r in reasons))

    def test_rule_6_same_depot_required(self) -> None:
        order = _order(depot="DEL")
        match, reasons = select_best_pair(
            order,
            [_driver(depot="BOM")],
            [_truck(depot="DEL")],
        )
        self.assertIsNone(match)
        self.assertTrue(any("Rule 1 (driver_availability)" in r for r in reasons))

    def test_rule_7_nine_hour_daily_driving_limit(self) -> None:
        # 1000 km trip (> 25 hours) exceeds 9h limit
        order = _order(depot="DEL", drop_lat=19.0760, drop_lon=72.8777)
        match, reasons = select_best_pair(order, [_driver(hours_driven_today=0.0)], [_truck()])
        self.assertIsNone(match)
        self.assertTrue(any("Rule 7" in r for r in reasons))

    def test_rule_8_pickup_within_100km_of_depot(self) -> None:
        # Pickup in middle of nowhere (> 100 km from every depot)
        order = _order(pickup_lat=24.0, pickup_lon=82.0, drop_lat=24.1, drop_lon=82.1)
        match, reasons = select_best_pair(order, [_driver()], [_truck()])
        self.assertIsNone(match)
        self.assertTrue(any("Rule 8" in r for r in reasons))


class TestScoringPreferences(unittest.TestCase):
    def test_prefers_right_sized_non_specialty_truck_and_express_top_driver(self) -> None:
        order = _order(weight_kg=500, volume_m3=2.0, priority="express")
        drivers = [
            _driver(driver_id="D_HAZ", licence_class="HMV", hazmat_certified=True, rating=4.9),
            _driver(driver_id="D_LOW", licence_class="LMV", hazmat_certified=False, rating=3.5),
            _driver(driver_id="D_TOP", licence_class="LMV", hazmat_certified=False, rating=4.8),
        ]
        trucks = [
            _truck(truck_id="T_BIG", truck_type="20ft", capacity_kg=7000, capacity_m3=38, gvw_kg=12000, hazmat_approved=True),
            _truck(truck_id="T_MINI", truck_type="mini", capacity_kg=750, capacity_m3=4, gvw_kg=1800, hazmat_approved=False),
        ]
        match, _ = select_best_pair(order, drivers, trucks)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.truck.truck_id, "T_MINI")
        self.assertEqual(match.driver.driver_id, "D_TOP")


if __name__ == "__main__":
    unittest.main()

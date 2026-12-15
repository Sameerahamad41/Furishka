"""Thread-safe SQLite-backed fleet and assignment state store."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.loader import load_fleet_from_csv
from app.models import (
    AssignmentRecord,
    BatchOrderError,
    BatchRouteResponse,
    Driver,
    FleetLoadReport,
    OrderRequest,
    RouteSuccessResponse,
    Truck,
    UnroutableDetail,
)
from app.routing import order_fingerprint, select_best_pair

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS drivers (
    driver_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    licence_class TEXT NOT NULL,
    hazmat_certified INTEGER NOT NULL,
    depot TEXT NOT NULL,
    hours_driven_today REAL NOT NULL,
    on_duty INTEGER NOT NULL,
    rating REAL NOT NULL,
    assigned_order_id TEXT
);

CREATE TABLE IF NOT EXISTS trucks (
    truck_id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    capacity_kg REAL NOT NULL,
    capacity_m3 REAL NOT NULL,
    gvw_kg REAL NOT NULL,
    refrigerated INTEGER NOT NULL,
    hazmat_approved INTEGER NOT NULL,
    depot TEXT NOT NULL,
    status TEXT NOT NULL,
    assigned_order_id TEXT
);

CREATE TABLE IF NOT EXISTS assignments (
    order_id TEXT PRIMARY KEY,
    customer TEXT NOT NULL,
    depot TEXT NOT NULL,
    driver_id TEXT NOT NULL,
    driver_name TEXT NOT NULL,
    truck_id TEXT NOT NULL,
    truck_type TEXT NOT NULL,
    depot_to_pickup_km REAL NOT NULL,
    pickup_to_drop_km REAL NOT NULL,
    total_distance_km REAL NOT NULL,
    estimated_hours REAL NOT NULL,
    score REAL NOT NULL,
    reason TEXT NOT NULL,
    priority TEXT NOT NULL,
    status TEXT NOT NULL,
    order_fingerprint TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    completed_at_utc TEXT
);
"""


class OrderConflictError(Exception):
    """Raised when an existing order_id is retried with a different payload."""


class AssignmentNotFoundError(Exception):
    """Raised when an assignment ID does not exist."""


class InvalidStateTransitionError(Exception):
    """Raised when cancelling or completing an assignment in an invalid state."""


class FleetStore:
    """Thread-safe, restart-persistent store for drivers, trucks, and assignments."""

    def __init__(
        self,
        drivers_csv: Path,
        trucks_csv: Path,
        db_path: Path | str = ":memory:",
    ) -> None:
        self._lock = threading.RLock()
        self._drivers_csv = drivers_csv
        self._trucks_csv = trucks_csv
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)
        self.load_report: FleetLoadReport = self._seed_if_empty()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _seed_if_empty(self) -> FleetLoadReport:
        with self._lock:
            drivers, trucks, report = load_fleet_from_csv(self._drivers_csv, self._trucks_csv)
            existing_drivers = self._conn.execute("SELECT COUNT(*) FROM drivers").fetchone()[0]
            existing_trucks = self._conn.execute("SELECT COUNT(*) FROM trucks").fetchone()[0]
            if existing_drivers == 0 and existing_trucks == 0:
                with self._conn:
                    self._conn.executemany(
                        """
                        INSERT INTO drivers (
                            driver_id, name, licence_class, hazmat_certified, depot,
                            hours_driven_today, on_duty, rating, assigned_order_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        [
                            (
                                d.driver_id,
                                d.name,
                                d.licence_class,
                                int(d.hazmat_certified),
                                d.depot,
                                d.hours_driven_today,
                                int(d.on_duty),
                                d.rating,
                            )
                            for d in drivers
                        ],
                    )
                    self._conn.executemany(
                        """
                        INSERT INTO trucks (
                            truck_id, type, capacity_kg, capacity_m3, gvw_kg,
                            refrigerated, hazmat_approved, depot, status, assigned_order_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        [
                            (
                                t.truck_id,
                                t.type,
                                t.capacity_kg,
                                t.capacity_m3,
                                t.gvw_kg,
                                int(t.refrigerated),
                                int(t.hazmat_approved),
                                t.depot,
                                t.status,
                            )
                            for t in trucks
                        ],
                    )
            return report

    def _row_to_driver(self, row: sqlite3.Row) -> Driver:
        return Driver(
            driver_id=row["driver_id"],
            name=row["name"],
            licence_class=row["licence_class"],
            hazmat_certified=bool(row["hazmat_certified"]),
            depot=row["depot"],
            hours_driven_today=float(row["hours_driven_today"]),
            on_duty=bool(row["on_duty"]),
            rating=float(row["rating"]),
            assigned_order_id=row["assigned_order_id"],
        )

    def _row_to_truck(self, row: sqlite3.Row) -> Truck:
        return Truck(
            truck_id=row["truck_id"],
            type=row["type"],
            capacity_kg=float(row["capacity_kg"]),
            capacity_m3=float(row["capacity_m3"]),
            gvw_kg=float(row["gvw_kg"]),
            refrigerated=bool(row["refrigerated"]),
            hazmat_approved=bool(row["hazmat_approved"]),
            depot=row["depot"],
            status=row["status"],
            assigned_order_id=row["assigned_order_id"],
        )

    def _row_to_assignment(self, row: sqlite3.Row) -> AssignmentRecord:
        return AssignmentRecord(**dict(row))

    def list_drivers(self, available_only: bool = False, depot: Optional[str] = None) -> List[Driver]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM drivers ORDER BY driver_id").fetchall()
            drivers = [self._row_to_driver(r) for r in rows]
            if depot:
                drivers = [d for d in drivers if d.depot == depot.upper()]
            if available_only:
                drivers = [d for d in drivers if d.is_available]
            return drivers

    def list_trucks(self, available_only: bool = False, depot: Optional[str] = None) -> List[Truck]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM trucks ORDER BY truck_id").fetchall()
            trucks = [self._row_to_truck(r) for r in rows]
            if depot:
                trucks = [t for t in trucks if t.depot == depot.upper()]
            if available_only:
                trucks = [t for t in trucks if t.is_available]
            return trucks

    def list_assignments(self) -> List[AssignmentRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM assignments ORDER BY created_at_utc, order_id"
            ).fetchall()
            return [self._row_to_assignment(r) for r in rows]

    def get_assignment(self, order_id: str) -> AssignmentRecord:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM assignments WHERE order_id = ?", (order_id,)
            ).fetchone()
            if row is None:
                raise AssignmentNotFoundError(f"No assignment found for order_id={order_id}")
            return self._row_to_assignment(row)

    def route_order(
        self,
        order: OrderRequest,
    ) -> Tuple[Optional[RouteSuccessResponse], Optional[UnroutableDetail]]:
        """Atomically route an order or return an existing assignment on idempotent retry."""
        fp = order_fingerprint(order)
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM assignments WHERE order_id = ?", (order.order_id,)
            ).fetchone()
            if existing is not None:
                rec = self._row_to_assignment(existing)
                if rec.order_fingerprint != fp:
                    raise OrderConflictError(
                        f"order_id={order.order_id} already routed with different order details."
                    )
                return RouteSuccessResponse(
                    status=rec.status,
                    idempotent_replay=True,
                    assignment=rec,
                ), None

            drivers = self.list_drivers()
            trucks = self.list_trucks()
            match, blocking = select_best_pair(order, drivers, trucks)
            if match is None:
                return None, UnroutableDetail(
                    order_id=order.order_id,
                    blocking_rules=blocking,
                    summary=f"Order {order.order_id} could not be routed ({len(blocking)} blocking rule(s)).",
                )

            now_utc = datetime.now(timezone.utc).isoformat()
            rec = AssignmentRecord(
                order_id=order.order_id,
                customer=order.customer,
                depot=match.depot,
                driver_id=match.driver.driver_id,
                driver_name=match.driver.name,
                truck_id=match.truck.truck_id,
                truck_type=match.truck.type,
                depot_to_pickup_km=match.depot_to_pickup_km,
                pickup_to_drop_km=match.pickup_to_drop_km,
                total_distance_km=match.total_distance_km,
                estimated_hours=match.estimated_hours,
                score=match.score,
                reason=match.reason,
                priority=order.priority,
                status="assigned",
                order_fingerprint=fp,
                created_at_utc=now_utc,
                completed_at_utc=None,
            )

            with self._conn:
                self._conn.execute(
                    "UPDATE drivers SET assigned_order_id = ? WHERE driver_id = ?",
                    (rec.order_id, rec.driver_id),
                )
                self._conn.execute(
                    "UPDATE trucks SET assigned_order_id = ? WHERE truck_id = ?",
                    (rec.order_id, rec.truck_id),
                )
                self._conn.execute(
                    """
                    INSERT INTO assignments (
                        order_id, customer, depot, driver_id, driver_name,
                        truck_id, truck_type, depot_to_pickup_km, pickup_to_drop_km,
                        total_distance_km, estimated_hours, score, reason, priority,
                        status, order_fingerprint, created_at_utc, completed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        rec.order_id,
                        rec.customer,
                        rec.depot,
                        rec.driver_id,
                        rec.driver_name,
                        rec.truck_id,
                        rec.truck_type,
                        rec.depot_to_pickup_km,
                        rec.pickup_to_drop_km,
                        rec.total_distance_km,
                        rec.estimated_hours,
                        rec.score,
                        rec.reason,
                        rec.priority,
                        rec.status,
                        rec.order_fingerprint,
                        rec.created_at_utc,
                    ),
                )

            return RouteSuccessResponse(
                status="assigned",
                idempotent_replay=False,
                assignment=rec,
            ), None

    def route_batch(self, orders: List[OrderRequest]) -> BatchRouteResponse:
        """Process a batch of orders in scarcity-and-priority order under one lock."""
        with self._lock:
            # Deduplicate order_ids inside the same batch before sorting
            unique_orders: List[OrderRequest] = []
            seen_in_batch: Dict[str, str] = {}
            errors: List[BatchOrderError] = []

            for ord_ in orders:
                fp = order_fingerprint(ord_)
                if ord_.order_id in seen_in_batch:
                    if seen_in_batch[ord_.order_id] == fp:
                        errors.append(
                            BatchOrderError(
                                order_id=ord_.order_id,
                                status="duplicate_in_batch",
                                summary="Duplicate order_id in batch with identical payload; skipped.",
                            )
                        )
                    else:
                        errors.append(
                            BatchOrderError(
                                order_id=ord_.order_id,
                                status="conflict",
                                summary="Duplicate order_id in batch with conflicting payload; skipped.",
                            )
                        )
                    continue
                seen_in_batch[ord_.order_id] = fp
                unique_orders.append(ord_)

            # Order batch: express first, then specialty constraints (temp+hazmat),
            # then heavier/larger loads (scarce heavy trucks allocated before minis).
            ordered = sorted(
                unique_orders,
                key=lambda o: (
                    0 if o.priority == "express" else 1,
                    -(int(o.temp_controlled) + int(o.hazmat)),
                    -o.weight_kg,
                    -o.volume_m3,
                    o.order_id,
                ),
            )

            results: List[RouteSuccessResponse] = []
            assigned_count = 0
            replayed_count = 0

            for ord_ in ordered:
                try:
                    success, unroutable = self.route_order(ord_)
                except OrderConflictError as exc:
                    errors.append(
                        BatchOrderError(
                            order_id=ord_.order_id,
                            status="conflict",
                            summary=str(exc),
                        )
                    )
                    continue

                if success is not None:
                    results.append(success)
                    if success.idempotent_replay:
                        replayed_count += 1
                    else:
                        assigned_count += 1
                elif unroutable is not None:
                    errors.append(
                        BatchOrderError(
                            order_id=ord_.order_id,
                            status="unroutable",
                            blocking_rules=unroutable.blocking_rules,
                            summary=unroutable.summary,
                        )
                    )

            return BatchRouteResponse(
                total_received=len(orders),
                assigned_count=assigned_count,
                replayed_count=replayed_count,
                unroutable_count=sum(1 for e in errors if e.status == "unroutable"),
                results=results,
                errors=errors,
            )

    def cancel_assignment(self, order_id: str) -> AssignmentRecord:
        """Cancel an open assignment and release both its driver and truck."""
        with self._lock:
            rec = self.get_assignment(order_id)
            if rec.status == "completed":
                raise InvalidStateTransitionError(
                    f"order_id={order_id} is already completed and cannot be cancelled."
                )
            with self._conn:
                self._conn.execute(
                    "UPDATE drivers SET assigned_order_id = NULL WHERE driver_id = ? AND assigned_order_id = ?",
                    (rec.driver_id, order_id),
                )
                self._conn.execute(
                    "UPDATE trucks SET assigned_order_id = NULL WHERE truck_id = ? AND assigned_order_id = ?",
                    (rec.truck_id, order_id),
                )
                self._conn.execute("DELETE FROM assignments WHERE order_id = ?", (order_id,))
            return rec

    def complete_assignment(self, order_id: str) -> AssignmentRecord:
        """Mark an assignment completed, free driver & truck, and add trip hours to driver."""
        with self._lock:
            rec = self.get_assignment(order_id)
            if rec.status == "completed":
                return rec
            completed_at = datetime.now(timezone.utc).isoformat()
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE drivers
                    SET assigned_order_id = NULL,
                        hours_driven_today = ROUND(hours_driven_today + ?, 2)
                    WHERE driver_id = ?
                    """,
                    (rec.estimated_hours, rec.driver_id),
                )
                self._conn.execute(
                    "UPDATE trucks SET assigned_order_id = NULL WHERE truck_id = ?",
                    (rec.truck_id,),
                )
                self._conn.execute(
                    "UPDATE assignments SET status = 'completed', completed_at_utc = ? WHERE order_id = ?",
                    (completed_at, order_id),
                )
            return self.get_assignment(order_id)

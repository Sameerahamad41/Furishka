"""Validated CSV fleet loader that handles untrusted/malformed input gracefully."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Dict, List, Tuple

from app.geo import DEPOTS
from app.models import Driver, FleetLoadReport, Truck

logger = logging.getLogger(__name__)


def _parse_bool(value: str) -> bool:
    norm = (value or "").strip().lower()
    if norm == "true":
        return True
    if norm == "false":
        return False
    raise ValueError(f"invalid boolean: {value!r}")


def load_fleet_from_csv(
    drivers_csv: Path,
    trucks_csv: Path,
) -> Tuple[List[Driver], List[Truck], FleetLoadReport]:
    """Load and validate drivers and trucks from CSV files, skipping malformed rows."""
    drivers: List[Driver] = []
    trucks: List[Truck] = []
    skipped: List[Dict[str, str]] = []

    seen_drivers: set[str] = set()
    with open(drivers_csv, "r", encoding="utf-8", newline="") as fh:
        for idx, row in enumerate(csv.DictReader(fh), start=2):
            did = (row.get("driver_id") or "").strip()
            try:
                if not did or did in seen_drivers:
                    raise ValueError("missing or duplicate driver_id")
                depot = (row.get("depot") or "").strip().upper()
                if depot not in DEPOTS:
                    raise ValueError(f"unknown depot: {depot!r}")
                licence = (row.get("licence_class") or "").strip().upper()
                if licence not in ("LMV", "HMV"):
                    raise ValueError(f"invalid licence_class: {licence!r}")
                hours = float(row["hours_driven_today"])
                if not (0.0 <= hours <= 9.0):
                    raise ValueError(f"hours_driven_today out of [0, 9]: {hours}")
                rating = float(row["rating"])
                if not (1.0 <= rating <= 5.0):
                    raise ValueError(f"rating out of [1, 5]: {rating}")

                drivers.append(
                    Driver(
                        driver_id=did,
                        name=(row.get("name") or "").strip() or did,
                        licence_class=licence,  # type: ignore[arg-type]
                        hazmat_certified=_parse_bool(row["hazmat_certified"]),
                        depot=depot,
                        hours_driven_today=hours,
                        on_duty=_parse_bool(row["on_duty"]),
                        rating=rating,
                    )
                )
                seen_drivers.add(did)
            except Exception as exc:
                logger.warning("Skipping invalid driver row %d (%s): %s", idx, did, exc)
                skipped.append({"file": "drivers.csv", "line": str(idx), "id": did, "reason": str(exc)})

    seen_trucks: set[str] = set()
    with open(trucks_csv, "r", encoding="utf-8", newline="") as fh:
        for idx, row in enumerate(csv.DictReader(fh), start=2):
            tid = (row.get("truck_id") or "").strip()
            try:
                if not tid or tid in seen_trucks:
                    raise ValueError("missing or duplicate truck_id")
                depot = (row.get("depot") or "").strip().upper()
                if depot not in DEPOTS:
                    raise ValueError(f"unknown depot: {depot!r}")
                cap_kg = float(row["capacity_kg"])
                cap_m3 = float(row["capacity_m3"])
                gvw_kg = float(row["gvw_kg"])
                if cap_kg <= 0 or cap_m3 <= 0 or gvw_kg <= 0:
                    raise ValueError("non-positive truck capacity/gvw")
                status = (row.get("status") or "").strip().lower()
                if status not in ("available", "maintenance"):
                    raise ValueError(f"invalid truck status: {status!r}")

                trucks.append(
                    Truck(
                        truck_id=tid,
                        type=(row.get("type") or "").strip(),
                        capacity_kg=cap_kg,
                        capacity_m3=cap_m3,
                        gvw_kg=gvw_kg,
                        refrigerated=_parse_bool(row["refrigerated"]),
                        hazmat_approved=_parse_bool(row["hazmat_approved"]),
                        depot=depot,
                        status=status,
                    )
                )
                seen_trucks.add(tid)
            except Exception as exc:
                logger.warning("Skipping invalid truck row %d (%s): %s", idx, tid, exc)
                skipped.append({"file": "trucks.csv", "line": str(idx), "id": tid, "reason": str(exc)})

    report = FleetLoadReport(
        drivers_loaded=len(drivers),
        trucks_loaded=len(trucks),
        skipped_rows=skipped,
    )
    return drivers, trucks, report

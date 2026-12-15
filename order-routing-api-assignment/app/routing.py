"""Core routing rules, pair scoring, and diagnostic failure explanations."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from app.geo import DEPOTS, estimate_trip_metrics
from app.models import Driver, OrderRequest, Truck

MAX_DAILY_HOURS = 9.0
MAX_DEPOT_PICKUP_KM = 100.0
HEAVY_GVW_THRESHOLD_KG = 7500.0


@dataclass(frozen=True)
class CandidateMatch:
    """A valid (driver, truck) pair and its calculated trip metrics and score."""

    depot: str
    driver: Driver
    truck: Truck
    depot_to_pickup_km: float
    pickup_to_drop_km: float
    total_distance_km: float
    estimated_hours: float
    score: float
    reason: str


def order_fingerprint(order: OrderRequest) -> str:
    """Stable SHA-256 hash of order attributes used for idempotent retry checks."""
    payload = json.dumps(order.model_dump(), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _score_pair(
    order: OrderRequest,
    driver: Driver,
    truck: Truck,
    deadhead_km: float,
) -> float:
    """Compute a lower-is-better dispatch penalty score for a valid pair."""
    # 1. Right-size truck: penalize unused capacity fraction and larger absolute truck size
    util = max(order.weight_kg / truck.capacity_kg, order.volume_m3 / truck.capacity_m3)
    wasted_capacity_penalty = max(0.0, 1.0 - util) * 40.0 + (truck.capacity_kg * 0.002)

    # 2. Preserve scarce specialty capabilities when order does not require them
    specialty_penalty = 0.0
    if not order.temp_controlled and truck.refrigerated:
        specialty_penalty += 15.0
    if not order.hazmat and truck.hazmat_approved:
        specialty_penalty += 12.0
    if not order.hazmat and driver.hazmat_certified:
        specialty_penalty += 12.0
    if truck.gvw_kg <= HEAVY_GVW_THRESHOLD_KG and driver.licence_class == "HMV":
        specialty_penalty += 3.0

    # 3. Distance / deadhead penalty
    deadhead_penalty = deadhead_km * 0.25

    # 4. Driver rating bonus (stronger for express) and daily hours balancing
    rating_weight = 8.0 if order.priority == "express" else 2.0
    driver_adjustment = driver.hours_driven_today * 1.0 - (driver.rating * rating_weight)

    return round(wasted_capacity_penalty + specialty_penalty + deadhead_penalty + driver_adjustment, 4)


def _build_reason(
    order: OrderRequest,
    driver: Driver,
    truck: Truck,
    deadhead_km: float,
    est_hours: float,
    candidates_count: int,
) -> str:
    util_pct = round(max(order.weight_kg / truck.capacity_kg, order.volume_m3 / truck.capacity_m3) * 100.0, 1)
    notes: List[str] = [
        f"Depot {driver.depot} ({deadhead_km:.1f} km deadhead, {est_hours:.2f}h est. trip)",
        f"truck {truck.truck_id} ({truck.type}, {util_pct}% capacity utilization)",
    ]
    if not order.temp_controlled and not truck.refrigerated:
        notes.append("preserved refrigerated fleet")
    if not order.hazmat and not driver.hazmat_certified:
        notes.append("preserved hazmat-certified drivers")
    if order.priority == "express":
        notes.append(f"express order assigned high-rated driver {driver.driver_id} ({driver.rating}/5.0)")
    else:
        notes.append(f"driver {driver.driver_id} ({driver.rating}/5.0, {driver.hours_driven_today}h driven today)")
    return f"Chosen from {candidates_count} valid pair(s): " + "; ".join(notes) + "."


def select_best_pair(
    order: OrderRequest,
    drivers: List[Driver],
    trucks: List[Truck],
) -> Tuple[Optional[CandidateMatch], List[str]]:
    """Evaluate all 8 hard rules and return ``(best_match, blocking_reasons)``."""
    candidates: List[CandidateMatch] = []
    rule_hits: Dict[str, str] = {}

    for depot in sorted(DEPOTS.keys()):
        deadhead_km, haul_km, total_km, est_hours = estimate_trip_metrics(
            depot,
            order.pickup_lat,
            order.pickup_lon,
            order.drop_lat,
            order.drop_lon,
        )

        # Rule 8: pickup within 100 km of depot
        if deadhead_km > MAX_DEPOT_PICKUP_KM:
            rule_hits.setdefault(
                "Rule 8 (depot_radius)",
                f"Pickup is {deadhead_km:.1f} km from {depot} (> {MAX_DEPOT_PICKUP_KM:.0f} km limit).",
            )
            continue

        depot_trucks = [t for t in trucks if t.depot == depot]
        depot_drivers = [d for d in drivers if d.depot == depot]

        avail_trucks = [t for t in depot_trucks if t.is_available]
        avail_drivers = [d for d in depot_drivers if d.is_available]

        if not avail_trucks:
            rule_hits.setdefault(
                "Rule 1 (truck_availability)",
                f"No available trucks at depot {depot} (all in maintenance or assigned).",
            )
            continue
        if not avail_drivers:
            rule_hits.setdefault(
                "Rule 1 (driver_availability)",
                f"No available on-duty drivers at depot {depot}.",
            )
            continue

        # Filter trucks by Rules 2, 3, 4
        valid_trucks: List[Truck] = []
        for t in avail_trucks:
            if t.capacity_kg < order.weight_kg or t.capacity_m3 < order.volume_m3:
                rule_hits.setdefault(
                    "Rule 2 (capacity)",
                    f"Order ({order.weight_kg} kg, {order.volume_m3} m3) exceeds available truck capacity at {depot}.",
                )
                continue
            if order.temp_controlled and not t.refrigerated:
                rule_hits.setdefault(
                    "Rule 3 (refrigeration)",
                    f"Order requires refrigeration, but candidate trucks at {depot} are not refrigerated.",
                )
                continue
            if order.hazmat and not t.hazmat_approved:
                rule_hits.setdefault(
                    "Rule 4 (hazmat_truck)",
                    f"Order is hazmat, but candidate trucks at {depot} are not hazmat_approved.",
                )
                continue
            valid_trucks.append(t)

        if not valid_trucks:
            continue

        # Pair valid trucks with valid drivers (Rules 4, 5, 6, 7)
        for t in valid_trucks:
            for d in avail_drivers:
                if order.hazmat and not d.hazmat_certified:
                    rule_hits.setdefault(
                        "Rule 4 (hazmat_driver)",
                        f"Order is hazmat, but available drivers at {depot} lack hazmat_certified.",
                    )
                    continue
                if t.gvw_kg > HEAVY_GVW_THRESHOLD_KG and d.licence_class != "HMV":
                    rule_hits.setdefault(
                        "Rule 5 (hmv_licence)",
                        f"Truck {t.truck_id} (GVW {t.gvw_kg:.0f} kg > 7500 kg) requires an HMV licence.",
                    )
                    continue
                if d.hours_driven_today + est_hours > MAX_DAILY_HOURS:
                    rule_hits.setdefault(
                        "Rule 7 (max_hours)",
                        f"Trip requires {est_hours:.2f}h; combined with driver's hours_driven_today exceeds {MAX_DAILY_HOURS:.1f}h daily limit.",
                    )
                    continue

                sc = _score_pair(order, d, t, deadhead_km)
                candidates.append(
                    CandidateMatch(
                        depot=depot,
                        driver=d,
                        truck=t,
                        depot_to_pickup_km=round(deadhead_km, 2),
                        pickup_to_drop_km=round(haul_km, 2),
                        total_distance_km=round(total_km, 2),
                        estimated_hours=round(est_hours, 2),
                        score=sc,
                        reason="",  # populated once winner and candidate count are known
                    )
                )

    if not candidates:
        return None, [f"{k}: {v}" for k, v in rule_hits.items()]

    candidates.sort(key=lambda c: (c.score, c.estimated_hours, c.truck.truck_id, c.driver.driver_id))
    best = candidates[0]
    reason = _build_reason(
        order=order,
        driver=best.driver,
        truck=best.truck,
        deadhead_km=best.depot_to_pickup_km,
        est_hours=best.estimated_hours,
        candidates_count=len(candidates),
    )
    return (
        CandidateMatch(
            depot=best.depot,
            driver=best.driver,
            truck=best.truck,
            depot_to_pickup_km=best.depot_to_pickup_km,
            pickup_to_drop_km=best.pickup_to_drop_km,
            total_distance_km=best.total_distance_km,
            estimated_hours=best.estimated_hours,
            score=best.score,
            reason=reason,
        ),
        [],
    )

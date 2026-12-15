"""Geospatial utilities and depot coordinates."""
from __future__ import annotations

import math
from typing import Dict, Tuple

EARTH_RADIUS_KM = 6371.0

DEPOTS: Dict[str, Tuple[float, float]] = {
    "DEL": (28.6139, 77.2090),
    "BOM": (19.0760, 72.8777),
    "BLR": (12.9716, 77.5946),
    "HYD": (17.3850, 78.4867),
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in km using Earth radius 6,371 km."""
    phi1, lam1, phi2, lam2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dphi = phi2 - phi1
    dlam = lam2 - lam1
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, a)))


def estimate_trip_metrics(
    depot: str,
    pickup_lat: float,
    pickup_lon: float,
    drop_lat: float,
    drop_lon: float,
) -> Tuple[float, float, float, float]:
    """Return ``(depot_to_pickup_km, pickup_to_drop_km, total_distance_km, estimated_hours)``."""
    d_lat, d_lon = DEPOTS[depot]
    deadhead_km = haversine_km(d_lat, d_lon, pickup_lat, pickup_lon)
    haul_km = haversine_km(pickup_lat, pickup_lon, drop_lat, drop_lon)
    total_km = deadhead_km + haul_km
    est_hours = total_km / 40.0 + 0.5
    return deadhead_km, haul_km, total_km, est_hours

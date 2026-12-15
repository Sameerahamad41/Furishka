"""Pydantic request/response schemas and domain records."""
from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


LicenceClass = Literal["LMV", "HMV"]
Priority = Literal["express", "standard"]
TruckStatus = Literal["available", "maintenance", "assigned"]
AssignmentStatus = Literal["assigned", "completed"]


class Driver(BaseModel):
    driver_id: str
    name: str
    licence_class: LicenceClass
    hazmat_certified: bool
    depot: str
    hours_driven_today: float
    on_duty: bool
    rating: float
    assigned_order_id: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return self.on_duty and self.assigned_order_id is None


class Truck(BaseModel):
    truck_id: str
    type: str
    capacity_kg: float
    capacity_m3: float
    gvw_kg: float
    refrigerated: bool
    hazmat_approved: bool
    depot: str
    status: str
    assigned_order_id: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return self.status == "available" and self.assigned_order_id is None


class OrderRequest(BaseModel):
    order_id: str = Field(..., min_length=1, max_length=64)
    customer: str = Field(..., min_length=1, max_length=128)
    pickup_lat: float = Field(..., ge=-90.0, le=90.0)
    pickup_lon: float = Field(..., ge=-180.0, le=180.0)
    drop_lat: float = Field(..., ge=-90.0, le=90.0)
    drop_lon: float = Field(..., ge=-180.0, le=180.0)
    weight_kg: float = Field(..., gt=0.0)
    volume_m3: float = Field(..., gt=0.0)
    temp_controlled: bool = False
    hazmat: bool = False
    priority: Priority = "standard"

    @field_validator("order_id", "customer")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class BatchRouteRequest(BaseModel):
    orders: List[OrderRequest] = Field(..., min_length=1)


class AssignmentRecord(BaseModel):
    order_id: str
    customer: str
    depot: str
    driver_id: str
    driver_name: str
    truck_id: str
    truck_type: str
    depot_to_pickup_km: float
    pickup_to_drop_km: float
    total_distance_km: float
    estimated_hours: float
    score: float
    reason: str
    priority: Priority
    status: AssignmentStatus
    order_fingerprint: str
    created_at_utc: str
    completed_at_utc: Optional[str] = None


class RouteSuccessResponse(BaseModel):
    status: Literal["assigned", "completed"]
    idempotent_replay: bool = False
    assignment: AssignmentRecord


class UnroutableDetail(BaseModel):
    order_id: str
    status: Literal["unroutable"] = "unroutable"
    blocking_rules: List[str]
    summary: str


class BatchOrderError(BaseModel):
    order_id: str
    status: Literal["unroutable", "conflict", "duplicate_in_batch"]
    blocking_rules: List[str] = Field(default_factory=list)
    summary: str


class BatchRouteResponse(BaseModel):
    total_received: int
    assigned_count: int
    replayed_count: int
    unroutable_count: int
    results: List[RouteSuccessResponse]
    errors: List[BatchOrderError]


class FleetLoadReport(BaseModel):
    drivers_loaded: int
    trucks_loaded: int
    skipped_rows: List[Dict[str, str]]

"""FastAPI application exposing the Order Routing API."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, status
from fastapi.responses import JSONResponse

from app.models import (
    AssignmentRecord,
    BatchRouteRequest,
    BatchRouteResponse,
    Driver,
    OrderRequest,
    RouteSuccessResponse,
    Truck,
)
from app.store import (
    AssignmentNotFoundError,
    FleetStore,
    InvalidStateTransitionError,
    OrderConflictError,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"


def create_app(
    drivers_csv: Path = DEFAULT_DATA_DIR / "drivers.csv",
    trucks_csv: Path = DEFAULT_DATA_DIR / "trucks.csv",
    db_path: Path | str = DEFAULT_DATA_DIR / "state.db",
) -> FastAPI:
    """Create and configure a FastAPI application bound to a ``FleetStore``."""
    store = FleetStore(drivers_csv=drivers_csv, trucks_csv=trucks_csv, db_path=db_path)

    app = FastAPI(
        title="Furnishka Order Routing API",
        version="1.0.0",
        description="Routes delivery orders to valid (driver, truck) pairs across depots.",
    )
    app.state.store = store

    @app.get("/health")
    def health() -> Dict[str, object]:
        return {
            "status": "ok",
            "drivers_loaded": store.load_report.drivers_loaded,
            "trucks_loaded": store.load_report.trucks_loaded,
            "skipped_csv_rows": len(store.load_report.skipped_rows),
        }

    @app.get("/drivers", response_model=List[Driver])
    def get_drivers(
        available_only: bool = Query(False, description="Filter to on-duty unassigned drivers"),
        depot: Optional[str] = Query(None, description="Optional depot filter (DEL, BOM, BLR, HYD)"),
    ) -> List[Driver]:
        return store.list_drivers(available_only=available_only, depot=depot)

    @app.get("/trucks", response_model=List[Truck])
    def get_trucks(
        available_only: bool = Query(False, description="Filter to available unassigned trucks"),
        depot: Optional[str] = Query(None, description="Optional depot filter (DEL, BOM, BLR, HYD)"),
    ) -> List[Truck]:
        return store.list_trucks(available_only=available_only, depot=depot)

    @app.post("/orders/route", response_model=RouteSuccessResponse)
    def route_order(order: OrderRequest):
        try:
            success, unroutable = store.route_order(order)
        except OrderConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

        if unroutable is not None:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                content=unroutable.model_dump(),
            )
        return success

    @app.post("/orders/route-batch", response_model=BatchRouteResponse)
    def route_batch(payload: BatchRouteRequest) -> BatchRouteResponse:
        return store.route_batch(payload.orders)

    @app.get("/assignments", response_model=List[AssignmentRecord])
    def list_assignments() -> List[AssignmentRecord]:
        return store.list_assignments()

    @app.get("/assignments/{order_id}", response_model=AssignmentRecord)
    def get_assignment(order_id: str) -> AssignmentRecord:
        try:
            return store.get_assignment(order_id)
        except AssignmentNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    @app.delete("/assignments/{order_id}")
    def cancel_assignment(order_id: str) -> Dict[str, object]:
        try:
            released = store.cancel_assignment(order_id)
        except AssignmentNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
        except InvalidStateTransitionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

        return {
            "status": "cancelled",
            "order_id": order_id,
            "released_driver_id": released.driver_id,
            "released_truck_id": released.truck_id,
        }

    @app.post("/assignments/{order_id}/complete", response_model=AssignmentRecord)
    def complete_assignment(order_id: str) -> AssignmentRecord:
        try:
            return store.complete_assignment(order_id)
        except AssignmentNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return app


app = create_app()

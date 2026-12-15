"""Run sample orders from data/orders.csv through the Order Routing API (in-process)."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.main import create_app  # noqa: E402
from app.models import OrderRequest  # noqa: E402


def main() -> None:
    app = create_app(
        drivers_csv=ROOT / "data" / "drivers.csv",
        trucks_csv=ROOT / "data" / "trucks.csv",
        db_path=":memory:",
    )
    client = TestClient(app)

    valid_orders = []
    invalid_rows = []
    with open(ROOT / "data" / "orders.csv", "r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                ord_obj = OrderRequest(
                    order_id=row["order_id"],
                    customer=row["customer"],
                    pickup_lat=float(row["pickup_lat"]),
                    pickup_lon=float(row["pickup_lon"]),
                    drop_lat=float(row["drop_lat"]),
                    drop_lon=float(row["drop_lon"]),
                    weight_kg=float(row["weight_kg"]),
                    volume_m3=float(row["volume_m3"]),
                    temp_controlled=row["temp_controlled"].strip().lower() == "true",
                    hazmat=row["hazmat"].strip().lower() == "true",
                    priority=row["priority"].strip().lower(),  # type: ignore[arg-type]
                )
                valid_orders.append(ord_obj.model_dump())
            except Exception as exc:
                invalid_rows.append((row["order_id"], str(exc)))

    print(f"CSV validation: {len(valid_orders)} valid orders, {len(invalid_rows)} invalid orders")
    for oid, err in invalid_rows:
        print(f"  INVALID {oid}: {err}")

    resp = client.post("/orders/route-batch", json={"orders": valid_orders})
    data = resp.json()
    print(
        f"Batch result: received={data['total_received']}, assigned={data['assigned_count']}, "
        f"unroutable={data['unroutable_count']}, errors={len(data['errors'])}"
    )
    for item in data["results"]:
        a = item["assignment"]
        print(
            f"  ASSIGNED {a['order_id']} [{a['priority']}] -> depot={a['depot']} "
            f"driver={a['driver_id']} truck={a['truck_id']} ({a['truck_type']}) "
            f"hrs={a['estimated_hours']} | {a['reason']}"
        )
    for err in data["errors"]:
        print(f"  {err['status'].upper()} {err['order_id']}: {err['summary']} -> {err['blocking_rules']}")


if __name__ == "__main__":
    main()

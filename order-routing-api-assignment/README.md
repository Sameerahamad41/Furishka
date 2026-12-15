# Order Routing API Assignment

A thread-safe, SQLite-persisted FastAPI service that routes delivery orders to the optimal valid `(driver, truck)` pair across four depots (`DEL`, `BOM`, `BLR`, `HYD`), or returns clear rule-by-rule diagnostics explaining why an order cannot be routed.

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Run the API Service

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

### 3. Run Automated Tests (One Command)

```bash
python -m unittest discover -s tests -v
```

### 4. Run Sample Fleet Simulation (`data/orders.csv`)

```bash
python scripts/route_sample_orders.py
```

---

## Endpoints & Example Calls

| Method & Path | Purpose |
|---|---|
| `GET /health` | Service status & CSV fleet load report |
| `GET /drivers?available_only=true&depot=DEL` | List drivers (optionally filter available / depot) |
| `GET /trucks?available_only=true&depot=DEL` | List trucks (optionally filter available / depot) |
| `POST /orders/route` | Route a single order |
| `POST /orders/route-batch` | Route multiple orders in priority & scarcity order |
| `GET /assignments` | List all active and completed assignments |
| `GET /assignments/{order_id}` | Retrieve assignment by `order_id` |
| `DELETE /assignments/{order_id}` | Cancel an open assignment and release driver & truck |
| `POST /assignments/{order_id}/complete` | Mark delivered, release truck & driver, add trip hours |

### Example: Route a Single Order

```bash
curl -X POST http://127.0.0.1:8000/orders/route \
  -H "Content-Type: application/json" \
  -d '{
    "order_id": "O0100",
    "customer": "Customer 10",
    "pickup_lat": 28.62,
    "pickup_lon": 77.21,
    "drop_lat": 28.70,
    "drop_lon": 77.30,
    "weight_kg": 450,
    "volume_m3": 2.1,
    "temp_controlled": false,
    "hazmat": false,
    "priority": "express"
  }'
```

---

## Scoring Rule: Choosing Between Valid `(driver, truck)` Pairs

Every pair must first satisfy all **8 hard rules** (availability, weight/volume capacity, refrigeration, hazmat truck + driver certification, `HMV` licence for `gvw_kg > 7,500`, same depot, `<= 9.0` hours/day, pickup `<= 100` km from depot).

Among valid pairs, the engine minimizes a transparent **dispatch penalty score** (lower is better):

1. **Truck Right-Sizing (`0..40+` pts):** `(1 - max(weight_kg/capacity_kg, volume_m3/capacity_m3)) * 40 + 0.002 * capacity_kg` — prevents wasting a `20ft` (7,000 kg) truck on a light parcel when a `mini` (750 kg) or `14ft` (4,000 kg) fits.
2. **Specialty Fleet Preservation:**
   - `+15` if a non-`temp_controlled` order uses a `refrigerated` truck.
   - `+12` if a non-`hazmat` order uses a `hazmat_approved` truck.
   - `+12` if a non-`hazmat` order uses a `hazmat_certified` driver.
   - `+3` if a light truck (`<= 7,500 kg` GVW) uses an `HMV` driver.
3. **Deadhead Distance (`0.25 * depot_to_pickup_km`):** Favors the closest eligible depot.
4. **Driver Rating & Hours Balance:**
   - Express orders apply `-8.0 * rating` (strongly prioritizing top-rated drivers).
   - Standard orders apply `-2.0 * rating + 1.0 * hours_driven_today` (balanced workload across drivers).

---

## Real-World Behaviour & Engineering Assumptions (Part C)

1. **Repeated Calls (Idempotency):**
   - Each assignment stores a SHA-256 `order_fingerprint` of the request payload.
   - Retrying `POST /orders/route` with the same `order_id` and identical payload returns the existing assignment (`"idempotent_replay": true`) without double-booking.
   - Retrying the same `order_id` with a *modified* payload returns `409 Conflict`.
2. **Concurrent Requests:**
   - All state reads/writes inside `FleetStore` are guarded by a re-entrant mutex (`threading.RLock`) backed by transactional SQLite updates, preventing two concurrent requests from claiming the same driver or truck.
3. **Batch Processing Order (`POST /orders/route-batch`):**
   - Duplicate `order_id`s within the same batch are detected upfront (identical duplicates flagged `duplicate_in_batch`, conflicting ones `conflict`).
   - Remaining orders are sorted: `express` before `standard`, then multi-constraint orders (`temp_controlled` + `hazmat`), then heaviest `weight_kg` / `volume_m3` descending. This reserves scarce heavy/reefer capacity for orders that strictly require it before small parcels consume them.
   - One unroutable order never fails the batch: it is reported in `errors` with `blocking_rules`, while valid orders proceed.
4. **Bad Input Validation:**
   - Pydantic enforces `weight_kg > 0`, `volume_m3 > 0`, valid lat/lon bounds (`[-90, 90]`, `[-180, 180]`), non-blank `order_id`/`customer`, and `priority in ('express', 'standard')`, returning `422` field-level validation errors.
5. **Untrusted CSV Data (`app/loader.py` & `data/orders.csv`):**
   - `drivers.csv` and `trucks.csv` rows are validated on load (depot membership, positive capacities, `0 <= hours <= 9`, `1 <= rating <= 5`, duplicate IDs); invalid rows are logged and skipped cleanly (`skipped_csv_rows` exposed in `/health`).
   - Note on `data/orders.csv`: `O0026` (9,000 kg > max 7,000 kg), `O0027` (temp+hazmat at BOM with no hazmat-certified driver), `O0020` (39.7 m3 > max 38.0 m3), `O0028` (zero weight), `O0029` (31.88h trip > 9h limit), and duplicate `O0001` are all handled cleanly without 500 errors.
6. **Restart Persistence:**
   - Fleet state and assignments persist to `data/state.db` (SQLite). On first boot, `drivers.csv` and `trucks.csv` seed the database; subsequent restarts recover active assignments and accumulated `hours_driven_today` automatically.

## What I Would Do Next

- Replace straight-line haversine estimates with real road-network routing (OSRM / Google Distance Matrix) and time-window delivery SLAs.
- Add driver shift end-times and depot-return deadhead time to the 9-hour rule.
- Support explicit `Idempotency-Key` headers and PostgreSQL `SELECT ... FOR UPDATE` for multi-worker horizontal scaling.

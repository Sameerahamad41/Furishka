# Furnishka Technical Assignments — Solutions

This repository contains completed solutions for both mandatory Furnishka technical assignments:

1. **[CRM Lifecycle ETL](crm-lifecycle-etl-assignment/README.md)** (`crm-lifecycle-etl-assignment/`)
2. **[Order Routing API](order-routing-api-assignment/README.md)** (`order-routing-api-assignment/`)

---

## 1. CRM Lifecycle ETL (`crm-lifecycle-etl-assignment/`)

Python + SQLite ETL pipeline that cleans and deduplicates raw CRM exports, quarantines unusable rows with explicit reasons, scores lead engagement, classifies every canonical lead into a single lifecycle stage and owning team, loads an idempotent relational warehouse, and exports per-team work queues.

### Quick Run & Tests (Python 3.9+ stdlib only)

```bash
cd crm-lifecycle-etl-assignment
python -m src.pipeline --as-of 2026-11-16
python -m unittest discover -s tests -v
```

- **Key Deliverables:**
  - Lifecycle & operations design: [`docs/lifecycle_design.md`](crm-lifecycle-etl-assignment/docs/lifecycle_design.md)
  - Data quality findings & assumptions: [`docs/decisions.md`](crm-lifecycle-etl-assignment/docs/decisions.md)
  - Part C SQL analytics & results: [`sql/analytics.sql`](crm-lifecycle-etl-assignment/sql/analytics.sql)
  - Sample outputs: [`output/rejects.csv`](crm-lifecycle-etl-assignment/output/rejects.csv), `output/queues/*.csv`, [`output/warehouse.db`](crm-lifecycle-etl-assignment/output/warehouse.db)
  - Automated tests: **13/13 passing**

---

## 2. Order Routing API (`order-routing-api-assignment/`)

Thread-safe, SQLite-persisted FastAPI service that evaluates all 8 hard routing rules, selects the optimal `(driver, truck)` pair using a right-sizing and specialty-preservation scoring rule, handles idempotent retries, concurrency, batch prioritization, and returns detailed blocking rules for unroutable orders.

### Quick Run & Tests

```bash
cd order-routing-api-assignment
pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/route_sample_orders.py
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- **Key Deliverables:**
  - API & scoring documentation: [`order-routing-api-assignment/README.md`](order-routing-api-assignment/README.md)
  - FastAPI application (`app/`): `GET /health`, `GET /drivers`, `GET /trucks`, `POST /orders/route`, `POST /orders/route-batch`, `GET /assignments`, `GET /assignments/{order_id}`, `DELETE /assignments/{order_id}`, `POST /assignments/{order_id}/complete`
  - Automated tests: **16/16 passing**

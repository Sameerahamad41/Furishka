# Engineering Decisions, Data Quality Findings & Trade-offs

## 1. Data Anomalies Discovered & How They Were Handled

| Source | Issue Found | Count | Handling |
|---|---|---|---|
| `leads.csv` | Blank emails (`L8000`–`L8004`) | 5 | Quarantined (`missing_email`) |
| `leads.csv` | Invalid email syntax (`L8500`–`L8503`: `john.doe@@mail.com`, `no-at-sign.com`, `a@b`, `x y@z.com`) | 4 | Quarantined (`invalid_email`) |
| `leads.csv` | Duplicate emails (`L9000`–`L9009`, padded uppercase) | 10 | Merged into earliest `created_date` canonical lead; duplicates logged to `rejects.csv` (`duplicate_email_merged_into:<id>`) |
| `leads.csv` | Placeholder phones (`12345`) & missing phones | 66 + 82 | Normalized to `NULL` with `phone_valid = 0`; lead retained since email is the primary person key |
| `leads.csv` | Mixed country values (`US`/`USA`/`United States`, `IN`/`india`/`India`, `UK`/`United Kingdom`, blanks) | All | Standardized to ISO-style codes (`US`, `IN`, `UK`, `DE`, `UAE`, `Unknown`) |
| `leads.csv` | Mixed `lead_status` casing (`NEW`, `new`, `QUALIFIED`, etc.) | All | Normalized to Title Case |
| `activities.csv` | Duplicate `activity_id` (`A00317`, `A00586`, `A00646`, `A00725`, `A00791`, `A00816`) | 6 | Kept first row; duplicates quarantined (`duplicate_activity_id`) |
| `activities.csv` | Future `activity_date` > `2026-11-16` (`A00954`–`A00957`) | 4 | Quarantined (`future_activity_date`) |
| `activities.csv` | Activities for quarantined leads (`L8000`–`L8004`) | 5 | Quarantined (`parent_lead_quarantined`) |
| `activities.csv` | Orphan `lead_id`s (`L7771`–`L7776`) | 6 | Quarantined (`orphan_lead_id`) |
| `activities.csv` | Activities on merged duplicate leads (`L9000`–`L9009`) | 20 | Remapped `lead_id` to the surviving canonical lead so no engagement history is lost |
| `orders.csv` | Currency formatting (`"$24,000"`), mixed dates, orphan `lead_id`s (`L7771`, `L7772`) | 2 orphans | Currency/dates parsed; orphan orders quarantined (`orphan_lead_id`) |
| `tickets.csv` | Mixed dates, orphan `lead_id` (`L7773`) | 1 orphan | Dates parsed; orphan ticket quarantined (`orphan_lead_id`) |
| `opportunities.csv` | Currency formatting (`"$60,000"`), mixed dates | All | Parsed cleanly; future `close_date` allowed for open pipeline stages |

---

## 2. Key Architectural Trade-offs

1. **SQLite + Python Standard Library vs. DuckDB/dbt**
   - *Choice:* Pure Python 3 standard library + SQLite (`output/warehouse.db`).
   - *Why:* Zero external dependency friction—any reviewer can run the pipeline and tests immediately from a clean checkout without compiling packages. SQLite enforces foreign keys (`PRAGMA foreign_keys = ON`) and supports full SQL analytics. Moving to DuckDB or Postgres/dbt later requires only swapping the loader in `src/load.py`.

2. **Transactional Snapshot-Safe Idempotency vs. Append-Only Incremental**
   - *Choice:* Current-state warehouse tables (`dim_leads`, `fact_*`, `lead_lifecycle_routing`) are refreshed atomically inside a single SQLite transaction per run, while `lead_lifecycle_snapshots` uses `INSERT OR REPLACE` keyed by `(snapshot_date, lead_id)`.
   - *Why:* Re-running for the same `as_of_date` never creates duplicate leads, activities, orders, or queue rows, and cleans up any records deleted upstream, while historical daily snapshots remain preserved across dates.

3. **Canonical Lead Selection on Deduplication**
   - *Choice:* Keep the earliest `created_date` (tie-breaking on lowest `lead_id`), coalesce blank optional attributes (`phone`, `company_size`, `owner`) from newer duplicates, and re-point child events to the canonical `lead_id`.
   - *Why:* Preserves true cohort acquisition dates (`created_date`) and keeps existing `orders`/`opportunities`/`tickets` attached while absorbing newer marketing touches (`L9000`–`L9009`).

4. **Archive Queue for Disqualified Leads**
   - *Choice:* Route `Disqualified` leads explicitly to stage `Disqualified` / team `Archive` (`output/queues/archive.csv`) rather than dropping them.
   - *Why:* Every clean lead receives exactly one stage and team for full reconciliation (`SUM(queues) == COUNT(dim_leads) == 240`).

---

## 3. What I Would Do With More Time

- **Incremental CDC ingestion:** Track `updated_at` / content hashes in `etl_run_log` to process only changed leads and new child events.
- **Fuzzy company/phone deduplication:** Catch duplicates when two contacts share a domain + name even if one used a personal alias.
- **Time-decayed lead scoring:** Apply exponential half-life decay (e.g., 30-day half-life) so older bursts of activity fade naturally without waiting for the 90-day dormancy cutoff.
- **Automated Slack/email digest alerts:** Post high-priority `Service` escalations and 14-day `Urgent` renewals directly from the nightly run.

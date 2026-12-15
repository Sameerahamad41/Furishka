# CRM Lifecycle ETL Assignment

A reproducible, idempotent Python + SQLite ETL pipeline that extracts raw CRM CSV exports, cleans and deduplicates records (quarantining every bad row with an explicit reason), scores lead engagement, classifies every clean lead into a single lifecycle stage and owning team, loads a relational SQLite warehouse, and exports per-team work queues.

## Project Structure

```text
crm-lifecycle-etl-assignment/
  config/routing_rules.json   # Configurable activity weights, thresholds & rule_version
  data/raw/                   # Provided raw CRM CSVs (leads, activities, opportunities, orders, tickets)
  docs/
    DATA_DICTIONARY.md        # Source column reference
    lifecycle_design.md       # Part A lifecycle stages, precedence, and Part D ops design
    decisions.md              # Data quality findings, assumptions, and trade-offs
  src/
    config.py                 # Rule config & reproducible as_of_date loader
    extract.py                # CSV extraction with row-count logging
    clean.py                  # Field standardization, email dedup, child remapping, quarantine
    scoring.py                # Weighted activity lead scoring
    lifecycle.py              # Stage classification, team routing, priority & reason
    load.py                   # Idempotent SQLite warehouse + daily snapshots + team queues + rejects.csv
    pipeline.py               # CLI orchestrator
  sql/analytics.sql           # Part C SQL answers and observed results
  tests/                      # Unit and end-to-end idempotency tests
  output/                     # Generated warehouse.db, rejects.csv, and queues/*.csv
```

## Quick Start

Requires **Python 3.9+** (uses Python standard library only—no third-party packages required).

### 1. Run the ETL Pipeline

```bash
python -m src.pipeline --as-of 2026-11-16
```

Re-running the same command is idempotent: warehouse row counts, `output/rejects.csv`, and `output/queues/*.csv` remain identical without duplicating records.

### 2. Run Automated Tests

```bash
python -m unittest discover -s tests -v
```

### 3. Inspect Warehouse & Run Analytics SQL

Using `sqlite3` CLI or Python:

```bash
python -c "import sqlite3; c=sqlite3.connect('output/warehouse.db'); print(c.execute('SELECT lifecycle_stage, COUNT(*) FROM lead_lifecycle_routing GROUP BY 1 ORDER BY 2 DESC').fetchall())"
```

All five Part C analytical queries and their observed results are documented in [`sql/analytics.sql`](sql/analytics.sql).

## Summary of Run (`as_of_date = 2026-11-16`)

- **Raw rows extracted:** 259 leads, 963 activities, 99 opportunities, 68 orders, 82 tickets
- **Clean rows loaded:** 240 canonical leads, 942 activities, 99 opportunities, 66 orders, 81 tickets
- **Quarantined / merged rows (`output/rejects.csv`):** 43 total (9 invalid/missing emails, 10 merged duplicate leads, 21 bad/duplicate/future/orphan activities, 2 orphan orders, 1 orphan ticket)
- **Top acquisition channel (SQL-or-better share):** `Paid Search` at **55.88%** (19/34)
- **Customer LTV in 60-day renewal window:** **$423,000.00** across 12 customers (**$298,000.00** across 9 in `Renewals`; 3 totaling **$125,000.00** held in `Service` due to active High-severity tickets)

"""Idempotent SQLite warehouse loader, team queue exporter, and rejects writer."""
from __future__ import annotations

import csv
import json
import logging
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from src.clean import CleanDataset, RejectRecord
from src.config import PipelineConfig
from src.lifecycle import PRIORITY_RANK, RoutedLead

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS dim_leads (
    lead_id TEXT PRIMARY KEY,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT,
    phone_valid INTEGER NOT NULL,
    company TEXT,
    company_size INTEGER,
    industry TEXT,
    country TEXT NOT NULL,
    source TEXT NOT NULL,
    lead_status TEXT NOT NULL,
    created_date TEXT NOT NULL,
    owner TEXT,
    merged_lead_ids TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_activities (
    activity_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    activity_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES dim_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS fact_opportunities (
    opp_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    amount REAL NOT NULL,
    close_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES dim_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS fact_orders (
    order_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    order_date TEXT NOT NULL,
    amount REAL NOT NULL,
    contract_end_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES dim_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS fact_tickets (
    ticket_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    opened_date TEXT NOT NULL,
    status TEXT NOT NULL,
    severity TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES dim_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS lead_lifecycle_routing (
    lead_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    company TEXT,
    company_size INTEGER,
    country TEXT NOT NULL,
    source TEXT NOT NULL,
    lead_status TEXT NOT NULL,
    lead_score INTEGER NOT NULL,
    activity_count INTEGER NOT NULL,
    last_activity_date TEXT,
    has_order INTEGER NOT NULL,
    lifetime_value REAL NOT NULL,
    latest_order_date TEXT,
    latest_contract_end_date TEXT,
    open_opp_stage TEXT,
    open_opp_amount REAL,
    active_ticket_count INTEGER NOT NULL,
    highest_active_severity TEXT,
    lifecycle_stage TEXT NOT NULL,
    assigned_team TEXT NOT NULL,
    priority TEXT NOT NULL,
    routing_reason TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES dim_leads(lead_id)
);

CREATE TABLE IF NOT EXISTS lead_lifecycle_snapshots (
    snapshot_date TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    lifecycle_stage TEXT NOT NULL,
    assigned_team TEXT NOT NULL,
    priority TEXT NOT NULL,
    lead_score INTEGER NOT NULL,
    rule_version TEXT NOT NULL,
    PRIMARY KEY (snapshot_date, lead_id)
);

CREATE TABLE IF NOT EXISTS quarantine_records (
    source_table TEXT NOT NULL,
    record_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    PRIMARY KEY (source_table, record_id, reason)
);

CREATE TABLE IF NOT EXISTS etl_run_log (
    as_of_date TEXT PRIMARY KEY,
    run_timestamp_utc TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    raw_counts_json TEXT NOT NULL,
    clean_counts_json TEXT NOT NULL,
    quarantined_count INTEGER NOT NULL
);
"""


def _slugify_team(team_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", team_name.lower()).strip("_")
    return slug


def load_warehouse(
    db_path: Path,
    dataset: CleanDataset,
    routed: List[RoutedLead],
    raw_counts: Dict[str, int],
    cfg: PipelineConfig,
) -> None:
    """Persist cleaned CRM tables, routing decisions, snapshots, and rejects idempotently."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(SCHEMA_SQL)

        with conn:
            # Replace current-state tables atomically so re-runs are 100% idempotent
            # and handle removed/changed source rows without duplicating records.
            for tbl in (
                "lead_lifecycle_routing",
                "fact_tickets",
                "fact_orders",
                "fact_opportunities",
                "fact_activities",
                "dim_leads",
                "quarantine_records",
            ):
                conn.execute(f"DELETE FROM {tbl};")

            conn.executemany(
                """
                INSERT INTO dim_leads (
                    lead_id, first_name, last_name, email, phone, phone_valid,
                    company, company_size, industry, country, source, lead_status,
                    created_date, owner, merged_lead_ids
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        l.lead_id,
                        l.first_name,
                        l.last_name,
                        l.email,
                        l.phone,
                        int(l.phone_valid),
                        l.company,
                        l.company_size,
                        l.industry,
                        l.country,
                        l.source,
                        l.lead_status,
                        l.created_date.isoformat(),
                        l.owner,
                        ",".join(l.merged_lead_ids),
                    )
                    for l in dataset.leads
                ],
            )

            conn.executemany(
                "INSERT INTO fact_activities (activity_id, lead_id, activity_type, activity_date) VALUES (?, ?, ?, ?)",
                [
                    (a.activity_id, a.lead_id, a.activity_type, a.activity_date.isoformat())
                    for a in dataset.activities
                ],
            )

            conn.executemany(
                "INSERT INTO fact_opportunities (opp_id, lead_id, stage, amount, close_date) VALUES (?, ?, ?, ?, ?)",
                [
                    (o.opp_id, o.lead_id, o.stage, o.amount, o.close_date.isoformat())
                    for o in dataset.opportunities
                ],
            )

            conn.executemany(
                "INSERT INTO fact_orders (order_id, lead_id, order_date, amount, contract_end_date) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        o.order_id,
                        o.lead_id,
                        o.order_date.isoformat(),
                        o.amount,
                        o.contract_end_date.isoformat(),
                    )
                    for o in dataset.orders
                ],
            )

            conn.executemany(
                "INSERT INTO fact_tickets (ticket_id, lead_id, opened_date, status, severity) VALUES (?, ?, ?, ?, ?)",
                [
                    (tk.ticket_id, tk.lead_id, tk.opened_date.isoformat(), tk.status, tk.severity)
                    for tk in dataset.tickets
                ],
            )

            conn.executemany(
                """
                INSERT INTO lead_lifecycle_routing (
                    lead_id, full_name, email, company, company_size, country, source,
                    lead_status, lead_score, activity_count, last_activity_date,
                    has_order, lifetime_value, latest_order_date, latest_contract_end_date,
                    open_opp_stage, open_opp_amount, active_ticket_count, highest_active_severity,
                    lifecycle_stage, assigned_team, priority, routing_reason, rule_version, as_of_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.lead_id,
                        r.full_name,
                        r.email,
                        r.company,
                        r.company_size,
                        r.country,
                        r.source,
                        r.lead_status,
                        r.lead_score,
                        r.activity_count,
                        r.last_activity_date.isoformat() if r.last_activity_date else None,
                        int(r.has_order),
                        r.lifetime_value,
                        r.latest_order_date.isoformat() if r.latest_order_date else None,
                        r.latest_contract_end_date.isoformat() if r.latest_contract_end_date else None,
                        r.open_opp_stage,
                        r.open_opp_amount,
                        r.active_ticket_count,
                        r.highest_active_severity,
                        r.lifecycle_stage,
                        r.assigned_team,
                        r.priority,
                        r.routing_reason,
                        r.rule_version,
                        r.as_of_date.isoformat(),
                    )
                    for r in routed
                ],
            )

            # Daily snapshot upsert (preserves history across dates, idempotent per snapshot_date)
            conn.executemany(
                """
                INSERT OR REPLACE INTO lead_lifecycle_snapshots (
                    snapshot_date, lead_id, lifecycle_stage, assigned_team,
                    priority, lead_score, rule_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.as_of_date.isoformat(),
                        r.lead_id,
                        r.lifecycle_stage,
                        r.assigned_team,
                        r.priority,
                        r.lead_score,
                        r.rule_version,
                    )
                    for r in routed
                ],
            )

            conn.executemany(
                """
                INSERT OR REPLACE INTO quarantine_records (
                    source_table, record_id, lead_id, reason, raw_payload, as_of_date
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        q.source_table,
                        q.record_id,
                        q.lead_id,
                        q.reason,
                        q.raw_payload,
                        cfg.as_of_date.isoformat(),
                    )
                    for q in dataset.rejects
                ],
            )

            clean_counts = {
                "leads": len(dataset.leads),
                "activities": len(dataset.activities),
                "opportunities": len(dataset.opportunities),
                "orders": len(dataset.orders),
                "tickets": len(dataset.tickets),
            }
            conn.execute(
                """
                INSERT OR REPLACE INTO etl_run_log (
                    as_of_date, run_timestamp_utc, rule_version,
                    raw_counts_json, clean_counts_json, quarantined_count
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    cfg.as_of_date.isoformat(),
                    datetime.now(timezone.utc).isoformat(),
                    cfg.rule_version,
                    json.dumps(raw_counts),
                    json.dumps(clean_counts),
                    len(dataset.rejects),
                ),
            )
    finally:
        conn.close()
    logger.info("Loaded SQLite warehouse at %s", db_path)


def write_rejects_csv(path: Path, rejects: List[RejectRecord]) -> None:
    """Write every quarantined or merged-duplicate record with reason to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["source_table", "record_id", "lead_id", "reason", "raw_payload"])
        for rec in rejects:
            writer.writerow(
                [rec.source_table, rec.record_id, rec.lead_id, rec.reason, rec.raw_payload]
            )
    logger.info("Wrote %d reject records to %s", len(rejects), path)


def write_team_queues(queues_dir: Path, routed: List[RoutedLead]) -> Dict[str, int]:
    """Write one sorted CSV work-queue file per assigned team."""
    queues_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale queue CSVs before writing fresh ones for idempotency
    for existing in queues_dir.glob("*.csv"):
        existing.unlink()

    by_team: Dict[str, List[RoutedLead]] = defaultdict(list)
    for row in routed:
        by_team[row.assigned_team].append(row)

    counts: Dict[str, int] = {}
    header = [
        "lead_id",
        "full_name",
        "email",
        "company",
        "company_size",
        "country",
        "source",
        "lead_status",
        "lifecycle_stage",
        "assigned_team",
        "priority",
        "lead_score",
        "lifetime_value",
        "latest_contract_end_date",
        "active_ticket_count",
        "highest_active_severity",
        "routing_reason",
        "rule_version",
        "as_of_date",
    ]

    for team, members in sorted(by_team.items()):
        members_sorted = sorted(
            members,
            key=lambda r: (
                PRIORITY_RANK.get(r.priority, 99),
                -r.lifetime_value,
                -r.lead_score,
                r.lead_id,
            ),
        )
        out_path = queues_dir / f"{_slugify_team(team)}.csv"
        with open(out_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            for r in members_sorted:
                writer.writerow(
                    [
                        r.lead_id,
                        r.full_name,
                        r.email,
                        r.company,
                        r.company_size if r.company_size is not None else "",
                        r.country,
                        r.source,
                        r.lead_status,
                        r.lifecycle_stage,
                        r.assigned_team,
                        r.priority,
                        r.lead_score,
                        f"{r.lifetime_value:.2f}",
                        r.latest_contract_end_date.isoformat() if r.latest_contract_end_date else "",
                        r.active_ticket_count,
                        r.highest_active_severity or "",
                        r.routing_reason,
                        r.rule_version,
                        r.as_of_date.isoformat(),
                    ]
                )
        counts[team] = len(members_sorted)
    logger.info("Wrote team queues to %s: %s", queues_dir, counts)
    return counts

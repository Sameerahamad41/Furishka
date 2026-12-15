"""End-to-end and idempotency tests for the CRM Lifecycle ETL pipeline."""
from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.config import DEFAULT_CONFIG_PATH, PROJECT_ROOT
from src.pipeline import run_pipeline


class TestPipelineEndToEnd(unittest.TestCase):
    def test_end_to_end_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "output"
            summary1 = run_pipeline(
                raw_dir=PROJECT_ROOT / "data" / "raw",
                output_dir=out_dir,
                config_path=DEFAULT_CONFIG_PATH,
                as_of_date="2026-11-16",
            )
            # Re-run with same as_of_date to verify idempotency
            summary2 = run_pipeline(
                raw_dir=PROJECT_ROOT / "data" / "raw",
                output_dir=out_dir,
                config_path=DEFAULT_CONFIG_PATH,
                as_of_date="2026-11-16",
            )

            self.assertEqual(summary1.clean_counts["leads"], 240)
            self.assertEqual(summary1, summary2)
            self.assertEqual(sum(summary2.team_counts.values()), 240)
            self.assertEqual(summary2.quarantined_count, 43)

            # Verify SQLite table counts did not double on second run
            conn = sqlite3.connect(out_dir / "warehouse.db")
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM dim_leads").fetchone()[0], 240)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM lead_lifecycle_routing").fetchone()[0], 240)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_activities").fetchone()[0], 942)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_orders").fetchone()[0], 66)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM fact_tickets").fetchone()[0], 81)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM quarantine_records").fetchone()[0], 43)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM lead_lifecycle_snapshots").fetchone()[0], 240)
            finally:
                conn.close()

            # Verify rejects.csv matches quarantined_count
            with open(out_dir / "rejects.csv", encoding="utf-8", newline="") as fh:
                reject_rows = list(csv.DictReader(fh))
            self.assertEqual(len(reject_rows), 43)

            # Verify rule change on a new snapshot date preserves history
            cfg_v2 = Path(tmp) / "rules_v2.json"
            with open(DEFAULT_CONFIG_PATH, encoding="utf-8") as fh:
                raw_cfg = json.load(fh)
            raw_cfg["rule_version"] = "1.1.0"
            raw_cfg["thresholds"]["sql_score"] = 70
            cfg_v2.write_text(json.dumps(raw_cfg), encoding="utf-8")

            run_pipeline(
                raw_dir=PROJECT_ROOT / "data" / "raw",
                output_dir=out_dir,
                config_path=cfg_v2,
                as_of_date="2026-11-17",
            )
            conn = sqlite3.connect(out_dir / "warehouse.db")
            try:
                versions = conn.execute(
                    "SELECT snapshot_date, rule_version, COUNT(*) "
                    "FROM lead_lifecycle_snapshots GROUP BY snapshot_date, rule_version ORDER BY snapshot_date"
                ).fetchall()
                self.assertEqual(versions, [("2026-11-16", "1.0.0", 240), ("2026-11-17", "1.1.0", 240)])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

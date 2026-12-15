"""Main CLI entry point for the CRM Lifecycle ETL pipeline."""
from __future__ import annotations

import argparse
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict

from src.clean import clean_dataset
from src.config import DEFAULT_CONFIG_PATH, PROJECT_ROOT, load_config
from src.extract import extract_raw_data
from src.lifecycle import route_all_leads
from src.load import load_warehouse, write_rejects_csv, write_team_queues
from src.scoring import score_leads

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineSummary:
    """Structured summary of row counts across every ETL phase."""

    raw_counts: Dict[str, int]
    clean_counts: Dict[str, int]
    quarantined_count: int
    stage_counts: Dict[str, int]
    team_counts: Dict[str, int]


def run_pipeline(
    raw_dir: Path = PROJECT_ROOT / "data" / "raw",
    output_dir: Path = PROJECT_ROOT / "output",
    config_path: Path = DEFAULT_CONFIG_PATH,
    as_of_date: str | None = None,
) -> PipelineSummary:
    """Execute Extract -> Clean -> Score -> Route -> Load end-to-end."""
    cfg = load_config(config_path=config_path, as_of_date_override=as_of_date)
    logger.info(
        "Starting CRM Lifecycle ETL (as_of_date=%s, rule_version=%s)",
        cfg.as_of_date.isoformat(),
        cfg.rule_version,
    )

    raw = extract_raw_data(raw_dir)
    raw_counts = raw.row_counts()

    cleaned = clean_dataset(raw, as_of_date=cfg.as_of_date)
    clean_counts = {
        "leads": len(cleaned.leads),
        "activities": len(cleaned.activities),
        "opportunities": len(cleaned.opportunities),
        "orders": len(cleaned.orders),
        "tickets": len(cleaned.tickets),
    }

    scores = score_leads(cleaned.leads, cleaned.activities, cfg.activity_weights)
    routed = route_all_leads(cleaned, scores, cfg)

    stage_counts = dict(Counter(r.lifecycle_stage for r in routed))
    team_counts = write_team_queues(output_dir / "queues", routed)
    write_rejects_csv(output_dir / "rejects.csv", cleaned.rejects)
    load_warehouse(
        db_path=output_dir / "warehouse.db",
        dataset=cleaned,
        routed=routed,
        raw_counts=raw_counts,
        cfg=cfg,
    )

    logger.info("Lifecycle stage counts: %s", stage_counts)
    logger.info("Assigned team counts: %s", team_counts)
    logger.info("ETL run completed successfully.")

    return PipelineSummary(
        raw_counts=raw_counts,
        clean_counts=clean_counts,
        quarantined_count=len(cleaned.rejects),
        stage_counts=stage_counts,
        team_counts=team_counts,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    parser = argparse.ArgumentParser(description="Run the CRM Lifecycle ETL pipeline.")
    parser.add_argument(
        "--as-of",
        dest="as_of_date",
        default=None,
        help="Reproducible reference date (YYYY-MM-DD). Defaults to config value (2026-11-16).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "raw",
        help="Directory containing raw CRM CSV extracts.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "output",
        help="Directory for SQLite warehouse, rejects.csv, and team queues.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to routing_rules.json configuration.",
    )
    args = parser.parse_args()
    run_pipeline(
        raw_dir=args.raw_dir,
        output_dir=args.output_dir,
        config_path=args.config,
        as_of_date=args.as_of_date,
    )


if __name__ == "__main__":
    main()

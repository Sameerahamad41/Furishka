"""Configuration loading for the CRM Lifecycle ETL pipeline."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "routing_rules.json"


@dataclass(frozen=True)
class Thresholds:
    """Numeric thresholds controlling lifecycle classification and routing."""

    mql_score: int
    sql_score: int
    enterprise_company_size: int
    enterprise_opp_amount: float
    onboarding_days: int
    renewal_window_days: int
    dormant_idle_days: int


@dataclass(frozen=True)
class PipelineConfig:
    """Immutable configuration bundle for a single ETL run."""

    rule_version: str
    as_of_date: date
    activity_weights: Dict[str, int]
    thresholds: Thresholds


def load_config(
    config_path: Path = DEFAULT_CONFIG_PATH,
    as_of_date_override: str | None = None,
) -> PipelineConfig:
    """Load routing rules JSON and resolve the effective as-of date."""
    with open(config_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    as_of_str = as_of_date_override or raw["as_of_date_default"]
    as_of = date.fromisoformat(as_of_str)
    t = raw["thresholds"]

    return PipelineConfig(
        rule_version=str(raw["rule_version"]),
        as_of_date=as_of,
        activity_weights={k: int(v) for k, v in raw["activity_weights"].items()},
        thresholds=Thresholds(
            mql_score=int(t["mql_score"]),
            sql_score=int(t["sql_score"]),
            enterprise_company_size=int(t["enterprise_company_size"]),
            enterprise_opp_amount=float(t["enterprise_opp_amount"]),
            onboarding_days=int(t["onboarding_days"]),
            renewal_window_days=int(t["renewal_window_days"]),
            dormant_idle_days=int(t["dormant_idle_days"]),
        ),
    )

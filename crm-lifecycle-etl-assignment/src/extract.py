"""Extract raw CRM CSV files and record raw row counts."""
from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List


logger = logging.getLogger(__name__)

RAW_FILES = {
    "leads": "leads.csv",
    "activities": "activities.csv",
    "opportunities": "opportunities.csv",
    "orders": "orders.csv",
    "tickets": "tickets.csv",
}


@dataclass
class RawDataset:
    """Container holding raw string dictionaries for each CRM source file."""

    leads: List[Dict[str, str]]
    activities: List[Dict[str, str]]
    opportunities: List[Dict[str, str]]
    orders: List[Dict[str, str]]
    tickets: List[Dict[str, str]]

    def row_counts(self) -> Dict[str, int]:
        """Return raw row counts keyed by source name."""
        return {
            "leads": len(self.leads),
            "activities": len(self.activities),
            "opportunities": len(self.opportunities),
            "orders": len(self.orders),
            "tickets": len(self.tickets),
        }


def _read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Required raw CSV file not found: {path}")
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def extract_raw_data(raw_dir: Path) -> RawDataset:
    """Load all five CRM CSV extracts from ``raw_dir``."""
    data = {key: _read_csv(raw_dir / filename) for key, filename in RAW_FILES.items()}
    dataset = RawDataset(**data)
    logger.info("Extracted raw row counts: %s", dataset.row_counts())
    return dataset

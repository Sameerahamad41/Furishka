"""Lead engagement scoring derived from cleaned CRM activities."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

from src.clean import CleanActivity, CleanLead


@dataclass(frozen=True)
class LeadScoreSummary:
    """Aggregated engagement metrics and score for one canonical lead."""

    lead_id: str
    lead_score: int
    activity_count: int
    last_activity_date: Optional[date]


def score_leads(
    leads: List[CleanLead],
    activities: List[CleanActivity],
    weights: Dict[str, int],
) -> Dict[str, LeadScoreSummary]:
    """Compute weighted activity score and recency metadata per lead."""
    by_lead: Dict[str, List[CleanActivity]] = defaultdict(list)
    for act in activities:
        by_lead[act.lead_id].append(act)

    results: Dict[str, LeadScoreSummary] = {}
    for lead in leads:
        acts = by_lead.get(lead.lead_id, [])
        score = sum(weights.get(a.activity_type, 0) for a in acts)
        last_dt = max((a.activity_date for a in acts), default=None)
        results[lead.lead_id] = LeadScoreSummary(
            lead_id=lead.lead_id,
            lead_score=score,
            activity_count=len(acts),
            last_activity_date=last_dt,
        )
    return results

"""Lifecycle stage classification and team routing rules."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

from src.clean import CleanDataset, CleanLead, CleanOpportunity, CleanOrder, CleanTicket
from src.config import PipelineConfig
from src.scoring import LeadScoreSummary

PRIORITY_RANK = {"Urgent": 1, "High": 2, "Medium": 3, "Low": 4}


@dataclass(frozen=True)
class RoutedLead:
    """Final lifecycle classification and team routing assignment for a clean lead."""

    lead_id: str
    full_name: str
    email: str
    company: str
    company_size: Optional[int]
    country: str
    source: str
    lead_status: str
    lead_score: int
    activity_count: int
    last_activity_date: Optional[date]
    has_order: bool
    lifetime_value: float
    latest_order_date: Optional[date]
    latest_contract_end_date: Optional[date]
    open_opp_stage: Optional[str]
    open_opp_amount: Optional[float]
    active_ticket_count: int
    highest_active_severity: Optional[str]
    lifecycle_stage: str
    assigned_team: str
    priority: str
    routing_reason: str
    rule_version: str
    as_of_date: date


def _sales_team_for_lead(
    lead: CleanLead,
    opp_amount: Optional[float],
    cfg: PipelineConfig,
) -> str:
    size = lead.company_size or 0
    if size >= cfg.thresholds.enterprise_company_size:
        return "Enterprise Sales"
    if opp_amount is not None and opp_amount >= cfg.thresholds.enterprise_opp_amount:
        return "Enterprise Sales"
    return "Inside Sales"


def _highest_severity(tickets: List[CleanTicket]) -> Optional[str]:
    order = {"High": 3, "Medium": 2, "Low": 1}
    if not tickets:
        return None
    return max(tickets, key=lambda t: order[t.severity]).severity


def classify_and_route_lead(
    lead: CleanLead,
    score_info: LeadScoreSummary,
    opps: List[CleanOpportunity],
    orders: List[CleanOrder],
    tickets: List[CleanTicket],
    cfg: PipelineConfig,
) -> RoutedLead:
    """Classify one canonical lead into a single lifecycle stage and team."""
    as_of = cfg.as_of_date
    t = cfg.thresholds

    ltv = round(sum(o.amount for o in orders), 2)
    latest_order_dt = max((o.order_date for o in orders), default=None)
    latest_end_dt = max((o.contract_end_date for o in orders), default=None)

    open_opps = [o for o in opps if o.stage in ("Qualification", "Proposal", "Negotiation")]
    primary_open_opp = max(open_opps, key=lambda o: o.amount, default=None)
    has_closed_lost_opp = any(o.stage == "Closed Lost" for o in opps)

    active_service_tickets = [tk for tk in tickets if tk.status in ("Open", "Escalated")]
    non_closed_tickets = [tk for tk in tickets if tk.status != "Closed"]
    highest_sev = _highest_severity(non_closed_tickets)

    last_touch = score_info.last_activity_date or lead.created_date
    days_idle = (as_of - last_touch).days

    stage: str
    team: str
    priority: str
    reason: str

    if orders:
        days_to_end = (latest_end_dt - as_of).days  # type: ignore[operator]
        days_since_order = (as_of - latest_order_dt).days  # type: ignore[operator]

        # 1. Critical/Open Support always preempts commercial sales/renewal outreach
        if active_service_tickets:
            top_ticket = max(
                active_service_tickets,
                key=lambda tk: (
                    1 if tk.status == "Escalated" else 0,
                    {"High": 3, "Medium": 2, "Low": 1}[tk.severity],
                ),
            )
            stage = "At-Risk Customer"
            team = "Service"
            priority = (
                "Urgent"
                if top_ticket.status == "Escalated" or top_ticket.severity == "High"
                else "High"
            )
            reason = (
                f"Active ticket {top_ticket.ticket_id} ({top_ticket.status}, {top_ticket.severity} severity) "
                f"requires resolution before commercial/renewal outreach (LTV ${ltv:,.0f})."
            )
        # 2. Lapsed contract
        elif days_to_end < 0:
            stage = "Lapsed Customer"
            team = "Win-back"
            priority = "High" if ltv >= t.enterprise_opp_amount else "Medium"
            reason = (
                f"Contract expired on {latest_end_dt.isoformat()} ({abs(days_to_end)} days ago); "  # type: ignore[union-attr]
                f"LTV ${ltv:,.0f} queued for win-back."
            )
        # 3. Renewal window
        elif days_to_end <= t.renewal_window_days:
            stage = "Renewal Due"
            team = "Renewals"
            priority = "Urgent" if days_to_end <= 14 else "High"
            reason = (
                f"Contract ends on {latest_end_dt.isoformat()} (in {days_to_end} days); "  # type: ignore[union-attr]
                f"LTV ${ltv:,.0f} within {t.renewal_window_days}-day renewal window."
            )
        # 4. Onboarding window
        elif days_since_order <= t.onboarding_days:
            stage = "Onboarding"
            team = "Customer Success (Onboarding)"
            priority = "High" if ltv >= t.enterprise_opp_amount else "Medium"
            reason = (
                f"Recent order on {latest_order_dt.isoformat()} ({days_since_order} days ago); "  # type: ignore[union-attr]
                f"within {t.onboarding_days}-day onboarding window (LTV ${ltv:,.0f})."
            )
        # 5. Healthy active customer
        else:
            stage = "Active Customer"
            team = "Account Management"
            priority = "Medium" if ltv >= t.enterprise_opp_amount else "Low"
            reason = (
                f"Active customer in good standing (LTV ${ltv:,.0f}); "
                f"contract ends {latest_end_dt.isoformat()} ({days_to_end} days out)."  # type: ignore[union-attr]
            )
    else:
        # Non-customer funnel
        if lead.lead_status == "Disqualified":
            stage = "Disqualified"
            team = "Archive"
            priority = "Low"
            reason = "Lead status is Disqualified; archived from active outreach."
        elif primary_open_opp is not None:
            stage = "Opportunity"
            team = _sales_team_for_lead(lead, primary_open_opp.amount, cfg)
            priority = "Urgent" if primary_open_opp.stage == "Negotiation" else "High"
            reason = (
                f"Open opportunity {primary_open_opp.opp_id} in {primary_open_opp.stage} "
                f"(${primary_open_opp.amount:,.0f}); routed to {team}."
            )
        elif lead.lead_status == "Lost" or has_closed_lost_opp:
            stage = "Lost"
            team = "Reactivation"
            priority = "Low"
            reason = "Previously marked Lost / Closed Lost; queued for long-term reactivation."
        elif lead.lead_status == "Qualified" or score_info.lead_score >= t.sql_score:
            stage = "SQL"
            team = _sales_team_for_lead(lead, None, cfg)
            priority = "High"
            reason = (
                f"Sales qualified (status={lead.lead_status}, score={score_info.lead_score} "
                f">= {t.sql_score}); routed to {team}."
            )
        elif days_idle > t.dormant_idle_days:
            stage = "Dormant"
            team = "Reactivation"
            priority = "Low"
            reason = (
                f"No engagement for {days_idle} days (> {t.dormant_idle_days}-day threshold); "
                f"queued for reactivation."
            )
        elif score_info.lead_score >= t.mql_score or lead.lead_status == "Working":
            stage = "MQL"
            team = _sales_team_for_lead(lead, None, cfg)
            priority = "Medium"
            reason = (
                f"Marketing qualified (score={score_info.lead_score}, status={lead.lead_status}); "
                f"assigned to {team} for qualification."
            )
        else:
            stage = "Subscriber"
            team = "Marketing Nurture"
            priority = "Low"
            reason = (
                f"Early-stage active lead (score={score_info.lead_score} < {t.mql_score}, "
                f"{days_idle} days since last touch); placed in nurture."
            )

    return RoutedLead(
        lead_id=lead.lead_id,
        full_name=f"{lead.first_name} {lead.last_name}".strip(),
        email=lead.email,
        company=lead.company,
        company_size=lead.company_size,
        country=lead.country,
        source=lead.source,
        lead_status=lead.lead_status,
        lead_score=score_info.lead_score,
        activity_count=score_info.activity_count,
        last_activity_date=score_info.last_activity_date,
        has_order=bool(orders),
        lifetime_value=ltv,
        latest_order_date=latest_order_dt,
        latest_contract_end_date=latest_end_dt,
        open_opp_stage=primary_open_opp.stage if primary_open_opp else None,
        open_opp_amount=primary_open_opp.amount if primary_open_opp else None,
        active_ticket_count=len(non_closed_tickets),
        highest_active_severity=highest_sev,
        lifecycle_stage=stage,
        assigned_team=team,
        priority=priority,
        routing_reason=reason,
        rule_version=cfg.rule_version,
        as_of_date=as_of,
    )


def route_all_leads(
    dataset: CleanDataset,
    scores: Dict[str, LeadScoreSummary],
    cfg: PipelineConfig,
) -> List[RoutedLead]:
    """Classify and route every canonical lead in ``dataset``."""
    opps_by_lead: Dict[str, List[CleanOpportunity]] = defaultdict(list)
    for opp in dataset.opportunities:
        opps_by_lead[opp.lead_id].append(opp)

    orders_by_lead: Dict[str, List[CleanOrder]] = defaultdict(list)
    for ord_ in dataset.orders:
        orders_by_lead[ord_.lead_id].append(ord_)

    tickets_by_lead: Dict[str, List[CleanTicket]] = defaultdict(list)
    for tk in dataset.tickets:
        tickets_by_lead[tk.lead_id].append(tk)

    routed = [
        classify_and_route_lead(
            lead=lead,
            score_info=scores[lead.lead_id],
            opps=opps_by_lead[lead.lead_id],
            orders=orders_by_lead[lead.lead_id],
            tickets=tickets_by_lead[lead.lead_id],
            cfg=cfg,
        )
        for lead in dataset.leads
    ]
    return routed

"""Unit tests for lifecycle stage classification, precedence, and team routing."""
from __future__ import annotations

import unittest
from datetime import date

from src.clean import CleanLead, CleanOpportunity, CleanOrder, CleanTicket
from src.config import PipelineConfig, Thresholds
from src.lifecycle import classify_and_route_lead
from src.scoring import LeadScoreSummary


def _cfg() -> PipelineConfig:
    return PipelineConfig(
        rule_version="1.0.0",
        as_of_date=date(2026, 11, 16),
        activity_weights={
            "demo_request": 30,
            "meeting": 25,
            "call": 15,
            "form_submit": 10,
            "web_visit": 3,
            "email_open": 2,
        },
        thresholds=Thresholds(
            mql_score=25,
            sql_score=60,
            enterprise_company_size=500,
            enterprise_opp_amount=50000.0,
            onboarding_days=30,
            renewal_window_days=60,
            dormant_idle_days=90,
        ),
    )


def _lead(
    lead_id: str = "L0001",
    lead_status: str = "New",
    company_size: int | None = 100,
    created_date: date = date(2026, 10, 1),
) -> CleanLead:
    return CleanLead(
        lead_id=lead_id,
        first_name="Test",
        last_name="User",
        email="test@example.com",
        phone=None,
        phone_valid=False,
        company="Test Co",
        company_size=company_size,
        industry="Software",
        country="US",
        source="Website",
        lead_status=lead_status,
        created_date=created_date,
        owner=None,
        merged_lead_ids=(),
    )


def _score(score: int = 0, last_dt: date | None = date(2026, 11, 10)) -> LeadScoreSummary:
    return LeadScoreSummary(
        lead_id="L0001",
        lead_score=score,
        activity_count=1 if last_dt else 0,
        last_activity_date=last_dt,
    )


class TestLifecycleRouting(unittest.TestCase):
    def test_service_preempts_renewal_and_lapsed(self) -> None:
        cfg = _cfg()
        order = CleanOrder("O1", "L0001", date(2025, 11, 25), 60000.0, date(2026, 11, 25))
        ticket = CleanTicket("T1", "L0001", date(2026, 11, 11), "Escalated", "High")
        routed = classify_and_route_lead(_lead(lead_status="Converted"), _score(), [], [order], [ticket], cfg)
        self.assertEqual(routed.lifecycle_stage, "At-Risk Customer")
        self.assertEqual(routed.assigned_team, "Service")
        self.assertEqual(routed.priority, "Urgent")

    def test_lapsed_customer_routes_to_winback(self) -> None:
        cfg = _cfg()
        order = CleanOrder("O1", "L0001", date(2025, 10, 1), 60000.0, date(2026, 10, 1))
        routed = classify_and_route_lead(_lead(lead_status="Converted"), _score(), [], [order], [], cfg)
        self.assertEqual(routed.lifecycle_stage, "Lapsed Customer")
        self.assertEqual(routed.assigned_team, "Win-back")
        self.assertEqual(routed.priority, "High")

    def test_renewal_window_routes_to_renewals(self) -> None:
        cfg = _cfg()
        order = CleanOrder("O1", "L0001", date(2025, 11, 25), 24000.0, date(2026, 11, 25))
        routed = classify_and_route_lead(_lead(lead_status="Converted"), _score(), [], [order], [], cfg)
        self.assertEqual(routed.lifecycle_stage, "Renewal Due")
        self.assertEqual(routed.assigned_team, "Renewals")
        self.assertEqual(routed.priority, "Urgent")

    def test_onboarding_and_active_customer(self) -> None:
        cfg = _cfg()
        recent = CleanOrder("O1", "L0001", date(2026, 11, 1), 12000.0, date(2027, 11, 1))
        routed_onb = classify_and_route_lead(_lead(lead_status="Converted"), _score(), [], [recent], [], cfg)
        self.assertEqual(routed_onb.lifecycle_stage, "Onboarding")
        self.assertEqual(routed_onb.assigned_team, "Customer Success (Onboarding)")

        steady = CleanOrder("O2", "L0001", date(2026, 5, 1), 60000.0, date(2027, 5, 1))
        routed_act = classify_and_route_lead(_lead(lead_status="Converted"), _score(), [], [steady], [], cfg)
        self.assertEqual(routed_act.lifecycle_stage, "Active Customer")
        self.assertEqual(routed_act.assigned_team, "Account Management")
        self.assertEqual(routed_act.priority, "Medium")

    def test_enterprise_vs_inside_sales_split(self) -> None:
        cfg = _cfg()
        opp = CleanOpportunity("P1", "L0001", "Negotiation", 65000.0, date(2027, 1, 10))
        ent = classify_and_route_lead(_lead(company_size=120), _score(80), [opp], [], [], cfg)
        self.assertEqual(ent.lifecycle_stage, "Opportunity")
        self.assertEqual(ent.assigned_team, "Enterprise Sales")
        self.assertEqual(ent.priority, "Urgent")

        smb_opp = CleanOpportunity("P2", "L0001", "Proposal", 15000.0, date(2027, 1, 10))
        smb = classify_and_route_lead(_lead(company_size=120), _score(80), [smb_opp], [], [], cfg)
        self.assertEqual(smb.assigned_team, "Inside Sales")
        self.assertEqual(smb.priority, "High")

    def test_sql_mql_dormant_subscriber_and_disqualified(self) -> None:
        cfg = _cfg()
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="New", company_size=650), _score(65), [], [], [], cfg).lifecycle_stage,
            "SQL",
        )
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="New", company_size=650), _score(65), [], [], [], cfg).assigned_team,
            "Enterprise Sales",
        )
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="Working"), _score(30), [], [], [], cfg).lifecycle_stage,
            "MQL",
        )
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="New", created_date=date(2026, 1, 1)), _score(5, date(2026, 2, 1)), [], [], [], cfg).lifecycle_stage,
            "Dormant",
        )
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="New"), _score(10), [], [], [], cfg).assigned_team,
            "Marketing Nurture",
        )
        self.assertEqual(
            classify_and_route_lead(_lead(lead_status="Disqualified"), _score(90), [], [], [], cfg).assigned_team,
            "Archive",
        )


if __name__ == "__main__":
    unittest.main()

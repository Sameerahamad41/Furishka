"""Data validation, standardization, deduplication, and quarantine logic."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from src.extract import RawDataset

logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y")

COUNTRY_MAP = {
    "us": "US",
    "usa": "US",
    "united states": "US",
    "united states of america": "US",
    "uk": "UK",
    "united kingdom": "UK",
    "gb": "UK",
    "in": "IN",
    "india": "IN",
    "de": "DE",
    "germany": "DE",
    "uae": "UAE",
    "united arab emirates": "UAE",
}

VALID_LEAD_STATUSES = {
    "new": "New",
    "working": "Working",
    "qualified": "Qualified",
    "converted": "Converted",
    "lost": "Lost",
    "disqualified": "Disqualified",
}

VALID_OPP_STAGES = {
    "qualification": "Qualification",
    "proposal": "Proposal",
    "negotiation": "Negotiation",
    "closed won": "Closed Won",
    "closed lost": "Closed Lost",
}

VALID_ACTIVITY_TYPES = {
    "web_visit",
    "email_open",
    "form_submit",
    "call",
    "meeting",
    "demo_request",
}

VALID_TICKET_STATUSES = {"open": "Open", "pending": "Pending", "escalated": "Escalated", "closed": "Closed"}
VALID_TICKET_SEVERITIES = {"low": "Low", "medium": "Medium", "high": "High"}


@dataclass(frozen=True)
class RejectRecord:
    """Quarantined or deduplicated-out record with explicit reason."""

    source_table: str
    record_id: str
    lead_id: str
    reason: str
    raw_payload: str


@dataclass(frozen=True)
class CleanLead:
    """Cleaned and deduplicated canonical lead record."""

    lead_id: str
    first_name: str
    last_name: str
    email: str
    phone: Optional[str]
    phone_valid: bool
    company: str
    company_size: Optional[int]
    industry: str
    country: str
    source: str
    lead_status: str
    created_date: date
    owner: Optional[str]
    merged_lead_ids: Tuple[str, ...]


@dataclass(frozen=True)
class CleanActivity:
    """Validated and lead-remapped activity event."""

    activity_id: str
    lead_id: str
    activity_type: str
    activity_date: date


@dataclass(frozen=True)
class CleanOpportunity:
    """Validated and lead-remapped sales opportunity."""

    opp_id: str
    lead_id: str
    stage: str
    amount: float
    close_date: date


@dataclass(frozen=True)
class CleanOrder:
    """Validated and lead-remapped customer order."""

    order_id: str
    lead_id: str
    order_date: date
    amount: float
    contract_end_date: date


@dataclass(frozen=True)
class CleanTicket:
    """Validated and lead-remapped support ticket."""

    ticket_id: str
    lead_id: str
    opened_date: date
    status: str
    severity: str


@dataclass
class CleanDataset:
    """Complete output of the cleaning and deduplication phase."""

    leads: List[CleanLead]
    activities: List[CleanActivity]
    opportunities: List[CleanOpportunity]
    orders: List[CleanOrder]
    tickets: List[CleanTicket]
    rejects: List[RejectRecord]
    lead_id_map: Dict[str, str]


def parse_date(value: str) -> Optional[date]:
    """Parse mixed CRM date strings into a ``datetime.date`` or ``None``."""
    text = (value or "").strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(value: str) -> Optional[float]:
    """Parse currency strings like ``"$60,000"`` into a non-negative float."""
    text = (value or "").strip()
    if not text:
        return None
    cleaned = text.replace("$", "").replace(",", "").strip()
    try:
        amount = float(cleaned)
    except ValueError:
        return None
    if amount < 0:
        return None
    return amount


def normalize_email(value: str) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(normalized_email, error_reason)``."""
    text = (value or "").strip().lower()
    if not text:
        return None, "missing_email"
    if not EMAIL_REGEX.match(text):
        return None, "invalid_email"
    return text, None


def normalize_phone(value: str) -> Tuple[Optional[str], bool]:
    """Normalize phone strings and reject obvious placeholders like ``12345``."""
    raw = (value or "").strip()
    if not raw:
        return None, False
    digits = re.sub(r"\D", "", raw)
    # Reject short placeholders (<7 digits) or repeated single digits like 1111111
    if len(digits) < 7 or len(set(digits)) == 1 or digits == "12345":
        return None, False
    formatted = f"+{digits}" if raw.startswith("+") else digits
    return formatted, True


def normalize_country(value: str) -> str:
    """Standardize country spellings/codes to canonical codes."""
    text = (value or "").strip().lower()
    if not text:
        return "Unknown"
    return COUNTRY_MAP.get(text, (value or "").strip())


def normalize_lead_status(value: str) -> Optional[str]:
    """Standardize lead status casing; return ``None`` if unrecognized."""
    text = (value or "").strip().lower()
    return VALID_LEAD_STATUSES.get(text)


def parse_company_size(value: str) -> Optional[int]:
    """Parse positive integer company employee count or return ``None``."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        size = int(float(text))
    except ValueError:
        return None
    return size if size > 0 else None


def _reject(source_table: str, record_id: str, lead_id: str, reason: str, row: Dict[str, Any]) -> RejectRecord:
    return RejectRecord(
        source_table=source_table,
        record_id=record_id,
        lead_id=lead_id,
        reason=reason,
        raw_payload=json.dumps(row, ensure_ascii=False),
    )


def _clean_and_dedup_leads(
    raw_leads: List[Dict[str, str]],
    as_of_date: date,
    rejects: List[RejectRecord],
) -> Tuple[List[CleanLead], Dict[str, str], Set[str]]:
    """Validate leads, quarantine bad rows, and merge duplicates by normalized email."""
    valid_candidates: List[Dict[str, Any]] = []
    quarantined_lead_ids: Set[str] = set()

    for row in raw_leads:
        lead_id = (row.get("lead_id") or "").strip()
        if not lead_id:
            rejects.append(_reject("leads", "", "", "missing_lead_id", row))
            continue

        email, email_err = normalize_email(row.get("email", ""))
        if email_err:
            quarantined_lead_ids.add(lead_id)
            rejects.append(_reject("leads", lead_id, lead_id, email_err, row))
            continue

        created = parse_date(row.get("created_date", ""))
        if created is None:
            quarantined_lead_ids.add(lead_id)
            rejects.append(_reject("leads", lead_id, lead_id, "invalid_created_date", row))
            continue
        if created > as_of_date:
            quarantined_lead_ids.add(lead_id)
            rejects.append(_reject("leads", lead_id, lead_id, "future_created_date", row))
            continue

        status = normalize_lead_status(row.get("lead_status", ""))
        if status is None:
            quarantined_lead_ids.add(lead_id)
            rejects.append(_reject("leads", lead_id, lead_id, "invalid_lead_status", row))
            continue

        phone, phone_valid = normalize_phone(row.get("phone", ""))
        valid_candidates.append(
            {
                "lead_id": lead_id,
                "first_name": (row.get("first_name") or "").strip().title(),
                "last_name": (row.get("last_name") or "").strip().title(),
                "email": email,
                "phone": phone,
                "phone_valid": phone_valid,
                "company": (row.get("company") or "").strip(),
                "company_size": parse_company_size(row.get("company_size", "")),
                "industry": (row.get("industry") or "").strip() or "Unknown",
                "country": normalize_country(row.get("country", "")),
                "source": (row.get("source") or "").strip() or "Unknown",
                "lead_status": status,
                "created_date": created,
                "owner": (row.get("owner") or "").strip() or None,
                "raw": row,
            }
        )

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for cand in valid_candidates:
        grouped.setdefault(cand["email"], []).append(cand)

    clean_leads: List[CleanLead] = []
    lead_id_map: Dict[str, str] = {}

    for email, group in grouped.items():
        # Canonical lead: earliest created_date, tie-break by lowest lead_id
        group_sorted = sorted(group, key=lambda c: (c["created_date"], c["lead_id"]))
        primary = group_sorted[0]
        canonical_id = primary["lead_id"]
        merged_ids: List[str] = []

        phone = primary["phone"]
        phone_valid = primary["phone_valid"]
        company = primary["company"]
        company_size = primary["company_size"]
        industry = primary["industry"]
        country = primary["country"]
        owner = primary["owner"]

        lead_id_map[canonical_id] = canonical_id
        for dup in group_sorted[1:]:
            dup_id = dup["lead_id"]
            lead_id_map[dup_id] = canonical_id
            merged_ids.append(dup_id)
            if not phone and dup["phone"]:
                phone = dup["phone"]
                phone_valid = dup["phone_valid"]
            if not company and dup["company"]:
                company = dup["company"]
            if company_size is None and dup["company_size"] is not None:
                company_size = dup["company_size"]
            if industry == "Unknown" and dup["industry"] != "Unknown":
                industry = dup["industry"]
            if country == "Unknown" and dup["country"] != "Unknown":
                country = dup["country"]
            if owner is None and dup["owner"] is not None:
                owner = dup["owner"]

            rejects.append(
                _reject(
                    "leads",
                    dup_id,
                    dup_id,
                    f"duplicate_email_merged_into:{canonical_id}",
                    dup["raw"],
                )
            )

        clean_leads.append(
            CleanLead(
                lead_id=canonical_id,
                first_name=primary["first_name"],
                last_name=primary["last_name"],
                email=email,
                phone=phone,
                phone_valid=phone_valid,
                company=company,
                company_size=company_size,
                industry=industry,
                country=country,
                source=primary["source"],
                lead_status=primary["lead_status"],
                created_date=primary["created_date"],
                owner=owner,
                merged_lead_ids=tuple(merged_ids),
            )
        )

    clean_leads.sort(key=lambda l: l.lead_id)
    return clean_leads, lead_id_map, quarantined_lead_ids


def _resolve_child_lead(
    raw_lead_id: str,
    lead_id_map: Dict[str, str],
    quarantined_lead_ids: Set[str],
) -> Tuple[Optional[str], Optional[str]]:
    lid = (raw_lead_id or "").strip()
    if lid in lead_id_map:
        return lead_id_map[lid], None
    if lid in quarantined_lead_ids:
        return None, "parent_lead_quarantined"
    return None, "orphan_lead_id"


def clean_dataset(raw: RawDataset, as_of_date: date) -> CleanDataset:
    """Validate, clean, deduplicate, and remap all five CRM tables."""
    rejects: List[RejectRecord] = []

    leads, lead_id_map, quarantined_lead_ids = _clean_and_dedup_leads(
        raw.leads, as_of_date, rejects
    )

    # Activities
    activities: List[CleanActivity] = []
    seen_activity_ids: Set[str] = set()
    for row in raw.activities:
        aid = (row.get("activity_id") or "").strip()
        raw_lid = (row.get("lead_id") or "").strip()
        if not aid:
            rejects.append(_reject("activities", "", raw_lid, "missing_activity_id", row))
            continue
        if aid in seen_activity_ids:
            rejects.append(_reject("activities", aid, raw_lid, "duplicate_activity_id", row))
            continue
        seen_activity_ids.add(aid)

        atype = (row.get("activity_type") or "").strip().lower()
        if atype not in VALID_ACTIVITY_TYPES:
            rejects.append(_reject("activities", aid, raw_lid, "invalid_activity_type", row))
            continue

        adate = parse_date(row.get("activity_date", ""))
        if adate is None:
            rejects.append(_reject("activities", aid, raw_lid, "invalid_activity_date", row))
            continue
        if adate > as_of_date:
            rejects.append(_reject("activities", aid, raw_lid, "future_activity_date", row))
            continue

        canonical_lid, lead_err = _resolve_child_lead(raw_lid, lead_id_map, quarantined_lead_ids)
        if lead_err:
            rejects.append(_reject("activities", aid, raw_lid, lead_err, row))
            continue

        activities.append(
            CleanActivity(
                activity_id=aid,
                lead_id=canonical_lid,  # type: ignore[arg-type]
                activity_type=atype,
                activity_date=adate,
            )
        )

    # Opportunities
    opportunities: List[CleanOpportunity] = []
    seen_opp_ids: Set[str] = set()
    for row in raw.opportunities:
        oid = (row.get("opp_id") or "").strip()
        raw_lid = (row.get("lead_id") or "").strip()
        if not oid:
            rejects.append(_reject("opportunities", "", raw_lid, "missing_opp_id", row))
            continue
        if oid in seen_opp_ids:
            rejects.append(_reject("opportunities", oid, raw_lid, "duplicate_opp_id", row))
            continue
        seen_opp_ids.add(oid)

        stage = VALID_OPP_STAGES.get((row.get("stage") or "").strip().lower())
        if stage is None:
            rejects.append(_reject("opportunities", oid, raw_lid, "invalid_opp_stage", row))
            continue

        amount = parse_amount(row.get("amount", ""))
        if amount is None:
            rejects.append(_reject("opportunities", oid, raw_lid, "invalid_amount", row))
            continue

        close_dt = parse_date(row.get("close_date", ""))
        if close_dt is None:
            rejects.append(_reject("opportunities", oid, raw_lid, "invalid_close_date", row))
            continue
        if stage in ("Closed Won", "Closed Lost") and close_dt > as_of_date:
            rejects.append(_reject("opportunities", oid, raw_lid, "future_closed_opp_date", row))
            continue

        canonical_lid, lead_err = _resolve_child_lead(raw_lid, lead_id_map, quarantined_lead_ids)
        if lead_err:
            rejects.append(_reject("opportunities", oid, raw_lid, lead_err, row))
            continue

        opportunities.append(
            CleanOpportunity(
                opp_id=oid,
                lead_id=canonical_lid,  # type: ignore[arg-type]
                stage=stage,
                amount=amount,
                close_date=close_dt,
            )
        )

    # Orders
    orders: List[CleanOrder] = []
    seen_order_ids: Set[str] = set()
    for row in raw.orders:
        ord_id = (row.get("order_id") or "").strip()
        raw_lid = (row.get("lead_id") or "").strip()
        if not ord_id:
            rejects.append(_reject("orders", "", raw_lid, "missing_order_id", row))
            continue
        if ord_id in seen_order_ids:
            rejects.append(_reject("orders", ord_id, raw_lid, "duplicate_order_id", row))
            continue
        seen_order_ids.add(ord_id)

        order_dt = parse_date(row.get("order_date", ""))
        end_dt = parse_date(row.get("contract_end_date", ""))
        if order_dt is None or end_dt is None:
            rejects.append(_reject("orders", ord_id, raw_lid, "invalid_order_date", row))
            continue
        if order_dt > as_of_date:
            rejects.append(_reject("orders", ord_id, raw_lid, "future_order_date", row))
            continue
        if end_dt < order_dt:
            rejects.append(_reject("orders", ord_id, raw_lid, "contract_end_before_order_date", row))
            continue

        amount = parse_amount(row.get("amount", ""))
        if amount is None:
            rejects.append(_reject("orders", ord_id, raw_lid, "invalid_amount", row))
            continue

        canonical_lid, lead_err = _resolve_child_lead(raw_lid, lead_id_map, quarantined_lead_ids)
        if lead_err:
            rejects.append(_reject("orders", ord_id, raw_lid, lead_err, row))
            continue

        orders.append(
            CleanOrder(
                order_id=ord_id,
                lead_id=canonical_lid,  # type: ignore[arg-type]
                order_date=order_dt,
                amount=amount,
                contract_end_date=end_dt,
            )
        )

    # Tickets
    tickets: List[CleanTicket] = []
    seen_ticket_ids: Set[str] = set()
    for row in raw.tickets:
        tid = (row.get("ticket_id") or "").strip()
        raw_lid = (row.get("lead_id") or "").strip()
        if not tid:
            rejects.append(_reject("tickets", "", raw_lid, "missing_ticket_id", row))
            continue
        if tid in seen_ticket_ids:
            rejects.append(_reject("tickets", tid, raw_lid, "duplicate_ticket_id", row))
            continue
        seen_ticket_ids.add(tid)

        opened_dt = parse_date(row.get("opened_date", ""))
        if opened_dt is None:
            rejects.append(_reject("tickets", tid, raw_lid, "invalid_opened_date", row))
            continue
        if opened_dt > as_of_date:
            rejects.append(_reject("tickets", tid, raw_lid, "future_opened_date", row))
            continue

        status = VALID_TICKET_STATUSES.get((row.get("status") or "").strip().lower())
        severity = VALID_TICKET_SEVERITIES.get((row.get("severity") or "").strip().lower())
        if status is None or severity is None:
            rejects.append(_reject("tickets", tid, raw_lid, "invalid_ticket_status_or_severity", row))
            continue

        canonical_lid, lead_err = _resolve_child_lead(raw_lid, lead_id_map, quarantined_lead_ids)
        if lead_err:
            rejects.append(_reject("tickets", tid, raw_lid, lead_err, row))
            continue

        tickets.append(
            CleanTicket(
                ticket_id=tid,
                lead_id=canonical_lid,  # type: ignore[arg-type]
                opened_date=opened_dt,
                status=status,
                severity=severity,
            )
        )

    logger.info(
        "Cleaned row counts: leads=%d, activities=%d, opportunities=%d, orders=%d, tickets=%d, quarantined=%d",
        len(leads),
        len(activities),
        len(opportunities),
        len(orders),
        len(tickets),
        len(rejects),
    )

    return CleanDataset(
        leads=leads,
        activities=activities,
        opportunities=opportunities,
        orders=orders,
        tickets=tickets,
        rejects=rejects,
        lead_id_map=lead_id_map,
    )

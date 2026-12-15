-- ============================================================================
-- CRM Lifecycle ETL - Part C Analytics Queries (SQLite)
-- Reference date (as_of_date): 2026-11-16
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. How many leads sit in each lifecycle stage?
-- ----------------------------------------------------------------------------
SELECT
    lifecycle_stage,
    COUNT(*) AS lead_count
FROM lead_lifecycle_routing
GROUP BY lifecycle_stage
ORDER BY lead_count DESC, lifecycle_stage;

/*
Observed Results (240 canonical leads):
| lifecycle_stage  | lead_count |
|------------------|------------|
| Subscriber       | 70         |
| MQL              | 31         |
| SQL              | 26         |
| Opportunity      | 23         |
| Onboarding       | 15         |
| Active Customer  | 14         |
| Lapsed Customer  | 14         |
| Disqualified     | 11         |
| At-Risk Customer | 10         |
| Dormant          | 10         |
| Renewal Due      | 9          |
| Lost             | 7          |
*/


-- ----------------------------------------------------------------------------
-- 2. What is the workload (lead count) per team and priority?
-- ----------------------------------------------------------------------------
SELECT
    assigned_team,
    priority,
    COUNT(*) AS lead_count
FROM lead_lifecycle_routing
GROUP BY assigned_team, priority
ORDER BY
    assigned_team,
    CASE priority
        WHEN 'Urgent' THEN 1
        WHEN 'High'   THEN 2
        WHEN 'Medium' THEN 3
        ELSE 4
    END;

/*
Observed Results:
| assigned_team                 | priority | lead_count |
|-------------------------------|----------|------------|
| Account Management            | Medium   | 5          |
| Account Management            | Low      | 9          |
| Archive                       | Low      | 11         |
| Customer Success (Onboarding) | High     | 7          |
| Customer Success (Onboarding) | Medium   | 8          |
| Enterprise Sales              | Urgent   | 4          |
| Enterprise Sales              | High     | 11         |
| Enterprise Sales              | Medium   | 10         |
| Inside Sales                  | Urgent   | 4          |
| Inside Sales                  | High     | 30         |
| Inside Sales                  | Medium   | 21         |
| Marketing Nurture             | Low      | 70         |
| Reactivation                  | Low      | 17         |
| Renewals                      | Urgent   | 5          |
| Renewals                      | High     | 4          |
| Service                       | Urgent   | 7          |
| Service                       | High     | 3          |
| Win-back                      | High     | 4          |
| Win-back                      | Medium   | 10         |
*/


-- ----------------------------------------------------------------------------
-- 3. How much customer lifetime value is in the renewal window?
-- Renewal window defined as contract_end_date within 0..60 days of as_of_date.
-- Shows both total cohort in the renewal window and the subset routed directly
-- to Renewals (excluding 3 accounts preempted by Service escalations).
-- ----------------------------------------------------------------------------
SELECT
    COUNT(*) AS customers_in_renewal_window,
    ROUND(SUM(lifetime_value), 2) AS total_ltv_in_renewal_window,
    SUM(CASE WHEN lifecycle_stage = 'Renewal Due' THEN 1 ELSE 0 END) AS routed_to_renewals_count,
    ROUND(SUM(CASE WHEN lifecycle_stage = 'Renewal Due' THEN lifetime_value ELSE 0 END), 2) AS routed_to_renewals_ltv
FROM lead_lifecycle_routing
WHERE has_order = 1
  AND julianday(latest_contract_end_date) - julianday(as_of_date) BETWEEN 0 AND 60;

/*
Observed Results:
- customers_in_renewal_window : 12
- total_ltv_in_renewal_window : $423,000.00
- routed_to_renewals_count    : 9
- routed_to_renewals_ltv      : $298,000.00
  (The remaining 3 accounts -- $125,000 LTV -- have High-severity Open/Escalated
   tickets and are temporarily held in Service before renewal outreach.)
*/


-- ----------------------------------------------------------------------------
-- 4. Which lead source produces the best share of SQL-or-better leads?
-- "SQL-or-better" = SQL, Opportunity, or any Customer stage (Onboarding,
-- Active Customer, Renewal Due, At-Risk Customer, Lapsed Customer).
-- ----------------------------------------------------------------------------
SELECT
    source,
    COUNT(*) AS total_leads,
    SUM(
        CASE
            WHEN lifecycle_stage IN (
                'SQL', 'Opportunity', 'Onboarding', 'Active Customer',
                'Renewal Due', 'At-Risk Customer', 'Lapsed Customer'
            ) THEN 1
            ELSE 0
        END
    ) AS sql_or_better_count,
    ROUND(
        100.0 * SUM(
            CASE
                WHEN lifecycle_stage IN (
                    'SQL', 'Opportunity', 'Onboarding', 'Active Customer',
                    'Renewal Due', 'At-Risk Customer', 'Lapsed Customer'
                ) THEN 1
                ELSE 0
            END
        ) / COUNT(*),
        2
    ) AS sql_or_better_pct
FROM lead_lifecycle_routing
GROUP BY source
ORDER BY sql_or_better_pct DESC, sql_or_better_count DESC;

/*
Observed Results (Best source: Paid Search at 55.88%):
| source      | total_leads | sql_or_better_count | sql_or_better_pct |
|-------------|-------------|---------------------|-------------------|
| Paid Search | 34          | 19                  | 55.88%            |
| Trade Show  | 30          | 16                  | 53.33%            |
| Referral    | 34          | 17                  | 50.00%            |
| Website     | 40          | 19                  | 47.50%            |
| Webinar     | 34          | 15                  | 44.12%            |
| Outbound    | 32          | 12                  | 37.50%            |
| Partner     | 36          | 13                  | 36.11%            |
*/


-- ----------------------------------------------------------------------------
-- 5. Which customers have a high-severity open ticket, ranked by value?
-- Non-closed tickets ('Open', 'Pending', 'Escalated') with severity = 'High'.
-- ----------------------------------------------------------------------------
SELECT
    r.lead_id,
    r.full_name,
    r.company,
    r.lifetime_value,
    r.lifecycle_stage,
    r.assigned_team,
    t.ticket_id,
    t.status AS ticket_status,
    t.severity,
    t.opened_date
FROM lead_lifecycle_routing r
JOIN fact_tickets t
  ON t.lead_id = r.lead_id
WHERE r.has_order = 1
  AND t.severity = 'High'
  AND t.status != 'Closed'
ORDER BY r.lifetime_value DESC, t.opened_date ASC;

/*
Observed Results (7 customers):
| lead_id | full_name   | company              | lifetime_value | ticket_id | ticket_status | opened_date |
|---------|-------------|----------------------|----------------|-----------|---------------|-------------|
| L0118   | Isha Kapoor | Pioneer Finance 91   | $120,000.00    | T00042    | Open          | 2026-11-11  |
| L0175   | Nina Mehta  | Summit Labs 79       | $60,000.00     | T00065    | Open          | 2026-11-06  |
| L0139   | Emma Singh  | Apex Foods 36        | $60,000.00     | T00053    | Escalated     | 2026-11-11  |
| L0228   | Hana Khan   | Apex Health 48       | $24,000.00     | T00079    | Escalated     | 2026-11-11  |
| L0133   | Rohan Brown | Cedar Studio 72      | $12,000.00     | T00049    | Escalated     | 2026-11-09  |
| L0037   | Kabir Roy   | Pioneer Logistics 58 | $5,000.00      | T00017    | Open          | 2026-11-09  |
| L0123   | Dev Patel   | North Finance 65     | $5,000.00      | T00044    | Open          | 2026-11-14  |
*/

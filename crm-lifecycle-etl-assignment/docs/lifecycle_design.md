# Customer Lifecycle Design & Operations (Parts A & D)

Reference date (`as_of_date`): `2026-11-16`

## 1. Lifecycle Stages & Entry Conditions (Part A.1)

Every clean, deduplicated lead belongs to **exactly one** lifecycle stage determined strictly from the five CRM extracts.

### Customer Track (`COUNT(orders) >= 1`)
| Precedence | Stage | Entry Condition | Owning Team |
|---|---|---|---|
| 1 | **At-Risk Customer** | Customer has >= 1 ticket with `status IN ('Open', 'Escalated')` | **Service** |
| 2 | **Lapsed Customer** | Latest `contract_end_date < as_of_date` | **Win-back** |
| 3 | **Renewal Due** | `0 <= (latest_contract_end_date - as_of_date) <= 60` days | **Renewals** |
| 4 | **Onboarding** | `0 <= (as_of_date - latest_order_date) <= 30` days | **Customer Success (Onboarding)** |
| 5 | **Active Customer** | Active contract > 60 days out and > 30 days since last order | **Account Management** |

### Prospect / Funnel Track (`COUNT(orders) == 0`)
| Precedence | Stage | Entry Condition | Owning Team |
|---|---|---|---|
| 6 | **Disqualified** | `lead_status == 'Disqualified'` | **Archive** (Do Not Contact) |
| 7 | **Opportunity** | Has an open opportunity (`stage IN ('Qualification', 'Proposal', 'Negotiation')`) | **Enterprise Sales** (`company_size >= 500` or `opp_amount >= $50,000`) / **Inside Sales** |
| 8 | **Lost** | `lead_status == 'Lost'` or latest opportunity `stage == 'Closed Lost'` | **Reactivation** |
| 9 | **SQL** | `lead_status == 'Qualified'` OR `lead_score >= 60` | **Enterprise Sales** (`company_size >= 500`) / **Inside Sales** |
| 10 | **Dormant** | Last touch (`MAX(activity_date)` or `created_date`) > 90 days ago | **Reactivation** |
| 11 | **MQL** | `lead_score >= 25` OR `lead_status == 'Working'` (within 90 days) | **Enterprise Sales** (`company_size >= 500`) / **Inside Sales** |
| 12 | **Subscriber** | Remaining active leads (`lead_score < 25`, touched within 90 days) | **Marketing Nurture** |

---

## 2. Team Ownership & Precedence Rules (Part A.2)

- **Why Service preempts Renewals, Win-back, Onboarding, and Sales:** Sending a renewal invoice or upsell email while a customer has an unresolved `Open` or `Escalated` ticket destroys trust. Resolving the support issue first protects retention.
- **Why Lapsed precedes Renewal Due / Onboarding:** Once `contract_end_date` has passed, the account is no longer an upcoming renewal—it requires a Win-back offer and churn investigation.
- **Why Renewal Due precedes Onboarding:** If a customer has a short-term contract or multi-order history where the latest end date is within 60 days, renewal readiness takes priority over routine onboarding.
- **Why Disqualified precedes Score/Activity:** Explicitly disqualified contacts must not re-enter sales queues even if residual web visits or email opens occur.
- **Why Open Opportunity precedes Score:** An active deal in Qualification/Proposal/Negotiation already sits with an Account Executive (`Enterprise Sales` or `Inside Sales`), regardless of raw activity score.
- **Why Enterprise vs. Inside Sales splits at `company_size >= 500` (or `opp_amount >= $50,000`):** Mid-market/SMB velocity deals require rapid Inside Sales outreach; 500+ employee accounts or $50k+ deals require multi-stakeholder Enterprise AEs.

---

## 3. Lead Scoring Model (Part B.2)

Activity weights stored in `config/routing_rules.json`:
- `demo_request`: **30** (highest explicit buying intent)
- `meeting`: **25** (two-way discovery/evaluation)
- `call`: **15** (live SDR/AE engagement)
- `form_submit`: **10** (content/pricing conversion)
- `web_visit`: **3** (passive interest)
- `email_open`: **2** (lowest-intent signal)

Future-dated activities (`activity_date > as_of_date`) and duplicate `activity_id` rows are quarantined before scoring so bogus or repeated events cannot artificially inflate scores.

---

## 4. Assumed Business Rules & Confirmation Questions (Part A.3)

1. **Ticket blocking scope:** Assumed `Open` and `Escalated` tickets block commercial outreach (`Service` priority), while `Pending` (waiting on customer) Low/Medium tickets allow Renewal/Onboarding to proceed.
   - *Question for the business:* Should `Pending` High-severity tickets also pause Renewal outreach, or only `Open`/`Escalated`?
2. **Renewal window length:** Assumed a **60-day** renewal window (`0..60` days before `contract_end_date`) and **14-day** `Urgent` escalation threshold.
   - *Question for the business:* Does our SaaS renewal playbook start at 60 days or 90 days before contract end, and do multi-year Enterprise contracts need an earlier 90-day trigger?
3. **Enterprise segmentation threshold:** Assumed `company_size >= 500` employees or `open_opp_amount >= $50,000` defines Enterprise Sales.
   - *Question for the business:* Is Enterprise defined strictly by headcount (`>= 500`), annual contract value (`>= $50k`), or named target accounts?
4. **Pending vs. Multi-order LTV:** Assumed customer LTV equals the sum of all valid `orders.amount` for the deduplicated lead, and renewal timing uses `MAX(contract_end_date)`.
   - *Question for the business:* Can a single customer hold two concurrent non-overlapping subscriptions (e.g., two departments), or does a newer order always supersede the earlier contract?

---

## 5. Production Operations, Monitoring & Rule Changes (Part D.2)

### Nightly Scheduling
- Run via orchestrator (Airflow / Dagster / Prefect / GitHub Actions cron) at `02:00 UTC` passing `--as-of {{ ds }}` explicitly for deterministic backfills.
- Store raw extracts in immutable dated landing zones (`raw/YYYY-MM-DD/`) before running the pipeline.

### Detecting a Bad Run
1. **Volume & Reject-Rate Circuit Breakers:** Fail/alert if `leads` row count drops > 20% day-over-day or quarantine rate exceeds e.g. 15% of raw rows.
2. **Schema & Referential Checks:** Validate required CSV headers before loading; `PRAGMA foreign_keys = ON` guarantees no orphan child rows enter warehouse tables.
3. **Stage Distribution Drift:** Compare `lead_lifecycle_snapshots` day-over-day; alert if any team queue suddenly swings > 25% without a rule version bump.
4. **Freshness SLA:** Check `etl_run_log` for today's `as_of_date`; page on-call if missing by `03:00 UTC`.

### Handling a Rule Change Without Rewriting History
- **Externalized Config + Semantic Versioning:** Thresholds live in `config/routing_rules.json` with `rule_version` (e.g., bumping `1.0.0` -> `1.1.0` when `sql_score` moves from `60` to `70`).
- **Append-Only Daily Snapshots:** `lead_lifecycle_snapshots` is keyed by `(snapshot_date, lead_id)` and stores `rule_version` alongside `lifecycle_stage` and `assigned_team`.
- Changing `sql_score` to `70` on `2026-11-17` only affects snapshots from `2026-11-17` onward. Past snapshots (`2026-11-16` under `rule_version = 1.0.0`) remain intact, enabling clean A/B or pre/post-change funnel reporting.

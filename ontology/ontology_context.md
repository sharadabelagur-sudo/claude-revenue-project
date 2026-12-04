# Knowledge Graph Ontology — LLM Context

Neo4j schema for the **IT Services & Consulting Revenue Intelligence** graph, built from CRM, proposal, HR and financial documents. Use it to write Cypher and answer business questions. Source of truth: `ontology/seed/ontology_seed.py`.

## Conventions

- Every node has a unique string key `<name>_id` (e.g. `deal_id`).
- Dates are ISO strings `'YYYY-MM-DD'`, so compare them as strings. Quarters are nodes keyed like `'FY2026-Q3'`.
- `*_pct` values are 0–100; probabilities and confidence are 0–1.
- Enum values are case-sensitive: `Deal.status` is `'Open'` / `'Won'` / `'Lost'`.
- Optional properties may be null, so use `coalesce()`.
- Ignore the schema-description labels `NodeClass`, `PropertyDef` and `RelationshipType`.
- System properties added by the ingestion pipeline are not business data: `source_document_ids`, `source_user_ids`, `kg_created_at`, `kg_updated_at`. Never extract or set them.

## Nodes (key: main properties)

- **Quarter** (`quarter_id`): fiscal_year, quarter_number, start_date, end_date
- **Industry** (`industry_id`): name, sector
- **Region** (`region_id`): name, annual_revenue_target
- **Account** (`account_id`): name, tier, is_active
- **ServiceOffering** (`offering_id`): name, category, delivery_model
- **Technology** (`technology_id`): name, category, vendor
- **SalesRep** (`rep_id`): name, annual_quota, is_active
- **PipelineStage** (`stage_id`): name, stage_order, default_probability
- **Deal** (`deal_id`): name, status, deal_value, created_date, close_date, expected_close_date, win_probability, discount_pct, sales_cycle_days, deal_type, is_competitive
- **LossReason** (`reason_id`): name, category (`'Price'`, `'Delivery'`, `'Skills'`, …)
- **Competitor** (`competitor_id`): name
- **Skill** (`skill_id`): name, category
- **Employee** (`employee_id`): employment_status (`'Active'`/`'Bench'`/`'Exited'`), job_title, seniority_level
- **Project** (`project_id`): name, status, budget, actual_cost, planned_end_date, actual_end_date, schedule_variance_days, is_delayed, is_over_budget
- **DeliveryIssue** (`issue_id`): title, issue_type, severity, estimated_revenue_impact
- **RevenueRecord** (`revenue_id`): amount, recognized_date, revenue_type
- **RevenueForecast** (`forecast_id`): forecast_amount, forecast_date, confidence_level

## Relationships

```
(Account)-[:BELONGS_TO_INDUSTRY]->(Industry)
(Account)-[:LOCATED_IN]->(Region)
(SalesRep)-[:COVERS_REGION]->(Region)

(Deal)-[:TARGETS_ACCOUNT]->(Account)
(Deal)-[:OWNED_BY]->(SalesRep)
(Deal)-[:OFFERS_SERVICE]->(ServiceOffering)
(Deal)-[:USES_TECHNOLOGY]->(Technology)
(Deal)-[:IS_AT_STAGE]->(PipelineStage)
(Deal)-[:PASSED_THROUGH {exit_outcome: 'Advanced'|'Lost'|'Stalled', days_in_stage}]->(PipelineStage)
(Deal)-[:CLOSED_IN]->(Quarter)
(Deal)-[:EXPECTED_TO_CLOSE_IN]->(Quarter)
(Deal)-[:LOST_DUE_TO {is_primary}]->(LossReason)
(Deal)-[:COMPETED_AGAINST]->(Competitor)
(Deal)-[:LOST_TO]->(Competitor)
(Deal)-[:REQUIRES_SKILL {required_headcount, available_headcount}]->(Skill)
(Deal)-[:CONVERTED_TO]->(Project)

(Project)-[:DELIVERED_FOR]->(Account)
(Project)-[:DELIVERS_SERVICE]->(ServiceOffering)
(Project)-[:USES_TECHNOLOGY]->(Technology)
(Project)-[:HAS_ISSUE]->(DeliveryIssue)
(DeliveryIssue)-[:OCCURRED_IN]->(Quarter)

(Employee)-[:HAS_SKILL {proficiency}]->(Skill)
(Employee)-[:ASSIGNED_TO {role, allocation_pct}]->(Project)

(RevenueRecord)-[:RECOGNIZED_IN]->(Quarter)
(RevenueRecord)-[:GENERATED_BY]->(Account)
(RevenueRecord)-[:EARNED_FROM]->(Project)
(RevenueRecord)-[:ORIGINATED_FROM]->(Deal)
(RevenueRecord)-[:ATTRIBUTED_TO_SERVICE]->(ServiceOffering)
(RevenueRecord)-[:ATTRIBUTED_TO_TECHNOLOGY {attribution_pct}]->(Technology)

(RevenueForecast)-[:FORECASTS]->(Quarter)
(RevenueForecast)-[:INCLUDES_DEAL {weighted_value}]->(Deal)
(Quarter)-[:FOLLOWS]->(Quarter)        // current -> previous quarter
```

## Key Metrics

- **Revenue by X:** sum `RevenueRecord.amount`, reaching X through `GENERATED_BY` (account, then its industry or region), `ATTRIBUTED_TO_SERVICE` or `ATTRIBUTED_TO_TECHNOLOGY`.
- **Quarter-over-quarter change:** compare the current quarter with the previous one, reached through `FOLLOWS`.
- **Win rate:** Won ÷ (Won + Lost) for deals `CLOSED_IN` a quarter.
- **Pipeline leakage:** for each stage, `PASSED_THROUGH` with `exit_outcome = 'Lost'` ÷ all `PASSED_THROUGH` to that stage.
- **Skill shortage:** `REQUIRES_SKILL.available_headcount < required_headcount`.
- **Delayed / over-budget projects:** `is_delayed` / `is_over_budget`, or `schedule_variance_days > 0` / `actual_cost > budget`.
- **Forecast:** take the latest `RevenueForecast` for the quarter. If there is none, sum `deal_value * win_probability` over open deals `EXPECTED_TO_CLOSE_IN` that quarter.

## Example

```cypher
// Win rate per quarter
MATCH (d:Deal)-[:CLOSED_IN]->(q:Quarter)
WHERE d.status IN ['Won', 'Lost']
WITH q, count(d) AS closed, count(CASE WHEN d.status = 'Won' THEN 1 END) AS won
RETURN q.quarter_id, closed, won, toFloat(won) / closed AS win_rate
ORDER BY q.fiscal_year, q.quarter_number;
```

## Answering Rules

- Use parameters (`$quarter_id`) for user values. Work out "this quarter" or "next quarter" from `Quarter.start_date` and `Quarter.end_date`.
- For "why" questions, give the size of the change first, then the contributing factors ranked by impact, with numbers.
- Show counts next to ratios. Present correlations as associations, not causes.
- If the data needed for an answer is missing, say so instead of guessing.

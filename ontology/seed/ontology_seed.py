"""Seed the Revenue Intelligence Knowledge Graph ontology (schema only, no data records) into Neo4j.

The ontology is stored twice:
  1. As a meta-graph: (:NodeClass)-[:HAS_PROPERTY]->(:PropertyDef) and
     (:RelationshipType)-[:FROM_CLASS|TO_CLASS]->(:NodeClass), with relationship
     properties as (:RelationshipType)-[:HAS_PROPERTY]->(:PropertyDef).
  2. As uniqueness constraints and indexes on the data labels (Deal, Account, ...).

Every node class and relationship type lists the Competency Questions (CQ1-CQ20 in
ontology/ontology-design.md) it exists to answer. A prose summary for LLM prompts
lives in ontology/ontology_context.md — keep it in sync when this file changes.

Run from the project root:
    python -m ontology.seed.ontology_seed
"""

import logging
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv  # noqa: E402
from neo4j import GraphDatabase  # noqa: E402

from src.logging.logger import setup_logging  # noqa: E402

logger = logging.getLogger(__name__)

DATA_TYPES = {"STRING", "INTEGER", "FLOAT", "BOOLEAN", "LIST"}


def prop(name: str, data_type: str, required: bool, description: str,
         enum_values: list[str] | None = None) -> dict:
    """Build one property definition. ``enum_values`` is set only for closed value lists (spec 09 FR-3.2)."""
    return {"name": name, "data_type": data_type, "required": required, "description": description,
            "enum_values": enum_values}


# ---------------------------------------------------------------------------
# Node classes
# ---------------------------------------------------------------------------
# Dates are ISO-8601 STRINGs (YYYY-MM-DD). Money values are FLOATs in the record's currency.

NODE_CLASSES = [
    {
        "name": "Quarter",
        "description": "A fiscal quarter; the time bucket for revenue, deal closure and forecasts.",
        "identifier": "quarter_id",
        "cqs": [1, 6, 8, 11],
        "properties": [
            prop("quarter_id", "STRING", True, "Unique quarter key, e.g. 'FY2026-Q3'."),
            prop("fiscal_year", "INTEGER", True, "Fiscal year the quarter belongs to."),
            prop("quarter_number", "INTEGER", True, "Quarter number within the fiscal year (1-4)."),
            prop("start_date", "STRING", True, "First day of the quarter (ISO-8601)."),
            prop("end_date", "STRING", True, "Last day of the quarter (ISO-8601)."),
        ],
    },
    {
        "name": "Industry",
        "description": "An industry vertical that client accounts operate in.",
        "identifier": "industry_id",
        "cqs": [2, 8],
        "properties": [
            prop("industry_id", "STRING", True, "Unique industry identifier."),
            prop("name", "STRING", True, "Industry name, e.g. 'Banking' or 'Healthcare'."),
            prop("sector", "STRING", False, "Broader sector grouping, e.g. 'Financial Services'."),
        ],
    },
    {
        "name": "Region",
        "description": "A geographic sales/delivery region used for performance comparison.",
        "identifier": "region_id",
        "cqs": [3, 12],
        "properties": [
            prop("region_id", "STRING", True, "Unique region identifier."),
            prop("name", "STRING", True, "Region name, e.g. 'EMEA' or 'North America'."),
            prop("country_codes", "LIST", False, "ISO country codes covered by the region."),
            prop("annual_revenue_target", "FLOAT", False, "Revenue target set for the region per year."),
        ],
    },
    {
        "name": "Account",
        "description": "A client organisation that buys services and generates revenue.",
        "identifier": "account_id",
        "cqs": [2, 3, 7, 13],
        "properties": [
            prop("account_id", "STRING", True, "Unique account identifier (e.g. CRM account id)."),
            prop("name", "STRING", True, "Legal or trading name of the client."),
            prop("tier", "STRING", False, "Account tier, e.g. 'Strategic', 'Key', 'Standard'."),
            prop("onboarding_date", "STRING", False, "Date the client relationship started (ISO-8601)."),
            prop("is_active", "BOOLEAN", False, "Whether the account currently has active business."),
        ],
    },
    {
        "name": "ServiceOffering",
        "description": "A service line the firm sells, e.g. Cloud Migration or Managed Services.",
        "identifier": "offering_id",
        "cqs": [4, 13],
        "properties": [
            prop("offering_id", "STRING", True, "Unique service offering identifier."),
            prop("name", "STRING", True, "Service offering name."),
            prop("category", "STRING", False, "Practice/category the offering belongs to."),
            prop("delivery_model", "STRING", False, "Commercial model, e.g. 'Fixed Fee', 'T&M', 'Managed'."),
        ],
    },
    {
        "name": "Technology",
        "description": "A technology, platform or tool used in deals and delivery projects.",
        "identifier": "technology_id",
        "cqs": [5, 13, 14, 20],
        "properties": [
            prop("technology_id", "STRING", True, "Unique technology identifier."),
            prop("name", "STRING", True, "Technology name, e.g. 'Salesforce', 'AWS', 'SAP S/4HANA'."),
            prop("category", "STRING", False, "Technology category, e.g. 'Cloud', 'ERP', 'Data & AI'."),
            prop("vendor", "STRING", False, "Vendor that owns the technology."),
        ],
    },
    {
        "name": "SalesRep",
        "description": "A salesperson who owns deals and carries a quota.",
        "identifier": "rep_id",
        "cqs": [12],
        "properties": [
            prop("rep_id", "STRING", True, "Unique sales rep identifier."),
            prop("name", "STRING", True, "Sales rep display name."),
            prop("title", "STRING", False, "Job title, e.g. 'Account Executive'."),
            prop("annual_quota", "FLOAT", False, "Annual bookings quota assigned to the rep."),
            prop("hire_date", "STRING", False, "Date the rep joined (ISO-8601)."),
            prop("is_active", "BOOLEAN", False, "Whether the rep is currently employed in sales."),
        ],
    },
    {
        "name": "PipelineStage",
        "description": "A stage of the sales pipeline, used to measure progression and leakage.",
        "identifier": "stage_id",
        "cqs": [10],
        "properties": [
            prop("stage_id", "STRING", True, "Unique pipeline stage identifier."),
            prop("name", "STRING", True, "Stage name, e.g. 'Qualification', 'Proposal', 'Negotiation'."),
            prop("stage_order", "INTEGER", True, "Position of the stage in the pipeline (1 = earliest)."),
            prop("default_probability", "FLOAT", False, "Default win probability (0-1) for deals at this stage."),
        ],
    },
    {
        "name": "Deal",
        "description": "A sales opportunity with a client, from creation through Won/Lost.",
        "identifier": "deal_id",
        "cqs": [1, 6, 7, 9, 10, 11, 12, 13, 14, 15, 19],
        "properties": [
            prop("deal_id", "STRING", True, "Unique deal identifier (e.g. CRM opportunity id)."),
            prop("name", "STRING", True, "Deal/opportunity name."),
            prop("status", "STRING", True, "Deal outcome state: 'Open', 'Won' or 'Lost'.",
                 ["Open", "Won", "Lost"]),
            prop("deal_value", "FLOAT", True, "Total contract value of the deal."),
            prop("currency", "STRING", False, "ISO currency code of deal_value."),
            prop("created_date", "STRING", True, "Date the opportunity was created (ISO-8601)."),
            prop("close_date", "STRING", False, "Actual close date for Won/Lost deals (ISO-8601)."),
            prop("expected_close_date", "STRING", False, "Expected close date for Open deals (ISO-8601)."),
            prop("win_probability", "FLOAT", False, "Current estimated probability of winning (0-1)."),
            prop("discount_pct", "FLOAT", False, "Discount offered as a percentage of list price."),
            prop("sales_cycle_days", "INTEGER", False, "Days from creation to close."),
            prop("deal_type", "STRING", False, "Deal type, e.g. 'New Logo', 'Renewal', 'Upsell'."),
            prop("is_competitive", "BOOLEAN", False, "Whether competitors were involved in the deal."),
        ],
    },
    {
        "name": "LossReason",
        "description": "A categorised reason a deal was lost.",
        "identifier": "reason_id",
        "cqs": [9, 11, 15, 16, 19],
        "properties": [
            prop("reason_id", "STRING", True, "Unique loss reason identifier."),
            prop("name", "STRING", True, "Loss reason, e.g. 'Price too high', 'Lacked skilled staff'."),
            prop("category", "STRING", False, "Reason category, e.g. 'Price', 'Capability', 'Delivery', 'Skills'."),
        ],
    },
    {
        "name": "Competitor",
        "description": "A competing firm encountered in deals.",
        "identifier": "competitor_id",
        "cqs": [9, 13, 15],
        "properties": [
            prop("competitor_id", "STRING", True, "Unique competitor identifier."),
            prop("name", "STRING", True, "Competitor firm name."),
        ],
    },
    {
        "name": "Skill",
        "description": "A capability (technical or domain) needed to win and deliver work.",
        "identifier": "skill_id",
        "cqs": [19],
        "properties": [
            prop("skill_id", "STRING", True, "Unique skill identifier."),
            prop("name", "STRING", True, "Skill name, e.g. 'Kubernetes', 'SAP FICO'."),
            prop("category", "STRING", False, "Skill category, e.g. 'Cloud', 'Data', 'Domain'."),
        ],
    },
    {
        "name": "Employee",
        "description": "A delivery employee whose skills and allocation determine staffing capacity.",
        "identifier": "employee_id",
        "cqs": [17, 19],
        "properties": [
            prop("employee_id", "STRING", True, "Unique employee identifier (e.g. HR system id)."),
            prop("job_title", "STRING", False, "Current job title."),
            prop("seniority_level", "STRING", False, "Seniority band, e.g. 'Junior', 'Senior', 'Principal'."),
            prop("employment_status", "STRING", True, "Employment state: 'Active', 'Bench' or 'Exited'.",
                 ["Active", "Bench", "Exited"]),
            prop("hire_date", "STRING", False, "Date the employee joined (ISO-8601)."),
            prop("exit_date", "STRING", False, "Date the employee left, if exited (ISO-8601)."),
            prop("is_billable", "BOOLEAN", False, "Whether the employee is in a billable delivery role."),
        ],
    },
    {
        "name": "Project",
        "description": "A delivery engagement, typically created from a won deal.",
        "identifier": "project_id",
        "cqs": [16, 17, 18, 20],
        "properties": [
            prop("project_id", "STRING", True, "Unique project identifier."),
            prop("name", "STRING", True, "Project name."),
            prop("status", "STRING", True, "Project state, e.g. 'Planned', 'Active', 'On Hold', 'Completed'."),
            prop("start_date", "STRING", False, "Actual start date (ISO-8601)."),
            prop("planned_end_date", "STRING", False, "Baseline planned end date (ISO-8601)."),
            prop("actual_end_date", "STRING", False, "Actual end date if completed (ISO-8601)."),
            prop("budget", "FLOAT", False, "Approved project budget."),
            prop("actual_cost", "FLOAT", False, "Cost incurred to date."),
            prop("schedule_variance_days", "INTEGER", False, "Days late (+) or early (-) versus plan."),
            prop("is_delayed", "BOOLEAN", False, "Whether the project is behind its planned schedule."),
            prop("is_over_budget", "BOOLEAN", False, "Whether actual_cost exceeds budget."),
            prop("health_status", "STRING", False, "RAG status: 'Green', 'Amber' or 'Red'.",
                 ["Green", "Amber", "Red"]),
        ],
    },
    {
        "name": "DeliveryIssue",
        "description": "A problem raised during project delivery (resourcing, quality, scope, etc.).",
        "identifier": "issue_id",
        "cqs": [16, 17, 18],
        "properties": [
            prop("issue_id", "STRING", True, "Unique delivery issue identifier."),
            prop("title", "STRING", True, "Short summary of the issue."),
            prop("issue_type", "STRING", True, "Type, e.g. 'Scope Creep', 'Resourcing', 'Quality', 'Technical'."),
            prop("severity", "STRING", True, "Severity: 'Low', 'Medium', 'High' or 'Critical'.",
                 ["Low", "Medium", "High", "Critical"]),
            prop("reported_date", "STRING", False, "Date the issue was raised (ISO-8601)."),
            prop("resolved_date", "STRING", False, "Date the issue was resolved (ISO-8601)."),
            prop("is_resolved", "BOOLEAN", False, "Whether the issue has been resolved."),
            prop("estimated_revenue_impact", "FLOAT", False, "Estimated revenue lost or deferred due to the issue."),
        ],
    },
    {
        "name": "RevenueRecord",
        "description": "Recognised revenue for an account in a quarter, from financial statements.",
        "identifier": "revenue_id",
        "cqs": [1, 2, 3, 4, 5, 7, 8, 16],
        "properties": [
            prop("revenue_id", "STRING", True, "Unique revenue record identifier."),
            prop("amount", "FLOAT", True, "Revenue amount recognised."),
            prop("currency", "STRING", False, "ISO currency code of amount."),
            prop("recognized_date", "STRING", True, "Date the revenue was recognised (ISO-8601)."),
            prop("revenue_type", "STRING", False, "Revenue type, e.g. 'Services', 'Managed', 'License'."),
            prop("is_recurring", "BOOLEAN", False, "Whether this revenue is recurring."),
        ],
    },
    {
        "name": "RevenueForecast",
        "description": "A revenue projection for a future quarter.",
        "identifier": "forecast_id",
        "cqs": [6],
        "properties": [
            prop("forecast_id", "STRING", True, "Unique forecast identifier."),
            prop("forecast_amount", "FLOAT", True, "Projected revenue for the target quarter."),
            prop("forecast_date", "STRING", True, "Date the forecast was produced (ISO-8601)."),
            prop("method", "STRING", False, "Method, e.g. 'Weighted Pipeline', 'Run Rate', 'ML Model'."),
            prop("confidence_level", "FLOAT", False, "Confidence in the forecast (0-1)."),
            prop("lower_bound", "FLOAT", False, "Lower bound of the forecast range."),
            prop("upper_bound", "FLOAT", False, "Upper bound of the forecast range."),
        ],
    },
]


# ---------------------------------------------------------------------------
# Relationship types
# ---------------------------------------------------------------------------
# A relationship type is identified by (from_class, name, to_class), so the same verb
# (e.g. USES_TECHNOLOGY) can connect different source classes.

RELATIONSHIP_TYPES = [
    # Time
    {"name": "FOLLOWS", "from_class": "Quarter", "to_class": "Quarter", "cqs": [1, 8, 11],
     "description": "Quarter follows the previous quarter; enables quarter-over-quarter comparison.",
     "properties": []},

    # Account context
    {"name": "BELONGS_TO_INDUSTRY", "from_class": "Account", "to_class": "Industry", "cqs": [2, 8],
     "description": "Account operates in the industry.", "properties": []},
    {"name": "LOCATED_IN", "from_class": "Account", "to_class": "Region", "cqs": [3],
     "description": "Account is served from / located in the region.", "properties": []},

    # Sales rep
    {"name": "COVERS_REGION", "from_class": "SalesRep", "to_class": "Region", "cqs": [3, 12],
     "description": "Sales rep is responsible for the region.", "properties": []},

    # Deal context
    {"name": "TARGETS_ACCOUNT", "from_class": "Deal", "to_class": "Account", "cqs": [7, 13],
     "description": "Deal is an opportunity with the account.", "properties": []},
    {"name": "OWNED_BY", "from_class": "Deal", "to_class": "SalesRep", "cqs": [12],
     "description": "Deal is owned by the sales rep.", "properties": []},
    {"name": "OFFERS_SERVICE", "from_class": "Deal", "to_class": "ServiceOffering", "cqs": [4, 13],
     "description": "Deal sells the service offering.", "properties": []},
    {"name": "USES_TECHNOLOGY", "from_class": "Deal", "to_class": "Technology", "cqs": [13, 14],
     "description": "Deal's proposed solution uses the technology.", "properties": []},
    {"name": "IS_AT_STAGE", "from_class": "Deal", "to_class": "PipelineStage", "cqs": [10],
     "description": "Deal's current (or final) pipeline stage.", "properties": []},
    {"name": "PASSED_THROUGH", "from_class": "Deal", "to_class": "PipelineStage", "cqs": [10, 11],
     "description": "Deal's history through a pipeline stage; the basis for stage leakage.",
     "properties": [
         prop("entered_date", "STRING", True, "Date the deal entered the stage (ISO-8601)."),
         prop("exited_date", "STRING", False, "Date the deal left the stage (ISO-8601)."),
         prop("exit_outcome", "STRING", False, "How the deal left the stage: 'Advanced', 'Lost' or 'Stalled'.",
              ["Advanced", "Lost", "Stalled"]),
         prop("days_in_stage", "INTEGER", False, "Number of days the deal spent in the stage."),
     ]},
    {"name": "CLOSED_IN", "from_class": "Deal", "to_class": "Quarter", "cqs": [1, 11, 12],
     "description": "Quarter in which the deal was closed (Won or Lost).", "properties": []},
    {"name": "EXPECTED_TO_CLOSE_IN", "from_class": "Deal", "to_class": "Quarter", "cqs": [6],
     "description": "Quarter in which an open deal is expected to close.", "properties": []},
    {"name": "LOST_DUE_TO", "from_class": "Deal", "to_class": "LossReason", "cqs": [9, 11, 15, 16, 19],
     "description": "Deal was lost for the reason.",
     "properties": [
         prop("is_primary", "BOOLEAN", False, "Whether this is the primary reason for the loss."),
     ]},
    {"name": "COMPETED_AGAINST", "from_class": "Deal", "to_class": "Competitor", "cqs": [9, 13],
     "description": "Competitor was involved in the deal.", "properties": []},
    {"name": "LOST_TO", "from_class": "Deal", "to_class": "Competitor", "cqs": [9, 15],
     "description": "Deal was lost to the competitor.", "properties": []},
    {"name": "REQUIRES_SKILL", "from_class": "Deal", "to_class": "Skill", "cqs": [19],
     "description": "Deal requires the skill to staff the proposed work.",
     "properties": [
         prop("required_headcount", "INTEGER", False, "Number of people with the skill the deal needs."),
         prop("available_headcount", "INTEGER", False, "Number of qualified people available at proposal time."),
     ]},
    {"name": "CONVERTED_TO", "from_class": "Deal", "to_class": "Project", "cqs": [16],
     "description": "Won deal was converted into the delivery project.", "properties": []},

    # Delivery
    {"name": "DELIVERED_FOR", "from_class": "Project", "to_class": "Account", "cqs": [16, 17, 18],
     "description": "Project is delivered for the account.", "properties": []},
    {"name": "DELIVERS_SERVICE", "from_class": "Project", "to_class": "ServiceOffering", "cqs": [4, 16],
     "description": "Project delivers the service offering.", "properties": []},
    {"name": "USES_TECHNOLOGY", "from_class": "Project", "to_class": "Technology", "cqs": [20],
     "description": "Project is built on / implements the technology.", "properties": []},
    {"name": "HAS_ISSUE", "from_class": "Project", "to_class": "DeliveryIssue", "cqs": [16, 17, 18],
     "description": "Project has the delivery issue.", "properties": []},
    {"name": "OCCURRED_IN", "from_class": "DeliveryIssue", "to_class": "Quarter", "cqs": [16],
     "description": "Quarter in which the delivery issue was raised.", "properties": []},

    # People and skills
    {"name": "HAS_SKILL", "from_class": "Employee", "to_class": "Skill", "cqs": [19],
     "description": "Employee has the skill.",
     "properties": [
         prop("proficiency", "STRING", False, "Proficiency level: 'Beginner', 'Intermediate' or 'Expert'.",
              ["Beginner", "Intermediate", "Expert"]),
         prop("years_experience", "FLOAT", False, "Years of experience with the skill."),
     ]},
    {"name": "ASSIGNED_TO", "from_class": "Employee", "to_class": "Project", "cqs": [17, 19],
     "description": "Employee is staffed on the project.",
     "properties": [
         prop("role", "STRING", False, "Role on the project, e.g. 'Tech Lead'."),
         prop("allocation_pct", "FLOAT", False, "Percentage of the employee's time allocated (0-100)."),
         prop("start_date", "STRING", False, "Assignment start date (ISO-8601)."),
         prop("end_date", "STRING", False, "Assignment end date (ISO-8601)."),
     ]},

    # Revenue
    {"name": "RECOGNIZED_IN", "from_class": "RevenueRecord", "to_class": "Quarter", "cqs": [1, 8],
     "description": "Quarter in which the revenue was recognised.", "properties": []},
    {"name": "GENERATED_BY", "from_class": "RevenueRecord", "to_class": "Account", "cqs": [2, 3, 7, 8],
     "description": "Account that generated the revenue.", "properties": []},
    {"name": "EARNED_FROM", "from_class": "RevenueRecord", "to_class": "Project", "cqs": [16],
     "description": "Project whose delivery earned the revenue.", "properties": []},
    {"name": "ORIGINATED_FROM", "from_class": "RevenueRecord", "to_class": "Deal", "cqs": [1],
     "description": "Deal whose booking the revenue originated from.", "properties": []},
    {"name": "ATTRIBUTED_TO_SERVICE", "from_class": "RevenueRecord", "to_class": "ServiceOffering", "cqs": [4],
     "description": "Service offering the revenue is attributed to.", "properties": []},
    {"name": "ATTRIBUTED_TO_TECHNOLOGY", "from_class": "RevenueRecord", "to_class": "Technology", "cqs": [5],
     "description": "Technology the revenue is attributed to.",
     "properties": [
         prop("attribution_pct", "FLOAT", False, "Share of the revenue attributed to the technology (0-100)."),
     ]},

    # Forecast
    {"name": "FORECASTS", "from_class": "RevenueForecast", "to_class": "Quarter", "cqs": [6],
     "description": "Target quarter the forecast projects revenue for.", "properties": []},
    {"name": "INCLUDES_DEAL", "from_class": "RevenueForecast", "to_class": "Deal", "cqs": [6],
     "description": "Open deal included in the forecast.",
     "properties": [
         prop("weighted_value", "FLOAT", False, "Deal value times win probability used in the forecast."),
     ]},
]


# ---------------------------------------------------------------------------
# Constraints and indexes
# ---------------------------------------------------------------------------
# Schema DDL is idempotent via IF NOT EXISTS (MERGE does not apply to DDL).

META_CONSTRAINTS = [
    "CREATE CONSTRAINT meta_nodeclass_name IF NOT EXISTS FOR (n:NodeClass) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT meta_propertydef_key IF NOT EXISTS FOR (n:PropertyDef) REQUIRE n.key IS UNIQUE",
    "CREATE CONSTRAINT meta_relationshiptype_key IF NOT EXISTS FOR (n:RelationshipType) REQUIRE n.key IS UNIQUE",
]

CONSTRAINTS = META_CONSTRAINTS + [
    f"CREATE CONSTRAINT {nc['name'].lower()}_{nc['identifier']}_unique IF NOT EXISTS "
    f"FOR (n:{nc['name']}) REQUIRE n.{nc['identifier']} IS UNIQUE"
    for nc in NODE_CLASSES
]

# (label, [properties]) — one property is a single index, several make a composite index.
_INDEXED = [
    ("Quarter", ["fiscal_year", "quarter_number"]),       # CQ1, 6, 8, 11
    ("Industry", ["name"]),                               # CQ2, 8
    ("Region", ["name"]),                                 # CQ3
    ("Account", ["name"]),                                # CQ7
    ("ServiceOffering", ["name"]),                        # CQ4
    ("Technology", ["name"]),                             # CQ5, 14, 20
    ("SalesRep", ["name"]),                               # CQ12
    ("PipelineStage", ["stage_order"]),                   # CQ10
    ("Deal", ["status"]),                                 # CQ9, 11, 14, 15
    ("Deal", ["close_date"]),                             # CQ1, 11
    ("Deal", ["expected_close_date"]),                    # CQ6
    ("Deal", ["deal_value"]),                             # CQ7, 13
    ("LossReason", ["category"]),                         # CQ9, 15
    ("Employee", ["employment_status"]),                  # CQ19
    ("Project", ["status"]),                              # CQ16, 17, 18
    ("Project", ["is_delayed"]),                          # CQ17, 20
    ("Project", ["is_over_budget"]),                      # CQ18
    ("DeliveryIssue", ["severity"]),                      # CQ16
    ("RevenueRecord", ["recognized_date"]),               # CQ1, 8
    ("RevenueForecast", ["forecast_date"]),               # CQ6
]

INDEXES = [
    f"CREATE INDEX {label.lower()}_{'_'.join(props)}_idx IF NOT EXISTS "
    f"FOR (n:{label}) ON ({', '.join('n.' + p for p in props)})"
    for label, props in _INDEXED
]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_ontology() -> None:
    """Check the design rules before writing anything to Neo4j. Raises ValueError on violation."""
    errors = []
    class_props = {}
    for nc in NODE_CLASSES:
        names = [p["name"] for p in nc["properties"]]
        class_props[nc["name"]] = set(names)
        if len(names) != len(set(names)):
            errors.append(f"{nc['name']}: duplicate property names")
        if not nc["cqs"]:
            errors.append(f"{nc['name']}: not traceable to any CQ")
        ident = next((p for p in nc["properties"] if p["name"] == nc["identifier"]), None)
        if ident is None or not ident["required"]:
            errors.append(f"{nc['name']}: identifier '{nc['identifier']}' missing or not required")
        for p in nc["properties"]:
            if p["data_type"] not in DATA_TYPES:
                errors.append(f"{nc['name']}.{p['name']}: invalid data_type {p['data_type']}")
            errors.extend(_enum_errors(f"{nc['name']}.{p['name']}", p))

    if len(class_props) != len(NODE_CLASSES):
        errors.append("duplicate node class names")

    seen_keys = set()
    for rt in RELATIONSHIP_TYPES:
        key = relationship_key(rt)
        if key in seen_keys:
            errors.append(f"{key}: duplicate relationship type")
        seen_keys.add(key)
        if not rt["name"].replace("_", "").isupper():
            errors.append(f"{key}: name must be UPPER_SNAKE_CASE")
        if not rt["cqs"]:
            errors.append(f"{key}: not traceable to any CQ")
        for end in ("from_class", "to_class"):
            if rt[end] not in class_props:
                errors.append(f"{key}: unknown {end} '{rt[end]}'")
        for p in rt["properties"]:
            if p["data_type"] not in DATA_TYPES:
                errors.append(f"{key}.{p['name']}: invalid data_type {p['data_type']}")
            errors.extend(_enum_errors(f"{key}.{p['name']}", p))

    for label, props in _INDEXED:
        for p in props:
            if p not in class_props.get(label, set()):
                errors.append(f"index on unknown property {label}.{p}")

    if errors:
        raise ValueError("Ontology validation failed:\n  " + "\n  ".join(errors))
    logger.info("Ontology valid: %d node classes, %d relationship types", len(NODE_CLASSES), len(RELATIONSHIP_TYPES))


def _enum_errors(where: str, p: dict) -> list[str]:
    """Enum lists must be non-empty lists of non-empty strings on STRING properties."""
    values = p.get("enum_values")
    if values is None:
        return []
    if p["data_type"] != "STRING" or not values or not all(isinstance(v, str) and v.strip() for v in values):
        return [f"{where}: invalid enum_values"]
    return []


def relationship_key(rt: dict) -> str:
    """Unique key for a relationship type, e.g. 'Deal-USES_TECHNOLOGY->Technology'."""
    return f"{rt['from_class']}-{rt['name']}->{rt['to_class']}"


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------

_SEED_NODE_CLASS = """
MERGE (c:NodeClass {name: $name})
SET c.description = $description,
    c.identifier = $identifier,
    c.cqs = $cqs
WITH c
UNWIND $properties AS p
MERGE (pd:PropertyDef {key: $name + '.' + p.name})
SET pd.name = p.name,
    pd.data_type = p.data_type,
    pd.required = p.required,
    pd.description = p.description,
    pd.owner = $name,
    pd.enum_values = p.enum_values,
    pd.is_identifier = (p.name = $identifier)
MERGE (c)-[:HAS_PROPERTY]->(pd)
"""

_SEED_RELATIONSHIP_TYPE = """
MATCH (src:NodeClass {name: $from_class})
MATCH (dst:NodeClass {name: $to_class})
MERGE (r:RelationshipType {key: $key})
SET r.name = $name,
    r.description = $description,
    r.cqs = $cqs
MERGE (r)-[:FROM_CLASS]->(src)
MERGE (r)-[:TO_CLASS]->(dst)
WITH r
UNWIND $properties AS p
MERGE (pd:PropertyDef {key: $key + '.' + p.name})
SET pd.name = p.name,
    pd.data_type = p.data_type,
    pd.required = p.required,
    pd.description = p.description,
    pd.owner = $key,
    pd.enum_values = p.enum_values,
    pd.is_identifier = false
MERGE (r)-[:HAS_PROPERTY]->(pd)
"""


def seed_node_classes(session) -> None:
    """MERGE one (:NodeClass) per node class and one (:PropertyDef) per property."""
    logger.info("Seeding %d node classes", len(NODE_CLASSES))
    for nc in NODE_CLASSES:
        session.execute_write(
            lambda tx, nc=nc: tx.run(
                _SEED_NODE_CLASS,
                name=nc["name"],
                description=nc["description"],
                identifier=nc["identifier"],
                cqs=nc["cqs"],
                properties=nc["properties"],
            ).consume()
        )
        logger.info("NodeClass %s (%d properties)", nc["name"], len(nc["properties"]))


def seed_relationship_types(session) -> None:
    """MERGE one (:RelationshipType) per relationship type, linked to its source and target classes.

    The MATCH on NodeClass requires seed_node_classes() to have run first.
    """
    logger.info("Seeding %d relationship types", len(RELATIONSHIP_TYPES))
    for rt in RELATIONSHIP_TYPES:
        key = relationship_key(rt)
        summary = session.execute_write(
            lambda tx, rt=rt, key=key: tx.run(
                _SEED_RELATIONSHIP_TYPE,
                key=key,
                name=rt["name"],
                from_class=rt["from_class"],
                to_class=rt["to_class"],
                description=rt["description"],
                cqs=rt["cqs"],
                properties=rt["properties"],
            ).consume()
        )
        # A relationship with no properties yields no UNWIND rows, but the MERGEs above it still run.
        logger.info("RelationshipType %s (%d properties)", key, len(rt["properties"]))
        if summary.counters.nodes_created == 0 and summary.counters.properties_set == 0:
            logger.warning("RelationshipType %s: nothing written (missing NodeClass?)", key)


def apply_constraints_and_indexes(session) -> None:
    """Create uniqueness constraints and indexes on the meta-graph and data labels (IF NOT EXISTS)."""
    for statement in CONSTRAINTS + INDEXES:
        session.run(statement).consume()
    logger.info("Applied %d constraints and %d indexes", len(CONSTRAINTS), len(INDEXES))


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    setup_logging()

    validate_ontology()

    uri = os.getenv("NEO4J_URL")
    user = os.getenv("NEO4J_USERNAME")
    password = os.getenv("NEO4J_PASSWORD")
    database = os.getenv("NEO4J_DATABASE") or None
    missing = [k for k, v in {"NEO4J_URL": uri, "NEO4J_USERNAME": user, "NEO4J_PASSWORD": password}.items() if not v]
    if missing:
        raise SystemExit(f"Missing environment variables: {', '.join(missing)}")

    logger.info("Connecting to Neo4j at %s (database=%s)", uri, database or "default")
    with GraphDatabase.driver(uri, auth=(user, password)) as driver:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            seed_node_classes(session)
            seed_relationship_types(session)
            apply_constraints_and_indexes(session)
    logger.info("Ontology seed complete")


if __name__ == "__main__":
    main()

"""Unit tests for layers 3-4 of the KG pipeline (spec 09 FR-5). Pure: no LLM, no Neo4j."""

import json

import pytest

from src.utils.kg_validation import (
    ExtractionParseError,
    derive_key,
    merge_windows,
    normalise_value,
    parse_window,
    slug,
    validate_window,
)
from src.utils.ontology import PropertySpec, load_ontology_schema
from tests.kg_fakes import account, deal, graph_json, node, rel

SCHEMA = load_ontology_schema()


def run(nodes=None, relationships=None, **limits):
    parsed = parse_window(graph_json(nodes, relationships), max_nodes=limits.get("max_nodes", 150),
                          max_relationships=limits.get("max_relationships", 300))
    return validate_window(parsed, SCHEMA)


def only_node(result):
    assert len(result.nodes) == 1, (result.nodes, result.node_drops)
    return result.nodes[0]


# ----------------------------------------------------------------------------- layer 3: parse


@pytest.mark.parametrize("content", ["not json", "[1, 2]", '"text"', '{"nodes": {}}', '{"relationships": 3}', ""])
def test_unparseable_output_raises(content: str) -> None:
    with pytest.raises(ExtractionParseError):
        parse_window(content, max_nodes=10, max_relationships=10)


def test_missing_lists_mean_empty() -> None:
    parsed = parse_window("{}", max_nodes=10, max_relationships=10)
    assert parsed.nodes == [] and parsed.relationships == []


def test_malformed_items_dropped_one_by_one() -> None:
    content = json.dumps({"nodes": [account(), {"label": "Deal"}, "junk", {"ref": "", "label": "X"}],
                          "relationships": [{"type": "X"}, rel("TARGETS_ACCOUNT", "d1", "a1")]})
    parsed = parse_window(content, max_nodes=10, max_relationships=10)
    assert len(parsed.nodes) == 1 and parsed.node_drops["malformed"] == 3
    assert len(parsed.relationships) == 1 and parsed.relationship_drops["malformed"] == 1


def test_lenient_refs_int_and_bare_string() -> None:
    content = json.dumps({"nodes": [{"ref": 1, "label": "Account", "properties": None}],
                          "relationships": [{"type": "T", "from": "n1", "to": 2}]})
    parsed = parse_window(content, max_nodes=10, max_relationships=10)
    assert parsed.nodes[0].ref == "1" and parsed.nodes[0].properties == {}
    assert (parsed.relationships[0].from_.ref, parsed.relationships[0].to.ref) == ("n1", "2")


def test_item_caps() -> None:
    content = graph_json([account(f"a{i}", f"ACC-{i}") for i in range(5)],
                         [rel("TARGETS_ACCOUNT", "x", "y")] * 4)
    parsed = parse_window(content, max_nodes=3, max_relationships=1)
    assert len(parsed.nodes) == 3 and parsed.node_drops["over_limit"] == 2
    assert len(parsed.relationships) == 1 and parsed.relationship_drops["over_limit"] == 3


# ----------------------------------------------------------------------------- normalise (FR-5.2)


def spec(name: str, data_type: str = "STRING", required: bool = False, enum=None) -> PropertySpec:
    return PropertySpec(name, data_type, required, tuple(enum) if enum else None)


@pytest.mark.parametrize(("prop", "value", "expected"), [
    (spec("name"), "  Acme \n Corp ", "Acme Corp"),
    (spec("name"), 42, "42"),
    (spec("status", enum=["Open", "Won", "Lost"]), "won", "Won"),
    (spec("close_date"), "2026/03/31", "2026-03-31"),
    (spec("close_date"), "2026-3-1", "2026-03-01"),
    (spec("close_date"), "2026-03-31T10:00:00Z", "2026-03-31"),
    (spec("deal_value", "FLOAT"), "1,200.50", 1200.5),
    (spec("deal_value", "FLOAT"), "$1,200", 1200.0),
    (spec("deal_value", "FLOAT"), 12, 12.0),
    (spec("discount_pct", "FLOAT"), "15%", 15.0),
    (spec("sales_cycle_days", "INTEGER"), "12", 12),
    (spec("sales_cycle_days", "INTEGER"), 12.0, 12),
    (spec("sales_cycle_days", "INTEGER"), "1,200", 1200),
    (spec("is_active", "BOOLEAN"), "yes", True),
    (spec("is_active", "BOOLEAN"), "False", False),
    (spec("is_active", "BOOLEAN"), 1, True),
    (spec("country_codes", "LIST"), "GB", ["GB"]),
    (spec("country_codes", "LIST"), ["GB", None, " FR "], ["GB", "FR"]),
])
def test_normalise_coerces(prop: PropertySpec, value, expected) -> None:
    assert normalise_value(prop, value) == expected


@pytest.mark.parametrize("value", [None, "", "  ", "null", "NULL", "N/A", "-", [], {}])
def test_normalise_nulls(value) -> None:
    assert normalise_value(spec("name"), value) is None


@pytest.mark.parametrize(("prop", "value", "reason"), [
    (spec("status", enum=["Open", "Won", "Lost"]), "Pending", "invalid_enum"),
    (spec("close_date"), "31 March 2026", "invalid_value"),
    (spec("close_date"), "2026-02-30", "invalid_value"),
    (spec("deal_value", "FLOAT"), "lots", "invalid_value"),
    (spec("deal_value", "FLOAT"), True, "invalid_value"),
    (spec("deal_value", "FLOAT"), "inf", "invalid_value"),
    (spec("sales_cycle_days", "INTEGER"), 1.5, "invalid_value"),
    (spec("sales_cycle_days", "INTEGER"), True, "invalid_value"),
    (spec("is_active", "BOOLEAN"), "maybe", "invalid_value"),
    (spec("name"), True, "invalid_value"),
    (spec("name"), {"a": 1}, "invalid_value"),
    (spec("country_codes", "LIST"), [["nested"]], "invalid_value"),
    # V8 ranges
    (spec("discount_pct", "FLOAT"), 150, "invalid_value"),
    (spec("win_probability", "FLOAT"), 1.5, "invalid_value"),
    (spec("confidence_level", "FLOAT"), -0.1, "invalid_value"),
    (spec("quarter_number", "INTEGER"), 5, "invalid_value"),
])
def test_normalise_rejects(prop: PropertySpec, value, reason: str) -> None:
    result = normalise_value(prop, value)
    assert type(result).__name__ == "_Invalid" and result.reason == reason


# ----------------------------------------------------------------------------- keys (FR-5.3)


@pytest.mark.parametrize(("text", "expected"), [
    ("Acme Corp.", "acme-corp"), ("  Société Générale ", "societe-generale"), ("A&B -- C", "a-b-c"),
    ("!!!", ""), ("x" * 300, "x" * 120),
])
def test_slug(text: str, expected: str) -> None:
    assert slug(text) == expected


def test_derive_key_rules() -> None:
    labels = SCHEMA.labels
    assert derive_key(labels["Account"], {"name": "Acme Corp."}) == "account:acme-corp"
    assert derive_key(labels["Quarter"], {"fiscal_year": 2026, "quarter_number": 3}) == "FY2026-Q3"
    assert derive_key(labels["Quarter"], {"fiscal_year": 2026}) is None
    assert derive_key(labels["Employee"], {"job_title": "Dev"}) is None  # no name property
    assert derive_key(labels["RevenueRecord"], {"amount": 1.0}) is None
    assert derive_key(labels["Account"], {"name": "!!!"}) is None


def test_missing_key_is_derived_from_name() -> None:  # AC-9
    result = only_node(run([account(account_id=None, name="Acme Corp.")]))
    assert result.key == "account:acme-corp" and result.key_derived
    assert result.properties["account_id"] == "account:acme-corp"


def test_explicit_key_kept_exactly() -> None:
    result = only_node(run([account(account_id=" ACC-0042 ")]))
    assert result.key == "ACC-0042" and not result.key_derived


def test_numeric_key_becomes_string() -> None:
    assert only_node(run([account(account_id=42)])).key == "42"


# ----------------------------------------------------------------------------- layer 4: rules (FR-5.4)


def test_valid_node_and_relationship_pass() -> None:
    result = run([deal(), account()], [rel("TARGETS_ACCOUNT", "d1", "a1")])
    assert {n.label for n in result.nodes} == {"Deal", "Account"}
    assert [r.identity for r in result.relationships] == [("Deal", "D-1", "TARGETS_ACCOUNT", "Account", "ACC-1")]
    assert not result.node_drops and not result.relationship_drops


@pytest.mark.parametrize("label", ["Customer", "NodeClass", "PropertyDef", "RelationshipType", "deal"])
def test_v1_unknown_label(label: str) -> None:
    result = run([node("x", label, name="X")])
    assert result.nodes == [] and result.node_drops == {"unknown_label": 1}


def test_v2_missing_key() -> None:
    result = run([node("e1", "Employee", employment_status="Active")])
    assert result.node_drops == {"missing_key": 1}


def test_v3_missing_required() -> None:
    result = run([deal(status=...)])
    assert result.node_drops == {"missing_required": 1}


def test_v4_invalid_required_enum() -> None:
    assert run([deal(status="Pending")]).node_drops == {"invalid_enum": 1}


def test_v5_invalid_required_value() -> None:
    assert run([deal(created_date="last spring")]).node_drops == {"invalid_value": 1}
    assert run([deal(deal_value="a lot")]).node_drops == {"invalid_value": 1}


def test_ac3_mixed_drops() -> None:
    result = run([node("c1", "Customer", name="X"), deal("d1", status=...), deal("d2", "D-2", status="Pending"),
                  account()])
    assert [n.label for n in result.nodes] == ["Account"]
    assert result.node_drops == {"unknown_label": 1, "missing_required": 1, "invalid_enum": 1}


def test_v6_invalid_optional_property_dropped_node_kept() -> None:
    result = run([deal(win_probability=7, close_date="soon", deal_type="New Logo")])
    kept = only_node(result)
    assert "win_probability" not in kept.properties and "close_date" not in kept.properties
    assert kept.properties["deal_type"] == "New Logo"
    assert result.property_drops == {"invalid_property": 2}


def test_v6_invalid_optional_enum() -> None:
    result = run([node("p1", "Project", project_id="P-1", name="X", status="Active", health_status="Purple")])
    assert "health_status" not in only_node(result).properties
    assert result.property_drops == {"invalid_property": 1}


def test_v7_unknown_and_system_properties_dropped() -> None:  # AC-22
    result = run([account(colour="red", source_document_ids=["forged"], kg_created_at="2000-01-01")])
    kept = only_node(result)
    assert set(kept.properties) == {"account_id", "name"}
    assert result.property_drops == {"unknown_property": 3}


def test_ac4_normalised_values() -> None:
    kept = only_node(run([deal(status="won", deal_value="1,200", close_date="2026/03/31")]))
    assert (kept.properties["status"], kept.properties["deal_value"], kept.properties["close_date"]) == \
        ("Won", 1200.0, "2026-03-31")


def test_nulls_are_removed() -> None:
    kept = only_node(run([account(tier=None, is_active="N/A")]))
    assert "tier" not in kept.properties and "is_active" not in kept.properties


def test_v9_duplicate_ref_keeps_first() -> None:
    result = run([account("a1", "ACC-1"), account("a1", "ACC-2")])
    assert only_node(result).key == "ACC-1" and result.node_drops == {"duplicate_ref": 1}


def test_v10_reversed_and_unknown_relationships() -> None:  # AC-5
    result = run([deal(), account()], [rel("TARGETS_ACCOUNT", "a1", "d1"), rel("LIKES", "d1", "a1"),
                                       rel("OWNED_BY", "d1", "a1")])
    assert result.relationships == [] and result.relationship_drops == {"invalid_relationship": 3}


def test_v10_same_verb_different_source_class() -> None:
    project = node("p1", "Project", project_id="P-1", name="X", status="Active")
    tech = node("t1", "Technology", technology_id="T-1", name="AWS")
    result = run([deal(), project, tech], [rel("USES_TECHNOLOGY", "d1", "t1"), rel("USES_TECHNOLOGY", "p1", "t1")])
    assert len(result.relationships) == 2


def test_v11_dangling_endpoints() -> None:  # AC-5
    result = run([deal(), deal("d2", "D-2", status="Pending")],
                 [rel("TARGETS_ACCOUNT", "d1", "nobody"), rel("CONVERTED_TO", "d2", "d1")])
    assert result.relationships == [] and result.relationship_drops == {"dangling_endpoint": 2}


def test_v12_required_relationship_property() -> None:
    stage = node("s1", "PipelineStage", stage_id="S-1", name="Proposal", stage_order=2)
    missing = run([deal(), stage], [rel("PASSED_THROUGH", "d1", "s1", exit_outcome="Advanced")])
    assert missing.relationship_drops == {"missing_required": 1}
    ok = run([deal(), stage], [rel("PASSED_THROUGH", "d1", "s1", entered_date="2026-02-01",
                                   exit_outcome="advanced", days_in_stage="10", colour="x")])
    assert ok.relationships[0].properties == {"entered_date": "2026-02-01", "exit_outcome": "Advanced",
                                              "days_in_stage": 10}
    assert ok.property_drops == {"unknown_property": 1}


def test_v12_invalid_optional_relationship_property_dropped() -> None:
    skill = node("k1", "Skill", skill_id="K-1", name="Kubernetes")
    emp = node("e1", "Employee", employee_id="E-1", employment_status="Bench")
    result = run([emp, skill], [rel("HAS_SKILL", "e1", "k1", proficiency="Guru", years_experience=3)])
    assert result.relationships[0].properties == {"years_experience": 3.0}
    assert result.property_drops == {"invalid_property": 1}


def test_v13_self_loop() -> None:
    q = node("q1", "Quarter", quarter_id="FY2026-Q1", fiscal_year=2026, quarter_number=1,
             start_date="2026-01-01", end_date="2026-03-31")
    result = run([q], [rel("FOLLOWS", "q1", "q1")])
    assert result.relationship_drops == {"invalid_relationship": 1}


def test_injection_strings_never_survive() -> None:  # AC-21
    evil_label = "Deal` {x:1}) DETACH DELETE n //"
    evil_prop = "name}) DELETE n //"
    result = run([node("x1", evil_label, name="X"), account(**{evil_prop: "x"})],
                 [{"type": "TARGETS_ACCOUNT`]->() DELETE n //", "from": {"ref": "x1"}, "to": {"ref": "a1"}}])
    assert [n.label for n in result.nodes] == ["Account"]
    assert evil_prop not in result.nodes[0].properties
    assert result.relationships == []


# ----------------------------------------------------------------------------- merge windows (FR-5.5)


def test_merge_windows_last_non_null_wins_and_counts_conflicts() -> None:
    first = run([account(name="Acme", tier="Key")])
    second = run([account(name="Acme Corp", is_active=True)], [])
    graph = merge_windows([first, second])
    assert len(graph.nodes) == 1
    assert graph.nodes[0].properties == {"account_id": "ACC-1", "name": "Acme Corp", "tier": "Key", "is_active": True}
    assert graph.conflicts == 1


def test_merge_windows_dedupes_relationships_and_sums_drops() -> None:
    w1 = run([deal(), account()], [rel("TARGETS_ACCOUNT", "d1", "a1")])
    w2 = run([deal("x9"), account("y9"), node("c", "Customer")], [rel("TARGETS_ACCOUNT", "x9", "y9")])
    graph = merge_windows([w1, w2])
    assert len(graph.nodes) == 2 and len(graph.relationships) == 1
    assert graph.nodes_dropped == 1 and graph.relationships_dropped == 0

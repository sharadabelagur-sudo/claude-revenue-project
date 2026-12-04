"""Spec 12 §7.2: ontology validator (FR-4). All use the real ``load_ontology_schema()``."""

import pytest

from src.utils.graph_query import OntologyValidationError, ValidatedQuery, validate_dsl
from src.utils.ontology import load_ontology_schema
from tests.graph_query_fakes import SENTINEL_V, dsl, flt, parsed, query, rel, ret

SCHEMA = load_ontology_schema()


def validate(data: dict) -> ValidatedQuery:
    return validate_dsl(parsed(data), SCHEMA)


def rejected(data: dict) -> OntologyValidationError:
    with pytest.raises(OntologyValidationError) as info:
        validate(data)
    return info.value


def deal_query(*where: dict, returns: list[dict] | None = None) -> dict:
    return query([("d", "Deal")], where=list(where), returns=returns)


def test_ut_gval_01_happy_path() -> None:
    result = validate(dsl())
    assert result.var_owner["d"] == ("node", "Deal")
    assert result.var_owner["l"] == ("rel", ("Deal", "LOST_DUE_TO", "LossReason"))


def test_ut_gval_02_unknown_label() -> None:
    data = dsl()
    data["match"]["nodes"][0]["label"] = "Customer"
    assert "Label:Customer" in rejected(data).unknown_terms


@pytest.mark.parametrize("label", ["NodeClass", "PropertyDef", "RelationshipType", "deal"])
def test_ut_gval_03_04_meta_and_case(label: str) -> None:
    assert f"Label:{label}" in rejected(query([("x", label)])).unknown_terms


def test_ut_gval_05_unknown_relationship_type() -> None:
    data = dsl()
    data["match"]["relationships"][0]["type"] = "SOLD_TO"
    assert "Rel:Deal-SOLD_TO->LossReason" in rejected(data).unknown_terms


def test_ut_gval_06_relationship_between_wrong_labels() -> None:
    err = rejected(query([("d", "Deal"), ("g", "Region")], [rel("d", "LOCATED_IN", "g")]))
    assert "Rel:Deal-LOCATED_IN->Region" in err.unknown_terms


def test_ut_gval_07_reversed_direction_is_flipped() -> None:
    data = dsl()
    data["match"]["relationships"][0] = rel("r", "LOST_DUE_TO", "d", var="l")
    result = validate(data)
    relationship = result.dsl.match.relationships[0]
    assert (relationship.from_, relationship.to) == ("d", "r")
    assert result.var_owner["l"] == ("rel", ("Deal", "LOST_DUE_TO", "LossReason"))


@pytest.mark.parametrize("source", ["Project", "Deal"])
def test_ut_gval_08_same_type_two_sources(source: str) -> None:
    validate(query([("s", source), ("t", "Technology")], [rel("s", "USES_TECHNOLOGY", "t")]))


def test_ut_gval_09_unknown_node_property() -> None:
    assert "Deal.revenue" in rejected(deal_query(flt("d", "revenue", "=", 1))).unknown_terms


def test_ut_gval_10_property_on_the_wrong_label() -> None:
    err = rejected(dsl(return_=[ret("r", "x", "deal_value")], order_by=[]))
    assert "LossReason.deal_value" in err.unknown_terms


def test_ut_gval_11_relationship_property() -> None:
    validate(dsl(where=[flt("l", "is_primary", "=", True)]))
    err = rejected(dsl(where=[flt("l", "days_in_stage", "=", 1)]))
    assert "Deal-LOST_DUE_TO->LossReason.days_in_stage" in err.unknown_terms


def test_ut_gval_12_full_schema_not_just_the_context_file() -> None:
    validate(query([("a", "Account"), ("g", "Region")], [rel("a", "LOCATED_IN", "g")],
                   returns=[ret("g", "codes", "country_codes")]))


def test_ut_gval_13_system_properties() -> None:
    err = rejected(deal_query(flt("d", "kg_created_at", "IS NOT NULL"), returns=[ret("d", "u", "source_user_ids")]))
    assert {"Deal.source_user_ids", "Deal.kg_created_at"} <= set(err.unknown_terms)


def test_ut_gval_14_all_errors_collected() -> None:
    data = query([("c", "Customer"), ("d", "Deal")], [], [flt("d", "revenue", "=", 1), flt("d", "status", "IS NULL", 1)])
    err = rejected(data)
    assert {"Label:Customer", "Deal.revenue"} <= set(err.unknown_terms)
    assert err.problems
    assert err.unknown_terms == sorted(set(err.unknown_terms))


def test_ut_gval_15_undeclared_var() -> None:
    assert rejected(deal_query(flt("x", "name", "=", "a"))).problems
    assert rejected(query([("d", "Deal")], [rel("d", "LOST_DUE_TO", "x")])).problems


def test_ut_gval_16_duplicate_vars() -> None:
    assert rejected(query([("d", "Deal"), ("d", "Deal")])).problems
    assert rejected(query([("d", "Deal"), ("r", "LossReason")], [rel("d", "LOST_DUE_TO", "r", var="d")])).problems


def test_ut_gval_17_is_null_with_a_value() -> None:
    assert rejected(deal_query(flt("d", "close_date", "IS NULL", 1))).problems
    validate(deal_query(flt("d", "close_date", "IS NULL")))


@pytest.mark.parametrize("value", ["Won", [], ["Won"] * 51, [["Won"]], [None]])
def test_ut_gval_18_in_shape(value) -> None:
    assert rejected(deal_query(flt("d", "status", "IN", value))).problems


def test_ut_gval_18_in_accepted() -> None:
    validate(deal_query(flt("d", "status", "IN", ["Won", "Lost"])))


def test_ut_gval_19_contains_on_a_non_string() -> None:
    assert rejected(deal_query(flt("d", "deal_value", "CONTAINS", "1"))).problems
    validate(deal_query(flt("d", "name", "CONTAINS", "cloud")))


def test_ut_gval_20_range_on_a_boolean() -> None:
    assert rejected(deal_query(flt("d", "is_competitive", ">", True))).problems


def test_ut_gval_21_list_property_filter() -> None:
    assert rejected(query([("g", "Region")], where=[flt("g", "country_codes", "=", "DE")])).problems
    validate(query([("g", "Region")], where=[flt("g", "country_codes", "IS NOT NULL")]))


@pytest.mark.parametrize(("prop", "value"), [
    ("deal_value", "big"), ("sales_cycle_days", 1.5), ("sales_cycle_days", True),
    ("is_competitive", "yes"), ("name", 5),
])
def test_ut_gval_22_value_types(prop: str, value) -> None:
    assert rejected(deal_query(flt("d", prop, "=", value))).problems


def test_ut_gval_22_int_for_float() -> None:
    validate(deal_query(flt("d", "deal_value", "=", 100)))


def test_ut_gval_23_enum_canonicalisation() -> None:
    result = validate(deal_query(flt("d", "status", "=", "lost"), flt("d", "status", "IN", ["won", "LOST"])))
    assert [f.value for f in result.dsl.where] == ["Lost", ["Won", "Lost"]]


def test_ut_gval_24_enum_mismatch() -> None:
    assert rejected(deal_query(flt("d", "status", "=", "Closed"))).problems


def test_ut_gval_25_input_not_mutated() -> None:
    original = parsed(deal_query(flt("d", "status", "=", "lost")))
    flipped = dsl()
    flipped["match"]["relationships"][0] = rel("r", "LOST_DUE_TO", "d", var="l")
    original_flip = parsed(flipped)
    validate_dsl(original, SCHEMA)
    validate_dsl(original_flip, SCHEMA)
    assert original.where[0].value == "lost"
    assert original_flip.match.relationships[0].from_ == "r"


def test_ut_gval_26_whole_node_return() -> None:
    assert rejected(deal_query(returns=[ret("d", "deal")])).problems


@pytest.mark.parametrize("returns", [
    [ret("d", "x", "name", "sum")],
    [ret("d", "x", None, "avg")],
    [ret("d", "x", "deal_value", "sum", distinct=True)],
    [ret("d", "x", "name", distinct=True)],
])
def test_ut_gval_27_aggregate_rules(returns: list) -> None:
    assert rejected(deal_query(returns=returns)).problems


def test_ut_gval_27_min_of_a_list() -> None:
    assert rejected(query([("g", "Region")], returns=[ret("g", "x", "country_codes", "min")])).problems


def test_ut_gval_27_count_without_property() -> None:
    validate(deal_query(returns=[ret("d", "n", None, "count")]))
    validate(deal_query(returns=[ret("d", "n", None, "count", distinct=True)]))


def test_ut_gval_28_duplicate_alias() -> None:
    assert rejected(deal_query(returns=[ret("d", "x", "name"), ret("d", "x", "deal_value")])).problems


def test_ut_gval_29_order_by_alias() -> None:
    assert rejected(dsl(order_by=[{"alias": "missing"}])).problems


def test_ut_gval_30_disconnected_pattern() -> None:
    data = query([("d", "Deal"), ("r", "LossReason"), ("a", "Account")], [rel("d", "LOST_DUE_TO", "r")])
    assert "match: the pattern is not connected" in rejected(data).problems
    validate(query([("d", "Deal")]))


def test_ut_gval_31_no_value_in_the_error() -> None:
    data = query([("c", "Customer"), ("d", "Deal")], [], [flt("d", "status", "=", SENTINEL_V),
                                                         flt("d", "name", "IN", [SENTINEL_V, 3])])
    err = rejected(data)
    assert SENTINEL_V not in str(err) and SENTINEL_V not in str(err.problems)
    assert SENTINEL_V not in str(err.unknown_terms)

"""Spec 12 §7.2: Graph Query DSL parsing (§3)."""

import json

import pytest

from src.utils.graph_query import DEFAULT_LIMIT, DSLParseError, GraphQueryDSL, UnsupportedQuery, parse_dsl
from tests.graph_query_fakes import SENTINEL_V, dsl, dsl_json, flt, nodes, rel, ret


def test_ut_gdsl_01_valid() -> None:
    result = parse_dsl(dsl_json())
    assert isinstance(result, GraphQueryDSL)
    assert result.match.nodes[0].label == "Deal"
    assert result.match.relationships[0].from_ == "d"
    assert result.return_[1].aggregate == "count"
    assert result.limit == 10


def test_ut_gdsl_02_defaults() -> None:
    data = dsl()
    result = parse_dsl(json.dumps({"match": data["match"], "return": data["return"]}))
    assert result.where == [] and result.order_by == []
    assert result.distinct is False and result.limit == DEFAULT_LIMIT


def test_ut_gdsl_03_unsupported() -> None:
    assert isinstance(parse_dsl('{"unsupported": true}'), UnsupportedQuery)


def test_ut_gdsl_04_unsupported_false() -> None:
    with pytest.raises(DSLParseError):
        parse_dsl('{"unsupported": false}')


@pytest.mark.parametrize("raw", ["MATCH (n) RETURN n", "", "{"])
def test_ut_gdsl_05_not_json(raw: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(raw)


@pytest.mark.parametrize("raw", ["[]", "null", "42"])
def test_ut_gdsl_06_not_an_object(raw: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(raw)


def _with_extra_in_node() -> dict:
    data = dsl()
    data["match"]["nodes"][0]["extra"] = 1
    return data


def _with_extra_in_filter() -> dict:
    data = dsl()
    data["where"][0]["extra"] = 1
    return data


@pytest.mark.parametrize("data", [
    {**dsl(), "cypher": "MATCH (n) RETURN n"},
    _with_extra_in_node(),
    _with_extra_in_filter(),
])
def test_ut_gdsl_07_extra_keys(data: dict) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(json.dumps(data))


@pytest.mark.parametrize("data", [
    {"return": dsl()["return"]},
    {"match": dsl()["match"]},
    dsl(match={"nodes": [], "relationships": []}),
    dsl(return_=[]),
])
def test_ut_gdsl_08_missing_parts(data: dict) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(json.dumps(data))


@pytest.mark.parametrize("data", [
    dsl(match={"nodes": nodes(*[(f"v{i}", "Deal") for i in range(6)])}),
    dsl(match={"nodes": nodes(("d", "Deal"), ("r", "LossReason")),
               "relationships": [rel("d", "LOST_DUE_TO", "r")] * 5}),
    dsl(where=[flt("d", "name", "=", "x")] * 11),
    dsl(return_=[ret("d", f"a{i}", "name") for i in range(11)], order_by=[]),
    dsl(limit=0),
    dsl(limit=101),
])
def test_ut_gdsl_09_size_caps(data: dict) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(json.dumps(data))


def test_ut_gdsl_09_in_cap_is_left_to_the_validator() -> None:
    assert isinstance(parse_dsl(dsl_json(where=[flt("d", "status", "IN", ["Won"] * 51)])), GraphQueryDSL)


@pytest.mark.parametrize("data", [
    dsl(limit="10"),
    dsl(distinct="true"),
    dsl(where=[flt("d", "status", "=", {"a": 1})]),
    dsl(limit=True),
])
def test_ut_gdsl_10_strict_types(data: dict) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(json.dumps(data))


@pytest.mark.parametrize("var", ["D", "1d", "d-1", "d) DETACH DELETE (x", "d" * 21])
def test_ut_gdsl_11_var_pattern(var: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(dsl_json(match={"nodes": nodes((var, "Deal"))}, where=[], return_=[ret(var, "n", "name")],
                           order_by=[]))


@pytest.mark.parametrize("alias", ["Reason", "a b", "a" * 41])
def test_ut_gdsl_11_alias_pattern(alias: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(dsl_json(return_=[ret("d", alias, "name")], order_by=[]))


@pytest.mark.parametrize("op", ["=~", "OR", "; DROP"])
def test_ut_gdsl_12_operator_allowlist(op: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(dsl_json(where=[flt("d", "status", op, "Won")]))


@pytest.mark.parametrize("aggregate", ["collect", "apoc.x"])
def test_ut_gdsl_13_aggregate_allowlist(aggregate: str) -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(dsl_json(return_=[ret("d", "x", "deal_value", aggregate)], order_by=[]))


def test_ut_gdsl_14_value_length() -> None:
    with pytest.raises(DSLParseError):
        parse_dsl(dsl_json(where=[flt("d", "name", "=", "x" * 201)]))
    assert isinstance(parse_dsl(dsl_json(where=[flt("d", "name", "=", "x" * 200)])), GraphQueryDSL)


def test_ut_gdsl_15_no_input_echo() -> None:
    with pytest.raises(DSLParseError) as info:
        parse_dsl(dsl_json(where=[flt("d", "name", "=", {"x": SENTINEL_V})], limit=SENTINEL_V))
    assert SENTINEL_V not in str(info.value)
    assert SENTINEL_V not in repr(info.value.__cause__) and info.value.__suppress_context__

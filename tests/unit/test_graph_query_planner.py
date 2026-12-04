"""Spec 12 §7.2: planner and AST (FR-5, FR-6)."""

import dataclasses

import pytest

from src.utils.graph_query import NodeRef, QueryAST, QueryPlanError, Traversal, ValidatedQuery, plan_query, validate_dsl
from src.utils.ontology import load_ontology_schema
from tests.graph_query_fakes import dsl, flt, parsed, query, rel

SCHEMA = load_ontology_schema()


def plan(data: dict) -> QueryAST:
    return plan_query(validate_dsl(parsed(data), SCHEMA))


DEAL_ACCOUNT = [("d", "Deal"), ("a", "Account")]


def test_ut_gplan_01_golden() -> None:
    ast = plan(dsl())
    assert ast.anchor == NodeRef("d", "Deal")
    assert ast.traversals == (Traversal("d", "l", "LOST_DUE_TO", NodeRef("r", "LossReason"), "out", True),)
    assert [(f.var, f.property) for f in ast.filters] == [("d", "status"), ("l", "is_primary")]
    assert [r.alias for r in ast.returns] == ["reason", "lost_deals", "lost_value"]
    assert ast.limit == 10 and ast.distinct is False


def test_ut_gplan_02_key_filter_wins_the_anchor() -> None:
    ast = plan(query(DEAL_ACCOUNT, [rel("d", "TARGETS_ACCOUNT", "a")],
                     [flt("a", "account_id", "=", "ACC-1"), flt("d", "status", "=", "Won")]))
    assert ast.anchor == NodeRef("a", "Account")
    assert ast.traversals[0].to == NodeRef("d", "Deal") and ast.traversals[0].direction == "in"


def test_ut_gplan_03_equality_beats_range() -> None:
    ast = plan(query(DEAL_ACCOUNT, [rel("d", "TARGETS_ACCOUNT", "a")],
                     [flt("d", "deal_value", ">", 10), flt("a", "name", "=", "Acme")]))
    assert ast.anchor.var == "a"


def test_ut_gplan_04_tie_goes_to_the_first_node() -> None:
    assert plan(query(DEAL_ACCOUNT, [rel("d", "TARGETS_ACCOUNT", "a")])).anchor.var == "d"


def test_ut_gplan_05_bfs_order() -> None:
    ast = plan(query([("d", "Deal"), ("a", "Account"), ("r", "LossReason"), ("q", "Quarter")],
                     [rel("d", "TARGETS_ACCOUNT", "a"), rel("d", "LOST_DUE_TO", "r"), rel("d", "CLOSED_IN", "q")]))
    assert [t.rel_type for t in ast.traversals] == ["TARGETS_ACCOUNT", "LOST_DUE_TO", "CLOSED_IN"]
    assert all(t.from_var == "d" and t.direction == "out" for t in ast.traversals)


CHAIN = query([("r", "RevenueRecord"), ("a", "Account"), ("i", "Industry")],
              [rel("r", "GENERATED_BY", "a"), rel("a", "BELONGS_TO_INDUSTRY", "i")],
              [flt("a", "account_id", "=", "ACC-1")])


def test_ut_gplan_06_chain_from_a_middle_anchor() -> None:
    ast = plan(CHAIN)
    assert ast.anchor.var == "a"
    assert [(t.from_var, t.to.var, t.direction) for t in ast.traversals] == [("a", "r", "in"), ("a", "i", "out")]


def test_ut_gplan_07_cycle() -> None:
    ast = plan(query([("d", "Deal"), ("c", "Competitor")],
                     [rel("d", "COMPETED_AGAINST", "c"), rel("d", "LOST_TO", "c")]))
    assert [t.to_is_new for t in ast.traversals] == [True, False]


def test_ut_gplan_08_deterministic() -> None:
    first, second = plan(dsl()), plan(dsl())
    assert first == second and hash(first) == hash(second)


def test_ut_gplan_09_filter_order_follows_the_plan() -> None:
    ast = plan(query(DEAL_ACCOUNT, [rel("d", "TARGETS_ACCOUNT", "a")],
                     [flt("d", "status", "=", "Won"), flt("a", "account_id", "=", "ACC-1")]))
    assert [f.var for f in ast.filters] == ["a", "d"]


def test_ut_gplan_10_in_values_are_tuples() -> None:
    ast = plan(query([("d", "Deal")], where=[flt("d", "status", "IN", ["Won", "Lost"])]))
    assert ast.filters[0].value == ("Won", "Lost")


def test_ut_gplan_11_single_node() -> None:
    assert plan(query([("d", "Deal")])).traversals == ()


def test_ut_gplan_12_frozen() -> None:
    ast = plan(dsl())
    with pytest.raises(dataclasses.FrozenInstanceError):
        ast.limit = 5  # type: ignore[misc]


def test_ut_gplan_13_disconnected_is_a_plan_error() -> None:
    validated = validate_dsl(parsed(dsl()), SCHEMA)
    broken = validated.dsl.model_copy(deep=True)
    broken.match.relationships = []
    with pytest.raises(QueryPlanError):
        plan_query(ValidatedQuery(broken, validated.var_owner, SCHEMA))

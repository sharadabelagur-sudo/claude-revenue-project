"""Spec 12 §7.2: compiler (FR-7)."""

import re

import pytest

from src.utils.graph_query import CompiledQuery, Filter, NodeRef, QueryAST, ReturnItem, compile_query, plan_query, validate_dsl
from src.utils.ontology import load_ontology_schema
from tests.graph_query_fakes import GOLDEN_CYPHER, GOLDEN_PARAMS, SENTINEL_V, dsl, flt, parsed, query, rel, ret

SCHEMA = load_ontology_schema()
WRITE_KEYWORDS = re.compile(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|CALL|LOAD|FOREACH|UNWIND)\b", re.IGNORECASE)


def compiled(data: dict) -> CompiledQuery:
    return compile_query(plan_query(validate_dsl(parsed(data), SCHEMA)))


SINGLE = query([("d", "Deal")], where=[flt("d", "status", "IN", ["Won", "Lost"])],
               returns=[ret("d", "n", None, "count")])
INCOMING = query([("d", "Deal"), ("a", "Account")], [rel("d", "TARGETS_ACCOUNT", "a")],
                 [flt("a", "account_id", "=", "ACC-1"), flt("d", "status", "=", "Won")],
                 [ret("d", "name", "name")])
CHAIN = query([("r", "RevenueRecord"), ("a", "Account"), ("i", "Industry")],
              [rel("r", "GENERATED_BY", "a"), rel("a", "BELONGS_TO_INDUSTRY", "i")],
              [flt("a", "account_id", "=", "ACC-1")],
              [ret("i", "industry", "name"), ret("r", "revenue", "amount", "sum")])
CHAIN3 = query([("r", "RevenueRecord"), ("a", "Account"), ("i", "Industry"), ("g", "Region")],
               [rel("r", "GENERATED_BY", "a"), rel("a", "BELONGS_TO_INDUSTRY", "i"), rel("a", "LOCATED_IN", "g")],
               [flt("a", "account_id", "=", "ACC-1")],
               [ret("g", "region", "name"), ret("r", "revenue", "amount", "sum")])
GOLDEN_CASES = [dsl(), SINGLE, INCOMING, CHAIN, CHAIN3]


def test_ut_gcmp_01_golden() -> None:
    result = compiled(dsl())
    assert result.cypher == GOLDEN_CYPHER
    assert result.params == GOLDEN_PARAMS
    assert result.columns == {"c0": "reason", "c1": "lost_deals", "c2": "lost_value"}


def test_ut_gcmp_02_single_node() -> None:
    result = compiled(SINGLE)
    assert result.cypher == "MATCH (n0:`Deal`) WHERE n0.`status` IN $p0 RETURN count(n0) AS c0 LIMIT $limit"
    assert result.params["p0"] == ["Won", "Lost"] and isinstance(result.params["p0"], list)


def test_ut_gcmp_03_incoming_direction() -> None:
    assert compiled(INCOMING).cypher == (
        "MATCH (n0:`Account`)<-[:`TARGETS_ACCOUNT`]-(n1:`Deal`) "
        "WHERE n0.`account_id` = $p0 AND n1.`status` = $p1 RETURN n1.`name` AS c0 LIMIT $limit")


def test_ut_gcmp_04_several_traversals() -> None:
    assert compiled(CHAIN).cypher == (
        "MATCH (n0:`Account`)<-[:`GENERATED_BY`]-(n1:`RevenueRecord`), (n0)-[:`BELONGS_TO_INDUSTRY`]->(n2:`Industry`) "
        "WHERE n0.`account_id` = $p0 RETURN n2.`name` AS c0, sum(n1.`amount`) AS c1 LIMIT $limit")
    assert compiled(CHAIN3).cypher.startswith(
        "MATCH (n0:`Account`)<-[:`GENERATED_BY`]-(n1:`RevenueRecord`), "
        "(n0)-[:`BELONGS_TO_INDUSTRY`]->(n2:`Industry`), (n0)-[:`LOCATED_IN`]->(n3:`Region`) ")
    cycle = compiled(query([("d", "Deal"), ("c", "Competitor")],
                           [rel("d", "COMPETED_AGAINST", "c"), rel("d", "LOST_TO", "c")]))
    assert cycle.cypher.startswith("MATCH (n0:`Deal`)-[:`COMPETED_AGAINST`]->(n1:`Competitor`), "
                                   "(n0)-[:`LOST_TO`]->(n1) ")


def test_ut_gcmp_05_anonymous_relationships() -> None:
    result = compiled(dsl(where=[flt("d", "status", "=", "Lost")]))
    assert "-[:`LOST_DUE_TO`]->" in result.cypher and "r0" not in result.cypher


def test_ut_gcmp_06_null_operators() -> None:
    result = compiled(query([("d", "Deal")], where=[flt("d", "close_date", "IS NULL"),
                                                    flt("d", "deal_type", "IS NOT NULL"),
                                                    flt("d", "status", "=", "Won")]))
    assert "n0.`close_date` IS NULL AND n0.`deal_type` IS NOT NULL AND n0.`status` = $p0" in result.cypher
    assert result.params == {"p0": "Won", "limit": 25}


@pytest.mark.parametrize("op", ["STARTS WITH", "CONTAINS"])
def test_ut_gcmp_07_string_operators(op: str) -> None:
    assert f"n0.`name` {op} $p0" in compiled(query([("d", "Deal")], where=[flt("d", "name", op, "Ac")])).cypher


def test_ut_gcmp_08_distinct() -> None:
    result = compiled(query([("d", "Deal")], returns=[ret("d", "status", "status")], distinct=True))
    assert "RETURN DISTINCT n0.`status` AS c0" in result.cypher
    assert "count(DISTINCT n0) AS c0" in compiled(query([("d", "Deal")],
                                                       returns=[ret("d", "n", None, "count", True)])).cypher


def test_ut_gcmp_09_order_by() -> None:
    result = compiled(query([("d", "Deal")], returns=[ret("d", "status", "status"), ret("d", "deals", None, "count")],
                            order_by=[{"alias": "deals", "direction": "DESC"}, {"alias": "status"}]))
    assert "ORDER BY c1 DESC, c0 ASC LIMIT $limit" in result.cypher
    assert "deals" not in result.cypher


@pytest.mark.parametrize("case", GOLDEN_CASES)
def test_ut_gcmp_10_always_limit(case: dict) -> None:
    result = compiled(case)
    assert result.cypher.endswith("LIMIT $limit")
    assert result.params["limit"] == case.get("limit", 25)


def test_ut_gcmp_11_no_value_interpolation() -> None:
    values = [SENTINEL_V, "x' OR 1=1 //", "}) DETACH DELETE n //"]
    result = compiled(query([("d", "Deal")], where=[flt("d", "name", "=", v) for v in values]
                            + [flt("d", "sales_cycle_days", "=", 42)]))
    for value in values:
        assert value not in result.cypher
    assert "42" not in result.cypher
    assert list(result.params.values())[:4] == [*values, 42]


def test_ut_gcmp_12_no_dsl_names_in_the_text() -> None:
    result = compiled(query([("deal", "Deal"), ("reason", "LossReason")], [rel("deal", "LOST_DUE_TO", "reason", "lost")],
                            [flt("lost", "is_primary", "=", True)],
                            [ret("reason", "lost_deals_sentinel", "name")]))
    for name in ("deal", "reason", "lost_deals_sentinel"):
        assert not re.search(rf"\b{name}\b", result.cypher)
    assert result.columns == {"c0": "lost_deals_sentinel"}


@pytest.mark.parametrize("case", GOLDEN_CASES)
def test_ut_gcmp_13_read_only(case: dict) -> None:
    assert not WRITE_KEYWORDS.search(compiled(case).cypher)


@pytest.mark.parametrize(("label", "prop"), [("Deal`) DETACH DELETE (x", "name"), ("Deal", "name;")])
def test_ut_gcmp_14_identifier_defence(label: str, prop: str) -> None:
    ast = QueryAST(NodeRef("d", label), (), (Filter("d", prop, "=", "x"),),
                   (ReturnItem("d", "name", None, False, "x"),), (), False, 5)
    with pytest.raises(ValueError):
        compile_query(ast)


def test_ut_gcmp_14_unknown_operator_or_variable() -> None:
    returns = (ReturnItem("d", "name", None, False, "x"),)
    with pytest.raises(ValueError):
        compile_query(QueryAST(NodeRef("d", "Deal"), (), (Filter("d", "name", "=~", "x"),), returns, (), False, 5))
    with pytest.raises(ValueError):
        compile_query(QueryAST(NodeRef("d", "Deal"), (), (Filter("z", "name", "=", "x"),), returns, (), False, 5))


def _bad_asts() -> list[QueryAST]:
    from src.utils.graph_query import OrderItem, Traversal
    ok_return = (ReturnItem("d", "name", None, False, "x"),)
    base = QueryAST(NodeRef("d", "Deal"), (), (), ok_return, (), False, 5)
    loss = NodeRef("r", "LossReason")
    return [
        base.__class__(base.anchor, (Traversal("d", None, "LOST_DUE_TO", loss, "up", True),), (), ok_return, (),
                       False, 5),                                                              # direction
        base.__class__(base.anchor, (), (), (ReturnItem("d", "name", "collect", False, "x"),), (), False, 5),
        base.__class__(base.anchor, (), (), (ReturnItem("d", None, None, False, "x"),), (), False, 5),  # whole node
        base.__class__(base.anchor, (), (), ok_return, (OrderItem("missing", "ASC"),), False, 5),
        base.__class__(base.anchor, (), (), ok_return, (OrderItem("x", "SIDEWAYS"),), False, 5),
        base.__class__(base.anchor, (), (), ok_return, (), False, "5"),                        # limit
    ]


@pytest.mark.parametrize("ast", _bad_asts())
def test_ut_gcmp_14_hand_built_ast_rejected(ast: QueryAST) -> None:
    with pytest.raises(ValueError):
        compile_query(ast)


def test_ut_gcmp_15_deterministic() -> None:
    ast = plan_query(validate_dsl(parsed(dsl()), SCHEMA))
    assert compile_query(ast) == compile_query(ast)

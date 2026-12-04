"""``KnowledgeGraphRepository`` against a real, dedicated test Neo4j (spec 09 §8).

Set ``NEO4J_TEST_URL`` / ``NEO4J_TEST_USERNAME`` / ``NEO4J_TEST_PASSWORD`` (never the app's ``NEO4J_URL``:
every test wipes the database). Skipped otherwise.
"""

from collections.abc import Iterator

import pytest

from src.db.neo4j_connection import Neo4jConnection
from src.repository.knowledge_graph import (
    GraphUnavailableError,
    KnowledgeGraphRepository,
    NodeWriteGroup,
    RelWriteGroup,
)
from tests.kg_fakes import neo4j_test_settings

NOW = "2026-11-27T10:00:00+00:00"
LATER = "2026-11-28T10:00:00+00:00"


def run(query: str, **params) -> list[dict]:
    with Neo4jConnection.get_driver().session(database=Neo4jConnection.get_database()) as session:
        return [record.data() for record in session.run(query, **params)]


@pytest.fixture
def repo() -> Iterator[KnowledgeGraphRepository]:
    settings = neo4j_test_settings()
    if settings is None:
        pytest.skip("NEO4J_TEST_URL/USERNAME/PASSWORD not set (or equal to NEO4J_URL)")
    Neo4jConnection.connect(*settings)
    try:
        Neo4jConnection.verify()
    except Exception as e:  # noqa: BLE001
        Neo4jConnection.close()
        pytest.skip(f"test Neo4j not reachable: {type(e).__name__}")
    run("MATCH (n) DETACH DELETE n")
    repository = KnowledgeGraphRepository(batch_size=2)  # small, so batching is exercised
    repository.ensure_constraints()
    yield repository
    run("MATCH (n) DETACH DELETE n")
    Neo4jConnection.close()


def accounts(*keys: str, document_id: str = "doc1", user_id: str = "u1", **props) -> NodeWriteGroup:
    return NodeWriteGroup("Account", "account_id", [
        {"key": key, "props": {"name": f"Name {key}", **props}, "document_id": document_id, "user_id": user_id}
        for key in keys
    ])


def deals(*keys: str, document_id: str = "doc1") -> NodeWriteGroup:
    return NodeWriteGroup("Deal", "deal_id", [
        {"key": key, "props": {"name": key, "status": "Open", "deal_value": 1.0, "created_date": "2026-01-01"},
         "document_id": document_id, "user_id": "u1"}
        for key in keys
    ])


def targets(*pairs: tuple[str, str], document_id: str = "doc1", **props) -> RelWriteGroup:
    return RelWriteGroup("Deal", "deal_id", "TARGETS_ACCOUNT", "Account", "account_id", [
        {"from_key": a, "to_key": b, "props": props, "document_id": document_id, "user_id": "u1"} for a, b in pairs
    ])


def test_ensure_constraints_is_idempotent(repo: KnowledgeGraphRepository) -> None:
    repo.ensure_constraints()
    names = {r["name"] for r in run("SHOW CONSTRAINTS YIELD name RETURN name")}
    assert {"deal_deal_id_unique", "account_account_id_unique", "quarter_quarter_id_unique"} <= names


def test_write_and_find_nodes(repo: KnowledgeGraphRepository) -> None:
    counters = repo.write_graph([accounts("A1", "A2", "A3")], [], now=NOW)
    assert counters.nodes_created == 3
    assert repo.find_existing_node_keys("Account", "account_id", ["A1", "A3", "nope", "A2", "x"]) == {"A1", "A2", "A3"}
    assert repo.find_existing_node_keys("Deal", "deal_id", ["A1"]) == set()
    a1 = run("MATCH (a:Account {account_id: 'A1'}) RETURN a")[0]["a"]
    assert a1 == {"account_id": "A1", "name": "Name A1", "source_document_ids": ["doc1"],
                  "source_user_ids": ["u1"], "kg_created_at": NOW, "kg_updated_at": NOW}


def test_merge_appends_provenance_without_duplicates(repo: KnowledgeGraphRepository) -> None:
    repo.write_graph([accounts("A1", tier="Key")], [], now=NOW)
    repo.write_graph([accounts("A1", document_id="doc2", user_id="u2", name="Renamed")], [], now=LATER)
    repo.write_graph([accounts("A1", document_id="doc2", user_id="u2", name="Renamed")], [], now=LATER)
    rows = run("MATCH (a:Account) RETURN a")
    assert len(rows) == 1
    a = rows[0]["a"]
    assert (a["name"], a["tier"]) == ("Renamed", "Key")  # incoming overwrites, absent keys are kept
    assert a["source_document_ids"] == ["doc1", "doc2"] and a["source_user_ids"] == ["u1", "u2"]
    assert (a["kg_created_at"], a["kg_updated_at"]) == (NOW, LATER)


def test_relationships_on_create_only(repo: KnowledgeGraphRepository) -> None:
    repo.write_graph([deals("D1", "D2"), accounts("A1")], [targets(("D1", "A1"), ("D2", "A1"))], now=NOW)
    assert repo.find_existing_relationships("Deal", "deal_id", "TARGETS_ACCOUNT", "Account", "account_id",
                                            [("D1", "A1"), ("D2", "A1"), ("D1", "A9")]) == {("D1", "A1"), ("D2", "A1")}
    counters = repo.write_graph([], [targets(("D1", "A1"), document_id="doc2", note="changed")], now=LATER)
    assert counters.relationships_created == 0
    rels = run("MATCH ()-[r:TARGETS_ACCOUNT]->() RETURN properties(r) AS r")
    assert len(rels) == 2
    assert all("note" not in r["r"] and r["r"]["source_document_ids"] == ["doc1"] for r in rels)


def test_relationship_without_endpoints_is_not_created(repo: KnowledgeGraphRepository) -> None:
    counters = repo.write_graph([], [targets(("ghost", "A1"))], now=NOW)
    assert counters.relationships_created == 0 and counters.nodes_created == 0


def test_one_transaction_per_write(repo: KnowledgeGraphRepository) -> None:
    bad = NodeWriteGroup("Deal", "deal_id", [{"key": "D9", "props": {"name": {"nested": "map"}},
                                               "document_id": "doc1", "user_id": "u1"}])
    with pytest.raises(Exception):  # noqa: B017 - the driver's type error for a map property
        repo.write_graph([accounts("A1", "A2", "A3"), bad], [], now=NOW)
    assert run("MATCH (n) RETURN count(n) AS c")[0]["c"] == 0  # the accounts were rolled back too


def test_uniqueness_constraint_holds_under_repeat(repo: KnowledgeGraphRepository) -> None:
    for _ in range(3):
        repo.write_graph([accounts("A1")], [], now=NOW)
    assert run("MATCH (a:Account {account_id: 'A1'}) RETURN count(a) AS c")[0]["c"] == 1


def test_unreachable_server_is_graph_unavailable() -> None:
    Neo4jConnection.connect("neo4j://127.0.0.1:1", "neo4j", "x", connection_timeout=1.0)
    try:
        with pytest.raises(GraphUnavailableError):
            KnowledgeGraphRepository().find_existing_node_keys("Account", "account_id", ["A1"])
        with pytest.raises(GraphUnavailableError):
            KnowledgeGraphRepository().write_graph([accounts("A1")], [], now=NOW)
    finally:
        Neo4jConnection.close()


# ----------------------------------------------------------------------------- run_query (spec 12 §7.3)


def _compiled(data: dict):
    from src.utils.graph_query import compile_query, plan_query, validate_dsl
    from src.utils.ontology import load_ontology_schema
    from tests.graph_query_fakes import parsed
    return compile_query(plan_query(validate_dsl(parsed(data), load_ontology_schema())))


def test_it_rq_01_real_round_trip(repo: KnowledgeGraphRepository) -> None:
    from tests.graph_query_fakes import dsl
    run("CREATE (:Deal {deal_id: 'D1', status: 'Lost', deal_value: 100.0}), "
        "(:Deal {deal_id: 'D2', status: 'Lost', deal_value: 50.0}), (:LossReason {reason_id: 'R1', name: 'Price'})")
    run("MATCH (d:Deal), (r:LossReason) CREATE (d)-[:LOST_DUE_TO {is_primary: true}]->(r)")
    query = _compiled(dsl())
    assert repo.run_query(query.cypher, query.params) == [{"c0": "Price", "c1": 2, "c2": 150.0}]


def test_it_rq_02_writes_refused(repo: KnowledgeGraphRepository) -> None:
    from neo4j.exceptions import ClientError
    with pytest.raises(ClientError):
        repo.run_query("CREATE (n:Deal {deal_id: 'x'}) RETURN n", {})
    assert run("MATCH (n) RETURN count(n) AS c")[0]["c"] == 0


def test_it_rq_03_parameters_are_values(repo: KnowledgeGraphRepository) -> None:
    from tests.graph_query_fakes import flt, query
    run("CREATE (:Deal {deal_id: 'D1', name: 'Acme'})")
    compiled = _compiled(query([("d", "Deal")], where=[flt("d", "name", "=", "x' OR 1=1 //")]))
    assert repo.run_query(compiled.cypher, compiled.params) == [{"c0": 0}]  # count over no rows
    compiled = _compiled(query([("d", "Deal")], where=[flt("d", "name", "=", "x' OR 1=1 //")],
                               returns=[{"var": "d", "property": "name", "alias": "n"}]))
    assert repo.run_query(compiled.cypher, compiled.params) == []


def test_it_rq_04_every_golden_query_runs(repo: KnowledgeGraphRepository) -> None:
    from tests.unit.test_graph_query_compiler import GOLDEN_CASES
    for case in GOLDEN_CASES:
        compiled = _compiled(case)
        assert isinstance(repo.run_query(compiled.cypher, compiled.params), list)

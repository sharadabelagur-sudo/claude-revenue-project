"""End-to-end tests for the knowledge-graph pipeline through ``POST /api/upload`` (spec 09 §7, §8).

Real test MongoDB, real in-memory Chroma, ``FakeEmbeddingClient`` and ``FakeLLMClient``. Tests marked with
the ``neo4j_test`` fixture write to a **dedicated** test Neo4j (``NEO4J_TEST_URL`` / ``_USERNAME`` /
``_PASSWORD``) and are skipped without one. AC-26 (real key + seeded Neo4j from the UI) is manual.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from src.api import upload as upload_api
from src.db.chroma_connection import ChromaDBConnection
from src.db.mongo_connection import MongoDBConnection
from src.db.neo4j_connection import Neo4jConnection
from src.repository.knowledge_graph import GraphUnavailableError, KnowledgeGraphRepository
from src.services import knowledge_graph as kg_module
from src.utils.embeddings import EmbeddingUnavailableError
from src.utils.llm import LLMClient, LLMUnavailableError
from src.utils.ontology import load_ontology_context
from tests.chunking_fakes import FakeEmbeddingClient
from tests.e2e.test_signup_api import _mongo_available
from tests.kg_fakes import FakeLLMClient, account, deal, deal_targets_account, graph_json, node, rel
from tests.upload_samples import csv_bytes, file_item, pdf_bytes, txt_bytes, xlsx_bytes

URL = "/api/upload"
SECRET = "KG-E2E-SENTINEL-6b2e"

pytestmark = pytest.mark.skipif(not _mongo_available(), reason="MongoDB test instance not reachable")


def post(client: TestClient, auth: dict, *items: dict):
    response = client.post(URL, json={"files": list(items)}, headers=auth)
    assert response.status_code == 200, response.text
    return response.json()["files"]


def cypher(query: str, **params) -> list[dict]:
    with Neo4jConnection.get_driver().session(database=Neo4jConnection.get_database()) as session:
        return [record.data() for record in session.run(query, **params)]


def counts() -> tuple[int, int]:
    nodes = cypher("MATCH (n) RETURN count(n) AS c")[0]["c"]
    relationships = cypher("MATCH ()-[r]->() RETURN count(r) AS c")[0]["c"]
    return nodes, relationships


def kg_of(entry: dict) -> dict:
    return entry["knowledge_graph"]


def pdf_item(text: str = "Acme signed the cloud migration deal D-1.", name: str = "proposal.pdf") -> dict:
    return file_item(name, pdf_bytes([text]), content_type="application/pdf")


def deals_csv(rows: int, name: str = "deals.csv") -> dict:
    return file_item(name, csv_bytes([[f"D-{i}", f"Deal {i}"] for i in range(1, rows + 1)],
                                     header=["deal_id", "name"]), content_type="text/csv")


@pytest.fixture
def dead_neo4j(client: TestClient):
    """Neo4j configured but unreachable (nothing listens on port 1)."""
    Neo4jConnection.connect("neo4j://127.0.0.1:1", "neo4j", "x", connection_timeout=1.0)
    yield
    Neo4jConnection.close()


# ----------------------------------------------------------------------------- happy path


def test_ac1_pdf_written_to_graph_with_provenance(client: TestClient, auth: dict, user_id: str, neo4j_test,
                                                  fake_llm: FakeLLMClient) -> None:
    fake_llm.default = deal_targets_account()
    entry = post(client, auth, pdf_item())[0]
    assert entry["parent_chunks"] >= 1 and entry["child_chunks"] >= 1  # vector path unchanged
    assert kg_of(entry) == {"status": "completed", "nodes_created": 2, "nodes_merged": 0,
                            "relationships_created": 1, "relationships_skipped": 0, "nodes_dropped": 0,
                            "relationships_dropped": 0}  # reason: null is dropped by exclude_none

    rows = cypher("MATCH (d:Deal)-[:TARGETS_ACCOUNT]->(a:Account) RETURN d, a")
    assert len(rows) == 1
    d, a = rows[0]["d"], rows[0]["a"]
    assert (d["deal_id"], d["status"], d["deal_value"], a["account_id"]) == ("D-1", "Open", 1000.0, "ACC-1")
    for item in (d, a):
        assert item["source_document_ids"] == [entry["id"]] and item["source_user_ids"] == [user_id]
        assert item["kg_created_at"] == item["kg_updated_at"]
    record = cypher("MATCH ()-[r:TARGETS_ACCOUNT]->() RETURN r.source_document_ids AS docs")[0]
    assert record["docs"] == [entry["id"]]


def test_ac2_prompt_combines_ontology_and_document(client: TestClient, auth: dict, neo4j_test,
                                                   fake_llm: FakeLLMClient) -> None:
    post(client, auth, pdf_item(f"Contract text {SECRET}"))
    (system, user), = fake_llm.calls
    assert load_ontology_context() in system and "# Allowed schema (strict)" in system
    assert "<document>" in user and SECRET in user and "proposal.pdf (pdf)" in user


def test_ac3_invalid_nodes_dropped_with_warning(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                               caplog: pytest.LogCaptureFixture) -> None:
    fake_llm.default = graph_json([node("c1", "Customer", name=SECRET), deal("d1", status=...),
                                   deal("d2", "D-2", status="Pending"), account()])
    with caplog.at_level(logging.WARNING):
        kg = kg_of(post(client, auth, pdf_item())[0])
    assert (kg["status"], kg["nodes_created"], kg["nodes_dropped"]) == ("completed", 1, 3)
    assert counts() == (1, 0)
    assert "unknown_label" in caplog.text and "missing_required" in caplog.text and "invalid_enum" in caplog.text
    assert SECRET not in caplog.text


def test_ac4_values_normalised(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    fake_llm.default = graph_json([deal(status="won", deal_value="1,200", close_date="2026/03/31")])
    post(client, auth, pdf_item())
    d = cypher("MATCH (d:Deal) RETURN d")[0]["d"]
    assert (d["status"], d["deal_value"], d["close_date"]) == ("Won", 1200.0, "2026-03-31")


def test_ac5_reversed_and_dangling_relationships_dropped(client: TestClient, auth: dict, neo4j_test,
                                                         fake_llm: FakeLLMClient) -> None:
    fake_llm.default = graph_json([deal(), account()], [rel("TARGETS_ACCOUNT", "a1", "d1"),
                                                         rel("TARGETS_ACCOUNT", "d1", "ghost")])
    kg = kg_of(post(client, auth, pdf_item())[0])
    assert (kg["relationships_created"], kg["relationships_dropped"]) == (0, 2)
    assert counts() == (2, 0)


def test_ac6_existing_node_merged(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    cypher("CREATE (:Account {account_id: 'ACC-1', name: 'Acme', tier: 'Key'})")
    fake_llm.default = graph_json([account(name="Acme Corp", is_active=True)])
    entry = post(client, auth, pdf_item())[0]
    assert (kg_of(entry)["nodes_merged"], kg_of(entry)["nodes_created"]) == (1, 0)
    rows = cypher("MATCH (a:Account {account_id: 'ACC-1'}) RETURN a")
    assert len(rows) == 1
    a = rows[0]["a"]
    assert (a["name"], a["tier"], a["is_active"]) == ("Acme Corp", "Key", True)
    assert a["source_document_ids"] == [entry["id"]]


def test_ac7_duplicate_relationship_skipped_unchanged(client: TestClient, auth: dict, neo4j_test,
                                                      fake_llm: FakeLLMClient) -> None:
    skill = node("k1", "Skill", skill_id="K-1", name="Kubernetes")
    fake_llm.default = graph_json([deal(), skill], [rel("REQUIRES_SKILL", "d1", "k1", required_headcount=3)])
    first = post(client, auth, pdf_item())[0]
    fake_llm.default = graph_json([deal(), skill], [rel("REQUIRES_SKILL", "d1", "k1", required_headcount=5)])
    second = kg_of(post(client, auth, pdf_item(name="v2.pdf"))[0])
    assert (second["relationships_created"], second["relationships_skipped"]) == (0, 1)
    r = cypher("MATCH ()-[r:REQUIRES_SKILL]->() RETURN properties(r) AS r")
    assert len(r) == 1 and r[0]["r"]["required_headcount"] == 3
    assert cypher("MATCH ()-[r:REQUIRES_SKILL]->() RETURN r.source_document_ids AS d")[0]["d"] == [first["id"]]


def test_ac8_same_file_twice_is_idempotent(client: TestClient, auth: dict, neo4j_test,
                                           fake_llm: FakeLLMClient) -> None:
    fake_llm.default = deal_targets_account()
    first = post(client, auth, deals_csv(3))[0]
    after_first = counts()
    second = post(client, auth, deals_csv(3))[0]
    kg = kg_of(second)
    assert (kg["nodes_created"], kg["nodes_merged"], kg["relationships_created"], kg["relationships_skipped"]) == \
        (0, 2, 0, 1)
    assert counts() == after_first == (2, 1)
    d = cypher("MATCH (d:Deal) RETURN d")[0]["d"]
    assert d["source_document_ids"] == [first["id"], second["id"]]
    assert len(d["source_user_ids"]) == 1  # same user, not duplicated


def test_ac9_derived_key(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    fake_llm.default = graph_json([account(account_id=None, name="Acme Corp.")])
    post(client, auth, pdf_item())
    assert cypher("MATCH (a:Account) RETURN a.account_id AS k") == [{"k": "account:acme-corp"}]


def test_ac10_one_bad_window_is_partial(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    fake_llm.handler = lambda _s, user: "not json" if "part 1 of" in user else graph_json([account()])
    kg = kg_of(post(client, auth, deals_csv(30))[0])  # 25 + 5 rows -> 2 windows
    assert len(fake_llm.calls) == 2
    assert (kg["status"], kg["reason"], kg["nodes_created"]) == ("partial", "llm_error", 1)


# ----------------------------------------------------------------------------- failure isolation


def test_ac11_llm_outage_does_not_fail_upload(client: TestClient, auth: dict, neo4j_test,
                                              fake_llm: FakeLLMClient) -> None:
    fake_llm.responses = [LLMUnavailableError("down")]
    entry = post(client, auth, pdf_item())[0]
    assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("failed", "llm_unavailable")
    assert entry["child_chunks"] >= 1
    assert MongoDBConnection.get_database()["parent_chunks"].count_documents({}) == entry["parent_chunks"]
    assert counts() == (0, 0)


def test_llm_client_import_error_does_not_fail_upload(client: TestClient, auth: dict, neo4j_test,
                                                     fake_llm: FakeLLMClient) -> None:
    """A native SDK dependency blocked by policy (ImportError) fails every KG window, never the upload."""
    def blocked(_system: str, _user: str) -> str:
        raise ImportError("DLL load failed while importing jiter", name="jiter")

    fake_llm.handler = blocked
    pdf, csv_ = post(client, auth, pdf_item(), deals_csv(3))
    for entry in (pdf, csv_):
        assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("failed", "llm_error")
    assert pdf["child_chunks"] >= 1
    assert MongoDBConnection.get_database()["documents"].count_documents({}) == 2
    assert counts() == (0, 0)


def test_embedding_rejected_writes_no_graph(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                            fake_embedder: FakeEmbeddingClient) -> None:
    """OpenAI rejects the embeddings call (401): the upload is a 500 and the extracted graph is never written."""
    from src.utils.embeddings import EmbeddingError
    fake_llm.default = deal_targets_account()
    fake_embedder.error = EmbeddingError("embedding request failed")
    response = client.post(URL, json={"files": [deals_csv(3, "a.csv"), pdf_item(), deals_csv(3, "b.csv")]},
                           headers=auth)
    assert response.status_code == 500
    assert MongoDBConnection.get_database()["documents"].count_documents({}) == 0
    fake_llm.wait_idle()
    assert counts() == (0, 0)


def test_ac12_write_failure_does_not_fail_upload(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    fake_llm.default = deal_targets_account()

    def down(*_a, **_k):
        raise GraphUnavailableError("down")

    monkeypatch.setattr(KnowledgeGraphRepository, "write_graph", down)
    pdf, csv_ = post(client, auth, pdf_item(), deals_csv(3))
    for entry in (pdf, csv_):
        assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("failed", "graph_unavailable")
    assert pdf["child_chunks"] >= 1
    assert MongoDBConnection.get_database()["documents"].count_documents({}) == 2


def test_ac12_unreachable_neo4j_end_to_end(client: TestClient, auth: dict, dead_neo4j, fake_llm: FakeLLMClient) -> None:
    import time
    fake_llm.default = deal_targets_account()
    started = time.monotonic()
    pdf, csv_ = post(client, auth, pdf_item(), deals_csv(3))
    assert time.monotonic() - started < 15  # bounded driver retries, and the second file is not retried
    for entry in (pdf, csv_):
        assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("failed", "graph_unavailable")
    assert pdf["child_chunks"] >= 1


def test_ac13_failed_upload_writes_no_graph(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                            fake_embedder: FakeEmbeddingClient) -> None:
    fake_llm.default = deal_targets_account()
    fake_embedder.error = EmbeddingUnavailableError("down")
    response = client.post(URL, json={"files": [pdf_item(), deals_csv(3)]}, headers=auth)
    assert response.status_code == 503
    assert MongoDBConnection.get_database()["documents"].count_documents({}) == 0
    assert counts() == (0, 0)


def test_ac15_timeout_still_uploads(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kg_module, "KG_TIMEOUT_SECONDS", 0.2)
    fake_llm.delay = 1.0
    kg = kg_of(post(client, auth, pdf_item())[0])
    assert (kg["status"], kg["reason"]) == ("failed", "timeout")
    fake_llm.wait_idle()
    assert counts() == (0, 0)  # the abandoned call finished later and still wrote nothing


# ----------------------------------------------------------------------------- tables: KG only


def test_ac16_csv_goes_to_kg_only(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                  fake_embedder: FakeEmbeddingClient) -> None:
    entry = post(client, auth, deals_csv(54))[0]
    assert "row_chunks" not in entry and "parent_chunks" not in entry
    assert fake_embedder.calls == []
    assert "row_chunks" not in {c.name for c in ChromaDBConnection._client.list_collections()}
    assert len(fake_llm.calls) == 3
    windows = sorted(user.split("<document>\n")[1] for user in fake_llm.users)
    assert [w.splitlines()[0] for w in windows] == ["File: deals.csv | Rows 1-25", "File: deals.csv | Rows 26-50",
                                                    "File: deals.csv | Rows 51-54"]
    assert "Row 1: deal_id: D-1 | name: Deal 1" in windows[0]
    assert kg_of(entry)["status"] == "completed"


def test_xlsx_windows_per_sheet(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    data = xlsx_bytes({"Pipeline": [["deal_id", "name"], ["D-1", "A"], ["D-2", "B"]], "Notes": [["note"], ["x"]]})
    post(client, auth, file_item("q3.xlsx", data))
    headers = sorted(user.split("<document>\n")[1].splitlines()[0] for user in fake_llm.users)
    assert headers == ["File: q3.xlsx | Sheet: Notes | Rows 1-1", "File: q3.xlsx | Sheet: Pipeline | Rows 1-2"]


def test_ac17_truncated(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kg_module, "KG_MAX_WINDOWS_PER_FILE", 1)
    kg = kg_of(post(client, auth, deals_csv(54))[0])
    assert len(fake_llm.calls) == 1
    assert (kg["status"], kg["reason"]) == ("partial", "truncated")


# ----------------------------------------------------------------------------- configuration


def test_ac18_not_configured(client: TestClient, auth: dict, fake_llm: FakeLLMClient) -> None:
    pdf, csv_ = post(client, auth, pdf_item(), deals_csv(3))
    for entry in (pdf, csv_):
        assert kg_of(entry) == {**kg_of(entry), "status": "skipped", "reason": "not_configured"}
    assert fake_llm.calls == []
    assert pdf["child_chunks"] >= 1


def test_ac19_disabled(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KG_ENABLED", "false")
    entry = post(client, auth, pdf_item())[0]
    assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("skipped", "disabled")
    assert fake_llm.calls == []


def test_ac20_missing_key_fails_kg_not_upload(client: TestClient, auth: dict, dead_neo4j,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload_api._service._kg, "_llm", LLMClient())
    monkeypatch.delenv("OPENAI_API_KEY")
    entry = post(client, auth, deals_csv(3))[0]
    assert (kg_of(entry)["status"], kg_of(entry)["reason"]) == ("failed", "llm_error")


# ----------------------------------------------------------------------------- security


def test_ac21_injection_attempts_change_nothing(client: TestClient, auth: dict, neo4j_test,
                                                fake_llm: FakeLLMClient) -> None:
    cypher("CREATE (:Account {account_id: 'KEEP', name: 'Keep me'})")
    fake_llm.default = graph_json(
        [node("x", "Deal` {x:1}) DETACH DELETE n //", name="x"), account(**{"name}) DETACH DELETE n //": "v"}),
         account("a2", "ACC-2", name="'}) MATCH (n) DETACH DELETE n //")],
        [{"type": "TARGETS_ACCOUNT`]->() DETACH DELETE n //", "from": {"ref": "x"}, "to": {"ref": "a1"}}])
    kg = kg_of(post(client, auth, pdf_item())[0])
    assert kg["status"] == "completed" and kg["nodes_created"] == 2
    names = {r["name"] for r in cypher("MATCH (a:Account) RETURN a.name AS name")}
    assert names == {"Keep me", "Acme", "'}) MATCH (n) DETACH DELETE n //"}  # stored as a plain value
    labels = {label for r in cypher("MATCH (n) RETURN labels(n) AS l") for label in r["l"]}
    assert labels == {"Account"}


def test_ac22_forged_provenance_dropped(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    fake_llm.default = graph_json([account(source_document_ids=["forged"], source_user_ids=["mallory"])])
    entry = post(client, auth, pdf_item())[0]
    a = cypher("MATCH (a:Account) RETURN a")[0]["a"]
    assert a["source_document_ids"] == [entry["id"]] and "mallory" not in a["source_user_ids"]


def test_ac23_txt_unchanged(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient) -> None:
    entry = post(client, auth, file_item("n.txt", txt_bytes()))[0]
    assert "knowledge_graph" not in entry and fake_llm.calls == []


def test_ac24_nothing_sensitive_logged_or_returned(client: TestClient, auth: dict, neo4j_test,
                                                   fake_llm: FakeLLMClient, caplog: pytest.LogCaptureFixture) -> None:
    fake_llm.default = graph_json([account(account_id=f"ACC-{SECRET}", name=SECRET), node("x", "Customer", name=SECRET)])
    with caplog.at_level(logging.DEBUG):
        response = client.post(URL, json={"files": [pdf_item(f"Body {SECRET}"),
                                                    file_item("t.csv", csv_bytes([[SECRET, "x"]], header=["a", "b"]))]},
                               headers=auth)
    assert response.status_code == 200
    assert SECRET not in response.text and SECRET not in caplog.text
    assert "test-openai-key-not-real" not in caplog.text


def test_long_pdf_uses_several_windows(client: TestClient, auth: dict, neo4j_test, fake_llm: FakeLLMClient,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.test_chunking_api import long_pdf
    monkeypatch.setattr(kg_module, "KG_WINDOW_TOKENS", 200)
    fake_llm.default = graph_json([account()])
    kg = kg_of(post(client, auth, file_item("long.pdf", long_pdf()))[0])
    assert len(fake_llm.calls) > 1
    assert kg["nodes_created"] == 1  # the same Account from every window is merged into one node
    assert counts() == (1, 0)

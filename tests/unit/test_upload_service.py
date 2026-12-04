"""Unit tests for UploadService (spec 06 §7). ``UploadRepository`` is a ``MagicMock``."""

import logging
import time
from unittest.mock import MagicMock

import pytest
from pymongo.errors import BulkWriteError, DocumentTooLarge, PyMongoError

from frontend.services import upload_files as frontend_limits
from src.schemas.upload import UploadRequest
from src.services import upload as upload_module
from src.services.upload import (
    MAX_FILE_SIZE_BYTES,
    MAX_FILES,
    MAX_TOTAL_SIZE_BYTES,
    MSG_TOO_LARGE,
    UploadService,
)
from src.utils.exception import AppException
from tests.chunking_fakes import FakeEmbeddingClient
from tests.kg_fakes import FakeLLMClient, account, deal_targets_account, graph_json
from tests.upload_samples import (
    SENTINEL,
    csv_bytes,
    file_item,
    numbered_rows,
    pdf_bytes,
    png_bytes,
    txt_bytes,
    xls_bytes,
    xlsx_bytes,
)

USER_ID = "665f00000000000000000001"
SERVER_ERROR = "Something went wrong. Please try again later."


@pytest.fixture
def service() -> UploadService:
    svc = UploadService()
    svc._repo = MagicMock()
    svc._repo.insert_many.side_effect = lambda docs: [f"id{i}" for i in range(len(docs))]
    # Spec 07: real chunk planning, fake embeddings, mocked parent/child stores.
    svc._chunking._embedder = FakeEmbeddingClient()
    svc._chunking._repo = MagicMock()
    svc._chunking._repo.insert_many.side_effect = lambda docs: [f"p{i}" for i in range(len(docs))]
    svc._chunking._vectors = MagicMock()
    # Spec 09 FR-12: Neo4j "not configured" by default, so the KG step is skipped; KG tests switch it on.
    svc._kg._repo = MagicMock()
    svc._kg._repo.is_available.return_value = False
    svc._kg._repo.find_existing_node_keys.return_value = set()
    svc._kg._repo.find_existing_relationships.return_value = set()
    svc._kg._llm = FakeLLMClient()
    return svc


@pytest.fixture
def kg_on(service: UploadService) -> UploadService:
    service._kg._repo.is_available.return_value = True
    return service


def request(*items: dict) -> UploadRequest:
    return UploadRequest.model_validate({"files": list(items)})


def all_five() -> list[dict]:
    return [
        file_item("report.pdf", pdf_bytes(), content_type="application/pdf"),
        file_item("leads.csv", csv_bytes(), content_type="text/csv"),
        file_item("sales.xlsx", xlsx_bytes()),
        file_item("legacy.xls", xls_bytes()),
        file_item("notes.txt", txt_bytes(), content_type="text/plain"),
    ]


def raises(status: int, call, match: str | None = None) -> AppException:
    with pytest.raises(AppException) as info:
        call()
    assert info.value.status_code == status
    if match:
        assert match in info.value.message
    return info.value


# ----------------------------------------------------------------------------- happy path


def test_all_types_in_order(service: UploadService) -> None:
    items = all_five()
    result = service.upload_files(request(*items), USER_ID)

    assert result["success"] is True
    assert result["message"] == "5 files uploaded"
    assert [f["filename"] for f in result["files"]] == [i["filename"] for i in items]
    assert [f["file_type"] for f in result["files"]] == ["pdf", "csv", "xlsx", "xls", "txt"]
    assert [f["id"] for f in result["files"]] == ["id0", "id1", "id2", "id3", "id4"]

    pdf, csv_, xlsx, xls, txt = result["files"]
    assert pdf["pages"] == 2 and pdf["sheets"] is None and pdf["rows"] is None
    assert csv_["rows"] == 3 and csv_["sheets"] is None
    assert xlsx["sheets"] == 2 and xlsx["rows"] == 3
    assert xls["sheets"] == 2 and xls["rows"] == 4
    assert txt["pages"] is None and txt["rows"] is None and txt["characters"] > 0


def test_single_file_message(service: UploadService) -> None:
    assert service.upload_files(request(file_item("a.txt", b"hi")), USER_ID)["message"] == "1 file uploaded"


def test_insert_many_called_once_with_owner_batch_and_no_base64(service: UploadService) -> None:
    items = all_five()
    service.upload_files(request(*items), USER_ID)

    service._repo.insert_many.assert_called_once()
    documents = service._repo.insert_many.call_args.args[0]
    assert len(documents) == 5
    assert {d["user_id"] for d in documents} == {USER_ID}
    assert len({d["batch_id"] for d in documents}) == 1
    for document, item in zip(documents, items, strict=True):
        assert "content" not in document
        assert item["content"][:64] not in repr(document)
        assert len(document["sha256"]) == 64
        assert document["size"] == item["size"]
    assert [p.strip() for p in documents[0]["pages"]][1] == "Page two text"
    assert "sheets" not in documents[0] and "pages" not in documents[1]
    assert documents[1]["sheets"][0]["columns"] == ["name", "email", "score"]


def test_files_processed_sequentially(service: UploadService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="src.services.upload"):
        service.upload_files(request(*all_five()), USER_ID)
    processed = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Processed file")]
    assert [m.split(":")[0] for m in processed] == [f"Processed file {i}/5" for i in range(1, 6)]


def test_scanned_pdf_accepted_with_warning(service: UploadService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result = service.upload_files(request(file_item("scan.pdf", pdf_bytes(["", ""]))), USER_ID)
    assert result["files"][0]["characters"] == 0
    assert any("no extractable text" in r.getMessage() for r in caplog.records)


def test_content_type_mismatch_is_only_logged(service: UploadService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        service.upload_files(request(file_item("a.txt", b"hi", content_type="application/pdf")), USER_ID)
    assert any("Content type does not match" in r.getMessage() for r in caplog.records)


# ----------------------------------------------------------------------------- 400 / 413 / 415


@pytest.mark.parametrize("content", ["@@@@", "data:text/plain;base64,aGk="])
def test_invalid_base64_is_400(service: UploadService, content: str) -> None:
    item = {"filename": "a.txt", "content_type": "", "size": 2, "content": content}
    raises(400, lambda: service.upload_files(request(item), USER_ID), '"a.txt" could not be processed: invalid Base64')
    service._repo.insert_many.assert_not_called()


def test_size_mismatch_is_400(service: UploadService) -> None:
    raises(400, lambda: service.upload_files(request(file_item("a.txt", b"hello", size=4)), USER_ID),
           "decoded size does not match the declared size")


def test_empty_decoded_is_400(service: UploadService) -> None:
    item = {"filename": "a.txt", "content_type": "", "size": 1, "content": "===="}
    raises(400, lambda: service.upload_files(request(item), USER_ID))


@pytest.mark.parametrize("name", ["notes.docx", "image.png", "README", "archive.pdf.exe"])
def test_unsupported_extension_is_415(service: UploadService, name: str) -> None:
    error = raises(415, lambda: service.upload_files(request(file_item(name, b"x")), USER_ID))
    assert error.message == f'"{name}" is not a supported file type. Allowed: PDF, CSV, XLS, XLSX, TXT.'


def test_extension_check_runs_before_decoding(service: UploadService) -> None:
    bad_base64 = {"filename": "a.txt", "content_type": "", "size": 2, "content": "@@@@"}
    raises(415, lambda: service.upload_files(request(bad_base64, file_item("b.docx", b"x")), USER_ID))


def test_uppercase_extension_is_allowed(service: UploadService) -> None:
    assert service.upload_files(request(file_item("NOTES.TXT", b"hi")), USER_ID)["files"][0]["file_type"] == "txt"


def test_duplicate_name_is_400(service: UploadService) -> None:
    raises(400, lambda: service.upload_files(request(file_item("a.txt", b"1"), file_item("a.txt", b"2")), USER_ID),
           "duplicate file name")


def test_names_differing_in_case_are_not_duplicates(service: UploadService) -> None:
    service.upload_files(request(file_item("a.txt", b"1"), file_item("A.txt", b"2")), USER_ID)


def test_total_size_is_413(service: UploadService) -> None:
    item = {"filename": "", "content_type": "", "size": MAX_FILE_SIZE_BYTES, "content": "aGk="}
    items = [{**item, "filename": f"f{i}.txt"} for i in range(3)]  # 30 MB declared
    error = raises(413, lambda: service.upload_files(request(*items), USER_ID))
    assert error.message == MSG_TOO_LARGE


def test_magic_bytes_mismatch_is_400(service: UploadService) -> None:
    raises(400, lambda: service.upload_files(request(file_item("fake.pdf", png_bytes())), USER_ID),
           "content does not match the .pdf file type")


def test_password_pdf_is_400(service: UploadService) -> None:
    raises(400, lambda: service.upload_files(request(file_item("p.pdf", pdf_bytes(password="x"))), USER_ID),
           "password-protected")


def test_corrupt_second_file_stores_nothing(service: UploadService) -> None:
    data = xlsx_bytes()
    items = [file_item("a.txt", b"ok"), file_item("b.xlsx", data[: len(data) // 2]), file_item("c.csv", csv_bytes())]
    raises(400, lambda: service.upload_files(request(*items), USER_ID), '"b.xlsx" could not be processed')
    service._repo.insert_many.assert_not_called()


def test_extraction_limit_is_413(service: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.utils import file_extractors
    monkeypatch.setattr(file_extractors, "MAX_CELLS", 3)
    raises(413, lambda: service.upload_files(request(file_item("a.csv", csv_bytes())), USER_ID))


def test_long_name_shortened_in_message(service: UploadService) -> None:
    name = "n" * 200 + ".pdf"
    error = raises(400, lambda: service.upload_files(request(file_item(name, png_bytes())), USER_ID))
    assert name not in error.message
    assert '"' + "n" * 79 + '…"' in error.message


# ----------------------------------------------------------------------------- 500 and DB


def test_unexpected_extractor_error_is_500(service: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError(f"library detail {SENTINEL}")

    monkeypatch.setattr(upload_module, "extract", boom)
    error = raises(500, lambda: service.upload_files(request(file_item("a.txt", b"hi")), USER_ID))
    assert error.message == SERVER_ERROR
    service._repo.insert_many.assert_not_called()


@pytest.mark.parametrize("exc", [PyMongoError("down"), BulkWriteError({"writeErrors": []})])
def test_db_error_is_500_and_batch_cleaned_up(service: UploadService, exc: Exception) -> None:
    service._repo.insert_many.side_effect = exc
    error = raises(500, lambda: service.upload_files(request(file_item("a.txt", b"hi")), USER_ID))
    assert error.message == SERVER_ERROR
    batch_id = service._repo.insert_many.call_args.args[0][0]["batch_id"]
    service._repo.delete_by_batch_id.assert_called_once_with(batch_id)


def test_document_too_large_is_413(service: UploadService) -> None:
    service._repo.insert_many.side_effect = DocumentTooLarge("too big")
    raises(413, lambda: service.upload_files(request(file_item("a.txt", b"hi")), USER_ID), MSG_TOO_LARGE)
    service._repo.delete_by_batch_id.assert_called_once()


def test_cleanup_failure_still_returns_500(service: UploadService) -> None:
    service._repo.insert_many.side_effect = PyMongoError("down")
    service._repo.delete_by_batch_id.side_effect = PyMongoError("still down")
    raises(500, lambda: service.upload_files(request(file_item("a.txt", b"hi")), USER_ID))


def test_content_never_logged(service: UploadService, caplog: pytest.LogCaptureFixture,
                              monkeypatch: pytest.MonkeyPatch) -> None:
    items = all_five()
    with caplog.at_level(logging.DEBUG):
        service.upload_files(request(*items), USER_ID)
        raises(400, lambda: service.upload_files(request(file_item("x.pdf", png_bytes())), USER_ID))
        monkeypatch.setattr(upload_module, "extract", lambda *a: (_ for _ in ()).throw(RuntimeError(SENTINEL)))
        raises(500, lambda: service.upload_files(request(file_item("a.txt", b"hi")), USER_ID))
    assert SENTINEL not in caplog.text
    for item in items:
        assert item["content"][:64] not in caplog.text


# ----------------------------------------------------------------------------- chunking (spec 07)


def long_pdf_item(name: str = "long.pdf", seed: int = 0) -> dict:
    from tests.chunking_fakes import long_text
    pages = [long_text(25, seed=seed + i).replace("\n\n", " ") for i in range(3)]
    return file_item(name, multiline_pdf(pages), content_type="application/pdf")


def multiline_pdf(pages: list[str]) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(36, 36, 576, 806), text, fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


def test_pdf_is_chunked_and_counts_returned(service: UploadService) -> None:
    result = service.upload_files(request(long_pdf_item(), file_item("leads.csv", csv_bytes())), USER_ID)
    pdf, csv_ = result["files"]
    parents = service._chunking._repo.insert_many.call_args.args[0]
    ids = service._chunking._vectors.add.call_args.args[0]
    assert pdf["parent_chunks"] == len(parents) >= 1
    assert pdf["child_chunks"] == len(ids) >= len(parents)
    assert {p["document_id"] for p in parents} == {"id0"}
    assert {p["user_id"] for p in parents} == {USER_ID}
    batch_id = service._repo.insert_many.call_args.args[0][0]["batch_id"]
    assert {p["batch_id"] for p in parents} == {batch_id}
    assert csv_["parent_chunks"] is None and csv_["child_chunks"] is None
    assert "row_chunks" not in csv_ and "row_chunks" not in pdf  # spec 09: removed
    assert pdf["knowledge_graph"]["status"] == csv_["knowledge_graph"]["status"] == "skipped"


def test_pipeline_order(service: UploadService) -> None:
    events = []
    chunking = service._chunking
    for name in ("plan", "check_limit", "embed", "store"):
        original = getattr(chunking, name)
        setattr(chunking, name, lambda *a, _n=name, _o=original, **k: (events.append(_n), _o(*a, **k))[1])
    insert = service._repo.insert_many.side_effect
    service._repo.insert_many.side_effect = lambda docs: (events.append("insert_documents"), insert(docs))[1]

    service.upload_files(request(long_pdf_item()), USER_ID)
    assert events == ["plan", "check_limit", "embed", "insert_documents", "store"]


def test_txt_uploads_do_not_touch_chunking(service: UploadService) -> None:
    fake_embedder = service._chunking._embedder
    service._chunking = MagicMock(wraps=service._chunking)
    result = service.upload_files(request(file_item("a.txt", b"hi")), USER_ID)
    for name in ("plan", "store"):
        getattr(service._chunking, name).assert_not_called()
    assert fake_embedder.calls == []
    assert result["files"][0]["knowledge_graph"] is None and result["files"][0]["parent_chunks"] is None


# ----------------------------------------------------------------------------- tables (spec 09: KG only)


@pytest.mark.parametrize(("item", "file_type"), [
    (lambda: file_item("leads.csv", csv_bytes(numbered_rows(25))), "csv"),
    (lambda: file_item("q3.xlsx", xlsx_bytes({"A": [["x"]] + [[i] for i in range(12)], "B": [["y"], [1]]})), "xlsx"),
    (lambda: file_item("legacy.xls", xls_bytes()), "xls"),
])
def test_tables_are_not_vector_chunked(kg_on: UploadService, item, file_type: str) -> None:  # AC-16
    service = kg_on
    chunking = service._chunking
    service._chunking = MagicMock(wraps=chunking)
    result = service.upload_files(request(item()), USER_ID)

    entry = result["files"][0]
    assert entry["file_type"] == file_type
    assert entry["parent_chunks"] is None and entry["child_chunks"] is None and "row_chunks" not in entry
    service._chunking.plan.assert_not_called()
    service._chunking.store.assert_not_called()
    assert chunking._embedder.calls == []
    assert entry["knowledge_graph"]["status"] == "completed"
    assert service._kg._llm.calls and all(f"({file_type})" in user for user in service._kg._llm.users)


def test_tables_skip_kg_when_not_configured(service: UploadService) -> None:  # AC-18
    result = service.upload_files(request(file_item("a.csv", csv_bytes()), file_item("b.xlsx", xlsx_bytes())), USER_ID)
    for entry in result["files"]:
        assert entry["knowledge_graph"]["status"] == "skipped"
        assert entry["knowledge_graph"]["reason"] == "not_configured"
    assert service._kg._llm.calls == []


def test_header_only_csv_is_skipped_no_text(kg_on: UploadService) -> None:
    result = kg_on.upload_files(request(file_item("h.csv", csv_bytes([]))), USER_ID)
    assert result["files"][0]["knowledge_graph"]["reason"] == "no_text"
    assert kg_on._kg._llm.calls == []


def test_txt_is_never_sent_to_the_kg(kg_on: UploadService) -> None:  # AC-23
    result = kg_on.upload_files(request(file_item("a.txt", b"hello")), USER_ID)
    assert result["files"][0]["knowledge_graph"] is None
    assert kg_on._kg._llm.calls == []


def test_kg_disabled(kg_on: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:  # AC-19
    monkeypatch.setenv("KG_ENABLED", "false")
    result = kg_on.upload_files(request(long_pdf_item()), USER_ID)
    kg = result["files"][0]["knowledge_graph"]
    assert (kg["status"], kg["reason"]) == ("skipped", "disabled")
    assert result["files"][0]["child_chunks"] >= 1
    assert kg_on._kg._llm.calls == []


# ----------------------------------------------------------------------------- KG orchestration (spec 09 FR-6)


def test_kg_extraction_starts_before_embedding(kg_on: UploadService) -> None:  # AC-14
    service = kg_on
    events: list[str] = []
    service._kg._llm.handler = lambda _s, _u: (events.append("llm"), graph_json())[1]
    original_embed = service._chunking.embed

    def slow_embed(plans):
        assert service._kg._llm.started.wait(5), "KG extraction did not start while the vector path ran"
        events.append("embed")
        return original_embed(plans)

    service._chunking.embed = slow_embed
    write = service._kg.write
    service._kg.write = lambda *a, **k: (events.append("write"), write(*a, **k))[1]
    service.upload_files(request(long_pdf_item()), USER_ID)
    assert events.index("llm") < events.index("embed") < events.index("write")


def test_kg_runs_in_parallel_with_vector_path(kg_on: UploadService) -> None:  # AC-14
    service = kg_on
    service._kg._llm.delay = 0.4
    original_embed = service._chunking.embed

    def slow_embed(plans):
        time.sleep(0.4)
        return original_embed(plans)

    service._chunking.embed = slow_embed
    started = time.monotonic()
    service.upload_files(request(long_pdf_item()), USER_ID)
    assert time.monotonic() - started < 0.75  # sequential would be >= 0.8 s


def test_vector_path_failure_never_writes_the_graph(kg_on: UploadService) -> None:  # AC-13
    from src.utils.embeddings import EmbeddingUnavailableError
    kg_on._kg._llm.default = deal_targets_account()
    kg_on._chunking._embedder.error = EmbeddingUnavailableError("down")
    raises(503, lambda: kg_on.upload_files(request(long_pdf_item()), USER_ID))
    kg_on._kg._repo.write_graph.assert_not_called()
    kg_on._kg._repo.find_existing_node_keys.assert_not_called()


def test_documents_insert_failure_never_writes_the_graph(kg_on: UploadService) -> None:
    kg_on._kg._llm.default = deal_targets_account()
    kg_on._repo.insert_many.side_effect = PyMongoError("down")
    raises(500, lambda: kg_on.upload_files(request(file_item("a.csv", csv_bytes())), USER_ID))
    kg_on._kg._repo.write_graph.assert_not_called()


@pytest.mark.parametrize("failure", ["llm", "graph"])
def test_kg_failure_does_not_fail_the_upload(kg_on: UploadService, failure: str) -> None:  # AC-11, AC-12
    from src.repository.knowledge_graph import GraphUnavailableError
    from src.utils.llm import LLMUnavailableError
    if failure == "llm":
        kg_on._kg._llm.default = None
        kg_on._kg._llm.handler = lambda *_: (_ for _ in ()).throw(LLMUnavailableError("down"))
    else:
        kg_on._kg._llm.default = deal_targets_account()
        kg_on._kg._repo.write_graph.side_effect = GraphUnavailableError("down")
    result = kg_on.upload_files(request(long_pdf_item(), file_item("a.csv", csv_bytes())), USER_ID)
    pdf, csv_ = result["files"]
    expected = "llm_unavailable" if failure == "llm" else "graph_unavailable"
    assert pdf["knowledge_graph"]["status"] == csv_["knowledge_graph"]["status"] == "failed"
    assert pdf["knowledge_graph"]["reason"] == csv_["knowledge_graph"]["reason"] == expected
    assert pdf["child_chunks"] >= 1
    kg_on._repo.delete_by_batch_id.assert_not_called()
    kg_on._chunking._vectors.delete_by_batch_id.assert_not_called()


def test_graph_unavailable_short_circuits_remaining_files(kg_on: UploadService) -> None:
    from src.repository.knowledge_graph import GraphUnavailableError
    kg_on._kg._llm.default = graph_json([account()])
    kg_on._kg._repo.find_existing_node_keys.side_effect = GraphUnavailableError("down")
    result = kg_on.upload_files(request(*(file_item(f"{n}.csv", csv_bytes()) for n in "abc")), USER_ID)
    assert [f["knowledge_graph"]["reason"] for f in result["files"]] == ["graph_unavailable"] * 3
    assert kg_on._kg._repo.find_existing_node_keys.call_count == 1


def test_kg_crash_in_extraction_thread_is_contained(kg_on: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kg_on._kg, "extract", MagicMock(side_effect=RuntimeError("bug")))
    result = kg_on.upload_files(request(file_item("a.csv", csv_bytes())), USER_ID)
    assert result["files"][0]["knowledge_graph"] == {**result["files"][0]["knowledge_graph"],
                                                     "status": "failed", "reason": "llm_error"}


def test_kg_writes_in_request_order_with_own_document_ids(kg_on: UploadService) -> None:
    kg_on._kg._llm.default = graph_json([account()])
    calls = []
    original = kg_on._kg.write
    kg_on._kg.write = lambda extraction, **k: (calls.append((extraction.index, k["document_id"])),
                                               original(extraction, **k))[1]
    items = [file_item("a.csv", csv_bytes()), file_item("n.txt", b"x"), long_pdf_item(), file_item("b.xls", xls_bytes())]
    kg_on.upload_files(request(*items), USER_ID)
    assert calls == [(0, "id0"), (2, "id2"), (3, "id3")]
    for call in kg_on._kg._repo.write_graph.call_args_list:
        rows = [row for group in call.args[0] for row in group.rows]
        assert {row["user_id"] for row in rows} == {USER_ID}


def test_kg_counts_in_response(kg_on: UploadService) -> None:  # AC-1 at service level
    kg_on._kg._llm.default = deal_targets_account()
    result = kg_on.upload_files(request(file_item("a.csv", csv_bytes())), USER_ID)
    assert result["files"][0]["knowledge_graph"] == {
        "status": "completed", "reason": None, "nodes_created": 2, "nodes_merged": 0, "relationships_created": 1,
        "relationships_skipped": 0, "nodes_dropped": 0, "relationships_dropped": 0}


def test_kg_wait_is_bounded(kg_on: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:  # AC-15
    from src.services import knowledge_graph as kg_module
    monkeypatch.setattr(kg_module, "KG_TIMEOUT_SECONDS", 0.2)
    kg_on._kg._llm.delay = 2.0
    started = time.monotonic()
    result = kg_on.upload_files(request(file_item("a.csv", csv_bytes())), USER_ID)
    assert time.monotonic() - started < 1.5
    assert (result["files"][0]["knowledge_graph"]["status"], result["files"][0]["knowledge_graph"]["reason"]) == \
        ("failed", "timeout")
    kg_on._kg._llm.wait_idle()
    kg_on._kg._repo.write_graph.assert_not_called()


def test_cell_values_never_logged(service: UploadService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        service.upload_files(request(file_item("a.csv", csv_bytes()), file_item("s.xlsx", xlsx_bytes())), USER_ID)
    assert SENTINEL not in caplog.text
    assert "ada@example.com" not in caplog.text


def test_scanned_pdf_has_zero_chunks(service: UploadService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result = service.upload_files(request(file_item("scan.pdf", pdf_bytes(["", ""]))), USER_ID)
    assert (result["files"][0]["parent_chunks"], result["files"][0]["child_chunks"]) == (0, 0)
    assert any("no text to chunk" in r.getMessage() for r in caplog.records)
    service._chunking._repo.insert_many.assert_not_called()
    assert service._chunking._embedder.calls == []


def test_child_limit_is_413_before_embedding(service: UploadService, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services import chunking
    monkeypatch.setattr(chunking, "MAX_CHILD_CHUNKS_PER_REQUEST", 1)
    raises(413, lambda: service.upload_files(request(long_pdf_item()), USER_ID), MSG_TOO_LARGE)
    assert service._chunking._embedder.calls == []
    service._repo.insert_many.assert_not_called()


def test_embedding_unavailable_is_503_and_stores_nothing(service: UploadService) -> None:
    from src.utils.embeddings import EmbeddingUnavailableError
    service._chunking._embedder.error = EmbeddingUnavailableError("down")
    raises(503, lambda: service.upload_files(request(long_pdf_item()), USER_ID))
    service._repo.insert_many.assert_not_called()
    service._chunking._repo.insert_many.assert_not_called()


@pytest.mark.parametrize("failing", ["parents", "children"])
def test_chunk_store_failure_cleans_up_everything(service: UploadService, failing: str) -> None:
    if failing == "parents":
        service._chunking._repo.insert_many.side_effect = PyMongoError("down")
    else:
        service._chunking._vectors.add.side_effect = RuntimeError("chroma down")
    error = raises(500, lambda: service.upload_files(request(long_pdf_item(), file_item("a.csv", csv_bytes())),
                                                     USER_ID))
    assert error.message == SERVER_ERROR
    batch_id = service._repo.insert_many.call_args.args[0][0]["batch_id"]
    service._repo.delete_by_batch_id.assert_called_once_with(batch_id)
    service._chunking._repo.delete_by_batch_id.assert_called_once_with(batch_id)
    service._chunking._vectors.delete_by_batch_id.assert_called_once_with(batch_id)


def test_two_pdfs_get_their_own_document_ids(service: UploadService) -> None:
    result = service.upload_files(request(long_pdf_item("a.pdf", 0), long_pdf_item("b.pdf", 10)), USER_ID)
    calls = service._chunking._repo.insert_many.call_args_list
    assert [{p["document_id"] for p in c.args[0]} for c in calls] == [{"id0"}, {"id1"}]
    assert len(service._chunking._embedder.calls) == 1  # one embedding pass for the whole request
    assert sum(f["child_chunks"] for f in result["files"]) == len(service._chunking._embedder.texts)


# ----------------------------------------------------------------------------- limits


def test_limits_match_frontend() -> None:
    assert MAX_FILES == frontend_limits.MAX_FILES
    assert MAX_FILE_SIZE_BYTES == frontend_limits.MAX_FILE_SIZE_BYTES
    assert MAX_TOTAL_SIZE_BYTES == frontend_limits.MAX_TOTAL_SIZE_BYTES
    assert set(frontend_limits.ALLOWED_TYPES) <= upload_module.ALLOWED_EXTENSIONS


def test_derived_limits() -> None:
    assert upload_module.MAX_BASE64_LENGTH == 13_981_016
    assert upload_module.MAX_REQUEST_BYTES == 34_952_536 + 64 * 1024

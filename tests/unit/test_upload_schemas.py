"""Unit tests for the upload request/response schemas (spec 06 FR-8)."""

import pytest
from pydantic import ValidationError

from src.schemas.upload import UploadedFileResponse, UploadFileRequest, UploadRequest, UploadResponse
from src.services.upload import MAX_BASE64_LENGTH, MAX_FILE_SIZE_BYTES, MAX_FILES

VALID = {"filename": "a.txt", "content_type": "text/plain", "size": 2, "content": "aGk="}


def file(**changes) -> dict:
    return {**VALID, **changes}


def test_valid_request() -> None:
    request = UploadRequest.model_validate({"files": [VALID]})
    assert request.files[0].filename == "a.txt"


@pytest.mark.parametrize("count", [0, MAX_FILES + 1])
def test_file_count_bounds(count: int) -> None:
    with pytest.raises(ValidationError):
        UploadRequest.model_validate({"files": [file(filename=f"f{i}.txt") for i in range(count)]})


def test_max_files_accepted() -> None:
    UploadRequest.model_validate({"files": [file(filename=f"f{i}.txt") for i in range(MAX_FILES)]})


@pytest.mark.parametrize("size", [0, -1, MAX_FILE_SIZE_BYTES + 1, "big", 1.5])
def test_size_range(size) -> None:
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(size=size))


def test_size_upper_bound_accepted() -> None:
    UploadFileRequest.model_validate(file(size=MAX_FILE_SIZE_BYTES))


def test_content_length_bounds() -> None:
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(content=""))
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(content="A" * (MAX_BASE64_LENGTH + 1)))


def test_filename_trimmed() -> None:
    assert UploadFileRequest.model_validate(file(filename="  report.pdf  ")).filename == "report.pdf"


@pytest.mark.parametrize("name", ["", "   ", "../etc/passwd.txt", "dir\\a.txt", "a\x00.txt", "a\n.txt", "a\x7f.txt",
                                  "x" * 256])
def test_filename_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(filename=name))


def test_unicode_filename_allowed() -> None:
    assert UploadFileRequest.model_validate(file(filename="café 用户.txt")).filename == "café 用户.txt"


def test_content_type_optional_and_bounded() -> None:
    item = {k: v for k, v in VALID.items() if k != "content_type"}
    assert UploadFileRequest.model_validate(item).content_type == ""
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(content_type="x" * 101))


def test_extra_fields_forbidden_at_both_levels() -> None:
    with pytest.raises(ValidationError):
        UploadFileRequest.model_validate(file(path="/tmp/x"))
    with pytest.raises(ValidationError):
        UploadRequest.model_validate({"files": [VALID], "user_id": "someone-else"})


def test_content_not_in_repr() -> None:
    secret = "U0VDUkVULUJBU0U2NC1TRU5USU5FTA=="
    item = UploadFileRequest.model_validate(file(content=secret, size=22))
    assert secret not in repr(item)
    assert secret not in str(item)
    assert secret not in repr(UploadRequest(files=[item]))


def test_response_has_no_internal_fields() -> None:
    assert set(UploadedFileResponse.model_fields) == {
        "id", "filename", "file_type", "size", "characters", "pages", "sheets", "rows",
        "parent_chunks", "child_chunks", "knowledge_graph"}
    assert set(UploadResponse.model_fields) == {"success", "message", "files"}


def test_knowledge_graph_optional_and_excluded_when_none() -> None:  # spec 09 FR-9
    txt = UploadedFileResponse(id="1", filename="a.txt", file_type="txt", size=1, characters=1)
    assert txt.knowledge_graph is None and "knowledge_graph" not in txt.model_dump(exclude_none=True)
    csv_ = UploadedFileResponse(id="2", filename="a.csv", file_type="csv", size=1, characters=1,
                                knowledge_graph={"status": "skipped", "reason": "not_configured"})
    dumped = csv_.model_dump(exclude_none=True)["knowledge_graph"]
    assert dumped["status"] == "skipped" and dumped["nodes_created"] == 0


@pytest.mark.parametrize("bad", [{"status": "done"}, {"status": "failed", "reason": "Boom!"},
                                 {"status": "failed", "nodes_created": -1}])
def test_knowledge_graph_summary_is_validated(bad: dict) -> None:
    from pydantic import ValidationError
    from src.schemas.knowledge_graph import KnowledgeGraphSummary
    with pytest.raises(ValidationError):
        KnowledgeGraphSummary(**bad)


def test_knowledge_graph_summary_has_no_content_fields() -> None:
    from src.schemas.knowledge_graph import KnowledgeGraphSummary
    assert set(KnowledgeGraphSummary.model_fields) == {
        "status", "reason", "nodes_created", "nodes_merged", "relationships_created", "relationships_skipped",
        "nodes_dropped", "relationships_dropped"}


def test_chunk_counts_are_optional_and_excluded_when_none() -> None:
    entry = UploadedFileResponse(id="1", filename="a.csv", file_type="csv", size=1, characters=1)
    assert entry.parent_chunks is None and entry.child_chunks is None
    assert "parent_chunks" not in entry.model_dump(exclude_none=True)
    pdf = UploadedFileResponse(id="2", filename="a.pdf", file_type="pdf", size=1, characters=0,
                               parent_chunks=0, child_chunks=0)
    assert pdf.model_dump(exclude_none=True)["parent_chunks"] == 0

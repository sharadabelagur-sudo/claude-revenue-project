"""Business logic for ``POST /api/upload`` (spec 06 FR-4, spec 07 FR-4, spec 09 FR-6).

Files are decoded, checked and extracted one at a time, in request order. Only one decoded binary is
held at a time. Then two things happen side by side:

* **Vector path (PDF only, spec 07):** split into parent and child chunks, embed, store. All or nothing:
  if any step fails, nothing from the request is left in ``documents``, ``parent_chunks`` or Chroma.
* **Knowledge graph (PDF, CSV, XLS, XLSX, spec 09):** LLM extraction runs on a background thread from
  the start; its Neo4j writes happen only after the vector path and the ``documents`` insert succeeded.
  A KG failure never fails the upload: it is reported per file in ``knowledge_graph``.

Base64, decoded bytes, extracted text, cell values and chunks are never logged (NFR-1).
"""

import hashlib
import logging
import math
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from bson import ObjectId
from pymongo.errors import DocumentTooLarge, PyMongoError

from src.repository.upload import UploadRepository
from src.schemas.knowledge_graph import KnowledgeGraphSummary
from src.services import knowledge_graph as kg_module
from src.services.chunking import (
    MSG_TOO_LARGE,
    ChunkCounts,
    ChunkingService,
    DocumentChunkPlan,
)
from src.services.knowledge_graph import (
    KG_FILE_TYPES,
    FileExtraction,
    KnowledgeGraphService,
    failed_summary,
    skipped_summary,
)
from src.services.signup import MSG_SERVER_ERROR
from src.utils.exception import AppException
from src.utils.file_extractors import (
    ExtractionError,
    ExtractionLimitError,
    ExtractionResult,
    check_signature,
    decode_base64,
    extract,
)

if TYPE_CHECKING:  # the schemas import the limits below, so import them for typing only
    from src.schemas.upload import UploadFileRequest, UploadRequest

logger = logging.getLogger(__name__)

# FR-4.9: limits on the original bytes. Must match frontend/services/upload_files.py.
MAX_FILES = 10
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_SIZE_BYTES = 25 * 1024 * 1024
MAX_BASE64_LENGTH = math.ceil(MAX_FILE_SIZE_BYTES / 3) * 4  # 13,981,016
# FR-2.3: Base64 of the total limit plus room for JSON keys and file names (~33.4 MB).
MAX_REQUEST_BYTES = math.ceil(MAX_TOTAL_SIZE_BYTES / 3) * 4 + 64 * 1024

ALLOWED_EXTENSIONS = {".pdf", ".csv", ".xls", ".xlsx", ".txt"}
TABULAR_TYPES = {"csv", "xls", "xlsx"}  # knowledge graph only (spec 09)
KG_WAIT_GRACE_SECONDS = 5.0  # extra wait past KG_TIMEOUT_SECONDS for the extraction thread to hand back
# Informational only: a different content_type is logged, never rejected (§3.1).
EXPECTED_CONTENT_TYPES = {
    ".pdf": {"application/pdf"},
    ".csv": {"text/csv", "application/csv", "application/vnd.ms-excel"},
    ".xls": {"application/vnd.ms-excel"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    ".txt": {"text/plain"},
}

# MSG_TOO_LARGE is imported above from src.services.chunking (one definition) and re-exported here.
MSG_AUTH_REQUIRED = "Authentication required."
MSG_LENGTH_REQUIRED = "Content-Length header is required."
MSG_UNSUPPORTED_TYPE = '"{name}" is not a supported file type. Allowed: PDF, CSV, XLS, XLSX, TXT.'
MSG_NOT_PROCESSED = '"{name}" could not be processed: {reason}.'

MAX_NAME_IN_MESSAGE = 80


def extension_of(name: str) -> str:
    """Lower-cased last extension, ``''`` if none. Same rule as the frontend's ``extension_of``."""
    return os.path.splitext(name)[1].lower()


def shorten_name(name: str, limit: int = MAX_NAME_IN_MESSAGE) -> str:
    return name if len(name) <= limit else name[:limit - 1] + "…"


def _not_processed(name: str, reason: str) -> AppException:
    return AppException(MSG_NOT_PROCESSED.format(name=shorten_name(name), reason=reason), status_code=400)


@dataclass
class _KGJob:
    """A running KG extraction for one request (spec 09 FR-6.2)."""
    future: Future
    executor: ThreadPoolExecutor
    started: float
    indexes: list[int]


class UploadService:
    def __init__(self):
        self._repo = UploadRepository()
        self._chunking = ChunkingService()
        self._kg = KnowledgeGraphService()

    def upload_files(self, payload: "UploadRequest", user_id: str) -> dict:
        files = payload.files
        logger.info(
            "Upload received: files=%d bytes=%d types=%s user_id=%s",
            len(files), sum(f.size for f in files),
            ",".join(sorted({extension_of(f.filename) for f in files})), user_id,
        )
        self._check_batch(files)

        processed: list[tuple["UploadFileRequest", ExtractionResult, str]] = []
        for index, item in enumerate(files, start=1):
            result, digest = self._process_file(item)
            processed.append((item, result, digest))
            logger.info(
                "Processed file %d/%d: name=%s type=%s size=%d characters=%d",
                index, len(files), item.filename, result.file_type, item.size, result.characters,
            )

        # Spec 09 FR-6.2: KG extraction (layers 1-4) starts now, beside the vector path.
        kg_job, kg_results = self._start_kg(processed)
        batch_id = str(ObjectId())
        try:
            # Spec 07: plan and embed every PDF's chunks before any write, so an OpenAI failure stores nothing.
            plans = self._plan_chunks(processed)
            self._chunking.check_limit(list(plans.values()))
            self._chunking.embed(list(plans.values()))

            now = datetime.now(UTC)
            created_at = now.replace(microsecond=now.microsecond // 1000 * 1000)  # MongoDB keeps ms
            documents = [
                self._build_document(item, result, digest, user_id, batch_id, created_at)
                for item, result, digest in processed
            ]
            ids = self._store(documents, batch_id)
            counts = self._store_chunks(plans, processed, ids, user_id, batch_id, created_at)
        except BaseException:
            # FR-6.2 step 5: the upload failed, so nothing extracted for it may reach the graph.
            self._abandon_kg(kg_job)
            raise

        kg_results.update(self._finish_kg(kg_job, ids, user_id, batch_id))
        statuses = [summary.status for summary in kg_results.values()]
        logger.info(
            "Upload stored: batch_id=%s files=%d parent_chunks=%d child_chunks=%d kg_completed=%d "
            "kg_partial=%d kg_failed=%d kg_skipped=%d user_id=%s",
            batch_id, len(ids), sum(c.parents for c in counts.values()), sum(c.children for c in counts.values()),
            statuses.count("completed"), statuses.count("partial"), statuses.count("failed"),
            statuses.count("skipped"), user_id,
        )
        count = len(ids)
        return {
            "success": True,
            "message": f"{count} file{'' if count == 1 else 's'} uploaded",
            "files": [
                self._summary(document_id, item, result, counts.get(index), kg_results.get(index))
                for index, (document_id, (item, result, _)) in enumerate(zip(ids, processed, strict=True))
            ],
        }

    # ------------------------------------------------------------------ knowledge graph (spec 09)

    def _start_kg(self, processed: list[tuple["UploadFileRequest", ExtractionResult, str]]
                  ) -> tuple["_KGJob | None", dict[int, KnowledgeGraphSummary]]:
        """Submit KG extraction for every eligible file; files that cannot use the KG get ``skipped`` now."""
        eligible = [(index, item, result) for index, (item, result, _) in enumerate(processed)
                    if result.file_type in KG_FILE_TYPES]
        if not eligible:
            return None, {}
        available, reason = self._kg.is_available()
        if not available:
            logger.info("Knowledge graph skipped: reason=%s files=%d", reason, len(eligible))
            return None, {index: skipped_summary(reason or "not_configured") for index, _, _ in eligible}

        kg = self._kg

        def run() -> list[FileExtraction]:
            inputs = [kg.build_input(index=index, file_type=result.file_type, result=result, filename=item.filename)
                      for index, item, result in eligible]
            return kg.extract(inputs)

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kg-extract")
        job = _KGJob(future=executor.submit(run), executor=executor, started=time.monotonic(),
                     indexes=[index for index, _, _ in eligible])
        return job, {}

    @staticmethod
    def _abandon_kg(job: "_KGJob | None") -> None:
        if job is None:
            return
        job.future.cancel()  # if it already runs, it finishes on its own and its result is dropped
        job.executor.shutdown(wait=False, cancel_futures=True)
        logger.info("Knowledge graph extraction abandoned: the upload failed")

    def _finish_kg(self, job: "_KGJob | None", ids: list[str], user_id: str,
                   batch_id: str) -> dict[int, KnowledgeGraphSummary]:
        """Wait for extraction (bounded), then write each file's graph in request order (FR-6.2 step 6)."""
        if job is None:
            return {}
        remaining = job.started + kg_module.KG_TIMEOUT_SECONDS + KG_WAIT_GRACE_SECONDS - time.monotonic()
        try:
            extractions = job.future.result(timeout=max(remaining, 0))
        except FutureTimeoutError:
            logger.error("Knowledge graph extraction did not return in time: batch_id=%s", batch_id)
            return {index: failed_summary("timeout") for index in job.indexes}
        except Exception as e:  # noqa: BLE001 - FR-6.3: a KG bug must not fail the upload
            logger.error("Knowledge graph extraction crashed: %s batch_id=%s", type(e).__name__, batch_id)
            return {index: failed_summary("llm_error") for index in job.indexes}
        finally:
            job.executor.shutdown(wait=False, cancel_futures=True)

        results: dict[int, KnowledgeGraphSummary] = {}
        for extraction in extractions:
            if any(s.reason == "graph_unavailable" for s in results.values()) and not extraction.skip_reason:
                # Neo4j is down: don't make every remaining file wait for the driver's retries again.
                results[extraction.index] = failed_summary("graph_unavailable")
                continue
            try:
                results[extraction.index] = self._kg.write(extraction, document_id=ids[extraction.index],
                                                           user_id=user_id, batch_id=batch_id)
            except Exception as e:  # noqa: BLE001 - write() never raises; this guards against bugs
                logger.error("Knowledge graph write crashed: %s batch_id=%s", type(e).__name__, batch_id)
                results[extraction.index] = failed_summary("graph_error")
        return results

    # ------------------------------------------------------------------ steps

    def _check_batch(self, files: list["UploadFileRequest"]) -> None:
        """FR-4.1: cheap checks on the whole batch before anything is decoded."""
        for item in files:
            if extension_of(item.filename) not in ALLOWED_EXTENSIONS:
                logger.warning("Upload rejected: unsupported type: name=%s", item.filename)
                raise AppException(MSG_UNSUPPORTED_TYPE.format(name=shorten_name(item.filename)), status_code=415)

        seen: set[str] = set()
        for item in files:
            if item.filename in seen:
                logger.warning("Upload rejected: duplicate file name: name=%s", item.filename)
                raise _not_processed(item.filename, "duplicate file name")
            seen.add(item.filename)

        total = sum(item.size for item in files)
        if total > MAX_TOTAL_SIZE_BYTES:
            logger.warning("Upload rejected: total size %d over %d", total, MAX_TOTAL_SIZE_BYTES)
            raise AppException(MSG_TOO_LARGE, status_code=413)

    def _process_file(self, item: "UploadFileRequest") -> tuple[ExtractionResult, str]:
        """FR-4.2: decode -> check magic bytes -> extract. Returns the result and the SHA-256."""
        extension = extension_of(item.filename)
        expected = EXPECTED_CONTENT_TYPES[extension]
        if item.content_type and item.content_type.lower() not in expected:
            logger.warning("Content type does not match extension: name=%s content_type=%s",
                           item.filename, item.content_type)

        try:
            data = decode_base64(item.content)
            if not data:
                raise ExtractionError("file is empty")
            if len(data) != item.size:
                raise ExtractionError("decoded size does not match the declared size")
            check_signature(extension, data)
            result = extract(extension, data, item.filename)
        except ExtractionLimitError as e:
            logger.warning("Upload rejected: extraction limit: name=%s reason=%s", item.filename, e.reason)
            raise AppException(MSG_TOO_LARGE, status_code=413) from None
        except ExtractionError as e:
            logger.warning("Upload rejected: name=%s reason=%s", item.filename, e.reason)
            raise _not_processed(item.filename, e.reason) from None
        except Exception as e:  # noqa: BLE001 - a parser bug must become a clean 500 (FR-4.7)
            logger.error("Upload failed: unexpected %s while processing name=%s", type(e).__name__, item.filename)
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None

        digest = hashlib.sha256(data).hexdigest()
        del data  # only one decoded binary in memory at a time

        if result.file_type == "pdf" and result.characters == 0:
            logger.warning("PDF has no extractable text: name=%s pages=%s", item.filename, result.page_count)
        return result, digest

    def _plan_chunks(self, processed: list[tuple["UploadFileRequest", ExtractionResult, str]]
                     ) -> dict[int, DocumentChunkPlan]:
        """Spec 07 FR-4.1: a chunk plan per PDF, keyed by request position. Tables are not chunked (spec 09)."""
        plans: dict[int, DocumentChunkPlan] = {}
        for index, (item, result, _) in enumerate(processed):
            if result.file_type != "pdf":
                continue
            if result.characters == 0:
                logger.warning("PDF has no text to chunk: name=%s", item.filename)
                plans[index] = DocumentChunkPlan()
            else:
                plans[index] = self._chunking.plan(result.text, result.pages)
        return plans

    def _store_chunks(self, plans: dict[int, DocumentChunkPlan],
                      processed: list[tuple["UploadFileRequest", ExtractionResult, str]], ids: list[str],
                      user_id: str, batch_id: str, created_at: datetime) -> dict[int, ChunkCounts]:
        """Store each PDF's chunks in request order; on failure undo the whole batch and re-raise."""
        counts: dict[int, ChunkCounts] = {}
        try:
            for index, plan in plans.items():
                item, _, _ = processed[index]
                counts[index] = self._chunking.store(
                    plan, document_id=ids[index], user_id=user_id, batch_id=batch_id,
                    filename=item.filename, created_at=created_at,
                )
        except AppException:
            logger.error("Upload failed while storing chunks: batch_id=%s", batch_id)
            self._cleanup(batch_id)
            raise  # the same AppException, not wrapped again
        return counts

    def _store(self, documents: list[dict], batch_id: str) -> list[str]:
        """FR-4.5: one insert; on failure, remove any partial insert of this batch."""
        try:
            return self._repo.insert_many(documents)
        except DocumentTooLarge:
            logger.error("Upload failed: document too large: batch_id=%s", batch_id)
            self._cleanup(batch_id)
            raise AppException(MSG_TOO_LARGE, status_code=413) from None
        except PyMongoError as e:
            logger.error("Upload failed: DB insert error %s: batch_id=%s", type(e).__name__, batch_id)
            self._cleanup(batch_id)
            raise AppException(MSG_SERVER_ERROR, status_code=500) from None

    def _cleanup(self, batch_id: str) -> None:
        self._chunking.delete_batch(batch_id)  # never raises
        try:
            self._repo.delete_by_batch_id(batch_id)
        except PyMongoError as e:
            logger.error("Upload cleanup failed %s: batch_id=%s", type(e).__name__, batch_id)

    # ------------------------------------------------------------------ shapes

    @staticmethod
    def _build_document(item, result: ExtractionResult, digest: str, user_id: str,
                        batch_id: str, created_at: datetime) -> dict:
        """FR-7.3. The Base64 content and the original binary are never stored."""
        document = {
            "user_id": user_id,
            "batch_id": batch_id,
            "filename": item.filename,
            "file_type": result.file_type,
            "content_type": item.content_type,
            "size": item.size,
            "sha256": digest,
            "text": result.text,
            "page_count": result.page_count,
            "sheet_count": result.sheet_count,
            "row_count": result.row_count,
            "characters": result.characters,
            "created_at": created_at,
        }
        if result.pages is not None:
            document["pages"] = result.pages
        if result.sheets is not None:
            document["sheets"] = [asdict(sheet) for sheet in result.sheets]
        return document

    @staticmethod
    def _summary(document_id: str, item, result: ExtractionResult, chunks: ChunkCounts | None = None,
                 knowledge_graph: KnowledgeGraphSummary | None = None) -> dict:
        """§3.2 response entry, plus PDF chunk counts (spec 07) and the KG result (spec 09 §3.1).

        ``None`` fields are dropped by the router.
        """
        is_pdf = result.file_type == "pdf"
        if chunks is None and is_pdf:
            chunks = ChunkCounts()
        return {
            "id": document_id,
            "filename": item.filename,
            "file_type": result.file_type,
            "size": item.size,
            "pages": result.page_count,
            "sheets": result.sheet_count if result.file_type in ("xls", "xlsx") else None,
            "rows": result.row_count,
            "characters": result.characters,
            "parent_chunks": chunks.parents if is_pdf else None,
            "child_chunks": chunks.children if is_pdf else None,
            "knowledge_graph": knowledge_graph.model_dump() if knowledge_graph is not None else None,
        }

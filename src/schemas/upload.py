"""Request and response models for ``POST /api/upload`` (spec 06 FR-8)."""

import unicodedata
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.schemas.knowledge_graph import KnowledgeGraphSummary
from src.services.upload import MAX_BASE64_LENGTH, MAX_FILE_SIZE_BYTES, MAX_FILES


class UploadFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="", max_length=100)
    size: int = Field(ge=1, le=MAX_FILE_SIZE_BYTES)
    # repr=False keeps Base64 out of repr(), tracebacks and validation logs (FR-8.5).
    content: str = Field(min_length=1, max_length=MAX_BASE64_LENGTH, repr=False)

    @field_validator("filename", mode="before")
    @classmethod
    def strip_filename(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("filename")
    @classmethod
    def reject_path_characters(cls, value: str) -> str:
        if any(ch in "/\\" or unicodedata.category(ch) == "Cc" for ch in value):
            raise ValueError("file name must not contain path separators or control characters")
        return value


class UploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[UploadFileRequest] = Field(min_length=1, max_length=MAX_FILES)


class UploadedFileResponse(BaseModel):
    id: str
    filename: str
    file_type: str
    size: int
    characters: int
    pages: int | None = None
    sheets: int | None = None
    rows: int | None = None
    # PDF only (spec 07 §3.1): chunks stored in MongoDB (parents) and Chroma (children).
    parent_chunks: int | None = None
    child_chunks: int | None = None
    # PDF, CSV, XLS, XLSX only (spec 09 §3.1): result of the knowledge-graph pipeline for this file.
    knowledge_graph: KnowledgeGraphSummary | None = None


class UploadResponse(BaseModel):
    success: bool
    message: str
    files: list[UploadedFileResponse]

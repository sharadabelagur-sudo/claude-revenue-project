"""Pydantic models for the knowledge-graph pipeline (spec 09 FR-5.1, FR-9).

``GraphExtraction`` and its parts are the contract for the LLM's JSON output (layer 3); they are parsed
item by item, so one malformed node does not discard its window. ``KnowledgeGraphSummary`` is the
per-file result returned by ``POST /api/upload``.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

KG_STATUSES = ("completed", "partial", "failed", "skipped")
KG_REASONS = (
    "not_configured", "disabled", "no_text", "truncated", "timeout", "llm_unavailable", "llm_error",
    "graph_unavailable", "graph_error", "ontology_unavailable",
)


class ExtractedNode(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ref: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=64)
    properties: dict[str, Any] = Field(default_factory=dict)


class NodeRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ref: str = Field(min_length=1, max_length=64)


class ExtractedRelationship(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    type: str = Field(min_length=1, max_length=64)
    from_: NodeRef = Field(alias="from")
    to: NodeRef
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphExtraction(BaseModel):
    nodes: list[ExtractedNode] = Field(default_factory=list)
    relationships: list[ExtractedRelationship] = Field(default_factory=list)


class KnowledgeGraphSummary(BaseModel):
    status: str = Field(pattern=r"^(completed|partial|failed|skipped)$")
    reason: str | None = Field(default=None, pattern=r"^[a-z_]+$")
    nodes_created: int = Field(default=0, ge=0)
    nodes_merged: int = Field(default=0, ge=0)
    relationships_created: int = Field(default=0, ge=0)
    relationships_skipped: int = Field(default=0, ge=0)
    nodes_dropped: int = Field(default=0, ge=0)
    relationships_dropped: int = Field(default=0, ge=0)

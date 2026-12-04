"""The closed Graph Query DSL the parser LLM produces (spec 12 §3, step 2).

The LLM never writes Cypher. It returns one JSON object, either a query or ``{"unsupported": true}``,
parsed here with strict Pydantic models (``extra="forbid"``). Pydantic error text is never kept: it echoes
input values.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StringConstraints, ValidationError

from src.utils.graph_query.errors import DSLParseError

MAX_NODES = 5
MAX_RELATIONSHIPS = 4
MAX_FILTERS = 10
MAX_RETURNS = 10
MAX_ORDER_BY = 3
MAX_IN_VALUES = 50
MAX_VALUE_CHARS = 200
DEFAULT_LIMIT = 25
MAX_LIMIT = 100

VAR_PATTERN = r"^[a-z][a-z0-9_]{0,19}$"
ALIAS_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"

FilterOp = Literal["=", "<>", "<", "<=", ">", ">=", "IN", "CONTAINS", "STARTS WITH", "IS NULL", "IS NOT NULL"]
Aggregate = Literal["count", "sum", "avg", "min", "max"]

Var = Annotated[str, StringConstraints(pattern=VAR_PATTERN)]
Alias = Annotated[str, StringConstraints(pattern=ALIAS_PATTERN)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=64)]
ValueStr = Annotated[str, StringConstraints(max_length=MAX_VALUE_CHARS)]
Scalar = StrictBool | StrictInt | StrictFloat | ValueStr

_CONFIG = ConfigDict(extra="forbid", strict=True, validate_by_name=True, validate_by_alias=True)


class DSLNode(BaseModel):
    model_config = _CONFIG
    var: Var
    label: Name


class DSLRelationship(BaseModel):
    model_config = _CONFIG
    var: Var | None = None
    from_: Var = Field(alias="from")
    type: Name
    to: Var


class DSLMatch(BaseModel):
    model_config = _CONFIG
    nodes: list[DSLNode] = Field(min_length=1, max_length=MAX_NODES)
    relationships: list[DSLRelationship] = Field(default_factory=list, max_length=MAX_RELATIONSHIPS)


class DSLFilter(BaseModel):
    model_config = _CONFIG
    var: Var
    property: Name
    op: FilterOp
    # List elements are checked by the validator (V5: scalars only, at most MAX_IN_VALUES).
    value: Scalar | list[Any] | None = None


class DSLReturn(BaseModel):
    model_config = _CONFIG
    var: Var
    property: Name | None = None
    aggregate: Aggregate | None = None
    distinct: bool = False
    alias: Alias


class DSLOrder(BaseModel):
    model_config = _CONFIG
    alias: Alias
    direction: Literal["ASC", "DESC"] = "ASC"


class GraphQueryDSL(BaseModel):
    model_config = _CONFIG
    match: DSLMatch
    where: list[DSLFilter] = Field(default_factory=list, max_length=MAX_FILTERS)
    return_: list[DSLReturn] = Field(alias="return", min_length=1, max_length=MAX_RETURNS)
    order_by: list[DSLOrder] = Field(default_factory=list, max_length=MAX_ORDER_BY)
    distinct: bool = False
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)


class UnsupportedQuery(BaseModel):
    model_config = _CONFIG
    unsupported: Literal[True]


def parse_dsl(raw: str) -> GraphQueryDSL | UnsupportedQuery:
    """Parse the parser LLM's answer. Anything but a valid DSL object raises ``DSLParseError``."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise DSLParseError("graph DSL is not JSON") from None
    if not isinstance(data, dict):
        raise DSLParseError("graph DSL is not a JSON object")
    model = UnsupportedQuery if "unsupported" in data else GraphQueryDSL
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise DSLParseError(f"graph DSL is invalid: {e.error_count()} errors") from None

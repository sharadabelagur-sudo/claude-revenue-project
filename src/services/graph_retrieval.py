"""Knowledge-graph retrieval (spec 12 FR-10): question -> DSL -> validated AST -> Cypher -> Neo4j -> answer.

The pure steps live in ``src/utils/graph_query/``; Neo4j is reached only through
``KnowledgeGraphRepository``. Every failure becomes an ``AppException`` (400 for a DSL the ontology
rejects, 503 when Neo4j or the LLM is unavailable, 500 otherwise); ``graph_search`` turns those into a
``failed`` retrieval result. Logs carry step names, counts, durations and exception type names only:
never the question, DSL values, parameters, records or answers.

Must not import ``src.agents`` (import cycle through ``src.agents.tools``).
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from src.repository.knowledge_graph import GraphUnavailableError, KnowledgeGraphRepository
from src.utils.exception import AppException
from src.utils.graph_query import (
    GRAPH_ANSWER_MAX_TOKENS,
    GRAPH_ANSWER_SYSTEM_PROMPT,
    GRAPH_PARSER_MAX_TOKENS,
    GraphQueryError,
    QueryAST,
    UnsupportedQuery,
    compile_query,
    parse_dsl,
    parser_system_prompt,
    plan_query,
    serialise_records,
    validate_dsl,
)
from src.utils.llm import LLMClient, LLMError, LLMUnavailableError
from src.utils.ontology import OntologyError, OntologySchema, load_ontology_schema

logger = logging.getLogger(__name__)

CHAT_MODEL_ENV = "OPENAI_CHAT_MODEL"

MSG_GRAPH_QUERY_INVALID = "The question could not be mapped to the knowledge graph."
MSG_GRAPH_UNAVAILABLE = "The knowledge graph is not available."
MSG_GRAPH_LLM_UNAVAILABLE = "The language model is not available."
MSG_GRAPH_SEARCH_FAILED = "Knowledge graph search failed."
GRAPH_UNSUPPORTED_MESSAGE = "The knowledge graph does not hold the data needed to answer this question."
GRAPH_NO_RESULTS_TEMPLATE = "No records in the knowledge graph match this question (searched: {pattern})."


@dataclass(frozen=True)
class GraphSearchResult:
    status: Literal["ok", "empty"]
    answer: str
    rows: int = 0
    truncated: bool = False
    labels: tuple[str, ...] = ()
    relationships: tuple[str, ...] = ()


def _labels(ast: QueryAST) -> tuple[str, ...]:
    labels = [ast.anchor.label] + [t.to.label for t in ast.traversals]
    return tuple(dict.fromkeys(labels))


def _relationship_types(ast: QueryAST) -> tuple[str, ...]:
    return tuple(dict.fromkeys(t.rel_type for t in ast.traversals))


def describe_pattern(ast: QueryAST) -> str:
    """Labels, types and the filter count only (e.g. ``Deal -LOST_DUE_TO-> LossReason, 2 filters``)."""
    labels = {ast.anchor.var: ast.anchor.label}
    for t in ast.traversals:
        labels[t.to.var] = t.to.label
    if ast.traversals:
        parts = []
        for t in ast.traversals:
            source, target = (t.from_var, t.to.var) if t.direction == "out" else (t.to.var, t.from_var)
            parts.append(f"{labels[source]} -{t.rel_type}-> {labels[target]}")
        pattern = "; ".join(parts)
    else:
        pattern = ast.anchor.label
    if ast.filters:
        count = len(ast.filters)
        pattern += f", {count} filter{'s' if count != 1 else ''}"
    return pattern


class GraphRetrievalService:
    def __init__(self, llm: Any = None, repo: Any = None, schema: OntologySchema | None = None) -> None:
        self._llm = llm or LLMClient(model_env=CHAT_MODEL_ENV)
        self._repo = repo or KnowledgeGraphRepository()
        self._schema = schema  # None -> load_ontology_schema() on first use

    # -- error helpers ---------------------------------------------------------------------------
    @staticmethod
    def _fail(step: str, e: BaseException, message: str, status_code: int) -> AppException:
        logger.error("Graph search failed: step=%s error=%s", step, type(e).__name__)
        return AppException(message, status_code=status_code)

    @staticmethod
    def _rejected(step: str, e: GraphQueryError) -> AppException:
        logger.warning("Graph search rejected: step=%s error=%s unknown_terms=%d problems=%d",
                       step, type(e).__name__, len(e.unknown_terms), len(e.problems))
        return AppException(MSG_GRAPH_QUERY_INVALID, status_code=400)

    def _llm_call(self, step: str, call, *args: Any, **kwargs: Any) -> str:
        try:
            return call(*args, **kwargs)
        except LLMUnavailableError as e:
            raise self._fail(step, e, MSG_GRAPH_LLM_UNAVAILABLE, 503) from None
        except LLMError as e:
            raise self._fail(step, e, MSG_GRAPH_SEARCH_FAILED, 500) from None

    # -- pipeline --------------------------------------------------------------------------------
    def search(self, question: str) -> GraphSearchResult:
        started = time.perf_counter()

        # Step 0: no LLM cost when the knowledge graph is off.
        if not self._repo.is_available():
            logger.info("Graph search skipped: knowledge graph not available")
            raise AppException(MSG_GRAPH_UNAVAILABLE, status_code=503)

        try:
            system = parser_system_prompt()
            schema = self._schema or load_ontology_schema()
        except OntologyError as e:
            raise self._fail("ontology", e, MSG_GRAPH_SEARCH_FAILED, 500) from None

        # Steps 1-2: semantic parser -> DSL.
        raw = self._llm_call("parse", self._llm.complete_json, system, f"Question: {question}",
                             max_tokens=GRAPH_PARSER_MAX_TOKENS)
        try:
            dsl = parse_dsl(raw)
        except GraphQueryError as e:
            raise self._rejected("parse", e) from None
        if isinstance(dsl, UnsupportedQuery):
            logger.info("Graph search: status=empty reason=unsupported seconds=%.2f", time.perf_counter() - started)
            return GraphSearchResult("empty", GRAPH_UNSUPPORTED_MESSAGE)

        # Steps 3-6: validate, plan, compile.
        try:
            validated = validate_dsl(dsl, schema)
        except GraphQueryError as e:
            raise self._rejected("validate", e) from None
        try:
            ast = plan_query(validated)
        except GraphQueryError as e:
            raise self._rejected("plan", e) from None
        try:
            compiled = compile_query(ast)
        except ValueError as e:
            raise self._fail("compile", e, MSG_GRAPH_SEARCH_FAILED, 500) from None
        logger.debug("Graph search compiled query: %s", compiled.cypher)  # no values: they are parameters

        # Step 7: Neo4j, read-only.
        try:
            records = self._repo.run_query(compiled.cypher, compiled.params)
        except AppException:
            raise
        except GraphUnavailableError as e:
            raise self._fail("execute", e, MSG_GRAPH_UNAVAILABLE, 503) from None
        except Exception as e:  # noqa: BLE001 - driver errors (syntax, timeout, ...) -> 500, text dropped
            raise self._fail("execute", e, MSG_GRAPH_SEARCH_FAILED, 500) from None

        labels, relationships = _labels(ast), _relationship_types(ast)
        if not records:
            self._log_done("empty", 0, False, ast, started)
            return GraphSearchResult("empty", GRAPH_NO_RESULTS_TEMPLATE.format(pattern=describe_pattern(ast)),
                                     labels=labels, relationships=relationships)

        # Steps 8-9: serialise the rows and let the LLM answer from them.
        result = serialise_records(records, compiled.columns)
        user = (f"Question: {question}\n\n"
                f"<graph_results rows={result.rows} truncated={str(result.truncated).lower()}>\n"
                f"{result.text}\n</graph_results>")
        answer = self._llm_call("answer", self._llm.complete_chat,
                                [{"role": "system", "content": GRAPH_ANSWER_SYSTEM_PROMPT},
                                 {"role": "user", "content": user}],
                                max_tokens=GRAPH_ANSWER_MAX_TOKENS).strip()
        if not answer:
            logger.error("Graph search failed: step=answer error=blank answer")
            raise AppException(MSG_GRAPH_SEARCH_FAILED, status_code=500)
        self._log_done("ok", result.rows, result.truncated, ast, started)
        return GraphSearchResult("ok", answer, result.rows, result.truncated, labels, relationships)

    @staticmethod
    def _log_done(status: str, rows: int, truncated: bool, ast: QueryAST, started: float) -> None:
        logger.info("Graph search: status=%s rows=%d truncated=%s nodes=%d relationships=%d filters=%d seconds=%.2f",
                    status, rows, truncated, 1 + sum(t.to_is_new for t in ast.traversals), len(ast.traversals),
                    len(ast.filters), time.perf_counter() - started)

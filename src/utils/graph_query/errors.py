"""Errors of the pure graph-query steps (spec 12 FR-1).

Messages never carry question text, DSL values or LLM output: only step names and counts. The details
(``unknown_terms``, ``problems``) are kept on the exception for tests and callers, never logged.
"""


class GraphQueryError(ValueError):
    """Base class: the DSL could not be turned into a safe query."""

    def __init__(self, message: str = "graph query rejected", *, unknown_terms: list[str] | None = None,
                 problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.unknown_terms: list[str] = sorted(set(unknown_terms or []))
        self.problems: list[str] = list(problems or [])


class DSLParseError(GraphQueryError):
    """The LLM output is not a valid DSL document (step 2)."""


class OntologyValidationError(GraphQueryError):
    """The DSL uses unknown terms or breaks a validation rule (step 3)."""


class QueryPlanError(GraphQueryError):
    """The validated DSL cannot be planned, e.g. a disconnected pattern (step 4)."""

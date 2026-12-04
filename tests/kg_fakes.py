"""Test doubles and sample data for the knowledge-graph pipeline (spec 09 §8). No test calls OpenAI."""

import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

EMPTY_GRAPH = '{"nodes": [], "relationships": []}'


def neo4j_test_settings() -> tuple[str, str, str, str | None] | None:
    """``NEO4J_TEST_*`` settings, or ``None``.

    Tests wipe this database, so it must be a dedicated one: the app's own ``NEO4J_URL`` is refused.
    """
    url = os.getenv("NEO4J_TEST_URL", "").strip()
    user = os.getenv("NEO4J_TEST_USERNAME", "").strip()
    password = os.getenv("NEO4J_TEST_PASSWORD", "").strip()
    if not (url and user and password) or url == os.getenv("NEO4J_URL", "").strip():
        return None
    return url, user, password, os.getenv("NEO4J_TEST_DATABASE", "").strip() or None


class FakeLLMClient:
    """Stands in for ``LLMClient``. Thread-safe.

    Answers, in order of priority: a queued response (string or exception), ``handler(system, user)``, or
    ``default``. ``delay`` makes every call sleep first (for parallelism and timeout tests).
    """

    def __init__(self, *responses: str | BaseException, default: str = EMPTY_GRAPH) -> None:
        self.model = "fake-kg-model"
        self.calls: list[tuple[str, str]] = []
        self.max_tokens: list[int] = []
        self.responses: list[str | BaseException] = list(responses)
        self.handler: Callable[[str, str], str] | None = None
        self.default = default
        self.delay = 0.0
        self.started = threading.Event()
        self.started_at: float | None = None
        self._lock = threading.Lock()
        self._in_flight = 0

    def wait_idle(self, timeout: float = 5.0) -> None:
        """Wait for calls the pipeline abandoned at its deadline, so they don't outlive the test."""
        end = time.monotonic() + timeout
        while self._in_flight and time.monotonic() < end:
            time.sleep(0.01)
        time.sleep(0.05)  # let the worker finish logging after the call returns

    @property
    def users(self) -> list[str]:
        return [user for _, user in self.calls]

    def complete_json(self, system: str, user: str, *, max_tokens: int) -> str:
        with self._lock:
            self.calls.append((system, user))
            self.max_tokens.append(max_tokens)
            if self.started_at is None:
                self.started_at = time.monotonic()
            response = self.responses.pop(0) if self.responses else None
            self._in_flight += 1
        self.started.set()
        try:
            if self.delay:
                time.sleep(self.delay)
            if isinstance(response, BaseException):
                raise response
            if response is not None:
                return response
            if self.handler is not None:
                return self.handler(system, user)
            return self.default
        finally:
            with self._lock:
                self._in_flight -= 1


def node(ref: str, label: str, **properties: Any) -> dict:
    return {"ref": ref, "label": label, "properties": properties}


def rel(rel_type: str, from_ref: str, to_ref: str, **properties: Any) -> dict:
    return {"type": rel_type, "from": {"ref": from_ref}, "to": {"ref": to_ref}, "properties": properties}


def graph_json(nodes: list[dict] | None = None, relationships: list[dict] | None = None) -> str:
    return json.dumps({"nodes": nodes or [], "relationships": relationships or []})


def deal(ref: str = "d1", deal_id: str | None = "D-1", **overrides: Any) -> dict:
    properties = {"deal_id": deal_id, "name": "Cloud migration", "status": "Open", "deal_value": 1000.0,
                  "created_date": "2026-01-15", **overrides}
    return node(ref, "Deal", **{k: v for k, v in properties.items() if v is not ...})


def account(ref: str = "a1", account_id: str | None = "ACC-1", **overrides: Any) -> dict:
    return node(ref, "Account", **{"account_id": account_id, "name": "Acme", **overrides})


def deal_targets_account(**overrides: Any) -> str:
    """The AC-1 graph: one Deal, one Account, one TARGETS_ACCOUNT."""
    return graph_json([deal(**overrides), account()], [rel("TARGETS_ACCOUNT", "d1", "a1")])

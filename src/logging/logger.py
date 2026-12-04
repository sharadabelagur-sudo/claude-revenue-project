"""Root logging configuration. Call :func:`setup_logging` once at startup (it is idempotent)."""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path("logs")
LOG_FILE = LOG_DIR / "app.log"
LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


def setup_logging() -> None:
    """Log to the console and to a rotating ``logs/app.log``. Does nothing if already configured."""
    # pymongo's DEBUG command logs include full documents (e.g. password hashes). Never let them through.
    logging.getLogger("pymongo").setLevel(logging.INFO)
    # Same for the KG pipeline (spec 09 NFR-1): the neo4j driver logs Cypher parameters (document content)
    # and the openai client logs request options (prompts) at DEBUG.
    for name in ("neo4j", "openai", "httpcore"):
        logging.getLogger(name).setLevel(logging.INFO)

    root = logging.getLogger()
    if root.handlers:
        return

    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    formatter = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

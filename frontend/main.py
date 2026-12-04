"""NiceGUI entry point (port 8080).

Run with ``cd frontend && python main.py`` or ``python -m frontend.main``.
"""

import logging
import sys
from pathlib import Path

# Make the project root importable so ``frontend.*`` imports work when run from ``frontend/``.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from nicegui import ui  # noqa: E402

from frontend import config  # noqa: E402
from frontend.pages.chatbot import chatbot_page  # noqa: E402,F401  # registers /chatbot
from frontend.pages.index import index_page  # noqa: E402,F401  # registers /
from frontend.pages.login import login_page  # noqa: E402,F401  # registers /login
from frontend.pages.signup import signup_page  # noqa: E402,F401  # registers /signup
from frontend.pages.upload import upload_page  # noqa: E402,F401  # registers /upload

if __name__ in {'__main__', '__mp_main__'}:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    ui.run(
        title='Decision Intelligence',
        port=8080,
        reload=False,
        # app.storage.user holds the login token (login spec FR-6.2); fail fast if the secret is missing.
        storage_secret=config.require_storage_secret(config.STORAGE_SECRET),
    )

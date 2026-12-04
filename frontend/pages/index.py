"""Root page: ``/`` sends first-time visitors to the signup page."""

from fastapi.responses import RedirectResponse
from nicegui import ui

LANDING_ROUTE = '/signup'


@ui.page('/')
def index_page() -> RedirectResponse:
    """Redirect ``/`` to ``/signup`` on the server, before any page is rendered."""
    return RedirectResponse(LANDING_ROUTE)

"""Login page: ``/login`` (feature spec 02)."""

import logging
from dataclasses import dataclass

from nicegui import run, ui

from frontend.components.layout import standard_layout
from frontend.services.login_api import MSG_GENERIC_FAILURE, LoginResult, submit_login
from frontend.services.session import store_auth_session, store_browser_token
from frontend.services.validation import is_form_valid

logger = logging.getLogger(__name__)

PAGE_TITLE = 'Log In | Decision Intelligence'
SUCCESS_ROUTE = '/upload'
SIGNUP_ROUTE = '/signup'
SUBMIT_LABEL = 'Log In'
SUBMITTING_LABEL = 'Logging in…'


@dataclass
class _FormState:
    submitting: bool = False


async def remember_session(username: str, result: LoginResult) -> None:
    """Keep the access token server-side (spec 02 FR-6.2) and in the browser tab's session
    storage via the session helper (spec 04 FR-6.1). Never logged, never in a URL or rendered markup."""
    if result.access_token is None:
        return  # spec 04 FR-6.5: nothing is written, the redirect still happens
    store_auth_session(result.access_token, result.token_type, username)
    await store_browser_token(result.access_token, result.token_type)


def login_heading() -> None:
    """Card heading and muted subtitle (FR-3.1)."""
    with ui.column().classes('w-full gap-1'):
        ui.label('Log in').classes('text-slate-900 font-semibold text-xl')
        ui.label('Welcome back. Sign in to continue.').classes('text-slate-500 text-sm')


def signup_link() -> None:
    """Footer link to the signup page (FR-3.4)."""
    ui.link("Don't have an account? Sign up", SIGNUP_ROUTE) \
        .classes('text-sm text-blue-600 hover:text-blue-700 self-center no-underline') \
        .mark('signup-link')


def login_form() -> ui.card:
    """Build the login card, its inputs and the event wiring."""
    state = _FormState()

    with ui.card().props('flat').classes(
        'bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-sm gap-4'
    ).mark('login-card') as card:
        login_heading()

        username = ui.input('Username', on_change=lambda: on_field_change()) \
            .classes('w-full') \
            .props('outlined autofocus autocomplete=username') \
            .mark('username')
        password = ui.input('Password', password=True, password_toggle_button=True,
                            on_change=lambda: on_field_change()) \
            .classes('w-full') \
            .props('outlined autocomplete=current-password') \
            .mark('password')

        # Plain label (never ui.html); it only ever shows the fixed messages from login_api.
        error_label = ui.label('') \
            .classes('text-red-600 text-sm') \
            .props('role=alert aria-live=polite') \
            .mark('login-error')
        error_label.set_visibility(False)

        submit_button = ui.button(SUBMIT_LABEL, color=None, on_click=lambda: handle_submit()) \
            .classes('w-full bg-blue-600 text-white hover:bg-blue-700') \
            .props('unelevated no-caps') \
            .mark('login-submit')

        signup_link()

    def can_submit() -> bool:
        return not state.submitting and is_form_valid(username.value, password.value)

    def refresh_button() -> None:
        submit_button.set_enabled(can_submit())

    def show_error(message: str) -> None:
        error_label.set_text(message)
        error_label.set_visibility(True)

    def clear_error() -> None:
        error_label.set_text('')
        error_label.set_visibility(False)

    def set_busy(busy: bool) -> None:
        state.submitting = busy
        for field in (username, password):
            field.set_enabled(not busy)
        if busy:
            submit_button.set_text(SUBMITTING_LABEL)
            submit_button.props('loading')
        else:
            submit_button.set_text(SUBMIT_LABEL)
            submit_button.props(remove='loading')
        refresh_button()

    def on_field_change() -> None:
        clear_error()
        refresh_button()

    async def handle_submit() -> None:
        if not can_submit():  # blocks Enter on invalid input and any double submission (FR-5.4)
            return
        set_busy(True)
        clear_error()
        try:
            result = await run.io_bound(submit_login, username.value, password.value)
        except Exception as exc:  # pylint: disable=broad-except
            # Type name only: exception text may contain internal URLs (NFR-3).
            logger.error('Unexpected error while submitting login: %s', type(exc).__name__)
            result = LoginResult(ok=False, error=MSG_GENERIC_FAILURE)

        if result.ok:
            await remember_session(username.value, result)  # finishes before the redirect (spec 04 FR-7.1)
            ui.navigate.to(SUCCESS_ROUTE)  # stay busy so the form can't be resubmitted (FR-6.1)
            return

        set_busy(False)
        if result.invalid_credentials:
            # FR-7.3: keep the username, clear and refocus the password. Clearing fires
            # on_field_change (which hides the error), so the error is shown afterwards.
            password.set_value('')
            password.run_method('focus')
        show_error(result.error or MSG_GENERIC_FAILURE)

    for field in (username, password):
        field.on('keydown.enter', handle_submit)

    refresh_button()
    return card


@ui.page('/login', title=PAGE_TITLE)
def login_page() -> None:
    """Route handler: standard shell (header only) with the form centered."""
    content = standard_layout(show_drawer=False)
    with content:
        with ui.column().classes('w-full min-h-[calc(100vh-8rem)] items-center justify-center'):
            login_form()

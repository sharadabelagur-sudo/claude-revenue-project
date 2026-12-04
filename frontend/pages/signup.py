"""Signup page: ``/signup`` (feature spec 01)."""

import logging
from dataclasses import dataclass

from nicegui import run, ui

from frontend.components.layout import standard_layout
from frontend.services.session import clear_auth_session, store_auth_session
from frontend.services.signup_api import MSG_GENERIC_FAILURE, SignupResult, submit_signup
from frontend.services.validation import is_form_valid

logger = logging.getLogger(__name__)

PAGE_TITLE = 'Sign Up | Decision Intelligence'
SUCCESS_ROUTE = '/upload'
LOGIN_ROUTE = '/login'
SUBMIT_LABEL = 'Sign Up'
SUBMITTING_LABEL = 'Signing up…'


@dataclass
class _FormState:
    submitting: bool = False


def remember_session(username: str, result: SignupResult) -> None:
    """Replace the browser session with the token from a successful signup (FR-8).

    Any earlier session is always cleared, so a stale token from another user never survives
    a new signup; when the backend returned no token, nothing new is stored (FR-8.4).
    """
    if result.access_token is None:
        clear_auth_session()
        return
    store_auth_session(result.access_token, result.token_type, username)


def signup_heading() -> None:
    """Card heading and muted subtitle (FR-3.1)."""
    with ui.column().classes('w-full gap-1'):
        ui.label('Create an account').classes('text-slate-900 font-semibold text-xl')
        ui.label('Sign up to get started').classes('text-slate-500 text-sm')


def login_link() -> None:
    """Footer link to the login page, mirroring the signup link on /login."""
    ui.link('Already have an account? Log in', LOGIN_ROUTE) \
        .classes('text-sm text-blue-600 hover:text-blue-700 self-center no-underline') \
        .mark('login-link')


def signup_form() -> ui.card:
    """Build the signup card, its inputs and the event wiring."""
    state = _FormState()

    with ui.card().props('flat').classes(
        'bg-white shadow-sm border border-slate-200 rounded-lg p-6 w-full max-w-sm gap-4'
    ).mark('signup-card') as card:
        signup_heading()

        username = ui.input('Username', on_change=lambda: on_field_change()) \
            .classes('w-full') \
            .props('outlined autofocus autocomplete=username') \
            .mark('username')
        password = ui.input('Password', password=True, password_toggle_button=True,
                            on_change=lambda: on_field_change()) \
            .classes('w-full') \
            .props('outlined autocomplete=new-password') \
            .mark('password')

        # Plain label (never ui.html), so server messages are rendered as literal text.
        error_label = ui.label('') \
            .classes('text-red-600 text-sm') \
            .props('role=alert aria-live=polite') \
            .mark('signup-error')
        error_label.set_visibility(False)

        submit_button = ui.button(SUBMIT_LABEL, color=None, on_click=lambda: handle_submit()) \
            .classes('w-full bg-blue-600 text-white hover:bg-blue-700') \
            .props('unelevated no-caps') \
            .mark('signup-submit')

        login_link()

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
        if not can_submit():  # also blocks Enter on invalid input and double submission
            return
        set_busy(True)
        clear_error()
        try:
            result = await run.io_bound(submit_signup, username.value, password.value)
        except Exception:  # pylint: disable=broad-except
            logger.exception('Unexpected error while submitting signup')
            result = SignupResult(ok=False, error=MSG_GENERIC_FAILURE)

        if result.ok:
            remember_session(username.value, result)  # written before navigation (FR-6.1)
            ui.navigate.to(SUCCESS_ROUTE)  # stay busy so the form can't be resubmitted
            return

        set_busy(False)
        show_error(result.error or MSG_GENERIC_FAILURE)

    for field in (username, password):
        field.on('keydown.enter', handle_submit)

    refresh_button()
    return card


@ui.page('/signup', title=PAGE_TITLE)
def signup_page() -> None:
    """Route handler: standard shell (header only) with the form centered."""
    content = standard_layout(show_drawer=False)
    with content:
        with ui.column().classes('w-full min-h-[calc(100vh-8rem)] items-center justify-center'):
            signup_form()

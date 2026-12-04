"""Client-side validation rules shared by the signup and login forms (FR-4.1 in both specs).

Kept free of NiceGUI imports so it can be unit-tested without registering pages.
"""


def is_username_valid(username: str | None) -> bool:
    """A username is valid when it is not empty after trimming whitespace."""
    return isinstance(username, str) and bool(username.strip())


def is_password_valid(password: str | None) -> bool:
    """A password is valid when it is not empty. It is deliberately not trimmed."""
    return isinstance(password, str) and len(password) > 0


def is_form_valid(username: str | None, password: str | None) -> bool:
    """Return whether a username/password form may be submitted."""
    return is_username_valid(username) and is_password_valid(password)

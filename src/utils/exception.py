"""The single custom exception type for the backend (api-design.md §7)."""


class AppException(Exception):
    """A domain error carrying a user-safe message and the HTTP status code to return.

    ``headers`` are optional response headers, e.g. ``WWW-Authenticate`` on a 401 (login spec FR-2.4).
    """

    def __init__(self, message: str, status_code: int = 400, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.headers = headers

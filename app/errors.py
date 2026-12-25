class AppError(Exception):
    """Business error. The handler in main.py turns it into an HTTP response."""

    status_code = 400

    def __init__(self, message: str, details: list | None = None):
        super().__init__(message)
        self.message = message
        self.details = details


class NotFound(AppError):
    status_code = 404


class Conflict(AppError):
    status_code = 409


class InvalidFile(AppError):
    status_code = 422


class ProviderUnavailable(AppError):
    status_code = 503

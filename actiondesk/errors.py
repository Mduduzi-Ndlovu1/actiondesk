"""Domain errors mapped to HTTP responses in the API layer."""


class DeskError(Exception):
    code = "desk_error"
    status_code = 400

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFoundError(DeskError):
    code = "not_found"
    status_code = 404


class ConflictError(DeskError):
    code = "conflict"
    status_code = 409

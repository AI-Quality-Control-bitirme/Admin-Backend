class ConflictError(Exception):
    """The request conflicts with existing data, e.g. a duplicate e-mail."""


class ForbiddenError(Exception):
    """The signed-in user is not allowed to perform the requested operation."""


class NotFoundError(Exception):
    """The requested resource does not exist."""


class InvalidInputError(Exception):
    """The request is well formed but refers to a catalog entry that does not exist."""


class UpstreamUnavailableError(Exception):
    """A downstream service (e.g. the STT Service) could not be reached or failed."""


class UpstreamRejectedError(Exception):
    """A downstream service rejected the request; its status code and detail are kept."""

    def __init__(self, status_code: int, detail: object) -> None:
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail

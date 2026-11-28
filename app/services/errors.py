class ConflictError(Exception):
    """The request conflicts with existing data, e.g. a duplicate e-mail."""


class ForbiddenError(Exception):
    """The signed-in user is not allowed to perform the requested operation."""


class NotFoundError(Exception):
    """The requested resource does not exist."""

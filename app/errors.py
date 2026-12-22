"""Errors whose message is safe and useful to show to the user."""


class SDLCError(Exception):
    status_code = 400


class NotFoundError(SDLCError):
    status_code = 404


class ConflictError(SDLCError):
    status_code = 409


class UpstreamError(SDLCError):
    """GitHub, Jira or the model provider failed or refused the request."""

    status_code = 502

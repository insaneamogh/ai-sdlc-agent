"""Errors whose message is safe and useful to show to the user."""


class SDLCError(Exception):
    status_code = 400


class AuthError(SDLCError):
    status_code = 401


class NotFoundError(SDLCError):
    status_code = 404


class ConflictError(SDLCError):
    status_code = 409


class RateLimitedError(SDLCError):
    status_code = 429


class UpstreamError(SDLCError):
    """GitHub, Jira or the model provider failed or refused the request."""

    status_code = 502

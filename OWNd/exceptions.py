"""Typed exceptions for OpenWebNet connection, authentication, and protocol errors."""

from __future__ import annotations

from typing import Any


class OWNError(Exception):
    """Base exception for all OWNd errors."""

    def __init__(self, message: str = "OpenWebNet error", *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class OWNConnectionError(OWNError):
    """Socket or transport connection failure (refused, reset, EOF, or unavailable)."""


class OWNTimeoutError(OWNConnectionError):
    """Timed out during TCP connection, session negotiation, or command response."""


class OWNAuthError(OWNError):
    """Gateway authentication failed (missing password, invalid password, or rejected digest)."""


class OWNNackError(OWNError):
    """Gateway rejected a frame or negotiation step with NACK (``*#*0##``)."""

    def __init__(
        self,
        message: str = "Gateway rejected frame with NACK",
        *,
        frame: str = "",
        responses: list[Any] | None = None,
        reason: str | None = "nack",
        busy: bool = False,
    ) -> None:
        super().__init__(message, reason=reason)
        self.frame = frame
        self.responses: list[Any] = list(responses) if responses is not None else []
        self.busy: bool = busy


class OWNProtocolError(OWNError):
    """Invalid outbound OpenWebNet frame or unexpected signaling response."""

    def __init__(
        self,
        message: str = "Invalid or unexpected OpenWebNet frame",
        *,
        frame: str = "",
        reason: str | None = "protocol_error",
    ) -> None:
        super().__init__(message, reason=reason)
        self.frame = frame


def is_os_timeout_error(error: BaseException) -> bool:
    """Return True when ``error`` is an OS socket/driver ETIMEDOUT OSError rather than an asyncio deadline.

    In Python 3.11+, ``TimeoutError`` is a subclass of ``OSError`` and
    ``asyncio.TimeoutError is TimeoutError``. Deadlines raised by
    ``asyncio.wait_for`` / ``asyncio.timeout`` have ``errno is None``, whereas
    kernel socket/driver timeouts (e.g. Linux TCP keepalive ``ETIMEDOUT`` /
    Windows ``WSAETIMEDOUT`` after a gateway power cut) carry a non-``None``
    ``errno`` or ``winerror``.
    """
    return isinstance(error, TimeoutError) and (
        error.errno is not None or getattr(error, "winerror", None) is not None
    )


__all__ = [
    "OWNAuthError",
    "OWNConnectionError",
    "OWNError",
    "OWNNackError",
    "OWNProtocolError",
    "OWNTimeoutError",
    "is_os_timeout_error",
]

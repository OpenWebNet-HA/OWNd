"""Transport implementations for OpenWebNet connections."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .base import OWNTransport
from .tcp import AsyncTcpTransport

if TYPE_CHECKING:
    from .serial import AsyncSerialTransport

__all__ = ["AsyncSerialTransport", "AsyncTcpTransport", "OWNTransport"]


def __getattr__(name: str) -> Any:
    if name == "AsyncSerialTransport":
        from .serial import AsyncSerialTransport

        return AsyncSerialTransport
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

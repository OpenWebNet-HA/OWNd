"""Serial transport for USB OpenWebNet interfaces (BTicino 3578 / Legrand 088328)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import errno
import logging
import re
import sys
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from serialx import SerialException, SerialPortInfo

from ..connection import COMMAND_RESPONSE_MAX_FRAMES, COMMAND_TIMEOUT
from ..connection.command_session import (
    destructive_frame_error,
    destructive_frame_reason,
)
from ..exceptions import (
    OWNConnectionError,
    OWNError,
    OWNNackError,
    OWNProtocolError,
    OWNTimeoutError,
)
from ..message import OWNGatewayCommand, OWNGatewayEvent, OWNMessage, OWNSignaling
from ..message.base import OWNEvent, _has_zigbee_context
from ..profiles import Legrand3578Profile
from .base import OWNTransport

SEPARATOR = b"##"
READ_CHUNK_SIZE = 4096
MAX_RX_BUFFER = 65536
DEFAULT_BAUDRATE = 19200
BUSY_RETRY_DELAY = 0.5
BUSY_RETRY_MAX_ATTEMPTS = 3
DIM66_QUIET_WINDOW = 0.09
LATE_DIM66_ACK_GUARD = 0.015
STATUS_REPLY_ACK_WINDOW = 0.025
RECONNECT_BACKOFF_STEPS: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0, 10.0)
RawFrameCallback = Callable[[Literal["rx", "tx"], str], Any]

_BUSY_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (
        getattr(errno, "EBUSY", None),
        getattr(errno, "EAGAIN", None),
        getattr(errno, "EWOULDBLOCK", None),
    )
    if isinstance(code, int)
)

_LEADING_OCTETS_RE = re.compile(rb"^[0-9*]+")
_SENSITIVE_WIRE_BYTES_RE = re.compile(rb"(\*#13\*\*(?:10|12)\*)[0-9*]+")
_TRAILING_OPEN_SENSITIVE_BYTES_RE = re.compile(rb"(\*#13\*\*(?:10|12)\*)[0-9*]*\Z")
_SENSITIVE_WIRE_TEXT_RE = re.compile(r"(\*#13\*\*(?:10|12)\*)[0-9*]+")
_WHO2_UP_DOWN_PREFIX_RE = re.compile(r"^\*0*2\*0*[12]\*")


__all__ = [
    "AsyncSerialTransport",
    "BUSY_RETRY_DELAY",
    "BUSY_RETRY_MAX_ATTEMPTS",
    "DEFAULT_BAUDRATE",
    "DIM66_QUIET_WINDOW",
    "LATE_DIM66_ACK_GUARD",
    "MAX_RX_BUFFER",
    "READ_CHUNK_SIZE",
    "RECONNECT_BACKOFF_STEPS",
    "RawFrameCallback",
    "SEPARATOR",
    "STATUS_REPLY_ACK_WINDOW",
    "SerialException",
    "list_serial_ports",
    "open_serial_connection",
]


async def open_serial_connection(**kwargs: Any) -> tuple[Any, Any]:
    """Open an exclusive serial connection via ``serialx`` (imported lazily)."""
    from serialx import open_serial_connection as _serialx_open

    return await _serialx_open(**kwargs)


def list_serial_ports(**kwargs: Any) -> list[SerialPortInfo]:
    """Enumerate available serial ports via ``serialx`` (imported lazily)."""
    from serialx import list_serial_ports as _serialx_list_ports

    return _serialx_list_ports(**kwargs)


def __getattr__(name: str) -> Any:
    if name == "SerialException":
        from serialx import SerialException

        return SerialException
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _serial_exception_type() -> type[Exception]:
    """Return ``serialx.SerialException`` when loaded, else ``OSError``."""
    mod = sys.modules.get("serialx")
    exc_type = getattr(mod, "SerialException", None)
    if isinstance(exc_type, type) and issubclass(exc_type, Exception):
        return exc_type
    return OSError


def _initial_firmware(
    gateway: Any,
) -> tuple[str | None, tuple[int, int, int] | None]:
    """Extract initial firmware string and 3-int tuple from a gateway or profile."""
    raw_fw = getattr(gateway, "firmware_version", None)
    if not raw_fw:
        profile = getattr(gateway, "profile", None)
        raw_fw = getattr(profile, "firmware_version", None)
    if not isinstance(raw_fw, str) or not raw_fw.strip():
        return None, None
    fw_str = raw_fw.strip()
    parts = fw_str.split(".")
    if len(parts) == 3 and all(p.isascii() and p.isdigit() for p in parts):
        return fw_str, (int(parts[0]), int(parts[1]), int(parts[2]))
    return fw_str, None


def _zigbee_node_id(msg: OWNMessage) -> str | None:
    """Extract ZigBee node ID from ``<ADDR><UNIT>#9`` with or without gateway context."""
    if msg.zigbee_device_id is not None:
        return msg.zigbee_device_id
    w = msg.where
    if (
        isinstance(w, str)
        and 3 <= len(w) <= 12
        and w.isascii()
        and w.isdigit()
        and msg.where_param == ["9"]
        and 1 <= int(w[:-2]) <= 4294967295
    ):
        return w[:-2]
    return None


def _redact_wire_bytes(data: bytes) -> bytes:
    """Redact gateway IPv4 (DIM 10) and MAC/EUI-64 (DIM 12) octets in wire bytes."""
    return _SENSITIVE_WIRE_BYTES_RE.sub(rb"\1REDACTED", data)


def _redact_wire_text(text: str) -> str:
    """Redact gateway IPv4 (DIM 10) and MAC/EUI-64 (DIM 12) octets in wire text."""
    return _SENSITIVE_WIRE_TEXT_RE.sub(r"\1REDACTED", text)


class AsyncSerialTransport(OWNTransport):
    """Single-channel serial transport using ``serialx`` with in-band demux.

    Implements the ``serialx >= 1.8.2`` floor API (``open_serial_connection``
    with ``exclusive=True`` and default modem control lines) and the ZigBee
    USB interface handshake/demux semantics documented in ``openwebnet4j``
    ``USBConnector`` and Encyclopedia Machine KB claims ``ownkb:claim:c000652``,
    ``c000671``, ``c000674``, and ``c001825``.
    """

    def __init__(
        self,
        port: str,
        baudrate: int = DEFAULT_BAUDRATE,
        log_id: str | None = None,
        logger: logging.Logger | None = None,
        *,
        gateway: Any = None,
        busy_retry: bool = False,
        handshake: bool | None = None,
        reconnect: bool = True,
        auto_restore_supervisor: bool = True,
        on_state_change: Callable[[bool], Any] | None = None,
        raw_frame_callback: RawFrameCallback | None = None,
    ) -> None:
        super().__init__(
            log_id or f"[Legrand 3578 - {port}]",
            logger or logging.getLogger(__name__),
        )
        self.port = port
        self.baudrate = baudrate
        self._gateway: Any = gateway if gateway is not None else Legrand3578Profile()
        self._busy_retry = busy_retry
        self._handshake = (
            _has_zigbee_context(self._gateway) if handshake is None else handshake
        )
        self._reconnect = reconnect
        self._auto_restore_supervisor = auto_restore_supervisor
        self._on_state_change = on_state_change
        self._raw_frame_callback: RawFrameCallback | None = raw_frame_callback

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._supervisor_restore_task: asyncio.Task[None] | None = None
        self._connect_lock = asyncio.Lock()
        self._connect_seq: int = 0
        self._command_lock = asyncio.Lock()
        self._pending_future: (
            asyncio.Future[list[OWNMessage | str] | bool | None] | None
        ) = None
        self._pending_request: OWNMessage | None = None
        self._pending_frames: list[OWNMessage | str] = []
        self._pending_busy = False
        self._pending_nack = False
        self._pending_status_ack_window: float = STATUS_REPLY_ACK_WINDOW
        self._scan_pending_supervisor = False
        self._dim66_quiet_handle: asyncio.TimerHandle | None = None
        self._status_reply_quiet_handle: asyncio.TimerHandle | None = None
        self._orphan_dim66_ack_until: float = 0.0
        self._rx_buf = bytearray()
        self._redact_tail: bytes = b""
        self._redact_in_dim_payload = False

        init_fw_str, init_fw_tuple = _initial_firmware(self._gateway)
        self._firmware_version: str | None = init_fw_str
        self._firmware_tuple: tuple[int, int, int] | None = init_fw_tuple
        self._ieee_address: str | None = None
        self._connected = False
        self._handshaking = False
        self._stopping = False
        self._auto_reconnect_enabled = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def transport_type(self) -> str:
        return "serial"

    @property
    def ieee_address(self) -> str | None:
        """Return the gateway IEEE EUI-64 address learned during handshake."""
        return self._ieee_address

    @property
    def firmware_version(self) -> str | None:
        """Return the gateway firmware version string learned during handshake."""
        return self._firmware_version

    @property
    def firmware_version_tuple(self) -> tuple[int, int, int] | None:
        """Return the gateway firmware version tuple learned during handshake."""
        return self._firmware_tuple

    @property
    def raw_frame_callback(self) -> RawFrameCallback | None:
        """Return the optional raw wire-frame tap callback."""
        return self._raw_frame_callback

    @raw_frame_callback.setter
    def raw_frame_callback(self, callback: RawFrameCallback | None) -> None:
        self._raw_frame_callback = callback

    @property
    def gateway(self) -> Any:
        """Return the gateway profile or handle used for frame parsing."""
        return self._gateway

    @gateway.setter
    def gateway(self, value: Any) -> None:
        self._gateway = value

    def _set_connected(self, value: bool) -> None:
        if value == self._connected:
            return
        self._connected = value
        if self._on_state_change is not None:
            try:
                self._on_state_change(value)
            except Exception:  # noqa: BLE001
                self._logger.exception(
                    "%s on_state_change callback failed.", self.log_id
                )

    def _emit_raw_frame(self, direction: Literal["rx", "tx"], raw: str) -> None:
        if self._raw_frame_callback is not None:
            try:
                self._raw_frame_callback(direction, raw)
            except Exception:  # noqa: BLE001
                self._logger.exception(
                    "%s raw_frame_callback failed.", self.log_id
                )

    def _parse_frame(self, frame: str) -> OWNMessage | None:
        try:
            return OWNMessage.parse(frame, gateway=self._gateway)
        except (ValueError, IndexError, TypeError):
            return None

    def _classify_open_error(self, error: Exception) -> OWNConnectionError:
        for candidate in (
            error,
            getattr(error, "__cause__", None),
            getattr(error, "__context__", None),
        ):
            if isinstance(candidate, BlockingIOError) or (
                getattr(candidate, "errno", None) in _BUSY_ERRNOS
            ):
                return OWNConnectionError(
                    f"Serial port {self.port} is busy ({error})",
                    reason="port_busy",
                )
        return OWNConnectionError(
            f"Could not open serial port {self.port}: {error}",
            reason="cannot_connect",
        )

    async def _close_streams(self) -> None:
        reader_task = self._reader_task
        writer = self._writer
        self._reader_task = None
        self._reader = None
        self._writer = None
        if reader_task is not None and reader_task is not asyncio.current_task():
            reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)

        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError, _serial_exception_type()):
                await writer.wait_closed()

    async def _run_handshake(self) -> bool:
        self._firmware_version = None
        self._firmware_tuple = None
        self._ieee_address = None

        keep = await self.send(OWNGatewayCommand.keep_connect())
        if not keep:
            if self._writer is None or self._stopping:
                return False
            err = OWNProtocolError(
                f"No OpenZigBee interface response on {self.port}",
                frame="*13*60*##",
                reason="no_zigbee_interface",
            )
            self._last_error = err
            self._logger.error("%s %s", self.log_id, err)
            return False

        fw_resp = await self.send(
            OWNGatewayCommand.request_firmware_version(), is_status_request=True
        )
        if fw_resp is None:
            return False
        if isinstance(fw_resp, list):
            for item in fw_resp:
                if (
                    isinstance(item, OWNGatewayEvent)
                    and item.firmware_version is not None
                ):
                    self._firmware_version = item.firmware_version
                    self._firmware_tuple = item.firmware_version_tuple
                    break

        sup_resp = await self.send(OWNGatewayCommand.enable_supervisor())
        if sup_resp is None:
            return False

        ieee_resp = await self.send(
            OWNGatewayCommand("*#13**12##"), is_status_request=True
        )
        if ieee_resp is None:
            return False
        if isinstance(ieee_resp, list):
            for item in ieee_resp:
                if (
                    isinstance(item, OWNGatewayEvent)
                    and item.ieee_address is not None
                ):
                    self._ieee_address = item.ieee_address
                    break

        self._last_error = None
        return True

    async def _open_and_handshake(self, *, raise_on_error: bool = False) -> bool:
        attempt_seq = self._connect_seq
        if (
            self._reader is not None
            or self._writer is not None
            or self._reader_task is not None
        ):
            await self._close_streams()

        self._last_error = None
        try:
            reader, writer = await open_serial_connection(
                url=self.port,
                baudrate=self.baudrate,
                exclusive=True,
            )
        except (OSError, _serial_exception_type(), TimeoutError, ValueError) as error:
            err = self._classify_open_error(error)
            self._last_error = err
            self._logger.error(
                "%s Could not open serial port %s: %s", self.log_id, self.port, error
            )
            if raise_on_error:
                raise err from error
            return False

        if self._stopping or attempt_seq != self._connect_seq:
            writer.close()
            with contextlib.suppress(OSError, _serial_exception_type()):
                await writer.wait_closed()
            closed_err = OWNConnectionError(
                f"Serial connection closed while opening {self.port}",
                reason="connection_closed",
            )
            self._last_error = closed_err
            if raise_on_error:
                raise closed_err
            return False

        self._reader, self._writer = reader, writer
        self._reader_task = asyncio.create_task(self._read_loop())
        self._handshaking = True
        try:
            if self._handshake and not await self._run_handshake():
                handshake_err = self._last_error
                await self._close_streams()
                self._last_error = handshake_err
                if raise_on_error and handshake_err is not None:
                    raise handshake_err
                return False
        except asyncio.CancelledError:
            await self._close_streams()
            raise
        finally:
            self._handshaking = False

        if self._stopping or self._writer is None or attempt_seq != self._connect_seq:
            abort_err = self._last_error or OWNConnectionError(
                f"Serial connection closed during handshake on {self.port}",
                reason="connection_closed",
            )
            await self._close_streams()
            self._last_error = abort_err
            if raise_on_error:
                raise abort_err
            return False

        self._auto_reconnect_enabled = self._reconnect
        self._set_connected(True)
        return True

    async def connect(self, *, raise_on_error: bool = False) -> bool:
        async with self._connect_lock:
            if self._connected:
                return True
            reconnect_task = self._reconnect_task
            self._reconnect_task = None
            if reconnect_task is not None and reconnect_task is not asyncio.current_task():
                reconnect_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reconnect_task
            self._auto_reconnect_enabled = False
            self._stopping = False
            self._connect_seq += 1
            return await self._open_and_handshake(raise_on_error=raise_on_error)

    async def _reconnect_loop(self) -> None:
        attempt = 0
        try:
            while not self._stopping and self._auto_reconnect_enabled:
                delay = RECONNECT_BACKOFF_STEPS[
                    min(attempt, len(RECONNECT_BACKOFF_STEPS) - 1)
                ]
                attempt += 1
                await asyncio.sleep(delay)
                if self._stopping or not self._auto_reconnect_enabled:
                    return
                if await self._open_and_handshake(raise_on_error=False):
                    return
        except asyncio.CancelledError:
            raise

    async def _restore_supervisor(self) -> None:
        try:
            if self._connected:
                await self.send(OWNGatewayCommand.enable_supervisor())
        except Exception:  # noqa: BLE001
            self._logger.debug("%s Failed to restore ZigBee supervisor.", self.log_id)

    def _redact_rx_chunk(self, chunk: bytes) -> bytes:
        """Redact DIM 10 / DIM 12 octets across arbitrary raw serial chunk splits."""
        prefix = b""
        rest = chunk
        if self._redact_in_dim_payload:
            lead = _LEADING_OCTETS_RE.match(rest)
            if lead is not None:
                prefix = b"REDACTED"
                rest = rest[lead.end() :]
                if not rest:
                    return prefix
            self._redact_in_dim_payload = False

        combined = self._redact_tail + rest
        tail_len = len(self._redact_tail)
        open_match = _TRAILING_OPEN_SENSITIVE_BYTES_RE.search(combined)
        if open_match is not None:
            head = _SENSITIVE_WIRE_BYTES_RE.sub(
                rb"\1REDACTED", combined[: open_match.start()]
            )
            replacement = open_match.group(1) + (
                b"REDACTED" if open_match.end() > open_match.end(1) else b""
            )
            redacted = head + replacement
            self._redact_in_dim_payload = True
            self._redact_tail = b""
            return prefix + redacted[tail_len:]

        redacted = _SENSITIVE_WIRE_BYTES_RE.sub(rb"\1REDACTED", combined)
        self._redact_tail = redacted[-8:]
        return prefix + redacted[tail_len:]

    def _log_unterminated_rx_buffer(self) -> None:
        if self._rx_buf and self._logger.isEnabledFor(logging.DEBUG):
            self._logger.debug(
                "%s Serial RX partial/unterminated buffer (%d B): %r",
                self.log_id,
                len(self._rx_buf),
                _redact_wire_bytes(bytes(self._rx_buf)),
            )

    def _resync_corrupted_frame(self, frame: str) -> str:
        """Salvage a valid trailing frame when a corrupted predecessor lost its ``##``."""
        if self._parse_frame(frame) is not None:
            return frame
        pos = 1
        while (idx := frame.find("*", pos)) != -1:
            pos = idx + 1
            cand_text = frame[idx:]
            cand = self._parse_frame(cand_text)
            if cand is not None and (
                (frame[idx - 1] == "#" and not frame.startswith("*#", idx))
                or (isinstance(cand, OWNSignaling) and frame.startswith("*#*", idx))
                or cand.is_zigbee
                or (cand.who == 13 and cand.where == "")
            ):
                corrupted_prefix = frame[:idx]
                if self._logger.isEnabledFor(logging.DEBUG):
                    self._logger.debug(
                        "%s Discarding corrupted serial RX prefix `%s` before `%s`.",
                        self.log_id,
                        _redact_wire_text(corrupted_prefix),
                        _redact_wire_text(cand_text),
                    )
                self._emit_raw_frame("rx", corrupted_prefix)
                return cand_text
        return frame

    async def _read_loop(self) -> None:
        reader = self._reader
        writer = self._writer
        assert reader is not None
        self._rx_buf.clear()
        self._redact_tail = b""
        self._redact_in_dim_payload = False
        cancelled = False
        try:
            while not self._stopping:
                chunk = await reader.read(READ_CHUNK_SIZE)
                if not chunk:
                    raise asyncio.IncompleteReadError(bytes(self._rx_buf), None)
                if self._logger.isEnabledFor(logging.DEBUG):
                    self._logger.debug(
                        "%s Serial RX raw (%d B): %r",
                        self.log_id,
                        len(chunk),
                        self._redact_rx_chunk(chunk),
                    )
                self._rx_buf.extend(chunk)
                while (sep_idx := self._rx_buf.find(SEPARATOR)) != -1:
                    end_idx = sep_idx + len(SEPARATOR)
                    raw_slice = bytes(self._rx_buf[:end_idx])
                    del self._rx_buf[:end_idx]
                    frame = raw_slice.decode(errors="replace").strip()
                    if frame == "##":
                        continue
                    if not frame.startswith("*") and "*" in frame:
                        star_idx = frame.index("*")
                        noise_prefix = frame[:star_idx].strip()
                        if self._logger.isEnabledFor(logging.DEBUG):
                            self._logger.debug(
                                "%s Discarding serial RX noise prefix `%s`.",
                                self.log_id,
                                _redact_wire_text(noise_prefix),
                            )
                        self._emit_raw_frame("rx", noise_prefix)
                        frame = frame[star_idx:]
                    if frame.startswith("*"):
                        frame = self._resync_corrupted_frame(frame)
                    self._process_frame(frame)
                if len(self._rx_buf) > MAX_RX_BUFFER:
                    raise asyncio.LimitOverrunError(
                        "Separator is not found, and chunk exceed the limit",
                        len(self._rx_buf),
                    )
        except asyncio.CancelledError:
            cancelled = True
            raise
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            OSError,
            _serial_exception_type(),
        ) as error:
            if not self._stopping:
                self._logger.warning(
                    "%s Serial connection lost: %s", self.log_id, error
                )
        finally:
            self._log_unterminated_rx_buffer()
            self._rx_buf.clear()
            self._redact_tail = b""
            self._redact_in_dim_payload = False
            self._cancel_dim66_quiet_window()
            self._cancel_status_reply_window()
            self._set_connected(False)
            if self._reader is reader:
                self._reader = None
            if self._writer is writer:
                self._writer = None
            if writer is not None:
                writer.close()
            pending = self._pending_future
            if pending is not None and not pending.done():
                pending.set_result(None)
            if (
                not cancelled
                and not self._stopping
                and not self._handshaking
                and self._auto_reconnect_enabled
                and (self._reconnect_task is None or self._reconnect_task.done())
            ):
                self._reconnect_task = asyncio.create_task(self._reconnect_loop())

    def _cancel_dim66_quiet_window(self) -> None:
        handle = self._dim66_quiet_handle
        self._dim66_quiet_handle = None
        if handle is not None:
            handle.cancel()

    def _finish_dim66_quiet_window(
        self,
        target_future: asyncio.Future[list[OWNMessage | str] | bool | None],
    ) -> None:
        self._dim66_quiet_handle = None
        if target_future is self._pending_future and not target_future.done():
            target_future.set_result(list(self._pending_frames) or True)

    def _cancel_status_reply_window(self) -> None:
        handle = self._status_reply_quiet_handle
        self._status_reply_quiet_handle = None
        if handle is not None:
            handle.cancel()

    def _finish_status_reply_window(
        self,
        target_future: asyncio.Future[list[OWNMessage | str] | bool | None],
    ) -> None:
        self._status_reply_quiet_handle = None
        if target_future is self._pending_future and not target_future.done():
            target_future.set_result(list(self._pending_frames) or True)

    def _apply_rx_quirks(
        self, raw_frame: str, parsed: OWNMessage | None
    ) -> OWNMessage | None:
        """Apply bidirectional WHO 2 Up/Down swap on RX for ZigBee ``fw <= (1, 2, 0)``."""
        if (
            self._firmware_tuple is not None
            and self._firmware_tuple <= (1, 2, 0)
            and _has_zigbee_context(self._gateway)
            and parsed is not None
            and parsed.who == 2
            and parsed.dimension is None
            and not parsed.what_param
            and parsed.what in (1, 2)
        ):
            swapped_what = 2 if parsed.what == 1 else 1
            rewritten = _WHO2_UP_DOWN_PREFIX_RE.sub(
                f"*2*{swapped_what}*",
                raw_frame,
                count=1,
            )
            return self._parse_frame(rewritten)
        return parsed

    def _apply_tx_quirks(self, text: str, msg_obj: OWNMessage) -> str:
        """Apply bidirectional WHO 2 Up/Down swap on TX for ZigBee ``fw <= (1, 2, 0)``."""
        if (
            self._firmware_tuple is not None
            and self._firmware_tuple <= (1, 2, 0)
            and _has_zigbee_context(self._gateway)
            and msg_obj.who == 2
            and msg_obj.dimension is None
            and not msg_obj.what_param
            and msg_obj.what in (1, 2)
        ):
            swapped_what = 2 if msg_obj.what == 1 else 1
            return _WHO2_UP_DOWN_PREFIX_RE.sub(
                f"*2*{swapped_what}*",
                text,
                count=1,
            )
        return text

    def _matches_status_reply_quirk(
        self, request: OWNMessage | None, parsed: OWNMessage | None
    ) -> bool:
        """True when a WHO 1/2 status frame completes a pending status request on ``fw <= 1.2.3``."""
        if request is None or parsed is None:
            return False
        if (
            request.who not in (1, 2)
            or not request.is_status_request
            or parsed.dimension is not None
        ):
            return False
        return (
            parsed.who == request.who
            and parsed.where == request.where
            and parsed.where_param == request.where_param
        )

    def _matches_pending_request(
        self, request: Any, parsed: OWNMessage | None
    ) -> bool:
        """Decide whether an inbound dimension frame belongs to the pending request."""
        if request is None or not isinstance(request, OWNMessage):
            return True
        if parsed is None or parsed.who != request.who:
            return False
        if request.who == 13 and request.dimension == 66:
            if parsed.dimension != 66:
                return False
            req_idx = (
                request.dimension_param[0]
                if request.dimension_param
                else (request.dimension_value[0] if request.dimension_value else None)
            )
            if req_idx is not None and req_idx.isascii() and req_idx.isdigit():
                parsed_idx = getattr(parsed, "zigbee_product_index", None)
                if isinstance(parsed_idx, int):
                    return parsed_idx == int(req_idx)
                return False
            req_node = _zigbee_node_id(request)
            if req_node is not None:
                return _zigbee_node_id(parsed) == req_node
            return (
                parsed.where == request.where
                and parsed.where_param == request.where_param
            )
        if request.who == 13 and request.dimension == 73:
            if parsed.dimension != 73:
                return False
            req_idx73 = (
                request.dimension_param[0]
                if request.dimension_param
                else (request.dimension_value[0] if request.dimension_value else None)
            )
            if req_idx73 is not None:
                parsed_idx73 = (
                    parsed.dimension_param[0]
                    if parsed.dimension_param
                    else (
                        parsed.dimension_value[0]
                        if len(parsed.dimension_value) >= 2
                        else None
                    )
                )
                return parsed_idx73 == req_idx73
            return (
                parsed.where == request.where
                and parsed.where_param == request.where_param
            )
        if not request.is_request and request.dimension is None:
            return False
        if parsed.where != request.where or parsed.where_param != request.where_param:
            return False
        if request.dimension is not None:
            if request.who == 1 and request.dimension == 1:
                return parsed.dimension in (1, 4)
            return parsed.dimension == request.dimension
        if request.who in (1, 2) and (
            request.is_zigbee
            or (bool(request.where_param) and request.where_param[-1] == "9")
        ):
            return False
        return True

    def _process_frame(self, raw_frame: str) -> None:
        if self._logger.isEnabledFor(logging.DEBUG):
            self._logger.debug(
                "%s Serial RX frame: %s",
                self.log_id,
                _redact_wire_text(raw_frame),
            )
        self._emit_raw_frame("rx", raw_frame)
        parsed = self._parse_frame(raw_frame)
        pending = self._pending_future

        if isinstance(parsed, OWNSignaling):
            if self._orphan_dim66_ack_until > 0.0:
                now_mono = asyncio.get_running_loop().time()
                orphan_deadline = self._orphan_dim66_ack_until
                if now_mono < orphan_deadline:
                    if parsed.is_busy_nack():
                        self._orphan_dim66_ack_until = now_mono + LATE_DIM66_ACK_GUARD
                        self._logger.debug(
                            "%s Absorbing trailing BUSY for late DIM 66 frame.",
                            self.log_id,
                        )
                        return
                    self._orphan_dim66_ack_until = 0.0
                    if parsed.is_ack() or parsed.is_nack():
                        self._logger.debug(
                            "%s Absorbing trailing signaling `%s` for late DIM 66 frame.",
                            self.log_id,
                            raw_frame,
                        )
                        return
                else:
                    self._orphan_dim66_ack_until = 0.0
            if pending is None or pending.done():
                self._logger.debug(
                    "%s Ignoring stray signaling frame `%s`.", self.log_id, raw_frame
                )
                return
            if parsed.is_busy_nack():
                self._pending_busy = True
                return
            self._cancel_status_reply_window()
            if parsed.is_ack():
                if (
                    self._pending_request is not None
                    and self._pending_request.who == 13
                    and self._pending_request.dimension == 66
                    and DIM66_QUIET_WINDOW > 0
                ):
                    self._cancel_dim66_quiet_window()
                    self._dim66_quiet_handle = asyncio.get_running_loop().call_later(
                        DIM66_QUIET_WINDOW,
                        self._finish_dim66_quiet_window,
                        pending,
                    )
                    return
                pending.set_result(list(self._pending_frames) or True)
            elif parsed.is_nack():
                self._cancel_dim66_quiet_window()
                self._pending_nack = True
                pending.set_result(None)
            else:
                self._cancel_dim66_quiet_window()
                pending.set_result(None)
            return

        is_status_frame = raw_frame.startswith("*") and not raw_frame.startswith("*#")
        if is_status_frame:
            parsed = self._apply_rx_quirks(raw_frame, parsed)
            is_reply = (
                pending is not None
                and not pending.done()
                and not self._pending_busy
                and self._matches_status_reply_quirk(self._pending_request, parsed)
            )
            if is_reply and isinstance(parsed, OWNEvent):
                parsed._mark_status_reply()
            message: OWNMessage | str = parsed if parsed is not None else raw_frame
            self.notify_listeners(message)
            if (
                is_reply
                and pending is not None
                and self._firmware_tuple is not None
                and self._firmware_tuple <= (1, 2, 3)
            ):
                self._cancel_status_reply_window()
                self._status_reply_quiet_handle = asyncio.get_running_loop().call_later(
                    self._pending_status_ack_window,
                    self._finish_status_reply_window,
                    pending,
                )
            return

        if (
            pending is not None
            and not pending.done()
            and self._matches_pending_request(self._pending_request, parsed)
        ):
            self._orphan_dim66_ack_until = 0.0
            self._cancel_dim66_quiet_window()
            if len(self._pending_frames) >= COMMAND_RESPONSE_MAX_FRAMES:
                pending.set_exception(
                    TimeoutError(
                        f"command response exceeded {COMMAND_RESPONSE_MAX_FRAMES} frames"
                    )
                )
                return
            self._pending_frames.append(parsed if parsed is not None else raw_frame)
            return

        if (
            parsed is not None
            and parsed.who == 13
            and parsed.dimension == 66
            and not parsed.is_request
            and LATE_DIM66_ACK_GUARD > 0
        ):
            with contextlib.suppress(RuntimeError):
                self._orphan_dim66_ack_until = (
                    asyncio.get_running_loop().time() + LATE_DIM66_ACK_GUARD
                )

        if (
            self._scan_pending_supervisor
            and parsed is not None
            and parsed.who == 13
            and parsed.dimension == 67
            and not parsed.is_request
        ):
            self._scan_pending_supervisor = False
            if self._connected and (
                self._supervisor_restore_task is None
                or self._supervisor_restore_task.done()
            ):
                self._supervisor_restore_task = asyncio.create_task(
                    self._restore_supervisor()
                )

        self.notify_listeners(parsed if parsed is not None else raw_frame)

    async def send(
        self,
        message: str | OWNMessage,
        is_status_request: bool = False,
        *,
        raise_on_error: bool = False,
        timeout: float | None = None,
    ) -> list[OWNMessage | str] | bool | None:
        del is_status_request
        if not (self._connected or self._handshaking) or self._writer is None:
            raise RuntimeError("Serial transport is not connected")

        # Serialised once, terminator included: the frame checked is the
        # frame parsed, logged and written.
        text = str(message)
        if not text.endswith("##"):
            text += "##"
        safe_text = _redact_wire_text(text)

        effective_timeout = COMMAND_TIMEOUT if timeout is None else timeout
        max_attempts = BUSY_RETRY_MAX_ATTEMPTS if self._busy_retry else 1

        async with self._command_lock:
            self._last_error = None
            reason = destructive_frame_reason(text)
            if reason is not None:
                err: OWNError = destructive_frame_error(safe_text, reason)
                self._last_error = err
                self._logger.error(
                    "%s Refusing to send `%s`: %s.",
                    self.log_id,
                    safe_text,
                    reason,
                )
                if raise_on_error:
                    raise err
                return None
            msg_obj = (
                message
                if isinstance(message, OWNMessage)
                else self._parse_frame(text)
            )
            if (
                msg_obj is None
                or not msg_obj.is_valid
                or isinstance(msg_obj, OWNSignaling)
            ):
                err = OWNProtocolError(
                    f"Invalid OpenWebNet frame `{safe_text}`",
                    frame=safe_text,
                    reason="invalid_frame",
                )
                self._last_error = err
                self._logger.error(
                    "%s Refusing to send invalid OpenWebNet frame `%s`.",
                    self.log_id,
                    safe_text,
                )
                if raise_on_error:
                    raise err
                return None

            for attempt in range(1, max_attempts + 1):
                if (
                    not (self._connected or self._handshaking)
                    or self._writer is None
                    or self._stopping
                ):
                    err = OWNConnectionError(
                        f"Serial connection lost before sending `{safe_text}`",
                        reason="connection_lost",
                    )
                    self._last_error = err
                    if raise_on_error:
                        raise err
                    return None

                loop = asyncio.get_running_loop()
                self._orphan_dim66_ack_until = 0.0
                self._pending_future = loop.create_future()
                self._pending_request = msg_obj
                self._pending_frames = []
                self._pending_busy = False
                self._pending_nack = False
                self._pending_status_ack_window = min(
                    STATUS_REPLY_ACK_WINDOW, max(0.001, effective_timeout * 0.5)
                )

                try:
                    wire_text = self._apply_tx_quirks(text, msg_obj)
                    wire_bytes = wire_text.encode()
                    self._emit_raw_frame("tx", wire_text)
                    if msg_obj.who == 13 and msg_obj.what == 66:
                        self._scan_pending_supervisor = False
                    if self._logger.isEnabledFor(logging.DEBUG):
                        self._logger.debug(
                            "%s Serial TX raw (%d B): %r",
                            self.log_id,
                            len(wire_bytes),
                            _redact_wire_bytes(wire_bytes),
                        )
                    self._writer.write(wire_bytes)
                    await self._writer.drain()
                    result = await asyncio.wait_for(
                        self._pending_future, timeout=effective_timeout
                    )
                    if result is not None:
                        if (
                            self._auto_restore_supervisor
                            and msg_obj.who == 13
                            and msg_obj.what == 65
                        ):
                            self._scan_pending_supervisor = True
                        return result

                    if self._pending_nack:
                        if self._pending_busy:
                            if attempt < max_attempts:
                                self._logger.debug(
                                    "%s Gateway busy (`*#*6##` + `*#*0##`) on `%s`; retrying in %.1fs (%d/%d).",
                                    self.log_id,
                                    safe_text,
                                    BUSY_RETRY_DELAY,
                                    attempt,
                                    max_attempts,
                                )
                            else:
                                self._logger.warning(
                                    "%s Gateway busy (`*#*6##` + `*#*0##`) rejected `%s`.",
                                    self.log_id,
                                    safe_text,
                                )
                                err = OWNNackError(
                                    f"Gateway busy (NACK) for `{safe_text}`",
                                    frame=safe_text,
                                    responses=list(self._pending_frames),
                                    reason="busy_nack",
                                    busy=True,
                                )
                                self._last_error = err
                                if raise_on_error:
                                    raise err
                                return None
                        else:
                            err = OWNNackError(
                                f"Gateway rejected message `{safe_text}` with NACK",
                                frame=safe_text,
                                responses=list(self._pending_frames),
                                reason="nack",
                                busy=False,
                            )
                            self._last_error = err
                            if raise_on_error:
                                raise err
                            return None
                    else:
                        if (
                            not (self._connected or self._handshaking)
                            or self._writer is None
                            or self._stopping
                        ):
                            err = OWNConnectionError(
                                f"Serial connection lost before acknowledgement of `{safe_text}`",
                                reason="connection_lost",
                            )
                        else:
                            err = OWNProtocolError(
                                f"Unexpected signaling response to `{safe_text}`",
                                frame=safe_text,
                                reason="protocol_error",
                            )
                        self._last_error = err
                        if raise_on_error:
                            raise err
                        return None

                except TimeoutError as error:
                    self._log_unterminated_rx_buffer()
                    self._logger.warning(
                        "%s Timed out waiting for serial response to `%s`.",
                        self.log_id,
                        safe_text,
                    )
                    err = OWNTimeoutError(
                        f"Timed out waiting for serial response to `{safe_text}`",
                        reason="command_timeout",
                    )
                    self._last_error = err
                    if raise_on_error:
                        raise err from error
                    return None
                except (OSError, _serial_exception_type()) as error:
                    self._logger.warning(
                        "%s Serial write failed for `%s`: %s",
                        self.log_id,
                        safe_text,
                        error,
                    )
                    err = OWNConnectionError(
                        f"Serial write failed for `{safe_text}` ({error})",
                        reason="connection_lost",
                    )
                    self._last_error = err
                    if raise_on_error:
                        raise err from error
                    return None
                finally:
                    self._cancel_dim66_quiet_window()
                    self._cancel_status_reply_window()
                    self._pending_future = None
                    self._pending_request = None
                    self._pending_frames = []
                    self._pending_busy = False
                    self._pending_nack = False

                await asyncio.sleep(BUSY_RETRY_DELAY)

        return None  # pragma: no cover

    async def disconnect(self) -> None:
        self._connect_seq += 1
        self._stopping = True
        self._auto_reconnect_enabled = False
        self._scan_pending_supervisor = False
        self._orphan_dim66_ack_until = 0.0
        self._cancel_dim66_quiet_window()
        self._cancel_status_reply_window()

        reconnect_task = self._reconnect_task
        self._reconnect_task = None
        if reconnect_task is not None and reconnect_task is not asyncio.current_task():
            reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reconnect_task

        restore_task = self._supervisor_restore_task
        self._supervisor_restore_task = None
        if restore_task is not None and restore_task is not asyncio.current_task():
            restore_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await restore_task

        self._set_connected(False)

        pending = self._pending_future
        if pending is not None and not pending.done():
            pending.set_result(None)

        await self._close_streams()

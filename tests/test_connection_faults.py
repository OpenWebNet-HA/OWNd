"""Exhaustive tests for connection edge cases, fault recovery, and negotiation branches."""
from __future__ import annotations

import asyncio
import errno
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from OWNd.connection import (
    CONNECT_TIMEOUT,
    MAX_CONNECT_ATTEMPTS,
    NEGOTIATION_MAX_FRAMES,
    OWNCommandSession,
    OWNEventSession,
    OWNGateway,
    OWNSession,
    OWNSignaling,
    RECONNECT_PAUSE,
    RECONNECT_PAUSE_FATAL,
    _FATAL_NEGOTIATION_ERRORS,
)
from OWNd.exceptions import (
    OWNConnectionError,
    OWNTimeoutError,
    is_os_timeout_error,
)
from OWNd.transport.serial import AsyncSerialTransport


class FakeWriter:
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.closed = False
        self._sock: MagicMock | None = MagicMock()

    def write(self, data: bytes) -> None:
        self.written.append(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def get_extra_info(self, name: str):
        if name == "socket":
            return self._sock
        return None


def make_fault_session(
    session_type: type[OWNSession] = OWNSession,
    password: str | None = "12345",
    model: str = "Test",
) -> tuple[OWNSession, FakeWriter]:
    gateway = OWNGateway(
        {
            "address": "192.0.2.1",
            "port": 20000,
            "password": password,
            "modelName": model,
        }
    )
    session = session_type(gateway=gateway)
    try:
        session._stream_reader = asyncio.StreamReader()
    except RuntimeError:
        session._stream_reader = MagicMock()
    writer = FakeWriter()
    session._stream_writer = writer  # type: ignore[assignment]
    return session, writer


class TestConnectionFaults:
    """Target all uncovered branches in OWNd.connection."""

    @pytest.mark.asyncio
    async def test_get_first_available_gateway_empty(self) -> None:
        with patch("OWNd.connection.gateway.find_gateways", new=AsyncMock(return_value=[])):
            result = await OWNGateway.get_first_available_gateway()
            assert result is None

    @pytest.mark.asyncio
    async def test_on_state_change_exception_swallowed(self) -> None:
        session, _ = make_fault_session()
        logger = MagicMock()
        session._logger = logger
        session._on_state_change = MagicMock(side_effect=RuntimeError("callback crashed"))

        session._set_connected(True)
        assert session._connected is True
        logger.exception.assert_called_once()

        # When logger is None, exception is still swallowed without error
        session._logger = None
        session._set_connected(False)
        assert session._connected is False

    @pytest.mark.asyncio
    async def test_apply_tcp_keepalive_socket_none_and_oserror(self) -> None:
        import socket

        session, writer = make_fault_session()
        logger = MagicMock()
        session._logger = logger
        session._tcp_keepalive = True

        # 1. Socket is None
        writer._sock = None
        session._apply_tcp_keepalive()

        # 2. setsockopt raises OSError
        writer._sock = MagicMock()
        writer._sock.setsockopt.side_effect = OSError("Keepalive unsupported")
        session._apply_tcp_keepalive()
        logger.warning.assert_called_once()

        # 3. Fine-grained Linux knobs present
        writer._sock.setsockopt.side_effect = None
        with (
            patch.object(socket, "TCP_KEEPIDLE", 4, create=True),
            patch.object(socket, "TCP_KEEPINTVL", 5, create=True),
            patch.object(socket, "TCP_KEEPCNT", 6, create=True),
        ):
            session._apply_tcp_keepalive()
            assert writer._sock.setsockopt.call_count >= 4

        # 4. Platform without fine-grained Linux TCP keepalive knobs
        from types import SimpleNamespace

        writer._sock.setsockopt.reset_mock()
        minimal_socket = SimpleNamespace(
            SOL_SOCKET=socket.SOL_SOCKET,
            SO_KEEPALIVE=socket.SO_KEEPALIVE,
            IPPROTO_TCP=socket.IPPROTO_TCP,
        )
        with patch("OWNd.connection.session.socket", minimal_socket):
            session._apply_tcp_keepalive()
        writer._sock.setsockopt.assert_called_once_with(
            socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1
        )

    @pytest.mark.asyncio
    async def test_read_frame_without_timeout(self) -> None:
        session, _ = make_fault_session()
        assert session._stream_reader is not None
        session._stream_reader.feed_data(b"*#*1##")
        frame = await session._read_frame(timeout=None)
        assert frame == "*#*1##"

    @pytest.mark.asyncio
    async def test_connect_fatal_negotiation_error_aborts(self) -> None:
        session, _ = make_fault_session()
        assert session.gateway is not None

        # Return a fatal negotiation error (password_error)
        with (
            patch("asyncio.open_connection", new=AsyncMock(return_value=(MagicMock(), MagicMock()))),
            patch.object(session, "_negotiate", new=AsyncMock(return_value={"Success": False, "Message": "password_error"})),
            patch.object(session, "_close_streams", new=AsyncMock()) as mock_close,
        ):
            result = await session.connect()
            assert result == {"Success": False, "Message": "password_error"}
            assert session.is_connected is False
            mock_close.assert_awaited()

    @pytest.mark.asyncio
    async def test_connect_network_oserror_retry(self) -> None:
        session, _ = make_fault_session()
        assert session.gateway is not None

        with (
            patch("asyncio.open_connection", side_effect=OSError("Network unreachable")),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("OWNd.connection.session.MAX_CONNECT_ATTEMPTS", 1),
        ):
            result = await session.connect()
            assert result is None
            assert session.is_connected is False

    @pytest.mark.asyncio
    async def test_negotiation_max_frames_exhaustion(self) -> None:
        session, writer = make_fault_session(password="12345")
        # Gateway sends ACK then SHA challenge, but with max_frames=1, second read exceeds limit
        session._read_frame = AsyncMock(side_effect=["*#*1##", "*98*1##"])
        with patch("OWNd.connection.session.NEGOTIATION_MAX_FRAMES", 1):
            result = await session._negotiate()
            assert result == {"Success": False, "Message": "negotiation_timeout"}

    @pytest.mark.asyncio
    async def test_hmac_sha256_and_unexpected_frames(self) -> None:
        # Test SHA-256 challenge negotiation
        session, writer = make_fault_session(password="12345")
        session._type = "command"

        # 1. Unexpected frame after challenge acceptance (line 731-739)
        session._read_frame = AsyncMock(side_effect=["*#*1##", "*98*2##", "*#*0##"])
        result = await session._negotiate()
        assert result == {"Success": False, "Message": "negotiation_error"}

        # 2. Unexpected frame after sending password (line 721-729)
        session2, _ = make_fault_session(password="12345")
        session2._type = "command"
        session2._read_frame = AsyncMock(side_effect=["*#*1##", "*98*2##", "*#123456789##", "*#*1##"])
        result2 = await session2._negotiate()
        assert result2 == {"Success": False, "Message": "negotiation_error"}

    @pytest.mark.asyncio
    async def test_event_keepalive_edge_cases(self) -> None:
        session, writer = make_fault_session(OWNEventSession, model="F454")
        assert isinstance(session, OWNEventSession)

        # 1. _start_keepalive with None interval
        session._keepalive_interval = None
        session._start_keepalive()
        assert session._keepalive_task is None

        # 2. _keepalive_loop when writer is None
        session._keepalive_interval = 0.01
        session._stream_writer = None
        task = asyncio.create_task(session._keepalive_loop())
        await task
        assert task.done()

        # 3. _keepalive_loop when writer.drain() raises ConnectionError
        session._stream_writer = writer  # type: ignore[assignment]
        writer.drain = AsyncMock(side_effect=ConnectionError("Broken pipe"))
        task2 = asyncio.create_task(session._keepalive_loop())
        await task2
        assert writer.closed

    @pytest.mark.asyncio
    async def test_event_get_next_reconnect_pause_fatal_and_standard(self) -> None:
        session, _ = make_fault_session(OWNEventSession)
        assert isinstance(session, OWNEventSession)
        session._stream_reader = None

        # Fatal pause branch (lines 1049-1053)
        with (
            patch.object(session, "_reconnect", new=AsyncMock(return_value={"Success": False, "Message": "password_error"})),
            patch("asyncio.sleep", new=AsyncMock()) as mock_sleep,
        ):
            res = await session.get_next()
            assert res is None
            mock_sleep.assert_awaited_once_with(RECONNECT_PAUSE_FATAL)

        # Non-fatal pause branch (lines 1052-1053)
        with (
            patch.object(session, "_reconnect", new=AsyncMock(return_value={"Success": False, "Message": "timeout"})),
            patch("asyncio.sleep", new=AsyncMock()) as mock_sleep2,
        ):
            res2 = await session.get_next()
            assert res2 is None
            mock_sleep2.assert_awaited_once_with(RECONNECT_PAUSE)

    @pytest.mark.asyncio
    async def test_event_get_next_no_inactivity_timeout_and_malformed_utf8(self) -> None:
        session, _ = make_fault_session(OWNEventSession)
        assert isinstance(session, OWNEventSession)
        assert session._stream_reader is not None

        # Inactivity timeout None (line 1066)
        session._inactivity_timeout = None
        session._stream_reader.feed_data(b"*1*1*21##")
        msg = await session.get_next()
        assert msg is not None

        # Malformed UTF-8 decoded with errors='replace' (lines 1102-1110)
        session._stream_reader = asyncio.StreamReader()
        session._stream_reader.feed_data(b"*1*\xff\xfe*21##")
        raw = await session.get_next()
        assert raw is not None
        assert isinstance(raw, str)

    @pytest.mark.asyncio
    async def test_command_session_read_response_branches(self) -> None:
        session, _ = make_fault_session(OWNCommandSession)
        assert isinstance(session, OWNCommandSession)

        # 1. Non-terminal signaling ignored, then ACK returned (lines 1228-1233)
        session._read_frame = AsyncMock(side_effect=["*#1234##", "*#*1##"])
        sig, collected = await session._read_command_response()
        assert sig.is_ack()
        assert collected == []

        # 2. _read_signaling_response wrapper (lines 1246-1247)
        session._read_frame = AsyncMock(return_value="*#*1##")
        sig2 = await session._read_signaling_response()
        assert sig2.is_ack()

        # 3. Malformed frame raises ValueError during OWNMessage.parse (lines 1217-1224)
        with patch("OWNd.connection.command_session.OWNMessage.parse", side_effect=[ValueError("Malformed"), OWNSignaling("*#*1##")]):
            session._read_frame = AsyncMock(side_effect=["*#bad##", "*#*1##"])
            sig3, collected3 = await session._read_command_response()
            assert sig3.is_ack()

    @pytest.mark.asyncio
    async def test_command_send_reconnect_failure_and_unexpected_response(self) -> None:
        session, writer = make_fault_session(OWNCommandSession)
        assert isinstance(session, OWNCommandSession)

        # 1. Connect failure in _locked_send (lines 1289-1295)
        session._stream_reader = None
        session._stream_writer = None
        with patch.object(session, "connect", new=AsyncMock(return_value={"Success": False})):
            res = await session.send("*1*1*21##")
            assert res is None

        # 2. Unexpected non-ACK non-NACK response (lines 1339-1345)
        session2, _ = make_fault_session(OWNCommandSession)
        assert isinstance(session2, OWNCommandSession)
        session2._read_command_response = AsyncMock(return_value=(MagicMock(is_ack=MagicMock(return_value=False), is_nack=MagicMock(return_value=False)), []))
        res2 = await session2.send("*1*1*21##")
        assert res2 is None

    @pytest.mark.asyncio
    async def test_command_send_timeout_error(self) -> None:
        session, _ = make_fault_session(OWNCommandSession)
        assert isinstance(session, OWNCommandSession)

        # TimeoutError awaiting response in _locked_send (lines 1372-1379)
        session._read_command_response = AsyncMock(side_effect=TimeoutError("Response timeout"))
        res = await session.send("*1*1*21##")
        assert res is None
        assert session._stream_writer is None

    @pytest.mark.asyncio
    async def test_connect_non_fatal_negotiation_failure(self) -> None:
        session, writer = make_fault_session()
        logger = MagicMock()
        session._logger = logger
        with (
            patch.object(session, "_negotiate", new=AsyncMock(return_value={"Success": False, "Reason": "temporary_busy", "Message": "Busy"})),
            patch("asyncio.open_connection", new=AsyncMock(return_value=(MagicMock(), writer))),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("OWNd.connection.session.MAX_CONNECT_ATTEMPTS", 2),
        ):
            res = await session.connect()
            assert res is None
            assert session._connected is False
            found = any("negotiation failed (Busy)" in str(call) for call in logger.warning.call_args_list)
            assert found

    @pytest.mark.asyncio
    async def test_session_close_with_none_gateway(self) -> None:
        session, _ = make_fault_session()
        session._gateway = None  # type: ignore[assignment]
        await session.close()
        assert session._stream_writer is None

    @pytest.mark.asyncio
    async def test_event_session_get_next_reconnect_success(self) -> None:
        session, _ = make_fault_session(OWNEventSession)
        assert isinstance(session, OWNEventSession)
        session._stream_reader = None

        async def fake_reconnect():
            session._stream_reader = MagicMock()
            return {"Success": True}

        session._reconnect = AsyncMock(side_effect=fake_reconnect)
        res = await session.get_next()
        assert res is None
        session._reconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_negotiate_exchange_sha1_method(self) -> None:
        session, _ = make_fault_session(password="12345")
        session._read_frame = AsyncMock(side_effect=["*#*1##", "*98*1##", "*#*0##"])
        result = await session._negotiate_exchange()
        assert result.get("Success") is False
        assert result.get("Message") == "negotiation_error"

    def test_is_os_timeout_error_classification(self) -> None:
        assert is_os_timeout_error(TimeoutError()) is False
        assert is_os_timeout_error(TimeoutError("deadline")) is False
        assert (
            is_os_timeout_error(
                TimeoutError(errno.ETIMEDOUT, "Connection timed out")
            )
            is True
        )
        win_timeout = TimeoutError("WSAETIMEDOUT")
        setattr(win_timeout, "winerror", 10060)
        assert is_os_timeout_error(win_timeout) is True
        assert is_os_timeout_error(OSError(errno.ECONNRESET, "reset")) is False
        assert is_os_timeout_error(ValueError("bad")) is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("inactivity_timeout", [None, 3900.0])
    async def test_event_get_next_os_etimedout_treated_as_socket_drop(
        self, inactivity_timeout: float | None
    ) -> None:
        """OS kernel TCP keepalive ETIMEDOUT must never log 'No bus traffic for Nones'."""
        session, _ = make_fault_session(OWNEventSession)
        assert isinstance(session, OWNEventSession)
        session._inactivity_timeout = inactivity_timeout
        logger = MagicMock()
        session._logger = logger

        reader = MagicMock()
        reader.readuntil = AsyncMock(
            side_effect=TimeoutError(errno.ETIMEDOUT, "Connection timed out")
        )
        session._stream_reader = reader

        with patch.object(
            session,
            "_reconnect_and_check_auth",
            new=AsyncMock(return_value={"Success": True}),
        ) as mock_reconnect:
            res = await session.get_next()

        assert res is None
        mock_reconnect.assert_awaited_once()
        assert len(session._recent_drops) == 1
        assert not any(
            "No bus traffic" in str(call) for call in logger.warning.call_args_list
        )
        assert any(
            "Event connection lost, reconnecting..." in str(call)
            for call in logger.debug.call_args_list
        )

    @pytest.mark.asyncio
    async def test_command_send_os_etimedout_retries_idempotent_and_reports_connection_lost(
        self,
    ) -> None:
        """OS ETIMEDOUT on a dead command socket retries status queries and raises OWNConnectionError on commands."""
        # 1. Idempotent status request (*#1*21##) reconnects and succeeds on attempt 2
        session, writer1 = make_fault_session(OWNCommandSession)
        assert isinstance(session, OWNCommandSession)
        state_changes: list[bool] = []
        session._on_state_change = state_changes.append
        session._connected = True

        os_timeout = TimeoutError(errno.ETIMEDOUT, "Connection timed out")
        writer2 = FakeWriter()

        async def fake_connect() -> dict[str, object]:
            session._stream_reader = asyncio.StreamReader()
            session._stream_writer = writer2  # type: ignore[assignment]
            return {"Success": True}

        session._read_command_response = AsyncMock(
            side_effect=[os_timeout, (OWNSignaling("*#*1##"), [])]
        )
        with patch.object(session, "connect", new=AsyncMock(side_effect=fake_connect)):
            result = await session.send(
                "*#1*21##", is_status_request=True, raise_on_error=True
            )
        assert result is True
        assert writer1.closed is True
        assert state_changes == []

        # 2. Non-idempotent command (*1*1*21##) reports connection_lost, not command_timeout
        session2, _ = make_fault_session(OWNCommandSession)
        assert isinstance(session2, OWNCommandSession)
        session2._read_command_response = AsyncMock(side_effect=os_timeout)
        with pytest.raises(OWNConnectionError) as exc_info:
            await session2.send("*1*1*21##", raise_on_error=True)
        assert not isinstance(exc_info.value, OWNTimeoutError)
        assert exc_info.value.reason == "connection_lost"

    @pytest.mark.asyncio
    async def test_session_connect_negotiate_and_test_connection_os_etimedout(
        self,
    ) -> None:
        """OS ETIMEDOUT during dial, negotiation, and test_connection maps to network/connection error."""
        os_timeout = TimeoutError(errno.ETIMEDOUT, "Connection timed out")

        # 1. connect(): OS ETIMEDOUT raised during _negotiate_exchange propagates through _negotiate
        session, writer = make_fault_session()
        logger = MagicMock()
        session._logger = logger
        session._read_frame = AsyncMock(side_effect=os_timeout)
        with (
            patch(
                "asyncio.open_connection",
                new=AsyncMock(return_value=(MagicMock(), writer)),
            ),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("OWNd.connection.session.MAX_CONNECT_ATTEMPTS", 1),
        ):
            with pytest.raises(OWNConnectionError) as exc_info:
                await session.connect(raise_on_error=True)
        assert not isinstance(exc_info.value, OWNTimeoutError)
        assert exc_info.value.reason == "network_error"
        assert not any(
            "Timed out negotiating" in str(call)
            for call in logger.error.call_args_list
        )

        # 2. test_connection(): OS ETIMEDOUT during negotiation yields OWNConnectionError (not OWNTimeoutError)
        probe_session, probe_writer = make_fault_session()
        probe_session._read_frame = AsyncMock(side_effect=os_timeout)
        with patch(
            "asyncio.open_connection",
            new=AsyncMock(return_value=(MagicMock(), probe_writer)),
        ):
            with pytest.raises(OWNConnectionError) as probe_exc:
                await probe_session.test_connection(raise_on_error=True)
        assert not isinstance(probe_exc.value, OWNTimeoutError)
        assert probe_exc.value.reason == "connection_error"

    @pytest.mark.asyncio
    async def test_serial_send_os_etimedout_maps_to_connection_lost(self) -> None:
        """OS ETIMEDOUT during serial drain() maps to OWNConnectionError(reason='connection_lost')."""
        transport = AsyncSerialTransport("/dev/null")
        transport._connected = True
        writer = MagicMock()
        writer.drain = AsyncMock(
            side_effect=TimeoutError(errno.ETIMEDOUT, "Serial write timed out")
        )
        transport._writer = writer

        assert await transport.send("*1*1*11##") is None
        assert isinstance(transport.last_error, OWNConnectionError)
        assert not isinstance(transport.last_error, OWNTimeoutError)
        assert transport.last_error.reason == "connection_lost"

        with pytest.raises(OWNConnectionError) as exc_info:
            await transport.send("*1*1*11##", raise_on_error=True)
        assert not isinstance(exc_info.value, OWNTimeoutError)
        assert exc_info.value.reason == "connection_lost"

    @pytest.mark.asyncio
    async def test_event_get_next_bare_timeout_when_inactivity_disabled_never_logs_nones(
        self,
    ) -> None:
        """Even a bare TimeoutError() with inactivity_timeout=None must never log 'No bus traffic for Nones'."""
        session, _ = make_fault_session(OWNEventSession)
        assert isinstance(session, OWNEventSession)
        session._inactivity_timeout = None
        logger = MagicMock()
        session._logger = logger

        reader = MagicMock()
        reader.readuntil = AsyncMock(side_effect=TimeoutError())
        session._stream_reader = reader

        with patch.object(
            session,
            "_reconnect_and_check_auth",
            new=AsyncMock(return_value={"Success": True}),
        ) as mock_reconnect:
            res = await session.get_next()

        assert res is None
        mock_reconnect.assert_awaited_once()
        assert len(session._recent_drops) == 1
        assert not any(
            "No bus traffic" in str(call) for call in logger.warning.call_args_list
        )

    @pytest.mark.asyncio
    async def test_command_send_os_etimedout_before_write_retries_non_idempotent_command(
        self,
    ) -> None:
        """When writer.write fails before written=True, a non-idempotent command retries once without flapping."""
        session, writer1 = make_fault_session(OWNCommandSession)
        assert isinstance(session, OWNCommandSession)
        state_changes: list[bool] = []
        session._on_state_change = state_changes.append
        session._connected = True

        os_timeout = TimeoutError(errno.ETIMEDOUT, "Connection timed out")
        writer1.write = MagicMock(side_effect=os_timeout)  # type: ignore[method-assign]
        writer2 = FakeWriter()

        async def fake_connect() -> dict[str, object]:
            session._stream_reader = asyncio.StreamReader()
            session._stream_writer = writer2  # type: ignore[assignment]
            return {"Success": True}

        session._read_command_response = AsyncMock(
            return_value=(OWNSignaling("*#*1##"), [])
        )
        with patch.object(session, "connect", new=AsyncMock(side_effect=fake_connect)):
            result = await session.send("*1*1*21##", raise_on_error=True)

        assert result is True
        assert writer1.closed is True
        assert writer2.written == [b"*1*1*21##"]
        assert state_changes == []

    @pytest.mark.asyncio
    async def test_negotiate_deadline_expiration_with_os_etimedout_returns_negotiation_timeout(
        self,
    ) -> None:
        """When NEGOTIATION_TOTAL_TIMEOUT expires concurrently with OS ETIMEDOUT, _negotiate reports negotiation_timeout."""
        session, _ = make_fault_session()

        async def os_timeout_at_deadline() -> dict[str, object]:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                raise TimeoutError(
                    errno.ETIMEDOUT, "Connection timed out"
                ) from None

        with (
            patch("OWNd.connection.session.NEGOTIATION_TOTAL_TIMEOUT", 0.005),
            patch.object(
                session,
                "_negotiate_exchange",
                new=AsyncMock(side_effect=os_timeout_at_deadline),
            ),
        ):
            result = await session._negotiate()

        assert result == {"Success": False, "Message": "negotiation_timeout"}

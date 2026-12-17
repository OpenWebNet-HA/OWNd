"""Extended tests for core transport abstraction (base, tcp, serial)."""
from __future__ import annotations

import asyncio
import errno
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from serialx import SerialException

from OWNd.connection import OWNCommandSession, OWNGateway
from OWNd.exceptions import OWNNackError, OWNProtocolError, OWNTimeoutError
from OWNd.message import (
    OWNAutomationCommand,
    OWNAutomationEvent,
    OWNEvent,
    OWNGatewayCommand,
    OWNGatewayEvent,
    OWNMessage,
)
from OWNd.profiles import Legrand3578Profile
from OWNd.transport.base import OWNTransport
from OWNd.transport.serial import AsyncSerialTransport
from OWNd.transport.tcp import AsyncTcpTransport


# ── 1. Base Transport ────────────────────────────────────────────────────────

class DummyTransport(OWNTransport):
    """Concrete subclass for testing OWNTransport base methods."""

    def __init__(self):
        super().__init__(log_id="[Dummy]")
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def transport_type(self) -> str:
        return "dummy"

    async def connect(self) -> bool:
        self._connected = True
        return True

    async def disconnect(self) -> None:
        self._connected = False

    async def send(
        self,
        message: str | OWNMessage,
        is_status_request: bool = False,
        *,
        raise_on_error: bool = False,
        timeout: float | None = None,
    ) -> list[OWNMessage | str] | bool | None:
        return True


def test_base_transport_listeners():
    """Test listener registration, notification, and unsubscription."""
    transport = DummyTransport()
    assert transport.transport_type == "dummy"
    assert transport.is_connected is False

    received_1 = []
    received_2 = []

    def sub1(msg):
        received_1.append(msg)

    def sub2(msg):
        if msg == "error":
            raise ValueError("Listener exploded")
        received_2.append(msg)

    unsub1 = transport.register_listener(sub1)
    unsub2 = transport.register_listener(sub2)

    # Broadcast message
    transport.notify_listeners("hello")
    assert received_1 == ["hello"]
    assert received_2 == ["hello"]

    # Broadcast causing an exception in one listener: should not crash transport
    transport.notify_listeners("error")
    assert received_1 == ["hello", "error"]
    assert received_2 == ["hello"]  # Errored, not appended

    # Unsubscribe sub1
    unsub1()
    transport.notify_listeners("after_unsub")
    assert received_1 == ["hello", "error"]  # Unsubscribed
    assert received_2 == ["hello", "after_unsub"]

    unsub2()


# ── 2. TCP Transport ─────────────────────────────────────────────────────────

@pytest.fixture
def dummy_gateway():
    return OWNGateway({"address": "127.0.0.1", "port": 20000, "password": "1234"})


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["tcp", "serial"])
async def test_negative_shutter_level_cannot_be_sent(dummy_gateway, transport):
    writer = MagicMock()
    if transport == "tcp":
        session = OWNCommandSession(gateway=dummy_gateway)
        reader = asyncio.StreamReader()
        session._stream_reader = reader
        session._stream_writer = writer
        writer.drain = AsyncMock(side_effect=lambda: reader.feed_data(b"*#*1##"))
    else:
        session = AsyncSerialTransport("/dev/null")
        session._connected = True
        session._writer = writer
        writer.drain = AsyncMock(side_effect=lambda: session._process_frame("*#*1##"))

    frame = "*#2*52*10*10*-1##"
    event = OWNMessage.parse(frame)
    assert isinstance(event, OWNAutomationEvent)
    for message in (frame, event):
        assert await session.send(message) is None
        assert isinstance(session.last_error, OWNProtocolError)
        assert session.last_error.reason == "invalid_frame"
        with pytest.raises(OWNProtocolError) as exc:
            await session.send(message, raise_on_error=True)
        assert exc.value.reason == "invalid_frame"
        assert exc.value.frame == frame
        writer.write.assert_not_called()

    report = OWNAutomationCommand.report_shutter_level("52", 40)
    assert await session.send(report, raise_on_error=True) is True
    assert session.last_error is None
    writer.write.assert_called_once_with(b"*#2*52*10*10*40*0*0##")


@pytest.mark.asyncio
async def test_tcp_transport_connect_event_session_failure(dummy_gateway):
    """Test connect fails when Event session fails."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)
    assert transport.transport_type == "tcp"

    with patch("OWNd.transport.tcp.OWNEventSession") as mock_event_cls:
        mock_event_sess = MagicMock()
        mock_event_sess.connect = AsyncMock(return_value={"Success": False, "Message": "auth_failed"})
        mock_event_sess.close = AsyncMock()
        mock_event_cls.return_value = mock_event_sess

        success = await transport.connect()
        assert success is False
        assert transport.is_connected is False


@pytest.mark.asyncio
async def test_tcp_transport_connect_command_session_failure(dummy_gateway):
    """Test connect closes event session and fails when Command session fails."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)

    with (
        patch("OWNd.transport.tcp.OWNEventSession") as mock_event_cls,
        patch("OWNd.transport.tcp.OWNCommandSession") as mock_cmd_cls,
    ):
        mock_event_sess = MagicMock()
        mock_event_sess.connect = AsyncMock(return_value={"Success": True})
        mock_event_sess.close = AsyncMock()
        mock_event_cls.return_value = mock_event_sess

        mock_cmd_sess = MagicMock()
        mock_cmd_sess.connect = AsyncMock(return_value={"Success": False, "Message": "refused"})
        mock_cmd_sess.close = AsyncMock()
        mock_cmd_cls.return_value = mock_cmd_sess

        success = await transport.connect()
        assert success is False
        assert transport.is_connected is False
        mock_event_sess.close.assert_called_once()


@pytest.mark.asyncio
async def test_tcp_transport_full_lifecycle_and_listen_loop(dummy_gateway):
    """Test successful connect, message reading in listen loop, send, and disconnect."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)

    with (
        patch("OWNd.transport.tcp.OWNEventSession") as mock_event_cls,
        patch("OWNd.transport.tcp.OWNCommandSession") as mock_cmd_cls,
    ):
        mock_event_sess = MagicMock()
        mock_event_sess.connect = AsyncMock(return_value={"Success": True})
        mock_event_sess.close = AsyncMock()
        mock_event_sess.is_connected = True

        event_queue = asyncio.Queue()
        await event_queue.put(OWNEvent.parse("*1*1*12##"))

        async def fake_get_next():
            return await event_queue.get()

        mock_event_sess.get_next = AsyncMock(side_effect=fake_get_next)
        mock_event_cls.return_value = mock_event_sess

        mock_cmd_sess = MagicMock()
        mock_cmd_sess.connect = AsyncMock(return_value={"Success": True})
        mock_cmd_sess.close = AsyncMock()
        mock_cmd_sess.is_connected = True
        mock_cmd_sess.send = AsyncMock(return_value=True)
        mock_cmd_cls.return_value = mock_cmd_sess

        received = []
        transport.register_listener(lambda msg: received.append(msg))

        success = await transport.connect()
        assert success is True
        assert transport.is_connected is True

        for _ in range(20):
            if len(received) == 1:
                break
            await asyncio.sleep(0.01)

        assert len(received) == 1
        assert str(received[0]) == "*1*1*12##"

        # Send command
        res = await transport.send("*1*1*12##", is_status_request=False)
        assert res is True
        mock_cmd_sess.send.assert_called_once_with(
            "*1*1*12##", False, raise_on_error=False
        )

        # Disconnect
        await transport.disconnect()
        assert transport.is_connected is False
        mock_event_sess.close.assert_called_once()
        mock_cmd_sess.close.assert_called_once()


@pytest.mark.asyncio
async def test_tcp_transport_listen_loop_cancelled(dummy_gateway):
    """Test _listen_loop breaks cleanly when CancelledError occurs."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)
    mock_event_sess = MagicMock()
    mock_event_sess.get_next = AsyncMock(side_effect=asyncio.CancelledError())
    transport._event_session = mock_event_sess
    transport._stopping = False

    with pytest.raises(asyncio.CancelledError):
        await transport._listen_loop()


@pytest.mark.asyncio
async def test_tcp_transport_send_not_connected(dummy_gateway):
    """Test send raises RuntimeError when command session is not connected."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)
    with pytest.raises(RuntimeError, match="TCP transport is not connected"):
        await transport.send("*1*1*12##")


@pytest.mark.asyncio
async def test_tcp_transport_send_with_timeout(dummy_gateway):
    """Test AsyncTcpTransport.send enforces explicit timeout."""
    transport = AsyncTcpTransport(gateway=dummy_gateway)
    mock_cmd = MagicMock()

    async def slow_send(*args, **kwargs):
        await asyncio.sleep(0.2)
        return True

    mock_cmd.send = AsyncMock(side_effect=slow_send)
    transport._command_session = mock_cmd

    assert await transport.send("*1*1*12##", timeout=0.5) is True
    assert await transport.send("*1*1*12##", timeout=0.01, raise_on_error=False) is None
    with pytest.raises(OWNTimeoutError, match="Timed out"):
        await transport.send("*1*1*12##", timeout=0.01, raise_on_error=True)


# ── 3. Serial Transport ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_serial_transport_connect_port_errors():
    """Test connect classifies SerialException, EBUSY, and generic OSError."""
    transport = AsyncSerialTransport(port="COM99", baudrate=19200, handshake=False)
    assert transport.transport_type == "serial"

    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(side_effect=SerialException("Port vanished")),
    ):
        assert await transport.connect() is False
        assert transport.is_connected is False
        assert transport.last_error is not None
        assert transport.last_error.reason == "cannot_connect"

    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(side_effect=OSError(errno.EBUSY, "Busy")),
    ):
        assert await transport.connect() is False
        assert transport.last_error is not None
        assert transport.last_error.reason == "port_busy"
        with pytest.raises(Exception) as exc_info:
            await transport.connect(raise_on_error=True)
        assert getattr(exc_info.value, "reason", None) == "port_busy"


@pytest.mark.asyncio
async def test_serial_transport_connect_with_mock_serialx():
    """Test connect opens serialx connection successfully without handshake."""
    mock_reader = AsyncMock()
    mock_writer = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_reader.read.side_effect = asyncio.CancelledError()

    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(mock_reader, mock_writer)),
    ) as mock_open:
        transport = AsyncSerialTransport(port="COM5", baudrate=19200, handshake=False)
        success = await transport.connect()
        assert success is True
        assert transport.is_connected is True
        mock_open.assert_awaited_once_with(
            url="COM5", baudrate=19200, exclusive=True
        )
        await transport.disconnect()
        assert transport.is_connected is False


@pytest.mark.asyncio
async def test_serial_transport_connect_port_open_error():
    """Test connect handles generic OSError when opening serial port."""
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(side_effect=OSError("Port not found")),
    ):
        transport = AsyncSerialTransport(port="COM99", handshake=False)
        success = await transport.connect()
        assert success is False
        assert transport.is_connected is False
        assert transport.last_error is not None
        assert transport.last_error.reason == "cannot_connect"


@pytest.mark.asyncio
async def test_serial_transport_send_not_connected():
    """Test send raises RuntimeError when not connected."""
    transport = AsyncSerialTransport(port="COM1")
    with pytest.raises(RuntimeError, match="Serial transport is not connected"):
        await transport.send("*1*1*12##")


@pytest.mark.asyncio
async def test_serial_transport_demux_logic():
    """Test in-band serial demultiplexing: unsolicited vs query responses vs ACK/NACK."""
    transport = AsyncSerialTransport(port="COM1")
    transport._connected = True
    loop = asyncio.get_running_loop()

    received_unsolicited = []
    transport.register_listener(lambda msg: received_unsolicited.append(msg))

    # 1. Unsolicited frame (*1*1*12##) -> dispatched to listener
    transport._process_frame("*1*1*12##")
    assert len(received_unsolicited) == 1
    assert str(received_unsolicited[0]) == "*1*1*12##"

    # 2. Query response with no pending future -> dispatched to listener
    transport._process_frame("*#1*12##")
    assert len(received_unsolicited) == 2

    # 3. Query response with pending command future (intermediate frames then ACK)
    transport._pending_future = loop.create_future()
    transport._pending_frames = []

    # Intermediate frame
    transport._process_frame("*#1*12*1##")
    assert len(transport._pending_frames) == 1
    assert not transport._pending_future.done()

    # Signaling ACK
    transport._process_frame("*#*1##")
    assert transport._pending_future.done()
    assert transport._pending_future.result() == transport._pending_frames

    # 4. Query response with pending command future ending in NACK
    transport._pending_future = loop.create_future()
    transport._pending_frames = []
    transport._process_frame("*#*0##")
    assert transport._pending_future.done()
    assert transport._pending_future.result() is None

    # 5. Signaling ACK with no intermediate collected frames -> returns True
    transport._pending_future = loop.create_future()
    transport._pending_frames = []
    transport._process_frame("*#*1##")
    assert transport._pending_future.result() is True


@pytest.mark.asyncio
async def test_serial_transport_send_success_and_timeout():
    """Test send command writes frame and resolves future or times out."""
    transport = AsyncSerialTransport(port="COM1")
    mock_reader = AsyncMock()
    mock_writer = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.wait_closed = AsyncMock()

    transport._reader = mock_reader
    transport._writer = mock_writer
    transport._connected = True

    # Successful send: resolve future in background
    async def resolve_future():
        await asyncio.sleep(0.01)
        if transport._pending_future:
            transport._pending_future.set_result(True)

    asyncio.create_task(resolve_future())
    with patch("OWNd.transport.serial.COMMAND_TIMEOUT", 1.0):
        res = await transport.send("*1*1*12##")
        assert res is True
        mock_writer.write.assert_called_with(b"*1*1*12##")

    # Send without ##: should append ##
    async def resolve_future_again():
        await asyncio.sleep(0.01)
        if transport._pending_future:
            transport._pending_future.set_result(True)

    asyncio.create_task(resolve_future_again())
    with patch("OWNd.transport.serial.COMMAND_TIMEOUT", 1.0):
        res2 = await transport.send("*1*1*12")
        assert res2 is True
        mock_writer.write.assert_called_with(b"*1*1*12##")

    # Timeout send
    with patch("OWNd.transport.serial.COMMAND_TIMEOUT", 0.02):
        res_timeout = await transport.send("*1*1*12##")
        assert res_timeout is None


@pytest.mark.asyncio
async def test_serial_transport_read_loop_exceptions():
    """Test _read_loop handles blank frames, delimiter-only, exceptions, and clean cancellation."""
    transport = AsyncSerialTransport(port="COM1")
    mock_reader = AsyncMock()
    mock_reader.read.side_effect = [
        b"  ##",
        b"##",
        b"*1*1*12##",
        OSError("Corrupt frame"),
    ]
    transport._reader = mock_reader
    transport._connected = True

    received = []
    transport.register_listener(lambda msg: received.append(msg))

    await transport._read_loop()
    assert len(received) == 1
    assert str(received[0]) == "*1*1*12##"
    assert transport.is_connected is False


@pytest.mark.asyncio
async def test_serial_transport_disconnect_with_writer_exception():
    """Test disconnect cleanly handles writer exceptions and clears state."""
    transport = AsyncSerialTransport(port="COM1")
    mock_writer = MagicMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock(side_effect=OSError("Socket error"))

    async def dummy_loop():
        try:
            await asyncio.sleep(100)
        except asyncio.CancelledError:
            pass

    task = asyncio.create_task(dummy_loop())
    transport._writer = mock_writer
    transport._reader = AsyncMock()
    transport._reader_task = task
    transport._connected = True

    await transport.disconnect()
    assert transport.is_connected is False
    assert transport._reader is None
    assert transport._writer is None


class _FakeAsyncSerialPair:
    """In-memory bidirectional stream helper for mock serialx handshake/reconnect tests."""

    def __init__(self, responder) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._responder = responder
        self.written: list[bytes] = []
        self.closed = False

    def push_rx(self, data: bytes) -> None:
        self._queue.put_nowait(data)

    async def read(self, n: int = -1) -> bytes:
        del n
        item = await self._queue.get()
        if isinstance(item, BaseException):
            raise item
        return item

    def write(self, data: bytes) -> None:
        self.written.append(data)
        for reply in self._responder(data.decode()):
            self.push_rx(reply.encode())

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


@pytest.mark.asyncio
async def test_serial_transport_zigbee_handshake_and_missing_60_ack():
    """Verify full 60 -> 16 -> 66 -> 12 handshake and failure when *13*60*## fails."""
    tapped: list[tuple[str, str]] = []
    states: list[bool] = []

    def respond_ok(tx: str) -> list[str]:
        if tx == "*13*60*##":
            return ["*#*1##"]
        if tx == "*#13**16##":
            return ["*#13**16*1*2*4##", "*#*1##"]
        if tx == "*13*66*##":
            return ["*#*1##"]
        if tx == "*#13**12##":
            return ["*#13**12*0*3*80*0*0*1*2*3##", "*#*1##"]
        return ["*#*0##"]

    pair = _FakeAsyncSerialPair(respond_ok)
    transport = AsyncSerialTransport(
        port="/dev/ttyUSB0",
        gateway=Legrand3578Profile(),
        on_state_change=states.append,
        raw_frame_callback=lambda d, r: tapped.append((d, r)),
    )
    assert transport.raw_frame_callback is not None

    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair, pair)),
    ):
        assert await transport.connect() is True

    assert transport.is_connected is True
    assert transport.firmware_version == "1.2.4"
    assert transport.firmware_version_tuple == (1, 2, 4)
    assert transport.ieee_address == "00:03:50:00:00:01:02:03"
    assert states == [True]
    assert ("tx", "*13*60*##") in tapped
    assert ("rx", "*#13**12*0*3*80*0*0*1*2*3##") in tapped
    await transport.disconnect()
    assert states == [True, False]

    # Missing *13*60*## ACK -> no_zigbee_interface (and state stays False)
    states_fail: list[bool] = []
    pair_fail = _FakeAsyncSerialPair(lambda tx: ["*#*0##"])
    transport_fail = AsyncSerialTransport(
        port="/dev/ttyUSB1",
        on_state_change=states_fail.append,
    )
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair_fail, pair_fail)),
    ):
        assert await transport_fail.connect() is False
    assert transport_fail.last_error is not None
    assert transport_fail.last_error.reason == "no_zigbee_interface"
    assert states_fail == []

    # Same with raise_on_error=True
    pair_fail2 = _FakeAsyncSerialPair(lambda tx: ["*#*0##"])
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair_fail2, pair_fail2)),
    ):
        with pytest.raises(OWNProtocolError) as exc_info:
            await transport_fail.connect(raise_on_error=True)
        assert exc_info.value.reason == "no_zigbee_interface"


@pytest.mark.asyncio
async def test_serial_transport_dim66_dim73_and_pending_matching():
    """Verify strict DIM 66 / DIM 73 / WHO 1 DIM 4 / command demux rules."""
    transport = AsyncSerialTransport(port="/dev/ttyUSB0", gateway=Legrand3578Profile())
    listener_msgs: list[object] = []
    transport.register_listener(listener_msgs.append)
    transport._connected = True

    def respond_dim66(tx: str) -> list[str]:
        if tx == "*#13**66*0##":
            return [
                "*#13*99999901#9*66*1*256##",  # wrong index -> listener
                "*#13*702053501#9*66*0*256##",  # matching index 0
                "*#*1##",
            ]
        if tx == "*#13**66#2##":
            return ["*#13*702053502#9*66#2*512##", "*#*1##"]
        if tx == "*#13**66*3##":
            return ["*#13*702053500#9*66#3*0##", "*#*1##"]
        if tx == "*#13*702053500#9*66##":
            return [
                "*#13*99999901#9*66*0*256##",  # different node -> listener
                "*#13*702053501#9*66*0*256##",  # same node unit 01 -> collected
                "*#*1##",
            ]
        if tx == "*#13**66##":
            return ["*#13**66*0*256##", "*#*1##"]
        if tx == "*#13**73#1##":
            return [
                "*#13**73#2*99##",  # wrong index -> listener
                "*#13**16*1*2*4##",  # wrong dim -> listener
                "*#13**73#1*42##",
                "*#*1##",
            ]
        if tx == "*#13**73##":
            return ["*#13**73*42##", "*#*1##"]
        if tx == "*#1*702053501#9*1##":
            return ["*#1*702053501#9*4*150*2##", "*#*1##"]
        if tx == "*#1*702053501#9*5##":
            return [
                "*#1*702053501#9*6*100##",  # wrong dimension -> listener
                "*#1*702053501#9*5*2##",
                "*#*1##",
            ]
        if tx == "*1*1*702053501#9##":
            return [
                "*#1*702053501#9*1*200*5##",  # concurrent dim during command -> listener
                "*#*1##",
            ]
        return ["*#*1##"]

    pair = _FakeAsyncSerialPair(respond_dim66)
    transport._reader = pair  # type: ignore[assignment]
    transport._writer = pair  # type: ignore[assignment]
    task = asyncio.create_task(transport._read_loop())

    try:
        res0 = await transport.send(OWNGatewayCommand.get_product_info(0), is_status_request=True)
        assert isinstance(res0, list) and len(res0) == 1
        assert isinstance(res0[0], OWNGatewayEvent)
        assert res0[0].zigbee_product_index == 0
        assert res0[0].zigbee_device_type == "On/Off Switch"

        res2 = await transport.send("*#13**66#2##", is_status_request=True)
        assert isinstance(res2, list) and len(res2) == 1
        assert isinstance(res2[0], OWNGatewayEvent)
        assert res2[0].zigbee_product_index == 2
        assert res2[0].zigbee_device_type == "Shutter Control"

        res3 = await transport.send(OWNGatewayCommand.get_product_info(3), is_status_request=True)
        assert isinstance(res3, list) and len(res3) == 1
        assert isinstance(res3[0], OWNGatewayEvent)
        assert res3[0].is_zigbee_product_unreachable is True

        res_u0 = await transport.send("*#13*702053500#9*66##", is_status_request=True)
        assert isinstance(res_u0, list) and len(res_u0) == 1
        assert res_u0[0].zigbee_device_id == "7020535"  # type: ignore[union-attr]

        res_bare66 = await transport.send("*#13**66##", is_status_request=True)
        assert isinstance(res_bare66, list) and len(res_bare66) == 1

        res_73p = await transport.send("*#13**73#1##", is_status_request=True)
        assert isinstance(res_73p, list) and len(res_73p) == 1

        res_73 = await transport.send("*#13**73##", is_status_request=True)
        assert isinstance(res_73, list) and len(res_73) == 1

        res_dim4 = await transport.send("*#1*702053501#9*1##", is_status_request=True)
        assert isinstance(res_dim4, list) and res_dim4[0].dimension == 4  # type: ignore[union-attr]

        res_dim5 = await transport.send("*#1*702053501#9*5##", is_status_request=True)
        assert isinstance(res_dim5, list) and res_dim5[0].dimension == 5  # type: ignore[union-attr]

        res_cmd = await transport.send("*1*1*702053501#9##")
        assert res_cmd is True

        assert len(listener_msgs) == 6
    finally:
        transport._stopping = True
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_serial_transport_busy_nack_and_retry():
    """Verify *#*6## + *#*0## BUSY NACK handling with busy_retry=False and True."""
    # 1. Default busy_retry=False -> records OWNNackError(reason='busy_nack', busy=True)
    pair = _FakeAsyncSerialPair(lambda tx: ["*#*6##", "*#*0##"])
    t_no_retry = AsyncSerialTransport("/dev/ttyUSB0", busy_retry=False)
    t_no_retry._connected = True
    t_no_retry._reader = pair  # type: ignore[assignment]
    t_no_retry._writer = pair  # type: ignore[assignment]
    reader_task = asyncio.create_task(t_no_retry._read_loop())
    try:
        assert await t_no_retry.send("*1*1*702053501#9##") is None
        assert isinstance(t_no_retry.last_error, OWNNackError)
        assert t_no_retry.last_error.busy is True
        assert t_no_retry.last_error.reason == "busy_nack"

        with pytest.raises(OWNNackError) as exc_info:
            await t_no_retry.send("*1*1*702053501#9##", raise_on_error=True)
        assert exc_info.value.busy is True
        assert exc_info.value.reason == "busy_nack"
    finally:
        t_no_retry._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task

    # 2. busy_retry=True -> recovers on 2nd attempt
    attempts = 0

    def busy_once(tx: str) -> list[str]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return ["*#*6##", "*#*0##"]
        return ["*#*1##"]

    pair2 = _FakeAsyncSerialPair(busy_once)
    t_retry = AsyncSerialTransport("/dev/ttyUSB0", busy_retry=True)
    t_retry._connected = True
    t_retry._reader = pair2  # type: ignore[assignment]
    t_retry._writer = pair2  # type: ignore[assignment]
    reader_task2 = asyncio.create_task(t_retry._read_loop())
    try:
        with patch("OWNd.transport.serial.BUSY_RETRY_DELAY", 0.001):
            assert await t_retry.send("*1*1*702053501#9##") is True
            assert attempts == 2
            assert t_retry.last_error is None
    finally:
        t_retry._stopping = True
        reader_task2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task2

    # 3. busy_retry=True exhausting 3 attempts -> raises OWNNackError(busy=True)
    pair3 = _FakeAsyncSerialPair(lambda tx: ["*#*6##", "*#*0##"])
    t_exhaust = AsyncSerialTransport("/dev/ttyUSB0", busy_retry=True)
    t_exhaust._connected = True
    t_exhaust._reader = pair3  # type: ignore[assignment]
    t_exhaust._writer = pair3  # type: ignore[assignment]
    reader_task3 = asyncio.create_task(t_exhaust._read_loop())
    try:
        with patch("OWNd.transport.serial.BUSY_RETRY_DELAY", 0.001):
            with pytest.raises(OWNNackError) as exc_info3:
                await t_exhaust.send("*1*1*702053501#9##", raise_on_error=True)
            assert exc_info3.value.busy is True
            assert len(pair3.written) == 3
    finally:
        t_exhaust._stopping = True
        reader_task3.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task3

    # 4. Plain NACK does not retry even when busy_retry=True
    pair4 = _FakeAsyncSerialPair(lambda tx: ["*#*0##"])
    t_plain = AsyncSerialTransport("/dev/ttyUSB0", busy_retry=True)
    t_plain._connected = True
    t_plain._reader = pair4  # type: ignore[assignment]
    t_plain._writer = pair4  # type: ignore[assignment]
    reader_task4 = asyncio.create_task(t_plain._read_loop())
    try:
        assert await t_plain.send("*1*1*702053501#9##") is None
        assert isinstance(t_plain.last_error, OWNNackError)
        assert t_plain.last_error.busy is False
        assert t_plain.last_error.reason == "nack"
        assert len(pair4.written) == 1
        with pytest.raises(OWNNackError) as exc_info4:
            await t_plain.send("*1*1*702053501#9##", raise_on_error=True)
        assert exc_info4.value.busy is False
    finally:
        t_plain._stopping = True
        reader_task4.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task4


@pytest.mark.asyncio
async def test_serial_transport_firmware_quirks_and_supervisor_restore():
    """Verify fw <= 1.2.3 synthesized ACK + is_status_reply, fw <= 1.2.0 TX/RX WHO 2 swap, and DIM 67 restore."""
    tapped: list[tuple[str, str]] = []
    received: list[OWNMessage | str] = []

    transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=Legrand3578Profile(),
        raw_frame_callback=lambda d, r: tapped.append((d, r)),
    )
    transport.register_listener(received.append)
    transport._connected = True
    transport._firmware_tuple = (1, 2, 0)

    def respond_quirks(tx: str) -> list[str]:
        if tx == "*#2*702053501#9##":
            # fw <= 1.2.0 swaps 1 <-> 2 on RX, and fw <= 1.2.3 synthesizes missing ACK!
            return ["*2*1*702053501#9##"]
        if tx == "*#1*702053501#9##":
            return ["*1*1*702053501#9##"]
        if tx == "*2*2*702053501#9##":
            # TX *2*1*... was swapped to *2*2*... on wire; RX *2*2*... swaps back to *2*1*...
            return ["*2*2*702053501#9##", "*#*1##"]
        if tx == "*2*1*702053501#9##":
            return ["*2*1*702053501#9##", "*#*1##"]
        if tx == "*13*65*##":
            return ["*#*1##"]
        return ["*#*1##"]

    pair = _FakeAsyncSerialPair(respond_quirks)
    transport._reader = pair  # type: ignore[assignment]
    transport._writer = pair  # type: ignore[assignment]
    reader_task = asyncio.create_task(transport._read_loop())
    try:
        # 1. fw <= 1.2.3 synthesized ACK + fw <= 1.2.0 RX swap (1 -> 2) + is_status_reply=True
        res = await transport.send("*#2*702053501#9##", is_status_request=True)
        assert res is True
        assert len(received) == 1
        assert str(received[0]) == "*2*2*702053501#9##"
        assert getattr(received[0], "is_status_reply", False) is True
        assert ("rx", "*2*1*702053501#9##") in tapped  # pre-rewrite raw wire token

        # WHO 1 status reply tags is_status_reply=True (1% on ZigBee dimmer)
        assert await transport.send("*#1*702053501#9##", is_status_request=True) is True
        assert getattr(received[-1], "is_status_reply", False) is True
        assert getattr(received[-1], "zigbee_status_brightness_percent", None) == 1

        # Unsolicited WHO 1 frame has is_status_reply=False
        pair.push_rx(b"*1*1*702053501#9##")
        await asyncio.sleep(0.02)
        assert getattr(received[-1], "is_status_reply", True) is False

        # 2. Bidirectional TX & RX swap on fw <= 1.2.0 (*2*1 -> wire *2*2, *2*2 -> wire *2*1; *2*0 untouched)
        assert await transport.send("*2*1*702053501#9##") is True
        assert b"*2*2*702053501#9##" in pair.written
        assert ("tx", "*2*2*702053501#9##") in tapped
        assert str(received[-1]) == "*2*1*702053501#9##"

        assert await transport.send("*2*2*702053501#9##") is True
        assert b"*2*1*702053501#9##" in pair.written
        assert str(received[-1]) == "*2*2*702053501#9##"

        assert await transport.send("*2*0*702053501#9##") is True
        assert b"*2*0*702053501#9##" in pair.written

        # fw > 1.2.0 does NOT swap WHO 2 TX or RX
        transport._firmware_tuple = (1, 2, 3)
        pair.written.clear()
        assert await transport.send("*2*1*702053501#9##") is True
        assert b"*2*1*702053501#9##" in pair.written
        assert str(received[-1]) == "*2*1*702053501#9##"

        # 3. Scan network -> unsolicited DIM 67 restores supervisor idempotently
        assert await transport.send(OWNGatewayCommand.scan_network()) is True
        pair.push_rx(b"*#13**67*3##")
        await asyncio.sleep(0.05)
        assert b"*13*66*##" in pair.written
        sup_count = pair.written.count(b"*13*66*##")
        pair.push_rx(b"*#13**67*3##")
        await asyncio.sleep(0.05)
        assert pair.written.count(b"*13*66*##") == sup_count

        # 4. auto_restore_supervisor=False suppresses internal *13*66*## after scan
        transport._auto_restore_supervisor = False
        assert await transport.send(OWNGatewayCommand.scan_network()) is True
        pair.push_rx(b"*#13**67*3##")
        await asyncio.sleep(0.05)
        assert pair.written.count(b"*13*66*##") == sup_count
    finally:
        transport._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task


@pytest.mark.asyncio
async def test_serial_transport_dim66_coalescing_offline_nack_and_orphan_ack_guard():
    """Verify multi-unit DIM 66 coalescing, fw 1.2.3 offline NACK, and late orphan-ACK absorption."""
    listener_msgs: list[OWNMessage | str] = []
    transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=Legrand3578Profile(),
    )
    transport.register_listener(listener_msgs.append)
    transport._connected = True

    pair = _FakeAsyncSerialPair(lambda _tx: [])
    transport._reader = pair  # type: ignore[assignment]
    transport._writer = pair  # type: ignore[assignment]
    reader_task = asyncio.create_task(transport._read_loop())
    try:
        # 1. 2-unit switch: unit 01 + ACK, then +30ms unit 02 + ACK -> both coalesced into one response!
        async def _feed_two_units() -> None:
            await asyncio.sleep(0.01)
            pair.push_rx(b"*#13*700020001#9*66*1*256##")
            pair.push_rx(b"*#*1##")
            await asyncio.sleep(0.03)
            pair.push_rx(b"*#13*700020002#9*66*1*256##")
            pair.push_rx(b"*#*1##")

        feeder = asyncio.create_task(_feed_two_units())
        res_multi = await transport.send(
            OWNGatewayCommand.get_product_info(1), is_status_request=True
        )
        await feeder
        assert isinstance(res_multi, list) and len(res_multi) == 2
        assert [e.zigbee_unit for e in res_multi] == ["01", "02"]  # type: ignore[union-attr]

        # 2. Offline fw 1.2.3 reply (*#13*700010000#9*66*2## + *#*0##) resolves immediately
        # and attaches the unreachable OWNGatewayEvent to OWNNackError.responses!
        async def _feed_offline_nack() -> None:
            await asyncio.sleep(0.01)
            pair.push_rx(b"*#13*700010000#9*66*2##")
            pair.push_rx(b"*#*0##")

        feeder_off = asyncio.create_task(_feed_offline_nack())
        with pytest.raises(OWNNackError) as nack_exc:
            await transport.send(
                OWNGatewayCommand.get_product_info(2),
                is_status_request=True,
                raise_on_error=True,
            )
        await feeder_off
        assert len(nack_exc.value.responses) == 1
        off_ev = nack_exc.value.responses[0]
        assert isinstance(off_ev, OWNGatewayEvent)
        assert off_ev.is_zigbee_product_unreachable is True
        assert off_ev.zigbee_product_index == 2

        # Index request does not match unindexed product reply; stale quiet callback is a no-op
        assert (
            transport._matches_pending_request(
                OWNGatewayCommand.get_product_info(0),
                OWNMessage.parse("*#13*702053501#9*66*256##"),
            )
            is False
        )
        stale_fut: asyncio.Future[list[OWNMessage | str] | bool | None] = (
            asyncio.get_running_loop().create_future()
        )
        transport._finish_dim66_quiet_window(stale_fut)
        assert not stale_fut.done()

        # 3. Late uncollected DIM 66 arriving while an unrelated command is in flight:
        #    the DIM 66 goes to listeners, its trailing *#*1## is absorbed within 50ms,
        #    and only the real command's *#*1## resolves send()!
        async def _feed_late_dim66_during_cmd() -> None:
            await asyncio.sleep(0.01)
            # Late unit 03 from index 1 arrives while *1*1*700030001#9## is waiting for ACK
            pair.push_rx(b"*#13*700020003#9*66*1*256##")
            await asyncio.sleep(0.001)
            pair.push_rx(b"*#*1##")  # orphan ACK -> must be absorbed!
            await asyncio.sleep(0.02)
            # Verify send_task is STILL waiting, then send real ACK
            assert not cmd_task.done()
            pair.push_rx(b"*#*1##")

        cmd_task = asyncio.create_task(transport.send("*1*1*700030001#9##"))
        feeder_late = asyncio.create_task(_feed_late_dim66_during_cmd())
        assert await cmd_task is True
        await feeder_late
        assert any(
            isinstance(m, OWNGatewayEvent) and m.zigbee_unit == "03"
            for m in listener_msgs
        )

        # 4. Late uncollected offline DIM 66 + BUSY/NACK (*#*6## + *#*0##) neither NACKs an
        #    in-flight command nor leaves the guard armed to swallow a subsequent real ACK!
        async def _feed_late_offline_dim66_nack() -> None:
            await asyncio.sleep(0.01)
            pair.push_rx(b"*#13*700020000#9*66*1##")
            await asyncio.sleep(0.003)
            pair.push_rx(b"*#*6##")  # orphan BUSY -> absorbed & keeps guard alive
            await asyncio.sleep(0.003)
            pair.push_rx(b"*#*0##")  # orphan NACK -> absorbed & clears guard!
            await asyncio.sleep(0.01)
            assert not cmd_nack_guard_task.done()
            pair.push_rx(b"*#*1##")  # real ACK for *1*1*700030001#9##

        cmd_nack_guard_task = asyncio.create_task(transport.send("*1*1*700030001#9##"))
        feeder_nack_guard = asyncio.create_task(_feed_late_offline_dim66_nack())
        assert await cmd_nack_guard_task is True
        await feeder_nack_guard

        # Non-ACK/NACK signaling clears _orphan_dim66_ack_until without absorbing
        pair.push_rx(b"*#13*700020000#9*66*1##")
        await asyncio.sleep(0.005)
        pair.push_rx(b"*99*0##")
        await asyncio.sleep(0.005)
        assert transport._orphan_dim66_ack_until == 0.0

        # Unsolicited *1*1*... during an in-flight DIMENSION_REQUEST (*#1*...*1##) on fw <= 1.2.3
        # must NOT be tagged is_status_reply=True or resolve the dimension request ahead of *#*0##!
        transport._firmware_tuple = (1, 2, 3)

        async def _feed_tap_before_dim1_nack() -> None:
            await asyncio.sleep(0.01)
            pair.push_rx(b"*1*1*700030001#9##")
            await asyncio.sleep(0.01)
            assert not dim1_task.done()
            pair.push_rx(b"*#*0##")

        dim1_task = asyncio.create_task(
            transport.send("*#1*700030001#9*1##", is_status_request=True)
        )
        feeder_dim1 = asyncio.create_task(_feed_tap_before_dim1_nack())
        assert await dim1_task is None
        assert transport.last_error is not None and transport.last_error.reason == "nack"
        await feeder_dim1
        tap_events = [
            m
            for m in listener_msgs
            if getattr(m, "who", None) == 1 and getattr(m, "what", None) == 1
        ]
        assert tap_events and getattr(tap_events[-1], "is_status_reply", True) is False

        # 5. Expired orphan-ACK guard (>15ms) clears deadline on stray signaling & does not absorb real ACK
        pair.push_rx(b"*#13*700020004#9*66*1*256##")
        await asyncio.sleep(0.03)  # > LATE_DIM66_ACK_GUARD (0.015s)
        pair.push_rx(b"*#*1##")  # hits expired orphan_deadline else branch
        await asyncio.sleep(0.005)
        pair.push_rx(b"*#13*700020004#9*66*1*256##")
        await asyncio.sleep(0.03)
        async def _ack_after_delay() -> None:
            await asyncio.sleep(0.01)
            pair.push_rx(b"*#*1##")

        ack_task = asyncio.create_task(_ack_after_delay())
        assert await transport.send("*1*0*700030001#9##") is True
        await ack_task

        # 6. Bootloader *13*12*## and *13*12## are refused as destructive_frame on serial send()
        assert await transport.send("*13*12*##") is None
        assert (
            transport.last_error is not None
            and transport.last_error.reason == "destructive_frame"
        )
        assert await transport.send("*13*12##") is None
        assert (
            transport.last_error is not None
            and transport.last_error.reason == "destructive_frame"
        )
    finally:
        transport._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task


@pytest.mark.asyncio
async def test_serial_transport_boot_noise_callbacks_errors_and_reconnect():
    """Verify boot noise stripping, callback safety, send errors, and reconnect loop."""
    states: list[bool] = []
    tapped: list[tuple[str, str]] = []

    def bad_state_cb(val: bool) -> None:
        states.append(val)
        raise RuntimeError("boom state")

    def bad_raw_cb(direction: str, raw: str) -> None:
        tapped.append((direction, raw))
        raise RuntimeError("boom raw")

    transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        handshake=False,
        reconnect=True,
        on_state_change=bad_state_cb,
        raw_frame_callback=bad_raw_cb,
    )
    transport.raw_frame_callback = bad_raw_cb

    pair1 = _FakeAsyncSerialPair(lambda tx: ["*#*1##"])
    pair2 = _FakeAsyncSerialPair(lambda tx: ["*#*1##"])

    with (
        patch(
            "OWNd.transport.serial.open_serial_connection",
            new=AsyncMock(side_effect=[(pair1, pair1), OSError("wait"), (pair2, pair2)]),
        ),
        patch("OWNd.transport.serial.RECONNECT_BACKOFF_STEPS", (0.005,)),
    ):
        assert await transport.connect() is True
        assert await transport.connect() is True  # already connected short-circuit
        assert states == [True]

        # Boot noise before '*' in _read_loop
        pair1.push_rx(b"BOOT_BANNER\r\n*1*1*702053501#9##")
        await asyncio.sleep(0.02)
        assert ("rx", "BOOT_BANNER") in tapped
        assert ("rx", "*1*1*702053501#9##") in tapped

        # Unexpected EOF triggers disconnect callback and reconnect loop
        pair1.push_rx(OSError("USB unplugged"))  # type: ignore[arg-type]
        for _ in range(50):
            if states == [True, False, True]:
                break
            await asyncio.sleep(0.01)
        assert states == [True, False, True]
        await transport.disconnect()
        assert states == [True, False, True, False]

    # Error paths on send(): destructive, invalid, timeout, drain failure, unexpected signaling, connection lost
    mock_writer = MagicMock()
    mock_writer.write = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.close = MagicMock()
    mock_writer.wait_closed = AsyncMock()
    transport._writer = mock_writer
    transport._connected = True
    transport._stopping = False

    # Destructive frame
    assert await transport.send("*#4*1*22##") is None
    assert transport.last_error is not None and transport.last_error.reason == "destructive_frame"
    with pytest.raises(OWNProtocolError):
        await transport.send("*#4*1*22##", raise_on_error=True)

    # Invalid frame
    assert await transport.send("not_valid") is None
    assert transport.last_error is not None and transport.last_error.reason == "invalid_frame"
    with pytest.raises(OWNProtocolError):
        await transport.send("not_valid", raise_on_error=True)

    # Timeout with raise_on_error=True
    with pytest.raises(OWNTimeoutError):
        await transport.send("*1*1*12##", timeout=0.01, raise_on_error=True)

    # Drain raises SerialException
    mock_writer.drain = AsyncMock(side_effect=SerialException("write failed"))
    assert await transport.send("*1*1*12##") is None
    assert transport.last_error is not None and transport.last_error.reason == "connection_lost"
    with pytest.raises(Exception) as exc_w:
        await transport.send("*1*1*12##", raise_on_error=True)
    assert getattr(exc_w.value, "reason", None) == "connection_lost"

    # Unexpected signaling response (e.g. *#1234##) while connected
    mock_writer.drain = AsyncMock()

    async def send_weird_signaling():
        await asyncio.sleep(0.01)
        transport._process_frame("*#1234##")

    asyncio.create_task(send_weird_signaling())
    with pytest.raises(OWNProtocolError):
        await transport.send("*1*1*12##", raise_on_error=True)

    # Connection dropped mid-send
    async def drop_mid_send():
        await asyncio.sleep(0.01)
        transport._connected = False
        if transport._pending_future and not transport._pending_future.done():
            transport._pending_future.set_result(None)

    asyncio.create_task(drop_mid_send())
    assert await transport.send("*1*1*12##") is None
    assert transport.last_error is not None and transport.last_error.reason == "connection_lost"

    # Malformed WHO 13 clock frame on wire handled safely
    assert transport._parse_frame("*#13**1*99*99*99*2026##") is None
    # Pending lost connection before lock acquisition branch
    transport._connected = True
    transport._writer = mock_writer
    orig_acquire = transport._command_lock.acquire

    async def drop_on_acquire():
        await orig_acquire()
        transport._connected = False
        return True

    with patch.object(transport._command_lock, "acquire", side_effect=drop_on_acquire):
        assert await transport.send("*1*1*12##", raise_on_error=False) is None
        assert transport.last_error is not None and transport.last_error.reason == "connection_lost"
        transport._connected = True
        with pytest.raises(Exception) as exc_lost:
            await transport.send("*1*1*12##", raise_on_error=True)
        assert getattr(exc_lost.value, "reason", None) == "connection_lost"

    # Handshake succeeding even when FW / IEEE queries return empty (non-list) or unmatched-list replies
    pair_minimal = _FakeAsyncSerialPair(
        lambda tx: ["*#13**15*4##", "*#*1##"] if tx in ("*#13**16##", "*#13**12##") else ["*#*1##"]
    )
    t_minimal = AsyncSerialTransport("/dev/ttyUSB4", reconnect=False)
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair_minimal, pair_minimal)),
    ):
        assert await t_minimal.connect() is True
    assert t_minimal.firmware_version is None
    assert t_minimal.ieee_address is None
    await t_minimal.disconnect()

    def unmatched_list_responder(tx: str) -> list[str]:
        if tx == "*#13**16##":
            return ["*#13**16##", "*#*1##"]
        if tx == "*#13**12##":
            return ["*#13**12*0*3*80*1*214*135##", "*#*1##"]
        return ["*#*1##"]

    pair_unmatched = _FakeAsyncSerialPair(unmatched_list_responder)
    t_unmatched = AsyncSerialTransport("/dev/ttyUSB4", reconnect=False)
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair_unmatched, pair_unmatched)),
    ):
        assert await t_unmatched.connect() is True
    assert t_unmatched.firmware_version is None
    assert t_unmatched.ieee_address is None
    await t_unmatched.disconnect()

    # _reconnect_loop exits cleanly at loop condition when _open_and_handshake stops transport
    t_rec_stop = AsyncSerialTransport("/dev/ttyUSB6", handshake=False, reconnect=True)
    t_rec_stop._stopping = False
    t_rec_stop._auto_reconnect_enabled = True

    async def fail_and_stop(*, raise_on_error: bool = False) -> bool:
        del raise_on_error
        t_rec_stop._stopping = True
        return False

    with (
        patch("OWNd.transport.serial.RECONNECT_BACKOFF_STEPS", (0.001,)),
        patch.object(t_rec_stop, "_open_and_handshake", side_effect=fail_and_stop),
    ):
        await t_rec_stop._reconnect_loop()

    # DIM 67 unsolicited scan count does not spawn restore task when disconnected
    t_rec_stop._connected = False
    t_rec_stop._scan_pending_supervisor = True
    t_rec_stop._process_frame("*#13**67*2##")
    assert t_rec_stop._scan_pending_supervisor is False
    assert t_rec_stop._supervisor_restore_task is None

    # _reconnect_loop cancelled via disconnect() while sleeping
    t_rec_cancel = AsyncSerialTransport("/dev/ttyUSB5", handshake=False, reconnect=True)
    t_rec_cancel._stopping = False
    t_rec_cancel._auto_reconnect_enabled = True
    with patch("OWNd.transport.serial.RECONNECT_BACKOFF_STEPS", (5.0,)):
        t_rec_cancel._reconnect_task = asyncio.create_task(t_rec_cancel._reconnect_loop())
        await asyncio.sleep(0.01)
        await t_rec_cancel.disconnect()

    # _restore_supervisor when disconnected is a no-op
    t_rec_cancel._connected = False
    await t_rec_cancel._restore_supervisor()

    # _matches_pending_request bare *#13**66## against non-empty where reply (line 409)
    assert t_rec_cancel._matches_pending_request(
        OWNMessage.parse("*#13**66##"), OWNMessage.parse("*#13*702053501#9*66*256##")
    ) is False

    # Disconnect cancels active reconnect_task and restore_task
    transport._reconnect_task = asyncio.create_task(asyncio.sleep(10))
    transport._supervisor_restore_task = asyncio.create_task(asyncio.sleep(10))
    await transport.disconnect()

    # _reconnect_loop exits cleanly if stopped after sleep
    transport._stopping = False
    transport._auto_reconnect_enabled = True

    async def stop_during_sleep(_delay: float) -> None:
        transport._stopping = True

    with (
        patch("OWNd.transport.serial.RECONNECT_BACKOFF_STEPS", (0.001,)),
        patch("asyncio.sleep", side_effect=stop_during_sleep),
    ):
        await transport._reconnect_loop()

    # Handshake cancellation and _restore_supervisor exception safety
    pair_cancel = _FakeAsyncSerialPair(lambda tx: [])
    t_cancel = AsyncSerialTransport("/dev/ttyUSB2", handshake=True)
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(return_value=(pair_cancel, pair_cancel)),
    ):
        connect_task = asyncio.create_task(t_cancel.connect())
        await asyncio.sleep(0.01)
        connect_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connect_task

    t_cancel._connected = True
    with patch.object(t_cancel, "send", side_effect=RuntimeError("restore err")):
        await t_cancel._restore_supervisor()

    # Connect cancels stale reconnect_task; _matches_status_reply_quirk & _matches_pending_request edges
    t_edge = AsyncSerialTransport("/dev/ttyUSB3", handshake=False)
    t_edge._reconnect_task = asyncio.create_task(asyncio.sleep(10))
    with patch(
        "OWNd.transport.serial.open_serial_connection",
        new=AsyncMock(side_effect=OSError("no device")),
    ):
        assert await t_edge.connect() is False
    assert t_edge._matches_status_reply_quirk(None, None) is False
    assert t_edge._matches_status_reply_quirk(
        OWNMessage.parse("*#13**16##"), OWNMessage.parse("*1*1*12##")
    ) is False
    req66 = OWNGatewayCommand.get_product_info(0)
    assert t_edge._matches_pending_request(req66, OWNMessage.parse("*#13**16*1*2*3##")) is False
    assert t_edge._matches_pending_request(
        OWNMessage.parse("*#13**73##"), OWNMessage.parse("*#13**16*1*2*3##")
    ) is False
    assert t_edge._matches_pending_request(
        OWNMessage.parse("*#1*12*1##"), OWNMessage.parse("*#1*99*1*150*0##")
    ) is False
    # Stray signaling while no pending request
    t_edge._process_frame("*#*1##")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pty required")
@pytest.mark.asyncio
async def test_serial_transport_real_serialx_pty_handshake_and_ebusy():
    """Exercise real serialx over POSIX pty: full handshake, DIM 66 discovery, and EBUSY."""
    import pty
    import tty

    master_fd, slave_fd = pty.openpty()
    tty.setraw(master_fd)
    tty.setraw(slave_fd)
    slave_path = os.ttyname(slave_fd)

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    async def pty_emulator() -> None:
        buf = bytearray()
        while not stop_event.is_set():
            try:
                chunk = await loop.run_in_executor(None, os.read, master_fd, 256)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            while b"##" in buf:
                idx = buf.index(b"##")
                frame = bytes(buf[: idx + 2]).decode()
                del buf[: idx + 2]
                if frame == "*13*60*##":
                    os.write(master_fd, b"*#*1##")
                elif frame == "*#13**16##":
                    os.write(master_fd, b"*#13**16*1*2*4##*#*1##")
                elif frame == "*13*66*##":
                    os.write(master_fd, b"*#*1##")
                elif frame == "*#13**12##":
                    os.write(master_fd, b"*#13**12*0*3*80*0*0*1*2*3##*#*1##")
                elif frame == "*#13**66*0##":
                    os.write(master_fd, b"*#13*702053501#9*66*0*256##*#*1##")
                elif frame == "*1*1*702053501#9##":
                    os.write(master_fd, b"*#*1##")

    emu_task = asyncio.create_task(pty_emulator())
    transport = AsyncSerialTransport(slave_path, baudrate=19200, reconnect=False)
    contender = AsyncSerialTransport(slave_path, baudrate=19200, reconnect=False)
    try:
        assert await transport.connect(raise_on_error=True) is True
        assert transport.ieee_address == "00:03:50:00:00:01:02:03"
        assert transport.firmware_version_tuple == (1, 2, 4)

        # Exclusive lock check via second serialx connection -> EBUSY (port_busy)
        assert await contender.connect() is False
        assert contender.last_error is not None
        assert contender.last_error.reason == "port_busy"

        # Real DIM 66 discovery + lighting command over pty
        prod = await transport.send(
            OWNGatewayCommand.get_product_info(0), is_status_request=True
        )
        assert isinstance(prod, list) and len(prod) == 1
        assert isinstance(prod[0], OWNGatewayEvent)
        assert prod[0].zigbee_device_type == "On/Off Switch"
        assert await transport.send("*1*1*702053501#9##") is True
    finally:
        stop_event.set()
        await transport.disconnect()
        await contender.disconnect()
        for fd in (master_fd, slave_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        emu_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await emu_task


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX runtime serialx test")
@pytest.mark.asyncio
async def test_serial_transport_real_serialx_socket_uri():
    """Exercise real serialx over socket://127.0.0.1:<port>."""

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                data = await reader.readuntil(b"##")
                frame = data.decode()
                if frame == "*13*60*##":
                    writer.write(b"*#*1##")
                elif frame == "*#13**16##":
                    writer.write(b"*#13**16*1*2*4##*#*1##")
                elif frame == "*13*66*##":
                    writer.write(b"*#*1##")
                elif frame == "*#13**12##":
                    writer.write(b"*#13**12*0*3*80*0*0*1*2*3##*#*1##")
                elif frame == "*1*1*702053501#9##":
                    writer.write(b"*#*1##")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    transport = AsyncSerialTransport(
        f"socket://127.0.0.1:{port}", baudrate=19200, reconnect=False
    )
    try:
        assert await transport.connect() is True
        assert transport.ieee_address == "00:03:50:00:00:01:02:03"
        assert await transport.send("*1*1*702053501#9##") is True
    finally:
        await transport.disconnect()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_serial_wire_debug_logging_back_to_back_and_chunk_redaction(caplog):
    """Verify raw pre-framing RX/TX debug logs, back-to-back framing, and chunk-safe IPv4/EUI-64 redaction."""
    import logging

    tapped: list[tuple[str, str]] = []
    received: list[OWNMessage | str] = []
    transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=Legrand3578Profile(),
        raw_frame_callback=lambda d, r: tapped.append((d, r)),
        reconnect=False,
    )
    assert transport._logger.name == "OWNd.transport.serial"
    transport.register_listener(received.append)
    transport._connected = True

    pair = _FakeAsyncSerialPair(lambda tx: ["*#*1##"] if tx == "*13*66*##" else [])
    transport._reader = pair  # type: ignore[assignment]
    transport._writer = pair  # type: ignore[assignment]
    reader_task = asyncio.create_task(transport._read_loop())
    try:
        with caplog.at_level(logging.DEBUG, logger="OWNd.transport.serial"):
            # 1. Raw TX debug logging + ACK RX logging
            assert await transport.send("*13*66*##") is True
            assert "Serial TX raw (9 B): b'*13*66*##'" in caplog.text
            assert "Serial RX frame: *#*1##" in caplog.text

            # 2. Back-to-back frames in a single OS/USB chunk
            pair.push_rx(b"*1*1*789309801#9##*13*33*789309800#9##")
            await asyncio.sleep(0.02)
            assert (
                "Serial RX raw (38 B): b'*1*1*789309801#9##*13*33*789309800#9##'"
                in caplog.text
            )
            assert "Serial RX frame: *1*1*789309801#9##" in caplog.text
            assert "Serial RX frame: *13*33*789309800#9##" in caplog.text
            assert len(received) == 2
            assert getattr(received[1], "is_zigbee_join", False) is True

            # 3. Frame split across chunks + noise prefix + non-UTF-8 noise + starless frame
            pair.push_rx(b"*13*33*789")
            pair.push_rx(b"309900#9##")
            pair.push_rx(b"BOOT_PREFIX\r\n*1*0*789309801#9##")
            pair.push_rx(b"\xff\xfe\x00*13*33*789309802#9##")
            pair.push_rx(b"NO_STAR_TOKEN##")
            await asyncio.sleep(0.02)
            assert "Discarding serial RX noise prefix `BOOT_PREFIX`." in caplog.text
            assert "Serial RX raw (23 B): b'\\xff\\xfe\\x00*13*33*789309802#9##'" in caplog.text
            assert getattr(received[-2], "is_zigbee_join", False) is True
            assert received[-1] == "NO_STAR_TOKEN##"

            # 4. Complete + arbitrary split-boundary redaction of DIM 10 & DIM 12
            caplog.clear()
            pair.push_rx(
                b"*#13**10*192*0*2*55##*#13**12*0*3*80*11*22*33*44*55##"
            )
            await asyncio.sleep(0.02)
            assert "*#13**10*REDACTED##" in caplog.text
            assert "*#13**12*REDACTED##" in caplog.text
            assert "192*0*2*55" not in caplog.text
            assert "11*22*33*44*55" not in caplog.text

        # Test _redact_rx_chunk across every 2-part split AND 1-byte streaming
        secret = b"*#13**12*0*3*80*99*88*77*66*55##*#*1##"
        for split_idx in range(1, len(secret)):
            t_check = AsyncSerialTransport("/dev/ttyUSB0", handshake=False)
            out1 = t_check._redact_rx_chunk(secret[:split_idx])
            out2 = t_check._redact_rx_chunk(secret[split_idx:])
            for leaked in (b"99*88", b"77*66", b"66*55"):
                assert leaked not in out1, (split_idx, out1)
                assert leaked not in out2, (split_idx, out2)

        t_stream = AsyncSerialTransport("/dev/ttyUSB0", handshake=False)
        byte_logs = [
            t_stream._redact_rx_chunk(secret[i : i + 1]) for i in range(len(secret))
        ]
        # Multi-chunk payload continuation: digits chunk -> digits chunk -> ## chunk
        t_multi = AsyncSerialTransport("/dev/ttyUSB0", handshake=False)
        assert t_multi._redact_rx_chunk(b"*#13**12*99") == b"*#13**12*REDACTED"
        assert t_multi._redact_rx_chunk(b"*88*77") == b"REDACTED"
        assert t_multi._redact_rx_chunk(b"##") == b"##"
        for part in byte_logs:
            assert b"9" not in part and b"8" not in part
    finally:
        transport._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task


@pytest.mark.asyncio
async def test_serial_unterminated_buffer_timeout_eof_and_limit_overrun(caplog):
    """Verify partial/unterminated RX buffer logging on send TimeoutError, EOF, and LimitOverrunError."""
    import logging

    logger = logging.getLogger("OWNd.test.serial_partial")

    # 1. TimeoutError with partial sensitive DIM 12 bytes in _rx_buf -> logged redacted, then EOF
    pair_timeout = _FakeAsyncSerialPair(lambda _tx: [])
    t_to = AsyncSerialTransport(
        "/dev/ttyUSB0", logger=logger, handshake=False, reconnect=False
    )
    t_to._reader = pair_timeout  # type: ignore[assignment]
    t_to._writer = pair_timeout  # type: ignore[assignment]
    t_to._connected = True
    reader_task = asyncio.create_task(t_to._read_loop())
    with caplog.at_level(logging.DEBUG, logger="OWNd.test.serial_partial"):
        pair_timeout.push_rx(b"*#13**12*0*3*80*99")
        await asyncio.sleep(0.01)
        assert await t_to.send("*13*60*##", timeout=0.02) is None
        assert (
            "Serial RX partial/unterminated buffer (18 B): b'*#13**12*REDACTED'"
            in caplog.text
        )
        assert "80*99" not in caplog.text

        # EOF (b"") flushes remaining partial buffer in finally and logs connection lost
        caplog.clear()
        pair_timeout.push_rx(b"")
        await reader_task
        assert "Serial connection lost" in caplog.text
        assert "Serial RX partial/unterminated buffer (18 B)" in caplog.text

    # 2. LimitOverrunError when > MAX_RX_BUFFER arrives without ##
    pair_over = _FakeAsyncSerialPair(lambda _tx: [])
    t_over = AsyncSerialTransport(
        "/dev/ttyUSB0", logger=logger, handshake=False, reconnect=False
    )
    t_over._reader = pair_over  # type: ignore[assignment]
    t_over._writer = pair_over  # type: ignore[assignment]
    t_over._connected = True
    with (
        patch("OWNd.transport.serial.MAX_RX_BUFFER", 16),
        caplog.at_level(logging.DEBUG, logger="OWNd.test.serial_partial"),
    ):
        over_task = asyncio.create_task(t_over._read_loop())
        pair_over.push_rx(b"*1*1*78930980123456789")
        await over_task
        assert "Separator is not found" in caplog.text
        assert "Serial RX partial/unterminated buffer" in caplog.text
        assert len(t_over._rx_buf) == 0


@pytest.mark.asyncio
async def test_serial_corrupted_prefix_resync_and_who13_preservation(caplog):
    """Verify corrupted predecessor resync, false-positive guard, and WHO=13 join/leave preservation."""
    import logging

    logger = logging.getLogger("OWNd.test.serial_resync")
    tapped: list[tuple[str, str]] = []
    received: list[OWNMessage | str] = []

    transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        logger=logger,
        gateway=Legrand3578Profile(),
        raw_frame_callback=lambda d, r: tapped.append((d, r)),
        reconnect=False,
    )
    transport.register_listener(received.append)
    transport._connected = True
    pair = _FakeAsyncSerialPair(lambda _tx: [])
    transport._reader = pair  # type: ignore[assignment]
    transport._writer = pair  # type: ignore[assignment]
    reader_task = asyncio.create_task(transport._read_loop())
    try:
        # 1. Missing '#' before join (*1*1*789309801#9#*13*33*789309800#9##) with DEBUG enabled
        with caplog.at_level(logging.DEBUG, logger="OWNd.test.serial_resync"):
            pair.push_rx(b"*1*1*789309801#9#*13*33*789309800#9##")
            await asyncio.sleep(0.02)
            assert (
                "Discarding corrupted serial RX prefix `*1*1*789309801#9#` before `*13*33*789309800#9##`."
                in caplog.text
            )
            assert ("rx", "*1*1*789309801#9#") in tapped
            assert ("rx", "*13*33*789309800#9##") in tapped
            assert getattr(received[-1], "is_zigbee_join", False) is True

        # 2. Missing '##' variants with DEBUG disabled (WARNING level) + bit-error non-resync guard
        logger.setLevel(logging.WARNING)
        pair.push_rx(b"*1*1*789309801#9*13*33*789309800#9##")
        pair.push_rx(b"*1*1*789309801#9*13*66*##")
        pair.push_rx(b"*1*1*789309801#9*#*1##")
        # Corrupted single dimension reply (*#\x933**16*1*2*3##) must NOT conjure a fake *1*2*3## event!
        pair.push_rx(b"*#\x933**16*1*2*3##")
        await asyncio.sleep(0.02)
        assert isinstance(received[-1], str) and received[-1].endswith("*16*1*2*3##")

        # 3. Unsolicited WHO=13 join/leave arriving during DIM 66 quiet window & orphan ACK guard
        received.clear()

        def respond_dim66_then_orphan(tx: str) -> list[str]:
            if tx == "*#13**66*0##":
                return ["*#13*789309800#9*66*0*256##", "*#*1##"]
            return []

        pair._responder = respond_dim66_then_orphan
        send_task = asyncio.create_task(
            transport.send("*#13**66*0##", is_status_request=True)
        )
        await asyncio.sleep(0.01)
        # During the 90 ms DIM 66 quiet window, a ZigBee join & leave arrive
        pair.push_rx(b"*13*33*789309800#9##*13*34*789309801#9##")
        res = await send_task
        assert isinstance(res, list) and len(res) == 1
        assert len(received) == 2
        assert getattr(received[0], "is_zigbee_join", False) is True
        assert getattr(received[1], "is_zigbee_leave", False) is True

        # During orphan ACK guard window, WHO=13 join is still delivered while trailing ACK is absorbed
        received.clear()
        transport._orphan_dim66_ack_until = asyncio.get_running_loop().time() + 0.05
        pair.push_rx(b"*#*1##*13*33*789309805#9##")
        await asyncio.sleep(0.02)
        assert len(received) == 1
        assert getattr(received[0], "is_zigbee_join", False) is True

        # Corrupted dimension writes (*#x*...*#<DIM>*...##) must NOT fabricate *#<DIM>*...##
        for bad_write in (
            b"*#x*32818401#9*#1*150*0##",
            b"*#x*32818401#*#1*150*0##",
            b"*#x*12*#1234##",
        ):
            received.clear()
            pair.push_rx(bad_write)
            await asyncio.sleep(0.02)
            assert len(received) == 1
            assert isinstance(received[0], str)
            assert received[0].startswith("*#x*")

        # Valid resync after missing second '#' on SCS frame & empty-WHERE WHO 13 dimension reply
        received.clear()
        pair.push_rx(b"*1*1*12#*1*0*12##")
        pair.push_rx(b"*1*1*789309801#9*#13**67*3##")
        await asyncio.sleep(0.02)
        assert len(received) == 2
        assert str(received[0]) == "*1*0*12##"
        assert getattr(received[1], "network_product_count", None) == 3
    finally:
        transport._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task


@pytest.mark.asyncio
async def test_serial_reconnect_storm_handshake_link_drop_and_disconnect_races():
    """Verify Critical #1 reconnect storm fix, High #3 mid-handshake drop, and High #4 connect/disconnect races."""
    from OWNd.exceptions import OWNConnectionError

    # 1. Critical #1: Reconnect attempt failing step 1 (*13*60*##) once then succeeding must NOT spawn duplicate _reconnect_loop!
    pair_ok1 = _FakeAsyncSerialPair(
        lambda tx: ["*#13**16*1*2*4##", "*#*1##"]
        if tx == "*#13**16##"
        else (["*#13**12*0*3*80*0*0*1*2*3##", "*#*1##"] if tx == "*#13**12##" else ["*#*1##"])
    )
    pair_booting = _FakeAsyncSerialPair(lambda _tx: ["*#*0##"])
    pair_ok2 = _FakeAsyncSerialPair(
        lambda tx: ["*#13**16*1*2*4##", "*#*1##"]
        if tx == "*#13**16##"
        else (["*#13**12*0*3*80*0*0*1*2*3##", "*#*1##"] if tx == "*#13**12##" else ["*#*1##"])
    )
    states: list[bool] = []
    t_storm = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=Legrand3578Profile(),
        reconnect=True,
        on_state_change=states.append,
    )
    orig_reconnect_loop = t_storm._reconnect_loop
    reconnect_spawns = 0

    async def counted_reconnect_loop() -> None:
        nonlocal reconnect_spawns
        reconnect_spawns += 1
        await orig_reconnect_loop()

    t_storm._reconnect_loop = counted_reconnect_loop  # type: ignore[method-assign]
    with (
        patch(
            "OWNd.transport.serial.open_serial_connection",
            new=AsyncMock(
                side_effect=[(pair_ok1, pair_ok1), (pair_booting, pair_booting), (pair_ok2, pair_ok2)]
            ),
        ),
        patch("OWNd.transport.serial.RECONNECT_BACKOFF_STEPS", (0.005,)),
    ):
        assert await t_storm.connect() is True
        assert t_storm.is_connected is True
        pair_ok1.push_rx(b"")  # USB unplug EOF -> spawns _reconnect_loop #1
        for _ in range(80):
            if states == [True, False, True]:
                break
            await asyncio.sleep(0.005)
        assert states == [True, False, True]
        assert reconnect_spawns == 1
        assert t_storm.is_connected is True
        await t_storm.disconnect()
        assert t_storm.is_connected is False

    # 2. High #3: Link drop during step 1, step 2, step 3, and step 4 + NACK on steps 2-4
    for drop_on_tx in ("*13*60*##", "*#13**16##", "*13*66*##", "*#13**12##"):
        pair_drop: _FakeAsyncSerialPair | None = None

        def respond_drop(tx: str, target_tx: str = drop_on_tx) -> list[str]:
            assert pair_drop is not None
            if tx == target_tx:
                pair_drop.push_rx(b"")  # EOF mid-handshake!
                return []
            return ["*#*1##"]

        pair_drop = _FakeAsyncSerialPair(respond_drop)
        t_drop = AsyncSerialTransport("/dev/ttyUSB0", reconnect=False)
        with patch(
            "OWNd.transport.serial.open_serial_connection",
            new=AsyncMock(return_value=(pair_drop, pair_drop)),
        ):
            with pytest.raises(OWNConnectionError) as exc_drop:
                await t_drop.connect(raise_on_error=True)
            assert exc_drop.value.reason == "connection_lost"
        assert t_drop.is_connected is False
        assert t_drop._writer is None
        assert t_drop._reconnect_task is None

    for nack_on_tx in ("*#13**16##", "*13*66*##", "*#13**12##"):
        pair_nack = _FakeAsyncSerialPair(
            lambda tx, target_tx=nack_on_tx: ["*#*0##"] if tx == target_tx else ["*#*1##"]
        )
        t_hs_nack = AsyncSerialTransport("/dev/ttyUSB0", reconnect=False)
        with patch(
            "OWNd.transport.serial.open_serial_connection",
            new=AsyncMock(return_value=(pair_nack, pair_nack)),
        ):
            assert await t_hs_nack.connect() is False
            assert isinstance(t_hs_nack.last_error, OWNNackError)
            assert t_hs_nack.is_connected is False

    # 3. High #4: disconnect() racing with open_serial_connection() and _run_handshake(), plus concurrent connect()
    open_gate = asyncio.Event()
    entered_open = asyncio.Event()
    pair_race = _FakeAsyncSerialPair(lambda _tx: ["*#*1##"])

    async def gated_open(**_kwargs):
        entered_open.set()
        await open_gate.wait()
        return pair_race, pair_race

    t_race_open = AsyncSerialTransport("/dev/ttyUSB0", handshake=False)
    with patch("OWNd.transport.serial.open_serial_connection", side_effect=gated_open):
        c_task = asyncio.create_task(t_race_open.connect())
        await entered_open.wait()
        await t_race_open.disconnect()
        open_gate.set()
        assert await c_task is False
        assert t_race_open.is_connected is False
        assert pair_race.closed is True
        assert isinstance(t_race_open.last_error, OWNConnectionError)
        assert t_race_open.last_error.reason == "connection_closed"

    # Same open race with raise_on_error=True
    open_gate2 = asyncio.Event()
    entered_open2 = asyncio.Event()
    pair_race2 = _FakeAsyncSerialPair(lambda _tx: ["*#*1##"])

    async def gated_open2(**_kwargs):
        entered_open2.set()
        await open_gate2.wait()
        return pair_race2, pair_race2

    t_race_open2 = AsyncSerialTransport("/dev/ttyUSB0", handshake=False)
    with patch("OWNd.transport.serial.open_serial_connection", side_effect=gated_open2):
        c_task2 = asyncio.create_task(t_race_open2.connect(raise_on_error=True))
        await entered_open2.wait()
        await t_race_open2.disconnect()
        open_gate2.set()
        with pytest.raises(OWNConnectionError) as exc_closed:
            await c_task2
        assert exc_closed.value.reason == "connection_closed"
        assert t_race_open2.is_connected is False

    # disconnect() racing after _run_handshake() / handshake=False writer drop before _set_connected(True)
    pair_hs_race = _FakeAsyncSerialPair(lambda _tx: ["*#*1##"])
    t_race_hs = AsyncSerialTransport("/dev/ttyUSB0", handshake=True)

    async def stop_during_handshake() -> bool:
        t_race_hs._stopping = True
        t_race_hs._last_error = None
        return True

    with (
        patch(
            "OWNd.transport.serial.open_serial_connection",
            new=AsyncMock(return_value=(pair_hs_race, pair_hs_race)),
        ),
        patch.object(t_race_hs, "_run_handshake", side_effect=stop_during_handshake),
    ):
        assert await t_race_hs.connect(raise_on_error=False) is False
        assert t_race_hs.is_connected is False
        with pytest.raises(OWNConnectionError):
            await t_race_hs.connect(raise_on_error=True)

    # Concurrent connect() serialization: second connect() reuses first connection cleanly
    pair_conc = _FakeAsyncSerialPair(lambda _tx: ["*#*1##"])
    t_conc = AsyncSerialTransport("/dev/ttyUSB0", handshake=True, reconnect=False)
    open_mock = AsyncMock(return_value=(pair_conc, pair_conc))
    with patch("OWNd.transport.serial.open_serial_connection", new=open_mock):
        r1, r2 = await asyncio.gather(t_conc.connect(), t_conc.connect())
        assert r1 is True and r2 is True
        assert open_mock.await_count == 1
        await t_conc.disconnect()


@pytest.mark.asyncio
async def test_serial_busy_status_quirk_demux_redaction_and_tcp_timeout(caplog):
    """Verify High #5, High #10, Medium #1-3, #8-9, and Low #1-2 fixes."""
    import importlib
    import logging
    import OWNd.transport as transport_pkg
    from OWNd.exceptions import OWNConnectionError
    from OWNd.profiles import F454Profile
    from OWNd.transport.serial import _initial_firmware, _serial_exception_type

    # 1. Low #1: transport.__getattr__ lazy AsyncSerialTransport + unknown AttributeError + _serial_exception_type without serialx
    assert transport_pkg.__getattr__("AsyncSerialTransport") is AsyncSerialTransport
    with pytest.raises(AttributeError, match="has no attribute"):
        transport_pkg.__getattr__("DoesNotExist")
    with patch.dict(sys.modules, {"serialx": None}):
        assert _serial_exception_type() is OSError
        importlib.reload(transport_pkg)
        assert transport_pkg.AsyncTcpTransport is AsyncTcpTransport
    importlib.reload(transport_pkg)

    # 2. Medium #8 & #9: handshake=False firmware init & BlockingIOError / EAGAIN / EWOULDBLOCK -> port_busy
    t_fw = AsyncSerialTransport(
        "/dev/ttyUSB0", gateway=Legrand3578Profile("1.2.0"), handshake=False
    )
    assert t_fw.firmware_version == "1.2.0"
    assert t_fw.firmware_version_tuple == (1, 2, 0)
    gw_fw = OWNGateway({"address": "/dev/ttyUSB0", "modelName": "3578", "modelNumber": "1.2.3"})
    assert _initial_firmware(gw_fw) == ("1.2.3", (1, 2, 3))
    assert _initial_firmware(Legrand3578Profile("1.2")) == ("1.2", None)

    for busy_exc in (
        BlockingIOError(errno.EAGAIN, "flock busy"),
        OSError(errno.EWOULDBLOCK, "would block"),
    ):
        assert t_fw._classify_open_error(busy_exc).reason == "port_busy"
    chained = SerialException("lock error")
    chained.__cause__ = BlockingIOError("locked")
    assert t_fw._classify_open_error(chained).reason == "port_busy"

    # 3. High #5, Medium #1, #2, #3, Low #2 on live serial demux
    received: list[OWNMessage | str] = []
    t_ser = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=Legrand3578Profile("1.2.0"),
        handshake=False,
        reconnect=False,
    )
    t_ser.register_listener(received.append)
    pair = _FakeAsyncSerialPair(lambda _tx: [])
    t_ser._reader = pair  # type: ignore[assignment]
    t_ser._writer = pair  # type: ignore[assignment]
    t_ser._connected = True
    reader_task = asyncio.create_task(t_ser._read_loop())
    try:
        # High #5: BUSY (*#*6##) + unsolicited *1*1*<W>#9## before *#*0## on fw <= 1.2.3
        async def _feed_busy_plus_tap() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#*6##")
            await asyncio.sleep(0.005)
            pair.push_rx(b"*1*1*702053501#9##")  # physical tap before *#*0##
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#*0##")

        busy_feeder = asyncio.create_task(_feed_busy_plus_tap())
        with pytest.raises(OWNNackError) as busy_exc_info:
            await t_ser.send("*#1*702053501#9##", is_status_request=True, raise_on_error=True)
        await busy_feeder
        assert busy_exc_info.value.busy is True
        assert len(received) == 1
        assert getattr(received[0], "is_status_reply", True) is False

        # Subsequent command is NOT poisoned by a leaked *#*0##!
        async def _ack_next() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#*1##")

        ack_t = asyncio.create_task(_ack_next())
        assert await t_ser.send("*1*0*702053501#9##") is True
        await ack_t

        # Medium #3: Uncollected DIM 66 whose ACK was lost before new send() starts does NOT swallow new send()'s ACK;
        # AND *#2*<W>#9## on fw <= 1.2.3 emitting trailing *#*1## consumes that *#*1## cleanly!
        pair.push_rx(b"*#13*700020004#9*66*1*256##")
        await asyncio.sleep(0.002)  # orphan guard was armed right before new send()

        async def _ack_17ms() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#*1##")

        ack17 = asyncio.create_task(_ack_17ms())
        assert await t_ser.send("*1*1*702053501#9##") is True
        await ack17

        async def _status_with_trailing_ack() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*2*1*702053501#9##*#*1##")

        st_ack = asyncio.create_task(_status_with_trailing_ack())
        assert await t_ser.send("*#2*702053501#9##", is_status_request=True) is True
        await st_ack
        # Stale status reply window callback is a safe no-op
        stale_st_fut: asyncio.Future[list[OWNMessage | str] | bool | None] = (
            asyncio.get_running_loop().create_future()
        )
        t_ser._finish_status_reply_window(stale_st_fut)
        assert not stale_st_fut.done()

        # Medium #1: Contextless OWNMessage *#13*<ADDR>00#9*66## matches unit replies
        ctxless_req = OWNMessage.parse("*#13*47485500#9*66##")
        assert ctxless_req is not None and ctxless_req.zigbee_device_id is None

        async def _feed_unit_dim66() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#13*47485501#9*66*0*256##*#*1##")

        u_feeder = asyncio.create_task(_feed_unit_dim66())
        u_res = await t_ser.send(ctxless_req, is_status_request=True)
        await u_feeder
        assert isinstance(u_res, list) and len(u_res) == 1

        # Medium #2: Unsolicited shutter DIM 10 during *#2*<W>#9## status request goes to listeners!
        received.clear()

        async def _feed_dim10_then_status() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*#2*32818401#9*10*10*100*000*0##")
            await asyncio.sleep(0.005)
            pair.push_rx(b"*2*0*32818401#9##*#*1##")

        d10_feeder = asyncio.create_task(_feed_dim10_then_status())
        st_res = await t_ser.send("*#2*32818401#9##", is_status_request=True)
        await d10_feeder
        assert st_res is True  # DIM 10 was NOT swallowed into _pending_frames!
        assert any(getattr(m, "dimension", None) == 10 for m in received)
        # Whereas WHO 4 status request (*#4*1##) still collects WHO 4 dimension replies
        assert (
            t_ser._matches_pending_request(
                OWNMessage.parse("*#4*1##"), OWNMessage.parse("*#4*1*0*0215##")
            )
            is True
        )

        # Low #2: Leading-zero WHO 2 WHAT (*2*01*...) swap on ZigBee fw <= 1.2.0, skipped on SCS gateway
        pair.written.clear()

        async def _ack_leading_zero() -> None:
            await asyncio.sleep(0.005)
            pair.push_rx(b"*2*02*702053501#9##*#*1##")

        lz_task = asyncio.create_task(_ack_leading_zero())
        assert await t_ser.send("*2*01*702053501#9##") is True
        await lz_task
        assert b"*2*2*702053501#9##" in pair.written
        assert str(received[-1]) == "*2*1*702053501#9##"

        t_scs_ser = AsyncSerialTransport("/dev/ttyUSB9", gateway=F454Profile(), handshake=False)
        t_scs_ser._firmware_tuple = (1, 2, 0)
        scs_w2 = OWNMessage.parse("*2*1*31##")
        assert scs_w2 is not None
        assert t_scs_ser._apply_tx_quirks("*2*1*31##", scs_w2) == "*2*1*31##"
        assert str(t_scs_ser._apply_rx_quirks("*2*1*31##", scs_w2)) == "*2*1*31##"

        # Low #2: DIM 73 *-delimited index matching
        req_73_star = OWNMessage.parse("*#13**73*1##")
        assert (
            t_ser._matches_pending_request(
                req_73_star, OWNMessage.parse("*#13**73*1*42##")
            )
            is True
        )
        assert (
            t_ser._matches_pending_request(
                req_73_star, OWNMessage.parse("*#13**73*2*99##")
            )
            is False
        )
        assert (
            t_ser._matches_pending_request(
                req_73_star, OWNMessage.parse("*#13**73*42##")
            )
            is False
        )

        # Low #2: Redacted sensitive DIM 12 text in send() error/timeout logs & exception attributes
        with caplog.at_level(logging.WARNING, logger="OWNd.transport.serial"):
            assert await t_ser.send("*#13**12*0*3*80*11*22*33*44*55*bad##") is None
            assert isinstance(t_ser.last_error, OWNProtocolError)
            assert "11*22*33" not in str(t_ser.last_error)
            assert "*#13**12*REDACTED" in str(t_ser.last_error)
            assert "11*22*33" not in caplog.text

            caplog.clear()
            assert await t_ser.send("*#13**12*0*3*80*11*22*33*44*55##", timeout=0.01) is None
            assert isinstance(t_ser.last_error, OWNTimeoutError)
            assert "11*22*33" not in str(t_ser.last_error)
            assert "11*22*33" not in caplog.text
    finally:
        t_ser._stopping = True
        reader_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader_task

    # 4. High #10: AsyncTcpTransport & OWNCommandSession timeout > COMMAND_TIMEOUT + last_error recording
    gw_tcp = OWNGateway({"address": "127.0.0.1", "port": 20000})
    tcp_t = AsyncTcpTransport(gateway=gw_tcp)
    # Event session last_error fallback when command session has no error
    mock_ev = MagicMock(last_error=OWNConnectionError("ev err", reason="cannot_connect"))
    mock_cmd_none = MagicMock(last_error=None)
    tcp_t._event_session = mock_ev
    tcp_t._command_session = mock_cmd_none
    assert tcp_t.last_error is mock_ev.last_error
    mock_cmd_err = MagicMock(last_error=OWNNackError("cmd nack"))
    tcp_t._command_session = mock_cmd_err
    assert tcp_t.last_error is mock_cmd_err.last_error

    # Real OWNCommandSession respecting timeout > COMMAND_TIMEOUT (0.2s > patched 0.02s)
    cmd_sess = OWNCommandSession(gateway=gw_tcp)
    cmd_sess._connected = True
    cmd_reader = asyncio.StreamReader()
    cmd_writer = MagicMock()
    cmd_writer.write = MagicMock()
    cmd_writer.drain = AsyncMock()
    cmd_writer.close = MagicMock()
    cmd_writer.wait_closed = AsyncMock()
    cmd_sess._stream_reader = cmd_reader
    cmd_sess._stream_writer = cmd_writer
    tcp_t._command_session = cmd_sess
    tcp_t._event_session = MagicMock(last_error=None, is_connected=True)

    async def _delayed_tcp_ack() -> None:
        await asyncio.sleep(0.05)
        cmd_reader.feed_data(b"*#*1##")

    with patch("OWNd.connection.command_session.COMMAND_TIMEOUT", 0.02):
        ack_Delayed = asyncio.create_task(_delayed_tcp_ack())
        assert await tcp_t.send("*1*1*12##", timeout=0.25) is True
        await ack_Delayed
        assert tcp_t.last_error is None

        # Timeout records OWNTimeoutError on last_error even with raise_on_error=False
        assert await tcp_t.send("*1*1*12##", timeout=0.01, raise_on_error=False) is None
        assert isinstance(tcp_t.last_error, OWNTimeoutError)
        assert tcp_t.last_error.reason == "command_timeout"

    # OWNCommandSession.send(..., timeout=...) expiring while waiting on _send_lock
    async with cmd_sess._send_lock:
        assert await cmd_sess.send("*1*1*12##", timeout=0.01, raise_on_error=False) is None
        assert isinstance(cmd_sess.last_error, OWNTimeoutError)
        with pytest.raises(OWNTimeoutError):
            await cmd_sess.send("*1*1*12##", timeout=0.01, raise_on_error=True)

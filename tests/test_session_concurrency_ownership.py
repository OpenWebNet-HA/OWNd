"""Intensive concurrency, stream-ownership, and lifecycle tests for OWNSession,
OWNCommandSession, OWNEventSession, and AsyncTcpTransport.

Covers all real-socket interleavings across overlapping connect(), close(),
test_connection(), send(), get_next(), keepalive, and AsyncTcpTransport.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import socket
import warnings
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from OWNd.connection import (
    OWNCommandSession,
    OWNEventSession,
    OWNGateway,
    OWNSession,
)
from OWNd.exceptions import OWNAuthError, OWNConnectionError, OWNNackError
from OWNd.message import OWNLightingEvent
from OWNd.transport.tcp import AsyncTcpTransport

OPEN = "OWNd.connection.session.asyncio.open_connection"
SLEEP = "OWNd.connection.session.asyncio.sleep"

ACK = b"*#*1##"
NACK = b"*#*0##"
NONCE = b"*#123456789##"
MODEL_REPLY = b"*#13**15*2##"
LOGIN_ACCEPTED = ACK + NONCE + ACK
LOGIN_ACCEPTED_THEN_REPLY = LOGIN_ACCEPTED + MODEL_REPLY + ACK
LOGIN_REFUSED = ACK + NONCE + NACK


class _PeerFrameReader:
    """Read complete ``##``-terminated OpenWebNet frames from a loopback peer socket."""

    def __init__(self, peer: socket.socket) -> None:
        self._peer = peer
        self._buf = bytearray()

    async def recv_frame(self, timeout: float = 2.0) -> str:
        loop = asyncio.get_running_loop()

        async def _read() -> str:
            while b"##" not in self._buf:
                chunk = await loop.sock_recv(self._peer, 4096)
                if not chunk:
                    raise EOFError("peer closed before frame terminator")
                self._buf.extend(chunk)
            idx = self._buf.index(b"##") + 2
            frame = bytes(self._buf[:idx])
            del self._buf[:idx]
            return frame.decode()

        return await asyncio.wait_for(_read(), timeout=timeout)


@contextlib.asynccontextmanager
async def stream_pair() -> AsyncIterator[
    tuple[asyncio.StreamReader, asyncio.StreamWriter, socket.socket]
]:
    """Yield a real loopback ``(reader, writer, peer_socket)`` triple."""
    client_sock, peer_sock = socket.socketpair()
    client_sock.setblocking(False)
    peer_sock.setblocking(False)
    reader, writer = await asyncio.open_connection(sock=client_sock)
    try:
        yield reader, writer, peer_sock
    finally:
        if not writer.is_closing():
            writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        peer_sock.close()


def _make_gateway(
    *,
    password: str | None = "12345",
    model: str = "F454",
    address: str = "192.0.2.1",
) -> OWNGateway:
    return OWNGateway(
        {
            "address": address,
            "port": 20000,
            "password": password,
            "modelName": model,
        }
    )


def _mock_stream_pair() -> tuple[MagicMock, MagicMock]:
    reader = MagicMock()
    reader.at_eof = MagicMock(return_value=False)
    writer = MagicMock()
    writer.write = MagicMock()
    writer.drain = AsyncMock()
    writer.close = MagicMock()
    writer.is_closing = MagicMock(return_value=False)
    writer.wait_closed = AsyncMock()
    return reader, writer


# ---------------------------------------------------------------------------
# Finding 1: close() invalidates in-flight connect() across every suspension point
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("raise_on_error", [False, True])
async def test_close_during_open_connection_aborts_without_negotiating(
    raise_on_error: bool,
) -> None:
    """Calling ``close()`` while ``connect()`` is awaiting ``open_connection()``
    must close the newly returned socket immediately without sending handshake
    bytes or resurrecting ``is_connected``.
    """
    transitions: list[bool] = []
    session = OWNCommandSession(
        gateway=_make_gateway(),
        logger=MagicMock(),
        on_state_change=transitions.append,
    )
    in_open = asyncio.Event()
    release_open = asyncio.Event()

    async with stream_pair() as pair:

        async def slow_open(*_args: object, **_kwargs: object) -> tuple[
            asyncio.StreamReader, asyncio.StreamWriter
        ]:
            in_open.set()
            await release_open.wait()
            return pair[:2]

        with patch(OPEN, new=AsyncMock(side_effect=slow_open)):
            conn_task = asyncio.create_task(
                session.connect(raise_on_error=raise_on_error)
            )
            await in_open.wait()

            await session.close()
            release_open.set()

            if raise_on_error:
                with pytest.raises(OWNConnectionError) as exc_info:
                    await conn_task
                assert exc_info.value.reason == "connection_closed"
            else:
                res = await conn_task
                assert res == {"Success": False, "Message": "connection_closed"}

        # Peer must receive EOF with zero handshake bytes written.
        loop = asyncio.get_running_loop()
        received = await asyncio.wait_for(loop.sock_recv(pair[2], 1024), timeout=2.0)
        assert received == b""
        assert pair[1].is_closing() is True
        assert session.is_open is False
        assert session.is_connected is False
        assert transitions == []


@pytest.mark.asyncio
async def test_close_during_real_tcp_negotiate_does_not_retry_or_resurrect() -> None:
    """On a real TCP socket with default ``MAX_CONNECT_ATTEMPTS = 5``, calling
    ``close()`` mid-``_negotiate()`` sends FIN (triggering ``IncompleteReadError``);
    ``connect()`` must abort immediately without retrying attempt 2 or resurrecting
    the closed session.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    loop = asyncio.get_running_loop()
    peer_saw_open = asyncio.Event()

    async def peer_first(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        peer_saw_open.set()
        # Wait until close() sends FIN.
        assert await asyncio.wait_for(loop.sock_recv(peer, 1024), timeout=2.0) == b""

    async with stream_pair() as first, stream_pair() as second:
        second[2].sendall(LOGIN_ACCEPTED)
        open_mock = AsyncMock(side_effect=[first[:2], second[:2]])
        sleep_mock = AsyncMock()
        with patch(OPEN, new=open_mock), patch(SLEEP, new=sleep_mock):
            p1 = asyncio.create_task(peer_first(first[2]))
            conn_task = asyncio.create_task(session.connect())
            await peer_saw_open.wait()

            await session.close()
            res = await conn_task
            await p1

        assert res == {"Success": False, "Message": "connection_closed"}
        assert open_mock.await_count == 1
        sleep_mock.assert_not_awaited()
        assert session.is_open is False
        assert session.is_connected is False


@pytest.mark.asyncio
@pytest.mark.parametrize("raise_on_error", [False, True])
async def test_close_during_retry_sleep_aborts_before_next_dial(
    raise_on_error: bool,
) -> None:
    """Calling ``close()`` while ``connect()`` is sleeping between retries must
    abort immediately on wake-up without dialing attempt 2.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    in_sleep = asyncio.Event()
    release_sleep = asyncio.Event()

    async def slow_sleep(_delay: float) -> None:
        in_sleep.set()
        await release_sleep.wait()

    open_mock = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    with patch(OPEN, new=open_mock), patch(SLEEP, new=AsyncMock(side_effect=slow_sleep)):
        conn_task = asyncio.create_task(session.connect(raise_on_error=raise_on_error))
        await in_sleep.wait()

        await session.close()
        release_sleep.set()

        if raise_on_error:
            with pytest.raises(OWNConnectionError) as exc_info:
                await conn_task
            assert exc_info.value.reason == "connection_closed"
        else:
            res = await conn_task
            assert res == {"Success": False, "Message": "connection_closed"}

    assert open_mock.await_count == 1
    assert session.is_open is False
    assert session.is_connected is False


@pytest.mark.asyncio
async def test_close_during_prior_writer_teardown_aborts_before_dial() -> None:
    """If ``close()`` runs while ``connect()`` is awaiting teardown of a prior
    unowned socket on entry, ``connect()`` aborts without dialing a replacement.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    in_wait_closed = asyncio.Event()
    release_wait_closed = asyncio.Event()
    old_reader, old_writer = _mock_stream_pair()

    async def slow_wait_closed() -> None:
        in_wait_closed.set()
        await release_wait_closed.wait()

    old_writer.wait_closed = AsyncMock(side_effect=slow_wait_closed)
    session._stream_reader = old_reader
    session._stream_writer = old_writer

    open_mock = AsyncMock()
    with patch(OPEN, new=open_mock):
        conn_task = asyncio.create_task(session.connect())
        await in_wait_closed.wait()

        await session.close()
        release_wait_closed.set()
        res = await conn_task

    assert res == {"Success": False, "Message": "connection_closed"}
    open_mock.assert_not_awaited()
    assert session.is_open is False
    assert session.is_connected is False


@pytest.mark.asyncio
async def test_close_releases_all_overlapping_in_flight_writers() -> None:
    """When two overlapping ``connect()`` calls are both mid-negotiation, ``close()``
    closes both sockets immediately so neither stalls awaiting negotiation timeout.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    loop = asyncio.get_running_loop()
    p1_ready = asyncio.Event()
    p2_ready = asyncio.Event()

    async def peer_wait_eof(peer: socket.socket, ready: asyncio.Event) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        ready.set()
        assert await asyncio.wait_for(loop.sock_recv(peer, 1024), timeout=2.0) == b""

    async with stream_pair() as first, stream_pair() as second:
        with patch(OPEN, new=AsyncMock(side_effect=[first[:2], second[:2]])):
            t_p1 = asyncio.create_task(peer_wait_eof(first[2], p1_ready))
            c1 = asyncio.create_task(session.connect())
            await p1_ready.wait()

            t_p2 = asyncio.create_task(peer_wait_eof(second[2], p2_ready))
            c2 = asyncio.create_task(session.connect())
            await p2_ready.wait()

            await session.close()
            res1, res2 = await asyncio.wait_for(asyncio.gather(c1, c2), timeout=2.0)
            await asyncio.gather(t_p1, t_p2)

        assert res1 == {"Success": False, "Message": "connection_closed"}
        assert res2 == {"Success": False, "Message": "connection_closed"}
        assert first[1].is_closing() is True
        assert second[1].is_closing() is True
        assert session.is_open is False
        assert session.is_connected is False
        assert session._in_flight_writers == {}


@pytest.mark.asyncio
async def test_new_connect_during_close_wait_closed_keeps_connected_true() -> None:
    """If a fresh ``connect()`` starts and succeeds while an earlier ``close()`` is
    yielding inside ``wait_closed()``, the stale ``close()`` must not flip
    ``is_connected`` back to ``False``.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    in_wait_closed = asyncio.Event()
    release_wait_closed = asyncio.Event()
    old_reader, old_writer = _mock_stream_pair()

    async def slow_wait_closed() -> None:
        in_wait_closed.set()
        await release_wait_closed.wait()

    old_writer.wait_closed = AsyncMock(side_effect=slow_wait_closed)
    session._stream_reader = old_reader
    session._stream_writer = old_writer
    session._set_connected(True)

    async with stream_pair() as fresh:
        fresh[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        with patch(OPEN, new=AsyncMock(return_value=fresh[:2])):
            close_task = asyncio.create_task(session.close())
            await in_wait_closed.wait()

            conn_res = await session.connect()
            assert conn_res == {"Success": True, "Message": None}
            assert session.is_connected is True
            assert session.is_open is True

            release_wait_closed.set()
            await close_task

            assert session.is_connected is True
            assert session.is_open is True
            assert session._stream_writer is fresh[1]
            reply = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(reply, list)
            await session.close()


# ---------------------------------------------------------------------------
# Finding 2: send() & _peer_closed() on live session during concurrent probe/stale connect
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_succeeds_on_live_session_during_concurrent_test_connection() -> None:
    """A concurrent ``test_connection()`` mid-handshake must not cause ``send()`` on
    an already-authenticated live command session to fail with ``connection_unavailable``.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    loop = asyncio.get_running_loop()
    probe_in_neg = asyncio.Event()
    release_probe = asyncio.Event()

    async def probe_peer(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        probe_in_neg.set()
        await release_probe.wait()
        await loop.sock_sendall(peer, LOGIN_ACCEPTED)

    async with stream_pair() as live, stream_pair() as probe:
        live[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        with patch(OPEN, new=AsyncMock(side_effect=[live[:2], probe[:2]])):
            assert await session.connect() == {"Success": True, "Message": None}

            p_task = asyncio.create_task(probe_peer(probe[2]))
            probe_task = asyncio.create_task(session.test_connection())
            await probe_in_neg.wait()
            assert session._negotiating is True
            assert session._stream_unnegotiated is False

            reply = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]

            release_probe.set()
            assert await probe_task == {"Success": True, "Message": None}
            await p_task
            assert session.is_open is True
            assert session.is_connected is True
            await session.close()


@pytest.mark.asyncio
async def test_peer_closed_still_runs_on_live_socket_during_concurrent_test_connection() -> None:
    """If the gateway closes an idle authenticated socket with ``*#*0##`` + FIN
    (F461 behaviour) while a concurrent ``test_connection()`` is negotiating,
    ``send()`` must still detect ``_peer_closed()`` and close the dead socket
    instead of reading the stale ``*#*0##`` as a false ``OWNNackError``.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    loop = asyncio.get_running_loop()
    probe_in_neg = asyncio.Event()
    release_probe = asyncio.Event()

    async def probe_peer(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        probe_in_neg.set()
        await release_probe.wait()
        await loop.sock_sendall(peer, LOGIN_ACCEPTED)

    async with stream_pair() as live, stream_pair() as probe:
        live[2].sendall(LOGIN_ACCEPTED)
        with patch(OPEN, new=AsyncMock(side_effect=[live[:2], probe[:2]])):
            assert await session.connect() == {"Success": True, "Message": None}

            p_task = asyncio.create_task(probe_peer(probe[2]))
            probe_task = asyncio.create_task(session.test_connection())
            await probe_in_neg.wait()

            # Gateway sends idle timeout *#*0## followed by FIN on live socket.
            live[2].sendall(NACK)
            live[2].shutdown(socket.SHUT_WR)
            # Yield so the event loop delivers the buffered *#*0## + EOF.
            for _ in range(10):
                if getattr(live[0], "_eof", False):
                    break
                await asyncio.sleep(0.01)
            assert getattr(live[0], "_eof", False) is True

            # send() must detect _peer_closed() and drop the dead socket rather
            # than treating the stale *#*0## as an OWNNackError.
            with pytest.raises(OWNConnectionError) as exc_info:
                await session.send(
                    "*#13**15##", is_status_request=True, raise_on_error=True
                )
            assert not isinstance(exc_info.value, OWNNackError)
            assert exc_info.value.reason == "connection_unavailable"
            assert live[1].is_closing() is True

            release_probe.set()
            assert await probe_task == {"Success": True, "Message": None}
            await p_task
            await session.close()


# ---------------------------------------------------------------------------
# Finding 3: OWNEventSession.get_next() vs concurrent connect() / close()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_event_get_next_during_connect_negotiate_waits_without_runtime_error() -> None:
    """Calling ``ev.get_next()`` while ``ev.connect()`` is mid-handshake on a real
    TCP socket must wait for negotiation to complete instead of racing on
    ``StreamReader.readuntil()`` with ``RuntimeError`` and killing the handshake.
    """
    logger = MagicMock()
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="MH201"),
        logger=logger,
    )
    loop = asyncio.get_running_loop()
    in_neg = asyncio.Event()
    release_neg = asyncio.Event()

    async def event_peer(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*1##"
        in_neg.set()
        await release_neg.wait()
        await loop.sock_sendall(peer, ACK + ACK + b"*1*1*11##")

    async with stream_pair() as pair:
        open_mock = AsyncMock(return_value=pair[:2])
        with patch(OPEN, new=open_mock):
            peer_task = asyncio.create_task(event_peer(pair[2]))
            conn_task = asyncio.create_task(session.connect())
            await in_neg.wait()
            assert session._stream_unnegotiated is True

            # Start get_next() while connect() is blocked in readuntil().
            read_task = asyncio.create_task(session.get_next())
            await asyncio.sleep(0.02)
            assert not read_task.done()

            release_neg.set()
            conn_res = await conn_task
            msg = await asyncio.wait_for(read_task, timeout=2.0)
            await peer_task

        assert conn_res == {"Success": True, "Message": None}
        assert isinstance(msg, OWNLightingEvent)
        assert str(msg) == "*1*1*11##"
        assert open_mock.await_count == 1
        logger.exception.assert_not_called()
        logger.error.assert_not_called()
        await session.close()


@pytest.mark.asyncio
async def test_event_connect_while_get_next_blocked_does_not_leak_or_kill_new_socket() -> None:
    """Calling ``ev.connect()`` while ``ev.get_next()`` is blocked in ``readuntil()``
    on socket 1 must close socket 1 cleanly (no ``ResourceWarning``), and the waking
    stale ``get_next()`` must return ``None`` without tearing down socket 2.
    """
    logger = MagicMock()
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="MH201"),
        logger=logger,
    )
    loop = asyncio.get_running_loop()

    async with stream_pair() as first, stream_pair() as second:
        first[2].sendall(ACK + ACK)
        second[2].sendall(ACK + ACK + b"*1*1*22##")
        open_mock = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_mock):
            assert await session.connect() == {"Success": True, "Message": None}

            stale_read = asyncio.create_task(session.get_next())
            await asyncio.sleep(0.02)
            assert not stale_read.done()

            # Re-connect on socket 2 while stale_read is blocked on socket 1.
            assert await session.connect() == {"Success": True, "Message": None}
            assert first[1].is_closing() is True
            assert session._stream_writer is second[1]

            stale_msg = await asyncio.wait_for(stale_read, timeout=2.0)
            assert stale_msg is None
            assert second[1].is_closing() is False
            assert session._stream_writer is second[1]
            assert open_mock.await_count == 2
            logger.exception.assert_not_called()

            # Fresh get_next() reads from live socket 2.
            msg = await asyncio.wait_for(session.get_next(), timeout=2.0)
            assert isinstance(msg, OWNLightingEvent)
            assert str(msg) == "*1*1*22##"
            await session.close()


@pytest.mark.asyncio
async def test_event_close_while_get_next_blocked_does_not_resurrect_session() -> None:
    """Closing an ``OWNEventSession`` while ``get_next()`` is awaiting ``readuntil()``
    must return ``None`` without reconnecting or resurrecting the closed session.
    """
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="MH201"),
        logger=MagicMock(),
    )
    async with stream_pair() as pair:
        pair[2].sendall(ACK + ACK)
        open_mock = AsyncMock(return_value=pair[:2])
        with patch(OPEN, new=open_mock):
            assert await session.connect() == {"Success": True, "Message": None}
            read_task = asyncio.create_task(session.get_next())
            await asyncio.sleep(0.02)

            await session.close()
            assert await asyncio.wait_for(read_task, timeout=2.0) is None
            assert open_mock.await_count == 1
            assert session.is_open is False
            assert session.is_connected is False


@pytest.mark.asyncio
async def test_event_get_next_close_during_reconnect_returns_immediately_without_pause() -> None:
    """When ``close()`` aborts ``get_next()``'s disconnected reconnect attempt
    (returning ``connection_closed``), ``get_next()`` must return ``None``
    immediately without sleeping ``RECONNECT_PAUSE`` (10 s).
    """
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="MH201"),
        logger=MagicMock(),
    )
    in_neg = asyncio.Event()
    loop = asyncio.get_running_loop()

    async def peer_wait_close(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*1##"
        in_neg.set()
        assert await asyncio.wait_for(loop.sock_recv(peer, 1024), timeout=2.0) == b""

    async with stream_pair() as pair:
        sleep_mock = AsyncMock()
        with (
            patch(OPEN, new=AsyncMock(return_value=pair[:2])),
            patch("OWNd.connection.event_session.asyncio.sleep", new=sleep_mock),
        ):
            p_task = asyncio.create_task(peer_wait_close(pair[2]))
            read_task = asyncio.create_task(session.get_next())
            await in_neg.wait()

            await session.close()
            assert await asyncio.wait_for(read_task, timeout=2.0) is None
            await p_task

        sleep_mock.assert_not_awaited()
        assert session.is_open is False
        assert session.is_connected is False


# ---------------------------------------------------------------------------
# Finding 4a & 4b: Superseded connect() suppresses on_auth_error and stops retrying
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_superseded_connect_stops_retrying_immediately() -> None:
    """A superseded ``connect()`` with default ``MAX_CONNECT_ATTEMPTS = 5`` must
    abort right after its failed attempt without sleeping or dialing extra retries.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    c1_in_neg = asyncio.Event()
    release_c1 = asyncio.Event()
    writers: list[MagicMock] = []

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        reader, writer = _mock_stream_pair()
        writers.append(writer)
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls == 1:
            c1_in_neg.set()
            await release_c1.wait()
            return {"Success": False, "Message": "connection_closed"}
        return {"Success": True, "Message": None}

    open_mock = AsyncMock(side_effect=fake_open)
    sleep_mock = AsyncMock()
    with (
        patch(OPEN, new=open_mock),
        patch(SLEEP, new=sleep_mock),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        c1 = asyncio.create_task(session.connect())
        await c1_in_neg.wait()

        c2_res = await session.connect()
        assert c2_res == {"Success": True, "Message": None}

        release_c1.set()
        c1_res = await c1

    assert c1_res == {"Success": False, "Message": "connection_closed"}
    assert open_mock.await_count == 2
    sleep_mock.assert_not_awaited()
    writers[0].close.assert_called_once()
    writers[1].close.assert_not_called()
    assert session._stream_writer is writers[1]
    assert session.is_open is True
    assert session.is_connected is True
    await session.close()


# ---------------------------------------------------------------------------
# Finding 5: OWNEventSession keepalive & AsyncTcpTransport lifecycle guards
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_event_session_closed_or_superseded_connect_never_orphans_keepalive() -> None:
    """Closing or superseding an ``OWNEventSession.connect()`` must never leave an
    orphaned or live ``_keepalive_task`` running on a closed or replaced session.
    """
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="F454"),
        logger=MagicMock(),
    )
    in_neg = asyncio.Event()
    release_neg = asyncio.Event()
    writers: list[MagicMock] = []

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        reader, writer = _mock_stream_pair()
        writers.append(writer)
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls in (1, 2):
            in_neg.set()
            await release_neg.wait()
        return {"Success": True, "Message": None}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        # Case A: close() mid-connect -> no keepalive started.
        c_closed = asyncio.create_task(session.connect())
        await in_neg.wait()
        await session.close()
        release_neg.set()
        assert await c_closed == {"Success": False, "Message": "connection_closed"}
        assert session._keepalive_task is None

        # Case B: superseded c1 finishes after c2 -> c2's keepalive stays intact.
        in_neg.clear()
        release_neg.clear()
        c1 = asyncio.create_task(session.connect())
        await in_neg.wait()

        c2_res = await session.connect()
        assert c2_res == {"Success": True, "Message": None}
        c2_task = session._keepalive_task
        assert c2_task is not None and not c2_task.done()

        release_neg.set()
        c1_res = await c1
        assert c1_res == {"Success": False, "Message": "connection_closed"}
        assert session._keepalive_task is c2_task
        assert not c2_task.done()

        await session.close()
        assert c2_task.cancelled() or c2_task.done()
        assert session._keepalive_task is None


@pytest.mark.asyncio
async def test_event_start_keepalive_cancels_prior_task_and_binds_writer() -> None:
    """``_start_keepalive()`` cancels any existing task defensively, and
    ``_keepalive_loop(writer)`` exits without writing or closing a newer writer
    once ``self._stream_writer`` has moved on.
    """
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="F454"),
        logger=MagicMock(),
    )
    session._keepalive_interval = 0.01
    _, w1 = _mock_stream_pair()
    _, w2 = _mock_stream_pair()

    # Calling _start_keepalive() twice cancels the prior running task.
    session._stream_writer = w1
    session._start_keepalive()
    first_task = session._keepalive_task
    assert first_task is not None
    session._start_keepalive()
    second_task = session._keepalive_task
    assert second_task is not None and second_task is not first_task
    await asyncio.sleep(0)
    assert first_task.cancelled()
    await session._stop_keepalive()

    # Keepalive bound to w1 must exit quietly when _stream_writer becomes w2.
    session._stream_writer = w2
    await session._keepalive_loop(w1)
    w1.write.assert_not_called()
    w2.write.assert_not_called()
    w2.close.assert_not_called()


@pytest.mark.asyncio
async def test_tcp_transport_disconnect_and_overlap_mid_connect() -> None:
    """``AsyncTcpTransport.connect()`` must not spawn ``_listen_loop()`` or disturb
    a newer ``connect()`` when ``disconnect()`` or an overlapping ``connect()`` runs
    mid-handshake.
    """
    # Case A: disconnect() while command_session.connect() is in flight.
    transport = AsyncTcpTransport(gateway=_make_gateway(), logger=MagicMock())
    in_cmd_connect = asyncio.Event()
    release_cmd_connect = asyncio.Event()
    closed_sessions: list[OWNSession] = []

    async def fake_ev_connect(self: OWNEventSession, **_kw: object) -> dict[str, object]:
        return {"Success": True, "Message": None}

    async def fake_cmd_connect(
        self: OWNCommandSession, **_kw: object
    ) -> dict[str, object]:
        in_cmd_connect.set()
        await release_cmd_connect.wait()
        return {"Success": True, "Message": None}

    orig_close = OWNSession.close

    async def tracking_close(self: OWNSession) -> None:
        closed_sessions.append(self)
        await orig_close(self)

    with (
        patch.object(OWNEventSession, "connect", new=fake_ev_connect),
        patch.object(OWNCommandSession, "connect", new=fake_cmd_connect),
        patch.object(OWNSession, "close", new=tracking_close),
    ):
        conn_task = asyncio.create_task(transport.connect())
        await in_cmd_connect.wait()
        await transport.disconnect()
        release_cmd_connect.set()
        assert await conn_task is False
        assert transport._listener_task is None
        assert transport.is_connected is False
        assert len(closed_sessions) >= 2

    # Case B: disconnect() while event_session.connect() is in flight.
    transport2 = AsyncTcpTransport(gateway=_make_gateway(), logger=MagicMock())
    in_ev_connect = asyncio.Event()
    release_ev_connect = asyncio.Event()

    async def slow_ev_connect(self: OWNEventSession, **_kw: object) -> dict[str, object]:
        in_ev_connect.set()
        await release_ev_connect.wait()
        return {"Success": True, "Message": None}

    with patch.object(OWNEventSession, "connect", new=slow_ev_connect):
        conn_task2 = asyncio.create_task(transport2.connect())
        await in_ev_connect.wait()
        await transport2.disconnect()
        release_ev_connect.set()
        assert await conn_task2 is False
        assert transport2._listener_task is None


# ---------------------------------------------------------------------------
# Finding 6a & 6b: _NEGOTIATE_STREAMS inheritance & pre-open re-connect cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_task_spawned_inside_negotiate_reads_active_stream_after_reconnect() -> None:
    """A child task spawned during ``_negotiate()`` inherits ``_NEGOTIATE_STREAMS``,
    so ``_read_command_response()`` must mask it and read from the active
    ``self._stream_reader`` after a reconnect.
    """
    spawned: list[asyncio.Task[object]] = []
    run_send = asyncio.Event()

    class SpawningSession(OWNCommandSession):
        async def _negotiate(self) -> dict[str, object]:
            if not spawned:

                async def later_send() -> object:
                    await run_send.wait()
                    return await self.send("*#13**15##", is_status_request=True)

                spawned.append(asyncio.create_task(later_send()))
            return await super()._negotiate()

    session = SpawningSession(gateway=_make_gateway(), logger=MagicMock())
    async with stream_pair() as first, stream_pair() as second:
        first[2].sendall(LOGIN_ACCEPTED)
        second[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        with patch(OPEN, new=AsyncMock(side_effect=[first[:2], second[:2]])):
            assert await session.connect() == {"Success": True, "Message": None}
            # Reconnect onto second socket (first socket is closed/dead).
            assert await session.connect() == {"Success": True, "Message": None}
            assert first[1].is_closing() is True
            assert session._stream_writer is second[1]

            run_send.set()
            reply = await asyncio.wait_for(spawned[0], timeout=2.0)
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]
            assert second[1].is_closing() is False
            await session.close()


@pytest.mark.asyncio
async def test_direct_reconnect_closes_prior_socket_and_handles_dial_failure() -> None:
    """Calling ``connect()`` directly on an already-open session closes the prior
    socket cleanly without ``ResourceWarning``, and leaves ``is_open == False`` if
    the replacement dial fails.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    session._connect_max_attempts_override = 1

    gc.collect()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        async with stream_pair() as first, stream_pair() as second:
            first[2].sendall(LOGIN_ACCEPTED)
            second[2].sendall(LOGIN_ACCEPTED)
            with patch(
                OPEN,
                new=AsyncMock(
                    side_effect=[
                        first[:2],
                        second[:2],
                        ConnectionRefusedError("down"),
                    ]
                ),
            ):
                assert await session.connect() == {"Success": True, "Message": None}
                assert session.is_open is True and session.is_connected is True

                # Direct re-connect succeeds: prior writer is closed cleanly.
                assert await session.connect() == {"Success": True, "Message": None}
                assert first[1].is_closing() is True
                assert session._stream_writer is second[1]

                # Direct re-connect fails at open_connection(): prior writer closed,
                # is_open and is_connected both False.
                assert await session.connect() is None
                assert second[1].is_closing() is True
                assert session.is_open is False
                assert session.is_connected is False
        gc.collect()


# ---------------------------------------------------------------------------
# Finding 7: test_connection() on connected session preserves _last_error & on_auth_error
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_test_connection_on_connected_session_preserves_last_error_and_auth_cb() -> None:
    """When ``session.is_connected`` is ``True``, ``test_connection()`` must neither
    clear/overwrite ``session.last_error`` nor fire ``on_auth_error``.
    """
    auth_errors: list[OWNAuthError] = []
    session = OWNCommandSession(
        gateway=_make_gateway(),
        logger=MagicMock(),
        on_auth_error=auth_errors.append,
    )
    sentinel_error = OWNNackError("prior command NACK", frame="*#1*11##")

    async with stream_pair() as live:
        live[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        with patch(OPEN, new=AsyncMock(return_value=live[:2])):
            assert await session.connect() == {"Success": True, "Message": None}
        session._last_error = sentinel_error

        # 1. Auth rejection during probe.
        r_auth, w_auth = _mock_stream_pair()
        with (
            patch(OPEN, new=AsyncMock(return_value=(r_auth, w_auth))),
            patch.object(
                session,
                "_negotiate",
                new=AsyncMock(return_value={"Success": False, "Message": "password_error"}),
            ),
        ):
            assert await session.test_connection() == {
                "Success": False,
                "Message": "password_error",
            }
        assert session.last_error is sentinel_error
        assert auth_errors == []

        # 2. ConnectionResetError during probe.
        r_rst, w_rst = _mock_stream_pair()
        with (
            patch(OPEN, new=AsyncMock(return_value=(r_rst, w_rst))),
            patch.object(
                session, "_negotiate", new=AsyncMock(side_effect=ConnectionResetError)
            ),
        ):
            assert await session.test_connection() == {
                "Success": False,
                "Message": "password_retry",
            }
        assert session.last_error is sentinel_error

        # 3. TimeoutError during probe.
        r_to, w_to = _mock_stream_pair()
        with (
            patch(OPEN, new=AsyncMock(return_value=(r_to, w_to))),
            patch.object(session, "_negotiate", new=AsyncMock(side_effect=TimeoutError)),
        ):
            assert await session.test_connection() == {
                "Success": False,
                "Message": "connection_error",
            }
        assert session.last_error is sentinel_error

        # 4. Refused after 3 dial attempts.
        with (
            patch(OPEN, new=AsyncMock(side_effect=ConnectionRefusedError)),
            patch(SLEEP, new=AsyncMock()),
        ):
            assert await session.test_connection() == {
                "Success": False,
                "Message": "connection_error",
            }
        assert session.last_error is sentinel_error

        # 5. Live socket still works and auth callback was never invoked.
        assert auth_errors == []
        reply = await session.send("*#13**15##", is_status_request=True)
        assert isinstance(reply, list)
        await session.close()


# ---------------------------------------------------------------------------
# Finding 8: Task-local routine close logging & OWNEventSession._close_streams()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_overlapping_connect_preserves_task_local_routine_close_log_level() -> None:
    """Overlapping ``connect()`` calls with different ``max_attempts`` must keep
    their ``close_is_routine`` log level isolated per task.
    """
    logger = MagicMock()
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="MH201"),
        logger=logger,
    )
    loop = asyncio.get_running_loop()
    c1_waiting = asyncio.Event()
    release_c1_close = asyncio.Event()

    async def peer1(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*1##"
        c1_waiting.set()
        await release_c1_close.wait()
        peer.shutdown(socket.SHUT_WR)

    async def peer2(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*1##"
        await loop.sock_sendall(peer, ACK + ACK)

    async with stream_pair() as first, stream_pair() as second:
        with patch(OPEN, new=AsyncMock(side_effect=[first[:2], second[:2]])):
            p1 = asyncio.create_task(peer1(first[2]))
            c1 = asyncio.create_task(session.connect())
            await c1_waiting.wait()

            # c2 uses max_attempts=1 (close_is_routine=False) and finishes first.
            session._connect_max_attempts_override = 1
            p2 = asyncio.create_task(peer2(second[2]))
            assert await session.connect() == {"Success": True, "Message": None}
            await p2

            # Now close c1's peer: c1 must still log its close at DEBUG, not WARNING.
            release_c1_close.set()
            assert await c1 == {"Success": False, "Message": "connection_closed"}
            await p1

        assert not any(
            "Connection closed by the gateway" in str(call.args[0])
            for call in logger.warning.call_args_list
        )
        assert any(
            "Connection closed by the gateway while negotiating" in str(call.args[0])
            for call in logger.debug.call_args_list
        )
        assert session._negotiation_close_is_routine is False
        await session.close()


@pytest.mark.asyncio
async def test_event_close_streams_detaches_before_stop_keepalive_yield() -> None:
    """If a concurrent ``connect()`` publishes a fresh socket while
    ``OWNEventSession._close_streams()`` yields inside ``_stop_keepalive()``,
    only the old socket may be closed; the fresh socket must stay open.
    """
    session = OWNEventSession(
        gateway=_make_gateway(password=None, model="F454"),
        logger=MagicMock(),
    )
    in_stop = asyncio.Event()
    release_stop = asyncio.Event()
    r1, w1 = _mock_stream_pair()
    r2, w2 = _mock_stream_pair()
    session._stream_reader = r1
    session._stream_writer = w1

    orig_stop = session._stop_keepalive

    async def slow_stop() -> None:
        in_stop.set()
        await release_stop.wait()
        await orig_stop()

    with (
        patch.object(session, "_stop_keepalive", new=AsyncMock(side_effect=slow_stop)),
        patch(OPEN, new=AsyncMock(return_value=(r2, w2))),
        patch.object(
            session, "_negotiate", new=AsyncMock(return_value={"Success": True, "Message": None})
        ),
    ):
        close_task = asyncio.create_task(session._close_streams())
        await in_stop.wait()
        # Streams are already detached before _stop_keepalive() finished.
        assert session._stream_writer is None

        # Publish w2 via a newer connect() while close_task is still yielding.
        with patch.object(session, "_stop_keepalive", new=AsyncMock()):
            assert await session.connect() == {"Success": True, "Message": None}
        assert session._stream_writer is w2

        release_stop.set()
        await close_task

        w1.close.assert_called_once()
        w2.close.assert_not_called()
        assert session._stream_writer is w2
        assert session.is_connected is True
        await session.close()


# ---------------------------------------------------------------------------
# Subclass coverage & adversarial real-socket concurrency stress test
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_command_session_stale_super_connect_success_keeps_newer_hold() -> None:
    """Even if a subclass overrides ``OWNSession.connect()`` to return ``Success=True``
    after a newer ``OWNCommandSession.connect()`` armed a refusal hold,
    ``OWNCommandSession.connect()`` must not clear the newer hold.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    in_super = asyncio.Event()
    release_super = asyncio.Event()

    async def fake_super_connect(
        self: OWNSession, *, raise_on_error: bool = False
    ) -> dict[str, object]:
        del raise_on_error
        if not in_super.is_set():
            in_super.set()
            await release_super.wait()
            return {"Success": True, "Message": None}
        return {"Success": False, "Message": "password_error"}

    with patch.object(OWNSession, "connect", new=fake_super_connect):
        c1 = asyncio.create_task(session.connect())
        await in_super.wait()

        c2_res = await session.connect()
        assert c2_res == {"Success": False, "Message": "password_error"}
        assert session._refused_login_reason == "password_error"

        release_super.set()
        assert await c1 == {"Success": True, "Message": None}
        assert session._refused_login_reason == "password_error"


@pytest.mark.asyncio
async def test_stress_concurrent_connect_send_probe_close_invariants() -> None:
    """Adversarial real-socket stress test interleaving concurrent ``connect()``,
    ``test_connection()``, ``send()``, and ``close()`` calls across 20 waves,
    verifying zero socket leaks, zero ``ResourceWarning``s, zero unhandled errors,
    and strict stream/state invariants after every wave.
    """
    session = OWNCommandSession(gateway=_make_gateway(), logger=MagicMock())
    session._connect_max_attempts_override = 2
    loop = asyncio.get_running_loop()
    real_open_connection = asyncio.open_connection

    gc.collect()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for wave in range(20):
            opened_writers: list[asyncio.StreamWriter] = []
            peer_tasks: list[asyncio.Task[None]] = []
            peer_sockets: list[socket.socket] = []

            async def serve_peer(
                peer: socket.socket, idx: int, wave_num: int
            ) -> None:
                try:
                    reader = _PeerFrameReader(peer)
                    await reader.recv_frame(timeout=1.5)
                    # Vary peer latency & behaviour deterministically across waves.
                    await asyncio.sleep(0.002 * ((idx + wave_num) % 4))
                    mode = (idx + wave_num) % 4
                    if mode == 0:
                        await loop.sock_sendall(peer, LOGIN_ACCEPTED)
                        # Serve up to 3 status queries on this live socket.
                        for _ in range(3):
                            await reader.recv_frame(timeout=1.0)
                            await loop.sock_sendall(peer, MODEL_REPLY + ACK)
                    elif mode == 1:
                        await loop.sock_sendall(peer, LOGIN_ACCEPTED_THEN_REPLY)
                    elif mode == 2:
                        # Drop mid-handshake.
                        peer.shutdown(socket.SHUT_WR)
                    else:
                        await loop.sock_sendall(peer, ACK + NONCE + ACK)
                except (EOFError, OSError, TimeoutError, asyncio.CancelledError):
                    pass

            conn_idx = 0

            async def fake_open(
                *_args: object, **_kwargs: object
            ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
                nonlocal conn_idx
                idx = conn_idx
                conn_idx += 1
                client_sock, peer_sock = socket.socketpair()
                client_sock.setblocking(False)
                peer_sock.setblocking(False)
                peer_sockets.append(peer_sock)
                reader, writer = await real_open_connection(sock=client_sock)
                opened_writers.append(writer)
                peer_tasks.append(
                    asyncio.create_task(serve_peer(peer_sock, idx, wave))
                )
                return reader, writer

            with (
                patch(OPEN, new=AsyncMock(side_effect=fake_open)),
                patch(SLEEP, new=AsyncMock(return_value=None)),
            ):
                tasks: list[asyncio.Task[object]] = [
                    asyncio.create_task(session.connect()),
                    asyncio.create_task(session.test_connection()),
                    asyncio.create_task(session.connect()),
                    asyncio.create_task(
                        session.send("*#13**15##", is_status_request=True)
                    ),
                ]
                if wave % 2 == 0:
                    await asyncio.sleep(0.001 * (wave % 3))
                    tasks.append(asyncio.create_task(session.close()))

                await asyncio.wait_for(asyncio.gather(*tasks), timeout=5.0)

                # Invariants must hold after every concurrent wave.
                assert session._negotiating_count == 0
                assert session._in_flight_writers == {}
                assert session._negotiation_done_event.is_set() is True
                assert not (session.is_connected and not session.is_open)
                for w in opened_writers:
                    if w is not session._stream_writer:
                        assert w.is_closing() is True

                await session.close()
                assert session.is_open is False
                assert session.is_connected is False
                for w in opened_writers:
                    assert w.is_closing() is True

            for pt in peer_tasks:
                pt.cancel()
            await asyncio.gather(*peer_tasks, return_exceptions=True)
            for ps in peer_sockets:
                ps.close()
        gc.collect()


@pytest.mark.asyncio
async def test_real_loopback_tcp_server_event_session_and_transport_stress() -> None:
    """Exercise real TCP loopback sockets (``asyncio.start_server``) across
    concurrent ``OWNEventSession`` ``connect()``/``get_next()``/``close()`` and
    ``AsyncTcpTransport`` ``connect()``/``disconnect()`` waves under strict warnings.
    """
    server_handlers: list[asyncio.Task[None]] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            open_frame = await asyncio.wait_for(
                reader.readuntil(b"##"), timeout=2.0
            )
            if open_frame == b"*99*1##":
                writer.write(ACK + ACK)
                await writer.drain()
                # Push two bus events then stay open until client closes.
                await asyncio.sleep(0.005)
                writer.write(b"*1*1*11##")
                await writer.drain()
                await asyncio.sleep(0.01)
                writer.write(b"*1*0*11##")
                await writer.drain()
                with contextlib.suppress(asyncio.IncompleteReadError, OSError):
                    await asyncio.wait_for(reader.read(1024), timeout=1.0)
            else:
                writer.write(ACK + ACK)
                await writer.drain()
                while True:
                    frame = await asyncio.wait_for(
                        reader.readuntil(b"##"), timeout=1.0
                    )
                    if frame == b"*#13**15##":
                        writer.write(MODEL_REPLY + ACK)
                    else:
                        writer.write(ACK)
                    await writer.drain()
        except (
            asyncio.IncompleteReadError,
            TimeoutError,
            OSError,
            asyncio.CancelledError,
        ):
            pass
        finally:
            if not writer.is_closing():
                writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def on_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        server_handlers.append(asyncio.create_task(handle_client(reader, writer)))

    server = await asyncio.start_server(on_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    gateway = OWNGateway(
        {
            "address": "127.0.0.1",
            "port": port,
            "password": None,
            "modelName": "F454",
        }
    )

    ev = OWNEventSession(gateway=gateway, logger=MagicMock())
    ev._keepalive_interval = 0.05
    transport = AsyncTcpTransport(gateway=gateway, logger=MagicMock())

    try:
        gc.collect()
        with warnings.catch_warnings():
            warnings.simplefilter("error")

            # 1. OWNEventSession concurrent connect / get_next / close over real TCP.
            for wave in range(10):
                t_c1 = asyncio.create_task(ev.connect())
                t_c2 = asyncio.create_task(ev.connect())
                t_read = asyncio.create_task(ev.get_next())
                if wave % 2 == 0:
                    await asyncio.sleep(0.003)
                    t_close = asyncio.create_task(ev.close())
                    await asyncio.wait_for(
                        asyncio.gather(t_c1, t_c2, t_read, t_close), timeout=3.0
                    )
                else:
                    _res1, _res2, msg = await asyncio.wait_for(
                        asyncio.gather(t_c1, t_c2, t_read), timeout=3.0
                    )
                    assert ev.is_connected is True
                    assert ev.is_open is True
                    assert ev._keepalive_task is not None
                    assert not ev._keepalive_task.done()
                    assert msg is None or isinstance(msg, OWNLightingEvent)
                assert ev._negotiating_count == 0
                assert ev._in_flight_writers == {}
                assert ev._negotiation_done_event.is_set() is True
                assert not (ev.is_connected and not ev.is_open)
                await ev.close()
                assert ev.is_open is False
                assert ev.is_connected is False
                assert ev._keepalive_task is None

            # 2. AsyncTcpTransport overlapping connect / disconnect over real TCP.
            for wave in range(6):
                c1 = asyncio.create_task(transport.connect())
                c2 = asyncio.create_task(transport.connect())
                if wave % 2 == 0:
                    await asyncio.sleep(0.002)
                    d1 = asyncio.create_task(transport.disconnect())
                    await asyncio.wait_for(
                        asyncio.gather(c1, c2, d1), timeout=3.0
                    )
                else:
                    r1, r2 = await asyncio.wait_for(
                        asyncio.gather(c1, c2), timeout=3.0
                    )
                    assert r1 or r2
                    if transport.is_connected:
                        reply = await transport.send(
                            "*#13**15##", is_status_request=True
                        )
                        assert isinstance(reply, list)
                await transport.disconnect()
                assert transport.is_connected is False
                assert transport._listener_task is None
        gc.collect()
    finally:
        await ev.close()
        await transport.disconnect()
        server.close()
        await server.wait_closed()
        for task in server_handlers:
            task.cancel()
        await asyncio.gather(*server_handlers, return_exceptions=True)


"""``send()`` does not log in again right after the gateway refused the password.

Every ``send()`` on a session without streams reconnects, with a 2 s cooldown
after a failure. For a refused login that meant three refused logins in 4.4 s
from a caller that kept sending, and two per ``send_to_gateway()`` call. The
HMAC document: "Every time 3 handshakes procedures fail within 60 seconds, the
authentication service have to be disabled for 60 seconds" (Hmac Specification
1.1, "Simple Authentication Mode (SAM)"). The event session already waits
``RECONNECT_PAUSE_FATAL`` (60 s) before it logs in again.
"""
from __future__ import annotations

import asyncio
import contextvars
import gc
import logging
import socket
import traceback
import warnings
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from OWNd.connection import (
    MAX_CONNECT_ATTEMPTS,
    RECONNECT_PAUSE,
    RECONNECT_PAUSE_FATAL,
    SEND_AUTH_COOLDOWN,
    SEND_RECONNECT_COOLDOWN,
    OWNAuthError,
    OWNCommandSession,
    OWNConnectionError,
    OWNEventSession,
    OWNGateway,
    OWNProtocolError,
    OWNSession,
)
from OWNd.connection.command_session import _ACTIVE_CONNECT
from OWNd.transport.tcp import AsyncTcpTransport

MODULE = "OWNd.connection.command_session"
OPEN = "OWNd.connection.session.asyncio.open_connection"

# Bytes a stand-in peer writes on a real socket pair (not a gateway capture): the
# legacy exchange of ``tests/test_connection_extended.py``
# (``test_negotiate_nonce_numeric_password_success`` / ``..._nack``) and the
# model reply of ``tests/test_f461_live_plant.py`` (``GATEWAY_FRAMES``).
ACK = b"*#*1##"
NACK = b"*#*0##"
NONCE = b"*#123456789##"
MODEL_REPLY = b"*#13**15*200##"
LOGIN_REFUSED = ACK + NONCE + NACK
LOGIN_ACCEPTED_THEN_REPLY = ACK + NONCE + ACK + MODEL_REPLY + ACK


def make_session() -> OWNCommandSession:
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    session = OWNCommandSession(gateway=gateway)
    session._logger = MagicMock()
    return session


def refuse_logins(reason: str = "password_error") -> tuple[AsyncMock, AsyncMock]:
    """Patch the socket and the negotiation: TCP opens, the login is refused."""
    writer = MagicMock()
    writer.wait_closed = AsyncMock()
    open_connection = AsyncMock(return_value=(MagicMock(), writer))
    negotiate = AsyncMock(return_value={"Success": False, "Message": reason})
    return open_connection, negotiate


def test_auth_cooldown_is_the_event_session_pause() -> None:
    assert SEND_AUTH_COOLDOWN == RECONNECT_PAUSE_FATAL == 60
    assert SEND_AUTH_COOLDOWN > SEND_RECONNECT_COOLDOWN


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["password_error", "password_required"])
async def test_repeated_sends_log_in_once(reason: str) -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins(reason)
    clock = [1000.0]

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
        patch(f"{MODULE}.time.monotonic", side_effect=lambda: clock[0]),
    ):
        for _ in range(6):
            assert await session.send("*#13**15##", is_status_request=True) is None
            # The refused login is what every caller is told, not
            # "connection_unavailable" on every other call.
            assert isinstance(session.last_error, OWNAuthError)
            assert session.last_error.reason == reason
            clock[0] += 1.1
        assert negotiate.await_count == 1

        # Still inside the 60 s: nothing.
        clock[0] = 1000.0 + SEND_AUTH_COOLDOWN - 0.5
        assert await session.send("*#13**15##", is_status_request=True) is None
        assert negotiate.await_count == 1

        # Past it: one new attempt, and the cooldown starts again.
        clock[0] = 1000.0 + SEND_AUTH_COOLDOWN + 0.5
        assert await session.send("*#13**15##", is_status_request=True) is None
        assert negotiate.await_count == 2
        clock[0] += 3.0
        assert await session.send("*#13**15##", is_status_request=True) is None
        assert negotiate.await_count == 2

    held = [
        call
        for call in session._logger.warning.call_args_list
        if call.args[0].startswith("%s Authentication handshake failed")
    ]
    assert len(held) == 7
    assert held[0].args[2:4] == (reason, "*#13**15##")


@pytest.mark.asyncio
async def test_cooldown_raises_the_auth_error_when_asked() -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins()

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        with pytest.raises(OWNAuthError):
            await session.send("*1*1*11##", raise_on_error=True)
        with pytest.raises(OWNAuthError) as held:
            await session.send("*1*1*11##", raise_on_error=True)
    assert held.value.reason == "password_error"
    assert negotiate.await_count == 1


@pytest.mark.asyncio
async def test_explicit_connect_tries_at_once_and_a_good_login_ends_the_cooldown() -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins()

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        assert await session.send("*1*1*11##") is None
        assert negotiate.await_count == 1

        # The caller's own connect() is not held back (a corrected password).
        result = await session.connect()
        assert result == {"Success": False, "Message": "password_error"}
        assert negotiate.await_count == 2

        negotiate.return_value = {"Success": True, "Message": None}
        result = await session.connect()
        assert result == {"Success": True, "Message": None}
        assert session._refused_login_reason is None
        assert session._last_reconnect_failure is None


@pytest.mark.asyncio
async def test_explicit_connect_that_raises_starts_the_cooldown_too() -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins()

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        with pytest.raises(OWNAuthError):
            await session.connect(raise_on_error=True)
        assert await session.send("*1*1*11##") is None
    assert negotiate.await_count == 1
    assert isinstance(session.last_error, OWNAuthError)


@pytest.mark.asyncio
async def test_send_to_gateway_logs_in_once() -> None:
    """connect() then send(): the send used to log in a second time."""
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    open_connection, negotiate = refuse_logins()

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(OWNCommandSession, "_negotiate", new=negotiate),
    ):
        assert await OWNCommandSession.send_to_gateway("*#13**15##", gateway) is None

    assert negotiate.await_count == 1
    assert open_connection.await_count == 1


@pytest.mark.asyncio
async def test_failed_hmac_check_is_held_like_a_refused_password() -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins("negotiation_error")

    with (
        patch("OWNd.connection.session.asyncio.open_connection", new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        assert await session.send("*1*1*11##") is None
        assert await session.send("*1*1*11##") is None
    assert negotiate.await_count == 1
    assert isinstance(session.last_error, OWNProtocolError)
    assert session.last_error.reason == "negotiation_error"


@pytest.mark.asyncio
async def test_unreachable_gateway_keeps_the_short_cooldown() -> None:
    """Not a login problem: 2 s, and ``connection_unavailable`` in between, as before."""
    session = make_session()
    clock = [1000.0]

    with (
        patch(
            "OWNd.connection.session.asyncio.open_connection",
            new=AsyncMock(side_effect=ConnectionRefusedError),
        ) as open_connection,
        patch(f"{MODULE}.time.monotonic", side_effect=lambda: clock[0]),
    ):
        assert await session.send("*1*1*11##") is None
        assert session._refused_login_reason is None
        clock[0] += 1.0
        assert await session.send("*1*1*11##") is None
        assert isinstance(session.last_error, OWNConnectionError)
        assert session.last_error.reason == "connection_unavailable"
        assert open_connection.await_count == 1
        clock[0] += SEND_RECONNECT_COOLDOWN
        assert await session.send("*1*1*11##") is None
        assert open_connection.await_count == 2


# --- The held error, what ends the hold, and the one-shot helper (review of OWNd#185) ---


@pytest.mark.asyncio
async def test_each_held_send_raises_its_own_exception() -> None:
    """One cached exception raised again grew its traceback with every caller."""
    session = make_session()
    open_connection, negotiate = refuse_logins()
    caught: list[OWNAuthError] = []
    depth_at_first_raise = 0

    with patch(OPEN, new=open_connection), patch.object(session, "_negotiate", new=negotiate):
        for _ in range(4):
            with pytest.raises(OWNAuthError) as raised:
                await session.send("*#13**15##", is_status_request=True, raise_on_error=True)
            assert raised.value.reason == "password_error"
            caught.append(raised.value)
            if len(caught) == 1:
                depth_at_first_raise = len(traceback.extract_tb(raised.value.__traceback__))

    assert negotiate.await_count == 1
    assert len({id(error) for error in caught}) == 4
    assert session.last_error is caught[-1]
    assert len(traceback.extract_tb(caught[0].__traceback__)) == depth_at_first_raise


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["password_error", "password_required"])
@pytest.mark.parametrize("change", ["password", "gateway", "nothing"])
async def test_a_changed_password_or_gateway_ends_the_hold(reason: str, change: str) -> None:
    session = make_session()
    open_connection, negotiate = refuse_logins(reason)
    clock = [1000.0]

    with (
        patch(OPEN, new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
        patch(f"{MODULE}.time.monotonic", side_effect=lambda: clock[0]),
    ):
        assert await session.send("*#13**15##", is_status_request=True) is None
        assert negotiate.await_count == 1

        if change == "password":
            assert session.gateway is not None
            session.gateway.password = "madeup2"
        elif change == "gateway":
            session.gateway = OWNGateway(
                {"address": "192.0.2.2", "port": 20000, "password": "madeup1", "modelName": "F461"}
            )
        clock[0] += 1.0
        assert await session.send("*#13**15##", is_status_request=True) is None

    assert negotiate.await_count == (1 if change == "nothing" else 2)
    assert isinstance(session.last_error, OWNAuthError)
    assert session.last_error.reason == reason


@pytest.mark.asyncio
async def test_on_auth_error_is_called_by_the_refused_login_only() -> None:
    callback = MagicMock()
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    session = OWNCommandSession(gateway=gateway, logger=MagicMock(), on_auth_error=callback)
    open_connection, negotiate = refuse_logins()

    with patch(OPEN, new=open_connection), patch.object(session, "_negotiate", new=negotiate):
        for _ in range(6):
            assert await session.send("*#13**15##", is_status_request=True) is None

    assert negotiate.await_count == 1
    callback.assert_called_once()


@pytest.mark.asyncio
async def test_send_to_gateway_does_not_send_after_a_refused_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    open_connection, negotiate = refuse_logins()

    with (
        caplog.at_level(logging.DEBUG, logger="OWNd"),
        patch(OPEN, new=open_connection),
        patch.object(OWNCommandSession, "_negotiate", new=negotiate),
        patch.object(
            OWNCommandSession, "send", autospec=True, side_effect=OWNCommandSession.send
        ) as send,
    ):
        assert await OWNCommandSession.send_to_gateway("*#13**15##", gateway) is None

    assert negotiate.await_count == 1
    send.assert_not_called()
    assert not [
        record for record in caplog.records if "next login attempt" in record.getMessage()
    ]


@pytest.mark.asyncio
async def test_send_to_gateway_stops_after_the_connect_attempts() -> None:
    """``send()`` after the failed ``connect()`` was a sixth attempt."""
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    open_connection = AsyncMock(side_effect=ConnectionRefusedError)

    with (
        patch(OPEN, new=open_connection),
        patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
    ):
        assert await OWNCommandSession.send_to_gateway("*#13**15##", gateway) is None

    assert open_connection.await_count == MAX_CONNECT_ATTEMPTS == 5


@pytest.mark.asyncio
async def test_send_to_gateway_still_raises_the_refusal_when_asked() -> None:
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    open_connection, negotiate = refuse_logins()

    with (
        patch(OPEN, new=open_connection),
        patch.object(OWNCommandSession, "_negotiate", new=negotiate),
        pytest.raises(OWNAuthError) as raised,
    ):
        await OWNCommandSession.send_to_gateway("*#13**15##", gateway, raise_on_error=True)

    assert raised.value.reason == "password_error"
    assert negotiate.await_count == 1


# --- The hold and a caller that acts from ``on_auth_error`` (real socket pairs) ---

Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter, socket.socket]


@asynccontextmanager
async def stream_pair() -> AsyncIterator[Streams]:
    """asyncio streams on one end of a socket pair; the test writes the gateway's side."""
    local, peer = socket.socketpair()
    with peer:
        try:
            reader, writer = await asyncio.open_connection(sock=local)
        except BaseException:
            local.close()
            raise
        try:
            yield reader, writer, peer
        finally:
            writer.close()
            await writer.wait_closed()


def numeric_session() -> OWNCommandSession:
    """A session whose password the legacy (nonce) exchange can use."""
    session = make_session()
    assert session.gateway is not None
    session.gateway.password = "12345"
    return session


@pytest.mark.asyncio
async def test_a_password_corrected_in_the_callback_is_tried_at_once() -> None:
    """The hold names the password that was refused, not the one the callback installed."""
    session = numeric_session()
    gateway = session.gateway
    assert gateway is not None
    session.on_auth_error = lambda _error: setattr(gateway, "password", "67890")

    async with stream_pair() as first, stream_pair() as second:
        first[2].sendall(LOGIN_REFUSED)
        second[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        open_connection = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_connection):
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert gateway.password == "67890"
            result = await session.send("*#13**15##", is_status_request=True)

    assert open_connection.await_count == 2
    assert isinstance(result, list)
    assert [str(message) for message in result] == [MODEL_REPLY.decode()]


@pytest.mark.asyncio
async def test_a_send_started_by_the_callback_finds_the_hold() -> None:
    """The hold exists before ``connect()`` awaits the close of the refused socket."""
    session = numeric_session()
    started: list[asyncio.Task[object]] = []

    def on_auth_error(_error: OWNAuthError) -> None:
        if not started:
            started.append(asyncio.create_task(session.send("*#13**15##")))

    session.on_auth_error = on_auth_error

    async with stream_pair() as first, stream_pair() as second:
        for pair in (first, second):
            pair[2].sendall(LOGIN_REFUSED)
        open_connection = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_connection):
            result = await session.connect()
            assert result is not None
            assert result["Message"] == "password_error"
            assert await started[0] is None

    assert open_connection.await_count == 1


@pytest.mark.asyncio
async def test_a_password_restored_after_password_required_is_tried_at_once() -> None:
    """The password was missing while the socket opened: the restored one was never refused."""
    session = numeric_session()
    gateway = session.gateway
    assert gateway is not None

    async with stream_pair() as first, stream_pair() as second:
        opening = asyncio.Event()
        go_on = asyncio.Event()

        async def open_connection(*_args: object) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            if not opening.is_set():
                opening.set()
                await go_on.wait()
                return first[:2]
            return second[:2]

        first[2].sendall(ACK + NONCE)
        second[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        with patch(OPEN, new=AsyncMock(side_effect=open_connection)) as opened:
            connecting = asyncio.create_task(session.connect())
            await asyncio.wait_for(opening.wait(), 1)
            gateway.password = None
            go_on.set()
            refused = await connecting
            assert refused is not None
            assert refused["Message"] == "password_required"

            gateway.password = "12345"
            result = await session.send("*#13**15##", is_status_request=True)

    assert opened.await_count == 2
    assert isinstance(result, list)
    assert [str(message) for message in result] == [MODEL_REPLY.decode()]


@pytest.mark.asyncio
async def test_a_connect_started_by_the_callback_holds_its_own_refusal() -> None:
    """Two ``connect()`` calls overlap; the later refusal is on hold before its callback's ``send()``."""
    session = numeric_session()
    gateway = session.gateway
    assert gateway is not None
    started: list[asyncio.Task[object]] = []

    def on_auth_error(_error: OWNAuthError) -> None:
        if not started:
            gateway.password = "67890"
            started.append(asyncio.create_task(session.connect()))
        elif len(started) == 1:
            started.append(asyncio.create_task(session.send("*#13**15##")))

    session.on_auth_error = on_auth_error

    async with stream_pair() as first, stream_pair() as second, stream_pair() as third:
        pairs = (first, second, third)
        for pair in pairs:
            pair[2].sendall(LOGIN_REFUSED)
        second_opened = asyncio.Event()

        async def open_connection(*_args: object) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            if opened.await_count == 2:
                second_opened.set()
            return pairs[opened.await_count - 1][:2]

        async def close_after_the_callback_send() -> None:
            await asyncio.wait_for(asyncio.shield(started[1]), 1)

        with (
            patch(OPEN, new=AsyncMock(side_effect=open_connection)) as opened,
            patch.object(first[1], "wait_closed", second_opened.wait),
            patch.object(second[1], "wait_closed", close_after_the_callback_send),
        ):
            result = await session.connect()
            assert result is not None
            assert result["Message"] == "password_error"
            retried = await started[0]
            assert isinstance(retried, dict)
            assert retried["Message"] == "password_error"
            assert await started[1] is None

    assert opened.await_count == 2


@pytest.mark.asyncio
async def test_a_refusal_does_not_come_back_after_a_later_login_succeeded() -> None:
    """The retry from the callback logs in while the refused ``connect()`` still closes its socket."""
    session = numeric_session()
    retry: list[asyncio.Task[object]] = []
    session.on_auth_error = lambda _error: retry.append(asyncio.create_task(session.connect()))

    async with stream_pair() as first, stream_pair() as second, stream_pair() as third:
        first[2].sendall(LOGIN_REFUSED)
        for pair in (second, third):
            pair[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)

        async def close_after_the_retry() -> None:
            retried = await asyncio.wait_for(asyncio.shield(retry[0]), 1)
            assert isinstance(retried, dict)
            assert retried["Success"] is True

        with (
            patch(OPEN, new=AsyncMock(side_effect=[pair[:2] for pair in (first, second, third)])) as opened,
            patch.object(first[1], "wait_closed", close_after_the_retry),
        ):
            result = await session.connect()
            assert result is not None
            assert result["Message"] == "password_error"
            assert session.is_connected and session.is_open
            await session.close()
            answer = await session.send("*#13**15##", is_status_request=True)

    assert opened.await_count == 3
    assert isinstance(answer, list)
    assert [str(message) for message in answer] == [MODEL_REPLY.decode()]


def test_a_session_without_a_gateway_has_no_login_target() -> None:
    assert OWNCommandSession(gateway=None, logger=MagicMock())._login_target() is None


@pytest.mark.asyncio
async def test_stale_overlapping_connect_refusal_does_not_poison_newer_connect() -> None:
    """An older ``connect()`` whose auth refusal arrives after a newer ``connect()`` started
    must not arm a hold under the newer ``connect()``'s credentials or fire ``on_auth_error``.
    """
    auth_errors: list[OWNAuthError] = []
    session = numeric_session()
    session.on_auth_error = auth_errors.append
    gateway = session.gateway
    assert gateway is not None
    loop = asyncio.get_running_loop()

    first_in_negotiate = asyncio.Event()
    allow_first_to_fail = asyncio.Event()

    async def peer_first(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        first_in_negotiate.set()
        await allow_first_to_fail.wait()
        await loop.sock_sendall(peer, LOGIN_REFUSED)

    async with stream_pair() as first, stream_pair() as second, stream_pair() as third:
        second[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        third[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)

        with patch(
            OPEN, new=AsyncMock(side_effect=[first[:2], second[:2], third[:2]])
        ) as opened:
            p1 = asyncio.create_task(peer_first(first[2]))
            stale = asyncio.create_task(session.connect())
            await first_in_negotiate.wait()
            gateway.password = "67890"
            newer = asyncio.create_task(session.connect())
            newer_result = await newer
            assert newer_result is not None and newer_result["Success"] is True

            allow_first_to_fail.set()
            stale_result = await stale
            await p1
            assert stale_result is not None and stale_result["Message"] == "password_error"
            assert auth_errors == []
            assert session._refused_login_reason is None
            assert session._refused_login_target is None
            assert session.is_connected is True
            assert session.is_open is True

            await session.close()
            answer = await session.send("*#13**15##", is_status_request=True)

    assert opened.await_count == 3
    assert isinstance(answer, list)
    assert [str(message) for message in answer] == [MODEL_REPLY.decode()]


@pytest.mark.asyncio
async def test_concurrent_test_connection_failure_during_connect_does_not_arm_hold() -> None:
    """A ``test_connection()`` auth refusal in another task while ``connect()`` is in flight
    must not arm the ``SEND_AUTH_COOLDOWN`` hold.
    """
    session = numeric_session()
    connect_waiting = asyncio.Event()
    allow_connect = asyncio.Event()

    async with stream_pair() as conn_pair, stream_pair() as probe_pair:
        conn_pair[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        probe_pair[2].sendall(LOGIN_REFUSED)

        async def open_connection(*_args: object) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            if opened.await_count == 1:
                connect_waiting.set()
                await allow_connect.wait()
                return conn_pair[:2]
            return probe_pair[:2]

        with patch(OPEN, new=AsyncMock(side_effect=open_connection)) as opened:
            conn_task = asyncio.create_task(session.connect())
            await connect_waiting.wait()

            probe_result = await session.test_connection()
            assert probe_result is not None and probe_result["Success"] is False
            assert session._refused_login_reason is None
            assert session._last_reconnect_failure is None

            allow_connect.set()
            conn_result = await conn_task
            assert conn_result is not None and conn_result["Success"] is True
            assert session._refused_login_reason is None


@pytest.mark.asyncio
async def test_superseded_send_connect_failure_does_not_close_newer_live_session() -> None:
    """When an older ``send()``'s ``connect()`` fails after a newer ``connect()`` succeeded
    (e.g. triggered from ``on_auth_error``), ``_locked_send`` must neither close the newer live
    socket nor re-arm the 2 s reconnect cooldown.
    """
    session = numeric_session()
    retry: list[asyncio.Task[object]] = []

    def on_auth_error(_err: object) -> None:
        assert session.gateway is not None
        session.gateway.password = "99999"
        retry.append(asyncio.create_task(session.connect()))

    session.on_auth_error = on_auth_error

    async with stream_pair() as first, stream_pair() as second:
        first[2].sendall(LOGIN_REFUSED)
        second[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)

        async def close_after_the_retry() -> None:
            retried = await asyncio.wait_for(asyncio.shield(retry[0]), 1)
            assert isinstance(retried, dict)
            assert retried["Success"] is True

        with (
            patch(OPEN, new=AsyncMock(side_effect=[first[:2], second[:2]])),
            patch.object(first[1], "wait_closed", close_after_the_retry),
        ):
            res = await session.send("*#13**15##", is_status_request=True, raise_on_error=False)
            assert res is None
            # Newer session is still open and cooldown was NOT re-armed!
            assert session.is_open is True
            assert session._last_reconnect_failure is None
            answer = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(answer, list)
            assert [str(m) for m in answer] == [MODEL_REPLY.decode()]
            await session.close()


@pytest.mark.asyncio
async def test_send_to_gateway_bare_async_mock_connect_no_runtime_warning() -> None:
    """A bare AsyncMock replacing ``connect()`` must neither leak an unawaited
    coroutine warning nor pass the ``Success`` check by coroutine truthiness.
    """
    gateway = OWNGateway({"address": "127.0.0.1", "port": 20000})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with (
            patch.object(OWNCommandSession, "connect", new_callable=AsyncMock),
            patch.object(OWNCommandSession, "send", new_callable=AsyncMock) as mock_send,
        ):
            result = await OWNCommandSession.send_to_gateway("*1*1*12##", gateway)
            gc.collect()
    assert result is None
    mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_connect_and_probe_bare_async_mock_no_runtime_warning() -> None:
    """``connect()`` and ``probe_gateway()`` also guard non-Mapping mock results."""
    gateway = OWNGateway({"address": "127.0.0.1", "port": 20000})
    session = OWNCommandSession(gateway)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with patch("OWNd.connection.session.OWNSession.connect", new_callable=AsyncMock):
            res = await session.connect()
        with (
            patch.object(OWNCommandSession, "connect", new_callable=AsyncMock),
            patch.object(OWNCommandSession, "send", new_callable=AsyncMock) as mock_send,
        ):
            alive = await OWNCommandSession.probe_gateway(gateway)
        gc.collect()
    assert res is not None
    assert session._refused_login_reason is None
    assert alive is False
    mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_negotiation_error_arms_cooldown_before_closing_streams() -> None:
    """``negotiation_error`` maps to ``OWNProtocolError`` (not ``OWNAuthError``),
    so ``connect()`` must arm ``SEND_AUTH_COOLDOWN`` via ``_on_fatal_negotiation_error``
    synchronously before ``await _close_streams()`` yields to a concurrent ``send()``.
    """
    session = make_session()
    closing = asyncio.Event()
    release_close = asyncio.Event()
    negotiate_calls = 0

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        writer = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)

        async def wait_closed() -> None:
            closing.set()
            await release_close.wait()

        writer.wait_closed = wait_closed
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    async def fake_negotiate() -> dict[str, object]:
        nonlocal negotiate_calls
        negotiate_calls += 1
        return {"Success": False, "Message": "negotiation_error"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        connect_task = asyncio.create_task(session.connect())
        await closing.wait()

        with pytest.raises(OWNProtocolError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "negotiation_error"
        assert negotiate_calls == 1

        release_close.set()
        res = await connect_task
        assert res is not None and res["Message"] == "negotiation_error"

    assert negotiate_calls == 1


@pytest.mark.asyncio
async def test_send_max_attempts_cap_does_not_leak_to_concurrent_connect() -> None:
    """``send()`` caps its own ``connect()`` to 1 attempt via a task-local ContextVar
    so a concurrent explicit ``connect()`` still runs all ``MAX_CONNECT_ATTEMPTS``.
    """
    session = make_session()
    send_in_connect = asyncio.Event()
    release_send = asyncio.Event()
    explicit_attempts = 0
    send_attempts = 0
    # Use a ContextVar rather than current_task() identity: in Python 3.11,
    # asyncio.wait_for() wraps open_connection() in a child Task that inherits
    # contextvars but has a different Task identity from send_task.
    in_send_task: contextvars.ContextVar[bool] = contextvars.ContextVar(
        "in_send_task", default=False
    )

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        nonlocal explicit_attempts, send_attempts
        if in_send_task.get():
            send_attempts += 1
            send_in_connect.set()
            await release_send.wait()
            raise OSError("send connect failed")
        explicit_attempts += 1
        raise OSError("explicit connect failed")

    async def run_send() -> object:
        in_send_task.set(True)
        return await session.send("*1*1*05##", raise_on_error=False)

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
    ):
        send_task = asyncio.create_task(run_send())
        await send_in_connect.wait()

        explicit_res = await session.connect()
        assert explicit_res is None
        assert explicit_attempts == MAX_CONNECT_ATTEMPTS

        release_send.set()
        assert await send_task is None
        assert send_attempts == 1


@pytest.mark.asyncio
async def test_test_connection_negotiation_error_does_not_arm_hold() -> None:
    """``test_connection()`` runs outside ``connect()`` (``_ACTIVE_CONNECT`` is None),
    so a ``negotiation_error`` from ``test_connection()`` never arms ``SEND_AUTH_COOLDOWN``.
    """
    session = make_session()
    open_connection, negotiate = refuse_logins("negotiation_error")
    with (
        patch(OPEN, new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        res = await session.test_connection()
    assert res is not None and res["Message"] == "negotiation_error"
    assert session._refused_login_reason is None
    assert session._last_reconnect_failure is None


@pytest.mark.asyncio
async def test_same_target_explicit_connect_keeps_refusal_hold_while_in_flight() -> None:
    """An explicit ``connect()`` for the same refused target keeps the hold active both
    while opening TCP and while awaiting ``_negotiate()``, so concurrent ``send()`` calls
    neither open extra connections nor write onto the negotiating socket, and lifts the
    hold once negotiation succeeds.
    """
    session = make_session()
    in_open = asyncio.Event()
    release_open = asyncio.Event()
    in_negotiate = asyncio.Event()
    release_negotiate = asyncio.Event()
    open_calls = 0
    writers: list[MagicMock] = []

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        nonlocal open_calls
        open_calls += 1
        writer = MagicMock()
        writer.write = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        writers.append(writer)
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        if open_calls == 2:
            in_open.set()
            await release_open.wait()
        return reader, writer

    negotiate_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal negotiate_calls
        negotiate_calls += 1
        if negotiate_calls == 1:
            return {"Success": False, "Message": "password_error"}
        in_negotiate.set()
        await release_negotiate.wait()
        return {"Success": True, "Message": "ok"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        first = await session.connect()
        assert first is not None and first["Message"] == "password_error"
        assert open_calls == 1

        # Same-target explicit connect starts; while in open_connection(), send() stays held.
        retry_task = asyncio.create_task(session.connect())
        await in_open.wait()
        with pytest.raises(OWNAuthError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "password_error"
        assert open_calls == 2

        # Once streams are assigned and _negotiate() is running, send() still stays held
        # and does not write onto the negotiating socket.
        release_open.set()
        await in_negotiate.wait()
        with pytest.raises(OWNAuthError) as exc_info2:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info2.value.reason == "password_error"
        writers[-1].write.assert_not_called()

        # Once explicit connect succeeds, hold is cleared.
        release_negotiate.set()
        second = await retry_task
        assert second is not None and second["Success"] is True
        assert session._refused_login_reason is None
        await session.close()


@pytest.mark.asyncio
async def test_send_raises_fatal_negotiation_error_when_concurrent_connect_clears_last_error() -> None:
    """If a concurrent ``connect()`` clears ``self._last_error`` while ``send()``'s own
    refused ``connect()`` is finishing, ``send(raise_on_error=True)`` still raises the
    typed fatal negotiation error from ``result['Message']``.
    """
    session = make_session()

    async def fake_connect(*_args: object, **_kwargs: object) -> dict[str, object]:
        # Simulate another concurrent connect() resetting _last_error to None.
        session._connect_seq += 2
        session._last_error = None
        return {"Success": False, "Message": "password_error"}

    with patch.object(session, "connect", new=AsyncMock(side_effect=fake_connect)):
        with pytest.raises(OWNAuthError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "password_error"


@pytest.mark.asyncio
async def test_event_session_and_tcp_transport_guard_non_mapping_connect_results() -> None:
    """``OWNEventSession`` and ``AsyncTcpTransport`` guard non-Mapping ``connect()`` results
    (such as bare ``AsyncMock`` patches) without raising ``AttributeError`` or leaking warnings.
    """
    gateway = OWNGateway({"address": "127.0.0.1", "port": 20000})
    event_session = OWNEventSession(gateway=gateway, logger=MagicMock())
    transport = AsyncTcpTransport(gateway=gateway, logger=MagicMock())
    sleeps: list[float] = []

    async def record_sleep(delay: float) -> None:
        sleeps.append(delay)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with patch("OWNd.connection.session.OWNSession.connect", new_callable=AsyncMock):
            res = await event_session.connect()
        assert res is not None
        assert event_session._keepalive_task is None

        with (
            patch.object(event_session, "_reconnect", new_callable=AsyncMock),
            patch("OWNd.connection.event_session.asyncio.sleep", side_effect=record_sleep),
        ):
            nxt = await event_session.get_next(raise_on_auth_error=True)
        assert nxt is None
        assert sleeps == [RECONNECT_PAUSE]

        with (
            patch.object(OWNEventSession, "connect", new_callable=AsyncMock),
            patch.object(OWNCommandSession, "connect", new_callable=AsyncMock),
        ):
            connected = await transport.connect()
        assert connected is False

        with (
            patch.object(
                OWNEventSession,
                "connect",
                new=AsyncMock(return_value={"Success": True}),
            ),
            patch.object(OWNCommandSession, "connect", new_callable=AsyncMock),
        ):
            connected = await transport.connect()
        assert connected is False
        gc.collect()


# --- An expired hold, and the single attempt of send() in tasks a callback starts ---


@pytest.mark.asyncio
async def test_an_expired_hold_does_not_come_back_after_an_attempt_without_a_login() -> None:
    """Past the 60 s, a ``send()`` whose reconnect fails before any login (gateway
    unreachable) is a connection failure with the 2 s cooldown. ``connect()`` keeps
    a hold for the same address, port and password, so the old refusal used to
    start a second 60 s there, with no login behind it.
    """
    session = make_session()
    open_connection, negotiate = refuse_logins()
    unreachable = AsyncMock(side_effect=OSError("unreachable"))
    clock = [1000.0]

    with (
        patch.object(session, "_negotiate", new=negotiate),
        patch(f"{MODULE}.time.monotonic", side_effect=lambda: clock[0]),
    ):
        with patch(OPEN, new=open_connection):
            assert await session.send("*#13**15##", is_status_request=True) is None
        assert session._refused_login_reason == "password_error"

        session._logger.reset_mock()
        with patch(OPEN, new=unreachable):
            clock[0] += SEND_AUTH_COOLDOWN + 1.0
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert unreachable.await_count == 1
            assert isinstance(session.last_error, OWNConnectionError)
            assert session.last_error.reason == "network_error"
            assert session._refused_login_reason is None

            # Inside the 2 s: no attempt, and not the refusal of a minute ago.
            clock[0] += 1.0
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert isinstance(session.last_error, OWNConnectionError)
            assert session.last_error.reason == "connection_unavailable"
            assert unreachable.await_count == 1

            # Past the 2 s: the next attempt.
            clock[0] += SEND_RECONNECT_COOLDOWN
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert session.last_error.reason == "network_error"
            assert unreachable.await_count == 2

    assert negotiate.await_count == 1
    assert not [
        call
        for call in session._logger.warning.call_args_list
        if call.args[0].startswith("%s Authentication handshake failed")
    ]


@pytest.mark.asyncio
async def test_an_explicit_connect_inside_the_hold_does_not_end_or_extend_it() -> None:
    """An explicit ``connect()`` that fails before any login leaves the hold as it
    was: the same reason, and the 60 s still counted from the refused login.
    """
    session = make_session()
    open_connection, negotiate = refuse_logins()
    unreachable = AsyncMock(side_effect=OSError("unreachable"))
    clock = [1000.0]

    with (
        patch.object(session, "_negotiate", new=negotiate),
        patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
        patch(f"{MODULE}.time.monotonic", side_effect=lambda: clock[0]),
    ):
        with patch(OPEN, new=open_connection):
            assert await session.send("*#13**15##", is_status_request=True) is None

        with patch(OPEN, new=unreachable):
            clock[0] += 10.0
            assert await session.connect() is None
            assert unreachable.await_count == MAX_CONNECT_ATTEMPTS

            clock[0] = 1000.0 + SEND_AUTH_COOLDOWN - 0.5
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert isinstance(session.last_error, OWNAuthError)
            assert unreachable.await_count == MAX_CONNECT_ATTEMPTS

            clock[0] = 1000.0 + SEND_AUTH_COOLDOWN + 0.5
            assert await session.send("*#13**15##", is_status_request=True) is None
            assert isinstance(session.last_error, OWNConnectionError)
            assert unreachable.await_count == MAX_CONNECT_ATTEMPTS + 1

    assert negotiate.await_count == 1


@pytest.mark.asyncio
async def test_a_task_started_in_on_auth_error_does_not_keep_the_single_attempt_of_send() -> None:
    """A task copies the context it is created in. One that ``on_auth_error`` starts
    during the ``connect()`` of ``send()`` (to reconnect later) makes its own
    ``connect()`` with all ``MAX_CONNECT_ATTEMPTS``.
    """
    session = make_session()
    open_connection, negotiate = refuse_logins()
    unreachable = AsyncMock(side_effect=OSError("unreachable"))
    send_done = asyncio.Event()
    tasks: list[asyncio.Task[object]] = []

    async def connect_later() -> object:
        await send_done.wait()
        with (
            patch(OPEN, new=unreachable),
            patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
        ):
            return await session.connect()

    session.on_auth_error = lambda _error: tasks.append(asyncio.create_task(connect_later()))

    with (
        patch(OPEN, new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        assert await session.send("*#13**15##", is_status_request=True) is None
    assert open_connection.await_count == 1
    send_done.set()

    assert len(tasks) == 1
    assert await tasks[0] is None
    assert unreachable.await_count == MAX_CONNECT_ATTEMPTS


@pytest.mark.asyncio
async def test_a_task_started_in_on_state_change_does_not_keep_the_single_attempt_of_send() -> None:
    """The same for ``on_state_change``: the session was connected, its socket is gone,
    and the one attempt of ``send()`` fails. The consumer hears ``False`` inside that
    ``connect()`` and starts a task to reconnect.
    """
    send_done = asyncio.Event()
    tasks: list[asyncio.Task[object]] = []
    unreachable = AsyncMock(side_effect=OSError("unreachable"))
    still_unreachable = AsyncMock(side_effect=OSError("unreachable"))

    async def connect_later() -> object:
        await send_done.wait()
        with (
            patch(OPEN, new=still_unreachable),
            patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
        ):
            return await session.connect()

    def on_state_change(connected: bool) -> None:
        if not connected:
            tasks.append(asyncio.create_task(connect_later()))

    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    session = OWNCommandSession(
        gateway=gateway, logger=MagicMock(), on_state_change=on_state_change
    )
    open_connection, negotiate = refuse_logins()
    negotiate.return_value = {"Success": True, "Message": None}
    with (
        patch(OPEN, new=open_connection),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        assert await session.connect() == {"Success": True, "Message": None}
    # What send() does itself when it finds the socket closed by the gateway.
    await session._close_streams()
    assert session.is_connected
    assert not session.is_open
    assert not tasks

    with patch(OPEN, new=unreachable):
        assert await session.send("*#13**15##", is_status_request=True) is None
    assert unreachable.await_count == 1
    send_done.set()

    assert len(tasks) == 1
    assert await tasks[0] is None
    assert still_unreachable.await_count == MAX_CONNECT_ATTEMPTS


@pytest.mark.asyncio
async def test_task_started_in_on_state_change_test_connection_does_not_arm_hold() -> None:
    """A task started inside ``on_state_change(True)`` or ``on_state_change(False)``
    must not inherit ``_ACTIVE_CONNECT``, and calling ``test_connection()`` on a
    refused login from that task must never arm ``SEND_AUTH_COOLDOWN``.
    """
    inherited_tags: list[object] = []
    probe_tasks: list[asyncio.Task[dict[str, object]]] = []
    trigger_for: set[bool] = {True}

    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "madeup1", "modelName": "F461"}
    )
    open_refused, negotiate_refused = refuse_logins("password_error")

    async def probe_from_callback() -> dict[str, object]:
        inherited_tags.append(_ACTIVE_CONNECT.get())
        with (
            patch(OPEN, new=open_refused),
            patch.object(session, "_negotiate", new=negotiate_refused),
        ):
            return await session.test_connection()

    def on_state_change(connected: bool) -> None:
        if connected in trigger_for:
            probe_tasks.append(asyncio.create_task(probe_from_callback()))

    session = OWNCommandSession(
        gateway=gateway, logger=MagicMock(), on_state_change=on_state_change
    )

    # 1. on_state_change(True) inside connect()
    open_ok, negotiate_ok = refuse_logins()
    negotiate_ok.return_value = {"Success": True, "Message": None}
    with (
        patch(OPEN, new=open_ok),
        patch.object(session, "_negotiate", new=negotiate_ok),
    ):
        assert await session.connect() == {"Success": True, "Message": None}
    assert len(probe_tasks) == 1
    probe_res = await probe_tasks[0]
    assert probe_res["Message"] == "password_error"
    assert inherited_tags == [None]
    assert session._refused_login_reason is None
    assert session._last_reconnect_failure is None

    # 2. on_state_change(False) inside connect() on retry exhaustion
    trigger_for.clear()
    with (
        patch(OPEN, new=open_ok),
        patch.object(session, "_negotiate", new=negotiate_ok),
    ):
        assert await session.connect() == {"Success": True, "Message": None}
    await session._close_streams()
    assert session.is_connected
    trigger_for.add(False)
    unreachable = AsyncMock(side_effect=OSError("unreachable"))
    with (
        patch(OPEN, new=unreachable),
        patch("OWNd.connection.session.asyncio.sleep", new=AsyncMock()),
    ):
        assert await session.connect() is None
    assert len(probe_tasks) == 2
    probe_res2 = await probe_tasks[1]
    assert probe_res2["Message"] == "password_error"
    assert inherited_tags == [None, None]
    assert session._refused_login_reason is None
    assert session._last_reconnect_failure is None


@pytest.mark.asyncio
async def test_on_fatal_negotiation_error_ignores_untracked_or_foreign_connect() -> None:
    """``_on_fatal_negotiation_error`` ignores calls outside this session's
    ``OWNCommandSession.connect()`` (both when ``_ACTIVE_CONNECT`` is ``None`` and
    when it belongs to a different session).
    """
    session = make_session()
    other_session = make_session()

    # 1. _ACTIVE_CONNECT is None (e.g. OWNSession.connect called directly).
    open_refused, negotiate_refused = refuse_logins("negotiation_error")
    with (
        patch(OPEN, new=open_refused),
        patch.object(session, "_negotiate", new=negotiate_refused),
    ):
        res = await OWNSession.connect(session)
    assert res is not None and res["Message"] == "negotiation_error"
    assert session._refused_login_reason is None
    assert session._last_reconnect_failure is None

    # 2. _ACTIVE_CONNECT belongs to another session.
    other_cell: list[tuple[object, object, object] | None] = [None]
    token = _ACTIVE_CONNECT.set((other_session, 1, other_cell))
    try:
        session._record_negotiation_target("192.0.2.99", 20001, "foreign")
        session._record_negotiation_password("foreign-2")
        session._on_fatal_negotiation_error(
            "negotiation_error", OWNProtocolError("bad", reason="negotiation_error")
        )
    finally:
        _ACTIVE_CONNECT.reset(token)
    assert other_cell == [None]
    assert session._refused_login_reason is None
    assert session._last_reconnect_failure is None


@pytest.mark.asyncio
async def test_stale_connect_success_does_not_clear_newer_refusal_hold() -> None:
    """When an older overlapping ``connect()`` (seq 1) returns ``{"Success": True}``
    after a newer ``connect()`` (seq 2) has started and armed a refusal hold, the
    stale success must not clear seq 2's hold.
    """
    session = make_session()
    seq1_negotiating = asyncio.Event()
    release_seq1 = asyncio.Event()
    call_count = 0

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        writer = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    async def fake_negotiate() -> dict[str, object]:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            seq1_negotiating.set()
            await release_seq1.wait()
            return {"Success": True, "Message": None}
        return {"Success": False, "Message": "password_error"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        seq1_task = asyncio.create_task(session.connect())
        await seq1_negotiating.wait()

        # Newer connect() (seq 2) fails fatally and arms the refusal hold.
        seq2_res = await session.connect()
        assert seq2_res is not None and seq2_res["Message"] == "password_error"
        assert session._connect_seq == 2
        assert session._refused_login_reason == "password_error"
        assert session._refused_login_seq == 2
        hold_ts = session._last_reconnect_failure
        assert hold_ts is not None

        # Older connect() (seq 1) finishes with Success=True; superseded attempt
        # closes its socket, returns connection_closed, and leaves seq 2's hold intact.
        release_seq1.set()
        seq1_res = await seq1_task
        assert seq1_res == {"Success": False, "Message": "connection_closed"}
        assert session._refused_login_reason == "password_error"
        assert session._refused_login_seq == 2
        assert session._last_reconnect_failure == hold_ts
        await session.close()


@pytest.mark.asyncio
async def test_send_stale_reconnect_success_does_not_clear_newer_hold_timestamp() -> None:
    """When ``send()``'s reconnect ``connect()`` succeeds after a newer concurrent
    ``connect()`` has incremented ``_connect_seq`` and armed a refusal hold,
    ``_locked_send()`` must not wipe ``_last_reconnect_failure``.
    """
    session = make_session()
    hold_ts = 12345.0

    async def fake_connect(*_args: object, **_kwargs: object) -> dict[str, object]:
        # Simulate seq=1 completing while a newer seq=2 already armed a hold,
        # leaving live streams from seq=1 in place.
        session._connect_seq += 2
        session._refused_login_reason = "password_error"
        session._refused_login_target = session._login_target()
        session._refused_login_seq = session._connect_seq
        session._last_reconnect_failure = hold_ts
        reader = asyncio.StreamReader()
        reader.feed_data(ACK)
        writer = MagicMock()
        writer.write = MagicMock()
        writer.drain = AsyncMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        session._stream_reader = reader
        session._stream_writer = writer
        return {"Success": True, "Message": None}

    with patch.object(session, "connect", new=AsyncMock(side_effect=fake_connect)):
        result = await session.send("*1*1*05##")
    assert result is True
    assert session._last_reconnect_failure == hold_ts
    assert session._refused_login_reason == "password_error"
    await session.close()


@pytest.mark.asyncio
async def test_send_during_non_held_negotiation_fails_fast_without_touching_socket() -> None:
    """When an explicit ``connect()`` is awaiting ``_negotiate()`` with no refusal hold,
    a concurrent ``send()`` must not write onto the negotiating socket or open a second one.
    """
    session = make_session()
    in_negotiate = asyncio.Event()
    release_negotiate = asyncio.Event()
    open_calls = 0
    writer = MagicMock()
    writer.write = MagicMock()
    writer.close = MagicMock()
    writer.is_closing = MagicMock(return_value=False)
    writer.wait_closed = AsyncMock()
    reader = MagicMock()
    reader.at_eof = MagicMock(return_value=False)

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        nonlocal open_calls
        open_calls += 1
        return reader, writer

    async def fake_negotiate() -> dict[str, object]:
        in_negotiate.set()
        await release_negotiate.wait()
        return {"Success": True, "Message": None}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        connect_task = asyncio.create_task(session.connect())
        await in_negotiate.wait()
        assert await session.send("*1*1*05##") is None
        with pytest.raises(OWNConnectionError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "connection_unavailable"
        writer.write.assert_not_called()
        assert open_calls == 1
        release_negotiate.set()
        res = await connect_task
        assert res is not None and res["Success"] is True
        await session.close()


@pytest.mark.asyncio
async def test_refusal_target_snapshotted_at_connect_entry_not_post_mutation() -> None:
    """Changing ``gateway.password`` while an old-password handshake is in flight must arm
    the refusal hold against the old password, not the newly updated password.
    """
    session = make_session()
    in_negotiate = asyncio.Event()
    release_negotiate = asyncio.Event()

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        writer = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    async def fake_negotiate() -> dict[str, object]:
        in_negotiate.set()
        await release_negotiate.wait()
        return {"Success": False, "Message": "password_error"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        old_target = session._login_target()
        connect_task = asyncio.create_task(session.connect())
        await in_negotiate.wait()
        assert session._gateway is not None
        session._gateway.password = "new-good-password"
        release_negotiate.set()
        res = await connect_task
        assert res is not None and res["Message"] == "password_error"
        assert session._refused_login_target == old_target
        assert session._refused_login_target != session._login_target()


@pytest.mark.asyncio
async def test_send_failure_close_does_not_clobber_newer_connect_last_error() -> None:
    """If a newer ``connect()`` increments ``_connect_seq`` and succeeds while a failed
    ``send()``'s ``await self._close_streams()`` is yielding, the stale failure must not
    overwrite ``_last_error`` or flip ``is_connected`` back to ``False``.
    """
    session = make_session()
    newer_err = OWNConnectionError("newer connect error", reason="connection_error")

    async def fake_connect(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {"Success": False, "Message": "password_error"}

    async def fake_close_streams() -> None:
        session._connect_seq += 2
        session._set_connected(True)
        session._last_error = newer_err

    with (
        patch.object(session, "connect", new=AsyncMock(side_effect=fake_connect)),
        patch.object(
            session, "_close_streams", new=AsyncMock(side_effect=fake_close_streams)
        ),
    ):
        assert await session.send("*1*1*05##") is None
    assert session._last_error is newer_err
    assert session.is_connected is True


class _PeerFrameReader:
    """Buffered ``##``-delimited frame reader over a non-blocking peer socket."""

    def __init__(self, peer: socket.socket) -> None:
        peer.setblocking(False)
        self._peer = peer
        self._buf = bytearray()

    async def recv_frame(self) -> str:
        loop = asyncio.get_running_loop()
        while True:
            end = self._buf.find(b"##")
            if end != -1:
                frame = bytes(self._buf[: end + 2])
                del self._buf[: end + 2]
                return frame.decode()
            chunk = await loop.sock_recv(self._peer, 1024)
            assert chunk, f"peer EOF mid-frame: {bytes(self._buf)!r}"
            self._buf.extend(chunk)


@pytest.mark.asyncio
async def test_real_hmac_password_mutation_before_digest_uses_snapshotted_password() -> None:
    """Mutating ``gateway.password`` during a real HMAC-SHA256 handshake (after ``*99*0##``
    and before the client digest is computed) must still send the snapshotted password on
    the wire and arm the refusal hold against that snapshotted password so the next
    ``send()`` tries the newly updated password immediately.
    """
    session = make_session()
    gateway = session.gateway
    assert gateway is not None
    gateway.password = "old-wrong-pw"
    nonce_a = "9876543210987654321098765432109876543210"
    loop = asyncio.get_running_loop()

    async def peer_refuse_old(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, b"*#*1##*98*2##")
        assert await reader.recv_frame() == "*#*1##"
        # Mutate password mid-handshake before the server nonce is sent.
        gateway.password = "new-good-pw"
        await loop.sock_sendall(peer, f"*#{nonce_a}##".encode())
        client_auth = await reader.recv_frame()
        rb, client_digest = client_auth.strip("*#").split("*")
        expected_old = session._encode_hmac_password(
            "sha256", "old-wrong-pw", nonce_a, rb
        )
        assert client_digest == expected_old
        await loop.sock_sendall(peer, NACK)

    async def peer_accept_new(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, b"*#*1##*98*2##")
        assert await reader.recv_frame() == "*#*1##"
        await loop.sock_sendall(peer, f"*#{nonce_a}##".encode())
        client_auth = await reader.recv_frame()
        rb, client_digest = client_auth.strip("*#").split("*")
        expected_new = session._encode_hmac_password(
            "sha256", "new-good-pw", nonce_a, rb
        )
        assert client_digest == expected_new
        server_hmac = session._decode_hmac_response(
            "sha256", "new-good-pw", nonce_a, rb
        )
        await loop.sock_sendall(peer, f"*#{server_hmac}##".encode())
        assert await reader.recv_frame() == "*#*1##"
        assert await reader.recv_frame() == "*#13**15##"
        await loop.sock_sendall(peer, MODEL_REPLY + ACK)

    async with stream_pair() as first, stream_pair() as second:
        open_connection = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_connection):
            peer1 = asyncio.create_task(peer_refuse_old(first[2]))
            res = await session.connect()
            await peer1
            assert res == {"Success": False, "Message": "password_error"}
            assert session._refused_login_target == (
                "192.0.2.1",
                20000,
                "old-wrong-pw",
            )
            assert session._refused_login_target != session._login_target()

            # Next send() must try "new-good-pw" at once (not held by old refusal).
            peer2 = asyncio.create_task(peer_accept_new(second[2]))
            reply = await session.send("*#13**15##", is_status_request=True)
            await peer2
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]
            assert open_connection.await_count == 2
            await session.close()


@pytest.mark.asyncio
async def test_real_hmac_password_mutation_before_mutual_hmac_still_succeeds() -> None:
    """Mutating ``gateway.password`` after the client sends its HMAC digest and before
    mutual-HMAC verification must verify the server reply against the snapshotted password
    so a valid handshake succeeds without arming a false ``negotiation_error`` hold.
    """
    session = make_session()
    gateway = session.gateway
    assert gateway is not None
    gateway.password = "valid-pw-1"
    nonce_a = "1234567890123456789012345678901234567890"
    loop = asyncio.get_running_loop()

    async def peer_hmac_server(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, b"*#*1##*98*2##")
        assert await reader.recv_frame() == "*#*1##"
        await loop.sock_sendall(peer, f"*#{nonce_a}##".encode())
        client_auth = await reader.recv_frame()
        rb, client_digest = client_auth.strip("*#").split("*")
        assert client_digest == session._encode_hmac_password(
            "sha256", "valid-pw-1", nonce_a, rb
        )
        # Rotate password on the gateway object before the server's mutual-HMAC arrives.
        gateway.password = "rotated-pw-2"
        server_hmac = session._decode_hmac_response(
            "sha256", "valid-pw-1", nonce_a, rb
        )
        await loop.sock_sendall(peer, f"*#{server_hmac}##".encode())
        assert await reader.recv_frame() == "*#*1##"

    async with stream_pair() as pair:
        with patch(OPEN, new=AsyncMock(return_value=pair[:2])):
            peer_task = asyncio.create_task(peer_hmac_server(pair[2]))
            res = await session.connect()
            await peer_task
            assert res == {"Success": True, "Message": None}
            assert session._refused_login_reason is None
            assert session.is_connected is True
            await session.close()


@pytest.mark.asyncio
async def test_real_legacy_nonce_password_mutation_uses_snapshotted_password() -> None:
    """Mutating ``gateway.password`` mid-handshake on the legacy numeric nonce path must
    transmit the snapshotted password and record that exact password on refusal.
    """
    session = numeric_session()
    gateway = session.gateway
    assert gateway is not None
    gateway.password = "12345"
    loop = asyncio.get_running_loop()

    async def peer_legacy_server(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        # Mutate password before the server nonce is sent.
        gateway.password = "67890"
        await loop.sock_sendall(peer, ACK + NONCE)
        client_reply = await reader.recv_frame()
        expected = f"*#{session._get_own_password('12345', '123456789')}##"
        assert client_reply == expected
        await loop.sock_sendall(peer, NACK)

    async with stream_pair() as pair:
        with patch(OPEN, new=AsyncMock(return_value=pair[:2])):
            peer_task = asyncio.create_task(peer_legacy_server(pair[2]))
            res = await session.connect()
            await peer_task
            assert res == {"Success": False, "Message": "password_error"}
            assert session._refused_login_target == ("192.0.2.1", 20000, "12345")


@pytest.mark.asyncio
async def test_subclass_negotiate_delay_updates_target_to_wire_password() -> None:
    """If a subclass overrides ``_negotiate()`` and waits (e.g. on a pool connect lock)
    while ``gateway.password`` changes before ``_negotiate_exchange()`` starts, the hold
    must record the password actually sent on the wire so ``SEND_AUTH_COOLDOWN`` is not
    bypassed on the next ``send()``.
    """
    in_subclass_wait = asyncio.Event()
    release_subclass = asyncio.Event()

    class DelayedNegotiateSession(OWNCommandSession):
        async def _negotiate(self) -> dict[str, object]:
            in_subclass_wait.set()
            await release_subclass.wait()
            return await super()._negotiate()

    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "11111", "modelName": "F461"}
    )
    session = DelayedNegotiateSession(gateway=gateway, logger=MagicMock())
    loop = asyncio.get_running_loop()

    async def peer_legacy_refuse(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, ACK + NONCE)
        client_reply = await reader.recv_frame()
        assert client_reply == f"*#{session._get_own_password('22222', '123456789')}##"
        await loop.sock_sendall(peer, NACK)

    async with stream_pair() as pair:
        open_connection = AsyncMock(return_value=pair[:2])
        with patch(OPEN, new=open_connection):
            peer_task = asyncio.create_task(peer_legacy_refuse(pair[2]))
            connect_task = asyncio.create_task(session.connect())
            await in_subclass_wait.wait()
            # Mutate password before _negotiate_exchange() starts.
            gateway.password = "22222"
            release_subclass.set()
            res = await connect_task
            await peer_task
            assert res == {"Success": False, "Message": "password_error"}
            assert session._refused_login_target == ("192.0.2.1", 20000, "22222")

            # Next send() with the same refused password "22222" must stay held.
            with pytest.raises(OWNAuthError) as exc_info:
                await session.send("*1*1*05##", raise_on_error=True)
            assert exc_info.value.reason == "password_error"
            assert open_connection.await_count == 1


@pytest.mark.asyncio
async def test_host_mutation_during_open_connection_attributes_refusal_to_dialed_host() -> None:
    """Mutating ``gateway.address`` / ``port`` while ``open_connection()`` is in flight
    must record the dialed ``(host, port)`` on refusal, not the newly mutated endpoint.
    """
    session = make_session()
    gateway = session.gateway
    assert gateway is not None
    dialed: list[tuple[object, object]] = []

    async def fake_open(host: object, port: object) -> tuple[MagicMock, MagicMock]:
        dialed.append((host, port))
        # Mutate gateway endpoint while TCP connect is in flight.
        gateway.address = "192.0.2.9"
        gateway.port = 20001
        writer = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    negotiate = AsyncMock(return_value={"Success": False, "Message": "password_error"})
    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=negotiate),
    ):
        res = await session.connect()
        assert res == {"Success": False, "Message": "password_error"}
        assert dialed == [("192.0.2.1", 20000)]
        assert session._refused_login_target == ("192.0.2.1", 20000, "madeup1")
        assert session._refused_login_target != session._login_target()


@pytest.mark.asyncio
async def test_overlapping_connect_refcounts_negotiating_and_isolates_targets() -> None:
    """Overlapping ``connect()`` calls keep ``_negotiating`` True until every in-flight
    handshake exits and keep each attempt's target isolated in its own task-local cell.
    """
    session = make_session()
    gateway = session.gateway
    assert gateway is not None
    gateway.address = "192.0.2.1"
    gateway.password = "pw-1"

    c1_in_neg = asyncio.Event()
    release_c1_neg = asyncio.Event()
    c2_in_neg = asyncio.Event()
    release_c2_neg = asyncio.Event()
    writers: list[MagicMock] = []
    open_calls = 0

    async def fake_open(host: object, _port: object) -> tuple[MagicMock, MagicMock]:
        nonlocal open_calls
        open_calls += 1
        writer = MagicMock()
        writer.write = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        writers.append(writer)
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        if open_calls == 1:
            assert host == "192.0.2.1"
        else:
            assert host == "192.0.2.2"
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        call = neg_calls
        if call == 1:
            c1_in_neg.set()
            await release_c1_neg.wait()
            return {"Success": True, "Message": None}
        c2_in_neg.set()
        await release_c2_neg.wait()
        return {"Success": False, "Message": "password_error"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        c1_task = asyncio.create_task(session.connect())
        await c1_in_neg.wait()
        assert session._negotiating is True
        assert session._negotiating_count == 1

        # Start c2 for a different host/password while c1 is still mid-negotiation.
        gateway.address = "192.0.2.2"
        gateway.password = "pw-2"
        c2_task = asyncio.create_task(session.connect())
        await c2_in_neg.wait()
        assert session._negotiating_count == 2

        # Mutate password to a third value and let superseded c1 exit first while c2 is negotiating.
        gateway.password = "pw-3"
        release_c1_neg.set()
        c1_res = await c1_task
        assert c1_res == {"Success": False, "Message": "connection_closed"}
        assert session._negotiating is True
        assert session._negotiating_count == 1

        # Concurrent send() must still see c2's unnegotiated socket and fail fast without writing.
        with pytest.raises(OWNConnectionError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "connection_unavailable"
        for writer in writers:
            writer.write.assert_not_called()

        # Now let c2 fail fatally: its refusal target must be c2's exact ("192.0.2.2", 20000, "pw-2").
        release_c2_neg.set()
        c2_res = await c2_task
        assert c2_res == {"Success": False, "Message": "password_error"}
        assert session._negotiating is False
        assert session._negotiating_count == 0
        assert session._refused_login_target == ("192.0.2.2", 20000, "pw-2")


@pytest.mark.asyncio
async def test_test_connection_sets_negotiating_while_handshaking() -> None:
    """``test_connection()`` tracks ``_negotiating`` around ``_negotiate()`` so a
    concurrent ``send()`` cannot write onto its socket, and decrements in ``finally:``.
    """
    session = make_session()
    in_neg = asyncio.Event()
    release_neg = asyncio.Event()
    writer = MagicMock()
    writer.write = MagicMock()
    writer.close = MagicMock()
    writer.is_closing = MagicMock(return_value=False)
    writer.wait_closed = AsyncMock()
    reader = MagicMock()
    reader.at_eof = MagicMock(return_value=False)

    async def fake_negotiate() -> dict[str, object]:
        in_neg.set()
        await release_neg.wait()
        raise ConnectionResetError("reset during test")

    with (
        patch(OPEN, new=AsyncMock(return_value=(reader, writer))),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        probe_task = asyncio.create_task(session.test_connection())
        await in_neg.wait()
        assert session._negotiating is True
        with pytest.raises(OWNConnectionError) as exc_info:
            await session.send("*1*1*05##", raise_on_error=True)
        assert exc_info.value.reason == "connection_unavailable"
        writer.write.assert_not_called()

        release_neg.set()
        res = await probe_task
        assert res == {"Success": False, "Message": "password_retry"}
        assert session._negotiating is False
        assert session._negotiating_count == 0


@pytest.mark.asyncio
async def test_post_connect_negotiating_guard_blocks_write_onto_newer_connect_socket() -> None:
    """If ``send()``'s ``connect()`` (seq 1) returns ``Success=True`` right after a newer
    concurrent ``connect()`` (seq 2) assigned unnegotiated streams and entered
    ``_negotiate()``, ``_locked_send()`` must fail fast with ``connection_unavailable``
    without writing onto or closing seq 2's negotiating socket.
    """
    session = make_session()
    seq1_in_neg = asyncio.Event()
    release_seq1 = asyncio.Event()
    seq2_in_neg = asyncio.Event()
    release_seq2 = asyncio.Event()
    writers: list[MagicMock] = []
    open_calls = 0

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        nonlocal open_calls
        open_calls += 1
        writer = MagicMock()
        writer.write = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        writers.append(writer)
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls == 1:
            seq1_in_neg.set()
            await release_seq1.wait()
            return {"Success": True, "Message": None}
        seq2_in_neg.set()
        await release_seq2.wait()
        return {"Success": True, "Message": None}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        send_task = asyncio.create_task(
            session.send("*1*1*05##", raise_on_error=True)
        )
        await seq1_in_neg.wait()

        # Newer explicit connect() (seq 2) replaces streams and enters _negotiate().
        seq2_task = asyncio.create_task(session.connect())
        await seq2_in_neg.wait()
        assert session._connect_seq == 2
        assert session._negotiating_count == 2

        # Now send()'s own connect() (seq 1) finishes with Success=True while seq 2 is
        # still mid-negotiation on writers[1].
        release_seq1.set()
        with pytest.raises(OWNConnectionError) as exc_info:
            await send_task
        assert exc_info.value.reason == "connection_unavailable"
        writers[1].write.assert_not_called()
        writers[1].close.assert_not_called()
        assert session._negotiating is True

        release_seq2.set()
        seq2_res = await seq2_task
        assert seq2_res == {"Success": True, "Message": None}
        assert session._negotiating is False
        await session.close()


@pytest.mark.asyncio
async def test_send_cancelled_mid_real_hmac_negotiation_closes_unnegotiated_socket() -> None:
    """Cancelling ``send()`` while its internal ``connect()`` is mid-HMAC-handshake must
    close and clear the unnegotiated socket so the next ``send()`` opens a fresh
    authenticated session instead of writing onto the half-open socket or reading the
    buffered ``*#*1##`` challenge preamble as a false command ACK.
    """
    session = make_session()
    gateway = session.gateway
    assert gateway is not None
    gateway.password = "valid-hmac-pw"
    nonce_a = "2468013579246801357924680135792468013579"
    loop = asyncio.get_running_loop()
    challenge_queued = asyncio.Event()

    async def peer_aborted_handshake(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, b"*#*1##*98*2##")
        challenge_queued.set()
        # Session must close this unnegotiated socket without sending any command bytes.
        leftover = await loop.sock_recv(peer, 1024)
        assert leftover in (b"", b"*#*1##")

    async def peer_fresh_session(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, b"*#*1##*98*2##")
        assert await reader.recv_frame() == "*#*1##"
        await loop.sock_sendall(peer, f"*#{nonce_a}##".encode())
        client_auth = await reader.recv_frame()
        rb, client_digest = client_auth.strip("*#").split("*")
        assert client_digest == session._encode_hmac_password(
            "sha256", "valid-hmac-pw", nonce_a, rb
        )
        server_hmac = session._decode_hmac_response(
            "sha256", "valid-hmac-pw", nonce_a, rb
        )
        await loop.sock_sendall(peer, f"*#{server_hmac}##".encode())
        assert await reader.recv_frame() == "*#*1##"
        assert await reader.recv_frame() == "*#13**15##"
        await loop.sock_sendall(peer, MODEL_REPLY + ACK)

    # Pause _read_frame on the second signaling read so *#*1##*98*2## sits buffered
    # when cancellation strikes.
    orig_read_frame = session._read_frame
    read_calls = 0
    paused_in_negotiate = asyncio.Event()

    async def controlled_read_frame(timeout: float | None = None) -> str:
        nonlocal read_calls
        read_calls += 1
        if read_calls == 1:
            await challenge_queued.wait()
            paused_in_negotiate.set()
            await asyncio.Event().wait()
        return await orig_read_frame(timeout)

    async with stream_pair() as first, stream_pair() as second:
        open_connection = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_connection):
            peer1 = asyncio.create_task(peer_aborted_handshake(first[2]))
            with patch.object(session, "_read_frame", side_effect=controlled_read_frame):
                send_task = asyncio.create_task(
                    session.send("*#13**15##", is_status_request=True)
                )
                await paused_in_negotiate.wait()
                assert session.is_open is True
                assert session._negotiating is True

                send_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await send_task

            await peer1
            assert session.is_open is False
            assert session._negotiating is False
            assert session._negotiating_count == 0

            # Subsequent send() must reconnect cleanly and authenticate on second socket.
            peer2 = asyncio.create_task(peer_fresh_session(second[2]))
            reply = await session.send("*#13**15##", is_status_request=True)
            await peer2
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]
            assert open_connection.await_count == 2
            await session.close()


@pytest.mark.asyncio
async def test_connect_non_oserror_exception_in_negotiate_cleans_up_streams() -> None:
    """A non-``OSError`` exception raised by a subclass ``_negotiate()`` override (such as
    a pool shutdown abort) must close and clear the unnegotiated streams before propagating.
    """

    class _PoolAbortedError(Exception):
        """Sentinel non-OSError subclass abort."""

    session = make_session()
    writer = MagicMock()
    writer.close = MagicMock()
    writer.is_closing = MagicMock(return_value=False)
    writer.wait_closed = AsyncMock()
    reader = MagicMock()
    reader.at_eof = MagicMock(return_value=False)

    with (
        patch(OPEN, new=AsyncMock(return_value=(reader, writer))),
        patch.object(
            session, "_negotiate", new=AsyncMock(side_effect=_PoolAbortedError("stopped"))
        ),
    ):
        with pytest.raises(_PoolAbortedError):
            await session.connect()

    writer.close.assert_called_once()
    writer.wait_closed.assert_awaited_once()
    assert session.is_open is False
    assert session._negotiating is False
    assert session._negotiating_count == 0


@pytest.mark.asyncio
async def test_cancelled_older_connect_closes_own_writer_without_clobbering_newer_connect() -> None:
    """When overlapping ``connect()`` calls are in ``_negotiate()`` and the older call is
    cancelled after the newer call already replaced ``_stream_writer``, the older call
    closes only its own writer and leaves the newer call's streams and negotiation intact.
    """
    session = make_session()
    c1_in_neg = asyncio.Event()
    c2_in_neg = asyncio.Event()
    release_c2 = asyncio.Event()
    writers: list[MagicMock] = []
    readers: list[MagicMock] = []

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        writer = MagicMock()
        writer.write = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        writers.append(writer)
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        readers.append(reader)
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls == 1:
            c1_in_neg.set()
            await asyncio.Event().wait()
        c2_in_neg.set()
        await release_c2.wait()
        return {"Success": True, "Message": None}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        c1_task = asyncio.create_task(session.connect())
        await c1_in_neg.wait()

        c2_task = asyncio.create_task(session.connect())
        await c2_in_neg.wait()
        assert session._stream_writer is writers[1]
        assert session._negotiating_count == 2

        c1_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await c1_task

        writers[0].close.assert_called_once()
        writers[0].wait_closed.assert_awaited_once()
        writers[1].close.assert_not_called()
        assert session._stream_reader is readers[1]
        assert session._stream_writer is writers[1]
        assert session._negotiating is True
        assert session._negotiating_count == 1

        release_c2.set()
        res = await c2_task
        assert res == {"Success": True, "Message": None}
        assert session.is_open is True
        assert session.is_connected is True
        assert session._negotiating is False
        await session.close()


@pytest.mark.asyncio
async def test_overlapping_connect_real_sockets_isolate_negotiation_streams() -> None:
    """Overlapping ``connect()`` calls running real ``_negotiate_exchange()`` handshakes
    must each read and write their own socketpair without raising ``RuntimeError`` on
    ``StreamReader.readuntil()``, and the superseded call must close its own socket.
    """
    session = numeric_session()
    loop = asyncio.get_running_loop()
    c1_waiting_nonce = asyncio.Event()
    release_c1_peer = asyncio.Event()

    async def peer_first(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        c1_waiting_nonce.set()
        await release_c1_peer.wait()
        await loop.sock_sendall(peer, LOGIN_ACCEPTED_THEN_REPLY)

    async def peer_second(peer: socket.socket) -> None:
        reader = _PeerFrameReader(peer)
        assert await reader.recv_frame() == "*99*0##"
        await loop.sock_sendall(peer, LOGIN_ACCEPTED_THEN_REPLY)

    async with stream_pair() as first, stream_pair() as second:
        open_connection = AsyncMock(side_effect=[first[:2], second[:2]])
        with patch(OPEN, new=open_connection):
            p1 = asyncio.create_task(peer_first(first[2]))
            c1 = asyncio.create_task(session.connect())
            await c1_waiting_nonce.wait()

            # Start overlapping c2 on real socketpair while c1 is blocked in readuntil().
            p2 = asyncio.create_task(peer_second(second[2]))
            c2 = asyncio.create_task(session.connect())
            c2_res = await c2
            await p2
            assert c2_res == {"Success": True, "Message": None}
            assert session._stream_writer is second[1]
            assert session.is_connected is True
            assert session.is_open is True

            # Live c2 socket must accept send() even while superseded c1 is still mid-negotiation.
            reply_while_c1_open = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(reply_while_c1_open, list)
            assert [str(m) for m in reply_while_c1_open] == [MODEL_REPLY.decode()]

            # Release c1: it completes its own handshake on socket 1 without colliding
            # with socket 2, closes its superseded writer, and leaves socket 2 live.
            release_c1_peer.set()
            c1_res = await c1
            await p1
            assert c1_res == {"Success": False, "Message": "connection_closed"}
            assert first[1].is_closing() is True
            assert session._stream_writer is second[1]
            assert session.is_open is True
            assert session.is_connected is True

            await loop.sock_sendall(second[2], MODEL_REPLY + ACK)
            reply = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]
            await session.close()


@pytest.mark.asyncio
async def test_overlapping_connect_reset_or_rejection_does_not_close_newer_live_socket() -> None:
    """When a superseded ``connect()`` fails via ``ConnectionResetError``, non-fatal
    rejection, or fatal rejection after a newer ``connect()`` succeeded, it must close
    only its own writer and never tear down or clobber the newer live session.
    """
    for failure_mode in ("reset", "non_fatal", "fatal"):
        session = make_session()
        session._connect_max_attempts_override = 1
        c1_in_neg = asyncio.Event()
        release_c1 = asyncio.Event()
        writers: list[MagicMock] = []
        open_calls = 0

        async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
            nonlocal open_calls
            open_calls += 1
            writer = MagicMock()
            writer.write = MagicMock()
            writer.close = MagicMock()
            writer.is_closing = MagicMock(return_value=False)
            writer.wait_closed = AsyncMock()
            writers.append(writer)
            reader = MagicMock()
            reader.at_eof = MagicMock(return_value=False)
            return reader, writer

        neg_calls = 0

        async def fake_negotiate() -> dict[str, object]:
            nonlocal neg_calls
            neg_calls += 1
            if neg_calls == 1:
                c1_in_neg.set()
                await release_c1.wait()
                if failure_mode == "reset":
                    raise ConnectionResetError("peer reset")
                if failure_mode == "non_fatal":
                    return {"Success": False, "Message": "negotiation_failed"}
                return {"Success": False, "Message": "password_error"}
            return {"Success": True, "Message": None}

        with (
            patch(OPEN, new=AsyncMock(side_effect=fake_open)),
            patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
        ):
            c1 = asyncio.create_task(session.connect())
            await c1_in_neg.wait()

            c2_res = await session.connect()
            assert c2_res == {"Success": True, "Message": None}
            assert session._stream_writer is writers[1]
            assert session.is_open is True
            assert session.is_connected is True

            release_c1.set()
            await c1

            writers[0].close.assert_called_once()
            writers[0].wait_closed.assert_awaited_once()
            writers[1].close.assert_not_called()
            assert session._stream_writer is writers[1]
            assert session.is_open is True
            assert session.is_connected is True
            assert session.last_error is None
            await session.close()


@pytest.mark.asyncio
async def test_stale_connect_success_after_newer_fatal_refusal_stays_disconnected() -> None:
    """When an older ``connect()`` finishes with ``Success=True`` after a newer
    ``connect()`` failed fatally, the stale call must close its own socket and leave
    ``is_connected == False``, ``is_open == False``, and ``last_error`` intact.
    """
    session = make_session()
    c1_in_neg = asyncio.Event()
    release_c1 = asyncio.Event()
    writers: list[MagicMock] = []

    async def fake_open(*_args: object, **_kwargs: object) -> tuple[MagicMock, MagicMock]:
        writer = MagicMock()
        writer.close = MagicMock()
        writer.is_closing = MagicMock(return_value=False)
        writer.wait_closed = AsyncMock()
        writers.append(writer)
        reader = MagicMock()
        reader.at_eof = MagicMock(return_value=False)
        return reader, writer

    neg_calls = 0

    async def fake_negotiate() -> dict[str, object]:
        nonlocal neg_calls
        neg_calls += 1
        if neg_calls == 1:
            c1_in_neg.set()
            await release_c1.wait()
            return {"Success": True, "Message": None}
        return {"Success": False, "Message": "password_error"}

    with (
        patch(OPEN, new=AsyncMock(side_effect=fake_open)),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        c1 = asyncio.create_task(session.connect())
        await c1_in_neg.wait()

        c2_res = await session.connect()
        assert c2_res == {"Success": False, "Message": "password_error"}
        assert session.is_connected is False
        assert session.is_open is False
        assert isinstance(session.last_error, OWNAuthError)

        release_c1.set()
        c1_res = await c1
        assert c1_res == {"Success": False, "Message": "connection_closed"}
        writers[0].close.assert_called_once()
        writers[0].wait_closed.assert_awaited_once()
        assert session.is_open is False
        assert session.is_connected is False
        assert isinstance(session.last_error, OWNAuthError)


@pytest.mark.asyncio
async def test_test_connection_on_connected_session_preserves_live_socket_and_state() -> None:
    """Calling ``test_connection()`` on an already-connected session must use its own
    local streams, close only its probe socket, and leave the live socket and
    ``is_connected`` state untouched.
    """
    transitions: list[bool] = []
    gateway = OWNGateway(
        {"address": "192.0.2.1", "port": 20000, "password": "12345", "modelName": "F454"}
    )
    session = OWNCommandSession(
        gateway=gateway,
        logger=MagicMock(),
        on_state_change=transitions.append,
    )

    async with stream_pair() as live, stream_pair() as probe:
        live[2].sendall(LOGIN_ACCEPTED_THEN_REPLY)
        probe[2].sendall(LOGIN_REFUSED)
        with patch(OPEN, new=AsyncMock(side_effect=[live[:2], probe[:2]])):
            conn_res = await session.connect()
            assert conn_res == {"Success": True, "Message": None}
            assert transitions == [True]
            assert session._stream_writer is live[1]

            probe_res = await session.test_connection()
            assert probe_res == {"Success": False, "Message": "password_error"}
            assert probe[1].is_closing() is True
            assert live[1].is_closing() is False
            assert session._stream_writer is live[1]
            assert session.is_open is True
            assert session.is_connected is True
            assert transitions == [True]

            reply = await session.send("*#13**15##", is_status_request=True)
            assert isinstance(reply, list)
            assert [str(m) for m in reply] == [MODEL_REPLY.decode()]
            await session.close()


@pytest.mark.asyncio
async def test_connect_success_after_external_close_closes_own_writer_and_stays_disconnected() -> None:
    """If ``close()`` runs while ``connect()`` is awaiting ``_negotiate()``, a late
    ``Success=True`` return must close the attempt's socket and not flip ``is_connected``.
    """
    session = make_session()
    in_neg = asyncio.Event()
    release_neg = asyncio.Event()
    writer = MagicMock()
    writer.close = MagicMock()
    writer.is_closing = MagicMock(return_value=False)
    writer.wait_closed = AsyncMock()
    reader = MagicMock()
    reader.at_eof = MagicMock(return_value=False)

    async def fake_negotiate() -> dict[str, object]:
        in_neg.set()
        await release_neg.wait()
        return {"Success": True, "Message": None}

    with (
        patch(OPEN, new=AsyncMock(return_value=(reader, writer))),
        patch.object(session, "_negotiate", new=AsyncMock(side_effect=fake_negotiate)),
    ):
        connect_task = asyncio.create_task(session.connect())
        await in_neg.wait()
        await session.close()
        assert session.is_open is False
        assert session.is_connected is False

        release_neg.set()
        res = await connect_task
        assert res == {"Success": False, "Message": "connection_closed"}
        assert session.is_open is False
        assert session.is_connected is False
        assert writer.close.call_count >= 1

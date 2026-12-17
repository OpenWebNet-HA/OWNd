"""What a typed consumer of OWNd is allowed to write - checked by mypy, not run.

OWNd ships ``py.typed``, so its annotations are the contract MyHOME and
every other consumer type-check against. This module is the consumer's
side of that contract for the command session and transport abstractions:
each function below is a call MyHOME really makes, and ``mypy --strict``
over this file (see the ``quality`` job in CI, and
``tests/test_typing_consumer.py``) fails the build if a signature change
would reject it.

Keep it to public API and to calls that must keep working; a private
name here would pin an implementation detail.
"""
from __future__ import annotations

from OWNd.connection import OWNCommandSession, OWNGateway
from OWNd.exceptions import OWNNackError
from OWNd.message import (
    OWNAutomationCommand,
    OWNAutomationEvent,
    OWNCommand,
    OWNEnergyCommand,
    OWNGatewayCommand,
    OWNLightingCommand,
    OWNMessage,
    OWNSceneCommand,
    OWNSoundDiffusionCommand,
    is_who18_dimension_52_crash_form,
    is_who4_dimension_22_crash_form,
    who4_bt_termo_crash_reason,
)
from OWNd.profiles import Legrand3578Profile
from OWNd.transport import AsyncSerialTransport, AsyncTcpTransport, OWNTransport
from OWNd.transport.serial import SerialException, list_serial_ports


def frame_is_refused(frame: str, raw: bytes) -> bool:
    """A consumer may ask the destructive-frame guards itself before sending; all take str or bytes."""
    return (
        is_who4_dimension_22_crash_form(frame)
        or is_who18_dimension_52_crash_form(frame)
        or is_who18_dimension_52_crash_form(raw)
        or bool(who4_bt_termo_crash_reason(frame))
        or bool(who4_bt_termo_crash_reason(raw))
    )


async def send_raw_frame(session: OWNCommandSession) -> None:
    """A frame typed by the user, e.g. the ``myhome.send_message`` service."""
    await session.send("*1*1*11##")


async def send_built_command(session: OWNCommandSession) -> None:
    """A command from a builder - the common case in an integration."""
    await session.send(OWNLightingCommand.switch_on("11"))
    await session.send(OWNLightingCommand.status("11"), is_status_request=True)
    await session.send(OWNSceneCommand.start("1"))
    await session.send(OWNSceneCommand.status("1"), is_status_request=True)
    await session.send(OWNEnergyCommand.request_actuator_status("72#0"), is_status_request=True)
    await session.send(OWNEnergyCommand.enable_actuator("72#0"))
    await session.send(OWNEnergyCommand.force_actuator("72#0"))
    await session.send(OWNEnergyCommand.force_actuator("72#0", 15))
    await session.send(OWNEnergyCommand.end_force_actuator("72#0"))
    await session.send(OWNSoundDiffusionCommand.turn_off_area("6", 2))
    await session.send(OWNSoundDiffusionCommand.turn_off_area("3#1#1", 2, multimedia_type=4))


async def send_parsed_command(session: OWNCommandSession, frame: str) -> None:
    """A frame parsed first, so the caller can inspect it before sending."""
    command = OWNCommand.parse(frame)
    if command is not None:
        await session.send(command)


async def send_parsed_message(session: OWNCommandSession, frame: str) -> None:
    """Any parsed message, not only a command - ``OWNMessage.parse`` is the base parser."""
    message = OWNMessage.parse(frame)
    if message is not None:
        await session.send(message)


async def one_shot(gateway: OWNGateway) -> None:
    """The connect-send-close helper accepts the same two forms."""
    await OWNCommandSession.send_to_gateway("*1*0*11##", gateway)
    await OWNCommandSession.send_to_gateway(OWNLightingCommand.switch_off("11"), gateway)


async def send_via_transport(
    transport: OWNTransport,
    tcp_transport: AsyncTcpTransport,
    serial_transport: AsyncSerialTransport,
    frame: str,
) -> None:
    """Transport implementations accept both raw frame strings and OWNMessage instances."""
    await transport.send("*1*1*11##")
    await transport.send(OWNLightingCommand.switch_on("11"))
    await tcp_transport.send(OWNLightingCommand.status("11"), is_status_request=True)
    await serial_transport.send(OWNSceneCommand.start("1"))
    parsed = OWNMessage.parse(frame)
    if parsed is not None:
        await transport.send(parsed)
    # Every transport takes the same keyword as OWNCommandSession.send.
    await transport.send("*1*1*11##", raise_on_error=True)
    await tcp_transport.send(OWNLightingCommand.switch_on("11"), raise_on_error=True)
    await serial_transport.send("*1*1*11##", is_status_request=False, raise_on_error=True)
    await transport.send("*1*1*11##", timeout=5.0)
    await tcp_transport.send("*1*1*11##", timeout=5.0)
    await serial_transport.send("*1*1*11##", timeout=5.0)


async def zigbee_serial_contract() -> tuple[str | None, bool, tuple[int, int, int] | None]:
    """Consumer contract for BTicino 3578 / Legrand 088328 serial & ZigBee APIs."""
    profile = Legrand3578Profile()
    raw_frames: list[tuple[str, str]] = []
    serial_transport = AsyncSerialTransport(
        "/dev/ttyUSB0",
        gateway=profile,
        busy_retry=False,
        handshake=True,
        reconnect=True,
        on_state_change=lambda _connected: None,
        raw_frame_callback=lambda direction, raw: raw_frames.append((direction, raw)),
    )
    await serial_transport.connect(raise_on_error=True)
    await serial_transport.send(OWNGatewayCommand.keep_connect())
    await serial_transport.send(OWNGatewayCommand.scan_network())
    await serial_transport.send(OWNGatewayCommand.enable_supervisor())
    await serial_transport.send(OWNGatewayCommand.disable_supervisor())
    await serial_transport.send(OWNGatewayCommand.request_product_count())
    await serial_transport.send(OWNGatewayCommand.get_product_info(0), timeout=35.0)
    await serial_transport.send(
        OWNAutomationCommand.set_shutter_level("32818401#9", 50, gateway=profile)
    )
    await serial_transport.send(
        OWNAutomationCommand.set_shutter_level("32818401#9", 50, zigbee=True)
    )
    parsed = OWNMessage.parse("*1*1*12345601#9##", gateway=profile)
    is_zb = parsed.is_zigbee if parsed is not None else False
    zb_where = parsed.zigbee_where if parsed is not None else None
    err = serial_transport.last_error
    if isinstance(err, OWNNackError):
        _is_busy: bool = err.busy
        _ = _is_busy
    _ = (serial_transport.ieee_address, serial_transport.firmware_version)
    serial_transport.gateway = Legrand3578Profile("1.2.4")
    _gw = serial_transport.gateway
    _ = _gw
    try:
        _ports = list_serial_ports()
        _ = _ports
    except SerialException:
        pass
    return zb_where, is_zb, serial_transport.firmware_version_tuple


def shutter_diagnostics(event: OWNAutomationEvent) -> tuple[int | None, bool]:
    """Read the unadjusted level and whether the decoder corrected drift."""
    return event.raw_position, event.position_clamped

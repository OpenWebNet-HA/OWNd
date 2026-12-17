"""Unit tests for OWNd v2.1.0b4 additions (M1, L3, L5)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from packaging.version import Version
import pytest

import OWNd
from OWNd.message import OWNGatewayEvent, OWNMessage, OWNSoundDiffusionCommand
from OWNd.profiles import F454Profile, Legrand3578Profile
import OWNd.transport.serial as serial_mod
from OWNd.transport.serial import (
    AsyncSerialTransport,
    SerialException,
    list_serial_ports,
)


def test_version_at_least_210b4() -> None:
    """Verify OWNd.__version__ is at least 2.1.0b4 (now 2.1.0 GA)."""
    assert Version(OWNd.__version__) >= Version("2.1.0b4")


def test_serial_lazy_exports_and_gateway_property() -> None:
    """M1 + L3: lazy list_serial_ports, lazy SerialException, and AsyncSerialTransport.gateway."""
    import serialx

    assert SerialException is serialx.SerialException
    assert serial_mod.__getattr__("SerialException") is serialx.SerialException
    with pytest.raises(AttributeError, match="has no attribute"):
        serial_mod.__getattr__("NoSuchSerialSymbol")

    fake_port = MagicMock(device="/dev/ttyUSB0", description="BTicino 3578")
    with patch("serialx.list_serial_ports", return_value=[fake_port]) as spy:
        ports = list_serial_ports()
    assert ports == [fake_port]
    spy.assert_called_once_with()

    initial_profile = Legrand3578Profile("1.1.0")
    transport = AsyncSerialTransport(
        "/dev/ttyUSB0", gateway=initial_profile, handshake=False, reconnect=False
    )
    assert transport.gateway is initial_profile
    updated_profile = Legrand3578Profile("1.2.4")
    transport.gateway = updated_profile
    assert transport.gateway is updated_profile
    assert transport._gateway is updated_profile


@pytest.mark.parametrize(
    ("frame", "expected_index", "expected_code"),
    [
        ("*#13**66*0*0##", 0, 0),
        ("*#13**66*7*0##", 7, 0),
        ("*#13**66*3*##", 3, None),
        ("*#13**66#2*0##", 2, 0),
        ("*#13**66#5*##", 5, None),
    ],
)
def test_dim66_empty_where_offline_replies(
    frame: str,
    expected_index: int,
    expected_code: int | None,
) -> None:
    """L3: Empty-WHERE and empty-trailing-token offline DIM 66 frames decode unreachable status."""
    for gw in (None, Legrand3578Profile(), F454Profile()):
        msg = OWNMessage.parse(frame, gateway=gw)
        assert isinstance(msg, OWNGatewayEvent), frame
        assert msg.is_valid is True
        assert msg.dimension == 66
        assert msg.zigbee_product_index == expected_index
        assert msg.zigbee_device_type_code == expected_code
        assert msg.is_zigbee_product_unreachable is True
        assert f"index {expected_index} is unreachable" in msg.human_readable_log


@pytest.mark.parametrize(
    "frame",
    [
        "*#13**66*0*256##",
        "*#13**66#2*256##",
        "*#13**66*0##",
        "*#13**66#0##",
        "*#13**66*abc*0##",
        "*#13**66#abc*0##",
        # Reject synthetic over-arity, mixed #param + *idx, multi-param, and non-ASCII digit shapes
        "*#13**66*3*256*0##",
        "*#13**66*3*256*##",
        "*#13**66#2*99*0##",
        "*#13**66#2*99*##",
        "*#13**66#2#3*0##",
        "*#13**66#2#3*##",
        "*#13**66*\u0660*0##",
        "*#13**66*\u0660*##",
        "*#13**66#\u0662*0##",
        "*#13**66#\u0662*##",
    ],
)
def test_dim66_empty_where_non_offline_shapes_not_marked_unreachable(frame: str) -> None:
    """Empty-WHERE non-offline or malformed-arity DIM 66 shapes never falsely claim unreachable status."""
    evt = OWNGatewayEvent(frame)
    assert evt.zigbee_product_index is None
    assert evt.zigbee_device_type_code is None
    assert evt.is_zigbee_product_unreachable is False


def test_who22_turn_off_area_builder_and_turn_off_atomic_compat() -> None:
    """L5: OWNSoundDiffusionCommand.turn_off_area emits *22*0#TYPE#AREA*WHERE## and keeps turn_off_atomic."""
    cmd_env = OWNSoundDiffusionCommand.turn_off_area("6", 2)
    assert isinstance(cmd_env, OWNSoundDiffusionCommand)
    assert str(cmd_env) == "*22*0#4#2*6##"
    assert cmd_env.is_valid is True
    assert "6 (output area 2)" in cmd_env.human_readable_log

    cmd_zero = OWNSoundDiffusionCommand.turn_off_area("3#1#1", 0, multimedia_type=4)
    assert str(cmd_zero) == "*22*0#4#0*3#1#1##"
    assert cmd_zero.is_valid is True

    cmd_nine = OWNSoundDiffusionCommand.turn_off_area("6", 9)
    assert str(cmd_nine) == "*22*0#4#9*6##"
    assert cmd_nine.is_valid is True

    cmd_str = OWNSoundDiffusionCommand.turn_off_area(6, "3", multimedia_type="4")
    assert str(cmd_str) == "*22*0#4#3*6##"

    # Backwards compatibility: turn_off_atomic unchanged
    cmd_atomic = OWNSoundDiffusionCommand.turn_off_atomic("3#7#5")
    assert str(cmd_atomic) == "*22*0#4#0*3#7#5##"

    for bad_area in (-1, 10, "10", True, False, None, 1.5):
        with pytest.raises(ValueError, match="output area must be non-negative"):
            OWNSoundDiffusionCommand.turn_off_area("6", bad_area)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="multimedia_type must be non-negative"):
        OWNSoundDiffusionCommand.turn_off_area("6", 2, multimedia_type=-1)
    with pytest.raises(ValueError):
        OWNSoundDiffusionCommand.turn_off_area("", 2)


def test_who22_area_single_digit_and_bool_guards() -> None:
    """WHO 22 power/routing arguments reject bool, non-int/str, and multi-digit area values (> 9)."""
    assert str(OWNSoundDiffusionCommand.turn_on_with_source("3#1#1", 1)) == "*22*1#4#1*3#1#1##"
    assert str(OWNSoundDiffusionCommand.turn_on_with_source("3#1#1", 9)) == "*22*1#4#9*3#1#1##"
    assert (
        str(OWNSoundDiffusionCommand.turn_on_with_source("3#1#1", "9", multimedia_type="4"))
        == "*22*1#4#9*3#1#1##"
    )
    assert (
        str(OWNSoundDiffusionCommand.turn_off_atomic("3#7#5", multimedia_type="4"))
        == "*22*0#4#0*3#7#5##"
    )
    for bad_on_area in (0, -1, 10, "10", True, False, None, 2.5):
        with pytest.raises(ValueError, match="output area must be positive"):
            OWNSoundDiffusionCommand.turn_on_with_source("3#1#1", bad_on_area)  # type: ignore[arg-type]

    assert str(OWNSoundDiffusionCommand.route_source("3#1#1", 2, matrix_area=0)) == "*22*35#4#0#2*3#1#1##"
    assert str(OWNSoundDiffusionCommand.route_source("3#1#1", 2, matrix_area=9)) == "*22*35#4#9#2*3#1#1##"
    assert (
        str(OWNSoundDiffusionCommand.route_source("3#1#1", "2", matrix_area="9", multimedia_type="4"))
        == "*22*35#4#9#2*3#1#1##"
    )
    for bad_matrix_area in (-1, 10, "10", True, False, None, 2.5):
        with pytest.raises(ValueError, match="matrix_area must be non-negative"):
            OWNSoundDiffusionCommand.route_source("3#1#1", 2, matrix_area=bad_matrix_area)  # type: ignore[arg-type]

    for bad_int in (True, False, None, 1.5):
        with pytest.raises(ValueError, match="multimedia_type must be an integer"):
            OWNSoundDiffusionCommand.turn_on_with_source(
                "3#1#1", 1, multimedia_type=bad_int  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="multimedia_type must be an integer"):
            OWNSoundDiffusionCommand.turn_off_atomic(
                "3#1#1", multimedia_type=bad_int  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="multimedia_type must be an integer"):
            OWNSoundDiffusionCommand.turn_off_area(
                "6", 2, multimedia_type=bad_int  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="multimedia_type must be an integer"):
            OWNSoundDiffusionCommand.route_source(
                "3#1#1", 2, matrix_area=1, multimedia_type=bad_int  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="source must be an integer"):
            OWNSoundDiffusionCommand.route_source("3#1#1", bad_int)  # type: ignore[arg-type]

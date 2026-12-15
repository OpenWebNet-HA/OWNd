"""Tests for WHO 18 Energy Management actuators (F522 / F523).

Covers Dimension 71 actuator status parsing, WHAT 71 / 73 / 73#<T> / 74
commands and event echoes, canonical 7N#0 (N = 1..63) WHERE validation, and
real-hardware frames captured from MyHomeServer1 fw 2.87.13 + F521 + F523
(OpenWebNet-HA/MyHOME #466 and #1097).
"""

from __future__ import annotations

import pytest

from OWNd.message import (
    ACTUATOR_ADVANCED_MODES,
    ACTUATOR_DIM_STATUS,
    ACTUATOR_ENABLE,
    ACTUATOR_END_FORCE,
    ACTUATOR_FORCE,
    ACTUATOR_WHATS,
    MESSAGE_TYPE_ACTIVE_POWER,
    MESSAGE_TYPE_ACTUATOR_COMMAND,
    MESSAGE_TYPE_ACTUATOR_STATUS,
    OWNCommand,
    OWNEnergyCommand,
    OWNEnergyEvent,
    OWNEvent,
    OWNMessage,
)


def test_actuator_constants_exported() -> None:
    """Public WHO 18 actuator constants are exported with documented values."""
    assert ACTUATOR_ENABLE == 71
    assert ACTUATOR_FORCE == 73
    assert ACTUATOR_END_FORCE == 74
    assert ACTUATOR_DIM_STATUS == 71
    assert ACTUATOR_WHATS == frozenset({71, 73, 74})
    assert ACTUATOR_ADVANCED_MODES == {0: "basic", 1: "advanced", 2: "basic"}


@pytest.mark.parametrize(
    (
        "frame",
        "expected_target",
        "disabled",
        "forced",
        "below_threshold",
        "protection",
        "local_phase",
        "advanced_raw",
        "is_advanced",
        "advanced_name",
        "log_expected",
    ),
    [
        # Real F523 hardware frames from MyHOME#466 / #1097 (MyHomeServer1 2.87.13)
        (
            "*#18*71#0*71*1*0*0*0*0*0##",
            "71#0",
            True,
            False,
            False,
            False,
            False,
            0,
            False,
            "basic",
            "Actuator 71#0 status: disabled, not forced.",
        ),
        (
            "*#18*72#0*71*1*0*0*0*0*0##",
            "72#0",
            True,
            False,
            False,
            False,
            False,
            0,
            False,
            "basic",
            "Actuator 72#0 status: disabled, not forced.",
        ),
        (
            "*#18*72#0*71*0*1*0*0*0*0##",
            "72#0",
            False,
            True,
            False,
            False,
            False,
            0,
            False,
            "basic",
            "Actuator 72#0 status: enabled, forced.",
        ),
        (
            "*#18*72#0*71*0*0*0*0*0*0##",
            "72#0",
            False,
            False,
            False,
            False,
            False,
            0,
            False,
            "basic",
            "Actuator 72#0 status: enabled, not forced.",
        ),
        # Firmware oracle L4686SDK / bt_supervisione b0=0xAC -> 1*0*1*0*1*1
        (
            "*#18*72#0*71*1*0*1*0*1*1##",
            "72#0",
            True,
            False,
            True,
            False,
            True,
            1,
            True,
            "advanced",
            "Actuator 72#0 status: disabled, not forced.",
        ),
        # All 6 flags set (advanced = 1 -> advanced)
        (
            "*#18*763#0*71*1*1*1*1*1*1##",
            "763#0",
            True,
            True,
            True,
            True,
            True,
            1,
            True,
            "advanced",
            "Actuator 763#0 status: disabled, forced.",
        ),
        # WHO_18.pdf documented advanced = 2 (Basic)
        (
            "*#18*75#0*71*0*0*1*1*0*2##",
            "75#0",
            False,
            False,
            True,
            True,
            False,
            2,
            False,
            "basic",
            "Actuator 75#0 status: enabled, not forced.",
        ),
        # Unknown advanced value preserved raw without crashing
        (
            "*#18*73#0*71*0*0*0*0*0*9##",
            "73#0",
            False,
            False,
            False,
            False,
            False,
            9,
            None,
            None,
            "Actuator 73#0 status: enabled, not forced.",
        ),
    ],
)
def test_dimension_71_actuator_status_parsing(
    frame: str,
    expected_target: str,
    disabled: bool,
    forced: bool,
    below_threshold: bool,
    protection: bool,
    local_phase: bool,
    advanced_raw: int,
    is_advanced: bool | None,
    advanced_name: str | None,
    log_expected: str,
) -> None:
    """Dimension 71 replies decode all 6 positional fields accurately."""
    event = OWNMessage.parse(frame)
    assert isinstance(event, OWNEnergyEvent)
    assert event.who == 18
    assert event.dimension == ACTUATOR_DIM_STATUS
    assert event.is_actuator is True
    assert event.target_address == expected_target
    assert event.message_type == MESSAGE_TYPE_ACTUATOR_STATUS
    assert event.is_disabled is disabled
    assert event.is_forced is forced
    assert event.is_below_threshold is below_threshold
    assert event.is_in_protection is protection
    assert event.is_local_phase_disabled is local_phase
    assert event.advanced_mode == advanced_raw
    assert event.is_advanced is is_advanced
    assert event.advanced_mode_name == advanced_name
    assert event.actuator_status == {
        "disabled": disabled,
        "forcing": forced,
        "below_threshold": below_threshold,
        "protection": protection,
        "local_phase_disabled": local_phase,
        "advanced_mode": advanced_raw,
        "advanced_mode_name": advanced_name,
    }
    assert event.actuator_action is None
    assert event.force_duration_tens is None
    assert event.force_duration_minutes is None
    assert event.human_readable_log == log_expected
    assert str(event) == frame


@pytest.mark.parametrize(
    "frame",
    [
        "*#18*72#0*71*1*0*0##",
        "*#18*72#0*71*1**0*0*0*0##",
        "*#18*72#0*71******##",
        "*#18*72#0*71*2*3*4*5*6*0##",
        "*#18*72#0*71*2*0*0*0*0*0##",
        "*#18*72#0*71*0*2*0*0*0*0##",
        "*#18*72#0*71*0*0*2*0*0*0##",
        "*#18*72#0*71*0*0*0*2*0*0##",
        "*#18*72#0*71*0*0*0*0*2*0##",
        "*#18*72#0*71*\u0661*0*0*0*0*0##",
        "*#18*72#0*71#1*1*0*0*0*0*0##",
    ],
)
def test_dimension_71_invalid_or_truncated_values_ignored_gracefully(frame: str) -> None:
    """Truncated, non-binary, non-ASCII, or parameterized Dimension 71 frames are ignored."""
    event = OWNEvent.parse(frame)
    assert isinstance(event, OWNEnergyEvent)
    assert event.message_type is None
    assert event.is_disabled is None
    assert event.is_forced is None
    assert event.is_below_threshold is None
    assert event.is_in_protection is None
    assert event.is_local_phase_disabled is None
    assert event.advanced_mode is None
    assert event.is_advanced is None
    assert event.advanced_mode_name is None
    assert event.actuator_status == {}


@pytest.mark.parametrize(
    "frame",
    [
        "*#18*51*71*1*0*0*0*0*0##",
        "*#18*11*71*1*0*0*0*0*0##",
        "*18*71*51##",
        "*18*73*51##",
        "*18*73#15*51##",
        "*18*74*11##",
    ],
)
def test_non_actuator_where_family_not_decoded_as_actuator_event(frame: str) -> None:
    """WHO 18 meter (5N) and Stop&Go (1N) addresses are never decoded as actuator events."""
    event = OWNMessage.parse(frame)
    assert isinstance(event, OWNEnergyEvent)
    assert event.is_actuator is False
    assert event.message_type is None
    assert event.is_disabled is None
    assert event.actuator_status == {}
    assert event.actuator_action is None
    assert event.force_duration_tens is None
    assert event.force_duration_minutes is None
    assert event.human_readable_log == frame


def test_non_actuator_energy_event_leaves_actuator_fields_none() -> None:
    """Standard WHO 18 power telemetry leaves all actuator properties at defaults."""
    event = OWNMessage.parse("*#18*51*113*572##")
    assert isinstance(event, OWNEnergyEvent)
    assert event.message_type == MESSAGE_TYPE_ACTIVE_POWER
    assert event.is_disabled is None
    assert event.is_forced is None
    assert event.is_below_threshold is None
    assert event.is_in_protection is None
    assert event.is_local_phase_disabled is None
    assert event.advanced_mode is None
    assert event.is_advanced is None
    assert event.advanced_mode_name is None
    assert event.actuator_status == {}
    assert event.actuator_action is None
    assert event.force_duration_tens is None
    assert event.force_duration_minutes is None


@pytest.mark.parametrize(
    ("frame", "expected_action", "expected_tens", "expected_minutes", "expected_log"),
    [
        (
            "*18*71*71##",
            ACTUATOR_ENABLE,
            None,
            None,
            "Actuator 71 enable command.",
        ),
        (
            "*18*71*72#0##",
            ACTUATOR_ENABLE,
            None,
            None,
            "Actuator 72#0 enable command.",
        ),
        (
            "*18*71*77#0##",
            ACTUATOR_ENABLE,
            None,
            None,
            "Actuator 77#0 enable command.",
        ),
        (
            "*18*73*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (default duration).",
        ),
        (
            "*18*73#15*72#0##",
            ACTUATOR_FORCE,
            15,
            150,
            "Actuator 72#0 force command for 150 minutes.",
        ),
        # F455 echo for SCS 0xFF (default duration sentinel)
        (
            "*18*73#255*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (default duration).",
        ),
        # F455 echo for SCS 0x00 (end-force sentinel)
        (
            "*18*73#0*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (73#0).",
        ),
        # Linux bt_supervisione 2-param FD=0x70 TD=0x02 frames
        (
            "*18*73#0#0*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (73#0#0).",
        ),
        (
            "*18*73#1#15*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (73#1#15).",
        ),
        # Out-of-range and non-ASCII duration parameters leave duration None
        (
            "*18*73#999*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (73#999).",
        ),
        (
            "*18*73#\u0661*72#0##",
            ACTUATOR_FORCE,
            None,
            None,
            "Actuator 72#0 force command (73#\u0661).",
        ),
        (
            "*18*74*72#0##",
            ACTUATOR_END_FORCE,
            None,
            None,
            "Actuator 72#0 end force command.",
        ),
    ],
)
def test_actuator_command_event_echo_parsing(
    frame: str,
    expected_action: int,
    expected_tens: int | None,
    expected_minutes: int | None,
    expected_log: str,
) -> None:
    """Echoed actuator command frames (e.g. F455 event session) parse cleanly."""
    event = OWNMessage.parse(frame)
    assert isinstance(event, OWNEnergyEvent)
    assert event.who == 18
    assert event.is_actuator is True
    assert event.message_type == MESSAGE_TYPE_ACTUATOR_COMMAND
    assert event.actuator_action == expected_action
    assert event.force_duration_tens == expected_tens
    assert event.force_duration_minutes == expected_minutes
    assert event.human_readable_log == expected_log
    assert str(event) == frame


def test_unrecognized_who18_what_event_falls_through() -> None:
    """Non-actuator WHO 18 WHAT frames stay unrecognized without crashing."""
    event = OWNEvent.parse("*18*99*72#0##")
    assert isinstance(event, OWNEnergyEvent)
    assert event.message_type is None
    assert event.actuator_action is None


@pytest.mark.parametrize("where_in", ["72", 72, "72#0", " 72#0 "])
def test_request_actuator_status_builder_and_parse(where_in: str | int) -> None:
    """request_actuator_status normalizes 7N / 7N#0 and round-trips via OWNMessage.parse."""
    cmd = OWNEnergyCommand.request_actuator_status(where_in)
    assert isinstance(cmd, OWNEnergyCommand)
    assert str(cmd) == "*#18*72#0*71##"
    assert cmd.is_dimension_query is True
    assert cmd.dimension == ACTUATOR_DIM_STATUS
    assert cmd.where == "72"
    assert cmd.target_address == "72#0"
    assert cmd.force_duration_tens is None
    assert cmd.force_duration_minutes is None
    assert cmd.human_readable_log == "Requesting actuator status from 72#0."

    reparsed = OWNMessage.parse(str(cmd))
    assert isinstance(reparsed, OWNEnergyCommand)
    assert str(reparsed) == "*#18*72#0*71##"
    assert reparsed.human_readable_log == "Requesting actuator status from 72#0."


@pytest.mark.parametrize(
    ("where_in", "expected_target"),
    [
        ("71", "71#0"),
        (71, "71#0"),
        ("71#0", "71#0"),
        ("77", "77#0"),
        ("763", "763#0"),
        (763, "763#0"),
        ("763#0", "763#0"),
    ],
)
def test_enable_and_end_force_builders(where_in: str | int, expected_target: str) -> None:
    """enable_actuator and end_force_actuator normalize N=1..63 to 7N#0 and round-trip."""
    enable = OWNEnergyCommand.enable_actuator(where_in)
    assert str(enable) == f"*18*71*{expected_target}##"
    assert enable.target_address == expected_target
    assert enable.force_duration_tens is None
    assert enable.force_duration_minutes is None
    assert enable.human_readable_log == f"Enabling actuator {expected_target}."

    parsed_enable = OWNCommand.parse(str(enable))
    assert isinstance(parsed_enable, OWNEnergyCommand)
    assert parsed_enable.human_readable_log == f"Enabling actuator {expected_target}."

    end_force = OWNEnergyCommand.end_force_actuator(where_in)
    assert str(end_force) == f"*18*74*{expected_target}##"
    assert end_force.target_address == expected_target
    assert end_force.human_readable_log == f"Ending force on actuator {expected_target}."

    parsed_end = OWNCommand.parse(str(end_force))
    assert isinstance(parsed_end, OWNEnergyCommand)
    assert parsed_end.human_readable_log == f"Ending force on actuator {expected_target}."


def test_force_actuator_default_and_timed_builders() -> None:
    """force_actuator emits bare WHAT 73 for default duration and 73#T for 1..254."""
    default_cmd = OWNEnergyCommand.force_actuator("72")
    assert str(default_cmd) == "*18*73*72#0##"
    assert default_cmd.target_address == "72#0"
    assert default_cmd.force_duration_tens is None
    assert default_cmd.force_duration_minutes is None
    assert default_cmd.human_readable_log == "Forcing actuator 72#0 for default duration."

    parsed_default = OWNCommand.parse(str(default_cmd))
    assert isinstance(parsed_default, OWNEnergyCommand)
    assert parsed_default.force_duration_tens is None
    assert parsed_default.human_readable_log == "Forcing actuator 72#0 for default duration."

    for tens in (1, 15, 254):
        timed_cmd = OWNEnergyCommand.force_actuator("72#0", tens)
        assert str(timed_cmd) == f"*18*73#{tens}*72#0##"
        assert timed_cmd.target_address == "72#0"
        assert timed_cmd.force_duration_tens == tens
        assert timed_cmd.force_duration_minutes == tens * 10
        assert (
            timed_cmd.human_readable_log
            == f"Forcing actuator 72#0 for {tens * 10} minutes."
        )

        parsed_timed = OWNCommand.parse(str(timed_cmd))
        assert isinstance(parsed_timed, OWNEnergyCommand)
        assert parsed_timed.force_duration_tens == tens
        assert parsed_timed.force_duration_minutes == tens * 10


@pytest.mark.parametrize(
    ("frame", "expected_params", "expected_log"),
    [
        (
            "*18*73#255*72#0##",
            ["255"],
            "Forcing actuator 72#0 for default duration.",
        ),
        (
            "*18*73#0*72#0##",
            ["0"],
            "Forcing actuator 72#0 (73#0).",
        ),
        (
            "*18*73#0#0*72#0##",
            ["0", "0"],
            "Forcing actuator 72#0 (73#0#0).",
        ),
        (
            "*18*73#1#15*72#0##",
            ["1", "15"],
            "Forcing actuator 72#0 (73#1#15).",
        ),
        (
            "*18*73#999*72#0##",
            ["999"],
            "Forcing actuator 72#0 (73#999).",
        ),
    ],
)
def test_force_command_special_and_multi_param_frames_preserve_raw_params(
    frame: str,
    expected_params: list[str],
    expected_log: str,
) -> None:
    """WHAT 73 sentinels (0, 255), 2-param Linux frames, and out-of-range params keep duration None."""
    cmd = OWNCommand.parse(frame)
    assert isinstance(cmd, OWNEnergyCommand)
    assert cmd.what == ACTUATOR_FORCE
    assert cmd.what_param == expected_params
    assert cmd.force_duration_tens is None
    assert cmd.force_duration_minutes is None
    assert cmd.human_readable_log == expected_log

    evt = OWNEvent.parse(frame)
    assert isinstance(evt, OWNEnergyEvent)
    assert evt.what == ACTUATOR_FORCE
    assert evt.what_param == expected_params
    assert evt.force_duration_tens is None
    assert evt.force_duration_minutes is None


def test_energy_command_target_address_without_where_param() -> None:
    """OWNEnergyCommand guards non-7N WHERE, parameterized DIM 71, replies, and unknown WHAT."""
    cmd = OWNCommand.parse("*#18*51*113##")
    assert isinstance(cmd, OWNEnergyCommand)
    assert cmd.target_address == "51"
    assert cmd.force_duration_tens is None
    assert cmd.force_duration_minutes is None

    # Non-actuator WHERE (5N / 1N) does not format actuator command logs or duration
    for non_actuator in ("*#18*51*71##", "*18*71*51##", "*18*73#15*51##", "*18*74*11##"):
        parsed_non = OWNCommand.parse(non_actuator)
        assert isinstance(parsed_non, OWNEnergyCommand)
        assert parsed_non.force_duration_tens is None
        assert parsed_non.human_readable_log == non_actuator

    # Parameterized Dimension 71 request does not match bare Dimension 71 status read
    param_req = OWNCommand.parse("*#18*72#0*71#1##")
    assert isinstance(param_req, OWNEnergyCommand)
    assert param_req.human_readable_log == "*#18*72#0*71#1##"

    # Dimension 71 reply parsed as command does not trigger the request log branch
    reply_as_cmd = OWNEnergyCommand("*#18*72#0*71*1*0*0*0*0*0##")
    assert reply_as_cmd.target_address == "72#0"
    assert "Requesting actuator status" not in reply_as_cmd.human_readable_log

    # Unknown WHAT command leaves default raw log untouched
    unknown_cmd = OWNEnergyCommand("*18*99*72#0##")
    assert unknown_cmd.human_readable_log == "*18*99*72#0##"


@pytest.mark.parametrize(
    "bad_where",
    [
        "",
        "   ",
        True,
        False,
        None,
        3.14,
        "51",
        51,
        "11",
        "7",
        "70",
        "70#0",
        "701",
        "701#0",
        "764",
        764,
        "764#0",
        "7255#0",
        "72#1",
        "72#4#01",
        "72*",
        "72##",
        "7\u0661#0",
    ],
)
def test_actuator_builders_reject_invalid_where(bad_where: object) -> None:
    """Actuator builders enforce canonical 7N / 7N#0 with N = 1..63."""
    with pytest.raises(ValueError, match="Invalid WHO 18 actuator WHERE"):
        OWNEnergyCommand.request_actuator_status(bad_where)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Invalid WHO 18 actuator WHERE"):
        OWNEnergyCommand.enable_actuator(bad_where)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Invalid WHO 18 actuator WHERE"):
        OWNEnergyCommand.force_actuator(bad_where)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Invalid WHO 18 actuator WHERE"):
        OWNEnergyCommand.end_force_actuator(bad_where)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_duration", [0, -1, 255, 300, True, False, "15", 1.5])
def test_force_actuator_rejects_invalid_duration(bad_duration: object) -> None:
    """force_actuator rejects out-of-range (outside 1..254) and non-int durations."""
    with pytest.raises(ValueError, match="Force duration"):
        OWNEnergyCommand.force_actuator("72#0", bad_duration)  # type: ignore[arg-type]

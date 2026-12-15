"""OpenZigBee protocol, profile, context-gating, and parse-equivalence tests."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from OWNd.connection import OWNGateway
from OWNd.connection.command_session import destructive_frame_reason
from OWNd.exceptions import OWNNackError
from OWNd.message import (
    COARSE_PRESET_TO_PERCENT,
    OWNAutomationCommand,
    OWNCommand,
    OWNEvent,
    OWNGatewayCommand,
    OWNGatewayEvent,
    OWNLightingCommand,
    OWNLightingEvent,
    OWNMessage,
    OWNSignaling,
    ZIGBEE_DEVICE_TYPES,
    ZIGBEE_PRESET_TO_PERCENT,
    ZIGBEE_STATUS_WHAT_TO_PERCENT,
    is_coarse_dimmer_where,
    is_who13_boot_mode_frame,
    normalize_where,
    percent_to_zigbee_brightness_preset,
)
from OWNd.profiles import (
    F454Profile,
    GatewayProfile,
    Legrand3578Profile,
    WHO_AUTOMATION,
    WHO_GATEWAY,
    WHO_LIGHTING,
    _PROFILES,
    get_gateway_profile,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_legrand_3578_profile_and_aliases() -> None:
    """Verify Legrand3578Profile fields, defaults, firmware formatting, and aliases."""
    default_gateway = GatewayProfile("TCP")
    assert default_gateway.transport_type == "tcp"
    assert default_gateway.address_family == "scs"
    assert default_gateway.default_baudrate is None
    assert default_gateway.command_session_idle_timeout is None

    profile = Legrand3578Profile()
    assert profile == _PROFILES["3578"]
    assert profile.model_name == "3578"
    assert profile.default_port == 0
    assert profile.transport_type == "serial"
    assert profile.address_family == "zigbee"
    assert profile.default_baudrate == 19200
    assert profile.command_session_idle_timeout is None
    assert profile.requires_password is False
    assert profile.recommended_transition_mode == "hardware"
    assert profile.supports_audio is False
    assert profile.supported_who == (WHO_LIGHTING, WHO_AUTOMATION, WHO_GATEWAY)
    assert profile.keepalive_summary == "N/A (serial)"
    assert get_gateway_profile("L4686SDK").transport_type == "serial"
    assert GatewayProfile("CustomSerial", transport_type="serial").keepalive_summary == "N/A (serial)"
    assert profile.features_summary == "USB/Serial 19200 8N1, ZigBee #9 addressing"
    assert profile.firmware_version is None

    assert Legrand3578Profile((1, 2, 4)).firmware_version == "1.2.4"
    assert Legrand3578Profile("1.2.3").firmware_version == "1.2.3"
    assert Legrand3578Profile("010203").firmware_version == "1.2.3"
    assert Legrand3578Profile("").firmware_version is None

    for alias in (
        "3578",
        "088328",
        "003578",
        "03578",
        "BTicino 3578",
        "Legrand 3578",
        "Legrand 088328",
        "openzigbee",
        "zigbee",
    ):
        resolved = get_gateway_profile(alias, "1.2.4")
        assert isinstance(resolved, Legrand3578Profile), alias
        assert resolved.firmware_version == "1.2.4"


def test_busy_nack_signaling_and_exception() -> None:
    """Verify *#*6## BUSY NACK signaling and OWNNackError.busy."""
    sig = OWNMessage.parse("*#*6##")
    assert isinstance(sig, OWNSignaling)
    assert sig.is_valid is True
    assert sig.is_busy_nack() is True
    assert sig.is_nack() is False
    assert sig.is_ack() is False
    assert sig.human_readable_log == "BUSY NACK."

    ack = OWNMessage.parse("*#*1##")
    assert isinstance(ack, OWNSignaling)
    assert ack.is_busy_nack() is False

    err_default = OWNNackError("nack", frame="*1*1*12##")
    assert err_default.busy is False
    assert err_default.reason == "nack"

    err_busy = OWNNackError("busy", frame="*1*1*12##", reason="busy_nack", busy=True)
    assert err_busy.busy is True
    assert err_busy.reason == "busy_nack"


def test_who13_zigbee_commands_and_builders() -> None:
    """Verify WHO 13 empty-WHERE commands, builders, and invalid variants."""
    builders = [
        (OWNGatewayCommand.keep_connect(), "*13*60*##", "keep connect"),
        (OWNGatewayCommand.scan_network(), "*13*65*##", "Scanning ZigBee"),
        (OWNGatewayCommand.enable_supervisor(), "*13*66*##", "Enabling ZigBee"),
        (OWNGatewayCommand.disable_supervisor(), "*13*67*##", "Disabling ZigBee"),
    ]
    for cmd, expected_frame, log_fragment in builders:
        assert str(cmd) == expected_frame
        assert cmd.is_valid is True
        assert cmd.is_command is True
        assert cmd.who == 13
        assert cmd.where == ""
        assert log_fragment in cmd.human_readable_log

        parsed = OWNMessage.parse(expected_frame)
        assert isinstance(parsed, OWNGatewayCommand)
        assert parsed.is_valid is True
        assert parsed.where == ""

        cmd_parsed = OWNCommand.parse(expected_frame)
        assert isinstance(cmd_parsed, OWNGatewayCommand)
        assert cmd_parsed.is_valid is True

    assert str(OWNGatewayCommand.request_product_count()) == "*#13**67##"
    info_cmd = OWNGatewayCommand.get_product_info(4)
    assert str(info_cmd) == "*#13**66*4##"
    assert "index 4" in info_cmd.human_readable_log

    for bad_idx in (-1, True, "0"):
        with pytest.raises(ValueError, match="non-negative integer"):
            OWNGatewayCommand.get_product_info(bad_idx)  # type: ignore[arg-type]

    # Client-only WHO 13 empty-WHERE commands (12, 30) parse as OWNGatewayCommand;
    # dual indication/command frames (22, 31..34) parse as OWNGatewayEvent on
    # OWNMessage.parse and OWNGatewayCommand on OWNCommand.parse.
    for what_code, log_word in (
        (12, "boot mode"),
        (30, "Creating"),
    ):
        empty_cmd = OWNMessage.parse(f"*13*{what_code}*##")
        assert isinstance(empty_cmd, OWNGatewayCommand)
        assert empty_cmd.is_valid is True
        assert empty_cmd.is_command is True
        assert empty_cmd.what == what_code
        assert empty_cmd.where == ""
        assert log_word in empty_cmd.human_readable_log

    for what_code, cmd_word, evt_word in (
        (22, "Resetting", "reset"),
        (31, "Closing", "closed"),
        (32, "Opening", "opened"),
        (33, "Joining", "joined"),
        (34, "Leaving", "left"),
    ):
        for ctx in (None, Legrand3578Profile()):
            empty_evt = OWNMessage.parse(f"*13*{what_code}*##", gateway=ctx)
            assert isinstance(empty_evt, OWNGatewayEvent)
            assert empty_evt.is_valid is True
            assert empty_evt.is_event is True
            assert empty_evt.is_command is False
            assert empty_evt.what == what_code
            assert empty_evt.where == ""
            assert evt_word in empty_evt.human_readable_log

            explicit_cmd = OWNCommand.parse(f"*13*{what_code}*##", gateway=ctx)
            assert isinstance(explicit_cmd, OWNGatewayCommand)
            assert explicit_cmd.is_command is True
            assert explicit_cmd.is_event is False
            assert cmd_word in explicit_cmd.human_readable_log

    # Addressed WHO 13 product commands (34 Leave, 61 Identify, 66 Supervisor)
    leave_prod = OWNCommand.parse("*13*34*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(leave_prod, OWNGatewayCommand)
    assert "700010000#9" in leave_prod.human_readable_log
    ident_prod = OWNCommand.parse("*13*61*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(ident_prod, OWNGatewayCommand)
    assert "Identifying ZigBee product 700010000#9" in ident_prod.human_readable_log

    # WHAT 61 (Identify) is strictly product-addressed, never empty-WHERE
    for invalid_frame in ("*1*1*##", "*2*1*##", "*13*61*##", "*13*99*##"):
        assert OWNMessage.parse(invalid_frame) is None

    # Bootloader TX guard (*13*12*## and abbreviated *13*12##)
    for blocked in (
        "*13*12*##",
        "*13*12##",
        "*13*012*##",
        "*13*12*700010000#9##",
        b"*13*12*##",
    ):
        assert is_who13_boot_mode_frame(blocked) is True
        if isinstance(blocked, str):
            assert destructive_frame_reason(blocked) is not None
    for allowed in (
        "*#13**12##",
        "*#13**12*0*3*80*0*0*1*2*3##",
        "*13*120*##",
        "*1*12*11##",
        "*13*60*##",
    ):
        assert is_who13_boot_mode_frame(allowed) is False
        assert destructive_frame_reason(allowed) is None


def test_who13_zigbee_event_decoders() -> None:
    """Verify DIM 12 EUI-64, DIM 16 firmware tuple, DIM 66 product info, and DIM 67 count."""
    assert ZIGBEE_DEVICE_TYPES[256] == "On/Off Switch"
    assert ZIGBEE_DEVICE_TYPES[271] == "Auxiliary Toggle Control"
    assert ZIGBEE_DEVICE_TYPES[272] == "SCS Auxiliary Toggle Control"

    # 8-octet EUI-64 vs 6-octet MAC
    eui_evt = OWNMessage.parse("*#13**12*0*3*80*0*0*1*2*3##")
    assert isinstance(eui_evt, OWNGatewayEvent)
    assert eui_evt.ieee_address == "00:03:50:00:00:01:02:03"
    assert eui_evt.mac_address is None

    mac_evt = OWNMessage.parse("*#13**12*0*3*80*0*18*52##")
    assert isinstance(mac_evt, OWNGatewayEvent)
    assert mac_evt.mac_address == "00:03:50:00:12:34"
    assert mac_evt.ieee_address is None
    assert (
        OWNMessage.parse("*#13**12*256*3*80*0*7*119##").mac_address  # type: ignore[union-attr]
        == "100:03:50:00:07:77"
    )

    # 7-octet or >255 octet leaves both None
    bad_len = OWNMessage.parse("*#13**12*0*3*80*0*0*1*2##")
    assert isinstance(bad_len, OWNGatewayEvent)
    assert bad_len.mac_address is None and bad_len.ieee_address is None

    bad_octet = OWNMessage.parse("*#13**12*0*3*80*0*0*1*2*300##")
    assert isinstance(bad_octet, OWNGatewayEvent)
    assert bad_octet.ieee_address is None

    # DIM 16 tuple
    fw_evt = OWNMessage.parse("*#13**16*1*2*4##")
    assert isinstance(fw_evt, OWNGatewayEvent)
    assert fw_evt.firmware_version == "1.2.4"
    assert fw_evt.firmware_version_tuple == (1, 2, 4)

    fw_partial = OWNMessage.parse("*#13**16*1**4##")
    assert isinstance(fw_partial, OWNGatewayEvent)
    assert fw_partial.firmware_version_tuple is None

    # DIM 66 product info (reachable, '#' param variant, unknown type, unreachable)
    dim66 = OWNMessage.parse("*#13*702053501#9*66*0*256##", gateway=Legrand3578Profile())
    assert isinstance(dim66, OWNGatewayEvent)
    assert dim66.zigbee_product_index == 0
    assert dim66.zigbee_device_type_code == 256
    assert dim66.zigbee_device_type == "On/Off Switch"
    assert dim66.is_zigbee_product_unreachable is False

    dim66_hash = OWNMessage.parse("*#13*702053502#9*66#2*512##")
    assert isinstance(dim66_hash, OWNGatewayEvent)
    assert dim66_hash.zigbee_product_index == 2
    assert dim66_hash.zigbee_device_type == "Shutter Control"

    dim66_unknown = OWNMessage.parse("*#13*702053502#9*66*1*9999##")
    assert isinstance(dim66_unknown, OWNGatewayEvent)
    assert dim66_unknown.zigbee_device_type == "Unknown (9999)"

    # Empty-WHERE *#13**66*<INDEX>## is a DIMENSION_REQUEST command, never an event
    for idx in (0, 2):
        dim66_query = OWNMessage.parse(f"*#13**66*{idx}##", gateway=Legrand3578Profile())
        assert isinstance(dim66_query, OWNGatewayCommand)
        assert dim66_query.is_request is True
        assert dim66_query.is_dimension_request is True
        assert dim66_query.is_event is False
        assert f"index {idx}" in dim66_query.human_readable_log

    # Spec §11.5.5 indexed unreachable reply (*#13*<ADDR>00#9*66#<INDEX>*0##)
    dim66_unreach = OWNMessage.parse("*#13*700010000#9*66#0*0##", gateway=Legrand3578Profile())
    assert isinstance(dim66_unreach, OWNGatewayEvent)
    assert dim66_unreach.is_zigbee_product_unreachable is True
    assert dim66_unreach.zigbee_device_type_code == 0
    assert dim66_unreach.zigbee_device_type is None
    assert dim66_unreach.zigbee_product_index == 0

    dim66_two_zero = OWNMessage.parse("*#13*700010001#9*66*4*0##")
    assert isinstance(dim66_two_zero, OWNGatewayEvent)
    assert dim66_two_zero.zigbee_product_index == 4
    assert dim66_two_zero.zigbee_device_type_code == 0
    assert dim66_two_zero.is_zigbee_product_unreachable is True

    # Live Legrand 3578 fw 1.2.3 offline reply (*#13*<ADDR>00#9*66*<INDEX>##)
    # works both with gateway=None and with Legrand3578Profile()
    for ctx in (None, Legrand3578Profile()):
        dim66_fw123_offline = OWNMessage.parse("*#13*700010000#9*66*2##", gateway=ctx)
        assert isinstance(dim66_fw123_offline, OWNGatewayEvent)
        assert dim66_fw123_offline.zigbee_product_index == 2
        assert dim66_fw123_offline.zigbee_device_type_code is None
        assert dim66_fw123_offline.zigbee_device_type is None
        assert dim66_fw123_offline.is_zigbee_product_unreachable is True
        assert "index 2" in dim66_fw123_offline.human_readable_log

    # Non-00 unit single-value reply preserves dev_code (256 -> On/Off Switch, 2 -> Scenario Control)
    dim66_unit01_single = OWNMessage.parse(
        "*#13*702053501#9*66*256##", gateway=Legrand3578Profile()
    )
    assert isinstance(dim66_unit01_single, OWNGatewayEvent)
    assert dim66_unit01_single.zigbee_product_index is None
    assert dim66_unit01_single.zigbee_device_type_code == 256
    assert dim66_unit01_single.zigbee_device_type == "On/Off Switch"
    assert dim66_unit01_single.is_zigbee_product_unreachable is False

    dim66_unit01_scen = OWNMessage.parse(
        "*#13*702053501#9*66*2##", gateway=Legrand3578Profile()
    )
    assert isinstance(dim66_unit01_scen, OWNGatewayEvent)
    assert dim66_unit01_scen.zigbee_device_type_code == 2
    assert dim66_unit01_scen.zigbee_device_type == "Scenario Control"
    assert dim66_unit01_scen.is_zigbee_product_unreachable is False

    # Unit-00 direct query reply with DEV_ID >= 256 (1029 repeater, 1030 interface)
    for dev_id, expected_label in (
        (1029, "Network Repeater"),
        (1030, "OpenWebNet Interface"),
    ):
        dim66_u00_online = OWNMessage.parse(
            f"*#13*700010000#9*66*{dev_id}##", gateway=Legrand3578Profile()
        )
        assert isinstance(dim66_u00_online, OWNGatewayEvent)
        assert dim66_u00_online.zigbee_product_index is None
        assert dim66_u00_online.zigbee_device_type_code == dev_id
        assert dim66_u00_online.zigbee_device_type == expected_label
        assert dim66_u00_online.is_zigbee_product_unreachable is False

    # Direct OWNGatewayEvent on empty-WHERE DIM 66 is not decoded as unreachable
    empty_dim66_evt = OWNGatewayEvent("*#13**66*0##")
    assert empty_dim66_evt.is_zigbee_product_unreachable is False
    assert empty_dim66_evt.zigbee_device_type_code is None

    # Remote product DIM 16 (*#13*<ADDR>00#9*16*V*R*B##) is NOT coordinator firmware
    remote_fw = OWNMessage.parse("*#13*700010000#9*16*1*0*2##", gateway=Legrand3578Profile())
    assert isinstance(remote_fw, OWNGatewayEvent)
    assert remote_fw.firmware_version is None
    assert remote_fw.firmware_version_tuple is None

    # Direct base OWNMessage instantiation on WHO 13 empty-WHERE indications vs commands
    assert OWNMessage("*13*33*##").is_event is True
    assert OWNMessage("*13*60*##").is_command is True
    assert OWNEvent.parse("*13*60*##").is_event is True  # type: ignore[union-attr]

    # Non-ASCII #param single value falls through safely
    dim66_non_ascii_param = OWNGatewayEvent("*#13*702053501#9*66#\uff10*256##")
    assert dim66_non_ascii_param.zigbee_product_index is None
    assert dim66_non_ascii_param.zigbee_device_type_code == 256

    # WHO 13 ZigBee lifecycle events (31 close, 32 open, 33 join, 34 leave, 61, 66, 67)
    join_evt = OWNMessage.parse("*13*33*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(join_evt, OWNGatewayEvent)
    assert join_evt.is_zigbee_join is True
    assert join_evt.is_zigbee_leave is False
    assert join_evt.is_zigbee_network_open is False
    assert join_evt.is_zigbee_network_close is False
    assert join_evt.zigbee_device_id == "7000100"
    assert "700010000#9 joined" in join_evt.human_readable_log

    leave_evt = OWNMessage.parse("*13*34*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(leave_evt, OWNGatewayEvent)
    assert leave_evt.is_zigbee_leave is True
    assert "700010000#9 left" in leave_evt.human_readable_log

    open_evt = OWNMessage.parse("*13*32*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(open_evt, OWNGatewayEvent)
    assert open_evt.is_zigbee_network_open is True

    close_evt = OWNMessage.parse("*13*31*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(close_evt, OWNGatewayEvent)
    assert close_evt.is_zigbee_network_close is True

    empty_join = OWNEvent.parse("*13*33*##", gateway=Legrand3578Profile())
    assert isinstance(empty_join, OWNGatewayEvent)
    assert empty_join.is_zigbee_join is True
    assert "interface joined" in empty_join.human_readable_log

    unmapped_what = OWNMessage.parse("*13*99*700010000#9##", gateway=Legrand3578Profile())
    assert isinstance(unmapped_what, OWNGatewayEvent)
    assert unmapped_what.human_readable_log == "*13*99*700010000#9##"

    # DIM 67 count
    dim67 = OWNMessage.parse("*#13**67*12##")
    assert isinstance(dim67, OWNGatewayEvent)
    assert dim67.network_product_count == 12


def test_zigbee_context_gated_properties_and_scopes() -> None:
    """Verify unicast, broadcast, bare broadcast, group, and wired #9 separation."""
    zb_profile = Legrand3578Profile()
    zb_gateway = OWNGateway({"address": "/dev/ttyUSB0", "modelName": "3578"})
    scs_profile = F454Profile()

    # Unicast (<ADDR><UNIT>#9) including 100#9 collision with SCS Area 10
    msg_uni = OWNMessage.parse("*1*1*12345601#9##", gateway=zb_profile)
    assert msg_uni is not None
    assert msg_uni.is_zigbee is True
    assert msg_uni.zigbee_where == "12345601#9"
    assert msg_uni.zigbee_device_id == "123456"
    assert msg_uni.zigbee_unit == "01"
    assert msg_uni.unique_id == "1-12345601#9"
    assert msg_uni.is_area is False
    assert msg_uni.is_group is False
    assert msg_uni.is_general is False

    msg_100 = OWNMessage.parse("*1*1*100#9##", gateway=zb_gateway)
    assert msg_100 is not None
    assert msg_100.is_zigbee is True
    assert msg_100.zigbee_where == "100#9"
    assert msg_100.zigbee_device_id == "1"
    assert msg_100.zigbee_unit == "00"
    assert msg_100.is_area is False

    # Broadcast 0#<UNIT>#9
    msg_bcast_u = OWNMessage.parse("*1*1*0#01#9##", gateway=zb_profile)
    assert msg_bcast_u is not None
    assert msg_bcast_u.is_zigbee is True
    assert msg_bcast_u.zigbee_where == "0#01#9"
    assert msg_bcast_u.zigbee_device_id is None
    assert msg_bcast_u.zigbee_unit == "01"
    assert msg_bcast_u.is_general is False

    msg_bcast_00 = OWNMessage.parse("*1*1*0#00#9##", gateway=zb_profile)
    assert msg_bcast_00 is not None
    assert msg_bcast_00.is_zigbee is True
    assert msg_bcast_00.is_general is True

    # Bare broadcast 0#9
    msg_bare_bcast = OWNMessage.parse("*2*0*0#9##", gateway=zb_profile)
    assert msg_bare_bcast is not None
    assert msg_bare_bcast.is_zigbee is True
    assert msg_bare_bcast.zigbee_where == "0#9"
    assert msg_bare_bcast.zigbee_device_id is None
    assert msg_bare_bcast.zigbee_unit is None
    assert msg_bare_bcast.is_general is True

    # Group #<G>#9
    msg_grp = OWNMessage.parse("*1*1*#25#9##", gateway=zb_profile)
    assert msg_grp is not None
    assert msg_grp.is_zigbee is True
    assert msg_grp.zigbee_where == "#25#9"
    assert msg_grp.zigbee_device_id is None
    assert msg_grp.zigbee_unit is None
    assert msg_grp.is_group is True
    assert msg_grp.group == 25
    assert msg_grp.is_area is False
    assert msg_grp.is_general is False
    assert msg_grp.unique_id == "1-#25#9"

    # Out-of-range / malformed #9 bounds (#0#9, #01#9, #65536#9, 000#9, >0xFFFFFFFF, 00#9, 1#9, 0#1#9)
    # stay is_zigbee=False AND do NOT fall through to SCS is_area / is_general / is_group!
    for malformed in (
        "*1*1*#0#9##",
        "*1*1*#01#9##",
        "*1*1*#65536#9##",
        "*1*1*000#9##",
        "*1*1*001#9##",
        "*1*1*429496729601#9##",
        "*1*1*999999999901#9##",
        "*1*1*00#9##",
        "*1*1*1#9##",
        "*1*1*0#1#9##",
    ):
        bad_zb = OWNMessage.parse(malformed, gateway=zb_profile)
        assert bad_zb is not None, malformed
        assert bad_zb.is_zigbee is False, malformed
        assert bad_zb.is_general is False, malformed
        assert bad_zb.is_area is False, malformed
        assert bad_zb.is_group is False, malformed

    # Max 32-bit node ID (4294967295) and max group (#65535#9) succeed
    max_node = OWNMessage.parse("*1*1*429496729501#9##", gateway=zb_profile)
    assert max_node is not None and max_node.is_zigbee is True
    assert max_node.zigbee_device_id == "4294967295"
    max_grp = OWNMessage.parse("*1*1*#65535#9##", gateway=zb_profile)
    assert max_grp is not None and max_grp.is_zigbee is True and max_grp.group == 65535

    # Wired #0 and empty WHERE *#13## stay non-ZigBee; wired #4#9 interface keeps SCS scopes
    assert OWNMessage.parse("*1*1*0##", gateway=zb_profile).is_zigbee is False  # type: ignore[union-attr]
    assert OWNMessage.parse("*#13##", gateway=zb_profile).is_zigbee is False  # type: ignore[union-attr]
    assert OWNMessage.parse("*1*1*0#4#9##", gateway=zb_profile).is_general is True  # type: ignore[union-attr]
    assert OWNMessage.parse("*1*1*1#4#9##", gateway=zb_profile).is_area is True  # type: ignore[union-attr]

    # Context-free / SCS / string gateway -> is_zigbee always False
    for ctx in (None, scs_profile, "/dev/ttyUSB0"):
        non_zb = OWNMessage.parse("*1*1*12345601#9##", gateway=ctx)
        assert non_zb is not None
        assert non_zb.is_zigbee is False
        assert non_zb.zigbee_where is None
        assert non_zb.zigbee_device_id is None
        assert non_zb.zigbee_unit is None
        assert non_zb.unique_id == "1-12345601"


@pytest.mark.parametrize(
    "frame",
    [
        "*4*1*012#9##",
        "*4*1*1#9##",
        "*22*1*2#9##",
        "*1*1*#9##",
    ],
)
def test_wired_scs_hash9_collisions_never_misclassified_as_zigbee(frame: str) -> None:
    """Verify wired #9 bus-interface / SCS group frames stay non-ZigBee in all contexts."""
    for ctx in (None, F454Profile(), Legrand3578Profile()):
        msg = OWNMessage.parse(frame, gateway=ctx)
        assert msg is not None, frame
        assert msg.is_zigbee is False, (frame, ctx)
        assert msg.zigbee_where is None
        assert msg.zigbee_device_id is None
        assert msg.zigbee_unit is None

    wired_grp = OWNMessage.parse("*1*1*#9##", gateway=Legrand3578Profile())
    assert wired_grp is not None
    assert wired_grp.is_group is True
    assert wired_grp.group == 9
    assert wired_grp.unique_id == "1-#9"


def test_lighting_what32_toggle_and_normalize_where() -> None:
    """Verify WHAT 32 toggle event and normalize_where #9 preservation."""
    assert normalize_where("00123401#9") == "00123401#9"
    assert normalize_where("0021#4#9") == "21#4#9"
    assert normalize_where("0021") == "21"

    toggle = OWNEvent.parse("*1*32*12345601#9##", gateway=Legrand3578Profile())
    assert isinstance(toggle, OWNLightingEvent)
    assert toggle.is_toggle is True
    assert toggle.is_on is None
    assert toggle.unknown_state is None
    assert toggle.is_sensor is False
    assert "WHAT 32" in toggle.human_readable_log

    non_toggle = OWNLightingEvent("*1*1*12##")
    assert non_toggle.is_toggle is False
    assert non_toggle.is_on is True


def test_zigbee_dimmer_curve_status_reply_and_set_brightness() -> None:
    """Verify ZigBee 1/5/10/20/30/40/50/60/75/100% curve, status reply 1%, and set_brightness."""
    zb_profile = Legrand3578Profile()
    scs_profile = F454Profile()

    # Wired SCS curve remains untouched
    assert COARSE_PRESET_TO_PERCENT[2] == 1
    assert ZIGBEE_PRESET_TO_PERCENT == {
        2: 5,
        3: 10,
        4: 20,
        5: 30,
        6: 40,
        7: 50,
        8: 60,
        9: 75,
        10: 100,
    }
    assert ZIGBEE_STATUS_WHAT_TO_PERCENT[1] == 1
    assert ZIGBEE_STATUS_WHAT_TO_PERCENT[2] == 5

    # Round-trip and bucket boundaries for percent_to_zigbee_brightness_preset
    expected_buckets = [
        (-5, 0),
        (0, 0),
        (1, 2),
        (5, 2),
        (7, 2),
        (8, 3),
        (10, 3),
        (14, 3),
        (15, 4),
        (24, 4),
        (25, 5),
        (34, 5),
        (35, 6),
        (44, 6),
        (45, 7),
        (54, 7),
        (55, 8),
        (67, 8),
        (68, 9),
        (75, 9),
        (87, 9),
        (88, 10),
        (100, 10),
    ]
    for pct, preset in expected_buckets:
        assert percent_to_zigbee_brightness_preset(pct) == preset
    for preset, pct in ZIGBEE_PRESET_TO_PERCENT.items():
        assert percent_to_zigbee_brightness_preset(pct) == preset
    for bad_lvl in (True, False, 12.5):
        with pytest.raises(ValueError, match="integer"):
            percent_to_zigbee_brightness_preset(bad_lvl)  # type: ignore[arg-type]

    # ZigBee WHAT 2..10 event vs wired SCS WHAT 2..10 event
    zb_what2 = OWNMessage.parse("*1*2*700030001#9##", gateway=zb_profile)
    assert isinstance(zb_what2, OWNLightingEvent)
    assert zb_what2.is_zigbee is True
    assert zb_what2.is_coarse_dimmer is True
    assert zb_what2.brightness == 5
    assert zb_what2.brightness_preset == 2
    assert zb_what2.brightness_preset_percent == 5
    assert zb_what2.zigbee_status_brightness_percent == 5
    assert zb_what2.is_status_reply is False

    scs_what2 = OWNMessage.parse("*1*2*12##", gateway=scs_profile)
    assert isinstance(scs_what2, OWNLightingEvent)
    assert scs_what2.brightness_preset_percent == 1
    assert scs_what2.zigbee_status_brightness_percent is None

    # ZigBee WHAT 1 spontaneous vs status reply (1% for dimmers, brightness stays None for relays)
    zb_what1_ev = OWNMessage.parse("*1*1*700030001#9##", gateway=zb_profile)
    assert isinstance(zb_what1_ev, OWNLightingEvent)
    assert zb_what1_ev.is_status_reply is False
    assert zb_what1_ev.brightness is None
    assert zb_what1_ev.zigbee_status_brightness_percent is None

    zb_what1_reply = OWNMessage.parse(
        "*1*1*700030001#9##", gateway=zb_profile, is_status_reply=True
    )
    assert isinstance(zb_what1_reply, OWNLightingEvent)
    assert zb_what1_reply.is_status_reply is True
    assert zb_what1_reply.brightness is None
    assert zb_what1_reply.zigbee_status_brightness_percent == 1

    zb_what0_reply = OWNMessage.parse(
        "*1*0*700030001#9##", gateway=zb_profile, is_status_reply=True
    )
    assert isinstance(zb_what0_reply, OWNLightingEvent)
    assert zb_what0_reply.zigbee_status_brightness_percent is None

    # OWNLightingCommand.set_brightness with zigbee / gateway context + .brightness curve
    cmd_off = OWNLightingCommand.set_brightness("700030001#9", 0, 5, gateway=zb_profile)
    assert str(cmd_off) == "*1*0*700030001#9##"
    assert cmd_off.brightness is None

    cmd_5pct = OWNLightingCommand.set_brightness("700030001#9", 5, gateway=zb_profile)
    assert str(cmd_5pct) == "*1*2*700030001#9##"
    assert cmd_5pct.is_coarse_dimmer is True
    assert cmd_5pct.brightness == 5

    cmd_75pct = OWNLightingCommand.set_brightness("700030001#9", 75, zigbee=True)
    assert str(cmd_75pct) == "*1*9*700030001#9##"
    assert cmd_75pct.is_coarse_dimmer is True
    assert cmd_75pct.brightness == 75

    parsed_zb_cmd = OWNCommand.parse("*1*2*700030001#9##", gateway=zb_profile)
    assert isinstance(parsed_zb_cmd, OWNLightingCommand)
    assert parsed_zb_cmd.is_coarse_dimmer is True
    assert parsed_zb_cmd.brightness == 5

    scs_coarse_cmd = OWNLightingCommand.set_brightness("12", 1, coarse=True)
    assert str(scs_coarse_cmd) == "*1*2*12##"
    assert scs_coarse_cmd.brightness == 1

    assert (
        str(OWNLightingCommand.set_brightness("#25#9", 100, gateway=zb_profile))
        == "*1*10*#25#9##"
    )
    # Wired SCS group #9 or explicit zigbee=False stays DIMENSION 1
    assert (
        str(OWNLightingCommand.set_brightness("#9", 50, gateway=zb_profile))
        == "*#1*#9*#1*150*0##"
    )
    assert (
        str(
            OWNLightingCommand.set_brightness(
                "700030001#9", 50, zigbee=False, gateway=zb_profile
            )
        )
        == "*#1*700030001#9*#1*150*0##"
    )

    # zigbee_status_brightness_percent guards: DIM 1 and WHAT 1#SPEED return None
    zb_dim1_reply = OWNMessage.parse(
        "*#1*766835801#9*1*150*240##", gateway=zb_profile, is_status_reply=True
    )
    assert isinstance(zb_dim1_reply, OWNLightingEvent)
    assert zb_dim1_reply.brightness == 50
    assert zb_dim1_reply.transition == 240
    assert zb_dim1_reply.is_coarse_dimmer is False
    assert zb_dim1_reply.zigbee_status_brightness_percent is None
    assert is_coarse_dimmer_where("766835801#9", gateway=zb_profile) is False

    zb_dim4_reply = OWNMessage.parse(
        "*#1*766835802#9*4*150*240##", gateway=zb_profile, is_status_reply=True
    )
    assert isinstance(zb_dim4_reply, OWNLightingEvent)
    assert zb_dim4_reply.is_coarse_dimmer is False
    assert is_coarse_dimmer_where("766835802#9", gateway=zb_profile) is False

    zb_what1_speed = OWNMessage.parse(
        "*1*1#5*766835801#9##", gateway=zb_profile, is_status_reply=True
    )
    assert isinstance(zb_what1_speed, OWNLightingEvent)
    assert zb_what1_speed.zigbee_status_brightness_percent is None

    # WHO 2 DIM 11 ZigBee shutter level writes omit SCS #001 priority
    shutter_zb_gw = OWNAutomationCommand.set_shutter_level(
        "32818401#9", 50, gateway=zb_profile
    )
    assert str(shutter_zb_gw) == "*#2*32818401#9*#11*50##"
    assert shutter_zb_gw.is_zigbee is True

    shutter_zb_flag = OWNAutomationCommand.set_shutter_level(
        "0#01#9", 75, zigbee=True
    )
    assert str(shutter_zb_flag) == "*#2*0#01#9*#11*75##"

    shutter_scs_default = OWNAutomationCommand.set_shutter_level("31", 50)
    assert str(shutter_scs_default) == "*#2*31*#11#001*50##"

    shutter_scs_grp9 = OWNAutomationCommand.set_shutter_level(
        "#9", 50, gateway=zb_profile
    )
    assert str(shutter_scs_grp9) == "*#2*#9*#11#001*50##"

    shutter_zb_override = OWNAutomationCommand.set_shutter_level(
        "32818401#9", 50, zigbee=False, gateway=zb_profile
    )
    assert str(shutter_zb_override) == "*#2*32818401#9*#11#001*50##"


def test_golden_corpus_context_free_parse_equivalence() -> None:
    """Verify every existing golden fixture with gateway=None parses identically to 2.0.1."""
    corpus = json.loads((REPO_ROOT / "tests" / "golden" / "corpus.json").read_text(encoding="utf-8"))
    for fixture in corpus:
        frame = fixture["frame"]
        parsed = OWNMessage.parse(frame)
        assert parsed is not None, frame
        assert parsed.is_zigbee is False, frame
        assert parsed.zigbee_where is None
        assert parsed.zigbee_device_id is None
        assert parsed.zigbee_unit is None
        assert parsed.who == fixture.get("who")
        if parsed.who is not None:
            assert parsed.where == fixture.get("where")
            assert parsed.dimension == fixture.get("dimension")
        if fixture.get("roundtrip") is True:
            assert str(parsed) == frame

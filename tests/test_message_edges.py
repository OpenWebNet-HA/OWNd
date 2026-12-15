"""Tests targeting remaining uncovered branches in message.py to maximize coverage."""
import pytest
import datetime
from unittest.mock import patch
from OWNd.message import (
    OWNMessage,
    OWNEvent,
    OWNCommand,
    OWNSignaling,
    OWNLightingEvent,
    OWNAutomationEvent,
    OWNHeatingEvent,
    OWNAlarmEvent,
    OWNAuxEvent,
    OWNCENEvent,
    OWNCENPlusEvent,
    OWNScenarioEvent,
    OWNSceneCommand,
    OWNSceneEvent,
    OWNEnergyEvent,
    OWNGatewayEvent,
    OWNGatewayCommand,
    OWNGatewayDiagnosticEvent,
    OWNGatewayDiagnosticCommand,
    OWNDryContactEvent,
    OWNSoundEvent,
    OWNSoundCommand,
    OWNLightingCommand,
    OWNAutomationCommand,
    OWNHeatingCommand,
    OWNEnergyCommand,
    OWNDryContactCommand,
    OWNAVCommand,
    OWNAlarmCommand,
    OWNStatusRequest,
    MESSAGE_TYPE_ACTIVE_POWER,
    MESSAGE_TYPE_ENERGY_TOTALIZER,
    MESSAGE_TYPE_HOURLY_CONSUMPTION,
    MESSAGE_TYPE_DAILY_CONSUMPTION,
    MESSAGE_TYPE_MONTHLY_CONSUMPTION,
    MESSAGE_TYPE_CURRENT_DAY_CONSUMPTION,
    MESSAGE_TYPE_CURRENT_MONTH_CONSUMPTION,
    MESSAGE_TYPE_MODE,
    MESSAGE_TYPE_ACTION,
    CLIMATE_MODE_OFF,
    CLIMATE_MODE_HEAT,
    CLIMATE_MODE_COOL,
    CLIMATE_MODE_AUTO,
)


# ── OWNMessage Base Class Parsing ──────────────────────────────────────────

class TestOWNMessageBase:
    """Cover all regex paths in OWNMessage.__init__."""

    def test_dimension_request_reply(self):
        """*#WHO*WHERE*DIMENSION*VAL1*VALn## pattern."""
        msg = OWNMessage("*#4*1*0*0225##")
        assert msg.is_valid is True
        assert msg.who == 4

    def test_dimension_writing(self):
        """*#WHO*WHERE*#DIMENSION*VAL1*VALn## pattern."""
        msg = OWNMessage("*#1*21*#1*150*0##")
        assert msg.is_valid is True

    def test_dimension_request(self):
        """*#WHO*WHERE*DIMENSION## pattern."""
        msg = OWNMessage("*#4*1*0##")
        assert msg.is_valid is True

    def test_command_translation(self):
        """WHAT=1000 should set family to COMMAND_TRANSLATION."""
        msg = OWNMessage("*1*1000*21##")
        assert msg.is_valid is True

    def test_invalid_message(self):
        msg = OWNMessage("not_a_valid_message")
        assert msg.is_valid is False

    def test_message_parse_status(self):
        result = OWNMessage.parse("*1*1*21##")
        assert isinstance(result, OWNLightingEvent)

    def test_message_parse_signaling_ack(self):
        result = OWNMessage.parse("*#*1##")
        assert isinstance(result, OWNSignaling)

    def test_message_parse_signaling_nack(self):
        result = OWNMessage.parse("*#*0##")
        assert isinstance(result, OWNSignaling)

    def test_message_parse_unknown(self):
        result = OWNMessage.parse("garbage")
        assert result is None

    def test_message_parse_command_session(self):
        result = OWNMessage.parse("*99*0##")
        assert isinstance(result, OWNSignaling)

    def test_message_parse_event_session(self):
        result = OWNMessage.parse("*99*1##")
        assert isinstance(result, OWNSignaling)

    def test_where_param_parsing(self):
        """Messages with WHERE parameters (e.g. #zone#param)."""
        msg = OWNMessage("*#4*0#1*0*0225##")
        assert msg.is_valid is True


# ── Heating Event Edge Cases ──────────────────────────────────────────────

class TestHeatingEdgeCases:
    """Cover remaining branches in OWNHeatingEvent."""

    def test_mode_off_variant_103(self):
        msg = OWNEvent.parse("*4*103*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_OFF

    def test_mode_off_variant_203(self):
        msg = OWNEvent.parse("*4*203*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_OFF

    def test_mode_off_variant_102(self):
        msg = OWNEvent.parse("*4*102*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_OFF

    def test_mode_off_variant_202(self):
        msg = OWNEvent.parse("*4*202*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_OFF

    def test_mode_off_variant_302(self):
        msg = OWNEvent.parse("*4*302*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_OFF

    def test_mode_cool_variant_210(self):
        msg = OWNEvent.parse("*4*210*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL

    def test_mode_cool_variant_211(self):
        msg = OWNEvent.parse("*4*211*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL

    def test_mode_cool_variant_215(self):
        msg = OWNEvent.parse("*4*215*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL

    def test_mode_cool_weekly_2101(self):
        msg = OWNEvent.parse("*4*2101*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL

    def test_mode_cool_scenario_2201(self):
        msg = OWNEvent.parse("*4*2201*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL

    def test_mode_heat_variant_110(self):
        msg = OWNEvent.parse("*4*110*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT

    def test_mode_heat_variant_111(self):
        msg = OWNEvent.parse("*4*111*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT

    def test_mode_heat_variant_115(self):
        msg = OWNEvent.parse("*4*115*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT

    def test_mode_heat_weekly_1101(self):
        msg = OWNEvent.parse("*4*1101*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT

    def test_mode_heat_scenario_1201(self):
        msg = OWNEvent.parse("*4*1201*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT

    def test_mode_auto_variant_310(self):
        msg = OWNEvent.parse("*4*310*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_AUTO

    def test_mode_auto_variant_315(self):
        msg = OWNEvent.parse("*4*315*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_AUTO

    def test_mode_holiday_23001_is_conditioning(self):
        # Legrand WHO 4 p. 5 and p. 64: 23xxx = holiday days in conditioning
        # mode; libqtdevices thermal_device.cpp:58 (SUM_HOLIDAY = 23000) and
        # :258-262 (season SE_SUMMER).
        msg = OWNEvent.parse("*4*23001*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_COOL
        assert msg.holiday_days == 1

    def test_mode_holiday_13001_is_heating(self):
        # Legrand WHO 4 p. 5 and p. 64: 13xxx = holiday days in heating mode;
        # libqtdevices thermal_device.cpp:68 (WIN_HOLIDAY = 13000) and
        # :303-307 (season SE_WINTER).
        msg = OWNEvent.parse("*4*13001*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode == CLIMATE_MODE_HEAT
        assert msg.holiday_days == 1

    def test_mode_holiday_33004_is_generic(self):
        msg = OWNEvent.parse("*4*33004*#0##")
        assert msg.mode == CLIMATE_MODE_AUTO
        assert msg.holiday_days == 4

    def test_holiday_days_is_none_for_other_modes(self):
        assert OWNEvent.parse("*4*1*1##").holiday_days is None
        assert OWNEvent.parse("*4*3101*#0##").holiday_days is None

    def test_unknown_mode(self):
        msg = OWNEvent.parse("*4*999*1##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.mode is None

    def test_valve_cooling_on(self):
        msg = OWNEvent.parse("*#4*1*19*1*0##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.message_type == MESSAGE_TYPE_ACTION

    def test_valve_cooling_opened(self):
        msg = OWNEvent.parse("*#4*1*19*2*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_cooling_closed(self):
        msg = OWNEvent.parse("*#4*1*19*3*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_cooling_stopped(self):
        msg = OWNEvent.parse("*#4*1*19*4*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_cooling_fan_on(self):
        msg = OWNEvent.parse("*#4*1*19*6*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_cooling_fan_off(self):
        msg = OWNEvent.parse("*#4*1*19*5*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_on(self):
        msg = OWNEvent.parse("*#4*1*19*0*1##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_opened(self):
        msg = OWNEvent.parse("*#4*1*19*0*2##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_closed(self):
        msg = OWNEvent.parse("*#4*1*19*0*3##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_stopped(self):
        msg = OWNEvent.parse("*#4*1*19*0*4##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_fan_on(self):
        msg = OWNEvent.parse("*#4*1*19*0*6##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_valve_heating_fan_off(self):
        msg = OWNEvent.parse("*#4*1*19*0*5##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_off(self):
        msg = OWNEvent.parse("*#4*1#1*20*0##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.message_type == MESSAGE_TYPE_ACTION

    def test_actuator_on(self):
        msg = OWNEvent.parse("*#4*1#1*20*1##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_opened(self):
        msg = OWNEvent.parse("*#4*1#1*20*2##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_closed(self):
        msg = OWNEvent.parse("*#4*1#1*20*3##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_stopped(self):
        msg = OWNEvent.parse("*#4*1#1*20*4##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_fan_on_speed(self):
        msg = OWNEvent.parse("*#4*1#1*20*6##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_fan_on_speed_high(self):
        msg = OWNEvent.parse("*#4*1#1*20*8##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_fan_on_auto(self):
        """Fan mode >= 4 is auto speed."""
        msg = OWNEvent.parse("*#4*1#1*20*9##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_actuator_fan_off(self):
        msg = OWNEvent.parse("*#4*1#1*20*5##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_fan_speed_auto(self):
        """Fan speed 0 = auto."""
        msg = OWNEvent.parse("*#4*1*11*0##")
        assert isinstance(msg, OWNHeatingEvent)

    def test_local_offset_knob_off(self):
        """Value 4 means offset knob is off."""
        msg = OWNEvent.parse("*#4*1*13*4##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.local_control_state == "local_off"
        assert msg.local_offset is None

    def test_local_offset_knob_5(self):
        """Value 5 means offset knob is set to protection."""
        msg = OWNEvent.parse("*#4*1*13*5##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.local_control_state == "local_protection"
        assert msg.local_offset is None

    def test_local_offset_zero_single_digit(self):
        msg = OWNEvent.parse("*#4*1*13*0##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.local_offset == 0

    def test_heating_central_local_command(self):
        """Commands with #0#zone format."""
        cmd = OWNHeatingCommand.set_mode("#0#1", CLIMATE_MODE_OFF)
        assert cmd is not None

    def test_heating_temp_standalone(self):
        cmd = OWNHeatingCommand.set_temperature("1", 21.0, CLIMATE_MODE_HEAT, standalone=True)
        assert cmd is not None

    def test_heating_temp_zone_zero_standalone(self):
        cmd = OWNHeatingCommand.set_temperature("#0", 21.0, CLIMATE_MODE_AUTO, standalone=True)
        assert cmd is not None

    def test_heating_set_mode_standalone(self):
        cmd = OWNHeatingCommand.set_mode("1", CLIMATE_MODE_OFF, standalone=True)
        assert cmd is not None

    def test_heating_set_mode_zone_zero(self):
        cmd = OWNHeatingCommand.set_mode("#0", CLIMATE_MODE_OFF, standalone=False)
        assert cmd is not None

    def test_heating_zone_from_param(self):
        """``#0#N`` (4-zone central unit) names zone N; ``0#N`` is actuator N of zone 0."""
        msg = OWNEvent.parse("*4*101*#0#5##")
        assert isinstance(msg, OWNHeatingEvent)
        assert msg.zone == 5
        pump = OWNEvent.parse("*#4*0#5*20*1##")
        assert isinstance(pump, OWNHeatingEvent)
        assert pump.zone == 0


# ── Alarm Event Edge Cases ────────────────────────────────────────────────

class TestAlarmEdgeCases:
    def test_alarm_deactivation(self):
        msg = OWNEvent.parse("*5*2**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_delay_end(self):
        msg = OWNEvent.parse("*5*3**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_battery_fault(self):
        msg = OWNEvent.parse("*5*4**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_battery_ok(self):
        msg = OWNEvent.parse("*5*5**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_no_network(self):
        msg = OWNEvent.parse("*5*6**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_network_present(self):
        msg = OWNEvent.parse("*5*7**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_disengage(self):
        msg = OWNEvent.parse("*5*9**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_battery_unloads(self):
        msg = OWNEvent.parse("*5*10**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_active_zone(self):
        msg = OWNEvent.parse("*5*11*#1##")
        assert isinstance(msg, OWNAlarmEvent)
        # A zone dump must not move the panel.
        assert msg.is_active is False
        assert msg.is_armed_home is False
        assert msg.is_zone_active is True

    def test_alarm_system_active_is_active(self):
        assert OWNEvent.parse("*5*11**##").is_active is True
        assert OWNEvent.parse("*5*1*0##").is_active is True
        # No capture shows a system-level WHAT 11, so it never means "home".
        assert OWNEvent.parse("*5*11*0##").is_armed_home is False
        assert OWNEvent.parse("*5*11*0##").is_active is True
        assert OWNEvent.parse("*5*8*#3##").is_engaged is False
        assert OWNEvent.parse("*5*8*0##").is_engaged is True

    @pytest.mark.parametrize("frame", ["*5*1*##", "*5*1**##", "*5*8*##"])
    def test_alarm_broadcast_spellings(self, frame):
        from OWNd.message import OWNMessage

        for msg in (OWNMessage.parse(frame), OWNEvent.parse(frame)):
            assert isinstance(msg, OWNAlarmEvent)
            assert msg.general is True

    @pytest.mark.parametrize("frame", ["*5*1**##", "*5*1*0##"])
    def test_alarm_system_address_is_one_identity(self, frame):
        msg = OWNEvent.parse(frame)
        assert msg.where == "0"
        assert msg.unique_id == "5-0"

    def test_empty_where_stays_distinct_from_the_panel(self):
        """A gateway without a panel dumps *5*9*## on the poll; a panel says *5*9*0##."""
        msg = OWNEvent.parse("*5*9*##")
        assert msg.where == ""
        assert msg.general is True

    def test_empty_where_is_alarm_only(self):
        from OWNd.message import OWNMessage

        assert OWNMessage.parse("*1*1*##") is None

    def test_alarm_reset_technical(self):
        msg = OWNEvent.parse("*5*13**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_no_reception(self):
        msg = OWNEvent.parse("*5*14**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_tampering(self):
        msg = OWNEvent.parse("*5*16**##")
        assert isinstance(msg, OWNAlarmEvent)
        assert msg.is_alarm is True

    def test_alarm_anti_panic(self):
        msg = OWNEvent.parse("*5*17**##")
        assert isinstance(msg, OWNAlarmEvent)
        assert msg.is_alarm is True

    def test_alarm_non_active_zone(self):
        msg = OWNEvent.parse("*5*18*#1##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_start_programming(self):
        msg = OWNEvent.parse("*5*26**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_stop_programming(self):
        msg = OWNEvent.parse("*5*27**##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_silent(self):
        msg = OWNEvent.parse("*5*31**##")
        assert isinstance(msg, OWNAlarmEvent)
        assert msg.is_alarm is True

    def test_alarm_zone_c(self):
        """Zone #12 maps to 'c'."""
        msg = OWNEvent.parse("*5*1*#12##")
        assert isinstance(msg, OWNAlarmEvent)
        assert msg.zone == "c"

    def test_alarm_zone_f(self):
        """Zone #15 maps to 'f'."""
        msg = OWNEvent.parse("*5*1*#15##")
        assert isinstance(msg, OWNAlarmEvent)
        assert msg.zone == "f"

    def test_alarm_sensor_in_input_zone(self):
        """Zone 0 + sensor ID."""
        msg = OWNEvent.parse("*5*1*01##")
        assert isinstance(msg, OWNAlarmEvent)

    def test_alarm_control_panel(self):
        """Single digit where = control panel."""
        msg = OWNEvent.parse("*5*1*1##")
        assert isinstance(msg, OWNAlarmEvent)


# ── Aux Event Edge Cases ──────────────────────────────────────────────────

class TestAuxEdgeCases:
    def test_aux_stop(self):
        msg = OWNEvent.parse("*9*3*1##")
        assert isinstance(msg, OWNAuxEvent)
        assert msg.state_code == 3

    def test_aux_up(self):
        msg = OWNEvent.parse("*9*4*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_down(self):
        msg = OWNEvent.parse("*9*5*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_enabled(self):
        msg = OWNEvent.parse("*9*6*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_disabled(self):
        msg = OWNEvent.parse("*9*7*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_reset_gen(self):
        msg = OWNEvent.parse("*9*8*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_reset_bi(self):
        msg = OWNEvent.parse("*9*9*1##")
        assert isinstance(msg, OWNAuxEvent)

    def test_aux_reset_tri(self):
        msg = OWNEvent.parse("*9*10*1##")
        assert isinstance(msg, OWNAuxEvent)


# ── CEN+ Event Edge Cases ────────────────────────────────────────────────

class TestCENPlusEdgeCases:
    def test_slow_rotated_cw(self):
        msg = OWNEvent.parse("*25*25#1*21##")
        assert isinstance(msg, OWNCENPlusEvent)
        assert msg.is_slowly_turned_cw is True

    def test_quickly_rotated_cw(self):
        msg = OWNEvent.parse("*25*26#1*21##")
        assert isinstance(msg, OWNCENPlusEvent)
        assert msg.is_quickly_turned_cw is True

    def test_slowly_rotated_ccw(self):
        msg = OWNEvent.parse("*25*27#1*21##")
        assert isinstance(msg, OWNCENPlusEvent)
        assert msg.is_slowly_turned_ccw is True

    def test_quickly_rotated_ccw(self):
        msg = OWNEvent.parse("*25*28#1*21##")
        assert isinstance(msg, OWNCENPlusEvent)
        assert msg.is_quickly_turned_ccw is True


# ── Scene Event Edge Cases & Commands ─────────────────────────────────────

class TestSceneEdgeCases:
    def test_unknown_state(self):
        msg = OWNEvent.parse("*17*99*1##")
        assert isinstance(msg, OWNSceneEvent)
        assert msg.is_on is None
        assert msg.is_enabled is None
        assert msg.human_readable_log == "Scene 1 is unknown (99)."

    def test_scene_command_builders_and_properties(self):
        # Start
        cmd_start = OWNSceneCommand.start("1")
        assert str(cmd_start) == "*17*1*1##"
        assert cmd_start.action == 1
        assert cmd_start.scenario == "1"
        assert cmd_start.scene == "1"
        assert cmd_start.human_readable_log == "Starting scene 1."

        # Stop
        cmd_stop = OWNSceneCommand.stop(2)
        assert str(cmd_stop) == "*17*2*2##"
        assert cmd_stop.action == 2
        assert cmd_stop.scenario == "2"
        assert cmd_stop.scene == "2"
        assert cmd_stop.human_readable_log == "Stopping scene 2."

        # Enable
        cmd_en = OWNSceneCommand.enable("3")
        assert str(cmd_en) == "*17*3*3##"
        assert cmd_en.action == 3
        assert cmd_en.scenario == "3"
        assert cmd_en.scene == "3"
        assert cmd_en.human_readable_log == "Enabling scene 3."

        # Disable
        cmd_dis = OWNSceneCommand.disable(4)
        assert str(cmd_dis) == "*17*4*4##"
        assert cmd_dis.action == 4
        assert cmd_dis.scenario == "4"
        assert cmd_dis.scene == "4"
        assert cmd_dis.human_readable_log == "Disabling scene 4."

        # Status specific
        cmd_st = OWNSceneCommand.status("10")
        assert str(cmd_st) == "*#17*10##"
        assert cmd_st.action is None
        assert cmd_st.scenario == "10"
        assert cmd_st.scene == "10"
        assert cmd_st.human_readable_log == "Requesting status of scene 10."

        # Status 0 (general)
        cmd_st0 = OWNSceneCommand.status(0)
        assert str(cmd_st0) == "*#17*0##"
        assert cmd_st0.human_readable_log == "Requesting status of scene 0."

        # None / empty WHERE: the page has no bare *#17## and the firmware
        # oracle NACKs it on all 12 emulated gateways (own-firmware-oracle
        # `scenario-who17`), so the builder raises instead of emitting it.
        with pytest.raises(ValueError, match="non-empty"):
            OWNSceneCommand.status(None)
        with pytest.raises(ValueError, match="non-empty"):
            OWNSceneCommand.status("")

    def test_scene_command_parse(self):
        c1 = OWNCommand.parse("*17*1*10##")
        assert isinstance(c1, OWNSceneCommand)
        assert c1.action == 1
        assert c1.scenario == "10"
        assert c1.human_readable_log == "Starting scene 10."

        c2 = OWNCommand.parse("*17*2*10##")
        assert isinstance(c2, OWNSceneCommand)
        assert c2.action == 2
        assert c2.human_readable_log == "Stopping scene 10."

        c3 = OWNCommand.parse("*17*3*10##")
        assert isinstance(c3, OWNSceneCommand)
        assert c3.action == 3
        assert c3.human_readable_log == "Enabling scene 10."

        c4 = OWNCommand.parse("*17*4*10##")
        assert isinstance(c4, OWNSceneCommand)
        assert c4.action == 4
        assert c4.human_readable_log == "Disabling scene 10."

        cs = OWNCommand.parse("*#17*10##")
        assert isinstance(cs, OWNSceneCommand)
        assert cs.action is None
        assert cs.scenario == "10"
        assert cs.human_readable_log == "Requesting status of scene 10."

        cg = OWNCommand.parse("*#17##")
        assert isinstance(cg, OWNSceneCommand)
        assert cg.action is None
        assert cg.scenario is None
        assert cg.human_readable_log == "Requesting global scene status."

        c_unknown = OWNSceneCommand("*17*99*10##")
        assert c_unknown.action == 99
        assert c_unknown.human_readable_log == "*17*99*10##"

    def test_scene_roundtrip_and_events(self):
        # Roundtrip start
        cmd_start = OWNSceneCommand.start("1")
        evt_start = OWNEvent.parse(str(cmd_start))
        assert isinstance(evt_start, OWNSceneEvent)
        assert evt_start.is_on is True
        assert evt_start.scenario == "1"
        assert evt_start.scene == "1"
        assert evt_start.human_readable_log == "Scene 1 is started."

        # Roundtrip stop
        cmd_stop = OWNSceneCommand.stop("1")
        evt_stop = OWNEvent.parse(str(cmd_stop))
        assert isinstance(evt_stop, OWNSceneEvent)
        assert evt_stop.is_on is False
        assert evt_stop.human_readable_log == "Scene 1 is stopped."

        # Roundtrip enable
        cmd_en = OWNSceneCommand.enable("1")
        evt_en = OWNEvent.parse(str(cmd_en))
        assert isinstance(evt_en, OWNSceneEvent)
        assert evt_en.is_enabled is True
        assert evt_en.human_readable_log == "Scene 1 is enabled."

        # Roundtrip disable
        cmd_dis = OWNSceneCommand.disable("1")
        evt_dis = OWNEvent.parse(str(cmd_dis))
        assert isinstance(evt_dis, OWNSceneEvent)
        assert evt_dis.is_enabled is False
        assert evt_dis.human_readable_log == "Scene 1 is disabled."

    def test_scene_dimension_events(self):
        dim40 = OWNEvent.parse("*#17*1*40*1##")
        assert isinstance(dim40, OWNSceneEvent)
        assert dim40.dimension == 40
        assert dim40.scenario == "1"
        assert dim40.scene == "1"
        assert dim40.is_on is None
        assert dim40.is_enabled is None
        assert dim40.human_readable_log == "Scene 1 state report (dimension 40)."

        dim41 = OWNEvent.parse("*#17*1*41*0##")
        assert isinstance(dim41, OWNSceneEvent)
        assert dim41.dimension == 41
        assert dim41.human_readable_log == "Scene 1 error report (dimension 41)."

        dim99 = OWNEvent.parse("*#17*1*99*0##")
        assert isinstance(dim99, OWNSceneEvent)
        assert dim99.dimension == 99
        assert dim99.human_readable_log == "Scene 1 dimension 99 report."

        # Bare status request frame parsed as event preserves raw log
        bare_status = OWNEvent.parse("*#17*1##")
        assert isinstance(bare_status, OWNSceneEvent)
        assert bare_status.human_readable_log == "*#17*1##"


# ── Gateway Device Types ──────────────────────────────────────────────────

class TestGatewayDeviceTypes:
    def test_mhserver(self):
        msg = OWNEvent.parse("*#13**15*2##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_f452(self):
        msg = OWNEvent.parse("*#13**15*6##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_f452v(self):
        msg = OWNEvent.parse("*#13**15*7##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_mhserver2(self):
        msg = OWNEvent.parse("*#13**15*11##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_h4684(self):
        msg = OWNEvent.parse("*#13**15*13##")
        assert isinstance(msg, OWNGatewayEvent)
        assert msg.device_type == "H4684"

        for code in ("13", "23"):
            evt = OWNEvent.parse(f"*#13**15*{code}##")
            assert isinstance(evt, OWNGatewayEvent)
            assert evt.device_type == "H4684"

        evt_lgr = OWNEvent.parse("*#13**15*20##")
        assert isinstance(evt_lgr, OWNGatewayEvent)
        assert evt_lgr.device_type == "LGRH4684"

        evt_lgrmh = OWNEvent.parse("*#13**15*19##")
        assert isinstance(evt_lgrmh, OWNGatewayEvent)
        assert evt_lgrmh.device_type == "LGRMH200"

    def test_who1013_h4684_diagnostics(self):
        for code in ("19", "29"):
            evt = OWNEvent.parse(f"*#1013**1*{code}##")
            assert isinstance(evt, OWNGatewayDiagnosticEvent)
            assert evt.device_type == "H4684"
            assert evt.object_model == code

        evt_lgr = OWNEvent.parse("*#1013**1*26##")
        assert isinstance(evt_lgr, OWNGatewayDiagnosticEvent)
        assert evt_lgr.device_type == "LGRH4684"
        assert evt_lgr.object_model == "26"

        evt_fip = OWNEvent.parse("*#1013**1*23##")
        assert isinstance(evt_fip, OWNGatewayDiagnosticEvent)
        assert evt_fip.device_type == "INTERF2FIP"
        assert evt_fip.object_model == "23"

        # 4-field WHO 1013 response
        evt = OWNEvent.parse("*#1013**1*19*15*5*0##")
        assert isinstance(evt, OWNGatewayDiagnosticEvent)
        assert evt.device_type == "H4684"
        assert evt.object_model == "19"
        assert evt.n_conf == "15"
        assert evt.brand == "5"
        assert evt.line == "0"

        # 2-field and 3-field WHO 1013 responses
        evt2 = OWNEvent.parse("*#1013**1*19*15##")
        assert isinstance(evt2, OWNGatewayDiagnosticEvent)
        assert evt2.object_model == "19"
        assert evt2.n_conf == "15"
        assert evt2.brand is None
        assert evt2.line is None

        evt3 = OWNEvent.parse("*#1013**1*19*15*5##")
        assert isinstance(evt3, OWNGatewayDiagnosticEvent)
        assert evt3.object_model == "19"
        assert evt3.n_conf == "15"
        assert evt3.brand == "5"
        assert evt3.line is None

        # F450 (modobj 52, OWN-DEV-0138) and F460 (modobj 132, OWN-DEV-0207)
        evt_f450 = OWNEvent.parse("*#1013**1*52*15*1*0##")
        assert isinstance(evt_f450, OWNGatewayDiagnosticEvent)
        assert evt_f450.device_type == "F450"
        assert evt_f450.object_model == "52"

        evt_f460 = OWNEvent.parse("*#1013**1*132*15*5*0##")
        assert isinstance(evt_f460, OWNGatewayDiagnosticEvent)
        assert evt_f460.device_type == "F460"
        assert evt_f460.object_model == "132"

        # Non-empty WHERE frames belong to remote SCS devices or Gen 2/3 libdiag.so
        # D2S8E basicDiagnostics (WHERE="0") and must NOT be misclassified as local
        # gateway identity.
        for remote_frame in ("*#1013*260*1*19*15*5*0##", "*#1013*0*1*10*20*30##"):
            evt_remote = OWNEvent.parse(remote_frame)
            assert isinstance(evt_remote, OWNGatewayDiagnosticEvent)
            assert evt_remote.device_type is None
            assert evt_remote.object_model is None
            assert evt_remote.n_conf is None
            assert evt_remote.brand is None
            assert evt_remote.line is None

        # Unknown object model
        evt_unk = OWNEvent.parse("*#1013**1*999##")
        assert isinstance(evt_unk, OWNGatewayDiagnosticEvent)
        assert evt_unk.device_type == "Unknown (999)"
        assert evt_unk.object_model == "999"

        # Non-dimension 1 event (dimension != 1 branch coverage)
        evt_other_dim = OWNEvent.parse("*#1013**99*1##")
        assert isinstance(evt_other_dim, OWNGatewayDiagnosticEvent)
        assert evt_other_dim.device_type is None
        assert evt_other_dim.object_model is None
        assert evt_other_dim.n_conf is None
        assert evt_other_dim.brand is None
        assert evt_other_dim.line is None

        # Empty dimension value
        evt_empty = OWNGatewayDiagnosticEvent("*#1013**1##")
        assert evt_empty.device_type is None
        assert evt_empty.object_model is None

        # Diagnostic command parser
        cmd = OWNCommand.parse("*#1013**1##")
        assert isinstance(cmd, OWNGatewayDiagnosticCommand)

    def test_f454(self):
        msg = OWNEvent.parse("*#13**15*200##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_unknown_device(self):
        msg = OWNEvent.parse("*#13**15*99##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_gateway_time_no_timezone(self):
        """Timezone field empty."""
        msg = OWNEvent.parse("*#13**0*12*30*45*##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_gateway_time_negative_tz(self):
        """Timezone with leading 1 = negative."""
        msg = OWNEvent.parse("*#13**0*12*30*45*105##")
        assert isinstance(msg, OWNGatewayEvent)

    def test_gateway_datetime_no_tz(self):
        msg = OWNEvent.parse("*#13**22*12*14*58**03*15*04*2026##")
        assert isinstance(msg, OWNGatewayEvent)


# ── Energy Event Edge Cases ───────────────────────────────────────────────

class TestEnergyEdgeCases:
    def test_energy_sensor_7x(self):
        """Sensors starting with 7 are also valid."""
        msg = OWNEvent.parse("*#18*71*113*500##")
        assert isinstance(msg, OWNEnergyEvent)
        assert msg.active_power == 500

    def test_energy_invalid_sensor(self):
        """Sensors not starting with 5 or 7 trigger early return in __init__.
        This is an upstream quirk: __init__ returns None which is silently ignored."""
        msg = OWNEvent.parse("*#18*31*113*500##")
        assert isinstance(msg, OWNEnergyEvent)
        # _type attribute is never set due to early return - upstream bug
        assert not hasattr(msg, '_type') or msg._type is None

    def test_energy_command_duration_clamp(self):
        """Duration > 255 should be clamped."""
        cmd = OWNEnergyCommand.start_sending_instant_power("51", 999)
        assert "255" in str(cmd)


# ── Lighting Edge Cases ──────────────────────────────────────────────────

class TestLightingEdgeCases:
    def test_brightness_dim4(self):
        """Dimension 4 carries the same LEVEL100 level; its trailing value is
        status_speed and stays on transition as before (dimensions.md
        "DIMENSION 4 - 100-level status")."""
        msg = OWNEvent.parse("*#1*21*4*150*5##")
        assert isinstance(msg, OWNLightingEvent)
        assert msg.brightness == 50
        assert msg.status_level == 50
        assert msg.status_speed == 5
        assert msg.transition == 5

    def test_timer_dimension(self):
        """Dimension 2 = time value."""
        msg = OWNEvent.parse("*#1*21*2*1*30*0##")
        assert isinstance(msg, OWNLightingEvent)
        assert msg.timer == 5400  # 1*3600 + 30*60

    def test_flash_invalid_frequency(self):
        """Invalid frequency should default to 0.5."""
        cmd = OWNLightingCommand.flash("21", _freqency=-1)
        assert str(cmd) == "*1*20*21##"

    def test_switch_on_invalid_transition(self):
        """Transition out of range should use simple command."""
        cmd = OWNLightingCommand.switch_on("21", _transition=300)
        assert str(cmd) == "*1*1*21##"

    def test_switch_off_invalid_transition(self):
        cmd = OWNLightingCommand.switch_off("21", _transition=-1)
        assert str(cmd) == "*1*0*21##"

    def test_set_brightness_negative_transition(self):
        """Negative transition should default to 0."""
        cmd = OWNLightingCommand.set_brightness("21", _level=50, _transition=-5)
        assert "*0##" in str(cmd)

    def test_hsv_out_of_range_ignored(self):
        """Out-of-range HSV values should not set invalid hs/rgb tuples."""
        evt = OWNLightingEvent("*#1*21*12*400*50*50##")
        assert evt.hs is None
        assert evt.rgb is None
        evt_bad = OWNLightingEvent("*#1*21*12**50*50##")
        assert evt_bad.hs is None
        cmd = OWNLightingCommand("*#1*21*#12*180*50*200##")
        assert cmd.hs is None


# ── Automation Edge Cases ─────────────────────────────────────────────────

class TestAutomationEdgeCases:
    def test_cover_opening_state13(self):
        """State 13 is also opening from position."""
        msg = OWNEvent.parse("*#2*21*10*13*50*0*0##")
        assert isinstance(msg, OWNAutomationEvent)
        assert msg.is_opening is True

    def test_cover_closing_state14(self):
        """State 14 is also closing from position."""
        msg = OWNEvent.parse("*#2*21*10*14*50*0*0##")
        assert isinstance(msg, OWNAutomationEvent)
        assert msg.is_closing is True

    def test_set_shutter_level_bounds(self):
        """Shutter level outside 0..100 must raise ValueError."""
        for bad in (-1, 101):
            with pytest.raises(ValueError, match="shutter level must be between 0 and 100"):
                OWNAutomationCommand.set_shutter_level("21", bad)
        for bad_where in ("", "   ", "21*1"):
            with pytest.raises(ValueError, match="where must be a non-empty address without '\\*'"):
                OWNAutomationCommand.set_shutter_level(bad_where, 50)


# ── AV Command Edge Cases ─────────────────────────────────────────────────

class TestAVEdgeCases:
    def test_receive_video_4xxx(self):
        """Camera ID >= 4000 extracts from where."""
        cmd = OWNAVCommand.receive_video("4005")
        assert cmd is not None

    def test_receive_video_invalid(self):
        """Camera ID in invalid range or non-numeric returns None."""
        assert OWNAVCommand.receive_video("5000") is None
        assert OWNAVCommand.receive_video(-1) is None
        assert OWNAVCommand.receive_video("invalid") is None
        assert OWNAVCommand.receive_video("") is None


# ── Command Parse Additional WHO Coverage ─────────────────────────────────

class TestCommandParseWHOCoverage:
    """Cover the remaining WHO dispatch branches in OWNCommand.parse."""

    def test_who3_charges(self):
        cmd = OWNCommand.parse("*3*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who5_alarm(self):
        cmd = OWNCommand.parse("*5*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who6_vdes(self):
        cmd = OWNCommand.parse("*6*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who7_av(self):
        cmd = OWNCommand.parse("*7*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who9_aux(self):
        cmd = OWNCommand.parse("*9*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who14(self):
        cmd = OWNCommand.parse("*14*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who15_cen(self):
        cmd = OWNCommand.parse("*15*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who17_scene(self):
        cmd = OWNCommand.parse("*17*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who22(self):
        cmd = OWNCommand.parse("*22*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who24(self):
        cmd = OWNCommand.parse("*24*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who25_cenplus(self):
        cmd = OWNCommand.parse("*25*1*21##")
        assert isinstance(cmd, OWNCommand)

    def test_who_over_1000(self):
        cmd = OWNCommand.parse("*1001*1*21##")
        assert isinstance(cmd, OWNCommand)


# ── Gateway Command Edge Cases ────────────────────────────────────────────

class TestGatewayCommandEdgeCases:
    def test_set_date_to_today(self):
        cmd = OWNGatewayCommand.set_date_to_today("Europe/Brussels")
        assert cmd is not None
        assert "*#13**#1*" in str(cmd)

    def test_set_time_to_now(self):
        cmd = OWNGatewayCommand.set_time_to_now("Europe/Brussels")
        assert cmd is not None
        assert "*#13**#0*" in str(cmd)

    def test_gateway_command_date(self):
        cmd = OWNCommand.parse("*#13**#1*03*15*04*2026##")
        assert isinstance(cmd, OWNGatewayCommand)

    def test_gateway_command_datetime(self):
        cmd = OWNCommand.parse("*#13**#22*12*14*58*000*03*15*04*2026##")
        assert isinstance(cmd, OWNGatewayCommand)

    def test_gateway_command_time_negative_tz(self):
        """Timezone starting with 1 = negative offset."""
        cmd = OWNCommand.parse("*#13**#0*12*30*45*105*##")
        assert isinstance(cmd, OWNGatewayCommand)

    def test_gateway_command_time_no_tz(self):
        cmd = OWNCommand.parse("*#13**#0*12*30*45**##")
        assert isinstance(cmd, OWNGatewayCommand)


# ── Exhaustive Message Edge Coverage ──────────────────────────────────────

class TestMoreEdgeCoverage:
    """Target remaining uncovered branches in ownd/message.py."""

    def test_message_properties_and_family(self):
        msg_event = OWNMessage.parse("*1*1*21##")
        assert msg_event.is_event is True
        assert msg_event.is_command is False
        assert msg_event.is_request is False
        assert msg_event.is_translation is False
        assert msg_event.entity == "1-21"
        assert msg_event.unique_id == "1-21"
        assert repr(msg_event) == "*1*1*21##"

        msg_cmd = OWNMessage("*#1*21*#1*150*0##")
        assert msg_cmd.is_command is True

        msg_req = OWNMessage("*#1*21##")
        assert msg_req.is_request is True

        msg_trans = OWNMessage("*1*1000*21##")
        assert msg_trans.is_translation is True

        # Test unique_id with interface
        msg_iface = OWNMessage.parse("*1*1*21#4#02##")
        assert msg_iface.unique_id == "1-21#4#02"

        # Test event_content
        ec = msg_iface.event_content
        assert ec["who"] == 1
        assert ec["where"] == "21"
        assert ec["interface"] == "02"

        # event_content with dimensions and where_param
        msg_dim = OWNMessage.parse("*#4*1#1#99*1*0215##")
        ec_dim = msg_dim.event_content
        assert ec_dim["dimension"] == 1
        assert "dimension values" in ec_dim

    def test_message_routing_scopes(self):
        # is_general
        gen = OWNMessage.parse("*1*1*0##")
        assert gen.is_general is True
        not_gen = OWNMessage.parse("*1*1*21##")
        assert not_gen.is_general is False
        who4 = OWNMessage.parse("*4*1*0##")
        assert who4.is_general is False

        # is_group and group property
        grp = OWNMessage.parse("*1*1*#3##")
        assert grp.is_group is True
        assert grp.group == 3
        assert not_gen.is_group is False
        assert not_gen.group is None
        assert who4.is_group is False

        # is_area and area property
        area_00 = OWNMessage.parse("*1*1*00##")
        assert area_00.is_area is True
        assert area_00.area == 0

        area_100 = OWNMessage.parse("*1*1*100##")
        assert area_100.is_area is True
        assert area_100.area == 10

        area_single = OWNMessage.parse("*1*1*5##")
        assert area_single.is_area is True
        assert area_single.area == 5

        area_invalid = OWNMessage("*1*1*abc##")
        assert area_invalid.is_area is False
        assert area_invalid.area is None
        assert who4.is_area is False

    def test_lighting_automation_edge_properties(self):
        light = OWNLightingEvent("*1*1*21##")
        assert light.transition is None

        auto = OWNAutomationEvent("*2*1*21##")
        assert auto.state == 1

    def test_heating_edge_properties(self):
        heat_z0 = OWNHeatingEvent("*#4*#0*0*0215##")
        assert heat_z0.unique_id == "4-#0"

        heat_sensor = OWNHeatingEvent("*#4*101*0*0215##")
        assert heat_sensor.unique_id == "4-101"
        assert heat_sensor._sensor == 1

        heat_z1 = OWNHeatingEvent("*#4*1*0*0215##")
        assert heat_z1.unique_id == "4-1"
        assert heat_z1.is_active() is None
        assert heat_z1.is_heating() is None
        assert heat_z1.is_cooling() is None

    def test_alarm_edge_properties(self):
        alarm = OWNAlarmEvent("*5*1*1##")
        assert alarm.sensor is None

    def test_scene_edge_properties(self):
        scen = OWNSceneEvent("*0*1*21##")
        assert scen.scenario == "21"
        assert scen.state == 1

    def test_energy_event_dimensions(self):
        # 511 hourly consumption
        msg_hourly = OWNEnergyEvent("*#18*51#0*511#10#15*1*50##")
        assert msg_hourly.hourly_consumption["value"] == 50
        assert msg_hourly.human_readable_log is not None

        # 511 daily consumption
        msg_daily = OWNEnergyEvent("*#18*51#0*511#10#15*25*500##")
        assert msg_daily.daily_consumption["value"] == 500

        # 513 daily consumption
        msg_513 = OWNEnergyEvent("*#18*51#0*513#10*20*150##")
        assert msg_513.daily_consumption["value"] == 150

        # 514 daily consumption
        msg_514 = OWNEnergyEvent("*#18*51#0*514#10*20*250##")
        assert msg_514.daily_consumption["value"] == 250

        # 52 monthly consumption
        msg_monthly = OWNEnergyEvent("*#18*51#0*52#26#10*100##")
        assert msg_monthly.monthly_consumption["value"] == 100

        # 53 current month consumption
        msg_cur_m = OWNEnergyEvent("*#18*51#0*53*100##")
        assert msg_cur_m.current_month_partial_consumption == 100

    def test_dry_contact_edge_properties(self):
        dry_on = OWNDryContactEvent("*25*31#1*51##")
        assert dry_on.is_on is True
        assert dry_on.is_detection is True
        assert "detected ON" in dry_on.human_readable_log

        dry_off = OWNDryContactEvent("*25*30#0*51##")
        assert dry_off.is_on is False
        assert dry_off.is_detection is False
        assert "reported OFF" in dry_off.human_readable_log

        cmd = OWNDryContactCommand.status("1")
        assert "*#25*1##" in str(cmd)

    def test_cen_plus_edge_properties(self):
        cen = OWNCENPlusEvent("*25*21#1*51##")
        assert cen.human_readable_log is not None

    def test_sound_edge_cases(self):
        snd_src = OWNSoundEvent("*16*5*101##")
        assert "Audio Source 1 received command" in snd_src.human_readable_log

        snd_dim_err = OWNSoundEvent("*#16*1*1*##")
        assert snd_dim_err._volume is None

        cmd_cycle = OWNSoundCommand.source_cycle()
        assert "*16*23*100##" in str(cmd_cycle)

    def test_heating_command_central_local(self):
        cmd = OWNHeatingCommand.set_temperature("#0#2", 21.0, CLIMATE_MODE_HEAT)
        assert "*#4*#0#2*#14*0210*1##" in str(cmd)

    def test_gateway_broadcasting_no_tz(self):
        # Empty tz field in dimension 22
        cmd = OWNGatewayCommand("*#13**#22*12*14*58**03*15*04*2026##")
        assert cmd._timezone == ""

    def test_energy_commands(self):
        now = datetime.date.today()
        c_hourly = OWNEnergyCommand.get_hourly_consumption("51", now)
        assert c_hourly is not None

        c_hourly_old = OWNEnergyCommand.get_hourly_consumption("51", datetime.date(2000, 1, 1))
        assert c_hourly_old is None

        c_part_d = OWNEnergyCommand.get_partial_daily_consumption("51")
        assert c_part_d is not None

        c_daily = OWNEnergyCommand.get_daily_consumption("51", now.year, now.month)
        assert c_daily is not None

        c_daily_future = OWNEnergyCommand.get_daily_consumption("51", now.year + 2, 1)
        assert c_daily_future is None

        c_daily_too_old = OWNEnergyCommand.get_daily_consumption("51", now.year - 5, 1)
        assert c_daily_too_old is None

        c_part_m = OWNEnergyCommand.get_partial_monthly_consumption("51")
        assert c_part_m is not None

        c_month = OWNEnergyCommand.get_monthly_consumption("51", 2026, 3)
        assert c_month is not None

        c_tot = OWNEnergyCommand.get_total_consumption("51")
        assert c_tot is not None

    def test_signaling_methods(self):
        ack = OWNSignaling("*#*1##")
        assert ack.is_ack() is True
        assert ack.is_nack() is False
        assert ack.is_nonce() is False
        assert ack.is_sha() is False
        assert ack.nonce is None
        assert ack.sha_version is None

        nack = OWNSignaling("*#*0##")
        assert nack.is_nack() is True

        nonce = OWNSignaling("*#1234567890##")
        if nonce.is_nonce():
            assert nonce.nonce is not None

        sha = OWNSignaling("*98*1##")
        assert sha.is_sha() is True
        assert sha.is_sha_1() is True
        assert sha.is_sha_256() is False

        sha256 = OWNSignaling("*98*2##")
        assert sha256.is_sha_256() is True
        assert sha256.sha_version == "2"

    def test_remaining_message_edges(self):
        # 1. sha_version on non-sha
        ack = OWNSignaling("*#*1##")
        assert ack.sha_version is None

        # 2. event_content with interface & extra where params (line 248)
        msg1 = OWNEvent.parse("*1*1*21#4#01#99##")
        if msg1:
            d1 = msg1.event_content
            assert "where parameters" in d1

        # 3. event_content with what params (line 254)
        msg2 = OWNEvent.parse("*1*1#10*21##")
        if msg2:
            d2 = msg2.event_content
            assert "what parameters" in d2

        # 4. event_content with dimension params (line 258)
        msg3 = OWNEvent.parse("*#4*1*#14#1*0220##")
        if msg3:
            d3 = msg3.event_content
            assert "dimension parameters" in d3

        # 5. is_area ValueError handling
        msg_va = OWNEvent("*1*1*1##")
        msg_va._where = "A"
        assert msg_va.is_area is False

        # 6. Energy dimension 511 with date in past and leap year ValueError
        past_511 = OWNEnergyEvent.parse("*#18*71*511#1#1*1*100##")
        assert past_511 is not None
        assert past_511._type is not None

        # Feb 29 in leap year 2024 with today Jan 1 -> _raw_message_date in future -> 2023-02-29 raises ValueError
        real_date = datetime.date

        class MockDate(real_date):
            @classmethod
            def today(cls):
                return real_date(2024, 1, 1)

        with patch("OWNd.message.datetime.date", MockDate):
            leap_err = OWNEnergyEvent.parse("*#18*71*511#2#29*1*100##")
            assert leap_err is not None
            assert getattr(leap_err, "_type", None) is None

        class MidYearDate(real_date):
            @classmethod
            def today(cls):
                return real_date(2024, 6, 15)

        with patch("OWNd.message.energy.datetime.date", MidYearDate):
            # 7. Energy dimension 513 future (1417-1421) and past (1436-1440)
            future_513 = OWNEnergyEvent.parse("*#18*71*513#12*1*100##")
            assert future_513 is not None
            assert future_513._type is not None
            past_513 = OWNEnergyEvent.parse("*#18*71*513#1*1*100##")
            assert past_513 is not None
            assert past_513._type is not None

            # 8. Energy dimension 514 future (1424-1428), past (1430-1434), and invalid day in 513 (1441-1442)
            future_514 = OWNEnergyEvent.parse("*#18*71*514#12*1*100##")
            assert future_514 is not None
            assert future_514._type is not None
            past_514 = OWNEnergyEvent.parse("*#18*71*514#1*1*100##")
            assert past_514 is not None
            assert past_514._type is not None
            invalid_513 = OWNEnergyEvent.parse("*#18*71*513#1*32*100##")
            assert getattr(invalid_513, "_type", None) is None

        # 9. Gateway date dimension 22 without timezone (line 1998)
        gw_cmd_no_tz = OWNGatewayCommand("*#13**#22*12*14*58**03*15*04*2026##")
        assert gw_cmd_no_tz._timezone == ""
        gw_evt_no_tz = OWNGatewayEvent("*#13**22*12*14*58**03*15*04*2026##")
        assert gw_evt_no_tz._timezone == ""

        # 10. OWNEnergyCommand get_daily_consumption branches (lines 2174, 2180, 2182, 2184, 2186)
        now = datetime.date.today()
        # Future date -> None
        assert OWNEnergyCommand.get_daily_consumption("1", now.year + 1, 1) is None
        # Within last year
        cmd_1y = OWNEnergyCommand.get_daily_consumption("71", now.year, now.month)
        if cmd_1y:
            assert "*18*59#" in str(cmd_1y)
        # Between 1 and 2 years ago
        month_15_ago = (now.month - 3) if now.month > 3 else (now.month + 9)
        year_15_ago = now.year - 1 if now.month > 3 else now.year - 2
        cmd_2y = OWNEnergyCommand.get_daily_consumption("1", year_15_ago, month_15_ago)
        assert cmd_2y is not None
        assert "*18*510#" in str(cmd_2y)
        # Older than 2 years -> None
        assert OWNEnergyCommand.get_daily_consumption("1", now.year - 3, 1) is None


class TestProtocolFixesAudit:
    """Tests covering OpenWebNet protocol fixes and enhancements."""

    def test_who25_routing_and_bounds_safety(self):
        # Dry contact with address starting with '2'
        evt_dc_21 = OWNEvent.parse("*25*31*21##")
        assert isinstance(evt_dc_21, OWNDryContactEvent)
        assert evt_dc_21.is_on is True
        assert evt_dc_21.sensor == "21"

        evt_dc_2 = OWNEvent.parse("*25*32*2##")
        assert isinstance(evt_dc_2, OWNDryContactEvent)
        assert evt_dc_2.is_on is False
        assert evt_dc_2.sensor == "2"

        # CEN+ with WHAT between 21 and 28
        evt_cp_short = OWNEvent.parse("*25*21#1*21##")
        assert isinstance(evt_cp_short, OWNCENPlusEvent)
        assert evt_cp_short.is_short_pressed is True
        assert evt_cp_short.push_button == 1

        evt_cp_ccw = OWNEvent.parse("*25*28#2*21##")
        assert isinstance(evt_cp_ccw, OWNCENPlusEvent)
        assert evt_cp_ccw.is_quickly_turned_ccw is True
        assert evt_cp_ccw.push_button == 2

        # Malformed CEN+ without _what_param does not crash with IndexError
        evt_cp_empty_param = OWNCENPlusEvent("*25*21*21##")
        assert evt_cp_empty_param.push_button == 0

        # Dry contact without _what_param does not crash
        evt_dc_empty_param = OWNDryContactEvent("*25*31*21##")
        assert evt_dc_empty_param.is_detection is True

        # Status request for WHO=25
        cmd_dc_status = OWNCommand.parse("*#25*21##")
        assert isinstance(cmd_dc_status, OWNDryContactCommand)
        assert str(cmd_dc_status) == "*#25*21##"

    def test_where_less_status_requests(self):
        # WHO=5 without WHERE
        msg_alarm_global = OWNMessage.parse("*#5##")
        assert isinstance(msg_alarm_global, OWNAlarmCommand)
        assert msg_alarm_global.where is None
        assert msg_alarm_global.unique_id == "5"

        # WHO=9 without WHERE
        msg_aux_global = OWNMessage.parse("*#9##")
        assert isinstance(msg_aux_global, OWNStatusRequest)
        assert msg_aux_global.where is None
        assert msg_aux_global.unique_id == "9"

        # OWNStatusRequest helpers
        req_9 = OWNStatusRequest.request(9)
        assert str(req_9) == "*#9##"
        req_9_1 = OWNStatusRequest.request(9, "1")
        assert str(req_9_1) == "*#9*1##"

    def test_alarm_commands_alignment(self):
        assert str(OWNAlarmCommand.disarm("0")) == "*5*2*0##"
        assert str(OWNAlarmCommand.arm_away("0")) == "*5*1*0##"
        assert str(OWNAlarmCommand.arm_home("0")) == "*5*1*0##"
        assert str(OWNAlarmCommand.trigger("0")) == "*5*17*0##"
        assert str(OWNAlarmCommand.panic("0")) == "*5*17*0##"
        assert str(OWNAlarmCommand.status("0")) == "*#5*0##"
        assert str(OWNAlarmCommand.status("1")) == "*#5*#1##"
        assert str(OWNAlarmCommand.status("#2")) == "*#5*#2##"
        assert str(OWNAlarmCommand.status(None)) == "*#5##"
        assert str(OWNAlarmCommand.status("")) == "*#5##"

        # OWNCommand.parse for WHO=5
        cmd_alarm = OWNCommand.parse("*5*2*0##")
        assert isinstance(cmd_alarm, OWNAlarmCommand)

    def test_gateway_time_and_bounds_safety(self):
        # set_time_to_now should not have trailing asterisk before ##
        cmd_time = OWNGatewayCommand.set_time_to_now("UTC")
        assert str(cmd_time).endswith("##")
        assert not str(cmd_time).endswith("*##")

        # F454 broadcast without timezone in dimension 0
        evt_time_no_tz = OWNGatewayEvent("*#13**0*14*30*45##")
        assert evt_time_no_tz._hour == "14"
        assert evt_time_no_tz._minute == "30"
        assert evt_time_no_tz._second == "45"
        assert evt_time_no_tz.time == datetime.time(14, 30, 45)
        assert evt_time_no_tz.timezone == ""
        assert evt_time_no_tz.raw_timezone is None
        assert evt_time_no_tz.is_timezone_unconfigured is False

        # F454 broadcast with unset timezone 999 sentinel
        evt_f454_999 = OWNGatewayEvent("*#13**0*21*06*40*999##")
        assert evt_f454_999._hour == "21"
        assert evt_f454_999._minute == "06"
        assert evt_f454_999._second == "40"
        assert evt_f454_999._timezone == ""
        assert evt_f454_999._time == datetime.time(21, 6, 40)
        assert evt_f454_999.time == datetime.time(21, 6, 40)
        assert evt_f454_999.timezone == ""
        assert evt_f454_999.raw_timezone == "999"
        assert evt_f454_999.is_timezone_unconfigured is True

        cmd_f454_999 = OWNGatewayCommand("*#13**0*21*06*40*999##")
        assert cmd_f454_999._hour == "21"
        assert cmd_f454_999._timezone == ""
        assert cmd_f454_999._time == datetime.time(21, 6, 40)
        assert cmd_f454_999.time == datetime.time(21, 6, 40)
        assert cmd_f454_999.timezone == ""
        assert cmd_f454_999.raw_timezone == "999"
        assert cmd_f454_999.is_timezone_unconfigured is True

        # OWNGatewayCommand dimension 0, 1, 22 bounds safety
        cmd_dim0 = OWNGatewayCommand("*#13**#0*12*00*00##")
        assert cmd_dim0._hour == "12"

        cmd_dim1 = OWNGatewayCommand("*#13**#1*1*15*04*2026##")
        assert cmd_dim1._year == "2026"

    def test_cover_shutter_status_dimension10(self):
        cmd_shutter = OWNAutomationCommand.get_shutter_status("21")
        assert str(cmd_shutter) == "*#2*21*10##"

        # Dim 10 event parsing (state=10, position=75)
        evt_shutter = OWNAutomationEvent("*#2*21*10*10*75##")
        assert evt_shutter.current_position == 75

    def test_energy_telemetry_addressing(self):
        # Stop & Go sensor where starts with 1
        evt_energy = OWNEnergyEvent("*#18*11*51*2500##")
        assert evt_energy.total_consumption == 2500
        assert evt_energy.sensor == "1"
        assert evt_energy.where == "11"

        evt_energy_single = OWNEnergyEvent("*#18*1*51*1200##")
        assert evt_energy_single.total_consumption == 1200
        assert evt_energy_single.sensor == "1"

    def test_gateway_profile_constants(self):
        from OWNd.profiles import (
            WHO_LOAD_CONTROL,
            WHO_SOUND_DIFFUSION,
            DEFAULT_SUPPORTED_WHO,
        )
        assert WHO_LOAD_CONTROL == 3
        assert WHO_SOUND_DIFFUSION == 22
        assert WHO_LOAD_CONTROL in DEFAULT_SUPPORTED_WHO
        assert WHO_SOUND_DIFFUSION in DEFAULT_SUPPORTED_WHO


class TestMessageAuditExhaustiveCoverage:
    """Exhaustive unit tests targeting all remaining edge-case branches in ownd/message.py."""

    def test_status_request_with_where_param(self):
        msg = OWNMessage("*#1*21#4#01##")
        assert msg.is_valid is True
        assert msg.is_request is True
        assert msg.where == "21"
        assert msg._where_param == ["4", "01"]

    def test_own_event_parse_who25_query(self):
        evt = OWNEvent.parse("*#25*21*0*1##")
        assert isinstance(evt, OWNDryContactEvent)

    def test_own_event_parse_who25_non_integer_what(self):
        evt = OWNEvent.parse("*25*bad*21##")
        assert isinstance(evt, OWNDryContactEvent)

    def test_automation_event_dim10_exception(self):
        class BadInt:
            def __int__(self):
                raise ValueError("boom")

        orig_init = OWNMessage.__init__

        def fake_init(self, data):
            orig_init(self, data)
            self._what = None
            self._dimension = 10
            self._dimension_value = [BadInt()]

        with patch.object(OWNMessage, "__init__", fake_init):
            evt = OWNAutomationEvent("*#2*21*10*10*75##")
            assert evt._state is None

    def test_gateway_event_dim0_exception(self):
        class BadList:
            def __len__(self):
                return 4

            def __getitem__(self, idx):
                raise IndexError("simulated")

        orig_init = OWNMessage.__init__

        def fake_init(self, data):
            orig_init(self, data)
            self._dimension = 0
            self._dimension_value = BadList()

        with patch.object(OWNMessage, "__init__", fake_init):
            with pytest.raises(IndexError):
                OWNGatewayEvent("*#13**0*10*20*30##")

    def test_gateway_event_dim1_invalid_date(self):
        with pytest.raises(ValueError):
            OWNGatewayEvent("*#13**1*99*99*2020##")

    def test_gateway_event_dim12_empty_part(self):
        evt = OWNGatewayEvent("*#13**12**1*2*3*4*5##")
        assert evt._mac_address is None

    def test_gateway_event_dim19_empty_part(self):
        evt = OWNGatewayEvent("*#13**19**1*2*3##")
        assert evt._uptime is None

    def test_gateway_event_dim22_invalid_datetime(self):
        with pytest.raises(ValueError):
            OWNGatewayEvent("*#13**22*12*00*00*01*0*01*99*2020##")

    def test_energy_event_dim113_empty_value(self):
        evt = OWNEnergyEvent("*#18*1*113*##")
        assert evt._active_power == 0

    def test_energy_event_dim511_empty_value(self):
        evt = OWNEnergyEvent("*#18*1*511#1#1*##")
        assert evt is not None

    def test_energy_event_dim51_empty_value(self):
        evt = OWNEnergyEvent("*#18*1*51*##")
        assert evt._total_consumption == 0

    def test_energy_event_dim54_empty_value(self):
        evt = OWNEnergyEvent("*#18*1*54*##")
        assert evt._current_day_partial_consumption == 0

    def test_energy_event_dim52_invalid_date(self):
        evt = OWNEnergyEvent("*#18*1*52#24#99*100##")
        assert evt._monthly_consumption.get("date") is None

    def test_energy_event_dim53_empty_value(self):
        evt = OWNEnergyEvent("*#18*1*53*##")
        assert evt._current_month_partial_consumption == 0

    def test_dry_contact_event_param_exception(self):
        class BadInt:
            def __int__(self):
                raise ValueError("boom")

        orig_init = OWNMessage.__init__

        def fake_init(self, data):
            orig_init(self, data)
            self._what = 31
            self._what_param = [BadInt()]
            self._where = "21"

        with patch.object(OWNMessage, "__init__", fake_init):
            evt = OWNDryContactEvent("*25*31*21##")
            assert evt._detection == 1

    def test_cenplus_event_param_exception_and_empty_where(self):
        class BadInt:
            def __int__(self):
                raise ValueError("boom")

        orig_init = OWNMessage.__init__

        def fake_init(self, data):
            orig_init(self, data)
            self._what = 21
            self._what_param = [BadInt()]
            self._where = None

        with patch.object(OWNMessage, "__init__", fake_init):
            evt = OWNCENPlusEvent("*25*21#1*21##")
            assert evt.push_button == 0
            assert evt.object == ""

    def test_cenplus_event_unmapped_state(self):
        evt = OWNCENPlusEvent("*25*99#1*21##")
        assert "state is 99" in evt.human_readable_log

    def test_own_command_parse_who25_branches(self):
        # 1872: CEN+ range (21..28)
        cmd_cen = OWNCommand.parse("*25*21#1*21##")
        assert cmd_cen is not None

        # 1869-1870: ValueError on non-integer what
        cmd_bad = OWNCommand.parse("*25*bad*21##")
        assert isinstance(cmd_bad, OWNDryContactCommand)

    def test_gateway_command_dim0_invalid_time(self):
        with pytest.raises(ValueError):
            OWNGatewayCommand("*#13**#0*99*99*99*01##")

    def test_gateway_command_dim1_invalid_date(self):
        with pytest.raises(ValueError):
            OWNGatewayCommand("*#13**#1*1*99*2020##")

    def test_gateway_command_dim22_invalid_datetime(self):
        with pytest.raises(ValueError):
            OWNGatewayCommand("*#13**#22*12*00*00*01*0*01*99*2020##")

def test_lighting_color_temperature_and_rgb():
    # Valid color temperature reading (mireds)
    msg_ct = OWNEvent.parse("*#1*25#4#02*14*153##")
    assert isinstance(msg_ct, OWNLightingEvent)
    assert msg_ct.color_temp == 153
    assert msg_ct.supports_color_temp is True
    assert "color temperature is 153 mireds" in msg_ct.human_readable_log

    # Sentinel color temperature (unsupported)
    msg_ct_unsup = OWNEvent.parse("*#1*27#4#02*14*1##")
    assert isinstance(msg_ct_unsup, OWNLightingEvent)
    assert msg_ct_unsup.color_temp is None
    assert msg_ct_unsup.supports_color_temp is False
    assert "reports tunable white is not supported" in msg_ct_unsup.human_readable_log

    # Valid HSV reading (Dimension 12: Hue=255, Saturation=100%, Value=50%)
    msg_hsv = OWNEvent.parse("*#1*25#4#02*12*255*100*50##")
    assert isinstance(msg_hsv, OWNLightingEvent)
    assert msg_hsv.hue == 255
    assert msg_hsv.saturation == 100
    assert msg_hsv.value == 50
    assert msg_hsv.hs == (255, 100)
    assert msg_hsv.hsv == (255, 100, 50)
    assert msg_hsv.supports_hsv is True
    assert msg_hsv.supports_rgb is True
    assert msg_hsv.rgb == (32, 0, 128)
    assert "HSV color is (255°, 100%, 50%)" in msg_hsv.human_readable_log

    # Sentinel HSV (unsupported: 511, 127, 255)
    msg_hsv_unsup = OWNEvent.parse("*#1*25#4#02*12*511*127*255##")
    assert isinstance(msg_hsv_unsup, OWNLightingEvent)
    assert msg_hsv_unsup.hue is None
    assert msg_hsv_unsup.saturation is None
    assert msg_hsv_unsup.value is None
    assert msg_hsv_unsup.hs is None
    assert msg_hsv_unsup.hsv is None
    assert msg_hsv_unsup.rgb is None
    assert msg_hsv_unsup.supports_hsv is False
    assert msg_hsv_unsup.supports_rgb is False
    assert "reports HSV color is not supported" in msg_hsv_unsup.human_readable_log

    # Commands
    cmd_ct_get = OWNLightingCommand.get_color_temperature("25#4#02")
    assert cmd_ct_get._raw == "*#1*25#4#02*14##"

    cmd_ct_set = OWNLightingCommand.set_color_temperature("25#4#02", 370)
    assert cmd_ct_set._raw == "*#1*25#4#02*#14*370##"

    cmd_hsv_get = OWNLightingCommand.get_hsv_color("25#4#02")
    assert cmd_hsv_get._raw == "*#1*25#4#02*12##"

    cmd_hsv_set = OWNLightingCommand.set_hsv_color("25#4#02", 255, 100, 50)
    assert cmd_hsv_set._raw == "*#1*25#4#02*#12*255*100*50##"

    cmd_rgb_get = OWNLightingCommand.get_rgb_color("25#4#02")
    assert cmd_rgb_get._raw == "*#1*25#4#02*12##"

    cmd_rgb_set = OWNLightingCommand.set_rgb_color("25#4#02", 255, 0, 0)
    assert cmd_rgb_set._raw == "*#1*25#4#02*#12*0*100*100##"


def test_phase2_coverage_edges():
    """Verify edges in Phase 2 commands for 100% test coverage."""
    import pytest
    from OWNd.message import OWNCenPlusCommand, OWNHeatingCommand

    # OWNCenPlusCommand.still_held
    cmd = OWNCenPlusCommand.still_held("21", 1)
    assert str(cmd) == "*25*23#1*21##"
    assert "still held" in cmd.human_readable_log

    # Unsupported central unit mode ValueError
    with pytest.raises(ValueError, match="Unsupported central unit mode"):
        OWNHeatingCommand.set_central_mode("#0", "invalid_mode")


def test_dispatch_registry_lazy_import():
    """Test lazy registration branch when dispatch registries are temporarily cleared."""
    import OWNd.message.base as base_mod

    saved_event = dict(base_mod._EVENT_DISPATCH)
    saved_command = dict(base_mod._COMMAND_DISPATCH)
    try:
        base_mod._EVENT_DISPATCH.clear()
        base_mod._COMMAND_DISPATCH.clear()

        evt = base_mod.OWNEvent.parse("*1*1*11##")
        assert evt is not None
        cmd = base_mod.OWNCommand.parse("*0*1*1##")
        assert cmd is not None
    finally:
        base_mod._EVENT_DISPATCH.update(saved_event)
        base_mod._COMMAND_DISPATCH.update(saved_command)


def test_message_subsystems_branch_coverage_edges() -> None:
    """Verify missing branch paths across WHO subsystem message parsers."""
    # 1. OWNd/message/alarm.py: unmapped state code (line 90->93)
    evt_alarm = OWNAlarmEvent("*5*99*1##")
    assert evt_alarm.state_name is None
    assert "unknown state '99'" in evt_alarm.human_readable_log
    assert "None" not in evt_alarm.human_readable_log

    # 2. OWNd/message/base.py: unhandled WHO number returns None (line 341->348)
    assert OWNCommand.parse("*99*1*1##") is None

    # 3. OWNd/message/cen.py: unmapped button phase (line 24->exit)
    evt_cen = OWNCENEvent("*15*1#99*11##")
    assert not evt_cen.is_pressed
    assert not evt_cen.is_held
    assert not evt_cen.is_released_after_short_press
    assert not evt_cen.is_released_after_long_press
    assert "state is 99" in evt_cen.human_readable_log

    # 4. OWNd/message/energy.py: valid sensor prefix with no dimension (line 52->exit)
    evt_energy = OWNEnergyEvent("*18*0*1##")
    assert evt_energy.dimension is None

    # 5. OWNd/message/gateway.py: OWNGatewayCommand without dimension 0, 1, or 22 (line 220->exit)
    cmd_gw = OWNGatewayCommand("*13*1*1##")
    assert cmd_gw.dimension is None
    cmd_gw_other = OWNGatewayCommand("*#13**#99*1##")
    assert cmd_gw_other.dimension == 99

    # 6. OWNd/message/lighting.py: dimension 12 with truncated values (< 3) (line 150->exit)
    evt_light_hsv = OWNLightingEvent("*#1*01*#12*1*2##")
    assert evt_light_hsv.supports_hsv is None

    # 7. OWNd/message/lighting.py: flash() with default _freqency=None (line 380->382)
    cmd_flash = OWNLightingCommand.flash("21")
    assert "*1*20*21##" in str(cmd_flash)

    # 8. OWNd/message/lighting.py: unknown dimension else branch
    evt_light_unk = OWNLightingEvent("*#1*01*99*1##")
    assert "unknown dimension 99" in evt_light_unk.human_readable_log

    # 9. OWNd/message/scenario.py: unmapped auxiliary channel state (line 75->exit)
    evt_aux = OWNAuxEvent("*9*99*1##")
    assert evt_aux.state_code == 99
    assert "state is 99" in evt_aux.human_readable_log

    # 10. OWNd/message/sound.py: sound event with state is None and dimension != 1 (line 48->exit)
    evt_sound = OWNSoundEvent("*#16*1*2*10##")
    assert evt_sound.volume is None

    # 11. OWNd/message/heating.py: cooling fan speed and state formatting
    evt_cool_fan = OWNEvent.parse("*#4*1*19*6*0##")
    assert isinstance(evt_cool_fan, OWNHeatingEvent)
    assert evt_cool_fan.cooling_fan_speed == 1
    assert evt_cool_fan.cooling_fan_on is True
    assert "cooling fan is on at speed 1" in evt_cool_fan.human_readable_log
    assert "speed None" not in evt_cool_fan.human_readable_log

    evt_cool_fan_off = OWNEvent.parse("*#4*1*19*5*0##")
    assert isinstance(evt_cool_fan_off, OWNHeatingEvent)
    assert evt_cool_fan_off.cooling_fan_speed is None
    assert evt_cool_fan_off.cooling_fan_on is False
    assert "cooling fan is off" in evt_cool_fan_off.human_readable_log

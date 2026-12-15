"""Gateway capabilities and conservative transport defaults."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import re
from typing import TypedDict

WHO_LIGHTING = 1
WHO_AUTOMATION = 2
WHO_LOAD_CONTROL = 3
WHO_HEATING = 4
WHO_ALARM = 5
WHO_DOOR_ENTRY = 6
WHO_LOCK = 8
WHO_INTERCOM = 8
WHO_AUXILIARY = 9
WHO_GATEWAY = 13
WHO_CEN = 15
WHO_SOUND = 16
WHO_SCENARIO = 17
WHO_ENERGY = 18
WHO_SOUND_DIFFUSION = 22
WHO_CEN_PLUS = 25

DEFAULT_SUPPORTED_WHO = (
    WHO_LIGHTING,
    WHO_AUTOMATION,
    WHO_LOAD_CONTROL,
    WHO_HEATING,
    WHO_AUXILIARY,
    WHO_CEN,
    WHO_SOUND,
    WHO_ENERGY,
    WHO_SOUND_DIFFUSION,
    WHO_CEN_PLUS,
)


def parse_firmware_version(
    version: str | int | Sequence[int | str] | None,
) -> tuple[int, ...]:
    """Parse and normalize firmware version into a comparable integer tuple.

    Zero-pads to at least 3 parts (V, R, B) to guarantee semantic comparison
    without tuple-length comparison flaws (e.g. (2, 1) < (2, 1, 7)).
    """
    if version is None:
        return (0, 0, 0)
    if isinstance(version, (list, tuple)):
        parts: list[int] = []
        for item in version:
            if isinstance(item, int):
                parts.append(item)
            elif isinstance(item, str):
                parts.extend(int(m) for m in re.findall(r"\d+", item))
            else:
                pass
    elif isinstance(version, str):
        parts = [int(m) for m in re.findall(r"\d+", version)]
    elif isinstance(version, int):
        parts = [version]
    else:
        parts = []
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


_FirmwareVersion = str | tuple[int, ...] | list[int] | None


def _firmware_string(version: _FirmwareVersion) -> str | None:
    """Accept discovery values and the oracle's six-digit VVRRBB codes."""
    if not version:
        return None
    if isinstance(version, (list, tuple)):
        return ".".join(str(part) for part in version)
    text = str(version)
    if re.fullmatch(r"[0-9]{6}", text):
        return ".".join(str(int(text[i : i + 2])) for i in (0, 2, 4))
    return text


class _ThermoFlags(TypedDict):
    thermo_generation: str | None
    supports_central_season_commands: bool | None
    supports_four_zone_central: bool | None
    has_four_zone_c1_program_offset_quirk: bool | None


# Central unit behaviour of each WHO 4 translator generation, as (season
# commands, #0#C addressing, QUIRK-10 offset). It is measured on the
# own-firmware-oracle images (findings/bt-termo.md) and is the default for every
# firmware of a model, unless captures show that a release changed the translator.
# None means unmeasured.
_THERMO_GENERATION_CENTRAL_FLAGS: dict[
    str | None, tuple[bool | None, bool | None, bool | None]
] = {
    "A": (False, False, False),
    "B": (True, True, False),
    "C": (True, True, False),
    "C-coso": (True, True, True),
    "D": (True, True, True),
    "bare-metal": (True, True, None),
    None: (None, None, None),
}


def _central_flags_for_generation(
    generation: str | None, *, c1_offset: bool | None = None
) -> _ThermoFlags:
    """Return ``generation`` together with the central unit flags that follow from it.

    ``c1_offset`` is for a bare-metal firmware whose inbound C1 frames were replayed.
    """
    season, four_zone, generation_offset = _THERMO_GENERATION_CENTRAL_FLAGS[generation]
    return {
        "thermo_generation": generation,
        "supports_central_season_commands": season,
        "supports_four_zone_central": four_zone,
        "has_four_zone_c1_program_offset_quirk": (
            generation_offset if c1_offset is None else c1_offset
        ),
    }


@dataclass(frozen=True, slots=True)
class GatewayProfile:
    """Capabilities and safe defaults for an OpenWebNet gateway family."""

    model_name: str
    max_command_sessions: int = 1
    default_command_sessions: int = 1
    default_port: int = 20000
    command_queue_delay: float = 0.05
    max_queue_size: int = 200
    event_keepalive_interval: float | None = None
    requires_password: bool = True
    recommended_transition_mode: str = "software_stepped"
    supports_energy_instant_power: bool = True
    supports_audio: bool = True
    supports_hmac: bool = False
    auth_measured: bool = True
    # False when no WHO 16/22 reply from this gateway is captured; sound support
    # is then the class default and is labelled "Sound unmeasured".
    audio_measured: bool = True
    supports_native_transitions: bool = False
    supports_extended_frames: bool = False
    # How the command session treats frames that inject state for a virtual
    # device. None means unverified: no capture or firmware binary backtrace
    # exists for this family.
    # Reply-form frames *#1*W*1*..##, *#2*W*10*..##, *#4*W*0*T##, *#13**D*..##.
    supports_dimension_response_injection: bool | None = None
    # WHO 4 Dimension #0 temperature writes (*#4*W*#0*TTTT##).
    supports_who4_command_injection: bool | None = None
    # WHO 18 reply-form frames (*#18*W*DIM*VAL##). False on all Linux
    # bt_supervisione gateways: they parse them as 233 READ requests and
    # discard the payload value (or NACK DIM 52/1200).
    supports_who18_response_injection: bool | None = None
    # WHO 4 thermoregulation request capabilities (None = unverified; True/False
    # from own-firmware-oracle suites and live hardware traces):
    # - supports_general_heating_status: general sweep *#4*0## (trace-corpus.tsv).
    # - supports_heating_zone_status: per-zone status *#4*Z## (thermo-zone-requests,
    #   live multi-session traces MyHOME#629, #799, #866).
    # - supports_heating_actuator_status: per-zone *#4*Z*20## (thermo-actuator.tsv).
    # - supports_heating_humidity_request: per-zone *#4*Z*60## (thermo-zone-requests).
    # - supports_interface_zone_requests: WHO 4 behind #4#II (thermo-zone-requests).
    supports_general_heating_status: bool | None = None
    supports_heating_zone_status: bool | None = None
    supports_heating_actuator_status: bool | None = None
    supports_heating_humidity_request: bool | None = None
    supports_interface_zone_requests: bool | None = None
    # WHO 4 translator generation, as ``thermo.generation`` in the
    # own-firmware-oracle catalog: "A", "B", "C", "C-coso", "D" or "bare-metal".
    # None means unmeasured. The three central unit flags below follow from it.
    thermo_generation: str | None = field(default=None, kw_only=True)
    # own-firmware-oracle: thermo-central-mode and thermo-four-zone-central.
    # Whether *4*{0,1,103,203}*#0## reaches SCS, irrespective of the ACK.
    supports_central_season_commands: bool | None = field(default=None, kw_only=True)
    # Whether #0#C preserves the central unit address C on the bus.
    supports_four_zone_central: bool | None = field(default=None, kw_only=True)
    # QUIRK-10 in findings/bt-termo.md: inbound D2 04 C1 subtracts one from
    # program/scenario numbers on #0#C. F455 and MH201 lack an inbound replay.
    has_four_zone_c1_program_offset_quirk: bool | None = field(default=None, kw_only=True)
    supported_who: tuple[int, ...] = DEFAULT_SUPPORTED_WHO
    extra_features: tuple[str, ...] = ()
    firmware_version: str | None = field(default=None, kw_only=True)
    # Authentication label shown when supports_hmac is True ("HMAC-SHA2" for
    # *98*2## SHA-256 gateways; "HMAC-SHA1" for F455 which implements *98*1## only).
    # None when supports_hmac is False.
    hmac_algorithm: str | None = field(default=None, kw_only=True)
    # True when firmware ships ForceHMAC=1 and rejects legacy OPEN fallback for
    # remote non-whitelisted clients (MyHomeServer1, 3488, F460, F461).
    forces_hmac: bool = field(default=False, kw_only=True)
    # Transport mechanism ("tcp" or "serial") and protocol address family ("scs" or "zigbee").
    transport_type: str = field(default="tcp", kw_only=True)
    address_family: str = field(default="scs", kw_only=True)
    # Serial baud rate for direct UART/USB interfaces (default_port == 0), e.g.
    # 115200 bps 8N1 on L4686SDK or 19200 bps 8N1 on 3578; None for TCP/IP Ethernet gateways.
    default_baudrate: int | None = field(default=None, kw_only=True)
    command_session_idle_timeout: float | None = field(default=None, kw_only=True)
    # True when WHO 2 UP/DOWN (*2*1/*2*2) emits a pre-move STOP (12 0A / *2*0*)
    # before the move command; False when the firmware sends only the move frame.
    emits_cover_pre_move_stop: bool | None = field(default=None, kw_only=True)
    # Subsystems listed in supported_who that the firmware delivers on the event
    # session (SCS -> OWN) but rejects on standard TCP:20000 command TX
    # (OWN -> SCS), e.g. WHO 8 on Gen 1 bt_vct (<chi>6.7</chi>), WHO 8 on 3488
    # (cfg/openserver HlsNeeded=8 requires LCM/mTLS X.509, not *98*2## HMAC),
    # and WHO 15 on bare-metal MH201.
    rx_only_who: tuple[int, ...] = field(default=(), kw_only=True)
    # WHO codes blocked by openserver BlockWho=... for non-127.0.0.1 TCP clients
    # (e.g. F460 020012 cfg/openserver:36 blocks 0,1,2,4,9,14,15,18,22,29).
    remote_blocked_who: tuple[int, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        if self.supports_hmac and self.hmac_algorithm is None:
            object.__setattr__(self, "hmac_algorithm", "HMAC-SHA2")

    @property
    def max_workers(self) -> int:
        return self.max_command_sessions

    @property
    def default_workers(self) -> int:
        return self.default_command_sessions

    @property
    def max_command_workers(self) -> int:
        return self.max_command_sessions

    @property
    def command_delay(self) -> float:
        return self.command_queue_delay

    @property
    def display_name(self) -> str:
        return f"{self.model_name} Gateway"

    @property
    def concurrency_summary(self) -> str:
        """Formatted concurrency string for documentation and diagnostics."""
        suffix = "session" if self.max_command_sessions == 1 else "sessions"
        if self.default_command_sessions > 1:
            return f"{self.max_command_sessions} {suffix} ({self.default_command_sessions} default)"
        return f"{self.max_command_sessions} {suffix}"

    @property
    def queue_delay_summary(self) -> str:
        """Formatted queue pacing delay string."""
        return f"{int(self.command_queue_delay * 1000)} ms"

    @property
    def keepalive_summary(self) -> str:
        """Formatted keepalive interval string."""
        if self.default_port == 0 or self.transport_type == "serial":
            return "N/A (serial)"
        if self.event_keepalive_interval is not None:
            return f"{int(self.event_keepalive_interval)} s"
        return "OS TCP only"

    @property
    def features_summary(self) -> str:
        """Formatted capabilities and features string."""
        if isinstance(self, GenericGatewayProfile):
            return "Conservative fallback"
        features: list[str] = []
        if self.command_queue_delay >= 0.15:
            features.append("Safe pacing")
        if not self.auth_measured:
            features.append("Auth unmeasured")
        elif self.supports_hmac:
            features.append(self.hmac_algorithm or "HMAC-SHA2")
        elif self.requires_password:
            features.append("Legacy password auth")
        if self.supports_native_transitions:
            features.append("Native transitions")
        if self.supports_extended_frames:
            features.append("Extended frames")
        if self.supports_who(WHO_SOUND) or self.supports_audio:
            if not self.audio_measured:
                features.append("Sound unmeasured")
            elif self.supports_who(WHO_SOUND):
                features.append("Sound system (WHO 16)")
            else:
                features.append("Sound diffusion (WHO 22)")
        if self.supports_who(WHO_ALARM):
            features.append("Burglar alarm (WHO 5)")
        features.extend(self.extra_features)
        return ", ".join(features) or "Conservative fallback"

    def supports_who(self, who: int) -> bool:
        """Return whether the profile advertises a WHO subsystem."""
        return who in self.supported_who

    def supports_who_tx(self, who: int, *, remote: bool = False) -> bool:
        """Return whether standard command TX is supported for ``who``.

        Excludes subsystems in ``rx_only_who`` (monitor/event-only on standard
        TCP:20000) and, when ``remote=True``, subsystems in ``remote_blocked_who``
        (blocked by ``openserver`` ``BlockWho`` for non-loopback LAN clients).
        """
        if who not in self.supported_who or who in self.rx_only_who:
            return False
        if remote and who in self.remote_blocked_who:
            return False
        return True

    def supports_who_rx(self, who: int, *, remote: bool = False) -> bool:
        """Return whether event/monitor RX is supported for ``who``.

        Includes ``rx_only_who`` subsystems (emitted on monitor sessions even
        when command TX is NACKed) and excludes ``remote_blocked_who`` when
        ``remote=True`` (``BlockWho`` blocks both CMD and MONITOR remotely).
        """
        if who not in self.supported_who:
            return False
        if remote and who in self.remote_blocked_who:
            return False
        return True

    def supports_session_count(self, count: int) -> bool:
        """Return whether a command-session count is safe for this gateway."""
        return 1 <= count <= self.max_command_sessions

    def can_support_workers(self, count: int) -> bool:
        return self.supports_session_count(count)


# Class default minus CEN+ (WHO 25), for gateways the Legrand tables list as NO.
_DEFAULT_WITHOUT_CEN_PLUS = tuple(
    who for who in DEFAULT_SUPPORTED_WHO if who != WHO_CEN_PLUS
)

# Gateways without a WHO 16 translator: the F461 020011 and MyHomeServer1
# 028206 images ship bt_multi (WHO 22) but no bt_difson (WHO 16)
# (own-firmware-oracle README firmware table; the F461 openserver Stackopen
# lists no WHO 16 client), every WHO 16 frame of the firmware oracle (86 per
# gateway, sound-who16-source and the other suites) is nack/silent on them, a
# live F461 2.0.11 NACKs *#16*0*5## within 5 ms, and a MyHomeServer1 NACKs it
# in the MyHOME issue_466 trace fixture (MyHOME#459: "firmware discards 5, 16,
# 22"). WHO 22 is out of scope here and left as it is: in the oracle the
# 028206 image's bt_multi translates WHO 22 commands onto the bus
# (sound-who22, ack/out), so supports_audio stays True and WHO 22 stays
# listed; whether a live MyHomeServer1 3.87.x routes WHO 22 on a production
# plant depends on local bt_multi configuration (no longer stripped in MyHOME#1039).
_WITHOUT_WHO16 = (WHO_SOUND,)

# Firmware at which Legrand documents CEN+ on the F453AV (WHO 25 p. 13). No source
# ties its WHO 4 translator to a release, so that stays Gen B on every firmware.
_F453AV_CEN_PLUS_FIRMWARE = (2, 1, 7)

# Firmware generation at which physical H/L4684 captures show WHO 22 (bt_multi)
# alongside WHO 16 (MyHOME#466 comment 6398442412: FW 6.0.11, distro 6.0.0).
# WHO 4 is no longer Gen A there: 6.0.11 answers *#4*Z*11## and reports DIM 20,
# which both Gen A images drop. Without a 6.x image or a capture of its central
# unit frames, the WHO 4 generation is unmeasured from this firmware on.
_H4684_WHO22_FIRMWARE = (6, 0, 0)

# Firmware from which the F454 runs the Gen C WHO 4 translator of its 2.0.51 image.
# The physical 1.0.34 (MyHOME#629, #697) behaves as Gen B: it refuses the
# plain-zone writes *#4*Z*#14*T*M## and *4*303*Z## that 2.0.51 forwards, yet keeps
# #0#1 apart from #0, unlike Gen A. This is inferred from captures: there is no
# 1.x image, and the releases between 1.0.34 and 2.0.50 are unmeasured.
_F454_GEN_C_FIRMWARE = (2, 0, 0)


class F450Profile(GatewayProfile):
    """The F450 BACnet / Thermoregulation gateway (``F450 020010``).

    Binary backtrace and firmware oracle (``results/F450/020010/oracle/full/``):
    - ``bacclient`` embeds the Gen 1b OpenWebNet server on TCP port 20000 (legacy
      OPEN password auth, no HMAC; ships an all-IPv4 whitelist in ``conf.xml.def``
      by default, password required once restricted).
    - Routes ONLY WHO 4 (Gen C ``bt_termo``: drops ``*#4*0##`` and ``*#4*Z*60##``,
      forwards ``*#4*Z##``, ``*#4*Z*20##``, ``*#4*0#0*20##``, drops/truncates
      ``#4#II``) and WHO 13 / 1001..1027 (``bt_device``).
    - Ships no lighting, automation, load control, alarm, door entry, CEN/CEN+,
      audio (WHO 16/22), scenario (WHO 17), or energy (WHO 18) translator.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F450",
            firmware_version=fw_str,
            command_queue_delay=0.10,
            supports_energy_instant_power=False,
            supports_audio=False,
            audio_measured=False,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("C"),
            supported_who=(WHO_HEATING,),
            extra_features=("BACnet/HVAC only (WHO 4 + 13/10xx)",),
        )


class F452Profile(GatewayProfile):
    """The F452 Web Server.

    Only WHO 25 is documented: Legrand's WHO 25 specification (p. 13,
    https://developer.legrand.com/uploads/2019/12/WHO_25.pdf) and WHO 15-25
    specification (p. 24, https://developer.legrand.com/uploads/2019/12/WHO_15-25.pdf)
    list the F452 as NO for CEN+ and dry contact / IR state, so WHO 25 is
    dropped. Every other subsystem is the class default and unverified.
    Sessions and authentication are the class defaults, not measurements;
    pacing is copied from the MH200 because nothing is measured.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F452",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            auth_measured=False,
            audio_measured=False,
            supported_who=_DEFAULT_WITHOUT_CEN_PLUS,
        )


class F452VProfile(GatewayProfile):
    """The F452V Web Server.

    Only WHO 25 is documented: Legrand's WHO 25 specification (p. 13,
    https://developer.legrand.com/uploads/2019/12/WHO_25.pdf) and WHO 15-25
    specification (p. 24, https://developer.legrand.com/uploads/2019/12/WHO_15-25.pdf)
    list the F452V as NO for CEN+ and dry contact / IR state, so WHO 25 is
    dropped. Every other subsystem is the class default and unverified.
    Sessions and authentication are the class defaults, not measurements;
    pacing is copied from the MH200 because nothing is measured.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F452V",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            auth_measured=False,
            audio_measured=False,
            supported_who=_DEFAULT_WITHOUT_CEN_PLUS,
        )


class F453Profile(GatewayProfile):
    """The F453 Web Server.

    Verified by binary backtrace, firmware oracle (``F453 010100``,
    ``results/F453/010100/oracle/full/``), and Legrand specifications:
    - WHO 0, 1, 2, 14 (TX-only; RX broken), 15 & 25: ``bt_luci`` translates
      lighting, automation (emitting pre-move STOP on UP/DOWN), classic CEN,
      and CEN+ / dry-contact frames (WHO_25.pdf p. 13).
    - WHO 3 (Load Control): ``bt_energia`` translates all 9 WHO 3 requests.
    - WHO 4 (Thermoregulation): Gen B ``bt_termo`` drops plain ``*#4*Z*20##``
      and ``*#4*Z*60##``; general ``*#4*0##`` emits point-to-point SCS queries
      to non-existent zone 0 (QUIRK-15) and stalls with 0 replies on physical
      plants, so ``supports_general_heating_status`` is ``False``.
    - WHO 5 & 9 (Alarm & Auxiliary): ``bt_alarm`` routes ``<chi>5.9</chi>``
      (read/status-only WHO 5).
    - WHO 6 & 8 (Door Entry): Gen 1b ``bt_vct`` routes ``<chi>6.7</chi>``
      (bidirectional WHO 6; asymmetric RX-only WHO 8 monitor calls).
    - WHO 16 & 22 (Sound System): packages ``bt_difson`` (WHO 16) and
      ``bt_multi`` (WHO 22). No ``bt_taskmanager`` (WHO 17 absent).
    - WHO 18 (Energy Management): Gen 1A ``bt_supervisione`` supports DIM 113
      active-power reads (lacks ``#1200`` push streaming); reply-form frames
      are parsed as READ requests with payload discarded.
    - Authentication: ``openserver`` uses legacy OPEN password authentication
      (no HMAC).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F453",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("B"),
            supported_who=(
                *DEFAULT_SUPPORTED_WHO,
                WHO_ALARM,
                WHO_DOOR_ENTRY,
                WHO_LOCK,
            ),
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK,),
        )


class F453AVProfile(GatewayProfile):
    """The F453AV Web Server (Legrand Arteor 573992).

    Verified by binary backtrace, firmware oracle (``F453AV 030014``,
    ``results/F453AV/030014/oracle/full/``), and Legrand specifications:
    - WHO 0, 1, 2, 14 (TX-only; RX broken), 15 & 25: ``bt_luci`` translates
      lighting, automation (emitting pre-move STOP on UP/DOWN), classic CEN,
      and CEN+ (v1.0.19 NO, v2.1.7+ YES per WHO_25.pdf p. 13; verified on
      ``030014``). Unknown / < 2.1.7 firmware conservatively omits WHO 25.
    - WHO 3 & 18: ``bt_energia`` (WHO 3) and Gen 1B ``bt_supervisione``
      (WHO 18, including ``#1200`` streaming; reply-form frames parsed as READs).
    - WHO 5 & 9: ``bt_alarm`` connects to dedicated ``scsai:21001`` (read-only
      WHO 5; omitted by the oracle target YAML but confirmed in live corpus).
    - WHO 6 & 8: Gen 1b ``bt_vct`` routes ``<chi>6.7</chi>`` (bidirectional
      WHO 6; asymmetric RX-only WHO 8 monitor calls — inbound ``*8*`` NACKed).
    - WHO 16 & 22: packages ``bt_difson`` (WHO 16) and ``bt_multi`` (WHO 22).
      No ``bt_taskmanager`` (WHO 17 absent).
    - WHO 4 (Thermoregulation): Gen B ``bt_termo`` drops plain ``*#4*Z*20##``
      and ``*#4*Z*60##``; general ``*#4*0##`` emits point-to-point SCS queries
      to non-existent zone 0 (``QUIRK-15``) and stalls with 0 replies on
      physical plants, so ``supports_general_heating_status`` is ``False``.
    - Authentication: ``openserver`` uses legacy OPEN password authentication
      (no HMAC).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        has_cen_plus = (
            parse_firmware_version(fw_str) >= _F453AV_CEN_PLUS_FIRMWARE
        )
        base_who = DEFAULT_SUPPORTED_WHO if has_cen_plus else _DEFAULT_WITHOUT_CEN_PLUS
        super().__init__(
            model_name="F453AV",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("B"),
            supported_who=(*base_who, WHO_ALARM, WHO_DOOR_ENTRY, WHO_LOCK),
            extra_features=() if has_cen_plus else ("CEN+ documented from FW 2.1.7",),
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK,),
        )


class F454Profile(GatewayProfile):
    """The F454 Web Server (Legrand 003598).

    Verified by binary backtrace, firmware oracle (``F454 020051``,
    ``results/F454/020051/oracle/full/``), and live hardware traces (MyHOME#629,
    #866): packages Gen 2 ``openserver`` (HMAC-SHA256), ``bt_luci`` (WHO 0/1/14/
    15/25), ``coso`` (WHO 2 with pre-move STOP, WHO 9), ``bt_energia`` (WHO 3),
    Gen C ``bt_termo`` (WHO 4: drops ``*#4*0##`` and ``*#4*Z*60##``, expands
    ``*#4*Z##`` into 4 queries, forwards ``*#4*Z*20##``), dedicated ``cosoai``
    on ``scsai:21001`` (WHO 5, confirmed in live corpus; omitted by oracle
    YAML), Gen 2a ``bt_vct`` (bidirectional WHO 8 only, no WHO 6), ``bt_difson``
    (WHO 16), ``bt_multi`` (WHO 22), and Gen 2B ``bt_supervisione`` (WHO 18;
    reply-form frames parsed as READs). No ``bt_taskmanager`` (WHO 17 absent).

    Firmware 1.x behaves as WHO 4 Gen B (inferred, see ``_F454_GEN_C_FIRMWARE``).
    Both generations have the same central unit flags.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        # (0, 0, 0) is an unknown firmware and keeps the model default.
        is_firmware_1 = (
            (0, 0, 0) < parse_firmware_version(fw_str) < _F454_GEN_C_FIRMWARE
        )
        super().__init__(
            model_name="F454",
            firmware_version=fw_str,
            max_command_sessions=4,
            max_queue_size=250,
            event_keepalive_interval=90,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("B" if is_firmware_1 else "C"),
            supported_who=(*DEFAULT_SUPPORTED_WHO, WHO_ALARM, WHO_LOCK),
            emits_cover_pre_move_stop=True,
        )


class F455Profile(GatewayProfile):
    """The F455 Basic Gateway (Legrand 0 035 94, bare-metal STM32F407/417).

    Verified by bare-metal firmware disassembly (``F455_1_1_2.bin``) and live
    F455 1.0.76 plant captures (MyHOME#466, #932):
    - Supported subsystems: WHO 0, 1 (native transitions, no RGB/CT), 2 (basic
      0/1/2 with pre-move STOP, ignores DIM 10), 4 (no ``*#4*0##``, no DIM 60,
      no ``#0`` write, no ``#4#II``, DIM 20 requires ``Z#A``), 9 (AUX), 13/1013
      (local empty-WHERE; ``*#13**15*200##``), 18 (Energy), 25 (CEN+/dry
      contact). WHO 14 is RX-only (TX absent -> NACK).
    - Absent subsystems: WHO 3 (Load Control), 8 (Intercom), 15 (Classic CEN),
      16 & 22 (Sound), 17 (Scenario Programmer), 24 (DALI).
    - Partial / buggy subsystems left out of ``supported_who``: WHO 5 supports
      status/DIM 30..33/WHAT 51 + RX only and stalls ~4 s on ``*#5*0##`` when
      no alarm panel is present; WHO 6 TX has a return-code bug (``r4=0xFF``)
      that NACKs ``*6*10*WHERE##`` even after enqueuing the SCS frame.
    - Authentication: implements ``*98*1##`` HMAC-SHA1 (numeric passwords only)
      and legacy OPEN numeric auth; ``*98*2##`` HMAC-SHA256 is NACKed.
    - Socket budget: ``NUM_SOCKETS=16`` (~10–12 available after permanent
      servers; ``listen(5)`` is only the accept backlog). Defaults to 2 command
      sessions with a ceiling of 4.
    - WHO 4 zone/actuator status: measured on live 1.0.76 and left ``None`` for
      caller policy (``*#4*Z##`` waits 9 s on cmd; ``*#4*Z*20##`` NACKs while
      ``*#4*0#0*20##`` and ``*#4*Z#N*20##`` succeed).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F455",
            firmware_version=fw_str,
            max_command_sessions=4,
            default_command_sessions=2,
            max_queue_size=250,
            supports_audio=False,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_general_heating_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("bare-metal"),
            supported_who=(
                WHO_LIGHTING,
                WHO_AUTOMATION,
                WHO_HEATING,
                WHO_AUXILIARY,
                WHO_ENERGY,
                WHO_CEN_PLUS,
            ),
            hmac_algorithm="HMAC-SHA1",
            emits_cover_pre_move_stop=True,
        )


class F459Profile(GatewayProfile):
    """The F459 Web Server (``F459 020105``, F454 successor; WHO 1013 code 65).

    Verified by binary backtrace and firmware oracle (``results/F459/020105/``):
    - Gen 3 ``openserver`` (``MaxClient=50``, HMAC-SHA256 ``*98*2##``), Gen C2
      ``bt_luci`` (WHO 0/1/14/15/25 with native transitions and extended frames),
      ``coso`` (WHO 2 with pre-move STOP, WHO 9), ``bt_energia`` (WHO 3),
      Gen C ``bt_termo`` (WHO 4: drops ``*#4*0##``, forwards ``*#4*Z##``,
      ``*#4*Z*20##``, ``*#4*0#0*20##``, and adds ``DIM 60`` humidity),
      dedicated ``cosoai`` on ``scsai:21001`` (WHO 5), Gen 2b ``bt_vct``
      (bidirectional WHO 8 only, no WHO 6), ``bt_difson`` (WHO 16 — shipped and
      routed in ``stack_open.xml:94-98,177-182``, verified in oracle),
      ``bt_multi`` (WHO 22), and Gen 2C ``bt_supervisione`` (WHO 18;
      reply-form frames parsed as READs). No ``bt_taskmanager`` (WHO 17 absent).
    - ``supports_heating_zone_status`` stays ``None`` until a physical F459
      plant capture verifies ``*#4*Z##`` latency.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F459",
            firmware_version=fw_str,
            max_command_sessions=4,
            max_queue_size=250,
            event_keepalive_interval=90,
            supports_hmac=True,
            auth_measured=True,
            audio_measured=True,
            supports_audio=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=True,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("C"),
            supported_who=(*DEFAULT_SUPPORTED_WHO, WHO_ALARM, WHO_LOCK),
            emits_cover_pre_move_stop=True,
        )


class F460Profile(GatewayProfile):
    """The F460 MyHOME_Up server (``F460 020012``, AArch64 / ARM64).

    Binary backtrace proves 0 instruction differences vs ``F461 020011`` across
    ``openserver``, ``bt_luci``, ``bt_termo``, ``bt_device``, ``bt_supervisione``,
    ``bt_multi``, and ``coso`` (``ForceHMAC=1``, no WHO 3/5/6/8/16/17).
    CRITICAL CONFIG DIFFERENCE: ``F460 020012`` ``cfg/openserver:36`` sets
    ``BlockWho=0,1,2,9,4,14,15,18,22,29``, blocking those WHOs on BOTH inbound
    CMD (``*#*0##``) and outbound MONITOR for non-``127.0.0.1`` LAN clients
    (bypassed by loopback ``127.0.0.1`` in the emulator). Recorded in
    ``remote_blocked_who`` while ``supported_who`` reflects the shipped
    translators.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F460",
            firmware_version=fw_str,
            max_command_sessions=4,
            command_queue_delay=0.05,
            max_queue_size=250,
            event_keepalive_interval=90,
            audio_measured=False,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_dimension_response_injection=False,
            supports_who4_command_injection=True,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=True,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("D"),
            supported_who=tuple(
                w
                for w in DEFAULT_SUPPORTED_WHO
                if w != WHO_LOAD_CONTROL and w not in _WITHOUT_WHO16
            ),
            extra_features=("Remote BlockWho on fw 2.0.12",),
            forces_hmac=True,
            emits_cover_pre_move_stop=True,
            remote_blocked_who=(0, 1, 2, 4, 9, 14, 15, 18, 22, 29),
        )


class F461Profile(GatewayProfile):
    """The F461 server gateway stack (AArch64 / ARM64).

    Subsystems (verified by binary backtrace, oracle ``020011``, and live
    F461 2.0.11 plant captures):
    - ``openserver`` sets ``ForceHMAC=1`` (HMAC-SHA256 ``*98*2##`` mandatory
      for remote non-whitelisted clients).
    - WHO 3, 5, 6, 8, 16, 17: omitted (no ``bt_energia``, ``cosoai``,
      ``bt_vct``, ``bt_difson``, or ``bt_taskmanager``).
    - WHO 22 is listed because ``bt_multi`` translates it onto the bus
      (``sound-who22``); live routing remains unmeasured (``audio_measured=False``).

    Injection flags (live F461 2.0.11 + binary disassembly):
    - Reply-form frames are not injected (``supports_dimension_response_injection=False``).
    - ``*#4*W*#0*TTTT##`` translates onto SCS for plain zones 1..99
      (``bt_termo:0x7cd4``, ``supports_who4_command_injection=True``).
    - WHO 18 reply-form frames (``*#18*51*113*450##``, ``*#18*51*51*12345##``,
      ``*#18*51*54*320##``) are NOT injected: ``bt_supervisione``
      (``0x9438..0x95f4``) parses them as ``233`` READ requests, discards the
      payload value completely, and ACKs after its 1 s read timeout; DIM 52/1200
      NACK outright (``supports_who18_response_injection=False``).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="F461",
            firmware_version=fw_str,
            max_command_sessions=4,
            command_queue_delay=0.05,
            max_queue_size=250,
            event_keepalive_interval=90,
            audio_measured=False,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_dimension_response_injection=False,
            supports_who4_command_injection=True,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=True,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("D"),
            supported_who=tuple(
                w
                for w in DEFAULT_SUPPORTED_WHO
                if w != WHO_LOAD_CONTROL and w not in _WITHOUT_WHO16
            ),
            forces_hmac=True,
            emits_cover_pre_move_stop=True,
        )


class MH200Profile(GatewayProfile):
    """The original MH200 (WHO=13 device type 4).

    WHO 16 is verified: on a live MH200 (``*#13**15*4##``, firmware
    ``*#13**16*2*1*0##`` = 2.1.0, 2026-09-23) ``*#16*0*5##`` returned a
    state frame for every amplifier and source within 0.6 s, and the bare
    ``*#16*0##`` returned none (#53). Pacing, queue size, keepalive and the other
    subsystems are copied from the MH200N profile and have not been
    measured on an MH200.

    WHO 3 (Load Control) is verified by the firmware oracle: MH200 firmware
    2.1.2 (``020102``) ships ``bt_energia`` and translates all 9 WHO 3 force
    and measurement requests onto the SCS bus (``results/MH200/020102/oracle/full/energy-ts10.tsv``).

    WHO 25 covers both CEN+ and dry contact / IR state functions (WHAT 31/32).
    As documented in Legrand's WHO 25 specification ("Dry contact and IR state
    functions", v1.0.0, 2010, https://developer.legrand.com/uploads/2019/12/WHO_25.pdf,
    page 13 "Gateways that allow the function": MH200 NO, MH200N 03565 YES),
    the legacy MH200 firmware supports neither, supporting only classic
    CEN (WHO 15).

    WHO 6 and 8 (video door entry) are listed because a live MH200 (firmware
    2.1.0, MyHOME#667) relayed ``*8*1#1#4*74##``, ``*8*9#1#4*73##`` and
    ``*6*9##`` from a 2-wire entrance panel. They are bus-level subsystems: a
    plant without a door entry system never emits them, and they are omitted
    from ``DEFAULT_SUPPORTED_WHO`` because only models with a ``bt_vct`` /
    door-entry translator carry them.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="MH200",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            max_queue_size=100,
            event_keepalive_interval=90,
            supports_energy_instant_power=False,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("A"),
            supported_who=(
                WHO_LIGHTING,
                WHO_AUTOMATION,
                WHO_LOAD_CONTROL,
                WHO_HEATING,
                WHO_ALARM,
                WHO_DOOR_ENTRY,
                WHO_LOCK,
                WHO_AUXILIARY,
                WHO_CEN,
                WHO_SOUND,
                WHO_SCENARIO,
            ),
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK,),
        )


class MH200NProfile(GatewayProfile):
    """The MH200N.

    Supports sound system discovery (WHO 16) and WHO 22 sound diffusion
    (``bt_multi`` translator verified in firmware 1.1.8 and live F500 tuner
    traces). Hardware verified answering ``*#16*0*5##`` without NACK and
    returning full source and amplifier inventory (MyHOME#427 / comment
    5848181845).

    WHO 3 (Load Control) is verified by the firmware oracle: MH200N firmware
    1.1.8 (``010108``) ships ``bt_energia`` and translates all 9 WHO 3 force
    and measurement requests onto the SCS bus (``results/MH200N/010108/oracle/full/energy-ts10.tsv``).

    WHO 5 & 9: ``bt_alarm`` routes ``<chi>5.9</chi>`` (read-only WHO 5, 13 live
    corpus frames).

    WHO 6 & 8: Gen 1b ``bt_vct`` routes ``<chi>6.7</chi>`` (bidirectional WHO 6;
    asymmetric RX-only WHO 8 monitor calls, verified in oracle).

    WHO 18 (Energy Management) is listed: a physical MH200N 1.1.8 answers
    ``*#18*51*51##`` with ``*#18*51*51*23791364##`` in 0.19 s and relays the
    meters 51..57 (317 WHO 18 frames in four MyHOME captures), and the ``010108``
    image ships Gen 1B ``bt_supervisione`` (DIM 113 + ``#1200``; reply-form
    frames parsed as READs).
    WHO 4 general status ``*#4*0##`` emits point-to-point SCS queries to
    non-existent zone 0 (``thermo-four-zone-central.tsv:41``,
    ``findings/bt-termo.md`` QUIRK-15) and stalls with 0 replies on physical
    plants, so ``supports_general_heating_status`` is ``False``.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="MH200N",
            firmware_version=fw_str,
            command_queue_delay=0.15,
            max_queue_size=100,
            event_keepalive_interval=90,
            supports_audio=True,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("B"),
            supported_who=(
                WHO_LIGHTING,
                WHO_AUTOMATION,
                WHO_LOAD_CONTROL,
                WHO_HEATING,
                WHO_ALARM,
                WHO_DOOR_ENTRY,
                WHO_LOCK,
                WHO_AUXILIARY,
                WHO_CEN,
                WHO_SCENARIO,
                WHO_ENERGY,
                WHO_CEN_PLUS,
                WHO_SOUND,
                WHO_SOUND_DIFFUSION,
            ),
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK,),
        )


class MH201Profile(GatewayProfile):
    """The MH201 scenario programmer and gateway (bare-metal STM32F217).

    Verified by bare-metal firmware disassembly (``MH201_3_6_44_signed.bin``)
    and live MH201 3.3.6 / 3.6.43 captures (MyHOME#466, #932):
    - Hard 4-socket TCP 20000 cap (plus 26-refusal MCU reboot watchdog) and
      single-recv 50 B parser -> ``max_command_sessions=1`` is mandatory.
    - Supported: WHO 0, 1 (native ``#1*L*S`` dimmer transitions verified at
      ``0x0802d802`` + live F414 trace, no RGB/CT), 2 (standard + advanced
      10..15 / DIM 10 / ``#11..#13``; emits NO pre-move STOP on UP/DOWN),
      4 (no ``*#4*0##``, no DIM 60 humidity, no ``#0`` write, no ``#4#II``;
      DIM 20 requires ``Z#N``/``0#0``), 9 (AUX), 13/1013 (local empty-WHERE
      only), 14, 15 (RX-only: TX ``*15*`` NACKed), 17 (local scheduler),
      18 (Energy), 25 (CEN+/dry contact).
    - Absent (NACKed on TX, zero RX): WHO 3 (Load Control), 5 (Alarm),
      6 & 8 (Door Entry), 16 & 22 (Sound — live 3.6.43 fast-NACKs ``*#16*0*5##``).
    - WHO 4 actuator status: ``supports_heating_actuator_status`` intentionally
      stays ``None`` for caller policy (matching ``F455Profile``): ``*#4*Z*20##``
      NACKs while ``*#4*0#0*20##`` and ``*#4*Z#N*20##`` succeed, so callers use
      ``*#4*0#0*20##`` and per-actuator reads rather than dropping all DIM 20 reads.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="MH201",
            firmware_version=fw_str,
            command_queue_delay=0.10,
            max_queue_size=100,
            supports_audio=False,
            audio_measured=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_general_heating_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("bare-metal"),
            supported_who=(
                WHO_LIGHTING,
                WHO_AUTOMATION,
                WHO_HEATING,
                WHO_AUXILIARY,
                WHO_CEN,
                WHO_SCENARIO,
                WHO_ENERGY,
                WHO_CEN_PLUS,
            ),
            extra_features=("Clock diagnostics",),
            emits_cover_pre_move_stop=False,
            rx_only_who=(WHO_CEN,),
        )


class MH202Profile(GatewayProfile):
    """The MH202 scenario programmer and gateway (``MH202 010024``).

    Verified by binary backtrace, firmware oracle, and live captures
    (MyHOME#564, #669, #866):
    - WHO 1 & 2: ``coso`` supports native ``#1*L*S`` dimmer transitions
      (``lights-level.tsv:20-24``) and extended frames; WHO 2 emits NO pre-move
      STOP on UP/DOWN.
    - WHO 4: ``coso`` ``libplug_thermo_tr.so`` drops ``*#4*0##``, ``*#4*Z*20##``,
      ``*#4*Z*60##``, and ``#4#II``; answers ``*#4*Z##`` in 160–250 ms live.
    - WHO 5 (Alarm): ``coso`` alarm plugins (status dump verified in MyHOME#564).
    - WHO 6 & 8 (Door Entry): Gen 1b ``bt_vct`` routes ``<chi>6.7</chi>``
      (bidirectional WHO 6; asymmetric RX-only WHO 8 calls, verified in oracle
      and live in ``mh202_sound_intercom_ducking``).
    - WHO 16 & 22 (Sound): ships and routes ``home/bticino/bin/bt_difson``
      (``<chi>16</chi>`` in ``stack_open.xml:89-93,124-129``; verified in oracle
      and 56 live WHO 16 frames in ``mh202_sound_intercom_ducking``) alongside
      ``coso`` ``libplug_multi_*`` (WHO 22).
    - WHO 17: ships ``bt_taskmanager_v2``.
    - WHO 18: Gen 2A ``bt_supervisione`` (reply-form frames parsed as READs).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="MH202",
            firmware_version=fw_str,
            max_command_sessions=2,
            command_queue_delay=0.10,
            audio_measured=True,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("C-coso"),
            supported_who=(
                *DEFAULT_SUPPORTED_WHO,
                WHO_ALARM,
                WHO_DOOR_ENTRY,
                WHO_LOCK,
                WHO_SCENARIO,
            ),
            emits_cover_pre_move_stop=False,
            rx_only_who=(WHO_LOCK,),
        )


class H4890Profile(GatewayProfile):
    """The 4890 3.5" touch screen family (AM4890, H4890, LN4890, LN4890A).

    The screen sits on the SCS bus next to the burglar alarm central unit and
    relays the alarm bus: the H4890 capture in MyHOME#466 / PR #484 carries a
    disarmed panel's status dump (*5*1*0##, *5*9*0##) and zone states (WHAT
    11/18); no arm transition or alarm event is captured. ``supported_who`` is
    the class default plus WHO 5: the captures do not show the screen dropping
    heating, CEN or scenarios, so absence in a trace is not inferred. Sound is
    captured: the MyHOME#466 H4890 sweep and trace (firmware 4.0.15) carry
    received WHO 16 and WHO 22 state frames (``*16*3*Z##``, ``*16*13*Z##``,
    ``*22*...##``, ``*#22*...*12*...##``). Sessions, pacing and authentication
    are the class defaults, not measurements. WHO 5 here means reading the alarm: the plant owner reports the central unit
    rejects SCS arm/disarm from any gateway and arms through WHO 9 AUX frames
    instead (see OWNAlarmCommand).
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="H4890",
            firmware_version=fw_str,
            auth_measured=False,
            supported_who=(*DEFAULT_SUPPORTED_WHO, WHO_ALARM),
        )


class H4684Profile(GatewayProfile):
    """The H4684 colour touch screen family (H4684, H/L4684, L4684, N4684, NT4684, LGRH4684).

    Two firmware generations are evidenced:
    1. Emulated H4684 firmware 2.0.54 in the firmware oracle and binary backtrace
       (``*#13**15*13##``, ``*#13**16*2*0*54##``, ``*#1013**1*19##``):
       - Ships ``bt_luci`` (WHO 0/1/2 [pre-move STOP]/14 [RX broken]/15),
         ``bt_termo`` (WHO 4 Gen A), ``bt_energia`` (WHO 3), ``bt_alarm``
         (WHO 5 writable 36/50 + WHO 9 RX/read-only: dead-code branch at
         ``0x20077f4..0x2007810`` NACKs all ``*9*WHAT*WHERE##`` TX), ``bt_vct``
         (WHO 6 bidirectional + WHO 8 RX-only), and ``bt_difson`` (WHO 16),
         with legacy OPEN password auth in ``openserver``.
       - Does NOT ship ``bt_supervisione`` (WHO 18: 0/62 oracle frames, 0 live
         fw 6.0.11 frames), ``bt_taskmanager`` (WHO 17), ``bt_multi`` (WHO 22 on
         2.x), or WHO 25.
    2. Physical H/L4684 firmware 6.0.11 (MyHOME#466 comment 6398442412):
       - Adds ``bt_multi`` (WHO 22) alongside ``bt_difson`` (WHO 16),
         ``bt_alarm`` (WHO 5), and ``bt_vct`` (WHO 6). Firmware below 6.0.0 or
         unknown firmware conservatively omits WHO 22.
       - Its WHO 4 translator is not Gen A and is unmeasured, so
         ``thermo_generation`` and the central unit flags are ``None``.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        base_who = (
            WHO_LIGHTING,
            WHO_AUTOMATION,
            WHO_LOAD_CONTROL,
            WHO_HEATING,
            WHO_ALARM,
            WHO_DOOR_ENTRY,
            WHO_LOCK,
            WHO_AUXILIARY,
            WHO_CEN,
            WHO_SOUND,
        )
        # An unknown firmware parses as (0, 0, 0) and keeps the 2.x defaults.
        is_firmware_6 = (
            parse_firmware_version(fw_str) >= _H4684_WHO22_FIRMWARE
        )
        super().__init__(
            model_name="H4684",
            firmware_version=fw_str,
            supports_energy_instant_power=False,
            supports_who4_command_injection=False,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_actuator_status=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation(None if is_firmware_6 else "A"),
            supported_who=(
                (*base_who, WHO_SOUND_DIFFUSION) if is_firmware_6 else base_who
            ),
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK, WHO_AUXILIARY),
        )


class MyHomeServer1Profile(GatewayProfile):
    """The MyHomeServer1 (Eliot / Legrand Living Now gateway).

    Subsystems (binary backtrace ``028206`` + live captures):
    - ``openserver`` sets ``ForceHMAC=1`` (HMAC-SHA256 ``*98*2##`` mandatory
      for remote non-whitelisted clients).
    - WHO 3, 5, 6, 8, 16, 17: omitted (no ``bt_energia``, ``cosoai``,
      ``bt_vct``, ``bt_difson``, or ``bt_taskmanager``).
    - WHO 4: Gen D ``bt_termo`` (protocol-identical to ``F461``; supports
      ``#0`` temperature write injection on plain zones 1..99).
    - WHO 18: Gen 3 ``bt_supervisione`` (reply-form frames parsed as READs,
      payload discarded -> ``supports_who18_response_injection=False``).
    - WHO 22 is listed because the emulated 028206 image's ``bt_multi``
      translates it onto the bus (``sound-who22``, corroborated by fw 2.x
      captures); whether live 3.87.x routes WHO 22 is unmeasured here.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="MyHomeServer1",
            firmware_version=fw_str,
            max_command_sessions=4,
            default_command_sessions=2,
            command_queue_delay=0.02,
            max_queue_size=300,
            audio_measured=False,
            supports_hmac=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=True,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=True,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("D"),
            supported_who=tuple(
                w
                for w in DEFAULT_SUPPORTED_WHO
                if w != WHO_LOAD_CONTROL and w not in _WITHOUT_WHO16
            ),
            forces_hmac=True,
            emits_cover_pre_move_stop=True,
        )


class Bticino3488Profile(GatewayProfile):
    """The BTicino 3488 HOMETOUCH 7" touch screen (SMARTDES / Legrand 067259).

    Verified by binary backtrace, firmware oracle (``3488 030205``,
    ``results/3488/030205/oracle/full/``), and live fw ``3.2.5`` captures:
    - WHO 1 & 2: Gen D2 ``bt_luci`` and Gen D ``coso`` (identical to ``F461``:
      native transitions, extended frames, pre-move STOP on UP/DOWN).
    - WHO 4 (Thermoregulation): Gen D ``bt_termo`` (protocol-identical to
      ``F461`` / ``MyHomeServer1``: refuses ``*#4*0##``, forwards ``*#4*Z##``,
      ``*#4*Z*20##``, ``*#4*0#0*20##``, ``*#4*Z*60##``, ``*#4*0*60##``,
      supports ``#0`` write on plain zones 1..99, drops/truncates ``#4#II``).
    - WHO 8 (Intercom): Gen 2c ``bt_vct`` registers ``client_02=bt_vct;0;4;8``
      (plus ``bt_av_media`` WHO 7; no WHO 6), but ``cfg/openserver`` sets
      ``HlsNeeded=8``, which checks BTicino's LCM / mTLS X.509 peer certificate
      channel (``liblcm.so.1`` / ``SSL_get1_peer_certificate``) rather than
      OpenWebNet ``*98*2##`` HMAC. Standard TCP:20000 clients (even after full
      HMAC-SHA256 authentication) are NACKed on WHO 8 TX commands, so WHO 8 is
      marked ``rx_only_who=(WHO_LOCK,)``.
    - WHO 3, 5, 6, 16, 17: omitted.
    - WHO 18, 22, 25: forwarded by Gen 3 ``bt_supervisione`` (reply-form frames
      parsed as READs), ``bt_multi``, and ``bt_luci``.
    - Authentication: ``ForceHMAC=1`` (HMAC-SHA256 ``*98*2##`` verified live on
      fw ``3.2.5``); live WHO 22 routing remains unmeasured.
    - Command sessions: live 3488 fw ``3.2.5`` answered concurrent reads on two
      command sessions alongside an open event session (2026-11-28), and
      ``openserver`` declares ``MaxClient=50``.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="3488",
            firmware_version=fw_str,
            max_command_sessions=2,
            supports_hmac=True,
            auth_measured=True,
            audio_measured=False,
            supports_audio=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=True,
            supports_who18_response_injection=False,
            supports_general_heating_status=False,
            supports_heating_zone_status=True,
            supports_heating_actuator_status=True,
            supports_heating_humidity_request=True,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("D"),
            supported_who=(
                *tuple(
                    w
                    for w in DEFAULT_SUPPORTED_WHO
                    if w not in (WHO_LOAD_CONTROL, WHO_SOUND)
                ),
                WHO_LOCK,
            ),
            forces_hmac=True,
            emits_cover_pre_move_stop=True,
            rx_only_who=(WHO_LOCK,),
        )


class L4686SDKProfile(GatewayProfile):
    """The L4686SDK / L4686USB (3559) serial/USB SCS interface (PIC18, fw ``1.20.1``).

    Verified by bare-metal PIC18 disassembly (``4686SDK_012001.HEX``):
    - Pure 115,200 8N1 UART serial link (no TCP port 20000, no WHO 99 session
      negotiation, no password or HMAC auth; ``default_port=0``).
    - Supported bidirectional: WHO 1 (native transitions + extended frames, no
      RGB/CT), 2 (basic + DIM 10/``#11``; no pre-move STOP), 4 (no DIM 60, no
      ``#0`` write, no ``#4#II``), 6 (buggy sync NACK + async ACK on 10/11/12),
      9 (AUX), 13 (strict ``WHERE=0``; ``*#13*0*0##``/``*#13*0*1##`` broadcast
      midnight/zero date onto SCS!), 16 (Sound v1), 18 (Energy), 23, 25 (CEN+).
    - RX-only: WHO 0, 7, 14. Absent: WHO 3, 5, 8, 15, 17, 22, 24.
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="L4686SDK",
            firmware_version=fw_str,
            default_port=0,
            transport_type="serial",
            default_baudrate=115200,
            requires_password=False,
            supports_hmac=False,
            auth_measured=True,
            supports_audio=True,
            audio_measured=True,
            supports_native_transitions=True,
            supports_extended_frames=True,
            supports_who4_command_injection=False,
            supports_heating_humidity_request=False,
            supports_interface_zone_requests=False,
            **_central_flags_for_generation("bare-metal", c1_offset=False),
            supported_who=(
                WHO_LIGHTING,
                WHO_AUTOMATION,
                WHO_HEATING,
                WHO_DOOR_ENTRY,
                WHO_AUXILIARY,
                WHO_SOUND,
                WHO_ENERGY,
                WHO_CEN_PLUS,
            ),
            extra_features=("USB/RS-232 serial (no TCP/WHO 99)",),
            emits_cover_pre_move_stop=False,
        )


class Legrand3578Profile(GatewayProfile):
    """BTicino 3578 / Legrand 088328 USB OpenZigBee gateway.

    Serial parameters (19200 8N1) per ownkb:claim:c000652 and openwebnet4j
    USBConnector; b1 WHO scope {1, 2, 13} matches openwebnet4j WhereZigBee
    (Lighting, Automation, GatewayMgmt). Separating transport_type='serial'
    from address_family='zigbee' preserves a clean path for wired SCS serial
    interfaces such as L4686SDK (transport_type='serial', address_family='scs').
    """

    def __init__(self, firmware_version: _FirmwareVersion = None) -> None:
        fw_str = _firmware_string(firmware_version)
        super().__init__(
            model_name="3578",
            default_port=0,
            requires_password=False,
            recommended_transition_mode="hardware",
            supports_energy_instant_power=False,
            supports_audio=False,
            supported_who=(WHO_LIGHTING, WHO_AUTOMATION, WHO_GATEWAY),
            extra_features=("USB/Serial 19200 8N1", "ZigBee #9 addressing"),
            transport_type="serial",
            address_family="zigbee",
            default_baudrate=19200,
            command_session_idle_timeout=None,
            firmware_version=fw_str,
        )


class GenericGatewayProfile(GatewayProfile):
    def __init__(self, model_name: str = "Generic") -> None:
        super().__init__(model_name=model_name)


_GENERIC = GenericGatewayProfile()

_PROFILE_FACTORIES: dict[str, Callable[[_FirmwareVersion], GatewayProfile]] = {
    "3488": Bticino3488Profile,
    "3578": Legrand3578Profile,
    "f450": F450Profile,
    "f452": F452Profile,
    "f452v": F452VProfile,
    "f453": F453Profile,
    "f453av": F453AVProfile,
    "f454": F454Profile,
    "f455": F455Profile,
    "f459": F459Profile,
    "f460": F460Profile,
    "f461": F461Profile,
    "h4684": H4684Profile,
    "h4890": H4890Profile,
    "l4686sdk": L4686SDKProfile,
    "mh200": MH200Profile,
    "mh200n": MH200NProfile,
    "mh201": MH201Profile,
    "mh202": MH202Profile,
    "myhomeserver1": MyHomeServer1Profile,
}
_PROFILES = {key: factory(None) for key, factory in _PROFILE_FACTORIES.items()}

CANONICAL_PROFILE_ORDER = (
    "myhomeserver1",
    "3488",
    "f450",
    "f452",
    "f452v",
    "f453",
    "f453av",
    "f454",
    "f455",
    "f459",
    "f460",
    "f461",
    "h4684",
    "h4890",
    "mh202",
    "mh201",
    "mh200",
    "mh200n",
    "l4686sdk",
    "3578",
)


def canonical_profiles() -> tuple[GatewayProfile, ...]:
    return tuple(_PROFILES[key] for key in CANONICAL_PROFILE_ORDER) + (_GENERIC,)


CANONICAL_PROFILES: tuple[GatewayProfile, ...] = canonical_profiles()

_ALIASES = {
    "088328": "3578",
    "003578": "3578",
    "03578": "3578",
    "bticino3578": "3578",
    "legrand3578": "3578",
    "legrand088328": "3578",
    "openzigbee": "3578",
    "zigbee": "3578",
    "mhs1": "myhomeserver1",
    "am4890": "h4890",
    "hw4890": "h4890",
    "ln4890": "h4890",
    "ln4890a": "h4890",
    "4890": "h4890",
    "067292": "h4890",
    "67292": "h4890",
    "573958": "h4890",
    "078479": "h4890",
    "78479": "h4890",
    "l4684": "h4684",
    "hl4684": "h4684",
    "hc4684": "h4684",
    "n4684": "h4684",
    "nt4684": "h4684",
    "lgrh4684": "h4684",
    "lgr4684": "h4684",
    "h4684ip": "h4684",
    "lgrf452": "f452",
    "lgrmh200": "mh200",
    # Item numbers. MHCatalogue.db (MyHOME_Suite 3.5.38, fingerprinted in
    # OpenWebNet-Encyclopedia sources/manifest.yaml) gives each gateway a name
    # row and a number row sharing one EN_DEVICE.id_item: MH202/003535 (1902),
    # F454/003598 (1455), F455/003594 (2064), MH200N/003565 (1331).
    # 573992 is its own Legrand Arteor item; WHO_25.pdf p. 13 lists it with the
    # F453AV. Public pages: WHO_25.pdf p. 13 (03565, 573992) and the MyHOME_Suite
    # Version History (003598, 003594, 003565, 573992); none shows 003535.
    "573992": "f453av",
    "arteor573992": "f453av",
    "arteorf453av": "f453av",
    "003598": "f454",
    "03598": "f454",
    # F450 OPEN/BACnet gateway Legrand catalogue SKU (MHCatalogue.db id_item=1556).
    "003597": "f450",
    "03597": "f450",
    "003594": "f455",
    "03594": "f455",
    "03565": "mh200n",
    "003565": "mh200n",
    "003535": "mh202",
    "03535": "mh202",
    # 067259 is Legrand's catalogue number of the 3488 HOMETOUCH (SMARTDES
    # firmware conf.xml.def.067259, own-firmware-oracle findings/3488/README.md).
    "bticino3488": "3488",
    "legrand067259": "3488",
    "067259": "3488",
    "67259": "3488",
    "hometouch": "3488",
    "smartdes": "3488",
    # L4686SDK USB/serial interface aliases (4686SDK_012001.HEX; BTicino
    # L4686SDK / N4686SDK / NT4686SDK / 3559, Legrand 03559 / 088230;
    # own-firmware-oracle findings/L4686SDK/README.md:3).
    "4686sdk": "l4686sdk",
    "n4686sdk": "l4686sdk",
    "nt4686sdk": "l4686sdk",
    "l4686usb": "l4686sdk",
    "3559": "l4686sdk",
    "03559": "l4686sdk",
    "003559": "l4686sdk",
    "088230": "l4686sdk",
}

_ASCII_DIGITS_RE = re.compile(r"^[0-9]+$")
_LEGRAND_SPACED_SKU_RE = re.compile(r"^[0-9] [0-9]{3} [0-9]{2}$")


def get_gateway_profile(
    model_name: str | None,
    firmware_version: _FirmwareVersion = None,
) -> GatewayProfile:
    """Resolve a model name and optional firmware version to a profile, falling back conservatively."""
    if not model_name:
        return _GENERIC

    stripped = model_name.strip()
    if any(character in stripped for character in (":", ".")):
        return GenericGatewayProfile(model_name=model_name)

    normalized = "".join(
        character for character in stripped.lower() if character.isalnum()
    )
    if normalized.isdigit() and not (
        _ASCII_DIGITS_RE.fullmatch(stripped)
        or _LEGRAND_SPACED_SKU_RE.fullmatch(stripped)
    ):
        return GenericGatewayProfile(model_name=model_name)

    normalized = _ALIASES.get(normalized, normalized)
    if normalized in _PROFILES:
        if firmware_version is None:
            return _PROFILES[normalized]
        return _PROFILE_FACTORIES[normalized](firmware_version)
    return GenericGatewayProfile(model_name=model_name)

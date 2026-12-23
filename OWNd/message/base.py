"""Base message, signaling, and protocol dispatcher classes."""

from __future__ import annotations

from collections.abc import Callable
import contextvars
import importlib
import re
import sys
from typing import Any, TypeGuard

_EVENT_DISPATCH: dict[int, Callable[[str], OWNEvent]] = {}
_COMMAND_DISPATCH: dict[int, Callable[[str], OWNCommand]] = {}
_PARSE_GATEWAY_CTX: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "ownd_parse_gateway", default=None
)
_PARSE_STATUS_REPLY_CTX: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "ownd_parse_status_reply", default=False
)


def get_parse_gateway() -> Any:
    """Return the active gateway context during ``OWNMessage.parse`` / ``OWNEvent.parse``."""
    return _PARSE_GATEWAY_CTX.get()


def _is_valid_outbound_frame(message: OWNMessage | None, frame: str) -> TypeGuard[OWNMessage]:
    """Check the wire text too, since callers can pass a valid receive-only event."""
    return (
        message is not None
        and message.is_valid
        and not isinstance(message, OWNSignaling)
        and OWNMessage._SIGNED_WHO2_DIM10_REPLY.match(frame) is None
        and OWNMessage._match_who8_pe_underflow_status(frame) is None
    )


def _has_zigbee_context(gateway: Any) -> bool:
    """Return True iff ``gateway`` explicitly designates ``address_family == 'zigbee'``."""
    if gateway is None:
        return False
    if getattr(gateway, "address_family", None) == "zigbee":
        return True
    profile = getattr(gateway, "profile", None)
    return getattr(profile, "address_family", None) == "zigbee"

_WHO_SUBMODULES: tuple[str, ...] = (
    "actuator_lock",
    "alarm",
    "automation",
    "cen",
    "door_entry",
    "energy",
    "gateway",
    "heating",
    "lighting",
    "load",
    "scenario",
    "sound",
)


_SUBSYSTEMS_REGISTERED = False


def _ensure_all_subsystems_registered() -> None:
    """Ensure all WHO subsystem parser modules are imported and registered."""
    global _SUBSYSTEMS_REGISTERED  # pylint: disable=global-statement
    if _SUBSYSTEMS_REGISTERED:
        return
    for mod_name in _WHO_SUBMODULES:
        full_name = f"OWNd.message.{mod_name}"
        if full_name not in sys.modules:
            importlib.import_module(full_name)
    _SUBSYSTEMS_REGISTERED = True


def register_event_parser(who: int, parser: Callable[[str], OWNEvent]) -> None:
    """Register a specialized event parser for a WHO subsystem."""
    _EVENT_DISPATCH[who] = parser


def register_command_parser(who: int, parser: Callable[[str], OWNCommand]) -> None:
    """Register a specialized command parser for a WHO subsystem."""
    _COMMAND_DISPATCH[who] = parser


def require_non_empty_where(where: str | int) -> str:
    """Reject empty or wildcard-polluted WHERE strings."""
    w = str(where).strip()
    if not w or "*" in w:
        raise ValueError("where must be a non-empty address without '*'")
    return w


_require_non_empty_where = require_non_empty_where


def require_address_where(where: object) -> str:
    """Reject anything that is not a usable WHERE: not ``str`` / ``int``, ``bool``,
    ``None``, empty, or containing ``*``, ``##`` or whitespace.

    ``issubclass(bool, int)`` is true, so ``status(True)`` would pass a plain
    ``str | int`` check and build ``*#1*True##``; ``str(None)`` would build
    ``*#1*None##``; ``"12##"`` would build ``*#1*12####``. The value is
    stripped before the check, as :func:`require_non_empty_where` does.
    """
    if isinstance(where, bool) or not isinstance(where, (str, int)):
        raise ValueError(f"where must be a non-empty address without '*', not {where!r}")
    w = str(where).strip()
    if not w or "*" in w or "##" in w or any(c.isspace() for c in w):
        raise ValueError(f"where must be a non-empty address without '*', '##' or spaces, not {where!r}")
    return w



class OWNMessage:
    _ACK = re.compile(r"^\*#\*1##$")  #  *#*1##
    _NACK = re.compile(r"^\*#\*0##$")  #  *#*0##
    _BUSY_NACK = re.compile(r"^\*#\*6##$")  #  *#*6## (ownkb:claim:c000671)
    _COMMAND_SESSION = re.compile(r"^\*99\*0##$")  #  *99*0##
    _EVENT_SESSION = re.compile(r"^\*99\*1##$")  #  *99*1##
    _NONCE = re.compile(r"^\*#(\d{4,})##$")  #  *#123456789##
    _SHA = re.compile(r"^\*98\*(\d)##$")  #  *98*SHA##

    _STATUS = re.compile(
        r"^\*(?P<who>\d+)\*(?P<what>\d+)(?P<what_param>(?:#\d+)*)\*(?P<where>\*|#?\d+)(?P<where_param>(?:#\d+)*)##$"  # pylint: disable=line-too-long
    )  #  *WHO*WHAT*WHERE##
    # WHO 5 only: field units log system broadcasts with an empty WHERE
    # (*5*1*##) next to the documented star form (*5*1**##).
    _ALARM_EMPTY_WHERE = re.compile(
        r"^\*5\*(?P<what>\d+)(?P<what_param>(?:#\d+)*)\*##$"
    )  #  *5*WHAT*##
    # WHO 6: camera OFF published form has no WHERE field (*6*9##), but field
    # units may also emit a single trailing star delimiter (*6*9*##).
    # The double-star form (*6*9**##) has WHERE="*" and is matched by _STATUS.
    # Only WHAT 9 may omit WHERE; any other short WHO 6 frame is not valid.
    _DOOR_ENTRY_SHORT = re.compile(
        r"^\*6\*(?P<what>9)\*?##$"
    )  # *6*9##, *6*9*##
    # WHO 13 ZigBee USB gateway commands and indications use empty WHERE
    # (*13*12*##..*13*67*##; openwebnet4j GatewayMgmt, Encyclopedia
    # who-13-integration-gateway/zigbee-network-management.md; WHAT 61 Identify
    # is excluded as it is always unit-00 product-addressed).
    # WHAT {22, 31, 32, 33, 34} are inbound gateway indications on OWNMessage.parse
    # (and commands on OWNCommand.parse); WHAT {12, 30, 60, 65, 66, 67} are
    # client-only interface commands.
    _GATEWAY_EMPTY_WHERE = re.compile(
        r"^\*13\*(?P<what>12|22|30|31|32|33|34|60|65|66|67)\*##$"
    )
    _GATEWAY_EMPTY_WHERE_EVENT = re.compile(
        r"^\*13\*(?P<what>22|31|32|33|34)\*##$"
    )
    # ZigBee WHO 13 DIM 66 index query (*#13**66*<INDEX>##) uses '*' before
    # <INDEX> per openwebnet4j GatewayMgmt.requestProductInfo / ownkb:claim:c001958;
    # empty-WHERE DIM 66 is always a DIMENSION_REQUEST, never a reply/event.
    _ZIGBEE_DIM66_INDEX_REQUEST = re.compile(
        r"^\*#13\*\*66\*(?P<index>\d+)##$"
    )
    _STATUS_REQUEST = re.compile(
        r"^\*#(?P<who>\d+)(?:\*(?P<where>#?\d+)(?P<where_param>(?:#\d+)*))?##$"
    )  #  *#WHO*WHERE## or *#WHO##
    _DIMENSION_WRITING = re.compile(
        r"^\*#(?P<who>\d+)\*(?P<where>#?\d+)?(?P<where_param>(?:#\d+)*)?\*#(?P<dimension>\d+)(?P<dimension_param>(?:#\d+)*)?(?P<dimension_value>(?:\*\d*)+)##$"  # pylint: disable=line-too-long
    )  #  *#WHO*WHERE*#DIMENSION*VAL1*VALn##
    _DIMENSION_REQUEST = re.compile(
        r"^\*#(?P<who>\d+)\*(?P<where>#?\d+)?(?P<where_param>(?:#\d+)*)?\*(?P<dimension>\d+)(?P<dimension_param>(?:#\d+)*)?##$"
    )  #  *#WHO*WHERE*DIMENSION##
    _DIMENSION_REQUEST_REPLY = re.compile(
        r"^\*#(?P<who>\d+)\*(?P<where>#?\d+)?(?P<where_param>(?:#\d+)*)?\*(?P<dimension>\d+)(?P<dimension_param>(?:#\d+)*)?(?P<dimension_value>(?:\*\d*)+)##$"  # pylint: disable=line-too-long
    )  #  *#WHO*WHERE*DIMENSION*VAL1*VALn##
    # Receive only: legacy Gen 1a/1b bt_vct (H4684, MH200, MH200N, MH202, F453,
    # F453AV) decode_pe_addr subtracts 4000 (0xfa0) unconditionally from the
    # 12-bit SCS B2 source address (0..4095) and formats it with dev=2
    # ("%d%d" / "2%d"), emitting 2-<1..4000>[#2] when the raw SCS address is
    # 0..3999 (e.g. *8*9#1#2*2-4000## on 0x000 bus power-restore glitches).
    # On MH202_010024, formatting WHAT 1 into a 20-byte buffer placed before
    # int32 pe_addr overflows pe_addr before WHAT 9 is emitted (e.g.
    # *8*9#1#2*2-4096##, *8*9#1#2*2-65501##, *8*9#1#2*2-16768221#2##), so
    # WHAT 9 accepts signed 32-bit magnitudes 1..2147483648. Gen 1b WHAT 1
    # formats the full 12-bit callee address 0..4095 as 10..14095.
    _WHO8_PE_UNDERFLOW_WHAT9_MAX = 2_147_483_648
    _WHO8_PE_UNDERFLOW_PATTERNS = (
        re.compile(
            r"\A\*8\*(?P<what>9)(?P<what_param>#[0-9]+#[0-9]+)"
            r"\*(?P<where>2-(?P<offset>[1-9][0-9]{0,9}))(?P<where_param>(?:#2)?)##\Z",
            re.ASCII,
        ),
        re.compile(
            r"\A\*8\*(?P<what>1)(?P<what_param>#[0-9]+#[0-9]+)"
            r"\*(?P<where>2-(?:[1-9][0-9]{0,2}|[1-3][0-9]{3}|4000))(?P<where_param>(?:#2)?)##\Z",
            re.ASCII,
        ),
        re.compile(
            r"\A\*8\*(?P<what>1)(?P<what_param>#[0-9]+#[0-9]+#2-(?:[1-9][0-9]{0,2}|[1-3][0-9]{3}|4000)(?:#2)?)"
            r"\*(?P<where>1(?:0|[1-9][0-9]{0,2}|[1-3][0-9]{3}|40(?:[0-8][0-9]|9[0-5])))(?P<where_param>)##\Z",
            re.ASCII,
        ),
    )
    # Receive only: a strictly negative WHO 2 DIM 10 level means unknown.
    _SIGNED_WHO2_DIM10_REPLY = re.compile(
        r"^\*#(?P<who>2)\*(?P<where>#?\d+)(?P<where_param>(?:#\d+)*)"
        r"\*(?P<dimension>10)(?P<dimension_param>)(?P<dimension_value>\*\d+\*-0*[1-9]\d*(?:\*\d+){0,2})##$",
        re.ASCII,
    )
    # Exceptions to unsigned numeric dimension values, scoped to each reply.
    _SPECIAL_VALUE_REPLIES = (
        _SIGNED_WHO2_DIM10_REPLY,
        # *#4*WHERE*14*#TTTT*M##: setpoint with a '#' prefix (MyHOME#139).
        # Exactly the dimension 14 shape: one '#', a four-digit temperature
        # (first digit 0 or 1, as _WHO4_TEMP_REGEX) and at most one mode
        # value; ASCII digits only, so non-ASCII wire bytes stay unparsed.
        re.compile(
            r"^\*#(?P<who>4)\*(?P<where>#?[0-9]+)(?P<where_param>(?:#[0-9]+)*)\*(?P<dimension>14)(?P<dimension_param>)(?P<dimension_value>\*#[01][0-9]{3}(?:\*[0-9]+)?)##$",  # pylint: disable=line-too-long
            re.ASCII,
        ),
        # *#13**27*C1#C2#..##: gateway model name as '#'-separated ASCII codes
        # (live F461 2.0.11 and MyHomeServer1 3.87.13, MyHOME#799). The '#'
        # grammar is explicit ((?:#[0-9]+)+): every known BTicino / Legrand
        # model string has more than one character, and a single code
        # (*#13**27*70##) is indistinguishable from a plain numeric reply,
        # which _DIMENSION_REQUEST_REPLY already parses. ASCII digits only,
        # at most three per code (printable ASCII is 32..126).
        re.compile(
            r"^\*#(?P<who>13)\*(?P<where>)(?P<where_param>)\*(?P<dimension>27)(?P<dimension_param>)(?P<dimension_value>\*[0-9]{1,3}(?:#[0-9]{1,3})+)##$",  # pylint: disable=line-too-long
            re.ASCII,
        ),
    )

    """ Base class for all OWN messages """

    def __init__(self, data: str) -> None:
        self._raw: str = data
        self._human_readable_log: str = self._raw
        self._family: str = ""
        self._message_type: str | None = None
        self._match: re.Match[str] | None = None
        self._is_valid_message: bool = False
        # Explicit attribute types: every branch below only overrides what the
        # frame actually carries; missing parts keep these defaults (empty
        # lists instead of None, so consumers can index/iterate safely).
        self._who: int | None = None
        self._what: int | None = None
        self._what_param: list[str] = []
        self._where: str | None = None
        self._where_param: list[str] = []
        self._dimension: int | None = None
        self._dimension_param: list[str] = []
        self._dimension_value: list[str] = []
        self._gateway: Any = get_parse_gateway()

        if match := self._STATUS.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "STATUS"
            self._who = int(match.group("who"))
            self._what = int(match.group("what"))
            if self._what == 1000:
                self._family = "COMMAND_TRANSLATION"
            self._what_param = match.group("what_param").split("#")[1:]
            self._where = match.group("where")
            if self._who == 5 and self._where == "*":
                self._where = "0"  # the documented star form is the system address
            self._where_param = match.group("where_param").split("#")[1:]

        elif match := self._ALARM_EMPTY_WHERE.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "STATUS"
            self._who = 5
            self._what = int(match.group("what"))
            self._what_param = match.group("what_param").split("#")[1:]
            # Kept empty on purpose: gateways without a panel answer the *#5*0##
            # poll with these (*5*9*##), a panel sends *5*9*0##. Consumers must
            # not turn this spelling into a device.
            self._where = ""

        elif match := self._DOOR_ENTRY_SHORT.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "STATUS"
            self._who = 6
            self._what = int(match.group("what"))
            self._where = ""

        elif match := self._GATEWAY_EMPTY_WHERE.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._what = int(match.group("what"))
            if isinstance(self, OWNEvent):
                self._family = "EVENT"
            elif isinstance(self, OWNCommand):
                self._family = "COMMAND"
            else:
                self._family = (
                    "EVENT"
                    if self._what in (22, 31, 32, 33, 34)
                    else "COMMAND"
                )
            self._message_type = "STATUS"
            self._who = 13
            self._where = ""

        elif match := self._STATUS_REQUEST.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "REQUEST"
            self._message_type = "STATUS_REQUEST"
            self._who = int(match.group("who"))
            self._where = match.group("where")
            self._where_param = (match.group("where_param") or "").split("#")[1:]

        elif match := self._DIMENSION_REQUEST.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "REQUEST"
            self._message_type = "DIMENSION_REQUEST"
            self._who = int(match.group("who"))
            self._where = match.group("where") or ""
            self._where_param = (match.group("where_param") or "").split("#")[1:]
            self._dimension = int(match.group("dimension"))
            self._dimension_param = (match.group("dimension_param") or "").split("#")[1:]

        elif match := self._ZIGBEE_DIM66_INDEX_REQUEST.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "REQUEST"
            self._message_type = "DIMENSION_REQUEST"
            self._who = 13
            self._where = ""
            self._dimension = 66
            self._dimension_value = [match.group("index")]

        elif match := self._DIMENSION_REQUEST_REPLY.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "DIMENSION_REQUEST_REPLY"
            self._who = int(match.group("who"))
            self._where = match.group("where") or ""
            self._where_param = (match.group("where_param") or "").split("#")[1:]
            self._dimension = int(match.group("dimension"))
            self._dimension_param = (match.group("dimension_param") or "").split("#")[1:]
            self._dimension_value = match.group("dimension_value").split("*")[1:]

        elif match := self._DIMENSION_WRITING.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "COMMAND"
            self._message_type = "DIMENSION_WRITING"
            self._who = int(match.group("who"))
            self._where = match.group("where") or ""
            self._where_param = (match.group("where_param") or "").split("#")[1:]
            self._dimension = int(match.group("dimension"))
            self._dimension_param = (match.group("dimension_param") or "").split("#")[1:]
            self._dimension_value = match.group("dimension_value").split("*")[1:]

        elif match := self._match_who8_pe_underflow_status(self._raw):
            if isinstance(self, OWNCommand):
                return
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "STATUS"
            self._who = 8
            self._what = int(match.group("what"))
            self._what_param = match.group("what_param").split("#")[1:]
            self._where = match.group("where")
            self._where_param = match.group("where_param").split("#")[1:]

        elif match := self._match_special_value_reply(self._raw):
            if isinstance(self, OWNCommand) and match.re is self._SIGNED_WHO2_DIM10_REPLY:
                return
            self._is_valid_message = True
            self._match = match
            self._family = "EVENT"
            self._message_type = "DIMENSION_REQUEST_REPLY"
            self._who = int(match.group("who"))
            self._where = match.group("where")
            self._where_param = match.group("where_param").split("#")[1:]
            self._dimension = int(match.group("dimension"))
            self._dimension_param = (match.group("dimension_param") or "").split("#")[1:]
            self._dimension_value = match.group("dimension_value").split("*")[1:]

    @classmethod
    def _match_who8_pe_underflow_status(cls, data: str) -> re.Match[str] | None:
        for pattern in cls._WHO8_PE_UNDERFLOW_PATTERNS:
            if match := pattern.fullmatch(data):
                if (
                    "offset" in match.groupdict()
                    and int(match.group("offset")) > cls._WHO8_PE_UNDERFLOW_WHAT9_MAX
                ):
                    return None
                return match
        return None

    @classmethod
    def _match_special_value_reply(cls, data: str) -> re.Match[str] | None:
        for pattern in cls._SPECIAL_VALUE_REPLIES:
            if match := pattern.match(data):
                return match
        return None

    @classmethod
    def parse(
        cls,
        data: str,
        *,
        gateway: Any = None,
        is_status_reply: bool = False,
    ) -> OWNMessage | None:
        if (
            cls._ACK.match(data)
            or cls._NACK.match(data)
            or cls._BUSY_NACK.match(data)
            or cls._COMMAND_SESSION.match(data)
            or cls._EVENT_SESSION.match(data)
            or cls._NONCE.match(data)
            or cls._SHA.match(data)
        ):
            return OWNSignaling(data)
        if (
            cls._GATEWAY_EMPTY_WHERE.match(data)
            and not cls._GATEWAY_EMPTY_WHERE_EVENT.match(data)
        ) or (
            cls._ZIGBEE_DIM66_INDEX_REQUEST.match(data)
            or cls._STATUS_REQUEST.match(data)
            or cls._DIMENSION_REQUEST.match(data)
            or cls._DIMENSION_WRITING.match(data)
        ):
            return OWNCommand.parse(data, gateway=gateway)
        if (
            cls._STATUS.match(data)
            or cls._ALARM_EMPTY_WHERE.match(data)
            or cls._DOOR_ENTRY_SHORT.match(data)
            or cls._GATEWAY_EMPTY_WHERE_EVENT.match(data)
            or cls._DIMENSION_REQUEST_REPLY.match(data)
            or cls._match_who8_pe_underflow_status(data)
            or cls._match_special_value_reply(data)
        ):
            return OWNEvent.parse(
                data, gateway=gateway, is_status_reply=is_status_reply
            )
        return None

    @property
    def is_event(self) -> bool:
        return self._family == "EVENT"

    @property
    def is_command(self) -> bool:
        return self._family == "COMMAND"

    @property
    def is_request(self) -> bool:
        return self._family == "REQUEST"

    @property
    def is_translation(self) -> bool:
        return self._family == "COMMAND_TRANSLATION"

    @property
    def is_status_request(self) -> bool:
        return getattr(self, "_message_type", None) == "STATUS_REQUEST"

    @property
    def is_dimension_request(self) -> bool:
        return getattr(self, "_message_type", None) == "DIMENSION_REQUEST"

    @property
    def is_dimension_writing(self) -> bool:
        return getattr(self, "_message_type", None) == "DIMENSION_WRITING"

    @property
    def is_dimension_reply(self) -> bool:
        return getattr(self, "_message_type", None) == "DIMENSION_REQUEST_REPLY"

    @property
    def effective_what(self) -> int | None:
        """The effective 'what' ID, unwrapping Command Translation (1000#WHAT) frames."""
        what = getattr(self, "_what", None)
        what_param = getattr(self, "_what_param", [])
        if what == 1000 and what_param:
            return int(what_param[0])
        return what

    @property
    def is_valid(self) -> bool:
        return self._is_valid_message

    @property
    def who(self) -> int | None:
        """The 'who' ID of the subject of this message"""
        return self._who

    @property
    def where(self) -> str | None:
        """The 'where' ID of the subject of this message"""
        return self._where  # [1:] if self._where.startswith('#') else self._where

    def _interface_and_where_params(self) -> tuple[str | None, list[str]]:
        """Split ``_where_param`` into ``(interface, remaining_where_params)``.

        On WHO 0, 1, 2, 14, 15 and 1001, ``#4#IF`` starts at index 0.
        On WHO 4 (excluding Dimension 22 split-unit ``3#Z#N`` addresses where
        ``Z`` can be ``4``), ``#4#IF`` sits either after a bare zone/central
        address (``Z#4#IF``, length 2) or after an actuator/central-unit index
        (``Z#N#4#IF`` / ``#0#C#4#IF``, length 3), so an actuator ``4`` address
        ``Z#4`` (length 1) is never misread as an incomplete interface token.
        """
        if (
            self._who in (0, 1, 2, 14, 15, 1001)
            and len(self._where_param) > 1
            and self._where_param[0] == "4"
        ):
            return self._where_param[1], self._where_param[2:]
        if self._who == 4 and self._dimension != 22:
            if len(self._where_param) == 2 and self._where_param[0] == "4":
                return self._where_param[1], []
            if len(self._where_param) == 3 and self._where_param[1] == "4":
                return self._where_param[2], [self._where_param[0]]
        return None, self._where_param

    @property
    def interface(self) -> str | None:
        """The 'where' parameter corresponding to the bus interface of the subject of this message"""
        return self._interface_and_where_params()[0]

    @property
    def what(self) -> int | None:
        """The 'what' ID of this message"""
        return getattr(self, "_what", None)

    @property
    def what_param(self) -> list[str]:
        """The 'what' parameters of this message"""
        return getattr(self, "_what_param", [])

    @property
    def where_param(self) -> list[str]:
        """The 'where' parameters of this message"""
        return getattr(self, "_where_param", [])

    @property
    def dimension(self) -> int | None:
        """The 'dimension' ID of this message"""
        return getattr(self, "_dimension", None)

    @property
    def dimension_param(self) -> list[str]:
        """The 'dimension' parameters of this message"""
        return getattr(self, "_dimension_param", [])

    @property
    def dimension_value(self) -> list[str]:
        """The 'dimension' values of this message"""
        return getattr(self, "_dimension_value", [])

    @property
    def entity(self) -> str:
        """The ID of the subject of this message"""
        return self.unique_id

    @property
    def unique_id(self) -> str:
        """The ID of the subject of this message"""
        zb_where = self.zigbee_where
        if zb_where is not None:
            return f"{self.who}-{zb_where}"
        if self.where is None:
            return str(self.who)
        return (
            f"{self.who}-{self.where}#4#{self.interface}"
            if self.interface is not None
            else f"{self.who}-{self.where}"
        )

    @property
    def event_content(self) -> dict[str, Any]:
        _event: dict[str, Any] = {
            "message": self._raw,
            "family": self._family.replace("_", " ").capitalize(),
            "type": (self._message_type or "").replace("_", " ").capitalize(),
            "who": self._who,
        }
        if self._where:
            _event.update({"where": self._where})
        interface, where_params = self._interface_and_where_params()
        if interface:
            _event.update({"interface": interface})
        if where_params:
            _event.update({"where parameters": where_params})
        # Explicit None checks: 0 is meaningful (what=0 is OFF, dimension=0
        # is temperature) and must not be dropped from the event payload.
        if self._what is not None:
            _event.update({"what": self._what})
        if self._what_param:
            _event.update({"what parameters": self._what_param})
        if self._dimension is not None:
            _event.update({"dimension": self._dimension})
        if self._dimension_param:
            _event.update({"dimension parameters": self._dimension_param})
        if self._dimension_value:
            _event.update({"dimension values": self._dimension_value})

        return _event

    @property
    def human_readable_log(self) -> str:
        """A human readable log of the event"""
        return self._human_readable_log

    @property
    def _interface_log_text(self) -> str:
        return f" on interface {self.interface}" if self.interface is not None else ""

    def _has_malformed_zigbee_where(self) -> bool:
        if self._who not in (1, 2, 13) or not _has_zigbee_context(self._gateway):
            return False
        _, rem_where_params = self._interface_and_where_params()
        return (
            bool(rem_where_params)
            and rem_where_params[-1] == "9"
            and not self.is_zigbee
        )

    @property
    def is_general(self) -> bool:
        if self.who == 1 or self.who == 2:
            if self._has_malformed_zigbee_where():
                return False
            if self.is_zigbee:
                return self._where == "0" and self.zigbee_unit in (None, "00")
            return self._where == "0"
        return False

    @property
    def is_group(self) -> bool:
        if self.who == 1 or self.who == 2:
            if self._has_malformed_zigbee_where():
                return False
            return self._where is not None and self._where.startswith("#")
        return False

    @property
    def is_area(self) -> bool:
        if self.who == 1 or self.who == 2:
            if self.is_zigbee or self._has_malformed_zigbee_where():
                return False
            try:
                return (
                    self._where == "00"
                    or self._where == "100"
                    or (
                        self._where is not None
                        and len(self._where) == 1
                        and int(self._where) > 0
                        and int(self._where) < 10
                    )
                )
            except (TypeError, ValueError):
                return False
        return False

    @property
    def group(self) -> int | None:
        if self.is_group and self._where is not None:
            return int(self._where[1:])
        return None

    @property
    def area(self) -> int | None:
        if self.is_area and self._where is not None:
            return 10 if self._where == "100" else int(self._where)
        return None

    def _zigbee_parts(self) -> tuple[str, str | None, str | None] | None:
        """Return ``(zigbee_where, device_id, unit)`` when context and shape match."""
        if self._who not in (1, 2, 13) or not _has_zigbee_context(self._gateway):
            return None
        w = self._where
        if w is None:
            return None
        # Unicast: <1..10-digit ADDR (1..4294967295)><2-digit UNIT>#9
        if (
            3 <= len(w) <= 12
            and w.isascii()
            and w.isdigit()
            and self._where_param == ["9"]
            and 1 <= int(w[:-2]) <= 4294967295
        ):
            return f"{w}#9", w[:-2], w[-2:]
        # Broadcast: 0#<2-digit UNIT>#9 or bare 0#9
        if w == "0":
            if self._where_param == ["9"]:
                return "0#9", None, None
            if (
                len(self._where_param) == 2
                and len(self._where_param[0]) == 2
                and self._where_param[0].isascii()
                and self._where_param[0].isdigit()
                and self._where_param[1] == "9"
            ):
                return f"0#{self._where_param[0]}#9", None, self._where_param[0]
        # Group: #<1..65535>#9 without leading zero (excluded when _where_param is empty, e.g. SCS *1*1*#9##)
        if (
            w.startswith("#")
            and len(w) > 1
            and w[1] != "0"
            and w[1:].isascii()
            and w[1:].isdigit()
            and 1 <= int(w[1:]) <= 65535
            and self._where_param == ["9"]
        ):
            return f"{w}#9", None, None
        return None

    @property
    def is_zigbee(self) -> bool:
        """True when parsed under a ZigBee gateway context with a ``#9`` WHERE."""
        return self._zigbee_parts() is not None

    @property
    def zigbee_where(self) -> str | None:
        """Canonical ZigBee ``WHERE`` string (``<ADDR><UNIT>#9``, ``0#<UNIT>#9``, ``0#9``, or ``#<G>#9``)."""
        parts = self._zigbee_parts()
        return parts[0] if parts is not None else None

    @property
    def zigbee_device_id(self) -> str | None:
        """ZigBee node identifier (``<ADDR>``) for unicast frames, else ``None``."""
        parts = self._zigbee_parts()
        return parts[1] if parts is not None else None

    @property
    def zigbee_unit(self) -> str | None:
        """Two-digit ZigBee unit identifier (``<UNIT>``) when present, else ``None``."""
        parts = self._zigbee_parts()
        return parts[2] if parts is not None else None

    def __repr__(self) -> str:
        return self._raw

    def __str__(self) -> str:
        return self._raw



class OWNEvent(OWNMessage):
    """
    This class is a subclass of messages.
    All messages received during an event session are events.
    Dividing this in a subclass provides better clarity
    """

    def __init__(self, data: str) -> None:
        super().__init__(data)
        self._is_status_reply: bool = _PARSE_STATUS_REPLY_CTX.get()

    @property
    def is_status_reply(self) -> bool:
        """True when this event answered an in-flight status request on serial transport."""
        return self._is_status_reply

    def _mark_status_reply(self) -> None:
        """Mark this event as a direct reply to an in-flight status request."""
        self._is_status_reply = True

    @classmethod
    def parse(
        cls,
        data: str,
        *,
        gateway: Any = None,
        is_status_reply: bool = False,
    ) -> OWNEvent | None:
        _match = re.match(r"^\*#?(?P<who>\d+)(?:\*.+)?##$", data)

        if _match:
            _who = int(_match.group("who"))
            _ensure_all_subsystems_registered()
            parser = _EVENT_DISPATCH.get(_who)
            token = _PARSE_GATEWAY_CTX.set(gateway)
            reply_token = _PARSE_STATUS_REPLY_CTX.set(bool(is_status_reply))
            try:
                if parser is not None:
                    return parser(data)
                return cls(data)
            finally:
                _PARSE_STATUS_REPLY_CTX.reset(reply_token)
                _PARSE_GATEWAY_CTX.reset(token)

        return None


class OWNCommand(OWNMessage):
    """
    This class is a subclass of messages.
    All messages sent during a command session are commands.
    Dividing this in a subclass provides better clarity
    """

    @classmethod
    def parse(
        cls,
        data: str,
        *,
        gateway: Any = None,
        is_status_reply: bool = False,
    ) -> OWNCommand | None:
        del is_status_reply
        _match = re.match(r"^\*#?(?P<who>\d+)(?:\*.+)?##$", data)

        if _match:
            _who = int(_match.group("who"))
            _ensure_all_subsystems_registered()
            parser = _COMMAND_DISPATCH.get(_who)
            token = _PARSE_GATEWAY_CTX.set(gateway)
            try:
                if parser is not None:
                    return parser(data)
                if _who in (0, 24) or _who > 1000:
                    return cls(data)
                if _who in (7, 9):
                    return (
                        OWNStatusRequest(data)
                        if cls._STATUS_REQUEST.match(data)
                        else cls(data)
                    )
            finally:
                _PARSE_GATEWAY_CTX.reset(token)

        return None


class OWNStatusRequest(OWNCommand):
    """A status request that may target a whole subsystem."""

    def __init__(self, data: str) -> None:
        super().__init__(data)
        if self._where:
            self._human_readable_log = (
                f"Requesting status for WHO={self._who} WHERE={self._where}."
            )
        else:
            self._human_readable_log = f"Requesting global status for WHO={self._who}."

    @classmethod
    def request(cls, who: int, where: str | None = None) -> OWNStatusRequest:
        return cls(f"*#{who}*{where}##" if where else f"*#{who}##")



class OWNSignaling(OWNMessage):
    """
    This class is a subclass of messages.
    It is dedicated to signaling messages such as ACK or Authentication negotiation
    """

    def __init__(self, data: str) -> None:  # pylint: disable=super-init-not-called
        self._raw = data
        self._family = ""
        self._match: re.Match[str] | None = None
        self._type = "UNKNOWN"
        self._human_readable_log = data
        self._who: int | None = None
        self._where: str | None = None
        self._is_valid_message = False

        if match := self._ACK.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "ACK"
            self._human_readable_log = "ACK."
        elif match := self._NACK.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "NACK"
            self._human_readable_log = "NACK."
        elif match := self._BUSY_NACK.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "BUSY_NACK"
            self._human_readable_log = "BUSY NACK."
        elif match := self._NONCE.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "NONCE"
            self._human_readable_log = (
                f"Nonce challenge received: {self._match.group(1)}."
            )
        elif match := self._SHA.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = f"SHA{'-1' if self._match.group(1) == '1' else '-256'}"
            self._human_readable_log = f"SHA{'-1' if self._match.group(1) == '1' else '-256'} challenge received."  # pylint: disable=line-too-long
        elif match := self._COMMAND_SESSION.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "COMMAND_SESSION"
            self._human_readable_log = "Command session requested."
        elif match := self._EVENT_SESSION.match(self._raw):
            self._is_valid_message = True
            self._match = match
            self._family = "SIGNALING"
            self._type = "EVENT_SESSION"
            self._human_readable_log = "Event session requested."

    @property
    def nonce(self) -> str | None:
        """Return the authentication nonce IF the message is a nonce message"""
        # NB: is_nonce is a method — referencing it without calling it was
        # always truthy, making this guard ineffective.
        if self.is_nonce() and self._match is not None:
            return self._match.group(1)
        return None

    @property
    def sha_version(self) -> str | None:
        """Return the authentication SHA version IF the message is a SHA challenge message"""
        if self.is_sha() and self._match is not None:
            return self._match.group(1)
        return None

    def is_ack(self) -> bool:
        return self._type == "ACK"

    def is_nack(self) -> bool:
        return self._type == "NACK"

    def is_busy_nack(self) -> bool:
        return self._type == "BUSY_NACK"

    def is_nonce(self) -> bool:
        return self._type == "NONCE"

    def is_sha(self) -> bool:
        return self._type == "SHA-1" or self._type == "SHA-256"

    def is_sha_1(self) -> bool:
        return self._type == "SHA-1"

    def is_sha_256(self) -> bool:
        return self._type == "SHA-256"


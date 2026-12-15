# OWNd

[![PyPI version](https://img.shields.io/pypi/v/OWNd.svg?color=blue)](https://pypi.org/project/OWNd/)
[![Python versions](https://img.shields.io/pypi/pyversions/OWNd.svg)](https://pypi.org/project/OWNd/)
[![CI](https://github.com/OpenWebNet-HA/OWNd/actions/workflows/ci.yml/badge.svg)](https://github.com/OpenWebNet-HA/OWNd/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://www.apache.org/licenses/LICENSE-2.0)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![mypy: strict](https://img.shields.io/badge/mypy-strict-blue.svg)](https://mypy.readthedocs.io/en/stable/getting_started.html#strict-mode-and-configuration)
[![Typed: PEP 561](https://img.shields.io/badge/typed-PEP%20561-informational.svg)](https://peps.python.org/pep-0561/)
[![Coverage](coverage.svg)](https://app.codecov.io/github/OpenWebNet-HA/OWNd)
[![Codecov](https://codecov.io/gh/OpenWebNet-HA/OWNd/branch/master/graph/badge.svg)](https://app.codecov.io/github/OpenWebNet-HA/OWNd)

**OWNd** is an asynchronous Python library and daemon for the Legrand / BTicino **OpenWebNet** home automation protocol.

It powers the [Home Assistant MyHOME integration](https://github.com/OpenWebNet-HA/MyHOME) and serves as a standalone Python client for discovering, monitoring, and controlling OpenWebNet bus devices over TCP/IP gateways and serial USB interfaces.

> [!TIP]
> **🚀 Phase 2 Architecture**: Phase 2 architecture powers **OWNd** and **MyHOME**! Featuring strongly typed CEN / CEN+ scenario command builders and device triggers (**P2**), Thermoregulation Central Unit (3550 / 4695) master mode and zone coordination (**P4**), Multi-Gateway routing and plant isolation (**P6**), DALI Tunable White support, and 100.0% test coverage verified against the OpenWebNet Golden Corpus.

> [!NOTE]
> **🔒 Full `mypy --strict` compliance**: Every module passes strict static typing with zero suppressions, and the package ships a [PEP 561](https://peps.python.org/pep-0561/) `py.typed` marker so type checkers pick up OWNd's types in consuming projects (unblocking the Home Assistant Platinum `strict-typing` quality-scale rule for MyHOME). OWNd maintains a public `OWNSession.is_open` property, canonical line endings, and a CI gate that replays [MyHOME](https://github.com/OpenWebNet-HA/MyHOME)'s golden corpus and test suite against every OWNd change before it ships.

---

## Key Features

- **Hardened Dual-Session Architecture**: Decouples real-time bus event monitoring (`OWNEventSession`) from command and query execution (`OWNCommandSession`), preventing command bursts from interrupting event monitoring.
- **Strongly Typed CEN / CEN+ Command Builders (P2)**: Dedicated fluent builders (`OWNCenCommand`, `OWNCenPlusCommand`) with strict OpenWebNet golden corpus frame parity for short press, start pressure, still held, and release actions on pushbuttons.
- **Thermoregulation Central Unit Coordination (P4)**: Dedicated builder support for 3550 (`#0`) and 4695 (`#0#1`) central units (`OWNHeatingCommand.set_central_mode`, `set_central_temperature`, `set_central_program`, `set_central_scenario`, `set_central_weekend`, `set_central_holiday`, `set_holiday_end_date`, `set_holiday_end_time`), enabling master heating/cooling state distribution.
- **DALI Tunable White & Color Temperature**: Built-in support for DALI DT8 ballasts (F429 / F461) with Dimension 14 color temperature encoding and bidirectional Kelvin/mireds conversion.
- **OpenWebNet Golden Corpus Validation**: Cross-checked and validated against the community OpenWebNet Golden Corpus (466 frame fixtures, 346 of them captured on community plants) ensuring exact frame encodings, dimensions, and edge cases.
- **Serial & USB Dongle Support**: Built-in single-channel serial transport (`AsyncSerialTransport`) for the Legrand 3578 USB/ZigBee interface with in-band event and command-reply demultiplexing.
- **Connection Resilience**:
  - Fail-closed SHA-1 and HMAC-SHA2 gateway authentication with constant-time signature verification.
  - OS-level TCP keepalive (`SO_KEEPALIVE`) with aggressive probing (30s idle / 10s interval / 3 count) to detect silent network drops (power loss, cable unplugged) in ~60s.
  - Periodic application-level keepalives and passive watchdogs.
  - Non-blocking bounded timeouts on handshakes and commands to prevent event loop stalls.
  - Multi-frame response collection for large bus status sweeps (up to 256 frames).
- **Declarative Hardware Profiles**: Tailored queue pacing, session concurrency, and subsystem limits for known Legrand/BTicino hardware (MyHomeServer1, 3488, F450, F452, F452V, F453, F453AV, F454, F455, F459, F460, F461, H4684, H4890, MH202, MH201, MH200, MH200N, L4686SDK, 3578, and conservative generic fallbacks).
- **Modern Python & Strict 100% Test Coverage**: Designed for Python **3.11+**, tested continuously against Python 3.11, 3.12, 3.13, and 3.14 with strict **100.0% line coverage** unconditionally enforced across all core modules.

---

## Installation

Install the latest stable release from PyPI:

```bash
pip install OWNd
```

To test preview releases or beta builds:

```bash
pip install --pre OWNd
```

### Optional Extras

- **Serial / USB support** (for BTicino 3578 / Legrand 088328 USB dongles via `serialx`): included by default in `pip install OWNd`; `"OWNd[serial]"` is kept as a backward-compatible alias.
- **Development & test suite**:
  ```bash
  pip install "OWNd[test]"
  ```

---

## Supported Subsystems (WHO Catalog)

OWNd parses OpenWebNet frames and dispatches typed commands and events across the full MyHOME spectrum:

<!-- START_WHO_CATALOG_TABLE -->
| WHO | Subsystem | Description & Capabilities | Event / Command Classes |
|:---:|:---|:---|:---|
| **0** | Scenarios | Stored scenario activation (`WHAT 1–16` on F420 and 3456, `17–20` on 3456 only) from control panels, F420 scenario recording / erase and central-unit lock, unavailable and memory-full states | `OWNScenarioEvent` |
| **1** / **1001** | Lighting | On/off switching, dimming level (0–100%) with automatic legacy pre-09W29 F414 coarse preset fallback (speed 240 / 0xF0), DALI Tunable White (Dimension 14, 2000K–6535K / mireds), status queries, actuator autodiagnostic masks (WHO 1001 Dimensions 7 and 11, from lighting and automation actuators alike) | `OWNLightingCommand`, `OWNLightingEvent`, `OWNLightingDiagnosticEvent` |
| **2** | Automation | Shutters, blinds and motorized curtains: Up/Down/Stop, Dimension 10 status replies (state, position), Dimension 11 go-to-level position (`*#2*WHERE*#11#PRIORITY*LEVEL##`), short & full replies | `OWNAutomationCommand`, `OWNAutomationEvent` |
| **3** | Load Control | Priority forcing (`*3*2*#N##`, firmware-verified), priority states 0–3, priority status and central-unit measurement requests with typed voltage, current, power, and energy properties (`WHO_3.pdf` v1.0.0 & `bt_energia` register mappings) | `OWNLoadCommand`, `OWNLoadEvent` |
| **4** / **1004** | Thermoregulation / Climate | Multi-zone temperature readouts, target adjustments, HVAC modes (Heat/Cool/Auto/Off), local offsets, fan coil speeds, valve states, Central Unit 3550/4695 master coordination, thermoregulation autodiagnostics (WHO 1004: 24-bit masks of Dimensions 7, 8, 11 and 12 of the central unit, probes and actuators, 16-bit zone masks of Dimensions 21 and 22, Dimension 23 fault counts) | `OWNHeatingCommand`, `OWNHeatingDiagnosticCommand`, `OWNHeatingEvent`, `OWNHeatingDiagnosticEvent` |
| **5** | Burglar Alarm | Zone status, system arming / disarming states | `OWNAlarmCommand`, `OWNAlarmEvent` |
| **6** | Door Entry & Lock | Door entry unit and electric lock status, door open/close events, lock release commands | `OWNDoorEntryCommand`, `OWNDoorEntryEvent` |
| **8** | Intercom / Video Door Entry | Video door entry and intercom call signaling, answering, camera and audio control | `OWNIntercomCommand`, `OWNIntercomEvent` |
| **9** | Auxiliary | Auxiliary channel ON/OFF indications (`*9*1*WHERE##` / `*9*0*WHERE##`, WHERE as sent) for remote relays and inter-system signaling | `OWNAuxEvent` |
| **13** / **1013** | Gateway Diagnostics & Clock | Gateway date/time synchronization, timezone offsets, firmware and diagnostic object model metadata | `OWNGatewayCommand`, `OWNGatewayDiagnosticCommand`, `OWNGatewayEvent`, `OWNGatewayDiagnosticEvent` |
| **14** | Special Commands / Actuator Lock | Actuator lock (`*14*0*WHERE##`, `$03WW001100`) and unlock (`*14*1*WHERE##`, `$03WW001000`) commands and events across Point-to-Point (`APL`) and `#4#01..09` local bus interface addresses (the parser also reads `#4#11..15` and the undocumented `*#14*WHERE##` shape; neither is built) | `OWNActuatorLockCommand`, `OWNActuatorLockEvent` |
| **15** | CEN Scenarios | Scenario control, pushbutton push/release/extended press events, strongly typed command builders | `OWNCenCommand`, `OWNCENEvent` |
| **16** / **22** | Sound Diffusion | Multi-source selection, zone activation, volume adjustment, F441 matrix routing, WHO 22 paging and standby | `OWNSoundCommand`, `OWNSoundDiffusionCommand`, `OWNSoundEvent`, `OWNSoundDiffusionEvent`, `OWNAVCommand` |
| **17** | Scenario Programmer | MH200N / MH202 scenario activation and state monitoring | `OWNSceneCommand`, `OWNSceneEvent` |
| **18** | Energy Management | Active power (W), hourly/daily/monthly consumption (Wh) as OWNd and MyHOME read them (the PDF labels DIMENSION 51..54 'Watt' and only 72 'Wh'), Stop & Go breaker diagnostics | `OWNEnergyCommand`, `OWNStopAndGoCommand`, `OWNEnergyEvent`, `OWNStopAndGoEvent` |
| **25** | CEN+ & Dry Contacts | 32-button keypads, rotary knob encoders (CW/CCW), dry contacts, PIR sensors, strongly typed command builders | `OWNCenPlusCommand`, `OWNCENPlusEvent`, `OWNDryContactCommand`, `OWNDryContactEvent` |
<!-- END_WHO_CATALOG_TABLE -->

---

## Hardware Gateway Profiles

Gateways have varying processing limitations, socket budgets, and pacing requirements. OWNd uses declarative profiles to protect your hardware:

<!-- START_GATEWAY_PROFILES_TABLE -->
| Gateway Model | Concurrency | Queue Delay | Event keepalive | Features |
|:---|:---:|:---:|:---:|:---|
| **MyHomeServer1** | 4 sessions (2 default) | 20 ms | OS TCP only | HMAC-SHA2, Native transitions, Extended frames, Sound unmeasured |
| **3488** | 2 sessions | 50 ms | OS TCP only | HMAC-SHA2, Native transitions, Extended frames, Sound unmeasured |
| **F450** | 1 session | 100 ms | OS TCP only | Legacy password auth, BACnet/HVAC only (WHO 4 + 13/10xx) |
| **F452** | 1 session | 150 ms | OS TCP only | Safe pacing, Auth unmeasured, Sound unmeasured |
| **F452V** | 1 session | 150 ms | OS TCP only | Safe pacing, Auth unmeasured, Sound unmeasured |
| **F453** | 1 session | 150 ms | OS TCP only | Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **F453AV** | 1 session | 150 ms | OS TCP only | Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5), CEN+ documented from FW 2.1.7 |
| **F454** | 4 sessions | 50 ms | 90 s | HMAC-SHA2, Native transitions, Extended frames, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **F455** | 4 sessions (2 default) | 50 ms | OS TCP only | HMAC-SHA1, Native transitions, Extended frames |
| **F459** | 4 sessions | 50 ms | 90 s | HMAC-SHA2, Native transitions, Extended frames, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **F460** | 4 sessions | 50 ms | 90 s | HMAC-SHA2, Native transitions, Extended frames, Sound unmeasured, Remote BlockWho on fw 2.0.12 |
| **F461** | 4 sessions | 50 ms | 90 s | HMAC-SHA2, Native transitions, Extended frames, Sound unmeasured |
| **H4684** | 1 session | 50 ms | OS TCP only | Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **H4890** | 1 session | 50 ms | OS TCP only | Auth unmeasured, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **MH202** | 2 sessions | 100 ms | OS TCP only | HMAC-SHA2, Native transitions, Extended frames, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **MH201** | 1 session | 100 ms | OS TCP only | Legacy password auth, Native transitions, Extended frames, Clock diagnostics |
| **MH200** | 1 session | 150 ms | 90 s | Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **MH200N** | 1 session | 150 ms | 90 s | Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5) |
| **L4686SDK** | 1 session | 50 ms | N/A (serial) | Native transitions, Extended frames, Sound system (WHO 16), USB/RS-232 serial (no TCP/WHO 99) |
| **3578** | 1 session | 50 ms | N/A (serial) | USB/Serial 19200 8N1, ZigBee #9 addressing |
| **Generic Gateway** | 1 session | 50 ms | OS TCP only | Conservative fallback |
<!-- END_GATEWAY_PROFILES_TABLE -->

Session, pacing and authentication values in the H4890 row are class defaults, not measurements; only its WHO set (the class default plus the burglar alarm) is stated.

Profiles can be resolved automatically using `get_gateway_profile(model_name)`:

```python
from OWNd.profiles import get_gateway_profile

profile = get_gateway_profile("F454")
print(f"Max concurrent sessions: {profile.max_command_sessions}")
print(f"Command queue delay: {profile.command_queue_delay}s")
```

---

## Quick Start

### 1. High-Level TCP Transport (Dual-Session)

```python
import asyncio
from OWNd.connection import OWNGateway
from OWNd.transport.tcp import AsyncTcpTransport
from OWNd.message import OWNMessage

async def main():
    # Configure gateway credentials
    gateway = OWNGateway({
        "address": "192.168.1.50",
        "port": 20000,
        "password": "12345",
    })

    transport = AsyncTcpTransport(gateway)

    # Register an event listener for bus notifications
    def on_event(msg: OWNMessage | str):
        if isinstance(msg, OWNMessage) and msg.is_event:
            print(f"Bus Event: {msg.human_readable_log}")

    transport.register_listener(on_event)

    # Connect both event and command channels
    if await transport.connect():
        print("Connected to OpenWebNet gateway!")

        # Send a command: Turn ON light at address 12 (*1*1*12##)
        response = await transport.send("*1*1*12##")
        print(f"Command response: {response}")

        # Keep listening for events
        await asyncio.sleep(10)
        await transport.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
```

### 2. Direct Session Management

For fine-grained control, `OWNEventSession` and `OWNCommandSession` can be operated independently:

```python
import asyncio
from OWNd.connection import OWNGateway, OWNEventSession, OWNCommandSession

async def main():
    gateway = OWNGateway({"address": "192.168.1.50", "port": 20000, "password": "12345"})

    # Event listening session
    event_session = OWNEventSession(gateway=gateway)
    await event_session.connect()

    # Command session
    command_session = OWNCommandSession(gateway=gateway)
    await command_session.connect()

    # Query status of zone 1 climate: *#4*1*0##
    status = await command_session.send("*#4*1*0##", is_status_request=True)
    print(f"Status response: {status}")

    await event_session.close()
    await command_session.close()

asyncio.run(main())
```

### 3. Serial / USB Dongle (BTicino 3578 / Legrand 088328)

```python
import asyncio
from OWNd.transport.serial import AsyncSerialTransport

async def main():
    transport = AsyncSerialTransport(port="/dev/ttyUSB0")
    transport.register_listener(lambda msg: print(f"Serial Inbound: {msg}"))

    if await transport.connect():
        # Send OpenZigBee frame over serial (unicast unit 01 on node 123456)
        await transport.send("*1*1*12345601#9##")

    await asyncio.sleep(5)
    await transport.disconnect()

asyncio.run(main())
```

### 4. Strongly Typed CEN / CEN+ & Central Unit Commands (Phase 2)

```python
from OWNd.message import (
    CLIMATE_MODE_COOL,
    CLIMATE_MODE_HEAT,
    CLIMATE_MODE_OFF,
    OWNCenCommand,
    OWNCenPlusCommand,
    OWNHeatingCommand,
)

# CEN (WHO=15): Button 2 short press on scenario controller 12
frame_cen_press = OWNCenCommand.press(where="12", button=2)                # *15*02*12##
frame_cen_release = OWNCenCommand.release_short_press(where="12", button=2)  # *15*02#1*12##

# CEN+ (WHO=25): Button 5 short press on virtual object 21 -> *25*21#5*21##
frame_cenplus_press = OWNCenPlusCommand.press(where="21", button=5)

# CEN+ (WHO=25): Button 5 still held event -> *25*23#5*21##
frame_cenplus_held = OWNCenPlusCommand.still_held(where="21", button=5)

# CEN+ (WHO=25): Button 5 release after a long press -> *25*24#5*21##
frame_cenplus_rel = OWNCenPlusCommand.release(where="21", button=5)

# Central Unit (WHO=4): Set 3550 (#0) master mode to Heating -> *4*1*#0##
frame_heat = OWNHeatingCommand.set_central_mode(where="#0", mode=CLIMATE_MODE_HEAT)  # "heat"

# Central Unit (WHO=4): Set 4695 (#0#1) master mode to Cooling -> *4*0*#0#1##
frame_cool = OWNHeatingCommand.set_central_mode(where="#0#1", mode=CLIMATE_MODE_COOL)  # "cool"

# Central Unit (WHO=4): Turn Central Unit OFF -> *4*303*#0##
frame_off = OWNHeatingCommand.set_central_mode(where="#0", mode=CLIMATE_MODE_OFF)  # "off"
```

---

## Command Line Interface (CLI)

OWNd includes a built-in CLI for discovering gateways and inspecting live bus events:

### Auto-Discovery (SSDP)

Scan the local network for OpenWebNet gateways and listen for events:

```bash
python -m OWNd
```

### Direct Connection

Connect to a known gateway IP address:

```bash
python -m OWNd --address 192.168.1.50 --port 20000 --password 12345 --verbose 2
```

Available options:
- `-a`, `--address`: IP address of the gateway
- `-p`, `--port`: Gateway TCP port (default: `20000`)
- `-P`, `--password`: Numeric OPEN password or HMAC secret (default: `12345`)
- `-m`, `--mac`: MAC address (used as unique identifier when skipping SSDP)
- `-v`, `--verbose`: Verbosity level (`0` = WARNING, `1` = INFO, `2` = DEBUG)

---

## Development

Clone the repository and install development dependencies:

```bash
git clone https://github.com/OpenWebNet-HA/OWNd.git
cd OWNd
pip install -e ".[test]" ruff mypy
```

### Running Tests

Execute the test suite across all subsystems:

```bash
python -m pytest -q
```

### Static Analysis & Linting

Verify type safety and coding standards:

```bash
ruff check OWNd tests setup.py
mypy OWNd
```

---

## License

This project is licensed under the **Apache License 2.0**, the same license as Home Assistant Core. See the [LICENSE](LICENSE) file for details.


## 📊 Code Coverage & Quality Assurance

OWNd maintains an automated test suite with strict **100.0% line coverage** verified continuously in CI across Python 3.11, 3.12, 3.13, and 3.14:

<!-- START_COVERAGE_TABLE -->

| Component / Module | Coverage | Notes |
|---|:---:|---|
| [`OWNd/__init__.py`](OWNd/__init__.py) | **100%** | Package initialization and version metadata |
| [`OWNd/connection/__init__.py`](OWNd/connection/__init__.py) | **100%** | Hardened dual-session TCP engine & connection package exports |
| [`OWNd/connection/auth.py`](OWNd/connection/auth.py) | **100%** | Pure cryptographic routines: Open password, HMAC-SHA1/SHA256, hex/dec conversions |
| [`OWNd/connection/command_session.py`](OWNd/connection/command_session.py) | **100%** | Command queue pacing, synchronized send, and request/reply tracking |
| [`OWNd/connection/event_session.py`](OWNd/connection/event_session.py) | **100%** | Long-lived event bus session, keepalives, and automatic reconnection |
| [`OWNd/connection/gateway.py`](OWNd/connection/gateway.py) | **100%** | Gateway configuration container, endpoint discovery, and profile mapping |
| [`OWNd/connection/session.py`](OWNd/connection/session.py) | **100%** | Base TCP transport, negotiation state machine, and frame buffering |
| [`OWNd/discovery.py`](OWNd/discovery.py) | **100%** | SSDP multicast and UPnP XML gateway discovery and descriptor parsing |
| [`OWNd/exceptions.py`](OWNd/exceptions.py) | **100%** | Core OWNd library component |
| [`OWNd/message/__init__.py`](OWNd/message/__init__.py) | **100%** | OpenWebNet message package exports & WHO subsystem registries |
| [`OWNd/message/actuator_lock.py`](OWNd/message/actuator_lock.py) | **100%** | WHO 14: Special commands and actuator lock/unlock events and commands |
| [`OWNd/message/alarm.py`](OWNd/message/alarm.py) | **100%** | WHO 5: Intrusion and technical alarm subsystem events and commands |
| [`OWNd/message/automation.py`](OWNd/message/automation.py) | **100%** | WHO 2: Automation and motorized shutter events and commands |
| [`OWNd/message/base.py`](OWNd/message/base.py) | **100%** | Base message, signaling, and protocol dispatcher registries |
| [`OWNd/message/cen.py`](OWNd/message/cen.py) | **100%** | WHO 15 & WHO 25: CEN, CEN+, and dry contact control events/commands |
| [`OWNd/message/door_entry.py`](OWNd/message/door_entry.py) | **100%** | WHO 6 & WHO 8: Door entry, electric lock, and video intercom events/commands |
| [`OWNd/message/energy.py`](OWNd/message/energy.py) | **100%** | WHO 18: Energy management, power, and diagnostic pulse events/commands |
| [`OWNd/message/gateway.py`](OWNd/message/gateway.py) | **100%** | WHO 13: Gateway management, clock/date configuration, and model telemetry |
| [`OWNd/message/heating.py`](OWNd/message/heating.py) | **100%** | WHO 4: Thermoregulation, heating/cooling zone control, and temperature decoders |
| [`OWNd/message/lighting.py`](OWNd/message/lighting.py) | **100%** | WHO 1: Lighting controls, dimming, RGB/HSV color, and motion/PIR sensors |
| [`OWNd/message/load.py`](OWNd/message/load.py) | **100%** | WHO 3: Load control, priority forcing, and central-unit measurement events/commands |
| [`OWNd/message/scenario.py`](OWNd/message/scenario.py) | **100%** | WHO 0, WHO 9, WHO 17: Scenario activation, auxiliary commands, and MH200/MH202 scenes |
| [`OWNd/message/sound.py`](OWNd/message/sound.py) | **100%** | WHO 16 & WHO 22: Sound system, advanced sound diffusion, F441 matrix routing and paging |
| [`OWNd/profiles.py`](OWNd/profiles.py) | **100%** | Declarative hardware gateway models across 20 canonical hardware profiles |
| [`OWNd/transport/__init__.py`](OWNd/transport/__init__.py) | **100%** | Transport subpackage exports |
| [`OWNd/transport/base.py`](OWNd/transport/base.py) | **100%** | Abstract transport layer and event listener notification contracts |
| [`OWNd/transport/serial.py`](OWNd/transport/serial.py) | **100%** | Async Serial/USB transport for Legrand 3578 interface with in-band demux |
| [`OWNd/transport/tcp.py`](OWNd/transport/tcp.py) | **100%** | Dual-session TCP transport linking event and command channels |

<!-- END_COVERAGE_TABLE -->

> **Live Test Execution**: View detailed line-by-line coverage and test history on [**Codecov (OpenWebNet-HA/OWNd)**](https://app.codecov.io/github/OpenWebNet-HA/OWNd) or download the interactive coverage report from the [**CI GitHub Actions run**](https://github.com/OpenWebNet-HA/OWNd/actions/workflows/ci.yml).

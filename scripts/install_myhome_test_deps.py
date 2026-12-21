#!/usr/bin/env python3
"""Install OWNd and MyHOME's test dependencies under Home Assistant's package constraints.

Home Assistant wheels declare direct dependencies such as ``home-assistant-bluetooth==2.0.0``,
whose own wheel metadata leaves transitive Bluetooth packages upper-unbounded
(``habluetooth>=4.0``) and relies on ``homeassistant/package_constraints.txt`` inside the
``homeassistant`` wheel to pin them (for example ``habluetooth==7.1.2`` on HA 2026.10.4).

Installing ``pytest-homeassistant-custom-component`` (or ``pytest-homeassistant``) without
``-c package_constraints.txt`` lets ``pip`` pull incompatible breaking releases from PyPI
(such as ``habluetooth>=10``, which removed ``habluetooth.util.recover_adapter`` while
``pytest-homeassistant-custom-component``'s session-wide ``mock_bluetooth_adapters`` fixture
still patches it).

This script resolves that chicken-and-egg ordering in a single ``pip install`` pass:
1. Read ``MyHOME/pyproject.toml`` to select the Home Assistant pytest harness requirement
   (``pytest-homeassistant`` or ``pytest-homeassistant-custom-component``).
2. Download the harness wheel with ``--no-deps`` and read its exact ``homeassistant`` requirement
   from ``.dist-info/METADATA``.
3. Download that ``homeassistant`` wheel with ``--no-deps`` and extract
   ``homeassistant/package_constraints.txt``.
4. Install the harness wheel, the ``homeassistant`` wheel, and MyHOME's test dependencies
   under ``-c package_constraints.txt``, then install the resolved local ``OWNd`` checkout
   and verify its PEP 610 ``direct_url.json`` provenance.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
import email
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
import urllib.request
import zipfile

DEFAULT_HARNESS_REQ = "pytest-homeassistant-custom-component"
HARNESS_PACKAGES = ("pytest-homeassistant", "pytest-homeassistant-custom-component")
CONSTRAINTS_MEMBER = "homeassistant/package_constraints.txt"

MYHOME_TEST_DEPS: tuple[str, ...] = (
    "pytest-cov",
    "pytest-socket",
    "pytest-freezer",
    "syrupy",
    "time-machine",
    "python-dateutil",
    "pytz",
    "freezegun",
    "requests-mock",
    "respx",
    "paho-mqtt",
    "tqdm",
    "jsonschema",
    "pyyaml",
    "packaging",
)

_REQ_NAME_RE = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
_EXTRA_MARKER_RE = re.compile(r"\bextra\s*==")

_OWND_PROVENANCE_PROBE = (
    "import importlib.metadata as m, json; "
    "d = m.distribution('OWNd'); "
    "print(json.dumps({'version': d.version, 'direct_url': d.read_text('direct_url.json')}))"
)

Runner = Callable[[list[str]], int]
ProvenanceVerifier = Callable[[str, Path], None]


class InstallError(Exception):
    """Dependency resolution or installation failed."""


def canonicalize_name(name: str) -> str:
    """PEP 503 canonical package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_name(requirement: str) -> str | None:
    """Extract the canonical package name from a PEP 508 requirement string."""
    head = requirement.split(";", 1)[0].strip()
    match = _REQ_NAME_RE.match(head)
    if match is None:
        return None
    return canonicalize_name(match.group(1))


def select_harness_requirement(myhome_dir: Path) -> str:
    """Select the Home Assistant pytest harness requirement from MyHOME/pyproject.toml."""
    pyproject = myhome_dir / "pyproject.toml"
    if not pyproject.is_file():
        return DEFAULT_HARNESS_REQ
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise InstallError(f"Cannot parse {pyproject}: {err}") from err

    project = data.get("project")
    if not isinstance(project, dict):
        return DEFAULT_HARNESS_REQ

    candidates: list[str] = []
    deps = project.get("dependencies")
    if isinstance(deps, list):
        candidates.extend(d for d in deps if isinstance(d, str))
    optional = project.get("optional-dependencies")
    if isinstance(optional, dict):
        test_deps = optional.get("test")
        if isinstance(test_deps, list):
            candidates.extend(d for d in test_deps if isinstance(d, str))

    for target in HARNESS_PACKAGES:
        for req in candidates:
            if requirement_name(req) == target:
                return req.split(";", 1)[0].strip()
    return DEFAULT_HARNESS_REQ


def find_wheel(wheel_dir: Path, package_name: str) -> Path:
    """Find the downloaded wheel for ``package_name`` in ``wheel_dir``."""
    target = canonicalize_name(package_name)
    matches = sorted(
        whl
        for whl in wheel_dir.glob("*.whl")
        if canonicalize_name(whl.name.split("-", 1)[0]) == target
    )
    if not matches:
        raise InstallError(f"No wheel for {package_name!r} found in {wheel_dir}")
    return matches[-1]


def read_homeassistant_requirement(harness_wheel: Path) -> str:
    """Read the unconditional ``homeassistant`` requirement from a harness wheel."""
    try:
        with zipfile.ZipFile(harness_wheel) as archive:
            metadata_names = [
                name
                for name in archive.namelist()
                if name.count("/") == 1 and name.endswith(".dist-info/METADATA")
            ]
            if not metadata_names:
                raise InstallError(f"{harness_wheel.name} has no .dist-info/METADATA")
            raw_meta = archive.read(metadata_names[0])
    except (OSError, zipfile.BadZipFile) as err:
        raise InstallError(f"Cannot read wheel {harness_wheel}: {err}") from err

    message = email.message_from_bytes(raw_meta)
    for raw_req in message.get_all("Requires-Dist") or ():
        spec_part, sep, marker_part = raw_req.partition(";")
        if sep and _EXTRA_MARKER_RE.search(marker_part):
            continue
        cleaned = spec_part.strip().replace("(", "").replace(")", "")
        if requirement_name(cleaned) == "homeassistant":
            return cleaned
    raise InstallError(f"{harness_wheel.name} declares no unconditional homeassistant requirement")


def extract_package_constraints(ha_wheel: Path, destination: Path) -> Path:
    """Extract ``homeassistant/package_constraints.txt`` from ``ha_wheel``."""
    try:
        with zipfile.ZipFile(ha_wheel) as archive:
            if CONSTRAINTS_MEMBER not in archive.namelist():
                raise InstallError(f"{ha_wheel.name} does not contain {CONSTRAINTS_MEMBER}")
            payload = archive.read(CONSTRAINTS_MEMBER)
    except (OSError, zipfile.BadZipFile) as err:
        raise InstallError(f"Cannot read wheel {ha_wheel}: {err}") from err

    if not payload.strip():
        raise InstallError(f"{CONSTRAINTS_MEMBER} in {ha_wheel.name} is empty")
    destination.write_bytes(payload)
    return destination


def default_runner(cmd: list[str]) -> int:
    """Execute ``cmd`` and return its exit code."""
    print(f"[install_myhome_test_deps] {' '.join(cmd)}", flush=True)
    env: dict[str, str] | None = None
    if cmd[1:4] == ["-m", "pip", "download"] and "PIP_CONSTRAINT" in os.environ:
        env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
    return subprocess.run(cmd, check=False, env=env).returncode


def validate_ownd_direct_url(
    raw_direct_url: str | None,
    expected_dir: Path,
    *,
    installed_version: str | None = None,
) -> None:
    """Validate PEP 610 ``direct_url.json`` confirms ``OWNd`` came from ``expected_dir``."""
    expected_resolved = expected_dir.resolve()
    expected_uri = expected_resolved.as_uri()
    ver_label = f" ({installed_version})" if installed_version else ""

    if raw_direct_url is None or not raw_direct_url.strip():
        raise InstallError(
            f"Installed OWNd{ver_label} has no direct_url.json "
            f"(likely installed from PyPI instead of local checkout {expected_resolved})"
        )

    try:
        payload = json.loads(raw_direct_url)
    except json.JSONDecodeError as err:
        raise InstallError(
            f"Installed OWNd{ver_label} has invalid direct_url.json: {err}"
        ) from err

    if not isinstance(payload, dict) or not isinstance(payload.get("url"), str):
        raise InstallError(
            f"Installed OWNd{ver_label} direct_url.json is missing a string 'url' field"
        )

    raw_url: str = payload["url"]
    if not isinstance(payload.get("dir_info"), dict):
        raise InstallError(
            f"Installed OWNd{ver_label} came from {raw_url!r} "
            f"(not a local directory install; expected {expected_uri!r})"
        )

    if raw_url == expected_uri:
        return

    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme == "file" and parsed.netloc in ("", "localhost"):
        try:
            installed_path = Path(urllib.request.url2pathname(parsed.path)).resolve()
        except OSError:
            installed_path = None
        if installed_path == expected_resolved:
            return

    raise InstallError(
        f"Installed OWNd{ver_label} came from {raw_url!r}, "
        f"expected local checkout {expected_uri!r}"
    )


def verify_ownd_install(
    python: str,
    ownd_dir: Path,
    *,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> None:
    """Verify that ``OWNd`` installed in ``python`` came from local checkout ``ownd_dir``."""
    expected_dir = ownd_dir.resolve()
    try:
        res = run_cmd(
            [python, "-P", "-c", _OWND_PROVENANCE_PROBE],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as err:
        raise InstallError(
            f"Failed to verify OWNd install provenance via {python}: {err}"
        ) from err

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise InstallError(
            f"Failed to inspect installed OWNd distribution (exit {res.returncode}): {detail}"
        )

    try:
        info = json.loads((res.stdout or "").strip())
    except json.JSONDecodeError as err:
        raise InstallError(
            f"Unexpected OWNd provenance probe output: {res.stdout!r}"
        ) from err

    if not isinstance(info, dict):
        raise InstallError(f"Unexpected OWNd provenance probe output: {info!r}")

    version = info.get("version") if isinstance(info.get("version"), str) else None
    direct_url = info.get("direct_url") if isinstance(info.get("direct_url"), str) else None
    validate_ownd_direct_url(direct_url, expected_dir, installed_version=version)
    print(
        f"[install_myhome_test_deps] Verified OWNd {version or '(unknown)'} "
        f"installed from {expected_dir}",
        flush=True,
    )


def install_dependencies(
    *,
    ownd_dir: Path,
    myhome_dir: Path,
    python: str = sys.executable,
    work_dir: Path | None = None,
    run: Runner | None = None,
    verify_ownd: ProvenanceVerifier | None = None,
) -> None:
    """Download Home Assistant's package constraints and install test dependencies + OWNd."""
    runner = default_runner if run is None else run
    verifier = verify_ownd_install if verify_ownd is None else verify_ownd

    ownd_dir = ownd_dir.resolve()
    myhome_dir = myhome_dir.resolve()
    if not (ownd_dir / "pyproject.toml").is_file():
        raise InstallError(f"OWNd checkout not found at {ownd_dir}")

    harness_req = select_harness_requirement(myhome_dir)
    harness_pkg = requirement_name(harness_req) or DEFAULT_HARNESS_REQ

    with tempfile.TemporaryDirectory(prefix="myhome-ha-wheels-", dir=work_dir) as tmp:
        wheel_dir = Path(tmp)

        rc = runner(
            [
                python,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--only-binary=:all:",
                "--dest",
                str(wheel_dir),
                harness_req,
            ]
        )
        if rc != 0:
            raise InstallError(f"Failed to download harness wheel for {harness_req!r} (exit {rc})")

        harness_wheel = find_wheel(wheel_dir, harness_pkg)
        ha_req = read_homeassistant_requirement(harness_wheel)

        rc = runner(
            [
                python,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--only-binary=:all:",
                "--dest",
                str(wheel_dir),
                ha_req,
            ]
        )
        if rc != 0:
            raise InstallError(f"Failed to download Home Assistant wheel for {ha_req!r} (exit {rc})")

        ha_wheel = find_wheel(wheel_dir, "homeassistant")
        constraints_file = extract_package_constraints(ha_wheel, wheel_dir / "package_constraints.txt")

        rc = runner(
            [
                python,
                "-m",
                "pip",
                "install",
                "-c",
                str(constraints_file),
                str(harness_wheel),
                str(ha_wheel),
                *MYHOME_TEST_DEPS,
            ]
        )
        if rc != 0:
            raise InstallError(f"Failed to install constrained Home Assistant test dependencies (exit {rc})")

        rc = runner([python, "-m", "pip", "install", "-c", str(constraints_file), str(ownd_dir)])
        if rc != 0:
            print(
                "::notice title=MyHOME conformance deps::"
                "OWNd requires a newer dependency than Home Assistant package_constraints.txt; "
                "retrying OWNd install without HA constraints.",
                flush=True,
            )
            rc = runner([python, "-m", "pip", "install", str(ownd_dir)])
            if rc != 0:
                raise InstallError(f"Failed to install OWNd from {ownd_dir} (exit {rc})")

    verifier(python, ownd_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--ownd", type=Path, required=True, help="path to the OWNd checkout")
    parser.add_argument("--myhome", type=Path, required=True, help="path to the MyHOME checkout")
    parser.add_argument("--python", default=sys.executable, help="Python interpreter to invoke pip with")
    args = parser.parse_args(argv)

    try:
        install_dependencies(ownd_dir=args.ownd, myhome_dir=args.myhome, python=args.python)
    except InstallError as err:
        print(f"::error title=MyHOME conformance deps::{err}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

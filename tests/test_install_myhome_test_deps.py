"""Constrained Home Assistant dependency installer for MyHOME conformance (scripts/install_myhome_test_deps.py)."""
from __future__ import annotations

from pathlib import Path
import json
import subprocess
import sys
import zipfile

import pytest

from scripts import install_myhome_test_deps as mod
from scripts.install_myhome_test_deps import (
    CONSTRAINTS_MEMBER,
    DEFAULT_HARNESS_REQ,
    InstallError,
    extract_package_constraints,
    find_wheel,
    install_dependencies,
    read_homeassistant_requirement,
    select_harness_requirement,
    validate_ownd_direct_url,
    verify_ownd_install,
)


def _write_fake_wheel(
    wheel_dir: Path,
    *,
    dist_name: str,
    version: str,
    requires_dist: list[str] | None = None,
    extra_files: dict[str, bytes] | None = None,
    include_metadata: bool = True,
) -> Path:
    wheel_path = wheel_dir / f"{dist_name}-{version}-py3-none-any.whl"
    meta_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
    ]
    for req in requires_dist or ():
        meta_lines.append(f"Requires-Dist: {req}")
    metadata_bytes = ("\n".join(meta_lines) + "\n\n").encode("utf-8")

    with zipfile.ZipFile(wheel_path, "w") as archive:
        if include_metadata:
            archive.writestr(f"{dist_name}-{version}.dist-info/METADATA", metadata_bytes)
        for member, payload in (extra_files or {}).items():
            archive.writestr(member, payload)
    return wheel_path


# --- pyproject harness selection --------------------------------------------------------------


def test_select_harness_defaults_when_pyproject_missing_or_unlisted(tmp_path: Path) -> None:
    assert select_harness_requirement(tmp_path) == DEFAULT_HARNESS_REQ

    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    assert select_harness_requirement(tmp_path) == DEFAULT_HARNESS_REQ


def test_select_harness_reads_custom_component_pin_from_myhome_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n"
        "name = 'custom-components-myhome'\n"
        "[project.optional-dependencies]\n"
        "test = [\n"
        "  'pytest>=8.0.0',\n"
        "  'pytest-homeassistant-custom-component>=0.13.100 ; python_version >= \"3.14\"',\n"
        "]\n",
        encoding="utf-8",
    )
    assert select_harness_requirement(tmp_path) == "pytest-homeassistant-custom-component>=0.13.100"


def test_select_harness_prefers_official_pytest_homeassistant_when_migrated(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n"
        "name = 'custom-components-myhome'\n"
        "[project.optional-dependencies]\n"
        "test = ['pytest-homeassistant==2026.12.3']\n",
        encoding="utf-8",
    )
    assert select_harness_requirement(tmp_path) == "pytest-homeassistant==2026.12.3"


def test_select_harness_rejects_malformed_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project\nbroken", encoding="utf-8")
    with pytest.raises(InstallError, match="Cannot parse"):
        select_harness_requirement(tmp_path)


# --- wheel metadata & constraint extraction ---------------------------------------------------


def test_read_homeassistant_requirement_ignores_extra_conditional_entries(tmp_path: Path) -> None:
    whl = _write_fake_wheel(
        tmp_path,
        dist_name="pytest_homeassistant_custom_component",
        version="0.13.375",
        requires_dist=[
            "pytest==9.0.3",
            'homeassistant>=2099.1.0 ; extra == "dev"',
            "homeassistant (==2026.10.4)",
        ],
    )
    assert read_homeassistant_requirement(whl) == "homeassistant ==2026.10.4"


def test_read_homeassistant_requirement_errors_when_missing_or_corrupt(tmp_path: Path) -> None:
    no_ha = _write_fake_wheel(
        tmp_path,
        dist_name="pytest_homeassistant_custom_component",
        version="0.13.375",
        requires_dist=["pytest==9.0.3"],
    )
    with pytest.raises(InstallError, match="no unconditional homeassistant requirement"):
        read_homeassistant_requirement(no_ha)

    no_meta = _write_fake_wheel(
        tmp_path,
        dist_name="pytest_homeassistant",
        version="0.0.1",
        include_metadata=False,
    )
    with pytest.raises(InstallError, match="no .dist-info/METADATA"):
        read_homeassistant_requirement(no_meta)

    corrupt = tmp_path / "corrupt-0.1-py3-none-any.whl"
    corrupt.write_bytes(b"not a zip")
    with pytest.raises(InstallError, match="Cannot read wheel"):
        read_homeassistant_requirement(corrupt)


def test_extract_package_constraints_validates_payload(tmp_path: Path) -> None:
    constraints_bytes = b"habluetooth==7.1.2\nbleak==3.0.2\n"
    ha_whl = _write_fake_wheel(
        tmp_path,
        dist_name="homeassistant",
        version="2026.10.4",
        extra_files={CONSTRAINTS_MEMBER: constraints_bytes},
    )
    dest = tmp_path / "out_constraints.txt"
    assert extract_package_constraints(ha_whl, dest) == dest
    assert dest.read_bytes() == constraints_bytes

    missing_whl = _write_fake_wheel(tmp_path, dist_name="homeassistant", version="2026.10.3")
    with pytest.raises(InstallError, match="does not contain"):
        extract_package_constraints(missing_whl, dest)

    empty_whl = _write_fake_wheel(
        tmp_path,
        dist_name="homeassistant",
        version="2026.10.2",
        extra_files={CONSTRAINTS_MEMBER: b"   \n"},
    )
    with pytest.raises(InstallError, match="is empty"):
        extract_package_constraints(empty_whl, dest)


def test_find_wheel_raises_when_absent(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match="No wheel"):
        find_wheel(tmp_path, "homeassistant")


# --- full installation orchestration ----------------------------------------------------------


def test_install_dependencies_applies_ha_constraints_in_single_pass(tmp_path: Path) -> None:
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    (ownd_dir / "pyproject.toml").write_text("[project]\nname = 'OWNd'\n", encoding="utf-8")

    myhome_dir = tmp_path / "MyHOME"
    myhome_dir.mkdir()
    (myhome_dir / "pyproject.toml").write_text(
        "[project]\nname = 'custom-components-myhome'\n"
        "[project.optional-dependencies]\n"
        "test = ['pytest-homeassistant-custom-component>=0.13.100']\n",
        encoding="utf-8",
    )

    calls: list[list[str]] = []
    observed_constraints: list[str] = []

    def fake_runner(cmd: list[str]) -> int:
        calls.append(cmd)
        if cmd[1:4] == ["-m", "pip", "download"]:
            dest = Path(cmd[cmd.index("--dest") + 1])
            spec = cmd[-1]
            if spec.startswith("pytest-homeassistant-custom-component"):
                _write_fake_wheel(
                    dest,
                    dist_name="pytest_homeassistant_custom_component",
                    version="0.13.375",
                    requires_dist=["homeassistant==2026.10.4"],
                )
            elif spec == "homeassistant==2026.10.4":
                _write_fake_wheel(
                    dest,
                    dist_name="homeassistant",
                    version="2026.10.4",
                    extra_files={CONSTRAINTS_MEMBER: b"habluetooth==7.1.2\n"},
                )
            return 0
        if "-c" in cmd:
            c_file = Path(cmd[cmd.index("-c") + 1])
            observed_constraints.append(c_file.read_text(encoding="utf-8"))
        return 0

    verified: list[tuple[str, Path]] = []

    install_dependencies(
        ownd_dir=ownd_dir,
        myhome_dir=myhome_dir,
        python="python3.14",
        work_dir=tmp_path,
        run=fake_runner,
        verify_ownd=lambda py, path: verified.append((py, path)),
    )

    assert len(calls) == 4
    assert calls[0][:4] == ["python3.14", "-m", "pip", "download"]
    assert calls[0][-1] == "pytest-homeassistant-custom-component>=0.13.100"
    assert calls[1][-1] == "homeassistant==2026.10.4"
    assert calls[2][:5] == ["python3.14", "-m", "pip", "install", "-c"]
    assert any("pytest_homeassistant_custom_component-0.13.375" in arg for arg in calls[2])
    assert any("homeassistant-2026.10.4" in arg for arg in calls[2])
    assert calls[3][:5] == ["python3.14", "-m", "pip", "install", "-c"]
    assert calls[3][-1] == str(ownd_dir.resolve())
    assert observed_constraints == ["habluetooth==7.1.2\n", "habluetooth==7.1.2\n"]
    assert verified == [("python3.14", ownd_dir.resolve())]


def test_install_dependencies_falls_back_when_ownd_floor_exceeds_ha_constraints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    (ownd_dir / "pyproject.toml").write_text("[project]\nname = 'OWNd'\n", encoding="utf-8")
    myhome_dir = tmp_path / "MyHOME"
    myhome_dir.mkdir()

    calls: list[list[str]] = []
    verified: list[tuple[str, Path]] = []

    def fake_runner(cmd: list[str]) -> int:
        calls.append(cmd)
        if cmd[1:4] == ["-m", "pip", "download"]:
            dest = Path(cmd[cmd.index("--dest") + 1])
            if "homeassistant==" in cmd[-1]:
                _write_fake_wheel(
                    dest,
                    dist_name="homeassistant",
                    version="2026.10.4",
                    extra_files={CONSTRAINTS_MEMBER: b"habluetooth==7.1.2\nserialx==1.11.0\n"},
                )
            else:
                _write_fake_wheel(
                    dest,
                    dist_name="pytest_homeassistant_custom_component",
                    version="0.13.375",
                    requires_dist=["homeassistant==2026.10.4"],
                )
            return 0
        # Simulate constrained OWNd install failing because OWNd bumped serialx floor.
        if cmd[-1] == str(ownd_dir.resolve()) and "-c" in cmd:
            return 1
        return 0

    install_dependencies(
        ownd_dir=ownd_dir,
        myhome_dir=myhome_dir,
        python="python3.14",
        work_dir=tmp_path,
        run=fake_runner,
        verify_ownd=lambda py, path: verified.append((py, path)),
    )
    assert len(calls) == 5
    assert calls[4] == ["python3.14", "-m", "pip", "install", str(ownd_dir.resolve())]
    assert verified == [("python3.14", ownd_dir.resolve())]
    assert "::notice title=MyHOME conformance deps::" in capsys.readouterr().out


def test_relative_ownd_path_resolves_to_absolute_dir_and_never_bare_package_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression test: Path('./OWNd') strips './' to 'OWNd'; pip must get the resolved dir."""
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    (ownd_dir / "pyproject.toml").write_text("[project]\nname = 'OWNd'\n", encoding="utf-8")
    myhome_dir = tmp_path / "MyHOME"
    myhome_dir.mkdir()
    (myhome_dir / "pyproject.toml").write_text(
        "[project]\nname = 'custom-components-myhome'\n"
        "[project.optional-dependencies]\n"
        "test = ['pytest-homeassistant-custom-component>=0.13.100']\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    expected_ownd = ownd_dir.resolve()
    calls: list[list[str]] = []
    verified: list[tuple[str, Path]] = []

    def fake_runner(cmd: list[str]) -> int:
        calls.append(cmd)
        if cmd[1:4] == ["-m", "pip", "download"]:
            dest = Path(cmd[cmd.index("--dest") + 1])
            if cmd[-1].startswith("pytest-homeassistant-custom-component"):
                _write_fake_wheel(
                    dest,
                    dist_name="pytest_homeassistant_custom_component",
                    version="0.13.375",
                    requires_dist=["homeassistant==2026.10.4"],
                )
            else:
                _write_fake_wheel(
                    dest,
                    dist_name="homeassistant",
                    version="2026.10.4",
                    extra_files={CONSTRAINTS_MEMBER: b"habluetooth==7.1.2\n"},
                )
            return 0
        # Also exercise the unconstrained fallback path with a relative --ownd argument.
        if cmd[-1] == str(expected_ownd) and "-c" in cmd:
            return 1
        return 0

    monkeypatch.setattr(mod, "default_runner", fake_runner)
    monkeypatch.setattr(mod, "verify_ownd_install", lambda py, path: verified.append((py, path)))

    rc = mod.main(["--ownd", "./OWNd", "--myhome", "./MyHOME"])
    assert rc == 0
    assert len(calls) == 5
    # Both constrained and unconstrained fallback installs must pass the resolved path, never bare "OWNd".
    assert calls[3][-1] == str(expected_ownd)
    assert calls[4][-1] == str(expected_ownd)
    assert "OWNd" not in calls[3]
    assert "OWNd" not in calls[4]
    assert verified == [(sys.executable, expected_ownd)]


# --- local-checkout provenance verification ---------------------------------------------------


def test_validate_ownd_direct_url_accepts_matching_local_directory(tmp_path: Path) -> None:
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    uri = ownd_dir.resolve().as_uri()

    validate_ownd_direct_url(json.dumps({"dir_info": {}, "url": uri}), ownd_dir, installed_version="2.1.1b1")
    validate_ownd_direct_url(
        json.dumps({"dir_info": {"editable": True}, "url": uri}),
        ownd_dir,
        installed_version="2.1.1b1",
    )


def test_validate_ownd_direct_url_rejects_pypi_vcs_and_mismatched_origins(tmp_path: Path) -> None:
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    other_dir = tmp_path / "other-OWNd"
    other_dir.mkdir()

    # PyPI wheels have no direct_url.json.
    with pytest.raises(InstallError, match="no direct_url.json"):
        validate_ownd_direct_url(None, ownd_dir, installed_version="2.1.0")
    with pytest.raises(InstallError, match="no direct_url.json"):
        validate_ownd_direct_url("   ", ownd_dir, installed_version="2.1.0")

    # Malformed or incomplete direct_url.json.
    with pytest.raises(InstallError, match="invalid direct_url.json"):
        validate_ownd_direct_url("{not-json", ownd_dir)
    with pytest.raises(InstallError, match="missing a string 'url'"):
        validate_ownd_direct_url(json.dumps({"dir_info": {}}), ownd_dir)
    with pytest.raises(InstallError, match="missing a string 'url'"):
        validate_ownd_direct_url(json.dumps(["not-a-dict"]), ownd_dir)

    # Non-directory installs (git VCS / wheel archive) must fail.
    with pytest.raises(InstallError, match="not a local directory install"):
        validate_ownd_direct_url(
            json.dumps({"url": "https://github.com/OpenWebNet-HA/OWNd.git", "vcs_info": {"vcs": "git"}}),
            ownd_dir,
            installed_version="2.1.1b1",
        )
    with pytest.raises(InstallError, match="not a local directory install"):
        validate_ownd_direct_url(
            json.dumps({"url": (tmp_path / "ownd-2.1.0.whl").as_uri(), "archive_info": {}}),
            ownd_dir,
            installed_version="2.1.0",
        )

    # Local directory install from a different checkout must fail.
    with pytest.raises(InstallError, match="expected local checkout"):
        validate_ownd_direct_url(
            json.dumps({"dir_info": {}, "url": other_dir.resolve().as_uri()}),
            ownd_dir,
            installed_version="2.1.1b1",
        )


def test_verify_ownd_install_checks_target_interpreter_and_errors_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    seen_cmds: list[list[str]] = []

    def ok_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        payload = {
            "version": "2.1.1b1",
            "direct_url": json.dumps({"dir_info": {}, "url": ownd_dir.resolve().as_uri()}),
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload) + "\n", stderr="")

    verify_ownd_install("python3.14", ownd_dir, run_cmd=ok_run)
    assert seen_cmds[0][:3] == ["python3.14", "-P", "-c"]
    assert "Verified OWNd 2.1.1b1 installed from" in capsys.readouterr().out

    # PyPI install (direct_url is None) fails immediately.
    def pypi_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        payload = {"version": "2.1.0", "direct_url": None}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    with pytest.raises(InstallError, match="no direct_url.json"):
        verify_ownd_install("python3.14", ownd_dir, run_cmd=pypi_run)

    # Probe subprocess failure (e.g. PackageNotFoundError) raises InstallError.
    def fail_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="PackageNotFoundError: OWNd")

    with pytest.raises(InstallError, match="Failed to inspect installed OWNd distribution"):
        verify_ownd_install("python3.14", ownd_dir, run_cmd=fail_run)

    # OSError launching interpreter raises InstallError.
    def os_err_run(_cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise OSError("missing binary")

    with pytest.raises(InstallError, match="Failed to verify OWNd install provenance"):
        verify_ownd_install("python3.14", ownd_dir, run_cmd=os_err_run)

    # Invalid probe JSON raises InstallError.
    def bad_json_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="not-json", stderr="")

    with pytest.raises(InstallError, match="Unexpected OWNd provenance probe output"):
        verify_ownd_install("python3.14", ownd_dir, run_cmd=bad_json_run)


def test_verify_ownd_install_end_to_end_subprocess_with_synthetic_dist_info(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the real ``_OWND_PROVENANCE_PROBE`` snippet in a child Python process."""
    ownd_dir = tmp_path / "OWNd"
    ownd_dir.mkdir()
    site_dir = tmp_path / "site"
    dist_info = site_dir / "OWNd-2.1.1b1.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: OWNd\nVersion: 2.1.1b1\n", encoding="utf-8")

    monkeypatch.setenv("PYTHONPATH", str(site_dir))

    # Without direct_url.json (PyPI wheel): fails.
    with pytest.raises(InstallError, match="no direct_url.json"):
        verify_ownd_install(sys.executable, ownd_dir)

    # With direct_url.json pointing to the local checkout: succeeds.
    (dist_info / "direct_url.json").write_text(
        json.dumps({"dir_info": {}, "url": ownd_dir.resolve().as_uri()}),
        encoding="utf-8",
    )
    verify_ownd_install(sys.executable, ownd_dir)

    # With direct_url.json pointing elsewhere: fails.
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    (dist_info / "direct_url.json").write_text(
        json.dumps({"dir_info": {}, "url": other_dir.resolve().as_uri()}),
        encoding="utf-8",
    )
    with pytest.raises(InstallError, match="expected local checkout"):
        verify_ownd_install(sys.executable, ownd_dir)


def test_main_reports_error_annotation_on_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = mod.main(["--ownd", str(tmp_path / "missing"), "--myhome", str(tmp_path)])
    assert rc == 1
    assert "::error title=MyHOME conformance deps::" in capsys.readouterr().out

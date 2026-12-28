# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Makefile's checks: the paths it installs to and removes, what
the engine is built with"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("prefix", ["/nowhere ", "/no where", "/nowhere*", "/no;where"])
@pytest.mark.parametrize("target", ["install", "uninstall"])
def test_a_prefix_the_shell_would_split_is_refused(prefix, target):
    # (-n: nothing is run, were it taken)
    made = subprocess.run(["make", "-n", target, f"PREFIX={prefix}"], capture_output=True,
                          text=True, cwd=Path(__file__).resolve().parent.parent)
    assert made.returncode != 0 and "PREFIX and DESTDIR" in made.stderr


def check_crates(directory, cargo, crates="", path=os.environ["PATH"]):
    """tools/crates.sh check, on a copy of the crate, cargo having kept
    nothing (offline: never downloads)"""
    root = Path(__file__).resolve().parent.parent
    crate = directory / "mixengine"
    (crate / "src").mkdir(parents=True)
    (directory / "tools").mkdir()
    shutil.copy(root / "tools" / "crates.sh", directory / "tools")
    for name in ("Cargo.toml", "Cargo.lock", "build.rs"):
        shutil.copy(root / "mixengine" / name, crate)
    (crate / "src" / "lib.rs").touch()
    return subprocess.run([directory / "tools" / "crates.sh", "check"], capture_output=True, text=True,
                          env={**os.environ, "CARGO": cargo, "RUST_CRATES": crates, "PATH": path,
                               "CARGO_HOME": str(directory / "home"), "REGISTRY": str(directory / "none")})


@pytest.mark.skipif(shutil.which("cargo") is None, reason="no cargo")
def test_missing_crates_are_said_with_the_command_that_downloads_them(tmp_path):
    made = check_crates(tmp_path, "cargo --locked")
    assert made.returncode == 1
    # (first, where the distribution packages them, the command for its own)
    lines = made.stderr.splitlines()
    assert lines[0] == "The Rust crates that the audio engine is built from are not here."
    assert lines[-3].endswith("o download them:")
    assert lines[-2:] == ["  make crates", "Then run make again."]


@pytest.mark.skipif(shutil.which("cargo") is None, reason="no cargo")
@pytest.mark.parametrize("version, said", [
    ("0.28.2-3", ["To install your distribution's:", "  sudo apt install --no-install-recommends "
                  "librust-bindgen-dev librust-cc-dev librust-pyo3-dev", "Or to download them:"]),
    ("0.22.6-1", ["Your distribution's are too old.", "To download them:"]),
    ("(none)", ["To download them:"])])
def test_the_distributions_crates_come_first_unless_too_old(tmp_path, version, said):
    # (a Debian: no dnf, and apt-cache with this version of pyo3)
    commands = tmp_path / "bin"
    commands.mkdir()
    for name in ("bash", "cargo", "cat", "cmp", "dirname", "ln", "mkdir", "mv", "rm", "rustc", "sed"):
        if shutil.which(name):
            (commands / name).symlink_to(shutil.which(name))
    (commands / "apt-cache").write_text(f"#!/bin/sh\necho '  Candidate: {version}'\n")
    (commands / "apt-cache").chmod(0o755)
    made = check_crates(tmp_path, "cargo", path=str(commands))
    assert made.stderr.splitlines()[1:] == said + ["  make crates", "Then run make again."]


def test_the_pyo3_versions_looked_for_are_those_of_cargo_toml():
    root = Path(__file__).resolve().parent.parent
    low, high = re.search(r'pyo3 = { version = ">=0\.(\d+)[^,]*, <0\.(\d+)"',
                          (root / "mixengine" / "Cargo.toml").read_text()).groups()
    assert f'PYO3_MINORS="{low} {int(high) - 1}"' in (root / "tools" / "crates.sh").read_text()


def test_make_help_lists_every_target():
    root = Path(__file__).resolve().parent.parent
    made = subprocess.run(["make", "-s", "help"], capture_output=True, text=True, cwd=root)
    listed = set(re.findall(r"^ +make (\w+) ", made.stdout, re.M))
    targets = set(re.search(r"^\.PHONY: (.*)$", (root / "Makefile").read_text(), re.M).group(1).split())
    # (make itself is engine; the others are parts of what is listed)
    assert targets - listed == {"all", "engine", "check-needs", "test-python", "test-engine"}
    assert listed <= targets


@pytest.mark.skipif(shutil.which("cargo") is None, reason="no cargo")
def test_one_kind_of_crates_can_be_asked_for(tmp_path):
    made = check_crates(tmp_path, "cargo", crates="system")
    assert made.returncode == 1 and made.stderr.startswith("The Rust crates of the system do not have")
    made = check_crates(tmp_path / "other", "cargo", crates="mine")
    assert made.returncode == 2 and 'not "mine"' in made.stderr


def test_a_missing_cargo_is_said(tmp_path):
    made = check_crates(tmp_path, "no-such-cargo")
    assert made.returncode == 1 and '"no-such-cargo" does not run' in made.stderr


def build_needs(directory, os_release, cargo="echo cargo 1.75.0"):
    """tools/needs.sh where pkg-config finds no library"""
    root = Path(__file__).resolve().parent.parent
    (directory / "os-release").write_text(os_release)
    (directory / "pkg-config").write_text("#!/bin/sh\nexit 1\n")
    (directory / "pkg-config").chmod(0o755)
    env = {**os.environ, "OS_RELEASE": str(directory / "os-release"), "CARGO": cargo,
           "CC": "sh", "LIBCLANG_PATH": "/", "PATH": f"{directory}:{os.environ['PATH']}"}
    return subprocess.run([root / "tools" / "needs.sh"], capture_output=True, text=True, env=env)


@pytest.mark.parametrize("os_release, command", [
    ("ID=fedora", "sudo dnf install"),
    ("ID=raspbian\nID_LIKE=debian", "sudo apt install"),
    ('ID=mint\nID_LIKE="ubuntu debian"', "sudo apt install"),
    ("ID='gentoo'", "emerge --ask --noreplace")])
def test_missing_libraries_are_said_with_the_command_of_the_readme(tmp_path, os_release, command):
    made = build_needs(tmp_path, os_release)
    assert made.returncode == 1
    assert " Missing: libFLAC, " in made.stderr
    said, then = made.stderr.splitlines()[-2:]
    assert said.startswith(f"  {command} ") and then == "Then run make again."
    packages = said.strip().removeprefix(command).split()
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text().split()
    assert len(packages) == 6 and not [p for p in packages if p not in readme]


def test_missing_libraries_are_named_on_another_distribution(tmp_path):
    made = build_needs(tmp_path, "ID=arch")
    assert made.returncode == 1
    assert "libFLAC, mpg123, lilv, Rubber Band, PipeWire, libdbus." in made.stderr
    assert "sudo" not in made.stderr


def test_a_rust_too_old_is_said(tmp_path):
    made = build_needs(tmp_path, "ID=debian", cargo="echo cargo 1.63.0")
    assert made.returncode == 1 and "1.75 or newer, and this is cargo 1.63.0" in made.stderr


def test_without_pkg_config_the_libraries_are_required_not_missing(tmp_path):
    # (a PATH with only what the script itself runs)
    for name in ("bash", "dirname", "grep", "sh"):
        (tmp_path / name).symlink_to(shutil.which(name))
    (tmp_path / "os-release").write_text("ID=debian")
    script = Path(__file__).resolve().parent.parent / "tools" / "needs.sh"
    made = subprocess.run([script], capture_output=True, text=True, env={
        "PATH": str(tmp_path), "OS_RELEASE": str(tmp_path / "os-release"), "CC": "sh",
        "LIBCLANG_PATH": "/", "CARGO": "echo cargo 1.75.0"})
    assert made.returncode == 1 and "issing" not in made.stderr
    assert "Required: Python, pkg-config, libFLAC, " in made.stderr


def report(**changed):
    root = Path(__file__).resolve().parent.parent
    return subprocess.run([root / "tools" / "needs.sh", "--report"], capture_output=True, text=True,
                          env={**os.environ, **changed})


@pytest.mark.skipif(shutil.which("cargo") is None, reason="no cargo")
def test_the_report_says_the_versions_and_whether_all_is_well(tmp_path):
    import yaml
    made = report()
    lines = made.stdout.splitlines()
    assert f"  PyYAML {yaml.__version__}" in lines
    assert any(re.fullmatch(r"  Rust \(cargo\) \d+\.\d+.*", line) for line in lines)
    assert (made.returncode == 0) == (lines[-1] == "Everything needed is here: run make.")
    # The crates missing: said, and the rest reported all the same
    made = report(CARGO_HOME=str(tmp_path), REGISTRY=str(tmp_path))
    if not (Path(__file__).resolve().parent.parent / "mixengine" / "vendor").exists():
        assert made.returncode == 1 and "\n  make crates\n" in made.stdout
        assert "  Rust crates:" not in made.stdout
    assert f"  PyYAML {yaml.__version__}" in made.stdout


def test_the_report_goes_on_without_cargo():
    made = report(CARGO="no-such-cargo")
    assert made.returncode == 1 and "Missing: Rust's cargo" in made.stdout
    assert "\nTo run MixLab:\n" in made.stdout and "\nOptional:\n" in made.stdout

"""Unit tests for scripts/build_app.sh codesign and otool verification."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT_SRC = REPO_ROOT / "scripts" / "build_app.sh"


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture
def isolated_build_env(tmp_path: Path):
    """Create an isolated project tree with stubbed uv, codesign, otool, and ditto."""
    project_dir = tmp_path / "project"
    scripts_dir = project_dir / "scripts"
    assets_dir = project_dir / "assets"
    bin_dir = tmp_path / "bin"
    log_file = tmp_path / "stub_calls.log"

    scripts_dir.mkdir(parents=True)
    assets_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    script_copy = scripts_dir / "build_app.sh"
    shutil.copy2(BUILD_SCRIPT_SRC, script_copy)
    script_copy.chmod(script_copy.stat().st_mode | stat.S_IXUSR)

    (scripts_dir / "rekordbox_manager.spec").write_text("# stub spec\n", encoding="utf-8")
    (project_dir / "pyproject.toml").write_text(
        '[project]\nname = "rekordbox-collection-manager"\nversion = "0.24.4"\n',
        encoding="utf-8",
    )
    (assets_dir / "icon.icns").write_bytes(b"icns")

    # Stub uv: creates the expected .app bundle skeleton and optional framework library
    _write_executable(
        bin_dir / "uv",
        """#!/usr/bin/env bash
set -euo pipefail
echo "uv $*" >> "$STUB_LOG"
app_dir="$PWD/dist/Rekordbox Collection Manager.app"
mkdir -p "$app_dir/Contents/MacOS"
printf '#!/bin/sh\\n' > "$app_dir/Contents/MacOS/Rekordbox Collection Manager"
chmod +x "$app_dir/Contents/MacOS/Rekordbox Collection Manager"
if [ -n "${STUB_FRAMEWORK_LIB:-}" ]; then
    mkdir -p "$app_dir/Contents/Frameworks"
    printf 'stub' > "$app_dir/Contents/Frameworks/${STUB_FRAMEWORK_LIB}"
fi
""",
    )

    # Stub codesign: logs invocation and obeys STUB_CODESIGN_FAIL_MODE
    _write_executable(
        bin_dir / "codesign",
        """#!/usr/bin/env bash
set -euo pipefail
echo "codesign $*" >> "$STUB_LOG"
mode="${STUB_CODESIGN_FAIL_MODE:-none}"
has_force=false
has_verify=false
for arg in "$@"; do
    case "$arg" in
        --force) has_force=true ;;
        --verify) has_verify=true ;;
    esac
done
if [ "$mode" = "force" ] && [ "$has_force" = true ]; then
    echo "codesign: simulated signing failure" >&2
    exit 1
fi
if [ "$mode" = "verify" ] && [ "$has_verify" = true ]; then
    echo "codesign: simulated verification failure" >&2
    exit 1
fi
exit 0
""",
    )

    # Stub otool: handles -D and -L for main binary and framework libs
    _write_executable(
        bin_dir / "otool",
        """#!/usr/bin/env bash
set -euo pipefail
echo "otool $*" >> "$STUB_LOG"
flag="$1"
target="$2"

if [ "$flag" = "-D" ]; then
    echo "${target}:"
    if [ -n "${STUB_DYLIB_SELF_ID:-}" ] && [[ "$target" == *.dylib || "$target" == *.so ]]; then
        echo "${STUB_DYLIB_SELF_ID}"
    fi
    exit 0
fi

if [ "$flag" = "-L" ]; then
    echo "${target}:"
    if [[ "$target" == */Contents/MacOS/* ]]; then
        if [ -n "${STUB_MAIN_OTOOL_DEPS:-}" ]; then
            printf '%s\\n' "$STUB_MAIN_OTOOL_DEPS"
        else
            printf '\\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1351.0.0)\\n'
            printf '\\t/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation (compatibility version 150.0.0, current version 3000.0.0)\\n'
        fi
    else
        if [ -n "${STUB_DYLIB_SELF_ID:-}" ]; then
            printf '\\t%s (compatibility version 0.0.0, current version 0.0.0)\\n' "$STUB_DYLIB_SELF_ID"
        fi
        if [ -n "${STUB_FRAMEWORK_OTOOL_DEPS:-}" ]; then
            printf '%s\\n' "$STUB_FRAMEWORK_OTOOL_DEPS"
        else
            printf '\\t@rpath/Python.framework/Versions/3.13/Python (compatibility version 3.13.0, current version 3.13.0)\\n'
            printf '\\t@loader_path/libother.dylib (compatibility version 0.0.0, current version 0.0.0)\\n'
            printf '\\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1351.0.0)\\n'
        fi
    fi
    exit 0
fi

echo "unexpected otool flag: $flag" >&2
exit 2
""",
    )

    # Stub ditto: creates empty zip file when --package is used
    _write_executable(
        bin_dir / "ditto",
        """#!/usr/bin/env bash
set -euo pipefail
echo "ditto $*" >> "$STUB_LOG"
dest="${@: -1}"
: > "$dest"
""",
    )

    def _run(args: list[str] | None = None, extra_env: dict[str, str] | None = None):
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
        env["STUB_LOG"] = str(log_file)
        if extra_env:
            env.update(extra_env)
        res = subprocess.run(
            ["bash", str(script_copy)] + (args or []),
            cwd=project_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        calls = log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []
        return res, calls

    return project_dir, _run


def test_codesign_failure_aborts_build(isolated_build_env):
    _, run_build = isolated_build_env
    res, _ = run_build(extra_env={"STUB_CODESIGN_FAIL_MODE": "force"})
    assert res.returncode != 0


def test_codesign_verify_failure_aborts_build(isolated_build_env):
    _, run_build = isolated_build_env
    res, calls = run_build(extra_env={"STUB_CODESIGN_FAIL_MODE": "verify"})
    assert res.returncode != 0
    assert any("--verify" in c for c in calls)


def test_otool_leak_in_main_binary_aborts_build(isolated_build_env):
    _, run_build = isolated_build_env
    leaked_dep = "\t/Users/dev/project/.venv/lib/libpython3.13.dylib (compatibility version 3.13.0, current version 3.13.0)"
    res, _ = run_build(extra_env={"STUB_MAIN_OTOOL_DEPS": leaked_dep})
    assert res.returncode != 0
    assert "/Users/dev/project/.venv/lib/libpython3.13.dylib" in res.stderr


def test_otool_leak_in_framework_dylib_aborts_build(isolated_build_env):
    _, run_build = isolated_build_env
    leaked_dep = "\t/opt/homebrew/opt/sqlcipher/lib/libsqlcipher.0.dylib (compatibility version 0.0.0, current version 0.0.0)"
    res, _ = run_build(
        extra_env={
            "STUB_FRAMEWORK_LIB": "libsqlcipher.dylib",
            "STUB_FRAMEWORK_OTOOL_DEPS": leaked_dep,
        }
    )
    assert res.returncode != 0
    assert "/opt/homebrew/opt/sqlcipher/lib/libsqlcipher.0.dylib" in res.stderr


def test_valid_bundle_passes_codesign_and_otool_checks(isolated_build_env):
    project_dir, run_build = isolated_build_env
    # Self-ID uses /Users/... to verify otool -D self-ID filtering prevents false positives
    self_id = f"{project_dir}/build/libsample.dylib"
    res, calls = run_build(
        extra_env={
            "STUB_FRAMEWORK_LIB": "libsample.dylib",
            "STUB_DYLIB_SELF_ID": self_id,
        }
    )
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert any(c.startswith("codesign --force --deep -s - ") for c in calls)
    assert any(c.startswith("codesign --verify --deep --strict ") for c in calls)
    assert any(c.startswith("otool -L ") and "Contents/MacOS/Rekordbox Collection Manager" in c for c in calls)
    assert any(c.startswith("otool -L ") and "Contents/Frameworks/libsample.dylib" in c for c in calls)

#!/usr/bin/env python3
"""
Desktop Version Management CLI for Rekordbox Collection Manager.

Manages Semantic Versioning in pyproject.toml, synchronizes uv.lock,
and automates git commits and release tagging.
"""

import argparse
import datetime
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

# Paths
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"
UV_LOCK_PATH = PROJECT_ROOT / "uv.lock"
CHANGELOG_PATH = PROJECT_ROOT / "CHANGELOG.md"
BUILD_SCRIPT_PATH = SCRIPT_DIR / "build_app.sh"
DIST_DIR = PROJECT_ROOT / "dist"

try:
    from scripts.changelog import (
        CommitInfo,
        get_commits_for_range,
        get_desktop_tags,
        is_ios_commit,
        is_noise_commit,
        rotate_changelog,
        run_git,
    )
except ImportError:
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from scripts.changelog import (
        CommitInfo,
        get_commits_for_range,
        get_desktop_tags,
        is_ios_commit,
        is_noise_commit,
        rotate_changelog,
        run_git,
    )


REQUIRED_TOOLS = ("uv", "clang", "ditto", "gh")


def check_required_tools(tools: tuple[str, ...] = REQUIRED_TOOLS) -> list[str]:
    """Verify presence of required CLI tools and gh auth status. Returns list of error messages."""
    errors: list[str] = []
    for tool in tools:
        if not shutil.which(tool):
            errors.append(f"Missing required tool: '{tool}' was not found in PATH.")

    if shutil.which("gh"):
        try:
            res = subprocess.run(
                ["gh", "auth", "status"],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                err_detail = (res.stderr or res.stdout).strip()
                errors.append(f"GitHub CLI ('gh') is not authenticated: {err_detail}")
        except Exception as e:
            errors.append(f"Failed to check GitHub CLI auth status: {e}")
    return errors


def check_git_clean(cwd: Path = PROJECT_ROOT) -> list[str]:
    """Verify that working tree has no uncommitted changes or untracked files."""
    try:
        status = run_git(["status", "--porcelain"], cwd=cwd)
        if status:
            return ["Git working tree is dirty. Please commit or stash changes before releasing."]
        return []
    except Exception as e:
        return [f"Failed to check git working tree status: {e}"]


def check_git_branch(
    expected_branch: str = "main",
    check_remote: bool = True,
    cwd: Path = PROJECT_ROOT,
) -> list[str]:
    """Verify that current branch is expected_branch and is in sync with origin."""
    errors: list[str] = []
    try:
        curr_branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)
        if curr_branch != expected_branch:
            errors.append(
                f"Current branch is '{curr_branch}', but releases must be cut from '{expected_branch}'."
            )
            return errors
    except Exception as e:
        return [f"Failed to determine current git branch: {e}"]

    if check_remote:
        try:
            run_git(["fetch", "origin", expected_branch], cwd=cwd)
            local_sha = run_git(["rev-parse", "HEAD"], cwd=cwd)
            remote_sha = run_git(["rev-parse", f"origin/{expected_branch}"], cwd=cwd)
            if local_sha != remote_sha:
                counts = run_git(["rev-list", "--left-right", "--count", f"HEAD...origin/{expected_branch}"], cwd=cwd)
                ahead, behind = counts.split()
                errors.append(
                    f"Local branch '{expected_branch}' is not in sync with origin/{expected_branch} "
                    f"({ahead} ahead, {behind} behind)."
                )
        except Exception as e:
            errors.append(f"Failed to verify upstream sync with origin/{expected_branch}: {e}")

    return errors


def check_tag_collision(
    version: str,
    check_remote: bool = True,
    cwd: Path = PROJECT_ROOT,
) -> list[str]:
    """Verify that tag v<version> does not exist locally or on remote origin."""
    errors: list[str] = []
    tag_name = f"v{version.lstrip('v')}"
    try:
        local_tags = run_git(["tag", "-l", tag_name], cwd=cwd)
        if local_tags:
            errors.append(f"Local tag '{tag_name}' already exists.")
    except Exception as e:
        errors.append(f"Failed to check local git tags: {e}")

    if check_remote:
        try:
            remote_tag_output = run_git(["ls-remote", "--tags", "origin", f"refs/tags/{tag_name}"], cwd=cwd)
            if remote_tag_output:
                errors.append(f"Remote tag '{tag_name}' already exists on origin.")
        except Exception as e:
            errors.append(f"Failed to check remote tags on origin: {e}")

    return errors


def check_unreleased_notes(changelog_path: Path = CHANGELOG_PATH) -> list[str]:
    """Verify that CHANGELOG.md exists and has non-empty ## [Unreleased] notes."""
    if not changelog_path.exists():
        return [f"Changelog file not found at {changelog_path}"]
    notes = extract_unreleased_notes(changelog_path=changelog_path)
    if not notes:
        return [
            f"The '## [Unreleased]' section in {changelog_path.name} is empty. "
            f"Please document release changes under '## [Unreleased]' before releasing."
        ]
    return []


def check_preflight_conditions(
    version: str,
    expected_branch: str = "main",
    check_remote: bool = True,
    cwd: Path = PROJECT_ROOT,
    changelog_path: Path = CHANGELOG_PATH,
) -> list[str]:
    """Run all pre-flight release checks and return consolidated list of errors."""
    errors: list[str] = []
    errors.extend(check_required_tools())
    errors.extend(check_git_clean(cwd=cwd))
    errors.extend(check_git_branch(expected_branch=expected_branch, check_remote=check_remote, cwd=cwd))
    errors.extend(check_tag_collision(version=version, check_remote=check_remote, cwd=cwd))
    errors.extend(check_unreleased_notes(changelog_path=changelog_path))
    return errors


def get_git_checkpoint(cwd: Path = PROJECT_ROOT) -> str:
    """Get current git commit SHA to serve as a rollback checkpoint."""
    return run_git(["rev-parse", "HEAD"], cwd=cwd)


def rollback_to_checkpoint(
    checkpoint_sha: str,
    tag_name: str | None = None,
    cwd: Path = PROJECT_ROOT,
) -> None:
    """
    Roll back working tree and project files to checkpoint_sha.
    Deletes local tag if it was created.
    """
    try:
        # Revert unstaged changes to tracked files
        subprocess.run(["git", "checkout", "--", "."], cwd=cwd, check=True, capture_output=True)
        # In case a commit was created after checkpoint_sha:
        current_sha = run_git(["rev-parse", "HEAD"], cwd=cwd)
        if current_sha != checkpoint_sha:
            subprocess.run(["git", "reset", "--hard", checkpoint_sha], cwd=cwd, check=True, capture_output=True)
        # Delete local tag if created
        if tag_name:
            tags = run_git(["tag", "-l", tag_name], cwd=cwd)
            if tags:
                subprocess.run(["git", "tag", "-d", tag_name], cwd=cwd, check=True, capture_output=True)
    except Exception as e:
        print(f"⚠️  Warning: Failed during rollback to checkpoint {checkpoint_sha}: {e}", file=sys.stderr)


class BuildArtifactInfo(NamedTuple):
    app_path: Path
    zip_path: Path
    zip_size: str
    sha256: str


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_expected_zip_path(version: str, dist_dir: Path = DIST_DIR) -> Path:
    """Return expected release zip path for a given version."""
    clean_ver = version.lstrip("v")
    return dist_dir / f"Rekordbox-Collection-Manager-v{clean_ver}-macOS-arm64.zip"


def build_and_package_app(
    version: str,
    cwd: Path = PROJECT_ROOT,
    build_script: Path = BUILD_SCRIPT_PATH,
    dist_dir: Path = DIST_DIR,
    dry_run: bool = False,
) -> BuildArtifactInfo:
    """
    Execute scripts/build_app.sh --package to compile standalone .app and create .zip archive.
    Returns BuildArtifactInfo with paths, human-readable size, and sha256 checksum.
    """
    expected_zip = get_expected_zip_path(version, dist_dir=dist_dir)
    app_path = dist_dir / "Rekordbox Collection Manager.app"

    if dry_run:
        return BuildArtifactInfo(
            app_path=app_path,
            zip_path=expected_zip,
            zip_size="[dry-run]",
            sha256="[dry-run-sha256]",
        )

    if not build_script.exists():
        raise FileNotFoundError(f"Build script not found at {build_script}")

    # Clean old/stale archive if present
    if expected_zip.exists():
        expected_zip.unlink()

    print("🔨 Compiling standalone macOS bundle & packaging release zip...")
    env = os.environ.copy()
    env["APP_VERSION"] = version.lstrip("v")
    res = subprocess.run(
        ["bash", str(build_script), "--package"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"Build and packaging script failed with code {res.returncode}:\n{res.stderr.strip() or res.stdout.strip()}"
        )

    if not expected_zip.exists():
        raise FileNotFoundError(
            f"Expected release archive was not found at {expected_zip} after build."
        )

    size_bytes = expected_zip.stat().st_size
    size_mb = size_bytes / (1024 * 1024)
    zip_size_str = f"{size_mb:.1f} MB"
    checksum = compute_sha256(expected_zip)

    print(f"📦 Successfully packaged release archive: {expected_zip.name} ({zip_size_str})")
    print(f"🔑 SHA-256: {checksum}")

    return BuildArtifactInfo(
        app_path=app_path,
        zip_path=expected_zip,
        zip_size=zip_size_str,
        sha256=checksum,
    )


def extract_unreleased_notes(changelog_path: Path = CHANGELOG_PATH) -> str:
    """Extract body text under ## [Unreleased] from CHANGELOG.md if present."""
    if not changelog_path.exists():
        return ""
    text = changelog_path.read_text(encoding="utf-8")
    unreleased_pattern = re.compile(
        r"## \[Unreleased\][^\n]*\n(?P<body>.*?)(?=\n## \[\d|\n\[Unreleased\]:|\Z)",
        re.DOTALL,
    )
    match = unreleased_pattern.search(text)
    if match:
        return match.group("body").strip()
    return ""


def extract_release_notes(version: str, changelog_path: Path = CHANGELOG_PATH) -> str:
    """Extract release notes for version from CHANGELOG.md."""
    if not changelog_path.exists():
        return ""
    clean_ver = version.lstrip("v")
    text = changelog_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"## \[{re.escape(clean_ver)}\][^\n]*\n(?P<body>.*?)(?=\n## \[\d|\n\[|\Z)",
        re.DOTALL,
    )
    match = pattern.search(text)
    if match:
        return match.group("body").strip()
    return ""


def sync_changelog_for_release(
    version: str,
    date_str: str | None = None,
    cwd: Path = PROJECT_ROOT,
    changelog_path: Path = CHANGELOG_PATH,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """
    Ensure [Unreleased] is populated in CHANGELOG.md, rotate CHANGELOG.md for new_version,
    and return (updated_bool, release_notes_markdown).
    """
    clean_ver = version.lstrip("v")
    if date_str is None:
        date_str = datetime.date.today().isoformat()

    unreleased_notes = extract_unreleased_notes(changelog_path=changelog_path)
    if not unreleased_notes:
        raise ValueError(
            f"The '## [Unreleased]' section in {changelog_path.name} is empty. "
            f"Please document release changes under '## [Unreleased]' before releasing."
        )

    # Rotate CHANGELOG.md
    updated = rotate_changelog(
        new_version=clean_ver,
        date_str=date_str,
        cwd=cwd,
        changelog_path=changelog_path,
        dry_run=dry_run,
    )

    release_notes = extract_release_notes(clean_ver, changelog_path=changelog_path)
    if not release_notes and dry_run:
        release_notes = unreleased_notes

    return updated, release_notes


def get_current_version(content: str) -> str:
    """Extract version from pyproject.toml content."""
    match = re.search(r'^version\s*=\s*["\']([^"\']+)["\']', content, re.MULTILINE)
    if not match:
        raise ValueError("Could not find 'version = ...' in pyproject.toml")
    return match.group(1).strip()


def validate_semver(version_str: str) -> tuple[int, int, int]:
    """Validate and parse semantic version string (MAJOR.MINOR.PATCH)."""
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)$", version_str.strip())
    if not match:
        raise ValueError(
            f"Invalid SemVer string '{version_str}'. Expected format: MAJOR.MINOR.PATCH (e.g., 0.9.0 or 1.0.0)."
        )
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def bump_semver(current: str, bump_type: str) -> str:
    """Bump major, minor, or patch component of current SemVer string."""
    major, minor, patch = validate_semver(current)
    if bump_type == "major":
        return f"{major + 1}.0.0"
    elif bump_type == "minor":
        return f"{major}.{minor + 1}.0"
    elif bump_type == "patch":
        return f"{major}.{minor}.{patch + 1}"
    else:
        raise ValueError(f"Unknown bump type: {bump_type}")


class BumpCalculation(NamedTuple):
    bump_type: str
    base_tag: str
    triggering_commits: list[CommitInfo]
    analyzed_count: int


def infer_bump_from_commits(current_version: str, cwd: Path = PROJECT_ROOT) -> BumpCalculation:
    """
    Infer SemVer bump type ('major', 'minor', 'patch') from desktop commits
    since the latest v* tag, filtering out noise and iOS-only commits.
    """
    curr_major, _, _ = validate_semver(current_version)
    tags = get_desktop_tags(cwd=cwd)
    if not tags:
        raise ValueError(
            "No desktop tags (v*) found in repository; cannot auto-calculate SemVer bump. "
            "Pass an explicit override (e.g., set X.Y.Z --release)."
        )

    base_tag = tags[-1]
    commit_range = f"{base_tag}..HEAD"
    raw_commits = get_commits_for_range(commit_range, cwd=cwd)
    desktop_commits = [
        c for c in raw_commits if not is_noise_commit(c) and not is_ios_commit(c)
    ]

    breaking_commits = [c for c in desktop_commits if c.is_breaking]
    if breaking_commits:
        bump_type = "minor" if curr_major == 0 else "major"
        return BumpCalculation(
            bump_type=bump_type,
            base_tag=base_tag,
            triggering_commits=breaking_commits,
            analyzed_count=len(desktop_commits),
        )

    feat_commits = [c for c in desktop_commits if c.commit_type == "feat"]
    if feat_commits:
        return BumpCalculation(
            bump_type="minor",
            base_tag=base_tag,
            triggering_commits=feat_commits,
            analyzed_count=len(desktop_commits),
        )

    patch_commits = [
        c for c in desktop_commits if c.commit_type in ("fix", "perf", "refactor")
    ]
    if patch_commits:
        return BumpCalculation(
            bump_type="patch",
            base_tag=base_tag,
            triggering_commits=patch_commits,
            analyzed_count=len(desktop_commits),
        )

    raise ValueError(
        f"No releasable desktop commits found in {commit_range} "
        f"(analyzed {len(desktop_commits)} non-iOS commit(s)). "
        "Pass an explicit override (e.g., patch --release) to force a release."
    )


def _format_auto_bump_lines(bump_calc: BumpCalculation, indent: str = "   ") -> list[str]:
    """Format human-readable lines describing inferred SemVer bump and triggering commits."""
    lines = [
        f"{indent}• Auto-Bump: {bump_calc.bump_type} (from {bump_calc.base_tag}..HEAD) — "
        f"{bump_calc.analyzed_count} desktop commit(s) analyzed",
        f"{indent}• Triggering commits:",
    ]
    for commit in bump_calc.triggering_commits:
        lines.append(f"{indent}    - {commit.message}")
    return lines


def update_pyproject(new_version: str, dry_run: bool = False) -> None:
    """Update version in pyproject.toml."""
    content = PYPROJECT_PATH.read_text(encoding="utf-8")

    new_content, count = re.subn(
        r'^(version\s*=\s*["\'])[^"\']+(["\'])',
        rf"\g<1>{new_version}\g<2>",
        content,
        count=1,
        flags=re.MULTILINE,
    )

    if count == 0:
        raise ValueError("Failed to replace version in pyproject.toml")

    if dry_run:
        print("[dry-run] Changes were not written to pyproject.toml.")
        return

    tmp_path = PYPROJECT_PATH.with_suffix(".tmp")
    tmp_path.write_text(new_content, encoding="utf-8")
    tmp_path.replace(PYPROJECT_PATH)


def update_uv_lock(dry_run: bool = False) -> bool:
    """Update uv.lock if uv is installed. Returns True if uv.lock was updated."""
    if dry_run:
        print("[dry-run] uv.lock was not updated.")
        return False

    uv_bin = shutil.which("uv")
    if not uv_bin:
        print("⚠️  Warning: 'uv' executable not found; skipping uv.lock synchronization.")
        return False

    try:
        subprocess.run([uv_bin, "lock"], cwd=PROJECT_ROOT, check=True, capture_output=True)
        print("🔒 Synchronized uv.lock.")
        return True
    except subprocess.CalledProcessError as e:
        print(f"⚠️  Warning: 'uv lock' failed ({e}); uv.lock might be out of date.", file=sys.stderr)
        return False


def git_commit_and_tag(
    new_version: str,
    create_tag: bool,
    uv_lock_updated: bool,
    changelog_updated: bool = False,
) -> None:
    """Commit changes to git and optionally create an annotated tag."""
    commit_msg = f"chore(desktop): bump version to {new_version}"
    try:
        files_to_add = [str(PYPROJECT_PATH)]
        if uv_lock_updated and UV_LOCK_PATH.exists():
            files_to_add.append(str(UV_LOCK_PATH))
        if changelog_updated and CHANGELOG_PATH.exists():
            files_to_add.append(str(CHANGELOG_PATH))

        subprocess.run(
            ["git", "add"] + files_to_add,
            cwd=PROJECT_ROOT,
            check=True,
        )
        subprocess.run(
            ["git", "commit", "-m", commit_msg],
            cwd=PROJECT_ROOT,
            check=True,
        )
        print(f"📦 Committed: '{commit_msg}'")

        if create_tag:
            tag_name = f"v{new_version}"
            subprocess.run(
                ["git", "tag", "-a", tag_name, "-m", f"Rekordbox Collection Manager v{new_version}"],
                cwd=PROJECT_ROOT,
                check=True,
            )
            print(f"🏷️  Tagged: {tag_name}")
    except subprocess.CalledProcessError as e:
        print(f"❌ Git command failed: {e}", file=sys.stderr)
        raise RuntimeError(f"Git command failed: {e}") from e


def publish_git_push(version: str, cwd: Path = PROJECT_ROOT) -> None:
    """Push main branch and annotated version tag to origin atomically."""
    tag_name = f"v{version.lstrip('v')}"
    print(f"🚀 Pushing main branch and tag {tag_name} to origin...")
    run_git(["push", "origin", "main", tag_name], cwd=cwd)


def publish_github_release(
    version: str,
    zip_path: Path,
    release_notes: str,
    draft: bool = False,
    dist_dir: Path = DIST_DIR,
    cwd: Path = PROJECT_ROOT,
) -> str:
    """Publish GitHub release with standalone zip asset attached via gh CLI."""
    tag_name = f"v{version.lstrip('v')}"
    dist_dir.mkdir(parents=True, exist_ok=True)
    notes_file = dist_dir / f"RELEASE_NOTES_{tag_name}.md"
    notes_file.write_text(release_notes, encoding="utf-8")

    cmd = [
        "gh",
        "release",
        "create",
        tag_name,
        str(zip_path),
        "--title",
        f"Rekordbox Collection Manager {tag_name}",
        "--notes-file",
        str(notes_file),
    ]
    if draft:
        cmd.append("--draft")

    print(f"📢 Publishing GitHub release {tag_name}...")
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        err_msg = res.stderr.strip() or res.stdout.strip()
        print(f"\n❌ Error: Failed to publish GitHub release ({err_msg}).", file=sys.stderr)
        print("⚠️  Git commit and tag were already pushed to origin.", file=sys.stderr)
        print("   To retry publishing the GitHub release without rebuilding, run:", file=sys.stderr)
        print(f"   {' '.join(cmd)}\n", file=sys.stderr)
        raise RuntimeError(f"GitHub release creation failed: {err_msg}")

    release_url = res.stdout.strip()
    return release_url


def cleanup_release_artifacts(
    dist_dir: Path = DIST_DIR,
    zip_path: Path | None = None,
) -> list[Path]:
    """Clean up release zip archives and release notes markdown files from dist/, preserving the .app bundle."""
    removed: list[Path] = []
    if not dist_dir.exists():
        return removed

    # 1. Clean release notes markdown files
    for md_file in dist_dir.glob("RELEASE_NOTES_*.md"):
        try:
            md_file.unlink()
            removed.append(md_file)
        except Exception as e:
            print(f"⚠️  Warning: Could not remove temporary notes file {md_file.name}: {e}", file=sys.stderr)

    # 2. Clean zip archive(s)
    if zip_path and zip_path.exists():
        try:
            zip_path.unlink()
            removed.append(zip_path)
        except Exception as e:
            print(f"⚠️  Warning: Could not remove release archive {zip_path.name}: {e}", file=sys.stderr)
    else:
        for z in dist_dir.glob("*.zip"):
            try:
                z.unlink()
                removed.append(z)
            except Exception as e:
                print(f"⚠️  Warning: Could not remove archive {z.name}: {e}", file=sys.stderr)

    if removed:
        print(f"🧹 Cleaned up {len(removed)} temporary release artifact(s) from dist/ (preserved .app bundle).")

    return removed


def confirm_release_prompt(summary: str) -> bool:
    """Prompt user interactively to confirm release publishing."""
    print(summary)
    try:
        reply = input("\nProceed with git push and publishing GitHub release? [Y/n]: ").strip().lower()
        if reply in ("", "y", "yes"):
            return True
        return False
    except (KeyboardInterrupt, EOFError):
        print()
        return False


def run_release_pipeline(
    action: str | None = None,
    target_version: str | None = None,
    yes: bool = False,
    draft: bool = False,
    dry_run: bool = False,
    cwd: Path = PROJECT_ROOT,
    pyproject_path: Path = PYPROJECT_PATH,
    changelog_path: Path = CHANGELOG_PATH,
    dist_dir: Path = DIST_DIR,
    build_script: Path = BUILD_SCRIPT_PATH,
) -> None:
    """
    Execute the 7-step safe desktop release pipeline.
    """
    if action not in (None, "auto", "patch", "minor", "major", "set"):
        raise ValueError(
            f"Action must be one of 'patch', 'minor', 'major', 'set', or omitted for auto-calculation when using --release (got '{action}')."
        )

    if not pyproject_path.exists():
        raise FileNotFoundError(f"Cannot find pyproject.toml at {pyproject_path}")

    content = pyproject_path.read_text(encoding="utf-8")
    curr_version = get_current_version(content)

    bump_calc: BumpCalculation | None = None
    if action in (None, "auto"):
        bump_calc = infer_bump_from_commits(curr_version, cwd=cwd)
        new_version = bump_semver(curr_version, bump_calc.bump_type)
    elif action in ("patch", "minor", "major"):
        new_version = bump_semver(curr_version, action)
    else:  # set
        if not target_version:
            raise ValueError("Must specify a version string when using 'set' (e.g., set 1.0.0)")
        validate_semver(target_version)
        new_version = target_version

    print("🚀 Rekordbox Collection Manager Desktop Release Automation:")
    if bump_calc is not None:
        print(
            f"   Version: {curr_version} -> {new_version} "
            f"(auto: {bump_calc.bump_type} from {bump_calc.base_tag}..HEAD)"
        )
        for line in _format_auto_bump_lines(bump_calc):
            print(line)
    else:
        print(f"   Version: {curr_version} -> {new_version}")

    # Step 1: Pre-flight Verification
    print("🔍 Running pre-flight verification...")
    errors = check_preflight_conditions(
        new_version,
        expected_branch="main",
        check_remote=not dry_run,
        cwd=cwd,
        changelog_path=changelog_path,
    )
    if errors:
        print("❌ Pre-flight checks failed:", file=sys.stderr)
        for err in errors:
            print(f"   • {err}", file=sys.stderr)
        sys.exit(1)
    print("✅ Pre-flight checks passed.")

    # Step 2: Build & Packaging
    if dry_run:
        artifact = build_and_package_app(
            new_version,
            cwd=cwd,
            build_script=build_script,
            dist_dir=dist_dir,
            dry_run=True,
        )
        _, release_notes = sync_changelog_for_release(
            new_version,
            cwd=cwd,
            changelog_path=changelog_path,
            dry_run=True,
        )

        print("\n--- [dry-run] Release Preview ---")
        print(f"Target Version: v{new_version}")
        if bump_calc is not None:
            print(f"Bump Source:    {bump_calc.bump_type} (from {bump_calc.base_tag}..HEAD)")
            for commit in bump_calc.triggering_commits:
                print(f"  - {commit.message}")
        print(f"Archive:        {artifact.zip_path.name} ({artifact.zip_size})")
        print(f"Checksum:       {artifact.sha256}")
        print(f"\n--- [dry-run] Release Notes Preview ---\n{release_notes}")
        print("---------------------------------------")
        print(f"[dry-run] Would commit 'chore(desktop): bump version to {new_version}'")
        print(f"[dry-run] Would create annotated tag 'v{new_version}'")
        print(f"[dry-run] Would push branch to origin main and tag to origin v{new_version}")
        gh_cmd = f"gh release create v{new_version} {artifact.zip_path} --title 'Rekordbox Collection Manager v{new_version}'"
        if draft:
            gh_cmd += " --draft"
        print(f"[dry-run] Would publish release via: {gh_cmd}")
        print("\n✅ Dry-run release simulation completed successfully. Zero changes were made.")
        return

    # Real execution
    checkpoint_sha = get_git_checkpoint(cwd=cwd)
    tag_name = f"v{new_version}"
    try:
        update_pyproject(new_version, dry_run=False)
        uv_lock_updated = update_uv_lock(dry_run=False)
        changelog_updated, release_notes = sync_changelog_for_release(
            new_version,
            cwd=cwd,
            changelog_path=changelog_path,
            dry_run=False,
        )

        artifact = build_and_package_app(
            new_version,
            cwd=cwd,
            build_script=build_script,
            dist_dir=dist_dir,
            dry_run=False,
        )

        auto_bump_block = ""
        if bump_calc is not None:
            auto_bump_block = "\n" + "\n".join(_format_auto_bump_lines(bump_calc))

        summary = (
            f"\n🚀 Ready to publish release:\n"
            f"   • Version:  {curr_version} -> {new_version}"
            f"{auto_bump_block}\n"
            f"   • Archive:  {artifact.zip_path.name} ({artifact.zip_size})\n"
            f"   • Checksum: {artifact.sha256}\n"
            f"\n--- Release Notes Preview ({new_version}) ---\n"
            f"{release_notes}\n"
            f"----------------------------------------------"
        )

        if not yes:
            if not sys.stdin.isatty():
                raise RuntimeError(
                    "Non-interactive environment detected without -y / --yes. Pass -y to publish unattended."
                )
            confirmed = confirm_release_prompt(summary)
            if not confirmed:
                print("\n❌ Release aborted by user. Rolling back local changes...")
                rollback_to_checkpoint(checkpoint_sha, cwd=cwd)
                print("✅ Working tree restored to clean state.")
                sys.exit(1)
        else:
            print(summary)

    except Exception as e:
        print(f"\n⚠️  Error occurred during release preparation ({e}). Rolling back local state...", file=sys.stderr)
        try:
            rollback_to_checkpoint(checkpoint_sha, cwd=cwd)
            print("✅ Local working tree restored to checkpoint.", file=sys.stderr)
        except Exception as rb_err:
            print(f"⚠️  Rollback attempt encountered error: {rb_err}", file=sys.stderr)
        raise

    # Step 6: Commit and Tag
    try:
        git_commit_and_tag(
            new_version,
            create_tag=True,
            uv_lock_updated=uv_lock_updated,
            changelog_updated=changelog_updated,
        )
    except Exception as e:
        print(f"\n❌ Error during git commit/tag: {e}. Rolling back working tree and tag...", file=sys.stderr)
        try:
            rollback_to_checkpoint(checkpoint_sha, tag_name=tag_name, cwd=cwd)
            print("✅ Working tree and tag rolled back.", file=sys.stderr)
        except Exception as rb_err:
            print(f"⚠️  Rollback attempt encountered error: {rb_err}", file=sys.stderr)
        raise

    # Step 7: Remote Publishing Zone (Never hard-reset local main here!)
    try:
        publish_git_push(new_version, cwd=cwd)
    except Exception as e:
        print(f"\n❌ Error during git push: {e}.", file=sys.stderr)
        print("⚠️  Local commit and tag were preserved. Origin push failed.", file=sys.stderr)
        print(f"   To retry push manually, run:\n   git push origin main {tag_name}", file=sys.stderr)
        raise

    try:
        release_url = publish_github_release(
            new_version,
            zip_path=artifact.zip_path,
            release_notes=release_notes,
            draft=draft,
            dist_dir=dist_dir,
            cwd=cwd,
        )
        print(f"\n🎉 Successfully published release v{new_version}!")
        if release_url:
            print(f"🔗 {release_url}")

        # Step 8: Post-release artifact cleanup (preserve .app bundle, remove .zip and release notes .md)
        cleanup_release_artifacts(dist_dir=dist_dir, zip_path=artifact.zip_path)
    except Exception as e:
        print(f"\n❌ Error during GitHub release: {e}.", file=sys.stderr)
        print("⚠️  Git commit and tag are already pushed to origin.", file=sys.stderr)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rekordbox Collection Manager Desktop Semantic Versioning Manager",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  %(prog)s                      # Show current desktop version
  %(prog)s patch                # Bump patch: 0.9.0 -> 0.9.1
  %(prog)s minor                # Bump minor: 0.9.0 -> 0.10.0
  %(prog)s major                # Bump major: 0.9.0 -> 1.0.0
  %(prog)s set 1.0.0            # Set specific SemVer
  %(prog)s patch --commit --tag # Bump patch, commit to git, and create tag vX.Y.Z
  %(prog)s patch --release      # Automated patch release with interactive confirmation
  %(prog)s minor --release -y   # Automated minor release without prompt (one-shot)
  %(prog)s minor --release --draft # Automated minor release staged as draft
  %(prog)s patch --release --dry-run # Preview release without touching files or network
""",
    )

    parser.add_argument(
        "action",
        nargs="?",
        default="current",
        choices=["current", "show", "patch", "minor", "major", "set"],
        help="Action to perform (default: current)",
    )
    parser.add_argument(
        "version",
        nargs="?",
        help="Target version when action is 'set' (e.g., 1.0.0)",
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help="Execute the 7-step automated desktop release pipeline",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Bypass confirmation prompt for unattended one-shot release",
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Create GitHub release in draft status instead of public",
    )
    parser.add_argument(
        "--commit",
        action="store_true",
        help="Automatically git commit the version bump (and uv.lock)",
    )
    parser.add_argument(
        "--tag",
        action="store_true",
        help="Automatically create an annotated git tag (e.g., v0.9.1)",
    )
    parser.add_argument(
        "--no-uv-lock",
        action="store_true",
        help="Skip synchronizing uv.lock",
    )
    parser.add_argument(
        "--no-changelog",
        action="store_true",
        help="Skip rotating CHANGELOG.md upon version bump",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying project files",
    )

    args = parser.parse_args()

    if args.release:
        run_release_pipeline(
            action=args.action,
            target_version=args.version,
            yes=args.yes,
            draft=args.draft,
            dry_run=args.dry_run,
        )
        return

    if not PYPROJECT_PATH.exists():
        print(f"❌ Error: Cannot find pyproject.toml at {PYPROJECT_PATH}", file=sys.stderr)
        sys.exit(1)

    content = PYPROJECT_PATH.read_text(encoding="utf-8")
    curr_version = get_current_version(content)

    if args.action in ("current", "show"):
        print(f"💻 Rekordbox Collection Manager Desktop:")
        print(f"   Version (SemVer): {curr_version}")
        return

    # Determine new version
    if args.action in ("patch", "minor", "major"):
        new_version = bump_semver(curr_version, args.action)
    elif args.action == "set":
        if not args.version:
            print("❌ Error: Must specify a version string when using 'set' (e.g., ./scripts/desktop_version.py set 1.0.0)", file=sys.stderr)
            sys.exit(1)
        validate_semver(args.version)
        new_version = args.version
    else:
        new_version = curr_version

    print("💻 Rekordbox Collection Manager Desktop Version Bump:")
    print(f"   Version: {curr_version} -> {new_version}")

    update_pyproject(new_version, dry_run=args.dry_run)

    uv_lock_updated = False
    if not args.dry_run and not args.no_uv_lock:
        uv_lock_updated = update_uv_lock(dry_run=args.dry_run)

    changelog_updated = False
    if not args.no_changelog and CHANGELOG_PATH.exists():
        try:
            changelog_updated, _ = sync_changelog_for_release(
                new_version,
                cwd=PROJECT_ROOT,
                changelog_path=CHANGELOG_PATH,
                dry_run=args.dry_run,
            )
        except Exception as e:
            print(f"⚠️  Warning: Failed to rotate CHANGELOG.md: {e}", file=sys.stderr)

    if not args.dry_run:
        print("✅ pyproject.toml updated successfully.")
        if args.commit or args.tag:
            git_commit_and_tag(
                new_version,
                create_tag=args.tag,
                uv_lock_updated=uv_lock_updated,
                changelog_updated=changelog_updated,
            )


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:
        print(f"❌ Unexpected error: {e}", file=sys.stderr)
        sys.exit(1)

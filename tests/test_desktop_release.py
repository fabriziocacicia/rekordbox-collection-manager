"""
Unit tests for Desktop Release Automation suite (scripts/desktop_version.py).
Focuses on pre-flight verification, git checkpointing, and rollback mechanics.
"""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.changelog import parse_commit_line
from scripts.desktop_version import (
    REQUIRED_TOOLS,
    BuildArtifactInfo,
    BumpCalculation,
    build_and_package_app,
    check_git_branch,
    check_git_clean,
    check_preflight_conditions,
    check_required_tools,
    check_tag_collision,
    check_unreleased_notes,
    cleanup_release_artifacts,
    compute_sha256,
    confirm_release_prompt,
    extract_release_notes,
    extract_unreleased_notes,
    get_expected_zip_path,
    get_git_checkpoint,
    infer_bump_from_commits,
    main,
    publish_git_push,
    publish_github_release,
    rollback_to_checkpoint,
    run_git,
    run_release_pipeline,
    sync_changelog_for_release,
)


def test_run_git_success():
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(stdout="commit-sha-123\n", returncode=0)
        output = run_git(["rev-parse", "HEAD"])
        assert output == "commit-sha-123"
        mock_run.assert_called_once()


def test_run_git_failure():
    with patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, ["git"], stderr="fatal: error")):
        with pytest.raises(RuntimeError) as exc_info:
            run_git(["status"])
        assert "Git command failed" in str(exc_info.value)


def test_check_required_tools_all_present():
    with patch("shutil.which", return_value="/usr/bin/tool"), \
         patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="Logged in to github.com")
        errors = check_required_tools()
        assert errors == []


def test_check_required_tools_missing_tool():
    def mock_which(tool):
        if tool == "ditto":
            return None
        return f"/usr/bin/{tool}"

    with patch("shutil.which", side_effect=mock_which), \
         patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="Logged in")
        errors = check_required_tools()
        assert len(errors) == 1
        assert "ditto" in errors[0]


def test_check_required_tools_gh_unauthenticated():
    with patch("shutil.which", return_value="/usr/bin/tool"), \
         patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stderr="You are not logged into any GitHub hosts.")
        errors = check_required_tools()
        assert len(errors) == 1
        assert "GitHub CLI ('gh') is not authenticated" in errors[0]


def test_check_git_clean_clean():
    with patch("scripts.desktop_version.run_git", return_value=""):
        errors = check_git_clean()
        assert errors == []


def test_check_git_clean_dirty():
    with patch("scripts.desktop_version.run_git", return_value=" M pyproject.toml"):
        errors = check_git_clean()
        assert len(errors) == 1
        assert "working tree is dirty" in errors[0]


def test_check_git_branch_valid():
    def mock_run_git(cmd, cwd=None):
        if cmd == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return "main"
        if cmd == ["fetch", "origin", "main"]:
            return ""
        if cmd == ["rev-parse", "HEAD"]:
            return "sha123"
        if cmd == ["rev-parse", "origin/main"]:
            return "sha123"
        return ""

    with patch("scripts.desktop_version.run_git", side_effect=mock_run_git):
        errors = check_git_branch(expected_branch="main", check_remote=True)
        assert errors == []


def test_check_git_branch_wrong_branch():
    with patch("scripts.desktop_version.run_git", return_value="feature/test"):
        errors = check_git_branch(expected_branch="main", check_remote=True)
        assert len(errors) == 1
        assert "releases must be cut from 'main'" in errors[0]


def test_check_git_branch_diverged():
    def mock_run_git(cmd, cwd=None):
        if cmd == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return "main"
        if cmd == ["fetch", "origin", "main"]:
            return ""
        if cmd == ["rev-parse", "HEAD"]:
            return "sha_local"
        if cmd == ["rev-parse", "origin/main"]:
            return "sha_remote"
        if cmd == ["rev-list", "--left-right", "--count", "HEAD...origin/main"]:
            return "1\t2"
        return ""

    with patch("scripts.desktop_version.run_git", side_effect=mock_run_git):
        errors = check_git_branch(expected_branch="main", check_remote=True)
        assert len(errors) == 1
        assert "1 ahead, 2 behind" in errors[0]


def test_check_tag_collision_none():
    def mock_run_git(cmd, cwd=None):
        if cmd == ["tag", "-l", "v0.21.0"]:
            return ""
        if cmd == ["ls-remote", "--tags", "origin", "refs/tags/v0.21.0"]:
            return ""
        return ""

    with patch("scripts.desktop_version.run_git", side_effect=mock_run_git):
        errors = check_tag_collision("0.21.0", check_remote=True)
        assert errors == []


def test_check_tag_collision_local():
    def mock_run_git(cmd, cwd=None):
        if cmd == ["tag", "-l", "v0.21.0"]:
            return "v0.21.0"
        if cmd == ["ls-remote", "--tags", "origin", "refs/tags/v0.21.0"]:
            return ""
        return ""

    with patch("scripts.desktop_version.run_git", side_effect=mock_run_git):
        errors = check_tag_collision("0.21.0", check_remote=True)
        assert len(errors) == 1
        assert "Local tag 'v0.21.0' already exists" in errors[0]


def test_check_tag_collision_remote():
    def mock_run_git(cmd, cwd=None):
        if cmd == ["tag", "-l", "v0.21.0"]:
            return ""
        if cmd == ["ls-remote", "--tags", "origin", "refs/tags/v0.21.0"]:
            return "abc1234\trefs/tags/v0.21.0"
        return ""

    with patch("scripts.desktop_version.run_git", side_effect=mock_run_git):
        errors = check_tag_collision("0.21.0", check_remote=True)
        assert len(errors) == 1
        assert "Remote tag 'v0.21.0' already exists on origin" in errors[0]


def test_check_preflight_conditions_all_clean():
    with patch("scripts.desktop_version.check_required_tools", return_value=[]), \
         patch("scripts.desktop_version.check_git_clean", return_value=[]), \
         patch("scripts.desktop_version.check_git_branch", return_value=[]), \
         patch("scripts.desktop_version.check_tag_collision", return_value=[]), \
         patch("scripts.desktop_version.check_unreleased_notes", return_value=[]):
        errors = check_preflight_conditions("0.21.0")
        assert errors == []


def test_check_preflight_conditions_accumulates_errors():
    with patch("scripts.desktop_version.check_required_tools", return_value=["tool error"]), \
         patch("scripts.desktop_version.check_git_clean", return_value=["dirty error"]), \
         patch("scripts.desktop_version.check_git_branch", return_value=["branch error"]), \
         patch("scripts.desktop_version.check_tag_collision", return_value=["tag collision error"]), \
         patch("scripts.desktop_version.check_unreleased_notes", return_value=["unreleased error"]):
        errors = check_preflight_conditions("0.21.0")
        assert len(errors) == 5
        assert errors == ["tool error", "dirty error", "branch error", "tag collision error", "unreleased error"]


def test_check_unreleased_notes_populated(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Feature note\n\n## [0.20.0]\n")
    assert check_unreleased_notes(changelog_path=changelog) == []


def test_check_unreleased_notes_empty(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n## [0.20.0]\n")
    errors = check_unreleased_notes(changelog_path=changelog)
    assert len(errors) == 1
    assert "is empty" in errors[0]


def test_check_unreleased_notes_missing_file(tmp_path):
    changelog = tmp_path / "NONEXISTENT.md"
    errors = check_unreleased_notes(changelog_path=changelog)
    assert len(errors) == 1
    assert "not found" in errors[0]


def test_get_git_checkpoint():
    with patch("scripts.desktop_version.run_git", return_value="initial_sha_123"):
        sha = get_git_checkpoint()
        assert sha == "initial_sha_123"


def test_rollback_to_checkpoint_resets_commit_and_tag():
    with patch("subprocess.run") as mock_sub_run, \
         patch("scripts.desktop_version.run_git") as mock_run_git:
        # Initial call checks current sha: "new_sha" vs "orig_sha"
        # Second call checks if tag exists: "v0.21.0"
        mock_run_git.side_effect = ["new_sha", "v0.21.0"]

        rollback_to_checkpoint("orig_sha", tag_name="v0.21.0")

        # 1. git checkout -- .
        # 2. git reset --hard orig_sha
        # 3. git tag -d v0.21.0
        assert mock_sub_run.call_count == 3
        calls = [c[0][0] for c in mock_sub_run.call_args_list]
        assert calls[0] == ["git", "checkout", "--", "."]
        assert calls[1] == ["git", "reset", "--hard", "orig_sha"]
        assert calls[2] == ["git", "tag", "-d", "v0.21.0"]


def test_compute_sha256(tmp_path):
    test_file = tmp_path / "sample.bin"
    test_file.write_bytes(b"hello rekordbox release")
    expected = "8b7bc9e0c9add1b89848c6394aa04616c3eee56a38cc7bc1313596f0c986bc0e"
    assert compute_sha256(test_file) == expected


def test_get_expected_zip_path():
    dist_dir = Path("/custom/dist")
    p1 = get_expected_zip_path("0.21.0", dist_dir=dist_dir)
    assert p1 == Path("/custom/dist/Rekordbox-Collection-Manager-v0.21.0-macOS-arm64.zip")

    p2 = get_expected_zip_path("v1.0.0", dist_dir=dist_dir)
    assert p2 == Path("/custom/dist/Rekordbox-Collection-Manager-v1.0.0-macOS-arm64.zip")


def test_build_and_package_app_dry_run():
    info = build_and_package_app("0.21.0", dry_run=True)
    assert info.zip_size == "[dry-run]"
    assert info.sha256 == "[dry-run-sha256]"
    assert info.zip_path.name == "Rekordbox-Collection-Manager-v0.21.0-macOS-arm64.zip"


def test_build_and_package_app_script_missing(tmp_path):
    non_existent = tmp_path / "non_existent.sh"
    with pytest.raises(FileNotFoundError, match="Build script not found"):
        build_and_package_app("0.21.0", build_script=non_existent)


def test_build_and_package_app_failure(tmp_path):
    fake_script = tmp_path / "build_app.sh"
    fake_script.write_text("#!/bin/sh\nexit 1\n")
    fake_script.chmod(0o755)

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stderr="Compilation error", stdout="")
        with pytest.raises(RuntimeError, match="Build and packaging script failed"):
            build_and_package_app("0.21.0", build_script=fake_script, dist_dir=tmp_path)


def test_build_and_package_app_zip_not_created(tmp_path):
    fake_script = tmp_path / "build_app.sh"
    fake_script.write_text("#!/bin/sh\nexit 0\n")
    fake_script.chmod(0o755)

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="Done")
        with pytest.raises(FileNotFoundError, match="Expected release archive was not found"):
            build_and_package_app("0.21.0", build_script=fake_script, dist_dir=tmp_path)


def test_build_and_package_app_success(tmp_path):
    fake_script = tmp_path / "build_app.sh"
    fake_script.write_text("#!/bin/sh\nexit 0\n")
    fake_script.chmod(0o755)

    expected_zip = tmp_path / "Rekordbox-Collection-Manager-v0.21.0-macOS-arm64.zip"
    expected_zip.write_bytes(b"stale archive content")

    def fake_build(cmd, **kwargs):
        assert not expected_zip.exists()
        expected_zip.write_bytes(b"dummy archive content")
        return MagicMock(returncode=0, stdout="Done")

    with patch("subprocess.run", side_effect=fake_build) as mock_run:
        info = build_and_package_app("0.21.0", build_script=fake_script, dist_dir=tmp_path)

        assert info.zip_path == expected_zip
        assert info.zip_size == "0.0 MB"
        assert len(info.sha256) == 64
        call_kwargs = mock_run.call_args[1]
        assert call_kwargs.get("env", {}).get("APP_VERSION") == "0.21.0"


def test_extract_unreleased_notes(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "### Maintenance\n\n"
        "- **app**: Bundle standalone app\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Some change\n\n"
        "[Unreleased]: https://example.com\n"
    )

    notes = extract_unreleased_notes(changelog)
    assert "### Maintenance" in notes
    assert "- **app**: Bundle standalone app" in notes

    empty_changelog = tmp_path / "EMPTY_CHANGELOG.md"
    empty_changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Some change\n"
    )
    assert extract_unreleased_notes(empty_changelog) == ""


def test_extract_release_notes(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [0.21.0] - 2026-11-20\n\n"
        "### Added\n\n"
        "- **filters**: NOT exclusion mode\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "### Fixed\n\n"
        "- Old fix\n\n"
        "[Unreleased]: https://example.com\n"
    )

    notes = extract_release_notes("0.21.0", changelog)
    assert "### Added" in notes
    assert "- **filters**: NOT exclusion mode" in notes
    assert "Old fix" not in notes


def test_sync_changelog_for_release_with_existing_unreleased(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "### Added\n\n"
        "- **filters**: Manual curated note\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Prior release\n\n"
        "[Unreleased]: https://github.com/fabriziocacicia/rekordbox-collection-manager/compare/v0.20.0...HEAD\n"
        "[0.20.0]: https://github.com/fabriziocacicia/rekordbox-collection-manager/releases/tag/v0.20.0\n"
    )

    updated, notes = sync_changelog_for_release(
        "0.21.0",
        date_str="2026-11-20",
        changelog_path=changelog,
        dry_run=False,
    )

    assert updated is True
    assert "Manual curated note" in notes
    content = changelog.read_text()
    assert "## [0.21.0] - 2026-11-20" in content
    assert "## [Unreleased]\n\n## [0.21.0]" in content


def test_sync_changelog_for_release_raises_when_unreleased_empty(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Prior release\n\n"
        "[Unreleased]: https://github.com/fabriziocacicia/rekordbox-collection-manager/compare/v0.20.0...HEAD\n"
        "[0.20.0]: https://github.com/fabriziocacicia/rekordbox-collection-manager/releases/tag/v0.20.0\n"
    )

    with pytest.raises(ValueError, match="is empty"):
        sync_changelog_for_release(
            "0.21.0",
            date_str="2026-11-20",
            changelog_path=changelog,
            dry_run=False,
        )


def test_sync_changelog_for_release_preserves_curated_notes_without_mutation(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "### Changed\n\n"
        "- **gui**: Curated changed entry\n\n"
        "### Maintenance\n\n"
        "- **app**: Existing maintenance note (#14)\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Prior release\n\n"
        "[Unreleased]: https://github.com/fabriziocacicia/rekordbox-collection-manager/compare/v0.20.0...HEAD\n"
        "[0.20.0]: https://github.com/fabriziocacicia/rekordbox-collection-manager/releases/tag/v0.20.0\n"
    )

    updated, notes = sync_changelog_for_release(
        "0.21.0",
        date_str="2026-11-20",
        changelog_path=changelog,
        dry_run=False,
    )

    assert updated is True
    assert "Curated changed entry" in notes
    assert "Existing maintenance note (#14)" in notes
    assert "### Added" not in notes
    content = changelog.read_text()
    assert "## [0.21.0] - 2026-11-20" in content
    assert "### Changed\n\n- **gui**: Curated changed entry" in content
    assert "### Maintenance\n\n- **app**: Existing maintenance note (#14)" in content


def test_sync_changelog_for_release_dry_run(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    initial_content = (
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "### Maintenance\n\n"
        "- Pending work\n\n"
        "## [0.20.0] - 2026-11-18\n\n"
        "- Prior release\n\n"
        "[Unreleased]: https://github.com/fabriziocacicia/rekordbox-collection-manager/compare/v0.20.0...HEAD\n"
    )
    changelog.write_text(initial_content)

    updated, notes = sync_changelog_for_release(
        "0.21.0",
        date_str="2026-11-20",
        changelog_path=changelog,
        dry_run=True,
    )

    assert updated is True
    assert "Pending work" in notes
    # File content must remain completely unchanged in dry run
    assert changelog.read_text() == initial_content


def test_publish_git_push():
    with patch("scripts.desktop_version.run_git") as mock_run_git:
        publish_git_push("0.21.0")
        mock_run_git.assert_called_once_with(["push", "origin", "main", "v0.21.0"], cwd=PROJECT_ROOT)


def test_publish_github_release_success(tmp_path):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    fake_zip = dist_dir / "app.zip"
    fake_zip.write_bytes(b"zip data")

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="https://github.com/release/v0.21.0\n")
        url = publish_github_release(
            version="0.21.0",
            zip_path=fake_zip,
            release_notes="### Notes\n- Feature",
            draft=False,
            dist_dir=dist_dir,
        )

        assert url == "https://github.com/release/v0.21.0"
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        assert cmd[0:3] == ["gh", "release", "create"]
        assert cmd[3] == "v0.21.0"
        assert cmd[4] == str(fake_zip)
        assert "--draft" not in cmd


def test_publish_github_release_draft_and_failure(tmp_path):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    fake_zip = dist_dir / "app.zip"
    fake_zip.write_bytes(b"zip data")

    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stderr="Network upload failed", stdout="")
        with pytest.raises(RuntimeError, match="GitHub release creation failed"):
            publish_github_release(
                version="0.21.0",
                zip_path=fake_zip,
                release_notes="Notes",
                draft=True,
                dist_dir=dist_dir,
            )
        cmd = mock_run.call_args[0][0]
        assert "--draft" in cmd


def test_cleanup_release_artifacts(tmp_path):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()

    # Create app bundle directory
    app_bundle = dist_dir / "Rekordbox Collection Manager.app"
    app_bundle.mkdir()
    (app_bundle / "Info.plist").write_text("<plist></plist>")

    # Create release notes md file
    notes_file = dist_dir / "RELEASE_NOTES_v0.21.0.md"
    notes_file.write_text("# Notes\n")

    # Create release zip file
    zip_file = dist_dir / "Rekordbox-Collection-Manager-v0.21.0-macOS-arm64.zip"
    zip_file.write_bytes(b"zip content")

    # Create unrelated file
    other_file = dist_dir / "README.txt"
    other_file.write_text("keep me")

    removed = cleanup_release_artifacts(dist_dir=dist_dir, zip_path=zip_file)

    assert len(removed) == 2
    assert not notes_file.exists()
    assert not zip_file.exists()
    assert app_bundle.exists()
    assert (app_bundle / "Info.plist").exists()
    assert other_file.exists()


def test_confirm_release_prompt():
    with patch("builtins.input", return_value=""):
        assert confirm_release_prompt("summary") is True

    with patch("builtins.input", return_value="y"):
        assert confirm_release_prompt("summary") is True

    with patch("builtins.input", return_value="yes"):
        assert confirm_release_prompt("summary") is True

    with patch("builtins.input", return_value="n"):
        assert confirm_release_prompt("summary") is False

    with patch("builtins.input", side_effect=KeyboardInterrupt):
        assert confirm_release_prompt("summary") is False


def test_run_release_pipeline_invalid_action():
    with pytest.raises(ValueError, match="Action must be one of"):
        run_release_pipeline(action="show")


def test_run_release_pipeline_preflight_failure(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=["dirty tree error"]), \
         pytest.raises(SystemExit) as exc_info:
        run_release_pipeline(
            action="patch",
            pyproject_path=pyproject,
            dry_run=False,
        )
    assert exc_info.value.code == 1


def test_run_release_pipeline_dry_run_success(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("scripts.desktop_version.git_commit_and_tag") as mock_commit:
        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="[dry-run]",
            sha256="[dry-run-sha256]",
        )

        run_release_pipeline(
            action="patch",
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=True,
        )

        mock_commit.assert_not_called()
        assert 'version = "0.20.0"' in pyproject.read_text()


def test_run_release_pipeline_aborted_at_prompt(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("scripts.desktop_version.update_pyproject"), \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("sys.stdin.isatty", return_value=True), \
         patch("scripts.desktop_version.confirm_release_prompt", return_value=False), \
         patch("scripts.desktop_version.rollback_to_checkpoint") as mock_rollback, \
         pytest.raises(SystemExit) as exc_info:

        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        run_release_pipeline(
            action="patch",
            yes=False,
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=False,
        )

    assert exc_info.value.code == 1
    mock_rollback.assert_called_once_with("checkpoint_sha", cwd=PROJECT_ROOT)


def test_run_release_pipeline_full_success_with_yes(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    parent_mock = MagicMock()
    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.build_and_package_app", side_effect=parent_mock.build_and_package_app) as mock_build, \
         patch("scripts.desktop_version.update_pyproject", side_effect=parent_mock.update_pyproject) as mock_upd_pyproject, \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("scripts.desktop_version.git_commit_and_tag") as mock_commit_tag, \
         patch("scripts.desktop_version.publish_git_push") as mock_push, \
         patch("scripts.desktop_version.publish_github_release", return_value="https://github.com/release/v0.20.1") as mock_pub_gh, \
         patch("scripts.desktop_version.cleanup_release_artifacts") as mock_cleanup:

        parent_mock.build_and_package_app.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        run_release_pipeline(
            action="patch",
            yes=True,
            draft=False,
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=False,
        )

        mock_upd_pyproject.assert_called_once_with("0.20.1", dry_run=False)
        mock_commit_tag.assert_called_once()
        mock_push.assert_called_once_with("0.20.1", cwd=PROJECT_ROOT)
        mock_pub_gh.assert_called_once_with(
            "0.20.1",
            zip_path=tmp_path / "app.zip",
            release_notes="Notes",
            draft=False,
            dist_dir=tmp_path,
            cwd=PROJECT_ROOT,
        )
        mock_cleanup.assert_called_once_with(dist_dir=tmp_path, zip_path=tmp_path / "app.zip")

        # Assert update_pyproject occurred BEFORE build_and_package_app
        call_names = [call[0] for call in parent_mock.mock_calls]
        assert call_names == ["update_pyproject", "build_and_package_app"]


def test_run_release_pipeline_non_interactive_without_yes(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("scripts.desktop_version.update_pyproject"), \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("sys.stdin.isatty", return_value=False), \
         patch("scripts.desktop_version.rollback_to_checkpoint") as mock_rollback:

        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        with pytest.raises(RuntimeError, match="Non-interactive environment detected without -y"):
            run_release_pipeline(
                action="patch",
                yes=False,
                pyproject_path=pyproject,
                changelog_path=changelog,
                dist_dir=tmp_path,
                dry_run=False,
            )

        mock_rollback.assert_called_once_with("checkpoint_sha", cwd=PROJECT_ROOT)


def test_run_release_pipeline_push_failure_preserves_local_state(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("scripts.desktop_version.update_pyproject"), \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("scripts.desktop_version.git_commit_and_tag") as mock_commit_tag, \
         patch("scripts.desktop_version.publish_git_push", side_effect=RuntimeError("Network push timeout")), \
         patch("scripts.desktop_version.rollback_to_checkpoint") as mock_rollback:

        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        with pytest.raises(RuntimeError, match="Network push timeout"):
            run_release_pipeline(
                action="patch",
                yes=True,
                pyproject_path=pyproject,
                changelog_path=changelog,
                dist_dir=tmp_path,
                dry_run=False,
            )

        mock_commit_tag.assert_called_once()
        # Ensure rollback_to_checkpoint was NEVER called when push failed!
        mock_rollback.assert_not_called()


def test_run_release_pipeline_commit_tag_failure_rolls_back(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("scripts.desktop_version.update_pyproject"), \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("scripts.desktop_version.git_commit_and_tag", side_effect=RuntimeError("Tag failed")), \
         patch("scripts.desktop_version.rollback_to_checkpoint") as mock_rollback:

        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        with pytest.raises(RuntimeError, match="Tag failed"):
            run_release_pipeline(
                action="patch",
                yes=True,
                pyproject_path=pyproject,
                changelog_path=changelog,
                dist_dir=tmp_path,
                dry_run=False,
            )

        mock_rollback.assert_called_once_with("checkpoint_sha", tag_name="v0.20.1", cwd=PROJECT_ROOT)


def test_infer_bump_breaking_pre_1_0_returns_minor():
    commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", "fix(gui): clamp width", ["src/gui.py"]),
        parse_commit_line("sha2", "2026-12-11", "Dev", "feat!: drop legacy format", ["src/core.py"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.3", "v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=commits) as mock_range:
        result = infer_bump_from_commits("0.24.4")

    mock_range.assert_called_once_with("v0.24.4..HEAD", cwd=PROJECT_ROOT)
    assert result.bump_type == "minor"
    assert result.base_tag == "v0.24.4"
    assert result.analyzed_count == 2
    assert [c.sha for c in result.triggering_commits] == ["sha2"]


def test_infer_bump_breaking_body_post_1_0_returns_major():
    commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", "feat(gui): add chart", ["src/gui.py"]),
        parse_commit_line(
            "sha2",
            "2026-12-11",
            "Dev",
            "refactor(api): rename hook",
            ["src/api.py"],
            body="BREAKING CHANGE: old hook removed",
        ),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v1.2.3"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=commits):
        result = infer_bump_from_commits("1.2.3")

    assert result.bump_type == "major"
    assert result.base_tag == "v1.2.3"
    assert [c.sha for c in result.triggering_commits] == ["sha2"]


def test_infer_bump_feat_returns_minor():
    commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", "fix(db): clamp value", ["src/db.py"]),
        parse_commit_line("sha2", "2026-12-11", "Dev", "feat(gui): add dark widget", ["src/gui.py"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=commits):
        result = infer_bump_from_commits("0.24.4")

    assert result.bump_type == "minor"
    assert [c.sha for c in result.triggering_commits] == ["sha2"]


@pytest.mark.parametrize("commit_type", ["fix", "perf", "refactor"])
def test_infer_bump_fix_perf_refactor_returns_patch(commit_type):
    commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", f"{commit_type}(core): optimize flow", ["src/core.py"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=commits):
        result = infer_bump_from_commits("0.24.4")

    assert result.bump_type == "patch"
    assert [c.sha for c in result.triggering_commits] == ["sha1"]


def test_infer_bump_ignores_ios_and_noise_commits():
    commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", "feat(ios): mobile screen", ["ios/App.swift"]),
        parse_commit_line("sha2", "2026-12-11", "Dev", "Merge pull request #99 from branch", ["src/gui.py"]),
        parse_commit_line("sha3", "2026-12-11", "Dev", "chore(desktop): bump version to 0.24.4", ["pyproject.toml"]),
        parse_commit_line("sha4", "2026-12-11", "Dev", "fix(gui): fix crash", ["src/gui.py"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=commits):
        result = infer_bump_from_commits("0.24.4")

    assert result.bump_type == "patch"
    assert result.analyzed_count == 1
    assert [c.sha for c in result.triggering_commits] == ["sha4"]


def test_infer_bump_maintenance_only_or_empty_raises():
    maintenance_commits = [
        parse_commit_line("sha1", "2026-12-11", "Dev", "chore: tidy scripts", ["scripts/a.py"]),
        parse_commit_line("sha2", "2026-12-11", "Dev", "docs: update readme", ["README.md"]),
        parse_commit_line("sha3", "2026-12-11", "Dev", "ci: tweak runner", [".github/workflows/ci.yml"]),
        parse_commit_line("sha4", "2026-12-11", "Dev", "build: update spec", ["pyproject.toml"]),
        parse_commit_line("sha5", "2026-12-11", "Dev", "test: add unit test", ["tests/test_a.py"]),
        parse_commit_line("sha6", "2026-12-11", "Dev", "style: format code", ["src/a.py"]),
        parse_commit_line("sha7", "2026-12-11", "Dev", "misc unformatted note", ["README.md"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=maintenance_commits):
        with pytest.raises(ValueError, match=r"v0\.24\.4\.\.HEAD.*patch --release"):
            infer_bump_from_commits("0.24.4")

    ios_only = [
        parse_commit_line("sha8", "2026-12-11", "Dev", "feat(ios): new view", ["ios/View.swift"]),
    ]
    with patch("scripts.desktop_version.get_desktop_tags", return_value=["v0.24.4"]), \
         patch("scripts.desktop_version.get_commits_for_range", return_value=ios_only):
        with pytest.raises(ValueError, match=r"v0\.24\.4\.\.HEAD.*patch --release"):
            infer_bump_from_commits("0.24.4")


def test_infer_bump_no_desktop_tags_raises():
    with patch("scripts.desktop_version.get_desktop_tags", return_value=[]):
        with pytest.raises(ValueError, match=r"desktop tags.*set "):
            infer_bump_from_commits("0.1.0")


def test_run_release_pipeline_auto_dry_run_displays_bump_and_commits(tmp_path, capsys):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    calc = BumpCalculation(
        bump_type="minor",
        base_tag="v0.20.0",
        triggering_commits=[
            parse_commit_line("sha1", "2026-12-11", "Dev", "feat(gui): add dark widget", ["src/gui.py"]),
        ],
        analyzed_count=2,
    )

    with patch("scripts.desktop_version.infer_bump_from_commits", return_value=calc) as mock_infer, \
         patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build:
        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="[dry-run]",
            sha256="[dry-run-sha256]",
        )

        run_release_pipeline(
            action=None,
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=True,
        )

    mock_infer.assert_called_once_with("0.20.0", cwd=PROJECT_ROOT)
    out = capsys.readouterr().out
    assert "0.20.0 -> 0.21.0" in out
    assert "v0.20.0..HEAD" in out
    assert "minor" in out
    assert "feat(gui): add dark widget" in out
    assert 'version = "0.20.0"' in pyproject.read_text()


def test_run_release_pipeline_auto_confirmation_summary_includes_triggering_commits(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    calc = BumpCalculation(
        bump_type="patch",
        base_tag="v0.20.0",
        triggering_commits=[
            parse_commit_line("sha1", "2026-12-11", "Dev", "fix(gui): prompt unsaved", ["src/gui.py"]),
        ],
        analyzed_count=1,
    )
    captured_summaries = []

    def capture_confirm(summary: str) -> bool:
        captured_summaries.append(summary)
        return True

    with patch("scripts.desktop_version.infer_bump_from_commits", return_value=calc), \
         patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.get_git_checkpoint", return_value="checkpoint_sha"), \
         patch("scripts.desktop_version.update_pyproject"), \
         patch("scripts.desktop_version.update_uv_lock", return_value=True), \
         patch("scripts.desktop_version.sync_changelog_for_release", return_value=(True, "Notes")), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build, \
         patch("sys.stdin.isatty", return_value=True), \
         patch("scripts.desktop_version.confirm_release_prompt", side_effect=capture_confirm), \
         patch("scripts.desktop_version.git_commit_and_tag"), \
         patch("scripts.desktop_version.publish_git_push"), \
         patch("scripts.desktop_version.publish_github_release", return_value="https://github.com/release/v0.20.1"), \
         patch("scripts.desktop_version.cleanup_release_artifacts"):
        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="10 MB",
            sha256="sha256_dummy",
        )

        run_release_pipeline(
            action=None,
            yes=False,
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=False,
        )

    assert len(captured_summaries) == 1
    assert "Auto-Bump: patch (from v0.20.0..HEAD)" in captured_summaries[0]
    assert "fix(gui): prompt unsaved" in captured_summaries[0]


def test_run_release_pipeline_explicit_override_skips_infer(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.20.0"\n')
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## [Unreleased]\n\n- Ready\n\n## [0.20.0] - 2026-11-18\n")

    with patch("scripts.desktop_version.infer_bump_from_commits") as mock_infer, \
         patch("scripts.desktop_version.check_preflight_conditions", return_value=[]), \
         patch("scripts.desktop_version.build_and_package_app") as mock_build:
        mock_build.return_value = BuildArtifactInfo(
            app_path=tmp_path / "app",
            zip_path=tmp_path / "app.zip",
            zip_size="[dry-run]",
            sha256="[dry-run-sha256]",
        )

        run_release_pipeline(
            action="minor",
            pyproject_path=pyproject,
            changelog_path=changelog,
            dist_dir=tmp_path,
            dry_run=True,
        )

    mock_infer.assert_not_called()


@pytest.mark.parametrize("argv", [[], ["current"], ["show"]])
def test_main_inspection_modes_print_current_version(tmp_path, capsys, argv):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('version = "0.24.4"\n')

    with patch("scripts.desktop_version.PYPROJECT_PATH", pyproject), \
         patch("scripts.desktop_version.run_release_pipeline") as mock_pipeline:
        main(argv)

    mock_pipeline.assert_not_called()
    out = capsys.readouterr().out
    assert "0.24.4" in out


def test_main_release_without_action_triggers_auto_pipeline():
    with patch("scripts.desktop_version.run_release_pipeline") as mock_pipeline:
        main(["--release", "--dry-run"])

    mock_pipeline.assert_called_once_with(
        action=None,
        target_version=None,
        yes=False,
        draft=False,
        dry_run=True,
    )


def test_main_release_with_explicit_overrides():
    with patch("scripts.desktop_version.run_release_pipeline") as mock_pipeline:
        main(["minor", "--release", "-y", "--draft"])
        mock_pipeline.assert_called_once_with(
            action="minor",
            target_version=None,
            yes=True,
            draft=True,
            dry_run=False,
        )

    with patch("scripts.desktop_version.run_release_pipeline") as mock_pipeline:
        main(["set", "1.0.0", "--release"])
        mock_pipeline.assert_called_once_with(
            action="set",
            target_version="1.0.0",
            yes=False,
            draft=False,
            dry_run=False,
        )


@pytest.mark.parametrize("argv", [["current", "--release"], ["show", "--release"]])
def test_main_rejects_current_or_show_with_release(capsys, argv):
    with pytest.raises(SystemExit) as exc_info:
        main(argv)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "--release" in err


@pytest.mark.parametrize("argv", [["patch"], ["minor"], ["major"], ["set", "1.0.0"]])
def test_main_rejects_standalone_bump_actions_without_release(capsys, argv):
    with pytest.raises(SystemExit) as exc_info:
        main(argv)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "--release" in err
    assert "--dry-run" in err


@pytest.mark.parametrize("argv", [["-y"], ["--yes"], ["--draft"], ["--dry-run"]])
def test_main_rejects_release_only_flags_without_release(capsys, argv):
    with pytest.raises(SystemExit) as exc_info:
        main(argv)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "--release" in err


@pytest.mark.parametrize(
    "argv",
    [
        ["--commit"],
        ["--tag"],
        ["--no-uv-lock"],
        ["--no-changelog"],
        ["patch", "--commit", "--tag"],
    ],
)
def test_main_rejects_removed_standalone_flags(argv):
    with pytest.raises(SystemExit) as exc_info:
        main(argv)

    assert exc_info.value.code == 2



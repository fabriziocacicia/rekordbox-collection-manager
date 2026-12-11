# Intent: Automatic SemVer Calculation & CLI Simplification for Desktop Releases

## Status
Confirmed by user on 2026-12-11. Issue #62.

## Outcome
Update `scripts/desktop_version.py` so that invoking `--release` without an explicit bump action automatically calculates the next Semantic Version bump from conventional desktop commits since the latest `v*` tag (while continuing to support explicit `patch|minor|major|set X.Y.Z` overrides), and remove the obsolete standalone mutation path and flags (`--commit`, `--tag`, `--no-uv-lock`, `--no-changelog`, and standalone version bumps without `--release`).

## User
Project maintainer executing desktop releases from the terminal.

## Why Now
Eliminate the manual decision of choosing `patch`, `minor`, or `major` on every desktop release, and remove redundant or CI-unsafe standalone CLI options (`--no-uv-lock` breaks `uv sync --locked` in CI; `--no-changelog` breaks `scripts/changelog.py --check` in CI) now that `--release` is the single canonical release workflow.

## Success Criteria
- `scripts/desktop_version.py` (with no arguments, `current`, or `show`) remains strictly read-only and displays the current desktop SemVer.
- `scripts/desktop_version.py --release` (with optional `-y`, `--draft`, `--dry-run`) deduces the SemVer bump from desktop commits in `<latest_v_tag>..HEAD` (reusing `scripts/changelog.py` noise/merge and iOS commit filtering):
  - `type!:` / `BREAKING CHANGE:` / `BREAKING-CHANGE:` → `minor` when `current_major == 0` (pre-1.0 safeguard), `major` when `current_major >= 1`.
  - `feat` → `minor`.
  - `fix` / `perf` / `refactor` → `patch`.
  - Maintenance-only (`chore`, `docs`, `ci`, `build`, `test`, `style`, or non-conventional without breaking marker) or zero desktop commits → fail with a clear error explaining the analyzed range and recommending an explicit override (`patch --release`).
- `--dry-run` preview and interactive confirmation summary display the base tag, inferred bump type, and triggering commits.
- Explicit overrides (`patch|minor|major|set X.Y.Z --release`) remain fully supported.
- Comprehensive unit tests (`tests/test_desktop_release.py` and `tests/test_changelog.py`) and zero-drift documentation updates (`README.md`, `AGENTS.md`, `scripts/README.md`, `CHANGELOG.md`, and parent spec) are completed.

## Constraints
- Preserve all existing `--release` pipeline safety guarantees: pre-flight checks, checkpoint rollback on preparation/build/abort/commit failure, local state preservation on push/GitHub release failure, post-release `dist/` cleanup, and non-empty `## [Unreleased]` validation.
- Keep full compatibility with CI checks (`uv sync --locked`, `scripts/changelog.py --check`, `uv run pytest -n auto`).

## Out of Scope
- Any modifications to `scripts/ios_version.py` (a separate iOS PR is already in progress).
- Auto-generating `CHANGELOG.md` `## [Unreleased]` entries during release.
- Changes to `scripts/build_app.sh` or `CHANGELOG.md` formatting rules.

# Spec Delta: Desktop Release Auto-SemVer & CLI Simplification

Status: implemented  
**Issue**: [#62](https://github.com/fabriziocacicia/rekordbox-collection-manager/issues/62)  
**Branch**: `build/desktop-release-auto-semver`  
**Parent Spec**: [desktop-release-automation-spec.md](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/docs/specs/desktop-release-automation-spec.md)

---

## Objective

Eliminate manual `patch` / `minor` / `major` selection during desktop releases by automatically deducing the SemVer bump from conventional desktop commits since the latest `v*` tag when `scripts/desktop_version.py --release` is invoked without an explicit action, while retaining explicit overrides (`patch|minor|major|set X.Y.Z`) and removing obsolete standalone mutation modes and flags.

---

## Current Behavior

As specified in [desktop-release-automation-spec.md](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/docs/specs/desktop-release-automation-spec.md#L51-L72) (Section 2) and implemented in [`scripts/desktop_version.py`](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/scripts/desktop_version.py) and [`scripts/changelog.py`](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/scripts/changelog.py):

1. Running `scripts/desktop_version.py --release` without a positional action defaults `action` to `"current"`, which fails in `run_release_pipeline()` with `ValueError: Action must be one of 'patch', 'minor', 'major', or 'set' when using --release (got 'current')`.
2. Standalone local mutation modes (`patch|minor|major|set <ver>` without `--release`) and flags (`--commit`, `--tag`, `--no-uv-lock`, `--no-changelog`) are still exposed in the CLI, even though:
   - `--release` (with `--dry-run` and `--draft`) supersedes standalone local bumps.
   - `--no-uv-lock` leaves `uv.lock` out of sync with `pyproject.toml`, breaking CI `uv sync --locked`.
   - `--no-changelog` skips rotating `CHANGELOG.md`, breaking CI `scripts/changelog.py --check`.
3. `scripts/changelog.py:get_commits_for_range()` only parses commit subject lines (`%s`) and `CommitInfo` does not record breaking-change indicators (`!` after type/scope or `BREAKING CHANGE:` / `BREAKING-CHANGE:` in commit bodies/footers).

---

## New Behavior

### 1. CLI Contract (`scripts/desktop_version.py`)

```
scripts/desktop_version.py [action] [version] [flags]
```

- **Read-only inspection (without `--release`)**:
  - `scripts/desktop_version.py`
  - `scripts/desktop_version.py current`
  - `scripts/desktop_version.py show`
  - All three print the current desktop SemVer from `pyproject.toml` and exit `0` without modifying files or git state.
- **Automated release pipeline (with `--release`)**:
  - `scripts/desktop_version.py --release [-y] [--draft] [--dry-run]` → auto-calculates the SemVer bump from desktop commits since the latest `v*` tag.
  - `scripts/desktop_version.py <patch|minor|major> --release [-y] [--draft] [--dry-run]` → explicit bump override (skips auto-calculation).
  - `scripts/desktop_version.py set <X.Y.Z> --release [-y] [--draft] [--dry-run]` → explicit target SemVer override (skips auto-calculation).
  - `scripts/desktop_version.py current --release` or `scripts/desktop_version.py show --release` → exits with a clear error message stating that `current`/`show` cannot be combined with `--release`.
- **Removed flags & standalone mutation modes**:
  - Remove `--commit`, `--tag`, `--no-uv-lock`, and `--no-changelog` from `argparse`. Passing any of them fails with standard `argparse` unrecognized-arguments error (exit code `2`).
  - Passing `patch`, `minor`, `major`, or `set` without `--release` (or passing `-y`/`--yes` or `--draft` without `--release`) fails fast with an informative error instructing the user to pass `--release` (and `--release --dry-run` to preview without side effects).

### 2. Breaking-Change Detection (`scripts/changelog.py`)

Extend `scripts/changelog.py` in a backwards-compatible manner:

- Extend `CommitInfo` with `is_breaking: bool = False` (as a `NamedTuple` field with default `False`, preserving positional construction compatibility).
- Extend `parse_commit_line(sha, date, author, subject, files, body="")`:
  - Keep `body: str = ""` optional so existing callers remain unaffected.
  - Detect Conventional Commits bang syntax in `subject`: `^(?P<type>feat|fix|refactor|perf|chore|docs|build|test|ci)(?:\((?P<scope>[^)]+)\))?(?P<breaking>!)?:\s*(?P<desc>.+)$`.
  - Detect body/footer breaking marker using multiline regex `^BREAKING[ -]CHANGE:\s*` on `body` (case-sensitive per Conventional Commits v1.0.0 spec, or matching standard footer/body lines).
  - Set `is_breaking = bool(subject_bang or body_breaking)`.
- Update `get_commits_for_range(commit_range, cwd=PROJECT_ROOT)`:
  - Use unambiguous record/field/section delimiters (`%x1e` record separator, `%x1f` field separator, `%x1d` before file list) in `git log --format=%x1e%H%x1f%cs%x1f%an%x1f%s%x1f%b%x1d` with `--name-only` so multi-line commit bodies (`%b`) never collide with changed file paths.
  - Preserve all existing changelog categorization, noise filtering, iOS filtering, and rendering behavior (`CHANGELOG.md` format and `scripts/changelog.py` CLI remain unchanged).

### 3. Auto-SemVer Calculation Rules (`scripts/desktop_version.py`)

When `run_release_pipeline()` is invoked with `action=None` (or `"auto"`):

1. **Base tag discovery**:
   - Query `get_desktop_tags(cwd=cwd)` from `scripts/changelog.py`.
   - Use `tags[-1]` as `base_tag`.
   - If `tags` is empty (no `v*` tag exists), fail cleanly before pre-flight/mutations and instruct the user to pass an explicit override (e.g., `set X.Y.Z --release`).
2. **Commit retrieval & filtering**:
   - Fetch commits in `f"{base_tag}..HEAD"` via `get_commits_for_range(...)`.
   - Exclude commits matching `is_noise_commit(commit)` (merge commits, version bump commits) or `is_ios_commit(commit)` (iOS-only commits).
3. **Bump precedence (highest wins across remaining desktop commits)**:
   - Parse `curr_major, _, _ = validate_semver(curr_version)`.
   - Priority 1 — **Breaking change** (`commit.is_breaking`):
     - If `curr_major == 0`: bump is `"minor"` (pre-1.0 safeguard so crossing to `1.0.0` is always an explicit manual decision via `major --release` or `set 1.0.0 --release`).
     - If `curr_major >= 1`: bump is `"major"`.
   - Priority 2 — **Feature** (`commit.commit_type == "feat"`): bump is `"minor"`.
   - Priority 3 — **Patch-worthy change** (`commit.commit_type in ("fix", "perf", "refactor")`): bump is `"patch"`.
   - Priority 4 — **Maintenance-only or empty** (only `chore`, `docs`, `ci`, `build`, `test`, `style`, or non-conventional commits without breaking markers, or zero desktop commits):
     - Fail with a clear error naming the analyzed range (`f"{base_tag}..HEAD"`), summarizing why no release bump was inferred, and telling the user how to force an explicit release (e.g., `uv run python scripts/desktop_version.py patch --release`).
4. **Structured result & observability**:
   - Represent calculation output with a `BumpCalculation` `NamedTuple`:
     - `bump_type: str` (`"major"`, `"minor"`, or `"patch"`)
     - `base_tag: str`
     - `triggering_commits: list[CommitInfo]` (all filtered desktop commits matching the winning bump tier, or breaking/feat/patch-tier commits)
     - `analyzed_count: int` (total desktop commits inspected after noise/iOS filtering)
   - Display the base tag, inferred bump type, and triggering commit subject(s) in:
     - The release pipeline header (`Version: X.Y.Z -> A.B.C (auto: <bump> from <base_tag>..HEAD)` + triggering commit list).
     - The `--dry-run` preview output.
     - The interactive confirmation summary before the `[Y/n]` gate.

### 4. Preserved Invariants

- All 7-step release pipeline safety invariants from [desktop-release-automation-spec.md](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/docs/specs/desktop-release-automation-spec.md) remain intact:
  - Pre-flight verification (`check_required_tools`, `check_git_clean`, `check_git_branch`, `check_tag_collision`, `check_unreleased_notes`).
  - Git checkpoint capture and rollback on preparation failure, build failure, user abort, or local commit/tag failure.
  - Preservation of local commit and tag on push or GitHub release upload failure with manual resume commands.
  - Post-release cleanup of temporary `.zip` and `RELEASE_NOTES_*.md` files in `dist/`, preserving the `.app` bundle.
- Full backwards compatibility of `scripts/changelog.py` CLI and public functions.

---

## Success Criteria

- [x] `scripts/desktop_version.py`, `current`, and `show` print the current desktop version and perform zero mutations.
- [x] `scripts/desktop_version.py --commit`, `--tag`, `--no-uv-lock`, `--no-changelog`, and `patch|minor|major|set` without `--release` are rejected with clear guidance toward `--release`.
- [x] `scripts/desktop_version.py current|show --release` fails cleanly with a clear error.
- [x] `scripts/desktop_version.py --release` (with optional `-y`, `--draft`, `--dry-run`) auto-calculates the bump from `<latest_v_tag>..HEAD` covering all precedence cases:
  - [x] `type!:` or `BREAKING CHANGE:` / `BREAKING-CHANGE:` on `0.x.y` → `minor`.
  - [x] `type!:` or `BREAKING CHANGE:` / `BREAKING-CHANGE:` on `>= 1.x.y` → `major`.
  - [x] `feat` (without breaking on `>= 1.x.y`) → `minor`.
  - [x] `fix`, `perf`, `refactor` → `patch`.
  - [x] Highest precedence wins when mixed commits exist.
  - [x] Noise (`Merge ...`, `chore(desktop): bump version ...`) and iOS-only commits (`feat(ios): ...`, `ios/`-only changes) are ignored.
  - [x] Maintenance-only (`chore`, `docs`, `ci`, `build`, `test`, `style`, non-conventional) or zero desktop commits fail with an informative error suggesting explicit override.
  - [x] Missing `v*` tags fail with an informative error suggesting explicit override (`set X.Y.Z --release`).
- [x] Explicit overrides (`patch|minor|major|set X.Y.Z --release`) bypass auto-calculation and work as before.
- [x] Release header, `--dry-run` preview, and confirmation summary clearly show `base_tag`, inferred `bump_type`, and triggering commit(s).
- [x] `uv run pytest -n auto` passes with comprehensive unit tests in `tests/test_desktop_release.py` and `tests/test_changelog.py`.
- [x] `uv run python scripts/changelog.py --check` passes.
- [x] Proactive zero-drift updates applied to `README.md`, `AGENTS.md`, `scripts/README.md`, and `CHANGELOG.md` (`## [Unreleased]`), and upon completion this delta outcome is folded into `docs/specs/desktop-release-automation-spec.md` with `Status: implemented`.

---

## Boundaries (Deltas)

Inherits all boundaries from [desktop-release-automation-spec.md](file:///Users/fabriziocacicia/Projects/Personal/Music/rekordbox-collection-manager/docs/specs/desktop-release-automation-spec.md), with these additions:
- **Always**: Keep `scripts/changelog.py` public function signatures and CLI output backwards compatible; always print triggering commits when auto-calculating a bump so the user can verify the target version before confirmation.
- **Ask first**: Changing SemVer precedence rules (e.g., auto-promoting `0.x.y` breaking changes to `1.0.0`, or treating `refactor`/`perf` as non-patch) or altering `CHANGELOG.md` format.
- **Never**: Modify `scripts/ios_version.py`; auto-create a release when only maintenance/iOS/noise commits exist without explicit user override; re-introduce `--no-uv-lock` or `--no-changelog`.

---

## Out of Scope (Deferred)

- `scripts/ios_version.py` auto-SemVer calculation (deferred until the separate in-flight iOS PR is merged).
- Auto-populating `CHANGELOG.md` `## [Unreleased]` from commits inside `scripts/desktop_version.py` (already explicitly gated by `check_unreleased_notes`).
- Any changes to `scripts/build_app.sh` or `.github/workflows/ci.yml`.

---

## Open Questions

None.

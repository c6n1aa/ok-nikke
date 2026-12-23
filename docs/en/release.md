# Packaging and Release

For developers. Regular users can download the portable package from [GitHub Releases](https://github.com/c6n1aa/ok-nikke/releases) — see [Getting started](getting-started.md).

## Release Format

**A single package**: `ok-nikke-win32-portable.zip`, extract and run.

Package layout:

```
ok-nikke/
├── ok-nikke.exe            # entry shim: self-elevates (UAC) and launches python\pythonw.exe main.py with cwd = package root
├── python/                 # python-build-standalone (relocatable, ships pip); dependencies live in its Lib/site-packages
├── git/                    # MinGit (cmd/git.exe) used by in-app updates for fetch/checkout
├── src/ assets/ icons/ i18n/ main.py main_debug.py update.py
├── version.txt             # version number (written by the build, maintained by update.py; never committed)
└── configs/update.json     # update source (channel: auto|github|cnb)
```

- Dependencies come from `requirements.txt`, which **keeps `ok-script`/`pyappify`**.
- The update channel defaults to `auto` (by system language: Chinese → CNB mirror, otherwise → GitHub) and can be changed under "About → App update".

## Release Files

Pull requests run the read-only `.github/workflows/check.yml` workflow, covering dependencies, static analysis, asset references, event parsing, updates, release notes and mirror synchronization. Both workflows use `.github/actions/check` to verify the project lock and delivery dependencies, then run the locked Ruff and Pyright versions in separate steps. Only `v*` tag pushes trigger the full test suite and release pipeline.

- On a `v*` tag, `.github/workflows/build.yml` runs static checks, then runs each test file in a separate process. It prepares bundled Python, dependencies and MinGit, writes the version and update defaults, builds the launcher, generates release notes, syncs CNB, packages the portable zip and publishes the GitHub Release.
- `.github/scripts/sync_cnb.py` mirrors the entire Git tree of the release tag, writing the generated release notes to `changelog/<tag>.md` as the only override. Each release removes obsolete files from CNB’s `main` while preserving mirror history and older tags. Uncommitted build artifacts stay out of the mirror. A rerun skips an identical tag and stops on conflicting content.
- `launcher/`: entry shim sources (`launcher.c`, `launcher.manifest`, `launcher.rc`) plus `build.py` (auto-detects MinGW or MSVC). Changing the icon/elevation requires a new release — **the entry exe, `python/` and `git/` cannot be updated through git**.
- `update.py` uses the standard library to manage in-app updates. It fetches the target tag, runs `pip install --no-deps` if needed, checks out the code, writes the version and restarts the app. Use `--list-tags` to check for updates.
- `.github/scripts/release_notes.py`: release-note and changelog generation (standard library only) - the full release body by default, or just the changelog section with `--changelog-only` (what `deploy` uses for `changelog/<tag>.md`, see below).
- `changelog/<tag>.md` supplies the changelog for GitHub Releases and offline in-app update notes.

## Release Notes

The GitHub Release body is no longer hard-coded: before creating the release, CI runs `.github/scripts/release_notes.py` to write `release_notes.md` and passes it to `softprops/action-gh-release` via `body_path`. Rules:

- **Commit the code, generate the changelog, then tag the release.** Before tagging, `deploy` runs `release_notes.py --tag <tag> --changelog-only --out changelog/<tag>.md`. The script reads only committed changes from the previous tag through `HEAD`. Review the changelog. Use `git commit --amend --no-edit` only for a new, unpushed commit created for this release. Otherwise, commit the changelog separately.
- CI prefers the tagged `changelog/<tag>.md`. Write manual entries for players in Simplified Chinese. Group them under `#### 新功能`, `#### 性能优化` and `#### 问题修复` as needed, reference issues as `（#12）` and omit the outer `### 更新日志` heading.
- **Auto-generated fallback**: when `changelog/<tag>.md` is missing, the script classifies the non-merge commits in `<previous tag>..<tag>` — `feat` features, `fix` fixes, `perf` performance, `revert`/`refactor` other changes; `docs`/`chore`/`ci`/`test`/`build`/`style` stay hidden unless nothing else remains; entries marked `!` or with a `BREAKING CHANGE` body get their own section. The previous tag is the closest `v*` tag; a first release simply says so.
- Both modes append: a prerelease notice (tags containing `-`), the download section (portable zip link) and a full-changelog compare link; when `launcher/` changed in the range they also tell users to re-download the full package (the entry exe cannot be delivered through in-app git updates) - as a block quote in auto mode, as a bullet in a `--changelog-only` file.
- Preview locally without releasing (`release_notes.md` is git-ignored, safe to write at the repo root):

  ```powershell
  # full release body
  .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag v0.2.0 --out release_notes.md
  # changelog only (the command deploy runs; overwrites the file)
  .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag v0.2.0 --changelog-only --out changelog/v0.2.0.md
  ```

## Release Artifact

Each tag publishes one file:

- `ok-nikke-win32-portable.zip`: the complete portable package. Extract anywhere and run `ok-nikke.exe` (administrator rights required; the UAC prompt shows "unknown publisher" until the exe is code-signed).

## Update Mechanism

In-app updates are fully handled by `update.py` (git tag semantics, upgrades and downgrades):

1. “Check for updates” runs `update.py --list-tags`. It returns a JSON list on success and reports query errors separately. Source checkouts can still check versions and download a package manually. Use `--dry-run` for an offline preview.
2. The app checks the portable directory before quitting. The updater repeats the check before writing files. It checks the version, launcher, bundled Python and Git, and the identity and status of an existing update repository. If it detects a development checkout, linked worktree or local changes, keep the original directory and extract a fresh package separately.
3. The updater waits for the previous process to exit, creates a Git baseline on the first run, and fetches the target tag. It installs changed dependencies before running `git checkout --no-overwrite-ignore <tag>` and writing `version.txt`. See `logs/update.log` for details.
4. **Stable releases only**: prereleases (tags containing `-`, e.g. `v0.2.0-beta.1`) never raise the navigation badge and never appear in the version dropdown (see `is_prerelease` in `src/update_config.py`, which shares its rule with `update.py.version_key`); users who want a prerelease download it manually from the Release page. The dropdown lists the five most recent stable tags (`update_config.selectable_versions` / `MAX_VERSION_OPTIONS`), excluding the current version; selecting an older tag turns the button into "Downgrade".
5. **Update notes** are read offline on the About page. `src/update_config.py` extracts the changelog from `changelog/<tag>.md` and converts it to plain text. If the file is missing from the GitHub tag, users updating from GitHub see no notes. The CNB sync writes the release notes generated by CI.

**Release checklist** — When upgrading the framework, update `pyproject.toml`, run `uv lock` and `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt`, then commit both lock files with the release code. Leave `version.txt` and `version.txt.prev` out of Git. The build and updater manage them.

## Adapt the Build Workflow

Edit `.github/workflows/build.yml` to change:

- the standalone Python version line (`STANDALONE_PYTHON`), git user info, repository URLs.
- the package name and the Release download links.

The workflow already declares `permissions: contents: write`; the CNB sync uses the `CNB_DEPLOY_TOKEN` repository secret.

## Publishing a New Version

Use the built-in `deploy` skill (`.agents/skills/deploy/`). For a manual release, run the checks, commit the code and changelog as described above, then substitute the release version below to create and push an annotated tag.

```powershell
git tag -a v0.x.0 -m v0.x.0
git push origin HEAD refs/tags/v0.x.0
```

After a `v*` tag is pushed, GitHub Actions runs the tests, builds the portable zip and creates the GitHub Release; tags containing `-` (e.g. `v0.2.0-beta.1`) are marked as prereleases **and are never offered by the in-app update check** - prereleases are manual-download only.


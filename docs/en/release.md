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
├── src/ assets/ icons/ i18n/ changelog/ main.py main_debug.py update.py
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
- `update.py` uses the standard library to manage in-app updates. It fetches the target tag, stages dependencies with `pip install --no-deps` if needed, switches code and dependencies, writes the version and restarts the app. Use `--list-tags` to check for updates.
- `.github/scripts/release_notes.py` uses only the Python standard library. It drafts and checks bilingual notes, then combines the reviewed text with download and comparison links in `release_notes.md`.
- `changelog/` tracks only the most recently published `<tag>.md` across stable, beta and alpha releases. Each new portable package and the CNB mirror’s `main` branch include only that release’s notes. Earlier notes remain available under their Git tags and on GitHub Releases.

## Bilingual Release Notes

Every stable, beta and alpha release includes Simplified Chinese and English notes. **Commit the code, write and review the notes, then tag the release.** Use one UTF-8 file per tag. Keep the two level-three headings shown below. Use level-four headings to group changes as needed.

```markdown
### 更新日志

#### 问题修复

- 修复恢复默认设置后，重启应用仍沿用旧主题的问题（#12）。

### Release Notes

#### Bug fixes

- Resetting the app to its defaults now restores the system theme after a restart (#12).
```

1. Set `$tag` to the planned tag and generate a draft with the commands below. Review any existing draft in place. The script groups non-merge commits since the previous `v*` tag by type and supplies the same source summaries for both languages. It uses `HEAD` if the target tag does not exist yet.
2. **Rewrite and translate each entry for players.** Omit internal maintenance. Keep the features, fixes, issue references, limitations and upgrade steps aligned. Changes to `launcher/` add a full-package download reminder to both drafts. Include the same warning manually when the portable package layout changes.
3. Check and preview the notes. The check flags missing sections, missing body text and duplicated source lines. Review the two versions for accuracy and consistency. The script adds the prerelease notice and the download and comparison links.

```powershell
# Generate a draft only when the file is missing
if (-not (Test-Path -LiteralPath "changelog/$tag.md")) {
    .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --changelog-only --out "changelog/$tag.md"
}

# Run after writing both versions
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-bilingual
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --out "dev_tools/release-$tag.md"
Get-Content -LiteralPath "dev_tools/release-$tag.md"
```

Drafting, checking and previewing leave older notes in place. After reviewing the preview, run these commands before creating `$tag`.

```powershell
git fetch --tags origin
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --stage-changelog
git diff --cached
```

`--stage-changelog` checks both languages again, stages the new notes and removes older tracked version files from the working tree and index. It only handles version files directly under `changelog/` and leaves other untracked drafts alone. If an old tag is missing or its notes differ from the local copy, resolve the discrepancy before continuing.

Review the staged changes and commit the new notes and deletions together. Use `git commit --amend --no-edit` only for a new, unpushed commit created for this release. Otherwise, commit the notes separately. Check `HEAD` before tagging as shown below. CI repeats the check to catch missing or extra version files before packaging and mirror synchronization.

CI passes the generated `release_notes.md` to `softprops/action-gh-release` via `body_path`. When rebuilding historical release notes, the script checks the working tree first, then reads the original notes from the matching tag, including single-language notes. It falls back to commit history if both copies are missing.

## Release Artifact

Each tag publishes one file:

- `ok-nikke-win32-portable.zip`: the complete portable package. Extract anywhere and run `ok-nikke.exe` (administrator rights required; the UAC prompt shows "unknown publisher" until the exe is code-signed).

## Update Mechanism

In-app updates are fully handled by `update.py` (git tag semantics, upgrades and downgrades):

1. “Check for updates” runs `update.py --list-tags`. It returns a JSON list on success and reports query errors separately. Source checkouts can still check versions and download a package manually. Use `--dry-run` for an offline preview.
2. The app checks the portable directory before quitting. The updater repeats the check before writing files. It checks the version, launcher, bundled Python and Git, and the identity and status of an existing update repository. If it detects a development checkout, linked worktree or local changes, keep the original directory and extract a fresh package separately.
3. The updater waits for the previous process to exit, creates a Git baseline on the first run and resolves the fetched tag to a commit. When the dependency fingerprint changes or you pass `--force-pip`, it copies `Lib/site-packages` and `Scripts` into `python/.update-*` and installs the target dependencies there. Allow disk space for one extra copy of the dependencies and temporary installation files. Unchanged dependencies skip both steps. The updater runs `git checkout --no-overwrite-ignore --detach`, verifies the commit, swaps dependency directories and replaces the version files using temporary files in the same directory.
4. **Stable releases only**: prereleases (tags containing `-`, e.g. `v0.2.0-beta.1`) never raise the navigation badge and never appear in the version dropdown (see `is_prerelease` in `src/update_config.py`, which shares its rule with `update.py.version_key`); users who want a prerelease download it manually from the Release page. The dropdown lists the five most recent stable tags (`update_config.selectable_versions` / `MAX_VERSION_OPTIONS`), excluding the current version; selecting an older tag turns the button into "Downgrade".
5. **Release notes** appear in About. The app reads the installed version from the package, or the most recent local release in a source checkout. A newer or explicitly selected release appears alongside it. The app requests missing target notes from the selected update source only while About is visible. Chinese locales prefer Chinese. Other locales prefer English. If only one version is available, the app shows it in every locale. Both the portable package and the CNB mirror support this format.

**Release checklist** — When upgrading the framework, update `pyproject.toml`, run `uv lock` and `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt`, then commit both lock files with the release code. Leave `version.txt` and `version.txt.prev` out of Git. The build and updater manage them.

### If an update fails

Download and installation failures leave the original code and dependencies in place. If checkout, directory replacement, version writes or process creation fails, the updater restores the affected version files, dependency directories and Git commit. It restarts the old version only after confirming recovery. Pass `--no-relaunch` to skip automatic restarts. Settings and the gem budget database stay in `configs/` throughout the update.

Check `logs/update.log` and `configs/update_failed.json` for details. If rollback is incomplete, the updater keeps the staging directory and skips the restart. Keep the original folder and extract a full portable package elsewhere. Recovery covers errors the updater can catch. Power loss, forced termination and crashes after the new process starts are outside its scope.

## Adapt the Build Workflow

Edit `.github/workflows/build.yml` to change:

- the standalone Python version line (`STANDALONE_PYTHON`), git user info, repository URLs.
- the package name and the Release download links.

The workflow already declares `permissions: contents: write`; the CNB sync uses the `CNB_DEPLOY_TOKEN` repository secret.

## Publishing a New Version

Use the built-in `deploy` skill (`.agents/skills/deploy/`). For a manual release, run the checks and commit the code and notes as described above. Reuse the same `$tag` and confirm each command succeeds before continuing.

```powershell
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-release
if ($LASTEXITCODE -ne 0) { throw 'Release notes check failed' }
git tag -a $tag -m $tag
git push origin HEAD "refs/tags/$tag"
```

After a `v*` tag is pushed, GitHub Actions runs the tests, builds the portable zip and creates the GitHub Release; tags containing `-` (e.g. `v0.2.0-beta.1`) are marked as prereleases **and are never offered by the in-app update check** - prereleases are manual-download only.


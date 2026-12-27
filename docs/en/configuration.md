# App Configuration

For developers. App configuration lives in `src/config.py` and takes effect before `ok.OK(config)`. End users choose task switches and settings in the app's main window; no code changes are needed.

## App Info

| Key | Description |
| --- | --- |
| `gui_title` | Window title, currently `ok-nikke` |
| `gui_icon` | Window icon path; replacing `icons/icon.png` (and `icons/icon.ico`) while keeping the filename avoids config changes |
| `gui` | Qt window in logical pixels. Defaults to 1200 × 800 with a 900 × 600 minimum. Startup reduces the minimum to fit smaller available screen areas |
| `about` | Short disclaimer displayed on About |
| `supported_resolution` | Supported ratio (16:9), minimum resolution (1600×900), and `resize_to` targets for non-16:9 |
| `links` | Project, share, download and Quick Start links on About. English and Japanese use the English guide. Both Chinese locales use the Chinese guide |
| `version` | Taken from `version.txt` in the package root (written by the build, maintained by update.py); falls back to `"dev"` when absent |
| `screenshots_folder` | Screenshot output folder, cleared on every start |

## Runtime Target

This project **only enables the native Windows target** (the Windows client of Goddess of Victory: NIKKE). The package omits ADB dependencies. To enable another target, add the `adb` extra for `ok-script` or add `playwright` for the browser in `pyproject.toml`, then lock and export the dependencies again.

The `windows` section:

| Key | Current value | Description |
| --- | --- | --- |
| `exe` | `['nikke.exe']` | Game process name; the launcher starts or matches the window by it |
| `interaction` | `[SyntheticTouch]` | Input methods and priority; `SyntheticTouch` uses a synthetic touch pointer (WM_POINTER) to bypass the game's input filtering, requires the game window in the foreground, keyboard unsupported |
| `capture_method` | `['WGC', 'BitBlt_RenderFull', 'BitBlt']` | Capture methods and priority; WGC first to support background capture |
| `require_bg` | `True` | Require background capture capability |
| `check_hdr` / `force_no_hdr` | `False` | Prompt for / forbid running with AutoHDR |
| `start_timeout` | `120` | Time in seconds to wait for the game to become ready |

`SyntheticTouch` (synthetic touch pointer) limitations and system requirements:

- **System requirement**: Windows 10 1809 or later — the synthetic pointer APIs (`CreateSyntheticPointerDevice` / `InjectSyntheticPointerInput`) were introduced in this version.
- **Mouse/touch only**: keyboard (`send_key`, etc.) and the scroll wheel are not implemented; `scroll` is approximated by a touch drag.
- The app tries to bring the game to the foreground when starting a task. Losing focus pauses the task. Individual clicks never reclaim focus. Keep both the target and the touch anchor unobstructed.
- If the window changes, the target is covered, the system rejects input or a command times out, the backend stops the gesture, attempts to release active contacts and reports an error. **Expired commands are never replayed.** Check the game state before rerunning an action that may already have taken effect.
- **Uses the `WM_POINTER` message path**: only works for games that accept pointer/touch input; games that only read traditional mouse messages are not supported.

## Recognition

- `ocr`: uses `onnxocr` with the `onnxruntime` backend; switching back to OpenVINO requires installing `openvino` and setting `use_openvino` to `True` (the OpenVINO CPU backend accumulates memory per OCR input size).
- `template_matching`: points to `coco_feature_json` (`assets/coco_annotations.json`) plus default threshold/offset. Asset conventions are described in [Screen recognition & failure recovery](screen-and-recovery.md).

## Tasks and UI

- `onetime_tasks`: one-shot tasks started by the user, one entry per task class in `src/tasks/`.
- `trigger_tasks`: background periodic tasks, currently empty.
- `custom_tabs`: custom tabs; currently `DailyTab` from `src/ui/DailyTab.py` is registered.
- `custom_tasks`: disabled; release builds do not show the "Scripts"/"Templates" tabs.

Home, Tasks and Daily setup share task instances and execution state through `src/ui/task_state.py`. Task settings and completion records stay in the existing task configuration files. The app settings page uses the framework’s global options, theme and language settings. See [Task development](tasks.md) for daily group registration and display order.

## Framework Patches

`src/config.py` calls `src/patches.apply_all()` at the top, applying all ok-script monkey patches (launcher, runtime, task list, etc.) before `ok.OK(config)` is constructed.

- Extend or fix framework behavior only in `src/patches/`, registered in `apply_all()`; each patch's responsibility is documented in `src/patches/README.md`.
- Do not monkey-patch `ok.*` directly from tasks or other modules.

## Dependencies and Update Source

- The dependency source is `pyproject.toml`: `uv lock` produces `uv.lock`, and `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt` exports the shipped lock; `[tool.uv] exclude-dependencies` already drops the `pyside6-fluent-widgets -> pyside6` meta-package edge (only `pyside6-essentials` is installed). **When upgrading the framework (`ok-script`), bump `pyproject.toml` and re-run `uv lock` + `uv export`, and commit them with the tag** — in-app updates only reinstall dependencies when the requirements fingerprint changes.
- The release ships a single portable package; the update source and the dependency index are the runtime setting `configs/update.json` (`channel`: `auto`/`github`/`cnb`; `pip_index`: `auto`/`pypi`/`tuna`/`aliyun`/`tencent`), switchable under "About → App update". `auto` follows the system language (Chinese → CNB mirror / Tsinghua pip mirror, otherwise → GitHub / official PyPI). The implementation is `update.py` in the package root; see [Packaging and release](release.md).

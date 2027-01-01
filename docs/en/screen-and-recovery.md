# Screen Recognition & Failure Recovery

The unified constraint for task development: `NikkeBaseTask` (`src/tasks/NikkeBaseTask.py`) provides the three-layer skeleton "screen recognition + guarded navigation + failure recovery", all built on ok-script APIs. Detection data is centralized in `src/screens.py` (single source of truth); mechanics live in `NikkeBaseTask` (implementation split by responsibility into mixins under `src/tasks/base/`; the base class only composes them). The frame-level detection cache is transparent to callers: results are bit-identical to uncached detection.

## Screen Recognition

### Registering screens

Define all screens in `SCREENS` in `src/screens.py`. `NikkeBaseTask.__init__` loads the registry, including `lobby`. Do not call `register_screen()` in individual tasks.

Registration is **optional**: register only when you need to detect/wait for the screen (`is_screen`/`wait_screen`/`assert_screen`, or as a recovery target); transient overlays such as friends/mailbox and click-only simple tasks need no registration.

spec fields (defaults = current behavior; do not implement semantics that differ from the table):

| Field | Default | Semantics |
|---|---|---|
| `features` | `()` | coco template feature names; ALL must match (AND). Prefer these — cheaper and more stable than OCR; use OCR keywords only for pages without a stable template |
| `any_features` | `()` | Any-hit feature names; a single match counts as the feature check passing (OR); when combined with `keywords`, the AND rule applies on top. For icon-any-of "OR" semantics |
| `feature_box` | `None` | Optional match region (a coco region feature name, resolved to the current resolution), applies only to `any_features`; missing region falls back to full-screen matching |
| `keywords` | `()` | OCR keyword list; ANY hit matches (OR). Prefer bounding with `ocr_box` |
| `ocr_box` | `None` | OCR region: relative `[x, y, to_x, to_y]` or a coco region feature name; missing region falls back to full-screen OCR |
| `absent` | `[]` | Disambiguation features; any match fails the screen outright (for adjacent screens with overlapping feature subsets) |
| `priority` | `0` | Only affects `current_screen()` iteration order: descending priority, ties keep registration order |
| `min_frames` | `1` | Only applies to `wait_screen`/`assert_screen` polling: N consecutive poll hits required; `is_screen` stays single-frame |

### Detection API

| Method | Description |
| --- | --- |
| `current_screen()` | Detects the current screen on this frame, iterating in descending `priority`; returns the first match or `None` (useful for failure logs) |
| `is_screen(name)` | Single-frame check for the given screen |
| `wait_screen(name, time_out=10, raise_if_not_found=False)` | Waits until the screen is reached; `min_frames` consecutive-hit semantics apply here |
| `assert_screen(name, time_out=10)` | Asserts the screen, raising `WaitFailedException` on timeout (pairs with `try_step`) |

Region OCR (when `ocr_box` is a coco region name or a Box) always goes through `_ocr_region_upscaled` (`VisionMixin`): below 2560x1440, small regions are upscaled via `ocr_scale.upscale` (the single implementation of the upscale factor, shared with the event stage list) to the detector limit (at most 2x) before being handed to the engine, and the resulting boxes are mapped back to full-frame coordinates with `scale_box` — at low resolution, small title text loses strokes when read as-is (a real 1980x1114 frame read 「活动关卡」 as 「活动关十」, so the `wait_screen` settle window never completed and `transition` kept re-clicking). At or above the calibration resolution nothing is upscaled; full-screen and relative-coordinate forms have no resolved region size and are sent as-is. So `keywords` should use a prefix that reads reliably (e.g. 「活动关」, 「加成」) rather than the full phrase.

## Navigation

### Entry gate: `ensure_screen()`

At the start of a sub-flow, "make sure I'm on screen X" is always `ensure_screen()`, never the hand-written "`is_screen` shortcut + wait-for-lobby + find entry + click entry + assert" sequence:

```python
self.ensure_screen("ark", click_feature="ark", wait_confirm=10, after_sleep=1)

# When a missing entry means "nothing to do this cycle" (e.g. limited-time modes),
# provide an entry resolver (called only after the lobby is reached):
def find_entry():
    box = self._find_panel_entry("coop", panel)
    if box is None:
        self.log_info("未找到协同作战入口，视为已完成。")
    return box
if not self.ensure_screen("coop_page", entry=find_entry, wait_confirm=10, after_sleep=1):
    return  # missing entry returns False; the caller marks done
```

Behavior: already on / currently transitioning into the target -> return immediately (polls `wait_enter=5` per round, tolerating slide-in animations) -> dismiss popups and poll once more -> route: a positive `login_page` match or zero in-app evidence -> cold-start `wait_until_lobby_after_start`; in-app evidence -> `_recover_to_lobby` -> dismiss lobby popups -> with a click source, guarded `transition()` entry; without a click source (target is the lobby) -> tail `wait_screen` confirmation. Defaults to `raise_on_fail=True` (for `try_step` recovery); pass `raise_on_fail=False` at task starts for a graceful abort.

Short-circuit: when a single frame confirms "we are on the lobby and the target screen is not visible", both target-screen polls are skipped and the gate goes straight to the click edge — the `lobby` spec (`ark`+`lobby` icons) is mutually exclusive with every other registered screen, so no target-screen feature can be visible and both polls would only burn their full `wait_enter` timeout. Applies to gates that enter a sub-page from the lobby (`ensure_screen("ark")` / `("outpost")` / `("coop_page")` ...). The shortcut is disabled when the target screen *is* visible (during a slide-in the target feature may appear before the lobby icon is gone), and when `name == "lobby"`, where the lobby is the target itself.

Task-start lobby-siting is uniformly `ensure_screen("lobby")` (the lobby's "entry" is the cold-start procedural flow, not a click edge). The positive cold-start anchor `login_page` (TOUCH TO CONTINUE + `box_enter_game` region) is registered in `src/screens.py`.

### Transition edges: `transition()`

For any "click the entry -> confirm the target screen" edge, always use `transition()`, not the hand-written `wait_click_feature(...) + assert_screen(...)` pair:

```python
self.transition("tribe_tower", click_feature="ark_tribe_tower", wait_confirm=10, after_sleep=1)
self.transition("coop_page", box=coop_box, after_sleep=1)  # pass a pre-located box via box=
```

- Click source, pick one: `click_feature` (coco feature), `box` (box/region name), `click` (custom callable).
- If the target screen is not reached within `wait_confirm` seconds, the click is **retried in place**, up to `retry_click` times (default 2); on exhaustion it saves a failure screenshot and raises `WaitFailedException` carrying from/to context. Click waiting and confirm waiting share the `time_out` total budget; for long-loading edges such as entering battle, enlarge `wait_confirm`/`time_out`.

**Edges where it does not apply**:

- Dedicated battle-settlement edges (confirm/return clicks after `wait_battle_finish`);
- Loop-head re-confirmation asserts (keep `assert_screen` for those);
- Off-season entries whose entry is visible but closed (e.g. arena after the season ends): the target screen never appears after the click, so `transition` would falsely fail and trigger recovery. Instead, after the click, race "target screen vs closed-state signal" with `wait_until`; hitting the closed signal means nothing to do this cycle, and the task wraps up as "treated as done". See `ArkTask._click_entry_race_closed` / `_hit_season_end_banner`: the closed state uses a `re.Pattern` partial match (the framework compares plain strings for exact equality, and OCR text often carries trailing punctuation), and the OCR region is narrowed to the banner text block measured on a real frame (smaller means faster and a tighter poll); the banner appears right after the click and fades within about 2 s, so the race must pass `settle_time=0` and **must not sleep for a fixed time after the click** (a first frame outside the window means the re-click sleeps past the second window too). When you also have to tolerate "the entry animation has not finished, so the downstream judges the target screen from unrendered widgets" (e.g. reading a not-yet-rendered button as "no attempts left" and backing out), use a **non-blocking earliest-acceptance gate** (`screen_ready`) that only holds back the screen verdict, instead of one fixed sleep covering both concerns. Transient toast detection (e.g. the insufficient-funds toast in `ShopTask._buy_cell`) works the same way. Transient toast detection (e.g. the insufficient-funds toast in `ShopTask._buy_cell`) works the same way.

### Backing out level by level: `_back_through_screens()`

`_back_through_screens(*screens)` clicks `common_back` then asserts the reached screen for each level, walking back one level at a time (e.g. for "sub-page -> arena -> ark" pass `("arena", "ark")`). Use it for multi-level returns instead of hand-writing repeated "click common_back + assert" pairs.

## Failure Recovery

```python
self.try_step(step_fn, name=None, retries=2, recover=True, raise_on_fail=True) -> bool
```

Wraps a sub-flow entry method that starts from the lobby; a `WaitFailedException` raised inside (including its subclass `InterruptedByDialogException`) triggers the recovery protocol:

1. `save_failure_screenshot(tag)` saves the scene to `screenshots/failure/` (all failure screenshots go through it; `transition` and the sentinel call it internally — business code does not save elsewhere);
2. logs the failure;
3. `_recover_to_lobby()`: refresh frame -> `dismiss_all_popups(clear_condition=is_screen("lobby"))` -> click `common_home` back to the lobby -> `wait_for_lobby()` to confirm. It is a plain instance method; subtasks may override it to add recovery actions; never bypass it with hard-coded "click home by coordinates". A task's own modal popup (not registered as a screen, and with no `common_home`) must be closed inside that override, and the override must return `False` when it cannot be closed: `wait_for_lobby` only matches `ark`, so with the popup open (`ark` sits outside the panel and still matches) it falsely reports "back in the lobby", and `ensure_screen` then can neither confirm the lobby nor find in-app evidence, so it wrongly enters the cold-start wait (real incident: the 2026-10-13 daily wrap-up);
4. bounded retries (3 attempts in total by default); gives up early if recovery fails; after exhaustion, raises or returns `False` per `raise_on_fail`.

Key `dismiss_all_popups` semantics: **each pass tries to close one popup first; `clear_condition` is only checked on a pass where nothing could be closed** — under a dimming overlay the target screen's features may still match, and checking the condition first would falsely report "cleaned up".

### Granularity: wrap the entry method, one layer

The correct unit is the **entry method**: a sub-flow that starts from the lobby and completes its whole navigation and operations by itself. On failure it must recover to the lobby and re-run, so the wrapped step must be re-entrant from the lobby; internal steps depend on the entry method's navigation chain, and wrapping them individually only adds redundant recovery and lost context.

- Wrap each entry method **once** in `run()`; internal steps are **not** wrapped individually — any `WaitFailedException` bubbles up to the outer layer, and after returning to the lobby the whole entry method re-runs from the start.
- For steps that only need in-place retry (transient OCR/template jitter), use `recover=False` to retry without recovering to the lobby.
- Hand-written ad-hoc retry/recovery logic is forbidden.

## Long Waits & the Interrupt Sentinel

- For auto-battle completion, use `wait_battle_finish(time_out=240, check_interval=3, settle_time=2)`: throttled polling, detect-only; victory is detected by OCR of the ESC text within the `box_battle_finish_text` region, with `battle_finish_statistics` inside `box_battle_finish_bottom_right` as fallback; once stable it returns `("success", text_box)` (the clickable box is uniformly the `box_battle_finish_text` region) / `("failed", back)` / `(None, None)`, and follow-up actions belong to the caller. Never busy-poll long battle waits with `wait_feature`/`wait_ocr`.
- On each poll, `wait_battle_finish` checks the features and screens listed in `INTERRUPTS` in `src/screens.py`. A match saves a screenshot and raises `InterruptedByDialogException` for `try_step` to handle.
- The battle sync error detector checks for a white dialog background before reading the message with OCR. Recovery checks the message again on a fresh frame and clicks only if it finds exactly one high-confidence confirmation button below it.
- When you encounter a disconnect/maintenance/login-expired dialog on device: annotate it into coco -> add the feature name to `INTERRUPTS["features"]` -> add a case in `tests/TestBattleWait.py`.

## Popups & Transient Sub-Screens

- **Do NOT register modal popups such as friends/mailbox/notices/login rewards as screens** — they are a separate "what is blocking me" axis, handled by `dismiss_all_popups`/`close_overlay`.
- **Hook new popups only into `_try_close_one_popup`** (add `_close_xxx_popup` to `PopupsMixin` in `src/tasks/base/_popups.py`; each call advances one step, multi-step popups progress pass by pass via `dismiss_all_popups`): one hook covers cold start, recovery, and every sub-flow cleanup entry. Order by occlusion level, top layer first (rupee -> notice -> overlay -> login-reward panel); otherwise the lower layer's close button is clicked while the upper overlay is still up.
- **Close modal popups uniformly via `close_popup_by_blank(verify)`**: click the blank area outside the panel (default `_MODAL_BLANK_CLOSE_X/_Y`) plus a `verify` predicate — a "popup is closed" criterion that does not vary with panel skins (e.g. a screen feature disappearing, a criterion text disappearing); it re-clicks automatically when closing is not confirmed (the re-click loop lives in `_close_modal_by_click`, shared by blank clicks and back-button clicks). Panel skins change per period and the close button's look/position drifts with them, so template matching needs per-period upkeep; the area outside the panel is always covered by the modal overlay, so clicking blank is equivalent to clicking the overlay and immune to skins. `HarvestTask` closing the PASS modal uses it; the login-reward screen also has a full-page form (like the event check-in reward page, with no blank area outside to click), where `_close_daily_login_popup` clicks the back button when one is found (`_find_back_button`) and falls back to the blank click only when none is.
- **For popups whose skins change, only pick criteria that do not**: login rewards differ in style per period and the criterion only reads the "Claim All" text (OCR); claimable state is judged by the button background color — OCR only boxes the white text, so `is_feature_enabled` runs after expanding the box by `_DAILY_LOGIN_CLAIM_PAD`.
- **When the same text shows up on several panels, the task side declares the ownership**: "Claim All" is not unique to the login-reward panel (the event mission popup uses the same text in the same lower-screen band); a task owning such a panel must override `_other_claim_all_panel_present()` (`PopupsMixin` defaults to False), otherwise `_close_daily_login_popup` clicks it as if it were the login-reward panel.
- **Pace claiming by "the target popup/screen reappears", and require a stable window**: `dismiss_all_popups(clear_condition=...)` evaluates `clear_condition` on a single frame — while a reward overlay fades in, the target popup's features still match (CCOEFF is insensitive to a uniform dim) but the button is already dimmed, so a single-frame state check reads that fade-in frame as "nothing left to claim" and exits early with the overlay still up (real incident: the 2026-10-13 daily wrap-up, where the pre-close visibility check then timed out and the whole step failed and retried). The correct shape is "clear the overlay once per round (`pre_action`) + require the claimable state to hold for `settle_time` seconds", as in `DailyTask._claim_ready` / `EventTask._claim_mission_rewards`. Equally, never require "an overlay must appear": reward overlays are not guaranteed, and multi-stage claiming (the daily-mission tab claims points first and rewards second, in both event and normal missions) has no overlay at all in its first stage — requiring one turns a normal claim into a whole-sub-flow failure.
- **Do NOT register in-flow sequential sub-screens (tower-card/stage select, team composition) as screens** — they replace the parent screen, the parent features vanish, and the flow proceeds via features/coordinates; note these pages do not always have `common_home`.
- Before entering a flow, call `dismiss_all_popups` first, then detect screens; `_nav_*`-style entries keep the two-stage "refresh frame -> detect -> dismiss popups -> refresh -> detect again" pattern.
- `close_overlay` defaults to `require_click=True`: it must successfully click and close at least one overlay and raises `WaitFailedException` if none was clicked within the timeout; fault-tolerant flows such as recovery must pass `require_click=False`.
- Criterion feature geometry: prefer **top-bar/bottom-bar/edge** elements for criteria; avoid putting all criteria inside the typical modal-overlay region (x∈[400,2160], y∈[200,1150], 2560×1440 baseline; empirical values pending on-device calibration with friend/mailbox popups). Applies to newly registered screens and screens participating in global classification/recovery detection; screens asserted right after in-flow navigation are exempt. When a criterion falls inside the overlay region, prefer clearing the occluder **before** the verdict (the simulation-room overclock-update popup works this way — see `ArkTask._enter_simulation_room`: it covers the room emblem, and clearing it after the screen verdict means the verdict times out first and the clearing never runs); list the occluder alongside via `any_features` only when it cannot be cleared beforehand.

## Asset Resolution Baseline (2560x1440)

Use **2560×1440** as the baseline for debug screenshots, COCO annotations, and crops under `assets/template/`. The defaults for `find_scaled_template` are `ref_width=2560, ref_height=1440`. Scaling can change template scores and OCR results, so avoid debugging with low-resolution screenshots alone.

Exception: non-1440p assets technically work (coco scales by the source image's own dimensions; `find_scaled_template` accepts `ref_width`/`ref_height`), but the asset's original resolution must be remembered and declared explicitly.

### Testing at multiple resolutions

When adding or changing templates, OCR, button state detection, or click targeting, test offline at every size in `supported_resolution.resize_to` in `src/config.py`. The current minimum is 1600×900.

1. Keep the 2560×1440 game screenshot and scale it directly to 1920×1080 and 1600×900. Resize only the full frame. Let the task scale templates and detection regions for each resolution.
2. Replay the affected flow with the same screenshots at each size. Check screen detection, button states, and click targets. Cover both enabled and disabled states and verify that disabled buttons receive no clicks.
3. Record the results for each resolution. Identify any states that lack screenshots and distinguish screenshot replay and mocked actions from live game checks.

## Tests

- `tests/TestScreenRecovery.py`: screen-detection branches, `absent`/`any_features`/`priority`/`min_frames`, `transition()`, `try_step`, `dismiss_all_popups`, `_recover_to_lobby`. Update it when changing the recovery protocol or detection semantics; new concerns (cache, registry integrity, ...) get their own test file.
- `tests/TestFrameCache.py`: per-frame cache dedup and frame-change invalidation (including the `set_image` path).
- `tests/TestScreenRegistryIntegrity.py`: static check that every feature referenced by `SCREENS` exists in `assets/coco_annotations.json` (CI blocks coco drift).
- `tests/TestBattleWait.py`: battle polling and interrupt-sentinel fast-fail.
- Full verification MUST run one test file per process (`run_tests.ps1`); never run multiple test files in one command (the ok singleton cannot be rebuilt in-process and produces false failures).

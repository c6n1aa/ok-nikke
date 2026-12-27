# Task Development

Task classes live in `src/tasks/`:

- One-shot tasks inherit `NikkeBaseTask`.
- Background trigger tasks inherit `NikkeBaseTask` and the framework's `TriggerTask` (`class MyTriggerTask(NikkeBaseTask, TriggerTask)`).

Never inherit the framework's `BaseTask`/`TriggerTask` directly — `NikkeBaseTask` encapsulates screen recognition, navigation, failure recovery, completion state, and template scaling.

Starter templates:

- One-shot task: `src/tasks/MyOneTimeTask.py`
- Background trigger task: `src/tasks/MyTriggerTask.py`
- Base class and shared capabilities: `src/tasks/NikkeBaseTask.py` (implementation split by responsibility into mixins under `src/tasks/base/`; the base class only composes them)
- Task-level split example: `src/tasks/EventTask.py` (sub-flows split by responsibility into mixins under `src/tasks/event/`; the task class only composes them; constants live in `_const.py`)

## Write a Task

Task classes declare their UI through attributes; no manual widgets:

| Attribute | Description |
| --- | --- |
| `name` / `description` | Write the task name and description in Simplified Chinese. Translate only when requested. |
| `default_config` | Default values of config items |
| `config_type` | Widget type of each config item (drop-down, boolean, numeric, text, multi-select, etc.) |
| `done_keys` | Completion-state keys and periods, e.g. `{"harvest": "day"}`; pure orchestrator/debug tasks omit it |

Automation logic goes in `run()`. Prefer widget types supported by the upstream `ConfigItemFactory`. Add new types through `src/patches/` or an upstream change.

## Task Conventions

Read [Screen recognition & failure recovery](screen-and-recovery.md) before writing tasks. Core conventions:

- **Screens are registered centrally** in `SCREENS` in `src/screens.py`; never `register_screen` in a task's `__init__`.
- **Navigation** uses `transition()` (click entry → confirm arrival); **entry gates** use `ensure_screen()` (idempotent siting at sub-flow start).
- **Failure recovery** wraps the lobby-starting entry method with `try_step` **once**; internal steps are not wrapped individually, and no hand-written retry or back-to-lobby logic.
- **Template matching**: coco features use `find_feature`/`find_one` (scaled automatically by resolution); small templates under `assets/template/` must go through `find_scaled_template()`; never match an unscaled template directly.
- **Waits** hang on framework API parameters such as `after_sleep`/`time_out` instead of hand-written `self.sleep`; battle end uses `wait_battle_finish`, never `wait_feature`/`wait_ocr` busy-polling.
- **Popups** are cleared by the base class's `dismiss_all_popups`; new popups only hook `_try_close_one_popup`.

## Register a Task

Register the module path and class name in `src/config.py`:

```python
'onetime_tasks': [
    ['src.tasks.HarvestTask', 'HarvestTask'],
],
```

Register background tasks in `trigger_tasks` (currently empty). Standalone tasks keep framework cards. Registration order also determines command-line task numbers, so reordering can affect existing shortcuts.

### Add a daily group

1. Add the class and stable config key to `DailyTask.SUB_TASKS`, then update `default_config` and `config_description`. Tasks and Daily setup display groups in this order. The first group, Collect, runs in two phases so PASS follows mission rewards.
2. Add an icon to `TASK_ICONS` in `src/ui/common.py` and a summary to `task_summary()` in `src/ui/task_state.py`. Check that `is_completed()` respects enabled options. Map completion keys to labels in `src/ui/records.py` under `_LABELS`.
3. Generate controls from task metadata and translate display text with `tr()`. Keep stored values unchanged. Consult the [four-language glossary](../../i18n/glossary.md) first. Verify missing game terms on the relevant language Wikis and add them with sources as described in the [translation skill](../../.agents/skills/ok-script-i18n/SKILL.md).
4. Run `tests.TestGuiWorkbench`, `tests.TestGuiI18n` and the task tests in separate processes. Check individual runs, daily runs and existing settings.

## Debugging

```powershell
.\.venv\Scripts\python.exe main_debug.py
```

Debug mode provides screenshots, template-matching visualization, and annotation tools. Debug screenshots should use a 2560×1440 window, matching the asset baseline.

## Tests

Tests live under `tests/`, named `TestXxxTask.py` to match `src/tasks/XxxTask.py`, inheriting `ok.test.TaskTestCase` with `task_class` set, and fixing input frames with `self.set_image()`. Examples: `tests/TestShopTask.py`, `tests/TestArkTask.py` (covering success/skip/failure/already-done branches).

```powershell
.\.venv\Scripts\python.exe -m unittest tests.TestMain
.\run_tests.ps1   # full suite, one file per process
```

- Never touch the real environment: must-run methods like `wait_for_lobby` and `dismiss_all_popups` are intercepted with `patch.object` and asserted.
- Drive `while True`-style flows with finite `side_effect` sequences instead of looping mocks.

## AI-Assisted Development

Give `$nikke-task` your requirements, screenshots, or a [task brief](task_brief_template.md) to implement and register the task and add offline tests. Use `$ok-script-i18n` when you need translations.

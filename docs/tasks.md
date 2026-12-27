# 任务开发

任务类位于 `src/tasks/`：

- 一次性任务继承 `NikkeBaseTask`。
- 后台触发任务继承 `NikkeBaseTask` 与框架的 `TriggerTask`（`class MyTriggerTask(NikkeBaseTask, TriggerTask)`）。

不要直接继承框架的 `BaseTask`/`TriggerTask`——`NikkeBaseTask` 封装了界面识别、导航、失败恢复、完成状态与模板缩放。

起步模板：

- 一次性任务：`src/tasks/MyOneTimeTask.py`
- 后台触发任务：`src/tasks/MyTriggerTask.py`
- 基类与通用能力：`src/tasks/NikkeBaseTask.py`（实现按职责拆在 `src/tasks/base/` 下的 mixin，基类只做组合）
- 任务级拆分范例：`src/tasks/EventTask.py`（子流程按职责拆在 `src/tasks/event/` 下的 mixin，任务类只做组合；常量集中在 `_const.py`）

## 写一个任务

任务类通过属性声明 UI，不手写控件：

| 属性 | 说明 |
| --- | --- |
| `name` / `description` | 任务名与说明，直接写简体中文，仅按明确要求翻译 |
| `default_config` | 配置项默认值 |
| `config_type` | 配置项控件类型（下拉、布尔、数值、文本、多选等） |
| `done_keys` | 完成状态键与周期，如 `{"harvest": "day"}`；纯编排/调试任务不定义 |

自动化逻辑写在 `run()` 中。优先复用上游 `ConfigItemFactory` 支持的控件类型，新增类型通过 `src/patches/` 或上游适配。

## 任务开发约定

写任务前先读[界面识别与失败恢复](screen-and-recovery.md)，核心约定：

- **界面统一注册**在 `src/screens.py` 的 `SCREENS`，不在任务 `__init__` 里 `register_screen`。
- **导航**用 `transition()`（点入口 → 确认进入），**闸门**用 `ensure_screen()`（子流程开头就位）。
- **失败恢复**用 `try_step` 包「从大厅出发的入口方法」**一层**，内部步骤不逐个包，不手写重试或回大厅逻辑。
- **模板匹配**：coco 特征用 `find_feature`/`find_one`（按分辨率自动缩放）；`assets/template/` 小图必须经 `find_scaled_template()` 缩放后匹配，禁止未缩放模板直接匹配。
- **等待**优先挂在框架 API 的 `after_sleep`/`time_out` 参数上，不手写 `self.sleep`；战斗结束用 `wait_battle_finish`，不用 `wait_feature`/`wait_ocr` 忙轮询。
- **弹窗**由基类的 `dismiss_all_popups` 统一清理，新增弹窗只挂 `_try_close_one_popup`。

## 注册任务

在 `src/config.py` 中登记模块路径与类名：

```python
'onetime_tasks': [
    ['src.tasks.HarvestTask', 'HarvestTask'],
],
```

后台周期任务登记到 `trigger_tasks`（当前为空）。独立任务沿用框架任务卡。注册顺序还决定命令行任务编号，调整前注意兼容已有快捷方式。

### 加入日常

1. 在 `DailyTask.SUB_TASKS` 登记任务类和稳定的配置键，补齐 `default_config` 和 `config_description`。任务页和日常设置按这个列表排序。首项「收获」分两次执行，PASS 留到领取任务奖励后。
2. 在 `src/ui/common.py` 的 `TASK_ICONS` 和 `src/ui/task_state.py` 的 `task_summary()` 中补齐图标和摘要。检查 `is_completed()` 与开关是否一致，在 `src/ui/records.py` 的 `_LABELS` 中登记完成键的显示名。
3. 复用任务属性生成控件，用 `tr()` 翻译显示文本，保留原始配置值。翻译时先查[四语术语表](../i18n/glossary.md)。缺少的专有名词按[翻译技能](../.agents/skills/ok-script-i18n/SKILL.md)查对应语言 Wiki 并补表。
4. 分进程运行 `tests.TestGuiWorkbench`、`tests.TestGuiI18n` 和任务测试，检查单独运行、日常编排及旧配置读写。

## 调试

```powershell
.\.venv\Scripts\python.exe main_debug.py
```

Debug 模式提供截图、模板匹配结果可视化与标注工具。调试截图统一截取 2560×1440 窗口，与素材基准一致。

## 测试

测试放在 `tests/` 下，命名 `TestXxxTask.py` 对应 `src/tasks/XxxTask.py`，继承 `ok.test.TaskTestCase` 并设置 `task_class`，用 `self.set_image()` 固定输入帧。范例见 `tests/TestShopTask.py`、`tests/TestArkTask.py`（覆盖成功/跳过/失败/已完成跳过分支）。

```powershell
.\.venv\Scripts\python.exe -m unittest tests.TestMain
.\run_tests.ps1   # 全量，逐文件独立进程
```

- 不碰真实环境：`wait_for_lobby`、`dismiss_all_popups` 等必经方法用 `patch.object` 拦截并断言参数。
- `while True` 类流程用 `side_effect` 有限序列驱动，避免死循环。

## 用 AI 生成任务

将需求、截图或[任务简报](task_brief_template.md)交给 `$nikke-task`，由它实现任务、注册并补充离线测试。需要同步翻译时再使用 `$ok-script-i18n`。

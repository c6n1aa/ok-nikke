---
name: nikke-task
description: 在 ok-nikke 中新建、修改、排查或测试自动化任务。适用于任务注册、配置 UI、根据简报或截图实现 run()、OCR 和模板识别、导航恢复及完成状态。
---

# NIKKE 任务开发

从仓库根目录查找目标任务、相邻实现和对应测试。先确认入口界面、成功信号、可跳过条件和失败后的预期行为。按需查阅 [任务开发](../../../docs/tasks.md) 和 [任务简报](../../../docs/task_brief_template.md)。

## 任务类和注册

- 一次性任务参考 `src/tasks/MyOneTimeTask.py`。后台任务参考 `src/tasks/MyTriggerTask.py`，按 `NikkeBaseTask, TriggerTask` 顺序继承，明确 `_enabled` 默认值与 `trigger_interval`，只在实际处理后返回真值。
- 在 `src/config.py` 的 `onetime_tasks` 或 `trigger_tasks` 登记模块名和类名。日常分组和执行顺序见 `DailyTask.SUB_TASKS`。新增日常组时按[加入日常](../../../docs/tasks.md#加入日常)同步配置、图标、摘要、完成记录和测试。
- 先调用 `super().__init__()` 并转发构造参数，再设置 `name`、`description`、`default_config`、`config_description` 和 `config_type`。运行时从 `self.config` 读取。保留原有配置键、类型和内部状态，避免重置用户设置。
- 用任务属性生成 UI，不手写任务配置控件。先核对已安装框架的 `ConfigItemFactory` 是否支持所需类型。扩展走项目补丁或上游适配。
- 复杂任务按职责拆分，参考 `src/tasks/event/` 和 `EventTask.py`。已有通用能力优先复用 `src/tasks/base/`。

## 流程与完成状态

- 导航细节见 [界面识别与恢复](../../../docs/screen-and-recovery.md)。在 `SCREENS` 声明目标特征或限定区域的 OCR 关键词，中断条件查 `INTERRUPTS`。不要在任务构造器里注册界面。
- 参考 `DailyTask.run` 和 `ArkTask` 的入口方法。子流程用 `ensure_screen()` 就位，导航点击和到达确认合并为 `transition()`。只在能从大厅重新开始的入口使用 `try_step`，内部失败交给入口恢复。通用弹窗由 `dismiss_all_popups()` 处理。
- 必需步骤失败应保留失败信号。可选步骤允许未命中，检查返回值后明确跳过。循环写清退出条件，避免重复领取或消费。战斗用 `wait_battle_finish()` 检测结束，任务负责后续点击。
- 参考 `HarvestTask` 声明 `done_keys = {"harvest": "day"}`。用同一键和周期调用 `is_done` 和 `mark_done`，确认完成后再记录。基类提供 `is_completed()` 和 `clear_done_all()`，纯编排或调试任务不定义完成键。

## 画面识别与输入

- 先查已有调用和 COCO 的 `categories[].name`。标注的 `bbox` 对应图集，不能当作游戏点击坐标。用 `get_box_by_name` 获取已缩放区域，COCO 特征用 `find_one` 或 `find_feature`，独立小图走 `find_scaled_template`。导入 XAL 标注见 `scripts/import_xal.py`。缺失素材时说明需要的目标与区域，不编造特征名。
- OCR 尽量限定区域。字符串做精确匹配，部分匹配用正则。多个候选可用一次 `match` 列表，要求同时出现时对同一帧结果逐项判断。
- 优先点击已识别的框。根据用户截图估算坐标时，用游戏画面尺寸换算相对坐标，并在回复中说明依据。不要根据图集推断界面布局。
- 界面变化后先等待目标状态。单帧判断在同一帧内复用结果，轮询时用 `next_frame()` 刷新，已有等待 API 会自行取帧。减少独立 `self.sleep`，日志关注结果和失败原因。

## 离线测试

涉及模板、OCR、按钮判态或点击定位的改动，按[多分辨率验证](../../../docs/screen-and-recovery.md#多分辨率验证)逐档回放受影响的流程。说明各档结果，缺少截图时列出未验证的状态。

在 `tests/TestXxxTask.py` 继承 `ok.test.TaskTestCase`，设置 `task_class`，用 `self.set_image()` 固定画面。参考 `tests/TestShopTask.py` 和 `tests/TestArkTask.py`。按变更覆盖成功、跳过、失败、已完成跳过及恢复分支，检查点击参数与完成标记。按根目录 AGENTS.md 隔离外部操作和测试进程。

# ok-nikke 开发约定

本项目基于 PyPI 的 `ok-script` 2.x，自动化操作《胜利女神：NIKKE》Windows 客户端。以仓库源码和本地锁定版本的框架 API 为准。

## 通用规则

- 本地开发只用 PowerShell 7（`pwsh`）和 Python 3.12。缺少 `.venv` 时先运行 `uv sync`，用 `.\.venv\Scripts\python.exe` 执行脚本和测试。GitHub Actions 使用 `setup-python` 配置的解释器。
- 不修改已安装的依赖。框架扩展和运行时补丁只放在 `src/patches/`，新增补丁在 `apply_all()` 注册，职责见 [补丁说明](src/patches/README.md)。
- 仅使用 PySide6 Essentials。复用 `ok.ui.qt.common.design_system`，不新增 `.qss`、硬编码颜色或控件级 `setStyleSheet`。
- 不引入遥测、匿名统计、设备追踪或非必要上报。配置、任务记录、日志、截图和识别结果默认留在本地。
- 默认不写注释或说明性文档字符串。仅保留必要的来源链接、文档引用、跨模块调用约定和代码难以体现的关键限制。禁止逐行解释或复述代码。
- 临时脚本、调试文件和中间产物放 `dev_tools/`，不提交运行时产物。咨询库 `assets/db/advise.db` 从 `nikke-advise-data` 构建后导入。
- 提交前查看 `git log --no-merges -5 --format=%s` 和待提交差异。提交信息统一使用英文 Conventional Commits，例如 `fix(ark): handle the arena result dialog`。只提交本次指定的改动。

## 按需使用技能

- `nikke-task` 负责新建、修改和测试任务，包括根据截图或简报实现 `run()`。任务继承 `NikkeBaseTask`，基类能力改 `src/tasks/base/` 对应 mixin，保留 `NikkeBaseTask.py` 只做组合。
- `ok-script-i18n` 负责翻译与编译。任务 UI 源文用简体中文，持久化配置键保持稳定。仅在明确要求时做翻译，改动 `.po` 后必须编译 `.mo`。
  - 翻译或校对时先查[四语术语表](i18n/glossary.md)，按语境复用已有译名。表中缺少的游戏专有名词，先查对应语言的 NIKKE Wiki，核实后再补入表中并附来源链接。
- `deploy` 仅用于发版和创建版本标签。普通提交、推送和合并不触发发版。

## 更新日志

- 主分支的 `changelog/` 只保留最近一次发布的 `<tag>.md`，包括正式版和预发布版。旧日志从各自的 Git 标签读取，不改写历史标签。每份新日志依次用 `### 更新日志`、`### Release Notes` 分隔简体中文和英文，两版按相同顺序说明用户能感知的变化、关联问题及升级注意事项。
- 生成草稿后主动改写并翻译每条提交摘要，核对两版含义一致。不要直接复制英文提交记录充当中文正文。启动器或便携包布局变更时，两版都要说明需重新下载完整包。
- 运行 `release_notes.py --tag <tag> --check-bilingual` 并检查生成的 Release 正文。审校后用 `--stage-changelog` 自动暂存新日志和旧日志的删除，一起提交。打标签前用 `--check-release` 检查发布提交。完整命令见[发布文档](docs/release.md)。

## 任务与识别

- 界面集中注册在 `src/screens.py` 的 `SCREENS`。用 `transition()` 确认进入、`ensure_screen()` 就位、`try_step` 仅包一层子流程入口。禁止自行重试或回大厅，详见[导航与恢复](docs/screen-and-recovery.md)。
- 不覆写 `click_box`。等待优先用动作的 `after_sleep` 或等待 API 的 `time_out`。战斗结束用 `wait_battle_finish`。
- `assets/images/*.png` 是模板图集，禁止当作游戏截图解读或 OCR。特征名查 `assets/coco_annotations.json`，`assets/template/` 小图用 `find_scaled_template()` 缩放匹配。

## 验证与构建

- 新增或修改画面识别、点击定位时，按 `src/config.py` 的 `supported_resolution.resize_to` 逐档做[离线缩放验证](docs/screen-and-recovery.md#多分辨率验证)。当前用 2560×1440 原图和缩放后的 1920×1080、1600×900 截图验证受影响的流程。
- 测试不得操作真实窗口、抓取实时画面或访问外部服务。用固定输入，`patch.object` 拦截 `wait_for_lobby`、`dismiss_all_popups` 等真实操作并断言参数。被测流程内的 `sleep` 一律模拟，循环用有限的 `side_effect`。
- 按影响范围运行相关测试，例如 `.\.venv\Scripts\python.exe -m unittest tests.TestShopTask`。不改变行为的机械修改可免测。多文件必须逐文件独立进程，避免框架单例冲突。全量用 `.\run_tests.ps1`。
- 静态检查用 `.\.venv\Scripts\ruff.exe check .` 和 `.\.venv\Scripts\pyright.exe`。构建入口用 `.\.venv\Scripts\python.exe launcher\build.py`。
- 依赖改 `pyproject.toml`，运行 `uv lock` 后执行 `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt`。保留 PySide6 元包排除配置和 CI、更新器的 `pip install --no-deps`。

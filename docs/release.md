# 打包与发布

面向开发者。普通用户从 [GitHub Releases](https://github.com/c6n1aa/ok-nikke/releases) 下载便携包即可，见[快速开始](getting-started.md)。

## 发布形态

**单包**：`ok-nikke-win32-portable.zip`，解压即用。

包内结构：

```
ok-nikke/
├── ok-nikke.exe            # 入口 shim：自身提权(UAC) + 以包根为 cwd 拉起 python\pythonw.exe main.py
├── python/                 # python-build-standalone（可重定位，自带 pip），依赖装在其 Lib/site-packages
├── git/                    # MinGit（cmd/git.exe），供应用内更新 fetch/checkout
├── src/ assets/ icons/ i18n/ main.py main_debug.py update.py
├── version.txt             # 版本号（build 写、update.py 维护；不入 git）
└── configs/update.json     # 更新源（channel: auto|github|cnb）
```

- 依赖来源是 `requirements.txt`（**保留 `ok-script`/`pyappify`**）。
- 更新源出厂为 `auto`（按系统语言：中文 → CNB 镜像，其它 → GitHub），用户可在「关于 → 应用更新」切换。

[测试截图](development.md#测试截图)只在开发和 CI 测试时还原。CI 拒绝主分支跟踪 `tests/images/`，便携包和 CNB 镜像均从版本标签取文件。旧版便携包正常更新到拆分后的标签时，Git 会移除原来跟踪的截图。回退到包含截图的旧标签会恢复它们。历史 Git 对象可能仍占用磁盘，更新器不额外清理旧依赖。

## 发布相关文件

提交 PR 时，`.github/workflows/check.yml` 以只读权限检查依赖、静态分析、标注引用、活动解析、更新、发布说明与镜像同步。PR 和版本标签共用 `.github/actions/check`，校验 `uv.lock` 与交付依赖行，按锁定版本分别执行 Ruff 和 Pyright。只有推送 `v*` 标签才运行完整测试与发布流程。

- `.github/workflows/build.yml` 在推送 `v*` 标签后运行静态检查和逐文件测试，再准备内置 Python、依赖和 MinGit，写入版本与默认更新配置，编译入口程序，生成发布说明，同步 CNB，最后打包便携版并创建 GitHub Release。
- `.github/scripts/sync_cnb.py` 以发布标签的完整 Git 文件树为准，只将 `changelog/<tag>.md` 替换或补写为 CI 生成的发布说明。下一次发布会从 CNB 的 `main` 移除源码中已删除的文件，保留镜像提交历史和旧标签。未提交的构建产物不会同步。重复发布同名标签时，内容一致则跳过，内容不同则停止。
- `launcher/`：入口 shim 源码（`launcher.c` / `launcher.manifest` / `launcher.rc`）与构建脚本 `build.py`（MinGW 或 MSVC 自动探测）。改图标/提权行为后需重新发版——**入口 exe 与 `python/`、`git/` 都无法通过 git 更新**。
- `update.py` 用标准库实现应用内更新。拉取目标标签后，先按需执行 `pip install --no-deps`，再检出代码、写入版本号并重启应用。`--list-tags` 用于检查更新。
- `.github/scripts/release_notes.py`：Release 正文与更新日志生成（纯标准库）——默认输出完整 Release 正文，`--changelog-only` 只输出「更新日志」正文（`deploy` 生成 `changelog/<tag>.md` 用，见下节）。
- `changelog/<tag>.md` 提供 GitHub Release 的更新日志和应用内离线更新说明。

## 更新日志（Release 正文）

GitHub Release 的正文不再写死：CI 在创建 Release 前用 `.github/scripts/release_notes.py` 生成 `release_notes.md`，再以 `body_path` 交给 `softprops/action-gh-release`。规则：

- **先提交代码，再生成日志，最后打标签。** `deploy` 在打标签前运行 `release_notes.py --tag <tag> --changelog-only --out changelog/<tag>.md`。脚本只读取上一个标签到 `HEAD` 的已提交历史。检查日志后，仅可用 `git commit --amend --no-edit` 合入本次新建、尚未推送的发布提交。其他情况单独提交日志。
- CI 优先使用标签中的 `changelog/<tag>.md`。需要手写时使用面向玩家的简体中文，按需用 `#### 新功能`、`#### 性能优化`、`#### 问题修复` 分组，关联问题写成 `（#12）`，省略外层的 `### 更新日志` 标题。
- **自动生成回退**：`changelog/<tag>.md` 不存在时，CI 解析 `<上一个 tag>..<tag>` 的非 merge 提交并分节——`feat` 新功能、`fix` 问题修复、`perf` 性能优化、`revert`/`refactor` 等其他改动；`docs`/`chore`/`ci`/`test`/`build`/`style` 不单列（全部被过滤时兜底进「其他改动」）；标题带 `!` 或正文含 `BREAKING CHANGE` 的条目进「不兼容变更」节。上一个 tag 按仓库内的 `v*` tag 计算，首个版本写「首个版本发布。」。
- 两种模式都会附加：预发布说明（tag 含 `-`）、`下载说明`（便携 zip 链接）与「完整变更记录」compare 链接；区间内 `launcher/` 有改动时会提示重新下载完整包（入口 exe 无法通过应用内 git 更新交付；**包结构变化没有自动检测**，需人工加条目）——自动生成模式是一条引用块，`--changelog-only` 生成的文件里则是一条条目。
- 本地预览（不发版、不改远端；`release_notes.md` 已 gitignore，可放心写到仓库根）：

  ```powershell
  # 完整 Release 正文
  .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag v0.2.0 --out release_notes.md
  # 只生成 changelog 文件（deploy 用的那条命令；会覆盖同名文件）
  .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag v0.2.0 --changelog-only --out changelog/v0.2.0.md
  ```

## 发布产物

每个 tag 发布一个文件：

- `ok-nikke-win32-portable.zip`：完整便携包。解压到任意目录后运行其中的 `ok-nikke.exe`（需管理员权限；UAC 弹窗未签名时会显示「未知发布者」）。

## 更新机制

应用内更新完全由 `update.py` 完成（git tag 语义，支持升级与降级）：

1. 「检查更新」调用 `update.py --list-tags`。成功返回 JSON 列表，失败会提示原因。源码目录仍可查询版本和手动下载。`--dry-run` 只输出离线计划。
2. 应用在退出前检查便携包，`update.py --target <tag> --wait-pid <本进程>` 在写入前复核。首次更新检查版本、入口、内置 Python 与 Git 等文件，后续还检查更新仓库的身份及工作区状态。发现开发目录、外部工作树或本地修改时，请保留原目录，另行解压完整便携包。
3. 通过检查后等待旧进程退出，首次更新建立 Git 基线，再拉取目标标签。依赖指纹变化时先安装依赖，随后执行 `git checkout --no-overwrite-ignore <tag>` 并写入 `version.txt`。更新日志见 `logs/update.log`。
4. **只对正式版提示**：含 `-` 的预发布（如 `v0.2.0-beta.1`）不亮导航徽标、不进版本下拉（判定见 `src/update_config.py` 的 `is_prerelease`，与 `update.py` 的 `version_key` 同源）；需要试预发布的用户到 Release 页手动下载。版本下拉只列最近 5 个正式版（`update_config.selectable_versions` / `MAX_VERSION_OPTIONS`），排除当前版本，选中更旧的版本按钮变「降级」。
5. **更新说明**由「关于」页离线读取。`src/update_config.py` 从 `changelog/<tag>.md` 提取更新日志并转成纯文本。GitHub 标签缺少该文件时，通过 GitHub 更新的用户看不到日志。CNB 同步时会写入 CI 生成的发布说明。

**发布检查**　升级框架时同步修改 `pyproject.toml`，运行 `uv lock` 和 `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt`，将两份锁文件随发布代码提交。`version.txt` 和 `version.txt.prev` 由构建与更新流程维护，不入仓。

## 调整构建配置

如需调整发布配置，修改 `.github/workflows/build.yml`：

- 独立解释器版本线（`STANDALONE_PYTHON`）、Git 用户信息、仓库地址。
- 便携包名称与 Release 下载链接。

工作流已声明 `permissions: contents: write`。同步 CNB 需要仓库密钥 `CNB_DEPLOY_TOKEN`。

## 发布新版本

推荐使用仓库的 `deploy` 技能（`.agents/skills/deploy/`）。手动发布时先完成检查并按上文提交代码和日志，再将示例版本号替换为实际版本号，创建带注释的标签并推送。

```powershell
git tag -a v0.x.0 -m v0.x.0
git push origin HEAD refs/tags/v0.x.0
```

`v*` tag 推送后，GitHub Actions 会运行测试、打包便携 zip 并创建 GitHub Release；tag 名含 `-`（如 `v0.2.0-beta.1`）会被标记为 prerelease，**并且不会被应用内「检查更新」提示**——预发布只能从 Release 页手动下载。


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
├── src/ assets/ icons/ i18n/ changelog/ main.py main_debug.py update.py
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
- `update.py` 用标准库实现应用内更新。拉取目标标签后，先在临时目录按需执行 `pip install --no-deps`，再切换代码和依赖、写入版本号并重启应用。`--list-tags` 用于检查更新。
- `.github/scripts/release_notes.py` 只使用标准库。它生成双语草稿、检查中英文正文，并将定稿与下载和版本比较链接合并成 `release_notes.md`。
- `changelog/` 只跟踪最近一次发布的 `<tag>.md`，正式版、beta 和 alpha 共用这一规则。每个新便携包和 CNB 镜像的 `main` 只带本次日志。历史日志保留在各自的 Git 标签中，也可在 GitHub Releases 查看。

## 双语更新日志

每次发布正式版、beta 或 alpha 都要撰写简体中文和英文两版。**先提交代码，再生成并审校日志，最后打标签。** 每个版本只用一个 UTF-8 文件。两个三级标题固定为 `### 更新日志` 和 `### Release Notes`，各节内按需使用四级标题。示例格式如下。

```markdown
### 更新日志

#### 问题修复

- 修复恢复默认设置后，重启应用仍沿用旧主题的问题（#12）。

### Release Notes

#### Bug fixes

- Resetting the app to its defaults now restores the system theme after a restart (#12).
```

1. 将 `$tag` 设为计划发布的标签。运行下列命令生成草稿。已有手写文件时跳过生成，直接审校。脚本读取上一个 `v*` 标签到目标提交的非合并提交，新标签尚不存在时使用 `HEAD`。脚本按提交类型分组，为两个语言区提供相同的提交摘要作为写作素材。
2. **逐条改写并翻译。** 用玩家能看懂的语言说明影响，省略内部维护。两版的功能、修复、问题编号、限制及升级步骤应一一对应。修改 `launcher/` 时脚本会在两版附加重新下载完整便携包的提示。包布局变化时需要主动补上相同提示。
3. 运行双语检查和预览。检查会识别缺少语言区、缺少正文和重复的原文，语义和准确性由发版者核对。预发布提示、下载链接和版本比较链接由脚本添加。

```powershell
# 仅在草稿不存在时生成
if (-not (Test-Path -LiteralPath "changelog/$tag.md")) {
    .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --changelog-only --out "changelog/$tag.md"
}

# 撰写两版正文后检查和预览
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-bilingual
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --out "dev_tools/release-$tag.md"
Get-Content -LiteralPath "dev_tools/release-$tag.md"
```

草稿、双语检查和预览均不会清理旧日志。确认预览正确后，用尚未创建的 `$tag` 执行以下命令。

```powershell
git fetch --tags origin
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --stage-changelog
git diff --cached
```

`--stage-changelog` 重新检查双语正文，自动暂存新日志并删除、暂存已跟踪的旧版本日志。脚本只处理 `changelog/` 直属的版本文件，保留其他未跟踪的草稿。旧标签缺失或旧日志与标签内容不符时，先核实原因再继续。

核对暂存区，将新日志和旧日志的删除一起提交。仅可用 `git commit --amend --no-edit` 合入本次新建、尚未推送的发布提交，其他情况单独提交日志。打标签前按下文检查 `HEAD`。CI 会重复检查，防止缺少本次日志或夹带旧日志的提交进入打包和镜像同步流程。

CI 通过 `body_path` 将生成的 `release_notes.md` 交给 `softprops/action-gh-release`。重新生成历史版本的发布说明时，脚本优先使用工作区文件，其次读取对应标签中的原文（包括单语日志），两者都缺失时才从提交记录生成。

## 发布产物

每个 tag 发布一个文件：

- `ok-nikke-win32-portable.zip`：完整便携包。解压到任意目录后运行其中的 `ok-nikke.exe`（需管理员权限；UAC 弹窗未签名时会显示「未知发布者」）。

## 更新机制

应用内更新完全由 `update.py` 完成（git tag 语义，支持升级与降级）：

1. 「检查更新」调用 `update.py --list-tags`。成功返回 JSON 列表，失败会提示原因。源码目录仍可查询版本和手动下载。`--dry-run` 只输出离线计划。
2. 应用在退出前检查便携包，`update.py --target <tag> --wait-pid <本进程>` 在写入前复核。首次更新检查版本、入口、内置 Python 与 Git 等文件，后续还检查更新仓库的身份及工作区状态。发现开发目录、外部工作树或本地修改时，请保留原目录，另行解压完整便携包。
3. 更新器等待旧进程退出，首次更新建立 Git 基线，再拉取目标标签并锁定提交。依赖指纹变化或指定 `--force-pip` 时，更新器在 `python/.update-*` 中复制 `Lib/site-packages` 和 `Scripts` 并安装目标依赖。此时需要额外容纳一份依赖和安装临时文件。依赖未变时跳过复制和安装。更新器用 `git checkout --no-overwrite-ignore --detach` 切换并核对提交，再替换依赖目录，最后用同目录临时文件替换版本文件。
4. **只对正式版提示**：含 `-` 的预发布（如 `v0.2.0-beta.1`）不亮导航徽标、不进版本下拉（判定见 `src/update_config.py` 的 `is_prerelease`，与 `update.py` 的 `version_key` 同源）；需要试预发布的用户到 Release 页手动下载。版本下拉只列最近 5 个正式版（`update_config.selectable_versions` / `MAX_VERSION_OPTIONS`），排除当前版本，选中更旧的版本按钮变「降级」。
5. **更新日志**常驻「关于」页。当前版本的说明从包内读取，源码模式显示本地最近的版本。发现新版或主动选择其他版本时，会同时预览目标版本。仅在页面可见且缺少目标日志时向所选更新源请求。简体和繁体中文界面优先显示中文，其他界面优先显示英文，单语日志直接显示已有内容。兼容便携包内的日志和 CNB 的完整发布说明。

**发布检查**　升级框架时同步修改 `pyproject.toml`，运行 `uv lock` 和 `uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt`，将两份锁文件随发布代码提交。`version.txt` 和 `version.txt.prev` 由构建与更新流程维护，不入仓。

### 更新失败时

下载或安装失败时，原代码和依赖仍可用。切换代码、替换依赖、写入版本或创建新应用进程失败时，更新器依次还原已改动的版本文件、依赖目录和 Git 提交。确认恢复成功后才重新启动旧版。`--no-relaunch` 会跳过自动重启。配置和珠宝额度库保留在 `configs/`，不参与切换。

查看 `logs/update.log` 和 `configs/update_failed.json` 定位失败原因。若提示回滚未完成，更新器会保留临时目录并停止自动重启。请保留原目录，另行解压完整便携包。此机制只处理更新器能捕获的失败，不涵盖断电、强制结束更新进程或新应用进程启动后的崩溃。

## 调整构建配置

如需调整发布配置，修改 `.github/workflows/build.yml`：

- 独立解释器版本线（`STANDALONE_PYTHON`）、Git 用户信息、仓库地址。
- 便携包名称与 Release 下载链接。

工作流已声明 `permissions: contents: write`。同步 CNB 需要仓库密钥 `CNB_DEPLOY_TOKEN`。

## 发布新版本

推荐使用仓库的 `deploy` 技能（`.agents/skills/deploy/`）。手动发布时先完成检查并按上文提交代码和日志。沿用生成日志时的 `$tag`，逐步检查命令结果，成功后再执行下一步。

```powershell
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-release
if ($LASTEXITCODE -ne 0) { throw '发布日志检查失败' }
git tag -a $tag -m $tag
git push origin HEAD "refs/tags/$tag"
```

`v*` tag 推送后，GitHub Actions 会运行测试、打包便携 zip 并创建 GitHub Release；tag 名含 `-`（如 `v0.2.0-beta.1`）会被标记为 prerelease，**并且不会被应用内「检查更新」提示**——预发布只能从 Release 页手动下载。


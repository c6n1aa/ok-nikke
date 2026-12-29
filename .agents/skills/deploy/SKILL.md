---
name: deploy
description: 为 ok-nikke 创建并推送正式版、beta 或 alpha 的带注释版本标签，触发 GitHub Actions 发布。用于明确要求发版、deploy 或创建发布标签的场景。普通提交、推送和合并不使用此技能。
---

# 发布 ok-nikke

发布目标是 `origin`。用户指定仅本地时，在验证本地标签后停止。构建、上传便携包和同步 CNB 由 CI 完成。发布机制与兼容性见 [发布文档](../../../docs/release.md)。

## 发布前

1. 检查 `git status --short --branch`、待发差异、已暂存内容和将要推送的提交。遵循根目录 AGENTS.md 的英文提交规范。只纳入本次发布范围，避免夹带已有暂存项。范围不明确时先核实。
2. 检查依赖变更是否同步到 `uv.lock` 和 `requirements.txt`。保持包根目录 `update.py` 的 `--target`、`--list-tags`、`--wait-pid` 兼容旧包。
3. 依次运行以下命令。每步检查退出码，失败时先处理，不继续提交、打标签或推送。用户明确接受失败或跳过全量测试时，仍运行受影响的测试并说明未验证项。

```powershell
uv lock --check
.\.github\scripts\check_requirements.ps1
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\pyright.exe
.\run_tests.ps1
```

## 计算版本

`deploy` 默认使用 `release`，预发布改用 `beta` 或 `alpha`。预发布只提供手动下载。取回标签后用脚本同时核对本地和远端。查询失败不得猜测版本。

```powershell
git fetch --tags origin
$channel = 'release'
$tag = .\.venv\Scripts\python.exe .agents\skills\deploy\scripts\next_tag.py $channel --remote origin
```

确认脚本成功且 `$tag` 是单个新版本号。检查同名日志是否已有手写内容，避免覆盖。

## 提交与更新日志

1. 按文件暂存并检查 `git diff --cached`，创建本次发布提交，确认 `HEAD` 正确。没有待提交改动时，直接从已确认的发布目标生成日志，单独提交日志变更，不创建空提交。
2. 脚本只读取已提交历史。为正式版和预发布版生成双语草稿。同名文件已有内容时直接审校，保留手写条目。

```powershell
if (-not (Test-Path -LiteralPath "changelog/$tag.md")) {
    .\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --changelog-only --out "changelog/$tag.md"
}
```

3. 每次发版都主动撰写两版面向玩家的日志。保留 `### 更新日志` 和 `### Release Notes` 两个三级标题，先写简体中文，再写自然英文。按需用四级标题分组，省略内部变更。逐条核对功能、限制、问题编号和顺序，清除原始提交摘要。关联问题写作 `（#12）` 或 `(#12)`，确实解决时在提交正文使用 `Closes #12`。启动器或包布局变更时两版都要保留重新下载完整便携包的提示。
4. 执行以下命令，检查双语正文以及最终发布说明。草稿中的条目取自提交历史，脚本不负责翻译。遇到检查失败先修订，复查通过后再继续。

```powershell
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-bilingual
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --out "dev_tools/release-$tag.md"
Get-Content -LiteralPath "dev_tools/release-$tag.md"
```

5. 正式版、beta 和 alpha 都只保留本次发布的日志。审校通过后执行以下命令。脚本复查双语正文，核对旧日志与各自标签的内容，自动删除旧版日志并暂存新旧变更。若标签缺失或内容不符，先核实原因，不强制删除。保留其他未跟踪的草稿。

```powershell
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --stage-changelog
git diff --cached
```

6. 确认暂存区只有本次日志及旧日志的删除。若本节第 1 步创建了尚未推送的发布提交，用 `git commit --amend --no-edit` 合入。否则单独提交日志。禁止改写已推送的提交。

## 打标签与推送

逐步执行并验证。先检查 `git show --stat HEAD` 及 `git show "HEAD:changelog/$tag.md"`。运行 `--check-release` 确认提交中只有本次发布的双语版本日志，通过后再创建带注释标签。

```powershell
.\.venv\Scripts\python.exe .github\scripts\release_notes.py --tag $tag --check-release
if ($LASTEXITCODE -ne 0) { throw '发布日志检查失败' }
git tag -a $tag -m $tag
git rev-parse HEAD "refs/tags/$tag^{commit}"
```

两个提交哈希必须一致。仅本地发布到此为止。正常发布执行 `git push origin HEAD "refs/tags/$tag"`，核对远端分支和标签指向。遇到冲突或部分推送失败，先核对远端状态，不强推、不移动或删除已发布标签。

报告提交、标签、推送结果及 CI 状态。构建尚未结束时标明待完成。失败时检查对应工作流日志，重跑前先确认已有 Release 和 CNB 标签状态。

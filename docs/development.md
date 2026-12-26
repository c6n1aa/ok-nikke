# 开发环境

面向开发者：从源码运行、运行测试与开发文档地图。

## 从源码运行

本地开发使用 PowerShell 7 和 Python 3.12。运行 `uv sync` 创建项目虚拟环境。

```powershell
git clone https://github.com/c6n1aa/ok-nikke.git
cd ok-nikke
uv sync
```

依赖由 `uv` 管理：`uv sync` 按 `uv.lock` 建 `.venv`；`exclude-dependencies` 已剔除 `pyside6` 元包/addons，只装 `pyside6-essentials`。交付锁 `requirements.txt` 由 `uv export --no-dev` 生成，供 `update.py` 的应用内更新（仍用 `pip install --no-deps`）与 CI 包内解释器使用。

随后启动：

```powershell
.\.venv\Scripts\python.exe main_debug.py   # Debug 模式，含截图/标注等开发工具
.\.venv\Scripts\python.exe main.py         # 普通模式
```

## 运行测试

固定截图单独保存在 `test-images` 分支，开发时还原到 Git 忽略的 `tests/images/`。普通完整克隆可直接离线测试。全量入口会校验并补齐截图，单独运行截图测试时首次也会自动准备目录。

```powershell
.\.venv\Scripts\python.exe -m unittest tests.TestMain   # 单个测试文件
.\run_tests.ps1                                         # 全量，逐文件独立进程
```

全量必须逐文件独立进程执行：同一进程内连跑多个测试文件时，ok 单例无法重建，会产生假错误。

### 测试截图

[`prepare_test_images.py`](../scripts/prepare_test_images.py) 用 `IMAGE_TREE` 锁定截图内容，只读取本地 Git 对象。缺图时可手动补齐。若已有同名文件内容不同，先将本地版本移到别处，再运行脚本。

```powershell
.\.venv\Scripts\python.exe scripts\prepare_test_images.py
```

浅克隆可能缺少资源。当前快照也存在于主分支历史中，可先执行以下命令获取该版本，再运行准备脚本。测试本身不会联网。

```powershell
git fetch --no-tags --no-recurse-submodules --depth=1 origin eef8e2d7d9396417e5fa67acde9e90385021b72a
```

维护新截图时，用 `git worktree add ../ok-nikke-test-images test-images` 打开独立工作树。该分支根目录只放 PNG，文件名使用英文、数字、短横线或下划线。提交图片并确保远端可获取后，用 `git rev-parse 'test-images^{tree}'` 的结果更新 `IMAGE_TREE`，同步更新上面的浅克隆获取命令。不要将截图分支合并到主分支。

## 开发文档

环境就绪后，按需继续：

1. [应用配置](configuration.md)：运行目标、任务清单、自定义 Tab 与补丁入口。
2. [任务开发](tasks.md)：新增任务、注册任务与编写测试。
3. [界面识别与失败恢复](screen-and-recovery.md)：任务开发的核心约定，写任务前必读。
4. [任务简报模板](task_brief_template.md)：用简报驱动 AI 生成任务代码。
5. [打包与发布](release.md)：tag 触发的便携包发布流程。

仓库内置三个 Agent Skills，分别用于开发和测试任务（`nikke-task`）、翻译与编译词条（`ok-script-i18n`）和发布版本（`deploy`）。

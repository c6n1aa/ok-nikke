# src/patches — ok-script 猴子补丁

本目录集中存放所有针对 venv 内 `ok` 包的猴子补丁。**项目内任何其他代码都不得自行修补 ok 包**；新增补丁一律加到本目录对应主题模块，并在 `__init__.py` 的 `apply_all()` 中注册。

约定：

- 每个补丁模块只负责一个主题，暴露一个 `apply()`。仅供界面调用的控件适配模块不修改框架类。
- `apply_all()` 是唯一入口，在 `src/config.py` 顶部调用（早于 `ok.OK(config)` 构造），因此补丁在 GUI 初始化前生效。

## 各补丁说明

### numpy_threads.py

在加载 OpenCV、交互后端和其他补丁前初始化 NumPy，默认让 OpenBLAS 使用单线程，降低 Windows 进程的私有提交量。已有线程环境配置或 NumPy 已加载时跳过。临时变量在导入结束后移除，OCR 推理会话仍由 `ocr_threads.py` 单独配置。

### template_memory.py

包装 `ok.feature.FeatureSet.load_json`，只在读取本项目的 `assets/coco_annotations.json` 时按文件名和原图尺寸归并内存中的标注引用。保留原始图像表和磁盘文件。框架仍按需加载，切换分辨率时由框架重建裁片。通过 `template_matching.feature_processor` 把纯白定位框改为单像素的只读广播视图，保留尺寸、像素和坐标。其他特征保持原数组。

### wgc.py

普通 WGC 截图按 D3D 映射的行跨度读取 BGRA 像素，在解除映射前复制成连续数组。避免逐帧转换 ctypes 指针产生循环引用，保留框架的帧请求、同步和资源释放流程。HDR 和 BitBlt 不受影响。

### qt_gc.py

仅在 Qt 的 `App.exec()` 期间暂停 Python 自动循环回收，防止 WGC 等后台线程在分配对象时触发循环回收并销毁界面对象。Qt 主线程每秒检查一次 Python 3.12 的分代计数，超过阈值时执行回收。退出事件循环时恢复原状态。引用计数和无界面模式保持不变。

### basic_options.py

包装 `ok.util.GlobalConfig.create_basic_options`，为「设置 → 启动与连接」提供启动器路径和两个独立的启动开关。开关默认关闭，文件选择器默认打开桌面。

调高 `Trigger Interval` 默认值，隐藏 `Mute Game while in Background`、`Auto Resize Game Window`、`Kill Launcher After Start` 和 `Launch with DX11`，保留配置键与默认值。正式版额外隐藏 `Enable MCP Server`、`Use DirectML` 和 `Trigger Interval`。恢复软件默认设置会保留隐藏项。MCP 开发入口仍可用 `.\.venv\Scripts\python.exe -m ok mcp` 或 `--mcp`。

### notification_tab.py

将通知选项放入「软件设置」页。系统通知与活动结束提醒分别开关。其他通知渠道的配置保留在原文件中，界面继续隐藏。

### settings_tab.py 与 config_controls.py

`settings_tab.py` 将 `SettingTab` 的基础设置和通知交给 `src/ui/Preferences.py` 分组。「外观与语言」复用框架主题卡的单选按钮和语言卡的下拉框，沿用原配置和信号。高级区没有可见选项时自动隐藏。跳转到配置时会自动展开对应分组并滚动定位。

`config_controls.py` 是控件适配模块，由设置页和日常编辑器直接调用。复用框架的 `config_widget`。启动器选择与粘贴共用校验。购买清单沿用 `ModifyListDialog` 做增删和排序，仅在确认后保存，避免构造控件时过滤并回写旧值。

### start_controller.py

把 `ok.ui.qt.StartController.StartController` 替换为 `NikkeStartController`，其 `start_device` 流程：管理员检查 → 判断 `nikke.exe` 游戏主进程是否已在运行（若在运行则跳过启动器）→ 否则启动配置的启动器（`nikke_launcher.exe` 或 `.lnk`，自动解析）→ 在可配置区域内 OCR 找到并点击启动按钮（点完先观察 `LAUNCHER_CLICK_VERIFY_TIMEOUT` 秒：游戏窗口/进程出现、启动器退出或按钮不再被识别才算生效；按钮仍在说明首次识别的坐标已被界面移位作废，重新 OCR 定位后再点，最多 `LAUNCHER_CLICK_MAX_ATTEMPTS` 次）→ 等待游戏窗口和截图就绪。若未配置启动器且游戏未在运行，提示用户配置启动器或手动启动游戏。

工作台的「连接游戏」「启动并连接」和自动连接都调用无任务参数的 `start()`。仅连接时不调整窗口尺寸或主动置前游戏。连接成功后由主线程展示结果并跳到任务页。仅当游戏或启动器处于前台时才尝试收回焦点。等待对话框显示当前阶段和剩余时间，取消只终止本次连接，不关闭应用或已打开的游戏。

开启「启动游戏后自动启动日常」时，控制器把已注册的 `DailyTask` 交给框架原有的启动流程，设备检查成功后再入队。通过 `runtime.py` 跟踪的游戏进程识别同一进程内的暂停和恢复，避免重复执行。指定任务以及已在运行或排队的任务优先。断线后仍有排队任务时，追加任务不触发重连，由「继续队列」恢复执行。

包装 `check_device_error`（框架 `_wait_until_device_ready` 每轮唯一的闸门）：等待期间先还原被最小化的游戏窗口。最小化窗口的客户区是 0x0，会被框架 `find_hwnd` 的尺寸过滤掉（设备因此判定为未连接，`start_device` 于是走「游戏主进程已在运行」分支跳过启动器），`pos_valid` 也恒为 False，框架兜底用的 `resize_window` 走 `SetWindowPos`、实测同样还原不了最小化窗口（窗口仍停在 -32000,-32000）；而唯一会 `SW_RESTORE` 的 `_bring_game_window_to_front` 排在等待之后，永远走不到，启动流程只会在遮罩对话框后面空转到 `start_timeout`（表现为「点开始后应用卡住、倒计时在跑、迟迟连不上游戏」）。窗口句柄取 `HwndWindow` 跟踪到的那个，取不到（应用启动时游戏就已经最小化，`HwndWindow.hwnd` 一直是 0）时按进程名在 `find_all_visible_windows` 里兜底找最大的候选；仅在执行依赖前台的任务时用 `SW_RESTORE`，其余情况用 `SW_SHOWNOACTIVATE`。仅连接时，越界窗口居中也使用 `SWP_NOACTIVATE`。还原后立刻刷新窗口尺寸并重跑一次 `do_refresh`，最小化期间 WGC 取不到帧会降级成 BitBlt（拿不到 D3D 画面），必须按已还原的窗口重选一次截图方式。

任务启动前调整最小窗口尺寸，`_bring_game_window_to_front` 复用 `interaction_requires_foreground()` 判断是否需要置前。`SyntheticTouch`/`Pynput`/`PyDirect`/`ForegroundPostMessage` 依赖窗口前台，先调 `HwndWindow.bring_to_front()`；`Genshin`/`PostMessage` 后台可点击，跳过以保留后台运行能力。只用 `bring_to_front`，不用 `AttachThreadInput`（会把本线程与游戏线程的输入队列绑定，与 GUI 焦点争夺叠加会死锁）。

### ocr_threads.py

首次创建 OCR 引擎时，导入 ONNX Runtime 后立即调用 `disable_telemetry_events()`，早于模型加载和推理会话创建。OpenVINO 的遥测补丁由 `runtime.py` 单独处理。

包装 `TaskExecutor._create_ocr_lib`，在引擎创建前把 `onnxruntime.InferenceSession` 包一层，给会话设置 `intra_op_num_threads=4`、`inter_op_num_threads=1`、`session.intra_op.allow_spinning=0`。onnxruntime 默认按物理核数开 intra-op 线程池（det / rec 各一个）且默认开启自旋等待，实测 729×1440 区域单次 OCR：CPU 时间 2038ms、瞬时占用约 1000% → 738ms、约 320%，单次墙钟 200ms → 228ms。挂在 `_create_ocr_lib` 上是因为：onnxruntime 只在首次建引擎时导入（默认初始化在 `DefaultOCRInit` 线程），且缓存命中分支 `InferenceSession(cache_path, providers=...)` 不传 `sess_options`，包这个入口才能覆盖两个分支。直接调 `ONNXPaddleOcr(...)` 的脚本不受影响。

检测和识别会话通过 `session.use_env_allocators` 共享 ONNX Runtime 的 CPU 内存池。共享分配器只注册一次，注册失败时保留默认的独立内存池。仍在后台预热，沿用框架的引擎锁和失败重试。

### ocr_idle.py

检测和识别会话共用一个 `IdleArena`，只记录推理活动和空闲计时。整组任务结束且执行器连续空闲 60 秒后，用已有检测会话运行一次 32 × 32 全零输入，请求 ONNX Runtime 归还 CPU 内存池的闲置块。保留两个模型，每段空闲期最多执行一次。没有推理活动、分配器注册失败、后端或模型输入不兼容时跳过。

复用 `ok-script 2.0.22` 的 `TaskExecutor.next_trigger_delay()`，在执行器已找不到待运行任务时计算剩余等待时间，不创建线程或定时器。暂停、排队、独占、调试作业和新推理会打断计时。收缩前复查任务状态和唤醒序号，与其他线程的推理互斥。升级框架时需核对执行器的空闲分支、唤醒序号和模型会话接口，并运行 `TestOcrIdle` 和 `TestOcrIdleIntegration`。

### runtime.py

复用 `HwndWindow.do_update_window_size` 的轮询，按游戏窗口所属进程判断退出。主进程退出时暂停执行器、停止当前一次性任务、清除失焦恢复状态并释放旧窗口的截图资源，保留排队任务和启动路径。窗口先消失时继续跟踪原进程，允许同一进程重建窗口。无法读取进程信息时按窗口是否存在判断。框架原有的「游戏退出时关闭应用」选项仍由框架处理。

OpenVINO 遥测兜底（未装时跳过）；在 `HwndWindow.visible_monitors` 上注册焦点守卫：一次性任务运行期间游戏窗口失焦即暂停执行器（弹托盘通知），切回前台自动恢复（先经 `reset_scene` 丢弃暂停前的旧帧）。仅当交互方式依赖窗口前台（`SyntheticTouch`/`Pynput`/`PyDirect`/`ForegroundPostMessage`）时暂停，`PostMessage`/`Genshin` 可后台点击、不暂停，否则会抵消其后台运行能力。包装 `DeviceManager.set_interaction`：运行中切换交互方式后按新方式重判，若正被失焦暂停则解除（暂停态下不再取帧，没有回调能唤醒）。`interaction_requires_foreground()` 还被任务基类 `bring_game_to_front` 与启动控制器（`NikkeStartController._bring_game_window_to_front`）复用：可后台点击的交互方式下不抢占游戏窗口前台。后台 `TriggerTask` 不受影响；运行期间不会主动抢占前台。包装 `TaskExecutor.destroy` 并把 join 挂进 `atexit`/`threading._register_atexit`：等后台 `DefaultOCRInit` 线程（懒初始化 OCR、导入推理后端）收尾，否则进程退出得比它快时（跑得快的测试文件、启动后立刻退出的 GUI）主线程会卡在解释器终结阶段的全局 import 锁上，进程永不退出。只挂 `destroy` 不够——它跑在 TaskExecutor 线程上，主线程不等它，必须在主线程的退出阶段等。

### start_tab.py

工作台复用 `StartTab` 的连接卡、设备和截图列表、交互方式及排障按钮。启动按钮根据连接和任务状态切换动作，全局快捷键保留框架行为。进度按各组完成判定汇总，活动与 Raid 读取本地日历。正式版继续隐藏并关闭调试悬浮窗，调试版保留原开关。导出默认只包含日志，截图由用户主动选择。

### main_window.py

从源码运行时，非管理员进程连接游戏前会提示提权。用户确认后，主窗口同步调用 `ShellExecuteEx`，仅在 Windows 成功启动新进程后退出。取消授权时保留原窗口，启动失败时显示错误码。

将启动页的导航名称改为「工作台」，托盘菜单提供显示主窗口、运行控制和日志入口。恢复窗口位置时按与保存位置重叠面积最大的可用屏幕调整，支持负坐标。原屏幕断开时回到主屏幕可见区域。窗口最小尺寸受该屏幕的可用工作区限制，启动时若宽度不足则收起导航栏。

### startup_splash.py

包装 `App.do_show_main` 与 `Tab.__init__`，在主窗口构建期间显示启动画面（`src/ui/StartupSplash.py` 的 `StartupSplash`，基于框架 `BaseWindow`，无标题栏/置顶/不可缩放）：`MainWindow` 构造（开发机实测约 4 秒，占双击到出窗口的大头）期间没有事件循环，画面全靠补丁手动 `processEvents` 冲刷；每开始构造一个 tab 就按其类名推进一次进度与文案（`Tab` 是所有 tab 的公共基类），主窗口 `show()` 完成后关闭，构造抛异常时同样关闭（否则错误窗口会被启动画面盖住）。启动画面本身失败只记日志，不拖住启动流程；headless 路径不经过 `do_show_main`，不受影响。文案与进度常量见模块顶部。

### tasks_tab.py

在独立的 `OneTimeTaskTab` 中复用执行信息表，日常操作和单项任务行由 `src/ui/TaskBoard.py` 提供。其他脚本保留框架任务卡片。工作台和任务页将编辑操作定位到 `DailyTab` 的同一个编辑器，切换组时按需创建控件。

`src/ui/task_state.py` 按执行器共享状态，监听任务、连接、暂停和结束信号。结束结果自动被下一次运行替换。完成记录按各任务的日、周、月和活动标识处理，与恢复设置分开。

### language.py

处理设置页「语言」下拉、语言解析和词典生成，三处配合：

1. 包装 `SettingTab.__init__`，构造完成后从下拉里删除西语（`Español`）/韩语（`한국인`）两项。框架的 `texts` 与 `Language` 枚举按位置 zip，不能直接改 `texts`（会串位），只能构造后按 `itemData` 删除并同步 `optionToText`。
2. 包装 `ok.ui.qt.util.app.init_app_config`，在加载 Qt/Fluent 翻译前把 `cfg.language` **临时**替换为「实际生效语言」并在 `finally` 还原：显式选中被隐藏语言、或 `AUTO` 匹配不到保留语言时统一兜底英语（框架层无对应 `.qm` 与项目层无 gettext 词条都会退化为半翻译）。直接给 `ConfigItem.value` 赋值不落盘、不触发「重启生效」提示。
3. 包装 `ok.core.translation.update_po_file`：debug 模式「生成翻译文件」原本按框架 `Language` 枚举给全部 7 种语言各写一份 `ok.po`，这里只放行 `supported_locales()`（即下拉保留语言去掉 AUTO，当前为 `zh_CN`/`zh_TW`/`en_US`/`ja_JP`），避免 `i18n/` 里多出空目录。

原因：项目只提供上述四套 gettext 词条，任务字符串本身是简体中文（基准语种）；选西/韩会得到「框架外壳西/韩语 + 项目内容中文」的割裂界面，而语言默认值 `AUTO` 跟随系统、系统为西/韩时不选也会命中。

### about_update.py

把框架更新卡替换为 `src.ui.UpdateCard.NikkeUpdateCard`，配置由 `src/update_config.py` 提供。启动后延迟 3 秒检查更新。更新和降级前检查连接、执行与排队状态。关于页根据宽度排列链接和项目卡，保留 ok-script 与模板项目，手动下载直达 Releases。常见问题链接按当前生效语言打开中文或英文快速开始指南。

版本变动由 `version.txt` 和 `version.txt.prev` 判断，首次读取后消费 `.prev`。主窗口保留更新或降级后跳转「关于」的行为。常驻的「更新日志」卡片复用框架 `ChangeLogView`，同时承担首次启动后的版本变动说明。当前版本读取包内 `changelog/<tag>.md`，源码模式显示最近的本地发布。目标版本缺少本地日志时，仅在页面可见时向已选更新源异步读取，按来源和版本在内存中缓存。双语格式和回退规则见[发布文档](../../docs/release.md)。

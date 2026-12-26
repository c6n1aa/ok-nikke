# src/patches — ok-script 猴子补丁

本目录集中存放所有针对 venv 内 `ok` 包的猴子补丁。**项目内任何其他代码都不得自行修补 ok 包**；新增补丁一律加到本目录对应主题模块，并在 `__init__.py` 的 `apply_all()` 中注册。

约定：

- 每个模块只负责一个主题，暴露一个 `apply()`；
- `apply_all()` 是唯一入口，在 `src/config.py` 顶部调用（早于 `ok.OK(config)` 构造），因此补丁在 GUI 初始化前生效。

## 各补丁说明

### numpy_threads.py

在加载 OpenCV、交互后端和其他补丁前初始化 NumPy，默认让 OpenBLAS 使用单线程，降低 Windows 进程的私有提交量。已有线程环境配置或 NumPy 已加载时跳过。临时变量在导入结束后移除，OCR 推理会话仍由 `ocr_threads.py` 单独配置。

### template_memory.py

包装 `ok.feature.FeatureSet.load_json`，只在读取本项目的 `assets/coco_annotations.json` 时按文件名和原图尺寸归并内存中的标注引用。保留原始图像表和磁盘文件。框架仍按需加载，切换分辨率时由框架重建裁片。通过 `template_matching.feature_processor` 把纯白定位框改为单像素的只读广播视图，保留尺寸、像素和坐标。其他特征保持原数组。

### basic_options.py

包装 `ok.util.GlobalConfig.create_basic_options`：把与本项目无关的选项（`Mute Game while in Background`/`Auto Resize Game Window`/`Kill Launcher After Start`/`Launch with DX11`）在 `config_type` 上标记 `hidden` 隐藏（保留配置键与默认值，框架 `ConfigContentMixin` 跳过渲染）；调高 `Trigger Interval` 默认值，并把启动器路径配置行（「启动器路径」）注入「基础设置」顶部；文件选择框默认打开桌面目录由 `_patch_file_selector_initial_directory` 支持（`initial_directory: 'desktop'`）。正式版（`config['debug']` 为 `False`）额外隐藏 `Enable MCP Server`，MCP 开发入口仍可用 `.\.venv\Scripts\python.exe -m ok mcp` 或 `--mcp`。不要直接改 `ok.util.GlobalConfig`。

### notification_tab.py

包装 `ok.util.GlobalConfig.create_notification_options`，把通知全局配置的 `show_at_tab` 改为 `False`：MainWindow 不再为通知创建底部独立 tab，`SettingTab` 会把它作为可展开卡片收进「软件设置」页；同时把系统通知以外的全部渠道配置项（Discord/Telegram/企业微信/QQ 等）在 `config_type` 上标记 `hidden` 隐藏（保留配置键与默认值，`NotificationManager` 各渠道默认 `False` 即禁用，与缺键等价）并改写卡片描述。

### start_controller.py

把 `ok.ui.qt.StartController.StartController` 替换为 `NikkeStartController`，其 `start_device` 流程：管理员检查 → 判断 `nikke.exe` 游戏主进程是否已在运行（若在运行则跳过启动器）→ 否则启动配置的启动器（`nikke_launcher.exe` 或 `.lnk`，自动解析）→ 在可配置区域内 OCR 找到并点击启动按钮（点完先观察 `LAUNCHER_CLICK_VERIFY_TIMEOUT` 秒：游戏窗口/进程出现、启动器退出或按钮不再被识别才算生效；按钮仍在说明首次识别的坐标已被界面移位作废，重新 OCR 定位后再点，最多 `LAUNCHER_CLICK_MAX_ATTEMPTS` 次）→ 等待游戏窗口出现 → 调整到最小窗口尺寸 → 按交互方式把游戏窗口置前。没有直接启动回退：若未配置启动器且游戏未在运行，提示用户配置启动器或手动启动游戏。

包装 `check_device_error`（框架 `_wait_until_device_ready` 每轮唯一的闸门）：等待期间先还原被最小化的游戏窗口。最小化窗口的客户区是 0x0，会被框架 `find_hwnd` 的尺寸过滤掉（设备因此判定为未连接，`start_device` 于是走「游戏主进程已在运行」分支跳过启动器），`pos_valid` 也恒为 False，框架兜底用的 `resize_window` 走 `SetWindowPos`、实测同样还原不了最小化窗口（窗口仍停在 -32000,-32000）；而唯一会 `SW_RESTORE` 的 `_bring_game_window_to_front` 排在等待之后，永远走不到，启动流程只会在遮罩对话框后面空转到 `start_timeout`（表现为「点开始后应用卡住、倒计时在跑、迟迟连不上游戏」）。窗口句柄取 `HwndWindow` 跟踪到的那个，取不到（应用启动时游戏就已经最小化，`HwndWindow.hwnd` 一直是 0）时按进程名在 `find_all_visible_windows` 里兜底找最大的候选；还原按交互方式选命令（依赖前台用 `SW_RESTORE`，可后台点击用 `SW_SHOWNOACTIVATE` 不抢焦点），还原后立刻刷新窗口尺寸并重跑一次 `do_refresh`：最小化期间 WGC 取不到帧会降级成 BitBlt（拿不到 D3D 画面），必须按已还原的窗口重选一次截图方式。

启动前的置前（`_bring_game_window_to_front`）复用 `interaction_requires_foreground()`：`SyntheticTouch`/`Pynput`/`PyDirect`/`ForegroundPostMessage` 依赖窗口前台，先调 `HwndWindow.bring_to_front()`；`Genshin`/`PostMessage` 后台可点击，跳过以保留后台运行能力。只用 `bring_to_front`，不用 `AttachThreadInput`（会把本线程与游戏线程的输入队列绑定，与 GUI 焦点争夺叠加会死锁）。

### ocr_threads.py

首次创建 OCR 引擎时，导入 ONNX Runtime 后立即调用 `disable_telemetry_events()`，早于模型加载和推理会话创建。OpenVINO 的遥测补丁由 `runtime.py` 单独处理。

包装 `TaskExecutor._create_ocr_lib`，在引擎创建前把 `onnxruntime.InferenceSession` 包一层，给会话设置 `intra_op_num_threads=4`、`inter_op_num_threads=1`、`session.intra_op.allow_spinning=0`。onnxruntime 默认按物理核数开 intra-op 线程池（det / rec 各一个）且默认开启自旋等待，实测 729×1440 区域单次 OCR：CPU 时间 2038ms、瞬时占用约 1000% → 738ms、约 320%，单次墙钟 200ms → 228ms。挂在 `_create_ocr_lib` 上是因为：onnxruntime 只在首次建引擎时导入（默认初始化在 `DefaultOCRInit` 线程），且缓存命中分支 `InferenceSession(cache_path, providers=...)` 不传 `sess_options`，包这个入口才能覆盖两个分支。直接调 `ONNXPaddleOcr(...)` 的脚本不受影响。

检测和识别会话通过 `session.use_env_allocators` 共享 ONNX Runtime 的 CPU 内存池。共享分配器只注册一次，注册失败时保留默认的独立内存池。仍在后台预热，沿用框架的引擎锁和失败重试。

### ocr_idle.py

检测和识别会话共用一个 `IdleArena`，只记录推理活动和空闲计时。整组任务结束且执行器连续空闲 60 秒后，用已有检测会话运行一次 32 × 32 全零输入，请求 ONNX Runtime 归还 CPU 内存池的闲置块。保留两个模型，每段空闲期最多执行一次。没有推理活动、分配器注册失败、后端或模型输入不兼容时跳过。

复用 `ok-script 2.0.22` 的 `TaskExecutor.next_trigger_delay()`，在执行器已找不到待运行任务时计算剩余等待时间，不创建线程或定时器。暂停、排队、独占、调试作业和新推理会打断计时。收缩前复查任务状态和唤醒序号，与其他线程的推理互斥。升级框架时需核对执行器的空闲分支、唤醒序号和模型会话接口，并运行 `TestOcrIdle` 和 `TestOcrIdleIntegration`。

### runtime.py

OpenVINO 遥测兜底（未装时跳过）；在 `HwndWindow.visible_monitors` 上注册焦点守卫：一次性任务运行期间游戏窗口失焦即暂停执行器（弹托盘通知），切回前台自动恢复（先经 `reset_scene` 丢弃暂停前的旧帧）。仅当交互方式依赖窗口前台（`SyntheticTouch`/`Pynput`/`PyDirect`/`ForegroundPostMessage`）时暂停，`PostMessage`/`Genshin` 可后台点击、不暂停，否则会抵消其后台运行能力。包装 `DeviceManager.set_interaction`：运行中切换交互方式后按新方式重判，若正被失焦暂停则解除（暂停态下不再取帧，没有回调能唤醒）。`interaction_requires_foreground()` 还被任务基类 `bring_game_to_front` 与启动控制器（`NikkeStartController._bring_game_window_to_front`）复用：可后台点击的交互方式下不抢占游戏窗口前台。后台 `TriggerTask` 不受影响；运行期间不会主动抢占前台。包装 `TaskExecutor.destroy` 并把 join 挂进 `atexit`/`threading._register_atexit`：等后台 `DefaultOCRInit` 线程（懒初始化 OCR、导入推理后端）收尾，否则进程退出得比它快时（跑得快的测试文件、启动后立刻退出的 GUI）主线程会卡在解释器终结阶段的全局 import 锁上，进程永不退出。只挂 `destroy` 不够——它跑在 TaskExecutor 线程上，主线程不等它，必须在主线程的退出阶段等。

### start_tab.py

包装 `ok.ui.qt.start.StartTab.StartTab.__init__`：正式版（非 `config['debug']` 启动）在构建完成后把底部「Debug」卡片里的调试悬浮窗开关（`overlay_switch`，Enable/Disable Boxes）隐藏，并显式关掉持久化的 `_ok` 配置 `use_overlay`（框架 `initialize_overlay` 在 UI 构建之后才执行，只看配置，不清就会在正式版里冒出标记框悬浮窗且无入口关闭）；卡片本身保留，导出日志、打开安装目录/截图目录/日志目录、查看日志、OCR 这些排障入口正式版照常可用。开关只隐藏不销毁（框架后续仍会读写它的状态），debug 模式（`main_debug.py`）完全不动。ok-script 2.0.6 起原「调试悬浮窗」卡片已并入 Debug 卡片，锚点为 `overlay_switch`。

### startup_splash.py

包装 `App.do_show_main` 与 `Tab.__init__`，在主窗口构建期间显示启动画面（`src/ui/StartupSplash.py` 的 `StartupSplash`，基于框架 `BaseWindow`，无标题栏/置顶/不可缩放）：`MainWindow` 构造（开发机实测约 4 秒，占双击到出窗口的大头）期间没有事件循环，画面全靠补丁手动 `processEvents` 冲刷；每开始构造一个 tab 就按其类名推进一次进度与文案（`Tab` 是所有 tab 的公共基类），主窗口 `show()` 完成后关闭，构造抛异常时同样关闭（否则错误窗口会被启动画面盖住）。启动画面本身失败只记日志，不拖住启动流程；headless 路径不经过 `do_show_main`，不受影响。文案与进度常量见模块顶部。

### tasks_tab.py

把日常任务卡片置顶到任务 tab 顶部，其下插入 `HorizontalSeparator` 分割线（`ExpandCardLayout` 增加了 `insertWidget(index, widget)` 辅助方法用于放置分割线）；`TaskCard` 把日常卡片展开区过滤到只剩一行标准 `button` 配置行（`DailyTask.DAILY_SETTINGS_BUTTON_KEY`，回调 `DailyTask.open_daily_settings` 切换到日常设置 tab），并给 `done_keys` 非空的任务卡片注入「重置完成状态」按钮。

### language.py

处理设置页「语言」下拉与语言解析，两处配合：

1. 包装 `SettingTab.__init__`，构造完成后从下拉里删除西语（`Español`）/韩语（`한국인`）两项。框架的 `texts` 与 `Language` 枚举按位置 zip，不能直接改 `texts`（会串位），只能构造后按 `itemData` 删除并同步 `optionToText`。
2. 包装 `ok.ui.qt.util.app.init_app_config`，在加载 Qt/Fluent 翻译前把 `cfg.language` **临时**替换为「实际生效语言」并在 `finally` 还原：显式选中被隐藏语言、或 `AUTO` 匹配不到保留语言时统一兜底英语（框架层无对应 `.qm` 与项目层无 gettext 词条都会退化为半翻译）。直接给 `ConfigItem.value` 赋值不落盘、不触发「重启生效」提示。
3. 包装 `ok.core.translation.update_po_file`：debug 模式「生成翻译文件」原本按框架 `Language` 枚举给全部 7 种语言各写一份 `ok.po`，这里只放行 `supported_locales()`（即下拉保留语言去掉 AUTO，当前为 `zh_CN`/`zh_TW`/`en_US`/`ja_JP`），避免 `i18n/` 里多出空目录。

原因：项目只提供上述四套 gettext 词条，任务字符串本身是简体中文（基准语种）；选西/韩会得到「框架外壳西/韩语 + 项目内容中文」的割裂界面，而语言默认值 `AUTO` 跟随系统、系统为西/韩时不选也会命中。

### about_update.py

替换框架基于 pyappify 启动器的更新 UI 为本项目实现：`AboutTab.UpdateCard` 换成 `src.ui.UpdateCard.NikkeUpdateCard`；`get_startup_version_change` 换成基于 `version.txt`/`version.txt.prev` 的实现（首次调用即消费 `.prev` 文件），卡片正文是本次更新的**更新说明**——读包内 `changelog/<tag>.md`（随 tag 提交，CNB 镜像由 CI 补写，纯本地读取、不联网）；该文件不存在时正文留空，由替换后的 `ChangeLogView` 与包装的 `AboutTab.add_card` 把整张卡片收起；启动自检延迟由框架默认 30 秒改为 3 秒（`update_check_delay_ms`）；包装 `AboutTab.__init__`，构建完成后把「其他项目」卡片裁剪到只剩 `KEEP_PROJECT_URLS` 里的两项（ok-script 与 ok-script 模板项目，按 URL 匹配、忽略大小写与结尾斜杠），其余卡片从网格布局摘掉并销毁后按两列重排（只 `setVisible(False)` 会留下空位）。依赖 `src/update_config.py`。

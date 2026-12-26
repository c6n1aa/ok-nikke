# 受控的 venv ok-script 猴子补丁统一集中在这里。
# 约定：
# - 每个补丁按主题放进一个模块，模块暴露 apply() 应用自身补丁；
# - apply_all() 是唯一入口，在 src/config.py 顶部调用（早于 ok.OK(config) 构造）；
# - 项目内任何其他代码都不得自行修补 ok 包，新增补丁一律加到这里的对应模块，
#   不要手写自定义控件/到处散落补丁。
from src.patches import numpy_threads


def apply_all():
    numpy_threads.apply()  # 其他补丁导入 OpenCV 和 ok.device 时就会加载 NumPy。
    from src.patches import (
        about_update,
        basic_options,
        language,
        notification_tab,
        ocr_idle,
        ocr_threads,
        runtime,
        start_controller,
        start_tab,
        startup_splash,
        tasks_tab,
        template_memory,
    )

    template_memory.apply()
    basic_options.apply()   # 基础设置注入启动器路径等选项，需在 Config 加载磁盘配置前生效
    notification_tab.apply()  # 通知配置并入「软件设置」页，去掉独立的通知 tab
    runtime.apply()         # 运行时补丁：遥测兜底 + 任务执行期间失焦自动暂停、回前台恢复
    ocr_threads.apply()     # OCR 线程：onnxruntime 会话固定 4 线程、关自旋
    ocr_idle.apply()        # 整组任务空闲 60 秒后归还共享 CPU 内存池中的闲置块
    start_controller.apply()  # 替换 StartController 为启动器自动化版本
    start_tab.apply()       # 截图方式 tab：正式版保留「Debug」排障卡片，隐藏调试悬浮窗开关
    startup_splash.apply()  # 启动画面：主窗口构建期间显示进度，避免双击后长时间无反馈
    tasks_tab.apply()       # 任务列表：日常卡片置顶/分割线/只留跳转日常设置按钮
    language.apply()        # 语言：下拉隐藏西语/韩语，AUTO 命中不了时兜底英语
    about_update.apply()    # 「关于/更新」页：换成 ok-nikke 自己的更新卡片（去掉 pyappify 依赖）

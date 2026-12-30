# src/config.py 在创建 ok.OK 前调用 apply_all()，补丁职责见 src/patches/README.md。

from src.patches import numpy_threads


def apply_all():
    numpy_threads.apply()  # 其余补丁可能在导入时加载 NumPy。
    from src.patches import (
        about_update,
        basic_options,
        language,
        main_window,
        notification_tab,
        ocr_idle,
        ocr_threads,
        qt_gc,
        runtime,
        settings_tab,
        start_controller,
        start_tab,
        startup_splash,
        tasks_tab,
        template_memory,
        wgc,
    )

    template_memory.apply()
    wgc.apply()
    qt_gc.apply()
    basic_options.apply()
    notification_tab.apply()
    runtime.apply()
    ocr_threads.apply()
    ocr_idle.apply()
    start_controller.apply()
    start_tab.apply()
    startup_splash.apply()
    tasks_tab.apply()
    language.apply()
    settings_tab.apply()
    about_update.apply()
    main_window.apply()

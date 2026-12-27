from ok import og


def tr(text: str, **values) -> str:
    translated = og.app.tr(text) if og.app is not None else text
    return translated.format(**values) if values else translated


def task_label(label: str) -> str:
    if label.startswith("活动 "):
        event = label.removeprefix("活动 ")
        if event.endswith(" 小游戏"):
            return tr("活动 {event} 小游戏", event=event.removesuffix(" 小游戏"))
        return tr("活动 {event}", event=event)
    return tr(label)


def task_info_text(text: str) -> str:
    label, sep, result = text.rpartition(" · ")
    if sep and result in ("已完成", "无需执行", "已跳过", "暂未支持", "未完成", "执行失败"):
        return f"{task_label(label)} · {tr(result)}"
    return tr(text)

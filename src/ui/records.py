from collections import defaultdict
from dataclasses import dataclass

from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.widget.Tab import Tab
from PySide6.QtCore import QSignalBlocker
from qfluentwidgets import CheckBox, MessageBoxBase, PushButton, StrongBodyLabel, SubtitleLabel

from src.tasks.event._const import _EVENT_KEY_PREFIX, _PER_EVENT_FLOWS, event_done_key, event_identity
from src.ui.common import caption, line
from src.ui.i18n import tr

_LABELS = {
    "harvest": "友情点与邮箱", "pass": "PASS", "outpost_defense": "前哨基地歼灭",
    "cash_shop_stepup": "STEP UP", "cash_shop_daily": "每日礼包",
    "cash_shop_weekly": "每周礼包", "cash_shop_monthly": "每月礼包",
    "shop_general": "普通商店", "shop_arena": "竞技场商店", "shop_recycling": "废铁商店",
    "recruit": "招募", "bulletin_board": "派遣", "advise": "咨询", "brief_encounter": "突发剧情",
    "tribe_tower": "企业塔", "simulation": "模拟室", "interception": "拦截战", "rookie_arena": "新人竞技场",
    "special_arena": "特殊竞技场", "ranking_reward": "排名奖励", "champion_arena": "冠军竞技场",
    "coop": "协同作战", "solo_raid": "个人突袭", "raid_rush": "突击狂潮", "event": "活动",
}
_PERIODS = {"day": "今日", "week": "本周", "month": "本月"}


@dataclass(frozen=True)
class Record:
    group: str
    label: str
    period: str
    keys: tuple[str, ...]


def current_records(state, group=None):
    names = {event_done_key(event_identity(event.key)): event.display_name
             for event in state.snapshot.events} if state.snapshot else {}
    for name, task in state.tasks.items():
        if group and name != group:
            continue
        for key, period in task.done_keys.items():
            if task.is_done(key, period):
                yield Record(name, _LABELS.get(key, key), period, (key,))
        if name != "活动":
            continue
        by_event = defaultdict(list)
        for key in task.config.get(task._execution_states_key, {}):
            if not key.startswith(_EVENT_KEY_PREFIX) or not task.is_done(key):
                continue
            base = key
            if base not in names:
                for flow in _PER_EVENT_FLOWS.values():
                    if key.endswith("_" + flow):
                        base = key.removesuffix("_" + flow)
                        break
            by_event[base].append(key)
        for base, keys in by_event.items():
            yield Record(name, names.get(base, base.removeprefix(_EVENT_KEY_PREFIX)), "day", tuple(sorted(keys)))


def clear_records(state, records):
    if state.busy or state.blocked:
        return
    active = set(current_records(state))
    groups = defaultdict(set)
    for record in records:
        if record in active:
            groups[record.group].update(record.keys)
    for name, keys in groups.items():
        state.tasks[name].clear_done_matching(keys.__contains__)
    state.sync()


class RecordsDialog(MessageBoxBase):
    def __init__(self, parent, state, group):
        super().__init__(parent)
        self.widget.setMinimumWidth(min(540, parent.width() - 2 * DesignToken.PAGE_MARGIN))
        self.viewLayout.addWidget(SubtitleLabel(tr("完成记录") + (f" · {tr(group)}" if group else "")))
        self.state = state
        self.boxes = {}
        for record in current_records(state, group):
            label = tr(record.label) if record.label in _LABELS.values() else record.label
            title = f"{tr(_PERIODS[record.period])}    {tr(record.group)}  ·  {label}"
            box = CheckBox(title)
            box.setToolTip(title)
            box.stateChanged.connect(self.refresh)
            self.boxes[record] = box
        if self.boxes:
            actions = line()
            today = PushButton(tr("仅选今日"))
            today.clicked.connect(lambda: self.select("day"))
            all_records = PushButton(tr("全选"))
            all_records.clicked.connect(lambda: self.select("all"))
            actions.addWidget(today)
            actions.addWidget(all_records)
            actions.addStretch(1)
            self.viewLayout.addLayout(actions)
            content = Tab()
            for box in self.boxes.values():
                content.add_widget(box)
            content.setFixedHeight(min(max(96, parent.height() - 320), 340, len(self.boxes) * 38 + 36))
            self.viewLayout.addWidget(content)
            self.viewLayout.addWidget(caption(tr("清除后任务可能重复执行。保留全部设置和已用珠宝额度。")))
        else:
            self.viewLayout.addWidget(StrongBodyLabel(tr("当前周期没有完成记录")))
            self.yesButton.hide()
        self.summary = caption()
        self.viewLayout.addWidget(self.summary)
        self.yesButton.setText(tr("清除所选记录"))
        self.cancelButton.setText(tr("取消" if self.boxes else "关闭"))
        self.refresh()
        self.cancelButton.setFocus()

    def focusNextPrevChild(self, next):
        if not self.boxes:
            return True
        return super().focusNextPrevChild(next)

    def select(self, scope):
        for record, box in self.boxes.items():
            with QSignalBlocker(box):
                box.setChecked(scope == "all" or scope == record.period)
        self.refresh()

    def selected(self):
        return [r for r, box in self.boxes.items() if box.isChecked()]

    def refresh(self):
        chosen = self.selected()
        names = tr("、").join(tr(name) for name in dict.fromkeys(record.group for record in chosen))
        self.summary.setText(tr("已选 {count} 项    {names}", count=len(chosen), names=names) if self.boxes else "")
        self.yesButton.setEnabled(bool(chosen) and not self.state.busy and not self.state.blocked)


def manage_records(parent, state, group=None):
    if state.busy or state.blocked:
        return
    dialog = RecordsDialog(parent.window(), state, group)
    if dialog.exec():
        clear_records(state, dialog.selected())
    dialog.deleteLater()

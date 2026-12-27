from ok.core.config_schema import config_visibility
from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.tasks.LabelAndWidget import LabelAndWidget
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    HorizontalSeparator,
    Pivot,
    RadioButton,
    StrongBodyLabel,
    TransparentPushButton,
)

from src.patches.config_controls import make_row, prepare_row, sync_row
from src.ui.common import Panel, TaskButton, caption, column, line
from src.ui.config_changes import changes, confirm_reset, editable_keys, reset_lines, save_values
from src.ui.i18n import tr
from src.ui.records import current_records, manage_records
from src.ui.task_state import RAID_TYPES, interception_mode, raid_window


class InterceptionMode(LabelAndWidget):
    def __init__(self, task, changed):
        super().__init__("拦截战模式", "异常个体拦截战")
        prepare_row(self)
        self.config = task.config
        self.changed = changed
        self.options = {}
        for mode in ("不执行", "特殊", "异常"):
            button = RadioButton(tr(mode), self)
            button.clicked.connect(lambda _, name=mode: self.choose(name))
            self.add_widget(button, 0)
            self.options[mode] = button
        self.update_value()

    def choose(self, name):
        save_values(self.config, {"拦截战": name == "特殊", "异常拦截战": name == "异常"})
        self.update_value()
        self.changed()

    def update_value(self):
        mode = interception_mode(self.config)
        for name, button in self.options.items():
            button.setAutoExclusive(False)
            button.setChecked(name == mode)
            button.setAutoExclusive(True)
        descriptions = {"冲突": "两种模式均已开启，本次跳过拦截战", "异常": "异常个体拦截战",
                        "特殊": "特殊拦截战", "不执行": "保留 BOSS 和队伍设置"}
        self.contentLabel.setText(tr(descriptions[mode]))


class TeamGrid(QWidget):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows
        self.grid = QGridLayout(self)
        p = DesignToken.ROW_HORIZONTAL_PADDING
        self.grid.setContentsMargins(p, 0, p, 0)
        self.grid.setSpacing(8)
        self.columns = 0
        self.arrange(2)

    def arrange(self, columns):
        if columns == self.columns:
            return
        self.columns = columns
        for i, row in enumerate(self.rows):
            self.grid.setColumnStretch(i, int(i < columns))
            self.grid.addWidget(row, *divmod(i, columns))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() == event.size().width():
            return
        gap = self.grid.horizontalSpacing()
        available = event.size().width() - 2 * DesignToken.ROW_HORIZONTAL_PADDING
        longest = max(row.title.fontMetrics().horizontalAdvance(tr("当前 · {boss}", boss=tr(row.key)))
                      for row in self.rows)
        if available < 3 * DesignToken.CONTROL_MIN_WIDTH + 2 * gap:
            self.arrange(2)
        elif available >= len(self.rows) * (longest + gap) - gap:
            self.arrange(len(self.rows))
        else:
            self.arrange(3)


class TaskEditor(QWidget):
    def __init__(self, state, key):
        super().__init__()
        self.state = state
        self.key = key
        self.task = state.tasks[key]
        self.keys = editable_keys(self.task)
        self.rows = {}
        self.sections = {}
        self.bosses = ()
        main = column(self, 4)
        self.panel = Panel()
        main.addWidget(self.panel)
        heading = line()
        self.panel.body.addLayout(heading)
        heading.addWidget(StrongBodyLabel(tr(key)))
        self.status = CaptionLabel()
        self.delta = CaptionLabel()
        heading.addWidget(self.status)
        heading.addWidget(self.delta)
        heading.addStretch(1)
        self.run_button = TaskButton(state, key)
        heading.addWidget(self.run_button)
        self.hint = caption()
        self.panel.body.addWidget(self.hint)
        if key == "方舟":
            self.build_sections()
        self.panel.body.addWidget(HorizontalSeparator())
        self.content = QWidget()
        self.form = column(self.content, 0)
        self.panel.body.addWidget(self.content)
        if key == "付费商店":
            self.build_gifts()
        else:
            self.build_rows()
        foot = line()
        main.addLayout(foot)
        self.records = TransparentPushButton(FluentIcon.HISTORY, tr("完成记录"))
        self.records.clicked.connect(lambda: manage_records(self, self.state, self.key))
        foot.addWidget(self.records)
        foot.addStretch(1)
        self.reset = TransparentPushButton(FluentIcon.SYNC, tr("恢复本组默认设置"), self)
        self.reset.clicked.connect(self.reset_group)
        foot.addWidget(self.reset)
        self.reset.setVisible(bool(self.keys))
        self.refresh()
        state.changed.connect(self.refresh)

    def dispose(self):
        self.state.changed.disconnect(self.refresh)
        self.run_button.dispose()

    def build_sections(self):
        self.tabs = Pivot()
        for name in ("企业塔与模拟室", "拦截战", "竞技场", "全部"):
            self.tabs.addItem(name, tr(name))
        self.tabs.setCurrentItem("拦截战")
        self.tabs.setItemFontSize(14)
        self.tabs.currentItemChanged.connect(self.refresh)
        self.panel.body.addWidget(self.tabs, 0, Qt.AlignLeft)
        self.bosses = self.task.config_type["异常拦截队伍配置"]["sub_configs"][True]

    def build_gifts(self):
        self.gifts = {}
        gifts = [("STEP UP", "cash_shop_stepup", "day"), *self.task._ORDINARY_TABS]
        for name, key, period in gifts:
            row = LabelAndWidget(name, "免费礼包")
            status = CaptionLabel()
            row.add_widget(status, 0)
            self.gifts[key] = period, status
            self.form.addWidget(row)

    def build_rows(self):
        children = {parent: list(dict.fromkeys(k for values in spec.get("sub_configs", {}).values() for k in values))
                    for parent, spec in self.task.config_type.items()}
        child_keys = {k for keys in children.values() for k in keys}
        section = None
        for field in self.keys:
            if field in child_keys:
                continue
            if self.key == "方舟":
                if field == "企业塔":
                    section = "企业塔与模拟室"
                elif field == "拦截战":
                    section = "拦截战"
                    self.mode = InterceptionMode(self.task, self.changed)
                    self.form.addWidget(self.mode)
                    continue
                elif field == "新人竞技场":
                    section = "竞技场"
            if field != "异常拦截战":
                self.add_row(field, section)
            for child in children.get(field, []):
                self.add_row(child, section, nested=True)
                if child == "异常拦截队伍配置":
                    self.build_teams()

    def add_row(self, field, section, nested=False):
        title = "活动任务" if self.key == "活动" and field == "任务" else None
        row = make_row(self.task, self.task.config, field, self.changed, nested=nested, title=title)
        if field == "只进行快速战斗":
            row.contentLabel.setText(tr("无快速战斗时跳过。关闭后将改用普通自动战斗。"))
        elif field == "使用珠宝歼灭次数":
            row.spin_box.setKeyboardTracking(False)
            row.spin_box.lineEdit().setPlaceholderText(tr("原值未生效"))
            row.spin_box.editingFinished.connect(self.commit_wipe_count)
        self.rows[field] = row
        self.sections[field] = section
        self.form.addWidget(row)

    def commit_wipe_count(self):
        row = self.rows["使用珠宝歼灭次数"]
        spin = row.spin_box
        # 越界旧值会被 QSpinBox 截到边界。输入相同边界值不会触发 valueChanged。
        if (not self.locked() and spin.text() and spin.hasAcceptableInput()
                and not spin.minimum() <= self.task.config[row.key] <= spin.maximum()):
            row.value_changed(spin.value())
            self.changed()

    def build_teams(self):
        for boss in self.bosses:
            row = make_row(self.task, self.task.config, boss, self.changed)
            row.contentLabel.hide()
            row.layout.setDirection(row.layout.Direction.TopToBottom)
            row.layout.setContentsMargins(0, 4, 0, 4)
            row.layout.setSpacing(4)
            row.combo_box.setMinimumWidth(64)
            row.combo_box.setMaximumWidth(DesignToken.CONTROL_MAX_WIDTH)
            row.combo_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.rows[boss] = row
        self.teams = TeamGrid([self.rows[boss] for boss in self.bosses])
        self.form.addWidget(self.teams)

    def changed(self):
        self.state.sync()

    def sync_values(self):
        for row in self.rows.values():
            sync_row(row)
        if self.key == "方舟":
            self.mode.update_value()
        self.refresh()

    def reset_group(self):
        values = changes(self.task.config, self.keys)
        if not values or self.locked():
            return
        labels = {k: r.title.text() for k, r in self.rows.items()}
        lines = reset_lines(self.task.config, values, labels)
        if confirm_reset(self, tr("恢复「{task}」默认设置", task=tr(self.key)), lines,
                         tr("保留是否加入日常、完成记录和其他组的设置。")) and not self.locked():
            save_values(self.task.config, values)
            self.sync_values()
            self.state.sync()

    def locked(self):
        return (self.state.blocked or self.state.daily.enabled or self.task.enabled
                or self.state.current in (self.task, self.state.daily))

    def refresh(self):
        config = self.task.config
        locked = self.locked()
        self.content.setEnabled(not locked)
        self.status.setText(tr(self.state.status(self.key)))
        delta = len(changes(config, self.keys))
        self.delta.setText(tr("已调整 {count} 项", count=delta) if delta else "")
        self.reset.setEnabled(bool(delta) and not locked)
        self.records.setEnabled(not self.state.busy and not self.state.blocked)
        count = sum(1 for _ in current_records(self.state, self.key))
        self.records.setText(tr("完成记录（{count}）", count=count))
        hint = tr("日常和单独运行共用以下设置。" if self.key in self.state.members else "仅单独运行，不参与日常。")
        if self.key == "付费商店":
            hint = tr("仅领取以下免费礼包，不购买付费商品。")
            for key, (period, label) in self.gifts.items():
                label.setText(tr("已领取" if self.task.is_done(key, period) else "待执行"))
        elif self.key == "Raid":
            hint = "   ·   ".join(f"{tr(k)}  {tr(raid_window(self.state.snapshot, k))}" for k in RAID_TYPES)
        elif self.key == "歼灭" and not 0 <= (n := config["使用珠宝歼灭次数"]) <= 10:
            hint = tr("原值 {count} 超出 0–10 范围，本组将跳过。", count=n)
            spin = self.rows["使用珠宝歼灭次数"].spin_box
            if not spin.hasFocus():
                spin.clear()
        elif self.key == "活动":
            hint += "  " + tr("剧情与扫荡共用门票，优先剧情。")
        elif self.key == "收获" and self.key in self.state.members:
            hint += "  " + tr("日常在领取任务奖励后收取 PASS。") if config["PASS"] else ""
        self.hint.setText(tr("任务执行或排队期间设置已锁定。") if locked else hint)
        visible = config_visibility(config, self.task.config_type)
        section = self.tabs.currentRouteKey() if self.key == "方舟" else None
        anomaly = False
        if self.key == "方舟":
            show_mode = section in ("全部", "拦截战")
            anomaly = show_mode and interception_mode(config) == "异常"
            self.mode.setVisible(show_mode)
            self.teams.setVisible(anomaly and config["异常拦截队伍配置"])
            boss = config["BOSS选择"]
            team = config.get(boss, "1") if config["异常拦截队伍配置"] else "1"
            self.rows["BOSS选择"].contentLabel.setText(tr("当前使用队伍 {team}", team=team))
            for name in self.bosses:
                self.rows[name].title.setText(tr("当前 · {boss}", boss=tr(name)) if boss == name else tr(name))
        for field, part in self.sections.items():
            show = (section in ("全部", part)) and visible(field)
            if part == "拦截战":
                show = show and anomaly
            self.rows[field].setVisible(show)

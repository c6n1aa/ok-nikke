from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.tasks.ConfigItemFactory import config_widget
from ok.ui.qt.tasks.LabelAndFileSelector import LabelAndFileSelector
from ok.ui.qt.tasks.ModifyListDialog import ModifyListDialog
from ok.ui.qt.tasks.ModifyListItem import ModifyListItem
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QSizePolicy

from src.patches.basic_options import LAUNCHER_PATH_KEY
from src.ui.common import center_wrapped_text, line, stack_layout
from src.ui.i18n import tr


class LauncherSelector(LabelAndFileSelector):
    path_selected = Signal(str)

    def _dialog_title(self):
        return tr(self.config_type["dialog_title"])

    def update_config(self, value):
        self.path_selected.emit(value)


class PurchaseList(ModifyListItem):
    changed = Signal()

    def __init__(self, *args):
        super().__init__(*args)
        self.list_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.list_text.setWordWrap(True)
        self.list_text.setTextFormat(Qt.PlainText)
        self.switch_button.setText(tr("编辑清单"))
        self.layout.removeWidget(self.list_text)
        self.layout.removeWidget(self.switch_button)
        controls = line(spacing=DesignToken.ROW_SPACING)
        controls.addWidget(self.list_text, 1)
        controls.addWidget(self.switch_button)
        self.layout.addLayout(controls)
        self.compact = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 3 * DesignToken.CONTROL_WIDTH + self.switch_button.sizeHint().width()
        if self.compact == compact:
            return
        self.compact = compact
        stack_layout(self.layout, compact)
        self.layout.setStretch(0, 0 if compact else 2)
        self.layout.setStretch(2, 0 if compact else 3)
        self.layout.setSpacing(6 if compact else DesignToken.ROW_SPACING)

    def _restrict_to_available_options(self):
        # 框架在构造时会回写过滤结果。旧清单只在确认编辑后更改。
        pass

    def update_value(self):
        items = [tr(item) for item in self.config.get(self.key) if item in self.options_available]
        self.list_text.setText(" → ".join(items) if items else tr("未选择商品"))

    def clicked(self):
        parent = self.window()
        items = self.config.get(self.key)
        dialog = ModifyListDialog(items, parent, self.options_available, self.allow_duplication)
        margin = 2 * DesignToken.PAGE_MARGIN
        dialog.widget.setMinimumSize(min(840, parent.width() - margin), min(600, parent.height() - margin))
        metrics = dialog.list_widget.fontMetrics()
        longest = max((metrics.horizontalAdvance(item) for item in dialog.source_by_display), default=0)
        dialog.list_widget.setMinimumWidth(min(longest + 2 * margin, parent.width() // 3,
                                               DesignToken.CONTROL_MAX_WIDTH))
        dialog.list_modified.connect(self.list_modified)
        dialog.exec()
        dialog.deleteLater()

    def list_modified(self, items):
        if self.isEnabled() and items != self.config.get(self.key):
            super().list_modified(items)
            self.changed.emit()


def prepare_row(row, *, nested=False):
    row.layout.setStretch(0, 1)
    row.layout.setStretch(1, 0)
    row.layout.setStretch(row.layout.count() - 1, 0)
    center_wrapped_text(row.title_layout)
    row.title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    row.title.setWordWrap(True)
    if hasattr(row, "contentLabel"):
        row.contentLabel.setMinimumWidth(0)
    if nested:
        m = row.layout.contentsMargins()
        m.setLeft(m.left() + DesignToken.SUBCONFIG_INDENT)
        row.layout.setContentsMargins(m)
        row.setMinimumHeight(DesignToken.SUBCONFIG_MIN_HEIGHT)
    return row


def make_row(schema, config, key, changed, *, nested=False, title=None):
    types = schema.config_type or {}
    descriptions = schema.config_description or {}
    spec = types.get(key, {})
    if key == LAUNCHER_PATH_KEY:
        row = LauncherSelector(descriptions, config, key, {**spec, "filter": tr(spec["filter"])})
    elif "options_available" in spec and isinstance(config.get_default(key), list):
        row = PurchaseList(descriptions, config, key, spec["options_available"], spec.get("allow_duplication", False))
        row.changed.connect(changed)
    else:
        row = config_widget(types, descriptions, config, key, config.get(key), schema)
        if hasattr(row, "switch_button"):
            row.switch_button.checkedChanged.connect(changed)
        elif hasattr(row, "combo_box"):
            row.combo_box.currentTextChanged.connect(changed)
        elif hasattr(row, "spin_box"):
            row.spin_box.valueChanged.connect(changed)
        elif hasattr(row, "browse_button"):
            row.browse_button.clicked.connect(changed)
    if title:
        row.title.setText(tr(title))
    for attr in ("switch_button", "combo_box", "spin_box", "browse_button"):
        if control := getattr(row, attr, None):
            control.setAccessibleName(row.title.text())
            if hasattr(control, "indicator"):
                control.indicator.setAccessibleName(row.title.text())
            break
    return prepare_row(row, nested=nested)


def sync_row(row):
    for attr in ("switch_button", "combo_box", "spin_box"):
        if control := getattr(row, attr, None):
            with QSignalBlocker(control):
                row.update_value()
            return
    row.update_value()

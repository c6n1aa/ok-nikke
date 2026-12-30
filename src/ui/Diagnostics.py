import zipfile
from datetime import datetime
from pathlib import Path

from ok import og
from ok.util.explorer import reveal_in_explorer
from ok.util.file import get_downloads_folder
from PySide6.QtCore import QThreadPool, Signal
from qfluentwidgets import CheckBox, MessageBoxBase, SubtitleLabel

from src.ui.common import caption
from src.ui.i18n import tr


def export_archive(root, destination, include_screenshots):
    folders = ["logs", "screenshots"] if include_screenshots else ["logs"]
    with zipfile.ZipFile(destination, "x", zipfile.ZIP_DEFLATED) as archive:
        for folder in folders:
            directory = root / folder
            if not directory.is_dir() or directory.is_symlink() or directory.is_junction():
                continue
            for file in directory.rglob("*"):
                if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(directory.resolve()):
                    if file.parent == root / "logs" / "crashes" and not file.stat().st_size:
                        continue
                    archive.write(file, file.relative_to(root))


class ExportDialog(MessageBoxBase):
    finished_writing = Signal(str, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.widget.setMinimumWidth(min(440, parent.width() - 32))
        self.viewLayout.addWidget(SubtitleLabel(tr("导出日志")))
        self.note = caption(tr("压缩包仅保存在本机下载目录。日志可能含有本机路径，截图可能包含游戏账号信息。"))
        self.viewLayout.addWidget(self.note)
        self.include = CheckBox(tr("同时包含截图"))
        self.viewLayout.addWidget(self.include)
        self.yesButton.setText(tr("导出到本机"))
        self.cancelButton.setText(tr("取消"))
        self.finished_writing.connect(self.complete)
        self.writing = False

    def validate(self):
        if self.writing:
            return False
        self.writing = True
        self.yesButton.setEnabled(False)
        self.cancelButton.setEnabled(False)
        self.include.setEnabled(False)
        self.note.setText(tr("正在打包…"))
        include = self.include.isChecked()

        def write():
            try:
                folder = Path(get_downloads_folder())
                folder.mkdir(parents=True, exist_ok=True)
                name = (og.config or {}).get("gui_title", "ok-nikke")
                path = folder / f"{name}-log-{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
                export_archive(Path.cwd(), path, include)
            except Exception as error:
                self.finished_writing.emit("", str(error))
                return
            self.finished_writing.emit(str(path), "")

        QThreadPool.globalInstance().start(write)
        return False

    def reject(self):
        if not self.writing:
            super().reject()

    def complete(self, path, error):
        self.writing = False
        if error:
            self.note.setText(tr("导出失败 · {error}", error=error))
            self.yesButton.setEnabled(True)
            self.cancelButton.setEnabled(True)
            self.include.setEnabled(True)
            return
        self.accept()
        reveal_in_explorer(Path(path))

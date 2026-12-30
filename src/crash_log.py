import faulthandler
import os
import re
from contextlib import suppress
from datetime import datetime
from pathlib import Path

_KEEP_REPORTS = 7


def _prune_reports(folder):
    kept = 0
    for path in sorted(folder.glob("fault-*.log"), reverse=True):
        if not re.fullmatch(r"fault-\d{8}-\d{6}-\d{6}-\d+\.log", path.name):
            continue
        with suppress(OSError):
            if path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size and kept < _KEEP_REPORTS:
                kept += 1
            else:
                path.unlink()


def enable_crash_log():
    if faulthandler.is_enabled() or os.environ.get("OK_DISABLE_FILE_LOG") == "1":
        return
    folder = Path("logs/crashes")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if any(p.is_symlink() or p.is_junction() for p in (folder, folder.parent)):
            return
        _prune_reports(folder)
        path = folder / f"fault-{datetime.now():%Y%m%d-%H%M%S-%f}-{os.getpid()}.log"
        # 描述符由进程退出时释放，覆盖 atexit 之后的解释器清理阶段。
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY)
    except OSError:
        return
    try:
        faulthandler.enable(file=fd, all_threads=True)
    except (OSError, RuntimeError):
        os.close(fd)

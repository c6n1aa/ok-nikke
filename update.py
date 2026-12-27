#!/usr/bin/env python3
"""应用内更新脚本仅依赖标准库，便携包的更新流程见 docs/release.md。"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GITHUB_GIT_URL = 'https://github.com/c6n1aa/ok-nikke.git'
CNB_GIT_URL = 'https://cnb.cool/c6n1aa/ok-nikke'

PIP_INDEX_CN = 'https://pypi.tuna.tsinghua.edu.cn/simple'
PIP_INDEX_URLS = {
    'tuna': PIP_INDEX_CN,
    'aliyun': 'https://mirrors.aliyun.com/pypi/simple/',
    'tencent': 'https://mirrors.cloud.tencent.com/pypi/simple',
}

DEFAULT_UPDATE_CONFIG = {
    'channel': 'auto',
    'custom_git_url': '',
    'pip_index': 'auto',
    'update_method': 'manual',
}

UPDATE_CONFIG_REL = os.path.join('configs', 'update.json')
VERSION_FILE = 'version.txt'
PREV_VERSION_FILE = 'version.txt.prev'
MARKER_REL = os.path.join('configs', '.updating')
RUNNER_REL = os.path.join('configs', '.update_runner.py')
LOG_REL = os.path.join('logs', 'update.log')
TARGET_REQUIREMENTS_REL = os.path.join('configs', '.requirements.target.txt')
FAILED_REL = os.path.join('configs', 'update_failed.json')
REQUIREMENTS_FILE = 'requirements.txt'
MAIN_SCRIPT = 'main.py'
TOTAL_STEPS = 6

EXCLUDE_PATTERNS = [
    VERSION_FILE,
    PREV_VERSION_FILE,
    'python/',
    'ok/',
    'pyappify/',
    'git/',
    'configs/',
    'logs/',
    'screenshots/',
    'cache/',
    '__pycache__/',
    '*.pyc',
]

CREATE_NO_WINDOW = 0x08000000
GIT_TIMEOUT = 900
PIP_TIMEOUT = 3600
PIP_ATTEMPTS = 3
PIP_RETRY_DELAY = 5
WAIT_PARENT_TIMEOUT = 60
UPDATE_GIT_NAME = 'ok-nikke-update'
UPDATE_GIT_EMAIL = 'update@ok-nikke.local'


def log(root: str, message: str, *, stderr: bool = False) -> None:
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {message}'
    try:
        path = os.path.join(root, LOG_REL)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass
    try:
        stream = sys.stderr if stderr or sys.stdout is None else sys.stdout
        if stream is not None:
            stream.write(line + '\n')
            stream.flush()
    except Exception:
        pass


def set_console_title(title: str) -> None:
    try:
        ctypes.windll.kernel32.SetConsoleTitleW(title)
    except Exception:
        pass


def progress(root: str, step: int, text: str) -> None:
    log(root, f'[{step}/{TOTAL_STEPS}] {text}')


def record_failure(root: str, target: str, reason: str) -> None:
    write_json(os.path.join(root, FAILED_REL),
               {'target': target, 'reason': reason, 'time': time.time()})


def clear_failure(root: str) -> None:
    try:
        os.remove(os.path.join(root, FAILED_REL))
    except OSError:
        pass


def pause_before_exit(root: str, seconds: float = 15) -> None:
    log(root, f'窗口将在 {int(seconds)} 秒后自动关闭；失败原因也写入了 logs/update.log 与 configs/update_failed.json')
    try:
        time.sleep(seconds)
    except Exception:
        pass


def read_json(path: str):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def write_json(path: str, data) -> bool:
    try:
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


def file_sha256(path: str):
    if not os.path.isfile(path):
        return None
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _system_language_id() -> int:
    try:
        return int(ctypes.windll.kernel32.GetUserDefaultUILanguage()) & 0x3FF
    except Exception:
        return 0


def package_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.basename(here).lower() == 'configs':
        return os.path.dirname(here)
    return here


def load_update_config(root: str) -> dict:
    config = dict(DEFAULT_UPDATE_CONFIG)
    data = read_json(os.path.join(root, UPDATE_CONFIG_REL))
    if isinstance(data, dict):
        for key in DEFAULT_UPDATE_CONFIG:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                config[key] = value.strip()
    return config


def resolve_git_url(config: dict, language_id: int | None = None) -> str:
    channel = str(config.get('channel') or 'auto').strip().lower()
    if channel == 'github':
        return GITHUB_GIT_URL
    if channel == 'cnb':
        return CNB_GIT_URL
    if channel == 'custom':
        custom = str(config.get('custom_git_url') or '').strip()
        return custom or GITHUB_GIT_URL
    lang = _system_language_id() if language_id is None else language_id
    return CNB_GIT_URL if lang == 0x04 else GITHUB_GIT_URL


def resolve_pip_index(config: dict, language_id: int | None = None) -> str:
    value = str(config.get('pip_index') or 'auto').strip()
    if value == 'pypi':
        return ''
    if value == 'auto':
        lang = _system_language_id() if language_id is None else language_id
        return PIP_INDEX_CN if lang == 0x04 else ''
    return PIP_INDEX_URLS.get(value, value)


def _parse_requirements_lines(text: str):
    entries = []
    for raw in (text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', '-')):
            continue
        entries.append(line)
    return entries


def requirements_fingerprint(text: str):
    entries = _parse_requirements_lines(text)
    if not entries:
        return None
    normalized = '\n'.join(sorted(entries))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def build_pip_command(python_exe: str, requirements_path: str, pip_index: str = ''):
    """与 CI 保持 --no-deps，避免重新引入 pyproject.toml 排除的 PySide6 元包。"""
    command = [
        python_exe, '-m', 'pip', 'install',
        '--no-deps',
        '--no-cache-dir',
        '--disable-pip-version-check',
        '--no-warn-script-location',
        '-r', requirements_path,
    ]
    if pip_index:
        command += ['-i', pip_index]
    return command


def _pre_key(prerelease: str):
    parts = []
    for token in re.split(r'[.\-_+]', prerelease or ''):
        if not token:
            continue
        parts.append((0, int(token), '') if token.isdigit() else (1, 0, token))
    return tuple(parts)


def version_key(tag: str):
    text = str(tag or '').strip()
    match = re.match(r'^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)$', text)
    if not match:
        return (0, 0, 0, 0, ((1, 0, text),))
    major, minor, patch, rest = match.groups()
    prerelease = rest.lstrip('-.+') if rest else ''
    return (int(major), int(minor or 0), int(patch or 0), 1 if not prerelease else 0, _pre_key(prerelease))


def parse_remote_tags(output: str):
    tags = set()
    for line in (output or '').splitlines():
        if '\t' not in line:
            continue
        _, ref = line.split('\t', 1)
        ref = ref.strip()
        if not ref.startswith('refs/tags/') or ref.endswith('^{}'):
            continue
        name = ref[len('refs/tags/'):]
        if name:
            tags.add(name)
    return sorted(tags, key=version_key, reverse=True)


def read_version(root: str) -> str:
    try:
        with open(os.path.join(root, VERSION_FILE), encoding='utf-8') as f:
            return f.read().lstrip('\ufeff').strip()
    except Exception:
        return ''


def write_version(root: str, version: str, previous: str = None) -> None:
    with open(os.path.join(root, VERSION_FILE), 'w', encoding='utf-8') as f:
        f.write(f'{version}\n')
    if previous is not None:
        with open(os.path.join(root, PREV_VERSION_FILE), 'w', encoding='utf-8') as f:
            f.write(f'{previous}\n')


def wait_for_process_exit(pid: int, timeout: float = WAIT_PARENT_TIMEOUT) -> bool:
    if not pid or pid <= 0:
        return True
    deadline = time.monotonic() + timeout
    if sys.platform == 'win32':
        try:
            synchronize = 0x00100000
            handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, int(pid))
            if handle:
                try:
                    while time.monotonic() < deadline:
                        result = ctypes.windll.kernel32.WaitForSingleObject(handle, 100)
                        if result == 0:
                            return True
                        if result == 0xFFFFFFFF:
                            return False
                    return False
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
            return True
        except Exception:
            pass
    while time.monotonic() < deadline:
        try:
            os.kill(int(pid), 0)
            time.sleep(0.2)
        except OSError:
            return True
    return False


def find_git_exe(root: str, explicit: str = '') -> str:
    candidates = []
    if explicit:
        candidates.append(explicit)
    candidates += [
        os.path.join(root, 'git', 'cmd', 'git.exe'),
        os.path.join(root, 'git', 'bin', 'git.exe'),
        'git',
    ]
    for candidate in candidates:
        if candidate == 'git':
            return shutil.which('git') or ''
        if os.path.isfile(candidate):
            return candidate
    return ''


def run_command(command, cwd: str, timeout: int = GIT_TIMEOUT, dry_run: bool = False):
    if dry_run:
        return 0, '', ''
    try:
        completed = subprocess.run(
            command, cwd=cwd, timeout=timeout,
            capture_output=True,
            creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
    except subprocess.TimeoutExpired:
        return 124, '', f'timeout after {timeout}s: {command}'
    except Exception as error:
        return 1, '', f'{type(error).__name__}: {error}'

    def decode(data):
        return (data or b'').decode('utf-8', 'replace').strip()

    return completed.returncode, decode(completed.stdout), decode(completed.stderr)


def update_target_error(root: str, git_exe: str = '') -> str:
    directory = Path(os.path.realpath(root))
    if any(os.environ.get(key) for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE',
                                           'GIT_OBJECT_DIRECTORY')):
        return 'Git 环境变量指定了其他仓库路径，请从便携包直接启动'
    if (directory / '.venv').exists():
        return '检测到开发环境，请在独立便携包中更新'
    if not re.fullmatch(r'v\d+\.\d+\.\d+(?:[-+][\w.+-]+)?', read_version(root)):
        return '无法确认便携包版本，源码目录仅支持检查版本和手动下载'
    for name in ('ok-nikke.exe', MAIN_SCRIPT, 'update.py', 'python/python.exe', 'python/pythonw.exe'):
        if not (directory / name).is_file():
            return f'便携包缺少 {name}，请手动下载完整包'
    if not any((directory / 'git' / sub / 'git.exe').is_file() for sub in ('cmd', 'bin')):
        return '便携包缺少 Git，请手动下载完整包'

    git_dir = directory / '.git'
    if not os.path.lexists(git_dir):
        if any(os.path.lexists(parent / '.git') for parent in directory.parents):
            return '便携包位于其他 Git 工作区内，请移至独立目录再更新'
        return ''
    if not git_dir.is_dir() or git_dir.is_symlink() or git_dir.is_junction():
        return '检测到 Git 工作树或外部仓库，无法在此目录更新'

    def inspect(*args):
        return run_command([git_exe or find_git_exe(root), '--no-optional-locks', *args], root, timeout=15)

    code, top, _ = inspect('rev-parse', '--show-toplevel')
    if code or not top or Path(os.path.realpath(top)) != directory:
        return '无法确认 Git 工作区属于当前便携包'
    code, identity, _ = inspect('config', '--local', '--get-regexp', r'^user\.(name|email)$')
    if code or set(identity.splitlines()) != {f'user.name {UPDATE_GIT_NAME}', f'user.email {UPDATE_GIT_EMAIL}'}:
        return '当前 Git 仓库并非由便携包更新器创建，请使用独立便携包'
    code, changes, _ = inspect('status', '--porcelain=v1', '--untracked-files=normal')
    if code:
        return '无法确认便携包目录的修改状态，已取消更新'
    if changes:
        return '便携包目录内有本地修改或未跟踪的文件，已取消更新'
    return ''


class Git:
    def __init__(self, exe: str, root: str, dry_run: bool = False):
        self.exe = exe
        self.root = root
        self.dry_run = dry_run

    def run(self, *args, timeout: int = GIT_TIMEOUT, check: bool = False):
        display = ' '.join(str(a) for a in args)
        if self.dry_run:
            log(self.root, f'[dry-run] git {display}')
            return 0, '', ''
        code, out, err = run_command([self.exe, *args], self.root, timeout=timeout)
        log(self.root, f'git {display} -> {code}{f" | {err}" if code else ""}')
        if check and code != 0:
            raise RuntimeError(f'git {display} failed ({code}): {err or out}')
        return code, out, err

    def output(self, *args, timeout: int = GIT_TIMEOUT) -> str:
        code, out, _ = self.run(*args, timeout=timeout)
        return out if code == 0 else ''


def ensure_repository(git: Git, root: str, git_url: str, current_version: str) -> None:
    """首次更新先将旧文件纳入 Git 跟踪，否则检出会与未跟踪文件冲突。"""
    if not os.path.isdir(os.path.join(root, '.git')):
        git.run('-c', 'init.defaultBranch=main', 'init', check=True)
    git.run('config', 'core.autocrlf', 'false')
    git.run('config', 'core.eol', 'lf')
    git.run('config', 'advice.detachedHead', 'false')
    git.run('config', 'user.name', UPDATE_GIT_NAME)
    git.run('config', 'user.email', UPDATE_GIT_EMAIL)
    _append_local_excludes(git, root)

    code, _, _ = git.run('remote', 'get-url', 'origin')
    if code == 0:
        git.run('remote', 'set-url', 'origin', git_url, check=True)
    else:
        git.run('remote', 'add', 'origin', git_url, check=True)

    code, _, _ = git.run('rev-parse', '--verify', 'HEAD')
    if code == 0:
        return
    log(root, f'first update: seeding local baseline (version={current_version or "unknown"})')
    git.run('add', '-A', check=True)
    code, out, err = git.run('commit', '-m', f'seed {current_version or "unknown"}', '--quiet')
    if code != 0 and 'nothing to commit' not in (out + err).lower():
        raise RuntimeError(f'seed commit failed: {err or out}')


def _append_local_excludes(git: Git, root: str) -> None:
    path = os.path.join(root, '.git', 'info', 'exclude')
    if git.dry_run:
        log(root, f'[dry-run] append local excludes -> {path}')
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        existing = ''
        if os.path.isfile(path):
            with open(path, encoding='utf-8') as f:
                existing = f.read()
        missing = [p for p in EXCLUDE_PATTERNS if p not in existing.split()]
        if not missing:
            return
        with open(path, 'a', encoding='utf-8') as f:
            if existing and not existing.endswith('\n'):
                f.write('\n')
            f.write('\n'.join(missing) + '\n')
    except Exception as error:
        log(root, f'append local excludes failed: {error}')


def prune_old_tags(git: Git, root: str, keep: str) -> None:
    code, out, _ = git.run('tag', '--list')
    if code != 0:
        return
    stale = [t for t in out.split() if t and t != keep]
    if not stale:
        return
    git.run('tag', '-d', *stale)
    git.run('gc', '--prune=now', '--quiet')


def _write_marker(root: str, payload: dict) -> None:
    write_json(os.path.join(root, MARKER_REL), payload)


def _clear_marker(root: str) -> None:
    try:
        os.remove(os.path.join(root, MARKER_REL))
    except OSError:
        pass


def _backup_runner(root: str) -> None:
    """检出目标版本可能覆盖或删除正在运行的 update.py。"""
    try:
        target = os.path.join(root, RUNNER_REL)
        if os.path.abspath(__file__) == os.path.abspath(target):
            return
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.abspath(__file__), target)
    except Exception as error:
        log(root, f'backup runner failed: {error}')


def _restore_runner_if_missing(root: str) -> None:
    path = os.path.join(root, 'update.py')
    if os.path.exists(path):
        return
    try:
        shutil.copyfile(os.path.join(root, RUNNER_REL), path)
        log(root, 'restored update.py from runner backup')
    except Exception as error:
        log(root, f'restore update.py failed: {error}')


def relaunch_app(root: str, pythonw_exe: str) -> None:
    if not os.path.isfile(os.path.join(root, MAIN_SCRIPT)):
        log(root, f'skip relaunch: {MAIN_SCRIPT} not found')
        return
    if not os.path.isfile(pythonw_exe):
        log(root, f'skip relaunch: {pythonw_exe} not found')
        return
    try:
        subprocess.Popen([pythonw_exe, MAIN_SCRIPT], cwd=root, close_fds=True,
                         creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0)
        log(root, f'relaunched {MAIN_SCRIPT} with {pythonw_exe}')
    except Exception as error:
        log(root, f'relaunch failed: {error}')


def list_tags(git_url: str, git_exe: str, root: str) -> list:
    if not git_exe:
        raise RuntimeError('未找到 Git，请检查便携包内的 git 目录')
    code, out, err = run_command([git_exe, 'ls-remote', '--tags', git_url], root, timeout=120)
    if code != 0:
        raise RuntimeError(f'Git 获取版本列表失败 ({code}): {err or out or "未返回错误详情"}')
    tags = parse_remote_tags(out)
    if out.strip() and not tags:
        raise RuntimeError('Git 返回的版本列表格式无效')
    return tags


def _preview_update(options, root: str, git_url: str) -> int:
    if not options.target:
        print('缺少 --target', file=sys.stderr)
        return 2
    print(f'[dry-run] {root}  {read_version(root) or "未知"} -> {options.target}')
    if options.wait_pid:
        print(f'计划等待旧进程 {options.wait_pid} 退出')
    print(f'计划从 {git_url} 下载 {options.target}')
    if options.no_pip:
        print('跳过依赖安装')
    elif options.force_pip:
        print('计划强制安装目标版本依赖')
    else:
        print('目标依赖变化未知，下载后按指纹判断是否安装')
    print('计划切换代码并写入版本号' + ('' if options.no_relaunch else '，然后重启应用'))
    return 0


def run_update(options) -> int:
    root = os.path.abspath(options.root or package_root())
    config = load_update_config(root)
    git_url = options.git_url or resolve_git_url(config)
    if options.dry_run:
        return _preview_update(options, root, git_url)
    error = update_target_error(root, options.git_exe)
    if error:
        print(f'无法更新：{error}', file=sys.stderr)
        return 2
    pip_index = options.pip_index if options.pip_index is not None else resolve_pip_index(config)
    git_exe = find_git_exe(root, options.git_exe)
    python_exe = options.python_exe or os.path.join(root, 'python', 'python.exe')
    pythonw_exe = options.pythonw_exe or os.path.join(root, 'python', 'pythonw.exe')
    log(root, f'update start: git_url={git_url} target={options.target} dry_run={options.dry_run}')

    if not git_exe:
        log(root, 'git not found: expected <root>/git/cmd/git.exe or git on PATH')
        return 2
    if not options.target:
        log(root, 'missing --target')
        return 2

    git = Git(git_exe, root, dry_run=options.dry_run)
    current_version = read_version(root)
    failure = {'reason': ''}
    set_console_title(f'ok-nikke 更新中：{current_version or "未知"} -> {options.target}')

    def abort(reason: str, code: int = 1) -> int:
        failure['reason'] = reason
        record_failure(root, options.target, reason)
        _clear_marker(root)
        log(root, f'更新失败：{reason}')
        log(root, f'当前仍是 {current_version or "未知"}，稍后会自动重启旧版本；详情见 logs/update.log')
        return code

    if options.wait_pid:
        progress(root, 1, '等待旧版本退出…')
        if not wait_for_process_exit(options.wait_pid, options.wait_timeout):
            return abort(f'旧进程 {options.wait_pid} 在 {int(options.wait_timeout)} 秒内没有退出', 2)
    progress(root, 1, f'准备更新到 {options.target}（更新源：{git_url}）')

    _backup_runner(root)
    _write_marker(root, {'target': options.target, 'pid': os.getpid(), 'started': time.time()})

    try:
        ensure_repository(git, root, git_url, current_version)
        old_ref = git.output('rev-parse', 'HEAD').strip()

        progress(root, 2, f'下载 {options.target} 的代码…')
        code, _, err = git.run('fetch', '--depth=1', 'origin', 'tag', options.target)
        if code != 0:
            return abort(f'下载 {options.target} 失败：{err or "网络不可达"}')

        # 先按目标版本安装依赖，失败时工作区仍保留旧版代码。
        if not options.no_pip:
            code, new_requirements, _ = git.run('show', f'{options.target}:{REQUIREMENTS_FILE}')
            old_fingerprint = requirements_fingerprint(_read_text(os.path.join(root, REQUIREMENTS_FILE)) or '')
            new_fingerprint = requirements_fingerprint(new_requirements) if code == 0 else None
            if options.force_pip or (new_fingerprint and new_fingerprint != old_fingerprint):
                progress(root, 3, '依赖有变化，安装依赖（可能需要几分钟）…')
                log(root, f'dependencies changed (force_pip={options.force_pip}), installing before checkout')
                if not _install_requirements(root, python_exe, new_requirements, pip_index, options.dry_run,
                                            options.pip_attempts, options.pip_retry_delay):
                    return abort('安装依赖失败（详见本窗口上方 pip 输出）')
            else:
                progress(root, 3, '依赖没有变化，跳过安装')

        progress(root, 4, f'切换到 {options.target}…')
        code, _, err = git.run('checkout', '--no-overwrite-ignore', options.target)
        if code != 0:
            return abort(f'切换代码失败：{err}')

        write_version(root, options.target, current_version)
        prune_old_tags(git, root, options.target)
        _clear_marker(root)
        _restore_runner_if_missing(root)
        clear_failure(root)
        progress(root, 5, f'更新完成：{current_version or "unknown"} -> {options.target}（重启后生效）')
        log(root, f'update done: {current_version or "unknown"} -> {options.target} (old_ref={old_ref})')
    finally:
        if not options.no_relaunch:
            progress(root, TOTAL_STEPS, '正在重启应用…')
            relaunch_app(root, pythonw_exe)
        if failure['reason'] and not options.dry_run:
            pause_before_exit(root)
    return 0


def _read_text(path: str):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except Exception:
        return None


def _install_requirements(root: str, python_exe: str, requirements_text: str, pip_index: str,
                          dry_run: bool, attempts: int = PIP_ATTEMPTS,
                          retry_delay: float = PIP_RETRY_DELAY) -> bool:
    if not requirements_text.strip():
        log(root, 'target tag has empty requirements.txt, skip pip')
        return True
    target_path = os.path.join(root, TARGET_REQUIREMENTS_REL)
    if not dry_run:
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, 'w', encoding='utf-8') as f:
            f.write(requirements_text)
    command = build_pip_command(python_exe, target_path, pip_index)
    attempts = max(1, int(attempts))
    for attempt in range(1, attempts + 1):
        if dry_run:
            log(root, f'[dry-run] {" ".join(command)}')
            return True
        code, out, err = run_command(command, root, timeout=PIP_TIMEOUT)
        if code == 0:
            log(root, f'pip install ok (attempt {attempt})')
            return True
        log(root, f'pip install failed (attempt {attempt}/{attempts}, code {code}): {err or out}')
        if attempt < attempts:
            time.sleep(max(0.0, float(retry_delay)))
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='ok-nikke update bootstrap')
    parser.add_argument('--target', help='目标 git tag，如 v0.2.0')
    parser.add_argument('--root', default='', help='包根目录（默认本文件所在目录）')
    parser.add_argument('--git-exe', default='', help='git 可执行文件（默认 <root>/git/cmd/git.exe）')
    parser.add_argument('--python-exe', default='', help='pip 用的解释器（默认 <root>/python/python.exe）')
    parser.add_argument('--pythonw-exe', default='', help='重启应用用的解释器（默认 <root>/python/pythonw.exe）')
    parser.add_argument('--git-url', default='', help='覆盖 configs/update.json 里的更新源')
    parser.add_argument('--pip-index', default=None, help='pip 镜像源（默认取配置）')
    parser.add_argument('--wait-pid', type=int, default=0, help='等待该进程退出后再更新')
    parser.add_argument('--wait-timeout', type=float, default=WAIT_PARENT_TIMEOUT)
    parser.add_argument('--list-tags', action='store_true', help='输出远端 tag 列表（JSON）')
    parser.add_argument('--no-pip', action='store_true', help='跳过依赖安装')
    parser.add_argument('--force-pip', action='store_true', help='即使依赖未变也重装依赖')
    parser.add_argument('--no-relaunch', action='store_true', help='更新完不拉起应用（调试用）')
    parser.add_argument('--pip-attempts', type=int, default=PIP_ATTEMPTS, help='pip 失败重试次数')
    parser.add_argument('--pip-retry-delay', type=float, default=PIP_RETRY_DELAY, help='pip 重试间隔秒数')
    parser.add_argument('--dry-run', action='store_true', help='只回显计划，不改动任何文件')
    return parser


def main(argv=None) -> int:
    options = build_parser().parse_args(argv)
    root = os.path.abspath(options.root or package_root())
    if options.list_tags:
        config = load_update_config(root)
        git_url = options.git_url or resolve_git_url(config)
        if options.dry_run:
            print(f'[dry-run] 计划从 {git_url} 查询版本列表')
            return 0
        git_exe = find_git_exe(root, options.git_exe)
        try:
            tags = list_tags(git_url, git_exe, root)
        except RuntimeError as error:
            log(root, str(error), stderr=True)
            return 1
        print(json.dumps(tags))
        return 0
    return run_update(options)


if __name__ == '__main__':
    sys.exit(main())

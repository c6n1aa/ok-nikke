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
import tempfile
import time
from contextlib import ExitStack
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
DEPENDENCY_DIRS = ('Lib/site-packages', 'Scripts')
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


# -S 排除在用的 site-packages。只切换安装前缀，让新脚本仍指向便携包的解释器。
STAGED_PIP = """
import os, runpy, sys
sys.prefix = sys.exec_prefix = sys.argv.pop(1)
sys.path.append(os.path.join(sys.prefix, 'Lib', 'site-packages'))
runpy.run_module('pip', run_name='__main__', alter_sys=True)
"""


def build_pip_command(python_exe: str, requirements_path: str, pip_index: str = ''):
    prefix = os.path.dirname(os.path.abspath(requirements_path))
    command = [
        python_exe, '-I', '-S', '-X', 'utf8', '-c', STAGED_PIP, prefix,
        '--isolated', 'install', '--prefix', prefix,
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


def _replace_file(path: Path, data: bytes) -> None:
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def write_version(root: str, version: str, previous: str | None = None) -> None:
    if previous is not None:
        _replace_file(Path(root, PREV_VERSION_FILE), f'{previous}\n'.encode())
    _replace_file(Path(root, VERSION_FILE), f'{version}\n'.encode())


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
        raise FileNotFoundError(MAIN_SCRIPT)
    subprocess.Popen([pythonw_exe, MAIN_SCRIPT], cwd=root, close_fds=True,
                     creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0)
    log(root, f'relaunched {MAIN_SCRIPT} with {pythonw_exe}')


def _fetch_target(git: Git, tag: str) -> str:
    code, _, err = git.run('fetch', '--depth=1', 'origin', 'tag', tag)
    if code:
        raise RuntimeError(f'下载 {tag} 失败：{err or "网络不可达"}')
    _, ref, _ = git.run('rev-parse', f'refs/tags/{tag}^{{commit}}', check=True)
    _, names, _ = git.run('ls-tree', '--name-only', ref, check=True)
    files = set(names.lower().splitlines())
    if MAIN_SCRIPT not in files or files.intersection({'configs', 'python', 'git', VERSION_FILE, PREV_VERSION_FILE}):
        raise RuntimeError('目标版本缺少入口或包含便携包运行数据，已取消更新')
    return ref


def _changed_requirements(git: Git, ref: str, force: bool) -> str:
    _, requirements, _ = git.run('show', f'{ref}:{REQUIREMENTS_FILE}', check=True)
    fingerprint = requirements_fingerprint(requirements)
    if not fingerprint:
        raise RuntimeError('目标版本的依赖清单为空')
    current = _read_text(os.path.join(git.root, REQUIREMENTS_FILE))
    return requirements if force or fingerprint != requirements_fingerprint(current or '') else ''


def _checkout(git: Git, expected: str) -> None:
    code, _, err = git.run('checkout', '--no-overwrite-ignore', '--detach', expected)
    if code:
        raise RuntimeError(f'切换代码失败：{err}')
    _check_checkout(git, expected)


def _check_checkout(git: Git, expected: str) -> None:
    _, head, _ = git.run('rev-parse', 'HEAD', check=True)
    _, changes, _ = git.run('status', '--porcelain', '--untracked-files=no', check=True)
    if head != expected or changes:
        raise RuntimeError(f'无法确认代码与提交 {expected} 一致：{changes}')


def _restore_checkout(git: Git, old_ref: str) -> None:
    if git.output('rev-parse', 'HEAD') == old_ref:
        _check_checkout(git, old_ref)
    else:
        _checkout(git, old_ref)


def _restore_version(path: Path, content: bytes | None) -> None:
    if content is None:
        path.unlink(missing_ok=True)
    elif not path.exists() or path.read_bytes() != content:
        _replace_file(path, content)


def _switch_dependencies(stage: Path, rollback: ExitStack) -> None:
    for name in DEPENDENCY_DIRS:
        live = stage.parent / name
        saved = stage / f'old-{live.name}'
        if live.exists():
            live.rename(saved)
            rollback.callback(saved.rename, live)
        (stage / name).rename(live)
        rollback.callback(live.rename, stage / name)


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
    set_console_title(f'ok-nikke 更新中：{current_version or "未知"} -> {options.target}')

    def abort(reason: str) -> None:
        record_failure(root, options.target, reason)
        log(root, f'更新失败：{reason}')

    if options.wait_pid:
        progress(root, 1, '等待旧版本退出…')
        if not wait_for_process_exit(options.wait_pid, options.wait_timeout):
            abort(f'旧进程 {options.wait_pid} 在 {int(options.wait_timeout)} 秒内没有退出')
            return 2
    progress(root, 1, f'准备更新到 {options.target}（更新源：{git_url}）')

    _backup_runner(root)
    marker = {'target': options.target, 'pid': os.getpid(), 'started': time.time(), 'version': current_version}
    _write_marker(root, marker)
    rollback = ExitStack()
    stage = None
    failure = ''
    can_restart = True
    try:
        ensure_repository(git, root, git_url, current_version)
        _, old_ref, _ = git.run('rev-parse', 'HEAD', check=True)

        progress(root, 2, f'下载 {options.target} 的代码…')
        target_ref = _fetch_target(git, options.target)
        marker.update(old_ref=old_ref, requirements=file_sha256(os.path.join(root, REQUIREMENTS_FILE)))
        if not options.no_pip:
            requirements = _changed_requirements(git, target_ref, options.force_pip)
            if requirements:
                progress(root, 3, '在临时目录准备依赖（可能需要几分钟）…')
                stage = Path(tempfile.mkdtemp(prefix='.update-', dir=Path(root, 'python')))
                marker['stage'] = str(stage)
                if not _install_requirements(root, python_exe, requirements, pip_index, stage,
                                            options.pip_attempts, options.pip_retry_delay):
                    raise RuntimeError('安装依赖失败（详见本窗口上方 pip 输出）')
            else:
                progress(root, 3, '依赖没有变化，跳过安装')

        _write_marker(root, marker)
        log(root, f'切换前状态：{marker}')
        progress(root, 4, f'切换到 {options.target}…')
        rollback.callback(_restore_checkout, git, old_ref)
        _checkout(git, target_ref)
        if stage:
            _switch_dependencies(stage, rollback)
        for name in (VERSION_FILE, PREV_VERSION_FILE):
            path = Path(root, name)
            rollback.callback(_restore_version, path, path.read_bytes() if path.exists() else None)
        write_version(root, options.target, current_version)
        _restore_runner_if_missing(root)
        clear_failure(root)
        progress(root, 5, f'已切换版本：{current_version} -> {options.target}')
        if not options.no_relaunch:
            progress(root, TOTAL_STEPS, '正在重启应用…')
            relaunch_app(root, pythonw_exe)
        rollback.pop_all()
    except (Exception, KeyboardInterrupt) as error:
        failure = str(error) or '更新已中断'
        try:
            rollback.close()
        except Exception as restore_error:
            can_restart = False
            failure += f'。回滚未完成：{restore_error}。已停止自动重启，请保留原目录并另行解压完整便携包'
    finally:
        _clear_marker(root)
        if stage and can_restart:
            shutil.rmtree(stage, ignore_errors=True)

    if failure:
        abort(failure)
        if can_restart and not options.no_relaunch:
            progress(root, TOTAL_STEPS, f'正在重新启动 {current_version}…')
            try:
                relaunch_app(root, pythonw_exe)
            except OSError as error:
                abort(f'{failure}。重启旧版本失败：{error}，请手动运行 ok-nikke.exe')
        pause_before_exit(root)
        return 1
    prune_old_tags(git, root, options.target)
    log(root, f'update done: {current_version} -> {options.target} (old_ref={old_ref})')
    return 0


def _read_text(path: str):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except Exception:
        return None


def _stage_dependencies(stage: Path) -> None:
    for name in DEPENDENCY_DIRS:
        source = stage.parent / name
        destination = stage / name
        if destination.exists():
            shutil.rmtree(destination)
        if source.exists():
            shutil.copytree(source, destination, ignore=shutil.ignore_patterns('__pycache__'))
        else:
            destination.mkdir(parents=True)


def _install_requirements(root: str, python_exe: str, requirements_text: str, pip_index: str,
                          stage: Path, attempts: int = PIP_ATTEMPTS,
                          retry_delay: float = PIP_RETRY_DELAY) -> bool:
    target_path = stage / REQUIREMENTS_FILE
    target_path.write_text(requirements_text, encoding='utf-8')
    command = build_pip_command(python_exe, str(target_path), pip_index)
    attempts = max(1, int(attempts))
    for attempt in range(1, attempts + 1):
        _stage_dependencies(stage)
        code, out, err = run_command(command, str(stage), timeout=PIP_TIMEOUT)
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

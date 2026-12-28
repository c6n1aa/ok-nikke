"""与根目录 update.py 共用 configs/update.json，更新流程见 docs/release.md。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from http.client import HTTPException
from pathlib import Path

try:
    import update as _update
except Exception:
    _update = None

UPDATE_SCRIPT = 'update.py'
UPDATE_CONFIG_REL = os.path.join('configs', 'update.json')
if _update is not None:
    UPDATE_CONFIG_REL = _update.UPDATE_CONFIG_REL

UPDATE_FAILED_REL = os.path.join('configs', 'update_failed.json')
if _update is not None:
    UPDATE_FAILED_REL = _update.FAILED_REL

CREATE_NEW_CONSOLE = 0x00000010

DEFAULT_UPDATE_CONFIG = {
    'channel': 'auto',
    'custom_git_url': '',
    'pip_index': 'auto',
    'update_method': 'manual',
}
if _update is not None:
    DEFAULT_UPDATE_CONFIG = dict(_update.DEFAULT_UPDATE_CONFIG)

CHANNEL_OPTIONS = (
    ('auto', '自动（按系统语言）'),
    ('github', 'GitHub'),
    ('cnb', 'CNB 镜像'),
)
CHANNEL_VALUES = tuple(value for value, _ in CHANNEL_OPTIONS)

PIP_INDEX_OPTIONS = (
    ('auto', '自动（按系统语言）'),
    ('pypi', '官方 PyPI'),
    ('tuna', '清华镜像'),
    ('aliyun', '阿里云镜像'),
    ('tencent', '腾讯云镜像'),
)
PIP_INDEX_VALUES = tuple(value for value, _ in PIP_INDEX_OPTIONS)

LIST_TAGS_TIMEOUT = 120
UPDATE_LAUNCH_TIMEOUT = 30
MAX_TAGS = 30
MAX_VERSION_OPTIONS = 5

# 节标题须与 .github/scripts/release_notes.py 生成的正文一致。
_SECTION_HEADING_RE = re.compile(r'^###[ \t]+(.+?)\s*$', re.MULTILINE)
_MARKDOWN_LINK_RE = re.compile(r'\[([^\]]*)\]\([^)]*\)')

LOCAL_NOTES_DIR = 'changelog'
_TAG_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]*')
_VERSION_RE = re.compile(r'v?\d+(?:\.\d+){0,2}(?:[-+][a-zA-Z0-9._+-]+)?')
_MAX_NOTES_BYTES = 128 * 1024


def package_root() -> str:
    try:
        script = os.path.abspath(sys.argv[0])
        if os.path.isfile(script):
            return os.path.dirname(script)
    except Exception:
        pass
    return os.getcwd()


def is_development_build(version: str | None) -> bool:
    return not version or version == 'dev' or (Path(package_root()) / '.venv').is_dir()


def config_path(root: str | None = None) -> str:
    return os.path.join(root or package_root(), UPDATE_CONFIG_REL)


def update_script_path(root: str | None = None) -> str:
    return os.path.join(root or package_root(), UPDATE_SCRIPT)


def python_exe(root: str | None = None) -> str:
    bundled = os.path.join(root or package_root(), 'python', 'python.exe')
    if os.path.isfile(bundled):
        return bundled
    return sys.executable


def load(root: str | None = None) -> dict:
    config = dict(DEFAULT_UPDATE_CONFIG)
    try:
        with open(config_path(root), encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return config
    if isinstance(data, dict):
        for key in DEFAULT_UPDATE_CONFIG:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                config[key] = value.strip()
    if config.get('channel') not in CHANNEL_VALUES:
        config['channel'] = DEFAULT_UPDATE_CONFIG['channel']
    config['pip_index'] = _normalize_pip_index(config.get('pip_index'))
    return config


def _normalize_pip_index(value) -> str:
    text = str(value or '').strip()
    if text in PIP_INDEX_VALUES or text.startswith('http'):
        return text
    return DEFAULT_UPDATE_CONFIG['pip_index']


def save(config: dict, root: str | None = None) -> bool:
    payload = dict(DEFAULT_UPDATE_CONFIG)
    for key in payload:
        value = config.get(key)
        if isinstance(value, str):
            payload[key] = value.strip()
    if payload['channel'] not in CHANNEL_VALUES:
        payload['channel'] = DEFAULT_UPDATE_CONFIG['channel']
    payload['pip_index'] = _normalize_pip_index(payload.get('pip_index'))
    path = config_path(root)
    tmp_path = None
    try:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, delete=False) as f:
            tmp_path = f.name
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def channel_label(channel: str) -> str:
    for value, label in CHANNEL_OPTIONS:
        if value == channel:
            return label
    return CHANNEL_OPTIONS[0][1]


def pip_index_label(value: str) -> str:
    for candidate, label in PIP_INDEX_OPTIONS:
        if candidate == value:
            return label
    return PIP_INDEX_OPTIONS[0][1]


def resolve_git_url(config: dict) -> str:
    if _update is not None:
        return _update.resolve_git_url(config)
    if config.get('channel') == 'custom':
        return str(config.get('custom_git_url') or '')
    return ''


def resolve_pip_index(config: dict, language_id: int | None = None) -> str:
    if _update is not None:
        return _update.resolve_pip_index(config, language_id=language_id)
    return ''


def version_key(tag: str):
    if _update is not None:
        return _update.version_key(tag)
    return (0, 0, 0, 0, ((1, 0, str(tag)),))


def compare(left: str, right: str) -> int:
    left_key, right_key = version_key(left), version_key(right)
    if left_key > right_key:
        return 1
    if left_key < right_key:
        return -1
    return 0


def is_prerelease(tag: str) -> bool:
    if _update is not None:
        return _update.version_key(tag)[3] == 0
    return not re.match(r'^v?\d+(?:\.\d+)*$', str(tag or '').strip())


def stable_tags(tags) -> list:
    return [str(tag) for tag in (tags or []) if not is_prerelease(str(tag))]


def selectable_versions(tags, current_version: str, limit: int = MAX_VERSION_OPTIONS) -> list:
    if limit <= 0:
        return []
    stable = stable_tags(tags)
    if not stable:
        return []
    others = [tag for tag in stable if tag != str(current_version or '')]
    return (others or list(stable))[:limit]


def newest_stable_update(tags, current_version: str):
    return next((tag for tag in stable_tags(tags) if compare(tag, current_version) > 0), None)


def newest_prerelease_update(tags, current_version: str):
    return next((str(tag) for tag in (tags or [])
                 if is_prerelease(str(tag)) and compare(str(tag), current_version) > 0), None)


def parse_tags(stdout: str, *, strict: bool = False) -> list:
    try:
        tags = json.loads(stdout)
        if not isinstance(tags, list) or (strict and any(not isinstance(t, str) or not t.strip() for t in tags)):
            raise ValueError('invalid tag list')
    except (TypeError, ValueError) as error:
        if strict:
            raise ValueError('版本列表格式无效') from error
        return []
    return [str(tag) for tag in tags if str(tag).strip()][:MAX_TAGS]


def build_list_tags_command(root: str | None = None) -> list:
    return [python_exe(root), update_script_path(root), '--root', root or package_root(), '--list-tags']


def list_remote_tags(root: str | None = None, timeout: int = LIST_TAGS_TIMEOUT):
    if not os.path.isfile(update_script_path(root)):
        return [], f'未找到 {UPDATE_SCRIPT}'
    try:
        completed = subprocess.run(
            build_list_tags_command(root), cwd=root or package_root(), timeout=timeout,
            capture_output=True, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
            creationflags=0x08000000 if os.name == 'nt' else 0,
        )
    except subprocess.TimeoutExpired:
        return [], '检查更新超时'
    except Exception as error:
        return [], f'{type(error).__name__}: {error}'
    if completed.returncode != 0:
        detail = (completed.stderr or b'').decode('utf-8', 'replace').strip()
        return [], detail.splitlines()[-1] if detail else f'退出码 {completed.returncode}'
    try:
        return parse_tags(completed.stdout.decode('utf-8'), strict=True), ''
    except ValueError:
        return [], '版本列表格式无效'


def release_notes_text(body: str, locale: str = 'zh_CN') -> str:
    text = str(body or '').replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    parts = _SECTION_HEADING_RE.split(text)
    sections = {title.strip().lower(): content.strip() for title, content in zip(parts[1::2], parts[2::2], strict=True)}
    chinese = locale.lower().startswith('zh')
    if sections.keys() & {'更新日志', 'release notes', 'changelog'}:
        zh = sections.get('更新日志', '')
        en = sections.get('release notes') or sections.get('changelog', '')
        text = (zh or en) if chinese else (en or zh)
    lines = []
    after_heading = False
    for raw in text.split('\n'):
        line = raw.strip()
        if not line:
            if not after_heading:
                lines.append('')
            continue
        line = _MARKDOWN_LINK_RE.sub(r'\1', line).replace('**', '').replace('`', '')
        after_heading = line.startswith('#')
        if after_heading:
            heading = line.lstrip('#').strip()
            line = f'【{heading}】' if chinese else heading
        elif line[:2] in ('- ', '* '):
            line = f'• {line[2:].strip()}'
        elif line.startswith('>'):
            line = line.lstrip('> ').strip()
        lines.append(line)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def latest_local_release(root: str | None = None) -> str:
    folder = Path(root or package_root()) / LOCAL_NOTES_DIR
    tags = (file.stem for file in folder.glob('v*.md') if _VERSION_RE.fullmatch(file.stem) and file.is_file())
    return max(tags, key=version_key, default='')


def read_release_notes(tag: str, root: str | None = None, *, locale: str = 'zh_CN') -> str:
    tag = str(tag or '').strip()
    if not _TAG_RE.fullmatch(tag):
        return ''
    path = os.path.join(root or package_root(), LOCAL_NOTES_DIR, f'{tag}.md')
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except (OSError, UnicodeError):
        return ''
    return release_notes_text(text, locale)


def fetch_release_notes(tag: str, git_url: str, locale: str) -> str:
    if _update is None or not _VERSION_RE.fullmatch(tag):
        return ''
    if git_url == _update.GITHUB_GIT_URL:
        repo = git_url.removeprefix('https://github.com/').removesuffix('.git')
        base = f'https://raw.githubusercontent.com/{repo}/refs/tags'
    elif git_url == _update.CNB_GIT_URL:
        base = f'{git_url}/-/git/raw'
    else:
        return ''
    url = f'{base}/{tag}/{LOCAL_NOTES_DIR}/{tag}.md'
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            data = response.read(_MAX_NOTES_BYTES + 1)
        if len(data) > _MAX_NOTES_BYTES:
            return ''
        body = data.decode('utf-8-sig').strip()
        if body.startswith('<') or '\x00' in body:
            return ''
        return release_notes_text(body, locale)
    except (OSError, HTTPException, ValueError):
        return ''


def build_update_command(target: str, root: str | None = None, wait_pid: int = 0) -> list:
    root = root or package_root()
    return [python_exe(root), '-I', '-S', update_script_path(root), '--root', root, '--target', target,
            '--wait-pid', str(int(wait_pid or 0))]


def start_update(target: str, root: str | None = None, wait_pid: int = 0):
    if not target:
        raise ValueError('缺少目标版本')
    root = root or package_root()
    if not os.path.isfile(update_script_path(root)):
        raise FileNotFoundError(f'未找到 {UPDATE_SCRIPT}')
    if _update is None or not hasattr(_update, 'update_target_error'):
        raise RuntimeError('无法确认更新目录，请手动下载完整便携包')
    error = _update.update_target_error(root)
    if error:
        raise RuntimeError(error)
    return subprocess.Popen(
        build_update_command(target, root, wait_pid), cwd=root,
        close_fds=True, creationflags=CREATE_NEW_CONSOLE if os.name == 'nt' else 0,
    )


def read_versions(root: str | None = None) -> tuple:
    current, previous = '', ''
    base = root or package_root()
    for name, setter in (('version.txt', 'current'), ('version.txt.prev', 'previous')):
        try:
            with open(os.path.join(base, name), encoding='utf-8') as f:
                value = f.read().lstrip('\ufeff').strip()
        except OSError:
            value = ''
        if setter == 'current':
            current = value
        else:
            previous = value
    return current, previous


def read_update_failure(root: str | None = None):
    try:
        with open(os.path.join(root or package_root(), UPDATE_FAILED_REL), encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    reason = str(data.get('reason') or '').strip()
    if not reason:
        return None
    return {'target': str(data.get('target') or '').strip(), 'reason': reason}

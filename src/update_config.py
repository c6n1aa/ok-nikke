"""更新源配置 + 「检查/执行更新/读更新说明」的薄封装（无 UI，无新依赖）。

设计要点：
- 配置读写 `configs/update.json`，与根目录 `update.py` **共用同一份文件与字段名**；
- 检查更新 / 执行更新一律通过子进程调用根目录 `update.py`，UI 里不写任何 git/pip 逻辑，
  保证「唯一实现」在 update.py（这也是为什么本模块只是薄封装）；
- 更新说明只读本地 `changelog/<tag>.md`（随 tag 提交的文件），不联网；
- `update.py` 是零第三方依赖的脚本，因此这里只 import 标准库 + 可选地 import 它复用常量。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

try:  # 根目录 update.py：tag 解析 / 更新源解析的唯一实现；缺失时降级（见下）
    import update as _update
except Exception:  # pragma: no cover - 只在包被破坏/极老版本 tag 下发生
    _update = None

UPDATE_SCRIPT = 'update.py'
# 与 update.py 指向同一份文件；update.py 可用时直接复用它的定义，避免两边漂移
UPDATE_CONFIG_REL = os.path.join('configs', 'update.json')
if _update is not None:
    UPDATE_CONFIG_REL = _update.UPDATE_CONFIG_REL

# 上次更新的失败记录（由 update.py 落盘，这里读出来在「关于」页提示用户）
UPDATE_FAILED_REL = os.path.join('configs', 'update_failed.json')
if _update is not None:
    UPDATE_FAILED_REL = _update.FAILED_REL

# 给更新子进程一个新控制台：进度与失败原因对用户可见（原来 CREATE_NO_WINDOW 是全隐身）
CREATE_NEW_CONSOLE = 0x00000010

# 与 update.py 的 DEFAULT_UPDATE_CONFIG 保持一致（若 update.py 可用则以它为准，避免漂移）
DEFAULT_UPDATE_CONFIG = {
    'channel': 'auto',
    'custom_git_url': '',
    'pip_index': 'auto',
    'update_method': 'manual',
}
if _update is not None:
    DEFAULT_UPDATE_CONFIG = dict(_update.DEFAULT_UPDATE_CONFIG)

# 更新源下拉项：(channel 值, 显示名)；不再提供「自定义 URL」，
# 历史配置里残留的 custom 会在 load() 里归一化为 auto（update.py 自身仍保留 custom 能力，供手改配置使用）
CHANNEL_OPTIONS = (
    ('auto', '自动（按系统语言）'),
    ('github', 'GitHub'),
    ('cnb', 'CNB 镜像'),
)
CHANNEL_VALUES = tuple(value for value, _ in CHANNEL_OPTIONS)

# pip 镜像源下拉项：(pip_index 值, 显示名)；auto 按系统语言选（中文走国内镜像，其它走官方 PyPI），
# 具体 URL 解析在 update.py 的 resolve_pip_index。手改 configs/update.json 里的自定 URL（http 开头）仍透传。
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
# 「关于」卡片版本下拉最多列几个正式版（tag 多了下拉会过长）
MAX_VERSION_OPTIONS = 5

# Release 正文按节排列（见 .github/scripts/release_notes.py），更新说明只取「更新日志」一节
_CHANGELOG_HEADING_RE = re.compile(r'^###\s*更新日志\s*$', re.MULTILINE)
_SECTION_HEADING_RE = re.compile(r'^###\s', re.MULTILINE)
_MARKDOWN_LINK_RE = re.compile(r'\[([^\]]*)\]\([^)]*\)')

# 本地更新说明：随 tag 提交的 changelog/<tag>.md（手写更新日志；CNB 镜像里由 CI 额外补一份
# 生成的 Release 正文）。更新完成后目标 tag 的代码就在本地，可离线读，不必访问 GitHub。
LOCAL_NOTES_DIR = 'changelog'
_TAG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*\Z')


def package_root() -> str:
    """包根目录：优先 main.py 所在目录（框架路径也基于 argv[0]），退化到 cwd。"""
    try:
        script = os.path.abspath(sys.argv[0])
        if os.path.isfile(script):
            return os.path.dirname(script)
    except Exception:
        pass
    return os.getcwd()


def config_path(root: str | None = None) -> str:
    return os.path.join(root or package_root(), UPDATE_CONFIG_REL)


def update_script_path(root: str | None = None) -> str:
    return os.path.join(root or package_root(), UPDATE_SCRIPT)


def python_exe(root: str | None = None) -> str:
    """执行 update.py 用的解释器：优先包内独立解释器，开发环境用当前解释器。"""
    bundled = os.path.join(root or package_root(), 'python', 'python.exe')
    if os.path.isfile(bundled):
        return bundled
    return sys.executable


def load(root: str | None = None) -> dict:
    """读更新源配置；缺失/损坏/字段非法时回落到默认值。"""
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
    """pip_index 取值：已知镜像/自定 URL（http 开头）保留，其余（旧空串等）归一化为 auto。"""
    text = str(value or '').strip()
    if text in PIP_INDEX_VALUES or text.startswith('http'):
        return text
    return DEFAULT_UPDATE_CONFIG['pip_index']


def save(config: dict, root: str | None = None) -> bool:
    """写更新源配置：只落允许的键，非法 channel / pip_index 归一化，缺目录自动创建。"""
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
    """把 channel + custom_git_url 解析成实际 git 地址（复用 update.py 的实现）。"""
    if _update is not None:
        return _update.resolve_git_url(config)
    if config.get('channel') == 'custom':
        return str(config.get('custom_git_url') or '')
    return ''


def resolve_pip_index(config: dict, language_id: int | None = None) -> str:
    """把 pip_index 解析成实际 index URL（复用 update.py 的实现；UI 不直接用它）。"""
    if _update is not None:
        return _update.resolve_pip_index(config, language_id=language_id)
    return ''


def version_key(tag: str):
    """tag 排序键（复用 update.py，保证 UI 与更新流程判定一致）。"""
    if _update is not None:
        return _update.version_key(tag)
    return (0, 0, 0, 0, ((1, 0, str(tag)),))


def compare(left: str, right: str) -> int:
    """-1/0/1：left 相对 right 的新旧。"""
    left_key, right_key = version_key(left), version_key(right)
    if left_key > right_key:
        return 1
    if left_key < right_key:
        return -1
    return 0


def is_prerelease(tag: str) -> bool:
    """是否为预发布/非正式 tag（含 alpha/beta 等后缀，或非版本号形式）。

    判定与 update.py 的 version_key 同源（正式版 > 预发布），避免两处漂移。
    """
    if _update is not None:
        return _update.version_key(tag)[3] == 0
    return not re.match(r'^v?\d+(?:\.\d+)*$', str(tag or '').strip())


def stable_tags(tags) -> list:
    """只保留正式版 tag（保持传入顺序）。"""
    return [str(tag) for tag in (tags or []) if not is_prerelease(str(tag))]


def selectable_versions(tags, current_version: str, limit: int = MAX_VERSION_OPTIONS) -> list:
    """版本下拉的候选：只取正式版、去掉当前版本、最多 limit 个（保持传入的新→旧顺序）。

    排除当前版本后为空（远端只有当前版本这一个正式 tag）时保留它自己，
    让下拉显示「当前版本」而不是空列表。
    """
    if limit <= 0:
        return []
    stable = stable_tags(tags)
    if not stable:
        return []
    others = [tag for tag in stable if tag != str(current_version or '')]
    return (others or list(stable))[:limit]


def newest_stable_update(tags, current_version: str):
    """比当前版本新的最新正式版；没有返回 None（导航徽标与「发现新版本」的唯一判定依据）。"""
    return next((tag for tag in stable_tags(tags) if compare(tag, current_version) > 0), None)


def newest_prerelease_update(tags, current_version: str):
    """比当前版本新的最新预发布；仅用于状态文案提示，不参与徽标与版本下拉。

    按传入顺序取第一个：列表来自 parse_remote_tags，已是新→旧排序。
    """
    return next((str(tag) for tag in (tags or [])
                 if is_prerelease(str(tag)) and compare(str(tag), current_version) > 0), None)


def parse_tags(stdout: str, *, strict: bool = False) -> list:
    """解析 --list-tags 的输出；查询时严格区分无效响应和空列表。"""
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
    """检查更新：返回 (tags, error)，tags 为新到旧排序，error 为空表示成功。

    走子进程调 update.py：git 由包内 `git/cmd/git.exe` 提供，不依赖用户环境。
    """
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


def release_notes_text(body: str) -> str:
    """Release 正文 → 卡片正文：只取「更新日志」一节，markdown 转纯文本。

    卡片正文是纯文本 label（框架 ChangeLogView），所以 `#### 标题`/`- 条目`/链接都要转写；
    没有「更新日志」标题时（手写 Release）整段都当正文，总比什么都不显示好。
    """
    text = str(body or '').replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    match = _CHANGELOG_HEADING_RE.search(text)
    if match:
        rest = text[match.end():]
        end = _SECTION_HEADING_RE.search(rest)
        text = rest[:end.start()] if end else rest
    lines = []
    for raw in text.split('\n'):
        line = raw.strip()
        if not line:
            lines.append('')
            continue
        line = _MARKDOWN_LINK_RE.sub(r'\1', line).replace('**', '').replace('`', '')
        if line.startswith('#'):
            line = f'【{line.lstrip("#").strip()}】'
        elif line[:2] in ('- ', '* '):
            line = f'• {line[2:].strip()}'
        elif line.startswith('>'):
            line = line.lstrip('> ').strip()
        lines.append(line)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def read_release_notes(tag: str, root: str | None = None) -> str:
    """读该版本的更新说明：本地 `changelog/<tag>.md` → 卡片纯文本；没有或读不到返回空串。

    更新/降级完成后目标 tag 的代码就在本地，所以这是纯本地读取、不联网；CNB 镜像没有 Release，
    由 CI 在同步镜像时用生成的 Release 正文补写这个文件（见 .github/workflows/build.yml）。
    tag 非法（空、带路径分隔符等）时直接返回空串，避免拼出包外路径。
    """
    tag = str(tag or '').strip()
    if not _TAG_RE.match(tag):
        return ''
    path = os.path.join(root or package_root(), LOCAL_NOTES_DIR, f'{tag}.md')
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return ''
    return release_notes_text(text)


def build_update_command(target: str, root: str | None = None, wait_pid: int = 0) -> list:
    root = root or package_root()
    return [python_exe(root), update_script_path(root), '--root', root, '--target', target,
            '--wait-pid', str(int(wait_pid or 0))]


def start_update(target: str, root: str | None = None, wait_pid: int = 0):
    """启动 update.py（不等待）：它会等本进程退出后再 fetch/checkout/pip。

    用 CREATE_NEW_CONSOLE 开一个控制台窗口：拉代码/装依赖/失败原因都看得见，
    否则用户只看到「应用关掉、过一会儿自己回来」。进度同时写 logs/update.log。
    """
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
    """返回 (当前版本, 上一版本)（来自 version.txt / version.txt.prev，缺失为空串）。"""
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
    """上次更新失败的记录：{'target','reason'}；无记录或文件损坏返回 None。

    由 update.py 写在 configs/update_failed.json（成功更新时会被删掉），
    这里读出来在「关于 → 应用更新」里回显，避免用户「更新完还是旧版本但不知道为什么」。
    """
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

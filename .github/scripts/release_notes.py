"""发布说明的生成和手写覆盖规则见 docs/release.md。"""

from __future__ import annotations

import argparse
import dataclasses
import os
import re
import subprocess
import sys
from pathlib import Path

PROJECT = 'ok-nikke'
PACKAGE = 'ok-nikke-win32-portable.zip'
TAG_PATTERN = 'v*'
HANDWRITTEN_DIR = 'changelog'
RELEASE_TAG = re.compile(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta)\.[0-9]+)?')
LAUNCHER_PATHS = ('launcher',)

SECTION_ORDER = ('breaking', 'feat', 'fix', 'perf', 'other')
SECTION_TITLES = {
    'breaking': '不兼容变更',
    'feat': '新功能',
    'fix': '问题修复',
    'perf': '性能优化',
    'other': '其他改动',
}
ENGLISH_TITLES = {
    'breaking': 'Breaking changes',
    'feat': 'New features',
    'fix': 'Bug fixes',
    'perf': 'Performance improvements',
    'other': 'Other changes',
}
TYPE_SECTIONS = {
    'feat': 'feat',
    'fix': 'fix',
    'perf': 'perf',
    'revert': 'other',
    'refactor': 'other',
}
NOISE_TYPES = frozenset({'docs', 'chore', 'ci', 'test', 'build', 'style'})

CONVENTIONAL_RE = re.compile(
    r'^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^()]+)\))?(?P<breaking>!)?: (?P<desc>.+)$'
)
BREAKING_BODY_RE = re.compile(r'^BREAKING[ -]CHANGE:', re.MULTILINE)

LAUNCHER_HINT = '本次更新包含入口程序变更，应用内更新无法覆盖，请重新下载完整便携包。'
ENGLISH_LAUNCHER_HINT = 'The launcher has changed. Download the full portable package to update the launcher.'
ZH_HEADING = '### 更新日志'
EN_HEADING = '### Release Notes'


@dataclasses.dataclass(frozen=True)
class Commit:
    subject: str
    desc: str
    type: str = ''
    scope: str = ''
    breaking: bool = False


def parse_commit(subject: str, body: str = '') -> Commit:
    subject = subject.strip()
    breaking = bool(BREAKING_BODY_RE.search(body))
    match = CONVENTIONAL_RE.match(subject)
    if not match:
        return Commit(subject=subject, desc=subject, breaking=breaking)
    return Commit(
        subject=subject,
        desc=match.group('desc'),
        type=match.group('type').lower(),
        scope=match.group('scope') or '',
        breaking=breaking or bool(match.group('breaking')),
    )


def select_sections(commits: list[Commit]) -> dict[str, list[Commit]]:
    sections: dict[str, list[Commit]] = {key: [] for key in SECTION_ORDER}
    noise: list[Commit] = []
    for commit in commits:
        if commit.breaking:
            sections['breaking'].append(commit)
            continue
        section = TYPE_SECTIONS.get(commit.type)
        if section:
            sections[section].append(commit)
        elif commit.type in NOISE_TYPES:
            noise.append(commit)
        else:
            sections['other'].append(commit)
    if not any(sections.values()):
        sections['other'] = noise
    return sections


def render_entry(commit: Commit) -> str:
    prefix = f'**{commit.scope}**: ' if commit.scope else ''
    return f'- {prefix}{commit.desc}'


def render_changelog(
    commits: list[Commit],
    *,
    tag: str,
    prev_tag: str | None,
    handwritten: str | None = None,
    launcher_hint: bool = False,
    english: bool = False,
) -> str:
    """CI 直接采用随标签提交的日志。若启动器有改动，须在生成该文件时写入完整包下载提示。"""
    if handwritten is not None:
        changelog = handwritten.strip()
    elif prev_tag is None:
        changelog = 'First release.' if english else '首个版本发布。'
    else:
        sections = select_sections(commits)
        titles = ENGLISH_TITLES if english else SECTION_TITLES
        section_blocks = []
        for key in SECTION_ORDER:
            entries = sections[key]
            if entries:
                lines = [f'#### {titles[key]}', '']
                lines.extend(render_entry(commit) for commit in entries)
                section_blocks.append('\n'.join(lines))
        empty = 'No user-facing changes in this release.' if english else '本次发布没有需要列出的变更。'
        changelog = '\n\n'.join(section_blocks) or empty
    if launcher_hint and handwritten is None:
        changelog = f'{changelog}\n\n- {ENGLISH_LAUNCHER_HINT if english else LAUNCHER_HINT}'
    return changelog


def validate_bilingual(text: str) -> None:
    headings = re.split(r'^###[ \t]+(.+?)\s*$', text.strip(), flags=re.MULTILINE)
    if len(headings) != 5 or headings[0] or headings[1] != '更新日志' or headings[3] != 'Release Notes':
        raise ValueError(f'请依次填写 {ZH_HEADING} 和 {EN_HEADING} 两节')

    def entries(section):
        return [line.strip() for line in section.splitlines() if line.strip() and not line.startswith('#')]

    zh, en = entries(headings[2]), entries(headings[4])
    if not re.search(r'[\u4e00-\u9fff]', ''.join(zh)) or not re.search('[a-zA-Z]', ''.join(en)):
        raise ValueError('更新日志需同时包含简体中文与英文正文')
    if set(zh) & set(en):
        raise ValueError('中英文日志仍有重复的原文，请逐条改写提交摘要')


def render_body(
    commits: list[Commit],
    *,
    tag: str,
    prev_tag: str | None,
    repo: str,
    handwritten: str | None = None,
    launcher_changed: bool = False,
) -> str:
    blocks: list[str] = []

    if '-' in tag:
        blocks.append('> 本版本为预发布版，不参与应用内更新提示，仅供手动下载。\n'
                      '> This prerelease is available by manual download only.')

    changelog = render_changelog(commits, tag=tag, prev_tag=prev_tag, handwritten=handwritten)
    blocks.append(changelog if changelog.startswith(ZH_HEADING) else f'{ZH_HEADING}\n\n{changelog}')

    if launcher_changed and handwritten is None:
        blocks.append(f'> {LAUNCHER_HINT}')

    blocks.append(
        '### 下载说明 / Download\n\n'
        f'* [{PACKAGE}](https://github.com/{repo}/releases/download/{tag}/{PACKAGE}) '
        '完整便携包 / Portable package\n'
        '* 解压后以管理员身份运行 `ok-nikke.exe`。\n'
        '* Extract the archive and run `ok-nikke.exe` as administrator.'
    )

    if prev_tag is not None:
        blocks.append(
            f'**完整变更记录** / **Full changelog** [{prev_tag}...{tag}]'
            f'(https://github.com/{repo}/compare/{prev_tag}...{tag})'
        )

    return '\n\n'.join(blocks) + '\n'


def run_git(root: str | Path, *args: str) -> str:
    result = subprocess.run(
        ['git', '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def find_prev_tag(root: str | Path, ref: str) -> str | None:
    try:
        return run_git(root, 'describe', '--tags', '--abbrev=0', '--match', TAG_PATTERN, f'{ref}^').strip() or None
    except RuntimeError:
        return None


def resolve_end_ref(root: str | Path, tag: str) -> str:
    try:
        run_git(root, 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}')
    except RuntimeError:
        return 'HEAD'
    return tag


def read_handwritten(root: str | Path, tag: str) -> str | None:
    path = Path(root) / HANDWRITTEN_DIR / f'{tag}.md'
    return path.read_text(encoding='utf-8-sig') if path.is_file() else None


def version_logs(paths: str) -> list[str]:
    return [path for path in paths.splitlines()
            if re.fullmatch(rf'{HANDWRITTEN_DIR}/{RELEASE_TAG.pattern}\.md', path)]


def stage_changelog(root: str | Path, tag: str) -> None:
    if not RELEASE_TAG.fullmatch(tag) or resolve_end_ref(root, tag) != 'HEAD':
        raise ValueError('请指定尚未发布的正式版、alpha 或 beta 标签')
    validate_bilingual(read_handwritten(root, tag) or '')
    current = f'{HANDWRITTEN_DIR}/{tag}.md'
    tracked = version_logs(run_git(root, 'ls-files', '--', HANDWRITTEN_DIR))
    old = [path for path in tracked if path != current]
    for path in old:
        ref = f'refs/tags/{Path(path).stem}'
        if run_git(root, 'diff', '--name-only', ref, '--', path):
            raise ValueError(f'{path} 与 {ref} 中的日志不一致，已停止清理')
    if old:
        run_git(root, 'rm', '--', *old)
    run_git(root, 'add', '--', current)


def check_release(root: str | Path, tag: str) -> None:
    current = f'{HANDWRITTEN_DIR}/{tag}.md'
    paths = run_git(root, 'ls-tree', '-r', '--name-only', 'HEAD', '--', HANDWRITTEN_DIR)
    if version_logs(paths) != [current]:
        raise ValueError(f'发布提交应只保留 {current} 这一份版本日志')
    validate_bilingual(run_git(root, 'show', f'HEAD:{current}').removeprefix('\ufeff'))


def read_commits(root: str | Path, prev_tag: str, tag: str) -> list[Commit]:
    raw = run_git(root, 'log', '--no-merges', '--format=%s%x1f%b%x1e', f'{prev_tag}..{tag}')
    commits = []
    for chunk in raw.split('\x1e'):
        chunk = chunk.strip('\n')
        if not chunk:
            continue
        subject, _, body = chunk.partition('\x1f')
        commits.append(parse_commit(subject, body))
    return commits


def launcher_changed(root: str | Path, prev_tag: str | None, tag: str) -> bool:
    if prev_tag is None:
        return False
    return bool(run_git(root, 'diff', '--name-only', prev_tag, tag, '--', *LAUNCHER_PATHS).strip())


def build_body(root: str | Path, tag: str, repo: str) -> str:
    end_ref = resolve_end_ref(root, tag)
    prev_tag = find_prev_tag(root, end_ref)
    commits = read_commits(root, prev_tag, end_ref) if prev_tag else []
    handwritten = read_handwritten(root, tag)
    if handwritten is None and end_ref != 'HEAD':
        path = f'{HANDWRITTEN_DIR}/{tag}.md'
        ref = f'refs/tags/{tag}'
        if run_git(root, 'ls-tree', ref, '--', path):
            handwritten = run_git(root, 'show', f'{ref}:{path}').removeprefix('\ufeff')
    return render_body(
        commits,
        tag=tag,
        prev_tag=prev_tag,
        repo=repo,
        handwritten=handwritten,
        launcher_changed=launcher_changed(root, prev_tag, end_ref),
    )


def build_changelog(root: str | Path, tag: str) -> str:
    end_ref = resolve_end_ref(root, tag)
    prev_tag = find_prev_tag(root, end_ref)
    commits = read_commits(root, prev_tag, end_ref) if prev_tag else []
    hint = launcher_changed(root, prev_tag, end_ref)
    zh = render_changelog(commits, tag=tag, prev_tag=prev_tag, launcher_hint=hint)
    en = render_changelog(commits, tag=tag, prev_tag=prev_tag, launcher_hint=hint, english=True)
    return f'{ZH_HEADING}\n\n{zh}\n\n{EN_HEADING}\n\n{en}\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='生成 GitHub Release 正文（自动生成 + changelog/<tag>.md 手写覆盖）')
    parser.add_argument('--tag', required=True, help='本次发布的 tag，如 v0.3.0')
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY', f'c6n1aa/{PROJECT}'),
                        help='owner/repo，用于下载与 compare 链接')
    parser.add_argument('--root', default='.', help='仓库根目录')
    parser.add_argument('--out', default='release_notes.md', help='输出文件（UTF-8，LF）')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--changelog-only', action='store_true', help='生成中英双语草稿，提交摘要须逐条翻译和核对')
    mode.add_argument('--check-bilingual', action='store_true', help='检查 changelog/<tag>.md 中的双语正文，不写文件')
    mode.add_argument('--stage-changelog', action='store_true', help='校验并暂存新日志，自动移除并暂存旧版日志')
    mode.add_argument('--check-release', action='store_true', help='检查 HEAD 只含本次发布的双语版本日志')
    args = parser.parse_args(argv)

    if args.check_bilingual or args.stage_changelog or args.check_release:
        try:
            if args.stage_changelog:
                stage_changelog(args.root, args.tag)
            elif args.check_release:
                check_release(args.root, args.tag)
            else:
                validate_bilingual(read_handwritten(args.root, args.tag) or '')
        except (ValueError, RuntimeError) as exc:
            parser.error(f'{HANDWRITTEN_DIR}/{args.tag}.md: {exc}')
        return 0

    text = (build_changelog(args.root, args.tag) if args.changelog_only
            else build_body(args.root, args.tag, args.repo))
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')
    print(f'{"changelog" if args.changelog_only else "release notes"} for {args.tag} written to {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

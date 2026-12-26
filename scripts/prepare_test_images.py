"""从本地 Git 对象库还原锁定的测试截图。仅在开发与 CI 测试前使用。"""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# test-images 分支的根树。首版也可从主仓库历史 eef8e2d:tests/images 取得。
IMAGE_TREE = '9b5eedbd5a296f4dd7a38698832ff53b4d6fbcad'


def prepare(root: Path = ROOT, tree: str = IMAGE_TREE) -> int:
    def git(*args):
        return subprocess.run(
            ['git', *args], cwd=root, check=True, capture_output=True,
            env={**os.environ, 'GIT_NO_LAZY_FETCH': '1', 'GIT_ALLOW_PROTOCOL': 'file'},
        ).stdout

    directory = root / 'tests' / 'images'
    if any(p.is_symlink() or p.is_junction() for p in (directory.parent, directory)):
        raise ValueError('测试截图目录不能是外部链接')
    entries = git('ls-tree', '-z', tree).decode().rstrip('\0').split('\0')
    missing = {}
    existing = {}
    for entry in entries:
        match = re.fullmatch(r'100644 blob ([0-9a-f]{40})\t([a-zA-Z0-9_-]+\.png)', entry)
        if not match:
            raise ValueError(f'测试资源树中有非截图条目 {entry!r}')
        oid, name = match.groups()
        target = directory / name
        if target.is_symlink() or target.is_junction():
            raise ValueError(f'测试截图不能是链接 {target}')
        if target.exists():
            existing[target] = oid
        else:
            missing[target] = oid

    if existing:
        hashes = git('hash-object', '--no-filters', '--', *existing).decode().splitlines()
        for path, actual in zip(existing, hashes, strict=True):
            if existing[path] != actual:
                raise ValueError(f'本地截图与锁定版本不一致，请先移走 {path} 再重试')

    directory.mkdir(exist_ok=True)
    for path, oid in missing.items():
        data = git('cat-file', 'blob', oid)
        with path.open('xb') as output:
            output.write(data)
    return len(missing)


if __name__ == '__main__':
    try:
        print(f'测试截图 {IMAGE_TREE[:10]}，已补齐 {prepare()} 张。')
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'无法准备测试截图。请按 docs/development.md 获取固定资源。\n{exc}') from exc

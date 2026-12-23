"""将发布标签的完整文件树和本次发布说明同步到 CNB，保留镜像自己的提交历史。"""

import base64
import os
import re
import subprocess
import tempfile
from pathlib import Path

CNB_URL = 'https://cnb.cool/c6n1aa/ok-nikke'
MAIN = 'refs/heads/main'


def sync_mirror(source: Path, tag: str, remote: str, *, env: dict[str, str] | None = None) -> str:
    if not re.fullmatch(r'v[0-9][a-zA-Z0-9._+-]*', tag):
        raise ValueError(f'Invalid release tag: {tag!r}')
    tag_ref = f'refs/tags/{tag}'
    notes = (source / 'release_notes.md').read_bytes()
    if not notes.strip():
        raise ValueError('Empty release notes')

    with tempfile.TemporaryDirectory() as repo:
        def git(*args: str, data: bytes | None = None) -> str:
            result = subprocess.run(
                ['git', *args], cwd=repo, env=env, input=data, capture_output=True,
            )
            if result.returncode:
                message = result.stderr.decode('utf-8', errors='replace').strip()
                raise RuntimeError(f'git {args[0]} failed ({result.returncode}): {message}')
            return result.stdout.decode('utf-8').strip()

        def fetch(url: str, ref: str) -> str:
            git('fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--depth=1', url, ref)
            return git('rev-parse', 'FETCH_HEAD^{commit}')

        # 在临时裸仓库的索引中构造快照，保留文件模式和子模块指针。
        git('init', '--quiet', '--bare')
        release = fetch(str(source.resolve()), tag_ref)
        git('read-tree', release)
        blob = git('hash-object', '-w', '--stdin', data=notes)
        git('update-index', '--add', '--cacheinfo', '100644', blob, f'changelog/{tag}.md')
        tree = git('write-tree')

        refs = git('ls-remote', '--refs', remote, MAIN, tag_ref)
        existing = {line.split('\t')[1] for line in refs.splitlines()}
        if tag_ref in existing:
            published = fetch(remote, tag_ref)
            if git('rev-parse', published + '^{tree}') != tree:
                raise RuntimeError(f'CNB tag {tag} already exists with different content')
            return published

        head = fetch(remote, MAIN) if MAIN in existing else None
        # 上次已推送分支但标签推送失败时，直接补发标签。
        if head and git('rev-parse', head + '^{tree}') == tree:
            commit = head
        else:
            parent = ['-p', head] if head else []
            commit = git('commit-tree', tree, *parent, '-m', f'release {tag}')
            git('push', remote, f'{commit}:{MAIN}')

        git('push', remote, f'{commit}:{tag_ref}')
        if git('ls-remote', '--refs', remote, tag_ref) != f'{commit}\t{tag_ref}':
            raise RuntimeError(f'CNB tag verification failed for {tag}')
        return commit


if __name__ == '__main__':
    token = os.environ.get('CNB_DEPLOY_TOKEN')
    if not token:
        raise SystemExit('Missing CNB_DEPLOY_TOKEN')
    tag = os.environ['GITHUB_REF_NAME']
    auth = base64.b64encode(f'cnb:{token}'.encode()).decode()
    # 凭据仅通过进程环境传给目标站点，不写入远端 URL。
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_CONFIG_COUNT='1',
               GIT_CONFIG_KEY_0='http.https://cnb.cool/.extraHeader',
               GIT_CONFIG_VALUE_0=f'Authorization: Basic {auth}')
    commit = sync_mirror(Path.cwd(), tag, CNB_URL, env=env)
    print(f'CNB mirror verified: {tag} at {commit}')

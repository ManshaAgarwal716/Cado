"""Reviewable code proposals and restricted verification for registered projects."""
import ast
import asyncio
import difflib
import hashlib
import json
import os
import re
import signal
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Literal
from uuid import uuid4
from urllib.parse import urlsplit
from .db import connection
from .projects import _git, project_root
from .workspace import redact_secrets, safe_path, workspace_root

CheckName = Literal['pytest', 'npm_test', 'npm_build', 'npm_lint', 'npm_smoke']
CHECK_COMMANDS = {'pytest': 'python -m pytest -q', 'npm_test': 'npm run test', 'npm_build': 'npm run build',
                  'npm_lint': 'npm run lint', 'npm_smoke': 'npm run smoke'}

def _digest(content: bytes | None) -> str | None:
    return hashlib.sha256(content).hexdigest() if content is not None else None


def _matches_last_cado_write(task_id: str, relative: str, current: bytes | None) -> bool:
    for change in reversed(list_changes(task_id)):
        if change['status'] != 'applied':
            continue
        full = get_change(change['id'])
        for item in full['files']:
            if item['path'] == relative:
                return current == item['content'].encode('utf-8')
    return False


def propose_changes(task_id: str, project_id: str, changes: list[dict]) -> dict:
    if not changes or len(changes) > 5:
        raise ValueError('Provide 1–5 files per proposal')
    root = project_root(project_id)
    stored, diffs = [], []
    for change in changes:
        relative, content = change.get('path'), change.get('content')
        if not isinstance(relative, str) or not isinstance(content, str) or len(content) > 100_000:
            raise ValueError('Invalid file path or content')
        path = safe_path(root, relative)
        if path.is_dir():
            raise ValueError('Cannot replace a directory')
        before = path.read_bytes() if path.exists() else None
        if any(item['path'] == relative for item in stored):
            raise ValueError('A proposal may name each file only once')
        git_repo = (root / '.git').is_dir() and not (root / '.git').is_symlink()
        if path.exists() and (not git_repo or _git(root, 'status', '--porcelain', '--', relative).strip()):
            if not _matches_last_cado_write(task_id, relative, before):
                raise ValueError(f'{relative} has pre-existing changes; refusing to overwrite it')
        if before is not None and len(before) > 100_000:
            raise ValueError('Existing file exceeds size limit')
        try:
            old_text = before.decode('utf-8') if before is not None else ''
        except UnicodeError as exc:
            raise ValueError('Binary files cannot be changed') from exc
        if redact_secrets(old_text) != old_text or redact_secrets(content) != content:
            raise ValueError('Detected credential-like content; refusing to include it in a code proposal')
        if path.suffix == '.py':
            try:
                ast.parse(content, filename=relative)
            except (SyntaxError, ValueError) as exc:
                raise ValueError(f'{relative} has invalid Python syntax. Supply the complete replacement file contents without diff prefixes.') from exc
        diff = ''.join(difflib.unified_diff(old_text.splitlines(True), content.splitlines(True),
                                            fromfile=f'a/{relative}' if before is not None else '/dev/null',
                                            tofile=f'b/{relative}'))
        if not diff:
            continue
        diffs.append(diff)
        stored.append({'path': relative, 'content': content, 'original_hash': _digest(before)})
    if not stored:
        raise ValueError('Proposal contains no changes')
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO code_changes(id, task_id, project_id, files, diff) VALUES (?, ?, ?, ?, ?)',
                   (identifier, task_id, project_id, json.dumps(stored), '\n'.join(diffs)))
    return {'id': identifier, 'files': [item['path'] for item in stored], 'diff': '\n'.join(diffs), 'status': 'proposed'}


def get_change(change_id: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM code_changes WHERE id = ?', (change_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item['files'] = json.loads(item['files'])
    return item


def list_changes(task_id: str) -> list[dict]:
    with connection() as db:
        rows = db.execute('SELECT id, task_id, project_id, diff, status, created_at FROM code_changes WHERE task_id = ? ORDER BY rowid', (task_id,)).fetchall()
    return [dict(row) for row in rows]


def apply_change(change_id: str) -> dict:
    proposal = get_change(change_id)
    if not proposal or proposal['status'] != 'proposed':
        raise ValueError('Change proposal is unavailable')
    root = project_root(proposal['project_id'])
    pending = []
    for item in proposal['files']:
        path = safe_path(root, item['path'])
        before = path.read_bytes() if path.exists() else None
        if _digest(before) != item['original_hash']:
            raise ValueError(f"{item['path']} changed after review; request a new proposal")
        pending.append((path, before, item['content'].encode('utf-8')))
    backup_dir = workspace_root() / 'backups' / change_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    for index, (_, before, _) in enumerate(pending):
        if before is not None:
            (backup_dir / f'{index}.bak').write_bytes(before)
    written = []
    try:
        for path, before, content in pending:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f'.cado-{uuid4().hex}.tmp')
            try:
                temporary.write_bytes(content)
                if before is not None:
                    temporary.chmod(path.stat().st_mode & 0o777)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            written.append((path, before))
    except Exception:
        for path, before in reversed(written):
            if before is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(before)
        raise
    with connection() as db:
        db.execute("UPDATE code_changes SET status = 'applied' WHERE id = ?", (change_id,))
    return {'change_id': change_id, 'files': [item['path'] for item in proposal['files']],
            'backup_path': str(backup_dir), 'verified': all(path.read_bytes() == content for path, _, content in pending)}


def run_pytest(project_id: str, timeout: int = 60) -> dict:
    return run_project_check(project_id, 'pytest', timeout)


def run_project_check(project_id: str, check: str, timeout: int = 90) -> dict:
    return asyncio.run(run_project_check_async(project_id, check, timeout))


async def run_project_check_async(project_id: str, check: str, timeout: int = 90) -> dict:
    """Run one fixed project-local check, never a model-authored shell command."""
    root = project_root(project_id)
    if check == 'pytest':
        # Let pytest discover tests using the project's normal configuration.
        # A project may put tests at its root or use a custom testpaths setting.
        return await _run_check(root, [sys.executable, '-m', 'pytest', '-q'], 'python -m pytest -q', timeout)
    if check not in CHECK_COMMANDS:
        raise ValueError('Unsupported project check')
    manifest = root / 'package.json'
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError('A regular package.json is required')
    try:
        package = json.loads(manifest.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('Invalid package.json') from exc
    script = check.removeprefix('npm_')
    scripts = package.get('scripts', {}) if isinstance(package, dict) else {}
    if not isinstance(scripts, dict) or not isinstance(scripts.get(script), str):
        raise ValueError(f'package.json does not define {script}')
    command = ['npm', '--ignore-scripts', 'run', script]
    if check == 'npm_test' and 'vitest' in scripts[script]:
        command.extend(['--', '--run'])
    return await _run_check(root, command, f'npm run {script}', timeout)


def inspect_node_lock(project_id: str) -> dict:
    root = project_root(project_id)
    for name in ('.npmrc', 'npm-shrinkwrap.json', 'node_modules'):
        if (root / name).exists() or (root / name).is_symlink():
            raise ValueError(f'Locked installation needs a clean npm environment without {name}')
    manifest = safe_path(root, 'package.json', must_exist=True)
    lock = safe_path(root, 'package-lock.json', must_exist=True)
    if manifest.stat().st_size > 100_000 or lock.stat().st_size > 1_000_000:
        raise ValueError('Dependency setup exceeds the supported manifest size')
    project_info, lock_info = manifest.read_bytes(), lock.read_bytes()
    package, locked = json.loads(project_info), json.loads(lock_info)
    packages = locked.get('packages') if isinstance(locked, dict) else None
    if (not isinstance(package, dict) or package.get('workspaces') or not isinstance(packages, dict)
            or locked.get('lockfileVersion') not in (2, 3) or '' not in packages or len(packages) > 400):
        raise ValueError('Use a modern npm lockfile for a single project with up to 399 packages')
    for location, entry in packages.items():
        if not location:
            continue
        if not isinstance(entry, dict):
            raise ValueError('Invalid lockfile entry')
        url = urlsplit(entry.get('resolved', ''))
        if (not location.startswith('node_modules/') or '..' in location.split('/') or entry.get('link')
                or url.scheme != 'https' or url.netloc != 'registry.npmjs.org'
                or not url.path.endswith('.tgz') or url.query or url.fragment
                or not re.fullmatch(r'sha512-[A-Za-z0-9+/]+={0,2}', entry.get('integrity', ''))):
            raise ValueError('Only integrity-pinned npm registry tarballs can be installed')
    fingerprint = hashlib.sha256(hashlib.sha256(project_info).digest() + lock_info).hexdigest()
    return {'fingerprint': fingerprint, 'packages': sorted(name for name in packages if name),
            'registry': 'https://registry.npmjs.org', 'lifecycle_scripts': False}


async def install_locked_node(project_id: str, fingerprint: str) -> dict:
    observed = inspect_node_lock(project_id)
    if observed['fingerprint'] != fingerprint:
        raise ValueError('Dependency manifests changed after review. Inspect and request fresh approval.')
    root = project_root(project_id)
    with TemporaryDirectory(prefix='cado-npm-') as configuration:
        directory = Path(configuration)
        user_config, global_config = directory / 'user.npmrc', directory / 'global.npmrc'
        user_config.touch()
        global_config.touch()
        command = ['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund', '--fetch-retries=0',
                   '--registry=https://registry.npmjs.org', f'--userconfig={user_config}',
                   f'--globalconfig={global_config}']
        return await _run_check(root, command, 'npm ci --ignore-scripts', 90)


async def _run_check(root: Path, command: list[str], label: str, timeout: int) -> dict:
    env = {'PATH': os.getenv('PATH', '/usr/bin:/bin'), 'HOME': str(root), 'PYTHONNOUSERSITE': '1',
           'PYTHONDONTWRITEBYTECODE': '1', 'CI': '1'}
    process = await asyncio.create_subprocess_exec(*command, cwd=root, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    output = bytearray()

    async def collect():
        while block := await process.stdout.read(4096):
            output.extend(block)
            del output[:-12_000]
        return await process.wait()

    def kill_group():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    reader = asyncio.create_task(collect())
    timed_out = False
    try:
        await asyncio.wait_for(asyncio.shield(reader), timeout=min(max(timeout, 1), 90))
    except TimeoutError:
        timed_out = True
    finally:
        kill_group()
        if not reader.done():
            try:
                await asyncio.wait_for(reader, timeout=2)
            except TimeoutError:
                pass
    return {'command': label, 'argv': command, 'exit_code': process.returncode,
            'output': redact_secrets(output.decode('utf-8', errors='replace')),
            'passed': not timed_out and process.returncode == 0, 'timed_out': timed_out}


def create_branch(project_id: str, name: str) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,79}', name) or '..' in name or '//' in name or name.endswith('.lock'):
        raise ValueError('Invalid branch name')
    root = project_root(project_id)
    result = _git(root, 'switch', '-c', name)
    return {'branch': name, 'output': result.strip()}


def _approved_paths(task_id: str, root: Path) -> list[str]:
    files = {}
    for change in list_changes(task_id):
        if change['status'] == 'applied':
            full = get_change(change['id'])
            files.update((item['path'], item['content'].encode('utf-8')) for item in full['files'])
    for relative, expected in files.items():
        path = safe_path(root, relative, must_exist=True)
        if path.read_bytes() != expected:
            raise ValueError(f'{relative} changed since Cado applied it; review the new changes manually')
    return list(files)


def stage_changes(task_id: str, project_id: str) -> dict:
    root = project_root(project_id)
    paths = _approved_paths(task_id, root)
    if not paths:
        raise ValueError('No applied Cado changes to stage')
    _git(root, 'add', '--', *paths)
    return {'staged_files': paths, 'staged_diff': _git(root, 'diff', '--cached', '--', *paths)}


def commit_changes(task_id: str, project_id: str, message: str) -> dict:
    if not message.strip() or len(message) > 150 or '\n' in message:
        raise ValueError('Commit message must be 1–150 characters on one line')
    root = project_root(project_id)
    paths = _approved_paths(task_id, root)
    if not paths:
        raise ValueError('No applied Cado changes to commit')
    # --only commits these paths and leaves unrelated staged user work untouched.
    output = _git(root, 'commit', '--only', '-m', message, '--', *paths)
    return {'files': paths, 'output': output.strip(), 'commit': _git(root, 'rev-parse', 'HEAD').strip()}

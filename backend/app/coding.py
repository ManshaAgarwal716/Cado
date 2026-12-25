"""Reviewable code proposals and restricted verification for registered projects."""
import difflib
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from .db import connection
from .projects import _git, project_root
from .workspace import redact_secrets, safe_path, workspace_root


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
    if not (root / '.git').is_dir():
        raise ValueError('Code changes require a Git project')
    stored, diffs = [], []
    for change in changes:
        relative, content = change.get('path'), change.get('content')
        if not isinstance(relative, str) or not isinstance(content, str) or len(content) > 100_000:
            raise ValueError('Invalid file path or content')
        path = safe_path(root, relative)
        if path.is_dir():
            raise ValueError('Cannot replace a directory')
        before = path.read_bytes() if path.exists() else None
        if path.exists() and _git(root, 'status', '--porcelain', '--', relative).strip():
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
        rows = db.execute('SELECT id, task_id, project_id, diff, status, created_at FROM code_changes WHERE task_id = ? ORDER BY created_at', (task_id,)).fetchall()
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
    root = project_root(project_id)
    if not (root / 'tests').is_dir():
        raise ValueError('No tests directory found')
    command = [sys.executable, '-m', 'pytest', '-q']
    env = {'PATH': os.getenv('PATH', '/usr/bin:/bin'), 'HOME': str(root), 'PYTHONNOUSERSITE': '1',
           'PYTHONDONTWRITEBYTECODE': '1'}
    process = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, start_new_session=True)
    try:
        output, _ = process.communicate(timeout=min(max(timeout, 1), 90))
        return {'command': 'python -m pytest -q', 'exit_code': process.returncode,
                'output': output[:12_000], 'passed': process.returncode == 0, 'timed_out': False}
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        return {'command': 'python -m pytest -q', 'exit_code': None, 'output': output[:12_000],
                'passed': False, 'timed_out': True}


def create_branch(project_id: str, name: str) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,79}', name) or '..' in name or '//' in name or name.endswith('.lock'):
        raise ValueError('Invalid branch name')
    root = project_root(project_id)
    result = _git(root, 'switch', '-c', name)
    return {'branch': name, 'output': result.strip()}


def _approved_paths(task_id: str) -> list[str]:
    paths = []
    for change in list_changes(task_id):
        if change['status'] == 'applied':
            full = get_change(change['id'])
            paths.extend(item['path'] for item in full['files'])
    return list(dict.fromkeys(paths))


def stage_changes(task_id: str, project_id: str) -> dict:
    paths = _approved_paths(task_id)
    if not paths:
        raise ValueError('No applied Cado changes to stage')
    root = project_root(project_id)
    for path in paths:
        safe_path(root, path)
    _git(root, 'add', '--', *paths)
    return {'staged_files': paths, 'staged_diff': _git(root, 'diff', '--cached', '--', *paths)}


def commit_changes(task_id: str, project_id: str, message: str) -> dict:
    if not message.strip() or len(message) > 150 or '\n' in message:
        raise ValueError('Commit message must be 1–150 characters on one line')
    paths = _approved_paths(task_id)
    if not paths:
        raise ValueError('No applied Cado changes to commit')
    root = project_root(project_id)
    # --only commits these paths and leaves unrelated staged user work untouched.
    output = _git(root, 'commit', '--only', '-m', message, '--', *paths)
    return {'files': paths, 'output': output.strip(), 'commit': _git(root, 'rev-parse', 'HEAD').strip()}

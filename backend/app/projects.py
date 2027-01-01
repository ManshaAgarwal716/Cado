"""Explicitly registered project roots and bounded code inspection."""
import os
import json
import subprocess
from pathlib import Path
from uuid import uuid4
from .db import connection
from .workspace import list_files, read_text, redact_secrets, blocked_component

CONFIG_FILES = ('README.md', 'pyproject.toml', 'requirements.txt', 'package.json', 'Cargo.toml', 'vite.config.ts', 'tsconfig.json')


def allowed_root() -> Path:
    return Path(os.getenv('CADO_PROJECTS_ROOT', str(Path(__file__).resolve().parents[3]))).expanduser().resolve()


def register_project(path: str) -> dict:
    root = Path(path).expanduser().resolve()
    if not root.is_dir() or not root.is_relative_to(allowed_root()) or root == allowed_root():
        raise ValueError('Select an existing folder under CADO_PROJECTS_ROOT')
    if any(blocked_component(part) or part.casefold() == 'application support' for part in root.parts):
        raise ValueError('This folder cannot be registered')
    with connection() as db:
        existing = db.execute('SELECT * FROM projects WHERE path = ?', (str(root),)).fetchone()
        if existing:
            db.execute('UPDATE projects SET active = 1 WHERE id = ?', (existing['id'],))
            identifier = existing['id']
        else:
            identifier = str(uuid4())
            db.execute('INSERT INTO projects(id, name, path) VALUES (?, ?, ?)', (identifier, root.name, str(root)))
    return get_project(identifier)


def list_projects() -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM projects WHERE active = 1 ORDER BY created_at DESC')]


def get_project(project_id: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM projects WHERE id = ? AND active = 1', (project_id,)).fetchone()
    return dict(row) if row else None


def project_root(project_id: str) -> Path:
    item = get_project(project_id)
    if not item:
        raise LookupError('Project not found')
    root = Path(item['path']).resolve()
    if str(root) != item['path'] or not root.is_dir() or not root.is_relative_to(allowed_root()) or any(blocked_component(part) or part.casefold() == 'application support' for part in root.parts):
        raise ValueError('Project path is no longer approved')
    return root


def remove_project(project_id: str) -> bool:
    with connection() as db:
        return bool(db.execute('UPDATE projects SET active = 0 WHERE id = ? AND active = 1', (project_id,)).rowcount)


def inspect_project(project_id: str, goal: str = '') -> dict:
    root = project_root(project_id)
    files = list_files(root)
    counts = {}
    for name in files:
        suffix = Path(name).suffix.lower()
        if suffix:
            counts[suffix] = counts.get(suffix, 0) + 1
    selected = [name for name in files if name in CONFIG_FILES]
    terms = {term.lower() for term in goal.split() if len(term) > 3}
    selected += [name for name in files if any(term in name.lower() for term in terms) and name not in selected][:10]
    snippets = {}
    for name in selected[:12]:
        try:
            snippets[name] = redact_secrets(read_text(root, name)[:4_000])
        except (UnicodeError, ValueError, OSError):
            continue
    summary = {'file_count': len(files), 'languages': counts, 'configuration': [name for name in files if name in CONFIG_FILES]}
    with connection() as db:
        db.execute('UPDATE projects SET summary = ? WHERE id = ?', (json.dumps(summary), project_id))
    return {'name': root.name, 'path': str(root), 'files': files[:200], 'languages': counts,
            'config_and_relevant_files': snippets, 'git': git_status(project_id)}


def clear_summary(project_id: str) -> bool:
    with connection() as db:
        return bool(db.execute("UPDATE projects SET summary = '' WHERE id = ?", (project_id,)).rowcount)


def read_project_file(project_id: str, path: str) -> dict:
    root = project_root(project_id)
    return {'path': path, 'content': redact_secrets(read_text(root, path))}


def search_project(project_id: str, query: str) -> list[dict]:
    if not query or len(query) > 100:
        raise ValueError('Search query must be 1–100 characters')
    root = project_root(project_id)
    result = []
    for name in list_files(root):
        try:
            for number, line in enumerate(read_text(root, name).splitlines(), 1):
                if query.casefold() in line.casefold():
                    result.append({'file': name, 'line': number, 'text': redact_secrets(line[:300])})
                    if len(result) >= 80:
                        return result
        except (UnicodeError, ValueError, OSError):
            continue
    return result


def _git(root: Path, *args: str) -> str:
    # Git otherwise walks toward a parent repository and can modify its index
    # or history even though the user only authorized a subfolder.
    metadata = root / '.git'
    if not metadata.is_dir() or metadata.is_symlink() or (metadata / 'config').is_symlink():
        raise ValueError('Git operations require a repository rooted at the approved folder')
    env = {'PATH': os.getenv('PATH', '/usr/bin:/bin'), 'HOME': str(root),
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
           'GIT_TERMINAL_PROMPT': '0', 'GIT_NO_LAZY_FETCH': '1'}
    config = subprocess.run(['git', '-C', str(root), 'config', '--local', '--no-includes', '--name-only', '--list'],
                            capture_output=True, text=True, timeout=8, env=env, check=False)
    if config.returncode or any(name.casefold().startswith(('filter.', 'include.', 'includeif.', 'core.worktree'))
                                or name.casefold().endswith('.promisor') for name in config.stdout.splitlines()):
        raise ValueError('Project Git configuration requires manual review before automated Git operations')
    process = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
                             '-C', str(root), *args], capture_output=True, text=True, timeout=8,
                             env=env, check=False)
    if process.returncode:
        raise ValueError('Git repository or command unavailable')
    return process.stdout[:15_000]


def git_status(project_id: str) -> dict:
    root = project_root(project_id)
    try:
        branch = _git(root, 'branch', '--show-current').strip()
        status = _git(root, 'status', '--short')
        return {'branch': branch, 'status': status}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {'branch': '', 'status': '', 'available': False}


def git_diff(project_id: str) -> str:
    return redact_secrets(_git(project_root(project_id), 'diff', '--no-ext-diff', '--no-textconv', '--'))


def git_recent(project_id: str) -> str:
    return _git(project_root(project_id), 'log', '-5', '--oneline')

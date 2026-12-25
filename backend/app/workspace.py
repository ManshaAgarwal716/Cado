"""Paths and local documents confined to Cado's workspace."""
import os
import re
from pathlib import Path
from uuid import uuid4
from .db import connection

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"
EXCLUDED = {'.git', 'node_modules', '.venv', 'venv', 'dist', 'build', '__pycache__', '.pytest_cache'}
SECRET_NAMES = {'.env', '.env.local', '.env.production', 'id_rsa', 'id_ed25519'}
SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|(?i:(?:api[_-]?key|password|secret|token))\s*[:=]\s*['\"][^'\"]{8,}['\"]")


def redact_secrets(text: str) -> str:
    return SECRET_PATTERN.sub('[REDACTED]', text)


def workspace_root() -> Path:
    root = Path(os.getenv('CADO_WORKSPACE', str(WORKSPACE))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_path(root: Path, relative: str, *, must_exist: bool = False) -> Path:
    if not relative or Path(relative).is_absolute() or '\x00' in relative:
        raise ValueError('Use a relative path inside the approved workspace')
    parts = Path(relative).parts
    if any(part in ('..', '.') or part in EXCLUDED or part in SECRET_NAMES or part.startswith('.env') for part in parts):
        raise ValueError('That path is not accessible')
    resolved_root = root.resolve()
    path = (resolved_root / relative).resolve()
    if not path.is_relative_to(resolved_root):
        raise ValueError('Path leaves the approved workspace')
    if must_exist and not path.is_file():
        raise FileNotFoundError(relative)
    return path


def list_files(root: Path, subdir: str = '') -> list[str]:
    directory = root if not subdir else safe_path(root, subdir)
    if not directory.is_dir():
        raise FileNotFoundError(subdir)
    result = []
    for base, dirs, files in os.walk(directory, followlinks=False):
        dirs[:] = [name for name in dirs if name not in EXCLUDED and name not in SECRET_NAMES
                   and not name.startswith('.env') and not (Path(base) / name).is_symlink()]
        for name in files:
            if name in SECRET_NAMES or name.startswith('.env'):
                continue
            path = Path(base) / name
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 200_000:
                result.append(str(path.relative_to(root)))
            if len(result) >= 300:
                return sorted(result)
    return sorted(result)


def read_text(root: Path, relative: str) -> str:
    path = safe_path(root, relative, must_exist=True)
    if path.stat().st_size > 100_000:
        raise ValueError('File exceeds the 100 KB read limit')
    return path.read_text(encoding='utf-8')


def save_document(task_id: str | None, title: str, content: str, kind: str = 'markdown') -> dict:
    if kind not in ('markdown', 'text') or not content.strip() or len(content) > 100_000:
        raise ValueError('Invalid document content or type')
    slug = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:60] or 'document'
    suffix = '.md' if kind == 'markdown' else '.txt'
    name = f'{slug}-{uuid4().hex[:8]}{suffix}'
    root = workspace_root() / 'reports'
    root.mkdir(parents=True, exist_ok=True)
    path = safe_path(root, name)
    with path.open('x', encoding='utf-8') as file:
        file.write(content)
    identifier = str(uuid4())
    try:
        with connection() as db:
            db.execute('INSERT INTO documents(id, task_id, name, path, kind) VALUES (?, ?, ?, ?, ?)',
                       (identifier, task_id, title, str(path), kind))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {'id': identifier, 'name': title, 'path': str(path), 'kind': kind, 'verified': path.is_file() and path.read_text(encoding='utf-8') == content}


def list_documents() -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT id, task_id, name, kind, created_at FROM documents ORDER BY created_at DESC LIMIT 100')]


def get_document(document_id: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM documents WHERE id = ?', (document_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    path = Path(item['path']).resolve()
    if not path.is_relative_to(workspace_root().resolve()) or not path.is_file():
        raise ValueError('Document path is no longer inside the workspace')
    item['content'] = path.read_text(encoding='utf-8')[:100_000]
    return item

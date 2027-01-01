"""Paths and local documents confined to Cado's workspace."""
import os
import hashlib
import re
import stat
import tempfile
import unicodedata
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5
from .db import connection

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"
EXCLUDED = {'.git', 'node_modules', '.venv', 'venv', 'dist', 'build', '__pycache__', '.pytest_cache'}
SECRET_NAMES = {'.env', '.env.local', '.env.production', 'id_rsa', 'id_ed25519', '.ssh', '.aws', '.gnupg', '.kube',
                '.netrc', '.npmrc', '.pypirc', '.git-credentials', '.docker', 'credentials.json', 'secrets.json', 'keychains'}
SECRET_PATTERN = re.compile(r"gsk_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|(?i:(?:api[_-]?key|password|secret|token))\s*[:=]\s*['\"][^'\"]{8,}['\"]")


def redact_configured_secrets(text: str) -> str:
    from .config import api_key, legacy_search_key
    for name in ('GROQ_API_KEY', 'BRAVE_SEARCH_API_KEY', 'CADO_LOCAL_TOKEN'):
        secret = os.getenv(name, '').strip()
        if len(secret) >= 8:
            text = text.replace(secret, '[REDACTED]')
    for secret in (api_key(), legacy_search_key()):
        if secret and len(secret) >= 8:
            text = text.replace(secret, '[REDACTED]')
    return text


def redact_secrets(text: str) -> str:
    text = redact_configured_secrets(text)
    return SECRET_PATTERN.sub('[REDACTED]', text)


def workspace_root() -> Path:
    root = Path(os.getenv('CADO_WORKSPACE', str(WORKSPACE))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def blocked_component(name: str) -> bool:
    # macOS volumes are commonly case-insensitive. Reject equivalent spellings
    # before the filesystem resolves them, including credential files.
    normalized = unicodedata.normalize('NFKC', name).casefold()
    return (normalized in EXCLUDED or normalized in SECRET_NAMES or normalized in ('..', '.')
            or normalized.startswith(('.env', '.cado-document-'))
            or Path(normalized).suffix in ('.pem', '.key', '.p12', '.pfx', '.kdbx', '.mobileprovision'))


def safe_path(root: Path, relative: str, *, must_exist: bool = False) -> Path:
    if not relative or Path(relative).is_absolute() or '\x00' in relative:
        raise ValueError('Use a relative path inside the approved workspace')
    parts = Path(relative).parts
    if any(blocked_component(part) for part in parts):
        raise ValueError('That path is not accessible')
    resolved_root = root.resolve()
    candidate = resolved_root
    for part in parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError('Symlink paths are not accessible')
    path = candidate.resolve()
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
        dirs[:] = [name for name in dirs if not blocked_component(name) and not (Path(base) / name).is_symlink()]
        for name in files:
            if blocked_component(name):
                continue
            path = Path(base) / name
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 200_000:
                result.append(str(path.relative_to(root)))
            if len(result) >= 300:
                return sorted(result)
    return sorted(result)


def read_text(root: Path, relative: str) -> str:
    safe_path(root, relative, must_exist=True)
    parts = Path(relative).parts
    fd = os.open(root.resolve(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        target = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(target, 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 100_000:
                raise ValueError('Read only regular text files up to 100 KB without additional hard links')
            data = file.read(100_001)
        if len(data) > 100_000:
            raise ValueError('File exceeds the 100 KB read limit')
        return data.decode('utf-8')
    finally:
        os.close(fd)


def _document_title_key(title: str) -> str:
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', title).casefold()))


def _publish_document(path: Path, content: str, *, previous: str | None = None) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.cado-document-', mode='w', encoding='utf-8', delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if previous is None:
            os.link(temporary, path)
        else:
            if path.is_symlink() or path.read_text(encoding='utf-8') != previous:
                raise ValueError('The document changed during revision; existing content was preserved.')
            os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_document(task_id: str | None, title: str, content: str, kind: str = 'markdown', *, expected_sha256: str | None = None) -> dict:
    title = redact_configured_secrets(title)
    content = redact_configured_secrets(content)
    if kind not in ('markdown', 'text') or not content.strip() or len(content) > 100_000:
        raise ValueError('Invalid document content or type')
    title_key = _document_title_key(title)
    slug = re.sub(r'[^a-z0-9]+', '-', title_key).strip('-')[:60] or 'document'
    suffix = '.md' if kind == 'markdown' else '.txt'
    identifier = str(uuid5(NAMESPACE_URL, f'cado-document:{task_id}:{kind}:{title_key}')) if task_id else str(uuid4())
    name = f'{slug}-{identifier.replace("-", "")[:16]}{suffix}'
    root = safe_path(workspace_root(), 'reports')
    root.mkdir(parents=True, exist_ok=True)
    path = safe_path(root, name)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = None
        if task_id:
            # Include legacy documents created before deterministic identifiers.
            existing = next((row for row in db.execute('SELECT * FROM documents WHERE task_id = ? AND kind = ? ORDER BY rowid DESC',
                                                       (task_id, kind)) if _document_title_key(row['name']) == title_key), None)
        reused = existing is not None or path.exists()
        revised = False
        if existing:
            identifier, title = existing['id'], existing['name']
            path = safe_path(root, str(Path(existing['path']).relative_to(root)), must_exist=True)
        elif not path.exists():
            if expected_sha256:
                raise ValueError('Cannot revise a document that has not been saved.')
            # Publish only a fully written file. If the process exits before
            # SQLite commits, the deterministic path is recovered on retry.
            _publish_document(path, content)
        actual = path.read_text(encoding='utf-8')
        if not actual.strip() or len(actual) > 100_000:
            raise ValueError('The existing document is empty or exceeds the read limit; review it before continuing.')
        if expected_sha256:
            if actual != content:
                if hashlib.sha256(actual.encode('utf-8')).hexdigest() != expected_sha256:
                    raise ValueError('The saved document has changed since inspection. Read it before proposing a revision.')
                _publish_document(path, content, previous=actual)
                actual = path.read_text(encoding='utf-8')
            if actual != content:
                raise ValueError('The revised document could not be verified.')
            revised = True
            reused = False
        if not existing:
            db.execute('INSERT INTO documents(id, task_id, name, path, kind) VALUES (?, ?, ?, ?, ?)',
                       (identifier, task_id, title, str(path), kind))
    return {'id': identifier, 'name': title, 'path': str(path), 'kind': kind,
            'relative_path': str(path.relative_to(workspace_root())),
            'sha256': hashlib.sha256(actual.encode('utf-8')).hexdigest(),
            'verified': True, 'reused': reused, 'content_matches': actual == content,
            'revised': revised, 'previous_sha256': expected_sha256 if revised else None}


def list_documents(task_id: str | None = None) -> list[dict]:
    with connection() as db:
        if task_id is not None:
            rows = db.execute("""SELECT id, task_id, name, kind, path, created_at FROM documents
                WHERE task_id = ? ORDER BY rowid DESC""", (task_id,))
            return [dict(row) for row in rows]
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

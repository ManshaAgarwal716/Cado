import os
import stat
from tempfile import NamedTemporaryFile
from pathlib import Path
from dotenv import load_dotenv
from .db import database_path

BACKEND = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND / '.env')
load_dotenv(BACKEND.parent / '.env')

GROQ_MODEL = 'openai/gpt-oss-120b'
GROQ_FALLBACK_MODEL = 'openai/gpt-oss-20b'
APP_VERSION = '0.10.0-alpha.1' if os.getenv('CADO_DISTRIBUTION') == '1' else '0.6.0-dev'
PROVIDER_ENV = {'groq': 'GROQ_API_KEY'}


def credential_path(provider: str) -> Path:
    path = database_path()
    return path.with_name(f'.env.cado-{path.name}-{provider}')


def provider_key(provider: str) -> str | None:
    return _read_key(provider, PROVIDER_ENV[provider])


def _read_key(provider: str, environment: str) -> str | None:
    path = credential_path(provider)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return os.getenv(environment, '').strip() or None
    except OSError:
        return None
    with os.fdopen(fd, 'r', encoding='utf-8') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 2048:
            return None
        try:
            return file.read(2048).strip() or None
        except UnicodeError:
            return None


def save_provider_key(provider: str, key: str | None) -> None:
    if provider not in PROVIDER_ENV:
        raise ValueError('Unknown provider')
    path = credential_path(provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    # An empty private override explicitly disconnects an environment-provided key.
    with NamedTemporaryFile(mode='w', dir=path.parent, prefix='.env.cado-', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(key or '')
            file.flush()
            os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def api_key() -> str | None:
    return provider_key('groq')


def legacy_search_key() -> str | None:
    """Protect old credentials from disclosure without ever using them for requests."""
    return _read_key('brave', 'BRAVE_SEARCH_API_KEY')

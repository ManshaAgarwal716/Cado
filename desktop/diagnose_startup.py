"""Exercise native-style backend startup without the macOS GUI or provider calls."""
import importlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import socket


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / '.venv/bin/python'
BACKEND = ROOT / 'backend'


def main() -> int:
    print(f'project: {ROOT}')
    print(f'python: {sys.executable} ({sys.version.split()[0]})')
    if Path(sys.executable).resolve() != PYTHON.resolve():
        print(f'ERROR: run with {PYTHON}')
        return 1
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    for module in ('fastapi', 'uvicorn', 'httpx', 'app.main'):
        importlib.import_module(module)
        print(f'import {module}: ok')
    actual_db = Path(os.environ.get('CADO_DB_PATH', str(BACKEND / 'cado.db'))).expanduser().resolve()
    print(f'database: {actual_db}')
    if actual_db.exists():
        with sqlite3.connect(f'file:{actual_db}?mode=ro', uri=True) as db:
            print(f'database integrity: {db.execute("PRAGMA quick_check").fetchone()[0]}')
    print(f'Groq key configured: {bool(os.environ.get("GROQ_API_KEY"))}')
    print('Web research: Tavily keyless (no credential required)')
    with tempfile.TemporaryDirectory(prefix='cado-startup-') as temporary:
        db_path = Path(temporary) / 'diagnostic.db'
        token = secrets.token_urlsafe(32)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        env = os.environ.copy()
        env.update(CADO_DB_PATH=str(db_path), CADO_LOCAL_TOKEN=token,
                   CADO_DESKTOP_MODE='1', PYTHONUNBUFFERED='1')
        env.pop('CADO_PARENT_PID', None)
        command = [str(PYTHON), '-m', 'uvicorn', 'app.main:app',
                   '--host', '127.0.0.1', '--port', str(port)]
        print('launch: native-style subprocess, temporary database, localhost')
        process = subprocess.Popen(command, cwd=BACKEND, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            deadline = time.monotonic() + 15
            url = f'http://127.0.0.1:{port}/api/health'
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    print(f'ERROR: backend exited with {process.returncode}')
                    return 1
                try:
                    request = urllib.request.Request(url, headers={'X-Cado-Token': token})
                    with urllib.request.urlopen(request, timeout=1) as response:
                        if response.status == 200 and json.load(response).get('status') == 'ok':
                            print(f'health: ok (backend PID {process.pid}, parent PID {os.getpid()})')
                            print(f'SQLite initialized: {db_path.exists()}')
                            return 0
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.2)
            print('ERROR: health check timed out after 15 seconds')
            return 1
        finally:
            process.terminate()
            try:
                output, _ = process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
            print(f'child shutdown: {process.returncode}; startup log tail:')
            print('\n'.join(output.splitlines()[-8:]))


if __name__ == '__main__':
    raise SystemExit(main())

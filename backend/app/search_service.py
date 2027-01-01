"""Start the private bundled search service alongside the native Cado backend."""
import asyncio
import os
import signal
from pathlib import Path
import shutil

from . import search_cache

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCKER_APP = Path('/Applications/Docker.app')
def managed_endpoint() -> str:
    return f'http://127.0.0.1:{os.getenv("CADO_MANAGED_SEARCH_PORT", "8888")}'


def docker_executable() -> Path | None:
    candidates = (Path.home() / '.docker/bin/docker', DOCKER_APP / 'Contents/Resources/bin/docker',
                  Path('/opt/homebrew/bin/docker'), Path('/usr/local/bin/docker'))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    located = shutil.which('docker')
    return Path(located) if located else None


def docker_environment(docker: Path) -> dict[str, str]:
    # Finder does not inherit all terminal paths. Do not pass API credentials,
    # the Cado session token, or a user-selected remote Docker endpoint.
    env = {
        'HOME': str(Path.home()),
        'PATH': ':'.join((str(docker.parent), '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin')),
        'LANG': os.environ.get('LANG', 'en_US.UTF-8'),
        'TMPDIR': os.environ.get('TMPDIR', '/tmp'),
    }
    if os.getenv('CADO_DISTRIBUTION') == '1':
        env['CADO_SEARCH_PORT'] = os.getenv('CADO_MANAGED_SEARCH_PORT', '8889')
        env['COMPOSE_PROJECT_NAME'] = os.getenv('CADO_SEARCH_PROJECT', 'cado-alpha-search')
    return env


async def run_command(*args: str, env: dict[str, str], timeout: float, capture: bool = False) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(*args, env=env,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
        return process.returncode, (output or b'').decode('utf-8', errors='replace').strip()
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            try:
                # The startup script may have a Compose child. Stop only this
                # command's process group, never the Docker daemon or containers.
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return 124, ''


async def local_context(docker: Path, env: dict[str, str]) -> str | None:
    """Only manage a local Unix-socket engine; never deploy to a remote context."""
    code, current = await run_command(str(docker), 'context', 'show', env=env, timeout=5, capture=True)
    names = ('desktop-linux', current if code == 0 else '')
    for name in dict.fromkeys(names):
        if not name or name.startswith('-'):
            continue
        code, endpoint = await run_command(str(docker), 'context', 'inspect', name,
            '--format', '{{.Endpoints.docker.Host}}', env=env, timeout=5, capture=True)
        if code == 0 and endpoint.startswith('unix:///'):
            return name
    return None


class SearchService:
    def __init__(self):
        self.task: asyncio.Task | None = None
        self.state = 'idle'
        self.message = 'Local search startup has not run yet.'

    def status(self) -> dict:
        return {'state': self.state, 'message': self.message, 'managed': True,
                'starting': self.task is not None and not self.task.done()}

    def set_state(self, state: str, message: str) -> None:
        self.state, self.message = state, message

    def start(self, *, automatic: bool = False) -> dict:
        if self.task is not None and not self.task.done():
            return self.status()
        try:
            preferences = search_cache.settings()
        except ValueError:
            self.set_state('configuration', 'Local search settings could not be read. Review Integrations.')
            return self.status()
        if preferences.provider != 'searxng' or preferences.endpoint != managed_endpoint():
            self.set_state('external', 'The configured search endpoint is managed separately.')
        elif automatic and not preferences.auto_start:
            self.set_state('disabled', 'Automatic local search startup is off.')
        else:
            self.set_state('checking', 'Checking the private local search service…')
            self.task = asyncio.create_task(self._boot(preferences))
        return self.status()

    async def _boot(self, preferences: search_cache.SearchSettings) -> None:
        from .search_provider import SearxngSearch
        try:
            if await SearxngSearch(preferences).health():
                self.set_state('healthy', 'Local search is running.')
                return
            docker = docker_executable()
            if docker is None:
                self.set_state('missing_docker', 'Install Docker Desktop to start local search. Public fallback remains available if enabled.')
                return
            env = docker_environment(docker)
            context = await local_context(docker, env)
            if context:
                env['DOCKER_CONTEXT'] = context
            ready = context is not None and (await run_command(str(docker), 'info', env=env, timeout=5))[0] == 0
            if not ready:
                if not DOCKER_APP.is_dir():
                    self.set_state('unavailable', 'The local Docker engine is unavailable. Start it, then retry local search.')
                    return
                self.set_state('waiting_for_docker', 'Starting Docker Desktop in the background…')
                code, _ = await run_command('/usr/bin/open', '-g', '-a', str(DOCKER_APP), env=env, timeout=10)
                if code != 0:
                    self.set_state('unavailable', 'Docker Desktop could not be opened. Open it and retry local search.')
                    return
                deadline = asyncio.get_running_loop().time() + 90
                while asyncio.get_running_loop().time() < deadline:
                    env.pop('DOCKER_CONTEXT', None)
                    context = await local_context(docker, env)
                    if context:
                        env['DOCKER_CONTEXT'] = context
                        if (await run_command(str(docker), 'info', env=env, timeout=5))[0] == 0:
                            ready = True
                            break
                    await asyncio.sleep(2)
                if not ready:
                    self.set_state('unavailable', 'Docker did not become ready in time. Complete any Docker setup and retry local search.')
                    return
            self.set_state('starting', 'Starting Cado’s private search container…')
            directory = Path(os.getenv('CADO_SEARCH_DIR', str(PROJECT_ROOT / 'search')))
            if os.getenv('CADO_DISTRIBUTION') == '1' and not directory.exists():
                # Application resources are signed/read-only. Initialize mutable
                # Compose configuration in the private per-user data directory.
                shutil.copytree(PROJECT_ROOT / 'search', directory)
            code, _ = await run_command('/bin/bash', str(directory / 'start.sh'), env=env, timeout=160)
            if code == 0 and await SearxngSearch(preferences).health():
                self.set_state('healthy', 'Local search is running.')
            else:
                self.set_state('unavailable', 'Local search could not start. Retry startup or check Docker Desktop. Existing search fallbacks are still available.')
        except asyncio.CancelledError:
            raise
        except Exception:
            # Startup failure is isolated from chat and other local workflows.
            self.set_state('unavailable', 'Local search startup encountered an error. Check Docker Desktop and retry.')

    async def wait_briefly(self) -> None:
        # Let research started immediately after Cado launch wait a little for
        # the service. Never hold the agent indefinitely while Docker boots.
        if self.task is not None and not self.task.done():
            await asyncio.wait({self.task}, timeout=8)

    async def stop(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


# Only installed by the authenticated native desktop lifespan. Ordinary web
# development and isolated tests do not launch Docker or containers.
active_service: SearchService | None = None


def startup_status() -> dict:
    return active_service.status() if active_service else {
        'state': 'manual', 'message': 'Automatic search startup is available in the native Cado application.',
        'managed': False, 'starting': False,
    }

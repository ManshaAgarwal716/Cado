"""Desktop search autostart uses only fixed, local Docker operations."""
import asyncio
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import search_cache, search_provider, search_service
from app.db import initialize


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'local.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.delenv('CADO_SEARCH_PROVIDER', raising=False)
    monkeypatch.delenv('CADO_SEARXNG_URL', raising=False)
    initialize()


def test_healthy_service_is_reused_without_docker(database, monkeypatch):
    async def healthy(_):
        return True
    monkeypatch.setattr(search_provider.SearxngSearch, 'health', healthy)
    monkeypatch.setattr(search_service, 'docker_executable', lambda: pytest.fail('Docker is unnecessary'))

    async def run():
        manager = search_service.SearchService()
        first = manager.start(automatic=True)
        pending = manager.task
        manager.start(automatic=True)
        assert manager.task is pending and first['starting']
        await pending
        assert manager.status()['state'] == 'healthy'
        assert not manager.status()['starting']
    asyncio.run(run())


def test_cold_desktop_starts_engine_then_compose(database, tmp_path, monkeypatch):
    docker = tmp_path / 'docker'
    app = tmp_path / 'Docker.app'
    app.mkdir()
    monkeypatch.setattr(search_service, 'DOCKER_APP', app)
    monkeypatch.setattr(search_service, 'docker_executable', lambda: docker)
    monkeypatch.setenv('GROQ_API_KEY', 'fixture-do-not-pass')
    monkeypatch.setenv('CADO_LOCAL_TOKEN', 'fixture-do-not-pass')
    monkeypatch.setenv('DOCKER_HOST', 'ssh://remote.invalid')
    calls = []
    info_calls = 0
    health_calls = 0

    async def healthy(_):
        nonlocal health_calls
        health_calls += 1
        return health_calls == 2

    async def command(*args, env, timeout, capture=False):
        nonlocal info_calls
        calls.append(args)
        assert not {'GROQ_API_KEY', 'CADO_LOCAL_TOKEN', 'DOCKER_HOST'} & env.keys()
        if args[1:3] == ('context', 'show'):
            return 0, 'remote'
        if args[1:3] == ('context', 'inspect'):
            assert args[3] == 'desktop-linux'
            return 0, 'unix:///tmp/docker.sock'
        if args[1] == 'info':
            assert env['DOCKER_CONTEXT'] == 'desktop-linux'
            info_calls += 1
            return (1 if info_calls == 1 else 0), ''
        if args[0] == '/usr/bin/open':
            assert args == ('/usr/bin/open', '-g', '-a', str(app))
            return 0, ''
        assert args == ('/bin/bash', str(search_service.PROJECT_ROOT / 'search/start.sh'))
        assert env['DOCKER_CONTEXT'] == 'desktop-linux' and timeout == 160
        return 0, ''

    monkeypatch.setattr(search_provider.SearxngSearch, 'health', healthy)
    monkeypatch.setattr(search_service, 'run_command', command)

    async def run():
        manager = search_service.SearchService()
        manager.start(automatic=True)
        await manager.task
        assert manager.status()['state'] == 'healthy'
    asyncio.run(run())
    assert sum(args[0] == '/usr/bin/open' for args in calls) == 1
    assert sum(args[0] == '/bin/bash' for args in calls) == 1


def test_opt_out_and_custom_endpoint_do_not_start_docker(database):
    manager = search_service.SearchService()
    search_cache.save_settings(search_cache.SearchSettings(auto_start=False))
    assert manager.start(automatic=True)['state'] == 'disabled' and manager.task is None
    search_cache.save_settings(search_cache.SearchSettings(endpoint='http://127.0.0.1:8899'))
    assert manager.start(automatic=True)['state'] == 'external' and manager.task is None
    search_cache.save_settings(search_cache.SearchSettings(provider='tavily'))
    assert manager.start()['state'] == 'external' and manager.task is None


def test_missing_docker_reports_failure_without_blocking(database, monkeypatch):
    async def unavailable(_):
        return False
    monkeypatch.setattr(search_provider.SearxngSearch, 'health', unavailable)
    monkeypatch.setattr(search_service, 'docker_executable', lambda: None)

    async def run():
        manager = search_service.SearchService()
        manager.start(automatic=True)
        await manager.task
        assert manager.status()['state'] == 'missing_docker'
        assert 'fallback' in manager.status()['message']
    asyncio.run(run())


def test_remote_docker_context_is_never_selected(monkeypatch):
    async def command(*args, **kwargs):
        if args[2] == 'show':
            return 0, 'remote'
        return 0, 'ssh://example.invalid'
    monkeypatch.setattr(search_service, 'run_command', command)
    assert asyncio.run(search_service.local_context(Path('/local/docker'), {})) is None


def test_native_backend_lifespan_starts_service_and_stays_responsive(database, monkeypatch):
    from app.main import app
    calls = []
    monkeypatch.setenv('CADO_DESKTOP_MODE', '1')
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    monkeypatch.delenv('CADO_PARENT_PID', raising=False)
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)

    class FakeService:
        def start(self, *, automatic=False):
            calls.append(('start', automatic))
            return self.status()
        def status(self):
            return {'state':'waiting_for_docker','message':'Starting…','managed':True,'starting':True}
        async def stop(self):
            calls.append(('stop', False))

    monkeypatch.setattr(search_service, 'SearchService', FakeService)
    with TestClient(app) as client:
        assert client.get('/health').json() == {'status':'ok'}
        assert client.get('/providers/search/startup').json()['starting']
        assert client.post('/providers/search/start').json()['managed']
    assert calls == [('start', True), ('start', False), ('stop', False)]
    assert search_service.active_service is None

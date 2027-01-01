import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, agent_provider, evidence, model_provider, research, schedules, tasks
from app.main import app


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_SEARCH_PROVIDER', 'tavily')
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as client:
        yield client


def use_transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(research.httpx, 'AsyncClient',
                        lambda **options: original(transport=httpx.MockTransport(handler), **options))


@pytest.mark.parametrize(('status', 'headers', 'expected_calls', 'final_state'), [
    (429, {'Retry-After': '1'}, 2, None),
    (429, {'Retry-After': '600'}, 1, 'rate_limited'),
    (429, {}, 1, 'rate_limited'),
    (432, {}, 1, 'quota_limited'),
    (401, {}, 1, 'access_denied'),
])
def test_tavily_retries_only_the_short_rate_limit(monkeypatch, status, headers, expected_calls, final_state):
    import json
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'subscription-fixture')
    monkeypatch.setenv('TAVILY_API_KEY', 'unused-tavily-fixture')
    calls, waits = [], []

    def handler(req):
        calls.append(req)
        assert req.url.host == 'api.tavily.com'
        assert req.url.path == '/search' and req.method == 'POST'
        assert req.headers['X-Tavily-Access-Mode'] == 'keyless'
        assert 'authorization' not in req.headers and 'x-subscription-token' not in req.headers
        assert 'subscription-fixture' not in str(json.loads(req.content))
        if len(calls) == 1:
            return httpx.Response(status, headers=headers, json={'detail': 'raw private response'})
        return httpx.Response(200, json={'results': [
            {'title': 'Valid result', 'url': 'https://example.com/page'},
            {'title': 'Unsafe result', 'url': 'javascript:alert(1)'},
        ]})

    async def wait(seconds):
        waits.append(seconds)

    use_transport(monkeypatch, handler)
    monkeypatch.setattr(research.asyncio, 'sleep', wait)
    if final_state:
        with pytest.raises(research.SearchRejected) as info:
            asyncio.run(research.TavilySearch().search('matching pages subscription-fixture'))
        assert info.value.state == final_state
        assert info.value.status == status
        assert 'raw private response' not in str(info.value)
    else:
        results = asyncio.run(research.TavilySearch().search('matching pages subscription-fixture'))
        assert [item['url'] for item in results] == ['https://example.com/page']
    assert len(calls) == expected_calls
    assert waits == ([1] if expected_calls == 2 else [])


def test_auth_rejection_blocks_the_agent_and_records_evidence_once(local, monkeypatch):
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'subscription-fixture')
    sent = []

    def handle(request):
        sent.append(request)
        return httpx.Response(401, json={'detail': 'subscription-fixture'})

    use_transport(monkeypatch, handle)

    async def plan(_):
        return ['Search for sources']

    async def decide(_):
        return {'action': 'tool', 'tool': 'search_web', 'arguments': {'query': 'reliable sources'}, 'summary': 'Find sources'}

    monkeypatch.setattr(agent_provider, 'make_plan', plan)
    monkeypatch.setattr(agent_provider, 'next_action', decide)
    task = local.post('/tasks', json={'goal':'Search for sources subscription-fixture', 'kind':'research'}).json()
    identifier, token, approval = tasks.claim_next()
    asyncio.run(agent_engine.run_task(identifier, approval, token))
    packet = evidence.packet(identifier)
    assert len(sent) == 1
    assert packet['outcome'] == 'blocked'
    assert not packet['verification']['passed']
    assert packet['errors'][0]['provider_state'] == 'access_denied' and packet['errors'][0]['provider'] == 'tavily'
    assert 'subscription-fixture' not in str(task) + str(packet)


def test_groq_uses_retry_after_before_the_daily_header():
    before = time.time()
    error = model_provider.http_error(httpx.Response(429, headers={
        'Retry-After': '864', 'X-RateLimit-Remaining-Requests': '0', 'X-RateLimit-Reset-Requests': '24h0m0s',
    }))
    assert before + 864 <= error.retry_at < before + 865


def test_research_connects_to_a_validated_address_with_original_tls_host(monkeypatch):
    monkeypatch.setattr(research.socket, 'getaddrinfo',
        lambda *args, **kwargs: [(research.socket.AF_INET, 1, 6, '', ('93.184.216.34', 443))])

    def handle(request):
        assert request.url.host == '93.184.216.34'
        assert request.headers['host'] == 'example.com'
        assert request.extensions['sni_hostname'] == 'example.com'
        return httpx.Response(200, headers={'Content-Type': 'text/html'}, text='<p>Source evidence</p>')

    use_transport(monkeypatch, handle)
    result = asyncio.run(research.fetch_public_html('https://example.com/page'))
    assert result['url'] == 'https://example.com/page'
    assert result['content'] == 'Source evidence'


def test_scheduled_research_keeps_source_requirements_and_redacts_goal(local, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'subscription-fixture')
    now = datetime.now(timezone.utc)
    schedule = schedules.create(schedules.ScheduleInput(
        goal='Compare sources subscription-fixture', kind='research', due_at=now))
    identifier, = schedules.enqueue_due(now)
    task = tasks.get_task(identifier)
    assert task['scope']['claim_evidence']
    assert 'subscription-fixture' not in schedule['goal'] + task['goal']
    with pytest.raises(ValueError, match='configured credential'):
        tasks.request_approval(identifier, 'browser_submit', {'secret': 'subscription-fixture'})
    assert tasks.get_task(identifier)['approvals'] == []


def test_legacy_search_key_cannot_be_saved_as_a_memory(local, monkeypatch):
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'subscription-fixture')
    response = local.post('/memories', json={'content':'Remember subscription-fixture'})
    assert response.status_code == 422
    assert 'subscription-fixture' not in response.text
    reply = local.post('/chat', json={'message': 'Remember subscription-fixture'})
    assert reply.status_code == 200
    assert 'did not save' in reply.json()['reply']
    assert 'subscription-fixture' not in reply.text
    assert local.get('/memories').json() == []


def test_browser_write_permission_requires_the_exact_method_and_is_consumed_once():
    from app.browser_agent import Session
    session = Session(context=None, page=None, submit_allowed=True,
                      submit_target='https://example.com/form', submit_method='POST')
    with pytest.raises(ValueError, match='Background writes'):
        session.require_request_permission('https://example.com/form', 'DELETE')
    session.require_request_permission('https://example.com/form', 'POST')
    with pytest.raises(ValueError, match='Background writes'):
        session.require_request_permission('https://example.com/form', 'POST')


def test_managed_chromium_blocks_websocket_before_it_reaches_server(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from app import browser_agent

    class Fixture(BaseHTTPRequestHandler):
        upgrades = 0

        def do_GET(self):
            if self.headers.get('Upgrade', '').lower() == 'websocket':
                type(self).upgrades += 1
            body = b"""<html><body><div id="status">waiting</div><script>
                const socket = new WebSocket('ws://' + location.host + '/socket');
                socket.onclose = () => document.querySelector('#status').textContent = 'closed';
                </script></body></html>"""
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Fixture) as server:
        origin = f'http://127.0.0.1:{server.server_port}'
        monkeypatch.setenv('CADO_BROWSER_TEST_ORIGINS', origin)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        async def verify():
            task_id = 'socket-guard-fixture'
            try:
                await browser_agent.open_page(task_id, origin)
                page = browser_agent.manager.sessions[task_id].page
                await page.wait_for_function("document.querySelector('#status').textContent === 'closed'", timeout=5000)
            finally:
                await browser_agent.manager.close(task_id)

        try:
            asyncio.run(verify())
            assert Fixture.upgrades == 0
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_explicit_search_budget_is_enforced_even_if_model_repeats(local, monkeypatch):
    from app import search_cache, search_provider
    calls = []
    async def search(query, count, *, fresh=False):
        calls.append(query)
        return 'searxng', [{'url':'https://example.org/result', 'title':'Result'}]
    monkeypatch.setattr(search_provider, 'search_public_web', search)
    task = local.post('/tasks', json={'kind':'research', 'goal':'Search once for Python documentation, then retrieve the pages.'}).json()
    assert task['scope']['search_limit'] == 1
    assert search_cache.search_limit('Perform one fresh local SearXNG search for Python.') == 1
    assert search_cache.search_limit('Do not search the web; use known sources.') == 0
    tid, token, _ = tasks.claim_next()
    tasks.set_status(tid, 'running', plan=['Search', 'Read sources'])
    from app.tool_registry import execute
    ctx = {'task_id':tid, 'run_token':token, 'kind':'research', 'project_id':None, 'agent_run':True}
    tasks.event(tid, 'tool_requested', 'Search', {'tool':'search_web'})
    asyncio.run(execute('search_web', {'query':'Python documentation'}, ctx))
    assert search_cache.remaining_searches(tasks.get_task(tid)) == 0
    assert 'search_web' not in {t['name'] for t in agent_provider._catalog(tasks.get_task(tid))}
    tasks.event(tid, 'tool_requested', 'Second query', {'tool':'search_web'})
    with pytest.raises(ValueError, match='search limit'):
        asyncio.run(execute('search_web', {'query':'Another search'}, ctx))
    assert calls == ['Python documentation']


def test_unsupported_version_claim_downgraded_to_uncertainty(local):
    task = tasks.create_task('Compare the two formats', 'research')
    url_a, url_b = 'https://example.org/python', 'https://example.net/json'
    quote_a = 'The parser allows strings, lists and Ellipsis.'
    quote_b = 'JSON objects can represent structured data.'
    for url, quote in ((url_a,quote_a),(url_b,quote_b)):
        research.record_source(task['id'], {'url':url, 'content':quote})
    result = research.claim_report(task['id'], 'Comparison', 'Review the two formats.', [
        {'claim':'Ellipsis is allowed as of Python 3.2.', 'status':'source_supported', 'citations':[{'url':url_a, 'quote':quote_a}]},
        {'claim':'JSON objects can represent structured data.', 'status':'source_supported', 'citations':[{'url':url_b, 'quote':quote_b}]},
    ])
    assert result['claims'][0]['status'] == 'uncertain'
    assert 'limitation' in result['claims'][0]
    assert result['claims'][1]['status'] == 'source_supported'
    assert result['claims'][1]['semantic_verification'] == 'requires review'


def test_git_cannot_walk_outside_registered_folder(local, tmp_path, monkeypatch):
    import subprocess
    from app import projects
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    parent = tmp_path / 'repository'; parent.mkdir()
    child = parent / 'child'; child.mkdir()
    subprocess.run(['git','init',str(parent)], check=True, capture_output=True)
    item = projects.register_project(str(child))
    assert projects.git_status(item['id'])['available'] is False
    with pytest.raises(ValueError, match='rooted at the approved folder'):
        projects._git(child, 'switch', '-c', 'forbidden')
    assert not (parent/'.git/refs/heads/forbidden').exists()


def test_migration_creates_consistent_private_backup(local, tmp_path):
    from app.db import connection, initialize, database_path
    import sqlite3
    original = tasks.create_task('Preserve this migration test', 'general')
    with connection() as db:
        db.execute('DROP TABLE groq_capacity')
        db.execute('UPDATE schema_version SET version=14')
    initialize()
    backups = list(database_path().parent.glob('*.pre-v14-*.backup'))
    assert len(backups) == 1 and backups[0].stat().st_mode & 0o077 == 0
    with sqlite3.connect(backups[0]) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('SELECT id FROM agent_tasks WHERE id=?',(original['id'],)).fetchone()
        assert db.execute('SELECT version FROM schema_version').fetchone()[0] == 14
    assert tasks.get_task(original['id'])['goal'] == original['goal']


def test_invalid_request_does_not_echo_credential(local):
    raw = 'gsk_fixture_secret_value_1234567890'
    response = local.post('/tasks', json={'goal':'Test request', 'kind':raw})
    assert response.status_code == 422 and raw not in response.text


def test_case_variant_credentials_and_hardlinked_files_are_blocked(tmp_path):
    import os
    from app import workspace
    root = tmp_path / 'approved'; root.mkdir()
    for name in ('.ENV', 'Credentials.JSON', 'certificate.PEM', '.SSH'):
        with pytest.raises(ValueError, match='not accessible'):
            workspace.safe_path(root, name)
    outside = tmp_path / 'outside.txt'; outside.write_text('Private test fixture')
    os.link(outside, root/'alias.txt')
    with pytest.raises(ValueError, match='hard links'):
        workspace.read_text(root, 'alias.txt')
    (root/'normal.txt').write_text('Visible synthetic note')
    assert workspace.read_text(root,'normal.txt') == 'Visible synthetic note'

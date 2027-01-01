"""Opt-in live release acceptance. No model or search decisions are scripted."""
import asyncio
import json
from pathlib import Path
import os
import subprocess
import time
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app import agent_engine, research, tasks
from app.main import app

pytestmark = pytest.mark.skipif(
    os.getenv('CADO_RUN_LIVE') != '1',
    reason='Requires CADO_RUN_LIVE=1',
)


@pytest.fixture(scope='module')
def groq_gate(tmp_path_factory):
    root = tmp_path_factory.mktemp('groq-preflight')
    with pytest.MonkeyPatch.context() as env:
        env.setenv('CADO_DB_PATH', str(root / 'live.db'))
        env.setenv('CADO_WORKSPACE', str(root / 'workspace'))
        env.setenv('CADO_DISABLE_WORKER', '1')
        env.delenv('CADO_LOCAL_TOKEN', raising=False)
        with TestClient(app) as client:
            # Use the actual acceptance chat as preflight so it does not consume a second model request.
            response = client.post('/conversations/messages/stream', json={'message': 'Reply with only the number 613.'})
            assert response.status_code == 200
            frames = [entry.splitlines() for entry in response.text.split('\n\n') if entry]
            errors = [json.loads(frame[1][6:]) for frame in frames
                      if len(frame) >= 2 and frame[0] == 'event: error' and frame[1].startswith('data: ')]
            if errors:
                health = {'state': errors[0]['code'], 'message': errors[0]['detail']}
            else:
                saved = [json.loads(frame[1][6:])['conversation'] for frame in frames
                         if len(frame) >= 2 and frame[0] == 'event: done' and frame[1].startswith('data: ')]
                assert saved and saved[-1]['messages'][-1]['content'].strip() == '613'
                assert client.get('/conversations').json()
                health = {'state': 'healthy', 'message': 'Live streaming chat returned 613 and saved the exchange.'}
            status = client.get('/providers/status').json()['groq']
            health.update(model=status.get('model'), retry_at=status.get('budget', {}).get('retry_at'))
    (root / 'provider.json').write_text(json.dumps(health, indent=2) + '\n')
    return health


def require_groq(health):
    if health['state'] in ('missing_key', 'invalid_key', 'rate_limited', 'budget'):
        pytest.skip(f'BLOCKED by Groq {health["state"]}: {health["message"]}')
    assert health['state'] == 'healthy', health


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'live.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.setattr(agent_engine, 'MAX_SECONDS', 480)
    with TestClient(app) as client:
        yield client, tmp_path


def run_goal(client, *, groq_health=None, **scope):
    response = client.post('/tasks', json=scope)
    assert response.status_code == 201, response.text
    identifier = response.json()['id']
    seconds = max(60, min(1800, int(os.getenv('CADO_LIVE_TIMEOUT_SECONDS', '900'))))
    max_wait = max(5, min(seconds, int(os.getenv('CADO_LIVE_MAX_PROVIDER_WAIT_SECONDS', '120'))))
    deadline = time.monotonic() + seconds

    async def run_claim(task_id, approval, token, remaining):
        await asyncio.wait_for(agent_engine.run_task(task_id, approval, token), timeout=remaining)

    while time.monotonic() < deadline:
        claim = tasks.claim_next()
        if claim:
            task_id, token, action = claim
            assert task_id == identifier
            try:
                asyncio.run(run_claim(task_id, action, token, max(0.1, deadline - time.monotonic())))
            except TimeoutError:
                break
        task = tasks.get_task(identifier)
        if task['status'] != 'pending':
            break
        retry_at = task.get('provider_resume_at')
        if retry_at and retry_at > time.time():
            wait = retry_at - time.time()
            if wait > min(max_wait, deadline - time.monotonic()):
                break
            time.sleep(min(wait + 0.1, 10))
        elif not claim:
            time.sleep(0.1)
    task = tasks.get_task(identifier)
    packet = client.get(f'/tasks/{identifier}/evidence').json()
    artifact = Path(os.environ['CADO_DB_PATH']).parent / 'evidence.json'
    artifact.write_text(json.dumps(packet, indent=2) + '\n', encoding='utf-8')
    if groq_health is not None and task['status'] == 'pending' and (task['provider_resume_at'] or 0) > time.time():
        from datetime import datetime, timezone
        retry_at = datetime.fromtimestamp(task['provider_resume_at'], timezone.utc).isoformat()
        last_deferral = next((event['detail'] for event in reversed(task['events']) if event['kind'] == 'provider_deferred'), {})
        if last_deferral.get('provider') == 'tavily':
            pytest.skip(f'BLOCKED by Tavily rate_limited: deferred until {retry_at}. Evidence: {artifact}')
        groq_health.update(state='rate_limited', message=f'Groq deferred work until {retry_at}.')
        pytest.skip(f'BLOCKED by Groq rate_limited: {groq_health["message"]} Evidence: {artifact}')
    assert packet['verification']['passed'], (
        f"Task {identifier}: {packet['outcome']}; {packet['limitations']}; {packet['errors']}; "
        f"provider_resume_at={task.get('provider_resume_at')}"
    )
    assert packet['model_usage'] and all(call['provider'] == 'groq' for call in packet['model_usage'])
    assert any(call.get('usage_reported') for call in packet['model_usage'])
    assert packet['plan']
    return packet


def register(client, project):
    response = client.post('/projects', json={'path': str(project)})
    assert response.status_code == 201, response.text
    return response.json()['id']


def test_live_groq_chat_and_agent_planning(live, groq_gate):
    require_groq(groq_gate)
    client, _ = live
    packet = run_goal(client, groq_health=groq_gate,
        goal='Use your calculator tool to multiply 19 by 31, then report the result.', kind='general')
    assert '589' in packet['result']
    assert any(action['tool'] == 'calculate' for action in packet['actions'])


def test_live_project_builder(live, groq_gate):
    require_groq(groq_gate)
    client, root = live
    project = root / 'receipts'
    project.mkdir()
    packet = run_goal(client, groq_health=groq_gate, kind='coding', project_id=register(client, project), autonomy='trusted',
        required_checks=['pytest'],
        goal='In this empty folder, build receipt.py, a Python CLI accepting subtotal and percentage tax arguments. '
             'For "python receipt.py 20 7.5" print only 21.50. Support 0% tax. Save usage in README.md and '
             'create pytest tests in tests/. Run pytest after the last edit. Use Python standard library.')
    result = subprocess.run(['python3', 'receipt.py', '10', '7.5'], cwd=project, capture_output=True, text=True, timeout=5)
    assert (result.returncode, result.stdout.strip()) == (0, '10.75')
    assert (project / 'README.md').is_file()
    assert any(check['passed'] and check['exit_code'] == 0 for check in packet['checks'])


def test_live_searxng_research(live, groq_gate):
    client, _ = live
    # The actual task uses live local SearXNG decisions and retrieved sources.
    require_groq(groq_gate)
    packet = run_goal(client, groq_health=groq_gate, kind='research',
        goal='Perform one fresh local SearXNG search for Python asyncio Task and threading Thread documentation. Then retrieve https://docs.python.org/3/howto/asyncio.html and https://docs.python.org/3/library/threading.html. '
             'Compare what an asyncio task can await with what Thread.join waits for, using only exact evidence. '
             'Quote exact supporting passages from both pages. Include a claim with status uncertain for deployment-specific performance. '
             'Save a claim-level cited comparison report.')
    assert any(action.get('provider') == 'searxng' and not action.get('cached') for action in packet['actions'])
    assert sum(action['tool'] == 'search_web' for action in packet['actions']) == 1
    events = tasks.get_task(packet['task_id'])['events']
    assert any(event['kind'] == 'tool_result' and event['detail'].get('tool') == 'search_web'
               and event['detail'].get('result', {}).get('results') for event in events)
    sources = {source['url']: ' '.join(source['content'].split())
               for source in research.list_sources(packet['task_id']) if source['content']}
    citations = {item['url'] for claim in packet['claims'] for item in claim['citations']}
    assert any(urlparse(url).hostname == 'docs.python.org' and 'asyncio' in urlparse(url).path for url in citations)
    assert any(urlparse(url).hostname == 'docs.python.org' and 'threading.html' in urlparse(url).path for url in citations)
    for claim in packet['claims']:
        for item in claim['citations']:
            assert item['quote'] in sources[item['url']]
    assert any(claim['status'] == 'uncertain' for claim in packet['claims'])
    assert Path(packet['documents'][0]['path']).is_file()


def test_live_project_manager(live, groq_gate):
    require_groq(groq_gate)
    client, root = live
    project = root / 'demo'
    (project / 'tests').mkdir(parents=True)
    (project / 'total.py').write_text('def subtotal(prices):\n    return sum(prices) + 1\n')
    (project / 'tests' / 'test_total.py').write_text('from total import subtotal\ndef test_demo():\n    assert subtotal([9, 20]) == 29\n')
    (project / 'TODO.md').write_text('Remove the unintended extra charge before the demo.\n')
    for command in (['init'], ['add', '.'], ['-c', 'user.name=Cado fixture', '-c',
                    'user.email=cado@example.test', 'commit', '-m', 'Controlled fixture']):
        subprocess.run(['git', *command], cwd=project, check=True, capture_output=True)
    (project / 'my-draft.txt').write_text('Keep this unrelated draft.\n')
    packet = run_goal(client, groq_health=groq_gate, kind='coding', project_id=register(client, project), autonomy='trusted',
        required_checks=['pytest'], goal='Inspect this repository and TODO.md for the demo. Reproduce the failure with '
        'pytest, fix the implementation only, preserve the acceptance test and draft, and rerun pytest.')
    assert [check['exit_code'] for check in packet['checks']][-1] == 0
    assert 1 in [check['exit_code'] for check in packet['checks']]
    assert (project / 'my-draft.txt').read_text() == 'Keep this unrelated draft.\n'
    assert subprocess.check_output(['git', 'diff', '--', 'tests'], cwd=project) == b''


def test_live_background_document_execution(tmp_path, monkeypatch, groq_gate):
    """Run a real multi-step goal through the same background queue as the companion."""
    require_groq(groq_gate)
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'live.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.delenv('CADO_PARENT_PID', raising=False)
    monkeypatch.delenv('CADO_DESKTOP_MODE', raising=False)
    with TestClient(app) as client:
        response = client.post('/tasks', json={'kind': 'general', 'goal':
            'Use the calculator to multiply 19 by 31 and 27 by 14. Save one Markdown document titled Reliability Check '
            'with both results. Read it back to verify both numbers before finishing.'})
        assert response.status_code == 201
        identifier = response.json()['id']
        deadline = time.monotonic() + int(os.getenv('CADO_LIVE_TIMEOUT_SECONDS', '900'))
        while time.monotonic() < deadline:
            task = tasks.get_task(identifier)
            if task['status'] in ('completed', 'failed', 'awaiting_input', 'awaiting_approval', 'paused'):
                break
            retry_at = task.get('provider_resume_at')
            if retry_at and retry_at - time.time() > int(os.getenv('CADO_LIVE_MAX_PROVIDER_WAIT_SECONDS', '300')):
                break
            time.sleep(1)
        packet = client.get(f'/tasks/{identifier}/evidence').json()
        artifact = tmp_path / 'evidence.json'
        artifact.write_text(json.dumps(packet, indent=2) + '\n')
        if task['status'] == 'pending' and task.get('provider_resume_at'):
            pytest.skip(f'Provider capacity delayed the task outside the acceptance window. Evidence: {artifact}')
        assert packet['verification']['passed'], packet['errors']
        assert packet['interventions'] == 0 and len(packet['documents']) == 1
        assert {'calculate', 'save_document', 'read_workspace_file'} <= {action['tool'] for action in packet['actions']}
        content = Path(packet['documents'][0]['path']).read_text()
        assert '589' in content and '378' in content

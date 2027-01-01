"""Product API regression cases against real SQLite and the provider wire boundary."""
from datetime import datetime, timezone
import json
import stat
import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, memory, model_provider, productivity, profile, workspace
from app.main import app


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.setenv('GROQ_API_KEY', 'environment-fixture-key')
    with TestClient(app) as client:
        yield client, tmp_path


def test_profile_setup_privacy_edit_and_restart(local):
    client, _ = local
    assert client.get('/profile').json()['onboarded'] is False
    initial = {'name': 'A student', 'goals': 'Build Python research agents', 'work': 'Study AI engineering',
               'skills': 'Python beginner', 'working_hours': 'Mornings', 'tools': 'Terminal',
               'expectations': 'Run tests and explain setup', 'onboarded': True, 'communication': 'concise'}
    assert client.put('/profile', json=initial).status_code == 200
    assert profile.relevant_context('Python coding', 'coding') == {}
    initial['use_context'] = True
    saved = client.put('/profile', json=initial).json()
    context = profile.relevant_context('Python coding', 'coding')
    assert context['communication'] == 'concise' and context['skills'] == 'Python beginner'
    assert 'working_hours' not in context and 'name' not in context and len(context) <= 4
    initial['name'] = 'Updated name'
    client.put('/profile', json=initial).raise_for_status()
    with TestClient(app) as reopened:
        assert reopened.get('/profile').json()['name'] == 'Updated name'
        assert reopened.get('/profile').json()['onboarded']
        rejected = reopened.put('/profile', json={**saved, 'goals':'environment-fixture-key'})
        assert rejected.status_code == 422 and 'environment-fixture-key' not in rejected.text
        assert reopened.delete('/profile').status_code == 400
        assert reopened.delete('/profile?confirm=true').json()['name'] == ''
        assert reopened.get('/profile').json()['onboarded']


def test_private_provider_setup_replacement_checks_and_disconnect(local, monkeypatch):
    client, root = local
    key = 'fixture-new-local-secret'
    response = client.put('/providers/groq/credential', json={'key': key})
    assert response.status_code == 200 and key not in response.text
    assert config.api_key() == key
    path = config.credential_path('groq')
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == key
    with pytest.raises(ValueError):
        workspace.safe_path(root, path.name)
    assert path.name not in workspace.list_files(root)
    assert key not in workspace.redact_secrets(f'Exception: {key}')
    for route in ('/settings', '/profile', '/diagnostics', '/providers/status'):
        assert key not in client.get(route).text
    assert key.encode() not in (root / 'cado.db').read_bytes()
    invalid = client.put('/providers/groq/credential', json={'key': f'{key} whitespace'})
    assert invalid.status_code == 422 and key not in invalid.text
    assert client.put('/profile', json={'goals':key}).status_code == 422
    assert client.put('/settings', json={'voice_name': key}).status_code == 422
    sent = []
    def handle(request):
        assert request.headers['authorization'] == f'Bearer {key}'
        sent.append(request.url.path)
        if request.url.path.endswith('/models'):
            return httpx.Response(200, json={'data': [{'id': config.GROQ_MODEL}, {'id': config.GROQ_FALLBACK_MODEL}]})
        return httpx.Response(200, json={'choices':[{'message':{'content':'OK'},'finish_reason':'stop'}],
                                        'usage':{'prompt_tokens':10,'completion_tokens':2,'total_tokens':12}})
    monkeypatch.setattr(model_provider, '_client', lambda _: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert client.post('/providers/check', json={'provider':'groq'}).json()['state'] == 'healthy'
    assert len(sent) == 2
    assert client.get('/providers/status').json()['groq']['last_check']['state'] == 'healthy'
    assert client.get('/providers/usage').json()[0]['reported_tokens'] == 12
    with TestClient(app) as reopened:
        assert config.api_key() == key
        assert reopened.delete('/providers/groq/credential').status_code == 200
        assert config.api_key() is None
        assert reopened.get('/settings').json()['groq_configured'] is False
        assert key not in reopened.get('/providers/status').text
    assert client.put('/providers/tavily/credential', json={'key':'unused-keyless-fixture'}).status_code == 422
    assert client.get('/settings').json()['tavily_status']['state'] == 'keyless'
    assert 'brave_configured' not in client.get('/settings').json()
    assert client.post('/providers/groq/environment').status_code == 200
    assert config.api_key() == 'environment-fixture-key'


def test_desktop_credentials_require_native_header(local, monkeypatch):
    client, _ = local
    monkeypatch.setenv('CADO_DESKTOP_MODE', '1')
    monkeypatch.setenv('CADO_LOCAL_TOKEN', 'native-session-test-token')
    client.cookies.set('cado_session', 'native-session-test-token')
    response = client.put('/providers/groq/credential', json={'key':'native-fixture-secret'})
    assert response.status_code == 403 and 'native-fixture-secret' not in response.text
    response = client.put('/providers/groq/credential', json={'key':'native-fixture-secret'},
                          headers={'X-Cado-Token':'native-session-test-token'})
    assert response.status_code == 200 and config.api_key() == 'native-fixture-secret'


def test_settings_notifications_summaries_and_memory_controls(local):
    client, root = local
    project = root / 'project'; project.mkdir()
    pid = client.post('/projects', json={'path':str(project)}).json()['id']
    settings = {**client.get('/settings').json(), 'default_project_id': pid, 'default_priority':3,
                'memory_suggestions':False, 'quiet_start':'22:00','quiet_end':'07:00', 'daily_summary':True,
                'summary_time':'08:00', 'notify_completion':False}
    assert client.put('/settings', json=settings).status_code == 200
    assert memory.propose_from_statement('I prefer practical explanations') is None
    assert client.post('/personal-tasks', json={'title':'Prepare demo', 'priority':3}).status_code == 201
    assert client.post('/notifications/test').json()['desktop_enabled']
    assert not productivity.desktop_delivery('reminder', productivity.get_settings(), datetime(2026,12,1,23,tzinfo=timezone.utc))
    assert productivity.fire_daily_summary(datetime(2026,12,1,9,tzinfo=timezone.utc))
    assert not productivity.fire_daily_summary(datetime(2026,12,1,10,tzinfo=timezone.utc))
    notices = client.get('/notifications').json()
    assert any(n['kind']=='summary' and 'Prepare demo' in n['body'] for n in notices)
    with TestClient(app) as reopened:
        after = reopened.get('/settings').json()
        assert after['default_project_id'] == pid and after['default_priority'] == 3
        assert after['quiet_start'] == '22:00' and not after['memory_suggestions']
        assert not productivity.fire_daily_summary(datetime(2026,12,1,10,tzinfo=timezone.utc))
        assert len([n for n in reopened.get('/notifications/desktop').json() if n['kind'] == 'summary']) == 1
        assert reopened.put('/settings', json={**settings, 'quiet_end':''}).status_code == 422


def test_proactivity_and_schedule_history_with_real_worker(tmp_path, monkeypatch):
    import asyncio
    import time
    from app import agent_engine, tasks
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'scheduled.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    monkeypatch.delenv('CADO_PARENT_PID', raising=False)
    async def fixture_run(identifier, action, token):
        tasks.set_status(identifier, 'paused', step='Fixture dispatch observed')
    monkeypatch.setattr(agent_engine, 'run_task', fixture_run)
    with TestClient(app) as client:
        assert client.put('/settings', json={'proactivity_mode':'assistant'}).status_code == 200
        response = client.post('/scheduled-tasks', json={'goal':'Scheduled fixture', 'due_at':'2020-01-01T08:00:00Z','repeat_rule':'daily'})
        assert response.status_code == 201
        identifier = response.json()['id']
        time.sleep(.8)
        assert client.get(f'/scheduled-tasks/{identifier}/history').json() == []
        assert client.put('/settings', json={'proactivity_mode':'proactive'}).status_code == 200
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            history = client.get(f'/scheduled-tasks/{identifier}/history').json()
            if history and history[0]['status']=='paused': break
            time.sleep(.1)
        assert len(history)==1 and history[0]['status']=='paused'
        time.sleep(.8)
        assert len(client.get(f'/scheduled-tasks/{identifier}/history').json())==1


def test_clarification_is_persistent_and_requires_exact_answer(local, monkeypatch):
    import asyncio
    from app import agent_engine, agent_provider, tasks
    client, _ = local
    async def plan(_): return ['Resolve input', 'Calculate and verify']
    async def next_action(task):
        answers = [event for event in task['events'] if event['kind']=='clarification_answered']
        if not answers:
            return {'action':'clarify','question':'Which subtotal should I use?','recommended':'20'}
        assert answers[-1]['detail']['answer'] == '20'
        if not task['tool_calls']:
            return {'action':'tool','tool':'calculate','arguments':{'expression':'20 * 1.1'},'summary':'Calculate total'}
        return {'action':'final','summary':'The calculated total is 22.'}
    monkeypatch.setattr(agent_provider,'make_plan', plan)
    monkeypatch.setattr(agent_provider,'next_action', next_action)
    task_id = client.post('/tasks',json={'goal':'Calculate a total with unspecified subtotal'}).json()['id']
    claim = tasks.claim_next(); asyncio.run(agent_engine.run_task(claim[0],claim[2],claim[1]))
    assert tasks.get_task(task_id)['status'] == 'awaiting_input'
    assert tasks.claim_next() is None
    question = next(event for event in tasks.get_task(task_id)['events'] if event['kind']=='clarification_requested')
    with TestClient(app) as reopened:
        assert reopened.get(f'/tasks/{task_id}').json()['status']=='awaiting_input'
        assert reopened.post(f'/tasks/{task_id}/clarification',json={'event_id':question['id']+1,'answer':'20'}).status_code==409
        assert reopened.post(f'/tasks/{task_id}/clarification',json={'event_id':question['id'],'answer':'20'}).status_code==200
        assert reopened.post(f'/tasks/{task_id}/clarification',json={'event_id':question['id'],'answer':'20'}).status_code==409
        claim = tasks.claim_next(); asyncio.run(agent_engine.run_task(claim[0],claim[2],claim[1]))
        assert reopened.get(f'/tasks/{task_id}/evidence').json()['verification']['passed']

"""V6.1 controlled acceptance; no real provider credentials required."""
import asyncio
from datetime import datetime, timedelta, timezone
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import agent_engine, agent_provider, model_provider, productivity, tasks
from app.instance_lock import AlreadyRunning

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'v61.db'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    with TestClient(app) as c: yield c

def test_provider_status_missing_and_invalid_key(client, monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    monkeypatch.delenv('BRAVE_SEARCH_API_KEY', raising=False)
    response = client.get('/providers/status').json()
    assert response['groq']['state'] == 'missing_key'
    assert response['tavily']['state'] == 'keyless' and 'brave' not in response
    assert client.post('/providers/check', json={'provider':'groq'}).json()['state'] == 'missing_key'
    async def handle(request):
        assert request.url.host == 'api.groq.com'
        return httpx.Response(401, json={'error': {'message': 'sensitive provider body'}})

    monkeypatch.setenv('GROQ_API_KEY', 'test-key')
    monkeypatch.setattr(model_provider, '_client',
                        lambda _: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    result = client.post('/providers/check', json={'provider': 'groq'}).json()
    assert result['state'] == 'invalid_key'
    assert 'sensitive provider body' not in result['message']


def test_stream_reports_missing_key_without_persisting(client, monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    response = client.post('/conversations/messages/stream', json={'message':'What now?'})
    assert 'missing_key' in response.text
    assert client.get('/conversations').json() == []

def test_single_worker_lock(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'lock.db'))
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    with TestClient(app):
        with pytest.raises(AlreadyRunning):
            with TestClient(app): pass

def test_native_health_header_overrides_stale_cookie(client, monkeypatch):
    monkeypatch.setenv('CADO_LOCAL_TOKEN', 'current-session')
    client.cookies.set('cado_session', 'previous-session')
    assert client.get('/api/health').status_code == 401
    response = client.get('/api/health', headers={'X-Cado-Token': 'current-session'})
    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}

def test_database_initialization_failure(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path))  # a directory, not a database
    with pytest.raises(Exception, match='unable to open database file'):
        with TestClient(app):
            pass

def test_reminder_recovery_and_completion(client):
    due = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    reminder = client.post('/reminders', json={'title':'Check progress', 'due_at':due, 'repeat_rule':'daily'}).json()
    assert productivity.fire_due_reminders() == [reminder['id']]
    assert productivity.fire_due_reminders() == []
    assert len(client.get('/notifications').json()) == 1
    client.post(f"/reminders/{reminder['id']}/complete")
    assert productivity.fire_due_reminders() == []
    assert len(client.get('/notifications').json()) == 1

def test_final_requires_tool_evidence(client, monkeypatch):
    async def plan(_task): return ['Use a registered tool']
    async def final(_task): return {'action':'final','summary':'Done'}
    monkeypatch.setattr(agent_provider, 'make_plan', plan)
    monkeypatch.setattr(agent_provider, 'next_action', final)
    created = tasks.create_task('Complete a goal', 'general')
    asyncio.run(agent_engine.run_task(created['id']))
    finished = tasks.get_task(created['id'])
    assert finished['status'] == 'failed'
    assert 'No tool result' in finished['error']

import asyncio
import time
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import tasks, productivity, ai
from app import agent_engine

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'v6.db'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as test_client: yield test_client

def test_personal_tasks_and_reminders(client):
    assert client.post('/personal-tasks', json={'title':'   '}).status_code == 422
    task = client.post('/personal-tasks', json={'title':'Write notes','priority':3}).json()
    assert client.get('/personal-tasks').json()[0]['id'] == task['id']
    assert client.post(f"/personal-tasks/{task['id']}/done", json={'done':True}).json()['completed_at']
    assert client.put(f"/personal-tasks/{task['id']}", json={'title':'Write better notes'}).json()['title'] == 'Write better notes'
    assert client.delete(f"/personal-tasks/{task['id']}").status_code == 204
    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    reminder = client.post('/reminders', json={'title':'Stretch','due_at':due}).json()
    assert productivity.fire_due_reminders() == [reminder['id']]
    assert productivity.fire_due_reminders() == []
    assert client.get('/notifications').json()[0]['reminder_id'] == reminder['id']
    assert client.post(f"/reminders/{reminder['id']}/snooze", json={'minutes':10}).json()['status'] == 'pending'
    assert client.post(f"/reminders/{reminder['id']}/complete").json()['status'] == 'completed'

def test_queue_priority_idempotency_recovery_and_approval(client):
    low = tasks.create_task('Low','general',priority=1,idempotency_key='same')
    high = tasks.create_task('High','general',priority=3)
    assert tasks.create_task('duplicate','general',idempotency_key='same')['id'] == low['id']
    task_id, token, _ = tasks.claim_next()
    assert task_id == high['id'] and token
    assert tasks.get_task(task_id)['started_at']
    tasks.recover_interrupted()
    assert tasks.get_task(task_id)['status'] == 'pending'
    assert tasks.claim_next()[0] == high['id']
    tasks.set_status(high['id'], 'cancelled')
    assert tasks.claim_next()[0] == low['id']
    item = tasks.create_task('Review','general')
    approval = tasks.request_approval(item['id'], 'write_file', {'path':'demo.txt'})
    tasks.decide_approval(approval['id'], True)
    tasks.set_status(item['id'], 'pending')
    assert tasks.claim_next()[2]['id'] == approval['id']
    tasks.recover_interrupted(); tasks.set_status(item['id'], 'pending')
    assert tasks.claim_next()[2] is None

def test_security_static_and_streaming(client, monkeypatch):
    assert client.get('/api/health').json() == {'status':'ok'}
    assert client.post('/personal-tasks', json={'title':'x'}, headers={'Origin':'https://evil.example'}).status_code == 403
    monkeypatch.setenv('CADO_LOCAL_TOKEN', 'secret-token')
    assert client.get('/api/settings').status_code == 401
    assert client.get('/api/settings', headers={'X-Cado-Token':'secret-token'}).status_code == 200
    assert client.get('/', headers={'X-Cado-Token':'secret-token'}).status_code == 200
    monkeypatch.delenv('CADO_LOCAL_TOKEN')
    async def good(*_args):
        yield 'delta', 'Hello'; yield 'completed', ''
    monkeypatch.setattr('app.main.stream_reply', good)
    response = client.post('/conversations/messages/stream', json={'message':'Hi'})
    assert 'event: done' in response.text
    assert len(client.get('/conversations').json()) == 1
    async def broken(*_args):
        yield 'delta', 'incomplete'; raise RuntimeError('provider down')
    monkeypatch.setattr('app.main.stream_reply', broken)
    assert 'event: error' in client.post('/conversations/messages/stream', json={'message':'Again'}).text
    assert len(client.get('/conversations').json()) == 1


def test_settings_and_repeating_reminder(client):
    settings = client.get('/settings').json()
    assert 'groq_configured' in settings and 'tavily_status' in settings
    assert 'GROQ_API_KEY' not in settings
    settings['quiet_mode'] = True
    settings['task_concurrency'] = 1
    assert client.put('/settings', json=settings).json()['quiet_mode'] is True
    assert client.get('/settings').json()['task_concurrency'] == 1
    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    reminder = client.post('/reminders', json={'title':'Daily walk','due_at':due,'repeat_rule':'daily'}).json()
    assert productivity.fire_due_reminders() == [reminder['id']]
    next_due = datetime.fromisoformat(client.get('/reminders').json()[0]['due_at'])
    assert next_due > datetime.now(timezone.utc)
    assert productivity.fire_due_reminders() == []

def test_provider_stream_events(client, monkeypatch):
    import httpx
    import json
    from app import model_provider

    def handle(request):
        assert request.url == httpx.URL('https://api.groq.com/openai/v1/chat/completions')
        assert json.loads(request.content)['stream'] is True
        return httpx.Response(200, text=(
            'data: {"choices":[{"delta":{"content":"Hi"},"finish_reason":null}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"x_groq":{"usage":{"total_tokens":25}}}\n\n'
            'data: [DONE]\n\n'
        ))
    monkeypatch.setenv('GROQ_API_KEY','test-key')
    monkeypatch.setattr(model_provider, '_client',
                        lambda _: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    async def collect(): return [event async for event in ai.stream_reply('Hello', [])]
    events = asyncio.run(collect())
    assert events[0] == ('delta','Hi')
    assert events[1][0] == 'completed' and events[1][1]['total_tokens'] == 25
    assert client.get('/providers/status').json()['groq']['budget']['reported_tokens'] == 25


def test_backend_worker_continues_without_frontend(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'worker.db'))
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    async def fake_run(task_id, action, token):
        assert token == tasks.get_task(task_id)['run_token']
        tasks.set_status(task_id, 'completed', result='Verified in controlled test')
        tasks.event(task_id, 'completed', 'Controlled task completed')
    monkeypatch.setattr(agent_engine, 'run_task', fake_run)
    with TestClient(app) as client:
        task_id = client.post('/tasks', json={'goal':'Do controlled work'}).json()['id']
        until = time.monotonic() + 3
        while time.monotonic() < until and tasks.get_task(task_id)['status'] != 'completed':
            time.sleep(0.05)
        assert tasks.get_task(task_id)['status'] == 'completed'
        assert client.get('/notifications').json()[0]['task_id'] == task_id
        with client.stream('GET', f'/tasks/{task_id}/events') as response:
            body = ''.join(response.iter_text())
        assert 'Controlled task completed' in body

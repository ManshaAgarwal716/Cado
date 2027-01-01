"""V8 durable scheduled work and real productivity tool acceptance."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import agent_engine, feedback, productivity, schedules, tasks
from app.worker import TaskWorker
from app.tool_registry import execute


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'v8.db'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    with TestClient(app) as test_client:
        yield test_client


def test_one_time_schedule_queues_once_and_persists(client):
    due = datetime.now(timezone.utc) - timedelta(minutes=1)
    response = client.post('/scheduled-tasks', json={'goal':'Summarize my project', 'kind':'general', 'due_at':due.isoformat()})
    assert response.status_code == 201
    schedule = response.json()
    created = schedules.enqueue_due()
    assert len(created) == 1
    assert schedules.enqueue_due() == []
    assert schedules.get(schedule['id'])['status'] == 'finished'
    queued = tasks.get_task(created[0])
    assert queued['goal'] == 'Summarize my project'
    assert queued['status'] == 'pending'
    assert any(item['kind'] == 'queued' for item in queued['events'])


def test_recurring_schedule_skips_missed_occurrences_and_pauses(client):
    now = datetime.now(timezone.utc)
    created = client.post('/scheduled-tasks', json={'goal':'Prepare a morning summary', 'due_at':(now - timedelta(days=4)).isoformat(), 'repeat_rule':'daily'}).json()
    assert client.post(f"/scheduled-tasks/{created['id']}/pause").json()['status'] == 'paused'
    assert schedules.enqueue_due(now) == []
    assert client.post(f"/scheduled-tasks/{created['id']}/resume").json()['status'] == 'active'
    assert len(schedules.enqueue_due(now)) == 1
    assert schedules.enqueue_due(now) == []
    next_due = datetime.fromisoformat(schedules.get(created['id'])['due_at'])
    assert now < next_due <= now + timedelta(days=1)
    assert len(client.get('/scheduled-tasks').json()) == 1


def test_schedule_validation_and_delete(client):
    assert client.post('/scheduled-tasks', json={'goal':'Run', 'due_at':'2026-01-01T10:00:00'}).status_code == 422
    due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.post('/scheduled-tasks', json={'goal':'Run task', 'kind':'coding', 'due_at':due}).status_code == 422
    created = client.post('/scheduled-tasks', json={'goal':'Run task', 'due_at':due}).json()
    assert client.delete(f"/scheduled-tasks/{created['id']}").status_code == 204
    assert client.get('/scheduled-tasks').json() == []


def test_agent_productivity_writes_are_real_and_idempotent(client):
    ctx = {'task_id':tasks.create_task('Plan my day', 'general')['id'], 'kind':'general', 'project_id':None}
    due = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()

    async def workflow():
        args = {'title':'Review Cado', 'notes':'Check the scheduler', 'priority':2, 'due_at':due}
        first = await execute('create_personal_task', args, ctx)
        second = await execute('create_personal_task', args, ctx)
        assert first['id'] == second['id']
        reminder = {'title':'Review Cado', 'description':'Start the review', 'due_at':due, 'repeat_rule':'none'}
        first_reminder = await execute('schedule_reminder', reminder, ctx)
        second_reminder = await execute('schedule_reminder', reminder, ctx)
        assert first_reminder['id'] == second_reminder['id']
        assert len((await execute('list_personal_tasks', {}, ctx))['tasks']) == 1
        assert len((await execute('list_reminders', {}, ctx))['reminders']) == 1

    asyncio.run(workflow())
    assert len(productivity.list_personal_tasks()) == 1
    assert len(productivity.list_reminders()) == 1


def test_explicit_feedback_is_saved_and_retrieved_for_related_goals(client):
    task = tasks.create_task('Plan my study week', 'general')
    response = client.post(f"/tasks/{task['id']}/feedback", json={'helpful':False, 'correction':'Leave more time for projects.'})
    assert response.status_code == 201
    detail = client.get(f"/tasks/{task['id']}").json()
    assert detail['feedback'][0]['correction'] == 'Leave more time for projects.'
    assert feedback.recent_relevant('Plan my next study week')[0]['helpful'] is False
    assert feedback.recent_relevant('Fix a Python parser') == []


def test_queue_setting_holds_due_schedules_while_backend_runs(client):
    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    scheduled = client.post('/scheduled-tasks', json={'goal':'Prepare a report', 'due_at':due}).json()
    productivity.save_settings(productivity.SettingsInput(agent_queue_enabled=False))

    async def check():
        worker = TaskWorker()
        worker.start()
        await asyncio.sleep(0.6)
        await worker.stop()

    asyncio.run(check())
    assert schedules.get(scheduled['id'])['status'] == 'active'
    assert tasks.list_tasks() == []


def test_productivity_completion_checks_saved_artifact(client):
    task = tasks.create_task('Create a real local task', 'general')
    saved = productivity.create_personal_task(productivity.PersonalTaskInput(title='Read notes'))
    tasks.event(task['id'], 'tool_result', 'Created personal task', {'tool':'create_personal_task', 'result':saved})
    assert agent_engine.verify_completion(tasks.get_task(task['id']))[0]
    productivity.delete_personal_task(saved['id'])
    valid, reason = agent_engine.verify_completion(tasks.get_task(task['id']))
    assert not valid and 'no longer saved' in reason


def test_running_worker_enqueues_due_schedule(client, monkeypatch):
    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    scheduled = client.post('/scheduled-tasks', json={'goal':'Run a local scheduled task', 'due_at':due}).json()
    productivity.save_settings(productivity.SettingsInput(agent_queue_enabled=True))

    async def fake_agent(task_id, _action=None, _token=None):
        tasks.set_status(task_id, 'completed', result='Test worker observed task')

    monkeypatch.setattr(agent_engine, 'run_task', fake_agent)

    async def check():
        worker = TaskWorker()
        worker.start()
        try:
            for _ in range(20):
                await asyncio.sleep(0.1)
                if tasks.list_tasks() and tasks.list_tasks()[0]['status'] == 'completed':
                    break
        finally:
            await worker.stop()

    asyncio.run(check())
    assert schedules.get(scheduled['id'])['status'] == 'finished'
    assert tasks.list_tasks()[0]['status'] == 'completed'

"""Personal planning, reminders, notifications, and settings HTTP API."""
import os
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ValidationError
from . import productivity, tasks, projects, workspace
from .config import api_key, APP_VERSION
from .provider_health import configured_status

router = APIRouter(tags=['personal'])


class DoneRequest(BaseModel):
    done: bool


@router.get('/personal-tasks')
def list_personal_tasks() -> list[dict]:
    return productivity.list_personal_tasks()


@router.post('/personal-tasks', status_code=201)
def create_personal_task(data: productivity.PersonalTaskInput) -> dict:
    return productivity.create_personal_task(data)


@router.put('/personal-tasks/{identifier}')
def update_personal_task(identifier: str, data: productivity.PersonalTaskInput) -> dict:
    result = productivity.update_personal_task(identifier, data)
    if not result:
        raise HTTPException(404, 'Personal task not found')
    return result


@router.post('/personal-tasks/{identifier}/done')
def set_personal_task_done(identifier: str, data: DoneRequest) -> dict:
    result = productivity.set_personal_task_done(identifier, data.done)
    if not result:
        raise HTTPException(404, 'Personal task not found')
    return result


@router.delete('/personal-tasks/{identifier}', status_code=204)
def delete_personal_task(identifier: str) -> None:
    if not productivity.delete_personal_task(identifier):
        raise HTTPException(404, 'Personal task not found')


@router.get('/reminders')
def list_reminders() -> list[dict]:
    return productivity.list_reminders()


@router.post('/reminders', status_code=201)
def create_reminder(data: productivity.ReminderInput) -> dict:
    return productivity.create_reminder(data)


@router.put('/reminders/{identifier}')
def update_reminder(identifier: str, data: productivity.ReminderInput) -> dict:
    result = productivity.update_reminder(identifier, data)
    if not result:
        raise HTTPException(404, 'Reminder not found')
    return result


@router.post('/reminders/{identifier}/snooze')
def snooze_reminder(identifier: str, data: productivity.SnoozeInput) -> dict:
    result = productivity.snooze_reminder(identifier, data.minutes)
    if not result:
        raise HTTPException(404, 'Reminder not found')
    return result


@router.post('/reminders/{identifier}/complete')
def complete_reminder(identifier: str) -> dict:
    result = productivity.complete_reminder(identifier)
    if not result:
        raise HTTPException(404, 'Reminder not found')
    return result


@router.delete('/reminders/{identifier}', status_code=204)
def delete_reminder(identifier: str) -> None:
    if not productivity.delete_reminder(identifier):
        raise HTTPException(404, 'Reminder not found')


@router.get('/notifications')
def list_notifications(after_id: int = 0) -> list[dict]:
    return productivity.list_notifications(max(0, after_id))


@router.get('/notifications/desktop')
def desktop_notifications() -> list[dict]:
    settings = productivity.get_settings()
    return [{**item, 'deliver': productivity.desktop_delivery(item['kind'], settings)} for item in productivity.list_notifications()]


@router.post('/notifications/test')
def test_notification():
    from .db import connection
    with connection() as db:
        db.execute('INSERT INTO notifications(kind, title, body) VALUES (?, ?, ?)', ('test', 'Hello from Cado', 'Your notification test reached the local inbox.'))
    return {'desktop_enabled': productivity.desktop_delivery('test', productivity.get_settings())}


@router.post('/notifications/{identifier}/seen')
def seen_notification(identifier: int) -> dict:
    if not productivity.mark_notification_seen(identifier):
        raise HTTPException(404, 'Notification not found')
    return {'seen': True}


@router.get('/settings')
def get_settings() -> dict:
    providers = configured_status()
    groq = providers['groq']
    return {**productivity.get_settings(), 'model': groq.get('model'), 'groq_configured': bool(api_key()),
            'groq_status': groq,
            'tavily_status': providers['tavily'], 'searxng_status': providers['searxng'],
            'workspace': str(workspace.workspace_root()), 'projects_root': str(projects.allowed_root())}


@router.put('/settings')
async def put_settings(request: Request) -> dict:
    try:
        data = productivity.SettingsInput.model_validate(await request.json())
        if any(isinstance(value, str) and workspace.redact_secrets(value) != value for value in data.model_dump().values()):
            raise ValueError()
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Invalid preferences. Check the fields and keep credentials in provider setup.') from None
    if data.default_project_id and not projects.get_project(data.default_project_id):
        raise HTTPException(422, 'Choose a registered default project.')
    if bool(data.quiet_start) != bool(data.quiet_end):
        raise HTTPException(422, 'Set both quiet-hour times or clear both.')
    productivity.save_settings(data)
    return get_settings()


@router.get('/overview')
def overview() -> dict:
    agent_tasks = tasks.list_tasks()
    return {'personal_tasks': productivity.list_personal_tasks()[:10],
            'reminders': productivity.list_reminders()[:10],
            'active_agent_tasks': [item for item in agent_tasks if item['status'] in ('pending', 'planning', 'running', 'awaiting_approval', 'awaiting_input', 'paused')][:10],
            'recent_agent_tasks': [item for item in agent_tasks if item['status'] in ('completed','failed','cancelled')][:5],
            'pending_approvals': sum(1 for item in agent_tasks if item['status'] == 'awaiting_approval'),
            'recent_documents': workspace.list_documents()[:5],
            'projects': projects.list_projects()[:5],
            'notifications': productivity.list_notifications()[:10]}


@router.get('/diagnostics')
def diagnostics():
    from .db import connection
    with connection() as db:
        version = db.execute('SELECT version FROM schema_version').fetchone()[0]
        counts = dict(db.execute('SELECT status, COUNT(*) FROM agent_tasks GROUP BY status').fetchall())
    return {'backend': 'connected', 'database': 'available', 'schema_version': version,
            'app_version': APP_VERSION, 'providers': configured_status(), 'task_counts': counts,
            'desktop': os.getenv('CADO_DESKTOP_MODE') == '1',
            'queue_enabled': productivity.get_settings()['agent_queue_enabled']}

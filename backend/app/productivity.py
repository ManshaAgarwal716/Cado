"""Local personal tasks, reminders, notifications, and safe app preferences."""
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, field_validator
from .db import connection


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


class PersonalTaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default='', max_length=2000)
    priority: int = Field(default=2, ge=1, le=3)
    due_at: datetime | None = None

    @field_validator('title')
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Title cannot be blank')
        return value

    @field_validator('due_at')
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value and value.tzinfo is None:
            raise ValueError('Due date needs a timezone')
        return value


class ReminderInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=2000)
    due_at: datetime
    repeat_rule: Literal['none', 'daily', 'weekly'] = 'none'

    @field_validator('title')
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Title cannot be blank')
        return value

    @field_validator('due_at')
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError('Reminder time needs a timezone')
        return value


class SnoozeInput(BaseModel):
    minutes: int = Field(default=10, ge=1, le=1440)


def create_personal_task(data: PersonalTaskInput, agent_action_key: str | None = None) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO personal_tasks(id, title, notes, priority, due_at, agent_action_key) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(agent_action_key) DO NOTHING',
                   (identifier, data.title, data.notes, data.priority, _utc(data.due_at), agent_action_key))
        if agent_action_key:
            identifier = db.execute('SELECT id FROM personal_tasks WHERE agent_action_key = ?', (agent_action_key,)).fetchone()['id']
    return get_personal_task(identifier)


def get_personal_task(identifier: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM personal_tasks WHERE id = ?', (identifier,)).fetchone()
    return dict(row) if row else None


def list_personal_tasks() -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM personal_tasks ORDER BY completed_at IS NOT NULL, priority DESC, due_at IS NULL, due_at, created_at DESC LIMIT 300')]


def update_personal_task(identifier: str, data: PersonalTaskInput) -> dict | None:
    with connection() as db:
        changed = db.execute("""UPDATE personal_tasks SET title = ?, notes = ?, priority = ?, due_at = ?,
                     updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""",
                     (data.title, data.notes, data.priority, _utc(data.due_at), identifier)).rowcount
    return get_personal_task(identifier) if changed else None


def set_personal_task_done(identifier: str, done: bool) -> dict | None:
    with connection() as db:
        changed = db.execute("""UPDATE personal_tasks SET completed_at = CASE WHEN ? THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE NULL END,
                     updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""", (done, identifier)).rowcount
    return get_personal_task(identifier) if changed else None


def delete_personal_task(identifier: str) -> bool:
    with connection() as db:
        return bool(db.execute('DELETE FROM personal_tasks WHERE id = ?', (identifier,)).rowcount)


def create_reminder(data: ReminderInput, agent_action_key: str | None = None) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO reminders(id, title, description, due_at, repeat_rule, agent_action_key) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(agent_action_key) DO NOTHING',
                   (identifier, data.title.strip(), data.description, _utc(data.due_at), data.repeat_rule, agent_action_key))
        if agent_action_key:
            identifier = db.execute('SELECT id FROM reminders WHERE agent_action_key = ?', (agent_action_key,)).fetchone()['id']
    return get_reminder(identifier)


def get_reminder(identifier: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM reminders WHERE id = ?', (identifier,)).fetchone()
    return dict(row) if row else None


def list_reminders() -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM reminders ORDER BY status, due_at LIMIT 300')]


def update_reminder(identifier: str, data: ReminderInput) -> dict | None:
    with connection() as db:
        changed = db.execute("UPDATE reminders SET title = ?, description = ?, due_at = ?, repeat_rule = ?, status = 'pending' WHERE id = ?",
                             (data.title.strip(), data.description, _utc(data.due_at), data.repeat_rule, identifier)).rowcount
    return get_reminder(identifier) if changed else None


def snooze_reminder(identifier: str, minutes: int) -> dict | None:
    with connection() as db:
        due = _utc(datetime.now(timezone.utc) + timedelta(minutes=minutes))
        changed = db.execute("UPDATE reminders SET due_at = ?, status = 'pending' WHERE id = ?", (due, identifier)).rowcount
    return get_reminder(identifier) if changed else None


def complete_reminder(identifier: str) -> dict | None:
    with connection() as db:
        changed = db.execute("UPDATE reminders SET status = 'completed' WHERE id = ?", (identifier,)).rowcount
    return get_reminder(identifier) if changed else None


def delete_reminder(identifier: str) -> bool:
    with connection() as db:
        return bool(db.execute('DELETE FROM reminders WHERE id = ?', (identifier,)).rowcount)


def fire_due_reminders() -> list[str]:
    now = datetime.now(timezone.utc)
    fired = []
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? ORDER BY due_at LIMIT 50", (_utc(now),)).fetchall()
        for row in rows:
            db.execute('INSERT INTO notifications(kind, title, body, reminder_id) VALUES (?, ?, ?, ?)',
                       ('reminder', row['title'], row['description'], row['id']))
            if row['repeat_rule'] == 'none':
                db.execute("UPDATE reminders SET status = 'fired', last_fired_at = ? WHERE id = ?", (_utc(now), row['id']))
            else:
                due = datetime.fromisoformat(row['due_at'])
                interval = timedelta(days=1 if row['repeat_rule'] == 'daily' else 7)
                due += interval * ((now - due) // interval + 1)
                db.execute('UPDATE reminders SET due_at = ?, last_fired_at = ? WHERE id = ?', (_utc(due), _utc(now), row['id']))
            fired.append(row['id'])
    return fired


def list_notifications(after_id: int = 0) -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM notifications WHERE id > ? ORDER BY id DESC LIMIT 100', (after_id,))]


def mark_notification_seen(identifier: int) -> bool:
    with connection() as db:
        return bool(db.execute("UPDATE notifications SET seen_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (identifier,)).rowcount)


DEFAULT_SETTINGS = {'notifications_enabled': True, 'quiet_mode': False, 'voice_auto_speak': False,
                    'voice_input_enabled': True, 'voice_output_enabled': True, 'voice_hands_free': False, 'voice_rate': 1.0, 'voice_name': '', 'companion_visible': True,
                    'task_concurrency': max(1, min(4, int(os.getenv('CADO_MAX_CONCURRENT_TASKS', '2')))),
                    'agent_queue_enabled': True, 'memory_suggestions': True,
                    'notify_completion': True, 'notify_approval': True, 'notify_errors': True,
                    'daily_summary': False, 'summary_time': '08:00', 'quiet_start': '', 'quiet_end': '',
                    'default_project_id': None, 'default_priority': 2, 'proactivity_mode': 'proactive'}


class SettingsInput(BaseModel):
    agent_queue_enabled: bool = True
    notifications_enabled: bool = True
    quiet_mode: bool = False
    voice_input_enabled: bool = True
    voice_output_enabled: bool = True
    voice_hands_free: bool = False
    voice_auto_speak: bool = False
    voice_rate: float = Field(default=1.0, ge=0.6, le=1.5)
    voice_name: str = Field(default='', max_length=100)
    companion_visible: bool = True
    task_concurrency: int = Field(default=2, ge=1, le=4)
    ai_provider: Literal['groq'] | None = None
    groq_model: str = Field(default='', pattern=r'^[a-zA-Z0-9._/-]{0,100}$')
    groq_fallback_model: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9._/-]{0,100}$')
    groq_daily_requests: int | None = Field(default=None, ge=1, le=100_000)
    groq_daily_tokens: int | None = Field(default=None, ge=1000, le=100_000_000)
    memory_suggestions: bool = True
    notify_completion: bool = True
    notify_approval: bool = True
    notify_errors: bool = True
    daily_summary: bool = False
    summary_time: str = Field(default='08:00', pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    quiet_start: str = Field(default='', pattern=r'^$|^([01]\d|2[0-3]):[0-5]\d$')
    quiet_end: str = Field(default='', pattern=r'^$|^([01]\d|2[0-3]):[0-5]\d$')
    default_project_id: str | None = Field(default=None, max_length=100)
    default_priority: int = Field(default=2, ge=1, le=3)
    proactivity_mode: Literal['quiet', 'assistant', 'proactive'] = 'proactive'

    @field_validator('groq_model', 'groq_fallback_model')
    @classmethod
    def model_id(cls, value: str | None) -> str | None:
        if value and (value.startswith(('gsk_', 'sk-')) or value == os.getenv('GROQ_API_KEY')):
            raise ValueError('Enter a model ID, such as openai/gpt-oss-120b')
        return value


def get_settings() -> dict:
    with connection() as db:
        rows = db.execute("SELECT key, value FROM app_settings WHERE key NOT LIKE 'internal:%'").fetchall()
    return {**DEFAULT_SETTINGS, **{row['key']: json.loads(row['value']) for row in rows}}


def save_settings(data: SettingsInput) -> dict:
    with connection() as db:
        for key, value in data.model_dump().items():
            db.execute('INSERT INTO app_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                       (key, json.dumps(value)))
    return get_settings()


def desktop_delivery(kind: str, settings: dict, now: datetime | None = None) -> bool:
    if not settings['notifications_enabled'] or settings['quiet_mode']:
        return False
    if kind == 'test':
        return True
    local_time = (now or datetime.now()).strftime('%H:%M')
    start, end = settings['quiet_start'], settings['quiet_end']
    if start and end and start != end:
        if (start <= local_time < end if start < end else local_time >= start or local_time < end):
            return False
    flag = {'completed': 'notify_completion', 'awaiting_approval': 'notify_approval', 'awaiting_input': 'notify_approval', 'failed': 'notify_errors'}.get(kind)
    return not flag or settings[flag]


def fire_daily_summary(now: datetime | None = None) -> bool:
    local = now or datetime.now().astimezone()
    settings = get_settings()
    if not settings['daily_summary'] or settings['proactivity_mode'] == 'quiet' or local.strftime('%H:%M') < settings['summary_time']:
        return False
    day = local.date().isoformat()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        key = 'internal:last_summary_day'
        row = db.execute('SELECT value FROM app_settings WHERE key = ?', (key,)).fetchone()
        if row and json.loads(row['value']) == day:
            return False
        priorities = db.execute('SELECT title FROM personal_tasks WHERE completed_at IS NULL ORDER BY priority DESC, due_at IS NULL, due_at LIMIT 3').fetchall()
        approvals = db.execute("SELECT count(*) FROM agent_tasks WHERE status IN ('awaiting_approval','awaiting_input')").fetchone()[0]
        completed = db.execute("SELECT count(*) FROM agent_tasks WHERE status = 'completed' AND date(completed_at, 'localtime') = ?", (day,)).fetchone()[0]
        body = '\n'.join(f'• {item["title"]}' for item in priorities) or 'No open personal priorities.'
        if approvals:
            body += f'\n{approvals} agent task(s) need your input or approval.'
        if completed:
            body += f'\n{completed} agent task(s) completed today.'
        from .workspace import redact_secrets
        db.execute('INSERT INTO notifications(kind, title, body) VALUES (?, ?, ?)', ('summary', 'Your Cado daily plan', redact_secrets(body)))
        db.execute('INSERT INTO app_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value', (key, json.dumps(day)))
    return True

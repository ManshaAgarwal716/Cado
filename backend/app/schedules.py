"""Persistent scheduled agent jobs; runs only while a Cado backend worker is alive."""
from datetime import datetime, timedelta, timezone
import json
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, field_validator

from .db import connection
from .workspace import redact_secrets


class ScheduleInput(BaseModel):
    goal: str = Field(min_length=3, max_length=4000)
    kind: Literal['general', 'research', 'browser'] = 'general'
    due_at: datetime
    repeat_rule: Literal['none', 'daily', 'weekly'] = 'none'
    priority: int = Field(default=2, ge=1, le=3)

    @field_validator('due_at')
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError('Schedule time needs a timezone')
        return value


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def create(data: ScheduleInput) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO scheduled_agent_tasks(id,goal,kind,priority,due_at,repeat_rule,status) VALUES (?,?,?,?,?,?,?)',
                   (identifier, redact_secrets(data.goal.strip()), data.kind, data.priority, _utc(data.due_at), data.repeat_rule, 'active'))
    return get(identifier)


def get(identifier: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM scheduled_agent_tasks WHERE id = ?', (identifier,)).fetchone()
    return dict(row) if row else None


def list_all() -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM scheduled_agent_tasks ORDER BY status, due_at LIMIT 300')]


def history(identifier: str) -> list[dict]:
    from .tasks import _task
    with connection() as db:
        rows = db.execute('SELECT * FROM agent_tasks WHERE idempotency_key LIKE ? ORDER BY created_at DESC LIMIT 100', (f'schedule:{identifier}:%',)).fetchall()
    return [_task(row) for row in rows]


def set_paused(identifier: str, paused: bool) -> dict | None:
    with connection() as db:
        db.execute("UPDATE scheduled_agent_tasks SET status = ? WHERE id = ? AND status IN ('active','paused')",
                   ('paused' if paused else 'active', identifier))
    return get(identifier)


def delete(identifier: str) -> bool:
    with connection() as db:
        return bool(db.execute('DELETE FROM scheduled_agent_tasks WHERE id = ?', (identifier,)).rowcount)


def enqueue_due(now: datetime | None = None) -> list[str]:
    """Atomically queue at most one occurrence per due schedule, skipping missed repeats."""
    current = now or datetime.now(timezone.utc)
    queued = []
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("SELECT * FROM scheduled_agent_tasks WHERE status = 'active' AND due_at <= ? ORDER BY due_at LIMIT 30", (_utc(current),)).fetchall()
        for row in rows:
            identifier = str(uuid4())
            occurrence = row['due_at']
            key = f"schedule:{row['id']}:{occurrence}"
            scope = {'claim_evidence': True} if row['kind'] == 'research' else {}
            db.execute('INSERT INTO agent_tasks(id,kind,goal,status,priority,idempotency_key,scope) VALUES (?,?,?,?,?,?,?) ON CONFLICT(idempotency_key) DO NOTHING',
                       (identifier, row['kind'], redact_secrets(row['goal']), 'pending', row['priority'], key, json.dumps(scope)))
            created = db.execute('SELECT id FROM agent_tasks WHERE idempotency_key = ?', (key,)).fetchone()['id']
            if created == identifier:
                db.execute("INSERT INTO task_events(task_id,kind,summary,detail) VALUES (?,?,?,?)", (identifier, 'created', 'Scheduled task created', '{}'))
                db.execute("INSERT INTO task_events(task_id,kind,summary,detail) VALUES (?,?,?,?)", (identifier, 'queued', 'Queued by scheduler', '{}'))
                queued.append(identifier)
            if row['repeat_rule'] == 'none':
                db.execute("UPDATE scheduled_agent_tasks SET status = 'finished',last_task_id = ?,last_enqueued_at = ? WHERE id = ?",
                           (created, _utc(current), row['id']))
            else:
                interval = timedelta(days=1 if row['repeat_rule'] == 'daily' else 7)
                next_due = datetime.fromisoformat(occurrence)
                next_due += interval * ((current - next_due) // interval + 1)
                db.execute('UPDATE scheduled_agent_tasks SET due_at = ?,last_task_id = ?,last_enqueued_at = ? WHERE id = ?',
                           (_utc(next_due), created, _utc(current), row['id']))
    return queued

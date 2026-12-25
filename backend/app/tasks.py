"""Persisted task state, events, approvals, and restart recovery."""
import json
from uuid import uuid4
from .db import connection

STATUSES = {'pending', 'planning', 'running', 'awaiting_approval', 'paused', 'completed', 'failed', 'cancelled'}


def _task(row) -> dict:
    item = dict(row)
    item['plan'] = json.loads(item['plan'])
    return item


def create_task(goal: str, kind: str, project_id: str | None = None) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO agent_tasks(id, kind, goal, status, project_id) VALUES (?, ?, ?, ?, ?)',
                   (identifier, kind, goal, 'pending', project_id))
    event(identifier, 'created', 'Task created')
    return get_task(identifier)


def list_tasks(kind: str = '') -> list[dict]:
    with connection() as db:
        if kind:
            rows = db.execute('SELECT * FROM agent_tasks WHERE kind = ? ORDER BY created_at DESC LIMIT 100', (kind,)).fetchall()
        else:
            rows = db.execute('SELECT * FROM agent_tasks ORDER BY created_at DESC LIMIT 100').fetchall()
    return [_task(row) for row in rows]


def get_task(task_id: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()
        if not row:
            return None
        events = [dict(item) for item in db.execute('SELECT * FROM task_events WHERE task_id = ? ORDER BY id', (task_id,))]
        approvals = [dict(item) for item in db.execute('SELECT * FROM approvals WHERE task_id = ? ORDER BY created_at', (task_id,))]
    task = _task(row)
    for item in events:
        item['detail'] = json.loads(item['detail'])
    for item in approvals:
        item['arguments'] = json.loads(item['arguments'])
    task['events'] = events
    task['approvals'] = approvals
    return task


def event(task_id: str, kind: str, summary: str, detail: dict | None = None) -> None:
    with connection() as db:
        db.execute('INSERT INTO task_events(task_id, kind, summary, detail) VALUES (?, ?, ?, ?)',
                   (task_id, kind, summary[:300], json.dumps(detail or {})[:30_000]))


def set_status(task_id: str, status: str, *, step: str | None = None, result: str | None = None,
               error: str | None = None, plan: list | None = None) -> bool:
    if status not in STATUSES:
        raise ValueError('Invalid task status')
    fields = ["status = ?", "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')"]
    values: list = [status]
    for name, value in [('current_step', step), ('result', result), ('error', error)]:
        if value is not None:
            fields.append(f'{name} = ?')
            values.append(value)
    if plan is not None:
        fields.append('plan = ?')
        values.append(json.dumps(plan))
    if status in ('completed', 'failed', 'cancelled'):
        fields.append("completed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')")
    values.append(task_id)
    with connection() as db:
        changed = db.execute(f"UPDATE agent_tasks SET {', '.join(fields)} WHERE id = ?", values).rowcount
    return bool(changed)


def increment_calls(task_id: str) -> int:
    with connection() as db:
        db.execute('UPDATE agent_tasks SET tool_calls = tool_calls + 1 WHERE id = ?', (task_id,))
        return db.execute('SELECT tool_calls FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()[0]


def request_approval(task_id: str, tool_name: str, arguments: dict) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO approvals(id, task_id, tool_name, arguments) VALUES (?, ?, ?, ?)',
                   (identifier, task_id, tool_name, json.dumps(arguments)))
    set_status(task_id, 'awaiting_approval', step=f'Approval required: {tool_name}')
    event(task_id, 'approval_requested', f'Waiting for approval to run {tool_name}', {'approval_id': identifier})
    return get_approval(identifier)


def get_approval(approval_id: str) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM approvals WHERE id = ?', (approval_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item['arguments'] = json.loads(item['arguments'])
    return item


def decide_approval(approval_id: str, approve: bool) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT * FROM approvals WHERE id = ? AND status = ?', (approval_id, 'pending')).fetchone()
        if not row:
            return None
        db.execute("UPDATE approvals SET status = ?, decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                   ('approved' if approve else 'rejected', approval_id))
    return get_approval(approval_id)


def recover_interrupted() -> None:
    with connection() as db:
        rows = db.execute("SELECT id FROM agent_tasks WHERE status IN ('running', 'planning')").fetchall()
        for row in rows:
            db.execute("UPDATE agent_tasks SET status = 'paused', current_step = 'Interrupted by restart' WHERE id = ?", (row['id'],))

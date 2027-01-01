"""Persisted task state, events, approvals, and restart recovery."""
import json
import time
from .workspace import redact_configured_secrets, redact_secrets
from uuid import uuid4
from .db import connection

STATUSES = {'pending', 'planning', 'running', 'awaiting_approval', 'awaiting_input', 'paused', 'completed', 'failed', 'cancelled'}
RESTART_SAFE_TOOLS = {'calculate', 'current_time', 'task_status', 'list_workspace', 'read_workspace_file',
                      'save_document', 'save_research_report', 'search_local_research', 'search_web', 'fetch_page',
                      'inspect_project', 'read_project_file', 'git_status', 'git_diff', 'list_personal_tasks', 'list_reminders'}


def _event_detail(value: str) -> dict:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return {'unavailable': 'Legacy event was truncated before it was saved'}


def _task(row) -> dict:
    item = dict(row)
    item['plan'] = json.loads(item['plan'])
    item['scope'] = json.loads(item['scope'])
    return item


def create_task(goal: str, kind: str, project_id: str | None = None, priority: int = 2,
                idempotency_key: str | None = None, scope: dict | None = None) -> dict:
    if priority not in (1, 2, 3):
        raise ValueError('Priority must be 1–3')
    identifier = str(uuid4())
    with connection() as db:
        db.execute('INSERT INTO agent_tasks(id, kind, goal, status, project_id, priority, idempotency_key, scope) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(idempotency_key) DO NOTHING',
                   (identifier, kind, redact_secrets(goal), 'pending', project_id, priority, idempotency_key, json.dumps(scope or {})))
        if idempotency_key:
            row = db.execute('SELECT id FROM agent_tasks WHERE idempotency_key = ?', (idempotency_key,)).fetchone()
            if row['id'] != identifier:
                return get_task(row['id'])
    event(identifier, 'created', 'Task created')
    event(identifier, 'queued', 'Queued for backend execution')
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
        item['detail'] = _event_detail(item['detail'])
    for item in approvals:
        item['arguments'] = json.loads(item['arguments'])
    task['events'] = events
    task['approvals'] = approvals
    return task


def event(task_id: str, kind: str, summary: str, detail: dict | None = None) -> None:
    def clean(value):
        if isinstance(value, str):
            return redact_secrets(value)
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    # Truncating serialized JSON leaves rows unreadable after restart.
    payload = json.dumps(clean(detail or {}), ensure_ascii=False)
    if len(payload) > 90_000:
        original = clean(detail or {})
        shortened = {'tool': original.get('tool'), 'truncated': True, 'preview': payload[:22_000]}
        if original.get('tool') == 'read_workspace_file' and isinstance(original.get('result'), dict):
            shortened['result'] = {name: original['result'].get(name) for name in ('path', 'sha256')}
            shortened['action_key'] = original.get('action_key')
        payload = json.dumps(shortened, ensure_ascii=False)
    with connection() as db:
        db.execute('INSERT INTO task_events(task_id, kind, summary, detail) VALUES (?, ?, ?, ?)',
                   (task_id, kind, redact_secrets(summary)[:300], payload))


def events_since(task_id: str, after_id: int = 0) -> list[dict]:
    with connection() as db:
        rows = db.execute('SELECT * FROM task_events WHERE task_id = ? AND id > ? ORDER BY id LIMIT 100',
                          (task_id, after_id)).fetchall()
    items = [dict(row) for row in rows]
    for item in items:
        item['detail'] = _event_detail(item['detail'])
    return items


def set_status(task_id: str, status: str, *, step: str | None = None, result: str | None = None,
               error: str | None = None, plan: list | None = None,
               expected_run_token: str | None = None, recheck_local_budget: bool = False) -> bool:
    if status not in STATUSES:
        raise ValueError('Invalid task status')
    fields = ["status = ?", "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')"]
    values: list = [status]
    for name, value in [('current_step', step), ('result', result), ('error', error)]:
        if value is not None:
            fields.append(f'{name} = ?')
            values.append(redact_secrets(value))
    if plan is not None:
        fields.append('plan = ?')
        values.append(json.dumps([redact_secrets(step) for step in plan]))
    if status in ('completed', 'failed', 'cancelled'):
        fields.append("completed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')")
    if status in ('completed', 'failed', 'cancelled') or recheck_local_budget:
        fields.append('provider_resume_at = NULL')
    if status in ('completed', 'failed', 'cancelled', 'paused', 'awaiting_approval', 'awaiting_input'):
        fields.append('run_token = NULL')
    values.append(task_id)
    guard = ''
    if expected_run_token is not None:
        guard = " AND status = 'running' AND run_token = ?"
        values.append(expected_run_token)
    with connection() as db:
        previous = db.execute('SELECT status, kind, goal FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()
        changed = db.execute(f"UPDATE agent_tasks SET {', '.join(fields)} WHERE id = ?{guard}", values).rowcount
        if changed and previous and previous['status'] != status and status in ('completed', 'failed', 'awaiting_approval'):
            title = ('Report ready' if previous['kind'] == 'research' else 'Cado task completed') if status == 'completed' else ('Cado needs approval' if status == 'awaiting_approval' else 'Cado task failed')
            db.execute('INSERT INTO notifications(kind, title, body, task_id) VALUES (?, ?, ?, ?)',
                       (status, title, previous['goal'][:200], task_id))
    return bool(changed)


def increment_calls(task_id: str) -> int:
    with connection() as db:
        db.execute('UPDATE agent_tasks SET tool_calls = tool_calls + 1 WHERE id = ?', (task_id,))
        return db.execute('SELECT tool_calls FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()[0]


def request_approval(task_id: str, tool_name: str, arguments: dict) -> dict:
    identifier = str(uuid4())
    payload = json.dumps(arguments)
    if redact_configured_secrets(payload) != payload:
        raise ValueError('Tool arguments contain a configured credential.')
    with connection() as db:
        db.execute('INSERT INTO approvals(id, task_id, tool_name, arguments) VALUES (?, ?, ?, ?)',
                   (identifier, task_id, tool_name, payload))
    set_status(task_id, 'awaiting_approval', step=f'Approval required: {tool_name}')
    event(task_id, 'approval_requested', f'Waiting for approval to run {tool_name}', {'approval_id': identifier})
    return get_approval(identifier)


def request_clarification(task_id: str, token: str | None, question: str, recommended: str) -> bool:
    question, recommended = redact_secrets(question), redact_secrets(recommended)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        count = db.execute("SELECT count(*) FROM task_events WHERE task_id = ? AND kind = 'clarification_requested'", (task_id,)).fetchone()[0]
        if count >= 2:
            raise ValueError('Clarification limit reached; report the remaining blocker.')
        changed = db.execute("""UPDATE agent_tasks SET status = 'awaiting_input', run_token = NULL,
            current_step = 'Waiting for your clarification', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE id = ? AND status = 'running' AND run_token IS ?""", (task_id, token)).rowcount
        if not changed:
            return False
        db.execute("INSERT INTO task_events(task_id, kind, summary, detail) VALUES (?, 'clarification_requested', ?, ?)",
                   (task_id, question[:300], json.dumps({'question': question, 'recommended': recommended})))
        db.execute("INSERT INTO notifications(kind,title,body,task_id) VALUES ('awaiting_input','Cado needs your input',?,?)", (question[:200], task_id))
    return True


def answer_clarification(task_id: str, event_id: int, answer: str) -> bool:
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute("SELECT id FROM task_events WHERE task_id = ? AND kind = 'clarification_requested' ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
        if not current or current['id'] != event_id:
            return False
        changed = db.execute("""UPDATE agent_tasks SET status = 'pending', current_step = 'Clarification received',
            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ? AND status = 'awaiting_input'""", (task_id,)).rowcount
        if not changed:
            return False
        db.execute("INSERT INTO task_events(task_id,kind,summary,detail) VALUES (?, 'clarification_answered', 'User answered clarification', ?)",
                   (task_id, json.dumps({'question_event_id': event_id, 'answer': redact_secrets(answer)})))
    return True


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
        changed = db.execute("""UPDATE approvals SET status = ?, decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE id = ? AND status = 'pending' AND julianday(created_at) > julianday('now', '-15 minutes')
            AND EXISTS (SELECT 1 FROM agent_tasks WHERE id = approvals.task_id AND status = 'awaiting_approval')""",
            ('approved' if approve else 'rejected', approval_id)).rowcount
        if not changed:
            return None
    return get_approval(approval_id)


def claim_next(exclude=()) -> tuple[str, str, dict | None] | None:
    """Atomically claim one queued task; approved actions are marked executing before dispatch."""
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("""SELECT id, plan FROM agent_tasks WHERE status = 'pending'
            AND (provider_resume_at IS NULL OR provider_resume_at <= ?)
            AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY priority DESC, created_at, id LIMIT 1""",
            (time.time(), json.dumps(list(exclude)))).fetchone()
        if not row:
            return None
        token = str(uuid4())
        status = 'planning' if row['plan'] == '[]' else 'running'
        db.execute("""UPDATE agent_tasks SET status = ?, run_token = ?, attempts = attempts + (provider_resume_at IS NULL),
                      provider_resume_at = NULL,
                      started_at = COALESCE(started_at, strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                      updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""",
                   (status, token, row['id']))
        approval = db.execute("SELECT * FROM approvals WHERE task_id = ? AND status = 'approved' ORDER BY created_at LIMIT 1", (row['id'],)).fetchone()
        action = None
        if approval:
            db.execute("UPDATE approvals SET status = 'executing' WHERE id = ?", (approval['id'],))
            action = dict(approval)
            action['arguments'] = json.loads(action['arguments'])
    return row['id'], token, action


def defer_provider(task_id: str, token: str | None, retry_at: float, message: str, provider: str = 'groq',
                   *, scheduled: bool = False, state: str = 'rate_limited', action: dict | None = None) -> bool:
    detail = {'retry_at': retry_at, 'provider': provider, 'scheduled': scheduled, 'state': state,
              'deferred_at': time.time()}
    if action is not None:
        encoded = json.dumps(action)
        if redact_secrets(encoded) == encoded:
            detail['action'] = action
    with connection() as db:
        changed = db.execute("""UPDATE agent_tasks SET status = 'pending', run_token = NULL,
            provider_resume_at = ?, current_step = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE id = ? AND run_token IS ? AND status IN ('running','planning')""",
            (retry_at, message, task_id, token)).rowcount
        if changed:
            db.execute("""INSERT INTO task_events(task_id,kind,summary,detail)
                VALUES (?, 'provider_deferred', ?, ?)""", (task_id, message, json.dumps(detail)))
        return bool(changed)


def consume_approval(task_id: str, approval_id: str, name: str, arguments: dict, token: str, *, replayable: bool) -> bool:
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("""SELECT * FROM approvals WHERE id = ? AND task_id = ? AND tool_name = ?
            AND status = 'executing' AND julianday(created_at) > julianday('now', '-15 minutes')
            AND EXISTS (SELECT 1 FROM agent_tasks WHERE id = ? AND status = 'running' AND run_token = ?)""",
            (approval_id, task_id, name, task_id, token)).fetchone()
        if not row or json.loads(row['arguments']) != arguments:
            return False
        if not replayable:
            previous = db.execute("""SELECT arguments FROM approvals WHERE task_id = ? AND tool_name = ?
                AND id != ? AND status IN ('dispatched','executed','uncertain')""", (task_id, name, approval_id))
            if any(json.loads(item['arguments']) == arguments for item in previous):
                return False
        db.execute("UPDATE approvals SET status = 'dispatched' WHERE id = ?", (approval_id,))
        return True


def mark_approval_executed(approval_id: str, success: bool) -> None:
    with connection() as db:
        db.execute("""UPDATE approvals SET status = CASE
                          WHEN ? THEN 'executed' WHEN status = 'dispatched' THEN 'uncertain' ELSE 'failed' END,
                          executed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
                      WHERE id = ? AND status IN ('executing','dispatched')""",
                   (success, approval_id))


def _recover_task(db, row, interrupted_approval: bool = False) -> None:
    task_id = row['id']
    scope = json.loads(row['scope'])
    latest = db.execute("""SELECT kind, detail FROM task_events WHERE task_id = ?
        AND kind IN ('tool_started', 'tool_result', 'tool_error') ORDER BY id DESC LIMIT 1""", (task_id,)).fetchone()
    uncertain = db.execute("""SELECT 1 FROM approvals WHERE task_id = ?
        AND status IN ('dispatched', 'uncertain', 'executing') LIMIT 1""", (task_id,)).fetchone()
    safe = (row['run_token'] and row['attempts'] < 4 and not uncertain and not interrupted_approval
            and not scope.get('mac_control') and not scope.get('file_organization')
            and (not latest or latest['kind'] != 'tool_started'
                 or _event_detail(latest['detail']).get('tool') in RESTART_SAFE_TOOLS))
    if safe:
        db.execute("""UPDATE agent_tasks SET status = 'pending', run_token = NULL,
            current_step = 'Recovering from saved checkpoint', error = '', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""", (task_id,))
        db.execute("INSERT INTO task_events(task_id,kind,summary) VALUES (?, 'auto_recovered', 'Restart recovered a safe checkpoint; continuing automatically')", (task_id,))
    else:
        db.execute("UPDATE agent_tasks SET status = 'paused', run_token = NULL, current_step = 'Interrupted action needs review before resuming' WHERE id = ?", (task_id,))
        db.execute("INSERT INTO notifications(kind,title,body,task_id) VALUES ('paused','Cado task paused','An interrupted action or repeated restart needs review before resuming.',?)", (task_id,))


def recover_running_task(task_id: str, token: str | None) -> None:
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM agent_tasks WHERE id = ? AND run_token IS ? AND status IN ('running','planning')", (task_id, token)).fetchone()
        if row:
            _recover_task(db, row)


def recover_interrupted() -> None:
    with connection() as db:
        executing = {row['task_id'] for row in db.execute("SELECT task_id FROM approvals WHERE status = 'executing'")}
        db.execute("UPDATE approvals SET status = 'uncertain' WHERE status = 'dispatched'")
        db.execute("UPDATE approvals SET status = 'expired' WHERE status IN ('executing','approved','pending') AND tool_name LIKE 'browser_%'")
        db.execute("UPDATE approvals SET status = 'expired' WHERE status = 'executing'")
        db.execute("""UPDATE agent_tasks SET status = 'paused', run_token = NULL,
            current_step = 'Browser approval expired on restart; review again'
            WHERE status IN ('awaiting_approval','pending') AND EXISTS (
                SELECT 1 FROM approvals WHERE task_id = agent_tasks.id AND status = 'expired'
                AND tool_name LIKE 'browser_%') AND NOT EXISTS (
                SELECT 1 FROM approvals WHERE task_id = agent_tasks.id AND status IN ('pending','approved'))""")
        rows = db.execute("SELECT * FROM agent_tasks WHERE status IN ('running', 'planning')").fetchall()
        for row in rows:
            _recover_task(db, row, row['id'] in executing)


def expire_approvals() -> None:
    with connection() as db:
        db.execute("""UPDATE approvals SET status = 'expired' WHERE status IN ('pending','approved')
            AND julianday(created_at) <= julianday('now', '-15 minutes')""")
        db.execute("""UPDATE agent_tasks SET status = 'paused', run_token = NULL,
            current_step = 'Approval expired; resume to request review again'
            WHERE status IN ('awaiting_approval', 'pending')
            AND EXISTS (SELECT 1 FROM approvals WHERE task_id = agent_tasks.id AND status = 'expired'
                AND decided_at IS NULL)
            AND NOT EXISTS (SELECT 1 FROM approvals WHERE task_id = agent_tasks.id AND status IN ('pending','approved'))""")
        db.execute("""UPDATE approvals SET decided_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE status = 'expired' AND decided_at IS NULL""")


def revoke_approvals(task_id: str) -> None:
    with connection() as db:
        db.execute("UPDATE approvals SET status = 'revoked' WHERE task_id = ? AND status IN ('pending','approved','executing')",
                   (task_id,))


def emergency_stop() -> list[str]:
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        ids = [row['id'] for row in db.execute("""SELECT id FROM agent_tasks WHERE status IN
            ('pending','planning','running','paused','awaiting_approval','awaiting_input')""")]
        db.execute("""INSERT INTO app_settings(key, value) VALUES ('agent_queue_enabled', 'false')
            ON CONFLICT(key) DO UPDATE SET value = excluded.value""")
        for task_id in ids:
            db.execute("""UPDATE agent_tasks SET status = 'cancelled', run_token = NULL, provider_resume_at = NULL,
                current_step = 'Emergency stop', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                completed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""", (task_id,))
            db.execute("""UPDATE approvals SET status = CASE WHEN status = 'dispatched' THEN 'uncertain' ELSE 'revoked' END
                WHERE task_id = ? AND status IN ('pending','approved','executing','dispatched')""", (task_id,))
            db.execute("INSERT INTO task_events(task_id, kind, summary) VALUES (?, 'cancelled', 'Emergency stop')", (task_id,))
    return ids


def retry_task(task_id: str) -> bool:
    with connection() as db:
        return bool(db.execute("""UPDATE agent_tasks SET status = 'pending', error = '', run_token = NULL, provider_resume_at = NULL,
                      updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
                      WHERE id = ? AND status = 'failed' AND attempts < 3""", (task_id,)).rowcount)

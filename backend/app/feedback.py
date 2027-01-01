"""Explicit user ratings and corrections; no model training or automatic memory save."""
from uuid import uuid4
from pydantic import BaseModel, Field
from .db import connection


class FeedbackInput(BaseModel):
    helpful: bool
    correction: str = Field(default='', max_length=1000)


def save(task_id: str, data: FeedbackInput) -> dict:
    identifier = str(uuid4())
    with connection() as db:
        row = db.execute('SELECT id FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()
        if not row:
            raise LookupError('Task not found')
        db.execute('INSERT INTO task_feedback(id,task_id,helpful,correction) VALUES (?,?,?,?)',
                   (identifier, task_id, int(data.helpful), data.correction.strip()))
        result = db.execute('SELECT * FROM task_feedback WHERE id = ?', (identifier,)).fetchone()
    return dict(result)


def list_for_task(task_id: str) -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT * FROM task_feedback WHERE task_id = ? ORDER BY created_at DESC LIMIT 20', (task_id,))]


def recent_relevant(goal: str) -> list[dict]:
    """Return a few explicit corrections for lexically related future goals."""
    words = {word.lower() for word in goal.split() if len(word) >= 4}
    with connection() as db:
        rows = db.execute('''SELECT f.helpful, f.correction, t.goal
                             FROM task_feedback f JOIN agent_tasks t ON t.id = f.task_id
                             WHERE f.correction != '' ORDER BY f.created_at DESC LIMIT 50''').fetchall()
    matches = []
    for row in rows:
        if words & {word.lower() for word in row['goal'].split() if len(word) >= 4}:
            matches.append({'helpful': bool(row['helpful']), 'correction': row['correction'][:300]})
        if len(matches) >= 3:
            break
    return matches

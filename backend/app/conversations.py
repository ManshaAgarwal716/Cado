"""Queries and writes for conversation history."""

from uuid import uuid4
from .db import connection
from .schemas import Message


def list_conversations(query: str = "") -> list[dict]:
    with connection() as db:
        if query:
            pattern = f"%{query}%"
            rows = db.execute("""
                SELECT DISTINCT c.* FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                WHERE c.title LIKE ? OR m.content LIKE ?
                ORDER BY c.updated_at DESC LIMIT 100
            """, (pattern, pattern)).fetchall()
        else:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 100").fetchall()
        return [dict(row) for row in rows]


def get_conversation(conversation_id: str) -> dict | None:
    with connection() as db:
        row = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            return None
        messages = db.execute("SELECT role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,)).fetchall()
        return {**dict(row), "messages": [dict(item) for item in messages]}


def append_exchange(conversation_id: str | None, message: str, reply: str) -> dict:
    with connection() as db:
        if conversation_id is None:
            conversation_id = str(uuid4())
            title = message[:60].strip() or "New conversation"
            db.execute("INSERT INTO conversations(id, title) VALUES (?, ?)", (conversation_id, title))
        else:
            exists = db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            if exists is None:
                raise LookupError("Conversation not found")
        db.executemany("INSERT INTO messages(conversation_id, role, content) VALUES (?, ?, ?)", [
            (conversation_id, "user", message), (conversation_id, "assistant", reply)
        ])
        db.execute("UPDATE conversations SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (conversation_id,))
    result = get_conversation(conversation_id)
    assert result is not None
    return result


def rename_conversation(conversation_id: str, title: str) -> bool:
    with connection() as db:
        changed = db.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id)).rowcount
    return bool(changed)


def delete_conversation(conversation_id: str) -> bool:
    with connection() as db:
        changed = db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount
    return bool(changed)


def model_history(conversation_id: str) -> list[Message] | None:
    conversation = get_conversation(conversation_id)
    if conversation is None:
        return None
    return [Message(role=item["role"], content=item["content"]) for item in conversation["messages"][-20:]]

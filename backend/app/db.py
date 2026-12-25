"""Small SQLite boundary for local conversation persistence."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "cado.db"


def database_path() -> Path:
    return Path(os.getenv("CADO_DB_PATH", str(DEFAULT_PATH))).expanduser()


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize() -> None:
    with connection() as db:
        db.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = db.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        if row is None:
            db.execute("INSERT INTO schema_version VALUES (0)")
            version = 0
        else:
            version = row["version"]
        if version < 1:
            db.executescript("""
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX messages_by_conversation ON messages(conversation_id, id);
            """)
            db.execute("UPDATE schema_version SET version = 1")
            version = 1
        if version < 2:
            db.executescript("""
                CREATE TABLE memories (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL,
                    importance INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
                    source TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE memory_proposals (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL,
                    importance INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
                    source TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX memories_by_category ON memories(category);
            """)
            db.execute("UPDATE schema_version SET version = 2")
            version = 2
        if version < 3:
            db.executescript("""
                CREATE TABLE agent_tasks (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, goal TEXT NOT NULL,
                    status TEXT NOT NULL, plan TEXT NOT NULL DEFAULT '[]',
                    current_step TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '', tool_calls INTEGER NOT NULL DEFAULT 0,
                    project_id TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    completed_at TEXT
                );
                CREATE TABLE task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, summary TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE approvals (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    tool_name TEXT NOT NULL, arguments TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    decided_at TEXT
                );
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
                    summary TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE code_changes (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    project_id TEXT NOT NULL REFERENCES projects(id), files TEXT NOT NULL,
                    diff TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'proposed',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE documents (
                    id TEXT PRIMARY KEY, task_id TEXT REFERENCES agent_tasks(id) ON DELETE SET NULL,
                    name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE research_sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    title TEXT NOT NULL, url TEXT NOT NULL, snippet TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '', retrieved_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    UNIQUE(task_id, url)
                );
                CREATE INDEX task_events_by_task ON task_events(task_id, id);
                CREATE INDEX approvals_by_task ON approvals(task_id, status);
            """)
            db.execute("UPDATE schema_version SET version = 3")
            version = 3
        if version < 4:
            db.execute('ALTER TABLE projects ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
            db.execute('UPDATE schema_version SET version = 4')

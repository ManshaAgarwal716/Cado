"""Small SQLite boundary for local conversation persistence."""

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "cado.db"
SCHEMA_VERSION = 15


def database_path() -> Path:
    return Path(os.getenv("CADO_DB_PATH", str(DEFAULT_PATH))).expanduser()


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError('Database path must not be a symbolic link')
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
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
        if version > SCHEMA_VERSION:
            raise RuntimeError('This Cado database was created by a newer version. Update Cado before opening it.')
        if 0 < version < SCHEMA_VERSION:
            # Preserve a consistent SQLite backup before any schema migration.
            # Never reset or silently replace a user's existing database.
            backup = database_path().with_name(f'{database_path().name}.pre-v{version}-{time.time_ns()}.backup')
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            with sqlite3.connect(backup) as destination:
                db.backup(destination)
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
            version = 4
        if version < 5:
            db.executescript("""
                ALTER TABLE agent_tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 2;
                ALTER TABLE agent_tasks ADD COLUMN started_at TEXT;
                ALTER TABLE agent_tasks ADD COLUMN run_token TEXT;
                ALTER TABLE agent_tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE approvals ADD COLUMN executed_at TEXT;
                CREATE TABLE personal_tasks (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
                    priority INTEGER NOT NULL DEFAULT 2 CHECK(priority BETWEEN 1 AND 3),
                    due_at TEXT, completed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE reminders (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                    due_at TEXT NOT NULL, repeat_rule TEXT NOT NULL DEFAULT 'none',
                    status TEXT NOT NULL DEFAULT 'pending', last_fired_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '', task_id TEXT, seen_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE app_settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE INDEX agent_tasks_queue ON agent_tasks(status, priority DESC, created_at);
                CREATE INDEX reminders_due ON reminders(status, due_at);
            """)
            db.execute('UPDATE schema_version SET version = 5')
            version = 5
        if version < 6:
            db.execute('ALTER TABLE agent_tasks ADD COLUMN idempotency_key TEXT')
            db.execute('CREATE UNIQUE INDEX agent_tasks_idempotency ON agent_tasks(idempotency_key)')
            db.execute('UPDATE schema_version SET version = 6')
            version = 6
        if version < 7:
            db.execute('ALTER TABLE notifications ADD COLUMN reminder_id TEXT')
            db.execute('UPDATE schema_version SET version = 7')
            version = 7
        if version < 8:
            db.executescript("""
                ALTER TABLE personal_tasks ADD COLUMN agent_action_key TEXT;
                ALTER TABLE reminders ADD COLUMN agent_action_key TEXT;
                CREATE UNIQUE INDEX personal_tasks_agent_action ON personal_tasks(agent_action_key);
                CREATE UNIQUE INDEX reminders_agent_action ON reminders(agent_action_key);
                CREATE TABLE scheduled_agent_tasks (
                    id TEXT PRIMARY KEY, goal TEXT NOT NULL, kind TEXT NOT NULL,
                    priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 3),
                    due_at TEXT NOT NULL, repeat_rule TEXT NOT NULL CHECK(repeat_rule IN ('none','daily','weekly')),
                    status TEXT NOT NULL CHECK(status IN ('active','paused','finished')),
                    last_task_id TEXT, last_enqueued_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX scheduled_agent_due ON scheduled_agent_tasks(status, due_at);
            """)
            db.execute('UPDATE schema_version SET version = 8')
            version = 8
        if version < 9:
            db.executescript("""
                CREATE TABLE task_feedback (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    helpful INTEGER NOT NULL CHECK(helpful IN (0,1)),
                    correction TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX task_feedback_recent ON task_feedback(created_at DESC);
            """)
            db.execute('UPDATE schema_version SET version = 9')
        if version < 10:
            db.execute('SAVEPOINT task_scope')
            db.execute("ALTER TABLE agent_tasks ADD COLUMN scope TEXT NOT NULL DEFAULT '{}'")
            db.execute('UPDATE schema_version SET version = 10')
            db.execute('RELEASE task_scope')
        if version < 11:
            db.execute('SAVEPOINT provider_usage')
            db.execute('ALTER TABLE agent_tasks ADD COLUMN provider_resume_at REAL')
            db.execute("""CREATE TABLE provider_calls (
                id INTEGER PRIMARY KEY, day TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                task_id TEXT, reserved_tokens INTEGER NOT NULL, actual_tokens INTEGER,
                estimated_cost_usd TEXT, outcome TEXT NOT NULL DEFAULT 'started'
            )""")
            db.execute('CREATE INDEX provider_calls_today ON provider_calls(provider, day)')
            db.execute('CREATE INDEX provider_calls_task ON provider_calls(task_id)')
            db.execute('CREATE TABLE provider_cooldowns (provider TEXT PRIMARY KEY, resume_at REAL NOT NULL)')
            db.execute('UPDATE schema_version SET version = 11')
            db.execute('RELEASE provider_usage')
        if version < 12:
            db.execute('CREATE TABLE working_profile (id INTEGER PRIMARY KEY CHECK(id = 1), data TEXT NOT NULL)')
            db.execute('UPDATE schema_version SET version = 12')
        if version < 13:
            db.execute('SAVEPOINT local_search')
            db.execute('''CREATE TABLE web_search_cache (
                cache_key TEXT PRIMARY KEY, provider TEXT NOT NULL, results TEXT NOT NULL,
                retrieved_at REAL NOT NULL
            )''')
            db.execute('''CREATE TABLE public_page_cache (
                url TEXT PRIMARY KEY, page TEXT NOT NULL, retrieved_at REAL NOT NULL
            )''')
            db.execute('''CREATE TABLE search_usage (
                day TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0
            )''')
            db.execute('UPDATE schema_version SET version = 13')
            db.execute('RELEASE local_search')
        if version < 14:
            db.execute('''CREATE TABLE research_report_index (
                document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE, content TEXT NOT NULL
            )''')
            db.execute('UPDATE schema_version SET version = 14')
        if version < 15:
            db.execute('''CREATE TABLE IF NOT EXISTS groq_capacity (
                model TEXT NOT NULL, resource TEXT NOT NULL,
                remaining INTEGER NOT NULL, capacity INTEGER NOT NULL,
                reset_at REAL NOT NULL, PRIMARY KEY(model, resource)
            )''')
            db.execute('UPDATE schema_version SET version = 15')

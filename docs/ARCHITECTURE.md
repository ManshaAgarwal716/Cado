# Cado architecture

Cado has three entry points. `desktop/Cado.swift` is the AppKit application and local backend supervisor. `frontend/src/main.tsx` mounts the React workspace or floating companion. `backend/app/main.py` creates the FastAPI API and starts its worker and services through the application lifespan.

## Source layout

| Directory | Responsibility |
| --- | --- |
| `desktop/` | Native app, Swift speech and Mac control, local signing and portable release package workflow. |
| `frontend/src/components/` | Chat, onboarding, settings, floating companion, Task Center, memory and documents. |
| `frontend/src/lib/` | Typed API calls, goal routing, native message bridge and voice integration. |
| `backend/app/` | API routes, model provider, queue, agent tools, approvals, memory, research, project and local file operations. |
| `backend/tests/` | Fixture-based API, permission, task recovery, research, coding and UI integration tests, plus opt-in live acceptance. |
| `search/` | Private local SearXNG Compose configuration and public API adapters. |

## Execution lifecycle

A goal submitted through the companion or workspace creates a persisted task. The worker claims it, obtains bounded model decisions and executes only registered tools whose input and scope pass policy checks. Reviewable actions wait for a task-specific approval. Provider capacity deferrals retain checkpoints. Task completion uses recorded tool results, report validation and check evidence. The user can inspect task history and stop the queue.

`backend/app/agent_engine.py`, `agent_provider.py`, `tool_registry.py`, `tasks.py`, `worker.py`, and `evidence.py` provide the shared execution system. `coding.py` implements reviewed changes and fixed project checks. `research.py`, `search_provider.py`, and `search_cache.py` implement source retrieval, report validation, search budgets and cache. `model_provider.py` implements the configured Groq API, local budget accounting and provider error handling. `db.py` manages SQLite persistence and schema migration.

## Native and privacy boundaries

The Swift host starts the local backend and serves the built React interface through WebKit. The desktop loopback API uses a per-launch token. `MacControl.swift` performs native app activation, accessibility inspection and reviewed keyboard commands; `VoiceEngine.swift` provides native speech recognition and synthesis. The Python agent cannot grant macOS permissions by itself. User data and credentials are stored locally in the application data directory, and selected task context may be sent to the configured AI service. See [Security](../SECURITY.md), [Privacy](../PRIVACY.md), and [Mac control](MAC_CONTROL.md).

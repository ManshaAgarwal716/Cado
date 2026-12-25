# Cado

Cado is a friendly avocado-themed personal AI companion. The local app has React chat, reviewed personal memory, and a bounded agent that can use real tools for research and approved coding projects. It remains a local development app; Tauri packaging is still future work.

## Architecture

```text
React + TypeScript + Vite (localhost:5173)
          │ /api/* (Vite development proxy)
          ▼
FastAPI (localhost:8000) ──→ OpenAI Responses API (chat and agent decisions)
          │                 └─→ Brave Search API (configured research tasks)
          ├─→ SQLite (backend/cado.db): conversations, memory, tasks,
          │    approvals, activity, sources, projects, documents, code proposals
          └─→ Cado workspace: generated reports and code backups
```

Keys stay in the Python process. Chat sends up to 20 recent messages and up to 4 relevant approved memories to OpenAI. Agent tasks send their goal, plan, selected approved memory, recent activity, and bounded tool results to OpenAI. Research page text is untrusted input to the model. Conversations, memory, and task records persist in `backend/cado.db`, which is ignored by Git. This is a local single-user app, not a network-hosted service with authentication.

### Main files

- `backend/app/main.py` — HTTP routes, CORS, and safe API error responses.
- `backend/app/schemas.py` — request and response validation.
- `backend/app/ai.py` — Cado's personality and OpenAI Responses API call.
- `backend/app/config.py` — environment configuration.
- `backend/app/db.py` — SQLite connection and versioned schema initialization.
- `backend/app/conversations.py` — conversation queries and updates.
- `backend/app/memory.py` — memory validation, persistence, ranked retrieval, proposals, and explicit chat commands.
- `backend/app/memory_routes.py` — memory management API.
- `backend/app/agent_provider.py` — OpenAI planning and next-action decisions.
- `backend/app/agent_engine.py` — bounded persisted task execution and completion checks.
- `backend/app/tasks.py`, `backend/app/agent_routes.py` — task state, approvals, events, and HTTP routes.
- `backend/app/tool_registry.py` — named tools, input schemas, permissions, and timeouts.
- `backend/app/research.py` — Brave Search and public HTTPS page extraction.
- `backend/app/workspace.py` — confined document creation and safe paths.
- `backend/app/projects.py`, `backend/app/coding.py` — registered project inspection, diffs, guarded application, Git, and tests.
- `backend/tests/test_api.py` — endpoint tests with a mocked AI response.
- `backend/tests/test_conversations.py` — persistence and conversation API tests.
- `frontend/src/App.tsx` — navigation, chat state, quick actions, and loading/error UI.
- `frontend/src/lib/api.ts` — typed browser API client.
- `frontend/src/components/MemoryPage.tsx` — saved memory and proposal review interface.
- `frontend/src/components/TaskCenter.tsx` — Tasks, Research, and Projects workspaces.
- `frontend/src/components/Mascot.tsx` — original SVG mascot.
- `frontend/src/styles.css` — responsive visual design.

## Setup

Requires Python 3.11+ and Node.js 20+. From the project root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
cp backend/.env.example backend/.env
```

Edit `backend/.env` and set `OPENAI_API_KEY` for chat and agent planning. Set `BRAVE_SEARCH_API_KEY` to use live web research. Both are backend-only. The default model is `gpt-4.1-mini`; change `OPENAI_MODEL` if needed. Never commit `.env`.

Install frontend dependencies:

```bash
cd frontend
npm install
```

## Run locally

Open two terminal windows. In the first, from the project root:

```bash
cd backend
../.venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

In the second:

```bash
cd frontend
npm run dev
```

Open [http://127.0.0.1:5173](http://127.0.0.1:5173). The backend health check is [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health). Chat requires a valid API key and network access to OpenAI.

To test the backend directly:

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"Hello, Cado!"}'
```

## Verify

```bash
cd backend
../.venv/bin/python -m pytest -q
cd ../frontend
npm run build
```

The automated API tests mock the model call, so they do not spend API credits. A live chat call needs your key. If the key is missing, the app shows a configuration error rather than inventing a reply. Failed model calls do not create saved conversations.

The agent tests mock OpenAI decisions and external search responses. They execute real local tool handlers, write a real report, and run real pytest in a temporary Git project. They do **not** prove that a live model or Brave credentials are available on your machine.

## Conversation API

- `GET /conversations?q=...` lists or searches saved conversations.
- `GET /conversations/{id}` loads the full history.
- `POST /conversations/messages` starts a conversation and sends its first message.
- `POST /conversations/{id}/messages` continues it.
- `PATCH /conversations/{id}` renames it.
- `DELETE /conversations/{id}` deletes it and its messages. The UI asks for confirmation first.

Set `CADO_DB_PATH` to use a different SQLite file, such as for a test or backup workflow.

## Agent tasks (V3)

Open **Tasks** to enter a goal. Choose general, research, or coding; coding requires a registered project. The backend creates a persisted task and asks OpenAI for a short plan and one action at a time. Tool calls are limited to 12, execution to 3 minutes per run, and consecutive tool failures to 2. Each actual action, result, error, approval request, and final state is recorded in SQLite. A restart pauses interrupted tasks; you can resume them. Pause and cancel are checked between actions. Completion is checked against real artifacts: research requires a retrieved page and saved report; coding changes require applied diffs and a passing test run.

The registry supports calculator, UTC time, workspace listing/reading, document saving, task status/notes, Brave search, public-page retrieval, registered-project inspection/reading/search, Git inspection, code diff proposals, approved application, restricted pytest, and approval-gated branch/stage/commit. The model cannot execute arbitrary Python, SQL, or shell commands. Sensitive tools pause the task and create a persisted approval request. The UI shows the proposed action and code diff before approval. Rejection pauses the task.

API: `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/pause|resume|cancel`, and `POST /approvals/{id}/decision` with `{"approve":true|false}`.

## Research and documents (V4)

Set a [Brave Search API key](https://api-dashboard.search.brave.com/documentation/services/web-search) in `backend/.env`, then create a task in **Research**. Cado can search Brave, retrieve public HTTPS HTML pages, extract bounded text, collect source metadata and timestamps, and save a Markdown report. Reports include an actual source list; invented URLs in report content are rejected. They live in `backend/workspace/reports` by default. Set `CADO_WORKSPACE` to another absolute directory if desired. The Research view lists tasks, activity, sources, and report previews. `GET /documents` and `GET /documents/{id}` provide document listings and content. The agent does not click pages, submit forms, log in, solve CAPTCHAs, or use full browser automation.

Page retrieval blocks non-HTTPS, local/private/reserved addresses, redirects, and oversized/non-HTML responses. Webpage text is treated as untrusted data. The network boundary is a first version: DNS rebinding and all browser isolation concerns are **not** fully solved. Keep the backend bound to localhost and avoid untrusted deployments.

## Coding projects (V5)

Open **Projects** and explicitly register a folder under `CADO_PROJECTS_ROOT` (default: your Desktop). Cado does not scan other folders automatically. The registered project metadata and a compact inspection summary persist in SQLite. You can remove the registration without deleting files; `DELETE /projects/{id}/summary` clears the stored summary. Inspection excludes `.git`, dependencies, environments, build output, `.env` files, large files, and symlink directories. Common credential literals are redacted before code is sent to the model, and proposals containing detected secrets are rejected. This is a best-effort filter, not a guarantee against every secret format.

For changes, Cado prepares a unified diff for up to 5 files in a Git project. It refuses to overwrite pre-existing dirty target files. It can propose a follow-up fix to a file it just changed only while that file still exactly matches Cado's last applied content; later user edits block it. The task pauses for approval before each application. Application rechecks original file hashes and saves local backups in `backend/workspace/backups`. It never deletes project files. Running tests is a separate approval and only executes `python -m pytest -q` with a filtered environment, timeout, and bounded output. Branch creation, staging applied Cado files, and committing only those files also require separate approvals. Cado never pushes or deploys.

**Execution limit:** pytest runs trusted project code with the local user's filesystem permissions. It is restricted by command, timeout, and environment filtering, but it is **not** an OS sandbox. Register and run tests only in projects you trust. Dependency installation, arbitrary scripts, pushes, deployment, and file deletion are not supported. Cado can attempt a bounded fix after reading a failed test result, but each revised diff needs fresh approval.

Relevant APIs: `POST/GET /projects`, `GET /projects/{id}/inspect`, `DELETE /projects/{id}`, `GET /tasks?kind=coding`, and task detail for diffs and test results.

## Memory

The database schema is versioned. Version 2 adds `memories` (ID, content, category, importance 1–5, source, JSON tags, created and updated timestamps) and `memory_proposals` (the same review fields and a created timestamp). Categories are preference, personal, project, goal, workflow, fact, and summary. A proposal is **not** a saved memory and is never added to model context before approval.

You can add, search, filter, inspect, edit, and delete saved memories from the Memory page. You can edit a proposal before approving it or reject it. Clear all saved memories requires a confirmation in the UI and a specific confirmation value in the API. Pending proposals remain after clearing saved memories so you can review or reject them separately.

In chat, explicit commands such as `Remember that I prefer Python`, `What do you remember about my projects?`, `Update my preference to TypeScript`, and `Forget TypeScript` operate on SQLite directly. Cado confirms only after the database operation succeeds. If an update or forget request matches multiple memories, Cado asks you to choose the exact entry in the Memory page. Clear declarative statements about preferences, projects, goals, or workflows may produce a **pending** suggestion; sensitive statements are excluded from this automatic suggestion rule. Nothing is saved from ordinary conversation without approval.

For other chat requests, the backend ranks approved memories by keyword overlap, category, and importance. It includes at most 4 memories and 700 characters of memory content in the OpenAI request. Unmatched memories and all pending proposals stay local. This is intentionally simple lexical retrieval; paraphrases may be missed. There is no semantic embedding service or silent memory extraction.

Memory API:

- `GET /memories?q=...&category=...` and `GET /memories/{id}` — list, search, and inspect.
- `POST /memories`, `PUT /memories/{id}`, `DELETE /memories/{id}` — create, edit, and delete.
- `POST /memories/clear` with `{"confirm":"DELETE ALL MEMORIES"}` — clear saved memories.
- `GET /memories/proposals`, `POST /memories/proposals/{id}/approve`, `DELETE /memories/proposals/{id}` — review suggestions. Approval accepts edited memory fields.

## Roadmap

1. **Complete:** local chat, responsive frontend, SQLite conversation history, search, rename, delete, and new chat.
2. **Complete:** reviewed local memory, explicit chat commands, a Memory page, and bounded lexical retrieval for AI context.
3. **Complete:** bounded agent loop, typed registry, persisted tasks/events/approvals, and Task Center.
4. **Complete within stated limits:** Brave research, safe page extraction, cited Markdown reports, and report previews.
5. **Complete within stated limits:** registered project inspection, diff review, approved file application, restricted pytest, and approval-gated local Git actions.
6. **Next:** deeper result verification, stronger network and process sandboxing, broader code repair workflows, and more chat controls.
7. Add Tauri, voice, and scheduled work. Tauri requires Rust and macOS build tools.

For future email, deletion, purchases, and other sensitive actions, Cado must show the exact proposed action and wait for approval before executing it.

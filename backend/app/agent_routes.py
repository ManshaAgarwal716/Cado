"""Task, approval, project, source, and document endpoints."""
import asyncio
import json
import re
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from . import agent_engine, browser_agent, coding, evidence, feedback, file_organizer, local_files, mac_control, projects, research, search_cache, tasks, workspace

router = APIRouter(tags=['agent'])


class TaskCreate(BaseModel):
    goal: str = Field(min_length=3, max_length=4000)
    kind: Literal['general', 'research', 'coding', 'browser'] = 'general'
    project_id: str | None = None
    priority: int = Field(default=2, ge=1, le=3)
    client_request_id: str | None = Field(default=None, min_length=8, max_length=100)
    autonomy: Literal['review', 'workspace', 'trusted'] = 'review'
    required_checks: list[coding.CheckName] = Field(default_factory=list, max_length=5)
    delivery: Literal['changes','inspection'] = 'changes'
    research_depth: Literal['quick', 'standard', 'thorough'] = 'standard'
    research_focus: str = Field(default='', max_length=500)
    mac_app: str | None = Field(default=None, max_length=40)
    local_location: Literal['desktop', 'downloads', 'documents', 'pictures'] | None = None
    local_source: Literal['desktop', 'downloads', 'documents', 'pictures'] | None = None
    local_delivery: Literal['inspection', 'changes'] = 'changes'


class ProjectCreate(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class Decision(BaseModel):
    approve: bool


class ClarificationAnswer(BaseModel):
    event_id: int = Field(ge=1)
    answer: str = Field(min_length=1, max_length=1000)


@router.post('/tasks/{task_id}/clarification')
def clarify(task_id: str, request: ClarificationAnswer, http_request: Request) -> dict:
    if not request.answer.strip():
        raise HTTPException(422, 'Enter an answer before resuming.')
    if workspace.redact_secrets(request.answer) != request.answer:
        raise HTTPException(422, 'Keep credentials out of clarification answers.')
    if not tasks.answer_clarification(task_id, request.event_id, request.answer.strip()):
        raise HTTPException(409, 'This clarification is no longer waiting for an answer.')
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return get_task(task_id)


class ScreenshotPreview(BaseModel):
    destination: str = Field(min_length=1, max_length=80)


class ScreenshotConfirm(BaseModel):
    preview_id: str = Field(min_length=36, max_length=36)


@router.post('/organizer/screenshots/preview')
def preview_screenshots(request: ScreenshotPreview) -> dict:
    try:
        return file_organizer.preview(request.destination)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, f'Cannot inspect Desktop screenshots: {exc}')


@router.post('/organizer/screenshots/tasks', status_code=201)
def queue_screenshots(request: ScreenshotConfirm, http_request: Request) -> dict:
    try:
        task = file_organizer.queue(request.preview_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return task


@router.post('/tasks', status_code=201)
def create_task(request: TaskCreate, http_request: Request) -> dict:
    project = None
    if request.kind == 'coding':
        project = projects.get_project(request.project_id) if request.project_id else None
        if not project:
            raise HTTPException(422, 'Select a registered project for coding tasks')
    elif request.project_id or request.autonomy != 'review' or request.required_checks:
        raise HTTPException(422, 'Workspace authorization and project checks are only available for coding tasks')
    scope = {'autonomy': request.autonomy, 'required_checks': list(dict.fromkeys(request.required_checks))}
    if request.mac_app:
        if request.kind != 'general' or request.local_location:
            raise HTTPException(422, 'Mac app control requires a separate general task scope.')
        try:
            scope['mac_control'] = mac_control.authorize(request.mac_app)
            scope['mac_control']['requires_effect'] = bool(re.search(r'\b(?:type|write|copy|paste|click|edit|save|create|arrange|move|rename)\b', request.goal, re.I))
            scope['mac_control']['inspection'] = bool(re.match(r'^(?:please )?(?:inspect|check|show|list|describe)\b', request.goal, re.I))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
    if request.local_source and (not request.local_location or request.local_delivery != 'changes'):
        raise HTTPException(422, 'Select a writable destination folder scope before authorizing a copy source.')
    if request.local_location:
        if request.kind != 'general':
            raise HTTPException(422, 'Personal folder access is available for general agent tasks.')
        try:
            scope['local_files'] = local_files.authorize(request.local_location, request.local_delivery)
            if request.local_source:
                scope['local_files']['copy_source'] = local_files.authorize(request.local_source, 'inspection')
                scope['local_files']['require_copy'] = True
            if request.local_delivery == 'changes':
                if re.search(r'\b(copy|export|duplicate)\b', request.goal, re.I):
                    scope['local_files']['require_copy'] = True
                if not scope['local_files'].get('require_copy') and (re.search(r'\b(move|relocate)\b', request.goal, re.I) or (
                    re.search(r'\b(organize|organise|sort)\b', request.goal, re.I) and
                    re.search(r'\b(files?|screenshots?|images?|photos?|invoices?|notes?|desktop|downloads)\b', request.goal, re.I)
                )):
                    scope['local_files']['require_move'] = True
                if re.search(r'\b(create|write|save|make|generate)\b', request.goal, re.I) and re.search(
                    r'\b(text file|document|report)\b|\.(txt|md|csv|json)\b', request.goal, re.I
                ):
                    scope['local_files']['require_text'] = True
        except OSError:
            raise HTTPException(422, 'The selected folder is unavailable. Check macOS folder access.')
    if request.kind == 'research':
        scope['claim_evidence'] = True
        scope['search_limit'] = search_cache.search_limit(request.goal)
        scope['research_depth'] = request.research_depth
        scope['research_focus'] = workspace.redact_secrets(request.research_focus)
    if project:
        scope['project_path'] = project['path']
        scope['delivery'] = request.delivery
    task = tasks.create_task(request.goal.strip(), request.kind, request.project_id, request.priority, request.client_request_id, scope)
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return task


@router.get('/tasks')
def list_tasks(kind: Literal['general', 'research', 'coding', 'browser'] | None = None) -> list[dict]:
    return tasks.list_tasks(kind or '')


@router.post('/tasks/emergency-stop')
async def emergency_stop(http_request: Request) -> dict:
    ids = tasks.emergency_stop()
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        await asyncio.gather(*(worker.cancel(task_id) for task_id in ids))
    await browser_agent.manager.close_all()
    return {'cancelled': ids, 'agent_queue_enabled': False}


@router.get('/tasks/{task_id}')
def get_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    task['sources'] = research.list_sources(task_id)
    task['documents'] = workspace.list_documents(task_id)
    task['changes'] = coding.list_changes(task_id)
    task['feedback'] = feedback.list_for_task(task_id)
    return task


@router.get('/tasks/{task_id}/evidence')
def get_task_evidence(task_id: str) -> dict:
    try:
        return evidence.packet(task_id)
    except LookupError:
        raise HTTPException(404, 'Task not found')


@router.post('/tasks/{task_id}/feedback', status_code=201)
def add_task_feedback(task_id: str, data: feedback.FeedbackInput) -> dict:
    try:
        return feedback.save(task_id, data)
    except LookupError:
        raise HTTPException(404, 'Task not found')


@router.get('/tasks/{task_id}/screenshot')
def get_browser_screenshot(task_id: str):
    task = tasks.get_task(task_id)
    if not task or task['kind'] not in ('browser', 'research'):
        raise HTTPException(404, 'Screenshot not found')
    try:
        path = browser_agent.screenshot_path(task_id)
    except ValueError:
        raise HTTPException(404, 'Screenshot not found')
    if not path.is_file():
        raise HTTPException(404, 'Screenshot not found')
    return FileResponse(path, media_type='image/png', headers={'Cache-Control': 'no-store'})


@router.get('/tasks/{task_id}/events')
async def stream_events(task_id: str, request: Request):
    if not tasks.get_task(task_id):
        raise HTTPException(404, 'Task not found')
    try:
        cursor = max(0, int(request.headers.get('Last-Event-ID', '0')))
    except ValueError:
        cursor = 0

    async def events():
        nonlocal cursor
        while not await request.is_disconnected():
            items = tasks.events_since(task_id, cursor)
            for item in items:
                cursor = item['id']
                yield f"id: {cursor}\ndata: {json.dumps(item)}\n\n"
            current = tasks.get_task(task_id)
            if current and current['status'] in ('completed', 'failed', 'cancelled'):
                return
            yield ': keepalive\n\n'
            await asyncio.sleep(0.5)

    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'})


@router.post('/tasks/{task_id}/pause')
async def pause_task(task_id: str, http_request: Request) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] not in ('pending', 'planning', 'running'):
        raise HTTPException(409, 'Task cannot be paused now')
    tasks.set_status(task_id, 'paused', step='Paused by user')
    tasks.event(task_id, 'paused', 'Paused by user')
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        await worker.cancel(task_id)
    return get_task(task_id)


@router.post('/tasks/{task_id}/cancel')
async def cancel_task(task_id: str, http_request: Request) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] in ('completed', 'failed', 'cancelled'):
        raise HTTPException(409, 'Task has already ended')
    tasks.set_status(task_id, 'cancelled', step='Cancelled by user')
    tasks.event(task_id, 'cancelled', 'Cancelled by user')
    tasks.revoke_approvals(task_id)
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        await worker.cancel(task_id)
    await browser_agent.manager.close(task_id)
    return get_task(task_id)


@router.post('/tasks/{task_id}/resume')
async def resume_task(task_id: str, http_request: Request) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] != 'paused':
        raise HTTPException(409, 'Only paused tasks can resume')
    last_deferral = next((event for event in reversed(task['events']) if event['kind'] == 'provider_deferred'), None)
    # A deliberate resume may re-evaluate an updated local usage cap. Actual
    # provider cooldowns and admission limits still gate every request.
    recheck_budget = bool(last_deferral and last_deferral['detail'].get('state') == 'budget')
    tasks.set_status(task_id, 'pending', step='Resuming', recheck_local_budget=recheck_budget)
    tasks.event(task_id, 'resumed', 'Resumed by user')
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return get_task(task_id)


@router.post('/tasks/{task_id}/retry')
def retry_task(task_id: str, http_request: Request) -> dict:
    if not tasks.get_task(task_id):
        raise HTTPException(404, 'Task not found')
    if not tasks.retry_task(task_id):
        raise HTTPException(409, 'Task cannot be retried or retry limit reached')
    tasks.event(task_id, 'retry', 'Task queued for a bounded retry')
    worker = getattr(http_request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return get_task(task_id)


@router.post('/approvals/{approval_id}/decision')
async def decide_approval(approval_id: str, request: Decision, http_request: Request) -> dict:
    tasks.expire_approvals()
    approval = tasks.get_approval(approval_id)
    if not approval:
        raise HTTPException(404, 'Approval not found')
    task = tasks.get_task(approval['task_id'])
    if not task or task['status'] != 'awaiting_approval' or approval['status'] != 'pending':
        raise HTTPException(409, 'Approval is no longer pending')
    approved = tasks.decide_approval(approval_id, request.approve)
    if not approved:
        raise HTTPException(409, 'Approval expired or was already decided')
    if request.approve:
        tasks.set_status(task['id'], 'pending', step='Approved action queued')
        tasks.event(task['id'], 'approved', f"Approved {approval['tool_name']}")
        worker = getattr(http_request.app.state, 'task_worker', None)
        if worker:
            worker.wake.set()
    else:
        tasks.set_status(task['id'], 'paused', step='Action rejected')
        tasks.event(task['id'], 'rejected', f"Rejected {approval['tool_name']}")
        await browser_agent.manager.close(task['id'])
    return get_task(task['id'])


@router.post('/projects', status_code=201)
def register_project(request: ProjectCreate) -> dict:
    try:
        return projects.register_project(request.path)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/projects')
def list_projects() -> list[dict]:
    return projects.list_projects()


@router.get('/projects/{project_id}')
def get_project(project_id: str) -> dict:
    project = projects.get_project(project_id)
    if not project:
        raise HTTPException(404, 'Project not found')
    return project


@router.get('/projects/{project_id}/inspect')
def inspect_project(project_id: str) -> dict:
    try:
        return projects.inspect_project(project_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete('/projects/{project_id}/summary', status_code=204)
def clear_project_summary(project_id: str) -> None:
    if not projects.clear_summary(project_id):
        raise HTTPException(404, 'Project not found')


@router.delete('/projects/{project_id}', status_code=204)
def remove_project(project_id: str) -> None:
    if not projects.remove_project(project_id):
        raise HTTPException(404, 'Project not found')


@router.get('/documents')
def list_documents() -> list[dict]:
    return workspace.list_documents()


@router.get('/documents/{document_id}')
def get_document(document_id: str) -> dict:
    try:
        document = workspace.get_document(document_id)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not document:
        raise HTTPException(404, 'Document not found')
    return document

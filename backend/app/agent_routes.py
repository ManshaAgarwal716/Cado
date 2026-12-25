"""Task, approval, project, source, and document endpoints."""
from typing import Literal
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field
from . import agent_engine, coding, projects, research, tasks, workspace

router = APIRouter(tags=['agent'])


class TaskCreate(BaseModel):
    goal: str = Field(min_length=3, max_length=4000)
    kind: Literal['general', 'research', 'coding'] = 'general'
    project_id: str | None = None


class ProjectCreate(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class Decision(BaseModel):
    approve: bool


@router.post('/tasks', status_code=201)
def create_task(request: TaskCreate, background: BackgroundTasks) -> dict:
    if request.kind == 'coding':
        if not request.project_id or not projects.get_project(request.project_id):
            raise HTTPException(422, 'Select a registered project for coding tasks')
    elif request.project_id:
        raise HTTPException(422, 'Project ID is only valid for coding tasks')
    task = tasks.create_task(request.goal.strip(), request.kind, request.project_id)
    background.add_task(agent_engine.run_task, task['id'])
    return task


@router.get('/tasks')
def list_tasks(kind: Literal['general', 'research', 'coding'] | None = None) -> list[dict]:
    return tasks.list_tasks(kind or '')


@router.get('/tasks/{task_id}')
def get_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    task['sources'] = research.list_sources(task_id)
    task['documents'] = [item for item in workspace.list_documents() if item['task_id'] == task_id]
    task['changes'] = coding.list_changes(task_id)
    return task


@router.post('/tasks/{task_id}/pause')
def pause_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] not in ('pending', 'planning', 'running'):
        raise HTTPException(409, 'Task cannot be paused now')
    tasks.set_status(task_id, 'paused', step='Paused by user')
    tasks.event(task_id, 'paused', 'Paused by user')
    return get_task(task_id)


@router.post('/tasks/{task_id}/cancel')
def cancel_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] in ('completed', 'failed', 'cancelled'):
        raise HTTPException(409, 'Task has already ended')
    tasks.set_status(task_id, 'cancelled', step='Cancelled by user')
    tasks.event(task_id, 'cancelled', 'Cancelled by user')
    return get_task(task_id)


@router.post('/tasks/{task_id}/resume')
def resume_task(task_id: str, background: BackgroundTasks) -> dict:
    task = tasks.get_task(task_id)
    if not task:
        raise HTTPException(404, 'Task not found')
    if task['status'] != 'paused':
        raise HTTPException(409, 'Only paused tasks can resume')
    tasks.set_status(task_id, 'pending', step='Resuming')
    tasks.event(task_id, 'resumed', 'Resumed by user')
    background.add_task(agent_engine.run_task, task_id)
    return get_task(task_id)


@router.post('/approvals/{approval_id}/decision')
def decide_approval(approval_id: str, request: Decision, background: BackgroundTasks) -> dict:
    approval = tasks.get_approval(approval_id)
    if not approval:
        raise HTTPException(404, 'Approval not found')
    task = tasks.get_task(approval['task_id'])
    if not task or task['status'] != 'awaiting_approval' or approval['status'] != 'pending':
        raise HTTPException(409, 'Approval is no longer pending')
    approved = tasks.decide_approval(approval_id, request.approve)
    if request.approve:
        tasks.set_status(task['id'], 'pending', step='Approved action queued')
        tasks.event(task['id'], 'approved', f"Approved {approval['tool_name']}")
        background.add_task(agent_engine.run_task, task['id'], approved)
    else:
        tasks.set_status(task['id'], 'paused', step='Action rejected')
        tasks.event(task['id'], 'rejected', f"Rejected {approval['tool_name']}")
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

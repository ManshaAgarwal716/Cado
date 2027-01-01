"""User-controlled scheduled agent work."""
from fastapi import APIRouter, HTTPException, Request
from . import schedules

router = APIRouter(tags=['scheduled tasks'])


@router.get('/scheduled-tasks')
def list_scheduled_tasks() -> list[dict]:
    return schedules.list_all()


@router.post('/scheduled-tasks', status_code=201)
def create_scheduled_task(data: schedules.ScheduleInput, request: Request) -> dict:
    result = schedules.create(data)
    worker = getattr(request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return result


@router.post('/scheduled-tasks/{identifier}/pause')
def pause_scheduled_task(identifier: str) -> dict:
    result = schedules.set_paused(identifier, True)
    if not result:
        raise HTTPException(404, 'Scheduled task not found')
    if result['status'] == 'finished':
        raise HTTPException(409, 'Finished schedule cannot pause')
    return result


@router.get('/scheduled-tasks/{identifier}/history')
def scheduled_history(identifier: str) -> list[dict]:
    if not schedules.get(identifier):
        raise HTTPException(404, 'Scheduled task not found')
    return schedules.history(identifier)


@router.post('/scheduled-tasks/{identifier}/resume')
def resume_scheduled_task(identifier: str, request: Request) -> dict:
    result = schedules.set_paused(identifier, False)
    if not result:
        raise HTTPException(404, 'Scheduled task not found')
    if result['status'] == 'finished':
        raise HTTPException(409, 'Finished schedule cannot resume')
    worker = getattr(request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return result


@router.delete('/scheduled-tasks/{identifier}', status_code=204)
def delete_scheduled_task(identifier: str) -> None:
    if not schedules.delete(identifier):
        raise HTTPException(404, 'Scheduled task not found')

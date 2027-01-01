"""Authenticated native bridge and explicitly scoped Mac command entry point."""
import hmac
import json
import os
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from . import mac_control, tasks, workspace

router = APIRouter(prefix='/mac', tags=['mac'])


class NativeStatus(BaseModel):
    model_config = ConfigDict(extra='forbid')
    accessibility: bool
    frontmost: str | None = Field(default=None, max_length=80)
    last_app: str | None = Field(default=None, max_length=80)
    event_posting: bool | None = None
    identity: dict[str, str | int] | None = None


class NativeResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ok: bool
    verified: bool = False
    dispatched: bool = False
    message: str = Field(max_length=400)
    observation: dict = Field(default_factory=dict)


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid')
    app: str = Field(max_length=50)
    action: Literal['open', 'focus', 'inspect', 'shortcut', 'type_text', 'click_button']
    arguments: dict = Field(default_factory=dict)
    request_id: str = Field(min_length=8, max_length=100)


def native_only(request: Request):
    token = os.getenv('CADO_LOCAL_TOKEN', '')
    if os.getenv('CADO_DESKTOP_MODE') != '1' or not token or not hmac.compare_digest(request.headers.get('X-Cado-Token', ''), token):
        raise HTTPException(403, 'Native Mac bridge authentication required.')


@router.get('/status')
def status():
    return mac_control.status()


@router.post('/bridge/poll')
def poll(data: NativeStatus, request: Request):
    native_only(request)
    return mac_control.poll(data.model_dump())


@router.post('/bridge/active/{identifier}')
def active(identifier: str, request: Request):
    native_only(request)
    return {'active': mac_control.still_active(identifier)}


@router.post('/bridge/complete/{identifier}')
def complete(identifier: str, data: NativeResult, request: Request):
    native_only(request)
    if not mac_control.complete(identifier, data.model_dump()):
        raise HTTPException(409, 'Mac operation is no longer active.')
    return {'ok': True}


@router.post('/commands', status_code=201)
def command(data: Command, request: Request):
    try:
        encoded = json.dumps(data.arguments)
        if len(encoded) > 12000 or workspace.redact_secrets(encoded) != encoded:
            raise ValueError('Keep credentials and excessive text out of Mac action arguments.')
        scope = mac_control.authorize(data.app)
        mac_control.validate_action(data.app, data.action, data.arguments)
        if data.action in ('shortcut', 'type_text', 'inspect', 'click_button') and not mac_control.status()['accessibility']:
            raise ValueError('Grant Cado Accessibility permission in macOS before running this action.')
        if data.action == 'shortcut' and mac_control.status().get('event_posting') is False:
            raise ValueError('The current Cado process is not authorized to post keyboard events in macOS.')
    except (ValueError, PermissionError) as exc:
        raise HTTPException(422, str(exc))
    scope.update(action=data.action, arguments=data.arguments)
    label = data.arguments.get('shortcut', data.action).replace('_', ' ')
    task = tasks.create_task(f"{label.capitalize()} in {scope['name']}", 'general',
                             idempotency_key=data.request_id, scope={'mac_control': scope})
    worker = getattr(request.app.state, 'task_worker', None)
    if worker:
        worker.wake.set()
    return task

"""Task-scoped macOS bridge. A native client performs only validated actions."""
import asyncio
import os
import time
from threading import Lock
from uuid import uuid4

from . import tasks

APPS = {
    'finder': ('Finder', 'com.apple.finder'),
    'textedit': ('TextEdit', 'com.apple.TextEdit'),
    'notes': ('Notes', 'com.apple.Notes'),
    'preview': ('Preview', 'com.apple.Preview'),
    'safari': ('Safari', 'com.apple.Safari'),
    'chrome': ('Google Chrome', 'com.google.Chrome'),
    'vscode': ('Visual Studio Code', 'com.microsoft.VSCode'),
    'terminal': ('Terminal', 'com.apple.Terminal'),
    'photobooth': ('Photo Booth', 'com.apple.PhotoBooth'),
    'photos': ('Photos', 'com.apple.Photos'),
}
# These names are an allowlist, not a general keyboard or shell interpreter.
SHORTCUTS = {'copy', 'paste', 'cut', 'select_all', 'undo', 'redo', 'escape', 'tab', 'shift_tab',
             'up', 'down', 'left', 'right', 'find', 'new_window', 'new_tab', 'next_tab', 'previous_tab',
             'save', 'close_window', 'quit', 'enter', 'space', 'backspace', 'bold', 'italic', 'underline', 'new_folder', 'open_dialog', 'minimize', 'hide', 'home', 'end', 'page_up', 'page_down', 'paste_plain'}
TEXT_APPS = {'textedit', 'notes', 'finder'}
BUTTON_APPS = {'finder', 'textedit', 'notes', 'preview'}
BUTTONS = {'New Folder', 'New Note', 'New Document', 'Show Sidebar', 'Hide Sidebar', 'Search', 'Cancel', 'Close', 'Minimize', 'Zoom'}
# Enter, editing, paste and destructive shortcuts are never allowed in terminal or browser contexts.
RESTRICTED = {'terminal', 'safari', 'chrome', 'vscode', 'photobooth', 'photos'}
RESTRICTED_SHORTCUTS = {'copy', 'select_all', 'escape', 'find', 'new_window', 'new_tab',
                        'next_tab', 'previous_tab', 'up', 'down', 'left', 'right', 'tab', 'shift_tab'}
_lock = Lock()
_requests: dict[str, dict] = {}
_last_seen = 0.0
_native_status: dict = {}


def status():
    with _lock:
        available = os.getenv('CADO_DESKTOP_MODE') == '1' and time.monotonic() - _last_seen < 8
        return {'available': available,
                'accessibility': available and bool(_native_status.get('accessibility')),
                'event_posting': _native_status.get('event_posting') if available else None,
                'identity': _native_status.get('identity'),
                'frontmost': _native_status.get('frontmost'), 'last_app': _native_status.get('last_app'),
                'apps': [{'id': key, 'name': label} for key, (label, _) in APPS.items()]}


def validate_action(app: str, action: str, arguments: dict):
    if app not in APPS:
        raise ValueError('Choose an approved Mac application.')
    if action in ('open', 'focus', 'inspect'):
        if arguments:
            raise ValueError('Unexpected Mac action arguments.')
    elif action == 'shortcut':
        shortcut = arguments.get('shortcut')
        if set(arguments) != {'shortcut'} or shortcut not in SHORTCUTS:
            raise ValueError('That keyboard shortcut is outside the supported set.')
        if shortcut in ('paste','paste_plain','cut','enter','space','backspace') and app not in TEXT_APPS and app != 'preview':
            raise PermissionError('This edit shortcut is unavailable in the selected application.')
        if app in RESTRICTED and shortcut not in RESTRICTED_SHORTCUTS:
            raise PermissionError('This shortcut could submit commands or modify private data in the selected app.')
    elif action == 'click_button':
        if app not in BUTTON_APPS or set(arguments) != {'label'} or arguments.get('label') not in BUTTONS:
            raise PermissionError('Only reviewed standard local-application controls are supported.')
    elif action == 'type_text':
        text = arguments.get('text')
        if app not in TEXT_APPS or set(arguments) != {'text'} or not isinstance(text, str) or not 1 <= len(text) <= 2000 or any(ord(char) < 32 and char not in '\n\t' for char in text):
            raise PermissionError('Typing is limited to reviewed text in TextEdit, Notes and Finder editable fields.')
    else:
        raise ValueError('Unknown Mac action.')


def authorize(app: str) -> dict:
    if app not in APPS:
        raise ValueError('Choose an approved Mac application.')
    if not status()['available']:
        raise ValueError('Mac control is available in the running native Cado app.')
    return {'app': app, 'name': APPS[app][0]}


def _active(request: dict) -> bool:
    task = tasks.get_task(request['task_id'])
    return bool(task and task['status'] == 'running' and task['run_token'] == request['run_token']
                and task['scope'].get('mac_control', {}).get('app') == request['app'])


async def dispatch(task: dict, action: str, arguments: dict) -> dict:
    app = task['scope']['mac_control']['app']
    validate_action(app, action, arguments)
    if not status()['available']:
        raise ValueError('Native Mac connection is unavailable.')
    if action in ('shortcut', 'type_text', 'inspect', 'click_button') and not status()['accessibility']:
        raise PermissionError('Enable Accessibility for Cado in macOS Privacy & Security, then retry.')
    if action == 'shortcut' and status().get('event_posting') is False:
        raise PermissionError('The running Cado process has not been authorized to post keyboard events.')
    request = {'id': str(uuid4()), 'task_id': task['id'], 'run_token': task['run_token'],
               'app': app, 'action': action, 'arguments': arguments, 'created': time.monotonic(),
               'claimed': False, 'result': None}
    if not _active(request):
        raise PermissionError('Mac action is outside the running task.')
    with _lock:
        _requests[request['id']] = request
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            with _lock:
                result = request['result']
            if result is not None:
                if not result.get('ok'):
                    tasks.event(task['id'], 'mac_result', 'Native operation returned an error', {'request_id':request['id'], 'dispatched':result.get('dispatched', False), 'message':result.get('message', '')})
                    raise RuntimeError(result.get('message', 'Mac action could not be completed.'))
                return result
            await asyncio.sleep(0.1)
        if request['claimed']:
            raise RuntimeError('Mac action was dispatched but its outcome is uncertain. Review the target application before trying again.')
        raise RuntimeError('Mac action was not dispatched because the native app did not respond.')
    finally:
        with _lock:
            _requests.pop(request['id'], None)


def poll(native: dict) -> dict:
    global _last_seen, _native_status
    with _lock:
        _last_seen = time.monotonic()
        identity = native.get('identity') or {}
        identity = {key: value[:1000] if isinstance(value, str) else value for key, value in identity.items()
                    if key in ('pid', 'bundle_id', 'bundle_path', 'executable_path', 'signature', 'signer', 'signing_identifier',
                               'team_id', 'code_hash', 'designated_requirement')}
        _native_status = {key: native.get(key) for key in ('accessibility', 'frontmost', 'last_app', 'event_posting')}
        _native_status['identity'] = identity or None
        # One native operation at a time. Never claim twice.
        if any(item['claimed'] and item['result'] is None for item in _requests.values()):
            return {'request': None}
        for request in _requests.values():
            if request['claimed'] or time.monotonic() - request['created'] > 25 or not _active(request):
                continue
            # Persist the dispatch before returning it to the native process.
            tasks.event(request['task_id'], 'mac_dispatched', 'Native Mac action dispatched',
                        {'request_id': request['id'], 'app': request['app'], 'action': request['action']})
            request['claimed'] = True
            return {'request': {key: request[key] for key in ('id', 'app', 'action', 'arguments')}}
    return {'request': None}


def still_active(identifier: str) -> bool:
    with _lock:
        request = _requests.get(identifier)
        return bool(request and request['claimed'] and request['result'] is None and _active(request))


def complete(identifier: str, result: dict) -> bool:
    with _lock:
        request = _requests.get(identifier)
        if not request or not request['claimed'] or request['result'] is not None:
            return False
        # The native bridge returns only bounded, sanitized metadata.
        request['result'] = result
        return True


async def run_direct(task: dict):
    scope = task['scope']['mac_control']
    dispatched = [event['detail']['request_id'] for event in task['events'] if event['kind'] == 'mac_dispatched']
    definitely_not_sent = {event['detail']['request_id'] for event in task['events']
                           if event['kind'] == 'mac_result' and event['detail'].get('dispatched') is False}
    if set(dispatched) - definitely_not_sent:
        raise RuntimeError('A previous Mac action may already have run. Review the app before creating a new action.')
    plan = ['Check the authorized Mac application', 'Dispatch the requested action', 'Check observable evidence']
    tasks.set_status(task['id'], 'running', step=plan[0], plan=plan)
    tasks.event(task['id'], 'plan', 'Exact user-requested Mac action', {'steps': plan})
    result = await dispatch(tasks.get_task(task['id']), scope['action'], scope['arguments'])
    current = tasks.get_task(task['id'])
    if current['status'] != 'running' or current['run_token'] != task['run_token']:
        return
    tasks.increment_calls(task['id'])
    tasks.event(task['id'], 'tool_result', 'Mac action returned', {'tool': 'mac_' + scope['action'], 'result': result})
    summary = result.get('message', 'Mac action dispatched.')
    if not result.get('verified'):
        summary += ' The resulting application action could not be independently verified.'
    tasks.set_status(task['id'], 'completed', step='Verified complete' if result.get('verified') else 'Dispatched; outcome unverified', result=summary)
    tasks.event(task['id'], 'completed', summary)

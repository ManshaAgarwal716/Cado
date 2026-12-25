"""Bounded, restartable task loop with persisted approvals and verification."""
import asyncio
import time
from pydantic import ValidationError
from . import agent_provider, coding, research, tasks, workspace
from .tool_registry import TOOLS, catalog, execute

MAX_TOOL_CALLS = 12
MAX_SECONDS = 180
MAX_FAILURES = 2


def verify_completion(task: dict) -> tuple[bool, str]:
    if task['kind'] == 'research':
        sources = research.list_sources(task['id'])
        if not any(source['content'] for source in sources):
            return False, 'No source page was successfully retrieved'
        docs = [doc for doc in workspace.list_documents() if doc['task_id'] == task['id']]
        if not docs:
            return False, 'No report was saved'
        if not workspace.get_document(docs[0]['id'])['content'].strip():
            return False, 'Saved report is empty'
    if task['kind'] == 'coding':
        changes = coding.list_changes(task['id'])
        if changes and not all(change['status'] == 'applied' for change in changes):
            return False, 'A proposed code change is still awaiting application'
        if changes:
            tests = [event for event in task['events'] if event['kind'] == 'tool_result' and event['detail'].get('tool') == 'run_tests']
            if not tests or not tests[-1]['detail'].get('result', {}).get('passed'):
                return False, 'Code changed but the project tests have not passed'
    return True, ''


async def _run_tool(task_id: str, name: str, arguments: dict) -> dict:
    task = tasks.get_task(task_id)
    if task is None:
        raise LookupError('Task not found')
    ctx = {'task_id': task_id, 'project_id': task['project_id'], 'kind': task['kind']}
    result = await execute(name, arguments, ctx)
    tasks.increment_calls(task_id)
    tasks.event(task_id, 'tool_result', f'{name} finished', {'tool': name, 'result': result})
    return result


async def run_task(task_id: str, approved_action: dict | None = None) -> None:
    started = time.monotonic()
    failures = 0
    try:
        task = tasks.get_task(task_id)
        if task is None or task['status'] in ('cancelled', 'completed', 'failed', 'awaiting_approval'):
            return
        if not task['plan']:
            tasks.set_status(task_id, 'planning', step='Creating a plan')
            tasks.event(task_id, 'planning', 'Creating a plan')
            plan = await agent_provider.make_plan(task)
            current = tasks.get_task(task_id)
            if current is None or current['status'] != 'planning':
                return
            tasks.set_status(task_id, 'running', step=plan[0], plan=plan)
            tasks.event(task_id, 'plan', 'Plan ready', {'steps': plan})
        else:
            tasks.set_status(task_id, 'running', step='Continuing task')
        if approved_action:
            await _run_tool(task_id, approved_action['tool_name'], approved_action['arguments'])
        while True:
            task = tasks.get_task(task_id)
            if task is None or task['status'] != 'running':
                return
            if time.monotonic() - started > MAX_SECONDS:
                raise TimeoutError('Task exceeded the three-minute execution limit')
            if task['tool_calls'] >= MAX_TOOL_CALLS:
                raise RuntimeError('Task reached the 12-tool-call limit')
            action = await agent_provider.next_action(task)
            if action['action'] == 'final':
                valid, reason = verify_completion(task)
                if not valid:
                    raise RuntimeError(f'Completion not verified: {reason}')
                tasks.set_status(task_id, 'completed', step='Verified complete', result=action['summary'])
                tasks.event(task_id, 'completed', 'Task completed and verified', {'result': action['summary']})
                return
            name, arguments = action['tool'], action['arguments']
            if name not in {item['name'] for item in catalog(task['kind'])}:
                raise ValueError('Model selected an unavailable tool')
            tool = TOOLS[name]
            tool.schema.model_validate(arguments)
            tasks.set_status(task_id, 'running', step=action['summary'])
            tasks.event(task_id, 'tool_requested', action['summary'], {'tool': name})
            if tool.permission in ('sensitive', 'destructive'):
                tasks.request_approval(task_id, name, arguments)
                return
            try:
                await _run_tool(task_id, name, arguments)
                failures = 0
            except (Exception) as exc:
                failures += 1
                message = str(exc)[:300]
                tasks.event(task_id, 'tool_error', f'{name} failed: {message}', {'tool': name, 'error': message})
                if failures >= MAX_FAILURES:
                    raise RuntimeError(f'Tool failed repeatedly: {message}') from exc
    except asyncio.CancelledError:
        tasks.set_status(task_id, 'paused', step='Execution interrupted')
        tasks.event(task_id, 'paused', 'Execution interrupted')
        raise
    except (Exception) as exc:
        task = tasks.get_task(task_id)
        if task and task['status'] not in ('cancelled', 'paused'):
            error = str(exc)[:500]
            tasks.set_status(task_id, 'failed', step='Stopped after error', error=error)
            tasks.event(task_id, 'failed', error)

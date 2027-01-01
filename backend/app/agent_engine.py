"""Bounded, restartable task loop with persisted approvals and verification."""
import asyncio
import hashlib
import json
import os
import re
import time
from . import agent_provider, browser_agent, coding, file_organizer, mac_control, productivity, projects, research, tasks, workspace
from .model_provider import ProviderError
from .tool_registry import CHECK_TOOLS, TOOLS, catalog, execute, requires_approval, scope_allows

MAX_TOOL_CALLS = 12
RESEARCH_CALL_LIMITS = {'quick': 8, 'standard': 12, 'thorough': 20}
MAX_SECONDS = int(os.getenv('CADO_TASK_MAX_SECONDS', '180'))
MAX_FAILURES = 2
MAX_PROVIDER_STALL_SECONDS = int(os.getenv('CADO_PROVIDER_STALL_SECONDS', '172800'))
REPLAY_CONTEXT_TOOLS = {'calculate', 'inspect_project', 'read_project_file', 'git_status',
                        'apply_change', 'run_tests', 'run_project_check', 'search_web', 'fetch_page'}


def _action_key(name: str, arguments: dict) -> str:
    return hashlib.sha256(json.dumps([name, arguments], sort_keys=True).encode()).hexdigest()


def _provider_deferral(task: dict, token: str | None, exc: ProviderError) -> bool:
    # Bound consecutive real failures, not the number of valid capacity waits
    # throughout a long task. A successful provider response resets the streak.
    events = task['events']
    last_progress = max((event['id'] for event in events if event['kind'] in ('plan', 'replanned', 'tool_result')
                         and not event['detail'].get('result', {}).get('reused')), default=0)
    waits = [event['detail'] for event in events if event['kind'] == 'provider_deferred'
             and event['id'] > last_progress and event['detail'].get('provider', 'groq') == 'groq']
    failures = sum(not item.get('scheduled') and item.get('state') != 'budget' for item in waits)
    scheduled = exc.scheduled or exc.state == 'budget'
    if not exc.retry_at or (not scheduled and failures >= 6):
        return False
    now = time.time()
    origin = min((item.get('deferred_at', now) for item in waits), default=now)
    retry_at = max(exc.retry_at + 1, now + (min(300, 5 * 2 ** failures) if not scheduled else 1))
    if retry_at > origin + MAX_PROVIDER_STALL_SECONDS:
        return False
    return tasks.defer_provider(task['id'], token, retry_at,
                                str(exc) + ' Task saved; resumes automatically.', scheduled=scheduled, state=exc.state)


def _saved_documents(results: list[dict]) -> dict:
    documents = {}
    for event in results:
        if event['detail'].get('tool') in ('save_document', 'save_research_report'):
            result = event['detail']['result']
            identifier = result.get('id')
            if result.get('revised') and identifier in documents and result.get('previous_sha256') == documents[identifier].get('sha256'):
                documents[identifier] = result
            else:
                documents.setdefault(identifier, result)
    return documents


def _pending_readback(results: list[dict], documents: dict) -> str | None:
    latest_writes = {event['detail']['result'].get('id'): event['id'] for event in results
                     if event['detail'].get('tool') == 'save_document' and not event['detail']['result'].get('reused')}
    for identifier, document in documents.items():
        path = os.path.relpath(document.get('path') or workspace.get_document(identifier)['path'], workspace.workspace_root())
        if not any(event['detail'].get('tool') == 'read_workspace_file'
                   and event['id'] > latest_writes.get(identifier, 0)
                   and event['detail']['result'].get('path') == path
                   and (event['detail']['result'].get('sha256') or hashlib.sha256(event['detail']['result'].get('content', '').encode('utf-8')).hexdigest()) == document.get('sha256')
                   for event in results):
            return path
    return None


def verify_completion(task: dict) -> tuple[bool, str]:
    results = [event for event in task['events'] if event['kind'] == 'tool_result']
    if task.get('scope', {}).get('file_organization'):
        for event in reversed(results):
            if event['detail'].get('tool') == 'organize_screenshots':
                result = event['detail']['result']
                if result['verified'] == result['expected'] and not result['failed']:
                    return True, ''
                return False, 'Some reviewed screenshots could not be verified'
        return False, 'Screenshot move verification has not run'
    if task.get('scope', {}).get('mac_control'):
        mac_results = [event['detail'].get('result', {}) for event in results if event['detail'].get('tool', '').startswith('mac_')]
        if task['scope']['mac_control'].get('action'):
            return (True, '') if mac_results and mac_results[-1].get('verified') else (False, 'The native action was not independently verified.')
        if not task['scope']['mac_control'].get('inspection') and not any(
            event['detail'].get('tool') != 'mac_inspect' and event['detail'].get('tool', '').startswith('mac_')
            and event['detail'].get('result', {}).get('verified') for event in results
        ):
            return False, 'The Mac goal needs an actual verified action, beyond inspecting the application.'
        if task['scope']['mac_control'].get('requires_effect') and not any(
            event['detail'].get('tool') in ('mac_shortcut', 'mac_type_text', 'mac_click_button')
            and event['detail'].get('result', {}).get('verified') for event in results
        ):
            return False, 'The requested Mac change has not been observed.'
        if not any(result.get('verified') for result in mac_results):
            return False, 'A verified native Mac action is required.'
        if any(result.get('dispatched') and not result.get('verified') for result in mac_results):
            return False, 'A keyboard or text action was dispatched but its effect is uncertain.'
    if not results:
        return False, 'No tool result was recorded for this task'
    if not any(event['detail'].get('tool') not in ('task_status', 'task_note') for event in results):
        return False, 'Progress notes alone cannot verify a result'
    if any(event['detail'].get('tool') == 'install_locked_node'
           and not event['detail'].get('result', {}).get('passed') for event in results):
        return False, 'A dependency installation failed and needs review'
    if any(item['status'] in ('dispatched', 'uncertain') and item['tool_name'] not in CHECK_TOOLS
           for item in task.get('approvals', [])):
        return False, 'An approved action has an uncertain outcome and needs manual review'
    local_scope = task.get('scope', {}).get('local_files')
    if local_scope:
        local_results = {event['detail']['tool']: event['detail']['result'] for event in results
                         if event['detail'].get('tool', '').startswith(('list_local_', 'create_local_', 'prepare_local_', 'move_local_', 'copy_local_'))}
        if local_scope['delivery'] == 'inspection':
            if not local_results.get('list_local_folder', {}).get('verified'):
                return False, 'Inspect the authorized folder first.'
        else:
            proposals = {event['detail']['result']['proposal_id'] for event in results
                         if event['detail'].get('tool') == 'prepare_local_moves'}
            moves = {event['detail']['result']['proposal_id'] for event in results
                     if event['detail'].get('tool') == 'move_local_files' and event['detail']['result'].get('verified')}
            if local_scope.get('require_move') and not moves:
                return False, 'The requested file organization needs a verified file move.'
            if local_scope.get('require_text') and not local_results.get('create_local_text', {}).get('verified'):
                return False, 'The requested text document has not been created and verified.'
            copy_proposals = {event['detail']['result']['proposal_id'] for event in results if event['detail'].get('tool') == 'prepare_local_copies'}
            copies = {event['detail']['result']['proposal_id'] for event in results if event['detail'].get('tool') == 'copy_local_files' and event['detail']['result'].get('verified')}
            if local_scope.get('require_copy') and not copies:
                return False, 'The requested file copies have not been executed and verified.'
            if copy_proposals - copies:
                return False, 'A prepared copy needs approval and verified execution.'
            if any(event['detail'].get('tool') == 'copy_local_files' and not event['detail']['result'].get('verified') for event in results):
                return False, 'Some requested copies could not be verified.'
            if proposals - moves:
                return False, 'A prepared file move still needs approval and verified execution.'
            if any(event['detail'].get('tool') == 'move_local_files' and not event['detail']['result'].get('verified') for event in results):
                return False, 'Some local file moves were incomplete.'
            if not any(local_results.get(name, {}).get('verified') for name in ('create_local_folder', 'create_local_text', 'move_local_files', 'copy_local_files')):
                return False, 'No verified change to the authorized folder has been recorded.'
    latest_checks = {}
    for event in results:
        if event['detail'].get('tool') in CHECK_TOOLS:
            result = event['detail'].get('result', {})
            latest_checks[result.get('command', event['detail']['tool'])] = (event['id'], result)
    if any(not check.get('passed') for _, check in latest_checks.values()):
        return False, 'A project check failed or timed out without a later passing run of the same check'
    if task['kind'] == 'research':
        from . import search_cache
        if search_cache.requires_fresh_search(task['goal']) and not any(
            event['detail'].get('tool') == 'search_web'
            and event['detail'].get('result', {}).get('cached') is False
            and event['detail'].get('result', {}).get('results')
            for event in results
        ):
            return False, 'The requested fresh web search did not return usable results.'
        sources = research.list_sources(task['id'])
        if not any(source['content'] for source in sources):
            return False, 'No source page was successfully retrieved'
        docs = workspace.list_documents(task['id'])
        if not docs:
            return False, 'No report was saved'
        try:
            content = workspace.get_document(docs[0]['id'])['content']
        except (OSError, ValueError, TypeError):
            return False, 'Saved report is no longer accessible'
        if not content.strip():
            return False, 'Saved report is empty'
        if task.get('scope', {}).get('claim_evidence') and not any(
            event['detail'].get('tool') == 'save_research_report'
            and event['detail'].get('result', {}).get('id') == docs[0]['id']
            and event['detail'].get('result', {}).get('sha256') == hashlib.sha256(content.encode('utf-8')).hexdigest()
            for event in results
        ):
            return False, 'The report needs claim-level evidence from retrieved pages'
    if task['kind'] == 'coding':
        changes = coding.list_changes(task['id'])
        if changes and not all(change['status'] == 'applied' for change in changes):
            return False, 'A proposed code change is still awaiting application'
        if changes:
            applied = {event['detail'].get('result', {}).get('change_id'): event['id']
                       for event in results if event['detail'].get('tool') == 'apply_change'
                       and event['detail'].get('result', {}).get('verified')}
            if any(change['id'] not in applied for change in changes):
                return False, 'A file change is missing recorded write verification'
            fresh = {command for command, (event_id, _) in latest_checks.items() if event_id > max(applied.values())}
            if not fresh:
                return False, 'Run a project check after the most recent code change'
            if task['scope'].get('delivery') == 'changes' and not fresh.intersection(
                coding.CHECK_COMMANDS[name] for name in ('pytest', 'npm_test', 'npm_smoke')
            ):
                return False, 'A deliverable needs a passing test or runtime smoke check after the last change'
            expected = {}
            for change in changes:
                for item in coding.get_change(change['id'])['files']:
                    expected[item['path']] = item['content'].encode('utf-8')
            try:
                root = projects.project_root(task['project_id'])
                if any(workspace.safe_path(root, path, must_exist=True).read_bytes() != body
                       for path, body in expected.items()):
                    return False, 'Project files changed after the recorded work'
            except (LookupError, OSError, ValueError):
                return False, 'Changed project files cannot be verified'
        elif not any(event['detail'].get('tool') in ('inspect_project', 'git_status', 'git_diff')
                     for event in results):
            return False, 'The project was not inspected or changed'
        else:
            fresh = set(latest_checks)
            if task['scope'].get('delivery') == 'changes':
                return False, 'This task was scoped to deliver changes but no files were applied'
            if task['scope'].get('delivery') == 'inspection' and not workspace.list_documents(task['id']):
                return False, 'Save an inspection report before finishing'
        required = {coding.CHECK_COMMANDS[check] for check in task.get('scope', {}).get('required_checks', [])}
        if missing := sorted(required - fresh):
            return False, f'Missing passing checks for this version: {", ".join(missing)}'
    if task['kind'] == 'browser' and not any(
        event['detail'].get('result', {}).get('status') == 'ready'
        or event['detail'].get('result', {}).get('submitted') is True
        for event in results if str(event['detail'].get('tool')).startswith('browser_')
    ):
        return False, 'No browser page or submission was independently observed'
    for event in task['events']:
        if event['kind'] != 'tool_result':
            continue
        tool = event['detail'].get('tool')
        result = event['detail'].get('result', {})
        if tool == 'create_personal_task' and not productivity.get_personal_task(result.get('id', '')):
            return False, 'Created personal task is no longer saved'
        if tool == 'schedule_reminder' and not productivity.get_reminder(result.get('id', '')):
            return False, 'Scheduled reminder is no longer saved'
    saved_results = _saved_documents(results)
    for identifier, result in saved_results.items():
        try:
            doc = workspace.get_document(identifier)
            if not doc or not result.get('verified') or hashlib.sha256(doc['content'].encode('utf-8')).hexdigest() != result.get('sha256'):
                return False, 'A saved document is missing or changed since verification'
        except (OSError, ValueError, TypeError):
            return False, 'A saved document is no longer accessible'
    if task['kind'] == 'general' and not local_scope and not task['scope'].get('mac_control'):
        # A general goal explicitly requesting a workspace artifact cannot be
        # verified merely by reading a document or performing a calculation.
        goal = task['goal'].casefold()
        document_requested = re.search(r'\b(?:save|create|write|draft|produce|generate|prepare)\s+(?:(?:me|a|an|one|the|new|short|concise|cited|markdown|text)\s+){0,6}(?:document|report|study guide|markdown file)\b', goal)
        if document_requested and not saved_results:
            return False, 'Save and verify the requested workspace document first'
        if document_requested and re.search(r'\bread (?:it|the saved (?:document|report))\s+(?:back|to verify)', goal):
            if _pending_readback(results, saved_results):
                return False, 'Read the saved document back to verify its contents'
    return True, ''


async def _run_tool(task_id: str, name: str, arguments: dict, token: str | None, approval_id: str = '') -> dict:
    task = tasks.get_task(task_id)
    if task is None:
        raise LookupError('Task not found')
    ctx = {'task_id': task_id, 'project_id': task['project_id'], 'kind': task['kind'],
           'run_token': token, 'approval_id': approval_id, 'agent_run': True}
    tasks.increment_calls(task_id)
    tasks.event(task_id, 'tool_started', f'Running {name}', {'tool': name, 'action_key': _action_key(name, arguments)})
    result = await execute(name, arguments, ctx)
    detail = {'tool': name, 'result': result, 'action_key': _action_key(name, arguments)}
    if name in REPLAY_CONTEXT_TOOLS:
        detail['arguments'] = arguments
    tasks.event(task_id, 'tool_result', f'{name} reused an existing document' if result.get('reused') and name in ('save_document', 'save_research_report') else f'{name} finished', detail)
    if name in CHECK_TOOLS and not result.get('passed'):
        tasks.event(task_id, 'retry', 'Project check failed. Inspect its output and repair the cause before rerunning.',
                    {'tool': name, 'command': result.get('command'), 'exit_code': result.get('exit_code')})
    return result


async def run_task(task_id: str, approved_action: dict | None = None, run_token: str | None = None) -> None:
    started = time.monotonic()
    failures = 0
    ready_to_summarize = False
    async def bounded(operation, *args):
        remaining = MAX_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            raise TimeoutError('Task exceeded its execution limit')
        try:
            return await asyncio.wait_for(operation(*args), timeout=remaining)
        except TimeoutError as exc:
            if time.monotonic() - started >= MAX_SECONDS:
                raise TimeoutError('Task exceeded its execution limit') from exc
            raise

    try:
        task = tasks.get_task(task_id)
        if task is None or task['status'] in ('cancelled', 'completed', 'failed', 'awaiting_approval', 'awaiting_input'):
            return
        if run_token is not None and task['run_token'] != run_token:
            return
        # Recover the consecutive tool-failure counter after cooldown or restart.
        for event in reversed(task['events']):
            if event['kind'] == 'resumed' or (event['kind'] == 'tool_result' and not event['detail'].get('result', {}).get('reused')):
                break
            failures += event['kind'] == 'tool_error' or (event['kind'] == 'tool_result' and event['detail'].get('result', {}).get('reused', False))
        if task['scope'].get('mac_control', {}).get('action'):
            await mac_control.run_direct(task)
            return
        if task['scope'].get('file_organization'):
            await file_organizer.run(task, run_token)
            return
        max_calls = 40 if task['scope'].get('autonomy') in ('trusted', 'workspace') else MAX_TOOL_CALLS
        max_failures = 4 if task['kind'] == 'research' else MAX_FAILURES
        if task['kind'] == 'research':
            max_calls = RESEARCH_CALL_LIMITS.get(task['scope'].get('research_depth'), MAX_TOOL_CALLS)
        if not task['plan']:
            tasks.set_status(task_id, 'planning', step='Creating a plan')
            tasks.event(task_id, 'planning', 'Creating a plan')
            try:
                plan = await bounded(agent_provider.make_plan, task)
            except ValueError as exc:
                raise ProviderError('invalid_decision', 'The AI returned an invalid plan. Retrying from the checkpoint.', time.time() + 5) from exc
            current = tasks.get_task(task_id)
            if current is None or current['status'] != 'planning' or (run_token and current['run_token'] != run_token):
                return
            tasks.set_status(task_id, 'running', step=plan[0], plan=plan)
            tasks.event(task_id, 'plan', 'Plan ready', {'steps': plan})
        else:
            tasks.set_status(task_id, 'running', step='Continuing task')
        if task['kind'] in ('browser', 'research') and approved_action is None and task_id not in browser_agent.manager.sessions:
            previous = [event['detail'].get('result') for event in task['events']
                        if event['kind'] == 'tool_result' and event['detail'].get('tool') in ('browser_open', 'browser_click_link')]
            if previous and isinstance(previous[-1], dict) and previous[-1].get('url'):
                try:
                    await bounded(browser_agent.open_page, task_id, previous[-1]['url'])
                    tasks.event(task_id, 'browser_recovered', 'Reopened last verified page; unsent drafts need review', {'url': previous[-1]['url']})
                except Exception:
                    tasks.event(task_id, 'retry', 'Could not reopen the last browser page. Choose a fresh source.')
        if approved_action:
            try:
                if task['tool_calls'] >= max_calls:
                    raise RuntimeError('Task reached its tool call limit')
                result = await bounded(_run_tool, task_id, approved_action['tool_name'], approved_action['arguments'],
                              run_token, approved_action['id'])
                tasks.mark_approval_executed(approved_action['id'], True)
                if approved_action['tool_name'] in ('mac_shortcut', 'mac_type_text', 'mac_click_button') and result.get('dispatched') and not result.get('verified'):
                    tasks.set_status(task_id, 'completed', step='Dispatched; outcome unverified',
                                     result=result.get('message', 'Mac action dispatched.') + ' Review the application before repeating the action.')
                    tasks.event(task_id, 'completed', 'Mac action dispatched; observable outcome remains unverified')
                    return
            except asyncio.CancelledError:
                tasks.mark_approval_executed(approved_action['id'], False)
                raise
            except Exception as exc:
                tasks.mark_approval_executed(approved_action['id'], False)
                name = approved_action['tool_name']
                if name not in CHECK_TOOLS:
                    raise
                tasks.event(task_id, 'tool_error', f'Approved check could not run: {exc}', {'tool': name})
                tasks.event(task_id, 'retry', 'Diagnose the failed check before requesting approval again')
        while True:
            task = tasks.get_task(task_id)
            if task is None or task['status'] != 'running' or (run_token and task['run_token'] != run_token):
                return
            if time.monotonic() - started > MAX_SECONDS:
                raise TimeoutError('Task exceeded its execution limit')
            if MAX_SECONDS >= 60 and time.monotonic() - started > MAX_SECONDS - 35:
                slices = sum(event['kind'] == 'provider_deferred' and event['detail'].get('provider') == 'local' for event in task['events'])
                if slices < 5:
                    tasks.defer_provider(task_id, run_token, time.time() + 1, 'Saved a work checkpoint; continuing automatically.',
                                         'local', scheduled=True, state='time_slice')
                    return
            task['max_tool_calls'] = max_calls
            task['can_finish'], task['completion_blocker'] = verify_completion(task)
            if task['tool_calls'] >= max_calls:
                if task['can_finish']:
                    task['delivery_only'] = 'finish_task'
                elif task['tool_calls'] == max_calls and task['completion_blocker'] == 'Read the saved document back to verify its contents':
                    task['delivery_only'] = 'read_workspace_file'
                elif (task['kind'] == 'research' and task['tool_calls'] == max_calls and not workspace.list_documents(task_id)
                      and sum(bool(source['content']) for source in research.list_sources(task_id)) >= 2):
                    # Reserve one bounded report-writing action after exploration;
                    # retrieval and other tools remain unavailable at the limit.
                    task['delivery_only'] = 'save_research_report'
                else:
                    raise RuntimeError('Task reached its tool call limit')
            ready_to_summarize = task['kind'] in ('coding', 'research') and task['can_finish']
            last_execution_event = next((event for event in reversed(task['events'])
                                         if event['kind'] in ('tool_result', 'tool_error', 'provider_deferred')), None)
            previous_action = last_execution_event['detail'].get('action') if last_execution_event and last_execution_event['kind'] == 'provider_deferred' else None
            replaying_search = bool(previous_action and previous_action.get('tool') == 'search_web' and not task.get('delivery_only'))
            if task.get('completion_blocker') == 'Read the saved document back to verify its contents':
                results = [event for event in task['events'] if event['kind'] == 'tool_result']
                path = _pending_readback(results, _saved_documents(results))
                action = {'action': 'tool', 'tool': 'read_workspace_file', 'arguments': {'path': path},
                          'summary': 'Verify the saved document by reading it back'}
            elif replaying_search:
                action = previous_action
            else:
                try:
                    action = await bounded(agent_provider.next_action, task)
                except ValueError as exc:
                    raise ProviderError('invalid_decision', 'The AI returned an invalid decision. Retrying from the checkpoint.', time.time() + 5) from exc
            ready_to_summarize = False
            current = tasks.get_task(task_id)
            if current is None or current['status'] != 'running' or (run_token and current['run_token'] != run_token):
                return
            if task.get('delivery_only') and not (
                (task['delivery_only'] == 'finish_task' and action['action'] == 'final') or
                (task['delivery_only'] == 'read_workspace_file' and action['action'] == 'tool'
                 and action['tool'] == 'read_workspace_file') or
                (task['delivery_only'] == 'save_research_report' and action['action'] == 'tool'
                 and action['tool'] == 'save_research_report')
            ):
                raise RuntimeError('Task reached its tool call limit; only report delivery remains available')
            if action['action'] == 'clarify':
                tasks.request_clarification(task_id, run_token, action['question'], action['recommended'])
                return
            if action['action'] == 'replan':
                revisions = [event for event in task['events'] if event['kind'] == 'replanned']
                if len(revisions) >= 3 or (revisions and not any(
                    event['kind'] in ('tool_result', 'tool_error') and event['id'] > revisions[-1]['id']
                    for event in task['events']
                )):
                    raise RuntimeError('Plan kept changing without enough execution progress')
                tasks.set_status(task_id, 'running', step=action['plan'][0], plan=action['plan'])
                tasks.event(task_id, 'replanned', action['summary'], {'steps': action['plan']})
                continue
            if action['action'] == 'final':
                valid, reason = verify_completion(task)
                if not valid:
                    if not any(event['kind'] == 'verification_failed' for event in task['events']):
                        tasks.event(task_id, 'verification_failed', reason)
                        continue
                    raise RuntimeError(f'Completion not verified: {reason}')
                tasks.set_status(task_id, 'completed', step='Verified complete', result=action['summary'])
                tasks.event(task_id, 'completed', 'Task completed and verified', {'result': action['summary']})
                return
            name, arguments = action['tool'], action['arguments']
            fingerprint = _action_key(name, arguments)
            try:
                if name not in {item['name'] for item in catalog(task['kind'])}:
                    raise ValueError('Model selected an unavailable tool')
                if not scope_allows(task, name):
                    raise PermissionError('Project edits are outside this inspection task')
                TOOLS[name].schema.model_validate(arguments)
                if name.startswith('mac_'):
                    mac_control.validate_action(task['scope']['mac_control']['app'], name.removeprefix('mac_'), arguments)
                recent = [event for event in reversed(task['events']) if event['kind'] in ('tool_result', 'tool_error')]
                resumed_source_read = bool(recent and name == 'fetch_page' and any(
                    event['kind'] == 'resumed' and event['id'] > recent[0]['id'] for event in task['events']
                ))
                if recent and recent[0]['detail'].get('failed_action') == fingerprint and not resumed_source_read:
                    raise ValueError('Repeated failed action. Use another approach or report the blocker.')
                if recent and recent[0]['detail'].get('action_key') == fingerprint:
                    raise ValueError('This exact tool action already returned a result. Use its output or choose a different action.')
                if name in ('create_personal_task', 'schedule_reminder', 'save_document', 'save_research_report') and any(
                    event['kind'] == 'tool_result' and event['detail'].get('action_key') == fingerprint for event in recent
                ):
                    raise ValueError('This saved action already succeeded earlier in the task. Reuse the recorded result.')
                tasks.set_status(task_id, 'running', step=action['summary'])
                tasks.event(task_id, 'retry' if replaying_search else 'tool_requested', action['summary'], {'tool': name})
                if requires_approval(task, name):
                    tasks.request_approval(task_id, name, arguments)
                    return
                result = await bounded(_run_tool, task_id, name, arguments, run_token)
                if name in ('save_document', 'save_research_report') and result.get('reused'):
                    # Replaying an artifact does not count as new progress.
                    failures += 1
                    if failures >= max_failures:
                        raise ValueError('The existing artifact was reused repeatedly without new progress. Finish with the saved evidence.')
                else:
                    failures = 0
            except (Exception) as exc:
                failures += 1
                if isinstance(exc, research.SearchRejected):
                    if exc.retry_after is not None and (exc.state == 'rate_limited' or (exc.provider in ('searxng', 'mwmbl') and exc.state in ('unavailable', 'timeout'))):
                        last_search = max((event['id'] for event in task['events'] if event['kind'] == 'tool_result'
                                           and event['detail'].get('tool') == 'search_web'), default=0)
                        deferrals = sum(event['kind'] == 'provider_deferred' and event['id'] > last_search
                                        and event['detail'].get('provider') == exc.provider for event in task['events'])
                        if deferrals < 4:
                            tasks.defer_provider(task_id, run_token, time.time() + max(1, exc.retry_after, 5 * 2 ** deferrals),
                                                 str(exc) + ' Task saved; resumes automatically.', exc.provider, state=exc.state,
                                                 action=action if name == 'search_web' else None)
                            return
                    if exc.state in ('access_denied', 'quota_limited', 'rate_limited', 'budget', 'configuration') or (exc.provider in ('searxng', 'mwmbl') and exc.state in ('unavailable', 'timeout')):
                        tasks.set_status(task_id, 'failed', step='Web research provider blocked', error=str(exc))
                        tasks.event(task_id, 'failed', str(exc), {'provider': exc.provider, 'provider_state': exc.state,
                                                                 'http_status': exc.status, 'retry_after': exc.retry_after})
                        return
                message = (str(exc) if isinstance(exc, ValueError) else 'Browser action failed; inspect the page and retry')[:300] if name.startswith('browser_') else str(exc)[:300]
                detail = {'tool': name, 'error': message, 'failed_action': fingerprint}
                if name == 'save_research_report' and isinstance(arguments.get('claims'), list):
                    detail['uncertain_claims'] = [claim.get('claim', '')[:300] for claim in arguments['claims'][:12]
                                                  if isinstance(claim, dict) and claim.get('status') == 'uncertain' and isinstance(claim.get('claim'), str)]
                tasks.event(task_id, 'tool_error', f'{name} failed: {message}', detail)
                if failures >= max_failures:
                    raise RuntimeError(f'Tool failed repeatedly: {message}') from exc
                tasks.event(task_id, 'retry', f'Reconsidering after {name} failed', {'tool': name, 'attempt': failures})
    except asyncio.CancelledError:
        current = tasks.get_task(task_id)
        if current and current['status'] in ('running', 'planning') and current['run_token'] == run_token:
            tasks.recover_running_task(task_id, run_token)
        raise
    except ProviderError as exc:
        task = tasks.get_task(task_id)
        if task and task['status'] in ('running', 'planning') and task['run_token'] == run_token:
            if ready_to_summarize and verify_completion(task)[0]:
                checks = sorted({event['detail']['result'].get('command') for event in task['events']
                                 if event['kind'] == 'tool_result' and event['detail'].get('tool') in CHECK_TOOLS
                                 and event['detail'].get('result', {}).get('passed') and event['detail']['result'].get('command')})
                names = [doc['name'] for doc in workspace.list_documents(task_id)]
                summary = 'Cado independently verified the recorded task deliverables.'
                if checks:
                    summary += ' Passing checks: ' + ', '.join(checks) + '.'
                if names:
                    summary += ' Saved reports: ' + ', '.join(names) + '.'
                summary += ' The AI final summary was unavailable; review the recorded evidence for details.'
                if tasks.set_status(task_id, 'completed', step='Verified from execution evidence', result=summary, error='', expected_run_token=run_token):
                    tasks.event(task_id, 'fallback', 'AI final summary unavailable; independent verification passed', {'provider':'groq','provider_state':exc.state,'local_summary':True})
                    tasks.event(task_id, 'completed', 'Task completed from recorded execution evidence', {'result':summary})
                return
            if not _provider_deferral(task, run_token, exc):
                message = str(exc) if not exc.retry_at else 'The AI service repeatedly rate-limited this task. Review AI connection status before retrying.'
                tasks.set_status(task_id, 'failed', step='Model request blocked', error=message)
                tasks.event(task_id, 'failed', message, {'provider_state': exc.state})
    except (Exception) as exc:
        task = tasks.get_task(task_id)
        if task and task['status'] not in ('cancelled', 'paused'):
            error = ('Browser action failed; inspect the page and retry' if task['kind'] == 'browser' and not isinstance(exc, (ValueError, RuntimeError)) else str(exc))[:500]
            tasks.set_status(task_id, 'failed', step='Stopped after error', error=workspace.redact_secrets(error))
            tasks.event(task_id, 'failed', error)
    finally:
        current = tasks.get_task(task_id)
        if current and task_id in browser_agent.manager.sessions and current['status'] != 'awaiting_approval':
            await browser_agent.manager.close(task_id)

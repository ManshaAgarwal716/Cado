"""A task's inspectable outcome, assembled from persisted execution records."""
from . import coding, research, tasks, workspace
from .agent_engine import verify_completion


def packet(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if task is None:
        raise LookupError('Task not found')
    events = task['events']
    results = [event for event in events if event['kind'] == 'tool_result']
    checks = []
    actions = []
    for event in results:
        tool = event['detail'].get('tool', '')
        result = event['detail'].get('result', {})
        action = {'event_id': event['id'], 'tool': tool, 'at': event['created_at']}
        if tool == 'search_web' and result.get('provider'):
            action['provider'] = result['provider']
            action['cached'] = result.get('cached', False)
            action['results'] = [{'url': item['url'], 'engines': item.get('engines', []), 'cached': item.get('cached', False), 'search_retrieved_at': item.get('search_retrieved_at'), 'upstream_warnings': item.get('upstream_warnings', [])} for item in result.get('results', [])]
        if tool == 'fetch_page' and result.get('retrieval_method'):
            action['retrieval_method'] = result['retrieval_method']
            action['retrieved_at'] = result.get('retrieved_at')
            action['cached'] = result.get('cached', False)
            if result.get('extraction_note'):
                action['extraction_note'] = result['extraction_note']
        if tool in ('save_document', 'save_research_report'):
            action.update(document_id=result.get('id'), reused=result.get('reused', False),
                          content_matches=result.get('content_matches', True), revised=result.get('revised', False))
        actions.append(action)
        if tool in ('run_tests', 'run_project_check', 'install_locked_node'):
            checks.append({'event_id': event['id'], 'command': result.get('command'), 'argv': result.get('argv'),
                           'exit_code': result.get('exit_code'), 'passed': result.get('passed') is True,
                           'timed_out': result.get('timed_out', False), 'output': result.get('output', '')})
    verified, reason = verify_completion(task)
    passed = task['status'] == 'completed' and verified
    if verified and not passed:
        reason = task['error'] or 'Recorded checks pass, but the task has not completed.'
    sources = research.list_sources(task_id)
    documents = workspace.list_documents(task_id)
    changes = coding.list_changes(task_id)
    usage = [event['detail'] for event in events if event['kind'] == 'model_usage']
    outcome = task['status']
    if outcome == 'completed':
        outcome = 'verified' if verified else 'partial'
    elif outcome == 'failed':
        provider_block = any(event['kind'] == 'failed' and event['detail'].get('provider_state')
                             in ('missing_key', 'invalid_key', 'access_denied', 'configuration', 'quota_limited', 'rate_limited', 'budget')
                             for event in events)
        if provider_block or any(word in task['error'] for word in ('not configured', 'budget', 'approval', 'needs manual review')):
            outcome = 'blocked'
        elif documents or any(change['status'] == 'applied' for change in changes) or any(event['kind'] == 'organizer_file' for event in events):
            outcome = 'partial'
    return {
        'task_id': task_id, 'goal': task['goal'], 'kind': task['kind'],
        'scope': {'project_id': task['project_id'], 'tool_catalog': task['kind'], **task['scope']},
        'status': task['status'], 'outcome': outcome, 'plan': task['plan'], 'result': task['result'],
        'started_at': task['started_at'], 'completed_at': task['completed_at'],
        'provider_resume_at': task['provider_resume_at'],
        'verification': {'passed': passed, 'reason': reason if not passed else ''},
        'actions': actions, 'checks': checks,
        'file_copies': [copy for event in results if event['detail'].get('tool') == 'copy_local_files'
                        for copy in event['detail'].get('result', {}).get('copies', [])],
        'mac_actions': [{'tool': event['detail']['tool'], **event['detail'].get('result', {})}
                        for event in results if event['detail'].get('tool', '').startswith('mac_')],
        'file_moves': [event['detail'] for event in events if event['kind'] == 'organizer_file'] + [
            move for event in results if event['detail'].get('tool') == 'move_local_files'
            for move in event['detail'].get('result', {}).get('moves', [])],
        'sources': [{'title': item['title'], 'url': item['url'],
                     'retrieved_at': item['retrieved_at'], 'page_retrieved': bool(item['content'])}
                    for item in sources],
        'documents': [{'id': item['id'], 'name': item['name'], 'path': item['path']}
                      for item in documents],
        'changes': [{'id': item['id'], 'status': item['status'], 'diff': item['diff']}
                    for item in changes],
        'errors': [{'event_id': event['id'], 'message': event['summary'],
                    **{key: event['detail'][key] for key in ('provider_state', 'provider', 'http_status', 'retry_after') if key in event['detail']}}
                   for event in events if event['kind'] in ('tool_error', 'failed', 'verification_failed')],
        'recovery': [{'event_id': event['id'], 'message': event['summary'],
                      **{key: event['detail'][key] for key in ('provider', 'retry_at') if key in event['detail']}}
                     for event in events if event['kind'] in ('retry', 'browser_recovered', 'resumed', 'auto_recovered', 'replanned', 'provider_deferred', 'fallback')],
        'clarifications': [{'event_id': event['id'], 'kind': event['kind'], **event['detail']}
                           for event in events if event['kind'] in ('clarification_requested', 'clarification_answered')],
        'approvals': [{'id': item['id'], 'tool': item['tool_name'], 'status': item['status']}
                      for item in task['approvals']],
        'model_usage': usage,
        'interventions': sum(item['decided_at'] is not None and item['status'] not in ('expired','revoked')
                             for item in task['approvals']),
        'claims': [claim for event in results if event['detail'].get('tool') == 'save_research_report'
                   for claim in event['detail'].get('result', {}).get('claims', [])],
        'limitations': [reason] if not passed and reason else
                       (['Excerpt presence and basic numeric/topic consistency are checked. Factual accuracy and interpretation require review.']
                        if task['kind'] == 'research' else []) + (['The model final summary was unavailable; independent execution verification and a local summary were recorded.']
                        if any(event['kind'] == 'fallback' and event['detail'].get('local_summary') for event in events) else []),
    }

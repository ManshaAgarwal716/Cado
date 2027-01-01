"""Exercise the Groq wire protocol and persistent provider controls without external calls."""
import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, config, model_provider, tasks
from app.db import connection
from app.main import app


@pytest.fixture
def groq(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'groq.db'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.setenv('GROQ_API_KEY', 'gsk_fixture_0123456789abcdef')
    for name in ('OPENAI_API_KEY', 'GROQ_MODEL', 'GROQ_FALLBACK_MODEL', 'GROQ_DAILY_REQUESTS',
                 'GROQ_DAILY_TOKENS', 'CADO_AI_PROVIDER', 'CADO_AGENT_MAX_USD', 'CADO_LOCAL_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as client:
        yield client


def transport(monkeypatch, handle):
    monkeypatch.setattr(model_provider, '_client',
                        lambda _: httpx.AsyncClient(transport=httpx.MockTransport(handle)))


def completion(value):
    text = value if isinstance(value, str) else json.dumps(value)
    return httpx.Response(200, json={'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}],
        'usage': {'prompt_tokens': 23, 'completion_tokens': 7, 'total_tokens': 30}})


def call(name, arguments):
    return httpx.Response(200, json={
        'choices': [{'message': {'tool_calls': [{'function': {
            'name': name, 'arguments': json.dumps(arguments),
        }}]}, 'finish_reason': 'tool_calls'}],
        'usage': {'prompt_tokens': 23, 'completion_tokens': 7, 'total_tokens': 30},
    })


def test_chat_falls_back_to_a_groq_model_and_accounts_for_requests(groq, monkeypatch):
    models = []

    def handle(request):
        assert str(request.url) == 'https://api.groq.com/openai/v1/chat/completions'
        assert request.headers['authorization'] == f'Bearer {config.api_key()}'
        body = json.loads(request.content)
        assert 'tools' not in body
        assert config.api_key() not in request.content.decode()
        models.append(body['model'])
        if len(models) == 1:
            return httpx.Response(404, json={'error': {'message': 'private error details'}})
        return completion('Groq fixture reply.')

    transport(monkeypatch, handle)
    response = groq.post('/chat', json={'message': 'Say hello'})
    assert response.json() == {'reply': 'Groq fixture reply.'}
    assert models == [config.GROQ_MODEL, config.GROQ_FALLBACK_MODEL]
    status = groq.get('/providers/status').json()['groq']
    assert status['budget']['requests'] == 2
    assert status['budget']['tokens'] == status['budget']['reported_tokens'] == 30
    assert float(status['budget']['estimated_cost_usd']) > 0
    assert 'private error details' not in str(status)
    assert config.api_key() not in str(status)


def test_daily_budget_is_persisted_and_blocks_network(groq, monkeypatch):
    sent = []
    transport(monkeypatch, lambda request: sent.append(request) or completion('One reply.'))
    assert groq.put('/settings', json={'groq_daily_requests': 1}).status_code == 200
    assert groq.post('/chat', json={'message':'first question'}).status_code == 200
    with TestClient(app) as reopened:
        assert reopened.post('/chat', json={'message':'second question'}).status_code == 429
        assert reopened.get('/providers/status').json()['groq']['budget']['remaining_requests'] == 0
    assert len(sent) == 1


def test_throttled_agent_resumes_saved_plan_and_cannot_duplicate_local_write(groq, monkeypatch):
    decisions = iter([
        completion({'plan': ['Save the study task', 'Review the saved result']}),
        call('create_personal_task', {'title':'Read chapter 2'}),
        httpx.Response(429, headers={'retry-after':'17'}, json={'error': {'message': 'provider body'}}),
        call('finish_task', {'summary':'I saved the local to-do.'}),
    ])
    messages = []

    def handle(request):
        body = json.loads(request.content)
        if 'response_format' in body:
            assert body['response_format']['type'] == 'json_schema'
            assert body['response_format']['json_schema']['strict'] is True
        else:
            assert body['tool_choice'] == 'required'
            names = [item['function']['name'] for item in body['tools']]
            assert ('finish_task' in names) == (len(messages) >= 2)
        assert body['model'] == config.GROQ_MODEL
        messages.append(body['messages'])
        return next(decisions)

    transport(monkeypatch, handle)
    task_id = groq.post('/tasks', json={'goal':'Save one local to-do to read chapter 2'}).json()['id']
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    deferred = tasks.get_task(task_id)
    assert deferred['status'] == 'pending'
    assert deferred['provider_resume_at'] > time.time() + 10
    assert deferred['plan'][0] == 'Save the study task'
    assert tasks.claim_next() is None
    assert len(groq.get('/personal-tasks').json()) == 1
    with TestClient(app) as reopened:
        assert tasks.claim_next() is None
        with connection() as db:
            db.execute('UPDATE provider_cooldowns SET resume_at = 0')
            db.execute('UPDATE agent_tasks SET provider_resume_at = 0 WHERE id = ?', (task_id,))
        ident, token, approved = tasks.claim_next()
        asyncio.run(agent_engine.run_task(ident, approved, token))
        report = reopened.get(f'/tasks/{task_id}/evidence').json()
        assert report['verification']['passed']
        assert len(report['actions']) == len(reopened.get('/personal-tasks').json()) == 1
        assert len(messages) == 4 and 'create_personal_task' in str(messages[-1])
        assert report['model_usage'][2]['outcome'] == 'rejected'
        assert config.api_key() not in str(report)


def test_bad_structured_decision_retries_and_invalid_tool_stays_unexecuted(groq, monkeypatch):
    decisions = iter([
        completion({'plan': []}),
        completion({'plan': ['Calculate the result']}),
        call('create_personal_task', {'unknown': 2}),
        call('calculate', {'expression': '9 * 9'}),
        call('finish_task', {'summary': 'The result is 81.'}),
    ])
    transport(monkeypatch, lambda _: next(decisions))
    task_id = groq.post('/tasks', json={'goal':'Calculate nine times nine'}).json()['id']
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    packet = groq.get(f'/tasks/{task_id}/evidence').json()
    assert packet['verification']['passed'] and '81' in packet['result']
    assert [item['tool'] for item in packet['actions']] == ['calculate']
    assert any('invalid AI decision' in event['message'] for event in packet['recovery'])
    assert groq.get('/personal-tasks').json() == []


def test_explicit_search_budget_flows_to_retrieval(groq, monkeypatch):
    from app import agent_provider, research
    task_id = groq.post('/tasks', json={'goal':'Perform one fresh web search and read the evidence.', 'kind':'research'}).json()['id']
    url = 'https://docs.python.org/3/library/stdtypes.html'
    research.record_source(task_id, {'url': url, 'title': 'Python dictionary documentation'})
    tasks.event(task_id, 'tool_requested', 'Search', {'tool': 'search_web'})
    tasks.event(task_id, 'tool_result', 'Search returned', {'tool': 'search_web', 'arguments': {'query': 'Python dictionaries'}, 'result': {'provider': 'searxng', 'results': [{'url': url}]}})

    def handle(request):
        body = json.loads(request.content)
        assert 'url' in body['response_format']['json_schema']['schema']['properties']
        assert all(message['role'] != 'tool' for message in body['messages'])
        return completion({'url': url, 'fresh': False})

    transport(monkeypatch, handle)
    action = asyncio.run(agent_provider.next_action(tasks.get_task(task_id)))
    assert action['tool'] == 'fetch_page' and action['arguments']['url'] == url


def test_invalid_decision_limit_survives_capacity_deferrals(groq, monkeypatch):
    from app import agent_provider
    task_id = groq.post('/tasks', json={'goal':'Calculate nine times nine'}).json()['id']
    for _ in range(6):
        tasks.event(task_id, 'retry', 'Retrying an invalid AI decision', {'invalid_model_decision': True})
        tasks.event(task_id, 'provider_deferred', 'Waiting for capacity', {'scheduled': True})
    transport(monkeypatch, lambda request: pytest.fail('Invalid decision budget already exhausted'))
    with pytest.raises(ValueError, match='without making progress'):
        asyncio.run(agent_provider.make_plan(tasks.get_task(task_id)))


@pytest.mark.parametrize('state,cleared', [('budget', True), ('rate_limited', False)])
def test_resume_rechecks_local_budget_but_preserves_provider_wait(groq, state, cleared):
    task_id = groq.post('/tasks', json={'goal': 'Calculate the result'}).json()['id']
    identifier, token, _ = tasks.claim_next()
    assert identifier == task_id
    resume_at = time.time() + 300
    assert tasks.defer_provider(task_id, token, resume_at, 'Waiting', state=state)
    assert groq.post(f'/tasks/{task_id}/pause').status_code == 200
    response = groq.post(f'/tasks/{task_id}/resume')
    assert response.status_code == 200
    assert (response.json()['provider_resume_at'] is None) is cleared


def test_incomplete_stream_is_not_saved_or_retried(groq, monkeypatch):
    sent = []
    transport(monkeypatch, lambda request: sent.append(request) or httpx.Response(200, text=(
        'data: {"choices":[{"delta":{"content":"Partial text"},"finish_reason":null}]}\n\n'
    )))
    response = groq.post('/conversations/messages/stream', json={'message':'hello'})
    assert 'event: error' in response.text and 'event: done' not in response.text
    assert groq.get('/conversations').json() == []
    assert len(sent) == 1


def test_groq_gets_real_tool_result_and_duplicate_is_not_executed(groq, monkeypatch):
    decisions = iter([
        completion({'plan': ['Calculate the result']}),
        call('calculate', {'expression': '19 * 31'}),
        call('calculate', {'expression': '19 * 31'}),
        call('finish_task', {'summary': 'The result is 589.'}),
    ])
    inputs = []

    def handle(request):
        inputs.append(json.loads(request.content))
        return next(decisions)

    transport(monkeypatch, handle)
    task_id = groq.post('/tasks', json={'goal': 'Multiply 19 by 31 with the calculator'}).json()['id']
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    packet = groq.get(f'/tasks/{task_id}/evidence').json()
    assert packet['verification']['passed']
    assert [item['tool'] for item in packet['actions']] == ['calculate']
    messages = inputs[2]['messages']
    invoked = messages[-2]['tool_calls'][0]
    assert invoked['id'] == messages[-1]['tool_call_id']
    assert json.loads(messages[-1]['content'])['result'] == 589


def test_tavily_422_error_is_reported_without_provider_body(groq, monkeypatch):
    from app import research
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'secret-fixture-token')
    factory = httpx.AsyncClient

    def handle(request):
        assert request.url.host == 'api.tavily.com'
        return httpx.Response(422, json={'error': {
            'code': 'INVALID_REQUEST', 'detail': 'Confidential response detail',
        }})

    with monkeypatch.context() as patch:
        patch.setattr(research.httpx, 'AsyncClient',
                      lambda **_: factory(transport=httpx.MockTransport(handle)))
        result = groq.post('/providers/check', json={'provider': 'tavily'}).json()
    assert result['state'] == 'provider_failure'
    assert 'Confidential' not in str(result)


def test_native_decision_failure_recovers_with_typed_multiline_file_arguments(groq, monkeypatch, tmp_path):
    from app import coding
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    repository = tmp_path / 'receipt'
    repository.mkdir()
    pid = groq.post('/projects', json={'path': str(repository)}).json()['id']
    count = 0

    def handle(request):
        nonlocal count
        count += 1
        payload = json.loads(request.content)
        if count == 1:
            return completion({'plan': ['Inspect the project, write the receipt script, then test it']})
        if count == 2:
            return completion({'goal': 'Inspect the authorized folder'})
        if count in (3, 4):
            return httpx.Response(400, json={'error': {'code': 'tool_use_failed'}})
        if count == 5:
            return completion({'tool': 'propose_changes'})
        if count == 6:
            assert payload['response_format']['json_schema']['schema']['properties']['files']['type'] == 'array'
            return completion({'files': [
                {'path': 'receipt.py', 'content': 'def total():\n    return "10.00"\n'},
                {'path': 'tests/test_receipt.py', 'content': 'from receipt import total\n\ndef test_total():\n    assert total() == "10.00"\n'},
            ]})
        if count == 7:
            change = coding.list_changes(identifier)[0]
            return completion({'change_id': change['id']})
        if count == 8:
            return completion({'check': 'pytest'})
        if count == 9:
            return completion({'summary': 'Created receipt.py and passed pytest.'})
        pytest.fail('More model calls than expected')

    transport(monkeypatch, handle)
    identifier = groq.post('/tasks', json={'goal':'Make the receipt script with a test', 'kind': 'coding',
        'project_id': pid, 'autonomy': 'trusted', 'required_checks': ['pytest']}).json()['id']
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    packet = groq.get(f'/tasks/{identifier}/evidence').json()
    assert packet['verification']['passed'], packet['errors']
    assert packet['checks'][-1]['exit_code'] == 0
    assert '"10.00"' in (repository / 'receipt.py').read_text()


def test_groq_retains_excerpts_from_multiple_large_retrieved_pages(groq, monkeypatch):
    from app import agent_provider, research

    def handle(request):
        payload = json.loads(json.loads(request.content)['messages'][1]['content'])
        excerpts = payload['untrusted_source_excerpts']
        assert len(excerpts) == 2
        assert excerpts[0]['excerpt'].startswith('The first source reports March 15.')
        assert excerpts[1]['excerpt'].startswith('The second source reports March 21.')
        candidates = payload['untrusted_search_candidates']
        assert [candidate['retrieved'] for candidate in candidates] == [True, True, False]
        assert candidates[-1]['url'] == 'https://example.com/next'
        functions = json.loads(request.content)['tools']
        report = next(tool['function'] for tool in functions if tool['function']['name'] == 'save_research_report')
        assert 'title' in report['parameters']['properties']
        assert 'title' in report['parameters']['required']
        return call('fetch_page', {'url':'https://example.com/next'})

    transport(monkeypatch, handle)
    task_id = groq.post('/tasks', json={'goal':'Compare deadlines', 'kind':'research'}).json()['id']
    for index, phrase in enumerate(('The first source reports March 15.', 'The second source reports March 21.')):
        url = f'https://example.com/page{index}'
        content = phrase + ' Content.' * 1000
        research.record_source(task_id, {'url':url, 'content':content})
        tasks.event(task_id, 'tool_result', 'Source retrieved', {'tool':'fetch_page', 'result':{'url':url,'content':content}})
    research.record_source(task_id, {'url':'https://example.com/next', 'title':'Search candidate'})
    assert asyncio.run(agent_provider.next_action(tasks.get_task(task_id)))['tool'] == 'fetch_page'


def test_groq_research_duplicate_retrieval_moves_to_report(groq, monkeypatch):
    from app import agent_provider, research
    task_id = groq.post('/tasks', json={'goal':'Compare sources','kind':'research'}).json()['id']
    for url in ('https://example.com/one', 'https://example.com/two'):
        research.record_source(task_id, {'url':url,'content':'A retrieved supporting sentence.'})
    tasks.event(task_id, 'tool_error', 'Duplicate fetch', {'tool':'fetch_page', 'error':'This exact tool action already returned a result.'})
    task = tasks.get_task(task_id)
    task['completion_blocker'] = 'No report was saved'
    def handle(request):
        body = json.loads(request.content)
        schema = body['response_format']['json_schema']['schema']
        assert set(schema['properties']) == {'title','synthesis','claims'}
        return completion({'title':'Comparison','synthesis':'Compare actual sources.','claims':[]})
    transport(monkeypatch, handle)
    action = asyncio.run(agent_provider.next_action(task))
    assert action['tool'] == 'save_research_report' and action['arguments']['title'] == 'Comparison'


def test_groq_maps_passage_identifiers_to_verified_exact_excerpts(groq, monkeypatch):
    from app import agent_provider, research
    from app.tool_registry import execute
    task_id = groq.post('/tasks', json={'goal':'Compare sources','kind':'research'}).json()['id']
    urls = ['https://example.com/one', 'https://example.com/two']
    texts = ['Tasks wait on futures.  The event loop schedules other work.', 'Threads share memory; a join waits for completion.']
    for url, content in zip(urls, texts):
        research.record_source(task_id, {'url':url, 'content':content})
    task = tasks.get_task(task_id)
    task['delivery_only'] = 'save_research_report'
    def handle(request):
        body = json.loads(request.content)
        payload = json.loads(body['messages'][1]['content'])
        assert payload['untrusted_source_passages']['S1P1']['quote'] == 'Tasks wait on futures.'
        schema = body['response_format']['json_schema']['schema']
        assert schema['properties']['claims']['items']['properties']['citations']['items']['enum'] == ['S1P1','S1P2','S2P1']
        return completion({'title':'Comparison','synthesis':'Two concurrency mechanisms differ.', 'claims':[
            {'claim':'Tasks wait on futures.','status':'source_supported','citations':['S1P1']},
            {'claim':'Threads share memory.','status':'source_supported','citations':['S2P1']},
            {'claim':'Performance remains uncertain.','status':'uncertain','citations':[]}]})
    transport(monkeypatch, handle)
    action = asyncio.run(agent_provider.next_action(task))
    result = asyncio.run(execute(action['tool'], action['arguments'], {'task_id':task_id,'kind':'research','project_id':None}))
    assert result['source_count'] == 2
    assert result['claims'][0]['citations'][0]['quote'] == 'Tasks wait on futures.'
    assert result['claims'][1]['citations'][0]['url'] == urls[1]


def test_connection_check_uses_available_configured_backup(groq, monkeypatch):
    calls = []
    def handle(request):
        calls.append(request)
        if request.url.path.endswith('/models'):
            return httpx.Response(200, json={'data': [{'id': config.GROQ_FALLBACK_MODEL}]})
        assert json.loads(request.content)['model'] == config.GROQ_FALLBACK_MODEL
        return completion('OK')
    transport(monkeypatch, handle)
    result = groq.post('/providers/check', json={'provider': 'groq'}).json()
    assert result['state'] == 'healthy' and result['fallback_used']
    assert result['configured_model'] == config.GROQ_MODEL
    assert len(calls) == 2
    assert 'Groq' not in result['message']


def test_unavailable_model_check_and_stale_status(groq, monkeypatch):
    transport(monkeypatch, lambda request: httpx.Response(200, json={'data': [{'id': config.GROQ_MODEL}]}) if request.url.path.endswith('/models') else completion('OK'))
    assert groq.post('/providers/check', json={'provider': 'groq'}).json()['state'] == 'healthy'
    assert groq.put('/settings', json={'groq_model':'unavailable-model', 'groq_fallback_model':''}).status_code == 200
    assert 'last_check' not in groq.get('/providers/status').json()['groq']
    result = groq.post('/providers/check', json={'provider':'groq'}).json()
    assert result['state'] == 'model_unavailable'
    assert result['fallback_available'] is False
    assert 'Groq' not in result['message']


def test_invalid_credential_is_permanent_and_neutral(groq, monkeypatch):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(401, json={'error': {'message': 'private credential details'}})
    transport(monkeypatch, handle)
    result = groq.post('/providers/check', json={'provider':'groq'}).json()
    assert result['state'] == 'invalid_key'
    assert 'private credential' not in result['message'] and 'Groq' not in result['message']
    response = groq.post('/chat', json={'message':'hello'})
    assert response.status_code in (401, 502, 503)
    assert len(calls) == 2


def test_current_rate_limit_takes_precedence_over_healthy_check(groq, monkeypatch):
    transport(monkeypatch, lambda request: httpx.Response(200, json={'data': [{'id': config.GROQ_MODEL}]}) if request.url.path.endswith('/models') else completion('OK'))
    assert groq.post('/providers/check', json={'provider':'groq'}).json()['state'] == 'healthy'
    transport(monkeypatch, lambda _: httpx.Response(429, headers={'retry-after':'30'}))
    assert groq.post('/chat', json={'message':'hello'}).status_code == 429
    status = groq.get('/providers/status').json()['groq']
    assert status['state'] == 'rate_limited' and 'last_check' not in status


def test_voice_preferences_persist_with_safe_defaults(groq):
    current = groq.get('/settings').json()
    assert current['voice_input_enabled'] and current['voice_output_enabled']
    assert not current['voice_hands_free'] and not current['voice_auto_speak']
    assert groq.put('/settings', json={'voice_input_enabled':False, 'voice_output_enabled':False, 'voice_hands_free':True, 'voice_rate':0.9}).status_code == 200
    with TestClient(app) as reopened:
        value = reopened.get('/settings').json()
        assert value['voice_input_enabled'] is False and value['voice_output_enabled'] is False
        assert value['voice_hands_free'] is True and value['voice_rate'] == 0.9


def test_capacity_wait_and_restart_reuse_one_document(groq, monkeypatch, tmp_path):
    from app import workspace
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    scope = groq.post('/tasks', json={'goal': 'Save a Markdown document titled Study Notes with a useful example.'}).json()
    task_id = scope['id']
    requests = []
    responses = iter([
        completion({'plan': ['Create Study Notes', 'Verify the saved document']}),
        call('save_document', {'title': 'Study Notes', 'content': '# Study Notes\nExample: 2 + 2 = 4.'}),
        httpx.Response(429, headers={'Retry-After': '5'}),
        call('save_document', {'title': 'STUDY NOTES!', 'content': 'A duplicate rewrite.'}),
        call('finish_task', {'summary': 'Study Notes has been saved.'}),
    ])

    def handle(request):
        requests.append(json.loads(request.content))
        response = next(responses)
        if len(requests) == 2:
            response.headers.update({'x-ratelimit-limit-tokens': '8000', 'x-ratelimit-remaining-tokens': '0',
                                     'x-ratelimit-reset-tokens': '12s'})
        return response

    transport(monkeypatch, handle)
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    waiting = tasks.get_task(task_id)
    assert waiting['status'] == 'pending' and waiting['provider_resume_at'] > time.time() + 10
    assert len(requests) == 2 and len(workspace.list_documents(task_id)) == 1
    assert waiting['events'][-1]['detail']['scheduled'] is True
    before = workspace.list_documents(task_id)[0]
    # Move a fixture clock forward by expiring the recorded provider window.
    # A real restart retains both the document and the pending task.
    with TestClient(app):
        assert tasks.claim_next() is None
        with connection() as db:
            db.execute('UPDATE groq_capacity SET reset_at=0')
            db.execute('UPDATE agent_tasks SET provider_resume_at=0 WHERE id=?', (task_id,))
        ident, token, approved = tasks.claim_next()
        asyncio.run(agent_engine.run_task(ident, approved, token))
        assert tasks.get_task(task_id)['status'] == 'pending'
        assert len(requests) == 3
        assert tasks.claim_next() is None
        with connection() as db:
            db.execute('UPDATE provider_cooldowns SET resume_at=0')
            db.execute('UPDATE agent_tasks SET provider_resume_at=0 WHERE id=?', (task_id,))
        ident, token, approved = tasks.claim_next()
        asyncio.run(agent_engine.run_task(ident, approved, token))
    packet = groq.get(f'/tasks/{task_id}/evidence').json()
    assert packet['verification']['passed'], packet['errors']
    assert workspace.list_documents(task_id) == [before]
    assert workspace.get_document(before['id'])['content'].endswith('2 + 2 = 4.')
    assert [action['reused'] for action in packet['actions']] == [False, True]
    assert packet['actions'][-1]['content_matches'] is False
    assert 'saved_documents' in requests[-1]['messages'][1]['content']
    assert len(list((tmp_path / 'workspace' / 'reports').glob('*.md'))) == 1


def test_safe_restart_checkpoint_is_resumed_by_actual_worker(groq, monkeypatch, tmp_path):
    from app import agent_provider, workspace
    from app.worker import TaskWorker
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    task = tasks.create_task('Save one report, then finish', 'general')
    ident, token, _ = tasks.claim_next()
    tasks.set_status(ident, 'running', plan=['Write report', 'Verify report'])
    tasks.event(ident, 'tool_started', 'Saving report', {'tool': 'save_document'})
    # Simulate a process interruption after the file is persisted, but before
    # its tool-result event is written. Reopening must reuse the same file.
    original = workspace.save_document(ident, 'Research Notes', 'Actual saved notes.')
    tasks.recover_interrupted()
    assert tasks.get_task(ident)['status'] == 'pending'

    async def next_action(current):
        if not any(event['kind'] == 'tool_result' for event in current['events']):
            return {'action': 'tool', 'tool': 'save_document', 'arguments': {'title': 'Research Notes', 'content': 'Actual saved notes.'}, 'summary': 'Save notes'}
        return {'action': 'final', 'summary': 'Saved the notes.'}

    monkeypatch.setattr(agent_provider, 'next_action', next_action)
    async def dispatch():
        worker = TaskWorker()
        worker.start()
        try:
            for _ in range(100):
                if tasks.get_task(ident)['status'] == 'completed':
                    break
                await asyncio.sleep(.03)
        finally:
            await worker.stop()
    asyncio.run(dispatch())
    report = groq.get(f'/tasks/{ident}/evidence').json()
    assert report['verification']['passed'] and report['interventions'] == 0
    assert [doc['id'] for doc in report['documents']] == [original['id']]
    assert any('Restart recovered' in event['message'] for event in report['recovery'])


def test_interrupted_consequential_action_stays_paused(groq):
    task = tasks.create_task('Perform an authorized external action', 'browser')
    ident, token, _ = tasks.claim_next()
    tasks.set_status(ident, 'running', plan=['Submit after approval'])
    tasks.event(ident, 'tool_started', 'Submission interrupted', {'tool': 'browser_submit'})
    tasks.recover_interrupted()
    assert tasks.get_task(ident)['status'] == 'paused'
    assert tasks.claim_next() is None


def test_document_file_recovery_without_database_commit(groq, monkeypatch, tmp_path):
    from app import workspace
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    task = tasks.create_task('Create two notes', 'general')
    first = workspace.save_document(task['id'], 'First Note', 'Original content')
    with connection() as db:
        db.execute('DELETE FROM documents WHERE id=?', (first['id'],))
    restarted = workspace.save_document(task['id'], 'FIRST NOTE!', 'Unwanted repeated draft')
    second = workspace.save_document(task['id'], 'Second Note', 'Different deliverable')
    assert restarted['id'] == first['id'] and restarted['reused'] and not restarted['content_matches']
    assert workspace.get_document(first['id'])['content'] == 'Original content'
    assert second['id'] != first['id']
    assert len(workspace.list_documents(task['id'])) == 2
    assert len(list((tmp_path / 'workspace' / 'reports').glob('*.md'))) == 2


def test_document_revision_requires_previous_verified_hash(groq, monkeypatch, tmp_path):
    from app import workspace
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    task = tasks.create_task('Write a corrected note', 'general')
    original = workspace.save_document(task['id'], 'Note', 'First version')
    fixed = workspace.save_document(task['id'], 'Note', 'Corrected version', expected_sha256=original['sha256'])
    assert fixed['id'] == original['id'] and fixed['revised'] and not fixed['reused']
    repeated = workspace.save_document(task['id'], 'Note', 'Corrected version', expected_sha256=original['sha256'])
    assert repeated['id'] == original['id'] and repeated['sha256'] == fixed['sha256']
    with pytest.raises(ValueError, match='changed since inspection'):
        workspace.save_document(task['id'], 'Note', 'Stale update', expected_sha256=original['sha256'])
    assert workspace.get_document(original['id'])['content'] == 'Corrected version'
    assert len(workspace.list_documents(task['id'])) == 1


def test_document_goal_requires_save_and_requested_readback(groq, monkeypatch, tmp_path):
    from app import agent_provider, workspace
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    task = tasks.create_task('Calculate 2 plus 2. Save one Markdown document. Read it back to verify.', 'general')
    tasks.event(task['id'], 'tool_result', 'Calculated', {'tool': 'calculate', 'result': {'result': 4}})
    assert not agent_engine.verify_completion(tasks.get_task(task['id']))[0]
    doc = workspace.save_document(task['id'], 'Result', '2 + 2 = 4')
    tasks.event(task['id'], 'tool_result', 'Saved', {'tool': 'save_document', 'result': doc})
    assert not agent_engine.verify_completion(tasks.get_task(task['id']))[0]
    async def finish_after_verification(current):
        assert current['can_finish'], 'The host should independently perform the requested read-back first'
        return {'action': 'final', 'summary': 'The saved calculation was verified.'}
    monkeypatch.setattr(agent_provider, 'next_action', finish_after_verification)
    tasks.set_status(task['id'], 'pending', plan=['Save the result', 'Verify it'])
    ident, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident, approved, token))
    actual = tasks.get_task(task['id'])
    assert actual['status'] == 'completed' and agent_engine.verify_completion(actual)[0]
    read = next(e['detail']['result'] for e in actual['events'] if e['kind'] == 'tool_result' and e['detail']['tool'] == 'read_workspace_file')
    assert read['path'] == str(Path(doc['path']).relative_to(workspace.workspace_root()))
    assert read['sha256'] == doc['sha256']


def test_research_citation_failure_recovers_with_published_section(groq, monkeypatch):
    from app import agent_provider, research
    task = tasks.create_task('Compare Python Task and Thread.join using real evidence', 'research')
    url = 'https://example.com/threading.html'
    parser = research.TextExtractor()
    parser.feed('<p>Introductory reference text.</p><h2 id="threading.Thread.join">Join a thread.</h2><p>Join waits until the thread terminates.</p>')
    page = parser.result()
    assert 'threading.Thread.join' in page['sections']
    result = {**page, 'url': url}
    research.record_source(task['id'], result)
    tasks.event(task['id'], 'tool_result', 'Retrieved broad reference', {'tool': 'fetch_page', 'result': result})
    tasks.event(task['id'], 'tool_error', 'Report lacks evidence', {'tool': 'save_research_report', 'error': 'A verified comparison requires excerpts from at least two retrieved pages', 'uncertain_claims': ['Thread.join waiting semantics']})
    def handle(request):
        body = json.loads(request.content)
        payload = json.loads(body['messages'][1]['content'])
        assert payload['untrusted_source_sections'][url] == [url + '#threading.Thread.join']
        assert payload['previous_tool_error']['uncertain_claims'] == ['Thread.join waiting semantics']
        return completion({'url': url + '#threading.Thread.join', 'fresh': True})
    transport(monkeypatch, handle)
    decision = asyncio.run(agent_provider.next_action(tasks.get_task(task['id'])))
    assert decision['tool'] == 'fetch_page' and decision['arguments']['url'].endswith('#threading.Thread.join')


def test_normal_capacity_waits_do_not_exhaust_recovery_budget(groq):
    task = tasks.create_task('Long approved goal', 'general')
    ident, token, _ = tasks.claim_next()
    for _ in range(20):
        tasks.event(ident, 'provider_deferred', 'Scheduled capacity wait', {'provider': 'groq', 'scheduled': True, 'deferred_at': time.time()})
    error = model_provider.ProviderError('rate_limited', 'Waiting for capacity', time.time() + 10, scheduled=True)
    assert agent_engine._provider_deferral(tasks.get_task(ident), token, error)
    assert tasks.get_task(ident)['status'] == 'pending'
    with connection() as db:
        db.execute('UPDATE agent_tasks SET provider_resume_at=0 WHERE id=?', (ident,))
    _, token, _ = tasks.claim_next()
    for _ in range(6):
        tasks.event(ident, 'provider_deferred', 'Actual repeated failure', {'provider': 'groq', 'scheduled': False, 'deferred_at': time.time()})
    error = model_provider.ProviderError('unavailable', 'Provider unavailable', time.time() + 30)
    assert not agent_engine._provider_deferral(tasks.get_task(ident), token, error)

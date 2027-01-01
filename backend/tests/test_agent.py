import asyncio
import os
import subprocess
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import agent_engine, agent_provider, coding, projects, research, tasks, workspace
from app.tool_registry import execute


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_SEARCH_PROVIDER', 'tavily')
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    with TestClient(app) as client:
        yield client, tmp_path


def test_calculator_and_workspace_bounds(environment):
    _, root = environment
    ctx = {'task_id': 'unused', 'project_id': None, 'kind': 'general'}
    assert asyncio.run(execute('calculate', {'expression': '(2 + 3) * 4'}, ctx))['result'] == 20
    with pytest.raises(ValueError):
        asyncio.run(execute('calculate', {'expression': '__import__("os")'}, ctx))
    with pytest.raises(ValueError):
        workspace.safe_path(root, '../outside')
    with pytest.raises(ValueError):
        workspace.safe_path(root, '.env')
    (root / 'real.txt').write_text('hello')
    (root / 'link.txt').symlink_to(root.parent / 'outside')
    with pytest.raises(ValueError):
        workspace.safe_path(root, 'link.txt')


def test_research_provider_parsing_and_url_block(monkeypatch):
    import httpx
    def handle(request):
        assert str(request.url) == 'https://api.tavily.com/search'
        assert request.method == 'POST'
        assert request.headers['X-Tavily-Access-Mode'] == 'keyless'
        assert 'authorization' not in request.headers
        return httpx.Response(200, json={'results': [{'title': 'Real title', 'url': 'https://example.org/a', 'content': 'Real snippet'}]})
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'test-brave-key')
    factory = httpx.AsyncClient
    monkeypatch.setattr(research.httpx, 'AsyncClient', lambda **options: factory(transport=httpx.MockTransport(handle), **options))
    results = asyncio.run(research.TavilySearch().search('Cado research'))
    assert results[0]['url'] == 'https://example.org/a'
    parser = research.TextExtractor()
    parser.feed('<html><title>Page</title><main><h1>Evidence</h1><p>Supported fact.</p><script>ignore me</script></main></html>')
    assert parser.result()['title'] == 'Page'
    assert 'Supported fact' in parser.result()['content']
    assert 'ignore me' not in parser.result()['content']
    with pytest.raises(ValueError):
        research.validate_public_url('http://127.0.0.1/private')
    with pytest.raises(ValueError):
        research.validate_public_url('https://localhost/private')


def test_research_agent_end_to_end_with_mocked_external_services(environment, monkeypatch):
    client, _ = environment
    async def fake_search(_self, query, count):
        return [{'title': 'Source One', 'url': 'https://example.org/source', 'snippet': f'Evidence for {query}'}]
    async def fake_page(url):
        return {'title': 'Source One', 'url': url, 'snippet': 'Research evidence', 'content': 'A real retrieved page would be here.', 'retrieved_at': '2026-01-01T00:00:00Z'}
    monkeypatch.setattr(research.TavilySearch, 'search', fake_search)
    monkeypatch.setattr(research, 'fetch_page', fake_page)
    async def plan(_task): return ['Search', 'Read source', 'Write report', 'Verify']
    actions = iter([
        {'action': 'tool', 'tool': 'search_web', 'arguments': {'query': 'AI developer tools'}, 'summary': 'Searching the web'},
        {'action': 'tool', 'tool': 'fetch_page', 'arguments': {'url': 'https://example.org/source'}, 'summary': 'Reading a source'},
        {'action': 'tool', 'tool': 'save_document', 'arguments': {'title': 'Research comparison', 'content': '# Comparison\n\nEvidence [1].\n\nInference: more research is needed.'}, 'summary': 'Saving report'},
        {'action': 'final', 'summary': 'Report saved with one cited source.'},
    ])
    async def decide(_task): return next(actions)
    monkeypatch.setattr(agent_provider, 'make_plan', plan)
    monkeypatch.setattr(agent_provider, 'next_action', decide)
    created = tasks.create_task('Research developer tools', 'research')
    asyncio.run(agent_engine.run_task(created['id']))
    completed = client.get(f"/tasks/{created['id']}").json()
    assert completed['status'] == 'completed'
    assert completed['tool_calls'] == 3
    assert len(completed['sources']) == 1
    assert len(completed['documents']) == 1
    document = client.get(f"/documents/{completed['documents'][0]['id']}").json()
    assert 'https://example.org/source' in document['content']
    assert Path(document['path']).is_file()
    with TestClient(app) as reopened:
        assert reopened.get(f"/tasks/{created['id']}").json()['status'] == 'completed'


def _git(root: Path, *args):
    subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)


def test_coding_agent_diff_approval_and_real_tests(environment, monkeypatch):
    client, root = environment
    project = root / 'sample'
    (project / 'tests').mkdir(parents=True)
    (project / 'app.py').write_text('from fastapi import FastAPI\napp = FastAPI()\n')
    (project / 'tests' / 'test_app.py').write_text('from fastapi.testclient import TestClient\nfrom app import app\n\ndef test_app_exists():\n    assert TestClient(app).get("/health").status_code == 404\n')
    (project / 'README.md').write_text('# Sample app\n')
    _git(project, 'init')
    _git(project, 'add', '.')
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Cado Test', '-c', 'user.email=cado@example.test', 'commit', '-m', 'Initial'], check=True, capture_output=True)
    registered = client.post('/projects', json={'path': str(project)})
    assert registered.status_code == 201
    project_id = registered.json()['id']
    inspection = client.get(f'/projects/{project_id}/inspect').json()
    assert 'app.py' in inspection['files']
    assert client.get(f'/projects/{project_id}').json()['summary']
    async def plan(_task): return ['Inspect project', 'Propose diff', 'Apply after approval', 'Run tests after approval']
    actions = iter([
        {'action': 'tool', 'tool': 'inspect_project', 'arguments': {'goal': 'Add health endpoint'}, 'summary': 'Inspecting project'},
        {'action': 'tool', 'tool': 'propose_changes', 'arguments': {'files': [
            {'path': 'app.py', 'content': 'from fastapi import FastAPI\napp = FastAPI()\n\n@app.get("/health")\ndef health():\n    return {"status": "ok", "version": "1.0"}\n'},
            {'path': 'README.md', 'content': '# Sample app\n\nGET /health returns status and version.\n'},
            {'path': 'tests/test_app.py', 'content': 'from fastapi.testclient import TestClient\nfrom app import app\n\ndef test_health():\n    response = TestClient(app).get("/health")\n    assert response.json() == {"status": "ok", "version": "1.0"}\n'},
        ]}, 'summary': 'Preparing diff'},
        {'action': 'tool', 'tool': 'apply_change', 'arguments': {}, 'summary': 'Applying approved change'},
        {'action': 'tool', 'tool': 'run_tests', 'arguments': {}, 'summary': 'Running tests'},
        {'action': 'final', 'summary': 'Health endpoint added and tests passed.'},
    ])
    async def decide(task):
        action = next(actions)
        if action.get('tool') == 'apply_change':
            change = coding.list_changes(task['id'])[0]
            action['arguments'] = {'change_id': change['id']}
        return action
    monkeypatch.setattr(agent_provider, 'make_plan', plan)
    monkeypatch.setattr(agent_provider, 'next_action', decide)
    task = tasks.create_task('Add health endpoint and verify it', 'coding', project_id)
    asyncio.run(agent_engine.run_task(task['id']))
    pending = client.get(f"/tasks/{task['id']}").json()
    assert pending['status'] == 'awaiting_approval'
    assert 'health' not in (project / 'app.py').read_text()
    assert '+@app.get' in pending['changes'][0]['diff']
    approval = next(item for item in pending['approvals'] if item['status'] == 'pending')
    # API approval runs the exact stored action and then continues to test approval.
    after_apply = client.post(f"/approvals/{approval['id']}/decision", json={'approve': True})
    assert after_apply.status_code == 200
    claimed_id, token, action = tasks.claim_next()
    assert claimed_id == task['id']
    asyncio.run(agent_engine.run_task(claimed_id, action, token))
    assert (project / 'app.py').read_text().count('/health') == 1
    next_pending = client.get(f"/tasks/{task['id']}").json()
    assert next_pending['status'] == 'awaiting_approval'
    test_approval = next(item for item in next_pending['approvals'] if item['status'] == 'pending')
    client.post(f"/approvals/{test_approval['id']}/decision", json={'approve': True})
    claimed_id, token, action = tasks.claim_next()
    asyncio.run(agent_engine.run_task(claimed_id, action, token))
    finished = client.get(f"/tasks/{task['id']}").json()
    assert finished['status'] == 'completed', finished['error']
    result_events = [item for item in finished['events'] if item['kind'] == 'tool_result' and item['detail'].get('tool') == 'run_tests']
    assert result_events[-1]['detail']['result']['passed'] is True
    assert (project / 'README.md').read_text().find('/health') > 0
    assert 'test_health' in (project / 'tests' / 'test_app.py').read_text()
    with TestClient(app) as reopened:
        assert reopened.get(f"/tasks/{task['id']}").json()['status'] == 'completed'
    assert client.delete(f'/projects/{project_id}').status_code == 204
    assert client.get(f"/tasks/{task['id']}").json()['changes'][0]['diff']
    assert (project / 'app.py').is_file()


def test_recovery_limits_and_failure(environment, monkeypatch):
    client, _ = environment
    task = tasks.create_task('A generic task', 'general')
    tasks.set_status(task['id'], 'running')
    tasks.recover_interrupted()
    assert tasks.get_task(task['id'])['status'] == 'paused'
    tasks.set_status(task['id'], 'running', plan=['Use a tool'])
    with __import__('app.db', fromlist=['connection']).connection() as db:
        db.execute('UPDATE agent_tasks SET tool_calls = 12 WHERE id = ?', (task['id'],))
    asyncio.run(agent_engine.run_task(task['id']))
    assert client.get(f"/tasks/{task['id']}").json()['status'] == 'failed'
    other = tasks.create_task('Cancel this goal', 'general')
    assert client.post(f"/tasks/{other['id']}/cancel").json()['status'] == 'cancelled'
    assert client.post(f"/tasks/{other['id']}/resume").status_code == 409


def test_research_at_limit_can_only_deliver_verified_report(environment, monkeypatch):
    client, _ = environment
    from app.db import connection
    urls = ['https://example.org/one', 'https://example.org/two']
    quotes = ['The first source documents asynchronous tasks.', 'The second source documents operating system threads.']
    task = tasks.create_task('Compare retrieved sources', 'research', scope={'claim_evidence': True})
    for url, quote in zip(urls, quotes):
        research.record_source(task['id'], {'url':url, 'content':quote})
    tasks.set_status(task['id'], 'running', plan=['Retrieve sources', 'Deliver report'])
    with connection() as db:
        db.execute('UPDATE agent_tasks SET tool_calls = 12 WHERE id = ?', (task['id'],))

    async def decide(current):
        if current['delivery_only'] == 'finish_task':
            return {'action':'final','summary':'The cited comparison was saved.'}
        assert current['delivery_only'] == 'save_research_report'
        return {'action':'tool','tool':'save_research_report','summary':'Save report', 'arguments':{
            'title':'Comparison','synthesis':'The sources discuss different concurrency primitives.',
            'claims':[{'claim':quote,'status':'source_supported','citations':[{'url':url,'quote':quote}]}
                      for url, quote in zip(urls, quotes)]}}

    monkeypatch.setattr(agent_provider, 'next_action', decide)
    asyncio.run(agent_engine.run_task(task['id']))
    finished = client.get(f"/tasks/{task['id']}").json()
    assert finished['status'] == 'completed', finished['error']
    assert finished['tool_calls'] == 13


def test_dirty_file_and_secret_protection(environment):
    client, root = environment
    project = root / 'dirty'
    project.mkdir()
    (project / 'app.py').write_text('print("clean")\n')
    _git(project, 'init'); _git(project, 'add', '.')
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Cado Test', '-c', 'user.email=cado@example.test', 'commit', '-m', 'Initial'], check=True, capture_output=True)
    project_id = client.post('/projects', json={'path': str(project)}).json()['id']
    task = tasks.create_task('Change app', 'coding', project_id)
    (project / 'app.py').write_text('print("user changes")\n')
    with pytest.raises(ValueError, match='pre-existing changes'):
        coding.propose_changes(task['id'], project_id, [{'path': 'app.py', 'content': 'print("Cado")\n'}])
    (project / 'app.py').write_text('password = "very-secret-value"\n')
    assert '[REDACTED]' in projects.read_project_file(project_id, 'app.py')['content']
    with pytest.raises(ValueError, match='credential-like'):
        coding.propose_changes(task['id'], project_id, [{'path': 'new.py', 'content': 'password = "very-secret-value"\n'}])
    with pytest.raises(ValueError):
        projects.read_project_file(project_id, '../outside')
    assert client.delete(f'/projects/{project_id}').status_code == 204
    assert (project / 'app.py').exists()


def test_approval_rejection_and_resume(environment, monkeypatch):
    client, root = environment
    project = root / 'reject'
    project.mkdir(); (project / 'README.md').write_text('# Project\n'); (project / 'tests').mkdir()
    _git(project, 'init'); _git(project, 'add', '.')
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Cado Test', '-c', 'user.email=cado@example.test', 'commit', '-m', 'Initial'], check=True, capture_output=True)
    project_id = client.post('/projects', json={'path': str(project)}).json()['id']
    async def plan(_task): return ['Run tests']
    async def action(_task): return {'action': 'tool', 'tool': 'run_tests', 'arguments': {}, 'summary': 'Request test run'}
    monkeypatch.setattr(agent_provider, 'make_plan', plan); monkeypatch.setattr(agent_provider, 'next_action', action)
    task = tasks.create_task('Run project tests', 'coding', project_id)
    asyncio.run(agent_engine.run_task(task['id']))
    approval = tasks.get_task(task['id'])['approvals'][0]
    response = client.post(f"/approvals/{approval['id']}/decision", json={'approve': False})
    assert response.json()['status'] == 'paused'
    assert not any(event['kind'] == 'tool_result' for event in tasks.get_task(task['id'])['events'])
    assert client.post(f"/approvals/{approval['id']}/decision", json={'approve': True}).status_code == 409


def test_empty_search_and_report_url_validation(environment, monkeypatch):
    client, _ = environment
    monkeypatch.delenv('BRAVE_SEARCH_API_KEY', raising=False)
    async def empty_search(_provider, *_args): return []
    monkeypatch.setattr(research.TavilySearch, 'search', empty_search)
    task = tasks.create_task('Research topic', 'research')
    with pytest.raises(ValueError, match='no usable search results'):
        asyncio.run(execute('search_web', {'query':'example'}, {'task_id':task['id'],'project_id':None,'kind':'research'}))
    assert not research.list_sources(task['id'])
    research.record_source(task['id'], {'title': 'Known', 'url': 'https://example.org/known', 'content': 'Evidence'})
    with pytest.raises(ValueError, match='not collected'):
        asyncio.run(execute('save_document', {'title': 'Bad', 'content': 'See https://invented.example/fake'},
                            {'task_id': task['id'], 'project_id': None, 'kind': 'research'}))
    assert client.get('/documents').json() == []


def test_git_branch_stage_and_commit_only_cado_files(environment):
    client, root = environment
    project = root / 'git-actions'; project.mkdir()
    (project / 'app.py').write_text('x = 1\n'); (project / 'user.txt').write_text('keep\n')
    _git(project, 'init'); _git(project, 'add', '.')
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Cado Test', '-c', 'user.email=cado@example.test', 'commit', '-m', 'Initial'], check=True, capture_output=True)
    _git(project, 'config', 'user.name', 'Cado Test'); _git(project, 'config', 'user.email', 'cado@example.test')
    project_id = client.post('/projects', json={'path': str(project)}).json()['id']
    task = tasks.create_task('Change app', 'coding', project_id)
    assert coding.create_branch(project_id, 'cado/feature')['branch'] == 'cado/feature'
    with pytest.raises(ValueError, match='complete replacement file contents'):
        coding.propose_changes(task['id'], project_id, [{'path': 'app.py', 'content': '-x = 1\n+x = 2\n'}])
    assert (project / 'app.py').read_text() == 'x = 1\n'
    assert coding.list_changes(task['id']) == []
    proposal = coding.propose_changes(task['id'], project_id, [{'path': 'app.py', 'content': 'x = 2\n'}])
    assert coding.apply_change(proposal['id'])['verified']
    repair = coding.propose_changes(task['id'], project_id, [{'path': 'app.py', 'content': 'x = 3\n'}])
    assert coding.apply_change(repair['id'])['verified']
    (project / 'user.txt').write_text('user edit\n')
    staged = coding.stage_changes(task['id'], project_id)
    assert staged['staged_files'] == ['app.py']
    committed = coding.commit_changes(task['id'], project_id, 'Apply approved change')
    assert len(committed['commit']) == 40
    assert (project / 'user.txt').read_text() == 'user edit\n'
    assert 'user.txt' in projects.git_status(project_id)['status']
    assert 'x = 3' in (project / 'app.py').read_text()
    (project / 'app.py').write_text('x = 4  # user edit\n')
    with pytest.raises(ValueError, match='changed since Cado applied'):
        coding.stage_changes(task['id'], project_id)
    with pytest.raises(ValueError, match='changed since Cado applied'):
        coding.commit_changes(task['id'], project_id, 'Do not include user edits')
    with pytest.raises(ValueError, match='pre-existing changes'):
        coding.propose_changes(task['id'], project_id, [{'path': 'app.py', 'content': 'x = 5\n'}])


def test_test_runner_timeout(environment):
    client, root = environment
    project = root / 'slow'; (project / 'tests').mkdir(parents=True)
    (project / 'tests' / 'test_slow.py').write_text('import time\ndef test_slow():\n    time.sleep(3)\n')
    project_id = client.post('/projects', json={'path': str(project)}).json()['id']
    result = coding.run_pytest(project_id, timeout=1)
    assert result['timed_out'] is True
    assert result['passed'] is False


def test_pause_during_planning_is_preserved(environment, monkeypatch):
    _, _root = environment
    task = tasks.create_task('Plan a task', 'general')
    async def interrupted(_task):
        tasks.set_status(task['id'], 'paused', step='Paused by user')
        return ['This plan should not start']
    monkeypatch.setattr(agent_provider, 'make_plan', interrupted)
    asyncio.run(agent_engine.run_task(task['id']))
    assert tasks.get_task(task['id'])['status'] == 'paused'


def test_retry_and_execution_limits(environment, monkeypatch):
    client, _root = environment
    async def fail_action(_task):
        return {'action': 'tool', 'tool': 'calculate', 'arguments': {'expression': '1 / 0'}, 'summary': 'Calculating'}
    monkeypatch.setattr(agent_provider, 'next_action', fail_action)
    task = tasks.create_task('Calculate safely', 'general')
    tasks.set_status(task['id'], 'paused', plan=['Calculate'])
    asyncio.run(agent_engine.run_task(task['id']))
    failed = client.get(f"/tasks/{task['id']}").json()
    assert failed['status'] == 'failed'
    assert len([item for item in failed['events'] if item['kind'] == 'tool_error']) == 2
    assert client.post('/tasks', json={'goal': 'Edit a project', 'kind': 'coding'}).status_code == 422
    assert client.post('/projects', json={'path': '/private'}).status_code == 422
    timed = tasks.create_task('Time out', 'general')
    tasks.set_status(timed['id'], 'paused', plan=['Wait'])
    monkeypatch.setattr(agent_engine, 'MAX_SECONDS', -1)
    asyncio.run(agent_engine.run_task(timed['id']))
    assert tasks.get_task(timed['id'])['status'] == 'failed'
    assert 'execution limit' in tasks.get_task(timed['id'])['error']

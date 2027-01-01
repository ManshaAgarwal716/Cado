"""Completion claims must be supported by persisted checks and artifacts."""
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, coding, projects, tasks
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    with TestClient(app) as test_client:
        yield test_client


def test_failed_test_result_cannot_verify_completion(client):
    task = tasks.create_task('Fix a project', 'coding', project_id='test-project')
    tasks.event(task['id'], 'tool_result', 'Inspected project',
                {'tool': 'inspect_project', 'result': {'files': []}})
    tasks.event(task['id'], 'tool_result', 'Tests finished',
                {'tool': 'run_tests', 'result': {'command': 'python -m pytest -q',
                                                'exit_code': 1, 'passed': False, 'output': '1 failed'}})
    valid, reason = agent_engine.verify_completion(tasks.get_task(task['id']))
    assert not valid and 'failed' in reason
    packet = client.get(f"/tasks/{task['id']}/evidence").json()
    assert packet['verification']['passed'] is False
    assert packet['checks'][0]['exit_code'] == 1
    assert packet['checks'][0]['passed'] is False


def test_a_different_passing_check_does_not_hide_a_failed_build(client):
    task = tasks.create_task('Check a project', 'coding', project_id='test-project')
    tasks.event(task['id'], 'tool_result', 'Inspected', {'tool': 'inspect_project', 'result': {}})
    tasks.event(task['id'], 'tool_result', 'Build failed',
                {'tool': 'run_project_check', 'result': {'command': 'npm run build', 'passed': False}})
    tasks.event(task['id'], 'tool_result', 'Tests passed',
                {'tool': 'run_project_check', 'result': {'command': 'npm run test', 'passed': True}})
    assert not agent_engine.verify_completion(tasks.get_task(task['id']))[0]
    tasks.event(task['id'], 'tool_result', 'Build fixed',
                {'tool': 'run_project_check', 'result': {'command': 'npm run build', 'passed': True}})
    assert agent_engine.verify_completion(tasks.get_task(task['id']))[0]


def test_evidence_tracks_recovery_and_does_not_claim_running_task_verified(client):
    task = tasks.create_task('Inspect a project', 'coding', project_id='test-project')
    tasks.event(task['id'], 'tool_error', 'First attempt failed')
    tasks.event(task['id'], 'retry', 'Trying another approach')
    tasks.event(task['id'], 'tool_result', 'Inspected project',
                {'tool': 'inspect_project', 'result': {'files': []}})
    packet = client.get(f"/tasks/{task['id']}/evidence").json()
    assert packet['actions'][0]['tool'] == 'inspect_project'
    assert packet['errors'][0]['message'] == 'First attempt failed'
    assert packet['recovery'][0]['message'] == 'Trying another approach'
    assert packet['verification']['passed'] is False
    assert packet['verification']['reason'] == 'Recorded checks pass, but the task has not completed.'
    tasks.set_status(task['id'], 'failed', error='Model request blocked by rate limit')
    failed = client.get(f"/tasks/{task['id']}/evidence").json()
    assert failed['verification']['reason'] == 'Model request blocked by rate limit'
    assert not failed['verification']['passed']
    assert client.get('/tasks/missing/evidence').status_code == 404


def test_registered_python_project_discovers_top_level_tests(client, tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    project = tmp_path / 'sample-python'
    project.mkdir()
    (project / 'test_receipt.py').write_text('def test_total():\n    assert sum([2, 5, 8]) == 15\n')
    registered = projects.register_project(str(project))
    result = coding.run_pytest(registered['id'])
    assert result['exit_code'] == 0
    assert result['passed'] is True


def test_registered_node_project_runs_real_bounded_build(client, tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    project = tmp_path / 'sample-node'
    project.mkdir()
    (project / 'node_modules').mkdir()
    (project / 'package.json').write_text('{"scripts":{"build":"node -e \\"console.log(123)\\""}}')
    registered = projects.register_project(str(project))
    result = coding.run_project_check(registered['id'], 'npm_build')
    assert result['command'] == 'npm run build'
    assert result['exit_code'] == 0
    assert '123' in result['output']
    with pytest.raises(ValueError, match='Unsupported'):
        coding.run_project_check(registered['id'], 'shell')


def test_provider_failure_during_final_summary_preserves_verified_work(client, monkeypatch):
    import asyncio
    import time
    from app import agent_provider
    from app.model_provider import ProviderError
    task = tasks.create_task('Inspect and test a project', 'coding', project_id='fixture', scope={'required_checks':['pytest']})
    tasks.set_status(task['id'], 'pending', plan=['Inspect files', 'Run checks'])
    tasks.event(task['id'], 'tool_result', 'Inspected project', {'tool':'inspect_project','result':{'files':[]}})
    tasks.event(task['id'], 'tool_result', 'Tests passed', {'tool':'run_tests','result':{'command':'python -m pytest -q','passed':True,'exit_code':0}})
    async def throttle(_task):
        raise ProviderError('rate_limited', 'Temporary provider throttle', retry_at=time.time()+60)
    monkeypatch.setattr(agent_provider,'next_action',throttle)
    identifier, token, approved = tasks.claim_next()
    asyncio.run(agent_engine.run_task(identifier,approved,token))
    packet=client.get(f'/tasks/{identifier}/evidence').json()
    assert packet['verification']['passed'] and packet['status']=='completed'
    assert 'Passing checks' in packet['result'] and 'AI final summary was unavailable' in packet['result']
    assert packet['limitations'] and packet['recovery'][-1]['message'].startswith('AI final summary unavailable')


def test_provider_failure_before_verification_does_not_complete(client, monkeypatch):
    import asyncio
    import time
    from app import agent_provider
    from app.model_provider import ProviderError
    task = tasks.create_task('Inspect and test a project', 'coding', project_id='fixture', scope={'required_checks':['pytest']})
    tasks.set_status(task['id'], 'pending', plan=['Inspect files', 'Run checks'])
    tasks.event(task['id'], 'tool_result','Inspected project',{'tool':'inspect_project','result':{}})
    tasks.event(task['id'], 'tool_result','Tests failed',{'tool':'run_tests','result':{'command':'python -m pytest -q','passed':False,'exit_code':1}})
    async def throttle(_task):
        raise ProviderError('rate_limited', 'Temporary provider throttle', retry_at=time.time()+60)
    monkeypatch.setattr(agent_provider,'next_action',throttle)
    identifier,token,approved=tasks.claim_next()
    asyncio.run(agent_engine.run_task(identifier,approved,token))
    packet = client.get(f'/tasks/{identifier}/evidence').json()
    assert not packet['verification']['passed'] and packet['status']=='pending'

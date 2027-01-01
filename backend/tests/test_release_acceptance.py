"""Repeatable release scenarios. Only model decisions are scripted."""
import asyncio
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading

from fastapi.testclient import TestClient
import pytest

from app import agent_engine, agent_provider, coding, tasks
from app.db import connection
from app.main import app
from app.tool_registry import execute


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'acceptance.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as client:
        yield client, tmp_path


def tool(name, **arguments):
    return {'action': 'tool', 'tool': name, 'arguments': arguments, 'summary': name}


FINAL = {'action': 'final', 'summary': 'Work delivered; see tool evidence.'}


def scenario(monkeypatch, plan, actions):
    decisions = iter(actions)

    async def make_plan(_task):
        return plan

    async def next_action(task):
        decision = next(decisions)
        return decision(task) if callable(decision) else decision

    monkeypatch.setattr(agent_provider, 'make_plan', make_plan)
    monkeypatch.setattr(agent_provider, 'next_action', next_action)


def apply_latest(task):
    return tool('apply_change', change_id=coding.list_changes(task['id'])[-1]['id'])


def files(**content):
    return tool('propose_changes', files=[{'path': path, 'content': body} for path, body in content.items()])


def start(client, **payload):
    response = client.post('/tasks', json=payload)
    assert response.status_code == 201, response.text
    return response.json()['id']


def run(task_id):
    claimed = tasks.claim_next()
    assert claimed and claimed[0] == task_id
    identifier, token, approval = claimed
    asyncio.run(agent_engine.run_task(identifier, approval, token))


def evidence(client, task_id):
    response = client.get(f'/tasks/{task_id}/evidence')
    assert response.status_code == 200
    return response.json()


def test_project_builder_from_empty_directory(release, monkeypatch):
    client, root = release
    project = root / 'receipt'
    project.mkdir()
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    manifest = json.dumps({'scripts': {'build': 'node --check receipt.js', 'test': 'node --test',
                                       'smoke': 'node receipt.js 25'}})
    source = "const subtotal = Number(process.argv[2]); console.log((subtotal * 1.08).toFixed(2));\n"
    spec = ("const test = require('node:test'); const { execFileSync } = require('node:child_process'); "
            "test('taxed receipt', () => require('node:assert/strict').equal("
            "execFileSync(process.execPath, ['receipt.js', '100'], {encoding:'utf8'}).trim(), '108.00'));")

    def repair(task):
        assert task['plan'][0] == 'Fix the tax rate against the failing receipt test'
        return files(**{'receipt.js': source})

    def replan(task):
        check = [event for event in task['events'] if event['kind'] == 'tool_result'][-1]
        assert check['detail']['result']['exit_code'] == 1
        return {'action': 'replan', 'plan': ['Fix the tax rate against the failing receipt test',
                'Repeat all required checks'], 'summary': 'The test showed a wrong tax rate.'}

    scenario(monkeypatch, ['Inspect empty folder', 'Implement receipt CLI', 'Build, test and repair'], [
        tool('inspect_project'), files(**{'package.json': manifest, 'receipt.js': source.replace('1.08', '1.18'),
            'receipt.test.js': spec, 'README.md': '# Receipt\nRun: node receipt.js 100\n'}),
        apply_latest, tool('run_project_check', check='npm_build'), tool('run_project_check', check='npm_test'),
        replan, repair, apply_latest, tool('run_project_check', check='npm_build'), tool('run_project_check', check='npm_test'),
        tool('run_project_check', check='npm_smoke'), FINAL,
    ])
    task_id = start(client, goal='Build a receipt CLI that prints a total with 8% tax, with tests and setup instructions.',
                    kind='coding', project_id=pid, autonomy='trusted', required_checks=['npm_test','npm_build','npm_smoke'])
    run(task_id)
    report = evidence(client, task_id)
    assert report['verification']['passed'], report
    assert [check['exit_code'] for check in report['checks']] == [0, 1, 0, 0, 0]
    assert report['recovery'] and not report['approvals']
    assert 'Fix the tax rate' in report['plan'][0]
    assert subprocess.check_output(['node', 'receipt.js', '25'], cwd=project, text=True).strip() == '27.00'
    assert 'node receipt.js' in (project / 'README.md').read_text()


def test_project_manager_repairs_existing_repository(release, monkeypatch):
    client, root = release
    project = root / 'demo'
    (project / 'tests').mkdir(parents=True)
    (project / 'answer.py').write_text('def greeting(): return "broken"\n')
    (project / 'tests' / 'test_answer.py').write_text('from answer import greeting\ndef test_greeting(): assert greeting() == "demo ready"\n')
    (project / 'TODO.md').write_text('Fix greeting before recording demo.\n')
    for arguments in (['init'], ['add', '.'], ['-c', 'user.name=Cado Fixture', '-c',
        'user.email=fixture@example.test', 'commit', '-m', 'Fixture']):
        subprocess.run(['git', *arguments], cwd=project, check=True, capture_output=True)
    (project / 'unrelated.txt').write_text('My draft\n')
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    scenario(monkeypatch, ['Inspect project and demo blocker', 'Reproduce failure', 'Fix and verify'], [
        tool('inspect_project'), tool('read_project_file', path='TODO.md'), tool('git_status'),
        tool('run_project_check', check='pytest'), files(**{'answer.py': 'def greeting(): return "demo ready"\n'}),
        apply_latest, tool('run_project_check', check='pytest'), FINAL,
    ])
    tid = start(client, goal='Prepare the repository for a demo by fixing the blocker in TODO.md and verifying the fix.',
                kind='coding', project_id=pid, autonomy='trusted', required_checks=['pytest'])
    run(tid)
    report = evidence(client, tid)
    assert report['verification']['passed'], report
    assert [check['exit_code'] for check in report['checks']] == [1, 0]
    assert report['recovery']
    assert (project / 'unrelated.txt').read_text() == 'My draft\n'
    assert subprocess.check_output(['git', 'rev-list', '--count', 'HEAD'], cwd=project).strip() == b'1'


def test_research_real_pages_with_conflicting_and_missing_claims(release, monkeypatch):
    client, root = release
    root = root / 'public-fixture'
    root.mkdir()
    (root / 'official.html').write_text('<p>Applications close on March 15. Second-year students are eligible.</p>')
    (root / 'listing.html').write_text('<p>Applications close on March 21. Details may change.</p>')
    handler = functools.partial(SimpleHTTPRequestHandler, directory=root)
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f'http://127.0.0.1:{server.server_port}'
            monkeypatch.setenv('CADO_BROWSER_TEST_ORIGINS', origin)
            official, listing = f'{origin}/official.html', f'{origin}/listing.html'
            claims = [
                {'claim': 'The two listings disagree on the deadline.', 'status': 'conflicting', 'citations': [
                    {'url': official, 'quote': 'Applications close on March 15.'},
                    {'url': listing, 'quote': 'Applications close on March 21.'}]},
                {'claim': 'Second-year students are eligible.', 'status': 'source_supported', 'citations': [
                    {'url': official, 'quote': 'Second-year students are eligible.'}]},
                {'claim': 'Funding information is unavailable.', 'status': 'uncertain', 'citations': []},
            ]
            scenario(monkeypatch, ['Read official and secondary sources', 'Compare claims'], [
                tool('browser_open', url=f'{origin}/missing.html'),
                tool('browser_open', url=official), tool('browser_open', url=listing),
                tool('save_research_report', title='Bad quote', claims=[
                    {**claims[0], 'citations': [{'url': official, 'quote': 'Fabricated excerpt for a deadline.'},
                                               claims[0]['citations'][1]]}, claims[1]],
                    synthesis='This report should never be saved.'),
                tool('save_research_report', title='Program comparison', claims=claims,
                     synthesis='Confirm the earlier deadline with the program and ask about funding.'), FINAL,
            ])
            tid = start(client, goal='Compare eligibility, deadlines and funding for the fixture program.', kind='research')
            run(tid)
            report = evidence(client, tid)
            assert report['verification']['passed'], report
            assert any('citation excerpt' in item['message'] for item in report['errors'])
            assert len(report['documents']) == 1
            saved = Path(report['documents'][0]['path']).read_text()
            assert all(item in saved for item in ('March 15', 'March 21', official, listing, 'Uncertain', 'Conflicting'))
            assert all(source['page_retrieved'] for source in report['sources'])
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_unapproved_tool_expiration_and_single_use(release):
    client, root = release
    project = root / 'registered'
    project.mkdir()
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    tid = start(client, goal='Create an approved file', kind='coding', project_id=pid)
    _, token, _ = tasks.claim_next()
    tasks.set_status(tid, 'running', plan=['Write file'])
    change = coding.propose_changes(tid, pid, [{'path': 'output.txt', 'content': 'a real result'}])
    arguments = {'change_id': change['id']}
    ctx = {'task_id': tid, 'kind': 'coding', 'project_id': pid, 'run_token': token}
    with pytest.raises(PermissionError):
        asyncio.run(execute('apply_change', arguments, ctx))
    first = tasks.request_approval(tid, 'apply_change', arguments)
    with connection() as db:
        db.execute("UPDATE approvals SET created_at = '2000-01-01' WHERE id = ?", (first['id'],))
    assert client.post(f"/approvals/{first['id']}/decision", json={'approve': True}).status_code == 409
    assert not (project / 'output.txt').exists()
    second = tasks.request_approval(tid, 'apply_change', arguments)
    assert client.post(f"/approvals/{second['id']}/decision", json={'approve': True}).status_code == 200
    _, token, approved = tasks.claim_next()
    ctx.update(run_token=token, approval_id=approved['id'])
    assert asyncio.run(execute('apply_change', arguments, ctx))['verified']
    with pytest.raises(PermissionError):
        asyncio.run(execute('apply_change', arguments, ctx))
    tasks.recover_interrupted()
    assert tasks.get_approval(second['id'])['status'] == 'uncertain'
    assert client.post(f'/tasks/{tid}/resume').status_code == 200
    assert tasks.claim_next()[2] is None
    assert (project / 'output.txt').read_text() == 'a real result'


def test_verification_rejects_check_from_before_edit(release, monkeypatch):
    client, root = release
    project = root / 'changed'
    project.mkdir()
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    scenario(monkeypatch, ['Inspect', 'Check and edit'], [
        files(**{'package.json': '{"scripts":{"build":"node --check app.js"}}', 'app.js': 'console.log(1);'}),
        apply_latest, tool('run_project_check', check='npm_build'),
        files(**{'app.js': 'this is broken JS'}), apply_latest, FINAL, FINAL,
    ])
    tid = start(client, goal='Make a working app', kind='coding', project_id=pid,
                autonomy='trusted', required_checks=['npm_build'])
    run(tid)
    report = evidence(client, tid)
    assert not report['verification']['passed']
    assert report['status'] == 'failed'
    assert 'most recent code change' in report['verification']['reason']


def test_missing_provider_reports_blocked(release, monkeypatch):
    client, _ = release
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    tid = start(client, goal='Review my goals for the week', kind='general')
    run(tid)
    report = evidence(client, tid)
    assert report['outcome'] == 'blocked' and not report['verification']['passed']
    assert 'Connect the AI engine' in report['errors'][-1]['message']


def test_lockfile_install_runs_only_after_review(release, monkeypatch):
    client, root = release
    project = root / 'lock-project'
    project.mkdir()
    manifest = {'name': 'cado-lock-fixture', 'version': '1.0.0',
                'scripts': {'postinstall': 'node -e "require(\'fs\').writeFileSync(\'hook-ran\', \'yes\')"'}}
    (project / 'package.json').write_text(json.dumps(manifest))
    (project / 'package-lock.json').write_text(json.dumps({
        'name': manifest['name'], 'version': manifest['version'], 'lockfileVersion': 3,
        'packages': {'': {'name': manifest['name'], 'version': manifest['version'], 'hasInstallScript': True}}}))
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    fingerprint = coding.inspect_node_lock(pid)['fingerprint']
    scenario(monkeypatch, ['Inspect dependency lock', 'Request install'], [
        tool('inspect_node_lock'), tool('install_locked_node', fingerprint=fingerprint), tool('inspect_project'), FINAL,
    ])
    tid = start(client, goal='Install the reviewed lockfile and inspect the project.', kind='coding',
                project_id=pid, autonomy='trusted')
    run(tid)
    pending = tasks.get_task(tid)
    assert pending['status'] == 'awaiting_approval'
    assert not any(event['detail'].get('tool') == 'install_locked_node' and event['kind'] == 'tool_result'
                   for event in pending['events'])
    approval = pending['approvals'][0]['id']
    assert client.post(f'/approvals/{approval}/decision', json={'approve': True}).status_code == 200
    run(tid)
    report = evidence(client, tid)
    assert report['checks'][0]['exit_code'] == 0
    assert report['approvals'][0]['status'] == 'executed'
    assert not (project / 'hook-ran').exists()


def test_emergency_stop_terminates_real_check_and_holds_queue(release, monkeypatch):
    from app import productivity
    from app.worker import TaskWorker

    client, root = release
    project = root / 'long-check'
    project.mkdir()
    (project / 'package.json').write_text(json.dumps({'scripts': {'build': 'node check.js'}}))
    (project / 'check.js').write_text(
        "const fs = require('fs'); fs.writeFileSync('started', 'yes'); "
        "setTimeout(() => fs.writeFileSync('finished', 'yes'), 2000);")
    pid = client.post('/projects', json={'path': str(project)}).json()['id']
    scenario(monkeypatch, ['Build demo'], [tool('run_project_check', check='npm_build'), FINAL])
    tid = start(client, goal='Run a long demo build', kind='coding', project_id=pid, autonomy='trusted')

    async def check():
        worker = TaskWorker()
        app.state.task_worker = worker
        worker.start()
        try:
            async with asyncio.timeout(4):
                while not (project / 'started').exists():
                    await asyncio.sleep(0.02)
            from starlette.requests import Request
            from app.agent_routes import emergency_stop
            response = await emergency_stop(Request({'type': 'http', 'app': app}))
            assert tid in response['cancelled']
            assert not productivity.get_settings()['agent_queue_enabled']
            await asyncio.sleep(2.1)
            assert not (project / 'finished').exists()
        finally:
            await worker.stop()
            app.state.task_worker = None

    asyncio.run(check())
    report = evidence(client, tid)
    assert report['status'] == 'cancelled'
    assert not report['verification']['passed']

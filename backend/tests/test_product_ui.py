"""Real Chromium, production frontend and backend journeys using isolated local fixtures.

Model decisions and the Groq network boundary are controlled here. Live provider
acceptance remains in test_groq_live.py.
"""
import functools
import json
import socket
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app import agent_provider, coding, config, model_provider
from app.main import app


@pytest.fixture
def product(tmp_path, monkeypatch):
    if not (Path(__file__).resolve().parents[2] / 'frontend/dist/index.html').exists():
        pytest.skip('Build the frontend before the connected UI journey tests.')
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'product.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_PROJECTS_ROOT', str(tmp_path))
    monkeypatch.delenv('CADO_DISABLE_WORKER', raising=False)
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.delenv('CADO_PARENT_PID', raising=False)
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    monkeypatch.delenv('BRAVE_SEARCH_API_KEY', raising=False)
    # The real backend worker and persistent queue run the local fixture scenarios.
    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(128)
    origin = f'http://127.0.0.1:{sock.getsockname()[1]}'
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', log_level='error'))
    thread = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started
    try:
        with sync_playwright() as play:
            browser = play.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':1280,'height':900})
            page.set_default_timeout(10000)
            page.on('dialog', lambda dialog: dialog.accept('Renamed setup chat') if dialog.type == 'prompt' else dialog.accept())
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
            try:
                yield page, origin, tmp_path
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        assert not thread.is_alive()


def go(page, name):
    page.get_by_role('navigation', name='Main navigation').get_by_role('button', name=name, exact=True).click()


def fake_groq(request):
    assert request.headers['authorization'] == 'Bearer groq-ui-fixture-key'
    if request.url.path.endswith('/models'):
        return httpx.Response(200, json={'data':[{'id':config.GROQ_MODEL},{'id':config.GROQ_FALLBACK_MODEL}]})
    payload = json.loads(request.content)
    if payload.get('stream'):
        events = [{'choices':[{'delta':{'content':'A connected fixture reply.'},'finish_reason':None}]},
                  {'choices':[{'delta':{},'finish_reason':'stop'}], 'usage':{'prompt_tokens':9,'completion_tokens':6,'total_tokens':15}}]
        return httpx.Response(200, text=''.join(f'data: {json.dumps(event)}\n\n' for event in events) + 'data: [DONE]\n\n')
    return httpx.Response(200, json={'choices':[{'message':{'content':'OK'},'finish_reason':'stop'}], 'usage':{'prompt_tokens':5,'completion_tokens':1,'total_tokens':6}})


def test_first_launch_profile_provider_chat_and_productivity(product, monkeypatch):
    page, origin, root = product
    from app import research
    monkeypatch.setattr(model_provider, '_client', lambda _: httpx.AsyncClient(transport=httpx.MockTransport(fake_groq)))
    def tavily_fixture(request):
        assert request.headers['X-Tavily-Access-Mode'] == 'keyless' and 'authorization' not in request.headers
        if request.url.path == '/search':
            return httpx.Response(200, json={'results':[{'title':'Documentation','url':'https://example.org/docs','content':'Public source'}]})
        assert request.url.path == '/extract'
        return httpx.Response(200, json={'results':[{'url':'https://example.org/docs','raw_content':'Public documentation excerpt.'}],'failed_results':[]})
    monkeypatch.setattr(research, '_tavily_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(tavily_fixture)))
    monkeypatch.setattr(research, '_public_address', lambda _: '93.184.216.34')
    project = root / 'study-project'; project.mkdir()
    page.goto(origin, wait_until='domcontentloaded')
    expect(page.get_by_role('heading', name='Meet Cado.')).to_be_visible()
    page.screenshot(path=str(root / 'onboarding.png'))
    page.get_by_role('button', name='Continue').click()
    page.get_by_label('Preferred name').fill('Avery')
    page.get_by_label('Goals and what you want help with').fill('Study Python and build tools')
    page.get_by_label('Use relevant profile details in AI requests').check()
    page.get_by_role('button', name='Continue').click()
    page.get_by_role('button', name='Key setup instructions').first.click()
    expect(page.get_by_text('Enter or replace the key in the native Cado app', exact=False)).to_be_visible()
    # Browser development setup never handles keys. Configure a fixture through the private backend API.
    assert page.request.put(f'{origin}/api/providers/groq/credential', data={'key':'groq-ui-fixture-key'}).ok
    page.get_by_role('button', name='Refresh configuration').click()
    page.get_by_role('button', name='Check AI Engine', exact=True).click()
    expect(page.get_by_text('AI connection verified. A real model reply was received.')).to_be_visible()
    expect(page.get_by_role('heading', name='Tavily', exact=True)).to_be_visible()
    page.get_by_role('button', name='Check Tavily').click()
    expect(page.get_by_text('Tavily keyless Search and Extract returned usable results.')).to_be_visible()
    page.screenshot(path=str(root / 'keyless-tavily.png'))
    page.get_by_role('button', name='Continue').click()
    page.get_by_label('Absolute project folder path').fill(str(project))
    page.get_by_role('button', name='Authorize folder').click()
    expect(page.get_by_text('study-project', exact=True)).to_be_visible()
    page.get_by_role('button', name='Open my workspace').click()
    expect(page.get_by_role('heading', name=', Avery.', exact=False)).to_be_visible()
    assert page.request.get(f'{origin}/api/profile').json()['onboarded']
    assert 'groq-ui-fixture-key' not in page.request.get(f'{origin}/api/settings').text()

    go(page, 'Chat'); page.get_by_label('Message Cado').fill('Hello from the product test')
    page.get_by_role('button', name='Send message').click()
    expect(page.get_by_text('A connected fixture reply.')).to_be_visible()
    expect(page.get_by_text('Last reply · 15 reported tokens', exact=False)).to_be_visible()
    expect(page.locator('.history-title').first).to_be_visible()
    page.get_by_role('button', name='Rename Hello from the product test').click()
    expect(page.get_by_text('Renamed setup chat').first).to_be_visible()
    page.get_by_label('Search conversations').fill('Renamed setup')
    expect(page.locator('.history-title')).to_have_count(1)
    page.get_by_label('Search conversations').fill('')
    page.reload(wait_until='domcontentloaded')
    expect(page.get_by_role('heading', name=', Avery.', exact=False)).to_be_visible()
    expect(page.locator('.history-title').first).to_have_text('Renamed setup chat')

    go(page, 'Settings'); page.get_by_role('button', name='Working profile', exact=True).last.click()
    page.get_by_label('Preferred name').fill('Avery updated')
    page.get_by_role('button', name='Save profile').click()
    expect(page.get_by_text('Profile saved locally.')).to_be_visible()
    page.locator('.main-panel').evaluate('(element) => element.scrollTo(0, 0)')
    page.screenshot(path=str(root / 'settings-profile.png'))
    page.get_by_role('button', name='Notifications', exact=True).last.click()
    page.get_by_label('Quiet mode', exact=False).check()
    page.get_by_role('button', name='Save preferences').click()
    expect(page.get_by_text('Preferences saved locally.').first).to_be_visible()
    page.get_by_role('button', name='Send test notification').click()
    expect(page.get_by_text('Test added to your inbox.', exact=False)).to_be_visible()
    assert page.request.get(f'{origin}/api/settings').json()['quiet_mode']

    go(page, 'Tasks'); page.get_by_label('Task title').fill('Study exercises')
    page.get_by_role('button', name='Add task', exact=True).click()
    expect(page.get_by_text('Study exercises', exact=True)).to_be_visible()
    page.locator('.planner-item').filter(has_text='Study exercises').get_by_role('button', name='Edit').click()
    page.get_by_label('Task title').fill('Study Python exercises')
    page.get_by_role('button', name='Save task').click()
    page.get_by_label('Complete Study Python exercises').click()
    expect(page.get_by_label('Complete Study Python exercises')).to_be_checked()
    page.get_by_label('Reminder title').fill('Review project')
    page.get_by_label('Reminder time').fill('2030-01-01T10:00')
    page.get_by_role('button', name='Set reminder').click()
    expect(page.get_by_text('Review project', exact=True)).to_be_visible()
    page.get_by_label('Task goal').fill('Prepare tomorrow’s plan')
    page.get_by_label('Run at').fill('2030-01-02T08:00')
    page.get_by_role('button', name='Schedule goal').click()
    expect(page.get_by_text('Prepare tomorrow’s plan', exact=True)).to_be_visible()
    page.locator('.schedule-list').get_by_role('button', name='Pause').click()
    expect(page.locator('.schedule-list').get_by_text('paused', exact=False)).to_be_visible()
    page.locator('.schedule-list').get_by_role('button', name='Resume').click()
    expect(page.locator('.schedule-list').get_by_text('active', exact=False)).to_be_visible()

    go(page, 'Memory'); page.get_by_role('button', name='Add your first memory', exact=False).click()
    page.get_by_label('What should Cado remember?').fill('Prefers short examples')
    page.get_by_role('button', name='Save memory').click()
    expect(page.get_by_text('Prefers short examples', exact=True)).to_be_visible()
    page.get_by_label('Search memories').fill('short')
    expect(page.get_by_text('Prefers short examples', exact=True)).to_be_visible()
    go(page, 'Home')
    expect(page.get_by_role('heading', name=', Avery updated.', exact=False)).to_be_visible()
    page.screenshot(path=str(root / 'home.png'))
    assert page.request.get(f'{origin}/api/profile').json()['name'] == 'Avery updated'
    assert page.request.get(f'{origin}/api/memories').json()[0]['content'] == 'Prefers short examples'
    assert page.request.get(f'{origin}/api/memories/export').json()[0]['content'] == 'Prefers short examples'
    page.set_viewport_size({'width':390,'height':844})
    expect(page.get_by_role('button',name='Open menu')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    page.wait_for_function("document.querySelector('.sidebar').getBoundingClientRect().right <= 1")
    page.screenshot(path=str(root / 'mobile-home.png'))


def test_project_builder_manager_research_and_task_control_ui(product, monkeypatch):
    page, origin, root = product
    from app import tasks
    source_root = root / 'public-fixture'; source_root.mkdir()
    (source_root / 'official.html').write_text('<p>Applications close on March 15. Second-year students are eligible.</p>')
    (source_root / 'listing.html').write_text('<p>Applications close on March 21. Details may change.</p>')
    handler = functools.partial(SimpleHTTPRequestHandler, directory=source_root)
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as web:
        thread = threading.Thread(target=web.serve_forever, daemon=True); thread.start()
        public = f'http://127.0.0.1:{web.server_port}'
        monkeypatch.setenv('CADO_BROWSER_TEST_ORIGINS', public)
        official = f'{public}/official.html'; listing = f'{public}/listing.html'
        empty = root / 'builder'; empty.mkdir()
        repo = root / 'manager'; (repo / 'tests').mkdir(parents=True)
        (repo / 'answer.py').write_text('def greeting(): return "broken"\n')
        (repo / 'tests/test_answer.py').write_text('from answer import greeting\ndef test_demo(): assert greeting() == "ready"\n')
        (repo / 'TODO.md').write_text('Fix greeting before demo.\n')
        for args in (['init'], ['add','.'], ['-c','user.name=Fixture','-c','user.email=fixture@example.test','commit','-m','Fixture']):
            subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)
        (repo / 'draft.txt').write_text('Keep the unrelated draft.\n')
        original_test = (repo / 'tests/test_answer.py').read_text()
        def tool(name, **args): return {'action':'tool', 'tool':name, 'arguments':args, 'summary':name}
        def files(**contents): return tool('propose_changes', files=[{'path':path,'content':body} for path,body in contents.items()])
        def apply(task): return tool('apply_change', change_id=coding.list_changes(task['id'])[-1]['id'])
        final = {'action':'final', 'summary':'Fixture result delivered with recorded checks.'}
        scripts = {
            'Build fixture software': [tool('inspect_project'), files(**{'answer.py':'def greeting(): return "ready"\n', 'tests/test_answer.py':original_test, 'README.md':'# Fixture\nRun pytest.\n'}), apply, tool('run_project_check',check='pytest'), final],
            'Repair fixture demo': [tool('inspect_project'),tool('read_project_file',path='TODO.md'),tool('run_project_check',check='pytest'),files(**{'answer.py':'def greeting(): return "ready"\n'}),apply,tool('run_project_check',check='pytest'),final],
            'Clarify fixture goal': [{'action':'clarify','question':'Which subtotal should I use?','recommended':'20'},tool('calculate',expression='20 * 1.1'),final],
            'Compare fixture sources': [tool('browser_open',url=official),tool('browser_open',url=listing),tool('save_research_report',title='Fixture comparison',synthesis='The deadlines differ; verify funding separately.',claims=[{'claim':'Deadlines disagree','status':'conflicting','citations':[{'url':official,'quote':'Applications close on March 15.'},{'url':listing,'quote':'Applications close on March 21.'}]},{'claim':'Funding is unknown','status':'uncertain','citations':[]}]),final],
        }
        counters = {}
        async def plan(_): return ['Inspect the goal', 'Execute and verify']
        async def decision(task):
            index = counters.get(task['id'],0); counters[task['id']] = index+1
            action = scripts[task['goal']][index]
            return action(task) if callable(action) else action
        monkeypatch.setattr(agent_provider,'make_plan',plan); monkeypatch.setattr(agent_provider,'next_action',decision)
        try:
            assert page.request.put(f'{origin}/api/profile', data={'onboarded':True}).ok
            page.goto(origin,wait_until='domcontentloaded'); go(page,'Projects')
            register = page.locator('.project-register')
            register.locator('input').fill(str(empty)); register.get_by_role('button').click()
            expect(page.get_by_label('Select project')).not_to_have_value('')
            page.get_by_role('button',name='Inspect',exact=True).click()
            expect(page.get_by_text('0 accessible files',exact=False)).to_be_visible()
            page.get_by_label('pytest',exact=True).check()
            page.get_by_label('Task goal').fill('Build fixture software')
            page.get_by_role('button',name='Start task').click()
            expect(page.get_by_text('Approval needed',exact=True)).to_be_visible(timeout=15000)
            assert not (empty / 'answer.py').exists()
            page.screenshot(path=str(root / 'approval.png'))
            page.get_by_role('button',name='Approve action').click()
            expect(page.get_by_text('Approval needed',exact=True)).to_be_visible(timeout=15000)
            expect(page.locator('.approval-box')).to_contain_text('run_project_check',timeout=15000)
            page.get_by_role('button',name='Approve action').click()
            expect(page.locator('.task-state')).to_have_text('completed',timeout=20000)
            page.get_by_role('button',name='View evidence').click()
            expect(page.get_by_text('python -m pytest -q · Passed · exit 0')).to_be_visible()
            assert (empty/'README.md').is_file()
            page.screenshot(path=str(root / 'project-evidence.png'))

            register.locator('input').fill(str(repo)); register.get_by_role('button').click()
            expect(page.get_by_label('Select project').locator('option',has_text='manager')).to_have_count(1)
            page.get_by_label('Select project').select_option(label=f'manager — {repo}')
            page.get_by_label('Project autonomy').select_option('trusted')
            page.get_by_label('Task goal').fill('Repair fixture demo')
            page.get_by_role('button',name='Start task').click()
            expect(page.get_by_role('heading',name='Repair fixture demo')).to_be_visible()
            expect(page.locator('.task-state')).to_have_text('completed',timeout=20000)
            page.get_by_role('button',name='View evidence').click()
            expect(page.get_by_text('python -m pytest -q · Failed · exit 1')).to_be_visible()
            expect(page.get_by_text('python -m pytest -q · Passed · exit 0')).to_be_visible()
            assert (repo/'tests/test_answer.py').read_text()==original_test
            assert (repo/'draft.txt').read_text()=='Keep the unrelated draft.\n'

            go(page,'Research'); page.get_by_label('Research depth').select_option('thorough'); page.get_by_label('Focus (optional)').fill('Deadlines and funding'); page.get_by_label('Task goal').fill('Compare fixture sources')
            page.get_by_role('button',name='Start task').click()
            expect(page.locator('.task-state')).to_have_text('completed',timeout=25000)
            page.get_by_role('button',name='View evidence').click()
            expect(page.get_by_text('conflicting · Deadlines disagree')).to_be_visible()
            expect(page.get_by_text('uncertain · Funding is unknown')).to_be_visible()
            task = next(item for item in tasks.list_tasks() if item['goal']=='Compare fixture sources')
            evidence = page.request.get(f'{origin}/api/tasks/{task["id"]}/evidence').json()
            assert evidence['verification']['passed'] and all(item['page_retrieved'] for item in evidence['sources'])
            assert evidence['scope']['research_depth'] == 'thorough' and evidence['scope']['research_focus'] == 'Deadlines and funding'
            go(page,'Documents'); page.get_by_label('Search reports').fill('Fixture comparison')
            page.get_by_role('button',name='Fixture comparison',exact=False).click()
            expect(page.get_by_text('The deadlines differ; verify funding separately.',exact=False)).to_be_visible()
            with page.expect_download() as downloaded:
                page.get_by_role('button',name='Export report').click()
            path = downloaded.value.path()
            assert 'March 15' in Path(path).read_text()
            page.screenshot(path=str(root / 'research-report.png'))
            page.get_by_role('button', name='Close').click()

            go(page,'Tasks'); page.get_by_label('Task goal').fill('Clarify fixture goal'); page.get_by_role('button',name='Start task').click()
            expect(page.get_by_text('Clarification needed')).to_be_visible(timeout=15000)
            page.get_by_label('Your answer').fill('20'); page.get_by_role('button',name='Answer and resume').click()
            expect(page.locator('.task-state')).to_have_text('completed',timeout=15000)
            settings = page.request.get(f'{origin}/api/settings').json()
            assert page.request.put(f'{origin}/api/settings',data={**settings,'agent_queue_enabled':False}).ok
            go(page,'Tasks'); page.get_by_label('Task goal').fill('Hold this queued task')
            page.get_by_role('button',name='Start task').click()
            expect(page.locator('.task-state')).to_have_text('pending')
            page.get_by_title('Pause').click(); expect(page.locator('.task-state')).to_have_text('paused')
            page.get_by_title('Resume').click(); expect(page.locator('.task-state')).to_have_text('pending')
            page.get_by_title('Cancel').click(); expect(page.locator('.task-state')).to_have_text('cancelled')
            page.get_by_role('button',name='Stop all agent work').click()
            assert not page.request.get(f'{origin}/api/settings').json()['agent_queue_enabled']
        finally:
            web.shutdown(); thread.join(timeout=5)

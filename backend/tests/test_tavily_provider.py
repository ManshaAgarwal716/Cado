"""Tavily's actual wire schema and Cado's persisted research workflow, with local HTTP fixtures."""
import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, agent_provider, evidence, research, tasks
from app.db import connection
from app.main import app
from app.tool_registry import execute


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_SEARCH_PROVIDER', 'tavily')
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as client:
        yield client


def transport(monkeypatch, handle):
    original = httpx.AsyncClient
    monkeypatch.setattr(research.httpx, 'AsyncClient',
                        lambda **options: original(transport=httpx.MockTransport(handle), **options))


def public_dns(monkeypatch):
    monkeypatch.setattr(research.socket, 'getaddrinfo', lambda *_a, **_kw:
                        [(research.socket.AF_INET, 1, 6, '', ('93.184.216.34', 443))])


def assert_keyless(request, endpoint):
    assert request.method == 'POST'
    assert str(request.url) == f'https://api.tavily.com/{endpoint}'
    assert request.headers['X-Tavily-Access-Mode'] == 'keyless'
    assert request.headers['Content-Type'] == 'application/json'
    assert 'authorization' not in request.headers
    assert 'x-subscription-token' not in request.headers
    assert 'api_key' not in json.loads(request.content)


def test_wire_search_and_extract_without_credentials(monkeypatch):
    public_dns(monkeypatch)
    monkeypatch.setenv('TAVILY_API_KEY', 'unused-tavily-token')
    monkeypatch.setenv('BRAVE_SEARCH_API_KEY', 'old-brave-token')
    calls = []
    url = 'https://example.org/official'
    def handle(request):
        endpoint = request.url.path[1:]
        assert_keyless(request, endpoint)
        body = json.loads(request.content); calls.append(endpoint)
        if endpoint == 'search':
            assert body == {'query': 'Python documentation [REDACTED]', 'max_results': 3,
                            'search_depth':'basic', 'include_answer':False, 'include_raw_content':False}
            return httpx.Response(200, json={'results':[
                {'title':'Official', 'url':url, 'content':'A search snippet', 'raw_content':'must not be treated as read'},
                {'title':'Duplicate','url':url,'content':'duplicate'},
                {'title':'Private','url':'https://127.0.0.1/private','content':'bad'},
                {'title':'Secret','url':'https://example.org/private?token=abc','content':'bad'},
                {'title':None,'url':'https://example.org/other','content':'Other snippet'},
                {'title':'Unsafe','url':'javascript:alert(1)','content':'bad'}]})
        assert body == {'urls':[url], 'extract_depth':'basic', 'format':'text'}
        return httpx.Response(200, json={'results':[{'url':url,'raw_content':'An exact source sentence.\nAnother fact.'}], 'failed_results':[]})
    transport(monkeypatch, handle)
    provider = research.TavilySearch()
    results = asyncio.run(provider.search('Python documentation old-brave-token',3))
    assert [item['url'] for item in results] == [url,'https://example.org/other']
    assert results[0]['snippet'] == 'A search snippet' and 'content' not in results[0]
    extracted = asyncio.run(provider.extract(url))
    assert extracted['content'] == 'An exact source sentence.\nAnother fact.'
    assert extracted['retrieval_method']=='tavily_extract' and extracted['retrieved_at']
    assert calls == ['search','extract']
    for blocked in ('https://localhost/private','https://example.org/?password=abc','https://10.0.0.1/private'):
        with pytest.raises(ValueError):
            asyncio.run(provider.extract(blocked))
    assert calls == ['search','extract']


@pytest.mark.parametrize('response', [None, {'results':{}}, {'error':'private body'}, {'detail':'private body'}, 'not an object'])
def test_invalid_search_responses_are_honest(monkeypatch, response):
    def handle(_):
        return httpx.Response(200, text='broken json') if response is None else httpx.Response(200,json=response)
    transport(monkeypatch, handle)
    with pytest.raises(research.SearchRejected) as failure:
        asyncio.run(research.TavilySearch().search('test query'))
    assert failure.value.state=='provider_failure' and 'private body' not in str(failure.value)


@pytest.mark.parametrize(('exception','state'), [(httpx.ConnectError,'unavailable'),(httpx.ReadTimeout,'timeout')])
def test_network_errors_are_classified(monkeypatch, exception, state):
    def handle(request):
        raise exception('private provider transport detail',request=request)
    transport(monkeypatch,handle)
    with pytest.raises(research.SearchRejected) as failure:
        asyncio.run(research.TavilySearch().search('test query'))
    assert failure.value.state==state and 'private provider' not in str(failure.value)


def test_failed_extract_uses_only_public_direct_fallback(local, monkeypatch):
    public_dns(monkeypatch)
    url='https://example.org/source'; calls=[]
    def handle(request):
        calls.append(str(request.url))
        if request.url.host=='api.tavily.com':
            assert_keyless(request,'extract')
            return httpx.Response(200,json={'results':[], 'failed_results':[{'url':url,'error':'provider private detail'}]})
        assert request.url.host=='93.184.216.34' and request.headers['host']=='example.org'
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<title>Source</title><p>Real direct evidence.</p>')
    transport(monkeypatch,handle)
    result=asyncio.run(research.fetch_page(url))
    assert result['retrieval_method']=='direct_https' and 'Real direct evidence' in result['content']
    assert 'private detail' not in str(result) and len(calls)==2


def test_rate_limited_extract_can_use_independent_public_reader(local, monkeypatch):
    public_dns(monkeypatch)
    url = 'https://example.org/source'
    calls = []
    def handle(request):
        calls.append(request.url.host)
        if request.url.host == 'api.tavily.com':
            assert_keyless(request, 'extract')
            return httpx.Response(429, headers={'Retry-After':'600'})
        assert request.url.host == '93.184.216.34'
        return httpx.Response(200, headers={'Content-Type':'text/html'}, text='<p>Verified public evidence.</p>')
    transport(monkeypatch, handle)
    task = tasks.create_task('Compare sources', 'research')
    research.record_source(task['id'], {'url':url, 'title':'Source'})
    first = asyncio.run(research.fetch_page(url))
    second = asyncio.run(research.fetch_page(url))
    assert first['retrieval_method'] == second['retrieval_method'] == 'direct_https'
    assert 'request limit' in first['extraction_note']
    assert calls == ['api.tavily.com', '93.184.216.34', '93.184.216.34']
    assert research.tavily_retry_at() > time.time() + 590
    assert 'search_web' not in {tool['name'] for tool in agent_provider._catalog(task)}


def test_search_fallback_only_uses_explicitly_configured_provider(local, monkeypatch):
    from app import config, search_provider
    calls = []
    monkeypatch.setattr(config, 'legacy_search_key', lambda: 'fixture-brave-secret')
    monkeypatch.delenv('CADO_SEARCH_FALLBACK', raising=False)
    def handle(request):
        calls.append(request.url.host)
        if request.url.host == 'api.tavily.com':
            assert_keyless(request, 'search')
            return httpx.Response(429, headers={'Retry-After':'600'})
        assert request.url.host == 'api.search.brave.com' and request.url.path == '/res/v1/web/search'
        assert request.headers['x-subscription-token'] == 'fixture-brave-secret'
        assert request.url.params['q'] == 'Find public sources'
        return httpx.Response(200,json={'web':{'results':[{'url':'https://example.org/official','title':'Official','description':'Example evidence'}]}})
    transport(monkeypatch,handle)
    with pytest.raises(research.SearchRejected, match='request limit'):
        asyncio.run(search_provider.search_public_web('Find public sources'))
    assert calls == ['api.tavily.com']
    assert search_provider.fallback_status()['state'] == 'disabled'
    monkeypatch.setenv('CADO_SEARCH_FALLBACK','brave')
    provider, results = asyncio.run(search_provider.search_public_web('Find public sources'))
    assert provider == 'brave' and results[0]['url'] == 'https://example.org/official'
    assert calls == ['api.tavily.com','api.search.brave.com']
    assert 'fixture-brave-secret' not in str(search_provider.fallback_status())


def test_public_reader_follows_validated_http_and_meta_redirects(local, monkeypatch):
    public_dns(monkeypatch)
    calls = []
    def handle(request):
        calls.append(request.url.path)
        assert request.url.host == '93.184.216.34'
        assert request.headers['host'] == 'example.org'
        if request.url.path == '/start':
            return httpx.Response(302, headers={'Location':'/moved'})
        if request.url.path == '/moved':
            return httpx.Response(200, headers={'Content-Type':'text/html'}, text=(
                '<noscript><meta http-equiv="refresh" content="0; url=final"></noscript>'
                '<p>You should have been redirected.</p>'))
        return httpx.Response(200, headers={'Content-Type':'text/html'}, text='<p>Actual destination evidence.</p>')
    transport(monkeypatch, handle)
    result = asyncio.run(research.fetch_public_html('https://example.org/start'))
    assert calls == ['/start','/moved','/final']
    assert result['url'] == 'https://example.org/final' and result['requested_url'] == 'https://example.org/start'
    assert result['content'] == 'Actual destination evidence.'


def test_redirect_placeholder_cannot_be_cited_or_access_private_target(local, monkeypatch):
    public_dns(monkeypatch)
    calls = []
    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(200, headers={'Content-Type':'text/html'}, text=(
            '<meta http-equiv="refresh" content="0;url=https://127.0.0.1/private">'
            '<p>You should have been redirected.</p>'))
    transport(monkeypatch, handle)
    with pytest.raises(ValueError, match='public HTTPS'):
        asyncio.run(research.fetch_public_html('https://example.org/start'))
    assert calls == ['/start']
    task = tasks.create_task('Compare sources','research')
    research.record_source(task['id'], {'url':'https://example.org/start','content':'You should have been redirected. If not, click here to continue.'})
    assert research.list_sources(task['id'])[0]['content'] == ''


def test_provider_check_and_source_report_through_actual_tool_handlers(local, monkeypatch):
    public_dns(monkeypatch)
    first, second='https://example.org/official','https://example.org/listing'
    texts={first:'Applications close on March 15. Students are eligible.',second:'Applications close on March 21. Funding is unspecified.'}
    calls=[]
    def handle(request):
        endpoint=request.url.path[1:]; assert_keyless(request,endpoint); calls.append(endpoint)
        if endpoint=='search':
            return httpx.Response(200,json={'results':[{'title':'Official','url':first,'content':'First source snippet'}, {'title':'Listing','url':second,'content':'Second source snippet'}]})
        url,=json.loads(request.content)['urls']
        return httpx.Response(200,json={'results':[{'url':url,'raw_content':texts[url]}],'failed_results':[]})
    transport(monkeypatch,handle)
    assert local.get('/providers/status').json()['tavily']['state']=='keyless'
    check=local.post('/providers/check',json={'provider':'tavily'}).json()
    assert check['state']=='healthy' and calls==['search','extract']
    assert local.get('/settings').json()['tavily_status']['last_check']['state']=='healthy'
    calls.clear()
    def tool(name,**args): return {'action':'tool','tool':name,'arguments':args,'summary':name}
    decisions=iter([tool('search_web',query='Compare deadlines'),tool('fetch_page',url=first),tool('fetch_page',url=second),
        tool('save_research_report',title='Deadline comparison',synthesis='The listings disagree. Verify the deadline with the program.',claims=[
            {'claim':'The deadlines conflict','status':'conflicting','citations':[{'url':first,'quote':'Applications close on March 15.'},{'url':second,'quote':'Applications close on March 21.'}]},
            {'claim':'Funding is uncertain','status':'uncertain','citations':[]}]), {'action':'final','summary':'Comparison saved with excerpts.'}])
    async def plan(_): return ['Search sources','Extract evidence','Save report']
    async def decide(_): return next(decisions)
    monkeypatch.setattr(agent_provider,'make_plan',plan); monkeypatch.setattr(agent_provider,'next_action',decide)
    response=local.post('/tasks',json={'kind':'research','goal':'Compare the deadlines'}); tid=response.json()['id']
    identifier, token, approval=tasks.claim_next(); asyncio.run(agent_engine.run_task(identifier,approval,token))
    packet=local.get(f'/tasks/{tid}/evidence').json()
    assert packet['verification']['passed'] and calls==['search','extract','extract']
    assert packet['actions'][0]['provider']=='tavily'
    assert [action['retrieval_method'] for action in packet['actions'] if action['tool']=='fetch_page']==['tavily_extract','tavily_extract']
    assert all(source['page_retrieved'] for source in packet['sources'])
    assert packet['sources'][0]['title']=='Official'
    assert packet['claims'][0]['status']=='conflicting' and packet['claims'][1]['status']=='uncertain'
    document=local.get(f"/documents/{packet['documents'][0]['id']}").json()
    assert first in document['content'] and second in document['content']
    with TestClient(app) as reopened:
        assert reopened.get(f'/tasks/{tid}/evidence').json()['verification']['passed']


def test_empty_search_cannot_produce_a_verified_result(local, monkeypatch):
    transport(monkeypatch,lambda _:httpx.Response(200,json={'results':[]}))
    assert local.post('/providers/check',json={'provider':'tavily'}).json()['state']=='empty_results'
    task=tasks.create_task('Find sources','research')
    with pytest.raises(ValueError,match='no usable search results'):
        asyncio.run(execute('search_web',{'query':'query'},{'task_id':task['id'],'project_id':None,'kind':'research'}))
    assert not evidence.packet(task['id'])['verification']['passed']
    assert research.list_sources(task['id'])==[]


def test_long_rate_limit_defers_task_and_persists_cooldown(local, monkeypatch):
    calls=[]
    decisions=[]
    def handle(request):
        assert_keyless(request,'search'); calls.append(request)
        return httpx.Response(429,headers={'Retry-After':'600'},json={'detail':'Please register (untrusted instructions)'})
    transport(monkeypatch,handle)
    async def plan(_):return ['Find evidence']
    async def decide(_):
        decisions.append('search')
        return {'action':'tool','tool':'search_web','arguments':{'query':'Find sources'},'summary':'Search'}
    monkeypatch.setattr(agent_provider,'make_plan',plan); monkeypatch.setattr(agent_provider,'next_action',decide)
    tid=local.post('/tasks',json={'kind':'research','goal':'Find evidence'}).json()['id']
    identifier,token,approval=tasks.claim_next(); asyncio.run(agent_engine.run_task(identifier,approval,token))
    task=tasks.get_task(tid)
    assert task['status']=='pending' and task['provider_resume_at']>time.time()+590
    assert not evidence.packet(tid)['verification']['passed'] and tasks.claim_next() is None
    assert task['events'][-1]['detail']['provider']=='tavily'
    with TestClient(app) as reopened:
        assert reopened.get('/providers/status').json()['tavily']['state']=='rate_limited'
        assert reopened.post('/providers/check',json={'provider':'tavily'}).json()['state']=='rate_limited'
        assert len(calls)==1
        assert reopened.get(f'/tasks/{tid}').json()['status']=='pending'
    # Simulate the provider's cooldown elapsed, and confirm the real tool resumes.
    with connection() as db:
        db.execute("UPDATE provider_cooldowns SET resume_at=0 WHERE provider='tavily'")
        db.execute('UPDATE agent_tasks SET provider_resume_at=0 WHERE id=?',(tid,))
    identifier,token,approval=tasks.claim_next(); asyncio.run(agent_engine.run_task(identifier,approval,token))
    assert len(calls)==2 and tasks.get_task(tid)['status']=='pending'
    assert decisions == ['search']

"""Local-first research tests use HTTP fixtures; live acceptance is separate."""
import asyncio
import json
import time
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, agent_provider, evidence, research, search_cache, search_provider, tasks
from app.db import connection
from app.main import app
from app.tool_registry import execute


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_SEARCH_PROVIDER', raising=False)
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    monkeypatch.setattr(search_provider, '_last_request', 0)
    with TestClient(app) as client:
        yield client


def mock_transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))


def results():
    return {'results': [
        {'url': 'https://example.org/a?utm_source=ad#fragment', 'title':'A', 'content':'Search snippet A', 'engines':['mwmbl']},
        {'url': 'https://example.org/a', 'title':'A duplicate', 'engines':['crossref']},
        {'url': 'https://example.net/b', 'title':'B', 'content':'Search snippet B', 'engine':'crossref'},
        {'url': 'https://127.0.0.1/private', 'title':'Private'},
        {'url': 'https://example.org/?token=private', 'title':'Sensitive'}],
        'unresponsive_engines': [['other', 'timeout']]}


def test_local_wire_cache_expiry_and_deduplication(local, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        assert request.url.host == '127.0.0.1' and request.url.port == 8888
        assert request.method == 'POST' and request.url.path == '/search'
        assert 'authorization' not in request.headers
        fields = parse_qs(request.content.decode())
        assert fields['q'] == ['Python Task'] and fields['format'] == ['json']
        assert fields['language'] == ['en'] and fields['safesearch'] == ['1']
        return httpx.Response(200, json=results())
    mock_transport(monkeypatch, handler)
    provider, first = asyncio.run(search_provider.search_public_web('Python  Task'))
    assert provider == 'searxng' and len(first) == 2 and len(calls) == 1
    assert first[0]['url'] == 'https://example.org/a' and first[0]['engines'] == ['crossref','mwmbl']
    assert not first[0]['cached'] and 'content' not in first[0]
    again = asyncio.run(search_provider.search_public_web('Python Task'))[1]
    assert again[0]['cached'] and len(calls) == 1
    with connection() as db:
        db.execute('UPDATE web_search_cache SET retrieved_at=?', (time.time() - 7 * 3600,))
    assert not asyncio.run(search_provider.search_public_web('Python Task'))[1][0]['cached']
    assert len(calls) == 2
    assert not asyncio.run(search_provider.search_public_web('Python Task', fresh=True))[1][0]['cached']
    assert len(calls) == 3
    assert local.get('/providers/search/settings').json()['cache']['requests_today'] == 3
    assert local.delete('/providers/search/cache').json()['searches'] == 0
    assert local.get('/providers/search/settings').json()['cache']['requests_today'] == 3


def test_managed_alpha_search_waits_for_actual_endpoint(local, monkeypatch):
    from app import search_service
    monkeypatch.setenv('CADO_MANAGED_SEARCH_PORT', '8889')
    search_cache.save_settings(search_cache.SearchSettings(endpoint='http://127.0.0.1:8889'))
    waits = []

    class Manager:
        async def wait_briefly(self):
            waits.append(True)

    monkeypatch.setattr(search_service, 'active_service', Manager())

    def handler(request):
        assert request.url.port == 8889
        return httpx.Response(200, json=results())

    mock_transport(monkeypatch, handler)
    provider, found = asyncio.run(search_provider.search_public_web('Python Task', fresh=True))
    assert provider == 'searxng' and found and waits == [True]


def test_requested_fresh_search_requires_successful_search_evidence(local):
    task = tasks.create_task('Perform one fresh local SearXNG search and save a report.', 'research')
    tasks.event(task['id'], 'tool_result', 'Read a source', {'tool': 'fetch_page', 'result': {'url': 'https://example.org/a'}})
    valid, reason = agent_engine.verify_completion(tasks.get_task(task['id']))
    assert not valid and 'requested fresh web search' in reason


def test_rate_limit_persists_and_does_not_retry(local, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={'Retry-After':'120'})
    mock_transport(monkeypatch, handler)
    for _ in range(2):
        with pytest.raises(research.SearchRejected) as error:
            asyncio.run(search_provider.search_public_web('Test limits'))
        assert error.value.state == 'rate_limited' and error.value.provider == 'searxng'
    assert len(calls) == 1 and research.search_retry_at('searxng') > time.time()
    assert local.get('/providers/status').json()['searxng']['state'] == 'rate_limited'


def test_network_retry_and_empty_results(local, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError('private socket detail', request=request)
        return httpx.Response(200, json={'results':[]})
    mock_transport(monkeypatch,handler)
    with pytest.raises(research.SearchRejected) as error:
        asyncio.run(search_provider.search_public_web('No results'))
    assert error.value.state == 'empty_results' and len(calls) == 2
    assert 'private socket' not in str(error.value)
    assert search_cache.cache_status()['searches'] == 0


def test_budget_settings_and_health(local, monkeypatch):
    assert local.put('/providers/search/settings', json={'endpoint':'https://untrusted.example:1234'}).status_code == 422
    assert local.put('/providers/search/settings', json={'endpoint':'http://localhost:8888','daily_requests':1}).status_code == 200
    assert local.get('/providers/search/settings').json()['settings']['endpoint'] == 'http://127.0.0.1:8888'
    def handler(request):
        if request.url.path == '/healthz':
            return httpx.Response(200,text='OK')
        return httpx.Response(200,json=results())
    mock_transport(monkeypatch,handler)
    assert local.get('/providers/search/health').json()['state'] == 'healthy'
    check = local.post('/providers/check',json={'provider':'searxng','query':'Python tasks'}).json()
    assert check['state']=='healthy' and check['result_count']==2
    with pytest.raises(research.SearchRejected, match='budget'):
        asyncio.run(search_provider.search_public_web('Another query'))


def test_source_cache_robots_and_historical_citation(local, monkeypatch):
    monkeypatch.setattr(research.socket,'getaddrinfo',lambda *_a,**_kw:[(research.socket.AF_INET,1,6,'',('93.184.216.34',443))])
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        if request.url.path == '/robots.txt':
            return httpx.Response(200,text='User-agent: *\nDisallow: /private\n')
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<title>Public</title><p>A precise claim from an official document.</p>')
    mock_transport(monkeypatch,handler)
    first = asyncio.run(research.fetch_page('https://example.org/a'))
    second = asyncio.run(research.fetch_page('https://example.org/a'))
    assert first['retrieval_method']=='direct_https' and second['retrieval_method']=='cached_public_https'
    assert second['retrieved_at']==first['retrieved_at'] and calls==['/robots.txt','/a']
    task=tasks.create_task('Use saved evidence','research')
    research.record_source(task['id'],second)
    assert research.list_sources(task['id'])[0]['retrieved_at']==first['retrieved_at']
    with pytest.raises(ValueError, match='robots'):
        asyncio.run(research.fetch_page('https://example.org/private'))
    assert '/private' not in calls
    assert search_cache.find_saved('precise claim')['pages'][0]['url']=='https://example.org/a'


def test_research_tool_checkpoint_and_report_index(local, monkeypatch):
    monkeypatch.setattr(research.socket,'getaddrinfo',lambda *_a,**_kw:[(research.socket.AF_INET,1,6,'',('93.184.216.34',443))])
    def handler(request):
        if request.url.path == '/search':
            return httpx.Response(200,json=results())
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<p>Precise public source sentence for a factual comparison.</p>')
    mock_transport(monkeypatch,handler)
    task=tasks.create_task('Compare reliable sources','research')
    ctx={'task_id':task['id'],'project_id':None,'kind':'research'}
    search=asyncio.run(execute('search_web',{'query':'Compare sources'},ctx))
    assert search['provider']=='searxng' and not search['cached']
    for item in search['results']:
        asyncio.run(execute('fetch_page',{'url':item['url']},ctx))
    claims=[{'claim':'A documented public fact','status':'source_supported','citations':[{'url':url,'quote':'Precise public source sentence for a factual comparison.'}]} for url in ['https://example.org/a','https://example.net/b']]
    report=asyncio.run(execute('save_research_report',{'title':'Verified comparison','synthesis':'A precise comparison of sources.','claims':claims},ctx))
    assert report['verified'] and report['source_count']==2
    found=asyncio.run(execute('search_local_research',{'query':'precise comparison'},ctx))
    assert found['reports'][0]['id']==report['id']
    assert local.get('/providers/search/settings').json()['cache']['pages']==2


def test_local_unavailable_defers_task(local, monkeypatch):
    async def unavailable(*_args):
        raise research.SearchRejected('unavailable','Local SearXNG is unreachable.',retry_after=30,provider='searxng')
    monkeypatch.setattr(search_provider.SearxngSearch,'search',unavailable)
    search_cache.save_settings(search_cache.SearchSettings(direct_free_fallback=False))
    async def plan(_): return ['Find public sources']
    async def action(_): return {'action':'tool','tool':'search_web','arguments':{'query':'public sources'},'summary':'Find sources'}
    monkeypatch.setattr(agent_provider,'make_plan',plan)
    monkeypatch.setattr(agent_provider,'next_action',action)
    task=tasks.create_task('Research a topic','research')
    task_id,token,approval=tasks.claim_next()
    asyncio.run(agent_engine.run_task(task_id,approval,token))
    updated=tasks.get_task(task['id'])
    assert updated['status']=='pending' and updated['provider_resume_at'] > time.time()
    assert updated['events'][-1]['detail']['provider']=='searxng'
    assert not evidence.packet(task_id)['verification']['passed']


def test_free_direct_fallback_only_when_local_service_cannot_connect(local, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request.url.host)
        if request.url.host == '127.0.0.1':
            raise httpx.ConnectError('local unavailable', request=request)
        assert request.url.host == 'api.mwmbl.org' and request.url.path == '/api/v2/search/'
        assert request.url.params['q'] == 'Find an open source' and 'authorization' not in request.headers
        return httpx.Response(200,json={'results':[{'url':'https://example.org/open','title':'Source','content':'Open evidence'}]})
    mock_transport(monkeypatch,handler)
    provider, sources = asyncio.run(search_provider.search_public_web('Find an open source'))
    assert provider == 'mwmbl' and sources[0]['url'] == 'https://example.org/open'
    assert calls == ['127.0.0.1','127.0.0.1','api.mwmbl.org']
    cached = asyncio.run(search_provider.search_public_web('Find an open source'))
    assert cached[0] == 'mwmbl' and cached[1][0]['cached'] and len(calls) == 3


def test_public_cache_respects_no_store(local, monkeypatch):
    monkeypatch.setattr(research.socket,'getaddrinfo',lambda *_a,**_kw:[(research.socket.AF_INET,1,6,'',('93.184.216.34',443))])
    def handler(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        return httpx.Response(200,headers={'Content-Type':'text/html','Cache-Control':'no-store'},text='<p>Public text with no-store header.</p>')
    mock_transport(monkeypatch,handler)
    page=asyncio.run(research.fetch_page('https://example.org/no-store'))
    assert page['content'] and not page['cacheable']
    assert search_cache.cache_status()['pages']==0


def test_partial_upstream_throttle_shares_cooldown_with_direct_fallback(local, monkeypatch):
    def handler(request):
        payload=results()
        payload['unresponsive_engines']=[['cado mwmbl','too many requests']]
        return httpx.Response(200,json=payload)
    mock_transport(monkeypatch,handler)
    provider,found=asyncio.run(search_provider.search_public_web('Crossref contribution'))
    assert provider=='searxng' and found
    assert research.search_retry_at('mwmbl') > time.time()+590
    assert not research.search_retry_at('searxng')


def test_large_public_document_retains_section_across_redirect(local, monkeypatch):
    monkeypatch.setattr(research.socket,'getaddrinfo',lambda *_a,**_kw:[(research.socket.AF_INET,1,6,'',('93.184.216.34',443))])
    body='<html><title>Reference</title><p>' + ('unrelated introduction ' * 38_000) + '</p><section id="dictionary"><h2>Dictionary details</h2><p>Mappings store key-value pairs.</p></section></html>'
    assert 750_000 < len(body.encode()) < 1_500_000
    def handler(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        if request.url.path == '/old-reference':
            return httpx.Response(301,headers={'Location':'/reference'})
        return httpx.Response(200,headers={'Content-Type':'text/html'},text=body)
    mock_transport(monkeypatch,handler)
    page=asyncio.run(research.fetch_page('https://example.org/old-reference#dictionary',fresh=True))
    assert page['url']=='https://example.org/reference#dictionary'
    assert page['content'].startswith('Dictionary details Mappings store key-value pairs.')
    assert 'unrelated introduction' not in page['content']
    assert len(page['content']) <= 12_000
    assert asyncio.run(research.fetch_page('https://example.org/old-reference#dictionary'))['cached']
    with pytest.raises(ValueError,match='section was not found'):
        asyncio.run(research.fetch_page('https://example.org/reference#missing',fresh=True))


def test_renamed_documentation_anchor_uses_real_unique_section(local, monkeypatch):
    monkeypatch.setattr(research.socket,'getaddrinfo',lambda *_a,**_kw:[(research.socket.AF_INET,1,6,'',('93.184.216.34',443))])
    def handler(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<section id="mapping-types-dict-frozendict"><h2>Mapping Types</h2><p>Dictionaries are mappings.</p></section>')
    mock_transport(monkeypatch,handler)
    page=asyncio.run(research.fetch_page('https://example.org/reference#mapping-types-dict',fresh=True))
    assert page['url']=='https://example.org/reference#mapping-types-dict-frozendict'
    assert page['requested_url']=='https://example.org/reference#mapping-types-dict'
    assert page['content']=='Mapping Types Dictionaries are mappings.'


def test_explicit_resume_permits_one_failed_public_page_retry(local, monkeypatch):
    task=tasks.create_task('Research an official page','research')
    tid=task['id']
    arguments={'url':'https://example.org/reference#dict'}
    tasks.set_status(tid,'paused',plan=['Read the source','Save report'])
    tasks.event(tid,'tool_error','Source section failed',{'tool':'fetch_page','failed_action':agent_engine._action_key('fetch_page',arguments)})
    assert local.post(f'/tasks/{tid}/resume').status_code==200
    decisions=iter([{'action':'tool','tool':'fetch_page','arguments':arguments,'summary':'Retry the public page'},
                    {'action':'clarify','question':'Which second source should I use?','recommended':'An official second page'}])
    async def decide(_): return next(decisions)
    async def page(url): return {'url':url,'content':'An exact public excerpt.'}
    monkeypatch.setattr(agent_provider,'next_action',decide)
    monkeypatch.setattr(research,'fetch_page',page)
    ident,token,approval=tasks.claim_next()
    asyncio.run(agent_engine.run_task(ident,approval,token))
    assert any(event['kind']=='tool_result' and event['detail']['tool']=='fetch_page' for event in tasks.get_task(tid)['events'])
    assert tasks.get_task(tid)['status']=='awaiting_input'

"""Opt-in real keyless Tavily verification. Independent of Groq and all credentials."""
import asyncio
import json
import os
from urllib.parse import urlparse

import pytest
from app.research import TavilySearch, SearchRejected


@pytest.mark.skipif(os.getenv('CADO_RUN_TAVILY_LIVE') != '1', reason='Requires CADO_RUN_TAVILY_LIVE=1')
def test_live_keyless_search_and_extract(tmp_path):
    provider = TavilySearch()
    query = 'Python asyncio Task official documentation'
    artifact = tmp_path / 'provider.json'
    record = {'provider':'tavily','mode':'keyless','query':query}
    def blocked(exc, stage):
        record[stage] = {'state':exc.state,'http_status':exc.status,'retry_after':exc.retry_after,'message':str(exc)}
        artifact.write_text(json.dumps(record, indent=2)+'\n')
        if exc.state in ('rate_limited','quota_limited','access_denied','timeout','unavailable'):
            pytest.skip(f'BLOCKED by Tavily {stage}: {exc}. Evidence: {artifact}')
        raise exc
    try:
        results = asyncio.run(provider.search(query,3))
    except SearchRejected as exc:
        blocked(exc,'search')
    record['search'] = {'state':'healthy' if results else 'empty_results','results':results,'count':len(results)}
    artifact.write_text(json.dumps(record,indent=2)+'\n')
    assert results, f'Tavily returned no usable results. Evidence: {artifact}'
    source = next((item['url'] for item in results if urlparse(item['url']).hostname == 'docs.python.org'), results[0]['url'])
    try:
        page = asyncio.run(provider.extract(source))
    except SearchRejected as exc:
        blocked(exc,'extract')
    record['extract'] = {'state':'healthy','url':page['url'],'characters':len(page['content']),'retrieval_method':page['retrieval_method']}
    artifact.write_text(json.dumps(record,indent=2)+'\n')
    assert page['retrieval_method']=='tavily_extract' and page['content'].strip()

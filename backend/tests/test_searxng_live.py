"""Opt-in genuine localhost SearXNG and public HTTPS validation."""
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app import research, search_cache, search_provider
from app.main import app


@pytest.mark.skipif(os.getenv('CADO_RUN_SEARXNG_LIVE') != '1', reason='Requires running local SearXNG and CADO_RUN_SEARXNG_LIVE=1')
def test_live_local_search_cache_and_extract(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'live.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.setenv('CADO_SEARCH_PROVIDER', 'searxng')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    artifact = tmp_path / 'provider.json'
    with TestClient(app):
        health = asyncio.run(search_provider.SearxngSearch().health())
        record = {'service_healthy':health}
        artifact.write_text(json.dumps(record,indent=2)+'\n')
        assert health, 'Local SearXNG service is not reachable'
        query = 'Python asyncio Task documentation'
        provider, results = asyncio.run(search_provider.search_public_web(query, fresh=True))
        assert provider == 'searxng' and results and all(not item['cached'] for item in results)
        record['search'] = {'provider':provider, 'results':results}
        artifact.write_text(json.dumps(record,indent=2)+'\n')
        usage = search_cache.cache_status()['requests_today']
        cached_provider, cached = asyncio.run(search_provider.search_public_web(query))
        assert cached_provider == provider and all(item['cached'] for item in cached)
        assert search_cache.cache_status()['requests_today'] == usage
        record['cache_hit'] = True
        source = next(item['url'] for item in results if urlparse(item['url']).hostname == 'docs.python.org')
        page = asyncio.run(research.fetch_page(source, fresh=True))
        assert page['content'] and page['retrieval_method'] == 'direct_https'
        record['extract'] = {'url':page['url'], 'retrieval_method':page['retrieval_method'], 'characters':len(page['content']), 'retrieved_at':page['retrieved_at'], 'cacheable':page['cacheable']}
        record['cache_status'] = search_cache.cache_status()
        artifact.write_text(json.dumps(record,indent=2)+'\n')

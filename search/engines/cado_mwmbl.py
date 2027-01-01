"""SearXNG engine for Mwmbl's documented anonymous v2 public search API."""
from urllib.parse import urlencode
from searx.result_types import EngineResults
from searx.utils import searxng_useragent

about = {'website': 'https://developer.mwmbl.org/', 'use_official_api': True,
         'require_api_key': False, 'results': 'JSON'}
categories = ['general']
paging = False


def request(query, params):
    params['url'] = 'https://api.mwmbl.org/api/v2/search/?' + urlencode({'q': query})
    params['headers']['User-Agent'] = searxng_useragent()
    # This public API accepts ordinary HTTPS. No browser impersonation is needed.
    params['impersonate'] = 'none'
    return params


def response(resp):
    results = EngineResults()
    for item in resp.json().get('results', []):
        if isinstance(item.get('url'), str):
            results.add(results.types.MainResult(url=item['url'], title=str(item.get('title') or ''),
                                                content=str(item.get('content') or item.get('extract') or '')))
    return results

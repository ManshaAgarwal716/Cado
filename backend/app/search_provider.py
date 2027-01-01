"""Local-first public web search with bounded, explicitly enabled fallbacks."""
import asyncio
import json
import random
import time
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import os
import httpx

from . import config, research, search_cache
from .workspace import redact_secrets


def fallback_status() -> dict:
    enabled = os.getenv('CADO_SEARCH_FALLBACK', '').strip().lower() == 'brave'
    configured = enabled and bool(config.legacy_search_key())
    retry_at = research.search_retry_at('brave') if enabled else None
    return {'provider': 'brave' if enabled else None, 'credential_configured': configured,
            'state': 'disabled' if not enabled else 'missing_key' if not configured else 'rate_limited' if retry_at else 'configured',
            'retry_at': retry_at}


class BraveSearch:
    """Optional explicit fallback; an old credential never activates it automatically."""

    async def search(self, query: str, count: int = 5) -> list[dict]:
        key = config.legacy_search_key()
        if not key:
            raise research.SearchRejected('missing_key', 'The optional Brave fallback has no configured API key.', provider='brave')
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
                async with client.stream('GET', 'https://api.search.brave.com/res/v1/web/search',
                                         params={'q':redact_secrets(query)[:400], 'count':max(1, min(count, 10))},
                                         headers={'X-Subscription-Token':key, 'Accept':'application/json'}) as response:
                    status = response.status_code
                    if not response.is_success:
                        state = ('rate_limited' if status == 429 else 'quota_limited' if status == 402 else
                                 'access_denied' if status in (401,403,422) else 'unavailable' if status >= 500 else 'provider_failure')
                        raise research.SearchRejected(state, f'Optional Brave Search returned HTTP {status}.', status=status,
                            retry_after=research._retry_after(response) if status == 429 else None, provider='brave')
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 2_000_000:
                            raise research.SearchRejected('provider_failure', 'Optional Brave response exceeded 2 MB.', provider='brave')
                        body.extend(chunk)
            data = json.loads(body)
            items = data['web']['results']
            if not isinstance(items, list):
                raise ValueError()
        except httpx.TimeoutException:
            raise research.SearchRejected('timeout', 'Optional Brave Search timed out.', provider='brave') from None
        except httpx.RequestError:
            raise research.SearchRejected('unavailable', 'Optional Brave Search could not be reached.', provider='brave') from None
        except (ValueError, TypeError, KeyError):
            raise research.SearchRejected('provider_failure', 'Optional Brave Search returned an invalid response.', provider='brave') from None
        results = []
        seen = set()
        for item in items:
            if not isinstance(item, dict) or not research._search_result_url(item.get('url')) or item['url'] in seen:
                continue
            seen.add(item['url'])
            results.append({'url':item['url'], 'title':redact_secrets(str(item.get('title') or ''))[:250],
                            'snippet':redact_secrets(str(item.get('description') or ''))[:1000]})
            if len(results) >= count:
                break
        return results


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if not key.casefold().startswith('utm_') and key.casefold() not in ('fbclid', 'gclid')]
    return urlunsplit((parts.scheme, parts.hostname.lower(), parts.path or '/', urlencode(query), ''))


def parse_searxng(data: dict, count: int) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise research.SearchRejected('provider_failure', 'Local search returned an invalid result format.', provider='searxng')
    items = {}
    for item in data['results'][:200]:
        if not isinstance(item, dict) or not research._search_result_url(item.get('url')):
            continue
        url = canonical_url(item['url'])
        engines = item.get('engines') or [item.get('engine')]
        engines = [redact_secrets(x)[:50] for x in engines if isinstance(x, str)] if isinstance(engines, list) else []
        if url in items:
            items[url]['engines'] = sorted(set(items[url]['engines'] + engines))
        else:
            items[url] = {'url': url, 'title': redact_secrets(str(item.get('title') or ''))[:250],
                          'snippet': redact_secrets(str(item.get('content') or ''))[:1000], 'engines': engines}
    if not items:
        errors = data.get('unresponsive_engines', [])
        known = [str(entry[1]).casefold() for entry in errors if isinstance(entry, (list, tuple)) and len(entry) >= 2] if isinstance(errors, list) else []
        if any(any(word in reason for word in ('captcha', 'too many', 'rate limit', 'suspended', '429')) for reason in known):
            raise research.SearchRejected('rate_limited', 'Local search upstream engines are throttled or challenged. Try again after the cooldown.', retry_after=120, provider='searxng')
        if known:
            raise research.SearchRejected('unavailable', 'Local search engines returned no usable results; some upstream engines are unavailable.', retry_after=30, provider='searxng')
        raise research.SearchRejected('empty_results', 'Local search found no usable public HTTPS results.', provider='searxng')
    checked = datetime.now(timezone.utc).isoformat()
    diagnostics = data.get('unresponsive_engines', [])
    warnings = [{'engine': redact_secrets(str(entry[0]))[:60], 'state': redact_secrets(str(entry[1]))[:100]} for entry in diagnostics[:10] if isinstance(entry, (list, tuple)) and len(entry) >= 2] if isinstance(diagnostics, list) else []
    return [{**item, 'cached': False, 'search_retrieved_at': checked, 'upstream_warnings': warnings} for item in list(items.values())[:count]]


_search_lock = threading.Lock()
_last_request = 0.0


@asynccontextmanager
async def search_slot():
    """One live query at a time, across the agent and Settings checks."""
    async with asyncio.timeout(30):
        while not _search_lock.acquire(blocking=False):
            await asyncio.sleep(0.05)
    try:
        yield
    finally:
        _search_lock.release()


async def _pace_request():
    global _last_request
    delay = 1.1 - (time.monotonic() - _last_request)
    if delay > 0:
        await asyncio.sleep(delay)
    _last_request = time.monotonic()


class SearxngSearch:
    def __init__(self, preferences=None):
        self.preferences = preferences or search_cache.settings()

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3, follow_redirects=False, trust_env=False) as client:
                response = await client.get(self.preferences.endpoint + '/healthz')
                return response.is_success and response.text.strip() == 'OK'
        except httpx.RequestError:
            return False

    async def search(self, query: str, count: int = 5) -> list[dict]:
        for attempt in range(2):
            if not search_cache.reserve_request(self.preferences.daily_requests):
                raise research.SearchRejected('budget', 'Local search daily or monthly request budget reached. Cache remains available; review limits in Settings.', provider='searxng')
            await _pace_request()
            try:
                async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client:
                    async with client.stream('POST', self.preferences.endpoint + '/search', data={
                        'q': redact_secrets(query)[:300], 'format': 'json', 'language': self.preferences.language,
                        'safesearch': '1', 'categories': 'science' if research.search_retry_at('mwmbl') else 'general,science', 'pageno': '1'}, headers={'Accept': 'application/json'}) as response:
                        status = response.status_code
                        if status == 429:
                            raise research.SearchRejected('rate_limited', 'Local search has a cooldown. Retry later.', status=status,
                                retry_after=research._retry_after(response) if research._retry_after(response) is not None else 120, provider='searxng')
                        if not response.is_success:
                            state = 'unavailable' if status >= 500 else 'configuration' if status == 403 else 'provider_failure'
                            message = 'Enable JSON search in local SearXNG settings.' if status == 403 else f'Local search returned HTTP {status}.'
                            raise research.SearchRejected(state, message, status=status, retry_after=30 if status >= 500 else None, provider='searxng')
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > 2_000_000:
                                raise research.SearchRejected('provider_failure', 'Local search response exceeded 2 MB.', provider='searxng')
                            body.extend(chunk)
                data = json.loads(body)
                # The local metasearch can return partial results while one upstream
                # is suspended. Share Mwmbl's cooldown with the direct fallback.
                errors = data.get('unresponsive_engines', []) if isinstance(data, dict) else []
                if isinstance(errors, list):
                    for entry in errors:
                        if isinstance(entry, (list, tuple)) and len(entry) >= 2 and 'mwmbl' in str(entry[0]).casefold():
                            reason = str(entry[1]).casefold()
                            if any(word in reason for word in ('429','rate limit','too many','suspended','captcha','access denied')):
                                research.remember_search_cooldown('mwmbl', 600)
                return parse_searxng(data, count)
            except httpx.TimeoutException:
                error = research.SearchRejected('timeout', 'Local search timed out.', retry_after=30, provider='searxng')
            except httpx.ConnectError:
                error = research.SearchRejected('unavailable', 'Local SearXNG is unreachable. Check the automatic startup status in Settings and resume the task.', retry_after=30, provider='searxng')
            except httpx.RequestError:
                error = research.SearchRejected('unavailable', 'Local search request failed.', retry_after=30, provider='searxng')
            except (ValueError, TypeError):
                raise research.SearchRejected('provider_failure', 'Local search returned an invalid response.', provider='searxng') from None
            except research.SearchRejected as exc:
                error = exc
            if attempt or error.state not in ('timeout', 'unavailable') or error.status is None and 'upstream' in str(error):
                raise error
            await asyncio.sleep(0.5 * 2 ** attempt + random.uniform(0, 0.25))
        raise AssertionError('Unreachable retry state')


class MwmblPublicSearch:
    """Official anonymous public API, only used when the local service cannot connect."""

    async def search(self, query: str, count: int, preferences: search_cache.SearchSettings) -> list[dict]:
        if not search_cache.reserve_request(preferences.daily_requests):
            raise research.SearchRejected('budget', 'The free search request budget has been reached.', provider='mwmbl')
        await _pace_request()
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client:
                async with client.stream('GET', 'https://api.mwmbl.org/api/v2/search/', params={'q': query},
                                         headers={'Accept':'application/json', 'User-Agent':'CadoResearch/0.1'}) as response:
                    if response.status_code == 429:
                        delay = research._retry_after(response)
                        raise research.SearchRejected('rate_limited', 'The anonymous public search API is throttled.', status=429,
                                                      retry_after=delay if delay is not None else 120, provider='mwmbl')
                    if not response.is_success:
                        state = 'access_denied' if response.status_code in (401,403) else 'unavailable'
                        raise research.SearchRejected(state, f'The optional public search API returned HTTP {response.status_code}.', status=response.status_code, provider='mwmbl')
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 2_000_000:
                            raise research.SearchRejected('provider_failure','Public search response exceeded 2 MB.',provider='mwmbl')
                        body.extend(chunk)
            data = json.loads(body)
            if not isinstance(data, dict) or not isinstance(data.get('results'), list):
                raise ValueError()
            entries = [{**item, 'engines': ['mwmbl']} for item in data['results'] if isinstance(item, dict)]
            return parse_searxng({'results': entries}, count)
        except (ValueError, TypeError):
            raise research.SearchRejected('provider_failure','Public search returned an invalid response.',provider='mwmbl') from None
        except httpx.RequestError:
            raise research.SearchRejected('unavailable','The optional public search API is unreachable.',retry_after=30, provider='mwmbl') from None
        except research.SearchRejected as exc:
            if exc.provider == 'searxng':
                raise research.SearchRejected(exc.state, str(exc).replace('Local search','Public search'),provider='mwmbl') from None
            raise


async def _legacy_search(query: str, count: int) -> tuple[str, list[dict]]:
    try:
        return 'tavily', await research.call_tavily(research.TavilySearch().search, query, count)
    except research.SearchRejected as exc:
        if fallback_status()['state'] != 'configured' or exc.state not in ('rate_limited','quota_limited','access_denied','timeout','unavailable'):
            raise
        return 'brave', await research.call_search_provider('brave', BraveSearch().search, query, count)


async def search_public_web(query: str, count: int = 5, *, fresh: bool = False) -> tuple[str, list[dict]]:
    query = ' '.join(redact_secrets(query).split())
    preferences = search_cache.settings()
    count = max(1, min(count, 10))
    key = search_cache.query_key(query, count, preferences, preferences.provider)
    async with search_slot():
        if not fresh:
            cached = search_cache.get_results(key, preferences.cache_hours * 3600)
            if cached:
                return preferences.provider, cached
            if preferences.provider == 'searxng' and preferences.direct_free_fallback:
                fallback = search_cache.get_results(search_cache.query_key(query, count, preferences, 'mwmbl'), preferences.cache_hours * 3600)
                if fallback:
                    return 'mwmbl', fallback
            if preferences.provider == 'tavily' or preferences.tavily_fallback:
                for fallback in ('tavily', 'brave'):
                    if fallback == 'brave' and fallback_status()['state'] == 'disabled':
                        continue
                    cached = search_cache.get_results(search_cache.query_key(query, count, preferences, fallback), preferences.cache_hours * 3600)
                    if cached:
                        return fallback, cached
        if preferences.provider == 'tavily':
            provider, results = await _legacy_search(query, count)
        else:
            from . import search_service
            if search_service.active_service and preferences.endpoint == search_service.managed_endpoint():
                await search_service.active_service.wait_briefly()
            try:
                provider = 'searxng'
                results = await research.call_search_provider(provider, SearxngSearch(preferences).search, query, count)
            except research.SearchRejected as exc:
                # A transport failure to localhost permits the same official API directly.
                # Upstream throttling, CAPTCHA or access refusal must never trigger it.
                if preferences.direct_free_fallback and exc.state == 'unavailable' and str(exc).startswith('Local SearXNG is unreachable'):
                    provider = 'mwmbl'
                    results = await research.call_search_provider(provider, MwmblPublicSearch().search, query, count, preferences)
                elif not preferences.tavily_fallback or exc.state not in ('unavailable', 'timeout', 'rate_limited', 'empty_results', 'configuration'):
                    raise
                else:
                    provider, results = await _legacy_search(query, count)
        if results:
            checked = datetime.now(timezone.utc).isoformat()
            results = [{**item, 'cached': False, 'search_retrieved_at': item.get('search_retrieved_at', checked), 'search_provider': provider} for item in results]
            # Keep the cache attributable to the provider that actually performed the query.
            cache_key = search_cache.query_key(query, count, preferences, provider)
            search_cache.put_results(cache_key, provider, results)
        return provider, results

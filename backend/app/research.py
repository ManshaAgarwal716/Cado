"""Keyless Tavily search and constrained public-page extraction."""
import asyncio
import ipaddress
import json
import socket
import re
import time
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser
import httpx
from .db import connection
from .workspace import redact_secrets

TAVILY_BASE = 'https://api.tavily.com'
TAVILY_HEADERS = {'X-Tavily-Access-Mode': 'keyless', 'Accept': 'application/json',
                  'Content-Type': 'application/json'}


def _usable_page_text(text: str) -> bool:
    return bool(text.strip()) and not ('you should have been redirected' in text.casefold() and len(text) < 300)


class SearchRejected(RuntimeError):
    def __init__(self, state: str, message: str, *, status: int | None = None,
                 retry_after: float | None = None, provider: str = 'tavily'):
        super().__init__(message)
        self.state = state
        self.status = status
        self.retry_after = retry_after
        self.provider = provider


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get('Retry-After')
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0, seconds) if 0 <= seconds <= 86400 else None


def _tavily_error(response: httpx.Response) -> SearchRejected:
    status = response.status_code
    if status == 429:
        delay = _retry_after(response)
        message = 'Tavily keyless request limit reached. Retry later.'
        if delay is not None:
            message = f'Tavily keyless request limit reached. Retry after {max(1, int(delay + 0.999))} seconds.'
        return SearchRejected('rate_limited', message, status=status, retry_after=delay)
    if status in (402, 432):
        return SearchRejected('quota_limited', 'Tavily keyless allowance is unavailable. Retry when the allowance resets.', status=status)
    if status in (401, 403):
        return SearchRejected('access_denied', 'Tavily refused keyless access. Check service availability.', status=status)
    state = 'unavailable' if status >= 500 else 'provider_failure'
    return SearchRejected(state, f'Tavily returned HTTP {status}.', status=status)


def _unreadable() -> SearchRejected:
    return SearchRejected('provider_failure', 'Tavily returned an invalid or unreadable response.')


def _tavily_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False)


class TavilySearch:
    """Only the free keyless REST API. Search results are hints until extracted."""

    async def _request(self, endpoint: str, payload: dict) -> dict:
        async with _tavily_client() as client:
            for attempt in range(2):
                try:
                    async with asyncio.timeout(12):
                        async with client.stream('POST', f'{TAVILY_BASE}/{endpoint}', json=payload, headers=TAVILY_HEADERS) as response:
                            response.raise_for_status()
                            body = bytearray()
                            async for chunk in response.aiter_bytes():
                                if len(body) + len(chunk) > 2_000_000:
                                    raise SearchRejected('provider_failure', 'Tavily response exceeded the 2 MB limit.')
                                body.extend(chunk)
                    break
                except (httpx.TimeoutException, TimeoutError):
                    if attempt:
                        raise SearchRejected('timeout', 'Tavily timed out. Try again later.') from None
                    await asyncio.sleep(0.4 * (2 ** attempt) + random.uniform(0, 0.25))
                except httpx.HTTPStatusError as exc:
                    error = _tavily_error(exc.response)
                    # Only retry an explicitly short throttling interval once. No key or paid fallback.
                    if attempt or not (error.state == 'unavailable' or
                                       (error.state == 'rate_limited' and error.retry_after is not None and error.retry_after <= 2)):
                        raise error from None
                    if error.state == 'rate_limited':
                        await asyncio.sleep(max(1, error.retry_after or 0))
                    else:
                        await asyncio.sleep(0.4 * (2 ** attempt) + random.uniform(0, 0.25))
                except httpx.RequestError:
                    if attempt:
                        raise SearchRejected('unavailable', 'Tavily could not be reached.') from None
                    await asyncio.sleep(0.4 * (2 ** attempt) + random.uniform(0, 0.25))
            try:
                data = json.loads(body)
            except (ValueError, UnicodeError):
                raise _unreadable() from None
            if not isinstance(data, dict):
                raise _unreadable()
            # Keyless failures may describe the limit in natural language. Never transmit those instructions to the model.
            if data.get('error') or data.get('detail') or not isinstance(data.get('results'), list):
                raise _unreadable()
            return data

    async def search(self, query: str, count: int = 5) -> list[dict]:
        count = max(1, min(count, 10))
        data = await self._request('search', {'query': redact_secrets(query)[:400], 'max_results': count,
                                             'search_depth': 'basic', 'include_answer': False,
                                             'include_raw_content': False})
        results = []
        seen = set()
        for item in data['results']:
            if not isinstance(item, dict) or not _search_result_url(item.get('url')):
                continue
            url = item['url']
            if url in seen:
                continue
            seen.add(url)
            title = item.get('title')
            content = item.get('content')
            results.append({'title': redact_secrets(title)[:250] if isinstance(title, str) else '',
                            'url': url, 'snippet': redact_secrets(content)[:1000] if isinstance(content, str) else ''})
            if len(results) == count:
                break
        return results

    async def extract(self, url: str) -> dict:
        _validate_source_url(url)
        await asyncio.to_thread(_public_address, url)
        data = await self._request('extract', {'urls': [url], 'extract_depth': 'basic', 'format': 'text'})
        if not isinstance(data.get('failed_results'), list):
            raise _unreadable()
        for item in data['results']:
            if not isinstance(item, dict) or not _search_result_url(item.get('url')):
                continue
            if httpx.URL(item['url']).copy_with(fragment=None) != httpx.URL(url).copy_with(fragment=None):
                continue
            content = item.get('raw_content')
            if isinstance(content, str) and _usable_page_text(content):
                return {'url': url, 'title': '', 'content': redact_secrets(content.strip())[:12_000],
                        'retrieved_at': datetime.now(timezone.utc).isoformat(), 'retrieval_method': 'tavily_extract'}
        raise SearchRejected('no_content', 'Tavily could not extract usable content for this page.')


def search_retry_at(provider: str) -> float | None:
    with connection() as db:
        row = db.execute('SELECT resume_at FROM provider_cooldowns WHERE provider = ?', (provider,)).fetchone()
    return row['resume_at'] if row and row['resume_at'] > time.time() else None


def tavily_retry_at() -> float | None:
    return search_retry_at('tavily')


def remember_search_cooldown(provider: str, delay: float) -> None:
    resume_at = time.time() + max(1, delay)
    with connection() as db:
        db.execute('''INSERT INTO provider_cooldowns(provider, resume_at) VALUES (?, ?)
            ON CONFLICT(provider) DO UPDATE SET resume_at = MAX(provider_cooldowns.resume_at, excluded.resume_at)''', (provider, resume_at))


async def call_search_provider(provider: str, operation, *args):
    """Apply a shared persisted cooldown to actual agent and connection checks."""
    resume_at = search_retry_at(provider)
    if resume_at:
        remaining = max(1, resume_at - time.time())
        label = {'tavily': 'Tavily keyless', 'brave': 'Brave Search', 'searxng': 'Local SearXNG', 'mwmbl': 'Anonymous public search'}.get(provider, provider)
        raise SearchRejected('rate_limited', f'{label} cooldown active. Retry after {int(remaining + 0.999)} seconds.',
                             retry_after=remaining, provider=provider)
    try:
        return await operation(*args)
    except SearchRejected as exc:
        if exc.state == 'rate_limited':
            remember_search_cooldown(provider, exc.retry_after if exc.retry_after is not None else 60)
        raise


async def call_tavily(operation, *args):
    return await call_search_provider('tavily', operation, *args)


def _search_result_url(value) -> bool:
    if not isinstance(value, str) or len(value) > 1000 or any(ord(char) <= 32 for char in value):
        return False
    try:
        parsed = urlparse(value)
        host = parsed.hostname
        if not host or host in ('localhost',) or host.endswith(('.localhost', '.local')):
            return False
        try:
            if not ipaddress.ip_address(host).is_global:
                return False
        except ValueError:
            pass
        return (parsed.scheme == 'https' and parsed.port in (None, 443)
                and parsed.username is None and parsed.password is None
                and not _credential_url(value))
    except ValueError:
        return False


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.title_mode = False
        self.title = ''
        self.parts: list[str] = []
        self.anchors: dict[str, int] = {}
        self.redirect: str | None = None
        self.cacheable = True

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if not self.hidden and values.get('id'):
            self.anchors.setdefault(values['id'], len(self.parts))
        if tag == 'meta':
            if (values.get('name') or '').casefold() in ('robots', 'cadoresearch') and any(word in (values.get('content') or '').casefold() for word in ('noarchive','noindex','none')):
                self.cacheable = False
            if (values.get('http-equiv') or '').casefold() == 'refresh':
                match = re.fullmatch(r'\s*0(?:\.0+)?\s*;\s*url\s*=\s*(.+?)\s*', values.get('content') or '', re.I)
                if match:
                    self.redirect = match.group(1).strip('"\'')
        if tag in ('script', 'style', 'noscript', 'svg', 'nav', 'footer'):
            self.hidden += 1
        if tag == 'title':
            self.title_mode = True
        if tag in ('p', 'h1', 'h2', 'h3', 'li', 'article'):
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript', 'svg', 'nav', 'footer') and self.hidden:
            self.hidden -= 1
        if tag == 'title':
            self.title_mode = False

    def handle_data(self, data):
        if self.hidden:
            return
        text = data.strip()
        if self.title_mode:
            self.title += text + ' '
        elif text:
            self.parts.append(text)

    def result(self, fragment: str = '') -> dict:
        start = 0
        anchor = unquote(fragment)
        if anchor:
            if anchor not in self.anchors:
                # Some published documentation renames a stable heading by adding
                # words to its ID. Only use a unique, verifiable extended ID.
                matches = [actual for actual in self.anchors if actual.startswith(anchor + '-')]
                if len(matches) != 1:
                    raise ValueError('The requested source section was not found. Use a valid page anchor.')
                anchor = matches[0]
            start = self.anchors[anchor]
        content = ' '.join(' '.join(self.parts[start:]).split())[:12_000]
        # Keep real published anchors available for focused follow-up retrieval.
        # The model gets a small relevance-ranked subset, never invented links.
        result = {'title': self.title.strip()[:250], 'content': content,
                  'sections': [anchor for anchor in self.anchors if 1 <= len(anchor) <= 160][:300]}
        if anchor and anchor != unquote(fragment):
            result['resolved_fragment'] = anchor
        return result


def _public_address(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError('Only public HTTPS pages are allowed')
    host = parsed.hostname
    if host in ('localhost',) or host.endswith('.local'):
        raise ValueError('Local hosts are blocked')
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError('Host could not be resolved') from exc
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('Non-public network addresses are blocked')
    return next((item[4][0] for item in addresses if item[0] == socket.AF_INET), addresses[0][4][0])


def validate_public_url(url: str) -> str:
    _public_address(url)
    return url


def _credential_url(url: str) -> bool:
    return redact_secrets(url) != url or any(
        any(word in name.casefold() for word in ('token', 'password', 'secret', 'api_key', 'auth_code', 'session'))
        for name, _ in parse_qsl(urlparse(url).query))


def _validate_source_url(url: str) -> None:
    if _credential_url(url):
        raise ValueError('Credential-bearing URLs are blocked')
    if not _search_result_url(url):
        raise ValueError('Only public HTTPS pages are allowed')


async def fetch_page(url: str, *, fresh: bool = False) -> dict:
    from . import search_cache
    preferences = search_cache.settings()
    if preferences.provider == 'searxng':
        _validate_source_url(url)
        if not fresh:
            cached = search_cache.get_page(url, preferences.cache_hours * 3600)
            if cached:
                return cached
        result = await fetch_public_html(url, respect_robots=True)
        result['retrieval_method'] = 'direct_https'
        result['cached'] = False
        result['content'] = redact_secrets(result['content'])[:12_000]
        search_cache.put_page(url, result)
        return result
    try:
        return await call_tavily(TavilySearch().extract, url)
    except SearchRejected as exc:
        if exc.state not in ('no_content', 'rate_limited'):
            raise
        # Public HTML retrieval is independent of Tavily's extraction allowance.
        # Keep the provider cooldown intact and record which reader succeeded.
        try:
            result = await fetch_public_html(url)
        except (ValueError, OSError, httpx.HTTPError):
            if exc.state == 'rate_limited':
                raise exc from None
            raise
        return {**result, 'retrieval_method': 'direct_https', 'extraction_note': str(exc)}


async def _robots_allowed(client, original: httpx.URL, address: str) -> bool:
    robots_url = original.copy_with(host=address, path='/robots.txt', query=None, fragment=None)
    try:
        async with client.stream('GET', robots_url, headers={'Host': original.netloc.decode('ascii')},
                                 extensions={'sni_hostname': original.raw_host.decode('ascii')}) as response:
            if response.status_code in (404, 410):
                return True
            if not response.is_success:
                return False
            content = bytearray()
            async for chunk in response.aiter_bytes():
                if len(content) + len(chunk) > 500_000:
                    return False
                content.extend(chunk)
    except httpx.HTTPError:
        return False
    robots = RobotFileParser()
    robots.parse(content.decode('utf-8', errors='replace').splitlines())
    return robots.can_fetch('CadoResearch', str(original))


def redirected_source_url(url: str, location: str) -> str:
    target = urljoin(url, location)
    # Preserve a section reference across ordinary HTTP or HTML redirects.
    if '#' not in location and urlparse(url).fragment:
        target = urlparse(target)._replace(fragment=urlparse(url).fragment).geturl()
    return target


async def fetch_public_html(url: str, *, respect_robots: bool = False) -> dict:
    requested_url = url
    visited: set[str] = set()
    for _ in range(3):
        _validate_source_url(url)
        if url in visited:
            raise ValueError('Source page redirect loop')
        visited.add(url)
        address = await asyncio.to_thread(_public_address, url)
        original = httpx.URL(url)
        # Validate and pin each new destination independently; never carry cookies
        # or credentials to a redirect target or execute page scripts.
        destination = original.copy_with(host=address)
        async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False,
                                     headers={'User-Agent': 'CadoResearch/0.1 (read-only)'}) as client:
            if respect_robots and not await _robots_allowed(client, original, address):
                raise ValueError('Source robots policy does not permit retrieval or could not be established.')
            async with client.stream('GET', destination, headers={'Host': original.netloc.decode('ascii')},
                                     extensions={'sni_hostname': original.raw_host.decode('ascii')}) as response:
                if response.is_redirect:
                    location = response.headers.get('location')
                    if not location:
                        raise ValueError('Source redirect has no destination')
                    url = redirected_source_url(url, location)
                    continue
                if not response.is_success:
                    raise ValueError(f'Source page returned HTTP {response.status_code}')
                if 'text/html' not in response.headers.get('content-type', '').lower():
                    raise ValueError('Only HTML pages are supported')
                controls = (response.headers.get('cache-control', '') + ' ' + response.headers.get('x-robots-tag', '')).casefold()
                cacheable = not any(word in controls for word in ('no-store', 'no-cache', 'private', 'noarchive', 'noindex'))
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 1_500_000:
                        raise ValueError('Page exceeds the 1.5 MB limit. Try a narrower public source.')
                    chunks.append(chunk)
        parser = TextExtractor()
        parser.feed(b''.join(chunks).decode('utf-8', errors='replace'))
        if parser.redirect:
            url = redirected_source_url(url, parser.redirect)
            continue
        result = parser.result(urlparse(url).fragment)
        if result.get('resolved_fragment'):
            url = urlparse(url)._replace(fragment=quote(result['resolved_fragment'])).geturl()
        if not _usable_page_text(result['content']):
            raise ValueError('Source page contained only a redirect or no usable text')
        return {**result, 'url': url, 'requested_url': requested_url,
                'retrieved_at': datetime.now(timezone.utc).isoformat(), 'cacheable': cacheable and parser.cacheable}
    raise ValueError('Source page exceeded the redirect limit')


def record_source(task_id: str, source: dict) -> None:
    content = source.get('content', '')
    content = content if isinstance(content, str) and _usable_page_text(content) else ''
    with connection() as db:
        db.execute('''INSERT INTO research_sources(task_id, title, url, snippet, content, retrieved_at)
                      VALUES (?, ?, ?, ?, ?, COALESCE(?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))) ON CONFLICT(task_id, url) DO UPDATE SET
                      title=CASE WHEN excluded.title <> '' THEN excluded.title ELSE research_sources.title END,
                      snippet=CASE WHEN excluded.snippet <> '' THEN excluded.snippet ELSE research_sources.snippet END,
                      content=CASE WHEN excluded.content <> '' THEN excluded.content ELSE research_sources.content END,
                      retrieved_at=CASE WHEN excluded.content <> '' THEN excluded.retrieved_at ELSE research_sources.retrieved_at END''',
                   (task_id, redact_secrets(source.get('title', ''))[:250], source['url'][:1000],
                    redact_secrets(source.get('snippet', ''))[:1000], redact_secrets(content)[:12_000],
                    source.get('retrieved_at') if content else source.get('search_retrieved_at')))


def list_sources(task_id: str) -> list[dict]:
    with connection() as db:
        sources = [dict(row) for row in db.execute('SELECT title, url, snippet, content, retrieved_at FROM research_sources WHERE task_id = ? ORDER BY id', (task_id,))]
    for source in sources:
        if not _usable_page_text(source['content']):
            source['content'] = ''
    return sources


def claim_report(task_id: str, title: str, synthesis: str, claims: list[dict]) -> dict:
    from . import tasks, workspace

    task = tasks.get_task(task_id)
    goal = task['goal'] if task else ''
    if re.search(r'\b(?:mark|label|include)\b[^.!?]{0,160}\b(?:unknown|uncertain|uncertainty)\b', goal, re.I) and not any(claim['status'] == 'uncertain' for claim in claims):
        raise ValueError('The goal explicitly requests uncertainty. Include an uncertain claim rather than only mentioning it in the synthesis.')
    sources = {source['url']: source for source in list_sources(task_id) if source['content']}
    cached_urls = {}
    for event in (task or {}).get('events', []):
        if event['kind'] == 'tool_result' and event['detail'].get('tool') == 'fetch_page':
            result = event['detail'].get('result', {})
            cached_urls[result.get('url')] = result.get('cached', False)
    matches = []
    text = [f'# {title}', '## Analysis and recommendations (AI interpretation)', synthesis, '## Claim evidence']
    linked = set()
    for claim in claims:
        status = claim['status']
        references = []
        for citation in claim['citations']:
            source = sources.get(citation['url'])
            quote = ' '.join(citation['quote'].split())
            if not source or len(quote) < 12 or quote not in ' '.join(source['content'].split()):
                raise ValueError('A citation excerpt was not found in the retrieved page. Use an exact excerpt or mark the claim uncertain.')
            references.append({'url': citation['url'], 'quote': quote, 'retrieved_at': source['retrieved_at'], 'cached': cached_urls.get(citation['url'], False)})
            linked.add(citation['url'])
        if status in ('source_supported', 'inference') and not references:
            raise ValueError('A source-supported claim requires a retrieved excerpt')
        if status == 'conflicting' and len({urlparse(ref['url'])._replace(fragment='').geturl() for ref in references}) < 2:
            raise ValueError('Conflicting claims need excerpts from two different sources')
        limitation = ''
        if status == 'source_supported':
            quoted = ' '.join(ref['quote'] for ref in references)
            numeric = lambda value: set(re.findall(r'(?<![\w.])\d+(?:\.\d+)*(?:%|\+)?(?!\w|\.\d)', value))
            terms = lambda value: set(re.findall(r'[a-z]{4,}', value.casefold())) - {'this','that','with','from','have','will','were','only','more','than','when','some','their','which','using','used','can','also','each','such'}
            call_names = re.findall(r'\b(?:[A-Za-z_]\w*\.)+([A-Za-z_]\w*)\s*\(', claim['claim'])
            missing_calls = any(not re.search(rf'\b{re.escape(name)}\b', quoted, re.I) for name in call_names)
            if missing_calls or numeric(claim['claim']) - numeric(quoted) or (terms(claim['claim']) and not terms(claim['claim']) & terms(quoted)):
                status = 'uncertain'
                limitation = 'The selected excerpts do not directly establish the stated numeric detail or topic.'
        matches.append({'claim': claim['claim'], 'status': status, 'citations': references,
                        'citation_excerpt_verified': bool(references), 'semantic_verification': 'requires review',
                        **({'limitation': limitation} if limitation else {})})
        text.append(f"### {status.replace('_', ' ').title()}: {claim['claim']}")
        if limitation:
            text.append(f'Limitation: {limitation}')
        text.extend(f"> {ref['quote']}\n\nSource: <{ref['url']}> · {'Cached evidence, originally retrieved' if ref['cached'] else 'Retrieved'} {ref['retrieved_at']}" for ref in references)
    if len({urlparse(url)._replace(fragment='').geturl() for url in linked}) < 2:
        raise ValueError('A verified comparison requires excerpts from at least two retrieved pages')
    mentioned = set(re.findall(r'https?://[^\s)\]<>]+', '\n'.join([synthesis] + [claim['claim'] for claim in claims])))
    if not mentioned <= linked:
        raise ValueError('Report text refers to a URL without a cited excerpt')
    text.append('Excerpt presence and basic numeric/topic consistency are checked automatically. Source-supported is an AI interpretation; factual accuracy, relevance, and completeness require human review. Inferences, assumptions, conflicting evidence, and uncertainty are labeled separately.')
    from . import search_cache
    content = workspace.redact_secrets('\n\n'.join(text) + '\n')
    saved = workspace.save_document(task_id, title, content)
    if not saved['content_matches']:
        raise ValueError('A report with this title already exists with different content. Reuse its original evidence; its file was preserved.')
    search_cache.index_report(saved['id'], content)
    return {**saved, 'claims': matches, 'source_count': len(linked)}

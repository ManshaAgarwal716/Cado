"""Real Brave search and constrained public-page extraction."""
import ipaddress
import os
import socket
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse
import httpx
from .db import connection

BRAVE_URL = 'https://api.search.brave.com/res/v1/web/search'


class SearchUnavailable(RuntimeError):
    pass


class BraveSearch:
    async def search(self, query: str, count: int = 5) -> list[dict]:
        key = os.getenv('BRAVE_SEARCH_API_KEY')
        if not key:
            raise SearchUnavailable('BRAVE_SEARCH_API_KEY is not configured')
        async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
            response = await client.get(BRAVE_URL, params={'q': query[:600], 'count': min(count, 10)},
                                        headers={'X-Subscription-Token': key, 'Accept': 'application/json'})
            response.raise_for_status()
            data = response.json()
        results = data.get('web', {}).get('results', [])
        return [{'title': str(item.get('title', ''))[:250], 'url': str(item.get('url', ''))[:1000],
                 'snippet': str(item.get('description', ''))[:1000]} for item in results[:count]]


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.title_mode = False
        self.title = ''
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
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

    def result(self) -> dict:
        content = ' '.join(' '.join(self.parts).split())[:12_000]
        return {'title': self.title.strip()[:250], 'content': content}


def validate_public_url(url: str) -> str:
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
    return url


async def fetch_page(url: str) -> dict:
    validate_public_url(url)
    async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False,
                                 headers={'User-Agent': 'CadoResearch/0.1 (read-only)'}) as client:
        async with client.stream('GET', url) as response:
            response.raise_for_status()
            if response.is_redirect:
                raise ValueError('Redirects require a new validated request')
            if 'text/html' not in response.headers.get('content-type', '').lower():
                raise ValueError('Only HTML pages are supported')
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > 750_000:
                    raise ValueError('Page exceeds the 750 KB limit')
                chunks.append(chunk)
    parser = TextExtractor()
    parser.feed(b''.join(chunks).decode('utf-8', errors='replace'))
    result = parser.result()
    return {**result, 'url': url, 'retrieved_at': datetime.now(timezone.utc).isoformat()}


def record_source(task_id: str, source: dict) -> None:
    with connection() as db:
        db.execute('''INSERT INTO research_sources(task_id, title, url, snippet, content)
                      VALUES (?, ?, ?, ?, ?) ON CONFLICT(task_id, url) DO UPDATE SET
                      title=excluded.title, snippet=excluded.snippet, content=excluded.content,
                      retrieved_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')''',
                   (task_id, source.get('title', '')[:250], source['url'][:1000],
                    source.get('snippet', '')[:1000], source.get('content', '')[:12_000]))


def list_sources(task_id: str) -> list[dict]:
    with connection() as db:
        return [dict(row) for row in db.execute('SELECT title, url, snippet, content, retrieved_at FROM research_sources WHERE task_id = ? ORDER BY id', (task_id,))]

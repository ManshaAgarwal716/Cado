"""Local public research cache, bounded budgets and explicit search preferences."""
import hashlib
import json
import os
import time
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from .db import connection


class SearchSettings(BaseModel):
    provider: Literal['searxng', 'tavily'] = 'searxng'
    endpoint: str = 'http://127.0.0.1:8888'
    tavily_fallback: bool = False
    direct_free_fallback: bool = True
    auto_start: bool = True
    cache_hours: int = Field(default=6, ge=1, le=168)
    daily_requests: int = Field(default=30, ge=1, le=500)
    task_searches: int = Field(default=5, ge=1, le=12)
    language: str = 'en'

    @field_validator('endpoint')
    @classmethod
    def local_endpoint(cls, value):
        try:
            url = urlsplit(value.strip())
            if (url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost', '::1')
                    or url.username is not None or url.password is not None or url.path not in ('', '/')
                    or url.query or url.fragment or not url.port):
                raise ValueError()
            host = '[::1]' if url.hostname == '::1' else '127.0.0.1'
            return f'http://{host}:{url.port}'
        except ValueError:
            raise ValueError('Enter an HTTP loopback address with a port, e.g. http://127.0.0.1:8888') from None

    @field_validator('language')
    @classmethod
    def language_code(cls, value):
        if value not in ('en', 'en-US', 'en-GB', 'all'):
            raise ValueError('Unsupported search language')
        return value


def settings() -> SearchSettings:
    with connection() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key='internal:search_settings'").fetchone()
    if row:
        return SearchSettings.model_validate_json(row['value'])
    return SearchSettings(provider=os.getenv('CADO_SEARCH_PROVIDER', 'searxng'),
                          endpoint=os.getenv('CADO_SEARXNG_URL', 'http://127.0.0.1:8888'))


def save_settings(value: SearchSettings) -> None:
    with connection() as db:
        db.execute("INSERT INTO app_settings(key,value) VALUES ('internal:search_settings',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value.model_dump_json(),))
        db.execute("DELETE FROM app_settings WHERE key='internal:provider_check:searxng'")


def search_limit(goal: str) -> int:
    """Honor explicit goal-level search counts within the configured ceiling."""
    limit = settings().task_searches
    words = {'zero': 0, 'one': 1, 'once': 1, 'two': 2, 'twice': 2, 'three': 3, 'four': 4, 'five': 5,
             'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12}
    number = r'(\d{1,3}|zero|one|once|two|twice|three|four|five|six|seven|eight|nine|ten|eleven|twelve)'
    expressions = (rf'\bsearch\s+(?:(?:the web|online|public sources)\s+)?(?:(?:only|at most|no more than|up to|exactly)\s+)?{number}\b(?:\s+times?)?',
                   rf'\b(?:(?:only|at most|no more than|up to|exactly|perform|run|make)\s+){number}\s+(?:(?:fresh|web|public|local|searxng)\s+)*search(?:es)?\b')
    for pattern in expressions:
        for match in re.finditer(pattern, goal.casefold()):
            value = match.group(1)
            limit = min(limit, int(value) if value.isdigit() else words[value])
    if re.search(r'\b(?:do not|don.t|never|no web)\s+search\b', goal, re.I):
        return 0
    return limit


def remaining_searches(task: dict) -> int:
    limit = min(task.get('scope', {}).get('search_limit', settings().task_searches), search_limit(task['goal']))
    used = sum(event['kind'] == 'tool_requested' and event['detail'].get('tool') == 'search_web' for event in task['events'])
    return max(0, limit - used)


def requires_fresh_search(goal: str) -> bool:
    return search_limit(goal) > 0 and bool(re.search(
        r'\bfresh\s+(?:(?:local|public|web|searxng)\s+)*search(?:es)?\b', goal, re.I))


def query_key(query: str, count: int, preferences: SearchSettings, provider: str) -> str:
    normalized = ' '.join(query.split())
    payload = [normalized, count, provider, preferences.endpoint if provider == 'searxng' else '', preferences.language, 1]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def get_results(key: str, max_age: float) -> list[dict] | None:
    with connection() as db:
        row = db.execute('SELECT results, retrieved_at FROM web_search_cache WHERE cache_key=?', (key,)).fetchone()
    if not row or time.time() - row['retrieved_at'] > max_age:
        return None
    return [{**item, 'cached': True, 'search_retrieved_at': datetime.fromtimestamp(row['retrieved_at'], timezone.utc).isoformat()}
            for item in json.loads(row['results'])]


def put_results(key: str, provider: str, results: list[dict]) -> None:
    if not results:
        return
    with connection() as db:
        db.execute('INSERT INTO web_search_cache VALUES (?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET provider=excluded.provider,results=excluded.results,retrieved_at=excluded.retrieved_at',
                   (key, provider, json.dumps(results), time.time()))
        db.execute('DELETE FROM web_search_cache WHERE cache_key IN (SELECT cache_key FROM web_search_cache ORDER BY retrieved_at DESC LIMIT -1 OFFSET 500)')


def get_page(url: str, max_age: float) -> dict | None:
    with connection() as db:
        row = db.execute('SELECT page,retrieved_at FROM public_page_cache WHERE url=?', (url,)).fetchone()
    if row and time.time() - row['retrieved_at'] <= max_age:
        return {**json.loads(row['page']), 'retrieval_method': 'cached_public_https', 'cached': True}
    return None


def put_page(url: str, page: dict) -> None:
    if not page.get('cacheable') or not page.get('content'):
        return
    with connection() as db:
        db.execute('INSERT INTO public_page_cache VALUES (?,?,?) ON CONFLICT(url) DO UPDATE SET page=excluded.page,retrieved_at=excluded.retrieved_at',
                   (url, json.dumps(page), time.time()))
        db.execute('DELETE FROM public_page_cache WHERE url IN (SELECT url FROM public_page_cache ORDER BY retrieved_at DESC LIMIT -1 OFFSET 500)')


def reserve_request(limit: int) -> bool:
    day = datetime.now(timezone.utc).date().isoformat()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        monthly = db.execute('SELECT COALESCE(SUM(requests),0) FROM search_usage WHERE day>=?', (day[:7] + '-01',)).fetchone()[0]
        if monthly >= 900:
            return False
        db.execute('INSERT OR IGNORE INTO search_usage(day,requests) VALUES (?,0)', (day,))
        return bool(db.execute('UPDATE search_usage SET requests=requests+1 WHERE day=? AND requests<?', (day, limit)).rowcount)


def cache_status() -> dict:
    day = datetime.now(timezone.utc).date().isoformat()
    with connection() as db:
        searches, search_bytes = db.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(results AS BLOB))),0) FROM web_search_cache').fetchone()
        pages, page_bytes = db.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(page AS BLOB))),0) FROM public_page_cache').fetchone()
        row = db.execute('SELECT requests FROM search_usage WHERE day=?', (day,)).fetchone()
        monthly = db.execute('SELECT COALESCE(SUM(requests),0) FROM search_usage WHERE day>=?', (day[:7] + '-01',)).fetchone()[0]
    return {'searches': searches, 'pages': pages, 'bytes': search_bytes + page_bytes, 'requests_today': row['requests'] if row else 0, 'requests_this_month': monthly, 'monthly_limit': 900}


def clear_cache() -> None:
    with connection() as db:
        db.execute('DELETE FROM web_search_cache')
        db.execute('DELETE FROM public_page_cache')


def index_report(document_id: str, content: str) -> None:
    from .workspace import redact_secrets
    with connection() as db:
        db.execute('INSERT INTO research_report_index VALUES (?,?) ON CONFLICT(document_id) DO UPDATE SET content=excluded.content',
                   (document_id, redact_secrets(content)[:100_000]))


def _index_existing_reports() -> None:
    from . import workspace
    with connection() as db:
        rows = db.execute("""SELECT d.id FROM documents d JOIN agent_tasks t ON t.id=d.task_id
            LEFT JOIN research_report_index i ON i.document_id=d.id
            WHERE t.kind='research' AND i.document_id IS NULL ORDER BY d.created_at DESC LIMIT 100""").fetchall()
    for row in rows:
        try:
            document = workspace.get_document(row['id'])
            if document:
                index_report(row['id'], document['content'])
        except (OSError, ValueError):
            continue


def find_saved(query: str) -> dict:
    """Find public source cache entries and indexed research reports."""
    _index_existing_reports()
    escaped = query.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    pattern = '%' + escaped + '%'
    with connection() as db:
        reports = [dict(row) for row in db.execute("""SELECT d.id,d.name,d.path,d.created_at FROM documents d JOIN research_report_index i ON i.document_id=d.id
            WHERE d.name LIKE ? ESCAPE '\\' OR i.content LIKE ? ESCAPE '\\' ORDER BY d.created_at DESC LIMIT 10""", (pattern, pattern))]
        rows = db.execute("SELECT page FROM public_page_cache WHERE page LIKE ? ESCAPE '\\' ORDER BY retrieved_at DESC LIMIT 10", (pattern,)).fetchall()
    pages = [json.loads(row['page']) for row in rows]
    for report in reports:
        report['path'] = 'reports/' + Path(report['path']).name
    return {'reports': reports, 'pages': [{'title': page.get('title'), 'url': page.get('url'), 'retrieved_at': page.get('retrieved_at'), 'cached': True} for page in pages],
            'note': 'Previously saved material; revalidate sources when current information is needed.'}

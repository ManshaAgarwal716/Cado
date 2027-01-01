"""Provider configuration and opt-in live checks. Never returns credentials."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from typing import Literal
from datetime import datetime, timezone
import json
import hmac
import os
from . import config, provider_health, search_cache, search_service
from .db import connection

router = APIRouter(prefix='/providers', tags=['providers'])

class CheckRequest(BaseModel):
    provider: Literal['groq', 'tavily', 'searxng']
    query: str | None = Field(default=None, max_length=300, min_length=2)

@router.get('/status')
def status() -> dict:
    return provider_health.configured_status()

@router.post('/check')
async def check(request: CheckRequest) -> dict:
    if request.provider == 'searxng':
        result = await provider_health.check_searxng(request.query or 'Python asyncio Task official documentation')
    else:
        result = await (provider_health.check_groq() if request.provider == 'groq' else provider_health.check_tavily())
    with connection() as db:
        db.execute('INSERT INTO app_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                   (f'internal:provider_check:{request.provider}', json.dumps({**{key: value for key, value in result.items() if key != 'results'}, 'checked_at': datetime.now(timezone.utc).isoformat()})))
    return result


@router.put('/{provider}/credential')
async def set_credential(provider: Literal['groq'], request: Request):
    if os.getenv('CADO_DESKTOP_MODE') == '1':
        token = os.getenv('CADO_LOCAL_TOKEN', '')
        if not token or not hmac.compare_digest(request.headers.get('X-Cado-Token', ''), token):
            raise HTTPException(403, 'Use the native secure key prompt to save credentials.')
    # Keep validation failures generic; default Pydantic errors can echo input.
    try:
        body = await request.json()
        key = body.get('key') if isinstance(body, dict) else None
        if not isinstance(key, str) or not 8 <= len(key.strip()) <= 1024 or any(char.isspace() for char in key.strip()):
            raise ValueError()
        config.save_provider_key(provider, key.strip())
    except (ValueError, OSError):
        raise HTTPException(422, 'Could not save key. Enter the raw provider credential and check local storage permissions.') from None
    clear_check(provider)
    return {'state': 'configured', 'message': 'Key saved privately. Test connection to verify access.'}


@router.delete('/{provider}/credential')
def disconnect(provider: Literal['groq']):
    try:
        config.save_provider_key(provider, None)
    except OSError:
        raise HTTPException(503, 'Could not disconnect provider.') from None
    clear_check(provider)
    return {'state': 'missing_key', 'message': 'Provider disconnected for this Cado database.'}


@router.post('/{provider}/environment')
def use_environment(provider: Literal['groq']):
    try:
        config.credential_path(provider).unlink(missing_ok=True)
    except OSError:
        raise HTTPException(503, 'Could not restore environment configuration.') from None
    clear_check(provider)
    return {'state': 'configured' if config.provider_key(provider) else 'missing_key',
            'message': 'Using backend environment configuration. Test connection to verify access.'}


def clear_check(provider: str):
    with connection() as db:
        db.execute('DELETE FROM app_settings WHERE key = ?', (f'internal:provider_check:{provider}',))


@router.get('/usage')
def usage_history():
    with connection() as db:
        rows = db.execute('''SELECT day, COUNT(*) AS requests, COALESCE(SUM(actual_tokens), 0) AS reported_tokens,
                             COALESCE(SUM(COALESCE(actual_tokens, reserved_tokens)), 0) AS tracked_tokens,
                             COALESCE(SUM(CAST(estimated_cost_usd AS REAL)),0) AS estimated_cost_usd
                             FROM provider_calls GROUP BY day ORDER BY day DESC LIMIT 30''').fetchall()
    return [dict(row) for row in rows]


@router.get('/search/settings')
def search_settings():
    return {'settings': search_cache.settings().model_dump(), 'cache': search_cache.cache_status(), 'startup': search_service.startup_status()}


@router.put('/search/settings')
async def update_search_settings(request: Request):
    try:
        settings = search_cache.SearchSettings.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, 'Invalid local search settings. Use a loopback HTTP endpoint and valid research limits.') from None
    search_cache.save_settings(settings)
    if search_service.active_service:
        search_service.active_service.start(automatic=True)
    return search_settings()


@router.delete('/search/cache')
def clear_search_cache():
    search_cache.clear_cache()
    return search_cache.cache_status()


@router.get('/search/health')
async def search_health():
    from .search_provider import SearxngSearch
    healthy = await SearxngSearch().health()
    return {'state': 'healthy' if healthy else 'unavailable', 'message': 'Local search service is running.' if healthy else 'Local search service is unavailable. Start or retry it in Integrations.'}


@router.get('/search/startup')
def search_startup():
    return search_service.startup_status()


@router.post('/search/start')
async def start_local_search():
    if not search_service.active_service:
        raise HTTPException(409, 'Start local search from the native Cado application or run search/start.sh.')
    return search_service.active_service.start()

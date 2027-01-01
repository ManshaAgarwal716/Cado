"""Provider health and sanitized status messages."""
import json
from dataclasses import replace
from .db import connection

from . import config, search_cache
from .model_provider import ProviderError, active_provider, usage_status, GroqProvider
from .research import TavilySearch, SearchRejected, call_tavily, tavily_retry_at
from .search_provider import fallback_status, SearxngSearch


def configured_status() -> dict:
    try:
        provider = active_provider()
        chosen = provider.config
        budget = usage_status(chosen)
        credential_configured = bool(config.api_key())
        state = 'missing_key' if not credential_configured else 'rate_limited' if budget['retry_at'] else 'budget' if not budget['remaining_requests'] or not budget['remaining_tokens'] else 'configured'
        groq = {'state': state,
                'model': chosen.model, 'fallback_model': chosen.fallback, 'budget': budget, 'credential_configured': credential_configured}
        if state == 'rate_limited':
            groq.update(message='The AI service is rate-limited. New model requests can resume after the indicated cooldown.', retry_at=budget['retry_at'])
        elif state == 'budget':
            groq.update(message='The local daily AI usage budget has been reached. Check Usage & limits.', retry_at=budget['resets_at'])
        elif state == 'missing_key':
            groq['message'] = 'Add an API key to connect the AI engine.'
    except ProviderError as exc:
        groq = {'state': exc.state, 'message': str(exc), 'credential_configured': bool(config.api_key())}
    status = {'groq': groq, 'tavily': {'state': 'keyless', 'message': 'Search and Extract use Tavily’s free keyless access.', 'search_fallback': fallback_status()}}
    local = search_cache.settings()
    from .research import search_retry_at
    local_retry = search_retry_at('searxng')
    status['searxng'] = {'state': 'rate_limited' if local_retry else 'configured', 'retry_at': local_retry, 'endpoint': local.endpoint, 'message': 'Local SearXNG is configured. Test for genuine upstream results.'}
    resume_at = tavily_retry_at()
    if resume_at:
        status['tavily'].update(state='rate_limited', retry_at=resume_at, message='Tavily keyless cooldown is active. Retry after the indicated time.')
    with connection() as db:
        for name, value in status.items():
            row = db.execute('SELECT value FROM app_settings WHERE key = ?', (f'internal:provider_check:{name}',)).fetchone()
            if row and value['state'] not in ('missing_key', 'configuration', 'rate_limited', 'budget'):
                check = json.loads(row['value'])
                if name != 'groq' or check.get('configured_model', check.get('model')) == value.get('model') and check.get('configured_fallback', value.get('fallback_model')) == value.get('fallback_model'):
                    value['last_check'] = check
    return status


async def check_groq() -> dict:
    chosen = None
    try:
        provider = active_provider()
        chosen = provider.config
        models = await provider.validate_key()
        fallback_available = bool(chosen.fallback and chosen.fallback in models)
        if chosen.model not in models:
            if not fallback_available:
                return {'state': 'model_unavailable', 'message': 'The key is accepted, but neither configured model is available. Review advanced model settings.',
                        'model': chosen.model, 'configured_model': chosen.model, 'configured_fallback': chosen.fallback, 'fallback_available': False}
            provider = GroqProvider(replace(chosen, model=chosen.fallback, fallback=''))
        result = await provider.complete([{'role': 'user', 'content': 'Reply with only OK.'}], max_tokens=128)
        active = result.usage['model']
        return {'state': 'healthy', 'message': 'AI connection verified using the configured backup model.' if active != chosen.model else 'AI connection verified. A real model reply was received.',
                'model': active, 'configured_model': chosen.model, 'configured_fallback': chosen.fallback,
                'fallback_available': fallback_available, 'fallback_used': active != chosen.model}
    except ProviderError as exc:
        return {'state': exc.state, 'message': str(exc), 'retry_at': exc.retry_at,
                **({'configured_model': chosen.model, 'configured_fallback': chosen.fallback} if chosen else {})}


async def check_tavily() -> dict:
    provider = TavilySearch()
    try:
        results = await call_tavily(provider.search, 'Python official documentation asyncio tasks', 2)
        if not results:
            return {'state': 'empty_results', 'message': 'Tavily returned no usable search results.'}
        page = await call_tavily(provider.extract, results[0]['url'])
        if not page.get('content'):
            return {'state': 'no_content', 'message': 'Tavily Search worked, but Extract returned no usable page.'}
        return {'state': 'healthy', 'message': 'Tavily keyless Search and Extract returned usable results.',
                'result_count': len(results), 'extracted_url': page['url']}
    except SearchRejected as exc:
        return {'state': exc.state, 'message': str(exc), 'http_status': exc.status,
                'retry_after': exc.retry_after}
    except ValueError:
        return {'state': 'provider_failure', 'message': 'Tavily returned a source that could not be safely retrieved.'}


async def check_searxng(query: str = 'Python asyncio Task official documentation') -> dict:
    provider = SearxngSearch()
    if not await provider.health():
        return {'state': 'unavailable', 'message': 'Local SearXNG is not reachable. Start or retry it in Integrations.'}
    try:
        # A connection test bypasses the search cache and verifies the selected local service.
        from .research import call_search_provider
        from .search_provider import search_slot
        async with search_slot():
            results = await call_search_provider('searxng', provider.search, query, 5)
        warnings = results[0].get('upstream_warnings', []) if results else []
        return {'state': 'healthy', 'message': 'Local search returned genuine public results.' + (' Some upstream engines did not respond.' if warnings else ''), 'result_count': len(results), 'upstream_warnings': warnings,
                'results': results, 'endpoint': provider.preferences.endpoint}
    except SearchRejected as exc:
        return {'state': exc.state, 'message': str(exc), 'http_status': exc.status, 'retry_after': exc.retry_after, 'endpoint': provider.preferences.endpoint}

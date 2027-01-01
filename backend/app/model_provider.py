"""Model transport, durable Groq usage accounting, and retry policy."""
import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import json
import logging
import os
import re
import time
from weakref import WeakKeyDictionary

import httpx

from . import config, productivity
from .db import connection
from .workspace import redact_secrets

logger = logging.getLogger(__name__)
GROQ_URL = 'https://api.groq.com/openai/v1'
# Published per-million-token list prices. These are estimates, including on free accounts.
PRICES = {
    config.GROQ_MODEL: (Decimal('0.33'), Decimal('0.71')),
    config.GROQ_FALLBACK_MODEL: (Decimal('0.17'), Decimal('0.36')),
}
_model_locks = WeakKeyDictionary()


def _client(timeout: float | httpx.Timeout) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, trust_env=False)


class ProviderError(RuntimeError):
    def __init__(self, state: str, message: str, retry_at: float | None = None, *, scheduled: bool = False):
        super().__init__(message)
        self.state = state
        self.retry_at = retry_at
        self.scheduled = scheduled


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    model: str
    fallback: str
    daily_requests: int
    daily_tokens: int


def selection() -> ProviderConfig:
    saved = productivity.get_settings()
    provider = saved.get('ai_provider') or os.getenv('CADO_AI_PROVIDER', 'groq')
    if provider != 'groq':
        raise ProviderError('configuration', 'The configured AI engine is unavailable. Review AI connection settings.')
    model = saved.get('groq_model') or os.getenv('GROQ_MODEL', config.GROQ_MODEL)
    fallback = saved.get('groq_fallback_model')
    if fallback is None:
        fallback = os.getenv('GROQ_FALLBACK_MODEL', config.GROQ_FALLBACK_MODEL)
    if not model or any(not re.fullmatch(r'[A-Za-z0-9._/-]{0,100}', item) or item.startswith(('gsk_', 'sk-'))
                        or redact_secrets(item) != item for item in (model, fallback)):
        raise ProviderError('configuration', 'Enter a valid AI model identifier in advanced settings.')
    try:
        requests = saved.get('groq_daily_requests') or int(os.getenv('GROQ_DAILY_REQUESTS', '90'))
        tokens = saved.get('groq_daily_tokens') or int(os.getenv('GROQ_DAILY_TOKENS', '180000'))
        if not 1 <= requests <= 100_000 or not 1000 <= tokens <= 100_000_000:
            raise ValueError
    except ValueError:
        raise ProviderError('configuration', 'Set positive daily AI request and token budgets.') from None
    return ProviderConfig(provider, model, fallback, requests, tokens)


def _day() -> tuple[str, float]:
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today.date().isoformat(), (today + timedelta(days=1)).timestamp()


def _usage_row(db, provider: str, day: str):
    return db.execute("""SELECT COUNT(*) AS requests, COALESCE(SUM(COALESCE(actual_tokens, reserved_tokens)), 0) AS tokens,
        COALESCE(SUM(actual_tokens), 0) AS reported_tokens
        FROM provider_calls WHERE provider = ? AND day = ?""", (provider, day)).fetchone()


def usage_status(chosen: ProviderConfig) -> dict:
    day, resets = _day()
    with connection() as db:
        row = dict(_usage_row(db, chosen.provider, day))
        limit = db.execute('SELECT resume_at FROM provider_cooldowns WHERE provider = ?', (chosen.provider,)).fetchone()
        costs = db.execute("""SELECT estimated_cost_usd FROM provider_calls
            WHERE provider = ? AND day = ? AND estimated_cost_usd IS NOT NULL""", (chosen.provider, day))
        estimated = sum((Decimal(item[0]) for item in costs), Decimal(0))
    return {**row, 'request_limit': chosen.daily_requests, 'token_limit': chosen.daily_tokens,
            'remaining_requests': max(0, chosen.daily_requests - row['requests']),
            'remaining_tokens': max(0, chosen.daily_tokens - row['tokens']),
            'estimated_cost_usd': str(estimated), 'resets_at': resets,
            'retry_at': limit[0] if limit and limit[0] > time.time() else None}


def _reserve(chosen: ProviderConfig, model: str, task_id: str | None, prompt_estimate: int, output_limit: int) -> int:
    day, resets = _day()
    tokens = prompt_estimate + output_limit
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        cooldown = db.execute('SELECT resume_at FROM provider_cooldowns WHERE provider = ?', (chosen.provider,)).fetchone()
        if cooldown and cooldown[0] > time.time():
            raise ProviderError('rate_limited', 'The AI service is temporarily rate-limited. Retry after the cooldown ends.', cooldown[0], scheduled=True)
        row = _usage_row(db, chosen.provider, day)
        if tokens > chosen.daily_tokens:
            raise ProviderError('budget', 'This request is larger than the configured daily token budget.')
        if row['requests'] >= chosen.daily_requests or row['tokens'] + tokens > chosen.daily_tokens:
            raise ProviderError('budget', 'Cado reached its local AI usage budget. The budget resets at midnight UTC.', resets)
        if task_id:
            previous = db.execute("""SELECT COALESCE(SUM(COALESCE(actual_tokens,reserved_tokens)),0) AS tokens
                FROM provider_calls WHERE task_id = ?""", (task_id,)).fetchone()
            if previous['tokens'] + tokens > int(os.getenv('CADO_AGENT_MAX_TOKENS', '400000')):
                raise ProviderError('budget', 'This task reached its model token budget.')
            usd_limit = os.getenv('CADO_AGENT_MAX_USD')
            if usd_limit:
                from decimal import InvalidOperation
                try:
                    limit = Decimal(usd_limit)
                    if not limit.is_finite() or limit <= 0:
                        raise InvalidOperation
                except InvalidOperation:
                    raise ProviderError('configuration', 'Set a positive CADO_AGENT_MAX_USD.') from None
                cost_rows = db.execute("""SELECT model, reserved_tokens, estimated_cost_usd, actual_tokens
                    FROM provider_calls WHERE task_id = ?""", (task_id,))
                spent = Decimal(0)
                for earlier in cost_rows:
                    if earlier['estimated_cost_usd'] is not None:
                        spent += Decimal(earlier['estimated_cost_usd'])
                    elif earlier['actual_tokens'] != 0:
                        rates = PRICES.get(earlier['model'])
                        if not rates:
                            raise ProviderError('budget', 'A previous request has no known pricing.')
                        spent += earlier['reserved_tokens'] * max(rates) / 1_000_000
                rates = PRICES.get(model)
                if not rates or spent + (prompt_estimate * rates[0] + output_limit * rates[1]) / 1_000_000 > limit:
                    raise ProviderError('budget', 'The next request would exceed the task’s estimated USD budget or has no known pricing.')
        # The service publishes its actual remaining TPM and RPD in response
        # headers. Reserve against that snapshot before sending another request.
        # Unknown or expired capacity is left to the provider to determine.
        windows = db.execute('SELECT * FROM groq_capacity WHERE model = ? AND reset_at > ?',
                             (model, time.time())).fetchall()
        demand = {'tokens': tokens, 'requests': 1}
        waits = [window['reset_at'] for window in windows if
                 window['remaining'] < min(demand[window['resource']], window['capacity'])]
        if waits:
            raise ProviderError('rate_limited', 'Waiting for AI request capacity to replenish.', max(waits), scheduled=True)
        for window in windows:
            db.execute('UPDATE groq_capacity SET remaining = MAX(0, remaining - ?) WHERE model = ? AND resource = ?',
                       (demand[window['resource']], model, window['resource']))
        return db.execute("""INSERT INTO provider_calls(day, provider, model, task_id, reserved_tokens)
            VALUES (?,?,?,?,?)""", (day, chosen.provider, model, task_id, tokens)).lastrowid


def _finish(identifier: int, model: str, usage: dict | None, outcome: str) -> dict:
    usage = usage if isinstance(usage, dict) else {}
    def count(key):
        value = usage.get(key)
        return value if type(value) is int and value >= 0 else None
    prompt, output, total = count('prompt_tokens'), count('completion_tokens'), count('total_tokens')
    if total is None and prompt is not None and output is not None:
        total = prompt + output
    rates = PRICES.get(model)
    cost = str((prompt * rates[0] + output * rates[1]) / 1_000_000) if rates and prompt is not None and output is not None else None
    with connection() as db:
        reserved = db.execute('SELECT reserved_tokens FROM provider_calls WHERE id = ?', (identifier,)).fetchone()[0]
        db.execute('UPDATE provider_calls SET actual_tokens = ?, estimated_cost_usd = ?, outcome = ? WHERE id = ?',
                   (total if total is not None else 0 if outcome == 'rejected' else None, cost, outcome, identifier))
    return {'provider': 'groq', 'model': model, 'input_tokens': prompt, 'output_tokens': output,
            'total_tokens': total if total is not None else 0 if outcome == 'rejected' else reserved,
            'usage_reported': total is not None,
            'estimated_cost_usd': cost}


def _seconds(value: str) -> float | None:
    try:
        number = float(value)
        return number if 0 <= number <= 86400 else None
    except ValueError:
        pass
    units = {'h': 3600, 'm': 60, 's': 1, 'ms': 0.001}
    parts = re.findall(r'(\d+(?:\.\d+)?)(ms|[hms])', value)
    if parts and ''.join(number + unit for number, unit in parts) == value:
        return min(86400, sum(float(number) * units[unit] for number, unit in parts))
    return None


def _remember_capacity(model: str, headers: httpx.Headers) -> None:
    """Record only well-formed, provider-reported capacity and reset times."""
    now = time.time()
    with connection() as db:
        for resource in ('requests', 'tokens'):
            try:
                remaining = int(headers[f'x-ratelimit-remaining-{resource}'])
                capacity = int(headers[f'x-ratelimit-limit-{resource}'])
                reset = _seconds(headers[f'x-ratelimit-reset-{resource}'])
            except (KeyError, ValueError):
                continue
            if reset is None or not 0 <= remaining <= capacity or capacity <= 0:
                continue
            # A little margin avoids waking at the provider's reset boundary.
            db.execute('''INSERT INTO groq_capacity VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(model, resource) DO UPDATE SET remaining = excluded.remaining,
                capacity = excluded.capacity, reset_at = excluded.reset_at''',
                (model, resource, remaining, capacity, now + reset + 1))


def http_error(response: httpx.Response, error_code: str = '') -> ProviderError:
    status = response.status_code
    if status == 403:
        return ProviderError('access_denied', 'The AI service denied access to this request. Check model access and account permissions.')
    if status == 401:
        return ProviderError('invalid_key', 'The AI service rejected the credential or access. Verify the key and model permissions in Settings.')
    if status == 429:
        hint = response.headers.get('retry-after', '')
        delay = _seconds(hint)
        if delay is None and hint:
            try:
                delay = parsedate_to_datetime(hint).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                pass
        if delay is not None and delay < 0:
            delay = None
        if delay is None:
            exhausted = [name for name in ('requests', 'tokens')
                         if response.headers.get(f'x-ratelimit-remaining-{name}') == '0']
            resets = [_seconds(response.headers.get(f'x-ratelimit-reset-{name}', '')) for name in exhausted]
            delay = max((value for value in resets if value is not None), default=30)
        until = time.time() + min(86400, max(5, delay))
        return ProviderError('rate_limited', 'The AI service reached a rate limit. Retry after the cooldown ends.', until)
    if status == 404 or (status == 400 and error_code in ('model_not_found', 'model_decommissioned', 'model_not_available', 'unsupported_model', 'model_not_supported')):
        return ProviderError('model_unavailable', 'The selected AI model is unavailable. Check model configuration.')
    if status >= 500:
        return ProviderError('unavailable', f'The AI service is temporarily unavailable (HTTP {status}).')
    if status == 400 and error_code in ('json_validate_failed', 'tool_use_failed'):
        return ProviderError('invalid_decision', 'The AI service returned an invalid tool decision.')
    if status == 408:
        return ProviderError('timeout', 'The AI service timed out.')
    return ProviderError('model_failure', f'The AI service rejected the request (HTTP {status}). Check the model and request limits.')


def _cooldown(chosen: ProviderConfig, retry_at: float) -> None:
    with connection() as db:
        db.execute("""INSERT INTO provider_cooldowns VALUES (?,?) ON CONFLICT(provider)
            DO UPDATE SET resume_at = MAX(provider_cooldowns.resume_at, excluded.resume_at)""",
            (chosen.provider, retry_at))


@dataclass
class Completion:
    text: str
    usage: dict


class GroqProvider:
    def __init__(self, chosen: ProviderConfig):
        self.config = chosen

    async def events(self, messages, *, max_tokens: int, decision_schema=None, functions=None,
                     forced_tool: str | None = None, stream=False, task_id=None):
        # Keep local requests ordered so capacity headers cannot race between
        # chat and background tasks. Independent local tools can still run in parallel.
        loop = asyncio.get_running_loop()
        lock = _model_locks.setdefault(loop, asyncio.Lock())
        async with lock:
            async with aclosing(self._events(messages, max_tokens=max_tokens, decision_schema=decision_schema,
                                             functions=functions, forced_tool=forced_tool, stream=stream, task_id=task_id)) as stream_events:
                async for event in stream_events:
                    yield event

    async def _events(self, messages, *, max_tokens: int, decision_schema=None, functions=None,
                      forced_tool: str | None = None, stream=False, task_id=None):
        key = config.api_key()
        if not key:
            raise ProviderError('missing_key', 'Connect the AI engine in Settings by adding an API key before starting model work.')
        chosen = self.config
        safe_messages = [{**item, 'content': redact_secrets(item['content'])} for item in messages]
        prompt_estimate = len(json.dumps([safe_messages, functions, decision_schema], ensure_ascii=False).encode()) // 3 + 128
        models = list(dict.fromkeys(filter(None, (chosen.model, chosen.fallback))))
        for index, model in enumerate(models):
            if index and task_id:
                from . import tasks
                tasks.event(task_id, 'fallback', 'Using the configured backup AI model after the primary request failed.', {'model': model})
            body = {'model': model, 'messages': safe_messages, 'max_completion_tokens': max_tokens, 'stream': stream}
            if model in PRICES:
                body['reasoning_effort'] = 'low'
            if decision_schema:
                body['temperature'] = 0.2
                body['response_format'] = {'type': 'json_schema', 'json_schema': {
                    'name': 'cado_decision', 'strict': True, 'schema': decision_schema,
                }} if model in PRICES else {'type': 'json_object'}
            if functions:
                body.update(tools=[{'type': 'function', 'function': function} for function in functions],
                            tool_choice='required', parallel_tool_calls=False, temperature=0.2)
                if forced_tool:
                    body['tool_choice'] = {'type': 'function', 'function': {'name': forced_tool}}
            if stream:
                body['stream_options'] = {'include_usage': True}
            for attempt in range(3):
                identifier = _reserve(chosen, model, task_id, prompt_estimate, max_tokens)
                usage, outcome, emitted, error = None, 'interrupted', False, None
                try:
                    async with _client(httpx.Timeout(30, connect=8)) as client:
                        async with client.stream('POST', f'{GROQ_URL}/chat/completions', json=body,
                                                 headers={'Authorization': f'Bearer {key}'}) as response:
                            _remember_capacity(model, response.headers)
                            if not response.is_success:
                                outcome = 'rejected'
                                error_code = ''
                                if response.status_code in (400, 404):
                                    try:
                                        body_bytes = b''
                                        async for chunk in response.aiter_bytes():
                                            body_bytes += chunk
                                            if len(body_bytes) > 32_000:
                                                break
                                        else:
                                            error_code = json.loads(body_bytes).get('error', {}).get('code', '')
                                    except (ValueError, AttributeError):
                                        pass
                                raise http_error(response, error_code)
                            if stream:
                                complete = False
                                done = False
                                async for line in response.aiter_lines():
                                    if not line.startswith('data:'):
                                        continue
                                    data = line[5:].strip()
                                    if data == '[DONE]':
                                        done = True
                                        break
                                    payload = json.loads(data)
                                    extension = payload.get('x_groq') or {}
                                    usage = payload.get('usage') or extension.get('usage') or usage
                                    if payload.get('error'):
                                        raise ProviderError('model_failure', 'The AI service interrupted the reply.')
                                    for choice in payload.get('choices') or []:
                                        fragment = choice.get('delta', {}).get('content')
                                        if isinstance(fragment, str) and fragment:
                                            emitted = True
                                            yield fragment
                                        complete |= choice.get('finish_reason') == 'stop'
                                if not (complete and done and emitted):
                                    raise ProviderError('model_failure', 'The AI service did not finish its reply.')
                                text = ''
                            else:
                                payload = json.loads(await response.aread())
                                usage = payload.get('usage')
                                choice = payload['choices'][0]
                                message = choice['message']
                                if functions:
                                    calls = message.get('tool_calls') or []
                                    if len(calls) != 1 or choice.get('finish_reason') not in ('tool_calls', 'stop'):
                                        raise ProviderError('invalid_decision', 'The AI returned an invalid tool selection.')
                                    call = calls[0]['function']
                                    text = json.dumps({'tool': call['name'], 'arguments_json': call['arguments']})
                                else:
                                    text = message.get('content')
                                if not functions and (choice.get('finish_reason') != 'stop' or not isinstance(text, str) or not text.strip()):
                                    if decision_schema:
                                        raise ProviderError('invalid_decision', 'The AI did not finish its structured decision.')
                                    raise ProviderError('model_failure', 'The AI did not finish a usable response.')
                    outcome = 'completed'
                except ProviderError as exc:
                    error = exc
                except httpx.TimeoutException:
                    error = ProviderError('timeout', 'The AI service timed out.')
                except httpx.RequestError:
                    error = ProviderError('unavailable', 'The AI service could not be reached.')
                except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                    error = ProviderError('invalid_decision' if functions or decision_schema else 'model_failure',
                                          'The AI service returned an unreadable response.')
                finally:
                    tracked = _finish(identifier, model, usage, outcome)
                    if task_id:
                        from . import tasks
                        tasks.event(task_id, 'model_usage', 'AI model request', {**tracked, 'outcome': outcome})
                if error is None:
                    yield Completion(redact_secrets(text), {**tracked, 'fallback_used': index > 0})
                    return
                logger.warning('Groq request failed model=%s state=%s', model, error.state)
                if error.retry_at:
                    _cooldown(chosen, error.retry_at)
                if emitted or error.state not in ('timeout', 'unavailable', 'model_unavailable'):
                    raise error
                if error.state != 'model_unavailable' and attempt < 2:
                    await asyncio.sleep(0.5 * (2 ** attempt))
                    continue
                if index + 1 == len(models):
                    if error.state in ('timeout', 'unavailable') and task_id:
                        # All short transport retries and configured models were
                        # exhausted. Defer the durable task instead of failing it.
                        raise ProviderError(error.state, str(error), time.time() + 30)
                    raise error
                break

    async def complete(self, messages, **options) -> Completion:
        async with aclosing(self.events(messages, **options)) as events:
            async for result in events:
                if isinstance(result, Completion):
                    return result
        raise ProviderError('model_failure', 'The AI service returned no completion.')

    async def validate_key(self) -> list[str]:
        key = config.api_key()
        if not key:
            raise ProviderError('missing_key', 'Connect the AI engine in Settings.')
        try:
            async with _client(12) as client:
                response = await client.get(f'{GROQ_URL}/models', headers={'Authorization': f'Bearer {key}'})
            if not response.is_success:
                raise http_error(response)
            return [item['id'] for item in response.json()['data'] if isinstance(item.get('id'), str)]
        except httpx.TimeoutException:
            raise ProviderError('timeout', 'The AI service timed out.') from None
        except httpx.RequestError:
            raise ProviderError('unavailable', 'The AI service could not be reached.') from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError('model_failure', 'The AI service returned an unreadable model list.') from None


PROVIDERS = {'groq': GroqProvider}


def active_provider() -> GroqProvider:
    chosen = selection()
    return PROVIDERS[chosen.provider](chosen)

"""Isolated, bounded Playwright sessions for browser agent tasks.

Page text is untrusted. No browser cookie or storage state is persisted.
"""
import asyncio
import os
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlparse

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

from .research import validate_public_url
from .workspace import redact_configured_secrets, workspace_root


def allowed_url(url: str) -> str:
    parsed = urlparse(url)
    if redact_configured_secrets(url) != url or any(any(word in key.lower() for word in ('token', 'password', 'secret', 'api_key', 'session', 'auth_code')) for key, _ in parse_qsl(parsed.query)):
        raise ValueError('Credential-bearing URLs are blocked')
    origin = f'{parsed.scheme}://{parsed.netloc}'
    fixtures = {item.strip() for item in os.getenv('CADO_BROWSER_TEST_ORIGINS', '').split(',') if item.strip()}
    if origin in fixtures and parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.username is None and parsed.password is None:
        return url
    validate_public_url(url)
    configured = {item.strip() for item in os.getenv('CADO_BROWSER_ALLOWED_ORIGINS', '').split(',') if item.strip()}
    if os.getenv('CADO_DISTRIBUTION') == '1' and not configured:
        raise ValueError('Managed browser requires an explicit trusted-origin list in the alpha. See the installation guide. Public research can use direct HTTPS retrieval.')
    if configured and origin not in configured:
        raise ValueError('Site is not in CADO_BROWSER_ALLOWED_ORIGINS')
    return url


@dataclass
class Session:
    context: BrowserContext
    page: Page
    pending_submit: dict | None = None
    pending_button: dict | None = None
    submit_allowed: bool = False
    submit_target: str | None = None
    submit_method: str | None = None
    allowed_origins: set[str] | None = None

    def require_request_permission(self, url: str, method: str) -> None:
        if method in ('GET', 'HEAD'):
            return
        if not self.submit_allowed or url != self.submit_target or method != self.submit_method:
            raise ValueError('Background writes are blocked')
        self.submit_allowed = False


def origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f'{parsed.scheme}://{parsed.netloc}'


class BrowserManager:
    def __init__(self):
        self.playwright: Playwright | None = None
        self.browser: Browser | None = None
        self.sessions: dict[str, Session] = {}
        self.lock = asyncio.Lock()

    async def session(self, task_id: str) -> Session:
        async with self.lock:
            if task_id in self.sessions:
                return self.sessions[task_id]
            if self.playwright is None:
                self.playwright = await async_playwright().start()
                try:
                    self.browser = await self.playwright.chromium.launch(headless=True)
                except PlaywrightError:
                    await self.playwright.stop()
                    self.playwright = None
                    raise ValueError('Managed Chromium could not launch. Install the optional browser runtime using the installation guide.') from None
            assert self.browser is not None
            context = await self.browser.new_context(accept_downloads=False, service_workers='block')
            # Managed browsing has no authorized WebSocket tool or message-level policy.
            async def close_socket(socket_route):
                await socket_route.close()
            await context.route_web_socket('**/*', close_socket)
            session = Session(context, await context.new_page())

            async def route_handler(route):
                request = route.request
                try:
                    allowed_url(request.url)
                    if session.allowed_origins is None or origin_of(request.url) not in session.allowed_origins:
                        raise ValueError('Site was not opened by Cado')
                    session.require_request_permission(request.url, request.method)
                    await route.continue_()
                except ValueError:
                    await route.abort()

            await context.route('**/*', route_handler)
            self.sessions[task_id] = session
            return session

    async def close(self, task_id: str):
        async with self.lock:
            session = self.sessions.pop(task_id, None)
            if session:
                await session.context.close()
            if not self.sessions and self.browser:
                await self.browser.close()
                await self.playwright.stop()
                self.browser = self.playwright = None

    async def close_all(self):
        for task_id in list(self.sessions):
            await self.close(task_id)


manager = BrowserManager()


async def open_page(task_id: str, url: str) -> dict:
    allowed_url(url)
    session = await manager.session(task_id)
    session.pending_submit = None
    session.pending_button = None
    session.allowed_origins = {origin_of(url)}
    response = await session.page.goto(url, wait_until='domcontentloaded', timeout=15000)
    if response is None or not response.ok:
        raise ValueError(f'Page could not be retrieved (HTTP {response.status if response else "unavailable"})')
    allowed_url(session.page.url)
    return await inspect_page(task_id)


async def inspect_page(task_id: str) -> dict:
    session = await manager.session(task_id)
    page = session.page
    if page.url == 'about:blank':
        return {'status': 'blank', 'url': page.url}
    allowed_url(page.url)
    snapshot = await page.evaluate('''() => ({
      text: (document.body?.innerText || '').slice(0, 10000),
      links: [...document.querySelectorAll('a[href]')].filter(x => x.getClientRects().length).slice(0, 30).map(x => ({text: (x.innerText || '').slice(0, 100), href: x.href})),
      fields: [...document.querySelectorAll('input,textarea,select')].filter(x => x.getClientRects().length).slice(0, 30).map(x => ({tag: x.tagName.toLowerCase(), type: x.type || '', name: x.name || '', id: x.id || '', label: x.labels?.[0]?.innerText?.slice(0, 100) || ''})),
      buttons: [...document.querySelectorAll('button')].filter(x => x.getClientRects().length).slice(0, 20).map(x => ({text: x.innerText.slice(0, 100), type: x.type}))
    })''')
    return {'status': 'ready', 'url': page.url, 'title': (await page.title())[:200], **snapshot}


async def click_link(task_id: str, selector: str) -> dict:
    session = await manager.session(task_id)
    locator = session.page.locator(selector)
    if await locator.count() != 1 or await locator.evaluate('(e) => e.tagName.toLowerCase()') != 'a':
        raise ValueError('Choose one visible link by CSS selector')
    href = await locator.get_attribute('href')
    if not href:
        raise ValueError('Link has no destination')
    from urllib.parse import urljoin
    target = allowed_url(urljoin(session.page.url, href))
    session.allowed_origins.add(origin_of(target))
    session.pending_submit = None
    session.pending_button = None
    before = await inspect_page(task_id)
    await locator.click(timeout=8000)
    await session.page.wait_for_load_state('domcontentloaded', timeout=8000)
    after = await inspect_page(task_id)
    if before['url'] == after['url'] and before.get('text') == after.get('text'):
        raise RuntimeError('Link click did not produce an observable page change')
    return after


async def scroll_page(task_id: str, pixels: int) -> dict:
    session = await manager.session(task_id)
    await session.page.mouse.wheel(0, pixels)
    return await inspect_page(task_id)


async def wait_visible(task_id: str, selector: str) -> dict:
    session = await manager.session(task_id)
    await session.page.locator(selector).first.wait_for(state='visible', timeout=8000)
    return await inspect_page(task_id)


async def prepare_button(task_id: str, selector: str) -> dict:
    session = await manager.session(task_id)
    button = session.page.locator(selector)
    if await button.count() != 1:
        raise ValueError('Choose one visible button')
    info = await button.evaluate('''e => ({tag:e.tagName.toLowerCase(),label:(e.innerText || e.value || '').slice(0,120),visible:!!e.getClientRects().length,inForm:!!e.closest('form')})''')
    if info['tag'] != 'button' or not info['visible'] or info['inForm']:
        raise ValueError('Only visible non-form buttons can use this action')
    result = {'url': session.page.url, 'selector': selector, 'label': info['label']}
    session.pending_button = result
    return result


async def click_button(task_id: str, expected: dict) -> dict:
    session = manager.sessions.get(task_id)
    if not session or session.pending_button != expected:
        raise ValueError('Prepared button is unavailable or changed; request fresh approval')
    current = await prepare_button(task_id, expected['selector'])
    if current != expected:
        raise ValueError('Button changed since approval')
    before = await inspect_page(task_id)
    session.pending_button = None
    await session.page.locator(expected['selector']).click(timeout=8000)
    after = await inspect_page(task_id)
    if before['url'] == after['url'] and before.get('text') == after.get('text'):
        raise RuntimeError('Button click did not produce an observable page change')
    return after


async def fill_field(task_id: str, selector: str, value: str) -> dict:
    session = await manager.session(task_id)
    locator = session.page.locator(selector)
    if await locator.count() != 1:
        raise ValueError('Choose one visible form field by CSS selector')
    info = await locator.evaluate('''e => ({tag:e.tagName.toLowerCase(),type:e.type || '',name:e.name || '',visible:!!e.getClientRects().length})''')
    if not info['visible'] or info['tag'] not in ('input', 'textarea') or info['type'] in ('password','hidden','file'):
        raise ValueError('Field cannot be filled by Cado')
    if any(word in (info['name'] + selector).lower() for word in ('password','secret','token','otp','code','card','cvv')):
        raise ValueError('Credential and payment fields are blocked')
    await locator.fill(value[:2000], timeout=8000)
    session.pending_submit = None
    session.pending_button = None
    return {'url': session.page.url, 'field': info['name'] or selector, 'filled': True, 'value': '[redacted]'}


async def select_option(task_id: str, selector: str, value: str) -> dict:
    session = await manager.session(task_id)
    locator = session.page.locator(selector)
    if await locator.count() != 1 or await locator.evaluate('e => e.tagName.toLowerCase()') != 'select':
        raise ValueError('Choose one select field')
    name = await locator.get_attribute('name') or ''
    if any(word in (name + selector).lower() for word in ('password','secret','token','otp','code','card','cvv')):
        raise ValueError('Credential and payment fields are blocked')
    await locator.select_option(value=value, timeout=8000)
    session.pending_submit = None
    session.pending_button = None
    return {'url': session.page.url, 'field': selector, 'selected': True, 'value': '[redacted]'}


def screenshot_path(task_id: str) -> Path:
    from uuid import UUID
    UUID(task_id)
    return workspace_root() / 'browser_snapshots' / f'{task_id}.png'


async def capture(task_id: str) -> dict:
    session = await manager.session(task_id)
    if session.page.url == 'about:blank':
        raise ValueError('Open a page before capturing it')
    path = screenshot_path(task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    await session.page.screenshot(path=str(path), full_page=False, timeout=8000)
    return {'url': session.page.url, 'screenshot': f'/api/tasks/{task_id}/screenshot'}


async def prepare_submit(task_id: str, form_selector: str) -> dict:
    session = await manager.session(task_id)
    form = session.page.locator(form_selector)
    if await form.count() != 1 or await form.evaluate('e => e.tagName.toLowerCase()') != 'form':
        raise ValueError('Choose one form by CSS selector')
    fields = await form.evaluate('''f => [...f.elements].filter(e => e.name && !['password','hidden','file'].includes(e.type)).map(e => ({name:e.name,value:String(e.value).slice(0,500)})).slice(0,30)''')
    if any(any(word in item['name'].lower() for word in ('password','secret','token','otp','card','cvv')) for item in fields):
        raise ValueError('Credential or payment fields require manual handling')
    from urllib.parse import urljoin
    target = urljoin(session.page.url, await form.get_attribute('action') or session.page.url)
    allowed_url(target)
    summary = {'url': session.page.url, 'target': target, 'method': (await form.get_attribute('method') or 'GET').upper(), 'form_selector': form_selector, 'fields': fields}
    session.pending_submit = summary
    session.pending_button = None
    return summary


async def submit(task_id: str, expected: dict) -> dict:
    session = manager.sessions.get(task_id)
    if not session or session.pending_submit != expected:
        raise ValueError('Prepared form is unavailable or changed; inspect and request fresh approval')
    form = session.page.locator(expected['form_selector'])
    current = await prepare_submit(task_id, expected['form_selector'])
    if current != expected:
        raise ValueError('Form changed since approval; request fresh approval')
    session.submit_allowed = True
    session.submit_target = expected['target']
    session.submit_method = expected['method']
    session.pending_submit = None
    try:
        async with session.page.expect_response(lambda response: response.url == expected['target'] and response.request.method == expected['method'], timeout=10000) as pending_response:
            try:
                await form.evaluate('f => f.requestSubmit()')
            except PlaywrightError as exc:
                if 'Execution context was destroyed' not in str(exc):
                    raise
        response = await pending_response.value
        if response.status >= 400:
            raise RuntimeError(f'Form target returned HTTP {response.status}')
        if 300 <= response.status < 400 and response.headers.get('location'):
            from urllib.parse import urljoin
            final_url = allowed_url(urljoin(response.url, response.headers['location']))
            await session.page.wait_for_url(final_url, wait_until='domcontentloaded', timeout=10000)
        else:
            await session.page.wait_for_load_state('networkidle', timeout=10000)
        return {'submitted': True, 'target_status': response.status, 'page': await inspect_page(task_id)}
    finally:
        session.submit_allowed = False
        session.submit_target = None
        session.submit_method = None

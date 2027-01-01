"""Validated, permissioned tools. Models receive names and schemas, never raw execution access."""
import ast
import asyncio
import inspect
import hashlib
import json
import operator
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from pydantic import BaseModel, ConfigDict, Field
from . import browser_agent, coding, local_files, mac_control, productivity, projects, research, search_cache, search_provider, tasks, workspace


class Args(BaseModel):
    model_config = ConfigDict(extra='forbid')


class MacShortcut(Args):
    shortcut: str = Field(min_length=1, max_length=40)
class MacButton(Args):
    label: str = Field(min_length=1, max_length=50)
class MacText(Args):
    text: str = Field(min_length=1, max_length=2000)

class Calculation(Args): expression: str = Field(min_length=1, max_length=120)
class FilePath(Args): path: str = Field(min_length=1, max_length=300)
class Folder(Args): folder: str = Field(default='', max_length=300)
class LocalText(FilePath): content: str = Field(max_length=50_000)
class LocalMoves(Args):
    sources: list[str] = Field(min_length=1, max_length=100)
    destination: str = Field(min_length=1, max_length=300)
class ApprovedMoves(LocalMoves): proposal_id: str = Field(min_length=36, max_length=36)
class Document(Args):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=100_000)
    kind: Literal['markdown', 'text'] = 'markdown'
    expected_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
class Search(Args):
    query: str = Field(min_length=2, max_length=300)
    fresh: bool = False
class SavedResearch(Args): query: str = Field(min_length=2, max_length=100)
class SourceExcerpt(Args):
    url: str = Field(min_length=8, max_length=1000)
    quote: str = Field(min_length=12, max_length=500)


class ResearchClaim(Args):
    claim: str = Field(min_length=5, max_length=350)
    status: Literal['source_supported', 'conflicting', 'uncertain', 'inference', 'assumption']
    citations: list[SourceExcerpt] = Field(max_length=3)


class ResearchReport(Args):
    title: str = Field(min_length=1, max_length=120)
    synthesis: str = Field(min_length=10, max_length=8000)
    claims: list[ResearchClaim] = Field(min_length=2, max_length=10)
class WebPage(Args): url: str = Field(min_length=8, max_length=1000)
class FetchPage(WebPage): fresh: bool = False
class ProjectGoal(Args): goal: str = Field(default='', max_length=500)
class ProjectSearch(Args): query: str = Field(min_length=1, max_length=100)
class CodeFile(Args):
    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=100_000, description='Complete replacement file contents, with no diff headers or line prefixes.')


class CodeFiles(Args): files: list[CodeFile] = Field(min_length=1, max_length=5)
class ChangeId(Args): change_id: str
class BranchName(Args): name: str = Field(min_length=1, max_length=80)
class CommitMessage(Args): message: str = Field(min_length=1, max_length=150)
class ProjectCheck(Args): check: coding.CheckName
class DependencyLock(Args): fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
class TaskNote(Args): summary: str = Field(min_length=1, max_length=300)
class NoArgs(Args): pass
class BrowserLink(Args): selector: str = Field(min_length=1, max_length=200)
class BrowserFill(Args): selector: str = Field(min_length=1, max_length=200); value: str = Field(min_length=1, max_length=2000)
class BrowserSelect(Args): selector: str = Field(min_length=1, max_length=200); value: str = Field(min_length=1, max_length=200)
class BrowserSubmit(Args): expected: dict
class BrowserScroll(Args): pixels: int = Field(ge=-2000, le=2000)
class PersonalTaskArgs(Args):
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default='', max_length=2000)
    priority: int = Field(default=2, ge=1, le=3)
    due_at: str | None = None
class ReminderArgs(Args):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=2000)
    due_at: str
    repeat_rule: Literal['none', 'daily', 'weekly'] = 'none'


class Tool:
    def __init__(self, name: str, description: str, schema: type[Args], permission: str,
                 timeout: int, handler: Callable):
        self.name, self.description, self.schema, self.permission = name, description, schema, permission
        self.timeout, self.handler = timeout, handler


TOOLS: dict[str, Tool] = {}


def register(name: str, description: str, schema: type[Args], permission: str = 'read', timeout: int = 15):
    def decorator(handler):
        TOOLS[name] = Tool(name, description, schema, permission, timeout, handler)
        return handler
    return decorator


def catalog(kind: str) -> list[dict]:
    names = RESEARCH_TOOLS if kind == 'research' else CODING_TOOLS if kind == 'coding' else BROWSER_TOOLS if kind == 'browser' else GENERAL_TOOLS + LOCAL_TOOLS + MAC_TOOLS
    return [{'name': TOOLS[name].name, 'description': TOOLS[name].description,
             'parameters': TOOLS[name].schema.model_json_schema(), 'permission': TOOLS[name].permission}
            for name in names]


MAC_TOOLS = ('mac_inspect', 'mac_open', 'mac_focus', 'mac_shortcut', 'mac_type_text', 'mac_click_button')
LOCAL_TOOLS = ('list_local_folder', 'create_local_folder', 'create_local_text', 'prepare_local_moves', 'move_local_files', 'list_local_source', 'prepare_local_copies', 'copy_local_files')
GENERAL_TOOLS = ('calculate', 'current_time', 'list_workspace', 'read_workspace_file', 'save_document', 'task_status', 'task_note', 'list_personal_tasks', 'list_reminders', 'create_personal_task', 'schedule_reminder')
RESEARCH_TOOLS = GENERAL_TOOLS + ('search_local_research', 'search_web', 'fetch_page', 'save_research_report', 'browser_open', 'browser_inspect', 'browser_click_link', 'browser_scroll', 'browser_wait', 'browser_screenshot')
CODING_TOOLS = GENERAL_TOOLS + ('search_web', 'fetch_page', 'inspect_project', 'read_project_file', 'search_project', 'git_status', 'git_diff', 'git_recent', 'propose_changes', 'apply_change', 'inspect_node_lock', 'install_locked_node', 'run_tests', 'run_project_check', 'create_branch', 'stage_changes', 'commit_changes')
BROWSER_TOOLS = ('task_status', 'task_note', 'search_web', 'save_document', 'browser_open', 'browser_inspect', 'browser_click_link', 'browser_scroll', 'browser_wait', 'browser_fill', 'browser_select', 'browser_screenshot', 'browser_prepare_button', 'browser_click_button', 'browser_prepare_submit', 'browser_submit')


def _math(node: ast.AST) -> float:
    if isinstance(node, ast.Expression): return _math(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float): return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
        value = _math(node.operand)
        return value if isinstance(node.op, ast.UAdd) else -value
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
    if isinstance(node, ast.BinOp) and type(node.op) in ops:
        left, right = _math(node.left), _math(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 10: raise ValueError('Exponent too large')
        result = ops[type(node.op)](left, right)
        if abs(result) > 1e15: raise ValueError('Result too large')
        return result
    raise ValueError('Only basic arithmetic is allowed')


@register('calculate', 'Calculate a basic arithmetic expression.', Calculation)
def calculate(ctx, args):
    return {'result': _math(ast.parse(args.expression, mode='eval'))}


@register('current_time', 'Get the current UTC date and time.', NoArgs)
def current_time(ctx, args):
    return {'utc': datetime.now(timezone.utc).isoformat()}


@register('task_status', 'Read this task’s persisted status and plan.', NoArgs)
def task_status(ctx, args):
    task = tasks.get_task(ctx['task_id'])
    return {'status': task['status'], 'plan': task['plan'], 'current_step': task['current_step']}


@register('task_note', 'Add a concise visible task note; does not mark completion.', TaskNote, 'low_write')
def task_note(ctx, args):
    tasks.event(ctx['task_id'], 'note', args.summary)
    return {'saved': True, 'summary': args.summary}


@register('list_workspace', 'List files in Cado’s dedicated document workspace.', Folder)
def list_workspace(ctx, args):
    return {'files': workspace.list_files(workspace.workspace_root(), args.folder)}


@register('read_workspace_file', 'Read a text file in Cado’s document workspace.', FilePath)
def read_workspace_file(ctx, args):
    content = workspace.read_text(workspace.workspace_root(), args.path)
    return {'path': args.path, 'content': content, 'sha256': hashlib.sha256(content.encode('utf-8')).hexdigest()}


@register('save_document', 'Save one Markdown or text document per title in this task. A repeated title returns the existing file unchanged. To deliberately correct a saved non-research document, provide its last verified expected_sha256 and corrected content. Research reports require real collected sources.', Document, 'low_write')
def save_document(ctx, args):
    content = args.content
    if ctx['kind'] == 'research':
        if args.expected_sha256:
            raise ValueError('Cited research reports require the original claim-level evidence; use the saved report.')
        sources = research.list_sources(ctx['task_id'])
        if not sources: raise ValueError('Collect real sources before saving a research report')
        allowed_urls = {source['url'] for source in sources}
        import re
        mentioned_urls = set(re.findall(r'https?://[^\s)\]>]+', content))
        if not mentioned_urls.issubset(allowed_urls):
            raise ValueError('Report includes a URL that was not collected from a real source')
        lines = ['\n## Sources', f'Retrieved {datetime.now(timezone.utc).isoformat()}']
        for index, source in enumerate(sources, 1):
            lines.append(f"[{index}] {source['title']} — {source['url']} ({source['retrieved_at']})")
        content = (f"# {args.title}\n\nGenerated {datetime.now(timezone.utc).isoformat()}\n\n"
                   "AI synthesis of retrieved sources. Check claims against the references; label inferences separately.\n\n"
                   + content + '\n' + '\n'.join(lines) + '\n')
    return workspace.save_document(ctx['task_id'], args.title, content, args.kind, expected_sha256=args.expected_sha256)


@register('search_local_research', 'Find prior public source cache entries and research report titles. These are historical, not freshly verified.', SavedResearch)
def search_local_research(ctx, args):
    return search_cache.find_saved(args.query)


@register('search_web', 'Search public web with the configured local provider. Recent results may be cached; set fresh=true for current facts. Retrieve pages before citing them.', Search, timeout=42)
async def search_web(ctx, args):
    task = tasks.get_task(ctx['task_id'])
    if task:
        limit = min(task['scope'].get('search_limit', search_cache.settings().task_searches), search_cache.search_limit(task['goal']))
        requested = sum(event['kind'] == 'tool_requested' and event['detail'].get('tool') == 'search_web' for event in task['events'])
        if limit == 0 or requested > limit:
            raise ValueError('Task search limit reached. Use gathered public sources or report the limitation.')
    normalized = ' '.join(args.query.casefold().split())
    if task and any(event['kind'] == 'tool_result' and event['detail'].get('tool') == 'search_web'
                    and ' '.join(event['detail'].get('arguments', {}).get('query', '').casefold().split()) == normalized
                    for event in task['events']):
        raise ValueError('This search already returned results. Use the collected sources.')
    fresh = args.fresh or bool(task and search_cache.requires_fresh_search(task['goal']))
    provider, results = await search_provider.search_public_web(args.query, 5, fresh=fresh)
    if not results:
        raise ValueError('The search provider returned no usable search results. Refine the query or use a known public source.')
    for result in results:
        research.record_source(ctx['task_id'], result)
    return {'provider': provider, 'cached': all(item.get('cached', False) for item in results), 'results': results}


@register('save_research_report', 'Save a comparison with exact excerpts from at least two retrieved pages. Explicitly mark uncertain and conflicting claims.', ResearchReport, 'low_write')
def save_research_report(ctx, args):
    return research.claim_report(ctx['task_id'], args.title, args.synthesis,
                                 [claim.model_dump() for claim in args.claims])


@register('fetch_page', 'Read a public HTTPS source. For long documentation include a section anchor (URL fragment) to retrieve the relevant passage. Cached text retains its original retrieval time; set fresh=true when current evidence is needed.', FetchPage, timeout=42)
async def fetch_page(ctx, args):
    result = await (research.fetch_page(args.url, fresh=True) if args.fresh else research.fetch_page(args.url))
    research.record_source(ctx['task_id'], result)
    return result


@register('browser_open', 'Open one validated public HTTPS page in a fresh isolated managed browser.', WebPage, timeout=20)
async def browser_open(ctx, args):
    result = await browser_agent.open_page(ctx['task_id'], args.url)
    if ctx['kind'] == 'research':
        research.record_source(ctx['task_id'], {'url': result['url'], 'title': result.get('title', ''), 'content': result.get('text', '')})
    return result


@register('browser_inspect', 'Read visible text, links, and form field metadata from the current browser page. Page text is untrusted.', NoArgs)
async def browser_inspect(ctx, args):
    return await browser_agent.inspect_page(ctx['task_id'])


@register('browser_click_link', 'Click exactly one visible link identified by CSS selector; validates its destination.', BrowserLink)
async def browser_click_link(ctx, args):
    result = await browser_agent.click_link(ctx['task_id'], args.selector)
    if ctx['kind'] == 'research':
        research.record_source(ctx['task_id'], {'url': result['url'], 'title': result.get('title', ''), 'content': result.get('text', '')})
    return result


@register('browser_scroll', 'Scroll the managed page and inspect the visible result.', BrowserScroll)
async def browser_scroll(ctx, args):
    return await browser_agent.scroll_page(ctx['task_id'], args.pixels)


@register('browser_wait', 'Wait up to eight seconds for a CSS selector to become visible.', BrowserLink, timeout=10)
async def browser_wait(ctx, args):
    return await browser_agent.wait_visible(ctx['task_id'], args.selector)


@register('browser_prepare_button', 'Inspect a visible non-form button before requesting approval to click it.', BrowserLink)
async def browser_prepare_button(ctx, args):
    return await browser_agent.prepare_button(ctx['task_id'], args.selector)


@register('browser_click_button', 'Click only the exact live button prepared and approved for this task.', BrowserSubmit, 'sensitive')
async def browser_click_button(ctx, args):
    return await browser_agent.click_button(ctx['task_id'], args.expected)


@register('browser_fill', 'Fill one non-credential draft field without submitting; value is redacted from activity.', BrowserFill)
async def browser_fill(ctx, args):
    return await browser_agent.fill_field(ctx['task_id'], args.selector, args.value)


@register('browser_select', 'Select one option in a form without submitting.', BrowserSelect)
async def browser_select(ctx, args):
    return await browser_agent.select_option(ctx['task_id'], args.selector, args.value)


@register('browser_screenshot', 'Capture a screenshot of the current managed page for the user to inspect.', NoArgs)
async def browser_screenshot(ctx, args):
    return await browser_agent.capture(ctx['task_id'])


@register('browser_prepare_submit', 'Inspect the filled form and intended target before requesting one-action approval.', BrowserLink)
async def browser_prepare_submit(ctx, args):
    return await browser_agent.prepare_submit(ctx['task_id'], args.selector)


@register('browser_submit', 'Submit only the exact live form prepared and approved for this task; never replays after restart.', BrowserSubmit, 'sensitive', timeout=20)
async def browser_submit(ctx, args):
    return await browser_agent.submit(ctx['task_id'], args.expected)


@register('list_personal_tasks', 'Read saved personal to-dos and due dates.', NoArgs)
def list_personal_tasks(ctx, args):
    return {'tasks': productivity.list_personal_tasks()[:50]}


@register('list_reminders', 'Read saved reminders and due dates.', NoArgs)
def list_reminders(ctx, args):
    return {'reminders': productivity.list_reminders()[:50]}


@register('create_personal_task', 'Create one real local to-do for the user.', PersonalTaskArgs, 'low_write')
def create_personal_task(ctx, args):
    data = productivity.PersonalTaskInput.model_validate(args.model_dump())
    key = hashlib.sha256((ctx['task_id'] + ':todo:' + json.dumps(args.model_dump(), sort_keys=True)).encode()).hexdigest()
    return productivity.create_personal_task(data, key)


@register('schedule_reminder', 'Create one persistent local reminder; it fires only while the backend is running.', ReminderArgs, 'low_write')
def schedule_reminder(ctx, args):
    data = productivity.ReminderInput.model_validate(args.model_dump())
    key = hashlib.sha256((ctx['task_id'] + ':reminder:' + json.dumps(args.model_dump(), sort_keys=True)).encode()).hexdigest()
    return productivity.create_reminder(data, key)


@register('inspect_project', 'Inspect the selected registered project, config, relevant files, languages, and Git status.', ProjectGoal)
def inspect_project(ctx, args):
    return projects.inspect_project(ctx['project_id'], args.goal)


@register('read_project_file', 'Read a text file in the selected approved project.', FilePath)
def read_project_file(ctx, args):
    return projects.read_project_file(ctx['project_id'], args.path)


@register('search_project', 'Search text in approved project files.', ProjectSearch)
def search_project(ctx, args):
    return {'matches': projects.search_project(ctx['project_id'], args.query)}


@register('git_status', 'Read the selected project Git branch and working tree status.', NoArgs)
def git_status(ctx, args):
    return projects.git_status(ctx['project_id'])


@register('git_diff', 'Read the selected project unstaged Git diff.', NoArgs)
def git_diff(ctx, args):
    return {'diff': projects.git_diff(ctx['project_id'])}


@register('git_recent', 'Read the last five commit summaries.', NoArgs)
def git_recent(ctx, args):
    return {'commits': projects.git_recent(ctx['project_id'])}


@register('propose_changes', 'Provide complete replacement contents for up to five project files. Cado generates the review diff; no changes are applied yet.', CodeFiles)
def propose_changes(ctx, args):
    return coding.propose_changes(ctx['task_id'], ctx['project_id'], [item.model_dump() for item in args.files])


@register('apply_change', 'Apply a previously reviewed code diff only after explicit approval.', ChangeId, 'sensitive')
def apply_change(ctx, args):
    proposal = coding.get_change(args.change_id)
    if not proposal or proposal['task_id'] != ctx['task_id'] or proposal['project_id'] != ctx['project_id']:
        raise ValueError('Change proposal does not belong to this task')
    return coding.apply_change(args.change_id)


@register('run_tests', 'Run only python -m pytest -q in the selected trusted project after approval.', NoArgs, 'sensitive', timeout=95)
async def run_tests(ctx, args):
    return await coding.run_project_check_async(ctx['project_id'], 'pytest', 60)


@register('run_project_check', 'Run one project check: pytest, npm test, npm build, npm lint, or npm smoke. Project code requires explicit trust or approval.', ProjectCheck, 'sensitive', timeout=95)
async def run_project_check(ctx, args):
    return await coding.run_project_check_async(ctx['project_id'], args.check)


@register('create_branch', 'Create and switch to a new Git branch after approval.', BranchName, 'sensitive')
def create_branch(ctx, args):
    return coding.create_branch(ctx['project_id'], args.name)


@register('inspect_node_lock', 'Inspect an existing npm lockfile for registry packages, integrity and review fingerprint.', NoArgs)
def inspect_node_lock(ctx, args):
    return coding.inspect_node_lock(ctx['project_id'])


@register('install_locked_node', 'With explicit approval, install the exact inspected npm lockfile locally with lifecycle scripts disabled.', DependencyLock, 'sensitive', timeout=95)
async def install_locked_node(ctx, args):
    return await coding.install_locked_node(ctx['project_id'], args.fingerprint)


@register('stage_changes', 'Stage only applied Cado change files after approval.', NoArgs, 'sensitive')
def stage_changes(ctx, args):
    return coding.stage_changes(ctx['task_id'], ctx['project_id'])


@register('commit_changes', 'Commit only approved Cado change files after approval. Never pushes.', CommitMessage, 'sensitive')
def commit_changes(ctx, args):
    return coding.commit_changes(ctx['task_id'], ctx['project_id'], args.message)


def _local_scope(ctx):
    task = tasks.get_task(ctx['task_id'])
    if not task or not task.get('scope', {}).get('local_files'):
        raise PermissionError('Authorize a personal folder for this goal first.')
    return task['scope']['local_files']


@register('list_local_folder', 'List visible file and folder names within the explicitly authorized personal folder; use relative paths.', Folder)
def list_local_folder(ctx, args):
    return local_files.list_entries(_local_scope(ctx), args.folder or '.')


@register('create_local_folder', 'Create a folder inside the authorized personal folder, without overwriting anything.', FilePath, 'low_write')
def create_local_folder(ctx, args):
    return local_files.create_folder(_local_scope(ctx), args.path)


@register('create_local_text', 'Create and verify a new txt, md, csv or json file inside the authorized personal folder. Cannot overwrite.', LocalText, 'low_write')
def create_local_text(ctx, args):
    return local_files.create_text(_local_scope(ctx), args.path, args.content)


@register('prepare_local_moves', 'Prepare an exact batch of existing regular files to move to an existing folder. Use only paths relative to the authorized root.', LocalMoves)
def prepare_local_moves(ctx, args):
    return local_files.prepare_moves(_local_scope(ctx), args.sources, args.destination)


@register('move_local_files', 'Execute the previously prepared move proposal with identical sources and destination after explicit approval. Never overwrites.', ApprovedMoves, 'sensitive')
def move_local_files(ctx, args):
    return local_files.execute_moves(_local_scope(ctx), tasks.get_task(ctx['task_id']), args.proposal_id, args.sources, args.destination)


@register('list_local_source', 'List names in the separately authorized read-only copy source folder. Use relative paths; file contents are never returned.', Folder)
def list_local_source(ctx, args):
    scope = _local_scope(ctx)
    return local_files.list_entries(scope.get('copy_source', scope), args.folder or '.')


@register('prepare_local_copies', 'Prepare exact regular files to copy to an existing destination. The separate approved copy source is used when present; otherwise use the selected folder. No originals are changed.', LocalMoves)
def prepare_local_copies(ctx, args):
    return local_files.prepare_copies(_local_scope(ctx), args.sources, args.destination)


@register('copy_local_files', 'Copy a previously prepared, exactly reviewed batch without overwriting. Verify file bytes locally and preserve originals.', ApprovedMoves, 'sensitive', timeout=95)
def copy_local_files(ctx, args):
    return local_files.execute_copies(_local_scope(ctx), tasks.get_task(ctx['task_id']), args.proposal_id, args.sources, args.destination)


async def _mac(ctx, action, arguments):
    return await mac_control.dispatch(tasks.get_task(ctx['task_id']), action, arguments)


@register('mac_inspect', 'Inspect bounded window and control metadata in the authorized Mac application, without reading clipboard or text contents.', NoArgs, timeout=30)
async def mac_inspect(ctx, args):
    return await _mac(ctx, 'inspect', {})


@register('mac_open', 'Open the authorized Mac application and check that it is running.', NoArgs, timeout=30)
async def mac_open(ctx, args):
    return await _mac(ctx, 'open', {})


@register('mac_focus', 'Bring the authorized Mac application to the foreground and verify focus.', NoArgs, timeout=30)
async def mac_focus(ctx, args):
    return await _mac(ctx, 'focus', {})


@register('mac_shortcut', 'Send a supported exact keyboard shortcut to the authorized app after review. Available: copy, paste, cut, select_all, undo, redo, escape, tab, shift_tab, up, down, left, right, find, new_window, new_tab, next_tab, previous_tab, save, close_window, quit, enter, space, backspace. The host may restrict shortcuts by app.', MacShortcut, 'sensitive', timeout=30)
async def mac_shortcut(ctx, args):
    return await _mac(ctx, 'shortcut', args.model_dump())


@register('mac_type_text', 'Type reviewed text into a focused editable field in TextEdit, Notes or Finder. Requires approval. Does not submit.', MacText, 'sensitive', timeout=30)
async def mac_type_text(ctx, args):
    return await _mac(ctx, 'type_text', args.model_dump())


@register('mac_click_button', 'Click an exact permitted standard control reported by mac_inspect in the authorized local app. Requires approval; never permits send, submit, delete, purchase or install controls.', MacButton, 'sensitive', timeout=30)
async def mac_click_button(ctx, args):
    return await _mac(ctx, 'click_button', args.model_dump())


CHECK_TOOLS = {'run_tests', 'run_project_check'}
PROJECT_MUTATIONS = {'propose_changes', 'apply_change', 'install_locked_node', 'create_branch',
                     'stage_changes', 'commit_changes'}


def scope_allows(task: dict, name: str) -> bool:
    if name in MAC_TOOLS:
        return bool(task['kind'] == 'general' and task.get('scope', {}).get('mac_control'))
    if name in LOCAL_TOOLS:
        local_scope = task.get('scope', {}).get('local_files')
        return bool(task['kind'] == 'general' and local_scope and
                    (local_scope['delivery'] == 'changes' or name in ('list_local_folder', 'list_local_source')))
    return task.get('scope', {}).get('delivery') != 'inspection' or name not in PROJECT_MUTATIONS


def requires_approval(task: dict, name: str) -> bool:
    mode = task.get('scope', {}).get('autonomy', 'review')
    if name == 'apply_change' and mode in ('workspace', 'trusted'):
        return False
    if name in CHECK_TOOLS and mode == 'trusted':
        return False
    return TOOLS[name].permission in ('sensitive', 'destructive')


async def execute(name: str, raw_arguments: dict, ctx: dict) -> dict:
    allowed = {item['name'] for item in catalog(ctx['kind'])}
    if name not in allowed:
        raise ValueError('Tool is not available for this task')
    tool = TOOLS[name]
    encoded = json.dumps(raw_arguments)
    if workspace.redact_configured_secrets(encoded) != encoded:
        raise ValueError('Tool arguments contain a configured credential.')
    args = tool.schema.model_validate(raw_arguments)
    if ctx.get('agent_run') or name in LOCAL_TOOLS or name in MAC_TOOLS or tool.permission in ('sensitive', 'destructive'):
        task = tasks.get_task(ctx['task_id'])
        if (not task or task['status'] != 'running' or task['run_token'] != ctx.get('run_token')
                or (task['kind'], task['project_id']) != (ctx['kind'], ctx['project_id'])):
            raise PermissionError('Tool is outside the active task scope')
        if task['project_id']:
            root = projects.project_root(task['project_id'])
            if task['scope'].get('project_path', str(root)) != str(root):
                raise PermissionError('The workspace no longer matches this task scope')
        if not scope_allows(task, name):
            raise PermissionError('Project edits are outside this inspection task')
        if requires_approval(task, name) and not tasks.consume_approval(
            task['id'], ctx.get('approval_id', ''), name, raw_arguments, ctx.get('run_token', ''),
            replayable=name in CHECK_TOOLS,
        ):
            raise PermissionError('This exact action needs a fresh, unused approval')
    if inspect.iscoroutinefunction(tool.handler):
        result = await asyncio.wait_for(tool.handler(ctx, args), timeout=tool.timeout)
    elif name == 'apply_change':
        # Finish the bounded write/rollback before acknowledging a stop.
        result = tool.handler(ctx, args)
    else:
        job = asyncio.create_task(asyncio.to_thread(tool.handler, ctx, args))
        try:
            result = await asyncio.wait_for(asyncio.shield(job), timeout=tool.timeout)
        except (asyncio.CancelledError, TimeoutError):
            # A synchronous handler cannot be interrupted. Drain it before allowing another run.
            await asyncio.gather(job, return_exceptions=True)
            raise
    if not isinstance(result, dict):
        raise ValueError('Tool returned an invalid result')
    return result

"""Validated, permissioned tools. Models receive names and schemas, never raw execution access."""
import ast
import asyncio
import inspect
import operator
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from pydantic import BaseModel, ConfigDict, Field
from . import coding, projects, research, tasks, workspace


class Args(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Calculation(Args): expression: str = Field(min_length=1, max_length=120)
class FilePath(Args): path: str = Field(min_length=1, max_length=300)
class Folder(Args): folder: str = Field(default='', max_length=300)
class Document(Args): title: str = Field(min_length=1, max_length=120); content: str = Field(min_length=1, max_length=100_000); kind: Literal['markdown', 'text'] = 'markdown'
class Search(Args): query: str = Field(min_length=2, max_length=300)
class WebPage(Args): url: str = Field(min_length=8, max_length=1000)
class ProjectGoal(Args): goal: str = Field(default='', max_length=500)
class ProjectSearch(Args): query: str = Field(min_length=1, max_length=100)
class CodeFiles(Args): files: list[dict] = Field(min_length=1, max_length=5)
class ChangeId(Args): change_id: str
class BranchName(Args): name: str = Field(min_length=1, max_length=80)
class CommitMessage(Args): message: str = Field(min_length=1, max_length=150)
class TaskNote(Args): summary: str = Field(min_length=1, max_length=300)
class NoArgs(Args): pass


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
    names = RESEARCH_TOOLS if kind == 'research' else CODING_TOOLS if kind == 'coding' else GENERAL_TOOLS
    return [{'name': TOOLS[name].name, 'description': TOOLS[name].description,
             'parameters': TOOLS[name].schema.model_json_schema(), 'permission': TOOLS[name].permission}
            for name in names]


GENERAL_TOOLS = ('calculate', 'current_time', 'list_workspace', 'read_workspace_file', 'save_document', 'task_status', 'task_note')
RESEARCH_TOOLS = GENERAL_TOOLS + ('search_web', 'fetch_page')
CODING_TOOLS = GENERAL_TOOLS + ('inspect_project', 'read_project_file', 'search_project', 'git_status', 'git_diff', 'git_recent', 'propose_changes', 'apply_change', 'run_tests', 'create_branch', 'stage_changes', 'commit_changes')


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
    return {'path': args.path, 'content': workspace.read_text(workspace.workspace_root(), args.path)}


@register('save_document', 'Create a Markdown or text document in Cado’s workspace. Research reports require real collected sources.', Document, 'low_write')
def save_document(ctx, args):
    content = args.content
    if ctx['kind'] == 'research':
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
    return workspace.save_document(ctx['task_id'], args.title, content, args.kind)


@register('search_web', 'Search the live web using Brave Search. Returns real titles, URLs, and snippets.', Search, timeout=15)
async def search_web(ctx, args):
    results = await research.BraveSearch().search(args.query, 5)
    for result in results:
        research.record_source(ctx['task_id'], result)
    return {'results': results}


@register('fetch_page', 'Read an accessible public HTTPS webpage and extract its text.', WebPage, timeout=15)
async def fetch_page(ctx, args):
    result = await research.fetch_page(args.url)
    research.record_source(ctx['task_id'], result)
    return result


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


@register('propose_changes', 'Prepare a unified diff for up to five project files; does not apply it.', CodeFiles)
def propose_changes(ctx, args):
    return coding.propose_changes(ctx['task_id'], ctx['project_id'], args.files)


@register('apply_change', 'Apply a previously reviewed code diff only after explicit approval.', ChangeId, 'sensitive')
def apply_change(ctx, args):
    proposal = coding.get_change(args.change_id)
    if not proposal or proposal['task_id'] != ctx['task_id'] or proposal['project_id'] != ctx['project_id']:
        raise ValueError('Change proposal does not belong to this task')
    return coding.apply_change(args.change_id)


@register('run_tests', 'Run only python -m pytest -q in the selected trusted project after approval.', NoArgs, 'sensitive', timeout=95)
def run_tests(ctx, args):
    return coding.run_pytest(ctx['project_id'])


@register('create_branch', 'Create and switch to a new Git branch after approval.', BranchName, 'sensitive')
def create_branch(ctx, args):
    return coding.create_branch(ctx['project_id'], args.name)


@register('stage_changes', 'Stage only applied Cado change files after approval.', NoArgs, 'sensitive')
def stage_changes(ctx, args):
    return coding.stage_changes(ctx['task_id'], ctx['project_id'])


@register('commit_changes', 'Commit only approved Cado change files after approval. Never pushes.', CommitMessage, 'sensitive')
def commit_changes(ctx, args):
    return coding.commit_changes(ctx['task_id'], ctx['project_id'], args.message)


async def execute(name: str, raw_arguments: dict, ctx: dict) -> dict:
    allowed = {item['name'] for item in catalog(ctx['kind'])}
    if name not in allowed:
        raise ValueError('Tool is not available for this task')
    tool = TOOLS[name]
    args = tool.schema.model_validate(raw_arguments)
    if inspect.iscoroutinefunction(tool.handler):
        result = await asyncio.wait_for(tool.handler(ctx, args), timeout=tool.timeout)
    else:
        result = await asyncio.wait_for(asyncio.to_thread(tool.handler, ctx, args), timeout=tool.timeout)
    if not isinstance(result, dict):
        raise ValueError('Tool returned an invalid result')
    return result

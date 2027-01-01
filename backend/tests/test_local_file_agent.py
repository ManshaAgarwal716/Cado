import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import agent_engine, agent_provider, local_files, tasks
from app.main import app
from app.tool_registry import execute


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / 'Desktop'
    root.mkdir()
    monkeypatch.setattr(local_files, 'folder_root', lambda _: root)
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as client:
        yield client, root


def claim_run(task_id):
    claimed = tasks.claim_next()
    assert claimed[0] == task_id
    asyncio.run(agent_engine.run_task(claimed[0], claimed[2], claimed[1]))


def step(tool, **arguments):
    return {'action': 'tool', 'tool': tool, 'arguments': arguments, 'summary': tool}


def test_generic_goal_executes_prepared_batch_with_approval(local, monkeypatch):
    client, root = local
    (root / 'invoice.txt').write_text('fixture')
    (root / 'notes.md').write_text('notes')
    (root / '.env').write_text('hidden')
    (root / 'escape').symlink_to(root.parent)
    task = client.post('/tasks', json={'goal': 'Organize my Desktop invoices and notes into Admin',
                                      'local_location': 'desktop'}).json()
    async def plan(_):
        return ['Inspect', 'Create folder', 'Prepare move', 'Execute and verify']
    async def decide(current):
        results = [e['detail'] for e in current['events'] if e['kind'] == 'tool_result']
        tools = [e['tool'] for e in results]
        if not tools:
            return step('list_local_folder', folder='.')
        if 'create_local_folder' not in tools:
            assert '.env' not in str(results) and 'escape' not in str(results)
            return step('create_local_folder', path='Admin')
        if 'prepare_local_moves' not in tools:
            return step('prepare_local_moves', sources=['invoice.txt', 'notes.md'], destination='Admin')
        if 'move_local_files' not in tools:
            proposal = results[-1]['result']
            return step('move_local_files', proposal_id=proposal['proposal_id'], sources=proposal['sources'], destination=proposal['destination'])
        assert current['can_finish']
        return {'action': 'final', 'summary': 'Moved two files and verified destination.'}
    monkeypatch.setattr(agent_provider, 'make_plan', plan)
    monkeypatch.setattr(agent_provider, 'next_action', decide)
    claim_run(task['id'])
    detail = client.get('/tasks/' + task['id']).json()
    assert detail['status'] == 'awaiting_approval'
    assert (root / 'invoice.txt').exists()
    assert detail['approvals'][0]['arguments']['sources'] == ['invoice.txt', 'notes.md']
    approval = detail['approvals'][0]['id']
    assert client.post('/approvals/' + approval + '/decision', json={'approve': True}).status_code == 200
    claim_run(task['id'])
    evidence = client.get('/tasks/' + task['id'] + '/evidence').json()
    assert evidence['verification']['passed'] and len(evidence['file_moves']) == 2
    assert (root / 'Admin' / 'invoice.txt').read_text() == 'fixture'
    assert (root / 'Admin' / 'notes.md').read_text() == 'notes'
    assert not (root / 'invoice.txt').exists()


def test_unscoped_or_inspection_task_cannot_write(local):
    client, root = local
    for payload in ({}, {'local_location':'desktop', 'local_delivery':'inspection'}):
        task = client.post('/tasks', json={'goal':'Create a new folder', **payload}).json()
        _, token, _ = tasks.claim_next()
        tasks.set_status(task['id'], 'running')
        with pytest.raises(PermissionError):
            asyncio.run(execute('create_local_folder', {'path':'unsafe'}, {'task_id':task['id'], 'kind':'general', 'project_id':None, 'run_token':token}))
        tasks.set_status(task['id'], 'cancelled')
    assert not (root / 'unsafe').exists()


def test_safe_folder_and_new_text_operations(local):
    _, root = local
    scope = local_files.authorize('desktop', 'changes')
    assert local_files.create_folder(scope, 'Planning')['verified']
    assert local_files.create_text(scope, 'Planning/week.md', '# Plan')['verified']
    assert (root / 'Planning' / 'week.md').read_text() == '# Plan'
    with pytest.raises(FileExistsError):
        local_files.create_text(scope, 'Planning/week.md', 'overwrite')
    with pytest.raises(ValueError):
        local_files.create_folder(scope, '../outside')
    (root / 'external').symlink_to(root.parent)
    with pytest.raises(OSError):
        local_files.create_text(scope, 'external/bad.txt', 'unsafe')
    assert (root / 'Planning' / 'week.md').read_text() == '# Plan'


def test_copy_from_separately_authorized_source_preserves_original(local, monkeypatch):
    client, desktop = local
    pictures = desktop.parent / 'Pictures'
    library = pictures / 'Photo Booth Library' / 'Pictures'
    library.mkdir(parents=True)
    original = library / 'Photo on 2026-12-27.jpg'
    original.write_bytes(b'controlled fixture image bytes')
    monkeypatch.setattr(local_files, 'folder_root', lambda location: pictures if location == 'pictures' else desktop)
    task = client.post('/tasks', json={'goal':'Copy my Photo Booth photos into Desktop/Archive',
        'local_location':'desktop','local_source':'pictures'}).json()
    scope = task['scope']['local_files']
    assert scope['copy_source']['delivery'] == 'inspection'
    local_files.create_folder(scope,'Archive')
    relative = 'Photo Booth Library/Pictures/' + original.name
    proposal = local_files.prepare_copies(scope,[relative],'Archive')
    tasks.event(task['id'],'tool_result','Prepared copy',{'tool':'prepare_local_copies','result':proposal})
    result = local_files.execute_copies(scope,tasks.get_task(task['id']),proposal['proposal_id'],[relative],'Archive')
    assert result['verified']
    copied = desktop / 'Archive' / original.name
    assert copied.read_bytes() == original.read_bytes()
    assert copied.stat().st_ino != original.stat().st_ino
    with pytest.raises(ValueError):
        local_files.prepare_copies(scope,[relative],'Archive')
    assert original.exists()

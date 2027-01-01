import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from app import agent_engine, file_organizer, tasks
from app.main import app


@pytest.fixture
def local(tmp_path, monkeypatch):
    desktop = tmp_path / 'Desktop'
    desktop.mkdir()
    monkeypatch.setattr(file_organizer, 'desktop', lambda: desktop)
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'cado.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.delenv('CADO_LOCAL_TOKEN', raising=False)
    with TestClient(app) as client:
        yield client, desktop


def inspect(client, destination='ss'):
    response = client.post('/organizer/screenshots/preview', json={'destination': destination})
    assert response.status_code == 200, response.text
    return response.json()


def queue(client, preview):
    result = client.post('/organizer/screenshots/tasks', json={'preview_id': preview['preview_id']})
    assert result.status_code == 201, result.text
    return result.json()


def run(task):
    claimed = tasks.claim_next()
    assert claimed[0] == task['id']
    asyncio.run(agent_engine.run_task(*[claimed[0], claimed[2], claimed[1]]))


def test_reviewed_screenshots_move_and_verify_without_model(local, monkeypatch):
    client, desktop = local
    (desktop / 'Screenshot A.png').write_bytes(b'a')
    (desktop / 'Screen Shot B.png').write_bytes(b'b')
    (desktop / 'photo.png').write_bytes(b'photo')
    (desktop / 'Screenshot unsafe.png').symlink_to(desktop / 'photo.png')
    (desktop / 'ss').mkdir()
    (desktop / 'ss' / 'Screenshot A.png').write_bytes(b'existing')
    async def forbidden(*args):
        pytest.fail('The reviewed file action must not call the model')
    monkeypatch.setattr(agent_engine.agent_provider, 'make_plan', forbidden)
    manifest = inspect(client)
    assert len(manifest['files']) == 2
    assert (desktop / 'Screenshot A.png').exists()
    task = queue(client, manifest)
    assert queue(client, manifest)['id'] == task['id']
    run(task)
    assert (desktop / 'ss' / 'Screenshot A.png').read_bytes() == b'existing'
    assert (desktop / 'ss' / 'Screenshot A (2).png').read_bytes() == b'a'
    assert (desktop / 'ss' / 'Screen Shot B.png').read_bytes() == b'b'
    assert not (desktop / 'Screenshot A.png').exists()
    assert (desktop / 'photo.png').exists() and (desktop / 'Screenshot unsafe.png').is_symlink()
    evidence = client.get(f"/tasks/{task['id']}/evidence").json()
    assert evidence['verification']['passed'] and len(evidence['file_moves']) == 2


def test_changed_source_and_collision_preserve_files(local):
    client, desktop = local
    (desktop / 'ss').mkdir()
    a = desktop / 'Screenshot A.png'
    b = desktop / 'Screenshot B.png'
    a.write_bytes(b'a')
    b.write_bytes(b'b')
    manifest = inspect(client)
    a.write_bytes(b'changed')
    (desktop / 'ss' / b.name).write_bytes(b'new conflict')
    task = queue(client, manifest)
    run(task)
    assert a.read_bytes() == b'changed' and b.read_bytes() == b'b'
    assert (desktop / 'ss' / b.name).read_bytes() == b'new conflict'
    evidence = client.get(f"/tasks/{task['id']}/evidence").json()
    assert not evidence['verification']['passed']


def test_resume_after_interrupted_link(local):
    client, desktop = local
    source = desktop / 'Screenshot A.png'
    source.write_bytes(b'a')
    dest = desktop / 'ss'
    dest.mkdir()
    manifest = inspect(client)
    task = queue(client, manifest)
    os.link(source, dest / source.name)
    run(task)
    assert not source.exists()
    assert (dest / source.name).read_bytes() == b'a'
    assert client.get(f"/tasks/{task['id']}/evidence").json()['verification']['passed']


def test_reject_invalid_destinations_and_unreviewed_tasks(local):
    client, desktop = local
    (desktop / 'Screenshot A.png').write_bytes(b'a')
    (desktop / 'symlink').symlink_to(desktop)
    for name in ('../other', 'symlink', '.hidden', 'folder/nested'):
        assert client.post('/organizer/screenshots/preview', json={'destination': name}).status_code == 422
    assert client.post('/organizer/screenshots/tasks', json={'preview_id': '0' * 36}).status_code == 409
    assert (desktop / 'Screenshot A.png').exists()


def test_destination_swap_after_review_is_blocked(local):
    client, desktop = local
    (desktop / 'Screenshot A.png').write_bytes(b'a')
    (desktop / 'ss').mkdir()
    manifest = inspect(client)
    (desktop / 'ss').rename(desktop / 'original')
    (desktop / 'ss').mkdir()
    task = queue(client, manifest)
    run(task)
    assert (desktop / 'Screenshot A.png').exists()
    assert not client.get(f"/tasks/{task['id']}/evidence").json()['verification']['passed']

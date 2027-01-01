import asyncio

import pytest
from fastapi.testclient import TestClient

from app import agent_engine, agent_provider, mac_control, tasks
from app.main import app
from app.tool_registry import execute

TOKEN = 'native-test-token-not-real'

@pytest.fixture
def native(tmp_path, monkeypatch):
    monkeypatch.setenv('CADO_DB_PATH', str(tmp_path / 'mac.db'))
    monkeypatch.setenv('CADO_WORKSPACE', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CADO_DISABLE_WORKER', '1')
    monkeypatch.setenv('CADO_DESKTOP_MODE', '1')
    monkeypatch.setenv('CADO_LOCAL_TOKEN', TOKEN)
    monkeypatch.setattr(mac_control, '_last_seen', 0.0)
    monkeypatch.setattr(mac_control, '_native_status', {})
    monkeypatch.setattr(mac_control, '_requests', {})
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Cado-Token': TOKEN}) as client:
        yield client


def heartbeat(client, trusted=True):
    response = client.post('/mac/bridge/poll', json={'accessibility':trusted,'frontmost':'textedit','last_app':'textedit'})
    assert response.status_code == 200, response.text
    return response.json()['request']


def test_native_authentication_and_capability(native):
    client = native
    assert client.get('/mac/status').json()['available'] is False
    assert heartbeat(client) is None
    assert client.get('/mac/status').json()['accessibility']
    client.cookies.set('cado_session', TOKEN)
    denied = client.post('/mac/bridge/poll', headers={'X-Cado-Token':''}, json={'accessibility':True})
    assert denied.status_code == 403


def test_exact_command_queued_dispatched_once_and_verified(native, monkeypatch):
    client = native
    heartbeat(client)
    async def forbidden(*args):
        pytest.fail('Exact keyboard commands should run without the model')
    monkeypatch.setattr(agent_provider, 'make_plan', forbidden)
    payload = {'app':'textedit','action':'shortcut','arguments':{'shortcut':'copy'},'request_id':'fixture-copy-123'}
    response = client.post('/mac/commands', json=payload)
    assert response.status_code == 201, response.text
    task = response.json()
    assert client.post('/mac/commands', json=payload).json()['id'] == task['id']
    claim = tasks.claim_next()
    async def complete():
        worker = asyncio.create_task(agent_engine.run_task(claim[0], claim[2], claim[1]))
        await asyncio.sleep(.15)
        request = heartbeat(client)
        assert request['app'] == 'textedit' and request['arguments'] == {'shortcut':'copy'}
        assert heartbeat(client) is None
        result = {'ok':True,'verified':True,'dispatched':True,'message':'Clipboard change observed.','observation':{'clipboard_changed':True}}
        assert client.post('/mac/bridge/complete/'+request['id'], json=result).status_code == 200
        assert client.post('/mac/bridge/complete/'+request['id'], json=result).status_code == 409
        await worker
    asyncio.run(complete())
    evidence = client.get('/tasks/'+task['id']+'/evidence').json()
    assert evidence['verification']['passed']
    assert len([event for event in tasks.get_task(task['id'])['events'] if event['kind']=='mac_dispatched']) == 1


def test_unknown_scope_and_unsafe_shortcuts_blocked(native):
    client = native
    heartbeat(client, False)
    payload = {'app':'textedit','action':'shortcut','arguments':{'shortcut':'paste'},'request_id':'fixture-permission'}
    assert client.post('/mac/commands', json=payload).status_code == 422
    heartbeat(client)
    for app, shortcut in [('terminal','paste'),('vscode','enter'),('safari','paste'),('finder','shell'),('unknown','copy')]:
        response = client.post('/mac/commands', json={**payload,'app':app,'arguments':{'shortcut':shortcut}})
        assert response.status_code == 422
    assert client.get('/tasks').json() == []


def test_permission_diagnostics_distinguish_open_and_keyboard(native):
    client = native
    identity = {'pid':123,'bundle_id':'app.cado.desktop','bundle_path':'/tmp/Cado.app',
                'signature':'certificate','designated_requirement':'identifier "app.cado.desktop"'}
    client.post('/mac/bridge/poll', json={'accessibility':False,'event_posting':False,'identity':identity}).raise_for_status()
    status = client.get('/mac/status').json()
    assert status['identity'] == identity and status['event_posting'] is False
    response = client.post('/mac/commands',json={'app':'textedit','action':'open','request_id':'fixture-open-without-ax'})
    assert response.status_code == 201
    shortcut = {'app':'textedit','action':'shortcut','arguments':{'shortcut':'copy'},'request_id':'fixture-event-permission'}
    assert client.post('/mac/commands',json=shortcut).status_code == 422
    client.post('/mac/bridge/poll', json={'accessibility':True,'event_posting':False,'identity':identity}).raise_for_status()
    denied = client.post('/mac/commands',json=shortcut)
    assert denied.status_code == 422 and 'post keyboard events' in denied.json()['detail']
    client.post('/mac/bridge/poll',json={'accessibility':True,'event_posting':True,'identity':identity}).raise_for_status()
    assert client.post('/mac/commands',json=shortcut).status_code == 201


def test_dispatched_but_unverified_is_partial(native):
    client = native
    heartbeat(client)
    task = client.post('/mac/commands',json={'app':'finder','action':'shortcut','arguments':{'shortcut':'escape'},'request_id':'fixture-escape'}).json()
    claim=tasks.claim_next()
    async def complete():
        worker=asyncio.create_task(agent_engine.run_task(claim[0],claim[2],claim[1]))
        await asyncio.sleep(.15)
        request=heartbeat(client)
        client.post('/mac/bridge/complete/'+request['id'],json={'ok':True,'verified':False,'dispatched':True,'message':'Keyboard event delivered.'}).raise_for_status()
        await worker
    asyncio.run(complete())
    packet=client.get('/tasks/'+task['id']+'/evidence').json()
    assert packet['outcome']=='partial' and not packet['verification']['passed']


def test_model_cannot_access_mac_without_scope(native):
    client=native
    heartbeat(client)
    task=client.post('/tasks',json={'goal':'Click something'}).json()
    _, token, _=tasks.claim_next();tasks.set_status(task['id'],'running')
    with pytest.raises(PermissionError):
        asyncio.run(execute('mac_open',{}, {'task_id':task['id'],'run_token':token,'kind':'general','project_id':None,'agent_run':True}))
    assert heartbeat(client) is None

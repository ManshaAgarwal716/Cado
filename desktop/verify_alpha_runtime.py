#!/usr/bin/env python3
"""Exercise the downloaded backend runtime in an isolated data and project directory.

Use --live only when a real, authorized Groq key is configured in this checkout.
No native permission grants, repository publishing, or system setup are performed.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT / 'desktop/release/Cado-0.10.0-alpha.1-macos-arm64.zip'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--archive', type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='cado-alpha-runtime-', dir='/private/tmp'))
    report = {'isolated_runtime': True, 'same_mac_only': True, 'live_requested': args.live, 'checks': {}}
    process = None
    key = None
    log = None
    try:
        subprocess.run(['/usr/bin/ditto', '-x', '-k', str(args.archive.resolve()), str(root)], check=True)
        app = next(root.glob('*/Cado.app'))
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        report['checks']['signature'] = True
        runtime = app / 'Contents/Resources/runtime/bin/python3.13'
        backend = app / 'Contents/Resources/app/backend'
        data = root / 'data'; data.mkdir(mode=0o700)
        project = root / 'fixture'; (project / 'tests').mkdir(parents=True)
        (project / 'total.py').write_text('def subtotal(prices):\n    return sum(prices) + 1\n')
        acceptance = 'from total import subtotal\ndef test_demo():\n    assert subtotal([9, 20]) == 29\n'
        (project / 'tests/test_total.py').write_text(acceptance)
        # The project manager preserves pre-existing non-Git files. Give this
        # disposable fixture a clean baseline, never commit the Cado repo.
        for command in (['init'], ['add','.'], ['-c','user.name=Cado fixture','-c','user.email=cado@example.test','commit','-m','Controlled baseline']):
            subprocess.run(['git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false', *command], cwd=project,
                           env={'PATH':'/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin','HOME':str(root),'GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1'},
                           check=True, capture_output=True)
        token = secrets.token_urlsafe(32)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        env = {'HOME': str(root), 'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin', 'CADO_DISTRIBUTION':'1',
               'CADO_LOCAL_TOKEN':token, 'CADO_DB_PATH':str(data/'cado.db'), 'CADO_WORKSPACE':str(data/'workspace'),
               'CADO_PROJECTS_ROOT':str(root), 'PYTHONNOUSERSITE':'1', 'PYTHONDONTWRITEBYTECODE':'1'}
        log = (data/'test-backend.log').open('w')
        process = subprocess.Popen([str(runtime), '-B', '-m', 'uvicorn', 'app.main:app', '--host','127.0.0.1','--port',str(port), '--no-access-log'],
                                   cwd=backend, env=env, stdout=log, stderr=log)
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', headers={'X-Cado-Token':token}, timeout=45, trust_env=False) as client:
            for _ in range(60):
                try:
                    if client.get('/api/health', timeout=1).status_code == 200: break
                except httpx.RequestError: pass
                if process.poll() is not None: raise RuntimeError('Packaged backend exited early')
                time.sleep(.5)
            else: raise RuntimeError('Packaged backend health timed out')
            report['checks']['startup'] = True
            with httpx.Client(trust_env=False) as unauthenticated:
                assert unauthenticated.get(f'http://127.0.0.1:{port}/api/health').status_code == 401
            report['checks']['loopback_authentication'] = True
            assert client.get('/api/profile').json()['onboarded'] is False
            report['checks']['fresh_profile'] = True
            assert client.get('/api/providers/status').json()['groq']['state'] == 'missing_key'
            report['checks']['missing_key'] = True
            assert client.get('/').status_code == 200
            report['checks']['bundled_frontend'] = True
            if args.live:
                # Use only the owner's existing authorized credential, without
                # putting it in the archive, command line, report, or log.
                import sys
                sys.path.insert(0, str(ROOT/'backend'))
                from app import config
                key = config.api_key()
                if not key: raise RuntimeError('No authorized Groq credential configured for live validation')
                response = client.put('/api/providers/groq/credential', json={'key':key})
                assert response.status_code == 200 and key not in response.text
                key = None
                assert (data/'.env.cado-cado.db-groq').stat().st_mode & 0o077 == 0
                report['checks']['credential_storage'] = True
                health = client.post('/api/providers/check', json={'provider':'groq'}).json()
                report['provider_state'] = health.get('state')
                assert health.get('state') == 'healthy', 'Live model health did not pass'
                report['checks']['live_provider'] = True
                response = client.post('/api/projects', json={'path':str(project)})
                assert response.status_code == 201
                project_id = response.json()['id']
                response = client.post('/api/tasks', json={'goal':'Inspect and reproduce the pytest failure in this disposable project. Repair total.py only, preserve tests, and rerun pytest.','kind':'coding','project_id':project_id,'autonomy':'trusted','required_checks':['pytest']})
                assert response.status_code == 201
                task_id = response.json()['id']; deadline = time.monotonic()+600
                while time.monotonic()<deadline:
                    task = client.get(f'/api/tasks/{task_id}').json()
                    if task['status'] in ('completed','failed','awaiting_approval','awaiting_input','paused'): break
                    if task.get('provider_resume_at') and task['provider_resume_at']-time.time()>300: break
                    time.sleep(2)
                packet = client.get(f'/api/tasks/{task_id}/evidence').json()
                (args.evidence/'packaged-coding-evidence.json').write_text(json.dumps(packet,indent=2)+'\n')
                report['coding_status'] = packet['status']; report['coding_checks']=[{'command':c['command'],'exit_code':c['exit_code']} for c in packet['checks']]
                assert packet['verification']['passed'] and (project/'tests/test_total.py').read_text()==acceptance
                assert any(c['exit_code']==1 for c in packet['checks']) and packet['checks'][-1]['exit_code']==0
                report['checks']['live_packaged_project_repair'] = True
            stopped = client.post('/api/tasks/emergency-stop'); assert stopped.status_code==200 and stopped.json()['agent_queue_enabled'] is False
            pending = client.post('/api/tasks',json={'goal':'Calculate 1+1','kind':'general'}).json()
            time.sleep(1.5)
            assert client.get(f'/api/tasks/{pending["id"]}').json()['status']=='pending'
            report['checks']['emergency_stop_blocks_dispatch'] = True
    finally:
        if process and process.poll() is None:
            process.terminate()
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait()
            report['shutdown_exit_code'] = process.returncode
            if log: log.flush()
            shutdown_log = (root/'data/test-backend.log').read_text(errors='replace')
            report['checks']['clean_shutdown'] = process.returncode in (0,-15) and 'Application shutdown complete' in shutdown_log
        if log: log.close()
        # Remove test-only credential from the isolated data directory, never the owner's key.
        credential = root/'data/.env.cado-cado.db-groq'
        if credential.is_file(): credential.unlink()
        report['test_credential_removed'] = not credential.exists()
        (args.evidence/'packaged-runtime-report.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()

"""Verify real macOS authorization across three signed native rebuilds."""
import json
import os
from pathlib import Path
import plistlib
import signal
import sqlite3
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'desktop/build/Cado.app'
STATUS = ROOT / 'desktop/build/mac-permission-status.json'
REPORT = ROOT / 'backend/workspace/release-validation/v9-signing-validation/permission-survival.json'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def live_process(pid):
    result = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'comm='], capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == str(APP.resolve() / 'Contents/MacOS/Cado')


def wait_for_status(previous_pid=None):
    for _ in range(60):
        if STATUS.exists():
            status = json.loads(STATUS.read_text())
            pid = status['identity']['pid']
            if pid != previous_pid and live_process(pid):
                return status
        time.sleep(1)
    raise RuntimeError('No fresh native permission diagnostic appeared')


def assert_idle():
    with sqlite3.connect(f'file:{ROOT / "backend/cado.db"}?mode=ro', uri=True) as db:
        active = db.execute("SELECT count(*) FROM agent_tasks WHERE status IN ('running','planning','pending','awaiting_approval')").fetchone()[0]
    if active:
        raise RuntimeError('Cado has active or approval-pending work; preserving the active session')


def stop_app(pid):
    assert_idle()
    if not live_process(pid):
        raise RuntimeError('Current process no longer matches the installed Cado executable')
    os.kill(pid, signal.SIGTERM)
    for _ in range(30):
        if not live_process(pid):
            return
        time.sleep(1)
    raise RuntimeError('Cado did not exit gracefully')


def assert_granted(status):
    if not (status['accessibility'] and status['event_posting']):
        raise RuntimeError('Native permission did not survive; leaving Cado open for diagnosis')


def main():
    assert_idle()
    run('/usr/bin/open', str(APP))
    status = wait_for_status()
    assert_granted(status)
    identity = status['identity']
    requirement = identity['designated_requirement']
    if identity['signature'] != 'certificate':
        raise RuntimeError('A persistent certificate signature is required')
    results = {'baseline': status, 'rebuilds': [], 'passed': False}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    try:
        for cycle in range(1, 4):
            prior = status['identity']
            stop_app(prior['pid'])
            try:
                run('/bin/zsh', str(ROOT / 'desktop/build.sh'), env={**os.environ, 'CADO_FORCE_NATIVE_REBUILD': '1'})
                run('/usr/bin/codesign', '--verify', '--deep', '--strict', str(APP))
            finally:
                run('/usr/bin/open', str(APP))
            status = wait_for_status(prior['pid'])
            with (APP / 'Contents/Info.plist').open('rb') as file:
                version = plistlib.load(file)['CFBundleVersion']
            results['rebuilds'].append({'cycle': cycle, 'bundle_version': version, 'status': status})
            assert_granted(status)
            current = status['identity']
            if current['designated_requirement'] != requirement or current['bundle_path'] != identity['bundle_path']:
                raise RuntimeError('Stable identity changed during rebuild')
            if current['code_hash'] == prior['code_hash']:
                raise RuntimeError('Rebuild did not produce a different signed code hash')
            print(f'Cycle {cycle}: build {version}, Accessibility and event posting granted', flush=True)
        results['passed'] = True
    finally:
        REPORT.write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()

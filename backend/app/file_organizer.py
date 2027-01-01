"""Explicitly reviewed, restartable moves of top-level macOS screenshots."""
import asyncio
import os
import re
import stat
import time
from pathlib import Path
from threading import Lock
from uuid import uuid4

from . import tasks

MAX_FILES = 2000
PREVIEW_TTL = 600
_previews: dict = {}
_lock = Lock()
_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_SCREENSHOT = re.compile(r'^screen\s?shot(?:[ _.-]|$)', re.IGNORECASE)
_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.heic', '.tiff', '.tif', '.webp'}


def desktop() -> Path:
    return Path.home() / 'Desktop'


def _identity(info):
    return [info.st_dev, info.st_ino]


def _snapshot(info):
    return [*_identity(info), info.st_size, info.st_mtime_ns]


def _stat(fd, name):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _folder_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > 80 or name.startswith('.') or any(c in name for c in '/\\:\x00') or any(ord(c) < 32 for c in name):
        raise ValueError('Choose a single visible folder name, such as ss or Screenshots.')
    return name


def preview(destination: str) -> dict:
    destination = _folder_name(destination)
    root = desktop()
    root_fd = os.open(root, _FLAGS)
    dest_fd = None
    try:
        existing = _stat(root_fd, destination)
        if existing:
            dest_fd = os.open(destination, _FLAGS, dir_fd=root_fd)
        files = []
        for name in sorted(os.listdir(root_fd)):
            if not _SCREENSHOT.match(name) or Path(name).suffix.lower() not in _EXTENSIONS:
                continue
            info = _stat(root_fd, name)
            if not info or not stat.S_ISREG(info.st_mode):
                continue
            if name == destination:
                continue
            target = name
            suffix = 2
            while ((dest_fd is not None and _stat(dest_fd, target) is not None)
                   or any(item['target'].casefold() == target.casefold() for item in files)):
                target = f'{Path(name).stem} ({suffix}){Path(name).suffix}'
                suffix += 1
                if suffix > MAX_FILES:
                    raise ValueError('Too many existing screenshot names to resolve safely.')
            files.append({'name': name, 'target': target, 'identity': _snapshot(info)})
            if len(files) > MAX_FILES:
                raise ValueError('Too many screenshots for one task. No files were changed.')
        if not files:
            raise ValueError('No top-level Desktop screenshots with standard screenshot names were found.')
        manifest = {'root': str(root), 'root_identity': _identity(os.fstat(root_fd)),
                    'destination': destination, 'destination_identity': _identity(os.fstat(dest_fd)) if dest_fd is not None else None,
                    'files': files}
        token = str(uuid4())
        with _lock:
            now = time.monotonic()
            for key in list(_previews):
                if _previews[key][0] < now:
                    del _previews[key]
            if len(_previews) >= 32:
                raise ValueError('Too many pending previews. Try again shortly.')
            _previews[token] = (now + PREVIEW_TTL, manifest)
        return {'preview_id': token, 'source': str(root), 'destination': str(root / destination),
                'files': [{'name': f['name'], 'target': f['target']} for f in files]}
    finally:
        if dest_fd is not None:
            os.close(dest_fd)
        os.close(root_fd)


def queue(preview_id: str) -> dict:
    with _lock:
        record = _previews.get(preview_id)
        if not record or record[0] < time.monotonic():
            raise ValueError('This preview expired. Inspect Desktop screenshots again.')
        manifest = record[1]
        return tasks.create_task(f"Organize Desktop screenshots into {manifest['destination']}", 'general',
                                 idempotency_key=f'organizer:{preview_id}',
                                 scope={'file_organization': manifest})


def _matches(info, item):
    return info is not None and stat.S_ISREG(info.st_mode) and _snapshot(info) == item['identity']


def _move(root_fd, dest_fd, item):
    name, target = item['name'], item['target']
    source, destination = _stat(root_fd, name), _stat(dest_fd, target)
    if source is None and _matches(destination, item):
        return  # Already verified after a restart.
    if not _matches(source, item):
        raise ValueError('Source changed or disappeared since the preview.')
    if destination is None:
        os.link(name, target, src_dir_fd=root_fd, dst_dir_fd=dest_fd, follow_symlinks=False)
    elif not _matches(destination, item):
        raise ValueError('Destination is occupied; existing file preserved.')
    if not _matches(_stat(dest_fd, target), item) or not _matches(_stat(root_fd, name), item):
        raise ValueError('File changed during the move. Both paths need review.')
    os.unlink(name, dir_fd=root_fd)
    if _stat(root_fd, name) is not None or not _matches(_stat(dest_fd, target), item):
        raise ValueError('Move could not be verified.')


async def run(task: dict, token: str | None):
    task_id = task['id']
    manifest = task['scope']['file_organization']
    root = desktop()
    if str(root) != manifest['root']:
        raise ValueError('Desktop location changed; inspect again.')
    def active():
        current = tasks.get_task(task_id)
        return current and current['status'] == 'running' and current['run_token'] == token

    plan = ['Open the reviewed Desktop folder', 'Move the reviewed screenshots without overwriting files', 'Verify each destination and source']
    tasks.set_status(task_id, 'running', step=plan[0], plan=plan)
    tasks.event(task_id, 'plan', 'Using explicitly reviewed screenshot move plan', {'steps': plan})
    root_fd = os.open(root, _FLAGS)
    dest_fd = None
    try:
        if _identity(os.fstat(root_fd)) != manifest['root_identity']:
            raise ValueError('Desktop folder changed since the preview.')
        name = manifest['destination']
        existing = _stat(root_fd, name)
        # A newly created destination is checkpointed before any file is moved.
        saved = next((e['detail']['identity'] for e in reversed(task['events']) if e['kind'] == 'organizer_directory'), None)
        expected = manifest['destination_identity'] or saved
        if existing is None:
            if expected:
                raise ValueError('Reviewed destination folder disappeared.')
            os.mkdir(name, mode=0o700, dir_fd=root_fd)
        elif expected is None:
            raise ValueError('Destination appeared after preview; inspect again.')
        dest_fd = os.open(name, _FLAGS, dir_fd=root_fd)
        identity = _identity(os.fstat(dest_fd))
        if expected and expected != identity:
            raise ValueError('Destination folder changed since the preview.')
        tasks.event(task_id, 'organizer_directory', 'Destination folder opened', {'identity': identity})
        failures = []
        for item in manifest['files']:
            if not active():
                return
            try:
                _move(root_fd, dest_fd, item)
                tasks.event(task_id, 'organizer_file', 'Verified screenshot moved', {'source': item['name'], 'destination': item['target']})
            except (OSError, ValueError) as exc:
                failures.append(item['name'])
                tasks.event(task_id, 'tool_error', f"Could not move {item['name']}: {exc}", {'tool': 'organize_screenshots'})
            await asyncio.sleep(0)
        if not active():
            return
        verified = sum(_stat(root_fd, f['name']) is None and _matches(_stat(dest_fd, f['target']), f) for f in manifest['files'])
        result = {'verified': verified, 'expected': len(manifest['files']), 'destination': str(root / name), 'failed': failures}
        tasks.event(task_id, 'tool_result', 'Screenshot move verification', {'tool': 'organize_screenshots', 'result': result})
        tasks.increment_calls(task_id)
        summary = f"Verified {verified} of {len(manifest['files'])} screenshots in {root / name}."
        if verified == len(manifest['files']) and not failures:
            tasks.set_status(task_id, 'completed', step='Verified complete', result=summary)
            tasks.event(task_id, 'completed', summary)
        else:
            tasks.set_status(task_id, 'failed', step='Review incomplete moves', result=summary, error='Some screenshots could not be safely moved. Review the task timeline.')
    finally:
        if dest_fd is not None:
            os.close(dest_fd)
        os.close(root_fd)

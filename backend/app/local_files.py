"""Bounded local filesystem tools for explicitly authorized personal folders."""
import os
import hashlib
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from . import file_organizer, tasks, workspace

LOCATIONS = {'desktop': 'Desktop', 'downloads': 'Downloads', 'documents': 'Documents', 'pictures': 'Pictures'}
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
PRIVATE_SUFFIXES = {'.key', '.pem', '.p12', '.pfx', '.kdbx', '.mobileprovision', '.app', '.photoslibrary', '.photolibrary'}
PRIVATE_NAMES = {'credentials', 'secrets', 'passwords', 'id_rsa', 'id_ed25519'}


def folder_root(location: str) -> Path:
    return Path.home() / LOCATIONS[location]


def authorize(location: str, delivery: str) -> dict:
    root = folder_root(location)
    fd = os.open(root, FLAGS)
    try:
        return {'location': location, 'path': str(root), 'identity': file_organizer._identity(os.fstat(fd)),
                'delivery': delivery}
    finally:
        os.close(fd)


def parts(path: str) -> tuple[str, ...]:
    if not path or path == '.':
        return ()
    names = path.split('/')
    if len(names) > 12 or any(not name or name.startswith('.') or name.casefold() in PRIVATE_NAMES
                             or Path(name).suffix.casefold() in PRIVATE_SUFFIXES
                             or workspace.blocked_component(name) or any(ord(c) < 32 or c in '\\:' for c in name)
                             for name in names):
        raise ValueError('Use an accessible relative path inside the approved folder.')
    return tuple(names)


@contextmanager
def directory(scope: dict, path: str = '.'):
    root = folder_root(scope['location'])
    if str(root) != scope['path']:
        raise PermissionError('Authorized folder location changed.')
    fd = os.open(root, FLAGS)
    try:
        if file_organizer._identity(os.fstat(fd)) != scope['identity']:
            raise PermissionError('Authorized folder changed. Start a new task to review access.')
        for name in parts(path):
            child = os.open(name, FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _parent(path: str):
    names = parts(path)
    if not names:
        raise ValueError('Specify a file or folder name.')
    return '/'.join(names[:-1]) or '.', names[-1]


def list_entries(scope: dict, folder: str):
    with directory(scope, folder) as fd:
        entries = []
        for name in sorted(os.listdir(fd)):
            try:
                parts(name)
                if workspace.redact_secrets(name) != name:
                    continue
            except ValueError:
                continue
            info = file_organizer._stat(fd, name)
            if info and (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                entries.append({'name': name, 'type': 'folder' if stat.S_ISDIR(info.st_mode) else 'file'})
            if len(entries) >= 300:
                break
        return {'folder': folder, 'entries': entries, 'limit': 300, 'verified': True}


def create_folder(scope: dict, path: str):
    parent, name = _parent(path)
    with directory(scope, parent) as fd:
        try:
            os.mkdir(name, mode=0o700, dir_fd=fd)
        except FileExistsError:
            pass
        child = os.open(name, FLAGS, dir_fd=fd)
        try:
            return {'path': path, 'verified': stat.S_ISDIR(os.fstat(child).st_mode)}
        finally:
            os.close(child)


def create_text(scope: dict, path: str, content: str):
    if Path(path).suffix.casefold() not in ('.txt', '.md', '.csv', '.json'):
        raise ValueError('Use a supported text extension: txt, md, csv or json.')
    parent, name = _parent(path)
    data = content.encode('utf-8')
    with directory(scope, parent) as fd:
        # Exclusive creation prevents overwriting or following a file symlink.
        target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(target, 'wb') as output:
            output.write(data)
        target = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(target, 'rb') as saved:
            verified = saved.read(len(data) + 1) == data
        if not verified:
            raise ValueError('Created file could not be verified.')
        return {'path': path, 'bytes': len(data), 'verified': True}


def prepare_moves(scope: dict, sources: list[str], destination: str):
    return _prepare_transfer(scope, scope, sources, destination)


def prepare_copies(scope: dict, sources: list[str], destination: str):
    source_scope = scope.get('copy_source', scope)
    proposal = _prepare_transfer(scope, source_scope, sources, destination)
    if sum(item['identity'][2] for item in proposal['files']) > 1024 * 1024 * 1024:
        raise ValueError('Use smaller copy batches (up to one GiB of data).')
    return proposal


def _prepare_transfer(scope: dict, source_scope: dict, sources: list[str], destination: str):
    if len(set(sources)) != len(sources):
        raise ValueError('File paths must be unique.')
    # Destination must already exist; it can be created with the folder tool.
    files = []
    with directory(scope, destination) as dest_fd:
        identity = file_organizer._identity(os.fstat(dest_fd))
        seen = set()
        for path in sources:
            parent, name = _parent(path)
            if name.casefold() in seen or file_organizer._stat(dest_fd, name) is not None:
                raise ValueError('Transfer would collide with an existing filename. Choose another destination.')
            seen.add(name.casefold())
            with directory(source_scope, parent) as source_fd:
                info = file_organizer._stat(source_fd, name)
                if not info or not stat.S_ISREG(info.st_mode):
                    raise ValueError('Only existing regular files can be transferred.')
                files.append({'source': path, 'parent': parent, 'name': name, 'target': name,
                              'identity': file_organizer._snapshot(info)})
    return {'proposal_id': str(uuid4()), 'sources': sources, 'destination': destination,
            'destination_identity': identity, 'files': files, 'source_location': source_scope['location']}


def execute_moves(scope: dict, task: dict, proposal_id: str, sources: list[str], destination: str):
    proposal = next((e['detail']['result'] for e in reversed(task['events'])
                     if e['kind'] == 'tool_result' and e['detail'].get('tool') == 'prepare_local_moves'
                     and e['detail']['result'].get('proposal_id') == proposal_id), None)
    if not proposal or proposal['sources'] != sources or proposal['destination'] != destination:
        raise PermissionError('The approved move does not match the prepared file list.')
    moved, failures = [], []
    with directory(scope, destination) as dest_fd:
        if file_organizer._identity(os.fstat(dest_fd)) != proposal['destination_identity']:
            raise PermissionError('Destination folder changed after review.')
        for item in proposal['files']:
            try:
                with directory(scope, item['parent']) as source_fd:
                    file_organizer._move(source_fd, dest_fd, item)
                moved.append({'source': item['source'], 'destination': f"{destination}/{item['target']}"})
            except (OSError, ValueError) as exc:
                failures.append({'source': item['source'], 'error': str(exc)})
    return {'proposal_id': proposal_id, 'moves': moved, 'failed': failures,
            'verified': len(moved) == len(sources) and not failures}


def _copy_verified(source_fd, dest_fd, item):
    name, target = item['name'], item['target']
    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=source_fd)
    temporary = '.cado-copy-' + uuid4().hex
    created = False
    try:
        if not file_organizer._matches(os.fstat(source), item):
            raise ValueError('Source changed since review.')
        target_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dest_fd)
        created = True
        digest = hashlib.sha256()
        with os.fdopen(target_fd, 'wb') as output:
            while chunk := os.read(source, 1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
            output.flush()
        if not file_organizer._matches(os.fstat(source), item):
            raise ValueError('Source changed during copying.')
        checked = hashlib.sha256()
        verified_fd = os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dest_fd)
        with os.fdopen(verified_fd, 'rb') as copied:
            while chunk := copied.read(1024 * 1024):
                checked.update(chunk)
        if checked.digest() != digest.digest():
            raise ValueError('Copied bytes could not be verified.')
        # Publish only a complete, verified copy; never overwrite an existing file.
        os.link(temporary, target, src_dir_fd=dest_fd, dst_dir_fd=dest_fd, follow_symlinks=False)
        if not file_organizer._matches(file_organizer._stat(source_fd, name), item):
            raise ValueError('Original file changed during copying; review both paths.')
    finally:
        os.close(source)
        if created:
            os.unlink(temporary, dir_fd=dest_fd)


def execute_copies(scope: dict, task: dict, proposal_id: str, sources: list[str], destination: str):
    proposal = next((e['detail']['result'] for e in reversed(task['events'])
                     if e['kind'] == 'tool_result' and e['detail'].get('tool') == 'prepare_local_copies'
                     and e['detail']['result'].get('proposal_id') == proposal_id), None)
    source_scope = scope.get('copy_source', scope)
    if not proposal or proposal['sources'] != sources or proposal['destination'] != destination or proposal['source_location'] != source_scope['location']:
        raise PermissionError('The approved copy does not match the prepared file list.')
    copied, failures = [], []
    with directory(scope, destination) as dest_fd:
        if file_organizer._identity(os.fstat(dest_fd)) != proposal['destination_identity']:
            raise PermissionError('Destination changed after review.')
        for item in proposal['files']:
            try:
                with directory(source_scope, item['parent']) as source_fd:
                    _copy_verified(source_fd, dest_fd, item)
                copied.append({'source': item['source'], 'destination': f"{destination}/{item['target']}"})
            except (OSError, ValueError) as exc:
                failures.append({'source': item['source'], 'error': str(exc)})
    return {'proposal_id': proposal_id, 'copies': copied, 'failed': failures, 'verified': len(copied) == len(sources) and not failures}

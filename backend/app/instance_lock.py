"""Prevent two backend workers from claiming the same local SQLite queue."""
import fcntl
from pathlib import Path
from .db import database_path

class AlreadyRunning(RuntimeError):
    pass

class InstanceLock:
    def __init__(self) -> None:
        self.file = None

    def __enter__(self):
        path = Path(str(database_path()) + '.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open('a+b')
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.file.close()
            self.file = None
            raise AlreadyRunning('Another Cado backend is already using this database.') from exc
        return self

    def __exit__(self, *_args):
        if self.file:
            fcntl.flock(self.file, fcntl.LOCK_UN)
            self.file.close()
            self.file = None

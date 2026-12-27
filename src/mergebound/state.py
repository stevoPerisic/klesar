from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .git import FlowError, admin_dir


@contextmanager
def lifecycle_lock(root):
    path = admin_dir(root, "--git-common-dir") / "mergebound.lock"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise FlowError("Another fh lifecycle operation is running in this repository.") from error
        yield


class Records:
    def __init__(self, root):
        self.directory = admin_dir(root, "--git-dir") / "mergebound"
        if self.directory.is_symlink():
            raise FlowError("Mergebound metadata directory cannot be a symlink.")

    def path(self, name):
        path = self.directory / f"{name}.json"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise FlowError(f"Invalid Mergebound {name} record.")
        return path

    def read(self, name):
        path = self.path(name)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise FlowError(f"Invalid Mergebound {name} record.") from error
        except FileNotFoundError:
            return None

    def write(self, name, value):
        path = self.path(name)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        with NamedTemporaryFile(dir=self.directory, mode="w", encoding="utf-8", delete=False) as temp:
            try:
                json.dump(value, temp, indent=2)
                temp.write("\n")
                temp.close()
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)

    def clear(self, name):
        self.path(name).unlink(missing_ok=True)

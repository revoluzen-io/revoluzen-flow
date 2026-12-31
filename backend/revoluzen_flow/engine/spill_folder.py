"""A folder of its own for each DuckDB that writes temporary data to disk.

DuckDB before 2.0 names these files alike in every instance. Two that share a
folder, in one process or in several, overwrite each other's rows: the process
crashes, or a total is wrong while the row count is right (seen 2026-12-29,
DuckDB 1.5.4). DuckDB 2.0.0 did not do this in the same tests, but the older
versions are allowed too.
Without a setting DuckDB uses ``.tmp`` in the working folder, which is shared
as well, so open every DuckDB in this application with ``connect()``.

DuckDB makes the folder when it first needs it and removes it when the
connection closes. Only a process that was killed leaves its folders. Each
process holds a lock on a file beside its folders for as long as it lives, and
the next process on that machine removes the folders whose lock is free. A
process id would not do: two containers can have the same one. Folders of
another machine, and folders without a lock file, are never removed.
"""
from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import socket
import threading
import uuid

logger = logging.getLogger(__name__)

_HOST = re.sub(r"[^A-Za-z0-9]", "-", socket.gethostname())[:40] or "host"
_LOCK_FILE = re.compile(r"^run-(?P<host>[A-Za-z0-9-]+)-(?P<start>[0-9a-f]{12})\.lock$")

_lock = threading.Lock()
#: For each parent folder: this process's part of the names, and the lock file.
_mine: dict[str, tuple[str, int | None]] = {}
_owner = os.getpid()


def _take(fd: int) -> bool:
    """Lock an open file, without waiting. The system frees it when the
    process ends, however it ends."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _claim(base: str) -> tuple[str, int | None]:
    for _ in range(5):
        start = uuid.uuid4().hex[:12]
        path = os.path.join(base, f"run-{_HOST}-{start}.lock")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except OSError:
            break
        # Another process may have looked at the file before it was locked, and
        # removed it. Then this name has no lock, and the next one is tried.
        if _take(fd) and os.path.exists(path):
            return start, fd
        os.close(fd)
    return uuid.uuid4().hex[:12], None  # no lock file: nobody ever removes these


def new(base: str | None = None) -> str:
    """A path nobody else uses, below the server's spill folder. Not created."""
    from revoluzen_flow import runtime_config
    base = os.path.abspath(base or runtime_config.DUCKDB_TEMP_DIRECTORY)
    with _lock:
        if base not in _mine:
            try:
                os.makedirs(base, exist_ok=True)
            except OSError as exc:
                logger.warning("the folder for temporary data %s cannot be made (%s)", base, exc)
            _mine[base] = _claim(base)
            try:
                remove_left_over(base)
            except Exception:  # noqa: BLE001 - tidying up never stops a run
                logger.warning("old temporary folders could not be removed", exc_info=True)
        start = _mine[base][0]
    return os.path.join(base, f"run-{_HOST}-{start}-{uuid.uuid4().hex[:12]}").replace("\\", "/")


def use(conn) -> None:
    """Point ``conn`` at a new folder. Call before the SQL sandbox locks it."""
    conn.execute("SET temp_directory='" + new().replace("'", "''") + "'")


def connect():
    """An in-memory DuckDB with a folder of its own, for everything beside a
    run. A run also gets limits and the sandbox (``executor._open_duckdb``)."""
    import duckdb
    conn = duckdb.connect(":memory:")
    try:
        use(conn)
    except Exception as exc:  # noqa: BLE001 - it works without, until it needs the disk
        logger.warning("could not set temp_directory (%s)", exc)
    return conn


def remove_left_over(base: str) -> int:
    """Remove the folders of processes on this machine that no longer run."""
    removed = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    for name in names:
        found = _LOCK_FILE.match(name)
        if not found or found["host"] != _HOST or found["start"] == _mine.get(base, ("",))[0]:
            continue
        lock_file = os.path.join(base, name)
        try:
            fd = os.open(lock_file, os.O_RDWR)
        except OSError:
            continue
        free = _take(fd)
        left = False
        if free:
            # Listed again under the lock: its process is gone, so nothing is added.
            for folder in [n for n in os.listdir(base) if n.startswith(name[:-len(".lock")] + "-")]:
                path = os.path.join(base, folder)
                shutil.rmtree(path, ignore_errors=True)
                removed += not os.path.exists(path)
                left = left or os.path.exists(path)
        os.close(fd)
        if free and not left:
            _forget(lock_file)
    if removed:
        logger.info("removed %d temporary folder(s) of a server process that was stopped", removed)
    return removed


def _forget(lock_file: str) -> None:
    try:
        os.remove(lock_file)
    except OSError:
        pass


@atexit.register
def _leave() -> None:
    if os.getpid() != _owner:  # a copy of the process made by fork
        return
    for base, (start, fd) in list(_mine.items()):
        if fd is None:
            continue
        try:
            left = any(n.startswith(f"run-{_HOST}-{start}-") for n in os.listdir(base))
            os.close(fd)
        except OSError:
            continue
        if not left:
            _forget(os.path.join(base, f"run-{_HOST}-{start}.lock"))

"""Locked and atomic filesystem writes."""

from __future__ import annotations

import json
import importlib
import os
import tempfile
import time
from pathlib import Path
from types import TracebackType
from typing import Any, BinaryIO


class FileLockTimeout(TimeoutError):
    """Raised when a lock cannot be acquired before its deadline."""


class FileLock:
    """Small cross-platform advisory lock backed by a sidecar file."""

    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.path = path
        self.timeout = timeout
        self._handle: BinaryIO | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open('a+b')
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                handle.seek(0)
                if os.name == 'nt':
                    msvcrt = importlib.import_module('msvcrt')
                    locking = getattr(msvcrt, 'locking')
                    locking(handle.fileno(), getattr(msvcrt, 'LK_NBLCK'), 1)
                else:
                    fcntl = importlib.import_module('fcntl')
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._handle = handle
                return
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    handle.close()
                    raise FileLockTimeout(f'timeout acquiring lock {self.path}')
                time.sleep(0.05)

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt = importlib.import_module('msvcrt')
                locking = getattr(msvcrt, 'locking')
                locking(handle.fileno(), getattr(msvcrt, 'LK_UNLCK'), 1)
            else:
                fcntl = importlib.import_module('fcntl')
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
            self._handle = None

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def _sync_directory(path: Path) -> None:
    if os.name == 'nt':
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f'.{path.name}.lock')
    with FileLock(lock_path):
        descriptor, temp_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f'.{path.name}.',
            suffix='.tmp',
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, path)
            _sync_directory(path.parent)
        finally:
            temp_path.unlink(missing_ok=True)


def atomic_write_text(path: Path, content: str) -> None:
    atomic_write_bytes(path, content.encode('utf-8'))


def atomic_write_json(path: Path, value: Any) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    atomic_write_text(path, payload)

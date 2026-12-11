"""Cross-platform encrypted/locked credential and settings storage.

Uses Windows DPAPI (CryptProtectData/CryptUnprotectData) on Windows and
owner-only 0o600 files with fcntl locking on macOS/Linux.
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import secrets
import threading


class SecretStoreError(RuntimeError):
    """Safe user-facing error; never includes credentials."""


_locks_guard = threading.Lock()
_locks: dict[Path, threading.RLock] = {}


def _mutex_for(root: Path) -> threading.RLock:
    resolved = root.resolve()
    with _locks_guard:
        lock = _locks.get(resolved)
        if lock is None:
            lock = threading.RLock()
            _locks[resolved] = lock
        return lock


@contextmanager
def locked(root: Path):
    """Serialize file access across threads and processes."""
    with _mutex_for(root):
        root.mkdir(parents=True, exist_ok=True, mode=0o777 if os.name == "nt" else 0o700)
        with (root / "state.lock").open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _dpapi(data: bytes, decrypt: bool = False) -> bytes:
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, target = Blob(len(data), buffer), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise SecretStoreError(
            "Windows could not unlock saved MayaKeeps credentials. Reconnect under your Windows account."
        )
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def read_json(root: Path, name: str, *, protected: bool = False) -> dict:
    path = root / name
    if not path.exists():
        return {}
    try:
        raw = path.read_bytes()
        if protected and os.name == "nt":
            raw = _dpapi(raw, decrypt=True)
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError, SecretStoreError) as exc:
        raise SecretStoreError(f"Saved settings ({name}) could not be read.") from exc


def write_json(root: Path, name: str, value: dict, *, protected: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True, mode=0o777 if os.name == "nt" else 0o700)
    raw = json.dumps(value).encode("utf-8")
    if protected and os.name == "nt":
        raw = _dpapi(raw)
    temporary = root / (name + "." + secrets.token_hex(8) + ".tmp")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, root / name)
    finally:
        temporary.unlink(missing_ok=True)

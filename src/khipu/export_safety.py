"""Local export primitives. No owner writes, network calls, or implicit approval."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def checked_directory(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or not part.is_dir():
            raise ValueError("export directories must exist and contain no symlinks")
    return path


@contextmanager
def open_directory(path: Path):
    """Traverse directories with no-follow handles, not a check-then-open path."""
    path = Path(os.path.abspath(path))
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(
                component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


@contextmanager
def open_regular(path: Path):
    """Open without following symlinks in *any* component, including races."""
    path = Path(os.path.abspath(path))
    with open_directory(path.parent) as directory:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("media source must be a regular file")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                yield handle
        finally:
            os.close(fd)


def promote_new_directory(staging: Path, destination: Path) -> None:
    """Atomic no-replace rename. Refuse unsupported platforms, never overwrite."""
    checked_directory(destination.parent)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(staging), os.fsencode(destination), 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        result = rename(-100, os.fsencode(staging), -100, os.fsencode(destination), 1)
    else:
        raise OSError("atomic no-replace publication is unsupported on this platform")
    if result:
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise FileExistsError("export destination already exists; choose a new directory")
        raise OSError(error, os.strerror(error))

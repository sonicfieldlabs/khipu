"""Interruptible admission to the Mac's shared listening hardware."""

import threading
import time
from contextlib import contextmanager

_listening = threading.RLock()
_generation = threading.RLock()
_context = threading.local()


@contextmanager
def operation_context(checkpoint, waiting):
    previous = getattr(_context, "hooks", None)
    _context.hooks = (checkpoint, waiting)
    try:
        yield
    finally:
        _context.hooks = previous


@contextmanager
def resource_slot(lock):
    hooks = getattr(_context, "hooks", None)
    deadline = time.monotonic() + 900
    queued = False
    acquired = False
    try:
        while True:
            if not in_resource():
                from .transport import checkpoint

                checkpoint()
            if hooks and not in_resource():
                hooks[0]()
            if lock.acquire(timeout=0.1):
                if hooks and not in_resource() and getattr(hooks[0], "paused", lambda: False)():
                    lock.release()
                    continue
                break
            queued = True
            if hooks:
                hooks[1](True)
            if time.monotonic() >= deadline:
                raise InterruptedError("Shared model resource wait exceeded 15 minutes")
        acquired = True
        _context.depth = getattr(_context, "depth", 0) + 1
        if queued and hooks:
            hooks[1](False)
        yield
    finally:
        if acquired:
            _context.depth -= 1
            lock.release()


def in_resource():
    return getattr(_context, "depth", 0) > 0


def listening_slot():
    return resource_slot(_listening)


def generation_slot():
    return resource_slot(_generation)

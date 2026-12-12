"""Read a single, revision-bound GERM inventory for consumers needing the entire graph."""

import json
import os
import threading
from collections import OrderedDict
from concurrent.futures import Future
from urllib.parse import urlencode

from fastapi import HTTPException

from .state_paths import station_root

_lock = threading.Lock()
_catalogs = OrderedDict()
_pending = {}


def library_inventory(fetch, owner=None):
    """Share one in-flight request per owner and workspace, never a permission lease."""
    if not owner:
        return _collect(fetch)
    scope = (
        owner,
        station_root(),
        os.getenv("LISTENINGSTACK_WORKSPACE_ID"),
        os.getenv("LISTENINGSTACK_WORKSPACE_GENERATION"),
    )
    with _lock:
        request = _pending.get(scope)
        if request is None:
            request = _pending[scope] = Future()
            prior = _catalogs.pop(scope, None)
            lead = True
        else:
            lead = False
    if lead:
        try:
            result = _collect(fetch, prior)
            revision = result.get("revision")
            if revision and len(result["items"]) <= 20000:
                with _lock:
                    _catalogs[scope] = result
                    while len(_catalogs) > 2:
                        _catalogs.popitem(last=False)
            request.set_result(result)
        except BaseException as exc:
            request.set_exception(exc)
        finally:
            with _lock:
                _pending.pop(scope, None)
    result = request.result()
    # Several callers sort or shuffle their view.
    return dict(result, items=[dict(i) for i in result["items"]])


def _collect(fetch, prior=None):
    # The legacy unpaged response is accepted only when it represents the whole set.
    path = "/workspace/library"
    try:
        page = fetch(
            path
            + (
                "?" + urlencode({"known_revision": prior["revision"], "limit": 512})
                if prior
                else ""
            )
        )
        if page.get("unchanged"):
            if not prior or page.get("revision") != prior["revision"]:
                raise HTTPException(409, "Unexpected library revision")
            return prior
    except HTTPException as exc:
        if "exceeded its size limit" not in str(exc.detail):
            raise
        page = fetch(path + "?limit=256")
    items = []
    total = page.get("total_count", len(page.get("items", [])))
    revision = page.get("revision")
    size = 0
    if not isinstance(total, int) or not 0 <= total <= 50000:
        raise HTTPException(413, "The library exceeds the 50,000 sound inventory limit")
    while True:
        rows = page.get("items", [])
        if (
            not isinstance(rows, list)
            or page.get("offset", 0) != len(items)
            or page.get("revision") != revision
            or page.get("total_count", total) != total
        ):
            raise HTTPException(
                409, "Library changed during pagination. Refresh before continuing."
            )
        size += len(json.dumps(rows, separators=(",", ":")))
        if size > 64 * 1024 * 1024:
            raise HTTPException(413, "The library exceeds the metadata budget")
        items.extend(rows)
        if len(items) == total and not page.get("has_more"):
            return dict(items=items, count=total, total_count=total, revision=revision)
        if not rows or not revision or len(items) >= total:
            raise HTTPException(409, "The owner returned an incomplete library")
        page = fetch(path + "?" + urlencode(dict(limit=512, offset=len(items), revision=revision)))

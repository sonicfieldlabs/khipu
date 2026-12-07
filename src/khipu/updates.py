from __future__ import annotations

import importlib.metadata
import json
import re
from typing import Any
from urllib.request import Request, urlopen

from fastapi import APIRouter

KHIPU_REPO = "sonicfieldlabs/khipu"
STACK_REPO = "sonicfieldlabs/listening-stack"


def installed_version() -> str:
    try:
        return importlib.metadata.version("sonicfield-khipu")
    except importlib.metadata.PackageNotFoundError:
        return "0.15.1"


def parse_semver(raw: str) -> tuple[int, int, int]:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", raw or "")
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer_version(latest: str, current: str) -> bool:
    return parse_semver(latest) > parse_semver(current)


def fetch_latest_release(repo: str, timeout: float = 5.0) -> dict[str, Any]:
    req = Request(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"sonicfield-khipu/{installed_version()}",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else {}


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/updates", tags=["updates"])

    @router.get("/check")
    def check_updates() -> dict[str, Any]:
        current = installed_version()
        try:
            rel = fetch_latest_release(KHIPU_REPO)
        except Exception as exc:
            return {
                "status": "unavailable",
                "repo": KHIPU_REPO,
                "current_version": current,
                "latest_version": None,
                "latest_tag": None,
                "update_available": False,
                "release_url": f"https://github.com/{KHIPU_REPO}/releases",
                "listening_stack_tag": None,
                "update_command": "sfl-update update khipu",
                "detail": str(exc),
            }

        tag = str(rel.get("tag_name") or "").strip()
        latest = tag.lstrip("v") if tag else ""
        stack_tag = None
        try:
            stack_rel = fetch_latest_release(STACK_REPO)
            stack_tag = str(stack_rel.get("tag_name") or "").strip() or None
        except Exception:
            stack_tag = None

        return {
            "status": "ok",
            "repo": KHIPU_REPO,
            "current_version": current,
            "latest_version": latest or None,
            "latest_tag": tag or None,
            "update_available": bool(latest) and is_newer_version(latest, current),
            "release_url": str(
                rel.get("html_url") or f"https://github.com/{KHIPU_REPO}/releases"
            ),
            "listening_stack_tag": stack_tag,
            "update_command": "sfl-update update khipu",
        }

    return router

"""Owner endpoint validation and the capability summary; no generic proxy exists."""

import ipaddress
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler

from fastapi import APIRouter

OWNERS = ("oida", "akousmata", "germ", "cosmoaudition")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def checked_origin(value):
    p = urlsplit(value)
    if (
        p.scheme != "http"
        or p.username
        or p.password
        or p.path not in {"", "/"}
        or p.query
        or p.fragment
    ):
        raise ValueError("Owner endpoints must be plain loopback HTTP origins")
    try:
        local = p.hostname == "localhost" or ipaddress.ip_address(p.hostname or "").is_loopback
        port = p.port
    except ValueError:
        local = False
        port = None
    if not local or port is None:
        raise ValueError("Owner endpoint requires loopback host and explicit port")
    return value.rstrip("/")


def checked_origins(origins):
    """Validate every configured owner origin once; unknown owner names are rejected."""
    if set(origins) - set(OWNERS):
        raise ValueError("Unknown owner")
    return {k: checked_origin(v) for k, v in origins.items()}


def build_router(origins):
    origins = checked_origins(origins)
    router = APIRouter(prefix="/api/owner")

    @router.get("/capabilities")
    def capabilities():
        # Panels gate on owner presence. Every owner action has its own fixed route;
        # there is no generic operation proxy.
        return {
            "owners": [name for name in OWNERS if name in origins],
            "authority": "local-owner",
            "public_execution": False,
        }

    return router

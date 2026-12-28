"""Runtime validation of the pinned Auditum collection schema."""

import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import auditum
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from .auditum_policy import AuditumExportError, reject_local_uri

_FORMAT = FormatChecker()


@_FORMAT.checks("uri", raises=ValueError)
def _resolver(uri):
    if not isinstance(uri, str):
        return True  # schema type guard
    if re.fullmatch(r"cas:sha256:[0-9a-f]{64}", uri):
        return True
    if not re.fullmatch(r"https://[A-Za-z0-9._~!$&'()*+,;=:@%/?\[\]-]+", uri):
        return False
    if re.search(r"%(?![0-9a-fA-F]{2})", uri):
        return False
    parsed = urlsplit(uri)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not re.fullmatch(r"(?:\[[A-Fa-f0-9:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]+)?", parsed.netloc):
        return False
    if (
        not host
        or parsed.username is not None
        or parsed.netloc.endswith(":")
        or parsed.port == 0
        or host == "localhost"
        or host.endswith(".localhost")
        or any(c in parsed.path + parsed.query for c in "[]")
    ):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return (
            len(host) <= 253
            and not re.fullmatch(r"[0-9.]+", host)
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                for part in host.split(".")
            )
        )
    return address.is_global and "%" not in host


_VALIDATOR = Draft202012Validator(
    json.loads(Path(__file__).with_name("collection.schema.json").read_bytes()),
    format_checker=_FORMAT,
)


def validate_collection(collection):
    try:
        reject_local_uri(collection)  # JSON serialization also rejects nonfinite values.
        _VALIDATOR.validate(collection)
        auditum.validate_collection(collection)
    except (ValueError, TypeError, ValidationError, auditum.AuditumError) as exc:
        raise AuditumExportError("Invalid Auditum collection") from exc
    return collection

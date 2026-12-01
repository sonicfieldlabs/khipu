"""Bounded public retrieval with per-hop DNS validation and pinned connections."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

USER_AGENT = "CentaurListeningStation/0.3 (private operator-requested preview)"


def public_url(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        host = parsed.hostname
        if (
            parsed.scheme not in {"http", "https"}
            or not host
            or parsed.username
            or parsed.password
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)
            or len(value) > 4096
            or any(ord(char) < 33 for char in value)
            or "\\" in value
        ):
            raise ValueError()
        if host.lower() == "localhost" or host.lower().endswith(
            (".localhost", ".local", ".internal", ".ts.net")
        ):
            raise ValueError()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError()
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
    except (ValueError, AttributeError) as exc:
        raise ValueError("Use a public HTTP(S) link without credentials") from exc


@dataclass(frozen=True)
class Retrieved:
    url: str
    content_type: str
    data: bytes


class PublicFetcher:
    """Fetch through no proxy and connect only to a DNS answer already validated."""

    def get(
        self,
        url: str,
        *,
        limit: int,
        stream_seconds: float | None = None,
        cancel=None,
    ) -> Retrieved:
        started = time.monotonic()
        for _ in range(4):
            if cancel and cancel.is_set():
                raise InterruptedError("Radio preview stopped")
            url = public_url(url)
            parsed = urlsplit(url)
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(answer[4][0] for answer in answers))
            if not addresses or any(
                not ipaddress.ip_address(address).is_global for address in addresses
            ):
                raise ValueError("This link resolves outside the public internet")
            factory = (
                http.client.HTTPSConnection
                if parsed.scheme == "https"
                else http.client.HTTPConnection
            )
            connection = factory(host, port, timeout=10)
            connection._create_connection = (
                lambda address, timeout=10, source_address=None, _target=(addresses[0], port): (
                    socket.create_connection(_target, timeout, source_address)
                )
            )
            try:
                connection.request(
                    "GET",
                    urlunsplit(("", "", parsed.path or "/", parsed.query, "")),
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept-Encoding": "identity",
                        "Icy-MetaData": "0",
                    },
                )
                response = connection.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader("Location")
                    if not location:
                        raise ValueError("Radio returned a redirect without a location")
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise ValueError(f"Radio returned HTTP {response.status}")
                declared = response.getheader("Content-Length")
                if declared and int(declared) > limit and stream_seconds is None:
                    raise ValueError("Radio response exceeds its size limit")
                chunks: list[bytes] = []
                count = 0
                while True:
                    if cancel and cancel.is_set():
                        raise InterruptedError("Radio preview stopped")
                    if time.monotonic() - started > 30:
                        raise TimeoutError("Radio retrieval timed out")
                    if stream_seconds and chunks and time.monotonic() - started >= stream_seconds:
                        break
                    chunk = response.read(min(32768, limit - count + 1))
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > limit:
                        chunks.append(chunk[: len(chunk) - (count - limit)])
                        break
                    chunks.append(chunk)
                return Retrieved(
                    url=url,
                    content_type=response.getheader("Content-Type", "application/octet-stream")
                    .split(";")[0]
                    .lower(),
                    data=b"".join(chunks),
                )
            finally:
                connection.close()
        raise ValueError("Too many radio redirects")

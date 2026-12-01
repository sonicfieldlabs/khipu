import socket
from types import SimpleNamespace

import pytest

from khipu import public_fetch
from khipu.public_fetch import PublicFetcher, public_url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/audio",
        "http://127.0.0.1/audio",
        "http://[::1]/audio",
        "https://node.ts.net/audio",
        "https://user:secret@example.org/audio",
        "file:///tmp/audio",
        "https://example.org/\\audio",
        "http://169.254.169.254/latest",
    ],
)
def test_public_url_rejects_nonpublic_destinations(url):
    with pytest.raises(ValueError):
        public_url(url)


def test_redirect_is_revalidated_and_connection_is_closed(monkeypatch):
    closed = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return SimpleNamespace(
                status=302,
                getheader=lambda name, default=None: (
                    "http://127.0.0.1/private" if name == "Location" else default
                ),
            )

        def close(self):
            closed.append(True)

    monkeypatch.setattr(public_fetch.http.client, "HTTPSConnection", Connection)
    with pytest.raises(ValueError):
        PublicFetcher().get("https://example.org/audio", limit=1024)
    assert closed == [True]


def test_all_dns_answers_must_be_public(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("10.0.0.2", 443)),
        ],
    )
    with pytest.raises(ValueError, match="outside"):
        PublicFetcher().get("https://example.org/audio", limit=1024)

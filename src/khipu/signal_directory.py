"""Explicit directory reads with bounded caching; no search opens an audio stream."""

import copy
import re
import socket
import threading
import time
from urllib.parse import urlencode

from fastapi import HTTPException

from .discovery_fetch import PublicFetcher
from .discovery_sources import candidate, open_mics_search


class Directory:
    def __init__(self, fetcher=None):
        self.fetcher = fetcher or PublicFetcher()
        self.lock = threading.Lock()
        self.cache = {}
        self.next_request = 0.0
        self.host = None

    def server(self):
        if self.host:
            return self.host
        for answer in socket.getaddrinfo(
            "all.api.radio-browser.info", 443, type=socket.SOCK_STREAM
        ):
            try:
                name = socket.gethostbyaddr(answer[4][0])[0].rstrip(".")
            except OSError:
                continue
            if re.fullmatch(r"[a-z0-9-]+\.api\.radio-browser\.info", name):
                self.host = "https://" + name
                return self.host
        raise ValueError("Radio Browser server discovery is unavailable")

    def search(self, provider="radio", name="", country="", tag=""):
        if provider not in {"radio", "open_mics"} or any(
            len(x) > 100 for x in (name, country, tag)
        ):
            raise ValueError("Choose radio or open_mics and filters up to 100 characters")
        key = (provider, name, country, tag)
        with self.lock:
            now = time.monotonic()
            cached = self.cache.get(key)
            if cached and now - cached[0] < 900:
                return {**copy.deepcopy(cached[1]), "cached": True}
            if now < self.next_request:
                raise HTTPException(429, "Wait a moment before another directory search")
            self.next_request = now + 2
            try:
                if provider == "open_mics":
                    rows = open_mics_search(self.fetcher, name, threading.Event(), limit=100)
                    rows = [
                        r
                        for r in rows
                        if country.lower() in " ".join(r["tags"]).lower()
                        and name.lower() in (r["title"] + " " + r["creator"]).lower()
                    ]
                else:
                    values = self.fetcher.json(
                        self.server()
                        + "/json/stations/search?"
                        + urlencode(
                            dict(
                                name=name,
                                country=country,
                                tag=tag,
                                hidebroken="true",
                                limit=100,
                                order="clickcount",
                                reverse="true",
                            )
                        )
                    )
                    rows = []
                    for row in values[:100]:
                        if row.get("hls") or row.get("codec", "").upper() not in {
                            "MP3",
                            "AAC",
                            "AAC+",
                            "OGG",
                            "OPUS",
                        }:
                            continue
                        try:
                            rows.append(
                                candidate(
                                    title=row["name"],
                                    page_url=row.get("homepage") or row["url_resolved"],
                                    audio_url=row["url_resolved"],
                                    provider="Radio Browser",
                                    creator=row.get("country"),
                                    tags=row.get("tags", "").split(","),
                                    catalog_id=row.get("stationuuid"),
                                    codec=row.get("codec"),
                                    last_successful_check=row.get("lastcheckoktime_iso8601"),
                                    country=row.get("country"),
                                    stream=True,
                                )
                            )
                        except (KeyError, ValueError):
                            continue
                result = dict(
                    results=rows,
                    cached=False,
                    retention="temp_only",
                    conditions="Review the source terms and declare permission before registration. Directory metadata does not grant recording or publication rights.",
                )
                if len(self.cache) >= 128:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = (now, result)
                return copy.deepcopy(result)
            except Exception:
                self.next_request = time.monotonic() + 30
                raise

    def played(self, source_ref):
        match = re.fullmatch(
            r"https://www.radio-browser.info/history/([a-f0-9-]{36})", source_ref or ""
        )
        if match:
            try:
                self.fetcher.json(self.server() + "/json/url/" + match[1])
            except (ValueError, OSError):
                pass


directory = Directory()

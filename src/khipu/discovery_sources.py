"""Audio discovery adapters; catalogue descriptions are attributed, not heard facts."""

from __future__ import annotations

import hashlib
import re
from html import unescape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import quote, urlencode, urljoin, urlsplit

from .discovery_fetch import public_url

AUDIO_EXTENSIONS = {
    ".wav",
    ".mp3",
    ".flac",
    ".ogg",
    ".oga",
    ".opus",
    ".m4a",
    ".aif",
    ".aiff",
    ".webm",
}


def text(value, limit=1200):
    if isinstance(value, list):
        value = "; ".join(str(v) for v in value)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", str(value or "")))).strip()[:limit]


def candidate(
    *,
    title,
    page_url,
    audio_url=None,
    provider,
    description="",
    tags=None,
    creator="",
    year="",
    license="",
    **extra,
):
    return dict(
        title=text(title, 250),
        page_url=public_url(page_url),
        audio_url=public_url(audio_url) if audio_url else None,
        provider=provider,
        description=text(description),
        tags=list(dict.fromkeys(text(t, 80) for t in (tags or []) if text(t, 80)))[:16],
        creator=text(creator, 200),
        year=text(year, 80),
        license=text(license, 300) or "Not supplied by this source",
        basis="Catalogue metadata; audio not yet listened to",
        **extra,
    )


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.in_title, self.description = "", False, ""
        self.audio, self.links = [], []
        self.current_link = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag in {"audio", "source"} and a.get("src"):
            self.audio.append((a["src"], a.get("title", "")))
        if tag == "meta":
            key = a.get("property") or a.get("name") or ""
            if key in {"og:audio", "og:audio:url", "og:audio:secure_url"} and a.get("content"):
                self.audio.append((a["content"], ""))
            if key in {"description", "og:description"}:
                self.description = a.get("content", "")
        if tag == "a" and a.get("href"):
            self.current_link = {"url": a["href"], "title": ""}
            self.links.append(self.current_link)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "a":
            self.current_link = None

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.current_link is not None:
            self.current_link["title"] += data


def archive_item(fetcher, identifier, cancel, *, limit=3):
    data = fetcher.json("https://archive.org/metadata/" + quote(identifier, safe=""), cancel=cancel)
    if data.get("is_dark") or data.get("metadata", {}).get("nodownload"):
        return []
    meta = data.get("metadata") or {}
    files = data.get("files") or []
    eligible = [
        f
        for f in files
        if PurePosixPath(f.get("name", "")).suffix.lower() in AUDIO_EXTENSIONS
        and f.get("private") not in {"true", "1", True}
    ]
    eligible.sort(
        key=lambda f: (
            not str(f.get("name", "")).lower().endswith(".mp3"),
            f.get("source") != "original",
        )
    )
    rows, names = [], set()
    for f in eligible:
        # Prefer a browser-friendly representation of each track, not every encoding.
        track = f.get("original") or f.get("name")
        stem = PurePosixPath(str(track)).stem
        if stem in names:
            continue
        names.add(stem)
        rows.append(
            candidate(
                title=f.get("title") or meta.get("title") or identifier,
                page_url="https://archive.org/details/" + quote(identifier, safe=""),
                audio_url="https://archive.org/download/"
                + quote(identifier, safe="")
                + "/"
                + quote(f["name"], safe="/"),
                provider="Internet Archive",
                description=meta.get("description"),
                tags=meta.get("subject")
                if isinstance(meta.get("subject"), list)
                else str(meta.get("subject") or "").split(";"),
                creator=meta.get("creator"),
                year=meta.get("year") or meta.get("date"),
                license=meta.get("licenseurl") or meta.get("rights"),
                catalog_id=identifier,
                filename=f["name"],
            )
        )
        if len(rows) >= limit:
            break
    if not rows:
        rows.append(
            candidate(
                title=meta.get("title") or identifier,
                page_url="https://archive.org/details/" + quote(identifier, safe=""),
                provider="Internet Archive",
                description=meta.get("description"),
            )
        )
    return rows


def archive_search(fetcher, query, cancel, limit=4):
    # Quote user terms to prevent metadata query syntax from overriding audio scope.
    terms = re.findall(r"[\w\-]+", query, re.UNICODE)[:18]
    if not terms:
        return []
    q = "mediatype:audio AND (" + " AND ".join('"' + t + '"' for t in terms) + ")"
    data = fetcher.json(
        "https://archive.org/advancedsearch.php?"
        + urlencode(
            {
                "q": q,
                "output": "json",
                "rows": limit,
                "fl[]": "identifier",
                "sort[]": "downloads desc",
            }
        ),
        cancel=cancel,
    )
    rows = []
    for item in data.get("response", {}).get("docs", [])[:limit]:
        if cancel.is_set():
            raise InterruptedError()
        rows.extend(archive_item(fetcher, item["identifier"], cancel, limit=2))
    return rows


def commons_search(fetcher, query, cancel, limit=6):
    data = fetcher.json(
        "https://commons.wikimedia.org/w/api.php?"
        + urlencode(
            {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": query + " filetype:audio",
                "gsrnamespace": 6,
                "gsrlimit": limit,
                "prop": "imageinfo",
                "iiprop": "url|mime|extmetadata",
                "formatversion": 2,
            }
        ),
        cancel=cancel,
    )
    rows = []
    for page in data.get("query", {}).get("pages", []):
        info = (page.get("imageinfo") or [{}])[0]
        if not info.get("url") or not (
            info.get("mime", "").startswith("audio/")
            or PurePosixPath(urlsplit(info["url"]).path).suffix.lower() in AUDIO_EXTENSIONS
        ):
            continue
        meta = info.get("extmetadata") or {}

        def val(key, meta=meta):
            return (meta.get(key) or {}).get("value", "")

        rows.append(
            candidate(
                title=page["title"].removeprefix("File:"),
                page_url=info.get("descriptionurl")
                or "https://commons.wikimedia.org/wiki/" + quote(page["title"]),
                audio_url=info["url"],
                provider="Wikimedia Commons",
                description=val("ImageDescription"),
                tags=val("Categories").split("|")[:12],
                creator=val("Artist"),
                year=val("DateTimeOriginal"),
                license=val("LicenseShortName") or val("LicenseUrl"),
            )
        )
    return rows


def inspect_link(fetcher, url, cancel):
    url = public_url(url)
    parsed = urlsplit(url)
    if parsed.hostname in {"archive.org", "www.archive.org"} and parsed.path.startswith(
        "/details/"
    ):
        return archive_item(fetcher, parsed.path.split("/")[2], cancel), []
    if PurePosixPath(parsed.path).suffix.lower() in AUDIO_EXTENSIONS:
        return [
            candidate(
                title=PurePosixPath(parsed.path).name,
                page_url=url,
                audio_url=url,
                provider=parsed.hostname,
            )
        ], []
    result = fetcher.get(url, limit=2 * 1024 * 1024, cancel=cancel)
    if result.content_type.startswith("audio/"):
        return [
            candidate(
                title=PurePosixPath(parsed.path).name or parsed.hostname,
                page_url=url,
                audio_url=result.url,
                provider=parsed.hostname,
            )
        ], []
    if result.content_type not in {"text/html", "application/xhtml+xml"}:
        raise ValueError("This link is neither a readable web page nor an audio source")
    parser = PageParser()
    parser.feed(result.data.decode("utf-8", errors="replace"))
    audio = [
        *parser.audio,
        *(
            (link["url"], link["title"])
            for link in parser.links
            if PurePosixPath(urlsplit(link["url"]).path).suffix.lower() in AUDIO_EXTENSIONS
        ),
    ]
    rows, seen = [], set()
    for href, title in audio:
        try:
            target = public_url(urljoin(result.url, href))
        except ValueError:
            continue
        if target in seen:
            continue
        seen.add(target)
        rows.append(
            candidate(
                title=title or parser.title or PurePosixPath(urlsplit(target).path).name,
                page_url=result.url,
                audio_url=target,
                provider=parsed.hostname,
                description=parser.description,
            )
        )
        if len(rows) == 8:
            break
    links = []
    for link in parser.links:
        try:
            target = public_url(urljoin(result.url, link["url"]))
        except ValueError:
            continue
        if target == result.url or target in seen:
            continue
        # Follow labelled source/collection links, not arbitrary navigation or the whole site.
        if re.search(
            r"audio|sound|music|record|archive|collection|listen|track",
            link["title"] + " " + urlsplit(target).path,
            re.I,
        ):
            links.append({"url": target, "title": text(link["title"], 150)})
        if len(links) == 4:
            break
    if not rows:
        rows.append(
            candidate(
                title=parser.title or parsed.hostname,
                page_url=result.url,
                provider=parsed.hostname,
                description=parser.description,
                linked_pages=links,
            )
        )
    return rows, links


def radio_search(fetcher, query, cancel, limit=6):
    rows = fetcher.json(
        "https://de1.api.radio-browser.info/json/stations/search?"
        + urlencode(
            {
                "name": query[:100],
                "hidebroken": "true",
                "limit": limit * 2,
                "order": "clickcount",
                "reverse": "true",
            }
        ),
        cancel=cancel,
    )
    if not rows:
        rows = fetcher.json(
            "https://de1.api.radio-browser.info/json/stations/search?"
            + urlencode(
                {
                    "tagList": query.split()[0] if query.split() else "ambient",
                    "hidebroken": "true",
                    "limit": limit * 2,
                    "order": "clickcount",
                    "reverse": "true",
                }
            ),
            cancel=cancel,
        )
    results = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.get("hls")
            or row.get("codec", "").upper() not in {"MP3", "AAC", "AAC+", "OGG", "OPUS"}
        ):
            continue
        try:
            url = public_url(row.get("url_resolved") or row.get("url"))
            results.append(
                candidate(
                    title=row["name"],
                    page_url=row.get("homepage") or url,
                    audio_url=url,
                    provider="Radio Browser",
                    description="Public radio stream · " + str(row.get("country") or ""),
                    tags=str(row.get("tags") or "").split(","),
                    creator=row.get("country"),
                    stream=True,
                    catalog_id=row.get("stationuuid"),
                    codec=row.get("codec"),
                )
            )
        except ValueError:
            continue
        if len(results) >= limit:
            break
    return results


def open_mics_search(fetcher, query, cancel, limit=6):
    """The same active-stream feed used by the public Locustream Soundmap."""
    rows = fetcher.json("https://locusonus.org/soundmap/list/active/json/name", cancel=cancel)
    terms = set(query.lower().split())
    rows.sort(
        key=lambda row: (
            -len(
                terms & set((str(row.get("name")) + " " + str(row.get("country"))).lower().split())
            ),
            hashlib.sha256((query + str(row.get("id"))).encode()).hexdigest(),
        )
    )
    results = []
    for row in rows:
        try:
            results.append(
                candidate(
                    title=row["name"],
                    page_url="https://locusonus.org/soundmap/",
                    audio_url=row["url"],
                    provider="Locus Sonus / Locustream",
                    description="Open microphone · "
                    + str(row.get("country") or row.get("city") or ""),
                    creator=row.get("credits") or row.get("artist"),
                    tags=[row.get("city"), row.get("country"), "live soundscape"],
                    stream=True,
                    catalog_id=row.get("id"),
                    license="Locus Sonus terms permit recording and adaptation with attribution; third-party rights remain the user's responsibility. https://locusonus.org/soundmap/policy/",
                )
            )
        except (ValueError, KeyError):
            continue
        if len(results) >= limit:
            break
    return results

"""The relay: a closed session's editorial publication, handed once to a receiver on this computer.

Khipu names no site. The owner runs a receiver at a loopback address of their choosing, and
that program alone knows where a session goes next. Turning the relay on is the owner's
standing decision for every session that closes while those settings hold: each hand-off writes
its own decision receipt, scoped to that session, whose authority names the relay settings and
their revision. The publication is the Station's (`station_publication`), under the grants, the
audio releases and the terms that already govern it; the relay's settings only narrow it.

Contracts: ``khipu/relay-settings/v1`` (the settings), ``khipu/relay/v1`` (what is sent),
``khipu/relay-state/v1`` (what the desk reads). This version hands a session once, as one final
part, when it closes; parts of a long session and live hand-offs are designed, not built.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Request

from .station_package import AUDIO_FILE_BYTES

LOGGER = logging.getLogger(__name__)
SETTINGS = "khipu/relay-settings/v1"
CONTRACT = "khipu/relay/v1"
STATE = "khipu/relay-state/v1"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
GIVE_UP_SECONDS = 24 * 3600
FIRST_PAUSE, LONGEST_PAUSE = 30, 3600
TIMEOUT = 30
BLOB = re.compile(r"^[0-9a-f]{64}$")
# One limit for a file of a hand-off, stated in the relay contract: the publication's own limit
# for a sound. The receiver and the site keep no larger blob.
BLOB_BYTES = AUDIO_FILE_BYTES
# How far before the newest session seen the next notice looks again, for a write that committed
# late; hand-offs already open are not opened twice.
NOTICE_OVERLAP_SECONDS = 60
AUDIO_CHOICES = {
    "radio": ("never",),
    "pools": ("as_folder", "never"),
    "remote": ("as_released", "never"),
    "inputs": ("as_session", "never"),
}
SWITCHES = ("chains", "accounts", "moves", "reports", "persons_notes")
DEFAULTS = {
    "contract": SETTINGS,
    "revision": 0,
    "enabled": False,
    "enabled_at": None,
    "address": None,
    "credential": None,
    "reviewer_group": None,
    "hand": {
        "chains": True,
        "accounts": True,
        "moves": True,
        "reports": True,
        "persons_notes": True,
        "audio": {
            "radio": "never",
            "pools": "as_folder",
            "remote": "as_released",
            "inputs": "as_session",
        },
    },
    "long_sessions": {"part_every_minutes": 60},
    "live": {"allowed": False, "ceiling_per_hour": 120, "ceiling_per_day": 1500},
}


class RelayError(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def now_iso(moment: float | None = None) -> str:
    value = datetime.fromtimestamp(time.time() if moment is None else moment, UTC)
    return value.isoformat().replace("+00:00", "Z")


def checked_address(raw) -> str:
    """A loopback HTTP address with a path; anything else is refused when saved."""
    if not isinstance(raw, str) or len(raw) > 300:
        raise RelayError(422, "address: http://127.0.0.1:<port>/<path>")
    parts = urlsplit(raw)
    try:
        port = parts.port
    except ValueError as exc:
        raise RelayError(422, "address: a port from 1 to 65535") from exc
    if parts.scheme != "http" or parts.hostname not in LOOPBACK:
        raise RelayError(
            422,
            "address: the relay hands only to this computer (http://127.0.0.1, ::1 or localhost)",
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        raise RelayError(422, "address: no user, query or fragment")
    if not port or not parts.path or parts.path == "/":
        raise RelayError(422, "address: a port and a path, such as http://127.0.0.1:5320/sessions")
    return raw.rstrip("/")


class RelaySettings:
    def __init__(self, root: Path, clock=time.time):
        self.root = Path(root)
        self.path = self.root / "settings.json"
        self.lock = threading.RLock()
        self.clock = clock

    def read(self) -> dict:
        with self.lock:
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stored = {}
            value = copy.deepcopy(DEFAULTS)
            if isinstance(stored, dict) and stored.get("contract") == SETTINGS:
                for key in (
                    "revision",
                    "enabled",
                    "enabled_at",
                    "address",
                    "credential",
                    "reviewer_group",
                ):
                    if key in stored:
                        value[key] = stored[key]
                for group in ("hand", "long_sessions", "live"):
                    if isinstance(stored.get(group), dict):
                        value[group].update(
                            {
                                k: v
                                for k, v in stored[group].items()
                                if k in value[group] and k != "audio"
                            }
                        )
                audio = (
                    (stored.get("hand") or {}).get("audio")
                    if isinstance(stored.get("hand"), dict)
                    else None
                )
                if isinstance(audio, dict):
                    value["hand"]["audio"].update(
                        {
                            k: v
                            for k, v in audio.items()
                            if k in AUDIO_CHOICES and v in AUDIO_CHOICES[k]
                        }
                    )
            value["hand"]["audio"]["radio"] = "never"
            return value

    def update(self, changes, expected_revision) -> dict:
        if not isinstance(changes, dict):
            raise RelayError(422, "Expected the relay settings to change")
        with self.lock:
            current = self.read()
            if type(expected_revision) is not int or expected_revision != current["revision"]:
                raise RelayError(
                    409, "The relay settings changed since they were read; reload them"
                )
            value = copy.deepcopy(current)
            for key, given in changes.items():
                if key == "enabled":
                    if not isinstance(given, bool):
                        raise RelayError(422, "enabled: true or false")
                    if given and not current["enabled"]:
                        value["enabled_at"] = now_iso(self.clock())
                    value["enabled"] = given
                elif key == "address":
                    value["address"] = None if given is None else checked_address(given)
                elif key == "credential":
                    if given is not None and (
                        not isinstance(given, dict)
                        or set(given) != {"keychain"}
                        or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", str(given["keychain"]))
                    ):
                        raise RelayError(
                            422,
                            "credential: {keychain: <the name of a Keychain item you made>}, never a value",
                        )
                    value["credential"] = given
                elif key == "reviewer_group":
                    if given is not None and (
                        not isinstance(given, str) or not 0 < len(given.strip()) <= 200
                    ):
                        raise RelayError(
                            422, "reviewer_group: an exact reviewer-group identity, or null"
                        )
                    value["reviewer_group"] = given
                elif key == "hand":
                    if not isinstance(given, dict):
                        raise RelayError(422, "hand: an object")
                    for name, choice in given.items():
                        if name in SWITCHES:
                            if not isinstance(choice, bool):
                                raise RelayError(422, f"hand.{name}: true or false")
                            value["hand"][name] = choice
                        elif name == "audio" and isinstance(choice, dict):
                            for kind, rule in choice.items():
                                if kind == "radio" and rule != "never":
                                    raise RelayError(
                                        422,
                                        "hand.audio.radio: a station's audio never leaves this computer",
                                    )
                                if kind not in AUDIO_CHOICES or rule not in AUDIO_CHOICES[kind]:
                                    raise RelayError(
                                        422,
                                        f"hand.audio.{kind}: one of "
                                        + ", ".join(AUDIO_CHOICES.get(kind, ())),
                                    )
                                value["hand"]["audio"][kind] = rule
                        else:
                            raise RelayError(422, f"Unknown hand setting: {name}")
                elif key == "long_sessions":
                    minutes = given.get("part_every_minutes") if isinstance(given, dict) else None
                    if (
                        set(given or {}) - {"part_every_minutes"}
                        or type(minutes) is not int
                        or not 15 <= minutes <= 1440
                    ):
                        raise RelayError(422, "long_sessions.part_every_minutes: 15 to 1440")
                    value["long_sessions"]["part_every_minutes"] = minutes
                elif key == "live":
                    if not isinstance(given, dict) or given.get("allowed") is True:
                        raise RelayError(
                            422, "live: this version hands a session once, when it closes"
                        )
                    if set(given) - {"allowed"}:
                        raise RelayError(422, "live: only allowed (false) in this version")
                else:
                    raise RelayError(422, f"Unknown relay setting: {key}")
            if value["enabled"] and not value["address"]:
                raise RelayError(422, "Set the receiver's address before turning the relay on")
            value["revision"] = current["revision"] + 1
            value["contract"] = SETTINGS
            self.root.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            os.chmod(temporary, 0o600)
            temporary.replace(self.path)
            return value


class Shape:
    """The relay's settings applied to one session's publication. Only ever narrows."""

    def __init__(self, settings: dict, session: dict):
        self.hand = settings["hand"]
        self.sources: dict[str, str] = {}
        for move in session.get("moves") or []:
            if isinstance(move, dict) and move.get("record"):
                self.sources[move["record"]] = str(move.get("source") or "")

    def settings(self, value: dict) -> dict:
        value = copy.deepcopy(value)
        content = value["content"]
        # A run's source label and a sound's title name a file as someone named it (a phone's
        # take, a folder's file): not among what the relay hands.
        content["source_labels"] = content["sound_titles"] = False
        if not self.hand["accounts"]:
            content["record_summaries"] = content["tags"] = False
        if not self.hand["reports"]:
            content["reports"] = False
        content["persons_notes"] = bool(content.get("persons_notes")) and self.hand["persons_notes"]
        return value

    def keep(self, event: dict) -> bool:
        if event.get("kind") == "session.move":
            return self.hand["moves"]
        if (event.get("subject") or {}).get("kind") == "session":
            return True
        return self.hand["chains"]

    def audio(self, event: dict) -> str | None:
        """A reason to leave this sound out, or None to let its release decide."""
        from .pools import folder_rule

        if (
            event.get("kind") == "sounding.rendered"
            or (event.get("facts") or {}).get("sound_role") == "output"
        ):
            return "a generated sound: a listening session hands none"
        records = (event.get("refs") or {}).get("records") or []
        sources = {self.sources.get(r) for r in records if isinstance(r, str)}
        if not sources or None in sources:
            return "no move of this session says where this sound came from"
        rules = self.hand["audio"]
        for source in sources:
            if source.startswith("radio:"):
                return "a station's audio never leaves this computer"
            if source.startswith("input:"):
                return "the computer's inputs: this version's orders never ask for their audio"
            if source.startswith("arrival:"):
                if rules["remote"] == "never":
                    return "the relay's settings hand no audio from the phone"
                continue
            if rules["pools"] == "never":
                return "the relay's settings hand no audio from pools"
            if folder_rule(source) != "audio":
                return "its folder's rule does not let its audio travel"
        return None


class Handoffs:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS handoffs (session TEXT, part INTEGER, payload TEXT, "
                "PRIMARY KEY (session, part))"
            )
            db.execute("CREATE TABLE IF NOT EXISTS receiver (id INTEGER PRIMARY KEY, payload TEXT)")

    def db(self):
        from .sqlite_util import connect

        db = connect(self.root / "relay.sqlite3", timeout=15, isolation_level=None)
        return _Closing(db)

    def get(self, session, part=0):
        with self.db() as db:
            row = db.execute(
                "SELECT payload FROM handoffs WHERE session=? AND part=?", (session, part)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, value):
        with self.lock, self.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO handoffs VALUES (?,?,?)",
                (value["session"], value["part"], json.dumps(value)),
            )

    def all(self, limit=200):
        with self.db() as db:
            rows = db.execute(
                "SELECT payload FROM handoffs "
                "ORDER BY coalesce(json_extract(payload, '$.closed_at'), '') DESC LIMIT ?",
                (max(0, int(limit)),),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def due(self, moment: float):
        """Pending hand-offs whose next attempt is due, read by SQLite rather than parsed in full."""
        with self.db() as db:
            rows = db.execute(
                "SELECT payload FROM handoffs WHERE json_extract(payload, '$.state') = 'pending' "
                "AND json_extract(payload, '$.next_epoch') <= ? "
                "ORDER BY json_extract(payload, '$.next_epoch')",
                (moment,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def receiver(self):
        with self.db() as db:
            row = db.execute("SELECT payload FROM receiver WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def heard_from(self, value):
        with self.lock, self.db() as db:
            db.execute("INSERT OR REPLACE INTO receiver VALUES (1, ?)", (json.dumps(value),))


class _Closing:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        self.db.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def keychain_token(name: str) -> str:
    """The bearer token in the Keychain item the owner named; it never touches a file."""
    try:
        answer = subprocess.run(
            ["security", "find-generic-password", "-s", name, "-w"],
            capture_output=True, text=True, timeout=10, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        raise RelayError(424, "The Keychain item the relay settings name cannot be read") from exc
    token = answer.stdout.strip()
    if answer.returncode != 0 or not token:
        raise RelayError(424, "The Keychain item the relay settings name cannot be read")
    return token


class RelayService:
    """Hands closed sessions to the receiver, once each, and keeps what happened."""

    def __init__(self, root: Path, workspace: Path, station, *, clock=time.time, producer=None,
                 send=None, token=keychain_token, workspace_public=None):  # fmt: skip
        self.root = Path(root)
        self.workspace = Path(workspace)
        self.station = station  # a callable answering the Station service
        self.settings = RelaySettings(self.root, clock=clock)
        self.handoffs = Handoffs(self.root)
        self.clock = clock
        self.producer = producer
        self.token = token
        self.workspace_public = workspace_public
        self.send = send or self._send
        self.lock = threading.RLock()
        # Guards a hand-off's read-modify-write between an attempt and the owner's hand, without
        # holding the owner's hand behind a receiver that is slow to answer.
        self.rows = threading.RLock()
        # (enabled_at, epoch) the next notice reads from
        self.cursor: tuple[str, float] | None = None
        self.thread = None
        self.halt = threading.Event()

    # -- what closed ------------------------------------------------------------------------

    def _sessions_db(self) -> Path:
        return self.workspace / "station" / "control" / "sessions.sqlite3"

    def _session(self, identifier):
        from .sqlite_util import readonly

        path = self._sessions_db()
        if not path.is_file():
            return None
        with readonly(path, timeout=5) as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT payload FROM sessions WHERE id=?", (identifier,)).fetchone()
            if not row:
                return None
            value = json.loads(row[0])
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_records'").fetchone():
                value["moves"] = [
                    dict(record=r, source=s)
                    for r, s in conn.execute(
                        "SELECT record,source FROM session_records WHERE session=? AND record IS NOT NULL ORDER BY seq",
                        (identifier,),
                    )
                ] or value.get("moves", [])
            return value

    def notice(self) -> int:
        """Sessions that closed since the relay was turned on and have no hand-off yet."""
        from .sqlite_util import readonly

        settings = self.settings.read()
        if not settings["enabled"] or not settings["enabled_at"]:
            return 0
        path = self._sessions_db()
        if not path.is_file():
            return 0
        since = datetime.fromisoformat(settings["enabled_at"].replace("Z", "+00:00")).timestamp()
        floor = since
        if self.cursor is not None and self.cursor[0] == settings["enabled_at"]:
            floor = max(since, self.cursor[1])
        # `updated` is compared as a time, not as text: "…:05Z" sorts after "…:05.5Z".
        with readonly(path, timeout=5) as conn:
            rows = conn.execute(
                "SELECT updated, payload FROM sessions WHERE julianday(updated) >= julianday(?) "
                "AND json_extract(payload, '$.state') = 'ended'",
                (now_iso(floor),),
            ).fetchall()
        added, newest = 0, None
        for updated, payload in rows:
            try:
                moment = datetime.fromisoformat(str(updated).replace("Z", "+00:00")).timestamp()
                newest = moment if newest is None else max(newest, moment)
            except ValueError:
                pass
            session = json.loads(payload)
            if session.get("state") != "ended" or (session.get("ended_epoch") or 0) < since:
                continue
            if self.handoffs.get(session["id"]) is not None:
                continue
            self._open(session, settings)
            added += 1
        if newest is not None:
            self.cursor = (settings["enabled_at"], max(floor, newest - NOTICE_OVERLAP_SECONDS))
        return added

    def _open(self, session, settings):
        private = (session.get("order") or {}).get("relay") == "private"
        moment = self.clock()
        value = dict(
            contract=STATE, session=session["id"], part=0, final=True,
            state="private" if private else "pending",
            reason="Marked private: nothing is handed" if private else None,
            closed_at=session.get("ended_at"), first_at=now_iso(moment), first_epoch=moment,
            next_epoch=moment, attempts=0, settings=settings, receipt=None, key=None,
            manifest_sha256=None, publication=None, updated_at=now_iso(moment),
        )  # fmt: skip
        self.handoffs.put(value)
        return value

    # -- handing ----------------------------------------------------------------------------

    def tick(self) -> list[dict]:
        """Notice closed sessions and try every hand-off that is due. Returns what was tried."""
        with self.lock:
            if not self.settings.read()["enabled"]:
                return []
            self.notice()
            return [self._attempt(value) for value in self.handoffs.due(self.clock())]

    def _attempt(self, value):
        moment = self.clock()
        asked = value.get("asked", 0)
        value["attempts"] += 1
        try:
            session = self._session(value["session"])
            if session is None:
                raise RelayError(404, "The session is no longer in this workspace")
            if (session.get("order") or {}).get("relay") == "private":
                value.update(state="private", reason="Marked private: nothing is handed")
                return self._settle(value, asked)
            directory = self._publication(value, session)
            manifest_bytes = (directory / "manifest.json").read_bytes()
            manifest = json.loads(manifest_bytes)
            value["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
            value["key"] = f"{value['session']}:{value['part']}:sha256:{value['manifest_sha256']}"
            answer = self._hand(value, manifest, directory)
            value.update(
                state="handed", receipt=answer["receipt"], reason=None,
                handed_at=now_iso(self.clock()), woven=answer["woven"],
                weave_reason=answer["weave_reason"],
            )  # fmt: skip
            self.handoffs.heard_from(dict(at=now_iso(self.clock()), answered=True, reason=None))
            saved = self._settle(value, asked)
            self.prune()
            return saved
        except RelayError as exc:
            self._later(value, exc.detail, moment)
        except Exception as exc:  # a defect or a refused publication: said, kept, tried again
            from .operations import safe_error

            self._later(value, safe_error(exc)[:300], moment)
        return self._settle(value, asked)

    def _settle(self, value, asked):
        """Save an attempt's result unless the owner handed the session again meanwhile: then the
        owner's settings and timing hold for a hand-off that is still to be made."""
        with self.rows:
            current = self.handoffs.get(value["session"], value["part"])
            if (
                current is not None
                and current.get("asked", 0) != asked
                and value["state"] in {"pending", "failed"}
            ):
                value.update(
                    state="pending", settings=current["settings"],
                    next_epoch=current["next_epoch"], asked=current["asked"],
                    reason=None,
                )  # fmt: skip
            return self._save(value)

    def _later(self, value, reason, moment):
        value["reason"] = reason
        if moment - value["first_epoch"] >= GIVE_UP_SECONDS:
            value["state"] = "failed"
            return
        pause = min(LONGEST_PAUSE, FIRST_PAUSE * 2 ** max(0, value["attempts"] - 1))
        value["next_epoch"] = moment + pause

    def _save(self, value):
        value["updated_at"] = now_iso(self.clock())
        self.handoffs.put(value)
        return value

    def _publication(self, value, session) -> Path:
        """The publication for this hand-off, written once, under its own decision receipt."""
        from . import station_publication as pub

        outbox = self.root / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        if value.get("publication"):
            directory = outbox / value["publication"]
            if directory.is_dir():
                pub.verify_publication(directory)
                return directory
        settings = value["settings"]
        service = self.station()
        key = "session:" + value["session"]
        shape = Shape(settings, session)
        group = settings.get("reviewer_group")
        proposal = pub.prepare(service, key, reviewer_group=group, include_audio=True, shape=shape)
        # The editorial check reads the wall clock, so the decision is dated by it too.
        moment = datetime.now(UTC)
        decision = {
            **proposal,
            "state": "approved",
            "decision_id": f"relay:{value['session']}:{value['part']}:settings-r{settings['revision']}",
            "authorized_by": "the owner, through the relay settings",
            "reviewer": "relay",
            "basis": (
                f"Relay settings revision {settings['revision']}, turned on at {settings['enabled_at']}: "
                "the owner's standing decision for every session that closes while they hold"
            ),
            "authorized_at": (moment - timedelta(seconds=1)).isoformat(),
            "expires_at": (moment + timedelta(hours=1)).isoformat(),
        }
        decision.pop("review", None)
        decisions = self.root / "decisions"
        decisions.mkdir(parents=True, exist_ok=True)
        stamp = moment.strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(4).hex()
        record = decisions / f"{value['session']}-{value['part']}-{stamp}.json"
        record.write_text(json.dumps(decision, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(record, 0o600)
        name = f"{value['session']}-{value['part']}-{stamp}"
        producer_value = self.producer() if self.producer else None
        pub.build(
            service, key, outbox / name, decision=decision, reviewer_group=group, include_audio=True,
            workspace=self.workspace_public() if self.workspace_public else None,
            producer_value=producer_value, shape=shape,
        )  # fmt: skip
        value["publication"] = name
        value["decision"] = record.name
        self._save(value)
        return outbox / name

    def _hand(self, value, manifest, directory: Path) -> dict:
        """Hand the publication; answers the receipt and whether the receiver says it was woven
        (``woven`` is None when the receiver does not say)."""
        settings = self.settings.read()
        address = value["settings"]["address"]
        if not settings["enabled"] or settings["address"] != address:
            raise RelayError(
                409, "The relay was turned off or its address changed; hand it again by hand"
            )
        headers = {"Content-Type": "application/json"}
        credential = value["settings"].get("credential")
        if credential:
            headers["Authorization"] = "Bearer " + self.token(credential["keychain"])
        files = {f["sha256"]: f["path"] for f in manifest["files"]}
        body = dict(contract=CONTRACT, session=value["session"],
                    part=dict(index=value["part"], final=value["final"]),
                    manifest=manifest, idempotency_key=value["key"])  # fmt: skip
        for _round in range(3):
            answer = self.send("POST", address, json.dumps(body).encode(), headers)
            if not isinstance(answer, dict) or answer.get("received") is not True:
                raise RelayError(502, "The receiver did not say it received the session")
            if isinstance(answer.get("receipt"), str) and answer["receipt"]:
                woven = answer.get("woven")
                woven = woven if isinstance(woven, bool) else None
                reason = answer.get("reason")
                return dict(
                    receipt=answer["receipt"][:200], woven=woven,
                    weave_reason=reason[:300] if woven is False and isinstance(reason, str) else None,
                )  # fmt: skip
            missing = answer.get("missing") or []
            if not isinstance(missing, list) or not missing:
                raise RelayError(502, "The receiver gave neither a receipt nor what it lacks")
            for raw in missing:
                sha = str(raw).removeprefix("sha256:")
                if not BLOB.fullmatch(sha) or sha not in files:
                    raise RelayError(
                        502, "The receiver asked for a blob this publication does not hold"
                    )
                if (directory / files[sha]).stat().st_size > BLOB_BYTES:
                    raise RelayError(413, "A file of this publication is over the relay's limit")
                data = (directory / files[sha]).read_bytes()
                if hashlib.sha256(data).hexdigest() != sha:
                    raise RelayError(500, "A blob changed on disk; nothing more is sent")
                blob_headers = {k: v for k, v in headers.items() if k != "Content-Type"}
                blob_headers["Content-Type"] = "application/octet-stream"
                self.send("PUT", f"{address}/blobs/{quote(sha)}", data, blob_headers)
        raise RelayError(502, "The receiver still lacks blobs after three rounds")

    def _send(self, method, url, data, headers):
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with _opener().open(request, timeout=TIMEOUT) as answer:
                text = answer.read(1024 * 1024)
        except urllib.error.HTTPError as exc:
            self.handoffs.heard_from(
                dict(at=now_iso(self.clock()), answered=True, reason=f"HTTP {exc.code}")
            )
            raise RelayError(502, f"The receiver answered {exc.code}") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            self.handoffs.heard_from(
                dict(at=now_iso(self.clock()), answered=False, reason="no answer")
            )
            raise RelayError(503, "The receiver is not there") from exc
        if method == "PUT":
            return None
        try:
            return json.loads(text)
        except ValueError:
            raise RelayError(502, "The receiver's answer is not JSON") from None

    # -- the owner's hand ---------------------------------------------------------------------

    def hand_again(self, session_id):
        """Hand a session now: a failed hand-off again, or one that closed while the relay was off,
        under the settings that hold now."""
        settings = self.settings.read()
        if not settings["enabled"]:
            raise RelayError(409, "Turn the relay on first")
        session = self._session(session_id)
        if session is None:
            raise RelayError(404, "No session has that id")
        if session.get("state") != "ended":
            raise RelayError(409, "Only a closed session is handed")
        with self.rows:
            value = self.handoffs.get(session_id)
            if value is not None and value["state"] in {"handed", "private"}:
                raise RelayError(409, f"This session is already {value['state']}")
            if value is not None and value["state"] == "pending":
                value["settings"] = settings
                value["next_epoch"] = self.clock()
                value["reason"] = None
                value["asked"] = value.get("asked", 0) + 1
                return self._save(value)
            moment = self.clock()
            fresh = self._open(session, settings)
            if value is not None:
                fresh["earlier"] = (value.get("earlier") or []) + [
                    {k: value.get(k) for k in ("state", "reason", "attempts", "first_at")}
                ]
                fresh["asked"] = value.get("asked", 0) + 1
            fresh["next_epoch"] = moment
            return self._save(fresh)

    def state(self) -> dict:
        settings = self.settings.read()
        rows = self.handoffs.all()
        keep = ("session", "part", "final", "state", "reason", "closed_at", "attempts", "receipt",
                "handed_at", "manifest_sha256", "first_at", "updated_at", "woven",
                "weave_reason")  # fmt: skip
        return dict(
            contract=STATE,
            settings=settings,
            receiver=self.handoffs.receiver(),
            handoffs=[
                {
                    **{k: r.get(k) for k in keep},
                    "settings_revision": (r.get("settings") or {}).get("revision"),
                }
                for r in rows
            ],
            not_built=[
                "Parts of a long session and live hand-offs: a session is handed once, when it closes.",
                "An order cannot yet ask for its input's audio, so the computer's inputs hand none.",
            ],
        )

    def prune(self, keep: int = 50):
        """Keep only the newest handed publications on disk; their manifests stay in the record."""
        outbox = self.root / "outbox"
        if not outbox.is_dir():
            return
        handed = [
            r
            for r in self.handoffs.all(limit=100000)
            if r["state"] == "handed" and r.get("publication")
        ]
        handed.sort(key=lambda r: r.get("handed_at") or r.get("closed_at") or "", reverse=True)
        resolved_outbox = outbox.resolve()
        for value in handed[keep:]:
            target = (outbox / value["publication"]).resolve()
            if target.is_relative_to(resolved_outbox) and target != resolved_outbox:
                shutil.rmtree(target, ignore_errors=True)

    # -- the worker ----------------------------------------------------------------------------

    def start(self, every: float = 5.0):
        if self.thread and self.thread.is_alive():
            return

        def loop():
            while not self.halt.wait(every):
                try:
                    self.tick()
                except Exception as exc:  # never let the worker die; the log says why
                    LOGGER.warning("The relay's tick failed (%s)", type(exc).__name__)

        self.thread = threading.Thread(target=loop, name="khipu-relay", daemon=True)
        self.thread.start()

    def stop(self):
        self.halt.set()


def build_router(station_service, *, workspace_context=None, identity=None):
    """``GET /api/owner/relay`` and the owner's settings and hand."""
    from .state_paths import station_path, station_root

    router = APIRouter(prefix="/api/owner/relay")
    holder: dict = {}
    lock = threading.Lock()

    def service() -> RelayService:
        with lock:
            if "service" not in holder:
                root, ws = station_path("relay"), station_root()
                if root is None or ws is None:
                    raise HTTPException(503, "Configure local storage before the relay")

                def producer():
                    from .station_publication import producer as committed

                    if identity is None:
                        return committed()
                    ident = identity()
                    return committed(ident["source_version"], ident["source_sha256"])

                holder["service"] = RelayService(
                    root, ws.parent, station_service, producer=producer,
                    workspace_public=workspace_context.public if workspace_context is not None else None,
                )  # fmt: skip
            return holder["service"]

    def refusing(function, *args):
        try:
            return function(*args)
        except RelayError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    def owner_only(request: Request):
        if request.headers.get("x-khipu-agent"):
            raise HTTPException(403, "The relay is the owner's")

    @router.get("")
    def state():
        return service().state()

    @router.put("/settings")
    async def settings(request: Request):
        import asyncio

        owner_only(request)
        try:
            value = await request.json()
        except ValueError as exc:
            raise HTTPException(400, "Expected JSON") from exc
        if not isinstance(value, dict):
            raise HTTPException(400, "Expected an object")
        return await asyncio.to_thread(
            refusing,
            service().settings.update,
            value.get("changes"),
            value.get("expected_revision"),
        )

    @router.post("/sessions/{identifier}/hand")
    def hand(identifier: str, request: Request):
        owner_only(request)
        if not re.fullmatch(r"ses_[a-f0-9]{24}", identifier):
            raise HTTPException(422, "A session id is ses_ and 24 hexadecimal digits")
        return refusing(service().hand_again, identifier)

    def start():
        try:
            service().start()
        except HTTPException:
            pass  # no local storage: nothing to hand, and the route says so

    def stop():
        if "service" in holder:
            holder["service"].stop()

    router.add_event_handler("startup", start)
    router.add_event_handler("shutdown", stop)
    router.relay_service = service
    return router

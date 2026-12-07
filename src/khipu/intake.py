"""Private receipt inbox for the public projection service, never an executor."""

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import wave
from contextlib import contextmanager
from pathlib import Path

from . import sqlite_util

MAX_BYTES = 4 * 1024 * 1024
AUDIO_TTL = 3600
RECEIPT_TTL = 7 * 86400
REVISION = "artifact-intake/v1"


class Refused(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def pcm_info(data):
    if not 44 <= len(data) <= MAX_BYTES:
        raise Refused("Choose a PCM WAV up to 4 MiB")
    try:
        with wave.open(io.BytesIO(data)) as wav:
            rate, channels, width, count = (
                wav.getframerate(),
                wav.getnchannels(),
                wav.getsampwidth(),
                wav.getnframes(),
            )
            if (
                wav.getcomptype() != "NONE"
                or width != 2
                or channels not in (1, 2)
                or not 8000 <= rate <= 96000
                or not 0 < count <= rate * 10
            ):
                raise Refused("Use 16-bit PCM WAV, 1–2 channels, 8–96 kHz, at most 10 seconds")
            if len(wav.readframes(count + 1)) != count * channels * width:
                raise Refused("WAV frame count does not match its payload")
            return dict(
                seconds=count / rate,
                sample_rate_hz=rate,
                channels=channels,
                encoding="PCM16 WAV",
            )
    except (wave.Error, EOFError, OSError) as exc:
        raise Refused("Unsupported or truncated PCM WAV") from exc


class Inbox:
    def __init__(self, root: Path, *, operator: str, contact: str, clock=time.time):
        if (
            not operator.strip()
            or not contact.strip()
            or len(operator) > 256
            or len(contact) > 1024
        ):
            raise ValueError("Intake requires a configured human operator and contact")
        self.root, self.operator, self.contact, self.clock = (
            root.resolve(),
            operator,
            contact,
            clock,
        )
        marker = self.root / ".artifact-intake-v1"
        if (
            self.root.exists()
            and any(self.root.iterdir())
            and (not marker.is_file() or marker.read_text() != REVISION)
        ):
            raise ValueError("Choose a new empty intake directory or an initialized artifact inbox")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not marker.exists():
            marker.write_text(REVISION)
        os.chmod(self.root, 0o700)
        (self.root / "audio").mkdir(mode=0o700, exist_ok=True)
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS receipts (
                id TEXT PRIMARY KEY, requester TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL,
                digest TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                content_expires REAL NOT NULL, text TEXT, result TEXT, UNIQUE(requester,kind,key));
                CREATE TABLE IF NOT EXISTS limits (subject TEXT NOT NULL, minute INTEGER NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(subject,minute));
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);""")
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES ('salt',?)",
                (secrets.token_hex(32),),
            )
        with self.db() as db:
            for key, value in (("operator", operator), ("contact", contact)):
                db.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, value))
                if (
                    db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()[0]
                    != value
                ):
                    raise ValueError("Use the inbox's configured human operator and contact")
        self.sweep()

    @contextmanager
    def db(self):
        # The rollback journal, not WAL: secure_delete overwrites a withdrawn delivery in place,
        # and a WAL file would keep its pages until the next checkpoint.
        db = sqlite_util.connect(
            self.root / "intake.sqlite", timeout=10, wal=False, isolation_level=""
        )
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def covenant(self):
        return dict(
            contract="listeningstackweb/artifact-covenant/v1",
            revision=REVISION,
            operator=self.operator,
            contact=self.contact,
            max_bytes=MAX_BYTES,
            max_seconds=10,
            encoding="PCM16 WAV, 1–2 channels, 8–96 kHz",
            audio_retention_seconds=AUDIO_TTL,
            owner_receipts="Content-free owner operation IDs follow the local owner journal policy; submitted content is excluded",
            receipt_retention_seconds=RECEIPT_TTL,
            appeal_retention_seconds=RECEIPT_TTL,
            permitted_use="One operator-approved session listening; no publication, training or permanent memory",
            processing="Local operator approval required; no automatic execution",
            withdrawal="Cancel with the private receipt credential; unfinished results are withheld",
            appeals="Acknowledged here; only the named human operator responds",
            analytics=False,
            rate_limit="60 requests/minute per transient network digest; 300/minute globally",
            rate_log_retention_seconds=120,
            max_active_sounds=20,
            max_receipts=1000,
            cleanup="Every 5 seconds while serving and before access; startup cleanup after downtime",
        )

    @staticmethod
    def requester(token):
        if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token):
            raise Refused("Use the private 256-bit receipt credential", 401)
        return hashlib.sha256(token.encode()).hexdigest()

    def rate(self, client):
        now = int(self.clock() // 60)
        with self.db() as db:
            salt = db.execute("SELECT value FROM settings WHERE key='salt'").fetchone()[0]
            subject = hmac.new(salt.encode(), client.encode(), hashlib.sha256).hexdigest()
            db.execute("DELETE FROM limits WHERE minute < ?", (now - 1,))
            for key, cap in ((subject, 60), ("global", 300)):
                row = db.execute(
                    "SELECT count FROM limits WHERE subject=? AND minute=?", (key, now)
                ).fetchone()
                if row and row[0] >= cap:
                    raise Refused("Request limit reached; retry after one minute", 429)
            for key in (subject, "global"):
                db.execute(
                    "INSERT INTO limits VALUES (?,?,1) ON CONFLICT(subject,minute) DO UPDATE SET count=count+1",
                    (key, now),
                )

    def sweep(self):
        now = self.clock()
        with self.db() as db:
            for row in db.execute(
                "SELECT id,kind,status,content_expires,expires FROM receipts"
            ).fetchall():
                if row["content_expires"] <= now:
                    (self.root / "audio" / (row["id"] + ".wav")).unlink(missing_ok=True)
                    db.execute(
                        "UPDATE receipts SET text=NULL,result=NULL,status=CASE WHEN status IN ('awaiting_operator','processing','complete','acknowledged','answered') THEN 'expired' ELSE status END WHERE id=?",
                        (row["id"],),
                    )
                if row["expires"] <= now:
                    db.execute("DELETE FROM receipts WHERE id=?", (row["id"],))
            db.execute("DELETE FROM limits WHERE minute < ?", (int(now // 60) - 1,))
            known = {row[0] + ".wav" for row in db.execute("SELECT id FROM receipts")}
            for file in (self.root / "audio").glob("*.wav"):
                if file.name not in known:
                    file.unlink()

    def admission(self, token, key, revision):
        requester = self.requester(token)
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key)
            or revision != REVISION
        ):
            raise Refused("Supply a fresh idempotency key and acknowledge the current covenant")
        return requester

    def submit(self, token, key, kind, payload, revision):
        requester = self.admission(token, key, revision)
        if kind == "sound":
            pcm_info(payload)
        elif kind == "appeal":
            if not isinstance(payload, bytes) or len(payload) > 8192:
                raise Refused("Appeal must be at most 8 KiB")
            try:
                if not payload.decode("utf-8").strip():
                    raise Refused("Write an appeal for the human operator")
            except UnicodeError as exc:
                raise Refused("Appeal must be UTF-8 text") from exc
        else:
            raise Refused("Unknown intake type")
        self.sweep()
        digest = hashlib.sha256(revision.encode() + b"\0" + payload).hexdigest()
        now = self.clock()
        with self.db() as db:
            old = db.execute(
                "SELECT * FROM receipts WHERE requester=? AND kind=? AND key=?",
                (requester, kind, key),
            ).fetchone()
            if old:
                if old["digest"] != digest:
                    raise Refused("Idempotency key already belongs to a different payload", 409)
                return self.public(old)
            if db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] >= 1000:
                raise Refused("Receipt capacity reached", 429)
            if kind == "sound" and len(list((self.root / "audio").glob("*.wav"))) >= 20:
                raise Refused("Sound storage is full", 429)
            if (
                kind == "sound"
                and db.execute(
                    "SELECT COUNT(*) FROM receipts WHERE kind='sound' AND status IN ('awaiting_operator','processing')"
                ).fetchone()[0]
                >= 20
            ):
                raise Refused("Sound inbox is full", 429)
            identifier = secrets.token_hex(16)
            status = "awaiting_operator" if kind == "sound" else "acknowledged"
            if kind == "sound":
                file = self.root / "audio" / (identifier + ".wav")
                with file.open("xb") as stream:
                    stream.write(payload)
                os.chmod(file, 0o600)
            db.execute(
                "INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    identifier,
                    requester,
                    key,
                    kind,
                    digest,
                    status,
                    now,
                    now + RECEIPT_TTL,
                    now + (AUDIO_TTL if kind == "sound" else RECEIPT_TTL),
                    payload.decode() if kind == "appeal" else None,
                ),
            )
            return self.public(
                db.execute("SELECT * FROM receipts WHERE id=?", (identifier,)).fetchone()
            )

    def public(self, row):
        result = dict(
            contract="listeningstackweb/intake-receipt/v1",
            id=row["id"],
            kind=row["kind"],
            status=row["status"],
            created_at=row["created"],
            expires_at=row["expires"],
            content_expires_at=row["content_expires"],
            covenant_revision=REVISION,
        )
        if row["result"]:
            result["result"] = json.loads(row["result"])
        return result

    def get(self, identifier, token, *, cancel=False):
        requester = self.requester(token)
        self.sweep()
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM receipts WHERE id=? AND requester=?",
                (identifier, requester),
            ).fetchone()
            if row is None:
                raise Refused("Receipt unavailable", 404)
            if cancel:
                db.execute(
                    "UPDATE receipts SET status='withdrawn',text=NULL,result=NULL WHERE id=?",
                    (identifier,),
                )
                (self.root / "audio" / (identifier + ".wav")).unlink(missing_ok=True)
                row = db.execute("SELECT * FROM receipts WHERE id=?", (identifier,)).fetchone()
            return self.public(row)

    def claim(self, identifier):
        self.sweep()
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM receipts WHERE id=? AND kind='sound'", (identifier,)
            ).fetchone()
            if row is None or row["status"] != "awaiting_operator":
                raise Refused(
                    "Only an awaiting sound can be approved; uncertain work is not retried",
                    409,
                )
            if db.execute("SELECT COUNT(*) FROM receipts WHERE status='processing'").fetchone()[0]:
                raise Refused("Another approved sound is processing", 409)
            db.execute("UPDATE receipts SET status='processing' WHERE id=?", (identifier,))
            return self.root / "audio" / (identifier + ".wav")

    def active(self, identifier):
        self.sweep()
        with self.db() as db:
            row = db.execute("SELECT status FROM receipts WHERE id=?", (identifier,)).fetchone()
            return row is not None and row[0] == "processing"

    def finish(self, identifier, status, result=None):
        self.sweep()
        with self.db() as db:
            db.execute(
                "UPDATE receipts SET status=?,result=? WHERE id=? AND status='processing'",
                (status, json.dumps(result) if result else None, identifier),
            )
            (self.root / "audio" / (identifier + ".wav")).unlink(missing_ok=True)

    def recover(self):
        with self.db() as db:
            db.execute(
                "UPDATE receipts SET status='uncertain',result=NULL WHERE status='processing'"
            )
        self.sweep()

    def answer(self, identifier, human, text):
        if human != self.operator or not 1 <= len(text.encode()) <= 8192:
            raise Refused("A bounded response attributed to the configured human is required")
        self.sweep()
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM receipts WHERE id=? AND kind='appeal' AND status='acknowledged'",
                (identifier,),
            ).fetchone()
            if not row:
                raise Refused("No pending appeal", 409)
            db.execute(
                "UPDATE receipts SET status='answered',text=NULL,result=? WHERE id=?",
                (json.dumps({"human_operator": human, "response": text}), identifier),
            )

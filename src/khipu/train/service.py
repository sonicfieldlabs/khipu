"""Bounded exploration: no direct model, shell, agenda, download or owner mutation."""

import asyncio
import contextvars
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException

from ..benchmark.imports import canonical
from .contracts import (
    AgentConfig,
    Budget,
    Recipe,
    Source,
)
from .dsp import probe, render
from .storage import safe, sha

ROLES = [
    dict(
        id="local_structured",
        available=True,
        provider="local_structured",
        revision="train-reference/v1",
        kind="deterministic_reference",
        reason="Attributed metadata reference; no neural inference",
    ),
    dict(
        id="hmm-0",
        available=False,
        provider="local_ecology",
        revision="qwen3.5-4b-4bit@0e7ffd5c629e",
        kind="reasoner",
        reason="Needs an admitted Train dialog task family; the local gateway serves planning, routing and inquiry only",
    ),
    dict(
        id="moss-instruct",
        available=False,
        provider="moss",
        revision="MOSS-Audio-4B-Instruct",
        kind="listener",
        reason="Needs Oida with the mac-mps profile, this model and the configured memory floor",
    ),
    dict(
        id="moss-thinking",
        available=False,
        provider="moss",
        revision="MOSS-Audio-4B-Thinking",
        kind="listener",
        reason="Not qualified as a Train child; L2 would need it beside MOSS Instruct",
    ),
]
RECIPES = [
    dict(
        id="l1",
        name="Procedural contrast",
        available=True,
        reason="PCM16 filtering/amplitude modulation; listening step remains unavailable",
    ),
    dict(
        id="l2",
        name="Many ears",
        available=False,
        reason="Multiple qualified listening roles required",
    ),
    dict(
        id="l3",
        name="Relistening",
        available=False,
        reason="Available only while the MOSS Instruct role is available",
    ),
    dict(
        id="l4",
        name="Inquiry branches",
        available=False,
        reason="Pinned reasoner and isolated child execution required",
    ),
    dict(
        id="l5",
        name="Sounding",
        available=False,
        reason="Generation plus listening parent/child path required",
    ),
]


def plain_parts(value):
    """Collection-relative path segments; no '.', '..', empty, absolute or backslash forms."""
    parts = value.split("/")
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or any(p in ("", ".", "..") for p in parts)
    ):
        raise HTTPException(422, "Intake paths are plain collection-relative names")
    return parts


# Read caches are scoped to one request; mutations and later requests recheck permissions.
_READ = contextvars.ContextVar("train_read", default=None)


MOSS = "MOSS-Audio-4B-Instruct"
# An unknown neural outcome holds further L3 starts until the earlier call cannot still run.
UNKNOWN_HOLD_SECONDS = 300
MAX_LISTEN_RESPONSE_BYTES = 2 * 1024 * 1024


def available_memory():
    out = subprocess.check_output(["vm_stat"], timeout=3, text=True)
    page = int(out.split("page size of ")[1].split(" ")[0])
    pages = {
        line.split(":")[0].strip(): int(line.split(":")[1].strip().rstrip("."))
        for line in out.splitlines()[1:]
        if ":" in line and line.split(":")[1].strip().rstrip(".").isdigit()
    }
    return page * sum(
        pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative")
    )


class Train:
    def __init__(self, store, corpus, owners=None):
        self.store, self.corpus_reader = store, corpus
        self.owners = dict(owners or {})
        self.instance = uuid4().hex
        # L1 attempts run on worker threads; one live attempt per workspace. A restart
        # leaves an unfinished attempt `interrupted` until it is explicitly reconciled.
        self.lock = threading.Lock()
        self.live = {}
        self.isolated_render = True

    def moss(self):
        """The listener's live identity, or 503 with the reason it is unavailable."""
        from ..source_inputs import _owner_request

        origin = self.owners.get("oida")
        floor = os.environ.get("KHIPU_TRAIN_MIN_MEMORY_BYTES", "")
        if not origin:
            raise HTTPException(503, "Oida is not configured for Khipu")
        if not floor.isdigit() or int(floor) < 1 << 30:
            raise HTTPException(503, "Configure KHIPU_TRAIN_MIN_MEMORY_BYTES (at least 1 GiB)")
        try:
            health = _owner_request(origin.rstrip("/"), "/health", timeout=3, response_limit=65536)
        except (HTTPException, ValueError):
            raise HTTPException(503, "Oida is not answering") from None
        engine = health.get("engine") or {}
        model = next(
            (m for m in engine.get("available_models") or [] if m.get("name") == MOSS), None
        )
        if health.get("profile") != "mac-mps" or model is None:
            raise HTTPException(503, f"Oida does not offer {MOSS} on the mac-mps profile")
        loaded = MOSS in json.dumps(engine.get("loaded_models") or [])
        try:
            memory = available_memory()
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            raise HTTPException(503, "Memory headroom cannot be read") from None
        if not loaded and memory < int(floor):
            raise HTTPException(503, "Memory headroom is below the configured floor")
        return dict(
            origin=origin,
            model_id=MOSS,
            model_selector=model.get("selector"),
            profile=health["profile"],
            oida_pid=health.get("pid"),
            loaded=loaded,
            available_memory=memory,
        )

    def _request_listening(self, origin, request, headers, deadline):
        """One bounded owner call; timeout cancels I/O, never implies owner cancellation."""
        import httpx

        async def send():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Listening deadline reached")
            async with asyncio.timeout(remaining):
                async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
                    async with client.stream(
                        "POST",
                        origin.rstrip("/") + "/listen-event",
                        json=request,
                        headers=headers,
                        timeout=remaining,
                    ) as response:
                        chunks, count = [], 0
                        async for chunk in response.aiter_bytes():
                            count += len(chunk)
                            if count > MAX_LISTEN_RESPONSE_BYTES:
                                raise httpx.ReadError(
                                    "Listening response exceeded its byte allowance"
                                )
                            chunks.append(chunk)
                        return httpx.Response(response.status_code, content=b"".join(chunks))

        return asyncio.run(send())

    def status(self):
        try:
            self.moss()
            listening = None
        except HTTPException as exc:
            listening = exc.detail
        roles = [
            dict(
                r,
                available=True,
                reason="Qualified Train child: Oida /listen-event, incognito, not stored",
            )
            if r["id"] == "moss-instruct" and listening is None
            else dict(r, reason=f"{r['reason']} ({listening})")
            if r["id"] == "moss-instruct"
            else r
            for r in ROLES
        ]
        recipes = [
            dict(
                r,
                available=True,
                reason="One MOSS Instruct pass over the retained file; account kept on the volume",
            )
            if r["id"] == "l3" and listening is None
            else r
            for r in RECIPES
        ]
        storage = self.store.status()
        recovery = []
        if storage["state"] == "ready":
            with self.one_read():
                ledger = self._ledger(self._rows())
                for attempt in ledger["attempts"]:
                    if attempt["id"] not in ledger["receipts"]:
                        view = self._operational_view(attempt, ledger)
                        if view.get("content_state") == "withheld":
                            recovery.append(view)
        return dict(
            contract="khipu/train-status/v1",
            workspace=self.store.workspace,
            storage=storage,
            recovery=recovery,
            roles=roles,
            recipes=recipes,
            training_enabled=False,
            evaluation_enabled=False,
            scheduling_enabled=False,
            external_spending_usd=0,
            encrypted_store_required=True,
        )

    @contextmanager
    def one_read(self):
        if _READ.get() is not None:
            yield
            return
        token = _READ.set({})
        try:
            with self.store.operation():
                yield
        finally:
            _READ.reset(token)

    def _rows(self):
        memo = _READ.get()
        if memo is None:
            return self.store.all()
        if "rows" not in memo:
            memo["rows"] = self.store.all()
        return memo["rows"]

    def _activity(self, seconds=10):
        memo = _READ.get()
        if memo is not None and "activity" in memo:
            return memo["activity"]
        # The owner-corpus read is single-flight (429 while another runs); a running cycle
        # re-checks permissions, so Train waits briefly rather than failing its own reads.
        deadline = time.monotonic() + seconds
        while True:
            try:
                value = self.corpus_reader.activity(limit=1000)
                break
            except HTTPException as exc:
                if exc.status_code != 429 or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        if memo is not None:
            memo["activity"] = value
        return value

    def _get(self, identifier):
        memo = _READ.get()
        if memo is None:
            return self.store.get(identifier)
        if "index" not in memo:
            memo["index"] = {r["id"]: r for r in self._rows()}
        row = memo["index"].get(identifier)
        if row is None:
            raise HTTPException(404, "Train record unavailable")
        return row

    def policy(self):
        memo = _READ.get()
        if memo is not None and "policy" in memo:
            return memo["policy"]
        rows = self._rows()
        sources, families = {}, {}
        for row in sorted(rows, key=lambda r: (r["created_at"], r["id"])):
            if row["kind"] == "source":
                sources[row["body"]["key"]] = row["body"]
            if row["kind"] == "family-registry":
                families[row["body"]["family"]] = row["body"]
        if memo is not None:
            memo["policy"] = (sources, families)
        return sources, families

    def allowed(self, keys, *, copying=False):
        memo = _READ.get()
        cache_key = (frozenset(keys), copying)
        if memo is not None and cache_key in memo.setdefault("allowed", {}):
            return memo["allowed"][cache_key]
        sources, families = self.policy()
        visited, active = set(), set()

        def visit(key):
            if key in active:
                raise HTTPException(409, "Train source lineage contains a cycle")
            if key in visited:
                return
            source = sources.get(key)
            if (
                not source
                or not source["explore_allowed"]
                or source["restricted"]
                or source["split"] == "reserved"
                or families.get(source["family"], {}).get("reserved")
            ):
                raise HTTPException(
                    403, "Source is reserved, restricted or lacks an exploration grant"
                )
            if copying and not source["copy_allowed"]:
                raise HTTPException(403, "Source lacks permission for a Train payload copy")
            if source["expires_at"] and datetime.fromisoformat(
                source["expires_at"].replace("Z", "+00:00")
            ) <= datetime.now(UTC):
                raise HTTPException(403, "Source grant expired")
            active.add(key)
            for parent in source["parents"]:
                visit(parent)
            active.remove(key)
            visited.add(key)

        for key in keys:
            visit(key)
        # Current owner visibility is rechecked through the existing corpus reader.
        current = self._activity()
        live = {r["key"]: r["sha256"] for r in current["rows"]}
        for key in visited:
            if sources[key]["audio_path"] is None and (
                key not in live or live[key] != sources[key]["receipt_sha256"]
            ):
                raise HTTPException(403, "Linked owner evidence is absent or withheld")
        if memo is not None:
            memo["allowed"][cache_key] = sources
        return sources

    def corpus(self):
        data = self._activity()
        ready = self.store.status()["state"] == "ready"
        sources, families = self.policy() if ready else ({}, {})
        rows, withheld = [], 0
        for row in data["rows"]:
            grant = sources.get(row["key"])
            if grant and (
                grant["split"] == "reserved" or families.get(grant["family"], {}).get("reserved")
            ):
                withheld += 1
                continue
            rows.append(
                dict(
                    key=row["key"],
                    source=row["source"],
                    kind=row["kind"],
                    status=row["status"],
                    sha256=row["sha256"],
                    family=grant["family"] if grant else None,
                    exposure="historical_exploration",
                    exploration="requires_grant" if not grant else "check_current_grant",
                    future_use="unassessed_not_trainable",
                    history_url="/history",
                )
            )
        # Intake items are not model-visible until their source policy passes.
        intake = [
            dict(
                key=k,
                source="intake",
                kind="audio",
                status="retained",
                sha256=v["audio_sha256"],
                family=v["family"],
                exposure="not_assessed",
                exploration="check_current_grant",
                future_use="unassessed_not_trainable",
                history_url=None,
            )
            for k, v in sources.items()
            if v["audio_path"]
            and v["split"] != "reserved"
            and not families.get(v["family"], {}).get("reserved")
        ]
        return dict(
            contract="khipu/train-corpus/v1",
            workspace=self.store.workspace,
            rows=rows + intake,
            coverage=data["coverage"],
            withheld=withheld,
            total=len(rows) + len(intake),
            trainable=False,
            retained_audio_bytes=None,
            source_families=len({r["family"] for r in rows + intake if r["family"]}),
            storage=self.store.status(),
        )

    def save_source(self, value, key):
        body = value.model_dump()
        if not value.audio_path:
            current = {r["key"]: r["sha256"] for r in self._activity()["rows"]}
            if value.receipt_sha256 and current.get(value.key) != value.receipt_sha256:
                raise HTTPException(409, "Owner receipt changed before permission binding")
            body["receipt_sha256"] = current.get(value.key)
        if bool(value.audio_path) != bool(value.audio_sha256):
            raise HTTPException(422, "Audio path and byte hash must be bound together")
        with self.store.writer():
            sources, families = self.policy()
            if value.key in value.parents:
                raise HTTPException(409, "A source cannot parent itself")
            for parent in value.parents:
                if (
                    parent not in sources
                    or sources[parent]["family"] != value.family
                    or sources[parent]["split"] != value.split
                ):
                    raise HTTPException(
                        409,
                        "Content parents must share family and split; mixed lineage is quarantined",
                    )
            prior = sources.get(value.key)
            if prior and (
                prior["family"] != value.family
                or prior["split"] != value.split
                or prior["audio_sha256"] != value.audio_sha256
                or prior["audio_path"] != value.audio_path
                or prior["parents"] != value.parents
            ):
                raise HTTPException(
                    409, "Frozen source lineage cannot be reassigned; introduce a new source"
                )
            if value.audio_sha256 and any(
                other["audio_sha256"] == value.audio_sha256 and other_key != value.key
                for other_key, other in sources.items()
            ):
                raise HTTPException(409, "Duplicate audio renditions require intake review")
            if value.audio_path:
                data = self.input_audio(value)
                probe(data)
            return self.store.append("source", body, key, body)

    def input_audio(self, source):
        source = source if isinstance(source, Source) else Source.model_validate(source)
        if not source.audio_path:
            raise HTTPException(409, "No retained PCM input is bound to this source")
        plain_parts(source.audio_path)
        root = self.store.volume.check(self.store.owner_root)
        intake = safe(root.parent, "intake")
        path = safe(intake, source.audio_path)
        if not path.is_file() or path.stat().st_size > 16777216:
            raise HTTPException(409, "Retained input is missing or exceeds the allowance")
        data = path.read_bytes()
        if sha(data) != source.audio_sha256:
            raise HTTPException(409, "Retained input changed")
        self.store.root()
        return data

    def intake(self, collection, assets, key):
        # Read-only to user files; every registered item has an explicit human declaration.
        if len(assets) > 100:
            raise HTTPException(413, "Intake admits at most 100 items per action")
        checked = []
        for item in assets:
            value = Source.model_validate(item)
            parts = plain_parts(value.audio_path or "")
            if len(parts) < 2 or parts[0] != collection:
                raise HTTPException(422, "Intake paths must belong to the named collection")
            info, _ = probe(self.input_audio(value))
            checked.append((value, info))
        hashes = [v.audio_sha256 for v, _ in checked]
        if len(hashes) != len(set(hashes)):
            raise HTTPException(409, "Duplicate audio renditions require intake review")
        result = [self.save_source(v, key + ":" + str(i)) for i, (v, _) in enumerate(checked)]
        groups = {v.family for v, _ in checked}
        reserved = {v.family for v, _ in checked if v.split == "reserved"}
        return dict(
            accepted=len(result),
            items=[dict(id=r["id"], probe=i) for r, (_, i) in zip(result, checked, strict=True)],
            families=len(groups),
            reserved_families=len(reserved),
            reserved_share=len(reserved) / len(groups) if groups else None,
            limitations=[
                "Family assignments and rights declarations require human review; perceptual duplicate detection is not claimed",
                "Future evaluation needs at least 15% protected independent families; no future training grant is created",
            ],
        )

    def family(self, value, key):
        with self.store.writer():
            return self.store.append("family-registry", value.model_dump(), key, value.model_dump())

    def visible(self, row):
        with self.one_read():
            checked = _READ.get().setdefault("visible", set())
            active, pending = set(), [(row, False)]
            while pending:
                current, finished = pending.pop()
                identifier = current["id"]
                if finished:
                    active.remove(identifier)
                    checked.add(identifier)
                    continue
                if identifier in checked:
                    continue
                if identifier in active:
                    raise HTTPException(409, "Train record lineage contains a cycle")
                sources = self.allowed(current["sources"])
                if any(
                    current.get("source_bindings", {}).get(key) != sha(canonical(sources[key]))
                    for key in current["sources"]
                ):
                    raise HTTPException(
                        403, "Source identity or grant changed; derived content is withheld"
                    )
                active.add(identifier)
                pending.append((current, True))
                pending.extend(
                    (self._get(parent), False) for parent in reversed(current["parents"])
                )
            return row

    def records(self, kind=None):
        with self.one_read():
            return self._records(kind)

    def _records(self, kind):
        rows, withheld = [], 0
        everything = self._rows()
        ledger = self._ledger(everything)
        for row in (r for r in everything if kind is None or r["kind"] == kind):
            if row["kind"] in {"source", "family-registry"}:
                continue
            try:
                checked = self.visible(row)
                if (
                    row["kind"] == "session"
                    and row["body"]["state"] == "active"
                    and row["body"]["instance"] != self.instance
                ):
                    checked = dict(
                        row,
                        body=dict(
                            row["body"], state="stopped", stop_reason="restart_resume_required"
                        ),
                    )
                if row["kind"] == "cycle-attempt":
                    checked = self.attempt_view(checked, ledger)
                rows.append(checked)
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                withheld += 1
        return dict(
            rows=sorted(rows, key=lambda r: (r["created_at"], r["id"]), reverse=True)[:100],
            withheld=withheld,
            total=len(rows),
            workspace=self.store.workspace,
        )

    def detail(self, identifier):
        with self.one_read():
            return self._detail(identifier)

    def _detail(self, identifier):
        row = self._get(identifier)
        if row["kind"] in {"source", "family-registry"}:
            raise HTTPException(403, "Policy records are not exploration content")
        row = self.visible(row)
        if row["kind"] == "cycle-attempt":
            return self.attempt_view(row, self._ledger(self._rows()))
        if (
            row["kind"] == "session"
            and row["body"]["state"] == "active"
            and row["body"]["instance"] != self.instance
        ):
            return dict(
                row, body=dict(row["body"], state="stopped", stop_reason="restart_resume_required")
            )
        return row

    def start(self, value, key):
        if len(set(value.sources)) != len(value.sources) or any(
            len(k) != 64 for k in value.sources
        ):
            raise HTTPException(422, "Source scope must contain unique receipt keys")
        if value.agent != "local_structured":
            raise HTTPException(503, next(r["reason"] for r in ROLES if r["id"] == value.agent))
        with self.store.writer():
            self.allowed(value.sources, copying=True)
            config = AgentConfig(
                name="local_structured",
                provider="local_structured",
                model_revision="train-reference/v1",
                prompt="Describe only declared receipt metadata. Attribute every observation. Never infer acoustic events or permissions.",
                tools=["read", "propose"],
                decoding="deterministic",
                qualification="deterministic_reference",
            )
            pin = self.store.append(
                "agent-config", config.model_dump(), key + ":config", config.model_dump()
            )
            body = dict(
                **value.model_dump(),
                logical_id=sha(key.encode()),
                state="active",
                turns=[],
                used_turns=0,
                used_calls=0,
                dialog_bytes=0,
                started_at=datetime.now(UTC).isoformat(),
                configuration=pin["id"],
                instance=self.instance,
                stop_reason=None,
            )
            return self.store.append(
                "session", body, key, value.model_dump(), sources=value.sources, parents=[pin["id"]]
            )

    def latest_session(self, identifier):
        original = self.detail(identifier)
        if original["kind"] != "session":
            raise HTTPException(422, "Choose a session")
        return max(
            (
                r
                for r in self.store.all("session")
                if r["body"]["logical_id"] == original["body"]["logical_id"]
            ),
            key=lambda r: (r["created_at"], r["id"]),
        )

    def dialog(self, identifier, text, key):
        with self.store.writer():
            old = self.latest_session(identifier)
            self.visible(old)
            prior = self.store.replay_key(key, dict(session=old["body"]["logical_id"], text=text))
            if prior:
                return self.visible(prior)
            body = json.loads(json.dumps(old["body"]))
            budget = Budget.model_validate(body["budget"])
            if body["instance"] != self.instance or body["state"] != "active":
                raise HTTPException(409, "Resume the session explicitly before another turn")
            self.allowed(old["sources"], copying=True)
            if body["used_turns"] + 2 > budget.turns:
                raise HTTPException(409, "Session turn allowance exhausted")
            # This reference produces no model interpretation, tool call or acoustic claim.
            english = f"Metadata reference: {len(old['sources'])} permitted source references. This question is retained for review; no acoustic inference was made."
            spanish = f"Referencia de metadatos: {len(old['sources'])} fuentes permitidas. La pregunta queda para revisión; no se hizo inferencia acústica."
            answer = english if body["language"] == "en" else spanish
            written = len(text.encode()) + len(answer.encode())
            if body["dialog_bytes"] + written > budget.bytes:
                raise HTTPException(409, "Session dialog byte allowance exhausted")
            elapsed = (
                datetime.now(UTC) - datetime.fromisoformat(body["started_at"])
            ).total_seconds()
            if elapsed > budget.seconds:
                raise HTTPException(409, "Session time allowance expired")
            repeated = any(
                t["author"] == "human" and t["text"].strip().casefold() == text.strip().casefold()
                for t in body["turns"]
            )
            body["turns"].extend(
                [
                    dict(author="human", text=text, evidence=old["sources"], ladder="interpreted"),
                    dict(
                        author="local_structured",
                        text=answer,
                        evidence=old["sources"],
                        ladder="undetermined",
                        configuration=body["configuration"],
                    ),
                ]
            )
            body["used_turns"] += 2
            body["dialog_bytes"] += written
            if body["used_turns"] >= budget.turns:
                body.update(state="stopped", stop_reason="turn_budget")
            elif repeated:
                body.update(state="stopped", stop_reason="no_new_evidence")
            return self.store.append(
                "session",
                body,
                key,
                dict(session=body["logical_id"], text=text),
                sources=old["sources"],
                parents=[old["id"]],
            )

    def session_state(self, identifier, state, key):
        with self.store.writer():
            old = self.latest_session(identifier)
            self.visible(old)
            body = dict(old["body"])
            if state == "active":
                budget = Budget.model_validate(body["budget"])
                if (
                    body["used_turns"] >= budget.turns
                    or (
                        datetime.now(UTC) - datetime.fromisoformat(body["started_at"])
                    ).total_seconds()
                    > budget.seconds
                ):
                    raise HTTPException(409, "Remaining session budget cannot be reset on resume")
            body.update(
                state=state,
                instance=self.instance,
                stop_reason="user_cancel" if state == "cancelled" else "user_resume",
            )
            return self.store.append(
                "session",
                body,
                key,
                dict(session=body["logical_id"], state=state),
                sources=old["sources"],
                parents=[old["id"]],
            )

    def idea(self, value, key):
        with self.store.writer():
            self.allowed(value.sources, copying=True)
            parents = []
            if value.supersedes:
                old = self.detail(value.supersedes)
                if old["kind"] != "idea" or old["sources"] != value.sources:
                    raise HTTPException(409, "Idea revision must retain its original source scope")
                parents = [old["id"]]
            return self.store.append(
                "idea",
                value.model_dump(),
                key,
                value.model_dump(),
                sources=value.sources,
                parents=parents,
            )

    def recipe(self, value, key):
        with self.store.writer():
            self.allowed([value.source], copying=True)
            return self.store.append(
                "cycle-recipe", value.model_dump(), key, value.model_dump(), sources=[value.source]
            )

    def cycle(self, identifier, key):
        """Start a frozen recipe. L1 runs as an attempt off the request thread; others record
        `not_executed` at once. A replayed key returns the original record and starts nothing."""
        with self.store.writer():
            recipe_row = self.detail(identifier)
            if recipe_row["kind"] != "cycle-recipe":
                raise HTTPException(422, "Choose a cycle recipe")
            recipe = Recipe.model_validate(recipe_row["body"])
            request = dict(recipe=identifier)
            prior = self.store.replay_key(key, request)
            if prior:
                prior = self.visible(prior)
                return self.attempt_view(prior) if prior["kind"] == "cycle-attempt" else prior
            self.allowed([recipe.source], copying=True)
            if recipe.recipe == "l3":
                self.moss()
                if recipe.budget.calls < 1:
                    raise HTTPException(422, "L3 needs at least one model call in its budget")
            if recipe.recipe not in {"l1", "l3"}:
                body = self._receipt(
                    identifier,
                    recipe.source,
                    "not_executed",
                    next(r["reason"] for r in RECIPES if r["id"] == recipe.recipe),
                )
                return self.store.append(
                    "cycle-receipt",
                    body,
                    key,
                    request,
                    sources=[recipe.source],
                    parents=[identifier],
                )
            ledger = self._ledger()
            for attempt in ledger["attempts"]:
                if attempt["id"] in ledger["receipts"]:
                    continue
                if self._live(attempt["id"]):
                    raise HTTPException(
                        409, "Another Train cycle is running; cancel it or let it finish"
                    )
                raise HTTPException(
                    409, "An interrupted Train cycle awaits reconciliation before another start"
                )
            if recipe.recipe == "l3":
                held = [
                    a
                    for a in ledger["attempts"]
                    if ledger["receipts"][a["id"]]["body"]["state"] == "unknown"
                    and datetime.fromisoformat(a["body"]["deadline_at"])
                    + timedelta(seconds=UNKNOWN_HOLD_SECONDS)
                    > datetime.now(UTC)
                ]
                if held:
                    raise HTTPException(
                        409,
                        "An earlier listening call has an unknown outcome and may still run; wait",
                    )
            earlier = [
                a
                for a in ledger["attempts"]
                if a["body"]["recipe_id"] == identifier
                and ledger["receipts"][a["id"]]["body"]["state"] != "completed"
            ]
            retry_of = (
                max(earlier, key=lambda a: (a["created_at"], a["id"]))["id"] if earlier else None
            )
            now = datetime.now(UTC)
            body = dict(
                recipe_id=identifier,
                source=recipe.source,
                logical_id=sha(key.encode()),
                instance=self.instance,
                deadline_at=(now + timedelta(seconds=recipe.budget.seconds)).isoformat(),
                seconds=recipe.budget.seconds,
                retry_of=retry_of,
            )
            attempt = self.store.append(
                "cycle-attempt",
                body,
                key,
                request,
                sources=[recipe.source],
                parents=[identifier, *([retry_of] if retry_of else [])],
            )
            cancel = threading.Event()
            live = dict(cancel=cancel, reason=None, started=time.monotonic())
            live["thread"] = threading.Thread(
                target=self._listen if recipe.recipe == "l3" else self._run,
                args=(attempt, recipe, key, live),
                name=f"train-cycle-{attempt['id'][:12]}",
                daemon=True,
            )
            with self.lock:
                self.live[attempt["id"]] = live
            live["thread"].start()
            return self.attempt_view(attempt)

    @staticmethod
    def _receipt(
        recipe_id,
        source,
        state,
        reason,
        *,
        elapsed=0.0,
        output=None,
        tie=None,
        measurements=None,
        calls=0,
        listened=False,
    ):
        return dict(
            recipe_id=recipe_id,
            source=source,
            state=state,
            physical_model_calls=calls,
            elapsed_seconds=elapsed,
            written_bytes=len(output) if output and tie else 0,
            outcome=tie,
            reason=reason[:500],
            measurements=measurements,
            full_listening_cycle_complete=listened,
        )

    def _run(self, attempt, recipe, key, live):
        """Worker: render, then commit tie and receipt; every exit leaves a terminal receipt
        unless the volume itself is gone, which leaves the attempt for explicit reconciliation."""
        identifier, attempt_id = attempt["body"]["recipe_id"], attempt["id"]
        deadline = live["started"] + recipe.budget.seconds
        cancel = live["cancel"]
        output = measurements = None
        try:
            try:
                sources = self._allowed_retry([recipe.source])
                data = self.input_audio(sources[recipe.source])
                output, measurements = self._render(data, recipe, live, deadline)
                if len(output) > recipe.budget.bytes:
                    raise HTTPException(409, "Cycle byte allowance exhausted")

                def commit():
                    self._allowed_retry([recipe.source])
                    with self.lock:
                        if time.monotonic() >= deadline:
                            raise HTTPException(409, "Time allowance exhausted; outcome discarded")
                        if cancel.is_set():
                            raise HTTPException(409, "Cycle cancelled")
                        blob = self.store.object(output)
                        tie = dict(
                            sources=[recipe.source],
                            recipe_id=identifier,
                            input_sha256=sha(data),
                            output_sha256=blob,
                            origin="procedural",
                            support="measured",
                            label_status="unreviewed",
                            measured_rms_delta=measurements["rms_delta"],
                            supersedes=None,
                        )
                        tie_row = self.store.append(
                            "tie",
                            tie,
                            key + ":tie",
                            tie,
                            sources=[recipe.source],
                            parents=[identifier, attempt_id],
                        )
                        body = self._receipt(
                            identifier,
                            recipe.source,
                            "completed",
                            "Procedural transform completed; listener step is unqualified and was not executed",
                            elapsed=time.monotonic() - live["started"],
                            output=output,
                            tie=tie_row["id"],
                            measurements=measurements,
                        )
                        return self.store.append(
                            "cycle-receipt",
                            body,
                            key + ":receipt",
                            dict(attempt=attempt_id),
                            sources=[recipe.source],
                            parents=[identifier, attempt_id, tie_row["id"]],
                        )

                self._with_writer(commit)
                return
            except HTTPException as exc:
                if cancel.is_set():
                    state, reason = (
                        "cancelled",
                        (
                            "Cancelled by transport stop"
                            if live["reason"] == "transport"
                            else "Cancelled by the user"
                        )
                        + "; no outcome was committed",
                    )
                elif time.monotonic() > deadline:
                    state, reason = (
                        "cancelled",
                        "Time allowance exhausted; no outcome was committed",
                    )
                else:
                    state, reason = "failed", f"{exc.detail}; no outcome was committed"
            except Exception as exc:  # noqa: BLE001 - every exit is recorded
                state, reason = (
                    "failed",
                    f"Unexpected {type(exc).__name__}; no outcome was committed",
                )
            body = self._receipt(
                identifier, recipe.source, state, reason, elapsed=time.monotonic() - live["started"]
            )
            self._with_writer(
                lambda: self.store.append(
                    "cycle-receipt",
                    body,
                    key + ":receipt",
                    dict(attempt=attempt_id),
                    sources=[recipe.source],
                    parents=[identifier, attempt_id],
                )
            )
        except Exception:  # noqa: BLE001 - e.g. the volume was removed; reconcile later
            live["unrecorded"] = True
        finally:
            with self.lock:
                self.live.pop(attempt_id, None)

    def _listen(self, attempt, recipe, key, live):
        """L3 worker: one MOSS pass through Oida over the retained file, read in place on the
        encrypted volume (incognito, not stored). A dispatch record precedes the call."""
        import httpx

        from ..resources import listening_slot

        identifier, attempt_id = attempt["body"]["recipe_id"], attempt["id"]
        deadline = live["started"] + recipe.budget.seconds
        cancel = live["cancel"]
        calls = 0

        def receipt(state, reason, *, tie=None, output=None, listened=False):
            body = self._receipt(
                identifier,
                recipe.source,
                state,
                reason,
                elapsed=time.monotonic() - live["started"],
                tie=tie,
                output=output,
                calls=calls,
                listened=listened,
            )
            return self.store.append(
                "cycle-receipt",
                body,
                key + ":receipt",
                dict(attempt=attempt_id),
                sources=[recipe.source],
                parents=[identifier, attempt_id, *([tie] if tie else [])],
            )

        try:
            try:
                sources = self._allowed_retry([recipe.source])
                source = Source.model_validate(sources[recipe.source])
                data = self.input_audio(source)
                path = safe(
                    safe(self.store.volume.check(self.store.owner_root).parent, "intake"),
                    source.audio_path,
                )
                with listening_slot():
                    identity = self.moss()
                    from ..owner_binding import admission_headers

                    headers = admission_headers(identity["origin"], "/listen-event")
                    if cancel.is_set():
                        raise HTTPException(409, "Cancelled before dispatch")
                    if deadline - time.monotonic() < 5:
                        raise HTTPException(409, "Time allowance exhausted before dispatch")
                    request = dict(
                        path=str(path),
                        expected_source_sha256=source.audio_sha256,
                        privacy_mode="incognito",
                        raw_audio_policy="not_stored",
                        source_type="file",
                        model_id=MOSS,
                    )
                    self._with_writer(
                        lambda: self.store.append(
                            "cycle-dispatch",
                            dict(
                                attempt_id=attempt_id,
                                owner="oida",
                                route="/listen-event",
                                model_id=MOSS,
                                model_selector=identity["model_selector"],
                                owner_profile=identity["profile"],
                                request_sha256=sha(canonical(request)),
                            ),
                            key + ":dispatch",
                            dict(attempt=attempt_id),
                            sources=[recipe.source],
                            parents=[attempt_id],
                        )
                    )
                    if cancel.is_set() or time.monotonic() >= deadline:
                        raise HTTPException(
                            409, "Cancelled or time allowance exhausted before dispatch"
                        )
                    calls = 1
                    try:
                        response = self._request_listening(
                            identity["origin"],
                            request,
                            headers,
                            deadline,
                        )
                    except (httpx.HTTPError, TimeoutError) as exc:
                        reason = f"No complete response ({type(exc).__name__}); Oida may still run the pass"
                        self._with_writer(lambda: receipt("unknown", reason))
                        return
                if response.status_code != 200:
                    raise HTTPException(502, f"Oida answered {response.status_code}")
                event = (response.json() or {}).get("listening_event") or {}
                if event.get("privacy_mode") != "incognito":
                    raise HTTPException(
                        502, "Oida did not keep the call incognito; result discarded"
                    )
                if cancel.is_set():
                    raise HTTPException(
                        409,
                        "Cancelled after dispatch; Oida offers no cancellation "
                        "for this route, and the returned account was discarded",
                    )
                aggregate = event.get("aggregate") or {}
                account = dict(
                    contract="khipu/train-listening-account/v1",
                    event_id=event.get("id"),
                    model_id=MOSS,
                    model_selector=identity["model_selector"],
                    input_sha256=source.audio_sha256,
                    title=aggregate.get("title"),
                    short_summary=aggregate.get("short_summary"),
                    detailed_summary=aggregate.get("detailed_summary"),
                    hypotheses=aggregate.get("hypotheses"),
                    dsp=((event.get("segment") or {}).get("metadata") or {}).get("dsp"),
                    support="model interpretation; DSP values are measurements; unreviewed",
                )
                output = canonical(account)
                if len(output) > recipe.budget.bytes:
                    raise HTTPException(409, "Cycle byte allowance exhausted; account discarded")

                def commit():
                    self._allowed_retry([recipe.source])
                    with self.lock:
                        if time.monotonic() >= deadline:
                            raise HTTPException(409, "Time allowance exhausted; outcome discarded")
                        if cancel.is_set():
                            raise HTTPException(409, "Cycle cancelled; returned account discarded")
                        blob = self.store.object(output)
                        previous = [
                            r["id"]
                            for r in self.store.all("tie")
                            if r["sources"] == [recipe.source]
                            and r["body"]["origin"] == "model_generated"
                        ]
                        tie = dict(
                            sources=[recipe.source],
                            recipe_id=identifier,
                            input_sha256=sha(data),
                            output_sha256=blob,
                            origin="model_generated",
                            support="interpreted",
                            label_status="unreviewed",
                            measured_rms_delta=None,
                            supersedes=None,
                        )
                        tie_row = self.store.append(
                            "tie",
                            tie,
                            key + ":tie",
                            tie,
                            sources=[recipe.source],
                            parents=[identifier, attempt_id, *previous[-1:]],
                        )
                        return receipt(
                            "completed",
                            "MOSS listening returned; the account is a model interpretation "
                            "kept unreviewed on the encrypted volume",
                            tie=tie_row["id"],
                            output=output,
                            listened=True,
                        )

                self._with_writer(commit)
                return
            except HTTPException as exc:
                if cancel.is_set():
                    state = "cancelled"
                    reason = (
                        exc.detail
                        if "Cancelled" in str(exc.detail)
                        else (
                            "Cancelled by transport stop"
                            if live["reason"] == "transport"
                            else "Cancelled by the user"
                        )
                    )
                else:
                    state, reason = "failed", str(exc.detail)
            except Exception as exc:  # noqa: BLE001 - every exit is recorded
                state, reason = "failed", f"Unexpected {type(exc).__name__}"
            self._with_writer(lambda: receipt(state, f"{reason}; no outcome was committed"))
        except Exception:  # noqa: BLE001 - e.g. the volume was removed; reconcile later
            live["unrecorded"] = True
        finally:
            with self.lock:
                self.live.pop(attempt_id, None)

    def _render(self, data, recipe, live, deadline):
        """The pinned renderer, by default in a child process so it cannot starve requests."""
        if not self.isolated_render:
            return render(
                data, recipe, lambda: live["cancel"].is_set() or time.monotonic() > deadline
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0 or live["cancel"].is_set():
            raise HTTPException(409, "Cycle cancelled or time allowance exhausted")
        process = subprocess.Popen(
            [sys.executable, "-I", "-m", "khipu.train.render_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        with self.lock:
            live["process"] = process
        if live["cancel"].is_set():
            process.terminate()
        header = dict(recipe=recipe.model_dump(mode="json"), seconds=remaining, parent=os.getpid())
        try:
            stdout, _ = process.communicate(
                json.dumps(header).encode() + b"\n" + data, timeout=remaining + 10
            )
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise HTTPException(409, "Cycle cancelled or time allowance exhausted") from None
        finally:
            with self.lock:
                live.pop("process", None)
        line, _, body = stdout.partition(b"\n")
        try:
            result = json.loads(line)
        except ValueError:
            raise HTTPException(502, "The renderer process ended without a result") from None
        if result.get("state") == "ok" and len(body) == result.get("bytes"):
            return body, result["measurements"]
        if result.get("state") == "ok":
            raise HTTPException(502, "The renderer process returned incomplete output")
        raise HTTPException(
            int(result.get("status", 409)), str(result.get("detail", "Renderer stopped"))
        )

    def _allowed_retry(self, keys, seconds=10):
        deadline = time.monotonic() + seconds
        while True:
            try:
                return self.allowed(keys, copying=True)
            except HTTPException as exc:
                if exc.status_code != 429 or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    def _with_writer(self, action, seconds=30):
        # The worker shares the cross-process writer lock with request threads.
        deadline = time.monotonic() + seconds
        while True:
            try:
                with self.store.writer():
                    return action()
            except HTTPException as exc:
                if exc.detail != "Another Train write is active" or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    def _live(self, attempt_id):
        with self.lock:
            live = self.live.get(attempt_id)
            return bool(live and live["thread"].is_alive())

    def _ledger(self, rows=None):
        rows = self.store.all() if rows is None else rows
        receipts, cancels, dispatches = {}, {}, {}
        for row in rows:
            if row["kind"] == "cycle-dispatch":
                dispatches[row["body"]["attempt_id"]] = row
            if row["kind"] == "cycle-receipt":
                for parent in row["parents"]:
                    receipts[parent] = row
            if row["kind"] == "cycle-cancel":
                cancels.setdefault(row["body"]["attempt_id"], row)
        attempts = [r for r in rows if r["kind"] == "cycle-attempt"]
        return dict(attempts=attempts, receipts=receipts, cancels=cancels, dispatches=dispatches)

    def attempt_view(self, attempt, ledger=None):
        ledger = ledger or self._ledger()
        receipt = ledger["receipts"].get(attempt["id"])
        if receipt:
            status = receipt["body"]["state"]
        elif self._live(attempt["id"]):
            status = "running"
        else:
            # The ledger may predate a worker that has since written its receipt and exited;
            # a worker always writes before it stops being live, so a fresh read settles it.
            ledger = self._ledger(self.store.all())
            receipt = ledger["receipts"].get(attempt["id"])
            status = receipt["body"]["state"] if receipt else "interrupted"
        return dict(
            attempt,
            status=status,
            receipt=receipt["id"] if receipt else None,
            cancel_requested=attempt["id"] in ledger["cancels"],
        )

    def cancel_cycle(self, identifier, key, origin="user"):
        # Stop a live render before any check that could fail; the durable request follows
        # and waits for a busy writer. A non-attempt identifier is never live.
        self._signal(identifier, origin)
        attempt = self.store.get(identifier)
        if attempt["kind"] != "cycle-attempt":
            raise HTTPException(422, "Choose a cycle attempt")
        request = dict(cancel=identifier)

        def record():
            ledger = self._ledger()
            if (
                not self.store.replay_key(key, request)
                and identifier not in ledger["receipts"]
                and identifier not in ledger["cancels"]
            ):
                self.store.append(
                    "cycle-cancel",
                    dict(attempt_id=identifier, origin=origin),
                    key,
                    request,
                    sources=attempt["sources"],
                    parents=[identifier],
                )
                ledger = self._ledger()
            return ledger

        return self._operational_view(attempt, self._with_writer(record))

    def _operational_view(self, attempt, ledger=None):
        view = self.attempt_view(attempt, ledger)
        try:
            self.visible(attempt)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            return {k: view[k] for k in ("id", "kind", "status", "receipt", "cancel_requested")} | {
                "content_state": "withheld"
            }
        return view

    def _signal(self, attempt_id, origin):
        with self.lock:
            live = self.live.get(attempt_id)
            if live and not live["cancel"].is_set():
                live["reason"] = origin
                live["cancel"].set()
                if live.get("process"):
                    live["process"].terminate()

    def reconcile_cycle(self, identifier, key):
        """Settle an attempt that has no terminal record and no live worker. Nothing is replayed."""
        with self.store.writer():
            attempt = self.store.get(identifier)
            if attempt["kind"] != "cycle-attempt":
                raise HTTPException(422, "Choose a cycle attempt")
            request = dict(reconcile=identifier)
            prior = self.store.replay_key(key, request)
            if prior:
                return self._operational_view(attempt)
            ledger = self._ledger()
            if identifier in ledger["receipts"]:
                return self._operational_view(attempt, ledger)
            if self._live(identifier):
                raise HTTPException(409, "The attempt is still running; cancel it or let it finish")
            body = attempt["body"]
            ties = [r for r in self.store.all("tie") if identifier in r["parents"]]
            calls = int(identifier in ledger["dispatches"])
            if ties:
                state, reason = (
                    "completed",
                    (
                        "Reconciled after an interruption: the outcome was committed before its receipt"
                    ),
                )
            elif calls:
                state, reason = (
                    "unknown",
                    (
                        "Interrupted after the listening call was dispatched; Oida may have run it and "
                        "keeps nothing to reconcile with; counted as one call; nothing was replayed"
                    ),
                )
            elif identifier in ledger["cancels"]:
                state, reason = (
                    "cancelled",
                    (
                        "Cancellation was requested and the attempt was interrupted before a terminal "
                        "record; no outcome was committed and nothing was replayed"
                    ),
                )
            else:
                state, reason = (
                    "failed",
                    (
                        "Interrupted before a terminal record (restart or volume removal); no outcome "
                        "was committed and nothing was replayed; elapsed time unknown. Start the "
                        "recipe again for a new, linked attempt"
                    ),
                )
            receipt = self._receipt(
                body["recipe_id"],
                body["source"],
                state,
                reason,
                tie=ties[0]["id"] if ties else None,
                calls=calls,
            )
            self.store.append(
                "cycle-receipt",
                receipt,
                key,
                request,
                sources=attempt["sources"],
                parents=[body["recipe_id"], identifier, *([ties[0]["id"]] if ties else [])],
            )
            return self._operational_view(attempt)

    def workers(self):
        with self.lock:
            return [v["thread"] for v in self.live.values() if v["thread"].is_alive()]

    def transport_command(self, action):
        # Stop cancels running procedural attempts. Pause holds new admission (Transport's own
        # rule); a running L1 render is short and bounded by its deadline, so it completes.
        if action == "stop":
            with self.lock:
                running = list(self.live)
            for attempt_id in running:
                try:
                    self.cancel_cycle(
                        attempt_id, "transport-stop-" + attempt_id[:32], origin="transport"
                    )
                except HTTPException:
                    self._signal(attempt_id, "transport")

    def review(self, value, key):
        if value.outcome_visibility == "prospective" and value.prior_outcome_exposure != "no":
            raise HTTPException(422, "Prior or unknown exposure cannot become prospective review")
        with self.store.writer():
            target = self.detail(value.target)
            if target["kind"] not in {"idea", "tie"}:
                raise HTTPException(422, "Review an idea or tie")
            parents = [target["id"]]
            if value.operation in {"prefer_a", "both", "neither", "not_comparable"}:
                if not value.other_target or value.other_target == value.target:
                    raise HTTPException(422, "A comparison requires two distinct items")
                other = self.detail(value.other_target)
                if other["kind"] != target["kind"] or other["sources"] != target["sources"]:
                    raise HTTPException(
                        409, "Comparison items require compatible source scope and kind"
                    )
                parents.append(other["id"])
            if value.operation == "correct" and not value.replacement:
                raise HTTPException(422, "A correction needs its reviewed replacement")
            return self.store.append(
                "review",
                value.model_dump(),
                key,
                value.model_dump(),
                sources=target["sources"],
                parents=parents,
            )

    def research_exposure(self, value, key):
        with self.store.writer():
            target = self.detail(value.target)
            if target["kind"] not in {"idea", "tie", "session", "review"}:
                raise HTTPException(
                    422, "Record research consulted for an idea, tie, session or review"
                )
            return self.store.append(
                "research-exposure",
                value.model_dump(),
                key,
                value.model_dump(),
                sources=target["sources"],
                parents=[target["id"]],
            )

    def _research_exposed(self, identifier, exposures, seen=None):
        """True when this record or any ancestor was produced with research consulted."""
        seen = set() if seen is None else seen
        if identifier in seen:
            return False
        seen.add(identifier)
        if identifier in exposures:
            return True
        row = self._get(identifier)
        return any(self._research_exposed(p, exposures, seen) for p in row["parents"])

    def preview(self, value, key):
        with self.store.writer():
            rows = []
            excluded = consulted = 0
            exposures = {r["body"]["target"] for r in self.store.all("research-exposure")}
            for identifier in value.selected:
                try:
                    record = self.detail(identifier)
                    if record["kind"] not in {"idea", "tie", "session"}:
                        raise HTTPException(403, "Unsupported preview item")
                    sources = self.allowed(record["sources"], copying=True)
                    if any(
                        sources[s]["restricted"]
                        or (
                            value.track == "g_caption" and sources[s]["origin"] == "model_generated"
                        )
                        for s in record["sources"]
                    ):
                        raise HTTPException(403, "Restricted target")
                    reviews = [
                        r
                        for r in self.records("review")["rows"]
                        if r["body"]["target"] == identifier
                        and r["body"]["operation"] in {"accept", "correct"}
                    ]
                    if not reviews:
                        raise HTTPException(403, "Independent human review still required")
                    if self._research_exposed(identifier, exposures):
                        consulted += 1
                        raise HTTPException(403, "Research consultation is not training permission")
                    # Preview payload is deliberately allowlisted. No transform secrets,
                    # later outcomes, paths or target audio enter a model input.
                    rows.append(
                        dict(
                            record_id=identifier,
                            family_ids=sorted({sources[s]["family"] for s in record["sources"]}),
                            input=dict(source_refs=record["sources"]),
                            review_ids=[r["id"] for r in reviews],
                            future_grants="awaiting_scoped_grant",
                            trainable=False,
                        )
                    )
                except HTTPException as exc:
                    if exc.status_code not in {403, 404}:
                        raise
                    excluded += 1
            body = dict(
                track=value.track,
                selected=[r["record_id"] for r in rows],
                is_release=False,
                rows=rows,
                excluded=excluded,
                trainable=False,
                gaps=[
                    "Later training grants, task-specific targets and dataset-release approval are absent",
                    *(
                        [
                            f"{consulted} selected item(s) excluded: produced with research consulted "
                            "(Sonic Field or local passages); consultation grants no training use"
                        ]
                        if consulted
                        else []
                    ),
                ],
            )
            return self.store.append(
                "export-preview",
                body,
                key,
                value.model_dump(),
                sources=sorted({s for r in rows for s in r["input"]["source_refs"]}),
                parents=sorted({p for r in rows for p in [r["record_id"], *r["review_ids"]]}),
            )

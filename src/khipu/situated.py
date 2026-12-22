"""Execute bounded situated-listening moves through existing owner operations."""

import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import time
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import HTTPException

from .accounts import comparison_attribution
from .circuit import (
    PROGRESS_ACTIONS,
    RunMemory,
    account_state,
    circuit_context,
    circuit_options,
    circuit_step,
    declared_circuit,
    generation_candidates,
    live_windows,
    radio_candidates,
    rules_from,
    used_counts,
)
from .compatibility import environment_value
from .direct_text import Unconfirmed
from .external_access import check_policy, same_source
from .harness_runtime import Interrupted as DirectInterrupted
from .job_status import read_generation_job, settled_job
from .library_pages import library_inventory
from .operations import Budget, BudgetEnded, observe
from .source_inputs import owner_request
from .specialists import adaptive_tasks, with_tasks
from .transport import bind_worker

log = logging.getLogger(__name__)


class BoundReached(BudgetEnded):
    """The loop's own bound (its time window or its operations) was reached.

    It ends the loop as its policy said. A parent's admission that refuses more work, or an
    operator's stop, stops the loop instead.
    """


def _own_bound(call, *args):
    try:
        return call(*args)
    except BoundReached:
        raise
    except BudgetEnded as exc:
        raise BoundReached(str(exc)) from exc


_ACTION_DESCRIPTIONS = {
    "stop": "No useful supported action remains, or the evidence is insufficient",
    "relisten": "Examine the same retained excerpt with a different listening configuration",
    "generate": "Create a bounded response using a prepared recipe",
    "continue": "Continue to another sound from the offered selection",
}


def storage_error(exc):
    status = (
        423 if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower() else 409
    )
    return HTTPException(status, "Reasoning storage is locked, corrupt, or unsupported")


def compile_relistening_sequence(relistening_cfg, current_source=None):
    if not isinstance(relistening_cfg, dict) or not relistening_cfg.get("enabled"):
        return []
    steps = relistening_cfg.get("steps")
    if steps:
        if len(steps) > 7:
            raise ValueError("At most seven re-listenings plus the initial pass are supported")
        compiled = []
        seen = {"initial"}
        for idx, s in enumerate(steps):
            if s.get("harness") is not None:
                raise ValueError("This Oída policy cannot select a different harness")
            step_id = s.get("id") or f"pass-{idx + 1}"
            if step_id in seen:
                raise ValueError("Duplicate sequence step ID")
            if s.get("audio_model") is not None and s.get("model_id") is not None:
                raise ValueError("Conflicting step model selectors")
            refs = s.get("context_steps") or []
            if len(set(refs)) != len(refs) or not set(refs) <= seen:
                raise ValueError("Context must reference distinct earlier steps")
            if s.get("context_policy", "independent") not in {"independent", "informed"} or (
                refs and s.get("context_policy") != "informed"
            ):
                raise ValueError("Invalid sequence context policy")
            seen.add(step_id)
            step_audio = s.get("audio_model")
            if step_audio and hasattr(step_audio, "model_dump"):
                step_audio = step_audio.model_dump()
            compiled.append(
                {
                    "id": s.get("id") or f"pass-{idx + 1}",
                    "route_preset": s.get("route_preset") or "basic",
                    "listening_mode": s.get("listening_mode"),
                    "model_id": s.get("model_id"),
                    "audio_model": step_audio,
                    "context_policy": s.get("context_policy", "independent"),
                    "context_steps": s.get("context_steps") or [],
                    "focus": s.get("focus") or s.get("question") or None,
                }
            )
        return compiled
    # Legacy preset migration
    modalities = relistening_cfg.get("modalities", [])
    if len(modalities) > 7:
        raise ValueError("At most seven re-listenings are supported")
    compiled = []
    source_model_id = getattr(current_source, "model_id", None) if current_source else None
    source_audio = getattr(current_source, "audio_model", None) if current_source else None
    if source_audio and hasattr(source_audio, "model_dump"):
        source_audio = source_audio.model_dump()
    for idx, modality in enumerate(modalities):
        compiled.append(
            {
                "id": f"pass-{idx + 1}",
                "route_preset": modality,
                "listening_mode": None,
                "model_id": source_model_id,
                "audio_model": source_audio,
                "context_policy": "independent",
                "context_steps": [],
                "focus": None,
            }
        )
    return compiled


def source_identity(source):
    return (
        source.kind,
        source.ref,
        source.route_preset,
        source.listening_mode,
        getattr(source, "model_id", None),
        getattr(source, "audio_model", None).model_dump_json()
        if getattr(source, "audio_model", None)
        else None,
        source.start_seconds,
        source.seconds,
        tuple(sorted(source.specialist_tasks)),
        json.dumps(source.specialist_deployments, sort_keys=True),
        source.speech_vad,
        source.speech_alignment,
        source.speech_language,
        source.speech_task,
        json.dumps(source.aperture.model_dump(), sort_keys=True) if source.aperture else None,
    )


def now():
    return datetime.now(UTC).isoformat()


def chain_view(chain):
    """Compact polling view; full evidence stays in the retained path."""
    value = deepcopy(chain)
    for decision in value.get("decisions", []):
        decision.pop("evidence", None)
        decision.pop("settings", None)
        for source in decision.get("context_sources", []):
            source.pop("text", None)
    return value


def listening_timing(result, elapsed: float) -> dict:
    """What a move's listening took, in milliseconds: the whole call as Khipu waited for it (the
    acquisition of a new window included), and Oída's own total and generation where its
    receipt names them (`oida/listen-timings/v1`)."""
    raw = (result or {}).get("result") or {}
    if isinstance(raw.get("result"), dict):
        raw = raw["result"]
    timings = raw.get("timings") if isinstance(raw.get("timings"), dict) else {}
    stages = {
        str(row.get("stage")): row.get("ms")
        for row in timings.get("stages") or []
        if isinstance(row, dict)
    }
    out = {"elapsed_ms": int(max(0.0, elapsed) * 1000)}
    for name, value in (
        ("listen_ms", timings.get("total_ms")),
        ("generate_ms", stages.get("generate")),
    ):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            out[name] = int(value)
    return out


def listening_result(result):
    raw = result.get("result") or {}
    if isinstance(raw.get("result"), dict):
        raw = raw["result"]
    return raw, raw.get("listening_event") or raw.get("event") or {}


def record_id(result):
    raw, event = listening_result(result)
    memory = raw.get("memory") or event.get("memory") or {}
    return (
        memory.get("akousma_id")
        or memory.get("record_id")
        or raw.get("akousma_id")
        or event.get("akousma_id")
    )


# What Oída's situated decision accepts as boundaries and comparisons (its models forbid
# anything else). Khipu's own limits carry more: `deadline` (Phase 2b) reached Oída with a
# program's limits and every such decision was refused with a 422 (24 September).
OIDA_BOUNDARY_KEYS = frozenset(
    {
        "time_seconds",
        "max_operations",
        "scope",
        "stop_when_stagnant",
        "patience",
        "max_output_tokens",
    }
)
OIDA_SITUATED_COMPARISONS = 7


def situated_request(request: dict) -> dict:
    """The part of a decision request Oída's situated owner defines."""
    value = deepcopy(request)
    settings = value.get("settings")
    if isinstance(settings, dict) and isinstance(settings.get("boundaries"), dict):
        settings["boundaries"] = {
            k: v for k, v in settings["boundaries"].items() if k in OIDA_BOUNDARY_KEYS
        }
    value["comparison_ids"] = list(value.get("comparison_ids") or [])[-OIDA_SITUATED_COMPARISONS:]
    return value


def retained_clip(call, record_id):
    """The Library clip retained for one record, or None, without listing the library.

    GERM checks the item it names the way a full listing would (Phase 3, 24 Sept 2026).
    """
    from urllib.parse import quote

    items = call("germ", "/workspace/library/by-memory/" + quote(record_id, safe=""))["items"]
    return items[0] if items else None


class ChainLibrary:
    """The library listing one chain offers as continuation choices, read at most once a minute.

    A listing took 10-14 s on 24 September and every step read it again. The choices it
    yields are candidates, not permission: GERM checks any chosen sound afresh when it is
    resolved for listening. A generation adds sounds, so it forces a fresh read.
    """

    TTL_SECONDS = 60

    def __init__(self, call):
        self.call = call
        self._items = None
        self._key = None
        self._at = 0.0

    def items(self, generations=0):
        if (
            self._items is None
            or self._key != generations
            or time.monotonic() - self._at > self.TTL_SECONDS
        ):
            self._items = library_inventory(
                lambda path: self.call("germ", path, response_limit=8 * 1024 * 1024)
            )["items"]
            self._key, self._at = generations, time.monotonic()
        return self._items


class SituatedRunner:
    def __init__(self, origins, listen, root=None, request=None):
        self.origins, self.listen, self.request = origins, listen, request
        self.direct_text = None
        self.root = Path(root) if root else None
        self.lock = threading.RLock()
        self.stops = {}
        self.live = {}

    def db(self, *, readonly=False):
        root = self.root
        if root is None:
            from .state_paths import station_path

            root = station_path("situated")
            if root is None:
                raise HTTPException(503, "Configure local storage for reasoning chains")
        path = root / "chains.sqlite3"
        if readonly:
            if not path.is_file():
                return None
            return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        root.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=15)
        db.execute(
            "CREATE TABLE IF NOT EXISTS chains (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
        )
        return db

    def save(self, chain):
        chain["updated_at"] = now()
        with self.lock:
            db = self.db()
            try:
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO chains VALUES (?,?,?)",
                        (
                            chain["id"],
                            chain["updated_at"],
                            json.dumps(
                                chain,
                                default=lambda o: (
                                    o.model_dump() if hasattr(o, "model_dump") else str(o)
                                ),
                            ),
                        ),
                    )
            finally:
                db.close()

    def index(self, *, limit=None, text="", kind="all"):
        from .execution_index import read_index

        db = self.db(readonly=True)
        if db is None:
            return []
        try:
            return read_index(
                db,
                "SELECT id,'attention' AS kind,coalesce(json_extract(payload,'$.origin'),'attention') || ' · ' || coalesce(json_extract(payload,'$.source.label'),'source') AS title,json_extract(payload,'$.status') AS status,json_extract(payload,'$.created_at') AS created_at,json_array_length(payload,'$.record_ids') AS count FROM chains",
                limit=limit,
                text=text,
                kind=kind,
            )
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            raise storage_error(exc) from exc
        finally:
            db.close()

    def state(self, *, recover=True, limit=100):
        with self.lock:
            db = self.db(readonly=not recover)
            if db is None:
                return {"chains": []}
            try:
                rows = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT payload FROM chains ORDER BY updated DESC LIMIT ?",
                        (limit,),
                    )
                ]
            except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
                raise storage_error(exc) from exc
            finally:
                db.close()
            for row in rows:
                if (
                    recover
                    and row["status"] in {"running", "paused"}
                    and row["id"] not in self.stops
                ):
                    row.update(
                        status="needs_review",
                        error="Service restarted. Retained actions are not replayed.",
                    )
                    self.save(row)
            return {"chains": [chain_view(row) for row in rows]}

    def history_get(self, identifier):
        from .history_graph import stored_payload

        db = self.db(readonly=True)
        if db is None:
            raise HTTPException(404, "Reasoning path not found")
        try:
            return stored_payload(db, "chains", identifier)
        except sqlite3.DatabaseError as exc:
            raise storage_error(exc) from exc
        finally:
            db.close()

    def get(self, identifier):
        db = self.db(readonly=True)
        if db is None:
            raise HTTPException(404, "Reasoning path not found")
        try:
            row = db.execute("SELECT payload FROM chains WHERE id=?", (identifier,)).fetchone()
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            raise storage_error(exc) from exc
        finally:
            db.close()
        if not row:
            raise HTTPException(404, "Reasoning path not found")
        return json.loads(row[0])

    def summaries(self, *, limit=25, offset=0, record=None):
        db = self.db(readonly=True)
        if db is None:
            return {"chains": [], "has_more": False, "offset": offset, "storage_state": "missing"}
        try:
            where = ""
            params = []
            if record:
                where = (
                    "WHERE EXISTS (SELECT 1 FROM json_each(payload,'$.record_ids') WHERE value=?)"
                )
                params.append(record)
            rows = db.execute(
                f"SELECT payload FROM chains {where} ORDER BY updated DESC,id DESC LIMIT ? OFFSET ?",
                (*params, limit + 1, offset),
            ).fetchall()
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            raise storage_error(exc) from exc
        finally:
            db.close()
        chains = []
        for (raw,) in rows[:limit]:
            value = json.loads(raw)
            chains.append(
                {
                    key: value.get(key)
                    for key in (
                        "id",
                        "status",
                        "origin",
                        "created_at",
                        "updated_at",
                        "record_id",
                        "record_ids",
                        "parent_id",
                        "stopping_reason",
                        "error",
                    )
                }
            )
        return {
            "chains": chains,
            "has_more": len(rows) > limit,
            "offset": offset,
            "storage_state": "available",
        }

    def call(self, owner, path, payload=None, **kwargs):
        if owner not in self.origins:
            raise HTTPException(503, f"Connect {owner} for situated listening")

        def request_owner():
            if self.request is not None:
                return self.request(owner, path, payload, **kwargs)
            return owner_request(
                self.origins[owner],
                path,
                data=json.dumps(payload).encode() if payload is not None else None,
                **kwargs,
            )

        if payload is not None and (path.endswith("/decide") or path.endswith("/render")):
            with observe(
                "reasoning" if path.endswith("/decide") else "generation request",
                owner=owner,
                model=(payload.get("settings") or {}).get("model_id") or payload.get("model"),
                reference=payload.get("chain_id") or payload.get("reasoning_decision_id"),
            ) as receipt:
                result = request_owner()
                receipt.update(usage=result.get("usage"), provider_id=result.get("provider_id"))
                if result.get("status") == "failed":
                    receipt["error"] = result.get("error")
                return result
        return request_owner()

    def policy(self):
        return self.call("oida", "/reasoning/workspace/situated/config")

    def comparison_manifest(self, identifier: str) -> dict | None:
        chain = self.get(identifier)
        if not chain:
            return None
        return chain.get("comparison_manifest")

    def synthesize(self, identifier: str) -> dict:
        chain = self.get(identifier)
        if not chain:
            raise HTTPException(404, "Reasoning path not found")
        manifest = chain.get("comparison_manifest")
        if not manifest:
            raise HTTPException(400, "Chain has no comparison manifest to synthesize")

        passes = manifest.get("passes", [])
        if not passes:
            raise HTTPException(400, "Comparison manifest contains no completed passes")

        accounts = []
        for item in passes:
            ref = item.get("record_ref")
            if not ref:
                continue
            try:
                account = self.call("oida", "/reasoning/accounts/" + quote(str(ref), safe=""))
                summary = (account.get("aggregate") or {}).get("short_summary")
                accounts.append(
                    dict(
                        step_id=item.get("step_id"),
                        record_ref=ref,
                        summary=summary,
                        status="available" if summary else "empty",
                    )
                )
            except Exception:
                accounts.append(
                    dict(
                        step_id=item.get("step_id"),
                        record_ref=ref,
                        summary=None,
                        status="withheld_or_unavailable",
                    )
                )
        synthesis_report = {
            "contract": "centaur/synthesis-report/v1",
            "chain_id": identifier,
            "label": "report_comparison",
            "status": "complete",
            "source_sha256": manifest.get("source_sha256"),
            "source_interval": manifest.get("source_interval"),
            "passes_evaluated": [a["step_id"] for a in accounts],
            "accounts": accounts,
            "agreements": [],
            "disagreements": [],
            "omissions": [],
            "semantic_assessment": "undetermined",
            "summary": "Retained accounts are presented separately for review. Agreement, disagreement and omissions have not been adjudicated.",
            "created_at": now(),
        }

        manifest["synthesis"] = synthesis_report
        chain["synthesis_report"] = synthesis_report
        chain["comparison_manifest"] = manifest
        self.save(chain)
        return synthesis_report

    def stop(self, identifier):
        with self.lock:
            event = self.stops.get(identifier)
            if event:
                event.set()
            chain = (self.live.get(identifier) or {}).get("chain")
        owner_cancellation = None
        if chain:
            active = chain.get("active_owner_job")
            if active:
                try:
                    owner_cancellation = self.cancel_owner_job(active)
                except Exception:
                    owner_cancellation = {"status": "unconfirmed"}
            for move in chain.get("moves", []):
                if move.get("status") == "running":
                    for job in move.get("jobs", []):
                        try:
                            self.call("germ", "/jobs/" + job["job_id"] + "/cancel", {}, timeout=10)
                        except Exception:
                            move["cancellation_unconfirmed"] = True
        return {"stop_requested": bool(event), "owner_cancellation": owner_cancellation}

    def cancel_owner_job(self, active):
        prefix = {
            "routing": "/reasoning/workspace/routing/jobs/",
            "reasoning": "/reasoning/workspace/jobs/",
            "listening": "/operations/",
        }[active["kind"]]
        return self.call("oida", prefix + active["id"] + "/cancel", {}, timeout=10)

    def intervene(self, identifier, action, attention=None, record=None):
        from .listening import Selection

        with self.lock:
            live = self.live.get(identifier)
            chain = live["chain"] if live else self.get(identifier)
            event = dict(
                id=uuid4().hex,
                type=action,
                at=now(),
                record_id=record or chain["record_id"],
            )
            if action == "landmark":
                if event["record_id"] not in chain["record_ids"]:
                    raise HTTPException(400, "Landmarks must refer to a record in this path")
                value = self.call("akousmata", "/api/records/" + event["record_id"])["record"]
                event["record_sha256"] = hashlib.sha256(
                    json.dumps(
                        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                    ).encode()
                ).hexdigest()
                chain.setdefault("landmarks", []).append(event)
            elif action == "fork":
                if chain.get("direct_settings"):
                    raise HTTPException(
                        409, "Start a new run with explicit grants for direct inference"
                    )
                child = deepcopy(chain)
                child.update(
                    id=uuid4().hex,
                    status="ready",
                    parent_id=identifier,
                    origin="fork",
                    source=chain.get("current_source", chain["source"]),
                    created_at=now(),
                    record_ids=[chain["record_id"]],
                    decisions=[],
                    moves=[],
                    comparisons=[],
                    landmarks=[],
                    interventions=[],
                    error=None,
                )
                child["settings"] = deepcopy(live["policy"] if live else chain["settings"])
                if attention is not None:
                    child["settings"]["attention"] = attention
                child.pop("budget", None)
                child.pop("stopping_reason", None)
                child.pop("pause_requested", None)
                self.save(child)
                event["child_id"] = child["id"]
                chain.setdefault("interventions", []).append(event)
                self.save(chain)
                return chain_view(child)
            elif action == "resume" and chain["status"] == "ready":
                if identifier in self.stops:
                    raise HTTPException(409, "This fork is already starting")
                stop_event = threading.Event()
                self.stops[identifier] = stop_event
                threading.Thread(
                    target=bind_worker(self.follow),
                    args=(
                        chain["record_id"],
                        Selection.model_validate(chain["source"]),
                    ),
                    kwargs=dict(
                        policy=chain["settings"],
                        origin="fork",
                        parent_id=chain["parent_id"],
                        chain_id=identifier,
                        stop_event=stop_event,
                    ),
                    daemon=True,
                ).start()
                return dict(id=identifier, status="starting")
            elif not live:
                raise HTTPException(
                    409, "This path is no longer active; fork it to begin a new path"
                )
            elif action == "pause":
                live["pause"].set()
                chain["pause_requested"] = True
            elif action == "resume":
                live["pause"].clear()
                chain["pause_requested"] = False
            elif action == "redirect":
                live["policy"]["attention"] = attention
                event["attention"] = attention
            else:
                raise HTTPException(400, "Unknown intervention")
            chain.setdefault("interventions", []).append(event)
            self.save(chain)
            return chain_view(chain)

    def prepare(self, source, policy):
        from .listening import prepare_relistening

        if source.kind == "cosmic":
            check_policy(source, policy, call=lambda path: self.call("oida", path))
            return source
        return prepare_relistening(
            source,
            policy,
            self.call("oida", "/listening/options"),
            budget=lambda: self.call("oida", "/reasoning/budget"),
            call=lambda path: self.call("oida", path),
        )

    def after_listen(self, source, result, policy=None):
        rid = record_id(result)
        if not rid:
            return

        def work():
            try:
                _, event = listening_result(result)
                self.follow(
                    rid,
                    source,
                    origin="stack",
                    policy=policy,
                    initial_provenance=event.get("pass_provenance"),
                )
            except Exception:
                # Listening has already committed; a failed config read must not undo it.
                log.warning("Situated follow-up after listening failed", exc_info=True)

        threading.Thread(target=bind_worker(work), daemon=True, name="situated-stack").start()

    def follow_session(self, rid, source, *, policy=None, **kwargs):
        """A session: loops chained under one run memory, until the circuit's own session bound.

        One loop is bounded by its policy's steps, so its chain stays small however long the
        session. When a loop of a circuit that names `session_windows` reaches its step bound,
        the next loop starts from the record and the source the last one ended on, under the
        same run memory. The session ends when its windows are heard (the windows heard for the
        first time: a re-listening or a sounding heard back is a listening, not a new window), when `session_hours` have passed, or when a loop ends for any reason of its
        own (a stop, a bound, a failure). Without `session_windows` this is `follow`.
        """
        policy = deepcopy(policy if policy is not None else self.policy())
        rules = rules_from(policy)
        routed = bool((policy.get("decision") or {}).get("enabled"))
        if not (routed and rules.enabled and rules.session_windows):
            return self.follow(rid, source, policy=policy, **kwargs)
        session_id = kwargs.get("budget_scope_id") or kwargs.get("parent_id") or uuid4().hex
        kwargs["budget_scope_id"] = session_id
        started = time.monotonic()
        chains, view, ended_by, continues = [], None, None, False
        # How the session's windows are first heard: as its first one was. A later loop starts
        # from the source the last one ended on, which may be a re-listening's configuration
        # (14 November 2026: from its fourth loop on, a session heard its new windows with the
        # preset of the last re-listening, 44 of 81).
        opening = source.model_dump()
        while True:
            view = self.follow(
                rid, source, policy=policy, continues=continues, opening=opening, **kwargs
            )
            if not view.get("id"):
                ended_by = "the loop did not run"
                break
            chains.append(view["id"])
            circuit = view.get("circuit") or {}
            if view.get("status") != "complete":
                ended_by = "a loop ended " + str(view.get("status"))
            elif circuit.get("session_bound_reached"):
                ended_by = f"the session heard its {rules.session_windows} windows"
            elif not circuit.get("step_bound_reached"):
                ended_by = view.get("stopping_reason") or "a loop ended by its own decision"
            elif rules.session_hours and time.monotonic() - started >= rules.session_hours * 3600:
                ended_by = f"the session's {rules.session_hours:g} hours passed"
            handed = circuit.get("lease_handed_on")
            if ended_by:
                if handed:
                    # The session ends here, so the window the last loop handed on is released.
                    view = (
                        self.release_handed_lease(view["id"], handed, "the session ended") or view
                    )
                break
            # The next loop of the session: from where this one ended, counted by the same memory.
            rid = view["record_id"]
            source = type(source).model_validate(view.get("current_source") or view["source"])
            continues = True
            for once in ("chain_id", "window_lease", "acoustic_candidates", "stop_event"):
                kwargs.pop(once, None)
            if handed and rid in handed.get("record_ids", []):
                # The window the last loop ended on is still held: the next may hear it again.
                kwargs["window_lease"] = dict(
                    status="leased",
                    id=handed["id"],
                    sha256=handed["sha256"],
                    expires_at=handed.get("expires_at"),
                )
            elif handed:
                self.release_handed_lease(
                    view["id"], handed, "the session went on from another record"
                )
            kwargs["comparison_ids"] = (view.get("record_ids") or [])[-8:]
        view["session"] = dict(
            id=session_id,
            chains=chains,
            windows=((view.get("circuit") or {}).get("memory") or {}).get("live_windows"),
            listenings=((view.get("circuit") or {}).get("memory") or {}).get("windows"),
            ended_by=ended_by,
        )
        return view

    def release_handed_lease(self, chain_id, lease, reason):
        """End a lease a finished loop handed on, and keep Oída's receipt in that loop's chain."""
        try:
            receipt = self.call(
                "oida",
                "/sources/window-leases/" + lease["id"] + "?reason=" + quote(reason[:200], safe=""),
                method="DELETE",
                timeout=30,
            )
            kept = {
                key: receipt.get(key)
                for key in ("id", "sha256", "status", "deleted_at", "audio_deleted", "reason")
            }
        except Exception as exc:
            # Unconfirmed here; in Oída the lease still ends at its expiry, with its own receipt.
            kept = dict(
                id=lease["id"],
                sha256=lease["sha256"],
                status="release_unconfirmed",
                expires_at=lease.get("expires_at"),
                error=str(getattr(exc, "detail", exc))[:300],
            )
        kept["record_ids"] = list(lease.get("record_ids") or [])
        chain = self.get(chain_id)
        if not chain:
            return None
        circuit = chain.setdefault("circuit", {})
        circuit.pop("lease_handed_on", None)
        circuit.setdefault("lease_receipts", []).append(kept)
        self.save(chain)
        return chain_view(chain)

    def follow(
        self,
        rid,
        source,
        *,
        policy=None,
        origin="stack",
        parent_id=None,
        checkpoint=None,
        branch=None,
        allow_generation=True,
        budget=None,
        admission=None,
        chain_id=None,
        acoustic_candidates=None,
        comparison_ids=None,
        subject_generated=False,
        stop_event=None,
        retention=None,
        budget_scope_id=None,
        window_lease=None,
        continues=False,
        initial_provenance=None,
        opening=None,
        direct=None,
        direct_stop=None,
    ):
        policy = deepcopy(policy if policy is not None else self.policy())
        if (
            source.model_id is None
            and source.kind != "cosmic"
            and (
                policy.get("enabled")
                or policy.get("relistening", {}).get("enabled")
                or policy.get("decision", {}).get("enabled")
            )
        ):
            source = self.prepare(source, policy)
        relistening = policy.get("relistening") or {"enabled": False, "modalities": []}
        # T3: the decision core gates independently of the language reasoner,
        # so router-on + reasoning-off still routes the full circuit.
        decision_cfg = policy.get("decision") or {"enabled": False}
        routing_enabled = bool(decision_cfg.get("enabled"))
        if not policy["enabled"] and not routing_enabled and not relistening["enabled"]:
            return {"status": "skipped", "record_id": rid, "decisions": [], "moves": []}
        return SituatedLoop(
            self,
            rid,
            source,
            policy=policy,
            relistening=relistening,
            decision_cfg=decision_cfg,
            routing_enabled=routing_enabled,
            origin=origin,
            parent_id=parent_id,
            checkpoint=checkpoint,
            branch=branch,
            allow_generation=allow_generation,
            budget=budget,
            admission=admission,
            chain_id=chain_id,
            acoustic_candidates=acoustic_candidates,
            comparison_ids=comparison_ids,
            subject_generated=subject_generated,
            stop_event=stop_event,
            retention=retention,
            budget_scope_id=budget_scope_id,
            window_lease=window_lease,
            continues=continues,
            initial_provenance=None if continues else initial_provenance,
            opening=opening,
            direct=direct,
            direct_stop=direct_stop,
        ).run()


def _station_outage(exc):
    """Whether a failed listening of a live window is the station's or the capture's failure."""
    if isinstance(exc, InterruptedError | BudgetEnded):
        return False
    if isinstance(exc, HTTPException):
        # 409 is a deadline or a busy owner, which is the run's matter, not the station's.
        return exc.status_code in {400, 403, 404, 500, 502, 503, 504}
    return isinstance(exc, OSError | TimeoutError)


#: What a stretch of one step tells the loop: leave it, or go on to the next step.
BREAK = "break"
CONTINUE = "continue"


class SituatedLoop:
    """One situated loop over a record: its state, and the seams of each step.

    Until 13 November 2026 this was the body of `SituatedRunner.follow`, one function of about
    1,400 lines. Its local variables are this object's attributes and its stretches are methods,
    in the order a step runs them: `candidates` (what may be done next), `decide` (who chooses,
    and what), `admit_decision` (whether the choice may run), then the execution (`reason`,
    `retrieve`, `generate`, `select_next`) and `listen_next`, which listens and records. `turn` is
    the one step's own state. Nothing else changed in the division.
    """

    def __init__(
        self,
        runner,
        rid,
        source,
        *,
        policy,
        relistening,
        decision_cfg,
        routing_enabled,
        origin,
        parent_id,
        checkpoint,
        branch,
        allow_generation,
        budget,
        admission,
        chain_id,
        acoustic_candidates,
        comparison_ids,
        subject_generated,
        stop_event,
        retention,
        budget_scope_id,
        window_lease=None,
        continues=False,
        initial_provenance=None,
        opening=None,
        direct=None,
        direct_stop=None,
    ):
        self.runner = runner
        self.direct = deepcopy(direct or {})
        self.direct_stop = direct_stop
        self.initial_provenance = initial_provenance
        self.rid, self.source, self.policy = rid, source, policy
        # How a new window is first heard: as the session began, or as this loop did.
        self.opening = deepcopy(opening) if opening else source.model_dump()
        # A loop of a session hands the window it holds at its step bound to the next loop.
        self.in_session = opening is not None
        self.relistening, self.decision_cfg, self.routing_enabled = (
            relistening,
            decision_cfg,
            routing_enabled,
        )
        self.origin, self.parent_id, self.checkpoint, self.branch = (
            origin,
            parent_id,
            checkpoint,
            branch,
        )
        self.allow_generation, self.budget, self.admission = allow_generation, budget, admission
        self.acoustic_candidates, self.subject_generated = acoustic_candidates, subject_generated
        self.retention, self.budget_scope_id = retention, budget_scope_id
        self.cid = chain_id or uuid4().hex
        # A fork resumed from intervene() hands over its pre-registered stop event so
        # a stop requested before this thread started is not lost.
        self.stop = stop_event or threading.Event()
        self.chain = dict(
            id=self.cid,
            contract="listening-swarm/reasoning-chain/v1",
            status="running",
            origin=self.origin,
            parent_id=self.parent_id,
            created_at=now(),
            source=self.source.model_dump(),
            settings=deepcopy(self.policy),
            record_ids=[self.rid],
            record_id=self.rid,
            decisions=[],
            moves=[],
            error=None,
            interventions=[],
            landmarks=[],
            comparisons=[],
            subject_generated=self.subject_generated,
            acoustic_retrieval=deepcopy(self.acoustic_candidates),
            comparison_ids=list(dict.fromkeys(comparison_ids or []))[-8:],
            retention=deepcopy(self.retention) if self.retention else None,
        )
        if self.direct:
            self.chain["direct_settings"] = deepcopy(self.direct)
        self.paused = threading.Event()
        if chain_id:
            prepared = self.runner.get(chain_id)
            self.chain["created_at"] = prepared["created_at"]
            self.chain["landmarks"] = deepcopy(prepared.get("landmarks", []))
            self.chain["interventions"] = deepcopy(prepared.get("interventions", []))
        with self.runner.lock:
            self.runner.stops[self.cid] = self.stop
            self.runner.live[self.cid] = dict(
                chain=self.chain,
                pause=self.paused,
                policy=self.policy,
                thread=threading.current_thread(),
            )
        self.runner.save(self.chain)
        self.rules = deepcopy(self.policy["rules"])
        if self.routing_enabled:
            limits = self.decision_cfg.get("limits") or {}
            for name in ("max_steps", "max_relistens", "max_branches", "max_generations"):
                if name in limits:
                    self.rules[name] = min(self.rules[name], limits[name])
        self.counts = {"relisten": 0, "branch": 0, "generate": 0}
        self.visited = {source_identity(self.source)}

        # A circuit: station rules, the decider's circuit context, declared moves, run memory.

        self.circuit_rules = rules_from(self.policy)
        self.circuit_on = self.routing_enabled and self.circuit_rules.enabled
        self.run_memory = None
        self.circuit_state = dict(
            source_key=self.source.ref
            if self.source.kind == "radio"
            else f"{self.source.kind}:{self.source.ref}",
            layer="general",
            depth=0,
            heard_modes=[],
            heard_listening_modes=[
                m for m in (self.source.listening_mode, self.source.route_preset) if m
            ],
            declined=False,
            repeated=False,
        )
        if self.circuit_on:
            if not self.decision_cfg.get("provider_id"):
                self.decision_cfg = {**self.decision_cfg, "provider_id": "akouo"}
            self.run_memory = RunMemory(
                self.runner.call, self.budget_scope_id or self.parent_id or self.cid
            )
            if not continues:
                self.run_memory.fold(
                    source_key=self.circuit_state["source_key"],
                    akousma_id=self.rid,
                    circuit=None,
                    modes=[self.source.listening_mode or self.source.route_preset],
                )
            self.chain["circuit"] = dict(
                rules=self.circuit_rules.model_dump(),
                memory=self.run_memory.view(),
                state=deepcopy(self.circuit_state),
            )
        self.meter = Budget(self.policy.get("boundaries"))
        self.library = ChainLibrary(self.runner.call)
        self.circuit_deadline_at = time.time() + self.meter.limits.time_seconds
        self.stagnant = 0
        self.relations = set()
        self.pending_circuit = {"value": None}
        # The live window Oída holds for this circuit, if any (a window lease), and whether the
        # next listening is of that held window.
        self.lease = None
        self.relistening_lease = None
        # Stations whose capture failed: each is left out until the window named here, and the
        # loop ends after `max_failures` failures in a row.
        self.cooled = {}
        self.failed_in_a_row = 0
        # Soundings made in this loop, by purpose, and each station's last account (a digest).
        self.sounded = {}
        self.last_account = {}
        if window_lease is not None:
            self.take_lease(window_lease, self.rid)

    def check(self):
        from .transport import checkpoint as station_checkpoint

        station_checkpoint()
        _own_bound(self.meter.check)
        if self.stop.is_set():
            raise InterruptedError("Stopped after the current owner action")
        while self.paused.is_set():
            self.chain["status"] = "paused"
            self.runner.save(self.chain)
            _own_bound(self.meter.check)
            if self.stop.wait(0.2):
                raise InterruptedError("Stopped while paused")
        self.chain["status"] = "running"
        if self.checkpoint:
            self.checkpoint()

    def admit(self, kind):
        self.check()
        if self.meter.used >= self.meter.limits.max_operations:
            raise BoundReached("Compute operation budget reached")
        if self.admission:
            self.admission(kind)
        _own_bound(self.meter.admit, kind)
        self.chain["budget"] = self.meter.snapshot()
        self.runner.save(self.chain)

    def listen_owned(self, selection, operation_id, *, lease=None):
        from .listening import DECLARED_CIRCUIT, WINDOW_LEASE

        self.check()
        self.chain["active_owner_job"] = {"kind": "listening", "id": operation_id}
        self.runner.save(self.chain)
        token = DECLARED_CIRCUIT.set(self.pending_circuit["value"])
        held = WINDOW_LEASE.set(lease)
        try:
            return self.runner.listen(selection, operation_id=operation_id)
        finally:
            WINDOW_LEASE.reset(held)
            DECLARED_CIRCUIT.reset(token)
            self.chain.pop("active_owner_job", None)
            self.runner.save(self.chain)

    # A leased window (Oída holds it, Khipu names it): the exact input of a live listening, kept
    # for at most thirty minutes so the circuit can hear it again. It ends at the circuit's next
    # window, at the loop's end, or at its own expiry, and each ending leaves a receipt.

    def session_over(self):
        """Whether the session this loop belongs to has heard its windows."""
        bound = self.circuit_rules.session_windows if self.circuit_on else 0
        if bound and live_windows(self.run_memory.memory) >= bound:
            self.chain["circuit"]["session_bound_reached"] = True
            self.chain["stopping_reason"] = f"The session heard its {bound} windows"
            return True
        return False

    def cooled_now(self):
        """The stations still cooling after a failed capture, by the run's count of windows."""
        if not self.circuit_on:
            return set()
        window = self.run_memory.memory["totals"]["windows"]
        self.cooled = {key: until for key, until in self.cooled.items() if until > window}
        return set(self.cooled)

    def station_failed(self, turn, exc):
        """A live station could not be captured: cool it, go back, and let the circuit move on.

        Returns whether the loop may continue. After `max_failures` in a row it may not, and
        the failure ends the loop as any other error does.
        """
        key = self.circuit_state["source_key"]
        window = self.run_memory.memory["totals"]["windows"]
        self.failed_in_a_row += 1
        until = window + max(1, self.circuit_rules.cooldown)
        self.cooled[key] = until
        detail = str(getattr(exc, "detail", exc))[:400]
        failure = dict(
            source_key=key,
            at=now(),
            error=detail,
            cooled_until_window=until,
            failures_in_a_row=self.failed_in_a_row,
        )
        self.chain["circuit"].setdefault("station_failures", []).append(failure)
        del self.chain["circuit"]["station_failures"][:-32]
        turn.move.update(status="failed", error=detail, station_cooled=failure)
        # Nothing was heard: the move declared for it is dropped, and the circuit is back where
        # it was before the move.
        self.pending_circuit["value"] = None
        self.source = turn.source_before
        self.circuit_state["source_key"] = turn.previous_key
        self.runner.save(self.chain)
        return self.failed_in_a_row < self.circuit_rules.max_failures

    def lease_seconds(self):
        """How long a window may be held: to the loop's own deadline, never more than 30 minutes."""
        return round(max(30.0, min(1800.0, self.circuit_deadline_at - time.time())), 1)

    def take_lease(self, lease, record):
        """Note the lease Oída granted for the window `record` heard, or why there is none."""
        if not self.circuit_on or not isinstance(lease, dict):
            return
        if lease.get("status") == "leased" and lease.get("id") and lease.get("sha256"):
            self.lease = dict(
                id=lease["id"],
                sha256=lease["sha256"],
                expires_at=lease.get("expires_at"),
                source_key=self.circuit_state["source_key"],
                record_ids=[record],
            )
            self.chain["circuit"]["lease"] = deepcopy(self.lease)
        else:
            self.chain["circuit"].setdefault("not_leased", []).append(
                dict(
                    record_id=record,
                    reason=str(lease.get("reason") or "no lease was granted")[:300],
                )
            )

    def lease_for(self, record):
        """The lease that holds the window `record` heard, if it is still running."""
        lease = self.lease
        if not lease or record not in lease["record_ids"]:
            return None
        try:
            if datetime.fromisoformat(lease["expires_at"]) <= datetime.now(UTC):
                return None
        except (TypeError, ValueError):
            return None
        return lease

    def release_lease(self, reason, move=None):
        """End the lease: Oída deletes the audio and answers the receipt the chain keeps."""
        lease, self.lease = self.lease, None
        self.relistening_lease = None
        if not lease:
            return
        self.chain["circuit"].pop("lease", None)
        try:
            receipt = self.runner.call(
                "oida",
                "/sources/window-leases/" + lease["id"] + "?reason=" + quote(reason[:200], safe=""),
                method="DELETE",
                timeout=30,
            )
            kept = {
                key: receipt.get(key)
                for key in ("id", "sha256", "status", "deleted_at", "audio_deleted", "reason")
            }
        except Exception as exc:
            # Unconfirmed here; in Oída the lease still ends at its expiry, with its own receipt.
            kept = dict(
                id=lease["id"],
                sha256=lease["sha256"],
                status="release_unconfirmed",
                expires_at=lease.get("expires_at"),
                error=str(getattr(exc, "detail", exc))[:300],
            )
        kept["record_ids"] = list(lease["record_ids"])
        self.chain["circuit"].setdefault("lease_receipts", []).append(kept)
        if move is not None:
            move["lease_released"] = kept

    def original_excerpt(self, current, identifier, items=None, *, lease=True):
        # A leased live window comes first: Oída holds exactly what was heard, named by digest.
        self.relistening_lease = self.lease_for(identifier) if lease else None
        if self.relistening_lease is not None:
            return current.model_copy(
                update={
                    "kind": "radio",
                    "ref": self.relistening_lease["source_key"],
                    "start_seconds": 0,
                    "expected_source_sha256": self.relistening_lease["sha256"],
                }
            )
        retention = self.retention
        if retention and retention.get("effective_mode") == "do_not_preserve":
            raise ValueError(
                "Re-listening is unavailable because audio was not preserved under do_not_preserve policy; no fresh live capture was substituted"
            )
        if retention and retention.get("effective_mode") == "temp_buffer":
            from .retention import is_buffer_expired

            avail = retention.get("available_until")
            if is_buffer_expired(avail):
                raise ValueError(
                    f"Temporary audio buffer expired at {avail}; re-listening is refused without fresh capture; no fresh live capture was substituted"
                )
        clip = retained_clip(self.runner.call, identifier)
        if not clip:
            raise ValueError(
                "Re-listening needs the retained original excerpt; no fresh live capture was substituted"
            )
        return (
            same_source(current, kind="library", ref=clip["key"], start_seconds=0)
            if clip
            else current
        )

    def remember_comparison(self, before, after, selected, why):
        self.chain["comparisons"].append(
            dict(
                from_record_id=before,
                record_id=after,
                modality=selected.route_preset,
                model_id=selected.model_id,
                source=selected.model_dump(),
                reason=why,
                basis="Separate model accounts of the same retained excerpt; semantic agreement is not assumed.",
            )
        )

    def declare(self, turn, selected, *, depth):
        """Declare the move that produced the next listening, when a circuit runs."""
        if not self.circuit_on:
            return selected
        recorded = circuit_step(
            turn.decision,
            turn.offered if self.circuit_on else None,
            current_key=turn.previous_key,
            from_akousma_id=turn.rid,
            depth=depth,
            rules=self.circuit_rules,
            remaining=turn.request["context"]["remaining"],
            step_id=f"stp_{self.cid[:12]}_{turn.step}",
        )
        self.pending_circuit["value"] = declared_circuit(
            self.run_memory.session_id,
            self.cid,
            self.circuit_state["source_key"],
            [recorded],
            self.run_memory.memory["totals"]["windows"],
        )
        return selected

    def remember_circuit(self, turn, selected, new_id, result=None):
        """Fold the listening into the run's memory and note it on the move."""
        digest, declined = account_state(result)
        key = self.circuit_state["source_key"]
        repeated = bool(digest and self.last_account.get(key) == digest and not declined)
        if digest and not declined:
            self.last_account[key] = digest
        circuit_state, pending_circuit, chain = self.circuit_state, self.pending_circuit, self.chain
        proposal_arguments, move = turn.proposal_arguments, turn.move
        if not self.circuit_on or pending_circuit["value"] is None:
            return selected
        filled = deepcopy(pending_circuit["value"])
        pending_circuit["value"] = None
        for recorded in filled["steps"]:
            if not recorded.get("to_listening_id") and not recorded.get("to_akousma_id"):
                recorded["to_akousma_id"] = new_id
        first = filled["steps"][0]
        route = proposal_arguments.get("route") or {}
        if first["move"] in {"new_fragment", "switch_source"}:
            circuit_state.update(
                layer="general",
                depth=0,
                heard_modes=[],
                heard_listening_modes=[
                    m for m in (selected.listening_mode, selected.route_preset) if m
                ],
            )
        else:
            circuit_state["layer"] = first["layer"]
            if first["move"] == "sound":
                circuit_state["depth"] = first["depth"]
            if proposal_arguments.get("ear"):
                circuit_state["heard_modes"].append(proposal_arguments["ear"])
            for mode in (selected.listening_mode, selected.route_preset):
                if mode and mode not in circuit_state["heard_listening_modes"]:
                    circuit_state["heard_listening_modes"].append(mode)
        try:
            self.run_memory.fold(
                source_key=circuit_state["source_key"],
                akousma_id=new_id,
                circuit=filled,
                heard_as=route.get("heard_as") or [],
                modes=[selected.listening_mode or selected.route_preset],
                declined=declined,
                repeated=repeated,
            )
        except ValueError as exc:
            chain.setdefault("circuit_errors", []).append(str(exc)[:500])
        # The next decision is told what this listening came to.
        circuit_state["declined"], circuit_state["repeated"] = declined, repeated
        if first["move"] == "sound":
            purpose = proposal_arguments.get("generation_purpose")
            if purpose:
                self.sounded[purpose] = self.sounded.get(purpose, 0) + 1
        move["circuit"] = dict(
            move=first["move"],
            layer=first["layer"],
            depth=first["depth"],
            primary=route.get("primary"),
            confidence=route.get("confidence"),
            decider=first["decider"]["provider"],
            reasoning=first.get("reasoning"),
            alternative_reading=first.get("alternative_reading"),
        )
        chain["circuit"].update(memory=self.run_memory.view(), state=deepcopy(circuit_state))
        return selected

    def configured_relistening(self):
        """The comparative passes a policy configures over the retained excerpt, before any step."""
        sequence = compile_relistening_sequence(self.relistening, self.source)
        if sequence and self.source.kind != "cosmic":
            self.source = self.original_excerpt(self.source, self.rid, lease=False)
            original = self.rid
            resolved_excerpt = self.runner.call("germ", f"/library/audio/{self.source.ref}/resolve")
            source_sha256 = resolved_excerpt.get("sha256")
            duration = resolved_excerpt.get("duration")
            if (
                not isinstance(duration, (int, float))
                or not math.isfinite(duration)
                or not 0 < duration <= 60
            ):
                raise ValueError(
                    "Re-listening requires a verified retained excerpt of at most 60 seconds"
                )
            self.source = self.source.model_copy(update={"seconds": float(duration)})
            source_interval = {"start_seconds": 0.0, "seconds": float(duration)}

            if source_sha256 is not None and (
                not isinstance(source_sha256, str)
                or not re.fullmatch(r"[a-f0-9]{64}", source_sha256)
            ):
                source_sha256 = None
            if not source_sha256:
                raise ValueError(
                    "Re-listening requires a retained excerpt with a verified content hash"
                )
            self.source = self.source.model_copy(update={"expected_source_sha256": source_sha256})
            step_records = {"initial": original}
            manifest = self.chain.get("comparison_manifest") or {
                "contract": "centaur/comparison-manifest/v1",
                "initial_record_id": original,
                "source_sha256": source_sha256,
                "source_interval": source_interval,
                "basis": "Separate model accounts of the same retained excerpt; semantic agreement is not assumed.",
                "passes": [
                    dict(
                        contract="centaur/comparison-pass/v1",
                        step_id="initial",
                        record_ref=original,
                        status="retained",
                        route=self.source.route_preset,
                        modality=self.source.listening_mode,
                        context_policy="independent",
                        context_record_refs=[],
                        source_sha256=source_sha256,
                        interval=source_interval,
                        **comparison_attribution(self.initial_provenance),
                        perception_category="full_system",
                    )
                ],
                "created_at": now(),
            }
            self.chain["comparison_manifest"] = manifest

            for index, step in enumerate(sequence):
                self.check()
                if self.stop.is_set():
                    break
                step_id = step.get("id") or f"pass-{index + 1}"
                from .listening import comparative_selection

                selected = comparative_selection(self.source, step)
                step_route, step_mode = selected.route_preset, selected.listening_mode
                step_audio_contract, step_model = selected.audio_model, selected.model_id

                if self.budget and self.budget() <= len(self.chain["record_ids"]) - 1:
                    raise BudgetEnded("Discovery sound-count limit reached")

                context_policy = step.get("context_policy", "independent")
                if context_policy == "informed":
                    requested_context = step.get("context_steps") or list(step_records)
                    context_refs = [step_records[key] for key in requested_context]
                else:
                    context_refs = []

                selected.context_refs = context_refs
                self.admit("re-listening")
                move = dict(
                    action="relisten",
                    step_id=step_id,
                    status="running",
                    from_record_id=original,
                    at=now(),
                    source=selected.model_dump(),
                    context_policy=context_policy,
                    context_refs=context_refs,
                    detail=f"Configured comparative listening ({step_route}/{step_mode or 'default'}",
                )
                self.chain["moves"].append(move)
                self.runner.save(self.chain)

                t_start = time.time()
                try:
                    result = self.listen_owned(
                        selected,
                        operation_id=f"situated-{self.cid}-compare-{index}",
                    )
                except Exception as exc:
                    move.update(status="failed", error=str(exc))
                    self.runner.save(self.chain)
                    raise
                t_end = time.time()

                new_id = record_id(result)
                if not new_id:
                    move.update(
                        status="failed",
                        error="Comparative listening did not confirm an Auditum",
                    )
                    self.runner.save(self.chain)
                    raise ValueError("Comparative listening did not confirm an Auditum")

                _, event = listening_result(result)

                perception_category = "full_system"

                receipt = {
                    "contract": "centaur/comparison-pass/v1",
                    "step_id": step_id,
                    "perception_category": perception_category,
                    "requested": (
                        step_audio_contract.model_dump()
                        if step_audio_contract
                        else (
                            {
                                "provider_id": "oida_moss",
                                "model_id": step_model,
                                "deployment_id": step_model,
                            }
                            if step_model
                            else None
                        )
                    ),
                    **comparison_attribution(event.get("pass_provenance")),
                    "source_sha256": source_sha256,
                    "interval": source_interval,
                    "route": step_route,
                    "modality": step_mode or "default",
                    "context_policy": context_policy,
                    "context_record_refs": context_refs,
                    "status": "complete",
                    "record_ref": new_id,
                    "latency_ms": int((t_end - t_start) * 1000),
                }
                manifest["passes"].append(receipt)
                step_records[step_id] = new_id

                move.update(status="complete", record_id=new_id, receipt=receipt)
                self.remember_comparison(
                    original,
                    new_id,
                    selected,
                    f"Configured comparative listening ({context_policy}): {step_route}/{step_mode or 'default'}",
                )
                self.chain["record_ids"].append(new_id)
                self.rid = new_id
                self.chain["record_id"] = self.rid
                self.chain["current_source"] = selected.model_dump()
                self.visited.add(source_identity(selected))
                self.runner.save(self.chain)

    def candidates(self, turn):
        """What this step may do: the library's choices, the allowed actions, the decision request."""
        turn.items = (
            self.library.items(self.counts["generate"])
            if (
                self.source.kind in {"library", "simulated"}
                or self.rules["continuation"] != "never"
                or self.rules["relisten"] != "never"
            )
            else []
        )
        if self.rules.get("acoustic_retrieval", "off") != "off" and self.policy.get(
            "context", {}
        ).get("memories"):
            from .ecology import retrieve

            self.admit("acoustic retrieval")
            self.acoustic_candidates = retrieve(
                self.runner, self.source, self.rid, self.rules["acoustic_retrieval"]
            )
            self.chain["acoustic_retrieval"] = self.acoustic_candidates
            self.chain.setdefault("retrievals", []).append(
                dict(record_id=self.rid, **self.acoustic_candidates)
            )
            self.runner.save(self.chain)
        if self.acoustic_candidates and self.acoustic_candidates.get("status") == "complete":
            turn.keys = [r.get("library_key") for r in self.acoustic_candidates.get("results", [])]
            turn.items = sorted(
                turn.items,
                key=lambda i: (
                    turn.keys.index(i["key"]) if i["key"] in turn.keys else len(turn.keys)
                ),
            )
        from .ecology import generated_sound_ids

        generated_ids = generated_sound_ids(turn.items)
        current_item = next(
            (
                i
                for i in turn.items
                if self.source.kind in {"library", "simulated"} and i["key"] == self.source.ref
            ),
            None,
        )
        self.subject_generated = self.subject_generated or bool(
            current_item
            and (
                current_item.get("kind") == "generated"
                or current_item.get("sound_id") in generated_ids
            )
        )
        self.chain["subject_generated"] = self.subject_generated
        turn.allowed = ["stop"]
        remaining = self.budget() > len(self.chain["record_ids"]) - 1 if self.budget else True
        if self.rules["autonomous"] and remaining:
            if (
                self.rules["relisten"] != "never"
                and self.counts["relisten"] < self.rules["max_relistens"]
                and self.source.kind != "cosmic"
            ):
                turn.allowed.append("relisten")
            if self.rules["continuation"] != "never" and self.meter.limits.scope != "source":
                turn.allowed.append("continue")
            if (
                self.branch
                and self.meter.limits.scope == "discovery"
                and self.rules["branch"]
                and self.counts["branch"] < self.rules["max_branches"]
            ):
                turn.allowed.append("branch")
        if (
            self.rules["autonomous"]
            and self.allow_generation
            and self.rules["generate"]
            and self.counts["generate"] < self.rules["max_generations"]
        ):
            turn.allowed.append("generate")
        turn.request = dict(
            request_id=self.cid + "_" + str(turn.step),
            subject_generated=self.subject_generated,
            chain_id=self.cid,
            record_id=self.rid,
            comparison_ids=list(
                dict.fromkeys(self.chain["comparison_ids"] + self.chain["record_ids"][:-1])
            )[-8:],
            settings=deepcopy(self.policy),
            choices=[
                dict(key=i["key"], title=i["title"][:250])
                for i in turn.items
                if (
                    not self.acoustic_candidates
                    or self.acoustic_candidates.get("status") != "complete"
                    or i["key"] in turn.keys
                )
                and not any(
                    k[:4]
                    == ("library", i["key"], self.source.route_preset, self.source.listening_mode)
                    for k in self.visited
                )
            ][:20],
            allowed_actions=turn.allowed,
        )
        turn.controls = (
            self.runner.call("oida", "/listening/options")
            if self.routing_enabled or self.rules.get("adaptive_analysis")
            else {}
        )
        if self.rules.get("adaptive_analysis"):
            turn.request["available_analysis"] = adaptive_tasks(self.source, turn.controls)
        if self.rules.get("adaptive_windows"):
            retained = retained_clip(self.runner.call, self.rid)
            if retained and retained.get("duration"):
                turn.request["retained_seconds"] = retained["duration"]

    def routed_candidates(self, turn):
        """The router's candidates and context for this step, with the circuit's own moves."""
        # Oída owns permission-aware evidence assembly and the
        # exact submitted-context receipt. Do not persist raw host
        # record reads before the owner's retention gate.
        from .routing_candidates import candidates as route_candidates

        inquiry_plans = []
        if (
            self.policy["enabled"]
            and self.rules["autonomous"]
            and self.rid not in self.chain.get("reasoned_records", [])
        ):
            plan = self.runner.call(
                "oida", "/reasoning/workspace/routing/inquiry/" + quote(self.rid, safe="")
            )
            inquiry_plans.append(plan)
            if self.policy.get("context", {}).get("memories"):
                for relation in [
                    r for r in plan["available_relations"] if r["state"] == "available"
                ][:3]:
                    inquiry_plans.append(
                        self.runner.call(
                            "oida",
                            "/reasoning/workspace/routing/inquiry/"
                            + quote(self.rid, safe="")
                            + "?record_ref="
                            + quote(relation["record_ref"], safe=""),
                        )
                    )
        turn.offered = route_candidates(
            turn.request,
            self.rules,
            question="Investigate sonic relations, uncertainty and useful next listening questions for "
            + self.source.label,
            reasoning_enabled=bool(self.policy["enabled"] and self.rules["autonomous"]),
            already_reasoned=self.rid in self.chain.get("reasoned_records", []),
            retrieve_enabled=bool(
                self.rules["autonomous"]
                and self.policy.get("context", {}).get("memories")
                and not self.chain.get("router_retrieved")
            ),
            source=self.source,
            listening_options=circuit_options(turn.controls) if self.circuit_on else turn.controls,
            inquiry_plans=inquiry_plans,
        )
        if self.circuit_on:
            relistenable = any(c["action"] in {"relisten", "analyze"} for c in turn.offered)
            if self.lease_for(self.rid) is not None:
                # The window is held under a lease: it can be heard again, whole.
                pass
            elif relistenable and (self.retention or {}).get("effective_mode") == "do_not_preserve":
                # This run keeps no audio, and nothing of this record is held: a sounding heard
                # back, or a window whose lease has ended. A re-listening could only fail.
                turn.offered = [
                    c for c in turn.offered if c["action"] not in {"relisten", "analyze"}
                ]
                self.chain["circuit"].setdefault("not_offered", []).append(
                    dict(
                        record_id=self.rid,
                        actions=["relisten", "analyze"],
                        reason="This run keeps no audio and nothing of this listening is held, so there is nothing to re-listen.",
                    )
                )
            elif self.source.kind == "radio" and any(
                c["action"] in {"relisten", "analyze"} for c in turn.offered
            ):
                # A live station keeps no excerpt unless its rights allow one; with no
                # retained clip there is nothing to re-listen, so none is offered.
                try:
                    kept = retained_clip(self.runner.call, self.rid)
                except HTTPException:
                    kept = None
                if not kept:
                    turn.offered = [
                        c for c in turn.offered if c["action"] not in {"relisten", "analyze"}
                    ]
                    self.chain["circuit"].setdefault("not_offered", []).append(
                        dict(
                            record_id=self.rid,
                            actions=["relisten", "analyze"],
                            reason="No excerpt of this live window is retained (the station's rights keep audio temporary), so there is nothing to re-listen.",
                        )
                    )
            # A circuit over stations stays anchored to its station: after it listens to
            # what it sounded, the current source is that sound, but its next moves are
            # still a new window of the station or another station.
            on_stations = bool(self.circuit_rules.stations) and (
                self.source.kind == "radio"
                or self.circuit_state["source_key"] in self.circuit_rules.stations
            )
            if on_stations and self.rules["continuation"] != "never":
                from .source_inputs import RADIOS

                labels = {r["id"]: r.get("name") or r["id"] for r in RADIOS}
                turn.offered = [
                    c for c in turn.offered if c["action"] not in {"continue", "switch_source"}
                ] + radio_candidates(
                    self.run_memory.memory,
                    self.circuit_state["source_key"],
                    self.circuit_rules,
                    labels,
                    cooled=self.cooled_now(),
                )
            if self.circuit_rules.sounding and any(c["action"] == "generate" for c in turn.offered):
                try:
                    sounding = generation_candidates(
                        self.runner.call("germ", "/workspace/capabilities")
                    )
                except Exception:
                    sounding = []
                if sounding:
                    turn.offered = [c for c in turn.offered if c["action"] != "generate"] + sounding
            stop_offer = [c for c in turn.offered if c["action"] == "stop"]
            turn.offered = [c for c in turn.offered if c["action"] != "stop"][:23] + stop_offer[:1]
        if (
            turn.controls.get("processing_handoff")
            and self.rules.get("adaptive_analysis")
            and self.rules.get("autonomous")
            and (self.retention or {}).get("effective_mode") != "do_not_preserve"
            and any(c["action"] == "stop" for c in turn.offered)
        ):
            from .processing import review_offers

            turn.reviews = review_offers(self.runner.call, self.source)
            if turn.reviews:
                stop = next(c for c in turn.offered if c["action"] == "stop")
                rest = [c for c in turn.offered if c["action"] != "stop"]
                turn.offered = [
                    stop,
                    *rest[: 23 - len(turn.reviews)],
                    *[
                        dict(id=k, action="stop", description=v["description"], arguments={})
                        for k, v in turn.reviews.items()
                    ],
                ]
        turn.allowed = list(dict.fromkeys(c["action"] for c in turn.offered))
        turn.request["allowed_actions"] = turn.allowed
        if self.policy["enabled"] and not self.rules["autonomous"]:
            # A control that cannot reach its operation must say so: the run
            # asked for reasoning, but this workspace's situated rules offer
            # the router only "stop".
            self.chain.setdefault("not_offered", []).append(
                dict(
                    request_id=turn.request["request_id"],
                    actions=["reason", "relisten", "continue", "retrieve", "generate"],
                    reason=(
                        "The workspace's situated rules are not autonomous "
                        "(rules.autonomous is false), so the router was offered "
                        "only stop; reasoning was requested and could not run."
                    ),
                )
            )
        turn.request["context"] = {
            "contract": "telar/decision-routing/context/v1",
            "run_id": self.parent_id,
            "agent_id": self.parent_id or self.cid,
            "budget_scope_id": self.budget_scope_id or self.parent_id or self.cid,
            "workspace_id": environment_value("KHIPU_WORKSPACE_ID"),
            "owner_generation": environment_value("KHIPU_WORKSPACE_GENERATION"),
            "reasoning_job_ids": self.chain.get("reasoning_job_ids", [])[-8:],
            "source_sha256": getattr(self.source, "expected_source_sha256", None),
            "source_segment": {
                "start_seconds": self.source.start_seconds,
                "seconds": self.source.seconds,
            }
            if self.source.kind != "cosmic"
            else None,
            "fresh_until": datetime.fromtimestamp(
                min(
                    self.circuit_deadline_at,
                    time.time() + self.decision_cfg.get("limits", {}).get("deadline_seconds", 120),
                ),
                UTC,
            ).isoformat(),
            "candidates": turn.offered,
            "last_actions": [m.get("action") for m in self.chain["moves"][-3:]],
            "remaining": {
                "steps": self.rules["max_steps"] - turn.step,
                "relistens": self.rules["max_relistens"] - self.counts["relisten"],
                "generations": self.rules["max_generations"] - self.counts["generate"],
                "branches": self.rules["max_branches"] - self.counts["branch"],
            },
        }
        if self.circuit_on:
            turn.request["context"]["circuit"] = circuit_context(
                self.run_memory.memory,
                self.circuit_state["source_key"],
                self.circuit_rules,
                layer=self.circuit_state["layer"],
                depth=self.circuit_state["depth"],
                heard_modes=self.circuit_state["heard_modes"],
                heard_listening_modes=self.circuit_state["heard_listening_modes"],
                declined=self.circuit_state["declined"],
                repeated=self.circuit_state["repeated"],
                # Use counts go only to an Oída that says it takes them (0.15.1).
                used=used_counts(self.run_memory.memory, turn.offered, self.sounded)
                if "used" in (turn.controls.get("circuit_context") or [])
                else None,
            )
        turn.routing_request = {
            **turn.request,
            "settings": {
                **self.decision_cfg,
                "allowed_actions": self.decision_cfg.get("allowed_actions")
                or turn.request["allowed_actions"],
            },
        }

    def direct_stopped(self):
        return (
            self.stop.is_set()
            or self.paused.is_set()
            or bool(self.direct_stop and self.direct_stop.is_set())
        )

    def direct_inquiry(self, operation, refs=(), selection_hash=None):
        from .model_contracts import HarnessTarget

        pin = HarnessTarget.model_validate(self.direct["reasoning"])
        if pin.role != "reasoning" or (pin.provider_id, pin.model_id) != (
            self.policy["provider_id"],
            self.policy.get("model_id"),
        ):
            raise ValueError("Inquiry binding changed")
        memory = self.policy.get("context", {}).get("memories")
        if refs and not memory:
            raise ValueError("This inquiry is confined to the current account")

        def verify():
            if not selection_hash:
                if refs:
                    raise ValueError("Unbound inquiry selection")
                return
            from urllib.parse import urlencode

            query = ("?" + urlencode({"record_ref": refs}, doseq=True)) if refs else ""
            plan = self.runner.call(
                "oida", "/reasoning/workspace/routing/inquiry/" + quote(self.rid, safe="") + query
            )
            if plan.get("sha256") != selection_hash or plan.get("record_refs") != list(refs):
                raise ValueError("Inquiry relations changed before submission")

        verify()
        ids = [self.rid, *refs]
        if memory and not selection_hash:
            ids = list(
                dict.fromkeys([*ids, *self.chain["comparison_ids"], *self.chain["record_ids"][:-1]])
            )[:9]
        info, _, _ = self.runner.direct_text.invoke(
            self.source,
            pin,
            self.direct["reasoning_effort"],
            operation,
            ids,
            task="inquiry",
            question=self.direct["question"],
            output_limit=self.meter.limits.max_output_tokens,
            verify=verify,
            stopped=self.direct_stopped,
            deadline=min(self.circuit_deadline_at, time.time() + 120),
        )
        self.chain.setdefault("direct_inquiries", []).append(info)
        self.chain.setdefault("reasoned_records", []).append(self.rid)
        self.runner.save(self.chain)
        return info

    def route(self, turn):
        """Submit the routing job, wait for its decision within its deadline, cancel it otherwise."""
        if pin := self.direct.get("decision"):
            settings = turn.routing_request["settings"]
            limits = dict(settings.get("limits") or {})
            limits["max_output_tokens"] = min(
                limits.get("max_output_tokens", 1024), self.meter.limits.max_output_tokens
            )
            settings["limits"] = limits
            turn.decision, turn.direct_admission = self.runner.direct_text.route(
                self.source,
                pin,
                self.direct["decision_effort"],
                turn.routing_request,
                stopped=self.direct_stopped,
            )
            return
        submit_deadline = min(
            self.circuit_deadline_at,
            time.time() + self.decision_cfg.get("limits", {}).get("deadline_seconds", 120),
        )
        while True:
            self.check()
            try:
                routing_job = self.runner.call(
                    "oida",
                    "/reasoning/workspace/routing/jobs",
                    turn.routing_request,
                    timeout=30,
                    response_limit=4 * 1024 * 1024,
                )
                break
            except HTTPException as exc:
                if exc.status_code != 429 or time.time() >= submit_deadline:
                    raise
                self.stop.wait(0.5)
        self.chain["active_owner_job"] = {"kind": "routing", "id": turn.request["request_id"]}
        self.runner.save(self.chain)
        try:
            routing_deadline = time.monotonic() + self.decision_cfg.get("limits", {}).get(
                "deadline_seconds", 120
            )
            unanswered_reads = 0
            pause = 0.1
            while routing_job["status"] in {"queued", "running"}:
                self.check()
                if time.monotonic() >= routing_deadline:
                    raise ValueError("Routing deadline expired")
                self.stop.wait(pause)
                pause = min(0.75 if routing_job["status"] == "running" else 1.5, pause * 1.6)
                try:
                    routing_job = self.runner.call(
                        "oida",
                        "/reasoning/workspace/routing/jobs/" + turn.request["request_id"],
                        timeout=15,
                    )
                except HTTPException as exc:
                    # Reading a job's status is idempotent. An owner too busy to
                    # answer one read has not answered the job: read again until
                    # the decision's own deadline (30 October 2026: one timed-out
                    # read ended a run whose decision had completed).
                    if exc.status_code not in {502, 503}:
                        raise
                    unanswered_reads += 1
                    log.warning("Routing job status unread (%s); reading again", exc.status_code)
            if routing_job["status"] != "complete":
                raise ValueError(routing_job.get("error") or "Routing did not complete")
            turn.decision = routing_job["result"]
            turn.decision["scheduling"] = {
                key: routing_job.get(key)
                for key in (
                    "queued_at",
                    "started_at",
                    "finished_at",
                    "queue_wait_ms",
                    "execution_ms",
                )
            }
            if unanswered_reads:
                turn.decision["scheduling"]["unanswered_status_reads"] = unanswered_reads
        except BaseException:
            try:
                self.runner.call(
                    "oida",
                    "/reasoning/workspace/routing/jobs/" + turn.request["request_id"] + "/cancel",
                    {},
                    timeout=10,
                )
            except Exception:
                log.warning("Routing cancellation could not be confirmed")
            raise
        finally:
            self.chain.pop("active_owner_job", None)
            self.runner.save(self.chain)

    def decide(self, turn):
        """Who chooses the next move, and what they chose."""
        check_policy(self.source, self.policy, call=lambda path: self.runner.call("oida", path))
        self.admit("reasoning decision")
        if self.routing_enabled:
            self.routed_candidates(turn)
            self.route(turn)
        else:
            turn.decision = self.runner.call(
                "oida",
                "/reasoning/workspace/situated/decide",
                situated_request(turn.request),
                timeout=120,
                response_limit=4 * 1024 * 1024,
            )
        turn.decision.setdefault("event_type", "attention")
        stored = turn.decision
        if self.direct.get("decision"):
            # The live context includes relation terms, source labels and queries. Keep those
            # out of unprotected chain views, even when the chosen action is a refusal.
            stored = {
                k: v
                for k, v in stored.items()
                if k not in {"prepared_context", "proposal", "decision"}
            }
            stored["proposal"] = {**turn.decision["proposal"], "arguments": {}}
            stored["decision"] = {
                "summary": turn.decision["decision"]["summary"],
                "next_move": {"action": turn.decision["action"]},
            }
        self.chain["decisions"].append(stored)
        self.runner.save(self.chain)
        if turn.decision["status"] != "complete":
            raise ValueError(
                turn.decision.get("error") or "Decision is unconfirmed; no action replayed"
            )

    def admit_decision(self, turn):
        """Whether the decision may run: patience, the owner's revalidation, the receipts, the move."""
        self.check()
        from .ecology import relation_keys

        found = relation_keys({"decisions": [turn.decision]}, generated=self.subject_generated)
        moved = self.circuit_on and turn.decision["action"] in PROGRESS_ACTIONS
        self.stagnant = 0 if found - self.relations or moved else self.stagnant + 1
        self.relations.update(found)
        if self.meter.limits.stop_when_stagnant and self.stagnant >= self.meter.limits.patience:
            self.chain["stopping_reason"] = (
                "No new relation appeared within the configured patience"
            )
            return BREAK
        turn.action = turn.decision["action"]
        turn.initiator = (
            "deterministic_policy"
            if turn.decision.get("provider_id") in {"rules", "akouo", "local_structured"}
            else "model_proposed_admitted"
        )
        turn.attribution = {
            "provider_id": turn.decision.get("provider_id"),
            "requested_model_id": (turn.decision.get("proposal") or {}).get("requested_model"),
            "actual_model_id": (turn.decision.get("proposal") or {}).get("actual_model"),
            "proposal_ref": turn.decision["id"],
            "routing_basis": turn.decision.get("basis"),
        }
        from .authority import create_decision_receipt

        if self.routing_enabled:
            from .routing_candidates import validate_decision

            refusal_reason = validate_decision(turn.decision, turn.request)
            if refusal_reason:
                self.chain.setdefault("decision_receipts", []).append(
                    create_decision_receipt(
                        decision_id=turn.decision.get("id") or turn.request["request_id"],
                        action=turn.action,
                        initiator_class=turn.initiator,
                        **turn.attribution,
                        execution_state="refused",
                        summary=turn.decision.get("decision", {}).get("summary", ""),
                        is_authorizing=False,
                        refusal_reason=refusal_reason,
                    )
                )
                self.runner.save(self.chain)
                raise ValueError(refusal_reason)
            if self.direct.get("decision"):
                turn.decision["execution_admission"] = turn.direct_admission.admit(
                    turn.routing_request, turn.decision
                )
                self.chain["decisions"][-1]["execution_admission"] = turn.decision[
                    "execution_admission"
                ]
            elif turn.action != "stop":
                turn.decision["execution_admission"] = self.runner.call(
                    "oida",
                    "/reasoning/workspace/routing/admit",
                    turn.routing_request,
                    timeout=30,
                )
                if turn.decision["execution_admission"].get("status") != "admitted":
                    raise ValueError("The owner did not revalidate this decision for execution")

        if turn.action == "stop":
            selection = (turn.decision.get("proposal") or {}).get("candidate_id")
            if selection in turn.reviews:
                self.chain["processing_review"] = {**turn.reviews[selection], "record_id": self.rid}
            receipt = create_decision_receipt(
                decision_id=turn.decision["id"],
                action="stop",
                initiator_class=turn.initiator,
                **turn.attribution,
                execution_state="admitted",
                summary=turn.decision.get("decision", {}).get("summary", ""),
                is_authorizing=False,
                context_linkage="delivered_context",
            )
            self.chain.setdefault("decision_receipts", []).append(receipt)
            self.runner.save(self.chain)
            return BREAK
        if turn.action not in turn.allowed:
            refusal = create_decision_receipt(
                decision_id=turn.decision["id"],
                action=turn.action,
                initiator_class=turn.initiator,
                **turn.attribution,
                execution_state="refused",
                summary=turn.decision.get("decision", {}).get("summary", ""),
                is_authorizing=False,
                refusal_reason=f"Action '{turn.action}' is not in allowed actions {turn.allowed}",
            )
            self.chain.setdefault("decision_receipts", []).append(refusal)
            self.runner.save(self.chain)
            raise ValueError("Decision exceeded the remaining action budget")
        # Admitted by the host under operator policy. The proposal is
        # context; that it was followed does not demonstrate influence,
        # which would need a comparison this run does not make.
        receipt = create_decision_receipt(
            decision_id=turn.decision["id"],
            action=turn.action,
            initiator_class=turn.initiator,
            **turn.attribution,
            execution_state="admitted",
            summary=turn.decision.get("decision", {}).get("summary", ""),
            is_authorizing=False,
            context_linkage="delivered_context",
        )
        self.chain.setdefault("decision_receipts", []).append(receipt)
        turn.move = dict(
            action=turn.action,
            decision_id=turn.decision["id"],
            from_record_id=self.rid,
            status="planned",
            execution_state="admitted",
            initiator_class=turn.initiator,
            at=now(),
        )
        self.chain["moves"].append(turn.move)
        self.runner.save(self.chain)
        turn.previous_key = self.circuit_state["source_key"]
        turn.proposal_arguments = (turn.decision.get("proposal") or {}).get("arguments") or {}
        turn.rid = self.rid

    def reason(self, turn):
        if not self.policy["enabled"]:
            raise ValueError("Reasoning is off")
        check_policy(self.source, self.policy, call=lambda path: self.runner.call("oida", path))
        self.admit("reasoning inquiry")
        job_id = self.cid + "_inquiry_" + str(turn.step)
        if self.direct.get("reasoning"):
            move = turn.decision["decision"]["next_move"]
            info = self.direct_inquiry(
                job_id, move.get("record_refs") or [], move.get("inquiry_sha256")
            )
            turn.move.update(status="complete", direct_inquiry=info)
            self.runner.save(self.chain)
            return CONTINUE if self.rules["loop"] else BREAK
        job = self.runner.call(
            "oida",
            "/reasoning/workspace/ask",
            dict(
                request_id=job_id,
                record_id=self.rid,
                provider_id=self.policy["provider_id"],
                model_id=self.policy.get("model_id"),
                question=turn.decision["decision"]["next_move"].get("question")
                or "Investigate the retained acoustic account and its uncertain relations",
                scope={
                    "memories": bool(self.policy.get("context", {}).get("memories")),
                    "wiki": False,
                    "web": bool(self.policy.get("context", {}).get("web")),
                },
                record_refs=turn.decision["decision"]["next_move"].get("record_refs") or [],
                inquiry_sha256=turn.decision["decision"]["next_move"].get("inquiry_sha256"),
                web_query=turn.decision["decision"]["next_move"].get("web_query") or "",
                deadline_at=min(self.circuit_deadline_at, time.time() + 120),
            ),
        )
        turn.move.update(status="running", reasoning_job_id=job_id)
        self.chain["active_owner_job"] = {"kind": "reasoning", "id": job_id}
        self.runner.save(self.chain)
        deadline = time.monotonic() + 120
        while job["status"] in {"queued", "running"} and time.monotonic() < deadline:
            self.check()
            job = self.runner.call("oida", "/reasoning/workspace/jobs/" + job_id)
            if job["status"] in {"queued", "running"}:
                self.stop.wait(0.2)
        if job["status"] != "complete":
            raise ValueError(
                "Reasoning inquiry did not complete; inspect its retained job before retrying"
            )
        turn.move.update(status="complete", conversation_id=job["conversation_id"])
        turn.move["inquiry_selection"] = job.get("inquiry_selection")
        self.chain.pop("active_owner_job", None)
        self.chain.setdefault("reasoned_records", []).append(self.rid)
        self.chain.setdefault("reasoning_job_ids", []).append(job_id)
        self.runner.save(self.chain)
        if not self.rules["loop"]:
            return BREAK
        return CONTINUE

    def retrieve(self, turn):
        from .ecology import retrieve

        self.admit("router acoustic retrieval")
        self.acoustic_candidates = retrieve(self.runner, self.source, self.rid, "related")
        self.chain["router_retrieved"] = True
        self.chain["acoustic_retrieval"] = self.acoustic_candidates
        turn.move.update(status="complete", retrieval=self.acoustic_candidates)
        self.runner.save(self.chain)
        if not self.rules["loop"]:
            return BREAK
        return CONTINUE

    def generate(self, turn):
        """Sound a response; when a review is due, listen to it and take it as the next source."""
        from .resources import generation_slot

        with generation_slot():
            self.counts["generate"] += 1
            self.admit("generation")
            turn.move["status"] = "running"
            self.runner.save(self.chain)
            prompt_recipe = turn.decision["decision"]["next_move"]["reason"]
            inquiry_context = [
                item
                for item in turn.decision.get("prepared_context", {}).get("evidence", [])
                if item.get("kind") == "reasoning_hypothesis"
            ]
            if inquiry_context:
                prompt_recipe += (
                    "\nReasoning context (hypotheses, not acoustic facts): "
                    + " ".join(str(item.get("value") or "") for item in inquiry_context)[:1500]
                )
            prompt_recipe = prompt_recipe[:2000]
            selected_records = list(
                dict.fromkeys(
                    [
                        self.rid,
                        *[ref for item in inquiry_context for ref in item.get("record_refs", [])],
                    ]
                )
            )[:8]
            prompt_source = (
                "reasoner-composed"
                if not self.routing_enabled
                and self.policy.get("provider_id") not in {None, "local_structured", "rules"}
                else "code-composed"
            )
            turn.move["generation_context"] = dict(
                contract="telar/generation-context/v1",
                prompt_recipe=prompt_recipe[:2000],
                prompt_source="code-composed-with-reasoning-context"
                if inquiry_context
                else prompt_source,
                selected_records=selected_records,
                prompt_sha256=hashlib.sha256(prompt_recipe.encode()).hexdigest(),
                inquiry_inputs=[
                    {
                        key: item.get(key)
                        for key in (
                            "ref",
                            "inquiry_sha256",
                            "record_refs",
                            "answer_sha256",
                        )
                    }
                    for item in inquiry_context
                ],
                audio_references=[],
                conditioning_mode="memory",
                reasoning_ref=inquiry_context[-1]["ref"]
                if inquiry_context
                else (turn.decision["id"] if not self.routing_enabled else None),
                parent_source=dict(
                    kind=self.source.kind,
                    ref=self.source.ref,
                    route_preset=self.source.route_preset,
                ),
            )
            turn.move["generation_request_id"] = hashlib.sha256(
                (self.cid + ":" + str(turn.step)).encode()
            ).hexdigest()
            self.runner.save(self.chain)
            from .generator_selection import recheck

            body = dict(
                request_id=turn.move["generation_request_id"],
                mode="memory",
                record_ids=selected_records,
                model=turn.proposal_arguments.get("generation_model")
                or self.rules["generation_model"],
                duration=turn.proposal_arguments.get("generation_seconds")
                or self.rules["generation_seconds"],
                prompt=prompt_recipe,
                reasoning_decision_id=turn.decision["id"],
                reasoning_summary=turn.decision["decision"]["summary"],
            )
            recheck(lambda path: self.runner.call("germ", path), body)
            self.check()
            receipt = self.runner.call("germ", "/workspace/render", body)
            turn.move["jobs"] = receipt["jobs"]
            self.runner.save(self.chain)
            if not turn.move["jobs"]:
                raise ValueError("Generation returned no admitted job")
            for job in turn.move["jobs"]:
                deadline = time.monotonic() + 1800
                while time.monotonic() < deadline:
                    self.check()
                    current = read_generation_job(
                        lambda path: self.runner.call("germ", path), job["job_id"]
                    )
                    if (current.get("metrics") or {}).get("execution_state") in {
                        "interrupted",
                        "unknown",
                    }:
                        raise TimeoutError(
                            "Owner generation was interrupted; retained outcome needs review"
                        )
                    if settled_job(current):
                        break
                    time.sleep(1)
                if current["status"] != "done" or not settled_job(current):
                    raise ValueError("Generation has not completed; inspect its retained job")
                turn.move.setdefault("sounds", []).extend(
                    self.runner.call(
                        "germ",
                        "/workspace/jobs/" + job["job_id"] + "/sounds",
                    )["items"]
                )
            turn.move["status"] = "complete"
            self.runner.save(self.chain)
        if (
            self.rules.get("review_generation") or (self.circuit_on and self.circuit_rules.sounding)
        ) and turn.move.get("sounds"):
            self.check()
            if self.budget and self.budget() <= len(self.chain["record_ids"]) - 1:
                raise BudgetEnded("Discovery sound-count limit reached before generated review")
            output = turn.move["sounds"][0]
            from .ecology import generated_review_source

            selected = generated_review_source(
                self.runner.call, self.source, output, self.rid, self.rules["generation_seconds"]
            )
            self.admit("generated sound review")
            review = dict(
                action="review_generated",
                status="running",
                source_sound_key=output["key"],
                from_record_id=self.rid,
                independent_corroboration=False,
                at=now(),
            )
            self.chain["moves"].append(review)
            self.runner.save(self.chain)
            selected = self.declare(turn, selected, depth=self.circuit_state["depth"] + 1)
            # One operation to a review: a loop that sounds twice hears each sounding under its
            # own id (the owner refuses an operation id it has already run).
            reviews = sum(1 for m in self.chain["moves"] if m.get("action") == "review_generated")
            result = self.listen_owned(
                selected,
                operation_id="situated-"
                + self.cid
                + "-review"
                + ("" if reviews <= 1 else f"-{reviews}"),
            )
            reviewed_id = record_id(result)
            if not reviewed_id:
                raise ValueError("Generated review did not confirm its own Auditum")
            selected = self.remember_circuit(turn, selected, reviewed_id, result)
            review.update(
                status="complete",
                record_id=reviewed_id,
                loop_position=turn.step + 1,
            )
            self.chain.setdefault("generated_review_ids", []).append(reviewed_id)
            # T7: the completed review closes the feedback circuit —
            # the generated descendant becomes the permitted current
            # source for the next decision cycle when the loop
            # continues. Transactional: the review's Auditum exists
            # before any switch, the original source stays recorded,
            # and every bound still applies.
            self.chain["parent_source"] = dict(
                kind=self.source.kind, ref=self.source.ref, route_preset=self.source.route_preset
            )
            self.source = selected
            self.subject_generated = True
            self.rid = reviewed_id
            self.chain["record_id"] = self.rid
            self.chain["record_ids"].append(self.rid)
            self.chain["current_source"] = self.source.model_dump()
            self.visited.add(source_identity(self.source))
            self.runner.save(self.chain)
            if self.rules["loop"] and turn.step + 1 < self.rules["max_steps"]:
                return CONTINUE
            return BREAK
        return BREAK

    def select_next(self, turn):
        """Turn the decision into the next source: the same excerpt heard otherwise, another, a branch."""
        turn.source_before = self.source
        if turn.action in {"relisten", "analyze"}:
            self.counts["relisten"] += 1
            self.source = self.original_excerpt(self.source, self.rid, turn.items)
            next_move = turn.decision["decision"]["next_move"]
            adaptive = (
                next_move.get("analysis_tasks") is not None or next_move.get("segment") is not None
            )
            selected_route = next_move.get("route_preset") or self.rules["relisten_route"]
            selected_mode = next_move.get("listening_mode")
            selected_model_id = next_move.get("model_id")
            selected_audio_model = next_move.get("audio_model")
            if selected_route == self.source.route_preset and not (
                adaptive
                or selected_mode != self.source.listening_mode
                or selected_model_id
                or selected_audio_model
            ):
                turn.move.update(
                    status="blocked",
                    detail="Choose a different re-listening modality",
                )
                self.runner.save(self.chain)
                return BREAK
            update = {
                "route_preset": selected_route,
                "listening_mode": selected_mode,
            }
            if selected_model_id:
                update.update(model_id=selected_model_id, audio_model=None)
            if selected_audio_model:
                update.update(audio_model=selected_audio_model, model_id=None)
            self.source = type(self.source).model_validate(
                self.source.model_copy(update=update).model_dump()
            )
            if next_move.get("analysis_tasks") is not None:
                if not self.rules.get("adaptive_analysis") or any(
                    t not in turn.request.get("available_analysis", [])
                    for t in next_move["analysis_tasks"]
                ):
                    raise ValueError("Adaptive analysis exceeded offered capabilities")
                self.source = type(self.source).model_validate(
                    with_tasks(self.source.model_dump(), next_move["analysis_tasks"])
                )
            if next_move.get("segment") is not None:
                segment = next_move["segment"]
                if (
                    not self.rules.get("adaptive_windows")
                    or not turn.request.get("retained_seconds")
                    or segment["start_seconds"] < 0
                    or not 0 < segment["seconds"] <= 60
                    or (
                        self.source.window_bounds is not None
                        and not self.source.window_bounds[0]
                        <= segment["seconds"]
                        <= self.source.window_bounds[1]
                    )
                    or segment["start_seconds"] + segment["seconds"]
                    > turn.request["retained_seconds"]
                ):
                    raise ValueError("Adaptive segment exceeded retained excerpt")
                self.source = self.source.model_copy(
                    update={
                        "start_seconds": segment["start_seconds"],
                        "seconds": segment["seconds"],
                    }
                )
        elif turn.action in {"continue", "switch_source"} and (
            self.circuit_on and turn.proposal_arguments.get("source_kind") == "radio"
        ):
            # A circuit's move over live stations: a new window of this station, or another.
            from .source_inputs import RADIOS

            key = turn.decision["decision"]["next_move"]["source_key"]
            station = next((r for r in RADIOS if r["id"] == key), None)
            self.source = self.source.model_copy(
                update={
                    "kind": "radio",
                    "ref": key,
                    "external": None,
                    "allow_external_audio": False,
                    "label": ((station or {}).get("name") or key)[:256],
                    "start_seconds": 0,
                    "expected_source_sha256": None,
                    "declared_lineage": None,
                    "route_preset": self.opening.get("route_preset") or self.source.route_preset,
                    "listening_mode": self.opening.get("listening_mode"),
                }
            )
            # After a held window heard with another model, task or question, a new window is
            # heard as the run began.
            first = self.opening
            restored = {
                name: first.get(name)
                for name in (
                    "model_id",
                    "audio_model",
                    "harness",
                    "specialist_tasks",
                    "specialist_deployments",
                    "speech_task",
                    "focus_question",
                    "context_refs",
                )
            }
            current = self.source.model_dump()
            if any(current.get(name) != value for name, value in restored.items()):
                self.source = type(self.source).model_validate({**current, **restored})
            self.circuit_state["source_key"] = key
        elif turn.action in {"continue", "switch_source"}:
            key = turn.decision["decision"]["next_move"]["source_key"]
            item = next(i for i in turn.items if i["key"] == key)
            self.source = self.source.model_copy(
                update={
                    "kind": "library",
                    "ref": key,
                    "external": None,
                    "allow_external_audio": False,
                    "label": item["title"][:256],
                    "start_seconds": 0,
                    "expected_source_sha256": item.get("sha256"),
                    "declared_lineage": None,
                }
            )
        elif turn.action == "branch":
            self.counts["branch"] += 1
            self.admit("discovery branch search")
            turn.move["status"] = "running"
            self.runner.save(self.chain)
            self.source = self.branch(turn.decision["decision"]["next_move"]["query"])
            if self.source is None:
                turn.move.update(
                    status="blocked",
                    detail="No unvisited playable source in the permitted search locations",
                )
                self.runner.save(self.chain)
                return BREAK

    def listen_next(self, turn):
        """Listen to the chosen source and record what came of it."""
        key = source_identity(self.source)
        # A live station heard again is new audio; only a circuit's radio moves pass.
        live_window = (
            self.circuit_on
            and self.source.kind == "radio"
            and turn.action in {"continue", "switch_source"}
        )
        held = self.relistening_lease if turn.action in {"relisten", "analyze"} else None
        self.relistening_lease = None
        if held is not None:
            # The same window under another configuration: the window is part of what is heard.
            key = (*key, held["sha256"])
        if key in self.visited and not live_window:
            turn.move.update(
                status="blocked",
                detail="Repeated source and modality; cycle stopped",
            )
            self.runner.save(self.chain)
            return BREAK
        self.visited.add(key)
        self.check()
        turn.move["source"] = self.source.model_dump()
        self.runner.save(self.chain)
        self.admit("listening")
        turn.move["status"] = "running"
        self.runner.save(self.chain)
        self.source = self.declare(turn, self.source, depth=self.circuit_state["depth"])
        intent = None
        if held is not None:
            intent = {"id": held["id"], "sha256": held["sha256"]}
        elif live_window and self.rules["relisten"] != "never":
            intent = {"seconds": self.lease_seconds()}
        began = time.monotonic()
        try:
            result = self.listen_owned(
                self.source,
                operation_id="situated-" + self.cid + "-" + str(turn.step),
                lease=intent,
            )
        except Exception as exc:
            # One station's outage does not end a circuit: the station is cooled and the circuit
            # chooses again. A stop, a bound or a deadline is not an outage.
            if not (live_window and _station_outage(exc)) or not self.station_failed(turn, exc):
                raise
            return BREAK if not self.rules["loop"] else CONTINUE
        new_id = record_id(result)
        if not new_id:
            raise ValueError(
                "Listening did not confirm a new Auditum; inspect Memory before repeating"
            )
        self.failed_in_a_row = 0
        turn.move["listening"] = listening_timing(result, time.monotonic() - began)
        if live_window:
            # A new window was heard: the one held until now ends here.
            self.release_lease("the circuit moved to a new window", turn.move)
        if held is not None and self.lease is not None:
            self.lease["record_ids"].append(new_id)
            self.chain["circuit"]["lease"] = deepcopy(self.lease)
            turn.move["window_lease"] = {"id": held["id"], "sha256": held["sha256"]}
        elif intent is not None:
            self.take_lease(
                (result or {}).get("window_lease")
                or {"status": "not_leased", "reason": "the listening answered no lease"},
                new_id,
            )
        self.source = self.remember_circuit(turn, self.source, new_id, result)
        if turn.action == "relisten":
            self.remember_comparison(
                self.rid, new_id, self.source, turn.decision["decision"]["next_move"]["reason"]
            )
        self.rid = new_id
        self.chain["current_source"] = self.source.model_dump()
        self.chain["record_id"] = self.rid
        self.chain["record_ids"].append(self.rid)
        turn.move.update(status="complete", record_id=self.rid)
        self.runner.save(self.chain)
        if self.direct and not self.source.external:
            self.chain["stopping_reason"] = (
                "New listening complete. External text permission is scoped to the previous source."
            )
            return BREAK
        if not self.rules["loop"]:
            return BREAK

    def execute(self, turn):
        if turn.action == "reason":
            return self.reason(turn)
        if turn.action == "retrieve":
            return self.retrieve(turn)
        if turn.action == "generate":
            flow = self.generate(turn)
            if flow is not None:
                return flow
        flow = self.select_next(turn)
        if flow is not None:
            return flow
        return self.listen_next(turn)

    def step(self, index):
        """One step: candidates, decision, admission, execution, record."""
        turn = _Step(index)
        flow = self.candidates(turn)
        if flow is not None:
            return flow
        self.decide(turn)
        flow = self.admit_decision(turn)
        if flow is not None:
            return flow
        return self.execute(turn)

    def run(self):
        chain = self.chain
        try:
            self.configured_relistening()
            # A direct reasoner alone answers an inquiry. Only an enabled router can choose a move.
            inquiry_only = self.direct.get("reasoning") and not self.routing_enabled
            if inquiry_only:
                self.admit("reasoning inquiry")
                self.direct_inquiry(self.cid + "_inquiry_0")
            # The loop is bounded by its policy's own steps (until 13 November 2026 never more than
            # 12). A session's windows are counted across its loops by the run memory.
            for step in range(self.rules["max_steps"]):
                self.check()
                if inquiry_only or (not self.policy["enabled"] and not self.routing_enabled):
                    break
                if self.session_over():
                    break
                if self.step(step) == BREAK:
                    break
            else:
                if self.circuit_on:
                    chain["circuit"]["step_bound_reached"] = True
            chain["status"] = "complete"
        except BoundReached as exc:
            # The loop's own bound (its time window, its operations) ends it as its policy said:
            # complete, with the bound as its reason, like the patience rule. A move planned but
            # not admitted did not run. Work still in flight stays a stop, and so do a parent's
            # admission refusing more work and an operator's stop, which raise other errors
            # (30 October 2026: a circuit that reached its 12 operations was reported as failed).
            if chain.get("active_owner_job") or any(
                m.get("status") == "running" for m in chain["moves"]
            ):
                chain.update(status="stopped", error=str(exc))
            else:
                for pending in chain["moves"]:
                    if pending.get("status") == "planned":
                        pending.update(status="not_admitted", reason=str(exc))
                chain.update(status="complete", stopping_reason=str(exc))
        except Unconfirmed as exc:
            chain.update(status="needs_review", error=str(exc))
        except (InterruptedError, DirectInterrupted) as exc:
            chain.update(status="stopped", error=str(exc))
        except Exception as exc:
            from .control import Stopped

            if isinstance(exc, Stopped) and not any(
                m["status"] == "running" for m in chain["moves"]
            ):
                # The run this loop belongs to was asked to stop, and nothing was in flight: the
                # loop was stopped, it did not fail (13 November 2026: a session stopped at its
                # planned hours was recorded as failed, with no reason).
                chain.update(status="stopped", error="Stopped with its run")
            else:
                chain.update(
                    status="needs_review"
                    if any(m["status"] == "running" for m in chain["moves"])
                    else "failed",
                    error=str(getattr(exc, "detail", str(exc)))[:800],
                )
        finally:
            active = chain.get("active_owner_job")
            if active and chain["status"] != "complete":
                try:
                    self.runner.cancel_owner_job(active)
                except Exception:
                    chain["cancellation_unconfirmed"] = active
            if chain["status"] != "complete":
                for pending_move in chain["moves"]:
                    if pending_move.get("status") != "running":
                        continue
                    for job in pending_move.get("jobs", []):
                        try:
                            self.runner.call(
                                "germ", "/jobs/" + job["job_id"] + "/cancel", {}, timeout=10
                            )
                        except Exception:
                            pending_move["cancellation_unconfirmed"] = True
            if self.lease is not None:
                circuit = chain.get("circuit") or {}
                if (
                    self.in_session
                    and chain["status"] == "complete"
                    and circuit.get("step_bound_reached")
                    and not circuit.get("session_bound_reached")
                ):
                    # The session's next loop goes on from this window, so its hold goes with
                    # it (14 November 2026: the loop released it, and the window each loop
                    # ended on, a third of a session's windows, was heard once).
                    circuit["lease_handed_on"] = deepcopy(self.lease)
                    circuit.pop("lease", None)
                    self.lease = self.relistening_lease = None
                else:
                    self.release_lease(
                        "the circuit ended"
                        if chain["status"] == "complete"
                        else "the circuit stopped"
                    )
            chain["budget"] = self.meter.snapshot()
            self.runner.save(chain)
            with self.runner.lock:
                self.runner.stops.pop(self.cid, None)
                self.runner.live.pop(self.cid, None)
        return chain_view(chain)


class _Step:
    """The state of one step, shared by the stretches that make it."""

    def __init__(self, index):
        self.step = index
        self.keys = []
        self.reviews = {}
        self.offered = None
        self.routing_request = None

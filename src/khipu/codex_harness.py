"""Khipu's Codex App Server adapter. One fresh authenticated model list per turn."""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ConfigDict, Field

from .codex_listening import inputs
from .codex_transport import VERSION, Settings, session
from .harness_listening import IDENTIFIER, INSTRUCTIONS, DirectListener, Effort, Report, account
from .harness_runtime import Interrupted, Refused, Settlement, Usage
from .harness_text import INSTRUCTIONS as TEXT_INSTRUCTIONS
from .harness_text import TextPacket, TextRejected, text_models
from .model_contracts import Contract, HarnessCapability, HarnessTarget

BINDING = dict(harness_id="codex", transport="codex_app_server", role="listening")


class EffortOption(Contract):
    model_config = ConfigDict(extra="ignore")
    reasoningEffort: Effort


class Model(Contract):
    model_config = ConfigDict(extra="ignore")
    model: str = Field(pattern=f"^{IDENTIFIER.pattern}$")
    hidden: bool
    inputModalities: list[str]
    supportedReasoningEfforts: list[EffortOption]
    defaultReasoningEffort: Effort


def _offer(model, deployment):
    efforts = [option.reasoningEffort for option in model.supportedReasoningEfforts]
    if (
        model.hidden
        or "text" not in model.inputModalities
        or model.defaultReasoningEffort not in efforts
        or len(set(efforts)) != len(efforts)
    ):
        return None
    target = HarnessTarget(
        **BINDING, provider_id="openai", model_id=model.model, deployment_id=deployment
    )
    capability = HarnessCapability(
        **BINDING,
        target=target,
        provider_available=True,
        authenticated=True,
        audio_input="audio" in model.inputModalities,
        text_input=True,
        locality="external",
        operations=["listening"],
        qualification="advertised",
        verified=False,
    )
    return dict(
        capability=capability.model_dump(),
        efforts=efforts,
        default_effort=model.defaultReasoningEffort,
    )


def catalog(rpc, settings):
    identity = rpc.call("account/read", {"refreshToken": False})
    auth = identity.get("account")
    if not isinstance(auth, dict) or auth.get("type") != "chatgpt" or not identity.get("userId"):
        raise Refused("A signed-in ChatGPT subscription is required")
    # Invalidate a pin when the operator replaces the login or executable. Do
    # not expose any account fields, credential contents or filesystem names.
    info = Path(settings.auth_file).stat()
    basis = [
        settings.sha256,
        identity["userId"],
        auth.get("workspaceName"),
        info.st_ino,
        info.st_mtime_ns,
    ]
    deployment = "codex_" + hashlib.sha256(json.dumps(basis).encode()).hexdigest()
    cursor, seen, rows = None, set(), []
    for _ in range(16):
        page = rpc.call(
            "model/list",
            dict(limit=100, cursor=cursor, includeHidden=False, modelProvider="openai"),
        )
        if not isinstance(page.get("data"), list) or len(page["data"]) > 100:
            raise Refused("Invalid Codex catalog")
        for row in page["data"]:
            try:
                model = Model.model_validate(row)
            except ValueError:
                continue
            if item := _offer(model, deployment):
                rows.append(item)
        cursor = page.get("nextCursor")
        if cursor is None:
            audio = [row for row in rows if row["capability"]["audio_input"]]
            names = [item["capability"]["target"]["model_id"] for item in audio]
            if len(set(names)) != len(names):
                raise Refused("Ambiguous Codex catalog")
            return dict(
                version=VERSION,
                authenticated=True,
                billing="subscription",
                models=audio,
                text_models=text_models(rows),
            )
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            break
        seen.add(cursor)
    raise Refused("Incomplete Codex model catalog")


def _id(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise Refused("Invalid Codex identity")
    return value


def start_thread(rpc, target, effort):
    started = rpc.call(
        "thread/start",
        dict(
            model=target.model_id,
            modelProvider="openai",
            allowProviderModelFallback=False,
            ephemeral=True,
            environments=[],
            isolatedDynamicTools=True,
            dynamicTools=[],
            sandbox="read-only",
            approvalPolicy="never",
            baseInstructions=INSTRUCTIONS if target.role == "listening" else TEXT_INSTRUCTIONS,
            developerInstructions="Return one structured listening report. Include limitations even if the clip is silent."
            if target.role == "listening"
            else "Return the requested structured text report.",
        ),
    )
    thread = started.get("thread")
    if (
        not isinstance(thread, dict)
        or thread.get("ephemeral") is not True
        or thread.get("environments") != []
        or thread.get("turns") != []
        or any(
            thread.get(k)
            for k in ("path", "parentThreadId", "forkedFromId", "attachedToThreadId", "projectId")
        )
        or started.get("isolatedDynamicTools") is not True
        or started.get("instructionSources") != []
        or started.get("approvalPolicy") != "never"
        or started.get("sandbox") != {"type": "readOnly", "networkAccess": False}
        or any(
            obj.get("modelProvider") != "openai"
            or obj.get("model") != target.model_id
            or obj.get("reasoningEffort") != effort
            for obj in (started, thread)
        )
    ):
        raise Refused("Codex did not confirm the selected model, effort and isolated thread")
    return _id(thread.get("id"))


@dataclass
class Turn:
    thread: str
    turn: str
    model: str
    usage: dict | None = None
    reroutes: list = field(default_factory=list)
    answer: tuple | None = None
    error: str | None = None
    provider_error: str | None = None

    def failure(self, error):
        code = error.get("codexErrorInfo") if isinstance(error, dict) else None
        # Raw provider messages and additional details can echo the input.
        if isinstance(code, str) and code in {
            "contextWindowExceeded",
            "sessionBudgetExceeded",
            "usageLimitExceeded",
            "rateLimitExceeded",
            "serverOverloaded",
            "modelNotFound",
            "unauthorized",
            "badRequest",
            "internalServerError",
            "inferenceHookDenied",
        }:
            self.provider_error = code
        elif not self.provider_error:
            self.provider_error = "other"
        self.error = "provider_error"

    def item(self, item, complete):
        if not isinstance(item, dict) or item.get("type") not in (
            "userMessage",
            "reasoning",
            "agentMessage",
        ):
            raise Refused("Unexpected Codex tool or item")
        if (
            item["type"] != "agentMessage"
            or not complete
            or item.get("phase") in ("commentary", "partial_answer")
        ):
            return
        candidate = (item.get("id"), item.get("text"))
        if (
            item.get("phase") not in (None, "final_answer")
            or item.get("memoryCitation")
            or not isinstance(candidate[1], str)
            or not isinstance(candidate[0], str)
            or not candidate[0]
            or (self.answer and self.answer != candidate)
        ):
            self.error = "malformed_report"
        self.answer = candidate

    def observe(self, method, params):
        if (
            params.get("threadId", self.thread) != self.thread
            or params.get("turnId", self.turn) != self.turn
        ):
            raise Refused("Unrelated Codex notification")
        if method == "thread/settings/updated":
            settings = params.get("threadSettings")
            if (
                not isinstance(settings, dict)
                or settings.get("model") != self.model
                or settings.get("modelProvider") != "openai"
            ):
                raise Refused("Codex model settings changed mid-turn")
        if method in ("turn/started", "turn/completed"):
            turn = params.get("turn")
            if (
                params.get("threadId") != self.thread
                or not isinstance(turn, dict)
                or turn.get("id") != self.turn
            ):
                raise Refused("Mismatched Codex completion")
            if method == "turn/completed":
                if turn.get("status") not in ("completed", "interrupted", "failed"):
                    raise Refused("Unknown Codex completion status")
                if turn.get("error"):
                    self.failure(turn["error"])
                items = turn.get("items", [])
                if not isinstance(items, list):
                    raise Refused("Invalid Codex completion items")
                for item in items:
                    self.item(item, True)
                return turn["status"]
            return
        if method not in {
            "model/rerouted",
            "thread/tokenUsage/updated",
            "item/started",
            "item/completed",
            "error",
        }:
            return
        if params.get("threadId") != self.thread or params.get("turnId") != self.turn:
            raise Refused("Unattributed Codex notification")
        if method == "model/rerouted":
            if params.get("fromModel") != self.model:
                raise Refused("Inconsistent Codex reroute")
            self.model = _id(params.get("toModel"))
            self.reroutes.append(self.model)
        elif method == "thread/tokenUsage/updated":
            usage = params.get("tokenUsage")
            total = usage.get("total") if isinstance(usage, dict) else None
            keys = (
                "inputTokens",
                "outputTokens",
                "totalTokens",
                "reasoningOutputTokens",
                "cachedInputTokens",
            )
            if not isinstance(total, dict) or any(
                type(total.get(k)) is not int or not 0 <= total[k] <= 10**12 for k in keys
            ):
                raise Refused("Invalid Codex token usage")
            if total["totalTokens"] != total["inputTokens"] + total["outputTokens"] or (
                self.usage and total["totalTokens"] < self.usage["totalTokens"]
            ):
                raise Refused("Inconsistent Codex token usage")
            self.usage = {k: total[k] for k in keys}
        elif method == "error":
            if params.get("willRetry") is not False:
                raise Refused("Codex retry refused")
            self.failure(params.get("error"))
        else:
            self.item(params.get("item"), method == "item/completed")

    def finish(self, request, window, status):
        usage = Usage(tokens=self.usage["totalTokens"] if self.usage else None)
        error = self.error
        if status != "completed":
            error = status
        elif self.reroutes:
            error = "rerouted"
        elif usage.tokens and usage.tokens > request.tokens:
            error = "reservation_exceeded"
        report = None
        if not error:
            try:
                text = self.answer[1] if self.answer else None
                report = (
                    window.decode(text, self.usage)
                    if isinstance(window, TextPacket)
                    else account(request, window, text, version=VERSION)
                )
            except TextRejected as exc:
                error = str(exc)
            except (ValueError, TypeError, Refused):
                error = "malformed_report"
        receipt = dict(
            operation=request.operation,
            requested=request.target.model_dump(),
            effective_model=self.model,
            model_basis="app_server_thread_and_reroute_events",
            reroutes=self.reroutes,
            effort=window.effort,
            version=VERSION,
            thread_id=self.thread,
            turn_id=self.turn,
            completion=status,
            error=error,
            provider_error=self.provider_error,
            usage=self.usage,
            billing="subscription",
            **(
                {"text": window.evidence()}
                if isinstance(window, TextPacket)
                else {"audio": window.evidence()}
            ),
        )
        return Settlement(receipt=receipt, result=report), usage


@dataclass(frozen=True)
class CodexWorker(DirectListener):
    harness_id = "codex"
    settings: Settings

    def discover(self, deadline, cancelled):
        with session(self.settings, None, deadline, cancelled) as rpc:
            return catalog(rpc, self.settings)

    def __call__(self, request, packet, *, deadline, cancelled, submit):
        target = request.target
        with session(self.settings, packet.effort, deadline, cancelled) as rpc:
            self.select(target, catalog(rpc, self.settings), packet.effort)
            thread = start_thread(rpc, target, packet.effort)
            response = rpc.call(
                "turn/start",
                dict(
                    threadId=thread,
                    input=packet.inputs() if isinstance(packet, TextPacket) else inputs(packet),
                    model=target.model_id,
                    effort=packet.effort,
                    outputSchema=packet.schema()
                    if isinstance(packet, TextPacket)
                    else Report.model_json_schema(),
                    approvalPolicy="never",
                ),
                submit=submit,
            )
            turn = response.get("turn")
            if not isinstance(turn, dict) or turn.get("status") != "inProgress":
                raise Refused("Missing Codex turn start")
            state = Turn(thread, _id(turn.get("id")), target.model_id)
            stopping = False
            while True:
                try:
                    status = state.observe(*rpc.event())
                except Interrupted:
                    if stopping:
                        raise
                    stopping = True
                    rpc.interrupt(thread, state.turn)
                    continue
                if status:
                    return state.finish(request, packet, status)

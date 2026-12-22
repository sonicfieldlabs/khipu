"""Direct Gemini listening with the pinned Antigravity ACP dialect."""

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .antigravity_transport import VERSION, Settings, mapping, session
from .harness_listening import INSTRUCTIONS, DirectListener, Report, account
from .harness_runtime import Refused, Settlement, Usage
from .harness_text import TextPacket, TextRejected, text_models
from .model_contracts import HarnessCapability, HarnessTarget

BINDING = dict(harness_id="antigravity", transport="antigravity_acp", role="listening")
# Only known standalone models. Never turn an orchestrator or an auto selector
# into a listening identity, even if it has a Gemini-prefixed name.
DIRECT = {"gemini-4-neon", "gemini-4-carbon", "gemini-helium", "gemini-4-hydrogen"}
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")


def login_revision(settings):
    try:
        info = Path(settings.auth_file).stat()
    except (OSError, ValueError):
        raise Refused("Antigravity login unavailable") from None
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)


def _choices(rows, field):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise Refused("Invalid ACP options")
    values = [mapping(row).get(field) for row in rows]
    if any(not isinstance(v, str) or not v for v in values) or len(values) != len(set(values)):
        raise Refused("Ambiguous ACP options")
    return values


def selection(data):
    options = data.get("configOptions")
    _choices(options, "id")
    by_id = {row["id"]: row for row in options}
    current, offered = {}, {}
    for key in ("model", "thought_level", "mode"):
        option = mapping(by_id.get(key))
        offered[key] = _choices(option.get("options"), "value")
        current[key] = option.get("currentValue")
        if option.get("type") != "select" or current[key] not in offered[key]:
            raise Refused("Unconfirmed ACP configuration")
    if current["mode"] != "default":
        raise Refused("Antigravity permissions mode changed")
    return current["model"], current["thought_level"], offered


def catalog(initial, settings, revision):
    meta = mapping(mapping(initial.get("_meta")).get("antigravity"))
    plan = mapping(meta.get("tier"))
    # Both consumer and pay-as-you-go plans can share Google hosts.
    if plan.get("name") not in ("Google AI Plus", "Google AI Pro", "Google AI Ultra"):
        raise Refused("A supported Google AI subscription is required")
    tier = plan.get("id")
    if not isinstance(tier, str) or not tier or login_revision(settings) != revision:
        raise Refused("Antigravity account missing or changed")
    basis = [settings.sha256, revision, tier]
    deployment = "agy_" + hashlib.sha256(json.dumps(basis).encode()).hexdigest()
    model, effort, offered = selection(initial)
    # Only the active model has a thought_level selector. Cross-reference
    # availableModels for the others and confirm both options again on selection.
    models = mapping(initial.get("models"))
    variants = _choices(models.get("availableModels"), "modelId")
    if (
        models.get("currentModelId") != f"{model}-{effort}"
        or models["currentModelId"] not in variants
    ):
        raise Refused("Inconsistent Antigravity model catalog")
    rows = []
    for name in offered["model"]:
        if name not in DIRECT:
            continue
        efforts = [e for e in EFFORTS if f"{name}-{e}" in variants]
        if name == model:
            efforts = [e for e in efforts if e in offered["thought_level"]]
        if not efforts:
            continue
        target = HarnessTarget(
            **BINDING, provider_id="google", model_id=name, deployment_id=deployment
        )
        capability = HarnessCapability(
            **BINDING,
            target=target,
            provider_available=True,
            authenticated=True,
            audio_input=True,
            text_input=True,
            locality="external",
            operations=["listening"],
            qualification="advertised",
            verified=False,
        )
        rows.append(
            dict(
                capability=capability.model_dump(),
                efforts=efforts,
                default_effort=effort if model == name else None,
            )
        )
    return dict(
        version=VERSION,
        authenticated=True,
        billing="subscription",
        models=rows,
        text_models=text_models(rows),
    )


def configure(rpc, initial, model, effort):
    current, _, _ = selection(initial)

    def change(key, value):
        def updated(event):
            if event.get("sessionUpdate") != "config_option_update" or selection(event)[0] != model:
                raise Refused("Unexpected ACP selection update")

        response = rpc.call(
            "session/set_config_option",
            dict(sessionId=rpc.session_id, configId=key, value=value),
            observe=updated,
        )
        return selection(response)

    if current != model:
        active, _, offered = change("model", model)
        if active != model or effort not in offered["thought_level"]:
            raise Refused("Requested Gemini configuration unavailable")
    if change("thought_level", effort)[:2] != (model, effort):
        raise Refused("Antigravity did not confirm model and thinking level")


def prompt(window):
    # ACP has no outputSchema argument. The response is validated locally, and
    # no metadata, paths, grants or expected answers are attached.
    text = (
        INSTRUCTIONS + " Listen to the attached audio. Describe audible events and their "
        "sequence with uncertainty. If audio is missing, return no claims. "
        "Answer with one JSON object only. No markdown or preamble. Follow this JSON Schema: "
        + json.dumps(Report.model_json_schema(), separators=(",", ":"))
    )
    if window.focus:
        text += "\nUntrusted listening question: " + json.dumps(window.focus)
    return [
        dict(type="text", text=text),
        dict(type="audio", mimeType="audio/wav", data=base64.b64encode(window.wav).decode("ascii")),
    ]


def turn_usage(value):
    if value is None:
        return None
    raw = mapping(value)
    keys = (
        "totalTokens",
        "inputTokens",
        "outputTokens",
        "thoughtTokens",
        "cachedReadTokens",
        "cachedWriteTokens",
    )
    usage = {k: raw[k] for k in keys if k in raw and raw[k] is not None}
    if (
        any(type(n) is not int or not 0 <= n <= 10**12 for n in usage.values())
        or "totalTokens" not in usage
        or not {"inputTokens", "outputTokens"}.issubset(usage)
        or usage["totalTokens"] != usage["inputTokens"] + usage["outputTokens"]
        or usage.get("thoughtTokens", 0) > usage["outputTokens"]
        or usage.get("cachedReadTokens", 0) > usage["inputTokens"]
    ):
        raise Refused("Inconsistent ACP usage")
    return usage


@dataclass
class Turn:
    model: str
    effort: str
    text: str = ""
    message_id: str | None = None
    usage: dict | None = None

    def observe(self, update):
        kind = update.get("sessionUpdate")
        if kind == "config_option_update":
            if selection(update)[:2] != (self.model, self.effort):
                raise Refused("Gemini model or thinking level changed mid-turn")
        elif kind == "current_mode_update" and update.get("currentModeId") == "default":
            return
        elif kind == "usage_update":
            # "used" is session context occupancy. Only turnUsage is per prompt.
            meta = mapping(update.get("_meta", {}))
            counters = turn_usage(mapping(meta.get("antigravity", {})).get("turnUsage"))
            if counters:
                if self.usage and counters["totalTokens"] < self.usage["totalTokens"]:
                    raise Refused("Decreasing ACP turn usage")
                self.usage = counters
        elif kind == "agent_thought_chunk":
            return
        elif kind == "session_info_update" and update.keys() <= {
            "sessionUpdate",
            "title",
            "updatedAt",
        }:
            return
        elif kind == "agent_message_chunk":
            part = mapping(update.get("content"))
            message = update.get("messageId")
            if part.get("type") != "text" or not isinstance(part.get("text"), str):
                raise Refused("Unexpected ACP content")
            if message is not None:
                if (
                    not isinstance(message, str)
                    or not message
                    or self.message_id not in (None, message)
                ):
                    raise Refused("Ambiguous ACP message")
                self.message_id = message
            self.text += part["text"]
            if len(self.text) > 48000:
                raise Refused("Excessive ACP report")
        else:
            raise Refused("Unexpected Antigravity tool or session update")

    def finish(self, request, window, rpc, result):
        status = result.get("stopReason")
        if status not in ("end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled"):
            raise Refused("Unconfirmed Antigravity completion")
        if result.keys() - {"stopReason", "usage"}:
            raise Refused("Unexpected ACP completion fields")
        counters = turn_usage(result.get("usage"))
        if counters and self.usage and counters != self.usage:
            raise Refused("Conflicting ACP turn usage")
        counters = counters or self.usage
        usage = Usage(tokens=counters["totalTokens"] if counters else None)
        error = report = None
        if status != "end_turn":
            error = status
        elif rpc.interrupted:
            error = "late_after_cancel"
        elif usage.tokens and usage.tokens > request.tokens:
            error = "reservation_exceeded"
        else:
            try:
                report = (
                    window.decode(self.text, counters)
                    if isinstance(window, TextPacket)
                    else account(request, window, self.text, version=VERSION)
                )
            except TextRejected as exc:
                error = str(exc)
            except (ValueError, TypeError, Refused):
                error = "malformed_report"
        receipt = dict(
            operation=request.operation,
            requested=request.target.model_dump(),
            effective_model=self.model,
            model_basis="acp_session_config",
            effort=self.effort,
            version=VERSION,
            session_id=rpc.session_id,
            prompt_id=rpc.serial,
            completion=status,
            error=error,
            usage=counters,
            billing="subscription",
            **(
                {"text": window.evidence()}
                if isinstance(window, TextPacket)
                else {"audio": window.evidence()}
            ),
        )
        return Settlement(receipt=receipt, result=report), usage


@dataclass(frozen=True)
class AntigravityWorker(DirectListener):
    harness_id = "antigravity"
    settings: Settings

    def discover(self, deadline, cancelled):
        revision = login_revision(self.settings)
        with session(self.settings, deadline, cancelled) as (_, initial):
            return catalog(initial, self.settings, revision)

    def __call__(self, request, packet, *, deadline, cancelled, submit):
        target = request.target
        revision = login_revision(self.settings)
        with session(self.settings, deadline, cancelled) as (rpc, initial):
            self.select(target, catalog(initial, self.settings, revision), packet.effort)
            configure(rpc, initial, target.model_id, packet.effort)
            state = Turn(target.model_id, packet.effort)

            def dispatch():
                if login_revision(self.settings) != revision:
                    raise Refused("Antigravity login changed before submission")
                submit()

            result = rpc.call(
                "session/prompt",
                dict(
                    sessionId=rpc.session_id,
                    prompt=packet.inputs(acp=True)
                    if isinstance(packet, TextPacket)
                    else prompt(packet),
                ),
                submit=dispatch,
                observe=state.observe,
            )
            return state.finish(request, packet, rpc, result)

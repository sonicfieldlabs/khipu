"""H6 exercises both wire adapters, the owner HTTP boundary and the actual loops offline."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import test_sessions
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_antigravity_harness import station as google_station  # noqa: F401
from test_codex_harness import station as openai_station  # noqa: F401
from test_situated import routing_fixture

from khipu import direct_text
from khipu.compatibility import workspace_headers
from khipu.external_access import ExternalAccess
from khipu.harness_runtime import Refused
from khipu.listening import Selection
from khipu.model_contracts import DecisionSettings
from khipu.run_contracts import RunOptions, Start
from khipu.server import create_app
from khipu.sessions import Recursion

world = test_sessions.world
BASE = "/api/owner/harnesses/"
ANSWER = dict(summary="Private hypothesis", evidence=["A1"], limitations=["No audio here"])
GRANTS = dict(allow_external_text=True, allow_external_memory=True, allow_external_speech=True)
ORIGINS = {"oida": "http://127.0.0.1:19991"}


def choice(name):
    return dict(candidate_id=name, rationale="Private rationale")


def bind(source):
    source.external = ExternalAccess(
        kind=source.kind, ref=source.ref, text=True, memory=True, speech=True
    )
    return source


@pytest.fixture(params=["openai_station", "google_station"])
def direct(request, monkeypatch):
    station = request.getfixturevalue(request.param)
    s = station
    state = SimpleNamespace(reads=[], change=0, refuse=0, origin="file")

    def fetch(origin, path, **kwargs):
        assert origin == ORIGINS["oida"] and path.endswith("/archive/evidence")
        ids = json.loads(kwargs["data"])["ids"]
        state.reads.append(ids)
        if state.refuse == len(state.reads):
            raise HTTPException(423, "Withheld")

        def row(rid):
            return dict(
                record_ref=rid,
                record_sha256="d" * 64,
                origin=state.origin,
                event_sha256=("a" if state.change == len(state.reads) else "b") * 64,
                source_sha256="d" * 64,
                start_seconds=None,
                seconds=None,
                summary="A soft click",
                observations=["Retained interpreted account: a tone"],
                limitations=["Uncertain"],
            )

        return dict(contract="oida/external-accounts/v1", accounts=[row(i) for i in ids])

    monkeypatch.setattr(direct_text, "owner_request", fetch)

    def client():
        app = create_app(owner_urls=ORIGINS, workspace_registry=s.registry, workspace_context=s.ctx)
        return TestClient(
            app, client=("127.0.0.1", 5551), headers=workspace_headers(s.ctx.id, s.ctx.generation)
        )

    c = client()
    pin = dict(s.target, role="reasoning")
    dec = dict(s.target, role="decision")
    cfg = DecisionSettings(
        enabled=True,
        provider_id=pin["provider_id"],
        model_id=pin["model_id"],
        allow_external_text=True,
    ).model_dump()
    src = bind(Selection(kind="library", ref="a" * 64, label="Private name", model_id="instruct"))
    data = dict(
        target=pin,
        effort="high",
        operation="research",
        question="Which uncertainties?",
        records=[dict(id="akm_1", sha256="d" * 64)],
        **GRANTS,
    )

    def reply(*responses):
        it = iter(responses)
        s.script.before_submit = lambda: setattr(s.script, "text", json.dumps(next(it)))

    def prompts():
        return [
            p.get("input", p.get("prompt"))
            for method, p in s.script.calls
            if method in ("turn/start", "session/prompt")
        ]

    return SimpleNamespace(**locals(), service=c.app.state.direct_text)


def test_discovery_and_inquiry_are_separate_from_audio(direct):
    d = direct
    catalog = d.c.post(BASE + d.pin["harness_id"] + "/discover").json()
    for pin in (d.pin, d.dec):
        assert catalog["text_models"][pin["role"]][0]["capability"]["target"] == pin
    d.reply(ANSWER)
    result = d.c.post(BASE + "inquire", json=d.data)
    assert result.status_code == 200, result.text
    assert result.json()["report"] == ANSWER
    assert result.json()["effective_model"] == d.pin["model_id"]
    assert result.json()["accounts"] == {"A1": "akm_1"}
    (blocks,) = d.prompts()
    assert [item["type"] for item in blocks] == ["text"]
    assert "A soft click" in str(blocks)
    for private in ("akm_1", "d" * 64, "Private name", "Private hypothesis", "auth.json"):
        assert private not in str(blocks)
    job = d.c.get(BASE + "jobs/research").json()
    assert "audio" not in job["receipt"] and job["receipt"]["text"]["task"] == "inquiry"
    assert "Private hypothesis" not in str(job) and "akm_1" not in str(job)
    assert d.c.post(BASE + "inquire", json=d.data).status_code == 409
    assert len(d.prompts()) == 1
    d.s.config.unlink()
    reopened = d.client()
    assert reopened.get(BASE + "jobs/research/answer").json()["report"] == ANSWER
    d.state.refuse = len(d.state.reads) + 2
    assert reopened.get(BASE + "jobs/research/answer").status_code == 423
    assert (
        reopened.get(
            BASE + "jobs/research/answer", headers={"X-Khipu-Agent": "fixture"}
        ).status_code
        == 403
    )


def test_comparison_requires_all_citations_and_exact_records(direct):
    d = direct
    body = d.data
    assert d.c.post(BASE + "synthesize", json=body).status_code == 422
    body["records"].append(dict(id="akm_2", sha256="e" * 64))
    assert d.c.post(BASE + "synthesize", json=body).status_code == 409
    assert not d.prompts()
    body["records"][1]["sha256"] = "d" * 64
    a = dict(ANSWER, agreements=["One tone"], disagreements=[], omissions=[])
    d.reply(a, dict(a, evidence=["A1", "A2"]))
    assert d.c.post(BASE + "synthesize", json=body).status_code == 409
    assert d.c.get(BASE + "jobs/research").json()["status"] == "rejected"
    response = d.c.post(BASE + "synthesize", json=dict(body, operation="second"))
    assert response.status_code == 200, response.text
    assert response.json()["report"]["agreements"] == ["One tone"]
    d.state.change = len(d.state.reads) + 1
    assert d.c.get(BASE + "jobs/second/answer").status_code == 423


def test_no_permission_no_probe_no_answer(direct):
    d = direct
    for name in GRANTS:
        assert d.c.post(BASE + "inquire", json=d.data | {name: False}).status_code == 403
    assert (
        d.c.post(BASE + "inquire", json=d.data, headers={"X-Khipu-Agent": "someone"}).status_code
        == 403
    )
    assert d.c.post(BASE + "inquire", json=dict(d.data, target=d.dec)).status_code == 422
    assert not d.state.reads
    d.state.origin = "system-output"
    assert d.c.post(BASE + "inquire", json=d.data).status_code == 409
    assert not d.s.script.calls


@pytest.mark.parametrize("index", [1, 2, 3, 5])
def test_withdrawal_at_each_boundary(direct, index):
    d = direct
    d.state.refuse = index
    d.reply(ANSWER)
    value = d.c.post(BASE + "inquire", json=d.data)
    assert value.status_code == 423, value.text
    status = d.service.runtime.ledger.status("research")
    assert status == (None if index == 1 else "cancelled" if index == 2 else "complete")
    if index <= 3:
        assert d.c.get(BASE + "jobs/research/answer").status_code == 404


def route_request(d):
    offered = [
        dict(
            id="again",
            action="relisten",
            description="Secret title",
            arguments={"source_key": "/private/file.wav", "listening_mode": "ambient"},
        ),
        dict(
            id="next",
            action="switch_source",
            description="Private name",
            arguments={"source_key": "secret"},
        ),
    ]
    return dict(
        request_id="direct-step",
        record_id="akm_1",
        chain_id="here",
        settings=d.cfg,
        allowed_actions=["relisten", "switch_source"],
        context=dict(
            candidates=offered,
            remaining={"relistens": 1},
            fresh_until=(datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
        ),
    )


def route(d, request):
    return d.service.route(d.src, d.dec, "high", request, stopped=lambda: False)


def test_only_ids_cross_the_boundary_and_revalidation_is_local(direct):
    d = direct
    req = route_request(d)
    d.reply(choice("next"))
    result, gate = route(d, req)
    assert result["action"] == "switch_source" and result["proposal"]["arguments"] == dict(
        source_key="secret"
    )
    assert gate.admit(req, result)["authority"] == "khipu"
    assert "Private rationale" not in str(result)
    for token in ("secret", "Private name", "Secret title", "/private", "akm_1"):
        assert token not in str(d.prompts())
    d.state.change = len(d.state.reads) + 1
    with pytest.raises(HTTPException, match="changed"):
        gate.admit(req, result)
    with pytest.raises(Refused, match="changed"):
        gate.admit(req, dict(result, action="relisten"))
    req["context"]["candidates"][0]["arguments"]["source_key"] = "swap"
    with pytest.raises(Refused, match="changed"):
        gate.admit(req, result)


@pytest.mark.parametrize(
    "case", ["args", "invented", "disallowed", "exhausted", "stale", "ungranted", "ambiguous"]
)
def test_rejects_every_unoffered_move(direct, case):
    d = direct
    req = route_request(d)
    proposal = choice("again")
    if case == "args":
        proposal["arguments"] = {"source_key": "changed"}
    if case == "invented":
        proposal["candidate_id"] = "execute"
    if case == "disallowed":
        req["settings"]["allowed_actions"] = ["stop"]
    if case == "exhausted":
        req["context"]["remaining"]["relistens"] = 0
    if case == "stale":
        req["context"]["fresh_until"] = datetime.now(UTC).isoformat()
    if case == "ungranted":
        req["settings"]["allow_external_text"] = False
    if case == "ambiguous":
        req["context"]["candidates"] *= 2
    d.reply(proposal)
    with pytest.raises(Refused):
        route(d, req)
    if case in {"stale", "ungranted", "ambiguous"}:
        assert not d.s.script.calls


@pytest.mark.parametrize("move", ["relisten", "retrieve", "abstain", "stop", "generate", "reason"])
def test_situated_execution_uses_only_offered_moves(direct, tmp_path, monkeypatch, move):
    d = direct
    runner, source, calls, heard, policy = routing_fixture(tmp_path, [], loop=False, generate=True)
    runner.direct_text = d.service
    policy.update(decision=d.cfg, enabled=move == "reason", context=dict(memories=True))
    direct_cfg = dict(decision=d.dec, decision_effort="high")
    if move == "reason":
        policy.update(provider_id=d.pin["provider_id"], model_id=d.pin["model_id"])
        direct_cfg.update(reasoning=d.pin, reasoning_effort="high", question="Why listen again?")
    retrieved = []
    monkeypatch.setattr(
        "khipu.ecology.retrieve",
        lambda *args: retrieved.append(args) or dict(status="complete", results=[]),
    )
    d.reply(choice(move), ANSWER)
    chain = runner.follow("akm_1", bind(source), policy=policy, direct=direct_cfg)
    assert chain["status"] == "complete", chain.get("error")
    assert len(heard) == int(move == "relisten")
    assert len(retrieved) == int(move == "retrieve")
    assert not any(
        path.endswith(("/routing/jobs", "/routing/admit", "/ask", "/decide"))
        for _, path, _ in calls
    )
    assert len(chain["moves"]) == int(move not in ("abstain", "stop"))
    assert chain["decision_receipts"][0]["is_authorizing"] is False
    assert "Private rationale" not in str(chain)
    if move == "reason":
        assert chain["direct_inquiries"][0]["effective_model"] == d.pin["model_id"]
        assert len(d.prompts()) == 2 and "Private hypothesis" not in str(chain)


def test_control_inquiry_only_never_dispatches_to_oida(direct, service, tmp_path):
    d = direct
    control, calls, _, _ = service
    runner, _, _, _, policy = routing_fixture(tmp_path, [], relisten="never")
    runner.direct_text = d.service
    runner.policy = lambda: policy
    runner.call = control.call
    control.situated = runner
    opts = RunOptions(
        source=d.src,
        reasoning=True,
        provider_id=d.pin["provider_id"],
        model_id=d.pin["model_id"],
        reasoning_harness=d.pin,
        reasoning_effort="high",
    )
    d.reply(ANSWER)
    control.start(Start(request_id="direct", options=opts))
    control.thread.join(10)
    run = control.get("direct")
    assert run["status"] == "complete", run.get("error")
    assert run["results"]["direct_inquiries"][0]["requested"] == d.pin
    assert "Private hypothesis" not in str(run)
    assert not [path for _, path, _ in calls if path.startswith("/reasoning/workspace/")]
    assert len(d.prompts()) == 1


def recursive(d):
    return dict(
        enabled=True,
        decider="provider:" + d.dec["provider_id"],
        model_id=d.dec["model_id"],
        decision_harness=d.dec,
        decision_effort="high",
        **GRANTS,
    )


@pytest.mark.parametrize("first", ["next", "abstain", "invented"])
def test_recursive_order_holds_the_pin_and_never_falls_back(direct, world, first, monkeypatch):
    monkeypatch.setattr(world.sessions, "_modes", lambda live: ["ambient"])
    d = direct
    world.control.situated.direct_text = d.service
    rec = recursive(d)
    for patch in [
        dict(model_id="other"),
        dict(decision_effort=None),
        dict(allow_external_memory=False),
    ]:
        with pytest.raises(ValidationError):
            Recursion.model_validate(rec | patch)
    d.reply(choice(first), choice("abstain"))
    raw = test_sessions.order(hearing=dict(file=dict(mode="first")), recursion=rec)
    result = test_sessions.run(world, raw)
    assert result["end"] == ("failed" if first == "invented" else "stopped"), result.get(
        "end_reason"
    )
    assert len(world.seen) == len(d.prompts()) == (2 if first == "next" else 1)
    decisions = world.sessions.decisions(result["id"])
    assert decisions[0]["harness"] == d.dec and decisions[0]["decider"]["fallback_from"] is None
    assert decisions[-1]["abstained"] is (first != "invented")
    assert not [path for _, path, _ in world.calls if "/routing/jobs" in path]


def test_recursive_final_sound_never_spends_another_turn(direct, world):
    d = direct
    world.control.situated.direct_text = d.service
    raw = test_sessions.order(
        hearing=dict(file=dict(mode="first")),
        timing=dict(form="bounded", sounds=1),
        recursion=recursive(d),
    )
    result = test_sessions.run(world, raw)
    assert result["end"] == "sounds_heard" and len(world.seen) == 1
    assert not d.s.script.calls and not world.sessions.decisions(result["id"])


def test_recursive_decider_keeps_its_turn_limits(direct, world):
    d = direct
    world.control.situated.direct_text = d.service
    rec = dict(recursive(d), decision_limits=dict(max_output_tokens=64, deadline_seconds=35))
    usage = d.s.script.usage
    usage.update(outputTokens=65, totalTokens=usage["inputTokens"] + 65)
    d.reply(choice("next"))
    raw = test_sessions.order(hearing=dict(file=dict(mode="first")), recursion=rec)
    result = test_sessions.run(world, raw)
    assert result["end"] == "failed" and len(world.seen) == 1
    assert "output_limit_exceeded" in result["end_reason"]
    (prompt,) = d.prompts()
    data = json.loads(prompt[0]["text"].split("\nData: ")[1])
    assert data["remaining"] == {"steps": 1}


def test_no_replay_after_unknown_remote_outcome(direct, tmp_path):
    d = direct
    runner, source, _, heard, policy = routing_fixture(tmp_path, [], loop=False)
    runner.direct_text = d.service
    policy.update(decision=d.cfg)
    if d.pin["harness_id"] == "codex":
        d.s.script.notifications = [Refused("lost reply")]
    else:
        d.s.script.before = [Refused("lost reply")]
    chain = runner.follow(
        "akm_1", bind(source), policy=policy, direct=dict(decision=d.dec, decision_effort="high")
    )
    assert chain["status"] == "needs_review" and not heard
    assert d.service.runtime.ledger.summary()[0]["unknown"] == 1
    assert len(d.prompts()) == 1


def test_source_change_never_lends_the_previous_text_grant(direct, tmp_path, monkeypatch):
    d = direct
    runner, source, _, heard, policy = routing_fixture(tmp_path, [], loop=True)
    from khipu.situated import ChainLibrary

    monkeypatch.setattr(
        ChainLibrary,
        "items",
        lambda *a: [dict(key="b" * 64, title="Private file", sha256="d" * 64)],
    )
    runner.direct_text = d.service
    policy.update(decision=d.cfg)
    d.reply(choice("source_0"))
    chain = runner.follow(
        "akm_1", bind(source), policy=policy, direct=dict(decision=d.dec, decision_effort="high")
    )
    assert chain["status"] == "complete", chain.get("error")
    assert len(heard) == len(d.prompts()) == 1
    assert heard[0][0].external is None
    assert "previous source" in chain["stopping_reason"]
    assert "Private file" not in str(d.prompts()) and "Private file" not in str(chain["decisions"])


def test_subscription_limits_and_pins_are_checked_before_capture(direct, service):
    d = direct
    control, calls, heard, _ = service
    control.situated.direct_text = d.service

    def attempt(**updates):
        raw = (
            dict(source=d.src, decision=d.cfg, decision_harness=d.dec, decision_effort="high")
            | updates
        )
        control.start(Start(request_id="refuse", options=RunOptions(**raw)))

    with pytest.raises(HTTPException, match="external text"):
        attempt(decision=dict(d.cfg, allow_external_text=False))
    with pytest.raises(HTTPException, match="effort"):
        attempt(decision_effort=None)
    with pytest.raises(HTTPException, match="subscription"):
        attempt(decision=dict(d.cfg, limits=dict(max_cost_usd=1.0)))
    d.s.config.unlink()
    with pytest.raises(HTTPException, match="disabled"):
        attempt()
    assert not calls and not heard and not d.s.script.calls


def test_decision_output_limit_is_distinct_from_invalid_json(direct):
    d = direct
    req = route_request(d)
    req["settings"]["limits"]["max_output_tokens"] = 64
    usage = d.s.script.usage
    usage.update(outputTokens=65, totalTokens=usage["inputTokens"] + 65)
    d.reply(choice("next"))
    with pytest.raises(Refused, match="output_limit_exceeded"):
        route(d, req)
    assert d.service.runtime.ledger.receipt("direct-step")["status"] == "rejected"


def test_answer_storage_cannot_redirect_to_another_workspace(direct, tmp_path):
    d = direct
    path = direct_text.result_path(d.s.ctx)
    path.parent.mkdir(exist_ok=True, parents=True)
    victim = tmp_path / "unrelated"
    path.symlink_to(victim)
    assert d.c.post(BASE + "inquire", json=d.data).status_code == 423
    assert not d.prompts() and not victim.exists()


def test_evidence_labels_constrain_both_protocols():
    from khipu.harness_text import TextPacket, TextRejected

    packet = TextPacket(
        "synthesis", "high", json.dumps(dict(accounts=[dict(label="A1"), dict(label="A2")]))
    )
    field = packet.schema()["properties"]["evidence"]
    assert field["items"]["enum"] == ["A1", "A2"]
    assert field["minItems"] == field["maxItems"] == 2
    for acp in (True, False):
        assert 'must be exactly ["A1","A2"]' in packet.inputs(acp=acp)[0]["text"]
    for labels in (["A1", "A1"], ["A1: uncertain", "A2"], ["A1"], ["A1", "A2", "unseen"]):
        with pytest.raises(TextRejected, match="invalid_account_attribution"):
            packet.decode(
                json.dumps(
                    dict(ANSWER, agreements=[], disagreements=[], omissions=[], evidence=labels)
                ),
                None,
            )


def test_operator_usage_lists_remaining_limits_and_scoped_receipts_without_content(direct):
    d = direct
    before = d.c.get(BASE + "usage").json()
    assert before["jobs"] == [] and not d.s.script.calls
    (limits,) = before["allowances"]
    assert limits["harness_id"] == d.pin["harness_id"] and limits["slots"] > 0
    d.reply(ANSWER)
    assert d.c.post(BASE + "inquire", json=d.data).status_code == 200
    after = d.c.get(BASE + "usage").json()
    (job,) = after["jobs"]
    assert job["operation"] == "research" and job["requested"] == d.pin
    assert job["task"] == "inquiry" and job["effective_model"] == d.pin["model_id"]
    assert "akm_1" not in str(after) and "Private hypothesis" not in str(after)
    remaining = after["allowances"][0]["remaining"]
    assert remaining["calls"] == limits["remaining"]["calls"] - 1
    assert remaining["tokens"] == limits["remaining"]["tokens"] - after["providers"][0]["tokens"]
    assert remaining["audio_ms"] == limits["remaining"]["audio_ms"]
    assert d.c.get(BASE + "usage", headers={"X-Khipu-Agent": "fixture"}).status_code == 403
    d.s.config.unlink()
    assert d.c.get(BASE + "usage").json()["allowances"] == []
    assert d.c.get(BASE + "usage").json()["jobs"] == [job]

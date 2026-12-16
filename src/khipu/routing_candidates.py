"""Code-owned execution parameters. Models select IDs, never invent tool arguments."""

EXECUTION_ARGUMENTS = (
    "source_key",
    "query",
    "question",
    "route_preset",
    "listening_mode",
    "model_id",
    "audio_model",
    "analysis_tasks",
    "segment",
    "record_refs",
    "inquiry_sha256",
    "web_query",
)


#: Arguments a decider copies from the offered candidate but that the owner's move view does not
#: carry; they are checked against the proposal itself.
CANDIDATE_BOUND_ARGUMENTS = (
    "generation_model",
    "generation_purpose",
    "generation_seconds",
    "source_kind",
)


def validate_decision(decision, request):
    """Revalidate the owner receipt at Khipu's side-effect boundary."""
    if (
        decision.get("id") != request["request_id"]
        or decision.get("chain_id") != request["chain_id"]
        or decision.get("record_id") != request["record_id"]
    ):
        return "Decision identity differs from this circuit step"
    prepared = decision.get("prepared_context") or {}
    host = prepared.get("host_context") or {}
    sent = request.get("context") or {}
    for key in (
        "run_id",
        "agent_id",
        "budget_scope_id",
        "workspace_id",
        "owner_generation",
        "source_sha256",
        "source_segment",
        "evidence_ref",
        "evidence_sha256",
        "fresh_until",
    ):
        if host.get(key) != sent.get(key):
            return f"Decision context changed: {key}"
    if host.get("candidates") != sent.get("candidates"):
        return "Decision candidates changed before execution"
    action = decision.get("action")
    if action == "stop":
        return None
    proposal = decision.get("proposal") or {}
    candidate = next(
        (c for c in sent.get("candidates", []) if c.get("id") == proposal.get("candidate_id")),
        None,
    )
    if candidate is None or candidate.get("action") != action or proposal.get("action") != action:
        return "Decision did not select an offered action"
    expected = candidate.get("arguments") or {}
    actual = proposal.get("arguments") or {}
    for key in CANDIDATE_BOUND_ARGUMENTS:
        if expected.get(key) != actual.get(key):
            return f"Decision changed executable argument: {key}"
    for key in EXECUTION_ARGUMENTS:
        if expected.get(key) != actual.get(key):
            return f"Decision changed executable argument: {key}"
        if expected.get(key) != (decision.get("decision", {}).get("next_move") or {}).get(key):
            return f"Decision move changed executable argument: {key}"
    return None


def candidates(
    request,
    rules,
    *,
    question,
    reasoning_enabled=False,
    already_reasoned=False,
    retrieve_enabled=False,
    source=None,
    listening_options=None,
    inquiry_plans=None,
):
    result = []
    for action in request["allowed_actions"]:
        if action == "continue":
            for index, choice in enumerate(request.get("choices", [])[:16]):
                result.append(
                    dict(
                        id=f"source_{index}",
                        action="switch_source",
                        description=f"Listen to offered source: {choice['title'][:180]}",
                        arguments={"source_key": choice["key"]},
                    )
                )
        else:
            arguments = {}
            description = {
                "stop": "Stop this bounded circuit",
                "relisten": "Re-listen to the same excerpt with the configured alternate route",
                "generate": "Create a sonic response from the retained listening account",
                "branch": "Search the permitted discovery scope for related sources",
            }.get(action, action)
            if action == "branch":
                arguments["query"] = question[:240]
            if action == "relisten":
                arguments["route_preset"] = rules["relisten_route"]
            result.append(
                dict(id=action, action=action, description=description, arguments=arguments)
            )
    if reasoning_enabled and not already_reasoned:
        plans = inquiry_plans or [None]
        for index, plan in enumerate(plans[:4]):
            arguments = {"question": question[:2000]}
            if plan:
                arguments.update(
                    record_refs=plan["record_refs"],
                    inquiry_sha256=plan["sha256"],
                    web_query=plan["web_query"],
                )
            result.append(
                dict(
                    id="reason" if index == 0 else f"reason_relation_{index}",
                    action="reason",
                    description="Investigate the retained account"
                    + (
                        " and selected relation: " + ", ".join(plan["selected_terms"][:12])
                        if plan and plan["record_refs"]
                        else " before choosing the next listening or sounding action"
                    ),
                    arguments=arguments,
                )
            )
    if retrieve_enabled:
        result.append(
            dict(
                id="retrieve",
                action="retrieve",
                description="Retrieve acoustic relations to the current retained account",
                arguments={},
            )
        )
    if "relisten" in request["allowed_actions"]:
        # Offer only owner-advertised alternatives. Each choice has fixed
        # execution arguments; the decision provider can select, not invent.
        options = listening_options or {}
        routes = [
            route["id"]
            for route in options.get("route_presets", [])
            if route.get("enabled_by_default") and route.get("id")
        ]
        for index, route in enumerate(routes[:5]):
            if source is not None and route == source.route_preset:
                continue
            if route == rules["relisten_route"]:
                continue
            result.append(
                dict(
                    id=f"relisten_route_{index}",
                    action="relisten",
                    description=f"Re-listen with the {route} route",
                    arguments={"route_preset": route},
                )
            )
        modes = (options.get("controls") or {}).get("modes") or []
        for index, mode in enumerate(modes[:5]):
            if source is not None and mode == source.listening_mode:
                continue
            result.append(
                dict(
                    id=f"relisten_mode_{index}",
                    action="relisten",
                    description=f"Re-listen in {mode} mode",
                    arguments={
                        "route_preset": source.route_preset if source else rules["relisten_route"],
                        "listening_mode": mode,
                    },
                )
            )
        for index, model in enumerate(options.get("models", [])[:8]):
            if not model.get("available"):
                continue
            selected = model.get("audio_model")
            if source is not None and (
                (selected and source.audio_model and selected == source.audio_model.model_dump())
                or (not selected and model.get("id") == source.model_id)
            ):
                continue
            arguments = {"route_preset": source.route_preset if source else rules["relisten_route"]}
            if selected:
                arguments["audio_model"] = selected
            elif model.get("id"):
                arguments["model_id"] = model["id"]
            else:
                continue
            result.append(
                dict(
                    id=f"relisten_model_{index}",
                    action="relisten",
                    description=f"Re-listen with available audio interpreter {model.get('label') or model.get('id')}",
                    arguments=arguments,
                )
            )
        # Reserve room for each offered specialist within the 24-choice wire limit.
        tasks = request.get("available_analysis", [])[:9]
        result = result[: 24 - len(tasks)]
        for index, task in enumerate(tasks):
            result.append(
                dict(
                    id=f"analyze_{index}",
                    action="analyze",
                    description=f"Gather additional {task} evidence from the same retained excerpt",
                    arguments={"analysis_tasks": [task]},
                )
            )
    return result[:24]

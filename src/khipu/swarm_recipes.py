"""Opt-in recipes preserve the current models, contexts and generation parameters."""

from copy import deepcopy

from .specialists import registry, with_tasks

ROLES = {
    "field": (
        "Field",
        "tag_events",
        dict(follow_patterns=True, seek_contrast=False, trace_recurrence=False, widen_field=False),
    ),
    "archive": (
        "Archive",
        None,
        dict(follow_patterns=False, seek_contrast=True, trace_recurrence=True, widen_field=False),
    ),
    "material": (
        "Material",
        "track_beats",
        dict(follow_patterns=True, seek_contrast=True, trace_recurrence=False, widen_field=False),
    ),
}


def recipes(options, controls):
    from .control import RunOptions
    from .programs import Plan

    if options.source.kind not in {"library", "simulated"} and not (
        options.source.kind == "file"
        and options.source.ref.startswith("folder:")
        and options.source.folder_sweep
    ):
        raise ValueError(
            "Choose a retained Library sound or an indexed folder sweep for three perspectives"
        )
    available = {t["id"] for t in registry(controls)[0].values() if t.get("available")}
    if not {"tag_events", "track_beats"} <= available:
        raise ValueError("Field and Material require available event and beat specialists")
    # Two of the three roles listen on the signal route; say so here rather than
    # letting the Swarm fail at its first preflight.
    routes = {
        r["id"]
        for r in controls.get("route_presets", [])
        if isinstance(r, dict) and r.get("enabled_by_default")
    }
    if "signal" not in routes:
        raise ValueError("The three-role recipe needs the signal listening route enabled")
    result = []
    for role, (name, task, attention) in ROLES.items():
        common = options.model_dump()
        common.update(
            generation="off",
            reasoning=False,
            share_analysis=True,
            acoustic_retrieval="off",
            review_generation=False,
        )
        common["source"] = with_tasks(common["source"], [])
        focused = deepcopy(common)
        focused.update(reasoning=options.reasoning, attention=attention)
        focused["source"] = with_tasks(options.source.model_dump(), [task] if task else [])
        if task:
            focused["source"]["route_preset"] = "signal"
        if role == "archive":
            focused["acoustic_retrieval"] = "contrast"
        if role == "material" and options.generation != "off":
            focused.update(
                {
                    k: deepcopy(v)
                    for k, v in options.model_dump().items()
                    if k.startswith("generation") or k in {"direction", "duration", "mutation"}
                }
            )
            focused["review_generation"] = True
        result.append(
            Plan(
                name=name,
                role=role,
                kind="loop",
                cycles=2,
                steps=[RunOptions.model_validate(common), RunOptions.model_validate(focused)],
                attention=attention,
                allow_generation=focused["generation"] != "off",
                limits=dict(
                    time_seconds=600,
                    max_operations=12,
                    scope="library",
                    stop_when_stagnant=True,
                    patience=1,
                ),
            ).model_dump()
        )
    return result

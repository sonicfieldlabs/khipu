"""Intersect connected Oída deployments with the versioned wire contract."""

from typing import Literal, get_args

from fastapi import HTTPException

ListeningTask = Literal[
    "tag_events",
    "track_beats",
    "transcribe",
    "speech_quality",
    "bioacoustics",
    "audio_flamingo",
    "music_flamingo",
    "omni_3b",
    "omni_7b",
]
SPECIALIST_TASKS = get_args(ListeningTask)
MAX_SPECIALISTS = 3


def registry(options):
    declared = options.get("specialist_registry") or {}
    if not isinstance(declared, dict):
        return {}, 0
    supported = declared.get("tasks", SPECIALIST_TASKS)
    limit = declared.get("max_tasks", MAX_SPECIALISTS)
    if (
        declared.get("contract", "oida/listening-specialists/v1") != "oida/listening-specialists/v1"
        or not isinstance(supported, (list, tuple))
        or type(limit) is not int
    ):
        supported, limit = [], 0
    tasks = {
        item["id"]: item
        for item in options.get("specialist_tasks") or []
        if isinstance(item, dict) and item.get("id") in SPECIALIST_TASKS and item["id"] in supported
    }
    return tasks, min(MAX_SPECIALISTS, max(0, limit))


def listening_options(options):
    tasks, limit = registry(options)
    return {
        **options,
        "specialist_tasks": list(tasks.values()),
        "specialist_registry": {
            "contract": "khipu/listening-specialists/v1",
            "max_tasks": limit,
            "tasks": list(tasks),
            "source_kinds": ["file", "radio", "microphone", "library", "simulated"],
            "presets": [
                p["id"] for p in options.get("route_presets", []) if p.get("enabled_by_default")
            ],
            "evaluations": [
                item
                for item in options.get("specialist_tasks") or []
                if isinstance(item, dict) and item.get("id") in ("speech_quality", "aesthetics")
            ],
        },
    }


def deployment_issue(task, row):
    """Use the same refusal in the inventory and the final selection check."""
    info = row.get("capability") or {}
    state = info.get("state") or {}
    identity = info.get("identity") or {}
    if (row.get("catalog_check") or {}).get("stale"):
        return state.get("reason") or "Admission expired or changed"
    if not row.get("available") or (info and not state.get("available")):
        return state.get("reason") or row.get("detail") or "Deployment unavailable"
    if (
        identity.get("deployment", row.get("id")) != row.get("id")
        or identity.get("task", task) != task
        or identity.get("provider", "oida_specialists") != "oida_specialists"
    ):
        return "Deployment identity is unverified"
    return None


def check_specialists(source, options):
    if not source.specialist_tasks:
        return
    tasks, limit = registry(options)
    if source.kind == "cosmic" or len(source.specialist_tasks) > limit:
        raise HTTPException(400, "This listening cannot use the selected specialists")
    for task in source.specialist_tasks:
        # Legacy owners omitted the catalog. They can return unavailable lanes,
        # but must never receive an unverified translation request.
        translation = task == "transcribe" and source.speech_task == "translate"
        if (
            "specialist_tasks" not in options
            and not source.specialist_deployments.get(task)
            and not translation
            and "specialist_registry" not in options
        ):
            continue
        item = tasks.get(task)
        if not item:
            raise HTTPException(409, f"{task} is unavailable on the connected owner")
        rows = item.get("deployments") or []
        wanted = source.specialist_deployments.get(task)
        matches = [d for d in rows if (d.get("id") == wanted if wanted else d.get("default"))]
        selected = matches[0] if len(matches) == 1 else None
        info = (selected or {}).get("capability") or {}
        problem = deployment_issue(task, selected) if selected else None
        if (
            not item.get("available")
            or ((rows or wanted or translation) and not selected)
            or problem
        ):
            message = problem or "Choose an available deployment"
            raise HTTPException(409, f"{task} ({wanted or 'default'}): {message}")
        if (
            task == "transcribe"
            and (selected or {}).get("adapter") == "openai-whisper"
            and source.speech_alignment
        ):
            raise HTTPException(409, "Whisper uses segment timing without word alignment")
        if translation and "translate" not in (selected.get("tasks") or []):
            raise HTTPException(409, "Translation requires multilingual Whisper")
        maximum = min(
            (
                v
                for v in (
                    (selected or {}).get("max_input_seconds"),
                    (info.get("controls") or {}).get("max_input_seconds"),
                )
                if v
            ),
            default=None,
        )
        if maximum and source.seconds > maximum:
            raise HTTPException(409, f"{task} accepts at most {maximum} seconds")


def adaptive_tasks(source, options):
    """Only offer an executable lane, retaining a previously chosen pin when present."""
    tasks, limit = registry(options)
    if not limit or source.kind == "cosmic":
        return []
    result = []
    for task in tasks:
        candidate = source.model_copy(update={"specialist_tasks": [task]})
        try:
            check_specialists(candidate, options)
        except HTTPException:
            continue
        result.append(task)
    return result


def with_tasks(source, tasks):
    """Keep only applicable pins when a recipe or decision changes the active lanes."""
    return {
        **source,
        "specialist_tasks": tasks,
        "specialist_deployments": {
            k: v for k, v in (source.get("specialist_deployments") or {}).items() if k in tasks
        },
        "speech_task": source.get("speech_task", "transcribe")
        if "transcribe" in tasks
        else "transcribe",
    }

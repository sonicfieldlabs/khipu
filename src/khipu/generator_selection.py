"""Intersect the workspace selector with current provider and checkpoint readiness."""

from fastapi import HTTPException

from .transport import checkpoint


def reason(entry, providers=None):
    info = entry.get("capability") or {}
    identity = info.get("identity") or {}
    state = info.get("state") or {}
    usage = info.get("usage") or {}
    provider, model = entry.get("provider"), entry.get("model")
    if (
        provider in {"elevenlabs", "stability_api"}
        or usage.get("execution") == "external"
        or usage.get("confirmation_required")
        or str(entry.get("id", "")).startswith("eleven-")
    ):
        return "Hosted generation requires separate qualification and human review"
    if any(identity.get(k, v) != v for k, v in (("provider", provider), ("model", model))):
        return "The generator identity changed. Refresh the catalog"
    if not entry.get("available") or (info and not state.get("available")):
        return (
            state.get("reason")
            or entry.get("detail")
            or "The selected generation model is unavailable"
        )
    if providers is not None:
        match = next((p for p in providers if p.get("id") == provider), None)
        if not match or not match.get("available"):
            return "Generation provider unavailable"
        ready = match.get("ready_models")
        if ready is not None and model not in ready:
            return "Selected checkpoint is not ready on this provider"
    return None


def select(catalog, model, providers=None):
    matches = [g for g in catalog.get("generators", []) if g.get("id") == model]
    if len(matches) != 1:
        raise HTTPException(409, "Select one available generation model")
    entry = matches[0]
    refusal = reason(entry, providers)
    if refusal:
        raise HTTPException(409, refusal)
    return entry


def validate(entry, body):
    spec = (entry.get("capability") or {}).get("controls") or entry.get("controls") or {}
    limits = spec.get("constraints") or {}
    operation = body.get("edit", "variation") if body.get("mode") == "audio" else "generate"
    for source in (entry, spec):
        if ("operations" in source and operation not in source["operations"]) or (
            source is entry and "operations" not in source and operation != "generate"
        ):
            raise HTTPException(422, "Selected generator does not support this operation")
        duration = body.get("duration", 10)
        if type(duration) not in (float, int) or not (
            source.get("min_duration") or 0.1
        ) <= duration <= (source.get("max_duration") or 380):
            raise HTTPException(422, "Duration is outside the selected model's admitted range")
    for field in ("steps", "cfg_scale"):
        fixed = (spec.get("fixed") or {}).get(field)
        if fixed is not None and body.get(field, 8 if field == "steps" else 1) != fixed:
            raise HTTPException(422, f"Selected model requires {field} = {fixed}")
    if limits.get("negative_prompt") is False and body.get("negative_prompt"):
        raise HTTPException(422, "This model cannot use a negative prompt")
    if len(str(body.get("prompt", ""))) > limits.get("max_prompt_chars", 10000):
        raise HTTPException(422, "Prompt exceeds the generator limit")
    ranges = body.get("inpaint_ranges", [])
    if not isinstance(ranges, list) or len(ranges) > limits.get("max_inpaint_ranges", 8):
        raise HTTPException(422, "Too many inpainting intervals")
    if operation == "variation" and limits.get("variation_noise"):
        low, high = limits["variation_noise"]
        noise = body.get("mutation", 0.45)
        if type(noise) not in (float, int) or not low <= noise <= high:
            raise HTTPException(422, "Variation strength exceeds the selected model limit")
    if operation == "inpaint" and not ranges:
        raise HTTPException(422, "Select an inpainting interval")


def recheck(read, body, *, control=False):
    model = body.get("model", "sm-sfx")
    catalog = read("/workspace/capabilities")
    checkpoint()
    entry = select(catalog, model)
    if not control:
        validate(entry, body)
    if entry.get("capability") and not (entry.get("provider") and entry.get("model")):
        raise HTTPException(409, "Incomplete generation model identity")
    if entry.get("provider") and entry.get("model"):
        providers = read("/models").get("providers")
        checkpoint()
        if providers is None:
            raise HTTPException(409, "Generator readiness unavailable")
        select(catalog, model, providers)
    if entry.get("capability"):
        queue = read("/jobs/status")
        checkpoint()
        if any(type(queue.get(k)) is not int for k in ("outstanding", "capacity")):
            raise HTTPException(409, "Generation queue status unavailable")
        count = len(body.get("sound_keys") or []) if body.get("mode") == "audio" else 1
        if (control and queue["outstanding"]) or queue["outstanding"] + max(1, count) > queue[
            "capacity"
        ]:
            raise HTTPException(409, "Generation queue is busy")
    return entry

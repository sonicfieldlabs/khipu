"""Shared, versioned Eval recipes and ordinary project workspace templates."""

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import catalog
from .campaigns import Configuration
from .imports import canonical
from .sources import digest


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preset_id: str = Field(min_length=1, max_length=80)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,47}$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class CreateTemplate(Template):
    expected: str = Field(pattern="^[a-f0-9]{64}$")


def catalogue():
    recipes = catalog.exercises()
    corpus = catalog.document("corpus.json")
    rows = []
    for exercise in recipes["exercises"]:
        key = exercise["id"]
        items = [i for i in corpus["items"] if i["exercise"] == key]
        assets = {a for i in items for a in i["asset_ids"]}
        body = {
            "contract": "khipu/eval-preset/v1",
            "id": key + "-v1",
            "name": key.replace("_", " ").title(),
            "version": "1.0.0",
            "recipe_sha256": recipes["sha256"],
            "corpus_sha256": digest(catalog.resource("corpus.json")),
            "resources_sha256": digest(catalog.ROOT.joinpath("manifest.json").read_bytes()),
            "configuration": Configuration(
                exercises=[key],
                conditions=["native"] if key == "fart" else ["native", "guided", "instrumented"],
                include_spontaneous=key == "acousmatic_contract",
            ).model_dump(),
            "items": [{k: i[k] for k in ("id", "asset_ids", "split")} for i in items],
            "assets": [a for a in corpus["assets"] if a["id"] in assets],
            "evidence_class": "fixture",
            "quality_eligible": False,
            "execution": "Explicit campaign preview, freeze and start required",
        }
        rows.append(dict(body, sha256=digest(canonical(body))))
    return {"presets": rows}


def resolve(identifier):
    for preset in catalogue()["presets"]:
        if preset["id"] == identifier:
            return preset
    raise HTTPException(404, "Eval preset not found")


def saved_binding(preset):
    return {"id": preset["id"], "sha256": preset["sha256"]}


def resolve_saved(binding):
    if not isinstance(binding, dict) or set(binding) != {"id", "sha256"}:
        raise ValueError("Invalid Eval workspace preset")
    value = resolve(binding["id"])
    if saved_binding(value) != binding:
        raise HTTPException(409, "Workspace preset changed; select and preview the current recipe")
    return value


def preview_template(value):
    if not value.name.strip():
        raise HTTPException(422, "Workspace name is required")
    body = {
        "contract": "khipu/eval-workspace-template/v1",
        "workspace": {
            "slug": value.slug,
            "name": value.name.strip(),
            "kind": "project",
            "description": value.description.strip(),
        },
        "preset": resolve(value.preset_id),
    }
    return dict(body, sha256=digest(canonical(body)))


def create_template(registry, value):
    if registry is None:
        raise HTTPException(409, "Workspace registry is not configured")
    preview = preview_template(value)
    if preview["sha256"] != value.expected:
        raise HTTPException(409, "Template changed; preview it again")
    with registry.switch_lease():
        try:
            manifest = registry.create(
                **preview["workspace"], eval_preset=saved_binding(preview["preset"])
            )
        except (ValueError, FileExistsError):
            raise HTTPException(
                409, "Workspace could not be created; choose an unused slug"
            ) from None
    return {"status": "created", "workspace": manifest, "preset": preview["preset"]}

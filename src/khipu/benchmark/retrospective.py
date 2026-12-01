"""Explicit mapping of currently disclosed retained text; never a controlled run."""

from pydantic import Field

from .evaluations import Strict, require
from .imports import canonical
from .projection import accessible, dependencies
from .sources import digest, scan


class Mapping(Strict):
    dataset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    item_id: str = Field(max_length=80)
    clip_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    receipt_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    receipt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    response_path: list[str | int] = Field(min_length=1, max_length=16)
    binding_note: str = Field(min_length=1, max_length=2000)
    reference_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


def candidates(payload):
    results = []
    forbidden = {
        "gold",
        "references",
        "reference_assets",
        "reference_units",
        "expected_answer",
        "judge_results",
        "credentials",
        "password",
        "token",
        "api_key",
        "authorization",
        "headers",
        "system",
        "prompt",
        "messages",
    }

    def walk(value, path):
        if len(path) > 15 or len(results) >= 80:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                if key.lower() in forbidden:
                    continue
                if (
                    key in {"summary", "reasoning_answer", "answer", "response", "text"}
                    and isinstance(child, str)
                    and 0 < len(child.encode()) <= 65536
                ):
                    results.append(
                        {"path": path + [key], "text": child, "sha256": digest(child.encode())}
                    )
                elif isinstance(child, (dict, list)):
                    walk(child, path + [key])
        elif isinstance(value, list):
            for i, child in enumerate(value[:256]):
                walk(child, path + [i])

    for key in ("results", "result", "turns", "passes", "steps"):
        if key in payload:
            walk(payload[key], [key])
    return results


class Retrospective:
    def __init__(self, service, datasets):
        self.service, self.datasets = service, datasets

    def source(self, key, expected=None):
        batch = scan(self.service.root)
        with self.service.reads.budget(20):
            rows, _, _ = accessible(batch["receipts"], self.service.reads)
        row = next((r for r in rows if r["key"] == key), None)
        require(row is not None, "Retained source missing, withheld or unverifiable")
        require(
            expected is None or row["sha256"] == expected,
            "Retained source changed; select its current response",
        )
        # Unlike an activity projection, a frozen mapping must retain every
        # linked receipt dependency so later deletion and transitive revocation
        # cannot make cached text appear independent of its original evidence.
        seen = {row["key"]}
        records, decisions, links = dependencies(row["payload"])
        records, decisions, pending = set(records), set(decisions), set(links)
        bound = []
        while pending:
            identifier = pending.pop()
            matches = [r for r in rows if r["id"] == identifier]
            require(len(matches) == 1, "Linked retained source missing, ambiguous or withheld")
            child = matches[0]
            if child["key"] in seen:
                continue
            seen.add(child["key"])
            bound.append({k: child[k] for k in ("key", "source", "id", "sha256", "payload_sha256")})
            r, d, child_links = dependencies(child["payload"])
            records.update(r)
            decisions.update(d)
            pending.update(child_links)
        return {
            **row,
            "dependency_records": sorted(records),
            "dependency_decisions": sorted(decisions),
            "dependency_receipts": sorted(bound, key=lambda r: r["key"]),
        }

    def options(self, key, expected):
        row = self.source(key, expected)
        return {
            "key": key,
            "sha256": row["sha256"],
            "responses": candidates(row["payload"]),
            "evidence_class": "observational",
            "note": "Retained text may be a summary or truncated output. No controlled condition, prompt isolation or input equivalence is inferred.",
        }

    def preview(self, mapping):
        dataset = self.datasets.read(mapping.dataset_id)
        item = next((i for i in dataset["body"]["items"] if i["id"] == mapping.item_id), None)
        require(
            item and mapping.clip_id in item["asset_ids"],
            "Retrospective input must belong to the selected dataset item",
        )
        require(
            bool(mapping.binding_note.strip()),
            "Explain the retrospective input/response association",
        )
        row = self.source(mapping.receipt_key, mapping.receipt_sha256)
        response = next(
            (r for r in candidates(row["payload"]) if r["path"] == mapping.response_path), None
        )
        require(response is not None, "Selected response is no longer available")
        audio = self.datasets.input(mapping.dataset_id, mapping.item_id, mapping.clip_id)
        _, _, links = dependencies(row["payload"])
        records, decisions = row["dependency_records"], row["dependency_decisions"]
        # Exact explicitly selected retained fields; no claim they were delivered to the model.
        result = row["payload"].get("results", {})
        context = {}
        if isinstance(result, dict):
            passes = result.get("pass_provenance", [])
            if isinstance(passes, list):
                context["pass_provenance"] = [
                    {
                        k: v
                        for k, v in entry.items()
                        if k
                        in {
                            "pass_id",
                            "provider",
                            "model",
                            "deployment_id",
                            "status",
                            "mode",
                            "reasoning_mode",
                            "latency_ms",
                            "wall_ms",
                            "input_sha256",
                            "request_sha256",
                            "record_sha256",
                        }
                        and (v is None or isinstance(v, (str, int, float, bool)))
                    }
                    for entry in passes[:256]
                    if isinstance(entry, dict)
                ]
                for saved, original in zip(
                    context["pass_provenance"],
                    [p for p in passes[:256] if isinstance(p, dict)],
                    strict=True,
                ):
                    for key in (
                        "actual_audio_model",
                        "actual_model",
                        "audio_model",
                        "requested_audio_model",
                    ):
                        value = original.get(key)
                        if isinstance(value, dict):
                            saved[key] = {
                                k: v
                                for k, v in value.items()
                                if k in {"provider_id", "model_id", "deployment_id"}
                                and isinstance(v, str)
                            }
            if isinstance(result.get("record_sha256"), str):
                context["record_sha256"] = result["record_sha256"]
            timings = result.get("listening_timings")
            if isinstance(timings, dict):
                context["listening_timings"] = {
                    k: v
                    for k, v in timings.items()
                    if k in {"model_ms", "owner_wall_ms", "total_ms", "decode_ms", "inference_ms"}
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                }
        body = {
            "contract": "khipu/eval-retrospective-source/v1",
            "mapping": mapping.model_dump(),
            "dataset_sha256": dataset["sha256"],
            "input_sha256": audio["sha256"],
            "response": response,
            "source": {k: row[k] for k in ("key", "source", "id", "sha256", "payload_sha256")},
            "retained_context": context,
            "context_scope": "receipt_level_not_verified_response_delivery",
            "record_ids": sorted(records),
            "routing_decision_ids": sorted(decisions),
            "linked_receipt_ids": sorted(links),
            "linked_receipt_bindings": row["dependency_receipts"],
            "evidence_class": "observational",
            "controlled": False,
            "input_equivalence": "user_declared_not_verified",
            "delivery_context": "Only retained fields shown; unrecorded prompts, transforms, context and tool use remain unknown",
            "quality_eligible": False,
        }
        return {"plan": body, "sha256": digest(canonical(body))}

    def read(self, identifier):
        row = self.datasets.store.read("observations", identifier)
        require(
            self.preview(Mapping.model_validate(row["body"]["mapping"]))["plan"] == row["body"],
            "Retrospective evidence changed",
        )
        return row

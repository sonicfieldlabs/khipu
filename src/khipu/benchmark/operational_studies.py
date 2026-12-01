"""Operational discovery around the immutable study-comparison v1 policy."""

from fastapi import HTTPException
from pydantic import Field

from .evaluations import Strict, require
from .identity import same_workspace, workspace_id
from .imports import canonical
from .sources import digest
from .studies import Studies


class CompletePreparation(Strict):
    expected: str = Field(pattern=r"^[a-f0-9]{64}$")


class OperationalStudies(Studies):
    @staticmethod
    def _intent_plan(study):
        return dict(
            contract="khipu/study-preparation/v1",
            study_id=study["id"],
            study_sha256=study["sha256"],
            dataset_sha256=study["body"]["dataset_sha256"],
            arms=[
                dict(
                    arm_id=arm["id"],
                    plan_sha256=digest(canonical(arm["plan"])),
                    campaign_id=digest(
                        canonical(
                            [
                                arm["plan"]["workspace"],
                                "study-" + study["id"] + "-" + arm["id"],
                            ]
                        )
                    )[:32],
                )
                for arm in study["body"]["arms"]
            ],
        )

    def _intent(self, study):
        identifiers = {
            digest(canonical([workspace, "study_preparations", study["id"]]))[:32]
            for workspace in (workspace_id(self.store.workspace), self.store.workspace)
        }
        rows = [
            self.store.read("study_preparations", own)
            for own in identifiers
            if self.store.path("study_preparations", own).exists()
        ]
        require(len(rows) <= 1, "Ambiguous study preparation intent")
        if not rows:
            return None
        row = rows[0]
        require(row["body"] == self._intent_plan(study), "Study preparation plan changed")
        return row

    def _admit_preparation(self, study):
        body = study["body"]
        require(
            body["runnable"]
            and all(a["deployment"] == "khipu-conformance-v1" for a in body["arms"]),
            "Live matrix execution remains unavailable; no fallback or spending",
        )
        current = self.preview(body["configuration"])["plan"]
        for arm, frozen in zip(current["arms"], body["arms"], strict=True):
            require(
                same_workspace(arm["plan"]["workspace"], frozen["plan"]["workspace"]),
                "Study workspace changed",
            )
            arm["plan"]["workspace"] = frozen["plan"]["workspace"]
            arm["plan_sha256"] = digest(canonical(arm["plan"]))
        require(current == body, "Runtime, inputs or qualification changed; freeze a new matrix")

    def _preparation(self, study, binding):
        intent = self._intent(study)
        retained, remaining = [], []
        for arm, expected in zip(
            study["body"]["arms"], self._intent_plan(study)["arms"], strict=True
        ):
            cid = expected["campaign_id"]
            if binding:
                if intent:
                    require(
                        binding["body"]["campaigns"][arm["id"]] == cid,
                        "Study preparation campaign identity changed",
                    )
                retained.append(dict(expected, campaign_id=binding["body"]["campaigns"][arm["id"]]))
            elif self.campaigns.store.path(cid).exists():
                require(intent is not None, "Study run binding missing for retained campaigns")
                state, events = self.campaigns.store.read(cid)
                self.campaigns.check_workspace(state)
                trials = {
                    digest(canonical([cid, spec]))[:32]: dict(
                        id=digest(canonical([cid, spec]))[:32],
                        spec=spec,
                        status="planned",
                        attempts=[],
                        passes=[],
                    )
                    for spec in arm["plan"]["trials"]
                }
                require(
                    len(events) == 1
                    and events[0]["kind"] == "frozen"
                    and state
                    == dict(
                        id=cid,
                        contract="khipu/benchmark-campaign/v1",
                        plan=arm["plan"],
                        status="frozen",
                        created_at=state.get("created_at"),
                        trials=trials,
                    ),
                    "Study preparation arm changed or was dispatched; inspect Runs",
                )
                retained.append(dict(expected, journal_sha256=events[-1]["sha256"]))
            else:
                remaining.append(dict(expected))
        report = dict(
            status="prepared" if binding else "partial" if intent else "not_prepared",
            intent_sha256=intent["sha256"] if intent else None,
            binding_sha256=binding["sha256"] if binding else None,
            study_sha256=study["sha256"],
            retained=retained,
            remaining=remaining,
            can_complete=intent is not None and binding is None,
            note="Preparation retains arm campaigns and their binding without dispatch. Start is a separate action.",
        )
        return dict(report, expected=digest(canonical(report)))

    def runs(self, identifier):
        study = self.read(identifier)
        # Own modern/legacy identities must never be mistaken for unrelated damage.
        for workspace in (workspace_id(self.store.workspace), self.store.workspace):
            own = digest(canonical([workspace, "study_runs", identifier]))[:32]
            if self.store.path("study_runs", own).exists():
                own_row = self.store.read("study_runs", own)
                require(
                    isinstance(own_row.get("body"), dict)
                    and own_row["body"].get("study_id") == identifier,
                    "Study run binding identity changed",
                )
        rows, failures = self.store.scan("study_runs")
        require(
            not any("limit" in f["reason"] for f in failures),
            "Study binding discovery limited; ambiguity cannot be excluded",
        )
        matches = [
            r
            for r in rows
            if isinstance(r.get("body"), dict) and r["body"].get("study_id") == identifier
        ]
        require(len(matches) <= 1, "Ambiguous study run binding")
        if not matches:
            self._preparation(study, None)
            return None
        row = matches[0]
        require(
            row["body"]["study_sha256"] == study["sha256"]
            and set(row["body"]["campaigns"]) == {a["id"] for a in study["body"]["arms"]},
            "Study run membership changed",
        )
        for arm in study["body"]["arms"]:
            state, _ = self.campaigns.store.read(row["body"]["campaigns"][arm["id"]])
            self.campaigns.check_workspace(state)
            require(
                state["plan"] == arm["plan"], "Campaign no longer matches the reviewed study arm"
            )
        self._preparation(study, row)
        return row

    def prepare(self, identifier, expected=None):
        with self.lock:
            require(
                not self.worker or not self.worker.is_alive(), "Another study matrix is running"
            )
            # The campaign process lease also prevents an arm from being dispatched
            # between the pristine-journal check and the completed binding write.
            lease = self.campaigns.store.lease()
            try:
                study = self.read(identifier)
                self._admit_preparation(study)
                binding = self.runs(identifier)
                report = self._preparation(study, binding)
                if expected is not None:
                    require(report["expected"] == expected, "Preparation changed; inspect it again")
                if binding is None:
                    self.store.save("study_preparations", self._intent_plan(study), identifier)
                    for arm in study["body"]["arms"]:
                        self.campaigns.store.freeze(
                            arm["plan"], "study-" + identifier + "-" + arm["id"]
                        )
                    # Recheck all retained journals before publishing the binding.
                    self._preparation(study, None)
                    self.store.save(
                        "study_runs",
                        dict(
                            study_id=identifier,
                            study_sha256=study["sha256"],
                            campaigns={
                                a["arm_id"]: a["campaign_id"]
                                for a in self._intent_plan(study)["arms"]
                            },
                        ),
                        identifier,
                    )
            finally:
                lease.close()
        return self.detail(identifier)

    def start(self, identifier):
        with self.lock:
            if self.runs(identifier) is None:
                require(
                    self._intent(self.read(identifier)) is None,
                    "Study preparation was interrupted; complete preparation before Start",
                )
                self.prepare(identifier)
            return super().start(identifier)

    def detail(self, identifier):
        row = super().detail(identifier)
        report = self._preparation(self.read(identifier), self.runs(identifier))
        if report["can_complete"]:
            row["campaigns"] = {
                a["arm_id"]: self.campaigns.detail(a["campaign_id"]) for a in report["retained"]
            }
        return dict(row, preparation=report)

    def evidence(self, identifier):
        binding = self.runs(identifier)
        cids = set(binding["body"]["campaigns"].values()) if binding else set()
        rows, failures = self.store.scan("evaluations")
        reviews, review_failures = self.store.scan("reviews")
        _, binding_failures = self.store.scan("study_runs")
        out, unavailable = [], len(failures) + len(review_failures) + len(binding_failures)
        for row in rows:
            if row["body"].get("selection", {}).get("campaign_id") in cids:
                try:
                    self.evaluations.read(row["id"])
                    out.append(
                        dict(
                            id=row["id"],
                            selection=row["body"]["selection"],
                            spec=row["body"]["spec"],
                            reviews=[
                                r for r in reviews if r["body"].get("evaluation_id") == row["id"]
                            ],
                        )
                    )
                except (HTTPException, ValueError, OSError):
                    unavailable += 1
        return dict(
            evaluations=out,
            unavailable=unavailable,
            partial=unavailable > 0,
            coverage="Bounded metadata discovery; unavailable or limited rows are excluded",
            note="This results view reveals reviewer identities and scores; keep it outside independent judging",
        )

# Operational Fart classification coverage v2

The policy is
`khipu/classification-coverage/v2`, implemented in
`src/khipu/benchmark/classification.py`. This is a separate diagnostic view of
currently verified native evidence. It does not replace a frozen comparison,
change its hash, enter a portable archive, or enable model ranking.

## States and denominators

Only canonical Fart trials enter this view: repetition zero, a primary variant,
and Direct Raw. Each arm retains its own counts.

| Evidence | Operational outcome | Prediction | Enters classification metrics? |
| --- | --- | --- | --- |
| Completed execution; no selected review, one review or disputed reviews | `missing_review` | null | No |
| Failed execution | `execution_failed` | null | No |
| Cancelled, unknown or unfinished execution | Separate execution outcome | null | No |
| Completed execution; resolved selected review predicts target/foil | `target` / `foil` | Observed class | With a known label |
| Completed execution; resolved selected review abstains | `undetermined` | `undetermined` | With a known label; counts against recall |
| Completed execution; resolved selected review records refusal | `refused` | Recorded prediction, refusal true | With a known label; counts against recall |
| Unknown label | Outcome retained; missing-label count | As above | No |

Execution takes precedence over judging. Single/disputed review states remain
visible on each outcome, but are not a resolved prediction. A missing review
cannot manufacture an abstention, refusal or numeric classification score.

The assessable denominator contains completed, resolved selected reviews with
known target/foil labels. Recall and F1 include observed abstention/refusal as
misses. False-positive rate uses all assessable foil rows, including observed
abstention/refusal. Class coverage counts target/foil predictions over that same
assessable denominator; refusal rate uses the same denominator. Review coverage
counts completed resolved reviews over all canonical trials. Missing judging,
unsuccessful execution and unknown labels are excluded from metrics and disclosed.
An empty denominator produces null, shown as **Unassessable**. Missing labels can
overlap with other gaps; their counts are not added to the excluded total.

These are explicitly selected-review diagnostics. User-declared labels are not
verified semantic gold, and a resolved review record does not attest actual human
independence. The same-arm non-Fart baseline rule for primary scores is unchanged.
Classification diagnostics do not fill missing primary scores or create eligibility.

## Historical and API boundary

The original evaluator, estimator, study and dataset preparation modules are
unchanged. Existing v1 output may represent absent judging as undetermined; that
output remains available in a labelled historical disclosure for exact replay.

Native comparison preview/save/open responses now include a sibling
`operational_classification` field. Its policy digest, source-plan digest and own
digest bind the derived view to the validated comparison. The frozen `plan` or
`body`, `sha256`, saved record and archive remain unchanged. Current campaign,
evaluation, review and source validation runs before exposing the view. A changed
or unavailable source refuses the response. Imported historical archives retain
their versioned replay; they are not silently converted to this policy.

The current panel displays coverage, exclusions, failure, missing judging,
observed abstention/refusal and diagnostic F1. It never derives new coverage from
an old frozen summary when the operational field is absent. Scientific eligibility
is false and rank is null. This local method review does not provide independent
scientific approval or a preregistered pilot estimand.

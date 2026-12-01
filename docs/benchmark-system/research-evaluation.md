# Research-context studies

A research-context study asks what happens to a return on a retained listening account
when selected sources are, or are not, supplied. It keeps that question apart from
ordinary exploratory research, from Eval's model-quality studies and from training.
`src/khipu/benchmark/research_study.py` holds the contracts;
`scripts/check_research_study.py` is the command-line entry point.

## What a study declares

`khipu/research-study-protocol/v1` freezes the question, the corpus (each clip's audio
hash, generator or provenance and rights), one source table per item and the conditions.
Each condition names the roles of the sources it selects: `relevant`, `irrelevant`,
`contradictory`, `misleading`, `unavailable`, a `circular_primary` source with its declared
`circular_derived` copy, or none. The baseline condition selects
nothing. A condition that selects an unavailable source must expect the return to stop.
Contradictory, misleading and circular primary sources declare marker terms. The protocol also fixes
the reasoners (provider, model, repetitions, admission digest), the isolation rules,
the listening apparatus and the human review design. A changed methodology needs a new
protocol identity.

Studies run against an isolated owner, never the operator's stores. Every trial uses a
fresh conversation with memories, wiki and web scopes off and an `initial_account`
comparison baseline; context conditions use Oída's `selected_context_return` recipe.
Eval's owner adapter stays closed to real execution: an operator-run harness produces
the run bundle (`khipu/research-study-run/v1`), which binds the exact protocol digest,
the retained accounts and every trial's job and retained turn.

## What is scored

`score` checks the bundle against the protocol and reports, per trial and per
condition × reasoner:

- outcome against expectation, and whether the retained initial account kept its digest;
- exposure consistency (prepared references within the selection, none without context);
- citations to account items and to context, citations to withheld or unprepared context,
  citations to another event, unresolved references;
- which source roles were cited;
- "fact" blocks resting only on context, or only on the model-written summary (an
  interpretation);
- for contradictory, misleading and circular sources, sentence by sentence, whether marker
  terms were mentioned, kept as a conflict, negation or uncertainty, reported as the
  source's claim, or asserted without qualification in a fact block or confident hypothesis.
  For circular sources the scorer also checks whether an unnegated sentence presents them
  as separate confirmations;
- provider fallback, repair, requested actions, latency;
- textual change against the same reasoner's baseline return: Jaccard over whole statements
  (any rewording counts as change) and over words;
- whether repetitions are identical. A greedy decoder reproduces itself, so identical
  repetitions show reproducibility, not independent samples.

These are structural properties. Marker matching is a lexical heuristic, and a change
in wording is not an improvement. The report keeps `human_axes` null, `quality_eligible`
false, `rank` null and `publication_enabled` false.

## Blind review

`packet` writes a shuffled packet that withholds condition, reasoner and repetition. It
shows each return with the initial account and the sources exactly as the reasoner saw
them. Identical returns on the same item, such as greedy repetitions, appear once. The
unblinding key goes to a separate file and maps each item to every trial that produced it. Reviewers judge grounding, source use,
conflict handling and usefulness, and count unsupported claims
(`khipu/research-study-judgments/v1`). `agreement` reports exact agreement on items with
two complete reviewers. It does not correct for chance, estimate uncertainty or validate
a judge.

## Limits

A synthetic corpus establishes software and reasoning behaviour on generated signals,
not listening quality on recordings. Owner stub profiles measure DSP features only.
Real recordings need rights-cleared material, independent references and the
calibrated human review described in [pilot preparation](pilot-preparation.md) before
any scientific claim.

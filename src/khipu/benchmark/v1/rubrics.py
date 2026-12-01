"""Local exploratory human rubric v1; anchors are rules, not calibration evidence."""

from .. import catalog
from ..imports import canonical
from ..sources import digest

FOCUS = {
    "event_layer_coverage_specificity": "reference-supported foreground and background events and their specificity",
    "temporal_grounding": "reference-supported event order, intervals and transitions",
    "polyphonic_differentiation": "simultaneous layers, overlap and masking relationships",
    "scene_acoustic_coherence": "spatial/acoustic relationships without invented location or ecology",
    "audible_qualities": "event-linked timbre, envelope and texture",
    "calibration_unknowns": "confidence, alternatives and explicit evidence limits",
    "timbre_sonic_matter": "reference-supported grain, brightness and timbral variation",
    "morphology_envelope_transients": "attack, sustain, decay and transient development",
    "spectral_tonal": "tonal/noisy tendency and spectral movement without invented measurements",
    "texture_microsound": "granularity, density, recurrence and microstructure",
    "material_action_source_reasoning": "acoustic links to material/action hypotheses and viable alternatives",
    "scale_space_assembly_mediation": "qualified scale, space, assembly and mediation hypotheses",
    "distinction_calibration": "separation of description, cause, evocation and uncertainty",
    "physical_source_action_grounding": "actual producing material/action supported by source records",
    "evoked_object_event_recognition": "depicted object/event supported by independent perception reports",
    "dual_awareness": "explicit separation and relation of producing cause and depicted event",
    "acoustic_evidence": "specific acoustic observations supporting cause and evocation separately",
    "foley_fabrication_sensitivity": "evidence-supported construction or mediation without assuming task membership proves foley",
    "calibration_alternatives": "separately calibrated causal and evocative alternatives",
    "source_fart_foil_discrimination": "verified target/foil recognition without collapsing undetermined into foil",
    "supported_acoustic_qualities": "reference-supported timbre, texture and envelope of the event",
    "timing_rhythm_sequence": "event timing, repetition and rhythm",
    "calibrated_alternatives": "uncertainty and viable alternative causes",
    "concise_relevance": "task-relevant acoustic description without unrelated narrative",
    "absence_unsupported_scene": "absence of unsupported people, settings or contextual claims",
}


def rubric(exercise):
    recipe = next(e for e in catalog.exercises()["exercises"] if e["id"] == exercise)
    criteria = {}
    for key, weight in recipe["rubric_weights"].items():
        focus = FOCUS[key]
        criteria[key] = {
            "weight": weight,
            "reference_requirement": "A curator assertion addressing " + focus,
            "anchors": [
                "Absent or contradicted: " + focus + ".",
                "Vague mention of " + focus + "; substantial omissions or unsupported certainty.",
                "Core " + focus + " is supported; material gaps remain.",
                "Specific, largely complete " + focus + "; only minor omissions.",
                "Complete, precise " + focus + ", with evidence limits and no material error.",
            ],
        }
    value = {
        "contract": "khipu/benchmark-rubric/v1",
        "version": "1.0.0-exploratory",
        "exercise": exercise,
        "criteria": criteria,
        "missing": "null criterion; show assessed weight; never renormalize",
        "penalty": {
            "maximum": recipe.get("unsupported_claim_penalty_max", 0),
            "minor": 5,
            "major": 10,
            "minor_definition": "Unsupported incidental detail that does not change the main account",
            "major_definition": "Unsupported cause, identity, location or measurement central to the account",
            "requires": "Exact distinct response quote, rationale and contradicting/limiting reference assertion",
        },
        "evaluator": "human-local-v1",
        "calibration": "not_established",
        "machine_judge": {"qualified": False, "reason": "No calibrated, isolated judge adapter"},
        "failure_policy": "Only proven admitted execution failure is capability zero; uncertainty/missing evidence stays null",
        "fart_policy": "Undetermined/refused remain in total and class recall denominators; neither is a predicted foil",
        "aci": "harmonic_mean(source, evocation) * calibration / 100; null for any missing component",
    }
    return dict(value, sha256=digest(canonical(value)))

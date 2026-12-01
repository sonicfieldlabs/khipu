"""One source registry for Khipu and its loom: terms read and dated decide what each source is used for."""

import json

import pytest
from pydantic import ValidationError

from khipu import source_registry as registry
from khipu.source_inputs import ANALYSABLE, RADIOS, refusal

# Khipu's catalogue before the shared registry (centaur/radio-catalog/v1): every id stays findable.
FORMER_KHIPU_IDS = [
    "somafm",
    "somafm_dronezone",
    "somafm_defcon",
    "somafm_spacestation",
    "somafm_lush",
    "somafm_deepspaceone",
    "somafm_suburbsofgoa",
    "somafm_secretagent",
    "kexp",
    "wnyc",
    "radioparadise_main",
    "radioparadise_mellow",
    "dublab",
    "wfmu",
    "nts1",
    "nts2",
    "bbc_world",
    "resonancefm",
    "fip",
    "francemusique",
    "swiss_classic",
    "blu_radio_co",
    "caracol_radio_co",
    "wradio_colombia",
    "antena1_brasil",
    "flashback_brasil",
    "radio_rivadavia_ar",
    "laretro_chile",
    "delsol_uruguay",
    "fmr",
    "jacaranda_sa",
    "bosveld_sa",
    "kameme_kenya",
    "kbc_kenya",
    "radio_east_ng",
    "rfi_haoussa",
    "rts_senegal",
    "radio_aswat_ma",
    "cairo_quran_eg",
    "shonan_beach_jp",
    "jazz_sakura_jp",
    "listen_moe_jp",
    "bigb_kpop_kr",
    "iradio_jakarta",
    "rdi_jakarta",
    "bollywood_india",
    "rrr",
    "rnz",
    "voice_of_lebanon",
    "radio_liban_libre",
    "virgin_radio_tr",
    "powerfm_turkey",
    "monte_carlo_doualiya",
    "sumer_fm_iraq",
]
# The registry a radio supervisor kept before it (sources/v2).
FORMER_LOOM_IDS = [
    "locustream_1010",
    "locustream_2588",
    "locustream_1693",
    "locustream_1695",
    "locustream_274",
    "cyberforest_utokyo",
    "resonance_fm",
    "rnz_national",
    "mcd_arabic",
    "rts_rsi",
    "kexp",
    "fine_music_radio",
    "triple_r",
    "radio_rivadavia",
    "shonan_beach_fm",
    "emisora_cultural_udea",
    "radio_alhara",
    "somafm_groove_salad",
]
# The five the loom heard from 28 October, and the ten eme admitted from N4's survey (14 November).
ADMITTED = [
    "locustream_1010",
    "locustream_2588",
    "locustream_1693",
    "locustream_1695",
    "locustream_274",
    "locustream_2835",
    "locustream_2609",
    "locustream_2691",
    "locustream_1085",
    "locustream_3049",
    "locustream_296",
    "locustream_2882",
    "locustream_2652",
    "locustream_2924",
    "locustream_2087",
]


def raw():
    return json.loads(registry.default_path().read_text(encoding="utf-8"))


def test_both_former_lists_are_one_registry():
    reg = registry.load()
    assert reg.contract == "khipu/sources/v3"
    for former in FORMER_KHIPU_IDS + FORMER_LOOM_IDS:
        assert registry.find(former, reg) is not None, former
    assert registry.find("triple_r", reg).id == "rrr", "the loom's id is an alias of Khipu's"
    assert [s.id for s in reg.sources if s.state == "admitted"] == ADMITTED
    catalogue = [r["id"] for r in RADIOS]
    assert set(FORMER_KHIPU_IDS) | set(ADMITTED) == set(catalogue)
    from khipu.source_inputs import refusal

    captured = [i for i in catalogue if not refusal(i)]
    assert len(captured) <= 64, "Oída's capture manifest holds at most 64 sources"


def test_every_reading_of_terms_is_dated_and_every_admission_measured():
    for source in registry.load().sources:
        if source.state == "unchecked":
            assert source.rights is None
            continue
        assert source.rights.checked_at >= "2026-10-28"
        assert source.rights.read and all(url.startswith("https://") for url in source.rights.read)
        if source.state == "admitted":
            assert source.qualification and source.profile and source.profile.windows > 0


def test_a_source_whose_terms_refuse_analysis_is_refused_by_khipu():
    reason = refusal("somafm_lush")
    assert reason and "permission" in reason
    assert refusal("somafm_groove_salad"), "a former id is refused like the source"
    assert refusal(None, "https://ice5.somafm.com/dronezone-128-mp3"), "and so is its stream"
    assert refusal("kexp"), "terms read: personal use only"
    assert refusal("wnyc") is None, "terms not read: local analysis as before"
    assert refusal("locustream_1010") is None
    assert {r["id"] for r in ANALYSABLE} == {r["id"] for r in RADIOS if refusal(r["id"]) is None}
    assert not any(r["id"].startswith("somafm") for r in ANALYSABLE)


def test_a_publishable_session_takes_only_admitted_sources_with_publication_allowed():
    assert [s.id for s in registry.publishable(ADMITTED)] == ADMITTED
    with pytest.raises(registry.Refused, match="have not been read"):
        registry.publishable(["locustream_1010", "wnyc"])
    with pytest.raises(registry.Refused, match="do not allow"):
        registry.publishable(["kexp"])
    open_candidate = next(
        s
        for s in registry.load().sources
        if s.state == "candidate" and s.rights.uses.text_publication == "allowed"
    )
    with pytest.raises(registry.Refused, match="not admitted"):
        registry.publishable([open_candidate.id])
    with pytest.raises(registry.Refused, match="not in the source registry"):
        registry.publishable(["no_such_radio"])


def test_a_window_is_kept_only_where_the_terms_allow_recording():
    assert registry.require("locustream_1010", "temporary_recording").id == "locustream_1010"
    for refused in ("wnyc", "somafm", "rnz"):
        with pytest.raises(registry.Refused):
            registry.require(refused, "temporary_recording")


def test_the_registry_refuses_what_its_terms_do_not_support():
    value = raw()
    unchecked = next(s for s in value["sources"] if s["state"] == "unchecked")
    unchecked["state"] = "admitted"
    with pytest.raises(ValidationError):
        registry.Registry.model_validate(value)

    value = raw()
    admitted = next(s for s in value["sources"] if s["state"] == "admitted")
    del admitted["profile"]
    with pytest.raises(ValidationError, match="measured profile"):
        registry.Registry.model_validate(value)

    value = raw()
    excluded = next(s for s in value["sources"] if s["state"] == "excluded")
    del excluded["rights"]
    with pytest.raises(ValidationError, match="terms read and dated"):
        registry.Registry.model_validate(value)

    value = raw()
    value["sources"][1]["aliases"] = [value["sources"][0]["id"]]
    with pytest.raises(ValidationError, match="repeat"):
        registry.Registry.model_validate(value)

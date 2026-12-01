import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "check_css", Path(__file__).parents[1] / "scripts/check_css.py"
)
check_css = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(check_css)


def test_every_selector_is_defined_once():
    # DESIGN.md §11 (design plan U4): one rule of its own per selector and context, and no
    # property set for it by two rules. The U0 baseline counted 51 duplicates.
    assert check_css.duplicates() == {}


def test_the_lint_sees_a_split_rule_and_a_quiet_override():
    text = """
    .a { color: red; }
    .a { margin: 0; }
    .b, .c { color: red; }
    .c { color: blue; }
    .d, .e { gap: 1px; }
    .e { color: blue; }
    @media (max-width: 1px) { .a { color: green; } }
    """
    rules = list(check_css.rules(text))
    own = [(c, s) for c, sels, _ in rules for s in sels if len(sels) == 1]
    assert own.count(("", ".a")) == 2
    assert ("@media (max-width: 1px)", ".a") in own
    assert check_css.split_selectors(":where(a, b), .c") == [":where(a, b)", ".c"]

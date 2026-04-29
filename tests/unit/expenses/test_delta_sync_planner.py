from decimal import Decimal

from polaris.db.enums import ExpenseKind
from polaris.expenses.domain.fixed_expense_template import FixedExpenseTemplate
from polaris.expenses.domain.services.delta_sync_planner import (
    DeltaDecision,
    ParsedFixedExpenseRow,
    plan_delta,
)


def _template(
    description: str,
    *,
    default_value: Decimal = Decimal("100"),
    active: bool = True,
    due_day: int = 5,
) -> FixedExpenseTemplate:
    return FixedExpenseTemplate(
        id=description,
        description=description,
        category="other",
        due_day=due_day,
        default_value=default_value,
        kind=ExpenseKind.recurring,
        subscription_subcategory=None,
        commitment_id=None,
        active=active,
        created_at=None,
        disabled_at=None,
        ingestion_id=None,
    )


def _row(
    description: str, *, value: Decimal = Decimal("100"), due_day: int = 5
) -> ParsedFixedExpenseRow:
    return ParsedFixedExpenseRow(description=description, due_day=due_day, value=value)


class FakeEmbedder:
    """Embedder that returns vectors from an explicit description→vector map."""

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            if t not in self.vectors:
                raise KeyError(f"FakeEmbedder has no vector for {t!r}")
            out.append(self.vectors[t])
        return out


# ── exact match ──────────────────────────────────────────────────────────


def test_create_when_no_existing_templates():
    rows = [_row("Aluguel", value=Decimal("2500"))]
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[], embedder=FakeEmbedder({})
    )
    assert len(decisions) == 1
    assert decisions[0].action == "create"
    assert decisions[0].parsed_row is rows[0]


def test_noop_when_exact_match_same_value():
    tpl = _template("Aluguel", default_value=Decimal("2500"))
    rows = [_row("Aluguel", value=Decimal("2500"))]
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert len(decisions) == 1
    assert decisions[0].action == "noop"
    assert decisions[0].existing_template is tpl


def test_update_value_when_exact_match_different_value():
    tpl = _template("Aluguel", default_value=Decimal("2500"))
    rows = [_row("Aluguel", value=Decimal("2700"))]
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert len(decisions) == 1
    assert decisions[0].action == "update_value"
    assert decisions[0].existing_template is tpl


def test_exact_match_is_case_insensitive():
    tpl = _template("Aluguel", default_value=Decimal("2500"))
    rows = [_row("aluguel", value=Decimal("2500"))]
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert decisions[0].action == "noop"


def test_exact_match_inactive_template_yields_noop():
    """No automatic reactivation: spec says inactive template that returned in
    the spreadsheet stays inactive — operator must reactivate explicitly."""
    tpl = _template("Aluguel", active=False)
    rows = [_row("Aluguel")]
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert decisions[0].action == "noop"
    assert decisions[0].existing_template is tpl


# ── fuzzy match ──────────────────────────────────────────────────────────


def test_update_value_via_fuzzy_match():
    tpl = _template("aluguel", default_value=Decimal("2500"))
    rows = [_row("aluguel apto", value=Decimal("2700"))]
    embedder = FakeEmbedder(
        {
            "aluguel apto": [1.0, 0.0],
            "aluguel": [0.95, 0.31],  # cosine ≈ 0.95
        }
    )
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=embedder
    )
    assert len(decisions) == 1
    assert decisions[0].action == "update_value"
    assert decisions[0].existing_template is tpl
    assert decisions[0].similarity_score is not None
    assert decisions[0].similarity_score > 0.85


def test_noop_via_fuzzy_match_same_value():
    tpl = _template("aluguel", default_value=Decimal("2500"))
    rows = [_row("aluguel apto", value=Decimal("2500"))]
    embedder = FakeEmbedder(
        {"aluguel apto": [1.0, 0.0], "aluguel": [0.95, 0.31]}
    )
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=embedder
    )
    assert decisions[0].action == "noop"


def test_ambiguous_when_two_candidates_close_in_similarity():
    tpl_a = _template("Internet residencial", default_value=Decimal("100"))
    tpl_b = _template("Internet pacote pro", default_value=Decimal("200"))
    rows = [_row("Internet", value=Decimal("150"))]
    # two near-equal sims around 0.78/0.76 — ambiguous (no fuzzy_threshold met
    # with a clear margin).
    embedder = FakeEmbedder(
        {
            "Internet": [1.0, 0.0],
            "Internet residencial": [0.78, 0.6258],  # cosine ≈ 0.78
            "Internet pacote pro": [0.76, 0.6499],  # cosine ≈ 0.76
        }
    )
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl_a, tpl_b], embedder=embedder
    )
    # one ambiguous + two disable (templates not matched & active)
    actions = sorted(d.action for d in decisions)
    assert actions == ["ambiguous", "disable", "disable"]
    ambiguous = next(d for d in decisions if d.action == "ambiguous")
    assert {c.description for c in ambiguous.candidates} == {
        "Internet residencial",
        "Internet pacote pro",
    }
    # ordered desc by similarity
    assert ambiguous.candidates[0].description == "Internet residencial"


def test_create_when_top_similarity_below_ambiguous_threshold():
    tpl = _template("aluguel")
    rows = [_row("netflix")]
    embedder = FakeEmbedder({"netflix": [1.0, 0.0], "aluguel": [0.0, 1.0]})
    decisions = plan_delta(
        parsed_rows=rows, existing_templates=[tpl], embedder=embedder
    )
    create = next(d for d in decisions if d.action == "create")
    assert create.parsed_row is rows[0]


def test_fuzzy_match_with_close_runner_up_falls_back_to_ambiguous():
    """top sim ≥ fuzzy_threshold but within `margin` of runner-up → ambiguous,
    not update_value."""
    tpl_a = _template("Aluguel residencial")
    tpl_b = _template("Aluguel comercial")
    rows = [_row("Aluguel novo")]
    # Both ≥ 0.85 and within 0.03 of each other → margin 0.05 not met.
    embedder = FakeEmbedder(
        {
            "Aluguel novo": [1.0, 0.0],
            "Aluguel residencial": [0.92, 0.392],  # ≈ 0.92
            "Aluguel comercial": [0.90, 0.436],  # ≈ 0.90
        }
    )
    decisions = plan_delta(
        parsed_rows=rows,
        existing_templates=[tpl_a, tpl_b],
        embedder=embedder,
    )
    ambiguous = [d for d in decisions if d.action == "ambiguous"]
    assert len(ambiguous) == 1


# ── disable / noop on dropped templates ─────────────────────────────────


def test_disable_when_template_missing_from_parse():
    tpl = _template("Aluguel")
    decisions = plan_delta(
        parsed_rows=[], existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert len(decisions) == 1
    assert decisions[0].action == "disable"
    assert decisions[0].existing_template is tpl


def test_noop_disable_when_already_inactive():
    tpl = _template("Aluguel", active=False)
    decisions = plan_delta(
        parsed_rows=[], existing_templates=[tpl], embedder=FakeEmbedder({})
    )
    assert decisions[0].action == "noop"


# ── purity ──────────────────────────────────────────────────────────────


def test_planner_pure_function_no_session_imports():
    """The planner module must not import sqlalchemy or any DB-bound symbol."""
    import polaris.expenses.domain.services.delta_sync_planner as mod

    with open(mod.__file__) as f:
        src = f.read()
    for forbidden in ("sqlalchemy", "session", "polaris.db"):
        assert forbidden.lower() not in src.lower(), (
            f"planner unexpectedly references {forbidden!r}"
        )


def test_planner_returns_one_decision_per_row_plus_unmatched_templates():
    tpl_seen = _template("Aluguel")
    tpl_dropped = _template("Internet")
    rows = [_row("Aluguel", value=Decimal("100"))]
    decisions = plan_delta(
        parsed_rows=rows,
        existing_templates=[tpl_seen, tpl_dropped],
        embedder=FakeEmbedder(
            {
                "Aluguel": [1.0, 0.0],
                "Internet": [0.0, 1.0],
            }
        ),
    )
    by_action = {d.action: d for d in decisions}
    assert "noop" in by_action  # exact match Aluguel
    assert "disable" in by_action  # Internet dropped


def test_planner_idempotent():
    tpl = _template("Aluguel", default_value=Decimal("2500"))
    rows = [_row("Aluguel", value=Decimal("2700"))]
    a = plan_delta(parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({}))
    b = plan_delta(parsed_rows=rows, existing_templates=[tpl], embedder=FakeEmbedder({}))
    assert [d.action for d in a] == [d.action for d in b]


# ── DeltaDecision dataclass ──────────────────────────────────────────────


def test_delta_decision_defaults():
    d = DeltaDecision(action="create")
    assert d.parsed_row is None
    assert d.existing_template is None
    assert d.candidates == []
    assert d.similarity_score is None

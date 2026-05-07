from polaris.infra.llm.usage_stats import top_roles_by_cost


def _aggregated(by_role: dict) -> dict:
    return {"by_role": by_role}


def test_top_roles_by_cost_returns_top_n_sorted_desc():
    by_role = {
        "a": {"calls": 1, "cost": "0.05"},
        "b": {"calls": 2, "cost": "0.30"},
        "c": {"calls": 3, "cost": "0.10"},
        "d": {"calls": 4, "cost": "0.20"},
        "e": {"calls": 5, "cost": "0.40"},
        "f": {"calls": 6, "cost": "0.15"},
        "g": {"calls": 7, "cost": "0.02"},
    }
    result = top_roles_by_cost(_aggregated(by_role), limit=3)
    assert [r["role"] for r in result] == ["e", "b", "d"]
    assert all("calls" in r and "cost" in r for r in result)


def test_top_roles_by_cost_default_limit_is_5():
    by_role = {f"r{i}": {"calls": 1, "cost": f"0.{i:02d}"} for i in range(7)}
    result = top_roles_by_cost(_aggregated(by_role))
    assert len(result) == 5


def test_top_roles_by_cost_handles_empty_dict():
    assert top_roles_by_cost(_aggregated({})) == []


def test_top_roles_by_cost_handles_missing_by_role_key():
    assert top_roles_by_cost({}) == []


def test_top_roles_by_cost_tiebreak_by_name():
    by_role = {
        "x": {"calls": 1, "cost": "0.10"},
        "a": {"calls": 1, "cost": "0.10"},
        "m": {"calls": 1, "cost": "0.10"},
    }
    result = top_roles_by_cost(_aggregated(by_role), limit=10)
    assert [r["role"] for r in result] == ["a", "m", "x"]


def test_top_roles_by_cost_decimal_safety():
    by_role = {
        "small": {"calls": 1, "cost": "0.000123"},
        "big": {"calls": 1, "cost": "0.0009"},
    }
    result = top_roles_by_cost(_aggregated(by_role), limit=10)
    assert [r["role"] for r in result] == ["big", "small"]

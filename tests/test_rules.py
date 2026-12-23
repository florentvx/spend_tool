from datetime import date

import pytest

from spendtool.parsing import Transaction
from spendtool.rules import (
    RulesError,
    assign_categories,
    default_rules,
    load_rules,
    rule_matches,
    save_rules,
    validate,
)


def make_txn(id_: str, description: str) -> Transaction:
    return Transaction(
        id=id_,
        source="s.pdf",
        page=1,
        txn_date=date(2026, 12, 1),
        entered_date=date(2026, 12, 1),
        description=description,
        location="",
        country="",
        amount=1.0,
        kind="debit",
    )


def make_rule(**overrides) -> dict:
    rule = {
        "id": "r_1",
        "field": "normalized",
        "pattern": "WAITROSE",
        "mode": "contains",
        "category": "cat_groceries",
        "enabled": True,
        "order": 0,
    }
    rule.update(overrides)
    return rule


def fixture_rules() -> dict:
    return {
        "categories": [
            {"id": "cat_groceries", "name": "Groceries", "color": "#4CAF50", "order": 0, "monthly_budget": None},
            {"id": "cat_transport", "name": "Transport", "color": "#2196F3", "order": 1, "monthly_budget": None},
        ],
        "rules": [],
        "overrides": {},
    }


def test_default_rules_seed_nine_categories():
    data = default_rules()
    assert len(data["categories"]) == 9
    assert data["rules"] == []
    assert data["overrides"] == {}
    ids = [c["id"] for c in data["categories"]]
    assert len(set(ids)) == 9
    assert "cat_groceries" in ids


def test_load_creates_missing_file_and_roundtrips(tmp_path):
    path = tmp_path / "rules.json"
    data = load_rules(path)
    assert path.exists()
    assert data == default_rules()

    data["rules"].append(make_rule())
    save_rules(path, data)
    assert load_rules(path) == data


def test_load_rejects_invalid_json(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RulesError):
        load_rules(path)


def test_validate_rejects_bad_rule():
    data = fixture_rules()
    data["rules"].append(make_rule(mode="fuzzy"))
    with pytest.raises(RulesError):
        validate(data)


def test_validate_rejects_unknown_category_reference():
    data = fixture_rules()
    data["rules"].append(make_rule(category="cat_nope"))
    with pytest.raises(RulesError):
        validate(data)
    data = fixture_rules()
    data["overrides"]["t1"] = "cat_nope"
    with pytest.raises(RulesError):
        validate(data)


def test_validate_rejects_invalid_regex():
    data = fixture_rules()
    data["rules"].append(make_rule(mode="regex", pattern="[unclosed"))
    with pytest.raises(RulesError):
        validate(data)


@pytest.mark.parametrize(
    ("mode", "pattern", "description", "expected"),
    [
        ("equals", "WAITROSE", "WAITROSE", True),
        ("equals", "WAITROSE", "WAITROSE KINGSWAY", False),
        ("prefix", "WAITROSE", "WAITROSE KINGSWAY", True),
        ("prefix", "WAITROSE", "SQ WAITROSE", False),
        ("contains", "WAITROSE", "SQ *WAITROSE LONDON", True),
        ("regex", r"^SQ WAITROSE", "SQ *WAITROSE LONDON", True),
        ("regex", r"^WAITROSE", "SQ WAITROSE", False),
    ],
)
def test_rule_matches_modes(mode, pattern, description, expected):
    assert rule_matches(make_rule(mode=mode, pattern=pattern), description) is expected


def test_rule_matches_is_case_insensitive():
    assert rule_matches(make_rule(pattern="waitrose"), "WAITROSE KINGSWAY")
    assert rule_matches(make_rule(mode="regex", pattern="waitrose"), "WAITROSE KINGSWAY")


def test_rule_matches_raw_field():
    rule = make_rule(field="raw", mode="contains", pattern="mcdonalds 42")
    assert rule_matches(rule, "MCDONALDS 42") is True
    assert rule_matches(rule, "MCDONALDS") is False


def test_assign_first_matching_rule_wins():
    data = fixture_rules()
    data["rules"] = [
        make_rule(id="r_1", pattern="WAITROSE", category="cat_groceries", order=0),
        make_rule(id="r_2", pattern="WAITROSE", category="cat_transport", order=1),
    ]
    txn = make_txn("t1", "SQ *WAITROSE LONDON")
    assert assign_categories([txn], data) == {"t1": "cat_groceries"}


def test_assign_uses_order_field_not_list_position():
    data = fixture_rules()
    data["rules"] = [
        make_rule(id="r_late", pattern="WAITROSE", category="cat_transport", order=1),
        make_rule(id="r_early", pattern="WAITROSE", category="cat_groceries", order=0),
    ]
    txn = make_txn("t1", "WAITROSE")
    assert assign_categories([txn], data) == {"t1": "cat_groceries"}


def test_assign_skips_disabled_rules():
    data = fixture_rules()
    data["rules"] = [make_rule(enabled=False)]
    txn = make_txn("t1", "WAITROSE")
    assert assign_categories([txn], data) == {"t1": None}


def test_override_beats_rules():
    data = fixture_rules()
    data["rules"] = [make_rule(pattern="WAITROSE", category="cat_groceries")]
    data["overrides"]["t1"] = "cat_transport"
    txn = make_txn("t1", "WAITROSE")
    assert assign_categories([txn], data) == {"t1": "cat_transport"}


def test_override_to_missing_category_is_ignored():
    data = fixture_rules()
    data["overrides"]["t1"] = "cat_deleted"
    txn = make_txn("t1", "WAITROSE")
    assert assign_categories([txn], data) == {"t1": None}

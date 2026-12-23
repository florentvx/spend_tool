from datetime import date

from spendtool.analysis import compute_analysis
from spendtool.parsing import Transaction
from spendtool.rules import default_rules


def txn(id_, day, description, amount, kind="debit") -> Transaction:
    return Transaction(
        id=id_,
        source="s.pdf",
        page=1,
        txn_date=day,
        entered_date=day,
        description=description,
        location="",
        country="",
        amount=amount,
        kind=kind,
    )


def fixture_transactions() -> list[Transaction]:
    return [
        txn("t1", date(2026, 11, 5), "WAITROSE KINGSWAY", 30.00),
        txn("t2", date(2026, 11, 10), "TFL TRAVEL CH", 5.60),
        txn("t3", date(2026, 12, 3), "WAITROSE KINGSWAY", 45.50),
        txn("t4", date(2026, 12, 8), "SQ *PERKY BLENDERS COF", 6.30),
        txn("t5", date(2026, 12, 9), "SQ *PERKY BLENDERS COF", 6.30),
        txn("t6", date(2026, 12, 10), "PAYMENT RECEIVED - THANK YOU", 500.00, "credit"),
        txn("t7", date(2026, 12, 12), "AMAZON REFUND", 20.00, "credit"),
    ]


def fixture_rules() -> dict:
    return {
        "categories": [
            {"id": "cat_groceries", "name": "Groceries", "color": "#4CAF50", "order": 0, "monthly_budget": 100},
            {"id": "cat_transport", "name": "Transport", "color": "#2196F3", "order": 1, "monthly_budget": None},
            {"id": "cat_payments", "name": "Payments", "color": "#3F51B5", "order": 2, "monthly_budget": None},
        ],
        "rules": [
            {"id": "r1", "field": "normalized", "pattern": "WAITROSE", "mode": "contains",
             "category": "cat_groceries", "enabled": True, "order": 0},
            {"id": "r2", "field": "normalized", "pattern": "TFL", "mode": "contains",
             "category": "cat_transport", "enabled": True, "order": 1},
            {"id": "r3", "field": "normalized", "pattern": "PAYMENT RECEIVED", "mode": "contains",
             "category": "cat_payments", "enabled": True, "order": 2},
        ],
        "overrides": {},
    }


def test_contract_shape():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    assert set(result) == {
        "period",
        "totals",
        "reconciliation",
        "recap",
        "uncategorized",
        "timeline",
        "subscriptions",
    }
    assert set(result["period"]) == {"from", "to", "months"}
    assert set(result["totals"]) == {"spend", "payments", "refunds", "transaction_count"}
    assert set(result["recap"][0]) == {
        "category_id",
        "name",
        "color",
        "total",
        "count",
        "share",
        "avg",
        "budget",
        "budget_delta",
    }


def test_totals_sign_convention():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    assert result["totals"] == {
        "spend": 93.70,
        "payments": 500.00,
        "refunds": 20.00,
        "transaction_count": 7,
    }
    assert result["period"] == {"from": "2026-11-05", "to": "2026-12-12", "months": 2}


def test_recap_categories_and_shares():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    recap = {item["category_id"]: item for item in result["recap"]}
    groceries = recap["cat_groceries"]
    assert groceries["total"] == 75.50
    assert groceries["count"] == 2
    assert groceries["avg"] == 37.75
    assert groceries["share"] == round(75.50 / 93.70, 4)
    assert recap["cat_transport"]["total"] == 5.60
    assert recap["cat_payments"]["total"] == 0.0
    assert recap["cat_payments"]["count"] == 0


def test_budget_spans_selected_months():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    recap = {item["category_id"]: item for item in result["recap"]}
    groceries = recap["cat_groceries"]
    assert groceries["budget"] == 200.0
    assert groceries["budget_delta"] == round(75.50 - 200.0, 2)
    assert recap["cat_transport"]["budget"] is None
    assert recap["cat_transport"]["budget_delta"] is None


def test_uncategorized_groups_by_normalized_description():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    assert result["uncategorized"] == [
        {
            "description_raw": "SQ *PERKY BLENDERS COF",
            "description_normalized": "SQ PERKY BLENDERS COF",
            "count": 2,
            "total": 12.60,
            "total_spend": 12.60,
        },
        {
            "description_raw": "AMAZON REFUND",
            "description_normalized": "AMAZON REFUND",
            "count": 1,
            "total": 20.00,
            "total_spend": 0.0,
        },
    ]


def test_timeline_buckets_by_transaction_month():
    result = compute_analysis(fixture_transactions(), fixture_rules())
    timeline = {item["month"]: item for item in result["timeline"]}
    assert set(timeline) == {"2026-11", "2026-12"}
    assert timeline["2026-11"]["total"] == 35.60
    assert timeline["2026-11"]["by_category"] == {"cat_groceries": 30.00, "cat_transport": 5.60}
    assert timeline["2026-12"]["total"] == 58.10
    assert timeline["2026-12"]["by_category"] == {"cat_groceries": 45.50}


def test_date_range_filter():
    result = compute_analysis(fixture_transactions(), fixture_rules(), date_from=date(2026, 12, 1))
    assert result["period"] == {"from": "2026-12-01", "to": "2026-12-12", "months": 1}
    assert result["totals"]["spend"] == 58.10
    assert result["totals"]["transaction_count"] == 5
    recap = {item["category_id"]: item for item in result["recap"]}
    assert recap["cat_groceries"]["budget"] == 100.0
    assert recap["cat_groceries"]["budget_delta"] == round(45.50 - 100.0, 2)


def test_override_wins_over_rule():
    rules = fixture_rules()
    rules["overrides"]["t3"] = "cat_transport"
    result = compute_analysis(fixture_transactions(), rules)
    recap = {item["category_id"]: item for item in result["recap"]}
    assert recap["cat_groceries"]["total"] == 30.00
    assert recap["cat_transport"]["total"] == 51.10


def test_first_matching_rule_wins():
    rules = fixture_rules()
    rules["rules"].append(
        {"id": "r_dup", "field": "normalized", "pattern": "WAITROSE", "mode": "contains",
         "category": "cat_transport", "enabled": True, "order": 0}
    )
    result = compute_analysis(fixture_transactions(), rules)
    recap = {item["category_id"]: item for item in result["recap"]}
    assert recap["cat_groceries"]["total"] == 75.50
    assert recap["cat_transport"]["total"] == 5.60


def test_subscription_detection():
    transactions = [
        txn("s1", date(2026, 10, 15), "GIFFGAFF", 11.95),
        txn("s2", date(2026, 11, 15), "GIFFGAFF", 11.95),
        txn("s3", date(2026, 12, 15), "GIFFGAFF", 11.95),
        txn("s4", date(2026, 10, 20), "VARYING SHOP", 10.00),
        txn("s5", date(2026, 11, 20), "VARYING SHOP", 11.95),
        txn("s6", date(2026, 12, 20), "VARYING SHOP", 15.00),
        txn("s7", date(2026, 12, 1), "SAME MONTH LTD", 5.00),
        txn("s8", date(2026, 12, 2), "SAME MONTH LTD", 5.00),
        txn("s9", date(2026, 12, 3), "SAME MONTH LTD", 5.00),
    ]
    result = compute_analysis(transactions, fixture_rules())
    assert result["subscriptions"] == [
        {
            "merchant": "GIFFGAFF",
            "count": 3,
            "months": 3,
            "avg_amount": 11.95,
            "category_id": None,
        }
    ]


def test_reconciliation_passthrough():
    class FakeStatement:
        def reconciliation(self):
            return [
                {"check": "balance_identity", "expected": 793.82, "actual": 793.82, "ok": True}
            ]

    result = compute_analysis(fixture_transactions(), fixture_rules(), statements=[FakeStatement()])
    assert result["reconciliation"] == [
        {"check": "balance_identity", "expected": 793.82, "actual": 793.82, "ok": True}
    ]


def test_empty_inputs():
    result = compute_analysis([], default_rules())
    assert result["period"] == {"from": None, "to": None, "months": 0}
    assert result["totals"] == {"spend": 0.0, "payments": 0.0, "refunds": 0.0, "transaction_count": 0}
    assert result["uncategorized"] == []
    assert result["timeline"] == []
    assert result["subscriptions"] == []
    assert result["reconciliation"] == []
    assert all(item["total"] == 0.0 and item["share"] == 0.0 for item in result["recap"])

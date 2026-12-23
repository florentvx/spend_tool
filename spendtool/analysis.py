from __future__ import annotations

from datetime import date

from .normalize import normalize
from .rules import assign_categories


def _months_between(start: date | None, end: date | None) -> int:
    if start is None or end is None or end < start:
        return 0
    return (end.year - start.year) * 12 + (end.month - start.month) + 1


def _month_keys(start: date | None, end: date | None) -> list[str]:
    if start is None or end is None or end < start:
        return []
    keys = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        keys.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return keys


def _month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def compute_analysis(
    transactions,
    rules: dict,
    date_from: date | None = None,
    date_to: date | None = None,
    statements=(),
) -> dict:
    if date_from is not None and date_to is not None and date_to < date_from:
        date_from, date_to = date_to, date_from

    selected = [
        txn
        for txn in transactions
        if (date_from is None or txn.txn_date >= date_from)
        and (date_to is None or txn.txn_date <= date_to)
    ]
    period_from = date_from or (min((t.txn_date for t in selected), default=None))
    period_to = date_to or (max((t.txn_date for t in selected), default=None))
    months = _months_between(period_from, period_to)

    assignment = assign_categories(selected, rules)
    categories = sorted(rules.get("categories", []), key=lambda c: c.get("order", 0))
    cat_ids = {c["id"] for c in categories}

    debits = [t for t in selected if t.kind == "debit"]
    payments = [t for t in selected if t.is_payment]
    refunds = [t for t in selected if t.kind == "credit" and not t.is_payment]
    spend = round(sum(t.amount for t in debits), 2)

    spend_totals: dict[str, float] = {}
    spend_counts: dict[str, int] = {}
    for txn in debits:
        cat_id = assignment.get(txn.id)
        if cat_id in cat_ids:
            spend_totals[cat_id] = round(spend_totals.get(cat_id, 0.0) + txn.amount, 2)
            spend_counts[cat_id] = spend_counts.get(cat_id, 0) + 1

    recap = []
    for category in categories:
        cat_id = category["id"]
        total = spend_totals.get(cat_id, 0.0)
        count = spend_counts.get(cat_id, 0)
        budget = category.get("monthly_budget")
        budget_total = round(budget * months, 2) if budget is not None else None
        recap.append(
            {
                "category_id": category["id"],
                "name": category["name"],
                "color": category.get("color", "#9E9E9E"),
                "total": total,
                "count": count,
                "share": round(total / spend, 4) if spend else 0.0,
                "avg": round(total / count, 2) if count else 0.0,
                "budget": budget_total,
                "budget_delta": round(total - budget_total, 2)
                if budget_total is not None
                else None,
            }
        )

    uncategorized = _uncategorized(selected, assignment)
    timeline = _timeline(debits, assignment, categories, period_from, period_to)
    subscriptions = _subscriptions(debits, assignment)

    reconciliation = []
    for statement in statements:
        reconciliation.extend(statement.reconciliation())

    return {
        "period": {
            "from": period_from.isoformat() if period_from else None,
            "to": period_to.isoformat() if period_to else None,
            "months": months,
        },
        "totals": {
            "spend": spend,
            "payments": round(sum(t.amount for t in payments), 2),
            "refunds": round(sum(t.amount for t in refunds), 2),
            "transaction_count": len(selected),
        },
        "reconciliation": reconciliation,
        "recap": recap,
        "uncategorized": uncategorized,
        "timeline": timeline,
        "subscriptions": subscriptions,
    }


def uncategorized_summary(transactions, rules: dict) -> list[dict]:
    assignment = assign_categories(transactions, rules)
    return _uncategorized(list(transactions), assignment)


def _uncategorized(selected, assignment) -> list[dict]:
    groups: dict[str, dict] = {}
    for txn in selected:
        if assignment.get(txn.id) is not None:
            continue
        key = normalize(txn.description)
        group = groups.setdefault(
            key,
            {
                "description_raw": txn.description,
                "count": 0,
                "total": 0.0,
                "total_spend": 0.0,
            },
        )
        group["count"] += 1
        group["total"] = round(group["total"] + txn.amount, 2)
        if txn.kind == "debit":
            group["total_spend"] = round(group["total_spend"] + txn.amount, 2)
    output = [
        {
            "description_raw": group["description_raw"],
            "description_normalized": key,
            "count": group["count"],
            "total": group["total"],
            "total_spend": group["total_spend"],
        }
        for key, group in groups.items()
    ]
    output.sort(key=lambda item: (-item["total_spend"], item["description_normalized"]))
    return output


def _timeline(debits, assignment, categories, period_from, period_to) -> list[dict]:
    keys = _month_keys(period_from, period_to)
    if not keys:
        return []
    cat_ids = {c["id"] for c in categories}
    by_month: dict[str, dict] = {
        key: {"month": key, "total": 0.0, "by_category": {}} for key in keys
    }
    for txn in debits:
        bucket = by_month.get(_month_of(txn.txn_date))
        if bucket is None:
            continue
        bucket["total"] = round(bucket["total"] + txn.amount, 2)
        cat_id = assignment.get(txn.id)
        if cat_id in cat_ids:
            bucket["by_category"][cat_id] = round(
                bucket["by_category"].get(cat_id, 0.0) + txn.amount, 2
            )
    return list(by_month.values())


def _subscriptions(debits, assignment) -> list[dict]:
    groups: dict[str, list] = {}
    for txn in debits:
        groups.setdefault(normalize(txn.description), []).append(txn)
    output = []
    for merchant, txns in groups.items():
        amounts = [t.amount for t in txns]
        distinct_months = {_month_of(t.txn_date) for t in txns}
        if len(txns) < 3 or len(distinct_months) < 3:
            continue
        mean = sum(amounts) / len(amounts)
        if mean <= 0:
            continue
        if not all(abs(amount - mean) <= 0.1 * mean for amount in amounts):
            continue
        output.append(
            {
                "merchant": merchant,
                "count": len(txns),
                "months": len(distinct_months),
                "avg_amount": round(mean, 2),
                "category_id": assignment.get(txns[0].id),
            }
        )
    output.sort(key=lambda item: (-item["count"], item["merchant"]))
    return output

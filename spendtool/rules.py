from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from .normalize import normalize

MODES = ("equals", "prefix", "contains", "regex")
FIELDS = ("raw", "normalized")

STARTER_CATEGORIES = [
    ("Groceries", "#4CAF50"),
    ("Eating out", "#FF5722"),
    ("Transport", "#2196F3"),
    ("Shopping", "#9C27B0"),
    ("Bills & subscriptions", "#607D8B"),
    ("Health", "#E91E63"),
    ("Travel", "#00BCD4"),
    ("Payments", "#3F51B5"),
    ("Other", "#9E9E9E"),
]


class RulesError(ValueError):
    pass


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "category"


def default_rules() -> dict:
    categories = []
    used: set[str] = set()
    for order, (name, color) in enumerate(STARTER_CATEGORIES):
        base = f"cat_{_slug(name)}"
        cat_id = base
        while cat_id in used:
            cat_id = f"{base}_{len(used)}"
        used.add(cat_id)
        categories.append(
            {
                "id": cat_id,
                "name": name,
                "color": color,
                "order": order,
                "monthly_budget": None,
            }
        )
    return {"categories": categories, "rules": [], "overrides": {}}


def save_rules(path: str | Path, data: dict) -> None:
    path = Path(path)
    validate(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_rules(path: str | Path, create: bool = True) -> dict:
    path = Path(path)
    if not path.exists():
        data = default_rules()
        if create:
            save_rules(path, data)
        return data
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise RulesError(f"{path} is not valid JSON: {error}") from error
    validate(data)
    return data


def validate(data: dict) -> None:
    if not isinstance(data, dict):
        raise RulesError("rules file must be a JSON object")
    categories = data.get("categories")
    rules = data.get("rules")
    overrides = data.get("overrides")
    if not isinstance(categories, list):
        raise RulesError("categories must be a list")
    if not isinstance(rules, list):
        raise RulesError("rules must be a list")
    if not isinstance(overrides, dict):
        raise RulesError("overrides must be an object")

    cat_ids: set[str] = set()
    for category in categories:
        if not isinstance(category, dict):
            raise RulesError("each category must be an object")
        cat_id = category.get("id")
        if not isinstance(cat_id, str) or not cat_id:
            raise RulesError("category id must be a non-empty string")
        if cat_id in cat_ids:
            raise RulesError(f"duplicate category id {cat_id!r}")
        cat_ids.add(cat_id)
        if not isinstance(category.get("name"), str) or not category["name"]:
            raise RulesError(f"category {cat_id!r} needs a name")
        if category.get("monthly_budget") is not None and not isinstance(
            category.get("monthly_budget"), (int, float)
        ):
            raise RulesError(f"category {cat_id!r} monthly_budget must be a number")

    for rule in rules:
        if not isinstance(rule, dict):
            raise RulesError("each rule must be an object")
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id:
            raise RulesError("rule id must be a non-empty string")
        if rule.get("mode") not in MODES:
            raise RulesError(f"rule {rule_id!r} mode must be one of {MODES}")
        if rule.get("field") not in FIELDS:
            raise RulesError(f"rule {rule_id!r} field must be one of {FIELDS}")
        pattern = rule.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise RulesError(f"rule {rule_id!r} needs a pattern")
        if rule["mode"] == "regex":
            try:
                re.compile(pattern)
            except re.error as error:
                raise RulesError(f"rule {rule_id!r} has invalid regex: {error}") from error
        if rule.get("category") not in cat_ids:
            raise RulesError(f"rule {rule_id!r} references unknown category")
        if not isinstance(rule.get("enabled", True), bool):
            raise RulesError(f"rule {rule_id!r} enabled must be a boolean")

    for txn_id, cat_id in overrides.items():
        if cat_id not in cat_ids:
            raise RulesError(f"override for {txn_id!r} references unknown category {cat_id!r}")


def category_map(data: dict) -> dict[str, dict]:
    return {category["id"]: category for category in data.get("categories", [])}


def ordered_rules(data: dict) -> list[dict]:
    indexed = list(enumerate(data.get("rules", [])))
    indexed.sort(key=lambda pair: (pair[1].get("order", pair[0]), pair[0]))
    return [rule for _, rule in indexed]


def rule_matches(rule: dict, description: str) -> bool:
    field = rule.get("field", "normalized")
    text = normalize(description) if field == "normalized" else description
    pattern = rule["pattern"]
    mode = rule["mode"]
    if mode == "regex":
        try:
            return re.search(pattern, text, re.IGNORECASE) is not None
        except re.error:
            return False
    needle = pattern.lower()
    haystack = text.lower()
    if mode == "equals":
        return haystack == needle
    if mode == "prefix":
        return haystack.startswith(needle)
    return needle in haystack


def assign_categories(transactions, data: dict) -> dict[str, str | None]:
    categories = category_map(data)
    overrides = {
        txn_id: cat_id
        for txn_id, cat_id in (data.get("overrides") or {}).items()
        if cat_id in categories
    }
    rules = [r for r in ordered_rules(data) if r.get("enabled", True)]
    assignment: dict[str, str | None] = {}
    for txn in transactions:
        cat_id = overrides.get(txn.id)
        if cat_id is None:
            for rule in rules:
                if rule_matches(rule, txn.description):
                    cat_id = rule["category"]
                    break
        assignment[txn.id] = cat_id
    return assignment

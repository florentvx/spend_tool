from __future__ import annotations

import re
import uuid
from datetime import date
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from .analysis import compute_analysis, uncategorized_summary
from .normalize import normalize
from .parsing import ParseError, Statement, Transaction, parse_statement
from .rules import (
    RulesError,
    assign_categories,
    category_map,
    load_rules,
    ordered_rules,
    save_rules,
    validate,
)

DEFAULT_DATA_DIR = Path("data")
DEFAULT_WEB_DIR = Path("web")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "category"


def create_app(data_dir=None, web_dir=None) -> Flask:
    app = Flask(__name__)
    app.config["DATA_DIR"] = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    app.config["WEB_DIR"] = Path(web_dir) if web_dir is not None else DEFAULT_WEB_DIR

    def data_dir_path() -> Path:
        return Path(app.config["DATA_DIR"])

    def load_store() -> dict:
        return load_rules(data_dir_path() / "rules.json")

    def save_store(store: dict) -> None:
        save_rules(data_dir_path() / "rules.json", store)

    def load_statements() -> list[Statement]:
        return [parse_statement(path) for path in sorted(data_dir_path().glob("*.pdf"))]

    def load_transactions() -> list[Transaction]:
        return [txn for statement in load_statements() for txn in statement.transactions]

    @app.errorhandler(RulesError)
    def on_rules_error(error: RulesError):
        return jsonify({"error": str(error)}), 400

    @app.errorhandler(ParseError)
    def on_parse_error(error: ParseError):
        return jsonify({"error": str(error)}), 500

    @app.errorhandler(ApiError)
    def on_api_error(error: ApiError):
        return jsonify({"error": error.message}), error.status

    @app.get("/")
    def index():
        web_dir = Path(app.config["WEB_DIR"])
        if not (web_dir / "index.html").is_file():
            return jsonify({"error": "UI not built yet"}), 404
        return send_from_directory(web_dir, "index.html")

    @app.get("/<path:filename>")
    def web_file(filename: str):
        web_dir = Path(app.config["WEB_DIR"])
        if not (web_dir / filename).is_file():
            return jsonify({"error": "not found"}), 404
        return send_from_directory(web_dir, filename)

    @app.get("/api/analysis")
    def api_analysis():
        statements = load_statements()
        transactions = [txn for statement in statements for txn in statement.transactions]
        store = load_store()
        result = compute_analysis(
            transactions,
            store,
            date_from=_query_date("from"),
            date_to=_query_date("to"),
            statements=statements,
        )
        return jsonify(result)

    @app.get("/api/transactions")
    def api_transactions():
        store = load_store()
        transactions = load_transactions()
        assignment = assign_categories(transactions, store)
        categories = category_map(store)
        overrides = store.get("overrides", {})

        category = request.args.get("category")
        date_from = _query_date("from")
        date_to = _query_date("to")
        query = request.args.get("q", "").strip()

        if category == "uncategorized":
            keep = lambda txn: assignment.get(txn.id) is None
        elif category:
            if category not in categories:
                raise ApiError(400, f"unknown category {category!r}")
            keep = lambda txn: assignment.get(txn.id) == category
        else:
            keep = lambda txn: True

        items = []
        for txn in transactions:
            if not keep(txn):
                continue
            if date_from is not None and txn.txn_date < date_from:
                continue
            if date_to is not None and txn.txn_date > date_to:
                continue
            if query:
                haystack = f"{txn.description} {normalize(txn.description)}".lower()
                if query.lower() not in haystack:
                    continue
            cat_id = assignment.get(txn.id)
            cat = categories.get(cat_id)
            items.append(
                {
                    "id": txn.id,
                    "date": txn.txn_date.isoformat(),
                    "entered_date": txn.entered_date.isoformat(),
                    "description": txn.description,
                    "description_normalized": normalize(txn.description),
                    "location": txn.location,
                    "country": txn.country,
                    "amount": txn.amount,
                    "kind": txn.kind,
                    "is_payment": txn.is_payment,
                    "category_id": cat_id,
                    "category_name": cat["name"] if cat else None,
                    "category_color": cat.get("color") if cat else None,
                    "is_override": txn.id in overrides,
                    "source": txn.source,
                }
            )
        items.sort(key=lambda item: (item["date"], item["id"]), reverse=True)
        return jsonify({"transactions": items})

    @app.get("/api/uncategorized")
    def api_uncategorized():
        store = load_store()
        transactions = load_transactions()
        return jsonify(uncategorized_summary(transactions, store))

    @app.get("/api/rules")
    def api_rules_list():
        return jsonify({"rules": ordered_rules(load_store())})

    @app.post("/api/rules")
    def api_rules_create():
        body = _json_body()
        store = load_store()
        rule_id = body.get("id") or f"r_{uuid.uuid4().hex[:8]}"
        if any(rule["id"] == rule_id for rule in store["rules"]):
            raise ApiError(409, f"rule {rule_id!r} already exists")
        rules = store["rules"]
        next_order = max(
            (rule.get("order", index) for index, rule in enumerate(rules)), default=-1
        ) + 1
        rule = {
            "id": rule_id,
            "field": body.get("field", "normalized"),
            "pattern": body.get("pattern"),
            "mode": body.get("mode", "contains"),
            "category": body.get("category"),
            "enabled": body.get("enabled", True),
            "order": body.get("order", next_order),
        }
        store["rules"].append(rule)
        validate(store)
        save_store(store)
        return jsonify(rule), 201

    @app.put("/api/rules/<rule_id>")
    def api_rules_update(rule_id: str):
        body = _json_body()
        store = load_store()
        rule = next((r for r in store["rules"] if r["id"] == rule_id), None)
        if rule is None:
            raise ApiError(404, f"rule {rule_id!r} not found")
        for key in ("field", "pattern", "mode", "category", "enabled", "order"):
            if key in body:
                rule[key] = body[key]
        validate(store)
        save_store(store)
        return jsonify(rule)

    @app.delete("/api/rules/<rule_id>")
    def api_rules_delete(rule_id: str):
        store = load_store()
        remaining = [r for r in store["rules"] if r["id"] != rule_id]
        if len(remaining) == len(store["rules"]):
            raise ApiError(404, f"rule {rule_id!r} not found")
        store["rules"] = remaining
        save_store(store)
        return ("", 204)

    @app.post("/api/rules/reorder")
    def api_rules_reorder():
        body = _json_body()
        ids = body.get("ids")
        store = load_store()
        existing = [rule["id"] for rule in store["rules"]]
        if not isinstance(ids, list) or sorted(ids) != sorted(existing):
            raise ApiError(400, "ids must list every existing rule id exactly once")
        by_id = {rule["id"]: rule for rule in store["rules"]}
        for index, rule_id in enumerate(ids):
            by_id[rule_id]["order"] = index
        save_store(store)
        return jsonify({"rules": ordered_rules(store)})

    @app.get("/api/categories")
    def api_categories_list():
        store = load_store()
        categories = sorted(store["categories"], key=lambda c: c.get("order", 0))
        return jsonify({"categories": categories})

    @app.post("/api/categories")
    def api_categories_create():
        body = _json_body()
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ApiError(400, "category needs a name")
        store = load_store()
        used = {c["id"] for c in store["categories"]}
        base = f"cat_{_slug(name)}"
        cat_id = base
        while cat_id in used:
            cat_id = f"{base}_{len(used)}"
        orders = [c.get("order", index) for index, c in enumerate(store["categories"])]
        category = {
            "id": cat_id,
            "name": name.strip(),
            "color": body.get("color", "#9E9E9E"),
            "order": body.get("order", max(orders, default=-1) + 1),
            "monthly_budget": body.get("monthly_budget"),
        }
        store["categories"].append(category)
        validate(store)
        save_store(store)
        return jsonify(category), 201

    @app.put("/api/categories/<cat_id>")
    def api_categories_update(cat_id: str):
        body = _json_body()
        store = load_store()
        category = next((c for c in store["categories"] if c["id"] == cat_id), None)
        if category is None:
            raise ApiError(404, f"category {cat_id!r} not found")
        for key in ("name", "color", "order", "monthly_budget"):
            if key in body:
                category[key] = body[key]
        validate(store)
        save_store(store)
        return jsonify(category)

    @app.delete("/api/categories/<cat_id>")
    def api_categories_delete(cat_id: str):
        store = load_store()
        if not any(c["id"] == cat_id for c in store["categories"]):
            raise ApiError(404, f"category {cat_id!r} not found")
        transactions = load_transactions()
        before = assign_categories(transactions, store)
        removed_rules = [r for r in store["rules"] if r.get("category") == cat_id]
        store["rules"] = [r for r in store["rules"] if r.get("category") != cat_id]
        store["overrides"] = {
            txn_id: value
            for txn_id, value in store.get("overrides", {}).items()
            if value != cat_id
        }
        store["categories"] = [c for c in store["categories"] if c["id"] != cat_id]
        after = assign_categories(transactions, store)
        affected = sum(
            1
            for txn in transactions
            if before.get(txn.id) == cat_id and after.get(txn.id) is None
        )
        save_store(store)
        return jsonify(
            {
                "category_id": cat_id,
                "rules_deleted": len(removed_rules),
                "transactions_uncategorized": affected,
            }
        )

    @app.post("/api/transactions/<txn_id>/category")
    def api_transaction_category(txn_id: str):
        body = _json_body()
        cat_id = body.get("category_id")
        if not isinstance(cat_id, str) or not cat_id:
            raise ApiError(400, "category_id is required")
        statements = load_statements()
        txn = _find_transaction(statements, txn_id)
        if txn is None:
            raise ApiError(404, f"transaction {txn_id!r} not found")
        store = load_store()
        if cat_id not in category_map(store):
            raise ApiError(400, f"unknown category {cat_id!r}")
        pattern = normalize(txn.description)
        if not pattern:
            raise ApiError(400, "description normalizes to an empty pattern")
        rule = next(
            (
                r
                for r in store["rules"]
                if r.get("field") == "normalized"
                and r.get("mode") == "contains"
                and r.get("pattern") == pattern
            ),
            None,
        )
        if rule is None:
            rules = store["rules"]
            next_order = max(
                (r.get("order", index) for index, r in enumerate(rules)), default=-1
            ) + 1
            rule = {
                "id": f"r_{uuid.uuid4().hex[:8]}",
                "field": "normalized",
                "pattern": pattern,
                "mode": "contains",
                "category": cat_id,
                "enabled": True,
                "order": next_order,
            }
            store["rules"].append(rule)
        else:
            rule["category"] = cat_id
            rule["enabled"] = True
        override_removed = store.get("overrides", {}).pop(txn_id, None) is not None
        save_store(store)
        return jsonify({"rule": rule, "override_removed": override_removed}), 201

    @app.post("/api/transactions/<txn_id>/override")
    def api_transaction_override(txn_id: str):
        body = _json_body()
        cat_id = body.get("category_id")
        statements = load_statements()
        txn = _find_transaction(statements, txn_id)
        if txn is None:
            raise ApiError(404, f"transaction {txn_id!r} not found")
        store = load_store()
        if cat_id is None:
            removed = store.get("overrides", {}).pop(txn_id, None)
            save_store(store)
            return jsonify({"override": None, "removed": removed is not None})
        if cat_id not in category_map(store):
            raise ApiError(400, f"unknown category {cat_id!r}")
        store.setdefault("overrides", {})[txn_id] = cat_id
        save_store(store)
        return jsonify({"override": {txn_id: cat_id}}), 201

    return app


def _find_transaction(statements: list[Statement], txn_id: str) -> Transaction | None:
    for statement in statements:
        for txn in statement.transactions:
            if txn.id == txn_id:
                return txn
    return None


def _json_body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "JSON object body required")
    return body


def _query_date(name: str) -> date | None:
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ApiError(400, f"invalid {name} date {raw!r}, expected YYYY-MM-DD") from None


app = create_app()

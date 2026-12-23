import shutil

import pytest

from spendtool.server import create_app

ANALYSIS_KEYS = {
    "period",
    "totals",
    "reconciliation",
    "recap",
    "uncategorized",
    "timeline",
    "subscriptions",
}


@pytest.fixture
def data_dir(statement_path, tmp_path):
    shutil.copy(statement_path, tmp_path / statement_path.name)
    return tmp_path


@pytest.fixture
def client(data_dir):
    app = create_app(data_dir=data_dir, web_dir=data_dir)
    app.config["TESTING"] = True
    return app.test_client()


def first_transaction_id(client) -> str:
    response = client.get("/api/transactions")
    return response.get_json()["transactions"][-1]["id"]


def test_analysis_contract_and_totals(client):
    response = client.get("/api/analysis")
    assert response.status_code == 200
    data = response.get_json()
    assert set(data) == ANALYSIS_KEYS
    assert data["totals"] == {
        "spend": 1419.33,
        "payments": 1922.59,
        "refunds": 0.0,
        "transaction_count": 77,
    }
    assert data["period"]["months"] == 2
    assert data["period"]["from"].startswith("2026-11")
    assert data["period"]["to"].startswith("2026-12")
    assert len(data["reconciliation"]) == 3
    assert all(check["ok"] for check in data["reconciliation"])
    assert sum(item["count"] for item in data["uncategorized"]) == 77
    assert all(item["total"] == 0.0 for item in data["recap"])
    assert [item["month"] for item in data["timeline"]] == ["2026-11", "2026-12"]


def test_analysis_reparses_every_request(client, monkeypatch):
    import spendtool.server as server

    calls = []
    real = server.parse_statement

    def counting(path):
        calls.append(str(path))
        return real(path)

    monkeypatch.setattr(server, "parse_statement", counting)
    assert client.get("/api/analysis").status_code == 200
    assert client.get("/api/analysis").status_code == 200
    assert len(calls) == 2


def test_analysis_date_filter_and_invalid_date(client):
    response = client.get("/api/analysis?from=2026-12-01")
    data = response.get_json()
    assert data["period"]["from"] == "2026-12-01"
    assert data["period"]["months"] == 1
    assert data["totals"]["spend"] < 1419.33
    assert data["totals"]["transaction_count"] < 77

    bad = client.get("/api/analysis?from=not-a-date")
    assert bad.status_code == 400
    assert "error" in bad.get_json()


def test_transactions_listing(client):
    response = client.get("/api/transactions")
    assert response.status_code == 200
    items = response.get_json()["transactions"]
    assert len(items) == 77
    assert set(items[0]) == {
        "id",
        "date",
        "entered_date",
        "description",
        "description_normalized",
        "location",
        "country",
        "amount",
        "kind",
        "is_payment",
        "category_id",
        "category_name",
        "category_color",
        "is_override",
        "source",
    }
    dates = [item["date"] for item in items]
    assert dates == sorted(dates, reverse=True)
    assert all(item["category_id"] is None for item in items)


def test_transactions_search_and_range(client):
    response = client.get("/api/transactions?q=camden")
    items = response.get_json()["transactions"]
    assert len(items) >= 1
    assert all("camden" in item["description"].lower() for item in items)

    ranged = client.get("/api/transactions?from=2026-12-01&to=2026-12-31")
    ranged_items = ranged.get_json()["transactions"]
    assert 0 < len(ranged_items) < 77
    assert all(item["date"].startswith("2026-12") for item in ranged_items)


def test_transactions_unknown_category(client):
    response = client.get("/api/transactions?category=cat_nope")
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_uncategorized_endpoint(client):
    response = client.get("/api/uncategorized")
    assert response.status_code == 200
    groups = response.get_json()
    assert sum(item["count"] for item in groups) == 77
    assert all("description_normalized" in item for item in groups)


def test_rules_crud(client):
    created = client.post(
        "/api/rules",
        json={"field": "normalized", "pattern": "WAITROSE", "mode": "contains",
              "category": "cat_groceries"},
    )
    assert created.status_code == 201
    rule = created.get_json()
    assert rule["id"].startswith("r_")
    assert rule["enabled"] is True
    assert rule["order"] == 0

    listed = client.get("/api/rules").get_json()["rules"]
    assert [r["id"] for r in listed] == [rule["id"]]

    updated = client.put(f"/api/rules/{rule['id']}", json={"category": "cat_transport"})
    assert updated.status_code == 200
    assert updated.get_json()["category"] == "cat_transport"

    missing = client.put("/api/rules/r_nope", json={"pattern": "X"})
    assert missing.status_code == 404

    deleted = client.delete(f"/api/rules/{rule['id']}")
    assert deleted.status_code == 204
    assert client.get("/api/rules").get_json()["rules"] == []
    assert client.delete("/api/rules/r_nope").status_code == 404


def test_rules_validation_errors(client):
    bad = client.post(
        "/api/rules",
        json={"field": "normalized", "pattern": "X", "mode": "fuzzy",
              "category": "cat_groceries"},
    )
    assert bad.status_code == 400
    assert "mode" in bad.get_json()["error"]

    orphan = client.post(
        "/api/rules",
        json={"field": "normalized", "pattern": "X", "mode": "contains",
              "category": "cat_nope"},
    )
    assert orphan.status_code == 400

    no_body = client.post("/api/rules", json=None)
    assert no_body.status_code == 400

    assert client.get("/api/rules").get_json()["rules"] == []


def test_rules_reorder(client):
    ids = []
    for pattern in ("ALPHA", "BETA"):
        response = client.post(
            "/api/rules",
            json={"field": "normalized", "pattern": pattern, "mode": "contains",
                  "category": "cat_groceries"},
        )
        ids.append(response.get_json()["id"])

    reordered = client.post("/api/rules/reorder", json={"ids": [ids[1], ids[0]]})
    assert reordered.status_code == 200
    listed = [r["id"] for r in reordered.get_json()["rules"]]
    assert listed == [ids[1], ids[0]]

    bad = client.post("/api/rules/reorder", json={"ids": [ids[0]]})
    assert bad.status_code == 400


def test_categories_crud(client):
    seeded = client.get("/api/categories").get_json()["categories"]
    assert len(seeded) == 9

    created = client.post("/api/categories", json={"name": "Kids", "color": "#FF0000"})
    assert created.status_code == 201
    category = created.get_json()
    assert category["id"] == "cat_kids"
    assert category["monthly_budget"] is None

    updated = client.put(
        f"/api/categories/{category['id']}", json={"monthly_budget": 150}
    )
    assert updated.get_json()["monthly_budget"] == 150

    assert client.put("/api/categories/cat_nope", json={"name": "X"}).status_code == 404
    assert client.post("/api/categories", json={}).status_code == 400

    deleted = client.delete(f"/api/categories/{category['id']}")
    assert deleted.status_code == 200
    assert deleted.get_json() == {
        "category_id": "cat_kids",
        "rules_deleted": 0,
        "transactions_uncategorized": 0,
    }
    assert len(client.get("/api/categories").get_json()["categories"]) == 9


def test_category_delete_cascades(client):
    category = client.post("/api/categories", json={"name": "Temp"}).get_json()
    client.post(
        "/api/rules",
        json={"field": "normalized", "pattern": "TEMPMERCH", "mode": "contains",
              "category": category["id"]},
    )
    txn_id = first_transaction_id(client)
    client.post(
        f"/api/transactions/{txn_id}/override", json={"category_id": category["id"]}
    )

    response = client.delete(f"/api/categories/{category['id']}")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["rules_deleted"] == 1
    assert payload["transactions_uncategorized"] == 1
    assert client.get("/api/rules").get_json()["rules"] == []
    assert client.delete(f"/api/categories/{category['id']}").status_code == 404


def test_transaction_category_creates_rule(client):
    txn = client.get("/api/transactions?q=CAMDEN").get_json()["transactions"][0]
    response = client.post(
        f"/api/transactions/{txn['id']}/category", json={"category_id": "cat_groceries"}
    )
    assert response.status_code == 201
    rule = response.get_json()["rule"]
    assert rule["pattern"] == txn["description_normalized"]
    assert rule["mode"] == "contains"
    assert response.get_json()["override_removed"] is False

    rules = client.get("/api/rules").get_json()["rules"]
    assert len(rules) == 1

    recap = {
        item["category_id"]: item
        for item in client.get("/api/analysis").get_json()["recap"]
    }
    assert recap["cat_groceries"]["count"] >= 1
    assert recap["cat_groceries"]["total"] > 0

    again = client.post(
        f"/api/transactions/{txn['id']}/category", json={"category_id": "cat_transport"}
    )
    assert again.status_code == 201
    assert again.get_json()["rule"]["id"] == rule["id"]
    assert len(client.get("/api/rules").get_json()["rules"]) == 1
    assert again.get_json()["rule"]["category"] == "cat_transport"


def test_transaction_category_errors(client):
    assert (
        client.post("/api/transactions/t_nope/category",
                    json={"category_id": "cat_groceries"}).status_code == 404
    )
    txn_id = first_transaction_id(client)
    assert (
        client.post(f"/api/transactions/{txn_id}/category",
                    json={"category_id": "cat_nope"}).status_code == 400
    )
    assert (
        client.post(f"/api/transactions/{txn_id}/category", json=None).status_code == 400
    )


def test_transaction_override_lifecycle(client):
    txn = client.get("/api/transactions?q=CAMDEN").get_json()["transactions"][0]
    assert txn["category_id"] is None

    created = client.post(
        f"/api/transactions/{txn['id']}/override", json={"category_id": "cat_transport"}
    )
    assert created.status_code == 201

    items = client.get("/api/transactions?q=CAMDEN").get_json()["transactions"]
    match = next(item for item in items if item["id"] == txn["id"])
    assert match["category_id"] == "cat_transport"
    assert match["is_override"] is True

    recap = {
        item["category_id"]: item
        for item in client.get("/api/analysis").get_json()["recap"]
    }
    assert recap["cat_transport"]["total"] >= txn["amount"]

    assert (
        client.post(f"/api/transactions/{txn['id']}/override",
                    json={"category_id": "cat_nope"}).status_code == 400
    )
    cleared = client.post(
        f"/api/transactions/{txn['id']}/override", json={"category_id": None}
    )
    assert cleared.status_code == 200
    assert cleared.get_json() == {"override": None, "removed": True}

    items = client.get("/api/transactions?q=CAMDEN").get_json()["transactions"]
    match = next(item for item in items if item["id"] == txn["id"])
    assert match["category_id"] is None
    assert match["is_override"] is False

    assert (
        client.post("/api/transactions/t_nope/override",
                    json={"category_id": "cat_groceries"}).status_code == 404
    )


def test_override_beats_rule_in_analysis(client):
    txn = client.get("/api/transactions?q=CAMDEN").get_json()["transactions"][0]
    client.post(
        f"/api/transactions/{txn['id']}/category", json={"category_id": "cat_groceries"}
    )
    before = {
        item["category_id"]: item
        for item in client.get("/api/analysis").get_json()["recap"]
    }
    assert before["cat_groceries"]["total"] >= txn["amount"]

    client.post(
        f"/api/transactions/{txn['id']}/override", json={"category_id": "cat_transport"}
    )
    after = {
        item["category_id"]: item
        for item in client.get("/api/analysis").get_json()["recap"]
    }
    assert after["cat_groceries"]["total"] < before["cat_groceries"]["total"]
    assert after["cat_transport"]["total"] >= txn["amount"]

    removed = client.post(
        f"/api/transactions/{txn['id']}/category", json={"category_id": "cat_groceries"}
    )
    assert removed.get_json()["override_removed"] is True
    final = {
        item["category_id"]: item
        for item in client.get("/api/analysis").get_json()["recap"]
    }
    assert final["cat_groceries"]["total"] == before["cat_groceries"]["total"]


def test_index_and_static_files(data_dir, tmp_path):
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    (web_dir / "app.js").write_text("console.log(1)", encoding="utf-8")
    app = create_app(data_dir=data_dir, web_dir=web_dir)
    app.config["TESTING"] = True
    client = app.test_client()

    assert client.get("/").status_code == 200
    assert b"ok" in client.get("/").data
    assert client.get("/app.js").status_code == 200
    assert client.get("/missing.js").status_code == 404
    assert client.get("/api/analysis").status_code == 200


def test_index_missing_ui(data_dir):
    app = create_app(data_dir=data_dir, web_dir=data_dir / "no_web")
    app.config["TESTING"] = True
    response = app.test_client().get("/")
    assert response.status_code == 404
    assert "UI not built yet" in response.get_json()["error"]

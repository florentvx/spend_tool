# PLAN — spend_tool

## 1. Problem & user workflow

Bank statement PDFs are unreadable as data: you can't total them by category or
see how spending evolves. `spend_tool` turns them into an interactive analysis
while keeping **you** in charge of the categorisation — no opaque algorithm,
just a rule list you can read and edit.

The loop:

1. **Import** — drop statement PDFs into `data/` (or drag-and-drop in the
   Statements tab). They are parsed on the fly.
2. **Review** — any description with no matching rule lands in the **Review**
   tab, grouped as distinct descriptions with counts and totals.
3. **Categorise** — pick a category for a description → a rule is written to
   `data/rules.json` → analysis recomputes immediately.
4. **Analyse** — Dashboard shows spend by category (recap) and its evolution
   over time; the Rules tab lets you inspect, reorder and dry-run every rule.
5. **Repeat** — next month's statement triggers step 2 again for the new
   descriptions only.

## 2. Architecture & the "no cache" guarantee

```
data/*.pdf ──┐
             ├─► parse (pdfplumber) ─► transactions ─┐
data/rules.json ─────────────────────────────────────┴─► compute_analysis() ─► JSON ─► UI
```

`compute_analysis(transactions, rules, date_from=None, date_to=None,
statements=())` is a pure function. Every
`GET /api/analysis` re-parses the PDFs and re-applies the rules from scratch.
No analysis output is ever written to disk or memory. Only two sources of
truth exist: `data/*.pdf` and `data/rules.json`.

Changing a rule, deleting a statement, or editing a budget therefore always
re-runs the full pipeline — there is nothing stale to invalidate.

## 3. Parsing (validated against the real statement)

`pdfplumber` groups words by exact `top` coordinate, then assigns columns by `x0`:

| column | x0 range |
|---|---|
| card ending | 0–80 |
| date of transaction | 80–180 |
| date entered | 180–250 |
| description | 250–358 |
| location | 358–424 |
| country | 424–470 |
| amount | 470+ |

- A row is a transaction only if the card-ending column contains the card
  number. This automatically skips the header row, `BALANCE FROM PREVIOUS
  STATEMENT` and `New balance`.
- Trailing `CR` on an amount → credit (`PAYMENT RECEIVED - THANK YOU 1,922.59 CR`).
- Year inferred from the statement date on page 1 (`13 December 2026`) —
  month > statement month ⇒ previous year.
- Stable transaction id = hash of `filename + page + row_top + description + amount`,
  so per-transaction choices survive re-parsing.
- Statement metadata (previous balance, payments received, new transactions,
  new balance, statement date) is parsed from page 1 for reconciliation.
- Known limitation: descriptions are truncated by the PDF itself
  (`SQ *PERKY BLENDERS COF`), so rules support `contains`/regex, not just equality.
- The seed statement's page 2 embeds 3 inline images; pdfminer's stock
  `get_inline_data` reads them byte-by-byte (7.5s per full parse).
  `parsing.py` patches it with a `bytes.find`-based reader that falls back to
  the original if the terminator is not in the current content stream →
  ~0.9s per full parse. This is a speed fix, not a cache: every request still
  reparses from scratch.

Expected parse of the seed statement: **77 rows, 76 debits summing to 1419.33,
one credit of 1922.59, balance row excluded.**

## 4. Rule database — `data/rules.json`

```json
{
  "categories": [{"id":"cat_x","name":"Groceries","color":"#4CAF50","order":1,"monthly_budget":300}],
  "rules":      [{"id":"r_1","field":"normalized","pattern":"WAITROSE","mode":"contains",
                  "category":"cat_x","enabled":true,"order":0}],
  "overrides":  {"<txn_id>":"cat_x"}
}
```

- **Match modes:** `equals` / `prefix` / `contains` / `regex`, applied to
  either the `raw` or the `normalized` description.
- **Normalization:** uppercase, collapse whitespace, strip trailing store-number
  tokens (`MCDONALDS 42` → `MCDONALDS`, `LIME*2 RIDES` → `LIME RIDES`).
- **Precedence:** per-transaction `overrides` first, then the first matching
  *enabled* rule top-to-bottom, else uncategorized. Rules are drag-reorderable.
- **`overrides`** are one-off pins for a single transaction (e.g. a refund that
  must not follow its merchant's rule). Created via "categorize this one only"
  on the Transactions tab. Everything else is a rule, so the rule list stays the
  readable source of truth.
- **Category deletion cascades:** its rules are deleted with it and affected
  transactions fall back to uncategorized; the UI confirms with "N rules and
  M transactions will become uncategorized". Budgets are deleted with the
  category.
- **Seeding:** first run creates `data/rules.json` with a starter category set
  (Groceries, Eating out, Transport, Shopping, Bills & subscriptions, Health,
  Travel, Payments, Other) — all editable, no starter *rules*.
- **New statement flow:** the **Review** tab badge shows the number of
  uncategorized distinct descriptions and opens automatically; picking a
  category creates a rule and recomputes.

## 5. Analysis output (recomputed per request)

- **Recap table:** category · total · count · share% · avg · budget vs actual.
- **Evolution:** stacked bar of spend per month per category + cumulative line
  (Chart.js, vendored in `web/vendor/`, no CDN).
- **Uncategorized:** distinct normalized descriptions with counts and totals.
- **Subscriptions:** ≥3 occurrences across ≥3 distinct months with amount
  within ±10%.
- **Reconciliation:** parsed debits vs printed *New transactions* (1419.33),
  credits vs *Payments received* (1922.59), and
  `previous − payments + new = new balance`. Divergence → red banner.
- **Sign convention:** spend = debits only; payments/credits are reported
  separately in `totals.payments` so they never pollute category totals.
  Refunds (credits that are not payments) go to `totals.refunds`; the
  `debits_vs_new_transactions` reconciliation compares debits *net of refunds*
  against the printed *New transactions* figure.

### Bucketing decisions

- Transactions are bucketed by **transaction date** (the "date of transaction"
  column), never "date entered".
- Buckets are **calendar months** (`YYYY-MM`), not statement periods.
- Budgets are `monthly_budget` per calendar month. When the selected range
  spans N calendar months, the recap compares total against
  `monthly_budget × N`.

### API contract — `GET /api/analysis` response

```json
{
  "period": {"from": "2026-11-01", "to": "2026-12-31", "months": 2},
  "totals": {"spend": 1419.33, "payments": 1922.59, "refunds": 0, "transaction_count": 77},
  "reconciliation": [
    {"check": "debits_vs_new_transactions", "expected": 1419.33, "actual": 1419.33, "ok": true},
    {"check": "credits_vs_payments_received", "expected": 1922.59, "actual": 1922.59, "ok": true},
    {"check": "balance_identity", "expected": 793.82, "actual": 793.82, "ok": true}
  ],
  "recap": [
    {"category_id": "cat_food", "name": "Eating out", "color": "#e57373",
     "total": 312.40, "count": 18, "share": 0.22, "avg": 17.36,
     "budget": 600, "budget_delta": -287.60}
  ],
  "uncategorized": [
    {"description_raw": "SQ *PERKY BLENDERS COF", "description_normalized": "SQ PERKY BLENDERS COF",
     "count": 3, "total": 18.90, "total_spend": 18.90}
  ],
  "timeline": [
    {"month": "2026-11", "total": 640.10, "by_category": {"cat_food": 180.20}}
  ],
  "subscriptions": [
    {"merchant": "GIFFGAFF", "count": 3, "months": 3, "avg_amount": 11.95, "category_id": "cat_bills"}
  ]
}
```

This shape is the UI↔API contract: P3 implements it, P4 consumes it, and
`test_api.py` pins it.

## 6. API (Flask, localhost, no auth)

| route | purpose |
|---|---|
| `GET /` | serves `web/` |
| `GET /api/analysis?from&to` | full recompute → the contract above |
| `GET /api/transactions?category&from&to&q` | filtered, categorized list |
| `GET /api/uncategorized` | review queue (distinct descriptions) |
| `POST/PUT/DELETE /api/rules[/<id>]`, `POST /api/rules/reorder` | rule CRUD |
| `POST/PUT/DELETE /api/categories` | category CRUD (budgets live here) |
| `POST /api/transactions/<id>/category` | link description → category; creates a rule |
| `POST /api/transactions/<id>/override` | "categorize this one only" |
| `POST /api/statements` | multipart upload → saved into `data/`, parsed, status returned |
| `DELETE /api/statements/<filename>` | remove a statement from `data/` |
| `GET /api/statements` | files + parse status + reconciliation |
| `GET /api/export.csv?type=transactions\|recap` | CSV export |

## 7. UI tabs

1. **Dashboard** — recap table + monthly evolution + subscription flags + reconciliation banner
2. **Transactions** — filterable table (date range, category, uncategorized, search); click a row to re-categorize, or pin one transaction only
3. **Review** — uncategorized queue (onboarding flow)
4. **Rules** — CRUD, reorder, live dry-run match counts, overlap warnings, normalization preview
5. **Statements** — files, parse status, reconciliation, drag-and-drop upload

## 8. Project structure

```
spend_tool/
├── .gitignore  .gitattributes  README.md  PLAN.md  requirements.txt
├── run.py                      # python run.py → Flask on 127.0.0.1:5000
├── spendtool/
│   ├── __main__.py             # python -m spendtool inspect data/
│   ├── parsing.py              # pdfplumber → Transaction (+ statement metadata)
│   ├── normalize.py            # merchant normalization
│   ├── rules.py                # load/save rules.json, matching engine
│   ├── analysis.py             # pure compute_analysis()
│   ├── export.py               # CSV
│   └── server.py               # Flask routes
├── web/
│   ├── index.html  app.js  styles.css
│   └── vendor/chart.umd.min.js # vendored, no CDN dependency
├── tests/  test_parsing.py  test_rules.py  test_analysis.py  test_api.py
└── data/                       # gitignored: *.pdf, rules.json
```

## 9. Phases (commit per phase)

| # | status | deliverable | verification |
|---|---|---|---|
| P0 | ✅ done | git, `.gitignore`, scaffolding, README | `git status` clean, `data/` ignored |
| P1 | ✅ done | parser + `python -m spendtool inspect data/` | pytest: 77 rows, 76 debits = 1419.33, credit 1922.59, balance row excluded |
| P2 | ✅ done | rules store + normalization + `compute_analysis` | pytest: fixture rules → expected totals; first-match-wins; override precedence; budget math |
| P3 | ✅ done | Flask API implementing the §5 contract | pytest via Flask test client; every `GET /api/analysis` reparses |
| P4 | | UI core: Dashboard, Transactions, Review, Rules + vendor Chart.js | manual pass on the real statement |
| P5 | | extras: CSV, budgets, subscriptions, dry-run, reconciliation, upload | pytest + manual |
| P6 | | polish, README usage docs | full `pytest` + clean `git log` |

## 10. Open flags

1. Rules live in gitignored `data/rules.json` (private) with JSON/CSV export for
   backup. Can be moved into git if preferred.
2. Re-parsing on every request is the honest reading of "no cache". Sub-second
   for a handful of statements. If dozens accumulate, an mtime-keyed *parse*
   memo (never an analysis memo) would be added only after asking.

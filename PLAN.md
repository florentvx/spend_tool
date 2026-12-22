# PLAN — spend_tool

## 0. Setup

```
git init
.gitignore  → data/, __pycache__/, .venv/, .pytest_cache/, *.pyc
README.md, PLAN.md, requirements.txt
```

`data/` (real statements + `rules.json`) stays out of git permanently.

## 1. Architecture & the "no cache" guarantee

```
data/*.pdf ──┐
             ├─► parse (pdfplumber) ─► transactions ─┐
data/rules.json ─────────────────────────────────────┴─► compute_analysis() ─► JSON ─► UI
```

`compute_analysis(transactions, rules)` is a pure function. Every
`GET /api/analysis` re-parses the PDFs and re-applies the rules from scratch.
No analysis output is ever written to disk or memory. Only two sources of
truth exist: `data/*.pdf` and `data/rules.json`.

## 2. Parsing (validated against the real statement)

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

- Skips the header row, `BALANCE FROM PREVIOUS STATEMENT`, and `New balance`.
- Trailing `CR` on an amount → credit (`PAYMENT RECEIVED - THANK YOU 1,922.59 CR`).
- Year inferred from the statement date on page 1 (`13 December 2026`) —
  month > statement month ⇒ previous year.
- Stable transaction id = hash of `filename + page + row_top + description + amount`.
- Known limitation: descriptions are truncated by the PDF itself
  (`SQ *PERKY BLENDERS COF`), so rules support `contains`/regex, not just equality.

Expected parse of the seed statement: **77 rows, 76 debits summing to 1419.33,
one credit of 1922.59, balance row excluded.**

## 3. Rule database — `data/rules.json`

```json
{
  "categories": [{"id":"cat_x","name":"Groceries","color":"#4CAF50","order":1,"monthly_budget":300}],
  "rules":      [{"id":"r_1","field":"normalized","pattern":"WAITROSE","mode":"contains",
                  "category":"cat_x","enabled":true,"order":0}],
  "overrides":  {"<txn_id>":"cat_x"}
}
```

- Match modes: `equals` / `prefix` / `contains` / `regex`, on `raw` or `normalized` description.
- Normalization: uppercase, collapse whitespace, strip trailing store-number
  tokens (`MCDONALDS 42` → `MCDONALDS`, `LIME*2 RIDES` → `LIME RIDES`).
- Rules evaluated top-to-bottom, first match wins; drag to reorder.
- New statement flow: the **Review** tab badge shows uncategorized distinct
  descriptions and opens automatically; picking a category creates a rule.

## 4. Analysis output (recomputed per request)

- Recap table: category · total · count · share% · avg · budget vs actual.
- Evolution: stacked bar per month per category + cumulative line (Chart.js, vendored).
- Uncategorized: distinct normalized descriptions with counts and totals.
- Subscriptions: ≥3 occurrences across ≥3 distinct months with amount within ±10%.
- Reconciliation: parsed debits vs printed *New transactions* (1419.33),
  credits vs *Payments received* (1922.59), `previous − payments + new = new balance`.
- Spend = debits only; payments/credits reported separately.

## 5. API (Flask, localhost, no auth)

| route | purpose |
|---|---|
| `GET /` | serves `web/` |
| `GET /api/analysis?from&to` | full recompute → recap + timeline + warnings |
| `GET /api/transactions` | filtered, categorized list |
| `GET /api/uncategorized` | review queue |
| `POST/PUT/DELETE /api/rules[/<id>]`, `POST /api/rules/reorder` | rule CRUD |
| `POST/PUT/DELETE /api/categories` | category CRUD (budgets live here) |
| `POST /api/transactions/<id>/category` | link description → category; creates a rule |
| `GET /api/export.csv?type=transactions\|recap` | CSV export |
| `GET /api/statements` | files + parse status + reconciliation |

## 6. UI tabs

1. **Dashboard** — recap table + monthly evolution + subscription flags + reconciliation banner
2. **Transactions** — filterable table; click a row to re-categorize
3. **Review** — uncategorized queue (onboarding flow)
4. **Rules** — CRUD, reorder, live dry-run match counts, overlap warnings, normalization preview
5. **Statements** — files, parse status, reconciliation, drag-and-drop upload

## 7. Project structure

```
spend_tool/
├── .gitignore  README.md  PLAN.md  requirements.txt
├── run.py
├── spendtool/
│   ├── parsing.py      # pdfplumber → Transaction (+ statement metadata)
│   ├── normalize.py    # merchant normalization
│   ├── rules.py        # load/save rules.json, matching engine
│   ├── analysis.py     # pure compute_analysis()
│   ├── export.py       # CSV
│   └── server.py       # Flask routes
├── web/  index.html  app.js  styles.css  vendor/chart.umd.min.js
├── tests/  test_parsing.py  test_rules.py  test_analysis.py  test_api.py
└── data/   (gitignored: *.pdf, rules.json)
```

## 8. Phases (commit per phase)

| # | deliverable | verification |
|---|---|---|
| P0 | git, `.gitignore`, scaffolding, README | `git status` clean, `data/` ignored |
| P1 | parser + `python -m spendtool inspect data/` | pytest: 77 rows, 76 debits = 1419.33, credit 1922.59, balance row excluded |
| P2 | rules store + normalization + `compute_analysis` | pytest: fixture rules → expected totals; first-match-wins; budget math |
| P3 | Flask API | pytest via Flask test client; every `GET /api/analysis` reparses |
| P4 | UI core: Dashboard, Transactions, Review, Rules | manual pass on the real statement |
| P5 | extras: CSV, budgets, subscriptions, dry-run, reconciliation | pytest + manual |
| P6 | polish, README usage docs | full `pytest` + clean `git log` |

## 9. Open flags

1. Rules live in gitignored `data/rules.json` (private) with JSON/CSV export for
   backup. Can be moved into git if preferred.
2. Re-parsing on every request is the honest reading of "no cache". Sub-second
   for a handful of statements. If dozens accumulate, an mtime-keyed *parse*
   memo (never an analysis memo) would be added only after asking.

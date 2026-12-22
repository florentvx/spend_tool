# spend_tool

A local webapp that parses Lloyds credit-card statement PDFs, categorises every
transaction with a user-owned rule database, and reports spending by category
and over time.

## Principle

There is no cached analysis. Every page load re-reads the statement PDFs in
`data/` and re-applies the rules in `data/rules.json`, then recomputes the
result from scratch. The only sources of truth are:

- `data/*.pdf` — your statements
- `data/rules.json` — your categories, rules and budgets

`data/` is gitignored.

## Layout

```
run.py            entry point
spendtool/        parsing, rules, analysis, HTTP API
web/              HTML/JS/CSS frontend (no build step)
tests/            pytest suite
data/             statements + rule database (gitignored)
```

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r requirements.txt
python run.py                 # http://127.0.0.1:5000
```

## Tests

```bash
pytest
```

## CLI

Parse statements straight from the terminal and check the parse against the
figures printed on the statement itself:

```bash
python -m spendtool inspect data/               # summary + reconciliation
python -m spendtool inspect data/ --transactions  # every row
```

Exits non-zero if any reconciliation check mismatches.

## Status

See [PLAN.md](PLAN.md) for the full design and the phase checklist.

- [x] P0 — repo scaffolding, git, gitignore
- [x] P1 — statement parser
- [ ] P2 — rule database + analysis engine
- [ ] P3 — HTTP API
- [ ] P4 — UI core
- [ ] P5 — extras (CSV, budgets, subscriptions, dry-run, reconciliation)
- [ ] P6 — polish + docs

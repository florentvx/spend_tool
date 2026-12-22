from datetime import date

import pytest

from spendtool.parsing import (
    ParseError,
    infer_year,
    parse_amount,
    parse_date_token,
    parse_statement,
)


def test_statement_date(statement):
    assert statement.statement_date == date(2026, 12, 13)


def test_row_counts(statement):
    assert len(statement.transactions) == 77
    assert len(statement.debits) == 76
    assert len(statement.credits) == 1


def test_debit_total(statement):
    assert statement.debit_total == 1419.33


def test_credit_total(statement):
    assert statement.payment_total == 1922.59


def test_balance_row_excluded(statement):
    assert not any(t.description.startswith("BALANCE FROM") for t in statement.transactions)
    assert not any(t.description.startswith("New balance") for t in statement.transactions)


def test_header_row_excluded(statement):
    assert not any("Description" in t.description for t in statement.transactions)


def test_only_one_credit_is_the_payment(statement):
    credits = statement.credits
    assert len(credits) == 1
    assert credits[0].is_payment
    assert "PAYMENT RECEIVED" in credits[0].description
    assert statement.refunds == ()


def test_reconciliation_all_ok(statement):
    checks = statement.reconciliation()
    assert [c["check"] for c in checks] == [
        "debits_vs_new_transactions",
        "credits_vs_payments_received",
        "balance_identity",
    ]
    assert all(c["ok"] for c in checks)


def test_summary_figures(statement):
    assert statement.previous_balance == 1297.08
    assert statement.payments_received == 1922.59
    assert statement.new_transactions == 1419.33
    assert statement.new_balance == 793.82


def test_dates_are_inferred_with_year(statement):
    years = {t.txn_date.year for t in statement.transactions}
    assert years == {2026}
    months = {t.txn_date.month for t in statement.transactions}
    assert months == {11, 12}
    for txn in statement.transactions:
        assert txn.txn_date <= statement.statement_date
        assert txn.entered_date >= txn.txn_date


def test_ids_are_stable(statement, statement_path):
    again = parse_statement(statement_path)
    assert [t.id for t in again.transactions] == [t.id for t in statement.transactions]
    assert len({t.id for t in statement.transactions}) == len(statement.transactions)


def test_descriptions_and_amounts(statement):
    descriptions = [t.description for t in statement.transactions]
    assert "CAMDEN COUNCIL" in descriptions
    assert any("PAYMENT RECEIVED" in d for d in descriptions)
    for txn in statement.transactions:
        assert txn.amount > 0
        assert txn.kind in {"debit", "credit"}


def test_parse_amount_variants():
    assert parse_amount("1,922.59CR") == (1922.59, True)
    assert parse_amount("1,922.59 CR") == (1922.59, True)
    assert parse_amount("\ufffd1,419.33") == (1419.33, False)
    assert parse_amount("793.82") == (793.82, False)


def test_parse_amount_rejects_garbage():
    with pytest.raises(ParseError):
        parse_amount("not an amount")


def test_infer_year():
    statement_date = date(2026, 12, 13)
    assert infer_year(11, statement_date) == 2026
    assert infer_year(12, statement_date) == 2026
    assert infer_year(1, date(2027, 1, 5)) == 2027
    assert infer_year(12, date(2027, 1, 5)) == 2026


def test_parse_date_token():
    statement_date = date(2026, 12, 13)
    assert parse_date_token("11", "NOVEMBER", statement_date) == date(2026, 11, 11)
    assert parse_date_token("01", "DECEMBER", statement_date) == date(2026, 12, 1)
    with pytest.raises(ParseError):
        parse_date_token("11", "FESTIVUS", statement_date)


def test_missing_file_raises(tmp_path):
    with pytest.raises(Exception):
        parse_statement(tmp_path / "nope.pdf")

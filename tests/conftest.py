from pathlib import Path

import pytest

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATEMENT = DATA_DIR / "Statement_8106_Dec-26.pdf"


@pytest.fixture(scope="session")
def statement_path() -> Path:
    if not STATEMENT.exists():
        pytest.skip("data/Statement_8106_Dec-26.pdf not present (gitignored)")
    return STATEMENT


@pytest.fixture(scope="session")
def statement(statement_path):
    from spendtool.parsing import parse_statement

    return parse_statement(statement_path)

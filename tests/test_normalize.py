from spendtool.normalize import normalize


def test_uppercases_and_collapses_whitespace():
    assert normalize("  FOO   bar  ") == "FOO BAR"


def test_strips_trailing_store_number():
    assert normalize("MCDONALDS 42") == "MCDONALDS"
    assert normalize("STORE 12 3") == "STORE"
    assert normalize("SHOP #7") == "SHOP"


def test_strips_star_store_tokens():
    assert normalize("LIME*2 RIDES") == "LIME RIDES"
    assert normalize("SQ *PERKY BLENDERS COF") == "SQ PERKY BLENDERS COF"


def test_keeps_meaningful_punctuation():
    assert normalize("AMAZON.CO.UK") == "AMAZON.CO.UK"
    assert normalize("TESCO 4292 HIGH ST") == "TESCO 4292 HIGH ST"

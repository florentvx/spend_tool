from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from hashlib import sha1
from pathlib import Path

import pdfplumber
from pdfminer.pdfinterp import PDFContentParser

_ORIGINAL_GET_INLINE_DATA = PDFContentParser.get_inline_data


def _fast_get_inline_data(self, pos: int, target: bytes = b"EI") -> tuple[int, bytes]:
    self.seek(pos)
    raw = self.fp.read()
    idx = 0
    while True:
        idx = raw.find(target, idx)
        if idx < 0:
            self.seek(pos)
            return _ORIGINAL_GET_INLINE_DATA(self, pos, target)
        end = idx + len(target)
        if end < len(raw) and raw[end : end + 1].isspace():
            break
        idx += 1
    data = re.sub(rb"(\x0d\x0a|[\x0d\x0a])$", b"", raw[:idx])
    self.buf = raw[end + 1 :]
    self.bufpos = pos + end + 1
    self.charpos = 0
    return (pos, data)


PDFContentParser.get_inline_data = _fast_get_inline_data

CARD_ENDING = (0, 80)
TXN_DATE = (80, 180)
ENTERED_DATE = (180, 250)
DESCRIPTION = (250, 358)
LOCATION = (358, 424)
COUNTRY = (424, 470)
AMOUNT = (470, 10_000)

MONTHS = {
    name.upper(): index
    for index, name in enumerate(
        [
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ],
        start=1,
    )
}

CARD_RE = re.compile(r"^\d{4}$")
AMOUNT_RE = re.compile(r"^-?[\d,]+\.\d{2}$")
PAYMENT_MARKER = "PAYMENT RECEIVED"

LABELS = {
    "previous_balance": ("Previous", "balance"),
    "payments_received": ("Payments", "received"),
    "new_transactions": ("New", "transactions,", "fees", "and", "charges"),
    "new_balance": ("Your", "new", "balance"),
}


class ParseError(RuntimeError):
    pass


@dataclass(frozen=True)
class Transaction:
    id: str
    source: str
    page: int
    txn_date: date
    entered_date: date
    description: str
    location: str
    country: str
    amount: float
    kind: str

    @property
    def is_payment(self) -> bool:
        return self.kind == "credit" and PAYMENT_MARKER in self.description.upper()


@dataclass(frozen=True)
class Statement:
    source: str
    statement_date: date
    previous_balance: float
    payments_received: float
    new_transactions: float
    new_balance: float
    transactions: tuple[Transaction, ...]

    @property
    def debits(self) -> tuple[Transaction, ...]:
        return tuple(t for t in self.transactions if t.kind == "debit")

    @property
    def credits(self) -> tuple[Transaction, ...]:
        return tuple(t for t in self.transactions if t.kind == "credit")

    @property
    def payments(self) -> tuple[Transaction, ...]:
        return tuple(t for t in self.transactions if t.is_payment)

    @property
    def refunds(self) -> tuple[Transaction, ...]:
        return tuple(t for t in self.transactions if t.kind == "credit" and not t.is_payment)

    @property
    def debit_total(self) -> float:
        return round(sum(t.amount for t in self.debits), 2)

    @property
    def payment_total(self) -> float:
        return round(sum(t.amount for t in self.payments), 2)

    @property
    def refund_total(self) -> float:
        return round(sum(t.amount for t in self.refunds), 2)

    def reconciliation(self) -> list[dict]:
        expected_debits = self.new_transactions
        expected_payments = self.payments_received
        expected_balance = round(
            self.previous_balance - self.payments_received + self.new_transactions, 2
        )
        actual_net_new = round(self.debit_total - self.refund_total, 2)
        return [
            _check("debits_vs_new_transactions", expected_debits, actual_net_new),
            _check("credits_vs_payments_received", expected_payments, self.payment_total),
            _check("balance_identity", expected_balance, self.new_balance),
        ]


def _check(name: str, expected: float, actual: float) -> dict:
    return {
        "check": name,
        "expected": round(expected, 2),
        "actual": round(actual, 2),
        "ok": abs(round(expected, 2) - round(actual, 2)) < 0.005,
    }


def _clean_amount(raw: str) -> tuple[str, bool]:
    credit = bool(re.search(r"(?i)CR", raw))
    numeric = re.sub(r"(?i)CR", "", raw)
    for char in (",", "£", "\xa0", "\ufffd"):
        numeric = numeric.replace(char, "")
    return numeric.strip(), credit


def parse_amount(raw: str) -> tuple[float, bool]:
    numeric, credit = _clean_amount(raw)
    if not AMOUNT_RE.match(numeric):
        raise ParseError(f"cannot parse amount from {raw!r}")
    return abs(float(numeric)), credit


def infer_year(month: int, statement_date: date) -> int:
    return statement_date.year - 1 if month > statement_date.month else statement_date.year


def parse_date_token(day_text: str, month_text: str, statement_date: date) -> date:
    day = int(day_text)
    month = MONTHS.get(month_text.upper())
    if month is None:
        raise ParseError(f"unknown month {month_text!r}")
    return date(infer_year(month, statement_date), month, day)


def _rows(page) -> list[list[dict]]:
    grouped: dict[float, list[dict]] = {}
    for word in page.extract_words():
        grouped.setdefault(round(word["top"], 1), []).append(word)
    return [sorted(grouped[key], key=lambda w: w["x0"]) for key in sorted(grouped)]


def _slice(words: list[dict], bounds: tuple[int, int]) -> str:
    low, high = bounds
    return " ".join(w["text"] for w in words if low <= w["x0"] < high)


def _card_ending(words: list[dict]) -> str | None:
    for word in words:
        if word["x0"] < CARD_ENDING[1] and CARD_RE.match(word["text"]):
            return word["text"]
    return None


def _find_label(words: list[dict], label: tuple[str, ...]) -> dict | None:
    for index, word in enumerate(words):
        window = tuple(w["text"] for w in words[index : index + len(label)])
        if window == label:
            return word
    return None


def _summary_value(words: list[dict], label: tuple[str, ...]) -> float:
    anchor = _find_label(words, label)
    if anchor is None:
        raise ParseError(f"summary label {label!r} not found")
    candidates = [
        w
        for w in words
        if w["x0"] >= anchor["x1"]
        and abs(w["top"] - anchor["top"]) <= 8
        and AMOUNT_RE.match(_clean_amount(w["text"])[0])
    ]
    if not candidates:
        raise ParseError(f"no amount found for {label!r}")
    value = min(candidates, key=lambda w: (abs(w["top"] - anchor["top"]), w["x0"]))
    amount, _ = parse_amount(value["text"])
    return amount


def _summary_page(pdf) -> tuple[int, date, dict]:
    for index, page in enumerate(pdf.pages):
        rows = _rows(page)
        anchor = None
        for words in rows:
            if _find_label(words, ("Your", "credit", "card", "statement")) is not None:
                anchor = words[0]
                break
        if anchor is None:
            continue
        statement_date = _statement_date(page, anchor)
        page_words = [word for words in rows for word in words]
        values = {key: _summary_value(page_words, label) for key, label in LABELS.items()}
        return index, statement_date, values
    raise ParseError("statement summary page not found")


def _statement_date(page, anchor: dict) -> date:
    for words in _rows(page):
        if words[0]["top"] <= anchor["top"]:
            continue
        texts = [w["text"] for w in words]
        if len(texts) < 3:
            continue
        if words[0]["x0"] > 150:
            continue
        if not texts[0].isdigit():
            continue
        month = MONTHS.get(texts[1].upper())
        if month is None:
            continue
        if not re.match(r"^\d{4}$", texts[2]):
            continue
        return date(int(texts[2]), month, int(texts[0]))
    raise ParseError("statement date not found")


def _table_pages(pdf) -> list[int]:
    pages = []
    for index, page in enumerate(pdf.pages):
        for words in _rows(page):
            texts = {w["text"] for w in words}
            if {"Description", "Amount"} <= texts:
                pages.append(index)
                break
    return pages


def _transaction(words: list[dict], source: str, page_number: int, statement_date: date) -> Transaction | None:
    card = _card_ending(words)
    if card is None:
        return None
    amount_raw = _slice(words, AMOUNT)
    if not amount_raw:
        return None
    amount, credit = parse_amount(amount_raw)

    txn_date_text = _slice(words, TXN_DATE).split()
    entered_text = _slice(words, ENTERED_DATE).split()
    if len(txn_date_text) < 2 or len(entered_text) < 2:
        raise ParseError(f"unparsable dates on row: {amount_raw!r}")
    txn_date = parse_date_token(txn_date_text[0], txn_date_text[1], statement_date)
    entered_date = parse_date_token(entered_text[0], entered_text[1], statement_date)

    description = _slice(words, DESCRIPTION)
    top = round(words[0]["top"], 1)
    fingerprint = f"{source}|{page_number}|{top:.1f}|{description}|{amount_raw}"
    return Transaction(
        id=sha1(fingerprint.encode()).hexdigest()[:16],
        source=source,
        page=page_number,
        txn_date=txn_date,
        entered_date=entered_date,
        description=description,
        location=_slice(words, LOCATION),
        country=_slice(words, COUNTRY),
        amount=amount,
        kind="credit" if credit else "debit",
    )


def parse_statement(path: str | Path) -> Statement:
    path = Path(path)
    with pdfplumber.open(path) as pdf:
        _, statement_date, summary = _summary_page(pdf)
        transactions: list[Transaction] = []
        for page_number in _table_pages(pdf):
            for words in _rows(pdf.pages[page_number]):
                txn = _transaction(words, path.name, page_number + 1, statement_date)
                if txn is not None:
                    transactions.append(txn)
        if not transactions:
            raise ParseError(f"no transactions found in {path.name}")
    return Statement(
        source=path.name,
        statement_date=statement_date,
        previous_balance=summary["previous_balance"],
        payments_received=summary["payments_received"],
        new_transactions=summary["new_transactions"],
        new_balance=summary["new_balance"],
        transactions=tuple(transactions),
    )

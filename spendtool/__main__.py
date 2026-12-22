from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .parsing import ParseError, Statement, parse_statement


def _expand(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(path.glob("*.pdf")))
        elif path.is_file():
            files.append(path)
        else:
            raise SystemExit(f"no such file or directory: {raw}")
    return files


def _format(statement: Statement, show_transactions: bool) -> str:
    lines = [
        f"{statement.source}",
        f"  statement date      {statement.statement_date.isoformat()}",
        (
            f"  previous balance    {statement.previous_balance:>10.2f}\n"
            f"  payments received   {statement.payments_received:>10.2f} CR\n"
            f"  new transactions    {statement.new_transactions:>10.2f}\n"
            f"  new balance         {statement.new_balance:>10.2f}"
        ),
        (
            f"  transactions        {len(statement.transactions)} "
            f"({len(statement.debits)} debit, {len(statement.credits)} credit)"
        ),
        f"  debit total         {statement.debit_total:>10.2f}",
        f"  payment total       {statement.payment_total:>10.2f}",
    ]
    for check in statement.reconciliation():
        status = "OK" if check["ok"] else "MISMATCH"
        lines.append(
            f"  {check['check']:<21} expected {check['expected']:>9.2f}  "
            f"actual {check['actual']:>9.2f}  {status}"
        )
    if show_transactions:
        lines.append("")
        for txn in statement.transactions:
            sign = "-" if txn.kind == "credit" else " "
            lines.append(
                f"  {txn.txn_date.isoformat()} {sign} {txn.amount:>9.2f}  "
                f"{txn.description}  {txn.location} {txn.country}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spendtool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="parse statements and print a report")
    inspect_parser.add_argument("paths", nargs="+", help="statement PDF files or directories")
    inspect_parser.add_argument("--transactions", action="store_true", help="list every transaction")

    args = parser.parse_args(argv)

    files = _expand(args.paths)
    if not files:
        print("no PDF files found", file=sys.stderr)
        return 1

    failed = False
    for index, path in enumerate(files):
        if index:
            print()
        try:
            statement = parse_statement(path)
        except ParseError as error:
            failed = True
            print(f"{path.name}\n  PARSE ERROR: {error}", file=sys.stderr)
            continue
        print(_format(statement, args.transactions))
        if not all(check["ok"] for check in statement.reconciliation()):
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

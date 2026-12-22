import sys


def main() -> int:
    try:
        from spendtool.server import app
    except ImportError:
        print("HTTP API not implemented yet (phase P3).", file=sys.stderr)
        return 1
    app.run(host="127.0.0.1", port=5000, debug=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

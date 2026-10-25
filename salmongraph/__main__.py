"""Local command line adapters: ``python -m salmongraph``.

``verify-release PATH`` prints ``{command, ok, problems}`` to stdout and
returns 0 for a matching inventory, 1 for integrity problems. It does not
establish authenticity, scientific acceptance or publication approval.

``query STORE --query-file FILE [--view reviewed|full]`` reads UTF-8 SPARQL
and prints the local query callable's native SELECT/ASK JSON to stdout.
An ASK result of false is a successful query. The default view is reviewed.

Runtime failures are JSON on stderr with exit status 1; usage failures are
JSON on stderr with status 2. ``--help`` prints ordinary argparse help.
No server, agent, publication action or alternate query engine is started.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, TextIO

__all__ = ["main"]


class _UsageError(Exception):
    def __init__(self, message: str, usage: str):
        super().__init__(message)
        self.usage = usage


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise _UsageError(message, self.format_usage().strip())


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m salmongraph", allow_abbrev=False,
                     description="Inspect local graph inputs without modifying them.")
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify-release", allow_abbrev=False,
                                 help="Check local manifest byte and inventory integrity.")
    verify.add_argument("path", type=Path, help="Existing local release directory.")
    query = commands.add_parser("query", allow_abbrev=False,
                                help="Run one local read-only SELECT or ASK.")
    query.add_argument("store", type=Path, help="Existing local Oxigraph store directory.")
    query.add_argument("--query-file", type=Path, required=True,
                       help="UTF-8 file containing the query.")
    query.add_argument("--view", choices=("reviewed", "full"), default="reviewed",
                       help="Graph view (default: reviewed; full requires explicit opt-in).")
    return parser


def _write_json(value: Any, stream: TextIO) -> None:
    # Serialize before writing, so encoding failures cannot leave partial JSON.
    stream.write(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                            allow_nan=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    """Dispatch local commands; return 0, 1 (runtime/integrity), or 2 (usage)."""
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        _write_json({"ok": False, "error": str(exc), "error_type": "usage",
                     "usage": exc.usage}, sys.stderr)
        return 2
    except SystemExit as exc:  # argparse's normal --help path
        return int(exc.code)

    try:
        if args.command == "verify-release":
            # Keep verification usable without loading the query dependencies.
            from .release import verify_release

            problems = verify_release(args.path)
            _write_json({"command": args.command, "ok": not problems,
                         "problems": problems}, sys.stdout)
            return 1 if problems else 0

        sparql = args.query_file.read_bytes().decode("utf-8")
        from .serve.sparql_server import query

        result = query(args.store, sparql, view=args.view)
        _write_json(result, sys.stdout)
        return 0
    except Exception as exc:
        # A CLI boundary reports backend refusals without retrying or falling back.
        _write_json({"command": args.command, "ok": False, "error": str(exc),
                     "error_type": type(exc).__name__}, sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

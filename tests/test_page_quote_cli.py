"""Exercise the command with invented text, without corpus dependencies."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


COMMAND = Path(__file__).resolve().parents[1] / "scripts" / "check_page_quote.py"


def invoke(data):
    return subprocess.run([sys.executable, "-I", str(COMMAND)], input=data,
                          capture_output=True, check=False)


@pytest.mark.parametrize(("pages", "cited", "quote", "status", "matches"), [
    (["a copper\n kite lands", "", "copper\tkite"], 3, "copper kite", "on_cited_page", [1, 3]),
    (["a felt circle", "a paper circle"], 1, "paper circle", "other_page", [2]),
    (["a copper", "kite lands"], 1, "copper kite", "not_found", []),
    (["cupboard holds 12.5"], 1, "cup", "not_found", []),
    (["cupboard holds 12.5"], 1, "12", "not_found", []),
    (["Amber disk."], 1, "amber disk.", "not_found", []),
    (["Amber disk."], 1, "Amber disk", "not_found", []),
])
def test_quote_location(pages, cited, quote, status, matches):
    result = invoke(json.dumps({"pages": pages, "page": cited, "quote": quote}).encode())
    assert result.returncode == (0 if status == "on_cited_page" else 1)
    assert json.loads(result.stdout) == {"status": status, "matching_pages": matches}
    assert result.stderr == b""


@pytest.mark.parametrize("request_data", [
    b'invented-text-marker {', b'{}', b'["invented-text-marker"]',
    *[json.dumps({"pages": ["invented-text-marker"], "page": 1, "quote": "text"} | changes).encode()
      for changes in ({"page": 0}, {"page": 2}, {"page": True}, {"pages": []}, {"pages": "paper"},
                      {"pages": [None]}, {"quote": " \n"}, {"quote": 7}, {"extra": "field"})],
])
def test_invalid_input_does_not_echo_source(request_data):
    result = invoke(request_data)
    assert result.returncode == 2
    assert result.stdout == b""
    assert b"Invalid input" in result.stderr
    assert b"invented-text-marker" not in result.stderr

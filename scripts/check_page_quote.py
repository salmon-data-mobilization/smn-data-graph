"""Check a quotation against supplied page text; see docs/verification.md."""

import json
import sys


def check(request):
    if not isinstance(request, dict) or request.keys() != {"pages", "page", "quote"}:
        raise ValueError("expected pages, page and quote")
    pages, cited, quote = request["pages"], request["page"], request["quote"]
    if not isinstance(pages, list) or not all(isinstance(text, str) for text in pages):
        raise ValueError("pages must be a list of strings")
    if type(cited) is not int or not 1 <= cited <= len(pages):
        raise ValueError("page must be a one-based page number in range")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be nonblank text")

    # Padding enforces whole whitespace-delimited tokens at both ends.
    phrase = " " + " ".join(quote.split()) + " "
    matches = [number for number, text in enumerate(pages, 1)
               if phrase in " " + " ".join(text.split()) + " "]
    status = "on_cited_page" if cited in matches else "other_page" if matches else "not_found"
    return {"status": status, "matching_pages": matches}


def main():
    try:
        result = check(json.load(sys.stdin.buffer))
    except (ValueError, RecursionError):
        print("Invalid input: expected JSON with pages, page and quote; see docs/verification.md.", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "on_cited_page" else 1


if __name__ == "__main__":
    sys.exit(main())

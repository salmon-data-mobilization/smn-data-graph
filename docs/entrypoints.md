# Local verification commands

`python3 scripts/check_page_quote.py` reads one JSON object from standard input. Supply an ordered list of page texts, a one-based cited page and a quotation. For example:

```sh
printf '%s\n' '{"pages":["a paper lantern","a clay ring"],"page":2,"quote":"clay ring"}' | python3 scripts/check_page_quote.py
```

The command returns `{"status": "on_cited_page", "matching_pages": [2]}`. It checks each page separately for a contiguous sequence of whole whitespace-delimited tokens. Whitespace may differ; case, punctuation and spelling must match. Page numbers refer to the supplied list, not printed page labels. A match checks text location only, not the meaning of a claim.

Exit codes: `0` for a match on the cited page, `1` for `other_page` or `not_found`, and `2` for invalid input. The command does not open documents, use the network, or echo the quotation.

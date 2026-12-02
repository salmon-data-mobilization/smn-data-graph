# Local verification commands

## Check a quotation

`python3 scripts/check_page_quote.py` reads one JSON object from standard input. Supply an ordered list of page texts, a one-based cited page and a quotation. For example:

```sh
printf '%s\n' '{"pages":["a paper lantern","a clay ring"],"page":2,"quote":"clay ring"}' | python3 scripts/check_page_quote.py
```

The command returns `{"status": "on_cited_page", "matching_pages": [2]}`. It checks each page separately for a contiguous sequence of whole whitespace-delimited tokens. Whitespace may differ; case, punctuation and spelling must match. Page numbers refer to the supplied list, not printed page labels. A match checks text location only, not the meaning of a claim.

Exit codes: `0` for a match on the cited page, `1` for `other_page` or `not_found`, and `2` for invalid input. The command does not open documents, use the network, or echo the quotation.

## Locate target tables

`python3 scripts/pdf_table_scan.py PDF CAPTION_REGEX [ROW_REGEX]` runs Poppler `pdftotext -layout` and prints JSON: each physical page whose text matches the caption, the line numbers of the caption matches, and the row labels that match `ROW_REGEX`. A label is the leading words that each contain a letter and no numeric character (digits in any script, superscripts, fractions), so a dash or other placeholder ends it. The output also gives a count of the numeric words after the label. Write the caption regex from title words only; a regex that matches cell text would reveal which lines hold that value. Caption text is never printed, because a regex can reach the cells beside it. The output carries locators only, so it can go into an extraction target list that a blind second reader also sees; numbers spelled out in words are not detected. Anchor the caption (for example `Table 14\.–Inshore run`) to skip the contents page. Run it across every edition before writing targets: a row that is missing or renamed in one edition (such as a district row standing in for a river row) shows up there, not halfway through an extraction.

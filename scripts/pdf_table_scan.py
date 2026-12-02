"""Locate tables in a PDF by caption and list their row labels, never their values.

Usage: python3 scripts/pdf_table_scan.py PDF CAPTION_REGEX [ROW_REGEX]

Runs Poppler `pdftotext -layout` and prints JSON: for each physical page whose
text matches CAPTION_REGEX (case-insensitive), the page number, the line
numbers of the caption matches, and every row label that matches ROW_REGEX
(default: any label). Caption text is never printed: a regex can reach the
cells beside it. A row label is the run of leading words that each contain a
letter and no numeric character (digits in any script, superscripts,
fractions), so a dash or other placeholder ends it; `digit_tokens` counts the
numeric words after it. Numbers spelled out in words are not detected. Write
CAPTION_REGEX from title words only: a regex that matches cell text would
reveal which lines hold that value. Output carries locators only, so it can go
into an extraction target list that a blind reader also sees.
"""
import json
import re
import subprocess
import sys
import unicodedata


def numeric(text):
    return any(unicodedata.numeric(c, None) is not None for c in text)


def label(line):
    words = line.split()
    for i, word in enumerate(words):
        # A word with no letter (a dash, a bracketed blank) is a cell, not a label.
        if numeric(word) or not any(c.isalpha() for c in word):
            return ' '.join(words[:i]), sum(numeric(w) for w in words[i:])
    return ' '.join(words), 0


def scan(pages, caption, row='.'):
    caption, row = re.compile(caption, re.I), re.compile(row, re.I)
    found = []
    for number, text in enumerate(pages, 1):
        lines = text.splitlines()
        hits = [i + 1 for i, line in enumerate(lines) if caption.search(line)]
        if not hits:
            continue
        rows = []
        for index, line in enumerate(lines):
            name, count = label(line)
            if name and row.search(name):
                rows.append({'line': index + 1, 'label': name, 'digit_tokens': count})
        found.append({'page': number, 'caption_lines': hits, 'rows': rows})
    return found


def main(argv):
    if len(argv) not in (3, 4):
        raise SystemExit(__doc__.split('\n\n')[1])
    text = subprocess.run(['pdftotext', '-layout', argv[1], '-'], check=True,
                          capture_output=True, text=True).stdout
    print(json.dumps(scan(text.split('\f'), *argv[2:]), indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main(sys.argv)

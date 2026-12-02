"""Locate tables in a PDF by caption and list their row labels, never their values.

Usage: python3 scripts/pdf_table_scan.py PDF CAPTION_REGEX [ROW_REGEX]

Runs Poppler `pdftotext -layout` and prints JSON: for each physical page whose
text matches CAPTION_REGEX (case-insensitive), the page number, the matched
caption text with every numeric character masked as `#`, and every row label
that matches ROW_REGEX (default: any label). A row label is the run of leading
words with no numeric character; `digit_tokens` counts the words after it
that have one. Numeric means any character Unicode gives a numeric value
(digits in any script, superscripts, fractions), so no output text carries a
number, whatever the regexes match. Numbers spelled out in words are not
masked. Output carries locators only, so it can go into an extraction target
list that a blind reader also sees.
"""
import json
import re
import subprocess
import sys
import unicodedata


def numeric(text):
    return any(unicodedata.numeric(c, None) is not None for c in text)


def mask(text):
    return ''.join('#' if unicodedata.numeric(c, None) is not None else c for c in text)


def label(line):
    words = line.split()
    for i, word in enumerate(words):
        if numeric(word):
            return ' '.join(words[:i]), sum(numeric(w) for w in words[i:])
    return ' '.join(words), 0


def scan(pages, caption, row='.'):
    caption, row = re.compile(caption, re.I), re.compile(row, re.I)
    found = []
    for number, text in enumerate(pages, 1):
        lines = text.splitlines()
        # A broad regex can reach the cells beside a caption, so mask every number.
        hits = [mask(m.group(0)) for line in lines if (m := caption.search(line))]
        if not hits:
            continue
        rows = []
        for index, line in enumerate(lines):
            name, count = label(line)
            if name and row.search(name):
                rows.append({'line': index + 1, 'label': name, 'digit_tokens': count})
        found.append({'page': number, 'caption': hits[0], 'rows': rows})
    return found


def main(argv):
    if len(argv) not in (3, 4):
        raise SystemExit(__doc__.split('\n\n')[1])
    text = subprocess.run(['pdftotext', '-layout', argv[1], '-'], check=True,
                          capture_output=True, text=True).stdout
    print(json.dumps(scan(text.split('\f'), *argv[2:]), indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main(sys.argv)

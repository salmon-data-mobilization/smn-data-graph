"""Extract the pinned Akenhead Table 1 text layer. Run as an isolated script."""

import argparse
import csv
import hashlib
import re
import subprocess
from pathlib import Path

PIN = '429eb58bb7384a4d4b38f27ded11ceaed8eedd0b1ad9a4301562b34eb326914b'
PAGE = 403
YEARS = range(1948, 2013)
DECIMALS = {'E': 3, 'S': 1, 'R': 2}


def extract_layout(text, years):
    lines = text.splitlines()
    header, = [i for i, line in enumerate(lines) if line.split() == ['Brood', 'E', 'S', 'R'] * 2]
    centers = [(m.start() + m.end()) / 2 for m in re.finditer(r'\S+', lines[header])]
    cuts = [0, *(round((a+b)/2) for a, b in zip(centers, centers[1:]))]
    by_year = {}
    for line in lines[header+1:]:
        if not line.strip():
            break
        cells = [line[a:b].strip() for a, b in zip(cuts, [*cuts[1:], None], strict=True)]
        for label, *tokens in (cells[:4], cells[4:]):
            if not label and not any(tokens):
                continue
            if not re.fullmatch(r'[0-9]{4}', label) or int(label) in by_year:
                raise ValueError(f'invalid or duplicated brood label: {label!r}')
            rows = []
            for (series, d), token in zip(DECIMALS.items(), tokens, strict=True):
                value = marker = ''
                if token:
                    m = re.fullmatch(rf'([0-9]+\.[0-9]{{{d}}})([*†‡§]*)', token)
                    if not m:
                        raise ValueError(f'unparseable {series} token in brood {label}: {token!r}')
                    value, marker = m.groups()
                rows.append(dict(series=series, year=int(label), printed_text=value, marker=marker, page=PAGE, row_label=label))
            by_year[int(label)] = rows
    if set(by_year) != set(years):
        raise ValueError('incomplete or unexpected brood inventory')
    return [cell for y in sorted(by_year) for cell in by_year[y]]


def extract(pdf, output):
    # Pass the same open bytes that were hashed to Poppler; never trust the PDF directory for code.
    with pdf.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != PIN:
            raise ValueError('bulletin SHA-256 mismatch')
        f.seek(0)
        text = subprocess.run(['pdftotext', '-layout', '-f', str(PAGE), '-l', str(PAGE), '-', '-'],
                              stdin=f, capture_output=True, encoding='utf-8', timeout=60, check=True).stdout
    rows = extract_layout(text, YEARS)
    with output.open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    extract(args.pdf, args.output)
"""Extract a local provisional D1 export from the pinned Bristol Bay annual reports."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from .calendar import Age
from .slice import FIELDS


# Public ADF&G Fishery Management Report editions; no abundance constants.
REPORTS = {
    2017: ('18-11', '3c768bee6b6b333dabe40e111e09b2eb63d47533f129413c29307815bedacb35'),
    2018: ('19-12', '13b9a4d11bca101590b1aea7cb9d9dd98761befc5b57d82f1fd9af4b1d280bde'),
    2019: ('21-04', 'ac4c5a71c8e8ead5e867a83cd64c8cfc05aed75cb6a10b54ac85e710eec62e77'),
    2020: ('21-16', 'ff47490a3462e4e191702ec30eb369efa8bdae7ea27c7d5ecac2f9469e1fff1b'),
    2021: ('22-14', 'b8fc851cfbf58a1fb332de3c7ad7c0b1d2a8af2193ad346432d69b5d6ca7364d'),
    2022: ('23-08', '6b7a60783738965afaa1cae7a705d7799e2ec38cacf9692d3b8b8743ded74aa4'),
    2023: ('24-11', '74900b6eb8e3eab82d4e8380e23d64999f6c536b30e390387726f8525a34ac83'),
    2024: ('25-17', '87b970e06290f2e55db6bc98af203cc5da9e84c8f30907c1a811c1fd69f169ab'),
    2025: ('26-08', '98d73dbf742cbea2e2054931f1997192863215efdad89bf391f13c1bab30a10c'),
}
BROODS = range(2015, 2020)
RIVERS = ('egegik', 'kvichak')
CELL_FIELDS = ('cell_id return_year_or_spawning_year river set age_label_as_printed value_as_printed '
               'unit report pdf_file pdf_page_physical page_label_printed table_label row_label '
               'column_label note').split()
INTEGER = re.compile(r'(?:\d{1,3}(?:,\d{3})+|\d+)')
EUROPEAN = re.compile(r'\d\.\d')
THOUSANDS = 'thousands of fish'
AGE_TITLE = r'(Table \d+)\.–Inshore run of sockeye salmon by age class, river system, and district'
ESC_TITLE = r'(Appendix [A-Z]\d+)\.–Escapement of sockeye salmon by river system'
GOAL_TITLE = (r'(Appendix [A-Z]\d+)\.–Escapement goal ranges and actual counts of\s+'
              r'sockeye salmon by river system')


def one(seq, what):
    items = list(seq)
    if len(items) != 1:
        raise ValueError(f'expected one {what}, got {len(items)}')
    return items[0]


def locate(pages, pattern, year):
    """Match the actual caption, including edition year, not the contents list."""
    found = []
    for i, page in enumerate(pages, 1):
        match = re.match(r'\s*' + pattern + rf'[^.]*?\b{year}\.', page, re.I)
        if match:
            found.append((i, match.group(1), page.splitlines()))
    return one(found, f'{year} table matching {pattern}')


def page_label(lines):
    if lines[-1].strip().isdigit():
        return lines[-1].strip()
    # A landscape page number can appear in the left margin of a data row.
    return one((m[1] for line in lines if (m := re.match(r'^(\d+)\s+\d{4}\s', line))),
               'printed landscape page number')


def cell(meta, group, year, river, row, column, token, unit, notes, age=''):
    return dict(meta, cell_id=':'.join(filter(None, (group, str(year), river, age))),
                return_year_or_spawning_year=year, river=river, set=group, age_label_as_printed=age,
                value_as_printed=token, unit=unit, row_label=row, column_label=column,
                note='; '.join(filter(None, notes)))


def header_columns(line, above):
    # Full header text and age ID differ in editions using an "Age " prefix.
    regex = r'(?P<label>(?:Age )?\d?\.\d|\d-Ocean|(?:Ocean-)?age-\d|Total)(?P<mark>\s*[a-z]\b)?'
    cols = []
    for m in re.finditer(regex, line):
        label = m['label']
        footnote = (m['mark'] or '').strip()
        if label.startswith('age-'):
            if 'Ocean-' not in above[max(0, m.start()-5):m.end()+5]:
                raise ValueError('unknown wrapped age header')
            label = 'Ocean-' + label
        cols.append((label, m.end('label'), footnote))
    if not cols or cols[-1][0] != 'Total' or len({c[0] for c in cols}) != len(cols):
        raise ValueError('unrecognized age header')
    return cols


def align(line, ends):
    """Assign by right-edge position, not token order; never shift after a blank.

    Only accept a unique token in a unique column band. Both neighbours of a
    midpoint token are ambiguous. Outside the end bands cannot be a clean row.
    """
    slots = [[] for _ in ends]
    for m in re.finditer(r'\S+', line):
        distances = [abs(m.end() - x) for x in ends]
        best = min(distances)
        indices = [i for i, d in enumerate(distances) if d == best]
        for i in indices:
            # The nearest edge may be further away on the wider side of a
            # column. Midpoints are ties, not grounds to shift a whole row.
            outside = m.end() < ends[0] or m.end() > ends[-1]
            outer_width = ends[1] - ends[0] if i == 0 else ends[-1] - ends[-2]
            slots[i].append(m[0] if len(indices) == 1 and (not outside or best < outer_width) else None)
    return [s[0] if len(s) == 1 and s[0] and INTEGER.fullmatch(s[0]) else
            ('illegible' if s else 'not printed') for s in slots]


def river_row(lines, river):
    rows = [(i, x.strip()) for i, x in enumerate(lines) if x.strip().lower() == river + ' river']
    district = False
    if not rows and river == 'egegik':
        for i, line in enumerate(lines[:-1]):
            label = line.strip()
            if label.lower() == river:
                label += ' ' + lines[i+1].strip()
            if label.lower() == river + ' district':
                rows.append((i + (line.strip().lower() == river), label))
        district = bool(rows)
    if not rows:
        return river.title() + ' River', '', 'no river row printed'
    i, label = one(rows, 'target Number row')
    m = re.fullmatch(r'(\s*Number\s+)(.*)', lines[i+1])
    if not m:
        raise ValueError(f'Number line not found below {label}')
    return label, ' ' * m.end(1) + m[2], 'district row; no river row printed' if district else ''


def set_a(meta, lines, year):
    i = one((i for i, x in enumerate(lines) if '1.2' in x and 'Total' in x), 'age header')
    if THOUSANDS not in ' '.join(x.strip() for x in lines[:i]):
        raise ValueError('age table scale not found')
    columns = header_columns(lines[i], lines[i-1])
    for river in RIVERS:
        row, line, row_note = river_row(lines, river)
        tokens = align(line, [c[1] for c in columns])
        printed = {c[0].removeprefix('Age '): t for c, t in zip(columns, tokens, strict=True)}
        for (label, _, mark), token in zip(columns, tokens, strict=True):
            age = label.removeprefix('Age ')
            notes = [row_note, f'column footnote {mark}' if mark else '']
            if not INTEGER.fullmatch(token):
                notes.append('no unambiguous printed token under this header')
            if river == 'egegik' and year in (2024, 2025):
                notes.append('possible layout shift; assigned by column alignment')
            if re.fullmatch(r'(?:\d-Ocean|Ocean-age-\d|\.\d)', age):
                ocean = re.search(r'\d', age)[0]
                parts = [t for a, t in printed.items() if EUROPEAN.fullmatch(a) and a.endswith('.' + ocean)]
                if parts and all(INTEGER.fullmatch(t) for t in [token, *parts]):
                    if sum(int(t.replace(',', '')) for t in parts) != int(token.replace(',', '')):
                        notes.append('printed subtotal differs from sum of printed component ages; retained unchanged')
            yield cell(meta, 'A', year, river, row, label, token, THOUSANDS, notes, age)


def year_line(lines, year):
    # Exclude the sideways folio, but preserve the horizontal coordinates.
    found = []
    for x in lines:
        m = re.match(rf'^(?:\d+\s+)?\s*{year}\s+', x)
        if m:
            found.append(' ' * m.end() + x[m.end():])
    return one(found, f'{year} year row in river block')


def set_b1(meta, lines):
    header = one((x for x in lines if re.search(r'\bYear\s+Kvichak\b', x)), 'river header')
    title = ' '.join(' '.join(lines[:lines.index(header)]).lower().split())
    unit = THOUSANDS if THOUSANDS in title else 'fish'
    if unit == 'fish' and re.search(r'thousand|million', title):
        raise ValueError(f'unrecognized escapement scale in title: {title!r}')
    labels = list(re.finditer(r'\S+', header))[1:]
    if not any('Rivera' in x.replace(' ', '') for x in lines[:4]):
        raise ValueError('expected river header with count-method footnote')
    for year in BROODS:
        tokens = align(year_line(lines, year), [m.end() for m in labels])
        for river in RIVERS:
            i, label = one(((i, m[0]) for i, m in enumerate(labels) if m[0].lower() == river), 'river column')
            token = tokens[i]
            notes = ['river header footnote a: tower count unless otherwise noted']
            if unit == 'fish' and 'numbers of fish' not in title:
                notes.append('no unit printed; values are whole counts')
            if not INTEGER.fullmatch(token):
                notes.append('no unambiguous printed token under this header')
            yield cell(meta, 'B1', year, river, str(year), label, token, unit, notes)


def set_b2(meta, lines, year):
    if THOUSANDS not in ' '.join(x.strip() for x in lines[:3]):
        raise ValueError('escapement actual-count scale not found')
    for river in RIVERS:
        i = one((i for i, x in enumerate(lines) if x.strip().lower().startswith(river + ' river ')),
                'river-specific goal and actual count block')
        j = next((j for j in range(i+1, len(lines)) if 'River' in lines[j]), len(lines))
        block = lines[i+1:j]
        header = one((x for x in block if x.split() == ['Year'] +
                      ['Lower', 'Upper', 'Actual'] * 2), 'Lower/Upper/Actual header')
        matches = list(re.finditer(r'Lower|Upper|Actual', header))
        # In compact reports the numeric right edges can fall beyond header
        # ends: the word order is valid only for two complete triples.
        line = year_line(block, year)
        matches_values = list(re.finditer(r'\S+', line))
        aligned = align(line, [m.end() for m in matches])
        token = aligned[2]
        if len(matches_values) == 6 and all(INTEGER.fullmatch(m[0]) for m in matches_values):
            if aligned[2] != matches_values[2][0]:
                token = 'illegible'
        notes = [] if INTEGER.fullmatch(token) else ['no unambiguous printed Actual token']
        label = re.match(r'\s*(\w+ River)', lines[i])[1]
        yield cell(meta, 'B2', year, river, str(year), f'{label} / {matches[2][0]}', token, THOUSANDS, notes)


def extract(raw):
    inputs = {}
    cells = []
    for year, (edition, pin) in REPORTS.items():
        filename = f'FMR{edition}.pdf'
        path = raw / f'adfg-fmr-{edition}-bb{year}' / filename
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != pin:
            raise ValueError(f'SHA-256 mismatch: {filename}')
        inputs[filename] = pin
        pages = subprocess.run(['pdftotext', '-layout', '-enc', 'UTF-8', '-', '-'], input=data,
                               stdout=subprocess.PIPE, check=True).stdout.decode().split('\f')
        for relevant, pattern, reader in [(year >= 2018, AGE_TITLE, set_a),
                                          (year <= 2019, GOAL_TITLE, set_b2),
                                          (year == 2025, ESC_TITLE, set_b1)]:
            if not relevant:
                continue
            physical, label, lines = locate(pages, pattern, year)
            meta = dict(pdf_file=filename, report=f'FMR {edition}', table_label=label,
                        pdf_page_physical=physical, page_label_printed=page_label(lines))
            cells.extend(reader(meta, lines) if reader is set_b1 else reader(meta, lines, year))
    if len({c['cell_id'] for c in cells}) != len(cells):
        raise ValueError('duplicate cell identifier')
    return inputs, sorted(cells, key=lambda c: (c['set'], c['return_year_or_spawning_year'], c['river']))


def observations(cells):
    for c in cells:
        event = c['return_year_or_spawning_year']
        token = c['value_as_printed']
        if not INTEGER.fullmatch(token):
            continue  # no published number; never promote an ambiguous extraction to source NA
        age = c['age_label_as_printed']
        recruit = c['set'] == 'A'
        if recruit and not EUROPEAN.fullmatch(age):
            continue  # total and pooled ocean-age rows mix brood years
        brood = Age.parse(age).brood_year(event) if recruit else event
        if brood not in BROODS:
            continue
        locator = f"{c['table_label']}, {c['row_label']}, {c['column_label']}"
        detail = f"{c['cell_id']}; {locator}; printed {token} {c['unit']}"
        if c['note']:
            detail += '; ' + c['note']
        stock_label = c['row_label'].title() if recruit else c['river'].title() + ' River'
        yield dict(stock='ADF&G:' + stock_label, brood_year=brood,
                   stage='recruit' if recruit else 'parent spawner',
                   estimand='inshore run by age' if recruit else 'sockeye escapement',
                   age=age, age_basis='European F.O' if recruit else '',
                   event_year_basis='return' if recruit else 'spawning', event_year=event,
                   value=token.replace(',', ''), unit=c['unit'], status='provisional',
                   uncertainty='not supplied', method_detail=detail, source=c['pdf_file'],
                   version=c['report'].replace(' ', ''), source_record=c['pdf_page_physical'],
                   source_column=locator, detailed_recruit_record='')


def coverage(cells, obs):
    # Coverage only of complete F.O ages printed in these target editions;
    # never infer minor/unreported ages from a residual or a pooled column.
    for river in RIVERS:
        returns = [c for c in cells if c['set'] == 'A' and c['river'] == river]
        ages = sorted({c['age_label_as_printed'] for c in returns if EUROPEAN.fullmatch(c['age_label_as_printed'])})
        last = max(c['return_year_or_spawning_year'] for c in returns)
        for brood in BROODS:
            rows = [o for o in obs if o['stock'] == f'ADF&G:{river.title()} River' and o['brood_year'] == brood]
            present = {o['age'] for o in rows if o['age']}
            district = {o['age'] for o in obs if o['stock'] == f'ADF&G:{river.title()} District'
                        and o['brood_year'] == brood and o['age']}
            expected = {a: Age.parse(a).return_year(brood) for a in ages}
            censored = [(a, y) for a, y in expected.items() if y > last]
            yield dict(river=river, brood_year=brood, escapement_present=any(not o['age'] for o in rows),
                       ages_present=' '.join(sorted(present)),
                       district_only_ages=' '.join(sorted(district - present)),
                       missing_within_window=' '.join(a for a, y in expected.items() if y <= last and a not in present),
                       censored_ages=' '.join(a for a, _ in censored),
                       unpublished_return_years=' '.join(map(str, sorted({y for _, y in censored}))))


def write_csv(path, records, fields):
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def build(raw, out):
    if out.exists():
        raise ValueError('output already exists; use a fresh directory')
    inputs, cells = extract(raw)
    obs = list(observations(cells))
    covered = list(coverage(cells, obs))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / 'export'
        stage.mkdir(mode=0o700)
        write_csv(stage / 'cells.csv', cells, CELL_FIELDS)
        write_csv(stage / 'observations.csv', obs, FIELDS)
        write_csv(stage / 'coverage.csv', covered, list(covered[0]))
        manifest = dict(inputs=inputs, scope='local provisional; not a model-input release',
                        outputs={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in stage.iterdir()})
        (stage / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        stage.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('raw', type=Path, help='parent directory of the nine unmodified ADF&G report folders')
    parser.add_argument('out', type=Path, help='new, private output directory')
    args = parser.parse_args()
    build(args.raw, args.out)


if __name__ == '__main__':
    main()
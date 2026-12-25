"""The workspace: meaning records, overlap rules, questions and reviews, each checked before a build may use it."""

import csv
import html
import io
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from question_package import sources
from question_package.sources import ROW, TOP, blank
from question_package.terms import (FACETS, Fault, Vocabulary, check_keys, check_terms, det, load_meanings, read_toml,
                                    require, sha256_bytes, text)

RECORD_KEYS = {'id', 'table', 'column', 'where', 'row', 'means', 'keys', 'codes', 'leave_out', 'upstream', 'warnings',
               'evidence'}
KEYS = ('population', 'year', 'species', 'region', 'part', 'flag')
KEY = ['population', 'species', 'year', 'part']  # the keys that make a row of a record different from the others
ON = ('population', 'species', 'region', 'year')
NO_QUOTE = ('property', 'level')
NOT_NEGATIVE = ('abundance', 'catch', 'recruits', 'releases', 'length', 'weight')
# A package holds a number as a double, also after a unit factor. A number that is not zero is inside these limits.
SIZES = (Decimal('1e-280'), Decimal('1e280'))
REVIEW = ('kind', 'id', 'sha256', 'test', 'test_output_sha256', 'author_family', 'reviewer', 'reviewer_family',
          'verdict', 'date')
NAME = '[a-z][a-z0-9-]*'
# a need names a table and a column of the joined table
TAKEN = ('units', 'unit_id', 'authority', 'population', 'species', 'year')


class Workspace:
    """All that one command knows about a workspace.

    `faults` collects every fault, so that `check` can list them all.
    """

    def __init__(self, path):
        self.path, self.faults = Path(path).resolve(), []
        self.meanings = self.vocabulary = self.package = None
        self.sources, self.pins, self.tables, self.records, self.questions = {}, {}, {}, {}, {}
        self.rules, self.reviews = [], []
        self.documents, self.digests, self.holds_sha256 = {}, {}, None
        self.optional = {}  # the digest of each optional file, or 'absent'

    def attempt(self, function, *arguments):
        """Run one check. A fault is recorded and the other checks go on."""
        try:
            return function(*arguments)
        except Fault as error:
            self.faults += [line for line in str(error).split('\n') if line not in self.faults]
        except OSError as error:
            name = Path(error.filename).name if error.filename else 'a file'
            self.faults.append(f'{name}: the file cannot be read ({type(error).__name__})')
        return None

    def read_optional(self, name):
        """The bytes of a file that can be absent. One reading, so build.json has the digest of what was used."""
        file = self.path / name
        data = file.read_bytes() if file.is_file() else None
        self.optional[name] = 'absent' if data is None else sha256_bytes(data)
        return data


def load(path, trusted, vocabulary='main'):
    """Read and check a whole workspace. The order is fixed.

    Pins, then holds and the mask, and only then record text.
    """
    ws = Workspace(path)
    require(ws.path.is_dir(), 'the workspace is not a folder')
    require((ws.path / 'holds.toml').is_file(), 'the workspace has no holds.toml')
    ws.pins, ws.holds_sha256 = sources.load_holds(ws.path, str(trusted))
    ws.meanings = load_meanings()
    ws.vocabulary = Vocabulary(vocabulary)
    check_terms(ws.meanings, ws.vocabulary)
    ws.attempt(known_files, ws)
    ws.package = ws.attempt(load_package, ws)
    before = len(ws.faults)
    broken = load_sources(ws)
    for (source, name), pin in sorted(ws.pins.items()):
        if source not in broken:
            ws.attempt(pin_table, ws, source, name, pin)
    for source, entry in sorted(ws.sources.items()):
        for name in sorted(entry['documents']):
            ws.attempt(document, ws, source, name)
    faulty = len(ws.faults) > before
    for file in sorted((ws.path / 'records').glob('*.toml')):
        if file.stem not in broken:
            ws.attempt(load_record_file, ws, file)
    for table in list(ws.tables.values()):
        if ws.attempt(mask_table, ws, table) is None:
            del ws.tables[table.id]
    db = sources.connect()  # the one connection that runs record text; it holds one masked table at a time
    try:
        for record in ws.records.values():
            ws.attempt(read_rows, ws, record, db)
            # A source with a fault may not say which files are its tables. A quote test on such a table would answer
            # guesses about its cells, so no quote is tested before all sources, tables and documents are repaired.
            if not faulty:
                ws.attempt(check_evidence, ws, record)
    finally:
        db.close()
    ws.attempt(one_meaning_for_a_cell, ws)
    ws.attempt(load_rules, ws)
    for file in sorted((ws.path / 'questions').glob('*.toml')):
        ws.attempt(load_question, ws, file)
    ws.attempt(load_reviews, ws)
    if not ws.records:
        ws.faults.append('the workspace has no record')
    if not ws.questions:
        ws.faults.append('the workspace has no question')
    return ws


def known_files(ws):
    """A file that the program does not read is a fault.

    A workspace cannot bring its own closed list or a second holds file.
    """
    faults = [f'{f.name}: the workspace has no place for this file, or it is not a file'
              for f in sorted(ws.path.iterdir())
              if f.suffix.lower() in ('.toml', '.csv') and not (f.name in TOP and f.is_file())]
    for folder in ('records', 'questions'):
        faults += [f'{folder}/{f.name}: only .toml files of this kind go here'
                   for f in sorted((ws.path / folder).glob('*'))
                   if f.suffix.lower() in ('.toml', '.csv') and f.suffix != '.toml']
        faults += [f'{folder}/{f.name}: the file name is the id: lower-case letters, digits and hyphens'
                   for f in sorted((ws.path / folder).glob('*.toml')) if not re.fullmatch(NAME, f.stem)]
    require(not faults, '\n'.join(faults))


def load_sources(ws):
    """Check each source alone, and return the ids of the sources that cannot be used.

    The fault of such a source is listed one time. Its tables and records are then not read, because every fault
    that they would give is the same fault again.
    """
    broken, found = set(), ws.attempt(sources.read_sources, ws.path) or {}
    ws.table_files = {file for source in found.values() for file in sources.table_files(ws.path, source)}
    for name, source in sorted(found.items()):
        if ws.attempt(sources.locate_source, ws.path, name, source) is None:
            broken.add(name)
            continue
        ws.sources[name] = source
        ws.attempt(sources.describe_source, name, source)
    return broken


def load_package(ws):
    data = read_toml(ws.path / 'workspace.toml', 'workspace.toml')
    check_keys(data, {'package'}, 'workspace.toml', {'package'})
    keys = {'creator', 'contact_name', 'contact_email'}
    check_keys(data['package'], keys, 'workspace.toml: package', keys)
    for key in keys:
        text(data['package'][key], f'workspace.toml: package: {key}')
    return data['package']


def pin_table(ws, source, name, pin):
    """Check the pin of one table. A table that holds.toml names must exist, or the gate has a hole that nobody sees."""
    require(source in ws.sources and name in ws.sources[source]['tables'],
            f'holds.toml: table {source}/{name}: sources.toml has no such table')
    table = sources.Table(source, name, ws.sources[source]['tables'][name], pin)
    table.needed = table.check_holds()
    ws.tables[table.id] = table


def mask_table(ws, table):
    table.load(table.needed)
    return table


# ---------------------------------------------------------------------------------------------------------------------
# Meaning records
# ---------------------------------------------------------------------------------------------------------------------


def load_record_file(ws, file):
    where = f'records/{file.name}'
    data = read_toml(file, where)
    check_keys(data, {'source', 'authority', 'record'}, where, {'source', 'authority', 'record'})
    require(data['source'] == file.stem and data['source'] in ws.sources,
            f'{where}: source must be the file name and a source of sources.toml')
    text(data['authority'], f'{where}: authority')
    require(isinstance(data['record'], list) and data['record'], f'{where}: expected one [[record]] or more')
    for raw in data['record']:
        ws.attempt(load_record, ws, where, data, raw)


def load_record(ws, file, data, raw):
    """Check the form of one record and parse its expressions. No expression runs here."""
    require(isinstance(raw, dict) and re.fullmatch(NAME, str(raw.get('id'))),
            f'{file}: a record needs an id of lower-case letters, digits and hyphens')
    where = f"{file}: record '{raw['id']}'"
    check_keys(raw, RECORD_KEYS, where, RECORD_KEYS - {'where', 'codes', 'leave_out', 'warnings'})
    record = dict(raw, id=f'{data["source"]}/{raw["id"]}', source=data['source'], authority=data['authority'])
    require(record['id'] not in ws.records, f'{where}: the id occurs two times')
    table = ws.tables.get(f'{record["source"]}/{record["table"]}')
    require(table or (record['source'], record['table']) not in ws.pins, f'{where}: its table cannot be used')
    require(table, f"{where}: holds.toml does not name the table '{record['table']}', so no record can read it")
    require(record['column'] in table.header, f"{where}: the table has no column '{record['column']}'")
    text(record['row'], f'{where}: row')
    require(isinstance(record['upstream'], list) and record['upstream']
            and all(isinstance(u, str) and u.strip() for u in record['upstream']),
            f'{where}: upstream lists the known origins of the numbers, or is ["?"]')
    require(isinstance(record.get('warnings', []), list)
            and all(isinstance(w, str) and w.strip() for w in record.get('warnings', [])),
            f'{where}: warnings is a list of sentences')
    by_row = check_means(ws, record, table, where)
    filters, key_columns = set(), set(by_row.values())  # the columns that the filters and the keys read
    if 'where' in record:
        filters |= sources.guard(record['where'], table.header, f'{where}: where')
    if 'leave_out' in record:
        check_keys(record['leave_out'], {'where', 'why'}, f'{where}: leave_out', {'where', 'why'})
        text(record['leave_out']['why'], f'{where}: leave_out: why')
        filters |= sources.guard(record['leave_out']['where'], table.header, f'{where}: leave_out')
    check_keys(record['keys'], KEYS, f'{where}: keys', KEYS[:3])
    for key, value in record['keys'].items():
        place = f'{where}: keys: {key}'
        text(value, place)
        if value.startswith('sql:'):
            key_columns |= sources.guard(value[4:], table.header, place)
        elif not value.startswith('=') and value != '?':
            require(value in table.header, f"{place}: the table has no column '{value}'")
            key_columns.add(value)
    check_codes(ws, record, by_row, where)
    require(isinstance(record['evidence'], list), f'{where}: evidence is a list')
    for n, item in enumerate(record['evidence']):
        check_keys(item, {'for', 'says', 'in', 'at'}, f'{where}: evidence {n + 1}', {'for', 'says', 'in', 'at'})
    table.needed |= {record['column']} | filters | key_columns
    record['_'] = dict(where=where, table=table, filters=filters, key_columns=key_columns, by_row=by_row)
    ws.records[record['id']] = record


def check_means(ws, record, table, where):
    """Every facet that applies is given, and no other. Return the facets that vary by row, with their columns."""
    means, m = record['means'], ws.meanings
    require(isinstance(means, dict) and means.get('property') in m['property'],
            f'{where}: means: property must be a value of the closed list')
    applies = ['property', *m['applies'][means['property']]]
    check_keys(means, applies, f'{where}: means', applies)
    by_row = {}
    for facet, value in means.items():
        place = f'{where}: means: {facet}'
        text(value, place)
        if value.startswith('='):
            require(facet not in ('property', 'stage', 'level', 'unit'),
                    f'{place}: this facet cannot vary by row; write one record for each value')
            require(value[1:] in table.header, f"{place}: the table has no column '{value[1:]}'")
            by_row[facet] = value[1:]
        elif value.startswith('!'):
            require(value[1:].strip() and facet != 'property', f'{place}: say after "!" what the source says')
        else:
            require(value == '?' or value in m[facet], f"{place}: '{value}' is not in the closed list")
    return by_row


def check_codes(ws, record, by_row, where):
    codes = record.setdefault('codes', {})
    check_keys(codes, {'species', *by_row}, f'{where}: codes')
    for facet, table in codes.items():
        allowed = {*ws.meanings[facet], '?'} | ({'other'} if facet == 'species' else set())
        require(isinstance(table, dict) and table, f'{where}: codes: {facet}: expected a table of codes')
        for code, value in table.items():
            require(isinstance(value, str)
                    and (value in allowed or (value.startswith('!') and value[1:].strip() and facet != 'species')),
                    f"{where}: codes: {facet}: the value of the code '{code}' is not in the closed list")
    for facet in by_row:
        require(facet in codes, f'{where}: codes: the facet {facet} varies by row, so its codes must be translated')
    bases = [record['means']['year_basis'], *codes.get('year_basis', {}).values()]
    require(record['means']['stage'] != 'spawner' or 'brood' not in bases,
            f'{where}: means: a spawner count has the year basis "spawning", not "brood": the brood year is the '
            f'spawning year of the parents')


def read_rows(ws, record, db):
    """Run the text of one record on the masked table, and keep what each open row says.

    A row whose value cell is closed is removed before any record text runs, so a filter cannot test a closed number.
    """
    info = record['_']
    where, table = info['where'], info['table']
    require(table.id in ws.tables, f'{where}: its table cannot be used')
    open_value = ~table.closed[record['column']]
    for column in sorted(info['filters']):
        hidden = int((table.closed[column] & open_value).sum())
        require(not hidden, f"{where}: a filter reads the column '{column}', which a hold closes in {hidden} rows "
                f'where the value is open')
    # Each filter is cast to a truth value, as a hold is. Text that is no test then stops with the name of the record.
    items = {'w': f'cast({sources.wrapped(record["where"])} as boolean)' if 'where' in record else 'true',
             'lo': (f'cast({sources.wrapped(record["leave_out"]["where"])} as boolean)' if 'leave_out' in record
                    else 'false')}
    for key, value in record['keys'].items():
        if value.startswith('sql:'):
            items[f'k_{key}'] = f'cast({sources.wrapped(value[4:])} as varchar)'
    db.register('t', table.frame[open_value])
    try:
        listed = ', '.join(f'{expression} as {name}' for name, expression in items.items())
        found = sources.run(db, f'select "{ROW}", {listed} from t order by "{ROW}"', where)
    finally:
        db.unregister('t')
    # A package lists what it leaves out. A row with a number that `where` cannot decide would go without a word.
    has_value = table.frame[record['column']].iloc[found[ROW].to_numpy() - 2].notna().to_numpy()
    stop_at(where, 'where cannot be decided (use coalesce or "is null")', found[ROW],
            found['w'].isna().to_numpy() & has_value)
    passing = found[found['w'].astype('boolean').fillna(False).to_numpy(dtype=bool)]
    places = passing[ROW].to_numpy() - 2
    for column in sorted(info['key_columns']):
        hidden = int(table.closed[column][places].sum())
        require(not hidden, f"{where}: a key or a facet reads the column '{column}', which a hold closes in {hidden} "
                f'rows where the value is open')
    require('where' not in record or len(places), f'{where}: where matches no open row')
    taken = table.frame.iloc[places]
    rows = pd.DataFrame({'source_record': passing[ROW].to_numpy()})
    rows['cell'] = taken[record['column']].to_numpy(dtype=object, na_value=None)
    rows['printed'] = [table.printed[record['column']][p] for p in places]
    for key in KEYS:
        value = record['keys'].get(key, '?')
        if value.startswith('sql:'):
            rows[key] = [sources.clean(v) if isinstance(v, str) else None for v in passing[f'k_{key}']]
        elif value.startswith('=') or value == '?':
            rows[key] = sources.clean(value[1:]) if value != '?' else None
        else:
            rows[key] = taken[value].to_numpy(dtype=object, na_value=None)
    for facet, column in info['by_row'].items():
        rows[f'code_{facet}'] = taken[column].to_numpy(dtype=object, na_value=None)
    left = passing['lo'].astype('boolean').fillna(False).to_numpy(dtype=bool)
    require('leave_out' not in record or left.any(), f'{where}: leave_out removes no row')
    info['rows'] = parse_rows(ws, record, rows, left)


def stop_at(where, words, records, bad):
    """Stop if a cell is bad, with a count and up to five record numbers: enough to find the cells, never a cell."""
    found = [str(n) for n, b in zip(records, bad, strict=True) if b]
    listed = ', '.join(found[:5]) + (', ...' if len(found) > 5 else '')
    require(not found, f'{where}: {words} in {len(found)} cells (record {listed})')


def translate(ws, record, facet, code):
    """What a printed code means: '?' if it is blank, None if no list has it.

    The code list of the record comes first. A species can also be a word of the closed list, in any case.
    """
    if blank(code):
        return '?'
    found = record['codes'].get(facet, {}).get(code)
    if found is None and facet == 'species' and code.lower() in ws.meanings['species']:
        return code.lower()
    return found


def is_none(values):
    """A mask of rows: True where a value is None."""
    return np.array([value is None for value in values], dtype=bool)


def parse_rows(ws, record, rows, left):
    """Apply the parse rules to the rows that the record does not leave out, and translate the codes."""
    where, means, at, keep = record['_']['where'], record['means'], rows['source_record'], ~left
    numbers = [sources.number(cell) for cell in rows['cell']]
    years = [sources.year(cell) for cell in rows['year']]
    no_number, no_year = is_none(numbers), is_none(years)
    printed = ~np.array([blank(cell) for cell in rows['cell']], dtype=bool)
    stop_at(where, 'the value is not a number', at, keep & printed & no_number)
    printed = ~np.array([blank(cell) for cell in rows['year']], dtype=bool)
    stop_at(where, 'the year is not a whole year from 1800 to 2100', at, keep & printed & no_year)
    top = {'proportion': 1, 'percent': 100}.get(means['unit'])
    low = means['property'] in NOT_NEGATIVE or top is not None
    outside = [v is not None and ((low and v < 0) or (top is not None and v > top)) for v in numbers]
    stop_at(where, 'the value is outside the range of its property and unit', at, keep & np.array(outside, dtype=bool))
    # copy_abs, not abs: abs rounds, and stops with Overflow above 1e999999.
    extreme = [v is not None and v != 0 and not SIZES[0] <= v.copy_abs() < SIZES[1] for v in numbers]
    stop_at(where, 'the value is too large or too small for a package (not zero and below 1e-280, or 1e280 or more)',
            at, keep & np.array(extreme, dtype=bool))
    has_number = keep & ~no_number
    for facet in ('species', *record['_']['by_row']):
        column = 'species' if facet == 'species' else f'code_{facet}'
        translated = [translate(ws, record, facet, code) for code in rows[column]]
        stop_at(where, f'a printed code of {facet} is not in the code list', at, has_number & is_none(translated))
        # A printed code that is not in the list stays only in rows that are left out.
        rows[facet if facet == 'species' else f'facet_{facet}'] = [value or '!' for value in translated]
    rows['number'], rows['year'] = pd.Series(numbers, dtype=object), pd.array(years, dtype='Int64')
    rows['group'] = ''
    rows.loc[no_year, 'group'] = 'no year'
    rows.loc[no_number, 'group'] = 'value missing'
    rows.loc[left, 'group'] = 'left out by the record'
    repeats = int(rows[rows['group'] == ''].duplicated(KEY, keep=False).sum())
    require(not repeats or not record['row'].lower().startswith('one value for this'),
            f'{where}: {repeats} rows repeat the key of population, species, year and part, but row begins with "one '
            f'value for this": give keys a part that tells these rows apart, or begin row with other words that say '
            f'what one row is')
    return rows


def plain(words):
    """Text without markup, entities, doubled quotes and extra white space, so that a quote is compared by its words.

    Only a real tag is markup. In `<500 fish and >500 fish` nothing is.
    """
    words = html.unescape(re.sub(r'<[/!?]?[A-Za-z\[-][^<>]*>', ' ', words)).replace('""', '"')
    return ' '.join(words.split())


def cells_of(line):
    """The cells of a line of a document. A web page can have a line that is too long for the CSV reader: no cells."""
    try:
        return next(csv.reader(io.StringIO(line)), [])
    except csv.Error:
        return []


def document(ws, source, name):
    """The text of a document in the two forms that a line-end hyphen can mean, and its whole lines and cells.

    Every document is read when the workspace is loaded, also one that no record cites: sources.csv gives its
    SHA-256 to the reader of the package.
    """
    if (source, name) not in ws.documents:
        pinned = {pin['sha256'] for pin in ws.pins.values()}
        raw = sources.read_document(source, ws.sources[source], name, ws.table_files, pinned)
        joined = [plain(re.sub(r'-[ \t]*\r?\n[ \t]*', glue, raw)) for glue in ('', '-')]
        cells = {plain(cell) for line in raw.splitlines() for cell in [line, *cells_of(line)]}
        cells |= {plain(cell) for line in raw.splitlines() for cell in line.split('\t')}
        ws.documents[source, name] = (joined, cells)
    return ws.documents[source, name]


def check_evidence(ws, record):
    """Every stated facet needs the exact words of the publisher. Our own text and text of an agent are no evidence."""
    where, means, quoted = record['_']['where'], record['means'], set()
    for n, item in enumerate(record['evidence']):
        place = f'{where}: evidence {n + 1}'
        require(isinstance(item['for'], list) and item['for'] and set(item['for']) <= set(means),
                f'{place}: for lists facets of this record')
        says = plain(text(item['says'], f'{place}: says'))
        text(item['at'], f'{place}: at')
        require(item['in'] in ws.sources[record['source']]['documents'],
                f'{place}: in must name a document of the source in sources.toml')
        require('[agent]' not in says.lower() and 'missing metadata' not in says.lower(),
                f'{place}: the text was not written by the publisher')
        joined, cells = document(ws, record['source'], item['in'])
        require(len(says.split()) >= 3 or says in cells,
                f'{place}: the quote is too short: three words or more, or a whole line or cell')
        require(any(says in form for form in joined), f'{place}: the quote is not in the document')
        quoted |= set(item['for'])
    missing = [f for f in FACETS if f in means and means[f] != '?' and f not in NO_QUOTE and f not in quoted]
    require(not missing, f'{where}: no quote for the stated facets: {", ".join(missing)}')


def apart_from_year(record):
    """All that says which cells a record reads and what they mean, without the year key and the year basis."""
    means = {k: v for k, v in record['means'].items() if k != 'year_basis'}
    keys = {k: v for k, v in record['keys'].items() if k != 'year'}
    return (record['_']['table'].id, record['column'], means, keys, record['codes'], record.get('where'),
            record.get('leave_out'))


def one_meaning_for_a_cell(ws):
    """Two records on one column must not share a row, unless they differ only in the year key and the year basis."""
    faults, ready = [], [r for r in ws.records.values() if 'rows' in r['_']]
    for n, a in enumerate(ready):
        for b in ready[n + 1 :]:
            if (a['_']['table'], a['column']) != (b['_']['table'], b['column']):
                continue
            used = [set(r['_']['rows'].loc[r['_']['rows']['group'] != 'left out by the record', 'source_record'])
                    for r in (a, b)]
            years = [(r['keys']['year'], r['means']['year_basis']) for r in (a, b)]
            only_year = apart_from_year(a) == apart_from_year(b) and years[0] != years[1]
            if used[0] & used[1] and not only_year:
                faults.append(f"records '{a['id']}' and '{b['id']}' give {len(used[0] & used[1])} cells two meanings")
    require(not faults, '\n'.join(faults))


def public(record):
    """The record as it was written, complete after inheritance, without what the program added."""
    return {key: value for key, value in record.items() if key != '_'}


def record_digest(ws, record):
    """The digest that a review is bound to.

    It changes with the record, its table, its documents and the terms that it uses.
    """
    if record['id'] not in ws.digests:
        m = ws.meanings
        used = {'property': {record['means']['property']: m['property'][record['means']['property']]}}
        values = [*record['means'].items()]
        values += [(facet, value) for facet, table in record['codes'].items() for value in table.values()]
        values += [('species', value) for value in record['_']['rows']['species'].unique()]
        for facet, value in values:
            if value in m[facet]:
                used.setdefault(facet, {})[value] = m[facet][value]
        measures = [x for x in m['measure'] if x['property'] == record['means']['property']]
        terms = {entry['term'] for entries in used.values() for entry in entries.values() if 'term' in entry}
        terms |= {x[cell] for x in measures for cell in ('characteristic', 'term', 'entity')}
        cited = sorted({item['in'] for item in record['evidence']})
        body = dict(record=public(record), table_sha256=record['_']['table'].sha256,
                    documents={name: ws.sources[record['source']]['documents'][name]['sha256'] for name in cited},
                    applies=sorted(m['applies'][record['means']['property']]), meanings=used, measures=measures,
                    terms=[ws.vocabulary.facts(term) for term in sorted(terms)])
        ws.digests[record['id']] = sha256_bytes(det.json_bytes(body))
    return ws.digests[record['id']]


# ---------------------------------------------------------------------------------------------------------------------
# Overlap rules, questions and reviews
# ---------------------------------------------------------------------------------------------------------------------


def rule_id(rule):
    """The id of an overlap rule in reviews.csv: its parts and its whole, each with the population that the rule names.

    For example `source/part [Seymour] in source/whole [Shuswap]`.
    """
    sides = ('+'.join(sorted(rule['part'])), rule.get('population')), (rule['whole'], rule.get('whole_population'))
    return ' in '.join(f'{names} [{population}]' if population else names for names, population in sides)


def digest_of(ws, kind, name, thing):
    """The digest that the review of a rule or a join is bound to.

    That of a join covers the join table and its two needs: a need with another meaning gives other pairs.
    """
    if kind == 'join':
        sides = (thing['left'], thing['right'])
        thing = dict(join=thing, needs=[need for need in ws.questions[name]['need'] if need['name'] in sides])
    else:  # the order of the parts and of the keys says nothing, as in the id of the rule
        thing = thing | dict(part=sorted(thing['part']), on=sorted(thing['on']))
    return sha256_bytes(det.json_bytes(thing))


def state_of(ws, kind, name, thing):
    """The review state of a rule or a join."""
    return review_state(ws, kind, name, digest_of(ws, kind, name, thing))[0]


def load_rules(ws):
    """Read relations.toml. Ids are exact.

    A rule on a name that does not exist would let the same fish be counted two times.
    """
    data = ws.read_optional('relations.toml')
    if data is None:
        return
    data = sources.parse_toml(data, 'relations.toml')
    check_keys(data, {'within'}, 'relations.toml', {'within'})
    faults = []
    for n, rule in enumerate(data['within']):
        where = f'relations.toml: rule {n + 1}'
        try:
            needed = {'part', 'whole', 'on', 'why'}
            check_keys(rule, {*needed, 'population', 'whole_population', 'partly'}, where, needed)
            text(rule['why'], f'{where}: why')
            require(isinstance(rule['part'], list) and rule['part'] and isinstance(rule['on'], list) and rule['on']
                    and set(rule['on']) <= set(ON),
                    f'{where}: part is a list of record ids, and on a list from {", ".join(ON)}')
            for name in (*rule['part'], rule['whole']):
                require(name in ws.records, f"{where}: there is no record '{name}'")
            require(rule['whole'] not in rule['part'], f'{where}: a record is on both sides')
            require(rule.get('partly', True) is True, f'{where}: partly is true or absent')
            require(all(isinstance(rule.get(key, ''), str) for key in ('population', 'whole_population')),
                    f'{where}: population and whole_population are names')
            require(rule_id(rule) not in map(rule_id, ws.rules),
                    f'{where}: a rule with the id "{rule_id(rule)}" is there already')
            ws.rules.append(rule)
        except Fault as error:
            faults.append(str(error))
    above = {}
    for rule in ws.rules:
        for part in rule['part']:
            above.setdefault(part, set()).add(rule['whole'])

    def reaches(start, goal, seen=()):
        return any(n == goal or (n not in seen and reaches(n, goal, (*seen, n))) for n in above.get(start, ()))

    circles = [name for name in sorted(above) if reaches(name, name)]
    faults += [f"relations.toml: the rules form a circle through '{name}'" for name in circles]
    require(not faults, '\n'.join(faults))


def load_question(ws, file):
    """Check one question. A need states every facet that applies, so that nothing is accepted in silence."""
    where, m = f'questions/{file.name}', ws.meanings
    data = file.read_bytes()  # one reading: what is judged, its digest and its copy in the package are the same bytes
    q = sources.parse_toml(data, where)
    check_keys(q, {'id', 'ask', 'overlap', 'need', 'expect', 'join'}, where, {'id', 'ask', 'need', 'expect'})
    require(q['id'] == file.stem, f'{where}: id must be the file name')
    text(q['ask'], f'{where}: ask')
    require(q.get('overlap', 'mark') == 'mark', f'{where}: overlap is "mark" or absent')
    require(isinstance(q['need'], list) and q['need'], f'{where}: expected one [[need]] or more')
    names = []
    for need in q['need']:
        require(isinstance(need, dict) and need.get('property') in m['property'],
                f'{where}: a need has one property of the closed list')
        place = f"{where}: need '{need.get('name')}'"
        require(re.fullmatch('[a-z][a-z0-9_]*', str(need.get('name'))) and need['name'] not in (*TAKEN, *names),
                f'{place}: a need has its own name of lower-case letters, digits and "_"; these names are taken: '
                f'{", ".join(TAKEN)}')
        names.append(need['name'])
        applies = [*m['applies'][need['property']], 'species']
        check_keys(need, ['name', 'property', *applies], place, ['name', 'property', *applies])
        for facet in applies:
            wanted = need[facet]
            if wanted == 'any':
                require(facet not in ('stage', 'unit'), f'{place}: {facet} cannot be "any"')
                continue
            wanted = need[facet] = [wanted] if isinstance(wanted, str) else wanted
            require(isinstance(wanted, list) and wanted and len(set(wanted)) == len(wanted)
                    and all(v in m[facet] or (v == '?' and facet not in ('unit', 'species')) for v in wanted),
                    f'{place}: {facet} has a value that is not in the closed list')
        require(len(need['unit']) == 1, f'{place}: a need has exactly one unit; the program converts into it')
        require(need['level'] != 'any' and len(need['level']) == 1 or q.get('overlap') == 'mark',
                f'{place}: a need that accepts two or more levels needs overlap = "mark" in the question')
    check_expect(ws, q, where)
    if 'join' in q:
        join = q['join']
        needed = {'left', 'right', 'assumption'}
        check_keys(join, {*needed, 'same_source'}, f'{where}: join', needed)
        require(join['left'] in names and join['right'] in names and join['left'] != join['right'],
                f'{where}: join: left and right name two needs')
        beside = {f'{join[side]}_{part}' for side in ('left', 'right')
                  for part in ('row_id', 'source', 'not_stated', 'flag', 'part')} & {*names}
        require(not beside, f'{where}: join: the joined table has a column {", ".join(sorted(beside))} of its own: '
                'give this need another name')
        require(isinstance(join.setdefault('same_source', True), bool), f'{where}: join: same_source is true or false')
        text(join['assumption'], f'{where}: join: assumption')
    q['_'] = dict(where=where, sha256=sha256_bytes(data), text=data.decode('utf-8'))
    ws.questions[q['id']] = q


def check_expect(ws, q, where):
    """The question states its own test: the records that must answer it, and the nearest one that must not."""
    expect, names = q['expect'], [need['name'] for need in q['need']]
    check_keys(expect, {'use', 'refuse', 'no_near_miss', 'none'}, f'{where}: expect', {'use'})
    require(isinstance(expect['use'], list) and len({'refuse', 'no_near_miss', 'none'} & expect.keys()) == 1,
            f'{where}: expect has use, and one of refuse, no_near_miss and none')
    require(isinstance(expect.get('refuse', []), list), f'{where}: expect: refuse is a list of tables')
    for key in ('no_near_miss', 'none'):
        if key in expect:
            text(expect[key], f'{where}: expect: {key}')
    require('none' not in expect or not expect['use'], f'{where}: expect: with none, use must be empty')
    require(('none' in expect or expect['use']) and expect.get('refuse', True),
            f'{where}: expect: use and refuse each name one record or more')
    for item in expect.get('refuse', []):
        check_keys(item, {'record', 'facets', 'need'}, f'{where}: expect: refuse', {'record', 'facets'})
        require(isinstance(item['facets'], list) and item['facets']
                and all(isinstance(facet, str) for facet in item['facets'])
                and set(item['facets']) <= {*FACETS, 'species'},
                f'{where}: expect: refuse: facets lists facets of the closed list')
        require(item.get('need', names[0]) in names, f'{where}: expect: refuse: need must name a need')
    named = [*expect['use'], *(item['record'] for item in expect.get('refuse', []))]
    # A table or a list in place of an id cannot be looked up, and stopped the program with the name of a Python error.
    require(all(isinstance(name, str) for name in named),
            f'{where}: expect: use lists the ids of records as text, and record of an item of refuse is one id as '
            'text. Only an item of refuse takes need')
    for name in named:
        require(name in ws.records, f"{where}: expect: there is no record '{name}'")


def load_reviews(ws):
    """Read reviews.csv. A review is bound to a digest; the state of a record is never written in the record."""
    data = ws.read_optional('reviews.csv')
    if data is None:
        return
    rows = list(csv.reader(io.StringIO(sources.decode(data)[0], newline='')))
    require(rows and tuple(rows[0]) == REVIEW, f'reviews.csv: the columns are {", ".join(REVIEW)}')
    known = dict(record=set(ws.records), within={rule_id(r) for r in ws.rules},
                 join={k for k, q in ws.questions.items() if 'join' in q}, package=set(ws.questions))
    for n, cells in enumerate(rows[1:]):
        where = f'reviews.csv: record {n + 2}'
        require(len(cells) == len(REVIEW) and all(c.strip() for c in cells), f'{where}: every cell is filled')
        row = dict(zip(REVIEW, cells, strict=True))
        for key in ('author_family', 'reviewer_family'):
            row[key] = row[key].strip().casefold()  # a difference in typing is not another family
        require(row['kind'] in known and row['id'] in known[row['kind']], f'{where}: the kind or the id is not known')
        require(row['test'] in ws.questions, f'{where}: test names a question')
        require(all(re.fullmatch('[0-9a-f]{64}', row[k]) for k in ('sha256', 'test_output_sha256')),
                f'{where}: a digest is 64 hexadecimal digits')
        require(row['verdict'] in ('accept', 'reject') and is_date(row['date']),
                f'{where}: verdict is accept or reject, and date is a day of the calendar as YYYY-MM-DD')
        require(row['kind'] != 'package' or row['reviewer_family'] == 'person',
                f'{where}: only a person reviews a package')
        ws.reviews.append(row)


def is_date(words):
    """True for a real day in the form YYYY-MM-DD. The latest review wins, so a date must sort as a date."""
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', words):
        return False
    try:
        date.fromisoformat(words)
    except ValueError:
        return False
    return True


def review_state(ws, kind, name, digest):
    """The state that reviews.csv gives to one thing, and the review that gives it.

    An accept by the family of the author is no review. It must not hide a rejection or an approval by another.
    A package is different: a person reads it, and that counts also if the author of the records is a person.
    """
    rows = [r for r in ws.reviews if (r['kind'], r['id']) == (kind, name)
            and (kind == 'package' or r['verdict'] == 'reject' or r['reviewer_family'] != r['author_family'])]
    same = sorted((r for r in rows if r['sha256'] == digest), key=lambda r: (r['date'], r['verdict'] == 'reject'))
    if not same:
        return ('changed after review' if rows else 'proposed'), None
    return ('rejected' if same[-1]['verdict'] == 'reject' else 'approved for internal use'), same[-1]


def counts(ws):
    """What `check` says that it tested."""
    found = dict(sources=len(ws.sources), tables=len(ws.tables),
                 holds=sum(len(pin['hold']) for pin in ws.pins.values()), records=len(ws.records), rules=len(ws.rules),
                 questions=len(ws.questions), reviews=len(ws.reviews))
    return ', '.join(f'{n} {name}' for name, n in found.items())

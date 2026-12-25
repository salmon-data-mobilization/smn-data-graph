"""Write the answer of a question as a Salmon Data Package, with its provenance and reading sheet, and install it."""

import csv
import os
import platform
import shutil
import subprocess
import tempfile
import warnings
from collections import Counter
from fractions import Fraction
from importlib.metadata import version
from itertools import permutations
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import pyoxigraph as ox
from metasalmonpy import (sdp_schema, validate_salmon_datapackage, validate_sdp_reproducibility_manifest,
                          write_salmon_datapackage, write_sdp_reproducibility_manifest)
from metasalmonpy.resource_types import format_number_token, numeric_token_lossy

from question_package import sources
from question_package.choose import GROUPS, NO_COPY, named_rows, rules_of, species_keys, unknown_key
from question_package.sources import blank
from question_package.terms import LIMITS, NOT_TESTED, ROOT, Fault, det, factor, require, sha256_bytes
from question_package.workspace import (KEY, public, record_digest, review_state, rule_id, state_of, stop_at,
                                        translate)

PROVENANCE = 'reproducibility/provenance'
LONGEST_CELL = 100_000
SDK_LICENCES = ('CC-BY-4.0', 'Open Government Licence - Canada', 'MIT')
OWN_TERMS = 'Each source has its own terms: see reproducibility/provenance/sources.csv.'
NOT_READ = 'The first line of README.md says if a person has read this package.'
NO_TERM = 'No term of the closed list states this meaning.'  # the vocabularies can have one
NO_MEASURE = 'The closed list has no shared term for this property and stage.'  # the vocabularies can have one
POPULATION = ['record', 'population', 'species']  # one population of one record: a row of populations.csv
DICTIONARY = ('dataset_id', 'table_id', 'column_name', 'column_label', 'column_description', 'column_role',
              'value_type', 'required', 'unit_label', 'unit_iri', 'term_iri', 'term_type', 'property_iri', 'entity_iri',
              'constraint_iri', 'statistical_modifier_iri')
OUTSIDE = {'not_stated': 'The source does not state it.',
           'stated_outside_the_list': 'The source states a value that the closed list does not have. '
           'See the record in records.json.'}
# What one row is, for a table of a need and for the joined table. The SDP has no shared term for either.
ONE_NUMBER = dict(
    description='One row is one number of one source for one population and year. Do not add the rows: see README.md.',
    observation_unit='one printed number of one source', observation_unit_iri='', primary_key='row_id')
MARKS = ('Copies, overlaps and meanings that differ between rows are marked only in the tables of the two needs. Find '
         'them by the row ids before you fit or add the pairs. An overlap between the left and the right number is '
         'marked in no table: see the overlap rules in README.md.')
ONE_PAIR = dict(description=f'One row is one pair of a left and a right number with the same key. {MARKS}',
                observation_unit='one pair of numbers', observation_unit_iri='', primary_key='unit_id')
ROLES = dict(row_id='identifier', unit_id='identifier', year='temporal')  # every other column starts as an attribute
TEXT = dict(
    row_id='The record and the record number of the source cell behind this number.',
    unit_id='The two row ids of the pair.',
    record='The meaning record that selected this number.',
    source='The source, as sources.csv names it.',
    authority='Who defines the population names of this source.',
    population='The population, as the record names it, with double spaces made single: see keys in records.json.',
    region='The region, as the record names it, with double spaces made single: see keys in records.json.',
    part='The part of the population or year that the row is about.',
    species='The species.',
    year='The year of the row.',
    unit='The unit of the column value.',
    printed_value='The number as the source prints it.',
    printed_unit='The unit in which the source prints the number.',
    source_words='The codes that the source prints for the facets that vary by row.',
    not_stated='What the source does not state for this row (parts of the meaning, the species, the population), or '
    'none.',
    also_counted_in='Other records in this table that count the same fish as this row, or none. Do not add such rows. '
    '"not known": a key of an overlap rule is blank. A row of the other record that it could meet can then say none. '
    'A record in another table of the package is not named here: see the overlap rules in README.md.',
    same_numbers_as='Other series that print the same numbers. "The same cells" are the same column of the source, '
    f'read by two records that differ only in the year or its basis. "{NO_COPY}" does not show that the evidence is '
    f'independent. The words also stand where the test could not run: see "not testable" in populations.csv. '
    'A year in which a series has two rows with the same key is not compared. '
    'Only years in which both numbers are above 20 are counted.',
    source_flag='A flag or comment that the source prints for this row.',
    source_table='The table of the source.',
    source_column='The column of the source table.',
    source_record='The record number in the source table. The header is record 1.',
)
A, IOP = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type', 'https://w3id.org/iadopt/ont/'
DCT, PROV, OWN = 'http://purl.org/dc/terms/', 'http://www.w3.org/ns/prov#', 'urn:question-package:'
MEDIA = {'.json': 'application/json', '.csv': 'text/csv', '.toml': 'application/toml', '.nq': 'application/n-quads'}


def build(ws, result, target):
    """Write the package in a private folder beside the target, read it a second time, and only then install it."""
    target = Path(target).absolute()
    require(not target.exists() and target.parent.is_dir(), 'NEW_PACKAGE must be a new name in a folder that exists')
    inside = [ws.path, *(s['folder'] for s in ws.sources.values())]
    require(not any(target.resolve().is_relative_to(folder) for folder in inside),
            'NEW_PACKAGE must not be inside the workspace or a source folder')
    work = Path(tempfile.mkdtemp(prefix='.question-package-', dir=target.parent))
    try:
        folder = work / 'package'
        tables = {name: data_table(ws, found) for name, found in result['needs'].items()}
        for found in result['needs'].values():
            found['terms'] = value_terms(ws, found)  # the dictionary, the links and the reading sheet all use them
        if result['pairs'] is not None:
            tables['units'] = units_table(result)
        write_sdp(ws, result, tables, folder)
        write_provenance(ws, result, tables, folder)
        second_reading(ws, result, folder)
        os.rename(folder, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {name: len(table) for name, table in tables.items()}


# ---------------------------------------------------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------------------------------------------------


def shown(value):
    """A facet value as a package cell: a value of the closed list, or one of three fixed words.

    A bare `!` is a printed code that the record does not translate. Only a row that is left out can have one, and
    the program does not know if the closed list has its meaning.
    """
    if value == '!':
        return 'no_code_in_the_record'
    return 'not_stated' if value == '?' else 'stated_outside_the_list' if value.startswith('!') else value


def facets_of(ws, found):
    return [f for f in ws.meanings['applies'][found['need']['property']] if f != 'unit']


def source_words(ws, used):
    """The codes that the source prints for the facets that vary by row, as `facet: code`."""
    by_record = {name: ws.records[name]['_']['by_row'] for name in used['record'].unique()}
    words = []
    for column in [c for c in used.columns if c.startswith('code_')]:
        applies = used['record'].map(lambda name, facet=column[5:]: facet in by_record[name]) & used[column].notna()
        words.append([f'{column[5:]}: {code}' if a else None for code, a in zip(used[column], applies, strict=True)])
    return ['; '.join(filter(None, row)) or None for row in zip(*words, strict=True)] if words else None


def data_table(ws, found):
    """One row for each source number, sorted by record and source record, with the trace to its cell."""
    used, facets = found['used'], facets_of(ws, found)
    t = used[['row_id', 'record', 'source', 'authority', 'population', 'region', 'part']].copy()
    t['species'] = used['species'].map(shown)
    t['year'], t['value'], t['unit'] = used['year'].astype('Int64'), used['value'].astype('float64'), used['unit']
    t['printed_value'], t['printed_unit'] = used['printed'], used['printed_unit']
    for facet in facets:
        if used[f'm_{facet}'].nunique() > 1 or used[f'm_{facet}'].eq('?').any():
            t[facet] = used[f'm_{facet}'].map(shown)
    t['source_words'] = source_words(ws, used)
    unknown = used[[f'm_{f}' for f in facets]].eq('?').assign(
        species=used['species'].eq('?'), population=used['population'].isna()).to_numpy()
    kinds, which = np.unique(unknown, axis=0, return_inverse=True)
    names = [*facets, 'species', 'population']
    texts = ['; '.join(f for f, u in zip(names, kind, strict=True) if u) or 'none' for kind in kinds]
    t['not_stated'] = np.array(texts, dtype=object)[which.ravel()]
    if used['also_counted_in'].ne('none').any():
        t['also_counted_in'] = used['also_counted_in']
    t['same_numbers_as'], t['source_flag'] = used['same_numbers_as'], used['flag']
    tables = {name: ws.records[name] for name in used['record'].unique()}
    t['source_table'] = used['record'].map(lambda name: tables[name]['table'])
    t['source_column'] = used['record'].map(lambda name: tables[name]['column'])
    t['source_record'] = used['source_record'].astype('Int64')
    for column in ('region', 'part', 'source_flag', 'source_words'):
        if t[column].isna().all():
            del t[column]
    require(t['row_id'].is_unique, 'a row id occurs two times')
    # The validator of the package refuses some numbers of 16 digits or more: one just below a power of ten, such as
    # 99.99999999999999, and a whole number of 29 digits or more. The fault must name the record and its record
    # numbers here: the validator names the value, which is never printed.
    refused = [numeric_token_lossy(format_number_token(value)) for value in t['value']]
    for name, part in t[refused].groupby('record'):
        stop_at(tables[name]['_']['where'], 'the package cannot hold the value in the unit of the question (its '
                'validator refuses some numbers of 16 digits or more; take the rows out with leave_out)',
                part['source_record'], [True] * len(part))
    return t.reset_index(drop=True)


def units_table(result):
    """The joined table: one row for each pair of a left and a right number."""
    join = result['question']['join']
    left, right = (result['needs'][join[side]]['used'] for side in ('left', 'right'))
    rows = []
    for i, j in result['pairs']:
        a, b = left.loc[i], right.loc[j]
        row = dict(unit_id=f'{a["row_id"]}+{b["row_id"]}', authority=a['authority'], population=a['population'],
                   species=shown(a['species']), year=a['year'])
        for name, side, facets in ((join['left'], a, left), (join['right'], b, right)):
            unknown = [c[2:] for c in facets.columns if c.startswith('m_') and side[c] == '?']
            unknown += ['species'] if side['species'] == '?' else []
            row |= {name: side['value'], f'{name}_row_id': side['row_id'], f'{name}_source': side['source'],
                    f'{name}_not_stated': '; '.join(unknown) or 'none',
                    f'{name}_flag': None if blank(side['flag']) else side['flag']}
            if facets['part'].notna().any():
                row[f'{name}_part'] = None if blank(side['part']) else side['part']
        rows.append(row)
    t = pd.DataFrame(rows).sort_values('unit_id').reset_index(drop=True)
    t['year'] = t['year'].astype('Int64')
    order = ['unit_id', 'authority', 'population', 'species', 'year', join['left'], join['right']]
    return t[order + [c for c in t.columns if c not in order]]


def in_words(m, facet, value):
    """A facet value for a reader: the label of the closed list, or the words of the record for what the list lacks."""
    if value == '?':
        return 'not stated'
    return f'the record says "{value[1:]}"' if value.startswith('!') else m[facet][value]['label']


def value_terms(ws, found):
    """The term cells of the value column, and the sentence that says what the numbers are.

    The sentence names each limit of the rows, also if a shared term is written: a reader must not need the definition
    of the term to learn that jacks are not counted. A shared term is written only if every row has the limits that
    the term states and no other limit. If not, the cells stay blank and the sentence names the nearest term.
    """
    m, need, used = ws.meanings, found['need'], found['used']
    unit = m['unit'][used['unit'].iloc[0]]
    cells = dict(unit_label=unit['label'], unit_iri=unit['term'] if unit.get('fit') == 'same' else '')
    # How the numbers were made is no limit of what they count. The reading sheet has a line of its own for it.
    values = {f: sorted(set(used[f'm_{f}'])) for f in facets_of(ws, found) if f != 'made_by'}
    measure = next((x for x in m['measure'] if x['property'] == need['property'] and [x['stage']] == values['stage']),
                   None)
    says = measure['says'] if measure else {}
    limits = [f'{f}: {in_words(m, f, v)}{" (some rows)" if len(stated) > 1 else ""}' for f, stated in values.items()
              for v in stated if f in says or not m[f].get(v, {}).get('all')]
    parts = used['part'].notna().any()
    if parts:
        limits.append('part: a row can be only a part of the population or year, see the column part')
    text = f'{m["property"][need["property"]]["label"]}, in {unit["label"]}, with {"; ".join(limits)}.'
    # A limit that the term states must be the limit of the rows: "adults" is not "adults and jacks". A limit that the
    # term does not state must be no limit at all, for example both sexes.
    values['unit'] = [used['unit'].iloc[0]]
    fits = measure and not parts and all(v == says[f] if f in says else m[f].get(v, {}).get('all')
                                         for f in {*LIMITS, *says} & values.keys() for v in values[f])
    if not fits:
        nearest = (f' The nearest term of the list, {measure["term"]}, does not mean the same: do not join on it.'
                   if measure else '')
        listed = any(x['property'] == need['property'] and x['stage'] in values['stage'] for x in m['measure'])
        text = f'{NO_TERM if listed else NO_MEASURE} It is: {text}{nearest}'
        return dict(cells, column_role='attribute', column_description=text)
    single = {f: m[f].get(v[0], {}) for f, v in values.items() if len(v) == 1}
    terms = {f: entry['term'] for f, entry in single.items() if entry.get('fit') == 'same'}
    return dict(cells, column_role='measurement', column_description=text[0].upper() + text[1:],
                term_iri=measure['term'], term_type=ws.vocabulary.term_type(measure['term']),
                property_iri=measure['characteristic'], entity_iri=measure['entity'],
                constraint_iri=';'.join(terms[f] for f in ('stage', 'year_basis') if f in terms),
                statistical_modifier_iri=terms.get('statistic', ''))


def value_type(table, column):
    """The SDP type of a column: a year and a record number are whole, a value is a number, all else is text."""
    if column in ('year', 'source_record'):
        return 'integer'
    return 'number' if str(table[column].dtype) == 'float64' else 'string'


def dictionary(ws, result, tables):
    """The column dictionary and the code lists. Only the 16 columns of the SDP dictionary are written."""
    qid, rows, codes = result['question']['id'], [], []
    for name, table in tables.items():
        found = result['needs'].get(name)  # None for the joined table
        coded = [*facets_of(ws, found), 'species'] if found else []
        for column in table.columns:
            label = column.replace('_', ' ')
            entry = dict.fromkeys(DICTIONARY, '') | dict(
                dataset_id=qid, table_id=name, column_name=column, column_label=label, required=False,
                value_type=value_type(table, column), column_role=ROLES.get(column, 'attribute'),
                column_description=TEXT.get(column, f'{label} of the joined table: see the table of that need.'))
            if found and column == 'year':
                bases = sorted(set(found['used']['m_year_basis']))
                entry['column_description'] += f' Year basis: {", ".join(map(shown, bases))}.'
            if found and column == 'value':
                entry.update(found['terms'])
            if column in coded:
                words = f'The {column} of the row, in the words of the closed list.'
                entry.update(column_role='categorical', column_description=TEXT.get(column, words))
                for value in sorted(set(table[column])):
                    listed = ws.meanings[column].get(value, {})
                    term = listed['term'] if listed.get('fit') == 'same' else ''
                    codes.append(dict(
                        dataset_id=qid, table_id=name, column_name=column, code_value=value,
                        code_label=listed.get('label', value.replace('_', ' ')),
                        code_description=OUTSIDE.get(value, listed.get('label', '')),
                        term_iri=term, term_type=term and ws.vocabulary.term_type(term)))
            if not found and column in result['needs']:
                entry['value_type'] = 'number'
                entry['column_description'] = f'The value of the row of the table {column} that {column}_row_id names.'
            rows.append(entry)
    return pd.DataFrame(rows, columns=list(DICTIONARY)), pd.DataFrame(codes) if codes else None


def write_sdp(ws, result, tables, folder):
    """Write the package with the SDK, from its own copy of the schema, so that a build needs no network."""
    question, qid = result['question'], result['question']['id']
    for name, table in tables.items():
        for column in table.columns:
            if table[column].dtype == object or str(table[column].dtype) in ('str', 'string'):
                require(not table[column].astype('string').str.len().gt(LONGEST_CELL).any(),
                        f'{name}: a cell of {column} is longer than 100,000 characters')
    used = used_sources(ws, result)
    quoted = [ws.sources[ws.records[name]['source']] for name in named_records(result)]  # the package has their words
    licences = {source['license'] for source in quoted}
    confirmed = all(source['redistribution'] == 'confirmed' for source in quoted)
    licence = next(iter(licences)) if confirmed and len(licences) == 1 and licences <= set(SDK_LICENCES) else ''
    years = pd.concat([t['year'] for t in tables.values()])
    dataset = dict(
        dataset_id=qid, title=question['ask'],
        description=f'{question["ask"]} {NOT_READ} Read README.md before you use a number. Local use only.',
        creator=ws.package['creator'], contact_name=ws.package['contact_name'],
        contact_email=ws.package['contact_email'], license=licence,
        temporal_start=str(int(years.min())), temporal_end=str(int(years.max())),
        source_citation='; '.join(ws.sources[s]['citation'] for s in used),
        provenance_note=('' if licence else OWN_TERMS + ' ')
        + 'The trace of every number is in reproducibility/provenance/.')
    meta = [dict(dataset_id=qid, table_id=name, file_name=f'data/{name}.csv', table_label=name.replace('_', ' '),
                 **(ONE_NUMBER if name in result['needs'] else ONE_PAIR)) for name in tables]
    columns, codes = dictionary(ws, result, tables)
    sdp_schema.set_sdp_schema_source('vendored')
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        try:
            write_salmon_datapackage(tables, pd.DataFrame([dataset]), pd.DataFrame(meta), columns, codes,
                                     path=str(folder))
        except (ValueError, Warning) as error:
            raise Fault(f'the package writer refused the package ({type(error).__name__})') from None


def used_sources(ws, result):
    return sorted({s for found in result['needs'].values() for s in found['used']['source'].unique()})


def shown_records(result):
    """The records that records.json has in full: all that are not refused, and all that the question names to refuse.

    A person can only judge a contradiction with both sides. So a record that lost all its rows is here too, and so is
    the other side, also if it is refused or no need reads it.
    """
    decisions = [d for found in result['needs'].values() for d in found['decisions']]
    return sorted({d['record'] for d in decisions if d['verdict'] != 'refused'}
                  | {record for d in decisions for record, _ in d.get('against', [])}
                  | {item['record'] for item in result['question']['expect'].get('refuse', [])})


def named_records(result):
    """The records of records.json, and those that the package names as a copy: sources.csv says who they are."""
    return sorted({*shown_records(result)}.union(*(found['near'] for found in result['needs'].values())))


# ---------------------------------------------------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------------------------------------------------


def ranges(years):
    """Years as ranges, for example 1990-1995, 1998."""
    years, out = sorted({int(y) for y in years if not blank(y)}), []
    for y in years:
        if out and out[-1][1] == y - 1:
            out[-1][1] = y
        else:
            out.append([y, y])
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in out)


def left_out(ws, result):
    """What the package leaves out and why. A closed row gives only a count for its hold: no population and no year."""
    # The holds of each table that the package names: of a judged record, of a copy or a contradiction, and of a rule.
    out, ruled = [], [name for rule in rules_of(ws, result) for name in (*rule['part'], rule['whole'])]
    tables = {ws.records[name]['_']['table'] for name in ruled}

    def add(need, record, population, species, reason, rows):
        population = '' if blank(population) else population
        out.append([need, record, population, shown(species), reason, len(rows), ranges(rows['year'])])

    for name, found in result['needs'].items():
        tables |= {ws.records[record]['_']['table'] for record in found['near']}
        rest = found['rows'][found['rows']['group'] != 'used']
        kinds = rest.groupby([*POPULATION, 'group', 'why'], dropna=False)
        for (record, population, species, group, why), part in kinds:
            add(name, record, population, species, why or group, part)
        for d in found['decisions']:
            tables.add(ws.records[d['record']]['_']['table'])
            if d['verdict'] == 'refused':
                add(name, d['record'], '', '', f'refused: {d["reason"]}', d['frame'])
    if result['pairs'] is not None:
        join = result['question']['join']
        for side, place in (('left', 0), ('right', 1)):
            used, paired = result['needs'][join[side]]['used'], {pair[place] for pair in result['pairs']}
            for (record, population, species), part in used[~used.index.isin(paired)].groupby(POPULATION, dropna=False):
                add(join[side], record, population, species, 'no partner in the joined table', part)
    # The open columns are named, because a closed row can still give the number of an open column to the package.
    holds = [['', '', '', '', f'closed by hold {hold["id"]} (columns that stay open: '
              f'{", ".join(hold["open_columns"]) or "none"}): {hold["why"]}', hold['rows'], '']
             for table in tables for hold in table.holds]
    return sorted(out) + sorted(holds)


def populations(ws, result):
    """Each population of the package: its years, the copies that the number test found, and what changes."""
    out, tested = [], ws.twins['tested']
    for name, found in result['needs'].items():
        for (record, population, species), part in found['used'].groupby(POPULATION, dropna=False):
            series = {(record, population, p, species) for p in part['part'].fillna('')}
            copies = sorted(set().union(*part['copies']))
            # Age classes with few fish are often not testable: the cell names them, or it would say too much.
            blind = sorted(one[2] or 'rows without a part' for one in series - tested - {*ws.twins['names']})
            out.append(dict(
                need=name, record=record, population='' if blank(population) else population, species=shown(species),
                first_year=int(part['year'].min()), last_year=int(part['year'].max()), years=part['year'].nunique(),
                copies_found=('; '.join(copies) or (NO_COPY if series & tested else 'not testable'))
                + (f'; not testable: {", ".join(blind)}' if 0 < len(blind) < len(series) else
                   '; not testable' if blind and copies else ''),
                changes_between_years=changes_between_years(part, facets_of(ws, found))))
    return sorted(out, key=lambda row: [str(row[key]) for key in ('need', 'record', 'population', 'species')])


def changes_between_years(part, facets):
    """What changes between the years of one population, in the fixed words of the reading sheet.

    A facet changes if two years state different sets of values. Values that differ inside each year in the same
    way (both sexes in every year) are no change. A facet that some row does not state is not known, because
    nobody can say that it stayed the same. The same holds for words outside the closed list ("!words"): the
    program cannot compare them, and such words often say that the method changed.
    """
    if part['year'].nunique() == 1:
        return 'one year only'
    changes, unknown, steady = [], [], []
    for facet in facets:
        values = part[f'm_{facet}']
        stated = values[values.ne('?')]
        # Most facets have one value in all rows. Only the others need the costly comparison of the years.
        changed = stated.nunique() > 1 and len({frozenset(group) for _, group in stated.groupby(part['year'])}) > 1
        not_known = values.str.startswith(('?', '!')).any()
        if changed:
            changes.append(facet)
        if not_known:
            unknown.append(facet)
        if not changed and not not_known:
            steady.append(facet)
    texts = (('changes', changes), ('not known', unknown), ('no change found in', steady))
    return '; '.join(f'{words}: {", ".join(names)}' for words, names in texts if names)


def program_commit():
    """The commit of the program, with -dirty if its folder has changes that are not committed."""

    def git(*arguments):
        return subprocess.run(['git', '-C', str(ROOT), *arguments], capture_output=True, encoding='utf-8', check=False)

    head = git('rev-parse', 'HEAD')
    if head.returncode:
        return 'unknown'
    changed = git('status', '--porcelain', '--', 'question_package').stdout.strip()
    return head.stdout.strip() + ('-dirty' if changed else '')


def links(ws, result):
    """Question, package, tables, records and variables as RDF. No measured number and no population goes here."""
    qid, graph, quads = result['question']['id'], ox.NamedNode(f'{OWN}graph:{result["question"]["id"]}'), []

    def node(kind, name):
        return ox.NamedNode(f'{OWN}{kind}:{quote(name, safe="/")}')

    def add(subject, predicate, value):
        value = value if isinstance(value, ox.NamedNode) else ox.Literal(str(value))
        quads.append(ox.Quad(subject, ox.NamedNode(predicate), value, graph))

    question, package = node('question', qid), node('package', qid)
    add(question, A, ox.NamedNode(f'{OWN}Question'))
    add(question, f'{DCT}description', result['question']['ask'])
    add(package, A, ox.NamedNode(f'{OWN}Package'))
    add(package, f'{PROV}wasDerivedFrom', question)
    for name, found in result['needs'].items():
        for d in found['decisions']:
            record, entry = node('record', d['record']), ws.records[d['record']]
            table = node('table', entry['_']['table'].id)
            add(record, A, ox.NamedNode(f'{OWN}MeaningRecord'))
            add(record, f'{DCT}identifier', d['digest'])
            add(record, f'{PROV}wasDerivedFrom', table)
            add(table, f'{DCT}identifier', entry['_']['table'].sha256)
            if d.get('used'):
                add(package, f'{PROV}wasDerivedFrom', record)
                add(package, f'{PROV}wasDerivedFrom', table)
            if d['verdict'] == 'refused':
                add(record, f'{OWN}refusedFor', f'{qid}/{name}: {d["reason"]}')
        cells, variable = found['terms'], node('variable', f'{qid}/{name}')
        add(variable, A, ox.NamedNode(f'{IOP}Variable'))
        add(variable, f'{DCT}description', cells['column_description'])
        add(package, f'{DCT}hasPart', variable)
        if cells['column_role'] == 'measurement':
            add(variable, f'{DCT}conformsTo', ox.NamedNode(cells['term_iri']))
            add(variable, f'{IOP}hasProperty', ox.NamedNode(cells['property_iri']))
            add(variable, f'{IOP}hasObjectOfInterest', ox.NamedNode(cells['entity_iri']))
            for term in filter(None, cells['constraint_iri'].split(';')):
                add(variable, f'{IOP}hasConstraint', ox.NamedNode(term))
            if cells['statistical_modifier_iri']:
                add(variable, f'{IOP}hasStatisticalModifier', ox.NamedNode(cells['statistical_modifier_iri']))
    return det.nquads_bytes(quads)


def write_rows(file, rows):
    """Write rows that are dicts with the same keys. The keys are the header: no value stands under a wrong name."""
    det.write_csv(file, list(rows[0]), [list(row.values()) for row in rows])


def write_provenance(ws, result, tables, folder):
    """Write the trace, the reading sheet and the manifest, then let the SDK check the whole package."""
    question, out = result['question'], folder / PROVENANCE
    out.mkdir(parents=True)
    (out / 'question.toml').write_text(question['_']['text'], encoding='utf-8')
    decisions = [d for found in result['needs'].values() for d in found['decisions']]
    records = []
    for name in shown_records(result):
        digest = record_digest(ws, ws.records[name])
        state = review_state(ws, 'record', name, digest)[0]
        records.append(dict(public(ws.records[name]), sha256=digest, review=state))
    det.write_json(out / 'records.json', records)
    rows, used = [], {ws.records[d['record']]['_']['table'] for d in decisions if d.get('used')}
    for table in sorted({ws.records[name]['_']['table'] for name in named_records(result)},
                        key=lambda t: (t.source, t.name)):
        source = ws.sources[table.source]
        documents = '; '.join(f'{entry["file"]} {entry["sha256"]}' for _, entry in sorted(source['documents'].items()))
        rows.append(dict(
            source=table.source, table=table.name, gives_rows='yes' if table in used else 'no',
            title=source['title'], publisher=source['publisher'],
            citation=source['citation'], landing_page=source['landing_page'], licence=source['license'],
            redistribution=source['redistribution'], file_name=table.file, sha256=table.sha256,
            publisher_file=table.publisher_file, documents=documents))
    write_rows(out / 'sources.csv', rows)
    groups = [g.replace(' ', '_') for g in ('open rows', *GROUPS)]
    det.write_csv(
        out / 'decisions.csv', ['need', 'record', 'verdict', 'reason', *groups, 'refused'],
        sorted([d['need'], d['record'], d['verdict'], d['reason'], *(d.get(g, 0) for g in groups), d['refused']]
               for d in decisions))
    left = left_out(ws, result)
    det.write_csv(out / 'left_out.csv', ['need', 'record', 'population', 'species', 'reason', 'rows', 'years'], left)
    write_rows(out / 'populations.csv', populations(ws, result))
    (out / 'links.nq').write_bytes(links(ws, result))
    data = {f'data/{name}.csv': det.sha256_file(folder / 'data' / f'{name}.csv') for name in tables}
    review_digest = data_digest(data, question, decisions)
    (folder / 'README.md').write_text(reading_sheet(ws, result, tables, review_digest, left), encoding='utf-8')
    det.write_json(
        out / 'build.json',
        dict(
            program_commit=program_commit(),
            question=question['id'],
            data_sha256=data,
            data_review_sha256=review_digest,
            readme_sha256=det.sha256_file(folder / 'README.md'),
            vocabularies=ws.vocabulary.sources,
            libraries={name: version(name) for name in ('duckdb', 'pandas', 'pyoxigraph', 'metasalmonpy')}
            | {'python': platform.python_version()},
            sha256=dict(question=question['_']['sha256'], closed_list=ws.meanings['sha256'], holds=ws.holds_sha256,
                        relations=ws.optional['relations.toml'], reviews=ws.optional['reviews.csv']),
            not_tested=[
                NOT_TESTED,
                'The second reading compares the row id, the printed value, the value in its unit, the year, the '
                'population and the species with the source file, and in the joined table the ids and the two values. '
                'The other columns come from the record or from the first reading and are not compared.',
                'A key that is an expression (sql:) is not computed again in the second reading.',
                'test_output_sha256 in reviews.csv is checked for its form only.',
            ],
        ),
    )
    for file in sorted(out.iterdir()):
        if file.suffix == '.csv':
            with file.open(encoding='utf-8', newline='') as handle:
                require(all(len(cell) <= LONGEST_CELL for row in csv.reader(handle) for cell in row),
                        f'{file.name}: a cell is longer than 100,000 characters')
    files = [dict(path=f'{PROVENANCE}/{f.name}', role='provenance', media_type=MEDIA[f.suffix])
             for f in sorted(out.iterdir())]
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        try:
            write_sdp_reproducibility_manifest(folder, pd.DataFrame(files))
            require(validate_sdp_reproducibility_manifest(folder), 'the reproducibility manifest is not valid')
            validate_salmon_datapackage(folder, require_iris=False)
        except (ValueError, Warning) as error:
            raise Fault(f'the package validator refused the package ({type(error).__name__})') from None


# ---------------------------------------------------------------------------------------------------------------------
# The reading sheet
# ---------------------------------------------------------------------------------------------------------------------


def data_digest(data, question, decisions):
    """The digest that the reading of a package is bound to: the reading counts for these numbers with this meaning.

    A part of the meaning that is the same in all rows (the sex, the statistic) is in no data file. It is in the
    digest of the record, so the records are a part of this digest. A person can compute it again. Write these
    lines to a file, each as `sha256sum` prints it (the digest, two spaces, the name, a line feed):

    1. one line for each file in `data/`, in the order of the names, for example `DIGEST  data/spawners.csv`;
    2. the line of `reproducibility/provenance/question.toml`, which is a copy of the question file;
    3. one line `DIGEST  record ID` for each record that gives a row to a data table, in the order of the ids,
       with the digest that records.json has as `sha256` for this record.

    The SHA-256 of this file is the digest. build.json has it as data_review_sha256.
    """
    lines = sorted(data.items()) + [(f'{PROVENANCE}/question.toml', question['_']['sha256'])]
    lines += sorted({(f'record {d["record"]}', d['digest']) for d in decisions if d.get('used')})
    return sha256_bytes(''.join(f'{digest}  {name}\n' for name, digest in lines).encode('utf-8'))


def capped(lines, limit, file):
    """The first lines of a list that can be long. The rest is in a CSV file, so that the sheet stays short."""
    return lines[:limit] + ([f'- and {len(lines) - limit} more: see {file}'] if len(lines) > limit else [])


def top(counter, limit=8):
    """The most frequent entries of a count as one text, in a fixed order, and how many more there are."""
    items = sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))
    more = [f'and {len(items) - limit} more: see the CSV files'] if len(items) > limit else []
    return '; '.join([f'{name}: {n} rows' for name, n in items[:limit]] + more)


def two_tables(ws, result, rule):
    """The sentences for two tables, one with the part and one with the whole: a rule works inside one table.

    They stand only for used rows that meet by the keys of the rule, or that can meet because a key is blank. The keys
    do not have the sex, the origin or the fishery of a row, so nobody knows for sure that the rows are the same fish.
    A row of the part that has its whole in its own table has its mark there.
    """
    whole, out = rule['whole'], []

    def keys(found, part, name):
        rows = found['used'][found['used']['record'] == name]
        rows = species_keys(ws, rule, part, named_rows(rule, name, rows))[rule['on']]
        return {tuple(None if blank(key) else key for key in row) for row in rows.itertuples(index=False, name=None)}

    for (one, near), (other, far) in permutations(result['needs'].items(), 2):
        meet, unknown = [], []
        for part in sorted(rule['part']):
            mine, own, others = keys(near, part, part), keys(near, part, whole), keys(far, part, whole)
            both = {key for key in mine & others if None not in key}
            if both - own:
                meet.append(part)
            # Two blank keys are no pair: a blank whole in its own table does not say that a row of the part has a mark.
            rest = mine - {key for key in own if None not in key}
            dark = {key for key in (rest | others) - both if any(map(unknown_key, rule['on'], key))}
            if rest and others and dark:
                unknown.append(part)
        if meet:
            out.append(f' Table {one} has rows of {" and ".join(meet)}, and table {other} has rows of {whole} for the '
                       'same keys. Between these two tables this rule marks nothing and compares no sums: they can '
                       'count the same fish.')
        if unknown:
            out.append(f' Some rows of {" and ".join(unknown)} in table {one}, or of {whole} in table {other}, have a '
                       'blank key of this rule. For them the program cannot tell.')
    return ''.join(out)


def table_sheet(ws, found, table):
    """The part of the reading sheet for the table of one need."""
    used, cells = found['used'], found['terms']
    # Two species in one river are two populations, as in populations.csv.
    names = zip(used['population'], used['species'], strict=True)
    used = used.assign(population=[None if blank(name) else (name, species) for name, species in names])

    def rows_of_each(facet):
        """Rows for each value, in the word that the table has, or in the words of the source if no list has them."""
        listed = ws.meanings[facet]
        return top(Counter(v if v in listed else in_words(ws.meanings, facet, v) for v in used[f'm_{facet}']))

    out = [
        f'## Table {found["need"]["name"]}: {len(used)} rows',
        '',
        'One row is one number that one source prints for one population and year'
        + (', or for a part of them.' if 'part' in table else '.'),
        f'The value: {cells["column_description"]}',
        '',
        '**Do not add the rows.** Sources can count the same fish, at different levels and as copies of one '
        'another.',
        f'Rows of each level and source: {top(Counter(used["m_level"].map(shown) + ", " + used["source"]))}.',
    ]
    if 'also_counted_in' in table:
        also = int(table['also_counted_in'].str.contains('/').sum())  # the id of a record has a slash
        if also:
            out.append(f'{also} rows are also counted in another record: see the column also_counted_in.')
        unknown = int(table['also_counted_in'].str.contains('not known').sum())
        if unknown:
            out.append(f'For {unknown} rows the program cannot tell, because a key of an overlap rule is blank. '
                       'Rows of the other record that they could meet can say none.')
    twins = int(table['same_numbers_as'].ne(NO_COPY).sum())
    if twins:
        out.append(f'{twins} rows are in a series that another series repeats, in full or in part. Do not count them '
                   'as independent evidence. See populations.csv for the years that agree, or for the record that '
                   'reads the same cells.')
    out += ['', 'Sources used (the first 12; all are in decisions.csv):']
    reviews = {d['record']: d['review'] for d in found['decisions']}
    for record, part in list(used.groupby('record'))[:12]:
        entry, zeros = ws.records[record], int(part['value'].eq(0).sum())
        out.append(f'- {record} ({reviews[record]}): {len(part)} rows, {part["population"].nunique()} populations, '
                   f'{int(part["year"].min())} to {int(part["year"].max())}, {zeros} zero values. '
                   f'One row: {entry["row"]}')
        out += [f'  - Warning: {warning}' for warning in entry.get('warnings', [])]
        repeats = int(part.duplicated(KEY, keep=False).sum())
        if repeats:
            out.append(f'  - {repeats} rows repeat the key of population, species, year and part.')
    refused = [f'- {d["record"]}: {d["reason"]}' for d in found['decisions'] if d['verdict'] == 'refused']
    out += ['', 'Sources refused:', *(capped(refused, 12, 'decisions.csv') or ['- none'])]
    rest = found['rows'][found['rows']['group'] != 'used']
    unused = [f'- {d["record"]}: {d["verdict"]}: '
              + (d['reason'] or top(Counter(rest['group'][rest['record'] == d['record']])))
              for d in found['decisions'] if d['verdict'] != 'refused' and not d.get('used')]
    if unused:
        out += ['', 'Sources with no row in this table:', *capped(unused, 12, 'decisions.csv')]
    gaps = Counter(f for cell in table['not_stated'] if cell != 'none' for f in cell.split('; '))
    out += ['', f'Not stated by the source: {top(gaps) or "nothing"}.']
    if 'm_scale' in used:
        out.append(f'Scale of the rows: {rows_of_each("scale")}. '
                   'A relative row shows change in one place only. It is not a number of fish.')
    if 'm_made_by' in used:
        out.append(f'How the numbers were made: {rows_of_each("made_by")}.')
    out.append(f'Left out of the records that are not refused: {top(Counter(rest["group"])) or "no open row"}. '
               'See left_out.csv, which also has the rows of the refused records.')
    # The names are counted inside each source: two sources can name the same fish in different words. For the warning
    # the names of each year are compared, and not their number: a set of the same size can have other populations.
    decades = used.assign(decade=(used['year'].astype(int) // 10) * 10).groupby(['source', 'decade'])['population']
    counts = [f'{source}: ' + '; '.join(f'{decade}s: {n}' for (_, decade), n in part.items())
              for source, part in decades.nunique().groupby(level='source')]
    out.append('Populations in each decade, for each source (two sources can name the same fish): '
               + '. '.join(counts) + '.')
    if used['species'].eq('?').any():
        out.append('In each number of populations, a species that the source does not state counts as one more '
                   'species.')
    by_year = used.groupby(['source', 'year'])['population'].agg(lambda part: frozenset(part.dropna()))
    changes = by_year.groupby(level='source').nunique().gt(1).any()
    years = used.groupby('source')['year'].transform('nunique')
    dark = ((used['population'].isna() | used['species'].eq('?')) & years.gt(1)).any()
    said = [words for test, words in ((changes, 'changes over time'), (dark, 'is not known in some years')) if test]
    if said:
        out.append(f'The set of populations {", or ".join(said)}. '
                   'Do not add or average over populations by year without a fixed set.')
    if 'source_flag' in table:
        flags = Counter(flag if len(flag) <= 80 else f'{flag[:80]}…' for flag in table['source_flag'].dropna())
        out.append('Most frequent source flags (cut to 80 characters; the full text is in the column source_flag): '
                   f'{top(flags, 5)}.')
    if cells['column_role'] != 'measurement':
        out.append('This table has a meaning without a shared term: see the value above.')
    return [*out, '']


def silent_pairs(units):
    """The sentence of the reading sheet for pairs of two rows whose species the source does not state."""
    silent = int(units['species'].eq('not_stated').sum())
    if not silent:
        return []
    return [f'Pairs in which the source does not state the species of the two rows: {silent}. They are paired by '
            'authority, population and year alone: check that both rows are about the same species.']


def reading_sheet(ws, result, tables, review_digest, left):
    """README.md: what a person who knows the fish must read before a study uses a number.

    Long lists stay in the CSV files.
    """
    question, qid = result['question'], result['question']['id']
    review = review_state(ws, 'package', qid, review_digest)[1]
    first = 'No person has read this package.'
    if review:
        first = f'{review["reviewer"]} read this package on {review["date"]}: {review["verdict"]}.'
    out = [first, '', f'# {qid}', '', f'Question: {question["ask"]}', '']
    for name, found in result['needs'].items():
        out += table_sheet(ws, found, tables[name])
    if 'units' in tables:
        join = question['join']
        out += [
            f'## Table units: {len(tables["units"])} rows',
            '',
            f'Each row pairs a number of {join["left"]} with a number of {join["right"]}.',
            f'Assumption: {join["assumption"]}',
            f'Review state of the join: {state_of(ws, "join", qid, join)}.',
            *([] if join['same_source'] else ['A left number stands one time for each source of its right number.']),
            'A row without a partner is in left_out.csv.',
            *silent_pairs(tables['units']),
            MARKS,
            '',
        ]
    holds = [f'- {row[5]} rows: {row[4]}' for row in left if row[4].startswith('closed by hold')]
    none = ['- No hold closes a row of a table that this package names.']
    out += ['## Rows with closed cells', '', *(capped(holds, 12, 'left_out.csv') or none)]
    partly = ' Only partly: some fish of the part can be outside the whole, and the sums were not compared.'
    rules = [f'- {rule_id(rule)} ({state_of(ws, "within", rule_id(rule), rule)}): {rule["why"]}'
             + (partly if rule.get('partly') else '') + two_tables(ws, result, rule) for rule in rules_of(ws, result)]
    out += ['', '## Overlap rules that name these records', '', *(rules or ['- none'])]
    contradicted = any(found['rows']['group'].eq('contradicted').any() for found in result['needs'].values())
    parts = Counter(record for found in result['needs'].values() if len(found['used'])
                    for record in found['used'].loc[found['used']['whole_in_doubt'], 'record'])
    out += [
        '',
        '## What a person must check',
        '',
        *(['- Two sources print the same numbers with different meanings. Decide which meaning is right, or leave '
           'both out: see left_out.csv.'] if contradicted else []),
        *([f'- An overlap rule puts rows of the table inside a series that is left out for this cause: {top(parts)}. '
           'These rows are not left out: decide for them also.'] if parts else []),
        '- Is the level right for the question?',
        '- Is the meaning of each source right? Read records.json.',
        '- Which one source will the study use for each population?',
        '- Does a printed zero mean that no fish were there, or that nobody looked?',
        '- No row does not mean no fish.',
        '',
        f'Checked with metasalmonpy {version("metasalmonpy")}: validate_salmon_datapackage(require_iris=False), '
        'warnings as errors.',
        f'Repeat the build: python -m question_package build WORKSPACE {qid} NEW_PACKAGE --trusted-holds-sha256 DIGEST'
        + (' --vocabulary snapshot' if ws.vocabulary.mode == 'snapshot' else ''),
        '',
        'Local use only.',
    ]
    return '\n'.join(out) + '\n'


# ---------------------------------------------------------------------------------------------------------------------
# The second reading
# ---------------------------------------------------------------------------------------------------------------------


def read_csv(file):
    with file.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def second_reading(ws, result, folder):
    """Compare every row of the package with the source file, read by another reader. Any difference stops the build."""
    again, written = {}, {}
    for name, found in result['needs'].items():
        written[name] = rows = read_csv(folder / 'data' / f'{name}.csv')
        require(sorted(r['row_id'] for r in rows) == sorted(found['used']['row_id']),
                f'second reading: {name}: the rows are not the expected rows')
        for row in rows:
            record = ws.records[row['record']]
            table = record['_']['table']
            if table.id not in again:
                frame = sources.second_read(table)
                again[table.id] = {column: frame[column].tolist() for column in table.frame.columns if column in frame}
            require(row['row_id'] == f'{row["record"]}#{row["source_record"]}',
                    f'second reading: {name}: a row id does not name its cell')
            differences = compare(ws, record, row, again[table.id], int(row['source_record']) - 2)
            require(not differences,
                    f'second reading: {name}: record {row["source_record"]} of {table.id} differs in '
                    f'{", ".join(differences)}')
    if result['pairs'] is not None:
        check_units(result['question'], written, read_csv(folder / 'data' / 'units.csv'))


def compare(ws, record, row, source, place):
    """The fields of one package row that the source, read again, does not confirm."""

    def cell(column):
        value = source[column][place]
        return '' if blank(value) else value

    def key(name):
        """A key as the source prints it. None for an expression: it is not computed again (build.json says so)."""
        value = record['keys'][name]
        if value.startswith('sql:'):
            return None
        if value.startswith('='):
            return value[1:]
        return '' if value == '?' else cell(value)

    differences, printed = [], cell(record['column'])
    if printed != row['printed_value']:
        differences.append('printed_value')
    number = sources.number(sources.clean(printed))
    by = factor(ws.meanings, record['means']['unit'], row['unit'])
    if number is None or by is None or float(Fraction(number) * Fraction(by)) != float(row['value']):
        differences.append('value')
    year, population, species = key('year'), key('population'), key('species')
    if year is not None and str(sources.year(sources.clean(year))) != row['year']:
        differences.append('year')
    if population is not None and (sources.clean(population) or '') != row['population']:
        differences.append('population')
    if species is not None:
        found = translate(ws, record, 'species', sources.clean(species))
        if found is None or shown(found) != row['species']:
            differences.append('species')
    return differences


def check_units(question, written, units):
    """Compute the joined table again from the data tables of the package, and compare."""
    join = question['join']
    names = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]
    left, right = written[join['left']], written[join['right']]
    partners = {}
    for row in right:
        partners.setdefault(tuple(row[n] for n in names), []).append(row)
    expected = sorted((f'{a["row_id"]}+{b["row_id"]}', a['value'], b['value']) for a in left
                      if all(a[n] for n in names) for b in partners.get(tuple(a[n] for n in names), []))
    found = sorted((u['unit_id'], u[join['left']], u[join['right']]) for u in units)
    require(found == expected, 'second reading: the joined table is not the join of the data tables')

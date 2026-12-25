"""Write the answer of a question as a Salmon Data Package, with its provenance and reading sheet, and install it."""

import csv
import os
import platform
import shutil
import subprocess
import tempfile
import warnings
from collections import Counter
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import pyoxigraph as ox
from metasalmonpy import (
    sdp_schema,
    validate_salmon_datapackage,
    validate_sdp_reproducibility_manifest,
    write_salmon_datapackage,
    write_sdp_reproducibility_manifest,
)

from question_package import sources
from question_package.choose import GROUPS, NO_COPY
from question_package.sources import blank
from question_package.terms import LIMITS, NOT_TESTED, ROOT, Fault, det, factor, require, sha256_bytes
from question_package.workspace import public, review_state, rule_id, state_of

PROVENANCE = 'reproducibility/provenance'
LONGEST_CELL = 100_000
SDK_LICENCES = ('CC-BY-4.0', 'Open Government Licence - Canada', 'MIT')
OWN_TERMS = 'Each source has its own terms: see reproducibility/provenance/sources.csv.'
NOT_READ = 'When this package was built, no person had read it.'
NO_TERM = 'No shared term states this meaning.'
DICTIONARY = (
    'dataset_id', 'table_id', 'column_name', 'column_label', 'column_description', 'column_role', 'value_type',
    'required', 'unit_label', 'unit_iri', 'term_iri', 'term_type', 'property_iri', 'entity_iri', 'constraint_iri',
    'statistical_modifier_iri',
)
OUTSIDE = {
    'not_stated': 'The source does not state it.',
    'stated_outside_the_list': 'The source states a value that the closed list does not have. '
    'See the record in records.json.',
}
TEXT = dict(
    row_id='The record and the record number of the source cell behind this number.',
    record='The meaning record that selected this number.',
    source='The source, as sources.csv names it.',
    authority='Who defines the population names of this source.',
    population='The population, as the source prints it.',
    region='The region, as the source prints it.',
    part='The part of the population or year that the row is about.',
    species='The species.',
    unit='The unit of the column value.',
    printed_value='The number as the source prints it.',
    printed_unit='The unit in which the source prints the number.',
    source_words='The codes that the source prints for the facets that vary by row.',
    not_stated='The facets that the source does not state for this row, or none.',
    also_counted_in='Other records that count the same fish as this row, or none. Do not add such rows.',
    same_numbers_as=f'Other series that print the same numbers. "{NO_COPY}" does not show that the evidence is '
    f'independent.',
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
    require(
        not any(target.resolve().is_relative_to(folder) for folder in inside),
        'NEW_PACKAGE must not be inside the workspace or a source folder',
    )
    work = Path(tempfile.mkdtemp(prefix='.question-package-', dir=target.parent))
    try:
        folder = work / 'package'
        tables = {name: data_table(ws, found) for name, found in result['needs'].items()}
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
    """A facet value as a package cell: a value of the closed list, or one of two fixed words."""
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
    unknown = used[[f'm_{f}' for f in facets]].eq('?').assign(species=used['species'].eq('?')).to_numpy()
    kinds, which = np.unique(unknown, axis=0, return_inverse=True)
    texts = np.array(
        ['; '.join(f for f, u in zip([*facets, 'species'], kind, strict=True) if u) or 'none' for kind in kinds],
        dtype=object,
    )
    t['not_stated'] = texts[which.ravel()]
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
    return t.reset_index(drop=True)


def units_table(result):
    """The joined table: one row for each pair of a left and a right number."""
    join = result['question']['join']
    left, right = (result['needs'][join[side]]['used'] for side in ('left', 'right'))
    rows = []
    for i, j in result['pairs']:
        a, b = left.loc[i], right.loc[j]
        row = dict(
            unit_id=f'{a["row_id"]}+{b["row_id"]}',
            authority=a['authority'],
            population=a['population'],
            species=a['species'],
            year=a['year'],
        )
        for name, side, facets in ((join['left'], a, left), (join['right'], b, right)):
            unknown = [c[2:] for c in facets.columns if c.startswith('m_') and side[c] == '?']
            row.update(
                {
                    name: side['value'],
                    f'{name}_row_id': side['row_id'],
                    f'{name}_source': side['source'],
                    f'{name}_not_stated': '; '.join(unknown) or 'none',
                    f'{name}_flag': None if blank(side['flag']) else side['flag'],
                }
            )
        rows.append(row)
    t = pd.DataFrame(rows).sort_values('unit_id').reset_index(drop=True)
    t['year'] = t['year'].astype('Int64')
    order = ['unit_id', 'authority', 'population', 'species', 'year', join['left'], join['right']]
    return t[order + [c for c in t.columns if c not in order]]


def value_terms(ws, found):
    """The term cells of the value column. A shared term is written only if it says all that the rows used say.

    If the term does not say a limit of the rows, the cells stay blank and the description names the nearest term.
    """
    if 'terms' not in found:
        found['terms'] = find_terms(ws, found)
    return dict(found['terms'])


def find_terms(ws, found):
    m, need, used = ws.meanings, found['need'], found['used']
    unit = m['unit'][used['unit'].iloc[0]]
    cells = dict(unit_label=unit['label'], unit_iri=unit['term'] if unit.get('fit') == 'same' else '')
    stages = set(used['m_stage'])
    measure = next((x for x in m['measure'] if x['property'] == need['property'] and stages == {x.get('stage')}), None)
    what = f'{m["property"][need["property"]]["label"]}, in {unit["label"]}'
    if not measure:
        return dict(
            cells,
            column_role='attribute',
            column_description=f'{NO_TERM} It is: {what}. No compound term exists for this property and stage.',
        )
    missing = [] if cells['unit_iri'] else ['unit: no shared term']
    values = {f: set(used[f'm_{f}']) for f in m['applies'][need['property']] if f != 'unit'}
    values['unit'] = set(used['unit'])
    for facet in [f for f in (*LIMITS, *measure['says']) if f in values]:
        # A limit that the term states must be the limit of the rows: "adults" is not "adults and jacks".
        # A limit that the term does not state must be no limit at all, for example both sexes.
        said = measure['says'].get(facet)
        for value in sorted(values[facet]):
            if value != said and not (said is None and m[facet].get(value, {}).get('all')):
                missing.append(f'{facet}: {shown(value)}')
    if missing:
        text = (
            f'{NO_TERM} It is: {what}, with {"; ".join(dict.fromkeys(missing))}. '
            f'The nearest term, {measure["term"]}, does not mean the same: do not join on it.'
        )
        return dict(cells, column_role='attribute', column_description=text)
    constant = {f: next(iter(v)) for f, v in values.items() if len(v) == 1}
    terms = {f: m[f][v]['term'] for f, v in constant.items() if m[f].get(v, {}).get('fit') == 'same'}
    return dict(
        cells,
        column_role='measurement',
        column_description=f'{what[0].upper()}{what[1:]}.',
        term_iri=measure['term'],
        term_type=ws.vocabulary.term_type(measure['term']),
        property_iri=measure['characteristic'],
        entity_iri=measure['entity'],
        constraint_iri=';'.join(terms[f] for f in ('stage', 'origin', 'year_basis') if f in terms),
        statistical_modifier_iri=terms.get('statistic', ''),
    )


def dictionary(ws, result, tables):
    """The column dictionary and the code lists. Only the 16 columns of the SDP dictionary are written."""
    qid, rows, codes = result['question']['id'], [], []
    for name, table in tables.items():
        found = result['needs'].get(name)
        facets = facets_of(ws, found) if found else []
        for column in table.columns:
            entry = dict.fromkeys(DICTIONARY, '')
            kind = (
                'integer'
                if column in ('year', 'source_record')
                else 'number'
                if str(table[column].dtype) == 'float64'
                else 'string'
            )
            entry.update(
                dataset_id=qid,
                table_id=name,
                column_name=column,
                column_label=column.replace('_', ' '),
                required=False,
                value_type=kind,
                column_role='identifier'
                if column in ('row_id', 'unit_id')
                else 'temporal'
                if column == 'year'
                else 'attribute',
                column_description=TEXT.get(
                    column, f'{column.replace("_", " ")} of the joined table: see the table of that need.'
                ),
            )
            if column == 'year':
                bases = sorted(set(found['used']['m_year_basis'])) if found else []
                entry['column_description'] = 'The year of the row.' + (
                    f' Year basis: {", ".join(map(shown, bases))}.' if bases else ''
                )
            if found and column == 'value':
                entry.update(value_terms(ws, found))
            if found and (column in facets or column == 'species'):
                entry.update(
                    column_role='categorical',
                    column_description=TEXT.get(column, f'The {column} of the row, in the words of the closed list.'),
                )
                for value in sorted(set(table[column])):
                    listed = ws.meanings[column].get(value, {})
                    term = listed['term'] if listed.get('fit') == 'same' else ''
                    codes.append(
                        dict(
                            dataset_id=qid,
                            table_id=name,
                            column_name=column,
                            code_value=value,
                            code_label=listed.get('label', value.replace('_', ' ')),
                            code_description=OUTSIDE.get(value, listed.get('label', '')),
                            term_iri=term,
                            term_type=term and ws.vocabulary.term_type(term),
                        )
                    )
            if not found and column in result['needs']:
                entry.update(
                    value_type='number',
                    column_description=f'The value of the row of the table {column} that {column}_row_id names.',
                )
            rows.append(entry)
    return pd.DataFrame(rows, columns=list(DICTIONARY)), pd.DataFrame(codes) if codes else None


def write_sdp(ws, result, tables, folder):
    """Write the package with the SDK, from its own copy of the schema, so that a build needs no network."""
    question, qid = result['question'], result['question']['id']
    for name, table in tables.items():
        for column in table.columns:
            if table[column].dtype == object or str(table[column].dtype) in ('str', 'string'):
                require(
                    not table[column].astype('string').str.len().gt(LONGEST_CELL).any(),
                    f'{name}: a cell of {column} is longer than 100,000 characters',
                )
    used = used_sources(ws, result)
    licences = {ws.sources[s]['license'] for s in used}
    licence = next(iter(licences)) if len(licences) == 1 and licences <= set(SDK_LICENCES) else ''
    years = pd.concat([t['year'] for t in tables.values()])
    dataset = pd.DataFrame(
        [
            dict(
                dataset_id=qid,
                title=question['ask'],
                description=f'{question["ask"]} {NOT_READ} Read README.md before you use a number. Local use only.',
                creator=ws.package['creator'],
                contact_name=ws.package['contact_name'],
                contact_email=ws.package['contact_email'],
                license=licence,
                temporal_start=str(int(years.min())),
                temporal_end=str(int(years.max())),
                source_citation='; '.join(ws.sources[s]['citation'] for s in used),
                provenance_note=('' if licence else OWN_TERMS + ' ')
                + 'The trace of every number is in reproducibility/provenance/.',
            )
        ]
    )
    one_row = 'One row is one number of one source for one population and year. Do not add the rows: see README.md.'
    meta = pd.DataFrame(
        [
            dict(
                dataset_id=qid,
                table_id=name,
                file_name=f'data/{name}.csv',
                table_label=name.replace('_', ' '),
                description=one_row
                if name in result['needs']
                else 'One row is one pair of a left and a right number with the same key.',
                observation_unit='one printed number of one source'
                if name in result['needs']
                else 'one pair of numbers',
                observation_unit_iri='',
                primary_key='row_id' if name in result['needs'] else 'unit_id',
            )
            for name in tables
        ]
    )
    columns, codes = dictionary(ws, result, tables)
    sdp_schema.set_sdp_schema_source('vendored')
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        try:
            write_salmon_datapackage(tables, dataset, meta, columns, codes, path=str(folder))
        except (ValueError, Warning) as error:
            raise Fault(f'the package writer refused the package ({type(error).__name__})') from None


def used_sources(ws, result):
    return sorted({s for found in result['needs'].values() for s in found['used']['source'].unique()})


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
    out, tables = [], set()
    for name, found in result['needs'].items():
        rows = found['rows']
        rest = rows[rows['group'] != 'used'] if len(rows) else rows
        for (record, population, species, group, why), part in rest.groupby(
            ['record', 'population', 'species', 'group', 'why'], dropna=False
        ):
            out.append(
                [
                    name,
                    record,
                    '' if blank(population) else population,
                    species,
                    why or group,
                    len(part),
                    ranges(part['year']),
                ]
            )
        for d in found['decisions']:
            tables.add(ws.records[d['record']]['_']['table'])
            if d['verdict'] == 'refused':
                good = d['frame'][d['frame']['group'] == '']
                out += [
                    [name, d['record'], '', '', f'refused: {reason}', len(good), ranges(good['year'])]
                    for reason in d['reasons']
                ]
    if result['pairs'] is not None:
        join = result['question']['join']
        for side, place in (('left', 0), ('right', 1)):
            used, paired = result['needs'][join[side]]['used'], {pair[place] for pair in result['pairs']}
            alone = used[~used.index.isin(paired)]
            for (record, population, species), part in alone.groupby(['record', 'population', 'species'], dropna=False):
                out.append(
                    [
                        join[side],
                        record,
                        '' if blank(population) else population,
                        species,
                        'no partner in the joined table',
                        len(part),
                        ranges(part['year']),
                    ]
                )
    holds = [
        ['', '', '', '', f'closed by hold {hold["id"]}: {hold["why"]}', hold['rows'], '']
        for table in tables
        for hold in table.holds
    ]
    return sorted(out) + sorted(holds)


def populations(ws, result):
    """Each population of the package.

    Its years, the copies that the number test found, and what changes between years.
    """
    out, tested = [], ws.twins['tested']
    for name, found in result['needs'].items():
        for (record, population, species), part in found['used'].groupby(
            ['record', 'population', 'species'], dropna=False
        ):
            change = changes_between_years(part, facets_of(ws, found))
            testable = any((record, population, p, species) in tested for p in part['part'].fillna('').unique())
            copies = '; '.join(sorted(set(part['same_numbers_as']))) if testable else 'not testable'
            out.append(
                [
                    name,
                    record,
                    '' if blank(population) else population,
                    species,
                    int(part['year'].min()),
                    int(part['year'].max()),
                    part['year'].nunique(),
                    copies,
                    change,
                ]
            )
    return sorted(out, key=lambda row: [str(cell) for cell in row[:4]])


def changes_between_years(part, facets):
    """What changes between the years of one population, in the fixed words of the reading sheet.

    A facet changes if two years state different sets of values. Values that differ inside each year in the same
    way (both sexes in every year) are no change. A facet that some row does not state is not known, because
    nobody can say that it stayed the same.
    """
    if part['year'].nunique() == 1:
        return 'one year only'
    changes, unknown, steady = [], [], []
    for facet in facets:
        values = part[f'm_{facet}']
        stated = part[values.ne('?').to_numpy()]
        by_year = {frozenset(group) for _, group in stated.groupby('year')[f'm_{facet}']}
        if len(by_year) > 1:
            changes.append(facet)
        if values.eq('?').any():
            unknown.append(facet)
        if len(by_year) <= 1 and not values.eq('?').any():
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
    return head.stdout.strip() + (
        '-dirty' if git('status', '--porcelain', '--', 'question_package').stdout.strip() else ''
    )


def links(ws, result, tables):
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
        cells, variable = value_terms(ws, found), node('variable', f'{qid}/{name}')
        add(variable, A, ox.NamedNode(f'{IOP}Variable'))
        add(variable, f'{DCT}description', cells['column_description'])
        add(package, f'{DCT}hasPart', variable)
        if cells['column_role'] == 'measurement':
            add(variable, f'{DCT}conformsTo', ox.NamedNode(cells['term_iri']))
            add(variable, f'{IOP}hasProperty', ox.NamedNode(cells['property_iri']))
            add(variable, f'{IOP}hasObjectOfInterest', ox.NamedNode(cells['entity_iri']))
            for term in filter(None, [*cells['constraint_iri'].split(';'), cells['statistical_modifier_iri']]):
                add(
                    variable,
                    f'{IOP}hasConstraint' if term in cells['constraint_iri'] else f'{IOP}hasStatisticalModifier',
                    ox.NamedNode(term),
                )
    return det.nquads_bytes(quads)


def write_provenance(ws, result, tables, folder):
    """Write the trace, the reading sheet and the manifest, then let the SDK check the whole package."""
    question, out = result['question'], folder / PROVENANCE
    out.mkdir(parents=True)
    (out / 'question.toml').write_text(question['_']['text'], encoding='utf-8')
    decisions = [d for found in result['needs'].values() for d in found['decisions']]
    kept = sorted(
        {d['record'] for d in decisions if d.get('used')}
        | {item['record'] for item in question['expect'].get('refuse', [])}
    )
    states = {d['record']: (d['digest'], d['review']) for d in decisions}
    det.write_json(
        out / 'records.json',
        [
            dict(public(ws.records[name]), sha256=states[name][0], review=states[name][1])
            for name in kept
            if name in states
        ],
    )
    rows = []
    for name in used_sources(ws, result):
        source = ws.sources[name]
        documents = '; '.join(f'{entry["file"]} {entry["sha256"]}' for _, entry in sorted(source['documents'].items()))
        for table in sorted(
            {ws.records[d['record']]['_']['table'] for d in decisions if d.get('used')}, key=lambda t: t.id
        ):
            if table.source == name:
                rows.append(
                    [
                        name,
                        table.name,
                        source['title'],
                        source['publisher'],
                        source['citation'],
                        source['landing_page'],
                        source['license'],
                        source['redistribution'],
                        table.file,
                        table.sha256,
                        table.publisher_file,
                        documents,
                    ]
                )
    det.write_csv(
        out / 'sources.csv',
        [
            'source',
            'table',
            'title',
            'publisher',
            'citation',
            'landing_page',
            'licence',
            'redistribution',
            'file_name',
            'sha256',
            'publisher_file',
            'documents',
        ],
        rows,
    )
    groups = [g.replace(' ', '_') for g in ('open rows', *GROUPS)]
    det.write_csv(
        out / 'decisions.csv',
        ['need', 'record', 'verdict', 'reason', *groups, 'refused'],
        sorted(
            [d['need'], d['record'], d['verdict'], d['reason'], *(d.get(g, 0) for g in groups), d['refused']]
            for d in decisions
        ),
    )
    det.write_csv(
        out / 'left_out.csv',
        ['need', 'record', 'population', 'species', 'reason', 'rows', 'years'],
        left_out(ws, result),
    )
    det.write_csv(
        out / 'populations.csv',
        [
            'need',
            'record',
            'population',
            'species',
            'first_year',
            'last_year',
            'years',
            'copies_found',
            'changes_between_years',
        ],
        populations(ws, result),
    )
    (out / 'links.nq').write_bytes(links(ws, result, tables))
    data = {f'data/{name}.csv': det.sha256_file(folder / 'data' / f'{name}.csv') for name in tables}
    (folder / 'README.md').write_text(reading_sheet(ws, result, tables, data), encoding='utf-8')
    det.write_json(
        out / 'build.json',
        dict(
            program_commit=program_commit(),
            question=question['id'],
            data_sha256=data,
            data_review_sha256=data_digest(data),
            readme_sha256=det.sha256_file(folder / 'README.md'),
            vocabularies=ws.vocabulary.sources,
            libraries={name: version(name) for name in ('duckdb', 'pandas', 'pyoxigraph', 'metasalmonpy')}
            | {'python': platform.python_version()},
            sha256=dict(
                question=question['_']['sha256'],
                closed_list=ws.meanings['sha256'],
                holds=ws.holds_sha256,
                relations=ws.digest('relations.toml'),
                reviews=ws.digest('reviews.csv'),
            ),
            not_tested=[
                NOT_TESTED,
                'A key that is an expression (sql:) is not computed again in the second reading.',
                'test_output_sha256 in reviews.csv is checked for its form only.',
                'No person had read the package when it was built.',
            ],
        ),
    )
    for file in sorted(out.iterdir()):
        if file.suffix == '.csv':
            with file.open(encoding='utf-8', newline='') as handle:
                require(
                    all(len(cell) <= LONGEST_CELL for row in csv.reader(handle) for cell in row),
                    f'{file.name}: a cell is longer than 100,000 characters',
                )
    artifacts = pd.DataFrame(
        [
            dict(path=f'{PROVENANCE}/{f.name}', role='provenance', media_type=MEDIA[f.suffix])
            for f in sorted(out.iterdir())
        ]
    )
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        try:
            write_sdp_reproducibility_manifest(folder, artifacts)
            require(validate_sdp_reproducibility_manifest(folder), 'the reproducibility manifest is not valid')
            validate_salmon_datapackage(folder, require_iris=False)
        except (ValueError, Warning) as error:
            raise Fault(f'the package validator refused the package ({type(error).__name__})') from None


# ---------------------------------------------------------------------------------------------------------------------
# The reading sheet
# ---------------------------------------------------------------------------------------------------------------------


def data_digest(data):
    """The digest that a review of a package is bound to, so that the review counts for these numbers only.

    One data file: its SHA-256. Several: the SHA-256 of their `sha256sum` lines in the order of the file names.
    A person can compute both with `sha256sum`, and build.json has the result as data_review_sha256.
    """
    if len(data) == 1:
        return next(iter(data.values()))
    return sha256_bytes(''.join(f'{digest}  {name}\n' for name, digest in sorted(data.items())).encode('utf-8'))


def capped(lines, limit, file):
    """The first lines of a list that can be long. The rest is in a CSV file, so that the sheet stays short."""
    return lines[:limit] + ([f'- and {len(lines) - limit} more: see {file}'] if len(lines) > limit else [])


def top(counter, limit=8):
    """The most frequent entries of a count, in a fixed order, and how many more there are."""
    items = sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))
    return [f'{name}: {n} rows' for name, n in items[:limit]] + (
        [f'and {len(items) - limit} more: see the CSV files'] if len(items) > limit else []
    )


def reading_sheet(ws, result, tables, data):
    """README.md: what a person who knows the fish must read before a study uses a number.

    Long lists stay in the CSV files.
    """
    question, qid = result['question'], result['question']['id']
    review = review_state(ws, 'package', qid, data_digest(data))[1]
    first = (
        f'{review["reviewer"]} read this package on {review["date"]}: {review["verdict"]}.'
        if review
        else 'No person has read this package.'
    )
    out = [first, '', f'# {qid}', '', f'Question: {question["ask"]}', '']
    for name, found in result['needs'].items():
        used, table = found['used'], tables[name]
        cells = value_terms(ws, found)
        out += [
            f'## Table {name}: {len(used)} rows',
            '',
            'One row is one number that one source prints for one population and year'
            + (', or for a part of them.' if 'part' in table else '.'),
            f'The value: {cells["column_description"]}',
            '',
            '**Do not add the rows.** Sources can count the same fish, at different levels and as copies of one '
            'another.',
            'Rows of each level and source: '
            + '; '.join(top(Counter(used['m_level'].map(shown) + ', ' + used['source'])))
            + '.',
        ]
        if 'also_counted_in' in table:
            out.append(
                f'{int(table["also_counted_in"].ne("none").sum())} rows are also counted in another record: see the '
                f'column also_counted_in.'
            )
        twins = int(table['same_numbers_as'].ne(NO_COPY).sum())
        if twins:
            out.append(
                f'{twins} rows are in a series that another series repeats. These sources print the same numbers. '
                'Count them as one line of evidence. See populations.csv.'
            )
        out += ['', 'Sources used (the first 12; all are in decisions.csv):']
        for record, part in list(used.groupby('record'))[:12]:
            entry = ws.records[record]
            review_text = next(d['review'] for d in found['decisions'] if d['record'] == record)
            zeros = int(part['value'].eq(0).sum())
            out.append(
                f'- {record} ({review_text}): {len(part)} rows, {part["population"].nunique()} populations, '
                f'{int(part["year"].min())} '
                f'to {int(part["year"].max())}, {zeros} zero values. One row: {entry["row"]}'
            )
            out += [f'  - Warning: {warning}' for warning in entry.get('warnings', [])]
            if entry['_']['repeats']:
                out.append(
                    f'  - {entry["_"]["repeats"]} rows of this record repeat the key of population, species, year '
                    f'and part.'
                )
        refused = [d for d in found['decisions'] if d['verdict'] == 'refused']
        out += ['', 'Sources refused:'] + (
            capped([f'- {d["record"]}: {d["reason"]}' for d in refused], 12, 'decisions.csv') or ['- none']
        )
        gaps = Counter(f for cell in table['not_stated'] if cell != 'none' for f in cell.split('; '))
        out += ['', 'Not stated by the source: ' + ('; '.join(top(gaps)) if gaps else 'nothing') + '.']
        if 'm_scale' in used:
            scale = Counter(used['m_scale'].map(shown))
            out.append(
                'Scale of the rows: '
                + '; '.join(top(scale))
                + '. A relative row shows change in one place only. It is not a number of fish.'
            )
        if 'm_made_by' in used:
            out.append('How the numbers were made: ' + '; '.join(top(Counter(used['m_made_by'].map(shown)))) + '.')
        rest = found['rows'][found['rows']['group'] != 'used'] if len(found['rows']) else found['rows']
        out.append(
            'Left out: '
            + ('; '.join(top(Counter(rest['group']))) if len(rest) else 'no open row')
            + '. See left_out.csv.'
        )
        decades = used.assign(decade=(used['year'].astype(int) // 10) * 10).groupby('decade')['population'].nunique()
        out.append('Populations in each decade: ' + '; '.join(f'{decade}s: {n}' for decade, n in decades.items()) + '.')
        if decades.nunique() > 1:
            out.append(
                'The set of populations changes over time. Do not add or average over populations by year without a '
                'fixed set.'
            )
        if 'source_flag' in table:
            out.append('Most frequent source flags: ' + '; '.join(top(Counter(table['source_flag'].dropna()), 5)) + '.')
        if cells['column_role'] != 'measurement':
            out.append('This table has a meaning without a shared term: see the value above.')
        out.append('')
    if 'units' in tables:
        join = question['join']
        out += [
            f'## Table units: {len(tables["units"])} rows',
            '',
            f'Each row pairs a number of {join["left"]} with a number of {join["right"]}.',
            f'Assumption: {join["assumption"]}',
            f'Review state of the join: {state_of(ws, "join", qid, join)}.',
            'A row without a partner is in left_out.csv.',
            '',
        ]
    holds = [row for row in left_out(ws, result) if row[4].startswith('closed by hold')]
    out += ['## Closed rows', ''] + (
        capped([f'- {row[5]} rows: {row[4]}' for row in holds], 12, 'left_out.csv')
        or ['- No hold closes a row of the tables that were read.']
    )
    rules = [
        rule
        for rule in ws.rules
        if {*rule['part'], rule['whole']} & {d['record'] for f in result['needs'].values() for d in f['decisions']}
    ]
    out += ['', '## Overlap rules that were applied', ''] + (
        capped(
            [f'- {rule_id(rule)} ({state_of(ws, "within", rule_id(rule), rule)}): {rule["why"]}' for rule in rules],
            12,
            'relations.toml',
        )
        or ['- none']
    )
    out += [
        '',
        '## What a person must check',
        '',
        '- Is the level right for the question?',
        '- Is the meaning of each source right? Read records.json.',
        '- Which one source will the study use for each population?',
        '- Does a printed zero mean that no fish were there, or that nobody looked?',
        '- No row does not mean no fish.',
        '',
        'Checked with metasalmonpy '
        + version('metasalmonpy')
        + ': validate_salmon_datapackage(require_iris=False), warnings as errors.',
        f'Repeat the build: python -m question_package build WORKSPACE {qid} NEW_PACKAGE --trusted-holds-sha256 DIGEST',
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
    known = {value.lower(): value for value in ws.meanings['species']}
    for name, found in result['needs'].items():
        written[name] = rows = read_csv(folder / 'data' / f'{name}.csv')
        require(
            sorted(r['row_id'] for r in rows) == sorted(found['used']['row_id']),
            f'second reading: {name}: the rows are not the expected rows',
        )
        for row in rows:
            record = ws.records[row['record']]
            table = record['_']['table']
            if table.id not in again:
                frame = sources.second_read(table)
                again[table.id] = {column: frame[column].tolist() for column in table.frame.columns if column in frame}
            require(
                row['row_id'] == f'{row["record"]}#{row["source_record"]}',
                f'second reading: {name}: a row id does not name its cell',
            )
            differences = compare(ws, record, row, again[table.id], int(row['source_record']) - 2, known)
            require(
                not differences,
                f'second reading: {name}: record {row["source_record"]} of {table.id} differs in '
                f'{", ".join(differences)}',
            )
    again.clear()
    if result['pairs'] is not None:
        check_units(result['question'], written, read_csv(folder / 'data' / 'units.csv'))


def compare(ws, record, row, source, place, known):
    """The fields of one package row that the source, read again, does not confirm."""

    def cell(column):
        value = source[column][place]
        return '' if blank(value) else value

    def key(name):
        value = record['keys'][name]
        return (
            None
            if value.startswith('sql:')
            else value[1:]
            if value.startswith('=')
            else ''
            if value == '?'
            else cell(value)
        )

    differences, printed = [], cell(record['column'])
    if printed != row['printed_value']:
        differences.append('printed_value')
    number = sources.number(sources.clean(printed))
    by = factor(ws.meanings, record['means']['unit'], row['unit'])
    if number is None or by is None or float(number * Decimal(by)) != float(row['value']):
        differences.append('value')
    year, population, species = key('year'), key('population'), key('species')
    if year is not None and str(sources.year(sources.clean(year))) != row['year']:
        differences.append('year')
    if population is not None and (sources.clean(population) or '') != row['population']:
        differences.append('population')
    if species is not None:
        code = sources.clean(species)
        found = '?' if code is None else record['codes'].get('species', {}).get(code, known.get(code.lower()))
        if {'?': 'not_stated'}.get(found, found) != row['species']:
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
    expected = sorted(
        (f'{a["row_id"]}+{b["row_id"]}', a['value'], b['value'])
        for a in left
        if all(a[n] for n in names)
        for b in partners.get(tuple(a[n] for n in names), [])
    )
    found = sorted((u['unit_id'], u[join['left']], u[join['right']]) for u in units)
    require(found == expected, 'second reading: the joined table is not the join of the data tables')

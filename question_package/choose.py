"""Choose the rows that answer a question.

Judge each record and row, test for copied numbers, apply overlap rules, join. All of this runs only on a workspace
without a fault, so every record has its rows.
"""

from collections import Counter
from fractions import Fraction

import pandas as pd

from question_package import sources
from question_package.sources import blank
from question_package.terms import FACETS, factor, require
from question_package.workspace import apart_from_year, digest_of, record_digest, review_state, rule_id, translate

GROUPS = (
    'left out by the record', 'value missing', 'no year', 'species not accepted', 'facet not accepted',
    'contradicted', 'parts larger than their whole', 'inside a whole', 'used',
)
TESTED = ('abundance', 'catch', 'recruits')
DIFFER = ('property', 'stage', 'sex', 'adjustment', 'origin', 'maturity', 'fishery', 'statistic', 'unit', 'year_basis')
# These stages are not compared with each other. Two correct sources can print the same number for them, where no
# fishery and no loss lies between them.
RIVER = ('spawner', 'run', 'returning_adult')
SERIES = ['record', 'population', 'part', 'species']
TOLERANCE = Fraction(5, 1000)  # exact: a float cannot say if a difference is just 0.5%
NO_COPY = 'no copy found'


# ---------------------------------------------------------------------------------------------------------------------
# Step 1: judge
# ---------------------------------------------------------------------------------------------------------------------


def constant_species(ws, record):
    """The species of a record that gives one species for all rows; None if the species is a column or an expression."""
    key = record['keys']['species']
    if key == '?':
        return '?'
    if not key.startswith('='):
        return None
    return translate(ws, record, 'species', sources.clean(key[1:])) or '?'


def conflict(facet, value, wanted):
    """Why one stated value does not answer a need, in words; None if the need accepts it."""
    if wanted == 'any' or value in wanted:
        return None
    if value == '?':
        return f'{facet}: not stated by the source'
    if value.startswith('!'):
        return f'{facet}: the record says "{value[1:]}", which the closed list does not have'
    stated = ' or '.join(v for v in wanted if v != '?') or 'a source that does not state it'
    return f'{facet}: needs {stated}, source says {value}'


def judge(ws, need, record):
    """Every facet in conflict, with its reason. Facets that vary by row are judged later, for each row."""
    means, reasons = record['means'], {}
    for facet in ws.meanings['applies'][need['property']]:
        value = means[facet]
        if value.startswith('='):
            continue
        if facet == 'unit' and factor(ws.meanings, value, need['unit'][0]):
            continue  # the unit of the need, or one with a listed factor to it; an unlisted pair is never factor 1
        reason = conflict(facet, value, need[facet])
        if reason:
            reasons[facet] = reason
    species = constant_species(ws, record)
    if species is not None and need['species'] != 'any' and species not in need['species']:
        reasons['species'] = conflict('species', species, need['species'])
    return reasons


def refuse_need(ws, question, item):
    """The need that an expected refusal is compared with: the named one, or the first of the property of the record."""
    prop = ws.records[item['record']]['means']['property']
    names = [n['name'] for n in question['need'] if n['property'] == prop and item.get('need', n['name']) == n['name']]
    return names[0] if names else None


def needs_of(ws, question):
    """Each need of a question with the records of its property."""
    for need in question['need']:
        yield need, [r for _, r in sorted(ws.records.items()) if r['means']['property'] == need['property']]


def examine(ws):
    """Checks of the workspace that need a judgement: dead rules, and records that no question needs."""
    accepted, expected = set(), set()
    for q in ws.questions.values():
        of_a_need = set()
        for need, records in needs_of(ws, q):
            of_a_need |= {record['id'] for record in records}
            fits = {r['id'] for r in records if 'none' not in q['expect'] and not judge(ws, need, r)}
            accepted |= fits or {record['id'] for record in records}  # a refusal needs the reason of each record
            # A record that the question names in `use` is needed, so `check` prints why it does not fit.
            accepted |= {record['id'] for record in records if record['id'] in q['expect']['use']}
        # A record of another property can give no row. The fault names the question, which names the record.
        for name in q['expect']['use']:
            if name not in of_a_need:
                expected.add(name)
                ws.faults.append(f"{q['_']['where']}: expect: use: '{name}' is not a record of the property of "
                                 'a need')
        for item in q['expect'].get('refuse', []):
            expected.add(item['record'])
            if refuse_need(ws, q, item) is None:
                ws.faults.append(f"{q['_']['where']}: expect: refuse: '{item['record']}' is not a record of the "
                                 'property of the need')
    in_rule = set()
    for n, rule in enumerate(ws.rules):
        if accepted & {*rule['part'], rule['whole']}:
            in_rule |= {*rule['part'], rule['whole']}
        for part in rule['part']:
            if not rule_keys(ws, rule, part, part) & rule_keys(ws, rule, part, rule['whole']):
                sides = [f"'{name}'" + (f' [{rule[key]}]' if key in rule else '')
                         for name, key in ((part, 'population'), (rule['whole'], 'whole_population'))]
                ws.faults.append(f'relations.toml: rule {n + 1}: {sides[0]} and {sides[1]} share no row with the '
                                 f'same {", ".join(rule["on"])}. A row that a record leaves out, or that has no '
                                 'number, no year or a blank key, does not count')
    for name in sorted(set(ws.records) - accepted - expected - in_rule):
        ws.faults.append(f'{ws.records[name]["_"]["where"]}: no question needs this record')


def named_rows(rule, name, rows):
    """The rows of one record that a rule is about: all, or those of the one population that the rule names for it."""
    population = rule.get('whole_population' if name == rule['whole'] else 'population')
    return rows[rows['population'] == population] if population else rows


def species_keys(ws, rule, part, rows):
    """The rows of one side of a rule, with a species that meets only the same species.

    If a good row of the two records states a species, two rows that state none can be about two species. Then they
    meet only if they are two cells of one row of the source, so "not stated" gets the number of that row, or is blank.
    If no good row states a species, the rows meet by the other keys.
    """
    records = [ws.records[name]['_'] for name in (part, rule['whole'])]
    good = [record['rows'].loc[record['rows']['group'] == '', 'species'] for record in records]
    if all(species.eq('?').all() for species in good):
        return rows
    one_table = records[0]['table'].id == records[1]['table'].id
    silent = [f'? {n}' if one_table else None for n in rows['source_record']]
    return rows.assign(species=rows['species'].where(rows['species'].ne('?'), pd.Series(silent, rows.index, object)))


def rule_keys(ws, rule, part, name):
    """The keys of the good rows of one record, for the columns that a rule compares. A blank key never matches.

    No question can use a row of another species than those of the closed list, so a rule never marks one.
    """
    rows = ws.records[name]['_']['rows']
    rows = rows[(rows['group'] == '') & rows['species'].ne('other')]
    rows = species_keys(ws, rule, part, named_rows(rule, name, rows))
    return set(rows.dropna(subset=rule['on'])[rule['on']].itertuples(index=False, name=None))


# ---------------------------------------------------------------------------------------------------------------------
# Step 3: the number test
# ---------------------------------------------------------------------------------------------------------------------


def meaning(record, row):
    """The meaning of one row: the facets of the record, with the value of the row where a facet varies by row."""
    return {f: (row[f'facet_{f}'] if f in record['_']['by_row'] else v) for f, v in record['means'].items()}


def differing(a, b):
    """The facets in which two meanings contradict each other. docs/question-packages.md lists the exceptions."""
    found = []
    river = a.get('stage') in RIVER and b.get('stage') in RIVER
    # The facets that both sides state with one value. "Not stated" on both sides is not the same value.
    same = {f for f, value in a.items() if value == b.get(f) and value[0] not in '?!'}
    for facet in DIFFER:
        x, y = a.get(facet), b.get(facet)
        if x is None or y is None or x == y or '?' in (x, y) or x.startswith('!') or y.startswith('!'):
            continue
        if facet == 'stage' and river:
            continue
        # Two names for the year in which the same fish were seen. This is not true for summer steelhead, which come
        # back in the year before they spawn. The brood year, and the years of recruits, are other years.
        if facet == 'year_basis' and 'brood' not in (x, y) and (river or 'stage' in same and a['stage'] != 'recruit'):
            continue
        if facet == 'maturity' and {x, y} == {'all', 'adults'}:
            continue
        if facet == 'adjustment' and {x, y} == {'none', 'effective'} and 'sex' in same:
            continue
        found.append(facet)
    return found


def number_test(ws):
    """Find series that print the same numbers, on all records of the workspace, before any question selects a row.

    A copy under another label is the one wrong meaning that numbers can show. The join uses a bucket of the value, so
    that a large table is compared in seconds and not series by series.
    """
    if hasattr(ws, 'twins'):
        return ws.twins
    parts = []
    for name, record in sorted(ws.records.items()):
        if record['means']['property'] in TESTED:
            rows = record['_']['rows']
            rows = rows[(rows['group'] == '') & ~rows['species'].isin(['?', 'other']) & rows['population'].notna()]
            parts.append(rows.assign(record=name, x=rows['number'].astype(float), place=rows.index))
    names, contradicted = {}, {}
    ws.twins = dict(names=names, contradicted=contradicted, tested=set(), against={}, near={})
    if not parts:
        return ws.twins
    data = pd.concat(parts, ignore_index=True)
    data['part'] = data['part'].fillna('')
    data = data[(data['x'] > 20) & ~data.duplicated([*SERIES, 'year'], keep=False)].reset_index(drop=True)
    data['s'] = data.groupby(SERIES, sort=True).ngroup()
    series = data.drop_duplicates('s').set_index('s')[SERIES]
    ws.twins['tested'] = testable(data, series)
    db = sources.connect()
    try:
        values = dict(s=data['s'], sp=data['species'], y=data['year'].astype('int64'), x=data['x'], i=data.index)
        db.register('v', pd.DataFrame(values))
        db.execute('create temp table n as select *, cast(floor(ln(x) / ln(1.006)) as bigint) as b from v')
        db.execute(f"""create temp table same as select a.s as sa, c.s as sb, a.y, a.x, c.x as xc, a.i as ia, c.i as ib
            from n a join (select s, sp, y, x, i, unnest([b - 1, b, b + 1]) as b from n) c
            on a.sp = c.sp and a.y = c.y and a.b = c.b
            where a.s < c.s and abs(a.x - c.x) <= {float(TOLERANCE)} * greatest(a.x, c.x) * (1 + 1e-9)""")
        # A float cannot say if a difference is just 0.5%, so the printed numbers decide the pairs near the limit.
        near = db.execute(f"""select ia, ib from same
            where abs(x - xc) > {float(TOLERANCE)} * greatest(x, xc) * (1 - 1e-9)""").fetchdf()
        printed = [[Fraction(data.at[i, 'number']) for i in pair] for pair in near.itertuples(index=False, name=None)]
        db.register('wrong', near.loc[[abs(a - b) > TOLERANCE * max(a, b) for a, b in printed]])
        db.execute('delete from same where (ia, ib) in (select (ia, ib) from wrong)')
        # `different` and `odd` take the larger count of the two sides, so that the names of the sources change nothing
        pairs = db.execute("""with p as (select sa, sb, count(*) as same,
                greatest(count(distinct x), count(distinct xc)) as different,
                greatest(count(*) filter (where x % 50 <> 0), count(*) filter (where xc % 50 <> 0)) as odd
                from same group by sa, sb having count(*) >= 5)
            select p.sa, p.sb, any_value(p.same) as same, count(*) as shared
            from p join n a on a.s = p.sa join n c on c.s = p.sb and c.y = a.y
            where p.different >= 5 and p.odd >= 3 group by p.sa, p.sb order by p.sa, p.sb""").fetchdf()
        pairs = pairs[pairs['same'] * 2 >= pairs['shared']]
        pairs['strong'] = (pairs['same'] >= 10) & (pairs['same'] * 10 >= pairs['shared'] * 9)
        db.register('strong', pairs.loc[pairs['strong'], ['sa', 'sb']])
        years = db.execute('select sa, sb, ia, ib from same join strong using (sa, sb) order by sa, sb, ia').fetchdf()
    finally:
        db.close()
    for sa, sb, same, shared in pairs[['sa', 'sb', 'same', 'shared']].itertuples(index=False, name=None):
        for one, other in ((sa, sb), (sb, sa)):
            record, population, part, _ = series.loc[other]
            label = f'{record} | {population}{" / " + part if part else ""} ({same} of {shared} years)'
            names.setdefault(tuple(series.loc[one]), []).append(label)
            ws.twins['near'].setdefault(tuple(series.loc[one]), set()).add(record)
    contradictions(ws, data, series, years, contradicted)
    return ws.twins


def testable(data, series):
    """The series that can pass the number test: 5 or more different values, 3 or more not multiples of 50.

    For any other series "no copy found" would say more than the test can know, so the package says "not testable".
    """
    different = data.groupby('s')['x'].nunique()
    odd = data[data['x'] % 50 != 0].groupby('s')['x'].size().reindex(different.index, fill_value=0)
    enough = different.index[(different >= 5) & (odd >= 3)]
    return set(series.loc[enough].itertuples(index=False, name=None))


def contradictions(ws, data, series, years, contradicted):
    """A strong pair of two sources with different meanings in ten or more equal years: both series are left out.

    The program does not say which is wrong.
    """
    # For each pair: the facets in which it differs, the facets that the second series does not state in a row that it
    # shares with the first one, the equal years, and those of them in which the meanings differ.
    differ, silent, equal, apart_in = {}, {}, {}, {}
    for (sa, sb), found in years.groupby(['sa', 'sb']):
        a, b = (ws.records[series.loc[s, 'record']] for s in (sa, sb))
        facets, years_apart = set(), set()
        for ia, ib in zip(found['ia'], found['ib'], strict=True):
            said = [meaning(r, r['_']['rows'].loc[data.loc[i, 'place']]) for r, i in ((a, ia), (b, ib))]
            apart = differing(*said)
            facets |= set(apart)
            years_apart |= {data.loc[ia, 'year']} if apart else set()
            for pair, means in zip(((sb, sa), (sa, sb)), said, strict=True):
                silent.setdefault(pair, set()).update(f for f, value in means.items() if value[0] in '?!')
        differ[sa, sb] = differ[sb, sa] = [f for f in DIFFER if f in facets]
        equal[sa, sb] = equal[sb, sa] = set(data.loc[found['ia'], 'year'])
        apart_in[sa, sb] = apart_in[sb, sa] = years_apart

    def explained(one, other):
        """True if fewer than ten years with another meaning stay, when the source of `other` prints the numbers of a
        year also in other cells, with the meaning of `one`.

        The other cells must state each facet in which the pair differs: "not stated" is not the same meaning. They
        explain only their own years.
        """
        left = set(apart_in[one, other])
        record, population = ws.records[series.loc[other, 'record']], series.loc[other, 'population']
        for (x, y), facets in differ.items():
            if x != one or facets:
                continue
            near = ws.records[series.loc[y, 'record']]
            if (series.loc[y, 'population'] == population
                and near['source'] == record['source']
                and (near is record or apart_from_year(near) != apart_from_year(record))
                and not silent[x, y] & set(differ[one, other])):
                left -= equal[x, y]
        return len(left) < 10

    for sa, sb in sorted(pair for pair, apart in apart_in.items() if apart):
        a, b = (ws.records[series.loc[s, 'record']] for s in (sa, sb))
        if a['source'] != b['source'] and not explained(sa, sb) and not explained(sb, sa):
            record, population, _, _ = series.loc[sb]
            facets = ', '.join(differ[sa, sb])
            text = f'contradicted: {record} | {population} prints the same numbers with another {facets}'
            contradicted.setdefault(tuple(series.loc[sa]), []).append(text)
            ws.twins['against'].setdefault(tuple(series.loc[sa]), set()).add((record, facets))


# ---------------------------------------------------------------------------------------------------------------------
# Steps 2 and 4: rows and overlap
# ---------------------------------------------------------------------------------------------------------------------


def rows_of(ws, need, record):
    """The open rows of one accepted record, each in the first group of step 2 that it belongs to."""
    info, means = record['_'], record['means']
    d = info['rows'].copy()
    unit = need['unit'][0]
    # As fractions, because Decimal rounds a product to 28 digits, and a number that is rounded two times can be one
    # step wrong. A row that is out has no value: its number can be larger than any program can hold.
    by = Fraction(factor(ws.meanings, means['unit'], unit))
    exact = [None if group else Fraction(n) * by for n, group in zip(d['number'], d['group'], strict=True)]
    d['exact'] = pd.Series(exact, d.index, object)
    d['value'] = pd.array([None if n is None else float(n) for n in exact], dtype='Float64').astype('float64')
    d['record'], d['source'], d['authority'] = record['id'], record['source'], record['authority']
    d['unit'], d['printed_unit'] = unit, means['unit']
    d['row_id'] = [f'{record["id"]}#{n}' for n in d['source_record']]
    d['cell'] = [(info['table'].id, record['column'], n) for n in d['source_record']]
    for facet in ws.meanings['applies'][need['property']]:
        d[f'm_{facet}'] = d[f'facet_{facet}'] if facet in info['by_row'] else means[facet]
    free = d['group'] == ''
    wanted = need['species']
    other = (d['species'] == 'other') | (False if wanted == 'any' else ~d['species'].isin(wanted))
    d.loc[free & other, 'group'] = 'species not accepted: the source states another one'
    d.loc[free & other & d['species'].eq('?'), 'group'] = 'species not accepted: not stated by the source'
    for facet in FACETS:
        if facet in info['by_row'] and need[facet] != 'any':
            d.loc[(d['group'] == '') & ~d[f'm_{facet}'].isin(need[facet]), 'group'] = f'facet not accepted: {facet}'
    return d


def by_key(rows, columns):
    """The rows of each key. A row with a blank key is in no group, so a blank key never matches."""
    groups = {}
    for i, key in zip(rows.index, rows[columns].itertuples(index=False, name=None), strict=True):
        if not any(blank(k) for k in key):
            groups.setdefault(key, []).append(i)
    return groups


def unknown_key(column, key):
    """True for a key of a rule that nobody knows: a blank cell, or a species that only one source row can match."""
    return blank(key) or column == 'species' and key.startswith('? ')


def apply_overlap(ws, question, d):
    """Find all matches of all rules on the full set of selected rows, and only then take rows out.

    Because nothing is removed while the rules are read, the order of the rules has no effect.
    """
    d['also_counted_in'] = [[] for _ in range(len(d))]
    d['whole_in_doubt'] = False
    selected, doubted = d[d['group'] == ''], d[d['group'] == 'contradicted']
    # Rows of a key whose parts are larger than the whole; rows inside a whole; rows that stay beside their whole; for
    # each whole the rows of each record that are its parts under any rule, because two parts with two names need two
    # rules.
    # Rows with a blank key, each with the rows of the other side.
    too_small, inside, beside, added, blanks = set(), [], [], {}, []
    for rule, name in [(rule, name) for rule in ws.rules for name in rule['part']]:
        whole, part = (species_keys(ws, rule, name, named_rows(rule, one, selected[selected['record'] == one]))
                       for one in (rule['whole'], name))
        # A part stays if the number test takes its whole out. The reading sheet counts these rows.
        doubt = by_key(named_rows(rule, rule['whole'], doubted[doubted['record'] == rule['whole']]), rule['on'])
        inside_doubt = [i for key, rows in by_key(part, rule['on']).items() if key in doubt for i in rows]
        d.loc[inside_doubt, 'whole_in_doubt'] = True
        wholes, met = by_key(whole, rule['on']), set()
        for key, rows in by_key(part, rule['on']).items():
            if key not in wholes:
                continue
            met |= {*rows, *wholes[key]}
            # If the number test takes some rows of a whole out, the rows that stay are a piece of it. The part is not
            # compared with a piece and does not go out for it: both stay, as for a rule with partly.
            piece = rule.get('partly') or key in doubt
            if not piece:
                added.setdefault((name, *wholes[key]), set()).update(rows)
            if piece or question.get('overlap') == 'mark':
                beside.append((rule['whole'], name, rows, wholes[key]))
            else:
                inside.append((rule['whole'], name, rows, wholes[key]))
        for side, other in ((whole, part), (part, whole)):
            blanks += [(i, column, other.index) for column in rule['on'] for i, key in side[column].items()
                       if i not in met and unknown_key(column, key)]
    for (_, *whole), rows in added.items():
        # As fractions: as floats, 200 * 1.005 is less than 201, and exactly 0.5% more counted as too much.
        parts, total = (sum(d.loc[at, 'exact']) for at in (sorted(rows), whole))
        if parts > total * (1 + TOLERANCE):
            too_small |= {*rows, *whole}
    # A part goes out only if its whole stays: a whole that one part disproves is no reason to lose the other parts.
    out = too_small | {i for _, _, rows, whole in inside if not too_small & {*whole} for i in rows}
    # Each side names the other only if a row of the other is in the package. So the marks are written here, where the
    # rows that go out are known. If only some rows of a whole go out, its part stays beside the others.
    for whole_name, name, rows, whole in inside + beside:
        rows, rest = ([i for i in side if i not in out] for side in (rows, whole))
        for i, other in [(i, whole_name) for i in rows if rest] + [(i, name) for i in rest if rows]:
            d.at[i, 'also_counted_in'].append(other)
    for i, column, other in blanks:
        if not out.issuperset(other):
            d.at[i, 'also_counted_in'].append(f'not known: blank {column}')
    d.loc[sorted(out), 'group'] = 'inside a whole'
    d.loc[sorted(too_small), 'group'] = 'parts larger than their whole'
    d['also_counted_in'] = ['; '.join(sorted(set(marks))) or 'none' for marks in d['also_counted_in']]
    return d


def same_cells(d):
    """For each used row whose source cell stands in another row too, used or contradicted: the records of the others.

    Two records can read one column, with another year for each number. The number test compares equal years only, so
    it can take a number out under one year and leave it in under the other year.
    """
    cells, found = {}, {}
    d = d[d['group'].isin(['used', 'contradicted'])]
    for i, cell, name, group in zip(d.index, d['cell'], d['record'], d['group'], strict=True):
        cells.setdefault(cell, []).append((i, name, group))
    for rows in cells.values():
        for i, name, group in rows:
            if group == 'used':
                found[i] = {f'{other} (the same cells{", left out as contradicted" * (its != "used")})'
                            for _, other, its in rows if other != name}
    return found


def select_need(ws, question, need, records):
    """Judge the records of one need and put each open row in exactly one group."""
    twins = number_test(ws)
    decisions, frames, near = [], [], set()
    for record in records:
        reasons = judge(ws, need, record)
        rows = record['_']['rows']
        entry = dict(need=need['name'], record=record['id'], conflicts=sorted(reasons),
                     reasons=[reasons[f] for f in (*FACETS, 'species') if f in reasons], open_rows=len(rows))
        if reasons:
            entry.update(verdict='refused', refused=len(rows), frame=rows)
        else:
            frames.append(rows_of(ws, need, record))
        entry['reason'] = '; '.join(entry['reasons'])
        if not reasons and not len(rows):
            entry['reason'] = 'no open row' + (': holds close all its rows' if record['_']['table'].holds else '')
        decisions.append(entry)
    names = ['row_id', 'record', 'group', 'value', 'population', 'species', 'year', 'part', 'region']
    d = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=names)
    if len(d):
        keys = list(zip(d['record'], d['population'], d['part'].fillna(''), d['species'], strict=True))
        d['why'] = ['; '.join(sorted(set(twins['contradicted'].get(k, [])))) for k in keys]
        d['against'] = [twins['against'].get(k, set()) for k in keys]
        d.loc[d['group'] != '', 'why'] = ''  # a row that is out for another cause keeps that cause
        d.loc[d['why'] != '', 'group'] = 'contradicted'
        d = apply_overlap(ws, question, d)
        d.loc[d['group'] == '', 'group'] = 'used'
        same = same_cells(d)
        d['copies'] = [{*twins['names'].get(k, ()), *same.get(i, ())} for i, k in zip(d.index, keys, strict=True)]
        d['same_numbers_as'] = ['; '.join(sorted(copies)) or NO_COPY for copies in d['copies']]
        near |= {name for k, group in zip(keys, d['group'], strict=True) if group == 'used'
                 for name in twins['near'].get(k, ())}
        near |= {name for sides in d.loc[d['group'] == 'contradicted', 'against'] for name, _ in sides}
    for entry in decisions:
        if 'verdict' not in entry:
            mine = d[d['record'] == entry['record']]
            groups = Counter(g.split(':')[0] for g in mine['group'])
            entry.update({g.replace(' ', '_'): groups.get(g, 0) for g in GROUPS}, refused=0)
            out = mine[mine['group'] == 'contradicted']
            entry['against'] = sorted(set().union(*out['against'])) if len(out) else []
            entry['verdict'] = 'accepted' if groups.get('used') else 'accepted, but no row is used'
            require(sum(groups.values()) == entry['open_rows'], f'{entry["record"]}: the groups of rows do not add up')
        entry['digest'] = record_digest(ws, ws.records[entry['record']])
        entry['review'] = review_state(ws, 'record', entry['record'], entry['digest'])[0]
    # `near`: the records that the package names as a copy or as a contradiction, also if no need reads them.
    return dict(need=need, decisions=decisions, rows=d, near=near,
                used=d[d['group'] == 'used'].sort_values(['record', 'source_record']) if len(d) else d)


# ---------------------------------------------------------------------------------------------------------------------
# Step 5: join, and the expectations of the question
# ---------------------------------------------------------------------------------------------------------------------


def join_rows(question, left, right):
    """Pair each left row with its right row: one in each source, which is one source unless same_source is false.

    Two right rows of one source, or two left rows for one right row, stop the build: a join must not multiply rows.
    """
    join = question['join']
    keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]
    where = f'{question["_"]["where"]}: join'
    partners, pairs, taken = by_key(right, keys), [], Counter()
    for i, key in zip(left.index, left[keys].itertuples(index=False, name=None), strict=True):
        found = [] if any(blank(k) for k in key) else partners.get(key, [])
        require(len({right.at[j, 'source'] for j in found}) == len(found),
                f'{where}: a left row has more than one right row from one source')
        for j in found:
            taken[j] += 1
            require(left.at[i, 'cell'] != right.at[j, 'cell'],
                    f'{where}: one number of a source answers both needs, so it would be its own partner: let the two '
                    'needs accept different values')
            bases = (left.at[i, 'm_year_basis'], right.at[j, 'm_year_basis'])
            require('?' not in bases, f'{where}: the source does not state the year basis of a row of a pair, so '
                    'nobody knows if the two years are the same')
            require(bases[0] == bases[1] or set(bases) == {'spawning', 'brood'},
                    f'{where}: the year bases {bases[0]} and {bases[1]} are not the same year')
            for name in ('part', 'region'):
                both = (left.at[i, name], right.at[j, name])
                require(blank(both[0]) or blank(both[1]) or both[0] == both[1],
                        f'{where}: the two rows of a pair are about a different {name}')
            pairs.append((i, j))
    require(all(n == 1 for n in taken.values()), f'{where}: a right row has more than one left row')
    return pairs


def select(ws, question):
    """All of section 8 for one question.

    The rows of each need, the joined pairs and whether the answer is a refusal.
    """
    result = dict(question=question, needs={}, pairs=None)
    for need, records in needs_of(ws, question):
        result['needs'][need['name']] = select_need(ws, question, need, records)
    result['refused'] = [name for name, found in result['needs'].items() if not len(found['used'])]
    if 'join' in question and not result['refused']:
        left, right = (result['needs'][question['join'][side]]['used'] for side in ('left', 'right'))
        result['pairs'] = join_rows(question, left, right)
        require(result['pairs'], f'{question["_"]["where"]}: join: no left row has a partner')
    return result


def check_expectations(ws, result):
    """The competency test of the question. A build whose test fails installs nothing."""
    question, needs = result['question'], result['needs']
    expect, where = question['expect'], question['_']['where']
    decisions = {(d['need'], d['record']): d for found in needs.values() for d in found['decisions']}
    require('none' not in expect, f'{where}: expect: none was expected, but every need has rows')
    for name in expect['use']:
        require(any(d['record'] == name and d.get('used') for d in decisions.values()),
                f"{where}: expect: '{name}' gives no row in the package")
    for item in expect.get('refuse', []):
        found = decisions.get((refuse_need(ws, question, item), item['record']))
        require(found and found['verdict'] == 'refused', f"{where}: expect: '{item['record']}' is not refused")
        require(found['conflicts'] == sorted(item['facets']),
                f"{where}: expect: '{item['record']}' is refused for {', '.join(found['conflicts'])}, not for "
                f'{", ".join(sorted(item["facets"]))}')


def rules_of(ws, result):
    """The overlap rules that name a record of the question. `check` and the reading sheet list the same ones.

    They are in the order of their ids: the order of relations.toml changes nothing in a package.
    """
    judged = {d['record'] for found in result['needs'].values() for d in found['decisions']}
    return sorted([rule for rule in ws.rules if judged & {*rule['part'], rule['whole']}], key=rule_id)


def review_lines(ws, result):
    """One line for the join and for each overlap rule that names a record of the question: digest and review state.

    The kind and the id stand first, as reviews.csv needs them.
    """
    question = result['question']
    things = [('join', question['id'], question['join'])] if 'join' in question else []
    things += [('within', rule_id(rule), rule) for rule in rules_of(ws, result)]
    for kind, name, thing in things:
        digest = digest_of(ws, kind, name, thing)
        yield f'{kind}: {name}: digest {digest}; {review_state(ws, kind, name, digest)[0]}'


def verdict_lines(result):
    """One line for each need and record: verdict, reasons, digest and review state. No cell."""
    for name, found in result['needs'].items():
        for d in found['decisions']:
            counts = {group: d.get(group.replace(' ', '_')) for group in GROUPS}
            rows = ', '.join(f'{group} {n}' for group, n in counts.items() if n)
            against = ', '.join(f'{record} ({facets})' for record, facets in d.get('against', []))
            other = f'; same numbers with another meaning: {against}' if against else ''
            yield (f'{name}: {d["record"]}: {d["verdict"]}: {d["reason"] or rows}; digest {d["digest"]}; '
                   f'{d["review"]}{other}')

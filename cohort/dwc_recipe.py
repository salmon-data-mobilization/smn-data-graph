"""Execute a source-native Darwin Core recipe or an ordered collection of recipes."""
import argparse
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path

from .dwc_checks import check
from .dwc_io import SCHEMA, Tables, derived, inside, pinned_json, records, sheets, state, verify
from .dwc_rules import (DURATION_UNIT, age_fields, depth_labels, duration, fixed, grid_cell, hierarchy,
                        measurement_index, measurement_labels, ptr, rational, relationship,
                        standardize, time_interval, unique)
from .recipe import digest, load, require


def copied(table, source, columns=None):
    cols = columns or [c for c, k in SCHEMA[table]['columns'].items() if k == 'token']
    return {c: source.get(c) for c in cols}


def one(rows, role):
    require(len(rows) == 1, 'expected one ' + role)
    return rows[0]


def route_id(token, routes):
    return one([name for name, rule in routes.items() if token.startswith(rule['prefix'])], 'ID route')


def gsi_key(token, rule, crosswalk, linked, wrong_namespace):
    """Require negative controls on the same candidate set as the positive join."""
    route = rule['kind']
    if route == 'exact':
        return token, None, []
    require(token not in linked, 'direct join also matches transformed route')
    if route == 'substitution':
        before, after = rule['from'], rule['to']
        require(before and token.count(before) == 1, 'substitution needs exactly one match')
        key = token.replace(before, after)
        require(token.replace(before, rule['negative_to']) not in linked and
                (key not in linked or linked[key] != rule['excluded_gear']), 'wrong gear target')
        return key, None, [16]
    require(route == 'v4 crosswalk' and token in crosswalk and token not in wrong_namespace,
            'missing or ambiguous dependent route')
    n, row = crosswalk[token]
    return row[rule['output']], n, [15]


def side_inputs(path, intake, names):
    shared = load(path)
    require(shared.keys() == {'local_packet', 'no_event_route_reason', 'hierarchy', 'depth', 'standardization', 'age',
                              'species', 'suffix_units', 'selectors', 'sheets', 'routes', 'required', 'bundles'},
            'unknown or incomplete source profile')
    require(shared['hierarchy'].keys() == {'kind', 'separator'} and shared['depth'].keys() == {'above', 'basis', 'locator'} and
            shared['standardization'].keys() == {'render', 'period_minutes'} and shared['age'].keys() == {'kind'} and
            shared['selectors'].keys() == {'duration', 'count', 'weight', 'vessel'}, 'invalid rule declaration')
    require(shared['species'] and len(set(shared['species'].values())) == len(shared['species']), 'ambiguous grid species')
    for rule in shared['routes'].values():
        fields = {'exact': set(), 'substitution': {'from', 'to', 'negative_to', 'excluded_gear'},
                  'v4 crosswalk': {'input', 'output', 'scope_column', 'suffix_separator'}}
        require(rule['kind'] in fields and rule.keys() == fields[rule['kind']] | {'kind', 'prefix'} and all(rule.values()),
                'invalid GSI route')
    packet = pinned_json(intake, shared['local_packet'], 'local packet')
    require(packet.keys() == {'note_keys', 'interval_margin'} and packet['note_keys'].keys() <= shared['routes'].keys() and
            all(isinstance(keys, list) and all(isinstance(k, str) and k for k in keys) and len(set(keys)) == len(keys)
                for keys in packet['note_keys'].values()), 'invalid local packet')
    margin = rational(packet['interval_margin'])
    require(margin >= 0, 'negative interval margin')
    files, policies = verify(intake, shared['bundles'])
    head, gsi = records(files['gsi'])
    require({'specimen_id', 'IAgroup'} <= set(head), 'GSI header')
    unique(gsi, 'specimen_id')
    for _, row in gsi:
        route_id(row['specimen_id'], shared['routes'])
    selected = [s for s, archive in shared['sheets'].items() if archive in names]
    workbook = list(sheets(files['workbook']))
    require([s for s, _ in workbook] == list(shared['sheets']), 'unexpected workbook sheets or order')
    head, events = records(files['reference_events'])
    require(set('station_event_id original_event_id event_type year zone station comments'.split()) <= set(head), 'event reference header')
    head, specimens = records(files['reference_specimens'])
    require(set('station_event_id specimen_id original_specimen_id'.split()) <= set(head), 'specimen reference header')
    return dict(shared=shared, files=files, policies=policies, gsi=gsi, workbook=[item for item in workbook if item[0] in selected],
                events=events, specimens=specimens, note_keys=packet['note_keys'], interval_margin=margin)


def archive_tables(out, r, intake, side):
    archive = r['archive']
    shared = side['shared']
    require(r.keys() <= {'kind', 'archive', 'shared', 'station_regex', 'duration', 'bundles', 'absent', 'offsets',
                         'count_equivalents', 'note_type', 'event_join'}, 'unknown archive recipe key')
    require(r['duration'].keys() == {'unit', 'same_event_unit'} and set(r['bundles']) == {'archive'}, 'invalid archive declarations')
    files, policies = verify(intake, r['bundles'])
    own = policies['archive']
    require(type(r['duration']['same_event_unit']) is bool and r['duration']['unit'] == DURATION_UNIT, 'invalid duration rule')
    ref = side['policies']['reference']
    require('dependent' in ref['holds'], 'reference join requires dependent policy')
    selectors = shared['selectors']
    text = {}
    for key in ('event', 'occurrence', 'measurement', 'relationship'):
        if key == 'relationship' and key not in files:
            text[key] = []
            continue
        header, text[key] = records(files[key], dwc=True)
        expected = set(shared['required'][key])
        missing = set(r.get('absent', {}).get(key, []))
        require(expected - set(header) == missing, 'undeclared column presence or absence: ' + key)
        out.raw_text(own, files[key].name, text[key])

    events = unique(text['event'], 'eventID')
    occurrences = unique(text['occurrence'], 'occurrenceID')
    classes, parents, children = hierarchy(events, text['occurrence'], shared['hierarchy'])
    levels, groups, index = measurement_index(events, occurrences, classes, text['measurement'])
    for n, row in text['measurement']:
        group = groups[row['id'], row['occurrenceID'], row['measurementType']]
        members = ';'.join(str(i) for i, _ in group) if len(group) > 1 else None
        out.emit('measurement', copied('measurement', row) | dict(archive=archive, record=n, level=levels[n],
                 repeat_group=derived(members, 'no repeat')), [own], measurement_labels(row, group, shared['suffix_units']))

    for n, row in text['relationship']:
        cls, agrees = relationship(row, classes, parents)
        out.emit('relationship', row | dict(archive=archive, record=n, resource_class=cls,
                 agrees=str(agrees).lower()), [own], [] if agrees else [3])

    mfile, efile = files['measurement'].name, files['event'].name
    haul, gear = {}, {}
    v4_rule = r.get('event_join')
    note_keys = set(side['note_keys'].get(archive, []))
    require(note_keys <= events.keys(), 'missing declared haul note target')
    for event, (n, row) in events.items():
        match = re.fullmatch(r['station_regex'], event)
        require(match, 'unrecognized event ID')
        captures = match.groupdict()
        gear[event] = captures.get('gear')
        outrow = copied('haul', row) | dict(archive=archive, record=n)
        for c in ('zone', 'station', 'gear', 'part1', 'part2'):
            outrow['id_' + c] = derived(captures.get(c), 'no such capture in archive regex')
        i, vessel = one(index[event, '', selectors['vessel']], 'haul vessel row')
        start, end, interval = time_interval(row['eventDate'], r.get('offsets', {}))
        outrow.update(vessel_name=vessel['measurementValue'], vessel_id=vessel['measurementValueID'],
                      vessel_src=ptr(mfile, i, 'measurementValue'), start_utc=start, end_utc=end,
                      interval_minutes=fixed(interval, 6))
        haul[event] = duration(index[event, '', selectors['duration']], row, n, efile, mfile, r['duration'])
        outrow.update(haul[event])
        effort = outrow['duration_minutes']
        labels = depth_labels(row, shared['depth'])
        if effort[2] == 'duration conflict':
            labels.append(7)
        if interval <= 0:
            labels.append(8)
        if effort[0] is not None:
            if row.get('sampleSizeUnit') == r['duration']['unit'] and state(row.get('sampleSizeValue')) == 'value':
                require(rational(effort[0]) == rational(row['sampleSizeValue']), 'K6: sample size differs')
            require(interval <= 0 or abs(rational(effort[0]) - interval) <= side['interval_margin'],
                    'K7: duration differs from interval')
        contributors = [own]
        i, v4 = None, {}
        if v4_rule:
            pool = [(j, v) for j, v in side['events'] if v[v4_rule['scope_column']].startswith(v4_rule['prefix'])]
            i, v4 = one([(j, v) for j, v in pool if v[v4_rule['key']] == event], 'dependent event')
            require(v4['event_type'] == v4_rule['event_type'] and all(v['station_event_id'] != event for _, v in pool),
                    'wrong dependent event scope or namespace')
            contributors.append(ref)
            labels.append(15)
        outrow.update(v4_record=derived(i, shared['no_event_route_reason']), **{'v4_' + c: v4.get(c) for c in ('station_event_id', 'zone', 'station')})
        out.emit('haul', outrow, contributors, labels)
        if event in note_keys:
            i, v = one([(j, v) for j, v in side['events'] if v['station_event_id'] == event], 'haul note')
            require(v['event_type'] == r['note_type'] and v['year'] == row['year'] and v['original_event_id'] not in events,
                    'wrong haul note scope')
            out.emit('haul_note', dict(archive=archive, eventID=event, v4_record=i, v4_station_event_id=v['station_event_id'],
                     comment=v['comments'], comment_src=ptr(side['files']['reference_events'].name, i, 'comments')), [own, ref], [15])

    grid = defaultdict(list)
    linked = {}
    for key, (n, row) in occurrences.items():
        event, cls = row['eventID'], classes[key]
        if cls != 'catch':
            if cls == 'linked':
                linked[key] = gear[event]
            out.emit('specimen', copied('specimen', row) | {'archive': archive, 'record': n, 'class': cls,
                     'parent_catch': derived(parents.get(key), 'parent catch row absent')}, [own], [] if cls == 'linked' else [4])
            continue
        outrow = copied('catch', row) | dict(archive=archive, record=n)
        i, counted = one(index[event, key, selectors['count']], 'catch count')
        count, emof = row['individualCount'], counted['measurementValue']
        require(count == emof or [count, emof] in r.get('count_equivalents', []), 'K5: raw count differs')
        num = rational(count) if state(count) == 'value' else None
        species = shared['species'].get(row['scientificName'])
        labels = []
        if num is None:
            labels.append(6)
        elif num.denominator != 1:
            labels.append(1)
        elif num == 0 and row['occurrenceStatus'] == 'present':
            labels.append(5)
        if 'measurementMethod' not in counted:
            labels.append(19)
        weights = index[event, key, selectors['weight']]
        require(len(weights) <= 1, 'ambiguous catch weight')
        wn, w = weights[0] if weights else (None, {})
        effort = haul[event]
        std, reason = standardize(count, species, effort['duration_minutes'], shared['standardization'])
        outrow.update(count_emof=emof, count_method=counted.get('measurementMethod'), count_src=ptr(mfile, i, 'measurementValue'),
                      species=derived(species, 'not salmon'), catch_weight=w.get('measurementValue'), catch_weight_unit=w.get('measurementUnit'),
                      catch_weight_src=derived(ptr(mfile, wn, 'measurementValue') if w else None, 'no catch weight row'),
                      n_specimen_rows=children[key], minutes=effort['duration_minutes'], minutes_src=effort['duration_src'],
                      minutes_unit_src=effort['duration_unit_src'], std_count_60=derived(fixed(std, 6) if std is not None else None, reason))
        out.emit('catch', outrow, [own], labels)
        if species:
            grid[event, species].append((key, num, std, reason))
    for event in events:
        for species in shared['species'].values():
            out.emit('catch_by_haul_species', grid_cell(grid[event, species]) | dict(archive=archive, eventID=event, species=species), [own])
    return own, linked, occurrences.keys()


def side_tables(out, side, archives):
    shared, p = side['shared'], side['policies']
    crosswalks = {}
    event_refs = {}
    negatives = defaultdict(int)
    for archive in archives:
        rule = shared['routes'][archive]
        if rule['kind'] == 'v4 crosswalk':
            pool = [(i, r) for i, r in side['specimens'] if r[rule['scope_column']].startswith(rule['prefix'])]
            crosswalks[archive] = unique(pool, rule['input'])
            unique(pool, rule['output'])
            event_refs[archive] = unique([(i, r) for i, r in side['events'] if r['station_event_id'].startswith(rule['prefix'])],
                                         'station_event_id')
    wrong_keys = {row['original_event_id'] for _, row in side['events']}
    targets = set()
    for n, row in side['gsi']:
        token = row['specimen_id']
        archive = route_id(token, shared['routes'])
        if archive not in archives:
            continue
        own, linked, all_occurrences = archives[archive]
        rule = shared['routes'][archive]
        if rule['kind'] != 'exact':
            require(token not in all_occurrences, 'direct key in archive occurrence namespace')
        if rule['kind'] == 'substitution':
            require(token.replace(rule['from'], rule['negative_to']) not in all_occurrences, 'wrong gear occurrence exists')
        key, i, labels = gsi_key(token, rule, crosswalks.get(archive), linked, wrong_keys)
        if i is not None:
            # Check the nearest event-namespace construction, without ever using it for joining.
            station = crosswalks[archive][token][1][rule['scope_column']]
            require(token.startswith(station + rule['suffix_separator']), 'cannot evaluate event-suffix negative')
            original_event = event_refs[archive][station][1]['original_event_id']
            candidate = original_event + token[len(station):]
            if candidate != key:
                negatives[archive + '|event suffix differs'] += 1
                require(candidate not in all_occurrences, 'wrong event-suffix candidate matches another occurrence')
        joined = key in linked
        contributors = ([own] if joined else []) + [p['gsi']]
        if i is not None:
            contributors.append(p['reference'])
        require(not joined or (archive, key) not in targets, 'multiple GSI rows per specimen')
        targets.add((archive, key))
        out.emit('gsi', row | dict(route=rule['kind'], join_key=key, v4_record=derived(i, 'not v4 route'),
                 target_archive=archive, specimen=derived(key if joined else None, 'unjoined')), contributors, labels)
        out.raw_text(p['gsi'], side['files']['gsi'].name, [(n, row)])

    age_targets = set()
    age_cols = [c for c, t in SCHEMA['scale_age']['columns'].items() if t == 'token']
    for sheet, rows in side['workbook']:
        archive = shared['sheets'][sheet]
        if archive not in archives:
            continue
        own, linked, _ = archives[archive]
        head = {k: v for k, (v, _) in rows[1].items()}
        cols = {name: one([k for k, h in head.items() if h == name], 'workbook column') for name in age_cols}
        for n, cells in sorted(rows.items()):
            if n == 1:
                continue
            for col in sorted(cells, key=lambda k: (len(k), k)):
                val, typ = cells[col]
                out.emit('raw_cell', dict(file=sheet, record=n, column=col, header=head.get(col), token=(val, typ),
                         cell_type=derived(typ, 'no t attribute')), [p['scales']], [] if head.get(col) else [22])
            outrow = dict(sheet=sheet, row=n, archive=archive)
            for c in age_cols:
                cell = cells.get(cols[c])
                token, typ = cell if cell else ('', None)
                outrow[c], outrow[c + '_t'] = (token, typ), derived(typ, 'no t attribute' if cell else 'no cell')
            key, typ = outrow['Specimen ID']
            joined = typ == 's' and key in linked
            require(not joined or (archive, key) not in age_targets, 'multiple scale rows per specimen')
            if joined:
                age_targets.add((archive, key))
            fields, labels = age_fields(*outrow['ADFG Age'], shared['age'])
            out.emit('scale_age', outrow | fields | dict(specimen=derived(key if joined else None, 'unjoined')),
                     ([own] if joined else []) + [p['scales']], labels + ([] if joined else [17]))
    return dict(negatives)


def build(recipe, intake, output, acceptance=None):
    require(not output.exists(), 'destination already exists')
    recipe = recipe.resolve()
    spec = load(recipe)
    if spec['kind'] == 'dwc-collection':
        require(spec.keys() == {'kind', 'recipes'}, 'unknown collection key')
    paths = [inside(recipe.parent, p) for p in spec['recipes']] if spec['kind'] == 'dwc-collection' else [recipe]
    recipes = [load(p) for p in paths]
    require(recipes and all(r['kind'] == 'dwc' for r in recipes), 'unknown recipe kind')
    configs = {inside(p.parent, r['shared']) for p, r in zip(paths, recipes, strict=True)}
    names = [r['archive'] for r in recipes]
    side = side_inputs(one(list(configs), 'shared specimen source profile'), intake, names)
    order = list(side['shared']['routes'])
    require(names == [a for a in order if a in names], 'invalid archive selection or bundle order')
    # Publish no partial product. Scratch, TSV and Parquet stay on the output filesystem.
    output.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryDirectory(dir=output) as tmp:
            with Tables(Path(tmp)) as tables:
                archives = {r['archive']: archive_tables(tables, r, intake, side) for r in recipes}
                negatives = side_tables(tables, side, archives)
                tables.parquet()
            status = check(Path(tmp), intake, acceptance, negatives)
            manifest_path = Path(tmp) / 'manifest.json'
            manifest = json.loads(manifest_path.read_bytes())
            manifest['acceptance'] = status
            manifest['recipe_sha256'] = {p.name: digest(p) for p in [recipe, *paths, *configs]}
            manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
            for file in Path(tmp).iterdir():
                file.rename(output / file.name)
    except BaseException:
        if not any(output.iterdir()):
            output.rmdir()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('recipe', 'intake', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--acceptance', nargs=2, metavar=('INTAKE_RELATIVE_PACKET', 'SHA256'),
                        help='require the pinned local census to match before retaining outputs')
    args = parser.parse_args()
    packet = dict(zip(('path', 'sha256'), args.acceptance, strict=True)) if args.acceptance else None
    build(args.recipe, args.intake, args.output, packet)


if __name__ == '__main__':
    main()
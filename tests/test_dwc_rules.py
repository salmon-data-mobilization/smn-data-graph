"""Invented cases only: tests of identities, not snapshots of any source edition."""
from fractions import Fraction
import zipfile

import pytest

from cohort.dwc_io import derived, records, sheets, state
from cohort.dwc_recipe import gsi_key, route_id
from cohort.dwc_rules import (age_fields, depth_labels, duration, exact, fixed, grid_cell, hierarchy,
                              measurement_index, measurement_labels, relationship, standardize, time_interval, unique)


def occurrence(key, event='Tow'):
    return dict(id=event, occurrenceID=key, eventID=event, individualCount='')


def test_prefix_parentage_and_nearest_misses():
    rows = list(enumerate(map(occurrence, ('Tow:A:fish', 'Tow:A', 'Tow:B:fish')), 2))
    rule = dict(kind='id-prefix', separator=':')
    classes, parents, counts = hierarchy({'Tow'}, rows, rule)
    assert classes == {'Tow:A': 'catch', 'Tow:A:fish': 'linked', 'Tow:B:fish': 'orphan'}
    assert counts == {'Tow:A': 1}
    for key, parent, agrees in [('Tow:A:fish', 'Tow:A', True), ('Tow:A:fish', 'Tow:B', False),
                                ('Tow:B:fish', 'Tow:B', False), ('Tow:A', 'Tow', False)]:
        assert relationship(dict(resourceID=key, relatedResourceID=parent), classes, parents)[1] == agrees
    for bad in (occurrence('else'), occurrence('Tow:A:other', 'Other'), occurrence('Tow:A')):
        with pytest.raises(ValueError):
            hierarchy({'Tow', 'Other'}, rows + [(10, bad)], rule)
    with pytest.raises(ValueError):
        hierarchy({}, rows, rule)
    reverse_file = dict(id='Other', occurrenceID='Tow:A', measurementType='a', measurementTypeID='b')
    with pytest.raises(ValueError, match='cross-haul'):
        measurement_index({'Other'}, unique(rows, 'occurrenceID'), classes, [(50, reverse_file)])


def test_selector_routes_require_unique_namespace():
    rules = {'A': {'prefix': 'X/'}, 'B': {'prefix': 'Y/'}}
    assert route_id('X/abc', rules) == 'A'
    with pytest.raises(ValueError):
        route_id('X:abc', rules)
    with pytest.raises(ValueError):
        route_id('X/abc', rules | {'C': {'prefix': 'X'}})
    exact_rule = dict(kind='exact')
    assert gsi_key('Case', exact_rule, {}, {}, set()) == ('Case', None, [])
    assert gsi_key('case', exact_rule, {}, {'Case': ''}, set())[0] != 'Case'


def test_substitution_refuses_nearest_wrong_targets():
    rule = {'kind': 'substitution', 'from': '/old/', 'to': '/new/', 'negative_to': '/deep/', 'excluded_gear': 'deep'}
    src = 'one/old/end'
    assert gsi_key(src, rule, {}, {'one/new/end': 'shallow'}, set()) == ('one/new/end', None, [16])
    for bad in ({src: 'shallow'}, {'one/deep/end': 'deep'}, {'one/new/end': 'deep'}):
        with pytest.raises(ValueError):
            gsi_key(src, rule, {}, bad, set())
    for bad in ('one/end', 'one/old/two/old/end'):
        with pytest.raises(ValueError):
            gsi_key(bad, rule, {}, {}, set())


def test_dependent_route_uses_specimen_namespace_not_guessed_event_suffix():
    rule = dict(kind='v4 crosswalk', output='native')
    ref = {'fish-x': (77, {'native': 'station-y:fish-z'})}
    assert gsi_key('fish-x', rule, ref, {'station-y:fish-z': ''}, set()) == ('station-y:fish-z', 77, [15])
    for token, linked, wrong in [('fish-z', {}, set()), ('fish-x', {'fish-x': ''}, set()), ('fish-x', {}, {'fish-x'})]:
        with pytest.raises(ValueError):
            gsi_key(token, rule, ref, linked, wrong)
    with pytest.raises(ValueError):
        unique([(3, {'native': 'k'}), (5, {'native': 'k'})], 'native')


def measurement(value='15', unit='', name='period', iri='q'):
    return dict(measurementValue=value, measurementUnit=unit, measurementType=name, measurementTypeID=iri,
                measurementMethod='', measurementValueID='', measurementUnitID='', measurementID='abc')


def test_duration_retains_all_logical_witnesses_and_unit_authority():
    rows = [(3, measurement()), (8, measurement() | {'measurementID': 'def'})]
    event = dict(sampleSizeValue='15', sampleSizeUnit='minutes')
    def check(rs, *, allow=True, ev=event):
        return duration(rs, ev, 90, 'e', 'm', dict(unit='minutes', same_event_unit=allow))
    d = check(rows)
    assert d['duration_minutes'] == ('15', 'value', '')
    assert d['duration_src'][0] == 'm:3:measurementValue;m:8:measurementValue'
    assert d['duration_unit_src'][0] == 'e:90:sampleSizeUnit'
    assert check([(3, measurement(unit='minutes'))])['duration_unit_src'][0] == 'm:3:measurementUnit'
    cases = [(check([]), 'duration absent'), (check(rows + [(9, measurement('14'))]), 'duration conflict'),
             (check(rows, allow=False), 'duration unit absent'), (check(rows, ev=event | {'sampleSizeValue': '15.0'}), 'duration unit absent'),
             (check([(4, measurement(unit='hours'))]), 'duration unit not minutes'),
             (check([(4, measurement(value='NA'))]), 'duration not numeric')]
    for result, reason in cases:
        assert result['duration_minutes'] == result['duration_unit_src'] == (None, 'null', reason)


def test_measurement_labels_use_the_full_repeat_row():
    m = measurement(name='speed_fast', unit='other')
    assert measurement_labels(m, [(2, m), (3, m)], {'_fast': 'fast'}) == [11, 14]
    assert measurement_labels(m, [(2, m), (3, m | {'measurementValueID': 'different'})], {}) == [21]
    for row, labels in [(measurement(iri=''), [2, 13]), (measurement(value='vessel'), [20]),
                        (measurement('', '', '', ''), [12]), (measurement(value='NA'), [])]:
        assert measurement_labels(row, [(2, row)], {}) == labels


def test_time_and_default_depth_do_not_filter():
    text = '2040-04-02T00:00:00+06/2040-04-01T18:00:00Z'
    start, end, minutes = time_interval(text, {'+06': '+06:00'})
    assert start == end == '2040-04-01T18:00:00Z' and minutes == 0
    for bad in (text, text.replace('+06', ''), text.replace('+06', '+13:90')):
        with pytest.raises(ValueError):
            time_interval(bad, {})
    rule = dict(above='44', basis='default', locator='invented basis')
    assert depth_labels(dict(minimumDepthInMeters='NA', maximumDepthInMeters='45'), rule) == [9, 10]
    assert depth_labels(dict(minimumDepthInMeters='0', maximumDepthInMeters='44'), rule) == []


def test_exact_arithmetic_and_disposition():
    rule = dict(render='half-even-r6', period_minutes=60)
    m = derived('7')
    assert standardize('0', 's', m, rule) == (0, '')
    assert standardize('15', None, m, rule)[1] == 'out of scope: not salmon'
    assert standardize('', 's', m, rule)[1] == 'count not given'
    assert standardize('4', 's', derived(None, 'duration conflict'), rule)[1] == 'duration conflict'
    with pytest.raises(ValueError):
        standardize('4', 's', derived('0'), rule)
    rows = [('a', Fraction(1), Fraction(60, 7), ''), ('b', Fraction(1), Fraction(60, 7), '')]
    assert grid_cell(rows)['std_count_60_sum'][0] == '17.142857'
    assert grid_cell([('z', Fraction(0), Fraction(0), '')])['raw_count_sum'][0] == '0'
    assert grid_cell([])['raw_count_sum'] == (None, 'null', 'no catch row')
    assert grid_cell([])['disposition'] == 'unknown'
    assert grid_cell([('a', None, None, 'count not given')])['std_count_60_sum'][2] == 'component null: count not given'
    assert exact(Fraction('-1234.00000000000000013')) == '-1234.00000000000000013'
    assert fixed(Fraction('0.1000005'), 6) == '0.100000' and fixed(Fraction('0.1000015'), 6) == '0.100002'


def test_age_notation_never_promotes_an_age():
    rule = dict(kind='pending-european', epsilon='1e-9')
    fields, labels = age_fields('5.299999999', None, rule)
    assert labels == [18] and fields['gr_total'] == (9, 'pending (P2)', 'notation not named by a source (P2)')
    assert age_fields('5.3', 'n', rule)[1] == []
    assert set(age_fields('NA', 's', rule)[0].values()) == {(None, 'NA', 'ADFG Age is NA')}
    for bad in [('5.2999999989', 'n'), ('5.3', 's'), ('#N/A', 'e'), ('-2.0', 'n'), ('NA', 'n')]:
        with pytest.raises(ValueError):
            age_fields(*bad, rule)


def test_decoding_and_refusals(tmp_path):
    text = tmp_path / 'event'
    for bad in (b'\xef\xbb\xbfcol\nv\n', b'col\r\nv\r\n', b'col\nv', b'col\nv\textra\n', b'a\ta\nv\tv\n'):
        text.write_bytes(bad)
        with pytest.raises(ValueError):
            records(text, dwc=True)
    text.write_bytes(b'col\n"NA"\n')
    assert records(text, dwc=True)[1] == [(2, {'col': '"NA"'})]
    assert [state(x) for x in [None, '', 'NA', '"NA"', '0']] == ['absent', 'empty', 'NA', 'NA', 'value']
    assert state('#REF!', 'e') == 'error'


def workbook(path, cell):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('xl/workbook.xml', '<w xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheet name="A" r:id="k"/></w>')
        z.writestr('xl/_rels/workbook.xml.rels', '<r><rel Id="k" Target="sheet.xml"/></r>')
        z.writestr('xl/sheet.xml', '<w><sheetData><row r="8">' + cell + '</row></sheetData></w>')


def test_physical_workbook_cells(tmp_path):
    p = tmp_path / 'xls'
    workbook(p, '<c r="Z8"><v>5.1999999999</v></c><c r="AA8" t="e"><v>#REF!</v></c>')
    assert list(sheets(p)) == [('A', {8: {'Z': ('5.1999999999', None), 'AA': ('#REF!', 'e')}})]
    for bad in ['<c r="Z8"><f>1</f><v>1</v></c>', '<c r="A8" t="d"/>', '<c r="A9"/>']:
        workbook(p, bad)
        with pytest.raises(ValueError):
            list(sheets(p))
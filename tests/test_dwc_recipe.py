"""Build a tiny independent edition from its pinned zip members using the public CLI."""
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest

from cohort.dwc_checks import census, compare
from cohort.dwc_io import ESCAPE, SCHEMA, header, unescape, verify
from cohort.dwc_recipe import build
from cohort.recipe import digest, load


def text_table(cols, rows):
    return ('\n'.join(['\t'.join(cols)] + ['\t'.join(r.get(c, '') for c in cols) for r in rows]) + '\n').encode()


def bundle(root, role, files):
    path = root / role
    path.mkdir()
    archive = path / 'bundle.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for key, content in files.items():
            (path / key).write_bytes(content)
            # Fixed ZIP metadata: non-EML editions identify their source by zip digest.
            z.writestr(zipfile.ZipInfo(key), content)
    provenance = path / 'provenance'
    provenance.write_text(f'sha256: {digest(archive)}\nlicence: invented licence\n', encoding='utf-8')
    policy = 'local-only+dependent (v4)' if role == 'reference' else 'local-only'
    text = f'''\n[bundles.{role}]
key = "{role}"
path = "{role}"
zip = 'bundle.zip'
sha256 = '{digest(archive)}'
provenance = 'provenance'
provenance_sha256 = '{digest(provenance)}'
licence = 'invented licence'
doi = 'example.invalid/{role}'
holds = '{policy}'
'''
    if 'eml' in files:
        text += "rights_url = 'urn:test:rights'\n"
    for key, content in files.items():
        text += f"\n[bundles.{role}.members.{key}]\nmember='{key}'\nextracted='{key}'\nsha256='{hashlib.sha256(content).hexdigest()}'\n"
    return text


@pytest.fixture
def edition(tmp_path, request):
    root = tmp_path / 'intake'
    root.mkdir()
    config = tmp_path / 'recipes'
    config.mkdir()
    def tokens(table):
        return [c for c, k in SCHEMA[table]['columns'].items() if k == 'token']
    cols = dict(event=tokens('haul')[:14] + ['year', 'id'], occurrence=tokens('catch')[:9] + ['id'],
                measurement=tokens('measurement'), relationship=tokens('relationship'))
    event = 'Tow:Q'
    key = event + ':alpha'
    fish = key + ':one'
    orphan = event + ':gone:fish'
    sample, unit, duration_unit = getattr(request, 'param', ('9', 'minutes', ''))
    e = dict(eventID=event, id=event, eventDate='2040-06-07T00:00:00Z/2040-06-07T00:09:00Z',
             year='2040', sampleSizeValue=sample, sampleSizeUnit=unit, maximumDepthInMeters='70')
    occ = [dict(id=event, eventID=event, occurrenceID=k, scientificName='Invented fish', individualCount=n,
                occurrenceStatus='present') for k, n in [(key, '0'), (fish, ''), (orphan, '')]]
    meas = [dict(id=event, occurrenceID=o, measurementType=t, measurementTypeID=t, measurementValue=v,
                 measurementUnit=u) for o, t, v, u in [('', 'vessel', 'V', ''), ('', 'duration', '9', duration_unit), (key, 'count', '0', 'fish')]]
    files = dict(eml=b'<eml packageId="edition-X"><intellectualRights><ulink url="urn:test:rights"/></intellectualRights></eml>',
                 event=text_table(cols['event'], [e]), occurrence=text_table(cols['occurrence'], occ),
                 measurement=text_table(cols['measurement'], meas), relationship=text_table(cols['relationship'], [
                     dict(resourceID=orphan, relatedResourceID=key), dict(resourceID=fish, relatedResourceID=key)]))
    recipe = config / 'vessel.toml'
    recipe.write_text("""kind = 'dwc'
archive = 'V'
shared = 'common.toml'
station_regex = '^Tow:(?P<station>[A-Z]+)$'
note_type = 'tow'
[duration]
unit = 'minutes'
same_event_unit = true
""" + bundle(root, 'archive', files), encoding='utf-8')
    packet = root / 'local.json'
    packet.write_text(json.dumps({'note_keys': {'V': [event]}, 'interval_margin': '0.1'}), encoding='utf-8')
    text = f"""no_event_route_reason = 'not applicable'
[local_packet]
path = 'local.json'
sha256 = '{digest(packet)}'
[required]
""" + ''.join(f'{key} = {json.dumps(h)}\n' for key, h in cols.items()) + """
[hierarchy]
kind = 'id-prefix'
separator = ':'
[species]
'Invented fish' = 'example'
'Another fish' = 'other'
[depth]
above = '66'
basis = 'default'
locator = 'invented'
[suffix_units]
[standardization]
period_minutes = 60
render = 'half-even-r6'
[age]
kind = 'pending-european'
[selectors]
vessel = 'vessel'
duration = 'duration'
count = 'count'
weight = 'weight'
[sheets]
Example = 'V'
[routes.V]
kind = 'exact'
prefix = 'Tow:'
"""
    xlsx = io.BytesIO()
    strings = ['Vessel', 'Specimen ID', 'Field Species', 'ADFG Age', 'ADFG Comment', 'Line\nBreak', fish]
    with zipfile.ZipFile(xlsx, 'w') as z:
        z.writestr(zipfile.ZipInfo('xl/workbook.xml'), '<w xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheet name="Example" r:id="s"/></w>')
        z.writestr(zipfile.ZipInfo('xl/_rels/workbook.xml.rels'), '<r><rel Id="s" Target="sheet.xml"/></r>')
        z.writestr(zipfile.ZipInfo('xl/sharedStrings.xml'), '<sst>' + ''.join('<si><t>' + v + '</t></si>' for v in strings) + '</sst>')
        head = ''.join(f'<c r="{col}1" t="s"><v>{i}</v></c>' for i, col in enumerate('ABCDEF'))
        z.writestr(zipfile.ZipInfo('xl/sheet.xml'), '<w><sheetData><row r="1">' + head + '</row><row r="3"><c r="B3" t="s"><v>6</v></c>'
                   '<c r="D3"><v>2.60000000001</v></c><c r="F3"/><c r="G3" t="e"><v>#REF!</v></c></row></sheetData></w>')
    text += bundle(root, 'scales', {'workbook': xlsx.getvalue()})
    text += bundle(root, 'gsi', {'gsi': f'specimen_id,IAgroup\r\n{fish},"x,group"\r\n'.encode()})
    text += bundle(root, 'reference', dict(reference_events=b'station_event_id,original_event_id,event_type,year,zone,station,comments\nTow:Q,abc,tow,2040,q,p,"a\\b\r\nc"\n',
                                           reference_specimens=b'station_event_id,specimen_id,original_specimen_id\n'))
    (config / 'common.toml').write_text(text, encoding='utf-8')
    return recipe, root


def test_full_build_reproducible_and_lossless(edition, tmp_path):
    recipe, intake = edition
    a, b = tmp_path / 'build-a', tmp_path / 'build-b'
    build(recipe, intake, a)
    subprocess.run([sys.executable, '-m', 'cohort.dwc_recipe', recipe, intake, b], check=True)
    assert {f.name: digest(f) for f in a.iterdir()} == {f.name: digest(f) for f in b.iterdir()}
    expected = Path(__file__).parent / 'fixtures/dwc-invented'
    assert {p.stem for p in expected.glob('*.tsv')} == SCHEMA.keys()
    with duckdb.connect() as db:
        for table in SCHEMA:
            parquet = db.read_parquet(str(a / (table + '.parquet')))
            assert parquet.columns == list(header(table)) and set(map(str, parquet.types)) == {'VARCHAR'}
            raw = (a / (table + '.tsv')).read_bytes()
            assert raw == (expected / (table + '.tsv')).read_bytes(), table
            assert raw.endswith(b'\n') and b'\r' not in raw
            rows = raw.decode()[:-1].split('\n')[1:]
            assert parquet.fetchall() == [tuple(unescape(v) for v in line.split('\t')) for line in rows]
    facts = census(a)
    assert json.loads((a / 'manifest.json').read_bytes())['acceptance'] == {
        'status': 'not supplied', 'sha256': None, 'matched_checks': []}
    assert facts['K16.labels']['catch|V|L5'] == 1
    assert facts['K15.grid'] == {'V|reported': 1, 'V|unknown': 1}
    assert facts['K16.labels']['raw_cell||L22'] == 1
    with pytest.raises(ValueError, match='destination already exists'):
        build(recipe, intake, a)
    with pytest.raises(ValueError, match='edition acceptance differs'):
        compare(facts, {'K15.grid': {'V|unknown': 2}})
    with pytest.raises(ValueError, match='edition acceptance differs'):
        compare(facts, {'K15.grid': {'V|unknown': 1}})
    packet = intake / 'acceptance.json'
    packet.write_text(json.dumps({'K15.grid': {'V|unknown': 2}}), encoding='utf-8')
    c = tmp_path / 'rejected'
    with pytest.raises(ValueError, match='edition acceptance differs'):
        build(recipe, intake, c, {'path': packet.name, 'sha256': digest(packet)})
    assert not c.exists()


def test_acceptance_names_only_compared_checks(edition, tmp_path):
    recipe, intake = edition
    packet = intake / 'acceptance.json'
    packet.write_text(json.dumps({'K2.classes': {'V|catch': 1, 'V|orphan': 1, 'V|linked': 1},
                                  'K1.hauls': {'V': 1}}), encoding='utf-8')
    out = tmp_path / 'accepted'
    with pytest.raises(ValueError, match='acceptance packet pin changed'):
        build(recipe, intake, out, {'path': packet.name, 'sha256': '0' * 64})
    assert not out.exists()
    build(recipe, intake, out, {'path': packet.name, 'sha256': digest(packet)})
    assert json.loads((out / 'manifest.json').read_bytes())['acceptance'] == {
        'status': 'compared', 'sha256': digest(packet), 'matched_checks': ['K1.hauls', 'K2.classes']}


def test_changed_local_rule_packet_refused(edition, tmp_path):
    recipe, intake = edition
    (intake / 'local.json').write_bytes(b'{}')
    out = tmp_path / 'rejected'
    with pytest.raises(ValueError, match='local packet pin changed'):
        build(recipe, intake, out)
    assert not out.exists()


@pytest.mark.parametrize('edition', [('3', 'km', 'minutes')], indirect=True)
def test_k6_skips_distance_sample(edition, tmp_path):
    recipe, intake = edition
    out = tmp_path / 'compared'
    build(recipe, intake, out)
    assert 'K6.sample_size' not in census(out)


@pytest.mark.parametrize('edition', [('3', 'minutes', 'minutes')], indirect=True)
def test_k6_refuses_different_minute_values(edition, tmp_path):
    recipe, intake = edition
    out = tmp_path / 'rejected'
    with pytest.raises(ValueError, match='K6: sample size differs'):
        build(recipe, intake, out)
    assert not out.exists()


def test_public_recipes_have_no_row_keys_or_numeric_tolerances():
    directory = Path(__file__).resolve().parents[1] / 'cohort/recipes/dwc'
    recipes = {p: load(p) for p in directory.rglob('*.toml')}
    # Scan even comments for IDs in the declared station namespaces (no private key list in CI).
    patterns = [re.compile(r['station_regex'].removeprefix('^').removesuffix('$'))
                for r in recipes.values() if r.get('kind') == 'dwc']

    def inspect(value, path=()):
        if isinstance(value, dict):
            for k, v in value.items():
                assert k not in {'note_keys', 'interval_margin', 'epsilon'}
                inspect(v, path + (k,))
        elif isinstance(value, list):
            for item in value:
                inspect(item, path)
        elif not isinstance(value, bool):
            try:
                Fraction(value)
            except ValueError:
                return
            # Documented depth default and effort period are not fitted tolerances.
            assert path in {('depth', 'above'), ('standardization', 'period_minutes')}, path

    for p, recipe in recipes.items():
        text = p.read_text(encoding='utf-8')
        assert not any(pattern.search(text) for pattern in patterns), p.name
        inspect(recipe)


def test_verify_both_copies_and_reject_traversal(edition):
    recipe, intake = edition
    bundles = load(recipe)['bundles']
    item = bundles['archive']['members']['event']
    pin = item['sha256']
    item['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='member pin'):
        verify(intake, bundles)
    item['sha256'] = pin
    item['extracted'] = '../outside'
    with pytest.raises(ValueError, match='within'):
        verify(intake, bundles)
    item['extracted'] = 'event'
    (intake / 'archive/event').write_bytes(b'replaced')
    with pytest.raises(ValueError, match='extracted file'):
        verify(intake, bundles)
    (intake / 'archive/bundle.zip').write_bytes(b'not a zip')
    with pytest.raises(ValueError, match='bundle pin'):
        verify(intake, bundles)


def test_wire_escape_is_one_pass():
    raw = 'a\\n\n\r\t"NA"'
    assert raw.translate(ESCAPE) == r'a\\n\n\r\t"NA"'
    assert unescape(raw.translate(ESCAPE)) == raw
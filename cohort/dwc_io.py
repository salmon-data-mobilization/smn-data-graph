"""Pinned sources, lossless readers and the two serializations of a DwC table."""
import csv
import hashlib
import io
import json
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from contextlib import ExitStack
from pathlib import Path

import duckdb

from .recipe import digest, require


SCHEMA = json.loads(Path(__file__).with_name('dwc_schema.json').read_bytes())
POLICY = ('src', 'licence', 'edition', 'attribution', 'holds')
ESCAPE = str.maketrans({'\\': r'\\', '\t': r'\t', '\r': r'\r', '\n': r'\n'})
UNESCAPE = {'\\': '\\', 't': '\t', 'r': '\r', 'n': '\n'}
ESCAPED = re.compile(r'\\([\\trn])')


def unescape(field: str) -> str:
    return ESCAPED.sub(lambda m: UNESCAPE[m[1]], field)


def inside(root, relative):
    name = Path(relative)
    path = (root / name).resolve()
    require(not name.is_absolute() and '..' not in name.parts and path.is_relative_to(root.resolve()),
            'path must stay within its declared root')
    return path


def pinned_json(root, pin, role):
    require(pin.keys() == {'path', 'sha256'}, 'invalid ' + role + ' declaration')
    raw = inside(root, pin['path']).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin['sha256'], role + ' pin changed')
    return json.loads(raw)


def verify(intake, bundles):
    """Hash the container and both copies of every declared member before decoding."""
    files, policies = {}, {}
    for role, spec in bundles.items():
        require(spec.keys() <= {'key', 'path', 'zip', 'sha256', 'provenance', 'provenance_sha256', 'doi',
                                'licence', 'holds', 'members', 'rights_url'} and spec['members'], 'invalid bundle declaration')
        root = inside(intake, spec['path'])
        archive = inside(root, spec['zip'])
        require(digest(archive) == spec['sha256'], 'bundle pin changed')
        provenance = inside(root, spec['provenance'])
        require(digest(provenance) == spec['provenance_sha256'], 'provenance pin changed')
        lines = provenance.read_text(encoding='utf-8').splitlines()
        require(f"sha256: {spec['sha256']}" in lines and f"licence: {spec['licence']}" in lines,
                'declared licence or edition not in provenance')
        require(spec['holds'] in ('local-only', 'local-only+dependent (v4)'), 'unsupported hold')
        with zipfile.ZipFile(archive) as z:
            for key, item in spec['members'].items():
                require(item.keys() == {'member', 'extracted', 'sha256'}, 'invalid member declaration')
                file = inside(root, item['extracted'])
                require(z.namelist().count(item['member']) == 1, 'member missing or ambiguous')
                with z.open(item['member']) as member:
                    require(hashlib.file_digest(member, 'sha256').hexdigest() == item['sha256'] == digest(file),
                            'extracted file or member pin changed')
                require(key not in files, 'ambiguous input role')
                files[key] = file
        edition = 'sha256:' + spec['sha256']
        if 'eml' in spec['members']:
            root_xml = ET.parse(files['eml']).getroot()
            edition = root_xml.attrib['packageId']
            require(edition and any(link.get('url') == spec['rights_url'] for link in
                    root_xml.findall('.//{*}intellectualRights//{*}ulink')), 'unassessed EML rights')
        policies[role] = dict(zip(POLICY, (spec['key'], spec['licence'], edition,
                                           'doi:' + spec['doi'], spec['holds']), strict=True))
    return files, policies


def records(path, *, dwc=False):
    text = path.read_bytes().decode('utf-8')
    require(not text.startswith('\ufeff'), 'unexpected BOM')
    if dwc:
        require(text.endswith('\n') and '\r' not in text, 'expected LF-terminated DwC text')
        rows = (line.split('\t') for line in text[:-1].split('\n'))
    else:
        rows = csv.reader(io.StringIO(text, newline=''), strict=True)
    header = next(rows)
    require(header and all(header) and len(header) == len(set(header)), 'invalid text header')
    return header, [(i, dict(zip(header, row, strict=True))) for i, row in enumerate(rows, 2)]


def sheets(path, selected=None):
    """Decode physical worksheet rows and cells; no inference by a spreadsheet engine."""
    with zipfile.ZipFile(path) as z:
        book = ET.fromstring(z.read('xl/workbook.xml'))
        rels = {r.attrib['Id']: r.attrib['Target'] for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(t.text or '' for t in si.iterfind('.//{*}t'))
                       for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('{*}si')]
        for sheet in book.findall('.//{*}sheet'):
            if selected is not None and sheet.attrib['name'] not in selected:
                continue
            target = rels[sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']]
            member = posixpath.normpath(posixpath.join('xl', target)).lstrip('/')
            xml = ET.fromstring(z.read(member))
            rows = {}
            for row in xml.findall('.//{*}sheetData/{*}row'):
                n = int(row.attrib['r'])
                require(n > 0 and n not in rows, 'invalid workbook row')
                cells = {}
                for c in row.findall('{*}c'):
                    m = re.fullmatch('([A-Z]+)([1-9][0-9]*)', c.attrib['r'])
                    require(m and int(m[2]) == n and m[1] not in cells, 'invalid cell address')
                    token, typ = c.findtext('{*}v', ''), c.get('t')
                    require(typ in (None, 's', 'n', 'e') and c.find('{*}f') is None, 'unsupported workbook cell')
                    if typ == 's' and token:
                        require(token.isdecimal() and int(token) < len(strings), 'invalid shared string index')
                        token = strings[int(token)]
                    cells[m[1]] = token, typ
                rows[n] = cells
            yield sheet.attrib['name'], rows


def state(token, typ=None):
    if typ == 'e':
        return 'error'
    if token is None:
        return 'absent'
    if token == '':
        return 'empty'
    return 'NA' if token in ('NA', '"NA"') else 'value'


def derived(value, reason='', status=None):
    if value is None:
        require(reason, 'null requires a reason')
    return (value, status or ('null' if value is None else 'value'), reason if value is None or status else '')


def header(table):
    for col, kind in SCHEMA[table]['columns'].items():
        yield col
        if kind == 'token' or kind.startswith('?'):
            yield col + '_state'
        if kind.startswith('?'):
            yield col + '_reason'


class Tables(ExitStack):
    def __init__(self, directory):
        super().__init__()
        self.directory = directory
        self.streams = {}
        for name in SCHEMA:
            stream = self.enter_context((directory / (name + '.tsv')).open('x', encoding='utf-8', newline=''))
            stream.write('\t'.join(c.translate(ESCAPE) for c in header(name)) + '\n')
            self.streams[name] = stream

    def emit(self, table, row, policies, labels=()):
        row = row | {c: ';'.join(p[c] for p in policies) for c in POLICY}
        row['labels'] = ';'.join('L' + str(n) for n in sorted(set(labels)))
        fields = []
        for col, kind in SCHEMA[table]['columns'].items():
            val = row[col]
            if kind == 'token':
                token, typ = val if isinstance(val, tuple) else (val, None)
                fields.extend(('' if token is None else token, state(token, typ)))
            elif kind.startswith('?'):
                value, status, reason = val
                fields.extend(('' if value is None else str(value), status, reason))
            else:
                require(val is not None, 'missing required output: ' + col)
                fields.append(str(val))
        self.streams[table].write('\t'.join(v.translate(ESCAPE) if re.search(r'[\\\t\r\n]', v) else v for v in fields) + '\n')

    def raw_text(self, policy, name, rows):
        for n, row in rows:
            for pos, (col, token) in enumerate(row.items(), 1):
                self.emit('raw_cell', dict(file=name, record=n, column=pos, header=col, token=token,
                          cell_type=derived(None, 'not a workbook cell')), [policy])

    def parquet(self):
        self.close()
        with duckdb.connect(config={'threads': 1}) as db:
            db.create_function('unwire', unescape)
            for table in SCHEMA:
                names = list(header(table))
                fields = {name: 'VARCHAR' for name in names}
                view = db.read_csv(str(self.directory / (table + '.tsv')), columns=fields,
                                   header=True, delimiter='\t', quotechar='', escapechar='',
                                   na_values='', auto_detect=False, parallel=False)
                exprs = []
                for c in names:
                    col = '"' + c.replace('"', '""') + '"'
                    exprs.append(f"CASE WHEN contains({col}, chr(92)) THEN unwire({col}) ELSE coalesce({col}, '') END AS {col}")
                view.project(', '.join(exprs)).write_parquet(str(self.directory / (table + '.parquet')),
                                                            compression='zstd', row_group_size=16384)
        manifest = dict(duckdb=duckdb.__version__, threads=1, compression='zstd', row_group_size=16384,
                        parquet_type='VARCHAR, logical token, never NULL', tsv='UTF-8, LF, single-pass backslash escapes',
                        verification='single_read until independently scored', semantics='source-native; pending')
        (self.directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
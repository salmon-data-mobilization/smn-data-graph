"""Source tables and documents: pins, the two readers, the SQL guard, the holds and the mask, and the parse rules."""

import csv
import functools
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import tomllib

from question_package.terms import Fault, check_keys, read_toml, require, sha256_bytes, text

TOP = {'workspace.toml', 'sources.toml', 'holds.toml', 'relations.toml', 'reviews.csv'}  # the files of a workspace
MISSING = {'', 'na', 'n/a', 'null', 'nd', '.'}
NUMBER = re.compile(r'[+-]?([0-9]+|[0-9]{1,3}(,[0-9]{3})+)(\.[0-9]+)?([eE][+-]?[0-9]+)?')
YEARS = (1800, 2100)
ROW = '__source_record__'  # the record number in every table that record text can see; no source column has this name
SETTINGS = (
    'threads=1',
    "memory_limit='4GB'",
    "temp_directory=''",
    'autoinstall_known_extensions=false',
    'autoload_known_extensions=false',
    'allow_community_extensions=false',
    'python_enable_replacements=false',
    'python_scan_all_frames=false',
    'enable_external_access=false',
    "TimeZone='UTC'",  # the zone of the machine must not decide the year of a row
    'lock_configuration=true',
)
NODES = {'CONSTANT', 'COLUMN_REF', 'COMPARISON', 'CONJUNCTION', 'CAST', 'TYPE', 'OPERATOR', 'CASE', 'BETWEEN',
         'FUNCTION'}
FUNCTIONS = {'year', 'try_strptime', '||', '~~', '!~~', '~~*', '!~~*', 'substr', 'left', 'right', 'trim', 'replace',
             'regexp_full_match', 'regexp_extract', 'nullif', 'coalesce', 'concat_ws', 'lower', 'upper'}
SOURCE_KEYS = {'title', 'publisher', 'citation', 'landing_page', 'license', 'redistribution', 'folder', 'tables',
               'documents'}
HOLD_KEYS = {'where', 'rows', 'open_columns', 'why'}


def connect(external=False):
    """A DuckDB connection that cannot reach a file, the network or a Python variable, and cannot be opened again.

    Workspace text runs only on such a connection. `external` is for the second reader alone, which must read one file.
    """
    db = duckdb.connect(':memory:')
    for setting in SETTINGS:
        if not (external and setting.startswith('enable_external_access')):
            db.execute(f'set {setting}')
    return db


@functools.cache
def parser():
    """One connection that only parses expressions. It never holds a table, so all expressions can share it."""
    return connect()


def wrapped(expression):
    """An expression as it is put into a query.

    On lines of its own, as it was parsed, so that a comment cannot cut the query.
    """
    return f'(\n{expression}\n)'


def run(db, sql, where):
    """Run SQL that holds workspace text.

    A database message can quote a cell, so only the class of the error is shown.
    """
    try:
        return db.execute(sql).fetchdf()
    except duckdb.Error as error:
        raise Fault(f'{where}: the database refused the expression ({type(error).__name__})') from None


def guard(expression, columns, where):
    """Check one expression of the workspace before it runs, and return the columns that it reads.

    The settings of the connection stop files and the network, but not a subquery, a window or error(). So the
    expression is parsed alone, and only listed node classes and functions pass. It must also parse inside a cast, as
    it runs: the parser gives no sign of a WINDOW clause after an expression that closes its own parenthesis.
    """
    require(isinstance(expression, str) and expression.strip(), f'{where}: expected an expression')
    forms = [f'select {wrapped(expression)}', f'select cast({wrapped(expression)} as varchar)']
    try:
        found = parser().execute('select json_serialize_sql(?), json_serialize_sql(?)', forms).fetchone()
    except duckdb.Error as error:
        raise Fault(f'{where}: the expression cannot be parsed ({type(error).__name__})') from None
    trees = [json.loads(text) for text in found]
    require(all(not tree.get('error') and len(tree['statements']) == 1 for tree in trees),
            f'{where}: expected one expression that DuckDB can parse')
    node = trees[0]['statements'][0]['node']
    plain = (
        node.get('type') == 'SELECT_NODE'
        and len(node['select_list']) == 1
        and node['from_table']['type'] == 'EMPTY'
        and node['where_clause'] is None
        and not node['cte_map']['map']
        and not node['modifiers']
        and not node['group_expressions']
        and node['having'] is None
        and node['qualify'] is None
        and node['sample'] is None
    )
    require(plain, f'{where}: expected one expression, with no FROM, WHERE, WITH or second item')
    used = set()
    walk(node['select_list'][0], set(columns), where, used)
    return used


def walk(node, columns, where, used):
    """Visit every node of a parsed expression. A node class or a function that is not listed stops the workspace."""
    if isinstance(node, list):
        for item in node:
            walk(item, columns, where, used)
        return
    if not isinstance(node, dict):
        return
    if 'class' in node:
        kind = node['class']
        require(kind in NODES, f'{where}: {kind.lower().replace("_", " ")} is not allowed in an expression')
        if kind == 'COLUMN_REF':
            names = node['column_names']
            require(len(names) == 1, f'{where}: a column name has no table prefix')
            require(names[0] in columns, f"{where}: the table has no column '{names[0]}'")
            used.add(names[0])
        if kind == 'FUNCTION':
            name = node['function_name'].lower()
            require(name in FUNCTIONS, f"{where}: the function '{name}' is not allowed")
            require(node.get('filter') is None and not node.get('distinct') and not node['order_bys']['orders']
                    and not node.get('schema') and not node.get('catalog'),
                    f"{where}: the function '{name}' has a clause that is not allowed")
    for value in node.values():
        walk(value, columns, where, used)


def blank(value):
    """True for a cell that the source left blank, whatever form pandas gives it (None, NA or NaN)."""
    return value is None or value is pd.NA or value != value


def clean(cell):
    """The text of a cell as holds, keys and codes see it: no outer, double or no-break space, and None if blank."""
    cell = ' '.join(cell.replace('\u00a0', ' ').split())
    return None if cell.lower() in MISSING else cell


def number(cell):
    """The exact value of a printed number, or None if the cell is not a number in the one strict form."""
    try:
        return Decimal(cell.replace(',', '')) if not blank(cell) and NUMBER.fullmatch(cell) else None
    except InvalidOperation:  # an exponent of 19 digits or more: Decimal cannot hold it
        return None


def year(cell):
    """A whole year from 1800 to 2100, or None. A year is never rounded."""
    if blank(cell) or not re.fullmatch('[0-9]{4}', cell):
        return None
    return int(cell) if YEARS[0] <= int(cell) <= YEARS[1] else None


def inside(path, folder):
    """True if the file is inside the folder after every link is resolved."""
    return path.resolve().is_relative_to(folder.resolve())


def read_sources(workspace):
    """Read sources.toml. Each source is then checked alone, so that a fault in one does not hide the others."""
    data = read_toml(workspace / 'sources.toml', 'sources.toml')
    require(data, 'sources.toml: no source')
    return data


def one_of(path, files):
    """True if a file is one of some files, also under another name: through a link, or as a hard link."""
    return any(file.is_file() and path.samefile(file) for file in files)


def own_file(workspace, path):
    """True for a file that the program reads as a part of the workspace, for example holds.toml or a record file."""
    folders = [workspace / part for part in ('records', 'questions')]
    read = [*(workspace / name for name in TOP), *(file for folder in folders for file in folder.glob('*.toml'))]
    return path.resolve().parent in [folder.resolve() for folder in folders] or one_of(path, read)


def table_files(workspace, source):
    """The files that a source names as its tables, also if the source has a fault. None of them can be a document."""
    tables = source.get('tables') if isinstance(source, dict) else None
    entries = tables.values() if isinstance(tables, dict) else tables if isinstance(tables, list) else ()
    paths = [workspace / str(source.get('folder')) / str(entry.get('file'))
             for entry in entries if isinstance(entry, dict)]
    return {path.resolve() for path in paths if '\0' not in str(path)}  # locate_source names a NUL as a fault


def locate_source(workspace, name, source):
    """Check the form of one source and find its files. A source that fails here cannot be used at all."""
    where = f"sources.toml: source '{name}'"
    require(re.fullmatch('[a-z][a-z0-9-]*', name), f'{where}: a source id has lower-case letters, digits and hyphens')
    check_keys(source, SOURCE_KEYS, where, SOURCE_KEYS - {'documents'})
    source['folder'] = (workspace / text(source['folder'], f'{where}: folder')).resolve()
    require(isinstance(source['tables'], dict) and source['tables'], f'{where}: expected one table or more')
    require(isinstance(source.get('documents', {}), dict), f'{where}: documents: expected a table for each document')
    for kind, keys in (('tables', {'file', 'publisher_file'}), ('documents', {'file', 'sha256'})):
        for item, entry in source.setdefault(kind, {}).items():
            check_keys(entry, keys, f'{where}: {kind}.{item}', keys)
            for key in keys:
                text(entry[key], f'{where}: {kind}.{item}: {key}')
            require(not Path(entry['file']).is_absolute(),
                    f'{where}: {kind}.{item}: file is a path inside the folder of the source, not one of this machine')
            entry['path'] = source['folder'] / entry['file']
            require(entry['path'].is_file() and inside(entry['path'], source['folder']),
                    f'{where}: {kind}.{item}: the file is missing or is not inside the folder of the source')
            require(not own_file(workspace, entry['path']),
                    f'{where}: {kind}.{item}: a file of this workspace is no file of a publisher')
    return source


def describe_source(name, source):
    """Every key that describes a source is filled, so that a reader of the package can find the publisher's file."""
    where = f"sources.toml: source '{name}'"
    for key in sorted(SOURCE_KEYS - {'tables', 'documents', 'folder'}):
        text(source[key], f'{where}: {key}')
    require(source['redistribution'] in ('confirmed', 'unconfirmed'),
            f'{where}: redistribution is "confirmed" or "unconfirmed"')


def parse_toml(data, name):
    """Parse the bytes of a TOML file that was read one time, so that its digest is the digest of what is used.

    A parser message can show a line of the file, so only the place is given.
    """
    try:
        return tomllib.loads(data.decode('utf-8'))
    except ValueError:
        raise Fault(f'{name}: the file is not valid TOML in UTF-8') from None


def load_holds(workspace, trusted):
    """Read holds.toml one time, and use the same bytes for the digest and for the rules.

    The message never shows the digest of the present file: a digest that the program prints is one that a
    person pastes.
    """
    data = (workspace / 'holds.toml').read_bytes()
    require(sha256_bytes(data) == trusted, 'holds.toml is not the approved file')
    holds = parse_toml(data, 'holds.toml')
    check_keys(holds, {'table'}, 'holds.toml', {'table'})
    require(isinstance(holds['table'], list), 'holds.toml: expected one [[table]] or more')
    tables, pinned = {}, {}
    for entry in holds['table']:
        require(isinstance(entry, dict), 'holds.toml: table: expected a table')
        key = (entry.get('source'), entry.get('table'))
        where = f'holds.toml: table {key[0]}/{key[1]}'
        check_keys(entry, {'source', 'table', 'sha256', 'open', 'hold'}, where, {'source', 'table', 'sha256'})
        require(all(isinstance(part, str) for part in key), f'{where}: source and table are names')
        require(key not in tables, f'{where}: named two times')
        require(re.fullmatch('[0-9a-f]{64}', str(entry['sha256'])), f'{where}: sha256 is 64 hexadecimal digits')
        require(isinstance(entry.setdefault('hold', []), list), f'{where}: hold is a list of [[table.hold]]')
        if not entry['hold']:
            text(entry.get('open'), f'{where}: a table without a hold says why it is open, in the key open')
        for n, hold in enumerate(entry['hold']):
            place = f'{where}: hold {n + 1}'
            check_keys(hold, HOLD_KEYS, place, HOLD_KEYS)
            text(hold['why'], f'{place}: why')
            require(type(hold['rows']) is int and hold['rows'] > 0,
                    f'{place}: rows is the exact number of rows that the hold closes')
            require(isinstance(hold['open_columns'], list) and all(isinstance(c, str) for c in hold['open_columns']),
                    f'{place}: open_columns is a list of column names')
        twin = pinned.setdefault(entry['sha256'], key)
        require(twin == key,
                f'{where}: it has the same SHA-256 as the table {twin[0]}/{twin[1]}; a second name for a table would '
                f'open the rows that its holds close')
        tables[key] = entry
    return tables, sha256_bytes(data)


def decode(data):
    """The text of a source file and the name of its encoding."""
    try:
        return data.decode('utf-8-sig'), 'utf-8'
    except UnicodeDecodeError:
        return data.decode('latin-1'), 'latin-1'


def records_of(content):
    """The records of a CSV text.

    A blank line is no record, except in a table of one column, as in the second reader.
    """
    reader = csv.reader(io.StringIO(content, newline=''))
    header = next(reader, None)
    names = [name for name in header or [] if name]
    # The database reads names without regard to case, so `Stock` and `stock` are one name two times.
    require(names and len({name.lower() for name in names}) == len(names),
            'the header is blank or names a column two times')
    return header, (row if row else [''] for row in reader if row or len(header) == 1)


class Table:
    """One pinned source table. Only `frame` (the masked table) ever reaches record text."""

    def __init__(self, source, name, entry, pin):
        """Hash the bytes before a row is read: a changed file must stop here, whatever its date."""
        self.id, self.source, self.name, self.where = f'{source}/{name}', source, name, f'table {source}/{name}'
        self.path, self.file, self.publisher_file = entry['path'], entry['file'], entry['publisher_file']
        data = self.path.read_bytes()
        self.sha256 = sha256_bytes(data)
        require(self.sha256 == pin['sha256'], f'{self.where}: the file is not the one that holds.toml pins')
        self.content, self.encoding = decode(data)
        require(self.encoding == 'utf-8' or not re.search('[\x80-\x9f]', self.content),
                f'{self.where}: the file is not UTF-8 or latin-1: make a UTF-8 copy')
        try:
            self.cells, _ = records_of(self.content)
        except (ValueError, csv.Error):
            raise Fault(f'{self.where}: the header is blank or names a column two times; case makes no '
                        'difference') from None
        # A publisher's file can have columns without a name. The file must not change, so they stay: nothing can
        # name them, and so no hold, record or key can read them.
        self.header = [name for name in self.cells if name]
        require(not any(name.startswith(ROW) for name in self.header),
                f'{self.where}: a column has a name that the program keeps for itself')
        self.holds, self.frame, self.closed, self.printed, self.rows = pin['hold'], None, {}, {}, 0

    def check_holds(self):
        """Parse each hold before a row is loaded, and return the columns that the holds read."""
        needed = set()
        for n, hold in enumerate(self.holds):
            where = f'holds.toml: {self.where}: hold {n + 1}'
            hold['id'] = f'{self.id}#{n + 1}'
            needed |= guard(hold['where'], self.header, where)
            for column in hold['open_columns']:
                require(column in self.header, f"{where}: the table has no column '{column}'")
            require(set(self.header) - set(hold['open_columns']), f'{where}: it leaves every column open')
        return needed

    def load(self, columns):
        """First reader. Keep only the named columns, apply the holds, and leave only the masked table behind."""
        columns = [c for c in self.header if c in columns]
        places = [self.cells.index(c) for c in columns]
        width, taken = len(self.cells), {c: [] for c in columns}
        try:
            for row in records_of(self.content)[1]:
                self.rows += 1
                require(len(row) == width,
                        f'{self.where}: record {self.rows + 1} does not have one cell for each column')
                for column, place in zip(columns, places, strict=True):
                    taken[column].append(row[place])
        except csv.Error:
            raise Fault(f'{self.where}: the file is not a CSV table that the first reader can read') from None
        self.content = None
        raw = pd.DataFrame({c: pd.array([clean(v) for v in values], dtype='string') for c, values in taken.items()})
        closed = self.close_rows(raw)
        for column in columns:
            shut = closed[column]
            self.closed[column] = shut
            self.printed[column] = [None if s else v for v, s in zip(taken[column], shut, strict=True)]
            raw[column] = raw[column].mask(shut)
        raw[ROW] = np.arange(2, self.rows + 2)
        self.frame = raw

    def close_rows(self, raw):
        """Evaluate every hold on the source table, on a connection of its own, before any record text runs.

        A null result closes the row. A cell stays open only if every hold that matches its row lists its column.
        """
        closed = {c: np.zeros(self.rows, dtype=bool) for c in raw.columns}
        if not self.holds:
            return closed
        db = connect()
        try:
            db.register('t', raw)
            for hold in self.holds:
                where = f'holds.toml: hold {hold["id"]}'
                hit = run(db, f'select cast({wrapped(hold["where"])} as boolean) as hit from t', where)['hit']
                shut = ~hit.astype('boolean').eq(False).fillna(False).to_numpy(dtype=bool)
                require(int(shut.sum()) == hold['rows'],
                        f'{where}: it does not close the number of rows that it states')
                for column in raw.columns:
                    if column not in hold['open_columns']:
                        closed[column] |= shut
        finally:
            db.close()
        return closed


def second_read(table):
    """Second reader, for the control at the end: DuckDB reads the file again, alone on its own connection."""
    db = connect(external=True)
    given = [name or f'{ROW}{place}' for place, name in enumerate(table.cells)]  # a column without a name gets one
    names = ', '.join("'" + c.replace("'", "''") + "': 'varchar'" for c in given)
    try:
        frame = db.execute(
            f"""select * from read_csv(?, all_varchar=true, header=true, delim=',', quote='"', escape='"',
            auto_detect=false, hive_partitioning=false, nullstr='', encoding='{table.encoding}',
            columns={{{names}}})""",
            [str(table.path)],
        ).fetchdf()
    except duckdb.Error as error:
        raise Fault(f'{table.where}: the second reader cannot read the file ({type(error).__name__})') from None
    finally:
        db.close()
    require(len(frame) == table.rows, f'{table.where}: the two readers do not find the same number of rows')
    return frame


def read_document(source_id, source, name, table_files, pinned):
    """The text of a publisher's document. A table is never a document.

    A quote test on a table would answer guesses about cells. holds.toml names a table by its bytes, so it stays
    closed if sources.toml no longer names it, or if its source has a fault.
    """
    entry = source['documents'][name]
    data = entry['path'].read_bytes()
    where = f"sources.toml: source '{source_id}': documents.{name}"
    require(sha256_bytes(data) == entry['sha256'], f'{where}: the file is not the one that sources.toml pins')
    require(entry['sha256'] not in pinned and not one_of(entry['path'], table_files),
            f'{where}: a file that is a table of a source cannot be a document')
    return decode(data)[0]

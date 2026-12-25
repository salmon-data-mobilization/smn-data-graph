"""Helpers for the question package tests.

The tests use the program only from the outside: `main(arguments)`, the exit code, the printed text and the files of
the package. Two kinds of workspace are used, both invented:

- a copy of `tests/fixtures/question_package`, for faults and for the package as a whole;
- small workspaces that a test describes in Python (`source`, `record`, `need`, `question`, `make_workspace`).
"""

import contextlib
import csv
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/question_package'
SNAPSHOT = ROOT / 'competency/snapshots/class-hierarchy.json'
WRITING = os.O_WRONLY | os.O_RDWR


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_csv(path):
    with Path(path).open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows):
    """Write rows that `read_csv` gave, so that a test can change one cell of a package table."""
    with Path(path).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


# --- The network is blocked -------------------------------------------------------------------------------------------

@pytest.fixture(scope='module', autouse=True)
def network():
    """Stop each use of the network, and fail the module if one was tried, also if the program hid the error."""
    tried = []

    def refuse(*arguments, **options):
        tried.append(arguments[1:])
        raise OSError('the tests have no network')

    start = subprocess.Popen.__init__

    def start_without_network(self, command, *arguments, **options):
        words = [str(word) for word in command] if isinstance(command, (list, tuple)) else str(command).split()
        if words[0].endswith('curl') or {'ls-remote', 'fetch', 'clone', 'pull'} & set(words):
            tried.append(words)
            command = ['false']  # the same as git and curl without a network: an exit code that is not 0
        start(self, command, *arguments, **options)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, 'connect', refuse)
        patch.setattr(socket.socket, 'connect_ex', refuse)
        patch.setattr(socket, 'getaddrinfo', refuse)
        patch.setattr(subprocess.Popen, '__init__', start_without_network)
        yield tried
    assert not tried, f'a command used the network: {tried}'


# --- Run a command ----------------------------------------------------------------------------------------------------

@dataclass
class Result:
    code: int
    out: str
    err: str
    package: 'Package'

    @property
    def text(self):
        return self.out + self.err


def run_main(arguments):
    """Call the command line function in this process. An argument fault of argparse ends with SystemExit."""
    from question_package.__main__ import main
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code if isinstance(stop.code, int) else int(stop.code is not None)
            err.write('' if isinstance(stop.code, int) or stop.code is None else str(stop.code))
    return code, out.getvalue(), err.getvalue()


def whole(number):
    """A pattern for a number that stands alone, so that 3 is not found in 13."""
    return re.compile(rf'(?<![\w.,]){number}(?![\w]|[.,]\d)')


def assert_fault(result, *words):
    """The command stopped with exit code 1, and one line names the place and the kind of the fault.

    A word is a text (without regard to case) or a pattern.
    """
    def has(line, word):
        return word.search(line) if isinstance(word, re.Pattern) else word.lower() in line.lower()

    assert result.code == 1, f'exit {result.code}: {result.text}'
    lines = result.text.splitlines()
    assert any(all(has(line, word) for word in words) for line in lines), f'no line has {words}: {result.text}'


def assert_passes(result):
    assert result.code == 0, f'exit {result.code}: {result.text}'
    return result


# --- A workspace on disk ----------------------------------------------------------------------------------------------

class Workspace:
    """A workspace folder that a test can change, pin again and give to the program."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.packages = self.folder.parent / 'packages'
        self.packages.mkdir(exist_ok=True)

    def path(self, name):
        return self.folder / name

    def read(self, name):
        return self.path(name).read_text(encoding='utf-8')

    def write(self, name, text):
        self.path(name).write_text(text, encoding='utf-8')

    def edit(self, name, old, new):
        """Replace the first `old`. A test that changes nothing would prove nothing, so `old` must be there."""
        text = self.read(name)
        assert old in text, f'{name} does not have {old!r}'
        self.write(name, text.replace(old, new, 1))

    def pin(self):
        """Write the present SHA-256 of each table into holds.toml and of each document into sources.toml."""
        sources = tomllib.loads(self.read('sources.toml'))

        def digest(source, kind, name):
            entry = sources[source]
            return sha256((self.folder / entry['folder'] / entry[kind][name]['file']).read_bytes())

        def pin_table(found):
            return f'{found[1]}{digest(found[2], "tables", found[3])}"'

        def pin_document(found):
            return f'{found[1]}{digest(found[2], "documents", found[3])}"'

        table = r'(source = "([^"]+)"\ntable = "([^"]+)"\nsha256 = ")[^"]*"'
        document = r'(\[([\w-]+)\.documents\.([\w-]+)\]\nfile = "[^"]+"\nsha256 = ")[^"]*"'
        self.write('holds.toml', re.sub(table, pin_table, self.read('holds.toml')))
        self.write('sources.toml', re.sub(document, pin_document, self.read('sources.toml')))

    @property
    def digest(self):
        """The approval of the operator: the SHA-256 of the present holds.toml."""
        path = self.path('holds.toml')
        return sha256(path.read_bytes()) if path.exists() else '0' * 64

    def run(self, command, *names, digest=None, vocabulary='snapshot'):
        return run_main([command, self.folder, *names, '--trusted-holds-sha256', digest or self.digest,
                         '--vocabulary', vocabulary])

    def check(self, *question, **options):
        return Result(*self.run('check', *question, **options), package=None)

    def build(self, question, package=None, **options):
        target = Path(package) if package else self.packages / question
        return Result(*self.run('build', question, target, **options), package=Package(target))


def copy_fixture(folder):
    """A fresh copy of the committed workspace in `folder/workspace`."""
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURE, folder / 'workspace')
    return Workspace(folder / 'workspace')


# --- A package on disk ------------------------------------------------------------------------------------------------

# The groups of section 8, step 2, in their order, each with a word that its column in decisions.csv must have.
GROUPS = {'left_out': 'left', 'missing': 'missing', 'no_year': 'year', 'species': 'species', 'facet': 'facet',
          'contradicted': 'contradicted', 'smaller': 'smaller', 'inside': 'inside', 'used': 'used'}


class Package:
    """Reads the files of a package with the csv and json modules only."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def table(self, name):
        return read_csv(self.folder / f'data/{name}.csv')

    def rows_of(self, name, record):
        return [row for row in self.table(name) if row['record'] == record]

    def metadata(self, name):
        return read_csv(self.folder / f'metadata/{name}.csv')

    def column(self, table, name):
        """The dictionary row of one column."""
        rows = [row for row in self.metadata('column_dictionary')
                if row['table_id'] == table and row['column_name'] == name]
        assert len(rows) == 1, f'{table}.{name}: {len(rows)} dictionary rows'
        return rows[0]

    def codes(self, table, name):
        return {row['code_value']: row for row in self.metadata('codes')
                if row['table_id'] == table and row['column_name'] == name}

    def provenance_path(self, name):
        return self.folder / 'reproducibility/provenance' / name

    def provenance(self, name):
        return read_csv(self.provenance_path(name))

    def provenance_json(self, name):
        return json.loads(self.provenance_path(name).read_text(encoding='utf-8'))

    @property
    def readme(self):
        return (self.folder / 'README.md').read_text(encoding='utf-8')

    def decision(self, record, need=None):
        rows = [row for row in self.provenance('decisions.csv')
                if row['record'] == record and need in (None, row['need'])]
        assert len(rows) == 1, f'{record}: {len(rows)} rows in decisions.csv'
        return rows[0]

    def counts(self, record, need=None):
        """The row counts of one record, with the short names of GROUPS and without the groups that have no row."""
        row = self.decision(record, need)
        found = {}
        for group, word in GROUPS.items():
            names = [name for name in row if name.lower() == word] or [name for name in row if word in name.lower()]
            assert len(names) == 1, f'decisions.csv: columns for "{word}": {names}'
            found[group] = int(row[names[0]] or 0)
        return {group: number for group, number in found.items() if number}

    def left_out(self, record, *words, need=None):
        """Rows of left_out.csv for a record whose reason has all the words."""
        return [row for row in self.provenance('left_out.csv')
                if row['record'] == record and need in (None, row['need'])
                and all(word.lower() in row['reason'].lower() for word in words)]

    def population(self, record, population):
        """One row of populations.csv as a list, in the order of the columns of section 9."""
        rows = [list(row.values()) for row in self.provenance('populations.csv')
                if row['record'] == record and row['population'] == population]
        assert len(rows) == 1, f'{record} | {population}: {len(rows)} rows in populations.csv'
        return rows[0]

    def files(self):
        """Relative path and bytes of each file."""
        return {path.relative_to(self.folder).as_posix(): path.read_bytes()
                for path in sorted(self.folder.rglob('*')) if path.is_file()}


def total(rows):
    """The number of source rows in some rows of left_out.csv."""
    return sum(int(row['rows']) for row in rows)


def leaves(value):
    """All single values inside a JSON document, as text."""
    if isinstance(value, dict):
        value = [part for pair in value.items() for part in pair]
    if isinstance(value, list):
        return [leaf for part in value for leaf in leaves(part)]
    return [str(value)]


# --- Small workspaces -------------------------------------------------------------------------------------------------

# Which facets apply to a property. The specification does not list them; this is the one place that states what the
# tests expect. The order is the order of section 5.
SPAWNERS = {'property': 'abundance', 'stage': 'spawner', 'level': 'stock', 'sex': 'both', 'adjustment': 'none',
            'origin': 'all', 'scale': 'absolute', 'made_by': 'counted', 'maturity': 'adults', 'statistic': 'total',
            'year_basis': 'spawning', 'unit': 'fish'}
RECRUITS = {'property': 'recruits', 'stage': 'recruit', 'level': 'stock', 'sex': 'both', 'origin': 'all',
            'scale': 'absolute', 'made_by': 'counted', 'maturity': 'all', 'statistic': 'total', 'year_basis': 'brood',
            'unit': 'fish'}
CATCH = {'property': 'catch', 'stage': 'catch', 'level': 'stock', 'sex': 'both', 'origin': 'all', 'scale': 'absolute',
         'made_by': 'counted', 'maturity': 'all', 'statistic': 'total', 'fishery': 'all', 'year_basis': 'catch',
         'unit': 'fish'}
LENGTH = {'property': 'length', 'stage': 'returning_adult', 'level': 'stock', 'sex': 'both', 'origin': 'all',
          'statistic': 'mean', 'length_type': 'fork', 'year_basis': 'return', 'unit': 'mm'}
WEIGHT = {'property': 'weight', 'stage': 'catch', 'level': 'stock', 'sex': 'both', 'origin': 'all',
          'statistic': 'mean', 'year_basis': 'catch', 'unit': 'kg'}
SHARE = {'property': 'hatchery_proportion', 'stage': 'spawner', 'level': 'stock', 'made_by': 'counted',
         'statistic': 'proportion', 'year_basis': 'return', 'unit': 'proportion'}
RELEASES = {'property': 'releases', 'stage': 'smolt', 'level': 'stock', 'origin': 'natural', 'statistic': 'total',
            'year_basis': 'release', 'unit': 'fish'}

WORDS = 'All words here are invented.\nThis table gives the meaning of each column.\n'


def record(name='count', base=SPAWNERS, column='n', keys=None, **changes):
    """One meaning record. `changes` are facets, or other keys of a record such as `where` or `codes`."""
    means = base | {key: value for key, value in changes.items() if key in base}
    stated = [facet for facet, value in means.items() if facet not in ('property', 'level') and value != '?']
    all_keys = {'population': 'pop', 'year': 'year', 'species': '=sockeye'} | (keys or {})
    made = {'id': name, 'table': 't', 'column': column, 'row': 'one value for this stock and year',
            'means': means, 'keys': all_keys, 'upstream': ['?'],
            'evidence': [{'for': stated, 'says': 'the meaning of each column', 'in': 'words', 'at': 'line 2'}]}
    return made | {key: value for key, value in changes.items() if key not in base}


def source(rows, *records, columns=('pop', 'year', 'n'), holds=(), authority=None, words=WORDS, data=None, **entry):
    """One source with one table `t` and one document `words`. `data` gives the bytes of the table as they are."""
    if data is None:
        text = io.StringIO()
        csv.writer(text, lineterminator='\n').writerows([columns, *rows])
        data = text.getvalue().encode('utf-8')
    return {'data': data, 'records': list(records) or [record()], 'holds': list(holds), 'authority': authority,
            'words': words, 'entry': entry}


def need(name='fish', base=SPAWNERS, **accepts):
    """One need. It accepts any value of each facet that the test does not name, but one level and one unit."""
    fixed = {'property', 'stage', 'level', 'unit'}
    open_need = {facet: value if facet in fixed else 'any' for facet, value in base.items()}
    return {'name': name} | open_need | {'species': 'any'} | accepts


def question(name, needs, use, refuse=None, **parts):
    expect = {'use': use}
    expect |= {'refuse': refuse} if refuse else {'no_near_miss': 'Invented for a test.'}
    return {'id': name, 'ask': f'What is {name}?', 'need': needs, 'expect': expect} | parts


def toml(value):
    """A TOML value on one line. JSON text is also a TOML string."""
    if isinstance(value, dict):
        return '{ ' + ', '.join(f'{toml(key)} = {toml(part)}' for key, part in value.items()) + ' }'
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(toml(part) for part in value) + ']'
    return json.dumps(value, ensure_ascii=False)


def write_toml(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(f'{toml(key)} = {toml(value)}\n' for key, value in content.items()), encoding='utf-8')


def make_workspace(folder, sources, questions, within=()):
    """Write a small workspace with correct pins."""
    root = Path(folder) / 'workspace'
    entries, tables = {}, []
    for name, one in sources.items():
        place = root / 'sources' / name
        place.mkdir(parents=True)
        (place / 't.csv').write_bytes(one['data'])
        words = (one['words'] + f'This is the document of {name}.\n').encode('utf-8')
        (place / 'words.txt').write_bytes(words)
        entries[name] = {
            'title': f'Table of {name}', 'publisher': 'Invented', 'citation': f'Invented ({name}).',
            'landing_page': f'https://example.org/{name}', 'license': 'not stated', 'redistribution': 'unconfirmed',
            'folder': f'sources/{name}', 'tables': {'t': {'file': 't.csv', 'publisher_file': 'not stated'}},
            'documents': {'words': {'file': 'words.txt', 'sha256': sha256(words)}}} | one['entry']
        gate = {'hold': one['holds']} if one['holds'] else {'open': 'No study keeps these rows closed.'}
        tables.append({'source': name, 'table': 't', 'sha256': sha256(one['data'])} | gate)
        write_toml(root / f'records/{name}.toml',
                   {'source': name, 'authority': one['authority'] or f'{name}-names', 'record': one['records']})
    write_toml(root / 'workspace.toml', {'package': {
        'creator': 'Invented Office', 'contact_name': 'Test Reader', 'contact_email': 'reader@example.org'}})
    write_toml(root / 'sources.toml', entries)
    write_toml(root / 'holds.toml', {'table': tables})
    for one in questions:
        write_toml(root / f'questions/{one["id"]}.toml', one)
    if within:
        write_toml(root / 'relations.toml', {'within': list(within)})
    return Workspace(root)


def series(population, values, first=1990):
    """Rows (population, year, value) for years that follow each other."""
    return [[population, first + step, value] for step, value in enumerate(values)]


def numbers(start, count=12):
    """Different whole numbers that are far enough apart. Two starts that differ by 2% or more never look the same."""
    return [round(start * (1 + step * 0.013)) for step in range(count)]


# --- Changes while the program runs -----------------------------------------------------------------------------------

class Watch:
    """Calls a function for the audit events of Python (open, rename) while a test asks for it.

    An audit hook cannot be removed, so there is one hook for all tests and a list of the functions that want events.
    """

    functions = []
    installed = False

    @classmethod
    def hook(cls, event, arguments):
        if cls.functions and event in ('open', 'os.rename'):
            for function in list(cls.functions):
                function(event, arguments)


@contextlib.contextmanager
def watching(function):
    """Give `function(event, arguments)` each open and rename event. Its own events are not reported to it."""
    if not Watch.installed:
        sys.addaudithook(Watch.hook)
        Watch.installed = True
    busy = []

    def outside_only(event, arguments):
        if not busy:
            busy.append(True)
            try:
                function(event, arguments)
            finally:
                busy.clear()

    Watch.functions.append(outside_only)
    try:
        yield
    finally:
        Watch.functions.remove(outside_only)


def is_write(arguments):
    """True if an `open` event is for writing."""
    _, mode, flags = arguments
    return bool(set(mode or '') & set('wxa+')) or bool((flags or 0) & WRITING)


def event_path(arguments):
    """The path of an `open` event, or an empty path if a file descriptor was opened."""
    name = arguments[0]
    return Path(os.fsdecode(name)) if isinstance(name, (str, bytes, os.PathLike)) else Path()

"""Faults of a question workspace: files, pins, holds, records, rules, questions and reviews.

Most tests copy the invented workspace, plant one fault and require that `check` stops and names the place and the kind
of the fault. The committed workspace itself has no fault (`test_fixture_has_no_fault`), so a planted fault is the only
reason for a stop.
"""

import contextlib
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from question_package_helpers import (CATCH, LENGTH, RECRUITS, RELEASES, ROOT, SHARE, SPAWNERS, assert_fault,
                                      assert_passes, copy_fixture, event_path, make_workspace, need,
                                      network,  # noqa: F401
                                      numbers, question, read_csv, record, run_main, series, sha256, source,
                                      watching, whole, write_csv, write_toml)

from question_package.sources import guard
from question_package.terms import Fault

OFFICE = 'records/river-office.toml'
FIELD = 'records/field-survey.toml'
STREAMS = 'records/stream-walks.toml'
FEMALES = 'questions/effective-females.toml'
RATIO = 'questions/recruits-per-spawner.toml'
HARVEST = 'questions/harvest.toml'
FIRST_ROW = 'row = "one value for this stock and year"\n'


@pytest.fixture
def workspace(tmp_path):
    return copy_fixture(tmp_path)


def plant(workspace, file, old, new):
    workspace.edit(file, old, new)
    return workspace.check()


# --- The workspace without a fault ------------------------------------------------------------------------------------

def test_fixture_has_no_fault_and_check_prints_what_it_tested(workspace):
    result = assert_passes(workspace.check())
    expected = {'source': 6, 'table': 6, 'hold': 2, 'record': 11, 'rule': 1, 'question': 5, 'review': 0}
    for word, number in expected.items():
        assert re.search(rf'\b{number} {word}s?\b|\b{word}s?\W+{number}\b', result.text), (word, number, result.text)


def test_check_prints_no_cell_and_no_digest_of_holds(workspace):
    result = assert_passes(workspace.check('effective-females'))
    for number in ('4376', '12939', '8653', '30,764', '30764', '777112'):
        assert not whole(number).search(result.text), number
    for cell in ('fence damaged', 'Ambrel', 'Dellimar'):
        assert cell not in result.text, cell
    assert workspace.digest not in result.text


def test_check_lists_all_faults(workspace):
    workspace.edit('sources.toml', 'publisher = "Lake Archive"', 'publisher = ""')
    workspace.edit(OFFICE, 'region = "Region"', 'regoin = "Region"')
    workspace.edit(FEMALES, 'sex = "female"', 'sex = "femal"')
    workspace.edit('relations.toml', 'whole = "catch-book/total"', 'whole = "catch-book/totl"')
    result = workspace.check()
    assert_fault(result, 'lake-archive', 'publisher')
    assert_fault(result, 'regoin')
    assert_fault(result, FEMALES, 'effective_females', 'sex')
    assert_fault(result, 'catch-book/totl')


# --- Files of the workspace -------------------------------------------------------------------------------------------

@pytest.mark.parametrize('name', ['meanings.toml', 'notes.csv', 'records/extra.csv', 'questions/extra.csv',
                                  'records/nowhere.toml', 'records/other.TOML', 'questions/other.Csv'])
def test_unknown_file_is_a_fault(workspace, name):
    """A workspace cannot bring its own closed list, and a file that is not read must not look as if it counts."""
    workspace.write(name, '[sex]\nunknown_sex = "x"\n')
    assert_fault(workspace.check(), name.split('/')[-1])


@pytest.mark.parametrize('case', ['other case', 'broken link', 'folder'])
def test_name_that_is_not_the_file_that_the_program_reads_is_a_fault(workspace, case):
    """`Relations.toml` and a link to nothing were not read, and the program said nothing: the rules were off."""
    rules = workspace.path('relations.toml')
    if case == 'other case':
        rules.rename(workspace.path('Relations.TOML'))
    else:
        rules.unlink()
        rules.mkdir() if case == 'folder' else rules.symlink_to('nowhere.toml')
    assert_fault(workspace.check(), 'relations.toml', 'not a file')


def test_text_file_beside_the_workspace_files_is_no_fault(workspace):
    workspace.write('NOTES.md', 'A person may keep notes here.\n')
    assert_passes(workspace.check())


def test_workspace_without_a_record_or_a_question_is_a_fault(workspace):
    """An earlier program tested 0 records, printed `OK` and ended with exit code 0."""
    for path in [*workspace.path('records').iterdir(), *workspace.path('questions').iterdir()]:
        path.unlink()
    workspace.path('relations.toml').unlink()
    result = workspace.check()
    assert_fault(result, re.compile(r'\b(no|without|0)\b.*\brecords?\b', re.I))
    assert_fault(result, re.compile(r'\b(no|without|0)\b.*\bquestions?\b', re.I))


@pytest.mark.parametrize('name', ['sources.toml', 'holds.toml', 'workspace.toml'])
def test_missing_file_is_a_fault(workspace, name):
    workspace.path(name).unlink()
    assert_fault(workspace.check(), name)


@pytest.mark.parametrize('file, old, new, words', [
    ('workspace.toml', 'contact_email = "reader@example.org"', '', ['workspace.toml', 'contact_email']),
    ('workspace.toml', 'creator = "Invented Fish Office"', 'creator = " "', ['workspace.toml', 'creator']),
    ('workspace.toml', 'contact_name', 'contact_nam', ['workspace.toml', "'contact_nam'"]),
    ('workspace.toml', '[package]', '[pakage]', ['workspace.toml', 'pakage']),
])
def test_fault_in_workspace_toml(workspace, file, old, new, words):
    assert_fault(plant(workspace, file, old, new), *words)


def test_unknown_question_name_is_a_fault(workspace):
    unknown = re.compile('(no|unknown) question|question.* not ', re.I)
    assert_fault(workspace.check('efective-females'), unknown)
    result = workspace.build('efective-females')
    assert_fault(result, unknown)
    assert not result.package.folder.exists()


# --- sources.toml -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('line', [
    'title = "Annual stock table"', 'publisher = "River Office"',
    'citation = "River Office (2003). Annual stock table, edition 4."',
    'landing_page = "https://example.org/river-office"', 'license = "CC-BY-4.0"', 'redistribution = "confirmed"',
    'folder = "sources/river-office"', 'file = "annual.csv"',
    'publisher_file = "https://example.org/river-office/annual.csv"', 'file = "dictionary.txt"'])
@pytest.mark.parametrize('blank', [False, True])
def test_each_key_of_a_source_is_required_and_not_blank(workspace, line, blank):
    key = line.split(' = ')[0]
    assert_fault(plant(workspace, 'sources.toml', line, f'{key} = "  "' if blank else ''), 'river-office', key)


@pytest.mark.parametrize('old, new, words', [
    ('license = "CC-BY-4.0"', 'license = "CC-BY-4.0"\nlicence = "x"', ['river-office', "'licence'"]),
    ('file = "annual.csv"', 'file = "annual.csv"\nsha256 = "x"', ['river-office', 'annual', "'sha256'"]),
    ('file = "dictionary.txt"', 'file = "dictionary.txt"\nurl = "x"', ['river-office', 'dictionary', "'url'"]),
    ('redistribution = "confirmed"', 'redistribution = "yes"', ['river-office', 'redistribution']),
    ('file = "annual.csv"', 'file = "anual.csv"', ['river-office', 'annual']),
    ('file = "dictionary.txt"', 'file = "dictionry.txt"', ['river-office', 'dictionary']),
])
def test_fault_in_sources_toml(workspace, old, new, words):
    assert_fault(plant(workspace, 'sources.toml', old, new), *words)


def test_table_cannot_be_a_document(workspace):
    """A quote from a table would let a record test the closed cells of the table. The pin is correct here."""
    workspace.edit('sources.toml', 'file = "notes.txt"', 'file = "spawners.csv"')
    workspace.pin()
    assert_fault(workspace.check(), 'coast-digest', 'notes', 'table')


def test_copy_of_a_table_cannot_be_a_document(workspace):
    """The same bytes under another file name are the same table."""
    folder = workspace.path('sources/coast-digest')
    shutil.copy(folder / 'spawners.csv', folder / 'copy.txt')
    workspace.edit('sources.toml', 'file = "notes.txt"', 'file = "copy.txt"')
    workspace.pin()
    assert_fault(workspace.check(), 'coast-digest', 'notes', 'table')


@pytest.mark.parametrize('case', ['the source has a fault', 'the table has no name'])
@pytest.mark.parametrize('words', ['Closed Creek 987654321', 'Closed Creek 987654322'], ids=['right', 'wrong'])
def test_table_with_a_hold_is_no_document_of_another_source(tmp_path, case, words):
    """If sources.toml no longer gave the table, another source could name its file as a document. The quote test then
    told a right guess about a closed row from a wrong one. holds.toml is not changed, so its digest is the trusted one.
    """
    hold = {'where': '"pop" = \'Closed Creek 987654321\'', 'rows': 1, 'open_columns': [], 'why': 'Closed for a test.'}
    guess = record()
    guess['evidence'][0] |= {'says': words, 'in': 'leak'}
    made = {'alpha': source([['Closed Creek 987654321', 1990, 41], ['P', 1990, 42]], holds=[hold]),
            'beta': source([['Q', 1990, 43]], guess)}
    workspace = make_workspace(tmp_path, made, [question('all', [need()], ['beta/count'])])
    shutil.copy(workspace.path('sources/alpha/t.csv'), workspace.path('sources/beta/leak.csv'))
    data = tomllib.loads(workspace.read('sources.toml'))
    digest = sha256(workspace.path('sources/alpha/t.csv').read_bytes())
    data['beta']['documents']['leak'] = {'file': 'leak.csv', 'sha256': digest}
    if case == 'the source has a fault':
        data['alpha']['unknown'] = 'x'
    else:
        data['alpha']['tables'] = {'other': data['alpha']['tables']['t'] | {'file': 'words.txt'}}
    write_toml(workspace.path('sources.toml'), data)
    result = workspace.check()
    assert_fault(result, "source 'beta': documents.leak: a file that is a table of a source cannot be a document")
    assert 'the quote' not in result.text


@pytest.mark.parametrize('fault', ['unknown key', 'tables as a list', 'hard link'])
@pytest.mark.parametrize('words', ['Closed Creek', 'Closed Crick'], ids=['right', 'wrong'])
def test_new_edition_of_a_table_is_no_document_if_its_source_has_a_fault(tmp_path, words, fault):
    """The bytes are not the pinned ones, so only the path in sources.toml says that the file is a table."""
    guess = record()
    guess['evidence'][0] |= {'says': words, 'in': 'leak'}
    made = {'alpha': source([['Closed Creek', 1990, 41]]), 'beta': source([['Q', 1990, 43]], guess, folder='sources')}
    workspace = make_workspace(tmp_path, made, [question('all', [need()], ['beta/count'])])
    table = workspace.path('sources/alpha/t.csv')
    table.write_text(table.read_text(encoding='utf-8') + 'New Creek,1991,42\n', encoding='utf-8')
    data = tomllib.loads(workspace.read('sources.toml'))
    if fault == 'tables as a list':
        data['alpha']['tables'] = [*data['alpha']['tables'].values()]
    else:
        data['alpha']['unknown'] = 'x'
    if fault == 'hard link':
        workspace.path('sources/beta/copy.txt').hardlink_to(table)
    data['beta']['folder'] = 'sources'
    for kind in ('tables', 'documents'):
        for entry in data['beta'][kind].values():
            entry['file'] = f'beta/{entry["file"]}'
    data['beta']['documents']['leak'] = {'file': 'beta/copy.txt' if fault == 'hard link' else 'alpha/t.csv',
                                         'sha256': sha256(table.read_bytes())}
    write_toml(workspace.path('sources.toml'), data)
    result = workspace.check()
    assert_fault(result, "source 'beta': documents.leak: a file that is a table of a source cannot be a document")
    assert 'the quote' not in result.text


@pytest.mark.parametrize('fault', ['tables is a text', 'no folder', 'the key is table', 'the source is a text',
                                   'no such source', 'another table'])
def test_no_quote_is_tested_while_a_source_has_a_fault(tmp_path, fault):
    """The fault hid which file is a table. The quote test then told a right guess about a closed row from a wrong
    one."""
    texts = []
    for words in ('Closed Creek', 'Closed Crick'):
        hold = {'where': '"pop" = \'Closed Creek\'', 'rows': 1, 'open_columns': [], 'why': 'Closed for a test.'}
        guess = record()
        guess['evidence'][0] |= {'says': words, 'in': 'leak'}
        made = {'alpha': source([['Closed Creek', 1990, 41], ['Bear', 1990, 40]], holds=[hold]),
                'beta': source([['Elk', 1990, 43]], guess, folder='sources')}
        workspace = make_workspace(tmp_path / words[-3:], made, [question('all', [need()], ['beta/count'])])
        table = workspace.path('sources/alpha/t.csv')
        table.write_text(table.read_text(encoding='utf-8') + 'New Creek,1991,42\n', encoding='utf-8')
        data = tomllib.loads(workspace.read('sources.toml'))
        for kind in ('tables', 'documents'):
            for entry in data['beta'][kind].values():
                entry['file'] = f'beta/{entry["file"]}'
        data['beta']['documents']['leak'] = {'file': 'alpha/t.csv', 'sha256': sha256(table.read_bytes())}
        if fault == 'tables is a text':
            data['alpha']['tables'] = 't.csv'
        elif fault == 'no folder':
            del data['alpha']['folder']
        elif fault == 'the key is table':
            data['alpha']['table'] = data['alpha'].pop('tables')
        elif fault == 'the source is a text':
            data['alpha'] = 'sources/alpha/t.csv'
        elif fault == 'no such source':
            del data['alpha']
        else:
            data['alpha']['tables'] = {'other': data['alpha']['tables']['t'] | {'file': 'words.txt'}}
        write_toml(workspace.path('sources.toml'), data)
        result = workspace.check()
        assert_fault(result, 'alpha')
        texts.append(result.text)
    assert texts[0] == texts[1]


@pytest.mark.parametrize('fault', ['title', 'document', 'table'])
def test_quote_is_tested_only_if_sources_tables_and_documents_have_no_fault(tmp_path, fault):
    guess = record()
    guess['evidence'][0]['says'] = 'words that are not there'
    made = {'a': source([['Bear', 1990, 41]], guess), 'b': source([['Elk', 1990, 43]])}
    workspace = make_workspace(tmp_path, made, [question('all', [need()], ['a/count'])])
    assert_fault(workspace.check(), 'the quote is not in the document')
    if fault == 'title':
        workspace.edit('sources.toml', 'Table of b', ' ')
    else:
        file = workspace.path('sources/b/' + {'document': 'words.txt', 'table': 't.csv'}[fault])
        file.write_text(file.read_text(encoding='utf-8') + 'Elk,1991,44\n', encoding='utf-8')
    result = workspace.check()
    assert result.code == 1 and 'the quote' not in result.text


@pytest.mark.parametrize('file', ['holds.toml', 'workspace.toml', 'records/river-office.toml', 'questions/{question}'])
def test_file_of_the_workspace_is_no_file_of_a_publisher(workspace, file):
    """holds.toml as a document told if a name is in a hold. The words of a record are our own words."""
    file = file.format(question=sorted(f.name for f in workspace.path('questions').glob('*.toml'))[0])
    workspace.write('sources.toml', workspace.read('sources.toml').replace(
        'folder = "sources/coast-digest"', 'folder = "."').replace('file = "spawners.csv"',
        'file = "sources/coast-digest/spawners.csv"').replace('file = "notes.txt"', f'file = "{file}"'))
    workspace.pin()
    assert_fault(workspace.check(), 'coast-digest', 'notes', 'a file of this workspace is no file of a publisher')


@pytest.mark.parametrize('file', ['holds.toml', 'records/a.toml', 'questions/all.toml'])
def test_file_that_the_workspace_has_as_a_link_is_no_file_of_a_publisher(tmp_path, file):
    """The link pointed to a file outside the workspace, and a source named that file as its document."""
    workspace = make_workspace(tmp_path, {'a': source([['P', 1990, 41]])}, [question('all', [need()], ['a/count'])])
    (tmp_path / 'approved').mkdir()
    real = tmp_path / 'approved' / Path(file).name
    shutil.move(workspace.path(file), real)
    workspace.path(file).symlink_to(real)
    data = tomllib.loads(workspace.read('sources.toml'))
    data['a']['folder'] = '..'
    data['a']['tables']['t']['file'] = 'workspace/sources/a/t.csv'
    data['a']['documents'] = {'words': {'file': f'approved/{real.name}', 'sha256': sha256(real.read_bytes())}}
    write_toml(workspace.path('sources.toml'), data)
    assert_fault(workspace.check(), "source 'a'", 'words', 'a file of this workspace is no file of a publisher')


@pytest.mark.parametrize('file', ['holds.toml', 'records/a.toml', 'questions/all.toml'])
def test_hard_link_to_a_file_of_the_workspace_is_no_file_of_a_publisher(tmp_path, file):
    """A second name of holds.toml in the folder of a source has another path, and the quote test then read it."""
    workspace = make_workspace(tmp_path, {'a': source([['P', 1990, 41]])}, [question('all', [need()], ['a/count'])])
    workspace.path('sources/a/copy.txt').hardlink_to(workspace.path(file))
    data = tomllib.loads(workspace.read('sources.toml'))
    data['a']['documents']['copy'] = {'file': 'copy.txt', 'sha256': sha256(workspace.path(file).read_bytes())}
    write_toml(workspace.path('sources.toml'), data)
    assert_fault(workspace.check(), "source 'a'", 'copy', 'a file of this workspace is no file of a publisher')


@pytest.mark.parametrize('key', ['folder', 'file'])
def test_path_with_a_nul_character_is_a_fault_of_its_source(tmp_path, key):
    """The program stopped with an unexpected error, and the fault of the other source was not listed."""
    made = {name: source([['P', 1990, 41 + place]]) for place, name in enumerate('ab')}
    workspace = make_workspace(tmp_path, made, [question('all', [need()], ['a/count'])])
    data = tomllib.loads(workspace.read('sources.toml'))
    place = data['a'] if key == 'folder' else data['a']['tables']['t']
    place[key] += chr(0)
    data['b']['unknown'] = 'x'
    write_toml(workspace.path('sources.toml'), data)
    result = workspace.check()
    assert_fault(result, "source 'a'", f'{key}: the text has a NUL character')
    assert_fault(result, "source 'b'", 'unknown')


@pytest.mark.parametrize('line', ['<p>{words}</p><img src="data:image/png;base64,{long}">', '"{words} {long}"'])
def test_document_can_have_a_very_long_line(workspace, line):
    """A web page that is saved as one file holds its pictures. The CSV reader stops at a cell of 131,072 characters."""
    file = workspace.path('sources/coast-digest/notes.txt')
    words = file.read_text(encoding='utf-8')
    file.write_text(words + line.format(words='More of the same.', long='QUFB' * 50_000) + '\n', encoding='utf-8')
    workspace.pin()
    assert_passes(workspace.check())


@pytest.mark.parametrize('name', ['annual.csv', 'dictionary.txt'])
def test_path_that_leaves_the_folder_of_the_source_is_a_fault(workspace, name):
    """The file outside has the right bytes, so only the place is wrong."""
    shutil.copy(workspace.path(f'sources/river-office/{name}'), workspace.path(f'sources/{name}'))
    assert_fault(plant(workspace, 'sources.toml', f'file = "{name}"', f'file = "../{name}"'), 'river-office',
                 name.split('.')[0])


@pytest.mark.parametrize('name', ['annual.csv', 'dictionary.txt'])
def test_path_of_this_machine_is_a_fault(workspace, name):
    """The file is inside the folder, but `file` goes into sources.csv as it is written."""
    full = workspace.path(f'sources/river-office/{name}')
    result = plant(workspace, 'sources.toml', f'file = "{name}"', f'file = "{full}"')
    assert_fault(result, 'river-office', name.split('.')[0], 'file')
    assert str(workspace.folder) not in result.text


@pytest.mark.parametrize('name', ['annual.csv', 'dictionary.txt'])
def test_link_that_leaves_the_folder_of_the_source_is_a_fault(workspace, tmp_path, name):
    file = workspace.path(f'sources/river-office/{name}')
    outside = tmp_path / name
    shutil.move(file, outside)
    file.symlink_to(outside)
    assert_fault(workspace.check(), 'river-office', name.split('.')[0])


def test_changed_document_is_a_fault(workspace):
    result = plant(workspace, 'sources/river-office/dictionary.txt', 'field crew', 'field team')
    assert_fault(result, 'river-office', 'dictionary')


def test_two_tables_with_the_same_bytes_are_a_fault(workspace):
    """A second name for a held table would open its closed rows."""
    folder = workspace.path('sources/lake-archive')
    shutil.copy(folder / 'broods.csv', folder / 'again.csv')
    workspace.edit('sources.toml', '[lake-archive.documents.readme]',
                   '[lake-archive.tables.again]\nfile = "again.csv"\npublisher_file = "not stated"\n'
                   '[lake-archive.documents.readme]')
    workspace.write('holds.toml', workspace.read('holds.toml') +
                    '\n[[table]]\nsource = "lake-archive"\ntable = "again"\nsha256 = "PIN"\nopen = "Open."\n')
    workspace.pin()
    assert_fault(workspace.check(), 'again', 'broods')


# --- holds.toml: the approval -----------------------------------------------------------------------------------------

@pytest.mark.parametrize('change', ['delete a hold', 'nothing'])
def test_holds_file_that_is_not_approved_stops_before_all_else(workspace, change):
    """The message must not help anybody to approve the changed file."""
    approved = workspace.digest
    if change == 'delete a hold':
        text = workspace.read('holds.toml')
        start = text.index('[[table.hold]]')
        workspace.write('holds.toml', text[:start] + 'open = "Open now."\n' + text[text.index('[[table]]', start):])
    else:
        approved = 'f' * 64
    workspace.edit('sources/river-office/annual.csv', ',4376,', ',4377,')  # a second fault, which must not be named
    for result in (workspace.check(digest=approved), workspace.build('effective-females', digest=approved)):
        assert result.code == 1
        assert result.text.strip().removeprefix('question package: ') == 'holds.toml is not the approved file'
    assert not list(workspace.packages.iterdir())


def test_digest_of_the_holds_is_required(workspace):
    code, _, _ = run_main(['check', workspace.folder, '--vocabulary', 'snapshot'])
    assert code != 0


def test_holds_file_is_read_one_time(workspace):
    """The rules that are used are then the same bytes as the rules that were approved."""
    opened = []

    def note(event, arguments):
        if event == 'open' and event_path(arguments).name == 'holds.toml':
            opened.append(arguments)

    digest = workspace.digest
    with watching(note):
        assert_passes(workspace.build('harvest', digest=digest))
    assert len(opened) == 1


def test_question_file_is_read_one_time(workspace):
    """The question that was judged, its digest and its copy in the package are then the same bytes."""
    opened = []

    def note(event, arguments):
        if event == 'open' and event_path(arguments) == workspace.path(HARVEST):
            opened.append(arguments)

    text = workspace.read(HARVEST).replace('\n', '\r\n')
    workspace.path(HARVEST).write_bytes(text.encode('utf-8'))
    with watching(note):
        package = assert_passes(workspace.build('harvest')).package
    assert len(opened) == 1
    copy = package.provenance_path('question.toml').read_bytes()
    assert copy == text.encode('utf-8')
    assert hashlib.sha256(copy).hexdigest() == package.provenance_json('build.json')['sha256']['question']


# --- holds.toml: tables and rules -------------------------------------------------------------------------------------

@pytest.mark.parametrize('old, new, words', [
    ('source = "catch-book"', 'source = "catch-bok"', ['catch-bok']),
    ('table = "catch"', 'table = "cach"', ['cach']),
    ('where = "\\"Stock\\" = \'Dellimar\'"\n', '', ['river-office', 'where']),
    ('why = "The owners of this stock keep its numbers closed."\n', '', ['river-office', 'why']),
    ('why = "The owners of this stock keep its numbers closed."', 'why = " "', ['river-office', 'why']),
    ('rows = 12\n', '', ['river-office', 'rows']),
    ('open_columns = []\n', '', ['river-office', 'open_columns']),
    ('rows = 12', 'rows = 11', ['river-office', 'rows']),
    ('rows = 3', 'rows = 4', ['river-office', 'rows']),
    ('rows = 12', 'rows = 0', ['river-office', 'rows']),
    ("'Dellimar'", "'dellimar'", ['river-office', 'rows']),
    ('open_columns = []', 'open_columns = ["Regoin"]', ['river-office', 'Regoin']),
    ('\\"Stock\\" = ', '\\"Stok\\" = ', ['river-office', 'Stok']),
    ('rows = 12', 'rows = 12\nuntil = "2030"', ['river-office', "'until'"]),
    ('[[table]]\n', '[[hold]]\nwhere = "true"\nwhy = "x"\n\n[[table]]\n', ['holds.toml', "'hold'"]),
    ('open_columns = []', 'open_columns = ["Stock", "Region", "Year", "Total", "EFS", "Recruits", "Comment"]',
     ['river-office', 'every column open']),
    ('open = "No study keeps these rows closed."\n', '', ['lake-archive', 'open']),
    ('open = "No study keeps these rows closed."', 'open = ""', ['lake-archive', 'open']),
    ('open = "No study keeps these rows closed."', 'opened = "x"', ['lake-archive', "'opened'"]),
])
def test_fault_in_holds_toml(workspace, old, new, words):
    assert_fault(plant(workspace, 'holds.toml', old, new), *words)


def test_hold_that_closes_no_row_is_a_fault_also_if_it_says_so(workspace):
    """A rule that matches nothing stops the build. `rows = 0` must not make a dead hold pass."""
    workspace.edit('holds.toml', "'Dellimar'", "'Nobody'")
    assert_fault(plant(workspace, 'holds.toml', 'rows = 12', 'rows = 0'), 'river-office', 'rows')


def test_table_that_the_gate_does_not_name_cannot_be_used(workspace):
    text = workspace.read('holds.toml')
    workspace.write('holds.toml', text[:text.index('[[table]]\nsource = "catch-book"')])
    assert_fault(workspace.check(), 'catch-book')


def test_changed_table_is_found_also_with_an_old_file_date(workspace):
    """The pin is the content. A percent that somebody changed in a source passed an earlier program."""
    file = workspace.path('sources/river-office/annual.csv')
    workspace.edit('sources/river-office/annual.csv', ',4376,', ',4377,')
    os.utime(file, (978307200, 978307200))
    assert_fault(workspace.check(), 'river-office', 'annual')
    result = workspace.build('effective-females')
    assert_fault(result, 'river-office', 'annual')
    assert not whole(4377).search(result.text) and not whole(4376).search(result.text)
    assert not list(workspace.packages.iterdir())


# --- What a hold closes -----------------------------------------------------------------------------------------------

CLOSED = [700101, 700202, 700303, 700404, 700505, 700606]


def held_workspace(tmp_path, holds, *records, names=('A',) * 6):
    """Six rows with the numbers of CLOSED, most of them of stock A, and two open rows of stock B."""
    rows = [[name, 1990 + step, number, number + 1, number + 2]
            for step, (name, number) in enumerate(zip(names, CLOSED))]
    rows += [['B', 1990, 51, 52, 53], ['B', 1991, 61, 62, 63]]
    made = source(rows, *records, columns=('pop', 'year', 'n', 'returns', 'spawned'), holds=holds)
    use = [f'alpha/{one["id"]}' for one in records]
    return make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], use)])


def assert_no_closed_number(result):
    """The six numbers and their neighbours in the other columns start with 7001 to 7006."""
    assert not re.search(r'(?<!\w)700[1-6]0[1-8](?!\w)', result.text), result.text


def test_null_and_untidy_names_are_closed(tmp_path):
    """Six rows: A, blank, N/A, A with spaces, A with a no-break space, and `A  A` with a double space."""
    hold = {'where': "\"pop\" in ('A', 'A A')", 'rows': 6, 'open_columns': [], 'why': 'Closed for a test.'}
    workspace = held_workspace(tmp_path, [hold], record(), names=['A', '', 'N/A', ' A ', 'A\u00a0', 'A  A'])
    result = assert_passes(workspace.build('all'))
    assert [(row['population'], row['value']) for row in result.package.table('fish')] == [('B', '51'), ('B', '61')]


def test_closing_is_by_source_row_not_by_the_keys_of_a_record(tmp_path):
    """A record that calls every row `Coast`, or that reads another column, must not open the rows of stock A."""
    hold = {'where': '"pop" = \'A\'', 'rows': 6, 'open_columns': [], 'why': 'Closed for a test.'}
    coast = record('coast', column='returns', keys={'population': '=Coast'}, row='one stock of the coast', sex='female')
    result = assert_passes(held_workspace(tmp_path, [hold], record(), coast).build('all'))
    values = {name: [row['value'] for row in result.package.rows_of('fish', f'alpha/{name}')]
              for name in ('count', 'coast')}
    assert values == {'count': ['51', '61'], 'coast': ['52', '62']}
    assert_no_closed_number(result)


def test_open_columns_open_only_what_every_hold_opens(tmp_path):
    """Two holds match the rows of A. `spawned` is open in both, `returns` only in the second, `n` in none."""
    holds = [{'where': '"pop" = \'A\'', 'rows': 6, 'open_columns': ['pop', 'year', 'spawned'], 'why': 'First reason.'},
             {'where': '"year" < \'1996\' and "pop" <> \'B\'', 'rows': 6,
              'open_columns': ['pop', 'year', 'returns', 'spawned'], 'why': 'Second reason.'}]
    records = [record(), record('returns', column='returns', sex='female'),
               record('spawned', column='spawned', sex='male')]
    package = assert_passes(held_workspace(tmp_path, holds, *records).build('all')).package
    used = {name: len(package.rows_of('fish', f'alpha/{name}')) for name in ('count', 'returns', 'spawned')}
    assert used == {'count': 2, 'returns': 2, 'spawned': 8}
    closed = [int(row['rows']) for row in package.provenance('left_out.csv')
              if row['reason'].find('First reason.') >= 0 or row['reason'].find('Second reason.') >= 0]
    assert closed == [6, 6]


@pytest.mark.parametrize('change', [
    {'where': '"returns" is not null'}, {'leave_out': {'where': '"returns" = \'52\'', 'why': 'A reason.'}},
    {'keys': {'flag': 'returns'}}, {'keys': {'part': 'returns'}}, {'keys': {'region': 'sql:left("returns", 1)'}},
    {'sex': '=returns', 'codes': {'sex': {'52': 'female', '62': 'female'}}}],
    ids=['where', 'leave_out', 'flag', 'part', 'sql key', 'facet'])
def test_record_that_reads_a_closed_cell_beside_an_open_value_is_a_fault(tmp_path, change):
    """If not, the text of a record could copy a closed number, or find it by trial."""
    hold = {'where': '"pop" = \'A\'', 'rows': 6, 'open_columns': ['pop', 'year', 'n'], 'why': 'Closed for a test.'}
    result = held_workspace(tmp_path, [hold], record(**change)).check()
    assert_fault(result, 'alpha', 'returns')
    assert_no_closed_number(result)


# --- The SQL guard ----------------------------------------------------------------------------------------------------

BAD_SQL = {
    'subquery': '"Year" in (select \'1990\')',
    'file': '"Year" in (select a from read_csv(\'/etc/hostname\') as t(a))',
    'file function': "read_text('/etc/hostname') is null",
    'window': 'row_number() over () > 1',
    'aggregate': 'max("Year") = \'2001\'',
    'random': 'random() > 0.5',
    'error function': 'error("Comment") is null',
    'setting': "current_setting('temp_directory') = ''",
    'table prefix': 'annual."Year" = \'1990\'',
    'unknown column': '"Yeer" = \'1990\'',
    'two items': 'true, true',
    'two statements': 'true; select 1',
    'from': 'true from range(3)',
    'closed bracket': 'true) union all select (true',
    'star': "columns('Y.*') = '1990'",
    'no text': ' ',
}


@pytest.mark.parametrize('text', ['1) window w as (order by random()', '1) as varchar) || cast((2'])
def test_expression_that_closes_its_own_bracket_is_refused_before_it_runs(text):
    """The parser gives no sign of a WINDOW clause, so the guard let it pass, and only the query around it failed."""
    try:
        said = f'passed, and reads {guard(text, ["n"], "a test")}'
    except Fault as error:
        said = str(error)
    assert said.startswith('a test: expected one expression')


@pytest.mark.parametrize('text', BAD_SQL.values(), ids=BAD_SQL)
def test_sql_that_leaves_its_own_row_is_refused(workspace, text):
    quoted = text.replace('"', '\\"')
    result = plant(workspace, OFFICE, FIRST_ROW, FIRST_ROW + f'where = "{quoted}"\n')
    assert_fault(result, 'river-office', 'effective-females', 'where')


@pytest.mark.parametrize('file, old, new, words', [
    ('holds.toml', "\\\"Stock\\\" = 'Dellimar'", "\\\"Stock\\\" in (select 'Dellimar')", ['river-office']),
    (FIELD, "\\\"Notes\\\" = 'training day'", 'random() > 0.5', ['field-survey', 'counts', 'leave_out']),
    (OFFICE, 'year = "Year"', 'year = "sql:(select \\"Year\\")"', ['river-office', 'effective-females', 'year']),
])
def test_the_guard_covers_each_place_with_sql(workspace, file, old, new, words):
    assert_fault(plant(workspace, file, old, new), *words)


def test_error_of_the_database_never_prints_a_cell(workspace):
    result = plant(workspace, OFFICE, FIRST_ROW, FIRST_ROW + 'where = "cast(\\"Comment\\" as integer) = 1"\n')
    assert_fault(result, 'river-office', 'effective-females', 'conversion')
    assert 'fence damaged' not in result.text and 'late start' not in result.text


def test_allowed_sql_works(tmp_path):
    """Dates, joined names and simple tests are what real keys need."""
    rows = [['Pond', 'East', '05/17/1990', 31], ['Pond', None, '06/02/1991', 32], ['Pond', 'East', '07/09/1992', 33]]
    keys = {'population': 'sql:concat_ws(\' / \', "a", nullif("b", \'\'))',
            'year': 'sql:year(try_strptime("day", \'%m/%d/%Y\'))'}
    where = 'case when "day" like \'07%\' then false else regexp_full_match("n", \'3[0-9]\') end'
    made = source(rows, record(keys=keys, where=where), columns=('a', 'b', 'day', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    assert [(row['population'], row['year'], row['value']) for row in package.table('fish')] == [
        ('Pond / East', '1990', '31'), ('Pond', '1991', '32')]


# --- Records: keys, columns and the closed list -----------------------------------------------------------------------

@pytest.mark.parametrize('file, old, new, words', [
    (OFFICE, 'authority =', 'dataset = "x"\nauthority =', ["'dataset'"]),
    (OFFICE, FIRST_ROW, FIRST_ROW + 'status = "approved by a person"\n', ['effective-females', "'status'"]),
    (OFFICE, FIRST_ROW, FIRST_ROW + 'place = "x"\n', ['effective-females', "'place'"]),
    (OFFICE, FIRST_ROW, FIRST_ROW + 'unit_as_printed = "fish"\n', ['effective-females', "'unit_as_printed'"]),
    (OFFICE, FIRST_ROW, FIRST_ROW + 'leaveout = { where = "true", why = "x" }\n', ['effective-females', "'leaveout'"]),
    (OFFICE, 'year_basis = "spawning"', 'yearbasis = "spawning"', ['effective-females', 'means', "'yearbasis'"]),
    (OFFICE, 'region = "Region"', 'regoin = "Region"', ['effective-females', 'keys', "'regoin'"]),
    (OFFICE, 'at = "field EFS"', 'at = "field EFS", kind = "crosscheck"', ['effective-females', 'evidence', "'kind'"]),
    (FIELD, 'why = "The same', 'reason = "x", why = "The same', ['counts', 'leave_out', "'reason'"]),
    (FIELD, 'codes = { species', 'codes = { sexx = { F = "female" }, species', ['counts', 'codes', "'sexx'"]),
    ('relations.toml', 'on = [', 'populaton = "x"\non = [', ['relations.toml', "'populaton'"]),
    (FEMALES, 'ask =', 'publish = true\nask =', ['effective-females', "'publish'"]),
    (FEMALES, 'ask =', 'must_be_stated = ["sex"]\nask =', ['effective-females', "'must_be_stated'"]),
    (FEMALES, 'unit = "fish"', 'unit = "fish"\nlenght_type = "fork"', ['effective_females', "'lenght_type'"]),
    (FEMALES, 'unit = "fish"', 'unit = "fish"\nregion = "North Lakes"', ['effective_females', "'region'"]),
    (FEMALES, 'use = [', 'used = []\nuse = [', ['expect', "'used'"]),
    (FEMALES, 'facets = ["level"]', 'facets = ["level"], facet = "x"', ['refuse', "'facet'"]),
    (RATIO, 'left = "spawners"', 'left = "spawners"\nlag = 4', ['join', "'lag'"]),
    (RATIO, 'left = "spawners"', 'left = "spawners"\nsum_left = 2', ['join', "'sum_left'"]),
])
def test_unknown_key_is_named_with_its_place(workspace, file, old, new, words):
    """At any depth. A misspelled limit is a limit that nobody applies."""
    result = plant(workspace, file, old, new)
    assert_fault(result, file, 'unknown key', *words)


def test_unknown_key_has_the_full_path_of_the_specification(workspace):
    result = plant(workspace, OFFICE, 'region = "Region"', 'regoin = "Region"')
    assert_fault(result, "records/river-office.toml: record 'effective-females': keys: unknown key 'regoin'")


@pytest.mark.parametrize('old, new, words', [
    ('source = "river-office"', 'source = "lake-archive"', ['records/river-office.toml', 'source']),
    ('source = "river-office"\n', '', ['records/river-office.toml', 'source']),
    ('authority = "River-Office-stock"\n', '', ['authority']),
    ('id = "effective-females"\n', '', ['id']),
    ('table = "annual"\n', '', ['effective-females', 'table']),
    ('column = "EFS"\n', '', ['effective-females', 'column']),
    (FIRST_ROW, '', ['effective-females', 'row']),
    ('upstream = ["?"]\n', '', ['effective-females', 'upstream']),
    ('upstream = ["?"]', 'upstream = []', ['effective-females', 'upstream']),
    ('id = "total-spawners"', 'id = "effective-females"', ['effective-females']),
    ('table = "annual"', 'table = "anual"', ['effective-females', 'anual']),
    ('column = "EFS"', 'column = "EFFS"', ['effective-females', 'EFFS']),
    ('year = "Year"', 'year = "Yeer"', ['effective-females', 'keys', 'Yeer']),
    ('species = "=sockeye", ', '', ['effective-females', 'species']),
    ('population = "Stock", ', '', ['effective-females', 'population']),
    ('species = "=sockeye"', 'species = "=sokeye"', ['effective-females', 'species']),
])
def test_missing_or_wrong_part_of_a_record(workspace, old, new, words):
    assert_fault(plant(workspace, OFFICE, old, new), 'river-office', *words)


@pytest.mark.parametrize('old, new, words', [
    ('sex = "female"', 'sex = "femal"', ['sex']),
    ('sex = "female"', 'sex = "!"', ['sex']),
    ('sex = "female"', 'sex = "="', ['sex']),
    ('sex = "female"', 'sex = "=Sexx"', ['sex', 'Sexx']),
    ('property = "abundance"', 'property = "=EFS"', ['property']),
    ('stage = "spawner"', 'stage = "=Comment"', ['stage']),
    ('level = "stock"', 'level = "=Region"', ['level']),
    ('unit = "fish"', 'unit = "=Comment"', ['unit']),
    ('unit = "fish"', 'unit = "stone"', ['unit']),
    ('unit = "fish"', 'unit = "fish", fishery = "all"', ['fishery']),
    ('unit = "fish"', 'unit = "fish", length_type = "fork"', ['length_type']),
    ('year_basis = "spawning"', 'year_basis = "brood"', [re.compile('year.basis'), 'brood']),
])
def test_facet_value_outside_the_rules(workspace, old, new, words):
    """`brood` on a spawner count would move the fish one generation under the shared term."""
    assert_fault(plant(workspace, OFFICE, old, new), 'effective-females', *words)


@pytest.mark.parametrize('facet', list(SPAWNERS))
def test_missing_facet_is_a_fault_in_a_record_and_in_a_need(workspace, facet):
    """Nothing is `not stated` in silence, and no limit is forgotten in silence."""
    in_a_line = rf', {facet} = "[^"]*"|\b{facet} = "[^"]*", '  # the records write all facets on one line
    in_a_need = rf'(?m)^{facet} = .*\n'
    for file, pattern in ((OFFICE, in_a_line), (FEMALES, in_a_need)):
        text = workspace.read(file)
        assert re.search(pattern, text)
        workspace.write(file, re.sub(pattern, '', text, count=1))
    result = workspace.check()
    assert_fault(result, OFFICE, 'effective-females', facet)
    assert_fault(result, FEMALES, facet)


# --- Records: evidence ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('facet', ['stage', 'sex', 'adjustment', 'maturity', 'scale', 'unit', 'statistic',
                                   'year_basis'])
def test_stated_facet_needs_a_quote(workspace, facet):
    text = workspace.read(OFFICE)
    start = text.index('evidence')
    end = text.index('[[record]]', start)
    cited = text[start:end].replace(f'"{facet}", ', '').replace(f', "{facet}"', '').replace(
        f'  {{ for = ["{facet}"], says = "the year in which the counted fish spawned", '
        'in = "dictionary", at = "field Year" },\n', '')
    assert cited != text[start:end]
    workspace.write(OFFICE, text[:start] + cited + text[end:])
    assert_fault(workspace.check(), 'effective-females', facet)


def test_stated_fishery_needs_a_quote(workspace):
    result = plant(workspace, 'records/catch-book.toml', 'for = ["stage", "fishery", ', 'for = ["stage", ')
    assert_fault(result, 'commercial', 'fishery')


FIELD_EFS = 'in = "dictionary", at = "field EFS"'
YEAR_QUOTE = 'says = "the year in which the counted fish spawned"'


@pytest.mark.parametrize('old, new, words', [
    ('says = "adult females that spawned', 'says = "adult females that spawnd', []),
    (FIELD_EFS, 'in = "crosscheck", at = "2026"', ['document']),
    (FIELD_EFS, 'in = "annual", at = "row 2"', ['document']),
    (FIELD_EFS, 'in = "readme", at = "x"', ['document']),
    (YEAR_QUOTE, 'says = "a"', []), (YEAR_QUOTE, 'says = "the year"', []), (YEAR_QUOTE, 'says = ""', []),
])
def test_quote_that_proves_nothing(workspace, old, new, words):
    """`annual` is a table, and `readme` is a document of another source."""
    assert_fault(plant(workspace, OFFICE, old, new), OFFICE, 'effective-females', 'evidence', *words)


@pytest.mark.parametrize('mark', ['[agent] ', 'MISSING METADATA: '])
def test_our_own_text_is_no_evidence(workspace, mark):
    """The words are in the document, but an agent wrote them there, not the publisher."""
    quote = 'the season total in fish, with no correction'
    workspace.edit('sources/stream-walks/guide.txt', 'the season total in fish, with no', mark + 'the season total in '
                   'fish, with no')
    workspace.edit(STREAMS, f'adult spawners of both sexes and all origins, {quote}', mark + quote)
    workspace.pin()
    assert_fault(workspace.check(), 'stream-walks', 'adults')


def test_quote_is_found_through_markup_and_a_short_whole_line_is_enough(workspace):
    """The base workspace has `<b>`, `&amp;`, a divided word and doubled quotes. Here a whole line has two words."""
    workspace.edit('sources/river-office/dictionary.txt', 'Comment: remark', 'Spawning year\nComment: remark')
    workspace.edit(OFFICE, 'says = "the year in which the counted fish spawned"', 'says = "Spawning year"')
    workspace.pin()
    assert_passes(workspace.check())


SIGNS = ('Counts are reliable for runs of <500 fish. They are an index only, not a count of all fish, for runs of '
         '>500 fish.\n')


@pytest.mark.parametrize('says, found', [('an index only, not a count of all fish', True),
                                         ('Counts are reliable for runs of 500 fish.', False)])
def test_less_than_and_greater_than_signs_are_no_markup(tmp_path, says, found):
    """All text from `<` to the next `>` was removed, so a quote passed that jumped over it."""
    quoted = record()
    quoted['evidence'][0]['says'] = says
    made = source([['P', 1990, 41]], quoted, words=SIGNS)
    result = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])]).check()
    if found:
        assert_passes(result)
    else:
        assert_fault(result, 'alpha', 'count', 'quote')


# --- Records against their table --------------------------------------------------------------------------------------

@pytest.mark.parametrize('old, new, words', [
    ('MX = "other"', 'MY = "other"', ['counts', 'species']),
    ('CO = "coho"', 'CO = "cohoo"', ['counts', 'species', re.compile(r'\bCO\b|cohoo')]),
    ("= 'training day'", "= 'trainnig day'", ['counts', 'leave_out']),
    ('why = "The same fish are counted again on a training day."', 'why = ""', ['counts', 'leave_out', 'why']),
])
def test_codes_and_leave_out_against_the_table(workspace, old, new, words):
    assert_fault(plant(workspace, FIELD, old, new), *words)


@pytest.mark.parametrize('old, new, words', [
    ('3 = "relative"\n', '', ['adults', 'scale']),
    ('3 = "relative"', '3 = "relativ"', ['adults', 'scale', re.compile(r'\b3\b|\brelativ\b')]),
    ('[record.codes.scale]\n1 = "absolute"\n3 = "relative"\nU = "?"\n', '', ['adults', 'scale']),
])
def test_codes_of_a_facet_that_varies_by_row(workspace, old, new, words):
    """The code `9` has no meaning in the list, but its row has no number. The base workspace passes with it."""
    assert_fault(plant(workspace, STREAMS, old, new), *words)


def test_one_cell_has_one_meaning(tmp_path):
    rows = series('P', numbers(401))
    made = source(rows, record(), record('again', sex='female'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    assert_fault(workspace.check(), 'alpha', 'count', 'again')


def test_two_records_with_one_id_are_a_fault(tmp_path):
    """The second record must not take the place of the first without a word."""
    rows = [['P', 1990, 41, 43]]
    made = source(rows, record(), record(column='m', sex='female'), columns=('pop', 'year', 'n', 'm'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    assert_fault(workspace.check(), 'alpha', 'count', 'two times')


def test_where_that_matches_no_open_row_is_a_fault(tmp_path):
    """A row filter with a spelling error would give a record without rows, and nobody would see why."""
    made = source([['P', 1990, 41]], record(where='"pop" = \'p\''))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    assert_fault(workspace.check(), 'alpha', 'count', 'where')


def test_where_that_cannot_be_decided_for_a_number_is_a_fault(tmp_path):
    """A blank filter cell dropped its row without a count or a word. A row without a number may stay undecided."""
    rows = [['P', 1990, 'river', 41], ['P', 1991, '', 42], ['P', 1992, 'index', 43], ['P', 1993, '', ''],
            ['P', 1994, '', 44]]
    columns = ('pop', 'year', 'kind', 'n')

    def check(where):
        made = source(rows, record(where=where), columns=columns)
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        return make_workspace(folder, {'alpha': made}, [question('all', [need()], ['alpha/count'])]).check()

    result = check('"kind" <> \'index\'')
    assert_fault(result, 'alpha', 'count', 'where', 'coalesce', 'is null', '2 cells', 'record 3, 6')
    assert not whole(42).search(result.text) and not whole(44).search(result.text)
    assert_passes(check('coalesce("kind", \'\') <> \'index\''))
    assert_passes(check('"kind" is null or "kind" <> \'index\''))


@pytest.mark.parametrize('change', [{'where': '"pop"'}, {'leave_out': {'where': '"pop"', 'why': 'A test.'}}])
def test_filter_that_is_no_test_is_a_fault_that_names_the_record(tmp_path, change):
    """A column of text in place of a test ended as `unexpected TypeError`, with no file and no record."""
    made = source([['Pond', 1990, 41]], record(**change))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    result = workspace.check()
    assert_fault(result, 'alpha', 'count', 'expression')
    assert 'Pond' not in result.text


def test_code_cannot_give_the_brood_year_to_a_spawner_count(tmp_path):
    """The constant `brood` was a fault, but the same value passed if the year basis varied by row."""
    def check(value):
        made = source([['P', 1990, 'B', 41]], record(year_basis='=basis', codes={'year_basis': {'B': value}}),
                      columns=('pop', 'year', 'basis', 'n'))
        folder = tmp_path / value
        return make_workspace(folder, {'alpha': made}, [question('all', [need()], ['alpha/count'])]).check()

    assert_passes(check('spawning'))
    assert_fault(check('brood'), 'alpha', 'count', re.compile('year.basis'), 'brood')


def test_one_cell_may_have_two_records_that_differ_only_in_the_year(tmp_path):
    rows = [['P', year, year + 4, number] for year, number in zip(range(1990, 1996), numbers(401))]
    two = [record(base=RECRUITS, keys={'year': 'brood'}),
           record('by-return', base=RECRUITS, keys={'year': 'back'}, year_basis='return')]
    made = source(rows, *two, columns=('pop', 'brood', 'back', 'n'))
    questions = [question('by-brood', [need(base=RECRUITS, year_basis='brood')], ['alpha/count']),
                 question('by-return', [need(base=RECRUITS, year_basis='return')], ['alpha/by-return'])]
    workspace = make_workspace(tmp_path, {'alpha': made}, questions)
    assert_passes(workspace.check())


def test_two_records_may_share_a_column_if_their_rows_differ(tmp_path):
    rows = [['P', 1990, 'F', 41], ['P', 1990, 'M', 43]]
    two = [record(name, where=f'"s" = \'{code}\'', sex=name)
           for name, code in (('female', 'F'), ('male', 'M'))]
    made = source(rows, *two, columns=('pop', 'year', 's', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/female', 'alpha/male'])])
    assert_passes(workspace.check())


@pytest.mark.parametrize('row, code', [('one value for this stock and year', 1), ('one visit to the stock', 0)])
def test_repeated_key_needs_words_that_say_what_a_row_is(tmp_path, row, code):
    made = source([['P', 1990, 41], ['P', 1990, 43]], record(row=row))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    result = workspace.check()
    assert result.code == code, result.text
    if code:
        assert_fault(result, 'alpha', 'count', '2 rows repeat', 'begins with', 'one value for this', 'part')


def test_record_that_no_question_needs_is_a_fault(workspace):
    """Start from a question: a meaning that nobody asked for is not written."""
    workspace.path(HARVEST).unlink()
    workspace.path('relations.toml').unlink()
    result = workspace.check()
    for name in ('commercial', 'sport', 'total'):
        assert_fault(result, 'catch-book', name, 'no question needs this record')
    assert len([line for line in result.text.splitlines() if 'no question needs' in line]) == 3


def test_column_without_a_name_is_allowed_but_cannot_be_read(tmp_path):
    """A publisher's file can end with columns that have no name. The file must not change, so the table is used."""
    data = b'pop,year,n,,\nP,1990,41,x,\nP,1991,43,,y\n'
    workspace = make_workspace(tmp_path, {'alpha': source([], data=data)},
                               [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    assert [row['printed_value'] for row in package.table('fish')] == ['41', '43']
    workspace.edit('records/alpha.toml', '"column" = "n"', '"column" = ""')
    assert_fault(workspace.check(), 'alpha', 'count', 'column')


def test_header_without_any_name_or_with_a_name_two_times_is_a_fault(tmp_path):
    """Two names that differ only in case are one name for the database: a hold on one would test the other."""
    for number, header in enumerate((b',,,', b'pop,year,n,n', b'pop,year,n,Pop')):
        made = source([], data=header + b'\nP,1990,41,P\n')
        workspace = make_workspace(tmp_path / str(number), {'alpha': made},
                                   [question('all', [need()], ['alpha/count'])])
        assert_fault(workspace.check(), 'alpha', 'header')


def test_fault_of_one_source_is_listed_one_time(workspace):
    """A source with a wrong key cannot be used. Its tables and records give no second line for the same fault."""
    result = plant(workspace, 'sources.toml', 'publisher = "Lake Archive"', 'publishr = "Lake Archive"')
    assert_fault(result, 'lake-archive', "'publishr'")
    assert not [line for line in result.text.splitlines() if 'holds.toml' in line or 'records/' in line]


# --- Reading numbers and years ----------------------------------------------------------------------------------------

BAD_NUMBERS = ['1,23', '1_000', '1.234,5', 'nan', 'inf', 'about 987654', '1 000', '0x1F', '--5', '12*', '1,2345']


def one_table(tmp_path, cells, base=SPAWNERS, **options):
    """One stock with one cell for each year from 1990, and one good row before them."""
    good = {'hatchery_proportion': '0.5'}.get(base['property'], '77')
    rows = [['P', 1980, good]] + [['P', 1990 + step, cell] for step, cell in enumerate(cells)]
    made = source(rows, record(base=base), **options)
    return make_workspace(tmp_path, {'alpha': made}, [question('all', [need(base=base)], ['alpha/count'])])


@pytest.mark.parametrize('cell', [*BAD_NUMBERS, '1e' + '9' * 30])
def test_text_in_a_value_cell_is_a_fault_with_its_record_number(tmp_path, cell):
    """The good row is record 2 and the bad cell is record 3. The cell itself may be secret, so it is not printed."""
    result = one_table(tmp_path, [cell]).check()
    assert_fault(result, 'alpha', 'count', whole(1), whole(3))
    assert not re.search(rf'(?<!\w){re.escape(cell)}(?!\w)', result.text)


def test_table_in_the_code_page_of_windows_is_a_fault_and_not_read_with_wrong_letters(tmp_path):
    """The byte 0x92 is its apostrophe. As latin-1 it is invisible, and a hold on the name closes nothing."""
    rows = 'pop,year,n\nSmith’s Creek,1990,41\n'
    for encoding, good in (('cp1252', False), ('utf-8', True)):
        workspace = make_workspace(tmp_path / encoding, {'alpha': source([], data=rows.encode(encoding))},
                                   [question('all', [need()], ['alpha/count'])])
        result = workspace.build('all')
        if good:
            assert assert_passes(result).package.table('fish')[0]['population'] == 'Smith’s Creek'
        else:
            assert_fault(result, 'alpha', 'make a UTF-8 copy')


def test_folder_name_with_an_equals_sign_adds_no_column(tmp_path):
    """The second reader took `n=5` of the path for a column, and the program stopped with an unexpected error."""
    workspace = make_workspace(tmp_path / 'n=5', {'alpha': source(series('P', [41, 42]))},
                               [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    assert [row['value'] for row in package.table('fish')] == ['41', '42']


@pytest.mark.parametrize('zone', ['America/Vancouver', 'Pacific/Auckland'])
def test_time_zone_of_the_machine_does_not_change_a_year(tmp_path, zone):
    """One hour after the new year in UTC is still the old year in Vancouver."""
    year = 'sql:left(cast(cast("seen" as timestamptz) as varchar), 4)'
    rows = [['P', '1990-01-01 01:00:00+00', 41], ['P', '1991-12-31 23:00:00+00', 42]]
    workspace = make_workspace(tmp_path, {'alpha': source(rows, record(keys={'year': year}),
                                                          columns=('pop', 'seen', 'n'))},
                               [question('all', [need()], ['alpha/count'])])
    code = 'import sys; from question_package.__main__ import main; sys.exit(main(sys.argv[1:]))'
    package = tmp_path / 'package'
    done = subprocess.run([sys.executable, '-c', code, 'build', workspace.folder, 'all', package,
                           '--trusted-holds-sha256', workspace.digest, '--vocabulary', 'snapshot'],
                          env=os.environ | {'TZ': zone}, capture_output=True, encoding='utf-8', check=False)
    assert done.returncode == 0, done.stderr
    assert [row['year'] for row in read_csv(package / 'data/fish.csv')] == ['1990', '1991']


def test_only_five_record_numbers_are_printed(tmp_path):
    result = one_table(tmp_path, BAD_NUMBERS).check()
    assert_fault(result, 'alpha', whole(len(BAD_NUMBERS)), *(whole(number) for number in range(3, 8)))
    line = next(line for line in result.text.splitlines() if 'alpha' in line)
    assert not re.search(r'\b(8|9|10|12|13)\b', line), line


@pytest.mark.parametrize('year', ['1990.5', '1799', '2101', 'spring', '19905'])
def test_year_that_is_not_a_whole_year_is_a_fault(tmp_path, year):
    """An earlier program changed 1990.5 into 1991 without a word."""
    made = source([['P', 1980, 77], ['P', year, 78]])
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    result = workspace.check()
    assert_fault(result, 'alpha', 'count', 'year', whole(3))
    assert year not in result.text


@pytest.mark.parametrize('base, cell, code', [
    (SHARE, '40', 1), (SHARE, '-0.1', 1), (SHARE, '1.0', 0), (SHARE, '0', 0), (SPAWNERS, '-4', 1), (CATCH, '-4', 1),
    (RECRUITS, '-4', 1), (LENGTH, '-4', 1), (SPAWNERS, '0', 0)])
def test_value_outside_its_range_is_a_fault(tmp_path, base, cell, code):
    result = one_table(tmp_path, [cell], base=base).check()
    assert result.code == code, result.text
    if code:
        assert_fault(result, 'alpha', 'count', whole(3))


@pytest.mark.parametrize('cell, code', [
    ('2e280', 1), ('1e400', 1), ('9' * 281, 1), ('9e-281', 1), ('1e-400', 1), ('1e1000000', 1),
    ('9e279', 0), ('1e-280', 0), ('0e400', 0)])
def test_number_that_a_double_cannot_hold_is_a_fault_with_its_record_number(tmp_path, cell, code):
    """1e400 stopped the number test with `unexpected ...`, and 1e-400 went into a package as a zero."""
    result = one_table(tmp_path, [cell]).check()
    assert result.code == code, result.text
    if code:
        assert_fault(result, 'alpha', 'count', 'too large or too small', whole(1), whole(3))
        assert cell not in result.text


@pytest.mark.parametrize('cell, built', [
    ('99.99999999999999', False), ('0.09999999999999998', False), ('99999999999999991611392', False),
    ('9.999999999999998', True), ('0.30000000000000004', True)])
def test_value_that_the_package_cannot_hold_is_a_fault_with_its_record_number(tmp_path, cell, built):
    """The validator refused these numbers with a text that named no record. Other numbers of 17 digits stay."""
    result = one_table(tmp_path, [cell]).build('all')
    if built:
        assert assert_passes(result).package.table('fish')[1]['value'] == cell
    else:
        assert_fault(result, 'alpha', 'count', 'leave_out', whole(1), whole(3))
        assert cell not in result.text
        assert not result.package.folder.exists()


@pytest.mark.parametrize('cell', ['1e999999', '1e' + '9' * 30], ids=['product', 'exponent'])
def test_number_that_no_program_can_hold_may_be_left_out(tmp_path, cell):
    """The rule is the only way to take such a row out, but the number stopped the build before the rule could work."""
    rows = [['P', 1980, 77], ['P', 1990, cell]]
    made = source(rows, record(base=CATCH, unit='kg', leave_out={'where': '"year" = \'1990\'', 'why': 'A reason.'}))
    ask = question('all', [need(base=CATCH, unit='g')], ['alpha/count'])
    package = assert_passes(make_workspace(tmp_path, {'alpha': made}, [ask]).build('all')).package
    assert [row['value'] for row in package.table('fish')] == ['77000']


def test_cell_of_more_than_100000_characters_is_a_fault(tmp_path):
    rows = [['P', 1990, 41, 'x' * 100_001]]
    made = source(rows, record(keys={'flag': 'note'}), columns=('pop', 'year', 'n', 'note'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    result = workspace.build('all')
    assert_fault(result, '100')
    assert not result.package.folder.exists()


# --- relations.toml ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('old, new, words', [
    ('"catch-book/sport"', '"catch-book/sprt"', ['catch-book/sprt']),
    ('whole = "catch-book/total"', 'whole = "catch-book/tot"', ['catch-book/tot']),
    ('"catch-book/sport"', '"catch-book/total"', [re.compile('both|itself|circle')]),
    ('on = [', 'population = "Nroth Reach"\non = [', [re.compile('match|no (pair|row)')]),
    ('"species", "year"', '"species", "yeer"', [re.compile(r'\bon\b')]),
    ('why = "The total adds the two fisheries."', '', ['why']),
    ('part = ["catch-book/commercial", "catch-book/sport"]\n', '', ['part']),
])
def test_fault_in_relations_toml(workspace, old, new, words):
    """A rule that matches nothing let 329 double counted rows into an earlier table."""
    assert_fault(plant(workspace, 'relations.toml', old, new), 'relations.toml', *words)


@pytest.mark.parametrize('file, path, value, words', [
    ('sources.toml', ['a', 'documents'], 1.5, ["source 'a'", 'documents: expected a table']),
    ('records/a.toml', ['record', 1, 'table'], ['t'], ["record 'sport'", 'table: expected text']),
    ('records/a.toml', ['record', 1, 'column'], ['m'], ["record 'sport'", 'column: expected text']),
    ('records/a.toml', ['record', 1, 'means', 'property'], ['catch'], ["record 'sport'", 'property']),
    ('records/a.toml', ['record', 1, 'evidence', 0, 'for'], [['stage']], ["record 'sport'", 'for lists facets']),
    ('records/a.toml', ['record', 1, 'evidence', 0, 'in'], ['words'], ["record 'sport'", 'in: expected text']),
    ('records/a.toml', ['record', 1, 'upstream'], [' '], ["record 'sport'", 'upstream lists']),
    ('relations.toml', ['within'], 5, ['expected one [[within]]']),
    ('relations.toml', ['within', 0, 'part'], [['a/sport']], ['rule 1', 'part is a list of record ids']),
    ('relations.toml', ['within', 0, 'on'], [['year']], ['rule 1', 'on a list from']),
    ('relations.toml', ['within', 0, 'whole'], ['a/total'], ['rule 1', 'whole: expected text']),
    ('questions/all.toml', ['need', 0, 'property'], ['catch'], ['a need has one property']),
    ('questions/all.toml', ['need', 0, 'sex'], [['both']], ["need 'fish'", 'sex has a value']),
], ids=['documents', 'table', 'column', 'property', 'for', 'in', 'upstream', 'within', 'part', 'on', 'whole', 'need',
        'facet'])
def test_value_of_a_wrong_form_is_a_fault_with_its_place(tmp_path, file, path, value, words):
    """A list in place of a text ended as `unexpected TypeError`, with no file and no key."""
    records = [record('total', base=CATCH), record('sport', base=CATCH, column='m')]
    within = {'part': ['a/sport'], 'whole': 'a/total', 'on': ['population', 'year'], 'why': 'A test.'}
    made = {'a': source([['P', 1990, 41, 12]], *records, columns=('pop', 'year', 'n', 'm'))}
    workspace = make_workspace(tmp_path, made, [question('all', [need(base=CATCH)], ['a/total'])], [within])
    assert_passes(workspace.check())
    data = tomllib.loads(workspace.read(file))
    place = data
    for step in path[:-1]:
        place = place[step]
    place[path[-1]] = value
    write_toml(workspace.path(file), data)
    assert_fault(workspace.check(), file, *words)


def test_circle_of_rules_is_a_fault(workspace):
    workspace.write('relations.toml', workspace.read('relations.toml') + '\n[[within]]\npart = ["catch-book/total"]\n'
                    'whole = "catch-book/sport"\non = ["population", "species", "year"]\nwhy = "A circle."\n')
    assert_fault(workspace.check(), 'circle')


def test_two_rules_with_one_id_are_a_fault(workspace):
    """A review names a rule by its id, so two rules with one id would share one review."""
    text = workspace.read('relations.toml')
    workspace.write('relations.toml', text + '\n' + text.replace('The total adds', 'Again: the total adds'))
    assert_fault(workspace.check(), 'relations.toml', 'rule 2', 'catch-book/total', 'id')


def test_two_rules_that_differ_in_a_population_have_two_ids(workspace):
    text = workspace.read('relations.toml')
    workspace.write('relations.toml', text.replace('on = [', 'population = "North Reach"\non = [') + '\n'
                    + text.replace('on = [', 'population = "South Reach"\nwhole_population = "South Reach"\non = ['))
    lines = assert_passes(workspace.check('harvest')).out.splitlines()
    parts = 'catch-book/commercial+catch-book/sport'
    assert [line.split(': digest')[0] for line in lines if line.startswith('within: ')] == [
        f'within: {parts} [North Reach] in catch-book/total',
        f'within: {parts} [South Reach] in catch-book/total [South Reach]']


# --- questions --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('file, old, new, words', [
    (FEMALES, 'id = "effective-females"', 'id = "effective-female"', ['id']),
    (FEMALES, 'ask =', 'overlap = "marks"\nask =', ['overlap']),
    (FEMALES, 'sex = "female"', 'sex = "femal"', ['effective_females', 'sex']),
    (FEMALES, 'unit = "fish"', 'unit = "any"', ['unit']),
    (FEMALES, 'unit = "fish"', 'unit = ["fish", "kg"]', ['effective_females', 'one unit']),
    (FEMALES, 'unit = "fish"', 'unit = "fish"\nlength_type = "fork"', ['length_type']),
    (FEMALES, 'unit = "fish"', 'unit = "fish"\nfishery = "any"', ['fishery']),
    (FEMALES, 'species = ["sockeye"]', 'species = ["sokeye"]', ['effective_females', 'species']),
    (FEMALES, 'species = ["sockeye"]\n', '', ['species']),
    (FEMALES, 'level = "stock"', 'level = ["stock", "area"]', ['level', 'overlap']),
    (FEMALES, 'level = "stock"', 'level = "any"', ['level', 'overlap']),
    (FEMALES, 'name = "effective_females"', 'name = "Effective-Females"', ['Effective-Females']),
    (FEMALES, 'name = "effective_females"', 'name = "1st"', ['1st']),
    (FEMALES, 'name = "effective_females"', 'name = "units"', ['units']),
    (RATIO, 'name = "recruits"', 'name = "spawners"', ['spawners']),
    (RATIO, 'left = "spawners"', 'left = "spawner"', ['join', 'spawner']),
    (RATIO, 'right = "recruits"', 'right = "recruit"', ['join', 'recruit']),
    (RATIO, 'assumption = "The spawners of a year are the parents of the recruits of that brood year."', '',
     ['join', 'assumption']),
    (FEMALES, 'use = ["river-office/effective-females", "lake-archive/escapement"]', 'use = []', ['expect', 'use']),
    (FEMALES, '"lake-archive/escapement"', '"lake-archive/escapment"', ['lake-archive/escapment']),
    (FEMALES, 'record = "field-survey/counts"', 'record = "field-survey/count"', ['field-survey/count']),
    (HARVEST, 'no_near_miss = "No other source in this folder prints a catch."', '', ['expect', 'no_near_miss']),
    (HARVEST, 'no_near_miss = "No other source in this folder prints a catch."', 'refuse = 5',
     ['refuse is a list of tables']),
    (HARVEST, 'no_near_miss = "No other source in this folder prints a catch."', 'no_near_miss = ""',
     ['no_near_miss']),
    ('questions/hatchery-spawners.toml', 'use = []', 'use = ["coast-digest/spawners"]', ['none', 'use']),
    (HARVEST, 'no_near_miss = "No other source in this folder prints a catch."', 'refuse = []',
     ['refuse', 'one record or more']),
    (FEMALES, 'facets = ["level"]', 'facets = []', ['refuse', 'facets']),
    (FEMALES, 'facets = ["level"]', 'facets = ["levle"]', ['refuse', 'facets']),
    (FEMALES, 'facets = ["level"]', 'facets = [["level"]]', ['refuse', 'facets lists']),
    (FEMALES, 'facets = ["level"]', 'facets = ["level"], need = "spawners"', ['refuse', 'name a need']),
    (FEMALES, 'record = "field-survey/counts"', 'record = "catch-book/total"',
     ['refuse', 'catch-book/total', 'property']),
])
def test_fault_in_a_question(workspace, file, old, new, words):
    assert_fault(plant(workspace, file, old, new), file, *words)


@pytest.mark.parametrize('old, new', [
    ('use = ["river-office/effective-females", "lake-archive/escapement"]',
     'use = [{ record = "river-office/effective-females", need = "effective_females" }, "lake-archive/escapement"]'),
    ('use = ["river-office/effective-females", "lake-archive/escapement"]',
     'use = [["river-office/effective-females"], "lake-archive/escapement"]'),
    ('record = "field-survey/counts"', 'record = ["field-survey/counts"]'),
], ids=['use-table', 'use-list', 'refuse-list'])
def test_record_of_an_expectation_that_is_no_text_is_a_fault(workspace, old, new):
    """`use` with a table of record and need, as `refuse` takes it, ended as `unexpected TypeError`, with no file."""
    assert_fault(plant(workspace, FEMALES, old, new), FEMALES, 'expect', 'use lists the ids of records as text',
                 'Only an item of refuse takes need')


@pytest.mark.parametrize('end', ['row_id', 'source', 'not_stated', 'flag', 'part'])
def test_need_with_the_name_of_a_column_of_the_joined_table_is_a_fault(tmp_path, end):
    """The number of one need took the place of the statement about the other need, and no message came."""
    made = source([['P', 1990, 41, 81]], record(), record('young', base=RECRUITS, column='m'),
                  columns=('pop', 'year', 'n', 'm'))
    needs = [need('fish'), need(f'fish_{end}', base=RECRUITS)]
    ask = question('pair', needs, ['alpha/count'], join={'left': 'fish', 'right': f'fish_{end}', 'assumption': 'x'})
    assert_fault(make_workspace(tmp_path, {'alpha': made}, [ask]).check(), 'questions/pair.toml', 'join',
                 f'fish_{end}', 'another name')


def test_two_levels_pass_with_overlap_mark(workspace):
    workspace.edit(FEMALES, 'level = "stock"', 'level = ["stock", "conservation_unit"]')
    workspace.edit(FEMALES, 'ask =', 'overlap = "mark"\nask =')
    assert_passes(workspace.check())


# --- reviews.csv ------------------------------------------------------------------------------------------------------

HEADER = ['kind', 'id', 'sha256', 'test', 'test_output_sha256', 'author_family', 'reviewer', 'reviewer_family',
          'verdict', 'date']
RECORD = 'river-office/effective-females'


def review(digest='a' * 64, **changes):
    row = ['record', RECORD, digest, 'effective-females', 'b' * 64, 'family-one', 'Reader Two', 'family-two', 'accept',
           '2030-01-02']
    return dict(zip(HEADER, row)) | changes


def shown(workspace, name=RECORD):
    """The digest and the text that `check` prints for one record of the question."""
    text = assert_passes(workspace.check('effective-females')).text
    start = text.index(name)
    later = [text.index(other, start + 1) for other in ('lake-archive/', 'coast-digest/', 'field-survey/',
                                                        'stream-walks/', 'catch-book/', 'river-office/')
             if other in text[start + 1:]]
    part = text[start:min(later, default=len(text))]
    found = re.findall(r'\b[0-9a-f]{64}\b', part)
    assert len(found) == 1, part
    return found[0], part


@pytest.mark.parametrize('change, words', [
    ({'id': 'river-office/efective-females'}, [re.compile(r'\bid\b|efective-females')]),
    ({'kind': 'recrod'}, ['kind']),
    ({'verdict': 'accepted'}, ['verdict']),
    ({'date': '2 January 2030'}, ['date']),
    ({'date': '2030-13-02'}, ['date']),
    ({'kind': 'package', 'id': 'effective-females', 'reviewer_family': 'family-two'}, ['package', 'person']),
    ({'reviewer': ' '}, ['filled']),
    ({'test': 'no-such-question'}, ['test', 'question']),
    ({'test_output_sha256': 'b' * 63}, ['digest']),
])
def test_fault_in_reviews(workspace, change, words):
    write_csv(workspace.path('reviews.csv'), [review(**change)])
    assert_fault(workspace.check(), 'reviews.csv', *words)


def test_unknown_or_missing_column_in_reviews(workspace):
    write_csv(workspace.path('reviews.csv'), [review() | {'note': 'x'}])
    assert_fault(workspace.check(), 'reviews.csv', 'column')
    row = review()
    del row['reviewer_family']
    write_csv(workspace.path('reviews.csv'), [row])
    assert_fault(workspace.check(), 'reviews.csv', 'column')


@pytest.mark.parametrize('encoding', ['utf-8-sig', 'cp1252'])
def test_reviews_that_a_spreadsheet_program_wrote_can_be_read(workspace, encoding):
    digest, _ = shown(workspace)
    row = review(digest, reviewer='René Reader')
    text = ','.join(row) + '\n' + ','.join(row.values()) + '\n'
    workspace.path('reviews.csv').write_bytes(text.encode(encoding))
    assert 'approved for internal use' in shown(workspace)[1]


def test_optional_files_are_read_one_time(workspace):
    """A file that changed after its reading gave build.json a digest of rules that nobody applied."""
    digest, _ = shown(workspace)
    write_csv(workspace.path('reviews.csv'), [review(digest)])
    names = {name: sha256(workspace.path(name).read_bytes()) for name in ('relations.toml', 'reviews.csv')}
    opened = []

    def note(event, arguments):
        path = event_path(arguments) if event == 'open' else None
        if path in [workspace.path(name) for name in names]:
            opened.append(path.name)

    with watching(note):
        package = assert_passes(workspace.build('effective-females')).package
    assert sorted(opened) == sorted(names)
    digests = package.provenance_json('build.json')['sha256']
    assert {name: digests[name.split('.')[0]] for name in names} == names
    workspace.path('relations.toml').unlink()
    workspace.path('reviews.csv').unlink()
    package = assert_passes(workspace.build('effective-females', workspace.packages / 'without')).package
    digests = package.provenance_json('build.json')['sha256']
    assert (digests['relations'], digests['reviews']) == ('absent', 'absent')


def test_state_of_a_record_comes_from_its_reviews(workspace):
    digest, text = shown(workspace)
    assert 'proposed' in text

    def state(*rows):
        write_csv(workspace.path('reviews.csv'), list(rows))
        return shown(workspace)[1]

    accept, reject = review(digest), review(digest, verdict='reject', date='2030-02-01')
    assert 'approved for internal use' in state(accept)
    assert 'approved for internal use' in state(accept, review('c' * 64, date='2029-01-01', verdict='reject'))
    assert 'approved for internal use' in state(review(digest, reviewer_family='person'))
    assert 'approved' not in state(review(digest, reviewer_family='family-one'))
    assert 'rejected' in state(accept, reject) and 'rejected' in state(reject, accept)
    assert 'approved for internal use' in state(accept | {'date': '2030-03-01'}, reject)
    assert 'changed after review' in state(review('c' * 64))


def test_accept_by_the_family_of_the_author_changes_no_state(workspace):
    """It changed `rejected` to `proposed`. And `Family-One` was another family than `family-one`."""
    digest, _ = shown(workspace)

    def state(*rows):
        write_csv(workspace.path('reviews.csv'), list(rows))
        return shown(workspace)[1]

    own = review(digest, reviewer_family='family-one', date='2030-03-01')
    assert 'rejected' in state(review(digest, verdict='reject', date='2030-02-01'), own)
    assert 'approved for internal use' in state(review(digest), own)
    assert 'proposed' in state(own)
    assert 'proposed' in state(own | {'sha256': 'c' * 64}), 'nobody reviewed it, so nothing changed after a review'
    assert 'rejected' in state(review(digest, verdict='reject', reviewer_family='family-one'))
    for family in ('Family-One', 'family-one ', ' FAMILY-ONE'):
        assert 'proposed' in state(review(digest, reviewer_family=family))


def line_of(workspace, question, start):
    """The digest and the line that `check` prints for a join or an overlap rule."""
    lines = [line for line in assert_passes(workspace.check(question)).out.splitlines() if line.startswith(start)]
    assert len(lines) == 1, f'check prints {len(lines)} lines that start with {start}'
    digest, = re.findall(r'\b[0-9a-f]{64}\b', lines[0])
    return digest, lines[0]


def test_check_prints_the_digest_and_the_state_of_a_join_and_of_a_rule_of_the_question(workspace):
    """No command printed these digests, so a reviewer could not get the value that reviews.csv needs.

    The reading sheet gives the same state as `check`.
    """
    join, rule = 'join: recruits-per-spawner:', 'within: catch-book/commercial+catch-book/sport in catch-book/total:'
    rows = []
    for asked, start in (('recruits-per-spawner', join), ('harvest', rule)):
        digest, line = line_of(workspace, asked, start)
        assert line.endswith('; proposed')
        kind, name = start.rstrip(':').split(': ')
        rows.append(review(digest, kind=kind, id=name, test=asked))
    write_csv(workspace.path('reviews.csv'), rows)
    assert line_of(workspace, 'recruits-per-spawner', join)[1].endswith('; approved for internal use')
    assert line_of(workspace, 'harvest', rule)[1].endswith('; approved for internal use')
    sheets = [assert_passes(workspace.build(asked)).package.readme for asked in ('recruits-per-spawner', 'harvest')]
    assert 'Review state of the join: approved for internal use.' in sheets[0]
    assert f'- {rule.removeprefix("within: ")[:-1]} (approved for internal use): ' in sheets[1]
    text = assert_passes(workspace.check('effective-females')).out
    assert 'join:' not in text and 'within:' not in text


def test_digest_of_a_rule_does_not_follow_the_order_of_its_parts_and_keys(workspace):
    """The id of a rule sorts its parts, and the digest did not: an approved rule was "changed after review"."""
    start = 'within: catch-book/commercial+catch-book/sport in catch-book/total:'
    digest, _ = line_of(workspace, 'harvest', start)
    write_csv(workspace.path('reviews.csv'), [review(digest, kind='within', id=start[8:-1], test='harvest')])
    workspace.edit('relations.toml', 'part = ["catch-book/commercial", "catch-book/sport"]',
                   'part = ["catch-book/sport", "catch-book/commercial"]')
    workspace.edit('relations.toml', 'on = ["population", "species", "year"]', 'on = ["year", "species", "population"]')
    now, line = line_of(workspace, 'harvest', start)
    assert now == digest and line.endswith('; approved for internal use')
    workspace.edit('relations.toml', 'The total adds the two fisheries.', 'The total adds two fisheries.')
    now, line = line_of(workspace, 'harvest', start)
    assert now != digest and line.endswith('; changed after review')


@pytest.mark.parametrize('old, new, changed', [
    ('year_basis = "brood"\nunit = "fish"\nspecies = ["sockeye"]',
     'year_basis = "brood"\nunit = "fish"\nspecies = ["sockeye", "pink"]', True),
    ('parents of the recruits of that', 'parents of all recruits of that', True),
    ('ask = "How many', 'ask = "How very many', False),
], ids=['need', 'join', 'other words'])
def test_digest_of_a_join_follows_its_two_needs(workspace, old, new, changed):
    """An approved join stayed approved when its need got another meaning, and the joined numbers changed."""
    start = 'join: recruits-per-spawner:'
    digest, _ = line_of(workspace, 'recruits-per-spawner', start)
    write_csv(workspace.path('reviews.csv'), [review(digest, kind='join', id='recruits-per-spawner',
                                                     test='recruits-per-spawner')])
    workspace.edit(RATIO, old, new)
    now, line = line_of(workspace, 'recruits-per-spawner', start)
    assert (now != digest) is changed
    assert line.endswith('changed after review' if changed else 'approved for internal use')


@pytest.mark.parametrize('file, old, new, changed', [
    (OFFICE, 'id = "effective-females"\ntable = "annual"\ncolumn = "EFS"\nrow = "one value for this stock',
     'id = "effective-females"\ntable = "annual"\ncolumn = "EFS"\nrow = "one value for this sockeye stock', True),
    (OFFICE, 'authority = "River-Office-stock"', 'authority = "River-Office-list"', True),
    ('sources/river-office/annual.csv', ',4376,', ',4377,', True),
    ('sources/river-office/dictionary.txt', 'remark of the field crew', 'remark of the crew', True),
    (OFFICE, 'source = "river-office"', '# A comment changes no meaning.\nsource = "river-office"', False),
    ('records/lake-archive.toml', 'authority = "Lake-Archive-group"', 'authority = "Lake-Archive-names"', False),
], ids=['record', 'authority', 'table', 'document', 'comment', 'other record'])
def test_digest_of_a_record_follows_everything_that_gives_its_meaning(workspace, file, old, new, changed):
    digest, _ = shown(workspace)
    write_csv(workspace.path('reviews.csv'), [review(digest)])
    workspace.edit(file, old, new)
    workspace.pin()
    now, text = shown(workspace)
    assert (now != digest) is changed
    assert ('changed after review' if changed else 'approved for internal use') in text


@pytest.mark.parametrize('part', ['value', 'measure', 'term'])
def test_digest_of_a_record_follows_the_closed_list_and_the_vocabulary(workspace, other_program, part):
    """A review is of a meaning. A new label, a new limit of the compound term or a new definition is a new meaning."""
    digest, _ = shown(workspace)
    if part == 'term':
        pins = other_program / 'competency/snapshots/class-hierarchy.json'
        pin = next(pin for pin in json.loads(pins.read_text(encoding='utf-8')) if pin['source'] == 'gcdfo')
        file = pins.parent / pin['commit'] / 'gcdfo.ttl'
        more = f'\n<{GCDFO}SpawnerAbundance> <http://www.w3.org/2004/02/skos/core#definition> "a second definition" .\n'
        file.write_bytes(file.read_bytes() + more.encode('utf-8'))
        now = hashlib.sha256(file.read_bytes()).hexdigest()
        pins.write_text(pins.read_text(encoding='utf-8').replace(pin['sha256'], now), encoding='utf-8')
    else:
        file = other_program / 'question_package/meanings.toml'
        text = file.read_text(encoding='utf-8')
        old, new = ('"females only"', '"female fish"') if part == 'value' else ('maturity = "adults", scale', 'scale')
        assert old in text
        file.write_text(text.replace(old, new), encoding='utf-8')
    assert shown(workspace)[0] != digest


def test_digest_of_a_record_follows_the_species_of_its_rows(tmp_path, other_program):
    """With the species in a column, a new meaning of `pink` in the closed list ended no approval."""
    rows = [['P', 1990, 'pink', 41], ['P', 1991, 'chum', 42]]
    made = source(rows, record(keys={'species': 'fish'}), columns=('pop', 'year', 'fish', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    file = other_program / 'question_package/meanings.toml'
    text, seen = file.read_text(encoding='utf-8'), []
    for old, new in (('', ''), ('"coho salmon"', '"coho"'), ('"pink salmon"', '"pink"')):
        file.write_text(text.replace(old, new) if old else text, encoding='utf-8')
        seen += re.findall(r'\b[0-9a-f]{64}\b', assert_passes(workspace.check('all')).text)
    assert len(seen) == 3 and seen[0] == seen[1] != seen[2]


def test_new_words_in_the_gate_do_not_end_an_approval(workspace):
    """The digest of a record has a fixed list of parts, and the gate is not one of them."""
    digest, _ = shown(workspace)
    workspace.edit('holds.toml', 'No study keeps these rows closed.', 'No study closes these rows.')
    assert shown(workspace)[0] == digest


# --- The closed list --------------------------------------------------------------------------------------------------

@pytest.fixture
def other_program(tmp_path):
    """A copy of the program that a test can change. This file then uses the copy until the end of the test."""
    root = tmp_path / 'program'
    shutil.copytree(ROOT / 'question_package', root / 'question_package', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(ROOT / 'competency/snapshots', root / 'competency/snapshots')
    for name in ('pipelines', 'python'):
        (root / name).symlink_to(ROOT / name)
    with program_at(root):
        yield root


@contextlib.contextmanager
def program_at(root):
    def forget():
        return {name: sys.modules.pop(name) for name in list(sys.modules) if name.split('.')[0] == 'question_package'}

    before = forget()
    sys.path.insert(0, str(root))
    importlib.invalidate_caches()
    try:
        yield
    finally:
        forget()
        sys.path.remove(str(root))
        sys.modules.update(before)


SMN = 'https://w3id.org/smn/'
GCDFO = 'https://w3id.org/gcdfo/salmon#'


def add_to_the_closed_list(root, text):
    """Terms are full addresses here. If the list writes them as `smn:Name`, the new text does the same."""
    file = root / 'question_package/meanings.toml'
    old = file.read_text(encoding='utf-8')
    if SMN not in old:
        text = text.replace(SMN, 'smn:').replace(GCDFO, 'gcdfo:')
    file.write_text(f'{old.rstrip()}\n\n{text}', encoding='utf-8')


def invented(facet, term):
    return f'[{facet}.invented_value]\nlabel = "invented"\nterm = "{term}"\nfit = "same"\n'


@pytest.mark.parametrize('facet, term', [
    ('length_type', SMN + 'standardLength'), ('stage', SMN + 'CatchContext'), ('origin', SMN + 'HatcheryOrigin'),
    ('scale', GCDFO + 'RelativeIndexDataType'), ('year_basis', SMN + 'CatchYearBasis'),
    ('statistic', SMN + 'MedianStatisticalModifier')])
def test_term_of_the_right_kind_passes(workspace, other_program, facet, term):
    """The control for the next test: a new value with a good term is no fault."""
    add_to_the_closed_list(other_program, invented(facet, term))
    assert_passes(workspace.check())


@pytest.mark.parametrize('facet, term, kind', [
    ('length_type', SMN + 'NoSuchTermXYZ', ''), ('length_type', SMN + 'ForkLengthMeasurement', ''),
    ('length_type', SMN + 'Abundance', ''), ('stage', GCDFO + 'AbsoluteAbundanceDataType', ''),
    ('stage', SMN + 'HatcheryOrigin', ''), ('scale', SMN + 'SpawnerStageContext', ''),
    ('origin', SMN + 'ReturnYearBasis', ''), ('year_basis', SMN + 'NaturalOrigin', ''),
    ('statistic', SMN + 'NaturalOrigin', ''), ('species', 'sockeye salmon', ''),
    ('stage', SMN + 'MeasurementContextScheme', 'scheme'), ('origin', SMN + 'SalmonOriginScheme', 'scheme'),
    ('stage', SMN + 'MeasurementContext', 'top concept'), ('origin', SMN + 'SalmonOrigin', 'top concept'),
    ('year_basis', SMN + 'YearBasis', 'top concept'), ('origin', GCDFO + 'IntegratedStatusBinary', 'deprecated')])
def test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command(workspace, other_program, facet, term, kind):
    """No record uses the new value: the whole list is tested. Invented addresses passed every check before."""
    add_to_the_closed_list(other_program, invented(facet, term))
    assert_fault(workspace.check(), 'meanings.toml', facet, 'invented_value', kind)
    result = workspace.build('harvest')
    assert_fault(result, 'meanings.toml', facet, 'invented_value', kind)
    assert not result.package.folder.exists()


@pytest.mark.parametrize('cell, term', [
    ('characteristic', SMN + 'CatchAbundance'), ('characteristic', SMN + 'alevin'), ('term', SMN + 'Abundance'),
    ('entity', SMN + 'NaturalOrigin'), ('term', SMN + 'NoSuchTermXYZ')])
def test_cell_of_a_measure_has_the_right_kind(workspace, other_program, cell, term):
    """A compound term such as catch abundance is no property; it is what the property and the fish make together."""
    file = other_program / 'question_package/meanings.toml'
    text = file.read_text(encoding='utf-8')
    measure = text.index('[[measure]]')
    place = re.compile(rf'(?m)^{cell} = "[^"]*"')
    assert place.search(text, measure), f'the first measure has no {cell}'
    used = term if SMN in text else term.replace(SMN, 'smn:')
    file.write_text(text[:measure] + place.sub(f'{cell} = "{used}"', text[measure:], count=1), encoding='utf-8')
    assert_fault(workspace.check(), 'meanings.toml', 'measure', re.compile(rf'\b{cell}\b|{term}'))


def test_each_term_of_a_measure_has_a_definition():
    """The digest of a record holds these definitions. A blank one lets a review stay when the definition changes."""
    from question_package.terms import Vocabulary, load_meanings
    vocabulary = Vocabulary('snapshot')
    for measure in load_meanings()['measure']:
        for cell in ('characteristic', 'term'):
            assert vocabulary.facts(measure[cell])['definition'].strip(), measure[cell]


ONE_FISH = LENGTH | {'level': 'fish', 'statistic': 'individual'}


@pytest.mark.parametrize('base, facet', [(RELEASES, 'origin'), (ONE_FISH, 'statistic')])
def test_closed_list_can_state_these_meanings(tmp_path, base, facet):
    """Released fish can be of natural origin, and the length of one fish is no statistic over several fish."""
    workspace = make_workspace(tmp_path, {'alpha': source(series('P', [41, 42]), record(base=base))},
                               [question('all', [need(base=base)], ['alpha/count'])])
    assert_passes(workspace.check('all'))


def test_share_has_no_scale(tmp_path):
    """A share is not an absolute number and not an index, so a record cannot state a scale for it."""
    made = record(base=SHARE | {'scale': 'absolute'})
    workspace = make_workspace(tmp_path, {'alpha': source(series('P', ['0.2', '0.3']), made)},
                               [question('all', [need(base=SHARE)], ['alpha/count'])])
    assert_fault(workspace.check(), 'alpha.toml', "unknown key 'scale'")


def test_changed_vocabulary_file_is_found(workspace, other_program):
    """The snapshot is pinned. A file that somebody edited could make an invented term exist."""
    folder = other_program / 'competency/snapshots'
    first = json.loads((folder / 'class-hierarchy.json').read_text(encoding='utf-8'))[0]
    file = folder / first['commit'] / first['file'].split('/')[-1]
    file.write_text(file.read_text(encoding='utf-8') + '\n# changed\n', encoding='utf-8')
    assert_fault(workspace.check(), re.compile('sha-?256|vocabular|snapshot', re.I))

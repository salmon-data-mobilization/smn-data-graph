"""Break each check of the question package program on purpose, and require that a named test then fails.

    python tests/question_package_mutants.py [--jobs N] [--only WORDS]
    python tests/question_package_mutants.py --find WORDS

Run it from the repository root. It uses invented data only. It needs Linux or macOS, because each run is a fork of
this process: the libraries are loaded one time.

Each entry of MUTANTS is one small wrong change to the program, in four lines or more:

    (what is wrong after the change, file, function,
     old text, new text,
     the test that must then fail, or some tests)

The old text must occur exactly one time in that function, or the script stops. The function is '' for text that is in
no function. A method is named with its class, for example `Table.load`. A test name can end with words in brackets:
then only the cases whose id has these words run.

The working tree never changes. Each mutant gets its own copy of the program and of the tests in a temporary folder,
and the script checks that the tests imported that copy. The named tests must first pass on an unchanged copy.

A mutant is KILLED only if a named test fails by an assertion about the result of the program. These are not kills:
an edit that Python cannot read, an import error, a test that fails with another error, and a program that stops with
its own message `unexpected ...`. So choose an edit that leaves a program that runs.

If a mutant survives, first ask if the edit changes nothing; then choose another edit. `--find WORDS` runs all tests
of the three test files on the mutants whose label has the words, and lists the tests that kill each one.
"""

import argparse
import ast
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True  # the working tree gets no __pycache__ from this script

import duckdb  # noqa: E402, F401  (loaded before the fork, so that a mutant does not pay for it)
import metasalmonpy  # noqa: E402, F401
import pandas  # noqa: E402, F401
import pyoxigraph  # noqa: E402, F401
import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = 'question_package'
MODULES = ('__main__', 'choose', 'package', 'sources', 'terms', 'workspace')
HELPERS = 'question_package_helpers'
TEST_FILES = ('test_question_workspace.py', 'test_question_choose.py', 'test_question_package.py')
SECONDS = 240  # one run that takes longer is stopped; a mutant that never ends is not killed by an assertion
# Put before the last lines of the copied __main__.py. It records each stop of the program with `unexpected ...`.
RECORDER = '''
_complain = complain


def complain(message):
    """Added by tests/question_package_mutants.py: a mutant that breaks the program is not a kill."""
    if message.startswith('unexpected '):
        with open({log!r}, 'a', encoding='utf-8') as handle:
            handle.write(message + '\\n')
    return _complain(message)

'''
LAST_LINES = "\nif __name__ == '__main__':"
# Two lists of the program, as they stand in terms.py and choose.py. A mutant takes one word out of a list.
LIMITS = "LIMITS = ('sex', 'adjustment', 'origin', 'maturity', 'fishery', 'statistic')"
DIFFER = ("DIFFER = ('property', 'stage', 'sex', 'adjustment', 'origin', 'maturity', 'fishery', 'statistic', 'unit', "
          "'year_basis')")

MUTANTS = [
    # Pins
    ('a changed table passes', 'sources.py', 'Table.__init__',
     "self.sha256 == pin['sha256']", 'True',
     'test_changed_table_is_found_also_with_an_old_file_date'),
    ('a changed document passes', 'sources.py', 'read_document',
     "sha256_bytes(data) == entry['sha256']", 'True',
     'test_changed_document_is_a_fault'),
    ('a copy of a table is a document', 'sources.py', 'read_document',
     "entry['sha256'] != pin and ", '',
     'test_copy_of_a_table_cannot_be_a_document'),
    ('two names for one table pass', 'sources.py', 'load_holds',
     'twin == key,', 'True,',
     'test_two_tables_with_the_same_bytes_are_a_fault'),
    ('a changed vocabulary file passes', 'terms.py', 'Vocabulary._snapshot',
     "sha256_bytes(data) == pin['sha256'],", 'True,',
     'test_changed_vocabulary_file_is_found'),
    ('a file outside the folder of the source passes', 'sources.py', 'locate_source',
     "entry['path'].is_file() and inside(entry['path'], source['folder'])", "entry['path'].is_file()",
     'test_path_that_leaves_the_folder_of_the_source_is_a_fault[annual.csv]'),
    ('a link is not resolved', 'sources.py', 'inside',
     'path.resolve()', '(path.parent.resolve() / path.name)',
     'test_link_that_leaves_the_folder_of_the_source_is_a_fault[annual.csv]'),
    ('a path of this machine passes', 'sources.py', 'locate_source',
     "require(not Path(entry['file']).is_absolute(),", 'require(True,',
     'test_path_of_this_machine_is_a_fault[annual.csv]'),
    ('a table in the code page of Windows passes', 'sources.py', 'Table.__init__',
     "self.encoding == 'utf-8' or", 'True or',
     'test_table_in_the_code_page_of_windows_is_a_fault_and_not_read_with_wrong_letters'),
    ('the time zone of the machine decides', 'sources.py', '',
     "TimeZone='UTC'", "TimeZone='Pacific/Auckland'",
     'test_time_zone_of_the_machine_does_not_change_a_year'),
    # The digest of the holds, and the form of holds.toml
    ('the digest of the holds is not compared', 'sources.py', 'load_holds',
     'sha256_bytes(data) == trusted', 'True',
     'test_holds_file_that_is_not_approved_stops_before_all_else[delete a hold]'),
    ('holds.toml is read a second time for the rules', 'sources.py', 'load_holds',
     "parse_toml(data, 'holds.toml')", "parse_toml((workspace / 'holds.toml').read_bytes(), 'holds.toml')",
     'test_holds_file_is_read_one_time'),
    ('the digest of the present holds is printed', 'sources.py', 'load_holds',
     "'holds.toml is not the approved file'", "f'holds.toml is not the approved file, which is {sha256_bytes(data)}'",
     'test_holds_file_that_is_not_approved_stops_before_all_else[nothing]'),
    ('a table without a hold needs no words', 'sources.py', 'load_holds',
     "if not entry['hold']:", 'if False:',
     'test_fault_in_holds_toml[open = ""]'),
    ('a hold may state that it closes 0 rows', 'sources.py', 'load_holds',
     "type(hold['rows']) is int and hold['rows'] > 0", "type(hold['rows']) is int",
     'test_hold_that_closes_no_row_is_a_fault_also_if_it_says_so'),
    ('a hold may leave every column open', 'sources.py', 'Table.check_holds',
     "set(self.header) - set(hold['open_columns'])", 'True',
     'test_fault_in_holds_toml[EFS]'),
    # The SQL guard
    ('guard: a subquery passes', 'sources.py', '',
     "'FUNCTION'}", "'FUNCTION', 'SUBQUERY'}",
     'test_sql_that_leaves_its_own_row_is_refused[subquery]'),
    ('guard: a window passes', 'sources.py', '',
     "'FUNCTION'}", "'FUNCTION', 'WINDOW'}",
     'test_sql_that_leaves_its_own_row_is_refused[window]'),
    ('guard: a star expression passes', 'sources.py', '',
     "'FUNCTION'}", "'FUNCTION', 'STAR'}",
     'test_sql_that_leaves_its_own_row_is_refused[star]'),
    ('guard: random() passes', 'sources.py', '',
     "'lower', 'upper'}", "'lower', 'upper', 'random'}",
     'test_sql_that_leaves_its_own_row_is_refused[random]'),
    ('guard: error() passes', 'sources.py', '',
     "'lower', 'upper'}", "'lower', 'upper', 'error'}",
     'test_sql_that_leaves_its_own_row_is_refused[error function]'),
    ('guard: an aggregate passes', 'sources.py', '',
     "'lower', 'upper'}", "'lower', 'upper', 'max'}",
     'test_sql_that_leaves_its_own_row_is_refused[aggregate]'),
    ('guard: a function that reads a file passes', 'sources.py', '',
     "'lower', 'upper'}", "'lower', 'upper', 'read_text'}",
     'test_sql_that_leaves_its_own_row_is_refused[file function]'),
    ('guard: a function that reads a setting passes', 'sources.py', '',
     "'lower', 'upper'}", "'lower', 'upper', 'current_setting'}",
     'test_sql_that_leaves_its_own_row_is_refused[setting]'),
    ('guard: an unknown column passes', 'sources.py', 'walk',
     'require(names[0] in columns,', 'require(True,',
     'test_fault_in_holds_toml[Stok]'),
    ('guard: the message of the database is printed', 'sources.py', 'run',
     "({type(error).__name__})')", "({type(error).__name__}: {error})')",
     'test_error_of_the_database_never_prints_a_cell'),
    ('guard: the text of a hold is not checked', 'sources.py', 'Table.check_holds',
     "guard(hold['where'], self.header, where)", 'set(self.header)',
     'test_the_guard_covers_each_place_with_sql[holds.toml]'),
    ('guard: the text of leave_out is not checked', 'workspace.py', 'load_record',
     "filters |= sources.guard(record['leave_out']['where'], table.header, f'{where}: leave_out')",
     'filters |= set(table.header)',
     'test_the_guard_covers_each_place_with_sql[field-survey]'),
    ('guard: the text of a key is not checked', 'workspace.py', 'load_record',
     'key_columns |= sources.guard(value[4:], table.header, place)', 'key_columns |= set(table.header)',
     'test_the_guard_covers_each_place_with_sql[river-office]'),
    # The holds and the mask
    ('mask: a condition that cannot be decided opens the row', 'sources.py', 'Table.close_rows',
     "~hit.astype('boolean').eq(False).fillna(False).to_numpy(dtype=bool)",
     "hit.astype('boolean').fillna(False).to_numpy(dtype=bool)",
     'test_null_and_untidy_names_are_closed'),
    ('mask: a hold may close another number of rows', 'sources.py', 'Table.close_rows',
     "int(shut.sum()) == hold['rows'],", 'True,',
     'test_fault_in_holds_toml[rows = 11]'),
    ('mask: a column is open if any hold opens it', 'sources.py', 'Table.close_rows',
     "if column not in hold['open_columns']:", "if column not in {c for h in self.holds for c in h['open_columns']}:",
     'test_open_columns_open_only_what_every_hold_opens'),
    ('mask: names keep their spaces before the test of a hold', 'sources.py', 'Table.load',
     'clean(v) for v in values', '(v if v.lower() not in MISSING else None) for v in values',
     'test_null_and_untidy_names_are_closed'),
    ('mask: a double space stays in a name', 'sources.py', 'clean',
     "' '.join(cell.replace('\\u00a0', ' ').split())", "cell.replace('\\u00a0', ' ').strip()",
     'test_null_and_untidy_names_are_closed'),
    ('mask: rows with a closed value stay in a record', 'workspace.py', 'read_rows',
     "open_value = ~table.closed[record['column']]", "open_value = ~(table.closed[record['column']] & False)",
     'test_closing_is_by_source_row_not_by_the_keys_of_a_record'),
    ('mask: a filter may read a closed cell', 'workspace.py', 'read_rows',
     'hidden = int((table.closed[column] & open_value).sum())', 'hidden = 0',
     'test_record_that_reads_a_closed_cell_beside_an_open_value_is_a_fault[where]'),
    ('mask: a key or a facet may read a closed cell', 'workspace.py', 'read_rows',
     'hidden = int(table.closed[column][places].sum())', 'hidden = 0',
     'test_record_that_reads_a_closed_cell_beside_an_open_value_is_a_fault[facet]'),
    # Parse rules
    ('parse: comma groups of any length', 'sources.py', '',
     '(,[0-9]{3})+', '(,[0-9]+)+',
     'test_text_in_a_value_cell_is_a_fault_with_its_record_number[1,23]'),
    ('parse: no exponent', 'sources.py', '',
     '([eE][+-]?[0-9]+)?', '',
     'test_numbers_are_read_exactly'),
    ('parse: a missing value is zero', 'sources.py', 'number',
     'NUMBER.fullmatch(cell) else None', 'NUMBER.fullmatch(cell) else Decimal(0)',
     'test_missing_marks_are_missing_and_never_zero'),
    ('parse: n/a is no missing mark', 'sources.py', '',
     "'n/a', ", '',
     'test_missing_marks_are_missing_and_never_zero'),
    ('parse: a point is no missing mark', 'sources.py', '',
     "'nd', '.'}", "'nd'}",
     'test_missing_marks_are_missing_and_never_zero'),
    ('parse: missing marks only in lower case', 'sources.py', 'clean',
     'cell.lower() in MISSING', 'cell in MISSING',
     'test_missing_marks_are_missing_and_never_zero'),
    ('parse: a zero is a missing value', 'workspace.py', 'parse_rows',
     "rows.loc[no_number, 'group']", "rows.loc[np.array([not n for n in numbers], dtype=bool), 'group']",
     'test_used_rows_keep_the_zero_and_the_printed_species_in_any_case'),
    ('parse: the year 1799 passes', 'sources.py', '',
     'YEARS = (1800, 2100)', 'YEARS = (1700, 2100)',
     'test_year_that_is_not_a_whole_year_is_a_fault[1799]'),
    ('parse: the year 2101 passes', 'sources.py', '',
     'YEARS = (1800, 2100)', 'YEARS = (1800, 2200)',
     'test_year_that_is_not_a_whole_year_is_a_fault[2101]'),
    ('parse: a year that is no year is a row without a year', 'workspace.py', 'parse_rows',
     'keep & printed & no_year)', 'keep & printed & False)',
     'test_year_that_is_not_a_whole_year_is_a_fault[spring]'),
    ('parse: text in a value cell is a missing value', 'workspace.py', 'parse_rows',
     'keep & printed & no_number)', 'keep & printed & False)',
     'test_text_in_a_value_cell_is_a_fault_with_its_record_number[0x1F]'),
    ('parse: more than five record numbers are printed', 'workspace.py', 'stop_at',
     'found[:5]', 'found[:50]',
     'test_only_five_record_numbers_are_printed'),
    ('parse: a negative count passes', 'workspace.py', 'parse_rows',
     '(low and v < 0)', '(low and False)',
     'test_value_outside_its_range_is_a_fault[base4--4-1]'),
    ('parse: a negative catch passes', 'workspace.py', '',
     "NOT_NEGATIVE = ('abundance', 'catch', ", "NOT_NEGATIVE = ('abundance', ",
     'test_value_outside_its_range_is_a_fault[base5--4-1]'),
    ('parse: a proportion above 1 passes', 'workspace.py', 'parse_rows',
     'v > top', 'False',
     'test_value_outside_its_range_is_a_fault[base0-40-1]'),
    ('parse: the product is made with floats', 'choose.py', 'rows_of',
     'float(n * by)', 'float(n) * float(by)',
     'test_units_are_converted_with_exact_decimals'),
    ('parse: a unit factor is wrong', 'meanings.toml', '',
     '"lb to kg" = "0.45359237"', '"lb to kg" = "0.4536"',
     'test_units_are_converted_with_exact_decimals'),
    ('parse: an unlisted pair of units has the factor 1', 'terms.py', 'factor',
     ".get(f'{printed} to {wanted}')", ".get(f'{printed} to {wanted}', '1')",
     'test_unit_without_a_listed_factor_is_refused_and_never_gets_the_factor_1'),
    ('parse: the header is record 0', 'workspace.py', 'read_rows',
     "rows = pd.DataFrame({'source_record': passing[ROW].to_numpy()})",
     "rows = pd.DataFrame({'source_record': passing[ROW].to_numpy() - 1})",
     'test_bytes_of_the_table_are_read_with_care'),
    ('parse: the byte-order mark stays', 'sources.py', 'decode',
     "data.decode('utf-8-sig')", "data.decode('utf-8')",
     'test_bytes_of_the_table_are_read_with_care'),
    ('parse: two column names that differ only in case pass', 'sources.py', 'records_of',
     '{name.lower() for name in names}', 'set(names)',
     'test_header_without_any_name_or_with_a_name_two_times_is_a_fault'),
    ('parse: species codes in one case only', 'workspace.py', 'translate',
     "code.lower() in ws.meanings['species']", "code in ws.meanings['species']",
     'test_used_rows_keep_the_zero_and_the_printed_species_in_any_case'),
    # Meaning records
    ('record: an unknown key passes', 'terms.py', 'check_keys',
     'for key in sorted(data.keys() - set(allowed)):', 'for key in []:',
     'test_unknown_key_has_the_full_path_of_the_specification'),
    ('record: a missing facet is "not stated"', 'workspace.py', 'check_means',
     "check_keys(means, applies, f'{where}: means', applies)",
     "check_keys(means, applies, f'{where}: means')\n"
     "    means.update({f: '?' for f in applies if f not in means})",
     'test_missing_facet_is_a_fault_in_a_record_and_in_a_need[adjustment]'),
    ('record: a value outside the closed list passes', 'workspace.py', 'check_means',
     "require(value == '?' or value in m[facet],", 'require(True,',
     'test_facet_value_outside_the_rules[femal]'),
    ('record: "!" without words passes', 'workspace.py', 'check_means',
     "require(value[1:].strip() and facet != 'property',", 'require(True,',
     'test_facet_value_outside_the_rules[sex = "!"]'),
    ('record: a spawner count by brood year passes', 'workspace.py', 'check_codes',
     "record['means']['stage'] != 'spawner' or 'brood' not in bases,", 'True,',
     'test_facet_value_outside_the_rules[brood]'),
    ('record: a code may give the brood year to a spawner count', 'workspace.py', 'check_codes',
     "bases = [record['means']['year_basis'], *codes.get('year_basis', {}).values()]",
     "bases = [record['means']['year_basis']]",
     'test_code_cannot_give_the_brood_year_to_a_spawner_count'),
    ('record: a code value outside the closed list passes', 'workspace.py', 'check_codes',
     'and (value in allowed or (', 'and (True or (',
     'test_codes_and_leave_out_against_the_table[cohoo]'),
    ('record: a printed code without a translation is "not stated"', 'workspace.py', 'parse_rows',
     'has_number & is_none(translated))', 'has_number & False)',
     'test_codes_and_leave_out_against_the_table[MY = ]'),
    ('record: a code on a row without a number is a fault', 'workspace.py', 'parse_rows',
     'has_number & is_none(translated)', 'keep & is_none(translated)',
     'test_fixture_has_no_fault_and_check_prints_what_it_tested'),
    ('record: leave_out may remove no row', 'workspace.py', 'read_rows',
     "'leave_out' not in record or left.any()", 'True',
     'test_codes_and_leave_out_against_the_table[trainnig]'),
    ('record: where may match no row', 'workspace.py', 'read_rows',
     "'where' not in record or len(places)", 'True',
     'test_where_that_matches_no_open_row_is_a_fault'),
    ('record: where may give no answer for a row with a number', 'workspace.py', 'read_rows',
     "found['w'].isna().to_numpy() & has_value)", "found['w'].isna().to_numpy() & False)",
     'test_where_that_cannot_be_decided_for_a_number_is_a_fault'),
    ('record: where must give an answer also for a row without a number', 'workspace.py', 'read_rows',
     "found['w'].isna().to_numpy() & has_value)", "found['w'].isna().to_numpy())",
     'test_where_that_cannot_be_decided_for_a_number_is_a_fault'),
    ('record: an empty upstream passes', 'workspace.py', 'load_record',
     "isinstance(record['upstream'], list) and record['upstream']\n", "isinstance(record['upstream'], list)\n",
     'test_missing_or_wrong_part_of_a_record[upstream = []]'),
    ('record: an id may occur two times', 'workspace.py', 'load_record',
     "record['id'] not in ws.records", 'True',
     'test_two_records_with_one_id_are_a_fault'),
    ('record: a repeated key needs no words', 'workspace.py', 'parse_rows',
     "not repeats or not record['row'].lower().startswith('one value for this'),", 'True,',
     'test_repeated_key_needs_words_that_say_what_a_row_is[one value]'),
    ('record: one cell may have two meanings', 'workspace.py', 'one_meaning_for_a_cell',
     'if used[0] & used[1] and not only_year:', 'if False:',
     'test_one_cell_has_one_meaning'),
    ('record: two records for one cell never pass', 'workspace.py', 'one_meaning_for_a_cell',
     'if used[0] & used[1] and not only_year:', 'if used[0] & used[1]:',
     'test_one_cell_may_have_two_records_that_differ_only_in_the_year'),
    ('record: a record that no question needs passes', 'choose.py', 'examine',
     'ws.faults.append(f\'{ws.records[name]["_"]["where"]}: no question needs this record\')', 'pass',
     'test_record_that_no_question_needs_is_a_fault'),
    # Evidence
    ('evidence: text of an agent passes', 'workspace.py', 'check_evidence',
     "'[agent]' not in says.lower() and ", '',
     'test_our_own_text_is_no_evidence[agent]'),
    ('evidence: text of our own package passes', 'workspace.py', 'check_evidence',
     " and 'missing metadata' not in says.lower()", '',
     'test_our_own_text_is_no_evidence[MISSING]'),
    ('evidence: a quote of one word passes', 'workspace.py', 'check_evidence',
     'len(says.split()) >= 3 or says in cells,', 'True,',
     'test_quote_that_proves_nothing'),
    ('evidence: a short whole line is refused', 'workspace.py', 'check_evidence',
     'len(says.split()) >= 3 or says in cells,', 'len(says.split()) >= 3,',
     'test_quote_is_found_through_markup_and_a_short_whole_line_is_enough'),
    ('evidence: a quote that is not in the document passes', 'workspace.py', 'check_evidence',
     'any(says in form for form in joined)', 'True',
     'test_quote_that_proves_nothing[spawnd]'),
    ('evidence: a stated facet needs no quote', 'workspace.py', 'check_evidence',
     'f not in NO_QUOTE and f not in quoted]', 'f not in NO_QUOTE and False]',
     'test_stated_facet_needs_a_quote[adjustment]'),
    ('evidence: markup is part of the words', 'workspace.py', 'plain',
     "re.sub(r'<[/!?]?[A-Za-z\\[-][^<>]*>', ' ', words)", 'words',
     'test_fixture_has_no_fault_and_check_prints_what_it_tested'),
    ('evidence: all between "<" and ">" is markup', 'workspace.py', 'plain',
     "r'<[/!?]?[A-Za-z\\[-][^<>]*>'", "r'<[^<>]+>'",
     'test_less_than_and_greater_than_signs_are_no_markup'),
    ('evidence: a word that is divided at a line end is not found', 'workspace.py', 'document',
     "for glue in ('', '-')]", "for glue in ('-',)]",
     'test_fixture_has_no_fault_and_check_prints_what_it_tested'),
    # The digest of a record, and reviews
    ('digest: without the record', 'workspace.py', 'record_digest',
     'record=public(record),', 'record={},',
     'test_digest_of_a_record_follows_everything_that_gives_its_meaning[record]'),
    ('digest: without the table', 'workspace.py', 'record_digest',
     "table_sha256=record['_']['table'].sha256,", "table_sha256='',",
     'test_digest_of_a_record_follows_everything_that_gives_its_meaning[table]'),
    ('digest: without the documents', 'workspace.py', 'record_digest',
     "documents={name: ws.sources[record['source']]['documents'][name]['sha256'] for name in cited},", 'documents={},',
     'test_digest_of_a_record_follows_everything_that_gives_its_meaning[document]'),
    ('digest: with the holds', 'workspace.py', 'record_digest',
     'record=public(record),', 'record=public(record), holds=ws.holds_sha256,',
     'test_new_words_in_the_gate_do_not_end_an_approval'),
    ('digest: without the values of the closed list', 'workspace.py', 'record_digest',
     'meanings=used, ', '',
     'test_digest_of_a_record_follows_the_closed_list_and_the_vocabulary[value]'),
    ('digest: without the compound terms of the closed list', 'workspace.py', 'record_digest',
     'measures=measures,', 'measures=len(measures),',
     'test_digest_of_a_record_follows_the_closed_list_and_the_vocabulary[measure]'),
    ('digest: without the labels and definitions of the terms', 'workspace.py', 'record_digest',
     'terms=[ws.vocabulary.facts(term) for term in sorted(terms)])', 'terms=sorted(terms))',
     'test_digest_of_a_record_follows_the_closed_list_and_the_vocabulary[term]'),
    ('digest: without the species of the rows', 'workspace.py', 'record_digest',
     "record['_']['rows']['species'].unique()", "record['_']['rows']['species'].unique()[:0]",
     'test_digest_of_a_record_follows_the_species_of_its_rows'),
    ('digest: only the first definition of a term', 'terms.py', 'Vocabulary.facts',
     "' | '.join(sorted(values))", "min(values, default='')",
     'test_digest_of_a_record_follows_the_closed_list_and_the_vocabulary[term]'),
    ('digest: a definition under IAO_0000115 is not read', 'terms.py', 'Vocabulary.facts',
     "(f'{SKOS}definition', IAO_DEFINITION)", "(f'{SKOS}definition',)",
     'test_each_term_of_a_measure_has_a_definition'),
    ('digest: that of a join is without its needs', 'workspace.py', 'digest_of',
     "needs=[need for need in ws.questions[name]['need'] if need['name'] in sides]", 'needs=[]',
     'test_digest_of_a_join_follows_its_two_needs[need]'),
    ('check: without the digest of a join and of a rule', '__main__.py', 'run',
     '(*choose.verdict_lines(result), *choose.review_lines(ws, result))', 'choose.verdict_lines(result)',
     'test_check_prints_the_digest_and_the_state_of_a_join_and_of_a_rule_of_the_question'),
    ('check: without the digest of a join', 'choose.py', 'review_lines',
     "if 'join' in question else []", 'if False else []',
     'test_check_prints_the_digest_and_the_state_of_a_join_and_of_a_rule_of_the_question'),
    ('check: without the digest of a rule', 'choose.py', 'review_lines',
     "things += [('within', rule_id(rule), rule) for rule in rules_of(ws, result)]", 'pass',
     'test_check_prints_the_digest_and_the_state_of_a_join_and_of_a_rule_of_the_question'),
    ('review: other columns pass', 'workspace.py', 'load_reviews',
     'rows and tuple(rows[0]) == REVIEW', 'rows',
     'test_unknown_or_missing_column_in_reviews'),
    ('review: a file of a spreadsheet program cannot be read', 'workspace.py', 'load_reviews',
     'sources.decode(data)[0]', "data.decode('utf-8', 'ignore')",
     'test_reviews_that_a_spreadsheet_program_wrote_can_be_read[utf-8-sig]'),
    ('review: an unknown id passes', 'workspace.py', 'load_reviews',
     "row['kind'] in known and row['id'] in known[row['kind']]", "row['kind'] in known",
     'test_fault_in_reviews[change0]'),
    ('review: a blank cell passes', 'workspace.py', 'load_reviews',
     'len(cells) == len(REVIEW) and all(c.strip() for c in cells)', 'len(cells) == len(REVIEW)',
     'test_fault_in_reviews[change6]'),
    ('review: a test that is no question passes', 'workspace.py', 'load_reviews',
     "require(row['test'] in ws.questions,", 'require(True,',
     'test_fault_in_reviews[change7]'),
    ('review: a digest of any form passes', 'workspace.py', 'load_reviews',
     "require(all(re.fullmatch('[0-9a-f]{64}', row[k]) for k in ('sha256', 'test_output_sha256')),", 'require(True,',
     'test_fault_in_reviews[change8]'),
    ('review: any verdict passes', 'workspace.py', 'load_reviews',
     "row['verdict'] in ('accept', 'reject') and ", '',
     'test_fault_in_reviews[change2]'),
    ('review: a day that the calendar does not have passes', 'workspace.py', 'is_date',
     'date.fromisoformat(words)', 'pass',
     'test_fault_in_reviews[change4]'),
    ('review: a program reviews a package', 'workspace.py', 'load_reviews',
     "row['kind'] != 'package' or row['reviewer_family'] == 'person',", 'True,',
     'test_fault_in_reviews[change5]'),
    ('review: a review counts for any digest', 'workspace.py', 'review_state',
     "r['sha256'] == digest", 'True',
     'test_digest_of_a_record_follows_everything_that_gives_its_meaning[authority]'),
    ('review: the first review wins', 'workspace.py', 'review_state',
     "'rejected' if same[-1]", "'rejected' if same[0]",
     'test_state_of_a_record_comes_from_its_reviews'),
    ('review: a rejection is ignored', 'workspace.py', 'review_state',
     "if same[-1]['verdict'] == 'reject' else", 'if False else',
     'test_state_of_a_record_comes_from_its_reviews'),
    ('review: the family of the author may review', 'workspace.py', 'review_state',
     "r['reviewer_family'] != r['author_family']", 'True',
     'test_state_of_a_record_comes_from_its_reviews'),
    ('review: a family in other letters is another family', 'workspace.py', 'load_reviews',
     'row[key] = row[key].strip().casefold()', 'row[key] = row[key]',
     'test_accept_by_the_family_of_the_author_changes_no_state'),
    # Overlap rules and questions
    ('rule: a circle passes', 'workspace.py', 'load_rules',
     'if reaches(name, name)', 'if False',
     'test_circle_of_rules_is_a_fault'),
    ('rule: the file is read a second time', 'workspace.py', 'load_rules',
     "parse_toml(data, 'relations.toml')", "parse_toml((ws.path / 'relations.toml').read_bytes(), 'relations.toml')",
     'test_optional_files_are_read_one_time'),
    ('build.json: a file that is absent has a digest', 'workspace.py', 'Workspace.read_optional',
     "'absent' if data is None else sha256_bytes(data)", "sha256_bytes(data or b'')",
     'test_optional_files_are_read_one_time'),
    ('workspace: a name in other letters is not seen', 'workspace.py', 'known_files',
     'if f.suffix.lower() in (\'.toml\', \'.csv\') and not', 'if f.suffix in (\'.toml\', \'.csv\') and not',
     'test_name_that_is_not_the_file_that_the_program_reads_is_a_fault[other case]'),
    ('workspace: a record file in other letters is not seen', 'workspace.py', 'known_files',
     "if f.suffix.lower() in ('.toml', '.csv') and f.suffix != '.toml'", "if f.suffix == '.csv'",
     'test_unknown_file_is_a_fault[other.TOML]'),
    ('workspace: a link to nothing is not seen', 'workspace.py', 'known_files',
     ' and f.is_file())', ')',
     'test_name_that_is_not_the_file_that_the_program_reads_is_a_fault[broken link]'),
    ('rule: two rules may have one id', 'workspace.py', 'load_rules',
     'require(rule_id(rule) not in map(rule_id, ws.rules),', 'require(True,',
     'test_two_rules_with_one_id_are_a_fault'),
    ('rule: the population of the whole is not in the id', 'workspace.py', 'rule_id',
     "(rule['whole'], rule.get('whole_population'))", "(rule['whole'], None)",
     'test_two_rules_that_differ_in_a_population_have_two_ids'),
    ('record: a question with none needs only the records that fit', 'choose.py', 'examine',
     "'none' not in q['expect'] and ", '',
     'test_question_with_none_shows_every_record_also_if_a_row_decides'),
    ('record: a refused question needs only the records that it names', 'choose.py', 'examine',
     "fits or {record['id'] for record in records}", 'fits',
     'test_refused_question_shows_the_reason_of_every_record_of_the_property'),
    ('rule: a rule that matches nothing passes', 'choose.py', 'examine',
     ") & rule_keys(ws, rule, rule['whole']):", ") & rule_keys(ws, rule, rule['whole']) and False:",
     'test_fault_in_relations_toml[Nroth]'),
    ('rule: the population of a rule is not used to find its rows', 'choose.py', 'rule_keys',
     "named_rows(rule, name, rows[rows['group'] == ''].dropna(subset=rule['on']))",
     "rows[rows['group'] == ''].dropna(subset=rule['on'])",
     'test_population_of_the_whole_that_has_no_row_is_a_fault'),
    ('question: the id may differ from the file name', 'workspace.py', 'load_question',
     "require(q['id'] == file.stem,", 'require(True,',
     'test_fault_in_a_question[id = "effective-female"]'),
    ('question: any word for overlap passes', 'workspace.py', 'load_question',
     "q.get('overlap', 'mark') == 'mark'", 'True',
     'test_fault_in_a_question[marks]'),
    ('question: two needs may have one name', 'workspace.py', 'load_question',
     " and need['name'] not in (*TAKEN, *names)", '',
     'test_fault_in_a_question[name = "effective_females"]'),
    ('question: a missing facet is "any"', 'workspace.py', 'load_question',
     "check_keys(need, ['name', 'property', *applies], place, ['name', 'property', *applies])",
     "check_keys(need, ['name', 'property', *applies], place, ['name', 'property'])\n"
     "        need.update({f: 'any' for f in applies if f not in need})",
     'test_missing_facet_is_a_fault_in_a_record_and_in_a_need[adjustment]'),
    ('question: a value outside the closed list passes', 'workspace.py', 'load_question',
     "and all(v in m[facet] or (v == '?' and facet not in ('unit', 'species')) for v in wanted),", ',',
     'test_fault_in_a_question[femal]'),
    ('question: a need may have two units', 'workspace.py', 'load_question',
     "require(len(need['unit']) == 1,", 'require(True,',
     'test_fault_in_a_question[unit = ["fish", "kg"]]'),
    ('question: the copy in the package is read a second time', 'workspace.py', 'load_question',
     "text=data.decode('utf-8'))", "text=file.read_text(encoding='utf-8'))",
     'test_question_file_is_read_one_time'),
    ('question: the digest is of a second reading', 'workspace.py', 'load_question',
     'sha256=sha256_bytes(data),', 'sha256=sha256_bytes(file.read_bytes()),',
     'test_question_file_is_read_one_time'),
    ('question: two levels need no overlap = "mark"', 'workspace.py', 'load_question',
     "need['level'] != 'any' and len(need['level']) == 1 or q.get('overlap') == 'mark',", 'True,',
     'test_fault_in_a_question[level = "any"]'),
    ('question: expect may lack the nearest record', 'workspace.py', 'check_expect',
     "len({'refuse', 'no_near_miss', 'none'} & expect.keys()) == 1",
     "len({'refuse', 'no_near_miss', 'none'} & expect.keys()) <= 1",
     'test_fault_in_a_question[no_near_miss]'),
    ('question: expect may have none and use', 'workspace.py', 'check_expect',
     "require('none' not in expect or not expect['use'],", 'require(True,',
     'test_fault_in_a_question[hatchery-spawners.toml-use]'),
    ('question: refuse may name no record', 'workspace.py', 'check_expect',
     " and expect.get('refuse', True),", ',',
     'test_fault_in_a_question[refuse = []]'),
    ('question: a refusal may name no facet', 'workspace.py', 'check_expect',
     "isinstance(item['facets'], list) and item['facets'] and set(item['facets'])",
     "isinstance(item['facets'], list) and set(item['facets'])",
     'test_fault_in_a_question[facets = []]'),
    ('question: a refusal may name a facet that the list does not have', 'workspace.py', 'check_expect',
     " and set(item['facets']) <= {*FACETS, 'species'}", '',
     'test_fault_in_a_question[levle]'),
    ('question: a refusal may name a need that the question does not have', 'workspace.py', 'check_expect',
     "require(item.get('need', names[0]) in names,", 'require(True,',
     'test_fault_in_a_question[need = ]'),
    ('question: a refusal may name a record of another property', 'choose.py', 'examine',
     'if refuse_need(ws, q, item) is None:', 'if False:',
     'test_fault_in_a_question[catch-book/total]'),
    # Expectations and exit codes
    ('expect: a build passes if none was expected', 'choose.py', 'check_expectations',
     "require('none' not in expect,", 'require(True,',
     'test_build_stops_if_an_expectation_fails[not none]'),
    ('expect: a record in use may give no row', 'choose.py', 'check_expectations',
     "d['record'] == name and d.get('used')", "d['record'] == name",
     'test_build_stops_if_an_expectation_fails[use gives no row]'),
    ('expect: the facets of a refusal are not compared', 'choose.py', 'check_expectations',
     "found['conflicts'] == sorted(item['facets']),", 'True,',
     'test_build_stops_if_an_expectation_fails[other facet]'),
    ('expect: a refusal may name a facet too many', 'choose.py', 'check_expectations',
     "found['conflicts'] == sorted(item['facets']),", "set(found['conflicts']) <= set(item['facets']),",
     'test_build_stops_if_an_expectation_fails[one facet too many]'),
    ('exit: a refusal ends with 0', '__main__.py', 'refusal',
     "return 0 if 'none' in result['question']['expect'] else 2", 'return 0',
     'test_refusal_names_the_need_and_every_reason_and_installs_nothing'),
    ('exit: an expected refusal ends with 2', '__main__.py', 'refusal',
     "return 0 if 'none' in result['question']['expect'] else 2", 'return 2',
     'test_expected_refusal_ends_with_exit_code_0'),
    ('exit: a refusal gives no reasons', '__main__.py', 'refusal',
     'for line in choose.verdict_lines(result):', 'for line in []:',
     'test_refusal_names_the_need_and_every_reason_and_installs_nothing'),
    ('exit: a refusal installs a folder', '__main__.py', 'run',
     "if result['refused']:\n"
     '        return refusal(result)',
     "if result['refused']:\n"
     "        package.build.__globals__['Path'](args.new_package).mkdir()\n"
     '        return refusal(result)',
     'test_refusal_names_the_need_and_every_reason_and_installs_nothing'),
    ('exit: a fault ends with 0', '__main__.py', 'complain',
     'return 1', 'return 0',
     'test_changed_document_is_a_fault'),
    ('exit: a wrong command line ends with 2', '__main__.py', 'Parser.error',
     "raise Fault(f'{message}. The commands are in the head of question_package/__main__.py')",
     'super().error(message)',
     'test_wrong_command_line_is_a_fault_and_not_a_refusal'),
    ('exit: a workspace without a record passes', 'workspace.py', 'load',
     "ws.faults.append('the workspace has no record')", 'pass',
     'test_workspace_without_a_record_or_a_question_is_a_fault'),
    ('exit: a workspace without a question passes', 'workspace.py', 'load',
     "ws.faults.append('the workspace has no question')", 'pass',
     'test_workspace_without_a_record_or_a_question_is_a_fault'),
    ('exit: an unknown file passes', 'workspace.py', 'known_files',
     "require(not faults, '\\n'.join(faults))", 'pass',
     'test_unknown_file_is_a_fault[notes.csv]'),
    ('exit: only the first fault is listed', 'workspace.py', 'Workspace.attempt',
     "self.faults += [line for line in str(error).split('\\n') if line not in self.faults]",
     "self.faults = self.faults or str(error).split('\\n')",
     'test_check_lists_all_faults'),
    # Kind rules for terms
    ('term: a deprecated term passes', 'terms.py', 'check_terms',
     "elif v.ask(f'{t} <{OWL}deprecated> true'):", 'elif False:',
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[deprecated]'),
    ('term: a scheme passes', 'terms.py', 'check_terms',
     "elif v.ask(f'{t} <{RDF_TYPE}> <{SKOS}ConceptScheme>') or (", 'elif False or (',
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[MeasurementContextScheme]'),
    ('term: a top concept passes', 'terms.py', 'check_terms',
     "kind != 'statistic' and v.ask(", 'False and v.ask(',
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[YearBasis-top concept]'),
    ('term: an address of a wrong form passes', 'terms.py', 'check_terms',
     'if not re.fullmatch(FORM_ONLY[kind], term):', 'if False:',
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[sockeye salmon]'),
    ('term kind: characteristic under Characteristic', 'terms.py', '',
     "f'<{{t}}> {UNDER} <{SMN}Characteristic> . '\n", "f'<{{t}}> ?p ?o . '\n",
     'test_cell_of_a_measure_has_the_right_kind[CatchAbundance]'),
    ('term kind: characteristic not a life stage', 'terms.py', '',
     "f'FILTER NOT EXISTS {{{{ <{{t}}> {UNDER} <{SMN}SalmonLifeStage> }}}}'", "''",
     'test_cell_of_a_measure_has_the_right_kind[alevin]'),
    ('term kind: length type under FishLength', 'terms.py', '',
     "f'<{{t}}> {UNDER} <{SMN}FishLength> . <{{t}}> {UNDER} <{SMN}Characteristic>'",
     "f'<{{t}}> {UNDER} <{SMN}Characteristic>'",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[length_type-]'),
    ('term kind: measure under ObservedRateOrAbundance', 'terms.py', '',
     "f'<{{t}}> {UNDER} <{SMN}ObservedRateOrAbundance>'", "'<{t}> ?p ?o'",
     'test_cell_of_a_measure_has_the_right_kind[term-https://w3id.org/smn/Abundance]'),
    ('term kind: entity under Entity', 'terms.py', '',
     "f'<{{t}}> <{RDFS}subClassOf>* <{SMN}Entity>'", "'<{t}> ?p ?o'",
     'test_cell_of_a_measure_has_the_right_kind[entity-]'),
    ('term kind: stage in the context scheme', 'terms.py', '',
     "f'<{{t}}> <{SKOS}inScheme> <{SMN}MeasurementContextScheme> . '\n", "f'<{{t}}> ?p ?o . '\n",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[smn/HatcheryOrigin]'),
    ('term kind: stage not a data type', 'terms.py', '',
     "f'FILTER NOT EXISTS {{{{ <{{t}}> <{SKOS}broader>* <{GCDFO}AbundanceDataType> }}}}'", "''",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[AbsoluteAbundance]'),
    ('term kind: scale is a data type', 'terms.py', '',
     "f'<{{t}}> <{SKOS}broader> <{GCDFO}AbundanceDataType>'", "'<{t}> ?p ?o'",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[scale-]'),
    ('term kind: origin in its scheme', 'terms.py', '',
     "f'<{{t}}> <{SKOS}inScheme> <{SMN}SalmonOriginScheme>'", "'<{t}> ?p ?o'",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[ReturnYearBasis]'),
    ('term kind: year basis in its scheme', 'terms.py', '',
     "f'<{{t}}> <{SKOS}inScheme> <{SMN}YearBasisScheme>'", "'<{t}> ?p ?o'",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[smn/NaturalOrigin]'),
    ('term kind: statistic is a modifier', 'terms.py', '',
     "f'<{{t}}> <{RDF_TYPE}> <{IADOPT}StatisticalModifier>'", "'<{t}> ?p ?o'",
     'test_term_that_is_missing_old_or_of_the_wrong_kind_stops_every_command[statistic-]'),
    # Step 1 and 2: judge, and the groups of rows
    ('judge: "not stated" is accepted in silence', 'choose.py', 'conflict',
     "if wanted == 'any' or value in wanted:", "if wanted == 'any' or value in wanted or value == '?':",
     'test_not_stated_and_other_words_are_accepted_only_if_the_question_says_so'),
    ('judge: other words of the source are accepted in silence', 'choose.py', 'conflict',
     "if wanted == 'any' or value in wanted:", "if wanted == 'any' or value in wanted or value.startswith('!'):",
     'test_not_stated_and_other_words_are_accepted_only_if_the_question_says_so'),
    ('judge: return, survey and spawning year are one basis', 'choose.py', 'conflict',
     "if wanted == 'any' or value in wanted:",
     "if wanted == 'any' or value in wanted or value == 'survey' and 'return' in wanted:",
     'test_year_bases_have_no_hidden_equivalence'),
    ('judge: only the first conflict is named', 'choose.py', 'judge',
     'if reason:', 'if reason and not reasons:',
     'test_each_reason_for_a_refusal_is_true_and_complete'),
    ('judge: a unit with a listed factor is refused', 'choose.py', 'judge',
     "if facet == 'unit' and factor(ws.meanings, value, need['unit'][0]):", 'if False:',
     'test_units_are_converted_with_exact_decimals'),
    ('judge: a need for what is not stated gives a reason with a blank', 'choose.py', 'conflict',
     " or 'a source that does not state it'", '',
     'test_need_that_accepts_only_what_is_not_stated_gives_a_reason_that_reads_well'),
    ('group: a row without a year has a missing value', 'workspace.py', 'parse_rows',
     "'group'] = 'no year'", "'group'] = 'value missing'",
     'test_each_row_is_in_exactly_one_group'),
    ('group: "left out by the record" is the last group', 'workspace.py', 'parse_rows',
     "rows.loc[left, 'group'] = 'left out by the record'",
     "rows.loc[left & (rows['group'] == '').to_numpy(), 'group'] = 'left out by the record'",
     'test_each_row_is_in_exactly_one_group'),
    ('group: an unknown species is used', 'choose.py', 'rows_of',
     "~d['species'].isin(wanted)", "~d['species'].isin([*wanted, '?'])",
     'test_each_row_is_in_exactly_one_group'),
    ('group: a facet that varies by row is not judged', 'choose.py', 'rows_of',
     "(d['group'] == '') & ~d[f'm_{facet}'].isin(need[facet])",
     "(d['group'] == '') & False & ~d[f'm_{facet}'].isin(need[facet])",
     'test_each_row_is_in_exactly_one_group'),
    ('group: the last facet in conflict is named', 'choose.py', 'rows_of',
     'for facet in FACETS:', 'for facet in reversed(FACETS):',
     'test_left_out_csv_gives_the_same_counts_with_names_and_years'),
    ('group: contradicted rows are used', 'choose.py', 'select_need',
     "d.loc[d['why'] != '', 'group'] = 'contradicted'", 'pass',
     'test_contradicted_rows_name_the_other_side'),
    ('group: a row that is out for another cause is called contradicted', 'choose.py', 'select_need',
     "d.loc[d['group'] != '', 'why'] = ''", 'pass',
     'test_row_of_a_contradicted_series_that_is_out_for_another_cause_keeps_that_cause'),
    # Step 3: the number test
    ('number: values up to 20 are compared', 'choose.py', 'number_test',
     "(data['x'] > 20)", "(data['x'] > 0)",
     'test_limits_of_the_number_test[small]'),
    ('number: keys that occur two times are compared', 'choose.py', 'number_test',
     " & ~data.duplicated([*SERIES, 'year'], keep=False)", '',
     'test_limits_of_the_number_test[repeated]'),
    ('number: two species are compared', 'choose.py', 'number_test',
     'on a.sp = c.sp and a.y = c.y', 'on a.y = c.y',
     'test_other_and_unknown_species_are_never_compared'),
    ('number: unknown species are compared', 'choose.py', 'number_test',
     " & ~rows['species'].isin(['?', 'other'])", '',
     'test_other_and_unknown_species_are_never_compared'),
    ('number: 0.7% is the same', 'choose.py', 'number_test',
     '<= {TOLERANCE} * greatest', '<= {TOLERANCE * 1.4} * greatest',
     'test_limits_of_the_number_test[not-near]'),
    ('number: 0.25% is the limit', 'choose.py', 'number_test',
     '<= {TOLERANCE} * greatest', '<= {TOLERANCE / 2} * greatest',
     'test_limits_of_the_number_test[near-12]'),
    ('number: four different values are enough', 'choose.py', 'number_test',
     'p.different >= 5', 'p.different >= 4',
     'test_limits_of_the_number_test[four-values]'),
    ('number: round numbers count', 'choose.py', 'number_test',
     'x % 50 <> 0', 'x % 100000 <> 0',
     'test_limits_of_the_number_test[round]'),
    ('number: two numbers that are not round are enough', 'choose.py', 'number_test',
     'p.odd >= 3', 'p.odd >= 2',
     'test_limits_of_the_number_test[two-odd]'),
    ('number: the different values are counted on one side only', 'choose.py', 'number_test',
     'greatest(count(distinct x), count(distinct xc)) as different', 'count(distinct x) as different',
     'test_names_of_the_sources_do_not_change_the_number_test[flat]'),
    ('number: the numbers that are not round are counted on one side only', 'choose.py', 'number_test',
     'greatest(count(*) filter (where x % 50 <> 0), count(*) filter (where xc % 50 <> 0)) as odd',
     'count(*) filter (where x % 50 <> 0) as odd',
     'test_names_of_the_sources_do_not_change_the_number_test'),
    ('number: a third of the shared years is enough', 'choose.py', 'number_test',
     "pairs['same'] * 2 >= pairs['shared']", "pairs['same'] * 3 >= pairs['shared']",
     'test_limits_of_the_number_test[under-half]'),
    ('number: the copy is named on one side only', 'choose.py', 'number_test',
     'for one, other in ((sa, sb), (sb, sa)):', 'for one, other in ((sa, sb),):',
     'test_all_twins_are_named'),
    ('number: only the first twin is named', 'choose.py', 'select_need',
     "'; '.join(sorted(twins['names'].get(k, []))) or NO_COPY",
     "'; '.join(sorted(twins['names'].get(k, []))[:1]) or NO_COPY",
     'test_all_twins_are_named'),
    ('number: every series is testable', 'choose.py', 'testable',
     '(different >= 5) & (odd >= 3)', '(different >= 1) & (odd >= 0)',
     'test_populations_csv_tells_a_copy_from_no_copy_and_from_not_testable'),
    ('number: nine same years are a strong copy', 'choose.py', 'number_test',
     "(pairs['same'] >= 10)", "(pairs['same'] >= 9)",
     'test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning[nine years]'),
    ('number: 80% of the shared years are a strong copy', 'choose.py', 'number_test',
     "pairs['same'] * 10 >= pairs['shared'] * 9", "pairs['same'] * 10 >= pairs['shared'] * 8",
     'test_only_a_strong_copy_is_a_contradiction[10-2]'),
    ('contradiction: a partial copy is one', 'choose.py', 'number_test',
     "db.register('strong', pairs.loc[pairs['strong'], ['sa', 'sb']])", "db.register('strong', pairs[['sa', 'sb']])",
     'test_only_a_strong_copy_is_a_contradiction[10-2]'),
    ('contradiction: stage is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'stage', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[property]'),
    ('contradiction: property is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'property', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[property]'),
    ('contradiction: unit is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'unit', ", ''),
     'test_same_numbers_in_another_unit_leave_both_sides_out'),
    ('contradiction: sex is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'sex', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[sex]'),
    ('contradiction: adjustment is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'adjustment', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[two-facets]'),
    ('contradiction: origin is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'origin', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[origin]'),
    ('contradiction: maturity is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'maturity', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[only-jacks]'),
    ('contradiction: fishery is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'fishery', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[fishery]'),
    ('contradiction: statistic is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace("'statistic', ", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[statistic]'),
    ('contradiction: year basis is not compared', 'choose.py', '',
     DIFFER, DIFFER.replace(", 'year_basis'", ''),
     'test_same_numbers_with_another_meaning_leave_both_sides_out[recruit-year]'),
    ('contradiction: "not stated" contradicts', 'choose.py', 'differing',
     " or '?' in (x, y)", '',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[not-stated]'),
    ('contradiction: other words contradict', 'choose.py', 'differing',
     " or x.startswith('!') or y.startswith('!')", '',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[other-words]'),
    ('contradiction: spawner, run and returning adult contradict', 'choose.py', 'differing',
     "if facet == 'stage' and river:", 'if False:',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[returning]'),
    ('contradiction: the years of fish in the river contradict', 'choose.py', 'differing',
     "(river or a['stage'] == b['stage'] != 'recruit'):", 'False:',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[return-year]'),
    ('contradiction: return and calendar year are one year for recruits', 'choose.py', 'differing',
     "a['stage'] == b['stage'] != 'recruit'", "a['stage'] == b['stage']",
     'test_same_numbers_with_another_meaning_leave_both_sides_out[at-sea]'),
    ('contradiction: the brood year is the year of the smolts', 'choose.py', 'differing',
     "'brood' not in (x, y) and ", '',
     'test_same_numbers_with_another_meaning_leave_both_sides_out[smolt-brood]'),
    ('contradiction: catch year and calendar year of a catch contradict', 'choose.py', 'differing',
     "(river or a['stage'] == b['stage'] != 'recruit')", 'river',
     'test_catch_year_and_calendar_year_of_a_catch_are_the_same_year'),
    ('contradiction: the years of smolts contradict', 'choose.py', 'differing',
     "a['stage'] == b['stage'] != 'recruit'", "a['stage'] == b['stage'] == 'catch'",
     'test_differences_that_are_no_contradiction_only_mark_the_rows[smolt-year]'),
    ('contradiction: one year with another meaning is enough', 'choose.py', 'contradictions',
     'years_apart >= 10', 'years_apart >= 1',
     'test_contradiction_needs_ten_years_in_which_the_meanings_differ[9-False]'),
    ('contradiction: ten years with another meaning are not enough', 'choose.py', 'contradictions',
     'years_apart >= 10', 'years_apart > 10',
     'test_contradiction_needs_ten_years_in_which_the_meanings_differ[10-True]'),
    ('contradiction: other rows of the same record explain nothing', 'choose.py', 'contradictions',
     'near is record or ', '',
     'test_contradiction_is_explained_by_other_rows_of_the_same_record[TF]'),
    ('contradiction: a meaning that differs in some years is the same meaning', 'choose.py', 'contradictions',
     '[f for f in DIFFER if f in facets]', '[f for f in DIFFER if f in facets and years_apart >= 10]',
     'test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning[some years]'),
    ('contradiction: one series is named two times', 'choose.py', 'select_need',
     "sorted(set(twins['contradicted'].get(k, [])))", "sorted(twins['contradicted'].get(k, []))",
     'test_reason_names_the_other_series_one_time'),
    ('contradiction: all against adults contradicts', 'choose.py', 'differing',
     "if facet == 'maturity' and {x, y} == {'all', 'adults'}:", 'if False:',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[jacks]'),
    ('contradiction: effective against all females contradicts', 'choose.py', 'differing',
     "if facet == 'adjustment' and {x, y} == {'none', 'effective'} and a.get('sex') == b.get('sex'):", 'if False:',
     'test_differences_that_are_no_contradiction_only_mark_the_rows[egg-loss]'),
    ('contradiction: effective females are no contradiction to all spawners', 'choose.py', 'differing',
     " and a.get('sex') == b.get('sex')", '',
     'test_same_numbers_with_another_meaning_leave_both_sides_out[two-facets]'),
    ('contradiction: another column with the same meaning does not explain', 'choose.py', 'contradictions',
     ' and not explained(sa, sb) and not explained(sb, sa)', '',
     'test_contradiction_is_explained_by_another_column_with_the_same_meaning'),
    ('explained: by a column that does not state the facet', 'choose.py', 'contradictions',
     ' and not silent[y] & set(differ[one, other])', '',
     'test_column_that_does_not_state_the_facet_explains_no_contradiction'),
    ('explained: by the same cells under another year', 'choose.py', 'contradictions',
     'apart_from_year(near) != apart_from_year(record)', "near['id'] != record['id']",
     'test_same_cells_under_another_year_explain_no_contradiction'),
    ('explained: only by another column, not by other rows of the column', 'choose.py', 'contradictions',
     'apart_from_year(near) != apart_from_year(record)', "near['column'] != record['column']",
     'test_contradiction_is_explained_by_other_rows_of_the_same_column'),
    ('explained: by a series with another meaning', 'choose.py', 'contradictions',
     'x == one and not facets and', 'x == one and',
     'test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning[third meaning]'),
    ('explained: by a series of another population', 'choose.py', 'contradictions',
     "series.loc[y, 'population'] == population", 'True',
     'test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning[other population]'),
    ('explained: by a series of a third source', 'choose.py', 'contradictions',
     "near['source'] == record['source']", 'True',
     'test_planted_wrong_label_is_found'),
    ('explained: by a copy of any series', 'choose.py', 'contradictions',
     'if (x == one and not facets', 'if (not facets',
     'test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning[other numbers]'),
    ('contradiction: only one side is left out', 'choose.py', 'contradictions',
     'strong += [(sa, sb), (sb, sa)]', 'strong += [(sa, sb)]',
     'test_contradicted_rows_name_the_other_side'),
    # Step 4: overlap
    ('contradiction: a refusal names the other side of rows that the question does not use', 'choose.py', 'select_need',
     "out = mine[mine['group'] == 'contradicted']", 'out = mine',
     'test_refusal_names_only_the_other_side_of_the_rows_of_the_question'),
    ('contradiction: a refusal does not name the other side', 'choose.py', 'verdict_lines',
     "if d.get('against')", 'if False',
     'test_refusal_names_the_other_side_of_a_contradiction'),
    ('contradiction: the package does not say that years with few fish are not counted', 'package.py', '',
     "'Only years in which both numbers are above 20 are counted.'", "''",
     'test_years_with_few_fish_are_not_counted_and_the_package_says_so'),
    ('overlap: a whole that is smaller than its part is used', 'choose.py', 'apply_overlap',
     'too_small |= {*rows, *whole}', 'pass',
     'test_parts_are_added_before_they_are_compared_with_the_whole'),
    ('overlap: no tolerance for a whole that is smaller', 'choose.py', 'apply_overlap',
     '1 + TOLERANCE', '1',
     'test_whole_that_is_smaller_than_its_part_is_not_used[default]'),
    ('overlap: each part is compared alone with the whole', 'choose.py', 'apply_overlap',
     "d.loc[sorted(rows), 'value'].sum() >", "d.loc[sorted(rows), 'value'].max() >",
     'test_parts_are_added_before_they_are_compared_with_the_whole'),
    ('overlap: the parts are added inside each rule only', 'choose.py', 'apply_overlap',
     'added.setdefault((name, *wholes[key]), set()).update(rows)',
     'added[(name, *wholes[key])] = set(rows)',
     'test_parts_with_two_names_are_added_over_their_two_rules'),
    ('overlap: a part under two rules is added two times', 'choose.py', 'apply_overlap',
     'set()).update(rows)', '[]).extend(rows)',
     'test_parts_with_two_names_are_added_over_their_two_rules[mark]'),
    ('overlap: a rule without a row of the part gives a mark', 'choose.py', 'apply_overlap',
     'if not len(whole) or not len(part):', 'if False:',
     'test_rule_without_a_row_of_the_part_gives_no_mark'),
    ('overlap: a row that meets one part says nothing about the other parts', 'choose.py', 'apply_overlap',
     "by_key(whole, rule['on']), set()", "by_key(whole, rule['on']), set() if name == rule['part'][0] else met",
     'test_each_part_of_a_rule_says_what_nobody_could_compare[False]'),
    ('overlap: the sum of a partly rule is compared', 'choose.py', 'apply_overlap',
     "if not rule.get('partly'):", 'if True:',
     'test_parts_with_two_names_are_added_over_their_two_rules[partly]'),
    ('overlap: a blank key of the whole is not said', 'choose.py', 'apply_overlap',
     'pd.concat([whole, part])', 'part',
     'test_row_with_a_blank_key_says_so_on_both_sides_of_a_rule[whole]'),
    ('overlap: a blank key of the part is not said', 'choose.py', 'apply_overlap',
     'pd.concat([whole, part])', 'whole',
     'test_row_with_a_blank_key_says_so_on_both_sides_of_a_rule[part]'),
    ('overlap: a species that a row does not state is no gap', 'choose.py', 'apply_overlap',
     'both[column].isna() | (silent & ~silent.all())', 'both[column].isna()',
     'test_row_with_a_blank_key_says_so_on_both_sides_of_a_rule[species]'),
    ('overlap: a species that no row states is a gap', 'choose.py', 'apply_overlap',
     '(silent & ~silent.all())', 'silent',
     'test_species_that_no_row_states_is_no_gap_of_a_rule'),
    ('overlap: a row that has its partner is also not known', 'choose.py', 'apply_overlap',
     'if i not in met:', 'if True:',
     'test_species_that_only_one_wide_row_does_not_state_still_matches'),
    ('overlap: partly drops the part', 'choose.py', 'apply_overlap',
     "if rule.get('partly') or question.get('overlap') == 'mark':", "if question.get('overlap') == 'mark':",
     'test_partly_keeps_both_sides_and_marks_both'),
    ('overlap: mark drops the part', 'choose.py', 'apply_overlap',
     "if rule.get('partly') or question.get('overlap') == 'mark':", "if rule.get('partly'):",
     'test_mark_keeps_the_parts_and_names_every_whole'),
    ('overlap: the whole is not marked', 'choose.py', 'apply_overlap',
     "d.at[i, 'also_counted_in'].append(name)", 'pass',
     'test_partly_keeps_both_sides_and_marks_both'),
    ('overlap: the population of a rule is ignored', 'choose.py', 'named_rows',
     "return rows[rows['population'] == population] if population else rows", 'return rows',
     'test_rule_names_exact_records_and_a_rule_can_name_one_population'),
    ('overlap: the population of the whole is ignored', 'choose.py', 'named_rows',
     "rule.get('whole_population' if name == rule['whole'] else 'population')",
     "None if name == rule['whole'] else rule.get('population')",
     'test_rule_can_name_the_population_of_the_whole'),
    ('overlap: a blank key matches a blank key', 'choose.py', 'by_key',
     'if not any(blank(k) for k in key):', 'if True:',
     'test_blank_key_never_matches'),
    ('second reading: a blank key matches a blank key in the joined table', 'package.py', 'check_units',
     ' if all(a[n] for n in names) for b', ' for b',
     'test_blank_key_gives_no_partner_in_a_join'),
    ('overlap: rows are removed while the rules are read', 'choose.py', 'apply_overlap',
     'inside.append((rows, wholes[key]))',
     'inside.append((rows, wholes[key]))\n                '
     'selected = selected.drop(index=[i for i in rows if i in selected.index])',
     'test_order_of_the_rules_has_no_effect'),
    ('overlap: the other parts of a whole that goes out go out also', 'choose.py', 'apply_overlap',
     'if not too_small & {*whole} ', '',
     'test_other_parts_stay_if_one_part_is_larger_than_the_whole'),
    # Step 5: join
    ('join: without the authority', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     'test_join_needs_the_same_authority_population_species_and_year'),
    ('join: without the population', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['authority', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     'test_join_needs_the_same_authority_population_species_and_year'),
    ('join: without the species', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['authority', 'population', 'year', *(['source'] if join['same_source'] else [])]",
     'test_join_needs_the_same_authority_population_species_and_year'),
    ('join: without the year', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['authority', 'population', 'species', *(['source'] if join['same_source'] else [])]",
     'test_join_needs_the_same_authority_population_species_and_year'),
    ('join: always over all sources', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['authority', 'population', 'species', 'year']",
     'test_join_stays_inside_one_source_if_the_question_does_not_open_it[join0]'),
    ('join: never over all sources', 'choose.py', 'join_rows',
     "keys = ['authority', 'population', 'species', 'year', *(['source'] if join['same_source'] else [])]",
     "keys = ['authority', 'population', 'species', 'year', 'source']",
     'test_join_stays_inside_one_source_if_the_question_does_not_open_it[join2]'),
    ('join: a left row may have two right rows', 'choose.py', 'join_rows',
     "len({right.at[j, 'source'] for j in found}) == len(found),", 'True,',
     'test_join_with_a_repeat_on_one_side_stops[right]'),
    ('join: a right row may have two left rows', 'choose.py', 'join_rows',
     'all(n == 1 for n in taken.values())', 'True',
     'test_join_with_a_repeat_on_one_side_stops[left]'),
    ('join: any two year bases are the same year', 'choose.py', 'join_rows',
     "bases[0] == bases[1] or set(bases) == {'spawning', 'brood'},", 'True,',
     'test_join_of_two_different_kinds_of_year_is_a_fault'),
    ('join: spawning and brood year only with the spawners on the left', 'choose.py', 'join_rows',
     "set(bases) == {'spawning', 'brood'}", "bases == ('spawning', 'brood')",
     'test_join_takes_the_recruits_on_the_left_or_on_the_right'),
    ('join: two different parts or regions make a pair', 'choose.py', 'join_rows',
     'require(blank(both[0]) or blank(both[1]) or both[0] == both[1],', 'require(True,',
     'test_join_does_not_pair_two_different_parts_or_regions'),
    ('join: two different regions make a pair', 'choose.py', 'join_rows',
     "for name in ('part', 'region'):", "for name in ('part',):",
     'test_join_does_not_pair_two_different_parts_or_regions[region]'),
    ('join: a side without a part makes no pair', 'choose.py', 'join_rows',
     'require(blank(both[0]) or blank(both[1]) or both[0] == both[1],', 'require(both[0] == both[1],',
     'test_join_does_not_pair_two_different_parts_or_regions'),
    ('join: a row without a partner is not listed', 'package.py', 'left_out',
     'used[~used.index.isin(paired)].groupby', 'used[used.index.isin([])].groupby',
     'test_join_needs_the_same_authority_population_species_and_year'),
    ('join: a need may have the name of a column of the joined table', 'workspace.py', 'load_question',
     'require(not beside,', 'require(True,',
     'test_need_with_the_name_of_a_column_of_the_joined_table_is_a_fault'),
    ('join: the joined table does not say that a number is a part', 'package.py', 'units_table',
     "if facets['part'].notna().any():", 'if False:',
     'test_joined_table_says_that_a_number_is_only_a_part'),
    ('join: a column for parts also if no number is a part', 'package.py', 'units_table',
     "if facets['part'].notna().any():", 'if True:',
     'test_joined_table_says_that_a_number_is_only_a_part'),
    ('join: the joined table has a bare ? for the species', 'package.py', 'units_table',
     "shown(a['species'])", "a['species']",
     'test_species_that_the_source_does_not_state_has_the_same_words_in_every_file'),
    ('join: the joined table does not say that the species is not stated', 'package.py', 'units_table',
     "['species'] if side['species'] == '?' else []", '[]',
     'test_species_that_the_source_does_not_state_has_the_same_words_in_every_file'),
    ('join: the joined table hides what a side does not state', 'package.py', 'units_table',
     "f'{name}_not_stated': '; '.join(unknown) or 'none',", "f'{name}_not_stated': 'none',",
     'test_units_keep_what_both_sides_do_not_state_and_both_flags'),
    # Step 6: the term rule
    ('term rule: sex is no limit', 'terms.py', '',
     LIMITS, LIMITS.replace("'sex', ", ''),
     'test_value_has_no_shared_term_if_a_limit_is_missing[females]'),
    ('term rule: adjustment is no limit', 'terms.py', '',
     LIMITS, LIMITS.replace("'adjustment', ", ''),
     'test_value_has_no_shared_term_if_a_limit_is_missing[eggs]'),
    ('term rule: origin is no limit', 'terms.py', '',
     LIMITS, LIMITS.replace("'origin', ", ''),
     'test_value_has_no_shared_term_if_a_limit_is_missing[wild]'),
    ('term rule: fishery is no limit', 'terms.py', '',
     LIMITS, LIMITS.replace("'fishery', ", ''),
     'test_value_has_no_shared_term_if_a_limit_is_missing[sport]'),
    ('term rule: statistic is no limit', 'terms.py', '',
     LIMITS, LIMITS.replace(", 'statistic'", ''),
     'test_value_has_no_shared_term_if_a_limit_is_missing[peak]'),
    ('term rule: a total is a limit', 'meanings.toml', '',
     'fit = "same", all = true }', 'fit = "same" }',
     'test_value_has_a_shared_term_if_the_term_says_all_limits[plain]'),
    ('term rule: a limit of some rows reads as a limit of all rows', 'package.py', 'value_terms',
     '{" (some rows)" if len(stated) > 1 else ""}', '',
     'test_two_statistics_in_one_column_give_no_term'),
    ('term rule: the text does not say what the term says', 'package.py', 'value_terms',
     "if f in says or not m[f].get(v, {}).get('all')]", "if not (f in says or m[f].get(v, {}).get('all'))]",
     'test_text_names_the_limits_also_if_a_shared_term_is_written'),
    ('term rule: how the numbers were made is a limit', 'package.py', 'value_terms',
     " if f != 'made_by'}", '}',
     'test_text_names_the_limits_also_if_a_shared_term_is_written'),
    ('term rule: a part of a population has the term', 'package.py', 'value_terms',
     'measure and not parts and', 'measure and',
     'test_age_class_or_another_part_gives_no_term'),
    ('term rule: the text does not say that a row can be a part', 'package.py', 'value_terms',
     'if parts:', 'if False:',
     'test_age_class_or_another_part_gives_no_term'),
    ('term rule: what the term says is not compared', 'package.py', 'value_terms',
     'v == says[f] if f in says else', 'True if f in says else',
     'test_value_has_no_shared_term_if_a_limit_is_missing[jacks]'),
    ('term rule: the spawner term does not say "adults"', 'meanings.toml', '',
     'says = { maturity = "adults", scale = "absolute", unit = "fish" }',
     'says = { scale = "absolute", unit = "fish" }',
     'test_value_has_no_shared_term_if_a_limit_is_missing[jacks]'),
    ('term rule: the spawner term does not say "absolute"', 'meanings.toml', '',
     'says = { maturity = "adults", scale = "absolute", unit = "fish" }',
     'says = { maturity = "adults", unit = "fish" }',
     'test_value_has_no_shared_term_if_a_limit_is_missing[index]'),
    ('term rule: "females only" leaves nothing out', 'meanings.toml', '',
     'female = { label = "females only" }', 'female = { label = "females only", all = true }',
     'test_value_has_no_shared_term_if_a_limit_is_missing[females]'),
    ('term rule: a value that leaves nothing out is a limit', 'package.py', 'value_terms',
     "if f in says else m[f].get(v, {}).get('all')", 'if f in says else False',
     'test_value_has_a_shared_term_if_the_term_says_all_limits[plain]'),
    ('term rule: the nearest term is written', 'package.py', 'value_terms',
     "return dict(cells, column_role='attribute', column_description=text)",
     "return dict(cells, column_role='attribute', column_description=text, "
     "term_iri=measure['term'] if measure else '')",
     'test_value_has_no_shared_term_if_a_limit_is_missing[eggs]'),
    ('term rule: the role is measurement without a term', 'package.py', 'value_terms',
     "column_role='attribute'", "column_role='measurement'",
     'test_value_has_no_shared_term_if_a_limit_is_missing[eggs]'),
    ('term rule: no warning about the nearest term', 'package.py', 'value_terms',
     'does not mean the same: do not join on it.', 'is near.',
     'test_value_has_no_shared_term_if_a_limit_is_missing[eggs]'),
    ('term rule: the text names no limit', 'package.py', 'value_terms',
     'with {"; ".join(limits)}.', 'with limits.',
     'test_meaning_without_a_compound_term_names_its_limits'),
    ('term rule: the text names what is no limit', 'package.py', 'value_terms',
     " if f in says or not m[f].get(v, {}).get('all')]", ']',
     'test_meaning_without_a_compound_term_names_its_limits'),
    ('term rule: the text has the word of the list and not its label', 'package.py', 'in_words',
     "m[facet][value]['label']", 'value',
     'test_text_names_a_limit_in_the_words_of_the_list_or_of_the_source'),
    ('term rule: the text does not have the words of the record', 'package.py', 'in_words',
     'the record says "{value[1:]}"', 'the record says other words',
     'test_text_names_a_limit_in_the_words_of_the_list_or_of_the_source'),
    ('term rule: "the list has no term" for a column with two stages', 'package.py', 'value_terms',
     "x['stage'] in values['stage'] for", "[x['stage']] == values['stage'] for",
     'test_two_stages_in_one_column_do_not_say_that_the_list_lacks_a_term'),
    ('term rule: "no shared term states this meaning" where the list has no compound term', 'package.py',
     'value_terms', 'NO_TERM if listed else NO_MEASURE', 'NO_TERM',
     'test_meaning_without_a_compound_term_names_its_limits'),
    ('term rule: the links have another text than the dictionary', 'package.py', 'links',
     "add(variable, f'{DCT}description', cells['column_description'])", "add(variable, f'{DCT}description', name)",
     'test_meaning_without_a_compound_term_names_its_limits'),
    ('term rule: the reading sheet does not say what the value is', 'package.py', 'table_sheet',
     'f\'The value: {cells["column_description"]}\',', "'',",
     'test_meaning_without_a_compound_term_names_its_limits'),
    ('term rule: a meaning that varies goes into the term cells', 'package.py', 'value_terms',
     'for f, v in values.items() if len(v) == 1}', 'for f, v in values.items()}',
     'test_only_a_constant_meaning_goes_into_the_term_cells'),
    ('term rule: the year basis is no constraint', 'package.py', 'value_terms',
     "for f in ('stage', 'year_basis') if f in terms)", "for f in ('stage',) if f in terms)",
     'test_value_has_a_shared_term_if_the_term_says_all_limits[plain]'),
    ('term rule: the statistic is not written', 'package.py', 'value_terms',
     "statistical_modifier_iri=terms.get('statistic', ''))", "statistical_modifier_iri='')",
     'test_value_has_a_shared_term_if_the_term_says_all_limits[plain]'),
    ('closed list: released fish have no origin', 'meanings.toml', '',
     'releases = ["stage", "level", "origin", "statistic", "year_basis", "unit"]',
     'releases = ["stage", "level", "statistic", "year_basis", "unit"]',
     'test_closed_list_can_state_these_meanings[origin]'),
    ('closed list: the measure of one fish is a statistic', 'meanings.toml', '',
     'individual = { label = "one fish, not a statistic over several fish" }\n', '',
     'test_closed_list_can_state_these_meanings[statistic]'),
    ('closed list: a share has a scale', 'meanings.toml', '',
     'hatchery_proportion = ["stage", "level", "made_by",',
     'hatchery_proportion = ["stage", "level", "scale", "made_by",',
     'test_share_has_no_scale'),
    ('closed list: released fish are called hatchery fish', 'meanings.toml', '',
     '"number of fish that were released"', '"number of hatchery fish that were released"',
     'test_labels_of_maturity_name_jills_and_released_fish_are_not_called_hatchery_fish'),
    ('closed list: the labels of maturity do not name jills', 'meanings.toml', '',
     '"adults, jacks and jills together"', '"adults and jacks together"',
     'test_labels_of_maturity_name_jills_and_released_fish_are_not_called_hatchery_fish'),
    ('closed list: recruits are called adult', 'meanings.toml', '',
     '"number of recruits"', '"number of adult recruits"',
     'test_recruits_with_jacks_are_not_called_adult'),
    ('closed list: all recruits are of one brood year', 'meanings.toml', '',
     '"number of recruits"', '"number of recruits that one brood year produced"',
     'test_recruits_by_return_year_are_not_said_to_be_of_one_brood_year'),
    # The package: tables, licence, left_out and populations
    ('table: "not stated" is not written on the row', 'package.py', 'data_table',
     "used[[f'm_{f}' for f in facets]].eq('?')", "used[[f'm_{f}' for f in facets]].eq('')",
     'test_not_stated_is_written_on_each_row'),
    ('table: a facet that is not stated has no column', 'package.py', 'data_table',
     " or used[f'm_{facet}'].eq('?').any()", '',
     'test_columns_of_a_data_table'),
    ('table: the other words of the source are a code', 'package.py', 'shown',
     "'stated_outside_the_list' if value.startswith('!') else value", 'value',
     'test_facets_that_vary_by_row_are_columns_with_the_words_of_the_source'),
    ('table: empty columns stay', 'package.py', 'data_table',
     "for column in ('region', 'part', 'source_flag', 'source_words'):", 'for column in ():',
     'test_columns_of_a_data_table'),
    ('table: the rows are sorted by population', 'choose.py', 'select_need',
     "used=d[d['group'] == 'used'].sort_values(['record', 'source_record']) if len(d) else d)",
     "used=d[d['group'] == 'used'].sort_values(['population', 'year']) if len(d) else d)",
     'test_rows_are_sorted_by_record_and_source_record'),
    ('table: the last year of the package is its first year', 'package.py', 'write_sdp',
     'temporal_end=str(int(years.max())),', 'temporal_end=str(int(years.min())),',
     'test_dataset_table_states_what_the_package_is'),
    ('licence: a licence that the SDK does not know is written', 'package.py', 'write_sdp',
     'len(licences) == 1 and licences <= set(SDK_LICENCES)', 'len(licences) == 1',
     'test_long_citations_are_complete_and_a_missing_landing_page_is_said'),
    ('licence: never written', 'package.py', 'write_sdp',
     "licence = next(iter(licences)) if len(licences) == 1 and licences <= set(SDK_LICENCES) else ''", "licence = ''",
     'test_dataset_table_states_what_the_package_is'),
    ('licence: no note about the terms of each source', 'package.py', 'write_sdp',
     "('' if licence else OWN_TERMS + ' ')", "''",
     'test_dataset_table_states_what_the_package_is'),
    ('left_out: only the first reason of a refused record', 'package.py', 'left_out',
     '{d["reason"]}', '{d["reasons"][0]}',
     'test_left_out_csv_tells_what_a_refused_record_has'),
    ('left_out: the open columns of a closed row are not named', 'package.py', 'left_out',
     '{", ".join(hold["open_columns"]) or "none"}', 'none',
     'test_closed_rows_are_one_line_for_each_hold'),
    ('left_out: a printed species without a code is not stated', 'workspace.py', 'parse_rows',
     "[value or '!' for", "[value or '?' for",
     'test_printed_species_that_has_no_code_is_not_called_not_stated'),
    ('left_out: a bare ? for the species', 'package.py', 'left_out',
     'shown(species)', 'species',
     'test_species_that_the_source_does_not_state_has_the_same_words_in_every_file'),
    ('left_out: only the first hold of a table', 'package.py', 'left_out',
     'for hold in table.holds]', 'for hold in table.holds[:1]]',
     'test_closed_rows_are_one_line_for_each_hold'),
    ('left_out: a refused record counts rows without a number', 'package.py', 'left_out',
     "d['frame'][d['frame']['group'] == '']", "d['frame']",
     'test_left_out_csv_tells_what_a_refused_record_has'),
    ('left_out: rows without a year are not listed', 'package.py', 'left_out',
     "rest = found['rows'][found['rows']['group'] != 'used']",
     "rest = found['rows'][~found['rows']['group'].isin(['used', 'no year'])]",
     'test_left_out_csv_gives_the_same_counts_with_names_and_years'),
    ('left_out: a contradiction does not name the other side', 'package.py', 'left_out',
     'why or group,', 'group,',
     'test_contradicted_rows_name_the_other_side'),
    ('populations: "no copy found" for a series that cannot be tested', 'package.py', 'populations',
     "(NO_COPY if series & tested else 'not testable')", 'NO_COPY',
     'test_populations_csv_tells_a_copy_from_no_copy_and_from_not_testable'),
    ('populations: the parts that nobody compared are not named', 'package.py', 'populations',
     '0 < len(blind) < len(series)', 'False',
     'test_populations_csv_names_the_parts_that_nobody_compared'),
    ('populations: a bare ? for the species', 'package.py', 'populations',
     'species=shown(species)', 'species=species',
     'test_species_that_the_source_does_not_state_has_the_same_words_in_every_file'),
    ('populations: "no copy found" beside a copy', 'package.py', 'populations',
     "'; '.join(copies)", "'; '.join([*copies, NO_COPY])",
     'test_population_with_a_copy_does_not_also_say_that_no_copy_was_found'),
    ('populations: a copy of two parts is named two times', 'package.py', 'populations',
     "sorted({copy for one in series for copy in ws.twins['names'].get(one, [])})",
     "sorted([copy for one in series for copy in ws.twins['names'].get(one, [])])",
     'test_copy_is_named_one_time_also_if_its_name_has_a_semicolon'),
    ('populations: one year is "no change found"', 'package.py', 'changes_between_years',
     "if part['year'].nunique() == 1:", 'if False:',
     'test_changes_between_years'),
    ('populations: two values inside one year are a change', 'package.py', 'changes_between_years',
     " and len({frozenset(group) for _, group in stated.groupby(part['year'])}) > 1", '',
     'test_changes_between_years'),
    ('populations: a facet that is not stated is "no change found"', 'package.py', 'changes_between_years',
     'unknown.append(facet)', 'steady.append(facet)',
     'test_changes_between_years'),
    ('populations: words outside the closed list are "no change found"', 'package.py', 'changes_between_years',
     "values.str.startswith(('?', '!')).any()", "values.eq('?').any()",
     'test_words_outside_the_closed_list_are_not_called_steady'),
    ('populations: the last year is the first year', 'package.py', 'populations',
     "int(part['year'].max()),", "int(part['year'].min()),",
     'test_populations_csv'),
    ('links: a population is in the graph', 'package.py', 'links',
     "add(package, f'{DCT}hasPart', variable)",
     "add(package, f'{DCT}hasPart', variable)\n"
     "        add(variable, f'{DCT}spatial', found['used']['population'].iloc[0])",
     'test_links_hold_meanings_and_no_number_and_no_population'),
    ('links: a number is in the graph', 'package.py', 'links',
     "add(package, f'{DCT}hasPart', variable)",
     "add(package, f'{DCT}hasPart', variable)\n"
     "        add(variable, f'{DCT}extent', found['used']['printed'].iloc[0])",
     'test_links_hold_meanings_and_no_number_and_no_population'),
    ('dictionary: same_numbers_as does not say where the test could not run', 'package.py', '',
     'The words also stand where the test could not run: see', 'See',
     'test_dictionary_says_where_a_name_comes_from_and_what_no_copy_means'),
    ('dictionary: the population does not say where its name comes from', 'package.py', '',
     "population='The population, as the record names it, with double spaces made single: see keys in records.json.'",
     "population='The population.'",
     'test_dictionary_says_where_a_name_comes_from_and_what_no_copy_means'),
    ('dictionary: the region does not say where its name comes from', 'package.py', '',
     "region='The region, as the record names it, with double spaces made single: see keys in records.json.'",
     "region='The region.'",
     'test_dictionary_says_where_a_name_comes_from_and_what_no_copy_means'),
    ('dataset: the description says that no person has read the package', 'package.py', '',
     "NOT_READ = 'The first line of README.md says if a person has read this package.'",
     "NOT_READ = 'No person has read this package.'",
     'test_dataset_table_states_what_the_package_is'),
    ('build.json: does not say which columns the second reading compares', 'package.py', 'write_provenance',
     "'The second reading compares the row id, the printed value,",
     "'The second reading has the row id, the printed value,",
     'test_build_json_says_what_the_second_reading_compares'),
    ('records.json: a record that lost all its rows is not there', 'package.py', 'write_provenance',
     "kept = sorted({d['record'] for d in decisions if d['verdict'] != 'refused'}",
     "kept = sorted({d['record'] for d in decisions if d.get('used')}",
     'test_both_sides_of_a_contradiction_are_in_records_json_and_in_sources_csv'),
    ('sources.csv: a source that lost all its rows is not there', 'package.py', 'write_provenance',
     "['_']['table'] for d in decisions if d['verdict'] != 'refused'}",
     "['_']['table'] for d in decisions if d.get('used')}",
     'test_both_sides_of_a_contradiction_are_in_records_json_and_in_sources_csv'),
    # The reading sheet
    ('sheet: a reading of other data is shown', 'package.py', 'reading_sheet',
     "review = review_state(ws, 'package', qid, review_digest)[1]",
     "review = next((r for r in ws.reviews if (r['kind'], r['id']) == ('package', qid)), None)",
     'test_reading_sheet_changes_only_with_a_review_of_this_data'),
    ('reading: the digest is without the question', 'package.py', 'data_digest',
     " + [(f'{PROVENANCE}/question.toml', question['_']['sha256'])]", '',
     'test_reading_does_not_count_after_a_meaning_changed[questions]'),
    ('reading: the digest is without the records', 'package.py', 'data_digest',
     'lines += sorted({(f\'record {d["record"]}\', d[\'digest\']) for d in decisions if d.get(\'used\')})', 'pass',
     'test_reading_does_not_count_after_a_meaning_changed[records]'),
    ('reading: the digest is not the one that the docstring gives', 'package.py', 'data_digest',
     "f'{digest}  {name}\\n'", "f'{digest} {name}\\n'",
     'test_a_person_can_compute_the_digest_of_a_reading'),
    ('sheet: the reader is never named', 'package.py', 'reading_sheet',
     "review = review_state(ws, 'package', qid, review_digest)[1]", 'review = None',
     'test_reading_sheet_changes_only_with_a_review_of_this_data'),
    ('sheet: without "Do not add the rows"', 'package.py', 'table_sheet',
     "'**Do not add the rows.** Sources", "'Sources",
     'test_reading_sheet_of_the_copies'),
    ('sheet: a copy is not called dependent evidence', 'package.py', 'table_sheet',
     "Do not count them '\n                   'as independent evidence.", "'\n                   '",
     'test_reading_sheet_of_the_copies'),
    ('sheet: marks that are not there are counted', 'package.py', 'table_sheet',
     'if also:', 'if True:',
     'test_reading_sheet_does_not_count_marks_that_are_not_there'),
    ('sheet: rows of other species count as repeats', 'package.py', 'table_sheet',
     'part.duplicated(KEY, keep=False)', "entry['_']['rows'].duplicated(KEY, keep=False)",
     'test_reading_sheet_says_what_a_row_is_if_the_key_repeats'),
    ('sheet: only the first 12 overlap rules', 'package.py', 'reading_sheet',
     "*(rules or ['- none'])", "*(rules[:12] or ['- none'])",
     'test_all_overlap_rules_are_in_the_reading_sheet'),
    ('sheet: no words about the marks of the joined table', 'package.py', 'reading_sheet',
     "            MARKS,\n", '',
     'test_joined_table_says_that_it_has_no_marks'),
    ('joined table: its description does not say where the marks are', 'package.py', '',
     'with the same key. {MARKS}', 'with the same key.',
     'test_joined_table_says_that_it_has_no_marks'),
    ('sheet: a join of two sources does not say that a number repeats', 'package.py', 'reading_sheet',
     "if join['same_source'] else", 'if True else',
     'test_joined_table_says_that_it_has_no_marks[False]'),
    ('sheet: without the warnings of the records', 'package.py', 'table_sheet',
     "for warning in entry.get('warnings', [])", 'for warning in []',
     'test_reading_sheet_of_the_copies'),
    ('sheet: without the review state of a record', 'package.py', 'table_sheet',
     "f'- {record} ({reviews[record]}): ", "f'- {record}: ",
     'test_reading_sheet_of_the_copies'),
    ('sheet: the digest of the holds is in the command', 'package.py', 'reading_sheet',
     "--trusted-holds-sha256 DIGEST'", "--trusted-holds-sha256 {ws.holds_sha256}'",
     'test_reading_sheet_of_the_copies'),
    ('sheet: the command is without the vocabulary mode', 'package.py', 'reading_sheet',
     "if ws.vocabulary.mode == 'snapshot' else ''", "if False else ''",
     'test_reading_sheet_of_the_copies'),
    ('sheet: without "Local use only."', 'package.py', 'reading_sheet',
     "        'Local use only.',\n", "        '',\n",
     'test_reading_sheet_of_the_copies'),
    ('sheet: without the rows of each level', 'package.py', 'table_sheet',
     'used["m_level"].map(shown) + ", " + used["source"]', 'used["source"] + ", " + used["source"]',
     'test_reading_sheet_has_the_numbers_of_the_tables[words10-23]'),
    ('sheet: zero values are not counted', 'package.py', 'table_sheet',
     "part['value'].eq(0).sum()", "part['value'].lt(0).sum()",
     'test_reading_sheet_has_the_numbers_of_the_tables[words6-1]'),
    ('sheet: without the scale of the rows', 'package.py', 'table_sheet',
     "if 'm_scale' in used:", 'if False:',
     'test_reading_sheet_has_the_numbers_of_the_tables[words4-4]'),
    ('sheet: without the source flags', 'package.py', 'table_sheet',
     "if 'source_flag' in table:", 'if False:',
     'test_reading_sheet_has_the_numbers_of_the_tables[words5-3]'),
    ('sheet: without the number of closed rows', 'package.py', 'reading_sheet',
     "f'- {row[5]} rows: {row[4]}' for row in left", "f'- {row[4]}' for row in left",
     'test_reading_sheet_has_the_numbers_of_the_tables[words2-12]'),
    ('sheet: without the reason of a refusal', 'package.py', 'table_sheet',
     'f\'- {d["record"]}: {d["reason"]}\' for d in found', 'f\'- {d["record"]}\' for d in found',
     'test_reading_sheet_names_each_refused_source_with_its_reason[effective-females-words0]'),
    ('sheet: without the assumption of the join', 'package.py', 'reading_sheet',
     'f\'Assumption: {join["assumption"]}\',', "'Assumption: none.',",
     'test_reading_sheet_says_the_assumption_of_the_join'),
    ('sheet: without the words for one row', 'package.py', 'table_sheet',
     'f\'One row: {entry["row"]}\')', "'')",
     'test_reading_sheet_says_what_a_row_is_if_the_key_repeats'),
    ('sheet: without the number of rows of a table', 'package.py', 'table_sheet',
     "{len(used)} rows',", "many rows',",
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the number of rows of a source', 'package.py', 'table_sheet',
     '{len(part)} rows, ', '',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the number of populations of a source', 'package.py', 'table_sheet',
     '{part["population"].nunique()} populations', 'some populations',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the years of a source', 'package.py', 'table_sheet',
     '{int(part["year"].min())} to {int(part["year"].max())}, ', '',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without what the sources do not state', 'package.py', 'table_sheet',
     '{top(gaps) or "nothing"}', 'see the column not_stated',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the groups of rows that are left out', 'package.py', 'table_sheet',
     '{top(Counter(rest["group"])) or "no open row"}', 'some rows',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the number of rows that a copy repeats', 'package.py', 'table_sheet',
     "f'{twins} rows are in a series", "f'Some rows are in a series",
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: without the number of rows of the joined table', 'package.py', 'reading_sheet',
     '{len(tables["units"])} rows', 'pairs',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: the least frequent entries come first', 'package.py', 'top',
     'key=lambda item: (-item[1], str(item[0]))', 'key=lambda item: (item[1], str(item[0]))',
     'test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts'),
    ('sheet: a count has no limit of entries', 'package.py', 'top',
     'if len(items) > limit else []', 'if False else []',
     'test_long_lists_of_the_reading_sheet_end_with_the_number_of_the_rest'),
    ('sheet: a long list does not say how many more there are', 'package.py', 'capped',
     'if len(lines) > limit else []', 'if False else []',
     'test_long_lists_of_the_reading_sheet_end_with_the_number_of_the_rest'),
    ('sheet: a source with no row in the package is not listed', 'package.py', 'table_sheet',
     'if unused:', 'if False:',
     'test_reading_sheet_asks_a_person_to_decide_a_contradiction'),
    ('sheet: a source with no row is listed without its groups of rows', 'package.py', 'table_sheet',
     ': {top(Counter(rest["group"][rest["record"] == d["record"]]))}\'', "'",
     'test_reading_sheet_asks_a_person_to_decide_a_contradiction'),
    ('sheet: a contradiction is not the first thing to check', 'package.py', 'reading_sheet',
     'if contradicted else []', 'if False else []',
     'test_reading_sheet_asks_a_person_to_decide_a_contradiction'),
    ('sheet: a contradiction is always named', 'package.py', 'reading_sheet',
     'if contradicted else []', 'if True else []',
     'test_reading_sheet_asks_a_person_to_decide_a_contradiction'),
    ('sheet: the heading says that the overlap rules were used', 'package.py', 'reading_sheet',
     "'## Overlap rules that name these records'", "'## Overlap rules used'",
     'test_reading_sheet_counts_only_rows_that_another_record_also_counts'),
    ('sheet: a row with a blank key counts as counted in another record', 'package.py', 'table_sheet',
     "table['also_counted_in'].str.contains('/').sum()", "table['also_counted_in'].ne('none').sum()",
     'test_reading_sheet_counts_only_rows_that_another_record_also_counts'),
    ('sheet: rows with a blank key of a rule have no sentence', 'package.py', 'table_sheet',
     'if unknown:', 'if False:',
     'test_reading_sheet_counts_only_rows_that_another_record_also_counts'),
    ('sheet: two species in one river are one population', 'package.py', 'table_sheet',
     '(name, species) for name, species in names', 'name for name, species in names',
     'test_reading_sheet_counts_two_species_in_one_river_as_two_populations'),
    ('sheet: the populations of all sources are counted together', 'package.py', 'table_sheet',
     'decades = used.assign(decade=', "decades = used.assign(source='all', decade=",
     'test_reading_sheet_counts_the_populations_of_each_source_and_compares_their_names'),
    ('sheet: the number of populations is compared and not their names', 'package.py', 'table_sheet',
     'frozenset(part.dropna())', 'frozenset(range(part.dropna().nunique()))',
     'test_reading_sheet_counts_the_populations_of_each_source_and_compares_their_names'),
    ('sheet: the populations of decades are compared and not of years', 'package.py', 'table_sheet',
     "used.groupby(['source', 'year'])", "used.assign(year=used['year'] // 10).groupby(['source', 'year'])",
     'test_reading_sheet_counts_the_populations_of_each_source_and_compares_their_names'),
    ('sheet: no warning about a set of populations that changes', 'package.py', 'table_sheet',
     "if by_year.groupby(level='source').nunique().gt(1).any():", 'if False:',
     'test_reading_sheet_counts_the_populations_of_each_source_and_compares_their_names'),
    ('sheet: a long source flag is not cut', 'package.py', 'table_sheet',
     "flag if len(flag) <= 80 else f'{flag[:80]}…'", 'flag',
     'test_reading_sheet_cuts_a_long_source_flag'),
    ('sheet: without how the numbers were made', 'package.py', 'table_sheet',
     "if 'm_made_by' in used:", 'if False:',
     'test_reading_sheet_gives_the_words_of_the_source_for_how_the_numbers_were_made'),
    # Second reading
    ('second reading: the printed value is not compared', 'package.py', 'compare',
     "if printed != row['printed_value']:", 'if False:',
     'test_second_reading_finds_a_changed_package[printed value]'),
    ('second reading: the value is not compared', 'package.py', 'compare',
     "if number is None or by is None or float(number * Decimal(by)) != float(row['value']):",
     'if number is None or by is None:',
     'test_second_reading_finds_a_changed_package[value]'),
    ('second reading: the year is not compared', 'package.py', 'compare',
     "if year is not None and str(sources.year(sources.clean(year))) != row['year']:", 'if False:',
     'test_second_reading_finds_a_changed_package[year]'),
    ('second reading: the population is not compared', 'package.py', 'compare',
     "if population is not None and (sources.clean(population) or '') != row['population']:", 'if False:',
     'test_second_reading_finds_a_changed_package[population]'),
    ('second reading: the species is not compared', 'package.py', 'compare',
     "if found is None or shown(found) != row['species']:", 'if False:',
     'test_second_reading_finds_a_species_that_is_a_code_of_the_table'),
    ('second reading: the set of rows is not compared', 'package.py', 'second_reading',
     "sorted(r['row_id'] for r in rows) == sorted(found['used']['row_id']),", 'True,',
     'test_second_reading_finds_a_changed_package[deleted row]'),
    ('second reading: the joined table is not computed again', 'package.py', 'check_units',
     'require(found == expected,', 'require(True,',
     'test_second_reading_finds_a_changed_package[deleted unit]'),
    ('second reading: the joined values are not compared', 'package.py', 'check_units',
     "found = sorted((u['unit_id'], u[join['left']], u[join['right']]) for u in units)",
     "found = sorted((u['unit_id'], a, b) for u, (_, a, b) in zip(sorted(units, key=lambda u: u['unit_id']), "
     'expected))',
     'test_second_reading_finds_a_changed_package[joined number]'),
    ('second reading: the first copy in memory is read', 'package.py', 'second_reading',
     'frame = sources.second_read(table)',
     'frame = table.frame.assign(**{c: table.printed[c] for c in table.frame.columns if c in table.printed})',
     'test_second_reading_reads_the_source_file_again[4376]'),
    # Installation and the same bytes
    ('install: inside the workspace', 'package.py', 'build',
     'not any(target.resolve().is_relative_to(folder) for folder in inside),', 'True,',
     'test_new_package_must_be_new_and_outside'),
    ('install: inside a source folder', 'package.py', 'build',
     "inside = [ws.path, *(s['folder'] for s in ws.sources.values())]", 'inside = [ws.path]',
     'test_new_package_must_be_outside_a_source_folder_elsewhere'),
    ('install: the temporary folder is open to others', 'package.py', 'build',
     "work = Path(tempfile.mkdtemp(prefix='.question-package-', dir=target.parent))",
     "work = Path(tempfile.mkdtemp(prefix='.question-package-', dir=target.parent))\n"
     '    work.chmod(0o755)',
     'test_temporary_folder_is_private_and_goes_away'),
    ('install: the temporary folder stays after a fault', 'package.py', 'build',
     'shutil.rmtree(work, ignore_errors=True)', 'pass',
     'test_second_reading_finds_a_changed_package[no row]'),
    ('install: a build that is ended leaves its temporary folder', '__main__.py', '',
     'signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))', 'pass',
     'test_build_that_is_ended_removes_its_temporary_folder'),
    ('install: the package is written in its last place', 'package.py', 'build',
     "folder = work / 'package'", 'folder = target',
     'test_second_reading_finds_a_changed_package[no row]'),
    ('install: a cell of any length passes', 'package.py', '',
     'LONGEST_CELL = 100_000', 'LONGEST_CELL = 10 ** 9',
     'test_cell_of_more_than_100000_characters_is_a_fault'),
    ('install: the snapshot is used if main cannot be read', 'terms.py', 'Vocabulary.__init__',
     "self._main() if mode == 'main' else self._snapshot()", 'self._snapshot()',
     'test_main_vocabulary_without_a_network_stops'),
    ('same bytes: the records are in the order of a set', 'package.py', 'write_provenance',
     "kept = sorted({d['record']", "kept = list({d['record']",
     'test_command_line_in_a_new_process'),
    ('same bytes: the path of the workspace is in the package', 'package.py', 'write_sdp',
     "+ 'The trace of every number is in reproducibility/provenance/.')",
     "+ f'The trace of every number is in reproducibility/provenance/. Built from {ws.path}.')",
     'test_no_file_has_a_time_a_user_or_a_path_of_this_machine'),
    ('same bytes: the time is in the package', 'package.py', 'write_provenance',
     'program_commit=program_commit(),',
     "program_commit=program_commit(), built=__import__('time').strftime('%Y-%m-%d %H:%M:%S'),",
     'test_no_file_has_a_time_a_user_or_a_path_of_this_machine'),
]


def span(text, function, label):
    """The first and last character of one function in the text of a file. '' is the whole file."""
    if not function:
        return 0, len(text)
    found = []

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            named = isinstance(child, (ast.FunctionDef, ast.ClassDef))
            if isinstance(child, ast.FunctionDef) and function in (prefix + child.name, child.name):
                found.append(child)
            visit(child, f'{prefix}{child.name}.' if named else prefix)

    visit(ast.parse(text), '')
    if len(found) != 1:
        raise SystemExit(f'{label}: {len(found)} functions have the name {function}')
    lines = text.splitlines(keepends=True)
    return sum(map(len, lines[:found[0].lineno - 1])), sum(map(len, lines[:found[0].end_lineno]))


def edited(mutant):
    """The text of the file after the edit. The script stops if the edit has no single place or no valid result."""
    label, file, function, old, new, _ = mutant
    text = (ROOT / PROGRAM / file).read_text(encoding='utf-8')
    start, end = span(text, function if file.endswith('.py') else '', label)
    body = text[start:end]
    if body.count(old) != 1 or old == new:
        raise SystemExit(f'{label}: the old text occurs {body.count(old)} times in {function or file}, not one time')
    text = text[:start] + body.replace(old, new) + text[end:]
    if file.endswith('.py'):
        try:
            compile(text, file, 'exec')
        except SyntaxError as error:
            raise SystemExit(f'{label}: Python cannot read the file after the edit (line {error.lineno})') from None
    return text


def tests_of(names):
    """Each test name as (pytest id of the function, words of the case)."""
    home = {name: file for file in TEST_FILES
            for name in re.findall(r'^def (test_\w+)\(', (ROOT / 'tests' / file).read_text(encoding='utf-8'), re.M)}
    found = []
    for name in [names] if isinstance(names, str) else names:
        function, _, case = name.partition('[')
        if function not in home:
            raise SystemExit(f'no test file has the test {function}')
        found.append((f'tests/{home[function]}::{function}', case.removesuffix(']')))
    return found


def chosen_by(test, key):
    """True if the pytest id `key` is a case of the test (function id, words of the case)."""
    function, _, case = key.partition('[')
    return function == test[0] and test[1] in case


def make_copy(folder, file=None, text=None):
    """A copy of the program and of its tests. Only the copy of the program gets the edit."""
    copy = folder / 'copy'
    shutil.copytree(ROOT / PROGRAM, copy / PROGRAM, ignore=shutil.ignore_patterns('__pycache__'))
    (copy / 'tests').mkdir()
    for name in (f'{HELPERS}.py', *TEST_FILES):
        shutil.copy(ROOT / 'tests' / name, copy / 'tests' / name)
    (copy / 'tests' / 'fixtures').symlink_to(ROOT / 'tests' / 'fixtures')
    for name in ('competency', 'pipelines', 'python'):
        (copy / name).symlink_to(ROOT / name)
    (copy / 'pytest.ini').write_text('[pytest]\n', encoding='utf-8')
    if file:
        (copy / PROGRAM / file).write_text(text, encoding='utf-8')
    main = copy / PROGRAM / '__main__.py'
    program = main.read_text(encoding='utf-8')
    if program.count(LAST_LINES) != 1:
        raise SystemExit('__main__.py does not end with the lines that this script expects')
    recorder = RECORDER.format(log=str(folder / 'unexpected.log'))
    main.write_text(program.replace(LAST_LINES, recorder + LAST_LINES), encoding='utf-8')
    return copy


class Watcher:
    """Keeps for each test: passed or failed, the kind of the error, and if the program stopped with `unexpected`."""

    def __init__(self, log, wanted):
        self.log, self.wanted, self.seen, self.tests = log, wanted, 0, {}

    def pytest_collection_modifyitems(self, items):
        if self.wanted is not None:
            items[:] = [item for item in items if any(chosen_by(tuple(test), item.nodeid) for test in self.wanted)]

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = (yield).get_result()
        entry = self.tests.setdefault(item.nodeid, dict(outcome='passed', unexpected=False, when='call'))
        size = self.log.stat().st_size if self.log.exists() else 0
        entry['unexpected'] |= size > self.seen
        self.seen = size
        if report.outcome != 'passed' and entry['outcome'] == 'passed':
            entry.update(outcome=report.outcome, when=call.when, error=call.excinfo.typename if call.excinfo else '',
                         assertion=bool(call.excinfo and call.excinfo.errisinstance(AssertionError)))


def run_tests(folder, tests, file=None, text=None):
    """Runs in a fork. Import the copy, check that it is the copy, run the tests, and write what happened."""
    result = dict(tests={}, broken='')
    try:
        copy = make_copy(folder, file, text)
        out = os.open(folder / 'output.txt', os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        os.dup2(out, 1)
        os.dup2(out, 2)
        os.chdir(copy)
        sys.path.insert(0, str(copy))
        try:
            for name in MODULES:
                __import__(f'{PROGRAM}.{name}')
        except BaseException as error:  # an edit that cannot be imported is a broken program, not a kill
            result['broken'] = f'the program cannot be imported ({type(error).__name__})'
        else:
            watcher = Watcher(folder / 'unexpected.log', tests)
            ids = sorted({test[0] for test in tests}) if tests is not None else [f'tests/{name}' for name in TEST_FILES]
            arguments = ['-q', '-p', 'no:cacheprovider', '-c', str(copy / 'pytest.ini'), '--rootdir', str(copy)]
            pytest.main([*arguments, '--basetemp', str(folder / 'tmp'), *ids], plugins=[watcher])
            result['tests'] = watcher.tests
            loaded = [sys.modules[name] for name in (HELPERS, *(f'{PROGRAM}.{m}' for m in MODULES))]
            strays = [m.__name__ for m in loaded if not Path(m.__file__).resolve().is_relative_to(copy.resolve())]
            if strays or Path(sys.modules[HELPERS].ROOT).resolve() != copy.resolve():
                result['broken'] = f'the tests did not use the copy: {strays}'
    except BaseException:
        result['broken'] = 'the run stopped: ' + traceback.format_exc().splitlines()[-1]
    (folder / 'result.json').write_text(json.dumps(result), encoding='utf-8')


def in_parallel(runs, jobs):
    """Run each (folder, tests, file, text) in a fork of this process, `jobs` at a time. Give the results in order."""
    waiting, running, done = list(enumerate(runs)), {}, {}
    for wanted in range(len(runs)):
        while wanted not in done:
            while waiting and len(running) < jobs:
                place, run = waiting.pop(0)
                run[0].mkdir(parents=True)
                sys.stdout.flush()
                child = os.fork()
                if not child:
                    try:
                        run_tests(*run)
                    finally:
                        os._exit(0)  # leave without the cleanup of the parent: the temporary folder is not ours
                running[child] = (place, run[0], time.monotonic())
            child, _ = os.waitpid(-1, os.WNOHANG)
            if child in running:
                place, folder, _ = running.pop(child)
                file = folder / 'result.json'
                found = file.read_text(encoding='utf-8') if file.exists() else '{"tests": {}, "broken": "no result"}'
                done[place] = json.loads(found)
                shutil.rmtree(folder, ignore_errors=True)
            else:
                time.sleep(0.01)
                for late in [c for c, (_, _, start) in running.items() if time.monotonic() - start > SECONDS]:
                    os.kill(late, signal.SIGKILL)
        yield done.pop(wanted)


def judged(result, wanted):
    """Each case of one wanted test (of all tests for None): its name, and 'killed' or why it is no kill.

    Only a test that failed by an assertion while the program still ran is a kill.
    """
    out = []
    for key, test in result['tests'].items():
        if wanted is None or chosen_by(wanted, key):
            name = key.split('::')[1] + ('' if test['when'] == 'call' else ' (in its fixture)')
            out.append((name, 'the program stopped with "unexpected ..."' if test['unexpected']
                        else 'passed' if test['outcome'] == 'passed' else 'killed' if test['assertion']
                        else f'failed with {test["error"] or test["outcome"]}, which is no assertion'))
    return out or [(f'{wanted[0].split("::")[1]}[{wanted[1]}]', 'no test has this name and these words in its id')]


def baseline(folder, tests, jobs):
    """The named tests pass on an unchanged copy, and none of them makes the program stop with `unexpected`."""
    size = -(-len(tests) // jobs)
    parts = [tests[n:n + size] for n in range(0, len(tests), size)]
    faults = []
    for part, result in zip(parts, in_parallel([(folder / f'base{n}', p) for n, p in enumerate(parts)], jobs)):
        faults += [result['broken']] if result['broken'] else []
        faults += [f'{name}: {note}, on the unchanged program'
                   for test in part for name, note in judged(result, test) if note != 'passed']
    if faults:
        raise SystemExit('\n'.join(faults))


def main(mutants=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 2, help='processes at one time')
    parser.add_argument('--only', help='run only the mutants whose label has these words')
    parser.add_argument('--find', help='run all tests on the mutants whose label has these words, and list the kills')
    args = parser.parse_args()
    mutants = MUTANTS if mutants is None else mutants
    labels = [m[0] for m in mutants]
    if len(set(labels)) != len(labels):
        raise SystemExit(f'two mutants have the label {sorted(x for x in labels if labels.count(x) > 1)[0]}')
    words = args.find or args.only
    texts = [edited(m) for m in mutants]  # every edit is checked, also if only some run
    chosen = [(m, text, None if args.find else tests_of(m[5]))
              for m, text in zip(mutants, texts) if not words or words in m[0]]
    if PROGRAM in sys.modules:
        raise SystemExit('the program was imported before the fork, so a mutant could use the working tree')
    start, survivors = time.monotonic(), []
    with tempfile.TemporaryDirectory(prefix='question-package-mutants-') as tmp:
        if not args.find:
            baseline(Path(tmp), sorted({test for _, _, named in chosen for test in named}), args.jobs)
            print(f'the named tests pass on the unchanged program ({time.monotonic() - start:.0f} s)', flush=True)
        runs = [(Path(tmp) / f'm{n}', named, m[1], text) for n, (m, text, named) in enumerate(chosen)]
        for (mutant, _, named), result in zip(chosen, in_parallel(runs, args.jobs)):
            notes = [] if result['broken'] else [note for test in named or [None] for note in judged(result, test)]
            kills = [name for name, note in notes if note == 'killed']
            others = [f'{name}: {note}' for name, note in notes if note != 'killed' and (named or note != 'passed')]
            others += [result['broken']] if result['broken'] else []
            if args.find:
                print(f'{mutant[0]}: {len(kills)} tests kill it' + ''.join(f'\n    {k}' for k in kills)
                      + ''.join(f'\n    no kill: {other}' for other in others), flush=True)
            elif kills:
                print(f'KILLED {mutant[0]}: {", ".join(kills)}', flush=True)
            else:
                survivors.append(mutant[0])
                print(f'SURVIVED {mutant[0]}: {"; ".join(others)}', flush=True)
    if args.find:
        return 0
    print(f'{len(chosen) - len(survivors)} of {len(chosen)} mutants killed in {time.monotonic() - start:.0f} s '
          f'with {args.jobs} processes')
    return 1 if survivors else 0


if __name__ == '__main__':
    sys.exit(main())

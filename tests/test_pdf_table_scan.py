import importlib.util
import json
import unicodedata
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    'pdf_table_scan', Path(__file__).resolve().parents[1] / 'scripts/pdf_table_scan.py')
scan_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scan_module)

PAGES = [
    'Contents\nTable 3.–Lantern counts by town ........ 12\n',
    'Table 3.–Lantern counts by town, 2091.          77    88\n'
    '               1.1     2.1    Total\n'
    'North Ferry\n'
    '  Number       12      4      16\n'
    '  Percent      75.0    25.0   100.0\n'
    'South Ferry District\n'
    '  Number       (3)     –      3a\n'
    'North −12 4\n'
    'Age 1.2 33\n'
    'East Ferry² ½ １２\n',
    'Table 4.–Other counts.\nNorth Ferry 9\n',
]


def test_locates_caption_pages_and_labels():
    found = scan_module.scan(PAGES, r'Table 3\.–Lantern counts by town, \d{4}', 'ferry|number')
    assert [f['page'] for f in found] == [2]
    assert found[0]['caption_lines'] == [1]
    assert [(r['label'], r['digit_tokens']) for r in found[0]['rows']] == [
        ('North Ferry', 0), ('Number', 3), ('South Ferry District', 0), ('Number', 2)]


def test_unicode_minus_and_other_numerals_end_a_label():
    rows = {r['label']: r['digit_tokens'] for r in scan_module.scan(PAGES, r'Lantern counts by town,')[0]['rows']}
    assert rows['North'] == 2 and rows['Age'] == 2 and rows['East'] == 3


def test_no_numeral_reaches_the_output_even_with_a_greedy_caption():
    for caption in (r'Table 3.*', r'.*', r'\d+\s+\d+'):
        found = scan_module.scan(PAGES, caption)
        labels = json.dumps([[r['label'] for r in f['rows']] for f in found], ensure_ascii=False)
        assert not any(unicodedata.numeric(c, None) is not None for c in labels), caption
        assert all(set(f) == {'page', 'caption_lines', 'rows'} for f in found)


def test_cell_values_beside_a_caption_do_not_change_the_output():
    pages = [p.replace('77    88', '99%   ') for p in PAGES]
    wider = [p.replace('77    88', '100%  ') for p in PAGES]
    for caption in (r'Table 3.*', r'.*'):
        assert scan_module.scan(pages, caption) == scan_module.scan(wider, caption), caption


def test_contents_line_matches_only_a_broad_caption():
    assert [f['page'] for f in scan_module.scan(PAGES, r'Table 3\.')] == [1, 2]


def test_placeholder_symbols_end_a_label():
    rows = scan_module.scan(['Table 9.–Counts\nNorth    —    12\nSouth  (–)  4\n'], r'Counts', 'north|south')[0]['rows']
    assert [r['label'] for r in rows] == ['North', 'South']

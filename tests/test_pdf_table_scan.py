import importlib.util
import re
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
    '2-Ocean −12 4\n'
    'Age 1.2 33\n',
    'Table 4.–Other counts.\nNorth Ferry 9\n',
]


def test_locates_caption_pages_and_labels():
    found = scan_module.scan(PAGES, r'Table 3\.–Lantern counts by town, \d{4}', 'ferry|number')
    assert [f['page'] for f in found] == [2]
    assert found[0]['caption'] == 'Table 3.–Lantern counts by town, 2091'
    assert [(r['label'], r['digit_tokens']) for r in found[0]['rows']] == [
        ('North Ferry', 0), ('Number', 3), ('South Ferry District', 0), ('Number', 2)]


def test_never_emits_a_cell_value():
    # Cells beside the caption, a Unicode minus, and digit-bearing labels must not leak.
    found = scan_module.scan(PAGES, r'Table 3\.–Lantern counts by town, \d{4}')
    labels = [r['label'] for r in found[0]['rows']]
    assert 'Age' in labels and not any(re.search(r'\d', x) for x in labels)
    assert not re.search(r'77|88', found[0]['caption'])


def test_contents_line_matches_only_a_broad_caption():
    assert [f['page'] for f in scan_module.scan(PAGES, r'Table 3\.')] == [1, 2]

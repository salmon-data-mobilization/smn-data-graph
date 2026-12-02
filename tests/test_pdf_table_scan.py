import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    'pdf_table_scan', Path(__file__).resolve().parents[1] / 'scripts/pdf_table_scan.py')
scan_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scan_module)

PAGES = [
    'Contents\nTable 3.–Lantern counts by town ........ 12\n',
    'Table 3.–Lantern counts by town, 2091.\n'
    '               1.1     2.1    Total\n'
    'North Ferry\n'
    '  Number       12      4      16\n'
    '  Percent      75.0    25.0   100.0\n'
    'South Ferry District\n'
    '  Number       (3)     –      3a\n',
    'Table 4.–Other counts.\nNorth Ferry 9\n',
]


def test_locates_caption_pages_and_labels_without_values():
    found = scan_module.scan(PAGES, r'Table 3\.–Lantern counts by town, \d{4}', 'ferry|number')
    assert [f['page'] for f in found] == [2]
    rows = found[0]['rows']
    assert [(r['label'], r['numeric_tokens']) for r in rows] == [
        ('North Ferry', 0), ('Number', 3), ('South Ferry District', 0), ('Number', 3)]
    assert '12' not in repr(found) and '16' not in repr(found)


def test_contents_line_matches_only_a_broad_caption():
    assert [f['page'] for f in scan_module.scan(PAGES, r'Table 3\.')] == [1, 2]

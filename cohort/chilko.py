"""Build the local, provisional Chilko D1 slice. No network or model calls."""
import argparse
import csv
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

from cohort import recipe

ROOT = Path(__file__).resolve().parents[1]
INTAKE = ROOT / 'data/intake'
RAW = INTAKE / 'cohort-r5/raw'
PSE = INTAKE / 'pse/dataset1'
OUT = INTAKE / 'chilko-d1'
SUMMARY = RAW / 'psc-sr-dataset-summary-csv/stock-recruit-data_summary-format.csv'
DETAIL = RAW / 'psc-sr-dataset-detailed-csv/stock-recruit-data_detailed-format.csv'
DOC = RAW / 'psc-sr-dataset-documentation/stock-recruit-data-documentation.pdf'
FX = INTAKE / 'crossmodel-r5-cohort-20261128/coordinator/fixtures/g2-fixtures.json'
PS = PSE / 'dataset1_spawner_abundance.csv'
RECIPE = recipe.load(recipe.DEFAULT)
PINS = {INTAKE / v['path']: v['sha256'] for k,v in RECIPE['sources'].items() if k!='reference'}
PSE_YEARS = range(2015, 2020)
AGES = RECIPE['ages']
VERSION = RECIPE['edition']
FX_PIN = RECIPE['sources']['reference']['sha256']
CHECK_FIELDS = ('slot scope source_cells psc printed difference reference pdf_page locator '
                'relative_tolerance comparison').split()
PSE_FIELDS = ('spawning_year cuid cu pse_record pse_column source_id pse_value psc_total_spawners '
              'psc_record difference_pse_minus_psc verdict').split()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cell(text, missing):
    if text in missing:
        return ''
    n = Decimal(text)
    require(n.is_finite() and n >= 0, f'invalid abundance: {text!r}')
    return text  # preserve precision, including a reported zero


def records(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        for index, row in enumerate(csv.DictReader(f), 2):
            yield index, row  # 1-based CSV record counting the header


def write_csv(path, rows, fields=None):
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields or list(rows[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def year_range(text):
    if not re.fullmatch(r'\d{4}-\d{4}', text):
        raise argparse.ArgumentTypeError('expected FIRST-LAST')
    lo, hi = map(int, text.split('-'))
    if lo > hi:
        raise argparse.ArgumentTypeError('FIRST must not exceed LAST')
    return range(lo, hi+1)


def build(out=OUT, intake=INTAKE, years=None):
    require(not out.exists() or (out.is_dir() and not any(out.iterdir())), 'choose a new or empty output directory')
    def local(path):
        return intake / path.relative_to(INTAKE)

    conf = recipe.load(recipe.DEFAULT)
    for source in conf['sources'].values():
        if INTAKE/source['path'] in PINS:
            source['sha256'] = PINS[INTAKE/source['path']]
    obs, _, summary, detail, years = recipe.extract(conf, intake, years)
    rec = json.loads(local(PSE / 'record.json').read_text(encoding='utf-8'))
    require(rec['datasetid'] == 1 and rec['sha256'] == PINS[PS] and rec['updatedon'] == '2026-Oct-14', 'PSE edition')
    coverage, comparisons = [], []

    def value(year, col):
        return next(r['value'] for r in obs if r['brood_year'] == year and r['source_column'] == col)

    # Optional: the round 5 reference fixtures are a private loop artifact.
    checked = local(FX).exists()
    crosschecks = recipe.references(conf,intake,summary,detail,years)

    # Flags follow the checks actually run; none are set when the fixtures are absent.
    def outside(kind):
        return {int(c['slot'].rsplit(':ry', 1)[1]) for c in crosschecks
                if c['slot'].startswith(kind + ':') and c['comparison'] != 'within tolerance'}
    disputed, age4_disputed = outside('total_run'), outside('age4_return')
    for y in years:
        recruits = [r for r in obs if r['brood_year']==y and r['stage']=='recruit']
        affected = sorted({str(r['event_year']) for r in recruits if r['value'] and Decimal(r['value'])>0 and r['event_year'] in disputed})
        coverage.append(dict(brood_year=y, total_spawners=value(y,'total_broodyr_spawners'), EFS=value(y,'total_broodyr_EFS'),
                             eggs='no field', fry='source NA' if not value(y,'total_broodyr_fry_estimate') else 'reported',
                             smolt_age1=value(y,'total_broodyr_age1_smolt') or 'source NA', smolt_age2=value(y,'total_broodyr_age2_smolt') or 'source NA',
                             recruit_cells_present=f'{sum(r["value"]!="" for r in recruits)}/{len(recruits)}',
                             missing_recruit_age_codes=';'.join(r['age'] for r in recruits if not r['value']),
                             contributes_to_disputed_return_year=';'.join(affected), age4_discrepancy=';'.join(str(ry) for ry in sorted(age4_disputed) if ry - 4 == y)))

    by_cu = {(r['cuid'], int(r['year'])):(i,r) for i,r in records(local(PS)) if r['region']=='Fraser' and r['species_name']=='Sockeye' and r['cuid'] in ('720','721')}
    for y in sorted(set(years).intersection(PSE_YEARS)):
        for cu, name in [('720','Chilko-Early Summer'),('721','Chilko-Summer')]:
            i, r = by_cu.get((cu,y), ('', {}))
            require(not r or r['cu_name_pse']==name, 'CU name mismatch')
            for col in ('observed_count','estimated_count'):
                v = cell(r[col], {'','-989898'}) if r else ''
                p = value(y,'total_broodyr_spawners')
                comparisons.append(dict(spawning_year=y, cuid=cu, cu=name, pse_record=i, pse_column=col,
                                        source_id=r.get('source_id',''), pse_value=v, psc_total_spawners=p,
                                        psc_record=summary[y][0], difference_pse_minus_psc=Decimal(v)-Decimal(p) if v else '',
                                        verdict=('no CU-year row' if not r else 'no value' if not v else
                                                 'descriptive only; no stock equivalence or independent validation')))
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), 'choose a new or empty output directory')
    scope = f'Chilko {min(years)}–{max(years)} provisional; local only; not a model-input release'
    for name, data in [('observations',obs),('coverage',coverage),('reference_checks',crosschecks),('pse_comparison',comparisons)]:
        write_csv(out / (name+'.csv'), data, {'reference_checks': CHECK_FIELDS, 'pse_comparison': PSE_FIELDS}.get(name))
    manifest = dict(scope=scope,
                    inputs={str(p.relative_to(ROOT)):v for p,v in {**PINS, **({FX: FX_PIN} if checked else {})}.items()},
                    reference_checks='round 5 fixtures' if checked else 'skipped: fixtures absent', psc_version=VERSION,
                    pse={k:rec[k] for k in ('datasetid','organization','name','doi','updatedon','downloaded')},
                    outputs={n.name:hashlib.sha256(n.read_bytes()).hexdigest() for n in sorted(out.glob('*.csv'))})
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
    print(f'{len(obs)} cohort cells, {sum(r["value"] != "" for r in obs)} populated; {len(crosschecks)} reference checks; output: {out}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--intake', type=Path, default=INTAKE)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--years', type=year_range, metavar='FIRST-LAST', help='inclusive brood years (default: all)')
    args = parser.parse_args()
    build(args.output or args.intake / 'chilko-d1', args.intake, args.years)
"""Local, draft Salmon Data Package. No network lookup or semantic mapping."""

from decimal import Decimal

import pandas as pd
from metasalmonpy import read_salmon_datapackage, write_salmon_datapackage

from cohort.exposure_fetch import check
from cohort.release_rules import COMMON, HOLDS, STATUS, flag_description, flag_tokens

USE = ('Local descriptive table: what a brood (population × brood year) and each age-specific cohort (brood × age) '
       'was observed to be and what it met. '
       'Not a model input, deposit or publication. A new use needs a new assessment.')
DESCRIPTIONS = {
    'population': 'Population or district identifier, kept as printed by its source.',
    'brood_year': 'Year in which the parents spawned.', 'stage': 'Observation stage or conventional exposure window.',
    'estimand': 'Quantity the authority estimated.', 'age': 'Age label under the stated basis; European for exposures.',
    'age_basis': 'Notation or age dimension of the source age.', 'age_european': 'Full age path in European F.O notation, when applicable.',
    'event_year_basis': 'Kind of event to which the event year refers.', 'event_year': 'Calendar year of that event.',
    'value': 'Source estimate or window statistic in the row unit. Missing is not zero.', 'unit': 'Unit for the row value, when available.',
    'source_status': 'Status carried by the D1 export.', 'uncertainty': 'Uncertainty statement in D1.',
    'method_detail': 'Source method, estimate flags and extraction detail from D1.', 'source': 'Source file or series identifier.',
    'source_version': 'Edition or source version carried by the input row.', 'source_record': 'PDF physical page or source CSV record including header.',
    'source_column': 'Printed PDF table/row/column locator or source CSV column.',
    'detailed_recruit_record': 'Corresponding PSC detailed CSV record when present.',
    'winter_ordinal': 'Ordinal ocean winter since marine entry, when applicable.', 'window_start': 'Inclusive start of window.',
    'window_end': 'Inclusive end of window.', 'region': 'Spatial support of the exposure.', 'variable': 'Exposure variable identifier.',
    'statistic': 'Summary statistic when applicable.', 'coverage_fraction': 'Fraction of the temporal window with observations.',
    'n_obs': 'Number of observations used under the source-specific rule.', 'status': 'Exposure coverage status.',
    'reason': 'Reason for incomplete or inapplicable coverage.', 'note': 'Source-specific qualifications from D2.',
    'row_id': 'Truncated SHA-256 of the row key.', 'evidence_status': 'Strongest applicable evidence check for this descriptive use.',
    'evidence_basis': 'Evidence record and locator behind the status.', 'authority': 'Source authority.',
    'citation': 'Source, version and locator.', 'contested_by': 'Sorted question and failed check identifiers; none when empty.',
    'rights': 'Key in the supplied rights register.', 'holds': 'Sorted hold tokens; none alone when empty.',
    'assumptions': 'Sorted assumption IDs from the supplied rulings; none when empty. See codes for full statements.',
    'source_flags': 'Publisher flags on the source record(s), independent of evidence status. See codes and PSC stock-recruit data documentation.',
    'recipe_evidence': 'Full paired native recipe evidence (JSON), including attribution limits, source states, flags and holds.',
    'censor_reason': 'Censor reason code for the brood from the pinned oracle spec, absent for an uncensored brood.',
    'value_lexical': 'Original recipe value token when present; the source status distinguishes non-value states.',
}
KINDS = {'INTEGER': 'integer', 'BIGINT': 'integer', 'VARCHAR': 'string', 'DOUBLE': 'number', 'DATE': 'date',
         'DECIMAL(38,12)': 'number'}


def normalized(v):
    # The SDK reads absent strings as empty text and numbers as float64.
    if pd.isna(v) or v == '':
        return None
    if isinstance(v, (float, Decimal)):
        return Decimal(str(v))
    return v


def verify_package(folder, tables):
    resources = read_salmon_datapackage(str(folder))['resources']
    check(resources.keys() == tables.keys(), 'SDK table inventory mismatch')
    for table, (names, _, rows) in tables.items():
        frame = resources[table]
        check(list(frame.columns) == names and not frame.attrs.get('ms_value_type_mismatches'), 'SDK column/type mismatch')
        for n, (expected, actual) in enumerate(zip(rows, frame.itertuples(index=False, name=None), strict=True), 1):
            for col, a, b in zip(names, expected, actual, strict=True):
                check(normalized(a) == normalized(b), f'SDK read-back differs: {table}, row {n}, {col}')


def write_package(folder, tables, rights, assumptions, dataset='cohort-rc1'):
    resources, metadata, dictionary, codes = {}, [], [], []
    for table, (names, types, rows) in tables.items():
        meta = dict(dataset_id=dataset, table_id=table)
        frame = pd.DataFrame(rows, columns=names)
        resources[table] = frame
        native_only = table == 'native_only'
        metadata.append(dict(**meta, file_name=f'data/{table}.csv', table_label=table, primary_key='row_id',
                             description='Native evidence only. Not for joins, event-year grouping or derived/comparable cells.' if native_only else USE,
                             observation_unit='One stage-window statistic' if table == 'exposures' else 'One stated estimate'))
        for col, dtype in zip(names, types, strict=True):
            kind = KINDS[dtype]
            if kind == 'integer':
                frame[col] = frame[col].astype('Int64')
            role = ('measurement' if col == 'value' else 'identifier' if col == 'row_id' else 'categorical'
                    if col in {'rights', 'evidence_status', 'holds', 'assumptions', 'source_flags'} else 'temporal' if kind == 'date' else 'attribute')
            description = DESCRIPTIONS[col]
            if col == 'stage':
                description = 'Conventional exposure window name, not a D1 life stage.' if table == 'exposures' else 'Life stage for the stated estimate.'
            if col == 'event_year' and native_only:
                description = 'Source-native convention only; not a verified calendar attribution.'
            dictionary.append(dict(**meta, column_name=col, column_label=col.replace('_', ' '), column_role=role,
                                   column_description=description, required=col in COMMON or col == 'source_flags', value_type=kind))
        # Codes describe both the closed token vocabulary and literal composite cell values.
        hold_codes = HOLDS.copy()
        for h in frame['holds'].unique():
            hold_codes[h] = ' '.join(HOLDS[t] for t in h.split(';'))
        assumption_codes = {'none': 'No listed assumption applies.', **assumptions}
        for ids in frame['assumptions'].unique():
            assumption_codes[ids] = ' '.join(assumption_codes[token] for token in ids.split(';'))
        vocabularies = [('evidence_status', STATUS), ('holds', hold_codes), ('rights', rights), ('assumptions', assumption_codes)]
        if 'source_flags' in names:
            flag_codes = {'none': flag_description('none')}
            for flags in frame['source_flags'].unique():
                tokens = flag_tokens(flags)
                flag_codes.update((token, flag_description(token)) for token in tokens)
                flag_codes[flags] = ' '.join(flag_codes[token] for token in tokens)
            vocabularies.append(('source_flags', flag_codes))
        for col, mapping in vocabularies:
            codes.extend(dict(**meta, column_name=col, code_value=k, code_label=k, code_description=v)
                         for k, v in sorted(mapping.items()))
    write_salmon_datapackage(resources, pd.DataFrame([dict(dataset_id=dataset, title='Local cohort release candidate',
                                                           description=USE)]), pd.DataFrame(metadata), pd.DataFrame(dictionary),
                             pd.DataFrame(codes), path=str(folder))
    verify_package(folder, tables)
"""Run with `python tests/rdf_view_mutants.py` from the repository root (invented data only)."""

import sys
import tempfile
from pathlib import Path

from pyoxigraph import RdfFormat, Store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import test_rdf_view as checks


# Each edit must match once in the real projector. Run the same fixture assertions
# before and after each edit. A syntax, execution or load error is NOT a kill.
MUTANTS = [
    ('property', 'observation', "add(variable, 'iop:hasProperty', quantity)", 'pass', 'estimate'),
    ('abundance from a label', 'observation', "add(quantity, 'rdfs:label', L(prop))",
     "add(quantity, 'rdfs:label', L(prop)); add(quantity, 'rdf:type', 'smn:Abundance')", 'estimate'),
    ('system', 'observation', "'sosa:hasFeatureOfInterest'", "'dcterms:subject'", 'estimate'),
    ('stage constraint', 'observation', "'iop:hasConstraint', iri.code", "'iop:hasContextObject', iri.code", 'estimate'),
    ('stage promoted to life stage', 'observation', "iri.code('stage', stage))", "iri.code('stage', stage)); add(item, 'dwc:lifeStage', L(stage))", 'estimate'),
    ('event year type', 'observation', "year(r['event_year'])", "L(r['event_year'])", 'estimate'),
    ('event basis', 'observation', "'event-year-basis'", "'age-basis'", 'estimate'),
    ('brood year type', 'project', "year(r['brood_year'])", "L(r['brood_year'])", 'estimate'),
    ('numeric datatype', 'numeric', "'xsd:decimal'", "'xsd:string'", 'estimate'),
    ('missing result', 'project', "if r.get('value') is not None:", "if r.setdefault('value', None) is None: r['value'] = 0\n                    if True:", 'estimate'),
    ('observation unit', 'observation', "add_unit(variable, r.get('unit'), add)", 'pass', 'estimate'),
    ('age field', 'observation', "add(field, 'rdf:value', L(age))", 'pass', 'age'),
    ('age basis', 'observation', "'rdf:value', iri.code('age-basis', basis)", "'dcterms:type', iri.code('age-basis', basis)", 'age'),
    ('notation from a lookup', 'observation', "'rdf:value', iri.code('age-basis', basis)",
     "'rdf:value', {'European F.O': 'smn:EuropeanAgeNotation'}.get(basis) or iri.code('age-basis', basis)", 'external_object_iris'),
    ('source', 'lineage', "add(item, 'dcterms:source', product)", 'pass', 'source_and_lineage'),
    ('edition', 'lineage', "'dcat:version'", "'rdfs:label'", 'source_and_lineage'),
    ('product derivation', 'lineage', "add(item, 'prov:wasDerivedFrom', product)", 'pass', 'source_and_lineage'),
    ('cell lineage', 'lineage', "add(item, 'prov:hadPrimarySource', cell)", 'pass', 'source_and_lineage'),
    ('repeated cell', 'lineage', "records.update(proof['records'])", 'pass', 'source_and_lineage'),
    ('derived from', 'lineage', "'derived_from_iri'", "'_missing'", 'source_and_lineage'),
    ('primary source', 'lineage', "'primary_source_iri'", "'_missing'", 'source_and_lineage'),
    ('activity generation', 'lineage', "'prov:wasGeneratedBy'", "'prov:wasDerivedFrom'", 'source_and_lineage'),
    ('activity informed by', 'lineage', "'prov:wasInformedBy'", "'prov:wasDerivedFrom'", 'source_and_lineage'),
    ('assessment subject', 'assess', "'dcterms:subject'", "'dcterms:references'", 'policy'),
    ('intended use', 'assess', "'intended-use'", "'evidence-status'", 'policy'),
    ('evidence status', 'assess', "'evidence-status'", "'intended-use'", 'policy'),
    ('hold', 'assess', "'dcterms:accessRights'", "'dcterms:rights'", 'policy'),
    ('rights', 'assess', "'dcterms:rights'", "'dcterms:accessRights'", 'policy'),
    ('rights statement', 'assess', "add(rule, 'dcterms:description', L(statement))", 'pass', 'policy'),
    ('censor reason', 'assess', "('censor_reason', 'censor-reason')", "('_absent', 'censor-reason')", 'value_qualifiers'),
    ('source status', 'assess', "('source_status', 'source-status')", "('_absent', 'source-status')", 'value_qualifiers'),
    ('exposure status', 'assess', "('status', 'exposure-status')", "('_absent', 'exposure-status')", 'value_qualifiers'),
    ('contrary check', 'assess', "('contested_by', 'contested-by')", "('_absent', 'contested-by')", 'value_qualifiers'),
    ('ruling statement', 'assess', "add(code, 'dcterms:description', L(statement))", 'pass', 'value_qualifiers'),
    ('source flag punctuation', 'assess', 'flag_tokens(value)', "value.split(';')", 'value_qualifiers'),
    ('pending assertion', 'assess', 'for token in pending:', 'for token in pending[:1]:', 'value_qualifiers'),
    ('view lineage', 'project', "add(graph.value, 'prov:wasDerivedFrom', item)", 'pass', 'policy'),
    ('native-only promoted', 'project', "('native_only', None)", "('native_only', observation)", 'policy'),
    ('window property', 'exposure', "'window-variable'", "'release-unit'", 'window'),
    ('window statistic', 'exposure', "'window-statistic'", "'window-stage'", 'window'),
    ('window stage', 'exposure', "'window-stage'", "'life-stage'", 'window'),
    ('window region', 'exposure', "'sosa:hasFeatureOfInterest'", "'dcterms:subject'", 'window'),
    ('window subject', 'exposure', "'dcterms:subject'", "'dcterms:references'", 'window'),
    ('window unit', 'exposure', "add_unit(variable, r.get('unit'), add)", 'pass', 'window'),
    ('window date', 'exposure', "'hasBeginning'", "'hasEnd'", 'window'),
    ('window age', 'exposure', "'rdf:value'", "'rdfs:label'", 'window'),
    ('window as month', 'exposure', "add(item, 'dcterms:temporal', interval)",
     "add(item, 'dcterms:temporal', interval)\n"
     "        add(item, 'dcterms:temporal', L(r['window_start'].isoformat()[:7], 'xsd:gYearMonth'))\n"
     "        add(variable, 'iop:hasProperty', 'https://w3id.org/smn/profile/integration-harness/BasinClimateIndexValue')", 'window'),
]


def replace_in_function(text, function, old, new):
    start = text.index(f'\ndef {function}(')
    end = text.find('\ndef ', start + 1)
    end = len(text) if end < 0 else end
    body = text[start:end]
    assert body.count(old) == 1, (function, old)
    return text[:start] + body.replace(old, new) + text[end:]


def main():
    path = ROOT / 'cohort/rdf_view.py'
    text = path.read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        checks.release(root / 'toy')

        def run(source, index):
            env = {'__name__': 'rdf_view_mutant'}
            exec(compile(source, str(path), 'exec'), env)
            out = root / f'{index}.nq'
            env['project'](root / 'toy', out)
            graph = Store()
            graph.load(path=out, format=RdfFormat.N_QUADS)
            return graph

        baseline = run(text, 'control')
        for name in sorted({m[-1] for m in MUTANTS}):
            getattr(checks, 'test_' + name)(baseline)
        for i, (label, func, old, new, name) in enumerate(MUTANTS):
            mutant = run(replace_in_function(text, func, old, new), i)
            try:
                getattr(checks, 'test_' + name)(mutant)
            except AssertionError:
                print(f'KILLED {label}: test_{name}')
            else:
                raise SystemExit(f'SURVIVED {label}')


if __name__ == '__main__':
    main()
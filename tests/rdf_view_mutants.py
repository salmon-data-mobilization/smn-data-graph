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
    ('abundance class', 'observation', "'smn:Abundance'", "'sosa:Observation'", 'estimate'),
    ('system', 'observation', "'sosa:hasFeatureOfInterest'", "'dcterms:subject'", 'estimate'),
    ('stage constraint', 'observation', "'iop:hasConstraint'", "'iop:hasContextObject'", 'estimate'),
    ('life stage', 'observation', "'dwc:lifeStage'", "'dcterms:type'", 'estimate'),
    ('event year type', 'observation', "'xsd:gYear'", "'xsd:integer'", 'estimate'),
    ('event basis', 'observation', "'event-year-basis'", "'age-basis'", 'estimate'),
    ('brood year type', 'project', "'xsd:gYear'", "'xsd:integer'", 'estimate'),
    ('numeric datatype', 'numeric', "'xsd:decimal'", "'xsd:string'", 'estimate'),
    ('missing result', 'project', "if r.get('value') is not None:", "if r.setdefault('value', None) is None: r['value'] = 0\n                    if True:", 'estimate'),
    ('observation unit', 'observation', "'qudt:hasUnit'", "'qudt:unit'", 'estimate'),
    ('age field', 'observation', "add(field, 'rdf:value', L(age))", 'pass', 'age'),
    ('age basis', 'observation', "'rdf:value', AGE_BASES", "'dcterms:type', AGE_BASES", 'age'),
    ('source', 'lineage', "add(item, 'dcterms:source', product)", 'pass', 'source_and_lineage'),
    ('edition', 'lineage', "'dcat:version'", "'rdfs:label'", 'source_and_lineage'),
    ('product derivation', 'lineage', "add(item, 'prov:wasDerivedFrom', product)", 'pass', 'source_and_lineage'),
    ('cell lineage', 'lineage', "add(item, 'prov:hadPrimarySource', cell)", 'pass', 'source_and_lineage'),
    ('repeated cell', 'lineage', "records.update(json.loads(proof)['records'])", 'pass', 'source_and_lineage'),
    ('derived from', 'lineage', "'derived_from_iri'", "'_missing'", 'source_and_lineage'),
    ('primary source', 'lineage', "'primary_source_iri'", "'_missing'", 'source_and_lineage'),
    ('activity generation', 'lineage', "'prov:wasGeneratedBy'", "'prov:wasDerivedFrom'", 'source_and_lineage'),
    ('activity informed by', 'lineage', "'prov:wasInformedBy'", "'prov:wasDerivedFrom'", 'source_and_lineage'),
    ('assessment subject', 'assess', "'dcterms:subject'", "'dcterms:references'", 'policy'),
    ('intended use', 'assess', "'intended-use'", "'evidence-status'", 'policy'),
    ('evidence status', 'assess', "'evidence-status'", "'intended-use'", 'policy'),
    ('hold', 'assess', "'dcterms:accessRights'", "'dcterms:rights'", 'policy'),
    ('rights', 'assess', "'dcterms:rights'", "'dcterms:accessRights'", 'policy'),
    ('rights statement', 'assess', "'dcterms:description'", "'rdfs:label'", 'policy'),
    ('view lineage', 'project', "add(graph.value, 'prov:wasDerivedFrom', item)", 'pass', 'policy'),
    ('native-only promoted', 'project', "('native_only', None)", "('native_only', observation)", 'policy'),
    ('window property', 'exposure', "'window-variable'", "'release-unit'", 'window'),
    ('window statistic', 'exposure', "'window-statistic'", "'window-stage'", 'window'),
    ('window stage', 'exposure', "'window-stage'", "'life-stage'", 'window'),
    ('window region', 'exposure', "'sosa:hasFeatureOfInterest'", "'dcterms:subject'", 'window'),
    ('window subject', 'exposure', "'dcterms:subject'", "'dcterms:references'", 'window'),
    ('window unit', 'exposure', "'qudt:hasUnit'", "'qudt:unit'", 'window'),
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
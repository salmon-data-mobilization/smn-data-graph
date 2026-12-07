"""Run reproducible in-memory mutations; an unmodified control must pass first."""
import re

from rdflib import Graph
from rdflib.plugins.sparql import prepareQuery

from test_register import FILES, PREFIXES, ROOT, check_answers, expected_term, profile_bytes, read
from test_shapes import check_added_walk, check_shapes
from test_term_status import check_terms


def answers(q):
    fixture = Graph().parse(data=PREFIXES + q['fixture'], format='turtle')
    profile = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    check_answers(q, profile, fixture, prepareQuery(PREFIXES + q['query']),
                  {expected_term(t) for t in q['near_miss']})


def run():
    questions = {p.stem: read(p) for p in FILES}
    log = []

    def mutate(label, qid, before, after, source='query', check=None):
        q = questions[qid]
        if source == 'shape':
            source_text = (ROOT/'shapes'/f'{qid}.ttl').read_text()
            check = check or check_shapes
            def evaluate(text):
                shapes = Graph().parse(data=text, format='turtle')
                if check == check_shapes:
                    check(q, shapes)
                else:
                    check(q, shape=shapes)
        else:
            source_text = q['query']
            check = check or answers
            def evaluate(text):
                if check == check_added_walk:
                    check(text)
                else:
                    check(dict(q, query=text))
        assert before in source_text and before != after, label
        evaluate(source_text)
        try:
            evaluate(source_text.replace(before, after, 1))
        except AssertionError:
            test = {answers:'test_question', check_shapes:'test_shape_cases', check_terms:'test_canonical_terms', check_added_walk:'test_no_activity_kind_walk'}[check]
            log.append(f'{label}: killed by {test}[{qid}]')
        else:
            raise RuntimeError(f'SURVIVED: {label} ({qid})')

    mutate('required property removed', 'stage-survival', ':Record sh:property :End .', '', 'shape')
    mutate('wrong datatype', 'climate-index', 'sh:datatype xsd:gYearMonth', 'sh:datatype xsd:gYear', 'shape')
    mutate('canonical unit changed to deprecated', 'abundance-error', 'sh:path qudt:hasUnit', 'sh:path qudt:unit', 'shape', check_terms)
    mutate('subclass walk added', 'inference-ruling', 'dct:type h:CoordinatorInference', 'dct:type/rdfs:subClassOf* h:CoordinatorInference', check=check_added_walk)
    mutate('decoy class', 'stock-assignment', 'dwc:Organism', 'smn:ReportingOrManagementStratum')
    for qid, q in questions.items():
        for cls in re.findall(r'/rdfs:subClassOf\* ([\w:]+)', q['query']):
            mutate(f'subclass walk removed: {cls}', qid, f'/rdfs:subClassOf* {cls}', f' {cls}')
        if 'iadopt:hasProperty?' in q['query']:
            # Zero-length-only cannot be expressed as a SPARQL path. Replace the
            # optional step by direct equality, or remove it from a longer path.
            for old, new in [('sosa:observedProperty/iadopt:hasProperty?', 'sosa:observedProperty'),
                             ('iadopt:hasProperty?/', ''),
                             ('?variable iadopt:hasProperty? ', 'FILTER (sameTerm(?variable, ')]:
                if old in q['query']:
                    if 'FILTER' in new:
                        old = re.search(r'\?variable iadopt:hasProperty\? [^\n]+? \.', q['query']).group()
                        new += old.split(' ')[2] + '))'
                    mutate('I-ADOPT variable path removed', qid, old, new)
                    break
        if 'qudt:hasUnit|qudt:unit' in q['query']:
            for kept in ('qudt:hasUnit','qudt:unit'):
                mutate('unit alternative only: '+kept, qid, 'qudt:hasUnit|qudt:unit', kept)
            mutate('deprecated query term canonical', qid, 'qudt:hasUnit|qudt:unit','qudt:unit',check=check_terms)
    path = '(prov:wasDerivedFrom|prov:hadPrimarySource|prov:wasGeneratedBy/prov:wasInformedBy*/prov:used)+'
    mutate('N1 one-step lineage', 'inherited-hold', path, '((prov:wasDerivedFrom|prov:wasGeneratedBy/prov:used)+|prov:hadPrimarySource|prov:wasGeneratedBy/prov:wasInformedBy+/prov:used)')
    mutate('informing chain shortened', 'inherited-hold','prov:wasInformedBy*','prov:wasInformedBy?')
    for role in re.findall(r'"([A-Za-z]+)"',questions['related-releases']['query']):
        # Preserve syntax when removing the first or last member.
        old = re.search(r'"'+role+r'",\s*|,\s*"'+role+r'"',questions['related-releases']['query']).group()
        mutate('list member removed: '+role,'related-releases',old,'')
    return sorted(log)


if __name__ == '__main__':
    print('\n'.join(run()))
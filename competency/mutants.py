"""Run reproducible in-memory mutations; an unmodified control must pass first."""
import re

from rdflib import BNode, Graph, Literal, RDF, SH
from rdflib.plugins.sparql import prepareQuery

from test_register import FILES, PREFIXES, ROOT, check_answers, expected_term, profile_bytes, read
from test_shapes import check_added_walk, check_shapes
from test_term_status import check_terms


def answers(q):
    fixture = Graph().parse(data=PREFIXES + q['fixture'], format='turtle')
    profile = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    check_answers(q, profile, fixture, prepareQuery(PREFIXES + q['query']),
                  {expected_term(t) for t in q['near_miss']})


# The guards of the branch that accepts a described property in place of the variable.
STATED = 'FILTER NOT EXISTS { %s iadopt:hasProperty ?stated }'
UNTYPED = 'FILTER NOT EXISTS { %s a iadopt:Variable }'


def run():
    questions = {p.stem: read(p) for p in FILES}
    log = []

    def mutate(label, qid, before, after, source='query', check=None, count=1):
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
            evaluate(source_text.replace(before, after, count))
        except AssertionError:
            test = {answers:'test_question', check_shapes:'test_shape_cases', check_terms:'test_canonical_terms', check_added_walk:'test_no_activity_kind_walk'}[check]
            log.append(f'{label}: killed by {test}[{qid}]')
        else:
            raise RuntimeError(f'SURVIVED: {label} ({qid})')

    mutate('required property removed', 'stage-survival', ':Record sh:property :End .', '', 'shape')
    mutate('wrong datatype', 'climate-index', 'sh:datatype xsd:gYearMonth', 'sh:datatype xsd:gYear', 'shape')
    for group in ('smn:Population', 'smn:Deme'):
        mutate(f'{group} taken for one fish', 'stock-assignment', group, '')
        mutate(f'{group} taken for one fish', 'stock-assignment', f'[ sh:class {group} ]', '[ sh:class sosa:Sensor ]', 'shape')
    mutate('canonical unit changed to deprecated', 'abundance-error', 'sh:path qudt:hasUnit', 'sh:path qudt:unit', 'shape', check_terms)
    mutate('subclass walk added', 'inference-ruling', 'dct:type h:CoordinatorInference', 'dct:type/rdfs:subClassOf* h:CoordinatorInference', check=check_added_walk)
    mutate('decoy class', 'stock-assignment', 'dwc:Organism', 'smn:ReportingOrManagementStratum')
    for qid in ('abundance-error', 'smolt-abundance'):
        mutate('class refused as the property', qid, 'rdf:type?/', 'rdf:type/')
        mutate('class refused as the property', qid, '[ sh:zeroOrOnePath rdf:type ]', 'rdf:type', 'shape')
        stated, branch = 'iadopt:hasProperty/rdf:type?/rdfs:subClassOf* smn:Abundance', 'rdf:type/rdfs:subClassOf* smn:Abundance'
        mutate('stated property skipped', qid, stated, stated.replace('hasProperty/', 'hasProperty?/'))
        mutate('stated property refused', qid, '{ ?var ' + stated + ' } UNION', '')
        mutate('described property refused', qid, '?var ' + branch, '?var ' + branch + ' . FILTER(false)')
        mutate('own type outranks the stated property', qid, STATED % '?var', '')
        mutate('variable without a property answered', qid, UNTYPED % '?var', '')
        # Each shape repeats its target text, so change every copy.
        mutate('own type outranks the stated property', qid, STATED % '?v', '', 'shape', count=-1)
        mutate('variable without a property not reported', qid, STATED % '?v', STATED % '?v' + ' ' + UNTYPED % '?v', 'shape', count=-1)
    qid = 'group-abundance'
    mutate('class refused as the property', qid, 'rdf:type?/', 'rdf:type/')
    mutate('stated property skipped', qid, 'iadopt:hasProperty/', 'iadopt:hasProperty?/')
    mutate('stated property skipped', qid, 'iadopt:hasProperty/', 'iadopt:hasProperty?/', 'shape')
    mutate('any property of a group accepted', qid, 'iadopt:hasProperty/rdf:type?/rdfs:subClassOf* smn:Abundance ; ', '')
    mutate('class refused as the object', qid, '?group rdf:type?/', '?group rdf:type/')
    mutate('class refused as the object', qid, '[ sh:zeroOrOnePath rdf:type ]', 'rdf:type', 'shape')
    mutate('one fish or a place taken for a group', qid, 'smn:SalmonGroup', 'smn:Entity')
    mutate('one fish taken for a group', qid, 'sh:hasValue smn:SalmonGroup', 'sh:hasValue smn:Entity', 'shape')
    mutate('group with two types answered twice', qid, 'SELECT DISTINCT', 'SELECT')
    mutate('one fish beside a group accepted', qid, 'sh:node [', 'sh:qualifiedMinCount 1 ; sh:qualifiedValueShape [', 'shape')
    mutate('length beside an abundance accepted', qid, ':Record sh:property :Abundance .', '', 'shape')
    described = 'sh:path iadopt:hasProperty ;\n    sh:node [ sh:property [ sh:path ( [ sh:zeroOrOnePath rdf:type ]'
    mutate('class refused as the property', qid, described, described.replace('[ sh:zeroOrOnePath rdf:type ]', 'rdf:type'), 'shape')
    mutate('one fish not checked', qid, ', smn:SalmonIndividual)', ')', 'shape')
    mutate('length checked as an abundance', qid, 'iadopt:hasProperty/rdf:type?/rdfs:subClassOf* smn:Abundance ; ', '', 'shape')
    for qid, q in questions.items():
        for path, cls in re.findall(r'(\S+)/rdfs:subClassOf\* ([\w:]+)', q['query']):
            mutate(f'subclass walk removed: {path} {cls}', qid, f' {path}/rdfs:subClassOf* {cls}', f' {path} {cls}')
        if 'iadopt:hasProperty?' in q['query']:
            # Zero-length-only cannot be expressed as a SPARQL path. Replace the
            # optional step by direct equality, or remove it from a longer path.
            for old, new in [('sosa:observedProperty/iadopt:hasProperty?', 'sosa:observedProperty'),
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


def sweep_cases(shapes):
    """Name links by their enclosing shape and path, never by a parser's blank-node ID."""
    operators = {SH.inversePath: '^{}', SH.zeroOrOnePath: '{}?', SH.zeroOrMorePath: '{}*', SH.oneOrMorePath: '{}+'}

    def step_name(step):
        if not isinstance(step, BNode):
            return name(step)
        links = list(shapes.predicate_objects(step))
        if len(links) != 1 or links[0][0] not in operators:
            raise ValueError(f'unknown path operator: {sorted(name(p) for p, _ in links)}')
        return operators[links[0][0]].format(step_name(links[0][1]))

    def name(node):
        if not isinstance(node, BNode):
            return shapes.namespace_manager.normalizeUri(node)
        parent, edge = next(shapes.subject_predicates(node))
        part = name(edge)
        path = shapes.value(node, SH.path)
        if path is not None:
            steps = list(shapes.items(path)) or [path]
            part += '(' + '/'.join(map(step_name, steps)) + ')'
        return name(parent) + '/' + part

    targets = {SH.target, SH.targetNode, SH.targetClass, SH.targetSubjectsOf, SH.targetObjectsOf}
    for s, p, o in shapes:
        if p == SH.property or p == SH.sparql or (p == SH.minCount and o == Literal(1)) or (
                p in targets and (s, RDF.type, SH.NodeShape) in shapes):
            label = f'{name(s)} {name(p)}'
            if p == SH.property and isinstance(o, BNode):
                label = name(o)
            elif not isinstance(o, (BNode, Literal)):
                label += ' ' + name(o)
            yield label, (s, p, o)


def sweep():
    survivors, total = [], 0
    for path in FILES:
        q = read(path)
        shapes = Graph().parse(ROOT/'shapes'/f'{path.stem}.ttl')
        check_shapes(q, shapes)
        cases = sorted(sweep_cases(shapes))
        assert len(cases) == len({label for label, _ in cases}), 'ambiguous mutation name'
        for label, triple in cases:
            total += 1
            shapes.remove(triple)
            try:
                check_shapes(q, shapes)
            except AssertionError:
                pass
            else:
                survivors.append(f'{path.stem} {label}')
            finally:
                shapes.add(triple)
    return total, sorted(survivors)


if __name__ == '__main__':
    print('\n'.join(run()))
    total, live = sweep()
    print(f'constraint sweep: {len(live)} survivors / {total} removals')
    for line in live:
        print('survived:', line)
    pinned = (ROOT/'shapes/sweep-survivors.txt').read_text().splitlines()
    assert pinned == live, ('survivor list changed', sorted(set(pinned) ^ set(live)))
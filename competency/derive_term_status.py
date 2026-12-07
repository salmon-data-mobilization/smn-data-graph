"""Rebuild status facts offline from <pins>/<source>/body. Hashes and retrieval
metadata come from the manifest; never trust its old checked or deprecated lists.
Run with python -I competency/derive_term_status.py PIN_DIRECTORY > new.json.
"""
import argparse
import ast
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

from rdflib import Graph, OWL, URIRef

sys.path.insert(0, str(Path(__file__).resolve().parent))  # support isolated mode
from shape_terms import shape_terms
from test_register import FILES, NS, ROOT, read

PREFIX = {**NS, 'dc': NS['dct'], 'qudt-legacy': NS['qudt'], 'qudt-schema': NS['qudt'],
          'qudt-unit': NS['unit'], 'dwc-list': NS['dwc'], 'iadopt-1.1': NS['iadopt'],
          'stato': NS['obo'], 'profile': NS['h'], 'status': NS['sd'],
          'nerc-count': 'http://vocab.nerc.ac.uk/collection/P01/',
          'nerc-smolt': 'http://vocab.nerc.ac.uk/collection/S11/'}


def declarations(source, raw):
    if source == 'dwc-list':
        rows = list(csv.DictReader(io.StringIO(raw.decode())))
        def iri(r):
            return r['term_isDefinedBy'] + r['term_localName']
        return {iri(r) for r in rows}, {iri(r) for r in rows if r['term_deprecated'] == 'true'}
    if source == 'xsd':
        return {NS['xsd'] + t.attrib['name'] for t in ElementTree.fromstring(raw).findall('{http://www.w3.org/2001/XMLSchema}simpleType')}, set()
    if source == 'status':
        status = next(n.value for n in ast.parse(raw).body if isinstance(n, ast.Assign)
                      and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'STATUS')
        return {NS['sd'] + key for key in ast.literal_eval(status)}, set()
    graph = Graph().parse(data=raw, format='xml' if source in {'skos', 'smn', 'stato'} else 'turtle')
    deprecated = {str(s) for s, p, o in graph if
                  (p in {OWL.deprecated, URIRef(NS['qudt']+'deprecated')} and str(o).lower() in {'true', '1'}) or
                  (str(p) == 'http://www.w3.org/2003/06/sw-vocab-status/ns#term_status' and str(o).lower() in {'archaic', 'obsolete', 'deprecated'})}
    return set(map(str, graph.subjects())), deprecated


def derive(directory):
    terms = set()
    for path in FILES:
        terms.update(read(path)['terms'])
        core, queries = shape_terms(Graph().parse(ROOT/'shapes'/f'{path.stem}.ttl'))
        terms.update(core)
        terms.update(str(n) for _, nodes in queries for n in nodes if isinstance(n, URIRef))
    pins = json.loads((ROOT/'snapshots/term-status.json').read_text())
    for pin in pins:
        source = pin['source']
        raw = (directory/source/'body').read_bytes()
        assert sha256(raw).hexdigest() == pin['sha256'], ('pin mismatch', source)
        present, deprecated = declarations(source, raw)
        prefix = PREFIX[source]
        pin['checked'] = sorted(t for t in terms & present if t.startswith(prefix) and not (source == 'smn' and t.startswith(NS['h'])))
        pin['deprecated'] = sorted(t for t in deprecated if t.startswith(prefix))
    covered = {t for p in pins for t in p['checked']}
    assert covered == terms, ('no declaration in pinned bytes', sorted(terms - covered))
    return json.dumps(pins, indent=2, sort_keys=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pins', type=Path)
    print(derive(parser.parse_args().pins))
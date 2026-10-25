"""Vocabulary pins describe the RDF graph, while hashing exact source bytes."""
from dataclasses import replace
import hashlib

import pyoxigraph as ox

from conftest import tiny_sources
from salmongraph.graph import N
from salmongraph.vocab import VocabIndex


def test_duplicate_source_statements_do_not_inflate_pinned_graph_count(tmp_path):
    sources = tiny_sources()
    source = next(item for item in sources if item.key == "gcdfo")
    subject = source.namespace + "DuplicateFixture"
    type_statement = f"<{subject}> a <http://www.w3.org/2002/07/owl#Class> .\n"
    label_statement = f'<{subject}> <http://www.w3.org/2000/01/rdf-schema#label> "Fixture" .\n'
    data = (type_statement + label_statement + type_statement + label_statement).encode()
    path = tmp_path / "duplicate-vocabulary.ttl"
    path.write_bytes(data)
    index = VocabIndex([replace(item, path=path, version="fixture-v1")
                        if item.key == "gcdfo" else item for item in sources], offline=True)
    store = ox.Store()
    graphs = index.load_into(store)

    assert index.pins["gcdfo"].triples == 2
    assert len(list(store.quads_for_pattern(None, None, None, N(graphs["gcdfo"])))) == 2
    assert index.pins["gcdfo"].sha256 == hashlib.sha256(data).hexdigest()
    assert path.read_bytes() == data
    assert index.exists(subject)
    assert index.label(subject) == "Fixture"

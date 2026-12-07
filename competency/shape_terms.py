"""Inventory domain IRIs used by Core shapes and their embedded SPARQL."""
from functools import partial

from rdflib import RDF, SH, URIRef
from rdflib.plugins.sparql.algebra import translatePath, translatePName, translatePrologue, traverse
from rdflib.plugins.sparql.parser import parseQuery

from test_register import walk


def query_nodes(text):
    # Resolve prefixes and paths on the syntax tree, before algebra translation
    # moves FILTER expressions out of nested (NOT) EXISTS patterns.
    prefixes, query = parseQuery(text)
    prologue = translatePrologue(prefixes, None)
    query = traverse(query, visitPost=partial(translatePName, prologue=prologue))
    return list(walk(traverse(query, visitPost=translatePath)))


def shape_terms(shape):
    # Objects in these positions are SHACL machinery or references to other
    # shapes, not data terms. Include path segments, inverse paths and list members.
    syntax = {RDF.type, RDF.rest, SH.property, SH.nodeKind, SH.target, SH.sparql,
              SH.node, SH.qualifiedValueShape, SH['not']}
    core = {str(o) for _, p, o in shape if isinstance(o, URIRef) and p not in syntax}
    targets = set(shape.objects(None, SH.target))
    queries = [(s in targets, query_nodes(str(text))) for s, text in shape.subject_objects(SH.select)]
    return core, queries